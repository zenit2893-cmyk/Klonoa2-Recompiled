"""PAL native VU and Vulkan GS staging, confined to the private Dev build."""

from dataclasses import replace
from pathlib import Path

from .devperf_gs import batch_gif, empty_dma, notify_display, scanout, sync_display, sync_path
from .devperf_vu import specialize
from .models import LauncherError


def _write(dest, content):
    if dest.exists() and dest.read_bytes() == content:
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(content)


def _portable_vu(text):
    """Use the existing per-vector normalization on the SSE4.1 CPU baseline."""
    begin = text.index("inline __m256 normalizePair(")
    end = text.index("\n}", begin) + 2
    pair = text.index("    const auto xy=normalizePair(", end)
    after = text.index("\n", text.index("    auto b=_mm256_extractf128_ps(xy,1);", pair))
    return (
        text[:begin]
        + text[end:pair]
        + "    auto a=norm(_mm_loadu_ps(s.vf[fs]));\n"
        + "    auto b=norm(_mm_loadu_ps(s.vf[ft]));"
        + text[after:]
    )


def prepare(tc, dev_root, overlays=None):
    """Build against a local copy of PAL/host with the launcher's runner layout."""
    src = Path(tc.root) / "PAL" / "host"
    if not (src / "ps2xRuntime/src/lib/vu/kl_vu.cpp").is_file():
        return tc
    dst = Path(dev_root) / "pal-runtime"
    files = {f.relative_to(src): f for f in src.rglob("*") if f.is_file()}
    for key, path in (overlays or {}).items():
        name = Path(key)
        if name.is_absolute() or ".." in name.parts:
            raise LauncherError("Недопустимый путь к файлу рантайма")
        if name.parts[0] not in ("ps2xRuntime", "ps2xIOP"):
            name = Path("ps2xRuntime") / name
        files[name] = Path(path)
    for name, f in files.items():
        data = f.read_bytes()
        if name.as_posix() == "ps2xRuntime/src/lib/ps2_ipu.cpp":
            from . import devmovie
            data = devmovie.ipu(f.read_text(encoding="utf-8-sig")).encode()
        if name.as_posix() == "ps2xRuntime/src/lib/Kernel/Stubs/IPU.cpp":
            from . import devmovie
            data = devmovie.init(f.read_text(encoding="utf-8-sig")).encode()
        if name.as_posix() == "ps2xRuntime/src/lib/vu/ps2_vu1_core.cpp":
            from . import devseags, devwavefast
            traced = devseags.trace(f.read_text(encoding="utf-8-sig"))
            data = devwavefast.specialize(traced, tc.root).encode()
        if name.as_posix() == "ps2xRuntime/src/lib/vu/kl_simd.h":
            data = _portable_vu(f.read_text(encoding="utf-8-sig")).encode()
        if name.as_posix() == "ps2xRuntime/src/lib/vu/kl_dispatch.inc":
            specialized = specialize(f.parent)
            if specialized:
                from . import devecpu

                data = devecpu.specialize(specialized).encode()
        if name.as_posix() == "ps2xRuntime/src/lib/gs/kl_gpu.h":
            data = _portable_driver(data.decode("utf-8-sig")).encode()
        if name.as_posix() == "ps2xRuntime/src/lib/gs/gs_frontend.cpp":
            data = batch_gif(f.read_text(encoding="utf-8-sig")).encode()
        if name.as_posix() == "ps2xRuntime/include/runtime/gs/gs_cpu_backend.h":
            data = scanout(f.read_text(encoding="utf-8-sig")).encode()
        if name.as_posix() == "ps2xRuntime/src/lib/Kernel/EeScheduler.cpp":
            data = notify_display(f.read_text(encoding="utf-8-sig")).encode()
        if name.as_posix() == "ps2xRuntime/src/lib/ps2_runtime.cpp":
            data = sync_display(f.read_text(encoding="utf-8-sig")).encode()
        if name.as_posix() == "ps2xRuntime/src/lib/Kernel/Stubs/GS.cpp":
            data = sync_path(f.read_text(encoding="utf-8-sig")).encode()
        if name.as_posix() == "ps2xRuntime/src/lib/ps2_memory.cpp":
            data = empty_dma(f.read_text(encoding="utf-8-sig")).encode()
        if name.as_posix() == "ps2xRuntime/CMakeLists.txt":
            cm = data.decode("utf-8-sig")
            cm = cm.replace(
                "${CMAKE_SOURCE_DIR}/../output/*.cpp",
                "${CMAKE_CURRENT_SOURCE_DIR}/src/runner/*.cpp",
            )
            cm = cm.replace('include_directories("${CMAKE_SOURCE_DIR}/../output")', "")
            cm = cm.split("if(KL_NATIVE)")[0]
            cm += """
if(CMAKE_CXX_COMPILER_ID MATCHES "Clang")
  target_compile_options(ps2_runtime PRIVATE -O3 -msse4.1 -ffp-contract=off)
endif()
"""
            data = cm.encode()
        _write(dst / name, data)
    return replace(tc, ps2recomp_src=dst)


