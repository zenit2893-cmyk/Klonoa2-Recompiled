"""Verify PAL character rendering against the scalar VU conventions."""

import os
import struct
import subprocess
from pathlib import Path

import pytest

from ps2launcher import devcharacters
from ps2launcher.models import LauncherError


ROOT = Path(__file__).resolve().parents[2]


def test_pal_depth_constants():
    """Check all three GP-relative loads against the player's original ELF."""
    path = ROOT / "launcher-games/SCES_503.54/disc/SCES_503.54"
    if not path.is_file():
        pytest.skip("Optional PAL boot file unavailable")
    elf = path.read_bytes()
    segment, va = struct.unpack_from("<II", elf, struct.unpack_from("<I", elf, 28)[0] + 4)
    gp = 0x4113F0
    for pc in (0x214A58, 0x214DA4, 0x2152F0):
        offset, opcode = struct.unpack_from("<hH", elf, segment + pc - va)
        assert opcode == 0xC780  # lwc1 $f0, offset($gp)
        clip = segment + gp + offset - va
        assert struct.unpack_from("<f", elf, clip - 12)[0] == 1048575  # vmin.z
        assert struct.unpack_from("<f", elf, clip)[0] == 16777215  # clip.w


def test_pal_character_fades_are_truncated():
    folder = ROOT / "launcher-games/SCES_503.54/output"
    if not folder.is_dir():
        pytest.skip("Optional PAL recompiler output unavailable")
    fades = (0x2106F0, 0x2116E0)
    entries = (0x20E3C0, 0x20E418, 0x20ED38, 0x20D668, *devcharacters.ROUTINES, *fades)
    originals = {}
    for entry in entries:
        name = f"sub_{entry:08X}_0x{entry:x}.cpp"
        originals[name] = (folder / name).read_text("utf-8-sig")
    result = originals.copy()
    devcharacters.instrument(result)
    for address in fades:
        name = f"sub_{address:08X}_0x{address:x}.cpp"
        assert result[name].count("_mm_cvttss_si32") == 1
        assert "FPU_CVT_W_S" not in result[name]
        changed = originals.copy()
        changed[name] = originals[name].replace("FPU_CVT_W_S", "OTHER")
        with pytest.raises(LauncherError):
            devcharacters.instrument(changed)


def test_native_character_projection(tmp_path):
    compiler = next((ROOT / "Tools").glob("llvm-mingw-*/bin/clang++.exe"), None)
    if os.name != "nt" or compiler is None:
        pytest.skip("The native Win64 toolchain is optional")
    source = tmp_path / "projection.cpp"
    exe = tmp_path / "projection.exe"
    source.write_text(
        devcharacters.KERNEL
        + r"""
#include <cassert>
using namespace kl_character;
static uint8_t ram[0x400000];
int main() {
    constexpr U obj=0x100000, part=0x110000, xyz=0x3b0e10, rgb=0x3b8e10, spec=0x3c0e10;
    store(ram,obj+0x14,0x120000u);
    store(ram,part+0x110,0x130000u);
    store(ram,part+0x114,0x140000u);
    store(ram,part+0x144,uint16_t(1));
    for(float w : {.5f, 1.f, 2.f, 1048575.f, 16777214.f, 16777215.f, 16777216.f}) {
        // A rigid vertex at screen centre. Only the homogeneous W varies.
        store(ram,0x3abe40,_mm_setr_ps(2048*w,2048*w,32*w,w));
        assert(transform(ram,obj,part,xyz,rgb,spec,0));
        bool clipped = w <= 1.f || w >= 16777215.f;
        assert(load<U>(ram,xyz+12)==(clipped ? 0xffff8000u : 0u));
        assert(load<float>(ram,0x3c9cc0)==(clipped ? 2368.f : 2048.f));
        assert(load<float>(ram,0x3c9cd0)==(clipped ? 1728.f : 2048.f));
    }
    // Two joints share the same camera depth. Both the weighted and
    // morphing paths carry byte weights until perspective division.
    constexpr U block=0x150000, weights=0x160000;
    store(ram,part+0x108,block);
    store(ram,part+0x10c,weights);
    store(ram,part+0x142,uint16_t(1));
    store(ram,block+2,uint16_t(1));
    store(ram,block+8,uint16_t(1));
    store(ram,weights,uint8_t(85));
    store(ram,weights+1,uint8_t(170));
    store(ram,part+0x118,0x130000u);
    store(ram,part+0x11c,0x140000u);
    store(ram,part+0x120,0x170000u);
    store(ram,part+0x124,0x180000u);
    store(ram,part+0x138,0.5f);
    store(ram,obj+0x3c,1.f);
    store(ram,0x170000,int16_t(64));
    for(float w : {4096.f,8192.f,32768.f,65536.f,65536.f+512.f}) {
        store(ram,0x3abe10,_mm_setr_ps(w,0,0,0));
        store(ram,0x3abe50,_mm_setr_ps(w,0,0,0));
        store(ram,0x3abe40,_mm_setr_ps(1984*w,2048*w,32*w,w));
        store(ram,0x3abe80,_mm_setr_ps(2080*w,2048*w,32*w,w));
        for (U kind : {1u,3u}) {
            assert(transform(ram,obj,part,xyz,rgb,spec,kind));
            const bool clipped = w>65536.f;
            assert(load<U>(ram,xyz+12)==(clipped ? 0xffff8000u : 0u));
            if (!clipped) {
                assert(load<U>(ram,xyz)==16u*(kind==1?2048:2080));
                assert(load<U>(ram,0x3c9cb8)==512);
            }
        }
    }
    alignas(16) int32_t result[4];
    _mm_store_si128((__m128i*)result,fixed4(_mm_setr_ps(134217728.f,-134217728.f,1.1f,-1.1f)));
    assert(result[0]==INT32_MAX && result[1]==INT32_MIN);
    assert(result[2]==17 && result[3]==-17);
}
""",
        encoding="utf-8",
    )
    env = dict(os.environ)
    env["PATH"] = str(compiler.parent) + os.pathsep + env["PATH"]
    env.pop("KL_DEV_INTERPRET_SKIN", None)
    subprocess.run([compiler, "-O2", "-msse4.1", source, "-o", exe], env=env, check=True)
    subprocess.run([exe], env=env, check=True)
