"""Tests for ps2launcher.build (recompile + build_runner). Subprocesses are mocked."""
from __future__ import annotations

import io
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ps2launcher import build  # noqa: E402
from ps2launcher.models import GameProject, LauncherError, Toolchain  # noqa: E402

SERIAL = "SCES_503.54"


class FakeProc:
    def __init__(self, output: bytes, rc: int):
        self.stdout = io.BytesIO(output)
        self._rc = rc

    def wait(self):
        return self._rc


class FakeTools:
    """Records Popen calls and simulates ps2_recomp / cmake."""

    def __init__(self):
        self.calls: list[dict] = []
        self.recomp_rc = 0
        self.configure_rc = 0
        self.build_rc = 0
        self.write_outputs = True
        self.produce_exe = True

    def popen(self, cmd, cwd=None, env=None, stdout=None, stderr=None, stdin=None):
        cmd = [str(c) for c in cmd]
        self.calls.append({"cmd": cmd, "cwd": cwd, "env": env})
        tool = Path(cmd[0]).name.lower()
        if "ps2_recomp" in tool:
            out = "loading elf\rprogress 50%\rprogress 100%\nRecompilation completed successfully\n".encode()
            if self.recomp_rc:
                out = b"line1\nError: bad config\nfatal tail marker\n"
            elif self.write_outputs:
                o = Path(cwd) / "output"
                o.mkdir(parents=True, exist_ok=True)
                (o / "f_00100008.cpp").write_text("// gen\n")
                (o / "register_functions.cpp").write_text("// table\n")
                (o / "ps2_recompiled_functions.h").write_text("#pragma once\n")
                (o / "ps2_recompiled_stubs.h").write_text("#pragma once\n")
            return FakeProc(out, self.recomp_rc)
        if "--build" in cmd:
            bdir = Path(cmd[cmd.index("--build") + 1])
            if self.build_rc:
                return FakeProc(b"compiling\nerror: boom in generated code\n", self.build_rc)
            if self.produce_exe:
                exe_dir = bdir / "ps2xRuntime"
                exe_dir.mkdir(parents=True, exist_ok=True)
                (exe_dir / "ps2EntryRunner.exe").write_bytes(b"MZ fake exe")
                (exe_dir / "avcodec.dll").write_bytes(b"dll")
            return FakeProc(b"[1/2] compile\n[2/2] link\n", 0)
        # configure
        if self.configure_rc:
            return FakeProc(b"-- Configuring\nCMake Error: raylib\n", self.configure_rc)
        bdir = Path(cmd[cmd.index("-B") + 1])
        bdir.mkdir(parents=True, exist_ok=True)
        (bdir / "CMakeCache.txt").write_text("cache\n")
        return FakeProc(b"-- Configuring done\n", 0)


@pytest.fixture
def fake(monkeypatch):
    ft = FakeTools()
    monkeypatch.setattr(build.subprocess, "Popen", ft.popen)
    return ft


@pytest.fixture
def env(tmp_path):
    root = tmp_path / "ps2 рекомпиляций"
    src = root / "PS2Recomp"
    rt = src / "ps2xRuntime"
    (rt / "src" / "runner").mkdir(parents=True)
    (rt / "src" / "lib").mkdir(parents=True)
    (rt / "include" / "runtime").mkdir(parents=True)
    (src / "ps2xIOP").mkdir()
    (src / "CMakeLists.txt").write_text("project(PS2RetroX)\n")
    (rt / "CMakeLists.txt").write_text("# runtime\n")
    (rt / "src" / "main.cpp").write_text("// main\n")
    (rt / "src" / "lib" / "ps2_runtime.cpp").write_text("// lib\n")
    (rt / "src" / "runner" / "register_functions.cpp").write_text("// placeholder\n")
    (rt / "include" / "ps2_runtime.h").write_text("// hdr\n")
    (rt / "include" / "runtime" / "ps2_memory.h").write_text("// mem\n")
    tools = root / "tools"
    tools.mkdir()
    recomp = tools / "ps2_recomp.exe"
    recomp.write_text("")
    (tools / "cmake.exe").write_text("")
    pdir = root / "launcher-games" / SERIAL
    pdir.mkdir(parents=True)
    cfg = pdir / "config.toml"
    cfg.write_text('[general]\ninput = "game/SCES_503.54"\noutput = "output"\n', encoding="utf-8")
    tc = Toolchain(root=root, ps2recomp_src=src, ps2_analyzer=tools / "ps2_analyzer.exe",
                   ps2_recomp=recomp, cmake=tools / "cmake.exe", ninja=tools / "ninja.exe",
                   cc=tools / "clang.exe", cxx=tools / "clang++.exe")
    proj = GameProject(serial=SERIAL, dir=pdir, config_toml=cfg)
    return proj, tc, src


def _snapshot(d: Path) -> dict:
    return {str(p.relative_to(d)): (p.read_bytes() if p.is_file() else None) for p in sorted(d.rglob("*"))}


# ---------------------------------------------------------------- recompile

