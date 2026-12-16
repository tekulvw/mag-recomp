#pragma once
/* Lab capture switches for Main on retail 2.12 (docs/render-frontend/retail-v2.12.md, "Lab capture
 * switches"). Built only with MAG_RENDER_ADAPTER_MAIN_SUBMISSION, which is lab-only and 2.12-only.
 * Every switch is off by default; with all of them off each entry returns at once. The captures
 * read registers and guest memory only: they change nothing, and the original submission runs as
 * it would without them, whatever MAG_RENDER_MAIN_CUTOVER says.
 *
 * - MAG_RENDER_ADAPTER_TRACE_SETUP_BANKS=1: at Main's flush submission, for the first N armed
 *   updates (MAG_RENDER_ADAPTER_TRACE_SETUP_BANKS_MAX, default 8, at most 256), the seventeen
 *   setup-bank references at pass +0x208, each resolved through the I/O map, and each bank's bytes
 *   up to its first top-level return word or a cap (MAG_RENDER_ADAPTER_TRACE_SETUP_BANKS_BYTES,
 *   default 4096, 64 to 32768).
 * - MAG_RENDER_ADAPTER_TRACE_GENFLAG=1: the low byte of r6 at the bank generator's call in Main's
 *   preparation, and the renderer's selection words at Main's flush submission (first
 *   MAG_RENDER_ADAPTER_TRACE_GENFLAG_MAX lines, default 16, at most 1024, then at powers of two;
 *   every disagreement up to 64).
 * - MAG_RENDER_ADAPTER_TRACE_LIGHTING=1 with a trace directory: one capture of lighting unit 0's
 *   two candidate descriptors, their owning surface records and unit 1's full descriptor
 *   (PARAMS +0x1530) each time the file
 *   <trace dir>/arm-lighting-capture appears (removed when taken, at most 16 per process).
 *
 * MAG_RENDER_ADAPTER_TRACE_DIR=<directory>: bank bytes and lighting captures go to files there,
 * named with the process id; unset, bank bytes go to stderr as hex lines and the lighting capture
 * is refused. MAG_RENDER_ADAPTER_TRACE_ARM=<path> (optional): the setup-bank and generation-flag
 * captures count and print only while that file exists.
 *
 * The output is game data: keep it private under the run directory; never commit it. */
#include <cstdint>
struct ppu_context;

/* Retail 2.12 identities the captures read (docs/render-frontend/retail-v2.12.md: "Main's setup on
 * 2.12", "Main's invocation values", "Producer inputs"). */
struct MagRenderMainCaptureSeams {
    uint64_t generator_lr;               // return address of the bank generator's call in Main's preparation
    uint32_t generator_arena;            // r3 at that call is the renderer plus this
    uint32_t renderer_slot;              // the word at TOC + this is the renderer (producer global RENDERER)
    uint32_t role_forcing, selection;    // renderer words the generation flag is formed from
    uint32_t pass_bytes, pass_self;      // the pass record (r19) and the word that names itself
    uint32_t bank_table, banks;          // the setup-bank references: u32 I/O offsets
    uint32_t lighting_sources[2];        // lighting unit 0's compact descriptors (bank zero enabled, disabled)
    uint32_t lighting_records[2];        // their owning surface records
    uint32_t descriptor_bytes, record_bytes;
    uint32_t record_depth_offset;        // in a surface record: depth offset, pitch and DMA context
    uint32_t params_slot;                // the word at TOC + this is PARAMS (producer global PARAMS)
    uint32_t unit1_descriptor, unit1_bytes; // lighting unit 1's full descriptor in PARAMS
};
constexpr MagRenderMainCaptureSeams mag_render_main_capture_seams{
    0x1b3998, 0x31d0, 0x233c, 0x3174, 0x317c, 0x2f0, 0x1fc, 0x208, 17,
    {0x3120, 0x3140}, {0x2cb8, 0x2bac}, 32, 84, 0x40, 0x235c, 0x1530, 48,
};

/* Bounds: defaults and the largest values an override may ask for. */
struct MagRenderMainCaptureBounds {
    uint32_t bank_updates, bank_updates_max;
    uint32_t bank_bytes, bank_bytes_min, bank_bytes_max;
    uint32_t genflag_lines, genflag_lines_max, genflag_mismatch_lines;
    uint32_t lighting_captures;
};
constexpr MagRenderMainCaptureBounds mag_render_main_capture_bounds{8, 256, 4096, 64, 32768, 16, 1024, 64, 16};

/* The cohort stage's Producer seam (entry of the bank generator 0x001BD278): records r6 when the
 * call returns to the preparation's call site. */
void mag_render_main_capture_generator(const ppu_context*) noexcept;
/* The flush submission, before the cutover decision. arm_occurrence: the Main phase's arm count
 * when this thread is inside an armed Main phase, else 0. Only Main's flush job is captured. */
void mag_render_main_capture_submission(const ppu_context*, uint64_t arm_occurrence) noexcept;
