from __future__ import annotations

import io
import os
import struct
from pathlib import Path

import pycdlib
import pytest

from ps2launcher import disc
from ps2launcher.disc import extract_disc, read_system_cnf
from ps2launcher.models import LauncherError, Region

FAKE_ELF = b"\x7fELF" + b"\x01\x01\x01" + bytes(45)
CNF = b"BOOT2 = cdrom0:\\SCES_503.54;1\r\nVER = 1.00\r\nVMODE = PAL\r\n"


def make_iso(path: Path, files=None, dirs=("DATA", "DATA/EMPTY"), **kwargs) -> Path:
    if files is None:
        files = {
            "SYSTEM.CNF": CNF,
            "SCES_503.54": FAKE_ELF,
            "DATA/LEVEL.BIN": b"level data" * 500,
            "DATA/ZERO.BIN": b"",
            "NOEXT": b"no extension",
        }
    iso = pycdlib.PyCdlib()
    iso.new(interchange_level=3, sys_ident="PLAYSTATION", vol_ident="TEST_GAME", **kwargs)
    rr = bool(kwargs.get("rock_ridge"))
    for d in dirs:
        iso.add_directory("/" + d, rr_name=d.rsplit("/", 1)[-1] if rr else None)
    for name, data in files.items():
        ident = "/" + name + (";" + "1" if ";" not in name else "")
        if "." not in name.rsplit("/", 1)[-1] and ";" not in name:
            head, tail = ident.rsplit(";", 1)
            ident = head + ".;" + tail
        iso.add_fp(io.BytesIO(data), len(data), iso_path=ident,
                   rr_name=name.rsplit("/", 1)[-1] if rr else None)
    iso.write(str(path))
    iso.close()
    return path


def both16(n):
    return struct.pack("<H", n) + struct.pack(">H", n)


def both32(n):
    return struct.pack("<I", n) + struct.pack(">I", n)


def dir_record(name: bytes, lba: int, size: int, flags=0) -> bytes:
    length = 33 + len(name)
    length += length % 2
    rec = bytearray(length)
    rec[0] = length
    rec[2:10] = both32(lba)
    rec[10:18] = both32(size)
    rec[25] = flags
    rec[28:32] = both16(1)
    rec[32] = len(name)
    rec[33:33 + len(name)] = name
    return bytes(rec)


def pack_dir(records: list[bytes]) -> bytes:
    out = bytearray()
    for rec in records:
        if len(out) % 2048 + len(rec) > 2048:
            out += bytes(2048 - len(out) % 2048)
        out += rec
    out += bytes((-len(out)) % 2048 or (2048 if not out else 0))
    return bytes(out)


def flat_iso(path: Path, entries: list[tuple[bytes, int, int, int]], extra=()) -> Path:
    """Create a minimal UDF-less image with custom root records (for malformed/sparse cases)."""
    records = [dir_record(b"\x00", 18, 0, 2), dir_record(b"\x01", 18, 0, 2)]
    records += [dir_record(n, lba, size, flags) for n, lba, size, flags in entries]
    root = bytearray(pack_dir(records))
    # Update the self record with the actual directory size.
    root[10:18] = both32(len(root))
    root[len(dir_record(b"\x00", 18, 0, 2)) + 10:
         len(dir_record(b"\x00", 18, 0, 2)) + 18] = both32(len(root))
    pvd = bytearray(2048)
    pvd[0:7] = b"\x01CD001\x01"
    pvd[8:40] = b"PLAYSTATION".ljust(32)
    pvd[40:72] = b"SPARSE_TEST".ljust(32)
    pvd[128:132] = both16(2048)
    rr = dir_record(b"\x00", 18, len(root), 2)
    pvd[156:156 + len(rr)] = rr
    term = bytearray(2048)
    term[0:7] = b"\xffCD001\x01"
    with path.open("wb") as f:
        f.seek(16 * 2048)
        f.write(pvd)
        f.write(term)
        f.seek(18 * 2048)
        f.write(root)
        for lba, data in extra:
            f.seek(lba * 2048)
            f.write(data)
    return path


def cnf_for(boot: str, vmode: str | None = None) -> bytes:
    text = f"BOOT2 = cdrom0:\\{boot};1\nVER = 1.01\n"
    if vmode is not None:
        text += f"VMODE = {vmode}\n"
    return text.encode("ascii")


