"""Rebuild the standalone Vulkan bridge with the workspace toolchain."""

import argparse
import os
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parents[2] / "Tools"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--target", choices=("klgpu", "parallel-gs", "eco"), default="klgpu")
    args = parser.parse_args()
    if args.target == "eco":
        from eco import generate

        (HERE / "build").mkdir(exist_ok=True)
        generate(TOOLS / "parallel-gs/gs/gs_renderer.cpp", HERE / "build/eco_renderer.cpp")
    cmake = next(TOOLS.glob("cmake-*/bin/cmake.exe"))
    llvm = next(TOOLS.glob("llvm-mingw-*/bin/clang++.exe")).parent
    ninja = TOOLS / "Ninja"
    env = dict(os.environ)
    env["PATH"] = os.pathsep.join((str(llvm), str(ninja), str(cmake.parent), env["PATH"]))
    configure = [
        cmake,
        "-S",
        ".",
        "-B",
        "build",
        "-G",
        "Ninja",
        "-DCMAKE_BUILD_TYPE=Release",
        "-DCMAKE_C_COMPILER=clang",
        "-DCMAKE_CXX_COMPILER=clang++",
    ]
    subprocess.run(configure, cwd=HERE, check=True, env=env)
    build = [cmake, "--build", "build", "--target", args.target, "-j", str(args.jobs)]
    subprocess.run(build, cwd=HERE, check=True, env=env)


if __name__ == "__main__":
    main()
