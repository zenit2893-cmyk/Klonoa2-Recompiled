import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ps2launcher import runner, toolchain
from ps2launcher.models import DiscInfo, GameProject, LauncherError, Region, Toolchain

# Keep the real class: the Windows fixture replaces subprocess.Popen with an adapter.
REAL_POPEN = subprocess.Popen

FAKE = r'''
import json, os, signal, sys, time
from pathlib import Path

# The Windows test adapter stores the actual script beside the fake exe.
mode = os.environ.get("FAKE_MODE", "normal")
report = os.environ.get("FAKE_REPORT")
if report:
    data = {
        "argv": sys.argv[1:],
        "cwd": os.getcwd(),
        "env": {k: v for k, v in os.environ.items()
                if k.upper() in ("PATH", "FAKE_CUSTOM", "PS2X_PERF_LOG", "PS2X_GS_THREADS",
                                 "PS2X_GS_STATS", "PS2X_GS_ASYNC", "KL_GPU", "KL_STRICT_VU")},
        "mc0": Path("mc0").is_dir(),
        "mc1": Path("mc1").is_dir(),
        "pid": os.getpid(),
    }
    tmp = Path(report + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, report)

if mode == "sleep":
    print("before sleep", flush=True)
    time.sleep(60)
elif mode == "ignore":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    print("ignoring", flush=True)
    time.sleep(60)
elif mode == "live":
    gate = Path(os.environ["FAKE_GATE"])
    sys.stdout.write("первая")
    sys.stdout.flush()
    time.sleep(0.1)
    sys.stdout.write(" строка\n")
    sys.stdout.flush()
    end = time.time() + 10
    while not gate.exists() and time.time() < end:
        time.sleep(0.02)
    if not gate.exists():
        sys.exit(9)
    sys.stdout.write("последняя")
else:
    print("Привет из игры", flush=True)
    print("ошибка рантайма", file=sys.stderr, flush=True)
sys.stdout.flush()
sys.exit(int(os.environ.get("FAKE_EXIT", "0")))
'''


