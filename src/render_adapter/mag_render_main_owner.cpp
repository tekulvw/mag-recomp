/* Game-side owner of Main's native scene worker (see the header). Two locks:
 * calls_ serializes this owner's calls into the worker, so the worker never
 * sees two of them at once, and state_ guards the owner's own records and is
 * never held across a worker call. Receipts are taken without calls_: the
 * worker's take_receipt never waits and never contends with its other
 * callers, so a drain proceeds while a reservation or commit is in progress. */
#include "mag_render_main_owner.h"
#include "mag_render_adapter_switch.h"
#include <chrono>
#include <utility>

namespace {
constexpr size_t kMaxCompletions = 256;
constexpr uint32_t kMaxImports = 1024;
constexpr int32_t kBusy = -4;
void count(uint64_t& value) noexcept {
    if (value != UINT64_MAX) ++value;
}
MagRenderMainOutcome outcome(MagRenderMainStatus status, int32_t detail = 0) noexcept { return {status, detail}; }
MagRenderClientReceipt empty_receipt() noexcept {
    MagRenderClientReceipt receipt{};
    receipt.abi_version = MAG_RENDER_CLIENT_ABI;
    receipt.struct_size = sizeof receipt;
    return receipt;
}
}  // namespace

MagRenderMainOwner::~MagRenderMainOwner() {
    stop_receipt_thread();
    (void)vm_end(0);
}

void MagRenderMainOwner::latch(int32_t status) noexcept {
    std::lock_guard lock(state_);
    count(stats_.indeterminate);
    if (!stats_.latched) {
        stats_.latched = true;
        stats_.latched_status = status;
    }
}

/* Called with state_ held. Releases (decline, abandon) still run while latched. */
MagRenderMainOutcome MagRenderMainOwner::gate_locked(bool releasing) noexcept {
    if (stats_.ended || (ending_ && !releasing)) return outcome(MagRenderMainStatus::Ended);
    if (!stats_.created) return outcome(MagRenderMainStatus::NotCreated);
    if (stats_.latched && !releasing) {
        count(stats_.latched_refusals);
        return outcome(MagRenderMainStatus::Latched, stats_.latched_status);
    }
    return outcome(MagRenderMainStatus::Ok);
}

MagRenderMainOutcome MagRenderMainOwner::create(uint64_t vm, uint32_t max_draws, uint64_t max_bytes) noexcept {
    if (!mag_render_hooks_enabled()) return outcome(MagRenderMainStatus::SwitchOff);
    try {
        std::lock_guard calls(calls_);
        {
            std::lock_guard lock(state_);
            if (stats_.ended || ending_) return outcome(MagRenderMainStatus::Ended);
            if (stats_.created) return outcome(MagRenderMainStatus::AlreadyCreated);
            if (!max_draws || !max_bytes) return outcome(MagRenderMainStatus::Invalid);
            stats_.vm = vm;
        }
        MagRenderHostOwnerV2 owner{};
        owner.abi_version = 2;
        owner.struct_size = sizeof owner;
        int status = mag_render_frontend_borrow_owner_v2(&owner);
        if (!status && (!owner.base.retain || !owner.base.release)) status = -1;
        if (status) {
            std::lock_guard lock(state_);
            count(stats_.owner_borrow_failed);
            return outcome(MagRenderMainStatus::BorrowOwnerFailed, status);
        }
        // The borrowed metadata is unretained: pin it for the VM lifetime.
        status = owner.base.retain(owner.base.userdata, owner.base.lifetime);
        if (status) {
            std::lock_guard lock(state_);
            count(stats_.owner_retain_failed);
            return outcome(MagRenderMainStatus::RetainOwnerFailed, status);
        }
        uint64_t worker = 0;
        status = mag_render_client_worker_create_scene_v2(&owner, max_draws, max_bytes, &worker);
        if (status || !worker) {
            owner.base.release(owner.base.userdata, owner.base.lifetime);
            std::lock_guard lock(state_);
            count(stats_.create_failed);
            return outcome(MagRenderMainStatus::CreateFailed, status ? status : -6);
        }
        std::lock_guard lock(state_);
        owner_ = owner;
        owner_held_ = true;
        worker_.store(worker, std::memory_order_release);
        stats_.worker = worker;
        stats_.created = true;
        count(stats_.creates);
        return outcome(MagRenderMainStatus::Ok);
    } catch (...) {
        return outcome(MagRenderMainStatus::Error);
    }
}

