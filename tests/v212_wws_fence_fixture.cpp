#include "runtime/syscalls/lv2_syscall_table.h"
#include "v212_wws_fence_observer.h"
#include <cassert>
#include <cerrno>
#include <cstdlib>
#include <cstring>
#include <vector>
extern "C" {
uint8_t* vm_base;
uint32_t ppu_vm_size;
lv2_syscall_table g_lv2_syscalls{};
}
#ifdef FIXTURE_ATOMIC_API
#include "runtime/spu/spu_atomic_record.h"
#include "runtime/platform/win32_compat.h"
static unsigned configurations,record_snapshots;
extern "C" int ps3_spu_atomic_record_configure_ex(uint32_t ea,const uint32_t* ids,uint32_t count,uint32_t flags) {
 assert(flags==1);assert(ea==0x1768914&&count==2&&ids[0]==308268075&&ids[1]==407581476);++configurations;errno=EFAULT;return 0;
}
extern "C" int ps3_spu_atomic_record_snapshot(ps3_spu_atomic_record_snapshot_data* out) {
 ++record_snapshots;assert(configurations==1);*out={};out->version=1;out->configured=1;
 out->word_ea=0x1768914;out->code_image_count=2;out->code_image_ids[0]=308268075;out->code_image_ids[1]=407581476;
 errno=EFAULT;return 0;
}
extern "C" size_t VirtualQuery(const void*,MEMORY_BASIC_INFORMATION*,size_t) {errno=EFAULT;return 0;}
#endif
static unsigned calls;
static uint64_t now_us;
static ppu_context* expected;
static ppu_context entry;
extern "C" unsigned long long ps3_qpc_us(void) { return now_us; }
extern "C" int64_t sys_timer_usleep(ppu_context* ctx) {
    assert(ctx==expected);
    assert(std::memcmp(ctx,&entry,sizeof entry)==0);
    assert(errno==E2BIG);
    ++calls;
    errno=EIO;
    ctx->gpr[3]=0xfedcba9876543210ULL;
    ctx->gpr[7]^=0x112233;
    return -1234567;
}
static int64_t other(ppu_context*) { assert(false); return 0; }
static void w32(unsigned a,unsigned v) { for(unsigned i=0;i<4;++i)vm_base[a+i]=v>>(24-i*8); }
static void w16(unsigned a,unsigned v) {vm_base[a]=v>>8;vm_base[a+1]=v;}
static void prepare(ppu_context& c) {
    c={}; c.gpr[3]=10;c.gpr[11]=141;c.gpr[28]=0x1000;c.gpr[30]=0x12a0;
    c.gpr[31]=59999;c.thread_id=17;c.lr=0x1a5bfc;c.cia=0x1a5be4;
}
static void invoke(ppu_context& c) {
    expected=&c;entry=c;unsigned before=calls;
    errno=E2BIG;
    auto result=g_lv2_syscalls.handlers[141](&c);
    assert(errno==EIO);
    assert(calls==before+1 && result==-1234567);
    entry.gpr[3]=0xfedcba9876543210ULL;entry.gpr[7]^=0x112233;
    assert(std::memcmp(&c,&entry,sizeof entry)==0);
}
int main(int argc,char** argv) {
    assert(argc==2);const char* mode=argv[1];
    std::vector<uint8_t> memory(!std::strcmp(mode,"atomic-enabled")?0x1768920:0xb80000);vm_base=memory.data();ppu_vm_size=memory.size();
    w16(0x12a0,40);w32(0x12a4,0x2000);w32(0x2000,0x3000);w32(0x1288,0x6000);
    for(unsigned i=0;i<28;++i)w32(0x3000+i*4,0xaabb0000+i);
    unsigned markers[]={42,41,65535,39,65535,65535,65535,65535};
    for(unsigned i=0;i<8;++i)w16(0x3070+i*2,markers[i]);
    const bool entries=!std::strncmp(mode,"entries-",8);
    if(entries) {
        w32(0x3008,2);w32(0x303c,0x7000);w32(0x3038,0x8000);
        w16(0x3072,3);w16(0x3062,5);
        w32(0x7018,0xabc00002);w32(0x701c,0x9000);
        w32(0x8028,0xdef00005);w32(0x802c,0x9100);
        w16(0x9000,7);vm_base[0x9002]=6;vm_base[0x9003]=1;
        w16(0x9100,0);vm_base[0x9102]=11;vm_base[0x9103]=2;
        if(!std::strcmp(mode,"entries-zero"))w16(0x9000,0);
        if(!std::strcmp(mode,"entries-bad-counter"))w32(0x701c,ppu_vm_size-2);
        if(!std::strcmp(mode,"entries-null-counter"))w32(0x701c,0);
        if(!std::strcmp(mode,"entries-other-type"))w32(0x7018,0xabc00006),w32(0x701c,0xfffffff0);
        if(!std::strcmp(mode,"entries-bad-array"))w32(0x303c,ppu_vm_size-4),w16(0x3072,0);
        if(!std::strcmp(mode,"entries-null-array"))w32(0x303c,0);
        if(!std::strcmp(mode,"entries-overflow"))w32(0x303c,0xfffffff8);
        if(!std::strcmp(mode,"entries-selector-bad"))w32(0x3008,4);
        if(!std::strcmp(mode,"entries-selector-upper"))w32(0x3008,0xa55a0002);
        if(!std::strcmp(mode,"entries-last-index")) {
            w16(0x3072,65535);w32(0x86ff8,0xabc00002);w32(0x86ffc,0x9000);
        }
    }
    if(!std::strcmp(mode,"atomic-enabled")) {
        w32(0x303c,0x7000);w16(0x3072,3);w32(0x7018,2);w32(0x701c,0x1768914);w16(0x1768914,65535);
    }
    const std::vector<uint8_t> expected_memory=memory;
    g_lv2_syscalls.handlers[140]=other;g_lv2_syscalls.handlers[141]=sys_timer_usleep;
    g_lv2_syscalls.handlers[142]=other;
    unsetenv("MAG_V212_RENDERER_PRODUCER_ATOMICS");
    if(!std::strncmp(mode,"atomic-",7))setenv("MAG_V212_RENDERER_PRODUCER_ATOMICS","1",1);
    unsetenv("MAG_V212_WWS_FENCE_TRACE");
    if(std::strcmp(mode,"off"))setenv("MAG_V212_WWS_FENCE_TRACE","1",1);
    if(!std::strcmp(mode,"zero"))setenv("MAG_V212_WWS_FENCE_TRACE","0",1);
    if(!std::strcmp(mode,"invalid-flag"))setenv("MAG_V212_WWS_FENCE_TRACE","true",1);
    if(!std::strcmp(mode,"guard"))vm_base[0x1a5ba8]=1;
    if(!std::strcmp(mode,"predicate-guard"))vm_base[0x7ffd40]=1;
    if(!std::strcmp(mode,"veneer-guard"))vm_base[0xb7f814]=1;
    if(!std::strcmp(mode,"wrong-handler"))g_lv2_syscalls.handlers[141]=other;
    if(!std::strcmp(mode,"null-handler"))g_lv2_syscalls.handlers[141]=nullptr;
    auto before=g_lv2_syscalls.handlers[141];
    errno=E2BIG;
    int status=mag_v212_wws_fence_observer_init();
    assert(errno==E2BIG);
    bool rejected=!std::strcmp(mode,"atomic-missing")||!std::strcmp(mode,"guard")||!std::strcmp(mode,"predicate-guard")||!std::strcmp(mode,"veneer-guard")||!std::strcmp(mode,"wrong-handler")||!std::strcmp(mode,"null-handler");
    if(rejected){assert(status==-1&&g_lv2_syscalls.handlers[141]==before);return 0;}
    bool off=!std::strcmp(mode,"off")||!std::strcmp(mode,"zero")||!std::strcmp(mode,"invalid-flag");
    assert(status==(off?0:1));
    if(off)assert(g_lv2_syscalls.handlers[141]==before);
    assert(g_lv2_syscalls.handlers[140]==other&&g_lv2_syscalls.handlers[142]==other);
    if(!std::strcmp(mode,"idempotent"))assert(mag_v212_wws_fence_observer_init()==1);
    for(unsigned i=0;i<20;++i){
        ppu_context c;prepare(c);now_us=1000000+i*1000000ULL;
        if(!std::strcmp(mode,"spacing"))now_us=1000000+i*100000ULL;
        if(!std::strcmp(mode,"early"))now_us=1000000+i*1000ULL;
        if(!std::strcmp(mode,"null-vm"))vm_base=nullptr;
        if(!std::strcmp(mode,"alternate-lr"))c.lr=0x1a5c44;
        if(!std::strcmp(mode,"complete")){w16(0x3070,0);for(unsigned j=1;j<8;++j)w16(0x3070+j*2,41);}
        if(!std::strcmp(mode,"reset-token"))w16(0x12a0,40+i);
        if(!std::strcmp(mode,"reset-handle")){w32(0x12a4,0x2000+i*4);w32(0x2000+i*4,0x3000);}
        if(!std::strcmp(mode,"reset-job")){c.gpr[28]=0x1000+i*0x400;c.gpr[30]=c.gpr[28]+0x2a0;w16(c.gpr[30],40);w32(c.gpr[30]+4,0x2000);}
        if(!std::strcmp(mode,"reset-thread"))c.thread_id+=i;
        if(!std::strcmp(mode,"malformed-object"))c.gpr[28]=ppu_vm_size-4,c.gpr[30]=c.gpr[28]+0x2a0;
        if(!std::strcmp(mode,"malformed-handle"))w32(0x12a4,ppu_vm_size-2);
        if(!std::strcmp(mode,"malformed-shared"))w32(0x2000,0xfffffff0);
        if(!std::strcmp(mode,"high-pointer"))c.gpr[28]+=1ULL<<32,c.gpr[30]+=1ULL<<32;
        if(!std::strcmp(mode,"wrong-r30"))c.gpr[30]+=4;
        if(!std::strcmp(mode,"wrong-lr"))c.lr=0x1a5bf8;
        if(!std::strcmp(mode,"wrong-usec"))c.gpr[3]=11;
        if(!std::strcmp(mode,"wrong-syscall"))c.gpr[11]=142;
        if(!std::strcmp(mode,"idempotent"))now_us=1000000;
        invoke(c);
        if(entries)assert(std::memcmp(memory.data(),expected_memory.data(),memory.size())==0);
    }
#ifdef FIXTURE_ATOMIC_API
    assert(configurations==1&&record_snapshots==1);
#endif
}
