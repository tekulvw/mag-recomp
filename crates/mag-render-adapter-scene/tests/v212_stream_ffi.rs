//! The 2.12 stream terminal through its C entry points and the host table,
//! against a synthetic model ring: guest words in a map, a fence table and a
//! model of the runtime's ring watch (one watch per header; it reads nothing).
//! No game data.
use core::ffi::c_void;
use mag_render_adapter_scene::{
    ring_writer::RingHeader,
    terminal_io_ffi::{
        IO_BUSY, TERMINAL_DECLINED, TERMINAL_FAILED, TERMINAL_HOST_ABI, TERMINAL_PUBLISHED,
        TERMINAL_WAITING, TerminalHost,
    },
    v212_stream_ffi::*,
    v212_stream_terminal::{RingWatch, USER_BLOCK_BYTES, recorded},
};
use std::collections::BTreeMap;

const BASE: u32 = 0x0008_0000;
const RING: u32 = 0x0010_0000;
const RING_BYTES: u32 = 0x0001_0000;
const PUT: u32 = 0x0020_0000;
const REFERENCE: u32 = 0x0020_0004;
const STATE: u32 = 0x0020_0010;
const EPOCH: u32 = 0x0020_0020;
const FENCES: u32 = 0x0020_0080;
const MAIN_SLOT: u16 = 2;

#[derive(Clone, Debug, PartialEq, Eq)]
enum Call {
    Read(u32),
    Fences(u32),
    Copy(u32, u32),
    Write(u32, u32),
    Cas(u32),
    Watch(RingWatch),
    Put(u32, u32),
    Refused(usize),
}

#[derive(Default)]
struct Model {
    memory: BTreeMap<u32, u32>,
    calls: Vec<Call>,
    fail_at: Option<usize>,
    watched: Vec<u32>,
}
impl Model {
    fn word(&self, address: u32) -> u32 {
        *self.memory.get(&address).unwrap_or(&0)
    }
    fn set(&mut self, address: u32, value: u32) {
        self.memory.insert(address, value);
    }
    /// The callback's status: 0, or the refusal of the n-th callback.
    fn enter(&mut self) -> i32 {
        let index = self.calls.len();
        if self.fail_at == Some(index) {
            self.calls.push(Call::Refused(index));
            return IO_BUSY;
        }
        0
    }
}
fn model<'a>(context: *mut c_void) -> &'a mut Model {
    // SAFETY: every table below is built over a live `Model`.
    unsafe { &mut *context.cast::<Model>() }
}
unsafe extern "C" fn read_word(context: *mut c_void, address: u32, value: *mut u32) -> i32 {
    let m = model(context);
    let status = m.enter();
    if status == 0 {
        m.calls.push(Call::Read(address));
        // SAFETY: the entry point passes a live local.
        unsafe { *value = m.word(address) };
    }
    status
}
unsafe extern "C" fn read_words(
    context: *mut c_void,
    address: u32,
    words: *mut u32,
    count: u32,
) -> i32 {
    let m = model(context);
    let status = m.enter();
    if status == 0 {
        m.calls.push(Call::Fences(address));
        for i in 0..count {
            // SAFETY: the entry point passes `count` writable words.
            unsafe { *words.add(i as usize) = m.word(address + 4 * i) };
        }
    }
    status
}
unsafe extern "C" fn copy_bytes(
    context: *mut c_void,
    address: u32,
    bytes: *const u8,
    length: u32,
) -> i32 {
    let m = model(context);
    let status = m.enter();
    if status == 0 {
        // SAFETY: the entry point passes `length` readable bytes.
        let bytes = unsafe { core::slice::from_raw_parts(bytes, length as usize) };
        for (i, word) in bytes.as_chunks::<4>().0.iter().enumerate() {
            m.set(address + 4 * i as u32, u32::from_be_bytes(*word));
        }
        m.calls.push(Call::Copy(address, length));
    }
    status
}
unsafe extern "C" fn write_word(context: *mut c_void, address: u32, value: u32) -> i32 {
    let m = model(context);
    let status = m.enter();
    if status == 0 {
        m.set(address, value);
        m.calls.push(Call::Write(address, value));
    }
    status
}
unsafe extern "C" fn publish_put(context: *mut c_void, address: u32, value: u32) -> i32 {
    let m = model(context);
    let status = m.enter();
    if status == 0 {
        m.set(address, value);
        m.calls.push(Call::Put(address, value));
    }
    status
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
    let status = m.enter();
    if status == 0 {
        let old = m.word(address);
        if old == expected {
            m.set(address, value);
        }
        m.calls.push(Call::Cas(address));
        // SAFETY: the entry point passes live locals.
        unsafe {
            *observed = old;
            *stored = u32::from(old == expected);
        }
    }
    status
}
unsafe extern "C" fn arm_ring(_: *mut c_void, _: *const RingHeader, _: *mut u64) -> i32 {
    panic!("the 2.12 terminal never uses the source-owned ring arm")
}
unsafe extern "C" fn publish_ring(_: *mut c_void, _: u64) -> i32 {
    panic!("the 2.12 terminal never uses the source-owned ring arm")
}
unsafe extern "C" fn watch_ring(
    context: *mut c_void,
    watch: *const RingWatch,
    cookie: *mut u64,
) -> i32 {
    let m = model(context);
    let status = m.enter();
    if status != 0 {
        return status;
    }
    // SAFETY: the entry point passes live locals.
    let watch = unsafe { *watch };
    m.calls.push(Call::Watch(watch));
    if m.watched.contains(&watch.header_address) {
        return IO_BUSY;
    }
    m.watched.push(watch.header_address);
    // SAFETY: as above.
    unsafe { *cookie = 90 + m.watched.len() as u64 };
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
        watch_ring: Some(watch_ring),
    }
}

