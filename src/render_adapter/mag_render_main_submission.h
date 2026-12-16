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
 * - the build enables ownership (MAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN), the
 *   owner reserves a position, and the stream terminal publishes.
 * Then the job's record goes back to the pool through the game's own return
 * path and the submit is skipped. A terminal that failed after a possible guest
 * effect is final as well: the submit is skipped, the record returned, and the
 * hook disarms for the session. Any other refusal runs the original submit.
 *
 * With MAG_RENDER_ADAPTER_MAIN_SUBMISSION_PACKET as well, the owned path first
 * copies Main's sources and plans its packet (the 2.12 Main window,
 * mag_render_v212_main.h) with a predicted inherited state, reserves the position
 * with the packet's imports, and commits the packet when the ring watch reports
 * arrival and the boundary registers read there confirm the prediction. The
 * prediction is the boundary state the previous arrival read. Any decline or
 * failure before the commit leaves the empty Main above unchanged: the position
 * is declined, the submission still owned. Nothing is replayed after a commit.
 *
 * Every outcome is counted; MAG_RENDER_ADAPTER_SEAM_TRACE=1 prints the counters
 * (bounded). Built only with MAG_RENDER_ADAPTER_MAIN_SUBMISSION. */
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
    uint64_t latched, compiled_out, no_vm, owner, reserve, slots, terminal_declined, terminal_waiting;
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
    uint32_t last_packet_code, last_packet_reason, last_cohort_items, last_commit_status;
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
};
MagRenderMainSubmissionStats mag_render_main_submission_stats() noexcept;
