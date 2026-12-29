"""Enable the IPU texture path used by the PAL game's vtIPU_VectorQuantization."""

from .devperf_gs import _once

# PAL 0x23a360 submits PACK after SETVQ, with a FIFO reset in between.
# Input is one RGBA32 macroblock per 64 qwords. The GS consumes 8 qwords
# of PSMT4 indices per block, or 32 qwords in the RGB16 output mode.
# Command fields: https://israpps.github.io/ps2tek/PS2/IPU/Commands.html
_PACK = r"""
    case kCmdPack:
    {
        const unsigned count = m_cmd & 2047u;
        const bool rgb16 = (m_cmd & (1u << 27)) != 0;
        const bool dither = (m_cmd & (1u << 26)) != 0;
        static constexpr int d[16] = {-4,0,-3,1, 2,-2,3,-1, -3,1,-4,0, 3,-1,2,-2};
        for (unsigned block = 0; block < count; ++block)
        {
            uint8_t packed[512];
            for (unsigned i = 0; i < 256; ++i)
            {
                const int bias = dither ? d[(i & 3u) + ((i >> 2) & 12u)] : 0;
                const uint32_t rgba = getBits(32);
                const auto channel = [&](unsigned shift) {
                    return std::clamp(int((rgba >> shift) & 255) + bias, 0, 255) >> 3;
                };
                const int r = channel(24), g = channel(16), b = channel(8);
                const unsigned alpha = rgba & 255;
                if (rgb16)
                {
                    const unsigned pixel = r | (g << 5) | (b << 10) | (alpha == 0x40 ? 0x8000 : 0);
                    packed[2*i] = uint8_t(pixel);
                    packed[2*i+1] = uint8_t(pixel >> 8);
                    continue;
                }

                int distance = 3 * 32 * 32;
                uint8_t index = 0;
                for (int j = 0; j < 16; ++j)
                {
                    const int color = m_vqClut[j];
                    const int dr = r - (color & 31);
                    const int dg = g - ((color >> 5) & 31);
                    const int db = b - ((color >> 10) & 31);
                    const int cost = dr*dr + dg*dg + db*db;
                    if (cost < distance)
                    {
                        index = uint8_t(j);
                        distance = cost;
                    }
                }
                if ((i & 1u) == 0)
                    packed[i >> 1] = index;
                else
                    packed[i >> 1] |= uint8_t(index << 4);
            }
            m_output.insert(m_output.end(), packed, packed + (rgb16 ? 512 : 128));
        }
        break;
    }
"""


def ipu(source):
    """Keep SETVQ state on CTRL.RST while retaining normal cold reset semantics."""
    source = _once(
        source,
        "const std::array<uint8_t, 64> intra = m_intraMatrix;",
        "const auto palette = m_vqClut;\n            const std::array<uint8_t, 64> intra = m_intraMatrix;",
    )
    source = _once(
        source,
        "m_nonIntraMatrix = nonIntra;",
        "m_nonIntraMatrix = nonIntra;\n            m_vqClut = palette;",
    )
    return _once(source, "    case kCmdCsc:", _PACK + "    case kCmdCsc:")


def init(source):
    """Use the verified PAL sceIpuInit tables instead of another game's addresses."""
    # 0x3079f4/0x3079fc and 0x307ab4/0x307abc load the two addresses via
    # LUI + ADDIU. Read the tables from the original guest memory at runtime.
    source = _once(source, "IQVAL_BASE = 0x1721e0u", "IQVAL_BASE = 0x3ec4c0u")
    source = _once(source, "VQVAL_BASE = 0x172230u", "VQVAL_BASE = 0x3ec510u")
    # PAL initializes D4 inline, so the upstream callback at 0x126428 would
    # jump into unrelated guest code. The stub already resets the IPU itself.
    source = _once(source, "    constexpr uint32_t SETD4_CHCR_ENTRY = 0x126428u;", "")
    start = source.index("        if (runtime->hasFunction(SETD4_CHCR_ENTRY))")
    end = source.index("        completeIpuInit(rdram, ctx, runtime);", start)
    return source[:start] + source[end:]
