"""Self-extracting Windows package. No registry writes or elevation."""
from pathlib import Path
import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile

BASE=Path(__file__).parent
PAYLOAD=BASE/"Klonoa2-Win64.zip"

def extract(dest, report=lambda n: None):
    dest=dest.resolve()
    if dest.exists():
        raise FileExistsError(str(dest))
    dest.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(PAYLOAD) as archive, tempfile.TemporaryDirectory(dir=dest.parent) as temp:
        files=archive.infolist()
        size=sum(entry.file_size for entry in files)
        if shutil.disk_usage(temp).free < size+10000000:
            raise OSError("Insufficient space / Недостаточно места")
        done=0
        for item in files:
            path=(Path(temp)/item.filename).resolve()
            if not path.is_relative_to(Path(temp).resolve()) or ":" in item.filename:
                raise ValueError(item.filename)
            path.parent.mkdir(parents=True,exist_ok=True)
            with archive.open(item) as source, path.open("xb") as target:
                shutil.copyfileobj(source,target,1024*1024)
            done+=item.file_size
            report(done*100//size)
        if not (Path(temp)/"Klonoa2.exe").is_file():
            raise ValueError("Missing Klonoa2.exe")
        Path(temp).rename(dest)

def main():
    if len(sys.argv)==3 and sys.argv[1]=="--extract-to":
        extract(Path(sys.argv[2]))
        return
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    ru=(ctypes.windll.kernel32.GetUserDefaultUILanguage() & 1023) in (25,34,35)
    def tr(a,b):
        return a if ru else b
    window=tk.Tk()
    window.title("Klonoa 2  •  Recomp")
    window.configure(bg="#0b2250",padx=28,pady=26)
    window.resizable(False,False)
    window.iconbitmap(str(BASE/"gem.ico"))
    folder=tk.StringVar(value=str(Path(os.environ["LOCALAPPDATA"])/"K2Recomp"))
    def label(text,size,color):
        tk.Label(window,text=text,bg="#0b2250",fg=color,font=("Segoe UI",size,"bold"),justify="left").pack(anchor="w",pady=4)
    label("KLONOA  2     /     RECOMP",18,"#ffcf48")
    label(tr("Windows x64   •   Для сборки нужен ваш диск PAL в формате ISO.",
             "Windows x64   •   Bring your own PAL disc image (ISO) to build the game."),10,"#edf7ff")
    label(tr("Новая папка для лаунчера","New launcher folder"),10,"#9fcbff")
    row=tk.Frame(window,bg="#0b2250")
    row.pack(fill="x",pady=5)
    field=ttk.Entry(row,textvariable=folder,width=53,font=("Segoe UI",10))
    field.pack(side="left",ipady=4,expand=True,fill="x")
    def choose():
        value=filedialog.askdirectory(parent=window)
        if value:
            folder.set(str(Path(value)/"K2Recomp"))
    browse=ttk.Button(row,text="…",width=4,command=choose)
    browse.pack(side="left",padx=(8,0))
    bar=ttk.Progressbar(window,length=448,mode="determinate")
    bar.pack(fill="x",pady=14)
    def install():
        dest=Path(folder.get().strip()).resolve()
        if dest.exists():
            messagebox.showwarning("Klonoa 2",tr("Эта папка уже существует. Выберите новое имя.",
                                                "This folder already exists. Choose a new name."))
            return
        for obj in (button,browse,field):
            obj.configure(state="disabled")
        window.protocol("WM_DELETE_WINDOW",lambda:None)
        def update(n):
            if n!=bar["value"]:
                bar["value"]=n
                window.update()
        try:
            extract(dest,update)
            env=dict(os.environ,PYINSTALLER_RESET_ENVIRONMENT="1")
            ctypes.windll.kernel32.SetDllDirectoryW(None)
            subprocess.Popen([str(dest/"Klonoa2.exe")],cwd=dest,env=env)
            window.destroy()
        except Exception as exc:
            window.protocol("WM_DELETE_WINDOW",window.destroy)
            for obj in (button,browse,field):
                obj.configure(state="normal")
            messagebox.showerror("Klonoa 2",str(exc))
    button=tk.Button(window,text=tr("Распаковать и запустить","Extract and launch"),command=install,
                     bg="#ffcf48",fg="#0b2250",font=("Segoe UI",12,"bold"),relief="flat",pady=7)
    button.pack(fill="x")
    window.mainloop()

if __name__=="__main__":
    main()
