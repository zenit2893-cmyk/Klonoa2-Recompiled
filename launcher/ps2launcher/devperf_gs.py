"""Transformations of the private PAL runtime after optional overlays."""

from .models import LauncherError


def _once(source, marker, replacement):
    if source.count(marker) != 1:
        raise LauncherError(f"Изменилась версия PAL. Не найдена однозначная метка {marker}")
    return source.replace(marker, replacement)


# GIF packets often refer to a temporary VU/DMA buffer. Copy them at issue time.
# State lock protects writes and the ownership swap. The submit lock orders
# emergency flushes relative to a batch already detached by the display thread.
_QUEUE = r"""
namespace klgpu {
struct Command {
    enum Type { Gif, Upload, Reg } type;
    unsigned arg, length;
    size_t offset;
    uint64_t value;
};
struct PacketBatch {
    std::vector<Command> cmds;
    std::vector<uint8_t> bytes;
    void flush() {
        for(auto &c:cmds) {
            switch(c.type) {
            case Command::Gif: api().gif(c.arg,bytes.data()+c.offset,c.length); break;
            case Command::Upload: {
                uint64_t setup[4];
                std::memcpy(setup,bytes.data()+c.offset,32);
                api().upload(setup,bytes.data()+c.offset+32,c.length);
                break;
            }
            case Command::Reg: api().reg(c.arg,c.value); break;
            }
        }
        cmds.clear();
        bytes.clear();
    }
};
class BatchQueue {
    PacketBatch write, read;
    std::mutex submit;
    const bool direct = std::getenv("KL_SYNC_GS") != nullptr;
    void checkSpace() {
        if(write.bytes.size() >= 16*1024*1024 || write.cmds.size() >= 131072) {
            std::lock_guard<std::mutex> guard(submit);
            write.flush();
        }
    }
public:
    void gif(unsigned path, const uint8_t* src, unsigned length) {
        if(direct) return api().gif(path,src,length);
        checkSpace();
        const auto off=write.bytes.size();
        write.bytes.insert(write.bytes.end(),src,src+length);
        write.cmds.push_back({Command::Gif,path,length,off,0});
    }
    void upload(const uint64_t* setup,const uint8_t* src,unsigned length) {
        if(direct) return api().upload(setup,src,length);
        checkSpace();
        const auto off=write.bytes.size();
        auto p=reinterpret_cast<const uint8_t*>(setup);
        write.bytes.insert(write.bytes.end(),p,p+32);
        write.bytes.insert(write.bytes.end(),src,src+length);
        write.bytes.resize((write.bytes.size()+15)&~size_t(15));
        write.cmds.push_back({Command::Upload,0,length,off,0});
    }
    void reg(unsigned addr,uint64_t value) {
        if(direct) return api().reg(addr,value);
        checkSpace();
        write.cmds.push_back({Command::Reg,addr,0,0,value});
    }
    std::unique_lock<std::mutex> detach() {
        std::unique_lock<std::mutex> lock(submit);
        std::swap(read,write);
        return lock;
    }
    void frame(void* dst) {
        read.flush();
        api().frame(dst);
    }
};
static BatchQueue queue;

// The display thread owns the buffer from latch to DrawTexturePro. The EE
// continues filling the other command batch while we resolve the GS samples.
struct Scanout {
    std::vector<uint8_t> pixels;
    unsigned w=0,h=0,rows=0,scale=1;
    uint64_t serial=0;
    bool field=true, ready=false;
    bool resolve(const GSPresentationRequest &req) {
        auto &driver=api();
        if (!driver.scale || !driver.scaled || std::getenv("KL_LEGACY_GS")) return false;
        const int s=driver.scale();
        if(s<2 || s>4) return false;
        // Mixed CRTs, PMODE backgrounds and the software backend retain
        // the existing compositing path. PAL gameplay uses CRT2 alone.
        const unsigned mode=req.pmode&3u;
        if(mode!=1 && mode!=2) return false;
        const auto display=mode==1 ? req.display1 : req.display2;
        const auto fb=mode==1 ? req.dispfb1 : req.dispfb2;
        const unsigned width=(((display>>32)&4095)+1)/(((display>>23)&15)+1);
        const unsigned height=((display>>44)&2047)+1;
        if(width<64 || width>640 || height<64 || height>512) return false;
        unsigned fbp=fb&511, fbw=(fb>>9)&63, psm=(fb>>15)&31;
        unsigned x=(fb>>32)&2047, y=(fb>>43)&2047;
        if(req.hasPreferredSource && req.preferredDestFbp==fbp) {
            // Preferred frames use 256-byte blocks, unlike DISPFB's 8 KiB pages.
            if(!req.preferredSource.fbw || (req.preferredSource.fbp&31u)) return false;
            fbp=req.preferredSource.fbp>>5;
            fbw=req.preferredSource.fbw;
            psm=req.preferredSource.psm;
            x=y=0;
        }
        const auto lines=field && height>=448 ? height/2 : height;
        if(!fbw || (psm!=0 && psm!=1 && psm!=2 && psm!=10)) return false;
        pixels.resize(size_t(width)*lines*s*s*4);
        queue.frame(nullptr);
        if(driver.scaled(pixels.data(),fbp,fbw,psm,x,y,width,lines)!=s) {
            scale=1;
            return false;
        }
        w=width; h=height; rows=lines; scale=s;
        ++serial;
        ready=true;
        return true;
    }
};
static thread_local Scanout scan;
}
void klBeginScanout(bool field) {
    klgpu::scan.field=field;
    klgpu::scan.ready=false;
}
void klNativeScanout() { klgpu::scan.scale=1; }
const uint8_t* klNewScanout(unsigned &width,unsigned &height,unsigned &scale) {
    const auto &s=klgpu::scan;
    if(!s.ready) return nullptr;
    width=s.w; height=s.h; scale=s.scale;
    return s.pixels.data();
}
const uint8_t* klScaledFrame(unsigned width,unsigned rows,unsigned &scale,uint64_t *serial) {
    const auto &s=klgpu::scan;
    if(s.scale<2 || s.w!=width || s.rows!=rows) return nullptr;
    scale=s.scale;
    if(serial) *serial=s.serial;
    return s.pixels.data();
}
"""


