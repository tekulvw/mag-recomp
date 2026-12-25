//! The retail 2.12 Main window ([`crate::v212_main_window`]) behind a C ABI, for the
//! submission-level cutover's packet arm (`src/render_adapter/mag_render_main_submission.cpp`).
//!
//! - [`mag_render_adapter_v212_main_prepare`] copies one Main run's sources through the host's
//!   guest reader, synchronously, while the host holds the submission, and plans the packet. A
//!   planned packet is kept under a handle; nothing in it refers to guest memory.
//!   [`mag_render_adapter_v212_main_prepare_with_surfaces`] does the same with the host's
//!   surface resolver, which binds the window's targets by surface key
//!   ([`crate::v212_main_targets`]); without one, every window that reaches its targets
//!   declines.
//! - [`mag_render_adapter_v212_main_imports`] lists the host surfaces the packet imports, for
//!   the position's reservation, and [`mag_render_adapter_v212_main_import_generations`] the
//!   generation each was borrowed at.
//! - [`mag_render_adapter_v212_main_surface_declines`] reports the surface declines counted so
//!   far, by reason.
//! - [`mag_render_adapter_v212_main_texture_stats`] and
//!   [`mag_render_adapter_v212_main_texture_declines`] report the asset-texture uploads so far
//!   (below), and [`mag_render_adapter_v212_main_reset_textures`] drops every cached image.
//! - [`mag_render_adapter_v212_main_verify`] checks the state the host observed at the
//!   boundary against the prediction the packet was planned with. The host calls it from the
//!   ring watch's *arrived* report, before the commit, and declines the position on a mismatch.
//! - [`mag_render_adapter_v212_main_commit`] hands the packet's descriptor to the host's commit
//!   callback once, then drops the packet. It is called from the ring watch's *arrived* report.
//! - [`mag_render_adapter_v212_main_release`] drops a packet that will not be committed.
//!
//! A handle is used at most once: commit and release both consume it, so a packet can never be
//! committed twice. Every entry point declines while the adapter core's master switch is off.
//!
//! The producer inputs are read at the executable's TOC with the 2.12 producer layout
//! (`producers::RETAIL_V212`), and the setup from the copied user block and pass record
//! ([`crate::v212_main_window::copy_setup`]). The inherited state is the host's prediction: the
//! boundary state it last observed ([`V212MainInput::inherited`], in the order of
//! [`mag_render_adapter_v212_inherited_methods`]). Its colour-target selector (method `0x220`) is
//! the one Main's pass opens with, and the boundary check compares it too. The producer-generation
//! flag is read from the copied renderer (`producers::GenerationSource::RendererSelection`), and
//! the target index is 0. The planner reads the pass record with the 2.12 pass layout
//! (`pass_layout::RETAIL_V212`). Main's sort completion is not established
//! unless the host sets [`FLAG_SORT_COMPLETE`], which it does only after it has seen this
//! update's sort tickets complete; otherwise the window declines with `SortUnconfirmed`. The
//! surface identity is established: the targets read the renderer's surface table at
//! [`crate::v212_main_targets::RETAIL_V212_SURFACE_TABLE`] and resolve each plane through the
//! host.
//!
//! Asset textures are uploaded (`texture_upload::UploadedTextures` around the surface targets,
//! [`crate::v212_texture_upload`]): a texture that names a render target keeps its import, and
//! any other is decoded from the guest through the RSX address map the host passes with the input
//! ([`V212MainInput::local_address`], [`V212MainInput::io_pages`]; ABI version 3). Without a map
//! every asset texture declines (`unreadable`). The source bytes are read through the host's
//! guest reader during the preparation, while the submission is held, and every read is counted
//! as a snapshot read. The decoded images live in a cache kept with the window's compiler and
//! deformation store; they are packet-owned images, never imports. The cache is bounded
//! ([`UploadLimits::default`]), and dropped when the VM changes, when a preparation panics and on
//! [`mag_render_adapter_v212_main_reset_textures`]. Native residency keys stay off: each packet
//! carries its images' bytes.
//!
//! Lab diagnostic: with `MAG_RENDER_MAIN_OMIT_UNSUPPORTED_GEOMETRY=1` (read once; nothing sets
//! it) the window leaves items whose geometry the builder cannot produce out of the packet
//! instead of declining ([`V212FrameInputs::omit_unsupported_geometry`]), so a committed Main
//! draws without them. [`mag_render_adapter_v212_main_omitted`] reports the switch and the items
//! left out of prepared packets, by reason.
//!
//! [`mag_render_adapter_v212_inherited_same`] compares two observed boundary states the same way
//! [`mag_render_adapter_v212_main_verify`] does, so the host can count how often the prediction
//! would have held before any packet is prepared.
use crate::v212_main_targets::{
    ResolveRefusal, ResolvedSurface, SurfaceDeclineReason, SurfaceKey, SurfaceResolver,
    V212Surfaces,
};
use crate::v212_main_window::{
    InheritedCheck, PacketImport, V212CopyBudgets, V212FrameInputs, V212MainDecline,
    V212MainIdentity, V212MainPacket, V212MainSubmission, build_v212_main, decode_boundary,
    packet_reason_code, verify_inherited,
};
use mag_render_behavior::guest::{GuestMemory, SourceError};
use mag_render_behavior::producers::RETAIL_V212;
use mag_render_behavior::program_compilation::ProgramCompiler;
use mag_render_behavior::rsx_location::FixedAddressMap;
use mag_render_behavior::setup::inherited_snapshot_methods;
use mag_render_behavior_glue::deformation::DeformationStore;
use mag_render_behavior_glue::main_packet::MainBudgets;
use mag_render_behavior_glue::programs::RsxTranslator;
use mag_render_behavior_glue::texture_upload::{
    TextureUploadCache, TextureUploadDeclineReason, UploadLimits, UploadStats, UploadedTextures,
    decline_name,
};
use std::collections::{BTreeMap, HashMap};
use std::ffi::{c_char, c_void};
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::sync::{Mutex, MutexGuard, OnceLock};

