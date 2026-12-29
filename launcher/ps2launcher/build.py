"""Recompile and build module for PS2 Recomp Launcher.

Public API (contract):
    recompile(project, tc, progress=None) -> Path             # generated C++ output dir
    build_runner(project, tc, progress=None, *, ...) -> Path  # project.dir/bin/<serial>.exe

How upstream PS2Recomp wires generated game code (reference checkout):
  * ps2xRuntime/Readme.md:11 - "Take your decompiled code and place the cpp files on
    ps2xRuntime/src/runner and header files on ps2xRuntime/include".
  * ps2xRuntime/CMakeLists.txt:442-444 - file(GLOB ... "src/runner/*.cpp") feeds ps2EntryRunner.
  * ps2xRuntime/src/runner/register_functions.cpp - placeholder defining the empty
    g_ps2RecompiledFunctionTable*; the generated register_functions.cpp replaces it.
  * ps2xRuntime/CMakeLists.txt:480-485 - the runner PCH picks up
    include/ps2_recompiled_functions.h / include/ps2_recompiled_stubs.h when present.
  * There is no CMake variable/option that points the runner at a generated-sources directory,
    and the glob is relative to the checkout's ps2xRuntime dir, so an overlay elsewhere cannot
    redirect it without editing the checkout.

Chosen approach (checkout is never modified): a per-game mirror of the checkout under
``project.dir/host/ps2recomp``. Every file/dir of the checkout is symlinked (or hardlinked /
copied when links are not permitted, e.g. Windows without Developer Mode), except
``ps2xRuntime/src`` and ``ps2xRuntime/include`` which become real directories whose entries are
links; ``src/runner`` is a real directory holding links to the upstream runner files (minus the
placeholder ``register_functions.cpp``) plus links to the generated ``*.cpp``; ``include`` gets
links to the generated ``*.h``. CMake is configured with ``-S project.dir/host/ps2recomp``,
exactly like the known working build, so upstream's own glob, PCH and paths behave as upstream
intends.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
import subprocess
import time
import tomllib
from pathlib import Path
from typing import Iterable, Optional

from ps2launcher.models import GameProject, LauncherError, ProgressCb, Toolchain

__all__ = ["recompile", "build_runner", "prepare_host_tree", "read_config_output_dir"]

GENERATED_HEADERS = ("ps2_recompiled_functions.h", "ps2_recompiled_stubs.h")
GENERATED_REGISTER = "register_functions.cpp"
RUNNER_TARGET = "ps2EntryRunner"
_TAIL_LINES = 40
_LINK_MODES = ("symlink", "hardlink", "copy")
_STAMP = ".ps2launcher_stamp"


# --------------------------------------------------------------------------- helpers

def _emit(progress: Optional[ProgressCb], step: str, frac: Optional[float], line: str) -> None:
    if progress is None:
        return
    try:
        progress(step, frac, line)
    except Exception:  # a broken UI callback must not kill the build
        pass


def _toolchain_env(tc: Toolchain) -> dict[str, str]:
    try:
        from ps2launcher.toolchain import toolchain_env  # lazy: owned by the toolchain worker
    except Exception:
        return dict(os.environ)
    try:
        env = toolchain_env(tc)
    except Exception:
        return dict(os.environ)
    if not isinstance(env, dict):
        return dict(os.environ)
    return {str(k): str(v) for k, v in env.items()}


def _tail(lines: Iterable[str], n: int = _TAIL_LINES) -> str:
    return "\n".join(list(lines)[-n:])


def _run_streamed(cmd: list[str], cwd: Path, env: dict[str, str], log_path: Path,
                  step: str, progress: Optional[ProgressCb]) -> tuple[int, list[str]]:
    """Run cmd (list args, no shell); stream merged output lines to progress; write log."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    with open(log_path, "w", encoding="utf-8", errors="replace") as log:
        log.write("$ " + subprocess.list2cmdline(cmd) + "\n")
        log.flush()
        try:
            proc = subprocess.Popen(
                cmd, cwd=str(cwd), env=env,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
            )
        except OSError as exc:
            msg = f"не удалось запустить {cmd[0]}: {exc}"
            log.write(msg + "\n")
            raise LauncherError(msg) from exc
        assert proc.stdout is not None
        reader = getattr(proc.stdout, "read1", None) or proc.stdout.read
        buf = b""

        def handle(raw: bytes) -> None:
            line = raw.decode("utf-8", errors="replace")
            lines.append(line)
            log.write(line + "\n")
            log.flush()
            _emit(progress, step, None, line)

        while True:
            chunk = reader(65536)
            if not chunk:
                break
            buf += chunk
            parts = re.split(rb"\r\n|\r|\n", buf)
            buf = parts.pop()
            for raw in parts:
                handle(raw)
        if buf:
            handle(buf)
        rc = proc.wait()
        proc.stdout.close()
        log.write(f"[код завершения {rc}]\n")
    return rc, lines