def batch_gif(s):
    s = _once(s, '#include "kl_gpu.h"', '#include "kl_gpu.h"\n' + _QUEUE)
    s = _once(
        s,
        "frame=reader.Present(request);",
        r"""frame=reader.PresentSnapshot(request);
        // Between stages PAL temporarily turns off both GS read circuits.
        // Display the configured background instead of the debug MAGENTA tile.
        if(!frame && !(request.pmode & 3u)) {
            frame.width=kHostFrameWidth;
            frame.height=448;
            frame.pixels.resize(size_t(frame.width)*frame.height*4);
            const uint32_t rgba=uint32_t(request.bgcolor) | 0xff000000u;
            for(size_t i=0;i<frame.pixels.size();i+=4)
                std::memcpy(frame.pixels.data()+i,&rgba,4);
            if(std::getenv("KL_FRAME_PROFILE"))
                std::fprintf(stderr,"[blank] PMODE off tick=%llu bg=%08x\n",request.vsyncTick,rgba);
        }""",
    )
    s = _once(
        s,
        "void GS::latchHostPresentationFrame()\n{",
        """void GS::latchHostPresentationFrame()
{
    std::unique_lock<std::mutex> submission;""",
    )
    s = _once(
        s,
        "request = buildPresentationRequestUnlocked();",
        """request = buildPresentationRequestUnlocked();
        if (klgpu::active()) submission = klgpu::queue.detach();""",
    )
    s = _once(
        s,
        "klgpu::api().frame(vram.data());",
        """if(klgpu::scan.resolve(request)) return;
        klgpu::queue.frame(vram.data());
        submission.unlock();""",
    )
    for op in ("gif", "upload", "reg"):
        s = s.replace(f"klgpu::api().{op}(", f"klgpu::queue.{op}(")
    return s


