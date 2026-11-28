#include "v212_movie_picture_hooks.h"
#include "ppu_recomp.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>

extern "C" {
extern uint8_t* vm_base;
extern uint32_t ppu_vm_size;
void sail_graphics_picture_capture_begin(void);
uint64_t sail_graphics_picture_capture_end(void);
int rsx_picture_bind_descriptor(uint32_t, uint64_t);
int rsx_picture_capture_command(uint32_t, uint32_t, uint32_t, uint32_t);
const uint8_t* rsx_picture_data(uint64_t, uint32_t, uint32_t, uint32_t);
void rsx_picture_release(uint64_t);
}
namespace {
bool enabled() {
    const char* value=std::getenv("PS3RECOMP_SAIL_TIMED_THX");
    return value && !std::strcmp(value,"1");
}
bool range(uint64_t address, uint64_t bytes) {
    const uint64_t limit=ppu_vm_size ? uint64_t(ppu_vm_size) : (UINT64_C(1)<<32);
    return vm_base && address && address<limit && bytes<=limit-address;
}
[[noreturn]] void reject(const char* reason) {
    std::fprintf(stderr,"[mag-v212-picture] rejected: %s\n",reason);
    std::fflush(stderr);
    std::_Exit(89);
}
}
extern "C" void mag_v212_movie_picture_begin(void) {
    if(enabled()) sail_graphics_picture_capture_begin();
}
extern "C" void mag_v212_movie_picture_end(uint32_t object, int completed) {
    if(!enabled()) return;
    const uint64_t token=sail_graphics_picture_capture_end();
    if(!completed) { if(token) rsx_picture_release(token); return; }
    // Exact 2.12 B459A8 constructs the 32-byte descriptor at object+18.
    if(!range(uint64_t(object)+0x18,32)) {
        if(token) rsx_picture_release(token);
        reject("descriptor outside guest memory");
    }
    const uint32_t descriptor=object+0x18, offset=vm_read32(descriptor);
    const uint32_t location=(vm_read32(descriptor+4)&3)==2 ? 1 : 0;
    if(token && !rsx_picture_data(token,location,offset,5120*720)) {
        rsx_picture_release(token);
        reject("selected picture disagrees with original descriptor");
    }
    // Binding zero withdraws the previous picture on the original fallback path.
    const int result=rsx_picture_bind_descriptor(descriptor,token);
    if(token) rsx_picture_release(token);
    if(result!=1) reject("descriptor identity publication failed");
}
extern "C" void mag_v212_movie_picture_command(uint32_t data_ea, uint32_t descriptor, uint32_t offset) {
    if(!enabled()) return;
    if(!range(descriptor,32) || !range(data_ea,4)) reject("command outside guest memory");
    const uint32_t location=(vm_read32(descriptor+4)&3)==2 ? 1 : 0;
    if(rsx_picture_capture_command(data_ea,descriptor,location,offset)<0)
        reject("command picture identity unavailable");
}
