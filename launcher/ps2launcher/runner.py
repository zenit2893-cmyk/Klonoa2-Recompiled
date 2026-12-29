"""Launch a locally recompiled game from the user's own extracted disc."""
from __future__ import annotations

import logging
import os
import signal
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

from .models import GameProject, LauncherError, ProgressCb, Toolchain

_log = logging.getLogger(__name__)

KNOWN_ENV: dict[str, str] = {
    "PS2X_PERF_LOG": (
        "Каждые 5 секунд выводит частоту вертикальных синхронизаций и кадров, "
        "чёрные кадры и состояние звука. Включается самим наличием переменной."
    ),
    "PS2X_GS_ASYNC": (
        "Асинхронная отрисовка GS в отдельном потоке включена по умолчанию; "
        "значение 0 выполняет отрисовку в потоке игры."
    ),
    "PS2X_GS_THREADS": (
        "Количество потоков программной отрисовки GS; рантайм ограничивает значение диапазоном 1–16. "
        "Лаунчер по умолчанию задаёт max(2, число процессоров − 2)."
    ),
    "PS2X_GS_STATS": (
        "Каждые 5 секунд выводит статистику времени отрисовки GS. "
        "Включается самим наличием переменной."
    ),
    "PS2X_TRACE_CALLS": (
        "Значение 1 записывает трассировку вызовов в ps2_log.txt в рабочей папке; "
        "сильно снижает производительность."
    ),
    "PS2X_AUDIO_CAPTURE": (
        "Путь к WAV-файлу, в который записывается звук SPU2. Относительный путь "
        "отсчитывается от папки извлечённого диска."
    ),
    "PS2RECOMP_SCE_SYMBOL_DB": (
        "Путь к базе символов для анализатора PS2Recomp (используется при подготовке игры, не рантаймом)."
    ),
}

# Not read by upstream PS2Recomp. Available only in the user's modified runtime.
FORK_ENV: dict[str, str] = {
    "KL_STRICT_VU": "Только изменённый рантайм: строгий режим VU; включается наличием переменной.",
    "KL_GPU": "Только изменённый рантайм: отрисовка на GPU; включается наличием переменной.",
}

PRESENCE_ENV = frozenset({"PS2X_PERF_LOG", "PS2X_GS_STATS", "KL_STRICT_VU", "KL_GPU"})
_DISABLED = frozenset({"0", "false", "no", "off"})
_MAX_LINE = 64 * 1024

__all__ = [
    "KNOWN_ENV",
    "GameTimeoutError",
    "FORK_ENV",
    "PRESENCE_ENV",
    "runner_env",
    "run_game",
    "tail_log",
    "memory_card_dirs",
]


class GameTimeoutError(LauncherError):
    """The game was stopped because the waiting time expired."""

    log_file: Path


def _norm(name: str) -> str:
    return name.upper() if os.name == "nt" else name


def _remove(env: dict[str, str], name: str) -> None:
    target = _norm(name)
    for key in list(env):
        if _norm(key) == target:
            del env[key]


def _set(env: dict[str, str], name: str, value: str) -> None:
    _remove(env, name)
    env[name] = value


def _toggle(env: dict[str, str], name: str, enabled: bool) -> None:
    if enabled:
        _set(env, name, "1")
    else:
        _remove(env, name)


def _notify(progress: ProgressCb | None, fraction: float | None, line: str) -> None:
    if progress is not None:
        progress("run", fraction, line)


def _warn(progress: ProgressCb | None, line: str) -> None:
    if progress is not None:
        progress("run", None, "Предупреждение: " + line)
    else:
        _log.warning("%s", line)


