"""PAL cutscene pages. Replace the guest's font sprites without changing story timing."""

from pathlib import Path

from .models import LauncherError

DATA = Path(__file__).resolve().parents[1] / "kltext"


def catalogue(base=DATA):
    pages = {}
    for line in (base / "pagekeys.tsv").read_text(encoding="utf-8-sig").splitlines():
        ident, key = line.split("\t")
        pages[int(ident)] = (key, ["", "", ""])
    for file in sorted(base.glob("*.lang.tsv")):
        for i, line in enumerate(file.read_text(encoding="utf-8-sig").splitlines(), 1):
            if not line.strip() or line.startswith("#"):
                continue
            columns = line.split("\t")
            if len(columns) != 4 or not columns[0].isdigit() or int(columns[0]) not in pages:
                raise LauncherError(
                    f"{file.name}, строка {i}. Ожидается номер и три перевода через табуляцию."
                )
            key, row = pages[int(columns[0])]
            for j, text in enumerate(columns[1:]):
                text = text.strip().replace("<66>", "-").replace("<69>", '"')
                if "\x00" in text or len(text.encode("utf8")) > 1024:
                    raise LauncherError(f"{file.name}, строка {i}. Ошибка длины или нулевой байт.")
                if row[j] and row[j] != text:
                    raise LauncherError(f"Два перевода реплики {columns[0]}.")
                row[j] = text
    return pages


def install(disc, lang="ru"):
    if lang == "en":
        # Restore the native script even for runners built before the English
        # language guard. Do not remove any files from the original extraction.
        for sidecar in ("kl_font4.bin", "kl_dialogue.tsv"):
            (Path(disc) / sidecar).unlink(missing_ok=True)
        return
    from kltext.native import pack

    from .developer import atomic

    pages = catalogue()
    atomic(Path(disc) / "kl_font4.bin", pack(pages))
    payload = "".join(
        f"{key}\t{i:04d}\t" + "\t".join(row) + "\n" for i, (key, row) in pages.items()
    )
    atomic(Path(disc) / "kl_dialogue.tsv", payload.encode("utf-8"))