fn block(cursor: u32, slot: u16) -> [u8; USER_BLOCK_BYTES] {
    let mut b = [0u8; USER_BLOCK_BYTES];
    let mut put32 = |at: usize, value: u32| b[at..at + 4].copy_from_slice(&value.to_be_bytes());
    for (at, value) in [
        (0x00, RING),
        (0x04, cursor),
        (0x08, RING_BYTES),
        (0x0c, PUT),
        (0x10, REFERENCE),
        (0x14, STATE),
        (0x18, EPOCH),
        (0x1c, 0),
        (0x20, BASE),
        (0x28, FENCES),
    ] {
        put32(at, value);
    }
    b[0x26..0x28].copy_from_slice(&slot.to_be_bytes());
    b[0x30..0x32].copy_from_slice(&0x8016u16.to_be_bytes());
    b[0x4c..0x4e].copy_from_slice(&0x8001u16.to_be_bytes());
    b
}
/// An owned Main: a ring watch, no counters.
fn main_input(cursor: u32) -> V212StreamInput {
    V212StreamInput {
        abi_version: V212_STREAM_INPUT_ABI,
        struct_bytes: size_of::<V212StreamInput>() as u32,
        kind: RUN_MAIN,
        flags: FLAG_WATCH,
        user_block: block(cursor, MAIN_SLOT),
        chunk_limit: recorded::CHUNK_LIMIT,
        wrap_threshold: recorded::WRAP_THRESHOLD,
        state_limit: recorded::STATE_LIMIT,
        max_flips: 6,
        job_chain_wake: [0; 2],
        main_counters: [0; 4],
        depth_record_halfword: 0,
        depth_record_word: 0,
        main_tail: [0; 10],
    }
}
/// Every earlier slot done, Main's own slot in progress at the cursor, the
/// consumer at the cursor.
fn ring(cursor: u32) -> Model {
    let mut m = Model::default();
    for slot in 0..u32::from(MAIN_SLOT) {
        m.set(FENCES + 4 * slot, 0x40 | 2);
    }
    m.set(FENCES + 4 * u32::from(MAIN_SLOT), (cursor - BASE) | 1);
    m.set(REFERENCE, cursor - BASE);
    m
}
fn run(m: &mut Model, input: &V212StreamInput) -> V212StreamResult {
    mag_render_adapter_core::runtime::enable();
    let host = table(m);
    unsafe { mag_render_adapter_v212_stream_terminal(input, &host) }
}