@pytest.fixture
def setup(tmp_path, monkeypatch):
    base = tmp_path / "ps2 рекомпиляций"
    disc_dir = base / "диск & данные"
    disc_dir.mkdir(parents=True)
    boot = disc_dir / "SCES_503.54"
    boot.write_bytes(b"fake")
    bindir = base / "сборка"
    bindir.mkdir()

    if os.name == "nt":
        exe = bindir / "Игра.exe"
        script = bindir / "fake_game.py"
        script.write_text(FAKE, encoding="utf-8")
        exe.write_bytes(b"")
        real_popen = subprocess.Popen

        def adapter(args, *a, **kw):
            if isinstance(args, list) and args and args[0] == str(exe):
                args = [sys.executable, str(script), *args[1:]]
            return real_popen(args, *a, **kw)

        monkeypatch.setattr(runner.subprocess, "Popen", adapter)
    else:
        exe = bindir / "Игра.exe"
        exe.write_text(f"#!{sys.executable}\n" + FAKE, encoding="utf-8")
        exe.chmod(0o755)

    toolbin = base / "инструменты"
    tc = Toolchain(
        root=base,
        ps2recomp_src=base / "PS2Recomp",
        ps2_analyzer=toolbin / "analyzer",
        ps2_recomp=toolbin / "recomp",
        cmake=toolbin / "cmake",
        ninja=toolbin / "ninja",
        cc=toolbin / "clang",
        cxx=toolbin / "clang++",
        env_path_prepend=[toolbin],
    )

    def fake_toolchain_env(t):
        env = dict(os.environ)
        key = next((k for k in env if k.upper() == "PATH"), "PATH")
        env[key] = str(toolbin) + os.pathsep + env.get(key, "")
        return env

    monkeypatch.setattr(toolchain, "toolchain_env", fake_toolchain_env)
    for name in list(runner.KNOWN_ENV) + list(runner.FORK_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PYTHONIOENCODING", "utf-8")
    monkeypatch.setenv("PYTHONUTF8", "1")

    project = GameProject(
        serial="SCES_503.54",
        dir=base,
        disc=DiscInfo(base / "игра.iso", "SCES_503.54", Region.PAL, boot, disc_dir),
        exe=exe,
    )
    report = base / "report.json"
    project.run.extra_env["FAKE_REPORT"] = str(report)
    return project, tc, report


def logs(project):
    return sorted((project.dir / "logs").glob("run-*.log"))


def read_report(report, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        if report.exists():
            return json.loads(report.read_text(encoding="utf-8"))
        time.sleep(0.02)
    raise AssertionError("fake game did not write its report")


def test_env_defaults_and_toolchain(setup, monkeypatch):
    project, tc, _ = setup
    monkeypatch.setattr(runner.os, "cpu_count", lambda: 12)
    monkeypatch.setenv("LAUNCHER_TEST_BASE", "исходное")
    before = dict(os.environ)
    env = runner.runner_env(project, tc)
    assert env["LAUNCHER_TEST_BASE"] == "исходное"
    path = next(v for k, v in env.items() if k.upper() == "PATH")
    assert path.split(os.pathsep)[0] == str(tc.env_path_prepend[0])
    assert env["PS2X_GS_THREADS"] == "10"
    assert "PS2X_PERF_LOG" not in env
    assert "KL_GPU" not in env and "KL_STRICT_VU" not in env
    assert dict(os.environ) == before


@pytest.mark.parametrize("cpus,expected", [(None, 2), (1, 2), (2, 2), (4, 2), (8, 6)])
def test_thread_count(setup, monkeypatch, cpus, expected):
    project, tc, _ = setup
    monkeypatch.setattr(runner.os, "cpu_count", lambda: cpus)
    assert runner.runner_env(project, tc)["PS2X_GS_THREADS"] == str(expected)


def test_presence_switches_and_extra_override(setup, monkeypatch):
    project, tc, _ = setup
    monkeypatch.setenv("PS2X_PERF_LOG", "1")
    monkeypatch.setenv("PS2X_GS_STATS", "0")
    env = runner.runner_env(project, tc)
    assert "PS2X_PERF_LOG" not in env
    assert "PS2X_GS_STATS" not in env

    project.run.perf_log = True
    project.run.extra_env.update(PS2X_GS_THREADS="3", PS2X_GS_ASYNC="0", KL_GPU="0")
    env = runner.runner_env(project, tc)
    assert env["PS2X_PERF_LOG"] == "1"
    assert env["PS2X_GS_THREADS"] == "3"
    assert env["PS2X_GS_ASYNC"] == "0"
    assert "KL_GPU" not in env

    project.run.extra_env["PS2X_PERF_LOG"] = "0"
    assert "PS2X_PERF_LOG" not in runner.runner_env(project, tc)
    project.run.extra_env["PS2X_GS_THREADS"] = None
    assert "PS2X_GS_THREADS" not in runner.runner_env(project, tc)


def test_unsupported_options_warn(setup, caplog):
    project, tc, _ = setup
    events = []
    project.run.gpu = True
    project.run.vu_mode = "strict"
    assert runner.run_game(project, tc, wait=True, progress=lambda *e: events.append(e)) == 0
    warnings = [e[2] for e in events if "Предупреждение" in e[2]]
    assert len(warnings) == 2
    assert all(e[0] == "run" for e in events)
    env = runner.runner_env(project, tc)
    assert "KL_GPU" not in env and "KL_STRICT_VU" not in env
    assert "GPU" in caplog.text

    project.run.extra_env["KL_GPU"] = "1"
    assert runner.runner_env(project, tc)["KL_GPU"] == "1"


def test_invalid_options(setup):
    project, tc, _ = setup
    project.run.vu_mode = "unknown"
    with pytest.raises(LauncherError):
        runner.runner_env(project, tc)
    project.run.vu_mode = "fast"
    project.run.extra_env["BAD=NAME"] = "x"
    with pytest.raises(LauncherError):
        runner.runner_env(project, tc)
    del project.run.extra_env["BAD=NAME"]
    with pytest.raises(LauncherError):
        runner.run_game(project, tc, wait=True, timeout=-1)


def test_wait_launch_cyrillic_and_logs(setup):
    project, tc, report = setup
    events = []
    project.disc.files_dir.joinpath("mc0").mkdir()
    save = project.disc.files_dir / "mc0" / "save.dat"
    save.write_bytes(b"existing save")
    project.run.perf_log = True

    code = runner.run_game(project, tc, wait=True, timeout=10, progress=lambda *e: events.append(e))
    assert code == 0
    data = read_report(report)
    assert data["argv"] == ["SCES_503.54"]
    assert Path(data["cwd"]).resolve() == project.disc.files_dir.resolve()
    assert data["mc0"] and data["mc1"]
    assert data["env"]["PS2X_PERF_LOG"] == "1"
    assert save.read_bytes() == b"existing save"
    assert runner.memory_card_dirs(project) == (
        project.disc.files_dir / "mc0",
        project.disc.files_dir / "mc1",
    )

    (log,) = logs(project)
    text = log.read_text(encoding="utf-8")
    assert "Привет из игры" in text and "ошибка рантайма" in text
    lines = [e[2] for e in events]
    assert "Привет из игры" in lines and "ошибка рантайма" in lines
    assert events[-1][1] == 1.0


def test_nonzero_exit_and_unique_logs(setup):
    project, tc, _ = setup
    project.run.extra_env["FAKE_EXIT"] = "7"
    assert runner.run_game(project, tc, wait=True, timeout=10) == 7
    assert runner.run_game(project, tc, wait=True, timeout=10) == 7
    assert len(logs(project)) == 2


def test_relative_paths_and_nested_boot(setup, monkeypatch):
    project, tc, report = setup
    nested = project.disc.files_dir / "СИСТЕМА"
    nested.mkdir()
    boot = nested / "BOOT.ELF"
    project.disc.boot_elf.rename(boot)
    project.disc.boot_elf = boot
    monkeypatch.chdir(project.dir.parent)
    project.exe = project.exe.relative_to(project.dir.parent)
    project.dir = project.dir.relative_to(project.dir.parent)
    assert runner.run_game(project, tc, wait=True, timeout=10) == 0
    assert read_report(report)["argv"] == [str(Path("СИСТЕМА") / "BOOT.ELF")]
    assert (nested / "mc0").is_dir() and (nested / "mc1").is_dir()


def test_nonblocking(setup):
    project, tc, report = setup
    project.run.extra_env["FAKE_MODE"] = "sleep"
    proc = runner.run_game(project, tc)
    try:
        assert isinstance(proc, REAL_POPEN)
        read_report(report)
        assert proc.poll() is None
        end = time.time() + 5
        while time.time() < end and not runner.tail_log(proc.log_file, 5):
            time.sleep(0.02)
        assert runner.tail_log(proc.log_file, 5) == ["before sleep"]
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def test_nonblocking_timeout(setup):
    project, tc, _ = setup
    project.run.extra_env["FAKE_MODE"] = "sleep"
    proc = runner.run_game(project, tc, timeout=0.3)
    try:
        assert proc.wait(timeout=10) != 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


@pytest.mark.parametrize("missing", ["exe", "noexe", "disc", "folder", "boot", "outside"])
def test_validation(setup, missing, tmp_path):
    project, tc, report = setup
    if missing == "exe":
        project.exe.unlink()
    elif missing == "noexe":
        project.exe = None
    elif missing == "disc":
        project.disc = None
    elif missing == "folder":
        project.disc.files_dir = tmp_path / "нет папки"
    elif missing == "boot":
        project.disc.boot_elf.unlink()
    elif missing == "outside":
        outside = tmp_path / "OTHER.ELF"
        outside.write_bytes(b"fake")
        project.disc.boot_elf = outside
    with pytest.raises(LauncherError) as err:
        runner.run_game(project, tc, wait=True)
    assert any("а" <= c.lower() <= "я" for c in str(err.value))
    assert not report.exists()


def test_memory_card_conflict(setup):
    project, tc, report = setup
    (project.disc.files_dir / "mc1").write_bytes(b"not a directory")
    with pytest.raises(LauncherError, match="карт памяти"):
        runner.run_game(project, tc, wait=True)
    assert not report.exists()


def test_launch_failure(setup, monkeypatch):
    project, tc, _ = setup

    def fail(*args, **kwargs):
        raise OSError("cannot start")

    monkeypatch.setattr(runner.subprocess, "Popen", fail)
    with pytest.raises(LauncherError, match="Не удалось запустить"):
        runner.run_game(project, tc)


def test_streaming_is_live(setup, tmp_path):
    project, tc, _ = setup
    gate = tmp_path / "gate"
    project.run.extra_env.update(FAKE_MODE="live", FAKE_GATE=str(gate))
    lines = []

    def progress(step, fraction, line):
        lines.append(line)
        if line == "первая строка":
            gate.touch()

    assert runner.run_game(project, tc, wait=True, timeout=15, progress=progress) == 0
    assert "первая строка" in lines
    assert "последняя" in lines


@pytest.mark.parametrize("mode", ["sleep", "ignore"])
def test_timeout_stops_game(setup, monkeypatch, mode):
    project, tc, report = setup
    if mode == "ignore" and os.name == "nt":
        pytest.skip("SIGTERM cannot be ignored on Windows")
    project.run.extra_env["FAKE_MODE"] = mode
    original = runner._stop

    # Keep the ignored-SIGTERM test short while exercising the real escalation.
    if mode == "ignore":
        real_wait = subprocess.Popen.wait

        def short_wait(self, timeout=None):
            return real_wait(self, timeout=0.2 if timeout == 3 else timeout)

        monkeypatch.setattr(subprocess.Popen, "wait", short_wait)

    lines = []
    start = time.monotonic()
    with pytest.raises(LauncherError, match="истекло"):
        runner.run_game(
            project, tc, wait=True, timeout=1.5,
            progress=lambda step, fraction, line: lines.append(line),
        )
    assert runner._stop is original
    assert time.monotonic() - start < 10
    data = read_report(report)
    if mode == "sleep":
        assert "before sleep" in lines
    assert logs(project)
    # The child must have exited.
    if os.name != "nt":
        with pytest.raises(ProcessLookupError):
            os.kill(data["pid"], 0)


def test_callback_error_stops_game(setup):
    project, tc, report = setup
    project.run.extra_env["FAKE_MODE"] = "sleep"

    def progress(step, fraction, line):
        if line == "before sleep":
            raise RuntimeError("callback failed")

    with pytest.raises(RuntimeError, match="callback failed"):
        runner.run_game(project, tc, wait=True, timeout=10, progress=progress)
    if os.name != "nt":
        with pytest.raises(ProcessLookupError):
            os.kill(read_report(report)["pid"], 0)


def test_tail_log(tmp_path):
    path = tmp_path / "журнал.log"
    path.write_bytes(b"")
    assert runner.tail_log(path, 3) == []
    content = [f"строка {i}" for i in range(3000)]
    path.write_bytes((chr(13) + chr(10)).join(content).encode("utf-8"))
    assert runner.tail_log(path, 3) == content[-3:]
    assert runner.tail_log(path, 0) == []
    assert runner.tail_log(path, 5000) == content
    path.write_bytes((("кириллица" + chr(10) + chr(10) + "last" + chr(10)).encode("cp1251")))
    assert runner.tail_log(path, 3) == ["кириллица", "", "last"]
    with pytest.raises(LauncherError):
        runner.tail_log(tmp_path / "missing.log", 2)


def test_known_env_matches_reference():
    assert {
        "PS2X_PERF_LOG", "PS2X_GS_ASYNC", "PS2X_GS_THREADS",
        "PS2X_GS_STATS", "PS2X_TRACE_CALLS", "PS2X_AUDIO_CAPTURE",
    } <= runner.KNOWN_ENV.keys()
    assert all(isinstance(v, str) and v for v in runner.KNOWN_ENV.values())
