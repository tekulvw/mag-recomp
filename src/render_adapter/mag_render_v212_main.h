#pragma once
/* The retail 2.12 Main window's C ABI (crates/mag-render-adapter-scene/src/v212_main_ffi.rs,
 * docs/render-frontend/retail-v2.12.md, "The 2.12 Main window"). The records match the Rust
 * ones field for field; the static asserts below pin their sizes. */
#include <cstdint>

extern "C" {
/* One Main submission: the job's user block (job +0x28C), the cohort marker base (r25) and the
 * pass record (r19) at the flush submission, the window's identities, and a copy budget (0: the
 * default). flags: MAG_RENDER_V212_MAIN_SORT_COMPLETE only. inherited: null, or the predicted
 * boundary state, inherited_count register values in the order of
 * mag_render_adapter_v212_inherited_methods (read during the call only).
 * Version 3 appends the RSX address map the window reads asset textures through: local memory's
 * guest address and mapped size (size 0: none), and null or io_page_count (at most
 * MAG_RENDER_V212_IO_PAGES) guest addresses of I/O pages 0.., MAG_RENDER_V212_IO_UNMAPPED for a
 * page that is not mapped (read during the call only). A version-2 record (96 bytes) is still
 * accepted and has no map. */
struct MagRenderV212MainInput {
    uint32_t abi_version, struct_bytes;
    uint32_t user_block, marker_base, pass, flags;
    uint64_t vm, invocation, ppu_owner, pass_occurrence, execution_update, publication;
    uint64_t copy_budget;
    const uint32_t* inherited;
    uint32_t inherited_count, reserved;
    uint32_t local_address, local_size;
    const uint32_t* io_pages;
    uint32_t io_page_count, map_reserved;
};
/* The asset-texture counters (V212TextureStats): windows wrapped, windows given a local or an I/O
 * mapping, images uploaded into packets, then the upload cache's own counters after the latest
 * preparation, and the texture requests declined. */
struct MagRenderV212TextureStats {
    uint32_t abi_version, struct_bytes;
    uint64_t windows, local_maps, io_maps, uploaded;
    uint64_t version_hits, content_hits, decodes, snapshot_reads, version_reads, uncached, evictions, revocations;
    uint64_t entries, resident_bytes, declines;
};
/* The omission diagnostic (MAG_RENDER_MAIN_OMIT_UNSUPPORTED_GEOMETRY=1): whether it is on, the
 * prepared packets that left an item out, and the items they left out. */
struct MagRenderV212OmittedStats {
    uint32_t enabled, reserved;
    uint64_t packets, items;
};
/* code: 0 prepared (handle nonzero), else why not. packet_reason: the packet builder's reason
 * (from 1) when code is MAG_RENDER_V212_MAIN_PACKET_DECLINED. item and cohort_items: UINT32_MAX
 * when none or not reached. */
struct MagRenderV212MainResult {
    uint32_t abi_version, struct_bytes;
    uint32_t code, packet_reason, item, cohort_items, imports, draws;
    uint64_t handle, copied_bytes;
};
/* One plane of a guest surface by its runtime allocation identity (SurfaceKey in
 * crates/mag-render-adapter-scene/src/v212_main_targets.rs): kind 0 colour, 1 depth; location
 * 0 local, 1 main; the guest format code; the physical size (for depth, the least size the
 * allocation must cover); aa_grid x | y << 8 for colour, 0 for depth. */
struct MagRenderV212SurfaceKey {
    uint32_t kind, location, offset, pitch, format, width, height, aa_grid;
};
/* What the host found for a key: the backend surface handle, the host image format, the
 * allocation's size, the planes cleared since its allocation (COLOR1/DEPTH2/STENCIL4) and the
 * generation it was borrowed at. */
struct MagRenderV212ResolvedSurface {
    uint32_t surface, format, width, height, cleared_planes, reserved;
    uint64_t generation;
};
/* Finds and borrows the one allocation for key; 0, or a MAG_RENDER_V212_RESOLVE_* refusal. */
using MagRenderV212SurfaceResolve = int32_t (*)(void* userdata, const MagRenderV212SurfaceKey* key,
                                                MagRenderV212ResolvedSurface* out);
/* Copies bytes guest bytes at address into out and returns 0, else nonzero. */
using MagRenderV212GuestRead = int32_t (*)(void* userdata, uint32_t address, uint32_t bytes, uint8_t* out);
/* Receives the packet's descriptor, valid only during the call: a MagRenderScenePacketV3Desc, or a
 * MagRenderScenePacketV5Desc when the packet has depth-colour steps. Its first word, the ABI version
 * (3 or 5), says which. */
using MagRenderV212PacketCommit = int32_t (*)(void* userdata, const void* desc);

uint32_t mag_render_adapter_v212_main_prepare(const MagRenderV212MainInput*, MagRenderV212GuestRead, void*,
                                              MagRenderV212MainResult*);
/* As prepare, with the host's surface resolver, called on this thread during the call only. */
uint32_t mag_render_adapter_v212_main_prepare_with_surfaces(const MagRenderV212MainInput*, MagRenderV212GuestRead,
                                                            void*, MagRenderV212SurfaceResolve, void*,
                                                            MagRenderV212MainResult*);
/* Copies the last declined preparation's detail (the window's reason and what it read) to out,
 * NUL-terminated and truncated to capacity - 1 bytes; returns its full length (0: none yet). */
uint32_t mag_render_adapter_v212_main_last_decline(char* out, uint32_t capacity);
/* Writes up to capacity borrowed generations, in import order, and returns how many imports the
 * packet has. */
uint32_t mag_render_adapter_v212_main_import_generations(uint64_t handle, uint64_t* out, uint32_t capacity);
/* Writes up to capacity surface-decline counts (reason code n + 1 at out[n]) and returns how many
 * reasons there are. */
uint32_t mag_render_adapter_v212_main_surface_declines(uint64_t* out, uint32_t capacity);
/* Writes up to capacity imports (MagRenderMainImport records) and returns how many the packet has. */
uint32_t mag_render_adapter_v212_main_imports(uint64_t handle, void* out, uint32_t capacity);
/* Writes the asset-texture counters; 1 when out is non-null. */
uint32_t mag_render_adapter_v212_main_texture_stats(MagRenderV212TextureStats* out);
/* Writes the texture declines so far as name:count,... (cut at a pair, NUL-terminated) into out
 * and returns the whole list's length. */
uint32_t mag_render_adapter_v212_main_texture_declines(char* out, uint32_t capacity);
/* Writes the omission diagnostic's state to a non-null stats, and the items left out of prepared
 * packets so far as reason:count,... (cut at a pair, NUL-terminated) into out; returns the whole
 * list's length. */
uint32_t mag_render_adapter_v212_main_omitted(MagRenderV212OmittedStats* stats, char* out, uint32_t capacity);
/* Drops every cached texture image (the session ended or latched); returns how many. */
uint32_t mag_render_adapter_v212_main_reset_textures(void);
/* Writes up to capacity methods of the boundary snapshot and returns how many there are. */
uint32_t mag_render_adapter_v212_inherited_methods(uint32_t* out, uint32_t capacity);
/* Checks the boundary state observed at arrival (values in that method order) against the
 * prediction the packet was planned with: 0 when they agree, else
 * MAG_RENDER_V212_MAIN_INHERITED_MISMATCH or _UNREADABLE (or 5, unknown handle). Keeps the
 * handle. */
uint32_t mag_render_adapter_v212_main_verify(uint64_t handle, const uint32_t* values, uint32_t count);
/* Compares two observed boundary states the same way: 0 when current confirms previous. */
uint32_t mag_render_adapter_v212_inherited_same(const uint32_t* previous, const uint32_t* current,
                                                uint32_t count);
/* Consumes the handle; calls commit once. Returns 0 when commit was called. */
uint32_t mag_render_adapter_v212_main_commit(uint64_t handle, MagRenderV212PacketCommit commit, void* userdata,
                                             int32_t* status);
/* Consumes the handle; 1 when a packet was dropped. */
uint32_t mag_render_adapter_v212_main_release(uint64_t handle);
}

