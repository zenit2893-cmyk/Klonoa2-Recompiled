"""Exercise the recompiled PAL map/mirror visibility function in isolation."""

import os
from pathlib import Path
import subprocess

import pytest

from ps2launcher import devwide
from ps2launcher.models import LauncherError


ROOT = Path(__file__).resolve().parents[2]
FILE = "sub_001017D0_0x1017d0.cpp"


def test_vpclip_requires_exact_flag_sequence():
    with pytest.raises(LauncherError):
        devwide._clip_status({FILE: "    SET_GPR_U32(ctx, 2, ctx->vu0_status);"})


def test_pal_vpclip(tmp_path):
    source = ROOT / "launcher-games/SCES_503.54/output" / FILE
    compiler = next((ROOT / "Tools").glob("llvm-mingw-*/bin/clang++.exe"), None)
    if not source.is_file() or not compiler:
        pytest.skip("Optional PAL recompiler output and LLVM-MinGW required")
    files = {FILE: source.read_text(encoding="utf-8-sig")}
    devwide._clip_status(files)
    function = files[FILE].split("// Function: sub_001017D0", 1)[1]
    cpp = tmp_path / "visibility.cpp"
    exe = tmp_path / "visibility.exe"
    cpp.write_text(_STUBS + function + _CASES, encoding="utf-8")
    env = dict(os.environ, PATH=str(compiler.parent) + os.pathsep + os.environ["PATH"])
    env.pop("KL_NO_VPCLIP", None)
    subprocess.run([compiler, "-msse4.1", cpp, "-o", exe], env=env, check=True)
    subprocess.run([exe], env=env, check=True)
    subprocess.run([exe], env=dict(env, KL_NO_VPCLIP="1"), check=True)


_STUBS = r"""
#include <cassert>
#include <cstdint>
#include <cstdlib>
#include <initializer_list>
#include <immintrin.h>
struct PS2Runtime {};
struct R5900Context {
    uint32_t pc, gpr[32];
    bool in_delay_slot;
    uint16_t vu0_status;
    __m128 vu0_vf[32], vu0_acc;
};
#define GPR_U32(c,i) ((c)->gpr[i])
#define GPR_U64 GPR_U32
#define SET_GPR_U32(c,i,v) ((c)->gpr[i] = (v))
#define SET_GPR_U64 SET_GPR_U32
#define ADD32(a,b) ((a)+(b))
#define READ128(a) _mm_loadu_si128((const __m128i*)(rdram+(a)))
#define WRITE128(a,b) _mm_storeu_si128((__m128i*)(rdram+(a)),(b))
#define PS2_VADD _mm_add_ps
#define PS2_VMUL _mm_mul_ps
#define PS2_VSUB _mm_sub_ps
#define PS2_VBLEND _mm_blendv_ps
"""

_CASES = r"""
int main() {
    R5900Context ctx{};
    ctx.vu0_vf[0]=_mm_setr_ps(0,0,0,1);
    ctx.vu0_vf[21]=_mm_setr_ps(0,0,0,-1);
    ctx.gpr[4]=0;
    for (int i=5;i<=10;i++) ctx.gpr[i]=(i-1)*16;
    const bool disabled=std::getenv("KL_NO_VPCLIP")!=nullptr;
    // View-space centre is translated by (-40, 20, 0). 640px focal length.
    for (float slope : {0.5f, 0.5f/0.75f}) {
        alignas(16) float mem[11][4] = {
            {1,0,0,0},{0,1,0,0},{0,0,1,0},{-40,20,0,1},
            {},{slope,.375f,0,0},{-slope,-.375f,0,0},
            {16,16,1000,0},{-16,-16,0,0},
        };
        for (float z : {-12.f,0.f,64.f,480.f,960.f,1000.f,1010.f})
        for (int x=-720; x<=720; x+=8) for (int y=-440; y<=440; y+=8) {
            mem[4][0]=x+40; mem[4][1]=y-20; mem[4][2]=z; mem[4][3]=1;
            ctx.vu0_status=0xffff;
            sub_001017D0_0x1017d0((uint8_t*)mem,&ctx,nullptr);
            unsigned expected=0;
            for(float d : {16+slope*z-x,16+slope*z+x,16+.375f*z-y,16+.375f*z+y,1000-z,z}) {
                if(d==0) expected|=64;
                if(d<0) expected|=128;
            }
            assert(ctx.gpr[2] == (disabled ? 0u : expected));
            // Stores are still consumed by the mirror viewport calculation.
            assert(mem[9][0]==16+slope*z-x && mem[10][0]==16+slope*z+x);
        }
    }
}
"""
