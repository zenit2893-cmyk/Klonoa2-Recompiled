"""Shared fixtures with synthetic external tools. Fixtures are opt-in."""
from __future__ import annotations

import importlib.util
import io
import json
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

_IMPL = Path(__file__).resolve().parent / "fake_tools" / "impl.py"


def _load_impl():
    spec = importlib.util.spec_from_file_location("_ps2l_test_fake_tools", _IMPL)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class FakeTools:
    """Controller for fake tools.

    fake_tools.paths["cmake"]       executable shim on PATH
    fake_tools.calls("cmake")       recorded invocations
    fake_tools.fail("ps2_recomp")   inject a failure
    fake_tools.set_missing_functions([0x123450])
    """

    def __init__(self, bin_dir: Path, control: Path, log: Path, module):
        self.bin_dir = bin_dir
        self.control_path = control
        self.log_path = log
        self.module = module
        self.paths: dict[str, Path] = {}
        self.native_paths: dict[str, Path] = {}

    def _read(self) -> dict:
        return json.loads(self.control_path.read_text(encoding="utf-8"))

    def _save(self, data: dict) -> None:
        self.control_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def calls(self, tool: str | None = None, include_version: bool = False) -> list[dict]:
        if not self.log_path.exists():
            return []
        result = [json.loads(line) for line in self.log_path.read_text(encoding="utf-8").splitlines() if line]
        return [
            c for c in result
            if (tool is None or c["tool"] == tool)
            and (include_version or c["args"][:1] != ["--version"])
        ]

    def clear_calls(self) -> None:
        self.log_path.write_text("", encoding="utf-8")
        data = self._read()
        for failure in data.get("failures", {}).values():
            failure["start"] = 0
        self._save(data)

    def fail(self, tool: str, code: int = 1, message: str | None = None,
             times: int | None = None, phase: str | None = None) -> None:
        """Make a tool fail. phase may be 'configure' or 'build'."""
        tool = {"cc": "clang", "cxx": "clang++"}.get(tool, tool)
        if tool not in (*self.module.CORE_TOOLS, *self.module.EXTRA_TOOLS, "runner"):
            raise ValueError(f"Unknown fake tool: {tool}")
        if phase not in (None, "configure", "build"):
            raise ValueError(f"Unknown failure phase: {phase}")
        if code == 0:
            raise ValueError("Failure code must be nonzero")
        data = self._read()
        count = len(self.calls(include_version=True))
        data.setdefault("failures", {})[tool] = {
            "code": code, "message": message, "times": times,
            "phase": phase, "start": count,
        }
        self._save(data)

    def clear_failures(self) -> None:
        data = self._read()
        data["failures"] = {}
        self._save(data)

    def set_missing_functions(self, addresses, code: int = 2) -> None:
        data = self._read()
        data.setdefault("runner", {}).update({
            "missing_functions": list(addresses), "missing_code": code,
        })
        self._save(data)

    def set_runner_exit(self, code: int, stdout: str = "") -> None:
        data = self._read()
        data.setdefault("runner", {}).update({"code": code, "stdout": stdout})
        self._save(data)

    def run(self, tool: str, *args, **kwargs) -> subprocess.CompletedProcess:
        kwargs.setdefault("capture_output", True)
        kwargs.setdefault("text", True)
        kwargs.setdefault("encoding", "utf-8")
        return subprocess.run([str(self.paths[tool]), *map(str, args)], shell=False, **kwargs)

    def overrides(self) -> dict[str, Path]:
        fields = {
            "ps2_analyzer": "ps2_analyzer",
            "ps2_recomp": "ps2_recomp",
            "cmake": "cmake",
            "ninja": "ninja",
            "cc": "clang",
            "cxx": "clang++",
        }
        return {field: self.native_paths[name] for field, name in fields.items()}


@pytest.fixture
def launcher_root(tmp_path: Path) -> Path:
    """Isolated workspace whose name contains spaces and Cyrillic."""
    root = tmp_path / "ps2 рекомпиляций"
    root.mkdir()
    return root