/// Version of [`V212MainInput`] and [`V212MainResult`]. Version 3 appends the RSX address map
/// to the input; a version-2 input ([`V212_MAIN_ABI_V2`], [`V212_MAIN_INPUT_V2_BYTES`]) is still
/// accepted and gives no map. The result is unchanged and carries the input's version.
pub const V212_MAIN_ABI: u32 = 3;
/// The previous input version, still accepted.
pub const V212_MAIN_ABI_V2: u32 = 2;
/// Bytes of a version-2 input: the version-3 record up to [`V212MainInput::local_address`].
pub const V212_MAIN_INPUT_V2_BYTES: u32 = 96;
/// I/O pages an address map can name: the 4 GiB RSX main-memory offset space in 1 MiB pages.
pub const MAX_IO_PAGES: u32 = 4096;
/// An [`V212MainInput::io_pages`] entry for a page that is not mapped.
pub const IO_PAGE_UNMAPPED: u32 = u32::MAX;

/// Result codes below the window's own decline codes
/// ([`crate::v212_main_window::V212MainDeclineReason::code`], 16 and up).
pub mod code {
    /// Prepared: the result names a packet handle.
    pub const PREPARED: u32 = 0;
    /// The adapter core's master switch is off.
    pub const SWITCH_OFF: u32 = 1;
    /// A null pointer, a bad version or a bad size.
    pub const INPUT: u32 = 2;
    /// The preparation panicked; nothing is kept.
    pub const PANIC: u32 = 3;
    /// Too many packets are outstanding.
    pub const BUSY: u32 = 4;
    /// The handle names no outstanding packet.
    pub const UNKNOWN_HANDLE: u32 = 5;
    /// The observed boundary state differs from the prediction (pipeline, texture units or
    /// colour-target selector).
    pub const INHERITED_MISMATCH: u32 = 6;
    /// The observed boundary state, or the packet's prediction, is missing or does not decode.
    pub const INHERITED_UNREADABLE: u32 = 7;
}

/// [`V212MainInput::flags`]: the host has seen Main's sort jobs complete
/// ([`V212MainSubmission::sort_complete`]).
pub const FLAG_SORT_COMPLETE: u32 = 1;

/// Packets kept at once. A position resolves within a few updates, so more means a leak.
pub const MAX_PACKETS: usize = 8;

/// One Main submission as the host sees it (see [`V212MainSubmission`] and
/// [`V212MainIdentity`]). `copy_budget` 0 takes the default. `inherited` is null, or points to
/// `inherited_count` values of the predicted boundary state, in the order of
/// [`mag_render_adapter_v212_inherited_methods`]; it is read during the call only.
///
/// Version 3 appends the RSX address map the window reads asset textures through. A version-2
/// record ends before [`Self::local_address`] and has no map.
#[repr(C)]
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct V212MainInput {
    pub abi_version: u32,
    pub struct_bytes: u32,
    pub user_block: u32,
    pub marker_base: u32,
    pub pass: u32,
    /// [`FLAG_SORT_COMPLETE`]; other bits are refused.
    pub flags: u32,
    pub vm: u64,
    pub invocation: u64,
    pub ppu_owner: u64,
    pub pass_occurrence: u64,
    pub execution_update: u64,
    pub publication: u64,
    pub copy_budget: u64,
    pub inherited: *const u32,
    pub inherited_count: u32,
    pub reserved: u32,
    /// RSX local memory (location 1 of a texture descriptor) as the runtime maps it: the guest
    /// address of local offset 0 and the bytes mapped from there. A size of 0 gives no local
    /// mapping, and every local-memory texture declines. The range must lie below `2^32`.
    pub local_address: u32,
    pub local_size: u32,
    /// Null, or `io_page_count` (at most [`MAX_IO_PAGES`]) guest addresses: entry `n` is where I/O
    /// page `n` (RSX main-memory offsets `n · 1 MiB` onward) is mapped, or [`IO_PAGE_UNMAPPED`].
    /// Read during the call only. Null gives no I/O mapping, and every main-memory texture
    /// declines.
    pub io_pages: *const u32,
    pub io_page_count: u32,
    pub map_reserved: u32,
}

impl Default for V212MainInput {
    fn default() -> Self {
        Self {
            abi_version: 0,
            struct_bytes: 0,
            user_block: 0,
            marker_base: 0,
            pass: 0,
            flags: 0,
            vm: 0,
            invocation: 0,
            ppu_owner: 0,
            pass_occurrence: 0,
            execution_update: 0,
            publication: 0,
            copy_budget: 0,
            inherited: std::ptr::null(),
            inherited_count: 0,
            reserved: 0,
            local_address: 0,
            local_size: 0,
            io_pages: std::ptr::null(),
            io_page_count: 0,
            map_reserved: 0,
        }
    }
}

/// The outcome of a preparation. `code` is [`code::PREPARED`] with a nonzero `handle`, or why
/// not; `packet_reason` is the packet builder's reason (from 1) for a packet decline, and
/// `item` the item a decline belongs to (`u32::MAX`: none). `cohort_items` is the copied
/// cohort's size (`u32::MAX`: not reached).
#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct V212MainResult {
    pub abi_version: u32,
    pub struct_bytes: u32,
    pub code: u32,
    pub packet_reason: u32,
    pub item: u32,
    pub cohort_items: u32,
    pub imports: u32,
    pub draws: u32,
    pub handle: u64,
    pub copied_bytes: u64,
}

#[cfg(target_pointer_width = "64")]
const _: () = {
    assert!(size_of::<V212MainInput>() == 120);
    assert!(
        std::mem::offset_of!(V212MainInput, local_address) == V212_MAIN_INPUT_V2_BYTES as usize
    );
    assert!(size_of::<V212TextureStats>() == 128);
    assert!(size_of::<V212MainResult>() == 48);
    assert!(size_of::<PacketImport>() == 24);
    assert!(size_of::<SurfaceKey>() == 32);
    assert!(size_of::<ResolvedSurface>() == 32);
};

/// The host's guest reader: copies `bytes` bytes at guest `address` into `out` and returns 0,
/// or returns nonzero and leaves the copy undefined.
pub type GuestRead = unsafe extern "C" fn(*mut c_void, u32, u32, *mut u8) -> i32;
/// The host's commit: receives the packet's descriptor, valid only during the call, and returns
/// the host's status. The descriptor is a `MagRenderScenePacketV3Desc`, or a
/// `MagRenderScenePacketV5Desc` when the packet has depth-colour steps; its first word, the ABI
/// version (3 or 5), says which.
pub type PacketCommit = unsafe extern "C" fn(*mut c_void, *const c_void) -> i32;

