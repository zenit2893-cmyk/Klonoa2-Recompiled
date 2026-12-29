"""Localize PAL time records in both the text table and the game's own HUD packets.

SCES_503.54 DrawGameScreen 195E28 calls nkDrawTimer 2292B8. The in-game
labels bypass the menu string table. Only 2294C8 (TIME) and 229518 (BEST)
use the two texture descriptors below. Other calls to 2287B0 draw digits,
separators etc. Keep those, and the original 3D lives/hearts/key models.
"""

from .kl_profile import insert
from .models import LauncherError

ITEMS = {
    0x110: ("ВРЕМЯ", "ЧАС", "ЧАС"),
    0x111: ("ОБЩЕЕ ВРЕМЯ", "ЗАГАЛЬНИЙ ЧАС", "АГУЛЬНЫ ЧАС"),
    0x112: ("РЕКОРД", "РЕКОРД", "РЭКОРД"),
}

# Seven field rows become fourteen display rows. The heavy left strokes
# and one-field dark offset follow the white counter next to the label.
_GLYPHS = {
    "В": (30, 27, 27, 30, 27, 27, 30),
    "Р": (30, 27, 27, 30, 24, 24, 24),
    "Е": (31, 24, 24, 30, 24, 24, 31),
    "М": (17, 27, 31, 21, 17, 17, 17),
    "Я": (15, 27, 27, 15, 11, 19, 19),
    "Ч": (19, 19, 19, 15, 3, 3, 3),
    "А": (14, 27, 27, 31, 27, 27, 27),
    "С": (15, 24, 24, 24, 24, 24, 15),
    "К": (25, 26, 28, 28, 26, 25, 25),
    "О": (14, 27, 27, 27, 27, 27, 14),
    "Д": (14, 10, 10, 10, 10, 31, 17),
    "Э": (30, 3, 3, 15, 3, 3, 30),
}


def _boxes(text):
    """Cover ink with disjoint GS sprites. Merge equal runs between rows."""
    boxes = []
    runs = {}
    for y in range(7):
        row = "0".join(f"{_GLYPHS[char][y]:05b}" for char in text)
        x = 0
        while (x := row.find("1", x)) != -1:
            stop = (row + "0").index("0", x)
            box = runs.get((x, stop))
            if box and box[3] == y:
                box[3] += 1
            else:
                box = [x, y, stop, y + 1]
                boxes.append(box)
                runs[x, stop] = box
            x = stop
    return boxes


def _tables():
    rows = []
    for i, words in enumerate((ITEMS[0x110], ITEMS[0x112])):
        for j, text in enumerate(words):
            boxes = _boxes(text)
            seq = ",".join("{%d,%d,%d,%d}" % tuple(b) for b in boxes)
            rows.append(f"{{{len(text) * 6 - 1},{len(boxes)},{{{seq}}}}}")
    return ",\n".join(rows)


