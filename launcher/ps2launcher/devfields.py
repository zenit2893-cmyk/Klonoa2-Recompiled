"""Progressive scan for the two PAL drawing contexts."""

from .models import LauncherError


def instrument(sources):
    # Both sceGsSetHalfOffset helpers add 8/16 pixel to OFY on alternate
    # fields. The host already displays every field as a whole image. Keep
    # its sampling origin fixed, without changing VBlank or gameplay parity.
    for entry in (0x3021B8, 0x302638):
        name = f"sub_{entry:08X}_0x{entry:x}.cpp"
        code = sources[name]
        pc = entry + 0x6C
        marker = f"// 0x{pc:x}: 0x64420008 "
        add = "    SET_GPR_S64(ctx, 2, (int64_t)GPR_S64(ctx, 2) + (int64_t)(int32_t)8);"
        if marker not in code or code.count(add) != 1 or code.index(add) < code.index(marker):
            raise LauncherError(f"Изменилась настройка полей PAL у 0x{pc:x}")
        guard = """    static const bool interlaced = std::getenv("KL_ORIG_FIELDS") != nullptr;
    if (interlaced || GPR_U64(ctx, 2) != 0x7800 || GPR_U64(ctx, 5) != 0x6c00)
    """
        sources[name] = "#include <cstdlib>\n" + code.replace(add, guard + add)

    # These two paths build the same XYOFFSET directly for character
    # and secondary drawing packets instead of calling the SDK helpers.
    for entry, pc, reg in ((0x2133B8, 0x213408, 3), (0x236048, 0x23679C, 4)):
        name = f"sub_{entry:08X}_0x{entry:x}.cpp"
        code = sources[name]
        marker = f"// 0x{pc:x}: 0x240{reg}7808 "
        load = f"    SET_GPR_S32(ctx, {reg}, (int32_t)ADD32(GPR_U32(ctx, 0), 30728));"
        if marker not in code or code.count(load) != 1 or code.index(load) < code.index(marker):
            raise LauncherError(f"Изменилась сборка XYOFFSET у 0x{pc:x}")
        replacement = f"""    static const bool interlaced = std::getenv("KL_ORIG_FIELDS") != nullptr;
    SET_GPR_S32(ctx, {reg}, interlaced ? 0x7808 : 0x7800);"""
        sources[name] = "#include <cstdlib>\n" + code.replace(load, replacement)