/// The host's surface resolver: finds the one existing allocation for the key and borrows it,
/// writes what it found and returns 0, or returns a negative [`ResolveRefusal`] status.
pub type SurfaceResolve =
    unsafe extern "C" fn(*mut c_void, *const SurfaceKey, *mut ResolvedSurface) -> i32;

struct HostResolver {
    resolve: SurfaceResolve,
    userdata: *mut c_void,
}

impl SurfaceResolver for HostResolver {
    fn resolve(&mut self, key: &SurfaceKey) -> Result<ResolvedSurface, ResolveRefusal> {
        let mut out = ResolvedSurface::default();
        // SAFETY: the host's resolver reads `key` and writes at most one record to `out`, per
        // `mag_render_adapter_v212_main_prepare_with_surfaces`'s contract.
        let status = unsafe { (self.resolve)(self.userdata, key, &mut out) };
        match status {
            0 => Ok(out),
            status if status < 0 => Err(ResolveRefusal::from_status(status)),
            _ => Err(ResolveRefusal::Failed),
        }
    }
}

/// Surface declines counted since the process started, by [`SurfaceDeclineReason::code`] − 1.
fn surface_declines() -> MutexGuard<'static, [u64; SurfaceDeclineReason::ALL.len()]> {
    static DECLINES: OnceLock<Mutex<[u64; SurfaceDeclineReason::ALL.len()]>> = OnceLock::new();
    DECLINES
        .get_or_init(|| Mutex::new([0; SurfaceDeclineReason::ALL.len()]))
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner())
}

struct HostReader {
    read: GuestRead,
    userdata: *mut c_void,
}

impl GuestMemory for HostReader {
    fn read(&self, address: u32, length: u32) -> Result<Vec<u8>, SourceError> {
        let mut bytes = vec![0u8; length as usize];
        // SAFETY: the host's reader writes at most `length` bytes into `bytes`, per
        // `mag_render_adapter_v212_main_prepare`'s contract.
        let status = unsafe { (self.read)(self.userdata, address, length, bytes.as_mut_ptr()) };
        if status != 0 {
            return Err(SourceError {
                address,
                length,
                reason: format!("host read {status}"),
            });
        }
        Ok(bytes)
    }
}

/// The RSX address map of an input. `io` is the host's page table, when it gave one.
fn address_map(input: &V212MainInput, io: Option<&[u32]>) -> FixedAddressMap {
    FixedAddressMap {
        local: (input.local_size != 0).then_some((input.local_address, input.local_size)),
        io_pages: io
            .unwrap_or_default()
            .iter()
            .enumerate()
            .filter(|(_, guest)| **guest != IO_PAGE_UNMAPPED)
            .map(|(page, guest)| (page as u32, *guest))
            .collect(),
    }
}

struct Session {
    #[cfg(feature = "v212-vulkan")]
    vulkan: vulkan::Compiler,
    compiler: ProgramCompiler<RsxTranslator>,
    store: DeformationStore,
    /// Decoded asset textures, kept across the windows of one VM.
    textures: TextureUploadCache,
    /// The VM the cached textures were read in (0: none yet).
    textures_vm: u64,
}

#[derive(Default)]
struct Packets {
    next: u64,
    kept: HashMap<u64, V212MainPacket>,
}

fn session() -> MutexGuard<'static, Session> {
    static SESSION: OnceLock<Mutex<Session>> = OnceLock::new();
    SESSION
        .get_or_init(|| {
            Mutex::new(Session {
                #[cfg(feature = "v212-vulkan")]
                vulkan: vulkan::Compiler::default(),
                compiler: ProgramCompiler::new(RsxTranslator, true),
                store: DeformationStore::new(),
                textures: TextureUploadCache::new(UploadLimits::default()),
                textures_vm: 0,
            })
        })
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner())
}

/// The asset-texture counters since the process started
/// ([`mag_render_adapter_v212_main_texture_stats`]). Every count saturates.
///
/// - `windows`: preparations whose targets were wrapped (every one that got past the input
///   checks); `local_maps` and `io_maps`: those whose input carried a local or an I/O mapping.
/// - `uploaded`: uploaded images added to packets (an image used twice in one window counts
///   once).
/// - `declines`: texture requests declined, by name in
///   [`mag_render_adapter_v212_main_texture_declines`].
/// - The rest are the cache's counters (`texture_upload::UploadStats`) after the latest
///   preparation or reset.
#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct V212TextureStats {
    pub abi_version: u32,
    pub struct_bytes: u32,
    pub windows: u64,
    pub local_maps: u64,
    pub io_maps: u64,
    pub uploaded: u64,
    pub version_hits: u64,
    pub content_hits: u64,
    pub decodes: u64,
    pub snapshot_reads: u64,
    pub version_reads: u64,
    pub uncached: u64,
    pub evictions: u64,
    pub revocations: u64,
    pub entries: u64,
    pub resident_bytes: u64,
    pub declines: u64,
}

/// Version of [`V212TextureStats`].
pub const V212_TEXTURE_STATS_ABI: u32 = 1;

#[derive(Default)]
struct TextureCounters {
    windows: u64,
    local_maps: u64,
    io_maps: u64,
    uploaded: u64,
    declines: BTreeMap<&'static str, u64>,
    cache: UploadStats,
}

/// The texture counters. No other lock is taken while they are held.
fn texture_counters() -> MutexGuard<'static, TextureCounters> {
    static COUNTERS: OnceLock<Mutex<TextureCounters>> = OnceLock::new();
    COUNTERS
        .get_or_init(Mutex::default)
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner())
}

fn bump(value: &mut u64, by: u64) {
    *value = value.saturating_add(by);
}

/// The switch of the omission diagnostic: `MAG_RENDER_MAIN_OMIT_UNSUPPORTED_GEOMETRY=1`, read
/// once.
pub fn omit_unsupported_geometry() -> bool {
    static ON: OnceLock<bool> = OnceLock::new();
    *ON.get_or_init(|| {
        std::env::var_os("MAG_RENDER_MAIN_OMIT_UNSUPPORTED_GEOMETRY").is_some_and(|v| v == "1")
    })
}

/// Items left out of prepared packets under the omission diagnostic, since the process started.
#[derive(Default)]
struct OmissionCounters {
    /// Prepared packets that left at least one item out.
    packets: u64,
    items: u64,
    /// Items by the decline they would have caused (`MainDeclineReason`'s name).
    reasons: BTreeMap<String, u64>,
}

