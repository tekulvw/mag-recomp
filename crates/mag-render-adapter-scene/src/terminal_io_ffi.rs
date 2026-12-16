//! Main's terminal transport over a host's guest services, behind a C ABI.
//!
//! [`TerminalHost`] is a versioned table of host callbacks, one per
//! [`TerminalIo`] and [`WatchIo`] operation, with fixed-width arguments and
//! `i32` statuses. [`HostTerminalIo`] implements both over such a table, and
//! [`mag_render_adapter_main_terminal`] runs one [`TerminalJob`] for an
//! [`OwnedMainFinish`] through it, synchronously. The retail 2.12 stream
//! terminal's entry points are in [`crate::v212_stream_ffi`].
//!
//! ## Callback statuses
//!
//! Every callback returns [`IO_OK`] or one of the error statuses below. The
//! values match the runtime's ring hand-off, so a host can return its statuses
//! unchanged:
//!
//! | status | meaning | [`IoError`] |
//! | --- | --- | --- |
//! | [`IO_BOUNDS`] (-1) | invalid argument or guest range | `Bounds` |
//! | [`IO_STALE`] (-3) | stale or mismatched state | `Stale` |
//! | [`IO_BUSY`] (-4) | capacity or an active callback | `Busy` |
//! | any other nonzero | failure | `Failed` |
//!
//! A compare-exchange that returns [`IO_OK`] reports `stored` as 0 or 1; any
//! other value is a failure.
//!
//! ## What the entry point guarantees
//!
//! The call is synchronous: the table, its context and the input are borrowed
//! for the call only, and nothing is retained after it returns. No panic
//! crosses the boundary. The result's status says what the guest saw:
//!
//! - [`TERMINAL_PUBLISHED`]: the terminal segment, the put word (when this
//!   writer was the oldest in progress), the descriptor, the epoch word and
//!   the next-writer record are published.
//! - [`TERMINAL_DECLINED`]: no callback that changes guest memory or arms a
//!   hand-off has succeeded. The caller may run the original work.
//! - [`TERMINAL_WAITING`]: the consumer's reference value does not prove the
//!   segment's ring span reusable yet. Nothing was changed; the caller may call
//!   again with the same input.
//! - [`TERMINAL_FAILED`]: a guest effect may have happened before the failure.
//!   This is final: the caller must not run the original work or call again
//!   for this terminal. A hand-off that was armed but not published must be
//!   cancelled by the host.
//!
//! The writers stop at the first failed callback: after it, no further
//! callback is made. The reference compare-exchanges count as possible effects
//! as soon as they are attempted, so a failed one is reported as
//! [`TERMINAL_FAILED`] even if the host stored nothing.
//!
//! Every entry point returns [`TERMINAL_DECLINED`] without calling the table
//! while the adapter core's master switch is off.
use crate::{
    main_terminal_job::{JobError, TerminalJob},
    material_finish::{OwnedMainFinish, SourceFinishWords, decode_auxiliary_records},
    ring_writer::{CasResult, IoError, RingHeader, TerminalIo, WriterError},
    v212_stream_terminal::{RingWatch, WatchIo},
};
use core::ffi::c_void;
use std::panic::{AssertUnwindSafe, catch_unwind};

/// Version of [`TerminalHost`]. Version 2 added `watch_ring`.
pub const TERMINAL_HOST_ABI: u32 = 2;
/// Version of [`MainTerminalInput`].
pub const MAIN_TERMINAL_INPUT_ABI: u32 = 1;

pub const IO_OK: i32 = 0;
pub const IO_BOUNDS: i32 = -1;
pub const IO_STALE: i32 = -3;
pub const IO_BUSY: i32 = -4;
pub const IO_FAILED: i32 = -6;

pub const TERMINAL_PUBLISHED: u32 = 0;
pub const TERMINAL_DECLINED: u32 = 1;
pub const TERMINAL_WAITING: u32 = 2;
pub const TERMINAL_FAILED: u32 = 3;

