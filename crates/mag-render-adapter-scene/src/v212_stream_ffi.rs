//! The retail 2.12 stream terminal ([`crate::v212_stream_terminal`]) behind a
//! C ABI, over the same host table as Main's v1.0 terminal
//! ([`crate::terminal_io_ffi::TerminalHost`]).
//!
//! - [`mag_render_adapter_v212_root_input`] decodes and checks a run's user
//!   block, with no host and no guest access.
//! - [`mag_render_adapter_v212_stream_terminal`] plans and runs one owned
//!   run's stream and publication through a host table, synchronously.
//!
//! Both decline while the adapter core's master switch is off. Statuses are
//! the terminal statuses of [`crate::terminal_io_ffi`]:
//!
//! - [`TERMINAL_PUBLISHED`]: every effect completed. A ring watch the run armed
//!   now belongs to the command consumer.
//! - [`TERMINAL_DECLINED`]: no guest write and no watch; the caller may run the
//!   original work. `detail` says why.
//! - [`TERMINAL_WAITING`]: a check must be retried later; nothing was changed.
//!   `detail` is [`detail::WAIT_REFERENCE`], [`detail::WAIT_FENCE`] (then
//!   `completed` is the fence slot waited for) or [`detail::WAIT_DEPTH_GATE`]
//!   (then `completed` is the countdown read).
//! - [`TERMINAL_FAILED`]: an effect may have happened; final. `step` names the
//!   step that failed and `completed` the effects before it. The host must
//!   cancel a watch the run armed.
use crate::{
    terminal_io_ffi::{
        HostTerminalIo, TERMINAL_DECLINED, TERMINAL_FAILED, TERMINAL_HOST_ABI, TERMINAL_PUBLISHED,
        TERMINAL_WAITING, TerminalHost, io_detail, versioned,
    },
    v212_stream_terminal::{
        CounterAdd, Decline, DepthPair, DepthRecordUpdate, HandoffWatch, MainTail, Outcome,
        ReadyCountStore, Refusal, RootInput, RunKind, Step, StepError, StreamParameters,
        StreamTerminal, USER_BLOCK_BYTES, Wait,
    },
};
use std::panic::{AssertUnwindSafe, catch_unwind};

/// Version of [`V212StreamInput`]. Version 2 added Main's closing banks
/// ([`FLAG_MAIN_TAIL`], `main_tail`) and [`FLAG_DEPTH_PAIR_BY_WRITER`].
pub const V212_STREAM_INPUT_ABI: u32 = 2;
/// Version of [`V212RootInputView`].
pub const V212_ROOT_INPUT_ABI: u32 = 1;

/// Run kinds of [`V212StreamInput::kind`] and the decode entry.
pub const RUN_DEPTH: u32 = 0;
pub const RUN_OTHER: u32 = 1;
pub const RUN_SHADOW: u32 = 2;
pub const RUN_MAIN: u32 = 3;

/// [`V212StreamInput::flags`].
pub const FLAG_WATCH: u32 = 1;
pub const FLAG_JOB_CHAIN_WAKE: u32 = 2;
pub const FLAG_MAIN_COUNTERS: u32 = 4;
pub const FLAG_DEPTH_RECORD: u32 = 8;
/// Main: write its closing state with the banks in `main_tail`.
pub const FLAG_MAIN_TAIL: u32 = 16;
/// Depth: leave the final report pair to the native report writer
/// ([`DepthPair::ReportWriter`]).
pub const FLAG_DEPTH_PAIR_BY_WRITER: u32 = 32;
const FLAGS: u32 = FLAG_WATCH
    | FLAG_JOB_CHAIN_WAKE
    | FLAG_MAIN_COUNTERS
    | FLAG_DEPTH_RECORD
    | FLAG_MAIN_TAIL
    | FLAG_DEPTH_PAIR_BY_WRITER;

/// Result details. 1–3 and the I/O details (32 + n) are those of
/// [`crate::terminal_io_ffi::detail`].
pub mod detail {
    pub use crate::terminal_io_ffi::detail::{INPUT, IO, NONE, PANIC, SWITCH_OFF, TABLE};
    /// The host armed the watch with a zero cookie.
    pub const ZERO_COOKIE: u32 = 48;
    /// An atomic update lost every compare-exchange.
    pub const CONTENTION: u32 = 49;
    /// A compare-exchange stored over an unexpected value.
    pub const COMPARE_EXCHANGE: u32 = 50;
    /// Depth's gate countdown was no longer 0 at its re-arm; nothing stored.
    pub const GATE_CLOSED: u32 = 51;
    /// The consumer has not passed the ring bytes the stream would write.
    pub const WAIT_REFERENCE: u32 = 56;
    /// An earlier fence slot is not done.
    pub const WAIT_FENCE: u32 = 57;
    /// Depth's arrival gate is still closed.
    pub const WAIT_DEPTH_GATE: u32 = 58;
    /// Refusals: `REFUSAL + n`, n as listed in [`super::refusal_code`].
    pub const REFUSAL: u32 = 64;
}

