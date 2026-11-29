#include "v212_gcm_ref_observer.h"
#include "v212_wws_fence_observer.h"
#include "runtime/syscalls/lv2_syscall_table.h"
#include <atomic>
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <mutex>

#if __has_include("libs/video/gcm_read_snapshot.h")
#include "libs/video/gcm_read_snapshot.h"
#if defined(PS3_GCM_READ_SNAPSHOT_VERSION) && PS3_GCM_READ_SNAPSHOT_VERSION == 1u && \
    defined(PS3_GCM_READ_SNAPSHOT_TRACE_CAPACITY) && PS3_GCM_READ_SNAPSHOT_TRACE_CAPACITY == 4u
#define MAG_REF_HAS_SNAPSHOT 1
#endif
#endif
#ifndef MAG_REF_HAS_SNAPSHOT
#define MAG_REF_HAS_SNAPSHOT 0
#endif
extern "C" {
extern uint8_t* vm_base;
extern uint32_t ppu_vm_size;
int64_t sys_timer_usleep(ppu_context*);
unsigned long long ps3_qpc_us(void);
}
namespace {
struct ErrnoGuard { int saved=errno; ~ErrnoGuard() { errno=saved; } };
#if MAG_REF_HAS_SNAPSHOT
struct RefGuard { uint32_t address,length;uint64_t fnv64; };
#include "mag_v212_gcm_ref_guards.h"
lv2_syscall_fn original;
std::mutex installation;
std::atomic<unsigned> records{0};
struct Wait {
    uint64_t thread=0,first_us=0,last_us=0;
    uint32_t target=0,renderer=0,control=0;
    bool active=false,emitted=false;
};
thread_local Wait waiting;
bool source_matches() {
    static_assert(sizeof ref_guards/sizeof *ref_guards==2,"exact frame wait and TOC guard set");
    const uint64_t end=ppu_vm_size ? ppu_vm_size : UINT64_C(0x100000000);
    if (!vm_base) return false;
    for (const auto& guard:ref_guards) {
        if (!guard.address || guard.address>=end || guard.length>end-guard.address) return false;
        uint64_t hash=UINT64_C(14695981039346656037);
        for (uint32_t i=0;i<guard.length;++i)
            hash=(hash^reinterpret_cast<volatile const uint8_t*>(vm_base)[guard.address+i])*UINT64_C(1099511628211);
        if (hash!=guard.fnv64) return false;
    }
    return true;
}
void observe(const ppu_context* ctx) {
    if (records.load(std::memory_order_relaxed)>=8) return;
    if (!ctx || ctx->gpr[11]!=141 || ctx->gpr[3]!=10 || ctx->lr!=0x1b299c ||
            ctx->gpr[2]!=0x15eca10 || ctx->gpr[28]!=0x173fd84 ||
            !ctx->gpr[31] || ctx->gpr[31]>UINT32_MAX || ctx->gpr[30]>UINT32_MAX ||
            ctx->gpr[29]>UINT32_MAX) { waiting={};return; }
    const uint32_t target=uint32_t(ctx->gpr[30]),renderer=uint32_t(ctx->gpr[31]),control=uint32_t(ctx->gpr[29]);
    const uint64_t now=ps3_qpc_us();
    if (!waiting.active || waiting.thread!=ctx->thread_id || waiting.target!=target ||
            waiting.renderer!=renderer || waiting.control!=control || now<waiting.first_us ||
            (waiting.emitted && now<waiting.last_us)) {
        waiting={ctx->thread_id,now,0,target,renderer,control,true,false};return;
    }
    if (now-waiting.first_us<250000 || (waiting.emitted && now-waiting.last_us<1000000)) return;
    unsigned index=records.load(std::memory_order_relaxed);
    do { if (index>=8) return; }
    while (!records.compare_exchange_weak(index,index+1,std::memory_order_relaxed));
    waiting.last_us=now;waiting.emitted=true;
    ps3_gcm_read_snapshot_data snapshot{};
    const int status=ps3_gcm_read_snapshot(&snapshot,sizeof snapshot);
    constexpr uint32_t required=PS3_GCM_READ_SNAPSHOT_VALID_CONTROL|PS3_GCM_READ_SNAPSHOT_VALID_FIFO|PS3_GCM_READ_SNAPSHOT_VALID_REF;
    const bool valid=status==PS3_GCM_READ_SNAPSHOT_OK &&
        snapshot.version==1 && snapshot.struct_size==sizeof snapshot && snapshot.current_racy==1 &&
        (snapshot.validity&required)==required && !(snapshot.validity&~uint32_t(63)) &&
        snapshot.trace_count<=PS3_GCM_READ_SNAPSHOT_TRACE_CAPACITY &&
        (!snapshot.trace_count || (snapshot.validity&PS3_GCM_READ_SNAPSHOT_VALID_TRACE));
    std::fprintf(stderr,"[mag-v212-gcm-ref] snapshot=%u qpc_us=%llu elapsed_us=%llu target_ref=%08X renderer=%08X control_slot=0173FD84 guest_control=%08X thread=%llu lr=%08X query_status=%d metadata_valid=%u current_racy=1",
        index+1,(unsigned long long)now,(unsigned long long)(now-waiting.first_us),target,renderer,control,
        (unsigned long long)ctx->thread_id,unsigned(ctx->lr),status,unsigned(valid));
    if (valid) {
        std::fprintf(stderr," validity=%08X control_ea=%08X control_matches_guest=%u put=%08X published_get=%08X ref=%08X internal_get=%08X calloff=%08X context_ea=%08X checked_failed=%u deferred_pending=%u ref_head=%u ref_tail=%u ref_pending=%u ref_next_valid=%u ref_next=%08X ref_last_valid=%u ref_last=%08X ref_pub_count=%llu checked_receipt=%llu trace_count=%u trace=",
            snapshot.validity,snapshot.control_ea,unsigned(snapshot.control_ea==control),snapshot.control_put,
            snapshot.control_get,snapshot.control_ref,snapshot.internal_get,snapshot.calloff,snapshot.context_ea,
            snapshot.checked_failed,snapshot.deferred_reports,snapshot.ref_qhead,snapshot.ref_qtail,snapshot.ref_pending,
            unsigned(bool(snapshot.validity&PS3_GCM_READ_SNAPSHOT_VALID_REF_NEXT)),
            snapshot.validity&PS3_GCM_READ_SNAPSHOT_VALID_REF_NEXT ? snapshot.ref_next : 0,
            unsigned(bool(snapshot.validity&PS3_GCM_READ_SNAPSHOT_VALID_REF_LAST)),
            snapshot.validity&PS3_GCM_READ_SNAPSHOT_VALID_REF_LAST ? snapshot.ref_last : 0,
            (unsigned long long)snapshot.ref_pub_count,(unsigned long long)snapshot.checked_receipt,snapshot.trace_count);
        for (uint32_t i=0;i<snapshot.trace_count;++i)
            std::fprintf(stderr,"%s%08X:%08X",i?",":"",snapshot.trace[i].io,snapshot.trace[i].header);
    }
    std::fputc('\n',stderr);
    if (index+1==8) std::fputs("[mag-v212-gcm-ref] suppressed after 8 records\n",stderr);
    std::fflush(stderr);
}
int64_t timer(ppu_context* ctx) {
    { ErrnoGuard saved;observe(ctx); }
    return original(ctx); // The verified prior handler owns the real sleep/result.
}
#endif
}
int mag_v212_gcm_ref_observer_init() {
    ErrnoGuard saved;
    const char* flag=std::getenv("MAG_V212_GCM_REF_TRACE");
    if (!flag || !std::strcmp(flag,"0")) return 0;
    if (std::strcmp(flag,"1")) {
        std::fputs("[mag-v212-gcm-ref] rejected invalid explicit observer flag\n",stderr);return -1;
    }
#if !MAG_REF_HAS_SNAPSHOT
    std::fputs("[mag-v212-gcm-ref] unsupported: qualified SDK TRY snapshot API is unavailable\n",stderr);return -1;
#else
    std::lock_guard<std::mutex> lock(installation);
    auto previous=g_lv2_syscalls.handlers[141];
    if (previous==timer && original) return 1;
    if (!previous || !source_matches()) {
        std::fputs("[mag-v212-gcm-ref] rejected source or timer handler\n",stderr);return -1;
    }
    // Main installs the independent WWS observer first. Its idempotent init
    // validates its exact private wrapper and underlying real timer; arbitrary
    // preinstalled handlers cannot enter this chain.
    if (previous!=sys_timer_usleep &&
            (mag_v212_wws_fence_observer_init()!=1 || g_lv2_syscalls.handlers[141]!=previous)) {
        std::fputs("[mag-v212-gcm-ref] rejected unknown prior timer handler\n",stderr);return -1;
    }
    original=previous;g_lv2_syscalls.handlers[141]=timer;
    std::fputs("[mag-v212-gcm-ref] enabled minimum_wait_us=250000 interval_us=1000000 records=8 current_racy=1\n",stderr);
    return 1;
#endif
}
