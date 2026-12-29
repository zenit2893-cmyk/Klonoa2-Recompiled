"""Exercise the actual PAL pad routing code, without an attached controller."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from ps2launcher.devright import apply
from ps2launcher.models import LauncherError


MARKER = "            fillPadStatus(outData, state, portState);"


def test_missing_or_duplicate_pad_hook():
    for text in ("", MARKER + MARKER, apply(MARKER)):
        with pytest.raises(LauncherError):
            apply(text)


def test_dual_sticks_all_byte_pairs(tmp_path):
    root = Path(__file__).resolve().parents[2]
    compiler = next((root / "Tools").glob("llvm-mingw-*/bin/clang++.exe"), None)
    if not compiler:
        compiler = shutil.which("clang++") or shutil.which("g++")
    if not compiler:
        pytest.skip("No C++17 compiler")
    compiler = Path(compiler)
    env = dict(os.environ)
    env["PATH"] = str(compiler.parent) + os.pathsep + env["PATH"]
    path = tmp_path / "pad.cpp"
    exe = tmp_path / "pad.exe"
    path.write_text(
        r"""
        #include <cassert>
        #include <cmath>
        #include <cstdint>
        constexpr int kPadAnalogCenter=128;
        constexpr uint16_t kPadBtnUp=16,kPadBtnRight=32,kPadBtnDown=64,kPadBtnLeft=128;
        struct Pad { uint16_t buttons=0xffff; uint8_t rx=128,ry=128,lx=128,ly=128; };
        struct Mode { bool analogMode; };
        void poll(Pad &state, Mode portState, int port=0, int slot=0) {
        """
        + apply(MARKER).replace(MARKER, "")
        + r"""
        }
        int signedAxis(int raw) { return raw-128+(raw>128); }
        int main() {
            const int directions[]={32,96,64,192,128,144,16,48};
            for(int analog=0;analog<=1;++analog)
            for(int i=0;i<256;++i) for(int j=0;j<256;++j) {
                uint8_t x=i,y=j;
                Pad right{0xbfff,x,y}, left{0xbfff,128,128,x,y};
                poll(right,{bool(analog)});
                poll(left,{bool(analog)});
                assert(right.rx==x && right.ry==y && right.lx==x && right.ly==y);
                assert(left.rx==128 && left.ry==128 && left.lx==x && left.ly==y);
                const int dx=signedAxis(x),dy=signedAxis(y);
                int expected=0xbfff;
                if(std::hypot(dx,dy)>=(analog?80:65)) {
                    int dir=std::lround(std::atan2(dy,dx)*4/std::acos(-1.0));
                    expected &= ~directions[(dir+8)%8];
                }
                assert(right.buttons==expected && left.buttons==expected);
            }
            Pad both{0xffff,0,255,255,128};
            poll(both,{true});
            assert(both.buttons==0xffdf && both.rx==0 && both.ry==255 && both.ly==128);
            Pad keyboard{0xff7f,255,128};
            poll(keyboard,{true});
            assert(keyboard.buttons==0xff7f && keyboard.lx==128);
            Pad other{0xffff,0,0};
            poll(other,{true},1);
            poll(other,{true},0,1);
            assert(other.buttons==0xffff && other.lx==128 && other.ly==128);
        }
        """,
        encoding="utf-8",
    )
    subprocess.run([compiler, "-std=c++17", path, "-o", exe], env=env, check=True)
    subprocess.run([exe], env=env, check=True, timeout=10)
