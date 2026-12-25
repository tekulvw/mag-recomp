//! The retail 2.12 Main window over a generated guest image: the cohort copy from the root
//! input, every named decline, the held copy's rules and the window's explicit inputs. Every
//! byte is synthetic.
use mag_render_adapter_scene::v212_main_targets::V212Surfaces;
use mag_render_adapter_scene::v212_main_window::{
    HeldCopy, InheritedCheck, PacketImport, V212CopyBudgets, V212FrameInputs,
    V212MainDeclineReason as D, V212MainIdentity, V212MainSubmission, build_v212_main,
    check_imports, copy_cohort, copy_setup, decode_boundary, item_group, layout as L, main_window,
    packet_reason_code, transform_slot, verify_inherited,
};
use mag_render_behavior::guest::{GuestMemory, SourceError, SparseMemory};
use mag_render_behavior::program_compilation::ProgramCompiler;
use mag_render_behavior::rsx_location::FixedAddressMap;
use mag_render_behavior::setup::{
    InheritedMainState, MainSetupRecord, SnapshotError, inherited_snapshot_methods, v212,
};
use mag_render_behavior::{pass_layout, producers};
use mag_render_behavior_glue::abi::{OwnedImage, SceneBuilder};
use mag_render_behavior_glue::deformation::DeformationStore;
use mag_render_behavior_glue::main_packet::{MainBudgets, MainDeclineReason};
use mag_render_behavior_glue::programs::RsxTranslator;
use std::cell::Cell;

// Layout of the generated image.
const USER: u32 = 0x0010_0050;
const COMMAND: u32 = USER - 0x50;
const RECORD: u32 = 0x0010_1000;
const LISTS: u32 = 0x0011_0000;
const MARKER: u32 = 0x0020_0000;
const PASS_INDEX: u32 = 2;
const PASS: u32 = MARKER + L::PASS_FIRST + PASS_INDEX * L::PASS_BYTES;
const ITEMS: u32 = 0x0030_0000;
const TRANSFORMS: u32 = 0x0040_0000;
const CAMERA: u16 = 1;

const IDENTITY: V212MainIdentity = V212MainIdentity {
    vm: 7,
    invocation: 11,
    ppu_owner: 3,
    pass_occurrence: 5,
    execution_update: 13,
    publication: 17,
};
const SUBMISSION: V212MainSubmission = V212MainSubmission {
    user_block: USER,
    marker_base: MARKER,
    pass: PASS,
    identity: IDENTITY,
    sort_complete: true,
};

fn list(shard: u32) -> u32 {
    LISTS + shard * 0x2000
}

/// One item: (shard, source index, group, order byte, has a transform for the camera). Shard 1
/// holds a group-0 item before a group-1 item with a smaller order byte: both have byte 0's high
/// nibble 0, so only 2.12's group (bits 6–3) puts them in order.
const COHORT: [(u32, u16, u8, u8, bool); 6] = [
    (0, 4, 1, 1, true),
    (0, 9, 1, 2, false),
    (0, 2, 3, 1, true),
    (1, 7, 0, 1, true),
    (1, 1, 1, 0, true),
    (3, 12, 12, 5, true),
];

struct Image {
    memory: SparseMemory,
}

impl Image {
    fn word(&mut self, address: u32, value: u32) {
        self.memory.put(address, &value.to_be_bytes());
    }
    fn half(&mut self, address: u32, value: u16) {
        self.memory.put(address, &value.to_be_bytes());
    }
    fn zero(&mut self, address: u32, bytes: u32) {
        self.memory.put(address, &vec![0; bytes as usize]);
    }

    fn new() -> Self {
        let mut image = Self {
            memory: SparseMemory::new(),
        };
        image.zero(COMMAND, 0x50 + 0xA0);
        image.word(COMMAND + L::COHORT_RECORD_WORD, RECORD);
        image.zero(RECORD, L::COHORT_RECORD_BYTES);
        // The record's transfer entries: the job's own 0x100 bytes, the pass record, the marker
        // block, then each shard list's head.
        image.word(RECORD, 0x100);
        image.word(RECORD + 4, COMMAND + 0x180);
        image.word(RECORD + 8 * L::RECORD_PASS_ENTRY, L::PASS_BYTES);
        image.word(RECORD + 8 * L::RECORD_PASS_ENTRY + 4, PASS);
        image.word(
            RECORD + 8 * L::RECORD_MARKER_ENTRY,
            4 * L::MARKER_SHARD_BYTES,
        );
        image.word(
            RECORD + 8 * L::RECORD_MARKER_ENTRY + 4,
            MARKER + L::MARKER_BLOCK,
        );
        for shard in 0..4 {
            let entry = RECORD + 8 * (L::RECORD_FIRST_SHARD_ENTRY + shard);
            image.word(entry, L::LIST_HEAD_BYTES);
            image.word(entry + 4, list(shard));
            image.zero(list(shard), L::LIST_BYTES);
        }
        image.zero(MARKER, L::MARKER_BLOCK + 4 * L::MARKER_SHARD_BYTES);
        image.word(MARKER + L::MARKER_ITEMS, ITEMS);
        image.word(MARKER + L::MARKER_TRANSFORMS, TRANSFORMS);
        image.word(PASS + L::PASS_SELF, PASS);
        image.word(PASS + L::PASS_ITEMS, ITEMS);
        image.word(PASS + L::PASS_TRANSFORMS, TRANSFORMS);
        image.half(PASS + L::PASS_CAMERA, CAMERA);
        let mut counts = [[0u32; 16]; 4];
        let mut fill = [0u32; 4];
        for (n, &(shard, index, group, order, transform)) in COHORT.iter().enumerate() {
            counts[shard as usize][group as usize] += 1;
            // A list holds its indices from its first byte on.
            image.half(list(shard) + 2 * fill[shard as usize], index);
            fill[shard as usize] += 1;
            let item = ITEMS + L::ITEM_BYTES * u32::from(index);
            image.zero(item, L::ITEM_BYTES);
            // 2.12 keeps the group in bits 6–3 of byte 0; the low three bits are other data.
            image
                .memory
                .put(item, &[group << L::ITEM_GROUP_SHIFT | (n as u8 & 7)]);
            image.memory.put(item + 4, &[order]);
            // Camera 1 is bit 2 of word +0x14; one earlier camera bit is set in word +0x10.
            image.word(item + 0x10, 0b0001);
            image.word(item + 0x14, if transform { 0b0110 } else { 0b0010 });
            image.half(item + 0x1C, 3 * n as u16);
            if transform {
                let slot = 3 * n as u32 + 1;
                let at = TRANSFORMS + L::TRANSFORM_BYTES * slot;
                image.memory.put(at, &[n as u8 + 1; 112]);
            }
        }
        image.setup();
        for shard in 0..4u32 {
            let block = MARKER + L::MARKER_BLOCK + L::MARKER_SHARD_BYTES * shard;
            for group in 0..16u32 {
                image.word(block + 4 * group, counts[shard as usize][group as usize]);
            }
            image.word(block + L::MARKER_TOTAL, fill[shard as usize]);
        }
        image
    }