/// Diagnostic detail of a result ([`MainTerminalResult::error`]).
pub mod detail {
    pub const NONE: u32 = 0;
    pub const SWITCH_OFF: u32 = 1;
    pub const TABLE: u32 = 2;
    pub const INPUT: u32 = 3;
    pub const JOB_INPUT: u32 = 4;
    pub const JOB_FAILED: u32 = 5;
    pub const BUDGET: u32 = 6;
    pub const PANIC: u32 = 7;
    /// Writer errors: `WRITER + n` for `Input`, `Capacity`, `Reference`,
    /// `Fence`, `Reservation`, `Failed` (n = 0..5).
    pub const WRITER: u32 = 16;
    /// I/O errors: `IO + n` for `Stale`, `Bounds`, `Busy`, `Failed` (n = 0..3).
    pub const IO: u32 = 32;
}

pub type ReadWordFn =
    unsafe extern "C" fn(context: *mut c_void, address: u32, value: *mut u32) -> i32;
pub type ReadWordsFn =
    unsafe extern "C" fn(context: *mut c_void, address: u32, words: *mut u32, count: u32) -> i32;
pub type CopyBytesFn =
    unsafe extern "C" fn(context: *mut c_void, address: u32, bytes: *const u8, length: u32) -> i32;
pub type WriteWordFn = unsafe extern "C" fn(context: *mut c_void, address: u32, value: u32) -> i32;
pub type CompareExchangeFn = unsafe extern "C" fn(
    context: *mut c_void,
    address: u32,
    expected: u32,
    value: u32,
    observed: *mut u32,
    stored: *mut u32,
) -> i32;
pub type ArmRingFn =
    unsafe extern "C" fn(context: *mut c_void, header: *const RingHeader, cookie: *mut u64) -> i32;
pub type PublishRingFn = unsafe extern "C" fn(context: *mut c_void, cookie: u64) -> i32;
pub type WatchRingFn =
    unsafe extern "C" fn(context: *mut c_void, watch: *const RingWatch, cookie: *mut u64) -> i32;

/// The host's guest services. Words are host-order values of big-endian guest
/// words; `copy_bytes` takes guest-order bytes. `read_words` fills `count`
/// consecutive words (the fence table: 16). `publish_put` must use the host's
/// store that wakes the command consumer. `watch_ring` arms the runtime's ring
/// watch and returns its cookie; a host that cannot watch returns an error.
#[repr(C)]
#[derive(Clone, Copy)]
pub struct TerminalHost {
    pub abi_version: u32,
    pub struct_bytes: u32,
    pub context: *mut c_void,
    pub read_word: Option<ReadWordFn>,
    pub read_words: Option<ReadWordsFn>,
    pub copy_bytes: Option<CopyBytesFn>,
    pub write_word: Option<WriteWordFn>,
    pub compare_exchange: Option<CompareExchangeFn>,
    pub arm_ring: Option<ArmRingFn>,
    pub publish_ring: Option<PublishRingFn>,
    pub publish_put: Option<WriteWordFn>,
    pub watch_ring: Option<WatchRingFn>,
}

/// Why a table was refused.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum TableError {
    Version,
    Size,
    Callback,
}

/// [`TerminalIo`] over a host's callback table.
pub struct HostTerminalIo {
    context: *mut c_void,
    read_word: ReadWordFn,
    read_words: ReadWordsFn,
    copy_bytes: CopyBytesFn,
    write_word: WriteWordFn,
    compare_exchange: CompareExchangeFn,
    arm_ring: ArmRingFn,
    publish_ring: PublishRingFn,
    publish_put: WriteWordFn,
    watch_ring: WatchRingFn,
}

fn status(code: i32) -> Result<(), IoError> {
    match code {
        IO_OK => Ok(()),
        IO_BOUNDS => Err(IoError::Bounds),
        IO_STALE => Err(IoError::Stale),
        IO_BUSY => Err(IoError::Busy),
        _ => Err(IoError::Failed),
    }
}

