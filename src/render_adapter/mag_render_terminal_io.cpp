/* Host terminal I/O (see the header). Every guest word goes through the
 * runtime's own accessors: reads through vm_read32, stores and copies through
 * vm_write32 (coherent with SPU reservations and, for the registered PUT word,
 * the store that wakes the command consumer), and compare-exchange through the
 * load-reserve/store-conditional pair that lifted lwarx/stwcx. use. Arm and
 * publish, and the watch, are the runtime's ring hand-off. Built only with
 * MAG_RENDER_ADAPTER_MAIN_SUBMISSION. */
#include "mag_render_terminal_io.h"
#include "mag_render_adapter_switch.h"
#include "libs/video/rsx_native_handoff.h"
#include "ppu_recomp.h"
#include <atomic>
#include <cstddef>
#include <cstdio>
extern "C" { extern uint32_t ppu_vm_size; extern uint8_t* vm_base; }

static_assert(sizeof(MagRenderRingHeader) == 24, "ring header ABI");
static_assert(sizeof(MagRenderTerminalHost) == 8 + 10 * sizeof(void*), "terminal host ABI");
static_assert(sizeof(MagRenderRingWatch) == 44, "ring watch ABI");
static_assert(sizeof(MagRenderV212StreamInput) == 184, "2.12 stream input ABI");
static_assert(sizeof(MagRenderV212StreamResult) == 40, "2.12 stream result ABI");
static_assert(sizeof(MagRenderV212RootInput) == 84, "2.12 root input ABI");
static_assert(offsetof(MagRenderMainTerminalInput, auxiliary_records) == 200 &&
                  sizeof(MagRenderMainTerminalInput) == 208 + sizeof(void*),
              "terminal input ABI");
static_assert(sizeof(MagRenderMainTerminalResult) == 32, "terminal result ABI");

