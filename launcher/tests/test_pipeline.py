from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import threading
import types
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from ps2launcher.library import Library
from ps2launcher.models import (
    DiscInfo,
    GameProject,
    LauncherError,
    OwnershipRecord,
    Region,
    StepStatus,
    Toolchain,
)
from ps2launcher.pipeline import Pipeline, PipelineCancelled, serial_from_cnf

SERIAL = "SCES_503.54"
MISSING = "Error: No exact recompiled function for guest PC 0x00123450"


class FakeModules:
    def __init__(self, root: Path):
        self.root = root
        self.calls: list[str] = []
        self.fail: str | None = None
        self.hooks = {}
        self.learn_missing = False
        self.runs = 0
        self.timeout = False
        self.file_logs = False
        self.process = types.SimpleNamespace(pid=1234)
        self._lock = threading.Lock()

    def called(self, name, *args):
        with self._lock:
            self.calls.append(name)
        hook = self.hooks.get(name)
        if hook:
            hook(*args)
        if self.fail == name:
            raise LauncherError(f"Тестовая ошибка: {name}")

    def count(self, name):
        return self.calls.count(name)


@pytest.fixture
def env(tmp_path, monkeypatch):
    import ps2launcher

    root = tmp_path / "ps2 рекомпиляций"
    root.mkdir()
    f = FakeModules(root)
    modules = {}

    def module(name, **attrs):
        m = types.ModuleType(f"ps2launcher.{name}")
        for key, value in attrs.items():
            setattr(m, key, value)
        modules[name] = m
        monkeypatch.setitem(sys.modules, m.__name__, m)
        monkeypatch.setattr(ps2launcher, name, m, raising=False)
        return m

    def read_system_cnf(iso):
        f.called("read")
        content = Path(iso).read_text(encoding="utf-8")
        serial = content.splitlines()[0]
        return {"BOOT2": "cdrom0:" + chr(92) + serial + ";1", "VMODE": "PAL"}

    def extract_disc(iso, out_dir, progress=None):
        f.called("extract")
        files = Path(out_dir) / "disc"
        files.mkdir(parents=True, exist_ok=True)
        serial = Path(iso).read_text(encoding="utf-8").splitlines()[0]
        boot = files / serial
        boot.write_bytes(Path(iso).read_bytes())
        if progress:
            progress("extract", 1.0, "Диск извлечён")
        return DiscInfo(Path(iso), serial, Region.PAL, boot, files, title="Клуноа 2", vmode="PAL")

    records = {}

    def verify_ownership(iso, serial, confirmed, store):
        f.called("ownership")
        assert Path(store) == root / "launcher-games" / "ownership.json"
        if confirmed is not True:
            raise LauncherError("Необходимо подтвердить владение игрой.")
        data = Path(iso).read_bytes()
        rec = OwnershipRecord(
            Path(iso), hashlib.sha256(data).hexdigest(), len(data), serial, True,
            "2026-12-29T12:00:00+03:00",
        )
        records[(serial, rec.sha256)] = rec
        return rec

    def load_records(store):
        return list(records.values())

    tools = root / "инструменты"
    tools.mkdir()

    def tool(name):
        p = tools / name
        p.write_bytes(b"tool")
        return p

    tc = Toolchain(
        root=root,
        ps2recomp_src=root / "PS2Recomp",
        ps2_analyzer=tool("analyzer"),
        ps2_recomp=tool("recomp"),
        cmake=tool("cmake"),
        ninja=tool("ninja"),
        cc=tool("clang"),
        cxx=tool("clang++"),
    )

    def detect_toolchain(root_arg, overrides=None):
        f.called("detect")
        assert Path(root_arg) == root
        return tc

    def generate_config(project, toolchain, progress=None):
        f.called("config", project)
        path = project.dir / "recomp.toml"
        path.write_text(
            "boot = " + json.dumps(project.disc.boot_elf.read_text(encoding="utf-8"), ensure_ascii=False)
            + chr(10),
            encoding="utf-8",
        )
        overrides = project.dir / "overrides.toml"
        if overrides.is_file():
            with path.open("a", encoding="utf-8") as out:
                out.write(overrides.read_text(encoding="utf-8"))
        project.config_toml = path
        project.output_dir = project.dir / "output"
        return path

    def recompile(project, toolchain, progress=None):
        f.called("recompile", project)
        out = project.dir / "output"
        out.mkdir(exist_ok=True)
        (out / "game.cpp").write_text(project.config_toml.read_text(encoding="utf-8"), encoding="utf-8")
        project.output_dir = out
        return out

    def build_runner(project, toolchain, progress=None):
        f.called("build", project)
        project.build_dir = project.dir / "build"
        project.build_dir.mkdir(exist_ok=True)
        exe = project.dir / "bin" / f"{project.serial}.exe"
        exe.parent.mkdir(exist_ok=True)
        exe.write_text((project.output_dir / "game.cpp").read_text(encoding="utf-8"), encoding="utf-8")
        project.exe = exe
        return exe

    def parse_missing_functions(text):
        return [0x00123450] if MISSING in text else []

    def learn_loop(project, toolchain, rebuild, run, max_iters=5, progress=None):
        f.called("learn", project)
        learned = []
        for _ in range(max_iters):
            text = run()
            assert isinstance(text, str)
            found = [a for a in parse_missing_functions(text) if a not in project.learned_entry_points]
            if not found:
                break
            with project.config_toml.open("a", encoding="utf-8") as out:
                out.write("# learned 0x00123450" + chr(10))
            assert rebuild() is not False
            project.learned_entry_points.extend(found)
            learned.extend(found)
        return learned

    def run_game(project, toolchain, wait=False, timeout=None, progress=None):
        f.called("run")
        if not wait:
            return f.process
        assert timeout == 60
        f.runs += 1
        text = MISSING if f.learn_missing and not project.learned_entry_points else "Игра запущена"
        if f.file_logs:
            logs = project.dir / "logs"
            logs.mkdir(exist_ok=True)
            (logs / f"run-{f.runs:04d}.log").write_text(text + chr(10), encoding="utf-8")
        elif progress:
            progress("run", None, text)
        if f.timeout:
            raise LauncherError(f"Время ожидания игры истекло ({timeout} с). Игра остановлена.")
        return 1 if text == MISSING else 0

    module("disc", read_system_cnf=read_system_cnf, extract_disc=extract_disc)
    module("ownership", verify_ownership=verify_ownership, load_records=load_records, CONSENT_TEXT_RU="Подтверждение")
    module("toolchain", detect_toolchain=detect_toolchain, toolchain_env=lambda tc: {})
    module("configgen", generate_config=generate_config, add_entry_points=lambda toml, addrs: len(addrs))
    module("build", recompile=recompile, build_runner=build_runner)
    module("learn", learn_loop=learn_loop, parse_missing_functions=parse_missing_functions)
    module("runner", run_game=run_game, runner_env=lambda project, tc: {})

    iso = tmp_path / "Моя игра.iso"
    iso.write_text(SERIAL + chr(10) + "версия 1", encoding="utf-8")
    pipeline = Pipeline(root)
    return types.SimpleNamespace(
        root=root, iso=iso, f=f, tc=tc, pipeline=pipeline,
        library=pipeline.library, modules=modules, mp=monkeypatch,
    )