#[test]
fn main_publishes_through_the_host_table_with_a_ring_watch() {
    let cursor = RING + 0x400;
    let mut m = ring(cursor);
    let result = run(&mut m, &main_input(cursor));
    let terminal = cursor + 128;
    let put = terminal - BASE + 24;
    assert_eq!(
        result,
        V212StreamResult {
            status: TERMINAL_PUBLISHED,
            detail: detail::NONE,
            step: 0,
            completed: 0,
            next: terminal + 128,
            epoch: 0,
            put,
            wrapped: 0,
            ring_cookie: 91,
        }
    );
    assert_eq!(
        m.calls[2],
        Call::Watch(RingWatch {
            writer_state_address: STATE,
            ring_begin: RING,
            ring_bytes: RING_BYTES,
            header_address: cursor,
            header: 0x0004_1d6c,
            argument: 0x480,
            tail: [0x0004_1d74, cursor - BASE + 12],
            tail_mask: [u32::MAX; 2],
            max_flips: 6,
        })
    );
    assert_eq!(m.word(PUT), put);
    assert_eq!(m.word(FENCES + 4 * u32::from(MAIN_SLOT)), put | 2);
    assert_eq!(m.word(STATE), terminal + 128);
}

#[test]
fn waits_refusals_and_failures_are_reported_with_their_step() {
    let cursor = RING + 0x400;
    // An earlier slot still in progress: wait, nothing written.
    let mut m = ring(cursor);
    m.set(FENCES + 4, 0x40 | 1);
    let result = run(&mut m, &main_input(cursor));
    assert_eq!(
        (result.status, result.detail, result.completed),
        (TERMINAL_WAITING, detail::WAIT_FENCE, 1)
    );
    assert_eq!(m.calls.len(), 2);
    // The consumer has not reached the span in this generation.
    let mut m = ring(cursor);
    m.set(REFERENCE, (cursor - BASE + 0x80) | (3 << 30));
    let result = run(&mut m, &main_input(cursor));
    assert_eq!(
        (result.status, result.detail),
        (TERMINAL_WAITING, detail::WAIT_REFERENCE)
    );
    // A refused watch declines at its step.
    let mut m = ring(cursor);
    m.watched.push(cursor);
    let result = run(&mut m, &main_input(cursor));
    assert_eq!(
        (result.status, result.detail, result.step),
        (TERMINAL_DECLINED, detail::IO + 2, step_code_of_watch())
    );
    // A failure after the watch is final, and names how far it got.
    let mut m = ring(cursor);
    m.fail_at = Some(4);
    let result = run(&mut m, &main_input(cursor));
    assert_eq!(
        (
            result.status,
            result.detail,
            result.step,
            result.completed,
            result.ring_cookie
        ),
        (
            TERMINAL_FAILED,
            detail::IO + 2,
            step_code_of_watch() + 5,
            2,
            0
        )
    );
    // A writer slot other than 0 is refused before any call.
    let mut m = ring(cursor);
    let mut input = main_input(cursor);
    input.user_block[0x25] = 1;
    let result = run(&mut m, &input);
    assert_eq!(
        (result.status, result.detail),
        (TERMINAL_DECLINED, detail::REFUSAL + 1)
    );
    assert!(m.calls.is_empty());
}

fn step_code_of_watch() -> u32 {
    3
}

#[test]
fn malformed_inputs_and_tables_make_no_call() {
    let cursor = RING + 0x400;
    let changes: [fn(&mut V212StreamInput); 7] = [
        // A version-1 record (before the closing banks) is refused.
        |i| i.abi_version = 1,
        |i| i.struct_bytes -= 4,
        |i| i.kind = 4,
        |i| i.flags |= 64,
        |i| {
            i.flags |= FLAG_JOB_CHAIN_WAKE;
            i.job_chain_wake = [0x1578_010a, 0x100];
        },
        |i| i.max_flips = 0,
        |i| {
            i.flags |= FLAG_DEPTH_RECORD;
            i.depth_record_halfword = 0x1_0000;
        },
    ];
    let expected = [
        detail::INPUT,
        detail::INPUT,
        detail::INPUT,
        detail::INPUT,
        detail::INPUT,
        detail::REFUSAL + 14,
        detail::INPUT,
    ];
    for (change, expected) in changes.into_iter().zip(expected) {
        let mut m = ring(cursor);
        let mut input = main_input(cursor);
        change(&mut input);
        let result = run(&mut m, &input);
        assert_eq!(
            (result.status, result.detail),
            (TERMINAL_DECLINED, expected)
        );
        assert!(m.calls.is_empty());
    }
    let mut m = ring(cursor);
    let mut host = table(&mut m);
    host.watch_ring = None;
    let result = unsafe { mag_render_adapter_v212_stream_terminal(&main_input(cursor), &host) };
    assert_eq!(
        (result.status, result.detail),
        (TERMINAL_DECLINED, detail::TABLE)
    );
    let null = unsafe { mag_render_adapter_v212_stream_terminal(core::ptr::null(), &host) };
    assert_eq!(
        (null.status, null.detail),
        (TERMINAL_DECLINED, detail::TABLE)
    );
    assert!(m.calls.is_empty());
}