def runner_env(
    project: GameProject,
    tc: Toolchain,
    *,
    progress: ProgressCb | None = None,
) -> dict[str, str]:
    """Build the child environment without modifying os.environ."""
    from .toolchain import toolchain_env

    env = dict(os.environ)
    for key, value in toolchain_env(tc).items():
        _set(env, key, value)

    opts = project.run
    if opts.vu_mode not in ("fast", "strict"):
        raise LauncherError(
            f"Неизвестный режим VU: {opts.vu_mode}. Допустимые значения: fast или strict."
        )

    _toggle(env, "PS2X_PERF_LOG", bool(opts.perf_log))
    cpus = os.cpu_count() or 1
    _set(env, "PS2X_GS_THREADS", str(max(2, cpus - 2)))

    # Upstream PS2Recomp exposes neither a VU mode switch nor a GPU switch.
    if opts.vu_mode == "strict":
        _warn(
            progress,
            "в исходном PS2Recomp нет переключателя строгого режима VU; "
            "параметр проигнорирован.",
        )
    if opts.gpu:
        _warn(
            progress,
            "в исходном PS2Recomp нет переключателя отрисовки на GPU; "
            "параметр проигнорирован.",
        )

    for key, value in (opts.extra_env or {}).items():
        if not isinstance(key, str) or not key or "=" in key or "\0" in key:
            raise LauncherError(f"Недопустимое имя переменной окружения: {key!r}.")
        if value is None:
            _remove(env, key)
            continue
        text = str(value)
        if "\0" in text:
            raise LauncherError(f"Недопустимое значение переменной окружения {key}.")
        _set(env, key, text)

    for key, value in list(env.items()):
        canonical = key.upper() if os.name == "nt" else key
        if canonical in PRESENCE_ENV and value.strip().lower() in _DISABLED:
            del env[key]

    return env


def _abs(path: Path | str) -> Path:
    return Path(os.path.abspath(os.fspath(path)))


def _relative_to(path: Path, root: Path) -> Path | None:
    try:
        return path.relative_to(root)
    except ValueError:
        pass
    try:
        return path.resolve().relative_to(root.resolve())
    except (ValueError, OSError):
        return None


def _boot(project: GameProject) -> tuple[Path, Path, str]:
    disc = project.disc
    if disc is None:
        raise LauncherError("Диск игры не извлечён. Сначала подготовьте игру.")
    if not disc.files_dir or not Path(disc.files_dir).is_dir():
        raise LauncherError(f"Не найдена папка с извлечёнными файлами диска: {disc.files_dir}")
    root = _abs(disc.files_dir)
    raw = Path(disc.boot_elf) if disc.boot_elf else Path(disc.serial or project.serial)
    if raw.is_absolute():
        candidates = [_abs(raw)]
    else:
        candidates = [_abs(raw), _abs(root / raw)]

    inside: list[tuple[Path, Path]] = []
    for candidate in candidates:
        rel = _relative_to(candidate, root)
        if rel is not None and rel != Path("."):
            inside.append((candidate, rel))

    for candidate, rel in inside:
        if candidate.is_file():
            return root, candidate, str(rel)

    if not inside:
        raise LauncherError(
            f"Загрузочный ELF находится вне папки извлечённого диска: {raw}"
        )
    raise LauncherError(f"Не найден загрузочный ELF игры: {inside[-1][0]}")


def memory_card_dirs(project: GameProject) -> tuple[Path, Path]:
    """Upstream keeps mc0 and mc1 next to the boot ELF."""
    _, boot, _ = _boot(project)
    return boot.parent / "mc0", boot.parent / "mc1"


def _decode(data: bytes) -> str:
    data = data.rstrip(b"\n").rstrip(b"\r")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    # Windows console programs may emit the local ANSI code page.
    try:
        return data.decode("cp1251")
    except UnicodeDecodeError:
        return data.decode("utf-8", errors="replace")


def tail_log(path: Path | str, n: int = 50) -> list[str]:
    """Return the last n lines of a log, without line endings."""
    if n <= 0:
        return []
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            pos = f.tell()
            data = b""
            while pos > 0:
                size = min(8192, pos)
                pos -= size
                f.seek(pos)
                data = f.read(size) + data
                if data.count(b"\n") > n:
                    break
    except FileNotFoundError as exc:
        raise LauncherError(f"Файл журнала не найден: {path}") from exc
    except OSError as exc:
        raise LauncherError(f"Не удалось прочитать журнал {path}: {exc}") from exc
    lines = data.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()
    return [_decode(line) for line in lines[-n:]]


def _create_log(project: GameProject):
    logs = _abs(project.dir) / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    index = 0
    while True:
        suffix = f"-{index}" if index else ""
        path = logs / f"run-{stamp}{suffix}.log"
        try:
            return path, open(path, "xb")
        except FileExistsError:
            index += 1


