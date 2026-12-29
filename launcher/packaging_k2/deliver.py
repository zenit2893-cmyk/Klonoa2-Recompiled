from pathlib import Path
import os, shutil, subprocess, sys, zipfile, hashlib
import importlib.metadata as meta

HERE=Path(__file__).resolve().parent

def archive(folder,outfile):
    with zipfile.ZipFile(outfile,"w",compression=zipfile.ZIP_DEFLATED,compresslevel=5) as z:
        for path in sorted(folder.rglob("*")):
            if not path.is_file():
                continue
            rel=path.relative_to(folder)
            if (path.is_symlink() or not path.resolve().is_relative_to(folder.resolve())
                or {"launcher-games","output","disc",".git","__pycache__","mc0","mc1","locales"} & set(rel.parts)
                or path.name.lower() in {"ownership.json","kl_blocks.inc","kl_projection.inc","source.tsv",
                                           "sces_503.54","sces_503.54.exe","system.cnf","kl_font4.bin","lab.cmd"}
                or path.suffix.lower() in {".iso",".elf",".ps2",".vob",".mp3",".wav",".pdb",".log",".pyc",".suprx"}
                or (path.suffix.lower()==".bin" and path.name!="font4.bin")):
                raise ValueError(rel)
            z.write(path,rel.as_posix())
    print(outfile, outfile.stat().st_size, flush=True)

def notices(root,dest):
    lic=dest/"licenses"
    lic.mkdir(exist_ok=True)
    for name in ("README.md","THIRD_PARTY.md"):
        shutil.copy2(HERE/name,dest/name)
    shutil.copy2(root/"Tools/parallel-gs/Granite/LICENSE",lic/"Granite.txt")
    shutil.copy2(root/"PS2Recomp/LICENSE",lic/"GPLv3.md")
    for pkg in ("pillow","tomlkit","pyinstaller","shiboken6","pyside6_essentials"):
        for f in meta.files(pkg):
            if ".dist-info/licenses/" in f.as_posix():
                shutil.copyfile(f.locate(),lic/(pkg+"-"+f.name))
    for f in ("LICENSE.txt","tcl/tcl8.6/license.terms","tcl/tk8.6/license.terms"):
        path=Path(sys.base_prefix)/f
        if path.exists():
            shutil.copyfile(path,lic/("python-"+f.replace("/","_")))
    llvm=next((root/"Tools").glob("llvm-mingw-*/LICENSE.TXT"))
    data=llvm.read_text("utf8")
    (lic/"Ninja-Apache-2.0.txt").write_text("Ninja • Copyright The Ninja Authors\n"+data[data.index("Apache License\n"):].split("---- LLVM Exceptions")[0].split("LLVM Exceptions to")[0],"utf8")

def release(portable,build,out):
    out.mkdir(exist_ok=True,parents=True)
    shutil.copytree(build/"dist/Klonoa2",portable,dirs_exist_ok=True)
    notices(HERE.parents[1],portable)
    payload=out/"Klonoa2-Win64.zip"
    archive(portable,payload)
    subprocess.run([sys.executable,"-m","PyInstaller","--noconfirm","--windowed","--onefile","--noupx",
        "--name","Klonoa2-Recomp-Setup","--specpath",build,"--distpath",out,"--workpath",build/"work",
        "--icon",build/"gem.ico","--add-data",str(payload)+os.pathsep+".",
        "--add-data",str(build/"gem.ico")+os.pathsep+".",HERE/"setup.py"],check=True)

def sums(out):
    rows=[]
    for f in sorted(out.iterdir()):
        if f.suffix.lower() in {".zip",".exe"}:
            with f.open("rb") as stream:
                rows.append(f"{hashlib.file_digest(stream,'sha256').hexdigest()}  {f.name}")
    (out/"SHA256SUMS.txt").write_text("\n".join(rows)+"\n","ascii")

if __name__=="__main__":
    release(*(Path(x).resolve() for x in sys.argv[1:]))
    sums(Path(sys.argv[3]))
