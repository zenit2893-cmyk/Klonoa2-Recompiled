"""Compile additional VU1 pairs observed locally, keeping the runtime byte guards."""

import re
from collections import defaultdict


def specialize(blocks, rows):
    learned = defaultdict(dict)
    for row in rows:
        words = row.split()
        if len(words) != 8 or words[0] != "1":
            continue
        try:
            slot, lower, upper = [int(s, 16) for s in words[1:4]]
            shadow, vi, delay, _ = map(int, words[4:])
        except ValueError:
            continue
        if not (
            0 <= slot < 2048
            and 0 <= lower < 2**32
            and 0 <= upper < 2**32
            and 0 <= shadow < 32
            and 0 <= vi <= 65535
            and delay in (0, 1)
        ):
            continue
        # Branch/D/T/E handling and reserved words stay in the interpreter.
        if upper & 0x58000000 or not (upper or lower):
            continue
        key = slot + 2048
        mask = vi & 0xFFFE
        v = max(0, (mask & -mask).bit_length() - 1)
        if len(learned[key]) < 8:
            learned[key][(lower, upper)] = (shadow, v, delay)

    def actions(key, existing):
        lines = []
        for (lo, hi), (s, v, d) in sorted(learned.pop(key, {}).items()):
            guard = f"if(word==0x{hi:08x}{lo:08x}ull)"
            if guard not in existing:
                lines.append(
                    f" {guard} return +[](Issue &i){{return i.template operator()<0x{lo:08x}u,0x{hi:08x}u,{s},{v},{d}>();}};\n"
                )
        return "".join(lines)

    def add(match):
        return match[0] + actions(int(match[1]), match[0])

    expanded = re.sub(r"case (\d+):\n(?: if\(word==[^\n]*\n)+", add, blocks)
    tail = ""
    for key in sorted(learned):
        tail += f"case {key}:\n" + actions(key, "") + " return nullptr;\n"
    return expanded.replace("default:return nullptr;", tail + "default:return nullptr;")


def prepare(runtime, dest, cache):
    from .developer import atomic

    if not cache.is_file():
        return {}
    rel = "src/lib/vu/kl_blocks.inc"
    blocks = (runtime / rel).read_text(encoding="utf-8-sig")
    with cache.open(encoding="ascii", errors="replace") as stream:
        expanded = specialize(blocks, stream)
    atomic(dest / rel, expanded.encode())
    return {rel: dest / rel}