def statuses(results):
    return {r.name: r.status for r in results}


def add_and_prepare(env, **kwargs):
    project = env.pipeline.add_game(env.iso, True)
    results = env.pipeline.prepare(project, **kwargs)
    assert all(r.status != StepStatus.FAILED for r in results), results
    return project, results


def test_stop_at_cpp_then_resume(env):
    project, results = add_and_prepare(env, sources_only=True)
    assert results[-1].name == "recompile"
    assert env.f.count("build") == 0
    assert project.output_dir.is_dir()
    assert not project.exe
    resumed = env.pipeline.prepare(project, learn=False)
    assert all(r.status != StepStatus.FAILED for r in resumed)
    assert env.f.count("build") == 1
    assert env.f.count("recompile") == 1


def test_add_game_order_and_lazy_toolchain(env):
    project = env.pipeline.add_game(env.iso, True)
    assert env.f.calls == ["read", "ownership", "extract"]
    assert project.serial == SERIAL
    assert project.dir == env.root / "launcher-games" / SERIAL
    assert project.disc.files_dir == project.dir / "disc"
    assert env.library.get(SERIAL) == project
    assert (project.dir / "project.json").is_file()


def test_unconfirmed_game_is_not_extracted(env):
    with pytest.raises(LauncherError):
        env.pipeline.add_game(env.iso, False)
    assert "extract" not in env.f.calls
    assert env.library.list() == []


