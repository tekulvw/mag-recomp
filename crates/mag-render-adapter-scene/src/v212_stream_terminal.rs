//! The command stream a retail 2.12 material flush run leaves behind when the
//! frontend draws its pass instead.
//!
//! The contract is the one in `docs/render-frontend/behavior/material-flush-job-v212.md`
//! ("The interface on 2.12", "What a skipped run must still produce"). It is
//! not the v1.0 contract that [`crate::ring_writer`] models: a 2.12 run writes
//! one contiguous stream from its cursor, as writer slot 0 with progress
//! semaphore `0x480`. It writes no segment descriptor and no continuation jump,
//! and publishes once, at the end, behind its fence slot.
//!
//! ## The stream
//!
//! An owned run writes the shortest stream that meets the contract, in 128-byte
//! chunks:
//!
//! 1. the *opening chunk* at the cursor: the opening progress marker and, for
//!    Main, the final report pair (`GET_REPORT` type 1 at `16 × B`, then at
//!    `16 × A`). The rest of the chunk is zero.
//! 2. When fewer than the wrap threshold's bytes are left before the ring end
//!    after the opening chunk, that chunk also ends with a wrap marker and a
//!    jump to the ring start. The put is published after the wrap marker, and
//!    the stream continues at the ring start with the next generation.
//! 3. the 128-byte *terminal chunk*: a no-operation (method `0x100`, value 0),
//!    for Depth the final report pair, then the closing progress marker. The
//!    rest is zero.
//!
//! A progress marker is the semaphore offset `0x480`, then a release whose
//! value is the offset of the release word itself with the generation in bits
//! 30–31. Every release carries the generation in force when it is written: the
//! wrap marker carries the old one.
//!
//! The specification places Main's report pair a few hundred bytes before its
//! terminal chunk, after the run's draws. The owned stream has no draws, so the
//! pair follows the opening marker directly. The ring hand-off, when used,
//! watches the opening marker, so the native packet is drawn before both
//! report pairs, as the original's draws come before them.
//!
//! ## The ring hand-off: a watch, not an arm
//!
//! A 2.12 run's cursor can follow other writers' commands, so it is in general
//! not the next position of the writer-state record. The runtime's
//! source-owned ring arm admits a header only at that position, and it checks
//! the four state words again when it publishes. It cannot name a 2.12 cursor.
//! The writer therefore uses the runtime's ring *watch* ([`WatchIo`]):
//!
//! - nothing is read when it is armed, and it has no publish step;
//! - it is armed before the first guest write, so before any put can expose
//!   the header;
//! - when the command consumer reaches the opening marker, the watch compares
//!   all four of its words (the header, the argument and, through the tail
//!   words, the release method and the release value with its generation) and
//!   reports once, before the marker is decoded. Only a report that the words
//!   arrived may commit native work into the reserved position; every other
//!   report (a mismatch, a jump past the header, a consumer resynchronisation,
//!   expiry after [`HandoffWatch::max_flips`] flips, or a new VM) declines it;
//! - the consumer never waits for a watch.
//!
//! Every progress marker begins with the same two words, so the release words
//! are what tie the watch to this stream: a stale marker from an earlier lap
//! at the same address carries another generation.
//!
//! ## Order
//!
//! Every check happens before the first guest write or hand-off arm:
//!
//! - the input and the parameters ([`StreamTerminal::prepare`]);
//! - the consumer reference, read once ([`Wait::Reference`]);
//! - the fence table: every earlier slot must read done ([`Wait::Fence`]), and
//!   the run's own slot must hold its start offset marked in progress;
//! - Depth only: its arrival gate must be open, the countdown (the big-endian
//!   halfword at `+4` of the record its input names) reading 0
//!   ([`Wait::DepthGate`]).
//!
//! Then, in order ([`StreamTerminal::effects`]):
//!
//! 1. arm the ring watch at the opening marker (when asked for);
//! 2. Depth only: re-arm its gate, the countdown at `+4` back to the bias,
//!    then the arrivals word at `+8`;
//! 3. the opening chunk;
//! 4. after a wrap: the put after the wrap marker;
//! 5. the terminal chunk;
//! 6. Main only: its two counter additions, when the caller names them;
//! 7. the final put: the closing marker's offset + 16;
//! 8. the run's fence slot: the final put marked done (`| 2`);
//! 9. the child-job wake, when the caller names one: one SPURS ready-count
//!    byte;
//! 10. the epoch word: the generation the next stream starts with;
//! 11. the 16-byte writer-state record: next, next + limit, next, `0xFFFFFFFF`,
//!     where next is the address just after the terminal chunk.
//!
//! A failure after the first effect is final: nothing is replayed, and the
//! result names the step that failed and how many effects completed. A watch
//! that was armed by a run that did not publish must be cancelled by the host
//! (the watch may still report while it is cancelled; its consumer must then
//! decline the position).
//!
//! ## What is an input
//!
//! Values the specification gives only as recorded observations come in as
//! [`StreamParameters`], never as built-in constants: the chunk limit, the
//! wrap threshold, the writer-state limit, the job-chain wake, Main's counters
//! and Depth's record values. [`recorded`] holds the values the specification
//! records, for a caller that chooses them.
//!
//! The consumer-reference check is this writer's own guard, not part of the
//! specification: it never overwrites ring bytes the consumer has not yet
//! passed (the same reuse rule as [`crate::ring_writer::reusable`]).
//!
//! The atomic updates go through [`TerminalIo`]'s word compare-exchange,
//! retried up to [`ATOMIC_ATTEMPTS`] times. The original updates Depth's
//! halfword at `+4` and word at `+8` in one line-atomic store; here they are
//! two word updates in that order, because the transport has no 16-byte
//! atomic. That is safe only with the gate open: then nothing else writes the
//! record until it comes round again, two updates later. The countdown update
//! itself also refuses to store over a non-zero countdown
//! ([`StepError::GateClosed`]).
//!
//! ## Main's reference effects
//!
//! The original Main adds 1 to the renderer's RSX reference counter, adds
//! 1,000 to the word holding the last Main reference, and writes a *set
//! reference* command with the counter + 1 just before its final report pair.
//! The three belong together: the increment reserves the value the command
//! carries. This writer emits no *set reference* command, so an owned Main
//! passes no counters and reproduces none of the three, which is consistent
//! with every reader found (`docs/render-frontend/behavior/material-flush-job-v212.md`,
//! "Readers of the other effects").
//! The counter additions stay an option for a later writer that also emits
//! the command.
//!
//! ## The child-job wake
//!
//! The wake stores the ready count of the workload that runs the children: one
//! byte of the SPURS instance's per-workload ready counts. It is a
//! compare-exchange on the containing word that keeps the other three bytes,
//! which are other workloads' counts. An owned run enqueues no children and
//! passes no wake.
//!
//! Nothing here runs unless a host calls it.
use crate::ring_writer::{IoError, POSITION, TerminalIo, advance_epoch, reusable};