/// The omission counters. No other lock is taken while they are held.
fn omission_counters() -> MutexGuard<'static, OmissionCounters> {
    static COUNTERS: OnceLock<Mutex<OmissionCounters>> = OnceLock::new();
    COUNTERS
        .get_or_init(Mutex::default)
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner())
}

/// The omission diagnostic's state ([`mag_render_adapter_v212_main_omitted`]).
#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct V212OmittedStats {
    /// 1 when `MAG_RENDER_MAIN_OMIT_UNSUPPORTED_GEOMETRY=1`.
    pub enabled: u32,
    pub reserved: u32,
    /// Prepared packets that left at least one item out.
    pub packets: u64,
    /// Items left out of prepared packets.
    pub items: u64,
}

/// Writes `pairs` joined by commas to `out`: at most `capacity − 1` bytes, cut at a pair
/// boundary, then a NUL. Returns the length of the whole list, without its NUL.
///
/// # Safety
///
/// `out` is null or writable for `capacity` bytes.
unsafe fn write_pairs(pairs: &[String], out: *mut c_char, capacity: u32) -> u32 {
    let list = pairs.join(",");
    if !out.is_null() && capacity != 0 {
        let room = capacity as usize - 1;
        let mut used = 0;
        for pair in pairs {
            let next = used + usize::from(used != 0) + pair.len();
            if next > room {
                break;
            }
            used = next;
        }
        // SAFETY: `used < capacity`, and a non-null `out` is writable for `capacity` bytes.
        unsafe {
            std::ptr::copy_nonoverlapping(list.as_ptr(), out.cast::<u8>(), used);
            out.add(used).write(0);
        }
    }
    u32::try_from(list.len()).unwrap_or(u32::MAX)
}

/// The counted name of a texture decline: the wrapper's own reasons, or the upload's
/// (`texture_upload::decline_name`).
pub fn texture_decline_name(reason: &TextureUploadDeclineReason) -> &'static str {
    match reason {
        TextureUploadDeclineReason::NotBound => "not-bound",
        TextureUploadDeclineReason::AliasesRenderTarget => "aliases-render-target",
        TextureUploadDeclineReason::Upload(decline) => decline_name(decline),
    }
}

/// Keeps the cached textures for windows of `vm`: images read in another VM name nothing in
/// this one, so a change of VM drops them all.
fn enter_vm(textures: &mut TextureUploadCache, textures_vm: &mut u64, vm: u64) {
    if *textures_vm != vm {
        textures.revoke_all();
        *textures_vm = vm;
    }
}

/// Drops every cached texture and forgets their VM. Returns how many entries were dropped.
fn revoke_textures() -> u64 {
    let (dropped, cache) = {
        let mut session = session();
        let dropped = session.textures.stats().entries as u64;
        session.textures.revoke_all();
        session.textures_vm = 0;
        (dropped, session.textures.stats())
    };
    texture_counters().cache = cache;
    dropped
}

fn packets() -> MutexGuard<'static, Packets> {
    static PACKETS: OnceLock<Mutex<Packets>> = OnceLock::new();
    PACKETS
        .get_or_init(Mutex::default)
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner())
}

/// Keeps `packet` under a new nonzero handle, or returns `None` when [`MAX_PACKETS`] are kept.
pub fn keep_packet(packet: V212MainPacket) -> Option<u64> {
    let mut packets = packets();
    if packets.kept.len() >= MAX_PACKETS {
        return None;
    }
    packets.next = packets.next.wrapping_add(1).max(1);
    let handle = packets.next;
    packets.kept.insert(handle, packet);
    Some(handle)
}

/// Packets kept now.
pub fn kept_packets() -> usize {
    packets().kept.len()
}

fn take_packet(handle: u64) -> Option<V212MainPacket> {
    packets().kept.remove(&handle)
}

/// The detail of the last declined preparation, for [`mag_render_adapter_v212_main_last_decline`].
static LAST_DECLINE: std::sync::Mutex<String> = std::sync::Mutex::new(String::new());

fn declined(result: &mut V212MainResult, decline: &V212MainDecline) {
    if let Ok(mut last) = LAST_DECLINE.lock() {
        last.clear();
        last.push_str(&decline.to_string());
    }
    result.code = decline.reason.code();
    result.packet_reason = decline.packet.map_or(0, packet_reason_code);
    result.item = decline
        .item
        .and_then(|item| u32::try_from(item).ok())
        .unwrap_or(u32::MAX);
    result.cohort_items = decline.cohort_items.map_or(u32::MAX, |items| {
        u32::try_from(items).unwrap_or(u32::MAX - 1)
    });
    result.copied_bytes = decline.copied_bytes;
}

/// The values of a host snapshot, or `None` when the pointer is null or the count is not the
/// method list's.
///
/// # Safety
///
/// A non-null `values` is readable for `count` values.
unsafe fn snapshot<'a>(values: *const u32, count: u32) -> Option<&'a [u32]> {
    if values.is_null() || count as usize != inherited_snapshot_methods().len() {
        return None;
    }
    // SAFETY: non-null and readable for `count` values, per this function's contract.
    Some(unsafe { std::slice::from_raw_parts(values, count as usize) })
}

