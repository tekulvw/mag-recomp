#include "runtime/syscalls/lv2_syscall_table.h"
#include "v212_gcm_ref_observer.h"
#include <cassert>
#include <cerrno>
#include <cstdlib>
#include <cstring>
#include <vector>
#ifdef FIXTURE_QUERY
#include "libs/video/gcm_read_snapshot.h"
#endif
extern "C" {
uint8_t* vm_base;
uint32_t ppu_vm_size;
lv2_syscall_table g_lv2_syscalls{};
}
static uint64_t now_us=1000000;
static unsigned timer_calls,query_calls,wws_calls;
static ppu_context* expected;
static ppu_context entry;
static const char* mode;
extern "C" unsigned long long ps3_qpc_us() {errno=EFAULT;return now_us;}
extern "C" int64_t sys_timer_usleep(ppu_context* ctx) {
    assert(ctx==expected && !std::memcmp(ctx,&entry,sizeof entry));
    assert(errno==E2BIG);++timer_calls;ctx->gpr[3]=0xfeed;errno=ERANGE;return -91;
}
static int64_t wws_timer(ppu_context* ctx) {++wws_calls;return sys_timer_usleep(ctx);}
static int64_t unknown_timer(ppu_context*) {return 99;}
int mag_v212_wws_fence_observer_init() {
    errno=EFAULT;
    return std::getenv("MAG_V212_WWS_FENCE_TRACE") &&
        !std::strcmp(std::getenv("MAG_V212_WWS_FENCE_TRACE"),"1") &&
        g_lv2_syscalls.handlers[141]==wws_timer ? 1 : -1;
}
#ifdef FIXTURE_QUERY
extern "C" int ps3_gcm_read_snapshot(ps3_gcm_read_snapshot_data* out,uint32_t size) {
    assert(size==sizeof *out);assert(!std::memcmp(expected,&entry,sizeof entry));++query_calls;errno=EFAULT;
    if (!std::strcmp(mode,"fifo-busy") || !std::strcmp(mode,"ref-busy") || !std::strcmp(mode,"unavailable")) {
        std::memset(out,0xcc,sizeof *out);
        return !std::strcmp(mode,"fifo-busy") ? 1 : !std::strcmp(mode,"ref-busy") ? 2 : 3;
    }
    *out={};out->version=1;out->struct_size=sizeof *out;out->current_racy=1;out->validity=63;
    out->control_ea=0xb0002000;out->control_put=0x189424;out->control_get=0x17b4d0;out->control_ref=0x1000;
    out->internal_get=0x17b4d0;out->context_ea=0x5000;out->ref_qhead=4;out->ref_qtail=6;out->ref_pending=2;
    out->ref_next=0x1234;out->ref_last=0x5678;out->ref_pub_count=17;out->checked_receipt=19;out->trace_count=4;
    for (unsigned i=0;i<4;++i)out->trace[i]={0x100+4*i,0x20000100+4*i};
    if (!std::strcmp(mode,"bad-version"))out->version=2;
    if (!std::strcmp(mode,"bad-size"))out->struct_size=127;
    if (!std::strcmp(mode,"bad-validity"))out->validity=128;
    if (!std::strcmp(mode,"bad-racy"))out->current_racy=0;
    if (!std::strcmp(mode,"bad-trace"))out->trace_count=5;
    if (!std::strcmp(mode,"missing-trace"))out->validity&=~PS3_GCM_READ_SNAPSHOT_VALID_TRACE;
    if (!std::strcmp(mode,"empty-queue")) {
        out->validity&=~(PS3_GCM_READ_SNAPSHOT_VALID_REF_NEXT|PS3_GCM_READ_SNAPSHOT_VALID_REF_LAST);
        out->ref_pending=0;out->ref_qtail=out->ref_qhead;out->ref_next=out->ref_last=0xcafebabe;
    }
    return 0;
}
#endif
static void invoke(ppu_context& ctx) {
    ctx.gpr[3]=!std::strcmp(mode,"wrong-usec") ? 9 : 10;entry=ctx;expected=&ctx;errno=E2BIG;
    const auto result=g_lv2_syscalls.handlers[141](&ctx);
    assert(result==-91 && errno==ERANGE);
    entry.gpr[3]=0xfeed;assert(!std::memcmp(&ctx,&entry,sizeof ctx));
}
int main(int argc,char** argv) {
    assert(argc==2);mode=argv[1];unsetenv("MAG_V212_GCM_REF_TRACE");unsetenv("MAG_V212_WWS_FENCE_TRACE");
    std::vector<uint8_t> bytes(0x1600000);vm_base=bytes.data();ppu_vm_size=uint32_t(bytes.size());
    g_lv2_syscalls.handlers[141]=sys_timer_usleep;
    if (std::strcmp(mode,"off"))setenv("MAG_V212_GCM_REF_TRACE","1",1);
    if (!std::strcmp(mode,"zero"))setenv("MAG_V212_GCM_REF_TRACE","0",1);
    if (!std::strcmp(mode,"invalid-flag"))setenv("MAG_V212_GCM_REF_TRACE","2",1);
    if (!std::strcmp(mode,"bad-code"))vm_base[0x1b2624]=1;
    if (!std::strcmp(mode,"bad-toc"))vm_base[0x15ee7b4]=1;
    if (!std::strcmp(mode,"null-vm"))vm_base=nullptr;
    if (!std::strcmp(mode,"small-vm"))ppu_vm_size=0x1000;
    if (!std::strcmp(mode,"unknown-handler"))g_lv2_syscalls.handlers[141]=unknown_timer;
    if (!std::strcmp(mode,"null-handler"))g_lv2_syscalls.handlers[141]=nullptr;
    if (!std::strcmp(mode,"wws-chain")) {
        setenv("MAG_V212_WWS_FENCE_TRACE","1",1);g_lv2_syscalls.handlers[141]=wws_timer;
    }
    const auto prior=g_lv2_syscalls.handlers[141];errno=E2BIG;
    int installed=mag_v212_gcm_ref_observer_init();assert(errno==E2BIG);
    const bool off=!std::strcmp(mode,"off")||!std::strcmp(mode,"zero");
#ifdef FIXTURE_QUERY
    const bool rejected=!std::strcmp(mode,"invalid-flag")||!std::strcmp(mode,"bad-code")||!std::strcmp(mode,"bad-toc")||
        !std::strcmp(mode,"null-vm")||!std::strcmp(mode,"small-vm")||!std::strcmp(mode,"unknown-handler")||!std::strcmp(mode,"null-handler");
    if (rejected || off) {assert(installed==(off ? 0 : -1));assert(g_lv2_syscalls.handlers[141]==prior);return 0;}
#else
    assert(installed==(off ? 0 : -1));assert(g_lv2_syscalls.handlers[141]==prior);return 0;
#endif
    assert(installed==1);assert(mag_v212_gcm_ref_observer_init()==1);assert(errno==E2BIG);
    ppu_context ctx{};ctx.gpr[2]=0x15eca10;ctx.gpr[11]=141;ctx.gpr[28]=0x173fd84;
    ctx.gpr[29]=0xb0002000;ctx.gpr[30]=0x1234;ctx.gpr[31]=0x6000;ctx.lr=0x1b299c;ctx.thread_id=7;
    if (!std::strcmp(mode,"wrong-lr"))ctx.lr++;
    if (!std::strcmp(mode,"wrong-toc"))ctx.gpr[2]++;
    if (!std::strcmp(mode,"wrong-slot"))ctx.gpr[28]++;
    if (!std::strcmp(mode,"wrong-syscall"))ctx.gpr[11]++;
    if (!std::strcmp(mode,"high-target"))ctx.gpr[30]=UINT64_C(0x100000000);
    if (!std::strcmp(mode,"high-renderer"))ctx.gpr[31]=UINT64_C(0x100000000);
    if (!std::strcmp(mode,"null-renderer"))ctx.gpr[31]=0;
    const bool mismatch=!std::strncmp(mode,"wrong-",6)||!std::strncmp(mode,"high-",5)||!std::strcmp(mode,"null-renderer");
    const auto before=bytes;invoke(ctx);
    if (!std::strcmp(mode,"early")) {now_us+=249999;invoke(ctx);assert(query_calls==0);}
    else if (!std::strcmp(mode,"spacing")) {
        now_us+=250000;invoke(ctx);now_us+=999999;invoke(ctx);now_us++;invoke(ctx);assert(query_calls==2);
    } else if (!std::strncmp(mode,"reset-",6)) {
        now_us+=200000;
        if (!std::strcmp(mode,"reset-target"))ctx.gpr[30]++;
        if (!std::strcmp(mode,"reset-renderer"))ctx.gpr[31]++;
        if (!std::strcmp(mode,"reset-thread"))ctx.thread_id++;
        if (!std::strcmp(mode,"reset-control"))ctx.gpr[29]++;
        invoke(ctx);now_us+=100000;invoke(ctx);assert(query_calls==0);
    } else {
        for (unsigned i=0;i<12;++i) {now_us=1250000+1000000ull*i;invoke(ctx);}
        assert(query_calls==(mismatch ? 0 : 8));
    }
    assert(bytes==before);assert(timer_calls>0);
    if (!std::strcmp(mode,"wws-chain"))assert(wws_calls==timer_calls);
    return 0;
}
