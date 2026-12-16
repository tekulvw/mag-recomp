//! The 2.12 stream terminal against a synthetic model ring: guest words in a
//! map, a fence table, the put and epoch words, the writer-state record and a
//! model of the runtime's ring watch (armed once per header, reading nothing;
//! the source-owned arm and publish are never called). No game data.
use mag_render_adapter_scene::{
    ring_writer::{CasResult, IoError, RingHeader, TerminalIo},
    v212_stream_terminal::*,
};
use std::collections::BTreeMap;

const BASE: u32 = 0x0008_0000;
const RING: u32 = 0x0010_0000;
const RING_BYTES: u32 = 0x0001_0000;
const RING_END: u32 = RING + RING_BYTES;
const PUT: u32 = 0x0020_0000;
const REFERENCE: u32 = 0x0020_0004;
const STATE: u32 = 0x0020_0010;
const EPOCH: u32 = 0x0020_0020;
const FENCES: u32 = 0x0020_0080;
const DEPTH_RECORD: u32 = 0x0020_0200;
/// Depth's gate word at `+4` when open: countdown 0, workload 6, ready count 5.
const GATE_OPEN: u32 = 0x0000_0605;

const SEMAPHORE: u32 = 0x0004_1d6c;
const RELEASE: u32 = 0x0004_1d74;
const NOP: u32 = 0x0004_0100;
const REPORT: u32 = 0x0004_1800;
const REPORT_A: u16 = 0x8016;
const REPORT_B: u16 = 0x8001;

fn offset(address: u32) -> u32 {
    address - BASE
}
fn marker(at: u32, generation: u32) -> [u32; 4] {
    [SEMAPHORE, 0x480, RELEASE, (offset(at) + 12) | generation]
}
fn reports() -> [u32; 4] {
    [
        REPORT,
        0x0100_0000 | (u32::from(REPORT_B) * 16),
        REPORT,
        0x0100_0000 | (u32::from(REPORT_A) * 16),
    ]
}
fn chunk(words: &[u32]) -> Vec<u32> {
    let mut chunk = words.to_vec();
    chunk.resize(32, 0);
    chunk
}

fn fence_slot(kind: RunKind) -> u16 {
    match kind {
        RunKind::Depth => 0,
        RunKind::Other => 1,
        RunKind::Shadow => 2,
        RunKind::Main => 5,
    }
}

