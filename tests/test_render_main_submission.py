"""The retail 2.12 Main submission hook's bridge keeps its contract (synthetic, no game files).

`src/render_adapter/mag_render_main_submission.cpp` is compiled on its own against stand-ins for
the lifted header, the runtime's hand-off header, the host terminal I/O, the adapter's root-input
decode, the cohort bridge's statistics, Main's worker owner, the game's single-job return and, in
the packet build, the 2.12 Main window's C ABI, the SPURS ready-count store its sort wait
repeats and the runtime's located-range accessor its RSX address map comes from. Three binaries: one with ownership compiled out (it must not even reference the job
return), one with MAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN, and one with
MAG_RENDER_ADAPTER_MAIN_SUBMISSION_PACKET as well, whose sort wait is shortened to 50 ms. Each
scenario runs in its own process, because the runtime switch MAG_RENDER_MAIN_CUTOVER is read once.
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BRIDGES = ROOT / 'src/render_adapter'
SOURCE = BRIDGES / 'mag_render_main_submission.cpp'
NATIVE = ROOT / 'crates/mag-render-native/native'
RUNTIME = Path(os.environ.get('PS3RECOMP_DIR') or ROOT / 'local/ps3recomp-runtime')

PPU_STUB = '''#pragma once
#include <cstdint>
struct ppu_context { uint64_t gpr[32]; uint64_t lr, ctr, xer, cr; uint64_t thread_id; };
extern "C" {
extern uint8_t* vm_base;
extern uint32_t ppu_vm_size;
uint32_t vm_read32(uint64_t addr);
extern thread_local void (*g_trampoline_fn)(void*);
}
'''
HANDOFF_STUB = '''#pragma once
#include <stdint.h>
extern "C" {
typedef struct rsx_native_handoff_ring_event rsx_native_handoff_ring_event;
#define RSX_NATIVE_WATCH_ARRIVED 0
#define RSX_NATIVE_WATCH_MISMATCH (-3)
#define RSX_NATIVE_WATCH_SKIPPED (-4)
#define RSX_NATIVE_WATCH_EXPIRED (-6)
#define RSX_NATIVE_WATCH_VM_RETIRED (-7)
int rsx_draw_engine_native_registers(const uint32_t* methods, uint32_t* values, uint32_t count);
}
'''
HARNESS = r'''
#include "mag_render_main_submission.h"
#include "mag_render_cohort_bridge.h"
#include "mag_render_terminal_io.h"
#include "ppu_recomp.h"
#include "libs/video/rsx_native_handoff.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <functional>
#include <string>
#include <vector>
#ifdef OWN
#include "mag_render_main_owner.h"
#endif
#ifdef PACKET
#include "mag_render_main_targets.h"
#endif

static uint8_t memory[0x1780000];  // reaches Main's module object (0x1769730)
extern "C" { uint8_t* vm_base = memory; uint32_t ppu_vm_size = sizeof memory; }
extern "C" { thread_local void (*g_trampoline_fn)(void*) = nullptr; }
extern "C" uint32_t vm_read32(uint64_t a) {
    return uint32_t(memory[a]) << 24 | uint32_t(memory[a + 1]) << 16 | uint32_t(memory[a + 2]) << 8 | memory[a + 3];
}
extern "C" uint16_t vm_read16(uint64_t a) { return uint16_t(memory[a] << 8 | memory[a + 1]); }
static void put32(uint64_t a, uint32_t v) { for (int i = 0; i < 4; ++i) memory[a + i] = uint8_t(v >> (24 - 8 * i)); }
static void put16(uint64_t a, uint16_t v) { memory[a] = uint8_t(v >> 8); memory[a + 1] = uint8_t(v); }
static int enabled = 1, failures = 0;
static uint64_t cohort_vm = 9;
static uint32_t root_refusal = 0;
static std::vector<std::string> calls;
#define CHECK(x) do { if (!(x)) { std::printf("failed: %s (line %d)\n", #x, __LINE__); ++failures; } } while (0)
extern "C" uint32_t mag_render_adapter_enabled(void) { return enabled; }
extern "C" void mag_render_adapter_enable(void) { enabled = 1; }
MagRenderCohortStats mag_render_cohort_stats() noexcept { MagRenderCohortStats s{}; s.vm = cohort_vm; return s; }
/* The lab capture switches (mag_render_main_capture.cpp, tested on its own): the arm occurrence
 * each submission hands them. */
static std::vector<uint64_t> captures;
void mag_render_main_capture_submission(const ppu_context*, uint64_t occurrence) noexcept { captures.push_back(occurrence); }
static MagRenderV212RootInput decoded{};
extern "C" uint32_t mag_render_adapter_v212_root_input(uint32_t kind, const uint8_t* block, uint32_t bytes,
                                                       MagRenderV212RootInput* out) {
    calls.push_back("decode");
    if (kind != MAG_RENDER_V212_RUN_MAIN || bytes != 0x50 || !block || !out) return 3;
    // The stand-in checks one field: the cursor the harness wrote at +4.
    if (block[4] != 0x00 || block[5] != 0x12) return 70;
    *out = decoded;
    out->refusal = root_refusal;
    return root_refusal;
}

constexpr uint32_t JOB = 0x20000, USER = 0x21000, MAIN = 0x1769730, MARKER = 0x2f000, PASS = 0x2f0b0;
constexpr uint32_t MAIN_QUEUE = 0x30000, MAIN_SPURS = 0x31000;
static ppu_context ctx{};
static void build(uint32_t type = MAIN) {
    std::memset(memory, 0, sizeof memory);
    put32(MAIN + 0x9c, MAIN_QUEUE);
    put32(MAIN_QUEUE + 4, MAIN_SPURS);
    put32(MAIN_QUEUE + 8, 6);
    put32(JOB + 0x288, type);
    put32(JOB + 0x28c, USER);
    put32(USER + 4, 0x00120400);
    decoded.ring_start = 0x120000;
    decoded.cursor = 0x120400;
    decoded.ring_bytes = 0x10000;
    decoded.put_address = 0x130000;
    decoded.reference_address = 0x130004;
    decoded.state_address = 0x130008;
    decoded.epoch_address = 0x130018;
    decoded.fence_table_address = 0x13001c;
    // The pass record names itself; its bank table (+0x208) holds seventeen synthetic IO offsets.
    put32(PASS + 0x1fc, PASS);
    for (uint32_t slot = 0; slot < 17; ++slot) put32(PASS + 0x208 + 4 * slot, 0x700000 + 0x100 * slot);
    ctx = ppu_context{};
    ctx.gpr[2] = 0x15eca10; ctx.gpr[3] = type; ctx.gpr[4] = JOB; ctx.gpr[5] = 5;
    ctx.gpr[19] = PASS; ctx.gpr[25] = MARKER; ctx.thread_id = 41;
}
static bool submit() { return mag_render_main_submission(&ctx); }
static bool armed_submit() {
    ctx.lr = 0x1b7d74;
    MagRenderMainSubmissionArm arm(&ctx);
    return submit();
}

/* Main's four sort jobs (tickets 28..31) on one job queue, as the cohort's Submit seam sees them:
 * the queue container records tickets in its own array 3, whose eight lanes sit at the lane block
 * +0x70 (0: highest pushed, 1..7: completion marks, 0xFFFF while a worker is idle). */
constexpr uint32_t QUEUE = 0x24000, LANE_BLOCK = 0x24100, LANES = LANE_BLOCK + 0x70, SPURS = 0x24400, WID = 10;
constexpr uint64_t SORT_LR[4] = {0x1abd74, 0x1abe74, 0x1abf74, 0x1ac074};
static uint32_t sort_job(unsigned i) { return 0x22000 + 0x300 * i; }
static uint32_t sort_user(unsigned i) { return 0x23000 + 0x100 * i; }
[[maybe_unused]] static void set_lanes(uint16_t pushed, uint16_t done) {
    put16(LANES, pushed);
    put16(LANES + 2, done);
    for (unsigned n = 2; n < 8; ++n) put16(LANES + 2 * n, 0xffff);
}
[[maybe_unused]] static void sorts(uint16_t done) {
    put32(QUEUE, LANE_BLOCK); put32(QUEUE + 4, SPURS); put32(QUEUE + 8, WID);
    put32(QUEUE + 0x28, QUEUE); put32(QUEUE + 0x2c, 3);
    set_lanes(31, done);
    for (unsigned i = 0; i < 4; ++i) {
        put32(sort_job(i) + 0x288, 0x1769c10); put32(sort_job(i) + 0x28c, sort_user(i));
        put32(sort_user(i) + 0xc, i); put32(sort_user(i) + 0x14, 0);
        put16(sort_job(i) + 0x2a0, uint16_t(28 + i)); put32(sort_job(i) + 0x2a4, QUEUE);
    }
}
/* One Main phase: the sort submissions of the shards in `shards` (in that order), `between`,
 * then the flush submission. */
static std::function<void()> between;
[[maybe_unused]] static bool sorted_submit(std::vector<unsigned> shards = {0, 1, 2, 3}) {
    ctx.lr = 0x1b7d74;
    MagRenderMainSubmissionArm arm(&ctx);
    for (unsigned i : shards) mag_render_main_submission_submitted(&ctx, SORT_LR[i], sort_job(i), 5);
    if (between) between();
    return submit();
}

#ifdef OWN
/* The game's single-job return: the stub hands on through a trampoline. */
static uint64_t return_lr = 0, return_r4 = 0;
static bool return_fails = false;
static void returned(void* c) {
    if (!return_fails) put32(static_cast<ppu_context*>(c)->gpr[4] + 0x288, 0);
    calls.push_back("returned");
}
void func_00B7F874(ppu_context* c) { return_lr = c->lr; return_r4 = c->gpr[4]; g_trampoline_fn = returned; }

/* Main's worker owner, at link time. */
static int create_status = 0, reserve_status = 0;
[[maybe_unused]] static int import_reserve_status = 0;
static unsigned creates = 0;
MagRenderMainOwner::~MagRenderMainOwner() {}
MagRenderMainOwnerStats MagRenderMainOwner::stats() const noexcept {
    MagRenderMainOwnerStats result{};
    result.receipts = 7;
    result.gpu_completed = 3;
    result.gpu_failed = 1;
    result.terminal_declines = 3;
    return result;
}
MagRenderMainOutcome MagRenderMainOwner::create(uint64_t vm, uint32_t draws, uint64_t bytes) noexcept {
    CHECK(draws == 4096);
#ifdef PACKET
    CHECK(bytes == (uint64_t(256) << 20));
#else
    CHECK(bytes == (uint64_t(32) << 20));
#endif
    ++creates; calls.push_back("create:" + std::to_string(vm));
    if (create_status == -2) return {MagRenderMainStatus::BorrowOwnerFailed, -2};  // the native owner is off
    return {create_status ? MagRenderMainStatus::CreateFailed : MagRenderMainStatus::Ok, create_status};
}
MagRenderMainOutcome MagRenderMainOwner::start_receipt_thread(uint32_t) noexcept { return {MagRenderMainStatus::Ok, 0}; }
MagRenderMainOutcome MagRenderMainOwner::reserve(const MagRenderMainImport* imports, uint32_t count, uint64_t* ticket,
                                                 MagRenderClientReceipt*, const uint64_t* generations) noexcept {
    calls.push_back(count ? "reserve-imported" : "reserve");
#ifndef PACKET
    CHECK(!imports && !count && !generations);
#else
    CHECK(!count == !generations);
    if (count) {
        CHECK(imports && count == 1 && imports[0].image == 0 && imports[0].required_planes == 1);
        CHECK(imports[0].source_key == 5 && imports[0].surface == 3);
        // Reserved at the generation the surface was resolved at.
        CHECK(generations && generations[0] == 1003);
        if (import_reserve_status) return {MagRenderMainStatus::Refused, import_reserve_status};
    }
#endif
    if (!count && reserve_status) return {MagRenderMainStatus::Refused, reserve_status};
    *ticket = 31;
    return {MagRenderMainStatus::Ok, 0};
}
static uint64_t host_life = 7;
uint64_t MagRenderMainOwner::host_lifetime() const noexcept { return host_life; }
MagRenderMainOutcome MagRenderMainOwner::decline(uint64_t ticket) noexcept {
    calls.push_back("decline:" + std::to_string(ticket)); return {MagRenderMainStatus::Ok, 0};
}
MagRenderMainOutcome MagRenderMainOwner::abandon(uint64_t ticket) noexcept {
    calls.push_back("abandon:" + std::to_string(ticket)); return {MagRenderMainStatus::Ok, 0};
}

/* The host terminal I/O: a scripted result, and a watch report before or after it. */
static uint32_t terminal_status = MAG_RENDER_TERMINAL_PUBLISHED;
static int report_before = 1, report_status = RSX_NATIVE_WATCH_ARRIVED, pending_override = -1;
static bool report_before_arm = false;
static MagRenderTerminalBinding last_binding{};
static MagRenderV212StreamInput last_input{};
MagRenderV212StreamResult mag_render_terminal_io_run_v212(const MagRenderTerminalBinding& b,
                                                          const MagRenderV212StreamInput& input,
                                                          bool* report_pending) noexcept {
    calls.push_back("terminal");
    last_binding = b; last_input = input;
    // Retirement may happen immediately on registration, before the first PUT.
    if (report_before_arm) b.watched(b.consume_userdata, nullptr, report_status);
    if (b.armed) b.armed(b.consume_userdata, 88);
    if (report_before) b.watched(b.consume_userdata, nullptr, report_status);
    MagRenderV212StreamResult r{};
    r.status = terminal_status;
    // A report already made, or (when published) one still to come.
    *report_pending = pending_override >= 0 ? pending_override != 0
                                            : report_before || terminal_status == MAG_RENDER_TERMINAL_PUBLISHED;
    r.detail = 57;
    return r;
}
static void report_now(int status) { last_binding.watched(last_binding.consume_userdata, nullptr, status); }
#endif

#ifdef PACKET
static bool complete_on_wake = false;
#endif
#ifdef OWN
/* The SPURS ready-count store: the sort wait repeats it, and an owned Main gives the job
 * queue's wake. Recorded, scripted, and optionally (packet builds) the sort jobs complete in
 * response. */
struct CellSpurs;
static int32_t wake_status = 0;
static unsigned wakes = 0, sort_wakes = 0;
static uint64_t wake_args[3] = {};
extern "C" int32_t cellSpursReadyCountStore(CellSpurs* spurs, uint32_t workload, uint32_t value) {
    if (workload == WID) {
        ++sort_wakes;
        CHECK(uintptr_t(spurs) == SPURS && value == 5);
    } else ++wakes;
    wake_args[0] = uint64_t(reinterpret_cast<uintptr_t>(spurs)); wake_args[1] = workload; wake_args[2] = value;
#ifdef PACKET
    if (complete_on_wake) set_lanes(31, 31);
#endif
    return wake_status;
}
#endif
#ifdef PACKET

/* The 2.12 Main window's C ABI: a scripted preparation, imports and commit. PREPARE_CODE
 * scripts the first preparations' code (the empty-Main scenarios). */
static uint32_t prepare_code = std::getenv("PREPARE_CODE") ? uint32_t(std::atoi(std::getenv("PREPARE_CODE"))) : 0;
static uint32_t prepare_reason = 0;
static bool commit_calls_back = true;
/* The ABI version of the descriptor the packet handle hands over: 3, or 5 for a packet with
 * depth-colour steps. */
static uint32_t commit_abi = 3;
static MagRenderMainStatus commit_status = MagRenderMainStatus::Ok;
static MagRenderV212MainInput last_main{};
constexpr uint64_t HANDLE = 77;
/* The boundary: three methods, the registers the runtime reports (or its status), the
 * prediction each preparation was given, and the window's verdict on arrival. */
static const uint32_t METHODS[3] = {0x304, 0xa6c, 0x1a00};
static uint32_t registers[3] = {1, 0x203, 0x40};
static int register_status = 0;
static unsigned register_reads = 0;
static std::vector<uint32_t> last_prediction;
static uint32_t verify_code = 0;
extern "C" int rsx_draw_engine_native_registers(const uint32_t* methods, uint32_t* values, uint32_t count) {
    ++register_reads;
    CHECK(count == 3 && std::memcmp(methods, METHODS, sizeof METHODS) == 0);
    if (register_status) return register_status;
    std::memcpy(values, registers, sizeof registers);
    return 0;
}
extern "C" uint32_t mag_render_adapter_v212_inherited_methods(uint32_t* out, uint32_t capacity) {
    CHECK(capacity >= 3);
    std::memcpy(out, METHODS, sizeof METHODS);
    return 3;
}
extern "C" uint32_t mag_render_adapter_v212_main_verify(uint64_t handle, const uint32_t* values, uint32_t count) {
    calls.push_back("verify:" + std::to_string(handle));
    CHECK(handle == HANDLE && count == 3 && std::memcmp(values, registers, sizeof registers) == 0);
    return verify_code;
}
extern "C" uint32_t mag_render_adapter_v212_inherited_same(const uint32_t* previous, const uint32_t* current,
                                                           uint32_t count) {
    CHECK(count == 3);
    return std::memcmp(previous, current, 3 * sizeof *current) ? MAG_RENDER_V212_MAIN_INHERITED_MISMATCH : 0;
}
/* The runtime's located-range accessor: local memory at LOCAL_EA for LOCAL_BYTES, and I/O pages
 * 2 and 5 mapped; nothing at all while gcm_ready is clear. */
constexpr uint32_t LOCAL_EA = 0xc0000000u, LOCAL_BYTES = 0x0f000000u;
static int gcm_ready = 1;
extern "C" int32_t cellGcmNativeReadLocatedRange(uint32_t location, uint32_t offset, uint32_t requested,
                                                 uint32_t* ea, uint32_t* bytes) {
    if (!gcm_ready || !requested || uint64_t(offset) + requested > (uint64_t(1) << 32)) return -1;
    if (location == 0) {
        if (uint64_t(offset) + requested > LOCAL_BYTES) return -1;
        *ea = LOCAL_EA + offset;
        *bytes = requested;
        return 0;
    }
    const uint32_t page = offset >> 20, within = offset & 0xfffff;
    if (location != 1 || (page != 2 && page != 5)) return -1;
    *ea = 0x30000000u + (page << 20) + within;
    *bytes = 0x100000u - within < requested ? 0x100000u - within : requested;
    return 0;
}
/* The texture counters and the reset, at link time. */
static unsigned texture_resets = 0;
extern "C" uint32_t mag_render_adapter_v212_main_texture_stats(MagRenderV212TextureStats* out) {
    if (!out) return 0;
    *out = MagRenderV212TextureStats{};
    out->windows = 3; out->local_maps = 3; out->uploaded = 5; out->decodes = 4;
    out->snapshot_reads = 6; out->content_hits = 2; out->entries = 4; out->resident_bytes = 4096; out->declines = 2;
    return 1;
}
extern "C" uint32_t mag_render_adapter_v212_main_texture_declines(char* out, uint32_t capacity) {
    static const char list[] = "format:1,unreadable:1";
    if (out && capacity) std::snprintf(out, capacity, "%s", list);
    return sizeof list - 1;
}
extern "C" uint32_t mag_render_adapter_v212_main_reset_textures(void) { ++texture_resets; return 0; }
/* The omission diagnostic, at link time: on, one packet that left two items out. */
extern "C" uint32_t mag_render_adapter_v212_main_omitted(MagRenderV212OmittedStats* stats, char* out,
                                                         uint32_t capacity) {
    static const char list[] = "DirectGeometry:1,UnsupportedGeometry:1";
    if (stats) *stats = MagRenderV212OmittedStats{1, 0, 1, 2};
    if (out && capacity) std::snprintf(out, capacity, "%s", list);
    return sizeof list - 1;
}
static std::vector<uint32_t> last_io;
/* The surface resolver, at link time: only its identity and its userdata are checked here
 * (tests/test_render_main_targets.py runs it). */
static const MagRenderMainSurfaceOps stub_ops{};
const MagRenderMainSurfaceOps& mag_render_main_surface_ops() noexcept { return stub_ops; }
extern "C" int32_t mag_render_main_resolve_surface(void*, const MagRenderV212SurfaceKey*,
                                                   MagRenderV212ResolvedSurface*) noexcept {
    return MAG_RENDER_V212_RESOLVE_ABSENT;
}
extern "C" uint32_t mag_render_adapter_v212_main_prepare_with_surfaces(const MagRenderV212MainInput* input,
                                                                       MagRenderV212GuestRead read, void* userdata,
                                                                       MagRenderV212SurfaceResolve resolve,
                                                                       void* resolve_userdata,
                                                                       MagRenderV212MainResult* out) {
    calls.push_back(resolve ? "prepare" : "prepare-unresolved");
    // The resolver borrows under the owner's lifetime, with the runtime's calls.
    if (resolve) {
        const auto* resolver = static_cast<const MagRenderMainSurfaceResolver*>(resolve_userdata);
        CHECK(resolve == mag_render_main_resolve_surface && resolver && resolver->ops == &stub_ops &&
              resolver->owner_lifetime == host_life);
    }
    last_main = *input;
    last_prediction.assign(input->inherited, input->inherited + input->inherited_count);
    CHECK(!input->inherited == !input->inherited_count && !input->reserved);
    // The address map is read during the call only.
    last_io.assign(input->io_pages, input->io_pages + input->io_page_count);
    CHECK(!input->io_pages == !input->io_page_count && !input->map_reserved);
    // The reader copies guest bytes and refuses outside the guest.
    uint8_t probe[4] = {};
    CHECK(read(userdata, USER + 4, 4, probe) == 0 && probe[1] == 0x12);
    CHECK(read(userdata, 0x8, 4, probe) != 0 && read(userdata, sizeof memory - 2, 4, probe) != 0);
    *out = MagRenderV212MainResult{};
    out->code = prepare_code;
    out->packet_reason = prepare_reason;
    out->cohort_items = 6;
    out->copied_bytes = 4097;
    out->draws = prepare_code ? 0 : 9;
    out->imports = prepare_code ? 0 : 1;
    out->handle = prepare_code ? 0 : HANDLE;
    return prepare_code;
}
extern "C" uint32_t mag_render_adapter_v212_main_last_decline(char* out, uint32_t capacity) {
    static const char detail[] = "2.12 Main declined (Stub): record word +0x1c = 0x0";
    if (out && capacity) std::snprintf(out, capacity, "%s", detail);
    return sizeof detail - 1;
}
extern "C" uint32_t mag_render_adapter_v212_main_imports(uint64_t handle, void* out, uint32_t capacity) {
    CHECK(handle == HANDLE);
    const MagRenderMainImport import{0, 1, 5, 3, 0};
    if (capacity) std::memcpy(out, &import, sizeof import);
    return 1;
}
extern "C" uint32_t mag_render_adapter_v212_main_import_generations(uint64_t handle, uint64_t* out,
                                                                    uint32_t capacity) {
    CHECK(handle == HANDLE);
    if (capacity) out[0] = 1003;
    return 1;
}
extern "C" uint32_t mag_render_adapter_v212_main_surface_declines(uint64_t* out, uint32_t capacity) {
    for (uint32_t i = 0; i < capacity; ++i) out[i] = i == 10 ? 2 : 0;
    return MAG_RENDER_V212_SURFACE_REASONS;
}
extern "C" uint32_t mag_render_adapter_v212_main_commit(uint64_t handle, MagRenderV212PacketCommit commit,
                                                        void* userdata, int32_t* status) {
    calls.push_back("commit:" + std::to_string(handle));
    if (!commit_calls_back) return MAG_RENDER_V212_MAIN_UNKNOWN_HANDLE;
    static uint32_t desc[2] = {3, 0};
    desc[0] = commit_abi;
    *status = commit(userdata, desc);
    return 0;
}
extern "C" uint32_t mag_render_adapter_v212_main_release(uint64_t handle) {
    calls.push_back("release:" + std::to_string(handle));
    return 1;
}
/* The host bridge's arrival order, at link time: whether the native backend took it, and the
 * runtime's scripted answers to arm and take. */
static int arrival_active = 0, arrival_arm_status = 0, arrival_take_status = 0;
static bool report_during_arm = false;
extern "C" int mag_render_frontend_arrival_active(void) { return arrival_active; }
extern "C" int mag_render_frontend_arrival_arm(uint64_t cookie) {
    calls.push_back("arrival-arm:" + std::to_string(cookie));
    if (report_during_arm) report_now(report_status);
    return arrival_arm_status;
}
extern "C" int mag_render_frontend_arrival_take(uint64_t cookie) {
    calls.push_back("arrival-take:" + std::to_string(cookie));
    return arrival_take_status;
}
extern "C" int mag_render_frontend_arrival_disarm(uint64_t cookie) {
    calls.push_back("arrival-disarm:" + std::to_string(cookie));
    return -3;
}
static size_t at(const std::string& call) {
    for (size_t i = 0; i < calls.size(); ++i) if (calls[i] == call) return i;
    return calls.size();
}
MagRenderMainOutcome MagRenderMainOwner::commit(uint64_t ticket, const MagRenderScenePacketV3Desc* packet,
                                                MagRenderClientReceipt*) noexcept {
    calls.push_back("owner-commit:" + std::to_string(ticket));
    CHECK(packet != nullptr);
    return {commit_status, commit_status == MagRenderMainStatus::Ok ? 0 : -3};
}
MagRenderMainOutcome MagRenderMainOwner::commit_v5(uint64_t ticket, const MagRenderScenePacketV5Desc* packet,
                                                   MagRenderClientReceipt*) noexcept {
    calls.push_back("owner-commit5:" + std::to_string(ticket));
    CHECK(packet != nullptr);
    return {commit_status, commit_status == MagRenderMainStatus::Ok ? 0 : -3};
}
#endif

[[maybe_unused]] static bool contains(const std::string& call) {
    for (const auto& c : calls) if (c == call) return true;
    return false;
}
static size_t occurrences(const std::string& call) {
    size_t n = 0;
    for (const auto& c : calls) n += c == call;
    return n;
}

int main(int argc, char** argv) {
    const std::string scenario = argc > 1 ? argv[1] : "";
    if (scenario == "switch-off") {
        enabled = 0; build(); sorts(31);
        CHECK(!armed_submit());
        CHECK(!sorted_submit());
        mag_render_main_submission_queue_reset(QUEUE, 3, false);
        const auto s = mag_render_main_submission_stats();
        CHECK(s.calls == 0 && s.arms == 0 && calls.empty());
        CHECK(s.sort_recorded == 0 && s.sort_rejected == 0 && s.sort_reset_hits == 0);
    } else if (scenario == "cutover-off") {
        build(); sorts(31);
        CHECK(!armed_submit());
        between = [] { mag_render_main_submission_queue_reset(QUEUE, 3, false); };
        CHECK(!sorted_submit());
        const auto s = mag_render_main_submission_stats();
        CHECK(s.calls == 2 && s.cutover_off == 2 && s.arms == 2 && calls.empty());
        CHECK(s.sort_recorded == 0 && s.sort_rejected == 0 && s.sort_reset_hits == 0);
        CHECK(s.sort_confirmed + s.sort_shape + s.sort_stale + s.sort_wake_failed + s.sort_timeout == 0);
    } else if (scenario == "sorts-without-packet") {
        // Without the packet build the Submit and Reset seams record nothing.
        build(); sorts(31);
        between = [] { mag_render_main_submission_queue_reset(QUEUE, 3, false); };
        sorted_submit();
        const auto s = mag_render_main_submission_stats();
        CHECK(s.sort_recorded == 0 && s.sort_reset_hits == 0 && s.sort_confirmed + s.sort_shape == 0);
    } else if (scenario == "refusals") {
        build();
        CHECK(!submit());  // outside the Main phase
        ctx.lr = 0x1b3b50;
        { MagRenderMainSubmissionArm other(&ctx); CHECK(!submit()); }  // another caller arms nothing
        ctx.gpr[2] = 0x15eca14; CHECK(!armed_submit()); ctx.gpr[2] = 0x15eca10;
        ctx.gpr[4] = 0x8; CHECK(!armed_submit()); ctx.gpr[4] = JOB;
        ctx.gpr[3] = 0x1769800; CHECK(!armed_submit());
        build(0x1769800); CHECK(!armed_submit());
        build(); put32(JOB + 0x28c, 0x10); CHECK(!armed_submit());
        build(); put32(USER + 4, 0); CHECK(!armed_submit());
        const auto s = mag_render_main_submission_stats();
        CHECK(s.calls == 8 && s.arms == 6);
        CHECK(s.not_armed == 2 && s.toc == 1 && s.job_range == 1 && s.job_type == 1 && s.not_main == 1);
        CHECK(s.user_range == 1 && s.root_input == 1 && s.last_root_refusal == 70);
        CHECK(occurrences("decode") == 1);
        // A nested arm on the same context stays armed until the outer one ends.
        build();
        ctx.lr = 0x1b7e68;
        {
            MagRenderMainSubmissionArm outer(&ctx);
            { ctx.lr = 0x1b7d74; MagRenderMainSubmissionArm inner(&ctx); }
            CHECK(mag_render_main_submission_stats().arms == 8);
            submit();
#ifdef PACKET
            CHECK(last_main.pass_occurrence == 7 && last_main.pass_occurrence == captures.back());
#endif
        }
        CHECK(mag_render_main_submission_stats().not_armed == 2);
    } else if (scenario == "invalid-storage") {
        // Adjacent spans are fine, but each must fit in the VM and stay
        // separate even when the overlapping word would be written last.
        build(); decoded.put_address = decoded.cursor;
        CHECK(!armed_submit());
        build(); decoded.epoch_address = decoded.state_address + 12;
        CHECK(!armed_submit());
        build(); decoded.reference_address = decoded.fence_table_address + 60;
        CHECK(!armed_submit());
        build(); decoded.state_address = sizeof memory - 12;
        CHECK(!armed_submit());
        build(); decoded.epoch_address = sizeof memory;
        CHECK(!armed_submit());
        build(); decoded.fence_table_address = 4;
        CHECK(!armed_submit());
        build(); decoded.ring_bytes = sizeof memory;
        CHECK(!armed_submit());
        const auto s = mag_render_main_submission_stats();
        CHECK(s.root_input == 7 && s.last_root_refusal == MAG_RENDER_TERMINAL_DETAIL_INPUT);
        CHECK(!contains("terminal") && !contains("returned") && !contains("create:9"));
        build();
        CHECK(armed_submit());
    } else if (scenario == "capture-hand-off") {
        // Every submission with the switch on reaches the captures first, cutover or not, with the
        // arm's occurrence inside an armed Main phase and 0 outside one.
        enabled = 0; build();
        CHECK(!armed_submit() && captures.empty());
        enabled = 1;
        CHECK(!submit());
        armed_submit();
        armed_submit();
        CHECK((captures == std::vector<uint64_t>{0, 1, 2}));
    } else if (scenario == "native-owner-env") {
        const char* value = std::getenv("PS3RECOMP_RSX_NATIVE_OWNER");
        const char* order = std::getenv("MAG_RENDER_VULKAN_RESERVED_COMMIT");
        const char* arrival = std::getenv("MAG_RENDER_MAIN_ARRIVAL_COMMIT");
        std::fprintf(stderr, "native-owner=%s reserved-commit=%s arrival-commit=%s\n", value ? value : "(unset)",
                     order ? order : "(unset)", arrival ? arrival : "(unset)");
#ifndef OWN
    } else if (scenario == "compiled-out") {
        build();
        CHECK(!armed_submit());
        const auto s = mag_render_main_submission_stats();
        CHECK(s.compiled_out == 1 && s.owned == 0 && vm_read32(JOB + 0x288) == MAIN);
#else
    } else if (scenario == "owned") {
        build();
        CHECK(armed_submit());
        // The job went back through the game's return path, from the submit's return address.
        CHECK(return_lr == 0x1ad8bc && return_r4 == JOB && vm_read32(JOB + 0x288) == 0 && !g_trampoline_fn);
        CHECK(last_input.abi_version == MAG_RENDER_V212_STREAM_INPUT_ABI && last_input.struct_bytes == sizeof last_input);
        CHECK(last_input.kind == MAG_RENDER_V212_RUN_MAIN);
        // No counter additions: an owned Main reproduces none of its reference effects. It writes
        // its closing state with the restore bank and the nine end-of-Main banks (slots 7 to 16).
        CHECK(last_input.flags == (MAG_RENDER_V212_FLAG_WATCH | MAG_RENDER_V212_FLAG_MAIN_TAIL));
        for (uint32_t i = 0; i < 10; ++i) CHECK(last_input.main_tail[i] == 0x700000 + 0x100 * (7 + i));
        CHECK(last_input.user_block[5] == 0x12 && last_input.max_flips == 4);
        CHECK(last_input.chunk_limit == 8192 && last_input.wrap_threshold == 8320 && last_input.state_limit == 0x1fec);
        for (unsigned i = 0; i < 4; ++i) CHECK(last_input.main_counters[i] == 0);
        CHECK(last_binding.vm_identity == 9 && last_binding.source_observation == 1 && last_binding.watched);
        CHECK(!last_binding.consume);
        // An empty Main takes no native position: nothing is reserved, declined or abandoned,
        // and the watch's report resolves the slot locally.
        CHECK(contains("create:9") && !contains("reserve") && !contains("decline:") && !contains("abandon:"));
        // A later report for the same position does nothing.
        report_now(RSX_NATIVE_WATCH_EXPIRED);
        const auto s = mag_render_main_submission_stats();
        CHECK(s.owned == 1 && s.jobs_returned == 1 && s.watch_arrived == 1 && s.watch_expired == 1);
        CHECK(s.local_resolved == 1 && s.position_declines == 0 && s.position_abandons == 0);
        // The next update reuses the owner.
        build();
        CHECK(armed_submit() && creates == 1);
    } else if (scenario == "owned-unnamed-pass") {
        // A pass record that does not name itself gives no banks: the terminal refuses the zeros.
        build();
        put32(PASS + 0x1fc, 0);
        CHECK(armed_submit());
        CHECK(last_input.flags == (MAG_RENDER_V212_FLAG_WATCH | MAG_RENDER_V212_FLAG_MAIN_TAIL));
        for (uint32_t i = 0; i < 10; ++i) CHECK(last_input.main_tail[i] == 0);
        build();
        ctx.gpr[19] = 0x100000000ull + PASS;
        CHECK(armed_submit());
        for (uint32_t i = 0; i < 10; ++i) CHECK(last_input.main_tail[i] == 0);
    } else if (scenario == "report-later") {
        build();
        report_before = 0;
        CHECK(armed_submit());
        CHECK(mag_render_main_submission_stats().local_resolved == 0);
        report_now(RSX_NATIVE_WATCH_SKIPPED);
        CHECK(mag_render_main_submission_stats().local_resolved == 1);
        CHECK(mag_render_main_submission_stats().watch_skipped == 1 && !contains("decline:"));
    } else if (scenario == "declined") {
        report_before = 0;
        build();
        terminal_status = MAG_RENDER_TERMINAL_DECLINED;
        CHECK(!armed_submit());
        CHECK(vm_read32(JOB + 0x288) == MAIN && return_r4 == 0);
        build();
        terminal_status = MAG_RENDER_TERMINAL_WAITING;
        CHECK(!armed_submit());
        CHECK(!contains("abandon:") && !contains("decline:"));
        const auto s = mag_render_main_submission_stats();
        CHECK(s.terminal_declined == 1 && s.terminal_waiting == 1 && s.local_resolved == 2);
        CHECK(s.last_terminal_detail == 57 && !s.session_latched);
    } else if (scenario == "failed") {
        report_before = 0;
        build();
        terminal_status = MAG_RENDER_TERMINAL_FAILED;
        CHECK(armed_submit());
        CHECK(vm_read32(JOB + 0x288) == 0 && mag_render_main_submission_stats().local_resolved == 1);
        build();
        CHECK(!armed_submit());
        const auto s = mag_render_main_submission_stats();
        CHECK(s.terminal_failed == 1 && s.session_latched && s.latched == 1 && s.jobs_returned == 1);
        CHECK(occurrences("terminal") == 1);
#ifdef PACKET
        // The latched session drops its cached texture images.
        CHECK(texture_resets == 1);
#endif
    } else if (scenario == "failed-while-reported") {
        build();
        terminal_status = MAG_RENDER_TERMINAL_FAILED;
        CHECK(armed_submit());
        // The report claimed the position first: resolved once.
        CHECK(mag_render_main_submission_stats().local_resolved == 1 && !contains("abandon:"));
    } else if (scenario == "failed-report-running") {
        // The cancel was refused because the report is running; it has not claimed
        // the position yet. The host leaves the slot to it.
        build();
        report_before = 0;
        terminal_status = MAG_RENDER_TERMINAL_FAILED;
        pending_override = 1;
        CHECK(armed_submit());
        CHECK(mag_render_main_submission_stats().local_resolved == 0);
        report_now(RSX_NATIVE_WATCH_ARRIVED);
        CHECK(mag_render_main_submission_stats().local_resolved == 1);
    } else if (scenario == "owner-refusals") {
        build();
        cohort_vm = 0;
        CHECK(!armed_submit());
        cohort_vm = 9;
        create_status = -5;
        for (int i = 0; i < 10; ++i) CHECK(!armed_submit());
        CHECK(creates == 8);
        auto s = mag_render_main_submission_stats();
        CHECK(s.no_vm == 1 && s.owner == 10 && s.last_owner_status == uint32_t(MagRenderMainStatus::CreateFailed) &&
              s.last_owner_detail == -5);
    } else if (scenario == "owner-switch-off") {
        build();
        create_status = -2;
        CHECK(!armed_submit());
        const auto s = mag_render_main_submission_stats();
        CHECK(s.last_owner_status == uint32_t(MagRenderMainStatus::BorrowOwnerFailed) && s.last_owner_detail == -2);
    } else if (scenario == "reserve-refused") {
        // An empty Main never asks the worker for a position, so a worker that would refuse one
        // cannot stop it.
        build();
        reserve_status = -4;
        CHECK(armed_submit());
        const auto s = mag_render_main_submission_stats();
        CHECK(s.reserve == 0 && s.owned == 1 && !contains("reserve"));
    } else if (scenario == "queue-wake") {
        // The skipped push would wake its queue's workload: an owned Main gives that wake, with the
        // submit's count (r5), for the SPURS and workload its module's queue object names.
        build();
        CHECK(armed_submit());
        CHECK(wakes == 1 && wake_args[0] == MAIN_SPURS && wake_args[1] == 6 && wake_args[2] == 5);
        auto s = mag_render_main_submission_stats();
        CHECK(s.queue_wakes == 1 && s.queue_wake_failed == 0);
        // A declined terminal runs the original submit, which gives its own wake.
        build();
        terminal_status = MAG_RENDER_TERMINAL_DECLINED;
        CHECK(!armed_submit() && wakes == 1);
    } else if (scenario == "wake-invalid") {
        build(); put32(MAIN + 0x9c, 0);
        CHECK(!armed_submit());
        build(); put32(MAIN_QUEUE + 4, MAIN_SPURS + 1);
        CHECK(!armed_submit());
        build(); put32(MAIN_QUEUE + 8, 16);
        CHECK(!armed_submit());
        build(); ctx.gpr[5] = 256;
        CHECK(!armed_submit());
        build(); ctx.gpr[5] = 0;
        CHECK(!armed_submit());
        CHECK(!wakes && !creates && !contains("terminal") && !contains("returned"));
        CHECK(mag_render_main_submission_stats().wake_invalid == 5);
        build();
        CHECK(armed_submit() && wakes == 1);
    } else if (scenario == "wake-failed" || scenario == "return-failed") {
        build();
        return_fails = scenario == "return-failed";
        wake_status = return_fails ? 0 : -17;
        CHECK(armed_submit() && wakes == 1 && contains("returned"));
        build();
        CHECK(!armed_submit() && wakes == 1 && occurrences("terminal") == 1);
        const auto s = mag_render_main_submission_stats();
        CHECK(s.session_latched && s.latched == 1 && s.owned == 1);
        CHECK(s.job_return_failed == unsigned(return_fails) && s.queue_wake_failed == unsigned(!return_fails));
        CHECK(s.last_wake_status == wake_status);
#ifdef PACKET
        CHECK(texture_resets == 1);
#endif
    } else if (scenario == "unarmed") {
        // Without its arm file the cutover owns nothing: the original submit runs.
        build();
        CHECK(!armed_submit());
        const auto s = mag_render_main_submission_stats();
        CHECK(s.cutover_unarmed == 1 && s.owned == 0 && !contains("create:9") && vm_read32(JOB + 0x288) == MAIN);
#endif
#ifdef PACKET
    } else if (scenario == "packet-commit") {
        build();
        CHECK(armed_submit());
        // The window saw the held submission's own inputs.
        CHECK(last_main.abi_version == MAG_RENDER_V212_MAIN_ABI && last_main.struct_bytes == sizeof last_main);
        CHECK(last_main.user_block == USER && last_main.marker_base == MARKER && last_main.pass == PASS);
        CHECK(last_main.flags == 0 && last_main.vm == 9 && last_main.ppu_owner == 41);
        CHECK(last_main.invocation == last_binding.source_observation && last_main.publication == last_main.invocation);
        CHECK(last_main.pass_occurrence == 1);
        // The RSX address map: local memory's base and mapped size, and every I/O page.
        CHECK(last_main.local_address == LOCAL_EA && last_main.local_size == LOCAL_BYTES);
        CHECK(last_io.size() == MAG_RENDER_V212_IO_PAGES && last_io[2] == 0x30200000u && last_io[5] == 0x30500000u);
        unsigned mapped = 0;
        for (uint32_t page : last_io) mapped += page != MAG_RENDER_V212_IO_UNMAPPED;
        CHECK(mapped == 2);
        // The first preparation has no prediction of the inherited state yet.
        CHECK(!last_main.inherited && last_prediction.empty());
        // Reserved with its import, before the terminal; committed once on arrival, after the
        // boundary registers read there confirmed the prediction.
        CHECK(contains("reserve-imported") && !contains("reserve"));
        CHECK(occurrences("commit:77") == 1 && occurrences("owner-commit:31") == 1);
        CHECK(occurrences("verify:77") == 1 && register_reads == 1);
        CHECK(!contains("decline:31") && !contains("release:77") && !contains("abandon:31"));
        CHECK(vm_read32(JOB + 0x288) == 0);
        // No replay: a later report finds the position resolved.
        report_now(RSX_NATIVE_WATCH_ARRIVED);
        CHECK(occurrences("commit:77") == 1 && occurrences("owner-commit:31") == 1);
        const auto s = mag_render_main_submission_stats();
        CHECK(s.owned == 1 && s.commits == 1 && s.packets_prepared == 1 && s.packet_codes[0] == 1);
        CHECK(s.position_declines == 0 && s.packets_released == 0 && s.watch_arrived == 2);
        CHECK(s.prepare_time.calls == 1 && s.reserve_time.calls == 1 && s.commit_time.calls == 1);
        CHECK(s.prepare_time.total_us == s.prepare_time.max_us && s.commit_time.total_us == s.commit_time.max_us);
        CHECK(s.last_copy_bytes == 4097 && s.last_draws == 9 && s.last_imports == 1);
        // Without the arrival order nothing is armed or taken.
        CHECK(!contains("arrival-arm:88") && !contains("arrival-take:88") && !last_binding.armed);
        CHECK(s.arrival_armed + s.arrival_arm_refused + s.arrival_taken + s.arrival_take_refused == 0);
        // The late report reads the boundary too, but its position is gone: no VM, no comparison.
        CHECK(s.boundary_snapshots == 2 && s.boundary_same == 0 && s.predictions_missing == 1);
        CHECK(s.inherited_mismatch == 0 && s.inherited_unreadable == 0);
    } else if (scenario == "packet-prediction") {
        // The boundary an arrival reads is the next preparation's prediction.
        build();
        CHECK(armed_submit());
        registers[1] = 0x201;
        build();
        CHECK(armed_submit());
        CHECK(last_main.inherited_count == 3 && last_prediction == std::vector<uint32_t>({1, 0x203, 0x40}));
        registers[1] = 0x203;
        build();
        CHECK(armed_submit());
        CHECK(last_prediction == std::vector<uint32_t>({1, 0x201, 0x40}));
        const auto s = mag_render_main_submission_stats();
        CHECK(s.predictions_missing == 1 && s.predictions_given == 2 && s.boundary_snapshots == 3);
        CHECK(s.boundary_same == 0 && s.boundary_changed == 2 && s.commits == 3);
    } else if (scenario == "packet-inherited-mismatch") {
        // A boundary that does not confirm the prediction declines the position and drops the packet.
        build();
        verify_code = MAG_RENDER_V212_MAIN_INHERITED_MISMATCH;
        CHECK(armed_submit());
        CHECK(occurrences("verify:77") == 1 && !contains("commit:77") && occurrences("decline:31") == 1);
        CHECK(occurrences("release:77") == 1);
        // A boundary that cannot be read cannot confirm anything: no verify, no commit, and no
        // prediction for the next update.
        build();
        verify_code = 0;
        register_status = -4;
        CHECK(armed_submit());
        CHECK(occurrences("verify:77") == 1 && !contains("commit:77") && occurrences("decline:31") == 2);
        register_status = 0;
        build();
        CHECK(armed_submit());
        CHECK(last_prediction == std::vector<uint32_t>({1, 0x203, 0x40}) && occurrences("commit:77") == 1);
        const auto s = mag_render_main_submission_stats();
        CHECK(s.inherited_mismatch == 1 && s.inherited_unreadable == 1 && s.commits == 1);
        CHECK(s.boundary_snapshot_failed == 1 && s.boundary_snapshots == 2 && s.last_snapshot_status == 0);
        CHECK(s.position_declines == 2 && s.packets_released == 2 && s.owned == 3);
    } else if (scenario == "packet-no-map") {
        // A runtime that maps nothing gives an empty map: no local memory, every page unmapped.
        gcm_ready = 0;
        build();
        CHECK(armed_submit());
        CHECK(last_main.local_address == 0 && last_main.local_size == 0);
        CHECK(last_io.size() == MAG_RENDER_V212_IO_PAGES);
        for (uint32_t page : last_io) CHECK(page == MAG_RENDER_V212_IO_UNMAPPED);
    } else if (scenario == "packet-report-later") {
        build();
        report_before = 0;
        CHECK(armed_submit());
        CHECK(!contains("commit:77"));
        report_now(RSX_NATIVE_WATCH_ARRIVED);
        CHECK(occurrences("owner-commit:31") == 1 && !contains("decline:31"));
    } else if (scenario == "packet-not-arrived") {
        // Every other report declines the position and drops the packet.
        for (int status : {RSX_NATIVE_WATCH_SKIPPED, RSX_NATIVE_WATCH_MISMATCH, RSX_NATIVE_WATCH_EXPIRED,
                           RSX_NATIVE_WATCH_VM_RETIRED}) {
            build();
            report_status = status;
            CHECK(armed_submit());
        }
        CHECK(!contains("commit:77") && occurrences("decline:31") == 4 && occurrences("release:77") == 4);
        const auto s = mag_render_main_submission_stats();
        CHECK(s.owned == 4 && s.commits == 0 && s.position_declines == 4 && s.packets_released == 4);
    } else if (scenario == "packet-no-lifetime") {
        // Without the owner's host lifetime the window gets no resolver; it still runs, and its
        // targets decline by name.
        host_life = 0;
        build();
        prepare_code = MAG_RENDER_V212_MAIN_PACKET_DECLINED;
        CHECK(armed_submit());
        CHECK(contains("prepare-unresolved") && !contains("prepare") && !contains("reserve-imported"));
    } else if (scenario == "packet-declined") {
        // A declined window leaves exactly the empty Main: no native position, resolved locally
        // on arrival, and the submission still owned.
        build();
        prepare_code = 28;
        CHECK(armed_submit());
        build();
        prepare_code = MAG_RENDER_V212_MAIN_PACKET_DECLINED;
        prepare_reason = 7;
        CHECK(armed_submit());
        build();
        prepare_code = 99;
        CHECK(armed_submit());
        CHECK(!contains("reserve") && !contains("reserve-imported"));
        CHECK(!contains("decline:31") && !contains("commit:77") && !contains("release:77"));
        CHECK(mag_render_main_submission_stats().local_resolved == 3);
        const auto s = mag_render_main_submission_stats();
        CHECK(s.owned == 3 && s.jobs_returned == 3 && s.packets_declined == 3 && s.packets_prepared == 0);
        CHECK(s.packet_codes[28] == 1 && s.packet_codes[MAG_RENDER_V212_MAIN_PACKET_DECLINED] == 1);
        CHECK(s.packet_codes[MAG_RENDER_V212_MAIN_CODES - 1] == 1 && s.packet_reasons[7] == 1);
        CHECK(s.last_packet_code == 99 && s.last_cohort_items == 6);
    } else if (scenario == "packet-import-refused") {
        build();
        import_reserve_status = -4;
        CHECK(armed_submit());
        // The packet is released and the run stays an empty Main, with no native position.
        CHECK(contains("reserve-imported") && !contains("reserve") && occurrences("release:77") == 1);
        CHECK(!contains("decline:31") && !contains("commit:77"));
        const auto s = mag_render_main_submission_stats();
        CHECK(s.import_reserve_refused == 1 && s.packets_released == 1 && s.owned == 1 && s.local_resolved == 1);
    } else if (scenario == "import-refusals-logged") {
        // A refused imported reservation names its native detail, bounded.
        import_reserve_status = -2;
        for (int i = 0; i < 20; ++i) {
            build();
            CHECK(armed_submit());
        }
        const auto s = mag_render_main_submission_stats();
        CHECK(s.import_reserve_refused == 20 && s.last_owner_detail == -2);
    } else if (scenario == "packet-arrival-commit") {
        // The arrival order: the watch's cookie is armed before the run publishes, and the arrived
        // report takes the hold started there before it commits into the position.
        arrival_active = 1;
        build();
        CHECK(armed_submit());
        CHECK(last_binding.armed != nullptr);
        CHECK(at("reserve-imported") < at("arrival-arm:88") && at("arrival-arm:88") < at("verify:77"));
        CHECK(at("verify:77") < at("arrival-take:88") && at("arrival-take:88") < at("owner-commit:31"));
        CHECK(occurrences("arrival-take:88") == 1 && occurrences("owner-commit:31") == 1);
        CHECK(!contains("decline:31") && !contains("arrival-disarm:88"));
        // A later report finds the position resolved: nothing is taken again.
        report_now(RSX_NATIVE_WATCH_ARRIVED);
        CHECK(occurrences("arrival-take:88") == 1);
        const auto s = mag_render_main_submission_stats();
        CHECK(s.arrival_armed == 1 && s.arrival_taken == 1 && s.commits == 1);
        CHECK(s.arrival_arm_refused + s.arrival_take_refused + s.arrival_unarmed + s.arrival_disarmed == 0);
    } else if (scenario == "packet-arrival-refused") {
        // A hold the runtime did not start (busy, failed, expired latch): no commit, declined.
        arrival_active = 1;
        arrival_take_status = -6;
        build();
        CHECK(armed_submit());
        CHECK(contains("arrival-take:88") && !contains("owner-commit:31") && occurrences("decline:31") == 1);
        // A watch whose cookie could not be armed is never committed (its batch would have no
        // place): declined at arrival without a take.
        arrival_take_status = 0;
        arrival_arm_status = -2;
        calls.clear();
        build();
        CHECK(armed_submit());
        CHECK(contains("arrival-arm:88") && !contains("arrival-take:88") && !contains("owner-commit:31"));
        CHECK(occurrences("decline:31") == 1);
        const auto s = mag_render_main_submission_stats();
        CHECK(s.arrival_armed == 1 && s.arrival_arm_refused == 1 && s.arrival_take_refused == 1);
        CHECK(s.arrival_unarmed == 1 && s.arrival_taken == 0 && s.commits == 0 && s.position_declines == 2);
        CHECK(s.last_arrival_status == -2);
    } else if (scenario == "packet-arrival-not-arrived") {
        // Any other report, or an arrival whose boundary differs, declines without a take: the
        // runtime starts no hold for those, or abandons the one it started.
        arrival_active = 1;
        for (int status : {RSX_NATIVE_WATCH_MISMATCH, RSX_NATIVE_WATCH_SKIPPED, RSX_NATIVE_WATCH_EXPIRED,
                           RSX_NATIVE_WATCH_VM_RETIRED}) {
            report_status = status;
            build();
            CHECK(armed_submit());
        }
        report_status = RSX_NATIVE_WATCH_ARRIVED;
        verify_code = MAG_RENDER_V212_MAIN_INHERITED_MISMATCH;
        build();
        CHECK(armed_submit());
        CHECK(occurrences("arrival-arm:88") == 5 && !contains("arrival-take:88") && !contains("owner-commit:31"));
        CHECK(occurrences("decline:31") == 5 && !contains("arrival-disarm:88"));
        const auto s = mag_render_main_submission_stats();
        CHECK(s.arrival_armed == 5 && s.arrival_taken == 0 && s.arrival_take_refused == 0 && s.commits == 0);
    } else if (scenario == "packet-arrival-early") {
        // Run both interleavings deterministically, enough times to reuse
        // every slot. A late successful arm must not outlive its watch.
        arrival_active = 1;
        report_before = 0;
        for (unsigned i = 0; i < 12; ++i) {
            report_before_arm = i % 2 == 0;
            report_during_arm = !report_before_arm;
            report_status = report_before_arm ? RSX_NATIVE_WATCH_SKIPPED : RSX_NATIVE_WATCH_VM_RETIRED;
            build();
            CHECK(armed_submit());
        }
        CHECK(occurrences("arrival-arm:88") == 12 && occurrences("arrival-disarm:88") == 12);
        CHECK(occurrences("decline:31") == 12 && occurrences("release:77") == 12);
        CHECK(!contains("arrival-take:88") && !contains("owner-commit:31"));
        report_before_arm = report_during_arm = false;
        report_before = 1;
        report_status = RSX_NATIVE_WATCH_ARRIVED;
        build();
        CHECK(armed_submit() && occurrences("owner-commit:31") == 1);
        const auto s = mag_render_main_submission_stats();
        CHECK(s.watch_skipped == 6 && s.watch_vm_retired == 6 && s.arrival_disarmed == 12);
    } else if (scenario == "packet-arrival-cancelled") {
        // A run that does not publish cancels its watch: the armed cookie is disarmed and the
        // position abandoned, before the original runs.
        arrival_active = 1;
        report_before = 0;
        terminal_status = MAG_RENDER_TERMINAL_DECLINED;
        build();
        CHECK(!armed_submit());
        CHECK(contains("arrival-arm:88") && at("arrival-disarm:88") < at("abandon:31"));
        CHECK(!contains("arrival-take:88") && !contains("owner-commit:31"));
        // A report already made or still running (its cancel refused) is left to the report.
        calls.clear();
        pending_override = 1;
        build();
        CHECK(!armed_submit());
        CHECK(!contains("arrival-disarm:88") && !contains("abandon:31"));
        const auto s = mag_render_main_submission_stats();
        CHECK(s.arrival_armed == 2 && s.arrival_disarmed == 1 && s.position_abandons == 1);
    } else if (scenario == "packet-commit-refused") {
        build();
        commit_status = MagRenderMainStatus::Refused;
        CHECK(armed_submit());
        // The owner declines a definitely refused commit itself.
        build();
        commit_status = MagRenderMainStatus::Indeterminate;
        CHECK(armed_submit());
        CHECK(occurrences("owner-commit:31") == 2 && !contains("decline:31"));
        build();
        commit_status = MagRenderMainStatus::Latched;
        CHECK(armed_submit());
        build();
        commit_calls_back = false;
        CHECK(armed_submit());
        CHECK(occurrences("decline:31") == 2);
        const auto s = mag_render_main_submission_stats();
        CHECK(s.commit_refused == 1 && s.commit_indeterminate == 1 && s.commit_failed == 1 && s.commit_lost == 1);
        CHECK(s.commits == 0 && s.position_declines == 2 && s.owned == 4);
    } else if (scenario == "packet-commit-abi5") {
        // A packet with depth-colour steps is handed over as ABI5 and committed through it.
        commit_abi = 5;
        build();
        CHECK(armed_submit());
        CHECK(occurrences("owner-commit5:31") == 1 && !contains("owner-commit:31") && !contains("decline:31"));
        // A descriptor of any other version is not committed; the position is declined.
        commit_abi = 4;
        build();
        CHECK(armed_submit());
        CHECK(occurrences("owner-commit5:31") == 1 && !contains("owner-commit:31"));
        CHECK(occurrences("decline:31") == 1);
        const auto s = mag_render_main_submission_stats();
        CHECK(s.commits == 1 && s.commits_abi5 == 1 && s.commit_failed == 1 && s.position_declines == 1);
    } else if (scenario == "sort-complete") {
        // Completed tickets confirm without a wake; pending ones after the repeated wake.
        build(); sorts(31);
        CHECK(sorted_submit());
        CHECK(last_main.flags == MAG_RENDER_V212_MAIN_SORT_COMPLETE && sort_wakes == 0);
        build(); sorts(27);
        complete_on_wake = true;
        CHECK(sorted_submit());
        CHECK(last_main.flags == MAG_RENDER_V212_MAIN_SORT_COMPLETE && sort_wakes == 1);
        // Unrelated resets (another array, another queue) change nothing.
        build(); sorts(31);
        between = [] { mag_render_main_submission_queue_reset(QUEUE, 1, false);
                       mag_render_main_submission_queue_reset(0x25000, 3, false);
                       mag_render_main_submission_queue_reset(0x25000, 0, true); };
        CHECK(sorted_submit());
        CHECK(last_main.flags == MAG_RENDER_V212_MAIN_SORT_COMPLETE);
        const auto s = mag_render_main_submission_stats();
        CHECK(s.sort_confirmed == 3 && s.sort_recorded == 12 && s.sort_rejected == 0 && s.sort_reset_hits == 0);
        CHECK(s.sort_waits == 1 && s.sort_timeouts_in_row == 0 && s.owned == 3);
    } else if (scenario == "sort-pending") {
        // A worker lane still below the last ticket: declined after the deadline, three times,
        // then the session stops waiting.
        for (int i = 0; i < 4; ++i) {
            build(); sorts(31);
            put16(LANES + 10, 30);
            CHECK(sorted_submit());
            CHECK(last_main.flags == 0);
        }
        const auto s = mag_render_main_submission_stats();
        CHECK(s.sort_timeout == 3 && s.sort_stopped == 1 && s.sort_confirmed == 0 && sort_wakes == 3);
        CHECK(s.sort_waits == 3 && s.sort_last_wait_us >= 50000 && s.sort_wait_buckets[4] == 3);
        CHECK(s.sort_last_pending == 0 && s.owned == 4 && s.packet_codes[0] == 4);
    } else if (scenario == "sort-stale") {
        // A reset seen at the Reset or ResetAll seam, lanes rewritten without one, or a moved lane
        // block: never confirmed, however complete the lanes look.
        std::vector<std::function<void()>> resets = {
            [] { mag_render_main_submission_queue_reset(QUEUE, 3, false); },
            [] { mag_render_main_submission_queue_reset(QUEUE, 0, true); },
            [] { mag_render_main_submission_queue_reset(QUEUE, 9, false); },
            [] { set_lanes(0, 40); },
            [] { put32(QUEUE, LANE_BLOCK + 0x100); },
        };
        for (auto& reset : resets) {
            build(); sorts(31);
            between = reset;
            CHECK(sorted_submit());
            CHECK(last_main.flags == 0);
        }
        const auto s = mag_render_main_submission_stats();
        CHECK(s.sort_stale == 5 && s.sort_confirmed == 0 && s.sort_reset_hits == 12 && sort_wakes == 0);
    } else if (scenario == "sort-shape") {
        // Missing, repeated or unqualified sort submissions, and tickets of an earlier phase.
        build(); sorts(31);
        CHECK(sorted_submit({0, 1, 2}));
        build(); sorts(31);
        CHECK(sorted_submit({0, 1, 2, 3, 0}));
        build(); sorts(31); put32(sort_user(2) + 0x14, 1);
        CHECK(sorted_submit());
        build(); sorts(31); put32(sort_job(1) + 0x288, 0x1769db0);
        CHECK(sorted_submit());
        build(); sorts(31); put32(QUEUE + 0x2c, 2);
        CHECK(sorted_submit());
        build(); sorts(31); put16(sort_job(3) + 0x2a0, 0);
        CHECK(sorted_submit());
        build(); sorts(31); put32(sort_user(3) + 0xc, 7);
        CHECK(sorted_submit());
        build(); sorts(31); put16(LANES, 30);
        CHECK(sorted_submit());
        auto s = mag_render_main_submission_stats();
        CHECK(s.sort_shape == 8 && s.sort_rejected == 10 && s.sort_recorded == 22 && s.sort_confirmed == 0);
        // Outside the armed phase, or at another return address, nothing is recorded; a new phase
        // starts empty.
        build(); sorts(31);
        for (unsigned i = 0; i < 4; ++i) mag_render_main_submission_submitted(&ctx, SORT_LR[i], sort_job(i), 5);
        {
            ctx.lr = 0x1b7d74;
            MagRenderMainSubmissionArm arm(&ctx);
            for (unsigned i = 0; i < 4; ++i) mag_render_main_submission_submitted(&ctx, 0x1ad8bc, sort_job(i), 5);
            CHECK(submit());
        }
        build(); sorts(31);
        CHECK(sorted_submit());
        build(); sorts(31);
        CHECK(armed_submit());
        CHECK(last_main.flags == 0);
        s = mag_render_main_submission_stats();
        CHECK(s.sort_shape == 10 && s.sort_confirmed == 1 && s.sort_recorded == 26 && s.sort_rejected == 10);
        CHECK(sort_wakes == 0);
    } else if (scenario == "sort-wake-failed") {
        build(); sorts(27);
        wake_status = -3;
        complete_on_wake = true;
        CHECK(sorted_submit());
        CHECK(last_main.flags == 0 && sort_wakes == 1);
        const auto s = mag_render_main_submission_stats();
        CHECK(s.sort_wake_failed == 1 && s.sort_confirmed == 0 && s.sort_waits == 1);
    } else if (scenario == "packet-terminal-declined") {
        report_before = 0;
        build();
        terminal_status = MAG_RENDER_TERMINAL_DECLINED;
        CHECK(!armed_submit());
        CHECK(contains("abandon:31") && occurrences("release:77") == 1 && !contains("commit:77"));
        CHECK(vm_read32(JOB + 0x288) == MAIN);
        const auto s = mag_render_main_submission_stats();
        CHECK(s.terminal_declined == 1 && s.packets_released == 1 && s.owned == 0);
#endif
    } else {
        std::printf("unknown scenario %s\n", scenario.c_str());
        return 2;
    }
    if (!failures) std::printf("ok\n");
    return failures != 0;
}
'''


def compiler():
    return shutil.which('c++')


@unittest.skipUnless(compiler(), 'needs a C++ compiler')
class MainSubmission(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix='mag-main-submission-'))
        (cls.tmp / 'ppu_recomp.h').write_text(PPU_STUB)
        (cls.tmp / 'stub/libs/video').mkdir(parents=True)
        (cls.tmp / 'stub/libs/video/rsx_native_handoff.h').write_text(HANDOFF_STUB)
        harness = cls.tmp / 'harness.cpp'
        harness.write_text(HARNESS)
        cls.binaries = {}
        own = ['-DOWN', '-DMAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN=1']
        packet = own + ['-DPACKET', '-DMAG_RENDER_ADAPTER_MAIN_SUBMISSION_PACKET=1', '-DMAG_RENDER_MAIN_SORT_WAIT_LIMIT_MS=50']
        for name, defines in (('observe', []), ('own', own), ('packet', packet)):
            binary = cls.tmp / name
            subprocess.run(['c++', '-std=c++20', '-Wall', '-Wextra', '-Werror', '-pthread', *defines,
                            f'-I{cls.tmp}', f'-I{cls.tmp / "stub"}', f'-I{ROOT / "src"}', f'-I{NATIVE}',
                            f'-I{BRIDGES}', str(harness), str(SOURCE), '-o', str(binary)], check=True)
            cls.binaries[name] = binary

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_scenario(self, binary, name, cutover=True, trace=False, prepare=None, extra=None, armed=True):
        env = {key: value for key, value in os.environ.items()
               if key not in ('MAG_RENDER_MAIN_CUTOVER', 'MAG_RENDER_ADAPTER_SEAM_TRACE', 'PREPARE_CODE',
                              'PS3RECOMP_RSX_NATIVE_OWNER', 'MAG_RENDER_VULKAN_RESERVED_COMMIT',
                              'MAG_RENDER_MAIN_ARRIVAL_COMMIT',
                              'MAG_RENDER_MAIN_CUTOVER_ARM', 'MAG_RENDER_ADAPTER_SEAM_TRACE_ARM')}
        # The cutover owns only while its arm file exists.
        arm = self.tmp / 'cutover-armed'
        arm.touch()
        env['MAG_RENDER_MAIN_CUTOVER_ARM'] = str(arm if armed else self.tmp / 'not-armed')
        env.update(extra or {})
        if prepare is not None:
            env['PREPARE_CODE'] = str(prepare)
        if cutover:
            env['MAG_RENDER_MAIN_CUTOVER'] = '1'
        if trace:
            env['MAG_RENDER_ADAPTER_SEAM_TRACE'] = '1'
        result = subprocess.run([str(self.binaries[binary]), name], capture_output=True, text=True, timeout=60,
                                env=env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout, 'ok\n')
        return result.stderr

    def test_switch_and_cutover_off_decline_first(self):
        for binary in self.binaries:
            self.run_scenario(binary, 'switch-off')
            self.run_scenario(binary, 'cutover-off', cutover=False)

    def test_every_refusal_runs_the_original_submit(self):
        for binary in self.binaries:
            self.run_scenario(binary, 'refusals')

    def test_invalid_terminal_storage_declines_before_ownership(self):
        for binary in ('own', 'packet'):
            self.run_scenario(binary, 'invalid-storage')

    def test_every_submission_reaches_the_lab_captures_first(self):
        for binary in self.binaries:
            self.run_scenario(binary, 'capture-hand-off')
            self.run_scenario(binary, 'capture-hand-off', cutover=False)

    def test_ownership_compiled_out_declines_last(self):
        self.run_scenario('observe', 'compiled-out')

    def test_counters_print_bounded_under_the_seam_trace(self):
        self.assertEqual(self.run_scenario('observe', 'compiled-out'), '')
        lines = self.run_scenario('observe', 'refusals', trace=True).splitlines()
        self.assertTrue(lines and all(line.startswith('[mag-render-main-submission] ') for line in lines))
        self.assertIn('compiled_out=0', lines[-1])
        self.assertLessEqual(len(lines), 64)

    def test_an_owned_main_returns_its_job_and_declines_its_position(self):
        self.run_scenario('own', 'owned')
        self.run_scenario('own', 'owned-unnamed-pass')
        self.run_scenario('own', 'report-later')

    def test_a_declined_or_waiting_terminal_runs_the_original_submit(self):
        self.run_scenario('own', 'declined')

    def test_a_failed_terminal_is_final_and_latches(self):
        self.run_scenario('own', 'failed')
        self.run_scenario('own', 'failed-while-reported')
        self.run_scenario('own', 'failed-report-running')

    def test_owner_and_reservation_refusals_run_the_original_submit(self):
        lines = [line for line in self.run_scenario('own', 'owner-refusals').splitlines()
                 if line.startswith('[mag-render-main-owner] create failed')]
        # One line per create attempt with the native detail, without the seam trace.
        self.assertEqual(len(lines), 8)
        self.assertTrue(all(line.startswith('[mag-render-main-owner] create failed: ') and ' detail=-5 ' in line
                            for line in lines), lines)
        self.run_scenario('own', 'reserve-refused')

    def test_a_disabled_native_owner_is_named_in_the_log(self):
        stderr = self.run_scenario('own', 'owner-switch-off')
        self.assertIn('status=8 detail=-2', stderr)
        self.assertIn('needs PS3RECOMP_RSX_NATIVE_OWNER=1', stderr)

    def test_the_cutover_selects_the_native_owner_in_owned_builds_only(self):
        def switches(binary, cutover, **preset):
            return self.run_scenario(binary, 'native-owner-env', cutover=cutover, extra=preset).strip()
        # The native owner only: the Vulkan queue orders stay explicit opt-ins (a position held
        # from reservation can deadlock a present on Vulkan, PC arm B4; the arrival order is a lab
        # switch of its own).
        owner = 'native-owner=1 reserved-commit=(unset) arrival-commit=(unset)'
        self.assertEqual(switches('own', True), owner)
        self.assertEqual(switches('packet', True), owner)
        # An explicit value wins.
        self.assertEqual(switches('own', True, PS3RECOMP_RSX_NATIVE_OWNER='0'),
                         'native-owner=0 reserved-commit=(unset) arrival-commit=(unset)')
        self.assertEqual(switches('packet', True, MAG_RENDER_VULKAN_RESERVED_COMMIT='1'),
                         'native-owner=1 reserved-commit=1 arrival-commit=(unset)')
        self.assertEqual(switches('packet', True, MAG_RENDER_MAIN_ARRIVAL_COMMIT='1'),
                         'native-owner=1 reserved-commit=(unset) arrival-commit=1')
        unset = 'native-owner=(unset) reserved-commit=(unset) arrival-commit=(unset)'
        self.assertEqual(switches('own', False), unset)
        self.assertEqual(switches('observe', True), unset)

    def test_an_owned_main_gives_its_queues_wake(self):
        for binary in ('own', 'packet'):
            self.run_scenario(binary, 'queue-wake')

    def test_invalid_wake_declines_and_completion_failures_latch(self):
        for binary in ('own', 'packet'):
            for scenario in ('wake-invalid', 'wake-failed', 'return-failed'):
                with self.subTest(binary=binary, scenario=scenario):
                    self.run_scenario(binary, scenario)

    def test_an_unarmed_cutover_owns_nothing(self):
        for binary in ('own', 'packet'):
            self.run_scenario(binary, 'unarmed', armed=False)

    def test_a_refused_reservation_is_named_in_the_log(self):
        lines = self.run_scenario('packet', 'import-refusals-logged').splitlines()
        refused = [line for line in lines if line.startswith('[mag-render-main-owner] reserve refused: ')]
        # The first eight, then 16: bounded.
        self.assertEqual([line.split()[3] for line in refused], [f'count={n}' for n in (1, 2, 3, 4, 5, 6, 7, 8, 16)])
        self.assertTrue(all(' status=12 detail=-2 ' in line for line in refused), refused)
        self.assertEqual(sum('needs MAG_RENDER_MAIN_ARRIVAL_COMMIT=1' in line for line in lines), 1)
        self.assertTrue(all(' MAG_RENDER_MAIN_ARRIVAL_COMMIT=(unset)' in line for line in refused), refused)

    def test_a_declined_window_keeps_every_owned_run_of_the_own_build(self):
        # The packet build with every window declined (28: a setup 2.12 was not observed with)
        # behaves exactly as the empty-Main build.
        for name in ('switch-off', 'refusals', 'owned', 'report-later', 'declined', 'failed',
                     'failed-while-reported', 'failed-report-running', 'owner-refusals', 'reserve-refused'):
            with self.subTest(scenario=name):
                self.run_scenario('packet', name, prepare=28)

    def test_a_window_decline_prints_its_detail_bounded(self):
        lines = [line for line in self.run_scenario('packet', 'owned', prepare=28).splitlines()
                 if line.startswith('[mag-render-main-decline]')]
        self.assertTrue(lines)
        for n, line in enumerate(lines, 1):  # one per preparation here: under the bound of four
            self.assertRegex(line, rf'^\[mag-render-main-decline\] code=28 count={n} job=0x[0-9a-f]+ user=0x[0-9a-f]+ '
                                   r'commands=0x[0-9a-f]+/\d+/\d+ '
                                   r'2\.12 Main declined \(Stub\): record word \+0x1c = 0x0$')
        # A prepared packet prints nothing.
        self.assertNotIn('[mag-render-main-decline]', self.run_scenario('packet', 'packet-commit'))

    def test_an_arrived_packet_is_committed_once(self):
        self.run_scenario('packet', 'packet-commit')
        self.run_scenario('packet', 'packet-report-later')

    def test_a_packet_with_depth_colour_steps_commits_through_abi5(self):
        self.run_scenario('packet', 'packet-commit-abi5')

    def test_the_window_gets_the_runtimes_rsx_address_map(self):
        self.run_scenario('packet', 'packet-commit')
        self.run_scenario('packet', 'packet-no-map')

    def test_the_inherited_state_is_predicted_and_confirmed_at_the_boundary(self):
        self.run_scenario('packet', 'packet-prediction')
        self.run_scenario('packet', 'packet-inherited-mismatch')

    def test_the_arrival_order_commits_only_into_a_hold_taken_at_arrival(self):
        for name in ('packet-arrival-commit', 'packet-arrival-refused', 'packet-arrival-not-arrived', 'packet-arrival-early',
                     'packet-arrival-cancelled'):
            with self.subTest(scenario=name):
                self.run_scenario('packet', name)

    def test_any_other_report_or_decline_leaves_the_empty_main(self):
        for name in ('packet-not-arrived', 'packet-declined', 'packet-import-refused', 'packet-commit-refused',
                     'packet-terminal-declined', 'packet-no-lifetime'):
            with self.subTest(scenario=name):
                self.run_scenario('packet', name)

    def test_the_packet_counters_print_under_the_seam_trace(self):
        lines = self.run_scenario('packet', 'packet-declined', trace=True).splitlines()
        packet = [line for line in lines if line.startswith('[mag-render-main-packet] ')]
        self.assertTrue(packet and all(line.startswith('[mag-render-main-') for line in lines))
        self.assertTrue(any('codes=28:1 reasons= last=28/0 items=6' in line for line in packet), packet)
        self.assertTrue(any('codes=28:1,32:1 reasons=7:1 last=32/7' in line for line in packet), packet)
        self.assertTrue(all(line.endswith(' omit=1/1/2 omitted=DirectGeometry:1,UnsupportedGeometry:1')
                            for line in packet), packet)
        cost = [line for line in lines if line.startswith('[mag-render-main-cost] ')]
        self.assertEqual(len(cost), len(packet))
        self.assertTrue(any('prepare_us=2/' in line and 'reserve_us=0/0/0 commit_us=0/0/0' in line
                            and 'receipts=7 gpu_ok=3 gpu_failed=1 empty=3' in line for line in cost), cost)
        surfaces = [line for line in lines if line.startswith('[mag-render-main-surfaces] ')]
        self.assertEqual(len(surfaces), len(packet))
        self.assertIn('[mag-render-main-surfaces] declines=11:2', surfaces)
        textures = [line for line in lines if line.startswith('[mag-render-main-textures] ')]
        self.assertEqual(len(textures), len(packet))
        self.assertEqual(textures[-1], '[mag-render-main-textures] windows=3 maps=3/0 uploaded=5 decodes=4'
                         ' hits=0/2 reads=6/0 uncached=0 evictions=0 revoked=0 entries=4 bytes=4096 declined=2'
                         ' declines=format:1,unreadable:1')
        # Every arrival read the boundary; the second preparation was given the first one's.
        self.assertTrue(any('boundary=2/0/0 boundary_compare=1/0/0 predictions=1/1 inherited=0/0' in line
                            for line in packet), packet)
        self.assertNotIn('[mag-render-main-packet]', self.run_scenario('own', 'owned', trace=True))

    def test_the_first_armed_and_owned_updates_print_without_the_trace(self):
        lines = self.run_scenario('own', 'owned').splitlines()
        counters = [line for line in lines if line.startswith('[mag-render-main-submission] ')]
        queues = [line for line in lines if line.startswith('[mag-render-main-owner] queue ')]
        # One at arming (nothing owned yet), one per owned update, without the seam trace.
        self.assertGreaterEqual(len(counters), 2)
        self.assertIn(' owned=0 ', counters[0])
        self.assertTrue(any(' owned=1 ' in line for line in counters))
        self.assertTrue(queues and queues[0].startswith('[mag-render-main-owner] queue owned=1 module=0x'), queues)
        self.assertIn(' q3=list:0x', queues[0])

    def test_main_sort_completion_is_confirmed_only_from_completed_tickets(self):
        self.run_scenario('packet', 'sort-complete')

    def test_a_pending_sort_ticket_declines_after_the_deadline(self):
        self.run_scenario('packet', 'sort-pending')

    def test_a_stale_sort_queue_declines(self):
        self.run_scenario('packet', 'sort-stale')

    def test_unqualified_sort_submissions_decline(self):
        self.run_scenario('packet', 'sort-shape')
        self.run_scenario('packet', 'sort-wake-failed')

    def test_the_sort_observation_is_inert_when_off(self):
        self.run_scenario('packet', 'cutover-off', cutover=False)
        self.run_scenario('packet', 'switch-off')
        for binary in ('observe', 'own'):
            self.run_scenario(binary, 'sorts-without-packet')

    def test_the_sort_wait_is_traced_per_update(self):
        lines = self.run_scenario('packet', 'sort-complete', trace=True).splitlines()
        sort = [line for line in lines if line.startswith('[mag-render-main-sort] ')]
        self.assertEqual(len(sort), 3)
        self.assertIn('phase=1 outcome=confirmed waited=0 wait_us=0 pending=0 shards=f tickets=28/29/30/31', sort[0])
        self.assertIn('phase=2 outcome=confirmed waited=1', sort[1])
        packet = [line for line in lines if line.startswith('[mag-render-main-packet] ')]
        # The counter lines come at powers of two of the calls: the last after the second update.
        self.assertTrue(any('sort=2/0/0/0/0/0 sort_recorded=8 sort_rejected=0 sort_resets=0' in line
                            for line in packet), packet)
        self.assertIn(' sort_wait_buckets=1/', packet[-1])
        lines = self.run_scenario('packet', 'sort-pending', trace=True).splitlines()
        sort = [line for line in lines if line.startswith('[mag-render-main-sort] ')]
        self.assertEqual([line.split()[2] for line in sort], ['outcome=timeout'] * 3 + ['outcome=stopped'])
        self.assertIn('pending=1', sort[0])

    def test_the_sort_wait_is_bounded_by_the_v1_deadline(self):
        source = self.tmp / 'limit.cpp'
        source.write_text('#include "mag_render_main_submission.h"\n#include <cstdio>\n'
                          'int main() { std::printf("%d %u", MAG_RENDER_MAIN_SORT_WAIT_LIMIT_MS,'
                          ' mag_render_main_sort_timeouts_to_stop); }\n')
        binary = self.tmp / 'limit'
        subprocess.run(['c++', '-std=c++20', f'-I{BRIDGES}', str(source), '-o', str(binary)], check=True)
        self.assertEqual(subprocess.run([str(binary)], capture_output=True, text=True, check=True).stdout, '2000 3')
        longer = subprocess.run(['c++', '-std=c++20', '-fsyntax-only', '-DMAG_RENDER_MAIN_SORT_WAIT_LIMIT_MS=2001',
                                 f'-I{BRIDGES}', str(source)], capture_output=True, text=True)
        self.assertNotEqual(longer.returncode, 0)

    @unittest.skipUnless((RUNTIME / 'libs/video/rsx_native_handoff.h').is_file(), 'needs a pinned runtime checkout')
    def test_the_bridge_compiles_against_the_pinned_hand_off_header(self):
        for defines in ([], ['-DMAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN=1'],
                        ['-DMAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN=1', '-DMAG_RENDER_ADAPTER_MAIN_SUBMISSION_PACKET=1']):
            subprocess.run(['c++', '-std=c++20', '-fsyntax-only', *defines, f'-I{self.tmp}', f'-I{RUNTIME}',
                            f'-I{ROOT / "src"}', f'-I{NATIVE}', f'-I{BRIDGES}', str(SOURCE)], check=True)


if __name__ == '__main__':
    unittest.main()
