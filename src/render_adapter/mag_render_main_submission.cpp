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
 * and plans the packet, which Rust keeps under a handle. Its asset textures are
 * read through the same reader at the guest addresses the RSX address map gives
 * (rsx_address_map, from the runtime's located-range accessor) and kept as owned
 * packet images; only render targets are imports. The position is then
 * reserved with the packet's imports. An *arrived* report, the only one that may
 * commit, hands the packet to the owner's commit; every other report, and every
 * position without a packet, is declined as above. The handle is consumed by
 * the commit or released with the slot, so a packet is committed at most once.
 *
 * The packet build also confirms Main's sort completion before the copy. The
 * cohort's Submit seam hands this file each submission's return; inside the
 * armed Main phase, Main's four sort submissions are recorded with their queue
 * tickets. At the flush submission the tickets are checked against their queue's
 * completion lanes, the rule the game's own per-job wait uses. If one is still
 * pending, the queue's workload wake is repeated once and the lanes are polled
 * until a bounded deadline. Only a set of four current, completed tickets sets
 * the window's sort-complete flag; anything else leaves it clear.
 *
 * The inherited state is planned early and checked at the boundary. Every
 * arrived report reads the RSX registers the plan depends on (the runtime's
 * bounded register snapshot; the report runs on the command consumer before the
 * header is decoded, where the runtime takes its own dispatch-target snapshot)
 * and keeps them. The next preparation plans with that snapshot as its
 * prediction. On arrival a packet is committed only if the registers read there
 * confirm the prediction; otherwise its position is declined.
 *
 * Arrival commit (lab, MAG_RENDER_MAIN_ARRIVAL_COMMIT=1, Vulkan with the runtime's version-2
 * queue order; the host bridge's arrival order). The packet's reservation then only names its
 * position and validates its imports, under a lease of their own; nothing is held. When the
 * ring watch is armed its cookie is armed for arrival, and the arrived report takes the hold the
 * runtime started at the header and binds it to that position before it commits, so the native
 * batch reaches the queue exactly there. A position whose watch could not be armed, or whose
 * hold could not be taken, is declined; a hold not taken is abandoned by the runtime when the
 * report returns, and a watch cancelled before it could report is disarmed. */
#include "mag_render_main_submission.h"
#include "mag_render_adapter_switch.h"
#include "mag_render_cohort_bridge.h"
#include "mag_render_main_capture.h"
#include "mag_render_seam_trace.h"
#include "mag_render_terminal_io.h"
#include "libs/video/rsx_native_handoff.h"
#include "ppu_recomp.h"
#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cinttypes>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <thread>
#include <vector>
#if defined(MAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN) && MAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN
#include "mag_render_main_owner.h"
#endif
#if defined(MAG_RENDER_ADAPTER_MAIN_SUBMISSION_PACKET) && MAG_RENDER_ADAPTER_MAIN_SUBMISSION_PACKET
#if !(defined(MAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN) && MAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN)
#error "MAG_RENDER_ADAPTER_MAIN_SUBMISSION_PACKET requires MAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN"
#endif
#include "mag_render_main_targets.h"
#define MAG_MAIN_PACKET 1
#else
#define MAG_MAIN_PACKET 0
#endif
extern "C" { extern uint32_t ppu_vm_size; extern uint8_t* vm_base; }
struct CellSpurs;
extern "C" int32_t cellSpursReadyCountStore(CellSpurs*, uint32_t, uint32_t);
#if MAG_MAIN_PACKET
extern "C" uint16_t vm_read16(uint64_t);
/* The runtime's located-range accessor (libs/video/cellGcmSys.h): the guest address and the
 * contiguous bytes behind an RSX (location, offset, size), or nonzero when it maps none. */
extern "C" int32_t cellGcmNativeReadLocatedRange(uint32_t location, uint32_t offset, uint32_t requested,
                                                 uint32_t* host_ea, uint32_t* host_bytes);
#endif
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
    uint64_t occurrence;  // the outermost arm's count (stats.arms)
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
#if defined(MAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN) && MAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN
MagRenderMainOwner owner;
/* The owned path borrows the runtime's native owner, which the runtime enables
 * only with PS3RECOMP_RSX_NATIVE_OWNER=1, read once at backend initialization
 * (libs/video/rsx_native_owner.h); without it every owner create fails with
 * BorrowOwnerFailed (detail -2). A lab build with the cutover on selects it
 * before main() unless the environment already names a value (an explicit 0
 * wins); with the cutover off, or in any other build, nothing is set.
 *
 * The native Vulkan backend's reserved queue order
 * (MAG_RENDER_VULKAN_RESERVED_COMMIT=1) is NOT selected here: on Vulkan a held
 * position holds the runtime's original queue submissions on the CPU until the
 * ring watch reports, and a present or fence wait in between deadlocks the
 * game (PC arm B4). An empty Main takes no native position at all (own()). A
 * packet's commit on Vulkan needs an explicit switch: the arrival order
 * (MAG_RENDER_MAIN_ARRIVAL_COMMIT=1, the runtime's version-2 queue order),
 * which starts the hold at the watch's arrival, or the older reserved order
 * above. Neither is selected here. Documented in docs/ps3recomp-flags.md and
 * docs/render-frontend/retail-v2.12.md. */
[[maybe_unused]] const bool native_owner_selected = [] {
    if (!cutover() || std::getenv("PS3RECOMP_RSX_NATIVE_OWNER")) return false;
#ifdef _WIN32
    return _putenv_s("PS3RECOMP_RSX_NATIVE_OWNER", "1") == 0;
#else
    return setenv("PS3RECOMP_RSX_NATIVE_OWNER", "1", 0) == 0;
#endif
}();
/* The cutover owns only while its arm file exists: MAG_RENDER_MAIN_CUTOVER_ARM,
 * or else the seam trace's MAG_RENDER_ADAPTER_SEAM_TRACE_ARM. With neither
 * named it owns nothing, so a lab run cannot own front-menu Mains before the
 * harness arms it in-world. The file is looked for at most every 250 ms. */
bool cutover_armed() noexcept {
    static const char* const path = [] {
        for (const char* name : {"MAG_RENDER_MAIN_CUTOVER_ARM", "MAG_RENDER_ADAPTER_SEAM_TRACE_ARM"})
            if (const char* value = std::getenv(name); value && *value) return value;
        return static_cast<const char*>(nullptr);
    }();
    if (!path) return false;
    static std::atomic<int64_t> looked{};
    static std::atomic<bool> present{};
    const int64_t now = std::chrono::duration_cast<std::chrono::milliseconds>(
                            std::chrono::steady_clock::now().time_since_epoch()).count() + 1;
    int64_t last = looked.load(std::memory_order_relaxed);
    if ((!last || now - last >= 250) && looked.compare_exchange_strong(last, now, std::memory_order_relaxed)) {
        std::FILE* file = std::fopen(path, "rb");
        if (file) std::fclose(file);
        present.store(file != nullptr, std::memory_order_relaxed);
    }
    return present.load(std::memory_order_relaxed);
}
#endif
bool range(uint64_t address, uint64_t bytes) noexcept {
    const uint64_t end = ppu_vm_size ? ppu_vm_size : (uint64_t(1) << 32);
    return vm_base && address >= 0x10000 && address < end && bytes <= end - address;
}
/* Rust checks the cursor, offsets, alignment and 32-bit arithmetic. Check the
 * host's actual bounds and storage separation before the terminal can write
 * any chunk. The whole ring is live across wraps and the host reads 16 fences. */
bool main_storage_valid(const MagRenderV212RootInput& root) noexcept {
    struct Span { uint64_t address, bytes; };
    const Span spans[] = {
        {root.ring_start, root.ring_bytes}, {root.put_address, 4}, {root.reference_address, 4},
        {root.state_address, 16}, {root.epoch_address, 4}, {root.fence_table_address, 16 * 4},
    };
    for (const Span& span : spans) {
        if (!range(span.address, span.bytes)) return false;
        for (const Span* prior = spans; prior != &span; ++prior)
            if (span.address < prior->address + prior->bytes && prior->address < span.address + span.bytes)
                return false;
    }
    return true;
}
/* Bounded counters under the seam trace: at powers of two of the calls, then
 * every 4096th, at most 64 lines. */
void print_counters_locked() noexcept;
void trace_locked() noexcept {
    if (!mag_render_seam_trace_enabled()) return;
    const uint64_t calls = stats.calls;
    if (!calls || ((calls & (calls - 1)) && calls % 4096)) return;
    if (reported_calls.fetch_add(1, std::memory_order_relaxed) >= 64) return;
    print_counters_locked();
}
/* The counter lines (and, in packet builds, the packet line) now, whether or not the seam trace is
 * on: on the first armed submission and on each of the first owned updates, so a lab run is not
 * blind between arming and the next power-of-two call count. */
constexpr uint64_t kOwnedReported = 8;
std::atomic<uint64_t> forced_reports{};
[[maybe_unused]] void report_now_locked() noexcept {
    if (forced_reports.fetch_add(1, std::memory_order_relaxed) >= kOwnedReported + 1) return;
    print_counters_locked();
}
void print_counters_locked() noexcept {
    const auto& s = stats;
    std::fprintf(stderr,
                 "[mag-render-main-submission] arms=%" PRIu64 " calls=%" PRIu64 " cutover_off=%" PRIu64
                 " not_armed=%" PRIu64 " toc=%" PRIu64 " job_range=%" PRIu64 " job_type=%" PRIu64 " not_main=%" PRIu64
                 " user_range=%" PRIu64 " root_input=%" PRIu64 "/%u latched=%" PRIu64 " compiled_out=%" PRIu64
                 " wake_invalid=%" PRIu64 " no_vm=%" PRIu64 " owner=%" PRIu64 "/%u reserve=%" PRIu64 " slots=%" PRIu64
                 " terminal_declined=%" PRIu64 " terminal_waiting=%" PRIu64 " terminal_failed=%" PRIu64
                 " detail=%u step=%u owned=%" PRIu64 " jobs_returned=%" PRIu64 " job_return_failed=%" PRIu64
                 " watch=%" PRIu64 "/%" PRIu64 "/%" PRIu64 "/%" PRIu64 "/%" PRIu64 "/%" PRIu64
                 " declines=%" PRIu64 "/%" PRIu64 " abandons=%" PRIu64 "/%" PRIu64 " session_latched=%u owner_detail=%d unarmed=%" PRIu64 " local=%" PRIu64 " wakes=%" PRIu64 "/%" PRIu64 "/%d\n",
                 s.arms, s.calls, s.cutover_off, s.not_armed, s.toc, s.job_range, s.job_type, s.not_main, s.user_range,
                 s.root_input, s.last_root_refusal, s.latched, s.compiled_out, s.wake_invalid, s.no_vm, s.owner, s.last_owner_status,
                 s.reserve, s.slots, s.terminal_declined, s.terminal_waiting, s.terminal_failed, s.last_terminal_detail,
                 s.last_terminal_step, s.owned, s.jobs_returned, s.job_return_failed, s.watch_arrived,
                 s.watch_mismatch, s.watch_skipped, s.watch_expired, s.watch_vm_retired, s.watch_other,
                 s.position_declines, s.position_decline_failed, s.position_abandons, s.position_abandon_failed,
                 unsigned(s.session_latched), s.last_owner_detail, s.cutover_unarmed, s.local_resolved, s.queue_wakes, s.queue_wake_failed,
                 s.last_wake_status);
#if MAG_MAIN_PACKET
    const auto gpu = owner.stats();
    std::fprintf(stderr,
                 "[mag-render-main-cost] prepare_us=%" PRIu64 "/%" PRIu64 "/%" PRIu64
                 " reserve_us=%" PRIu64 "/%" PRIu64 "/%" PRIu64 " commit_us=%" PRIu64 "/%" PRIu64 "/%" PRIu64
                 " copy_bytes=%" PRIu64 " draws=%u imports=%u commit_detail=%d receipts=%" PRIu64
                 " gpu_ok=%" PRIu64 " gpu_failed=%" PRIu64 " empty=%" PRIu64 " unmatched=%" PRIu64 " dropped=%" PRIu64 "\n",
                 s.prepare_time.calls, s.prepare_time.total_us, s.prepare_time.max_us,
                 s.reserve_time.calls, s.reserve_time.total_us, s.reserve_time.max_us,
                 s.commit_time.calls, s.commit_time.total_us, s.commit_time.max_us,
                 s.last_copy_bytes, s.last_draws, s.last_imports, s.last_commit_detail, gpu.receipts,
                 gpu.gpu_completed, gpu.gpu_failed, gpu.terminal_declines, gpu.unmatched_receipts, gpu.completions_dropped);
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
    // The omission diagnostic (MAG_RENDER_MAIN_OMIT_UNSUPPORTED_GEOMETRY=1): items left out of
    // prepared packets, by the decline each would have caused.
    MagRenderV212OmittedStats omitted{};
    char omitted_reasons[256] = "";
    (void)mag_render_adapter_v212_main_omitted(&omitted, omitted_reasons, sizeof omitted_reasons);
    std::fprintf(stderr,
                 "[mag-render-main-packet] prepared=%" PRIu64 " declined=%" PRIu64 " codes=%s reasons=%s"
                 " last=%u/%u items=%u import_reserve_refused=%" PRIu64 " released=%" PRIu64 " commits=%" PRIu64
                 " commit_refused=%" PRIu64 " commit_indeterminate=%" PRIu64 " commit_failed=%" PRIu64
                 " commit_lost=%" PRIu64 " commit_status=%u sort=%" PRIu64 "/%" PRIu64 "/%" PRIu64 "/%" PRIu64
                 "/%" PRIu64 "/%" PRIu64 " sort_recorded=%" PRIu64 " sort_rejected=%" PRIu64 " sort_resets=%" PRIu64
                 " sort_wait_us=%u/%" PRIu64 "/%" PRIu64 "/%" PRIu64 " sort_wait_buckets=%" PRIu64 "/%" PRIu64
                 "/%" PRIu64 "/%" PRIu64 "/%" PRIu64 " boundary=%" PRIu64 "/%" PRIu64 "/%d"
                 " boundary_compare=%" PRIu64 "/%" PRIu64 "/%" PRIu64 " predictions=%" PRIu64 "/%" PRIu64
                 " inherited=%" PRIu64 "/%" PRIu64 " arrival=%" PRIu64 "/%" PRIu64 "/%" PRIu64 "/%" PRIu64
                 "/%" PRIu64 "/%" PRIu64 "/%d abi5=%" PRIu64 " omit=%u/%" PRIu64 "/%" PRIu64 " omitted=%s\n",
                 s.packets_prepared, s.packets_declined, codes, reasons, s.last_packet_code, s.last_packet_reason,
                 s.last_cohort_items, s.import_reserve_refused, s.packets_released, s.commits, s.commit_refused,
                 s.commit_indeterminate, s.commit_failed, s.commit_lost, s.last_commit_status, s.sort_confirmed,
                 s.sort_shape, s.sort_stale, s.sort_wake_failed, s.sort_timeout, s.sort_stopped, s.sort_recorded,
                 s.sort_rejected, s.sort_reset_hits, s.sort_last_wait_us, s.sort_wait_us_max, s.sort_wait_us_total,
                 s.sort_waits, s.sort_wait_buckets[0], s.sort_wait_buckets[1], s.sort_wait_buckets[2],
                 s.sort_wait_buckets[3], s.sort_wait_buckets[4], s.boundary_snapshots, s.boundary_snapshot_failed,
                 s.last_snapshot_status, s.boundary_same, s.boundary_changed, s.boundary_unreadable,
                 s.predictions_given, s.predictions_missing, s.inherited_mismatch, s.inherited_unreadable,
                 s.arrival_armed, s.arrival_arm_refused, s.arrival_taken, s.arrival_take_refused, s.arrival_unarmed,
                 s.arrival_disarmed, s.last_arrival_status, s.commits_abi5, omitted.enabled, omitted.packets,
                 omitted.items, omitted_reasons);
    // Surface declines by reason (mag_render_v212_main.h), as code:count.
    uint64_t surfaces[MAG_RENDER_V212_SURFACE_REASONS + 1] = {};
    const uint32_t known = mag_render_adapter_v212_main_surface_declines(surfaces + 1, MAG_RENDER_V212_SURFACE_REASONS);
    list(codes, sizeof codes, surfaces, (known < MAG_RENDER_V212_SURFACE_REASONS ? known : MAG_RENDER_V212_SURFACE_REASONS) + 1);
    std::fprintf(stderr, "[mag-render-main-surfaces] declines=%s\n", codes);
    // Asset-texture uploads, and their declines by name (texture-upload.md).
    MagRenderV212TextureStats t{};
    char names[512] = "";
    if (mag_render_adapter_v212_main_texture_stats(&t)) {
        (void)mag_render_adapter_v212_main_texture_declines(names, sizeof names);
        std::fprintf(stderr,
                     "[mag-render-main-textures] windows=%" PRIu64 " maps=%" PRIu64 "/%" PRIu64 " uploaded=%" PRIu64
                     " decodes=%" PRIu64 " hits=%" PRIu64 "/%" PRIu64 " reads=%" PRIu64 "/%" PRIu64
                     " uncached=%" PRIu64 " evictions=%" PRIu64 " revoked=%" PRIu64 " entries=%" PRIu64
                     " bytes=%" PRIu64 " declined=%" PRIu64 " declines=%s\n",
                     t.windows, t.local_maps, t.io_maps, t.uploaded, t.decodes, t.version_hits, t.content_hits,
                     t.snapshot_reads, t.version_reads, t.uncached, t.evictions, t.revocations, t.entries,
                     t.resident_bytes, t.declines, names);
    }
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
// The scene charges imported planes and both storage and uploads for
// textures, in addition to the draw arena. This is a ceiling, not a request.
constexpr uint64_t kOwnerBytes = uint64_t(MAG_MAIN_PACKET ? 256 : 32) << 20;
constexpr unsigned kOwnerAttempts = 8;
constexpr uint32_t kReceiptPeriodUs = 2000;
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
    bool native{};                   // a native worker position; else resolved locally
    // Arrival commit: the position was named in the arrival order (arrival), and its watch's
    // cookie was armed for arrival (armed, cookie). A report during arming leaves
    // the slot to watch_armed. The handshake uses mutex while the watch is live.
    bool arrival{}, armed{};
    bool arming{}, reported_early{};
    uint64_t cookie{};
};
std::array<Slot, 8> slots;

Slot* take_slot(uint64_t ticket, bool native) noexcept {
    for (Slot& slot : slots) {
        uint32_t free = 0;
        if (slot.state.compare_exchange_strong(free, 1, std::memory_order_acq_rel)) {
            slot.ticket = ticket;
            slot.native = native;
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
    slot.native = false;
    slot.arrival = slot.armed = false;
    slot.arming = slot.reported_early = false;
    slot.cookie = 0;
    slot.state.store(0, std::memory_order_release);
}
/* The position's receipt was published with the stream: decline it (an empty
 * Main draws nothing), whatever the watch reports. */
void decline_position(Slot& slot) noexcept {
    if (!slot.native) {
        release(slot);
        std::lock_guard lock(mutex);
        count(stats.local_resolved);
        return;
    }
    const MagRenderMainOutcome outcome = owner.decline(slot.ticket);
    release(slot);
    std::lock_guard lock(mutex);
    count(outcome.status == MagRenderMainStatus::Ok ? stats.position_declines : stats.position_decline_failed);
}
/* A position whose run published nothing: release it unused. */
void abandon_position(Slot& slot) noexcept {
    if (!slot.native) {
        release(slot);
        std::lock_guard lock(mutex);
        count(stats.local_resolved);
        return;
    }
    const MagRenderMainOutcome outcome = owner.abandon(slot.ticket);
    release(slot);
    std::lock_guard lock(mutex);
    count(outcome.status == MagRenderMainStatus::Ok ? stats.position_abandons : stats.position_abandon_failed);
}
#if MAG_MAIN_PACKET
using Timer = std::chrono::steady_clock;
uint64_t elapsed_us(Timer::time_point start) noexcept {
    return uint64_t(std::chrono::duration_cast<std::chrono::microseconds>(Timer::now() - start).count());
}
void record_locked(MagRenderMainSubmissionStats::Timing& t, uint64_t us) noexcept {
    count(t.calls);
    t.total_us = us > UINT64_MAX - t.total_us ? UINT64_MAX : t.total_us + us;
    t.max_us = std::max(t.max_us, us);
}
/* One commit through the Rust packet handle: the owner's outcome for the ticket, and whether
 * the packet came as ABI5. */
struct Commit {
    uint64_t ticket;
    MagRenderMainOutcome outcome;
    bool called, abi5;
};
/* The descriptor is ABI3, or ABI5 when the packet has depth-colour steps (mag_render_v212_main.h);
 * its first word names it. Any other is invalid, and the position is declined. */
int32_t commit_packet(void* userdata, const void* desc) {
    auto* commit = static_cast<Commit*>(userdata);
    commit->called = true;
    uint32_t abi = 0;
    if (desc) std::memcpy(&abi, desc, sizeof abi);
    if (abi == 5) {
        commit->abi5 = true;
        commit->outcome = owner.commit_v5(commit->ticket, static_cast<const MagRenderScenePacketV5Desc*>(desc));
    } else if (abi == 3) {
        commit->outcome = owner.commit(commit->ticket, static_cast<const MagRenderScenePacketV3Desc*>(desc));
    } else {
        commit->outcome = {MagRenderMainStatus::Invalid, int32_t(abi)};
    }
    return int32_t(commit->outcome.status);
}
/* An arrived position with a packet: commit it, once. A definite refusal is
 * declined by the owner itself; an indeterminate one latches the owner and is
 * never replayed; any other failure declines the position, as an empty Main. */
void commit_position(Slot& slot) noexcept {
    Commit commit{slot.ticket, {MagRenderMainStatus::Error, 0}, false, false};
    const uint64_t packet = slot.packet.exchange(0, std::memory_order_acq_rel);
    int32_t status = 0;
    const auto start = Timer::now();
    (void)mag_render_adapter_v212_main_commit(packet, commit_packet, &commit, &status);
    const auto commit_us = elapsed_us(start);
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
    record_locked(stats.commit_time, commit_us);
    stats.last_commit_detail = commit.outcome.detail;
    stats.last_commit_status = uint32_t(commit.outcome.status);
    if (!commit.called) count(stats.commit_lost);
    else if (commit.outcome.status == MagRenderMainStatus::Ok) count(stats.commits);
    else if (commit.outcome.status == MagRenderMainStatus::Refused) count(stats.commit_refused);
    else if (commit.outcome.status == MagRenderMainStatus::Indeterminate) count(stats.commit_indeterminate);
    else count(stats.commit_failed);
    if (commit.abi5 && commit.outcome.status == MagRenderMainStatus::Ok) count(stats.commits_abi5);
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
#if MAG_MAIN_PACKET
/* Arrival commit: on the command consumer, from an arrived report about to commit. True when the
 * hold the runtime started at the header is now bound to the slot's position. */
bool take_arrival(Slot& slot) noexcept {
    const int status = slot.armed ? mag_render_frontend_arrival_take(slot.cookie) : 0;
    std::lock_guard lock(mutex);
    if (!slot.armed) {
        count(stats.arrival_unarmed);
        return false;
    }
    if (status) {
        count(stats.arrival_take_refused);
        stats.last_arrival_status = status;
        return false;
    }
    count(stats.arrival_taken);
    return true;
}
/* A cancelled or already retired watch has no future arrival to consume its arm. */
void disarm_arrival(Slot& slot) noexcept {
    if (!slot.armed) return;
    (void)mag_render_frontend_arrival_disarm(slot.cookie);
    slot.armed = false;
    std::lock_guard lock(mutex);
    count(stats.arrival_disarmed);
}
/* The watch is live as soon as the runtime registers it. A resync, expiry
 * or VM retirement can report even before this callback starts. Keep the
 * slot until the arm finishes, without locking across either host call. */
void watch_armed(void* userdata, uint64_t cookie) {
    auto* slot = static_cast<Slot*>(userdata);
    if (!slot || !slot->arrival) return;
    const int status = mag_render_frontend_arrival_arm(cookie);
    slot->cookie = cookie;
    slot->armed = status == 0;
    {
        std::lock_guard lock(mutex);
        if (status) {
            count(stats.arrival_arm_refused);
            stats.last_arrival_status = status;
        } else
            count(stats.arrival_armed);
        slot->arming = false;
        if (!slot->reported_early) return;
    }
    if (claim(*slot)) {
        disarm_arrival(*slot);
        decline_position(*slot);
    }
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
#if MAG_MAIN_PACKET
        if (slot && slot->arming) {
            // No PUT yet. Leave cleanup to the PPU, even if the runtime's
            // arrival observer has already finished processing this cookie.
            slot->reported_early = true;
            return;
        }
#endif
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
        if (!confirm_inherited(*slot, values, read)) decline_position(*slot);
        else if (!slot->arrival || take_arrival(*slot)) commit_position(*slot);
        else decline_position(*slot);
        return;
    }
#endif
    decline_position(*slot);
}

/* One line per owner create failure (at most kOwnerAttempts per process), with
 * the native detail, whether or not the seam trace is on: a lab run with the
 * cutover on owns nothing until create succeeds, so the log must say why. */
void report_owner_failure(const MagRenderMainOutcome& created) noexcept {
    const char* owner_switch = std::getenv("PS3RECOMP_RSX_NATIVE_OWNER");
    std::fprintf(stderr,
                 "[mag-render-main-owner] create failed: attempt=%u/%u status=%u detail=%d"
                 " PS3RECOMP_RSX_NATIVE_OWNER=%s\n",
                 owner_attempts, kOwnerAttempts, unsigned(created.status), created.detail,
                 owner_switch ? owner_switch : "(unset)");
    if (created.status == MagRenderMainStatus::BorrowOwnerFailed && created.detail == -2)
        std::fprintf(stderr,
                     "[mag-render-main-owner] the runtime's native owner is off: it needs "
                     "PS3RECOMP_RSX_NATIVE_OWNER=1 before backend initialization\n");
}

/* A refused reservation, with its native detail: the first eight, then at
 * powers of two of the count, whether or not the seam trace is on. */
[[maybe_unused]] void report_reserve_refusal(const MagRenderMainOutcome& reserved, uint64_t refusals) noexcept {
    if (refusals > 8 && (refusals & (refusals - 1))) return;
    const char* order = std::getenv("MAG_RENDER_VULKAN_RESERVED_COMMIT");
    const char* arrival = std::getenv("MAG_RENDER_MAIN_ARRIVAL_COMMIT");
    std::fprintf(stderr,
                 "[mag-render-main-owner] reserve refused: count=%" PRIu64 " status=%u detail=%d"
                 " MAG_RENDER_VULKAN_RESERVED_COMMIT=%s MAG_RENDER_MAIN_ARRIVAL_COMMIT=%s\n",
                 refusals, unsigned(reserved.status), reserved.detail, order ? order : "(unset)",
                 arrival ? arrival : "(unset)");
    if (reserved.status == MagRenderMainStatus::Refused && reserved.detail == -2 && refusals == 1)
        std::fprintf(stderr,
                     "[mag-render-main-owner] the native backend reserves no positions: Vulkan needs "
                     "MAG_RENDER_MAIN_ARRIVAL_COMMIT=1 and the runtime's version-2 queue order, or "
                     "MAG_RENDER_VULKAN_RESERVED_COMMIT=1 and its queue order (native owner on)\n");
}

/* The wake an owned Main's skipped push would have given (behaviour:
 * docs/render-frontend/behavior/material-flush-job-v212.md, "The job queue's
 * wake"). The flush submit pushes the job into its module's job-manager queue
 * and then stores a ready count for that queue's workload, so idle SPU workers
 * sweep the queue and every lane passes its trailing marker; the PPU's
 * end-of-update drain waits for exactly that. An owned Main pushes nothing, but
 * still gives the wake: the same count (the submit's third argument) for the
 * same workload (SPURS and workload id at queue object + 4 and + 8). */
struct QueueWake {
    uint32_t module, spurs, workload, count;
    bool valid;
};
QueueWake queue_wake(const ppu_context* ctx) noexcept {
    QueueWake wake{uint32_t(ctx->gpr[3]), 0, 0, uint32_t(ctx->gpr[5]), false};
    if (!range(uint64_t(wake.module) + 0x9C, 4)) return wake;
    const uint32_t queue = vm_read32(uint64_t(wake.module) + 0x9C);
    if ((queue & 3) || !range(queue, 12)) return wake;
    wake.spurs = vm_read32(uint64_t(queue) + 4);
    wake.workload = vm_read32(uint64_t(queue) + 8);
    // The runtime stores one byte per workload and supports sixteen workloads.
    wake.valid = !(wake.spurs & 127) && range(wake.spurs, 128) && wake.workload < 16 &&
                 wake.count && ctx->gpr[5] <= 0xff;
    return wake;
}
/* After any possible terminal effect both obligations stand independently.
 * A failure prevents later ownership and never replays this submission. */
void finish_job(ppu_context* ctx, uint32_t job, const QueueWake& wake, bool failed) noexcept {
    const bool returned = return_job(ctx, job);
    const int32_t status =
        cellSpursReadyCountStore(reinterpret_cast<CellSpurs*>(uintptr_t(wake.spurs)), wake.workload, wake.count);
    const bool latch = failed || !returned || status != 0;
#if MAG_MAIN_PACKET
    if (latch) (void)mag_render_adapter_v212_main_reset_textures();
#endif
    std::lock_guard lock(mutex);
    if (latch) stats.session_latched = true;
    count(returned ? stats.jobs_returned : stats.job_return_failed);
    if (status == 0) count(stats.queue_wakes);
    else {
        count(stats.queue_wake_failed);
        stats.last_wake_status = status;
    }
}

/* The job manager's queue state an owned Main leaves behind, for the first owned
 * updates (lab diagnostics; reads only). The flush submit an owned Main skips
 * pushes the job into a queue of the job manager named by its module object
 * (the job type, r3 at the submission): queue object Q = u32 [module + 0x9C];
 * its block B = u32 [Q]; per queue k, a record list at u32 [B + 0x30 + 4k] and
 * eight u16 lanes at B + 0x40 + 16k (lane 0 the pushed count, lanes 1 to 7 per
 * SPU); and the push wakes the workload named by Q + 4 (SPURS) and Q + 8 (id).
 * The PPU's end-of-update drain waits for the lanes of queue 3. */
void report_queue(uint32_t module, uint64_t owned_count) noexcept {
    const auto word = [](uint64_t at) { return range(at, 4) ? vm_read32(at) : 0xFFFFFFFFu; };
    const uint32_t q = word(uint64_t(module) + 0x9C);
    const uint32_t b = q != 0xFFFFFFFFu ? word(q) : 0xFFFFFFFFu;
    const uint32_t spurs = q != 0xFFFFFFFFu ? word(uint64_t(q) + 4) : 0, wid = q != 0xFFFFFFFFu ? word(uint64_t(q) + 8) : 0;
    char line[640];
    int n = std::snprintf(line, sizeof line,
                          "[mag-render-main-owner] queue owned=%" PRIu64 " module=0x%x q=0x%x spurs=0x%x wid=%u b=0x%x ready=",
                          owned_count, module, q, spurs, wid, b);
    for (unsigned i = 0; i < 16 && n > 0 && unsigned(n) < sizeof line; i += 4)
        n += std::snprintf(line + n, sizeof line - n, "%08x", word(uint64_t(spurs) + i));
    for (unsigned k = 0; k < 4 && n > 0 && unsigned(n) < sizeof line; ++k) {
        n += std::snprintf(line + n, sizeof line - n, " q%u=list:0x%x lanes:", k, word(uint64_t(b) + 0x30 + 4 * k));
        for (unsigned i = 0; i < 16 && n > 0 && unsigned(n) < sizeof line; i += 4) {
            const uint32_t w = word(uint64_t(b) + 0x40 + 16 * k + i);
            n += std::snprintf(line + n, sizeof line - n, "%s%u,%u", i ? "," : "", w >> 16, w & 0xFFFF);
        }
    }
    std::fprintf(stderr, "%s\n", line);
}

/* The worker owner for the cohort's VM lifetime, created on first use. Called
 * with mutex held. */
bool owner_ready_locked(uint64_t vm) noexcept {
    if (owner_vm) return owner_vm == vm;
    if (owner_attempts >= kOwnerAttempts) return false;
    ++owner_attempts;
    const MagRenderMainOutcome created = owner.create(vm, kOwnerDraws, kOwnerBytes);
    stats.last_owner_status = uint32_t(created.status);
    if (created.status != MagRenderMainStatus::Ok) {
        stats.last_owner_detail = created.detail;
        report_owner_failure(created);
        return false;
    }
    owner_vm = vm;
    (void)owner.start_receipt_thread(kReceiptPeriodUs);
    return true;
}

#if MAG_MAIN_PACKET
/* Main's sort confirmation (see the header and the file comment). */
constexpr const MagRenderMainSortSeams& sort_seams = mag_render_main_sort_seams;
struct SortTicket {
    uint32_t container, lanes, spurs, workload, wake;
    uint16_t value;
    bool stale;  // a reset of its queue's ticket lanes was seen after it was recorded
};
/* The sort tickets of the armed Main phase. Guarded by mutex. */
struct SortSet {
    uint64_t occurrence;
    const ppu_context* context;
    std::array<SortTicket, 4> tickets;
    uint32_t shards;  // one bit per recorded shard
    bool rejected;    // a sort submission of this phase did not qualify
};
SortSet sorts{};
std::atomic<uint32_t> sort_lines{};
enum class SortOutcome : uint32_t { Confirmed, Shape, Stale, Wake, Timeout, Stopped };
const char* sort_name(SortOutcome outcome) noexcept {
    switch (outcome) {
    case SortOutcome::Confirmed: return "confirmed";
    case SortOutcome::Shape: return "shape";
    case SortOutcome::Stale: return "stale";
    case SortOutcome::Wake: return "wake_failed";
    case SortOutcome::Timeout: return "timeout";
    case SortOutcome::Stopped: return "stopped";
    }
    return "other";
}

/* Reads a ticket's queue: the container records tickets in its own ticket array, its lane block
 * holds that array, and its wake names a SPURS instance and a workload. False when any of it is
 * out of shape. */
bool sort_queue(uint32_t container, SortTicket& ticket) noexcept {
    if (!range(container, 0x30) || vm_read32(container + sort_seams.record_offset) != container ||
        vm_read32(container + sort_seams.array_offset) != sort_seams.ticket_array)
        return false;
    const uint64_t lanes = uint64_t(vm_read32(container)) + sort_seams.lanes_offset;
    const uint32_t spurs = vm_read32(container + sort_seams.spurs_offset);
    const uint32_t workload = vm_read32(container + sort_seams.workload_offset);
    if (!range(lanes, 16) || (spurs & 127) || !range(spurs, 128) || workload >= 32) return false;
    ticket.container = container;
    ticket.lanes = uint32_t(lanes);
    ticket.spurs = spurs;
    ticket.workload = workload;
    return true;
}
uint16_t lane(const SortTicket& ticket, unsigned n) noexcept { return vm_read16(uint64_t(ticket.lanes) + 2 * n); }
/* The queue is still the one the ticket was taken from: no reset seen, the same lane block, and
 * the highest pushed ticket (lane 0) not below this one. */
bool sort_current(const SortTicket& ticket) noexcept {
    return !ticket.stale && range(ticket.container, 4) &&
           uint64_t(vm_read32(ticket.container)) + sort_seams.lanes_offset == ticket.lanes &&
           lane(ticket, 0) >= ticket.value;
}
/* The game's own completion rule: lanes 1 to 7 have all reached the ticket. */
bool sort_done(const SortTicket& ticket) noexcept {
    uint16_t minimum = lane(ticket, 1);
    for (unsigned n = 2; n < 8; ++n) minimum = std::min(minimum, lane(ticket, n));
    std::atomic_thread_fence(std::memory_order_acquire);
    return minimum >= ticket.value;
}
/* Counts one preparation's outcome, with mutex held, and under the seam trace prints one line
 * per update (at most 256). */
SortOutcome sort_finish_locked(SortOutcome outcome, bool waited, uint64_t wait_us, unsigned pending) noexcept {
    auto& s = stats;
    switch (outcome) {
    case SortOutcome::Confirmed: count(s.sort_confirmed); break;
    case SortOutcome::Shape: count(s.sort_shape); break;
    case SortOutcome::Stale: count(s.sort_stale); break;
    case SortOutcome::Wake: count(s.sort_wake_failed); break;
    case SortOutcome::Timeout: count(s.sort_timeout); break;
    case SortOutcome::Stopped: count(s.sort_stopped); break;
    }
    if (outcome == SortOutcome::Timeout) ++s.sort_timeouts_in_row;
    else if (outcome == SortOutcome::Confirmed) s.sort_timeouts_in_row = 0;
    s.sort_last_pending = pending;
    if (waited) {
        count(s.sort_waits);
        s.sort_last_wait_us = wait_us > UINT32_MAX ? UINT32_MAX : uint32_t(wait_us);
        s.sort_wait_us_max = std::max(s.sort_wait_us_max, wait_us);
        s.sort_wait_us_total = wait_us > UINT64_MAX - s.sort_wait_us_total ? UINT64_MAX : s.sort_wait_us_total + wait_us;
        count(s.sort_wait_buckets[wait_us < 100 ? 0 : wait_us < 1000 ? 1 : wait_us < 4000 ? 2 : wait_us < 16000 ? 3 : 4]);
    }
    if (mag_render_seam_trace_active() && sort_lines.fetch_add(1, std::memory_order_relaxed) < 256) {
        const auto& t = sorts.tickets;
        std::fprintf(stderr,
                     "[mag-render-main-sort] phase=%" PRIu64 " outcome=%s waited=%u wait_us=%" PRIu64
                     " pending=%u shards=%x tickets=%u/%u/%u/%u queue=0x%x\n",
                     arm.occurrence, sort_name(outcome), unsigned(waited), wait_us, pending, sorts.shards,
                     unsigned(t[0].value), unsigned(t[1].value), unsigned(t[2].value), unsigned(t[3].value),
                     t[0].container);
    }
    return outcome;
}
/* Confirms, on the PPU thread inside the held submission, that this update's four Main sort
 * tickets have completed. Never assumes completion: every doubt is an outcome other than
 * Confirmed. */
SortOutcome confirm_sorts(const ppu_context* ctx) noexcept {
    using clock = std::chrono::steady_clock;
    std::vector<std::array<uint32_t, 3>> wakes;
    {
        std::lock_guard lock(mutex);
        if (stats.sort_timeouts_in_row >= mag_render_main_sort_timeouts_to_stop)
            return sort_finish_locked(SortOutcome::Stopped, false, 0, 0);
        if (sorts.occurrence != arm.occurrence || sorts.context != ctx || sorts.rejected || sorts.shards != 0xf)
            return sort_finish_locked(SortOutcome::Shape, false, 0, 0);
        unsigned pending = 0;
        for (const SortTicket& ticket : sorts.tickets) {
            if (!sort_current(ticket)) return sort_finish_locked(SortOutcome::Stale, false, 0, 0);
            if (sort_done(ticket)) continue;
            ++pending;
            const std::array<uint32_t, 3> wake{ticket.spurs, ticket.workload, ticket.wake};
            if (std::find(wakes.begin(), wakes.end(), wake) == wakes.end()) {
                try {
                    wakes.push_back(wake);
                } catch (...) {
                    return sort_finish_locked(SortOutcome::Wake, false, 0, pending);
                }
            }
        }
        if (!pending) return sort_finish_locked(SortOutcome::Confirmed, false, 0, 0);
    }
    // Repeat the queue's own workload wake, as its push did; never a completion of our own.
    const auto start = clock::now();
    const auto elapsed = [&] {
        return uint64_t(std::chrono::duration_cast<std::chrono::microseconds>(clock::now() - start).count());
    };
    for (const auto& wake : wakes)
        if (cellSpursReadyCountStore(reinterpret_cast<CellSpurs*>(uintptr_t(wake[0])), wake[1], wake[2])) {
            std::lock_guard lock(mutex);
            return sort_finish_locked(SortOutcome::Wake, true, elapsed(), unsigned(wakes.size()));
        }
    const auto deadline = start + std::chrono::milliseconds(MAG_RENDER_MAIN_SORT_WAIT_LIMIT_MS);
    for (;;) {
        {
            std::lock_guard lock(mutex);
            // Another arm would have replaced the set: nothing confirms these tickets any more.
            if (sorts.occurrence != arm.occurrence || sorts.context != ctx)
                return sort_finish_locked(SortOutcome::Stale, true, elapsed(), 0);
            unsigned pending = 0;
            for (const SortTicket& ticket : sorts.tickets) {
                if (!sort_current(ticket)) return sort_finish_locked(SortOutcome::Stale, true, elapsed(), 0);
                if (!sort_done(ticket)) ++pending;
            }
            if (!pending) return sort_finish_locked(SortOutcome::Confirmed, true, elapsed(), 0);
            if (clock::now() >= deadline) return sort_finish_locked(SortOutcome::Timeout, true, elapsed(), pending);
        }
        std::this_thread::yield();
    }
}
#endif
#if MAG_MAIN_PACKET
/* The window's guest reader: valid only during the preparation, which runs on
 * the PPU thread inside the held submission. */
int32_t read_guest(void*, uint32_t address, uint32_t bytes, uint8_t* out) {
    if (!out || !range(address, bytes)) return -1;
    std::memcpy(out, vm_base + address, bytes);
    return 0;
}
uint32_t low_word(uint64_t value) noexcept { return value <= UINT32_MAX ? uint32_t(value) : 0; }
/* The window's own declines start at 16 (lower codes are the host ABI's). */
constexpr uint32_t kFirstWindowCode = 16;
/* A window decline with its detail (what the window read), whether or not the seam trace is
 * on: per code, the first four, then at powers of two of that code's count. Called with mutex
 * held, after the code is counted. */
void report_decline(uint32_t code, uint32_t job, uint32_t user) noexcept {
    const uint64_t n = stats.packet_codes[code < MAG_RENDER_V212_MAIN_CODES ? code : MAG_RENDER_V212_MAIN_CODES - 1];
    if (n > 4 && (n & (n - 1))) return;
    char detail[1024];
    detail[0] = 0;
    (void)mag_render_adapter_v212_main_last_decline(detail, sizeof detail);
    // The job's own command-list header (job +0x280: list address, then count and bytes), next
    // to the user block the window was given, so a decline about the command list or the
    // cohort record shows where the job says its commands are.
    const bool readable = range(job + uint64_t(0x280), 8);
    const uint32_t shape = readable ? vm_read32(job + uint64_t(0x280)) : 0;
    const uint32_t list = readable ? vm_read32(job + uint64_t(0x284)) : 0;
    std::fprintf(stderr,
                 "[mag-render-main-decline] code=%u count=%" PRIu64 " job=0x%x user=0x%x commands=0x%x/%u/%u %s\n",
                 code, n, job, user, list, shape & 0xFFFF, (shape >> 16) & 0xFFF, detail);
}
/* The RSX address map the window reads asset textures through, from the runtime's located-range
 * accessor, which serves the same mapping the runtime's own texture reads use. RSX local memory
 * (CELL_GCM_LOCATION_LOCAL, 0): the guest address of offset 0, and the longest prefix the
 * accessor maps (bounded there by the configuration's local size and the guest), found by
 * bisection. I/O (CELL_GCM_LOCATION_MAIN, 1): each 1 MiB page's guest address, or unmapped. A
 * runtime with no local memory gives size 0, and the window's local textures decline. */
constexpr uint32_t kGcmLocal = 0, kGcmMain = 1;
bool located(uint32_t location, uint32_t offset, uint32_t bytes, uint32_t& ea) noexcept {
    uint32_t mapped = 0;
    return !cellGcmNativeReadLocatedRange(location, offset, bytes, &ea, &mapped) && mapped == bytes;
}
using IoPages = std::array<uint32_t, MAG_RENDER_V212_IO_PAGES>;
void rsx_address_map(MagRenderV212MainInput& input, IoPages& io) noexcept {
    uint32_t base = 0;
    if (located(kGcmLocal, 0, 1, base)) {
        uint64_t good = 1, bad = uint64_t(1) << 32;
        while (bad - good > 1) {
            const uint64_t mid = good + (bad - good) / 2;
            uint32_t at = 0;
            if (located(kGcmLocal, 0, uint32_t(mid), at) && at == base) good = mid;
            else bad = mid;
        }
        input.local_address = base;
        input.local_size = uint32_t(good);
    }
    for (uint32_t page = 0; page < MAG_RENDER_V212_IO_PAGES; ++page) {
        uint32_t ea = 0;
        io[page] = located(kGcmMain, page << 20, 1, ea) ? ea : MAG_RENDER_V212_IO_UNMAPPED;
    }
    input.io_pages = io.data();
    input.io_page_count = MAG_RENDER_V212_IO_PAGES;
}
/* Copies Main's sources and plans its packet, binding its targets through the
 * surface resolver under the owner's lifetime. Returns the packet's handle with
 * its imports and their borrowed generations, or 0 after counting why not. */
uint64_t prepare_packet(ppu_context* ctx, uint64_t vm, uint64_t source, uint32_t job, uint32_t user,
                        std::vector<MagRenderMainImport>& imports, std::vector<uint64_t>& generations) noexcept {
    MagRenderV212MainInput input{};
    input.abi_version = MAG_RENDER_V212_MAIN_ABI;
    input.struct_bytes = sizeof input;
    input.user_block = user;
    input.marker_base = low_word(ctx->gpr[25]);
    input.pass = low_word(ctx->gpr[19]);
    // Without confirmed tickets the window declines before reading the cohort.
    input.flags = confirm_sorts(ctx) == SortOutcome::Confirmed ? MAG_RENDER_V212_MAIN_SORT_COMPLETE : 0;
    input.vm = vm;
    input.invocation = source;
    input.ppu_owner = ctx->thread_id;
    input.pass_occurrence = arm.occurrence;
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
    // The RSX address map, read now (the mapping can change between updates).
    IoPages io_pages{};
    rsx_address_map(input, io_pages);
    MagRenderV212MainResult result{};
    // Without a host lifetime the window gets no resolver, and its targets decline.
    MagRenderMainSurfaceResolver resolver{&mag_render_main_surface_ops(), owner.host_lifetime()};
    const auto start = Timer::now();
    uint32_t code = mag_render_adapter_v212_main_prepare_with_surfaces(
        &input, read_guest, nullptr, resolver.owner_lifetime ? mag_render_main_resolve_surface : nullptr, &resolver,
        &result);
    const auto prepare_us = elapsed_us(start);
    uint64_t packet = code ? 0 : result.handle;
    if (packet && result.imports) {
        try {
            imports.resize(result.imports);
            generations.resize(result.imports);
        } catch (...) {
            imports.clear();
        }
        if (imports.size() != result.imports || generations.size() != result.imports ||
            mag_render_adapter_v212_main_imports(packet, imports.data(), result.imports) != result.imports ||
            mag_render_adapter_v212_main_import_generations(packet, generations.data(), result.imports) !=
                result.imports) {
            (void)mag_render_adapter_v212_main_release(packet);
            imports.clear();
            generations.clear();
            packet = 0;
            code = MAG_RENDER_V212_MAIN_CODES - 1;
        }
    }
    std::lock_guard lock(mutex);
    count(stats.packet_codes[code < MAG_RENDER_V212_MAIN_CODES ? code : MAG_RENDER_V212_MAIN_CODES - 1]);
    if (code >= kFirstWindowCode) report_decline(code, job, user);
    count(packet ? stats.packets_prepared : stats.packets_declined);
    stats.last_packet_code = code;
    stats.last_packet_reason = result.packet_reason;
    record_locked(stats.prepare_time, prepare_us);
    stats.last_copy_bytes = result.copied_bytes;
    stats.last_draws = result.draws;
    stats.last_imports = result.imports;
    stats.last_cohort_items = result.cohort_items;
    if (code == MAG_RENDER_V212_MAIN_PACKET_DECLINED)
        count(stats.packet_reasons[result.packet_reason < MAG_RENDER_V212_MAIN_PACKET_REASONS
                                       ? result.packet_reason
                                       : MAG_RENDER_V212_MAIN_PACKET_REASONS - 1]);
    return packet;
}
#endif

/* Main's closing banks for the stream terminal: the restore bank and the nine end-of-Main banks,
 * pass +0x208 slots 7 to 16, which the original Main calls after its last draw
 * (docs/render-frontend/behavior/material-flush-job-v212.md, "What a skipped run must still
 * produce"). The pass record is r19 at the submission and names itself at +0x1FC. One that is out
 * of range or does not name itself gives zeros, which the terminal refuses by name (the original
 * then runs). */
constexpr uint32_t kPassBytes = 0x2f0, kPassSelf = 0x1fc, kClosingBanks = 0x208 + 4 * 7;
void closing_banks(const ppu_context* ctx, uint32_t (&banks)[10]) noexcept {
    for (uint32_t& bank : banks) bank = 0;
    const uint64_t pass = ctx->gpr[19];
    if (pass > UINT32_MAX || !range(pass, kPassBytes) || vm_read32(pass + kPassSelf) != pass) return;
    for (unsigned i = 0; i < 10; ++i) banks[i] = vm_read32(pass + kClosingBanks + 4 * i);
}

/* The owned path. True: skip the submit (the job's record is returned). */
bool own(ppu_context* ctx, uint32_t job, uint32_t user, const uint8_t (&block)[0x50]) noexcept {
    const uint64_t vm = mag_render_cohort_stats().vm;
    // Taken now: returning the job runs guest code that changes the registers.
    const QueueWake wake = queue_wake(ctx);
    if (!wake.valid) return decline(stats.wake_invalid);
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
        // The packet's position is reserved with its imports. On refusal the
        // empty Main uses a local slot and takes no native position.
        std::vector<MagRenderMainImport> imports;
        std::vector<uint64_t> generations;
        packet = prepare_packet(ctx, vm, source, job, user, imports, generations);
        if (packet) {
            const auto start = Timer::now();
            const MagRenderMainOutcome reserved =
                owner.reserve(imports.empty() ? nullptr : imports.data(), uint32_t(imports.size()), &ticket, nullptr,
                              generations.empty() ? nullptr : generations.data());
            const auto reserve_us = elapsed_us(start);
            {
                std::lock_guard lock(mutex);
                record_locked(stats.reserve_time, reserve_us);
            }
            if (reserved.status != MagRenderMainStatus::Ok) {
                (void)mag_render_adapter_v212_main_release(packet);
                packet = ticket = 0;
                std::lock_guard lock(mutex);
                stats.last_owner_status = uint32_t(reserved.status);
                stats.last_owner_detail = reserved.detail;
                count(stats.import_reserve_refused);
                report_reserve_refusal(reserved, stats.import_reserve_refused);
                count(stats.packets_released);
            }
        }
    }
#else
    (void)user;
#endif
    // An empty Main draws nothing natively, so it takes no native position:
    // on Vulkan a held position holds the runtime's original queue work until
    // the watch reports, which can deadlock a present (PC arm B4). Its slot is
    // resolved locally when the watch reports.
    const bool native = packet != 0;
    Slot* slot = take_slot(ticket, native);
    if (!slot) {
        if (native) (void)owner.abandon(ticket);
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
#if MAG_MAIN_PACKET
    // A packet position named in the arrival order arms its watch for arrival.
    slot->arrival = native && mag_render_frontend_arrival_active() != 0;
    slot->arming = slot->arrival;
    if (slot->arrival) binding.armed = watch_armed;
#endif
    MagRenderV212StreamInput input{};
    input.abi_version = MAG_RENDER_V212_STREAM_INPUT_ABI;
    input.struct_bytes = sizeof input;
    input.kind = MAG_RENDER_V212_RUN_MAIN;
    // Main's closing state, so the passes after it see the state the original leaves.
    input.flags = MAG_RENDER_V212_FLAG_WATCH | MAG_RENDER_V212_FLAG_MAIN_TAIL;
    closing_banks(ctx, input.main_tail);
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
        finish_job(ctx, job, wake, false);
        std::lock_guard lock(mutex);
        count(stats.owned);
        if (stats.owned <= kOwnedReported) {
            report_now_locked();
            report_queue(wake.module, stats.owned);
        }
        trace_locked();
        return true;
    }
    // Unless a report is still running (its cancel was refused), no report can
    // come: release the position unused. A running report claims it instead, so
    // the slot is never reused under a report that could still touch it.
    if (!report_pending && claim(*slot)) {
#if MAG_MAIN_PACKET
        disarm_arrival(*slot);
#endif
        abandon_position(*slot);
    }
    if (result.status != MAG_RENDER_TERMINAL_FAILED)
        return decline(result.status == MAG_RENDER_TERMINAL_WAITING ? stats.terminal_waiting
                                                                     : stats.terminal_declined);
    // A guest effect may have happened: never run the original after it.
    finish_job(ctx, job, wake, true);
    std::lock_guard lock(mutex);
    count(stats.terminal_failed);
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
    if (arm.depth != 1) return;
    arm.occurrence = stats.arms;
#if MAG_MAIN_PACKET
    // A new phase starts with no sort tickets.
    if (cutover()) sorts = SortSet{arm.occurrence, ctx, {}, 0, false};
#endif
}

MagRenderMainSubmissionArm::~MagRenderMainSubmissionArm() noexcept {
    if (armed_ && !--arm.depth) arm.context = nullptr;
}

bool mag_render_main_submission(ppu_context* ctx) noexcept {
    if (!ctx || !mag_render_hooks_enabled()) return false;
    // The lab capture switches (mag_render_main_capture.h) read before any decision; off, inert.
    mag_render_main_capture_submission(ctx, arm.depth && arm.context == ctx ? arm.occurrence : 0);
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
    if (refusal || !main_storage_valid(root)) {
        {
            std::lock_guard lock(mutex);
            stats.last_root_refusal = refusal ? refusal : MAG_RENDER_TERMINAL_DETAIL_INPUT;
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
    if (!cutover_armed()) return decline(stats.cutover_unarmed);
    {
        // The first armed submission prints the counters, whatever the trace's call count.
        static std::atomic<bool> first_armed{true};
        if (first_armed.exchange(false)) {
            std::lock_guard lock(mutex);
            report_now_locked();
        }
    }
    return own(ctx, uint32_t(job), user, block);
#else
    return decline(stats.compiled_out);
#endif
}

void mag_render_main_submission_submitted(ppu_context* ctx, uint64_t return_lr, uint64_t job,
                                          uint64_t wake) noexcept {
#if MAG_MAIN_PACKET
    if (!ctx || !mag_render_hooks_enabled() || !cutover() || !arm.depth || arm.context != ctx) return;
    unsigned site = 0;
    while (site < 4 && sort_seams.submit_lr[site] != return_lr) ++site;
    if (site == 4) return;
    std::lock_guard lock(mutex);
    if (sorts.occurrence != arm.occurrence || sorts.context != ctx) return;
    // Main's sort job, of family 0, with a ticket of a queue in shape that is still current.
    SortTicket ticket{};
    uint32_t shard = 4;
    if (job <= UINT32_MAX && range(job, seams.job_bytes) &&
        vm_read32(job + seams.job_type_offset) == sort_seams.sort_type) {
        const uint32_t user = vm_read32(job + seams.job_user_offset);
        if (range(user, sort_seams.family_offset + 4) && vm_read32(user + sort_seams.family_offset) == 0 &&
            sort_queue(vm_read32(job + sort_seams.queue_offset), ticket)) {
            ticket.value = vm_read16(job + sort_seams.ticket_offset);
            ticket.wake = uint32_t(wake);
            if (ticket.value && wake && wake <= 0xff && sort_current(ticket))
                shard = vm_read32(user + sort_seams.shard_offset);
        }
    }
    // Each shard once; anything else makes this phase's sort unconfirmable.
    if (shard >= 4 || (sorts.shards >> shard & 1)) {
        sorts.rejected = true;
        count(stats.sort_rejected);
        return;
    }
    sorts.tickets[shard] = ticket;
    sorts.shards |= 1u << shard;
    count(stats.sort_recorded);
#else
    (void)ctx, (void)return_lr, (void)job, (void)wake;
#endif
}

void mag_render_main_submission_queue_reset(uint64_t container, uint64_t array, bool all) noexcept {
#if MAG_MAIN_PACKET
    if (!mag_render_hooks_enabled() || !cutover()) return;
    // Arrays past the four a lane block holds are not understood: treated as a reset too.
    if (!all && array != sort_seams.ticket_array && array < 4) return;
    std::lock_guard lock(mutex);
    for (unsigned shard = 0; shard < 4; ++shard) {
        SortTicket& ticket = sorts.tickets[shard];
        if (!(sorts.shards >> shard & 1) || ticket.stale || ticket.container != container) continue;
        ticket.stale = true;
        count(stats.sort_reset_hits);
    }
#else
    (void)container, (void)array, (void)all;
#endif
}

MagRenderMainSubmissionStats mag_render_main_submission_stats() noexcept {
    std::lock_guard lock(mutex);
    return stats;
}
