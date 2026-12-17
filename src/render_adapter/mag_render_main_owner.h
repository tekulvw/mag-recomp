#pragma once
/* Game-side owner of Main's native scene worker for one VM lifetime
 * (docs/render-frontend/design/main-cutover.md, "Interfaces to build", item 4).
 *
 * It borrows the host renderer's device owner (Vulkan on Windows and Linux,
 * Metal on macOS) and creates a scene-only worker on it; reserves queue
 * positions whose imported surfaces are borrowed by surface key and bound at
 * the reservation; commits a scene packet into a reserved position, or declines
 * or abandons it; and drains terminal receipts, off the FIFO thread, into
 * completion facts.
 *
 * Built only with MAG_RENDER_ADAPTER (and so with the native frontend). Nothing
 * calls it yet. Every entry point returns at once, doing nothing, while the
 * adapter's master switch is off.
 *
 * Statuses of the worker's C ABI keep their meaning: negative is definitely
 * uncommitted, zero accepted, positive indeterminate. An indeterminate result
 * is latched: the owner then refuses every further reservation and commit, and
 * never retries or replays the operation. Releases (decline, abandon, vm_end)
 * still run. */
#include "mag_render_scene_packet.h"
#include <atomic>
#include <condition_variable>
#include <cstdint>
#include <deque>
#include <map>
#include <mutex>
#include <thread>
#include <vector>
#include "mag_render_host_bridge.h"

enum class MagRenderMainStatus : uint32_t {
    Ok = 0,
    SwitchOff,         // the adapter's master switch is off; nothing was done
    Invalid,           // bad argument; nothing was done (a ticket stays usable)
    NotCreated,        // no worker: create was not called or did not succeed
    AlreadyCreated,    // create was called successfully before
    Ended,             // vm_end already ended this owner's VM lifetime
    Latched,           // an earlier indeterminate result latched the owner
    UnknownTicket,     // the ticket was never issued or was already used
    BorrowOwnerFailed, // mag_render_frontend_borrow_owner_v2 failed (detail)
    RetainOwnerFailed, // the borrowed owner's retain failed (detail)
    CreateFailed,      // mag_render_client_worker_create_scene_v2 failed (detail)
    BorrowImageFailed, // mag_render_frontend_borrow_image failed (detail); nothing reserved
    Refused,           // the worker returned a definite refusal (negative detail)
    Indeterminate,     // the worker returned an indeterminate result (positive detail); now latched
    CloseFailed,       // the worker's close refused (detail; -4: results still pending): call vm_end again
    Error,             // the owner could not record its own state (allocation); nothing was called
};
/* detail is the native status behind status, or 0. */
struct MagRenderMainOutcome {
    MagRenderMainStatus status;
    int32_t detail;
};
/* One surface the positioned commit imports: packet image index, the planes the
 * commit requires already initialized (COLOR1/DEPTH2/STENCIL4), the packet's
 * opaque nonzero source key, and the host surface borrowed for it. */
struct MagRenderMainImport {
    uint32_t image, required_planes;
    uint64_t source_key;
    uint32_t surface, reserved;
};
/* A terminal receipt as a completion fact. ticket is the owner's ticket, or 0
 * for a receipt of no ticket this owner issued. gpu_ok: the worker reported
 * the ticket's work completed without failure (a declined ticket completes
 * with nothing drawn). Completion is not presentation. */
struct MagRenderMainCompletion {
    uint64_t ticket, native_ticket;
    int32_t status;
    uint32_t flags;
    bool gpu_ok, declined;
    MagRenderClientSource source;
    uint64_t admitted_items, omitted_items, draws;
};
struct MagRenderMainOwnerStats {
    uint64_t vm, worker;
    uint64_t creates, create_failed, owner_borrow_failed, owner_retain_failed;
    uint64_t reserves, reserve_refused, image_borrow_failed;
    uint64_t commits, commit_refused, commit_declines;
    uint64_t declines, decline_refused, abandons, abandon_refused;
    uint64_t unknown_tickets, latched_refusals, indeterminate;
    uint64_t receipts, gpu_completed, gpu_failed, unmatched_receipts, completions_dropped;
    uint64_t closes, close_failed, owner_released, vm_ends;
    int32_t latched_status;
    bool created, latched, ended;
};

class MagRenderMainOwner {
public:
    MagRenderMainOwner() = default;
    /* Ends the VM lifetime if vm_end was not called (no close wait). */
    ~MagRenderMainOwner();
    MagRenderMainOwner(const MagRenderMainOwner&) = delete;
    MagRenderMainOwner& operator=(const MagRenderMainOwner&) = delete;

