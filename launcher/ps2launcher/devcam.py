"""Keep a PAL scene's focus on target through banked shots and eased stops."""

from .models import LauncherError


_TIMED_MOVE = "sub_00116588_0x116588.cpp"
_LOOK_VECTOR = "sub_00111DA0_0x111da0.cpp"
_BANK_CALL = "    ctx->pc = 0x306238u;"
_BRANCH = "const bool branch_taken_0x1165b4 = (GPR_U64(ctx, 6) != GPR_U64(ctx, 7));"
_STOP = """    ctx->pc = 0x116670u;
    ctx->f[1] = FPU_MUL_S(ctx->f[1], ctx->f[0]);"""


def instrument(sources):
    """Keep the original timing, command stream and final target snap."""
    # CamCalMatrix rotates the view Y, X, Z. The corresponding world-space
    # sightline is Ry(-yaw) Rx(-pitch) Rz(-roll) (0,0,d), where the last
    # factor Rz acts first and leaves (0,0,d) unchanged. hr_pcam_pr2inte
    # instead rotates the already tilted vector about the *world* Z axis.
    # Neutralize this one Z rotation only in the position/target conversion.
    # Preserve the script's roll in RAM, in CamCalMatrix and on transitions.
    look = sources[_LOOK_VECTOR]
    if any(look.count(s) != 1 for s in (
        _BANK_CALL,
        "// 0x111e34: 0xc0c188e ",
        "// 0x111e38: 0xc66c0008 ",
        "0x306238u, 0x111E34u, 0x111E3Cu,",
    )):
        raise LauncherError("Не удалось проверить направление камеры PAL у 0x111E34.")
    code = sources[_TIMED_MOVE]
    required = (
        _BRANCH,
        _STOP,
        "// 0x116644: 0x14e0001a ",
        "// 0x116670: 0x46000842 ",
        "// 0x116680: 0x46000b07 ",
        "// 0x11668c: 0x4600b307 ",
    )
    if any(code.count(s) != 1 for s in required):
        raise LauncherError("Не удалось проверить интерполяцию камеры PAL у 0x116588.")

    # comm_jigen_spd handles position, target, rotation, zoom and scene actors.
    # With nonzero initial weight and zero end weight, each step first adds
    # acceleration to speed, then speed to position. The weights therefore run
    # from n-1 down to zero. PAL divides by (n+1)*(n-2)/2, one short of the
    # sum, so a two-frame move divides by zero and a three-frame move travels
    # 150% before hr_check_time_move snaps back. One tick needs a linear move.
    code = code.replace(
        _BRANCH,
        """const bool branch_taken_0x1165b4 = (GPR_U64(ctx, 6) != GPR_U64(ctx, 7))
            && !(ctx->f[12] == 1.0f && GPR_U64(ctx, 7) == 0);""",
    )
    sources[_LOOK_VECTOR] = look.replace(_BANK_CALL, "    ctx->f[12] = 0.0f;\n" + _BANK_CALL)
    sources[_TIMED_MOVE] = code.replace(
        _STOP,
        _STOP + """
    if (ctx->f[22] >= 2.0f)
        ctx->f[1] = FPU_ADD_S(ctx->f[1], 1.0f);""",
    )
