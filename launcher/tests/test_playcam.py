"""Exercise the actual PAL CamScrLim with substitute route and pad state."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from ps2launcher import devplaycam
from ps2launcher.models import LauncherError


ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "launcher-games/SCES_503.54/output" / devplaycam._FUNCTION


def test_reject_unknown_camera_revision():
    with pytest.raises(LauncherError):
        devplaycam.instrument({devplaycam._FUNCTION: devplaycam._SITE})


_STUB = r"""
#include <cassert>
#include <cstdint>
#include <cstring>
#include <cmath>
#include <cstdio>
struct R5900Context {
    uint32_t pc{}, branch_pc{}, fcr31{};
    bool in_delay_slot{};
    uint64_t g[32]{};
    float f[32]{};
};
struct PS2Runtime {
    enum class GuestBranchKind { DirectCall };
    bool dispatchGuestBranch(uint8_t*,R5900Context* ctx,uint32_t addr,uint32_t,
                             uint32_t, GuestBranchKind,const char*) {
        assert(addr==0x1b3398); // MichiPosiY
        ctx->f[0]=0.f;
        return true;
    }
};
void sub_001B3320_0x1b3320(uint8_t*,R5900Context*,PS2Runtime*) {} // MichiPosiXZ
static uint8_t ram[0x600000];
template<class T> T get(unsigned a) {
    assert(a<=sizeof(ram)-sizeof(T)); T v;
    std::memcpy(&v,ram+a,sizeof(v)); return v;
}
template<class T> void put(unsigned a,T v) {
    assert(a<=sizeof(ram)-sizeof(T)); std::memcpy(ram+a,&v,sizeof(v));
}
#define GPR_U64(c,i) ((c)->g[i])
#define GPR_U32(c,i) (uint32_t(GPR_U64(c,i)))
#define SET_GPR_S32(c,i,v) GPR_U64(c,i)=int32_t(v)
#define SET_GPR_U32(c,i,v) GPR_U64(c,i)=uint32_t(v)
#define SET_GPR_U64(c,i,v) GPR_U64(c,i)=uint64_t(v)
#define ADD32(x,y) (uint32_t((x)+(y)))
#define READ32 get<uint32_t>
#define FAST_READ32 READ32
#define READ64 get<uint64_t>
#define READ16 get<uint16_t>
#define WRITE32 put<uint32_t>
#define WRITE64 put<uint64_t>
#define FPU_C_OLT_S(x,y) ((x)<(y))
#define FPU_NEG_S(x) (-(x))
#define FPU_MUL_S(x,y) ((x)*(y))
#define FPU_DIV_S(x,y) ((x)/(y))
#define FPU_ADD_S(x,y) ((x)+(y))
#define FPU_SUB_S(x,y) ((x)-(y))
#define ps2_fdiv_flags(...)
"""

_TEST = r"""
using Fn = void (*)(uint8_t*,R5900Context*,PS2Runtime*);
constexpr unsigned obj=0x10000, hero=0x11000, vc=0x52c090, target=vc+0x54;
float step(Fn fn,float y,bool lock,bool floor=false) {
    R5900Context ctx{};
    PS2Runtime rt;
    ctx.g[4]=obj; ctx.g[5]=obj+0x30; ctx.g[6]=target-4; ctx.g[29]=0x200000;
    put(obj+0x34,y); put(hero+0xc0,unsigned(floor)); put(vc+0x7c,lock ? 2u : 0u);
    fn(ram,&ctx,&rt);
    return get<float>(target);
}
void init(float zoom,float proj,float speed) {
    put(0x377f6c,obj); put(obj+0x18,hero); put(hero+0x16c,speed);
    put(vc,zoom); put(0x3780e4,0.47f*proj); put(vc+0x80,0x10u); put(target,0.f);
}
int main() {
    // Route 1 in 0407, 0b04 and 0f08 all switch from flg 2 to flg 0.
    const float specs[][2]={{630,900},{520,582},{330,450}};
    const float speeds[]={8,12,20};
    for (auto& s : specs) for(float speed : speeds) {
        float scale=s[0]/(.47f*s[1]);
        for(int displacement=-240;displacement<=240;displacement++) {
            float y=displacement*scale;
            init(s[0],s[1],speed);
            step(before,y,true);
            assert(get<unsigned>(vc+0x80)==0x18);
            float old=step(before,y,false);
            init(s[0],s[1],speed);
            step(after,y,true);
            float fixed=step(after,y,false);
            if (displacement>50+speed) {
                assert(old<0 && fixed>0 && fixed<y);
                if(displacement<50+2*speed) assert(get<unsigned>(vc+0x80)==0x10);
            } else if (displacement<50+speed) assert(old==fixed);
            if (displacement < -80) assert(fixed<0 && fixed>y);
            // Outside the airborne release branch preserve PAL behavior exactly.
            init(s[0],s[1],speed); float a=step(before,y,false);
            init(s[0],s[1],speed); assert(step(after,y,false)==a);
            init(s[0],s[1],speed); step(before,y,true); a=step(before,y,false,true);
            init(s[0],s[1],speed); step(after,y,true); assert(step(after,y,false,true)==a);
        }
        for(float sign : {-1.f,1.f}) {
            init(s[0],s[1],speed);
            float y=sign*200.f*scale;
            step(after,y,true);
            float last=0;
            for(int i=0;i<32;++i) {
                float now=step(after,y,false);
                assert((now-last)*sign>=-.001f);
                last=now;
            }
            assert(std::fabs((y-last)/scale-(sign<0 ? -80.f:50.f))<.001f);
        }
    }
}
"""


@pytest.mark.skipif(not SOURCE.exists(), reason="requires locally generated PAL C++")
def test_route_release_both_directions(tmp_path):
    compiler = next((ROOT / "Tools").glob("llvm-mingw-*/bin/clang++.exe"), None)
    if not compiler:
        compiler = shutil.which("clang++") or shutil.which("g++")
    if not compiler:
        pytest.skip("requires a C++ compiler")
    original = SOURCE.read_text("utf-8-sig")
    sources = {SOURCE.name: original}
    devplaycam.instrument(sources)
    with pytest.raises(LauncherError):
        devplaycam.instrument(sources)
    name = "sub_0018C010_0x18c010"
    code = "#include <initializer_list>\n" + _STUB
    for variant, method in ((original, "before"), (sources[SOURCE.name], "after")):
        code += variant[variant.index("void " + name) :].replace(name, method) + "\n"
    test = tmp_path / "follow.cpp"
    test.write_text(code + _TEST, "utf8")
    exe = tmp_path / "follow.exe"
    env = dict(os.environ)
    env["PATH"] = str(Path(compiler).parent) + os.pathsep + env["PATH"]
    subprocess.run([compiler, "-std=c++17", str(test), "-o", str(exe)], env=env, check=True)
    subprocess.run([exe], cwd=tmp_path, env=env, check=True)
