#include "thread_id.hpp"
#include "device.hpp"
#include "context.hpp"
#include "gs_interface.hpp"
#include <cstdio>
#include <cstring>
#include <mutex>
#include <vector>
using namespace Vulkan;
using namespace ParallelGS;
struct Renderer {
    Context context;
    Device device;
    GSInterface gs;
    std::mutex lock;
    unsigned long long bytes=0,frames=0;
    bool start(){
        if(!Context::init_loader(nullptr))return false;
        context.set_num_thread_indices(1);
        if(!context.init_instance_and_device(nullptr,0,nullptr,0,
           CONTEXT_CREATION_ENABLE_PUSH_DESCRIPTOR_BIT|CONTEXT_CREATION_ENABLE_DESCRIPTOR_HEAP_BIT|
           CONTEXT_CREATION_ENABLE_DESCRIPTOR_BUFFER_BIT))return false;
        device.set_context(context);
        device.init_frame_contexts(3);
        auto &gpu=device.get_gpu_properties();
        std::fprintf(stderr,"[GPU] Vulkan %s\n",gpu.deviceName);
        if(gpu.vendorID!=0x10de || !gs.init(&device,GSOptions{}))return false;
        return true;
    }
};
static Renderer* r;
#define API extern "C" __declspec(dllexport)
API int kl_start(){
    if(r)return 1;
    auto p=new Renderer;
    if(!p->start()){delete p;return 0;}
    r=p;
    return 1;
}
API void kl_gif(unsigned path,const void* data,unsigned n){
    std::lock_guard<std::mutex> guard(r->lock);Util::register_thread_index(0);
    // The host gives us self-contained DMA packets. Deliver headers and
    // payloads separately so the packed fast path only sees its own payload.
    auto p=static_cast<const unsigned char*>(data);
    static unsigned imageLeft[4]{};
    if(imageLeft[path]){
        auto size=std::min(n&~15u,imageLeft[path]);
        r->gs.gif_transfer(path,p,size);
        imageLeft[path]-=size;n-=size;p+=size;r->bytes+=size;
    }
    while(n>=16){
        uint64_t tag;
        std::memcpy(&tag,p,8);
        unsigned loops=tag&32767,fmt=(tag>>58)&3,regs=tag>>60;
        unsigned words=loops*(regs?regs:16);
        unsigned bytes=16*(fmt==0?words:fmt==1?(words+1)/2:loops);
        if(bytes>n-16){
            if(fmt>=2 && path==2){
                r->gs.gif_transfer(path,p,n&~15u);
                imageLeft[path]=bytes+16-(n&~15u);
                r->bytes+=n;return;
            }
            // VIF1 queues the data in fresh IMAGE packets for a split DIRECT.
            if(path==1 && fmt>=2 && n==16)return;
            static unsigned shortTags=0;
            if(++shortTags<6)std::fprintf(stderr,"[GPU] short tag path=%u fmt=%u need=%u available=%u\n",path,fmt,bytes,n-16);
            break;
        }
        r->gs.gif_transfer(path,p,16);
        if(bytes)r->gs.gif_transfer(path,p+16,bytes);
        r->bytes+=16+bytes;
        n-=16+bytes;p+=16+bytes;
    }
}
API void kl_reg(unsigned reg,uint64_t data){
    std::lock_guard<std::mutex> guard(r->lock);Util::register_thread_index(0);
    if(reg<128)r->gs.write_register(RegisterAddr(reg),data);
}
API void kl_upload(const uint64_t* setup,const uint8_t* data,unsigned n){
    std::lock_guard<std::mutex> guard(r->lock);Util::register_thread_index(0);
    for(unsigned i=0;i<4;i++)r->gs.write_register(RegisterAddr(0x50+i),setup[i]);
    while(n){
        unsigned size=std::min(n,32767u*16u);
        uint64_t tag[2]={((size+15u)/16u)|0x8000ull|(2ull<<58),0};
        r->gs.gif_transfer(3,tag,16);
        if(size>=16)r->gs.gif_transfer(3,data,size&~15u);
        if(size&15){uint8_t last[16]={};std::memcpy(last,data+(size&~15u),size&15);r->gs.gif_transfer(3,last,16);}
        n-=size;data+=size;
    }
}
API void kl_frame(void* dst){
    std::lock_guard<std::mutex> guard(r->lock);Util::register_thread_index(0);
    constexpr unsigned size=4*1024*1024;
    r->gs.flush();
    std::memcpy(dst,r->gs.map_vram_read(0,size),size);
    r->device.next_frame_context();
    if(++r->frames%300==1)std::fprintf(stderr,"[GPU] frame=%llu GIF=%llu\n",r->frames,r->bytes);
}
API void kl_stop(){if(r){r->device.wait_idle();delete r;r=nullptr;}}




