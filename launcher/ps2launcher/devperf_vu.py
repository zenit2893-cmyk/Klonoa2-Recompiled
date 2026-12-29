"""Specialize the local PAL VU1 projection trace using the user's own signatures."""

import re
from hashlib import sha256

from .devperf_gs import _once

# The entry point is accepted only with the exact two signatures below. Neither
# microcode words nor the generated game code are stored in the launcher.
_PRELUDE = "cee7fa105444af954ff893329f39b1a8442c547440c7775a798270f1752a5ee1"
_LOOP = "8931b52de74195bf5f2bde7c110a0a0b8f7a4c6f8b5a4d834b379f283a9284ff"
_BEGIN = "0ced4ea733b1f5c594e195add2f21c88aea083f9ec0ece3ddcb777610ced971a"
_RETURN = "adaf428e2111a15463464c94b8d8aac728165997c850f42199dbb3c229486adc"

_ENTRY = r"""
    if (!unit || !klNoFlags || m_state.branchPending || m_xgkick.active ||
        dataSize!=16384 || codeSize < 0x1e9*8) return 0;
    if (m_state.pc == 0x199*8) {
        if (budgetEnd-m_cycle<13 || std::memcmp(vuCode+m_state.pc,beginStrip,sizeof(beginStrip))) return 0;
        // XTOP, set up input and output cursors, copy the two GIF header
        // qwords, load XYZ of the offset and set I. No Q/CLIP consumers here.
        auto ptr=[&](unsigned qword) {
            return reinterpret_cast<float*>(vuData+((qword&1023u)*16));
        };
        auto top=m_state.top & 1023u;
        auto first=top+0xde;
        m_state.vi[8]=int(top+2);
        m_state.vi[9]=int(top);
        m_state.vi[10]=int(first+2);
        m_state.vi[11]=int(first);
        auto a=_mm_loadu_ps(ptr(0x397));
        auto b=_mm_loadu_ps(ptr(0x398));
        _mm_storeu_ps(m_state.vf[1],a);
        _mm_storeu_ps(m_state.vf[2],b);
        _mm_storeu_ps(ptr(first),a);
        _mm_storeu_ps(ptr(first+1),b);
        kl::store<14>(m_state.vf[22],_mm_loadu_ps(ptr(0x39b)));
        m_state.i=std::bit_cast<float>(uint32_t(beginStrip[12]));
        m_currentUpperInstruction=uint32_t(beginStrip[12]>>32);
        m_viBranchBackupValid=false;
        m_state.pc=0x1a6*8;
        m_cycle+=13;
        m_state.cycles=m_cycle;
        commitReadyPipelines();
        meter.native+=13;
        return 13;
    }
    if (m_state.pc == 0x1e6*8) {
        if (budgetEnd-m_cycle<2 || std::memcmp(vuCode+m_state.pc,repeatStrip,sizeof(repeatStrip))) return 0;
        // Branch back to the next strip and preserve VI10's delay-slot write.
        auto old=m_state.vi[10];
        m_state.vi[10]=int16_t(old-6);
        recordViWriteForBranch(10,old);
        m_state.pc=m_state.branchTarget=0x1a6*8;
        m_state.branchDelay=0;
        m_currentUpperInstruction=0x2ff;
        m_cycle+=2;
        m_state.cycles=m_cycle;
        commitReadyPipelines();
        meter.native+=2;
        return 2;
    }
    const bool warmup = m_state.pc == 0x1a6*8;
    if ((!warmup && m_state.pc != 0x1d0*8) || budgetEnd-m_cycle < (warmup?42u:22u) ||
        (m_fdiv.valid && m_fdiv.readyCycle > m_cycle+(warmup?21u:6u)))
        return 0;
    if(warmup) {
        if(std::memcmp(vuCode+m_state.pc,prelude,sizeof(prelude))) return 0;
    } else if(std::memcmp(vuCode+m_state.pc,projection,sizeof(projection))) return 0;
"""

