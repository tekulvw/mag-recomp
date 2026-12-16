/* Stage 1 of the Main cutover on retail 2.12, lab only (see the header).
 *
 * The decision runs on the PPU thread at the flush submission. In an ownership
 * build the owned path reserves a position-only slot of Main's native worker,
 * writes the run's stream terminal (an empty Main: no packet yet) and hands the
 * position to the ring watch at the run's opening marker. The watch's report,
 * on the command consumer, declines the position: its ticket completes with
 * nothing drawn. Whoever resolves a position first (the report, or the PPU side
 * of a run that did not publish) claims it, so it is released exactly once.
 *
 * In a packet build the PPU side first prepares the 2.12 Main window: it copies
 * Main's sources through the guest reader below, while the submission is held,
 * and plans the packet, which Rust keeps under a handle. The position is then
 * reserved with the packet's imports. An *arrived* report, the only one that may
 * commit, hands the packet to the owner's commit; every other report, and every
 * position without a packet, is declined as above. The handle is consumed by
 * the commit or released with the slot, so a packet is committed at most once.
 *
 * The inherited state is planned early and checked at the boundary. Every
 * arrived report reads the RSX registers the plan depends on (the runtime's
 * bounded register snapshot; the report runs on the command consumer before the
 * header is decoded, where the runtime takes its own dispatch-target snapshot)
 * and keeps them. The next preparation plans with that snapshot as its
 * prediction. On arrival a packet is committed only if the registers read there
 * confirm the prediction; otherwise its position is declined. */
#include "mag_render_main_submission.h"
#include "mag_render_adapter_switch.h"
#include "mag_render_cohort_bridge.h"
#include "mag_render_seam_trace.h"
#include "mag_render_terminal_io.h"
#include "libs/video/rsx_native_handoff.h"
#include "ppu_recomp.h"
#include <array>
#include <atomic>
#include <cinttypes>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <vector>
#if defined(MAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN) && MAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN
#include "mag_render_main_owner.h"
#endif
#if defined(MAG_RENDER_ADAPTER_MAIN_SUBMISSION_PACKET) && MAG_RENDER_ADAPTER_MAIN_SUBMISSION_PACKET
#if !(defined(MAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN) && MAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN)
#error "MAG_RENDER_ADAPTER_MAIN_SUBMISSION_PACKET requires MAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN"
#endif
#define MAG_MAIN_PACKET 1
#else
#define MAG_MAIN_PACKET 0
#endif
extern "C" { extern uint32_t ppu_vm_size; extern uint8_t* vm_base; }
#if defined(MAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN) && MAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN
/* The game's single-job return, through its TOC-switching stub (job in r4). */
void func_00B7F874(ppu_context*);
#endif