impl HostTerminalIo {
    /// Accepts a table of version [`TERMINAL_HOST_ABI`], of exactly this
    /// build's size, with every callback present.
    ///
    /// # Safety
    ///
    /// Every callback must be safe to call with the table's context, and must
    /// not unwind, for as long as the returned value is used.
    pub unsafe fn new(host: &TerminalHost) -> Result<Self, TableError> {
        if host.abi_version != TERMINAL_HOST_ABI {
            return Err(TableError::Version);
        }
        if host.struct_bytes as usize != size_of::<TerminalHost>() {
            return Err(TableError::Size);
        }
        let (
            Some(read_word),
            Some(read_words),
            Some(copy_bytes),
            Some(write_word),
            Some(compare_exchange),
            Some(arm_ring),
            Some(publish_ring),
            Some(publish_put),
            Some(watch_ring),
        ) = (
            host.read_word,
            host.read_words,
            host.copy_bytes,
            host.write_word,
            host.compare_exchange,
            host.arm_ring,
            host.publish_ring,
            host.publish_put,
            host.watch_ring,
        )
        else {
            return Err(TableError::Callback);
        };
        Ok(Self {
            context: host.context,
            read_word,
            read_words,
            copy_bytes,
            write_word,
            compare_exchange,
            arm_ring,
            publish_ring,
            publish_put,
            watch_ring,
        })
    }
}

// SAFETY (every call below): `new`'s contract makes each callback callable
// with this context; every pointer passed is to a live local or borrowed
// slice of the stated length, valid for the duration of the call.
impl TerminalIo for HostTerminalIo {
    fn read_word(&mut self, address: u32) -> Result<u32, IoError> {
        let mut value = 0;
        status(unsafe { (self.read_word)(self.context, address, &mut value) })?;
        Ok(value)
    }
    fn read_fences(&mut self, address: u32) -> Result<[u32; 16], IoError> {
        let mut words = [0; 16];
        status(unsafe { (self.read_words)(self.context, address, words.as_mut_ptr(), 16) })?;
        Ok(words)
    }
    fn copy_bytes(&mut self, address: u32, bytes: &[u8]) -> Result<(), IoError> {
        let length = u32::try_from(bytes.len()).map_err(|_| IoError::Bounds)?;
        status(unsafe { (self.copy_bytes)(self.context, address, bytes.as_ptr(), length) })
    }
    fn write_word(&mut self, address: u32, value: u32) -> Result<(), IoError> {
        status(unsafe { (self.write_word)(self.context, address, value) })
    }
    fn compare_exchange(
        &mut self,
        address: u32,
        expected: u32,
        value: u32,
    ) -> Result<CasResult, IoError> {
        let (mut observed, mut stored) = (0, 0);
        status(unsafe {
            (self.compare_exchange)(
                self.context,
                address,
                expected,
                value,
                &mut observed,
                &mut stored,
            )
        })?;
        match stored {
            0 | 1 => Ok(CasResult {
                observed,
                stored: stored == 1,
            }),
            _ => Err(IoError::Failed),
        }
    }
    fn arm_ring(&mut self, header: RingHeader) -> Result<u64, IoError> {
        let mut cookie = 0;
        status(unsafe { (self.arm_ring)(self.context, &header, &mut cookie) })?;
        Ok(cookie)
    }
    fn publish_ring(&mut self, cookie: u64) -> Result<(), IoError> {
        status(unsafe { (self.publish_ring)(self.context, cookie) })
    }
    fn publish_put(&mut self, address: u32, value: u32) -> Result<(), IoError> {
        status(unsafe { (self.publish_put)(self.context, address, value) })
    }
}
impl WatchIo for HostTerminalIo {
    fn watch_ring(&mut self, watch: RingWatch) -> Result<u64, IoError> {
        let mut cookie = 0;
        // SAFETY: as for the calls above.
        status(unsafe { (self.watch_ring)(self.context, &watch, &mut cookie) })?;
        Ok(cookie)
    }
}

