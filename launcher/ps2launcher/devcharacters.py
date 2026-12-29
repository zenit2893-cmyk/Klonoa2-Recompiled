"""Skinning for the PAL SFX model pipeline, installed only on a matched ELF.

The EE routines first upload positions, normals and weights via VIF0, then
invoke a VU0 program for each vertex. Read those streams directly, leaving
the native game animation, visibility tests, texture and packet code intact.
"""

from .models import LauncherError

ROUTINES = {0x214928: 0, 0x214C78: 1, 0x2151A0: 3}

KERNEL = r"""
#ifndef KL_PAL_CHARACTER_KERNEL
#define KL_PAL_CHARACTER_KERNEL
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <immintrin.h>
#include <initializer_list>
namespace kl_character {
using U = uint32_t;
using V = __m128;

template<class T> inline T load(const uint8_t* mem,U a) {
    T t;
    std::memcpy(&t,mem+a,sizeof(t));
    return t;
}
template<class T> inline void store(uint8_t* mem,U a,T t) {
    std::memcpy(mem+a,&t,sizeof(t));
}
inline V mul(V v,float f) {return _mm_mul_ps(v,_mm_set1_ps(f));}
inline __m128i fixed4(V value) {
    // VU FTOI4 saturates. CVTTPS2DQ alone maps a large positive Z to
    // INT32_MIN, so a vertex near the camera can wrap to the far plane.
    V scaled=mul(value,16.f);
    __m128i high=_mm_castps_si128(_mm_cmpge_ps(scaled,_mm_set1_ps(2147483648.f)));
    return _mm_blendv_epi8(_mm_cvttps_epi32(scaled),_mm_set1_epi32(INT32_MAX),high);
}
inline V rotate(const uint8_t* mem,U m,float x,float y,float z) {
    V xy=_mm_add_ps(mul(load<V>(mem,m),x),mul(load<V>(mem,m+16),y));
    return _mm_add_ps(xy,mul(load<V>(mem,m+32),z));
}
inline bool span(U addr,U bytes) {
    return addr>=0x100000 && addr<0x2000000 && bytes<=0x2000000-addr;
}
inline bool transform(uint8_t* mem,U obj,U part,U xyz,U rgb,U spec,U type) {
    static const bool interpreted=std::getenv("KL_DEV_INTERPRET_SKIN")!=nullptr;
    if(interpreted || xyz!=0x3b0e10 || rgb!=0x3b8e10 || spec!=0x3c0e10) return false;
    if(!span(obj,0xa0) || !span(part,0x160)) return false;
    auto word=[&](U a){return load<U>(mem,a);};
    auto half=[&](U a){return U(load<uint16_t>(mem,a));};
    auto ptr=[&](U a){return word(a)&0x1fffffffu;};
    auto stream=[&](U a,U offset){
        U base=ptr(a);
        return span(base,offset)?base+offset:0u;
    };
    U light=ptr(obj+0x14), blocks=ptr(part+0x108);
    U count=type?half(part+0x142):1;
    if(!span(light,64) || !count || count>2048 || (type && !span(blocks,32*count))) return false;
    bool morph=type==3, shine=half(part+0x152)!=0;
    float scale=load<float>(mem,obj+0x3c), mix=morph?load<float>(mem,part+0x138):0.f;
    U outline=half(part+0x154);
    bool reset=outline<=1 || (outline>=4 && outline<=6);
    V lo=reset?_mm_setr_ps(2368,2176,1048575,0):load<V>(mem,0x3c9cc0);
    V hi=reset?_mm_setr_ps(1728,1920,1,0):load<V>(mem,0x3c9cd0);
    U written=0,visible=0;
    for(U b=0;b<count;++b) {
        U block=blocks+32*b, n=type?half(block+8):half(part+0x144);
        U vo=type?word(block+16):0, no=type?word(block+24):0;
        U pos=stream(part+(morph?0x118:0x110),vo);
        U nor=stream(part+(morph?0x11c:0x114),no);
        U pos2=stream(part+0x120,vo), nor2=stream(part+0x124,no);
        U wt=type?stream(part+0x10c,word(block+20)):0;
        if(n>2048-written || !span(pos,6*n) || !span(nor,6*n) ||
           (morph && (!span(pos2,6*n)||!span(nor2,6*n))) ||
           (type && !span(wt,4*n))) return false;
        U bone[4]={};
        for(int k=0;type && k<4;++k) {
            int j=load<int16_t>(mem,block+2*k);
            if(j>=64) return false;
            bone[k]=j<0?0:64u*U(j);
        }
        for(U i=0;i<n;++i,++written) {
            auto component=[&](U a,U b,U lane){
                U off=6*i+2*lane;
                float v=float(load<int16_t>(mem,a+off));
                return morph?v*(1.f-mix)+float(load<int16_t>(mem,b+off))*mix:v;
            };
            float x=scale*component(pos,pos2,0), y=scale*component(pos,pos2,1);
            float z=scale*component(pos,pos2,2);
            float nx=component(nor,nor2,0)/4096.f, ny=component(nor,nor2,1)/4096.f;
            float nz=component(nor,nor2,2)/4096.f;
            V clip=_mm_setzero_ps(),l=_mm_setzero_ps(),uv=_mm_setzero_ps();
            for(U k=0;k<(type?4u:1u);++k) {
                U weight=type?mem[wt+4*i+k]:255;
                if(!weight) continue;
                float w=float(weight)*(1.f/255.f);
                U m=bone[k];
                V p=rotate(mem,0x3abe10+m,x,y,z);
                // Position weights stay in byte units. XYZ are divided by W
                // below, but the original far plane compares unscaled W.
                clip=_mm_add_ps(clip,mul(_mm_add_ps(p,load<V>(mem,0x3abe40+m)),type?float(weight):1.f));
                V lightDir;
                if(k==2) {
                    // PAL VU0 0x450 uses MADDAy without MULAx. The previous
                    // joint's X and Y terms are still in the accumulator.
                    U last=0x3aee10+bone[1];
                    V acc=_mm_add_ps(mul(load<V>(mem,last),nx),mul(load<V>(mem,last+16),ny));
                    acc=_mm_add_ps(acc,mul(load<V>(mem,0x3aee20+m),ny));
                    lightDir=_mm_add_ps(acc,mul(load<V>(mem,0x3aee30+m),nz));
                } else {
                    lightDir=rotate(mem,0x3aee10+m,nx,ny,nz);
                }
                l=_mm_add_ps(l,mul(lightDir,w));
                if(shine)uv=_mm_add_ps(uv,mul(rotate(mem,0x3ade10+m,nx,ny,nz),w));
            }
            float p[4];
            _mm_storeu_ps(p,clip);
            float depth=p[3];
            V screen=_mm_blend_ps(mul(clip,depth!=0?1.f/depth:0.f),_mm_setzero_ps(),8);
            _mm_storeu_ps(p,screen);
            // PAL RTP_COMMON compares vf00.xyw - vf06.xyw with sign mask
            // 0xd0. vf00.w is 1, so a vertex with 0 < W <= 1 is clipped.
            // PAL loads clip.w at 0x214a58, 0x214da4 and 0x2152f0.
            // The 20-bit vmin.z sentinel above is a separate bound. Using
            // it here drops skinned actors once 255 * view Z exceeds 0xfffff.
            bool inside=depth>1 && depth<16777215.f && p[0]>0 && p[0]<4095 && p[1]>0 && p[1]<4095;
            if(inside) {
                ++visible;
                lo=_mm_min_ps(lo,screen);
                hi=_mm_max_ps(hi,screen);
            }
            U index=16*written;
            store(mem,xyz+index,fixed4(screen));
            store(mem,xyz+index+12,inside?0u:0xffff8000u);
            l=_mm_max_ps(l,_mm_setzero_ps());
            _mm_storeu_ps(p,_mm_mul_ps(l,l));
            V c=_mm_add_ps(rotate(mem,light,p[0],p[1],p[2]),load<V>(mem,light+48));
            c=_mm_mul_ps(c,_mm_setr_ps(255,255,255,2048));
            c=_mm_max_ps(c,_mm_setr_ps(0,0,0,255));
            c=_mm_min_ps(c,_mm_setr_ps(255,255,255,2147483520.f));
            store(mem,rgb+index,_mm_cvttps_epi32(c));
            if(shine)store(mem,spec+index,_mm_cvttps_epi32(mul(_mm_add_ps(uv,_mm_set1_ps(1)),512)));
        }
    }
    store(mem,0x3c9cc0,lo);
    store(mem,0x3c9cd0,hi);
    store(mem,0x3c9ca0,fixed4(hi));
    store(mem,0x3c9cb0,fixed4(lo));
    static const bool traceSkin = []{
        const char* flag=std::getenv("KL_DEV_SKIN_LOG");
        return flag && *flag=='1';
    }();
    if(!traceSkin) return true;
    U top=ptr(obj+0x48);
    if(span(top,0xa0) && half(top+0x94)==371 && part==ptr(obj+0x40)) {
        static unsigned samples=0;
        if((samples++ % 30)==0) {
            std::fprintf(stderr,
                "[skin] frame=%u player=371 part0=%u/%u xyz=%d,%d,%d size=%dx%d\n",
                word(0x377bec),visible,written,int(word(xyz)),int(word(xyz+4)),int(word(xyz+8)),
                int(word(0x3c9ca0))-int(word(0x3c9cb0)),int(word(0x3c9ca4))-int(word(0x3c9cb4)));
            auto f=[&](U a){return load<float>(mem,a);};
            U mot=ptr(obj+16);
            U coord=span(mot,24)?ptr(mot+12):0;
            std::fprintf(stderr,"[skin] cond=%u scale=%.5f %.3f %.3f %.3f\n",word(top+0x54),
                scale,f(obj),f(obj+4),f(obj+8));
            U joint=span(mot,24)?ptr(mot+16):0;
            for(U a:{coord+32,joint+32,0x3afe10u,0x378110u,0x3abe10u,0x3abe10u+64*18}){
                if(!span(a,64))continue;
                std::fprintf(stderr,"[skin] matrix=%x",a);
                for(U j=0;j<64;j+=4)std::fprintf(stderr," %.4g",f(a+j));
                std::fprintf(stderr,"\n");
            }
        }
    }
    return true;
}
}
#endif
"""