/// Bytes of the user block this writer decodes (fields up to `+0x4F`).
pub const USER_BLOCK_BYTES: usize = 0x50;
/// Bytes of each chunk the owned stream writes.
pub const CHUNK: u32 = 128;
/// Entries of the fence table the transport reads ([`TerminalIo::read_fences`]).
pub const FENCE_ENTRIES: u16 = 16;
/// Compare-exchange attempts for one atomic update before it is reported as
/// contention.
pub const ATOMIC_ATTEMPTS: usize = 64;

const CHUNK_WORDS: usize = (CHUNK / 4) as usize;
/// Progress semaphore offset of writer slot 0, the only slot 2.12 uses.
const PROGRESS_SEMAPHORE: u32 = 0x480;
const SEMAPHORE_OFFSET: u32 = 0x0004_1d6c;
const TEXTURE_READ_RELEASE: u32 = 0x0004_1d74;
const NO_OPERATION: u32 = 0x0004_0100;
const GET_REPORT: u32 = 0x0004_1800;
const REPORT_TYPE_ZPASS: u32 = 1 << 24;
const JUMP: u32 = 0x2000_0000;
const JUMP_OFFSET: u32 = 0x1fff_ffff;
const IN_PROGRESS: u32 = 1;
const DONE: u32 = 2;

/// The values the 2.12 specification records. They are observations, so a
/// caller passes them explicitly in [`StreamParameters`].
pub mod recorded {
    use super::{CounterAdd, DepthRecordUpdate, ReadyCountStore};
    /// Largest chunk a run writes (8 KiB).
    pub const CHUNK_LIMIT: u32 = 8192;
    /// Bytes left before the ring end below which a chunk wraps (8 KiB + 128).
    pub const WRAP_THRESHOLD: u32 = 8320;
    /// The writer-state record's limit above its next position (8 KiB − 20).
    pub const STATE_LIMIT: u32 = 0x1fec;
    /// The child-job wake: the SPURS ready count of the `RendererRing`
    /// workload (10), the byte at `+0xA` of the SPURS instance.
    pub const JOB_CHAIN_WAKE: ReadyCountStore = ReadyCountStore {
        address: 0x1578_010a,
        value: 5,
    };
    /// Main's two end-of-run counter additions, in order: the renderer's RSX
    /// reference counter, and the word holding the last Main reference.
    /// Owned runs pass none: they go with a *set reference* command this
    /// writer does not emit (module documentation, "Main's reference
    /// effects").
    pub const MAIN_COUNTERS: [CounterAdd; 2] = [
        CounterAdd {
            address: 0x0178_8648,
            increment: 1,
        },
        CounterAdd {
            address: 0x0162_42bc,
            increment: 1000,
        },
    ];
    /// Depth's re-arm of the gate its input names at user `+0x48`: the
    /// countdown back to the bias, no arrivals.
    pub const DEPTH_RECORD: DepthRecordUpdate = DepthRecordUpdate {
        halfword_at_4: 0xffff,
        word_at_8: 0,
    };
}

