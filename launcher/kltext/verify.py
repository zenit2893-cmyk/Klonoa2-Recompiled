"""Compile and test the PAL page recognizer against local dialogue streams."""

import os
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

from ps2launcher.devdialogue import _RUNTIME, catalogue, install

from .collect import ROOT, page_key, pages

TEST = r"""
#include <cassert>
#include <vector>
int main() {
    std::vector<uint8_t> mem(0x2000000u);
    auto base=mem.data();
    uint32_t arg=0x338ba0;
    uint32_t ptr=0x01100000;
    std::memcpy(base+arg+12,&ptr,sizeof(ptr));
    using namespace kl_dialogue;
    FILE *fixture=std::fopen("fixture","rb");
    assert(fixture);
    uint32_t uploadBase=0x500000;
    assert(std::fread(base+uploadBase,0x16000,1,fixture)==1);
    auto p=base+uploadBase;
    std::vector<uint8_t> original(p,p+0x16000);
    upload(base,uploadBase);
    assert(font().uploaded);
    assert(std::memcmp(p+0x6870,original.data()+0x6870,96*256));
    assert(!std::memcmp(p+0x6870+96*256,original.data()+0x6870+96*256,96*256));
    assert(std::memcmp(p+0x370,original.data()+0x370,96*256));
    assert(!std::memcmp(p+0x370+96*256,original.data()+0x370+96*256,4*256));
    assert(!std::memcmp(p+0x6870+240*256,original.data()+0x6870+240*256,0x16000-0x6870-240*256));
    uint64_t expected;
    unsigned n=0,samples=0;
    while(std::fread(&expected,8,1,fixture)==1){
        assert(std::fread(base+ptr,1024,1,fixture)==1);
        assert(expected==identify(base,arg));
        auto& page=font().lines.at(expected);
        unsigned len=page.sprites.back().trigger+1;
        for(unsigned size=1;size<=len;size++){
            uint32_t buffer[4096]{};
            auto get=[&](uint32_t a){assert(a>=0x70000000 && a<0x70004000);return buffer[(a-0x70000000)/4];};
            auto put=[&](uint32_t a,uint32_t v){assert(a>=0x70000000 && a<0x70004000);buffer[(a-0x70000000)/4]=v;};
            put(0x700000d0,0x70000005+6*size);
            put(0x70000120,0x8000+2*size);
            for(unsigned k=0;k<size;k++) put(first+k*96+0x1c,77);
            unsigned tail=emit(base,arg,first+96*size,get,put);
            unsigned count=(tail-first)/96;
            assert(count>0 && count<=maxSprites && tail+144<=0x70004000);
            assert(get(0x700000d0)==0x70000005+6*count);
            assert(get(0x70000120)==0x8000+2*count);
            for(unsigned k=0;k<count;k++){
                assert(get(first+96*k+0x1c)==77);
                assert(get(first+96*k+0x4c)==77);
                assert(get(first+96*k+0x50)<=0x6c00+640*16);
                assert(get(first+96*k+0x54)<=0x7800+240*16);
            }
            if(size==len)assert(count==page.sprites.size());
            samples++;
        }
        n++;
    }
    assert(n==619);
    assert(!identify(base,0));
    assert(!identify(base,0x1ffffff));
    std::fclose(fixture);
    std::printf("PAL %s pages=%u native sprite states=%u\n",std::getenv("KL_LANG"),n,samples);
}
"""


def main():
    cc = next((ROOT / "Tools").glob("llvm-mingw-*/bin/clang++.exe"), None) or shutil.which("c++")
    if not cc:
        raise RuntimeError("C++17 compiler required")
    with tempfile.TemporaryDirectory() as name:
        d = Path(name)
        install(d)
        catalog = catalogue()
        with (d / "fixture").open("wb") as file:
            with (ROOT / "PAL/disc/KLDATA1.BIN").open("rb") as src:
                src.seek(0xD5FCC0)
                file.write(src.read(0x16000))
            for i, (_, words, _) in enumerate(pages()):
                assert int(catalog[i][0], 16) == page_key(words)
                data = struct.pack(f"<{len(words) + 1}h", *words, -1)
                if i == 272:
                    data = struct.pack("<4h", -13, 17, -16, 0) + data
                file.write(struct.pack("<Q", page_key(words)) + data.ljust(1024, b"\0"))
        (d / "test.cpp").write_text(_RUNTIME + TEST, "utf-8")
        env = dict(os.environ)
        env["PATH"] = str(Path(cc).parent) + os.pathsep + env["PATH"]
        subprocess.run(
            [cc, "-std=c++17", "test.cpp", "-o", "check.exe"], cwd=d, env=env, check=True
        )
        for language in ("ru", "uk", "be"):
            subprocess.run([d / "check.exe"], cwd=d, env={**env, "KL_LANG": language}, check=True)


if __name__ == "__main__":
    main()