def instrument(sources):
    # EE CVT.W.S truncates. Rounding a time in the final half-frame up
    # to the end sentinel breaks the key search invariant at 0x20ee80
    # (keys[i] <= frame < keys[i+1]) for both translation and rotation.
    # Keep both animation time queries consistent with the decoder.
    # ModelDraw specular intensity and MixClut palette transitions use
    # the same instruction. Rounding e.g. 127.75 reaches full opacity
    # one step before the end of the fade.
    for addr in (0x20E3C0, 0x20E418, 0x20ED38, 0x2106F0, 0x2116E0):
        name = f"sub_{addr:08X}_0x{addr:x}.cpp"
        code = sources[name]
        old = "FPU_CVT_W_S(ctx->f[0])"
        if code.count(old) != 1:
            raise LauncherError(f"Изменилась конвертация параметра анимации 0x{addr:x}")
        code = code.replace(old, "_mm_cvttss_si32(_mm_set_ss(ctx->f[0]))")
        if addr == 0x20ED38:
            marker = "    // 0x20edac:"
            if code.count(marker) != 1:
                raise LauncherError("Изменился заголовок ключей анимации 0x20edac")
            trace = r"""    {
        static const bool traceKeys = []{
            const char* flag=std::getenv("KL_DEV_SKIN_LOG");
            return flag && *flag=='1';
        }();
        if (traceKeys && ctx->f[21] >= GPR_S32(ctx,4) - 0.5f) {
            static unsigned reports = 0;
            if (reports++ < 64)
                std::fprintf(stderr,"[keys] frame=%u time=%.7g index=%d end=%d data=%x\n",
                    READ32(0x377bec),ctx->f[21],GPR_S32(ctx,21),GPR_S32(ctx,4),GPR_U32(ctx,3));
        }
    }
"""
            code = "#include <cstdio>\n#include <cstdlib>\n" + code.replace(marker, trace + marker)
        sources[name] = code

    # CopyRotMatrix stores XY, then PEXEW + SW stores Z. The runtime
    # exchanges adjacent words instead, duplicating Y and flattening every
    # animation transition. Only this routine in the PAL build uses PEXEW.
    name = "sub_0020D668_0x20d668.cpp"
    code = sources[name]
    for reg in (6, 7, 8):
        old = f"PS2_PEXEW(GPR_VEC(ctx, {reg}))"
        if code.count(old) != 1:
            raise LauncherError("Изменилась операция PEXEW в функции анимации 0x20d668")
        code = code.replace(old, f"_mm_shuffle_epi32(GPR_VEC(ctx, {reg}), _MM_SHUFFLE(3,0,1,2))")
    sources[name] = code

    for addr, kind in ROUTINES.items():
        name = f"sub_{addr:08X}_0x{addr:x}.cpp"
        original = sources[name]
        marker = f"    // 0x{addr:x}:"
        if original.count(marker) != 1:
            raise LauncherError(f"Изменилась точка входа обработки моделей 0x{addr:x}")
        hook = f"""    if (kl_character::transform(rdram, GPR_U32(ctx,4), GPR_U32(ctx,5),
            GPR_U32(ctx,6), GPR_U32(ctx,7), GPR_U32(ctx,8), {kind})) {{
        ctx->pc = GPR_U32(ctx,31);
        return;
    }}
"""
        sources[name] = KERNEL + original.replace(marker, hook + marker)
