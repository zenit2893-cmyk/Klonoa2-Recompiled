#!/usr/bin/env python3
"""Synthetic substitutes for external PS2Recomp tools. No game data."""
from __future__ import annotations

import io
import json
import os
import platform
import re
import shlex
import struct
import shutil
import sys
import tomllib
import zipfile
from pathlib import Path

CORE_TOOLS = ("ps2_analyzer", "ps2_recomp", "cmake", "ninja")
EXTRA_TOOLS = ("clang", "clang++")


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def make_shim(directory: Path, name: str, tool: str, impl: Path,
              windows: bool | None = None) -> Path:
    """Create a POSIX script or a Windows .cmd shim.

    On Windows, also create a native .exe when pip's launcher is available,
    because the production toolchain detects PS2Recomp tools by .exe suffix.
    """
    if windows is None:
        windows = os.name == "nt"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (name + ".cmd" if windows else name)
    impl = impl.resolve()
    if windows:
        target = directory / "_ps2l_impl.py"
        if impl != target.resolve():
            shutil.copyfile(impl, target)

        lines = ["@echo off", "setlocal DisableDelayedExpansion"]
        # The shared directory survives copying a built runner into the game's
        # bin directory. Environment expansion preserves Unicode paths.
        lines += [
            'set "PS2L_SHIM_IMPL=%~dp0_ps2l_impl.py"',
            'if exist "%PS2L_SHIM_IMPL%" goto ps2l_impl_ready',
            'set "PS2L_SHIM_IMPL=%PS2L_FAKE_IMPL%"',
            ":ps2l_impl_ready",
            'set "PS2L_FAKE_DIR=%~dp0."',
        ]
        python = sys.executable
        lines += ["if defined PS2L_FAKE_PYTHON goto ps2l_environment"]
        if "%" in python or not python.isascii():
            short = _short_path(python)
            if short and short.isascii() and "%" not in short:
                python = short
        if not python.isascii():
            lines.append("chcp 65001 >nul")
        python = python.replace("%", "%%")
        lines += [
            f'"{python}" "%PS2L_SHIM_IMPL%" --ps2l-tool {tool} %*',
            "exit /b %ERRORLEVEL%",
            ":ps2l_environment",
            f'"%PS2L_FAKE_PYTHON%" "%PS2L_SHIM_IMPL%" --ps2l-tool {tool} %*',
            "exit /b %ERRORLEVEL%",
        ]
        path.write_bytes(("\r\n".join(lines) + "\r\n").encode("utf-8"))
        if os.name == "nt":
            _make_windows_exe(directory / (name + ".exe"), tool, impl)
    else:
        content = (
            "#!/bin/sh\n"
            'PS2L_FAKE_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)\n'
            "export PS2L_FAKE_DIR\n"
            f"exec {shlex.quote(sys.executable)} {shlex.quote(str(impl))} "
            f"--ps2l-tool {shlex.quote(tool)} \"$@\"\n"
        )
        path.write_text(content, encoding="utf-8", newline="\n")
        path.chmod(path.stat().st_mode | 0o755)
    return path


def _make_windows_exe(path: Path, tool: str, impl: Path) -> None:
    """Build a native Windows wrapper using the launcher bundled with pip."""
    try:
        import pip._vendor.distlib as distlib
    except ImportError:
        return
    machine = platform.machine().lower()
    if struct.calcsize("P") == 4:
        launcher_name = "t32.exe"
    elif machine in ("arm64", "aarch64"):
        launcher_name = "t64-arm.exe"
    else:
        launcher_name = "t64.exe"
    launcher = Path(distlib.__file__).parent / launcher_name
    if not launcher.is_file():
        launcher = Path(distlib.__file__).parent / "t64.exe"
    if not launcher.is_file():
        return
    shared = os.environ.get("PS2L_FAKE_IMPL") or str(impl)
    code = (
        "import os, runpy, sys\n"
        f"impl = {ascii(shared)}\n"
        f"sys.argv = [{tool!r}, '--ps2l-tool', {tool!r}] + sys.argv[1:]\n"
        "if not os.path.isfile(impl):\n"
        "    impl = os.environ.get('PS2L_FAKE_IMPL', impl)\n"
        "os.environ['PS2L_FAKE_DIR'] = os.path.dirname(os.path.abspath(__file__))\n"
        "runpy.run_path(impl, run_name='__main__')\n"
    )
    # ASCII-only bootstrap keeps its encoding unambiguous.
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as zf:
        zf.writestr("__main__.py", code.encode("utf-8"))
    python = sys.executable
    if " " in python:
        python = '"' + python + '"'
    path.write_bytes(launcher.read_bytes() + ("#!" + python + "\n").encode("utf-8") + stream.getvalue())


