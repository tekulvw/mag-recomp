#include "v212_renderer_atomics.h"
#include <atomic>
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#ifdef __APPLE__
#include <time.h>
#endif
#if __has_include("runtime/spu/spu_atomic_record.h")
#include "runtime/spu/spu_atomic_record.h"
#if PS3_SPU_ATOMIC_RECORD_VERSION == 1 && defined(PS3_SPU_ATOMIC_RECORD_HAS_CONFIGURE_EX) && PS3_SPU_ATOMIC_RECORD_HAS_CONFIGURE_EX == 1
#define MAG_RENDERER_ATOMIC_API 1
#include "runtime/platform/win32_compat.h"
#endif
#endif

extern "C" { extern uint8_t* vm_base; extern uint32_t ppu_vm_size; unsigned long long ps3_qpc_us(void); }
namespace {
struct ErrnoGuard { int saved=errno; ~ErrnoGuard(){errno=saved;} };
constexpr uint32_t word_ea=0x01768914;
constexpr uint32_t code_images[]={308268075,407581476};
std::atomic<bool> enabled{false},dumped{false};
#ifdef MAG_RENDERER_ATOMIC_API
struct RendererAtomicGuard { uint32_t address,length; uint64_t fnv64; };
#include "mag_v212_renderer_atomic_guards.h"
bool modules_match() {
    const uint64_t end=ppu_vm_size ? ppu_vm_size : UINT64_C(0x100000000);
    if (!vm_base) return false;
    static_assert(sizeof renderer_atomic_guards/sizeof *renderer_atomic_guards==3,"two producers and the qualified policy module");
    for (const auto& guard:renderer_atomic_guards) {
        if (!guard.address || guard.address>=end || guard.length>end-guard.address) return false;
        uint64_t hash=UINT64_C(14695981039346656037);
        for (uint32_t i=0;i<guard.length;++i)
            hash=(hash^reinterpret_cast<volatile const uint8_t*>(vm_base)[guard.address+i])*UINT64_C(1099511628211);
        if (hash!=guard.fnv64) return false;
    }
    return true;
}
bool selected(const ps3_spu_atomic_record_entry& record) {
    return record.code_image_id==code_images[0] || record.code_image_id==code_images[1];
}
bool policy(const ps3_spu_atomic_record_entry& record) {
    return record.code_image_id==0 && record.context_image_id==379826064 && (record.cmd&0xffffu)==0xb4u;
}
bool allowed(const ps3_spu_atomic_record_entry& record) {
    return record.word_ea==word_ea && record.line_ea==(word_ea&~127u) &&
        (selected(record) || (record.cmd&0xffffu)==0xb4u);
}
bool valid(const ps3_spu_atomic_record_snapshot_data& data) {
    if (data.version!=1 || data.configured!=1 || data.word_ea!=word_ea || data.code_image_count!=2 ||
            data.code_image_ids[0]!=code_images[0] || data.code_image_ids[1]!=code_images[1] || data.count>256)
        return false;
    uint64_t previous=0;
    for (uint32_t i=0;i<data.count;++i) {
        const auto& record=data.records[i];
        if (!record.sequence || record.sequence<=previous || record.sequence<data.first_sequence ||
                record.sequence>data.last_sequence || record.end_qpc_ns<record.begin_qpc_ns) return false;
        previous=record.sequence;
    }
    return true;
}
// Query only: no commit, page protection, bitmap mutation or pointer following
// outside the individually qualified numeric ranges. A concurrent unmap remains
// the usual read-only VirtualQuery race; unknown/unreadable regions decline.
bool mapped(uint64_t address,uint64_t count) {
    const uint64_t end=ppu_vm_size ? ppu_vm_size : UINT64_C(0x100000000);
    if (!vm_base || !address || address>=end || count>end-address) return false;
    const uintptr_t base=reinterpret_cast<uintptr_t>(vm_base);
    if (address>UINTPTR_MAX-base || count>UINTPTR_MAX-(base+address)) return false;
    uintptr_t cursor=base+uintptr_t(address),stop=cursor+uintptr_t(count);
    while(cursor<stop) {
        MEMORY_BASIC_INFORMATION info{};
        if (!VirtualQuery(reinterpret_cast<const void*>(cursor),&info,sizeof info) ||
                info.State!=MEM_COMMIT || (info.Protect&PAGE_GUARD)) return false;
        const auto protection=info.Protect&0xffu;
        if (protection!=PAGE_READONLY && protection!=PAGE_READWRITE && protection!=PAGE_WRITECOPY &&
                protection!=PAGE_EXECUTE_READ && protection!=PAGE_EXECUTE_READWRITE && protection!=PAGE_EXECUTE_WRITECOPY) return false;
        const uintptr_t region=reinterpret_cast<uintptr_t>(info.BaseAddress);
        if (region>cursor || !info.RegionSize || info.RegionSize>UINTPTR_MAX-region || region+info.RegionSize<=cursor) return false;
        cursor=region+info.RegionSize<stop ? region+info.RegionSize : stop;
    }
    return true;
}
uint8_t byte(uint32_t ea) {return reinterpret_cast<volatile const uint8_t*>(vm_base)[ea];}
uint16_t be16(uint32_t ea) {return uint16_t(byte(ea))<<8|byte(ea+1);}
uint32_t be32(uint32_t ea) {return uint32_t(be16(ea))<<16|be16(ea+2);}
struct QueueState {
    bool valid=false;
    uint32_t selector=0,array=0;
    uint16_t submitted=0,next=0;
};
QueueState queue_state(uint32_t shared) {
    QueueState state;
    if(!mapped(shared,0x80))return state;
    state.valid=true;state.selector=be32(shared+8);
    state.submitted=be16(shared+0x70);state.next=be16(shared+0x72);
    const unsigned index=uint16_t(state.selector);
    if(index<=3)state.array=be32(shared+0x30+4*index);
    return state;
}
void current_metadata(bool gate_admitted,uint32_t handle,uint32_t shared,uint32_t array,uint32_t selector) {
    const QueueState before=queue_state(shared);
    const uint64_t writer_field=uint64_t(handle)+0x20;
    const bool writer_valid=handle && writer_field<=UINT32_MAX && mapped(writer_field,4);
    const uint32_t writer_array=writer_valid?be32(uint32_t(writer_field)):0;
    const bool selection_valid=array && before.valid && before.selector==selector && before.array==array && uint16_t(selector)<=3;
    const unsigned count=selection_valid ? (before.submitted<32?before.submitted:32) : 0;
    std::fprintf(stderr,"[mag-v212-renderer-atomics] queue_before handle=0x%08X writer_valid=%u writer_array=0x%08X selected_array=0x%08X writer_matches_selected=%u submitted_before=%u next_before=%u selector_at_fence=0x%08X selector_before=0x%08X selection_valid=%u header_cap=32 header_count=%u truncated=%u current_racy=1\n",
        handle,unsigned(writer_valid),writer_array,array,unsigned(writer_valid&&writer_array==array),
        unsigned(before.submitted),unsigned(before.next),selector,before.selector,unsigned(selection_valid),count,unsigned(before.submitted>32));
    if(gate_admitted && mapped(word_ea-4,16))
        std::fprintf(stderr,"[mag-v212-renderer-atomics] descriptor_ea=0x01768910 words=%08X,%08X,%08X,%08X current_racy=1 historical_K=0\n",
            be32(word_ea-4),be32(word_ea),be32(word_ea+4),be32(word_ea+8));
    for(unsigned index=0;index<count;++index) {
        const uint64_t header=uint64_t(array)+8*index;
        if(!array || header>UINT32_MAX || !mapped(header,8))continue;
        const uint32_t h=uint32_t(header),word0=be32(h),word1=be32(h+4);
        const uint16_t type=uint16_t(word0),bytes=uint16_t(word0>>16)&0x1ffu;
        std::fprintf(stderr,"[mag-v212-renderer-atomics] prior_header_index=%u header_ea=0x%08X words=%08X,%08X type=%u encoded_bytes=%u current_racy=1 slot_reuse_possible=1\n",
            index,h,word0,word1,unsigned(type),unsigned(bytes));
        if(index>=3 || type!=1 || !word1 || (word1&15) || bytes>0x100 || !mapped(word1,0x2b0))continue;
        const uint32_t record=word1,builder=be32(record+0x288),userdata=be32(record+0x28c),self=be32(record+0x290);
        std::fprintf(stderr,"[mag-v212-renderer-atomics] prior_job_index=%u record_ea=0x%08X queued_words=%08X,%08X builder=0x%08X userdata_ea=0x%08X self_ea=0x%08X token=%u handle_ea=0x%08X current_racy=1 slot_reuse_possible=1\n",
            index,record,be32(record+0x280),be32(record+0x284),builder,userdata,self,unsigned(be16(record+0x2a0)),be32(record+0x2a4));
        if(builder!=0x176a430 || self!=record)continue;
        std::fprintf(stderr,"[mag-v212-renderer-atomics] prior_25_index=%u gather_words=%08X,%08X,%08X,%08X prefix_word=%08X current_racy=1 executed_bytes_proof=0\n",
            index,be32(record+0x100),be32(record+0x104),be32(record+0x108),be32(record+0x10c),be32(record+0x180));
        if(userdata>=record && uint64_t(userdata)+8<=uint64_t(record)+bytes && mapped(userdata,8))
            std::fprintf(stderr,"[mag-v212-renderer-atomics] prior_userdata_index=%u userdata_words=%08X,%08X current_racy=1 historical_K=0\n",index,be32(userdata),be32(userdata+4));
    }
    const QueueState after=queue_state(shared);
    const bool changed=!before.valid || !after.valid || selector!=before.selector || before.selector!=after.selector ||
        before.array!=after.array || before.submitted!=after.submitted || before.next!=after.next;
    std::fprintf(stderr,"[mag-v212-renderer-atomics] queue_after valid=%u submitted_after=%u next_after=%u selector_after=0x%08X selected_array_after=0x%08X queue_changed=%u current_racy=1 unchanged_is_not_atomic_proof=1\n",
        unsigned(after.valid),unsigned(after.submitted),unsigned(after.next),after.selector,after.array,unsigned(changed));
}
const ps3_spu_atomic_record_entry* prior_get(const ps3_spu_atomic_record_snapshot_data& data,uint32_t i) {
    const auto& put=data.records[i];
    if (!selected(put) || (put.cmd&0xffffu)!=0xb4u) return nullptr;
    while (i) {
        const auto& get=data.records[--i];
        if (allowed(get) && (get.cmd&0xffffu)==0xd0u && get.context==put.context &&
                get.spu_id==put.spu_id && get.code_image_id==put.code_image_id && get.line_ea==put.line_ea &&
                get.lsa==put.lsa && get.word_ea==put.word_ea && get.end_qpc_ns<=put.begin_qpc_ns) return &get;
    }
    return nullptr;
}
#endif
}
bool mag_v212_renderer_atomics_requested() {
    const char* value=std::getenv("MAG_V212_RENDERER_PRODUCER_ATOMICS");
    return value && !std::strcmp(value,"1");
}
int mag_v212_renderer_atomics_init() {
    ErrnoGuard saved;
    if (!mag_v212_renderer_atomics_requested()) return 0;
#ifdef MAG_RENDERER_ATOMIC_API
    if (enabled.load(std::memory_order_acquire)) return 1;
    if (!modules_match() || ps3_spu_atomic_record_configure_ex(word_ea,code_images,2,PS3_SPU_ATOMIC_RECORD_INCLUDE_OTHER_PUT_WORD_CHANGES)!=0) {
        std::fputs("[mag-v212-renderer-atomics] rejected module guards or recorder configuration\n",stderr);
        return -1;
    }
    enabled.store(true,std::memory_order_release);
    std::fputs("[mag-v212-renderer-atomics] enabled word=0x01768914 configure_ex=1 other_changed_put=1 retained_capacity=256 dump_once_at_fence=1 runtime_accepted=0\n",stderr);
    return 1;
#else
    std::fputs("[mag-v212-renderer-atomics] rejected missing supported recorder API\n",stderr);
    return -1;
#endif
}
void mag_v212_renderer_atomics_dump(uint64_t qpc_us,uint32_t job,uint16_t token,uint32_t handle,uint32_t shared,bool gate_admitted,uint32_t selected_array,uint32_t selector_word) {
    ErrnoGuard saved;
    if (!gate_admitted || !enabled.load(std::memory_order_acquire)) return;
    bool expected=false;
    if (!dumped.compare_exchange_strong(expected,true,std::memory_order_acq_rel)) return;
#ifdef MAG_RENDERER_ATOMIC_API
    static ps3_spu_atomic_record_snapshot_data data{};
    if (ps3_spu_atomic_record_snapshot(&data)!=0 || !valid(data)) {
        std::fputs("[mag-v212-renderer-atomics] rejected snapshot metadata; no records emitted\n",stderr);
        return;
    }
#ifdef __APPLE__
    // SDK spu_host_ns uses RAW on Darwin; fence QPC is a separate clock.
    // A bounded bracket permits approximate origin correlation, not direct
    // subtraction or a claim of an atomic snapshot across either clock.
    const uint64_t qpc_before=ps3_qpc_us();
    const uint64_t record_clock_now=clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW);
    const uint64_t qpc_after=ps3_qpc_us();
    std::fprintf(stderr,"[mag-v212-renderer-atomics] record_clock=CLOCK_MONOTONIC_RAW fence_clock=ps3_qpc_us qpc_before_us=%llu record_clock_now_ns=%llu qpc_after_us=%llu direct_clock_subtraction_valid=0\n",
        (unsigned long long)qpc_before,(unsigned long long)record_clock_now,(unsigned long long)qpc_after);