def test_readding_preserves_settings_and_different_image_invalidates(env):
    project, _ = add_and_prepare(env, learn=False)
    project.run.gpu = True
    project.learned_entry_points = [0x100000]
    env.library.save(project)

    again = env.pipeline.add_game(env.iso, True)
    assert again.run.gpu is True
    assert again.learned_entry_points == [0x100000]
    assert again.exe == project.exe

    env.iso.write_text(SERIAL + chr(10) + "версия 2", encoding="utf-8")
    changed = env.pipeline.add_game(env.iso, True)
    assert changed.exe is None
    assert changed.learned_entry_points == []
    results = env.pipeline.prepare(changed, learn=False)
    assert [r.status for r in results[:4]] == [StepStatus.OK] * 4


def test_failed_replacement_blocks_preparation_until_readded(env):
    project, _ = add_and_prepare(env, learn=False)
    original = env.iso.read_text(encoding="utf-8")
    env.iso.write_text(SERIAL + chr(10) + "другая версия", encoding="utf-8")
    env.f.fail = "extract"
    with pytest.raises(LauncherError):
        env.pipeline.add_game(env.iso, True)
    results = env.pipeline.prepare(project, learn=False)
    assert results[-1].status == StepStatus.FAILED
    assert "извлечение" in results[-1].message.lower()
    with pytest.raises(LauncherError):
        env.pipeline.play(project)

    env.f.fail = None
    env.iso.write_text(original, encoding="utf-8")
    restored = env.pipeline.add_game(env.iso, True)
    results = env.pipeline.prepare(restored, learn=False)
    assert all(r.status != StepStatus.FAILED for r in results)


def test_full_pipeline_and_cache(env):
    project, results = add_and_prepare(env)
    assert [r.name for r in results] == ["toolchain", "config", "recompile", "build", "learn"]
    assert all(r.status == StepStatus.OK for r in results)
    assert all(r.log_file and r.log_file.is_file() for r in results)
    for step in ("config", "recompile", "build", "learn"):
        stamp = json.loads((project.dir / ".stamps" / f"{step}.json").read_text(encoding="utf-8"))
        assert stamp["inputs"] and stamp["output"]
    assert "mtime_ns" in stamp

    env.f.calls.clear()
    loaded = env.library.get(SERIAL)
    second = env.pipeline.prepare(loaded)
    assert [r.status for r in second] == [StepStatus.OK] + [StepStatus.SKIPPED] * 4
    assert env.f.calls == []
    assert env.pipeline.tc is env.tc


@pytest.mark.parametrize(
    "change, expected",
    [
        ("boot", ["config", "recompile", "build", "learn"]),
        ("overrides", ["config", "recompile", "build", "learn"]),
        ("config", ["recompile", "build", "learn"]),
        ("generated", ["recompile", "learn"]),
        ("exe", ["build", "learn"]),
        ("compiler", ["build", "learn"]),
        ("runtime", ["build", "learn"]),
        ("options", ["learn"]),
    ],
)
def test_changes_invalidate_dependent_steps(env, change, expected):
    runtime = env.tc.ps2recomp_src / "ps2xRuntime"
    runtime.mkdir(parents=True)
    source = runtime / "runtime.cpp"
    source.write_text("initial", encoding="utf-8")
    project, _ = add_and_prepare(env)

    if change == "boot":
        project.disc.boot_elf.write_bytes(b"changed")
    elif change == "overrides":
        (project.dir / "overrides.toml").write_text("# override", encoding="utf-8")
    elif change == "config":
        project.config_toml.write_text("manual edit", encoding="utf-8")
    elif change == "generated":
        (project.output_dir / "game.cpp").write_text("modified", encoding="utf-8")
    elif change == "exe":
        project.exe.unlink()
    elif change == "compiler":
        env.tc.cxx.write_bytes(b"new compiler")
    elif change == "runtime":
        source.write_text("changed runtime source", encoding="utf-8")
    elif change == "options":
        project.run.vu_mode = "strict"

    env.f.calls.clear()
    results = env.pipeline.prepare(project)
    assert all(r.status != StepStatus.FAILED for r in results), results
    assert [r.name for r in results[1:] if r.status == StepStatus.OK] == expected
    if change == "config":
        assert project.config_toml.read_text(encoding="utf-8") == "manual edit"


def test_force_rebuilds_every_step(env):
    project, _ = add_and_prepare(env)
    env.f.calls.clear()
    results = env.pipeline.prepare(project, force=True)
    assert all(r.status == StepStatus.OK for r in results)
    assert env.f.calls == ["config", "recompile", "build", "learn", "run"]


