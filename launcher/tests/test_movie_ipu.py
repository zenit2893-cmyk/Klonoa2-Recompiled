"""Exercise the PAL texture commands, without importing game code or assets."""

import os
from pathlib import Path
import shutil
import struct
import subprocess

import pytest

from ps2launcher.devmovie import init, ipu
from ps2launcher.models import LauncherError


ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / "PAL/host/ps2xRuntime"


def test_ipu_rejects_incompatible_runtime():
    with pytest.raises(LauncherError):
        ipu("unrecognized")


def test_ipu_initialisation():
    source = (RUNTIME / "src/lib/Kernel/Stubs/IPU.cpp").read_text("utf-8-sig")
    output = init(source)
    assert "SETD4_CHCR_ENTRY" not in output
    assert output.count("completeIpuInit(rdram, ctx, runtime);") == 1
    assert "IQVAL_BASE = 0x3ec4c0u" in output
    assert "VQVAL_BASE = 0x3ec510u" in output


def test_local_ipu_addresses():
    from hashlib import sha256
    from ps2launcher.kl_profile import PAL_ID

    path = ROOT / "launcher-games/SCES_503.54/disc/SCES_503.54"
    if not path.is_file():
        pytest.skip("requires a local PAL disc")
    image = path.read_bytes()
    if sha256(image).hexdigest() != PAL_ID:
        pytest.skip("requires the supported PAL executable")
    for pc, addr in ((0x3079F4, 0x3EC4C0), (0x307AB4, 0x3EC510)):
        hi, lo = struct.unpack_from("<I4xI", image, pc - 0xFF000)
        assert hi >> 26 == 15 and lo >> 26 == 9
        assert (hi >> 16 & 31) == (lo >> 21 & 31) == (lo >> 16 & 31)
        immediate = ((lo & 65535) ^ 32768) - 32768
        assert ((hi & 65535) << 16) + immediate == addr


HARNESS = r"""
#include "runtime/ps2_ipu.h"
#include <cassert>

int main() {
    Ps2Ipu unit;
    auto cmd = [&](uint32_t val) {unit.writeRegister(Ps2Ipu::kRegCmd,val);};
    auto soft = [&]() {
        unit.writeRegister(Ps2Ipu::kRegCtrl,0x40000000);
        cmd(0);
    };
    uint16_t palette[16] = {};
    palette[5] = 31;
    palette[6] = 31 << 5;
    palette[7] = 31 << 10;
    palette[9] = 31;
    unit.feedDmaInput(reinterpret_cast<uint8_t*>(palette),sizeof palette);
    cmd(0x60000000);
    soft();

    uint8_t input[1024 * 64] = {};
    for (unsigned i=0; i<sizeof input; i+=16) {
        input[i] = 255; input[i+3] = 64;
        input[i+5] = 244;
        input[i+10] = 255;
    }
    // Starve the decoder partway through the second block, then resume.
    unit.feedDmaInput(input, 1280);
    cmd(0x80000040);
    unit.advance(1000);
    assert(unit.busy() && unit.outputBytes()==0);
    unit.feedDmaInput(input+1280, sizeof(input)-1280);
    unit.advance(1000);
    assert(unit.outputBytes()==8192 && unit.busy());
    uint8_t out[8192];
    assert(unit.takeOutput(out,sizeof out)==8192);
    for(unsigned i=0; i<sizeof out; i+=2) {
        assert(out[i]==0x65 && out[i+1]==0x07);
    }
    assert(!unit.busy());
    assert(!(unit.readRegister(Ps2Ipu::kRegCtrl)&0x4000));

    soft();
    unit.feedDmaInput(input,1024);
    cmd(0x88000001);
    unit.advance(1000);
    assert(unit.takeOutput(out,sizeof out)==512);
    assert(out[0]==31 && out[1]==128 && out[2]==192 && out[3]==3);

    soft();
    input[0]=8;
    unit.feedDmaInput(input,1024);
    cmd(0x8c000001);
    unit.advance(1000);
    assert(unit.takeOutput(out,sizeof out)==512);
    assert(out[0]==0 && out[1]==128);

    unit.reset();
    unit.feedDmaInput(input,1024);
    cmd(0x80000001);
    unit.advance(1000);
    assert(unit.takeOutput(out,sizeof out)==128);
    for (int n=0; n<128; ++n) assert(out[n]==0);
}
"""


def test_native_ipu_pack(tmp_path):
    compiler = next((ROOT / "Tools").glob("llvm-mingw-*/bin/clang++.exe"), None)
    if not compiler:
        compiler = shutil.which("clang++") or shutil.which("g++")
    if not compiler or not RUNTIME.is_dir():
        pytest.skip("requires a C++17 compiler and PAL runtime")
    env = dict(os.environ)
    env["PATH"] = str(Path(compiler).parent) + os.pathsep + env["PATH"]
    source = (RUNTIME / "src/lib/ps2_ipu.cpp").read_text("utf-8-sig")
    (tmp_path / "ipu.cpp").write_text(ipu(source), "utf-8")
    (tmp_path / "check.cpp").write_text(HARNESS, "utf-8")
    exe = tmp_path / "check.exe"
    subprocess.run(
        [compiler, "-std=c++17", "-I", RUNTIME / "include", "ipu.cpp", "check.cpp", "-o", exe],
        cwd=tmp_path, env=env, check=True,
    )
    subprocess.run([exe], cwd=tmp_path, env=env, check=True, timeout=15)
