"""Learn missing EE entry points from PS2Recomp runtime logs.

Reference: PS2Recomp d21b8ac, ps2xRuntime/src/lib/ps2_runtime.cpp:
  * line 1235: Error: No exact recompiled function for guest PC 0x...
  * line 1368: [guest-branch:missing-target] kind=... op=... source=0x... target=0x...

Only the missing PC / target is collected. Registers, source addresses and
dispatch traces are not entry-point candidates.
"""
from __future__ import annotations

import importlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Callable

from .models import GameProject, LauncherError, ProgressCb, Toolchain

USER_RAM_START = 0x00100000
USER_RAM_END = 0x02000000  # exclusive: PS2 has 32 MiB of main RAM
SIDECAR_NAME = "learned_entry_points.json"

# PS2Recomp has no environment variable controlling MissingFunctionPolicy.
# The policy is set only through PS2Runtime::setMissingFunctionPolicy()
# (ps2xRuntime/src/lib/ps2_runtime.cpp:1256). The default is ContinueToTarget
# (ps2xRuntime/include/ps2_runtime.h:522); see also lines 322-335 there.
# Stop = 0, ContinueToTarget = 1, BreakOnce = 2, SkipCallDebug = 3.
SUGGESTED_RUN_ENV: dict[str, str] = {}

_START = re.compile(
    r"Error: No exact recompiled function for guest PC |\[guest-branch:missing-target\]"
)
_LOOKUP = re.compile(r"Error: No exact recompiled function for guest PC (\S+)")
# The op field may contain spaces, e.g. "EE scheduler" or "JR $ra".
_BRANCH = re.compile(
    r"\[guest-branch:missing-target\] kind=\w+ op=.*? "
    r"source=0[xX][0-9A-Fa-f]+ target=(\S+)"
)
_HEX = re.compile(r"0[xX]([0-9A-Fa-f]{1,8})")
_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


def _normalize(address: int) -> int | None:
    """Return a canonical address, or None if it cannot be an EE code entry."""
    # MIPS KSEG0 occupies 0x80000000..0x9FFFFFFF. For PS2 user RAM this
    # means mirrors of the form 0x80100000..0x81FFFFFC.
    if 0x80000000 <= address <= 0x9FFFFFFF:
        address &= 0x1FFFFFFF
    if not (USER_RAM_START <= address < USER_RAM_END):
        return None
    # R5900 instructions are 4-byte aligned; generatedFunctionTableSlot()
    # (ps2_runtime.cpp:1157) rejects unaligned addresses.
    if address & 3:
        return None
    return address


def _parse_address(token: str) -> int | None:
    match = _HEX.fullmatch(token)
    if not match:
        return None
    return _normalize(int(match.group(1), 16))


def parse_missing_functions(log_text: str) -> list[int]:
    """Extract missing function addresses, unique and in order of first appearance.

    Accepted addresses lie in [0x00100000, 0x02000000) and are aligned to
    4 bytes. KSEG0 mirrors (0x80000000..0x9FFFFFFF) are converted to physical
    addresses with address & 0x1FFFFFFF and then checked against the same
    range. Null, kernel-low addresses, addresses at or beyond 0x02000000,
    KSEG1, other mappings, malformed values, and unaligned addresses are
    discarded.

    The runtime's codeRegion=yes/no field is not used as a filter: it only
    reflects the code regions currently registered by the runtime.
    """
    result: dict[int, None] = {}
    if "\x1b" in log_text:
        log_text = _ANSI.sub("", log_text)
    for line in log_text.splitlines():
        starts = [m.start() for m in _START.finditer(line)]
        if not starts:
            continue
        starts.append(len(line))
        for begin, end in zip(starts, starts[1:]):
            segment = line[begin:end]
            match = _LOOKUP.match(segment) or _BRANCH.match(segment)
            if match:
                address = _parse_address(match.group(1))
                if address is not None:
                    result.setdefault(address, None)
    return list(result)


def _load_adder() -> Callable[[Path, list[int]], int] | None:
    try:
        configgen = importlib.import_module("ps2launcher.configgen")
    except ModuleNotFoundError as exc:
        # A missing dependency of configgen (for example tomlkit) is a real error.
        if exc.name == "ps2launcher.configgen":
            return None
        raise LauncherError(
            f"Не удалось загрузить модуль настройки рекомпилятора: {exc}"
        ) from exc
    adder = getattr(configgen, "add_entry_points", None)
    if not callable(adder):
        raise LauncherError("В модуле configgen отсутствует функция add_entry_points.")
    return adder


def _read_sidecar(path: Path) -> list[int]:
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, list):
            raise ValueError("ожидался список адресов")
        result: dict[int, None] = {}
        for item in data:
            if isinstance(item, bool):
                raise ValueError("недопустимый адрес")
            if isinstance(item, int):
                address = _normalize(item)
            elif isinstance(item, str):
                address = _parse_address(item)
            else:
                raise ValueError("недопустимый адрес")
            if address is None:
                raise ValueError(f"недопустимый адрес: {item!r}")
            result.setdefault(address, None)
        return list(result)
    except (OSError, UnicodeError, ValueError) as exc:
        raise LauncherError(f"Не удалось прочитать файл {path}: {exc}") from exc


