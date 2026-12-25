/* Synthetic check of the native Edge geometry engine shim against a stand-in runtime: a fake
 * job manager behind spu_native_service_call and a fake MFC behind spu_wrch/spu_rdch. It checks
 * the integration contract: identity, service calls and their order, refusal leaving the entry
 * state, ring update before data, data before hole, each hole line's first word last, and the
 * hand-back registers. Run with MAG_NATIVE_EDGEGEOM=1 (and without it, argv[1] = "disabled"). */
#include "mag_extension.h"
#include "native_edgegeom_cases.h"
#include "spu_context.h"
#include "spu_coherency.h"
#include "spu_interp.h"
#include "spurs_native_pm.h"   /* the runtime's, or tests/fixtures/native_pm_stub's */

#include <algorithm>
#include <atomic>
#include <chrono>
#include <latch>
#include <thread>
#include <cstdio>
#include <cstdlib>
#include <map>
#include <mutex>
#include <string>

static std::atomic<int> failures{0};
#define CHECK(cond)                                                                     \
    do {                                                                                \
        if (!(cond)) { std::printf("FAIL %s:%d %s\n", __FILE__, __LINE__, #cond); ++failures; } \
    } while (0)

/* ---- stand-in runtime ---------------------------------------------------------------- */
static thread_local std::map<uint32_t, uint8_t> guest;
struct Transfer {
    uint32_t cmd, ea, size;
    bool operator==(const Transfer&) const = default;
};
static thread_local std::vector<Transfer> transfers;
static thread_local std::vector<std::string> services;
static thread_local unsigned lose_reservations;
/* Each worker models its own SPU's disjoint ring, label and command hole.
 * Synchronize the second probes to require both workers to enter the wait. */
static thread_local unsigned refreshes, free_on_refresh, previous_lsa;
#ifdef MAG_EDGEGEOM_BENCH
static thread_local void (*sample_label)(uint32_t);
static thread_local std::chrono::steady_clock::time_point placed;
#endif
thread_local uint64_t mag_edgegeom_test_ns;
static thread_local std::string scenario;
static thread_local bool loading;
static thread_local std::vector<uint64_t> parks;
void mag_edgegeom_test_park(uint64_t ns, bool pending) {
    if (scenario == "policy") parks.push_back(pending ? 0 : ns);
}

/* Publish the actual watch mutex just before wait_for. Taking it after
 * the latch proves the worker released it into the wait. Only the store
 * cases extend the fallback so slow scheduling cannot look like a wake. */
struct ParkProbe {
    std::latch first{1}, second{1};
    std::mutex* mutex = nullptr;
    bool active = false, stopping = false;
    unsigned entries = 0, timeouts = 0;

    std::unique_lock<std::mutex> parked(unsigned entry = 1) {
        (entry == 1 ? first : second).wait();
        for (;;) {
            std::unique_lock lock(*mutex);
            if (active) return lock;
            // The ordinary 1 ms timeout may have won the race. Try the next park.
            lock.unlock();
            std::this_thread::yield();
        }
    }
};
static thread_local ParkProbe* probe;
void mag_edgegeom_test_before_park(std::mutex& mutex, uint64_t& ns) {
    if (!probe) return;
    CHECK(ns == 1'000'000 && !mag_edgegeom_test_ns);
    if (!probe->stopping) ns = 30'000'000'000ull;
    probe->active = true;
    if (++probe->entries == 1) {
        probe->mutex = &mutex;
        probe->first.count_down();
    } else if (probe->entries == 2) probe->second.count_down();
}
void mag_edgegeom_test_after_park(bool notified) {
    if (!probe) return;
    probe->active = false;
    if (!notified) ++probe->timeouts;
}

static void notify_line(uint32_t ea) {
    spu_lockline_lock();
    spu_coh_notify_write(ea);
    spu_lockline_unlock();
}
extern "C" int mag_session_loading() { return loading; }
static std::latch contenders(4);
constexpr uint32_t kTable = 0x10000000u;
static thread_local unsigned delay_ms;
static thread_local uint32_t release_cursor;
static thread_local std::chrono::steady_clock::time_point release_time;
static thread_local std::latch* waiting;
/* A single-line command hole gates the FIFO's write to the other SPU's label.
 * Only the fenced store replacing B's jump-to-self can release A. */
constexpr uint32_t kHoleB = 0x70000100u, kLabelA = 0xB00005F0u;
static thread_local std::atomic<bool>* hole_b_published;
static bool link_check = true;
static bool nested_in_finish;
static std::vector<uint8_t> next_inputs;   /* buffer 1 as the job manager loads it for the next job */
static int nested_handled;
static thread_local uint32_t buffer1_start, buffer1_len, buffer3_start, buffer3_len;
constexpr uint32_t kGet = 0x100, kFinish = 0x200, kRelease = 0x300, kContext = 0x1330, kUserdata = 0xC40;

static uint8_t peek(uint32_t ea) { const auto it = guest.find(ea); return it == guest.end() ? 0 : it->second; }
/* As the runtime records a verified streamed region: the streamed-job lift (tools/wws_job_lift.py,
 * or tools/v212_spu_prepare.py on retail 2.12) registers the lifted code's span (code end minus
 * the load base), not the module image size, and a load leaves it pending until the dispatcher's
 * resolver compares the code. Each target has its own module (built with -DMAG_RETAIL_V212=1 for
 * retail 2.12); the other target's module and entry are never this build's job. */
#if defined(MAG_RETAIL_V212)
constexpr uint32_t kJobEntry = 0x15370, kModuleAddress = 0x013C1880, kCodeSpan = 0x11624;
constexpr uint32_t kOtherEntry = 0x15898, kOtherModuleAddress = 0x01963A00;
#else
constexpr uint32_t kJobEntry = 0x15898, kModuleAddress = 0x01963A00, kCodeSpan = 0x12A40;
constexpr uint32_t kOtherEntry = 0x15370, kOtherModuleAddress = 0x013C1880;
#endif
static int residency_state = 1;            /* pending */
static bool code_matches = true;
static thread_local unsigned lookups;
static void lifted_entry(spu_context*) {}

static uint32_t guest32(uint32_t ea) { uint32_t v = 0; for (int i = 0; i < 4; ++i) v = v << 8 | peek(ea + i); return v; }
static void guest_put32(uint32_t ea, uint32_t v) { for (int i = 0; i < 4; ++i) guest[ea + i] = uint8_t(v >> (24 - 8 * i)); }

#if defined(__clang__)
#pragma clang diagnostic ignored "-Wreturn-type-c-linkage"
#endif
extern "C" {
void edge_test_vm_init();
void edge_test_vm_free();
uint32_t edge_test_read32(uint32_t);
void edge_test_write32(uint32_t, uint32_t);

void spu_ch_wake(spu_context*) { std::abort(); }  // no guest reservation holders
void spu_wrch(spu_context* c, uint32_t ch, u128 v) {
    const uint32_t x = v._u32[0];
    switch (ch) {
    case MFC_LSA: c->mfc_lsa = x; break;
    case MFC_EAH: c->mfc_eah = x; break;
    case MFC_EAL: c->mfc_eal = x; break;
    case MFC_Size: c->mfc_size = x; break;
    case MFC_TagID: c->mfc_tag = x; break;
    case MFC_Cmd: {
        const uint32_t lsa = c->mfc_lsa, ea = c->mfc_eal, size = c->mfc_size;
        if (c->mfc_tag != 31) { std::printf("FAIL tag %u\n", c->mfc_tag); ++failures; }
        const bool ok_size = size == 1 || size == 2 || size == 4 || size == 8 || (size % 16 == 0 && size <= 16384);
        if (!ok_size || (lsa & 15) != (ea & 15)) { std::printf("FAIL dma shape lsa=%x ea=%x size=%u\n", lsa, ea, size); ++failures; }
        transfers.push_back({x, ea, size});
        if (x == MFC_GET_CMD || x == MFC_GETLLAR_CMD) {
            if (x == MFC_GET_CMD && ea >= 0xB0000000u && ea < 0xC0000000u) {
                CHECK(c->int_enable && size == 4 && !services.empty() && services.back() == "get3");
                if (previous_lsa) CHECK(lsa != previous_lsa);  // avoid the SDK repeat watchdog
                previous_lsa = lsa;
                if (!scenario.empty()) {
                    const unsigned t = refreshes;
                    if (scenario == "policy") {
                        // Neighbour writes coalesce before park. Move to a new
                        // label line, then write the old line after removal.
                        if (t == 1) { notify_line(ea + 16); notify_line(ea); }
                        if (t == 2) {
                            guest_put32(kTable + 3 * 128 + 20, ea + 128);
                            guest_put32(ea + 128, 0xCF000080u);
                        }
                        if (t == 4) notify_line(ea - 128);
                        if (t == 5) notify_line(ea);
                        if (t) mag_edgegeom_test_ns += 100'000;
                    } else if (t) mag_edgegeom_test_ns += (scenario == "gap" && t == 1 ? 60 : 1) * 1'000'000'000ull;
                    if ((scenario == "move" || scenario == "back") && t == 29) guest_put32(ea, 0xCF000000u);
                    if (scenario == "back" && t == 58) guest_put32(ea, 0xCF000080u);  // still full
                    const bool suspended = t >= 30 && t < 90;
                    loading = scenario == "load" && suspended;
                    if (scenario != "pause" || !suspended) {
                        if (auto poll = mag_extension()->frame_poll) poll();
                    }
                    if ((scenario == "host" || scenario == "host-fit") && t == 30) mag_extension()->stop();
                    if (scenario == "race" && t == 30) contenders.arrive_and_wait();
                } else if (mag_edgegeom_test_ns && refreshes) mag_edgegeom_test_ns += 1'000'000;
#ifdef MAG_EDGEGEOM_BENCH
                if (sample_label) sample_label(ea);
#endif
                if (probe && !probe->stopping) guest_put32(ea, edge_test_read32(ea));
                ++refreshes;
                if (waiting && refreshes == 2) waiting->arrive_and_wait();
                if (delay_ms) {
                    const auto now = std::chrono::steady_clock::now();
                    if (refreshes == 2) release_time = now + std::chrono::milliseconds(delay_ms);
                    if (refreshes >= 2 && now >= release_time) free_on_refresh = refreshes;
                }
                if (hole_b_published && ea == kLabelA) {
                    if (hole_b_published->load(std::memory_order_acquire)) guest_put32(ea, 0xCF00F000u);
                } else if (refreshes == free_on_refresh) guest_put32(ea, release_cursor);
            }
            for (uint32_t i = 0; i < size; ++i) c->ls[lsa + i] = peek(ea + i);
            if (x == MFC_GETLLAR_CMD) { c->resv_ea = ea; c->resv_valid = 1; c->atomic_stat = 4; }
        } else if (x == MFC_PUTLLC_CMD) {
            if (lose_reservations) { --lose_reservations; c->resv_valid = 0; }
            if (c->resv_valid && c->resv_ea == ea) {
                for (uint32_t i = 0; i < size; ++i) guest[ea + i] = c->ls[lsa + i];
#ifdef MAG_EDGEGEOM_BENCH
                if (sample_label) placed = std::chrono::steady_clock::now();
#endif
                c->atomic_stat = 0;
            } else c->atomic_stat = 1;
            c->resv_valid = 0;
        } else {
            for (uint32_t i = 0; i < size; ++i) guest[ea + i] = c->ls[lsa + i];
            if (hole_b_published && x == MFC_PUTF_CMD && ea == kHoleB) {
                CHECK(size == 4 && guest32(kHoleB) == 0x00041710u);
                CHECK(guest32(kHoleB + 22 * 4) == 0xCF000180u);
                hole_b_published->store(true, std::memory_order_release);
            }
        }
        break;
    }
    default: break;
    }
}
u128 spu_rdch(spu_context* c, uint32_t ch) {
    if (ch == MFC_RdAtomicStat) return spu_make_preferred_u32(c->atomic_stat);
    if (ch == MFC_RdTagStat) return spu_make_preferred_u32(1u << 31);
    return spu_make_preferred_u32(0);
}
SPU_THREAD_LOCAL void (*g_spu_trampoline_fn)(spu_context*);
/* The stand-in job manager: one service per entry, run when the dispatcher reaches it. */
static void job_manager(spu_context* c, uint32_t entry) {
    if (c->int_enable) { std::printf("FAIL service with interrupts enabled\n"); ++failures; }
    if ((c->gpr[1]._u32[0] & 15) || c->gpr[1]._u32[0] > 0x3F990 - 512) { std::printf("FAIL stack\n"); ++failures; }
    if (c->host_depth < 2) { std::printf("FAIL service without a nested host frame\n"); ++failures; }
    for (int r = 5; r < 80; ++r) c->gpr[r] = spu_make_preferred_u32(0xDEAD0000u + r);   /* volatile clobber */
    if (entry == kGet) {
        const uint32_t buffer = c->gpr[4]._u32[0];
        services.push_back("get" + std::to_string(buffer));
        u128 d{};
        d._u32[0] = buffer << 24;
        if (buffer == 1) { d._u32[1] = (buffer1_start / 4) << 16 | (buffer1_len / 4); d._u32[2] = 0x30000100; d._u32[3] = 192; }
        else d._u32[1] = (buffer3_start / 4) << 16 | (buffer3_len / 4);
        c->gpr[3] = d;
    } else if (entry == kRelease) {
        services.push_back("release" + std::to_string(c->gpr[4]._u32[0]));
    } else if (entry == kFinish) {
        services.push_back("finish");
        if (nested_in_finish) {
            /* The job manager runs the next invocation of this job on the same thread, from
             * inside finish, on its own stack, before returning to this one. */
            nested_in_finish = false;
            spu_context saved_outer; std::memcpy(&saved_outer, c, sizeof saved_outer);
            std::memcpy(c->ls + buffer1_start, next_inputs.data(), next_inputs.size());
            for (int r = 80; r < 128; ++r) c->gpr[r] = spu_make_preferred_u32(0xBEEF0000u + r);
            c->gpr[1]._u32[0] -= 0x400;
            for (auto& w : c->gpr[3]._u32) w = 0x1330;
            c->gpr[0] = spu_make_preferred_u32(0x3260);
            c->pc = kJobEntry;
            const uint32_t depth = c->host_depth;
            c->host_depth = depth + 1;
            nested_handled = mag_payload_override(c, kJobEntry);
            c->host_depth = depth;
            /* finish then returns to the outer job with its own registers back in place, except
             * for those the call may change */
            std::memcpy(c->gpr + 80, saved_outer.gpr + 80, 48 * sizeof(u128));
            c->gpr[1] = saved_outer.gpr[1];
            c->gpr[0] = saved_outer.gpr[0];
        }
        for (auto& w : c->gpr[3]._u32) w = 0x00010009;
    } else {
        std::printf("FAIL unknown service 0x%05X\n", entry); ++failures;
    }
    c->pc = c->gpr[0]._u32[0];   /* `bi $r0` with a live host frame: return to the link */
}
/* The runtime's dispatch and drain, as a lifted job's call uses them. */
void spu_indirect_branch(spu_context* c) {
    if (g_spu_trampoline_fn) { std::printf("FAIL dispatch with a pending transfer\n"); ++failures; }
    if (link_check && (c->gpr[0]._u32[0] != kJobEntry || c->gpr[0]._u32[1])) { std::printf("FAIL link\n"); ++failures; }
    job_manager(c, c->pc & SPU_LS_MASK);
}
void spu_drain_call(spu_context* c, uint32_t ret) {
    if ((c->pc & SPU_LS_MASK) != ret) { std::printf("FAIL drain did not reach its return\n"); ++failures; }
}
void spu_img_restore(spu_context* c, int32_t image) { c->image_id = c->module_img_a00 ? c->module_img_a00 : image; }
/* The runtime's service scope refuses contexts that are not RUNNING (spu_channels.c); SPURS
 * policy contexts, which run every WWS job, are not. A shim that used it handled nothing. */
int spu_native_service_call(spu_context* c, uint32_t entry, uint32_t ret) {
    if (c->status != SPU_STATUS_RUNNING || c->irq_frame || c->irq_saved || g_spu_trampoline_fn) return -1;
    c->gpr[0] = spu_make_preferred_u32(ret); c->pc = entry; c->host_depth++;
    spu_indirect_branch(c); spu_drain_call(c, ret); c->host_depth--;
    return 0;
}
void spu_halt(spu_context*) { std::abort(); }
/* The dispatcher's resolver: compares a pending verified region once, as the runtime does. */
spu_lifted_fn spu_lifted_lookup(const spu_context* ctx, uint32_t lsa) {
    ++lookups;
    auto* c = const_cast<spu_context*>(ctx);
    for (auto& m : c->resident_code)
        if (m.image_id && lsa >= m.lsa && lsa - m.lsa < m.size) {
            if (m.verify_state == 1) m.verify_state = code_matches ? 2 : 3;
            return m.verify_state == 2 || m.verify_state == 0 ? lifted_entry : nullptr;
        }
    return nullptr;
}
}

/* The native policy-module seam's payload-hook setter (runtime/spu/spurs_native_pm.h). */
static spurs_native_pm_payload_fn npm_hook;
static int npm_sets;
extern "C" void spurs_native_pm_set_payload_hook(spurs_native_pm_payload_fn fn) { npm_hook = fn; ++npm_sets; }

/* ---- an invocation in local store ------------------------------------------------------- */
static spu_context* make_context(const Case& in, bool resident = true, unsigned spu = 2) {
    previous_lsa = 0;   // sample destinations alternate within each invocation
    static thread_local spu_context ctx;
    std::memset(&ctx, 0, sizeof ctx);
    ctx.ls = ctx.ls_store;
    ctx.status = SPU_STATUS_STOPPED;   /* as the runtime's SPURS policy contexts are */
    ctx.pc = kJobEntry;
    ctx.host_depth = 1;                /* inside the policy's bracket around the payload call */
    ctx.int_enable = 1;
    for (int r = 0; r < 128; ++r) for (int w = 0; w < 4; ++w) ctx.gpr[r]._u32[w] = 0x01000000u * r + w;
    for (auto& w : ctx.gpr[0]._u32) w = 0x3260;
    ctx.gpr[1]._u32[0] = 0x3F990; ctx.gpr[1]._u32[1] = 0x1980; ctx.gpr[1]._u32[2] = ctx.gpr[1]._u32[3] = 0;
    for (auto& w : ctx.gpr[3]._u32) w = kContext;
    if (resident) ctx.resident_code[1] = {0x4000, kCodeSpan, kModuleAddress, 77, residency_state, 0};
    auto put = [&](uint32_t a, uint32_t v) { for (int i = 0; i < 4; ++i) ctx.ls[a + i] = uint8_t(v >> (24 - 8 * i)); };
    put(kContext + 0x00, spu);
    put(kContext + 0x20, kUserdata);
    put(kContext + 0x34, kGet); put(kContext + 0x44, kFinish); put(kContext + 0x48, kRelease);
    std::memcpy(ctx.ls + kUserdata, in.userdata.data(), 192);
    buffer1_start = 0x1FC00;
    uint32_t at = buffer1_start;
    for (int s = 0; s < 24; ++s) { std::memcpy(ctx.ls + at, in.slot[s].data(), in.slot[s].size()); at += uint32_t(in.slot[s].size()); }
    for (int s = 0; s < 24; ++s) { put(at + 8 * s, uint32_t(in.slot[s].size())); put(at + 8 * s + 4, in.address[s]); }
    at += 192;
    buffer1_len = at - buffer1_start;
    buffer3_start = at; buffer3_len = 0x8000;
    return &ctx;
}

static void ring(uint32_t start, uint32_t end, uint32_t top, uint32_t consumed, uint32_t label, unsigned spu = 2) {
    const uint32_t line = 0x10000000u + 0x80u * (spu + 1);
    guest_put32(line + 0x00, start); guest_put32(line + 0x04, start - 0xC0000000u); guest_put32(line + 0x08, end);
    guest_put32(line + 0x0C, top); guest_put32(line + 0x10, 0); guest_put32(line + 0x14, label);
    guest_put32(line + 0x18, consumed);
    for (uint32_t i = 0x1C; i < 0x80; i += 4) guest_put32(line + i, 0);
}

static Case triangle_case() {
    Case c; c.positions({at(0, 0, 0), at(0.1f, 0, 0), at(0, 0.1f, 0)}); c.counts(3, 3); c.indices({0, 1, 2});
    return c;
}

static void reset() {
    guest.clear(); transfers.clear(); services.clear();
    mag_edgegeom_test_ns = 0;
    refreshes = free_on_refresh = lose_reservations = 0;
    delay_ms = 0;
    release_cursor = 0xCF00F000u;
    waiting = nullptr;
}

static void handled_invocation() {
    reset();
    const Case c = triangle_case();
    ring(0xCF000000u, 0xCF010000u, 0xCF000100u, 0xCF000000u, 0xB00005D0u);
    spu_context* ctx = make_context(c);
    const u128 r1 = ctx->gpr[1], r80 = ctx->gpr[80], r127 = ctx->gpr[127];
    CHECK(mag_payload_override(ctx, kJobEntry) == 1);
    CHECK((services == std::vector<std::string>{"get1", "get3", "release3", "finish"}));
    CHECK(ctx->pc == 0x3260 && ctx->int_enable == 1);
    CHECK(ctx->gpr[3]._u32[0] == 9 && !ctx->gpr[3]._u32[1] && !ctx->gpr[3]._u32[2] && !ctx->gpr[3]._u32[3]);
    CHECK(!std::memcmp(&ctx->gpr[1], &r1, 16) && !std::memcmp(&ctx->gpr[80], &r80, 16) && !std::memcmp(&ctx->gpr[127], &r127, 16));
    /* Ring: T advanced by n = 128 from X = old T; U and every other field unchanged. */
    const uint32_t line = 0x10000180u;
    CHECK(guest32(line + 0x0C) == 0xCF000180u && guest32(line + 0x18) == 0xCF000000u && guest32(line + 0x14) == 0xB00005D0u);
    /* Data: the three indices at X. */
    CHECK(guest32(0xCF000100u) == 0x00000001u && (guest32(0xCF000104u) >> 16) == 2);
    /* Hole bytes as the core lays them out. */
    Prepared p; Engine e; CHECK(e.prepare(c.inputs(), p) == kHandled);
    uint8_t hole[112]; Engine::build_hole(p, 0xCF000100u, 0x0F000100u, 0xB00005D0u, hole);
    for (uint32_t i = 0; i < 112; ++i) CHECK(peek(0x70000000u + i) == hole[i]);
    CHECK(guest32(0x70000000u + 4 * 21) == 0x00041D74u && guest32(0x70000000u + 4 * 22) == 0xCF000180u);
    /* Order: ring line, then data, then the hole with each line's first word last. */
    size_t ring_at = 0, data_at = 0, first_word_at = 0, last_rest_at = 0;
    for (size_t i = 0; i < transfers.size(); ++i) {
        const Transfer& t = transfers[i];
        if (t.cmd == MFC_PUTLLC_CMD) ring_at = i + 1;
        if (t.ea >= 0xCF000000u && t.ea < 0xCF010000u) data_at = i + 1;
        if (t.ea == 0x70000000u) first_word_at = i + 1;
        else if (t.ea > 0x70000000u && t.ea < 0x70000070u) last_rest_at = i + 1;
    }
    CHECK(ring_at && data_at > ring_at && last_rest_at > data_at && first_word_at > last_rest_at);
}

static void hole_across_lines() {
    reset();
    Case c = triangle_case();
    put32(c.userdata, 0x98, 0x70000050);           /* 48 bytes in the first line, 64 in the next */
    ring(0xCF000000u, 0xCF010000u, 0xCF000100u, 0xCF000000u, 0xB00005D0u);
    spu_context* ctx = make_context(c);
    CHECK(mag_payload_override(ctx, kJobEntry) == 1);
    size_t first0 = 0, first1 = 0, rest0 = 0, rest1 = 0;
    for (size_t i = 0; i < transfers.size(); ++i) {
        const Transfer& t = transfers[i];
        if (t.ea == 0x70000050u) first0 = i + 1;
        else if (t.ea == 0x70000080u) first1 = i + 1;
        else if (t.ea > 0x70000050u && t.ea < 0x70000080u) rest0 = std::max(rest0, i + 1);
        else if (t.ea > 0x70000080u && t.ea < 0x700000C0u) rest1 = std::max(rest1, i + 1);
    }
    CHECK(first0 > rest0 && first1 > rest1 && rest0 && rest1);
}

static void ring_refresh_and_retry() {
    reset();
    const Case c = triangle_case();
    /* T at the end: wrap to S, which the cached U blocks; the label frees it. */
    ring(0xCF000000u, 0xCF010000u, 0xCF00FFC0u, 0xCF000040u, 0xB00005D0u);
    guest_put32(0xB00005D0u, 0xCF00F000u);
    lose_reservations = 1;
    spu_context* ctx = make_context(c);
    CHECK(mag_payload_override(ctx, kJobEntry) == 1);
    const uint32_t line = 0x10000180u;
    CHECK(guest32(line + 0x0C) == 0xCF000080u && guest32(line + 0x18) == 0xCF00F000u);
    unsigned getllar = 0, label_reads = 0;
    for (const Transfer& t : transfers) { getllar += t.cmd == MFC_GETLLAR_CMD; label_reads += t.cmd == MFC_GET_CMD && t.ea == 0xB00005D0u; }
    CHECK(getllar == 2 && label_reads == 2);
}

static void residency() {
    const Case c = triangle_case();
    /* The in-game state: a code-span record, verified on an earlier dispatch. */
    reset(); residency_state = 2; code_matches = true;
    ring(0xCF000000u, 0xCF010000u, 0xCF000100u, 0xCF000000u, 0xB00005D0u);
    spu_context* ctx = make_context(c);
    CHECK(mag_payload_override(ctx, kJobEntry) == 1);
    /* First dispatch after a load: the resolver verifies it and the invocation runs natively. */
    reset(); residency_state = 1; lookups = 0;
    ring(0xCF000000u, 0xCF010000u, 0xCF000100u, 0xCF000000u, 0xB00005D0u);
    ctx = make_context(c);
    CHECK(mag_payload_override(ctx, kJobEntry) == 1 && lookups == 1 && ctx->resident_code[1].verify_state == 2);
    /* Loaded bytes that do not match the lifted code: refused before any service call. */
    reset(); residency_state = 1; code_matches = false;
    ctx = make_context(c);
    CHECK(mag_payload_override(ctx, kJobEntry) == 0 && services.empty() && transfers.empty());
    /* A region registered without code bytes, another module's source, or a span that does not
     * cover the entry: refused. */
    reset(); residency_state = 0; code_matches = true;
    ctx = make_context(c);
    CHECK(mag_payload_override(ctx, kJobEntry) == 0 && services.empty());
    residency_state = 2;
    ctx = make_context(c); ctx->resident_code[1].source_ea = kModuleAddress + 0x100;
    CHECK(mag_payload_override(ctx, kJobEntry) == 0 && services.empty());
    ctx = make_context(c); ctx->resident_code[1].size = 0x11000;
    CHECK(mag_payload_override(ctx, kJobEntry) == 0 && services.empty());
    ctx = make_context(c); ctx->resident_code[1].image_id = 0;
    CHECK(mag_payload_override(ctx, kJobEntry) == 0 && services.empty());
    /* The other retail target's module, or its entry, is not this build's job. */
    ctx = make_context(c); ctx->resident_code[1].source_ea = kOtherModuleAddress;
    CHECK(mag_payload_override(ctx, kJobEntry) == 0 && services.empty());
    ctx = make_context(c);
    CHECK(mag_payload_override(ctx, kOtherEntry) == 0 && services.empty());
    residency_state = 1;
}

/* Large draws get large holes (up to 255 units): one of 40 units, spanning several lines. */
static void large_hole() {
    reset();
    Case c = triangle_case();
    c.hole(40);
    ring(0xCF000000u, 0xCF010000u, 0xCF000100u, 0xCF000000u, 0xB00005D0u);
    spu_context* ctx = make_context(c);
    CHECK(mag_payload_override(ctx, kJobEntry) == 1);
    CHECK(guest32(0x70000000u) == 0x00041710u && guest32(0x70000000u + 4 * 21) == 0x00041D74u);
    unsigned first_words = 0;
    for (const Transfer& t : transfers) first_words += t.size == 4 && (t.ea & 127u) == 0 && t.ea >= 0x70000000u && t.ea < 0x70000280u;
    CHECK(first_words == 5);
}

/* Small jobs get small buffers: buffer 1 just holds the inputs and buffer 3 follows it. */
static void small_buffers() {
    reset();
    const Case c = triangle_case();
    ring(0xCF000000u, 0xCF010000u, 0xCF000100u, 0xCF000000u, 0xB00005D0u);
    spu_context* ctx = make_context(c);
    buffer3_len = 0x300;
    CHECK(mag_payload_override(ctx, kJobEntry) == 1);
    CHECK(guest32(0xCF000100u) == 0x00000001u && guest32(0x70000000u) == 0x00041710u);
}

/* Finish may run another invocation of this job on the same thread before it returns: the
 * outer invocation must still hand back its own r1 and r80-r127. */
static void invocation_inside_finish() {
    reset();
    const Case c = triangle_case();
    ring(0xCF000000u, 0xCF010000u, 0xCF000100u, 0xCF000000u, 0xB00005D0u);
    spu_context* ctx = make_context(c);
    const u128 r1 = ctx->gpr[1], r80 = ctx->gpr[80], r127 = ctx->gpr[127];
    next_inputs.assign(ctx->ls + buffer1_start, ctx->ls + buffer3_start);
    nested_in_finish = true; nested_handled = 0;
    CHECK(mag_payload_override(ctx, kJobEntry) == 1 && nested_handled == 1);
    CHECK(!std::memcmp(&ctx->gpr[1], &r1, 16) && !std::memcmp(&ctx->gpr[80], &r80, 16) && !std::memcmp(&ctx->gpr[127], &r127, 16));
    CHECK(ctx->pc == 0x3260);
}

static void refusals_leave_entry_state() {
    /* Not resident: no service call and no transfer. */
    reset();
    Case c = triangle_case();
    spu_context* ctx = make_context(c, false);
    CHECK(mag_payload_override(ctx, kJobEntry) == 0 && services.empty() && transfers.empty());
    /* Another job's entry: not asked. */
    ctx = make_context(c);
    CHECK(mag_payload_override(ctx, 0x12D28) == 0 && services.empty());

    /* A pending transfer prevents acquisition. The shim must not drain it. */
    ctx = make_context(c);
    g_spu_trampoline_fn = lifted_entry;
    CHECK(mag_payload_override(ctx, kJobEntry) == 0 && services.empty() && transfers.empty());
    CHECK(g_spu_trampoline_fn == lifted_entry && ctx->pc == kJobEntry && ctx->int_enable);
    g_spu_trampoline_fn = nullptr;

    /* Admission refusal after acquiring the buffers: the entry state is back, nothing written. */
    reset();
    c.userdata[0xA7] = 11; c.slot[19][6] = 0x11;
    ring(0xCF000000u, 0xCF010000u, 0xCF000100u, 0xCF000000u, 0xB00005D0u);
    ctx = make_context(c);
    spu_context before; std::memcpy(&before, ctx, sizeof before);
    const auto guest_before = guest;
    CHECK(mag_payload_override(ctx, kJobEntry) == 0);
    CHECK((services == std::vector<std::string>{"get1", "get3"}));
    CHECK(!std::memcmp(ctx->gpr, before.gpr, sizeof before.gpr) && ctx->pc == kJobEntry && ctx->int_enable == 1);
    CHECK(guest == guest_before);
    for (const Transfer& t : transfers) CHECK(t.cmd == MFC_GET_CMD || t.cmd == MFC_GETLLAR_CMD);

    /* A valid draw can still lack staging space. Never start ring allocation. */
    reset();
    c = triangle_case();
    c.hole(40);
    ctx = make_context(c);
    buffer3_len = 128;
    std::memcpy(&before, ctx, sizeof before);
    CHECK(mag_payload_override(ctx, kJobEntry) == 0 && transfers.empty());
    CHECK((services == std::vector<std::string>{"get1", "get3"}));
    CHECK(!std::memcmp(ctx->gpr, before.gpr, sizeof before.gpr));
    CHECK(!std::memcmp(ctx->ls + buffer1_start, before.ls_store + buffer1_start, buffer1_len + buffer3_len));

    /* A permanently full ring must give up without publishing anything. */
    reset();
    c = triangle_case();
    ring(0xCF000000u, 0xCF010000u, 0xCF00FFC0u, 0xCF000040u, 0xB00005D0u);
    guest_put32(0xB00005D0u, 0xCF000040u);
    ctx = make_context(c);
    std::memcpy(&before, ctx, sizeof before);
    const auto ring_before = guest;
    const auto start = std::chrono::steady_clock::now();
    CHECK(mag_payload_override(ctx, kJobEntry) == 0);
    CHECK(std::chrono::steady_clock::now() - start >= std::chrono::milliseconds(50));
    CHECK(refreshes > 1 && transfers.size() == 2 * refreshes + 1);
    CHECK((services == std::vector<std::string>{"get1", "get3"}));
    CHECK(ctx->int_enable == before.int_enable);
    CHECK(guest == ring_before && !std::memcmp(ctx->gpr, before.gpr, sizeof before.gpr) && ctx->pc == kJobEntry);
    /* The lifted job that runs next reads its inputs from the buffers: a refusal after the ring
     * reservation must leave every buffer byte as the job manager loaded it (a ring line staged
     * in buffer 1 corrupted them and froze hosted Sabotage). */
    CHECK(!std::memcmp(ctx->ls + buffer1_start, before.ls_store + buffer1_start, buffer3_start + buffer3_len - buffer1_start));
}

static void nothing_drawn() {
    reset();
    Case c; c.positions({at(1.5f, 0, 0), at(2, 0, 0), at(1.5f, 0.1f, 0)}); c.counts(3, 3); c.indices({0, 1, 2});
    ring(0xCF000000u, 0xCF010000u, 0xCF000100u, 0xCF000000u, 0xB00005D0u);
    spu_context* ctx = make_context(c);
    CHECK(mag_payload_override(ctx, kJobEntry) == 1);
    for (const Transfer& t : transfers) CHECK(t.cmd != MFC_GETLLAR_CMD && t.cmd != MFC_PUTLLC_CMD && !(t.ea >= 0xCF000000u && t.ea < 0xCF010000u));
    CHECK(guest32(0x70000000u) == 0x00041710u && guest32(0x70000000u + 4 * 8) == 0);
}

/* A refusal after buffer acquisition restores entry state and leaves inputs intact. */
static void expect_refusal(const Case& c) {
    reset();
    ring(0xCF000000u, 0xCF010000u, 0xCF000100u, 0xCF000000u, 0xB00005D0u);
    spu_context* ctx = make_context(c);
    spu_context before; std::memcpy(&before, ctx, sizeof before);
    const auto guest_before = guest;
    CHECK(mag_payload_override(ctx, kJobEntry) == 0);
    CHECK((services == std::vector<std::string>{"get1", "get3"}));
    CHECK(!std::memcmp(ctx->gpr, before.gpr, sizeof before.gpr) && ctx->pc == kJobEntry && ctx->int_enable == 1);
    CHECK(guest == guest_before);
    CHECK(!std::memcmp(ctx->ls + buffer1_start, before.ls_store + buffer1_start, buffer3_start + buffer3_len - buffer1_start));
    for (const Transfer& t : transfers) CHECK(t.cmd != MFC_PUTLLC_CMD && t.cmd != MFC_PUT_CMD && t.cmd != MFC_PUTF_CMD);
}

static void forced_refusals() {
    expect_refusal(triangle_case());
    /* Nothing drawn: no ring line to reserve, so the ring loop's refusal point is never reached. */
    Case c; c.positions({at(1.5f, 0, 0), at(2, 0, 0), at(1.5f, 0.1f, 0)}); c.counts(3, 3); c.indices({0, 1, 2});
    expect_refusal(c);
}

static Case wind_triangle() {
    return wind_case({at(0, 0, 0), at(0.1f, 0, 0), at(0, 0.1f, 0)}, {0, 1, 2});
}

static void partial_refusals() {
    reset();
    ring(0xCF000000u, 0xCF010000u, 0xCF000100u, 0xCF000000u, 0xB00005D0u);
    const Case wind = wind_triangle();
    lose_reservations = 1;
    CHECK(mag_payload_override(make_context(wind), kJobEntry) == 1 && !lose_reservations);
    Case indices = triangle_case();
    indices.userdata[0xA7] = 3;
    CHECK(mag_payload_override(make_context(indices), kJobEntry) == 1);
    Case empty = wind;
    empty.indices({0, 0, 0});
    CHECK(mag_payload_override(make_context(empty), kJobEntry) == 1);
    expect_refusal(wind);
    CHECK(transfers.size() == 1 && transfers[0].cmd == MFC_GETLLAR_CMD);
    CHECK(mag_payload_override(make_context(wind), kJobEntry) == 1);
    expect_refusal(wind);
}

/* Exactly at the end, wrap to the start. A label equal to the proposed new
 * top still blocks placement. Compare every byte and transfer after recovery
 * with an immediate placement, including a lost conditional store. */
static void delayed_wrap(const Case& draw, unsigned millis = 0) {
    auto place = [&](unsigned release) {
        reset();
        ring(0xCF000000u, 0xCF010000u, 0xCF010000u, 0xCF000080u, 0xB00005D0u);
        guest_put32(0xB00005D0u, 0xCF000080u);
        free_on_refresh = release;
        if (!release && millis >= 5000) {
            mag_edgegeom_test_ns = 1;
            free_on_refresh = 1 + millis;
        } else if (!release) delay_ms = millis;
        lose_reservations = 1;
        const auto start = std::chrono::steady_clock::now();
        const int handled = mag_payload_override(make_context(draw), kJobEntry);
        const auto elapsed = std::chrono::duration_cast<std::chrono::microseconds>(
            std::chrono::steady_clock::now() - start).count();
        if (!release) {
            std::printf("stall_ms=%u handled=%d elapsed_us=%lld\n", millis, handled, (long long)elapsed);
            if (mag_edgegeom_test_ns) CHECK(refreshes == millis + 2);
            else CHECK(elapsed >= millis * 1000);
        }
        CHECK(handled == 1 && !lose_reservations);
        if (release) CHECK(refreshes == release + 1);
        CHECK(guest32(0x1000018Cu) == 0xCF000080u && guest32(0x10000198u) == 0xCF00F000u);
        CHECK((services == std::vector<std::string>{"get1", "get3", "release3", "finish"}));
    };
    place(1);
    const auto immediate = transfers;
    const auto expected = guest;
    place(millis ? 0 : 4);
    CHECK(guest == expected);
    if (transfers.size() < immediate.size()) { CHECK(false); return; }
    const size_t extra = transfers.size() - immediate.size();
    CHECK(extra >= 3 && extra % 2 == 1);
    unsigned spare_reads = 0;
    for (size_t i = 0; i < extra; ++i) {
        if (transfers[i].ea == kTable) {
            CHECK(i == 2 && transfers[i].cmd == MFC_GETLLAR_CMD);
            ++spare_reads;
        } else CHECK(transfers[i].cmd == ((i - spare_reads) % 2 ? MFC_GET_CMD : MFC_GETLLAR_CMD));
    }
    CHECK(spare_reads == 1);
    CHECK(std::equal(transfers.begin() + extra, transfers.end(), immediate.begin(), immediate.end()));
}

static Case skinned_triangle(unsigned count = 3) {
    const std::vector<float> identity{1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0};
    std::vector<Vertex> vertices(count, at(1, 3, 0));
    vertices[1] = at(2, 3, 0);
    vertices[2] = at(1, 4, 0);
    std::vector<uint8_t> one(count * 8);
    for (unsigned i = 0; i < count; ++i) one[i * 8] = 255;
    return skinned_case(vertices, {0, 1, 2}, {identity}, one);
}

static void unsupported_configuration() {
    Case c = skinned_triangle(14);
    Engine engine;
    Prepared p;
    CHECK(engine.prepare(c.inputs(), p) == kHandled);
    c.slot[19][0] = 0x82;
    CHECK(engine.prepare(c.inputs(), p) == kConfiguration);
    for (unsigned pass = 0; pass < 2; ++pass) {
        put32(c.userdata, 0x98, 0x70000000 + pass * 256);
        expect_refusal(c);  // same untouched entry contract, no force switch set
        CHECK(transfers.empty());
    }
}

static void clock_wait(const char* mode, unsigned spu = 2) {
    reset();
    scenario = mode;
    mag_edgegeom_test_ns = 1;
    const uint32_t label = 0xB00005D0u + 16 * (spu - 2);
    ring(0xCF000000u, 0xCF010000u, 0xCF010000u, 0xCF000080u, label, spu);
    guest_put32(label, 0xCF000080u);
    const auto before = guest;
    free_on_refresh = (scenario == "recover" || scenario == "host-fit") ? 31 : 100;
    if (scenario == "policy") free_on_refresh = 7;
    const int handled = mag_payload_override(make_context(wind_triangle(), true, spu), kJobEntry);
    if (scenario == "policy") {
        CHECK(handled && refreshes == 7);
        for (auto ns : parks) std::printf("park_ns=%llu\n", (unsigned long long)ns);
        notify_line(label + 128);  // watch storage has gone out of scope
        mag_extension()->stop();
        return;
    }
    if (scenario == "recover") CHECK(handled && refreshes == 31);  // 29 s still, fits on the next probe
    else {
        if (scenario == "host-fit") guest_put32(label, 0xCF000080u);  // undo the simulated consumer's write
        CHECK(!handled && guest == before);
        CHECK(refreshes == (scenario == "bounded" ? 41u : 31u));
    }
}

static void store_wait(unsigned count) {
    edge_test_vm_init();
    constexpr uint32_t labels[] = {0xB00005D0u, 0xB00005E0u};
    ParkProbe probes[2];
    std::thread workers[2];
    for (unsigned i = 0; i < count; ++i) edge_test_write32(labels[i], 0xCF000080u);
    for (unsigned i = 0; i < count; ++i) {
        workers[i] = std::thread([&, i] {
            reset();
            probe = &probes[i];
            ring(0xCF000000u, 0xCF010000u, 0xCF010000u, 0xCF000080u, labels[i], 2 + i);
            CHECK(mag_payload_override(make_context(wind_triangle(), true, 2 + i), kJobEntry) == 1);
            CHECK(guest32(kTable + (3 + i) * 128 + 24) == 0xCF00F000u);
            CHECK(probe->timeouts == 0 && probe->entries == 1 + i && refreshes == 3 + i);
        });
    }
    for (unsigned i = 0; i < count; ++i) probes[i].parked().unlock();
    edge_test_write32(labels[0], 0xCF00F000u);
    workers[0].join();
    if (count == 2) {
        // The neighbour must have woken, found its own label full and parked again.
        probes[1].parked(2).unlock();
        edge_test_write32(labels[1], 0xCF00F000u);
        workers[1].join();
    }
    edge_test_vm_free();
}

static void stop_wait() {
    ParkProbe parked;
    parked.stopping = true;
    std::thread worker([&] {
        reset();
        probe = &parked;
        ring(0xCF000000u, 0xCF010000u, 0xCF010000u, 0xCF000080u, 0xB00005D0u);
        guest_put32(0xB00005D0u, 0xCF000080u);
        const auto before = guest;
        CHECK(mag_payload_override(make_context(wind_triangle()), kJobEntry) == 0);
        CHECK(refreshes == parked.entries + 1 && guest == before && transfers.size() == 2 * refreshes + 1);
        CHECK((services == std::vector<std::string>{"get1", "get3"}));
    });
    parked.first.wait();
    std::this_thread::sleep_for(std::chrono::milliseconds(80));  // past the old deadline
    auto lock = parked.parked();
    const unsigned prior = parked.timeouts;
    mag_extension()->stop();
    lock.unlock();
    worker.join();
    CHECK(parked.timeouts == prior + 1 && parked.entries == parked.timeouts);
}

static void spare_only() {
    for (uint32_t capacity : {0u, 128u}) {
        reset();
        ring(0xCF000000u, 0xCF000000u + capacity, 0xCF000000u, 0, 0);
        guest_put32(kTable + 20, 128);  // original refused bytes, no spare
        CHECK(mag_payload_override(make_context(triangle_case()), kJobEntry) == 1);
        CHECK(!refreshes && guest32(kTable + 20) == 128);
        CHECK(guest32(0x70000000u) == 0x00041710u);
        for (unsigned i = 1; i < 4; ++i) CHECK(guest32(0x70000000u + 8 * i) == 0x00041714u);
        for (unsigned i = 32; i < 112; ++i) CHECK(!peek(0x70000000u + i));
        for (const auto& t : transfers)
            CHECK(t.cmd == MFC_GETLLAR_CMD || (t.ea >= 0x70000000u && t.ea < 0x70000070u));
        CHECK((services == std::vector<std::string>{"get1", "get3", "release3", "finish"}));
    }
    reset();
    Case fixed = triangle_case();
    put32(fixed.userdata, 0x94, kTable | 2);
    expect_refusal(fixed);
    CHECK(transfers.empty());
}

static void configure_spare(uint32_t start, uint32_t location) {
    guest_put32(kTable, start);
    guest_put32(kTable + 4, 0x2000);
    guest_put32(kTable + 8, start + 256);
    guest_put32(kTable + 12, start + 128);
    guest_put32(kTable + 16, location);
    guest_put32(kTable + 20, 512);
}

static void unexpected_spare() {
    /* Exactly half. An eligible job still waits on its own label even
     * though the unexpected spare could accommodate the entire request. */
    reset();
    ring(0xCF000000u, 0xCF000100u, 0xCF000000u, 0, 0xB00005D0u);
    guest_put32(0xB00005D0u, 0xCF000080u);
    configure_spare(0xD0000000u, 0);
    release_cursor = 0xCF000100u;
    free_on_refresh = 4;
    CHECK(mag_payload_override(make_context(wind_triangle()), kJobEntry) == 1);
    CHECK(refreshes == 4 && guest32(kTable + 12) == 0xD0000080u);
    CHECK(transfers.size() >= 4 && transfers[1].cmd == MFC_GET_CMD && transfers[2].cmd == MFC_GET_CMD);
    CHECK(transfers.size() >= 4 && transfers[3].cmd == MFC_GETLLAR_CMD && transfers[3].ea == kTable);
    CHECK(guest32(0x1000018Cu) == 0xCF000080u);
    /* No eligible own ring. Claim the last 128 bytes after one reservation
     * loss, with no own release, then complete an empty draw on exhaustion. */
    for (uint32_t location : {0u, 1u}) {
        reset();
        const uint32_t base = location ? 0x30000000u : 0xD0000000u;
        configure_spare(base, location);
        lose_reservations = 1;
        CHECK(mag_payload_override(make_context(wind_triangle()), kJobEntry) == 1);
        CHECK(!refreshes && !lose_reservations && guest32(kTable + 12) == base + 256);
        CHECK(guest32(kTable + 20) == 512 && guest32(base + 128) == 1);
        CHECK(guest32(0x70000000u + 11 * 4) == ((location << 31) | 0x2090));
        CHECK(guest32(0x70000000u + 23 * 4) == 0x2080);
        CHECK(guest32(0x70000000u + 24 * 4) == (0x10 | location));
        CHECK(guest32(0x70000000u + 31 * 4) == 0);
        CHECK(guest32(0x70000000u + 33 * 4) == 0);
        unsigned reads = 0;
        for (auto t : transfers) {
            if (t.cmd == MFC_GET_CMD) { CHECK(t.size == 4 && t.ea == base + 128); ++reads; }
            if (t.cmd == MFC_PUTLLC_CMD) CHECK(t.ea == kTable);
        }
        CHECK(reads == 1 - location);
        CHECK(mag_payload_override(make_context(wind_triangle()), kJobEntry) == 1);
        CHECK(guest32(kTable + 12) == base + 256 && !guest32(0x70000020u));
    }
}

static void unlimited_contention() {
    reset();
    ring(0xCF000000u, 0xCF010000u, 0xCF000100u, 0xCF000000u, 0xB00005D0u);
    lose_reservations = 80;
    CHECK(mag_payload_override(make_context(wind_triangle()), kJobEntry) == 1);
    CHECK(!lose_reservations && guest32(0x1000018Cu) == 0xCF000180u);
    CHECK(!refreshes && guest32(0x70000000u) == 0x00041710u);
}

enum class Progress { Independent, BehindHole, Stalled };

static void two_waiters(Progress progress, unsigned stall_ms = 0) {
    std::latch both(2);
    std::atomic<bool> published{false};
    auto worker = [&](unsigned spu) {
        reset();
        const uint32_t label = 0xB00005D0u + 16 * spu;
        ring(0xCF000000u, 0xCF010000u, 0xCF000100u, 0xCF000180u, label, spu);
        guest_put32(label, 0xCF000180u);
        const bool a = spu == 2;
        Case c = a ? wind_triangle() : triangle_case();
        const uint32_t hole = a ? 0x70000000u : kHoleB;
        put32(c.userdata, 0x98, hole);
        spu_context* ctx = make_context(c, true, spu);
        const uint32_t line = 0x10000000u + 128 * (spu + 1);
        const auto before = guest;
        if (progress != Progress::Independent) hole_b_published = &published;
        if (progress == Progress::Independent || (!a && progress == Progress::BehindHole)) {
            if (stall_ms) delay_ms = stall_ms;
            else free_on_refresh = 2;
        }
        waiting = &both;
        const auto start = std::chrono::steady_clock::now();
        const int handled = mag_payload_override(ctx, kJobEntry);
        waiting = nullptr;
        hole_b_published = nullptr;
        if (progress == Progress::Stalled) {
            CHECK(!handled && refreshes >= 2 && guest == before);
            CHECK(std::chrono::steady_clock::now() - start >= std::chrono::milliseconds(50));
            CHECK((services == std::vector<std::string>{"get1", "get3"}));
            for (const auto& t : transfers) CHECK(t.cmd == MFC_GETLLAR_CMD || t.cmd == MFC_GET_CMD);
            return;
        }
        CHECK(handled && refreshes >= 2);
        if (stall_ms) CHECK(std::chrono::steady_clock::now() - start >= std::chrono::milliseconds(stall_ms));
        if (progress == Progress::Independent || (!a && !stall_ms)) CHECK(refreshes == 2);
        else CHECK(published.load());
        CHECK(guest32(line + 12) == 0xCF000180u && guest32(line + 24) == 0xCF00F000u);
        CHECK(guest32(0xCF000100u) == 1 && guest32(hole) == 0x00041710u);
    };
    std::thread peer(worker, 3);
    worker(2);
    peer.join();
    CHECK(published.load() == (progress == Progress::BehindHole));
}

static void wait_cases() {
    delayed_wrap(wind_triangle());
    two_waiters(Progress::Independent);
    two_waiters(Progress::BehindHole);
    two_waiters(Progress::Stalled);
    refusals_leave_entry_state();
    /* A label blocked past the former 8 ms deadline can still recover. */
    reset();
    ring(0xCF000000u, 0xCF010000u, 0xCF010000u, 0xCF000080u, 0xB00005D0u);
    guest_put32(0xB00005D0u, 0xCF000080u);
    delay_ms = 12;
    CHECK(mag_payload_override(make_context(wind_triangle()), kJobEntry) == 1);
    CHECK(refreshes >= 3 && guest32(0x1000018Cu) == 0xCF000080u);
    /* Losing every reservation after waiting is still contention. */
    reset();
    ring(0xCF000000u, 0xCF010000u, 0xCF010000u, 0xCF000080u, 0xB00005D0u);
    guest_put32(0xB00005D0u, 0xCF000080u);
    free_on_refresh = 2;
    lose_reservations = 64;
    CHECK(mag_payload_override(make_context(wind_triangle()), kJobEntry) == 0);
    CHECK(!lose_reservations && refreshes == 65 && guest32(0x1000018Cu) == 0xCF010000u);
    /* An invalid own label is refused before any wait. */
    reset();
    ring(0xCF000000u, 0xCF010000u, 0xCF010000u, 0xCF000080u, 0);
    CHECK(mag_payload_override(make_context(wind_triangle()), kJobEntry) == 0);
    CHECK(!refreshes && transfers.size() == 1);
    mag_extension()->stop();
}

static void ring_evidence() {
    reset();
    const Case wind = wind_triangle();
    ring(0xCF000000u, 0xCF010000u, 0xCF010000u, 0xCF000080u, 0xB00005D0u);
    guest_put32(0xB00005D0u, 0xCF000080u);
    for (unsigned i = 0; i < 201; ++i)
        CHECK(mag_payload_override(make_context(wind), kJobEntry) == 0);
    CHECK(transfers.size() == 201 * 3);  /* own record, label, spare */
    reset();
    ring(0xCF000000u, 0xCF010000u, 0xCF000100u, 0xCF000000u, 0xB00005D0u);
    const auto before = guest;
    lose_reservations = 64;
    CHECK(mag_payload_override(make_context(wind), kJobEntry) == 0);
    CHECK(!lose_reservations && transfers.size() == 128 && guest == before);
    for (const Transfer& t : transfers) CHECK(t.cmd == MFC_GETLLAR_CMD || t.cmd == MFC_PUTLLC_CMD);
    lose_reservations = 63;
    CHECK(mag_payload_override(make_context(wind), kJobEntry) == 1 && !lose_reservations);
    mag_extension()->stop();
}

/* A native SPURS policy module enters the job from host code: it sets the job's registers, r0 =
 * its job-return address, and offers the entry to its payload hook first. */
static void native_pm_entry() {
    reset();
    const Case c = triangle_case();
    ring(0xCF000000u, 0xCF010000u, 0xCF000100u, 0xCF000000u, 0xB00005D0u);
    spu_context* ctx = make_context(c);
    for (auto& w : ctx->gpr[0]._u32) w = 0x9B0;          /* the seam's job-return slot */
    CHECK(npm_sets == 1 && npm_hook);
    if (!npm_hook) return;
    CHECK(npm_hook(ctx, 0x4000) == 0 && services.empty() && ctx->pc == kJobEntry);   /* another job: not ours */
    CHECK(npm_hook(ctx, kJobEntry) == 1);
    CHECK((services == std::vector<std::string>{"get1", "get3", "release3", "finish"}));
    CHECK(ctx->pc == 0x9B0 && ctx->gpr[3]._u32[0] == 9);
    CHECK(guest32(0x10000180u + 0x0C) == 0xCF000180u);   /* the ring advanced as in handled_invocation */
}

#ifdef MAG_EDGEGEOM_BENCH
#include "native_edgegeom_bench.h"
#endif

int main(int argc, char** argv) {
#ifdef MAG_EDGEGEOM_BENCH
    if (argc == 5 && !std::strcmp(argv[1], "bench")) return benchmark(argv[2], argv[3], argv[4]);
#endif
    if (argc > 1 && !std::strcmp(argv[1], "disabled")) {
        /* Without MAG_NATIVE_EDGEGEOM=1 nothing registers: the seam stays inert. */
        Case c = triangle_case();
        spu_context* ctx = make_context(c);
        CHECK(!mag_extension()->payload_override && mag_payload_override(ctx, kJobEntry) == 0 && services.empty());
        CHECK(npm_sets == 0 && !npm_hook);
        if (failures) return 1;
        std::puts("PASS native edgegeom shim disabled");
        return 0;
    }
    if (argc > 1 && !std::strcmp(argv[1], "force-refuse")) {
        forced_refusals();
        if (failures) { std::printf("%d failures\n", failures.load()); return 1; }
        std::puts("PASS native edgegeom shim force-refuse");
        return 0;
    }
    if (argc > 1 && !std::strcmp(argv[1], "partial")) {
        partial_refusals();
        return failures ? 1 : 0;
    }
    if (argc > 1 && !std::strcmp(argv[1], "no-force")) {
        reset();
        ring(0xCF000000u, 0xCF010000u, 0xCF000100u, 0xCF000000u, 0xB00005D0u);
        for (int i = 0; i < 2; ++i) CHECK(mag_payload_override(make_context(wind_triangle()), kJobEntry) == 1);
        return failures ? 1 : 0;
    }
    if (argc > 1 && !std::strcmp(argv[1], "stalls")) {
        delayed_wrap(wind_triangle(), 60);
        if (!failures) delayed_wrap(skinned_triangle(), 200);
        if (!failures) delayed_wrap(wind_triangle(), 1000);
        if (!failures) two_waiters(Progress::BehindHole, 150);
        unsupported_configuration();
        mag_extension()->stop();
        return failures ? 1 : 0;
    }
    if (argc == 3 && !std::strcmp(argv[1], "clock")) {
        if (!std::strcmp(argv[2], "race")) {
            std::thread workers[4];
            for (unsigned i = 0; i < 4; ++i) workers[i] = std::thread(clock_wait, argv[2], i + 2);
            for (auto& worker : workers) worker.join();
            return 1;  // one worker must have terminated the process
        }
        clock_wait(argv[2]);
        return failures ? 1 : 0;
    }
    if (argc > 1 && !std::strcmp(argv[1], "long")) {
        delayed_wrap(wind_triangle(), 5000);
        delayed_wrap(skinned_triangle(), 33000);
        unlimited_contention();
        if (mag_extension()->stop) mag_extension()->stop();
        return failures ? 1 : 0;
    }
    if (argc > 1 && !std::strcmp(argv[1], "spare")) {
        spare_only();
        unexpected_spare();
        mag_extension()->stop();
        return failures ? 1 : 0;
    }
    if (argc > 1 && !std::strcmp(argv[1], "permanent")) {
        const auto start = std::chrono::steady_clock::now();
        two_waiters(Progress::Stalled);
        const auto elapsed = std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::steady_clock::now() - start).count();
        std::printf("permanent_ms=%lld\n", (long long)elapsed);
        CHECK(elapsed >= 2000 && elapsed < 4000);
        mag_extension()->stop();
        return failures ? 1 : 0;
    }
    if (argc > 1 && (!std::strcmp(argv[1], "store") || !std::strcmp(argv[1], "shared"))) {
        store_wait(!std::strcmp(argv[1], "shared") ? 2 : 1);
        return failures ? 1 : 0;
    }
    if (argc > 1 && !std::strcmp(argv[1], "stop")) {
        stop_wait();
        return failures ? 1 : 0;
    }
    if (argc > 1 && !std::strcmp(argv[1], "wait")) {
        wait_cases();
        return failures ? 1 : 0;
    }
    if (argc > 1 && !std::strcmp(argv[1], "ring-evidence")) {
        ring_evidence();
        return failures ? 1 : 0;
    }
    if (argc > 1 && !std::strcmp(argv[1], "native-pm")) {
        native_pm_entry();
        if (failures) { std::printf("%d failures\n", failures.load()); return 1; }
        std::puts("PASS native edgegeom shim native-pm");
        return 0;
    }
    /* Without PS3RECOMP_SPURS_NATIVE_PM the native policy module's hook stays unset. */
    CHECK(npm_sets == 0 && !npm_hook);
    residency();
    handled_invocation();
    small_buffers();
    large_hole();
    invocation_inside_finish();
    hole_across_lines();
    ring_refresh_and_retry();
    refusals_leave_entry_state();
    nothing_drawn();
    if (failures) { std::printf("%d failures\n", failures.load()); return 1; }
    std::puts("PASS native edgegeom shim");
    return 0;
}
