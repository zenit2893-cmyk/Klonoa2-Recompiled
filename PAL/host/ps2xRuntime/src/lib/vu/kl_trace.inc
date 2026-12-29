// PAL VU1 projection trace. Only enter with matching code and idle PATH1.
// No store can overlap a kick here. CLIP is read by FCAND, Q by MULq.
// Advance the scalar pipelines before each of those reads.
static constexpr uint64_t projection[]={
#include "kl_projection.inc"
};
auto project=[&]() -> unsigned {
    if(!unit || !klNoFlags || m_state.pc!=0x1d0*8 || m_state.branchPending ||
       m_xgkick.active || dataSize!=16384 || codeSize<0x1e6*8 ||
       budgetEnd-m_cycle<22 || (m_fdiv.valid && m_fdiv.readyCycle>m_cycle+7) ||
       std::memcmp(vuCode+m_state.pc,projection,sizeof(projection)))return 0;
    auto step=[&]<unsigned K>() __attribute__((always_inline)) {
        constexpr uint64_t word=projection[K-0x1d0];
        constexpr uint32_t L=uint32_t(word), U=word>>32, op=L>>25;
        constexpr unsigned D=(L>>21)&15,fs=(L>>11)&31,ft=(L>>16)&31,is=fs&15,it=ft&15;
        if constexpr(kl::arithmetic<U>){
            __m128 prod{};
            auto dst=(U&63)>=60?m_state.acc:m_state.vf[(U>>6)&31];
            kl::store<(U>>21)&15>(dst,kl::norm(kl::math<U>(m_state,prod)));
        }else if constexpr(U!=0x2ff)execUpper(U);
        if constexpr(op==0 || op==1 || op==5){
            constexpr int imm=int((L&2047)^1024)-1024;
            auto p=reinterpret_cast<float*>(vuData+((unsigned(m_state.vi[op==1?it:is]+imm)*16)&16383));
            if constexpr(op==0)kl::store<D>(m_state.vf[ft],_mm_loadu_ps(p));
            if constexpr(op==1)kl::store<D>(p,_mm_loadu_ps(m_state.vf[fs]));
            if constexpr(op==5)kl::store<D>(p,_mm_castsi128_ps(_mm_set1_epi32(uint16_t(m_state.vi[it]))));
        }else if constexpr(K==0x1d1)kl::store<D>(m_state.vf[ft],_mm_loadu_ps(m_state.vf[fs]));
        else if constexpr(K==0x1d3)m_state.vi[1]=int((m_state.clip&(L&0xffffff))!=0);
        else if constexpr(K==0x1d6)m_state.vi[1]=int16_t(m_state.vi[13]);
        else if constexpr(K==0x1da)m_state.vi[it]=int16_t(std::bit_cast<uint32_t>(m_state.vf[fs][(L>>21)&3]));
        else if constexpr(K==0x1de)m_state.vi[1]=int16_t(m_state.vi[is]|m_state.vi[it]);
        else if constexpr(op==8||op==9)m_state.vi[it]=int16_t(m_state.vi[is]+(op==8?1:-1)*int(L&2047));
        else if constexpr(K==0x1e5)execLower(L,vuData,dataSize,gs,memory,U);
        else static_assert(K==0x1d4||K==0x1e4||L==0x8000033c);
    };
    unsigned total=0;
    do{
        auto start=m_cycle;
#define KL_STEP(x) step.template operator()<0x##x>()
        KL_STEP(1d0);KL_STEP(1d1);KL_STEP(1d2);
        m_cycle+=3;commitReadyPipelines();
        KL_STEP(1d3);KL_STEP(1d4);KL_STEP(1d5);
        if(m_state.vi[1]){KL_STEP(1d6);++m_cycle;}
        else m_state.branchTarget=0x1d7*8;
        m_cycle+=3;commitReadyPipelines();
        KL_STEP(1d7);KL_STEP(1d8);KL_STEP(1d9);KL_STEP(1da);
        KL_STEP(1db);KL_STEP(1dc);KL_STEP(1dd);KL_STEP(1de);
        KL_STEP(1df);KL_STEP(1e0);KL_STEP(1e1);KL_STEP(1e2);KL_STEP(1e3);
        m_cycle+=13;commitReadyPipelines();
        KL_STEP(1e4);++m_cycle;KL_STEP(1e5);++m_cycle;
#undef KL_STEP
        total+=unsigned(m_cycle-start);
        m_state.pc=0x1e6*8;
        if(m_state.vi[7]<=0)break;
        m_state.pc=m_state.branchTarget=0x1d0*8;
    }while(budgetEnd-m_cycle>=22 && !m_stopRequested);
    m_viBranchBackupValid=false;
    m_state.cycles=m_cycle;
    m_currentUpperInstruction=0x2ff;
    meter.native+=total;
    return total;
};
