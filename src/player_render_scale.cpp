#include "player_render_scale.h"
#include "libs/video/rsx_draw_engine.h"
#if MAG_PLAYER_RENDER_SCALE_VULKAN
// The Vulkan backend blits every flip into a display image of the guest's display size; it keeps
// the enlarged targets' detail only when that image is enlarged with them.
extern "C" int rsx_vulkan_backend_set_present_scale(u32 percent);
#endif
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <unordered_map>
#include <vector>

namespace {
// Guest memory and the draw engine retain their original dimensions. Only the
// backend's GPU images and raster coordinates use this physical sample grid.
struct Image { u32 w,h,pw,ph,bytes; };
std::unordered_map<u32,Image> images;
rsx_draw_backend original,scaled;
u32 percent=100;
constexpr u32 maxDimension=16384;
constexpr u32 smallTarget=64;
constexpr size_t maxTransfer=512ull*1024*1024;

[[noreturn]] void fail(const char *why) {
    std::fprintf(stderr,"[MAG rendering resolution] %s\n",why);
    std::fflush(stderr);std::_Exit(86);
}
u32 dimension(u32 n) {
    const u64 value=((u64)n*percent+50)/100;
    if(!n||!value||value>maxDimension)fail("render target dimensions exceed the supported GPU limit");
    return (u32)value;
}
// The size rule for colour targets: a target of at most 64x64
// keeps the game's own size. A target that small is not a picture but a
// measurement, such as the chain of ever smaller targets the game averages its
// exposure in. The game places each step's rectangle and samples for exactly
// these pixel counts. On a larger grid the first row and column of a step are
// never drawn and stay black, and at 150% and 300% the last step reads them:
// the whole picture then takes the wrong brightness. Nothing on screen gains
// detail from scaling them.
// Depth targets always scale; see standInFor.
bool keepsGuestSize(u32 w,u32 h){return w&&h&&w<=smallTarget&&h<=smallTarget;}
u32 bytesPerPixel(rsx_be_format fmt) {
    switch(fmt){
    case RSX_BE_FMT_R8:return 1;
    case RSX_BE_FMT_R8G8:case RSX_BE_FMT_R16:return 2;
    case RSX_BE_FMT_R8G8B8A8:case RSX_BE_FMT_R16G16:case RSX_BE_FMT_R16G16F:case RSX_BE_FMT_R32F:return 4;
    case RSX_BE_FMT_R16G16B16A16F:return 8;
    case RSX_BE_FMT_R32G32B32A32F:return 16;
    default:fail("unsupported render target storage format");
    }
}
std::vector<u8> buffer(u32 w,u32 h,u32 bytes) {
    const u64 length=(u64)w*h*bytes;
    if(!w||!h||!bytes||length>maxTransfer)fail("render target transfer exceeds its bounded allocation");
    try{return std::vector<u8>((size_t)length);}
    catch(...){fail("render target transfer allocation failed");}
}
std::vector<u8> expand(const void *data,u32 pitch,u32 w,u32 h,u32 pw,u32 ph,u32 bytes) {
    if((u64)w*bytes>pitch)fail("invalid render target seed stride");
    auto out=buffer(pw,ph,bytes);
    for(u32 y=0;y<ph;y++)for(u32 x=0;x<pw;x++){
        const u32 sx=std::min(w-1,(u32)(((u64)x*2+1)*w/(2ull*pw)));
        const u32 sy=std::min(h-1,(u32)(((u64)y*2+1)*h/(2ull*ph)));
        std::memcpy(out.data()+((size_t)y*pw+x)*bytes,(const u8*)data+(size_t)sy*pitch+(size_t)sx*bytes,bytes);
    }
    return out;
}
Image &image(u32 handle) {
    auto it=images.find(handle);if(it==images.end())fail("unknown render target handle");return it->second;
}
u32 remember(u32 handle,const Image &im){if(handle)images[handle]=im;return handle;}
// Guest-to-physical mapping along one axis of one image. An image's physical
// size is its guest size times the scale, rounded, or its guest size when it is
// small; at 150% a guest dimension that is odd has no exact physical size. So
// every coordinate on that image follows the image's own guest:physical ratio
// rather than the nominal percentage. For every exactly scaled image the two
// agree, and nothing changes. n is a guest pixel edge; the result rounds half up.
u32 axis(u32 n,u32 guest,u32 physical) {
    if(!guest||n>maxDimension)fail("invalid render target rectangle");
    return (u32)(((u64)n*physical*2+guest)/(2ull*guest));
}
Image sub(const Image &source,u32 w,u32 h,u32 bytes) {
    return {w,h,axis(w,source.w,source.pw),axis(h,source.h,source.ph),bytes};
}
// The targets of the draw being recorded: its viewport and scissor are on
// their grid. Until the first bind the nominal percentage applies.
Image bound={1,1,1,1,4};bool haveBound=false;
u32 targetCreated(u32 handle,const Image &im,const char *kind) {
    static unsigned reports;
    if(handle&&(im.w>=960||im.h>=540)&&reports<12){
        ++reports;
        std::fprintf(stderr,"[MAG rendering resolution] %s target %ux%u -> GPU %ux%u\n",kind,im.w,im.h,im.pw,im.ph);
    }
    return remember(handle,im);
}
u32 colorCreate(void *user,rsx_be_format fmt,u32 w,u32 h,const void *seed,u32 pitch) {
    const u32 bytes=bytesPerPixel(fmt);
    const Image im=keepsGuestSize(w,h)?Image{w,h,w,h,bytes}:Image{w,h,dimension(w),dimension(h),bytes};
    std::vector<u8> rows;if(seed)rows=expand(seed,pitch,w,h,im.pw,im.ph,im.bytes);
    return targetCreated(original.color_target_create(user,fmt,im.pw,im.ph,seed?rows.data():nullptr,
                    seed?im.pw*im.bytes:0),im,"color");
}
u32 depthCreate(void *user,u32 w,u32 h) {
    const Image im={w,h,dimension(w),dimension(h),4};
    return targetCreated(original.depth_target_create(user,im.pw,im.ph),im,"depth");
}
// The draw engine binds a depth target with every draw and makes it at least
// as large as the display, so a small colour target comes with a scaled depth
// target. Such a pair is never bound: the colour target gets a stand-in for that
// depth target on its own grid, 64x64, which covers every small target. A
// stand-in starts from, and follows, the clears of the depth target it stands
// for, so clearing and then drawing with depth tests works. It does not share
// what is drawn: a small target does not see depth drawn with a large one, and
// reading the depth target does not give what a small one wrote. bindPipeline
// logs a draw that would need either; the game's exposure steps use no depth.
struct Depth { u32 standIn=0;float clear=1;u8 stencil=0; };
std::unordered_map<u32,Depth> depths;
bool standInBound=false;
u32 standInFor(void*u,u32 depth) {
    Depth &d=depths[depth];
    if(!d.standIn){
        const Image im={smallTarget,smallTarget,smallTarget,smallTarget,4};
        d.standIn=remember(original.depth_target_create(u,im.pw,im.ph),im);
        if(!d.standIn)fail("could not create a depth target for a small render target");
        original.clear_depth_stencil(u,d.standIn,RSX_BE_CLEAR_DEPTH|RSX_BE_CLEAR_STENCIL,d.clear,d.stencil);
    }
    return d.standIn;
}
void depthClear(void*u,u32 depth,u32 flags,float value,u8 stencil) {
    Depth &d=depths[depth];
    if(flags&RSX_BE_CLEAR_DEPTH)d.clear=value;
    if(flags&RSX_BE_CLEAR_STENCIL)d.stencil=stencil;
    original.clear_depth_stencil(u,depth,flags,value,stencil);
    if(d.standIn)original.clear_depth_stencil(u,d.standIn,flags,value,stencil);
}
void colorRelease(void*u,u32 h){images.erase(h);original.color_target_release(u,h);}
void depthRelease(void*u,u32 h) {
    if(const auto it=depths.find(h);it!=depths.end()){
        if(const u32 standIn=it->second.standIn){images.erase(standIn);original.depth_target_release(u,standIn);}
        depths.erase(it);
    }
    images.erase(h);original.depth_target_release(u,h);
}
void textureRelease(void*u,u32 h){images.erase(h);original.texture_release(u,h);}
u32 surfaceView(void*u,u32 h,u32 remap,u32 format) {
    const Image im=image(h);return remember(original.surface_view(u,h,remap,format),im);
}
u32 colorSnapshot(void*u,u32 h){const Image im=image(h);return remember(original.color_snapshot(u,h),im);}
u32 depthSnapshot(void*u,u32 h,u32 w,u32 ht) {
    const Image im=sub(image(h),w,ht,4);
    return remember(original.depth_snapshot(u,h,im.pw,im.ph),im);
}
// A guest texture that reads a depth target's bytes as colour covers the
// target's top-left guest rectangle. The backend builds the view from the
// top-left of the image it holds, which is the physical one, so ask for the
// same rectangle on the physical grid: the view then covers the guest area at
// the scaled resolution, like every other image read from a scaled target.
template<class Backend> u32 depthWordsView(void*u,u32 depth,u32 w,u32 h,u32 remap,u32 format) {
    const Image im=sub(image(depth),w,h,4);
    return remember(static_cast<Backend&>(original).depth_z24_view(u,depth,im.pw,im.ph,remap,format),im);
}
template<class Backend> u32 depthAsColor(void*u,u32 h,u32 w,u32 ht,u32 format) {
    const Image im=sub(image(h),w,ht,format==0x92?2u:4u);
    return remember(static_cast<Backend&>(original).depth_as_color(u,h,im.pw,im.ph,format),im);
}
void rectangle(const Image &im,u32 &x,u32 &y,u32 &w,u32 &h) {
    if((u64)x+w>maxDimension||(u64)y+h>maxDimension)fail("invalid render target rectangle");
    const u32 right=axis(x+w,im.w,im.pw),bottom=axis(y+h,im.h,im.ph);
    x=axis(x,im.w,im.pw);y=axis(y,im.h,im.ph);w=right-x;h=bottom-y;
}
Image nominal(){return {100,100,percent,percent,4};}
// Cases the adapter does not support are logged, once per run each.
void reportOnce(bool &reported,const char *what) {
    if(!reported)std::fprintf(stderr,"[MAG rendering resolution] unsupported: %s\n",what);
    reported=true;
}
void bindTargets(void*u,const u32 *surfaces,u32 count,u32 depth) {
    standInBound=false;
    if(count&&surfaces[0]){
        bound=image(surfaces[0]);haveBound=true;
        const bool small=keepsGuestSize(bound.w,bound.h);
        // The engine asks for a set of targets at the first one's size but takes
        // an existing larger surface for the others. Viewport and scissor have
        // one scale, the first target's.
        for(u32 i=1;i<count;i++)if(surfaces[i]){
            const Image &other=image(surfaces[i]);
            static bool reported;
            if(keepsGuestSize(other.w,other.h)!=small)
                reportOnce(reported,"one draw into color targets of different scales; the later targets are drawn at the wrong scale");
        }
        if(depth&&small){depth=standInFor(u,depth);standInBound=true;}
    }else if(depth){bound=image(depth);haveBound=true;}
    original.bind_targets(u,surfaces,count,depth);
}
void viewport(void*u,float x,float y,float w,float h) {
    const Image im=haveBound?bound:nominal();
    const float sx=(float)im.pw/(float)im.w,sy=(float)im.ph/(float)im.h;
    original.set_viewport(u,x*sx,y*sy,w*sx,h*sy);
}
void scissor(void*u,u32 x,u32 y,u32 w,u32 h){rectangle(haveBound?bound:nominal(),x,y,w,h);original.set_scissor(u,x,y,w,h);}
template<class Backend> void colorRect(void*u,u32 surface,const float *rgba,u32 x,u32 y,u32 w,u32 h) {
    rectangle(image(surface),x,y,w,h);static_cast<Backend&>(original).clear_color_rect(u,surface,rgba,x,y,w,h);
}
template<class Backend> void depthRect(void*u,u32 depth,u32 flags,float value,u8 stencil,u32 x,u32 y,u32 w,u32 h) {
    if(x<smallTarget&&y<smallTarget&&w&&h){
        // The part of it a stand-in covers, made now if need be: a later one
        // starts from whole clears only.
        const u32 standIn=standInFor(u,depth);
        const u32 right=(u32)std::min<u64>(smallTarget,(u64)x+w),bottom=(u32)std::min<u64>(smallTarget,(u64)y+h);
        static_cast<Backend&>(original).clear_depth_stencil_rect(u,standIn,flags,value,stencil,x,y,right-x,bottom-y);
    }
    rectangle(image(depth),x,y,w,h);static_cast<Backend&>(original).clear_depth_stencil_rect(u,depth,flags,value,stencil,x,y,w,h);
}
void colorWrite(void*u,u32 h,u32 x,u32 y,u32 w,u32 ht,const void *rows,u32 pitch) {
    const Image im=image(h);u32 px=x,py=y,pw=w,ph=ht;rectangle(im,px,py,pw,ph);
    if(x>im.w||y>im.h||w>im.w-x||ht>im.h-y)fail("render target write is outside its guest extent");
    auto physical=expand(rows,pitch,w,ht,pw,ph,im.bytes);
    original.color_target_write(u,h,px,py,pw,ph,physical.data(),pw*im.bytes);
}
// Fragment coordinates remain in guest pixels. This runs before the existing
// RSX AA-grid and window-origin transforms, preserving both those conventions
// and the fractional locations of the additional host samples.
// The divisor is the nominal scale: on an image whose guest size the scale
// does not divide (odd sizes at 150%) the far edge lands within half a guest
// pixel of its exact place, while its viewport and scissor still cover it.
// A target that keeps the guest size would need no division, but this program
// is translated before its target is bound and serves other targets too. A
// program that reads its window position in such a target gets it too small. The
// exposure steps, the only targets that small in the game, do not read it.
std::string guestFragment(const char *ps) {
    std::string text=ps;
    if(text.find("input.position")!=std::string::npos){
        const size_t main=text.find("main(PSInput input)");
        const size_t body=main==std::string::npos?std::string::npos:text.find('{',main);
        if(body==std::string::npos)fail("fragment coordinates use an unsupported shader entry point");
        char line[96];std::snprintf(line,sizeof line,"\n    input.position.xy /= %.2f;\n",percent/100.0);
        text.insert(body+1,line);
    }
    return text;
}
// Which pipelines use depth or stencil, for the report in bindPipeline.
struct DepthUse { bool reads,writes; };
std::unordered_map<u32,DepthUse> depthUse;
u32 rememberDepthUse(u32 handle,const rsx_be_render_state *state) {
    if(handle&&state)depthUse[handle]={state->depth_test||state->stencil_enable||state->depth_bounds_test,
                                       (state->depth_test&&state->depth_write)||state->stencil_enable};
    return handle;
}
// The engine binds a draw's targets first, then its pipeline.
void bindPipeline(void*u,u32 handle) {
    if(standInBound)if(const auto it=depthUse.find(handle);it!=depthUse.end()){
        static bool writes,reads;
        if(it->second.writes)reportOnce(writes,"a target of at most 64x64 is drawn with depth or stencil writes; nothing else sees them");
        else if(it->second.reads)reportOnce(reads,"a target of at most 64x64 is drawn with depth or stencil tests; they see clears, not depth drawn elsewhere");
    }
    original.bind_pipeline(u,handle);
}
u32 pipeline(void*u,const char *vs,const char *ps,const rsx_be_render_state *state,
             const rsx_vertex_layout_plan *layout,u32 stride,rsx_be_format fmt,u32 count) {
    return rememberDepthUse(original.pipeline_create(u,vs,guestFragment(ps).c_str(),state,layout,stride,fmt,count),state);
}
// Host-format vertex streams build the same fragment programs through their
// own entry point; their fragment coordinates need the same guest grid.
template<class Backend> u32 hostPipeline(void*u,const char *vs,const char *ps,const rsx_be_render_state *state,
             const rsx_vertex_layout_plan *layout,const u8 *formats,rsx_be_format fmt,u32 count) {
    return rememberDepthUse(static_cast<Backend&>(original).pipeline_create_host(u,vs,guestFragment(ps).c_str(),state,layout,formats,fmt,count),state);
}
struct Region { u32 x,y,w,h; };
Region readRegion(const Image &im,u32 x,u32 y,u32 w,u32 h,u32 pitch) {
    if(!w||!h||x>=im.w||y>=im.h||w>im.w-x||h>im.h-y||(u64)w*im.bytes>pitch)
        fail("invalid guest render target readback");
    const u32 left=(u32)((u64)x*im.pw/im.w),top=(u32)((u64)y*im.ph/im.h);
    const u32 right=std::min(im.pw,(u32)(((u64)(x+w)*im.pw+im.w-1)/im.w));
    const u32 bottom=std::min(im.ph,(u32)(((u64)(y+h)*im.ph+im.h-1)/im.h));
    return {left,top,right-left,bottom-top};
}
void reduce(const Image &im,const Region &r,const u8 *physical,u32 x,u32 y,u32 w,u32 h,void*out,u32 pitch) {
    for(u32 j=0;j<h;j++)for(u32 i=0;i<w;i++){
        const u32 px=std::min(im.pw-1,(u32)(((u64)(x+i)*2+1)*im.pw/(2ull*im.w)));
        const u32 py=std::min(im.ph-1,(u32)(((u64)(y+j)*2+1)*im.ph/(2ull*im.h)));
        std::memcpy((u8*)out+(size_t)j*pitch+(size_t)i*im.bytes,
                    physical+((size_t)(py-r.y)*r.w+px-r.x)*im.bytes,im.bytes);
    }
}
void readback(void*u,u32 h,u32 x,u32 y,u32 w,u32 ht,void*out,u32 pitch) {
    const Image im=image(h);const Region r=readRegion(im,x,y,w,ht,pitch);auto pixels=buffer(r.w,r.h,im.bytes);
    original.readback(u,h,r.x,r.y,r.w,r.h,pixels.data(),r.w*im.bytes);
    reduce(im,r,pixels.data(),x,y,w,ht,out,pitch);
}
int depthReadback(void*u,u32 h,u32 x,u32 y,u32 w,u32 ht,float*out,u32 pitch) {
    const Image im=image(h);const Region r=readRegion(im,x,y,w,ht,pitch);auto pixels=buffer(r.w,r.h,4);
    const int status=original.depth_readback(u,h,r.x,r.y,r.w,r.h,(float*)pixels.data(),r.w*4);
    if(!status)reduce(im,r,pixels.data(),x,y,w,ht,out,pitch);
    return status;
}
// Newer SDKs supply these optional paths. Keep the pinned public runtime
// compatible while preserving exact rectangle/depth-view behavior when present.
template<class Backend> void optionalCallbacks(Backend &target,const Backend &source) {
    if constexpr(requires { source.depth_as_color; })
        if(source.depth_as_color)target.depth_as_color=depthAsColor<Backend>;
    if constexpr(requires { source.clear_color_rect; })
        if(source.clear_color_rect)target.clear_color_rect=colorRect<Backend>;
    if constexpr(requires { source.clear_depth_stencil_rect; })
        if(source.clear_depth_stencil_rect)target.clear_depth_stencil_rect=depthRect<Backend>;
    if constexpr(requires { source.depth_z24_view; })
        if(source.depth_z24_view)target.depth_z24_view=depthWordsView<Backend>;
    if constexpr(requires { source.pipeline_create_host; })
        if(source.pipeline_create_host)target.pipeline_create_host=hostPipeline<Backend>;
}
// The backend's own shutdown frees every image it still holds, stand-ins too.
void forget(){images.clear();depths.clear();depthUse.clear();haveBound=standInBound=false;}
void shutdown(void*u){if(original.shutdown)original.shutdown(u);forget();}
}

