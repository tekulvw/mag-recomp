#include "v212_engine_hooks.h"
#include "retail_network_policy.h"
#include "ppu_recomp.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <atomic>

extern "C" {
extern uint8_t* vm_base;
extern uint32_t ppu_vm_size;
void ppu_register_function(uint64_t, void (*)(ppu_context*));
}
void func_00449F88(ppu_context*);
void func_00109FA8(ppu_context*);
void func_00156CB4(ppu_context*);
void func_00C26AB0(ppu_context*);
void func_0015D800(ppu_context*);
void func_0015E0FC(ppu_context*);

namespace {
[[noreturn]] void reject(const char* reason) {
    std::fprintf(stderr, "[mag-v212-engine-net] rejected: %s\n", reason);
    std::fflush(stderr);
    std::_Exit(89);
}
void range(uint64_t address, uint64_t length) {
    const uint64_t end = ppu_vm_size ? ppu_vm_size : UINT64_C(0x100000000);
    if (!vm_base || !address || address >= end || length > end-address)
        reject("guest range outside known VM bounds");
}
unsigned config() {
    range(0x163c178, 4);
    const uint64_t root = vm_read32(0x163c178);
    if (!root) reject("missing engine configuration");
    range(root, 0x28+0xde);
    return static_cast<unsigned>(root)+0x28;
}
bool readable(uint64_t address, uint64_t length) {
    const uint64_t end = ppu_vm_size ? ppu_vm_size : UINT64_C(0x100000000);
    return vm_base && address && address < end && length <= end-address;
}
bool trace_enabled() { return std::getenv("MAG_TRACE_NETWORK") != nullptr; }
std::atomic<unsigned> settings_count{0}, ticket_count{0}, connect_count{0}, maps_count{0}, np_count{0};
unsigned trace_ordinal(std::atomic<unsigned>& count, const char* kind) {
    if (!trace_enabled()) return 0;
    unsigned previous=count.load(std::memory_order_relaxed);
    do {
        if (previous>=65) return 0;
    } while (!count.compare_exchange_weak(previous,previous+1,std::memory_order_relaxed));
    const unsigned ordinal=previous+1;
    if (ordinal == 65)
        std::fprintf(stderr, "[mag-v212-engine-net] %s trace suppressed after 64 calls\n", kind);
    return ordinal <= 64 ? ordinal : 0;
}
struct StringMetadata { unsigned length=0, capacity=0; uint64_t hash=0; bool valid=false; };
StringMetadata string_metadata(unsigned object) {
    StringMetadata result;
    if (!readable(object,32)) return result;
    result.length=vm_read32(object+0x18); result.capacity=vm_read32(object+0x1c);
    if (result.length>255 || result.length>result.capacity) return result;
    const uint64_t data=result.capacity>15 ? vm_read32(object+8) : object+8;
    if (!readable(data,uint64_t(result.length)+1) || vm_read8(data+result.length)) return result;
    result.hash=UINT64_C(14695981039346656037);
    for (unsigned i=0;i<result.length;++i) {
        result.hash^=vm_read8(data+i); result.hash*=UINT64_C(1099511628211);
    }
    result.valid=true; return result;
}
StringMetadata host_metadata(uint64_t address) {
    StringMetadata result;
    result.hash=UINT64_C(14695981039346656037);
    for (unsigned i=0;i<256;++i) {
        if (!readable(address+i,1)) return result;
        const auto byte=vm_read8(address+i);
        if (!byte) { result.length=i; result.valid=true; return result; }
        result.hash^=byte; result.hash*=UINT64_C(1099511628211);
    }
    return result;
}
void trace_config(unsigned cfg) {
    const auto peer=string_metadata(cfg), name=string_metadata(cfg+0x4c);
    const char* selected=std::getenv("MAG_LOCAL_ACCOUNT_NAME");
    bool matches=selected && name.valid && name.capacity==15 && name.length==std::strlen(selected);
    if (matches) for (unsigned i=0;i<=name.length;++i)
        matches &= vm_read8(cfg+0x54+i)==static_cast<unsigned char>(selected[i]);
    std::fprintf(stderr, " cfg=0x%08X raw_ac=%u raw_dc=%u ticket=%u test_client=%u local_dme=%u "
        "random_name=%u name_valid=%u name_length=%u name_capacity=%u selected_match=%u "
        "maps_valid=%u maps_length=%u maps_capacity=%u maps_hash=0x%016llX maps_tcp=%u maps_udp=%u",
        cfg,vm_read8(cfg+0xac),vm_read8(cfg+0xdc),vm_read8(cfg+0xd5),vm_read8(cfg+0xae),
        vm_read8(cfg+0xd4),vm_read8(cfg+0xdd),name.valid?1u:0u,name.length,name.capacity,matches?1u:0u,
        peer.valid?1u:0u,peer.length,peer.capacity,static_cast<unsigned long long>(peer.hash),
        vm_read32(cfg+0x20),vm_read32(cfg+0x24));
}
void ticket(ppu_context* ctx) {
    if (!ctx) reject("missing PPU context");
    const auto ordinal=trace_ordinal(ticket_count,"ticket");
    if (ordinal) {
        std::fprintf(stderr,"[mag-v212-engine-net] ticket entry ordinal=%u client=0x%08llX caller_lr=0x%08llX",
            ordinal,static_cast<unsigned long long>(ctx->gpr[3]),static_cast<unsigned long long>(ctx->lr));
        trace_config(config()); std::fputc('\n',stderr);
    }
    func_00C26AB0(ctx);
    if (ordinal) std::fprintf(stderr,"[mag-v212-engine-net] ticket result ordinal=%u result=%llu\n",
        ordinal,static_cast<unsigned long long>(ctx->gpr[3]));
}
void tick(ppu_context* ctx, std::atomic<unsigned>& count, const char* kind,
          void (*original)(ppu_context*)) {
    if (!ctx) reject("missing PPU context");
    const auto ordinal=trace_ordinal(count,kind);
    const uint64_t state=ctx->gpr[3];
    if (ordinal) {
        std::fprintf(stderr,"[mag-v212-engine-net] %s entry ordinal=%u state=0x%08llX caller_lr=0x%08llX",
            kind,ordinal,static_cast<unsigned long long>(state),static_cast<unsigned long long>(ctx->lr));
        if (readable(state,0x1c)) std::fprintf(stderr," state_0c=%u state_18=%u",vm_read32(state+0xc),vm_read32(state+0x18));
        // Both qualified state entries select this singleton through their
        // original TOC. Observe its readiness without calling an extra getter.
        if (readable(0x15ed3a4,4)) {
            const uint64_t singleton=vm_read32(0x15ed3a4);
            if (readable(singleton,0x6a)) std::fprintf(stderr," np_interface=0x%08llX np_ready_65=%u np_pending_64=%u",
                static_cast<unsigned long long>(singleton+4),vm_read8(singleton+4+0x65),vm_read8(singleton+4+0x64));
        }
        trace_config(config()); std::fputc('\n',stderr);
    }
    original(ctx);
    if (ordinal) {
        std::fprintf(stderr,"[mag-v212-engine-net] %s result ordinal=%u result=0x%08llX",kind,ordinal,
            static_cast<unsigned long long>(ctx->gpr[3]));
        if (readable(state,0x1c)) std::fprintf(stderr," state_0c=%u state_18=%u",vm_read32(state+0xc),vm_read32(state+0x18));
        std::fputc('\n',stderr);
    }
}
void maps_tick(ppu_context* ctx) { tick(ctx,maps_count,"maps_tick",func_0015D800); }
void np_tick(ppu_context* ctx) { tick(ctx,np_count,"np_tick",func_0015E0FC); }
void supply_account(ppu_context* ctx, unsigned cfg, uint64_t caller_lr) {
    const char* selected = std::getenv("MAG_LOCAL_ACCOUNT_NAME");
    if (!selected) return;
    if (!ctx || !mag_local_account_name_valid(selected))
        reject("invalid selected local account name");
    const unsigned length = static_cast<unsigned>(std::strlen(selected));
    const unsigned name = cfg+0x4c;
    bool matches = true;
    for (unsigned i=0; i<=length; ++i)
        matches &= vm_read8(name+8+i) == static_cast<unsigned char>(selected[i]);
    const unsigned getter = vm_read32(0x1093bc);
    const unsigned tickets = vm_read8(cfg+0xd5), locked = vm_read8(cfg+0xdd);
    const unsigned guest_length = vm_read32(name+0x18), capacity = vm_read32(name+0x1c);
    const int action = mag_local_account_policy(true, getter, tickets, locked,
        guest_length, capacity, length, matches);
    if (action < 0) {
        // Diagnostic metadata only: retain the exact rejecting inputs without
        // printing either identity or changing the conservative account policy.
        std::fprintf(stderr, "[mag-v212-engine-net] account policy rejected cfg=0x%08X "
            "length=%u capacity=%u selected_length=%u locked=%u ticket=%u matches=%u "
            "getter=0x%08X caller_lr=0x%08llX\n", cfg, guest_length, capacity, length,
            locked, tickets, matches ? 1u : 0u, getter,
            static_cast<unsigned long long>(caller_lr));
        reject("local account conflicts with guest configuration");
    }
    if (!action) return;
    if (ctx->gpr[1] < 0x2b0) reject("invalid private guest call frame");
    ppu_context call = *ctx;
    call.gpr[1] = (ctx->gpr[1]-0x200)&~uint64_t(15);
    // The original setter itself opens a further 0xb0-byte frame.
    range(call.gpr[1]-0xb0, 0x2b0);
    const unsigned source = static_cast<unsigned>(call.gpr[1])+0x80;
    for (unsigned i=0; i<32; ++i) vm_write8(source+i, vm_read8(name+i));
    for (unsigned i=0; i<=length; ++i)
        vm_write8(source+8+i, static_cast<unsigned char>(selected[i]));
    vm_write32(source+0x18, length);
    call.gpr[3] = cfg;
    call.gpr[4] = source;
    // Reader TOC is 0x15fc994. The setter's original cross-TOC thunk
    // 0xb83074 selects 0x15eca10 before branching to 0x109fa8.
    call.gpr[2] = 0x15eca10;
    func_00109FA8(&call);
    matches = vm_read32(name+0x18) == length;
    for (unsigned i=0; i<=length; ++i)
        matches &= vm_read8(name+8+i) == static_cast<unsigned char>(selected[i]);
    if (!matches) reject("original account setter did not retain selected identity");
    std::fprintf(stderr, "[mag-v212-engine-net] original setter supplied selected local identity\n");
}
void settings(ppu_context* ctx) {
    if (!ctx) reject("missing PPU context");
    // Settings dispatch can run repeatedly while the original parser is still
    // applying other tables, including MAGCharacterData.PlayerName. Observe
    // this reader; identity policy belongs at actual connection consumption.
    func_00449F88(ctx);
    if (ctx->gpr[3]) {
        const unsigned cfg = config();
        const auto ordinal=trace_ordinal(settings_count,"settings");
        if (ordinal) {
            std::fprintf(stderr,"[mag-v212-engine-net] settings trace ordinal=%u handled=%u caller_lr=0x%08llX",
                ordinal,static_cast<unsigned>(ctx->gpr[3]),static_cast<unsigned long long>(ctx->lr));
            trace_config(cfg); std::fputc('\n',stderr);
        }
    }
}
void connect(ppu_context* ctx) {
    if (!ctx) reject("missing PPU context");
    const auto ordinal=trace_ordinal(connect_count,"connect");
    if (ordinal) {
        const auto host=host_metadata(ctx->gpr[4]);
        std::fprintf(stderr,"[mag-v212-engine-net] connect entry ordinal=%u client=0x%08llX host=0x%08llX port=%llu caller_lr=0x%08llX",
            ordinal,static_cast<unsigned long long>(ctx->gpr[3]),static_cast<unsigned long long>(ctx->gpr[4]),
            static_cast<unsigned long long>(ctx->gpr[5]),static_cast<unsigned long long>(ctx->lr));
        std::fprintf(stderr," host_valid=%u host_length=%u host_hash=0x%016llX",
            host.valid,host.length,static_cast<unsigned long long>(host.hash));
        trace_config(config());
        if (readable(ctx->gpr[3]+0x2289,1))
            std::fprintf(stderr," effective_ticket=%u",vm_read8(ctx->gpr[3]+0x2289));
        std::fputc('\n',stderr);
    }
    if (std::getenv("MAG_LOCAL_NO_TICKET")) {
        const unsigned cfg = config();
        if (vm_read8(cfg+0xd5)) reject("configured UseNPTicket is not false");
        supply_account(ctx, cfg, ctx->lr);
    }
    // r3=original client, r4=host, r5=port. The original routine owns transport,
    // authentication and return value; the private setter uses a copied context.
    func_00156CB4(ctx);
    if (ordinal) std::fprintf(stderr,"[mag-v212-engine-net] connect result ordinal=%u result=0x%08llX\n",
        ordinal,static_cast<unsigned long long>(ctx->gpr[3]));
}
}

