// The PAL GS supplies a native field or a higher resolution rasterization
// of that field. CamCalMatrix controls 3D aspect independently of scanout.
#ifdef KL_SCALE_SCANOUT
#include <cstdint>
#include <vector>
extern const uint8_t* klScaledFrame(unsigned width,unsigned rows,unsigned &scale,uint64_t *serial=nullptr);
#endif
namespace klvideo {
static bool flag(const char* key) {
    auto s=std::getenv(key);
    return s && !std::strcmp(s,"1");
}
static int height() {
    const char* s=std::getenv("KL_HEIGHT");
    const int h=s?std::atoi(s):0;
    return h==720||h==1080||h==1440||h==2160 ? h : 0;
}
static void window() {
    if(flag("KL_BORDERLESS")) return;
    int h=height();
    if(!h && !flag("KL_WIDE") && !getenv("KL_FILTER")) return;
    const int m=GetCurrentMonitor();
    const float ratio=flag("KL_WIDE") ? 16.f/9.f : 4.f/3.f;
    h=std::min({h?h:GetMonitorHeight(m),GetMonitorHeight(m)-100,int((GetMonitorWidth(m)-40)/ratio)});
    if(h<=0)return;
    const int w=int(h*ratio+.5f);
    SetWindowSize(w,h);
    const auto at=GetMonitorPosition(m);
    SetWindowPosition(int(at.x)+(GetMonitorWidth(m)-w)/2,int(at.y)+(GetMonitorHeight(m)-h)/2);
}
static Rectangle destination(int w,int h,bool wide) {
    // Wide fills the entire client area, including non-16:9 desktops.
    // Keep every HUD pixel by scaling the full source rather than cropping.
    if(wide) return {0.f,0.f,float(w),float(h)};
    // Explicit 4:3 keeps the original proportions and pixel-aligned edges.
    const int dw=std::min(w,(h*4+1)/3), dh=std::min(h,(w*3+2)/4);
    return {float((w-dw)/2),float((h-dh)/2),float(dw),float(dh)};
}
// Only part of the allocated texture is updated when the GS switches
// between full frames and fields. Clamp samples, not the geometry: shaving
// a texel from the source rectangle shifts both edges by half a texel.
static const char* linearFS=R"GLSL(#version 330
in vec2 fragTexCoord;
out vec4 finalColor;
uniform sampler2D texture0;
uniform vec2 srcSize;
void main() {
    vec2 size=vec2(textureSize(texture0,0));
    vec2 px=clamp(fragTexCoord*size,vec2(.5),srcSize-.5);
    finalColor=vec4(texture(texture0,px/size).rgb,1.);
}
)GLSL";
static const char* sharpFS=R"GLSL(#version 330
in vec2 fragTexCoord;
out vec4 finalColor;
uniform sampler2D texture0;
uniform vec2 srcSize;
vec3 sampleRgb(vec2 px) {
    return texture(texture0,clamp(px,vec2(.5),srcSize-.5)/vec2(textureSize(texture0,0))).rgb;
}
void main() {
    vec2 p=fragTexCoord*vec2(textureSize(texture0,0));
    vec3 c=sampleRgb(p);
    vec3 a=sampleRgb(p+vec2(1,0)),b=sampleRgb(p-vec2(1,0));
    vec3 d=sampleRgb(p+vec2(0,1)),e=sampleRgb(p-vec2(0,1));
    vec3 lo=min(min(a,b),min(d,e)),hi=max(max(a,b),max(d,e));
    vec3 delta=(c-(a+b+d+e)*.25)*.46;
    finalColor=vec4(clamp(c+delta,min(lo,c),max(hi,c)),1.);
}
)GLSL";

