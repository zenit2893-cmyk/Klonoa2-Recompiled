"""Instrumentation for the identified European retail executable only."""

import re
from hashlib import sha256
from pathlib import Path

from .models import LauncherError

PAL_ID = "f7bb6a91be73e0a75bcbb53cc343ec0b88637198d094517c83a3df365aa11e3e"
LEVELS = [i << 8 for i in [1, 2, *range(4, 20), 21, 22, 23, 24, 26, 27]]


def supported(project):
    if project.serial != "SCES_503.54" or not project.disc:
        return False
    boot = Path(project.disc.boot_elf)
    if not boot.is_absolute():
        boot = Path(project.disc.files_dir) / boot
    return boot.is_file() and sha256(boot.read_bytes()).hexdigest() == PAL_ID


# The game thread consumes one-shot commands between calls to MainFunc.
RUNTIME = r"""
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
namespace ps2lab {
inline unsigned rays=0, hits=0, bad=0, blocks=0;
inline float nearest=65535;
inline bool stopRequested=false;
inline void ray(float distance,float length,int n){
    ++rays;
    if(n>0)++blocks;
    if(!std::isfinite(distance)||!std::isfinite(length)||length<0||distance<0)++bad;
    else if(distance<65535 && distance<=length){
        ++hits;if(distance<nearest)nearest=distance;
    }
}
inline void tick(unsigned char* mem){
    auto read=[&](unsigned a){unsigned v;std::memcpy(&v,mem+a,4);return v;};
    auto put=[&](unsigned a,unsigned v){std::memcpy(mem+a,&v,4);};
    static unsigned cycle=0,last=~0u,lastFrame=0,pending=0,stable=0,ack=0,entering=0;
    unsigned level=read(0x377be4),fr=read(0x377bec),mode=read(0x380284);
    bool active=read(0x380280)==1 && mode==2 && !read(0x377f34);
    // Both GameFlow and a same-area retry reset the frame counter. The
    // preceding tick's rays and actor pointer belong to the previous scene.
    bool changed=level!=last || fr<lastFrame;
    if(changed){
        rays=hits=bad=blocks=0;
        nearest=65535;
    }
    if(changed||!active)stable=0;
    if(active)++stable;
    last=level;
    lastFrame=fr;
    unsigned ptr=read(0x377f6c)&0x1ffffff;
    bool valid=ptr>=0x100000 && ptr<=0x1ffffb0 && level>=0x100 &&
               level<0x1e00 && active && fr!=0;
    if(entering && valid && level==entering){
        // Direct entry skips the new-game profile setup. Restore the initial
        // reserve once, before applying explicit commands (including zero).
        if(!read(0x377fe8)){
            put(0x377fe8,level==0x1200 || level==0x1300 ? 1u : 3u);
        }
        entering=0;
    }
    const unsigned previousAck=ack;
    if((++cycle%4)==1){
        if(auto f=std::fopen("lab.cmd","rb")){
            unsigned seq=0,op=0,value=0;
            int n=std::fscanf(f,"%u %u %u",&seq,&op,&value);
            std::fclose(f);
            if(n==3 && seq!=ack && seq!=0){
                if(op==1 && value && value<0x1e00 && !(value&255) &&
                    (LEVEL_BITS & (1u<<(value>>8)))){pending=value;ack=seq;}
                if(op==2 && value>=1 && value<=3 && valid){
                    put(0x377fe0,value);ack=seq;
                }
                if(op==3 && value<=99 && valid){
                    put(0x377fe8,value);ack=seq;
                }
                if(op==4 && !value){stopRequested=true;ack=seq;}
            }
        }
    }
    if(pending && stable>=30 && !stopRequested){
        put(0x377f34,pending);
        entering=pending;
        valid=false;
        std::fprintf(stderr,"[lab] warp=%04x\n",pending);
        pending=0;stable=0;
    }
    // Keep command polling and acknowledgements responsive even when the
    // economy profile batches periodic coordinate and ray reports.
    static const unsigned samplePeriod=[]{
        const char* mode=std::getenv("KL_ECO");
        return mode && mode[0]=='1' ? 24u : 12u;
    }();
    if(changed || cycle%samplePeriod==0 || previousAck!=ack){
        float pos[3]={};
        if(valid)std::memcpy(pos,mem+ptr+0x30,12);
        std::fprintf(stderr,"[lab] seq=%u level=%04x mode=%u frame=%u player=%u hp=%u lives=%u x=%.3f y=%.3f z=%.3f rays=%u blocks=%u hits=%u invalid=%u near=%.3f\n",
            ack,level,mode,fr,unsigned(valid),read(0x377fe0),read(0x377fe8),pos[0],pos[1],pos[2],rays,blocks,hits,bad,nearest);
        std::fflush(stderr);rays=hits=bad=blocks=0;nearest=65535;
    }
}
}
"""


