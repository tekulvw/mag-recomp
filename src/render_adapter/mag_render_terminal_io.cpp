/* Host terminal I/O (see the header). Every guest word goes through the
 * runtime's own accessors: reads through vm_read32, stores and copies through
 * vm_write32 (coherent with SPU reservations and, for the registered PUT word,
 * the store that wakes the command consumer), and compare-exchange through the
 * load-reserve/store-conditional pair that lifted lwarx/stwcx. use. Arm and
 * publish are the runtime's ring hand-off. Not built by any target yet. */
#include "mag_render_terminal_io.h"
#include "mag_render_adapter_switch.h"
#include "libs/video/rsx_native_handoff.h"
#include "ppu_recomp.h"
#include <atomic>
#include <cstddef>
#include <cstdio>
extern "C" { extern uint32_t ppu_vm_size; extern uint8_t* vm_base; }

static_assert(sizeof(MagRenderRingHeader) == 24, "ring header ABI");
static_assert(sizeof(MagRenderTerminalHost) == 8 + 9 * sizeof(void*), "terminal host ABI");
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
    const MagRenderTerminalHost table{MAG_RENDER_TERMINAL_HOST_ABI, sizeof(MagRenderTerminalHost), &state,
                                      read_word, read_words, copy_bytes, write_word, compare_exchange,
                                      arm_ring, publish_ring, publish_put};
    result = mag_render_adapter_main_terminal(&input, &table);
    /* An armed, unpublished hand-off can never be consumed; release its entry.
     * A published one is the consumer's until it runs or the VM retires. */
    if (state.armed && !state.published && cellGcm_native_handoff_cancel(state.armed) != 0) {
        static std::atomic<unsigned> reported{};
        if (reported.fetch_add(1, std::memory_order_relaxed) < 8)
            std::fprintf(stderr, "[mag-render-terminal] cancel of unpublished hand-off %llu refused\n",
                         (unsigned long long)state.armed);
    }
    return result;
}
