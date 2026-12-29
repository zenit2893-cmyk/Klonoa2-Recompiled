"""Exercise the actual PAL controller backend with synthetic raylib input."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / "PAL/host/ps2xRuntime"
RAYLIB = ROOT / "PAL/raylib/src"

# Only the hardware queries are simulated. The production backend assembles
# the PS2 packet, including its non-obvious right-before-left byte order.
HARNESS = r"""
#include "runtime/ps2_pad.h"
#include "ps2_host_backend.h"
#include <atomic>
#include <cassert>
#include <cstdio>

std::atomic<bool> klGoRight{false};
static int connected = -1;
static float axes[6]{};
bool IsKeyDown(int) { return false; }
bool IsGamepadAvailable(int pad) { return pad == connected && pad >= 0; }
bool IsGamepadButtonDown(int pad, int) { assert(IsGamepadAvailable(pad)); return false; }
int GetGamepadAxisCount(int pad) { assert(IsGamepadAvailable(pad)); return 6; }
float GetGamepadAxisMovement(int pad, int axis) {
    assert(IsGamepadAvailable(pad) && axis >= 0 && axis < 6);
    return axes[axis];
}

int main() {
    PSPadBackend backend;
    uint8_t bytes[32]{};
    while (std::scanf("%d%f%f%f%f", &connected,
                      &axes[GAMEPAD_AXIS_LEFT_X], &axes[GAMEPAD_AXIS_LEFT_Y],
                      &axes[GAMEPAD_AXIS_RIGHT_X], &axes[GAMEPAD_AXIS_RIGHT_Y]) == 5) {
        assert(backend.readState(0, 0, bytes, sizeof(bytes)));
        assert(bytes[1] == 0x73);
        std::printf("%d %d %d %d %d\n", bytes[6], bytes[7], bytes[4], bytes[5],
                    bytes[2] | (bytes[3] << 8));
    }
}
"""


@pytest.fixture(scope="module")
def read_packets(tmp_path_factory):
    compiler = next((ROOT / "Tools").glob("llvm-mingw-*/bin/clang++.exe"), None)
    if not compiler:
        compiler = shutil.which("clang++") or shutil.which("g++")
    if not compiler or not (RAYLIB / "raylib.h").is_file():
        pytest.skip("Optional C++ compiler and raylib headers required")
    compiler = Path(compiler)
    tmp = tmp_path_factory.mktemp("analog")
    source, exe = tmp / "pad.cpp", tmp / "pad.exe"
    source.write_text(HARNESS, encoding="utf-8")
    env = dict(os.environ)
    env["PATH"] = str(compiler.parent) + os.pathsep + env["PATH"]
    subprocess.run(
        [compiler, "-std=c++17", "-I", RUNTIME / "include", "-I", RAYLIB,
         source, RUNTIME / "src/lib/ps2_pad.cpp", "-o", exe],
        env=env, check=True, timeout=60,
    )

    def sample(*inputs):
        data = "".join(" ".join(map(str, row)) + "\n" for row in inputs)
        run = subprocess.run(
            [exe], input=data, text=True, stdout=subprocess.PIPE, env=env, check=True, timeout=10,
        )
        packets = [tuple(map(int, row.split())) for row in run.stdout.splitlines()]
        assert len(packets) == len(inputs)
        return packets

    return sample


NEUTRAL = (128, 128, 128, 128, 0xFFFF)


def test_rest_and_radial_dead_zone(read_packets):
    rest, drift, edge, diagonal = read_packets(
        (0, 0, 0, 0, 0),
        (0, .09, -.09, -.09, .09),
        (0, -.14, 0, 0, .14),
        (0, .13, -.13, -.13, .13),
    )
    assert rest == drift == edge == NEUTRAL
    # Each component alone would be dead, but the vector exceeds the radius.
    assert diagonal[0] > 128 > diagonal[1]
    assert diagonal[3] > 128 > diagonal[2]


@pytest.mark.parametrize("axis", range(4), ids=["left-x", "left-y", "right-x", "right-y"])
def test_analog_travel(read_packets, axis):
    samples = []
    for magnitude in (-1, -.5, 0, .5, 1):
        values = [0] * 4
        values[axis] = magnitude
        samples.append((0, *values))
    packets = read_packets(*samples)
    assert [row[axis] for row in packets] == [0, 74, 128, 181, 255]
    for row in packets:
        assert all(row[i] == 128 for i in range(4) if i != axis)
    assert packets[2] == NEUTRAL


def test_simultaneous_sticks_and_disconnect(read_packets):
    absent, both, removed, reconnected = read_packets(
        (-1, 1, 1, 1, 1),
        (0, 0, -1, .5, 0),
        (-1, 0, -1, .5, 0),
        (3, -.5, 0, 0, 1),
    )
    assert absent == removed == NEUTRAL
    assert both[:4] == (128, 0, 181, 128)
    assert reconnected[:4] == (74, 128, 128, 255)


def test_full_diagonals_do_not_wrap(read_packets):
    a, b = read_packets((1, -1, 1, 1, -1), (2, 1, -1, -1, 1))
    assert a[:4] == (0, 255, 255, 0)
    assert b[:4] == (255, 0, 0, 255)
