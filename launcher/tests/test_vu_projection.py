"""Differential checks of the local PAL VU1 trace at cycle boundaries."""

import os
from pathlib import Path
import re
import shutil
import subprocess

import pytest

from ps2launcher import devecpu, devperf, devperf_vu

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / "PAL/host/ps2xRuntime"
VU = RUNTIME / "src/lib/vu"

HARNESS = r"""
#include <cassert>
#include <random>
static unsigned waveCalls = 0;
#include "kl_vu.cpp"

int main() {
    static VU1Interpreter slow, fast;
    static PS2Memory mem;
    GS gs;
    constexpr uint64_t program[] = { LOCAL_PROGRAM };
    std::memcpy(mem.code + 0x199*8, program, sizeof(program));
    alignas(16) uint8_t input[16384], a[16384], b[16384];
    std::mt19937 rand(219);
    unsigned failed = 0;
    for (unsigned trial = 0; trial < 6; ++trial) {
        for (auto &v : input) v = uint8_t(rand());
        const unsigned top = trial * 49;
        input[16*top] = uint8_t(trial ? trial+2 : 0);
        slow.reset();
        auto &seed = slow.state();
        seed.vi[12] = 0xff;
        seed.vi[13] = -32768;
        seed.clip = 0x1000;
        for (unsigned i=1;i<32;++i) {
            for (float& x : seed.vf[i]) x = float(int(rand()%1024)-512)/64.f;
        }
        const VU1State original = seed;
        for (unsigned budget = 1; budget < 210; ++budget) {
            slow.reset();
            fast.reset();
            slow.state() = fast.state() = original;
            std::memcpy(a,input,sizeof(input));
            std::memcpy(b,input,sizeof(input));
            klReplay=true;
            slow.execute(mem.code,16384,a,16384,gs,&mem,0x199*8,top,0,budget);
            klReplay=false;
            fast.execute(mem.code,16384,b,16384,gs,&mem,0x199*8,top,0,budget);
            auto const& s = slow.state();
            auto const& f = fast.state();
            if(std::memcmp(&s,&f,sizeof(s)) || std::memcmp(a,b,sizeof(a))) {
                if (++failed <= 12) {
                    unsigned j=0;
                    while (j<sizeof(s) && reinterpret_cast<const char*>(&s)[j]==reinterpret_cast<const char*>(&f)[j]) ++j;
                    std::fprintf(stderr,"trial=%u budget=%u pc=%x/%x clip=%x/%x diff=%u mem=%d\n",
                        trial,budget,s.pc/8,f.pc/8,s.clip,f.clip,j,std::memcmp(a,b,sizeof(a)));
                }
            }
            if (s.pc/8 == 0x1e8) break;
        }
    }
    // Exercise the first ocean program with identity transform and a unit viewport.
    std::FILE* wave=std::fopen("wave.data","rb");
    assert(wave && std::fread(mem.code,1,77*8,wave)==77*8);
    std::fclose(wave);
    mem.generation++;
    for(float x : {-0.25f,0.5f,1.25f}) {
        fast.reset();
        auto &s=fast.state();
        for(unsigned i=0;i<4;i++) s.vf[i+1][i]=1;
        s.vf[13][0]=x; s.vf[13][1]=.5f; s.vf[13][2]=.5f; s.vf[13][3]=1;
        std::memset(a,0,sizeof(a));
        float r[4]={0,0,1,1};
        std::memcpy(a+27*16,r,16);
        r[3]=0.1f;
        std::memcpy(a+19*16,r,16);
        r[3]=0.9f;
        std::memcpy(a+22*16,r,16);
        fast.execute(mem.code,16384,a,16384,gs,&mem,46*8,0,0,31);
        if (x==.5f) { assert(s.pc/8==172 && !s.status && s.clip==0x540); }
        else { assert(s.pc/8!=172 && s.status); }
    }
    wave=std::fopen("sampler.data","rb");
    for(int variant=0;variant<2;++variant) {
        const unsigned n=variant==0 ? 519 : 472;
        assert(std::fread(mem.code,8,n,wave)==n);
        mem.generation++;
        // Use a short branch to enter the sampler with synthetic registers.
        uint64_t jump=uint64_t(0x2ff)<<32 | (0x40000000u + (17-variant));
        std::memcpy(mem.code,&jump,8);
        for(unsigned trial=0;trial<100;++trial) {
            slow.reset();
            fast.reset();
            auto& seed=slow.state();
            seed.vi[3]=3;
            seed.clip=0x100;
            seed.status=0x82;
            std::memset(a,0,sizeof(a));
            auto random=[&](){return float(int(rand()%2048)-1024)/128.f;};
            for(unsigned k=1;k<32;++k) for(auto& x:seed.vf[k]) x=random();
            for(unsigned i=0;i<4096;i++){
                float value=random();
                std::memcpy(a+4*i,&value,4);
            }
            fast.state()=seed;
            std::memcpy(b,a,sizeof(a));
            unsigned budget=152;
            klReplay=true;
            slow.execute(mem.code,16384,a,16384,gs,&mem,0,0,0,budget);
            klReplay=false;
            fast.execute(mem.code,16384,b,16384,gs,&mem,0,0,0,budget);
            auto const& s = slow.state();
            auto const& f = fast.state();
            if(std::memcmp(&s,&f,sizeof(s)) || std::memcmp(a,b,sizeof(a))) {
                if (++failed <= 5) {
                    unsigned j=0;
                    while (j<sizeof(s) && reinterpret_cast<const char*>(&s)[j]==reinterpret_cast<const char*>(&f)[j]) ++j;
                    std::fprintf(stderr,"wave trial=%u pc=%x/%x status=%x/%x diff=%u mem=%d\n",
                        trial,s.pc/8,f.pc/8,s.status,f.status,j,std::memcmp(a,b,sizeof(a)));
                }
            }
        }
    }
    std::fclose(wave);
    assert(waveCalls==200);
    if (auto* full=std::fopen("snapshot.bin","rb")) {
    slow.reset();
    fast.reset();
    assert(std::fread(mem.code,1,16384,full)==16384);
    assert(std::fread(a,1,16384,full)==16384);
    assert(std::fread(&slow.state(),1,sizeof(VU1State),full)==sizeof(VU1State));
    std::fclose(full);
    mem.generation++;
    std::memcpy(b,a,16384);
    const auto initial=slow.state();
    klReplay=true; klHash=true; klDigest=0;
    slow.execute(mem.code,16384,a,16384,gs,&mem,0,initial.top,initial.itop,65536);
    auto expected=klDigest;
    klReplay=false;klDigest=0;
    fast.state()=initial;
    fast.execute(mem.code,16384,b,16384,gs,&mem,0,initial.top,initial.itop,65536);
    auto actual=klDigest;
    klHash=false;
    const auto& s=slow.state();
    const auto& f=fast.state();
    assert(expected==actual && !std::memcmp(&s,&f,sizeof(s)) && !std::memcmp(a,b,sizeof(a)));
    }
    return failed?1:0;
}
"""