def test_extract_full_tree_and_metadata(tmp_path):
    root = tmp_path / "ps2 рекомпиляций"
    root.mkdir()
    image = make_iso(root / "игра.iso", dirs=("DATA", "DATA/EMPTY"))
    assert read_system_cnf(image) == {
        "BOOT2": "cdrom0:\\SCES_503.54;1", "VER": "1.00", "VMODE": "PAL"
    }
    events = []
    out = root / "извлечено"
    info = extract_disc(image, out, lambda *a: events.append(a))
    assert info.iso_path == image
    assert info.serial == "SCES_503.54"
    assert info.region == Region.PAL
    assert info.vmode == "PAL"
    assert info.title == "TEST_GAME"
    assert info.files_dir == out / "disc"
    assert info.boot_elf == out / "disc" / "SCES_503.54"
    assert info.boot_elf.read_bytes() == FAKE_ELF
    assert (info.files_dir / "SYSTEM.CNF").read_bytes() == CNF
    assert (info.files_dir / "DATA/LEVEL.BIN").read_bytes() == b"level data" * 500
    assert (info.files_dir / "DATA/ZERO.BIN").read_bytes() == b""
    assert (info.files_dir / "NOEXT").read_bytes() == b"no extension"
    assert (info.files_dir / "DATA/EMPTY").is_dir()
    assert events[0][1] == 0
    assert events[-1][1] == 1
    assert all(e[0] == "disc" and 0 <= e[1] <= 1 for e in events)
    fractions = [e[1] for e in events]
    assert fractions == sorted(fractions)


def test_reextract_skips_identical_and_restores_changed(tmp_path, monkeypatch):
    image = make_iso(tmp_path / "game.iso")
    out = tmp_path / "out"
    info = extract_disc(image, out)
    level = info.files_dir / "DATA/LEVEL.BIN"
    level.write_bytes(b"X" * level.stat().st_size)
    save = info.files_dir / "save.dat"
    save.write_bytes(b"user save")

    written = []
    original = disc._write_file

    def track(img, entry, target, progress):
        written.append(entry.display)
        return original(img, entry, target, progress)

    monkeypatch.setattr(disc, "_write_file", track)
    extract_disc(image, out)
    assert written == ["DATA/LEVEL.BIN"]
    assert level.read_bytes() == b"level data" * 500
    assert save.read_bytes() == b"user save"

    info.boot_elf.unlink()
    written.clear()
    extract_disc(image, out)
    assert written == ["SCES_503.54"]


@pytest.mark.parametrize("serial,vmode,expected", [
    ("SLUS_200.01", "PAL", Region.NTSC_U),
    ("SCUS_971.13", None, Region.NTSC_U),
    ("SLPS_250.01", None, Region.NTSC_J),
    ("SLPM_650.01", None, Region.NTSC_J),
    ("SCPS_150.01", None, Region.NTSC_J),
    ("SLES_500.01", "NTSC", Region.PAL),
    ("SCES_503.54", None, Region.PAL),
    ("HOMEBREW.ELF", "PAL", Region.PAL),
    ("HOMEBREW.ELF", "NTSC", Region.NTSC_U),
    ("HOMEBREW.ELF", "NTSC-J", Region.NTSC_J),
    ("HOMEBREW.ELF", None, Region.UNKNOWN),
])
def test_regions(tmp_path, serial, vmode, expected):
    image = make_iso(tmp_path / "g.iso", {
        "SYSTEM.CNF": cnf_for(serial, vmode), serial: FAKE_ELF
    }, dirs=())
    info = extract_disc(image, tmp_path / "out")
    assert info.serial == serial
    assert info.region == expected


def test_case_insensitive_nested_boot(tmp_path):
    conf = b"\xef\xbb\xbfboot2=CDROM0:/bin/main.elf;1\r\nvmode=NTSC\r\n\x00\x00"
    cnf = conf

    # Root and BIN directory are patched into a hand-built image.
    sub = [
        dir_record(b"\x00", 30, 2048, 2),
        dir_record(b"\x01", 18, 2048, 2),
        dir_record(b"Main.Elf;1", 31, len(FAKE_ELF)),
    ]
    image = flat_iso(tmp_path / "case.iso", [
        (b"bin", 30, 2048, 2),
        (b"system.cnf;1", 20, len(cnf), 0),
    ], extra=[(20, cnf), (30, pack_dir(sub)), (31, FAKE_ELF)])
    info = extract_disc(image, tmp_path / "out")
    assert info.serial == "Main.Elf"
    assert info.boot_elf == tmp_path / "out/disc/bin/Main.Elf"
    assert info.boot_elf.read_bytes() == FAKE_ELF
    assert info.region == Region.NTSC_U


@pytest.mark.parametrize("options", [
    {"joliet": 3},
    {"rock_ridge": "1.09"},
    {"udf": "2.60"},
])
def test_optional_iso_extensions(tmp_path, options):
    image = make_iso(tmp_path / "ext.iso", **options)
    info = extract_disc(image, tmp_path / "out")
    assert info.boot_elf.read_bytes() == FAKE_ELF