def test_recompile_success(env, fake):
    proj, tc, _ = env
    events = []
    out = build.recompile(proj, tc, lambda *a: events.append(a))
    assert out == proj.dir / "output"
    assert proj.output_dir == out
    call = fake.calls[0]
    assert call["cmd"] == [str(tc.ps2_recomp), str(proj.config_toml)]
    assert Path(call["cwd"]) == proj.dir
    log = (proj.dir / "logs" / "recomp.log").read_text(encoding="utf-8")
    assert "Recompilation completed successfully" in log
    assert "progress 50%" in log  # \r progress split into lines
    lines = [e[2] for e in events]
    assert "Recompilation completed successfully" in lines
    assert events[-1][1] == 1.0


def test_recompile_failure_reports_tail_in_russian(env, fake):
    proj, tc, _ = env
    fake.recomp_rc = 1
    with pytest.raises(LauncherError) as ei:
        build.recompile(proj, tc)
    msg = str(ei.value)
    assert "ошибк" in msg.lower()
    assert "fatal tail marker" in msg
    assert (proj.dir / "logs" / "recomp.log").is_file()


def test_recompile_success_but_no_output(env, fake):
    proj, tc, _ = env
    fake.write_outputs = False
    with pytest.raises(LauncherError) as ei:
        build.recompile(proj, tc)
    assert ".cpp" in str(ei.value)


def test_recompile_missing_config(env, fake):
    proj, tc, _ = env
    proj.config_toml = None
    with pytest.raises(LauncherError):
        build.recompile(proj, tc)
    assert fake.calls == []


def test_recompile_output_from_config_relative(env, fake):
    proj, tc, _ = env
    proj.config_toml.write_text('[general]\noutput = "gen/cpp"\n', encoding="utf-8")
    assert build.read_config_output_dir(proj.config_toml, proj.dir) == proj.dir / "gen" / "cpp"


# ---------------------------------------------------------------- overlay

def _generate(proj):
    o = proj.dir / "output"
    o.mkdir(exist_ok=True)
    (o / "f_00100008.cpp").write_text("// gen\n")
    (o / "register_functions.cpp").write_text("// table\n")
    (o / "ps2_recompiled_functions.h").write_text("#pragma once\n")
    (o / "ps2_recompiled_stubs.h").write_text("#pragma once\n")
    proj.output_dir = o
    return o


def test_overlay_layout_and_checkout_untouched(env, fake):
    proj, tc, src = env
    o = _generate(proj)
    before = _snapshot(src)
    mirror, changed = build.prepare_host_tree(proj, tc, o)
    assert changed
    runner = mirror / "ps2xRuntime" / "src" / "runner"
    assert sorted(p.name for p in runner.iterdir()) == ["f_00100008.cpp", "register_functions.cpp"]
    assert (runner / "register_functions.cpp").read_text() == "// table\n"
    inc = mirror / "ps2xRuntime" / "include"
    assert (inc / "ps2_recompiled_functions.h").read_text() == "#pragma once\n"
    assert (inc / "ps2_runtime.h").read_text() == "// hdr\n"
    assert (inc / "runtime" / "ps2_memory.h").is_file()
    assert (mirror / "ps2xRuntime" / "src" / "main.cpp").read_text() == "// main\n"
    assert (mirror / "ps2xIOP").is_dir()
    assert _snapshot(src) == before
    _, changed2 = build.prepare_host_tree(proj, tc, o)
    assert not changed2


def test_overlay_repairs_changed_and_broken_symlinks(env, fake):
    proj, tc, src = env
    o = _generate(proj)
    host = proj.dir / "host"
    host.mkdir(parents=True, exist_ok=True)
    probe = host / "probe_link"
    try:
        os.symlink(str(src / "CMakeLists.txt"), str(probe))
    except (OSError, NotImplementedError):
        pytest.skip("symbolic links are not permitted")
    probe.unlink()

    mirror, _ = build.prepare_host_tree(proj, tc, o)
    link = mirror / "ps2xRuntime" / "src" / "main.cpp"
    expected = src / "ps2xRuntime" / "src" / "main.cpp"
    assert build._is_link(link)
    assert not build.prepare_host_tree(proj, tc, o)[1]

    for target in (src / "CMakeLists.txt", src / "missing.cpp"):
        link.unlink()
        os.symlink(str(target), str(link))
        assert build.prepare_host_tree(proj, tc, o)[1]
        assert link.resolve() == expected.resolve()
        assert not build.prepare_host_tree(proj, tc, o)[1]


@pytest.mark.parametrize("mode", ["hardlink", "copy"])
def test_overlay_fallback_modes_are_incremental(env, fake, mode):
    proj, tc, src = env
    o = _generate(proj)
    before = _snapshot(src)
    host = proj.dir / "host"
    host.mkdir(parents=True, exist_ok=True)
    (host / ".link_mode").write_text(mode, encoding="utf-8")
    build.build_runner(proj, tc)
    assert not build.prepare_host_tree(proj, tc, o)[1]
    n = len(fake.calls)
    build.build_runner(proj, tc)
    assert [c["cmd"][1] for c in fake.calls[n:]] == ["--build"]
    assert _snapshot(src) == before


