"""Detection and bootstrap of the local PS2Recomp build toolchain."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from collections import deque
from pathlib import Path

from .models import LauncherError, ProgressCb, Toolchain

_EXACT_CMAKE = "cmake-4.5.2-windows-x86_64"
_EXACT_LLVM = "llvm-mingw-20261215-ucrt-x86_64"

# field -> (executable base name, user-facing label)
_TOOLS = {
    "ps2_analyzer": ("ps2_analyzer", "анализатор ps2_analyzer"),
    "ps2_recomp": ("ps2_recomp", "рекомпилятор ps2_recomp"),
    "cmake": ("cmake", "CMake"),
    "ninja": ("ninja", "Ninja"),
    "cc": ("clang", "компилятор C (clang)"),
    "cxx": ("clang++", "компилятор C++ (clang++)"),
}
_OVERRIDE_FIELDS = {"root", "ps2recomp_src", *_TOOLS}
_SKIP_SCAN = {"cmakefiles", "_deps", ".git", "__pycache__", "node_modules"}


def _windows() -> bool:
    return os.name == "nt"


def _exe(name: str) -> str:
    return name + ".exe" if _windows() else name


def _abs(path: str | os.PathLike) -> Path:
    # Do not resolve symlinks: clang++ is often a symlink to clang, and the
    # compiler driver selects its mode from the name used to invoke it.
    return Path(os.path.abspath(os.path.expanduser(os.fspath(path))))


def _key(path: Path) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def _unique(paths) -> list[Path]:
    result: list[Path] = []
    seen: set[str] = set()
    for p in paths:
        k = _key(p)
        if k not in seen:
            seen.add(k)
            result.append(p)
    return result


def _is_file(p: Path) -> bool:
    try:
        return p.is_file()
    except (OSError, ValueError):
        return False


def _is_dir(p: Path) -> bool:
    try:
        return p.is_dir()
    except (OSError, ValueError):
        return False


def _is_exe(p: Path) -> bool:
    if not _is_file(p):
        return False
    if _windows():
        return True
    try:
        return os.access(p, os.X_OK)
    except OSError:
        return False


def _subdirs(p: Path) -> list[Path]:
    try:
        with os.scandir(p) as it:
            result = []
            for entry in it:
                try:
                    if entry.is_dir():
                        result.append(p / entry.name)
                except OSError:
                    continue
            return sorted(result, key=lambda x: x.name.casefold())
    except (OSError, ValueError):
        return []


def _natural(name: str) -> tuple:
    return tuple(
        (1, int(part)) if part.isdigit() else (0, part.casefold())
        for part in re.split(r"(\d+)", name)
    )


def _child(parent: Path, name: str) -> Path:
    """Find a child, falling back to a case-insensitive match."""
    direct = parent / name
    try:
        if direct.exists():
            return direct
    except OSError:
        pass
    # Windows and default macOS filesystems are already case-insensitive.
    # Only scan when the exact Windows-style spelling is absent.
    try:
        with os.scandir(parent) as it:
            matches = sorted(
                (parent / e.name for e in it if e.name.casefold() == name.casefold()),
                key=lambda p: p.name,
            )
            if matches:
                return matches[0]
    except (OSError, ValueError):
        pass
    return direct


def _is_source(p: Path) -> bool:
    return _is_file(p / "CMakeLists.txt") and (
        _is_dir(p / "ps2xAnalyzer") or _is_dir(p / "ps2xRecomp")
    )


def _build_dirs(root: Path, src: Path) -> list[Path]:
    dirs: list[Path] = [_child(root, "build")]
    for base in _unique([root, src]):
        if base != root:
            dirs.append(_child(base, "build"))
        for d in _subdirs(base):
            low = d.name.casefold()
            if low.startswith(("build-", "build_", "cmake-build-")):
                dirs.append(d)
        out = _child(base, "out") / "build"
        if _is_dir(out):
            dirs.append(out)
        dirs.append(out)
    dirs.append(_child(root, "builds"))
    return [d for d in _unique(dirs)]


def _scan_build(build: Path, wanted: set[str]) -> dict[str, list[Path]]:
    """Breadth-first search for built PS2 executables."""
    found: dict[str, list[Path]] = {name: [] for name in wanted}
    if not wanted or not _is_dir(build):
        return found
    names = {
        (_exe(name).casefold() if _windows() else _exe(name)): name
        for name in wanted
    }
    queue = deque([build])
    while queue:
        current = queue.popleft()
        try:
            with os.scandir(current) as it:
                entries = list(it)
        except OSError:
            continue
        children: list[Path] = []
        for e in entries:
            lookup = e.name.casefold() if _windows() else e.name
            p = current / e.name
            try:
                if lookup in names and _is_exe(p):
                    found[names[lookup]].append(p)
                elif e.is_dir(follow_symlinks=False):
                    if e.name.casefold() not in _SKIP_SCAN:
                        children.append(p)
            except OSError:
                continue

        def order(p: Path) -> tuple:
            priority = {
                "ps2xanalyzer": 0,
                "ps2xrecomp": 0,
                "release": 0,
                "bin": 1,
                "relwithdebinfo": 2,
                "minsizerel": 3,
                "debug": 4,
            }
            return (priority.get(p.name.casefold(), 2), p.name.casefold())

        queue.extend(sorted(children, key=order))
    return found


_PS2_SUBDIRS = {"ps2_analyzer": "ps2xAnalyzer", "ps2_recomp": "ps2xRecomp"}


def _find_built(root: Path, src: Path, fields: list[str]) -> tuple[dict[str, Path], list[Path]]:
    found: dict[str, Path] = {}
    dirs = _build_dirs(root, src)
    for build in dirs:
        for f in fields:
            if f not in found:
                direct = build / _PS2_SUBDIRS[f] / _exe(f)
                if _is_exe(direct):
                    found[f] = direct
        remaining = {f for f in fields if f not in found}
        if remaining and _is_dir(build):
            scanned = _scan_build(build, remaining)
            for f in remaining:
                if scanned[f]:
                    found[f] = scanned[f][0]
        if all(f in found for f in fields):
            break
    return found, dirs


def _tool_groups(root: Path, prefixes: tuple[str, ...], exact: str) -> list[Path]:
    groups: list[Path] = []
    for tools in _unique([_child(root, "Tools")]):
        first = _child(tools, exact)
        groups.append(first)
        others = []
        for d in _subdirs(tools):
            low = d.name.casefold()
            if any(low == p or low.startswith(p + "-") or low.startswith(p + "_") for p in prefixes):
                others.append(d)
        others.sort(key=lambda p: _natural(p.name), reverse=True)
        groups.extend(others)
    return _unique(groups)


def _local_tool_candidates(root: Path, field: str) -> list[Path]:
    name = _exe(_TOOLS[field][0])
    if field == "cmake":
        groups = _tool_groups(root, ("cmake",), _EXACT_CMAKE)
    elif field == "ninja":
        groups = _tool_groups(root, ("ninja",), "Ninja")
    else:
        groups = _tool_groups(root, ("llvm-mingw", "llvm", "clang"), _EXACT_LLVM)

    result: list[Path] = []
    for g in groups:
        if field == "ninja":
            result.extend([g / name, g / "bin" / name])
        else:
            result.extend([g / "bin" / name, g / name])
    tools = _child(root, "Tools")
    result.extend([tools / "bin" / name, tools / name])
    return _unique(result)


def _which(field: str) -> Path | None:
    base = _TOOLS[field][0]
    names = [_exe(base)]
    if field == "ninja" and not _windows():
        names.append("ninja-build")
    for name in names:
        try:
            hit = shutil.which(name)
        except (OSError, ValueError):
            hit = None
        if hit:
            p = _abs(hit)
            if _is_exe(p):
                return p
    return None


def _override_path(root: Path, value) -> Path | None:
    if not isinstance(value, (str, os.PathLike)):
        return None
    try:
        text = os.fspath(value)
        if not isinstance(text, str) or "\x00" in text:
            return None
        p = Path(text).expanduser()
        if not p.is_absolute():
            p = root / p
        return _abs(p)
    except (OSError, ValueError, RuntimeError, TypeError):
        return None


def detect_toolchain(root: Path, overrides: dict | None = None) -> Toolchain:
    """Locate tools. Missing tools are reported in Toolchain.problems.

    Overrides map Toolchain field names to paths. Relative overrides are
    resolved against root. None or an empty string means automatic detection.
    An invalid explicit override is reported and is not silently replaced.
    Missing components retain their default expected path.
    """
    problems: list[str] = []
    try:
        base = _abs(root)
    except (TypeError, ValueError, OSError):
        base = Path.cwd()
        problems.append(f"Некорректный путь к рабочей папке: {root!r}.")

    if overrides is None:
        overrides = {}
    if not hasattr(overrides, "items"):
        problems.append("Переопределения путей должны быть словарём «поле → путь».")
        overrides = {}

    explicit: dict = {}
    for field, value in overrides.items():
        if field not in _OVERRIDE_FIELDS:
            problems.append(f"Неизвестное поле переопределения: {field!r}.")
            continue
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        explicit[field] = value

    if "root" in explicit:
        new_root = _override_path(base, explicit["root"])
        if new_root is None:
            problems.append(f"Некорректный путь для поля root: {explicit['root']!r}.")
        else:
            base = new_root

    if not _is_dir(base):
        problems.append(f"Рабочая папка не найдена: {base}.")

    values: dict[str, Path] = {}
    available: set[str] = set()

    default_src = _child(base, "PS2Recomp")
    if "ps2recomp_src" in explicit:
        p = _override_path(base, explicit["ps2recomp_src"])
        if p is not None and _is_source(p):
            src = p
        else:
            src = p if p is not None else default_src
            problems.append(
                f"Не найден исходный код PS2Recomp по заданному пути: {explicit['ps2recomp_src']}. "
                "Ожидаются CMakeLists.txt и папки ps2xAnalyzer / ps2xRecomp."
            )
    elif _is_source(default_src):
        src = default_src
    elif _is_source(base):
        src = base
    else:
        src = default_src
        problems.append(
            f"Не найден исходный код PS2Recomp. Поиск выполнялся в: {default_src}; {base}."
        )
    values["ps2recomp_src"] = src

    built: dict[str, Path] = {}
    build_dirs: list[Path] = []
    auto_ps2 = [f for f in _PS2_SUBDIRS if f not in explicit]
    if auto_ps2:
        built, build_dirs = _find_built(base, src, auto_ps2)

    for field, (name, label) in _TOOLS.items():
        filename = _exe(name)
        if field in explicit:
            p = _override_path(base, explicit[field])
            default = (
                base / "build" / _PS2_SUBDIRS[field] / filename
                if field in _PS2_SUBDIRS
                else _local_tool_candidates(base, field)[0]
            )
            values[field] = p if p is not None else default
            if p is not None and _is_exe(p):
                available.add(field)
            else:
                problems.append(
                    f"Не найден {label}: заданный путь для поля {field} "
                    f"«{explicit[field]}» не является исполняемым файлом"
                    + (f" (проверено: {p})." if p is not None else ".")
                )
            continue

        hit: Path | None = None
        if field in _PS2_SUBDIRS:
            default = base / "build" / _PS2_SUBDIRS[field] / filename
            hit = built.get(field)
            searched = [str(d) + " (включая вложенные папки)" for d in build_dirs]
        else:
            candidates = _local_tool_candidates(base, field)
            default = candidates[0]
            # Keep the C and C++ compilers together when the user overrides one.
            sibling = {"cc": "cxx", "cxx": "cc"}.get(field)
            if sibling and sibling in explicit:
                other = _override_path(base, explicit[sibling])
                if other is not None:
                    candidates = [other.parent / filename, *candidates]
            hit = next((c for c in candidates if _is_exe(c)), None)
            tools = _child(base, "Tools")
            searched = [str(default), str(tools)]

        if hit is None:
            hit = _which(field)
        if hit is not None:
            values[field] = hit
            available.add(field)
        else:
            values[field] = default
            searched.append("переменная окружения PATH")
            problems.append(
                f"Не найден {label} [{field}]: {filename}. Поиск выполнялся в: "
                + "; ".join(_unique_strings(searched))
                + "."
            )

    prepend = _environment_dirs(
        [values[f] for f in ("cmake", "ninja", "cc", "cxx", "ps2_analyzer", "ps2_recomp")
         if f in available]
    )
    return Toolchain(
        root=base,
        ps2recomp_src=values["ps2recomp_src"],
        ps2_analyzer=values["ps2_analyzer"],
        ps2_recomp=values["ps2_recomp"],
        cmake=values["cmake"],
        ninja=values["ninja"],
        cc=values["cc"],
        cxx=values["cxx"],
        env_path_prepend=prepend,
        problems=problems,
    )


def _unique_strings(items: list[str]) -> list[str]:
    return list(dict.fromkeys(items))


def _environment_dirs(files: list[Path]) -> list[Path]:
    return _unique([Path(p).parent for p in files])


def toolchain_env(tc: Toolchain) -> dict[str, str]:
    """Return a complete copy of the environment with toolchain directories first."""
    env = dict(os.environ)
    path_key = "PATH"
    if _windows():
        for k in list(env):
            if k.upper() == "PATH":
                path_key = k
                break
    current = env.get(path_key, "")
    parts = [str(_abs(p)) for p in tc.env_path_prepend]
    if current:
        parts.extend(current.split(os.pathsep))

    result: list[str] = []
    seen: set[str] = set()
    for part in parts:
        k = os.path.normcase(os.path.normpath(part)) if part else ""
        if k not in seen:
            seen.add(k)
            result.append(part)
    env[path_key] = os.pathsep.join(result)

    if _is_exe(tc.cc):
        env["CC"] = str(_abs(tc.cc))
    if _is_exe(tc.cxx):
        env["CXX"] = str(_abs(tc.cxx))
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def _process_flags() -> dict:
    if _windows():
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


def _decode(data: bytes | str | None) -> str:
    if data is None:
        return ""
    if isinstance(data, str):
        return data
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            import locale
            return data.decode(locale.getpreferredencoding(False), errors="replace")
        except (LookupError, UnicodeError):
            return data.decode("utf-8", errors="replace")


def _source_version(src: Path, field: str) -> str | None:
    cmake = src / _PS2_SUBDIRS[field] / "CMakeLists.txt"
    try:
        text = cmake.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return None
    m = re.search(r"\bproject\s*\([^)]*?\bVERSION\s+([0-9][0-9.]*)", text, re.IGNORECASE)
    return m.group(1) if m else None


def check_versions(tc: Toolchain, timeout: float = 10.0) -> dict[str, str]:
    """Run each tool with --version. Errors are returned as Russian text."""
    result: dict[str, str] = {}
    env = toolchain_env(tc)
    # PS2Recomp treats --version as a configuration filename. An empty working
    # directory prevents it from reading anything in the user's working folder.
    with tempfile.TemporaryDirectory(prefix="ps2launcher-version-", ignore_cleanup_errors=True) as tmp:
        for field in _TOOLS:
            path = Path(getattr(tc, field))
            if not _is_exe(path):
                result[field] = f"Не найден исполняемый файл: {path}"
                continue
            try:
                proc = subprocess.run(
                    [str(_abs(path)), "--version"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    env=env,
                    cwd=tmp,
                    timeout=timeout,
                    shell=False,
                    check=False,
                    **_process_flags(),
                )
            except subprocess.TimeoutExpired:
                result[field] = f"Превышено время ожидания ({timeout:g} с): {path}"
                continue
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                result[field] = f"Не удалось запустить {path}: {exc}"
                continue

            out = _decode(proc.stdout).strip()
            err = _decode(proc.stderr).strip()
            text = out or err
            lines = [line.strip() for line in text.splitlines() if line.strip()]
            first = lines[0] if lines else ""

            if field in _PS2_SUBDIRS and proc.returncode != 0:
                version = _source_version(tc.ps2recomp_src, field)
                msg = f"{field}: параметр --version не поддерживается (файл запускается)"
                if version:
                    msg += f"; версия в исходном коде: {version}"
                result[field] = msg
            elif proc.returncode != 0:
                detail = f": {first}" if first else ""
                result[field] = f"Ошибка проверки версии (код {proc.returncode}){detail}"
            else:
                result[field] = first or "Команда --version не вывела данных"
    return result


def _read_cache(path: Path) -> dict[str, str]:
    cache: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except FileNotFoundError:
        return cache
    except OSError as exc:
        raise LauncherError(f"Не удалось прочитать кэш CMake {path}: {exc}") from exc
    for line in text.splitlines():
        if not line or line.startswith(("//", "#")) or "=" not in line:
            continue
        left, value = line.split("=", 1)
        key = left.split(":", 1)[0]
        cache[key] = value
    return cache


def _cmake_path(p: Path) -> str:
    return _abs(p).as_posix()


def _is_on(value: str | None) -> bool:
    return (value or "").strip().upper() in {"ON", "1", "YES", "TRUE", "Y"}


def _same_path(a: str, b: Path) -> bool:
    try:
        return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))
    except (OSError, ValueError):
        return False


def _run_logged(
    args: list[str],
    cwd: Path,
    env: dict[str, str],
    progress: ProgressCb | None,
    start: float,
    end: float,
) -> None:
    step = "toolchain"
    if progress:
        progress(step, start, " ".join(args))
    tail: deque[str] = deque(maxlen=40)
    try:
        proc = subprocess.Popen(
            args,
            cwd=str(cwd),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            shell=False,
            **_process_flags(),
        )
    except (OSError, ValueError) as exc:
        raise LauncherError(f"Не удалось запустить {args[0]}: {exc}") from exc

    try:
        assert proc.stdout is not None
        for raw in proc.stdout:
            line = _decode(raw).rstrip("\r\n")
            tail.append(line)
            fraction = None
            m = re.match(r"\[(\d+)/(\d+)\]", line)
            if m and int(m.group(2)) > 0:
                fraction = start + (end - start) * min(1.0, int(m.group(1)) / int(m.group(2)))
            else:
                fraction = start
            if progress:
                progress(step, fraction, line)
        code = proc.wait()
    except BaseException:
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        raise
    finally:
        if proc.stdout is not None:
            proc.stdout.close()

    if code != 0:
        details = "\n".join(tail)
        raise LauncherError(
            f"Сборка инструментов PS2Recomp завершилась с ошибкой (код {code})."
            + (f"\n{details}" if details else "")
        )


def _resource_compiler(cc: Path) -> Path | None:
    if not _windows():
        return None
    for name in (
        "llvm-windres",
        "x86_64-w64-mingw32-windres",
        "aarch64-w64-mingw32-windres",
        "windres",
    ):
        p = cc.parent / _exe(name)
        if _is_exe(p):
            return p
    return None


def build_ps2recomp_tools(tc: Toolchain, progress: ProgressCb | None = None) -> Toolchain:
    """Build missing analyzer/recompiler into <root>/build.

    Updates and returns the same Toolchain object. Raises LauncherError if the
    build cannot be completed.
    """
    step = "toolchain"
    root = _abs(tc.root)
    src = _abs(tc.ps2recomp_src)
    build = root / "build"

    missing: list[str] = []
    for field in _PS2_SUBDIRS:
        if not _is_exe(Path(getattr(tc, field))):
            missing.append(field)

    # The tools may have appeared since the initial detection.
    already: dict[str, Path] = {}
    if missing:
        already, _ = _find_built(root, src, missing)
    to_build = [f for f in missing if f not in already]

    if to_build:
        required = []
        if not _is_source(src):
            required.append(f"исходный код PS2Recomp: {src}")
        for field in ("cmake", "ninja", "cc", "cxx"):
            p = Path(getattr(tc, field))
            if not _is_exe(p):
                required.append(f"{_TOOLS[field][1]}: {p}")
        if required:
            raise LauncherError(
                "Невозможно собрать инструменты PS2Recomp. Не найдены:\n" + "\n".join(required)
            )

        cache = _read_cache(build / "CMakeCache.txt")
        home = cache.get("CMAKE_HOME_DIRECTORY")
        if home and not _same_path(home, src):
            raise LauncherError(
                f"Папка сборки {build} настроена для другого исходного кода: {home}. "
                f"Текущий исходный код: {src}. Существующая сборка не изменена."
            )
        generator = cache.get("CMAKE_GENERATOR")
        if generator and generator != "Ninja":
            raise LauncherError(
                f"Папка сборки {build} уже использует генератор «{generator}», а требуется Ninja. "
                "Существующая сборка не изменена."
            )

        configure = [
            str(_abs(tc.cmake)),
            "-S", _cmake_path(src),
            "-B", _cmake_path(build),
            "-G", "Ninja",
            f"-DCMAKE_MAKE_PROGRAM={_cmake_path(tc.ninja)}",
            f"-DCMAKE_C_COMPILER={_cmake_path(tc.cc)}",
            f"-DCMAKE_CXX_COMPILER={_cmake_path(tc.cxx)}",
            # ps2_analyzer links against ps2_recomp_lib.
            "-DPS2X_BUILD_RECOMP=ON",
            "-DPS2X_BUILD_ANALYZER=ON",
        ]
        if not cache.get("CMAKE_BUILD_TYPE"):
            configure.append("-DCMAKE_BUILD_TYPE=Release")

        # Fresh builds skip unneeded components. Preserve components that an
        # existing build directory has already enabled.
        for option in ("PS2X_BUILD_RUNTIME", "PS2X_BUILD_TEST", "PS2X_BUILD_STUDIO"):
            enabled = option in cache and _is_on(cache[option])
            configure.append(f"-D{option}={'ON' if enabled else 'OFF'}")

        rc = _resource_compiler(Path(tc.cc))
        if rc is not None:
            configure.append(f"-DCMAKE_RC_COMPILER={_cmake_path(rc)}")

        env = toolchain_env(tc)
        env["NINJA_STATUS"] = "[%f/%t] "
        _run_logged(configure, src, env, progress, 0.0, 0.2)
        command = [
            str(_abs(tc.cmake)),
            "--build", str(build),
            "--config", cache.get("CMAKE_BUILD_TYPE") or "Release",
            "--target", *to_build,
        ]
        _run_logged(command, src, env, progress, 0.2, 1.0)

    located = dict(already)
    if to_build:
        scanned, _ = _find_built_in(build, to_build)
        located.update(scanned)

    unavailable = [f for f in missing if f not in located]
    if unavailable:
        names = ", ".join(_exe(f) for f in unavailable)
        raise LauncherError(f"Сборка завершена, но в {build} не найдены файлы: {names}.")

    env_dirs = [Path(p) for p in tc.env_path_prepend]
    for field, path in located.items():
        setattr(tc, field, path)
        env_dirs.append(path.parent)
    tc.env_path_prepend[:] = _unique(env_dirs)

    resolved = set(located)
    if resolved:
        remaining = []
        for problem in tc.problems:
            clear = False
            for field in resolved:
                label = _TOOLS[field][1]
                if (
                    problem.startswith(f"Не найден {label} [{field}]:")
                    or (
                        problem.startswith(f"Не найден {label}: заданный путь для поля {field} ")
                    )
                ):
                    clear = True
            if not clear:
                remaining.append(problem)
        tc.problems[:] = remaining

    if progress:
        message = (
            "Инструменты PS2Recomp готовы."
            if to_build
            else "Инструменты PS2Recomp уже установлены."
        )
        progress(step, 1.0, message)
    return tc


def _find_built_in(build: Path, fields: list[str]) -> tuple[dict[str, Path], list[Path]]:
    found: dict[str, Path] = {}
    for f in fields:
        direct = build / _PS2_SUBDIRS[f] / _exe(f)
        if _is_exe(direct):
            found[f] = direct
    remaining = {f for f in fields if f not in found}
    if remaining:
        for f, paths in _scan_build(build, remaining).items():
            if paths:
                found[f] = paths[0]
    return found, [build]