@pytest.mark.parametrize("mode", [1, 2])
def test_raw_cd_bin(tmp_path, mode):
    image = make_iso(tmp_path / "cd.iso")
    data = image.read_bytes()
    data += bytes((-len(data)) % 2048)
    raw = bytearray()
    for off in range(0, len(data), 2048):
        sector = bytearray(2352)
        sector[:12] = b"\x00" + b"\xff" * 10 + b"\x00"
        sector[15] = mode
        start = 16 if mode == 1 else 24
        sector[start:start + 2048] = data[off:off + 2048]
        raw += sector
    binary = tmp_path / "cd.bin"
    binary.write_bytes(raw)
    info = extract_disc(binary, tmp_path / "out")
    assert info.boot_elf.read_bytes() == FAKE_ELF
    assert (info.files_dir / "DATA/LEVEL.BIN").read_bytes() == b"level data" * 500


def test_multi_extent_file_larger_than_4gb_is_streamed(tmp_path, monkeypatch):
    # Sparse file: logical size exceeds 4 GiB, but most bytes are not physically allocated.
    part = 0xFFFFF800
    start1 = 32
    start2 = start1 + part // 2048
    end = start2 + 1
    image = flat_iso(tmp_path / "large.iso", [
        (b"BIG.BIN;1", start1, part, 0x80),
        (b"BIG.BIN;1", start2, 5, 0),
        (b"SCES_503.54;1", 25, len(FAKE_ELF), 0),
        (b"SYSTEM.CNF;1", 24, len(CNF), 0),
    ], extra=[
        (24, CNF), (25, FAKE_ELF),
        (start1, b"START"),
        (start2, b"TAIL!"),
        (end, b""),
    ])
    with image.open("r+b") as f:
        f.truncate(end * 2048)

    with disc._open(image) as img:
        big = img.lookup(["big.bin"])
        assert big is not None
        assert big.size == part + 5
        assert big.extents[1][0] > 4 * 1024 ** 3
        assert img._read_linear(big.extents[1][0], 5) == b"TAIL!"
        first = next(img.chunks(big))
        assert first[:5] == b"START"
        assert len(first) <= 1024 * 1024

    # Verify extraction of both extents without actually writing 4 GiB during the test:
    # mark the existing destination as matching by simulating comparison only for BIG.BIN.
    out = tmp_path / "out"
    (out / "disc").mkdir(parents=True)
    target = out / "disc/BIG.BIN"
    with target.open("wb") as f:
        f.truncate(part + 5)

    original = disc._identical
    seen = []

    def compare(img, entry, dest, progress):
        if entry.display == "BIG.BIN":
            seen.append(list(entry.extents))
            return True
        return original(img, entry, dest, progress)

    monkeypatch.setattr(disc, "_identical", compare)
    extract_disc(image, out)
    assert len(seen) == 1 and len(seen[0]) == 2
    assert target.stat().st_size == part + 5


def test_multi_extent_extraction_and_bounded_reads(tmp_path, monkeypatch):
    cnf = CNF
    content = b"abcdefghij" * 1000
    image = flat_iso(tmp_path / "multi.iso", [
        (b"BIG.BIN;1", 30, 6000, 0x80),
        (b"BIG.BIN;1", 40, 4000, 0),
        (b"SCES_503.54;1", 25, len(FAKE_ELF), 0),
        (b"SYSTEM.CNF;1", 24, len(cnf), 0),
    ], extra=[(24, cnf), (25, FAKE_ELF), (30, content[:6000]), (40, content[6000:])])
    monkeypatch.setattr(disc, "_CHUNK", 1024)
    original = disc._Image._read_linear

    def bounded(self, pos, size):
        assert size <= 2048
        return original(self, pos, size)

    monkeypatch.setattr(disc._Image, "_read_linear", bounded)
    info = extract_disc(image, tmp_path / "out")
    assert (info.files_dir / "BIG.BIN").read_bytes() == content