/// One owned 2.12 run: its kind, its user block as the PPU wrote it, and the
/// parameters [`StreamParameters`] names. Optional parts are used only when
/// their flag is set: the ring watch (`max_flips`), the child-job wake (the
/// ready-count byte's address, and its value, at most 255), Main's two counter
/// additions (address, increment, twice; owned runs pass none), Depth's
/// record update (halfword, word) and Main's closing banks (IO offsets: the
/// restore bank, pass `+0x208` slot 7, then the nine end-of-Main banks,
/// slots 8 to 16). [`FLAG_DEPTH_PAIR_BY_WRITER`] has no field.
#[repr(C)]
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct V212StreamInput {
    pub abi_version: u32,
    pub struct_bytes: u32,
    pub kind: u32,
    pub flags: u32,
    pub user_block: [u8; USER_BLOCK_BYTES],
    pub chunk_limit: u32,
    pub wrap_threshold: u32,
    pub state_limit: u32,
    pub max_flips: u32,
    pub job_chain_wake: [u32; 2],
    pub main_counters: [u32; 4],
    pub depth_record_halfword: u32,
    pub depth_record_word: u32,
    pub main_tail: [u32; 10],
}

/// The outcome of one run. `next`, `epoch`, `put`, `wrapped` and
/// `ring_cookie` are what a published run wrote (the cookie is 0 without a
/// watch). `step` is the [`Step`] number of a failure or of a declined step,
/// 0 otherwise.
#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct V212StreamResult {
    pub status: u32,
    pub detail: u32,
    pub step: u32,
    pub completed: u32,
    pub next: u32,
    pub epoch: u32,
    pub put: u32,
    pub wrapped: u32,
    pub ring_cookie: u64,
}

/// A decoded root input. `refusal` is 0 when the block decoded, else the
/// result detail of the refusal; the other fields are then zero.
#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct V212RootInputView {
    pub abi_version: u32,
    pub struct_bytes: u32,
    pub kind: u32,
    pub refusal: u32,
    pub ring_start: u32,
    pub cursor: u32,
    pub ring_bytes: u32,
    pub put_address: u32,
    pub reference_address: u32,
    pub state_address: u32,
    pub epoch_address: u32,
    pub epoch: u32,
    pub address_base: u32,
    pub writer_slot: u32,
    pub fence_slot: u32,
    pub fence_table_address: u32,
    pub has_reports: u32,
    pub report_a: u32,
    pub report_b: u32,
    pub has_depth_record: u32,
    pub depth_record_address: u32,
}

#[cfg(target_pointer_width = "64")]
const _: () = {
    assert!(size_of::<V212StreamInput>() == 184);
    assert!(size_of::<V212StreamResult>() == 40);
    assert!(size_of::<V212RootInputView>() == 84);
};

fn kind(value: u32) -> Option<RunKind> {
    Some(match value {
        RUN_DEPTH => RunKind::Depth,
        RUN_OTHER => RunKind::Other,
        RUN_SHADOW => RunKind::Shadow,
        RUN_MAIN => RunKind::Main,
        _ => return None,
    })
}

/// The detail of a refusal: [`detail::REFUSAL`] plus its position in this
/// list: truncated, writer slot, epoch bits, null, alignment, overflow, cursor
/// outside the ring, offset range, fence slot, kind fields, chunk limit, wrap
/// threshold, ring too small, state limit, watch flips, (15, no longer used:
/// missing counters), unexpected counters, missing Depth record, unexpected
/// Depth record, own fence, closing bank, unexpected Main tail, unexpected
/// Depth pair.
pub fn refusal_code(refusal: Refusal) -> u32 {
    detail::REFUSAL
        + match refusal {
            Refusal::Truncated { .. } => 0,
            Refusal::WriterSlot(_) => 1,
            Refusal::EpochBits(_) => 2,
            Refusal::Null(_) => 3,
            Refusal::Alignment(_) => 4,
            Refusal::Overflow(_) => 5,
            Refusal::CursorOutsideRing => 6,
            Refusal::OffsetRange(_) => 7,
            Refusal::FenceSlot(_) => 8,
            Refusal::KindFields => 9,
            Refusal::ChunkLimit(_) => 10,
            Refusal::WrapThreshold(_) => 11,
            Refusal::RingTooSmall => 12,
            Refusal::StateLimit(_) => 13,
            Refusal::WatchFlips => 14,
            Refusal::UnexpectedCounters => 16,
            Refusal::MissingDepthRecord => 17,
            Refusal::UnexpectedDepthRecord => 18,
            Refusal::OwnFence { .. } => 19,
            Refusal::Bank { .. } => 20,
            Refusal::UnexpectedMainTail => 21,
            Refusal::UnexpectedDepthPair => 22,
        }
}

