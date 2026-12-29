"""Локальная библиотека игровых проектов."""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import stat
import tempfile
import threading
import time
import types
import typing
from dataclasses import MISSING, fields, is_dataclass
from enum import Enum
from pathlib import Path, PurePath, PureWindowsPath
from typing import Any, Optional, Union

from .models import DiscInfo, GameProject, LauncherError, Region, RunOptions

log = logging.getLogger(__name__)
SCHEMA_VERSION = 1
LOCK = threading.RLock()
_RESERVED = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {
    f"{prefix}{n}" for prefix in ("COM", "LPT") for n in "123456789¹²³"
}


def validate_serial(serial: str) -> str:
    if (
        not isinstance(serial, str)
        or not serial
        or len(serial) > 128
        or serial in (".", "..")
        or serial[-1] in ". "
        or serial[0].isspace()
        or re.search(r'[<>:"/\\|?*\x00-\x1f\x7f]', serial)
        or serial.split(".", 1)[0].rstrip(" ").upper() in _RESERVED
    ):
        raise LauncherError(f"Недопустимый серийный номер игры: {serial!r}")
    return serial


def is_link(path: Path) -> bool:
    path = Path(path)
    if path.is_symlink():
        return True
    is_junction = getattr(path, "is_junction", None)
    return bool(is_junction and is_junction())


def replace_file(src: str | Path, dst: Path) -> None:
    for attempt in range(20):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if os.name != "nt" or attempt == 19:
                raise
            time.sleep(0.05)