    /// Main's setup sources as 2.12 places them: the group word, lists enabled and depth control
    /// in the user block, and seventeen resolved references at pass `+0x208`.
    fn setup(&mut self) {
        self.word(USER + 0x40, 0x0001_ffff);
        self.word(USER + 0x44, 0x015a_5a5a);
        self.half(USER + 0x4c, 0x8001);
        self.half(USER + 0x4e, 0);
        for slot in 0..v212::REFERENCES as u32 {
            self.word(PASS + L::PASS_SETUP_REFERENCES + 4 * slot, reference(slot));
        }
    }
}

/// The IO offset of setup-bank reference `slot` in the generated image.
fn reference(slot: u32) -> u32 {
    0x0012_0400 + 0x80 * slot
}

fn budgets() -> V212CopyBudgets {
    V212CopyBudgets::default()
}

fn reason(image: &Image, submission: &V212MainSubmission) -> D {
    let copy = HeldCopy::new(&image.memory, budgets().copy_bytes);
    copy_cohort(&copy, submission, &budgets())
        .unwrap_err()
        .reason
}

#[test]
fn the_cohort_is_copied_from_the_root_input() {
    let image = Image::new();
    let copy = HeldCopy::new(&image.memory, budgets().copy_bytes);
    let cohort = copy_cohort(&copy, &SUBMISSION, &budgets()).unwrap();
    assert_eq!((cohort.pass, cohort.camera), (PASS, u32::from(CAMERA)));
    assert_eq!(cohort.lists, [list(0), list(1), list(2), list(3)]);
    assert_eq!(cohort.populations, [3, 2, 0, 1]);
    // The indices start at each list's first byte: the eight the job manager delivers with the
    // job are items too.
    assert_eq!((L::LIST_FIRST_INDEX, L::LIST_CAPACITY), (0, 2048));
    let header = cohort.cohort.header();
    assert_eq!(
        (
            header.vm,
            header.source_invocation,
            header.ppu_owner,
            header.pass_occurrence,
            header.execution_update,
            header.camera
        ),
        (7, 11, 3, 5, 13, 1)
    );
    let items = cohort.cohort.items();
    assert_eq!(items.len(), COHORT.len());
    // The shards are merged in key order: group first.
    let order: Vec<(u8, u16)> = items.iter().map(|i| (i.shard, i.source_index)).collect();
    assert_eq!(order, [(1, 7), (1, 1), (0, 4), (0, 9), (0, 2), (3, 12)]);
    for item in items {
        let n = COHORT
            .iter()
            .position(|c| c.1 == item.source_index)
            .unwrap();
        assert_eq!(item.group, COHORT[n].2);
        assert_eq!(item_group(&item.mbi), COHORT[n].2);
        assert_eq!(
            item.transform.map(|t| t[0]),
            COHORT[n].4.then_some(n as u8 + 1)
        );
    }
    // Everything read is in the copy, and nothing more is read once it is sealed.
    copy.seal();
    assert_eq!(copy.read(PASS, L::PASS_BYTES).unwrap().len(), 0x2F0);
    assert!(copy.read(PASS + L::PASS_BYTES, 4).is_err());
}

#[test]
fn every_inconsistent_source_declines_by_name() {
    let base = Image::new;
    let mut cases: Vec<(D, Image, V212MainSubmission)> = Vec::new();
    cases.push((
        D::CommandList,
        base(),
        V212MainSubmission {
            user_block: 0x40,
            ..SUBMISSION
        },
    ));
    let mut image = base();
    image.word(COMMAND + L::COHORT_RECORD_WORD, 0x0FF0_0000);
    cases.push((D::CohortRecord, image, SUBMISSION));
    let mut image = base();
    image.word(RECORD + 8 * (L::RECORD_FIRST_SHARD_ENTRY + 2), 0x800);
    cases.push((D::CohortRecord, image, SUBMISSION));
    // The record's pass or marker entry naming another record than the submission's.
    let mut image = base();
    image.word(RECORD + 8 * L::RECORD_PASS_ENTRY + 4, PASS + L::PASS_BYTES);
    cases.push((D::CohortRecord, image, SUBMISSION));
    let mut image = base();
    image.word(RECORD + 8 * L::RECORD_MARKER_ENTRY, 0x100);
    cases.push((D::CohortRecord, image, SUBMISSION));
    // A pass off the grid, or past it, that the record also names.
    for pass in [
        PASS + 0x10,
        MARKER + L::PASS_FIRST + L::PASS_RECORDS * L::PASS_BYTES,
    ] {
        let mut image = base();
        image.word(RECORD + 8 * L::RECORD_PASS_ENTRY + 4, pass);
        cases.push((
            D::PassObject,
            image,
            V212MainSubmission { pass, ..SUBMISSION },
        ));
    }
    let mut image = base();
    image.word(PASS + L::PASS_SELF, PASS + 4);
    cases.push((D::PassObject, image, SUBMISSION));
    let mut image = base();
    image.half(PASS + L::PASS_CAMERA, 4);
    cases.push((D::Camera, image, SUBMISSION));
    let mut image = base();
    image.word(MARKER + L::MARKER_TRANSFORMS, TRANSFORMS + 0x100);
    cases.push((D::ItemBases, image, SUBMISSION));
    let mut image = base();
    image.word(MARKER + L::MARKER_BLOCK + L::MARKER_TOTAL, 4);
    cases.push((D::MarkerBlock, image, SUBMISSION));
    // The word before the total, which read 0 in every recorded run.
    let mut image = base();
    image.word(MARKER + L::MARKER_BLOCK + L::MARKER_SPARE, 1);
    cases.push((D::MarkerBlock, image, SUBMISSION));
    let mut image = base();
    let block = MARKER + L::MARKER_BLOCK + L::MARKER_SHARD_BYTES * 2;
    image.word(block, L::LIST_CAPACITY + 1);
    image.word(block + L::MARKER_TOTAL, L::LIST_CAPACITY + 1);
    cases.push((D::MarkerBlock, image, SUBMISSION));
    let mut image = base();
    image.word(
        RECORD + 8 * (L::RECORD_FIRST_SHARD_ENTRY + 3) + 4,
        0x0FF0_0000,
    );
    cases.push((D::Lists, image, SUBMISSION));
    let mut image = base();
    image.half(list(3), 0x7000);
    cases.push((D::ItemRecords, image, SUBMISSION));
    let mut image = base();
    image.half(ITEMS + L::ITEM_BYTES * 12 + 0x1C, 0x7000);
    cases.push((D::Transforms, image, SUBMISSION));
    // Two items of one shard out of key order.
    let mut image = base();
    image.half(list(0), 9);
    image.half(list(0) + 2, 4);
    cases.push((D::Cohort, image, SUBMISSION));
    // An item whose group the marker block does not count.
    let mut image = base();
    image.memory.put(ITEMS + L::ITEM_BYTES * 12, &[13 << 3]);
    cases.push((D::Cohort, image, SUBMISSION));
    // Byte 0's bit 7, clear in every recorded item.
    let mut image = base();
    image
        .memory
        .put(ITEMS + L::ITEM_BYTES * 12, &[0x80 | 12 << 3]);
    cases.push((D::Cohort, image, SUBMISSION));
    cases.push((
        D::Cohort,
        base(),
        V212MainSubmission {
            identity: V212MainIdentity {
                invocation: 0,
                ..IDENTITY
            },
            ..SUBMISSION
        },
    ));
    for (n, (expected, image, submission)) in cases.iter().enumerate() {
        assert_eq!(reason(image, submission), *expected, "case {n}");
    }
}

