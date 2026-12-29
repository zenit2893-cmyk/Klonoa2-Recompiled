from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from ps2launcher import toolchain as t
from ps2launcher.models import LauncherError

POSIX_ONLY = pytest.mark.skipif(os.name == "nt", reason="POSIX scripts")


def fake(path: Path, body: str | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if body is None:
        body = "print('fake tool 1.2.3')"
    text = f"#!{sys.executable}\n" if os.name != "nt" else ""
    path.write_text(text + body + "\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def source(root: Path, name: str = "PS2Recomp") -> Path:
    src = root / name
    for sub in ("ps2xAnalyzer", "ps2xRecomp", "ps2xRuntime"):
        (src / sub).mkdir(parents=True, exist_ok=True)
    (src / "CMakeLists.txt").write_text("project(PS2RetroX)\n", encoding="utf-8")
    (src / "ps2xAnalyzer" / "CMakeLists.txt").write_text(
        "project(PS2Analyzer VERSION 0.1.0 LANGUAGES CXX)\n", encoding="utf-8"
    )
    (src / "ps2xRecomp" / "CMakeLists.txt").write_text(
        "project(PS2Recomp VERSION 0.1.0 LANGUAGES C CXX)\n", encoding="utf-8"
    )
    return src


def layout(root: Path, ps2: bool = True) -> dict[str, Path]:
    e = lambda n: t._exe(n)
    tools = root / "Tools"
    paths = {
        "cmake": tools / "cmake-4.5.2-windows-x86_64" / "bin" / e("cmake"),
        "ninja": tools / "Ninja" / e("ninja"),
        "cc": tools / "llvm-mingw-20261215-ucrt-x86_64" / "bin" / e("clang"),
        "cxx": tools / "llvm-mingw-20261215-ucrt-x86_64" / "bin" / e("clang++"),
    }
    if ps2:
        paths["ps2_analyzer"] = root / "build" / "ps2xAnalyzer" / e("ps2_analyzer")
        paths["ps2_recomp"] = root / "build" / "ps2xRecomp" / e("ps2_recomp")
    return {k: fake(v) for k, v in paths.items()}


@pytest.fixture
def root(tmp_path, monkeypatch):
    r = tmp_path / "ps2 рекомпиляций"
    r.mkdir()
    monkeypatch.setenv("PATH", "")
    return r


@pytest.fixture
def full(root):
    source(root)
    return layout(root)


def test_complete_cyrillic_layout_precedes_path(root, full, tmp_path, monkeypatch):
    other = tmp_path / "системные инструменты"
    for name in ("cmake", "ninja", "clang", "clang++", "ps2_analyzer", "ps2_recomp"):
        fake(other / t._exe(name))
    monkeypatch.setenv("PATH", str(other))

    tc = t.detect_toolchain(root)
    assert tc.problems == []
    assert tc.root == root
    assert tc.ps2recomp_src == root / "PS2Recomp"
    for field, expected in full.items():
        assert getattr(tc, field) == expected
    assert tc.env_path_prepend == [
        full["cmake"].parent,
        full["ninja"].parent,
        full["cc"].parent,
        full["ps2_analyzer"].parent,
        full["ps2_recomp"].parent,
    ]


def test_path_fallback(root, tmp_path, monkeypatch):
    src = source(root)
    bindir = tmp_path / "путь PATH"
    expected = {}
    for field, (name, _) in t._TOOLS.items():
        expected[field] = fake(bindir / t._exe(name))
    monkeypatch.setenv("PATH", str(bindir))
    tc = t.detect_toolchain(root)
    assert tc.problems == []
    assert tc.ps2recomp_src == src
    for field, path in expected.items():
        assert getattr(tc, field) == path
    assert tc.env_path_prepend == [bindir]


@pytest.mark.parametrize("exists", [True, False])
def test_missing_everything_reports_russian_problems(root, exists):
    target = root if exists else root / "нет такой папки"
    tc = t.detect_toolchain(target)
    assert len(tc.problems) == (7 if exists else 8)
    assert tc.env_path_prepend == []
    for field in t._TOOLS:
        messages = [p for p in tc.problems if f"[{field}]" in p]
        assert len(messages) == 1
        assert "Не найден" in messages[0]
        assert "PATH" in messages[0]
        assert str(target) in messages[0]
        assert isinstance(getattr(tc, field), Path)


def test_overrides(root, full, tmp_path):
    custom_dir = tmp_path / "свои инструменты"
    custom_cmake = fake(custom_dir / t._exe("cmake"))
    custom_cc = fake(custom_dir / t._exe("clang"))
    custom_cxx = fake(custom_dir / t._exe("clang++"))
    src2 = source(root, "другой рекомпилятор")
    custom_ninja = fake(root / "мои" / t._exe("ninja"))

    tc = t.detect_toolchain(
        root,
        {
            "cmake": str(custom_cmake),
            "cc": custom_cc,
            "ninja": Path("мои") / t._exe("ninja"),
            "ps2recomp_src": src2,
            "ps2_analyzer": None,
            "ps2_recomp": "",
        },
    )
    assert tc.problems == []
    assert tc.cmake == custom_cmake
    assert tc.cc == custom_cc
    assert tc.cxx == custom_cxx
    assert tc.ninja == custom_ninja
    assert tc.ps2recomp_src == src2
    assert tc.ps2_analyzer == full["ps2_analyzer"]


def test_bad_overrides_do_not_raise_or_fall_back(root, full):
    missing = root / "отсутствует"
    tc = t.detect_toolchain(
        root,
        {"cmake": missing, "ninja": root, "cc": 123, "unknown": "x"},
    )
    assert len(tc.problems) == 4
    assert tc.cmake == missing
    assert any(str(missing) in p for p in tc.problems)
    assert full["cmake"].parent not in tc.env_path_prepend


@pytest.mark.parametrize(
    "location",
    [
        "build/custom/Release",
        "build-release/bin",
        "PS2Recomp/build/ps2xAnalyzer",
        "PS2Recomp/out/build/x64-Release/bin",
    ],
)
def test_recursive_build_search(root, location):
    source(root)
    layout(root, ps2=False)
    analyzer = fake(root / location / t._exe("ps2_analyzer"))
    recomp = fake(root / location / t._exe("ps2_recomp"))
    tc = t.detect_toolchain(root)
    assert tc.problems == []
    assert tc.ps2_analyzer == analyzer
    assert tc.ps2_recomp == recomp


def test_main_build_priority_and_ignored_directories(root):
    source(root)
    layout(root, ps2=False)
    fake(root / "build" / "_deps" / t._exe("ps2_analyzer"))
    fake(root / "build" / "CMakeFiles" / t._exe("ps2_analyzer"))
    fake(root / "PAL" / t._exe("ps2_analyzer"))
    tc = t.detect_toolchain(root)
    assert any("[ps2_analyzer]" in p for p in tc.problems)

    fake(root / "PS2Recomp" / "build" / "ps2xAnalyzer" / t._exe("ps2_analyzer"))
    debug = fake(root / "build" / "ps2xAnalyzer" / "Debug" / t._exe("ps2_analyzer"))
    release = fake(root / "build" / "ps2xAnalyzer" / "Release" / t._exe("ps2_analyzer"))
    assert debug != release
    assert t.detect_toolchain(root).ps2_analyzer == release

    direct = fake(root / "build" / "ps2xAnalyzer" / t._exe("ps2_analyzer"))
    assert t.detect_toolchain(root).ps2_analyzer == direct


def test_other_toolchain_versions_and_lowercase_tools(root):
    source(root)
    e = t._exe
    tools = root / "tools" if os.name != "nt" else root / "Tools"
    fake(tools / "cmake-3.30.0" / "bin" / e("cmake"))
    newest = fake(tools / "cmake-4.6.0" / "bin" / e("cmake"))
    ninja = fake(tools / "ninja-1.13" / "bin" / e("ninja"))
    cc = fake(tools / "llvm-19" / "bin" / e("clang"))
    cxx = fake(tools / "llvm-19" / "bin" / e("clang++"))
    tc = t.detect_toolchain(root)
    assert (tc.cmake, tc.ninja, tc.cc, tc.cxx) == (newest, ninja, cc, cxx)

    exact = fake(tools / "cmake-4.5.2-windows-x86_64" / "bin" / e("cmake"))
    assert t.detect_toolchain(root).cmake == exact


def test_simulated_windows_executable_names(root, monkeypatch):
    source(root)
    monkeypatch.setattr(t, "_windows", lambda: True)
    files = layout(root)
    tc = t.detect_toolchain(root)
    assert tc.problems == []
    for field, path in files.items():
        assert path.name.endswith(".exe")
        assert getattr(tc, field) == path


@POSIX_ONLY
def test_compiler_symlink_name_is_preserved(root, full):
    full["cxx"].unlink()
    full["cxx"].symlink_to(full["cc"])
    tc = t.detect_toolchain(root)
    assert tc.cxx == full["cxx"]
    assert tc.cxx.name == "clang++"


@POSIX_ONLY
def test_non_executable_file_is_not_detected(root, full):
    full["ninja"].chmod(0o644)
    if os.geteuid() == 0:
        pytest.skip("root bypasses execute permission checks")
    tc = t.detect_toolchain(root)
    assert any("[ninja]" in p for p in tc.problems)


def test_environment_is_copy_and_deduplicated(root, full, monkeypatch):
    tc = t.detect_toolchain(root)
    system = str(root / "системный каталог")
    original = os.pathsep.join([system, str(tc.env_path_prepend[0])])
    monkeypatch.setenv("PATH", original)
    monkeypatch.setenv("CC", "old-cc")
    monkeypatch.setenv("PS2_TEST_VALUE", "значение")

    env = t.toolchain_env(tc)
    assert env["PATH"].split(os.pathsep) == [
        *(str(p) for p in tc.env_path_prepend),
        system,
    ]
    assert env["CC"] == str(full["cc"])
    assert env["CXX"] == str(full["cxx"])
    assert env["PS2_TEST_VALUE"] == "значение"
    assert all(isinstance(k, str) and isinstance(v, str) for k, v in env.items())
    assert os.environ["PATH"] == original
    assert os.environ["CC"] == "old-cc"


@POSIX_ONLY
def test_check_versions_real_fake_executables(root, full):
    fake(
        full["cmake"],
        "import sys\nassert sys.argv[1:] == ['--version']\n"
        "print('cmake version 4.5.2')\nprint('second line')",
    )
    fake(full["ninja"], "import sys\nprint('1.13.0', file=sys.stderr)")
    fake(
        full["ps2_analyzer"],
        "print('PS2 ELF Analyzer')\nraise SystemExit(1)",
    )
    fake(full["cc"], "print('Ошибка компилятора')\nraise SystemExit(3)")
    full["cxx"].unlink()
    tc = t.detect_toolchain(root)
    versions = t.check_versions(tc)
    assert set(versions) == set(t._TOOLS)
    assert versions["cmake"] == "cmake version 4.5.2"
    assert versions["ninja"] == "1.13.0"
    assert "--version" in versions["ps2_analyzer"]
    assert "0.1.0" in versions["ps2_analyzer"]
    assert "3" in versions["cc"] and "Ошибка компилятора" in versions["cc"]
    assert "Не найден" in versions["cxx"]


def test_check_versions_timeout_and_os_error(root, full, monkeypatch):
    tc = t.detect_toolchain(root)
    calls = []

    def run(args, **kwargs):
        calls.append(args)
        assert isinstance(args, list)
        assert kwargs["shell"] is False
        assert kwargs["timeout"] == 2
        assert args[1] == "--version"
        if args[0] == str(tc.cmake):
            raise subprocess.TimeoutExpired(args, kwargs["timeout"])
        if args[0] == str(tc.ninja):
            raise OSError("не запускается")
        return subprocess.CompletedProcess(args, 0, b"version 1\n", b"")

    monkeypatch.setattr(t.subprocess, "run", run)
    versions = t.check_versions(tc, timeout=2)
    assert len(calls) == 6
    assert "время ожидания" in versions["cmake"]
    assert "не запускается" in versions["ninja"]
    assert versions["cc"] == "version 1"


FAKE_CMAKE = r"""
import json, os, sys
from pathlib import Path

args = sys.argv[1:]
log = Path(os.environ["FAKE_CMAKE_LOG"])
with log.open("a", encoding="utf-8") as f:
    f.write(json.dumps({"args": args, "path": os.environ.get("PATH", "")}, ensure_ascii=False) + "\n")

mode = os.environ.get("FAKE_CMAKE_MODE", "")
if "-S" in args:
    print("Настройка проекта")
    if mode == "configure-fail":
        print("ошибка настройки")
        sys.exit(2)
    sys.exit(0)

build = Path(args[args.index("--build") + 1])
targets = args[args.index("--target") + 1:]
if mode == "build-fail":
    print("ошибка сборки")
    sys.exit(1)
for i, target in enumerate(targets, 1):
    print(f"[{i}/{len(targets)}] Building {target}")
    if mode == "no-output":
        continue
    sub = {"ps2_analyzer": "ps2xAnalyzer", "ps2_recomp": "ps2xRecomp"}[target]
    out = build / sub / (target + (".exe" if os.name == "nt" else ""))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("binary", encoding="utf-8")
    out.chmod(0o755)
"""


@pytest.fixture
def builder(root, tmp_path, monkeypatch):
    source(root)
    paths = layout(root, ps2=False)
    fake(paths["cmake"], FAKE_CMAKE)
    log = tmp_path / "cmake log.jsonl"
    monkeypatch.setenv("FAKE_CMAKE_LOG", str(log))
    monkeypatch.delenv("FAKE_CMAKE_MODE", raising=False)

    def logs():
        if not log.exists():
            return []
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]

    return paths, logs


@POSIX_ONLY
def test_build_missing_tools(root, builder):
    paths, logs = builder
    tc = t.detect_toolchain(root)
    assert len(tc.problems) == 2
    events = []
    result = t.build_ps2recomp_tools(tc, lambda *event: events.append(event))

    assert result is tc
    assert tc.problems == []
    assert tc.ps2_analyzer == root / "build" / "ps2xAnalyzer" / "ps2_analyzer"
    assert tc.ps2_recomp == root / "build" / "ps2xRecomp" / "ps2_recomp"
    assert tc.ps2_analyzer.parent in tc.env_path_prepend

    calls = logs()
    assert len(calls) == 2
    conf = calls[0]["args"]
    assert conf[conf.index("-G") + 1] == "Ninja"
    assert conf[conf.index("-S") + 1] == (root / "PS2Recomp").as_posix()
    assert conf[conf.index("-B") + 1] == (root / "build").as_posix()
    for option in (
        "-DPS2X_BUILD_RECOMP=ON",
        "-DPS2X_BUILD_ANALYZER=ON",
        "-DPS2X_BUILD_RUNTIME=OFF",
        "-DPS2X_BUILD_TEST=OFF",
        "-DPS2X_BUILD_STUDIO=OFF",
        f"-DCMAKE_C_COMPILER={paths['cc'].as_posix()}",
        f"-DCMAKE_CXX_COMPILER={paths['cxx'].as_posix()}",
        f"-DCMAKE_MAKE_PROGRAM={paths['ninja'].as_posix()}",
    ):
        assert option in conf
    build = calls[1]["args"]
    assert build[build.index("--target") + 1:] == ["ps2_analyzer", "ps2_recomp"]
    assert calls[0]["path"].split(os.pathsep)[0] == str(paths["cmake"].parent)
    assert any(line == "Настройка проекта" for _, _, line in events)
    assert events[-1][1] == 1.0


@POSIX_ONLY
def test_build_skips_existing_tools(root, builder):
    _, logs = builder
    fake(root / "build" / "ps2xAnalyzer" / "ps2_analyzer")
    fake(root / "build" / "ps2xRecomp" / "ps2_recomp")
    tc = t.detect_toolchain(root)
    assert t.build_ps2recomp_tools(tc) is tc
    assert logs() == []


@POSIX_ONLY
def test_build_only_missing_target_preserves_existing_cache(root, builder):
    _, logs = builder
    analyzer = fake(root / "build" / "ps2xAnalyzer" / "ps2_analyzer")
    cache = root / "build" / "CMakeCache.txt"
    cache.write_text(
        f"CMAKE_HOME_DIRECTORY:INTERNAL={(root / 'PS2Recomp').as_posix()}\n"
        "CMAKE_GENERATOR:INTERNAL=Ninja\n"
        "CMAKE_BUILD_TYPE:STRING=Debug\n"
        "PS2X_BUILD_RUNTIME:BOOL=ON\n"
        "PS2X_BUILD_TEST:BOOL=OFF\n",
        encoding="utf-8",
    )
    tc = t.detect_toolchain(root)
    t.build_ps2recomp_tools(tc)
    conf, build = [c["args"] for c in logs()]
    assert "-DPS2X_BUILD_RUNTIME=ON" in conf
    assert "-DPS2X_BUILD_TEST=OFF" in conf
    assert not any(a.startswith("-DCMAKE_BUILD_TYPE=") for a in conf)
    assert build[build.index("--target") + 1:] == ["ps2_recomp"]
    assert build[build.index("--config") + 1] == "Debug"
    assert tc.ps2_analyzer == analyzer


@POSIX_ONLY
@pytest.mark.parametrize(
    "mode, message",
    [
        ("configure-fail", "ошибка настройки"),
        ("build-fail", "ошибка сборки"),
        ("no-output", "не найдены файлы"),
    ],
)
def test_build_failures(root, builder, monkeypatch, mode, message):
    _, logs = builder
    monkeypatch.setenv("FAKE_CMAKE_MODE", mode)
    tc = t.detect_toolchain(root)
    with pytest.raises(LauncherError, match=message):
        t.build_ps2recomp_tools(tc)
    assert len(tc.problems) == 2
    if mode == "configure-fail":
        assert len(logs()) == 1


def test_build_without_prerequisites(root):
    tc = t.detect_toolchain(root)
    with pytest.raises(LauncherError, match="Невозможно собрать"):
        t.build_ps2recomp_tools(tc)


@pytest.mark.parametrize(
    "cache_line, message",
    [
        ("CMAKE_GENERATOR:INTERNAL=Unix Makefiles", "генератор"),
        ("CMAKE_HOME_DIRECTORY:INTERNAL=/somewhere/else", "другого исходного кода"),
    ],
)
def test_build_does_not_replace_incompatible_cache(root, builder, cache_line, message):
    _, logs = builder
    (root / "build").mkdir()
    cache = root / "build" / "CMakeCache.txt"
    cache.write_text(cache_line + "\n", encoding="utf-8")
    tc = t.detect_toolchain(root)
    with pytest.raises(LauncherError, match=message):
        t.build_ps2recomp_tools(tc)
    assert cache.read_text(encoding="utf-8") == cache_line + "\n"
    assert logs() == []