#elif defined(_WIN32)
    std::fputs("[mag-v212-renderer-atomics] record_clock=QueryPerformanceCounter_normalized_ns fence_clock=ps3_qpc_us calibration_bracket=0\n",stderr);
#else
    std::fputs("[mag-v212-renderer-atomics] record_clock=CLOCK_MONOTONIC_ns fence_clock=ps3_qpc_us calibration_bracket=0\n",stderr);
#endif
    current_metadata(gate_admitted,handle,shared,selected_array,selector_word);
    unsigned filtered=0;
    for (uint32_t i=0;i<data.count;++i) if (!allowed(data.records[i])) ++filtered;
    std::fprintf(stderr,"[mag-v212-renderer-atomics] retained_window first_sequence=%llu last_sequence=%llu published=%llu dropped=%llu overwritten=%llu skipped=%u copied=%u filtered=%u first_ever_history=0 qpc_trigger_us=%llu fence_job=0x%08X fence_token=%u shared=0x%08X runtime_accepted=0\n",
        (unsigned long long)data.first_sequence,(unsigned long long)data.last_sequence,
        (unsigned long long)data.published,(unsigned long long)data.dropped,(unsigned long long)data.overwritten,
        data.skipped,data.count,filtered,(unsigned long long)qpc_us,job,unsigned(token),shared);
    for (uint32_t i=0;i<data.count;++i) {
        const auto& record=data.records[i];
        if (!allowed(record)) continue;
        const uint32_t cmd=record.cmd&0xffffu;
        const char* role=cmd==0xd0u ? "returned_ls" :
            ((cmd==0xb4u || cmd==0xb0u || cmd==0xb8u) ? "proposed_ls" : "raw");
        const auto* get=prior_get(data,i);
        const char* qualification=selected(record)?"selected_producer":policy(record)?"policy_context":"raw_unqualified";
        std::fprintf(stderr,"[mag-v212-renderer-atomics] record_seq=%llu qualification=%s begin_qpc_ns=%llu end_qpc_ns=%llu context=0x%llX cmd=0x%08X line=0x%08X lsa=0x%08X word_ea=0x%08X value_role=%s word_value=0x%08X atomic_status=0x%08X spu=%u context_image=%u resident_code=%u context_pc=0x%08X r0_link=0x%08X wid_raw=%u gpr3=0x%08X gpr4=0x%08X gpr6=0x%08X gpr7=0x%08X gpr8=0x%08X gpr9=0x%08X gpr13=0x%08X gpr80=0x%08X prior_get_sequence=%llu delta_u32_mod=0x%08X delta_hi16_mod=%u delta_is_proposal=%u pair_candidate=%u\n",
            (unsigned long long)record.sequence,qualification,(unsigned long long)record.begin_qpc_ns,
            (unsigned long long)record.end_qpc_ns,(unsigned long long)record.context,
            record.cmd,record.line_ea,record.lsa,record.word_ea,role,record.word_value,record.atomic_status,
            record.spu_id,record.context_image_id,record.code_image_id,record.ctx_pc,record.r0_link,record.wid,
            record.gpr3,record.gpr4,record.gpr6,record.gpr7,record.gpr8,record.gpr9,record.gpr13,record.gpr80,
            (unsigned long long)(get ? get->sequence : 0),get ? record.word_value-get->word_value : 0,
            get ? unsigned(uint16_t((record.word_value>>16)-(get->word_value>>16))) : 0,
            unsigned(get!=nullptr),unsigned(get!=nullptr));
    }
    std::fflush(stderr);
#else
    (void)qpc_us;(void)job;(void)token;(void)shared;(void)gate_admitted;(void)selected_array;(void)handle;(void)selector_word;
#endif
}
