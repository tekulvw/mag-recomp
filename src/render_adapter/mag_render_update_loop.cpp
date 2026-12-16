/* Update-loop identity (see the header). Every entry returns at once while the
 * adapter's master switch is off. */
#include "mag_render_update_loop.h"
#include "mag_render_adapter_switch.h"
#include "mag_render_seam_trace.h"
#include <atomic>
#include <cstdio>
#include <limits>

namespace {
std::atomic<uint64_t> sequence{};
thread_local const void* current_context{};
thread_local uint64_t current_id{};
thread_local bool accepted{};

// Seam trace (a candidate seam on 2.12): the thread's update identity (0: outside an update
// scope for this context) and the seam's call count within that update, so a run shows whether
// the accepted step fires once per update. Calls are counted whenever the trace is on; records
// count toward the cap and print only while it is armed.
void trace_accepted(uint64_t update) noexcept {
    thread_local uint64_t traced_update{};
    thread_local unsigned calls{};
    if (update != traced_update) {
        traced_update = update;
        calls = 0;
    }
    if (calls < std::numeric_limits<unsigned>::max()) ++calls;
    static std::atomic<unsigned> records{};
    if (mag_render_seam_trace_active() && records.fetch_add(1, std::memory_order_relaxed) < 32)
        std::fprintf(stderr, "[mag-render-seam] update-accepted update=%llu call=%u\n", (unsigned long long)update, calls);
}
}  // namespace

MagRenderUpdateLoopScope::MagRenderUpdateLoopScope(ppu_context* c) noexcept {
    if (!c || !mag_render_hooks_enabled()) return;
    active_ = true;
    previous_context_ = current_context;
    previous_id_ = current_id;
    previous_accepted_ = accepted;
    current_context = c;
    current_id = sequence.fetch_add(1, std::memory_order_relaxed) + 1;
    accepted = false;
}

MagRenderUpdateLoopScope::~MagRenderUpdateLoopScope() noexcept {
    if (!active_) return;
    current_context = previous_context_;
    current_id = previous_id_;
    accepted = previous_accepted_;
}

void mag_render_update_accepted(ppu_context* c, double) noexcept {
    const bool in_update = c && c == current_context && current_id;
    if (in_update) accepted = true;
    if (c && mag_render_hooks_enabled() && mag_render_seam_trace_enabled()) trace_accepted(in_update ? current_id : 0);
}

uint64_t mag_render_update_current(const ppu_context* c) noexcept {
    return c && c == current_context && accepted ? current_id : 0;
}