def to_jsonable(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return {f.name: to_jsonable(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, Enum):
        return to_jsonable(value.value)
    if isinstance(value, PurePath):
        return str(value)
    if isinstance(value, dict):
        return {str(k): to_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [to_jsonable(v) for v in value]
    return value


def atomic_write_json(path: Path, data: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as out:
            json.dump(to_jsonable(data), out, ensure_ascii=False, indent=2)
            out.write("\n")
            out.flush()
            os.fsync(out.fileno())
        replace_file(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


def read_json(path: Path) -> Any:
    for attempt in range(20):
        try:
            return json.loads(Path(path).read_text(encoding="utf-8-sig"))
        except PermissionError:
            if os.name != "nt" or attempt == 19:
                raise
            time.sleep(0.05)


def _decode(value: Any, tp: Any) -> Any:
    origin = typing.get_origin(tp)
    args = typing.get_args(tp)
    if origin in (Union, types.UnionType):
        if value is None and type(None) in args:
            return None
        last: Exception | None = None
        for arg in args:
            if arg is type(None):
                continue
            try:
                return _decode(value, arg)
            except (ValueError, TypeError, KeyError) as exc:
                last = exc
        raise ValueError(f"Несовместимое значение: {value!r}") from last
    if tp is Path:
        if not isinstance(value, str) or not value:
            raise ValueError("Ожидался путь")
        return Path(value)
    if isinstance(tp, type) and is_dataclass(tp):
        if not isinstance(value, dict):
            raise ValueError("Ожидался объект JSON")
        hints = typing.get_type_hints(tp)
        result = {}
        for f in fields(tp):
            if f.name in value:
                result[f.name] = _decode(value[f.name], hints[f.name])
            elif f.default is MISSING and f.default_factory is MISSING:
                if tp is DiscInfo and f.name == "region":
                    result[f.name] = Region.UNKNOWN
                else:
                    raise ValueError(f"Отсутствует поле {f.name}")
        return tp(**result)
    if isinstance(tp, type) and issubclass(tp, Enum):
        try:
            return tp(value)
        except ValueError:
            if isinstance(value, str):
                for member in tp:
                    if value.upper() in (str(member.value).upper(), member.name.upper()):
                        return member
            if tp is Region:
                return Region.UNKNOWN
            raise
    if origin is list:
        if not isinstance(value, list):
            raise ValueError("Ожидался список")
        return [_decode(v, args[0] if args else Any) for v in value]
    if origin is dict:
        if not isinstance(value, dict):
            raise ValueError("Ожидался словарь")
        k, v = args or (Any, Any)
        return {_decode(a, k): _decode(b, v) for a, b in value.items()}
    if tp is Any:
        return value
    if tp is bool:
        if type(value) is not bool:
            raise ValueError("Ожидалось логическое значение")
        return value
    if tp is int:
        if type(value) is int:
            return value
        if isinstance(value, str):
            return int(value, 0)
        raise ValueError("Ожидалось целое число")
    if tp is str:
        if not isinstance(value, str):
            raise ValueError("Ожидалась строка")
        return value
    return value


def _relocate(value: Any, old: Optional[str], new: Path) -> Any:
    """Переносит внутренние пути, если пользователь переместил всю библиотеку."""
    if isinstance(value, Path):
        if old is None:
            return value if value.is_absolute() else new / value
        try:
            return new / value.relative_to(Path(old))
        except ValueError:
            pass
        # A project saved on Windows may be read with Windows separators.
        if "\\" in old or re.match(r"^[A-Za-z]:", old):
            try:
                rel = PureWindowsPath(str(value)).relative_to(PureWindowsPath(old))
                return new.joinpath(*rel.parts)
            except ValueError:
                return value
        if not value.is_absolute():
            return new / value
        return value
    if is_dataclass(value) and not isinstance(value, type):
        for f in fields(value):
            setattr(value, f.name, _relocate(getattr(value, f.name), old, new))
        return value
    if isinstance(value, list):
        return [_relocate(v, old, new) for v in value]
    return value


def project_from_dict(data: Any, directory: Path) -> GameProject:
    directory = Path(directory)
    if not isinstance(data, dict):
        raise LauncherError("Файл проекта должен содержать объект JSON.")
    if isinstance(data.get("project"), dict) and "serial" not in data:
        data = data["project"]
    data = dict(data)
    for old, new in (
        ("config", "config_toml"),
        ("options", "run"),
        ("executable", "exe"),
        ("generated_dir", "output_dir"),
    ):
        if new not in data and old in data:
            data[new] = data[old]
    serial = validate_serial(data.get("serial") or directory.name)
    if os.path.normcase(serial) != os.path.normcase(directory.name):
        raise LauncherError(
            f"Серийный номер {serial} не соответствует каталогу {directory.name}."
        )
    project = GameProject(serial=serial, dir=directory)
    hints = typing.get_type_hints(GameProject)

    for f in fields(GameProject):
        if f.name in ("serial", "dir") or f.name not in data:
            continue
        value = data[f.name]
        try:
            if f.name == "run" and isinstance(value, dict):
                # Preserve valid settings individually if an older file is partial.
                options = RunOptions()
                option_hints = typing.get_type_hints(RunOptions)
                for opt in fields(RunOptions):
                    if opt.name in value:
                        try:
                            setattr(options, opt.name, _decode(value[opt.name], option_hints[opt.name]))
                        except (ValueError, TypeError, KeyError):
                            log.warning("Пропущена некорректная настройка запуска: %s", opt.name)
                project.run = options
                continue
            if value is None and f.name in ("run", "learned_entry_points"):
                continue
            if f.name == "learned_entry_points" and isinstance(value, list):
                entries = []
                for item in value:
                    try:
                        entry = _decode(item, int)
                    except (ValueError, TypeError):
                        log.warning("Пропущена некорректная точка входа: %r", item)
                        continue
                    if entry not in entries:
                        entries.append(entry)
                project.learned_entry_points = entries
                continue
            setattr(project, f.name, _decode(value, hints[f.name]))
        except (ValueError, TypeError, KeyError) as exc:
            log.warning("Пропущено некорректное поле проекта %s: %s", f.name, exc)

    old_dir = data.get("dir")
    if not isinstance(old_dir, str) or not old_dir:
        old_dir = None
    # Ownership metadata retains the original path of the ISO supplied by the user.
    ownership = project.ownership
    project.ownership = None
    project.dir = directory
    if old_dir is None or old_dir != str(directory):
        for f in fields(GameProject):
            if f.name != "dir":
                setattr(project, f.name, _relocate(getattr(project, f.name), old_dir, directory))
    project.ownership = ownership
    return project


def _same_path(a: Path, b: Path) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def _remove_readonly(func, path, exc):
    # Windows read-only attribute on files extracted from disc images.
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        func(path)
    except OSError:
        raise exc


class Library:
    def __init__(self, root: Path):
        self.root = Path(os.path.abspath(Path(root).expanduser()))
        self.games_dir = self.root / "launcher-games"
        self._lock = LOCK

    def project_dir(self, serial: str) -> Path:
        validate_serial(serial)
        directory = self.games_dir / serial
        if is_link(self.games_dir) or is_link(directory):
            raise LauncherError(f"Каталог игры не должен быть символической ссылкой: {directory}")
        return directory

    def list(self) -> list[GameProject]:
        with self._lock:
            if not self.games_dir.is_dir():
                return []
            result = []
            try:
                entries = sorted(self.games_dir.iterdir(), key=lambda p: p.name.casefold())
            except OSError as exc:
                raise LauncherError(f"Не удалось прочитать библиотеку {self.games_dir}: {exc}") from exc
            for entry in entries:
                if not entry.is_dir() or is_link(entry):
                    continue
                if not (entry / "project.json").is_file():
                    continue
                try:
                    project = self.get(entry.name)
                except LauncherError as exc:
                    log.warning("%s", exc)
                    continue
                if project is not None:
                    result.append(project)
            return result

    def get(self, serial: str) -> Optional[GameProject]:
        with self._lock:
            directory = self.project_dir(serial)
            path = directory / "project.json"
            try:
                if is_link(path):
                    raise LauncherError(f"Файл проекта не должен быть символической ссылкой: {path}")
                data = read_json(path)
            except FileNotFoundError:
                return None
            except (OSError, ValueError, UnicodeError) as exc:
                raise LauncherError(f"Не удалось прочитать проект {path}: {exc}") from exc
            try:
                return project_from_dict(data, directory)
            except LauncherError:
                raise
            except (ValueError, TypeError, KeyError) as exc:
                raise LauncherError(f"Файл проекта повреждён: {path}: {exc}") from exc

    def save(self, project: GameProject) -> Path:
        with self._lock:
            directory = self.project_dir(project.serial)
            if project.dir is None or str(project.dir) in ("", "."):
                project.dir = directory
            elif not _same_path(Path(project.dir), directory):
                raise LauncherError(
                    f"Каталог проекта {project.dir} должен совпадать с {directory}."
                )
            path = directory / "project.json"
            data = {"schema_version": SCHEMA_VERSION, **to_jsonable(project)}
            try:
                atomic_write_json(path, data)
                (directory / "project.removed.json").unlink(missing_ok=True)
            except (OSError, TypeError, ValueError) as exc:
                raise LauncherError(f"Не удалось сохранить проект {path}: {exc}") from exc
            return path

    def remove(self, serial: str, delete_files: bool = False) -> bool:
        """Удаляет запись; файлы игры удаляются только при delete_files=True."""
        with self._lock:
            directory = self.project_dir(serial)
            path = directory / "project.json"
            import sys
            pipeline = sys.modules.get(__package__ + ".pipeline")
            if pipeline is not None and pipeline.project_lock(directory).locked():
                raise LauncherError(
                    f"Нельзя удалить игру {serial}: с ней сейчас выполняется другая операция."
                )
            try:
                existed = path.is_file()
                if delete_files:
                    if not directory.exists():
                        return False
                    # An ISO stored inside the project is user-provided data. Keep it.
                    kept_iso: set[Path] = set()
                    records = []
                    for name in ("project.json", "project.removed.json"):
                        try:
                            meta = read_json(directory / name)
                        except (OSError, ValueError):
                            continue
                        if isinstance(meta, dict):
                            if isinstance(meta.get("project"), dict) and "serial" not in meta:
                                meta = meta["project"]
                            for key in ("disc", "ownership"):
                                part = meta.get(key)
                                if isinstance(part, dict) and isinstance(part.get("iso_path"), str):
                                    records.append(Path(part["iso_path"]))
                    store = self.games_dir / "ownership.json"
                    try:
                        owned = read_json(store)
                        if isinstance(owned, dict):
                            for rec in owned.get("records", []):
                                if isinstance(rec, dict) and isinstance(rec.get("iso_path"), str):
                                    records.append(Path(rec["iso_path"]))
                    except (OSError, ValueError):
                        pass
                    resolved = directory.resolve()
                    for iso in records:
                        try:
                            iso.resolve().relative_to(resolved)
                        except ValueError:
                            continue
                        if iso.exists():
                            kept_iso.add(iso)
                    if kept_iso:
                        raise LauncherError(
                            "В каталоге проекта находится исходный образ игры. "
                            "Переместите образ перед удалением файлов: "
                            + ", ".join(str(p) for p in sorted(kept_iso))
                        )
                    shutil.rmtree(directory, onexc=_remove_readonly)
                    return True
                if not existed:
                    return False
                # Retain metadata so adding the game again can recover user settings.
                replace_file(path, directory / "project.removed.json")
                return True
            except OSError as exc:
                raise LauncherError(f"Не удалось удалить игру {serial}: {exc}") from exc

    def get_removed(self, serial: str) -> Optional[GameProject]:
        with self._lock:
            directory = self.project_dir(serial)
            path = directory / "project.removed.json"
            try:
                return project_from_dict(read_json(path), directory)
            except (OSError, ValueError, LauncherError):
                return None
