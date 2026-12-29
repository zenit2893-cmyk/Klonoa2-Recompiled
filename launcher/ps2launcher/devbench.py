"""Run an opt-in series of cold PAL launches via the same Dev backend used by F9."""

import argparse
import csv
import re
import statistics
import time
from datetime import datetime
from pathlib import Path

from .developer import Lab, Monitor
from .gui.backend import RealBackend
from .kl_profile import LEVELS
from .models import LauncherError


def summarize(path, zone):
    monitor = Monitor()
    intervals = []
    sounds = 0
    peak = 0
    frame = 0
    invalid = 0
    errors = 0
    hits = 0
    coords = []
    adapter = output = aspect = filtering = ""
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        monitor.feed(line)
        if "[GPU] Vulkan " in line:
            adapter = line.split("[GPU] Vulkan ", 1)[1].strip()
        if "[video]" in line:
            params = dict(re.findall(r"(output|aspect|filter)=(\S+)", line))
            output, aspect, filtering = (params.get(k, "") for k in ("output", "aspect", "filter"))
        if "[perf]" in line:
            sounds += int(monitor.metrics.get("audio_underruns", 0))
            sounds += int(monitor.metrics.get("audio_dropped_frames", 0))
        if "[frames]" in line:
            intervals.append(dict(monitor.metrics))
        if "[host-audio]" in line and (m := re.search(r"peak=(\d+)", line)):
            peak = max(peak, int(m[1]))
        if "[lab] seq=" in line and monitor.last.get("level") == f"{zone:04x}":
            d = monitor.last
            if d["mode"] == "2" and d["player"] == "1":
                frame = max(frame, int(d["frame"]))
                hits += int(d["hits"])
                invalid += int(d["invalid"])
                if int(d["frame"]) > 5:
                    coords.append(float(d["x"]))
        if any(
            s in line
            for s in (
                "missing-target",
                "MISMATCH",
                "[ERROR]",
                "[VU1 reserved",
                "[dma] path remains blocked",
            )
        ):
            errors += 1
    # The first period includes engine and level loading. Keep its audio counters.
    play = intervals[1:]

    def minimum(key):
        return min((float(s[key]) for s in play if key in s), default=None)

    changes = [float(s["changed_fps"]) for s in play if "changed_fps" in s]
    return dict(
        zone=f"{zone:04X}",
        adapter=adapter,
        output=output,
        aspect=aspect,
        filtering=filtering,
        changed_fps_avg=round(statistics.mean(changes), 3) if changes else None,
        max_frame=frame,
        periods=len(play),
        min_guest_vps=minimum("guest_vps"),
        min_changed_fps=minimum("changed_fps"),
        min_host_fps=minimum("host_fps"),
        max_upload_gap_ms=max(
            (float(s["max_gap_ms"]) for s in play if "max_gap_ms" in s), default=None
        ),
        audio_losses=sounds,
        peak=peak,
        hits=hits,
        invalid=invalid,
        x_span=round(max(coords) - min(coords), 2) if coords else None,
        errors=errors,
        log=path.name,
    )


def main():
    parser = argparse.ArgumentParser(description="Проверка зон Klonoa 2 PAL в режиме разработки")
    parser.add_argument("zones", nargs="*", type=lambda s: int(s, 16))
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--periods", type=int, default=1)
    parser.add_argument("--run", action="store_true", help="Проверить бег и прыжки в 0200")
    parser.add_argument("--device", choices=["auto", "discrete", "integrated"], default="auto")
    parser.add_argument("--height", choices=["720", "1080", "1440", "2160"], default="720")
    parser.add_argument("--filter", choices=["nearest", "linear", "sharp"], default="linear")
    parser.add_argument("--lang", choices=["ru", "uk", "be", "en"], default="ru")
    parser.add_argument("--classic", action="store_true", help="Камера 4:3")
    parser.add_argument("--eco", action="store_true")
    args = parser.parse_args()
    levels = args.zones or LEVELS
    if args.periods < 1 or any(z not in LEVELS for z in levels):
        parser.error("Нужны допустимая зона и положительное число интервалов.")
    b = RealBackend(args.root)
    b.refresh()
    lab = Lab(b.get("SCES_503.54"), b.toolchain)
    if not lab.pal or not lab.built():
        raise LauncherError("Сначала соберите Dev для Klonoa 2 PAL")
    lab.p.run.extra_env.update(
        KL_DEVICE=args.device,
        KL_ECO="1" if args.eco else None,
        KL_HEIGHT=args.height,
        KL_WIDE=None if args.classic else "1",
        KL_FILTER=args.filter,
        KL_LANG=args.lang,
        KL_OUTPUT_CAPTURE=None,
        KL_GPU_PROFILE=None,
        KL_FRAME_PROFILE=None,
        KL_MENU_LOG=None,
        KL_GPU_INDEX=None,
        KL_BORDERLESS=None,
        KL_LAB_RUN="1" if args.run else None,
        KL_LAB_CAPTURE=None,
        KL_PAL_CHECK=None,
        KL_VERIFY=None,
        KL_DEV_SKIN_LOG=None,
        KL_EE_PROFILE=None,
        KL_LAB_SAMPLE=None,
    )
    report = lab.root / "logs" / datetime.now().strftime("zones-%Y%m%d-%H%M%S.csv")
    print(report, flush=True)
    with report.open("x", encoding="utf-8-sig", newline="") as out:
        writer = None
        for zone in levels:
            p = lab.start(zone)
            m = Monitor()
            count = 0
            try:
                limit = time.monotonic() + 10 + 5 * (args.periods + 1)
                while p.poll() is None and time.monotonic() < limit and count <= args.periods:
                    time.sleep(0.04)
                    for line in m.poll(p.log_file):
                        count += int("[frames]" in line)
            finally:
                if p.poll() is None:
                    lab.close_session(p)
            row = summarize(p.log_file, zone)
            row.update(
                eco=args.eco,
                language=args.lang,
                requested_device=args.device,
                complete=row["periods"] >= args.periods,
            )
            row["exit"] = p.returncode
            if writer is None:
                writer = csv.DictWriter(out, fieldnames=row)
                writer.writeheader()
            writer.writerow(row)
            out.flush()
            print(row, flush=True)


if __name__ == "__main__":
    main()