def _short_path(path: str) -> str | None:
    if os.name != "nt":
        return None
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(32768)
        n = ctypes.windll.kernel32.GetShortPathNameW(path, buf, len(buf))
        return buf.value if 0 < n < len(buf) else None
    except (AttributeError, OSError):
        return None


def load_json(path, default):
    if not path:
        return default
    p = Path(path)
    if not p.is_file():
        return default
    return json.loads(p.read_text(encoding="utf-8"))


def calls() -> list[dict]:
    log = os.environ.get("PS2L_FAKE_LOG")
    if not log or not Path(log).exists():
        return []
    return [json.loads(line) for line in Path(log).read_text(encoding="utf-8").splitlines() if line]


def record(tool: str, args: list[str]) -> None:
    log = os.environ.get("PS2L_FAKE_LOG")
    if log:
        data = json.dumps({"tool": tool, "args": args, "cwd": os.getcwd()}, ensure_ascii=False) + "\n"
        with open(log, "ab", buffering=0) as f:
            f.write(data.encode("utf-8"))


def error(message: str, code: int = 1) -> int:
    print(message, file=sys.stderr)
    return code


def analyzer(args: list[str]) -> int:
    if len(args) < 2:
        return error("Usage: ps2_analyzer <input_elf> <output_toml> [sce_symbol_db_dir]")
    elf, target = Path(args[0]), Path(args[1])
    if not elf.is_file():
        return error(f"Error: ELF file not found: {elf}")
    out = target.absolute().parent / "output"
    out.mkdir(parents=True, exist_ok=True)
    q = lambda s: json.dumps(str(s), ensure_ascii=False)
    write(target,
          "# Synthetic configuration produced by the fake analyzer\n"
          "[general]\n"
          f"input = {q(elf.absolute().as_posix())}\n"
          'ghidra_output = ""\n'
          f"output = {q(out.as_posix() + '/')}\n"
          "single_file_output = false\n"
          "patch_syscalls = false\n"
          "patch_cop0 = true\n"
          "patch_cache = true\n"
          "stubs = []\n"
          'entry_points = ["0x00100000"]\n'
          "skip = []\n\n"
          "[patches]\n"
          "instructions = []\n")
    print(f"Analysis complete\nTOML configuration has been written to: {target}")
    return 0


def recomp(args: list[str]) -> int:
    if not args:
        return error("Usage: ps2recomp <config.toml>")
    config_path = Path(args[0])
    with config_path.open("rb") as f:
        config = tomllib.load(f)
    general = config.get("general", {})
    elf = Path(general["input"])
    if not elf.is_file():
        return error(f"Error: input ELF not found: {elf}")
    out = Path(general["output"])
    out.mkdir(parents=True, exist_ok=True)
    entries = list(general.get("entry_points", [])) + list(config.get("entry_points", []))
    comment = "// Synthetic test output; contains no game code.\n"
    write(out / "ps2_recompiled_functions.h", comment + "#pragma once\n")
    write(out / "ps2_recompiled_stubs.h", comment + "#pragma once\n")
    write(out / "ps2_recompiled_functions.cpp",
          comment + '#include "ps2_recompiled_functions.h"\n\nvoid ps2_fake_function() {}\n')
    write(out / "register_functions.cpp", comment + "void ps2_fake_register() {}\n")
    write(out / "fake_recomp.json", json.dumps({
        "config": str(config_path.absolute()),
        "input": str(elf.absolute()),
        "entry_points": entries,
    }, ensure_ascii=False, indent=2))
    print("Recompilation completed successfully")
    return 0


