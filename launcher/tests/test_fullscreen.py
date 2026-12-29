"""Exercise the actual PAL display code with a fake desktop, without opening a window."""

import os
import subprocess
from pathlib import Path

import pytest

from ps2launcher import devmeter


ROOT = Path(__file__).resolve().parents[2]
VIDEO = Path(devmeter.__file__).with_name("devvideo.inc")


def test_fullscreen_default_and_later_explicit_choices(tmp_path):
    settings_type = pytest.importorskip("PySide6.QtCore").QSettings
    from ps2launcher.gui.lunatea_settings import launch_env

    ini = str(tmp_path / "test.ini")
    settings = settings_type(ini, settings_type.Format.IniFormat)
    env = launch_env(settings)
    assert env["KL_WIDE"] == env["KL_BORDERLESS"] == "1"
    settings.setValue("fullscreen", False)
    settings.setValue("aspect", "4:3")
    settings.sync()
    env = launch_env(settings_type(ini, settings_type.Format.IniFormat))
    assert env["KL_WIDE"] is None and env["KL_BORDERLESS"] is None


def test_borderless_runs_at_start_and_before_presentation(tmp_path):
    runtime = ROOT / "PAL/host/ps2xRuntime"
    if not runtime.is_dir():
        pytest.skip("Optional PAL runtime unavailable")
    overlays = devmeter.prepare(runtime, tmp_path)
    cpp = overlays["src/lib/ps2_runtime.cpp"].read_text("utf8")
    start = cpp.index('startBorderless=klvideo::flag("KL_BORDERLESS")')
    init = cpp.index("InitWindow(", start)
    assert "FLAG_WINDOW_HIDDEN" in cpp[start:init]
    borderless = cpp.index("ToggleBorderlessWindowed();", init)
    show = cpp.index("ClearWindowState(FLAG_WINDOW_HIDDEN)", borderless)
    sync = cpp.index("klvideo::syncBorderless(true)", show)
    toggle = cpp.index("IsKeyPressed(KEY_F11)", sync)
    resync = cpp.index("klvideo::syncBorderless(toggleWindow)", toggle)
    assert resync < cpp.index("klScreen.begin();") < cpp.index("klScreen.finish();")


_DESKTOP = r"""
#include "raylib.h"
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>

#define REQUIRE(expr) do { if(!(expr)) { std::fprintf(stderr, "%d: %s\n", __LINE__, #expr); return 1; } } while(0)
int sw=960, sh=540, mw=1920, mh=1080;
Vector2 monitor{-1920,150}, pos{};
unsigned flags=FLAG_BORDERLESS_WINDOWED_MODE;
bool focused=true, minimized=false;
int GetCurrentMonitor(){return 1;}
int GetMonitorWidth(int m){return m==1?mw:800;}
int GetMonitorHeight(int m){return m==1?mh:600;}
Vector2 GetMonitorPosition(int m){return m==1?monitor:Vector2{};}
Vector2 GetWindowPosition(){return pos;}
int GetScreenWidth(){return sw;}
int GetScreenHeight(){return sh;}
void SetWindowSize(int w,int h){sw=w;sh=h;}
void SetWindowPosition(int x,int y){pos={float(x),float(y)};}
bool IsWindowState(unsigned f){return (flags&f)!=0;}
void SetWindowState(unsigned f){flags|=f;}
void ClearWindowState(unsigned f){flags&=~f;}
bool IsWindowFocused(){return focused;}
bool IsWindowMinimized(){return minimized;}
bool IsWindowResized(){return false;}
double GetTime(){return 1.;}

bool inTexture=false;
Rectangle finalDst, intermediateDst;
void BeginDrawing(){}
void ClearBackground(Color){}
void BeginTextureMode(RenderTexture2D){inTexture=true;}
void EndTextureMode(){inTexture=false;}
void SetTextureFilter(Texture2D,int){}
void SetTextureWrap(Texture2D,int){}
void BeginShaderMode(Shader){}
void EndShaderMode(){}
void SetShaderValue(Shader,int,const void*,int){}
RenderTexture2D LoadRenderTexture(int w,int h){
    RenderTexture2D t{};
    t.id=t.texture.id=1;
    t.texture.width=w; t.texture.height=h;
    return t;
}
void DrawTexturePro(Texture2D,Rectangle,Rectangle dst,Vector2,float,Color){
    (inTexture?intermediateDst:finalDst)=dst;
}
Image LoadImageFromTexture(Texture2D){return {};}
void ImageFlipVertical(Image*){}
bool ExportImage(Image,const char*){return false;}
void UnloadImage(Image){}
"""

_PROBE = r"""
int main(){
    klvideo::Display screen;
    const int monitors[][2]={{1280,720},{1366,768},{1920,1080},{2560,1440},
                             {3840,2160},{1920,1200},{3440,1440},{2560,1369}};
    for (const auto& m : monitors){
        mw=m[0]; mh=m[1]; monitor.x=-float(mw);
        // Simulate the shell giving us the work area instead of the full monitor.
        sw=mw; sh=mh-48;
        klvideo::syncBorderless(true);
        REQUIRE(pos.x==monitor.x && pos.y==monitor.y && sw==mw && sh==mh);
        REQUIRE(IsWindowState(FLAG_WINDOW_TOPMOST));
        intermediateDst=finalDst={};
        screen.begin();
        screen.draw({}, {0,0,640,224});
        screen.finish();
        REQUIRE(!inTexture);
        if(screen.useTarget){
            REQUIRE(intermediateDst.x==0 && intermediateDst.y==0);
            REQUIRE(intermediateDst.width==screen.target.texture.width);
            REQUIRE(intermediateDst.height==screen.target.texture.height);
        }
        REQUIRE(finalDst.x==0 && finalDst.y==0);
        REQUIRE(finalDst.width==mw && finalDst.height==mh);
    }
    focused=false;
    klvideo::syncBorderless(false);
    REQUIRE(!IsWindowState(FLAG_WINDOW_TOPMOST));
    focused=true;
    sh-=48;
    klvideo::syncBorderless(false);
    REQUIRE(IsWindowState(FLAG_WINDOW_TOPMOST) && sh==mh);
    flags=0; sw=800; sh=600;
    klvideo::syncBorderless(true);
    REQUIRE(!flags && sw==800 && sh==600);
    const auto original=klvideo::destination(1920,1080,false);
    REQUIRE(original.x==240 && original.y==0 && original.width==1440 && original.height==1080);
}
"""


def test_native_monitor_bounds_and_both_presentation_paths(tmp_path):
    compiler = next((ROOT / "Tools").glob("llvm-mingw-*/bin/clang++.exe"), None)
    include = ROOT / "PAL/raylib/src"
    if not compiler or not (include / "raylib.h").is_file():
        pytest.skip("Optional LLVM-MinGW compiler and raylib headers required")
    cpp = tmp_path / "screen.cpp"
    exe = tmp_path / "screen.exe"
    cpp.write_text(
        "\n".join((_DESKTOP, VIDEO.read_text("utf-8-sig"), devmeter._BORDERLESS, _PROBE)),
        encoding="utf-8",
    )
    env = dict(os.environ, PATH=str(compiler.parent) + os.pathsep + os.environ["PATH"])
    env.pop("KL_OUTPUT_CAPTURE", None)
    subprocess.run([compiler, "-std=c++17", "-I", include, cpp, "-o", exe], env=env, check=True)
    for height in ("0", "720", "1080", "1440", "2160"):
        config = dict(env, KL_BORDERLESS="1", KL_WIDE="1", KL_HEIGHT=height)
        subprocess.run([exe], env=config, check=True)