#[test]
fn counters_and_a_wake_are_applied_when_given() {
    let cursor = RING + 0x400;
    let [a, b] = recorded::MAIN_COUNTERS;
    let mut input = main_input(cursor);
    input.flags |= FLAG_MAIN_COUNTERS | FLAG_JOB_CHAIN_WAKE;
    input.main_counters = [a.address, a.increment, b.address, b.increment];
    input.job_chain_wake = [0x1578_010a, 5];
    let mut m = ring(cursor);
    m.set(a.address, 7);
    m.set(b.address, 2);
    m.set(0x1578_0108, 0x0102_0304);
    let result = run(&mut m, &input);
    assert_eq!(result.status, TERMINAL_PUBLISHED);
    assert_eq!((m.word(a.address), m.word(b.address)), (8, 1002));
    assert_eq!(m.word(0x1578_0108), 0x0102_0504);
}

#[test]
fn depth_waits_for_its_gate_through_the_c_abi() {
    const RECORD: u32 = 0x0020_0200;
    let cursor = RING + 0x400;
    let mut user_block = block(cursor, 0);
    user_block[0x48..0x4c].copy_from_slice(&RECORD.to_be_bytes());
    let input = V212StreamInput {
        kind: RUN_DEPTH,
        flags: FLAG_DEPTH_RECORD,
        user_block,
        depth_record_halfword: 0xffff,
        depth_record_word: 0,
        ..main_input(cursor)
    };
    let mut m = Model::default();
    m.set(FENCES, (cursor - BASE) | 1);
    m.set(REFERENCE, cursor - BASE);
    m.set(RECORD + 4, 0x0002_0605);
    m.set(RECORD + 8, 5);
    let result = run(&mut m, &input);
    assert_eq!(
        (result.status, result.detail, result.completed),
        (TERMINAL_WAITING, detail::WAIT_DEPTH_GATE, 2)
    );
    assert_eq!(m.word(RECORD + 4), 0x0002_0605);
    // Open: re-armed and published.
    m.set(RECORD + 4, 0x0000_0605);
    let result = run(&mut m, &input);
    assert_eq!(result.status, TERMINAL_PUBLISHED);
    assert_eq!((m.word(RECORD + 4), m.word(RECORD + 8)), (0xffff_0605, 0));
}

#[test]
fn the_root_input_decodes_without_a_host() {
    mag_render_adapter_core::runtime::enable();
    let cursor = RING + 0x400;
    let block = block(cursor, 4);
    let mut view = V212RootInputView::default();
    let status =
        unsafe { mag_render_adapter_v212_root_input(RUN_MAIN, block.as_ptr(), 0x50, &mut view) };
    assert_eq!(status, 0);
    assert_eq!(
        view,
        V212RootInputView {
            abi_version: V212_ROOT_INPUT_ABI,
            struct_bytes: size_of::<V212RootInputView>() as u32,
            kind: RUN_MAIN,
            refusal: 0,
            ring_start: RING,
            cursor,
            ring_bytes: RING_BYTES,
            put_address: PUT,
            reference_address: REFERENCE,
            state_address: STATE,
            epoch_address: EPOCH,
            epoch: 0,
            address_base: BASE,
            writer_slot: 0,
            fence_slot: 4,
            fence_table_address: FENCES,
            has_reports: 1,
            report_a: 0x8016,
            report_b: 0x8001,
            has_depth_record: 0,
            depth_record_address: 0,
        }
    );
    // Too short, and a cursor outside the ring.
    let status =
        unsafe { mag_render_adapter_v212_root_input(RUN_MAIN, block.as_ptr(), 0x4c, &mut view) };
    assert_eq!(status, detail::REFUSAL);
    assert_eq!((view.refusal, view.cursor), (detail::REFUSAL, 0));
    let outside = self::block(RING + RING_BYTES, 4);
    let status =
        unsafe { mag_render_adapter_v212_root_input(RUN_MAIN, outside.as_ptr(), 0x50, &mut view) };
    assert_eq!(status, detail::REFUSAL + 6);
    let status = unsafe { mag_render_adapter_v212_root_input(9, block.as_ptr(), 0x50, &mut view) };
    assert_eq!(status, detail::INPUT);
    let status =
        unsafe { mag_render_adapter_v212_root_input(RUN_MAIN, core::ptr::null(), 0x50, &mut view) };
    assert_eq!(status, detail::INPUT);
}