/// The number of a step in results: its position in [`Step`]'s declaration,
/// from 1.
pub fn step_code(step: Step) -> u32 {
    1 + match step {
        Step::ReadReference => 0,
        Step::ReadFences => 1,
        Step::WatchRing => 2,
        Step::DepthRecordHalfword => 3,
        Step::DepthRecordWord => 4,
        Step::OpeningChunk => 5,
        Step::WrapPut => 6,
        Step::TerminalChunk => 7,
        Step::FirstCounter => 8,
        Step::SecondCounter => 9,
        Step::FinalPut => 10,
        Step::FenceSlot => 11,
        Step::JobChainWake => 12,
        Step::Epoch => 13,
        Step::WriterState => 14,
        Step::ReadDepthGate => 15,
        Step::BodyChunk => 16,
    }
}

fn step_error(error: StepError) -> u32 {
    match error {
        StepError::Io(io) => io_detail(io),
        StepError::ZeroCookie => detail::ZERO_COOKIE,
        StepError::Contention => detail::CONTENTION,
        StepError::CompareExchange => detail::COMPARE_EXCHANGE,
        StepError::GateClosed => detail::GATE_CLOSED,
    }
}

fn result(status: u32, detail: u32) -> V212StreamResult {
    V212StreamResult {
        status,
        detail,
        ..V212StreamResult::default()
    }
}

fn parameters(input: &V212StreamInput) -> Option<StreamParameters> {
    let flags = input.flags;
    if flags & !FLAGS != 0 {
        return None;
    }
    let set = |flag: u32| flags & flag != 0;
    let [a, ai, b, bi] = input.main_counters;
    Some(StreamParameters {
        chunk_limit: input.chunk_limit,
        wrap_threshold: input.wrap_threshold,
        state_limit: input.state_limit,
        handoff: set(FLAG_WATCH).then_some(HandoffWatch {
            max_flips: input.max_flips,
        }),
        job_chain_wake: if set(FLAG_JOB_CHAIN_WAKE) {
            Some(ReadyCountStore {
                address: input.job_chain_wake[0],
                value: u8::try_from(input.job_chain_wake[1]).ok()?,
            })
        } else {
            None
        },
        main_counters: set(FLAG_MAIN_COUNTERS).then_some([
            CounterAdd {
                address: a,
                increment: ai,
            },
            CounterAdd {
                address: b,
                increment: bi,
            },
        ]),
        depth_record: if set(FLAG_DEPTH_RECORD) {
            Some(DepthRecordUpdate {
                halfword_at_4: u16::try_from(input.depth_record_halfword).ok()?,
                word_at_8: input.depth_record_word,
            })
        } else {
            None
        },
        main_tail: set(FLAG_MAIN_TAIL).then(|| MainTail {
            restore: input.main_tail[0],
            end_of_main: core::array::from_fn(|i| input.main_tail[1 + i]),
        }),
        depth_pair: if set(FLAG_DEPTH_PAIR_BY_WRITER) {
            DepthPair::ReportWriter
        } else {
            DepthPair::Stream
        },
    })
}

fn outcome(outcome: Outcome) -> V212StreamResult {
    match outcome {
        Outcome::Published(p) => V212StreamResult {
            status: TERMINAL_PUBLISHED,
            detail: detail::NONE,
            step: 0,
            completed: 0,
            next: p.next,
            epoch: p.epoch,
            put: p.put,
            wrapped: u32::from(p.wrapped),
            ring_cookie: p.ring_cookie,
        },
        Outcome::Waiting(waiting) => match waiting.reason {
            Wait::Reference { .. } => result(TERMINAL_WAITING, detail::WAIT_REFERENCE),
            Wait::Fence { slot, .. } => V212StreamResult {
                completed: u32::from(slot),
                ..result(TERMINAL_WAITING, detail::WAIT_FENCE)
            },
            Wait::DepthGate { observed } => V212StreamResult {
                completed: u32::from(observed),
                ..result(TERMINAL_WAITING, detail::WAIT_DEPTH_GATE)
            },
        },
        Outcome::Declined(Decline::Refused(refusal)) => {
            result(TERMINAL_DECLINED, refusal_code(refusal))
        }
        Outcome::Declined(Decline::Step { step, error }) => V212StreamResult {
            step: step_code(step),
            ..result(TERMINAL_DECLINED, step_error(error))
        },
        Outcome::Failed(failure) => V212StreamResult {
            step: step_code(failure.step),
            completed: failure.completed as u32,
            ..result(TERMINAL_FAILED, step_error(failure.error))
        },
    }
}