def _stop(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        except OSError:
            if proc.poll() is None:
                raise
        return

    def send(sig: int) -> None:
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            pass
        except PermissionError:
            proc.send_signal(sig)

    send(signal.SIGTERM)
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        send(signal.SIGKILL)
        proc.wait()


def _watch_timeout(proc: subprocess.Popen, timeout: float) -> None:
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        _stop(proc)


def run_game(
    project: GameProject,
    tc: Toolchain,
    wait: bool = False,
    timeout: float | None = None,
    progress: ProgressCb | None = None,
) -> subprocess.Popen | int:
    """Start the game. Return Popen, or the exit code when wait=True.

    On timeout in waiting mode the game is stopped and LauncherError is raised.
    """
    if not project.exe or not Path(project.exe).is_file():
        raise LauncherError(
            "Не найден исполняемый файл игры"
            + (f": {project.exe}" if project.exe else "")
            + ". Сначала соберите игру."
        )
    exe = _abs(project.exe)
    if os.name == "nt":
        if exe.suffix.lower() != ".exe":
            raise LauncherError(f"Исполняемый файл игры должен иметь расширение .exe: {exe}")
    elif not os.access(exe, os.X_OK):
        raise LauncherError(f"Файл игры не имеет прав на запуск: {exe}")

    root, boot, boot_arg = _boot(project)

    if timeout is not None:
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not (
            0 <= timeout < float("inf")
        ):
            raise LauncherError(f"Недопустимое время ожидания запуска: {timeout!r}.")

    env = runner_env(project, tc, progress=progress)

    try:
        for card in (boot.parent / "mc0", boot.parent / "mc1"):
            card.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise LauncherError(f"Не удалось создать папки карт памяти в {boot.parent}: {exc}") from exc

    try:
        log_path, log = _create_log(project)
    except OSError as exc:
        raise LauncherError(f"Не удалось создать журнал запуска: {exc}") from exc

    kwargs: dict = {}
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if not wait:
            flags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        kwargs["creationflags"] = flags
    else:
        kwargs["start_new_session"] = True

    try:
        with log:
            proc = subprocess.Popen(
                [str(exe), boot_arg],
                cwd=str(root),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                shell=False,
                **kwargs,
            )
    except OSError as exc:
        raise LauncherError(f"Не удалось запустить игру {exe}: {exc}") from exc
    except ValueError as exc:
        raise LauncherError(f"Не удалось запустить игру {exe}: {exc}") from exc

    # Extra attributes let callers find the log of a non-blocking launch.
    setattr(proc, "log_file", log_path)

    if not wait:
        if timeout is not None:
            threading.Thread(
                target=_watch_timeout, args=(proc, timeout), daemon=True, name="ps2-run-timeout"
            ).start()
        try:
            _notify(progress, None, f"Игра запущена. Журнал: {log_path}")
        except BaseException:
            _stop(proc)
            raise
        return proc

    pending = b""
    try:
        _notify(progress, 0.0, f"Игра запущена. Журнал: {log_path}")
        deadline = None if timeout is None else time.monotonic() + timeout
        with open(log_path, "rb") as reader:

            def emit(line: bytes) -> None:
                _notify(progress, None, _decode(line))

            def drain(final: bool = False) -> None:
                nonlocal pending
                while True:
                    chunk = reader.read(_MAX_LINE)
                    if not chunk:
                        break
                    pending += chunk
                    parts = pending.split(b"\n")
                    pending = parts.pop()
                    for part in parts:
                        emit(part)
                    if len(pending) >= _MAX_LINE:
                        emit(pending)
                        pending = b""
                if final and pending:
                    emit(pending)
                    pending = b""

            while True:
                code = proc.poll()
                if code is not None:
                    drain(final=True)
                    break
                drain()
                interval = 0.05
                if deadline is not None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        _stop(proc)
                        drain(final=True)
                        error = GameTimeoutError(
                            f"Время ожидания игры истекло ({timeout} с). Игра остановлена. "
                            f"Журнал: {log_path}"
                        )
                        error.log_file = log_path
                        raise error
                    interval = min(interval, remaining)
                try:
                    proc.wait(timeout=interval)
                except subprocess.TimeoutExpired:
                    pass

        _notify(progress, 1.0, f"Игра завершена с кодом {code}. Журнал: {log_path}")
        return code
    except BaseException:
        _stop(proc)
        raise