MagRenderMainOutcome MagRenderMainOwner::reserve(const MagRenderMainImport* imports, uint32_t count_in, uint64_t* ticket,
                                                 MagRenderClientReceipt* receipt,
                                                 const uint64_t* generations) noexcept {
    if (!mag_render_hooks_enabled()) return outcome(MagRenderMainStatus::SwitchOff);
    if (!ticket || (count_in && !imports) || count_in > kMaxImports) return outcome(MagRenderMainStatus::Invalid);
    *ticket = 0;
    for (uint32_t i = 0; i < count_in; ++i)
        if (!imports[i].source_key || imports[i].reserved) return outcome(MagRenderMainStatus::Invalid);
    try {
        std::lock_guard calls(calls_);
        uint64_t worker = 0, lifetime = 0;
        {
            std::lock_guard lock(state_);
            const MagRenderMainOutcome gate = gate_locked(false);
            if (gate.status != MagRenderMainStatus::Ok) return gate;
            worker = worker_.load(std::memory_order_acquire);
            lifetime = owner_.base.lifetime;
        }
        Position position{};
        position.requirements.reserve(count_in);
        position.bindings.reserve(count_in);
        for (uint32_t i = 0; i < count_in; ++i) {
            const MagRenderMainImport& import = imports[i];
            MagRenderHostImage image{};
            image.abi_version = MAG_RENDER_HOST_IMAGE_ABI;
            image.struct_size = sizeof image;
            int status = mag_render_frontend_borrow_image(lifetime, import.surface, &image);
            // Not the allocation the caller resolved: refused as stale.
            if (!status && generations && generations[i] && image.resource_generation != generations[i]) status = -3;
            if (status) {
                std::lock_guard lock(state_);
                count(stats_.image_borrow_failed);
                return outcome(MagRenderMainStatus::BorrowImageFailed, status);
            }
            position.requirements.push_back({import.image, import.required_planes, import.source_key});
            MagRenderPacketImageBinding binding{};
            binding.image = import.image;
            binding.source_key = import.source_key;
            binding.host = image;
            binding.validate_planes = mag_render_frontend_validate_image_planes;
            position.bindings.push_back(binding);
        }
        MagRenderClientReceipt reserved = empty_receipt();
        const int status =
            count_in ? mag_render_client_worker_reserve_position_imported(worker, position.requirements.data(), count_in,
                                                                          position.bindings.data(), count_in, &reserved)
                     : mag_render_client_worker_reserve_position(worker, &reserved);
        if (receipt) *receipt = reserved;
        if (status > 0 || (!status && !reserved.ticket)) {
            // Indeterminate (or an accepted position without a ticket to name it):
            // never retried. vm_end's close releases any position the worker holds.
            latch(status > 0 ? status : 1);
            return outcome(MagRenderMainStatus::Indeterminate, status > 0 ? status : 1);
        }
        if (status < 0) {
            std::lock_guard lock(state_);
            count(stats_.reserve_refused);
            return outcome(MagRenderMainStatus::Refused, status);
        }
        position.native_ticket = reserved.ticket;
        try {
            std::lock_guard lock(state_);
            const uint64_t handle = next_ticket_;
            by_native_.emplace(reserved.ticket, handle);
            try {
                positions_.emplace(handle, std::move(position));
            } catch (...) {
                by_native_.erase(reserved.ticket);
                throw;
            }
            ++next_ticket_;
            count(stats_.reserves);
            *ticket = handle;
            return outcome(MagRenderMainStatus::Ok);
        } catch (...) {
            // Could not record it: release it unused rather than hold the queue.
            (void)mag_render_client_worker_abandon_position(worker, reserved.ticket);
            return outcome(MagRenderMainStatus::Error);
        }
    } catch (...) {
        return outcome(MagRenderMainStatus::Error);
    }
}

