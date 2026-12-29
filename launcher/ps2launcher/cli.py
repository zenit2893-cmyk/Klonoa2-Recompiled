"""Command-line interface for PS2 Recomp Launcher."""
from __future__ import annotations

import argparse
import copy
import importlib
import inspect
import os
import re
import subprocess
import sys
import threading
import traceback
from collections.abc import Mapping
from enum import Enum
from pathlib import Path

from . import __version__
from .models import LauncherError, RunOptions, StepStatus


def _load(name: str):
    try:
        return importlib.import_module(f".{name}", __package__)
    except ImportError as exc:
        raise LauncherError(
            f"Не удалось загрузить модуль ps2launcher.{name}: {exc}. "
            "Проверьте установку лаунчера и его зависимостей."
        ) from exc


def _translate(text: str) -> str:
    patterns = [
        (r"^the following arguments are required: (.*)$", r"не указаны обязательные аргументы: \1"),
        (r"^unrecognized arguments: (.*)$", r"неизвестные аргументы: \1"),
        (r"^argument (.+?): expected one argument$", r"для аргумента \1 требуется значение"),
        (r"^argument (.+?): invalid choice: (.*?) \(choose from (.*)\)$", r"аргумент \1: недопустимое значение \2 (допустимо: \3)"),
        (r"^ambiguous option: (.*?) could match (.*)$", r"неоднозначный параметр: \1 (подходят: \2)"),
        (r"^argument (.+?): ignored explicit argument (.*)$", r"аргумент \1: лишнее значение \2"),
    ]
    for pattern, repl in patterns:
        text = re.sub(pattern, repl, text)
    return text


class Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("add_help", False)
        super().__init__(*args, **kwargs)
        self.add_argument("-h", "--help", action="help", help="показать эту справку и выйти")

    def format_help(self) -> str:
        return self._localize(super().format_help())

    def format_usage(self) -> str:
        return self._localize(super().format_usage())

    @staticmethod
    def _localize(text: str) -> str:
        text = re.sub(r"^usage:", "использование:", text, flags=re.M)
        text = text.replace("\npositional arguments:\n", "\nпозиционные аргументы:\n")
        text = text.replace("\noptions:\n", "\nпараметры:\n")
        text = text.replace("\noptional arguments:\n", "\nпараметры:\n")
        return text

    def error(self, message: str):
        self.print_usage(sys.stderr)
        self.exit(2, f"{self.prog}: ошибка: {_translate(message)}\n")


def build_parser() -> Parser:
    p = Parser(
        prog="ps2launcher",
        description="PS2 Recomp Launcher — локальная рекомпиляция ваших собственных игр PlayStation 2.",
        epilog="Рабочую папку можно указать до или после имени команды: ps2launcher --root ПАПКА doctor.",
    )
    p.add_argument("--root", metavar="ПАПКА", default=None,
                   help="рабочая папка (по умолчанию PS2L_ROOT или текущая папка)")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}",
                   help="показать версию лаунчера")
    sub = p.add_subparsers(dest="command", title="команды", metavar="КОМАНДА", parser_class=Parser)

    def add(name: str, help_text: str) -> Parser:
        sp = sub.add_parser(name, help=help_text, description=help_text)
        sp.add_argument("--root", metavar="ПАПКА", default=argparse.SUPPRESS,
                        help="рабочая папка (по умолчанию PS2L_ROOT или текущая папка)")
        return sp

    add("doctor", "проверить инструменты сборки и их версии")
    a = add("add", "добавить образ собственного диска PS2")
    a.add_argument("iso", type=Path, help="путь к ISO-образу")
    a.add_argument("--yes-i-own-this-disc", action="store_true",
                   help="подтвердить, что вы владеете оригинальным диском, без запроса")
    add("list", "показать добавленные игры")
    pr = add("prepare", "проанализировать, перекомпилировать и собрать игру")
    pr.add_argument("serial", help="серийный номер игры, например SCES_503.54")
    pr.add_argument("--force", action="store_true", help="выполнить все этапы заново")
    pr.add_argument("--no-learn", action="store_true", help="отключить автоматический поиск пропущенных функций")
    pl = add("play", "запустить собранную игру")
    pl.add_argument("serial", help="серийный номер игры")
    pl.add_argument("--strict-vu", action="store_true", help="точный режим VU")
    pl.add_argument("--gpu", action="store_true", help="использовать GPU-рендерер, если он поддерживается")
    pl.add_argument("--perf", action="store_true", help="записывать журнал производительности")
    add("gui", "открыть графический интерфейс")
    return p