def test_overlay_removes_stale_generated_files(env, fake):
    proj, tc, _ = env
    o = _generate(proj)
    (o / "old.cpp").write_text("// old\n")
    mirror, _ = build.prepare_host_tree(proj, tc, o)
    runner = mirror / "ps2xRuntime" / "src" / "runner"
    assert (runner / "old.cpp").exists()
    (o / "old.cpp").unlink()
    _, changed = build.prepare_host_tree(proj, tc, o)
    assert changed
    assert not (runner / "old.cpp").exists()


# ---------------------------------------------------------------- build

def test_build_runner_success(env, fake):
    proj, tc, src = env
    _generate(proj)
    before = _snapshot(src)
    raylib = proj.dir / "raylib"
    raylib.mkdir()
    events = []
    exe = build.build_runner(proj, tc, lambda *a: events.append(a), raylib_dir=raylib, generated_opt="-O1")
    assert exe == proj.dir / "bin" / f"{SERIAL}.exe"
    assert exe.read_bytes() == b"MZ fake exe"
    assert (exe.parent / "avcodec.dll").is_file()
    assert proj.exe == exe

    cfg = fake.calls[0]["cmd"]
    mirror = proj.dir / "host" / "ps2recomp"
    assert cfg[cfg.index("-S") + 1] == str(mirror)
    assert "-G" in cfg and "Ninja" in cfg
    assert f"-DCMAKE_CXX_COMPILER={tc.cxx}" in cfg
    assert "-DPS2X_ENABLE_FFMPEG=OFF" in cfg
    assert any(a.startswith("-DFETCHCONTENT_SOURCE_DIR_RAYLIB=") and a.endswith("/raylib") for a in cfg)
    wrapper = (mirror / "CMakeLists.txt").read_text(encoding="utf-8")
    assert 'PS2LAUNCHER_RUNTIME_OPT "-O2"' in wrapper
    assert 'PS2LAUNCHER_GENERATED_OPT "-O1"' in wrapper
    assert '"f_00100008.cpp"' in wrapper and '"register_functions.cpp"' in wrapper
    assert (src / "CMakeLists.txt").read_text() == "project(PS2RetroX)\n"

    bld = fake.calls[1]["cmd"]
    assert bld[1] == "--build" and bld[bld.index("--target") + 1] == "ps2EntryRunner"
    assert bld[bld.index("-j") + 1] == str(os.cpu_count() or 1)
    assert (proj.dir / "logs" / "build.log").is_file()
    assert (proj.dir / "logs" / "cmake_configure.log").is_file()
    assert _snapshot(src) == before
    assert events[-1][1] == 1.0


def test_build_runner_incremental_skips_configure(env, fake):
    proj, tc, _ = env
    _generate(proj)
    build.build_runner(proj, tc)
    n = len(fake.calls)
    build.build_runner(proj, tc)
    second = [c["cmd"] for c in fake.calls[n:]]
    assert len(second) == 1 and second[0][1] == "--build"
    # option change forces reconfigure
    n = len(fake.calls)
    build.build_runner(proj, tc, generated_opt="-O1")
    third = [c["cmd"] for c in fake.calls[n:]]
    assert len(third) == 2 and "-S" in third[0]


def test_build_runner_no_raylib_flag_when_not_configured(env, fake):
    proj, tc, _ = env
    _generate(proj)
    build.build_runner(proj, tc)
    assert not any(a.startswith("-DFETCHCONTENT_SOURCE_DIR_RAYLIB") for a in fake.calls[0]["cmd"])


def test_build_failure_tail(env, fake):
    proj, tc, _ = env
    _generate(proj)
    fake.build_rc = 2
    with pytest.raises(LauncherError) as ei:
        build.build_runner(proj, tc)
    assert "boom in generated code" in str(ei.value)
    assert not (proj.dir / "bin" / f"{SERIAL}.exe").exists()


def test_configure_failure(env, fake):
    proj, tc, _ = env
    _generate(proj)
    fake.configure_rc = 1
    with pytest.raises(LauncherError) as ei:
        build.build_runner(proj, tc)
    assert "CMake Error: raylib" in str(ei.value)


def test_build_without_generated_code(env, fake):
    proj, tc, _ = env
    with pytest.raises(LauncherError):
        build.build_runner(proj, tc)
    assert fake.calls == []


def test_build_missing_exe(env, fake):
    proj, tc, _ = env
    _generate(proj)
    fake.produce_exe = False
    with pytest.raises(LauncherError) as ei:
        build.build_runner(proj, tc)
    assert "ps2EntryRunner" in str(ei.value)


def test_env_fallback_without_toolchain_module(env, fake, monkeypatch):
    proj, tc, _ = env
    monkeypatch.setitem(sys.modules, "ps2launcher.toolchain", None)
    e = build._toolchain_env(tc)
    assert isinstance(e, dict)