fn prepare(
    input: &V212MainInput,
    inherited: Option<&[u32]>,
    io_pages: Option<&[u32]>,
    reader: &HostReader,
    resolver: Option<&mut dyn SurfaceResolver>,
    result: &mut V212MainResult,
) -> u32 {
    let submission = V212MainSubmission {
        user_block: input.user_block,
        marker_base: input.marker_base,
        pass: input.pass,
        identity: V212MainIdentity {
            vm: input.vm,
            invocation: input.invocation,
            ppu_owner: input.ppu_owner,
            pass_occurrence: input.pass_occurrence,
            execution_update: input.execution_update,
            publication: input.publication,
        },
        sort_complete: input.flags & FLAG_SORT_COMPLETE != 0,
    };
    let mut budgets = V212CopyBudgets::default();
    if input.copy_budget != 0 {
        budgets.copy_bytes = input.copy_budget;
    }
    let map = address_map(input, io_pages);
    let inputs = V212FrameInputs {
        toc: Some(RETAIL_V212.toc),
        // A prediction that does not decode is no prediction.
        inherited: inherited.and_then(|values| decode_boundary(values).ok()),
        address_map: &map,
        sample_grid: (1, 1),
        // The 2.12 Main phase generates the producer banks for index 0.
        target_index: 0,
        alpha_window_tail: [0; 3],
        budgets: MainBudgets::default(),
        omit_unsupported_geometry: omit_unsupported_geometry(),
    };
    let (built, window) = {
        let mut session = session();
        let Session {
            #[cfg(feature = "v212-vulkan")]
            vulkan,
            compiler,
            store,
            textures,
            textures_vm,
        } = &mut *session;
        enter_vm(textures, textures_vm, input.vm);
        // Asset textures are read through the host's reader, while the submission is held, and
        // kept as owned images; render targets keep their import.
        let mut targets = UploadedTextures::new(
            V212Surfaces::retail_v212(resolver),
            textures,
            reader as &dyn GuestMemory,
            &map,
        );
        let built = build_v212_main(
            reader,
            &submission,
            &inputs,
            &budgets,
            &mut targets,
            compiler,
            store,
        );
        #[cfg(feature = "v212-vulkan")]
        let built = built.and_then(|packet| vulkan.prepare(packet));
        let surfaces = targets.inner().declines();
        if !surfaces.is_empty() {
            let mut counts = surface_declines();
            for decline in surfaces {
                let slot = &mut counts[decline.reason.code() as usize - 1];
                *slot = slot.saturating_add(1);
            }
        }
        let declines: Vec<&'static str> = targets
            .declines()
            .iter()
            .map(|decline| texture_decline_name(&decline.reason))
            .collect();
        let uploaded = targets.uploaded().len() as u64;
        drop(targets);
        (built, (declines, uploaded, textures.stats()))
    };
    {
        let (declines, uploaded, cache) = window;
        let mut counters = texture_counters();
        bump(&mut counters.windows, 1);
        bump(&mut counters.local_maps, u64::from(map.local.is_some()));
        bump(&mut counters.io_maps, u64::from(!map.io_pages.is_empty()));
        bump(&mut counters.uploaded, uploaded);
        for name in declines {
            bump(counters.declines.entry(name).or_default(), 1);
        }
        counters.cache = cache;
    }
    match built {
        Ok(packet) => {
            if !packet.omitted.is_empty() {
                let mut counters = omission_counters();
                bump(&mut counters.packets, 1);
                bump(&mut counters.items, packet.omitted.len() as u64);
                for omitted in &packet.omitted {
                    bump(
                        counters
                            .reasons
                            .entry(format!("{:?}", omitted.reason))
                            .or_default(),
                        1,
                    );
                }
            }
            result.cohort_items = u32::try_from(packet.items).unwrap_or(u32::MAX - 1);
            result.imports = packet.imports.len() as u32;
            result.draws = packet.draws;
            result.copied_bytes = packet.copied_bytes;
            match keep_packet(packet) {
                Some(handle) => {
                    result.handle = handle;
                    code::PREPARED
                }
                None => code::BUSY,
            }
        }
        Err(decline) => {
            declined(result, &decline);
            result.code
        }
    }
}

/// The input record behind `input`: a version-3 record whole, or a version-2 record's first
/// [`V212_MAIN_INPUT_V2_BYTES`] with no address map. `None` for another version or size, a
/// flag or reserved word that is set, a local range past `2^32`, or an I/O table that is null
/// with a count, has a count without a table, or is longer than [`MAX_IO_PAGES`].
///
/// # Safety
///
/// `input` is non-null and readable for the size its `struct_bytes` names, which must be at least
/// its first two words.
unsafe fn read_input(input: *const V212MainInput) -> Option<V212MainInput> {
    // SAFETY: the record begins with its version and size, per this function's contract.
    let (version, bytes) = unsafe {
        (
            std::ptr::addr_of!((*input).abi_version).read(),
            std::ptr::addr_of!((*input).struct_bytes).read(),
        )
    };
    let record = match (version, bytes) {
        // SAFETY: a version-3 record is readable whole.
        (V212_MAIN_ABI, b) if b as usize == size_of::<V212MainInput>() => unsafe { input.read() },
        (V212_MAIN_ABI_V2, V212_MAIN_INPUT_V2_BYTES) => {
            let mut record = V212MainInput::default();
            // SAFETY: the caller's record is readable for its 96 bytes, which end on a field
            // boundary of this one (asserted at compile time); the rest keeps its defaults.
            unsafe {
                std::ptr::copy_nonoverlapping(
                    input.cast::<u8>(),
                    (&mut record as *mut V212MainInput).cast::<u8>(),
                    V212_MAIN_INPUT_V2_BYTES as usize,
                )
            };
            record
        }
        _ => return None,
    };
    let local_end = u64::from(record.local_address) + u64::from(record.local_size);
    let valid = record.flags & !FLAG_SORT_COMPLETE == 0
        && record.reserved == 0
        && record.map_reserved == 0
        && local_end <= 1 << 32
        && record.io_pages.is_null() == (record.io_page_count == 0)
        && record.io_page_count <= MAX_IO_PAGES;
    valid.then_some(record)
}

/// Copies one Main run's sources through `read` and plans its packet, writing the outcome to
/// `out`. Returns `out.code` (see [`code`] and the window's decline codes). The host must call
/// it while the submission is held.
///
/// # Safety
///
/// `input` is null or points to a [`V212MainInput`] that begins with its version and size and is
/// readable for the size it names (a version-2 record is [`V212_MAIN_INPUT_V2_BYTES`]), whose
/// `inherited` is null or readable for `inherited_count` values and, in version 3, whose
/// `io_pages` is null or readable for `io_page_count` values; `out` is null or points to a
/// writable [`V212MainResult`]. `read` must be safe to call with `userdata` for the duration of
/// the call, write at most the requested bytes, and not unwind.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn mag_render_adapter_v212_main_prepare(
    input: *const V212MainInput,
    read: Option<GuestRead>,
    userdata: *mut c_void,
    out: *mut V212MainResult,
) -> u32 {
    // SAFETY: the same contract, with no resolver.
    unsafe {
        mag_render_adapter_v212_main_prepare_with_surfaces(
            input,
            read,
            userdata,
            None,
            std::ptr::null_mut(),
            out,
        )
    }
}

