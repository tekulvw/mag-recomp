#pragma once
/* Host terminal I/O for the adapter's terminal writers: a table of guest services
 * they run on (crates/mag-render-adapter-scene, src/terminal_io_ffi.rs), built here
 * on the runtime's guest-memory accessors and its ring hand-off
 * (libs/video/rsx_native_handoff.h). Two writers use it: Main's v1.0 terminal
 * (mag_render_terminal_io_run, the source-owned ring arm and publish) and the
 * retail 2.12 stream terminal (mag_render_terminal_io_run_v212, src/v212_stream_ffi.rs,
 * the ring watch).
 *
 * Built only by the retail 2.12 lab option MAG_RENDER_ADAPTER_MAIN_SUBMISSION,
 * whose Main submission hook calls the 2.12 run in an ownership build
 * (mag_render_main_submission.cpp). Every other build is unchanged. */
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
enum : uint32_t { MAG_RENDER_TERMINAL_HOST_ABI = 2, MAG_RENDER_MAIN_TERMINAL_INPUT_ABI = 1 };

/* The ring header a terminal segment hands off: the writer's four-word state
 * record, the ring span, and the header's address and expected two words. */
struct MagRenderRingHeader {
    uint32_t writer_state_address, ring_begin, ring_bytes, header_address, header, argument;
};
/* A ring watch (cellGcm_native_handoff_ring_watch): the ring, the writer-state
 * record (reported back, never read), the header's address and the four words
 * expected there (tail words under their masks), and the flips after which it
 * expires. */
struct MagRenderRingWatch {
    uint32_t writer_state_address, ring_begin, ring_bytes, header_address, header, argument;
    uint32_t tail[2], tail_mask[2], max_flips;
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
using MagRenderTerminalWatchRing = int32_t (*)(void*, const MagRenderRingWatch*, uint64_t* cookie);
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
    MagRenderTerminalWatchRing watch_ring; /* version 2 */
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

/* The retail 2.12 stream terminal (src/v212_stream_ffi.rs). */
enum : uint32_t { MAG_RENDER_V212_STREAM_INPUT_ABI = 2, MAG_RENDER_V212_ROOT_INPUT_ABI = 1 };
enum : uint32_t {
    MAG_RENDER_V212_RUN_DEPTH = 0,
    MAG_RENDER_V212_RUN_OTHER = 1,
    MAG_RENDER_V212_RUN_SHADOW = 2,
    MAG_RENDER_V212_RUN_MAIN = 3,
};
enum : uint32_t {
    MAG_RENDER_V212_FLAG_WATCH = 1,
    MAG_RENDER_V212_FLAG_JOB_CHAIN_WAKE = 2,
    MAG_RENDER_V212_FLAG_MAIN_COUNTERS = 4,
    MAG_RENDER_V212_FLAG_DEPTH_RECORD = 8,
    MAG_RENDER_V212_FLAG_MAIN_TAIL = 16,           /* Main: its closing state, banks in main_tail */
    MAG_RENDER_V212_FLAG_DEPTH_PAIR_BY_WRITER = 32, /* Depth: the report writer owns the final pair */
};
/* Result details beyond the shared ones (v212_stream_ffi.rs, `detail`). */
enum : uint32_t {
    MAG_RENDER_V212_DETAIL_WAIT_REFERENCE = 56,
    MAG_RENDER_V212_DETAIL_WAIT_FENCE = 57,
    MAG_RENDER_V212_DETAIL_WAIT_DEPTH_GATE = 58,
    MAG_RENDER_V212_DETAIL_REFUSAL = 64,
};
/* One owned 2.12 run: its kind, its 0x50-byte user block as the PPU wrote it, and
 * the stream parameters; optional parts are used only under their flag. */
struct MagRenderV212StreamInput {
    uint32_t abi_version, struct_bytes, kind, flags;
    uint8_t user_block[0x50];
    uint32_t chunk_limit, wrap_threshold, state_limit, max_flips;
    uint32_t job_chain_wake[2];   /* ready-count byte address, value (0-255) */
    uint32_t main_counters[4];    /* address, increment, twice; owned runs pass none */
    uint32_t depth_record_halfword, depth_record_word;
    /* IO offsets: the restore bank (pass +0x208 slot 7), then the nine end-of-Main banks
     * (slots 8 to 16). With FLAG_DEPTH_PAIR_BY_WRITER the host must later run exactly one of
     * the report writer's writes or its final-pair release (v212_depth_reports.rs). */
    uint32_t main_tail[10];
};
/* status: MAG_RENDER_TERMINAL_*. step: the failed or declined step (1-based), else 0.
 * completed: effects before a failure, the fence slot a WAIT_FENCE waits for, or the
 * countdown a WAIT_DEPTH_GATE read. */
struct MagRenderV212StreamResult {
    uint32_t status, detail, step, completed, next, epoch, put, wrapped;
    uint64_t ring_cookie;
};
struct MagRenderV212RootInput {
    uint32_t abi_version, struct_bytes, kind, refusal;
    uint32_t ring_start, cursor, ring_bytes, put_address, reference_address, state_address, epoch_address;
    uint32_t epoch, address_base, writer_slot, fence_slot, fence_table_address;
    uint32_t has_reports, report_a, report_b, has_depth_record, depth_record_address;
};
MagRenderV212StreamResult mag_render_adapter_v212_stream_terminal(const MagRenderV212StreamInput*,
                                                                  const MagRenderTerminalHost*);
/* 0 when the block decoded into *out; else the refusal detail (1: switch off and
 * 3: bad kind or pointer leave *out untouched). */
uint32_t mag_render_adapter_v212_root_input(uint32_t kind, const uint8_t* block, uint32_t bytes,
                                            MagRenderV212RootInput* out);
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
    /* The 2.12 stream terminal's ring watch report (the runtime's watch rules: it
     * reports exactly once, on the FIFO consumer, before the header is decoded
     * when the words arrived; any other status declines the position). Uses
     * consume_userdata. */
    void (*watched)(void*, const rsx_native_handoff_ring_event*, int32_t status);
    /* Optional: told the watch's cookie once the runtime armed it, before this
     * run can publish (so before the watch can report). Uses consume_userdata. */
    void (*armed)(void*, uint64_t cookie);
};
/* Runs one Main terminal through the runtime's guest memory and ring hand-off.
 * A hand-off it armed but did not publish is cancelled before it returns; a
 * published one belongs to the consumer. Declines while the adapter's master
 * switch is off. */
MagRenderMainTerminalResult mag_render_terminal_io_run(const MagRenderTerminalBinding&,
                                                       const MagRenderMainTerminalInput&) noexcept;
/* Runs one owned 2.12 stream terminal through the runtime's guest memory and ring
 * watch (binding.watched, not consume). A watch armed by a run that did not
 * publish is cancelled before this returns. Cancelling fails only while its
 * report runs, which needs a put of this run past the header; that report's
 * decision stands (an owned run is never replayed). A published run's watch
 * belongs to the consumer. *report_pending (optional) is set when a watch report
 * is still to come or running: the run published, or the cancel was refused.
 * Declines while the adapter's master switch is off. */
MagRenderV212StreamResult mag_render_terminal_io_run_v212(const MagRenderTerminalBinding&,
                                                          const MagRenderV212StreamInput&,
                                                          bool* report_pending = nullptr) noexcept;