/// A user block as the 2.12 specification lays it out.
fn block(kind: RunKind, cursor: u32, epoch: u32) -> [u8; USER_BLOCK_BYTES] {
    let mut b = [0u8; USER_BLOCK_BYTES];
    let mut put32 = |at: usize, value: u32| b[at..at + 4].copy_from_slice(&value.to_be_bytes());
    put32(0x00, RING);
    put32(0x04, cursor);
    put32(0x08, RING_BYTES);
    put32(0x0c, PUT);
    put32(0x10, REFERENCE);
    put32(0x14, STATE);
    put32(0x18, EPOCH);
    put32(0x1c, epoch);
    put32(0x20, BASE);
    put32(0x28, FENCES);
    // Not part of the contract; must be ignored.
    put32(0x2c, 0xdead_beef);
    put32(0x40, 0x0001_ffff);
    put32(0x44, 0x0100_0000);
    put32(0x48, DEPTH_RECORD);
    b[0x24..0x26].copy_from_slice(&0u16.to_be_bytes());
    b[0x26..0x28].copy_from_slice(&fence_slot(kind).to_be_bytes());
    b[0x30..0x32].copy_from_slice(&REPORT_A.to_be_bytes());
    b[0x4c..0x4e].copy_from_slice(&REPORT_B.to_be_bytes());
    b
}
fn input(kind: RunKind, cursor: u32, epoch: u32) -> RootInput {
    RootInput::decode_user_block(kind, &block(kind, cursor, epoch)).unwrap()
}
/// The parameters of an owned run: no wake and, for Main, no counters.
fn parameters(kind: RunKind) -> StreamParameters {
    StreamParameters {
        chunk_limit: recorded::CHUNK_LIMIT,
        wrap_threshold: recorded::WRAP_THRESHOLD,
        state_limit: recorded::STATE_LIMIT,
        handoff: Some(HandoffWatch { max_flips: 4 }),
        job_chain_wake: None,
        main_counters: None,
        depth_record: (kind == RunKind::Depth).then_some(recorded::DEPTH_RECORD),
        main_tail: None,
        depth_pair: DepthPair::Stream,
    }
}
/// Main's parameters with the recorded counter additions.
fn with_counters() -> StreamParameters {
    StreamParameters {
        main_counters: Some(recorded::MAIN_COUNTERS),
        ..parameters(RunKind::Main)
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
enum Call {
    Read(u32),
    Fences(u32),
    Copy(u32, Vec<u32>),
    Write(u32, u32),
    Cas(u32, u32, u32, bool),
    Watch(RingWatch),
    Put(u32, u32),
    Refused(usize),
}

#[derive(Default)]
struct Model {
    memory: BTreeMap<u32, u32>,
    calls: Vec<Call>,
    /// Refuse the n-th callback (0-based) with `fail_error`.
    fail_at: Option<usize>,
    fail_error: Option<IoError>,
    /// Compare-exchanges that lose to another writer adding 5 first.
    contention: usize,
    zero_cookie: bool,
    /// Headers already watched (the runtime refuses a second watch there).
    watched: Vec<u32>,
}
impl Model {
    fn word(&self, address: u32) -> u32 {
        *self.memory.get(&address).unwrap_or(&0)
    }
    fn words(&self, address: u32, count: u32) -> Vec<u32> {
        (0..count).map(|i| self.word(address + 4 * i)).collect()
    }
    fn set(&mut self, address: u32, value: u32) {
        self.memory.insert(address, value);
    }
    fn enter(&mut self) -> Result<(), IoError> {
        let index = self.calls.len();
        if self.fail_at == Some(index) {
            self.calls.push(Call::Refused(index));
            return Err(self.fail_error.unwrap_or(IoError::Failed));
        }
        Ok(())
    }
    /// Calls that change guest memory.
    fn writes(&self) -> usize {
        self.calls
            .iter()
            .filter(|c| {
                matches!(
                    c,
                    Call::Copy(..) | Call::Write(..) | Call::Put(..) | Call::Cas(_, _, _, true)
                )
            })
            .count()
    }
}
impl TerminalIo for Model {
    fn read_word(&mut self, address: u32) -> Result<u32, IoError> {
        self.enter()?;
        self.calls.push(Call::Read(address));
        Ok(self.word(address))
    }
    fn read_fences(&mut self, address: u32) -> Result<[u32; 16], IoError> {
        self.enter()?;
        self.calls.push(Call::Fences(address));
        Ok(core::array::from_fn(|i| self.word(address + 4 * i as u32)))
    }
    fn copy_bytes(&mut self, address: u32, bytes: &[u8]) -> Result<(), IoError> {
        self.enter()?;
        assert!(address.is_multiple_of(4) && bytes.len().is_multiple_of(4));
        let words: Vec<u32> = bytes
            .as_chunks::<4>()
            .0
            .iter()
            .map(|b| u32::from_be_bytes(*b))
            .collect();
        for (i, w) in words.iter().enumerate() {
            self.set(address + 4 * i as u32, *w);
        }
        self.calls.push(Call::Copy(address, words));
        Ok(())
    }
    fn write_word(&mut self, address: u32, value: u32) -> Result<(), IoError> {
        self.enter()?;
        self.set(address, value);
        self.calls.push(Call::Write(address, value));
        Ok(())
    }
    fn compare_exchange(
        &mut self,
        address: u32,
        expected: u32,
        value: u32,
    ) -> Result<CasResult, IoError> {
        self.enter()?;
        if self.contention > 0 {
            self.contention -= 1;
            let moved = self.word(address).wrapping_add(5);
            self.set(address, moved);
            self.calls.push(Call::Cas(address, expected, value, false));
            return Ok(CasResult {
                observed: moved,
                stored: false,
            });
        }
        let old = self.word(address);
        let stored = old == expected;
        if stored {
            self.set(address, value);
        }
        self.calls.push(Call::Cas(address, expected, value, stored));
        Ok(CasResult {
            observed: old,
            stored,
        })
    }
    fn arm_ring(&mut self, _: RingHeader) -> Result<u64, IoError> {
        unreachable!("the 2.12 terminal never uses the source-owned ring arm")
    }
    fn publish_ring(&mut self, _: u64) -> Result<(), IoError> {
        unreachable!("the 2.12 terminal never uses the source-owned ring arm")
    }
    fn publish_put(&mut self, address: u32, value: u32) -> Result<(), IoError> {
        self.enter()?;
        self.set(address, value);
        self.calls.push(Call::Put(address, value));
        Ok(())
    }
}

impl WatchIo for Model {
    fn watch_ring(&mut self, watch: RingWatch) -> Result<u64, IoError> {
        self.enter()?;
        self.calls.push(Call::Watch(watch));
        if self.watched.contains(&watch.header_address) {
            return Err(IoError::Busy);
        }
        self.watched.push(watch.header_address);
        Ok(if self.zero_cookie { 0 } else { 77 })
    }
}

/// A ring where every earlier writer is done, the run's own slot is in
/// progress, the consumer has caught up with the cursor, and the previous
/// writer's state names the cursor.
fn model(kind: RunKind, cursor: u32, epoch: u32) -> Model {
    let mut m = Model::default();
    let slot = u32::from(fence_slot(kind));
    for earlier in 0..slot {
        m.set(FENCES + 4 * earlier, offset(cursor) | 2);
    }
    m.set(FENCES + 4 * slot, offset(cursor) | 1);
    m.set(REFERENCE, offset(cursor) | epoch);
    for (i, w) in [cursor, cursor + 0x1fec, cursor, u32::MAX]
        .into_iter()
        .enumerate()
    {
        m.set(STATE + 4 * i as u32, w);
    }
    m.set(DEPTH_RECORD, 0x0157_8010);
    m.set(DEPTH_RECORD + 4, GATE_OPEN);
    m.set(DEPTH_RECORD + 8, 5);
    m.set(recorded::MAIN_COUNTERS[0].address, 41);
    m.set(recorded::MAIN_COUNTERS[1].address, u32::MAX - 10);
    m
}

fn run(kind: RunKind, cursor: u32, epoch: u32, p: StreamParameters) -> (Outcome, Model) {
    let mut m = model(kind, cursor, epoch);
    let terminal = StreamTerminal::prepare(input(kind, cursor, epoch), p).unwrap();
    let outcome = terminal.run(&mut m);
    (outcome, m)
}
fn published(outcome: Outcome) -> Published {
    match outcome {
        Outcome::Published(p) => p,
        other => panic!("not published: {other:?}"),
    }
}
fn state(next: u32) -> Vec<u32> {
    vec![next, next + 0x1fec, next, u32::MAX]
}

#[test]
fn main_writes_its_minimal_stream_and_publishes_in_order() {
    let g = 1 << 30;
    let cursor = RING + 0x400;
    let (outcome, m) = run(RunKind::Main, cursor, g, parameters(RunKind::Main));
    let terminal = cursor + 128;
    let put = offset(terminal) + 8 + 16;
    let next = terminal + 128;
    let opening = [marker(cursor, g), reports()].concat();
    let closing = [&[NOP, 0][..], &marker(terminal + 8, g)].concat();
    let watch = RingWatch {
        writer_state_address: STATE,
        ring_begin: RING,
        ring_bytes: RING_BYTES,
        header_address: cursor,
        header: SEMAPHORE,
        argument: 0x480,
        tail: [RELEASE, (offset(cursor) + 12) | g],
        tail_mask: [u32::MAX; 2],
        max_flips: 4,
    };
    // An owned Main passes no counters: neither word changes.
    assert_eq!(
        m.calls,
        vec![
            Call::Read(REFERENCE),
            Call::Fences(FENCES),
            Call::Watch(watch),
            Call::Copy(cursor, chunk(&opening)),
            Call::Copy(terminal, chunk(&closing)),
            Call::Put(PUT, put),
            Call::Write(FENCES + 4 * 5, put | 2),
            Call::Write(EPOCH, g),
            Call::Copy(STATE, state(next)),
        ]
    );
    assert_eq!(
        published(outcome),
        Published {
            next,
            epoch: g,
            put,
            wrapped: false,
            ring_cookie: 77,
        }
    );
    assert_eq!(m.word(PUT), put);
    // The specification's worked values: the release is the offset of the
    // release word itself; the put is 4 bytes past it.
    assert_eq!(m.word(terminal + 20), (offset(terminal) + 20) | g);
    assert_eq!(put, offset(terminal) + 24);
    assert_eq!(m.word(recorded::MAIN_COUNTERS[0].address), 41);
    assert_eq!(m.word(recorded::MAIN_COUNTERS[1].address), u32::MAX - 10);
}

#[test]
fn main_counters_when_given_are_added_before_the_final_put() {
    let cursor = RING + 0x400;
    let (outcome, m) = run(RunKind::Main, cursor, 0, with_counters());
    let [first, second] = recorded::MAIN_COUNTERS;
    assert_eq!(second.address, 0x0162_42bc);
    let at = m
        .calls
        .iter()
        .position(|c| *c == Call::Read(first.address))
        .unwrap();
    assert_eq!(
        m.calls[at..at + 5],
        [
            Call::Read(first.address),
            Call::Cas(first.address, 41, 42, true),
            Call::Read(second.address),
            Call::Cas(second.address, u32::MAX - 10, 989, true),
            Call::Put(PUT, offset(cursor + 128) + 24),
        ]
    );
    published(outcome);
}

#[test]
fn depth_updates_its_record_first_and_reports_in_the_terminal_chunk() {
    let g = 2 << 30;
    let cursor = RING + 0x1000;
    let (outcome, m) = run(RunKind::Depth, cursor, g, parameters(RunKind::Depth));
    let terminal = cursor + 128;
    let closing = [&[NOP, 0][..], &reports(), &marker(terminal + 24, g)].concat();
    let put = offset(terminal) + 40;
    // The gate's countdown is checked with the other checks, before the watch.
    assert_eq!(m.calls[2], Call::Read(DEPTH_RECORD + 4));
    let calls: Vec<_> = m.calls[3..].to_vec();
    assert!(matches!(calls[0], Call::Watch(_)));
    assert_eq!(
        calls[1..],
        [
            Call::Read(DEPTH_RECORD + 4),
            Call::Cas(DEPTH_RECORD + 4, GATE_OPEN, 0xffff_0605, true),
            Call::Write(DEPTH_RECORD + 8, 0),
            Call::Copy(cursor, chunk(&marker(cursor, g))),
            Call::Copy(terminal, chunk(&closing)),
            Call::Put(PUT, put),
            Call::Write(FENCES, put | 2),
            Call::Write(EPOCH, g),
            Call::Copy(STATE, state(terminal + 128)),
        ]
    );
    // Word 0 of the record (the SPURS instance) is untouched, and so are the
    // workload and ready-count bytes.
    assert_eq!(m.word(DEPTH_RECORD), 0x0157_8010);
    assert_eq!(m.word(DEPTH_RECORD + 4), 0xffff_0605);
    assert_eq!(m.word(DEPTH_RECORD + 8), 0);
    assert_eq!(published(outcome).put, put);
}

#[test]
fn depth_waits_without_writing_while_its_gate_is_closed() {
    let cursor = RING + 0x1000;
    let mut m = model(RunKind::Depth, cursor, 0);
    m.set(DEPTH_RECORD + 4, 0x0003_0605);
    let terminal =
        StreamTerminal::prepare(input(RunKind::Depth, cursor, 0), parameters(RunKind::Depth))
            .unwrap();
    let Outcome::Waiting(waiting) = terminal.clone().run(&mut m) else {
        panic!("expected waiting");
    };
    assert_eq!(waiting.reason, Wait::DepthGate { observed: 3 });
    assert_eq!(waiting.terminal, terminal);
    assert_eq!(
        m.calls,
        vec![
            Call::Read(REFERENCE),
            Call::Fences(FENCES),
            Call::Read(DEPTH_RECORD + 4)
        ]
    );
    assert_eq!(m.writes(), 0);
    // The last arrival opens the gate; the run then re-arms it and publishes.
    m.set(DEPTH_RECORD + 4, GATE_OPEN);
    published(waiting.terminal.run(&mut m));
    assert_eq!(m.word(DEPTH_RECORD + 4), 0xffff_0605);
}

/// A model whose gate closes again between the check and the re-arm.
struct Reclosing {
    model: Model,
    reads: usize,
}
impl TerminalIo for Reclosing {
    fn read_word(&mut self, address: u32) -> Result<u32, IoError> {
        if address == DEPTH_RECORD + 4 {
            self.reads += 1;
            if self.reads == 2 {
                self.model.set(address, 0x0001_0605);
            }
        }
        self.model.read_word(address)
    }
    fn read_fences(&mut self, address: u32) -> Result<[u32; 16], IoError> {
        self.model.read_fences(address)
    }
    fn copy_bytes(&mut self, address: u32, bytes: &[u8]) -> Result<(), IoError> {
        self.model.copy_bytes(address, bytes)
    }
    fn write_word(&mut self, address: u32, value: u32) -> Result<(), IoError> {
        self.model.write_word(address, value)
    }
    fn compare_exchange(
        &mut self,
        address: u32,
        expected: u32,
        value: u32,
    ) -> Result<CasResult, IoError> {
        self.model.compare_exchange(address, expected, value)
    }
    fn arm_ring(&mut self, header: RingHeader) -> Result<u64, IoError> {
        self.model.arm_ring(header)
    }
    fn publish_ring(&mut self, cookie: u64) -> Result<(), IoError> {
        self.model.publish_ring(cookie)
    }
    fn publish_put(&mut self, address: u32, value: u32) -> Result<(), IoError> {
        self.model.publish_put(address, value)
    }
}
impl WatchIo for Reclosing {
    fn watch_ring(&mut self, watch: RingWatch) -> Result<u64, IoError> {
        self.model.watch_ring(watch)
    }
}

#[test]
fn a_gate_that_closes_before_the_re_arm_is_never_overwritten() {
    let cursor = RING + 0x1000;
    let mut io = Reclosing {
        model: model(RunKind::Depth, cursor, 0),
        reads: 0,
    };
    let outcome =
        StreamTerminal::prepare(input(RunKind::Depth, cursor, 0), parameters(RunKind::Depth))
            .unwrap()
            .run(&mut io);
    assert_eq!(
        outcome,
        Outcome::Failed(Failure {
            step: Step::DepthRecordHalfword,
            completed: 1,
            error: StepError::GateClosed,
        })
    );
    // The countdown keeps its arrivals; nothing was stored after the watch.
    assert_eq!(io.model.word(DEPTH_RECORD + 4), 0x0001_0605);
    assert_eq!(io.model.word(DEPTH_RECORD + 8), 5);
    assert_eq!(io.model.writes(), 0);
}

#[test]
fn shadow_and_other_write_no_report_method() {
    for kind in [RunKind::Shadow, RunKind::Other] {
        let cursor = RING + 0x2000;
        let (outcome, m) = run(kind, cursor, 0, parameters(kind));
        let terminal = cursor + 128;
        let copies: Vec<_> = m
            .calls
            .iter()
            .filter_map(|c| match c {
                Call::Copy(a, w) if *a != STATE => Some((*a, w.clone())),
                _ => None,
            })
            .collect();
        assert_eq!(
            copies,
            vec![
                (cursor, chunk(&marker(cursor, 0))),
                (
                    terminal,
                    chunk(&[&[NOP, 0][..], &marker(terminal + 8, 0)].concat())
                ),
            ],
            "{kind:?}"
        );
        assert!(copies.iter().all(|(_, w)| !w.contains(&REPORT)));
        assert!(!m.calls.iter().any(|c| matches!(c, Call::Cas(..))));
        let fence = FENCES + 4 * u32::from(fence_slot(kind));
        assert_eq!(m.word(fence), (offset(terminal) + 24) | 2);
        published(outcome);
    }
}

#[test]
fn main_places_its_report_pair_only_before_the_terminal_chunk() {
    let cursor = RING + 0x400;
    let (_, m) = run(RunKind::Main, cursor, 0, parameters(RunKind::Main));
    let opening = m.words(cursor, 32);
    let terminal = m.words(cursor + 128, 32);
    assert_eq!(opening[4..8], reports());
    assert!(!terminal.contains(&REPORT));
}

#[test]
fn the_user_block_starts_at_80_or_96_bytes_into_the_command() {
    for kind in [
        RunKind::Depth,
        RunKind::Other,
        RunKind::Shadow,
        RunKind::Main,
    ] {
        let at = match kind {
            RunKind::Main | RunKind::Shadow => 80,
            RunKind::Depth | RunKind::Other => 96,
        };
        assert_eq!(kind.user_block_offset(), at);
        let mut command = vec![0x5a; at];
        command.extend_from_slice(&block(kind, RING + 0x800, 3 << 30));
        let decoded = RootInput::decode_command(kind, &command).unwrap();
        assert_eq!(decoded, input(kind, RING + 0x800, 3 << 30));
        assert_eq!(decoded.cursor, RING + 0x800);
        assert_eq!(decoded.epoch, 3 << 30);
        assert_eq!(decoded.fence_slot, fence_slot(kind));
        assert_eq!(
            decoded.reports,
            kind.reports().then_some(ReportPair {
                a: REPORT_A,
                b: REPORT_B
            })
        );
        assert_eq!(
            decoded.depth_record_address,
            (kind == RunKind::Depth).then_some(DEPTH_RECORD)
        );
        assert_eq!(
            RootInput::decode_command(kind, &command[..command.len() - 1]),
            Err(Refusal::Truncated {
                needed: at + USER_BLOCK_BYTES,
                available: at + USER_BLOCK_BYTES - 1
            })
        );
    }
}

#[test]
fn every_release_carries_the_generation_and_a_wrap_advances_it() {
    // 8,192 bytes left after the opening chunk: below the threshold, wraps.
    let cursor = RING_END - 128 - 8192;
    let g = 3 << 30;
    let (outcome, m) = run(RunKind::Shadow, cursor, g, parameters(RunKind::Shadow));
    let wrap_put = offset(cursor) + 32;
    let opening = [
        &marker(cursor, g)[..],
        &marker(cursor + 16, g),
        &[0x2000_0000 | offset(RING)],
    ]
    .concat();
    // The wrap marker keeps the old generation; the stream at the ring start
    // has the next one (3 wraps to 0).
    let closing = [&[NOP, 0][..], &marker(RING + 8, 0)].concat();
    let put = offset(RING) + 24;
    assert_eq!(
        m.calls[3..],
        [
            Call::Copy(cursor, chunk(&opening)),
            Call::Put(PUT, wrap_put),
            Call::Copy(RING, chunk(&closing)),
            Call::Put(PUT, put),
            Call::Write(FENCES + 8, put | 2),
            Call::Write(EPOCH, 0),
            Call::Copy(STATE, state(RING + 128)),
        ]
    );
    assert_eq!(
        published(outcome),
        Published {
            next: RING + 128,
            epoch: 0,
            put,
            wrapped: true,
            ring_cookie: 77,
        }
    );
    for (release, generation) in [(cursor + 12, g), (cursor + 28, g), (RING + 20, 0)] {
        assert_eq!(m.word(release) >> 30, generation >> 30);
        assert_eq!(m.word(release) & 0x3fff_ffff, offset(release));
    }
}

#[test]
fn the_wrap_threshold_is_exclusive_and_an_input() {
    let p = parameters(RunKind::Other);
    // Exactly the threshold left: no wrap.
    let cursor = RING_END - 128 - recorded::WRAP_THRESHOLD;
    let (outcome, _) = run(RunKind::Other, cursor, 1 << 30, p);
    let done = published(outcome);
    assert!(!done.wrapped);
    assert_eq!((done.next, done.epoch), (cursor + 256, 1 << 30));
    // One chunk less: wrap.
    let (outcome, _) = run(RunKind::Other, cursor + 128, 1 << 30, p);
    let done = published(outcome);
    assert!(done.wrapped);
    assert_eq!((done.next, done.epoch), (RING + 128, 2 << 30));
    // The last chunk of the ring: wrap.
    let (outcome, _) = run(RunKind::Other, RING_END - 128, 0, p);
    assert!(published(outcome).wrapped);
    // A smaller threshold given by the caller moves the wrap point.
    let small = StreamParameters {
        wrap_threshold: 1024,
        ..p
    };
    let (outcome, _) = run(RunKind::Other, RING_END - 128 - 1024, 0, small);
    assert!(!published(outcome).wrapped);
    let (outcome, _) = run(RunKind::Other, RING_END - 1024, 0, small);
    assert!(published(outcome).wrapped);
}

#[test]
fn main_reports_and_a_wrap_share_the_opening_chunk() {
    let cursor = RING_END - 256;
    let (outcome, m) = run(RunKind::Main, cursor, 0, parameters(RunKind::Main));
    let opening = [
        &marker(cursor, 0)[..],
        &reports(),
        &marker(cursor + 32, 0),
        &[0x2000_0000 | offset(RING)],
    ]
    .concat();
    assert_eq!(m.words(cursor, 32), chunk(&opening));
    let puts: Vec<_> = m
        .calls
        .iter()
        .filter_map(|c| match c {
            Call::Put(_, v) => Some(*v),
            _ => None,
        })
        .collect();
    assert_eq!(puts, vec![offset(cursor) + 48, offset(RING) + 24]);
    assert_eq!(published(outcome).epoch, 1 << 30);
}

#[test]
fn an_earlier_fence_slot_not_done_waits_without_writing() {
    let cursor = RING + 0x400;
    let mut m = model(RunKind::Main, cursor, 0);
    m.set(FENCES + 4 * 3, offset(cursor) | 1);
    m.set(FENCES + 4 * 4, 0);
    let terminal =
        StreamTerminal::prepare(input(RunKind::Main, cursor, 0), parameters(RunKind::Main))
            .unwrap();
    let Outcome::Waiting(waiting) = terminal.clone().run(&mut m) else {
        panic!("expected waiting");
    };
    assert_eq!(
        waiting.reason,
        Wait::Fence {
            slot: 3,
            observed: offset(cursor) | 1
        }
    );
    assert_eq!(waiting.terminal, terminal);
    assert_eq!(m.calls, vec![Call::Read(REFERENCE), Call::Fences(FENCES)]);
    // Slot 3 finishes; slot 4 (another writer) has not started.
    m.set(FENCES + 4 * 3, offset(cursor) | 2);
    let Outcome::Waiting(waiting) = waiting.terminal.run(&mut m) else {
        panic!("expected waiting");
    };
    assert_eq!(
        waiting.reason,
        Wait::Fence {
            slot: 4,
            observed: 0
        }
    );
    assert_eq!(m.writes(), 0);
    m.set(FENCES + 4 * 4, offset(cursor) | 2);
    published(waiting.terminal.run(&mut m));
    assert_eq!(m.word(FENCES + 20) & 3, 2);
}

#[test]
fn the_own_fence_slot_must_hold_the_start_in_progress() {
    let cursor = RING + 0x400;
    for own in [0, offset(cursor) | 2, (offset(cursor) + 128) | 1] {
        let mut m = model(RunKind::Shadow, cursor, 0);
        m.set(FENCES + 8, own);
        let outcome = StreamTerminal::prepare(
            input(RunKind::Shadow, cursor, 0),
            parameters(RunKind::Shadow),
        )
        .unwrap()
        .run(&mut m);
        assert_eq!(
            outcome,
            Outcome::Declined(Decline::Refused(Refusal::OwnFence {
                expected: offset(cursor) | 1,
                observed: own
            }))
        );
        assert_eq!(m.writes(), 0);
    }
}

#[test]
fn ring_bytes_the_consumer_has_not_passed_wait() {
    let cursor = RING + 0x400;
    let g = 1 << 30;
    let terminal =
        StreamTerminal::prepare(input(RunKind::Other, cursor, g), parameters(RunKind::Other))
            .unwrap();
    // Same generation behind the cursor, or the previous one past the
    // stream's end: free.
    assert!(terminal.reusable(offset(cursor) | g));
    assert!(terminal.reusable(offset(cursor + 256)));
    // The previous generation still inside the stream's span, or an
    // unrelated generation: not free.
    for reference in [offset(cursor + 128), offset(cursor + 256) | (3 << 30)] {
        let mut m = model(RunKind::Other, cursor, g);
        m.set(REFERENCE, reference);
        let Outcome::Waiting(waiting) = terminal.clone().run(&mut m) else {
            panic!("expected waiting");
        };
        assert_eq!(
            waiting.reason,
            Wait::Reference {
                observed: reference
            }
        );
        assert_eq!(m.calls, vec![Call::Read(REFERENCE)]);
    }
    // A wrapping stream also needs the ring start's first chunk passed in the
    // current generation.
    let cursor = RING_END - 128;
    let wrapping =
        StreamTerminal::prepare(input(RunKind::Other, cursor, g), parameters(RunKind::Other))
            .unwrap();
    assert!(wrapping.reusable(offset(cursor) | g));
    assert!(!wrapping.reusable(offset(RING + 64) | g));
    assert!(!wrapping.reusable(offset(cursor + 128)));
}

#[test]
fn a_job_chain_wake_is_written_after_the_fence_and_before_the_epoch() {
    let p = StreamParameters {
        job_chain_wake: Some(recorded::JOB_CHAIN_WAKE),
        ..parameters(RunKind::Other)
    };
    let mut m = model(RunKind::Other, RING + 0x400, 0);
    // Other workloads' ready counts share the word: 8, 9 and 11.
    m.set(0x1578_0108, 0x0102_0304);
    let outcome = StreamTerminal::prepare(input(RunKind::Other, RING + 0x400, 0), p)
        .unwrap()
        .run(&mut m);
    let tail: Vec<_> = m.calls[m.calls.len() - 5..].to_vec();
    assert!(matches!(tail[0], Call::Write(a, _) if a == FENCES + 4));
    assert_eq!(tail[1], Call::Read(0x1578_0108));
    assert_eq!(
        tail[2],
        Call::Cas(0x1578_0108, 0x0102_0304, 0x0102_0504, true)
    );
    assert!(matches!(tail[3], Call::Write(EPOCH, _)));
    assert!(matches!(tail[4], Call::Copy(STATE, _)));
    published(outcome);
}

#[test]
fn a_wake_changes_only_its_byte_at_any_position() {
    for byte in 0..4 {
        let p = StreamParameters {
            job_chain_wake: Some(ReadyCountStore {
                address: 0x1578_0108 + byte,
                value: 5,
            }),
            ..parameters(RunKind::Other)
        };
        let mut m = model(RunKind::Other, RING + 0x400, 0);
        m.set(0x1578_0108, 0x1122_3344);
        // The first compare-exchange loses: another writer moved the word to
        // 0x1122_3349. The retry stores over that value and keeps it.
        m.contention = 1;
        published(
            StreamTerminal::prepare(input(RunKind::Other, RING + 0x400, 0), p)
                .unwrap()
                .run(&mut m),
        );
        let shift = 8 * (3 - byte);
        let expected = (0x1122_3349 & !(0xff << shift)) | (5 << shift);
        assert_eq!(m.word(0x1578_0108), expected, "byte {byte}");
    }
    assert_eq!(recorded::JOB_CHAIN_WAKE.address, 0x1578_010a);
}

#[test]
fn without_a_hand_off_nothing_is_watched() {
    let p = StreamParameters {
        handoff: None,
        ..parameters(RunKind::Main)
    };
    let (outcome, m) = run(RunKind::Main, RING + 0x400, 0, p);
    assert!(!m.calls.iter().any(|c| matches!(c, Call::Watch(_))));
    assert_eq!(published(outcome).ring_cookie, 0);
}

#[test]
fn a_cursor_after_other_writers_commands_is_watched() {
    // Another writer's commands sit between the writer state's next position
    // and the cursor. The source-owned arm would refuse this cursor; the watch
    // reads nothing and only names it.
    let cursor = RING + 0x400;
    let mut m = model(RunKind::Main, cursor, 0);
    for (i, w) in [
        cursor - 0x180,
        cursor - 0x180 + 0x1fec,
        cursor - 0x180,
        u32::MAX,
    ]
    .into_iter()
    .enumerate()
    {
        m.set(STATE + 4 * i as u32, w);
    }
    let outcome =
        StreamTerminal::prepare(input(RunKind::Main, cursor, 0), parameters(RunKind::Main))
            .unwrap()
            .run(&mut m);
    assert_eq!(published(outcome).ring_cookie, 77);
    let Call::Watch(watch) = m.calls[2] else {
        panic!("not watched first: {:?}", m.calls[2]);
    };
    assert_eq!(watch.header_address, cursor);
    // The four words of the opening marker, as written.
    assert_eq!(
        [watch.header, watch.argument, watch.tail[0], watch.tail[1]],
        marker(cursor, 0)
    );
    assert_eq!(m.words(cursor, 4), marker(cursor, 0));
    // The writer state is reported back, never read.
    assert!(!m.calls.iter().any(|c| matches!(c, Call::Read(STATE))));
}

#[test]
fn a_refused_or_zero_cookie_watch_declines_without_writing() {
    let cursor = RING + 0x400;
    // A watch already waits at this header: the runtime refuses a second one.
    let mut m = model(RunKind::Main, cursor, 0);
    m.watched.push(cursor);
    let outcome =
        StreamTerminal::prepare(input(RunKind::Main, cursor, 0), parameters(RunKind::Main))
            .unwrap()
            .run(&mut m);
    assert_eq!(
        outcome,
        Outcome::Declined(Decline::Step {
            step: Step::WatchRing,
            error: StepError::Io(IoError::Busy)
        })
    );
    assert_eq!(m.writes(), 0);
    let mut m = model(RunKind::Depth, cursor, 0);
    m.zero_cookie = true;
    let outcome =
        StreamTerminal::prepare(input(RunKind::Depth, cursor, 0), parameters(RunKind::Depth))
            .unwrap()
            .run(&mut m);
    assert_eq!(
        outcome,
        Outcome::Declined(Decline::Step {
            step: Step::WatchRing,
            error: StepError::ZeroCookie
        })
    );
    assert_eq!(m.writes(), 0);
}

#[test]
fn a_watch_that_never_expires_is_refused() {
    let p = StreamParameters {
        handoff: Some(HandoffWatch { max_flips: 0 }),
        ..parameters(RunKind::Main)
    };
    assert_eq!(
        StreamTerminal::prepare(input(RunKind::Main, RING + 0x400, 0), p),
        Err(Refusal::WatchFlips)
    );
}

/// Callbacks each step makes on success.
fn callbacks(step: Step) -> usize {
    match step {
        Step::DepthRecordHalfword
        | Step::FirstCounter
        | Step::SecondCounter
        | Step::JobChainWake => 2,
        _ => 1,
    }
}

#[test]
fn a_failure_at_any_callback_stops_and_names_the_step() {
    let wake = StreamParameters {
        job_chain_wake: Some(recorded::JOB_CHAIN_WAKE),
        ..with_counters()
    };
    let cases = [
        (RunKind::Main, RING + 0x400, wake),
        (RunKind::Main, RING_END - 128, parameters(RunKind::Main)),
        (RunKind::Depth, RING_END - 256, parameters(RunKind::Depth)),
        (RunKind::Shadow, RING + 0x400, parameters(RunKind::Shadow)),
    ];
    for (kind, cursor, p) in cases {
        let terminal = StreamTerminal::prepare(input(kind, cursor, 1 << 30), p).unwrap();
        // The callback index at which each effect starts, after the checks.
        let checks = if kind == RunKind::Depth { 3 } else { 2 };
        let mut owners = vec![None; checks];
        for (index, effect) in terminal.effects().iter().enumerate() {
            owners.extend(std::iter::repeat_n(
                Some((index, effect.step())),
                callbacks(effect.step()),
            ));
        }
        let (_, clean) = run(kind, cursor, 1 << 30, p);
        assert_eq!(clean.calls.len(), owners.len(), "{kind:?}");
        for (at, owner) in owners.iter().enumerate() {
            for error in [IoError::Failed, IoError::Busy] {
                let mut m = model(kind, cursor, 1 << 30);
                m.fail_at = Some(at);
                m.fail_error = Some(error);
                let outcome = terminal.clone().run(&mut m);
                // Nothing is called after the failed callback.
                assert_eq!(m.calls.len(), at + 1, "{kind:?} at {at}");
                assert_eq!(m.calls[at], Call::Refused(at));
                let error = StepError::Io(error);
                match *owner {
                    None => {
                        let step = [Step::ReadReference, Step::ReadFences, Step::ReadDepthGate][at];
                        assert_eq!(outcome, Outcome::Declined(Decline::Step { step, error }));
                        assert_eq!(m.writes(), 0);
                    }
                    Some((_, Step::WatchRing)) => {
                        assert_eq!(
                            outcome,
                            Outcome::Declined(Decline::Step {
                                step: Step::WatchRing,
                                error
                            })
                        );
                        assert_eq!(m.writes(), 0);
                    }
                    Some((completed, step)) => assert_eq!(
                        outcome,
                        Outcome::Failed(Failure {
                            step,
                            completed,
                            error
                        }),
                        "{kind:?} at {at}"
                    ),
                }
            }
        }
    }
}

#[test]
fn counters_retry_lost_compare_exchanges_and_report_contention() {
    let cursor = RING + 0x400;
    let mut m = model(RunKind::Main, cursor, 0);
    m.contention = 1;
    let terminal =
        StreamTerminal::prepare(input(RunKind::Main, cursor, 0), with_counters()).unwrap();
    published(terminal.clone().run(&mut m));
    // Another writer added 5 first; the addition still lands once.
    assert_eq!(m.word(recorded::MAIN_COUNTERS[0].address), 41 + 5 + 1);
    assert_eq!(
        m.word(recorded::MAIN_COUNTERS[1].address),
        (u32::MAX - 10).wrapping_add(1000)
    );

    let mut m = model(RunKind::Main, cursor, 0);
    m.contention = usize::MAX;
    let outcome = terminal.run(&mut m);
    assert_eq!(
        outcome,
        Outcome::Failed(Failure {
            step: Step::FirstCounter,
            completed: 3,
            error: StepError::Contention
        })
    );
    assert!(!m.calls.iter().any(|c| matches!(c, Call::Put(..))));
    assert_eq!(
        m.calls
            .iter()
            .filter(|c| matches!(c, Call::Cas(..)))
            .count(),
        ATOMIC_ATTEMPTS
    );
}

#[test]
fn malformed_root_inputs_are_refused() {
    let cursor = RING + 0x400;
    let decode = |kind: RunKind, edit: &dyn Fn(&mut [u8; USER_BLOCK_BYTES])| {
        let mut b = block(kind, cursor, 0);
        edit(&mut b);
        RootInput::decode_user_block(kind, &b)
    };
    let set32 = |at: usize, v: u32| {
        move |b: &mut [u8; USER_BLOCK_BYTES]| b[at..at + 4].copy_from_slice(&v.to_be_bytes())
    };
    let set16 = |at: usize, v: u16| {
        move |b: &mut [u8; USER_BLOCK_BYTES]| b[at..at + 2].copy_from_slice(&v.to_be_bytes())
    };
    let main = RunKind::Main;
    for (edit, refusal) in [
        (
            Box::new(set16(0x24, 1)) as Box<dyn Fn(&mut [u8; USER_BLOCK_BYTES])>,
            Refusal::WriterSlot(1),
        ),
        (
            Box::new(set32(0x1c, 0x4000_0080)),
            Refusal::EpochBits(0x4000_0080),
        ),
        (Box::new(set16(0x26, 16)), Refusal::FenceSlot(16)),
        (Box::new(set32(0x0c, 0)), Refusal::Null(Field::Put)),
        (
            Box::new(set32(0x10, 0x0020_0006)),
            Refusal::Alignment(Field::Reference),
        ),
        (
            Box::new(set32(0x14, u32::MAX - 7)),
            Refusal::Overflow(Field::State),
        ),
        (
            Box::new(set32(0x28, u32::MAX - 31)),
            Refusal::Overflow(Field::FenceTable),
        ),
        (Box::new(set32(0x00, 0)), Refusal::Null(Field::RingStart)),
        (Box::new(set32(0x08, 0)), Refusal::Null(Field::RingBytes)),
        (
            Box::new(set32(0x00, RING + 64)),
            Refusal::Alignment(Field::RingStart),
        ),
        (
            Box::new(set32(0x08, RING_BYTES - 64)),
            Refusal::Alignment(Field::RingBytes),
        ),
        (
            Box::new(set32(0x04, cursor + 4)),
            Refusal::Alignment(Field::Cursor),
        ),
        (
            Box::new(set32(0x20, BASE + 2)),
            Refusal::Alignment(Field::AddressBase),
        ),
        (
            Box::new(set32(0x08, 0xfff0_0000)),
            Refusal::Overflow(Field::RingBytes),
        ),
        (
            Box::new(set32(0x04, RING - 128)),
            Refusal::CursorOutsideRing,
        ),
        (Box::new(set32(0x04, RING_END)), Refusal::CursorOutsideRing),
        (
            Box::new(set32(0x20, RING + 128)),
            Refusal::OffsetRange(Field::AddressBase),
        ),
    ] {
        assert_eq!(decode(main, &*edit), Err(refusal));
    }
    // Ring end offset beyond what a release can carry.
    let far = |b: &mut [u8; USER_BLOCK_BYTES]| {
        b[0..4].copy_from_slice(&0x1000_0000u32.to_be_bytes());
        b[4..8].copy_from_slice(&0x1000_0000u32.to_be_bytes());
        b[8..12].copy_from_slice(&0x4000_0000u32.to_be_bytes());
        b[0x20..0x24].copy_from_slice(&0x0fff_0000u32.to_be_bytes());
    };
    assert_eq!(
        decode(main, &far),
        Err(Refusal::OffsetRange(Field::RingBytes))
    );
    // A ring start offset beyond what a jump can carry.
    let high = |b: &mut [u8; USER_BLOCK_BYTES]| {
        b[0..4].copy_from_slice(&0x4000_0000u32.to_be_bytes());
        b[4..8].copy_from_slice(&0x4000_0400u32.to_be_bytes());
        b[0x20..0x24].copy_from_slice(&0u32.to_be_bytes());
    };
    assert_eq!(
        decode(main, &high),
        Err(Refusal::OffsetRange(Field::RingStart))
    );
    // Depth's record address is checked; other kinds ignore the field.
    assert_eq!(
        decode(RunKind::Depth, &set32(0x48, 0)),
        Err(Refusal::Null(Field::DepthRecord))
    );
    assert_eq!(
        decode(RunKind::Depth, &set32(0x48, DEPTH_RECORD + 2)),
        Err(Refusal::Alignment(Field::DepthRecord))
    );
    assert!(decode(RunKind::Shadow, &set32(0x48, 0)).is_ok());
    assert_eq!(
        RootInput::decode_user_block(main, &[0; USER_BLOCK_BYTES - 1]),
        Err(Refusal::Truncated {
            needed: USER_BLOCK_BYTES,
            available: USER_BLOCK_BYTES - 1
        })
    );
    // A hand-built input whose optional fields do not match its kind.
    let mut odd = input(RunKind::Shadow, cursor, 0);
    odd.reports = Some(ReportPair { a: 1, b: 2 });
    assert_eq!(odd.validate(), Err(Refusal::KindFields));
    assert_eq!(
        StreamTerminal::prepare(odd, parameters(RunKind::Shadow)),
        Err(Refusal::KindFields)
    );
}

#[test]
fn parameters_are_checked_against_the_run() {
    let cursor = RING + 0x400;
    let prepare = |kind: RunKind, p: StreamParameters| {
        StreamTerminal::prepare(input(kind, cursor, 0), p).map(|_| ())
    };
    let main = with_counters();
    for (p, refusal) in [
        (
            StreamParameters {
                chunk_limit: 64,
                ..main
            },
            Refusal::ChunkLimit(64),
        ),
        (
            StreamParameters {
                chunk_limit: 8000,
                ..main
            },
            Refusal::ChunkLimit(8000),
        ),
        (
            StreamParameters {
                wrap_threshold: 127,
                ..main
            },
            Refusal::WrapThreshold(127),
        ),
        (
            StreamParameters {
                wrap_threshold: RING_BYTES - 255,
                ..main
            },
            Refusal::RingTooSmall,
        ),
        (
            StreamParameters {
                wrap_threshold: u32::MAX,
                ..main
            },
            Refusal::RingTooSmall,
        ),
        (
            StreamParameters {
                main_counters: Some([
                    recorded::MAIN_COUNTERS[0],
                    CounterAdd {
                        address: 0x0162_42be,
                        increment: 1000,
                    },
                ]),
                ..main
            },
            Refusal::Alignment(Field::Counter(1)),
        ),
        (
            StreamParameters {
                job_chain_wake: Some(ReadyCountStore {
                    address: 0,
                    value: 5,
                }),
                ..main
            },
            Refusal::Null(Field::JobChainWake),
        ),
        (
            StreamParameters {
                state_limit: u32::MAX,
                ..main
            },
            Refusal::StateLimit(u32::MAX),
        ),
        (
            StreamParameters {
                depth_record: Some(recorded::DEPTH_RECORD),
                ..main
            },
            Refusal::UnexpectedDepthRecord,
        ),
    ] {
        assert_eq!(prepare(RunKind::Main, p), Err(refusal));
    }
    assert_eq!(
        prepare(
            RunKind::Shadow,
            StreamParameters {
                main_counters: Some(recorded::MAIN_COUNTERS),
                ..parameters(RunKind::Shadow)
            }
        ),
        Err(Refusal::UnexpectedCounters)
    );
    assert_eq!(
        prepare(
            RunKind::Depth,
            StreamParameters {
                depth_record: None,
                ..parameters(RunKind::Depth)
            }
        ),
        Err(Refusal::MissingDepthRecord)
    );
    // The smallest accepted ring: the threshold and two chunks.
    let mut b = block(RunKind::Other, RING, 0);
    b[8..12].copy_from_slice(&(recorded::WRAP_THRESHOLD + 256).to_be_bytes());
    let small = RootInput::decode_user_block(RunKind::Other, &b).unwrap();
    assert!(StreamTerminal::prepare(small, parameters(RunKind::Other)).is_ok());
    b[8..12].copy_from_slice(&(recorded::WRAP_THRESHOLD + 128).to_be_bytes());
    let smaller = RootInput::decode_user_block(RunKind::Other, &b).unwrap();
    assert_eq!(
        StreamTerminal::prepare(smaller, parameters(RunKind::Other)),
        Err(Refusal::RingTooSmall)
    );
}

#[test]
fn the_planned_effects_match_the_specified_order() {
    let steps = |kind: RunKind, cursor: u32, p: StreamParameters| -> Vec<Step> {
        StreamTerminal::prepare(input(kind, cursor, 0), p)
            .unwrap()
            .effects()
            .iter()
            .map(Effect::step)
            .collect()
    };
    let wake = |kind| StreamParameters {
        job_chain_wake: Some(recorded::JOB_CHAIN_WAKE),
        ..parameters(kind)
    };
    use Step::*;
    assert_eq!(
        steps(RunKind::Depth, RING_END - 256, wake(RunKind::Depth)),
        vec![
            WatchRing,
            DepthRecordHalfword,
            DepthRecordWord,
            OpeningChunk,
            WrapPut,
            TerminalChunk,
            FinalPut,
            FenceSlot,
            JobChainWake,
            Epoch,
            WriterState
        ]
    );
    assert_eq!(
        steps(RunKind::Main, RING + 0x400, with_counters()),
        vec![
            WatchRing,
            OpeningChunk,
            TerminalChunk,
            FirstCounter,
            SecondCounter,
            FinalPut,
            FenceSlot,
            Epoch,
            WriterState
        ]
    );
}

// Main's closing state and Depth's pair left to the report writer.

/// Synthetic bank offsets: the restore bank, then slots 8 to 16.
const RESTORE_BANK: u32 = 0x0070_0dd0;
fn end_bank(slot: u32) -> u32 {
    0x0070_4000 + 0x100 * slot
}
fn tail() -> MainTail {
    MainTail {
        restore: RESTORE_BANK,
        end_of_main: core::array::from_fn(|i| end_bank(8 + i as u32)),
    }
}
fn with_tail() -> StreamParameters {
    StreamParameters {
        main_tail: Some(tail()),
        ..parameters(RunKind::Main)
    }
}
/// A one-command method write on subchannel 0.
fn method(method: u32, values: &[u32]) -> Vec<u32> {
    [&[((values.len() as u32) << 18) | method][..], values].concat()
}
fn call(bank: u32) -> Vec<u32> {
    vec![bank | 2]
}
/// The specified closing state after the opening marker, one entry per
/// command, written out from the specification
/// (`material-flush-job-v212.md`, "What a skipped run must still produce").
fn closing_commands() -> Vec<Vec<u32>> {
    let r = reports();
    let mut c = vec![
        call(RESTORE_BANK),
        r[..2].to_vec(),
        r[2..].to_vec(),
        method(0x1b4c, &[0]),
        method(0xa68, &[0]),
        call(RESTORE_BANK),
        method(0x324, &[0x0001_0101]),
        method(0x370, &[0xeee0]),
        method(0x314, &[0x0302_0302, 0x0303_0303]),
        method(0xa74, &[1]),
        method(0xa70, &[0]),
        method(0x310, &[1]),
        method(0x304, &[0]),
        method(0x1fec, &[0]),
        method(0x324, &[0x0101_0101]),
        method(0x370, &[0xfff0]),
        method(0xa70, &[1]),
        method(0x310, &[0]),
        method(0x1b6c, &[0]),
        method(0x1bec, &[0]),
    ];
    let reset = |c: &mut Vec<Vec<u32>>| {
        for array in 0..16 {
            c.push(method(0x1740 + 4 * array, &[2]));
        }
    };
    reset(&mut c);
    for slot in [8, 9, 10, 11] {
        c.push(call(end_bank(slot)));
    }
    reset(&mut c);
    for slot in [12, 15, 16, 13, 14] {
        c.push(call(end_bank(slot)));
    }
    c
}
/// The commands `range` of `commands`, then `extra`, as one zero-padded chunk.
fn chunk_of(commands: &[Vec<u32>], range: core::ops::Range<usize>, extra: &[u32]) -> Vec<u32> {
    chunk(&[commands[range].concat(), extra.to_vec()].concat())
}

#[test]
fn an_owned_main_with_banks_writes_its_closing_state_in_order() {
    let g = 2 << 30;
    let cursor = RING + 0x400;
    let (outcome, m) = run(RunKind::Main, cursor, g, with_tail());
    let mut commands = vec![marker(cursor, g).to_vec()];
    commands.extend(closing_commands());
    assert_eq!(commands.len(), 62);
    // Whole commands per 128-byte chunk: 31, 32, 32 and 21 words.
    let splits = [0, 15, 31, 49, 62];
    let body: Vec<Vec<u32>> = splits
        .windows(2)
        .map(|s| chunk_of(&commands, s[0]..s[1], &[]))
        .collect();
    let terminal = cursor + 4 * CHUNK;
    let put = offset(terminal) + 8 + 16;
    let next = terminal + CHUNK;
    let Call::Watch(watch) = m.calls[2] else {
        panic!("the watch comes first");
    };
    assert_eq!(watch.header_address, cursor);
    assert_eq!(
        m.calls[3..],
        [
            Call::Copy(cursor, body[0].clone()),
            Call::Copy(cursor + 128, body[1].clone()),
            Call::Copy(cursor + 256, body[2].clone()),
            Call::Copy(cursor + 384, body[3].clone()),
            Call::Copy(
                terminal,
                chunk(&[&[NOP, 0][..], &marker(terminal + 8, g)].concat())
            ),
            Call::Put(PUT, put),
            Call::Write(FENCES + 4 * 5, put | 2),
            Call::Write(EPOCH, g),
            Call::Copy(STATE, state(next)),
        ]
    );
    // The pair is in the body, not in the opening chunk's first words alone,
    // and appears once.
    let words: Vec<u32> = body.concat();
    assert_eq!(words.iter().filter(|&&w| w == REPORT).count(), 2);
    assert_eq!(
        published(outcome),
        Published {
            next,
            epoch: g,
            put,
            wrapped: false,
            ring_cookie: 77
        }
    );
}

#[test]
fn the_closing_state_wraps_between_whole_commands() {
    let g = 3 << 30;
    // The second chunk is the first with fewer than the threshold's bytes
    // after it.
    let cursor = RING_END - 128 - recorded::WRAP_THRESHOLD;
    let (outcome, m) = run(RunKind::Main, cursor, g, with_tail());
    let mut commands = vec![marker(cursor, g).to_vec()];
    commands.extend(closing_commands());
    // The wrapping chunk keeps five words for its marker and jump: 26 words
    // of commands, then the wrap.
    let second = cursor + 128;
    let wrap_at = second + 4 * 26;
    let wrap = [&marker(wrap_at, g)[..], &[0x2000_0000 | offset(RING)]].concat();
    let wrap_put = offset(wrap_at) + 16;
    let next_generation = 0;
    let terminal = RING + 256;
    let put = offset(terminal) + 8 + 16;
    assert_eq!(
        m.calls[3..],
        [
            Call::Copy(cursor, chunk_of(&commands, 0..15, &[])),
            Call::Copy(second, chunk_of(&commands, 15..28, &wrap)),
            Call::Put(PUT, wrap_put),
            Call::Copy(RING, chunk_of(&commands, 28..46, &[])),
            Call::Copy(RING + 128, chunk_of(&commands, 46..62, &[])),
            Call::Copy(
                terminal,
                chunk(&[&[NOP, 0][..], &marker(terminal + 8, next_generation)].concat())
            ),
            Call::Put(PUT, put),
            Call::Write(FENCES + 4 * 5, put | 2),
            Call::Write(EPOCH, next_generation),
            Call::Copy(STATE, state(terminal + 128)),
        ]
    );
    let published = published(outcome);
    assert!(published.wrapped);
    assert_eq!(published.epoch, next_generation);
    // The wrapped stream needs the ring start's two body chunks and the
    // terminal chunk passed in the new generation.
    let terminal = StreamTerminal::prepare(input(RunKind::Main, cursor, g), with_tail()).unwrap();
    assert!(terminal.reusable(offset(cursor) | g));
    assert!(!terminal.reusable(offset(RING + 300) | g));
    assert!(terminal.reusable(offset(RING + 384) | g));
}

#[test]
fn the_closing_state_names_its_steps() {
    let cursor = RING + 0x400;
    let steps = |p| -> Vec<Step> {
        StreamTerminal::prepare(input(RunKind::Main, cursor, 0), p)
            .unwrap()
            .effects()
            .iter()
            .map(Effect::step)
            .collect()
    };
    use Step::*;
    assert_eq!(
        steps(with_tail()),
        vec![
            WatchRing,
            OpeningChunk,
            BodyChunk,
            BodyChunk,
            BodyChunk,
            TerminalChunk,
            FinalPut,
            FenceSlot,
            Epoch,
            WriterState
        ]
    );
    // A body chunk that fails is final and named.
    let mut m = model(RunKind::Main, cursor, 0);
    m.fail_at = Some(4);
    let outcome = StreamTerminal::prepare(input(RunKind::Main, cursor, 0), with_tail())
        .unwrap()
        .run(&mut m);
    assert_eq!(
        outcome,
        Outcome::Failed(Failure {
            step: BodyChunk,
            completed: 2,
            error: StepError::Io(IoError::Failed),
        })
    );
}

#[test]
fn main_tail_comes_from_the_decoded_setup() {
    use mag_render_behavior::setup::V212MainSetup;
    let user = [0u8; 0x50];
    let references: Vec<u8> = (0..17u32)
        .flat_map(|slot| (0x0070_0000 + 0x40 * slot).to_be_bytes())
        .collect();
    let setup = V212MainSetup::decode(&user, &references).unwrap();
    let tail = MainTail::from_setup(&setup);
    assert_eq!(tail.restore, 0x0070_0000 + 0x40 * 7);
    assert_eq!(
        tail.end_of_main,
        core::array::from_fn(|i| 0x0070_0000 + 0x40 * (8 + i as u32))
    );
}

#[test]
fn depth_leaves_its_pair_to_the_report_writer_when_told() {
    let g = 1 << 30;
    let cursor = RING + 0x400;
    let p = StreamParameters {
        depth_pair: DepthPair::ReportWriter,
        ..parameters(RunKind::Depth)
    };
    let (outcome, m) = run(RunKind::Depth, cursor, g, p);
    let terminal = cursor + 128;
    let put = offset(terminal) + 8 + 16;
    // No report method anywhere in the stream; the marker follows the
    // no-operation directly.
    assert!(
        m.calls
            .contains(&Call::Copy(cursor, chunk(&marker(cursor, g))))
    );
    assert!(m.calls.contains(&Call::Copy(
        terminal,
        chunk(&[&[NOP, 0][..], &marker(terminal + 8, g)].concat())
    )));
    assert!(
        !m.calls
            .iter()
            .any(|c| matches!(c, Call::Copy(at, words) if *at >= RING && words.contains(&REPORT)))
    );
    assert_eq!(published(outcome).put, put);
    // The gate re-arm and the publication are unchanged.
    let steps: Vec<Step> = StreamTerminal::prepare(input(RunKind::Depth, cursor, g), p)
        .unwrap()
        .effects()
        .iter()
        .map(Effect::step)
        .collect();
    assert_eq!(
        steps,
        [
            Step::WatchRing,
            Step::DepthRecordHalfword,
            Step::DepthRecordWord,
            Step::OpeningChunk,
            Step::TerminalChunk,
            Step::FinalPut,
            Step::FenceSlot,
            Step::Epoch,
            Step::WriterState
        ]
    );
}

#[test]
fn closing_banks_and_the_depth_pair_choice_are_checked() {
    let cursor = RING + 0x400;
    let main = input(RunKind::Main, cursor, 0);
    for (slot, bad) in [
        (7u8, 0),
        (7, 0x0070_0dd2),
        (8, 0x1000_0000),
        (16, 0),
        (12, 0xffff_ffff),
    ] {
        let mut t = tail();
        if slot == 7 {
            t.restore = bad;
        } else {
            t.end_of_main[usize::from(slot - 8)] = bad;
        }
        let p = StreamParameters {
            main_tail: Some(t),
            ..parameters(RunKind::Main)
        };
        assert_eq!(
            StreamTerminal::prepare(main, p),
            Err(Refusal::Bank { slot, value: bad })
        );
    }
    for kind in [RunKind::Depth, RunKind::Other, RunKind::Shadow] {
        let p = StreamParameters {
            main_tail: Some(tail()),
            ..parameters(kind)
        };
        assert_eq!(
            StreamTerminal::prepare(input(kind, cursor, 0), p),
            Err(Refusal::UnexpectedMainTail)
        );
    }
    for kind in [RunKind::Main, RunKind::Other, RunKind::Shadow] {
        let p = StreamParameters {
            depth_pair: DepthPair::ReportWriter,
            ..parameters(kind)
        };
        assert_eq!(
            StreamTerminal::prepare(input(kind, cursor, 0), p),
            Err(Refusal::UnexpectedDepthPair)
        );
    }
    // A ring that holds the threshold and two chunks, but not the longer
    // stream.
    let p = StreamParameters {
        wrap_threshold: RING_BYTES - 3 * CHUNK,
        ..with_tail()
    };
    assert_eq!(StreamTerminal::prepare(main, p), Err(Refusal::RingTooSmall));
    assert!(
        StreamTerminal::prepare(
            main,
            StreamParameters {
                main_tail: None,
                ..p
            }
        )
        .is_ok()
    );
}