/// [`mag_render_adapter_v212_main_prepare`] with the host's surface resolver, which the window's
/// targets call, on this thread and only during this call, for each surface key they bind
/// ([`crate::v212_main_targets`]). Without a resolver every window that reaches its targets
/// declines.
///
/// # Safety
///
/// As [`mag_render_adapter_v212_main_prepare`]; and `resolve`, when given, must be safe to call
/// with `resolve_userdata` for the duration of the call, read only the key, write at most one
/// [`ResolvedSurface`] and not unwind.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn mag_render_adapter_v212_main_prepare_with_surfaces(
    input: *const V212MainInput,
    read: Option<GuestRead>,
    userdata: *mut c_void,
    resolve: Option<SurfaceResolve>,
    resolve_userdata: *mut c_void,
    out: *mut V212MainResult,
) -> u32 {
    if !mag_render_adapter_core::runtime::enabled() {
        return code::SWITCH_OFF;
    }
    let (Some(read), false, false) = (read, input.is_null(), out.is_null()) else {
        return code::INPUT;
    };
    // SAFETY: a non-null `input` is readable for its record, per this function's contract.
    let Some(input) = (unsafe { read_input(input) }) else {
        return code::INPUT;
    };
    // SAFETY: a non-null `inherited` is readable for `inherited_count` values, per this
    // function's contract.
    let inherited = unsafe { snapshot(input.inherited, input.inherited_count) };
    // SAFETY: a non-null `io_pages` is readable for `io_page_count` values, per this function's
    // contract; `read_input` refused a null table with a count.
    let io_pages = (!input.io_pages.is_null()).then(|| unsafe {
        std::slice::from_raw_parts(input.io_pages, input.io_page_count as usize)
    });
    let mut result = V212MainResult {
        abi_version: input.abi_version,
        struct_bytes: size_of::<V212MainResult>() as u32,
        item: u32::MAX,
        cohort_items: u32::MAX,
        ..V212MainResult::default()
    };
    let reader = HostReader { read, userdata };
    let mut resolver = resolve.map(|resolve| HostResolver {
        resolve,
        userdata: resolve_userdata,
    });
    result.code = catch_unwind(AssertUnwindSafe(|| {
        let resolver = resolver
            .as_mut()
            .map(|resolver| resolver as &mut dyn SurfaceResolver);
        prepare(&input, inherited, io_pages, &reader, resolver, &mut result)
    }))
    .unwrap_or_else(|_| {
        // A cache left mid-update is not trusted: every retained image is dropped.
        let _ = catch_unwind(revoke_textures);
        code::PANIC
    });
    if result.code != code::PREPARED {
        result.handle = 0;
    }
    // SAFETY: a non-null `out` is writable, per this function's contract.
    unsafe { out.write(result) };
    result.code
}

/// Copies the detail of the last declined preparation (the window's decline and what it read)
/// to `out` as a NUL-terminated string, truncated to `capacity − 1` bytes, and returns the
/// detail's full length (0 when no preparation has declined). For the host's bounded decline
/// lines.
///
/// # Safety
///
/// `out` is null or writable for `capacity` bytes.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn mag_render_adapter_v212_main_last_decline(
    out: *mut u8,
    capacity: u32,
) -> u32 {
    let Ok(last) = LAST_DECLINE.lock() else {
        return 0;
    };
    if !out.is_null() && capacity != 0 {
        let n = last.len().min(capacity as usize - 1);
        // SAFETY: `out` is writable for `capacity` bytes, per this function's contract, and
        // `n < capacity`.
        unsafe {
            std::ptr::copy_nonoverlapping(last.as_ptr(), out, n);
            out.add(n).write(0);
        }
    }
    u32::try_from(last.len()).unwrap_or(u32::MAX)
}

/// Writes up to `capacity` of the packet's imports to `out` and returns how many the packet has
/// (0 for an unknown handle). Does not consume the handle.
///
/// # Safety
///
/// `out` is null or writable for `capacity` [`PacketImport`] records.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn mag_render_adapter_v212_main_imports(
    handle: u64,
    out: *mut PacketImport,
    capacity: u32,
) -> u32 {
    if !mag_render_adapter_core::runtime::enabled() {
        return 0;
    }
    let packets = packets();
    let Some(packet) = packets.kept.get(&handle) else {
        return 0;
    };
    if !out.is_null() {
        for (n, import) in packet.imports.iter().take(capacity as usize).enumerate() {
            // SAFETY: `n < capacity`, and a non-null `out` is writable for `capacity` records.
            unsafe { out.add(n).write(*import) };
        }
    }
    packet.imports.len() as u32
}

/// Writes up to `capacity` borrowed generations of the packet's imports to `out`, in the order
/// of [`mag_render_adapter_v212_main_imports`], and returns how many imports the packet has (0
/// for an unknown handle). A generation of 0 is not checked. Does not consume the handle.
///
/// # Safety
///
/// `out` is null or writable for `capacity` `u64` values.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn mag_render_adapter_v212_main_import_generations(
    handle: u64,
    out: *mut u64,
    capacity: u32,
) -> u32 {
    if !mag_render_adapter_core::runtime::enabled() {
        return 0;
    }
    let packets = packets();
    let Some(packet) = packets.kept.get(&handle) else {
        return 0;
    };
    if !out.is_null() {
        for (n, generation) in packet
            .generations
            .iter()
            .take(capacity as usize)
            .enumerate()
        {
            // SAFETY: `n < capacity`, and a non-null `out` is writable for `capacity` values.
            unsafe { out.add(n).write(*generation) };
        }
    }
    packet.imports.len() as u32
}

/// Writes up to `capacity` surface-decline counts to `out`, the count of the reason with code
/// `n + 1` at `out[n]` ([`SurfaceDeclineReason::code`]), and returns how many reasons there are.
///
/// # Safety
///
/// `out` is null or writable for `capacity` `u64` values.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn mag_render_adapter_v212_main_surface_declines(
    out: *mut u64,
    capacity: u32,
) -> u32 {
    let counts = *surface_declines();
    if !out.is_null() {
        for (n, count) in counts.iter().take(capacity as usize).enumerate() {
            // SAFETY: `n < capacity`, and a non-null `out` is writable for `capacity` values.
            unsafe { out.add(n).write(*count) };
        }
    }
    counts.len() as u32
}

