"""Verify subpixel geometry on the actual Vulkan renderer, without a disc.

Run with the same DLL as the launcher, e.g. python check_scale.py --dll out/eco.dll.
The two right triangles have identical 1x coverage. At 2x and higher their
diagonal edges differ *within* native pixels, which a 1x image resize cannot do.
"""

import argparse
import ctypes as c
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SIDE = 64
FBP = 1
FBW = 1
VRAM_BYTES = 4 << 20


def native_red(vram, x, y):
    """Red channel from a PSMCT32 GS page, in native coordinates."""
    bx, by = (x // 8) % 8, (y // 8) % 4
    block = (bx & 1) + 2 * (by & 1) + 2 * (bx & 2) + 4 * (by & 2) + 4 * (bx & 4)
    pixel = (x & 1) + 2 * (y & 1) + 2 * (x & 6) + 8 * (y & 6)
    page = FBP + FBW * (y // 32) + x // 64
    return vram[8192 * page + 256 * block + 4 * pixel]


def draw(dll, scale, shift, psm):
    def vertex(x, y, z=0):
        dll.kl_reg(5, x | (y << 16) | (z << 32))  # XYZ2, XY in sixteenths

    reg = dll.kl_reg
    reg(0x4C, FBP | (FBW << 16) | (psm << 24))  # FRAME_1
    reg(0x4E, 4 | (1 << 32))  # ZBUF_1, writes disabled
    reg(0x40, ((SIDE - 1) << 16) | ((SIDE - 1) << 48))  # SCISSOR_1
    reg(0x18, 0)  # XYOFFSET_1
    reg(0x47, 0)  # TEST_1
    reg(0, 6)  # PRIM: solid sprite clear
    reg(1, 0x80000000)
    vertex(0, 0)
    vertex(16 * SIDE, 16 * SIDE)
    reg(0, 3)  # PRIM: flat triangle
    reg(1, 0x800000FF)
    corner = 4 * 16
    end = 56 * 16 + shift
    # Equal Z is a HUD special case in paraLLEl-GS and disables supersampling.
    vertex(corner, corner, 100)
    vertex(end, corner, 200)
    vertex(corner, end, 300)

    vram = (c.c_uint8 * VRAM_BYTES)()
    dll.kl_frame(vram)
    if scale == 1:
        return bytes(native_red(vram, x, y) for y in range(SIDE) for x in range(SIDE))

    size = 4 * (scale * SIDE) ** 2
    # Allocate for the maximum even if an incorrect DLL ignores the requested scale.
    output = (c.c_uint8 * (4 * (4 * SIDE) ** 2 + 64))()
    c.memset(output, 0x55, len(output))
    result = dll.kl_scaled(output, FBP, FBW, psm, 0, 0, SIDE, SIDE)
    if result != scale:
        raise RuntimeError(f"kl_scaled returned {result} for {scale}x")
    if bytes(output[size : size + 64]) != b"\x55" * 64:
        raise RuntimeError("kl_scaled wrote beyond the requested rectangle")
    # Nonzero origin and odd dimensions crossing a PSMCT32 page boundary.
    x, y, w, h = 7, 11, 37, 39
    crop = (c.c_uint8 * (4 * (4 * SIDE) ** 2))()
    result = dll.kl_scaled(crop, FBP, FBW, psm, x, y, w, h)
    if result != scale:
        raise RuntimeError(f"crop returned {result} for {scale}x")
    pitch = 4 * w * scale
    for row in range(h * scale):
        begin = 4 * ((y * scale + row) * SIDE + x) * scale
        if crop[row * pitch : (row + 1) * pitch] != output[begin : begin + pitch]:
            raise RuntimeError(f"crop differs at row {row} (PSM={psm}, scale={scale})")
    return bytes(output[:size:4])


def check(dll, scale):
    dll.kl_reg.argtypes = [c.c_uint, c.c_uint64]
    dll.kl_reg.restype = None
    dll.kl_frame.argtypes = [c.c_void_p]
    dll.kl_frame.restype = None
    dll.kl_stop.restype = None
    if scale > 1:
        dll.kl_scaled.argtypes = [c.c_void_p] + [c.c_uint] * 7
        dll.kl_scaled.restype = c.c_int
    if not dll.kl_start():
        raise RuntimeError("Vulkan initialization failed")
    try:
        if hasattr(dll, "kl_scale") and dll.kl_scale() != scale:
            raise RuntimeError(f"requested {scale}x but the renderer selected {dll.kl_scale()}x")
        formats = (0, 1, 2, 10) if scale > 1 else (0,)
        for psm in formats:
            a = draw(dll, scale, 2, psm)
            b = draw(dll, scale, 14, psm)
            verify(scale, psm, a, b)
    finally:
        dll.kl_stop()


def verify(scale, psm, a, b):
    side = SIDE * scale
    for frame in (a, b):
        for y in range(side):
            for x in range(side):
                red = frame[y * side + x]
                if min(x, y) >= 6 * scale and x + y < 57 * scale and red < 245:
                    raise RuntimeError(f"triangle has a hole at {x},{y}: {red}")
                if (min(x, y) < 2 * scale or x + y >= 63 * scale) and red > 10:
                    raise RuntimeError(f"unexpected coverage at {x},{y}: {red}")

    changed = sum(abs(v - w) > 80 for v, w in zip(a, b))
    if scale == 1:
        if a != b:
            raise RuntimeError("1x coverage differs, check triangle coordinates")
    else:
        if changed < 25 * scale:
            raise RuntimeError(f"subpixel motion missing, only {changed} pixels changed")
        # A flat 1x resolve expanded with nearest filtering also fails this check.
        mixed = 0
        for y in range(6, SIDE - 6):
            for x in range(6, SIDE - 6):
                block = [
                    a[(y * scale + j) * side + x * scale + i]
                    for j in range(scale)
                    for i in range(scale)
                ]
                mixed += max(block) - min(block) > 100
        if mixed < 30:
            raise RuntimeError(f"no distinct samples along edge, only {mixed} mixed blocks")
    print(f"{scale}x {side}x{side} PSM={psm}: {changed} pixels changed on subpixel motion, OK")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dll", type=Path, default=HERE / "out" / "eco.dll")
    parser.add_argument("--scale", type=int, choices=range(1, 5))
    args = parser.parse_args()
    if args.scale is None:
        # A new process for each scale avoids cross-run Vulkan and CRT state.
        for scale in range(1, 5):
            subprocess.run(
                [sys.executable, __file__, "--dll", args.dll, "--scale", str(scale)],
                check=True,
                env=dict(os.environ, KL_RENDER_SCALE=str(scale)),
            )
        return
    os.environ["KL_RENDER_SCALE"] = str(args.scale)
    llvm = next((HERE.parents[2] / "Tools").glob("llvm-mingw-*/bin"), None)
    directory = os.add_dll_directory(str(llvm)) if llvm else None
    try:
        check(c.CDLL(str(args.dll.resolve())), args.scale)
    finally:
        if directory is not None:
            directory.close()


if __name__ == "__main__":
    main()
