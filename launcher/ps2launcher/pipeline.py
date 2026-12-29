"""Конвейер подготовки и запуска игры из образа пользователя."""
from __future__ import annotations

import copy
import hashlib
import importlib
import inspect
import json
import logging
import os
import re
import subprocess
import threading
import traceback
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

from .library import LOCK as LIBRARY_LOCK, Library, atomic_write_json, is_link, read_json, to_jsonable, validate_serial
from .models import GameProject, LauncherError, ProgressCb, StepResult, StepStatus, Toolchain

log = logging.getLogger(__name__)

LEARN_TIMEOUT = 60
STEPS = ("toolchain", "config", "recompile", "build", "learn")
LABELS = {
    "disc": "Чтение образа",
    "ownership": "Проверка прав на игру",
    "extract": "Извлечение образа",
    "add": "Добавление игры",
    "toolchain": "Проверка инструментов",
    "config": "Создание конфигурации",
    "recompile": "Рекомпиляция",
    "build": "Сборка",
    "learn": "Поиск отсутствующих функций",
    "play": "Запуск игры",
}
_STAMP_VERSION = 1
_HASH_LIMIT = 64 * 1024 * 1024
_LOG_LIMIT = 16 * 1024 * 1024

_registry_lock = threading.Lock()
_project_locks: dict[str, threading.Lock] = {}


class PipelineCancelled(LauncherError):
    """Пользователь отменил операцию."""


def _module(name: str):
    try:
        return importlib.import_module(f"{__package__}.{name}")
    except ImportError as exc:
        raise LauncherError(f"Не удалось загрузить модуль лаунчера «{name}»: {exc}") from exc


def project_lock(directory: Path) -> threading.Lock:
    key = os.path.normcase(os.path.abspath(directory))
    with _registry_lock:
        return _project_locks.setdefault(key, threading.Lock())


class _Cancellation:
    """Объединяет отмену самого конвейера и отмену отдельного вызова."""

    def __init__(self, *events):
        self.events = [e for e in events if e is not None]

    def is_set(self) -> bool:
        return any(e.is_set() for e in self.events)

    def set(self) -> None:
        for e in self.events:
            e.set()

    def clear(self) -> None:
        for e in self.events:
            e.clear()

    def wait(self, timeout: Optional[float] = None) -> bool:
        import time
        end = None if timeout is None else time.monotonic() + timeout
        while not self.is_set():
            remaining = 0.05 if end is None else min(0.05, end - time.monotonic())
            if remaining <= 0:
                return self.is_set()
            time.sleep(remaining)
        return True


def serial_from_cnf(cnf: dict) -> str:
    if not isinstance(cnf, dict):
        raise LauncherError("Не удалось прочитать SYSTEM.CNF: неожиданный формат данных.")
    values = {str(k).upper(): v for k, v in cnf.items()}
    serial = values.get("SERIAL")
    if isinstance(serial, str) and serial.strip():
        return validate_serial(serial.strip())
    boot = values.get("BOOT2")
    if not isinstance(boot, str) or not boot.strip():
        raise LauncherError("В SYSTEM.CNF отсутствует загрузочный файл PS2 (BOOT2).")
    boot = boot.strip()
    if len(boot) >= 2 and boot[0] == boot[-1] and boot[0] in ("'", '"'):
        boot = boot[1:-1].strip()
    prefix, colon, tail = boot.partition(":")
    if colon:
        if prefix.lower() not in ("cdrom", "cdrom0"):
            raise LauncherError(f"Некорректный путь загрузки в SYSTEM.CNF: {boot}")
        boot = tail
    parts = [p for p in re.split(r"[\\/]", boot) if p]
    if not parts or any(p in (".", "..") for p in parts):
        raise LauncherError(f"Некорректный путь загрузки в SYSTEM.CNF: {boot}")
    name = re.sub(r";\d+$", "", parts[-1].strip())
    if name.endswith(".") and name not in (".", "..") and not name.endswith(".."):
        name = name[:-1]
    return validate_serial(name)