#[test]
fn the_group_is_byte_zero_bits_six_to_three() {
    let detail = |image: &Image| {
        let copy = HeldCopy::new(&image.memory, budgets().copy_bytes);
        let decline = copy_cohort(&copy, &SUBMISSION, &budgets()).unwrap_err();
        assert_eq!(decline.reason, D::Cohort);
        (decline.item, decline.detail)
    };
    // Byte 0's high nibble is not the group: v1.0's reading would put shard 1's group-1 item
    // (nibble 0, order 0) before its group-0 item (nibble 0, order 1).
    let image = Image::new();
    let copy = HeldCopy::new(&image.memory, budgets().copy_bytes);
    let cohort = copy_cohort(&copy, &SUBMISSION, &budgets()).unwrap();
    let shard1: Vec<(u8, u8)> = cohort
        .cohort
        .items()
        .iter()
        .filter(|i| i.shard == 1)
        .map(|i| (i.group, i.mbi[0] >> 4))
        .collect();
    assert_eq!(shard1, [(0, 0), (1, 0)]);
    assert_eq!(item_group(&[0x5f; 32]), 11);
    // A group the marker block does not count names the group, the shard and the count.
    let mut image = Image::new();
    image.memory.put(ITEMS + L::ITEM_BYTES * 12, &[13 << 3]);
    let (item, text) = detail(&image);
    assert_eq!(item, Some(5));
    assert!(
        text.contains("group 13 (byte 0 0x68) in shard 3 exceeds the marker block's count 0"),
        "{text}"
    );
    // A second group-1 item in shard 1, where the marker block counts one.
    let mut image = Image::new();
    image.memory.put(ITEMS + L::ITEM_BYTES * 7, &[1 << 3]);
    let (_, text) = detail(&image);
    assert!(
        text.contains("group 1 (byte 0 0x0c) in shard 1 exceeds the marker block's count 1"),
        "{text}"
    );
    // Within a group the shard is in key order; the decline names where.
    let mut image = Image::new();
    image.memory.put(ITEMS + L::ITEM_BYTES * 9 + 4, &[0]);
    let (item, text) = detail(&image);
    assert_eq!(item, Some(1));
    assert!(text.contains("UnsortedShard: group 1"), "{text}");
    assert!(text.contains("in shard 0 at list position 1"), "{text}");
    let mut image = Image::new();
    image.memory.put(ITEMS + L::ITEM_BYTES * 12, &[0x80]);
    assert!(detail(&image).1.contains("byte 0 0x80 has bit 7 set"));
}

#[test]
fn a_cohort_record_decline_names_what_it_read() {
    let detail = |image: &Image| {
        let copy = HeldCopy::new(&image.memory, budgets().copy_bytes);
        let decline = copy_cohort(&copy, &SUBMISSION, &budgets()).unwrap_err();
        assert_eq!(decline.reason, D::CohortRecord);
        decline.detail
    };
    // An unreadable record: the record word and the command list it came from.
    let mut image = Image::new();
    image.word(COMMAND + L::COHORT_RECORD_WORD, 0x0FF0_0000);
    let text = detail(&image);
    assert!(text.contains("record word +0x1c = 0xff00000"), "{text}");
    assert!(text.contains(&format!("commands@{COMMAND:#x}=[")), "{text}");
    assert!(text.contains("0ff00000"), "{text}");
    // A shard entry that is not a list delivery: the field, the entry and the record's words.
    let mut image = Image::new();
    image.word(RECORD + 8 * (L::RECORD_FIRST_SHARD_ENTRY + 2), 0x800);
    let text = detail(&image);
    assert!(text.contains("shard 2 length (entry 5: 0x800 "), "{text}");
    assert!(text.contains(&format!("record@{RECORD:#x}=[")), "{text}");
    let mut image = Image::new();
    image.word(RECORD + 8 * (L::RECORD_FIRST_SHARD_ENTRY + 1) + 4, 0);
    assert!(detail(&image).contains("shard 1 address"));
    // The pass and marker entries name what they hold and what the submission names.
    let mut image = Image::new();
    image.word(RECORD + 8 * L::RECORD_PASS_ENTRY + 4, PASS + 4);
    let text = detail(&image);
    assert!(
        text.contains(&format!(
            "pass entry 0x2f0 {:#x}, not 0x2f0 {PASS:#x}",
            PASS + 4
        )),
        "{text}"
    );
    let mut image = Image::new();
    image.word(RECORD + 8 * L::RECORD_MARKER_ENTRY + 4, MARKER);
    assert!(detail(&image).contains("marker entry 0x140"));
}

#[test]
fn the_copy_budget_is_its_own_decline() {
    let image = Image::new();
    let budgets = V212CopyBudgets {
        copy_bytes: 0x400,
        ..budgets()
    };
    let copy = HeldCopy::new(&image.memory, budgets.copy_bytes);
    let decline = copy_cohort(&copy, &SUBMISSION, &budgets).unwrap_err();
    assert_eq!(decline.reason, D::CopyBudget);
    assert!(copy.over_budget() && copy.copied_bytes() <= 0x400);
}

/// A source that counts reads and whose bytes change after the first one.
struct Changing {
    reads: Cell<u32>,
}

impl GuestMemory for Changing {
    fn read(&self, address: u32, length: u32) -> Result<Vec<u8>, SourceError> {
        self.reads.set(self.reads.get() + 1);
        let mut bytes = vec![self.reads.get() as u8; length as usize];
        if let Some(first) = bytes.first_mut() {
            *first ^= address as u8;
        }
        Ok(bytes)
    }
}