def _write_sidecar(path: Path, addresses: list[int]) -> None:
    """Write a JSON array of hexadecimal address strings atomically."""
    temp_name: str | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n",
            dir=path.parent, prefix=path.name + ".", suffix=".tmp", delete=False,
        ) as f:
            temp_name = f.name
            json.dump([f"0x{a:08X}" for a in addresses], f, indent=2)
            f.write("\n")
        os.replace(temp_name, path)
        temp_name = None
    except OSError as exc:
        raise LauncherError(f"Не удалось записать файл {path}: {exc}") from exc
    finally:
        if temp_name is not None:
            try:
                os.unlink(temp_name)
            except OSError:
                pass


def _format(addresses: list[int]) -> str:
    return ", ".join(f"0x{a:08X}" for a in addresses)


def _rebuild(rebuild: Callable[[], object]) -> None:
    if rebuild() is False:
        raise LauncherError("Не удалось пересобрать игру с новыми точками входа.")


def _apply(project: GameProject, addresses: list[int], adder: Callable | None,
           progress: Callable[[float | None, str], None], fraction: float) -> None:
    if adder is not None:
        if project.config_toml is None:
            raise LauncherError("Не задан файл конфигурации рекомпилятора (config.toml).")
        adder(Path(project.config_toml), list(addresses))
        return
    path = Path(project.dir) / SIDECAR_NAME
    merged = dict.fromkeys(_read_sidecar(path))
    for old in project.learned_entry_points:
        normalized = _normalize(old)
        if normalized is not None:
            merged.setdefault(normalized, None)
    merged.update(dict.fromkeys(addresses))
    _write_sidecar(path, list(merged))
    progress(fraction, f"Точки входа сохранены в файл {path}.")


def learn_loop(
    project: GameProject,
    tc: Toolchain,
    rebuild: Callable[[], object],
    run: Callable[[], str],
    max_iters: int = 5,
    progress: ProgressCb | None = None,
) -> list[int]:
    """Repeatedly run the built game, add newly missing entry points, and rebuild.

    The project is expected to have an initial build. Each iteration calls
    run() without arguments and receives the combined log text.
    rebuild() must recompile and rebuild the project from its current
    configuration; returning False signals failure. tc is part of the
    common launcher interface; the supplied callbacks already own the toolchain.

    Stops when a run reveals no new valid addresses or after max_iters runs.
    The final discovered batch is always rebuilt, including on the last
    iteration. Previously learned addresses still reported by the runtime stop
    the loop if nothing new appeared, preventing endless rebuilds.

    Returns only addresses newly learned during this invocation. They are also
    appended to project.learned_entry_points after a successful rebuild.

    If ps2launcher.configgen is absent, addresses are stored in
    <project.dir>/learned_entry_points.json as a JSON array of hex strings.
    """
    if max_iters < 0:
        raise LauncherError("Число итераций обучения не может быть отрицательным.")

    def report(fraction: float | None, message: str) -> None:
        if progress is not None:
            progress("learn", fraction, message)

    if max_iters == 0:
        return []

    sidecar = Path(project.dir) / SIDECAR_NAME
    learned: dict[int, None] = {}
    known: set[int] = set()
    for old in project.learned_entry_points:
        normalized = _normalize(old)
        if normalized is not None:
            known.add(normalized)

    # Transfer addresses saved earlier by the fallback once configgen is available.
    saved = _read_sidecar(sidecar)
    if saved:
        adder = _load_adder()
        if adder is not None and project.config_toml is not None:
            report(0.0, "Перенос ранее сохранённых точек входа в конфигурацию рекомпилятора.")
            adder(Path(project.config_toml), list(saved))
            report(0.0, "Пересборка игры…")
            _rebuild(rebuild)
            for address in saved:
                if address not in known:
                    known.add(address)
                    learned.setdefault(address, None)
                    project.learned_entry_points.append(address)
            try:
                sidecar.unlink()
            except OSError as exc:
                raise LauncherError(f"Не удалось удалить перенесённый файл {sidecar}: {exc}") from exc
        elif adder is None:
            known.update(saved)

    for index in range(max_iters):
        fraction = index / max_iters
        report(fraction, f"Поиск отсутствующих функций: запуск {index + 1} из {max_iters}.")
        log_text = run()
        if not isinstance(log_text, str):
            raise LauncherError("Запуск игры не вернул текст журнала.")
        found = parse_missing_functions(log_text)
        new = [address for address in found if address not in known]

        if not new:
            if found:
                report(
                    1.0,
                    "Новых точек входа нет, но ранее добавленные адреса всё ещё отсутствуют: "
                    + _format(found)
                    + ". Проверьте, что пересборка применила эти точки входа.",
                )
            else:
                report(1.0, "Отсутствующие функции в журнале не найдены. Обучение завершено.")
            return list(learned)

        report(fraction, f"Найдены новые точки входа ({len(new)}): {_format(new)}.")
        _apply(project, new, _load_adder(), report, fraction)
        report(fraction, "Пересборка игры…")
        _rebuild(rebuild)

        for address in new:
            known.add(address)
            learned.setdefault(address, None)
            project.learned_entry_points.append(address)

    report(
        1.0,
        f"Достигнут предел итераций обучения ({max_iters}). "
        "Последние найденные точки входа добавлены, игра пересобрана.",
    )
    return list(learned)