def test_corrupt_stamp_causes_rebuild(env):
    project, _ = add_and_prepare(env, learn=False)
    (project.dir / ".stamps" / "recompile.json").write_text("{broken", encoding="utf-8")
    results = env.pipeline.prepare(project, learn=False)
    assert statuses(results) == {
        "toolchain": StepStatus.OK,
        "config": StepStatus.SKIPPED,
        "recompile": StepStatus.OK,
        "build": StepStatus.SKIPPED,
        "learn": StepStatus.SKIPPED,
    }


@pytest.mark.parametrize("step", ["config", "recompile", "build", "learn"])
def test_failure_stops_pipeline_and_records_log(env, step):
    project = env.pipeline.add_game(env.iso, True)
    env.f.fail = step
    results = env.pipeline.prepare(project)
    assert results[-1].name == step
    assert results[-1].status == StepStatus.FAILED
    assert f"Тестовая ошибка: {step}" in results[-1].message
    assert "Ошибка" in results[-1].message
    log = results[-1].log_file
    assert log.is_file()
    assert str(log) in results[-1].message
    assert f"Тестовая ошибка: {step}" in log.read_text(encoding="utf-8")

    env.f.fail = None
    env.f.calls.clear()
    retry = env.pipeline.prepare(project)
    assert all(r.status != StepStatus.FAILED for r in retry)
    assert step in env.f.calls


def test_toolchain_problems_and_redetection(env):
    project = env.pipeline.add_game(env.iso, True)
    env.tc.problems = ["Не найден clang"]
    results = env.pipeline.prepare(project)
    assert len(results) == 1
    assert results[0].status == StepStatus.FAILED
    assert "Не найден clang" in results[0].message
    assert "config" not in env.f.calls

    def fixed_toolchain(root, overrides=None):
        env.f.called("detect")
        env.tc.problems = []
        return env.tc

    env.mp.setattr(env.modules["toolchain"], "detect_toolchain", fixed_toolchain)
    assert env.pipeline.prepare(project, learn=False)[0].status == StepStatus.OK
    assert env.f.count("detect") == 2


@pytest.mark.parametrize("file_logs", [False, True])
def test_learning_rebuilds_and_updates_cache(env, file_logs):
    env.f.learn_missing = True
    env.f.file_logs = file_logs
    old = env.root / "launcher-games" / SERIAL / "logs"
    project = env.pipeline.add_game(env.iso, True)
    old.mkdir(parents=True, exist_ok=True)
    (old / "run-0000.log").write_text(MISSING, encoding="utf-8")

    results = env.pipeline.prepare(project)
    assert all(r.status == StepStatus.OK for r in results), results
    assert project.learned_entry_points == [0x00123450]
    assert env.f.count("recompile") == 2
    assert env.f.count("build") == 2
    assert env.f.count("run") == 2
    assert "learned" in project.exe.read_text(encoding="utf-8")
    assert env.library.get(SERIAL).learned_entry_points == [0x00123450]

    env.f.calls.clear()
    results = env.pipeline.prepare(env.library.get(SERIAL))
    assert all(r.status == StepStatus.SKIPPED for r in results[1:])
    assert env.f.calls == []


def test_stale_runner_log_is_ignored(env):
    project = env.pipeline.add_game(env.iso, True)
    logs = project.dir / "logs"
    logs.mkdir(exist_ok=True)
    (logs / "run-old.log").write_text(MISSING, encoding="utf-8")
    results = env.pipeline.prepare(project)
    assert results[-1].status == StepStatus.OK
    assert project.learned_entry_points == []


@pytest.mark.parametrize("kind", ["runner", "subprocess"])
def test_learning_timeout_returns_collected_log(env, kind):
    env.f.file_logs = True
    if kind == "runner":
        env.f.timeout = True
    else:
        def raise_timeout():
            raise subprocess.TimeoutExpired(["game"], 60, output=b"timeout output")
    if kind == "subprocess":
        original = env.modules["runner"].run_game

        def timed(project, tc, wait=False, timeout=None, progress=None):
            original(project, tc, wait=wait, timeout=timeout, progress=progress)
            raise_timeout()

        env.mp.setattr(env.modules["runner"], "run_game", timed)

    project, results = add_and_prepare(env)
    assert results[-1].status == StepStatus.OK
    assert "Игра запущена" in results[-1].log_file.read_text(encoding="utf-8")


