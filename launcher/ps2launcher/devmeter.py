"""Measure changes in the texture uploaded to the window, independently of vblank."""

from pathlib import Path

from .models import LauncherError


_BORDERLESS = r"""
namespace klvideo {
// Raylib remembers the previous window geometry in ToggleBorderlessWindowed.
// Cover the entire monitor, including the taskbar, only while playing.
static void syncBorderless(bool force) {
    if (!IsWindowState(FLAG_BORDERLESS_WINDOWED_MODE)) return;
    if (!IsWindowFocused() || IsWindowMinimized()) {
        if (IsWindowState(FLAG_WINDOW_TOPMOST)) ClearWindowState(FLAG_WINDOW_TOPMOST);
        return;
    }
    if (!IsWindowState(FLAG_WINDOW_TOPMOST)) {
        SetWindowState(FLAG_WINDOW_TOPMOST);
        force=true;
    }
    // A monitor change or a new desktop resolution need not resize our window.
    static double nextCheck=0;
    const double now=GetTime();
    if (!force && !IsWindowResized() && now<nextCheck) return;
    nextCheck=now+1.0;
    const int m=GetCurrentMonitor();
    const int w=GetMonitorWidth(m), h=GetMonitorHeight(m);
    if (w<=0 || h<=0) return;
    const auto at=GetMonitorPosition(m), pos=GetWindowPosition();
    if (pos.x!=at.x || pos.y!=at.y) SetWindowPosition(int(at.x),int(at.y));
    if (GetScreenWidth()!=w || GetScreenHeight()!=h) SetWindowSize(w,h);
}
}
"""