/// The runtime's ring watch at one header (`cellGcm_native_handoff_ring_watch`):
/// the ring it lies in, the writer-state record it belongs to (reported back,
/// never read), the header's address and the four words expected there. A
/// tail word is compared under its mask; a zero mask ignores it. The watch
/// expires after `max_flips` consumer flips.
#[repr(C)]
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct RingWatch {
    pub writer_state_address: u32,
    pub ring_begin: u32,
    pub ring_bytes: u32,
    pub header_address: u32,
    pub header: u32,
    pub argument: u32,
    pub tail: [u32; 2],
    pub tail_mask: [u32; 2],
    pub max_flips: u32,
}

/// [`TerminalIo`] with the runtime's ring watch. `watch_ring` returns the
/// watch's nonzero cookie. Implementations call the host's real watch, never
/// a fabricated token, and must cancel a watch whose run did not publish.
pub trait WatchIo: TerminalIo {
    fn watch_ring(&mut self, watch: RingWatch) -> Result<u64, IoError>;
}

/// The ring hand-off of an owned run: a watch at its opening marker.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct HandoffWatch {
    /// Consumer flips after which the watch expires unreached (1 or more).
    pub max_flips: u32,
}

/// Which material flush run a root input belongs to.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum RunKind {
    Depth,
    Other,
    Shadow,
    Main,
}
impl RunKind {
    /// Where the user block starts in the run's job command: after ten 8-byte
    /// job manager commands for Main and Shadow, after twelve for Depth and
    /// Other.
    pub fn user_block_offset(self) -> usize {
        match self {
            Self::Main | Self::Shadow => 80,
            Self::Depth | Self::Other => 96,
        }
    }
    /// Whether the run writes the final report pair.
    pub fn reports(self) -> bool {
        matches!(self, Self::Depth | Self::Main)
    }
}

/// The two report indices: the last report goes to `16 × a`, the one before
/// it to `16 × b`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ReportPair {
    pub a: u16,
    pub b: u16,
}

/// A run's root input, decoded from its user block. Ring positions are guest
/// addresses; ring offsets are guest addresses minus `address_base`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct RootInput {
    pub kind: RunKind,
    pub ring_start: u32,
    pub cursor: u32,
    pub ring_bytes: u32,
    pub put_address: u32,
    pub reference_address: u32,
    pub state_address: u32,
    pub epoch_address: u32,
    /// The ring generation in bits 30–31.
    pub epoch: u32,
    pub address_base: u32,
    pub writer_slot: u16,
    pub fence_slot: u16,
    pub fence_table_address: u32,
    /// Depth and Main only.
    pub reports: Option<ReportPair>,
    /// Depth only: the 16-byte arrival gate Depth re-arms first.
    pub depth_record_address: Option<u32>,
}

/// A field a refusal names.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Field {
    RingStart,
    Cursor,
    RingBytes,
    Put,
    Reference,
    State,
    Epoch,
    AddressBase,
    FenceTable,
    DepthRecord,
    JobChainWake,
    Counter(u8),
}

/// Why a run is declined before any guest effect.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Refusal {
    /// The bytes do not hold a whole user block.
    Truncated { needed: usize, available: usize },
    /// Only writer slot 0 is specified for 2.12.
    WriterSlot(u16),
    /// The epoch has bits outside 30–31.
    EpochBits(u32),
    /// An address or size is zero.
    Null(Field),
    /// An address or size is not aligned as the stream needs.
    Alignment(Field),
    /// A range runs past the end of the guest address space.
    Overflow(Field),
    /// The cursor is outside the ring, or leaves no room for one chunk.
    CursorOutsideRing,
    /// A ring address lies below the address base, or its offset does not fit
    /// a release (30 bits) or, for the ring start, a jump (29 bits).
    OffsetRange(Field),
    /// The fence slot is beyond the entries the transport reads.
    FenceSlot(u16),
    /// The report pair or the Depth record address does not match the run
    /// kind (Depth and Main have reports; only Depth has the record).
    KindFields,
    /// The chunk limit is below one chunk or not a multiple of 128 bytes.
    ChunkLimit(u32),
    /// The wrap threshold leaves no room for the terminal chunk.
    WrapThreshold(u32),
    /// The ring cannot hold the wrap threshold and two chunks.
    RingTooSmall,
    /// The writer-state record's limit overflows.
    StateLimit(u32),
    /// A ring watch must expire after at least one flip.
    WatchFlips,
    /// Only Main adds to counters.
    UnexpectedCounters,
    /// Depth needs its record update as an input.
    MissingDepthRecord,
    /// Only Depth updates a record.
    UnexpectedDepthRecord,
    /// The run's own fence slot does not hold its start offset marked in
    /// progress. What the stream must do then is not specified.
    OwnFence { expected: u32, observed: u32 },
}

