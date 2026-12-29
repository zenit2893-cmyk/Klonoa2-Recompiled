"""PAL 503.54 terrain collision using the HMP grid in resident game memory."""

from .models import LauncherError

# Intercept each ray just before GetHitBlocks. Preserve the EE prologue,
# result convention, length checks and original path for unsupported data.
RAY = r"""
#ifndef KL_PAL_HMP_RAY
#define KL_PAL_HMP_RAY
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <cstdint>
namespace klhmp {
struct Vec {
    double x,y,z;
    Vec operator-(Vec b) const {return {x-b.x,y-b.y,z-b.z};}
    Vec operator*(double k) const {return {x*k,y*k,z*k};}
    double dot(Vec b) const {return x*b.x+y*b.y+z*b.z;}
    Vec cross(Vec b) const {return {y*b.z-z*b.y,z*b.x-x*b.z,x*b.y-y*b.x};}
};
struct Hit {
    float distance=65535.f, length=0.f;
    float normal[4]={};
    uint32_t material=0;
    bool onSegment() const { return distance<65535.f && distance<=length; }
};
template<class T> inline T get(const uint8_t* mem,unsigned a){
    T v;
    std::memcpy(&v,mem+a,sizeof(v));
    return v;
}
inline Vec point(const uint8_t* mem,unsigned a){
    return {get<float>(mem,a), get<float>(mem,a+4), get<float>(mem,a+8)};
}
inline bool gather(const uint8_t* mem, unsigned base, Vec org, Vec dest, unsigned* ids, unsigned& count,
                   bool closed) {
    constexpr unsigned end=0x2000000u;
    if(!base || base>end-32) return false;
    // Area 0B0B still has the old dense Z-X-Y table. Its header orders
    // the two horizontal dimensions first, followed by height.
    const bool dense=get<uint32_t>(mem,0x377be4)==0x0b0b &&
        get<uint32_t>(mem,base+8)==5 && get<uint32_t>(mem,base+12)==5 &&
        get<uint32_t>(mem,base+20)==2 && get<uint32_t>(mem,base+24)==128 &&
        get<uint32_t>(mem,base+28)==256;
    const unsigned w=get<uint32_t>(mem,base+(dense?24:20));
    const unsigned h=get<uint32_t>(mem,base+(dense?28:24));
    const unsigned entries=get<uint32_t>(mem,base+28);
    if(!w||!h||!entries||entries>(end-base-32)/8) return false;
    const Vec r=dense ? Vec{get<float>(mem,base),get<float>(mem,base+16),get<float>(mem,base+4)}
                      : point(mem,base);
    org=org-r;
    dest=dest-r;
    auto axis=[](double pos,unsigned step) {
        return (pos>=-1.e8 && pos<=1.e8) ? int(std::floor(pos/step)) : -1000000000;
    };
    int x0=axis(org.x,w),y0=axis(org.y,h),z0=axis(org.z,w);
    int x1=axis(dest.x,w),y1=axis(dest.y,h),z1=axis(dest.z,w);
    // floor() assigns the shared face to the upper cell. Also visit the
    // lower cell for a coplanar ray or a segment ending on that face
    // from above. Do not extend an unbounded direction query's search.
    auto includeFace=[closed](int& last,double from,double to,unsigned step){
        if(last>0 && (from==to || (closed && from>to)) && to==double(last)*step)--last;
    };
    includeFace(x1,org.x,dest.x,w);
    includeFace(y1,org.y,dest.y,h);
    includeFace(z1,org.z,dest.z,w);
    auto order=[](int& a,int& b){if(a>b){int t=a;a=b;b=t;}};
    order(x0,x1); order(y0,y1); order(z0,z1);
    if(x1-x0>32 || z1-z0>32 || y1-y0>32) return false;
    count=0;
    for(int z=z0;z<=z1;++z) for(int x=x0;x<=x1;++x){
        if(z<0 || x<0 || z>=65536 || x>=65536) continue;
        if(dense){
            if(x>=5 || z>=5) continue;
            for(int y=(y0>0?y0:0);y<=y1 && y<2;++y){
                if(count>=32)return false;
                ids[count++]=base+32+16*((z*5+x)*2+y);
            }
            continue;
        }
        const unsigned key=(unsigned(z)<<16)|unsigned(x);
        unsigned lo=0, hi=entries;
        while(lo<hi){
            const unsigned mid=lo+(hi-lo)/2;
            const unsigned raw=get<uint32_t>(mem,base+32+mid*8);
            if(((raw>>16)|(raw<<16))<key) lo=mid+1;
            else hi=mid;
        }
        if(lo==entries) continue;
        const unsigned addr=base+32+lo*8;
        if(get<uint16_t>(mem,addr)!=z||get<uint16_t>(mem,addr+2)!=x)continue;
        const unsigned rel=get<uint32_t>(mem,addr+4);
        if(rel>end-base-4) return false;
        const unsigned n=get<uint32_t>(mem,base+rel);
        const unsigned table=base+rel+4;
        if(n>(end-table)/4) return false;
        unsigned ref=table+n*4;
        for(unsigned j=0;j<n;++j){
            const int start=get<uint16_t>(mem,table+j*4);
            const unsigned span=get<uint16_t>(mem,table+j*4+2);
            if(start>y1)break;
            if(span>(end-ref)/8) return false;
            for(int y=(y0>start?y0:start);y<=y1 && y<start+int(span);++y){
                if(count>=32)return false;
                ids[count++]=ref+(y-start)*8;
            }
            ref+=span*8;
        }
    }
    return true;
}
inline bool trace(const uint8_t* mem, Vec org, Vec dest, unsigned& count, Hit& result,
                  const Vec* direction=nullptr) {
    constexpr unsigned end=0x2000000u;
    count=0;
    result=Hit{};
    const Vec segment=dest-org;
    const double span=std::sqrt(segment.dot(segment));
    // A stationary segment cannot have a facing direction. Avoid sending
    // it back through the EE divide/normalization path.
    if(span==0.)return true;
    if (!(span>0.0 && span<65535.0)) return false;
    result.length=float(span);
    // ChkHitPol and sbChkHitPol use the input direction. Subtracting the
    // rounded world-space probe endpoint can tilt the ray off a thin edge.
    const Vec ray=direction ? *direction : segment;
    const double len=direction ? std::sqrt(ray.dot(ray)) : span;
    if(len==0.)return true;
    if(!std::isfinite(len))return false;
    const unsigned base=get<uint32_t>(mem,0x654ffc)&0x1ffffffu;
    if (!base || base>end-32) return false;
    unsigned ids[32];
    if(!gather(mem,base,org,dest,ids,count,!direction))return false;
    double best=65535.;
    Vec normal{};
    unsigned material=0;
    for (unsigned i=0;i<count;++i) {
        const unsigned block=ids[i];
        if(!block || block>end-8) return false;
        if(!get<uint32_t>(mem,block)) continue;
        const unsigned offset=get<uint32_t>(mem,block+4);
        if(offset>end-base-20) return false;
        const Vec translate=point(mem,base+offset+4);
        unsigned p=base+offset+16;
        // VIF UNPACK V3-16, fixed 12.4 vertices. A strip is followed
        // by five words of metadata including the material offset.
        while(p<=end-4 && (get<uint32_t>(mem,p)>>24)==0x69u){
            const unsigned n=(get<uint32_t>(mem,p)>>16)&255u;
            p+=4;
            const unsigned info=p+((6*n+3)&~3u);
            if(n<2 || info>end-20) return false;
            Vec a{},b{};
            for(unsigned k=0;k<n;++k,p+=6){
                Vec c={translate.x+get<int16_t>(mem,p)/16.,
                       translate.y+get<int16_t>(mem,p+2)/16.,
                       translate.z+get<int16_t>(mem,p+4)/16.};
                if(k>=2){
                    // The original NorMat rotates the ray onto +Z and accepts
                    // positive Z normals. Test the same winding in world space.
                    const Vec u=b-a,v=c-a,t=org-a;
                    const Vec cross=u.cross(v);
                    const double den=ray.dot(cross);
                    const double winding=(k&1)?-1.:1.;
                    if(den*winding>0.){
                        const Vec q=ray.cross(t);
                        const double s=q.dot(v)/den, h=-q.dot(u)/den;
                        if(s>=-1e-8 && h>=-1e-8 && s+h<=1.+1e-8){
                            const double dist=-t.dot(cross)*len/den;
                            if(dist>=0. && dist<best){
                                best=dist;
                                normal=cross*winding;
                                material=get<uint32_t>(mem,info+8);
                            }
                        }
                    }
                }
                a=b; b=c;
            }
            p=info+20;
        }
    }
    if(best<65535.){
        if(material>end-base-4) return false;
        const Vec unit=normal*(1./std::sqrt(normal.dot(normal)));
        result.distance=float(best);
        // Empty material slots in legacy strips have no color pointer.
        result.material=material?get<uint32_t>(mem,base+material):0;
        result.normal[0]=float(unit.x);
        result.normal[1]=float(unit.y);
        result.normal[2]=float(unit.z);
    }
    return true;
}
inline bool enabled(){
    static const bool on=std::getenv("KL_STOCK_RAYS")==nullptr;
    return on;
}
}
#endif
"""