#[test]
fn a_held_copy_reads_each_range_once_and_never_after_it_is_sealed() {
    let source = Changing {
        reads: Cell::new(0),
    };
    let copy = HeldCopy::new(&source, 64);
    let first = copy.read(0x1000, 16).unwrap();
    // A read inside the copied range is served from the copy.
    assert_eq!(copy.read(0x1004, 8).unwrap(), first[4..12]);
    assert_eq!(source.reads.get(), 1);
    // A read past it copies again, within the budget.
    assert_eq!(copy.read(0x100C, 8).unwrap()[..4], first[12..]);
    assert_eq!(
        (source.reads.get(), copy.regions(), copy.copied_bytes()),
        (2, 2, 20)
    );
    assert_eq!(copy.read(0x2000, 48).unwrap_err().reason, "copy budget");
    assert!(copy.over_budget());
    copy.seal();
    assert!(copy.read(0x3000, 4).is_err());
    assert_eq!(copy.read(0x1000, 16).unwrap(), first);
    assert_eq!(source.reads.get(), 2);
}

#[test]
fn wider_and_crossing_reads_preserve_the_first_observation_and_only_charge_gaps() {
    let source = Changing {
        reads: Cell::new(0),
    };
    let copy = HeldCopy::new(&source, 16);
    let inner = copy.read(0x1004, 4).unwrap();
    let wide = copy.read(0x1000, 12).unwrap();
    assert_eq!(wide[4..8], inner);
    let full = copy.read(0x1000, 16).unwrap();
    assert_eq!(full[..12], wide);
    assert_eq!(copy.copied_bytes(), 16);
    assert!(!copy.over_budget());
    copy.seal();
    assert_eq!(copy.read(0x1006, 10).unwrap(), full[6..]);
    assert!(copy.read(0x1006, 11).is_err());
    assert_eq!(source.reads.get(), 4);

    let edge = HeldCopy::new(&source, 4);
    assert!(edge.read(u32::MAX - 1, 3).is_err());
    assert_eq!(edge.read(u32::MAX - 1, 2).unwrap().len(), 2);
    assert_eq!(source.reads.get(), 5);
}

#[test]
fn the_transform_slot_counts_the_earlier_cameras() {
    let mut item = [0u8; 32];
    item[0x14..0x18].copy_from_slice(&0b1010u32.to_be_bytes());
    item[0x10..0x14].copy_from_slice(&0b1111u32.to_be_bytes());
    item[0x1C..0x1E].copy_from_slice(&0x8005u16.to_be_bytes());
    assert_eq!(transform_slot(&item, 0), Some(5 + 3));
    assert_eq!(transform_slot(&item, 1), None);
    assert_eq!(transform_slot(&item, 2), Some(5 + 1));
    assert_eq!(transform_slot(&item, 3), None);
}

/// The values of a fully known boundary snapshot, in method order (the values `main_frame.rs`
/// uses).
fn boundary() -> Vec<u32> {
    // A fully known inherited state (the values `main_frame.rs` uses).
    let values = [
        (0x1834, 0x901),
        (0x1830, 0x405),
        (0x314, 0x0001_0001),
        (0x320, 0x8006_8006),
        (0xa6c, 0x203),
        (0x308, 0x207),
        (0x324, 0x0101_0101),
        (0x370, 0xffff),
        (0x388, 0x3f80_0000),
    ];
    let mut pairs: Vec<(u32, u32)> = inherited_snapshot_methods()
        .into_iter()
        .map(|m| (m, 0))
        .collect();
    let mut set = |method: u32, value: u32| {
        pairs.iter_mut().find(|(m, _)| *m == method).unwrap().1 = value;
    };
    for (method, value) in values {
        set(method, value);
    }
    for base in [0x32c, 0x34c] {
        for (i, value) in [0xff, 0x207, 0, 0xff, 0x1e00, 0x1e00, 0x1e00]
            .into_iter()
            .enumerate()
        {
            set(base + 4 * i as u32, value);
        }
    }
    pairs.into_iter().map(|(_, value)| value).collect()
}

fn inherited() -> InheritedMainState {
    decode_boundary(&boundary()).unwrap()
}

fn set_boundary(values: &mut [u32], method: u32, value: u32) {
    let at = inherited_snapshot_methods()
        .iter()
        .position(|m| *m == method)
        .unwrap();
    values[at] = value;
}

fn build(
    image: &Image,
    submission: &V212MainSubmission,
    toc: Option<u32>,
    with_state: bool,
) -> mag_render_adapter_scene::v212_main_window::V212MainDecline {
    let map = FixedAddressMap {
        local: None,
        io_pages: Vec::new(),
    };
    let inputs = V212FrameInputs {
        toc,
        inherited: with_state.then(inherited),
        address_map: &map,
        sample_grid: (1, 1),
        target_index: 0,
        alpha_window_tail: [0; 3],
        budgets: MainBudgets::default(),
        omit_unsupported_geometry: false,
    };
    let mut compiler = ProgramCompiler::new(RsxTranslator, true);
    let mut store = DeformationStore::new();
    build_v212_main(
        &image.memory,
        submission,
        &inputs,
        &budgets(),
        &mut V212Surfaces::retail_v212(None),
        &mut compiler,
        &mut store,
    )
    .unwrap_err()
}

#[test]
fn the_setup_is_read_from_the_user_block_and_the_pass_record() {
    let image = Image::new();
    let copy = HeldCopy::new(&image.memory, budgets().copy_bytes);
    let cohort = copy_cohort(&copy, &SUBMISSION, &budgets()).unwrap();
    let (setup, record) = copy_setup(&copy, &SUBMISSION, &cohort).unwrap();
    assert_eq!(
        record,
        MainSetupRecord {
            enabled_group_mask: 0xffff,
            lists_enabled: true,
            depth_control: 0,
            initial: [reference(0), reference(1), reference(2)],
            group_thirteen: reference(3),
            group_fifteen: [reference(4), reference(5)],
            auxiliary: reference(6),
            restore: reference(7),
        }
    );
    assert_eq!(
        setup.terminal_targets(),
        std::array::from_fn(|i| reference(8 + i as u32))
    );
    // Both sources stay in the copy.
    copy.seal();
    assert!(copy.read(USER + 0x40, 0x10).is_ok());
    assert!(
        copy.read(PASS + L::PASS_SETUP_REFERENCES, L::SETUP_REFERENCE_BYTES)
            .is_ok()
    );

    // Every value 2.12 was not observed with declines by name.
    type Change = fn(&mut Image);
    let cases: [(&str, Change); 5] = [
        ("ListsDisabled", |i| i.memory.put(USER + 0x44, &[0])),
        ("DepthControl", |i| i.half(USER + 0x4e, 1)),
        ("Reference { slot: 16", |i| {
            i.word(PASS + L::PASS_SETUP_REFERENCES + 64, v212::UNRESOLVED)
        }),
        ("Reference { slot: 7", |i| {
            i.word(PASS + L::PASS_SETUP_REFERENCES + 28, 0)
        }),
        ("Reference { slot: 3", |i| {
            i.word(PASS + L::PASS_SETUP_REFERENCES + 12, reference(3) + 2)
        }),
    ];
    for (detail, change) in cases {
        let mut image = Image::new();
        change(&mut image);
        let copy = HeldCopy::new(&image.memory, budgets().copy_bytes);
        let cohort = copy_cohort(&copy, &SUBMISSION, &budgets()).unwrap();
        let decline = copy_setup(&copy, &SUBMISSION, &cohort).unwrap_err();
        assert_eq!(decline.reason, D::SetupRecordUnqualified, "{detail}");
        assert!(decline.detail.starts_with(detail), "{}", decline.detail);
    }
}