/// A word store at a fixed guest address.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct WordStore {
    pub address: u32,
    pub value: u32,
}
/// An atomic store of one byte: the rest of its word is kept.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ReadyCountStore {
    /// The byte's guest address (any alignment).
    pub address: u32,
    pub value: u8,
}
/// An atomic addition to a guest word (wrapping).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct CounterAdd {
    pub address: u32,
    pub increment: u32,
}
/// Depth's update of its record: the big-endian halfword at `+4` and the word
/// at `+8`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct DepthRecordUpdate {
    pub halfword_at_4: u16,
    pub word_at_8: u32,
}

/// What the specification does not fix, given by the caller.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct StreamParameters {
    /// Largest chunk; the owned stream's 128-byte chunks must fit it.
    pub chunk_limit: u32,
    /// Bytes that must remain before the ring end after a chunk, or it wraps.
    pub wrap_threshold: u32,
    /// The writer-state record's limit above its next position.
    pub state_limit: u32,
    /// Watch the opening marker with the ring hand-off, or `None`.
    pub handoff: Option<HandoffWatch>,
    /// The child-job wake, or `None` (an owned run enqueues no children).
    pub job_chain_wake: Option<ReadyCountStore>,
    /// Main's counter additions, in order, or `None` (an owned Main: see
    /// "Main's reference effects"). Refused for the other runs.
    pub main_counters: Option<[CounterAdd; 2]>,
    /// Depth's record update. Required for Depth, refused for the other runs.
    pub depth_record: Option<DepthRecordUpdate>,
}

/// A step of the run, named in waits, declines and failures.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Step {
    ReadReference,
    ReadFences,
    WatchRing,
    DepthRecordHalfword,
    DepthRecordWord,
    OpeningChunk,
    WrapPut,
    TerminalChunk,
    FirstCounter,
    SecondCounter,
    FinalPut,
    FenceSlot,
    JobChainWake,
    Epoch,
    WriterState,
    /// Depth only: the read of its gate's countdown, a check.
    ReadDepthGate,
}

/// One guest effect, in the order the run applies them.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Effect {
    WatchRing(RingWatch),
    /// Atomically replace the big-endian halfword at `address` (the high half
    /// of the word there), only while it reads 0.
    DepthRecordHalfword {
        address: u32,
        value: u16,
    },
    DepthRecordWord(WordStore),
    OpeningChunk {
        address: u32,
        words: [u32; CHUNK_WORDS],
    },
    WrapPut(WordStore),
    TerminalChunk {
        address: u32,
        words: [u32; CHUNK_WORDS],
    },
    Counter {
        index: u8,
        add: CounterAdd,
    },
    FinalPut(WordStore),
    FenceSlot(WordStore),
    JobChainWake(ReadyCountStore),
    Epoch(WordStore),
    WriterState {
        address: u32,
        words: [u32; 4],
    },
}
impl Effect {
    pub fn step(&self) -> Step {
        match self {
            Self::WatchRing(_) => Step::WatchRing,
            Self::DepthRecordHalfword { .. } => Step::DepthRecordHalfword,
            Self::DepthRecordWord(_) => Step::DepthRecordWord,
            Self::OpeningChunk { .. } => Step::OpeningChunk,
            Self::WrapPut(_) => Step::WrapPut,
            Self::TerminalChunk { .. } => Step::TerminalChunk,
            Self::Counter { index: 0, .. } => Step::FirstCounter,
            Self::Counter { .. } => Step::SecondCounter,
            Self::FinalPut(_) => Step::FinalPut,
            Self::FenceSlot(_) => Step::FenceSlot,
            Self::JobChainWake(_) => Step::JobChainWake,
            Self::Epoch(_) => Step::Epoch,
            Self::WriterState { .. } => Step::WriterState,
        }
    }
}

/// Why a step did not complete.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum StepError {
    Io(IoError),
    /// The host armed the watch with a zero cookie.
    ZeroCookie,
    /// An atomic update lost [`ATOMIC_ATTEMPTS`] compare-exchanges in a row.
    Contention,
    /// A compare-exchange reported a store with an unexpected old value.
    CompareExchange,
    /// Depth's gate countdown was no longer 0 when it was re-armed; nothing
    /// was stored.
    GateClosed,
}
impl From<IoError> for StepError {
    fn from(error: IoError) -> Self {
        Self::Io(error)
    }
}

/// What a waiting run waits for.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Wait {
    /// The consumer has not yet passed the ring bytes the stream would write.
    Reference { observed: u32 },
    /// An earlier fence slot is not done.
    Fence { slot: u16, observed: u32 },
    /// Depth's arrival gate is still closed: its countdown is not 0.
    DepthGate { observed: u16 },
}

