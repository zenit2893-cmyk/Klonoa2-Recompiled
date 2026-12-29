static const bool fastVU=klQuick && !std::getenv("KL_INTERPRET") && !std::getenv("KL_CAPTURE_VU");
static const bool statsOn=std::getenv("PS2X_PERF_LOG")!=nullptr;
struct Metrics {uint64_t hits,miss,native,slow;};
static thread_local Metrics meters[2]{};
const unsigned unit=m_unit==Unit::VU1;
auto& meter=meters[unit];
auto issue=[&]<uint32_t L,uint32_t U,unsigned S,unsigned V,bool delay>() ->bool {
    constexpr unsigned op=L>>25;
    if constexpr(!(U>>31) && op==64 && L!=0x8000033c) {
        auto &d=pairs[m_state.pc>>3];
        if(!valid[m_state.pc>>3]||d.lower!=L||d.upper!=U){
            d=decodeInstructionPair(vuCode,m_state.pc);
            valid[m_state.pc>>3]=true;
        }
        if(calculatePairReadyCycle(d)>m_cycle) return false;
    }
    const auto zero=_mm_set_ps(1,0,0,0);
    const int old=m_state.vi[V];
    const auto before=_mm_loadu_ps(m_state.vf[S]);
    m_currentUpperInstruction=U;
    if constexpr(kl::arithmetic<U>){
        constexpr unsigned D=(U>>21)&15, opu=kl::opcode<U>;
        constexpr bool sum=(opu>=8&&opu<=15)||opu==33||opu==35||opu==37||opu==39||opu==41||opu==45;
        __m128 prod=_mm_setzero_ps();
        auto v=kl::math<U>(m_state,prod);
        auto dst=(U&63)>=60?m_state.acc:m_state.vf[(U>>6)&31];
        if(klNoFlags) kl::store<D>(dst,kl::norm(v));
        else if(D && kl::ordinary(v,kl::lanes(D)) && (!sum || kl::ordinary(prod,kl::lanes(D)))){
            unsigned mac=kl::mac(v,D);
            bool queued=false;
            for(auto& e:m_flagPipeline)if(!e.valid){
                queued=true;
                e={};e.valid=e.writesMac=e.writesStatus=true;
                e.issueCycle=m_cycle;e.readyCycle=m_cycle+kFmacLatency;
                e.mac=mac;e.status=kl::status(mac);
                if constexpr(sum)e.extraSticky=kl::status(kl::mac(prod,D));
                break;
            }
            if(!queued)reportReservedInstruction(true,0xFFFFFFFFu);
            kl::store<D>(dst,v);
        } else {
            alignas(16) float result[4];
            _mm_store_ps(result,v);
            applyFmacDest(dst,result,D);
        }
    } else if constexpr(!((U&63)>=60 && (kl::opcode<U> ==47 || kl::opcode<U> ==48))) execUpper(U);
    if constexpr(U>>31) m_state.i=normalizeOperand(std::bit_cast<float>(L));
    else {
        const auto after=_mm_loadu_ps(m_state.vf[S]);
        _mm_storeu_ps(m_state.vf[S],S?before:zero);
        constexpr unsigned D=(L>>21)&15,is=(L>>11)&15,it=(L>>16)&15;
        if constexpr(L==0 || L==0x8000033c){}
        else if constexpr(op<=1){
            constexpr int imm=int((L&2047)^1024)-1024;
            unsigned addr=(unsigned(m_state.vi[op?it:is]+imm)*16)&(dataSize-1);
            if(addr+16<=dataSize){
                auto p=reinterpret_cast<float*>(vuData+addr);
                if constexpr(op) kl::store<D>(p,_mm_loadu_ps(m_state.vf[(L>>11)&31]));
                else kl::store<D>(m_state.vf[(L>>16)&31],_mm_loadu_ps(p));
            }
        } else if constexpr(op==8||op==9){
            constexpr int imm=(L&2047)|((L>>10)&0x7800);
            if constexpr(it) m_state.vi[it]=int16_t(m_state.vi[is]+(op==8?imm:-imm));
        } else execLower(L,vuData,dataSize,gs,memory,U);
        if constexpr(S) _mm_storeu_ps(m_state.vf[S],after);
    }
    m_viBranchBackupValid=false;
    if constexpr(V){
        m_state.vi[V]=int16_t(m_state.vi[V]);
        if constexpr(delay) recordViWriteForBranch(V,old);
    }
    _mm_storeu_ps(m_state.vf[0],zero);
    m_state.vi[0]=0;
    return true;
};
using Issue=decltype(issue);
using NativeFn=bool(*)(Issue&);
auto resolve=[](unsigned key,uint64_t word)->NativeFn{
#include "kl_blocks.inc"
};
struct Block {uint64_t words[16]; NativeFn ops[16]; unsigned length,checked;};
static thread_local Block blocks[2][2048]{};
#include "kl_trace.inc"
static const bool fused=!std::getenv("KL_NO_TRACE");
auto nativeBlock=[&](){
    if(fused && unit && m_state.pc==0x1d0*8)if(auto n=project())return n;
    const unsigned start=m_state.pc,index=start>>3;
    auto& b=blocks[unit][index];
    unsigned limit=std::min({16u,2048u-index,unsigned((codeSize-start)/8)});
    if(!b.checked || b.checked>limit || std::memcmp(b.words,vuCode+start,b.checked*8)){
        ++meter.miss;
        b.length=b.checked=0;
        for(unsigned j=0;j<limit;j++){
            std::memcpy(&b.words[j],vuCode+start+j*8,8);
            ++b.checked;
            auto fn=resolve(unit*2048+index+j,b.words[j]);
            if(!fn) break;
            b.ops[b.length++]=fn;
        }
    } else ++meter.hits;
    unsigned n=0;
    while(n<b.length && m_cycle<budgetEnd && !m_stopRequested && m_state.pc==start+8*n){
        if(!b.ops[n](issue))break;
        ++n;
        m_state.pc+=8;
        if(m_state.pc>=codeSize)m_state.pc=0;
        if(m_state.branchPending){
            if(!m_state.branchDelay){
                m_state.pc=m_state.branchTarget&microAddressMask();
                m_state.branchPending=false;
            }else --m_state.branchDelay;
        }
        advanceOneCycle();
    }
    static const bool trace=std::getenv("KL_BLOCK_PROFILE")!=nullptr;
    if(trace){
        static thread_local uint64_t counts[2][2048]{},total[2]{};
        counts[unit][index]+=n;
        if((++total[unit]%5000000)==0){
            for(unsigned k=0;k<12;k++){
                auto j=std::max_element(counts[unit],counts[unit]+2048)-counts[unit];
                std::fprintf(stderr,"[block%u] %zx %llu\n",unit,j,counts[unit][j]);counts[unit][j]=0;
            }
            std::fill_n(counts[unit],2048,0);
        }
    }
    meter.native+=n;
    return n;
};