_UPPER = r"""
        }else if constexpr(U!=0x2ff) {
            constexpr unsigned S=(U>>11)&31,T=(U>>16)&31,F=(U>>6)&31,M=(U>>21)&15;
            constexpr unsigned opU=kl::opcode<U>;
            auto &vf=m_state.vf;
            if constexpr((U&63)>=60 && (opU==17||opU==18)) {
                // ITOF4/12. The integer conversion uses the VU's rounding mode.
                auto x=_mm_cvtepi32_ps(_mm_castps_si128(_mm_loadu_ps(vf[S])));
                kl::store<M>(vf[T], _mm_mul_ps(x,_mm_set1_ps(opU==17?0.0625f:0.000244140625f)));
            } else if constexpr((U&63)>=60 && opU==21) {
                // FTOI4 with signed saturation, including the +2^31 case.
                auto x=_mm_mul_ps(kl::norm(_mm_loadu_ps(vf[S])),_mm_set1_ps(16.f));
                auto high=_mm_cmpge_ps(x,_mm_set1_ps(2147483648.f));
                auto y=_mm_blendv_ps(_mm_castsi128_ps(_mm_cvttps_epi32(x)),
                                     _mm_castsi128_ps(_mm_set1_epi32(INT32_MAX)),high);
                kl::store<M>(vf[T],y);
            } else if constexpr((U&63)>=60 && opU==31) {
                auto p=_mm_castps_si128(_mm_loadu_ps(vf[S]));
                int w=std::bit_cast<int>(vf[T][3])&INT32_MAX;
                auto limit=_mm_set1_epi32(std::max(0x7fffff,w));
                auto pos=_mm_cmpgt_epi32(p,limit);
                auto neg=_mm_cmpgt_epi32(_mm_xor_si128(p,_mm_set1_epi32(INT32_MIN)),limit);
                auto lo=_mm_unpacklo_epi32(pos,neg),hi=_mm_unpackhi_epi32(pos,neg);
                queueClip(_mm_movemask_ps(_mm_castsi128_ps(lo))|
                          ((_mm_movemask_ps(_mm_castsi128_ps(hi))&3)<<4));
            } else if constexpr((U&63)==16) {
                kl::store<M>(vf[F],_mm_max_ps(kl::norm(_mm_loadu_ps(vf[S])),_mm_setzero_ps()));
            } else if constexpr((U&63)==31) {
                kl::store<M>(vf[F],_mm_min_ps(kl::norm(_mm_loadu_ps(vf[S])),kl::norm(_mm_set1_ps(m_state.i))));
            } else static_assert(U==0x2ff);
        }
"""

_LOWER = r"""
        else if constexpr(K==0x1a6) {
            auto ptr=vuData+((unsigned(m_state.vi[9])*16)&16383);
            int16_t n;std::memcpy(&n,ptr,2);m_state.vi[7]=n;
        } else if constexpr(K==0x1aa)m_state.vi[7]=int16_t(m_state.vi[7]&m_state.vi[12]);
        else if constexpr(K==0x1be)kl::store<D>(m_state.vf[ft],_mm_loadu_ps(m_state.vf[fs]));
        else if constexpr(K==0x1bb || K==0x1cf || K==0x1e5) {
            static_assert(L==0x81f103bcu);
            float w=normalizeOperand(m_state.vf[17][3]);
            if (w!=0.0f) queueQ(1.f/w,7,0);
            else execLower(L,vuData,dataSize,gs,memory,U);
        }
        else static_assert(K==0x1ac||K==0x1d4||K==0x1e4||L==0x8000033c);
"""


def _sequence(start, end):
    return "".join(f"step.template operator()<0x{i:x}>();\n" for i in range(start, end))