@pytest.fixture
def fake_tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeTools:
    """Put synthetic ps2_analyzer, ps2_recomp, cmake, ninja and compilers on PATH."""
    module = _load_impl()
    base = tmp_path / "тестовые инструменты"
    base.mkdir(exist_ok=True)
    bin_dir = base / "bin"
    bin_dir.mkdir()
    control = base / "control.json"
    log = base / "calls.jsonl"
    control.write_text("{}", encoding="utf-8")
    log.write_text("", encoding="utf-8")
    impl = bin_dir / "_ps2l_impl.py"
    shutil.copyfile(_IMPL, impl)

    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setenv("PS2L_FAKE_CONTROL", str(control))
    monkeypatch.setenv("PS2L_FAKE_LOG", str(log))
    monkeypatch.setenv("PS2L_FAKE_PYTHON", sys.executable)
    monkeypatch.setenv("PS2L_FAKE_IMPL", str(impl))

    tools = FakeTools(bin_dir, control, log, module)
    for name in (*module.CORE_TOOLS, *module.EXTRA_TOOLS):
        path = module.make_shim(bin_dir, name, name, impl)
        tools.paths[name] = path
        native = bin_dir / (name + ".exe")
        tools.native_paths[name] = native if os.name == "nt" and native.is_file() else path
    return tools


@pytest.fixture
def fake_toolchain(fake_tools: FakeTools, launcher_root: Path):
    """A complete Toolchain backed by synthetic tools and a minimal source tree."""
    from ps2launcher.models import Toolchain

    src = launcher_root / "PS2Recomp"
    files = {
        "CMakeLists.txt": "cmake_minimum_required(VERSION 3.21)\nproject(FakePS2Recomp)\n",
        "ps2xAnalyzer/CMakeLists.txt": "# synthetic analyzer\n",
        "ps2xRecomp/CMakeLists.txt": "# synthetic recompiler\n",
        "ps2xRuntime/CMakeLists.txt": "# synthetic runtime\n",
        "ps2xRuntime/src/main.cpp": "int main() { return 0; }\n",
        "ps2xRuntime/src/runner/register_functions.cpp": "// synthetic placeholder\n",
        "ps2xRuntime/include/ps2_runtime.h": "#pragma once\n",
        "ps2xIOP/CMakeLists.txt": "# synthetic IOP\n",
    }
    for name, content in files.items():
        p = src / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    return Toolchain(
        root=launcher_root,
        ps2recomp_src=src,
        env_path_prepend=[fake_tools.bin_dir],
        **fake_tools.overrides(),
    )


@pytest.fixture
def synthetic_elf() -> bytes:
    """Minimal little-endian 32-bit MIPS ELF containing only a return instruction."""
    base = 0x00100000
    code = struct.pack("<II", 0x03E00008, 0x00000000)  # jr ra; nop
    offset = 52 + 32
    ident = b"\x7fELF" + bytes([1, 1, 1, 0]) + bytes(8)
    header = ident + struct.pack("<HHIIIIIHHHHHH", 2, 8, 1, base, 52, 0, 0, 52, 32, 1, 40, 0, 0)
    program = struct.pack("<IIIIIIII", 1, offset, base, base, len(code), len(code), 5, 16)
    return header + program + code


@pytest.fixture
def synthetic_iso(tmp_path: Path, synthetic_elf: bytes) -> Path:
    """Synthetic ISO9660 image; contains no content from a real game."""
    pycdlib = pytest.importorskip("pycdlib")
    path = tmp_path / "моя игра.iso"
    iso = pycdlib.PyCdlib()
    iso.new(interchange_level=3, sys_ident="PLAYSTATION", vol_ident="TEST_GAME")
    files = {
        "SYSTEM.CNF": b"BOOT2 = cdrom0:\\SCES_503.54;1\r\nVER = 1.00\r\nVMODE = PAL\r\n",
        "SCES_503.54": synthetic_elf,
    }
    for name, data in files.items():
        iso.add_fp(io.BytesIO(data), len(data), "/" + name + ";1")
    iso.write(str(path))
    iso.close()
    return path


@pytest.fixture
def cli_runner(launcher_root: Path):
    """Invoke the module CLI in a subprocess."""
    def run(*args, input: str | None = None, env: dict | None = None):
        environment = dict(os.environ)
        environment["PYTHONPATH"] = str(REPO) + (
            os.pathsep + environment["PYTHONPATH"] if environment.get("PYTHONPATH") else ""
        )
        environment["PYTHONIOENCODING"] = "utf-8"
        environment["PYTHONUTF8"] = "1"
        if env:
            environment.update(env)
        return subprocess.run(
            [sys.executable, "-m", "ps2launcher", "--root", str(launcher_root), *map(str, args)],
            input=input if input is not None else "",
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=environment,
            cwd=str(launcher_root),
            shell=False,
            timeout=60,
        )
    return run
