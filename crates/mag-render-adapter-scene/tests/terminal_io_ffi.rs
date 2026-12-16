//! Main's terminal transport through the C host table, against a synthetic
//! model ring: guest memory as a byte map, a fence table, the writer state
//! record, and a model of the runtime's ring hand-off (arm records the writer
//! state and the expected header; publish succeeds only while both are as the
//! arm saw them). No game data.
use core::ffi::c_void;
use mag_render_adapter_scene::{
    ring_writer::{PAYLOAD, RingHeader, STAGING},
    terminal_io_ffi::*,
    v212_stream_terminal::RingWatch,
};
use std::collections::BTreeMap;

const RING: u32 = 0x0010_0000;
const RING_BYTES: u32 = 0x8000;
const PUT: u32 = 0x0020_0000;
const REFERENCE: u32 = 0x0020_0004;
const STATE: u32 = 0x0020_0010;
const EPOCH: u32 = 0x0020_0020;
const FENCES: u32 = 0x0020_0040;
const RESERVATION: u32 = 0x0020_0080;
const DESCRIPTORS: u32 = 0x0021_0000;
const INCREMENT: u32 = 0x0020_1000;
const EXCHANGE: u32 = 0x0020_1004;
const FENCE_SLOT: u32 = 5;
const TARGETS: u32 = 0x0030_0000;
const SEMAPHORE_OFFSET: u32 = 0x0004_1d6c;
const RELEASE: u32 = 0x0004_1d74;
const PROGRESS: u32 = 72 << 4;

