"""Run from launcher with python -m devcollision.check [--pal]."""

import argparse
import hashlib
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from ps2launcher.devcollision import RAY
from ps2launcher.kl_profile import runtime_header

ROOT = Path(__file__).resolve().parents[2]
DISC = ROOT / "launcher-games" / "SCES_503.54" / "disc"
DECODER = ROOT / "kl2_lv_decomp" / "src" / "nakano"


def prepare_pal(directory: Path):
    # The local HLZ decoder assumes a valid input buffer. Check the exact
    # European data files used to derive the archive offsets first.
    for name, expected in {
        "HEADPACK.BIN": "70b8a789ac03c129c46f34c3f048caf3469eafab3a677d5445b155b408daf66c",
        "KLDATA1.BIN": "f66d7559d5152b46f1fd15d07b9d3b26f0676df1ec1bcf9ad6cff916ac919ef8",
    }.items():
        with (DISC / name).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError(f"{name} отличается от проверенного образа PAL.")
    # Reuse the local decoder, supplying just the six PS2 typedefs it needs.
    (directory / "nakano.h").write_text(
        "using s32=int; using u32=unsigned; using s64=long long;"
        "using s16=short; using u16=unsigned short; using u8=unsigned char;\n",
        encoding="ascii",
    )


def main():
    parser = argparse.ArgumentParser(description="Проверка пересечений HMP без запуска игры.")
    parser.add_argument("--pal", action="store_true", help="Проверить также все карты PAL.")
    pal = parser.parse_args().pal
    compiler = next((ROOT / "Tools").glob("llvm-mingw-*/bin/clang++.exe"), None)
    if compiler is None:
        compiler = Path(shutil.which("clang++") or shutil.which("g++") or "clang++")
    env = dict(os.environ)
    env["PATH"] = str(compiler.parent) + os.pathsep + env["PATH"]
    with TemporaryDirectory() as temp:
        directory = Path(temp)
        exe = directory / "check.exe"
        (directory / "hmp.hpp").write_text(RAY, encoding="utf-8")
        (directory / "lab.hpp").write_text(runtime_header(), encoding="utf-8")
        args = [compiler, "-O2", "-std=c++17", "-I", directory]
        if pal:
            prepare_pal(directory)
            args += ["-DKL_CHECK_DISC", "-I", DECODER]
        subprocess.run([*args, Path(__file__).with_suffix(".cpp"), "-o", exe], env=env, check=True)
        # Keep all command files inside the disposable test directory.
        subprocess.run([exe], cwd=directory, env=env, check=True, stderr=subprocess.PIPE)
        if pal:
            subprocess.run([exe, "--pal"], cwd=DISC, env=env, check=True)


if __name__ == "__main__":
    main()