class Progress:
    """Thread-safe, line-oriented progress reporter."""

    def __init__(self):
        self.lock = threading.Lock()
        self.last: dict[str, tuple] = {}
        self.percent: dict[str, int] = {}

    def __call__(self, step: str, fraction: float | None = None, line: str = "") -> None:
        with self.lock:
            pct = None
            if fraction is not None:
                try:
                    pct = round(max(0.0, min(1.0, float(fraction))) * 100)
                except (TypeError, ValueError, OverflowError):
                    pct = None
            lines = str(line).splitlines() if line else []
            if not lines:
                if pct is None:
                    if step in self.last:
                        return
                else:
                    previous = self.percent.get(step)
                    if previous is not None and pct < 100 and pct // 5 == previous // 5:
                        return
                lines = [""]
            if pct is not None:
                self.percent[step] = pct
            prefix = f"[{step}]" if pct is None else f"[{step} {pct:3d}%]"
            for item in lines:
                state = (pct, item)
                if not item and self.last.get(step) == state:
                    continue
                self.last[step] = state
                print(f"{prefix} {item}".rstrip(), flush=True)


def resolve_root(value: str | None) -> Path:
    raw = value if value is not None else (os.environ.get("PS2L_ROOT") or os.getcwd())
    if not raw.strip():
        raise LauncherError("Путь к рабочей папке не должен быть пустым.")
    return Path(os.path.abspath(Path(raw).expanduser()))


def _value(v):
    return v.value if isinstance(v, Enum) else v


def _accepts(fn, name: str) -> bool:
    try:
        p = inspect.signature(fn).parameters.get(name)
    except (TypeError, ValueError):
        return False
    return p is not None and p.kind in (
        inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY
    )


def _doctor(root: Path) -> int:
    tcmod = _load("toolchain")
    tc = tcmod.detect_toolchain(root)
    versions = tcmod.check_versions(tc)
    print(f"Рабочая папка: {root}")
    print(f"Python: {sys.version.split()[0]} ({sys.executable})")
    print(f"Исходный код PS2Recomp: {tc.ps2recomp_src}")
    failed = bool(tc.problems)
    labels = [
        ("ps2_analyzer", "Анализатор"),
        ("ps2_recomp", "Рекомпилятор"),
        ("cmake", "CMake"),
        ("ninja", "Ninja"),
        ("cc", "Компилятор C"),
        ("cxx", "Компилятор C++"),
    ]
    errors = ("Не найден исполняемый файл:", "Превышено время ожидания",
              "Не удалось запустить", "Ошибка проверки версии")
    print("Инструменты:")
    for key, label in labels:
        version = str(versions.get(key, "нет данных")) if isinstance(versions, Mapping) else str(versions)
        if isinstance(versions, Mapping) and (key not in versions or version.startswith(errors)):
            failed = True
        print(f"  {label}: {getattr(tc, key)}")
        for line in version.splitlines() or [""]:
            print(f"    {line}")
    if tc.problems:
        print("Обнаружены проблемы:", file=sys.stderr)
        for problem in tc.problems:
            print(f"  - {problem}", file=sys.stderr)
    if failed:
        print("Инструменты сборки не готовы.", file=sys.stderr)
        return 1
    print("Все инструменты готовы к работе.")

    try:
        known = getattr(importlib.import_module(".runner", __package__), "KNOWN_ENV", None)
    except ImportError:
        known = None
    entries = []
    if isinstance(known, Mapping):
        for name, desc in known.items():
            if isinstance(desc, Mapping):
                desc = desc.get("description") or desc.get("help") or ""
            elif not isinstance(desc, str):
                desc = getattr(desc, "description", "") or ""
            entries.append((str(name), desc))
    elif known:
        for item in known:
            if isinstance(item, (tuple, list)) and len(item) >= 2:
                entries.append((str(item[0]), str(item[1])))
            else:
                entries.append((str(getattr(item, "name", item)), str(getattr(item, "description", "") or "")))
    if entries:
        print("Переменные окружения запуска:")
        for name, desc in entries:
            print(f"  {name}" + (f" — {desc}" if desc else ""))
    return 0


def _pipeline(root: Path, tc=None):
    return _load("pipeline").Pipeline(root, tc)


