"""Run with the launcher venv from launcher/."""
from pathlib import Path
import subprocess
import sys
import os

def freeze(out):
    out.mkdir(exist_ok=True,parents=True)
    icon=out/'gem.ico'
    src=Path.cwd()
    sys.path.insert(0,str(src))
    from PySide6.QtWidgets import QApplication
    from ps2launcher.gui.lunatea import app_icon
    app=QApplication([])
    if not app_icon().pixmap(128,128).save(str(icon),"ICO"):
        raise RuntimeError("Qt ICO plugin is required")
    cmd=[sys.executable,"-m","PyInstaller","--noconfirm","--windowed","--noupx","--name","Klonoa2",
         "--specpath",out,"--paths",src,"--distpath",out/"dist","--workpath",out/"work",
         "--icon",icon,"--collect-submodules","ps2launcher","--hidden-import","klassets.atlas",
         "--hidden-import","kltext.native","--hidden-import","tomlkit"]
    for entry in ("ps2launcher/devvideo.inc","ps2launcher/pal_vu.json","ps2launcher/overrides.toml",
                  "ps2launcher/gui/lunatea.png","kltext/pagekeys.tsv","kltext/*.lang.tsv",
                  "kltext/font4.bin","kltext/font4.json"):
        cmd += ["--add-data",str(src/entry)+os.pathsep+str(Path(entry).parent)]
    subprocess.run(cmd+[src/"klonoa2.py"],check=True)

if __name__=="__main__":
    freeze(Path(sys.argv[1]).resolve())