extern "C" const rsx_draw_backend *mag_player_render_backend(const rsx_draw_backend *backend) {
    if(!backend){forget();return nullptr;}
    const char *value=std::getenv("MAG_PLAYER_RENDER_SCALE");
    if(!value||!std::strcmp(value,"100"))return backend;
    if(std::strcmp(value,"150")&&std::strcmp(value,"200")&&std::strcmp(value,"300"))
        fail("invalid rendering resolution setting");
    percent=(u32)std::atoi(value);original=*backend;scaled=*backend;forget();
    if(!original.color_target_create||!original.depth_target_create||!original.pipeline_create||
       !original.set_viewport||!original.set_scissor||!original.bind_targets||!original.readback||!original.depth_readback||
       !original.clear_depth_stencil||
       !original.color_target_release||!original.depth_target_release||!original.texture_release)
        fail("Selected backend does not support rendering resolution scaling");
    scaled.shutdown=shutdown;scaled.color_target_create=colorCreate;scaled.depth_target_create=depthCreate;
    scaled.color_target_release=colorRelease;scaled.depth_target_release=depthRelease;scaled.texture_release=textureRelease;
    scaled.clear_depth_stencil=depthClear;
    if(original.color_target_write)scaled.color_target_write=colorWrite;
    if(original.surface_view)scaled.surface_view=surfaceView;
    if(original.color_snapshot)scaled.color_snapshot=colorSnapshot;
    if(original.depth_snapshot)scaled.depth_snapshot=depthSnapshot;
    optionalCallbacks(scaled,original);
    if(original.bind_pipeline)scaled.bind_pipeline=bindPipeline;
    scaled.pipeline_create=pipeline;scaled.bind_targets=bindTargets;scaled.set_viewport=viewport;scaled.set_scissor=scissor;
    scaled.readback=readback;scaled.depth_readback=depthReadback;
    // The packed-depth shortcut operates directly in guest coordinates. Use
    // the existing float readback + guest conversion fallback at higher scale.
    scaled.depth_store_z24=nullptr;scaled.depth_z24_texture=nullptr;
    std::fprintf(stderr,"[MAG rendering resolution] GPU render targets at %u%%; output size is independent\n",percent);
    return &scaled;
}
extern "C" void mag_player_set_render_backend(const rsx_draw_backend *backend) {
    const rsx_draw_backend *chosen=mag_player_render_backend(backend);
#if MAG_PLAYER_RENDER_SCALE_VULKAN
    // Registration runs inside the backend's init, before anything is presented.
    if(backend&&chosen!=backend&&rsx_vulkan_backend_set_present_scale(percent))
        fail("the Vulkan backend refused the rendering resolution's present size");
#endif
    rsx_draw_engine_set_backend(chosen);
}