#[test]
fn main_closing_banks_cross_the_c_abi() {
    let cursor = RING + 0x400;
    let mut input = main_input(cursor);
    input.flags |= FLAG_MAIN_TAIL;
    // The restore bank, then slots 8 to 16.
    input.main_tail = core::array::from_fn(|i| 0x0070_0000 + 0x100 * i as u32);
    let mut m = ring(cursor);
    let result = run(&mut m, &input);
    assert_eq!(
        (result.status, result.detail),
        (TERMINAL_PUBLISHED, detail::NONE)
    );
    // Four body chunks, then the terminal chunk.
    let terminal = cursor + 4 * 128;
    assert_eq!(result.next, terminal + 128);
    assert_eq!(result.put, terminal - BASE + 24);
    // The restore call follows the opening marker, then the report pair.
    assert_eq!(m.word(cursor + 16), 0x0070_0002);
    assert_eq!(m.word(cursor + 20), 0x0004_1800);
    assert_eq!(m.word(cursor + 24), 0x0100_0000 | (0x8001 << 4));
    // The last command is the call of slot 14 (main_tail[7]).
    let last = cursor + 3 * 128 + 4 * 20;
    assert_eq!(m.word(last), 0x0070_0702);
    assert_eq!(m.word(last + 4), 0);
    assert_eq!(m.word(terminal), 0x0004_0100);

    // Refusals: a bad bank, banks on another run, the report writer for a
    // run other than Depth.
    let changes: [fn(&mut V212StreamInput); 3] = [
        |i| i.main_tail[3] = 0x0070_0001,
        |i| i.kind = RUN_SHADOW,
        |i| i.flags |= FLAG_DEPTH_PAIR_BY_WRITER,
    ];
    for (change, code) in changes.into_iter().zip([20, 21, 22]) {
        let mut changed = input;
        change(&mut changed);
        let mut m = ring(cursor);
        let result = run(&mut m, &changed);
        assert_eq!(
            (result.status, result.detail),
            (TERMINAL_DECLINED, detail::REFUSAL + code)
        );
        assert!(m.calls.is_empty());
    }
}

#[test]
fn depth_leaves_its_pair_to_the_report_writer_through_the_c_abi() {
    const RECORD: u32 = 0x0020_0200;
    let cursor = RING + 0x400;
    let mut user_block = block(cursor, 0);
    user_block[0x48..0x4c].copy_from_slice(&RECORD.to_be_bytes());
    let depth = |flags| V212StreamInput {
        kind: RUN_DEPTH,
        flags: FLAG_DEPTH_RECORD | flags,
        user_block,
        depth_record_halfword: 0xffff,
        depth_record_word: 0,
        ..main_input(cursor)
    };
    let terminal = cursor + 128;
    for (flags, pair) in [(0, true), (FLAG_DEPTH_PAIR_BY_WRITER, false)] {
        let mut m = Model::default();
        m.set(FENCES, (cursor - BASE) | 1);
        m.set(REFERENCE, cursor - BASE);
        m.set(RECORD + 4, 0x0000_0605);
        m.set(RECORD + 8, 5);
        let result = run(&mut m, &depth(flags));
        assert_eq!(result.status, TERMINAL_PUBLISHED);
        // No-operation, then the pair or directly the closing marker.
        assert_eq!(m.word(terminal), 0x0004_0100);
        assert_eq!(m.word(terminal + 8) == 0x0004_1800, pair);
        let marker = if pair { terminal + 24 } else { terminal + 8 };
        assert_eq!(m.word(marker), 0x0004_1d6c);
        assert_eq!(result.put, marker - BASE + 16);
    }
}