namespace {
constexpr const MagRenderMainSubmissionSeams& seams = mag_render_main_submission_seams;

std::mutex mutex;  // guards stats and the owner's lifetime
MagRenderMainSubmissionStats stats{};
std::atomic<uint64_t> reported_calls{};
thread_local struct {
    ppu_context* context;
    unsigned depth;
} arm{};

void count(uint64_t& value) noexcept {
    if (value != UINT64_MAX) ++value;
}
bool cutover() noexcept {
    static const bool on = [] {
        const char* value = std::getenv("MAG_RENDER_MAIN_CUTOVER");
        return value && value[0] == '1' && !value[1];
    }();
    return on;
}
bool range(uint64_t address, uint64_t bytes) noexcept {
    const uint64_t end = ppu_vm_size ? ppu_vm_size : (uint64_t(1) << 32);
    return vm_base && address >= 0x10000 && address < end && bytes <= end - address;
}
/* Bounded counters under the seam trace: at powers of two of the calls, then
 * every 4096th, at most 64 lines. */
void trace_locked() noexcept {
    if (!mag_render_seam_trace_enabled()) return;
    const uint64_t calls = stats.calls;
    if (!calls || ((calls & (calls - 1)) && calls % 4096)) return;
    if (reported_calls.fetch_add(1, std::memory_order_relaxed) >= 64) return;
    const auto& s = stats;
    std::fprintf(stderr,
                 "[mag-render-main-submission] arms=%" PRIu64 " calls=%" PRIu64 " cutover_off=%" PRIu64
                 " not_armed=%" PRIu64 " toc=%" PRIu64 " job_range=%" PRIu64 " job_type=%" PRIu64 " not_main=%" PRIu64
                 " user_range=%" PRIu64 " root_input=%" PRIu64 "/%u latched=%" PRIu64 " compiled_out=%" PRIu64
                 " no_vm=%" PRIu64 " owner=%" PRIu64 "/%u reserve=%" PRIu64 " slots=%" PRIu64
                 " terminal_declined=%" PRIu64 " terminal_waiting=%" PRIu64 " terminal_failed=%" PRIu64
                 " detail=%u step=%u owned=%" PRIu64 " jobs_returned=%" PRIu64 " job_return_failed=%" PRIu64
                 " watch=%" PRIu64 "/%" PRIu64 "/%" PRIu64 "/%" PRIu64 "/%" PRIu64 "/%" PRIu64
                 " declines=%" PRIu64 "/%" PRIu64 " abandons=%" PRIu64 "/%" PRIu64 " session_latched=%u\n",
                 s.arms, s.calls, s.cutover_off, s.not_armed, s.toc, s.job_range, s.job_type, s.not_main, s.user_range,
                 s.root_input, s.last_root_refusal, s.latched, s.compiled_out, s.no_vm, s.owner, s.last_owner_status,
                 s.reserve, s.slots, s.terminal_declined, s.terminal_waiting, s.terminal_failed, s.last_terminal_detail,
                 s.last_terminal_step, s.owned, s.jobs_returned, s.job_return_failed, s.watch_arrived,
                 s.watch_mismatch, s.watch_skipped, s.watch_expired, s.watch_vm_retired, s.watch_other,
                 s.position_declines, s.position_decline_failed, s.position_abandons, s.position_abandon_failed,
                 unsigned(s.session_latched));
#if MAG_MAIN_PACKET
    // Codes and builder reasons with a nonzero count, as code:count.
    char codes[512], reasons[512];
    auto list = [](char* out, size_t size, const uint64_t* counts, unsigned n) {
        size_t used = 0;
        out[0] = 0;
        for (unsigned i = 0; i < n && used + 1 < size; ++i) {
            if (!counts[i]) continue;
            const int wrote = std::snprintf(out + used, size - used, "%s%u:%" PRIu64, used ? "," : "", i, counts[i]);
            if (wrote < 0) break;
            used += size_t(wrote);
        }
    };
    list(codes, sizeof codes, s.packet_codes, MAG_RENDER_V212_MAIN_CODES);
    list(reasons, sizeof reasons, s.packet_reasons, MAG_RENDER_V212_MAIN_PACKET_REASONS);
    std::fprintf(stderr,
                 "[mag-render-main-packet] prepared=%" PRIu64 " declined=%" PRIu64 " codes=%s reasons=%s"
                 " last=%u/%u items=%u import_reserve_refused=%" PRIu64 " released=%" PRIu64 " commits=%" PRIu64
                 " commit_refused=%" PRIu64 " commit_indeterminate=%" PRIu64 " commit_failed=%" PRIu64
                 " commit_lost=%" PRIu64 " commit_status=%u boundary=%" PRIu64 "/%" PRIu64 "/%d"
                 " boundary_compare=%" PRIu64 "/%" PRIu64 "/%" PRIu64 " predictions=%" PRIu64 "/%" PRIu64
                 " inherited=%" PRIu64 "/%" PRIu64 "\n",
                 s.packets_prepared, s.packets_declined, codes, reasons, s.last_packet_code, s.last_packet_reason,
                 s.last_cohort_items, s.import_reserve_refused, s.packets_released, s.commits, s.commit_refused,
                 s.commit_indeterminate, s.commit_failed, s.commit_lost, s.last_commit_status, s.boundary_snapshots,
                 s.boundary_snapshot_failed, s.last_snapshot_status, s.boundary_same, s.boundary_changed,
                 s.boundary_unreadable, s.predictions_given, s.predictions_missing, s.inherited_mismatch,
                 s.inherited_unreadable);
#endif
}
bool decline(uint64_t& reason) noexcept {
    std::lock_guard lock(mutex);
    count(reason);
    trace_locked();
    return false;
}

#if defined(MAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN) && MAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN
/* Returns the job's record to the pool as the game does for a job it no longer
 * needs: its single-job return, reached through the stub the game calls, with
 * the call's own return address. The registers it changes are the ones the
 * submit call would have changed; the continuation reloads r2 itself. */
bool return_job(ppu_context* ctx, uint32_t job) noexcept {
    ctx->gpr[4] = job;
    ctx->lr = seams.submit_lr;
    func_00B7F874(ctx);
    while (g_trampoline_fn) {
        void (*next)(void*) = g_trampoline_fn;
        g_trampoline_fn = nullptr;
        next(ctx);
    }
    return vm_read32(job + seams.job_type_offset) == 0;
}

constexpr const MagRenderMainSubmissionStream& stream = mag_render_main_submission_stream;
constexpr uint32_t kOwnerDraws = 4096;
constexpr uint64_t kOwnerBytes = uint64_t(32) << 20;
constexpr unsigned kOwnerAttempts = 8;
constexpr uint32_t kReceiptPeriodUs = 2000;
MagRenderMainOwner owner;
uint64_t owner_vm{};
unsigned owner_attempts{};
std::atomic<uint64_t> observation{};

/* One reserved position from reservation until it is released. Slots outlive
 * every watch report (static storage). state: 0 free, 1 pending, 2 claimed. */
struct Slot {
    std::atomic<uint32_t> state{};
    uint64_t ticket{};
    std::atomic<uint64_t> packet{};  // the planned packet's handle, or 0 (packet builds only)
    uint64_t vm{};                   // the VM the position was reserved in
};
std::array<Slot, 8> slots;

Slot* take_slot(uint64_t ticket) noexcept {
    for (Slot& slot : slots) {
        uint32_t free = 0;
        if (slot.state.compare_exchange_strong(free, 1, std::memory_order_acq_rel)) {
            slot.ticket = ticket;
            return &slot;
        }
    }
    return nullptr;
}
bool claim(Slot& slot) noexcept {
    uint32_t pending = 1;
    return slot.state.compare_exchange_strong(pending, 2, std::memory_order_acq_rel);
}
void release(Slot& slot) noexcept {
#if MAG_MAIN_PACKET
    if (const uint64_t packet = slot.packet.exchange(0, std::memory_order_acq_rel)) {
        const uint32_t dropped = mag_render_adapter_v212_main_release(packet);
        std::lock_guard lock(mutex);
        if (dropped) count(stats.packets_released);
    }
#endif
    slot.ticket = 0;
    slot.vm = 0;
    slot.state.store(0, std::memory_order_release);
}
/* The position's receipt was published with the stream: decline it (an empty
 * Main draws nothing), whatever the watch reports. */
void decline_position(Slot& slot) noexcept {
    const MagRenderMainOutcome outcome = owner.decline(slot.ticket);
    release(slot);
    std::lock_guard lock(mutex);
    count(outcome.status == MagRenderMainStatus::Ok ? stats.position_declines : stats.position_decline_failed);
}
/* A position whose run published nothing: release it unused. */
void abandon_position(Slot& slot) noexcept {
    const MagRenderMainOutcome outcome = owner.abandon(slot.ticket);
    release(slot);
    std::lock_guard lock(mutex);
    count(outcome.status == MagRenderMainStatus::Ok ? stats.position_abandons : stats.position_abandon_failed);
}
#if MAG_MAIN_PACKET
/* One commit through the Rust packet handle: the owner's outcome for the ticket. */
struct Commit {
    uint64_t ticket;
    MagRenderMainOutcome outcome;
    bool called;
};
int32_t commit_packet(void* userdata, const void* desc) {
    auto* commit = static_cast<Commit*>(userdata);
    commit->called = true;
    commit->outcome = owner.commit(commit->ticket, static_cast<const MagRenderScenePacketV3Desc*>(desc));
    return int32_t(commit->outcome.status);
}
/* An arrived position with a packet: commit it, once. A definite refusal is
 * declined by the owner itself; an indeterminate one latches the owner and is
 * never replayed; any other failure declines the position, as an empty Main. */
void commit_position(Slot& slot) noexcept {
    Commit commit{slot.ticket, {MagRenderMainStatus::Error, 0}, false};
    const uint64_t packet = slot.packet.exchange(0, std::memory_order_acq_rel);
    int32_t status = 0;
    (void)mag_render_adapter_v212_main_commit(packet, commit_packet, &commit, &status);
    bool declined = false, decline_failed = false;
    if (!commit.called || (commit.outcome.status != MagRenderMainStatus::Ok &&
                           commit.outcome.status != MagRenderMainStatus::Refused &&
                           commit.outcome.status != MagRenderMainStatus::Indeterminate)) {
        const MagRenderMainOutcome outcome = owner.decline(slot.ticket);
        declined = outcome.status == MagRenderMainStatus::Ok;
        decline_failed = !declined;
    }
    release(slot);
    std::lock_guard lock(mutex);
    stats.last_commit_status = uint32_t(commit.outcome.status);
    if (!commit.called) count(stats.commit_lost);
    else if (commit.outcome.status == MagRenderMainStatus::Ok) count(stats.commits);
    else if (commit.outcome.status == MagRenderMainStatus::Refused) count(stats.commit_refused);
    else if (commit.outcome.status == MagRenderMainStatus::Indeterminate) count(stats.commit_indeterminate);
    else count(stats.commit_failed);
    if (declined) count(stats.position_declines);
    if (decline_failed) count(stats.position_decline_failed);
}
#endif
#if MAG_MAIN_PACKET
/* The boundary registers: the method list (from Rust, once) and the last
 * snapshot read on arrival, with its VM (0: none yet). Guarded by
 * boundary_mutex, which is never taken while mutex is held. */
constexpr uint32_t kBoundaryCapacity = 256;
std::mutex boundary_mutex;
struct {
    uint32_t methods[kBoundaryCapacity];
    uint32_t count;
    uint32_t values[kBoundaryCapacity]{};
    uint64_t vm;
} boundary{};
bool boundary_methods_locked() noexcept {
    if (!boundary.count) {
        const uint32_t n = mag_render_adapter_v212_inherited_methods(boundary.methods, kBoundaryCapacity);
        if (n && n <= kBoundaryCapacity) boundary.count = n;
    }
    return boundary.count != 0;
}
/* Reads the boundary registers on the command consumer and keeps them as the
 * next prediction for vm (nonzero), after comparing them with the previous
 * snapshot of that VM. Returns how many values were read into values, or 0. */
uint32_t observe_boundary(uint64_t vm, uint32_t (&values)[kBoundaryCapacity]) noexcept {
    std::lock_guard boundary_lock(boundary_mutex);
    int status = -1;
    if (boundary_methods_locked()) status = rsx_draw_engine_native_registers(boundary.methods, values, boundary.count);
    uint32_t compared = UINT32_MAX;
    if (!status && vm && boundary.vm == vm)
        compared = mag_render_adapter_v212_inherited_same(boundary.values, values, boundary.count);
    if (!status && vm) {
        std::memcpy(boundary.values, values, boundary.count * sizeof *values);
        boundary.vm = vm;
    }
    std::lock_guard lock(mutex);
    stats.last_snapshot_status = status;
    count(status ? stats.boundary_snapshot_failed : stats.boundary_snapshots);
    if (compared == 0) count(stats.boundary_same);
    else if (compared == MAG_RENDER_V212_MAIN_INHERITED_MISMATCH) count(stats.boundary_changed);
    else if (compared != UINT32_MAX) count(stats.boundary_unreadable);
    return status ? 0 : boundary.count;
}
/* The prediction for a preparation in vm: the last snapshot of that VM. */
uint32_t predict_boundary(uint64_t vm, uint32_t (&values)[kBoundaryCapacity]) noexcept {
    std::lock_guard boundary_lock(boundary_mutex);
    if (!vm || boundary.vm != vm || !boundary.count) return 0;
    std::memcpy(values, boundary.values, boundary.count * sizeof *values);
    return boundary.count;
}
/* True when the registers read on arrival confirm the packet's prediction. */
bool confirm_inherited(Slot& slot, const uint32_t* values, uint32_t count_read) noexcept {
    const uint64_t packet = slot.packet.load(std::memory_order_acquire);
    const uint32_t code = count_read ? mag_render_adapter_v212_main_verify(packet, values, count_read)
                                     : MAG_RENDER_V212_MAIN_INHERITED_UNREADABLE;
    if (!code) return true;
    std::lock_guard lock(mutex);
    count(code == MAG_RENDER_V212_MAIN_INHERITED_MISMATCH ? stats.inherited_mismatch : stats.inherited_unreadable);
    return false;
}
#endif
/* The ring watch's report, on the command consumer. Never waits for the GPU. */
void watched(void* userdata, const rsx_native_handoff_ring_event*, int32_t status) {
    auto* slot = static_cast<Slot*>(userdata);
    {
        std::lock_guard lock(mutex);
        switch (status) {
        case RSX_NATIVE_WATCH_ARRIVED: count(stats.watch_arrived); break;
        case RSX_NATIVE_WATCH_MISMATCH: count(stats.watch_mismatch); break;
        case RSX_NATIVE_WATCH_SKIPPED: count(stats.watch_skipped); break;
        case RSX_NATIVE_WATCH_EXPIRED: count(stats.watch_expired); break;
        case RSX_NATIVE_WATCH_VM_RETIRED: count(stats.watch_vm_retired); break;
        default: count(stats.watch_other); break;
        }
    }
#if MAG_MAIN_PACKET
    // The boundary is read on every arrival, with or without a packet: it is the
    // next update's prediction.
    uint32_t values[kBoundaryCapacity]{};
    const uint32_t read = status == RSX_NATIVE_WATCH_ARRIVED && slot ? observe_boundary(slot->vm, values) : 0;
#endif
    if (!slot || !claim(*slot)) return;
#if MAG_MAIN_PACKET
    // Only an arrived report whose boundary confirms the prediction may commit.
    if (status == RSX_NATIVE_WATCH_ARRIVED && slot->packet.load(std::memory_order_acquire)) {
        if (confirm_inherited(*slot, values, read)) commit_position(*slot);
        else decline_position(*slot);
        return;
    }
#endif
    decline_position(*slot);
}

/* The worker owner for the cohort's VM lifetime, created on first use. Called
 * with mutex held. */
bool owner_ready_locked(uint64_t vm) noexcept {
    if (owner_vm) return owner_vm == vm;
    if (owner_attempts >= kOwnerAttempts) return false;
    ++owner_attempts;
    const MagRenderMainOutcome created = owner.create(vm, kOwnerDraws, kOwnerBytes);
    stats.last_owner_status = uint32_t(created.status);
    if (created.status != MagRenderMainStatus::Ok) return false;
    owner_vm = vm;
    (void)owner.start_receipt_thread(kReceiptPeriodUs);
    return true;
}

#if MAG_MAIN_PACKET
/* The window's guest reader: valid only during the preparation, which runs on
 * the PPU thread inside the held submission. */
int32_t read_guest(void*, uint32_t address, uint32_t bytes, uint8_t* out) {
    if (!out || !range(address, bytes)) return -1;
    std::memcpy(out, vm_base + address, bytes);
    return 0;
}
uint32_t low_word(uint64_t value) noexcept { return value <= UINT32_MAX ? uint32_t(value) : 0; }
/* Copies Main's sources and plans its packet. Returns the packet's handle with
 * its imports, or 0 after counting why not. */
uint64_t prepare_packet(ppu_context* ctx, uint64_t vm, uint64_t source, uint32_t user,
                        std::vector<MagRenderMainImport>& imports) noexcept {
    MagRenderV212MainInput input{};
    input.abi_version = MAG_RENDER_V212_MAIN_ABI;
    input.struct_bytes = sizeof input;
    input.user_block = user;
    input.marker_base = low_word(ctx->gpr[25]);
    input.pass = low_word(ctx->gpr[19]);
    // Main's sort completion is not established at the submission yet.
    input.flags = 0;
    input.vm = vm;
    input.invocation = source;
    input.ppu_owner = ctx->thread_id;
    {
        std::lock_guard lock(mutex);
        input.pass_occurrence = stats.arms ? stats.arms : 1;
    }
    input.execution_update = 0;
    input.publication = source;
    // The predicted inherited state: the boundary the last arrival read.
    uint32_t predicted[kBoundaryCapacity]{};
    input.inherited_count = predict_boundary(vm, predicted);
    input.inherited = input.inherited_count ? predicted : nullptr;
    {
        std::lock_guard lock(mutex);
        count(input.inherited_count ? stats.predictions_given : stats.predictions_missing);
    }
    MagRenderV212MainResult result{};
    uint32_t code = mag_render_adapter_v212_main_prepare(&input, read_guest, nullptr, &result);
    uint64_t packet = code ? 0 : result.handle;
    if (packet && result.imports) {
        try {
            imports.resize(result.imports);
        } catch (...) {
            imports.clear();
        }
        if (imports.size() != result.imports ||
            mag_render_adapter_v212_main_imports(packet, imports.data(), result.imports) != result.imports) {
            (void)mag_render_adapter_v212_main_release(packet);
            imports.clear();
            packet = 0;
            code = MAG_RENDER_V212_MAIN_CODES - 1;
        }
    }
    std::lock_guard lock(mutex);
    count(stats.packet_codes[code < MAG_RENDER_V212_MAIN_CODES ? code : MAG_RENDER_V212_MAIN_CODES - 1]);
    count(packet ? stats.packets_prepared : stats.packets_declined);
    stats.last_packet_code = code;
    stats.last_packet_reason = result.packet_reason;
    stats.last_cohort_items = result.cohort_items;
    if (code == MAG_RENDER_V212_MAIN_PACKET_DECLINED)
        count(stats.packet_reasons[result.packet_reason < MAG_RENDER_V212_MAIN_PACKET_REASONS
                                       ? result.packet_reason
                                       : MAG_RENDER_V212_MAIN_PACKET_REASONS - 1]);
    return packet;
}
#endif

/* The owned path. True: skip the submit (the job's record is returned). */
bool own(ppu_context* ctx, uint32_t job, uint32_t user, const uint8_t (&block)[0x50]) noexcept {
    const uint64_t vm = mag_render_cohort_stats().vm;
    {
        std::lock_guard lock(mutex);
        if (!vm) {
            count(stats.no_vm);
            trace_locked();
            return false;
        }
        if (!owner_ready_locked(vm)) {
            count(stats.owner);
            trace_locked();
            return false;
        }
    }
    const uint64_t source = observation.fetch_add(1, std::memory_order_relaxed) + 1;
    uint64_t ticket = 0, packet = 0;
#if MAG_MAIN_PACKET
    {
        // The packet's position is reserved with its imports. A refusal leaves the
        // empty Main: a position-only reservation, as without a packet.
        std::vector<MagRenderMainImport> imports;
        packet = prepare_packet(ctx, vm, source, user, imports);
        if (packet) {
            const MagRenderMainOutcome reserved =
                owner.reserve(imports.empty() ? nullptr : imports.data(), uint32_t(imports.size()), &ticket);
            if (reserved.status != MagRenderMainStatus::Ok) {
                (void)mag_render_adapter_v212_main_release(packet);
                packet = ticket = 0;
                std::lock_guard lock(mutex);
                stats.last_owner_status = uint32_t(reserved.status);
                count(stats.import_reserve_refused);
                count(stats.packets_released);
            }
        }
    }
#else
    (void)user;
#endif
    if (!packet) {
        const MagRenderMainOutcome reserved = owner.reserve(nullptr, 0, &ticket);
        if (reserved.status != MagRenderMainStatus::Ok) {
            std::lock_guard lock(mutex);
            stats.last_owner_status = uint32_t(reserved.status);
            count(stats.reserve);
            trace_locked();
            return false;
        }
    }
    Slot* slot = take_slot(ticket);
    if (!slot) {
        (void)owner.abandon(ticket);
#if MAG_MAIN_PACKET
        if (packet && mag_render_adapter_v212_main_release(packet)) {
            std::lock_guard lock(mutex);
            count(stats.packets_released);
        }
#endif
        return decline(stats.slots);
    }
    slot->packet.store(packet, std::memory_order_release);
    slot->vm = vm;
    MagRenderTerminalBinding binding{};
    binding.vm_identity = vm;
    binding.source_observation = source;
    binding.consume_userdata = slot;
    binding.watched = watched;
    MagRenderV212StreamInput input{};
    input.abi_version = MAG_RENDER_V212_STREAM_INPUT_ABI;
    input.struct_bytes = sizeof input;
    input.kind = MAG_RENDER_V212_RUN_MAIN;
    input.flags = MAG_RENDER_V212_FLAG_WATCH;
    for (unsigned i = 0; i < 0x50; ++i) input.user_block[i] = block[i];
    input.chunk_limit = stream.chunk_limit;
    input.wrap_threshold = stream.wrap_threshold;
    input.state_limit = stream.state_limit;
    input.max_flips = stream.max_flips;
    bool report_pending = false;
    const MagRenderV212StreamResult result = mag_render_terminal_io_run_v212(binding, input, &report_pending);
    {
        std::lock_guard lock(mutex);
        stats.last_terminal_detail = result.detail;
        stats.last_terminal_step = result.step;
    }
    if (result.status == MAG_RENDER_TERMINAL_PUBLISHED) {
        // The watch's report resolves the position from here on.
        const bool returned = return_job(ctx, job);
        std::lock_guard lock(mutex);
        count(stats.owned);
        count(returned ? stats.jobs_returned : stats.job_return_failed);
        trace_locked();
        return true;
    }
    // Unless a report is still running (its cancel was refused), no report can
    // come: release the position unused. A running report claims it instead, so
    // the slot is never reused under a report that could still touch it.
    if (!report_pending && claim(*slot)) abandon_position(*slot);
    if (result.status != MAG_RENDER_TERMINAL_FAILED)
        return decline(result.status == MAG_RENDER_TERMINAL_WAITING ? stats.terminal_waiting
                                                                     : stats.terminal_declined);
    // A guest effect may have happened: never run the original after it.
    const bool returned = return_job(ctx, job);
    std::lock_guard lock(mutex);
    count(stats.terminal_failed);
    count(returned ? stats.jobs_returned : stats.job_return_failed);
    stats.session_latched = true;
    trace_locked();
    return true;
}
#endif
}  // namespace