/* commit's body: submit calls the worker's positioned entry for the packet's ABI. */
template <typename Submit>
MagRenderMainOutcome MagRenderMainOwner::commit_with(uint64_t ticket, MagRenderClientReceipt* receipt,
                                                     Submit&& submit) noexcept {
    try {
        std::lock_guard calls(calls_);
        uint64_t worker = 0;
        Position position{};
        {
            std::lock_guard lock(state_);
            const MagRenderMainOutcome gate = gate_locked(false);
            if (gate.status != MagRenderMainStatus::Ok) return gate;
            const auto found = positions_.find(ticket);
            if (found == positions_.end()) {
                count(stats_.unknown_tickets);
                return outcome(MagRenderMainStatus::UnknownTicket);
            }
            // Used from here on, whatever the worker answers.
            position = std::move(found->second);
            positions_.erase(found);
            worker = worker_.load(std::memory_order_acquire);
        }
        MagRenderClientReceipt committed = empty_receipt();
        const int status = submit(worker, position, &committed);
        if (receipt) *receipt = committed;
        if (status > 0) {
            // Indeterminate: the packet may be on the GPU. Never declined or replayed.
            latch(status);
            return outcome(MagRenderMainStatus::Indeterminate, status);
        }
        if (status < 0) {
            // Definitely uncommitted. The host already published this position's
            // receipt, so decline it: its ticket then completes with nothing drawn.
            // STALE means the worker already released (and declined) it.
            const int declined = mag_render_client_worker_decline_position(worker, position.native_ticket);
            if (declined > 0) latch(declined);
            std::lock_guard lock(state_);
            count(stats_.commit_refused);
            if (!declined) count(stats_.commit_declines);
            return outcome(MagRenderMainStatus::Refused, status);
        }
        std::lock_guard lock(state_);
        count(stats_.commits);
        return outcome(MagRenderMainStatus::Ok);
    } catch (...) {
        return outcome(MagRenderMainStatus::Error);
    }
}

MagRenderMainOutcome MagRenderMainOwner::commit(uint64_t ticket, const MagRenderScenePacketV3Desc* packet,
                                                MagRenderClientReceipt* receipt) noexcept {
    if (!mag_render_hooks_enabled()) return outcome(MagRenderMainStatus::SwitchOff);
    if (!ticket || !packet) return outcome(MagRenderMainStatus::Invalid);
    return commit_with(ticket, receipt, [packet](uint64_t worker, const Position& position,
                                                 MagRenderClientReceipt* committed) {
        const uint32_t imports = uint32_t(position.requirements.size());
        return mag_render_client_worker_submit_scene_subgraph_imported_v3_at(
            worker, packet, position.requirements.data(), imports, position.bindings.data(), imports,
            position.native_ticket, committed);
    });
}

MagRenderMainOutcome MagRenderMainOwner::commit_v5(uint64_t ticket, const MagRenderScenePacketV5Desc* packet,
                                                   MagRenderClientReceipt* receipt) noexcept {
    if (!mag_render_hooks_enabled()) return outcome(MagRenderMainStatus::SwitchOff);
    if (!ticket || !packet) return outcome(MagRenderMainStatus::Invalid);
    return commit_with(ticket, receipt, [packet](uint64_t worker, const Position& position,
                                                 MagRenderClientReceipt* committed) {
        const uint32_t imports = uint32_t(position.requirements.size());
        return mag_render_client_worker_submit_scene_subgraph_imported_v5_at(
            worker, packet, position.requirements.data(), imports, position.bindings.data(), imports,
            position.native_ticket, committed);
    });
}

MagRenderMainOutcome MagRenderMainOwner::release_position(uint64_t ticket, bool decline) noexcept {
    if (!mag_render_hooks_enabled()) return outcome(MagRenderMainStatus::SwitchOff);
    if (!ticket) return outcome(MagRenderMainStatus::Invalid);
    try {
        std::lock_guard calls(calls_);
        uint64_t worker = 0, native = 0;
        {
            std::lock_guard lock(state_);
            const MagRenderMainOutcome gate = gate_locked(true);
            if (gate.status != MagRenderMainStatus::Ok) return gate;
            const auto found = positions_.find(ticket);
            if (found == positions_.end()) {
                count(stats_.unknown_tickets);
                return outcome(MagRenderMainStatus::UnknownTicket);
            }
            native = found->second.native_ticket;
            positions_.erase(found);
            worker = worker_.load(std::memory_order_acquire);
        }
        const int status = decline ? mag_render_client_worker_decline_position(worker, native)
                                   : mag_render_client_worker_abandon_position(worker, native);
        if (status > 0) {
            latch(status);
            return outcome(MagRenderMainStatus::Indeterminate, status);
        }
        std::lock_guard lock(state_);
        if (status < 0) {
            count(decline ? stats_.decline_refused : stats_.abandon_refused);
            return outcome(MagRenderMainStatus::Refused, status);
        }
        count(decline ? stats_.declines : stats_.abandons);
        // An abandoned position publishes no terminal receipt.
        if (!decline) by_native_.erase(native);
        return outcome(MagRenderMainStatus::Ok);
    } catch (...) {
        return outcome(MagRenderMainStatus::Error);
    }
}

