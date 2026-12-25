#pragma once
/* Stage 1 of the Main cutover on retail 2.12, lab only
 * (docs/render-frontend/design/main-cutover.md, docs/render-frontend/retail-v2.12.md).
 *
 * The `main-submission` hook stage (tools/v212_render_hooks.py) arms a scope over
 * the Main phase and, at the material flush submission, skips the submit call
 * when mag_render_main_submission returns true. It returns false, and the
 * original submit runs, unless every one of these holds:
 * - the adapter's master switch is on (MAG_RENDER_ADAPTER=1);
 * - MAG_RENDER_MAIN_CUTOVER=1;
 * - the call is inside the armed Main phase on this thread;
 * - the job is Main's flush job, by its job type;
 * - its root input decodes (crates/mag-render-adapter-scene v212_stream_ffi.rs);
 * - the skipped push's queue wake is valid,
 * - the build enables ownership (MAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN), the
 *   owner reserves a position, and the stream terminal publishes.
 * Then the job's record goes back to the pool through the game's own return
 * path, the workload is woken and the submit is skipped. A return or wake
 * failure disarms later ownership. A terminal that failed after a possible guest
 * effect is final as well: the submit is skipped, the record returned, and the
 * hook disarms for the session. Any other refusal runs the original submit.
 *
 * With MAG_RENDER_ADAPTER_MAIN_SUBMISSION_PACKET as well, the owned path first
 * copies Main's sources and plans its packet (the 2.12 Main window,
 * mag_render_v212_main.h) with a predicted inherited state, binding its targets
 * by surface key through the surface resolver (mag_render_main_targets.h),
 * reserves the position with the packet's imports at the generations they were
 * resolved at, and commits the packet when the ring watch reports arrival and
 * the boundary registers read there confirm the prediction. The prediction is
 * the boundary state the previous arrival read. The window uploads its asset
 * textures through the RSX address map read from the runtime's located-range
 * accessor (local memory and the I/O pages) and imports only render targets.
 * Any decline or failure before the commit leaves the empty Main above
 * unchanged: the position is declined, the submission still owned. Nothing is
 * replayed after a commit.
 *
 * Before the copy, the packet build confirms that Main's sort jobs for this update have
 * completed: the cohort's Submit seam records the ticket of each of Main's four sort
 * submissions inside the armed phase, and the flush submission repeats the queue's own
 * workload wake and waits, bounded, until the queue's completion lanes pass every ticket. Only
 * then does it tell the window the sort is complete (MAG_RENDER_V212_MAIN_SORT_COMPLETE). A
 * missing, rejected or stale ticket, a failed wake or the deadline leaves the flag clear, and
 * the window declines with SortUnconfirmed (27) as before. Completion is never assumed.
 *
 * Every outcome is counted; MAG_RENDER_ADAPTER_SEAM_TRACE=1 prints the counters
 * (bounded). Each submission first reaches the default-off lab capture switches
 * (mag_render_main_capture.h), which only read. Built only with
 * MAG_RENDER_ADAPTER_MAIN_SUBMISSION. */
#include <cstdint>
#include "mag_render_v212_main.h"
struct ppu_context;

/* Retail 2.12 identities of the seam (docs/render-frontend/retail-v2.12.md). */
struct MagRenderMainSubmissionSeams {
    uint64_t main_phase_lr[2];     // the Main phase calls' return addresses
    uint64_t engine_toc;           // r2 at the flush submission
    uint64_t submit_lr;            // the submit call's return address (the continuation)
    uint32_t main_flush_type;      // Main's flush job type record (job +0x288)
    uint32_t job_type_offset, job_user_offset, job_bytes;
};
constexpr MagRenderMainSubmissionSeams mag_render_main_submission_seams{
    {0x1b7d74, 0x1b7e68}, 0x15eca10, 0x1ad8bc, 0x1769730, 0x288, 0x28c, 0x2b0,
};

/* Recorded values of the 2.12 stream contract
 * (docs/render-frontend/behavior/material-flush-job-v212.md): the stream limits.
 * Inputs to the terminal, never built into it. An owned Main passes no counter
 * additions: they go with a set-reference command the terminal does not emit,
 * and reproducing none of the three is consistent with every reader found
 * ("Readers of the other effects"). */