MagRenderMainSubmissionArm::MagRenderMainSubmissionArm(ppu_context* ctx) noexcept {
    if (!ctx || !mag_render_hooks_enabled()) return;
    if (ctx->lr != seams.main_phase_lr[0] && ctx->lr != seams.main_phase_lr[1]) return;
    if (arm.depth && arm.context != ctx) return;
    arm.context = ctx;
    ++arm.depth;
    armed_ = true;
    std::lock_guard lock(mutex);
    count(stats.arms);
}

MagRenderMainSubmissionArm::~MagRenderMainSubmissionArm() noexcept {
    if (armed_ && !--arm.depth) arm.context = nullptr;
}

bool mag_render_main_submission(ppu_context* ctx) noexcept {
    if (!ctx || !mag_render_hooks_enabled()) return false;
    {
        std::lock_guard lock(mutex);
        count(stats.calls);
        if (!cutover()) {
            count(stats.cutover_off);
            trace_locked();
            return false;
        }
    }
    if (!arm.depth || arm.context != ctx) return decline(stats.not_armed);
    if (ctx->gpr[2] != seams.engine_toc) return decline(stats.toc);
    const uint64_t job = uint32_t(ctx->gpr[4]);
    if (ctx->gpr[4] != job || !range(job, seams.job_bytes)) return decline(stats.job_range);
    const uint32_t type = vm_read32(job + seams.job_type_offset);
    if (uint32_t(ctx->gpr[3]) != type) return decline(stats.job_type);
    if (type != seams.main_flush_type) return decline(stats.not_main);
    const uint32_t user = vm_read32(job + seams.job_user_offset);
    if (!range(user, 0x50)) return decline(stats.user_range);
    uint8_t block[0x50];
    for (unsigned i = 0; i < 0x50; i += 4) {
        const uint32_t word = vm_read32(user + i);
        for (unsigned b = 0; b < 4; ++b) block[i + b] = uint8_t(word >> (24 - 8 * b));
    }
    // Main is told by its job type alone: the PPU hands fence slots out in
    // submission order, so the root input's own slot is the one to use.
    MagRenderV212RootInput root{};
    const uint32_t refusal = mag_render_adapter_v212_root_input(MAG_RENDER_V212_RUN_MAIN, block, 0x50, &root);
    if (refusal) {
        {
            std::lock_guard lock(mutex);
            stats.last_root_refusal = refusal;
        }
        return decline(stats.root_input);
    }
    {
        std::lock_guard lock(mutex);
        if (stats.session_latched) {
            count(stats.latched);
            trace_locked();
            return false;
        }
    }
#if defined(MAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN) && MAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN
    return own(ctx, uint32_t(job), user, block);
#else
    return decline(stats.compiled_out);
#endif
}

MagRenderMainSubmissionStats mag_render_main_submission_stats() noexcept {
    std::lock_guard lock(mutex);
    return stats;
}
