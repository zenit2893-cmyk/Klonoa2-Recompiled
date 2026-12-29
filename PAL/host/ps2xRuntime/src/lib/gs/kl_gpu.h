#pragma once
#include <cstdlib>
#include <cstdio>
#include <stdexcept>
#include <libloaderapi.h>
namespace klgpu {
struct Driver {
    void (*gif)(unsigned,const void*,unsigned)=nullptr;
    void (*reg)(unsigned,uint64_t)=nullptr;
    void (*upload)(const uint64_t*,const uint8_t*,unsigned)=nullptr;
    void (*frame)(void*)=nullptr;
    void (*stop)()=nullptr;
    Driver(){
        if(!std::getenv("KL_GPU"))return;
        wchar_t path[32768];
        auto n=GetModuleFileNameW(nullptr,path,32768);
        if(!n||n>=32768)throw std::runtime_error("Cannot locate executable");
        std::wstring name(path,n);
        name.resize(name.find_last_of(L"\\")+1);
        auto h=LoadLibraryW((name+L"klgpu.dll").c_str());
        if(!h)throw std::runtime_error("klgpu.dll is unavailable");
#define GET(x) x=reinterpret_cast<decltype(x)>(GetProcAddress(h,"kl_" #x));if(!x)throw std::runtime_error("Bad GPU module")
        GET(gif);GET(reg);GET(upload);GET(frame);GET(stop);
#undef GET
        auto init=reinterpret_cast<int(*)()>(GetProcAddress(h,"kl_start"));
        if(!init||!init())throw std::runtime_error("RTX Vulkan initialization failed");
    }
    ~Driver(){if(stop)stop();}
};
inline Driver& api(){static Driver d;return d;}
inline bool active(){return api().gif!=nullptr;}
}