    /* Borrows and retains the host owner, then creates a scene-only worker on
     * it. On failure nothing is held and the exact failing step is reported. */
    MagRenderMainOutcome create(uint64_t vm, uint32_t max_draws, uint64_t max_bytes) noexcept;
    /* Reserves the next queue position with these imports bound now (none:
     * a position-only reservation). receipt (optional) is the reservation's
     * receipt, which the position's commit will carry. generations (optional,
     * one per import, 0: unchecked) are the generations the caller resolved
     * each surface at: an image borrowed now at another generation is refused
     * as BorrowImageFailed with detail -3, and nothing is reserved. *ticket is
     * set on Ok. */
    MagRenderMainOutcome reserve(const MagRenderMainImport* imports, uint32_t count, uint64_t* ticket,
                                 MagRenderClientReceipt* receipt = nullptr,
                                 const uint64_t* generations = nullptr) noexcept;
    /* Commits the packet (target and frame null) into the ticket's position,
     * with the reservation's imports. Uses the ticket unless the arguments are
     * invalid. A definite refusal declines the position. */
    MagRenderMainOutcome commit(uint64_t ticket, const MagRenderScenePacketV3Desc* packet,
                                MagRenderClientReceipt* receipt = nullptr) noexcept;
    /* As commit, for an ABI5 packet (one with depth-colour steps), through the
     * worker's ABI5 entry, which runs the steps before the passes they precede. */
    MagRenderMainOutcome commit_v5(uint64_t ticket, const MagRenderScenePacketV5Desc* packet,
                                   MagRenderClientReceipt* receipt = nullptr) noexcept;
    /* Declines a position whose receipt the host published: its ticket
     * completes with nothing drawn. Uses the ticket. */
    MagRenderMainOutcome decline(uint64_t ticket) noexcept;
    /* Releases an unpublished position unused. Uses the ticket. */
    MagRenderMainOutcome abandon(uint64_t ticket) noexcept;
    /* Takes up to max published receipts and records them as completion facts.
     * Never waits; safe on any thread, concurrently with the calls above.
     * Returns the number taken. */
    uint32_t drain_receipts(uint32_t max = 64) noexcept;
    /* Drains on a helper thread every period_us microseconds until stopped or
     * vm_end. Not a FIFO thread. Invalid when one is already running. */
    MagRenderMainOutcome start_receipt_thread(uint32_t period_us) noexcept;
    void stop_receipt_thread() noexcept;
    /* Takes up to capacity recorded completion facts, oldest first. */
    uint32_t take_completions(MagRenderMainCompletion* out, uint32_t capacity) noexcept;
    /* Abandons outstanding positions, drains, closes the worker and releases
     * the borrowed owner, in that order. A close refused because results are
     * still pending is retried with drains for up to close_wait_ms, then
     * reported as CloseFailed with the owner still held: call vm_end again.
     * Once ended, further calls return Ended; once started, reserve and commit
     * return Ended. */
    MagRenderMainOutcome vm_end(uint32_t close_wait_ms = 0) noexcept;
    MagRenderMainOwnerStats stats() const noexcept;
    /* The borrowed host owner's lifetime, which images are borrowed under; 0
     * when no worker is created or its VM lifetime ended. */
    uint64_t host_lifetime() const noexcept;

private:
    struct Position {
        uint64_t native_ticket;
        std::vector<MagRenderPacketImageRequirement> requirements;
        std::vector<MagRenderPacketImageBinding> bindings;
    };
    struct Awaiting {
        uint64_t ticket;
        bool declined;
    };
    MagRenderMainOutcome gate_locked(bool releasing) noexcept;
    MagRenderMainOutcome release_position(uint64_t ticket, bool declined) noexcept;
    template <typename Submit>
    MagRenderMainOutcome commit_with(uint64_t ticket, MagRenderClientReceipt* receipt, Submit&& submit) noexcept;
    void latch(int32_t status) noexcept;
    void record(const MagRenderClientReceipt&) noexcept;
    void receipt_loop(uint32_t period_us) noexcept;

    // Serializes every call into the worker except take_receipt.
    std::mutex calls_;
    // Guards everything below; never held across a worker call.
    mutable std::mutex state_;
    MagRenderHostOwnerV2 owner_{};
    bool owner_held_{};
    std::atomic<uint64_t> worker_{0};
    uint64_t next_ticket_{1};
    std::map<uint64_t, Position> positions_;
    std::map<uint64_t, Awaiting> by_native_; // native ticket -> owner ticket, until its terminal
    bool ending_{};
    std::deque<MagRenderMainCompletion> completions_;
    MagRenderMainOwnerStats stats_{};
    // Receipt helper thread.
    std::mutex thread_mutex_;
    std::condition_variable wake_;
    bool stop_{};
    std::thread thread_;
};
