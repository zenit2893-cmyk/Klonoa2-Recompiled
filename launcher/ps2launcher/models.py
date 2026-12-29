"""Shared data contract. All modules import from here. Change only by agreement (owner: pipeline module)."""
from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable, Optional


class Region(str, Enum):
    NTSC_U = "NTSC-U"
    NTSC_J = "NTSC-J"
    PAL = "PAL"
    UNKNOWN = "UNKNOWN"


@dataclass
class DiscInfo:
    iso_path: Path
    serial: str                 # e.g. "SCES_503.54" (boot ELF name from SYSTEM.CNF)
    region: Region
    boot_elf: Path              # extracted ELF on disk
    files_dir: Path             # extracted disc tree (used as runner working dir)
    title: Optional[str] = None
    vmode: Optional[str] = None  # SYSTEM.CNF VMODE


@dataclass
class OwnershipRecord:
    iso_path: Path
    sha256: str
    size: int
    serial: str
    confirmed_by_user: bool     # user confirmed they own the original disc
    timestamp: str              # ISO-8601


@dataclass
class Toolchain:
    root: Path                  # workspace root, e.g. "D:/ps2 рекомпиляций"
    ps2recomp_src: Path         # PS2Recomp checkout (ps2xRuntime, ps2xIOP, ...)
    ps2_analyzer: Path
    ps2_recomp: Path
    cmake: Path
    ninja: Path
    cc: Path                    # clang
    cxx: Path                   # clang++
    env_path_prepend: list[Path] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)  # human-readable, empty == OK


@dataclass
class RunOptions:
    vu_mode: str = "fast"       # "fast" | "strict"
    gpu: bool = False
    perf_log: bool = False
    extra_env: dict[str, str] = field(default_factory=dict)


@dataclass
class GameProject:
    """One game's workspace: <root>/launcher-games/<serial>/"""
    serial: str
    dir: Path
    disc: Optional[DiscInfo] = None
    ownership: Optional[OwnershipRecord] = None
    config_toml: Optional[Path] = None   # ps2_recomp config
    output_dir: Optional[Path] = None    # generated C++
    build_dir: Optional[Path] = None
    exe: Optional[Path] = None
    run: RunOptions = field(default_factory=RunOptions)
    learned_entry_points: list[int] = field(default_factory=list)


class StepStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    OK = "ok"
    FAILED = "failed"
    SKIPPED = "skipped"


@dataclass
class StepResult:
    name: str
    status: StepStatus
    message: str = ""
    log_file: Optional[Path] = None


# progress callback: (step_name, fraction 0..1 or None, log_line or "")
ProgressCb = Callable[[str, Optional[float], str], None]


class LauncherError(Exception):
    """Raise with a clear, user-facing message (Russian or English)."""