struct Display {
    const bool wide=flag("KL_WIDE");
    const float aspect=wide ? 16.f/9.f : 4.f/3.f;
    const bool nearest=getenv("KL_FILTER") && !strcmp(getenv("KL_FILTER"),"nearest");
    const bool sharp=getenv("KL_FILTER") && !strcmp(getenv("KL_FILTER"),"sharp");
    const int selectedHeight=height();
    RenderTexture2D target{};
    Shader shader{};
    int srcLocation=-1;
    int oldW=0,oldH=0;
    bool useTarget=false;
    Rectangle output{};
    void configure(Texture2D tex) const {
        SetTextureFilter(tex,nearest ? TEXTURE_FILTER_POINT : TEXTURE_FILTER_BILINEAR);
        SetTextureWrap(tex,TEXTURE_WRAP_CLAMP);
    }
#ifdef KL_SCALE_SCANOUT
    Texture2D scaled{};
    uint64_t uploadedSerial=0;
    int inputW=0,inputH=0;
    unsigned inputScale=0;
    bool allocationFailed=false;
    std::vector<uint8_t> recovery;

    // Keep this separate from the output target. Resizing the window or
    // changing the output aspect must never truncate the GS image.
    bool uploadScaled(Image image,uint64_t serial) {
        if(allocationFailed) return false;
        if(!scaled.id || image.width>scaled.width || image.height>scaled.height) {
            if(scaled.id) UnloadTexture(scaled);
            scaled=LoadTextureFromImage(image);
            if(!scaled.id) {
                allocationFailed=true;
                std::fprintf(stderr,"[video] scaled texture unavailable, resolving to native size\n");
                return false;
            }
            configure(scaled);
        } else if(!serial || serial!=uploadedSerial || inputW!=image.width || inputH!=image.height) {
            UpdateTextureRec(scaled,{0,0,float(image.width),float(image.height)},image.data);
        }
        uploadedSerial=serial;
        return true;
    }
    // The native upload is skipped when the GS supplies a scaled field.
    // If OpenGL cannot allocate that texture, restore a visible native field.
    void recover(Texture2D nativeTexture,Rectangle src,const uint8_t *pixels,unsigned scale) {
        const unsigned width=unsigned(src.width), rows=unsigned(src.height);
        recovery.resize(size_t(width)*rows*4);
        for(unsigned y=0;y<rows;y++) {
            const auto *line=pixels+size_t(y*scale+scale/2)*width*scale*4;
            for(unsigned x=0;x<width;x++)
                std::memcpy(recovery.data()+(size_t(y)*width+x)*4,line+(x*scale+scale/2)*4,4);
        }
        UpdateTextureRec(nativeTexture,src,recovery.data());
    }
    void scanout(Texture2D &texture,Rectangle &src) {
        static const char *capture=std::getenv("KL_INTERNAL_CAPTURE");
        static const unsigned at=capture ? unsigned(std::atoi(capture)) : 0;
        static unsigned sequence=0;
        const bool save=at && ++sequence==at;
        unsigned scale=1;
        uint64_t serial=0;
        const auto *pixels=klScaledFrame(unsigned(src.width),unsigned(src.height),scale,&serial);
        char name[64];
        if(save) std::snprintf(name,sizeof(name),"../internal-%u.png",at);
        if(pixels && scale>=2 && scale<=4) {
            // Borrow the immutable GS buffer until the next latch. Raylib
            // consumes it synchronously. No Image ownership is transferred.
            Image image{const_cast<uint8_t*>(pixels),int(src.width)*int(scale),
                        int(src.height)*int(scale),1,PIXELFORMAT_UNCOMPRESSED_R8G8B8A8};
            if(save) ExportImage(image,name);
            if(uploadScaled(image,serial)) {
                texture=scaled;
                src.width=float(image.width);
                src.height=float(image.height);
            } else {
                recover(texture,src,pixels,scale);
                scale=1;
            }
        } else {
            scale=1;
            uploadedSerial=0;
            if(save) {
                Image image=LoadImageFromTexture(texture);
                if(image.data) {
                    if(image.width!=int(src.width) || image.height!=int(src.height)) ImageCrop(&image,src);
                    ExportImage(image,name);
                    UnloadImage(image);
                }
            }
        }
        if(inputW!=int(src.width) || inputH!=int(src.height) || inputScale!=scale) {
            inputW=int(src.width);
            inputH=int(src.height);
            inputScale=scale;
            std::fprintf(stderr,"[video] scanout=%dx%d scale=%ux\n",inputW,inputH,inputScale);
        }
    }
#endif
    void init(Texture2D tex) {
        configure(tex);
        if(!nearest){
            shader=LoadShaderFromMemory(nullptr,sharp ? sharpFS : linearFS);
            if(shader.id)srcLocation=GetShaderLocation(shader,"srcSize");
        }
    }
    void begin() {
        const int sw=GetScreenWidth(),sh=GetScreenHeight();
        output=destination(sw,sh,wide);
        const int h=selectedHeight,w=int(h*aspect+.5f);
        if(oldW!=sw||oldH!=sh) {
            oldW=sw;
            oldH=sh;
            useTarget=h>0 && (std::abs(output.height-h)>1 || std::abs(output.width-w)>1);
            if(useTarget&&!target.id) {
                target=LoadRenderTexture(w,h);
                if(target.texture.id){
                    SetTextureFilter(target.texture,nearest?TEXTURE_FILTER_POINT:TEXTURE_FILTER_BILINEAR);
                    SetTextureWrap(target.texture,TEXTURE_WRAP_CLAMP);
                }
            }
            useTarget=useTarget && target.id && target.texture.id;
            std::fprintf(stderr,"[video] window=%dx%d output=%dx%d aspect=%s filter=%s offscreen=%d\n",
                sw,sh,useTarget?w:int(output.width),useTarget?h:int(output.height),
                wide?"16:9":"4:3",nearest?"nearest":sharp&&srcLocation>=0?"sharp":"linear",int(useTarget));
        }
        BeginDrawing();
        ClearBackground(BLACK);
        if(useTarget) {
            BeginTextureMode(target);
            ClearBackground(BLACK);
        }
    }
    void draw(Texture2D texture,Rectangle src) {
        // UploadFrame uploads height / 2 whole rows for interlaced content.
        src.height=float(int(src.height));
#ifdef KL_SCALE_SCANOUT
        scanout(texture,src);
#endif
        if(srcLocation>=0){
            float size[2]={src.width,src.height};
            BeginShaderMode(shader);
            SetShaderValue(shader,srcLocation,size,SHADER_UNIFORM_VEC2);
        } else if(!nearest){
            // Do not blend with the uninitialised rows below a field.
            src.x+=.5f; src.y+=.5f; src.width-=1; src.height-=1;
        }
        const auto dst=useTarget
            ? Rectangle{0.f,0.f,float(target.texture.width),float(target.texture.height)}
            : output;
        DrawTexturePro(texture,src,dst,Vector2{},0.f,WHITE);
        if(srcLocation>=0)EndShaderMode();
    }
    void finish() {
        if(useTarget){
            EndTextureMode();
            static const char* capture=std::getenv("KL_OUTPUT_CAPTURE");
            static unsigned seq=0;
            if(capture && ++seq==unsigned(std::atoi(capture))) {
                Image snapshot=LoadImageFromTexture(target.texture);
                ImageFlipVertical(&snapshot);
                ExportImage(snapshot,"../output-capture.png");
                UnloadImage(snapshot);
            }
            DrawTexturePro(target.texture,{0,0,float(target.texture.width),-float(target.texture.height)},output,Vector2{},0,WHITE);
        }
    }
    void release() {
#ifdef KL_SCALE_SCANOUT
        if(scaled.id)UnloadTexture(scaled);
#endif
        if(target.id)UnloadRenderTexture(target);
        if(srcLocation>=0)UnloadShader(shader);
    }
};
}

