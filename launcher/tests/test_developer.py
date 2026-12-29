import json
from types import SimpleNamespace

import pytest

from ps2launcher.developer import Lab, Monitor, trace_point
from ps2launcher.models import GameProject, LauncherError


@pytest.fixture
def lab(tmp_path):
    out = tmp_path / "output"
    out.mkdir()
    (out / "code.cpp").write_text("// 0x1234: nop\n", encoding="utf-8")
    return Lab(GameProject("TEST_000.00", tmp_path, output_dir=out), None)


def test_patch_roundtrip(lab):
    name = "code.cpp"
    code = lab.read(name)
    changed = trace_point(code, 0x1234)
    assert "[trace] pc=00001234" in changed
    with pytest.raises(LauncherError):
        trace_point(changed, 0x1234)
    with pytest.raises(LauncherError):
        trace_point(code, 0x7777)
    lab.save(name, changed)
    assert lab.src[name] == code
    assert Lab(lab.p, None).read(name) == changed
    lab.undo(name)
    assert lab.read(name) == code
    with pytest.raises(LauncherError):
        lab.save("../code.cpp", changed)


def test_patch_rejects_modified_source(lab, monkeypatch):
    monkeypatch.setattr(lab, "_validate", lambda: None)
    lab.save("code.cpp", "new")
    (lab.src.folder / "code.cpp").write_text("different", encoding="utf-8")
    with pytest.raises(LauncherError, match="изменился"):
        lab.build()


def test_unknown_disc_no_commands(lab):
    assert not lab.pal
    with pytest.raises(LauncherError):
        lab.send(1, 0x0200)
    assert not lab.disc.exists()


def test_recompile_invalidates_dev_exe(lab):
    lab.exe.parent.mkdir(parents=True)
    lab.exe.touch()
    lab.ready.write_text(json.dumps({**lab._identity(), "files": []}), encoding="ascii")
    assert lab.built()
    stamps = lab.p.dir / ".stamps"
    stamps.mkdir()
    (stamps / "recompile.json").write_text("{}", encoding="ascii")
    assert not lab.built()


def test_second_image_same_serial(lab):
    lab.root.mkdir()
    (lab.root / "image.txt").write_text("old", encoding="ascii")
    lab.p.ownership = SimpleNamespace(sha256="new")
    other = Lab(lab.p, None)
    assert other.disc != lab.disc
    assert other.patches != lab.patches
    assert not other.built()


def sample(frame, level="0200"):
    return f"[lab] seq=1 level={level} mode=2 frame={frame} player=1 hp=3 lives=8 x=0 y={frame * 40} z=0 rays=3 blocks=1 hits=0 invalid=0 near=65535"


def test_monitor_zone_reset():
    m = Monitor()
    for i in range(4):
        m.feed(sample(i))
    assert m.alerts and m.rays == 12 and m.blocks == 4
    m.feed(sample(5, "0400"))
    assert not m.alerts and m.rays == 3 and m.falling == 0
    m.feed(sample(6, "0400").replace("invalid=0", "invalid=1"))
    assert m.alerts and m.bad == 1


def test_log_partial_and_malformed(tmp_path):
    log = tmp_path / "test.log"
    log.write_bytes(b"[lab] seq=1 bad\n" + sample(1).encode()[:-4])
    m = Monitor()
    list(m.poll(log))
    assert m.samples == 0
    with log.open("ab") as f:
        f.write(sample(1).encode()[-4:] + b"\r\n")
    assert list(m.poll(log)) == [sample(1)]
    assert m.samples == 1 and not list(m.poll(log))


def test_real_frame_telemetry_and_audio(tmp_path):
    from ps2launcher.devbench import summarize

    log = tmp_path / "test.log"
    log.write_text(
        "\n".join(
            [
                sample(8),
                "[host-audio] peak=12230 frames=96000 queued_ms=121.1",
                "[perf] guest_vps=34.0 host_fps=60.0 audio_underruns=+1 audio_dropped_frames=+2",
                "[frames] changed_fps=11.11 max_gap_ms=210.10",
                "[perf] guest_vps=60.0 host_fps=60.0 audio_underruns=+0 audio_dropped_frames=+0",
                "[frames] changed_fps=56.21 max_gap_ms=35.1",
            ]
        ),
        encoding="utf-8",
    )
    row = summarize(log, 0x0200)
    assert row["periods"] == 1 and row["min_changed_fps"] == 56.21
    assert row["min_guest_vps"] == 60 and row["max_upload_gap_ms"] == 35.1
    assert row["peak"] == 12230 and row["audio_losses"] == 3


def test_vu_pairs_are_guarded_and_deduplicated():
    from ps2launcher.devpairs import specialize

    base = "switch(key){\ncase 2048:\n if(word==0x0000000000000001ull) return nullptr;\n return nullptr;\ndefault:return nullptr;\n}"
    rows = [
        "1 0 1 0 0 0 0 1",
        "1 0 2 0 0 4 0 1",
        "1 1 3 0 1 2 1 0",
        "1 2 4 58000000 0 0 0 0",
        "1 3 5 0 32 0 0 0",
        "bogus",
    ]
    out = specialize(base, rows)
    assert out == specialize(out, rows)
    assert out.count("if(word==") == 3 and out.count("case 2048:") == 1
    assert "case 2049:" in out and "case 2050:" not in out
    assert "0x00000002u,0x00000000u,0,2,0" in out


def test_restart_only_selected_session(lab, monkeypatch):
    lab.pal = True
    calls = []

    class Proc:
        @staticmethod
        def poll():
            return None

        @staticmethod
        def wait(timeout):
            calls.append("closed")

    monkeypatch.setattr(lab, "built", lambda: True)
    monkeypatch.setattr(lab, "start", calls.append)
    monkeypatch.setattr(lab, "send", lambda op, value: calls.append((op, value)))
    with pytest.raises(LauncherError):
        lab.restart(Proc(), 0x0300)
    assert calls == []
    lab.restart(Proc(), 0x0200)
    assert calls == [(4, 0), "closed", 0x0200]


def test_fall_warning_ends_after_landing():
    m = Monitor()
    for i in range(4):
        m.feed(sample(i))
    assert m.alerts
    m.feed(sample(4).replace("y=160", "y=121").replace("hits=0", "hits=2"))
    assert not m.alerts