namespace {
struct Host {
    const MagRenderTerminalBinding* binding{};
    /* A reservation holder of this call's own. The runtime keeps one
     * architectural reservation per host thread, keyed by context, so a private
     * context reserves on any thread; on a PPU thread it replaces that thread's
     * reservation, which a call boundary does not hold. */
    ppu_context reservation{};
    uint64_t armed{};
    bool published{};
};
Host& host(void* context) { return *static_cast<Host*>(context); }
bool range(uint64_t address, uint64_t bytes) {
    const uint64_t end = ppu_vm_size ? ppu_vm_size : (uint64_t(1) << 32);
    return vm_base && address >= 0x10000 && address < end && bytes <= end - address;
}
bool words(uint32_t address, uint64_t bytes) { return !(address & 3) && !(bytes & 3) && range(address, bytes); }

int32_t read_word(void* context, uint32_t address, uint32_t* value) noexcept {
    if (!context || !value || !words(address, 4)) return MAG_RENDER_TERMINAL_IO_BOUNDS;
    *value = vm_read32(address);
    return MAG_RENDER_TERMINAL_IO_OK;
}
int32_t read_words(void* context, uint32_t address, uint32_t* out, uint32_t count) noexcept {
    if (!context || !out || !count || count > 64 || !words(address, uint64_t(count) * 4))
        return MAG_RENDER_TERMINAL_IO_BOUNDS;
    for (uint32_t i = 0; i < count; ++i) out[i] = vm_read32(address + 4 * i);
    return MAG_RENDER_TERMINAL_IO_OK;
}
int32_t copy_bytes(void* context, uint32_t address, const uint8_t* bytes, uint32_t length) noexcept {
    if (!context || !bytes || !length || !words(address, length)) return MAG_RENDER_TERMINAL_IO_BOUNDS;
    for (uint32_t at = 0; at < length; at += 4)
        vm_write32(address + at, uint32_t(bytes[at]) << 24 | uint32_t(bytes[at + 1]) << 16 |
                                     uint32_t(bytes[at + 2]) << 8 | bytes[at + 3]);
    return MAG_RENDER_TERMINAL_IO_OK;
}
int32_t write_word(void* context, uint32_t address, uint32_t value) noexcept {
    if (!context || !words(address, 4)) return MAG_RENDER_TERMINAL_IO_BOUNDS;
    vm_write32(address, value);
    return MAG_RENDER_TERMINAL_IO_OK;
}
/* Stores only while the word still holds `expected` under a reservation. A lost
 * reservation on a matching word is retried a few times, then reported as not
 * stored with the word unchanged, so the writer tries again. A mismatch leaves
 * the reservation unused, as a lifted lwarx that branches away does. */
int32_t compare_exchange(void* context, uint32_t address, uint32_t expected, uint32_t value, uint32_t* observed,
                         uint32_t* stored) noexcept {
    if (!context || !observed || !stored || !words(address, 4)) return MAG_RENDER_TERMINAL_IO_BOUNDS;
    ppu_context* reservation = &host(context).reservation;
    uint32_t current = expected;
    for (int attempt = 0; attempt < 16; ++attempt) {
        current = ppu_load_reserve32(reservation, address);
        if (current != expected) break;
        if (ppu_store_conditional32(reservation, address, value)) {
            *observed = expected;
            *stored = 1;
            return MAG_RENDER_TERMINAL_IO_OK;
        }
    }
    *observed = current;
    *stored = 0;
    return MAG_RENDER_TERMINAL_IO_OK;
}
int32_t arm_ring(void* context, const MagRenderRingHeader* header, uint64_t* cookie) noexcept {
    if (cookie) *cookie = 0;
    if (!context || !header || !cookie) return MAG_RENDER_TERMINAL_IO_BOUNDS;
    Host& h = host(context);
    if (!h.binding->consume) return MAG_RENDER_TERMINAL_IO_STALE;
    if (h.armed) return MAG_RENDER_TERMINAL_IO_BUSY;
    rsx_native_handoff_ring_arm arm{};
    arm.abi_version = RSX_NATIVE_HANDOFF_ABI;
    arm.struct_size = sizeof arm;
    arm.vm_identity = h.binding->vm_identity;
    arm.source_observation = h.binding->source_observation;
    arm.writer_state_ea = header->writer_state_address;
    arm.ring_begin_ea = header->ring_begin;
    arm.ring_bytes = header->ring_bytes;
    arm.header_ea = header->header_address;
    arm.expected_header = header->header;
    arm.expected_argument = header->argument;
    arm.userdata = h.binding->consume_userdata;
    arm.consume = h.binding->consume;
    const int status = cellGcm_native_handoff_ring_arm(&arm, cookie);
    if (status == 0) h.armed = *cookie;
    return status;
}
int32_t publish_ring(void* context, uint64_t cookie) noexcept {
    if (!context) return MAG_RENDER_TERMINAL_IO_BOUNDS;
    Host& h = host(context);
    if (!cookie || cookie != h.armed || h.published) return MAG_RENDER_TERMINAL_IO_STALE;
    const int status = cellGcm_native_handoff_ring_publish(cookie);
    if (status == 0) h.published = true;
    return status;
}
/* The runtime's vm_write32 wakes the command consumer after a store to the
 * registered PUT word, as a PPU store to it does. */
int32_t publish_put(void* context, uint32_t address, uint32_t value) noexcept {
    return write_word(context, address, value);
}
/* The runtime's ring watch: nothing is read now, and there is no publish step. */
int32_t watch_ring(void* context, const MagRenderRingWatch* watch, uint64_t* cookie) noexcept {
    if (cookie) *cookie = 0;
    if (!context || !watch || !cookie) return MAG_RENDER_TERMINAL_IO_BOUNDS;
    Host& h = host(context);
    if (!h.binding->watched) return MAG_RENDER_TERMINAL_IO_STALE;
    if (h.armed) return MAG_RENDER_TERMINAL_IO_BUSY;
    rsx_native_handoff_ring_watch arm{};
    arm.abi_version = RSX_NATIVE_HANDOFF_ABI;
    arm.struct_size = sizeof arm;
    arm.vm_identity = h.binding->vm_identity;
    arm.source_observation = h.binding->source_observation;
    arm.writer_state_ea = watch->writer_state_address;
    arm.ring_begin_ea = watch->ring_begin;
    arm.ring_bytes = watch->ring_bytes;
    arm.header_ea = watch->header_address;
    arm.expected_header = watch->header;
    arm.expected_argument = watch->argument;
    for (int i = 0; i < 2; ++i) {
        arm.expected_tail[i] = watch->tail[i];
        arm.tail_mask[i] = watch->tail_mask[i];
    }
    arm.max_flips = watch->max_flips;
    arm.userdata = h.binding->consume_userdata;
    arm.consume = h.binding->watched;
    const int status = cellGcm_native_handoff_ring_watch(&arm, cookie);
    if (status == 0) {
        h.armed = *cookie;
        if (h.binding->armed) h.binding->armed(h.binding->consume_userdata, *cookie);
    }
    return status;
}
void report_cancel(const char* what, uint64_t cookie) noexcept {
    static std::atomic<unsigned> reported{};
    if (reported.fetch_add(1, std::memory_order_relaxed) < 8)
        std::fprintf(stderr, "[mag-render-terminal] cancel of %s %llu refused\n", what, (unsigned long long)cookie);
}
MagRenderTerminalHost table(Host& state) noexcept {
    return {MAG_RENDER_TERMINAL_HOST_ABI, sizeof(MagRenderTerminalHost), &state, read_word, read_words, copy_bytes,
            write_word, compare_exchange, arm_ring, publish_ring, publish_put, watch_ring};
}
}  // namespace

