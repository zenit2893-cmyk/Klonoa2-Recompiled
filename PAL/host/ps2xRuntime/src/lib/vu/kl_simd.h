#pragma once
#include <immintrin.h>
// VU lanes are XYZW in memory; the write mask is WZYX.
namespace kl {
constexpr unsigned lanes(unsigned d) {return ((d&8)>>3)|((d&4)>>1)|((d&2)<<1)|((d&1)<<3);}
inline __m128 norm(__m128 v) {
    auto x=_mm_castps_si128(v);
    auto mag=_mm_and_si128(x,_mm_set1_epi32(0x7fffffff));
    auto normal=_mm_cmpgt_epi32(mag,_mm_set1_epi32(0x007fffff));
    auto clipped=_mm_min_epu32(mag,_mm_set1_epi32(0x7f7fffff));
    return _mm_castsi128_ps(_mm_or_si128(_mm_and_si128(normal,clipped),_mm_and_si128(x,_mm_set1_epi32(INT32_MIN))));
}
inline __m256 normalizePair(__m128 a,__m128 b) {
    auto x=_mm256_castps_si256(_mm256_set_m128(b,a));
    auto mag=_mm256_and_si256(x,_mm256_set1_epi32(0x7fffffff));
    auto normal=_mm256_cmpgt_epi32(mag,_mm256_set1_epi32(0x007fffff));
    auto clipped=_mm256_min_epu32(mag,_mm256_set1_epi32(0x7f7fffff));
    return _mm256_castsi256_ps(_mm256_or_si256(_mm256_and_si256(normal,clipped),_mm256_and_si256(x,_mm256_set1_epi32(INT32_MIN))));
}
template<unsigned D> inline void store(float *dst,__m128 value) {
    if constexpr(D==15) _mm_storeu_ps(dst,value);
    else if constexpr(D) _mm_storeu_ps(dst,_mm_blend_ps(_mm_loadu_ps(dst),value,lanes(D)));
}
template<unsigned U> inline constexpr unsigned opcode = (U&63)<60 ? U&63 : ((U&3)|((U>>4)&124));
template<unsigned U> inline constexpr bool arithmetic =
    opcode<U> < 16 || (opcode<U> >=24 && opcode<U> <=28) || opcode<U> ==30 ||
    (opcode<U> >=32 && opcode<U> <=42) || opcode<U> ==44 || opcode<U> ==45;
template<unsigned U> inline __m128 math(const VU1State& s,__m128& product) {
    constexpr unsigned op=opcode<U>, fs=(U>>11)&31, ft=(U>>16)&31;
    const auto xy=normalizePair(_mm_loadu_ps(s.vf[fs]),_mm_loadu_ps(s.vf[ft]));
    auto a=_mm256_castps256_ps128(xy);
    auto b=_mm256_extractf128_ps(xy,1);
    if constexpr(op<16 || (op>=24 && op<=27)) b=_mm_shuffle_ps(b,b,(op&3)*85);
    if constexpr(op==28||op==32||op==33||op==36||op==37) b=norm(_mm_set1_ps(s.q));
    if constexpr(op==30||op==34||op==35||op==38||op==39) b=norm(_mm_set1_ps(s.i));
    if constexpr(op<4||op==32||op==34||op==40) return _mm_add_ps(a,b);
    if constexpr((op>=4&&op<8)||op==36||op==38||op==44) return _mm_sub_ps(a,b);
    auto prod=product=_mm_mul_ps(a,b);
    if constexpr((op>=8&&op<12)||op==33||op==35||op==41) return _mm_add_ps(norm(_mm_loadu_ps(s.acc)),prod);
    if constexpr((op>=12&&op<16)||op==37||op==39||op==45) return _mm_sub_ps(norm(_mm_loadu_ps(s.acc)),prod);
    return prod;
}
}

namespace kl {
inline bool ordinary(__m128 v,unsigned mask){
    auto m=_mm_and_si128(_mm_castps_si128(v),_mm_set1_epi32(0x7fffffff));
    auto bad=_mm_or_si128(_mm_cmpgt_epi32(m,_mm_set1_epi32(0x7f7ffffe)),_mm_cmpgt_epi32(_mm_set1_epi32(0x007fffff),_mm_sub_epi32(m,_mm_set1_epi32(1))));
    return !(_mm_movemask_ps(_mm_castsi128_ps(_mm_andnot_si128(_mm_cmpeq_epi32(m,_mm_setzero_si128()),bad)))&mask);
}
inline unsigned mac(__m128 v,unsigned d){
    return (lanes(_mm_movemask_ps(_mm_cmpeq_ps(v,_mm_setzero_ps())))&d)|((lanes(_mm_movemask_ps(v))&d)<<4);
}
inline unsigned status(unsigned m){return unsigned((m&15)!=0)|((m>>4)!=0?2u:0u);}
}
