"""PAL host fast paths. Keep the ordinary interpreter and diagnostics available."""

from .devperf_gs import _once

# Only used after devperf_vu matched the full projection signature. The four
# matrix columns are immutable across the strip. Each multiply/add retains
# the intermediate VU saturation, sign and denormal behaviour.
_DOT = r"""
        if constexpr (Eco && (K==0x1dd || K==0x1de || K==0x1e0 || K==0x1e1)) {
            constexpr unsigned c = K==0x1dd?0 : K==0x1de?1 : K==0x1e0?2 : 3;
            static_assert(((U>>11)&31)==28+c && ((U>>16)&31)==20 && ((U>>21)&15)==15);
            static_assert(kl::opcode<U> == (c==0?24:8+c));
            static_assert(c==3 ? ((U>>6)&31)==17 : (U&63)>=60);
            if constexpr(c==0) vertex=kl::norm(_mm_loadu_ps(m_state.vf[20]));
            auto prod=_mm_mul_ps(columns[c],_mm_shuffle_ps(vertex,vertex,c*85));
            // The previous issue already normalized ACC; no intervening
            // instruction writes it. Keep product and addition separate.
            if constexpr(c!=0) prod=_mm_add_ps(_mm_loadu_ps(m_state.acc),prod);
            _mm_storeu_ps(c==3 ? m_state.vf[17] : m_state.acc,kl::norm(prod));
        } else if constexpr(kl::arithmetic<U>){
"""

_ENTRY = """
static const bool klEcoProjection=[] {
    const char* setting=std::getenv("KL_ECO");
    return setting && setting[0]=='1';
}();
auto project=[&]<bool Eco>() -> unsigned {
"""

_PREP = """
    __m128 columns[4],vertex{};
    if constexpr(Eco){
        if(!warmup)for(int c=0;c<4;++c)
            columns[c]=kl::norm(_mm_loadu_ps(m_state.vf[28+c]));
    }
    auto step=[&]<unsigned K>()
"""


def specialize(dispatch):
    """Retain all byte checks, branch delays, Q and CLIP visibility points."""
    dispatch = _once(dispatch, "auto project=[&]() -> unsigned {", _ENTRY)
    dispatch = _once(dispatch, "    auto step=[&]<unsigned K>()", _PREP)
    dispatch = _once(dispatch, "        if constexpr(kl::arithmetic<U>){", _DOT)
    # By cycle six the incoming CLIP and Q have committed. The thirteen
    # instructions up to 1e3 cannot enqueue a new scalar or flag write.
    dispatch = _once(
        dispatch,
        "m_cycle+=13;commitReadyPipelines();\n        KL_STEP(1e4)",
        """m_cycle+=13;
        if(!Eco || m_efu[0].valid || m_efu[1].valid)commitReadyPipelines();
        KL_STEP(1e4)""",
    )
    return _once(
        dispatch,
        "if(auto n=project())return n;",
        "if(auto n=klEcoProjection ? project.template operator()<true>() : "
        "project.template operator()<false>())return n;",
    )


def prepare(runtime, dest, overlays):
    from .developer import atomic

    path = "src/lib/ps2_runtime.cpp"
    source = overlays.get(path, runtime / path).read_text(encoding="utf-8-sig")
    # dispatchGuestBranch: combine hasFunction + lookupFunction for direct
    # and indirect calls. Keep the history, all scheduler checks, and every
    # missing-function policy. Never cache a target across replaceFunction.
    source = _once(
        source,
        "    if (!hasFunction(targetPc))\n    {\n        reportMissingFunction",
        """    uint32_t guestSlot=0u;
    RecompiledFunction targetFn = generatedFunctionTableSlot(targetPc,guestSlot)
        ? g_ps2RecompiledFunctionTable[guestSlot] : nullptr;
    if (!targetFn)
    {
        reportMissingFunction""",
    )
    source = _once(
        source,
        "    RecompiledFunction targetFn = lookupFunction(targetPc);",
        "    pushDispatchPc(targetPc);",
    )
    # Keep F9 interval telemetry. Expensive per-program timing is still
    # available on demand via KL_TIMING=1 in the economy profile.
    timing = "include/kl_timing.h"
    stats = overlays.get(timing, runtime / timing).read_text(encoding="utf-8-sig")
    stats = _once(
        stats,
        "    Clock::time_point start;",
        """    static bool active() {
        static const bool enabled=[] {
            const char* eco=std::getenv("KL_ECO");
            return !eco || *eco!='1' || std::getenv("KL_TIMING")!=nullptr;
        }();
        return enabled;
    }
    Clock::time_point start;""",
    )
    stats = _once(stats, "start(Clock::now())", "start(active()?Clock::now():Clock::time_point{})")
    stats = _once(stats, "~KlTiming(){", "~KlTiming(){\n        if(!active())return;")
    files = {}
    for rel, text in [(path, source), (timing, stats)]:
        out = dest / "eco" / rel
        atomic(out, text.encode("utf-8"))
        files[rel] = out
    return files
