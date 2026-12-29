"""Генератор конфигурации ps2_recomp (модуль config).

Конвейер:
  ps2_analyzer <boot_elf> <project.dir>/analyzer.toml
  -> постобработка (пути, отключение NOP-патчей самомодифицирующегося кода,
     эвристика таблиц конструкторов/указателей на функции)
  -> слияние <project.dir>/overrides.toml поверх
  -> <project.dir>/recomp.toml

Схема TOML, которую читает ps2_recomp (ps2xRecomp/src/lib/config_manager.cpp):
  [general] input, output (обязательные), ghidra_output, single_file_output,
            low_memory_mode, output_worker_threads (устар. output_worker_thread),
            patch_syscalls, patch_cop0, patch_cache,
            stubs[], skip[], entry_points[]  (stubs/skip/entry_points также
            принимаются на верхнем уровне; untracked_stubs — устаревший синоним
            entry_points). Элементы — строки: "name", "0xADDR", "name@0xADDR".
  [mmio] "0x<адрес инструкции>" = "0x<адрес MMIO>"
  [[jump_tables.table]] address, base_register, entries = [{index, target}]
  [patches] instructions = [{address, value}]
  [performance] critical — анализатор пишет, рекомпилятор игнорирует.
"""
from __future__ import annotations

import os
import re
import struct
import subprocess
from pathlib import Path
from typing import Iterable, Optional

import tomlkit
from tomlkit.items import Comment

from ps2launcher.models import GameProject, LauncherError, ProgressCb, Toolchain

STEP = "config"
OVERRIDES_NAME = "overrides.toml"
ANALYZER_OUTPUT_NAME = "analyzer.toml"
CONFIG_NAME = "recomp.toml"
OUTPUT_DIR_NAME = "output"

_SMC_MARKERS = ("self-modifying", "self modifying")
_DISABLED_PREFIX = "# [ps2launcher] ОТКЛЮЧЕНО"
_DISABLED_NOTE = (
    "Патчи анализатора «Potential self-modifying code» заменяют SW на NOP и могут "
    "удалить настоящие записи. По умолчанию отключены; чтобы включить патч, "
    "раскомментируйте строку и перенесите её в overrides.toml."
)
_HEURISTIC_COMMENT = "ps2launcher: таблица конструкторов/указателей на функции"


# --------------------------------------------------------------------------- utils

def _progress(progress: Optional[ProgressCb], fraction: Optional[float], line: str) -> None:
    if progress is None:
        return
    try:
        progress(STEP, fraction, line)
    except Exception:
        pass


def _toml_path(p: Path, base: Optional[Path] = None) -> str:
    """Путь для TOML: с прямыми слэшами (работают и на Windows, без экранирования).

    ps2_recomp (и ELFIO) на Windows открывают файлы через узкие ANSI-функции, поэтому
    абсолютный путь с не-ASCII символами (например, кириллицей) из UTF-8 TOML не находится.
    Если задан base (каталог проекта = cwd ps2_recomp) и относительный путь от него
    состоит только из ASCII, записывается относительный путь.
    """
    resolved = Path(p).resolve()
    if base is not None and any(ord(ch) > 127 for ch in resolved.as_posix()):
        try:
            rel = os.path.relpath(resolved, Path(base).resolve())
        except ValueError:
            rel = ""
        if rel and rel.isascii():
            return Path(rel).as_posix()
    return resolved.as_posix()