struct MagRenderMainSubmissionStream {
    uint32_t chunk_limit, wrap_threshold, state_limit, max_flips;
};
constexpr MagRenderMainSubmissionStream mag_render_main_submission_stream{
    8192, 8320, 0x1fec, 4,
};

/* Main's sort jobs and their job queue on retail 2.12, for the sort confirmation of the packet
 * build (docs/render-frontend/retail-v2.12.md, "Main's sort completion"). Identities and
 * guest-data offsets only. */
struct MagRenderMainSortSeams {
    uint64_t submit_lr[4];                  // the sort's four submissions' return addresses
    uint32_t sort_type;                     // Main's sort job type (job +0x288)
    uint32_t ticket_offset, queue_offset;   // job: the ticket (u16) and its queue container (u32)
    uint32_t shard_offset, family_offset;   // user block: the shard (0..3) and the family (0: Main)
    uint32_t record_offset, array_offset;   // container: the container and array that record tickets
    uint32_t spurs_offset, workload_offset; // container: the wake's SPURS instance and workload id
    uint32_t lanes_offset;                  // lane block (container +0): the ticket array's eight u16 lanes
    uint32_t ticket_array;                  // the array the tickets use
};
constexpr MagRenderMainSortSeams mag_render_main_sort_seams{
    {0x1abd74, 0x1abe74, 0x1abf74, 0x1ac074}, 0x1769c10, 0x2a0, 0x2a4, 0x0c, 0x14, 0x28, 0x2c, 0x04, 0x08, 0x70, 3,
};
/* The wait's bound: the v1.0 cohort observer's 2 s, never more. A lab test may shorten it. After
 * this many timeouts in a row the session stops waiting, and every later window declines at
 * SortUnconfirmed without a wait. */
#ifndef MAG_RENDER_MAIN_SORT_WAIT_LIMIT_MS
#define MAG_RENDER_MAIN_SORT_WAIT_LIMIT_MS 2000
#endif
static_assert(MAG_RENDER_MAIN_SORT_WAIT_LIMIT_MS > 0 && MAG_RENDER_MAIN_SORT_WAIT_LIMIT_MS <= 2000,
              "the sort wait is bounded by the v1.0 observer's deadline");
constexpr uint32_t mag_render_main_sort_timeouts_to_stop = 3;

/* The cohort's Submit seam, on the submission's return (packet builds; otherwise it does
 * nothing). Inside the armed Main phase on this thread, a submission returning to one of Main's
 * sort submissions records the job's ticket. wake: r5 at the submission's entry, the ready count
 * the submission stores. */
void mag_render_main_submission_submitted(ppu_context*, uint64_t return_lr, uint64_t job, uint64_t wake) noexcept;
/* The cohort's Reset and ResetAll seams, on entry (packet builds; otherwise it does nothing):
 * the ticket lanes of a queue container's array (every array when `all`) are about to be
 * rewritten, so a recorded ticket of that queue is stale. */
void mag_render_main_submission_queue_reset(uint64_t container, uint64_t array, bool all) noexcept;

/* The Main phase's arm scope: armed while the phase runs, when entered from one
 * of its two calls (checked by return address) with the master switch on. */
class MagRenderMainSubmissionArm {
public:
    explicit MagRenderMainSubmissionArm(ppu_context*) noexcept;
    ~MagRenderMainSubmissionArm() noexcept;
    MagRenderMainSubmissionArm(const MagRenderMainSubmissionArm&) = delete;
    MagRenderMainSubmissionArm& operator=(const MagRenderMainSubmissionArm&) = delete;

private:
    bool armed_{};
};

/* True: skip the submit call (the job's record was returned). See above. */
bool mag_render_main_submission(ppu_context*) noexcept;

/* Outcome counters. Each submission seen with the switch on and the cutover
 * on lands in exactly one of not_armed .. owned. */