/// Writes the asset-texture counters ([`V212TextureStats`]) to `out` and returns 1, or returns 0
/// when `out` is null.
///
/// # Safety
///
/// `out` is null or points to a writable [`V212TextureStats`].
#[unsafe(no_mangle)]
pub unsafe extern "C" fn mag_render_adapter_v212_main_texture_stats(
    out: *mut V212TextureStats,
) -> u32 {
    if out.is_null() {
        return 0;
    }
    let stats = {
        let c = texture_counters();
        V212TextureStats {
            abi_version: V212_TEXTURE_STATS_ABI,
            struct_bytes: size_of::<V212TextureStats>() as u32,
            windows: c.windows,
            local_maps: c.local_maps,
            io_maps: c.io_maps,
            uploaded: c.uploaded,
            version_hits: c.cache.version_hits,
            content_hits: c.cache.content_hits,
            decodes: c.cache.decodes,
            snapshot_reads: c.cache.snapshot_reads,
            version_reads: c.cache.version_reads,
            uncached: c.cache.uncached,
            evictions: c.cache.evictions,
            revocations: c.cache.revocations,
            entries: c.cache.entries as u64,
            resident_bytes: c.cache.resident_bytes,
            declines: c
                .declines
                .values()
                .fold(0u64, |sum, n| sum.saturating_add(*n)),
        }
    };
    // SAFETY: a non-null `out` is writable, per this function's contract.
    unsafe { out.write(stats) };
    1
}

/// Writes the texture declines counted so far as `name:count` pairs joined by commas, in name
/// order ([`texture_decline_name`]), to `out`: at most `capacity − 1` bytes, cut at a pair
/// boundary, then a NUL. Returns the length of the whole list, without its NUL, so a return of
/// `capacity` or more means the list was cut.
///
/// # Safety
///
/// `out` is null or writable for `capacity` bytes.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn mag_render_adapter_v212_main_texture_declines(
    out: *mut c_char,
    capacity: u32,
) -> u32 {
    let pairs: Vec<String> = texture_counters()
        .declines
        .iter()
        .map(|(name, count)| format!("{name}:{count}"))
        .collect();
    // SAFETY: `out` is null or writable for `capacity` bytes, per this function's contract.
    unsafe { write_pairs(&pairs, out, capacity) }
}

/// Writes the omission diagnostic's state ([`V212OmittedStats`]) to a non-null `stats`, and the
/// items left out of prepared packets so far as `reason:count` pairs joined by commas, in name
/// order, to `out`: at most `capacity − 1` bytes, cut at a pair boundary, then a NUL. Returns the
/// length of the whole list, without its NUL.
///
/// # Safety
///
/// `stats` is null or points to a writable [`V212OmittedStats`]; `out` is null or writable for
/// `capacity` bytes.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn mag_render_adapter_v212_main_omitted(
    stats: *mut V212OmittedStats,
    out: *mut c_char,
    capacity: u32,
) -> u32 {
    let (counts, pairs) = {
        let c = omission_counters();
        let pairs: Vec<String> = c
            .reasons
            .iter()
            .map(|(name, count)| format!("{name}:{count}"))
            .collect();
        (
            V212OmittedStats {
                enabled: u32::from(omit_unsupported_geometry()),
                reserved: 0,
                packets: c.packets,
                items: c.items,
            },
            pairs,
        )
    };
    if !stats.is_null() {
        // SAFETY: a non-null `stats` is writable, per this function's contract.
        unsafe { stats.write(counts) };
    }
    // SAFETY: `out` is null or writable for `capacity` bytes, per this function's contract.
    unsafe { write_pairs(&pairs, out, capacity) }
}

/// Drops every cached texture image and forgets their VM: the host calls it when its Main
/// session ends or latches. Returns how many cached images were dropped. Packets already planned
/// keep their own images.
#[unsafe(no_mangle)]
pub extern "C" fn mag_render_adapter_v212_main_reset_textures() -> u32 {
    catch_unwind(revoke_textures)
        .map(|dropped| u32::try_from(dropped).unwrap_or(u32::MAX))
        .unwrap_or(0)
}

/// Writes up to `capacity` methods of the boundary snapshot, in order, to `out` and returns how
/// many there are. The host reads the RSX registers of these methods at the boundary and passes
/// their values, in this order, to the functions below and as [`V212MainInput::inherited`].
///
/// # Safety
///
/// `out` is null or writable for `capacity` values.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn mag_render_adapter_v212_inherited_methods(
    out: *mut u32,
    capacity: u32,
) -> u32 {
    let methods = inherited_snapshot_methods();
    if !out.is_null() {
        for (n, method) in methods.iter().take(capacity as usize).enumerate() {
            // SAFETY: `n < capacity`, and a non-null `out` is writable for `capacity` values.
            unsafe { out.add(n).write(*method) };
        }
    }
    methods.len() as u32
}

fn check_code(check: Result<(), InheritedCheck>) -> u32 {
    match check {
        Ok(()) => code::PREPARED,
        Err(InheritedCheck::Mismatch) => code::INHERITED_MISMATCH,
        Err(InheritedCheck::Unreadable(_)) => code::INHERITED_UNREADABLE,
    }
}

/// Checks the boundary state the host observed (`values`) against the prediction the packet was
/// planned with. Returns [`code::PREPARED`] when they agree, [`code::INHERITED_MISMATCH`] or
/// [`code::INHERITED_UNREADABLE`] when not, or [`code::UNKNOWN_HANDLE`]. Does not consume the
/// handle: on a mismatch the host releases the packet and declines its position.
///
/// # Safety
///
/// `values` is null or readable for `count` values.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn mag_render_adapter_v212_main_verify(
    handle: u64,
    values: *const u32,
    count: u32,
) -> u32 {
    if !mag_render_adapter_core::runtime::enabled() {
        return code::SWITCH_OFF;
    }
    let packets = packets();
    let Some(packet) = packets.kept.get(&handle) else {
        return code::UNKNOWN_HANDLE;
    };
    // SAFETY: per this function's contract.
    let (Some(predicted), Some(values)) = (packet.inherited.as_ref(), unsafe {
        snapshot(values, count)
    }) else {
        return code::INHERITED_UNREADABLE;
    };
    catch_unwind(AssertUnwindSafe(|| {
        check_code(verify_inherited(predicted, values))
    }))
    .unwrap_or(code::PANIC)
}