def _digest(value: Any) -> str:
    data = json.dumps(to_jsonable(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _fingerprint(path: Optional[Path], *, content: bool = True, exclude: tuple[Path, ...] = ()) -> Any:
    """Содержимое небольших файлов; время изменения и размер крупных файлов."""
    if path is None:
        return None
    path = Path(path)
    try:
        st = path.stat()
    except FileNotFoundError:
        return {"path": str(path), "missing": True}
    if path.is_dir():
        h = hashlib.sha256()
        count = 0
        latest = 0
        excluded = {os.path.normcase(os.path.abspath(p)) for p in exclude}

        def fail(exc):
            raise exc

        for base, dirs, files in os.walk(path, onerror=fail, followlinks=False):
            base_path = Path(base)
            dirs[:] = sorted(
                d for d in dirs
                if not is_link(base_path / d)
                and os.path.normcase(os.path.abspath(base_path / d)) not in excluded
                and d not in (".git", "__pycache__")
            )
            for name in sorted(files):
                file = base_path / name
                if os.path.normcase(os.path.abspath(file)) in excluded:
                    continue
                fst = file.lstat()
                latest = max(latest, fst.st_mtime_ns)
                count += 1
                rel = file.relative_to(path).as_posix()
                if file.is_symlink():
                    info = ["link", os.readlink(file)]
                elif content and fst.st_size <= _HASH_LIMIT:
                    info = [_file_hash(file)]
                else:
                    info = [fst.st_size, fst.st_mtime_ns]
                h.update(json.dumps([rel, info], ensure_ascii=False).encode("utf-8"))
                h.update(b"\n")
        return {"path": str(path), "directory": True, "hash": h.hexdigest(), "count": count}

    result: dict[str, Any] = {"path": str(path), "size": st.st_size}
    if content and st.st_size <= _HASH_LIMIT:
        result["hash"] = _file_hash(path)
    else:
        result["mtime_ns"] = st.st_mtime_ns
    return result


def _supports(fn: Callable, name: str) -> bool:
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    p = sig.parameters.get(name)
    return p is not None and p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)


def _cancel_parameter(fn: Callable) -> Optional[str]:
    for name in ("cancel", "cancel_event", "cancelled", "stop_event"):
        if _supports(fn, name):
            return name
    return None


def _decode_bytes(data: bytes | str | None) -> str:
    if data is None:
        return ""
    if isinstance(data, str):
        return data
    return data.decode("utf-8", errors="replace")


class _Reporter:
    def __init__(self, pipeline: "Pipeline", step: str, callback: Optional[ProgressCb], path: Optional[Path]):
        self.pipeline = pipeline
        self.step = step
        self.callback = callback
        self.path = path
        self.lock = threading.RLock()
        self.closed = False
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            if is_link(path.parent) or is_link(path):
                raise LauncherError(f"Недопустимый путь журнала: {path}")
            path.write_text(
                f"{datetime.now().astimezone().isoformat(timespec='seconds')} "
                f"{LABELS.get(step, step)}\n",
                encoding="utf-8",
            )

    def write(self, text: str) -> None:
        if self.path is None or not text:
            return
        with self.lock:
            with self.path.open("a", encoding="utf-8", errors="replace", newline="\n") as f:
                f.write(text if text.endswith("\n") else text + "\n")

    def emit(self, fraction: Optional[float], message: str = "", step: Optional[str] = None) -> None:
        with self.lock:
            if message:
                self.write(str(message))
            if self.callback is not None:
                try:
                    with self.pipeline._progress_lock:
                        self.callback(step or self.step, fraction, str(message or ""))
                except PipelineCancelled:
                    raise
                except Exception:
                    log.exception("Ошибка в обработчике прогресса")

    def __call__(self, step: str, fraction: Optional[float], message: str = "") -> None:
        self.emit(fraction, message, self.step)


class _Operation:
    def __init__(self, pipeline: "Pipeline", progress: Optional[ProgressCb], cancel, project=None):
        self.pipeline = pipeline
        self.progress = progress
        if cancel is None or cancel is pipeline.cancel_event:
            self.cancel = pipeline.cancel_event
        else:
            self.cancel = _Cancellation(pipeline.cancel_event, cancel)
        self.project = project
        self.reporter: Optional[_Reporter] = None

    def check(self) -> None:
        if self.cancel.is_set():
            raise PipelineCancelled("Операция отменена пользователем.")

    def call(self, fn: Callable, *args, progress: bool = True, optional_progress: bool = False, **kwargs):
        self.check()
        if progress and (not optional_progress or _supports(fn, "progress")):
            kwargs["progress"] = self.reporter
        name = _cancel_parameter(fn)
        if name:
            kwargs[name] = self.cancel
        return fn(*args, **kwargs)

    def report(self, step: str, *, append_path: Optional[Path] = None) -> _Reporter:
        path = append_path
        if path is None and self.project is not None:
            path = Path(self.project.dir) / "logs" / f"pipeline-{step}.log"
        self.reporter = _Reporter(self.pipeline, step, self.progress, path)
        return self.reporter


def _runtime_fingerprint(project: GameProject, tc: Toolchain) -> Any:
    src = Path(tc.ps2recomp_src)
    h = hashlib.sha256()
    found = False

    def add(path: Path) -> None:
        nonlocal found
        try:
            st = path.stat()
        except FileNotFoundError:
            return
        found = True
        h.update(f"{path.relative_to(src).as_posix()}|{st.st_size}|{st.st_mtime_ns}".encode("utf-8"))
        h.update(b"\0")

    for name in ("CMakeLists.txt", "CMakePresets.json", "ps2xRuntime", "ps2xIOP", "ps2xTest", "cmake"):
        path = src / name
        if path.is_file():
            add(path)
        elif path.is_dir():
            for base, dirs, files in os.walk(path, followlinks=False):
                base_path = Path(base)
                dirs[:] = sorted(
                    d for d in dirs
                    if d not in (".git", "__pycache__", "build", "out", "launcher-games", "node_modules")
                    and not is_link(base_path / d)
                    and not (base_path / d / "CMakeCache.txt").exists()
                    and (base_path / d) != Path(project.dir)
                )
                for filename in sorted(files):
                    add(base_path / filename)
    return {"source": str(src), "hash": h.hexdigest() if found else None}


def _is_timeout(exc: BaseException) -> bool:
    seen = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, (subprocess.TimeoutExpired, TimeoutError)):
            return True
        if getattr(current, "timed_out", False) is True:
            return True
        # Current runner raises this LauncherError after stopping a timed-out game.
        if isinstance(current, LauncherError) and str(current).startswith("Время ожидания игры истекло"):
            return True
        current = current.__cause__ or current.__context__
    return False


