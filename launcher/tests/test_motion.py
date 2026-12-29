"""Use locally generated PAL functions when available. No game data is bundled."""

import os
from pathlib import Path
import subprocess

import pytest

from ps2launcher import devmotion
from ps2launcher.models import LauncherError


ROOT = Path(__file__).resolve().parents[2]


def test_motion_rejects_mismatched_functions():
    sources = {devmotion._AXIS: "", devmotion._BLEND: ""}
    with pytest.raises(LauncherError):
        devmotion.instrument(sources)
    assert not any(sources.values())


def _compile(tmp_path, text):
    compiler = next((ROOT / "Tools").glob("llvm-mingw-*/bin/clang++.exe"), None)
    if not compiler or os.name != "nt":
        pytest.skip("Optional native toolchain unavailable")
    source = tmp_path / "pose.cpp"
    exe = tmp_path / "pose.exe"
    source.write_text(text, encoding="utf-8")
    env = dict(os.environ, PATH=str(compiler.parent) + os.pathsep + os.environ["PATH"])
    subprocess.run(
        [
            compiler, "-std=c++20", "-msse4.1", "-O2",
            "-I", ROOT / "PAL/host/ps2xRuntime/include",
            "-I", ROOT / "PAL/host/ps2xIOP/include",
            source, "-o", exe,
        ],
        env=env, check=True,
    )
    subprocess.run([exe], env=env, check=True)


def test_half_turn(tmp_path):
    _compile(tmp_path, devmotion._KERNEL + r"""
#include <cassert>
int main() {
    using namespace kl_motion;
    __m128 v[32]{};
    v[3]=_mm_setr_ps(1,0,0,0);
    v[4]=_mm_setr_ps(0,1,0,0);
    v[5]=_mm_setr_ps(0,0,1,0);
    v[14]=_mm_setr_ps(7,-8,3,1);
    for (int axis=0;axis<3;++axis) {
        for (int j=0;j<3;++j) v[7+j]=_mm_mul_ps(v[3+j],_mm_set1_ps(j==axis?1.f:-1.f));
        for (int i=1;i<128;++i) {
            const float t=i/128.f;
            halfTurn(v,t);
            assert(std::fabs(dot(v[11],v[11])-1)<1.e-5f);
            assert(std::fabs(dot(v[12],v[12])-1)<1.e-5f);
            assert(std::fabs(dot(v[11],v[12]))<1.e-5f);
            const auto idx=(axis==0?1:0);
            assert(std::fabs(dot(v[11+idx],v[3+idx])-std::cos(t*3.14159265f))<1.e-5f);
            assert(dot(v[14],v[14])==122.f);
        }
    }
    for (int i=0;i<3;i++) v[7+i]=v[3+i];
    v[11]=v[12]=_mm_setzero_ps();
    halfTurn(v,.5f);
    assert(dot(v[11],v[11])==0 && dot(v[12],v[12])==0);
}
""")


def test_generated_motion(tmp_path):
    project = ROOT / "launcher-games/SCES_503.54"
    if not (project / "output" / devmotion._AXIS).exists():
        pytest.skip("Optional local PAL output unavailable")
    sources = {
        name: (project / "output" / name).read_text(encoding="utf-8-sig")
        for name in (devmotion._AXIS, devmotion._BLEND)
    }
    devmotion.instrument(sources)
    with pytest.raises(LauncherError):
        devmotion.instrument(sources)
    # Redirect guest memory to a tiny fixture containing identity and a
    # sampled rotation. Keep the actual PAL vector and register macros.
    code = r"""
#include <cassert>
#include "ps2_runtime_macros.h"
#undef READ128
#undef WRITE128
#undef FAST_READ128
#undef READ32
#define READ128(a) _mm_loadu_si128((__m128i*)(rdram+(a)))
#define FAST_READ128(a) _mm_castps_si128(_mm_setr_ps(1.f/3,1.f/5,1.f/7,1.f/9))
#define WRITE128(a,val) _mm_storeu_si128((__m128i*)(rdram+(a)),val)
#define READ32(a) std::bit_cast<uint32_t>(1.e-11f)
""" + devmotion._KERNEL
    code += "".join(s[s.index("void sub_"):] for s in sources.values())
    code += r"""
int main() {
    R5900Context ctx{};
    ctx.vu0_vf[0]=_mm_setr_ps(0,0,0,1);
    alignas(16) float mem[64]={};
    float *a=mem+16,*b=mem+32,*out=mem+48;
    a[0]=a[5]=a[10]=a[15]=b[10]=b[15]=1;
    b[12]=16;
    SET_GPR_S32((&ctx),4,192);
    SET_GPR_S32((&ctx),5,64);
    SET_GPR_S32((&ctx),6,128);
    for(int i=-720;i<=720;i++) {
        const float angle=i*(3.14159265f/720);
        b[0]=b[5]=std::cos(angle);
        b[1]=std::abs(i)==720?0.f:std::sin(angle);
        b[4]=-b[1];
        ctx.pc=0;
        sub_0020B948_0x20b948((uint8_t*)mem,&ctx,nullptr);
        assert(std::fabs(std::cos(out[3])-b[0])<1.e-5f);
        assert(std::fabs(out[2]*std::sin(out[3])-b[1])<1.e-5f);
        ctx.pc=0;
        ctx.f[12]=.5f;
        sub_0020B550_0x20b550((uint8_t*)mem,&ctx,nullptr);
        assert(std::fabs(out[0]*out[5]-out[1]*out[4]-1)<1.e-5f);
        assert(std::fabs(out[10]-1)<1.e-5f);
        assert(out[12]==8 && out[15]==1);
    }
}
"""
    _compile(tmp_path, code)