/// Compares two observed boundary states as [`mag_render_adapter_v212_main_verify`] compares a
/// prediction: [`code::PREPARED`] when `current` would have confirmed `previous`.
///
/// # Safety
///
/// `previous` and `current` are null or readable for `count` values.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn mag_render_adapter_v212_inherited_same(
    previous: *const u32,
    current: *const u32,
    count: u32,
) -> u32 {
    if !mag_render_adapter_core::runtime::enabled() {
        return code::SWITCH_OFF;
    }
    // SAFETY: per this function's contract.
    let (Some(previous), Some(current)) = (unsafe { snapshot(previous, count) }, unsafe {
        snapshot(current, count)
    }) else {
        return code::INHERITED_UNREADABLE;
    };
    catch_unwind(AssertUnwindSafe(|| match decode_boundary(previous) {
        Ok(predicted) => check_code(verify_inherited(&predicted, current)),
        Err(_) => code::INHERITED_UNREADABLE,
    }))
    .unwrap_or(code::PANIC)
}

/// Consumes the handle: calls `commit` once with the packet's descriptor and `userdata`, stores
/// its status in `status`, and drops the packet. The descriptor is ABI3, or ABI5 when the packet
/// has depth-colour steps, which only an ABI5 descriptor carries ([`PacketCommit`]). Returns
/// [`code::PREPARED`] when `commit` was called, or why not (the handle is consumed unless it was
/// unknown).
///
/// # Safety
///
/// `status` is null or writable; `commit` must be safe to call with `userdata` and must not keep
/// the descriptor past the call or unwind.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn mag_render_adapter_v212_main_commit(
    handle: u64,
    commit: Option<PacketCommit>,
    userdata: *mut c_void,
    status: *mut i32,
) -> u32 {
    if !mag_render_adapter_core::runtime::enabled() {
        return code::SWITCH_OFF;
    }
    let Some(packet) = take_packet(handle) else {
        return code::UNKNOWN_HANDLE;
    };
    let Some(commit) = commit else {
        return code::INPUT;
    };
    let view = packet.builder.view();
    // A packet with depth-colour steps commits through ABI5: its ABI3 form has no steps, so its
    // derived images would be sampled unwritten. Every other packet stays ABI3.
    let v5 = (!packet.builder.depth_colour.is_empty()).then(|| view.desc_v5());
    let desc: *const c_void = match &v5 {
        Some(v5) => (v5 as *const mag_render_abi::packet::DescV5).cast(),
        None => (view.desc() as *const mag_render_abi::packet::DescV3).cast(),
    };
    // SAFETY: the descriptor points into `packet`, `view` and `v5`, all alive and unchanged for
    // the call; `commit` keeps nothing past it, per this function's contract.
    let committed = unsafe { commit(userdata, desc) };
    if !status.is_null() {
        // SAFETY: a non-null `status` is writable.
        unsafe { status.write(committed) };
    }
    code::PREPARED
}

/// Consumes the handle and drops its packet. Returns 1 when a packet was dropped, else 0.
#[unsafe(no_mangle)]
pub extern "C" fn mag_render_adapter_v212_main_release(handle: u64) -> u32 {
    u32::from(take_packet(handle).is_some())
}

#[cfg(feature = "v212-vulkan")]
mod vulkan;

#[cfg(test)]
mod tests {
    use super::*;
    use mag_render_behavior::guest::SparseMemory;

    #[test]
    fn a_change_of_vm_drops_the_cached_textures() {
        // One 2 × 2 A8R8G8B8 texture in local memory, swizzled (a 2 × 2 square is its own
        // Morton order).
        let mut memory = SparseMemory::new();
        memory.put(0x4000_0100, &[7; 16]);
        let map = FixedAddressMap {
            local: Some((0x4000_0000, 0x1000)),
            io_pages: Vec::new(),
        };
        let descriptor = [
            0x100,
            0x0001_8529,
            0x0003_0303,
            0x8000_0000,
            0xaae4,
            0x0202_0000,
            0x0002_0002,
            0,
        ];
        let mut cache = TextureUploadCache::new(UploadLimits::default());
        let mut vm = 0;
        enter_vm(&mut cache, &mut vm, 7);
        cache.upload(&descriptor, &memory, &map, None).unwrap();
        // Another window of the same VM keeps it.
        enter_vm(&mut cache, &mut vm, 7);
        assert_eq!((cache.stats().entries, vm), (1, 7));
        // A window of another VM drops it.
        enter_vm(&mut cache, &mut vm, 8);
        let stats = cache.stats();
        assert_eq!((stats.entries, stats.revocations, vm), (0, 1, 8));
    }

    #[test]
    fn the_omission_report_is_off_and_empty_by_default() {
        // Nothing sets the switch in the test environment, and no packet omitted an item.
        let mut stats = V212OmittedStats {
            enabled: 7,
            ..Default::default()
        };
        let mut out = [0x55 as c_char; 8];
        // SAFETY: both point to writable storage of the stated size.
        let length =
            unsafe { mag_render_adapter_v212_main_omitted(&mut stats, out.as_mut_ptr(), 8) };
        assert_eq!(length, 0);
        assert_eq!(out[0], 0);
        assert_eq!(stats, V212OmittedStats::default());
        // SAFETY: null pointers are accepted.
        assert_eq!(
            unsafe {
                mag_render_adapter_v212_main_omitted(std::ptr::null_mut(), std::ptr::null_mut(), 0)
            },
            0
        );
        // Pairs are cut at a pair boundary.
        let pairs = [
            "DirectGeometry:2".to_owned(),
            "UnsupportedGeometry:711".to_owned(),
        ];
        let mut out = [0 as c_char; 20];
        // SAFETY: `out` is writable for 20 bytes.
        let length = unsafe { write_pairs(&pairs, out.as_mut_ptr(), 20) };
        assert_eq!(length, 40);
        let written: Vec<u8> = out
            .iter()
            .take_while(|&&c| c != 0)
            .map(|&c| c as u8)
            .collect();
        assert_eq!(written, b"DirectGeometry:2");
    }

    #[test]
    fn an_input_map_names_local_memory_and_the_mapped_pages() {
        let input = V212MainInput {
            local_address: 0xc000_0000,
            local_size: 0x1000,
            ..V212MainInput::default()
        };
        let io = [IO_PAGE_UNMAPPED, 0x3010_0000, IO_PAGE_UNMAPPED, 0x3000_0000];
        let map = address_map(&input, Some(&io));
        assert_eq!(map.local, Some((0xc000_0000, 0x1000)));
        assert_eq!(map.io_pages, vec![(1, 0x3010_0000), (3, 0x3000_0000)]);
        assert_eq!(
            address_map(&V212MainInput::default(), None),
            FixedAddressMap::default()
        );
    }
}