def insert(s, anchor, code):
    if s.count(anchor) != 1:
        raise LauncherError(
            f"Версия генератора отличается. Не удалось найти однозначную метку {anchor}."
        )
    return s.replace(anchor, anchor + "\n    " + code)


def runtime_header():
    return RUNTIME.replace("LEVEL_BITS", hex(sum(1 << (i >> 8) for i in LEVELS)) + "u")


def instrument(sources):
    def source(addr):
        name = next((x for x in sources if x.lower().endswith(f"_0x{addr:x}.cpp")), None)
        if not name:
            raise LauncherError(f"Нет функции {addr:08X} в этом варианте рекомпиляции")
        return name

    # PAL menu table at 0x372be8. Let the card check (1..4) finish, then
    # route only the 1e00 refresh selector (5) to the Namco job (11).
    # Keep the original transition's queue pop, fade and next-scene logic.
    # The PS2's 60 Hz option execs NTSC.ELF, but the PC scheduler already
    # supplies a 16667 us VBlank. Do not switch binaries or simulate keys.
    transition = source(0x180248)
    sources[transition] = insert(
        sources[transition],
        "    // 0x18024c: 0x4600009  bltz        $v1, . + 4 + (0x9 << 2)",
        """if (GPR_U32(ctx, 3) == 5u && READ32(0x377be4u) == 0x1e00u) {
        SET_GPR_S32(ctx, 3, 11);
    }""",
    )
    frame = source(0x1A6300)
    ray = source(0x1B25F8)
    from . import devretry

    header = devretry.instrument(sources, runtime_header())
    for name, addr, call in [
        (
            frame,
            0x1A6300,
            "ps2lab::tick(rdram); if(ps2lab::stopRequested){runtime->requestStop();return;}",
        ),
        (ray, 0x1B2720, "ps2lab::ray(ctx->f[20],ctx->f[21],int(GPR_U32(ctx,19)));"),
    ]:
        s = sources[name]
        marker = f"label_{addr:x}:"
        if marker not in s:
            marker = f"ctx->pc = 0x{addr:x}u;"
        sources[name] = (
            "#ifndef PS2LAB_IMPL\n#define PS2LAB_IMPL\n"
            + header
            + "\n#endif\n"
            + insert(s, marker, call)
        )
    reg = "register_functions.cpp"
    # 1A00 resumes at 0x128004 after a JAL whose delay slot was also
    # identified as a new procedure. Resume after that already executed slot.
    for addr, owner in [(0x1F6980, 0x1F6830), (0x1F6D58, 0x1F6830), (0x128004, 0x128000)]:
        if f"// 0x{addr:x}\n" in sources[reg]:
            continue
        name = source(owner)
        s = sources[name]
        s = insert(s, "switch (ctx->pc) {", f"case 0x{addr:x}u: goto lab_{addr:x};")
        s = insert(s, f"    // 0x{addr:x}:", f"lab_{addr:x}: //")
        sources[name] = s
        func = re.search(r"void (\w+)\(uint8_t\* rdram", s)[1]
        sources[reg] = insert(
            sources[reg],
            "GeneratedFunctionTableInitializer() {",
            f"g_ps2RecompiledFunctionTable[{(addr - 0x100000) // 4}] = {func};",
        )
