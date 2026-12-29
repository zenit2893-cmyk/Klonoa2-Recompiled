"""Lazy, defensive adapter around the launcher's backend modules."""
from __future__ import annotations

import copy
import importlib
import inspect
import os
import sys
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from ..models import LauncherError

WINDOWS_DEFAULT_ROOT = r"D:\ps2 рекомпиляций"


def default_root() -> str:
    if sys.platform == "win32":
        return WINDOWS_DEFAULT_ROOT
    return str(Path.home() / "PS2RecompLauncher")


def _load(name: str):
    try:
        return importlib.import_module(f"ps2launcher.{name}")
    except Exception as exc:
        raise LauncherError(f"Модуль «{name}» недоступен: {exc}") from exc


def _get(name: str, attr: str):
    mod = _load(name)
    try:
        return getattr(mod, attr)
    except AttributeError as exc:
        raise LauncherError(f"В модуле «{name}» отсутствует «{attr}».") from exc


def describe_error(exc: BaseException) -> str:
    text = str(exc)
    if isinstance(exc, LauncherError):
        return text or type(exc).__name__
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__


class Cancelled(LauncherError):
    pass


def is_cancel_error(exc: BaseException) -> bool:
    name = type(exc).__name__.lower()
    return "cancel" in name


def prepare_call(fn, items):
    """Bind named arguments without calling fn.

    items: (aliases, value, required). The first arguments are positional
    counterparts; the binding is resolved before the call so that an internal
    TypeError never causes a second invocation.
    """
    if not callable(fn):
        raise LauncherError("Требуемая функция бэкенда недоступна.")
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        sig = None
    if sig is None:
        args = [v for _, v, req in items if req or v is not None]
        return lambda: fn(*args)

    params = [
        p for p in sig.parameters.values()
        if p.kind not in (p.VAR_POSITIONAL, p.VAR_KEYWORD)
    ]
    varkw = any(p.kind == p.VAR_KEYWORD for p in sig.parameters.values())
    assigned = {}
    extra = {}

    # First pass: exact names.
    unmatched = []
    for idx, item in enumerate(items):
        aliases, value, required = item
        match = next((p for a in aliases for p in params if p.name == a and p.name not in assigned), None)
        if match is None:
            unmatched.append((idx, item))
        else:
            assigned[match.name] = value

    # Second pass: differently named positional parameters, in order.
    for idx, (aliases, value, required) in unmatched:
        candidate = None
        if idx < len(params):
            p = params[idx]
            known = {a for names, _, _ in items for a in names}
            if p.name not in assigned and p.name not in known:
                candidate = p
        if candidate is not None:
            assigned[candidate.name] = value
        elif varkw:
            extra[aliases[0]] = value
        elif required:
            raise LauncherError(
                f"Функция «{getattr(fn, '__name__', fn)}» не поддерживает параметр «{aliases[0]}»."
            )

    args = []
    kwargs = dict(extra)
    positional = True
    for p in params:
        if p.name in assigned:
            if positional and p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD):
                args.append(assigned[p.name])
            elif p.kind == p.POSITIONAL_ONLY:
                raise LauncherError("Не удалось сопоставить позиционные параметры.")
            else:
                kwargs[p.name] = assigned[p.name]
        else:
            if positional and p.kind == p.POSITIONAL_ONLY:
                if p.default is not p.empty:
                    args.append(p.default)
                else:
                    positional = False
            else:
                positional = False
    try:
        sig.bind(*args, **kwargs)
    except TypeError as exc:
        raise LauncherError(f"Несовместимый интерфейс «{getattr(fn, '__name__', fn)}»: {exc}") from exc
    return lambda: fn(*args, **kwargs)


def normalize_env(known) -> dict[str, str]:
    """Accept dicts, sequences of names or sequences of (name, description)."""
    result: dict[str, str] = {}
    if not known:
        return result
    try:
        if isinstance(known, Mapping):
            for k, v in known.items():
                if isinstance(v, str):
                    desc = v
                elif isinstance(v, Mapping):
                    desc = str(v.get("description") or v.get("desc") or v.get("help") or dict(v))
                else:
                    desc = str(getattr(v, "description", None) or v or "")
                result[str(k)] = desc
        else:
            for entry in known:
                if isinstance(entry, str):
                    result[entry] = ""
                elif isinstance(entry, (tuple, list)) and entry:
                    result[str(entry[0])] = " — ".join(str(x) for x in entry[1:])
                elif hasattr(entry, "name"):
                    result[str(entry.name)] = str(getattr(entry, "description", "") or "")
    except TypeError:
        pass
    return result