_CALL = r"""
    if (klhmp::enabled()) {
        klhmp::Hit hit;
        auto pointAt=[&](uint32_t ptr){
            uint32_t bits[3]={READ32(ptr),READ32(ptr+4),READ32(ptr+8)};
            float xyz[3];
            std::memcpy(xyz,bits,sizeof(bits));
            return klhmp::Vec{xyz[0],xyz[1],xyz[2]};
        };
        const klhmp::Vec a=pointAt(GPR_U32(ctx,@origin@)), b=pointAt(GPR_U32(ctx,@dest@));
        @direction@
        unsigned count=0;
        if (klhmp::trace(rdram,a,b,count,hit@argument@)) {
            @result@
            goto label_@end@;
        }
    }
"""
_WRITE = """
            if(@accepted@){
                @material@
                for(unsigned j=0;j<4;++j){
                    uint32_t word;
                    std::memcpy(&word,&hit.normal[j],sizeof(word));
                    WRITE32(ADD32(GPR_U32(ctx,@normal@),j*4),word);
                }
            }
"""


def instrument(sources):
    segment = "ctx->f[20]=hit.distance; ctx->f[21]=hit.length;"
    # Do not publish a wall normal or a material for a hit beyond the end of
    # the segment. The guest will return the "no collision" distance there.
    color = (
        _WRITE.replace("@normal@", "21")
        .replace("@accepted@", "hit.onSegment()")
        .replace("@material@", "WRITE32(GPR_U32(ctx,22),hit.material);")
    )
    slope = (
        _WRITE.replace("@normal@", "22")
        .replace("@accepted@", "hit.distance<65535.f")
        .replace("@material@", "")
    )
    # Direction-only calls use a guest-normalized end point at $sp for
    # selecting blocks and return the distance without clipping to length.
    color_result = segment + " SET_GPR_U32(ctx,19,count);" + color
    for entry, pc, end, origin, dest, direction, result in [
        ("1b25f8", "1b2638", "1b2720", "18", "5", None, color_result),
        ("1b24c0", "1b24e8", "1b25bc", "17", "5", None, segment),
        ("1b23c0", "1b243c", "1b2494", "18", "29", 19, "ctx->f[20]=hit.distance;"),
        ("1b2d18", "1b2da4", "1b2e0c", "19", "29", 20, "ctx->f[21]=hit.distance;" + slope),
    ]:
        name = next((f for f in sources if f.lower().endswith(f"_0x{entry}.cpp")), None)
        if not name:
            raise LauncherError(f"В профиле PAL отсутствует функция 0x{entry}")
        code = sources[name]
        marker = f"    // 0x{pc}:"
        if code.count(marker) != 1 or f"label_{end}:" not in code:
            raise LauncherError(f"Изменилась разметка функции столкновений 0x{entry}")
        call = (
            _CALL.replace("@origin@", origin)
            .replace("@dest@", dest)
            .replace(
                "@direction@",
                f"const auto heading=pointAt(GPR_U32(ctx,{direction}));" if direction else "",
            )
            .replace("@argument@", ",&heading" if direction else "")
            .replace("@end@", end)
            .replace("@result@", result)
        )
        sources[name] = RAY + code.replace(marker, call + marker)
