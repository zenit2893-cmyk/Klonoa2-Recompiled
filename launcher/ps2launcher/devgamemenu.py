"""Launcher level tiles use the same localised names as the world map."""

from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from .devworld import ITEMS
from .kl_profile import LEVELS, PAL_ID

_ROWS = {
    zone >> 8: index
    for zone, index in zip(LEVELS, (*range(0x56, 0x68), *range(0x50, 0x56)), strict=True)
}
VISIONS = {level: ITEMS[index] for level, index in _ROWS.items()}


@lru_cache(maxsize=2)
def _english(boot, mtime_ns):
    from .devletters import _LATIN
    from .devlocal import read_row

    data = boot.read_bytes()
    if sha256(data).hexdigest() != PAL_ID:
        return {}
    # Negative values encode the initial inset and variable-width spaces.
    return {
        level: "".join(_LATIN[g - 1] if g > 0 else " " for g in read_row(data, row)[1:-1]).strip()
        for level, row in _ROWS.items()
    }


def names(root, lang):
    """Read English tiles from the local PAL disc, sharing zone IDs with F9."""
    from .devlocal import BOOT, LANGUAGES

    if lang in LANGUAGES:
        column = LANGUAGES.index(lang)
        return {level: words[column] for level, words in VISIONS.items()}
    if not root or lang != "en":
        return {}
    boot = Path(root) / "launcher-games" / BOOT / "disc" / BOOT
    try:
        return _english(boot, boot.stat().st_mtime_ns).copy()
    except OSError:
        return {}
