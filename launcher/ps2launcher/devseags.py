"""Run both PAL wave meshes to completion before VIF FLUSH."""

from .devperf_gs import _once


# In 0100 the first 515 of 6320 grid cells are off-camera. At the usual
# 65536-cycle watchdog the next MSCAL replaces the program before its first
# PATH1 kick. Restrict the larger watchdog to these two VU1 entry points.
_BUDGET = r"""
    unsigned meshType = 0;
    if (m_unit == Unit::VU1 && m_state.pc == 0 && maxCycles == 65536u &&
        codeSize >= 480u*8 && dataSize >= 32u*16) {
        uint32_t first = 0;
        std::memcpy(&first, vuCode, sizeof(first));
        if (first == 0x420f005au || first == 0x420f0059u) {
            const unsigned type = first == 0x420f005au ? 1u : 2u;
            uint32_t kick = 0;
            std::memcpy(&kick, vuCode + 8*(type == 1 ? 479 : 432), sizeof(kick));
            if (kick == 0x80004efcu) {
                maxCycles = 4u*1024u*1024u;
                meshType = type;
            }
        }
    }
    // Reference and primary executions receive the same watchdog. Verification
    // must exercise native dispatch even when tracing is requested as well.
    static const bool waveTrace = std::getenv("KL_WAVE_TRACE") != nullptr;
    const unsigned waveKind = (waveTrace && !verify) ? meshType : 0u;
"""

_SUMMARY = r"""
    if (meshType && waveTrace && !klReplay) {
        static thread_local unsigned waveCount = 0;
        if (++waveCount <= 4 || waveCount % 60 == 0 || !programEnded) {
            uint32_t dims[4];
            std::memcpy(dims, vuData + 31*16, sizeof(dims));
            std::fprintf(stderr,
                "[wave] n=%u type=%u size=%u,%u cycles=%llu end=%u\n",
                waveCount, meshType, dims[1], dims[2],
                static_cast<unsigned long long>(m_cycle - startCycle), unsigned(programEnded));
        }
    }
"""


def trace(source):
    """Preserve the emulator's explicit single-step and non-wave budgets."""
    marker = "    const bool compare=verify && !klReplay"
    source = _once(source, marker, _BUDGET + marker)
    source = _once(
        source,
        "        if(fastVU && !klReplay && m_state.pc<16384",
        "        if(fastVU && !waveKind && !klReplay && m_state.pc<16384",
    )
    marker = "    m_state.cycles = m_cycle;\n    if (useVuRounding"
    return _once(source, marker, _SUMMARY + marker)