def _resolve(base: Path, p: Path | str) -> Path:
    p = Path(p)
    return p if p.is_absolute() else (base / p)


def read_config_output_dir(config_toml: Path, base: Path) -> Optional[Path]:
    """general.output from the ps2_recomp config, resolved against base (the cwd of ps2_recomp)."""
    try:
        with open(config_toml, "rb") as f:
            data = tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError):
        return None
    out = (data.get("general") or {}).get("output")
    if not out or not isinstance(out, str):
        return None
    return _resolve(base, out)


def _safe_name(serial: str) -> str:
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", serial).strip() or "game"


# --------------------------------------------------------------------------- recompile

def recompile(project: GameProject, tc: Toolchain, progress: Optional[ProgressCb] = None) -> Path:
    """Run ``ps2_recomp <project.config_toml>`` with cwd=project.dir; return generated C++ dir."""
    step = "recompile"
    pdir = Path(project.dir)
    tag = f"[{project.serial}]"
    if project.config_toml is None:
        raise LauncherError(f"{tag} Не задан конфигурационный файл ps2_recomp (config_toml).")
    cfg = _resolve(pdir, project.config_toml)
    if not cfg.is_file():
        raise LauncherError(f"{tag} Конфигурационный файл ps2_recomp не найден: {cfg}")
    tool = Path(tc.ps2_recomp)
    if not tool.is_file():
        raise LauncherError(f"{tag} Не найден рекомпилятор ps2_recomp: {tool}")

    out_dir = read_config_output_dir(cfg, pdir)
    if out_dir is None:
        out_dir = Path(project.output_dir) if project.output_dir else pdir / "output"
    out_dir = _resolve(pdir, out_dir)

    log_path = pdir / "logs" / "recomp.log"
    _emit(progress, step, 0.0, f"Запуск ps2_recomp для {project.serial}")
    t0 = time.monotonic()
    rc, lines = _run_streamed([str(tool), str(cfg)], pdir, _toolchain_env(tc), log_path, step, progress)
    dt = time.monotonic() - t0

    if rc != 0:
        raise LauncherError(
            f"{tag} Рекомпиляция ps2_recomp завершилась с ошибкой (код {rc}). "
            f"Полный лог: {log_path}\nПоследние строки лога:\n{_tail(lines)}"
        )

    cpp = sorted(out_dir.glob("*.cpp")) if out_dir.is_dir() else []
    if not cpp:
        raise LauncherError(
            f"{tag} ps2_recomp завершился успешно, но не создал ни одного .cpp в {out_dir}. "
            f"Проверьте general.output в {cfg}. Лог: {log_path}\nПоследние строки лога:\n{_tail(lines)}"
        )
    missing = [n for n in (GENERATED_REGISTER,) if not (out_dir / n).is_file()]
    missing += [h for h in GENERATED_HEADERS if not (out_dir / h).is_file()]
    if missing:
        raise LauncherError(
            f"{tag} В {out_dir} отсутствуют сгенерированные файлы: {', '.join(missing)}. Лог: {log_path}"
        )

    project.output_dir = out_dir
    _emit(progress, step, 1.0, f"Рекомпиляция завершена за {dt:.1f} с, файлов .cpp: {len(cpp)}")
    return out_dir