def test_learning_rebuild_failure(env):
    env.f.learn_missing = True
    project = env.pipeline.add_game(env.iso, True)

    def fail_second_build(project):
        if env.f.count("build") == 2:
            env.f.fail = "build"
            raise LauncherError("Ошибка повторной сборки")

    env.f.hooks["build"] = fail_second_build
    results = env.pipeline.prepare(project)
    assert results[-1].name == "learn"
    assert results[-1].status == StepStatus.FAILED
    assert "Ошибка повторной сборки" in results[-1].message
    with pytest.raises(LauncherError):
        env.pipeline.play(project)


def test_cancel_between_steps_and_resume(env):
    project = env.pipeline.add_game(env.iso, True)

    def progress(step, fraction, message):
        if step == "config" and fraction == 1.0:
            env.pipeline.cancel()

    results = env.pipeline.prepare(project, progress=progress)
    assert [r.name for r in results] == ["toolchain", "config", "recompile"]
    assert results[-1].status == StepStatus.FAILED
    assert "отменена" in results[-1].message
    assert "recompile" not in env.f.calls

    env.pipeline.reset_cancel()
    results = env.pipeline.prepare(project, learn=False)
    assert statuses(results)["config"] == StepStatus.SKIPPED
    assert statuses(results)["build"] == StepStatus.OK


def test_cancel_passed_only_to_supported_steps(env):
    project = env.pipeline.add_game(env.iso, True)
    original = env.modules["build"].build_runner
    received = []
    event = threading.Event()

    def build_runner(project, tc, progress=None, cancel=None):
        received.append(cancel)
        event.set()
        assert cancel.is_set()
        raise PipelineCancelled("Операция отменена пользователем.")

    env.mp.setattr(env.modules["build"], "build_runner", build_runner)
    results = env.pipeline.prepare(project, cancel=event)
    assert received and received[0].is_set()
    assert results[-1].name == "build"
    assert "отменена" in results[-1].message
    assert not (project.dir / ".stamps" / "build.json").exists()

    env.mp.setattr(env.modules["build"], "build_runner", original)
    assert env.pipeline.prepare(project, learn=False)[-2].status == StepStatus.OK


def test_add_cancel(env):
    env.f.hooks["extract"] = lambda: env.pipeline.cancel()
    with pytest.raises(PipelineCancelled):
        env.pipeline.add_game(env.iso, True)
    assert env.library.list() == []


def test_play_launches_without_waiting(env):
    project = env.pipeline.add_game(env.iso, True)
    with pytest.raises(LauncherError):
        env.pipeline.play(project)
    env.pipeline.prepare(project, learn=False)
    assert env.pipeline.play(project) is env.f.process


def test_play_requires_ownership(env):
    project, _ = add_and_prepare(env, learn=False)
    project.ownership = None
    with pytest.raises(LauncherError, match="подтвержд"):
        env.pipeline.play(project)


