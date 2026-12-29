"""Streaming extraction of user-supplied PS2 ISO9660 disc images (DVD and CD)."""
from __future__ import annotations

import os
import re
import stat
import uuid
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO, Iterator, Optional

from .models import DiscInfo, LauncherError, ProgressCb, Region

_SECTOR = 2048
_CHUNK = 1024 * 1024
_MAX_CNF = 1024 * 1024
_MAX_DIR = 64 * 1024 * 1024
_MAX_ENTRIES = 500_000
_MAX_DEPTH = 64
_SYNC = b"\x00" + b"\xff" * 10 + b"\x00"
_VERSION = re.compile(r";(\d+)$")
_INVALID_CHARS = set('<>:"/\\|?*')
_RESERVED = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {
    f"{prefix}{n}" for prefix in ("COM", "LPT") for n in "123456789¹²³"
}
_PREFIX_REGIONS = {
    "SLUS": Region.NTSC_U, "SCUS": Region.NTSC_U,
    "SLPS": Region.NTSC_J, "SLPM": Region.NTSC_J, "SCPS": Region.NTSC_J,
    "SLES": Region.PAL, "SCES": Region.PAL,
}


@dataclass
class _Entry:
    path: tuple[str, ...]
    is_dir: bool
    extents: list[tuple[int, int]] = field(default_factory=list)
    version: int = 0
    associated: bool = False
    raw_base: str = ""

    @property
    def size(self) -> int:
        return sum(length for _, length in self.extents)

    @property
    def display(self) -> str:
        return "/".join(self.path)


def _u16(data: bytes, off: int) -> int:
    return int.from_bytes(data[off:off + 2], "little")


def _u32(data: bytes, off: int) -> int:
    return int.from_bytes(data[off:off + 4], "little")


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def _corrupt(detail: str) -> LauncherError:
    return LauncherError(f"Образ диска повреждён или обрезан: {detail}")


def _unsupported_message(path: Path, head: bytes) -> str:
    formats = (
        (b"MComprHD", "CHD"),
        (b"CISO", "CSO"),
        (b"ZISO", "ZSO"),
        (b"PK\x03\x04", "ZIP"),
        (b"7z\xbc\xaf\x27\x1c", "7z"),
        (b"Rar!", "RAR"),
        (b"\x1f\x8b", "GZIP"),
        (b"\x28\xb5\x2f\xfd", "ZSTD"),
    )
    for magic, name in formats:
        if head.startswith(magic):
            return (f"Файл «{path}» — сжатый образ или архив {name}. "
                    f"Сначала преобразуйте или распакуйте его в ISO.")
    if path.suffix.lower() == ".cue":
        return f"Файл «{path}» — описание CUE. Укажите сам образ диска ISO или BIN."
    return (f"Файл «{path}» не является образом диска PS2: "
            f"файловая система ISO9660 не найдена. Укажите ISO игры для PlayStation 2.")