/// A run that changed nothing and can be run again later.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Waiting {
    pub terminal: StreamTerminal,
    pub reason: Wait,
}

/// Why a run changed nothing and will not run. The caller may run the
/// original work.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Decline {
    Refused(Refusal),
    /// A check's read, or the watch's arm, failed.
    Step {
        step: Step,
        error: StepError,
    },
}

/// A failure after a possible guest effect. Final: the caller must not run the
/// original work or this run again. `completed` effects completed before
/// `step` failed; an armed watch must be cancelled by the host.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Failure {
    pub step: Step,
    pub completed: usize,
    pub error: StepError,
}

/// What a completed run published.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Published {
    /// Guest address just after the terminal chunk.
    pub next: u32,
    /// The published epoch word.
    pub epoch: u32,
    /// The final put offset.
    pub put: u32,
    /// Whether the stream wrapped to the ring start.
    pub wrapped: bool,
    /// The ring watch's cookie, 0 without a hand-off.
    pub ring_cookie: u64,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Outcome {
    Published(Published),
    Waiting(Waiting),
    Declined(Decline),
    Failed(Failure),
}

fn be32(bytes: &[u8], at: usize) -> u32 {
    u32::from_be_bytes([bytes[at], bytes[at + 1], bytes[at + 2], bytes[at + 3]])
}
fn be16(bytes: &[u8], at: usize) -> u16 {
    u16::from_be_bytes([bytes[at], bytes[at + 1]])
}
fn word_address(address: u32, field: Field) -> Result<(), Refusal> {
    if address == 0 {
        Err(Refusal::Null(field))
    } else if !address.is_multiple_of(4) {
        Err(Refusal::Alignment(field))
    } else {
        Ok(())
    }
}
fn span(address: u32, bytes: u32, field: Field) -> Result<(), Refusal> {
    address
        .checked_add(bytes)
        .map(|_| ())
        .ok_or(Refusal::Overflow(field))
}

impl RootInput {
    /// Decodes the user block from a run's job command, where it starts at
    /// [`RunKind::user_block_offset`].
    pub fn decode_command(kind: RunKind, command: &[u8]) -> Result<Self, Refusal> {
        let offset = kind.user_block_offset();
        let needed = offset + USER_BLOCK_BYTES;
        if command.len() < needed {
            return Err(Refusal::Truncated {
                needed,
                available: command.len(),
            });
        }
        Self::decode_user_block(kind, &command[offset..])
    }

    /// Decodes and validates a user block (big-endian). Fields this writer
    /// does not use (`+0x2C`, `+0x40`, `+0x44`, report indices outside Depth
    /// and Main, `+0x48` outside Depth) are ignored.
    pub fn decode_user_block(kind: RunKind, block: &[u8]) -> Result<Self, Refusal> {
        if block.len() < USER_BLOCK_BYTES {
            return Err(Refusal::Truncated {
                needed: USER_BLOCK_BYTES,
                available: block.len(),
            });
        }
        let input = Self {
            kind,
            ring_start: be32(block, 0x00),
            cursor: be32(block, 0x04),
            ring_bytes: be32(block, 0x08),
            put_address: be32(block, 0x0c),
            reference_address: be32(block, 0x10),
            state_address: be32(block, 0x14),
            epoch_address: be32(block, 0x18),
            epoch: be32(block, 0x1c),
            address_base: be32(block, 0x20),
            writer_slot: be16(block, 0x24),
            fence_slot: be16(block, 0x26),
            fence_table_address: be32(block, 0x28),
            reports: kind.reports().then(|| ReportPair {
                a: be16(block, 0x30),
                b: be16(block, 0x4c),
            }),
            depth_record_address: (kind == RunKind::Depth).then(|| be32(block, 0x48)),
        };
        input.validate()?;
        Ok(input)
    }

    /// The ring end address (checked by [`Self::validate`]).
    pub fn ring_end(&self) -> u32 {
        self.ring_start.wrapping_add(self.ring_bytes)
    }
    /// The ring offset of a guest address (checked by [`Self::validate`] for
    /// addresses within the ring).
    pub fn offset(&self, address: u32) -> u32 {
        address.wrapping_sub(self.address_base)
    }