/// One Main terminal: the pass's 160-byte setup record as the job input names
/// it (decoded by [`OwnedMainFinish::decode`]), its finish words, and an
/// optional auxiliary table (big-endian 8-byte records; null for none).
/// `step_budget` bounds the job's steps in this call (1 to
/// [`STEP_BUDGET_LIMIT`]).
#[repr(C)]
#[derive(Clone, Copy)]
pub struct MainTerminalInput {
    pub abi_version: u32,
    pub struct_bytes: u32,
    pub source_user_address: u32,
    pub source_pass_address: u32,
    pub user_record: [u8; 160],
    pub reference_increment_address: u32,
    pub reference_exchange_address: u32,
    pub auxiliary_table_address: u32,
    pub auxiliary_table_count: u32,
    pub pass_flags: u32,
    pub step_budget: u32,
    pub auxiliary_records: *const u8,
    pub auxiliary_record_bytes: u32,
    pub auxiliary_record_count: u32,
}
/// Largest accepted [`MainTerminalInput::step_budget`].
pub const STEP_BUDGET_LIMIT: u32 = 4096;

/// The outcome of one call. `cursor`, `epoch` and `ring_cookie` are the
/// published next cursor, epoch word and hand-off cookie; `reference_value`
/// is valid when `has_reference` is 1.
#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct MainTerminalResult {
    pub status: u32,
    pub error: u32,
    pub cursor: u32,
    pub epoch: u32,
    pub reference_value: u32,
    pub has_reference: u32,
    pub ring_cookie: u64,
}
#[cfg(target_pointer_width = "64")]
const _: () = {
    assert!(size_of::<TerminalHost>() == 88);
    assert!(size_of::<MainTerminalInput>() == 216);
    assert!(size_of::<MainTerminalResult>() == 32);
    assert!(size_of::<RingHeader>() == 24);
};

fn declined(error: u32) -> MainTerminalResult {
    MainTerminalResult {
        status: TERMINAL_DECLINED,
        error,
        ..MainTerminalResult::default()
    }
}
fn writer_detail(error: WriterError) -> u32 {
    match error {
        WriterError::Input => detail::WRITER,
        WriterError::Capacity => detail::WRITER + 1,
        WriterError::Reference => detail::WRITER + 2,
        WriterError::Fence => detail::WRITER + 3,
        WriterError::Reservation => detail::WRITER + 4,
        WriterError::Failed => detail::WRITER + 5,
        WriterError::Io(io) => io_detail(io),
    }
}
pub(crate) fn io_detail(error: IoError) -> u32 {
    detail::IO
        + match error {
            IoError::Stale => 0,
            IoError::Bounds => 1,
            IoError::Busy => 2,
            IoError::Failed => 3,
        }
}
fn job_detail(error: JobError) -> u32 {
    match error {
        JobError::Input => detail::JOB_INPUT,
        JobError::Failed => detail::JOB_FAILED,
        JobError::Writer(w) => writer_detail(w),
        JobError::Io(io) => io_detail(io),
    }
}

/// Reads a versioned record whose first two words are its version and size.
///
/// # Safety
///
/// `pointer` is null or points to at least eight readable bytes, and to
/// `size_of::<T>()` readable bytes when those words say so.
pub(crate) unsafe fn versioned<T: Copy>(pointer: *const T, version: u32) -> Option<T> {
    if pointer.is_null() {
        return None;
    }
    // SAFETY: the caller guarantees the two leading words are readable.
    let head = unsafe { core::ptr::read_unaligned(pointer.cast::<[u32; 2]>()) };
    if head[0] != version || head[1] as usize != size_of::<T>() {
        return None;
    }
    // SAFETY: the record declares this build's full size.
    Some(unsafe { core::ptr::read_unaligned(pointer) })
}