MagRenderMainTerminalResult mag_render_terminal_io_run(const MagRenderTerminalBinding& binding,
                                                       const MagRenderMainTerminalInput& input) noexcept {
    MagRenderMainTerminalResult result{};
    result.status = MAG_RENDER_TERMINAL_DECLINED;
    if (!mag_render_hooks_enabled()) {
        result.error = MAG_RENDER_TERMINAL_DETAIL_SWITCH_OFF;
        return result;
    }
    if (!binding.vm_identity || !binding.source_observation || !binding.consume) {
        result.error = MAG_RENDER_TERMINAL_DETAIL_INPUT;
        return result;
    }
    Host state;
    state.binding = &binding;
    const MagRenderTerminalHost host_table = table(state);
    result = mag_render_adapter_main_terminal(&input, &host_table);
    /* An armed, unpublished hand-off can never be consumed; release its entry.
     * A published one is the consumer's until it runs or the VM retires. */
    if (state.armed && !state.published && cellGcm_native_handoff_cancel(state.armed) != 0)
        report_cancel("unpublished hand-off", state.armed);
    return result;
}

MagRenderV212StreamResult mag_render_terminal_io_run_v212(const MagRenderTerminalBinding& binding,
                                                          const MagRenderV212StreamInput& input,
                                                          bool* report_pending) noexcept {
    if (report_pending) *report_pending = false;
    MagRenderV212StreamResult result{};
    result.status = MAG_RENDER_TERMINAL_DECLINED;
    if (!mag_render_hooks_enabled()) {
        result.detail = MAG_RENDER_TERMINAL_DETAIL_SWITCH_OFF;
        return result;
    }
    if (!binding.vm_identity || !binding.source_observation ||
        (!binding.watched && (input.flags & MAG_RENDER_V212_FLAG_WATCH))) {
        result.detail = MAG_RENDER_TERMINAL_DETAIL_INPUT;
        return result;
    }
    Host state;
    state.binding = &binding;
    const MagRenderTerminalHost host_table = table(state);
    result = mag_render_adapter_v212_stream_terminal(&input, &host_table);
    /* Prevent a later writer's put from triggering an unpublished run's
     * watch. A report may already have retired the watch before any put. */
    bool pending = state.armed != 0;
    if (pending && result.status != MAG_RENDER_TERMINAL_PUBLISHED) {
        pending = cellGcm_native_handoff_cancel(state.armed) != 0;
        if (pending) report_cancel("unpublished ring watch", state.armed);
    }
    if (report_pending) *report_pending = pending;
    return result;
}