# Intercept after the sprite has been built so all original caller-visible
# registers, transforms, blink tint, and TEX0 writes remain unchanged.
_RUNTIME = r"""
namespace kl_hud {
struct Box { uint8_t x,y,r,b; };
struct Label { unsigned width, count; Box boxes[64]; };
static constexpr Label labels[] = {
    KL_LABEL_TABLE
};
static void timer(uint8_t* rdram, R5900Context* ctx, PS2Runtime* runtime){
    const auto desc = GPR_U32(ctx,18);
    if(desc!=0x3cf360u && desc!=0x3cf378u) return;
    const auto ret = READ32(GPR_U32(ctx,29)+0xa0u);
    const bool best = desc==0x3cf378u;
    if(ret!=(best?0x229520u:0x2294d0u)) return;
    static const int lang=[]{
        const char* s=std::getenv("KL_LANG");
        if(!s || !*s) return -1;
        if(!std::strcmp(s,"ru")) return 0;
        if(!std::strcmp(s,"uk")) return 1;
        if(!std::strcmp(s,"be")) return 2;
        return -1;
    }();
    if(lang<0) return;
    const Label& label=labels[(best?3:0)+lang];
    const uint32_t pp=GPR_U32(ctx,17);
    const uint32_t buf=READ32(pp);
    const uint32_t end=READ32(pp+4);
    if(buf!=0x70000000u || end<15 || end>1024) return;
    const uint32_t index=end-13;
    // Leave room for eight counter sprites after each label, a second
    // label and the packet terminator. On any layout change keep the stock sprite.
    const auto reserve=best?128u:128u+2u+6u+4u*labels[3+lang].count+128u;
    const auto length=6u+4u*label.count;
    if(index+length+reserve>1024u) return;
    uint32_t ptr=buf+index*16u;
    if(READ64(ptr)!=0x31ae400000008004ull || READ64(ptr+8)!=0x413u) return;
    const uint32_t rgb=ptr+2*16u;
    const uint32_t xyz=ptr+3*16u;
    auto channel=[](uint32_t val){ return val>=128?255u:val*2u; };
    const unsigned r=channel(READ32(rgb)),g=channel(READ32(rgb+4)),b=channel(READ32(rgb+8));
    const unsigned a=READ32(rgb+12)&255u;
    const uint64_t z=READ64(xyz+8);
    const unsigned left=READ32(xyz);
    const unsigned top=READ32(xyz+4);
    const unsigned bottom=READ32(xyz+9*16u+4);
    if(bottom<=top || bottom-top>512u) return;
    // Vertices are fixed point in the PAL HUD's interlaced coordinate system.
    // The first timer digit begins at x + 100 pixels.
    const auto originX=left+(92u-label.width*2u)*16u;
    const auto originY=top+(bottom-top>112u ? ((bottom-top-112u)/32u)*16u : 0u);
    auto qword=[&](uint64_t lo, uint64_t hi){
        WRITE64(ptr,lo); WRITE64(ptr+8,hi); ptr+=16;
    };
    constexpr uint64_t prim=(uint64_t(0x246u)<<47)|(1ull<<46);
    for(unsigned layer=0;layer<2;layer++){
        // PACKED RGBAQ; PRE selects an untextured GS sprite on context 2.
        qword((1ull<<60)|prim|1ull,1u);
        qword(layer ? (r|(uint64_t(g)<<32)) : (12ull|(17ull<<32)),
              (layer?b:30u)|(uint64_t(a)<<32));
        qword((2ull<<60)|(layer?0x8000u:0u)|label.count,0x44u);
        const auto x=originX+(layer?0u:16u),y=originY+(layer?0u:16u);
        for(unsigned n=0;n<label.count;++n){
            const auto v=label.boxes[n];
            qword((x+32u*v.x)|(uint64_t(y+16u*v.y)<<32),z);
            qword((x+32u*v.r)|(uint64_t(y+16u*v.b)<<32),z);
        }
    }
    WRITE32(pp+4,index+length);
    if(std::getenv("KL_HUD_TRACE")){
        static unsigned seen=0;
        if(!(seen & (1u<<best))){
            seen|=1u<<best;
            std::fprintf(stderr,"[hud] label=%u lang=%d x=%u y=%u h=%u sprites=%u\n",
                         best?1u:0u,lang,originX,originY,bottom-top,label.count*2u);
        }
    }
}
}
"""


def instrument(sources):
    name = "sub_002287B0_0x2287b0.cpp"
    if name not in sources:
        raise LauncherError("Нет функции таймера Klonoa 2 PAL.")
    runtime = _RUNTIME.replace("KL_LABEL_TABLE", _tables())
    code = insert(
        sources[name],
        '#include "ps2_stubs.h"',
        "#include <cstdlib>\n#include <cstring>\n#include <cstdio>\n" + runtime,
    )
    sources[name] = insert(code, "ctx->pc = 0x228e18u;", "kl_hud::timer(rdram,ctx,runtime);")
