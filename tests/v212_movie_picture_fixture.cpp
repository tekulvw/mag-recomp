#include "v212_movie_picture_hooks.h"
#include <cassert>
#include <cstdlib>
#include <cstring>
#include <stdexcept>

static uint8_t memory[4096];
extern "C" {
uint8_t* vm_base = memory;
uint32_t ppu_vm_size = sizeof(memory);
uint32_t vm_read32(uint64_t a) {
    assert(a+4 <= sizeof(memory));
    return (memory[a]<<24)|(memory[a+1]<<16)|(memory[a+2]<<8)|memory[a+3];
}
}
static unsigned began, ended, released, bound, captured;
static uint64_t selected = 71, bound_token;
static uint32_t bound_descriptor;
static bool matches = true;
static int bind_result = 1, command_result = 1;
extern "C" void sail_graphics_picture_capture_begin() { ++began; }
extern "C" uint64_t sail_graphics_picture_capture_end() { ++ended; return selected; }
extern "C" void rsx_picture_release(uint64_t t) { assert(t==71); ++released; }
extern "C" const uint8_t* rsx_picture_data(uint64_t t,uint32_t l,uint32_t o,uint32_t n) {
    assert(t==71 && l==1 && o==0x1234 && n==5120*720); return matches?memory:nullptr;
}
extern "C" int rsx_picture_bind_descriptor(uint32_t d,uint64_t t) {
    ++bound;bound_descriptor=d;bound_token=t;return bind_result;
}
extern "C" int rsx_picture_capture_command(uint32_t a,uint32_t d,uint32_t l,uint32_t o) {
    assert(a==0x304 && d==0x118 && l==1 && o==0x1234);++captured;return command_result;
}
int main(int argc,char** argv) {
    assert(argc==2); const char* mode=argv[1];
    unsetenv("PS3RECOMP_SAIL_TIMED_THX");
    if(!strcmp(mode,"disabled")) {
        V212MoviePictureScope s(0xffffffff);
        mag_v212_movie_picture_command(0xffffffff,0xffffffff,0);
        assert(!began&&!ended&&!bound&&!released&&!captured); return 0;
    }
    setenv("PS3RECOMP_SAIL_TIMED_THX","1",1);
    memory[0x11a]=0x12;memory[0x11b]=0x34;memory[0x11f]=2;
    if(!strcmp(mode,"mismatch")) matches=false;
    if(!strcmp(mode,"bind-error")) bind_result=0;
    if(!strcmp(mode,"command-error")) command_result=-1;
    if(!strcmp(mode,"command")||!strcmp(mode,"command-error")) {
        mag_v212_movie_picture_command(0x304,0x118,0x1234);assert(captured==1);return 0;
    }
    if(!strcmp(mode,"bad-command")) {
        mag_v212_movie_picture_command(0xffe,0x118,0x1234);return 3;
    }
    if(!strcmp(mode,"fallback")) selected=0;
    if(!strcmp(mode,"unwind")) {
        try {V212MoviePictureScope s(0x100);throw std::runtime_error("fixture");}
        catch(const std::runtime_error&) {}
        assert(began==1&&ended==1&&released==1&&!bound);return 0;
    }
    {V212MoviePictureScope s(!strcmp(mode,"bad-object")?0xfffffff0:0x100);}
    assert(began==1&&ended==1&&bound==1&&bound_descriptor==0x118);
    assert(bound_token==selected&&released==(selected?1u:0u));
}
