"""Verify script movement for a range of camera and actor displacements."""

import os
from math import cos, sin
from pathlib import Path
import shutil
import subprocess

import pytest

from ps2launcher import devcam
from ps2launcher.models import LauncherError

_LOOK = """
    // 0x111e34: 0xc0c188e jal
    // 0x111e38: 0xc66c0008 lwc1
    ctx->pc = 0x306238u;
    dispatch(0x306238u, 0x111E34u, 0x111E3Cu, call);
"""


_FIXTURE = r"""
#include <cassert>
#include <cmath>
#define GPR_U64(ctx, reg) ((reg) == 6 ? begin : end)
#define FPU_MUL_S(a,b) ((a)*(b))
#define FPU_ADD_S(a,b) ((a)+(b))
bool check(int n, int begin, int end, float distance) {
    struct Context { unsigned pc; float f[32]; } state{};
    auto ctx = &state;
    ctx->f[12] = ctx->f[22] = float(n);
    const bool branch_taken_0x1165b4 = (GPR_U64(ctx, 6) != GPR_U64(ctx, 7));
    if (begin == end || begin == 0 || end != 0) {
        assert(branch_taken_0x1165b4 == (begin != end));
        return true;
    }
    if (n == 1) return !branch_taken_0x1165b4;
    assert(branch_taken_0x1165b4);
    // 0x116644: 0x14e0001a bnez
    ctx->f[1] = (n+1.f)*(n-2.f);
    ctx->f[0] = 0.5f;
    // 0x116670: 0x46000842 mul.s
    ctx->pc = 0x116670u;
    ctx->f[1] = FPU_MUL_S(ctx->f[1], ctx->f[0]);
    // 0x116680: 0x46000b07 neg.s
    float accel = distance * (-1.f / ctx->f[1]);
    // 0x11668c: 0x4600b307 neg.s
    float speed = -n*accel, position = 0;
    for (int i = 0; i < n; ++i) {
        speed += accel;
        position += speed;
        if (!std::isfinite(position) || std::abs(position) > std::abs(distance)*1.0001f)
            return false;
        if (i < n-1 && speed*distance < 0.f) return false;
    }
    return std::abs(position-distance) <= std::abs(distance)*0.0001f;
}
int main() {
    for (int n=1;n<=600;n++)
        for (int a : {0, 1, 100, 255})
            for (int b : {0, 1, 100, 255})
                for (float d : {0.f, 1.f, -1.f, -458.5f, 3298.125f})
                    assert(check(n, a, b, d));
}
"""


def test_refuse_shifted_scene_move():
    with pytest.raises(LauncherError):
        devcam.instrument({devcam._LOOK_VECTOR: _LOOK,
                           devcam._TIMED_MOVE: _FIXTURE.replace("0x116680", "unknown")})


def test_refuse_shifted_scene_camera():
    with pytest.raises(LauncherError):
        devcam.instrument({devcam._LOOK_VECTOR: _LOOK.replace("0x111e38", "unknown"),
                           devcam._TIMED_MOVE: _FIXTURE})


def test_rolled_camera_keeps_interest_in_screen_center():
    sources = {devcam._TIMED_MOVE: _FIXTURE, devcam._LOOK_VECTOR: _LOOK}
    devcam.instrument(sources)
    look = sources[devcam._LOOK_VECTOR]
    assert "ctx->f[12] = 0.0f;\n    ctx->pc = 0x306238u;" in look
    def rot(x, y, a):
        return x*cos(a)-y*sin(a), x*sin(a)+y*cos(a)
    for pitch in (-.38, 0., .5):
        for yaw in (-1.6, -.25, 0., 1.3):
            for roll in (-.5, 0., .75):
                for length in (256., -256.):
                    # Inverse conversion in both position and interest modes.
                    y, z = rot(0., length, -pitch)
                    z, x = rot(z, 0., -yaw)
                    x, y = rot(x, y, 0.)
                    # World-to-view order in CamCalMatrix with the original roll.
                    z, x = rot(z, x, yaw)
                    y, z = rot(y, z, pitch)
                    x, y = rot(x, y, roll)
                    assert (x, y, z) == pytest.approx((0., 0., length))


def test_scene_move_reaches_end_without_reversing(tmp_path):
    root = Path(__file__).resolve().parents[2]
    cxx = next((root / "Tools").glob("llvm-mingw-*/bin/clang++.exe"), None)
    cxx = cxx or shutil.which("clang++") or shutil.which("g++")
    if not cxx:
        pytest.skip("No C++ compiler")
    env = dict(os.environ)
    env["PATH"] = str(Path(cxx).parent) + os.pathsep + env["PATH"]
    sources = {devcam._TIMED_MOVE: _FIXTURE, devcam._LOOK_VECTOR: _LOOK}
    devcam.instrument(sources)
    src, exe = tmp_path / "move.cpp", tmp_path / "move.exe"
    src.write_text("#include <initializer_list>\n" + sources[devcam._TIMED_MOVE], "utf-8")
    subprocess.run([cxx, "-std=c++17", src, "-o", exe], env=env, check=True)
    subprocess.run([exe], env=env, check=True, timeout=10)