_RUNTIME = r"""
#include <cstdio>
#include <cstdlib>
#include <cstdint>
#include <cstring>
#include <unordered_map>
#include <vector>

namespace kl_dialogue {
constexpr unsigned first=0x70000130u;
constexpr unsigned maxSprites=(0x4000u-0x130u-9*16)/96;
static bool logging(){return std::getenv("KL_MENU_LOG")!=nullptr;}
struct Sprite {uint16_t x,y,u,v,tw,w,trigger;};
static_assert(sizeof(Sprite)==14);
struct Layout {uint32_t id;std::vector<Sprite> sprites;};
struct Font {
    unsigned char pixels[336*256]{};
    bool uploaded=false;
    std::unordered_map<uint64_t,Layout> lines;
    Font(){
        auto lang=std::getenv("KL_LANG");
        if(!lang || (std::strcmp(lang,"ru") && std::strcmp(lang,"uk") && std::strcmp(lang,"be")))return;
        unsigned l=std::strcmp(lang,"uk")==0 ? 1u : std::strcmp(lang,"be")==0 ? 2u : 0u;
        auto f=std::fopen("kl_font4.bin","rb");
        if(!f)return;
        std::fseek(f,l*sizeof pixels,SEEK_SET);
        bool valid=std::fread(pixels,sizeof pixels,1,f)==1;
        std::fseek(f,3*sizeof pixels,SEEK_SET);
        uint64_t key;
        while(valid && std::fread(&key,sizeof key,1,f)==1) {
            uint32_t h[3]={};
            if(std::fread(h,sizeof h,1,f)!=1 || h[2]>maxSprites || !h[2]){valid=false;break;}
            if(h[0]!=l){std::fseek(f,h[2]*sizeof(Sprite),SEEK_CUR);continue;}
            Layout line{h[1],{}};
            line.sprites.resize(h[2]);
            if(std::fread(line.sprites.data(),sizeof(Sprite),h[2],f)!=h[2]){valid=false;break;}
            for(const auto& s:line.sprites)
                if(s.x+s.w>640 || s.y>227 || s.u+s.tw>512 || s.v>312 || s.trigger>=maxSprites)
                    valid=false;
            lines.emplace(key,std::move(line));
        }
        std::fclose(f);
        if(!valid || lines.size()!=593)lines.clear();
        if(logging())std::fprintf(stderr,"[dialogue] PAL native font lang=%s pages=%zu\n",lang,lines.size());
    }
};
static Font& font(){static Font file;return file;}

// Patch only guest RAM for the two verified PSMT4 uploads. Keep the 100
// original Latin glyphs, palette, page decoration and cursor sprites intact.
static void upload(uint8_t* mem,uint32_t arg) {
    auto& atlas=font();
    atlas.uploaded=false;
    const uint32_t base=arg&0x1ffffffu;
    if(base<0x100000 || base>0x1fe8000 || atlas.lines.empty())return;
    uint8_t* p=mem+base;
    auto word=[&](unsigned a){uint32_t w;std::memcpy(&w,p+a,4);return w;};
    auto match=[&](unsigned off,unsigned y,unsigned height){
        return word(off+4)==0x14082460u && word(off+8)==0x50
               && word(off+20)==(y<<16) && word(off+24)==0x51
               && word(off+32)==512 && word(off+36)==height && word(off+40)==0x52
               && word(off+56)==0x53 && word(off+64)==height*16;
    };
    for(unsigned start=0;start<0x400;start+=16) {
        if(!match(start,240,100) || !match(start+0x6500,0,240))continue;
        uint8_t* top=p+start+0x6550;
        std::memcpy(top,atlas.pixels,96*256);
        std::memcpy(top+192*256,atlas.pixels+192*256,48*256);
        std::memcpy(p+start+0x50,atlas.pixels+240*256,96*256);
        atlas.uploaded=true;
        break;
    }
    if(logging())std::fprintf(stderr,"[dialogue] GMS=%08x native=%d first=%08x\n",arg,int(atlas.uploaded),word(0));
}
static uint64_t identify(const uint8_t* mem,uint32_t arg) {
    auto u16=[&](uint32_t a){uint16_t w;std::memcpy(&w,mem+a,2);return w;};
    auto u32=[&](uint32_t a){uint32_t w;std::memcpy(&w,mem+a,4);return w;};
    uint32_t base=arg & 0x1ffffffu;
    if(base<0x100000 || base>0x1ffffc0u) return 0;
    uint32_t a=u32(base+12)&0x1ffffffu;
    if (a<0x100000 || (a&1) || a>0x1fffc00u) return 0;
    int firstItem=0;
    while(firstItem<12 && u16(a+2*firstItem)!=0xfffcu) firstItem++;
    if (firstItem==12) return 0;
    uint64_t key=14695981039346656037ull;
    for(int i=firstItem;i<512;i++){
        uint16_t w=u16(a+2*i);
        if (w==0xffffu || w==0xfffeu) return key;
        key=(key^w)*1099511628211ull;
    }
    return 0;
}

// Recompose the existing packed UV/RGBA/XYZ sprites after the game has
// computed voice timing, opacity and page progression. Keep the original
// draw order, header, GS test state and the caller's advance-arrow logic.
template<class Read,class Write>
uint32_t emit(uint8_t* mem,uint32_t owner,uint32_t tail,Read read,Write write) {
    auto& atlas=font();
    if(!atlas.uploaded || tail<=first || tail>first+maxSprites*96 || (tail-first)%96)return tail;
    auto key=identify(mem,owner);
    auto hit=atlas.lines.find(key);
    if(hit==atlas.lines.end())return tail;
    constexpr uint32_t dma=0x700000d0u,gif=dma+0x50;
    unsigned n=(tail-first)/96;
    auto tag=read(dma),loops=read(gif);
    if((tag&65535)!=5+6*n || (loops&32767)!=2*n)return tail;
    uint32_t alphas[maxSprites]{};
    for(unsigned i=0;i<n;++i)alphas[i]=read(first+i*96+0x1c);
    unsigned count=0;
    for(const auto& s:hit->second.sprites) {
        if(s.trigger>=n)break;
        uint32_t a=alphas[s.trigger];
        uint32_t u=uint32_t(s.u)*16+8, v=uint32_t(s.v)*16+8;
        uint32_t x=0x6c00+uint32_t(s.x)*16,y=0x7800+uint32_t(s.y)*16;
        uint32_t pkt[24]={u,v,0,0,128,128,128,a,x,y,0xffffffffu,0,
                          u+uint32_t(s.tw)*16,v+24*16,0,0,128,128,128,a,
                          x+uint32_t(s.w)*16,y+12*16,0xffffffffu,0};
        for(unsigned j=0;j<24;++j)write(first+96*count+4*j,pkt[j]);
        ++count;
    }
    write(dma,(tag&0xffff0000u)|(5+count*6));
    write(gif,(loops&0xffff8000u)|(count*2));
    if(logging()){
        static uint64_t last=0;
        if(last!=key){
            last=key;
            std::fprintf(stderr,"[dialogue] page=%04u sprites=%zu native=1\n",hit->second.id,hit->second.sprites.size());
        }
    }
    return first+count*96;
}
}

"""


def instrument(sources):
    name = next((x for x in sources if x.lower().endswith("_0x115b98.cpp")), None)
    if not name:
        raise LauncherError("Не найдена функция диалога PAL.")
    src = sources[name]
    for pc, statement in (
        ("115bd8", "kl_dialogue::upload(rdram,GPR_U32(ctx,4));"),
        (
            "115c30",
            """{
        uint32_t endPtr=kl_dialogue::emit(rdram,GPR_U32(ctx,16),GPR_U32(ctx,2),
            [&](uint32_t addr)->uint32_t {return READ32(addr);},
            [&](uint32_t addr,uint32_t value){WRITE32(addr,value);});
        SET_GPR_U32(ctx,2,endPtr);
    }""",
        ),
    ):
        marker = f"    // 0x{pc}:"
        if src.count(marker) != 1:
            raise LauncherError(f"Не найден вход PAL {pc}.")
        src = src.replace(marker, "    " + statement + "\n" + marker, 1)
    sources[name] = _RUNTIME + "\n" + src
