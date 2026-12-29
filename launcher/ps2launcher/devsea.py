"""Match the PAL ocean mesh bounds to the horizontal camera aperture."""

from .models import LauncherError


_HEADER = r"""
#include <cstdint>
#include <cstring>
#include <cstdio>
#include <cstdlib>
namespace kl_sea {
inline bool trace() {
    static const bool on=std::getenv("KL_SEA_TRACE")!=nullptr;
    return on;
}
inline bool wide() {
    static const char *value=std::getenv("KL_WIDE");
    return value && value[0]=='1' && !value[1];
}
inline float unpack(uint32_t v) {
    float f;
    std::memcpy(&f,&v,4);
    return f;
}
inline uint32_t expand(uint32_t v) {
    float f=unpack(v)*(4.f/3.f);
    std::memcpy(&v,&f,4);
    return v;
}
}
"""

_APERTURE = r"""
    // The guest builds two rectangles in the view frame, then projects all
    // eight corners back into wave-local space. Only widen the X component.
    if (kl_sea::wide()) {
        const auto first=GPR_U32(ctx,29)+0xa0u;
        for(unsigned i=0;i<8;i++) {
            const auto x=first+i*16u;
            const auto expanded=kl_sea::expand(READ32(x));
            WRITE32(x,expanded);
        }
    }
"""

_REPORT = r"""
    if (kl_sea::trace()) {
        const auto p=READ32(0x3cf100u);
        const auto slot=GPR_U32(ctx,19);
        const auto data=READ32(p+0x5280+4*slot);
        const auto matrix=p+slot*0x420u+0x220u;
        auto f=[&](uint32_t a) { return kl_sea::unpack(READ32(a)); };
        const unsigned n=READ32(0x3cf0d0u);
        if(n<10 || !(n%60u)) {
            std::fprintf(stderr,"[ocean] frame=%u zone=%x slot=%u count=%u width=%u depth=%u xz=%g,%g step=%g,%g ext=%g,%g tex=%llx,%llx,%llx P1=%x..%x\n",
                n,READ32(0x377be4u),slot,READ32(p+0x6390),READ32(p+0x62e4),READ32(p+0x62e0),
                f(p+0x62d0),f(p+0x62d8),f(data+0xb4),f(data+0xb8),f(data+0xac),f(data+0xb0),
                (unsigned long long)READ64(p+0x6398),(unsigned long long)READ64(p+0x63a0),
                (unsigned long long)READ64(p+0x63a8),READ32(GPR_U32(ctx,28)-0x2668u),GPR_U32(ctx,2));
            for(unsigned r=0;r<4;++r) {
                const auto a=matrix+16*r;
                std::fprintf(stderr,"[ocean] row%u=%g,%g,%g,%g\n",r,f(a),f(a+4),f(a+8),f(a+12));
            }
        }
    }
"""


def instrument(sources):
    for fn, pc, patch in ((0x237DA0, 0x237F24, _APERTURE), (0x235648, 0x235870, _REPORT)):
        name = f"sub_{fn:08X}_0x{fn:x}.cpp"
        marker = f"    // 0x{pc:x}:"
        text = sources[name]
        if text.count(marker) != 1 or _HEADER in text:
            raise LauncherError(f"Unexpected PAL wave routine at {pc:x}")
        sources[name] = _HEADER + text.replace(marker, patch + marker)
