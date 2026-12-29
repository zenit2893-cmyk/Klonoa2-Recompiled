"""Private per-game developer builds. Never edit generated originals or the checkout."""

import json
import math
import os
import re
import shutil
import time
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import kl_profile
from .build import build_runner
from .models import LauncherError
from .runner import run_game


def atomic(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    if path.is_file() and path.read_bytes() == data:
        return
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(data)
    try:
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


class Sources(dict):
    def __init__(self, folder):
        if folder is None:
            self.folder = None
            super().__init__()
            return
        self.folder = folder.resolve()
        super().__init__(
            (f.name, None) for f in folder.glob("*.cpp") if f.resolve().parent == self.folder
        )

    def __getitem__(self, name):
        if name not in self:
            raise LauncherError(f"Файл отсутствует в output: {name}")
        return (
            super().__getitem__(name)
            if super().__getitem__(name) is not None
            else (self.folder / name).read_text(encoding="utf-8-sig")
        )


def dev_root(p):
    root = Path(p.dir) / "developer"
    image = p.ownership.sha256 if p.ownership else ""
    owner = root / "image.txt"
    if owner.is_file() and owner.read_text(encoding="ascii") != image:
        # A second dump can have the same serial but different assets and code.
        root = root / sha256(image.encode()).hexdigest()[:20]
    return root


def build_identity(p, pal):
    stamp = Path(p.dir) / ".stamps" / "recompile.json"
    generation = sha256(stamp.read_bytes()).hexdigest() if stamp.is_file() else ""
    image = p.ownership.sha256 if p.ownership else ""
    return {
        "pal": pal,
        "image": image,
        "generation": generation,
        "native": pal,
        "profile_version": 11 if pal else 2,
    }


def native_available(p):
    """Cheap check for the library view. Lab.start validates the ELF before launch."""
    if not p or p.serial != "SCES_503.54" or not p.output_dir:
        return False
    try:
        root = dev_root(p)
        meta = json.loads((root / "built.json").read_bytes())
        return (
            isinstance(meta, dict)
            and build_identity(p, True).items() <= meta.items()
            and (root / "bin" / "klgpu.dll").is_file()
            and (root / "bin" / (p.serial + ".exe")).is_file()
        )
    except (OSError, ValueError):
        return False


class Lab:
    def __init__(self, p, tc):
        self.p = p
        self.tc = tc
        self.root = dev_root(p)
        self.image = p.ownership.sha256 if p.ownership else ""
        self.src = Sources(p.output_dir)
        self.pal = kl_profile.supported(p)
        self.exe = self.root / "bin" / (p.serial + ".exe")
        self.disc = self.root / "disc"
        self.patches = self.root / "patches"
        self.ready = self.root / "built.json"

    def patch(self, name):
        if name not in self.src:
            raise LauncherError(f"Неизвестный исходник {name}")
        return self.patches / (name + ".json")

    def read(self, name):
        path = self.patch(name)
        return (
            json.loads(path.read_text(encoding="utf8"))["text"]
            if path.is_file()
            else self.src[name]
        )

    def save(self, name, code):
        path = self.patch(name)
        if code == self.src[name]:
            self.undo(name)
            return
        data = {"sha": sha256(self.src[name].encode()).hexdigest(), "text": code}
        atomic(self.root / "image.txt", self.image.encode("ascii"))
        atomic(path, json.dumps(data, ensure_ascii=False).encode())
        self.ready.unlink(missing_ok=True)

    def undo(self, name):
        self.patch(name).unlink(missing_ok=True)
        self.ready.unlink(missing_ok=True)

    def _validate(self):
        from .pipeline import Pipeline

        pipeline = Pipeline(self.tc.root, self.tc)
        pipeline._validate_project(self.p)
        pipeline._check_ownership(self.p)

    def generate(self, progress=None):
        from .models import StepStatus
        from .pipeline import Pipeline

        results = Pipeline(self.tc.root, self.tc).prepare(
            self.p, progress, learn=False, sources_only=True
        )
        for step in results:
            if step.status == StepStatus.FAILED:
                raise LauncherError(step.message)
        if not results or results[-1].name != "recompile" or not self.p.output_dir:
            raise LauncherError("Генерация исходников не завершена")
        if results[-1].status == StepStatus.OK:
            self.ready.unlink(missing_ok=True)
        self.src = Sources(Path(self.p.output_dir))

    def build(self, progress=None):
        self._validate()
        if not self.p.output_dir or not self.src:
            raise LauncherError("Сначала получите C++ для текущего образа.")
        if self.pal != kl_profile.supported(self.p):
            raise LauncherError("Изменился ELF. Откройте проект заново.")
        atomic(self.root / "image.txt", self.image.encode("ascii"))
        self.ready.unlink(missing_ok=True)
        sources = Sources(self.src.folder)
        for f in self.patches.glob("*.cpp.json"):
            name = f.stem
            patch = json.loads(f.read_text(encoding="utf8"))
            if sha256(sources[name].encode()).hexdigest() != patch["sha"]:
                raise LauncherError(
                    f"После рекомпиляции изменился {name}. Сверьте правку с оригиналом и сохраните заново."
                )
            sources[name] = patch["text"]
        if self.pal:
            from . import (
                devcam,
                devcharacters,
                devcollision,
                devdialogue,
                devfields,
                devhudtext,
                devmotion,
                devperf,
                devplaycam,
                devsea,
                devwide,
            )

            devcollision.instrument(sources)
            kl_profile.instrument(sources)
            devdialogue.instrument(sources)
            devfields.instrument(sources)
            devhudtext.instrument(sources)
            devcam.instrument(sources)
            devplaycam.instrument(sources)
            devsea.instrument(sources)
            devwide.instrument(sources)
            devcharacters.instrument(sources)
            devmotion.instrument(sources)
            devperf.instrument(sources)
        # Keep a fresh, private copy on rollback as well. A link pointing
        # back to an older generated file would look up-to-date to Ninja.
        for f in (self.root / "overlay").glob("*.cpp"):
            if f.name in sources and dict.__getitem__(sources, f.name) is None:
                sources[f.name] = sources[f.name]
        overlays = {}
        for name, value in sources.items():
            if value is not None:
                dest = self.root / "overlay" / name
                atomic(dest, value.encode())
                overlays[name] = dest
        pr = replace(
            self.p,
            dir=self.root,
            build_dir=self.root / "build",
            output_dir=sources.folder,
            exe=None,
        )
        ray = Path(self.tc.root) / "PAL" / "raylib"
        tc = self.tc
        if self.pal:
            from . import devaudio, devecpu, devmeter, devpairs

            runtime = ray.parent / "host" / "ps2xRuntime"
            if (runtime / "src/lib/vu/kl_vu.cpp").is_file():
                dest = self.root / "runtime-overlays"
                mods = devmeter.prepare(runtime, dest)
                mods.update(devaudio.prepare(runtime, dest, mods))
                mods.update(devpairs.prepare(runtime, dest, self.root / "additional.txt"))
                mods.update(devecpu.prepare(runtime, dest, mods))
                tc = devperf.prepare(self.tc, self.root, mods)
        exe = build_runner(
            pr,
            tc,
            progress,
            overlays=overlays,
            raylib_dir=ray if (ray / "CMakeLists.txt").exists() else None,
            runtime_opt="-O1",
            extra_cmake_args=["-DKL_NATIVE=ON"] if self.pal else None,
            jobs=min(10, os.cpu_count() or 2),
            lto=False,
        )
        if self.pal:
            devperf.install(self.tc, exe)
        meta = {**self._identity(), "files": sorted(overlays)}
        atomic(self.ready, json.dumps(meta).encode())
        return exe

    def _identity(self):
        return build_identity(self.p, self.pal)

    def built(self):
        if not self.src or not self.exe.is_file() or not self.ready.is_file():
            return False
        try:
            meta = json.loads(self.ready.read_bytes())
            return isinstance(meta, dict) and self._identity().items() <= meta.items()
        except (OSError, ValueError):
            return False

    def send(self, op, value):
        if not self.pal or not (
            (op == 1 and value in kl_profile.LEVELS)
            or (op == 2 and 1 <= value <= 3)
            or (op == 3 and 0 <= value <= 99)
            or (op == 4 and value == 0)
        ):
            raise LauncherError("Недопустимая команда для профиля игры")
        seq = time.time_ns() % 2147483647 + 1
        atomic(self.disc / "lab.cmd", f"{seq} {op} {value}\n".encode())
        return seq

    def close_session(self, proc):
        """Ask this Dev instance to exit, even if the guest stopped polling commands."""
        import subprocess

        if proc.poll() is None:
            self.send(4, 0)
            try:
                proc.wait(timeout=1.5)
                return
            except subprocess.TimeoutExpired:
                if os.name == "nt":
                    import ctypes
                    from ctypes import wintypes

                    ui = ctypes.windll.user32
                    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

                    @callback
                    def close_window(hwnd, _):
                        pid = wintypes.DWORD()
                        window = wintypes.HWND(hwnd)
                        ui.GetWindowThreadProcessId(window, ctypes.byref(pid))
                        if pid.value == proc.pid and ui.IsWindowVisible(window):
                            ui.PostMessageW(window, 0x10, 0, 0)
                        return True

                    ui.EnumWindows(close_window, 0)
            try:
                proc.wait(timeout=6)
            except subprocess.TimeoutExpired as exc:
                raise LauncherError(
                    "Игра ещё не завершилась. Закройте её окно и запустите Dev."
                ) from exc

    def restart(self, proc, level):
        """Switch stages from a clean VM, leaving a hung game under user control."""
        if not self.pal or level not in kl_profile.LEVELS or not self.built():
            raise LauncherError("Нет готовой сборки для перехода в эту зону.")
        self.close_session(proc)
        return self.start(level)

    def start(self, level=0):
        self._validate()
        if self.pal != kl_profile.supported(self.p):
            raise LauncherError("Изменился ELF. Откройте проект заново.")
        if not self.built():
            raise LauncherError("Сначала соберите отладочную версию")
        d = self.p.disc
        src = Path(d.files_dir).resolve()
        for f in src.rglob("*"):
            rel = f.relative_to(src)
            if (
                rel.parts[0].lower() in {"mc0", "mc1", "lab.cmd"}
                or not f.is_file()
                or not f.resolve().is_relative_to(src)
            ):
                continue
            dst = self.disc / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            if not dst.exists():
                try:
                    os.link(f, dst)
                except OSError:
                    shutil.copy2(f, dst)
        boot = Path(d.boot_elf)
        rel = boot.resolve().relative_to(src) if boot.is_absolute() else boot
        self.disc.joinpath("lab.cmd").unlink(missing_ok=True)
        if self.pal:
            from . import devdialogue, devlocal

            lang = self.p.run.extra_env.get("KL_LANG") or "ru"
            devlocal.install(src, self.disc, lang)
            devdialogue.install(self.disc, lang)
        if level:
            self.send(1, level)
        env = {"PS2X_PERF_LOG": "1"}
        if self.pal:
            env.update(
                KL_GPU="1",
                KL_LANG=lang,
                KL_SYNC_AUDIO=None,
                KL_RAW_MVOL=None,
                KL_LEVEL=None,
                KL_PAL_CHECK=None,
                KL_LAB_START=None,
                KL_STRICT_VU="1" if self.p.run.vu_mode == "strict" else None,
            )
        pr = replace(
            self.p,
            dir=self.root,
            exe=self.exe,
            disc=replace(d, files_dir=self.disc, boot_elf=self.disc / rel),
            run=replace(self.p.run, perf_log=True, extra_env={**env, **self.p.run.extra_env}),
        )
        return run_game(pr, self.tc)


def trace_point(code, address):
    """Add an opt-in, rate-limited log point at a generated instruction."""
    pattern = rf"(?im)^(?P<indent>[ \t]*)// 0x0*{address:x}:"
    match = re.search(pattern, code)
    if not match:
        raise LauncherError("Нет инструкции с таким адресом в открытом файле")
    if f"[trace] pc={address:08x} " in code:
        raise LauncherError("Точка трассировки уже добавлена")
    line = match["indent"] + (
        "{ static unsigned calls=0; if ((++calls % 60)==1) "
        f'std::fprintf(stderr,"[trace] pc={address:08x} calls=%u a0=%08x a1=%08x v0=%08x\\n",'
        "calls,unsigned(GPR_U32(ctx,4)),unsigned(GPR_U32(ctx,5)),unsigned(GPR_U32(ctx,2))); }\n"
    )
    return "#include <cstdio>\n" + code[: match.start()] + line + code[match.start() :]


class Monitor:
    def __init__(self):
        self.offset = 0
        self.partial = b""
        self.last = {}
        self.falling = 0
        self.rays = self.hits = self.bad = self.blocks = 0
        self.alerts = set()
        self.samples = 0
        self.metrics = {}

    def performance(self):
        x = self.metrics
        return (
            f"Игра  {x.get('guest_vps', '—')} Гц     Изменений кадра/с  {x.get('changed_fps', '—')}     "
            f"Звук за 5 с    Опустошения  {x.get('audio_underruns', '—')}    Потери  {x.get('audio_dropped_frames', '—')}"
        )

    def feed(self, line):
        if "[perf]" in line or "[frames]" in line:
            self.metrics.update(
                re.findall(
                    r"(host_fps|guest_vps|changed_fps|max_gap_ms|audio_underruns|audio_dropped_frames)=\+?([\d.]+)",
                    line,
                )
            )
            return
        if "[lab] seq=" not in line:
            return
        d = dict(re.findall(r"(\w+)=([^\s]+)", line.split("[lab] ", 1)[-1]))
        if (
            not set(
                "seq level mode frame player hp lives x y z rays blocks hits invalid near".split()
            )
            <= d.keys()
        ):
            return
        try:
            n, h, b, e = [int(d[k]) for k in ("rays", "hits", "blocks", "invalid")]
            valid = int(d["player"]) and d["mode"] == "2"
            prev = self.last
            if prev.get("level") != d["level"] or int(d["frame"]) < int(prev.get("frame", 0)):
                self.falling = self.rays = self.hits = self.blocks = self.bad = 0
                self.alerts.clear()
                prev = {}
            y = float(d["y"])
            dy = y - float(prev.get("y", y))
            if valid and prev.get("player") == "1" and dy > 35 and n and not h:
                self.falling += 1
            else:
                self.falling = 0
            fall_alert = "Длительное падение без пересечений. Проверьте пол или яму."
            if self.falling >= 3:
                self.alerts.add(fall_alert)
            elif h and abs(dy) < 20:
                self.alerts.discard(fall_alert)
            if e:
                self.alerts.add("Получено некорректное расстояние луча.")
            if valid and any(not math.isfinite(float(d[k])) for k in "xyz"):
                self.alerts.add("Некорректные координаты персонажа.")
            self.rays += n
            self.hits += h
            self.blocks += b
            self.bad += e
            self.samples += 1
            self.last = d
        except (ValueError, KeyError):
            return

    def poll(self, path):
        with Path(path).open("rb") as f:
            f.seek(self.offset)
            data = f.read(512 * 1024)
            self.offset = f.tell()
        lines = (self.partial + data).split(b"\n")
        self.partial = lines.pop()[-4096:]
        for raw in lines:
            line = raw.decode("utf8", "replace").strip()
            self.feed(line)
            if any(
                k in line
                for k in (
                    "[trace]",
                    "[lab]",
                    "[perf]",
                    "[frames]",
                    "[host-audio]",
                    "[GPU]",
                    "missing-target",
                    "[ERROR]",
                    "[budget]",
                )
            ):
                yield line[-350:]
