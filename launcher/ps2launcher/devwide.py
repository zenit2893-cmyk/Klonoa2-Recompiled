"""Horizontal field of view for the PAL world camera and map clipping."""

from .models import LauncherError

_HEADER = r"""
#ifndef KL_PAL_WIDE_PROJECTION
#define KL_PAL_WIDE_PROJECTION
#include <cstdlib>
namespace kl_devwide {
inline bool enabled() {
    static const bool wide = [] {
        const char* value = std::getenv("KL_WIDE");
        return value && value[0]=='1' && value[1]=='\0';
    }();
    return wide;
}
constexpr float xScale = (4.f / 3.f) / (16.f / 9.f);
// The PAL framebuffer is 640 pixels wide, centred on GS coordinate 2048.
// The models use floats, while the sprite packet stores 12.4 fixed point.
inline float hudX(float x) {
    const float edge = x < 2048.f ? 1728.f : 2368.f;
    return edge + (x - edge) * xScale;
}
inline unsigned spriteX(unsigned x, unsigned left) {
    if (!enabled()) return x;
    // Choose the anchor once per quad, including panels spanning screen centre.
    // Using a different edge on each side adds 160 pixels to the quad width.
    const float edge = left < 0x8000u ? 0x6c00 : 0x9400;
    return static_cast<unsigned>(edge + (float(x) - edge) * xScale);
}
}
#endif
"""


def _hud(sources):
    # nkGScreenMatrixXY is used by the hearts, crystal, lives and key.
    # The key panel uses its own layout. Keep the centre of its 3D key fixed
    # on the panel but give it the same pixel aspect as the other models.
    camera = "sub_00192CD0_0x192cd0.cpp"
    code = sources[camera]
    marker = "    // 0x192d64: 0x4610b400"
    if code.count(marker) != 1 or "// 0x192cd4: 0xffbf0150" not in code:
        raise LauncherError("Изменилась камера индикаторов PAL в функции 0x192CD0")
    adjust = """    if (kl_devwide::enabled()) {
        const unsigned caller = READ32(ADD32(GPR_U32(ctx, 29), 0x150));
        if (caller == 0x1949e0) {
            ctx->f[13] *= kl_devwide::xScale;
        } else if (caller == 0x193578 || caller == 0x193754 || caller == 0x193a68) {
            ctx->f[13] *= kl_devwide::xScale;
            ctx->f[15] = kl_devwide::hudX(ctx->f[15]);
        }
    }
"""
    sources[camera] = _HEADER + code.replace(marker, adjust + marker)

    # This local DrawPrimGT4_2 only draws the matching panels and counters.
    # Change X at the four XYZ stores, leaving UV, depth and stride alone.
    sprites = "sub_00192DE0_0x192de0.cpp"
    code = sources[sprites]
    if code.count("// 0x192eec: 0x24ae6c00 ") != 1:
        raise LauncherError("Изменилась левая граница индикаторов PAL у 0x192EEC")
    for pc, reg in ((0x192EF0, 14), (0x193010, 5), (0x193120, 14), (0x193250, 5)):
        store = (
            f"    ctx->pc = 0x{pc:x}u;\n"
            f"    WRITE32(ADD32(GPR_U32(ctx, 2), 0), GPR_U32(ctx, {reg}));"
        )
        if code.count(store) != 1:
            raise LauncherError(f"Изменилась координата спрайта PAL у 0x{pc:x}")
        x = f"GPR_U32(ctx, {reg})"
        code = code.replace(store, store.replace(x, f"kl_devwide::spriteX({x}, GPR_U32(ctx, 14))"))
    sources[sprites] = _HEADER + code


_CLIP_STATUS = r"""
    {
        // hm_vpclip clears VI16, computes max - center and center - min,
        // then reads sticky Z/S after both VSUB.xyz results have retired.
        // PS2_VSUB in this runtime writes the vectors but not those flags.
        static const bool restore = std::getenv("KL_NO_VPCLIP") == nullptr;
        if (restore) {
            const auto flags = [](__m128 v) -> unsigned {
                const int zero = _mm_movemask_ps(_mm_cmpeq_ps(v, _mm_setzero_ps()));
                const int sign = _mm_movemask_ps(v);
                // The fourth lane is stale because both instructions use .xyz.
                return ((zero & 7) ? 1u : 0u) | ((sign & 7) ? 2u : 0u);
            };
            const unsigned upper = flags(ctx->vu0_vf[20]);
            const unsigned lower = flags(ctx->vu0_vf[21]);
            ctx->vu0_status = (ctx->vu0_status & ~3u) | lower | ((upper | lower) << 6);
        }
    }
"""


def _clip_status(sources):
    name = "sub_001017D0_0x1017d0.cpp"
    code = sources[name]
    sequence = (
        "// 0x101828: 0x48c08000",
        "// 0x10182c: 0x4bcd5d2c",
        "// 0x101830: 0x4bcc6d6c",
        "// 0x101854: 0x48428000",
        "    SET_GPR_U32(ctx, 2, ctx->vu0_status);",
        "// 0x101858: 0x304200c0",
    )
    positions = [code.find(marker) for marker in sequence]
    if positions != sorted(positions) or any(code.count(marker) != 1 for marker in sequence):
        raise LauncherError("Изменился тест видимости PAL в функции 0x1017D0")
    read = sequence[4]
    sources[name] = "#include <cstdlib>\n" + code.replace(read, _CLIP_STATUS + read)


def instrument(sources):
    """Run on the launcher's matched SCES_503.54 source set before building."""
    camera = "sub_0018BB88_0x18bb88.cpp"
    clip = "sub_00101628_0x101628.cpp"
    projection = sources[camera]
    culling = sources[clip]

    # CamCalMatrix passes AspectX in f13 to sceVu0ViewScreenMatrix. The
    # resulting GameGbl.vsm is used for world geometry, SFX and reflections.
    # Independent screen-space HUD and wipe projections use other call sites.
    aspect = "    ctx->f[13] = FPU_MOV_S(ctx->f[20]);"
    if projection.count(aspect) != 1 or "0x306680u, 0x18BCDCu" not in projection:
        raise LauncherError("Изменилась проекция камеры PAL в функции 0x18BB88")
    projection = projection.replace(
        aspect, aspect + "\n    if (kl_devwide::enabled()) ctx->f[13] *= kl_devwide::xScale;"
    )

    # h_vp_init also tests map, background and mirror blocks in view space.
    # Widen the horizontal slope and the near-camera guard together. Keep the
    # projector distance untouched so vertical clipping and depth stay exact.
    for pc, register in ((0x101658, 1), (0x1016F4, 0)):
        marker = f"    // 0x{pc:x}:"
        if culling.count(marker) != 1 or f"// 0x{pc - 8:x}: 0x3c0143a0 " not in culling:
            raise LauncherError(f"Изменилась граница видимости PAL у 0x{pc:x}")
        widen = f"    if (kl_devwide::enabled()) ctx->f[{register}] /= kl_devwide::xScale;\n"
        culling = culling.replace(marker, widen + marker)

    sources[camera] = _HEADER + projection
    sources[clip] = _HEADER + culling
    _clip_status(sources)
    _hud(sources)