def _read_text(path: Path) -> str:
    data = Path(path).read_bytes()
    for enc in ("utf-8-sig", "cp1251"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _write_text(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(text.encode("utf-8"))
    os.replace(tmp, path)


def _toolchain_env(tc: Toolchain) -> dict[str, str]:
    try:
        from ps2launcher.toolchain import toolchain_env  # type: ignore
    except Exception:
        return dict(os.environ)
    try:
        env = toolchain_env(tc)
    except Exception:
        return dict(os.environ)
    return dict(env) if env else dict(os.environ)


# ---------------------------------------------------------------- entry point ids

_ADDR_RE = re.compile(r"^(0[xX][0-9a-fA-F]+|[0-9]+)$")


def _parse_addr(text: str) -> Optional[int]:
    text = text.strip()
    if not _ADDR_RE.match(text):
        return None
    try:
        value = int(text, 0) if text.lower().startswith("0x") else int(text, 10)
    except ValueError:
        return None
    return value if 0 <= value <= 0xFFFFFFFF else None


def selector_address(selector: object) -> Optional[int]:
    """Адрес из элемента entry_points/stubs: "0xADDR", "name@0xADDR" или целое число."""
    if isinstance(selector, bool):
        return None
    if isinstance(selector, int):
        return selector if 0 <= selector <= 0xFFFFFFFF else None
    if not isinstance(selector, str):
        return None
    s = selector.strip()
    if not s:
        return None
    if "@" in s:
        addr = _parse_addr(s.rsplit("@", 1)[1])
        if addr is not None:
            return addr
    return _parse_addr(s)


def _hex_style(existing: Iterable[object]) -> tuple[bool, int]:
    """(верхний регистр, минимальная ширина) по уже имеющимся записям; по умолчанию стиль анализатора 0x%08X."""
    upper_votes = 0
    lower_votes = 0
    widths: list[int] = []
    for item in existing:
        if not isinstance(item, str):
            continue
        s = item.strip()
        lit = s.rsplit("@", 1)[1].strip() if "@" in s else s
        if not lit.lower().startswith("0x"):
            continue
        digits = lit[2:]
        widths.append(len(digits))
        if any(c in "ABCDEF" for c in digits):
            upper_votes += 1
        if any(c in "abcdef" for c in digits):
            lower_votes += 1
    upper = lower_votes <= upper_votes
    width = 8 if (not widths or max(widths) >= 8) else 1
    return upper, width


def format_address(addr: int, upper: bool = True, width: int = 8) -> str:
    text = f"{addr:0{width}X}" if upper else f"{addr:0{width}x}"
    return "0x" + text


def _entry_arrays(doc) -> list:
    """Все массивы entry_points/untracked_stubs (general.* и верхний уровень)."""
    arrays = []
    general = doc.get("general")
    for container in (general, doc):
        if container is None:
            continue
        for key in ("entry_points", "untracked_stubs"):
            try:
                value = container.get(key)
            except AttributeError:
                continue
            if isinstance(value, list):
                arrays.append(value)
    return arrays


def _general_table(doc):
    general = doc.get("general")
    if general is None or not hasattr(general, "get"):
        general = tomlkit.table()
        doc["general"] = general
    return general


def _add_entry_points_doc(doc, addrs: Iterable[int], comment: Optional[str] = None) -> int:
    general = _general_table(doc)
    arrays = _entry_arrays(doc)
    known: set[int] = set()
    existing_items: list[object] = []
    for arr in arrays:
        for item in arr:
            existing_items.append(item)
            addr = selector_address(item)
            if addr is not None:
                known.add(addr)
    target = general.get("entry_points")
    if not isinstance(target, list):
        target = tomlkit.array()
        target.multiline(True)
        general["entry_points"] = target
    upper, width = _hex_style(existing_items)
    added = 0
    for addr in sorted({int(a) for a in addrs}):
        if not 0 <= addr <= 0xFFFFFFFF:
            raise LauncherError(f"Недопустимый адрес точки входа: {addr!r}")
        if addr in known:
            continue
        known.add(addr)
        if comment:
            target.add_line(format_address(addr, upper, width), comment=comment)
        else:
            target.add_line(format_address(addr, upper, width))
        added += 1
    return added


def add_entry_points(toml: Path, addrs: list[int]) -> int:
    """Добавить адреса в general.entry_points файла TOML.

    Дубликаты (в том числе записанные как "name@0xADDR" или на верхнем уровне)
    пропускаются, новые адреса дописываются по возрастанию в том же формате hex,
    что и существующие записи. Комментарии сохраняются. Возвращает число добавленных.
    """
    toml = Path(toml)
    if not toml.is_file():
        raise LauncherError(f"Файл конфигурации не найден: {toml}")
    try:
        doc = tomlkit.parse(_read_text(toml))
    except Exception as exc:
        raise LauncherError(f"Не удалось разобрать TOML {toml}: {exc}") from exc
    added = _add_entry_points_doc(doc, addrs)
    if added:
        _write_text(toml, tomlkit.dumps(doc))
    return added


# ------------------------------------------------------------- analyzer patches

def _inline_text(item) -> str:
    try:
        return item.as_string()
    except Exception:
        return str(item)


def _is_smc_patch(item, comment: str) -> bool:
    c = (comment or "").lower()
    if any(m in c for m in _SMC_MARKERS):
        return True
    # Без комментария: анализатор пишет только NOP-патчи (value = 0).
    if c.strip():
        return False
    try:
        value = item.get("value")
    except AttributeError:
        return False
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return value == 0
    if isinstance(value, str):
        parsed = _parse_addr(value)
        return parsed == 0
    return False


def disable_smc_patches(doc) -> list[str]:
    """Закомментировать NOP-патчи самомодифицирующегося кода в [patches].instructions."""
    patches = doc.get("patches")
    if patches is None or not hasattr(patches, "get"):
        return 0
    arr = patches.get("instructions")
    if not isinstance(arr, list):
        return 0
    groups = arr._value  # внутреннее представление tomlkit: сохраняет комментарии элементов
    disabled: list[str] = []
    keep = []
    for g in groups:
        if g.value is None or isinstance(g.value, Comment):
            keep.append(g)
            continue
        comment = g.comment.trivia.comment if g.comment is not None else ""
        if _is_smc_patch(g.value, comment):
            text = _inline_text(g.value)
            if comment:
                text += ",  " + comment.strip()
            disabled.append(text)
        else:
            keep.append(g)
    if not disabled:
        return []
    arr._value = keep
    lines = [f"{_DISABLED_PREFIX}: {_DISABLED_NOTE}"]
    lines += [f"{_DISABLED_PREFIX}: {t if t.startswith('{') else '{ ' + t + ' }'}," for t in disabled]
    # Комментарии нельзя вставлять через правку внутреннего _body таблицы: tomlkit
    # не обновляет свой индекс ключей, и последующая замена patches.instructions
    # (из overrides.toml) падает. Поэтому возвращаем строки, а вызывающий код
    # дописывает их в конец файла.
    return lines


# ----------------------------------------------------------------- merge overrides

def _is_table(x) -> bool:
    return hasattr(x, "items") and hasattr(x, "get") and not isinstance(x, list)


def _merge_tables(base, over, path: tuple[str, ...] = ()) -> None:
    for key, value in over.items():
        full = path + (key,)
        if key in ("entry_points", "untracked_stubs") and isinstance(value, list) and len(full) <= 2:
            # При рекурсии base уже является таблицей [general].
            target_general = base if path == ("general",) else _general_table(base)
            target = target_general.get("entry_points")
            if not isinstance(target, list):
                target = tomlkit.array()
                target.multiline(True)
                target_general["entry_points"] = target
            known = set()
            for arr in _entry_arrays(base):
                for item in arr:
                    a = selector_address(item)
                    if a is not None:
                        known.add(a)
            existing_strings = {str(i).strip() for arr in _entry_arrays(base) for i in arr}
            for item in value:
                a = selector_address(item)
                if a is not None:
                    if a not in known:
                        known.add(a)
                        target.add_line(item.unwrap() if hasattr(item, "unwrap") else item)
                    continue
                if str(item).strip() not in existing_strings:
                    existing_strings.add(str(item).strip())
                    target.add_line(item.unwrap() if hasattr(item, "unwrap") else item)
            continue
        current = base.get(key)
        if _is_table(value) and _is_table(current):
            _merge_tables(current, value, full)
        else:
            base[key] = value


def merge_overrides(doc, overrides_doc) -> None:
    """Слить overrides поверх doc: entry_points объединяются, остальные ключи перекрывают."""
    _merge_tables(doc, overrides_doc)


# --------------------------------------------------------- ctor table heuristic

_PT_LOAD = 1
_PF_X = 1


class _ElfImage:
    def __init__(self, data: bytes):
        if len(data) < 52 or data[:4] != b"\x7fELF":
            raise ValueError("не ELF")
        if data[4] != 1:
            raise ValueError("поддерживается только ELF32")
        if data[5] != 1:
            raise ValueError("поддерживается только little-endian")
        self.data = data
        (self.entry, self.phoff) = struct.unpack_from("<II", data, 24)
        self.shoff = struct.unpack_from("<I", data, 32)[0]
        (self.phentsize, self.phnum) = struct.unpack_from("<HH", data, 42)
        self.shnum = struct.unpack_from("<H", data, 48)[0]
        self.segments: list[tuple[int, int, int, int]] = []  # vaddr, offset, filesz, flags
        for i in range(self.phnum):
            off = self.phoff + i * self.phentsize
            if off + 32 > len(data):
                break
            p_type, p_offset, p_vaddr, _paddr, p_filesz, _memsz, p_flags, _align = struct.unpack_from(
                "<IIIIIIII", data, off
            )
            if p_type == _PT_LOAD and p_filesz:
                self.segments.append((p_vaddr, p_offset, p_filesz, p_flags))

    @property
    def has_section_headers(self) -> bool:
        return self.shoff != 0 and self.shnum != 0

    def exec_ranges(self) -> list[tuple[int, int]]:
        return [(v, v + s) for v, _o, s, f in self.segments if f & _PF_X]

    def read_word(self, vaddr: int) -> Optional[int]:
        for v, o, s, _f in self.segments:
            if v <= vaddr and vaddr + 4 <= v + s and o + (vaddr - v) + 4 <= len(self.data):
                return struct.unpack_from("<I", self.data, o + (vaddr - v))[0]
        return None


def _in_ranges(addr: int, ranges: list[tuple[int, int]]) -> bool:
    return addr % 4 == 0 and any(lo <= addr < hi for lo, hi in ranges)


def _scan_bounded_tables(img: _ElfImage, min_entries: int = 1) -> list[tuple[int, list[int]]]:
    """Таблицы вида [-1, ptr..., 0] или [0, ptr..., -1] из указателей в исполняемые сегменты."""
    code = img.exec_ranges()
    if not code:
        return []
    found: list[tuple[int, list[int]]] = []
    for v, o, s, _f in img.segments:
        start = (v + 3) & ~3
        words: list[tuple[int, int]] = []
        a = start
        while a + 4 <= v + s and o + (a - v) + 4 <= len(img.data):
            words.append((a, struct.unpack_from("<I", img.data, o + (a - v))[0]))
            a += 4
        i = 0
        n = len(words)
        while i < n:
            w = words[i][1]
            if w not in (0xFFFFFFFF, 0):
                i += 1
                continue
            end_sentinel = 0 if w == 0xFFFFFFFF else 0xFFFFFFFF
            j = i + 1
            entries: list[int] = []
            ok = False
            while j < n:
                x = words[j][1]
                if x == end_sentinel:
                    ok = True
                    break
                if x == w or not _in_ranges(x, code):
                    break
                entries.append(x)
                j += 1
            if ok and len(entries) >= min_entries:
                found.append((words[i][0], entries))
                i = j + 1
            else:
                i += 1
    return found


def _ctor_loop_tables(img: _ElfImage) -> list[int]:
    """Адреса таблиц, на которые ссылается цикл вида __do_global_ctors_aux (lw + jalr в цикле).

    Ищем jalr rs, перед которым (в пределах 8 инструкций) есть lw rs, off(base),
    а после — обратный переход; адрес таблицы восстанавливается по lui/addiu/ori базы.
    """
    tables: list[int] = []
    for v, o, s, f in img.segments:
        if not (f & _PF_X):
            continue
        count = s // 4
        ins = [struct.unpack_from("<I", img.data, o + k * 4)[0] for k in range(count) if o + k * 4 + 4 <= len(img.data)]

        def resolve_base(idx: int, reg: int) -> Optional[int]:
            hi = None
            for k in range(idx - 1, max(-1, idx - 64), -1):
                w = ins[k]
                op = w >> 26
                rs = (w >> 21) & 31
                rt = (w >> 16) & 31
                imm = w & 0xFFFF
                if rt != reg:
                    continue
                if op == 0x0F and rs == 0:  # lui reg, hi
                    high = imm << 16
                    if hi is None:
                        return high
                    if isinstance(hi, tuple):  # ("ori", lo)
                        return high | hi[1]
                    return (high + hi) & 0xFFFFFFFF  # hi = знаковый младший half от addiu
                elif op == 0x09 and rs == reg:  # addiu reg, reg, imm
                    if hi is None:
                        hi = imm - 0x10000 if imm & 0x8000 else imm
                        continue
                    return None
                elif op == 0x0D and rs == reg:  # ori reg, reg, imm
                    if hi is None:
                        hi = ("ori", imm)
                        continue
                    return None
                elif op in (0x23, 0x2F, 0x37, 0x1E) or (op == 0 and False):
                    return None
                else:
                    return None
            return hi if isinstance(hi, int) and hi > 0xFFFF else None

        for k in range(len(ins)):
            w = ins[k]
            if (w >> 26) != 0 or (w & 0x3F) != 0x09:  # jalr
                continue
            target_reg = (w >> 21) & 31
            lw_idx = None
            base_reg = None
            lw_off = 0
            for m in range(k - 1, max(-1, k - 9), -1):
                x = ins[m]
                if (x >> 26) == 0x23 and ((x >> 16) & 31) == target_reg:
                    lw_idx = m
                    base_reg = (x >> 21) & 31
                    lw_off = x & 0xFFFF
                    lw_off = lw_off - 0x10000 if lw_off & 0x8000 else lw_off
                    break
            if lw_idx is None:
                continue
            # обратная ветка цикла рядом
            loop = False
            for m in range(max(0, lw_idx - 4), min(len(ins), k + 6)):
                x = ins[m]
                op = x >> 26
                if op in (0x04, 0x05, 0x06, 0x07, 0x14, 0x15, 0x16, 0x17) or (op == 0x01):
                    off = x & 0xFFFF
                    if off & 0x8000:
                        loop = True
                        break
            if not loop:
                continue
            base = resolve_base(lw_idx, base_reg)
            if base is None:
                continue
            tables.append((base + lw_off) & 0xFFFFFFFF)
    return tables


def _table_from_address(img: _ElfImage, addr: int) -> list[int]:
    """Прочитать таблицу указателей, начиная с addr (пропуская ведущие 0/-1), до 0/-1/не-указателя."""
    code = img.exec_ranges()
    out: list[int] = []
    a = addr & ~3
    first = img.read_word(a)
    if first is None:
        return out
    # если указывает на начало (сентинел) — пропустить; если на конец — идти назад
    if first in (0, 0xFFFFFFFF):
        nxt = img.read_word(a + 4)
        prv = img.read_word(a - 4)
        if nxt is not None and _in_ranges(nxt, code):
            a += 4
        elif prv is not None and _in_ranges(prv, code):
            a -= 4
            while True:
                x = img.read_word(a)
                if x is None or not _in_ranges(x, code):
                    break
                out.append(x)
                a -= 4
            return out
        else:
            return out
    for _ in range(65536):
        x = img.read_word(a)
        if x is None or not _in_ranges(x, code):
            break
        out.append(x)
        a += 4
    return out


def find_ctor_entry_points(elf: Path, only_without_section_headers: bool = False) -> list[int]:
    """Эвристика: адреса конструкторов/колбэков из таблиц указателей в ELF.

    1) таблицы, ограниченные -1/0 (формат .ctors/.init_array gcc: -1 ... 0);
    2) таблицы, на которые ссылается цикл вида __do_global_ctors_aux (lw + jalr).
    Возвращает отсортированный список уникальных адресов. Не ELF -> [].
    """
    try:
        img = _ElfImage(Path(elf).read_bytes())
    except (OSError, ValueError, struct.error):
        return []
    if only_without_section_headers and img.has_section_headers:
        return []
    result: set[int] = set()
    for _addr, entries in _scan_bounded_tables(img):
        result.update(entries)
    for t in _ctor_loop_tables(img):
        result.update(_table_from_address(img, t))
    code = img.exec_ranges()
    return sorted(a for a in result if _in_ranges(a, code))


# ------------------------------------------------------------------- main entry

def _run_analyzer(project: GameProject, tc: Toolchain, out_toml: Path, progress) -> None:
    analyzer = Path(tc.ps2_analyzer)
    boot_elf = Path(project.disc.boot_elf)
    if not analyzer.is_file():
        raise LauncherError(f"Не найден ps2_analyzer: {analyzer}")
    cmd = [str(analyzer), str(boot_elf), str(out_toml)]
    _progress(progress, 0.1, "Запуск ps2_analyzer: " + " ".join(cmd))
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(project.dir),
            env=_toolchain_env(tc),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except OSError as exc:
        raise LauncherError(f"Не удалось запустить ps2_analyzer ({analyzer}): {exc}") from exc
    log = project.dir / "analyzer.log"
    stdout = proc.stdout.decode("utf-8", errors="replace")
    stderr = proc.stderr.decode("utf-8", errors="replace")
    try:
        log.write_text(stdout + ("\n--- stderr ---\n" + stderr if stderr else ""), encoding="utf-8")
    except OSError:
        pass
    if proc.returncode != 0:
        tail = (stderr or stdout).strip().splitlines()[-15:]
        raise LauncherError(
            f"ps2_analyzer завершился с кодом {proc.returncode}. Подробности: {log}\n" + "\n".join(tail)
        )
    if not out_toml.is_file():
        raise LauncherError(f"ps2_analyzer не создал файл конфигурации: {out_toml}")


def generate_config(project: GameProject, tc: Toolchain, progress: Optional[ProgressCb] = None) -> Path:
    """Сгенерировать <project.dir>/recomp.toml для ps2_recomp и вернуть путь к нему."""
    if project.disc is None or not project.disc.boot_elf:
        raise LauncherError("Образ диска ещё не извлечён: нет загрузочного ELF.")
    boot_elf = Path(project.disc.boot_elf)
    if not boot_elf.is_file():
        raise LauncherError(f"Загрузочный ELF не найден: {boot_elf}")
    project_dir = Path(project.dir)
    project_dir.mkdir(parents=True, exist_ok=True)
    output_dir = project_dir / OUTPUT_DIR_NAME
    output_dir.mkdir(parents=True, exist_ok=True)

    analyzer_toml = project_dir / ANALYZER_OUTPUT_NAME
    if analyzer_toml.exists():
        analyzer_toml.unlink()
    _run_analyzer(project, tc, analyzer_toml, progress)
    _progress(progress, 0.5, "Обработка конфигурации анализатора")

    try:
        doc = tomlkit.parse(_read_text(analyzer_toml))
    except Exception as exc:
        raise LauncherError(f"Анализатор создал некорректный TOML {analyzer_toml}: {exc}") from exc

    general = _general_table(doc)
    general["input"] = _toml_path(boot_elf, project_dir)
    general["output"] = _toml_path(output_dir, project_dir) + "/"

    disabled_lines = disable_smc_patches(doc)
    if disabled_lines:
        _progress(progress, 0.6, f"Отключено NOP-патчей самомодифицирующегося кода: {len(disabled_lines) - 1}")

    heuristic = find_ctor_entry_points(boot_elf)
    if heuristic:
        n = _add_entry_points_doc(doc, heuristic, comment=_HEURISTIC_COMMENT)
        _progress(progress, 0.7, f"Эвристика таблиц конструкторов: найдено {len(heuristic)}, добавлено {n}")

    learned = list(getattr(project, "learned_entry_points", None) or [])
    if learned:
        _add_entry_points_doc(doc, learned, comment="ps2launcher: обученные точки входа")

    overrides = project_dir / OVERRIDES_NAME
    if overrides.is_file():
        try:
            over = tomlkit.parse(_read_text(overrides))
        except Exception as exc:
            raise LauncherError(f"Не удалось разобрать файл переопределений {overrides}: {exc}") from exc
        merge_overrides(doc, over)
        _progress(progress, 0.85, f"Применены пользовательские переопределения: {overrides}")

    config_path = project_dir / CONFIG_NAME
    text = tomlkit.dumps(doc)
    if disabled_lines:
        if not text.endswith("\n"):
            text += "\n"
        text += "\n" + "\n".join(disabled_lines) + "\n"
    _write_text(config_path, text)
    project.config_toml = config_path
    project.output_dir = output_dir
    _progress(progress, 1.0, f"Конфигурация записана: {config_path}")
    return config_path