#[test]
fn unestablished_window_inputs_decline_by_name_after_the_cohort() {
    let mut image = Image::new();
    image.memory.put(USER + 0x44, &[0]);
    let decline = build(&image, &SUBMISSION, Some(0x1000), true);
    assert_eq!(decline.reason, D::SetupRecordUnqualified);
    assert_eq!(decline.cohort_items, Some(COHORT.len()));
    assert!(decline.copied_bytes > 0);
    let image = Image::new();
    assert_eq!(
        build(&image, &SUBMISSION, None, true).reason,
        D::ProducerLayoutUnqualified
    );
    assert_eq!(
        build(&image, &SUBMISSION, Some(0x1000), false).reason,
        D::InheritedStateUnavailable
    );
    // No read may race a sort writer, even for diagnostics.
    let unsorted = V212MainSubmission {
        sort_complete: false,
        ..SUBMISSION
    };
    let decline = build(&image, &unsorted, Some(0x1000), true);
    assert_eq!(
        (decline.reason, decline.cohort_items),
        (D::SortUnconfirmed, None)
    );
    assert_eq!(decline.copied_bytes, 0);
    let source = Changing {
        reads: Cell::new(0),
    };
    let copy = HeldCopy::new(&source, 64);
    assert_eq!(
        copy_cohort(&copy, &unsorted, &budgets())
            .unwrap_err()
            .reason,
        D::SortUnconfirmed
    );
    assert_eq!(source.reads.get(), 0);
    // A cohort decline comes first and says the cohort was not reached.
    let mut broken = Image::new();
    broken.half(PASS + L::PASS_CAMERA, 9);
    let decline = build(&broken, &SUBMISSION, None, false);
    assert_eq!((decline.reason, decline.cohort_items), (D::Camera, None));
}

#[test]
fn a_complete_window_reaches_the_packet_builder() {
    // The window hands the planner the 2.12 producer and pass-record layouts: no input of the
    // pass record is left unqualified, so nothing declines between the window and the planner.
    let image = Image::new();
    let copy = HeldCopy::new(&image.memory, budgets().copy_bytes);
    let cohort = copy_cohort(&copy, &SUBMISSION, &budgets()).unwrap();
    let (_, record) = copy_setup(&copy, &SUBMISSION, &cohort).unwrap();
    let map = FixedAddressMap {
        local: None,
        io_pages: Vec::new(),
    };
    let inputs = V212FrameInputs {
        toc: Some(0x1000),
        inherited: Some(inherited()),
        address_map: &map,
        sample_grid: (1, 1),
        target_index: 0,
        alpha_window_tail: [0; 3],
        budgets: MainBudgets::default(),
        omit_unsupported_geometry: false,
    };
    let window = main_window(&copy, &cohort, &IDENTITY, record, &inputs).unwrap();
    assert_eq!(*window.pass_layout, pass_layout::RETAIL_V212);
    assert_eq!(*window.producer_layout, producers::RETAIL_V212);
    // The colour-target selector is the prediction's (method 0x220), and the generation flag is
    // left to the planner, which reads it from the copied renderer.
    assert_eq!(window.colour_target, Some(inherited().colour_target));
    assert_eq!(window.generation, None);
    assert_eq!(
        window.producer_layout.generation,
        producers::GenerationSource::RendererSelection
    );
    assert_eq!(window.pass, PASS);
    // The pass record the planner reads is the whole 2.12 record, inside the copy.
    assert_eq!(L::PASS_BYTES, pass_layout::RETAIL_V212.bytes);
    assert!(
        copy.read(PASS, pass_layout::RETAIL_V212.read_bytes())
            .is_ok()
    );

    // With every input supplied, the builder runs over the copy; the producer inputs are not in
    // this image, so it declines there, by its own reason.
    let decline = build(&image, &SUBMISSION, Some(0x1000), true);
    assert_eq!(decline.reason, D::Packet);
    assert_eq!(decline.packet, Some(MainDeclineReason::ProducerInputs));
    assert_eq!(packet_reason_code(MainDeclineReason::ProducerInputs), 1);
    assert_eq!(packet_reason_code(MainDeclineReason::Packet), 30);
}

#[test]
fn the_boundary_state_confirms_or_refutes_the_prediction() {
    let predicted = inherited();
    assert_eq!(verify_inherited(&predicted, &boundary()), Ok(()));
    // Words the plan does not use: the vertex base offset and the blend constant.
    for (method, value) in [(0x1738, 0x40), (0x31c, 0x0102_0304)] {
        let mut values = boundary();
        set_boundary(&mut values, method, value);
        assert_eq!(verify_inherited(&predicted, &values), Ok(()), "{method:#x}");
    }
    // A pipeline field, a texture unit word and the colour-target selector, which the plan used.
    for (method, value) in [
        (0xa6c, 0x201),
        (0x1834, 0x900),
        (0x1a0c, 0x8000),
        (0x220, 0x13),
    ] {
        let mut values = boundary();
        set_boundary(&mut values, method, value);
        assert_eq!(
            verify_inherited(&predicted, &values),
            Err(InheritedCheck::Mismatch),
            "{method:#x}"
        );
    }
    // A snapshot that is short or does not decode cannot confirm anything.
    let short = &boundary()[1..];
    assert_eq!(
        verify_inherited(&predicted, short),
        Err(InheritedCheck::Unreadable(SnapshotError::Shape))
    );
    let mut invalid = boundary();
    set_boundary(&mut invalid, 0x1834, 0);
    assert!(matches!(
        verify_inherited(&predicted, &invalid),
        Err(InheritedCheck::Unreadable(SnapshotError::State(_)))
    ));
}

#[test]
fn decline_codes_are_stable_and_distinct() {
    let all = [
        D::CommandList,
        D::CohortRecord,
        D::PassObject,
        D::Camera,
        D::ItemBases,
        D::MarkerBlock,
        D::Lists,
        D::ItemRecords,
        D::Transforms,
        D::Cohort,
        D::CopyBudget,
        D::SortUnconfirmed,
        D::SetupRecordUnqualified,
        D::ProducerLayoutUnqualified,
        D::InheritedStateUnavailable,
        D::Imports,
        D::Packet,
        D::PassLayoutUnqualified,
    ];
    let codes: Vec<u32> = all.iter().map(|r| r.code()).collect();
    assert_eq!(codes, (16..34).collect::<Vec<_>>());
}

