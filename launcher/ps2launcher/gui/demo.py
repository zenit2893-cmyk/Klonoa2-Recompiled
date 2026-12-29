"""Fully in-memory backend for the offline demo. Does not start processes or write files."""
from __future__ import annotations

import copy
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from ..models import (
    DiscInfo, GameProject, LauncherError, OwnershipRecord, Region,
    StepResult, StepStatus, Toolchain,
)
from .backend import Cancelled, RealBackend, WorkspaceState, project_title

DEMO_STEPS = [
    ("analyze", "Анализ исполняемого файла"),
    ("config", "Создание конфигурации"),
    ("recompile", "Статическая рекомпиляция"),
    ("build", "Сборка нативного приложения"),
    ("learn", "Поиск недостающих точек входа"),
]
DEMO_LOG = Path("demo-session.log")


class DemoProcess:
    """Minimal Popen-like object; the simulated game ends automatically."""
    stdout = None
    stderr = None

    def __init__(self, duration: float = 12.0):
        self.deadline = time.monotonic() + duration
        self.returncode = None
        self.pid = 0

    def poll(self):
        if self.returncode is None and time.monotonic() >= self.deadline:
            self.returncode = 0
        return self.returncode

    def terminate(self):
        if self.returncode is None:
            self.returncode = 0