#[derive(Clone, Debug, PartialEq, Eq)]
enum Call {
    Read(u32),
    Fences(u32),
    Copy(u32, u32),
    Write(u32, u32),
    Cas(u32, u32, u32, bool),
    Arm(RingHeader),
    Publish(u64),
    Put(u32, u32),
    Refused(usize),
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Phase {
    Armed,
    Published,
}
#[derive(Clone, Copy, Debug)]
struct Handoff {
    cookie: u64,
    header: RingHeader,
    state: [u32; 4],
    phase: Phase,
}

#[derive(Default)]
struct Model {
    memory: BTreeMap<u32, u8>,
    calls: Vec<Call>,
    handoffs: Vec<Handoff>,
    consumed: Vec<u64>,
    next_cookie: u64,
    /// Refuse the n-th callback (0-based) with `fail_status`.
    fail_at: Option<usize>,
    fail_status: i32,
    /// Another writer moves the reservation index once.
    reservation_conflict: bool,
    /// The writer state changes between arm and publish.
    move_state_after_copy: bool,
    /// The segment's header word changes between arm and publish.
    corrupt_header_after_copy: bool,
    /// The host reports a stored flag that is neither 0 nor 1.
    bad_stored_flag: bool,
    /// The host arms with a zero cookie.
    zero_cookie: bool,
}
impl Model {
    fn word(&self, address: u32) -> u32 {
        u32::from_be_bytes(core::array::from_fn(|i| {
            *self.memory.get(&(address + i as u32)).unwrap_or(&0)
        }))
    }
    fn set(&mut self, address: u32, value: u32) {
        for (i, byte) in value.to_be_bytes().into_iter().enumerate() {
            self.memory.insert(address + i as u32, byte);
        }
    }
    fn words(&self, address: u32, count: u32) -> Vec<u32> {
        (0..count).map(|i| self.word(address + 4 * i)).collect()
    }
    /// Records the call; returns the injected status when this call fails.
    fn enter(&mut self) -> Option<i32> {
        let index = self.calls.len();
        if self.fail_at == Some(index) {
            self.calls.push(Call::Refused(index));
            return Some(self.fail_status);
        }
        None
    }
    /// The command consumer reaching each published header: consume runs once.
    fn consume(&mut self) {
        let (done, kept) = self
            .handoffs
            .iter()
            .partition::<Vec<Handoff>, _>(|h| h.phase == Phase::Published);
        self.consumed.extend(done.iter().map(|h| h.cookie));
        self.handoffs = kept;
    }
    fn effects(&self) -> usize {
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

fn model<'a>(context: *mut c_void) -> &'a mut Model {
    // SAFETY: every table built here carries a live `Model` as its context.
    unsafe { &mut *context.cast::<Model>() }
}
unsafe extern "C" fn read_word(context: *mut c_void, address: u32, value: *mut u32) -> i32 {
    let m = model(context);
    if let Some(status) = m.enter() {
        return status;
    }
    m.calls.push(Call::Read(address));
    unsafe { *value = m.word(address) };
    0
}
unsafe extern "C" fn read_words(
    context: *mut c_void,
    address: u32,
    words: *mut u32,
    count: u32,
) -> i32 {
    let m = model(context);
    if let Some(status) = m.enter() {
        return status;
    }
    if count != 16 {
        return IO_BOUNDS;
    }
    m.calls.push(Call::Fences(address));
    for (i, word) in m.words(address, count).into_iter().enumerate() {
        unsafe { *words.add(i) = word };
    }
    0
}
unsafe extern "C" fn copy_bytes(
    context: *mut c_void,
    address: u32,
    bytes: *const u8,
    length: u32,
) -> i32 {
    let m = model(context);
    if let Some(status) = m.enter() {
        return status;
    }
    if !address.is_multiple_of(4) || !length.is_multiple_of(4) {
        return IO_BOUNDS;
    }
    m.calls.push(Call::Copy(address, length));
    let bytes = unsafe { core::slice::from_raw_parts(bytes, length as usize) };
    for (i, byte) in bytes.iter().enumerate() {
        m.memory.insert(address + i as u32, *byte);
    }
    if (RING..RING + RING_BYTES).contains(&address) {
        if m.move_state_after_copy {
            let moved = m.word(STATE + 4) + 128;
            m.set(STATE + 4, moved);
        }
        if m.corrupt_header_after_copy {
            m.set(address, 0x0004_0100);
        }
    }
    0
}
unsafe extern "C" fn write_word(context: *mut c_void, address: u32, value: u32) -> i32 {
    let m = model(context);
    if let Some(status) = m.enter() {
        return status;
    }
    m.calls.push(Call::Write(address, value));
    m.set(address, value);
    0
}
unsafe extern "C" fn publish_put(context: *mut c_void, address: u32, value: u32) -> i32 {
    let m = model(context);
    if let Some(status) = m.enter() {
        return status;
    }
    m.calls.push(Call::Put(address, value));
    m.set(address, value);
    0
}
unsafe extern "C" fn compare_exchange(
    context: *mut c_void,
    address: u32,
    expected: u32,
    value: u32,
    observed: *mut u32,
    stored: *mut u32,
) -> i32 {
    let m = model(context);
    if let Some(status) = m.enter() {
        return status;
    }
    if address == RESERVATION && m.reservation_conflict {
        m.reservation_conflict = false;
        let moved = m.word(address) + 1;
        m.set(address, moved);
    }
    let old = m.word(address);
    let store = old == expected;
    if store {
        m.set(address, value);
    }
    m.calls.push(Call::Cas(address, expected, value, store));
    unsafe {
        *observed = old;
        *stored = if m.bad_stored_flag {
            2
        } else {
            u32::from(store)
        };
    }
    0
}
/// The runtime's arm, in our words: a one-argument method header inside the
/// ring; the writer state's current word names the header, which lies inside
/// the state's block; no other live hand-off for the header. It records the
/// four state words and returns a fresh nonzero cookie.
unsafe extern "C" fn arm_ring(
    context: *mut c_void,
    header: *const RingHeader,
    cookie: *mut u64,
) -> i32 {
    let m = model(context);
    unsafe { *cookie = 0 };
    if let Some(status) = m.enter() {
        return status;
    }
    let h = unsafe { *header };
    m.calls.push(Call::Arm(h));
    let end = h.ring_begin + h.ring_bytes;
    if h.header & 0xffff_0003 != 0x0004_0000
        || !h.writer_state_address.is_multiple_of(4)
        || !h.header_address.is_multiple_of(4)
        || h.header_address < h.ring_begin
        || h.header_address + 8 > end
    {
        return IO_BOUNDS;
    }
    let state: [u32; 4] = core::array::from_fn(|i| m.word(h.writer_state_address + 4 * i as u32));
    if state[2] != h.header_address
        || state[0] > h.header_address
        || state[1] < h.header_address + 8
        || state[1] > end
    {
        return IO_STALE;
    }
    if m.handoffs
        .iter()
        .any(|o| o.header.header_address == h.header_address)
    {
        return IO_BUSY;
    }
    if m.zero_cookie {
        return 0;
    }
    m.next_cookie += 1;
    m.handoffs.push(Handoff {
        cookie: m.next_cookie,
        header: h,
        state,
        phase: Phase::Armed,
    });
    unsafe { *cookie = m.next_cookie };
    0
}
/// The runtime's publish, in our words: only an armed cookie, only while the
/// writer state is unchanged since the arm and the header and argument words
/// are the ones the arm expected.
unsafe extern "C" fn publish_ring(context: *mut c_void, cookie: u64) -> i32 {
    let m = model(context);
    if let Some(status) = m.enter() {
        return status;
    }
    m.calls.push(Call::Publish(cookie));
    let Some(index) = m.handoffs.iter().position(|h| h.cookie == cookie) else {
        return IO_STALE;
    };
    let h = m.handoffs[index];
    let state: [u32; 4] =
        core::array::from_fn(|i| m.word(h.header.writer_state_address + 4 * i as u32));
    if h.phase != Phase::Armed
        || state != h.state
        || m.word(h.header.header_address) != h.header.header
        || m.word(h.header.header_address + 4) != h.header.argument
    {
        return IO_STALE;
    }
    m.handoffs[index].phase = Phase::Published;
    0
}

fn table(m: &mut Model) -> TerminalHost {
    TerminalHost {
        abi_version: TERMINAL_HOST_ABI,
        struct_bytes: size_of::<TerminalHost>() as u32,
        context: (m as *mut Model).cast(),
        read_word: Some(read_word),
        read_words: Some(read_words),
        copy_bytes: Some(copy_bytes),
        write_word: Some(write_word),
        compare_exchange: Some(compare_exchange),
        arm_ring: Some(arm_ring),
        publish_ring: Some(publish_ring),
        publish_put: Some(publish_put),
        watch_ring: Some(unwatched),
    }
}

/// Main's v1.0 terminal never watches; a watch here is a test failure.
unsafe extern "C" fn unwatched(_: *mut c_void, _: *const RingWatch, _: *mut u64) -> i32 {
    panic!("the v1.0 Main terminal armed a ring watch")
}

/// A Main setup record at `cursor` in generation `epoch`.
fn input(cursor: u32, epoch: u32, lists: bool) -> MainTerminalInput {
    let mut user = [0u8; 160];
    let mut put = |at: usize, value: u32| user[at..at + 4].copy_from_slice(&value.to_be_bytes());
    for (at, value) in [
        (0, RING),
        (4, cursor),
        (8, RING_BYTES),
        (12, PUT),
        (16, REFERENCE),
        (20, STATE),
        (24, EPOCH),
        (28, epoch),
        (32, RING),
        (40, FENCES),
        (64, RESERVATION),
        (68, DESCRIPTORS),
        (0x68, TARGETS + 0xa00),
        (0x6c, TARGETS + 0xb00),
    ] {
        put(at, value);
    }
    for i in 0..8 {
        put(0x70 + 4 * i, TARGETS + 0x100 * i as u32);
    }
    put(0x90, u32::MAX);
    user[38..40].copy_from_slice(&(FENCE_SLOT as u16).to_be_bytes());
    user[0x30..0x32].copy_from_slice(&3u16.to_be_bytes());
    user[0x4e..0x50].copy_from_slice(&4u16.to_be_bytes());
    user[0x4c] = u8::from(lists);
    MainTerminalInput {
        abi_version: MAIN_TERMINAL_INPUT_ABI,
        struct_bytes: size_of::<MainTerminalInput>() as u32,
        source_user_address: 0x0040_0000,
        source_pass_address: 0x0040_1000,
        user_record: user,
        reference_increment_address: if lists { INCREMENT } else { 0 },
        reference_exchange_address: if lists { EXCHANGE } else { 0 },
        auxiliary_table_address: 0,
        auxiliary_table_count: 0,
        pass_flags: 0,
        step_budget: 256,
        auxiliary_records: core::ptr::null(),
        auxiliary_record_bytes: 0,
        auxiliary_record_count: 0,
    }
}

/// A ring whose writer is at `cursor` in generation `epoch`, with the consumer
/// one generation behind and past the end of the ring (so any span is
/// reusable), and an in-progress own fence after four completed ones.
fn ring(cursor: u32, epoch: u32) -> Model {
    let mut m = Model::default();
    for (address, value) in [
        (STATE, cursor),
        (STATE + 4, cursor + PAYLOAD),
        (STATE + 8, cursor),
        (STATE + 12, u32::MAX),
        (EPOCH, epoch),
        (REFERENCE, previous(epoch) | RING_BYTES),
        (RESERVATION, 4094),
        (INCREMENT, 40),
        (EXCHANGE, 7),
    ] {
        m.set(address, value);
    }
    for slot in 0..FENCE_SLOT {
        m.set(FENCES + 4 * slot, (0x40 * slot) | 2);
    }
    m.set(FENCES + 4 * FENCE_SLOT, 1);
    m
}
fn previous(epoch: u32) -> u32 {
    (((epoch >> 30) + 3) & 3) << 30
}

fn run(m: &mut Model, input: &MainTerminalInput) -> MainTerminalResult {
    mag_render_adapter_core::runtime::enable();
    let host = table(m);
    unsafe { mag_render_adapter_main_terminal(input, &host) }
}

fn label(call: &Call) -> &'static str {
    match call {
        Call::Read(REFERENCE) => "reference",
        Call::Read(INCREMENT) => "read increment",
        Call::Read(EXCHANGE) => "read exchange",
        Call::Read(RESERVATION) => "read reservation",
        Call::Cas(INCREMENT, ..) => "increment",
        Call::Cas(EXCHANGE, ..) => "exchange",
        Call::Cas(RESERVATION, ..) => "reserve",
        Call::Arm(_) => "arm",
        Call::Copy(a, _) if (RING..RING + RING_BYTES).contains(a) => "segment",
        Call::Publish(_) => "publish",
        Call::Fences(FENCES) => "fences",
        Call::Put(PUT, _) => "put",
        Call::Write(a, _) if *a == FENCES + 4 * FENCE_SLOT => "fence",
        Call::Copy(a, 32) if *a >= DESCRIPTORS => "descriptor",
        Call::Write(EPOCH, _) => "epoch",
        Call::Copy(STATE, 16) => "next-writer",
        Call::Refused(_) => "refused",
        other => panic!("unexpected call {other:?}"),
    }
}
fn labels(m: &Model) -> Vec<&'static str> {
    m.calls.iter().map(label).collect()
}

/// Checks the published words of one terminal that started at `cursor` in
/// generation `epoch` and returns its put value (the end of its commands).
fn check_published(
    m: &Model,
    result: MainTerminalResult,
    cursor: u32,
    epoch: u32,
    descriptor: u32,
    put: bool,
) -> u32 {
    let start = cursor - RING;
    let Some(&Call::Copy(_, length)) = m.calls.iter().find(|c| label(c) == "segment") else {
        panic!("no segment");
    };
    let padded_end = start + length;
    let wraps = cursor + length + STAGING + 128 > RING + RING_BYTES;
    // Opening marker, reference operand and report pair.
    assert_eq!(
        m.words(cursor, 4),
        [SEMAPHORE_OFFSET, PROGRESS, RELEASE, (start + 12) | epoch]
    );
    assert_eq!(m.words(cursor + 16, 2), [0x40050, result.reference_value]);
    assert_eq!(
        m.words(cursor + 24, 4),
        [0x41800, 0x0100_0040, 0x41800, 0x0100_0030]
    );
    // Closing marker: the command end is just after it, its release names
    // its own last word in the same generation.
    let fence = m.word(FENCES + 4 * FENCE_SLOT);
    let command_end = fence & !3;
    assert_eq!(fence & 3, 2);
    assert_eq!(
        m.words(RING + command_end - 16, 4),
        [
            SEMAPHORE_OFFSET,
            PROGRESS,
            RELEASE,
            (command_end - 4) | epoch
        ]
    );
    // Slot 0 runs on in the ring and jumps to the ring start only on a wrap.
    let after = m.word(RING + command_end);
    assert_eq!(after, if wraps { 0x2000_0000 } else { 0 });
    let (next, next_epoch) = if wraps {
        (RING, (((epoch >> 30) + 1) & 3) << 30)
    } else {
        (cursor + length, epoch)
    };
    assert_eq!((result.cursor, result.epoch), (next, next_epoch));
    assert_eq!(m.word(EPOCH), next_epoch);
    assert_eq!(
        m.words(STATE, 4),
        [next, next + PAYLOAD, next, u32::MAX],
        "next-writer record"
    );
    if put {
        assert_eq!(m.word(PUT), command_end);
    }
    let reference = m.word(REFERENCE);
    assert_eq!(
        m.words(DESCRIPTORS + 32 * descriptor, 8),
        [
            start | 0x4000_0000 | (epoch >> 2),
            padded_end | (u32::from(wraps) << 28),
            padded_end | (FENCE_SLOT << 28),
            (next - RING) | 0xb000_0000 | (u32::from(put) << 30),
            reference,
            u32::MAX,
            if put { command_end } else { u32::MAX },
            command_end,
        ]
    );
    command_end
}

const ORDER: [&str; 17] = [
    "reference",
    "read increment",
    "increment",
    "read exchange",
    "exchange",
    "reference",
    "arm",
    "segment",
    "publish",
    "fences",
    "put",
    "fence",
    "read reservation",
    "reserve",
    "descriptor",
    "epoch",
    "next-writer",
];

#[test]
fn publishes_markers_put_descriptor_epoch_and_next_writer_in_order() {
    let cursor = RING + 0x1000;
    let epoch = 1 << 30;
    let mut m = ring(cursor, epoch);
    let result = run(&mut m, &input(cursor, epoch, true));
    assert_eq!((result.status, result.error), (TERMINAL_PUBLISHED, 0));
    assert_eq!((result.has_reference, result.reference_value), (1, 41));
    assert_eq!((m.word(INCREMENT), m.word(EXCHANGE)), (41, 41));
    assert_eq!(labels(&m), ORDER);
    let Call::Arm(header) = m.calls[6] else {
        unreachable!()
    };
    assert_eq!(
        header,
        RingHeader {
            writer_state_address: STATE,
            ring_begin: RING,
            ring_bytes: RING_BYTES,
            header_address: cursor,
            header: SEMAPHORE_OFFSET,
            argument: PROGRESS,
        }
    );
    assert_eq!(result.ring_cookie, 1);
    assert_eq!(m.handoffs[0].phase, Phase::Published);
    let end = check_published(&m, result, cursor, epoch, 4094, true);
    assert_eq!(m.calls[10], Call::Put(PUT, end));
    assert_eq!(m.word(RESERVATION), 4095);
}

#[test]
fn an_older_writer_in_progress_keeps_the_put_word() {
    let cursor = RING + 0x1000;
    let mut m = ring(cursor, 0);
    m.set(FENCES + 8, 0x80 | 1);
    let result = run(&mut m, &input(cursor, 0, true));
    assert_eq!(result.status, TERMINAL_PUBLISHED);
    let order = labels(&m);
    assert_eq!(
        &order[9..],
        ["fences", "fence", "fence"]
            .iter()
            .chain(&ORDER[12..])
            .copied()
            .collect::<Vec<_>>()
    );
    assert_eq!(m.word(PUT), 0);
    check_published(&m, result, cursor, 0, 4094, false);
}

#[test]
fn a_wrap_restarts_at_the_ring_start_in_the_next_generation() {
    // The last position that still fits one staging span: this segment wraps,
    // generation 3 wraps to 0, and the next terminal starts at the ring start.
    let cursor = RING + RING_BYTES - (STAGING + 128);
    let epoch = 3 << 30;
    let mut m = ring(cursor, epoch);
    m.reservation_conflict = true;
    let first = run(&mut m, &input(cursor, epoch, true));
    assert_eq!(first.status, TERMINAL_PUBLISHED);
    assert_eq!((first.cursor, first.epoch), (RING, 0));
    // Another writer took entry 4094 first; this one retried and got 4095.
    check_published(&m, first, cursor, epoch, 4095, true);
    assert_eq!(m.word(RESERVATION), 0);

    // The consumer reaches the header (consume runs once), finishes the
    // generation-3 span, and the next terminal begins in generation 0.
    m.consume();
    assert_eq!(m.consumed, [first.ring_cookie]);
    m.set(REFERENCE, (3 << 30) | 0x6000);
    m.set(FENCES + 4 * FENCE_SLOT, 1);
    m.calls.clear();
    let next = input(m.word(STATE), m.word(EPOCH), true);
    let second = run(&mut m, &next);
    assert_eq!(second.status, TERMINAL_PUBLISHED);
    assert_eq!(labels(&m), ORDER);
    assert_eq!(second.reference_value, 42);
    assert_eq!(second.ring_cookie, first.ring_cookie + 1);
    check_published(&m, second, RING, 0, 0, true);
    assert_eq!(second.epoch, 0);
}

#[test]
fn a_new_generation_span_waits_for_the_consumer_without_any_effect() {
    let cursor = RING;
    let mut m = ring(cursor, 2 << 30);
    // The consumer is still in generation 1 short of this span's end.
    m.set(REFERENCE, (1 << 30) | 0x40);
    let before = m.memory.clone();
    let mut request = input(cursor, 2 << 30, true);
    assert_eq!(run(&mut m, &request).status, TERMINAL_WAITING);
    assert_eq!(labels(&m), ["reference"]);
    assert_eq!(m.memory, before);
    // Without lists the job waits in the writer: still no effect.
    request = input(cursor, 2 << 30, false);
    m.calls.clear();
    assert_eq!(run(&mut m, &request).status, TERMINAL_WAITING);
    assert!(m.calls.iter().all(|c| label(c) == "reference"));
    assert_eq!((m.memory == before, m.handoffs.len()), (true, 0));
    // Once the consumer passes the end, the same input publishes.
    m.set(REFERENCE, (1 << 30) | RING_BYTES);
    m.calls.clear();
    assert_eq!(run(&mut m, &request).status, TERMINAL_PUBLISHED);
}

/// Refuses each callback of a complete run in turn. Before the first possible
/// effect the job declines and guest memory is untouched; from it on the
/// failure is final. Either way no callback follows the refused one.
#[test]
fn a_refused_callback_stops_every_later_callback() {
    for lists in [true, false] {
        let cursor = RING + 0x1000;
        let mut reference = ring(cursor, 0);
        assert_eq!(
            run(&mut reference, &input(cursor, 0, lists)).status,
            TERMINAL_PUBLISHED
        );
        let order = labels(&reference);
        assert_eq!(order.len(), if lists { 17 } else { 13 });
        // The reference increment counts as a possible effect once attempted;
        // without lists the first is a successful arm.
        let first_effect = if lists {
            order.iter().position(|l| *l == "increment").unwrap()
        } else {
            order.iter().position(|l| *l == "arm").unwrap() + 1
        };
        let arm = order.iter().position(|l| *l == "arm").unwrap();
        let publish = order.iter().position(|l| *l == "publish").unwrap();
        for (index, name) in order.iter().enumerate() {
            let mut m = ring(cursor, 0);
            m.fail_at = Some(index);
            m.fail_status = IO_FAILED;
            let before = m.memory.clone();
            let result = run(&mut m, &input(cursor, 0, lists));
            let context = format!("lists={lists} index={index} ({name})");
            assert_eq!(m.calls.len(), index + 1, "{context}");
            assert_eq!(m.calls[index], Call::Refused(index), "{context}");
            assert_eq!(result.error, detail::IO + 3, "{context}");
            assert_eq!(result.ring_cookie, 0, "{context}");
            if index < first_effect {
                assert_eq!(result.status, TERMINAL_DECLINED, "{context}");
                assert_eq!(m.memory, before, "{context}");
                assert_eq!(m.effects(), 0, "{context}");
                assert!(m.handoffs.is_empty(), "{context}");
            } else {
                assert_eq!(result.status, TERMINAL_FAILED, "{context}");
            }
            // A hand-off armed but never published is left for the host to
            // cancel; a published one belongs to the consumer.
            let armed = m.handoffs.iter().any(|h| h.phase == Phase::Armed);
            assert_eq!(armed, index > arm && index <= publish, "{context}");
        }
    }
}

#[test]
fn statuses_map_to_their_io_errors() {
    for (status, error) in [
        (IO_BOUNDS, detail::IO + 1),
        (IO_STALE, detail::IO),
        (IO_BUSY, detail::IO + 2),
        (IO_FAILED, detail::IO + 3),
        (-2, detail::IO + 3),
        (7, detail::IO + 3),
    ] {
        let mut m = ring(RING, 0);
        m.fail_at = Some(0);
        m.fail_status = status;
        let result = run(&mut m, &input(RING, 0, true));
        assert_eq!(
            (result.status, result.error),
            (TERMINAL_DECLINED, error),
            "status {status}"
        );
    }
}

#[test]
fn publish_refuses_a_changed_writer_state_or_header() {
    for state in [true, false] {
        let mut m = ring(RING, 0);
        m.move_state_after_copy = state;
        m.corrupt_header_after_copy = !state;
        let result = run(&mut m, &input(RING, 0, false));
        assert_eq!((result.status, result.error), (TERMINAL_FAILED, detail::IO));
        assert_eq!(labels(&m).last(), Some(&"publish"));
        assert_eq!(m.handoffs[0].phase, Phase::Armed);
        assert_eq!(m.word(PUT), 0);
    }
}

#[test]
fn arm_refuses_a_writer_state_that_does_not_name_the_header() {
    let mut m = ring(RING, 0);
    m.set(STATE + 8, RING + 0x80);
    let before = m.memory.clone();
    let result = run(&mut m, &input(RING, 0, false));
    assert_eq!(
        (result.status, result.error),
        (TERMINAL_DECLINED, detail::IO)
    );
    assert_eq!((m.memory == before, m.handoffs.len()), (true, 0));
}

#[test]
fn a_fabricated_arm_token_or_stored_flag_is_a_failure() {
    let mut m = ring(RING, 0);
    m.zero_cookie = true;
    let result = run(&mut m, &input(RING, 0, false));
    assert_eq!(
        (result.status, result.error),
        (TERMINAL_DECLINED, detail::IO + 3)
    );
    assert_eq!(labels(&m), ["reference", "reference", "arm"]);

    let mut m = ring(RING, 0);
    m.bad_stored_flag = true;
    let result = run(&mut m, &input(RING, 0, true));
    assert_eq!(
        (result.status, result.error),
        (TERMINAL_FAILED, detail::IO + 3)
    );
    assert_eq!(labels(&m).last(), Some(&"increment"));
}

#[test]
fn a_spent_step_budget_after_an_effect_is_final() {
    let mut m = ring(RING, 0);
    let mut request = input(RING, 0, true);
    request.step_budget = 3;
    let result = run(&mut m, &request);
    assert_eq!(
        (result.status, result.error),
        (TERMINAL_FAILED, detail::BUDGET)
    );
    assert_eq!(m.word(INCREMENT), 41);
}

#[test]
fn refused_tables_and_inputs_make_no_call() {
    let request = input(RING, 0, true);
    let cases: [fn(&mut TerminalHost); 13] = [
        |t| t.abi_version = 1,
        |t| t.abi_version = 3,
        |t| t.struct_bytes -= 8,
        |t| t.struct_bytes += 8,
        |t| t.read_word = None,
        |t| t.read_words = None,
        |t| t.copy_bytes = None,
        |t| t.write_word = None,
        |t| t.compare_exchange = None,
        |t| t.arm_ring = None,
        |t| t.publish_ring = None,
        |t| t.publish_put = None,
        |t| t.watch_ring = None,
    ];
    mag_render_adapter_core::runtime::enable();
    for (index, change) in cases.into_iter().enumerate() {
        let mut m = ring(RING, 0);
        let mut host = table(&mut m);
        change(&mut host);
        let result = unsafe { mag_render_adapter_main_terminal(&request, &host) };
        assert_eq!(
            (result.status, result.error),
            (TERMINAL_DECLINED, detail::TABLE),
            "case {index}"
        );
        assert!(m.calls.is_empty(), "case {index}");
    }
    let mut m = ring(RING, 0);
    let host = table(&mut m);
    let null = unsafe { mag_render_adapter_main_terminal(&request, core::ptr::null()) };
    assert_eq!(
        (null.status, null.error),
        (TERMINAL_DECLINED, detail::TABLE)
    );
    let null = unsafe { mag_render_adapter_main_terminal(core::ptr::null(), &host) };
    assert_eq!(
        (null.status, null.error),
        (TERMINAL_DECLINED, detail::INPUT)
    );
    static RECORDS: [u8; 8] = [0; 8];
    let changes: [fn(&mut MainTerminalInput); 5] = [
        |i| i.abi_version = 2,
        |i| i.struct_bytes -= 8,
        |i| i.step_budget = 0,
        |i| i.step_budget = STEP_BUDGET_LIMIT + 1,
        |i| i.auxiliary_records = RECORDS.as_ptr(),
    ];
    for change in changes {
        let mut bad = request;
        change(&mut bad);
        if !bad.auxiliary_records.is_null() {
            // More records than the table holds.
            bad.auxiliary_record_bytes = 8;
            bad.auxiliary_record_count = 2;
        }
        let result = unsafe { mag_render_adapter_main_terminal(&bad, &host) };
        assert_eq!(
            (result.status, result.error),
            (TERMINAL_DECLINED, detail::INPUT)
        );
    }
    // A record the writer refuses (a nonzero writer slot) is declined too.
    let mut bad = request;
    bad.user_record[36..38].copy_from_slice(&1u16.to_be_bytes());
    let result = unsafe { mag_render_adapter_main_terminal(&bad, &host) };
    assert_eq!(
        (result.status, result.error),
        (TERMINAL_DECLINED, detail::WRITER)
    );
    assert!(m.calls.is_empty());
}