    /// Checks everything about the input alone that the stream relies on.
    pub fn validate(&self) -> Result<(), Refusal> {
        if self.writer_slot != 0 {
            return Err(Refusal::WriterSlot(self.writer_slot));
        }
        if self.epoch & POSITION != 0 {
            return Err(Refusal::EpochBits(self.epoch));
        }
        if self.fence_slot >= FENCE_ENTRIES {
            return Err(Refusal::FenceSlot(self.fence_slot));
        }
        if self.reports.is_some() != self.kind.reports()
            || self.depth_record_address.is_some() != (self.kind == RunKind::Depth)
        {
            return Err(Refusal::KindFields);
        }
        for (address, field) in [
            (self.put_address, Field::Put),
            (self.reference_address, Field::Reference),
            (self.state_address, Field::State),
            (self.epoch_address, Field::Epoch),
            (self.fence_table_address, Field::FenceTable),
        ] {
            word_address(address, field)?;
        }
        span(self.state_address, 16, Field::State)?;
        span(
            self.fence_table_address,
            u32::from(FENCE_ENTRIES) * 4,
            Field::FenceTable,
        )?;
        if let Some(address) = self.depth_record_address {
            word_address(address, Field::DepthRecord)?;
            span(address, 16, Field::DepthRecord)?;
        }
        for (value, field) in [
            (self.ring_start, Field::RingStart),
            (self.ring_bytes, Field::RingBytes),
        ] {
            if value == 0 {
                return Err(Refusal::Null(field));
            }
        }
        for (value, field) in [
            (self.ring_start, Field::RingStart),
            (self.ring_bytes, Field::RingBytes),
            (self.cursor, Field::Cursor),
        ] {
            if !value.is_multiple_of(CHUNK) {
                return Err(Refusal::Alignment(field));
            }
        }
        if !self.address_base.is_multiple_of(4) {
            return Err(Refusal::Alignment(Field::AddressBase));
        }
        let end = self
            .ring_start
            .checked_add(self.ring_bytes)
            .ok_or(Refusal::Overflow(Field::RingBytes))?;
        if self.cursor < self.ring_start || self.cursor > end.saturating_sub(CHUNK) {
            return Err(Refusal::CursorOutsideRing);
        }
        let start = self
            .ring_start
            .checked_sub(self.address_base)
            .ok_or(Refusal::OffsetRange(Field::AddressBase))?;
        if start > JUMP_OFFSET {
            return Err(Refusal::OffsetRange(Field::RingStart));
        }
        if end - self.address_base > POSITION {
            return Err(Refusal::OffsetRange(Field::RingBytes));
        }
        Ok(())
    }
}

fn marker(offset: u32, generation: u32) -> [u32; 4] {
    [
        SEMAPHORE_OFFSET,
        PROGRESS_SEMAPHORE,
        TEXTURE_READ_RELEASE,
        (offset + 12) | generation,
    ]
}
fn report_pair(pair: ReportPair) -> [u32; 4] {
    [
        GET_REPORT,
        REPORT_TYPE_ZPASS | (u32::from(pair.b) << 4),
        GET_REPORT,
        REPORT_TYPE_ZPASS | (u32::from(pair.a) << 4),
    ]
}
/// Words of one chunk at ring offset `offset`, with room to add words.
struct ChunkWords {
    offset: u32,
    words: [u32; CHUNK_WORDS],
    used: usize,
}
impl ChunkWords {
    fn new(offset: u32) -> Self {
        Self {
            offset,
            words: [0; CHUNK_WORDS],
            used: 0,
        }
    }
    fn push(&mut self, words: &[u32]) {
        self.words[self.used..self.used + words.len()].copy_from_slice(words);
        self.used += words.len();
    }
    /// Appends a progress marker; returns the put value after it.
    fn marker(&mut self, generation: u32) -> u32 {
        let at = self.offset + 4 * self.used as u32;
        self.push(&marker(at, generation));
        at + 16
    }
}

/// One owned run's stream and publication, planned and checked, not yet
/// written.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct StreamTerminal {
    input: RootInput,
    effects: Vec<Effect>,
    published: Published,
    /// Ring spans the stream writes, as (generation, start offset, end offset).
    spans: Vec<(u32, u32, u32)>,
}