def install(tc, exe):
    gpu = Path(__file__).resolve().parents[1] / "devperf/klgpu/out/eco.dll"
    if not gpu.is_file():
        gpu = gpu.with_name("klgpu.dll")
    if not gpu.is_file():
        gpu = Path(tc.root) / "PAL/native/klgpu.dll"
    if gpu.is_file():
        _write(Path(exe).with_name("klgpu.dll"), gpu.read_bytes())


def _portable_driver(text):
    from .devperf_gs import _once
    text = _once(text, "    void (*frame)(void*)=nullptr;", """    void (*frame)(void*)=nullptr;
    int (*scale)()=nullptr;
    int (*scaled)(void*,unsigned,unsigned,unsigned,unsigned,unsigned,unsigned,unsigned)=nullptr;""")
    text = _once(text, "#undef GET", """#undef GET
        scale=reinterpret_cast<decltype(scale)>(GetProcAddress(h,"kl_scale"));
        scaled=reinterpret_cast<decltype(scaled)>(GetProcAddress(h,"kl_scaled"));
        if ((!scale || !scaled) && std::getenv("KL_RENDER_SCALE"))
            std::fprintf(stderr,"[GPU] legacy bridge, native resolution only\\n");""")
    marker = 'if(!init||!init())throw std::runtime_error("RTX Vulkan initialization failed");'
    if marker not in text:
        raise LauncherError("Изменился загрузчик Vulkan в PAL")
    return text.replace(
        marker,
        r"""if(!init||!init()){
            std::fprintf(stderr,"[GPU] Vulkan unavailable, using CPU renderer\n");
            gif=nullptr;reg=nullptr;upload=nullptr;frame=nullptr;stop=nullptr;
        }""",
    )


# PAL's two 64KiB P1 buffers end immediately before the VIF ordering tables.
# The HLE syscall mirror ends at 0x80000, the PAL game LOAD segment starts at
# 0x100000. Never reserve this space in another ELF or before checking it.
_P1 = r"""
#ifndef KL_DEV_P1_STORAGE
#define KL_DEV_P1_STORAGE
#include <cstdio>
#include <cstdlib>
#include <cstring>
namespace klp1 {
inline unsigned read(const unsigned char* ram, unsigned addr) {
    unsigned v;
    std::memcpy(&v,ram+addr,4);
    return v;
}
inline unsigned buffer(unsigned char* ram, unsigned original) {
    constexpr unsigned size = 0x80000;
    static unsigned char snapshot[size]{};
    static bool active = false;
    static bool disabled = std::getenv("KL_ORIGINAL_P1") != nullptr;
    if (disabled) return original;
    if ((read(ram,0x377be4)>>8)!=0xe) {
        if (active) {
            std::memcpy(snapshot,ram+0x80000,size);
            active=false;
        }
        return original;
    }
    if (original!=0x62c980 && original!=0x63c980) return original;
    if (!active) {
        // Initially require zeroes. On a later visit recheck that the intervening
        // stage did not repurpose this region. Never clear or restore guest RAM.
        if (std::memcmp(snapshot,ram+0x80000,size)) {
            std::fprintf(stderr,"[p1] region in use, keeping default buffers\n");
            disabled=true;
            return original;
        }
        active=true;
    }
    return original==0x62c980 ? 0x80000 : 0xc0000;
}
inline void report(unsigned char* ram, unsigned gp) {
    static const bool logging=std::getenv("KL_P1_STATS")!=nullptr;
    if (!logging || (read(ram,0x377be4)>>8)!=0xe || gp<0x266c || gp>=0x2000000) return;
    auto base=read(ram,gp-0x266c);
    auto tail=read(ram,gp-0x2668)&0x1fffffff;
    static unsigned high=0;
    if(tail>=base && tail-base>high) {
        high=tail-base;
        std::fprintf(stderr,"[p1] base=%08x end=%08x high=%u qwords\n",base,tail,high/16);
    }
}
}
#endif
"""


def instrument(sources):
    from .devperf_gs import _once

    for func, pc in ((0x18EBF0, 0x18EC24), (0x107158, 0x107184), (0x18ECA8, 0x18ECC0)):
        name = f"sub_{func:08X}_0x{func:x}.cpp"
        marker = f"    // 0x{pc:x}:"
        action = (
            "klp1::report(rdram, GPR_U32(ctx,28));"
            if func == 0x18ECA8
            else "SET_GPR_U32(ctx,3,klp1::buffer(rdram,GPR_U32(ctx,3)));"
        )
        sources[name] = _P1 + _once(sources[name], marker, "    " + action + "\n" + marker)

