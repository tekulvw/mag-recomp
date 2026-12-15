#pragma once
/* Host terminal I/O for Main's terminal transport: a table of guest services the
 * adapter's terminal writer runs on (crates/mag-render-adapter-scene,
 * src/terminal_io_ffi.rs), built here on the runtime's guest-memory accessors and
 * its ring hand-off (libs/video/rsx_native_handoff.h).
 *
 * Not built by any target yet. A later change adds it to the adapter build behind
 * its own switches; until then nothing calls it, and every build is unchanged. */
#include <cstdint>
struct ppu_context;
struct rsx_native_handoff_ring_event;
extern "C" {
/* Callback statuses. They are the ring hand-off's own values, so its statuses
 * pass through unchanged; any other nonzero value is a failure. */
enum : int32_t {
    MAG_RENDER_TERMINAL_IO_OK = 0,
    MAG_RENDER_TERMINAL_IO_BOUNDS = -1,
    MAG_RENDER_TERMINAL_IO_STALE = -3,
    MAG_RENDER_TERMINAL_IO_BUSY = -4,
    MAG_RENDER_TERMINAL_IO_FAILED = -6,
};
/* Result statuses of mag_render_adapter_main_terminal.
 * PUBLISHED: segment, put (when this writer was the oldest in progress),
 *   descriptor, epoch and next-writer record are published.
 * DECLINED: no guest write or hand-off arm succeeded; the original may run.
 * WAITING: the consumer has not freed the segment's ring span yet; nothing was
 *   changed, and the same input may be tried again.
 * FAILED: a guest effect may have happened; final, never replay or fall back. */
enum : uint32_t {
    MAG_RENDER_TERMINAL_PUBLISHED = 0,
    MAG_RENDER_TERMINAL_DECLINED = 1,
    MAG_RENDER_TERMINAL_WAITING = 2,
    MAG_RENDER_TERMINAL_FAILED = 3,
};
/* A few result details; the rest are in terminal_io_ffi.rs (`detail`). */
enum : uint32_t {
    MAG_RENDER_TERMINAL_DETAIL_SWITCH_OFF = 1,
    MAG_RENDER_TERMINAL_DETAIL_TABLE = 2,
    MAG_RENDER_TERMINAL_DETAIL_INPUT = 3,
};
enum : uint32_t { MAG_RENDER_TERMINAL_HOST_ABI = 1, MAG_RENDER_MAIN_TERMINAL_INPUT_ABI = 1 };

/* The ring header a terminal segment hands off: the writer's four-word state
 * record, the ring span, and the header's address and expected two words. */
struct MagRenderRingHeader {
    uint32_t writer_state_address, ring_begin, ring_bytes, header_address, header, argument;
};
/* Words are host-order values of big-endian guest words; copy_bytes takes
 * guest-order bytes. read_words fills `count` consecutive words. stored is 0 or 1. */
using MagRenderTerminalReadWord = int32_t (*)(void*, uint32_t address, uint32_t* value);
using MagRenderTerminalReadWords = int32_t (*)(void*, uint32_t address, uint32_t* words, uint32_t count);
using MagRenderTerminalCopyBytes = int32_t (*)(void*, uint32_t address, const uint8_t* bytes, uint32_t length);
using MagRenderTerminalWriteWord = int32_t (*)(void*, uint32_t address, uint32_t value);
using MagRenderTerminalCompareExchange = int32_t (*)(void*, uint32_t address, uint32_t expected, uint32_t value,
                                                     uint32_t* observed, uint32_t* stored);
using MagRenderTerminalArmRing = int32_t (*)(void*, const MagRenderRingHeader*, uint64_t* cookie);
using MagRenderTerminalPublishRing = int32_t (*)(void*, uint64_t cookie);
struct MagRenderTerminalHost {
    uint32_t abi_version, struct_bytes;
    void* context;
    MagRenderTerminalReadWord read_word;
    MagRenderTerminalReadWords read_words;
    MagRenderTerminalCopyBytes copy_bytes;
    MagRenderTerminalWriteWord write_word;
    MagRenderTerminalCompareExchange compare_exchange;
    MagRenderTerminalArmRing arm_ring;
    MagRenderTerminalPublishRing publish_ring;
    MagRenderTerminalWriteWord publish_put;
};
/* One Main terminal: its 160-byte setup record and finish words, an optional
 * auxiliary table (big-endian 8-byte records, null for none) and the job's step
 * budget for this call (1 to 4096). */
struct MagRenderMainTerminalInput {
    uint32_t abi_version, struct_bytes, source_user_address, source_pass_address;
    uint8_t user_record[160];
    uint32_t reference_increment_address, reference_exchange_address;
    uint32_t auxiliary_table_address, auxiliary_table_count, pass_flags, step_budget;
    const uint8_t* auxiliary_records;
    uint32_t auxiliary_record_bytes, auxiliary_record_count;
};
/* error is diagnostic detail (terminal_io_ffi.rs, `detail`). cursor, epoch and
 * ring_cookie are what was published; reference_value is valid if has_reference. */
struct MagRenderMainTerminalResult {
    uint32_t status, error, cursor, epoch, reference_value, has_reference;
    uint64_t ring_cookie;
};
/* Synchronous; borrows both records for the call only. Declines without calling
 * the table while the adapter's master switch is off. */
MagRenderMainTerminalResult mag_render_adapter_main_terminal(const MagRenderMainTerminalInput*,
                                                             const MagRenderTerminalHost*);
}

/* What the host table needs from its caller.
 * - vm_identity, source_observation: the producer's VM lifecycle serial and
 *   source identity for the ring hand-off (both nonzero).
 * - consume, consume_userdata: the hand-off's consume callback (the runtime's
 *   rules apply: it runs once on the FIFO consumer before the header is decoded,
 *   must not throw, drain the FIFO or wait for the GPU, and its userdata must
 *   outlive it). */
struct MagRenderTerminalBinding {
    uint64_t vm_identity, source_observation;
    void (*consume)(void*, const rsx_native_handoff_ring_event*);
    void* consume_userdata;
};
/* Runs one Main terminal through the runtime's guest memory and ring hand-off.
 * A hand-off it armed but did not publish is cancelled before it returns; a
 * published one belongs to the consumer. Declines while the adapter's master
 * switch is off. */
MagRenderMainTerminalResult mag_render_terminal_io_run(const MagRenderTerminalBinding&,
                                                       const MagRenderMainTerminalInput&) noexcept;
