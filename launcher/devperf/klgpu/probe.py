"""Verify Vulkan initialization, a GS upload and the host readback without the game."""

import ctypes as c
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main():
    llvm = next((HERE.parents[2] / "Tools").glob("llvm-mingw-*/bin"))
    with os.add_dll_directory(str(llvm)):
        name = "eco.dll" if os.environ.get("KL_ECO") == "1" else "klgpu.dll"
        dll = c.CDLL(str(HERE / "out" / name))
        for symbol in ("kl_start", "kl_reg", "kl_gif", "kl_upload", "kl_frame", "kl_stop"):
            getattr(dll, symbol)
        if not dll.kl_start():
            raise SystemExit("Vulkan GS initialization failed")
        try:
            data = c.create_string_buffer(4 * 1024 * 1024)
            # One complete 8x8 PSMCT32 block at BP=0, BW=1.
            setup = (c.c_uint64 * 4)(1 << 48, 0, (8 << 32) | 8, 0)
            dll.kl_reg.argtypes = [c.c_uint, c.c_uint64]
            for rgba in (bytes((17, 51, 110, 128)), bytes((194, 50, 16, 200))):
                dll.kl_upload(setup, rgba * 64, 256)
                # Rasterize a flat sprite into page 1, independent of the upload.
                sprite = bytes(reversed(rgba))
                for reg, value in (
                    (0x4C, 1 | (1 << 16)),  # FRAME_1, 64 pixels per row
                    (0x4E, 4 | (1 << 32)),  # ZBUF_1, no depth writes
                    (0x40, (63 << 16) | (63 << 48)),  # SCISSOR_1
                    (0x18, 0),  # XYOFFSET_1
                    (0x47, 0),  # TEST_1
                    (0, 6),  # PRIM, sprite
                    (1, int.from_bytes(sprite, "little")),  # RGBAQ
                    (5, 0),  # XYZ2 (0, 0)
                    (5, 128 | (128 << 16)),  # XYZ2 (8, 8) in 12.4
                ):
                    dll.kl_reg(reg, value)
                dll.kl_frame(data)
                if data[:256] != rgba * 64:
                    raise SystemExit("VRAM round trip failed")
                if data[8192:8448] != sprite * 64:
                    raise SystemExit("Sprite rasterization failed")
            print("GS round trip and sprite rasterization OK")
        finally:
            dll.kl_stop()


if __name__ == "__main__":
    main()