def test_concurrent_access_and_threaded_progress(env):
    project = env.pipeline.add_game(env.iso, True)
    entered = threading.Event()
    release = threading.Event()
    events = []
    active = 0
    overlap = False
    lock = threading.Lock()

    def progress(step, fraction, message):
        nonlocal active, overlap
        with lock:
            if active:
                overlap = True
            active += 1
        try:
            events.append((step, message))
        finally:
            with lock:
                active -= 1

    original = env.modules["build"].recompile

    def recompile(project, tc, progress=None):
        entered.set()
        assert release.wait(5)
        threads = [
            threading.Thread(target=progress, args=("recompile", None, f"Поток {i}"))
            for i in range(8)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        return original(project, tc, progress=progress)

    env.mp.setattr(env.modules["build"], "recompile", recompile)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(env.pipeline.prepare, project, progress, False)
        try:
            assert entered.wait(5)
            other = Pipeline(env.root, env.tc)
            busy = other.prepare(project, learn=False)
            assert busy[-1].status == StepStatus.FAILED
            assert "уже выполняется" in busy[-1].message
            with pytest.raises(LauncherError):
                env.library.remove(SERIAL)
            assert env.library.get(SERIAL) is not None
        finally:
            release.set()
        results = future.result(timeout=10)

    assert all(r.status != StepStatus.FAILED for r in results)
    assert not overlap
    assert sum(message.startswith("Поток ") for _, message in events) == 8


def test_progress_callback_error_does_not_break_build(env):
    project = env.pipeline.add_game(env.iso, True)

    def broken(*args):
        raise RuntimeError("callback")

    results = env.pipeline.prepare(project, progress=broken, learn=False)
    assert all(r.status != StepStatus.FAILED for r in results)


def test_library_roundtrip_and_removal(env):
    project, _ = add_and_prepare(env, learn=False)
    project.run.extra_env = {"ТЕСТ": "значение"}
    path = env.library.save(project)
    text = path.read_text(encoding="utf-8")
    data = json.loads(text)
    assert "Клуноа 2" in text
    assert data["disc"]["region"] == "PAL"
    assert data["dir"] == str(project.dir)

    second = Library(env.root)
    assert second.list() == [project]
    assert second.remove(SERIAL) is True
    assert second.get(SERIAL) is None
    assert second.list() == []
    assert project.exe.is_file()

    restored = env.pipeline.add_game(env.iso, True)
    assert restored.run.extra_env == {"ТЕСТ": "значение"}
    assert second.remove(SERIAL, delete_files=True) is True
    assert not project.dir.exists()
    assert env.iso.is_file()
    assert second.remove(SERIAL) is False
    assert second.remove(SERIAL, delete_files=True) is False


def test_library_loads_partial_legacy_and_skips_corrupt(env):
    directory = env.root / "launcher-games" / SERIAL
    directory.mkdir(parents=True)
    (directory / "project.json").write_text(
        json.dumps({
            "config": str(directory / "recomp.toml"),
            "run": {"gpu": True},
            "learned_entry_points": ["0x00100000", 1048580, "bad"],
            "future_field": 123,
        }),
        encoding="utf-8-sig",
    )
    broken = env.root / "launcher-games" / "SLUS_000.01"
    broken.mkdir()
    (broken / "project.json").write_text("not json", encoding="utf-8")

    project = env.library.get(SERIAL)
    assert project.serial == SERIAL
    assert project.dir == directory
    assert project.config_toml == directory / "recomp.toml"
    assert project.run.gpu is True
    assert project.run.vu_mode == "fast"
    assert project.learned_entry_points == [0x100000, 1048580]
    assert env.library.list() == [project]
    with pytest.raises(LauncherError):
        env.library.get("SLUS_000.01")


def test_library_relocates_moved_root(env):
    project, _ = add_and_prepare(env, learn=False)
    moved = env.root.with_name("перенесённая папка")
    env.root.rename(moved)
    loaded = Library(moved).get(SERIAL)
    assert loaded.dir == moved / "launcher-games" / SERIAL
    assert loaded.disc.boot_elf == loaded.dir / "disc" / SERIAL
    assert loaded.exe == loaded.dir / "bin" / f"{SERIAL}.exe"
    assert loaded.disc.iso_path == env.iso


@pytest.mark.parametrize("serial", ["", ".", "..", "../escape", "a/b", "C:" + "x", "CON", "NUL.txt", "name.", "a" + chr(92) + "b"])
def test_library_rejects_unsafe_serials(env, serial):
    with pytest.raises(LauncherError):
        env.library.get(serial)
    with pytest.raises(LauncherError):
        env.library.remove(serial, delete_files=True)


def test_library_does_not_delete_original_image(env):
    project = env.pipeline.add_game(env.iso, True)
    internal = project.dir / "original.iso"
    internal.write_bytes(env.iso.read_bytes())
    project.disc.iso_path = internal
    env.library.save(project)
    with pytest.raises(LauncherError, match="исходный образ"):
        env.library.remove(SERIAL, delete_files=True)
    assert internal.exists()


def test_library_rejects_symlink(env, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    env.library.games_dir.mkdir(parents=True)
    link = env.library.games_dir / SERIAL
    try:
        link.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("Символические ссылки недоступны")
    with pytest.raises(LauncherError):
        env.library.save(GameProject(SERIAL, link))
    with pytest.raises(LauncherError):
        env.library.remove(SERIAL, delete_files=True)
    assert outside.exists()


def test_concurrent_library_saves(env):
    def save(i):
        serial = f"SLUS_{i:03d}.00"
        lib = Library(env.root)
        lib.save(GameProject(serial, lib.project_dir(serial)))

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(save, range(20)))
    assert len(env.library.list()) == 20


@pytest.mark.parametrize(
    "cnf, expected",
    [
        ({"BOOT2": "cdrom0:" + chr(92) + "SCES_503.54;1"}, SERIAL),
        ({"BOOT2": "cdrom0:/BIN/SLUS_200.01;1"}, "SLUS_200.01"),
        ({"serial": "HOMEBREW"}, "HOMEBREW"),
        ({"BOOT2": "cdrom0:GAME.;1"}, "GAME"),
    ],
)
def test_serial_from_cnf(cnf, expected):
    assert serial_from_cnf(cnf) == expected