def scanout(s):
    # kl_frame already handed this thread its own 4 MiB snapshot. Going via
    # Present would copy that entire buffer to snapshotBackend a second time.
    marker = "PresentationFrame Present(const GSPresentationRequest &request) override;"
    return _once(
        s,
        marker,
        marker
        + """
    PresentationFrame PresentSnapshot(const GSPresentationRequest &request) {
        return PresentFromLocalMemory(request);
    }""",
    )


def notify_display(s):
    # Only the display thread waits here. The EE keeps its original deadlines.
    start = "m_runtime.memory().gs().vsyncTick.store(m_vsyncTick, std::memory_order_release);"
    s = _once(
        s,
        start,
        start
        + """
        extern void klSignalVBlank(uint64_t);
        klSignalVBlank(0);""",
    )
    # DISPFB is updated by guest callbacks during the blanking interval.
    # Read it at the end of VBlank, after the screen has been switched.
    marker = "case EeEventType::VBlankEnd:\n        dispatchIrq(false, 3u);"
    return _once(
        s,
        marker,
        marker
        + """
        extern void klSignalVBlank(uint64_t);
        klSignalVBlank(event.value);""",
    )


def sync_display(s):
    s = _once(
        s,
        '#include "ps2_runtime.h"',
        """#include "ps2_runtime.h"
#include <condition_variable>
#include <mutex>
namespace {
    std::mutex klDisplayLock;
    std::condition_variable klDisplayReady;
    uint64_t klLastBlankEnd = 0;
}
void klSignalVBlank(uint64_t endedTick) {
    // Serialize the notification with the predicate's transition to sleep.
    std::lock_guard lock(klDisplayLock);
    if(endedTick) klLastBlankEnd = endedTick;
    klDisplayReady.notify_one();
}""",
    )
    s = _once(
        s,
        "    targetFn(rdram, ctx, this);",
        r"""    static const bool profileEE = std::getenv("KL_EE_PROFILE") != nullptr;
    if (profileEE) {
        using Clock = std::chrono::steady_clock;
        auto start=Clock::now();
        targetFn(rdram,ctx,this);
        auto ms=std::chrono::duration<double,std::milli>(Clock::now()-start).count();
        static thread_local unsigned reports=0;
        if(ms>25 && reports++<160) std::fprintf(stderr,
            "[ee-slow] pc=%08x from=%08x ms=%.2f\n",targetPc,sourcePc,ms);
    } else targetFn(rdram, ctx, this);""",
    )
    # Avoid two drifting 60Hz timers, sampling each guest VBlank once when
    # possible. A timeout keeps the UI responsive even when the game stalls.
    s = _once(
        s,
        "SetTargetFPS(60);",
        'SetTargetFPS(std::getenv("KL_GPU") && !std::getenv("KL_HOST_TIMER") ? 0 : 60);',
    )
    s = _once(
        s,
        "const uint64_t currentTick = rt->eeScheduler().currentVSyncTick();",
        """
    using KlClock = std::chrono::steady_clock;
    static const bool traceFrames = std::getenv("KL_FRAME_PROFILE") != nullptr;
    const auto waitStart = KlClock::now();
    auto readTick = [&]{ return rt->memory().gs().vsyncTick.load(std::memory_order_acquire); };
    uint64_t currentTick = readTick();
    static const bool syncToGuest = std::getenv("KL_GPU") && !std::getenv("KL_HOST_TIMER");
    if (syncToGuest && s_hasLatchedInitialFrame && currentTick == s_lastPresentationTick) {
        std::unique_lock lock(klDisplayLock);
        klDisplayReady.wait_for(lock,std::chrono::milliseconds(25),[&]{
            return (currentTick = readTick()) != s_lastPresentationTick;
        });
        // The guest blanking period is 500 us. If EE work postpones its
        // end event, keep presenting instead of waiting for the whole job.
        if(currentTick != s_lastPresentationTick)
            klDisplayReady.wait_for(lock,std::chrono::milliseconds(1),[&]{
                return klLastBlankEnd >= currentTick;
            });
    }
    const auto latchStart = KlClock::now();
    const auto prevTick = s_lastPresentationTick;
""",
    )
    # Missing scanout is not a valid new frame. Keep the existing texture
    # (initially blank) and its dimensions. PMODE backgrounds and legitimate
    # black frames arrive via the normal upload and must not be suppressed.
    s = _once(
        s,
        """        Image blank = GenImageColor(FB_WIDTH, FB_HEIGHT, MAGENTA);
        UpdateTexture(tex, blank.data);
        UnloadImage(blank);
        outWidth = FB_WIDTH;
        outHeight = DEFAULT_DISPLAY_HEIGHT;
        s_lastWidth = outWidth;
        s_lastHeight = outHeight;
        s_hasUploadedFrame = true;
        return;""",
        r"""        if(traceFrames) std::fprintf(stderr,"[present] no scanout tick=%llu\n",currentTick);
        outWidth = s_lastWidth ? s_lastWidth : FB_WIDTH;
        outHeight = s_lastHeight ? s_lastHeight : DEFAULT_DISPLAY_HEIGHT;
        return;""",
    )
    marker = (
        "        UpdateTextureRec(tex, Rectangle{0,0,float(width),float(rows)}, s_scratch.data());"
    )
    return _once(
        s,
        marker,
        r"""        if(traceFrames) {
            static auto previous = KlClock::now();
            const auto sent = KlClock::now();
            auto ms=[](auto d){return std::chrono::duration<double,std::milli>(d).count();};
            if(ms(sent-previous)>21 || currentTick!=prevTick+1)
                std::fprintf(stderr,"[present] tick=%llu prev=%llu gap=%.2f window=%.2f wait=%.2f scanout=%.2f\n",
                    currentTick,prevTick,ms(sent-previous),ms(waitStart-previous),
                    ms(latchStart-waitStart),ms(sent-latchStart));
            previous=sent;
        }
"""
        + "        if (!scaledPixels)\n    " + marker,
    )