impl StreamTerminal {
    /// Plans the owned stream for `input` and checks every input and
    /// parameter. Nothing is read or written.
    pub fn prepare(input: RootInput, parameters: StreamParameters) -> Result<Self, Refusal> {
        input.validate()?;
        let p = parameters;
        if p.chunk_limit < CHUNK || !p.chunk_limit.is_multiple_of(CHUNK) {
            return Err(Refusal::ChunkLimit(p.chunk_limit));
        }
        if p.wrap_threshold < CHUNK {
            return Err(Refusal::WrapThreshold(p.wrap_threshold));
        }
        if p.wrap_threshold
            .checked_add(2 * CHUNK)
            .is_none_or(|needed| input.ring_bytes < needed)
        {
            return Err(Refusal::RingTooSmall);
        }
        match (input.kind, p.main_counters) {
            (RunKind::Main, Some(counters)) => {
                for (index, counter) in counters.iter().enumerate() {
                    word_address(counter.address, Field::Counter(index as u8))?;
                }
            }
            (_, Some(_)) => return Err(Refusal::UnexpectedCounters),
            (_, None) => {}
        }
        match (input.kind, p.depth_record) {
            (RunKind::Depth, None) => return Err(Refusal::MissingDepthRecord),
            (RunKind::Depth, Some(_)) | (_, None) => {}
            (_, Some(_)) => return Err(Refusal::UnexpectedDepthRecord),
        }
        if p.job_chain_wake.is_some_and(|wake| wake.address == 0) {
            return Err(Refusal::Null(Field::JobChainWake));
        }
        if p.handoff.is_some_and(|watch| watch.max_flips == 0) {
            return Err(Refusal::WatchFlips);
        }

        let generation = input.epoch;
        let end = input.ring_end();
        let start = input.offset(input.cursor);
        let mut opening = ChunkWords::new(start);
        opening.marker(generation);
        if input.kind == RunKind::Main
            && let Some(pair) = input.reports
        {
            opening.push(&report_pair(pair));
        }
        let wrapped = end - (input.cursor + CHUNK) < p.wrap_threshold;
        let mut spans = vec![(generation, start, start + CHUNK)];
        let (terminal_address, terminal_generation, wrap_put) = if wrapped {
            let put = opening.marker(generation);
            opening.push(&[JUMP | input.offset(input.ring_start)]);
            let next = advance_epoch(generation);
            let ring = input.offset(input.ring_start);
            spans.push((next, ring, ring + CHUNK));
            (input.ring_start, next, Some(put))
        } else {
            spans[0].2 += CHUNK;
            (input.cursor + CHUNK, generation, None)
        };
        let mut terminal = ChunkWords::new(input.offset(terminal_address));
        terminal.push(&[NO_OPERATION, 0]);
        if input.kind == RunKind::Depth
            && let Some(pair) = input.reports
        {
            terminal.push(&report_pair(pair));
        }
        let put = terminal.marker(terminal_generation);
        let next = terminal_address + CHUNK;
        let limit = next
            .checked_add(p.state_limit)
            .ok_or(Refusal::StateLimit(p.state_limit))?;

        let mut effects = Vec::with_capacity(16);
        if let Some(watch) = p.handoff {
            effects.push(Effect::WatchRing(RingWatch {
                writer_state_address: input.state_address,
                ring_begin: input.ring_start,
                ring_bytes: input.ring_bytes,
                header_address: input.cursor,
                header: opening.words[0],
                argument: opening.words[1],
                tail: [opening.words[2], opening.words[3]],
                tail_mask: [u32::MAX; 2],
                max_flips: watch.max_flips,
            }));
        }
        if let (Some(address), Some(update)) = (input.depth_record_address, p.depth_record) {
            effects.push(Effect::DepthRecordHalfword {
                address: address + 4,
                value: update.halfword_at_4,
            });
            effects.push(Effect::DepthRecordWord(WordStore {
                address: address + 8,
                value: update.word_at_8,
            }));
        }
        effects.push(Effect::OpeningChunk {
            address: input.cursor,
            words: opening.words,
        });
        if let Some(value) = wrap_put {
            effects.push(Effect::WrapPut(WordStore {
                address: input.put_address,
                value,
            }));
        }
        effects.push(Effect::TerminalChunk {
            address: terminal_address,
            words: terminal.words,
        });
        for (index, add) in p.main_counters.iter().flatten().enumerate() {
            effects.push(Effect::Counter {
                index: index as u8,
                add: *add,
            });
        }
        effects.push(Effect::FinalPut(WordStore {
            address: input.put_address,
            value: put,
        }));
        effects.push(Effect::FenceSlot(WordStore {
            address: input.fence_table_address + 4 * u32::from(input.fence_slot),
            value: put | DONE,
        }));
        if let Some(wake) = p.job_chain_wake {
            effects.push(Effect::JobChainWake(wake));
        }
        effects.push(Effect::Epoch(WordStore {
            address: input.epoch_address,
            value: terminal_generation,
        }));
        effects.push(Effect::WriterState {
            address: input.state_address,
            words: [next, limit, next, u32::MAX],
        });
        Ok(Self {
            input,
            effects,
            published: Published {
                next,
                epoch: terminal_generation,
                put,
                wrapped,
                ring_cookie: 0,
            },
            spans,
        })
    }

    pub fn input(&self) -> &RootInput {
        &self.input
    }
    /// The word holding Depth's gate countdown, when the run re-arms it.
    fn gate_address(&self) -> Option<u32> {
        self.effects.iter().find_map(|effect| match *effect {
            Effect::DepthRecordHalfword { address, .. } => Some(address),
            _ => None,
        })
    }
    /// The planned effects, in the order [`Self::run`] applies them.
    pub fn effects(&self) -> &[Effect] {
        &self.effects
    }
    /// What a completed run publishes (its cookie is filled in by the run).
    pub fn planned(&self) -> Published {
        self.published
    }

    /// Whether `reference` proves every ring span the stream writes free.
    pub fn reusable(&self, reference: u32) -> bool {
        self.spans
            .iter()
            .all(|&(generation, start, end)| reusable(reference, generation, start, end))
    }