class DemoBackend(RealBackend):
    demo = True

    def __init__(self, root: Path, speed: float = 1.0):
        super().__init__(root)
        self.speed = speed
        self.lock = threading.RLock()
        self.games: dict[str, GameProject] = {}
        self.logs: dict[str, list[str]] = {}
        self.stop = threading.Event()
        samples = [
            ("DEMO_001.01", "Звёздный курьер", Region.PAL, 2),
            ("DEMO_001.02", "Острова над облаками", Region.NTSC_U, 1),
            ("DEMO_001.03", "Ночной экспресс", Region.NTSC_J, 0),
            ("DEMO_001.04", "Кристальный лабиринт", Region.PAL, 2),
            ("DEMO_001.05", "Мастерская гонок", Region.UNKNOWN, 0),
        ]
        for i, (serial, title, region, level) in enumerate(samples):
            p = self._make(serial, title, region, Path(f"demo-{i + 1}.iso"))
            if level >= 1:
                p.config_toml = p.dir / "config.toml"
                p.output_dir = p.dir / "generated"
            if level >= 2:
                p.build_dir = p.dir / "build"
                p.exe = p.build_dir / "game.exe"
            p.run.gpu = i == 0
            p.run.vu_mode = "strict" if i == 3 else "fast"
            self.games[serial] = p
            self.logs[serial] = [
                "[демо] Подтверждение прав пользователя получено.",
                f"[демо] Образ извлечён: {serial}.",
            ]
            if level >= 1:
                self.logs[serial].append("[демо] Конфигурация создана.")
            if level >= 2:
                self.logs[serial].extend([
                    "[демо] Рекомпиляция завершена.",
                    "[демо] Нативное приложение собрано. Можно запускать игру.",
                ])

    def _make(self, serial, title, region, iso: Path):
        d = self.root / "launcher-games" / serial
        return GameProject(
            serial=serial,
            dir=d,
            disc=DiscInfo(iso_path=iso, serial=serial, region=region,
                          boot_elf=d / "disc" / serial, files_dir=d / "disc", title=title),
            ownership=OwnershipRecord(
                iso_path=iso, sha256="0" * 64, size=0, serial=serial,
                confirmed_by_user=True,
                timestamp=datetime.now(timezone.utc).isoformat(),
            ),
        )

    def _wait(self, seconds: float, control=None):
        duration = seconds * self.speed
        end = time.monotonic() + duration
        while True:
            if self.stop.is_set() or (control is not None and control.requested):
                raise Cancelled("Операция отменена.")
            left = end - time.monotonic()
            if left <= 0:
                return
            self.stop.wait(min(left, 0.03))

    def _record(self, serial, progress, step, fraction, message=""):
        if message:
            with self.lock:
                self.logs.setdefault(serial, []).append(message)
                self.logs[serial] = self.logs[serial][-500:]
        progress(step, fraction, message)

    def consent_text(self):
        try:
            return super().consent_text()
        except LauncherError:
            return (
                "Подтвердите, что вы владеете оригинальным диском и правомерно "
                "получили его образ. Образ используется только в личных целях."
            )

    def projects(self):
        with self.lock:
            return copy.deepcopy(list(self.games.values()))

    def get(self, serial):
        with self.lock:
            if serial not in self.games:
                raise LauncherError(f"Игра {serial} не найдена в библиотеке.")
            return copy.deepcopy(self.games[serial])

    def refresh(self):
        self._wait(0.15) if not self.stop.is_set() else None
        t = self.root / "Tools"
        self.toolchain = Toolchain(
            root=self.root,
            ps2recomp_src=self.root / "PS2Recomp",
            ps2_analyzer=t / "ps2_analyzer",
            ps2_recomp=t / "ps2_recomp",
            cmake=t / "cmake",
            ninja=t / "ninja",
            cc=t / "clang",
            cxx=t / "clang++",
            problems=[],
        )
        return WorkspaceState(
            planned_steps=self.planned_steps(),
            root=self.root,
            projects=self.projects(),
            toolchain=self.toolchain,
            known_env={
                "KL_GPU": "Включить или отключить графику на GPU: 1 или 0.",
                "PS2_LOG_LEVEL": "Подробность журнала выполнения.",
                "PS2_VU_MODE": "Режим векторных процессоров.",
            },
        )

    def _attach_demo(self, control):
        from types import SimpleNamespace
        control.attach(SimpleNamespace(cancel_event=threading.Event()))

    def add_game(self, iso, confirmed, progress, control):
        if confirmed is not True:
            raise LauncherError("Необходимо подтвердить право на использование образа.")
        self._attach_demo(control)
        for step, messages in [
            ("ownership", ["Проверка образа…", "Контрольная сумма вычислена."]),
            ("extract", ["Извлечение файлов образа…", "Образ извлечён."]),
        ]:
            for i in range(6):
                self._wait(0.10, control)
                msg = messages[0] if i == 0 else messages[1] if i == 5 else ""
                progress(step, i / 5, msg)
        with self.lock:
            n = 6
            while f"DEMO_001.{n:02d}" in self.games:
                n += 1
            serial = f"DEMO_001.{n:02d}"
            p = self._make(serial, Path(iso).stem, Region.PAL, Path(iso))
            self.games[serial] = p
            self.logs[serial] = [f"[демо] Добавлена демонстрационная игра «{project_title(p)}»."]
            return copy.deepcopy(p)

    def planned_steps(self):
        return [name for name, _ in DEMO_STEPS]

    def prepare(self, serial, progress, control, learn=True, force=False):
        self._attach_demo(control)
        p = self.get(serial)
        results = []
        for step, title in DEMO_STEPS:
            self._wait(0, control)
            if step == "learn" and not learn:
                results.append(StepResult(step, StepStatus.SKIPPED, "Поиск отключён."))
                continue
            if step == "config" and p.config_toml and not force:
                self._record(serial, progress, step, 1.0, f"{title}: уже выполнено.")
                results.append(StepResult(step, StepStatus.OK, "Уже выполнено."))
                continue
            self._record(serial, progress, step, 0.0, f"[демо] {title}…")
            for i in range(1, 9):
                self._wait(0.12, control)
                msg = f"[демо] {title}: {i * 100 // 8}%" if i in (4, 8) else ""
                self._record(serial, progress, step, i / 8, msg)
            with self.lock:
                actual = self.games[serial]
                if step == "config":
                    actual.config_toml = actual.dir / "config.toml"
                elif step == "recompile":
                    actual.output_dir = actual.dir / "generated"
                elif step == "build":
                    actual.build_dir = actual.dir / "build"
                    actual.exe = actual.build_dir / "game.exe"
            results.append(StepResult(step, StepStatus.OK, "Готово."))
        return results

    def play(self, serial):
        p = self.get(serial)
        if not p.exe:
            raise LauncherError("Сначала подготовьте игру.")
        self._wait(0.2)
        with self.lock:
            self.logs[serial].append("[демо] Игра запущена в демонстрационном режиме.")
        return DemoProcess(12.0 * max(self.speed, 0.1))

    def save_run_options(self, serial, options):
        with self.lock:
            if serial not in self.games:
                raise LauncherError(f"Игра {serial} не найдена.")
            self.games[serial].run = copy.deepcopy(options)
            return copy.deepcopy(self.games[serial])

    def remove(self, serial):
        with self.lock:
            return self.games.pop(serial, None) is not None

    def list_logs(self, project, previous):
        return [("demo-session.log", Path(project.serial) / DEMO_LOG)]

    def read_log(self, path):
        with self.lock:
            return chr(10).join(self.logs.get(Path(path).parts[0], []))
