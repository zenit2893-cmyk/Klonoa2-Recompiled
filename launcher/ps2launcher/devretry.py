"""Preserve the PAL direct-entry reserve when the player chooses Retry."""

from .models import LauncherError


_RETRY = "sub_001A7DB0_0x1a7db0.cpp"
_STATE = """namespace ps2lab {
inline unsigned directStage = 0;
inline unsigned retryLives(unsigned level, unsigned saved) {
    if (saved || !directStage || (level >> 8) != directStage) return saved;
    return directStage == 0x12 || directStage == 0x13 ? 1u : 3u;
}
}
"""


def instrument(sources, header):
    # Init_ReTry reloads the profile via kzLoadRemain (0x175D10). Direct entry
    # initializes GameGbl.kloZanki, but skips the profile. Correct just this
    # store, never the saved profile byte or the ordinary death/checkpoint path.
    code = sources[_RETRY]
    call = "// 0x1a7e3c: 0xc05d744 "
    store = "// 0x1a7e4c: 0xac620408 "
    next_pc = "// 0x1a7e50:"
    a, b = code.find(store), code.find(next_pc)
    if not 0 <= code.find(call) < a < b:
        raise LauncherError("Не удалось проверить повтор уровня PAL у 0x1A7E4C.")
    value = "GPR_U32(ctx, 2)"
    at_store = code[a:b]
    if at_store.count(value) != 1 or "0x377FE8u" not in at_store:
        raise LauncherError("Изменилась запись запаса жизней PAL у 0x1A7E4C.")
    read = f"ps2lab::retryLives(FAST_READ32(0x377BE4u), {value})"
    sources[_RETRY] = _STATE + code[:a] + at_store.replace(value, read) + code[b:]

    # A change in the low byte denotes a subarea of the same stage. The
    # reserve ends on a different stage, including the world map and title.
    reset = "if(changed){"
    seed = "if(!read(0x377fe8)){"
    if header.count(reset) != 1 or header.count(seed) != 1:
        raise LauncherError("Изменился обработчик прямого запуска уровня PAL.")
    header = header.replace(reset, reset + "\n        if ((level >> 8) != directStage) directStage = 0;")
    return _STATE + header.replace(seed, seed + "\n            directStage = level >> 8;")
