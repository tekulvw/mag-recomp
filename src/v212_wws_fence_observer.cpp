#include "v212_wws_fence_observer.h"
#include "v212_renderer_atomics.h"
#include "runtime/syscalls/lv2_syscall_table.h"
#include <algorithm>
#include <atomic>
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <mutex>

extern "C" {
extern uint8_t* vm_base;
extern uint32_t ppu_vm_size;
int64_t sys_timer_usleep(ppu_context*);
unsigned long long ps3_qpc_us(void);
}
namespace {
struct FenceGuard { uint32_t address, length; uint64_t fnv64; };
#include "mag_v212_wws_fence_guards.h"
lv2_syscall_fn original;
std::mutex installation;
std::atomic<unsigned> snapshots{0};
struct ErrnoGuard { int saved=errno; ~ErrnoGuard() { errno=saved; } };
bool readable(uint64_t address, uint64_t count) {
    const uint64_t end=ppu_vm_size ? ppu_vm_size : UINT64_C(0x100000000);
    return vm_base && address && address<end && count<=end-address;
}
uint8_t byte(uint32_t address) {
    return reinterpret_cast<volatile const uint8_t*>(vm_base)[address];
}
uint16_t be16(uint32_t address) { return uint16_t(byte(address))<<8 | byte(address+1); }
uint32_t be32(uint32_t address) {
    return uint32_t(byte(address))<<24 | uint32_t(byte(address+1))<<16 |
           uint32_t(byte(address+2))<<8 | byte(address+3);
}
bool source_matches() {
    static_assert(sizeof fence_guards/sizeof *fence_guards==3,"exact wait/predicate/veneer guard set");
    for (const auto& guard:fence_guards) {
        if (!readable(guard.address,guard.length)) return false;
        uint64_t hash=UINT64_C(14695981039346656037);
        for (uint32_t i=0;i<guard.length;++i) hash=(hash^byte(guard.address+i))*UINT64_C(1099511628211);
        if (hash!=guard.fnv64) return false;
    }
    return true;
}
struct NextEntry {
    uint32_t array=0, entry=0, word0=0, word1=0, counter=0;
    uint16_t next=0, type=0, count=0;
    uint8_t wid=0, ready=0;
    bool valid=false, counter_valid=false;
};
NextEntry next_entry(uint32_t shared, unsigned index) {
    NextEntry result;
    if (index>3) return result;
    const uint64_t vector=uint64_t(shared)+0x30+4*index;
    const uint64_t marker=uint64_t(shared)+0x40+16*index;
    if (!readable(vector,4) || !readable(marker,4)) return result;
    result.array=be32(uint32_t(vector));
    result.next=be16(uint32_t(marker)+2);
    // The reviewed policy uses arrayEA+8*N. Do not apply a capacity mask,
    // modulo, or pointer truncation. A null base is invalid even for N!=0.
    const uint64_t offset=uint64_t(result.next)*8;
    if (!result.array || offset>UINT64_MAX-uint64_t(result.array)) return result;
    const uint64_t entry=uint64_t(result.array)+offset;
    if (entry>UINT32_MAX || !readable(entry,8)) return result;
    result.entry=uint32_t(entry);
    result.word0=be32(result.entry);result.word1=be32(result.entry+4);
    result.type=uint16_t(result.word0); // copied BE16 at entry+2
    result.valid=true;
    if (result.type==2 || result.type==5) {
        result.counter=result.word1;
        if (readable(result.counter,4)) {
            result.count=be16(result.counter);
            result.wid=byte(result.counter+2);result.ready=byte(result.counter+3);
            result.counter_valid=true;
        }
    }
    // A changing entry/array may represent a different claim. Decline only
    // this metadata; the primary fence snapshot and real sleep still proceed.
    if (be32(uint32_t(vector))!=result.array || be16(uint32_t(marker)+2)!=result.next ||
            be32(result.entry)!=result.word0 || be32(result.entry+4)!=result.word1)
        return NextEntry{};
    return result;
}
void format_entry(char* buffer, size_t size, const char* prefix, const NextEntry& entry) {
    std::snprintf(buffer,size,
        " %s_valid=%u %s_array=0x%08X %s_next=%u %s_entry=0x%08X %s_words=%08X,%08X %s_type=%u %s_counter_valid=%u %s_counter=0x%08X %s_count=%u %s_wid=%u %s_ready=%u",
        prefix,unsigned(entry.valid),prefix,entry.array,prefix,unsigned(entry.next),prefix,entry.entry,
        prefix,entry.word0,entry.word1,prefix,unsigned(entry.type),prefix,unsigned(entry.counter_valid),
        prefix,entry.counter,prefix,unsigned(entry.count),prefix,unsigned(entry.wid),prefix,unsigned(entry.ready));
}
struct Wait {
    uint64_t thread=0, first_us=0, last_us=0;
    uint32_t job=0, handle=0, shared=0;
    uint16_t token=0;
    bool active=false, emitted=false;
};
thread_local Wait waiting;
void observe(const ppu_context* ctx) {
    if (snapshots.load(std::memory_order_relaxed)>=8) return;
    const uint64_t job=ctx->gpr[28];
    if (ctx->gpr[11]!=141 || ctx->gpr[3]!=10 ||
            (ctx->lr!=0x1a5bfc && ctx->lr!=0x1a5c44) ||
            job>UINT32_MAX || ctx->gpr[30]!=job+0x2a0 || !readable(job,0x2a8)) {
        waiting={};return;
    }
    const uint16_t token=be16(uint32_t(job)+0x2a0);
    const uint32_t handle=be32(uint32_t(job)+0x2a4);
    if (!readable(handle,4)) { waiting={};return; }
    const uint32_t shared=be32(handle);
    if (!readable(shared,0x80)) { waiting={};return; }
    const uint64_t now=ps3_qpc_us();
    if (!waiting.active || waiting.job!=job || waiting.token!=token ||
            waiting.handle!=handle || waiting.shared!=shared || waiting.thread!=ctx->thread_id ||
            now<waiting.first_us || (waiting.emitted && now<waiting.last_us)) {
        waiting={ctx->thread_id,now,0,uint32_t(job),handle,shared,token,true,false};return;
    }
    if (now-waiting.first_us<250000 || (waiting.emitted && now-waiting.last_us<1000000)) return;
    char header[28*9];
    for (unsigned i=0;i<28;++i)
        std::snprintf(header+i*9,sizeof header-i*9,i==27 ? "%08X" : "%08X,",be32(shared+i*4));
    uint16_t markers[8];
    // These are bounded, sequential observations of concurrently changing guest
    // fields, not an atomic whole-line snapshot or a completion publication.
    for (unsigned i=0;i<8;++i) markers[i]=be16(shared+0x70+i*2);
    uint16_t minimum=markers[1];
    for (unsigned i=2;i<8;++i) minimum=std::min(minimum,markers[i]);
    const uint32_t selector_word=be32(shared+8);
    // This observer's conservative low16<=3 admission is address-equivalent
    // for the reviewed PM; it is not proof of the producer field's type.
    const uint16_t selector_low16=uint16_t(selector_word);
    const NextEntry wait3=next_entry(shared,3);
    NextEntry selected;
    if (selector_low16<=3) selected=next_entry(shared,selector_low16);
    if (be32(shared+8)!=selector_word) selected=NextEntry{};
    char wait_metadata[512], selected_metadata[512];
    format_entry(wait_metadata,sizeof wait_metadata,"wait3",wait3);
    format_entry(selected_metadata,sizeof selected_metadata,"selected",selected);
    // Decline a changed pointer/token rather than combine two object lifetimes.
    if (be16(uint32_t(job)+0x2a0)!=token || be32(uint32_t(job)+0x2a4)!=handle || be32(handle)!=shared) {
        waiting={};return;
    }
    unsigned count=snapshots.load(std::memory_order_relaxed);
    do { if (count>=8) return; }
    while (!snapshots.compare_exchange_weak(count,count+1,std::memory_order_relaxed));
    waiting.last_us=now;waiting.emitted=true;
    std::fprintf(stderr,"[mag-v212-wws-fence] snapshot=%u qpc_us=%llu elapsed_us=%llu job=0x%08X token=%u handle=0x%08X shared=0x%08X shared_be32_00_6c=%s channel=3 markers=%u,%u,%u,%u,%u,%u,%u,%u min7=%u complete=%u module=0x%08X countdown=%d thread=%llu lr=0x%08X thread_entry_cia=0x%08X selector_word=0x%08X selector_low16=%u selector_valid=%u%s%s non_atomic=1\n",
        count+1,(unsigned long long)now,(unsigned long long)(now-waiting.first_us),unsigned(job),unsigned(token),handle,shared,header,
        unsigned(markers[0]),unsigned(markers[1]),unsigned(markers[2]),unsigned(markers[3]),
        unsigned(markers[4]),unsigned(markers[5]),unsigned(markers[6]),unsigned(markers[7]),
        unsigned(minimum),unsigned(minimum>=token),be32(uint32_t(job)+0x288),int32_t(ctx->gpr[31]),
        (unsigned long long)ctx->thread_id,unsigned(ctx->lr),unsigned(ctx->cia),selector_word,
        unsigned(selector_low16),unsigned(selector_low16<=3),wait_metadata,selected_metadata);
    mag_v212_renderer_atomics_dump(now,uint32_t(job),token,handle,shared,
        (wait3.counter_valid&&wait3.counter==0x1768914)||(selected.counter_valid&&selected.counter==0x1768914),
        selected.valid ? selected.array : 0,selector_word);
    if (count+1==8) std::fputs("[mag-v212-wws-fence] suppressed after 8 snapshots\n",stderr);
    std::fflush(stderr);
}
int64_t timer(ppu_context* ctx) {
    { ErrnoGuard saved; observe(ctx); }
    return original(ctx); // Original handler owns the actual sleep and result.
}
}
int mag_v212_wws_fence_observer_init() {
    ErrnoGuard saved;
    const char* enabled=std::getenv("MAG_V212_WWS_FENCE_TRACE");
    if (!enabled || std::strcmp(enabled,"1")) {
        if (mag_v212_renderer_atomics_requested()) return -1;
        return 0;
    }
    std::lock_guard<std::mutex> lock(installation);
    if (g_lv2_syscalls.handlers[141]==timer && original==sys_timer_usleep) return 1;
    if (g_lv2_syscalls.handlers[141]!=sys_timer_usleep || !source_matches()) {
        std::fputs("[mag-v212-wws-fence] rejected source or original timer handler; not installed\n",stderr);
        return -1;
    }
    if (mag_v212_renderer_atomics_init()<0) return -1;
    original=g_lv2_syscalls.handlers[141];
    g_lv2_syscalls.handlers[141]=timer;
    std::fputs("[mag-v212-wws-fence] enabled snapshots=8 interval_us=1000000 minimum_wait_us=250000\n",stderr);
    return 1;
}
