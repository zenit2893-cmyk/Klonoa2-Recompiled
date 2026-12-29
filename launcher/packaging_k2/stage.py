"""Assemble a clean dependency tree. Never package a working game directory."""
from pathlib import Path
import shutil
import sys

def stage(src, out):
    if out.exists():
        raise FileExistsError(out)
    def copy(rel, target=None):
        dest=out/(target or rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src/rel,dest)
    def tree(rel,*exclude):
        shutil.copytree(src/rel,out/rel,ignore=shutil.ignore_patterns(
            ".git*", "__pycache__", "*.suprx", "*.iso", "*.log", "*.pdb",
            "kl_blocks.inc", "kl_projection.inc", *exclude))
    for module,tool in [('Analyzer','analyzer'), ('Recomp','recomp')]:
        copy(f'build/ps2x{module}/ps2_{tool}.exe')
    tree("PS2Recomp","ps2xStudio","vita","android","ps2xTest")
    tree("PAL/host")
    for folder in ("cmake","src"):
        tree("PAL/raylib/"+folder)
    for name in ("CMakeLists.txt","CMakeOptions.txt","LICENSE","raylib.pc.in","README.md"):
        copy("PAL/raylib/"+name)
    copy("launcher/devperf/klgpu/out/eco.dll","PAL/native/klgpu.dll")
    copy("Tools/Ninja/ninja.exe")
    cm=next((src/'Tools').glob('cmake-*-windows-x86_64')).relative_to(src)
    for name in ("cmake","ctest","cpack"):
        copy(cm/f'bin/{name}.exe')
    for folder in ("Modules","Templates"):
        tree(next((src/cm/'share').glob('cmake-*')).relative_to(src)/folder)
    tree(cm/'doc'/'cmake', "html", "man", "*.qch") if (src/cm/'doc/cmake').is_dir() else None
    llvm=next((src/'Tools').glob('llvm-mingw-*-ucrt-x86_64')).relative_to(src)
    copy(llvm/'LICENSE.TXT')
    for folder in ("bin","lib/clang","include","x86_64-w64-mingw32"):
        tree(llvm/folder,"armv7-*","aarch64-*","arm64ec-*","i686-*","lldb*","liblldb*",
            "libpython*","clang-tidy*","clangd*","*.pyc")
    copy("Tools/parallel-gs/COPYING.LGPLv3","licenses/parallel-gs-LGPLv3.txt")

if __name__=="__main__":
    stage(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())

