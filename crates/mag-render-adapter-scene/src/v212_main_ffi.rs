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
//! [`mag_render_adapter_v212_inherited_methods`]). The planner reads the pass record with the
//! 2.12 pass layout (`pass_layout::RETAIL_V212`). Main's sort completion is not established
//! unless the host sets [`FLAG_SORT_COMPLETE`], which it does only after it has seen this
//! update's sort tickets complete; otherwise the window declines with `SortUnconfirmed`. The
//! surface identity is established: the targets read the renderer's surface table at
//! [`crate::v212_main_targets::RETAIL_V212_SURFACE_TABLE`] and resolve each plane through the
//! host.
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
use mag_render_behavior::rsx_location::RsxAddressMap;
use mag_render_behavior::setup::inherited_snapshot_methods;
use mag_render_behavior_glue::deformation::DeformationStore;
use mag_render_behavior_glue::main_packet::MainBudgets;
use mag_render_behavior_glue::programs::RsxTranslator;
use std::collections::HashMap;
use std::ffi::c_void;
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::sync::{Mutex, MutexGuard, OnceLock};

/// Version of [`V212MainInput`] and [`V212MainResult`].
pub const V212_MAIN_ABI: u32 = 2;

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
    /// The observed boundary state differs from the prediction (pipeline or texture units).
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
    assert!(size_of::<V212MainInput>() == 96);
    assert!(size_of::<V212MainResult>() == 48);
    assert!(size_of::<PacketImport>() == 24);
    assert!(size_of::<SurfaceKey>() == 32);
    assert!(size_of::<ResolvedSurface>() == 32);
};

/// The host's guest reader: copies `bytes` bytes at guest `address` into `out` and returns 0,
/// or returns nonzero and leaves the copy undefined.
pub type GuestRead = unsafe extern "C" fn(*mut c_void, u32, u32, *mut u8) -> i32;
/// The host's commit: receives the packet's `MagRenderScenePacketV3Desc`, valid only during the
/// call, and returns the host's status.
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

/// No RSX location is mapped until the 2.12 GCM address map is supplied.
struct Unmapped;

impl RsxAddressMap for Unmapped {
    fn local_memory(&self) -> Option<(u32, u32)> {
        None
    }
    fn io_page(&self, _page: u32) -> Option<u32> {
        None
    }
}

struct Session {
    compiler: ProgramCompiler<RsxTranslator>,
    store: DeformationStore,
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
                compiler: ProgramCompiler::new(RsxTranslator, true),
                store: DeformationStore::new(),
            })
        })
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner())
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
    let inputs = V212FrameInputs {
        toc: Some(RETAIL_V212.toc),
        // A prediction that does not decode is no prediction.
        inherited: inherited.and_then(|values| decode_boundary(values).ok()),
        address_map: &Unmapped,
        sample_grid: (1, 1),
        target_index: 0,
        colour_target: None,
        generation: None,
        alpha_window_tail: [0; 3],
        budgets: MainBudgets::default(),
    };
    let mut targets = V212Surfaces::retail_v212(resolver);
    let built = {
        let mut session = session();
        let Session { compiler, store } = &mut *session;
        build_v212_main(
            reader,
            &submission,
            &inputs,
            &budgets,
            &mut targets,
            compiler,
            store,
        )
    };
    if !targets.declines().is_empty() {
        let mut counts = surface_declines();
        for decline in targets.declines() {
            let slot = &mut counts[decline.reason.code() as usize - 1];
            *slot = slot.saturating_add(1);
        }
    }
    match built {
        Ok(packet) => {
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

/// Copies one Main run's sources through `read` and plans its packet, writing the outcome to
/// `out`. Returns `out.code` (see [`code`] and the window's decline codes). The host must call
/// it while the submission is held.
///
/// # Safety
///
/// `input` is null or points to a readable [`V212MainInput`] that begins with its version and
/// size, whose `inherited` is null or readable for `inherited_count` values; `out` is null or
/// points to a writable [`V212MainResult`]. `read` must be safe to call
/// with `userdata` for the duration of the call, write at most the requested bytes, and not
/// unwind.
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
    let input = unsafe { input.read() };
    if input.abi_version != V212_MAIN_ABI
        || input.struct_bytes as usize != size_of::<V212MainInput>()
        || input.flags & !FLAG_SORT_COMPLETE != 0
        || input.reserved != 0
    {
        return code::INPUT;
    }
    // SAFETY: a non-null `inherited` is readable for `inherited_count` values, per this
    // function's contract.
    let inherited = unsafe { snapshot(input.inherited, input.inherited_count) };
    let mut result = V212MainResult {
        abi_version: V212_MAIN_ABI,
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
        prepare(&input, inherited, &reader, resolver, &mut result)
    }))
    .unwrap_or(code::PANIC);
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
/// its status in `status`, and drops the packet. Returns [`code::PREPARED`] when `commit` was
/// called, or why not (the handle is consumed unless it was unknown).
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
    let desc: *const c_void = (view.desc() as *const mag_render_abi::packet::DescV3).cast();
    // SAFETY: the descriptor points into `packet` and `view`, both alive and unchanged for the
    // call; `commit` keeps nothing past it, per this function's contract.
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