fn finish(input: &MainTerminalInput) -> Option<OwnedMainFinish> {
    if input.step_budget == 0 || input.step_budget > STEP_BUDGET_LIMIT {
        return None;
    }
    let mut finish = OwnedMainFinish::decode(
        input.source_user_address,
        input.source_pass_address,
        &input.user_record,
        SourceFinishWords {
            reference_increment_address: input.reference_increment_address,
            reference_exchange_address: input.reference_exchange_address,
            auxiliary_table_address: input.auxiliary_table_address,
            auxiliary_table_count: input.auxiliary_table_count,
            pass_flags: input.pass_flags,
        },
    )
    .ok()?;
    if !input.auxiliary_records.is_null() {
        // SAFETY: the input contract makes `auxiliary_record_bytes` bytes
        // readable at a non-null `auxiliary_records` for this call.
        let bytes = unsafe {
            core::slice::from_raw_parts(
                input.auxiliary_records,
                input.auxiliary_record_bytes as usize,
            )
        };
        let records = decode_auxiliary_records(bytes, input.auxiliary_record_count).ok()?;
        finish.auxiliary_records = Some(records.into());
    }
    Some(finish)
}

/// Runs Main's terminal transport (its reference effects, then its ring
/// segment, hand-off and publication) through `host`. See the module
/// documentation for the statuses.
///
/// # Safety
///
/// `input` and `host` are null or point to records that begin with their
/// version and size words and are readable for the size they declare. The
/// host's callbacks must be safe to call with its context, and must not
/// unwind, for the duration of the call. A non-null `auxiliary_records` must
/// have `auxiliary_record_bytes` readable bytes.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn mag_render_adapter_main_terminal(
    input: *const MainTerminalInput,
    host: *const TerminalHost,
) -> MainTerminalResult {
    if !mag_render_adapter_core::runtime::enabled() {
        return declined(detail::SWITCH_OFF);
    }
    // SAFETY: forwarded from this function's contract.
    let Some(table) = (unsafe { versioned(host, TERMINAL_HOST_ABI) }) else {
        return declined(detail::TABLE);
    };
    // SAFETY: forwarded from this function's contract.
    let Ok(mut io) = (unsafe { HostTerminalIo::new(&table) }) else {
        return declined(detail::TABLE);
    };
    // SAFETY: forwarded from this function's contract.
    let Some(input) = (unsafe { versioned(input, MAIN_TERMINAL_INPUT_ABI) }) else {
        return declined(detail::INPUT);
    };
    let mut job: Option<TerminalJob> = None;
    let outcome = catch_unwind(AssertUnwindSafe(|| {
        let Some(finish) = finish(&input) else {
            return declined(detail::INPUT);
        };
        let job = match TerminalJob::prepare(finish) {
            Ok(prepared) => job.insert(prepared),
            Err(error) => return declined(job_detail(error)),
        };
        match job.drive(&mut io, input.step_budget as usize) {
            Ok(Some(done)) => MainTerminalResult {
                status: TERMINAL_PUBLISHED,
                error: detail::NONE,
                cursor: done.terminal().cursor(),
                epoch: done.terminal().epoch(),
                reference_value: done.reference_value().unwrap_or(0),
                has_reference: u32::from(done.reference_value().is_some()),
                ring_cookie: done.terminal().ring_cookie(),
            },
            Ok(None) if !job.effects_possible() => MainTerminalResult {
                status: TERMINAL_WAITING,
                ..MainTerminalResult::default()
            },
            Ok(None) => MainTerminalResult {
                status: TERMINAL_FAILED,
                error: detail::BUDGET,
                ..MainTerminalResult::default()
            },
            Err(error) if !job.effects_possible() => declined(job_detail(error)),
            Err(error) => MainTerminalResult {
                status: TERMINAL_FAILED,
                error: job_detail(error),
                ..MainTerminalResult::default()
            },
        }
    }));
    outcome.unwrap_or_else(|_| match job {
        None => declined(detail::PANIC),
        Some(_) => MainTerminalResult {
            status: TERMINAL_FAILED,
            error: detail::PANIC,
            ..MainTerminalResult::default()
        },
    })
}