#[test]
fn imports_must_name_distinct_packet_images_with_keys() {
    let mut builder = SceneBuilder::new(mag_render_abi::Source {
        engine_update: 1,
        cohort: 1,
        publication: 1,
        pass_occurrence: 1,
    });
    builder.add_image(OwnedImage::attachment(1, 4, 4));
    builder.add_image(OwnedImage::attachment(15, 4, 4));
    let import = |image, key| PacketImport {
        image,
        required_planes: 1,
        source_key: key,
        surface: 3,
        reserved: 0,
    };
    assert!(check_imports(&builder, &[import(0, 1), import(1, 2)]).is_ok());
    for bad in [
        vec![import(2, 1)],
        vec![import(0, 0)],
        vec![import(0, 1), import(0, 2)],
        vec![PacketImport {
            required_planes: 8,
            ..import(0, 1)
        }],
    ] {
        assert_eq!(
            check_imports(&builder, &bad).unwrap_err().reason,
            D::Imports
        );
    }
}

// --- The C ABI --------------------------------------------------------------------------------

mod ffi {
    use super::*;
    use core::ffi::c_void;
    use mag_render_adapter_scene::v212_main_ffi::{
        FLAG_SORT_COMPLETE, MAX_PACKETS, V212_MAIN_ABI, V212MainInput, V212MainResult, code,
        keep_packet, kept_packets, mag_render_adapter_v212_inherited_methods,
        mag_render_adapter_v212_inherited_same, mag_render_adapter_v212_main_commit,
        mag_render_adapter_v212_main_import_generations, mag_render_adapter_v212_main_imports,
        mag_render_adapter_v212_main_last_decline, mag_render_adapter_v212_main_prepare,
        mag_render_adapter_v212_main_prepare_with_surfaces, mag_render_adapter_v212_main_release,
        mag_render_adapter_v212_main_surface_declines, mag_render_adapter_v212_main_verify,
    };
    use mag_render_adapter_scene::v212_main_targets::{
        ResolvedSurface, SurfaceDeclineReason, SurfaceKey,
    };
    use mag_render_adapter_scene::v212_main_window::V212MainPacket;
    use std::sync::Mutex;

    // The packet table is process-wide: these tests take turns.
    static TURN: Mutex<()> = Mutex::new(());

    unsafe extern "C" fn read_image(
        userdata: *mut c_void,
        address: u32,
        bytes: u32,
        out: *mut u8,
    ) -> i32 {
        // SAFETY: the tests pass a live `SparseMemory` and the callee's buffer.
        let memory = unsafe { &*userdata.cast::<SparseMemory>() };
        match memory.read(address, bytes) {
            Ok(copy) => {
                // SAFETY: `out` has `bytes` writable bytes.
                unsafe { core::ptr::copy_nonoverlapping(copy.as_ptr(), out, copy.len()) };
                0
            }
            Err(_) => -1,
        }
    }

    unsafe extern "C" fn refuse(_: *mut c_void, _: u32, _: u32, _: *mut u8) -> i32 {
        -2
    }

    unsafe extern "C" fn commit(userdata: *mut c_void, desc: *const c_void) -> i32 {
        // SAFETY: the tests pass a live counter.
        let calls = unsafe { &*userdata.cast::<Cell<u32>>() };
        calls.set(calls.get() + 1);
        assert!(!desc.is_null());
        // SAFETY: the descriptor begins with its version and size words.
        let version = unsafe { desc.cast::<u32>().read() };
        match version {
            3 => -7,
            5 => {
                // SAFETY: an ABI5 descriptor, valid during the call.
                let v5 = unsafe { &*desc.cast::<mag_render_abi::packet::DescV5>() };
                assert_eq!(v5.base.base.abi_version, 3);
                assert!(v5.step_count > 0 && !v5.steps.is_null());
                -50 - v5.step_count as i32
            }
            other => panic!("descriptor version {other}"),
        }
    }

    fn input() -> V212MainInput {
        V212MainInput {
            abi_version: V212_MAIN_ABI,
            struct_bytes: size_of::<V212MainInput>() as u32,
            user_block: USER,
            marker_base: MARKER,
            pass: PASS,
            flags: FLAG_SORT_COMPLETE,
            vm: IDENTITY.vm,
            invocation: IDENTITY.invocation,
            ppu_owner: IDENTITY.ppu_owner,
            pass_occurrence: IDENTITY.pass_occurrence,
            execution_update: IDENTITY.execution_update,
            publication: IDENTITY.publication,
            ..V212MainInput::default()
        }
    }

    fn packet(imports: Vec<PacketImport>) -> V212MainPacket {
        let mut builder = SceneBuilder::new(mag_render_abi::Source {
            engine_update: 1,
            cohort: 1,
            publication: 1,
            pass_occurrence: 1,
        });
        builder.add_image(OwnedImage::attachment(1, 4, 4));
        V212MainPacket {
            builder,
            generations: vec![0; imports.len()],
            imports,
            items: 0,
            draws: 0,
            omitted: Vec::new(),
            copied_bytes: 0,
            setup: None,
            inherited: Some(inherited()),
        }
    }

