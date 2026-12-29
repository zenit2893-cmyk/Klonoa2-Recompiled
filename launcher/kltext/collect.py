"""Read the user's PAL dialogue pages, without modifying an archive."""

import mmap
import re
import string
import struct
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ALPHA = string.ascii_uppercase + string.ascii_lowercase + "0123456789!?,."
ABC = dict(enumerate(ALPHA))
ABC.update({66: "-", 68: " ", 69: '"', 70: "'"})


def page_key(page):
    key = 14695981039346656037
    for word in page:
        key = ((key ^ (word & 65535)) * 1099511628211) & 0xFFFFFFFFFFFFFFFF
    return key


def decode(buf, off):
    nums = struct.unpack_from("<512h", buf, off)
    i = 0
    out = []
    while i < 510:
        code = nums[i]
        i += 1
        if code in (-1, -2):
            return "".join(out).strip(), nums[: i - 1]
        if code in (-4, -7, -8, -11, -12, -13, -16):
            val = nums[i]
            i += 1
            if code == -8 and val:
                out.append(" ")
            if code == -4 and out:
                out.append(" / ")
        elif code == -3:
            out.append(" ")
        elif code in (-5, -6, -9, -10, -14, -15):
            pass
        elif code >= 0 and code < 180:
            out.append(ABC.get(code, f"<{code}>"))
        else:
            break
    return "", ()


def pages():
    with (
        (ROOT / "PAL/disc/KLDATA1.BIN").open("rb") as f,
        mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm,
    ):
        end = 0
        for match in re.finditer(rb"\xfc\xff.\x00\x44\x00", mm, re.S):
            off = match.start()
            if off < end or off % 2 or off + 1024 > len(mm):
                continue
            line, p = decode(mm, off)
            if line:
                end = off + 2 * (len(p) + 1)
                yield off, p, line


if __name__ == "__main__":
    entries = list(pages())
    print(
        len(entries),
        sum(len(s) for _, _, s in entries),
        len(set(s for _, _, s in entries)),
        Counter(re.findall(r"<\d+>", " ".join(s for _, _, s in entries))),
    )
    base = Path(__file__).parent
    (base / "source.tsv").write_text(
        "".join(f"{i:04d}\t{line}\n" for i, (_, _, line) in enumerate(entries)), "utf8"
    )
    keys = {}
    for i, (_, p, line) in enumerate(entries):
        key = page_key(p)
        if key in keys and keys[key] != p:
            raise ValueError(f"Different pages share key {key}")
        keys[key] = p
    (base / "pagekeys.tsv").write_text(
        "".join(f"{i:04d}\t{page_key(p):016x}\n" for i, (_, p, _) in enumerate(entries)), "utf8"
    )