/// Plans and runs one owned 2.12 run through `host`. See the module
/// documentation for the statuses.
///
/// # Safety
///
/// `input` and `host` are null or point to records that begin with their
/// version and size words and are readable for the size they declare. The
/// host's callbacks must be safe to call with its context, and must not
/// unwind, for the duration of the call.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn mag_render_adapter_v212_stream_terminal(
    input: *const V212StreamInput,
    host: *const TerminalHost,
) -> V212StreamResult {
    if !mag_render_adapter_core::runtime::enabled() {
        return result(TERMINAL_DECLINED, detail::SWITCH_OFF);
    }
    // SAFETY: forwarded from this function's contract.
    let Some(table) = (unsafe { versioned(host, TERMINAL_HOST_ABI) }) else {
        return result(TERMINAL_DECLINED, detail::TABLE);
    };
    // SAFETY: forwarded from this function's contract.
    let Ok(mut io) = (unsafe { HostTerminalIo::new(&table) }) else {
        return result(TERMINAL_DECLINED, detail::TABLE);
    };
    // SAFETY: forwarded from this function's contract.
    let Some(input) = (unsafe { versioned(input, V212_STREAM_INPUT_ABI) }) else {
        return result(TERMINAL_DECLINED, detail::INPUT);
    };
    let (Some(kind), Some(parameters)) = (kind(input.kind), parameters(&input)) else {
        return result(TERMINAL_DECLINED, detail::INPUT);
    };
    let mut started = false;
    catch_unwind(AssertUnwindSafe(|| {
        let terminal = RootInput::decode_user_block(kind, &input.user_block)
            .and_then(|root| StreamTerminal::prepare(root, parameters));
        match terminal {
            Ok(terminal) => {
                started = true;
                outcome(terminal.run(&mut io))
            }
            Err(refusal) => result(TERMINAL_DECLINED, refusal_code(refusal)),
        }
    }))
    .unwrap_or_else(|_| {
        result(
            if started {
                TERMINAL_FAILED
            } else {
                TERMINAL_DECLINED
            },
            detail::PANIC,
        )
    })
}

/// Decodes and checks a run's user block (`bytes` of it at `block`) into
/// `out`. Returns 0 when it decoded, else the refusal's detail (also in
/// `out.refusal`, with the other fields zero); [`detail::SWITCH_OFF`] while
/// the master switch is off and [`detail::INPUT`] for a bad kind or pointer,
/// leaving `out` untouched then.
///
/// # Safety
///
/// `block` is null or has `bytes` readable bytes; `out` is null or points to a
/// writable [`V212RootInputView`].
#[unsafe(no_mangle)]
pub unsafe extern "C" fn mag_render_adapter_v212_root_input(
    run: u32,
    block: *const u8,
    bytes: u32,
    out: *mut V212RootInputView,
) -> u32 {
    if !mag_render_adapter_core::runtime::enabled() {
        return detail::SWITCH_OFF;
    }
    let Some(kind) = kind(run) else {
        return detail::INPUT;
    };
    if block.is_null() || out.is_null() {
        return detail::INPUT;
    }
    // SAFETY: the caller makes `bytes` bytes readable at a non-null `block`.
    let block = unsafe { core::slice::from_raw_parts(block, bytes as usize) };
    let mut view = V212RootInputView {
        abi_version: V212_ROOT_INPUT_ABI,
        struct_bytes: size_of::<V212RootInputView>() as u32,
        kind: run,
        ..V212RootInputView::default()
    };
    match RootInput::decode_user_block(kind, block) {
        Ok(root) => {
            view.ring_start = root.ring_start;
            view.cursor = root.cursor;
            view.ring_bytes = root.ring_bytes;
            view.put_address = root.put_address;
            view.reference_address = root.reference_address;
            view.state_address = root.state_address;
            view.epoch_address = root.epoch_address;
            view.epoch = root.epoch;
            view.address_base = root.address_base;
            view.writer_slot = u32::from(root.writer_slot);
            view.fence_slot = u32::from(root.fence_slot);
            view.fence_table_address = root.fence_table_address;
            if let Some(pair) = root.reports {
                view.has_reports = 1;
                view.report_a = u32::from(pair.a);
                view.report_b = u32::from(pair.b);
            }
            if let Some(address) = root.depth_record_address {
                view.has_depth_record = 1;
                view.depth_record_address = address;
            }
        }
        Err(refusal) => view.refusal = refusal_code(refusal),
    }
    // SAFETY: the caller makes a non-null `out` writable.
    unsafe { out.write(view) };
    view.refusal
}