struct MagRenderMainSubmissionStats {
    uint64_t arms, calls, cutover_off;
    uint64_t not_armed, toc, job_range, job_type, not_main, user_range, root_input;
    uint64_t latched, compiled_out, wake_invalid, no_vm, owner, reserve, slots, terminal_declined, terminal_waiting;
    uint64_t terminal_failed, owned;
    uint64_t jobs_returned, job_return_failed;
    uint64_t watch_arrived, watch_mismatch, watch_skipped, watch_expired, watch_vm_retired, watch_other;
    uint64_t position_declines, position_decline_failed, position_abandons, position_abandon_failed;
    uint32_t last_root_refusal, last_terminal_detail, last_terminal_step, last_owner_status;
    bool session_latched;
    // The packet arm (MAG_RENDER_ADAPTER_MAIN_SUBMISSION_PACKET); zero otherwise. Each owned
    // attempt that reaches preparation counts one code: 0 prepared, else the window's decline
    // (mag_render_v212_main.h); a packet decline also counts the builder's reason.
    uint64_t packet_codes[MAG_RENDER_V212_MAIN_CODES], packet_reasons[MAG_RENDER_V212_MAIN_PACKET_REASONS];
    uint64_t packets_prepared, packets_declined, import_reserve_refused, packets_released;
    uint64_t commits, commit_refused, commit_indeterminate, commit_failed, commit_lost;
    // Of commits, those whose packet came as ABI5 (with depth-colour steps).
    uint64_t commits_abi5;
    uint32_t last_packet_code, last_packet_reason, last_cohort_items, last_commit_status;
    // Wall time of each synchronous call, including refusals. Prepare excludes the sort wait.
    struct Timing { uint64_t calls, total_us, max_us; };
    Timing prepare_time, reserve_time, commit_time;
    uint64_t last_copy_bytes;
    uint32_t last_draws, last_imports;
    int32_t last_commit_detail;
    // Main's sort confirmation (packet builds; zero otherwise). Each preparation lands in exactly
    // one of sort_confirmed .. sort_stopped. sort_recorded and sort_rejected count the sort
    // submissions seen in armed phases; sort_reset_hits the queue resets that made a ticket stale.
    // Wait times are from the wake to the outcome, for the updates that waited.
    uint64_t sort_recorded, sort_rejected, sort_reset_hits;
    uint64_t sort_confirmed, sort_shape, sort_stale, sort_wake_failed, sort_timeout, sort_stopped;
    uint64_t sort_waits, sort_wait_us_total, sort_wait_us_max;
    uint64_t sort_wait_buckets[5];  // under 0.1 ms, 1 ms, 4 ms, 16 ms, and longer
    uint32_t sort_last_wait_us, sort_last_pending, sort_timeouts_in_row;
    // The inherited state (packet arm). Every arrived report reads the boundary registers:
    // boundary_snapshots, or boundary_snapshot_failed with last_snapshot_status. A snapshot after
    // one of the same VM is compared with it: boundary_same, boundary_changed or
    // boundary_unreadable (how often a prediction would have held). Each preparation is given the
    // last snapshot as its prediction (predictions_given) or none (predictions_missing). A packet
    // whose prediction the arrival does not confirm is declined: inherited_mismatch, or
    // inherited_unreadable when the snapshot failed or does not decode.
    uint64_t boundary_snapshots, boundary_snapshot_failed, boundary_same, boundary_changed, boundary_unreadable;
    uint64_t predictions_given, predictions_missing, inherited_mismatch, inherited_unreadable;
    int32_t last_snapshot_status;
    // The native status behind the last owner create failure (MagRenderMainOutcome::detail).
    int32_t last_owner_detail;
    // Owned-build submissions declined because the cutover's arm file was absent, and empty-Main
    // slots resolved locally (no native position) when their watch reported.
    uint64_t cutover_unarmed, local_resolved;
    // The job queue's wake after each returned owned Main (stored, failed with the last status).
    uint64_t queue_wakes, queue_wake_failed;
    int32_t last_wake_status;
    // The arrival commit (packet arm, MAG_RENDER_MAIN_ARRIVAL_COMMIT=1 with the runtime's version-2
    // Vulkan queue order; zero otherwise). A packet position's watch cookie is armed when the watch
    // is (arrival_armed, or arrival_arm_refused). An arrived report takes the hold the runtime
    // started there before it commits (arrival_taken, or arrival_take_refused, which declines);
    // a packet whose watch was not armed is declined at arrival (arrival_unarmed). A watch
    // cancelled before it could report is disarmed (arrival_disarmed). last_arrival_status: the
    // last refusal.
    uint64_t arrival_armed, arrival_arm_refused, arrival_taken, arrival_take_refused, arrival_unarmed;
    uint64_t arrival_disarmed;
    int32_t last_arrival_status;
};
MagRenderMainSubmissionStats mag_render_main_submission_stats() noexcept;
