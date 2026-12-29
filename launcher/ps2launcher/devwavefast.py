"""Specialize the two PAL wave surface samplers from the player's own ELF."""
from hashlib import sha256
from pathlib import Path
import struct

from .kl_profile import PAL_ID
from .devperf_gs import _once


def programs(elf):
    for first in (0x420F005A, 0x420F0059):
        offset = elf.index(struct.pack("<I", first))
        result = []
        # Every MPG upload contains at most 256 pairs. Omit the next VIF header.
        for n in range(519 if first == 0x420F005A else 472):
            result.append(struct.unpack_from("<Q", elf, offset + 8*(n + n//256))[0])
        yield result


def _words(sequence):
    return ",".join(f"0x{v:016x}ull" for v in sequence)


_SETUP = r"""
    static constexpr uint64_t waveMainA[]={ MAIN_A };
    static constexpr uint64_t waveMainB[]={ MAIN_B };
    static constexpr uint64_t waveSampleCode[]={ SAMPLER };
    // These are busy, read-only portions of the ocean program. Require an
    // exact match, including both calls and all delay slots, after every MPG.
    unsigned waveEntry=0;
    if (fastVU && unit && !waveKind && !klReplay && dataSize==16384 && codeSize>=519*8 &&
        m_state.pc==0 && !std::getenv("KL_WAVE_SLOW")) {
        if(!std::memcmp(vuCode+18*8,waveMainA,sizeof(waveMainA)) &&
           !std::memcmp(vuCode+481*8,waveSampleCode,sizeof(waveSampleCode))) waveEntry=18;
        else if(!std::memcmp(vuCode+17*8,waveMainB,sizeof(waveMainB)) &&
                !std::memcmp(vuCode+434*8,waveSampleCode,sizeof(waveSampleCode))) waveEntry=17;
    }
    auto waveProject=[&](){
        auto& vf=m_state.vf;
        auto& vi=m_state.vi;
        auto load=[&](unsigned qword){
            return _mm_loadu_ps(reinterpret_cast<const float*>(vuData+16*(qword&1023)));
        };
        auto upper=[&]<unsigned K>() __attribute__((always_inline)) {
            constexpr auto word=K<481 ? waveMainA[K-18] : waveSampleCode[K-481];
            constexpr uint32_t U=word>>32;
            constexpr unsigned mask=(U>>21)&15, s=(U>>11)&31, t=(U>>16)&31;
            if constexpr(kl::arithmetic<U>){
                __m128 prod{};
                static_assert((U&63)<60);
                kl::store<mask>(vf[(U>>6)&31],kl::norm(kl::math<U>(m_state,prod)));
            } else if constexpr(kl::opcode<U> ==20) {
                auto x=kl::norm(_mm_loadu_ps(vf[s]));
                auto high=_mm_cmpge_ps(x,_mm_set1_ps(2147483648.f));
                kl::store<mask>(vf[t],_mm_blendv_ps(_mm_castsi128_ps(_mm_cvttps_epi32(x)),
                    _mm_castsi128_ps(_mm_set1_epi32(INT32_MAX)),high));
            } else if constexpr(kl::opcode<U> ==16) {
                kl::store<mask>(vf[t],_mm_cvtepi32_ps(_mm_castps_si128(_mm_loadu_ps(vf[s]))));
            } else static_assert(U==0x2ff);
        };
        auto sample=[&]() __attribute__((always_inline)) {
            // The MTIR paired with ITOF0 reads the old bits of vf17.x.
            SAMPLE_A
            vi[1]=int16_t(std::bit_cast<uint32_t>(vf[17][0]));
            upper.template operator()<505>();
            upper.template operator()<509>();
            _mm_storeu_ps(vf[16],load(unsigned(vi[1]+0x50)));
            SAMPLE_B
        };
        auto skip=[&](uint64_t delta) {
            if(m_xgkick.active) advanceTo(m_cycle+delta);
            else {m_cycle+=delta;commitReadyPipelines();m_state.cycles=m_cycle;}
        };
        if (m_state.pc>=172u*8) {
            // The two vertices of a water cell share this straight-line body.
            // No flags are read until a new FSSET. Leave the final cell to
            // the interpreter so the program's externally visible flags match.
            auto draw=[&]<unsigned K>() __attribute__((always_inline)) {
                constexpr uint32_t L=uint32_t(waveMainA[K-18]);
                constexpr uint32_t U=uint32_t(waveMainA[K-18]>>32);
                constexpr unsigned op=L>>25, m=(L>>21)&15, s=(L>>11)&31,t=(L>>16)&31;
                if constexpr(U!=0x2ff) {
                    if constexpr(kl::arithmetic<U>){
                        __m128 prod{};
                        auto dst=(U&63)>=60?m_state.acc:vf[(U>>6)&31];
                        kl::store<(U>>21)&15>(dst,kl::norm(kl::math<U>(m_state,prod)));
                    } else execUpper(U);
                }
                if constexpr(L==0x8000033c || K==173) {}
                else if constexpr(op==0){
                    kl::store<m>(vf[t],load(unsigned(vi[s&15]+(L&2047))));
                } else if constexpr(op==0x21) vi[15]=K+2;
                else if constexpr(op==0x40 && (L&0x7ffu)==0x37cu){
                    kl::store<m>(vf[t],load(vi[s&15]));
                    vi[s&15]=int16_t(vi[s&15]+1);
                } else if constexpr(op==0x40 && (L&0x7ffu)==0x37du){
                    kl::store<m>(reinterpret_cast<float*>(vuData+16*(vi[t&15]&1023)),_mm_loadu_ps(vf[s]));
                    vi[t&15]=int16_t(vi[t&15]+1);
                } else if constexpr(op==0x40 && (L&0x7ffu)==0x33cu){
                    kl::store<m>(vf[t],_mm_loadu_ps(vf[s]));
                } else execLower(L,vuData,dataSize,gs,memory,U);
            };
            auto start=m_cycle;
            if(m_state.pc==172*8){
                DRAW_INIT
                skip(5);
            }
            DRAW_PAIR
            m_state.pc=415*8;
            m_state.branchTarget=315*8;
            m_currentUpperInstruction=0x2ff;
            m_viBranchBackupValid=false;
            meter.native+=m_cycle-start;
            return;
        }
        // 18..45: compute wave-local XYZ and fetch the transform matrix.
        // No register consumes MAC/status until after the following FSSET.
        // Resume before the transform so its signed clip tests stay intact.
        upper.template operator()<18>(); vi[4]=0x160;
        upper.template operator()<19>(); _mm_storeu_ps(vf[21],load(30));
        kl::store<5>(vf[13],_mm_loadu_ps(vf[25]));
        vi[3]=int16_t(vi[3]-1);
        upper.template operator()<23>();
        upper.template operator()<27>();
        sample();
        SECOND_AXIS
        vi[15]=int(waveEntry+19);
        sample();
        upper.template operator()<37>();
        upper.template operator()<38>();
        for(int i=0;i<4;i++) _mm_storeu_ps(vf[i+1],load(i));
        vi[7]=4;
        upper.template operator()<41>();
        upper.template operator()<42>();
        upper.template operator()<45>();
        // Project into wave-local bounds. FSSET (50) and FCSET (51) retire
        // before any flag read. Preserve DIV's current D/I bits while clearing
        // the sticky bank, then commit exactly the FMACs read by each FSAND.
        skip(104);
        _mm_storeu_ps(vf[14],load(27));
        vi[1]=0;
        auto vertex=kl::norm(_mm_loadu_ps(vf[13]));
        auto transform=[&]<int C>() __attribute__((always_inline)) {
            auto a=kl::norm(_mm_loadu_ps(vf[1+C]));
            auto prod=_mm_mul_ps(a,_mm_shuffle_ps(vertex,vertex,85*C));
            if constexpr(C!=0) prod=_mm_add_ps(_mm_loadu_ps(m_state.acc),prod);
            _mm_storeu_ps(C==1?vf[13]:m_state.acc,kl::norm(prod));
        };
        transform.template operator()<0>();
        transform.template operator()<2>();
        transform.template operator()<3>();
        transform.template operator()<1>();
        auto fmac=[&]<unsigned K>() __attribute__((always_inline)){
            constexpr uint32_t U=uint32_t(waveMainA[K-18]>>32);
            constexpr auto mask=(U>>21)&15;
            __m128 prod{};
            auto result=kl::math<U>(m_state,prod);
            m_currentUpperInstruction=U;
            auto to=vf[(U>>6)&31];
            if(kl::ordinary(result,kl::lanes(mask))){
                unsigned bits=kl::mac(result,mask);
                m_state.mac=bits;
                unsigned status=kl::status(bits);
                m_state.status=(m_state.status&0xff0u)|status|(status<<6);
                kl::store<mask>(to,result);
            } else {
                alignas(16) float out[4]; uint8_t flags[4]{};
                _mm_store_ps(out,result);
                normalizeFmacResult(out, mask, flags);
                unsigned mac=0,status=0;
                for(unsigned j=0;j<4;j++){
                    unsigned x=flags[j];
                    status|=x;
                    mac|=(((x&1)|((x&2)<<3)|((x&4)<<6)|((x&8)<<9))<<(3-j));
                }
                m_state.mac=mac;
                m_state.status=(m_state.status&0xff0u)|status|(status<<6);
                kl::store<mask>(to,_mm_load_ps(out));
            }
        };
        m_state.clip=m_workingClip=0;
        m_state.status &= 0x30u;
        fmac.template operator()<51>();
        fmac.template operator()<53>();
        _mm_storeu_ps(vf[18],load(19));
        _mm_storeu_ps(vf[22],load(20));
        _mm_storeu_ps(vf[23],load(21));
        _mm_storeu_ps(vf[27],load(22));
        vi[1]=int(m_state.status & 4095u);
        fmac.template operator()<56>();
        skip(7);
        float w=normalizeOperand(vf[13][3]);
        if(w!=0.f) queueQ(1.f/w,7,0);
        else execLower(uint32_t(waveMainA[53-18]),vuData,dataSize,gs,memory,uint32_t(waveMainA[53-18]>>32));
        skip(7);
        m_state.branchTarget=(waveEntry+19)*8;
        m_viBranchBackupValid=false;
        if(vi[1]) {
            execUpper(uint32_t(waveMainA[60-18]>>32));
            advanceOneCycle();
            m_state.pc=m_state.branchTarget=(waveEntry+67)*8;
            meter.native+=119;
            return;
        }
        fmac.template operator()<60>();
        fmac.template operator()<64>();
        fmac.template operator()<65>();
        skip(6);
        execUpper(uint32_t(waveMainA[66-18]>>32));
        ++m_cycle;
        if(m_xgkick.active) progressXgkick();
        execUpper(uint32_t(waveMainA[67-18]>>32));
        skip(5);
        vi[1]=int(m_state.status&4095u);
        m_currentUpperInstruction=0x2ff;
        if(vi[1]) m_state.pc=m_state.branchTarget=(waveEntry+67)*8;
        else m_state.pc=(waveEntry+54)*8;
        meter.native+=130;
    };
"""
_DISPATCH = r"""
        if(waveEntry==18 && (m_state.pc==172*8 || m_state.pc==177*8) && !m_state.branchPending &&
           !m_state.ebit && !m_state.haltAfterDelaySlot && budgetEnd-m_cycle>=480 &&
           (m_state.vi[2] || m_state.vi[3]) && !m_xgkick.active) {
            waveProject();
            continue;
        }
        if(waveEntry && m_state.pc==waveEntry*8 && !m_state.branchPending &&
           !m_state.ebit && !m_state.haltAfterDelaySlot && 150<=budgetEnd-m_cycle) {
            waveProject();
            continue;
        }
"""


def _steps(slots):
    return "\n            ".join(f"upper.template operator()<{i}>();" for i in slots)


def specialize(source, folder):
    elf = Path(folder) / "launcher-games/SCES_503.54/disc/SCES_503.54"
    if not elf.is_file():
        elf = Path(folder) / "PAL/SCES_503.54"
    if not elf.is_file():
        return source
    data = elf.read_bytes()
    if sha256(data).hexdigest() != PAL_ID:
        return source
    a, b = programs(data)
    if a[481:519] != b[434:472]:
        return source
    setup = _SETUP.replace("MAIN_A", _words(a[18:416])).replace("MAIN_B", _words(b[17:71]))
    setup = setup.replace("SAMPLER", _words(a[481:519]))
    setup = setup.replace("SAMPLE_A", _steps([481, 482, 485, 489, 493, 497, 501, 502]))
    setup = setup.replace("SAMPLE_B", _steps([513, 514, 518]))
    setup = setup.replace("SECOND_AXIS", _steps([28, 29, 30, 32, 33, 34, 36]))
    def draw_steps(start, end):
        calls = []
        cycles = 0
        for k in range(start, end):
            if k in (225, 233, 242, 255, 342, 350, 359, 372):
                calls.append(f"skip({cycles});")
                cycles = 0
            if a[k] != 0x2ff8000033c:
                calls.append(f"draw.template operator()<{k}>();")
            cycles += 1
            if k in (188, 197, 305, 314):
                calls.append("sample();")
                cycles += 38
        if start != 172:
            calls.append(f"skip({cycles});")
        return "\n            ".join(calls)

    setup = setup.replace("DRAW_INIT", draw_steps(172, 177))
    setup = setup.replace("DRAW_PAIR", draw_steps(177, 415))
    marker = '#include "kl_dispatch.inc"'
    source = _once(source, marker, marker + "\n" + setup)
    marker = "        if(fastVU && !waveKind && !klReplay && m_state.pc<16384"
    return _once(source, marker, _DISPATCH + marker)