# --------------------------------------------------------------------------- host mirror

def _is_link(p: Path) -> bool:
    try:
        st = os.lstat(p)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    # Windows junctions / directory symlinks
    return bool(getattr(st, "st_reparse_tag", 0))


def _remove(p: Path) -> None:
    if _is_link(p) or p.is_file():
        try:
            p.unlink()
        except (IsADirectoryError, PermissionError):
            os.rmdir(p)  # Windows directory symlink/junction
    elif p.is_dir():
        shutil.rmtree(p)


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _same(dst: Path, src: Path, mode: str) -> bool:
    try:
        if not os.path.lexists(dst):
            return False
        if mode == "symlink":
            # Resolve the link itself: Windows os.readlink() returns absolute
            # targets with an extended prefix, unlike normal resolved paths.
            return _is_link(dst) and dst.resolve() == src.resolve()
        if _is_link(dst):
            return False
        if src.is_dir():
            # Copied directory (fallback mode): keep an existing real directory.
            return dst.is_dir()
        if mode == "hardlink":
            return os.path.samefile(dst, src)
        a, b = dst.stat(), src.stat()
        if a.st_size != b.st_size:
            return False
        if a.st_mtime_ns == b.st_mtime_ns:
            return True
        return _sha(dst) == _sha(src)
    except OSError:
        return False