    /// Runs the checks, then the effects. Returns [`Outcome::Waiting`] with
    /// this terminal when a check must be retried later; nothing was written
    /// then. Never waits inside.
    pub fn run(self, io: &mut impl WatchIo) -> Outcome {
        let input = self.input;
        let reference = match io.read_word(input.reference_address) {
            Ok(value) => value,
            Err(error) => return declined(Step::ReadReference, error.into()),
        };
        if !self.reusable(reference) {
            return Outcome::Waiting(Waiting {
                terminal: self,
                reason: Wait::Reference {
                    observed: reference,
                },
            });
        }
        let table = match io.read_fences(input.fence_table_address) {
            Ok(table) => table,
            Err(error) => return declined(Step::ReadFences, error.into()),
        };
        let own = usize::from(input.fence_slot);
        if let Some(slot) = (0..own).find(|&slot| table[slot] & 3 != DONE) {
            return Outcome::Waiting(Waiting {
                terminal: self,
                reason: Wait::Fence {
                    slot: slot as u16,
                    observed: table[slot],
                },
            });
        }
        let expected = input.offset(input.cursor) | IN_PROGRESS;
        if table[own] != expected {
            return Outcome::Declined(Decline::Refused(Refusal::OwnFence {
                expected,
                observed: table[own],
            }));
        }
        if let Some(address) = self.gate_address() {
            let countdown = match io.read_word(address) {
                Ok(word) => (word >> 16) as u16,
                Err(error) => return declined(Step::ReadDepthGate, error.into()),
            };
            if countdown != 0 {
                return Outcome::Waiting(Waiting {
                    terminal: self,
                    reason: Wait::DepthGate {
                        observed: countdown,
                    },
                });
            }
        }
        let mut cookie = 0;
        for (completed, effect) in self.effects.iter().enumerate() {
            if let Err(error) = apply(io, effect, &mut cookie) {
                let step = effect.step();
                // A failed watch changed nothing: it is the first effect.
                return if step == Step::WatchRing {
                    declined(step, error)
                } else {
                    Outcome::Failed(Failure {
                        step,
                        completed,
                        error,
                    })
                };
            }
        }
        Outcome::Published(Published {
            ring_cookie: cookie,
            ..self.published
        })
    }
}

fn declined(step: Step, error: StepError) -> Outcome {
    Outcome::Declined(Decline::Step { step, error })
}

fn bytes(words: &[u32]) -> Vec<u8> {
    words.iter().flat_map(|w| w.to_be_bytes()).collect()
}

/// Replaces the word at `address` with `update(old)` by compare-exchange.
/// `update` returns an error to store nothing.
fn atomic_update(
    io: &mut impl TerminalIo,
    address: u32,
    update: impl Fn(u32) -> Result<u32, StepError>,
) -> Result<(), StepError> {
    let mut current = io.read_word(address)?;
    for _ in 0..ATOMIC_ATTEMPTS {
        let result = io.compare_exchange(address, current, update(current)?)?;
        if result.stored {
            return if result.observed == current {
                Ok(())
            } else {
                Err(StepError::CompareExchange)
            };
        }
        current = result.observed;
    }
    Err(StepError::Contention)
}

fn apply(io: &mut impl WatchIo, effect: &Effect, cookie: &mut u64) -> Result<(), StepError> {
    match *effect {
        Effect::WatchRing(watch) => {
            let armed = io.watch_ring(watch)?;
            if armed == 0 {
                return Err(StepError::ZeroCookie);
            }
            *cookie = armed;
        }
        Effect::DepthRecordHalfword { address, value } => {
            atomic_update(io, address, |old| {
                if old >> 16 != 0 {
                    return Err(StepError::GateClosed);
                }
                Ok((old & 0xffff) | (u32::from(value) << 16))
            })?;
        }
        Effect::OpeningChunk { address, words } | Effect::TerminalChunk { address, words } => {
            io.copy_bytes(address, &bytes(&words))?;
        }
        Effect::WrapPut(store) | Effect::FinalPut(store) => {
            io.publish_put(store.address, store.value)?;
        }
        Effect::Counter { add, .. } => {
            atomic_update(io, add.address, |old| Ok(old.wrapping_add(add.increment)))?;
        }
        Effect::JobChainWake(store) => {
            // Big-endian: the byte at offset 0 of a word is its high byte.
            let shift = 8 * (3 - (store.address & 3));
            atomic_update(io, store.address & !3, |old| {
                Ok((old & !(0xff << shift)) | (u32::from(store.value) << shift))
            })?;
        }
        Effect::DepthRecordWord(store) | Effect::FenceSlot(store) | Effect::Epoch(store) => {
            io.write_word(store.address, store.value)?
        }
        Effect::WriterState { address, words } => io.copy_bytes(address, &bytes(&words))?,
    }
    Ok(())
}