def _add(root: Path, args) -> int:
    iso = Path(os.path.abspath(args.iso.expanduser()))
    if not iso.is_file():
        raise LauncherError(f"Образ диска не найден: {iso}")
    confirmed = bool(args.yes_i_own_this_disc)
    if not confirmed:
        print(_load("ownership").CONSENT_TEXT_RU, flush=True)
        try:
            answer = input("Подтверждаете? [y/N]: ")
        except EOFError:
            print(file=sys.stderr)
            print("Добавление отменено: подтверждение владения диском не получено. "
                  "Для запуска без запроса используйте --yes-i-own-this-disc.", file=sys.stderr)
            return 3
        confirmed = answer.strip().casefold() in {"y", "yes", "д", "да"}
        if not confirmed:
            print("Добавление отменено: пользователь не подтвердил владение диском.", file=sys.stderr)
            return 3

    tc = _load("toolchain").detect_toolchain(root)
    pipeline = _pipeline(root, tc)
    print(f"Проверка и извлечение образа: {iso}", flush=True)
    kwargs = {}
    if _accepts(pipeline.add_game, "progress"):
        kwargs["progress"] = Progress()
    project = pipeline.add_game(iso, confirmed, **kwargs)
    if project is None:
        raise LauncherError("Не удалось добавить игру.")
    title = project.disc.title if project.disc and project.disc.title else project.serial
    print(f"Игра добавлена: {project.serial} — {title}")
    print(f"Папка проекта: {project.dir}")
    print(f'Следующий шаг: ps2launcher --root "{root}" prepare {project.serial}')
    return 0


def _list(root: Path) -> int:
    projects = _load("library").Library(root).list()
    if not projects:
        print(f"В библиотеке пока нет игр: {root / 'launcher-games'}")
        print('Добавьте игру командой: ps2launcher add "путь к образу.iso"')
        return 0
    for p in projects:
        disc = p.disc
        title = disc.title if disc and disc.title else "Без названия"
        region = _value(disc.region) if disc else "UNKNOWN"
        ready = p.exe is not None and Path(p.exe).is_file()
        state = "собрана" if ready else "не собрана"
        print(f"{p.serial}\t{region}\t{state}\t{title}")
    return 0


def _get_project(root: Path, serial: str):
    lib = _load("library").Library(root)
    project = lib.get(serial)
    if project is None:
        matches = [p for p in lib.list() if p.serial.casefold() == serial.casefold()]
        if len(matches) == 1:
            project = matches[0]
    if project is None:
        raise LauncherError(f"Игра {serial} не найдена в библиотеке. Посмотрите список: ps2launcher list")
    return project, lib


STATUS_RU = {
    StepStatus.PENDING: "ожидает",
    StepStatus.RUNNING: "выполняется",
    StepStatus.OK: "готово",
    StepStatus.FAILED: "ошибка",
    StepStatus.SKIPPED: "пропущено",
}


def _prepare(root: Path, args) -> int:
    project, _ = _get_project(root, args.serial)
    tc = _load("toolchain").detect_toolchain(root)
    for problem in tc.problems:
        print(f"Предупреждение: {problem}", file=sys.stderr)
    pipeline = _pipeline(root, tc)
    fn = pipeline.prepare
    kwargs = {}
    options = [
        (("force", "rebuild"), args.force, args.force, "--force"),
        (("learn", "learning", "auto_learn", "enable_learning"), not args.no_learn, args.no_learn, "--no-learn"),
    ]
    for names, value, required, flag in options:
        found = next((n for n in names if _accepts(fn, n)), None)
        inverted = flag == "--no-learn" and found is None and _accepts(fn, "no_learn")
        if inverted:
            found = "no_learn"
            value = args.no_learn
        if found:
            kwargs[found] = value
            continue
        found = next((n for n in names if n in vars(pipeline)), None)
        if found:
            setattr(pipeline, found, value)
            continue
        if flag == "--no-learn" and "no_learn" in vars(pipeline):
            pipeline.no_learn = args.no_learn
            continue
        if required:
            raise LauncherError(f"Установленная версия конвейера не поддерживает параметр {flag}.")

    progress = Progress()
    return _finish_prepare(project, fn(project, progress, **kwargs))


def _finish_prepare(project, results) -> int:
    if not results:
        raise LauncherError("Конвейер не выполнил ни одного этапа подготовки.")
    failed = False
    print("Результат подготовки:")
    for r in results:
        status = StepStatus(_value(r.status))
        if status not in (StepStatus.OK, StepStatus.SKIPPED):
            failed = True
        stream = sys.stderr if status == StepStatus.FAILED else sys.stdout
        print(f"  {r.name}: {STATUS_RU.get(status, status.value)}" +
              (f" — {r.message}" if r.message else ""), file=stream)
        if r.log_file:
            print(f"    Журнал: {r.log_file}", file=stream)
    if failed:
        print("Подготовка игры завершилась с ошибкой.", file=sys.stderr)
        return 1
    print(f"Игра {project.serial} готова к запуску.")
    return 0


def _exit_code(code: int) -> int:
    if code == 0:
        return 0
    if os.name == "nt":
        return code if 0 < code <= 0xFFFFFFFF else 1
    if code < 0:
        return 128 + abs(code)
    return code if code <= 255 else 1


