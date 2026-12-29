"""Verify the wave aperture without a running game or user controller."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from ps2launcher import devsea
from ps2launcher.models import LauncherError


ROOT = Path(__file__).resolve().parents[2]


def test_pal_wave_instrumentation():
    folder = ROOT / "launcher-games/SCES_503.54/output"
    if not folder.is_dir():
        pytest.skip("Optional PAL recompiler output unavailable")
    names = ("sub_00237DA0_0x237da0.cpp", "sub_00235648_0x235648.cpp")
    sources = {n: (folder / n).read_text("utf-8-sig") for n in names}
    devsea.instrument(sources)
    clip = sources[names[0]]
    assert clip.index("// 0x237f20:") < clip.index(devsea._APERTURE) < clip.index("// 0x237f40:")
    with pytest.raises(LauncherError):
        devsea.instrument(sources)


def test_wave_aperture(tmp_path):
    compiler = next((ROOT / "Tools").glob("llvm-mingw-*/bin/clang++.exe"), None)
    compiler = compiler or shutil.which("clang++") or shutil.which("g++")
    if not compiler:
        pytest.skip("A native C++ compiler is needed")
    cpp = tmp_path / "wave.cpp"
    exe = tmp_path / "wave.exe"
    cpp.write_text(
        devsea._HEADER
        + r"""
#include <cassert>
#include <cmath>
#define GPR_U32(ctx,n) (0x20u)
#define READ32(a) (ram[(a)/4])
#define WRITE32(a,b) (ram[(a)/4]=(b))
int main(int argc, char**) {
    uint32_t ram[96]{};
    float corner[8][4];
    for(unsigned i=0;i<8;i++) {
        float side=i<4?1000.f:4000.f;
        corner[i][0]=(i%4==1 || i%4==2)?-side:side;
        corner[i][1]=(i&2)?-side:side;
        corner[i][2]=i<4?800.f:12000.f;
        corner[i][3]=1.f;
    }
    std::memcpy(&ram[48],corner,sizeof(corner));
"""
        + devsea._APERTURE
        + r"""
    for(unsigned i=0;i<96;i++) {
        if(i<48 || i>=80) { assert(ram[i]==0u); continue; }
        float scale=(argc==2 && !(i%4))?4.f/3.f:1.f;
        assert(std::fabs(kl_sea::unpack(ram[i])-corner[(i-48)/4][i%4]*scale)<.001f);
    }
}
""",
        "utf8",
    )
    env = dict(os.environ)
    env["PATH"] = str(Path(compiler).parent) + os.pathsep + env["PATH"]
    subprocess.run([compiler, "-std=c++17", cpp, "-o", exe], env=env, check=True)
    for setting in (None, "0", "1"):
        env.pop("KL_WIDE", None)
        if setting:
            env["KL_WIDE"] = setting
        subprocess.run([exe, "wide"] if setting == "1" else [exe], env=env, check=True)