    #[test]
    fn a_prepared_window_declines_by_name_and_keeps_nothing() {
        let _turn = TURN.lock().unwrap_or_else(|e| e.into_inner());
        mag_render_adapter_core::runtime::enable();
        let mut image = Image::new();
        let mut out = V212MainResult::default();
        let kept = kept_packets();
        let userdata = (&mut image.memory as *mut SparseMemory).cast::<c_void>();
        // Without a prediction of the inherited state the window stops there.
        let status = unsafe {
            mag_render_adapter_v212_main_prepare(&input(), Some(read_image), userdata, &mut out)
        };
        assert_eq!(status, D::InheritedStateUnavailable.code());
        assert_eq!(D::InheritedStateUnavailable.code(), 30);
        assert_eq!((out.code, out.handle, out.packet_reason), (status, 0, 0));
        // The host reads the decline's detail back, NUL-terminated and truncated to fit.
        let mut text = [0xAAu8; 256];
        let full = unsafe { mag_render_adapter_v212_main_last_decline(text.as_mut_ptr(), 256) };
        let end = text.iter().position(|&b| b == 0).unwrap();
        let detail = std::str::from_utf8(&text[..end]).unwrap();
        assert!(
            detail.starts_with("2.12 Main declined (InheritedStateUnavailable)"),
            "{detail}"
        );
        assert!(full as usize >= end && end > 0);
        let mut short = [0xAAu8; 8];
        assert_eq!(
            unsafe { mag_render_adapter_v212_main_last_decline(short.as_mut_ptr(), 8) },
            full
        );
        assert_eq!(&short, b"2.12 Ma\0");
        assert_eq!(
            unsafe { mag_render_adapter_v212_main_last_decline(std::ptr::null_mut(), 0) },
            full
        );
        assert_eq!((out.abi_version, out.struct_bytes), (V212_MAIN_ABI, 48));
        // A prediction of the wrong length, or one that does not decode, is none.
        let mut values = boundary();
        let mut predicted = input();
        predicted.inherited = values.as_ptr();
        predicted.inherited_count = values.len() as u32 - 1;
        let status = unsafe {
            mag_render_adapter_v212_main_prepare(&predicted, Some(read_image), userdata, &mut out)
        };
        assert_eq!(status, D::InheritedStateUnavailable.code());
        set_boundary(&mut values, 0x1834, 0);
        predicted.inherited = values.as_ptr();
        predicted.inherited_count = values.len() as u32;
        let status = unsafe {
            mag_render_adapter_v212_main_prepare(&predicted, Some(read_image), userdata, &mut out)
        };
        assert_eq!(status, D::InheritedStateUnavailable.code());
        // With one, the setup decoded from the copy and the 2.12 TOC, the window reaches the
        // planner, which reads the pass record with the 2.12 layout and declines at the
        // producer inputs: this image has none at the executable's TOC.
        let values = boundary();
        predicted.inherited = values.as_ptr();
        let status = unsafe {
            mag_render_adapter_v212_main_prepare(&predicted, Some(read_image), userdata, &mut out)
        };
        assert_eq!(status, D::Packet.code());
        assert_eq!(
            out.packet_reason,
            packet_reason_code(MainDeclineReason::ProducerInputs)
        );
        assert_eq!(out.handle, 0);
        // A setup 2.12 was not observed with stops the window before the prediction is used.
        image.memory.put(USER + 0x44, &[0]);
        let userdata = (&mut image.memory as *mut SparseMemory).cast::<c_void>();
        let status = unsafe {
            mag_render_adapter_v212_main_prepare(&predicted, Some(read_image), userdata, &mut out)
        };
        assert_eq!(status, D::SetupRecordUnqualified.code());
        assert_eq!(D::SetupRecordUnqualified.code(), 28);
        assert_eq!(
            (out.cohort_items, out.item),
            (COHORT.len() as u32, u32::MAX)
        );
        assert!(out.copied_bytes > 0);
        assert_eq!(kept_packets(), kept);

        // Without the sort flag the window stops at the sort.
        let mut unsorted = input();
        unsorted.flags = 0;
        let status = unsafe {
            mag_render_adapter_v212_main_prepare(&unsorted, Some(read_image), userdata, &mut out)
        };
        assert_eq!(
            (status, out.cohort_items),
            (D::SortUnconfirmed.code(), u32::MAX)
        );

        // A guest the host cannot read declines at the command list.
        let status = unsafe {
            mag_render_adapter_v212_main_prepare(&input(), Some(refuse), userdata, &mut out)
        };
        assert_eq!(status, D::CommandList.code());
        assert_eq!(out.cohort_items, u32::MAX);

        // Bad records are refused before any read.
        let mut bad = input();
        bad.struct_bytes -= 8;
        let mut flags = input();
        flags.flags = 2;
        let mut old = input();
        old.abi_version = 1;
        let mut reserved = input();
        reserved.reserved = 1;
        for (record, reader) in [
            (&bad as *const V212MainInput, Some(read_image as _)),
            (&flags as *const V212MainInput, Some(read_image as _)),
            (&old as *const V212MainInput, Some(read_image as _)),
            (&reserved as *const V212MainInput, Some(read_image as _)),
            (std::ptr::null(), Some(read_image as _)),
            (&input() as *const V212MainInput, None),
        ] {
            let status =
                unsafe { mag_render_adapter_v212_main_prepare(record, reader, userdata, &mut out) };
            assert_eq!(status, code::INPUT);
        }
    }

    unsafe extern "C" fn resolve(
        userdata: *mut c_void,
        _: *const SurfaceKey,
        _: *mut ResolvedSurface,
    ) -> i32 {
        // SAFETY: the tests pass a live counter.
        let calls = unsafe { &*userdata.cast::<Cell<u32>>() };
        calls.set(calls.get() + 1);
        -2
    }

    #[test]
    fn a_window_with_a_resolver_declines_as_before_until_it_reaches_its_targets() {
        let _turn = TURN.lock().unwrap_or_else(|e| e.into_inner());
        mag_render_adapter_core::runtime::enable();
        let mut image = Image::new();
        let mut out = V212MainResult::default();
        let userdata = (&mut image.memory as *mut SparseMemory).cast::<c_void>();
        let calls = Cell::new(0u32);
        let counter = (&calls as *const Cell<u32>).cast_mut().cast::<c_void>();
        // With the sort, the setup and the predicted inherited state, the window reaches the
        // planner, which declines at the producer inputs before its targets, so the resolver is
        // never asked.
        let values = boundary();
        let mut predicted = input();
        predicted.inherited = values.as_ptr();
        predicted.inherited_count = values.len() as u32;
        let status = unsafe {
            mag_render_adapter_v212_main_prepare_with_surfaces(
                &predicted,
                Some(read_image),
                userdata,
                Some(resolve),
                counter,
                &mut out,
            )
        };
        assert_eq!(status, D::Packet.code());
        assert_eq!((out.handle, calls.get()), (0, 0));
        let status = unsafe {
            mag_render_adapter_v212_main_prepare_with_surfaces(
                std::ptr::null(),
                Some(read_image),
                userdata,
                Some(resolve),
                counter,
                &mut out,
            )
        };
        assert_eq!(status, code::INPUT);

        // The decline counters list every reason, by code.
        let mut counts = [u64::MAX; 32];
        let reasons =
            unsafe { mag_render_adapter_v212_main_surface_declines(counts.as_mut_ptr(), 32) };
        assert_eq!(reasons as usize, SurfaceDeclineReason::ALL.len());
        assert!(
            counts[..reasons as usize]
                .iter()
                .all(|&count| count != u64::MAX)
        );
        assert_eq!(counts[reasons as usize], u64::MAX);
        assert_eq!(
            unsafe { mag_render_adapter_v212_main_surface_declines(std::ptr::null_mut(), 0) },
            reasons
        );
    }

    #[test]
    fn import_generations_follow_the_imports() {
        let _turn = TURN.lock().unwrap_or_else(|e| e.into_inner());
        mag_render_adapter_core::runtime::enable();
        let import = |image, surface| PacketImport {
            image,
            required_planes: 1,
            source_key: 9 + u64::from(image),
            surface,
            reserved: 0,
        };
        let mut kept = packet(vec![import(0, 4)]);
        kept.builder.add_image(OwnedImage::attachment(15, 4, 4));
        kept.imports.push(import(1, 5));
        kept.generations = vec![1004, 1005];
        let handle = keep_packet(kept).unwrap();
        let mut generations = [0u64; 3];
        let count = unsafe {
            mag_render_adapter_v212_main_import_generations(handle, generations.as_mut_ptr(), 3)
        };
        assert_eq!((count, generations), (2, [1004, 1005, 0]));
        let mut one = [0u64; 1];
        assert_eq!(
            unsafe { mag_render_adapter_v212_main_import_generations(handle, one.as_mut_ptr(), 1) },
            2
        );
        assert_eq!(one, [1004]);
        assert_eq!(mag_render_adapter_v212_main_release(handle), 1);
        assert_eq!(
            unsafe { mag_render_adapter_v212_main_import_generations(handle, one.as_mut_ptr(), 1) },
            0
        );
    }