def prepare(runtime: Path, dest: Path):
    from .developer import atomic
    from .devmenuitems import ITEMS

    titles = ", ".join('"Klonoa 2  |  ' + word + '"' for word in ITEMS[0xC5])

    rel = "src/lib/ps2_runtime.cpp"
    text = (runtime / rel).read_text(encoding="utf-8-sig")
    overlay = Path(__file__).with_name("devvideo.inc").read_text(encoding="utf-8-sig")
    marker = '#include "kl_check.h"'
    if text.count(marker) != 1:
        raise LauncherError("Не найден заголовок PAL для вывода изображения")
    text = text.replace(marker, marker + """
#define KL_SCALE_SCANOUT 1
extern void klBeginScanout(bool);
extern void klNativeScanout();
extern const uint8_t* klNewScanout(unsigned&,unsigned&,unsigned&);
""" + overlay + "\n" + _BORDERLESS)
    start = text.index("        BeginDrawing();", text.index("        UploadFrame(frameTex,"))
    end = text.index("        if (m_debugUiInitialized", start)
    text = (
        text[:start]
        + """
        klScreen.begin();
        const float w=float(std::max(1u,presentWidth)), h=float(std::max(1u,presentHeight));
        klScreen.draw(frameTex,{0.f,0.f,w,field && h>=448?h*.5f:h});
        klScreen.finish();
"""
        + text[end:]
    )

    def inject(marker, body):
        nonlocal text
        if text.count(marker) != 1:
            raise LauncherError(f"Изменилась точка измерения FPS в PAL: {marker}")
        text = text.replace(marker, body + "\n" + marker)

    # Keep launch preferences local to this process. The in-game circle button
    # also uses Escape, so it must not trigger raylib's default exit shortcut.
    flags = "        SetConfigFlags(FLAG_WINDOW_RESIZABLE);"
    if text.count(flags) != 1:
        raise LauncherError("Не найдена инициализация окна PAL.")
    text = text.replace(
        flags,
        """        const bool startBorderless=klvideo::flag("KL_BORDERLESS");
        SetConfigFlags(FLAG_WINDOW_RESIZABLE | (startBorderless ? FLAG_WINDOW_HIDDEN : 0));""",
    )
    inject(
        "    std::atomic<bool> gameThreadFinished{false};",
        "    klvideo::Display klScreen;\n    klScreen.init(frameTex);",
    )
    inject("    UnloadTexture(frameTex);", "    klScreen.release();")
    inject(
        "        m_audioBackend.setAudioReady(IsAudioDeviceReady());",
        r"""
        SetExitKey(KEY_NULL);
        static const char* const titles[] = { KL_TITLES, "Klonoa 2  |  Lunatea's Veil" };
        const char* locale=std::getenv("KL_LANG");
        SetWindowTitle(titles[locale && !std::strcmp(locale,"uk") ? 1 :
                              locale && !std::strcmp(locale,"be") ? 2 :
                              locale && !std::strcmp(locale,"en") ? 3 : 0]);
        klvideo::window();
        if (startBorderless) {
            ToggleBorderlessWindowed();
            ClearWindowState(FLAG_WINDOW_HIDDEN);
            klvideo::syncBorderless(true);
        }
        if (const char* gain=std::getenv("KL_GAME_VOLUME"); gain && IsAudioDeviceReady())
            SetMasterVolume(std::clamp(std::atoi(gain),0,100) / 100.f);""".replace(
            "KL_TITLES", titles
        ),
    )
    inject(
        "        if (IsKeyPressed(KEY_F6)) field = !field;",
        """        const bool toggleWindow=IsKeyPressed(KEY_F11);
        if (toggleWindow) ToggleBorderlessWindowed();
        klvideo::syncBorderless(toggleWindow);""",
    )
    inject(
        '        EndDrawing();\n        if (std::getenv("KL_PAL_CHECK")) {',
        """        if (std::getenv("KL_SHOW_FPS")) DrawFPS(14, 12);""",
    )
    inject(
        '#include "kl_level.inc"',
        """
    static const bool watchCalls=std::getenv("KL_LAB_SAMPLE")!=nullptr;
    if(watchCalls) {
        m_debugPc.store(targetPc,std::memory_order_relaxed);
        m_debugRa.store(sourcePc,std::memory_order_relaxed);
    }""",
    )
    inject(
        "        UploadFrame(frameTex, this, presentWidth, presentHeight, field);",
        r"""
        if(std::getenv("KL_LAB_SAMPLE"))
            std::fprintf(stderr,"[sample] %08x %08x\n", m_debugPc.load(), m_debugRa.load());""",
    )
    inject(
        "    static uint32_t s_blackFrames = 0u;",
        """
    static std::vector<uint8_t> lastPixels;
    static unsigned changedFrames=0, uploadedFrames=0;
    static double longestGap=0;
    static auto lastUpload=std::chrono::steady_clock::now();""",
    )
    inject("        rt->gs().latchHostPresentationFrame();", "        klBeginScanout(field);")
    inject(
        "    if (!rt->gs().copyLatchedHostPresentationFrame(s_scratch,",
        """    unsigned rasterScale=1;
    const uint8_t* scaledPixels=klNewScanout(width,height,rasterScale);
    if (!scaledPixels)""",
    )
    inject(
        "    if (s_perfLog && needsLatch && !s_scratch.empty() && width != 0u && height != 0u)",
        """    if (!scaledPixels) klNativeScanout();
    const uint8_t *displayPixels=scaledPixels ? scaledPixels : s_scratch.data();
    const unsigned rasterRows=scaledPixels && field && height>=448 ? height/2 : height;""",
    )
    text = (text.replace("needsLatch && !s_scratch.empty()", "needsLatch && (scaledPixels || !s_scratch.empty())")
            .replace("const size_t rowBytes = static_cast<size_t>(width) * 4u;",
                     "const size_t rowBytes = static_cast<size_t>(width) * rasterScale * 4u;", 1)
            .replace("y < height && allBlack", "y < rasterRows*rasterScale && allBlack")
            .replace("const uint8_t *row = s_scratch.data()", "const uint8_t *row = displayPixels")
            .replace("if (static_cast<size_t>(y) * rowBytes + rowBytes > s_scratch.size())",
                     "if (!scaledPixels && static_cast<size_t>(y) * rowBytes + rowBytes > s_scratch.size())")
            .replace("x < width; ++x)\n            {\n                if (row[x * 4u]",
                     "x < width*rasterScale; ++x)\n            {\n                if (row[x * 4u]")
            .replace("s_scratch.size() >= size_t(width)*height*4)",
                     "(scaledPixels || s_scratch.size() >= size_t(width)*height*4))"))
    inject(
        "                s_lastReport = now;",
        r"""
                std::fprintf(stderr,"[frames] changed_fps=%.2f uploads_fps=%.2f max_gap_ms=%.2f\n",
                             changedFrames/elapsed, uploadedFrames/elapsed,longestGap);
                changedFrames=uploadedFrames=0;
                longestGap=0;""",
    )
    inject(
        "        UpdateTextureRec(tex, Rectangle{0,0,float(width),float(rows)}, s_scratch.data());",
        """
        if (s_perfLog) {
            const size_t size = size_t(width)*rows*4*rasterScale*rasterScale;
            if(lastPixels.size()!=size || std::memcmp(lastPixels.data(),displayPixels,size)){
                lastPixels.assign(displayPixels, displayPixels+size);
                ++changedFrames;
            }
            ++uploadedFrames;
            auto now=std::chrono::steady_clock::now();
            longestGap=std::max(longestGap,std::chrono::duration<double,std::milli>(now-lastUpload).count());
            lastUpload=now;
        }""",
    )
    inject(
        '        if (std::getenv("KL_PAL_CHECK")) {',
        """
        if (const char* every=std::getenv("KL_LAB_CAPTURE")){
            static unsigned n=0;
            const int interval=std::atoi(every);
            if(interval>0 && ++n%interval==0 && n<=7200){
                Image snapshot=LoadImageFromScreen();
                ExportImage(snapshot,TextFormat("../lab-%04u.png",n));
                UnloadImage(snapshot);
            }
        }""",
    )
    atomic(dest / rel, text.encode())
    level = "src/lib/kl_level.inc"
    # Optional test input on the game thread. No OS keys, focus changes or screenshots.
    drive = """
        static const bool testRun=[]{
            const char* flag=std::getenv("KL_LAB_RUN");
            return flag && std::strcmp(flag,"1")==0;
        }();
        if(testRun){
            extern std::atomic<bool> klGoRight;
            unsigned zone=0, frame=0;
            std::memcpy(&zone,rdram+0x377be4,4);
            std::memcpy(&frame,rdram+0x377bec,4);
            const bool moving=zone==0x0200 && frame>=110 && frame<850;
            const unsigned phase=frame%115;
            klGoRight.store(moving);
            klTestCross.store(moving && phase>=60 && phase<88);
        }
    """
    level_text = (runtime / level).read_text(encoding="utf-8-sig")
    marker = "static const bool watch="
    if marker not in level_text:
        raise LauncherError("Нет точки входа для проверки движения PAL")
    atomic(dest / level, level_text.replace(marker, drive + marker, 1).encode())
    # Send Start once at a chosen controller poll. This allows deterministic
    # captures of the actual pause and title jobs without desktop input.
    pad = "src/lib/Kernel/Stubs/Pad.cpp"
    pad_text = (runtime / pad).read_text(encoding="utf-8-sig")
    from . import devright

    pad_text = devright.apply(pad_text)
    marker = "        if (port == 0 && klTestCross.load() && checks % 5 == 0)"
    start = """
        static const int startAt=[]{
            const char* s=std::getenv("KL_LAB_START");
            return s?std::atoi(s):0;
        }();
        if (startAt>0 && port==0 && slot==0){
            static unsigned poll=0;
            ++poll;
            if(poll>=unsigned(startAt) && poll-unsigned(startAt)<8)
                data[2] &= 0xf7;
        }
    """
    if pad_text.count(marker) != 1:
        raise LauncherError("Нет точки входа PAL для проверки паузы")
    atomic(dest / pad, pad_text.replace(marker, start + marker, 1).encode())
    return {rel: dest / rel, level: dest / level, pad: dest / pad}