class _Placer:
    def __init__(self, mode: str):
        self.mode = mode
        self.changed = False

    def _do(self, src: Path, dst: Path, mode: str) -> None:
        if mode == "symlink":
            os.symlink(str(src.resolve()), str(dst), target_is_directory=src.is_dir())
        elif mode == "hardlink" and not src.is_dir():
            os.link(src, dst)
        elif src.is_dir():
            shutil.copytree(src, dst, symlinks=True)
        else:
            shutil.copy2(src, dst)

    def place(self, src: Path, dst: Path) -> None:
        """Make dst be src (link or copy). Directories: symlink or copy."""
        mode = self.mode
        if src.is_dir() and mode == "hardlink":
            mode = "copy"
        if _same(dst, src, mode):
            if mode == "symlink" and not src.is_dir() and os.name == "nt":
                # Windows: the symlink's own mtime stays at creation time even when the
                # target is rewritten (ps2_recomp regenerates output), and Ninja compares
                # that link mtime, so incremental rebuilds silently skipped changed files.
                # Recreate the link so its mtime reflects the new target.
                try:
                    if src.stat().st_mtime_ns > os.lstat(dst).st_mtime_ns:
                        _remove(dst)
                        self._do(src, dst, mode)
                        self.changed = True
                except OSError:
                    pass
            return
        if os.path.lexists(dst):
            _remove(dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._do(src, dst, mode)
        except (OSError, NotImplementedError):
            if mode == "copy":
                raise
            if os.path.lexists(dst):
                _remove(dst)
            self._do(src, dst, "copy")
        self.changed = True


def _probe_mode(d: Path) -> str:
    d.mkdir(parents=True, exist_ok=True)
    src = d / ".ps2launcher_probe_src"
    dst = d / ".ps2launcher_probe_dst"
    src.write_text("x", encoding="utf-8")
    try:
        for mode in _LINK_MODES[:-1]:
            try:
                if os.path.lexists(dst):
                    _remove(dst)
                if mode == "symlink":
                    os.symlink(str(src), str(dst))
                else:
                    os.link(src, dst)
                return mode
            except (OSError, NotImplementedError):
                continue
        return "copy"
    finally:
        for p in (src, dst):
            if os.path.lexists(p):
                _remove(p)


def _sync_entries(placer: _Placer, dst_dir: Path, wanted: dict[str, Path],
                  keep: tuple[str, ...] = ()) -> None:
    """dst_dir becomes a real directory whose entries are exactly wanted (name -> source).

    Names in keep are managed separately by the caller and left untouched.
    """
    if os.path.lexists(dst_dir) and (_is_link(dst_dir) or not dst_dir.is_dir()):
        _remove(dst_dir)
        placer.changed = True
    dst_dir.mkdir(parents=True, exist_ok=True)
    for name in os.listdir(dst_dir):
        if name not in wanted and name not in keep:
            _remove(dst_dir / name)
            placer.changed = True
    for name, src in wanted.items():
        placer.place(src, dst_dir / name)


def prepare_host_tree(project: GameProject, tc: Toolchain, output_dir: Path,
                      progress: Optional[ProgressCb] = None, *, overlays=None) -> tuple[Path, bool]:
    """Create/refresh project.dir/host/ps2recomp mirror with generated sources wired in.

    Returns (mirror_root, changed). Never writes into tc.ps2recomp_src.
    """
    tag = f"[{project.serial}]"
    src_root = Path(tc.ps2recomp_src).resolve()
    rt = src_root / "ps2xRuntime"
    if not (src_root / "CMakeLists.txt").is_file() or not (rt / "CMakeLists.txt").is_file():
        raise LauncherError(f"{tag} {src_root} не похож на исходники PS2Recomp (нет CMakeLists.txt или ps2xRuntime).")
    up_src = rt / "src"
    up_runner = up_src / "runner"
    up_include = rt / "include"
    for d in (up_src, up_runner, up_include):
        if not d.is_dir():
            raise LauncherError(f"{tag} В исходниках PS2Recomp нет каталога {d}.")

    output_dir = Path(output_dir).resolve()
    gen_cpp = {p.name: p for p in sorted(output_dir.glob("*.cpp"))}
    gen_hdr = {p.name: p for p in sorted(output_dir.glob("*.h")) + sorted(output_dir.glob("*.hpp"))
               + sorted(output_dir.glob("*.inc"))}
    for name, path in (overlays or {}).items():
        if name not in gen_cpp:
            raise LauncherError(f"Исходный файл отсутствует в проекте: {name}")
        gen_cpp[name] = Path(path)
    if GENERATED_REGISTER not in gen_cpp:
        raise LauncherError(f"{tag} В {output_dir} нет {GENERATED_REGISTER}. Сначала выполните рекомпиляцию.")

    host = Path(project.dir) / "host"
    mirror = host / "ps2recomp"
    host.mkdir(parents=True, exist_ok=True)
    mode_file = host / ".link_mode"
    mode = mode_file.read_text(encoding="utf-8").strip() if mode_file.is_file() else ""
    if mode not in _LINK_MODES:
        mode = _probe_mode(host)
        mode_file.write_text(mode, encoding="utf-8")
    placer = _Placer(mode)

    try:
        # top level of the checkout
        top = {p.name: p for p in src_root.iterdir() if p.name not in (".git", "ps2xRuntime", "CMakeLists.txt")}
        _sync_entries(placer, mirror, top, keep=("ps2xRuntime", "CMakeLists.txt"))
        # ps2xRuntime: everything linked except src/ and include/
        rt_entries = {p.name: p for p in rt.iterdir() if p.name not in ("src", "include")}
        _sync_entries(placer, mirror / "ps2xRuntime", rt_entries, keep=("src", "include"))
        # ps2xRuntime/src: everything linked except runner/
        src_entries = {p.name: p for p in up_src.iterdir() if p.name != "runner"}
        _sync_entries(placer, mirror / "ps2xRuntime" / "src", src_entries, keep=("runner",))
        # runner: upstream runner files except placeholder register_functions.cpp + generated cpp
        runner = {p.name: p for p in sorted(up_runner.iterdir()) if p.name != GENERATED_REGISTER}
        clash = sorted(n for n in gen_cpp if n in runner)
        if clash:
            raise LauncherError(
                f"{tag} Сгенерированные файлы совпадают по имени с файлами рантайма в src/runner: {', '.join(clash)}"
            )
        runner.update(gen_cpp)
        _sync_entries(placer, mirror / "ps2xRuntime" / "src" / "runner", runner)
        # include: upstream headers, generated headers take precedence (upstream layout)
        inc = {p.name: p for p in sorted(up_include.iterdir())}
        inc.update(gen_hdr)
        _sync_entries(placer, mirror / "ps2xRuntime" / "include", inc)
    except LauncherError:
        raise
    except OSError as exc:
        raise LauncherError(f"{tag} Не удалось подготовить каталог сборки {mirror}: {exc}") from exc

    _emit(progress, "build", None, f"Каталог исходников сборки игры: {mirror} (режим ссылок: {mode})")
    return mirror, placer.changed


# --------------------------------------------------------------------------- build

def _cmake_quote(s: str) -> str:
    return '"' + str(s).replace("\\", "/").replace('"', '\\"') + '"'


def _wrapper_text(src_root: Path, runtime_opt: str, generated_opt: str, gen_names: list[str]) -> str:
    names = " ".join(_cmake_quote(n) for n in gen_names)
    return "\n".join([
        "# Generated by ps2launcher.build - do not edit.",
        "# Per-game wrapper: includes the upstream top-level CMakeLists unchanged and then",
        "# applies optimisation flags. The generated game sources sit in",
        "# ps2xRuntime/src/runner and ps2xRuntime/include of this mirror, which is where",
        "# upstream expects them (ps2xRuntime/Readme.md:11, ps2xRuntime/CMakeLists.txt:442-444).",
        "cmake_minimum_required(VERSION 3.21)",
        "project(ps2launcher_game LANGUAGES C CXX)",
        f"set(PS2LAUNCHER_RUNTIME_OPT {_cmake_quote(runtime_opt)})",
        f"set(PS2LAUNCHER_GENERATED_OPT {_cmake_quote(generated_opt)})",
        f"set(PS2LAUNCHER_GENERATED_NAMES {names})",
        "# Directory compile options are inherited by subdirectories added later,",
        "# so they must be set before the upstream file adds ps2xRuntime/ps2xIOP.",
        'if(NOT PS2LAUNCHER_RUNTIME_OPT STREQUAL "")',
        '    separate_arguments(_ps2l_rt NATIVE_COMMAND "${PS2LAUNCHER_RUNTIME_OPT}")',
        "    add_compile_options(${_ps2l_rt})",
        "endif()",
        f"include({_cmake_quote(Path(src_root).resolve().as_posix() + '/CMakeLists.txt')})",
        "",
        f"set(PS2LAUNCHER_TARGET {RUNNER_TARGET})",
        f"if(TARGET {RUNNER_TARGET})",
        "    set(_ps2l_gen_srcs \"\")",
        "    foreach(_n IN LISTS PS2LAUNCHER_GENERATED_NAMES)",
        '        set(_p "${CMAKE_CURRENT_SOURCE_DIR}/ps2xRuntime/src/runner/${_n}")',
        "        if(EXISTS \"${_p}\")",
        '            list(APPEND _ps2l_gen_srcs "${_p}")',
        "        endif()",
        "    endforeach()",
        "    if(_ps2l_gen_srcs)",
        "        # Compile generated code as individual TUs: per-file flags are honoured and a",
        "        # change in one generated file does not rebuild a whole unity batch.",
        "        # TARGET_DIRECTORY is required: source-file properties set from the top-level",
        "        # directory do not reach sources that belong to the ps2xRuntime subdirectory.",
        "        set_property(SOURCE ${_ps2l_gen_srcs} TARGET_DIRECTORY ${PS2LAUNCHER_TARGET} PROPERTY SKIP_UNITY_BUILD_INCLUSION TRUE)",
        '        if(NOT PS2LAUNCHER_GENERATED_OPT STREQUAL "")',
        '            separate_arguments(_ps2l_gen NATIVE_COMMAND "${PS2LAUNCHER_GENERATED_OPT}")',
        "            set_property(SOURCE ${_ps2l_gen_srcs} TARGET_DIRECTORY ${PS2LAUNCHER_TARGET} APPEND PROPERTY COMPILE_OPTIONS ${_ps2l_gen})",
        "        endif()",
        "    endif()",
        "endif()",
        "",
    ])


def _write_wrapper(mirror: Path, text: str) -> bool:
    cml = mirror / "CMakeLists.txt"
    if not _is_link(cml) and cml.is_file() and cml.read_text(encoding="utf-8") == text:
        return False
    if os.path.lexists(cml):
        _remove(cml)
    cml.write_text(text, encoding="utf-8")
    return True


def _find_exe(build_dir: Path) -> Optional[Path]:
    found: list[Path] = []
    for n in (RUNNER_TARGET + ".exe", RUNNER_TARGET):
        found.extend(p for p in build_dir.rglob(n) if p.is_file())
    if not found:
        return None
    found.sort(key=lambda p: (p.parent.name != "ps2xRuntime", len(p.parts), -p.stat().st_mtime))
    return found[0]


def _flags(s: Optional[str]) -> str:
    return " ".join((s or "").split())


def build_runner(project: GameProject, tc: Toolchain, progress: Optional[ProgressCb] = None, *,
                 raylib_dir: Optional[Path] = None,
                 runtime_opt: str = "-O2",
                 generated_opt: Optional[str] = None,
                 build_type: str = "Release",
                 jobs: Optional[int] = None,
                 lto: Optional[bool] = None,
                 extra_cmake_args: Optional[list[str]] = None, overlays=None) -> Path:
    """Configure + build ps2EntryRunner with this game's generated sources.

    Copies the result to project.dir/bin/<serial>.exe and returns that path.

    raylib_dir: local raylib sources -> -DFETCHCONTENT_SOURCE_DIR_RAYLIB=<dir> (offline build).
    runtime_opt: optimisation flags for the runtime (default "-O2").
    generated_opt: optimisation flags for generated game .cpp, e.g. "-O1" to shorten
        compilation; None = same as runtime_opt.
    lto: None = upstream default; False passes -DPS2X_ENABLE_LTO=OFF.
    jobs: parallel build jobs, default os.cpu_count().
    """
    step = "build"
    pdir = Path(project.dir)
    tag = f"[{project.serial}]"

    out_dir = Path(project.output_dir) if project.output_dir else None
    if out_dir is None and project.config_toml is not None:
        out_dir = read_config_output_dir(_resolve(pdir, project.config_toml), pdir)
    if out_dir is None:
        out_dir = pdir / "output"
    out_dir = _resolve(pdir, out_dir)
    if not out_dir.is_dir() or not any(out_dir.glob("*.cpp")):
        raise LauncherError(f"{tag} Нет сгенерированного кода в {out_dir}. Сначала выполните рекомпиляцию.")

    if not Path(tc.cmake).is_file() and shutil.which(str(tc.cmake)) is None:
        raise LauncherError(f"{tag} Не найден cmake: {tc.cmake}")
    if raylib_dir is not None and not Path(raylib_dir).is_dir():
        raise LauncherError(f"{tag} Каталог локальной raylib не найден: {raylib_dir}")

    runtime_opt = _flags(runtime_opt)
    gen_opt = runtime_opt if generated_opt is None else _flags(generated_opt)

    logs = pdir / "logs"
    build_dir = _resolve(pdir, Path(project.build_dir) if project.build_dir else pdir / "build")

    _emit(progress, step, 0.0, "Подготовка каталога сборки игры")
    mirror, mirror_changed = prepare_host_tree(project, tc, out_dir, progress, **({'overlays': overlays} if overlays else {}))
    gen_names = sorted(p.name for p in out_dir.glob("*.cpp"))
    wrapper_changed = _write_wrapper(
        mirror, _wrapper_text(Path(tc.ps2recomp_src), runtime_opt, gen_opt, gen_names))

    env = _toolchain_env(tc)
    cfg_args = [
        str(tc.cmake), "-S", str(mirror), "-B", str(build_dir), "-G", "Ninja",
        f"-DCMAKE_MAKE_PROGRAM={Path(tc.ninja)}",
        f"-DCMAKE_C_COMPILER={Path(tc.cc)}",
        f"-DCMAKE_CXX_COMPILER={Path(tc.cxx)}",
        f"-DCMAKE_BUILD_TYPE={build_type}",
        "-DCMAKE_POLICY_VERSION_MINIMUM=3.5",
        "-DPS2X_BUILD_RECOMP=OFF",
        "-DPS2X_BUILD_ANALYZER=OFF",
        "-DPS2X_BUILD_STUDIO=OFF",
        "-DPS2X_BUILD_TEST=OFF",
        "-DPS2X_ENABLE_DEBUG_UI=OFF",
        "-DPS2X_ENABLE_FFMPEG=OFF",
        "-DPS2X_ENABLE_AGRESSIVE_LOGS=OFF",
        "-DBUILD_EXAMPLES=OFF",
    ]
    if raylib_dir is not None:
        cfg_args.append(f"-DFETCHCONTENT_SOURCE_DIR_RAYLIB={Path(raylib_dir).resolve().as_posix()}")
    if lto is not None:
        cfg_args.append(f"-DPS2X_ENABLE_LTO={'ON' if lto else 'OFF'}")
    if gen_opt != runtime_opt:
        # The runner PCH is built with the runtime flags; compiling generated files with a
        # different -O level makes GCC/Clang warn "created and used with differing settings"
        # and rebuild without the PCH, so turn the runner PCH off in that case.
        cfg_args.append("-DPS2X_ENABLE_RUNNER_PCH=OFF")
    if extra_cmake_args:
        cfg_args.extend(str(a) for a in extra_cmake_args)

    stamp = build_dir / _STAMP
    sig = hashlib.sha256("\0".join(cfg_args[1:]).encode("utf-8")).hexdigest()
    cache = build_dir / "CMakeCache.txt"
    need_cfg = (not cache.is_file() or not stamp.is_file()
                or stamp.read_text(encoding="utf-8").strip() != sig
                or mirror_changed or wrapper_changed)

    if need_cfg:
        _emit(progress, step, 0.05, "Конфигурация CMake")
        rc, lines = _run_streamed(cfg_args, pdir, env, logs / "cmake_configure.log", step, progress)
        if rc != 0:
            raise LauncherError(
                f"{tag} Конфигурация CMake завершилась с ошибкой (код {rc}). "
                f"Лог: {logs / 'cmake_configure.log'}\nПоследние строки лога:\n{_tail(lines)}"
            )
        build_dir.mkdir(parents=True, exist_ok=True)
        stamp.write_text(sig, encoding="utf-8")
    else:
        _emit(progress, step, 0.05, "Конфигурация CMake актуальна, повторная конфигурация не нужна")

    n = max(1, int(jobs or os.cpu_count() or 1))
    build_cmd = [str(tc.cmake), "--build", str(build_dir), "--target", RUNNER_TARGET, "-j", str(n)]
    _emit(progress, step, 0.1, f"Сборка {RUNNER_TARGET} (потоков: {n})")
    rc, lines = _run_streamed(build_cmd, pdir, env, logs / "build.log", step, progress)
    if rc != 0:
        raise LauncherError(
            f"{tag} Сборка {RUNNER_TARGET} завершилась с ошибкой (код {rc}). "
            f"Лог: {logs / 'build.log'}\nПоследние строки лога:\n{_tail(lines)}"
        )

    exe = _find_exe(build_dir)
    if exe is None:
        raise LauncherError(
            f"{tag} Сборка завершилась, но {RUNNER_TARGET} не найден в {build_dir}. Лог: {logs / 'build.log'}"
        )
    bin_dir = pdir / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    dest = bin_dir / f"{_safe_name(project.serial)}.exe"
    tmp = dest.with_name(dest.name + ".tmp")
    shutil.copy2(exe, tmp)
    os.replace(tmp, dest)
    # DLLs staged by the build next to the exe (e.g. ffmpeg) must accompany the copy.
    for dll in exe.parent.glob("*.dll"):
        shutil.copy2(dll, bin_dir / dll.name)

    project.build_dir = build_dir
    project.output_dir = out_dir
    project.exe = dest
    _emit(progress, step, 1.0, f"Готово: {dest}")
    return dest