class _Image:
    def __init__(self, path: Path, f: BinaryIO):
        self.path = path
        self.f = f
        f.seek(0, os.SEEK_END)
        self.file_size = f.tell()
        self.raw = False
        self.block_size = _SECTOR
        self.pvd = b""
        self.logical_size = self.file_size
        self._detect()

    def _physical(self, pos: int, size: int) -> bytes:
        self.f.seek(pos)
        return self.f.read(size)

    @staticmethod
    def _decode_raw(data: bytes, sector: int) -> bytes:
        if len(data) < 2352:
            raise _corrupt(f"сектор {sector} прочитан не полностью.")
        if data[:12] != _SYNC:
            raise _corrupt(f"неверный заголовок сектора CD {sector}.")
        mode = data[15]
        if mode == 1:
            return data[16:16 + _SECTOR]
        if mode == 2:
            if data[18] & 0x20:
                raise LauncherError(
                    f"Сектор CD {sector} записан в формате Mode 2 Form 2, "
                    f"который не поддерживается для файлов ISO9660.")
            return data[24:24 + _SECTOR]
        raise _corrupt(f"неизвестный режим сектора CD {sector}.")

    def _read_linear(self, pos: int, size: int) -> bytes:
        if size == 0:
            return b""
        if pos < 0 or pos + size > self.logical_size:
            raise _corrupt("данные выходят за пределы файла образа.")
        if not self.raw:
            data = self._physical(pos, size)
            if len(data) != size:
                raise _corrupt("неожиданный конец файла.")
            return data
        first = pos // _SECTOR
        last = (pos + size - 1) // _SECTOR
        count = last - first + 1
        blob = self._physical(first * 2352, count * 2352)
        if len(blob) != count * 2352:
            raise _corrupt("неожиданный конец файла CD.")
        out = b"".join(
            self._decode_raw(blob[i * 2352:(i + 1) * 2352], first + i)
            for i in range(count)
        )
        start = pos - first * _SECTOR
        return out[start:start + size]

    def _find_pvd(self) -> tuple[Optional[bytes], bool]:
        udf = False
        for sector in range(16, 16 + 128):
            pos = sector * _SECTOR
            if pos + _SECTOR > self.logical_size:
                break
            try:
                d = self._read_linear(pos, _SECTOR)
            except LauncherError:
                break
            ident = d[1:6]
            if ident in (b"BEA01", b"NSR02", b"NSR03"):
                udf = True
            if ident == b"CD001":
                if d[0] == 1:
                    return d, udf
                if d[0] == 255:
                    break
            elif ident not in (b"BEA01", b"NSR02", b"NSR03", b"TEA01", b"CDW02"):
                break
        return None, udf

    def _detect(self) -> None:
        head = self._physical(0, 16)
        pvd, udf = self._find_pvd()
        if pvd is None and head[:12] == _SYNC:
            self.raw = True
            self.logical_size = (self.file_size // 2352) * _SECTOR
            pvd, udf = self._find_pvd()
        if pvd is None:
            if udf:
                raise LauncherError(
                    f"Образ «{self.path}» содержит только UDF без ISO9660. "
                    f"Обычно диски PlayStation 2 содержат ISO9660; "
                    f"проверьте, что это образ игры PS2.")
            raise LauncherError(_unsupported_message(self.path, head))
        block = _u16(pvd, 128)
        if block not in (512, 1024, 2048) or (self.raw and block != 2048):
            raise _corrupt(f"неподдерживаемый размер логического блока {block}.")
        self.block_size = block
        self.pvd = pvd

    @property
    def title(self) -> Optional[str]:
        value = _decode(self.pvd[40:72]).strip(" \x00")
        return value or None

    def chunks(self, entry: _Entry) -> Iterator[bytes]:
        step = (512 * _SECTOR) if self.raw else _CHUNK
        for offset, length in entry.extents:
            done = 0
            while done < length:
                n = min(step, length - done)
                yield self._read_linear(offset + done, n)
                done += n

    def head(self, entry: _Entry, count: int) -> bytes:
        result = bytearray()
        for offset, length in entry.extents:
            need = count - len(result)
            if need <= 0:
                break
            n = min(need, length)
            result += self._read_linear(offset, n)
        return bytes(result)

    def record(self, rec: bytes, parent: tuple[str, ...]) -> tuple[bytes, _Entry, int]:
        if len(rec) < 34:
            raise _corrupt("слишком короткая запись каталога.")
        name_len = rec[32]
        if 33 + name_len > len(rec):
            raise _corrupt("имя файла выходит за пределы записи каталога.")
        ident = rec[33:33 + name_len]
        flags = rec[25]
        extent = _u32(rec, 2) + rec[1]
        length = _u32(rec, 10)
        offset = extent * self.block_size
        if length and (rec[26] or rec[27]):
            name = _decode(ident)
            raise LauncherError(
                f"Файл «{'/'.join(parent + (name,))}» записан с чередованием секторов ISO9660, "
                f"которое не поддерживается.")
        if length and offset + length > self.logical_size:
            raise _corrupt(f"файл «{'/'.join(parent + (_decode(ident),))}» "
                           f"выходит за пределы образа.")
        entry = _Entry(parent, bool(flags & 0x02), [(offset, length)],
                       associated=bool(flags & 0x04))
        return ident, entry, flags

    def root(self) -> _Entry:
        rec = self.pvd[156:190]
        if len(rec) != 34 or rec[0] < 34:
            raise _corrupt("не найдена запись корневого каталога.")
        _, entry, _ = self.record(rec, ())
        if not entry.is_dir:
            raise _corrupt("корневая запись не является каталогом.")
        return entry

    def list_dir(self, directory: _Entry) -> list[_Entry]:
        if directory.size > _MAX_DIR:
            raise _corrupt(f"слишком большой каталог «{directory.display or '/'}».")
        data = b"".join(self.chunks(directory))
        result: list[_Entry] = []
        pending: Optional[tuple[bytes, _Entry]] = None
        pos = 0
        while pos < len(data):
            length = data[pos]
            if length == 0:
                # Directory records never cross a logical block boundary.
                pos = (pos // self.block_size + 1) * self.block_size
                continue
            if pos + length > len(data):
                raise _corrupt(f"запись каталога «{directory.display or '/'}» обрезана.")
            rec = data[pos:pos + length]
            pos += length
            ident, entry, flags = self.record(rec, directory.path)
            if ident in (b"\x00", b"\x01"):
                if pending is not None:
                    raise _corrupt("прервана цепочка частей файла.")
                continue
            if pending is not None:
                prev_ident, prev = pending
                if prev_ident != ident or prev.is_dir != entry.is_dir:
                    raise _corrupt("нарушена последовательность частей файла.")
                prev.extents.extend(entry.extents)
                entry = prev
            if flags & 0x80:
                pending = (ident, entry)
                continue
            pending = None
            raw = _decode(ident)
            version = 0
            base = raw
            m = _VERSION.search(raw)
            if m:
                base = raw[:m.start()]
                version = int(m.group(1))
            name = base
            if not entry.is_dir and name.endswith(".") and name not in (".", ".."):
                # ISO9660 writes names without an extension with a trailing dot.
                if not name.endswith(".."):
                    name = name[:-1]
            _validate_name(name, directory.path, raw)
            entry.path = directory.path + (name,)
            entry.version = version
            entry.raw_base = base
            result.append(entry)
        if pending is not None:
            raise _corrupt("не завершена цепочка частей файла.")

        unique: dict[str, _Entry] = {}
        for entry in result:
            key = entry.path[-1].casefold()
            old = unique.get(key)
            if old is None:
                unique[key] = entry
                continue
            if old.associated != entry.associated:
                if old.associated:
                    unique[key] = entry
                continue
            if (not old.is_dir and not entry.is_dir
                    and old.raw_base == entry.raw_base
                    and old.version != entry.version):
                if entry.version > old.version:
                    unique[key] = entry
                continue
            raise LauncherError(
                f"В образе есть конфликтующие имена файлов: «{old.display}» и «{entry.display}». "
                f"Их нельзя одновременно извлечь в Windows.")
        return list(unique.values())

    def lookup(self, parts: list[str]) -> Optional[_Entry]:
        current = self.root()
        for part in parts:
            if not current.is_dir:
                return None
            wanted = _normalize_lookup(part)
            match = None
            children = self.list_dir(current)
            for child in children:
                if child.path[-1].casefold() == wanted.casefold():
                    match = child
                    break
            if match is None:
                # A real file name may differ only in a trailing dot.
                for child in children:
                    if child.raw_base.casefold() == _strip_version(part).casefold():
                        match = child
                        break
            if match is None:
                return None
            current = match
        return current

    def walk(self) -> Iterator[_Entry]:
        root = self.root()
        seen = {tuple(root.extents)}
        stack: list[Iterator[_Entry]] = [iter(self.list_dir(root))]
        count = 0
        while stack:
            try:
                entry = next(stack[-1])
            except StopIteration:
                stack.pop()
                continue
            count += 1
            if count > _MAX_ENTRIES:
                raise _corrupt("слишком много файлов и каталогов.")
            yield entry
            if entry.is_dir:
                key = tuple(entry.extents)
                if key in seen:
                    raise _corrupt(f"цикл или повторная ссылка на каталог «{entry.display}».")
                seen.add(key)
                if len(entry.path) > _MAX_DEPTH:
                    raise _corrupt("слишком большая вложенность каталогов.")
                stack.append(iter(self.list_dir(entry)))


def _strip_version(name: str) -> str:
    return _VERSION.sub("", name)


def _normalize_lookup(name: str) -> str:
    base = _strip_version(name)
    if base.endswith(".") and base not in (".", "..") and not base.endswith(".."):
        base = base[:-1]
    return base


def _validate_name(name: str, parent: tuple[str, ...], raw: str) -> None:
    bad = (
        not name or name in (".", "..")
        or name.endswith((" ", "."))
        or any(c in _INVALID_CHARS or ord(c) < 32 for c in name)
        or name.split(".", 1)[0].rstrip(" ").upper() in _RESERVED
    )
    if bad:
        where = "/".join(parent) or "/"
        raise LauncherError(
            f"Недопустимое или небезопасное имя файла в образе: {raw!r} (каталог {where}).")


@contextmanager
def _open(iso: Path) -> Iterator[_Image]:
    path = Path(iso)
    try:
        f = path.open("rb")
    except FileNotFoundError as e:
        raise LauncherError(f"Образ диска не найден: {path}") from e
    except OSError as e:
        raise LauncherError(f"Не удалось открыть образ диска «{path}»: {e}") from e
    try:
        yield _Image(path, f)
    finally:
        f.close()


def _parse_cnf(data: bytes) -> dict[str, str]:
    data = data.replace(b"\x00", b"\n")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    result: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith(("#", ";")):
            continue
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().upper()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1].strip()
        if key and key in result and result[key] != value:
            raise LauncherError(f"SYSTEM.CNF содержит противоречивые значения параметра {key}.")
        if key:
            result[key] = value
    return result


def _boot_path(value: str) -> list[str]:
    m = re.match(r"(?is)^cdrom0?\s*:\s*(.*)$", value)
    if not m:
        raise LauncherError(
            f"Некорректный путь загрузки в SYSTEM.CNF: «{value}». "
            f"Ожидается путь вида cdrom0:\\SCES_503.54;1.")
    tail = m.group(1).strip().replace("\\", "/")
    parts = [p for p in tail.split("/") if p]
    if not parts or any(p in (".", "..") or ":" in p or
                        any(ord(c) < 32 for c in p) for p in parts):
        raise LauncherError(f"Недопустимый путь загрузочного файла в SYSTEM.CNF: «{value}».")
    return parts


def _load_cnf(image: _Image) -> dict[str, str]:
    cnf = image.lookup(["SYSTEM.CNF"])
    if cnf is None or cnf.is_dir:
        if image.lookup(["PSX.EXE"]) is not None:
            raise LauncherError(
                f"Образ «{image.path}» похож на игру для первой PlayStation (PS1), а не для PS2.")
        raise LauncherError(
            f"Образ «{image.path}» не является диском игры PS2: "
            f"в корне не найден SYSTEM.CNF.")
    if cnf.size > _MAX_CNF:
        raise _corrupt("SYSTEM.CNF имеет слишком большой размер.")
    config = _parse_cnf(b"".join(image.chunks(cnf)))
    boot = config.get("BOOT2", "")
    if not boot:
        if config.get("BOOT"):
            raise LauncherError(
                f"Образ «{image.path}» — игра для первой PlayStation (PS1): "
                f"в SYSTEM.CNF есть BOOT, но нет BOOT2. Нужен образ игры PS2.")
        raise LauncherError(
            f"Образ «{image.path}» не является диском игры PS2: "
            f"в SYSTEM.CNF отсутствует загрузочный параметр BOOT2.")
    _boot_path(boot)
    return config


def _region(serial: str, vmode: Optional[str]) -> Region:
    m = re.match(r"^([A-Za-z]{4})(?:[_\-]|\d|$)", serial)
    if m:
        region = _PREFIX_REGIONS.get(m.group(1).upper())
        if region is not None:
            return region
    mode = (vmode or "").strip().upper().replace("_", "-")
    if mode == "PAL" or mode.startswith("PAL-"):
        return Region.PAL
    if mode in ("NTSC-J", "NTSCJ", "NTSC-JP", "NTSC-JPN", "JAPAN"):
        return Region.NTSC_J
    if mode in ("NTSC", "NTSC-U", "NTSCU", "NTSC-US", "NTSC-UC"):
        return Region.NTSC_U
    return Region.UNKNOWN


def _boot_elf(image: _Image, config: dict[str, str]) -> _Entry:
    value = config["BOOT2"]
    entry = image.lookup(_boot_path(value))
    if entry is None:
        raise LauncherError(
            f"Загрузочный файл «{value}», указанный в SYSTEM.CNF, не найден в образе.")
    if entry.is_dir:
        raise LauncherError(f"Загрузочный путь «{value}» указывает на каталог, а не на ELF-файл.")
    if image.head(entry, 4) != b"\x7fELF":
        raise LauncherError(
            f"Загрузочный файл «{entry.display}» не является ELF: "
            f"отсутствует сигнатура ELF.")
    return entry


def read_system_cnf(iso: Path) -> dict:
    """Return SYSTEM.CNF values with upper-case keys without extracting the disc."""
    try:
        with _open(Path(iso)) as image:
            return _load_cnf(image)
    except OSError as e:
        raise LauncherError(f"Не удалось прочитать образ диска «{iso}»: {e}") from e


def _is_link(path: Path) -> bool:
    try:
        st = path.lstat()
    except FileNotFoundError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    is_junction = getattr(os.path, "isjunction", None)
    return bool(is_junction and is_junction(path))


class _Destination:
    def __init__(self, root: Path):
        self.root = root
        self.mapping: dict[tuple[str, ...], Path] = {(): root}
        self.listings: dict[Path, dict[str, Path]] = {}

    def resolve(self, parts: tuple[str, ...]) -> Path:
        if parts in self.mapping:
            return self.mapping[parts]
        parent = self.resolve(parts[:-1])
        if parent not in self.listings:
            listing: dict[str, Path] = {}
            if parent.is_dir() and not _is_link(parent):
                with os.scandir(parent) as it:
                    for item in it:
                        listing.setdefault(item.name.casefold(), parent / item.name)
            self.listings[parent] = listing
        name = parts[-1]
        listing = self.listings[parent]
        key = name.casefold()
        exact = parent / name
        path = listing.get(key, exact)
        if key in listing and path.name != name and os.path.lexists(exact):
            path = exact
        if _is_link(path):
            raise LauncherError(
                f"Нельзя извлечь файлы: путь «{path}» является символической ссылкой или соединением.")
        listing.setdefault(key, path)
        self.mapping[parts] = path
        return path


class _Progress:
    def __init__(self, cb: Optional[ProgressCb]):
        self.cb = cb
        self.total = 0
        self.done = 0
        self.last = 0.0
        self.highest = 0.0

    def emit(self, fraction: Optional[float], message: str = "", force: bool = True) -> None:
        if self.cb is None:
            return
        now = time.monotonic()
        if force or now - self.last >= 0.1:
            self.last = now
            self.cb("disc", fraction, message)

    def advance(self, n: int) -> None:
        self.done += n
        fraction = min(0.99, 0.02 + 0.97 * self.done / self.total) if self.total else 0.02
        fraction = self.highest = max(self.highest, fraction)
        self.emit(fraction, force=False)


def _identical(image: _Image, entry: _Entry, target: Path, progress: _Progress) -> bool:
    if not target.exists() or target.stat().st_size != entry.size:
        return False
    with target.open("rb") as existing:
        for chunk in image.chunks(entry):
            if existing.read(len(chunk)) != chunk:
                return False
            progress.advance(len(chunk))
        return existing.read(1) == b""


def _write_file(image: _Image, entry: _Entry, target: Path, progress: _Progress) -> None:
    tmp = target.parent / f".ps2-{uuid.uuid4().hex}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    fd = os.open(tmp, flags, 0o666)
    try:
        with os.fdopen(fd, "wb") as out:
            for chunk in image.chunks(entry):
                out.write(chunk)
                progress.advance(len(chunk))
        os.replace(tmp, target)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def extract_disc(iso: Path, out_dir: Path, progress: ProgressCb | None = None) -> DiscInfo:
    """Extract the whole disc into out_dir/disc and return information about the game."""
    iso = Path(iso)
    out_dir = Path(out_dir)
    report = _Progress(progress)
    report.emit(0.0, "Чтение образа диска…")

    # Keep callback failures separate so cancellation is never reported as a disc error.
    class _CallbackError(Exception):
        def __init__(self, original: BaseException):
            self.original = original

    if progress is not None:
        def guarded(step: str, fraction: Optional[float], message: str) -> None:
            try:
                progress(step, fraction, message)
            except BaseException as e:
                raise _CallbackError(e) from None
        report.cb = guarded

    try:
        with _open(iso) as image:
            config = _load_cnf(image)
            boot = _boot_elf(image, config)
            entries = list(image.walk())
            boot_key = tuple(p.casefold() for p in boot.path)
            boot_entry = next(
                (e for e in entries if tuple(p.casefold() for p in e.path) == boot_key), None)
            if boot_entry is None or boot_entry.is_dir:
                raise LauncherError(f"Загрузочный файл «{boot.display}» не найден в дереве диска.")

            files_dir = out_dir / "disc"
            dest = _Destination(files_dir)
            if _is_link(files_dir):
                raise LauncherError(f"Каталог извлечения «{files_dir}» является символической ссылкой.")
            if files_dir.exists() and not files_dir.is_dir():
                raise LauncherError(f"Путь «{files_dir}» существует и не является каталогом.")
            files_dir.mkdir(parents=True, exist_ok=True)

            # Validate all destination paths before changing any extracted file.
            targets: list[tuple[_Entry, Path]] = []
            source = iso.resolve()
            for entry in entries:
                target = dest.resolve(entry.path)
                if target.resolve() == source:
                    raise LauncherError(
                        f"Извлечение перезаписало бы исходный образ диска: {iso}")
                if os.path.lexists(target):
                    if entry.is_dir and not target.is_dir():
                        raise LauncherError(f"Путь «{target}» должен быть каталогом, но это файл.")
                    if not entry.is_dir and not target.is_file():
                        raise LauncherError(f"Путь «{target}» должен быть файлом, но это каталог "
                                            f"или специальный объект.")
                targets.append((entry, target))

            files = sum(1 for e in entries if not e.is_dir)
            report.total = sum(e.size for e in entries if not e.is_dir)
            report.emit(0.02, f"Извлечение диска: файлов — {files}.")
            skipped = 0
            written = 0
            for entry, target in targets:
                if entry.is_dir:
                    target.mkdir(exist_ok=True)
                    continue
                start = report.done
                if _identical(image, entry, target, report):
                    skipped += 1
                    continue
                # If a comparison failed midway, don't count those bytes twice.
                report.done = start
                _write_file(image, entry, target, report)
                written += 1

            serial = boot_entry.path[-1]
            vmode = config.get("VMODE") or None
            info = DiscInfo(
                iso_path=iso,
                serial=serial,
                region=_region(serial, vmode),
                boot_elf=dest.resolve(boot_entry.path),
                files_dir=files_dir,
                title=image.title,
                vmode=vmode,
            )
        report.emit(1.0, f"Извлечение завершено: записано {written}, без изменений {skipped}.")
        return info
    except _CallbackError as e:
        raise e.original
    except OSError as e:
        raise LauncherError(f"Не удалось извлечь образ диска «{iso}»: {e}") from e