@pytest.mark.parametrize("payload,match", [
    (b"", "ISO9660"),
    (b"not a disc" * 5000, "ISO9660"),
    (b"CISO" + bytes(100), "CSO"),
    (b"MComprHD" + bytes(100), "CHD"),
    (b"PK\x03\x04" + bytes(100), "ZIP"),
])
def test_non_iso_errors(tmp_path, payload, match):
    image = tmp_path / "bad.iso"
    image.write_bytes(payload)
    with pytest.raises(LauncherError, match=match):
        extract_disc(image, tmp_path / "out")
    with pytest.raises(LauncherError, match=match):
        read_system_cnf(image)
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("files,match", [
    ({"README.TXT": b"hello"}, "SYSTEM.CNF"),
    ({"PSX.EXE": b"PS-X EXE"}, "PS1"),
    ({"SYSTEM.CNF": b"BOOT = cdrom:\\SLUS_007.26;1\n"}, "PS1"),
    ({"SYSTEM.CNF": b"VER = 1.00\n"}, "BOOT2"),
    ({"SYSTEM.CNF": b"BOOT2 = mass0:\\GAME.ELF\n"}, "SYSTEM.CNF"),
    ({"SYSTEM.CNF": b"BOOT2 = cdrom0:\\..\\GAME.ELF;1\n"}, "SYSTEM.CNF"),
    ({"SYSTEM.CNF": CNF}, "не найден"),
    ({"SYSTEM.CNF": CNF, "SCES_503.54": b"MZ not elf"}, "ELF"),
    ({"SYSTEM.CNF": CNF, "SCES_503.54": b""}, "ELF"),
])
def test_invalid_ps2_discs(tmp_path, files, match):
    image = make_iso(tmp_path / "bad.iso", files, dirs=())
    with pytest.raises(LauncherError, match=match):
        extract_disc(image, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_missing_image(tmp_path):
    with pytest.raises(LauncherError, match="не найден"):
        read_system_cnf(tmp_path / "missing.iso")


@pytest.mark.parametrize("name", [
    b"../ESCAPE.BIN;1", b"..\\ESCAPE;1", b"CON.TXT;1", b"C:evil;1", b"..",
])
def test_unsafe_names_rejected(tmp_path, name):
    image = flat_iso(tmp_path / "unsafe.iso", [
        (b"SCES_503.54;1", 25, len(FAKE_ELF), 0),
        (b"SYSTEM.CNF;1", 24, len(CNF), 0),
        (name, 26, 1, 0),
    ], extra=[(24, CNF), (25, FAKE_ELF), (26, b"x")])
    with pytest.raises(LauncherError):
        extract_disc(image, tmp_path / "out")
    assert not (tmp_path / "ESCAPE.BIN").exists()
    assert not (tmp_path / "out").exists()


def test_truncated_image(tmp_path):
    image = make_iso(tmp_path / "g.iso")
    with disc._open(image) as img:
        entry = img.lookup(["DATA", "LEVEL.BIN"])
        end = entry.extents[0][0] + entry.size
    with image.open("r+b") as f:
        f.truncate(end - 1)
    with pytest.raises(LauncherError, match="повреждён|обрезан"):
        extract_disc(image, tmp_path / "out")


def test_directory_cycle(tmp_path):
    image = flat_iso(tmp_path / "cycle.iso", [
        (b"LOOP", 18, 2048, 2),
        (b"SCES_503.54;1", 25, len(FAKE_ELF), 0),
        (b"SYSTEM.CNF;1", 24, len(CNF), 0),
    ], extra=[(24, CNF), (25, FAKE_ELF)])
    with pytest.raises(LauncherError, match="цикл"):
        extract_disc(image, tmp_path / "out")


def test_callback_cancellation_cleans_temporary_file(tmp_path):
    image = make_iso(tmp_path / "g.iso", {
        "SYSTEM.CNF": CNF, "SCES_503.54": FAKE_ELF,
        "BIG.BIN": b"a" * 10000,
    }, dirs=())

    class Cancelled(OSError):
        pass

    out = tmp_path / "out"

    def cancel(step, fraction, message):
        if out.exists() and any(out.rglob("*.tmp")) and fraction > 0.02:
            raise Cancelled("cancel")

    # Force every progress update to reach the callback.
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(disc, "_CHUNK", 1024)
        original = disc._Progress.emit

        def always(self, fraction, message="", force=True):
            return original(self, fraction, message, True)

        mp.setattr(disc._Progress, "emit", always)
        with pytest.raises(Cancelled):
            extract_disc(image, out, cancel)
    assert not list(out.rglob("*.tmp"))


@pytest.mark.skipif(os.name == "nt", reason="symlink creation may require privileges on Windows")
def test_destination_symlink_is_rejected(tmp_path):
    image = make_iso(tmp_path / "g.iso")
    outside = tmp_path / "outside"
    outside.mkdir()
    out = tmp_path / "out"
    (out / "disc").mkdir(parents=True)
    (out / "disc/DATA").symlink_to(outside, target_is_directory=True)
    with pytest.raises(LauncherError, match="символической"):
        extract_disc(image, out)
    assert list(outside.iterdir()) == []


def test_dont_overwrite_source_image(tmp_path):
    out = tmp_path / "out"
    (out / "disc/DATA").mkdir(parents=True)
    image = make_iso(out / "disc/DATA/LEVEL.BIN")
    before = image.read_bytes()
    with pytest.raises(LauncherError, match="исходный образ"):
        extract_disc(image, out)
    assert image.read_bytes() == before