constexpr uint32_t MAG_RENDER_V212_MAIN_ABI = 3;
/* The RSX address map's I/O table: 1 MiB pages of the 4 GiB offset space; an unmapped entry. */
constexpr uint32_t MAG_RENDER_V212_IO_PAGES = 4096;
constexpr uint32_t MAG_RENDER_V212_IO_UNMAPPED = 0xffffffffu;
constexpr uint32_t MAG_RENDER_V212_MAIN_SORT_COMPLETE = 1;
/* Result codes: 1 switch off, 2 input, 3 panic, 4 too many packets kept, 5 unknown handle; the
 * window's declines from 16 (V212MainDeclineReason::code), the last of which is a packet decline. */
constexpr uint32_t MAG_RENDER_V212_MAIN_UNKNOWN_HANDLE = 5;
constexpr uint32_t MAG_RENDER_V212_MAIN_INHERITED_MISMATCH = 6;
constexpr uint32_t MAG_RENDER_V212_MAIN_INHERITED_UNREADABLE = 7;
constexpr uint32_t MAG_RENDER_V212_MAIN_PACKET_DECLINED = 32;
/* Codes the host counts one by one (the last window decline is 33, PassLayoutUnqualified);
 * anything at or past the end lands in the last counter. */
constexpr uint32_t MAG_RENDER_V212_MAIN_CODES = 35;
constexpr uint32_t MAG_RENDER_V212_MAIN_PACKET_REASONS = 32;

/* Resolver refusals (ResolveRefusal): a malformed key; no allocation or more than one; an
 * allocation that cannot be borrowed; the runtime busy; the allocation changed while it was
 * resolved; a runtime failure. */
constexpr int32_t MAG_RENDER_V212_RESOLVE_INVALID = -1;
constexpr int32_t MAG_RENDER_V212_RESOLVE_ABSENT = -2;
constexpr int32_t MAG_RENDER_V212_RESOLVE_UNBORROWABLE = -3;
constexpr int32_t MAG_RENDER_V212_RESOLVE_BUSY = -4;
constexpr int32_t MAG_RENDER_V212_RESOLVE_CHANGED = -5;
constexpr int32_t MAG_RENDER_V212_RESOLVE_FAILED = -6;
/* Surface decline reasons the host prints (SurfaceDeclineReason, codes 1 to 21). */
constexpr uint32_t MAG_RENDER_V212_SURFACE_REASONS = 21;

static_assert(sizeof(MagRenderV212MainInput) == 120, "matches V212MainInput");
static_assert(sizeof(MagRenderV212TextureStats) == 128, "matches V212TextureStats");
static_assert(sizeof(MagRenderV212OmittedStats) == 24, "matches V212OmittedStats");
static_assert(sizeof(MagRenderV212SurfaceKey) == 32, "matches SurfaceKey");
static_assert(sizeof(MagRenderV212ResolvedSurface) == 32, "matches ResolvedSurface");
static_assert(sizeof(MagRenderV212MainResult) == 48, "matches V212MainResult");