def empty_dma(s):
    # A tag-only chain can finish without producing a single byte. Preserve that
    # completion through processPendingTransfers, which signals D_STAT/interrupts
    # and releases CHCR.STR. A blocked REFS or unreadable tag is not a completion.
    s = s.replace("uint32_t kDStadr = 0x1000E020u;", "uint32_t kDStadr = 0x1000E060u;")
    s = _once(
        s,
        "bool stalled = false;\n                    if (m_stalledDrainChannel",
        """bool stalled = false;
                    bool terminated = false;
                    if (m_stalledDrainChannel""",
    )
    s = _once(
        s,
        "if (endChain)\n                            break;",
        """if (endChain) {
                            terminated = true;
                            break;
                        }""",
    )
    s = _once(
        s,
        "if (!chainBuf.empty())\n                    {",
        """if (!chainBuf.empty() || terminated)
                    {""",
    )
    return s


def sync_path(s):
    # GIF/VIF transfers run on this same thread. Polling those four emulated
    # registers does not advance DMA, so retry by servicing pending transfers.
    start = s.index("            uint32_t count = 0;", s.index("void sceGsSyncPath("))
    end = s.index("            setReturnS32(ctx, 0);", start)
    return (
        s[:start]
        + r"""
            auto blocked = [&] {
                if (mem.readIORegister(0x10009000) & 0x100) return 0x10009000u;
                if (mem.readIORegister(0x1000A000) & 0x100) return 0x1000A000u;
                if (mem.readIORegister(0x10003C00) & 0x1F000003) return 0x10003C00u;
                if (mem.readIORegister(0x10003020) & 0xC00) return 0x10003020u;
                return 0u;
            };
            if (blocked()) {
                mem.processPendingTransfers();
                if (auto address = blocked()) {
                    static unsigned failures=0;
                    if (failures++<12) std::fprintf(stderr,
                        "[dma] path remains blocked reg=%08x value=%08x qwc=%08x tag=%08x\n",
                        address,mem.readIORegister(address),mem.readIORegister(address+0x20),
                        mem.readIORegister(address+0x30));
                    setReturnS32(ctx,-1);
                    return;
                }
            }
"""
        + s[end:]
    )