_SETUP = (
    """
    if(warmup) {
        auto begin=m_cycle;
        // IBEQ at 1ac executes the store in its delay slot on both paths.
"""
    + _sequence(0x1A6, 0x1AE)
    + """
        if(!m_state.vi[7]) {
            m_cycle+=8;
            commitReadyPipelines();
            m_state.pc=m_state.branchTarget=0x1e8*8;
        } else {
"""
    + _sequence(0x1AE, 0x1BB)
    + """
            m_cycle+=21;commitReadyPipelines();
"""
    + _sequence(0x1BB, 0x1BC)
    + """
            ++m_cycle;
"""
    + _sequence(0x1BC, 0x1C2)
    + """
            m_cycle+=6;commitReadyPipelines();
"""
    + _sequence(0x1C2, 0x1CD)
    + """
            // CLIP at 1cd becomes visible four cycles after issue. Do not
            // expose the next strip's flags when the budget ends at 1d0.
            m_cycle+=11;
"""
    + _sequence(0x1CD, 0x1CF)
    + """
            m_cycle+=2;commitReadyPipelines();
"""
    + _sequence(0x1CF, 0x1D0)
    + """
            ++m_cycle;
            m_state.pc=0x1d0*8;
        }
        m_viBranchBackupValid=false;
        m_currentUpperInstruction=0x2ff;
        m_state.cycles=m_cycle;
        meter.native+=m_cycle-begin;
        return unsigned(m_cycle-begin);
    }
"""
)


def specialize(folder):
    trace = (folder / "kl_trace.inc").read_text(encoding="utf-8-sig")
    blocks = (folder / "kl_blocks.inc").read_text(encoding="utf-8-sig")
    loop = (folder / "kl_projection.inc").read_text(encoding="utf-8-sig").strip()
    words = {int(k): w for k, w in re.findall(r"case (\d+):\s*if\(word==(0x[0-9a-f]+ull)", blocks)}
    prefix = ",".join(words.get(2048 + j, "") for j in range(0x1A6, 0x1D0))
    begin = ",".join(words.get(2048 + j, "") for j in range(0x199, 0x1A6))
    back = ",".join(words.get(2048 + j, "") for j in range(0x1E6, 0x1E8))
    if (
        sha256(prefix.encode()).hexdigest() != _PRELUDE
        or sha256(loop.encode()).hexdigest() != _LOOP
        or sha256(begin.encode()).hexdigest() != _BEGIN
        or sha256(back.encode()).hexdigest() != _RETURN
    ):
        return None
    trace = "static constexpr uint64_t prelude[]={" + prefix + "};\n" + trace
    trace = "static constexpr uint64_t beginStrip[]={" + begin + "};\n" + trace
    trace = "static constexpr uint64_t repeatStrip[]={" + back + "};\n" + trace
    guard = trace[trace.index("    if(!unit") : trace.index("    auto step=")]
    trace = _once(trace, guard, _ENTRY)
    trace = _once(
        trace, "word=projection[K-0x1d0];", "word=K<0x1d0 ? prelude[K-0x1a6] : projection[K-0x1d0];"
    )
    trace = _once(trace, "}else if constexpr(U!=0x2ff)execUpper(U);", _UPPER)
    trace = _once(
        trace,
        """else if constexpr(K==0x1e5)execLower(L,vuData,dataSize,gs,memory,U);
        else static_assert(K==0x1d4||K==0x1e4||L==0x8000033c);""",
        _LOWER,
    )
    trace = _once(trace, "    unsigned total=0;", _SETUP + "    unsigned total=0;")
    dispatch = (folder / "kl_dispatch.inc").read_text(encoding="utf-8-sig")
    dispatch = _once(
        dispatch,
        "if(fused && unit && m_state.pc==0x1d0*8)",
        "if(fused && unit && (m_state.pc==0x199*8 || m_state.pc==0x1a6*8 || "
        "m_state.pc==0x1d0*8 || m_state.pc==0x1e6*8))",
    )
    dispatch = _once(dispatch, '#include "kl_trace.inc"', trace)
    return dispatch
