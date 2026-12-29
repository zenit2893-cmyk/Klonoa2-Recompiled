"""Verify installed PAL languages against the original project, read-only."""

from hashlib import sha256
from pathlib import Path

from ps2launcher import devlocal as dl
from ps2launcher.kl_profile import PAL_ID


def unchanged(original, final, count):
    if count < 0:
        raise ValueError("Overlapping PAL text patches")
    while count:
        step = min(count, 1024 * 1024)
        if final.read(step) != original.read(step):
            raise ValueError(f"Unexpected change near {final.tell() - step:#x}")
        count -= step


def verify(project, lang):
    src = project / "disc"
    cache = project / "developer" / "locales" / lang
    original_boot = (src / dl.BOOT).read_bytes()
    if sha256(original_boot).hexdigest() != PAL_ID:
        raise ValueError("Unexpected SCES_503.54")
    modules = dl._generators()
    if (cache / "version").read_text("ascii") != dl._key(src, lang, modules):
        raise ValueError(f"Launch {lang} again to refresh the cache")
    if (cache / dl.BOOT).read_bytes() != dl.patch_boot(original_boot, lang):
        raise ValueError("PAL ELF differs from expected translation")
    changes = sorted(patch for module in modules for patch in module.patches(src, lang))
    with (src / dl.BANK).open("rb") as original, (cache / dl.BANK).open("rb") as final:
        for start, raw in changes:
            unchanged(original, final, start - original.tell())
            if final.read(len(raw)) != raw or original.read(len(raw)) == raw:
                raise ValueError(f"Missing patch at {start:#x}")
        unchanged(original, final, (src / dl.BANK).stat().st_size - original.tell())
        if final.read(1):
            raise ValueError("Unexpected trailing bytes")
    return len(changes)


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[2] / "launcher-games" / "SCES_503.54"
    for language in dl.LANGUAGES:
        print(f"{language} {verify(root, language)} patches verified")