MEMORY = r"""
#pragma once
#include <cstdint>
#include <cstdlib>
class GS {
public:
    void processGIFPacket(void*,unsigned) { std::abort(); }
};
enum class GifPathId { Path1 };
class PS2Memory {
public:
    uint8_t code[16384]{};
    uint8_t* getVU1Code() const { return const_cast<uint8_t*>(code); }
    uint8_t* getVU0Code() const { return nullptr; }
    uint64_t generation=1;
    uint64_t getVU1CodeGeneration() const { return generation; }
    uint64_t getVU0CodeGeneration() const { return 1; }
    void submitGifPacket(GifPathId,void*,unsigned) {}
};
"""


def test_projection_cycle_boundaries(tmp_path):
    compiler = next((ROOT / "Tools").glob("llvm-mingw-*/bin/clang++.exe"), None)
    if not compiler or not (VU / "kl_blocks.inc").is_file():
        pytest.skip("Requires the local PAL VU signatures and LLVM-MinGW")
    from hashlib import sha256
    from ps2launcher.kl_profile import PAL_ID

    elf = ROOT / "PAL/SCES_503.54"
    if not elf.is_file():
        elf = ROOT / "launcher-games/SCES_503.54/disc/SCES_503.54"
    if not elf.is_file():
        pytest.skip("Requires the local PAL disc")
    data = elf.read_bytes()
    assert sha256(data).hexdigest() == PAL_ID
    offset = data.index((0x420f005a).to_bytes(4, "little"))
    (tmp_path / "wave.data").write_bytes(data[offset:offset + 77 * 8])
    dispatch = devecpu.specialize(devperf_vu.specialize(VU))
    # Restrict generated runtime dependencies to the projection block under test.
    blocks = (VU / "kl_blocks.inc").read_text("utf-8-sig")
    pairs = {int(k): (w, body) for k, body, w in re.findall(
        r"case (\d+):\s*(if\(word==(0x[0-9a-f]+ull)[^\n]*)", blocks
    )}
    slots = range(2048 + 0x199, 2048 + 0x1E8)
    program = ",".join(pairs[j][0] for j in slots)
    # Small budgets fall back to individual native pairs, including the
    # branch delay slots on either side of the specialized trace.
    cases = "".join(f"case {j}: {pairs[j][1]} return nullptr;\n" for j in slots)
    for file in ("kl_vu.cpp", "ps2_vu1_core.cpp", "ps2_vu1_lower.cpp", "ps2_vu1_upper.cpp",
                 "ps2_vu1_detail.h", "kl_projection.inc"):
        shutil.copyfile(VU / file, tmp_path / file)
    from ps2launcher import devwavefast, devseags
    import struct
    core = tmp_path / "ps2_vu1_core.cpp"
    code = devwavefast.specialize(devseags.trace(core.read_text("utf8")), ROOT)
    assert "waveProject();" in code
    core.write_text(code.replace("waveProject();", "++waveCalls; waveProject();"), "utf8")
    (tmp_path / "sampler.data").write_bytes(b"".join(struct.pack(f"<{len(seq)}Q", *seq)
                                             for seq in devwavefast.programs(data)))
    (tmp_path / "runtime/gs").mkdir(parents=True)
    (tmp_path / "runtime/gs/ps2_gif_arbiter.h").touch()
    (tmp_path / "runtime/gs/gs_frontend.h").touch()
    (tmp_path / "runtime/ps2_memory.h").write_text(MEMORY)
    (tmp_path / "kl_dispatch.inc").write_text(dispatch)
    (tmp_path / "kl_blocks.inc").write_text("switch(key){\n" + cases + "} return nullptr;")
    (tmp_path / "kl_simd.h").write_text(devperf._portable_vu((VU / "kl_simd.h").read_text()))
    # Optional local snapshot: code + data + VU1State before MSCAL. Compare
    # every register, the resulting mesh in VU RAM, and all PATH1 packets.
    if snapshot := os.environ.get("KL_WAVE_DUMP"):
        shutil.copyfile(snapshot, tmp_path / "snapshot.bin")
    src = tmp_path / "check.cpp"
    src.write_text(HARNESS.replace("LOCAL_PROGRAM", program))
    exe = tmp_path / "check.exe"
    env = dict(os.environ, PATH=str(compiler.parent) + os.pathsep + os.environ["PATH"])
    subprocess.run([compiler, "-std=c++20", "-msse4.1", "-ffp-contract=off", "-O1",
                    "-I", RUNTIME / "include", src, "-o", exe], env=env, check=True)
    for var in ("KL_NO_TRACE", "KL_INTERPRET", "KL_CAPTURE_VU", "KL_NEW_PAIRS",
                "KL_VERIFY", "KL_STRICT_VU", "KL_PIPELINE", "KL_WAVE_TRACE", "KL_WAVE_SLOW"):
        env.pop(var, None)
    for eco in ("0", "1"):
        subprocess.run([exe], cwd=tmp_path, env=dict(env, KL_ECO=eco), check=True)
