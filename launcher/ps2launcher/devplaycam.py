"""Correct the PAL follow camera's release from route-locked height."""

from .models import LauncherError


_FUNCTION = "sub_0018C010_0x18c010.cpp"
_SITE = """    ctx->pc = 0x18c280u;
    ctx->f[1] = FPU_ADD_S(ctx->f[2], ctx->f[1]);"""


def instrument(sources):
    # CamScrLim uses positive screen Y down. After a height-locked route
    # (flg2 & 8), the airborne branch tries to close the excess displacement
    # over several frames. The upper branch adds 8 to a negative displacement.
    # The lower branch must subtract the hero's positive fall limit. Adding it
    # moves the camera away and makes the following flag-clear test unreachable.
    # Keep PAL's thresholds, projections, ground tracking and flag writes.
    code = sources[_FUNCTION]
    if code.count(_SITE) != 1 or any(
        code.count(f"// 0x{pc}: 0x{op} ") != 1
        for pc, op in (
            ("18c264", "c481016c"),  # HERO_WORK.jumpspd_limit
            ("18c280", "46011040"),
            ("18c284", "46000847"),
            ("18c28c", "46010034"),
            ("18c2b0", "ae220080"),  # ViCon.flg2
        )
    ):
        raise LauncherError("Изменился расчёт вертикального слежения PAL у 0x18C280.")
    sources[_FUNCTION] = code.replace(_SITE, _SITE.replace("FPU_ADD_S", "FPU_SUB_S"))
