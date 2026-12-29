"""Use a private RAM image to exercise direct entry, a subarea and Retry."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from ps2launcher import devretry, kl_profile
from ps2launcher.models import LauncherError


STORE = """
// 0x1a7e3c: 0xc05d744  jal
// 0x1a7e4c: 0xac620408  sw
FAST_WRITE32(0x377FE8u, GPR_U32(ctx, 2));
// 0x1a7e50:
"""


@pytest.mark.parametrize("changed", ["0xc05d744", "0xac620408", "0x377FE8u", "GPR_U32(ctx, 2)"])
def test_retry_refuses_different_instructions(changed):
    with pytest.raises(LauncherError):
        devretry.instrument({devretry._RETRY: STORE.replace(changed, "other")}, kl_profile.runtime_header())


def test_retry_stock_follows_only_the_entered_stage(tmp_path):
    root = Path(__file__).resolve().parents[2]
    compiler = next((root / "Tools").glob("llvm-mingw-*/bin/clang++.exe"), None)
    if not compiler:
        compiler = shutil.which("clang++") or shutil.which("g++")
    if not compiler:
        pytest.skip("No C++17 compiler")
    compiler = Path(compiler)
    env = dict(os.environ)
    env["PATH"] = str(compiler.parent) + os.pathsep + env["PATH"]
    sources = {
        devretry._RETRY: """
        extern unsigned ram[];
        #define FAST_READ32(p) ram[(p)/4]
        #define FAST_WRITE32(p,v) ram[(p)/4]=(v)
        #define GPR_U32(c,r) saved
        void retry(unsigned saved){
        """ + STORE + "}"
    }
    header = devretry.instrument(sources, kl_profile.runtime_header())
    main = tmp_path / "main.cpp"
    retry = tmp_path / "retry.cpp"
    retry.write_text(sources[devretry._RETRY], encoding="utf-8")
    main.write_text(header + r"""
    #include <cassert>
    unsigned ram[0x400000/4];
    void retry(unsigned);
    int main() {
        auto &level = ram[0x377be4/4];
        auto &lives = ram[0x377fe8/4];
        auto &pending = ram[0x377f34/4];
        ram[0x380280/4] = 1;
        ram[0x380284/4] = 2;
        ram[0x377f6c/4] = 0x400000;
        auto tick = []{
            ++ram[0x377bec/4];
            ps2lab::tick(reinterpret_cast<unsigned char *>(ram));
        };
        auto warp = [&](unsigned seq, unsigned stage, unsigned initial) {
            level = 0x1e00;
            auto f = std::fopen("lab.cmd","wb");
            assert(f);
            std::fprintf(f,"%u 1 %u",seq,stage);
            std::fclose(f);
            for(unsigned i=0;i<30;++i) tick();
            assert(pending==stage);
            pending = 0;
            level = stage;
            lives = initial;
            tick();
        };
        level = 0x200;
        tick();
        retry(0);
        assert(lives == 0);
        warp(1,0x200,0);
        assert(lives == 3);
        lives = 0;
        ++level;
        tick();
        assert(lives == 0);
        retry(0);
        assert(lives == 3);
        retry(9);
        assert(lives == 9);
        level = 0x1e00;
        tick();
        level = 0x200;
        tick();
        retry(0);
        assert(lives == 0);
        warp(2,0x1300,0);
        retry(0);
        assert(lives == 1);
        warp(3,0x500,8);
        retry(0);
        assert(lives == 0);
    }
    """, encoding="utf-8")
    exe = tmp_path / "retry.exe"
    subprocess.run([compiler, "-std=c++17", main, retry, "-o", exe], cwd=tmp_path, env=env, check=True)
    subprocess.run([exe], cwd=tmp_path, env=env, check=True, timeout=10)