def _log_candidates(project: GameProject) -> list[Path]:
    base = Path(project.dir)
    directories = [base, base / "logs", base / "log"]
    if project.disc is not None and project.disc.files_dir:
        directories.append(Path(project.disc.files_dir))
    result: dict[Path, None] = {}
    for directory in directories:
        try:
            entries = list(directory.iterdir())
        except FileNotFoundError:
            continue
        for path in entries:
            name = path.name.lower()
            if name.startswith("pipeline-") and directory == base / "logs":
                continue
            is_runner = name.startswith("run-") or name.startswith("runner") or name in (
                "ps2_log.txt", "stdout.log", "stderr.log", "game.log", "game-output.log"
            )
            if not is_runner:
                continue
            if (name.endswith(".log") or name.endswith(".txt")) and path.is_file() and not is_link(path):
                result[path] = None
    return list(result)


def _snapshot(project: GameProject) -> dict[Path, tuple]:
    result = {}
    for path in _log_candidates(project):
        st = path.stat()
        h = hashlib.sha256()
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        result[path] = (st.st_size, st.st_mtime_ns, st.st_ino, h.hexdigest())
    return result


def _read_log(path: Path, offset: int = 0) -> str:
    with path.open("rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        f.seek(max(offset, size - _LOG_LIMIT))
        data = f.read()
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            return data.decode("cp1251")
        except UnicodeDecodeError:
            return data.decode("utf-8", errors="replace")


def _new_logs(project: GameProject, before: dict[Path, tuple]) -> tuple[str, list[Path]]:
    texts = []
    paths = []
    candidates = sorted(_log_candidates(project), key=lambda p: (p.stat().st_mtime_ns, str(p)))
    for path in candidates:
        old = before.get(path)
        offset = 0
        if old is not None:
            st = path.stat()
            if (st.st_size, st.st_mtime_ns, st.st_ino) == old[:3]:
                continue
            if st.st_size >= old[0] and st.st_ino == old[2]:
                h = hashlib.sha256()
                remaining = old[0]
                with path.open("rb") as f:
                    while remaining:
                        chunk = f.read(min(1024 * 1024, remaining))
                        if not chunk:
                            break
                        h.update(chunk)
                        remaining -= len(chunk)
                if remaining == 0 and h.hexdigest() == old[3]:
                    offset = old[0]
        text = _read_log(path, offset)
        if text:
            texts.append(text)
            paths.append(path)
    return chr(10).join(texts), paths


class Pipeline:
    """Управляет подготовкой игр. Инструменты определяются при первом использовании."""

    def __init__(
        self,
        root: Path,
        tc: Optional[Toolchain] = None,
        *,
        cancel_event: Optional[threading.Event] = None,
    ):
        self.library = Library(root)
        self.root = self.library.root
        self.tc = tc
        self._explicit_tc = tc is not None
        self.cancel_event = cancel_event if cancel_event is not None else threading.Event()
        self._tc_lock = threading.RLock()
        self._progress_lock = threading.RLock()
        self.learn_timeout: float = LEARN_TIMEOUT

    def cancel(self) -> None:
        self.cancel_event.set()

    def reset_cancel(self) -> None:
        self.cancel_event.clear()

    @contextmanager
    def _exclusive(self, directory: Path):
        lock = project_lock(directory)
        if not lock.acquire(blocking=False):
            raise LauncherError(f"С игрой {Path(directory).name} уже выполняется другая операция.")
        try:
            yield
        finally:
            lock.release()

    def _toolchain(self, op: Optional[_Operation] = None) -> Toolchain:
        with self._tc_lock:
            if self.tc is None or (not self._explicit_tc and self.tc.problems):
                fn = _module("toolchain").detect_toolchain
                detected = op.call(fn, self.root, progress=False) if op else fn(self.root)
                if detected is None:
                    raise LauncherError("Не удалось обнаружить инструменты сборки.")
                self.tc = detected
            return self.tc

    def _validate_project(self, project: GameProject) -> Path:
        if not isinstance(project, GameProject):
            raise LauncherError("Ожидался проект игры.")
        directory = self.library.project_dir(project.serial)
        if os.path.normcase(os.path.abspath(project.dir)) != os.path.normcase(os.path.abspath(directory)):
            raise LauncherError(f"Проект {project.serial} не принадлежит этой библиотеке: {project.dir}")
        return directory

    def _check_extracted(self, project: GameProject) -> None:
        if self._stamp_path(project, "extraction-pending").exists():
            raise LauncherError("Предыдущее извлечение образа не завершено. Добавьте образ игры снова.")

    def _check_ownership(self, project: GameProject) -> None:
        self._check_extracted(project)
        own = project.ownership
        if own is None or own.confirmed_by_user is not True or own.serial != project.serial:
            raise LauncherError(
                "Нет подтверждения владения игрой. Добавьте образ снова и подтвердите, "
                "что являетесь владельцем оригинального диска."
            )
        records = _module("ownership").load_records(self.library.games_dir / "ownership.json")
        if not any(
            r.confirmed_by_user is True and r.serial == project.serial and r.sha256 == own.sha256
            for r in records
        ):
            raise LauncherError(
                "Подтверждение владения игрой не найдено в библиотеке. Добавьте образ игры снова."
            )

    def add_game(
        self,
        iso: Path,
        confirmed: bool,
        progress: Optional[ProgressCb] = None,
        *,
        cancel: Optional[threading.Event] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> GameProject:
        op = _Operation(self, progress, self._combine(cancel, cancel_event))
        op.report("disc")
        try:
            op.check()
            iso = Path(os.path.abspath(Path(iso).expanduser()))
            disc = _module("disc")
            op.reporter.emit(0.0, "Чтение SYSTEM.CNF…")
            serial = serial_from_cnf(op.call(disc.read_system_cnf, iso, progress=False))
            directory = self.library.project_dir(serial)

            with self._exclusive(directory):
                op.check()
                op.report("ownership")
                op.reporter.emit(0.0, "Проверка подтверждения владения игрой…")
                ownership = op.call(
                    _module("ownership").verify_ownership,
                    iso, serial, confirmed, self.library.games_dir / "ownership.json",
                    optional_progress=True,
                )
                if (
                    ownership is None
                    or ownership.confirmed_by_user is not True
                    or ownership.serial != serial
                ):
                    raise LauncherError("Владение игрой не подтверждено. Извлечение образа отменено.")

                op.check()
                try:
                    previous = self.library.get(serial)
                except LauncherError:
                    previous = None
                if previous is None:
                    previous = self.library.get_removed(serial)
                project = GameProject(serial=serial, dir=directory)
                if previous is not None:
                    project = copy.deepcopy(previous)
                    project.dir = directory

                same_image = (
                    previous is not None
                    and previous.ownership is not None
                    and previous.ownership.sha256 == ownership.sha256
                )
                directory.mkdir(parents=True, exist_ok=True)
                op.project = project
                op.report("extract")
                op.reporter.emit(0.0, f"Извлечение игры {serial}…")

                if not same_image:
                    self._invalidate(project, "config")
                    project.config_toml = None
                    project.output_dir = None
                    project.build_dir = None
                    project.exe = None
                    project.learned_entry_points = []

                pending = self._stamp_path(project, "extraction-pending")
                if not same_image:
                    atomic_write_json(pending, {"sha256": ownership.sha256})
                    (directory / "learned_entry_points.json").unlink(missing_ok=True)
                try:
                    info = op.call(disc.extract_disc, iso, directory)
                    if info is None:
                        raise LauncherError("Извлечение образа не вернуло сведения о диске.")
                    if info.serial != serial:
                        raise LauncherError(
                            f"Извлечённая игра {info.serial} не соответствует исходной игре {serial}."
                        )
                    op.check()
                except BaseException:
                    if not same_image:
                        self._invalidate(project, "config")
                    raise

                project.disc = info
                project.ownership = ownership
                extraction = self._stamp_path(project, "extraction")
                try:
                    old_extraction = read_json(extraction)
                except (OSError, ValueError):
                    old_extraction = None
                if not isinstance(old_extraction, dict) or old_extraction.get("sha256") != ownership.sha256:
                    self._invalidate(project, "config")

                self.library.save(project)
                atomic_write_json(extraction, {"version": _STAMP_VERSION, "sha256": ownership.sha256})
                pending.unlink(missing_ok=True)
                op.report("add")
                op.reporter.emit(1.0, f"Игра {serial} добавлена в библиотеку.")
                return project
        except PipelineCancelled:
            raise
        except LauncherError as exc:
            self._record_error(op, exc, traceback_text=False)
            raise
        except Exception as exc:
            self._record_error(op, exc, traceback_text=True)
            raise LauncherError(f"Не удалось добавить игру: {exc}") from exc

    def _combine(self, cancel, cancel_event):
        if cancel is not None and cancel_event is not None and cancel is not cancel_event:
            return _Cancellation(cancel, cancel_event)
        return cancel if cancel is not None else cancel_event

    @staticmethod
    def _record_error(op: _Operation, exc: BaseException, *, traceback_text: bool) -> None:
        if op.reporter is not None:
            try:
                text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)) if traceback_text else str(exc)
                op.reporter.write(text)
            except OSError:
                log.warning("Не удалось записать ошибку в журнал", exc_info=True)

    def _stamp_path(self, project: GameProject, step: str) -> Path:
        directory = Path(project.dir) / ".stamps"
        if is_link(directory):
            raise LauncherError(f"Каталог меток не должен быть символической ссылкой: {directory}")
        return directory / f"{step}.json"

    def _invalidate(self, project: GameProject, step: str) -> None:
        chain = ["config", "recompile", "build", "learn"]
        if step not in chain:
            return
        for name in chain[chain.index(step):]:
            self._stamp_path(project, name).unlink(missing_ok=True)

    def _tool(self, tc: Toolchain, *names: str) -> dict:
        return {name: _fingerprint(Path(getattr(tc, name)), content=False) for name in names}

    def _inputs(self, project: GameProject, tc: Toolchain, step: str) -> Any:
        disc = project.disc
        if disc is None:
            raise LauncherError("Образ игры ещё не извлечён.")
        if step == "config":
            return {
                "disc": disc,
                "boot": _fingerprint(disc.boot_elf),
                "image": project.ownership.sha256 if project.ownership else None,
                "analyzer": self._tool(tc, "ps2_analyzer"),
                "overrides": _fingerprint(Path(project.dir) / "overrides.toml"),
            }
        if step == "recompile":
            return {
                "boot": _fingerprint(disc.boot_elf),
                "config": _fingerprint(project.config_toml),
                "recompiler": self._tool(tc, "ps2_recomp"),
                "sidecar": _fingerprint(Path(project.dir) / "learned_entry_points.json"),
            }
        if step == "build":
            return {
                "generated": self._output(project, "recompile"),
                "config": _fingerprint(project.config_toml),
                "tools": self._tool(tc, "cmake", "ninja", "cc", "cxx"),
                "runtime": _runtime_fingerprint(project, tc),
            }
        if step == "learn":
            return {
                "exe": _fingerprint(project.exe),
                "config": _fingerprint(project.config_toml),
                "boot": _fingerprint(disc.boot_elf),
                "run": project.run,
            }
        raise ValueError(step)

    def _output_path(self, project: GameProject, step: str) -> Optional[Path]:
        value = {
            "config": project.config_toml,
            "recompile": project.output_dir,
            "build": project.exe,
            "learn": project.exe,
        }.get(step)
        return Path(value) if value is not None else None

    def _output(self, project: GameProject, step: str) -> Any:
        path = self._output_path(project, step)
        if path is None:
            return None
        exclude: tuple[Path, ...] = ()
        if step == "recompile":
            base = Path(project.dir)
            excluded = [base / n for n in ("logs", ".stamps", "build", "bin", "host", "disc")]
            if project.disc:
                excluded.append(Path(project.disc.files_dir))
            exclude = tuple(excluded)
        return _fingerprint(path, exclude=exclude)

    def _exists(self, project: GameProject, step: str) -> bool:
        path = self._output_path(project, step)
        if path is None:
            return False
        return path.is_dir() if step == "recompile" else path.is_file()

    def _fresh(self, project: GameProject, tc: Toolchain, step: str) -> bool:
        path = self._stamp_path(project, step)
        try:
            stamp = read_json(path)
        except FileNotFoundError:
            return False
        except (OSError, ValueError):
            return False
        if not isinstance(stamp, dict) or stamp.get("version") != _STAMP_VERSION:
            return False
        if not self._exists(project, step):
            return False
        if stamp.get("inputs") != _digest(self._inputs(project, tc, step)):
            return False
        output_path = self._output_path(project, step)
        if stamp.get("path") != str(output_path):
            return False
        output = self._output(project, step)
        if stamp.get("output") == _digest(output):
            return True
        # Preserve manual edits to the recompiler configuration; later steps
        # still detect those edits through their own input fingerprints.
        if step == "config" and output_path is not None and output_path.is_file():
            return True
        return False

    def _write_stamp(self, project: GameProject, tc: Toolchain, step: str) -> None:
        path = self._output_path(project, step)
        if not self._exists(project, step):
            raise LauncherError(
                f"Этап «{LABELS[step]}» не создал ожидаемый результат"
                + (f": {path}" if path else ".")
            )
        output = self._output(project, step)
        atomic_write_json(
            self._stamp_path(project, step),
            {
                "version": _STAMP_VERSION,
                "step": step,
                "inputs": _digest(self._inputs(project, tc, step)),
                "path": str(path),
                "output": _digest(output),
                "mtime_ns": path.stat().st_mtime_ns,
            },
        )

    def _save(self, op: _Operation) -> None:
        project = op.project
        with LIBRARY_LOCK:
            try:
                saved = self.library.get(project.serial)
            except LauncherError:
                saved = None
            initial = getattr(op, "saved_run", None)
            if saved is not None and initial is not None and saved.run != initial:
                project.run = copy.deepcopy(saved.run)
            self.library.save(project)
            op.saved_run = copy.deepcopy(project.run)

    def _execute(self, op: _Operation, tc: Toolchain, step: str) -> None:
        project = op.project
        op.check()
        # Invalidate only this step now. Downstream steps compare their own
        # inputs, so an identical regenerated config need not rebuild everything.
        # However, a failed upstream step must prevent use of stale downstream data.
        self._stamp_path(project, step).unlink(missing_ok=True)
        self._stamp_path(project, "learn").unlink(missing_ok=True)

        if step == "config":
            value = op.call(_module("configgen").generate_config, project, tc)
            attr = "config_toml"
        elif step == "recompile":
            value = op.call(_module("build").recompile, project, tc)
            attr = "output_dir"
        elif step == "build":
            value = op.call(_module("build").build_runner, project, tc)
            attr = "exe"
        else:
            raise ValueError(step)

        if value is None:
            value = getattr(project, attr)
        if not isinstance(value, (str, os.PathLike)) or not os.fspath(value):
            raise LauncherError(f"Этап «{LABELS[step]}» не вернул путь к результату.")
        setattr(project, attr, Path(value))
        self._write_stamp(project, tc, step)
        self._save(op)

    def _learn(self, op: _Operation, tc: Toolchain) -> list[int]:
        project = op.project
        learn = _module("learn")
        main_reporter = op.reporter
        errors: list[BaseException] = []

        def rebuild() -> bool:
            try:
                op.check()
                for step in ("recompile", "build"):
                    op.check()
                    # Keep a single learning log, while forwarding progress under
                    # the actual rebuilding stage name would confuse some clients.
                    self._stamp_path(project, step).unlink(missing_ok=True)
                    self._execute(op, tc, step)
                return True
            except BaseException as exc:
                errors.append(exc)
                raise

        def run() -> str:
            op.check()
            before = _snapshot(project)
            lines: list[str] = []
            size = 0
            lock = threading.Lock()

            def capture(step: str, fraction: Optional[float], message: str = "") -> None:
                nonlocal size
                if message:
                    with lock:
                        lines.append(str(message))
                        size += len(str(message))
                        while size > _LOG_LIMIT and len(lines) > 1:
                            size -= len(lines.pop(0))
                if main_reporter is not None:
                    main_reporter(step, fraction, message)
                # The runner stops its process when the progress callback raises.
                op.check()

            timed_out = False
            result = None
            extra = ""
            try:
                result = self._run_for_learning(op, tc, capture)
            except Exception as exc:
                if not _is_timeout(exc):
                    raise
                timed_out = True
                if isinstance(exc, subprocess.TimeoutExpired):
                    extra = "\n".join(
                        t for t in (_decode_bytes(exc.output), _decode_bytes(exc.stderr)) if t
                    )
                main_reporter.emit(None, "Пробный запуск завершён по истечении времени ожидания.")

            op.check()
            if result is not None and not isinstance(result, int):
                # Defensive handling if a runner returns a process despite wait=True.
                if hasattr(result, "wait"):
                    try:
                        result = result.wait(timeout=self.learn_timeout)
                    except subprocess.TimeoutExpired:
                        timed_out = True
                        result.terminate()
                        try:
                            result.wait(timeout=3)
                        except subprocess.TimeoutExpired:
                            result.kill()
                            result.wait()

            file_text, paths = _new_logs(project, before)
            captured = "\n".join(lines)
            if file_text:
                text = file_text
                # A runner may report additional messages only through progress.
                if captured and any(
                    address not in learn.parse_missing_functions(file_text)
                    for address in learn.parse_missing_functions(captured)
                ):
                    text += "\n" + captured
                main_reporter.write(file_text)
                for path in paths:
                    main_reporter.write(f"Журнал запуска игры: {path}")
            else:
                text = captured
            if extra and extra not in text:
                text = (text + "\n" + extra).strip("\n")
                main_reporter.write(extra)

            if isinstance(result, int) and result != 0 and not timed_out:
                if learn.parse_missing_functions(text):
                    main_reporter.emit(
                        None, f"Игра завершилась с кодом {result}; обнаружены отсутствующие функции."
                    )
                else:
                    raise LauncherError(
                        f"Пробный запуск игры завершился с кодом {result}. "
                        "Отсутствующие функции в журнале не найдены."
                    )
            return text

        self._stamp_path(project, "learn").unlink(missing_ok=True)
        try:
            learned = op.call(learn.learn_loop, project, tc, rebuild, run)
            if errors:
                raise errors[0]
            op.check()
            if learned:
                known = set(project.learned_entry_points)
                for address in learned:
                    if address not in known:
                        project.learned_entry_points.append(address)
                        known.add(address)

            # Ensure the final binary corresponds to the final learned configuration.
            if not self._fresh(project, tc, "recompile"):
                rebuild()
            elif not self._fresh(project, tc, "build"):
                self._execute(op, tc, "build")
            op.check()

            if self._exists(project, "config"):
                # Learning may have changed recomp.toml; record the resulting file.
                config_stamp = self._stamp_path(project, "config")
                if config_stamp.is_file():
                    self._write_stamp(project, tc, "config")
            self._save(op)
            self._write_stamp(project, tc, "learn")
            return list(learned or [])
        finally:
            op.reporter = main_reporter

    def _run_for_learning(self, op: _Operation, tc: Toolchain, capture):
        op.check()
        fn = _module("runner").run_game
        kwargs = dict(wait=True, timeout=self.learn_timeout, progress=capture)
        name = _cancel_parameter(fn)
        if name:
            kwargs[name] = op.cancel
        return fn(op.project, tc, **kwargs)

    def prepare(
        self,
        project: GameProject,
        progress: Optional[ProgressCb] = None,
        learn: bool = True,
        force: bool = False,
        *,
        sources_only: bool = False,
        cancel: Optional[threading.Event] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> list[StepResult]:
        op = _Operation(self, progress, self._combine(cancel, cancel_event))
        results: list[StepResult] = []
        try:
            directory = self._validate_project(project)
            with self._exclusive(directory):
                op.project = project
                try:
                    saved = self.library.get(project.serial)
                except LauncherError:
                    saved = None
                op.saved_run = copy.deepcopy(saved.run if saved is not None else project.run)
                self._prepare(op, results, learn=learn, force=force, sources_only=sources_only)
        except Exception as exc:
            # Locking or project validation failed before any step could run.
            message = f"Не удалось подготовить игру: {exc}"
            results.append(StepResult("toolchain", StepStatus.FAILED, message, None))
        return results

    def _prepare(self, op: _Operation, results: list[StepResult], *, learn: bool, force: bool, sources_only: bool = False) -> None:
        project = op.project
        tc = None

        for step in STEPS:
            if sources_only and step == 'build':
                break
            reporter = None
            try:
                reporter = op.report(step)
                op.check()

                if step == "learn" and not learn:
                    message = "Поиск отсутствующих функций отключён."
                    reporter.emit(1.0, message)
                    results.append(StepResult(step, StepStatus.SKIPPED, message, reporter.path))
                    continue

                if step != "toolchain" and not force and self._fresh(project, tc, step):
                    message = f"{LABELS[step]}: результат актуален, этап пропущен."
                    reporter.emit(1.0, message)
                    results.append(StepResult(step, StepStatus.SKIPPED, message, reporter.path))
                    continue

                reporter.emit(0.0, f"{LABELS[step]}…")
                if step == "toolchain":
                    self._check_ownership(project)
                    if project.disc is None:
                        raise LauncherError("Образ игры ещё не извлечён. Добавьте игру снова.")
                    if project.disc.serial != project.serial:
                        raise LauncherError("Данные извлечённого диска не соответствуют серийному номеру игры.")
                    if not Path(project.disc.boot_elf).is_file():
                        raise LauncherError(f"Не найден загрузочный ELF: {project.disc.boot_elf}")
                    tc = self._toolchain(op)
                    if tc.problems:
                        raise LauncherError(
                            "Инструменты сборки не готовы: " + "; ".join(str(p) for p in tc.problems)
                        )
                    if force:
                        self._invalidate(project, "config")
                    message = "Инструменты сборки готовы."
                elif step == "learn":
                    learned = self._learn(op, tc)
                    message = f"Поиск функций завершён. Добавлено новых точек входа: {len(learned)}."
                else:
                    self._execute(op, tc, step)
                    message = f"{LABELS[step]}: готово."

                reporter.emit(1.0, message)
                results.append(StepResult(step, StepStatus.OK, message, reporter.path))
            except Exception as exc:
                cancelled = isinstance(exc, PipelineCancelled) or (
                    op.cancel.is_set() and "cancel" in type(exc).__name__.lower()
                )
                if not cancelled and op.cancel.is_set() and isinstance(exc, InterruptedError):
                    cancelled = True
                if cancelled:
                    message = f"Операция отменена на этапе «{LABELS[step]}»."
                else:
                    message = f"Ошибка на этапе «{LABELS[step]}»: {exc}"
                self._record_error(op, exc, traceback_text=not cancelled and not isinstance(exc, LauncherError))

                if step in ("config", "recompile", "build", "learn"):
                    # Keep whatever state the underlying module managed to save.
                    try:
                        self._save(op)
                    except Exception as save_exc:
                        message += f" Не удалось сохранить проект: {save_exc}"

                path = reporter.path if reporter is not None else None
                if path is not None:
                    message += f" Журнал: {path}"
                if reporter is not None:
                    try:
                        reporter.emit(None, message)
                    except Exception:
                        pass
                results.append(StepResult(step, StepStatus.FAILED, message, path))
                return

        # Cancellation requested during the final step must not be reported as success.
        if op.cancel.is_set() and results:
            last = results[-1]
            message = "Операция отменена пользователем."
            if last.log_file:
                message += f" Журнал: {last.log_file}"
            results[-1] = StepResult(last.name, StepStatus.FAILED, message, last.log_file)

    def play(self, project: GameProject) -> subprocess.Popen:
        directory = self._validate_project(project)
        with self._exclusive(directory):
            try:
                self._check_ownership(project)
                if not project.exe or not Path(project.exe).is_file():
                    raise LauncherError("Игра ещё не собрана. Сначала выполните подготовку игры.")
                # A failed rebuild invalidates these stamps; don't launch a partial build.
                for step in ("config", "recompile", "build"):
                    stamp = self._stamp_path(project, step)
                    if (directory / ".stamps").is_dir() and not stamp.is_file():
                        raise LauncherError(
                            "Предыдущая подготовка игры не завершена. Подготовьте игру снова."
                        )
                tc = self._toolchain()
                if tc.problems:
                    raise LauncherError(
                        "Инструменты запуска не готовы: " + "; ".join(str(p) for p in tc.problems)
                    )
                fn = _module("runner").run_game
                kwargs: dict[str, Any] = {"wait": False}
                name = _cancel_parameter(fn)
                if name:
                    kwargs[name] = self.cancel_event
                process = fn(project, tc, **kwargs)
                if process is None or isinstance(process, int):
                    raise LauncherError("Запуск игры не вернул процесс.")
                return process
            except LauncherError:
                raise
            except Exception as exc:
                raise LauncherError(f"Не удалось запустить игру: {exc}") from exc