def _play(root: Path, args) -> int:
    project, lib = _get_project(root, args.serial)
    tc = _load("toolchain").detect_toolchain(root)
    pipeline = _pipeline(root, tc)
    original = copy.deepcopy(project.run)
    options = copy.deepcopy(project.run) if project.run is not None else RunOptions()
    if args.strict_vu:
        options.vu_mode = "strict"
    if args.gpu:
        options.gpu = True
    if args.perf:
        options.perf_log = True

    fn = pipeline.play
    kwargs = {}
    changed = args.strict_vu or args.gpu or args.perf
    if changed:
        option_arg = next((n for n in ("options", "run_options", "run") if _accepts(fn, n)), None)
        if option_arg:
            kwargs[option_arg] = options
        else:
            project.run = options
    if _accepts(fn, "wait"):
        kwargs["wait"] = True
    if _accepts(fn, "progress"):
        kwargs["progress"] = Progress()

    print(f"Запуск {project.serial} (VU: {options.vu_mode}, "
          f"GPU: {'да' if options.gpu else 'нет'}, "
          f"журнал производительности: {'да' if options.perf_log else 'нет'})", flush=True)
    try:
        result = fn(project, **kwargs)
    finally:
        if changed:
            project.run = original
            try:
                saved = lib.get(project.serial)
                # Restore persistent settings if the pipeline saved per-run flags.
                if saved is not None and saved.run == options and saved.run != original:
                    saved.run = copy.deepcopy(original)
                    lib.save(saved)
            except Exception as exc:
                print(f"Предупреждение: не удалось проверить сохранённые параметры запуска: {exc}",
                      file=sys.stderr)

    if isinstance(result, subprocess.Popen) or (
        result is not None and callable(getattr(result, "wait", None))
    ):
        try:
            result = result.wait()
        except KeyboardInterrupt:
            print("Ожидание прервано. Игровой процесс может продолжать работу.", file=sys.stderr)
            return 130
    if isinstance(result, bool):
        if not result:
            raise LauncherError("Не удалось запустить игру.")
        return 0
    if isinstance(result, int):
        if result != 0:
            print(f"Игра завершилась с кодом {result}. Проверьте журналы в {project.dir}", file=sys.stderr)
            return _exit_code(result)
        print("Игра завершена.")
    return 0


def _gui(root: Path) -> int:
    gui = _load("gui")
    env = dict(os.environ)
    env["PS2L_ROOT"] = str(root)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    package_parent = str(Path(gui.__file__).resolve().parent.parent)
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = package_parent + (os.pathsep + existing if existing else "")
    command = [sys.executable, "-m", "ps2launcher.gui"]
    gui_dir = Path(gui.__file__).resolve().parent
    text = ""
    for name in ("__main__.py", "__init__.py", "app.py"):
        f = gui_dir / name
        if f.is_file():
            text += f.read_text(encoding="utf-8", errors="replace")
    if re.search(r"""add_argument\(\s*['"]--root['"]""", text):
        command += ["--root", str(root)]
    try:
        proc = subprocess.run(command, env=env, shell=False, check=False)
    except KeyboardInterrupt:
        return 130
    return _exit_code(proc.returncode)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            if os.name == "nt":
                stream.reconfigure(encoding="utf-8", errors="replace")
            elif hasattr(stream, "reconfigure"):
                stream.reconfigure(errors="replace")
        except (AttributeError, ValueError, OSError):
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 2
    try:
        root = resolve_root(args.root)
        if args.command != "doctor" and not root.is_dir():
            raise LauncherError(f"Рабочая папка не найдена: {root}")
        if args.command == "doctor":
            return _doctor(root)
        if args.command == "add":
            return _add(root, args)
        if args.command == "list":
            return _list(root)
        if args.command == "prepare":
            return _prepare(root, args)
        if args.command == "play":
            return _play(root, args)
        if args.command == "gui":
            return _gui(root)
        raise LauncherError(f"Неизвестная команда: {args.command}")
    except KeyboardInterrupt:
        print("\nОперация прервана пользователем.", file=sys.stderr)
        return 130
    except BrokenPipeError:
        try:
            devnull = os.open(os.devnull, os.O_WRONLY)
            os.dup2(devnull, sys.stdout.fileno())
            os.close(devnull)
        except OSError:
            pass
        return 1
    except LauncherError as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"Ошибка: {type(exc).__name__}: {exc}", file=sys.stderr)
        if os.environ.get("PS2L_DEBUG", "").casefold() in {"1", "true", "yes", "on"}:
            traceback.print_exc()
        else:
            print("Для подробной трассировки установите PS2L_DEBUG=1.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
