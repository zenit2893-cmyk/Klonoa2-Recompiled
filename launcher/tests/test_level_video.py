"""Regression checks for PAL transition scanout and horizontal HUD projection."""

import os
from pathlib import Path
import re
import shutil
import subprocess

import pytest

from ps2launcher import devmeter, devperf_gs, devwide
from ps2launcher.models import LauncherError


ROOT = Path(__file__).resolve().parents[2]
VIDEO = Path(devwide.__file__).with_name("devvideo.inc")


def test_missing_scanout_keeps_texture_without_filtering_black(tmp_path):
    runtime = ROOT / "PAL/host/ps2xRuntime"
    if not runtime.is_dir():
        pytest.skip("Optional PAL runtime unavailable")
    overlays = devmeter.prepare(runtime, tmp_path)
    cpp = overlays["src/lib/ps2_runtime.cpp"].read_text("utf8")
    final = devperf_gs.sync_display(cpp)
    missing = final.split("if (!rt->gs().copyLatchedHostPresentationFrame", 1)[1]
    missing = missing.split("if (s_perfLog && needsLatch", 1)[0]
    assert "MAGENTA" not in missing and "UpdateTexture" not in missing
    assert "outWidth = s_lastWidth ? s_lastWidth : FB_WIDTH;" in missing
    assert "outHeight = s_lastHeight ? s_lastHeight : DEFAULT_DISPLAY_HEIGHT;" in missing
    assert "s_hasUploadedFrame = true;" not in missing
    assert final.index("if (allBlack)") < final.index("UpdateTextureRec(tex,")
    with pytest.raises(LauncherError):
        devperf_gs.sync_display(cpp.replace("MAGENTA", "OTHER"))


def test_hud_uses_same_anchor_at_all_stores():
    folder = ROOT / "launcher-games/SCES_503.54/output"
    if not folder.is_dir():
        pytest.skip("Optional PAL output unavailable")
    files = {}
    for pc in (0x18BB88, 0x101628, 0x1017D0, 0x192CD0, 0x192DE0):
        name = f"sub_{pc:08X}_0x{pc:x}.cpp"
        files[name] = (folder / name).read_text("utf-8-sig")
    devwide.instrument(files)
    calls = re.findall(r"kl_devwide::spriteX\(GPR_U32\(ctx, (\d+)\), GPR_U32\(ctx, 14\)\)", files[name])
    assert calls == ["14", "5", "14", "5"]
    assert "caller == 0x1949e0" in files["sub_00192CD0_0x192cd0.cpp"]


def test_wide_hud_quad_centre_and_edges(tmp_path):
    compiler = next((ROOT / "Tools").glob("llvm-mingw-*/bin/clang++.exe"), None)
    if not compiler:
        pytest.skip("Optional LLVM-MinGW compiler unavailable")
    cpp = tmp_path / "hud.cpp"
    exe = tmp_path / "hud.exe"
    cpp.write_text(devwide._HEADER + r"""
int main() {
    using namespace kl_devwide;
    for (unsigned left : {0x6c00u, 0x7f00u, 0x8000u, 0x9200u}) {
        unsigned width = spriteX(left + 512u, left) - spriteX(left, left);
        if (width != (enabled() ? 384u : 512u)) return 1;
    }
    return spriteX(0x6c00u, 0x6c00u) != 0x6c00u ||
           spriteX(0x9400u, 0x9200u) != 0x9400u;
}
""", encoding="utf8")
    env = dict(os.environ, PATH=str(compiler.parent) + os.pathsep + os.environ["PATH"])
    subprocess.run([compiler, "-include", "initializer_list", cpp, "-o", exe], env=env, check=True)
    for wide in ("0", "1"):
        subprocess.run([exe], env=dict(env, KL_WIDE=wide), check=True)


def test_field_sampling_shader_compiles(tmp_path):
    src = VIDEO.read_text("utf-8-sig")
    shaders = re.findall(r'R"GLSL\((.*?)\)GLSL"', src, re.DOTALL)
    assert len(shaders) == 2
    assert all("clamp(" in fs and "srcSize-.5" in fs for fs in shaders)
    assert "SetTextureWrap(target.texture,TEXTURE_WRAP_CLAMP)" in src
    validator = shutil.which("glslangValidator")
    if not validator:
        pytest.skip("Optional GLSL validator unavailable")
    for i, fs in enumerate(shaders):
        fragment = tmp_path / f"filter{i}.frag"
        fragment.write_text(fs, encoding="utf8")
        subprocess.run([validator, fragment], check=True)