    #[test]
    fn a_packet_is_committed_or_released_once() {
        let _turn = TURN.lock().unwrap_or_else(|e| e.into_inner());
        mag_render_adapter_core::runtime::enable();
        let import = PacketImport {
            image: 0,
            required_planes: 1,
            source_key: 9,
            surface: 4,
            reserved: 0,
        };
        let handle = keep_packet(packet(vec![import])).unwrap();
        let mut imports = [PacketImport::default(); 2];
        let count =
            unsafe { mag_render_adapter_v212_main_imports(handle, imports.as_mut_ptr(), 2) };
        assert_eq!((count, imports[0]), (1, import));
        assert_eq!(
            unsafe { mag_render_adapter_v212_main_imports(handle, std::ptr::null_mut(), 0) },
            1
        );

        let calls = Cell::new(0u32);
        let userdata = (&calls as *const Cell<u32>).cast_mut().cast::<c_void>();
        let mut status = 0;
        let used = unsafe {
            mag_render_adapter_v212_main_commit(handle, Some(commit), userdata, &mut status)
        };
        assert_eq!((used, status, calls.get()), (code::PREPARED, -7, 1));
        // Never twice: the handle is gone.
        let again = unsafe {
            mag_render_adapter_v212_main_commit(handle, Some(commit), userdata, &mut status)
        };
        assert_eq!((again, calls.get()), (code::UNKNOWN_HANDLE, 1));
        assert_eq!(mag_render_adapter_v212_main_release(handle), 0);
        assert_eq!(
            unsafe { mag_render_adapter_v212_main_imports(handle, imports.as_mut_ptr(), 2) },
            0
        );

        // A released packet cannot be committed.
        let handle = keep_packet(packet(Vec::new())).unwrap();
        assert_eq!(mag_render_adapter_v212_main_release(handle), 1);
        let late = unsafe {
            mag_render_adapter_v212_main_commit(handle, Some(commit), userdata, &mut status)
        };
        assert_eq!((late, calls.get()), (code::UNKNOWN_HANDLE, 1));

        // A packet with a depth-colour step is handed over as ABI5, which carries its steps.
        let mut stepped = packet(Vec::new());
        let depth = stepped.builder.add_image(OwnedImage::attachment(16, 4, 4));
        stepped.builder.add_depth_colour_step(
            0,
            depth,
            mag_render_abi::packet::DEPTH_COLOUR_NORMALISED,
            4,
            4,
        );
        let handle = keep_packet(stepped).unwrap();
        let used = unsafe {
            mag_render_adapter_v212_main_commit(handle, Some(commit), userdata, &mut status)
        };
        assert_eq!((used, status, calls.get()), (code::PREPARED, -51, 2));

        // A commit without a callback still consumes the handle.
        let handle = keep_packet(packet(Vec::new())).unwrap();
        let none = unsafe {
            mag_render_adapter_v212_main_commit(handle, None, std::ptr::null_mut(), &mut status)
        };
        assert_eq!(none, code::INPUT);
        assert_eq!(mag_render_adapter_v212_main_release(handle), 0);
    }

    #[test]
    fn the_host_checks_the_boundary_against_the_prediction() {
        let _turn = TURN.lock().unwrap_or_else(|e| e.into_inner());
        mag_render_adapter_core::runtime::enable();
        let methods = inherited_snapshot_methods();
        let mut listed = vec![0u32; 300];
        let count = unsafe { mag_render_adapter_v212_inherited_methods(listed.as_mut_ptr(), 300) };
        assert_eq!(count as usize, methods.len());
        assert_eq!(listed[..methods.len()], methods[..]);
        assert_eq!(
            unsafe { mag_render_adapter_v212_inherited_methods(std::ptr::null_mut(), 0) },
            count
        );

        // A packet's prediction against what the boundary shows; the handle stays.
        let handle = keep_packet(packet(Vec::new())).unwrap();
        let same = boundary();
        let mut other = boundary();
        set_boundary(&mut other, 0xa6c, 0x201);
        let verify = |values: &[u32], count: u32| unsafe {
            mag_render_adapter_v212_main_verify(handle, values.as_ptr(), count)
        };
        assert_eq!(verify(&same, count), code::PREPARED);
        assert_eq!(verify(&other, count), code::INHERITED_MISMATCH);
        assert_eq!(verify(&same, count - 1), code::INHERITED_UNREADABLE);
        assert_eq!(
            unsafe { mag_render_adapter_v212_main_verify(handle, std::ptr::null(), count) },
            code::INHERITED_UNREADABLE
        );
        assert_eq!(mag_render_adapter_v212_main_release(handle), 1);
        assert_eq!(verify(&same, count), code::UNKNOWN_HANDLE);
        // A packet without a prediction cannot be confirmed.
        let mut bare = packet(Vec::new());
        bare.inherited = None;
        let handle = keep_packet(bare).unwrap();
        assert_eq!(
            unsafe { mag_render_adapter_v212_main_verify(handle, same.as_ptr(), count) },
            code::INHERITED_UNREADABLE
        );
        assert_eq!(mag_render_adapter_v212_main_release(handle), 1);

        // Two observed boundaries, compared the same way.
        let compare = |a: &[u32], b: &[u32]| unsafe {
            mag_render_adapter_v212_inherited_same(a.as_ptr(), b.as_ptr(), count)
        };
        assert_eq!(compare(&same, &same), code::PREPARED);
        assert_eq!(compare(&same, &other), code::INHERITED_MISMATCH);
        let mut invalid = boundary();
        set_boundary(&mut invalid, 0x1834, 0);
        assert_eq!(compare(&invalid, &same), code::INHERITED_UNREADABLE);
        assert_eq!(compare(&same, &invalid), code::INHERITED_UNREADABLE);
    }

    #[test]
    fn outstanding_packets_are_bounded() {
        let _turn = TURN.lock().unwrap_or_else(|e| e.into_inner());
        let start = kept_packets();
        let handles: Vec<u64> = (start..MAX_PACKETS)
            .map(|_| keep_packet(packet(Vec::new())).unwrap())
            .collect();
        assert!(keep_packet(packet(Vec::new())).is_none());
        let mut distinct = handles.clone();
        distinct.sort_unstable();
        distinct.dedup();
        assert_eq!(distinct.len(), handles.len());
        assert!(handles.iter().all(|&h| h != 0));
        for handle in handles {
            assert_eq!(mag_render_adapter_v212_main_release(handle), 1);
        }
        assert_eq!(kept_packets(), start);
    }
}