@dataclass
class WorkspaceState:
    root: Path
    projects: list = field(default_factory=list)
    toolchain: object | None = None
    problems: list[str] = field(default_factory=list)
    library_error: str = ""
    known_env: dict[str, str] = field(default_factory=dict)
    planned_steps: list[str] = field(default_factory=list)


class CancelControl:
    """Thread-safe cancellation, including the period before Pipeline exists."""

    def __init__(self):
        self.lock = threading.Lock()
        self.requested = False
        self.pipeline = None

    def attach(self, pipeline):
        with self.lock:
            self.pipeline = pipeline
            event = getattr(pipeline, "cancel_event", None)
            if event is not None:
                event.clear()
                if self.requested:
                    event.set()
            if self.requested:
                raise Cancelled("Операция отменена.")

    def cancel(self) -> bool:
        with self.lock:
            if self.pipeline is not None:
                event = getattr(self.pipeline, "cancel_event", None)
                if event is None:
                    return False
                self.requested = True
                event.set()
                return True
            self.requested = True
            return True


class RealBackend:
    demo = False

    def __init__(self, root: Path):
        self.root = Path(root)
        self.library = None
        self.toolchain = None

    def _library(self):
        if self.library is None:
            self.library = _get("library", "Library")(self.root)
        return self.library

    def consent_text(self) -> str:
        text = _get("ownership", "CONSENT_TEXT_RU")
        if not isinstance(text, str) or not text.strip():
            raise LauncherError("Текст подтверждения прав пуст; добавление игры невозможно.")
        return text

    def projects(self) -> list:
        data = self._library().list()
        if data is None:
            return []
        if isinstance(data, Mapping):
            data = data.values()
        return list(data)

    def refresh(self) -> WorkspaceState:
        state = WorkspaceState(self.root)
        try:
            state.projects = self.projects()
        except Exception as exc:
            state.library_error = describe_error(exc)
        try:
            state.toolchain = _get("toolchain", "detect_toolchain")(self.root)
            if state.toolchain is None:
                raise LauncherError("Проверка инструментов не вернула результат.")
            problems = getattr(state.toolchain, "problems", []) or []
            state.problems = [problems] if isinstance(problems, str) else [str(p) for p in problems]
        except Exception as exc:
            state.toolchain = None
            state.problems = [describe_error(exc)]
        self.toolchain = state.toolchain
        state.planned_steps = self.planned_steps()
        try:
            state.known_env = normalize_env(_get("runner", "KNOWN_ENV"))
            state.known_env.update(normalize_env(getattr(_load("runner"), "FORK_ENV", {})))
        except Exception:
            state.known_env = {}
        return state

    def get(self, serial: str):
        project = self._library().get(serial)
        if project is None:
            raise LauncherError(f"Игра {serial} не найдена в библиотеке.")
        return project

    def _pipeline(self, control: CancelControl | None = None):
        tc = self.toolchain
        if tc is None:
            tc = _get("toolchain", "detect_toolchain")(self.root)
            self.toolchain = tc
        pipeline = _get("pipeline", "Pipeline")(self.root, tc)
        if control is not None:
            control.attach(pipeline)
        return pipeline

    def add_game(self, iso: Path, confirmed: bool, progress, control: CancelControl):
        if confirmed is not True:
            raise LauncherError("Необходимо подтвердить право на использование образа.")
        pipeline = self._pipeline(control)
        call = prepare_call(getattr(pipeline, "add_game", None), [
            (("iso", "iso_path"), Path(iso), True),
            (("confirmed",), True, True),
            (("progress", "progress_cb", "on_progress", "callback"), progress, False),
        ])
        return call()

    def prepare(self, serial: str, progress, control: CancelControl, learn=True, force=False):
        project = self.get(serial)
        pipeline = self._pipeline(control)
        call = prepare_call(getattr(pipeline, "prepare", None), [
            (("project", "game"), project, True),
            (("progress", "progress_cb", "on_progress", "callback"), progress, True),
            (("learn",), bool(learn), False),
            # Never silently ignore a request for a full rebuild.
            (("force",), bool(force), bool(force)),
        ])
        return call()

    def planned_steps(self) -> list[str]:
        try:
            steps = getattr(_load("pipeline"), "STEPS", ())
            return [str(s) for s in steps]
        except Exception:
            return []

    def play(self, serial: str):
        project = self.get(serial)
        pipeline = self._pipeline()
        play = getattr(pipeline, "play", None)
        if not callable(play):
            raise LauncherError("Запуск игры недоступен в этой версии конвейера.")
        return play(project)

    def save_run_options(self, serial: str, options):
        project = self.get(serial)
        updated = copy.deepcopy(project)
        updated.run = copy.deepcopy(options)
        self._library().save(updated)
        return updated

    def remove(self, serial: str):
        remove = getattr(self._library(), "remove", None)
        if not callable(remove):
            raise LauncherError("Удаление из библиотеки недоступно.")
        return remove(serial)

    def list_logs(self, project, previous: list[Path]) -> list[tuple[str, Path]]:
        found: dict[str, Path] = {}
        base = Path(project.dir)

        def add(p):
            if p is None:
                return
            p = Path(p)
            try:
                if p.is_file():
                    found[str(p)] = p
            except OSError:
                pass

        for p in previous:
            add(p)

        # Only look at shallow launcher directories; skip extracted disc trees
        # and generated sources, which can contain thousands of files.
        dirs = [(base, 0), (base / "logs", 1), (base / "log", 1)]
        if getattr(project, "build_dir", None):
            dirs.append((Path(project.build_dir), 1))
        dirs.append((base / "build", 1))
        disc = getattr(project, "disc", None)
        if disc is not None and getattr(disc, "files_dir", None):
            dirs.append((Path(disc.files_dir), 1))
        for d, depth in dirs:
            try:
                if not d.is_dir():
                    continue
                with os.scandir(d) as entries:
                    for i, entry in enumerate(entries):
                        if i >= 3000:
                            break
                        try:
                            name = entry.name.lower()
                            if entry.is_file() and (
                                name.endswith((".log", ".log.txt")) or name == "ps2_log.txt"
                                or ".log." in name
                                or (d.name.lower() in ("logs", "log") and name.endswith((".txt", ".jsonl")))
                            ):
                                add(Path(entry.path))
                        except OSError:
                            continue
            except OSError:
                continue

        def mtime(p: Path):
            try:
                return p.stat().st_mtime
            except OSError:
                return 0

        paths = sorted(found.values(), key=mtime, reverse=True)
        result = []
        for p in paths:
            try:
                label = str(p.relative_to(base))
            except ValueError:
                label = str(p)
            result.append((label, p))
        return result

    def read_log(self, path: Path) -> str:
        limit = 512 * 1024
        p = Path(path)
        with p.open("rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            start = max(0, size - limit)
            f.seek(start)
            data = f.read(limit)
        try:
            start_data = data
            if start:
                while start_data and (start_data[0] & 0xC0) == 0x80:
                    start_data = start_data[1:]
            text = start_data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("utf-8", errors="replace")
        if start:
            text = "… Показаны последние 512 КиБ журнала …" + chr(10) + text
        return text


def enum_value(v) -> str:
    if v is None:
        return ""
    return str(getattr(v, "value", v))


def project_title(project) -> str:
    disc = getattr(project, "disc", None)
    return str(getattr(disc, "title", None) or getattr(project, "serial", "Без названия"))


def project_region(project) -> str:
    disc = getattr(project, "disc", None)
    region = enum_value(getattr(disc, "region", None))
    return "неизвестен" if not region or region == "UNKNOWN" else region


def project_status(project, running=False) -> str:
    if running:
        return "запускается"
    if getattr(project, "exe", None):
        return "собрано"
    if getattr(project, "config_toml", None):
        return "сконфигурировано"
    return "извлечено"