MagRenderMainOutcome MagRenderMainOwner::decline(uint64_t ticket) noexcept { return release_position(ticket, true); }
MagRenderMainOutcome MagRenderMainOwner::abandon(uint64_t ticket) noexcept { return release_position(ticket, false); }

void MagRenderMainOwner::record(const MagRenderClientReceipt& receipt) noexcept {
    try {
        std::lock_guard lock(state_);
        count(stats_.receipts);
        MagRenderMainCompletion fact{};
        fact.native_ticket = receipt.ticket;
        fact.status = receipt.status;
        fact.flags = receipt.flags;
        fact.declined = (receipt.flags & MAG_RENDER_CLIENT_DECLINED) != 0;
        fact.gpu_ok = !fact.declined && receipt.status == 0 &&
                      !(receipt.flags & (MAG_RENDER_CLIENT_FAILED | MAG_RENDER_CLIENT_UNCERTAIN));
        fact.source = receipt.source;
        fact.admitted_items = receipt.admitted_items;
        fact.omitted_items = receipt.omitted_items;
        fact.draws = receipt.draws;
        const auto awaiting = by_native_.find(receipt.ticket);
        if (awaiting != by_native_.end()) {
            fact.ticket = awaiting->second;
            by_native_.erase(awaiting);
        } else {
            count(stats_.unmatched_receipts);
        }
        if (fact.declined) count(stats_.terminal_declines);
        else count(fact.gpu_ok ? stats_.gpu_completed : stats_.gpu_failed);
        if (completions_.size() >= kMaxCompletions) {
            completions_.pop_front();
            count(stats_.completions_dropped);
        }
        completions_.push_back(fact);
    } catch (...) {
        // The fact is lost; the receipt was already counted when the lock was held.
    }
}

uint32_t MagRenderMainOwner::drain_receipts(uint32_t max) noexcept {
    if (!mag_render_hooks_enabled()) return 0;
    // Worker ids are never reused: a closed worker's id refuses (-3) instead
    // of reaching another worker.
    const uint64_t worker = worker_.load(std::memory_order_acquire);
    if (!worker) return 0;
    uint32_t taken = 0;
    while (taken < max) {
        MagRenderClientReceipt receipt = empty_receipt();
        if (mag_render_client_worker_take_receipt(worker, &receipt)) break;
        record(receipt);
        ++taken;
    }
    return taken;
}

// Helper and shutdown only, with calls_ held. Taking the outbox alone
// cannot retire the last GPU submission when no more frames arrive.
void MagRenderMainOwner::poll_pending_locked() noexcept {
    {
        std::lock_guard lock(state_);
        if (by_native_.size() <= positions_.size()) return;
    }
    MagRenderClientReceipt receipt = empty_receipt();
    if (!mag_render_client_worker_poll(worker_.load(std::memory_order_acquire), &receipt)) {
        record(receipt);
        // A poll can publish additional receipts in the same pass.
        (void)drain_receipts(UINT32_MAX);
    }
}

void MagRenderMainOwner::receipt_loop(uint32_t period_us) noexcept {
    try {
        std::unique_lock lock(thread_mutex_);
        while (!stop_) {
            lock.unlock();
            (void)drain_receipts();
            {
                std::unique_lock calls(calls_, std::try_to_lock);
                if (calls.owns_lock()) poll_pending_locked();
            }
            lock.lock();
            wake_.wait_for(lock, std::chrono::microseconds(period_us), [this] { return stop_; });
        }
    } catch (...) {
    }
}

MagRenderMainOutcome MagRenderMainOwner::start_receipt_thread(uint32_t period_us) noexcept {
    if (!mag_render_hooks_enabled()) return outcome(MagRenderMainStatus::SwitchOff);
    if (!period_us) return outcome(MagRenderMainStatus::Invalid);
    try {
        {
            // Draining still runs while latched.
            std::lock_guard lock(state_);
            if (ending_) return outcome(MagRenderMainStatus::Ended);
            const MagRenderMainOutcome gate = gate_locked(true);
            if (gate.status != MagRenderMainStatus::Ok) return gate;
        }
        std::lock_guard lock(thread_mutex_);
        if (thread_.joinable()) return outcome(MagRenderMainStatus::Invalid);
        stop_ = false;
        thread_ = std::thread([this, period_us] { receipt_loop(period_us); });
        return outcome(MagRenderMainStatus::Ok);
    } catch (...) {
        return outcome(MagRenderMainStatus::Error);
    }
}

