"""Stabilize PAL bone rotations at pose transitions and ACX keyframes."""

from .models import LauncherError


_AXIS = "sub_0020B948_0x20b948.cpp"
_BLEND = "sub_0020B550_0x20b550.cpp"

# VF1.x and VF2.x hold the sine and cosine in the bone's rotation plane.
# PAL's ninth-order atan approximation jumps at octant boundaries. Only
# replace the angle, retaining the selected axis, signed direction, timing
# and the early branch to 0x20bdd0 for identical poses.
_ANGLE = """
    {
        const float y = _mm_cvtss_f32(ctx->vu0_vf[1]);
        const float x = _mm_cvtss_f32(ctx->vu0_vf[2]);
        if (x != 0.f || y != 0.f)
            ctx->vu0_vf[15] = _mm_blend_ps(ctx->vu0_vf[15],
                _mm_set1_ps(std::atan2(y, x)), 8);
    }
"""

_KERNEL = r"""
#include <cmath>
#include <immintrin.h>
namespace kl_motion {
inline float dot(__m128 a, __m128 b) {
    return _mm_cvtss_f32(_mm_dp_ps(a,b,0x71));
}
inline __m128 cross(__m128 a, __m128 b) {
    return _mm_sub_ps(
        _mm_mul_ps(_mm_shuffle_ps(a,a,0xc9),_mm_shuffle_ps(b,b,0xd2)),
        _mm_mul_ps(_mm_shuffle_ps(a,a,0xd2),_mm_shuffle_ps(b,b,0xc9)));
}
// When two poses are half a turn apart, at t=1/2 the blended basis has
// rank one. VRSQRT and Gram-Schmidt cannot recover the other two axes.
// Only for these poses, rotate around the invariant axis. VF14 already
// contains the correct linear translation. The normal PAL code below
// still normalizes VF11 and VF12 and generates the third row.
inline void halfTurn(__m128* v, float t) {
    if (!(t > 0.f && t < 1.f)) return;
    const float trace=dot(v[3],v[7])+dot(v[4],v[8])+dot(v[5],v[9]);
    if (!(trace <= -0.99999f && trace >= -1.00001f)) return;
    __m128 axis=_mm_setzero_ps(), twist=axis;
    float best=0;
    for (int i=0;i<3;i++) {
        const __m128 a=v[3+i], b=v[7+i];
        if (std::fabs(dot(a,a)-1)>1.e-4f || std::fabs(dot(b,b)-1)>1.e-4f) return;
        const __m128 sum=_mm_add_ps(a,b);
        const float square=dot(sum,sum);
        if (square>best) { axis=sum; best=square; }
        twist=_mm_add_ps(twist,cross(a,b));
    }
    if (best<1.f) return;
    axis=_mm_mul_ps(axis,_mm_set1_ps(1.f/std::sqrt(best)));
    const float angle=t*std::atan2(dot(axis,twist),trace-1.f);
    const float c=std::cos(angle), s=std::sin(angle);
    for (int i=0;i<2;i++) {
        const __m128 a=v[3+i];
        const __m128 p=_mm_add_ps(_mm_mul_ps(a,_mm_set1_ps(c)),
            _mm_mul_ps(cross(axis,a),_mm_set1_ps(s)));
        const __m128 row=_mm_add_ps(p,_mm_mul_ps(axis,_mm_set1_ps((1-c)*dot(a,axis))));
        v[11+i]=_mm_blend_ps(v[11+i],row,7);
    }
}
}
"""


def instrument(sources):
    axis, blend = sources[_AXIS], sources[_BLEND]
    stop = "label_20bdd0:"
    start = "    // 0x20b59c: 0x4bcb58ea"
    if (
        axis.count(stop) != 1
        or "0x20bdcc: 0x4a2903d8" not in axis
        or blend.count(start) != 1
        or "0x20b598: 0x4be15388" not in blend
        or "kl_motion::halfTurn" in blend
    ):
        raise LauncherError("Изменился код интерполяции движений PAL.")
    sources[_AXIS] = "#include <cmath>\n" + axis.replace(stop, _ANGLE + stop)
    hook = "    kl_motion::halfTurn(ctx->vu0_vf, ctx->f[12]);\n"
    sources[_BLEND] = _KERNEL + blend.replace(start, hook + start)