def read_cache(build: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    cache = build / "CMakeCache.txt"
    if cache.exists():
        for line in cache.read_text(encoding="utf-8").splitlines():
            if not line or line.startswith(("#", "//")) or "=" not in line:
                continue
            key, value = line.split("=", 1)
            result[key.split(":", 1)[0]] = value
    return result


def cmake(args: list[str]) -> int:
    if args and args[0] == "--build":
        if len(args) < 2:
            return error("CMake Error: --build requires a directory")
        build = Path(args[1]).absolute()
        targets: list[str] = []
        i = 2
        while i < len(args):
            a = args[i]
            if a in ("--target", "-t"):
                i += 1
                while i < len(args) and not args[i].startswith("-"):
                    targets.append(args[i])
                    i += 1
                continue
            if a.startswith("--target="):
                targets.append(a.split("=", 1)[1])
            elif a in ("--config", "--parallel", "-j"):
                if i + 1 < len(args) and not args[i + 1].startswith("-"):
                    i += 1
            elif a == "--":
                break
            i += 1
        return build_targets(build, targets)
    if args and args[0] == "--install":
        return 0
    if args and args[0] == "-E":
        return cmake_e(args[1:])

    source = build = None
    generator = "Ninja"
    definitions: dict[str, str] = {}
    positional: list[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        matched = False
        for opt in ("-S", "-B", "-G", "-D", "-A", "-T", "-C", "-U"):
            if not a.startswith(opt):
                continue
            if a == opt:
                i += 1
                if i >= len(args):
                    return error(f"CMake Error: {opt} requires a value")
                value = args[i]
            else:
                value = a[len(opt):]
            if opt == "-S":
                source = value
            elif opt == "-B":
                build = value
            elif opt == "-G":
                generator = value
            elif opt == "-D":
                key, _, val = value.partition("=")
                definitions[key.split(":", 1)[0]] = val
            matched = True
            break
        if not matched and not a.startswith("-"):
            positional.append(a)
        i += 1

    if source is None and positional:
        source = positional[0]
    build_path = Path(build or ".").absolute()
    if source is not None and build is None:
        candidate = Path(source)
        if (candidate / "CMakeCache.txt").is_file() and not (candidate / "CMakeLists.txt").is_file():
            build_path = candidate.absolute()
            source = None
    cache = {} if "--fresh" in args else read_cache(build_path)
    if source is None:
        source = cache.get("CMAKE_HOME_DIRECTORY")
    if source is None:
        return error("CMake Error: source directory not specified")
    source_path = Path(source).absolute()
    if not (source_path / "CMakeLists.txt").is_file():
        return error(f"CMake Error: CMakeLists.txt not found in {source_path}")
    cache.update(definitions)
    cache["CMAKE_HOME_DIRECTORY"] = source_path.as_posix()
    if any(a == "-G" or (a.startswith("-G") and len(a) > 2) for a in args):
        cache["CMAKE_GENERATOR"] = generator
    else:
        cache.setdefault("CMAKE_GENERATOR", generator)
    cache.setdefault("CMAKE_BUILD_TYPE", "Release")
    lines = ["# Synthetic CMake cache"] + [f"{k}:UNINITIALIZED={v}" for k, v in cache.items()]
    write(build_path / "CMakeCache.txt", "\n".join(lines) + "\n")
    write(build_path / "build.ninja", "# Synthetic Ninja file\n")
    write(build_path / "compile_commands.json", "[]\n")
    print("-- Configuring done\n-- Generating done\n-- Build files have been written")
    return 0


def cmake_e(args: list[str]) -> int:
    if not args:
        return error("CMake Error: -E requires a command", 2)
    cmd, rest = args[0], args[1:]
    if cmd == "make_directory":
        for p in rest:
            Path(p).mkdir(parents=True, exist_ok=True)
    elif cmd in ("copy", "copy_if_different", "copy_file"):
        src, dst = Path(rest[-2]), Path(rest[-1])
        if dst.is_dir():
            dst = dst / src.name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    elif cmd == "copy_directory":
        shutil.copytree(rest[0], rest[1], dirs_exist_ok=True)
    elif cmd == "remove":
        recursive = any(x.lower() == "-r" for x in rest)
        for p in rest:
            if not p.startswith("-"):
                path = Path(p)
                if path.is_dir() and recursive:
                    shutil.rmtree(path)
                elif path.is_file():
                    path.unlink()
    elif cmd == "echo":
        print(" ".join(rest))
    elif cmd in ("touch", "touch_nocreate"):
        for p in rest:
            Path(p).touch()
    elif cmd == "rename":
        Path(rest[0]).replace(rest[1])
    else:
        return error(f"CMake Error: unsupported fake command -E {cmd}", 2)
    return 0


def build_targets(build: Path, targets: list[str]) -> int:
    cache = read_cache(build)
    if not cache:
        return error(f"Error: build directory is not configured: {build}")
    selected = targets or ["ps2_analyzer", "ps2_recomp", "ps2EntryRunner"]
    print(f"[1/1] Building {', '.join(selected)}")
    impl = Path(__file__).resolve()
    for target in selected:
        if target in ("all", "ALL_BUILD"):
            return build_targets(build, [])
        if target == "clean":
            continue
        if target == "ps2_analyzer":
            make_shim(build / "ps2xAnalyzer", target, "ps2_analyzer", impl)
        elif target == "ps2_recomp":
            make_shim(build / "ps2xRecomp", target, "ps2_recomp", impl)
        elif target in ("ps2EntryRunner", "ps2_runner", "ps2runtime", "ps2xRuntime"):
            name = "ps2EntryRunner" if target in ("ps2runtime", "ps2xRuntime") else target
            make_shim(build / "ps2xRuntime", name, "runner", impl)
        else:
            safe = re.sub(r"[^A-Za-z0-9_.+-]", "_", target)
            make_shim(build / "ps2xRuntime", safe, "runner", impl)
    write(build / "fake_build.json", json.dumps({
        "cache": cache,
        "build": str(build),
        "source": cache.get("CMAKE_HOME_DIRECTORY", ""),
    }, ensure_ascii=False, indent=2))
    return 0


def ninja(args: list[str]) -> int:
    build = Path.cwd()
    targets: list[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        if a in ("-C", "-f", "-j", "-k", "-l"):
            i += 1
            if i >= len(args):
                return error(f"ninja: error: {a} requires a value", 2)
            if a == "-C":
                build = Path(args[i])
        elif a.startswith("-C") and len(a) > 2:
            build = Path(a[2:])
        elif a == "-t":
            print("\n".join(["ps2_analyzer", "ps2_recomp", "ps2EntryRunner"]))
            return 0
        elif not a.startswith("-"):
            targets.append(a)
        i += 1
    return build_targets(build.absolute(), targets)


def compiler(args: list[str]) -> int:
    if "-o" in args:
        i = args.index("-o")
        if i + 1 < len(args):
            path = Path(args[i + 1]).absolute()
            name = path.stem if os.name == "nt" and path.suffix == ".exe" else path.name
            make_shim(path.parent, name, "runner", Path(__file__).resolve())
    return 0


def runner(control: dict) -> int:
    behavior = control.get("runner", {})
    entries: set[int] = set()
    shim_dir = os.environ.get("PS2L_FAKE_DIR")
    generated: list[Path] = []
    if shim_dir:
        here = Path(shim_dir)
        for base in [here, *here.parents]:
            meta_path = base / "fake_build.json"
            if meta_path.is_file():
                meta = load_json(meta_path, {})
                for value in meta.get("cache", {}).values():
                    if value:
                        try:
                            p = Path(value)
                            if p.is_dir():
                                generated.append(p / "fake_recomp.json")
                        except (OSError, ValueError):
                            pass
                break
    for base in [Path.cwd(), *Path.cwd().parents]:
        generated.append(base / "output" / "fake_recomp.json")
        if base.name == "launcher-games":
            break
    # Prefer the generated output recorded for this process's game.
    project_root = next((b for b in [Path.cwd(), *Path.cwd().parents]
                         if (b / "output" / "fake_recomp.json").is_file()), None)
    if project_root is not None:
        generated = [project_root / "output" / "fake_recomp.json"]

    for path in generated:
        try:
            if path.is_file():
                for value in json.loads(path.read_text(encoding="utf-8")).get("entry_points", []):
                    try:
                        entries.add(int(str(value).split("@")[-1], 0))
                    except ValueError:
                        pass
        except (OSError, ValueError):
            pass

    remaining = []
    for value in behavior.get("missing_functions", []):
        n = int(value, 0) if isinstance(value, str) else int(value)
        if n not in entries:
            remaining.append(n)
    print("Synthetic PS2 runner started", flush=True)
    for n in remaining:
        print(f"Error: No exact recompiled function for guest PC 0x{n:X}", file=sys.stderr, flush=True)
    if behavior.get("stdout"):
        print(behavior["stdout"], flush=True)
    if remaining:
        return int(behavior.get("missing_code", 2))
    return int(behavior.get("code", 0))


def phase_matches(tool: str, args: list[str], phase: str | None) -> bool:
    if phase == "configure":
        return tool == "cmake" and (not args or args[0] != "--build")
    if phase == "build":
        return tool == "ninja" or (tool == "cmake" and bool(args) and args[0] == "--build")
    return True


def main(default_tool: str | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    args = sys.argv[1:]
    tool = default_tool or Path(sys.argv[0]).stem
    if len(args) >= 2 and args[0] == "--ps2l-tool":
        tool, args = args[1], args[2:]
    record(tool, args)
    control = load_json(os.environ.get("PS2L_FAKE_CONTROL"), {})
    if args[:1] == ["--version"]:
        versions = {
            "ps2_analyzer": "ps2_analyzer 1.0.0-fake",
            "ps2_recomp": "ps2_recomp 1.0.0-fake",
            "cmake": "cmake version 3.30.0",
            "ninja": "1.12.1",
            "clang": "clang version 18.1.0",
            "clang++": "clang version 18.1.0",
        }
        print(versions.get(tool, tool + " fake"))
        return 0

    failure = control.get("failures", {}).get(tool)
    if failure and phase_matches(tool, args, failure.get("phase")):
        limit = failure.get("times")
        matches = True
        if limit is not None:
            history = calls()
            start = int(failure.get("start", 0))
            previous = sum(
                1 for c in history[start:len(history) - 1]
                if c["tool"] == tool and c["args"][:1] != ["--version"]
                and phase_matches(tool, c["args"], failure.get("phase"))
            )
            matches = previous < int(limit)
        if matches:
            return error(failure.get("message") or f"{tool}: simulated failure",
                         int(failure.get("code", 1)))
    try:
        if tool == "ps2_analyzer":
            return analyzer(args)
        if tool == "ps2_recomp":
            return recomp(args)
        if tool == "cmake":
            return cmake(args)
        if tool == "ninja":
            return ninja(args)
        if tool in EXTRA_TOOLS:
            return compiler(args)
        if tool == "runner":
            return runner(control)
        return error(f"Unknown fake tool: {tool}", 2)
    except (OSError, ValueError, KeyError) as exc:
        return error(f"{tool}: Error: {exc}")


if __name__ == "__main__":
    raise SystemExit(main())