void MagRenderMainOwner::stop_receipt_thread() noexcept {
    try {
        std::thread thread;
        {
            std::lock_guard lock(thread_mutex_);
            stop_ = true;
            thread = std::move(thread_);
        }
        wake_.notify_all();
        if (thread.joinable() && thread.get_id() != std::this_thread::get_id()) thread.join();
        else if (thread.joinable()) thread.detach();
    } catch (...) {
    }
}

MagRenderMainOutcome MagRenderMainOwner::vm_end(uint32_t close_wait_ms) noexcept {
    if (!mag_render_hooks_enabled()) return outcome(MagRenderMainStatus::SwitchOff);
    stop_receipt_thread();
    try {
        std::lock_guard calls(calls_);
        std::map<uint64_t, Position> outstanding;
        uint64_t worker = 0;
        {
            std::lock_guard lock(state_);
            if (stats_.ended) return outcome(MagRenderMainStatus::Ended);
            ending_ = true;
            outstanding.swap(positions_);
            worker = worker_.load(std::memory_order_acquire);
        }
        // 1. Abandon outstanding positions.
        for (const auto& [ticket, position] : outstanding) {
            (void)ticket;
            const int status = mag_render_client_worker_abandon_position(worker, position.native_ticket);
            if (status > 0) latch(status);
            std::lock_guard lock(state_);
            count(status ? stats_.abandon_refused : stats_.abandons);
            if (!status) by_native_.erase(position.native_ticket);
        }
        if (worker) {
            // 2. Drain. 3. Close, retrying while results are still pending.
            while (drain_receipts(UINT32_MAX)) {
            }
            const auto deadline = std::chrono::steady_clock::now() + std::chrono::milliseconds(close_wait_ms);
            for (;;) {
                poll_pending_locked();
                const int status = mag_render_client_worker_close(worker);
                if (!status) break;
                if (status != kBusy || std::chrono::steady_clock::now() >= deadline) {
                    if (status > 0) latch(status);
                    std::lock_guard lock(state_);
                    count(stats_.close_failed);
                    return outcome(MagRenderMainStatus::CloseFailed, status);
                }
                std::this_thread::sleep_for(std::chrono::milliseconds(1));
                while (drain_receipts(UINT32_MAX)) {
                }
            }
        }
        // 4. Release the borrowed owner.
        MagRenderHostOwnerV2 owner{};
        bool release = false;
        {
            std::lock_guard lock(state_);
            if (worker) count(stats_.closes);
            worker_.store(0, std::memory_order_release);
            stats_.created = false;
            stats_.ended = true;
            count(stats_.vm_ends);
            by_native_.clear();
            release = owner_held_;
            owner = owner_;
            owner_held_ = false;
            owner_ = {};
        }
        if (release) {
            owner.base.release(owner.base.userdata, owner.base.lifetime);
            std::lock_guard lock(state_);
            count(stats_.owner_released);
        }
        return outcome(MagRenderMainStatus::Ok);
    } catch (...) {
        return outcome(MagRenderMainStatus::Error);
    }
}

uint32_t MagRenderMainOwner::take_completions(MagRenderMainCompletion* out, uint32_t capacity) noexcept {
    if (!out || !capacity) return 0;
    try {
        std::lock_guard lock(state_);
        uint32_t taken = 0;
        while (taken < capacity && !completions_.empty()) {
            out[taken++] = completions_.front();
            completions_.pop_front();
        }
        return taken;
    } catch (...) {
        return 0;
    }
}

uint64_t MagRenderMainOwner::host_lifetime() const noexcept {
    try {
        std::lock_guard lock(state_);
        return owner_held_ && !stats_.ended && !ending_ ? owner_.base.lifetime : 0;
    } catch (...) {
        return 0;
    }
}

MagRenderMainOwnerStats MagRenderMainOwner::stats() const noexcept {
    try {
        std::lock_guard lock(state_);
        return stats_;
    } catch (...) {
        return {};
    }
}