extern "C" void mag_v212_engine_register() {
    const char* local = std::getenv("MAG_LOCAL_NO_TICKET");
    if (local && std::strcmp(local, "1")) reject("local no-ticket selection must be explicit");
    if (local && std::getenv("PS3RECOMP_NP_TICKET_FILE"))
        reject("local no-ticket and NP ticket file select different profiles");
    if (std::getenv("MAG_LOCAL_ACCOUNT_NAME") && !local)
        reject("local account requires explicit no-ticket profile");
    if (!local && !std::getenv("MAG_TRACE_NETWORK")) return;
    constexpr unsigned guards[] = {0x449f88u, 0x1093bcu, 0x109fa8u,
        0x109fb8u, 0x109410u, 0x152660u, 0xc26ab0u, 0x15b9fa8u, 0x15b9facu,
        0x156cb4u, 0x15a1e68u, 0x15a1e6cu, 0x153ea48u};
    for (unsigned address : guards) range(address, 4);
    if (vm_read32(0x449f88) != 0x81221780 ||
        vm_read32(0x1093bc) != 0x3863004c ||
        vm_read32(0x109fa8) != 0xf821ff51 ||
        vm_read32(0x109fb8) != 0x880300dd ||
        vm_read32(0x109410) != 0x886300d5 ||
        vm_read32(0x152660) != 0x987f2289 ||
        vm_read32(0xc26ab0) != 0x88632289 ||
        vm_read32(0x15b9fa8) != 0x449f88 ||
        vm_read32(0x15b9fac) != 0x15fc994 ||
        vm_read32(0x156cb4) != 0xf821fe11 ||
        vm_read32(0x15a1e68) != 0x156cb4 ||
        vm_read32(0x15a1e6c) != 0x15eca10 ||
        vm_read32(0x153ea48) != 0x15a1e68)
        reject("2.12 engine instruction or callback identity mismatch");
    if (trace_enabled()) {
        constexpr unsigned trace_guards[]={0xc26ab4,0x15a1ce8,0x15a1cec,0x153e998,0x153ea38,0x153ebb8};
        for (unsigned address:trace_guards) range(address,4);
        if (vm_read32(0xc26ab4)!=0x4e800020 || vm_read32(0x15a1ce8)!=0xc26ab0 ||
            vm_read32(0x15a1cec)!=0x15eca10 || vm_read32(0x153e998)!=0x15a1ce8 ||
            vm_read32(0x153ea38)!=0x15a1ce8 || vm_read32(0x153ebb8)!=0x15a1ce8)
            reject("2.12 engine ticket diagnostic dispatch identity mismatch");
        constexpr unsigned tick_guards[]={0x15d800,0x15e0fc,0x15a2178,0x15a217c,
            0x15a2190,0x15a2194,0x153ed9c,0x153ee1c,0x15ed3a4,0x109438,0x109440};
        for (unsigned address:tick_guards) range(address,4);
        if (vm_read32(0x15d800)!=0xf821ff51 || vm_read32(0x15e0fc)!=0x80c209b8 ||
            vm_read32(0x15a2178)!=0x15d800 || vm_read32(0x15a217c)!=0x15eca10 ||
            vm_read32(0x15a2190)!=0x15e0fc || vm_read32(0x15a2194)!=0x15eca10 ||
            vm_read32(0x15ed3a4)!=0x1772d80 || vm_read32(0x153ed9c)!=0x15a2178 || vm_read32(0x153ee1c)!=0x15a2190 ||
            vm_read32(0x109438)!=0x90830020 ||
            vm_read32(0x109440)!=0x90830024)
            reject("2.12 engine state diagnostic dispatch identity mismatch");
        ppu_register_function(0xc26ab0,ticket);
        ppu_register_function(0x15d800,maps_tick);
        ppu_register_function(0x15e0fc,np_tick);
    }
    ppu_register_function(0x449f88, settings);
    ppu_register_function(0x156cb4, connect);
}
