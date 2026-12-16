//! Synthetic tests of DepthNormal's 2.12 occlusion reports: the assignment
//! rule, the query table and the report writes. Every input is built here.
use mag_render::occlusion::{OcclusionError, RsxReportError, rsx_report_record};
use mag_render_abi::packet::{OcclusionQuery, QUERY_PRECISE};
use mag_render_adapter_scene::cohort::{CohortBuilder, CohortHeader, OwnedVisibilityCohort};
use mag_render_adapter_scene::v212_depth_reports::{
    Decline, DepthQueryTable, DepthReportPlan, FinalPair, ItemDraws, ItemReport, PlanRefusal,
    Precision, QueryReceipt, TableRefusal, WriteError, Written, item_report_offset, layout,
    receipt_flags::*,
};
use mag_render_adapter_scene::v212_stream_terminal::{ReportPair, RootInput, RunKind};

const B: u16 = 0x8000;
const A: u16 = 0x8016;

fn input(kind: RunKind, reports: Option<ReportPair>) -> RootInput {
    RootInput {
        kind,
        ring_start: 0x7000_1000,
        cursor: 0x7000_2000,
        ring_bytes: 0x1f_f000,
        put_address: 0xb000_2000,
        reference_address: 0xb000_0480,
        state_address: 0x0100_0000,
        epoch_address: 0x0100_0010,
        epoch: 0,
        address_base: 0x7000_0000,
        writer_slot: 0,
        fence_slot: 0,
        fence_table_address: 0x0100_0080,
        reports,
        depth_record_address: (kind == RunKind::Depth).then_some(0x0100_0100),
    }
}

fn depth(b: u16, a: u16) -> RootInput {
    input(RunKind::Depth, Some(ReportPair { a, b }))
}

/// A cohort of one shard whose items hold `indices` in that order; each item
/// record carries `fill` so that its contents can be varied.
fn cohort(indices: &[u16], fill: u8) -> OwnedVisibilityCohort {
    let mut counts = [[0u32; 16]; 4];
    counts[0][1] = indices.len() as u32;
    let header = CohortHeader {
        vm: 1,
        source_invocation: 2,
        ppu_owner: 3,
        pass_occurrence: 4,
        execution_update: 5,
        camera: 0,
        group_counts: counts,
    };
    let mut builder = CohortBuilder::new(header, indices.len(), 1 << 20).unwrap();
    for (k, &index) in indices.iter().enumerate() {
        let mut record = [fill; 32];
        record[0] = 0x10;
        // Ascending sort key, so the cohort keeps this order.
        record[4] = 0;
        record[5] = k as u8;
        builder.push(0, index, record, None).unwrap();
    }
    builder.finish().unwrap()
}

fn offset(index: u16) -> u32 {
    0x8_1100 + 16 * u32::from(index)
}

fn range(pass: u32, first_draw: u32, draw_count: u32) -> Option<ItemDraws> {
    Some(ItemDraws {
        pass,
        first_draw,
        draw_count,
    })
}

// --- The assignment rule ------------------------------------------------------------------------

#[test]
fn every_item_owns_the_record_its_index_names_in_the_per_item_array() {
    let plan =
        DepthReportPlan::new(&depth(B, A), &cohort(&[0x2a5, 0x2a6, 0x41, 0, 0x7ee], 0)).unwrap();
    let expected: Vec<ItemReport> = [0x2a5, 0x2a6, 0x41, 0, 0x7ee]
        .into_iter()
        .enumerate()
        .map(|(item, index)| ItemReport {
            item,
            index,
            offset: offset(index),
        })
        .collect();
    assert_eq!(plan.items(), expected);
    assert_eq!(
        plan.final_pair(),
        FinalPair {
            b: 0x8_0000,
            a: 0x8_0160
        }
    );
    assert_eq!(layout::ITEM_REPORTS, 0x8_1100);
}

#[test]
fn offsets_depend_on_the_index_alone() {
    let indices = [7u16, 3, 11];
    let base = DepthReportPlan::new(&depth(B, A), &cohort(&indices, 0)).unwrap();
    // Other item record contents, another cohort order and other B and A.
    let other = DepthReportPlan::new(&depth(0x0010, 0x0020), &cohort(&[11, 7, 3], 0xA5)).unwrap();
    let by_index = |plan: &DepthReportPlan| {
        let mut v: Vec<(u16, u32)> = plan.items().iter().map(|r| (r.index, r.offset)).collect();
        v.sort();
        v
    };
    assert_eq!(by_index(&base), by_index(&other));
    assert_eq!(other.final_pair(), FinalPair { b: 0x100, a: 0x200 });
}

#[test]
fn the_last_index_that_fits_the_report_area_is_accepted() {
    let last = ((layout::REPORT_AREA_BYTES - layout::ITEM_REPORTS) / 16 - 1) as u16;
    assert_eq!(
        item_report_offset(last),
        Some(layout::REPORT_AREA_BYTES - 16)
    );
    assert_eq!(item_report_offset(last + 1), None);
    assert!(DepthReportPlan::from_indices(&depth(B, A), [last]).is_ok());
    assert_eq!(
        DepthReportPlan::from_indices(&depth(B, A), [1, last + 1]),
        Err(PlanRefusal::OutsideArea {
            item: 1,
            index: last + 1
        })
    );
    assert_eq!(
        DepthReportPlan::from_indices(&depth(B, A), [u16::MAX]),
        Err(PlanRefusal::OutsideArea {
            item: 0,
            index: u16::MAX
        })
    );
}

#[test]
fn plans_are_refused_for_other_runs_and_ambiguous_records() {
    let main = input(RunKind::Main, Some(ReportPair { a: A, b: 0x8001 }));
    assert_eq!(
        DepthReportPlan::from_indices(&main, [1]),
        Err(PlanRefusal::NotDepth(RunKind::Main))
    );
    assert_eq!(
        DepthReportPlan::from_indices(&input(RunKind::Depth, None), [1]),
        Err(PlanRefusal::NoReportPair)
    );
    assert_eq!(
        DepthReportPlan::from_indices(&depth(A, A), [1]),
        Err(PlanRefusal::FinalPairShared(A))
    );
    assert_eq!(
        DepthReportPlan::from_indices(&depth(B, A), [4, 9, 4]),
        Err(PlanRefusal::DuplicateIndex { item: 2, index: 4 })
    );
    // An item whose record is B's or A's.
    assert_eq!(
        DepthReportPlan::from_indices(&depth(0x8110 + 5, A), [2, 5]),
        Err(PlanRefusal::OnFinalPair { item: 1, index: 5 })
    );
    assert_eq!(
        DepthReportPlan::from_indices(&depth(B, 0x8110 + 3), [3]),
        Err(PlanRefusal::OnFinalPair { item: 0, index: 3 })
    );
    // An empty cohort still has its final pair.
    let empty = DepthReportPlan::from_indices(&depth(B, A), []).unwrap();
    assert!(empty.items().is_empty());
}

// --- The query table ----------------------------------------------------------------------------

fn query(pass: u32, first_draw: u32, draw_count: u32, slot: u32) -> OcclusionQuery {
    OcclusionQuery {
        pass,
        first_draw,
        draw_count,
        slot,
    }
}

#[test]
fn drawn_items_get_one_query_each_in_draw_order() {
    let plan = DepthReportPlan::from_indices(&depth(B, A), [10, 20, 30, 40, 50]).unwrap();
    let table = plan
        .query_table(
            &[
                range(0, 6, 2), // item 0: the last draws
                None,           // item 1: not drawn
                range(0, 0, 3), // item 2: three draws (several segments)
                range(0, 3, 0), // item 3: an empty range is not drawn
                range(0, 3, 3), // item 4
            ],
            &[8],
            Precision::Exact,
        )
        .unwrap();
    assert_eq!(
        table.queries(),
        [query(0, 0, 3, 0), query(0, 3, 3, 1), query(0, 6, 2, 2)]
    );
    assert_eq!(table.flags(), QUERY_PRECISE);
    assert_eq!(table.slots(), 3);
    let slots: Vec<(usize, u32)> = (0..3)
        .map(|s| table.slot(s).map(|r| (r.item, r.offset)).unwrap())
        .collect();
    assert_eq!(slots, [(2, offset(30)), (4, offset(50)), (0, offset(10))]);
    assert_eq!(table.slot(3), None);
}

#[test]
fn queries_follow_pass_order_and_visibility_queries_are_not_precise() {
    let plan = DepthReportPlan::from_indices(&depth(B, A), [1, 2]).unwrap();
    let table = plan
        .query_table(
            &[range(1, 0, 1), range(0, 4, 1)],
            &[5, 1],
            Precision::Visibility,
        )
        .unwrap();
    assert_eq!(table.queries(), [query(0, 4, 1, 0), query(1, 0, 1, 1)]);
    assert_eq!(table.flags(), 0);
    assert_eq!(table.slot(0).unwrap().index, 2);
}

#[test]
fn a_packet_that_draws_nothing_has_no_queries_and_no_flags() {
    let plan = DepthReportPlan::from_indices(&depth(B, A), [1, 2]).unwrap();
    let table = plan
        .query_table(&[None, range(0, 0, 0)], &[0], Precision::Exact)
        .unwrap();
    assert!(table.queries().is_empty());
    assert_eq!(table.flags(), 0);
}

#[test]
fn bad_draw_ranges_are_refused_with_the_item_at_fault() {
    let plan = DepthReportPlan::from_indices(&depth(B, A), [1, 2, 3]).unwrap();
    assert_eq!(
        plan.query_table(&[None, None], &[4], Precision::Exact),
        Err(TableRefusal::ItemCount {
            items: 3,
            ranges: 2
        })
    );
    // Items 0 and 2 overlap; item 2 sorts second.
    assert_eq!(
        plan.query_table(
            &[range(0, 0, 2), None, range(0, 1, 2)],
            &[4],
            Precision::Exact
        ),
        Err(TableRefusal::Queries {
            item: Some(2),
            error: OcclusionError::Order { index: 1 }
        })
    );
    assert_eq!(
        plan.query_table(&[None, range(0, 3, 2), None], &[4], Precision::Exact),
        Err(TableRefusal::Queries {
            item: Some(1),
            error: OcclusionError::Range { index: 0 }
        })
    );
    assert_eq!(
        plan.query_table(&[range(2, 0, 1), None, None], &[4], Precision::Exact),
        Err(TableRefusal::Queries {
            item: Some(0),
            error: OcclusionError::Pass { index: 0 }
        })
    );
}

// --- Writing the reports ------------------------------------------------------------------------

/// A report area that records every write and can refuse the `fail_at`-th.
struct Area {
    bytes: Vec<u8>,
    writes: Vec<(u32, usize)>,
    fail_at: Option<usize>,
}

impl Area {
    fn new() -> Self {
        Self {
            bytes: vec![0xEE; layout::REPORT_AREA_BYTES as usize],
            writes: Vec::new(),
            fail_at: None,
        }
    }
    fn write(&mut self, offset: u32, bytes: &[u8]) -> Result<(), &'static str> {
        if self.fail_at == Some(self.writes.len()) {
            return Err("refused");
        }
        let at = offset as usize;
        self.bytes[at..at + bytes.len()].copy_from_slice(bytes);
        self.writes.push((offset, bytes.len()));
        Ok(())
    }
    fn record(&self, offset: u32) -> &[u8] {
        &self.bytes[offset as usize..offset as usize + 16]
    }
}

fn table(precision: Precision) -> DepthQueryTable {
    DepthReportPlan::from_indices(&depth(B, A), [10, 20, 30])
        .unwrap()
        .query_table(&[range(0, 2, 1), None, range(0, 0, 2)], &[3], precision)
        .unwrap()
}

const DONE: u32 = TERMINAL | QUERY_RESULTS;

#[test]
fn reports_go_value_first_in_slot_order_then_b_then_a() {
    let table = table(Precision::Exact);
    let mut area = Area::new();
    let counts = [0u64, 77];
    let written = table
        .write_reports(
            QueryReceipt {
                flags: DONE,
                counts: Some(&counts),
            },
            1_000,
            |o, b| area.write(o, b),
        )
        .unwrap();
    assert_eq!(
        written,
        Written {
            items: 2,
            final_value: 77
        }
    );
    // Slot 0 is item 2 (index 30), slot 1 is item 0 (index 10); item 1 is untouched.
    let order = [offset(30), offset(10), 0x8_0000, 0x8_0160];
    let expected: Vec<(u32, usize)> = order.iter().flat_map(|&o| [(o, 12), (o + 12, 4)]).collect();
    assert_eq!(area.writes, expected);
    assert_eq!(area.record(offset(30)), rsx_report_record(1_000, 0));
    assert_eq!(area.record(offset(10)), rsx_report_record(1_001, 77));
    assert_eq!(area.record(0x8_0000), rsx_report_record(1_002, 77));
    assert_eq!(area.record(0x8_0160), rsx_report_record(1_003, 77));
    assert!(area.record(offset(20)).iter().all(|&b| b == 0xEE));
}

#[test]
fn counts_beyond_the_value_word_saturate() {
    let table = table(Precision::Exact);
    let mut area = Area::new();
    let counts = [u64::from(u32::MAX) + 5, 1 << 40];
    table
        .write_reports(
            QueryReceipt {
                flags: DONE,
                counts: Some(&counts),
            },
            0,
            |o, b| area.write(o, b),
        )
        .unwrap();
    for at in [offset(30), offset(10), 0x8_0000, 0x8_0160] {
        assert_eq!(&area.record(at)[8..], [0xFF, 0xFF, 0xFF, 0xFF, 0, 0, 0, 0]);
    }
}

#[test]
fn an_empty_packet_writes_only_the_pair_with_a_zero_count() {
    let table = DepthReportPlan::from_indices(&depth(B, A), [5])
        .unwrap()
        .query_table(&[None], &[0], Precision::Exact)
        .unwrap();
    let mut area = Area::new();
    // A packet without queries carries no counts and no result flag.
    let written = table
        .write_reports(
            QueryReceipt {
                flags: TERMINAL,
                counts: None,
            },
            9,
            |o, b| area.write(o, b),
        )
        .unwrap();
    assert_eq!(
        written,
        Written {
            items: 0,
            final_value: 0
        }
    );
    assert_eq!(
        area.writes,
        [(0x8_0000, 12), (0x8_000C, 4), (0x8_0160, 12), (0x8_016C, 4)]
    );
    assert_eq!(area.record(0x8_0160), rsx_report_record(10, 0));
}

#[test]
fn missing_lost_or_mismatched_counts_decline_before_any_write() {
    let table = table(Precision::Exact);
    let two = [1u64, 2];
    let cases: [(u32, Option<&[u64]>, Decline); 7] = [
        (QUERY_RESULTS, Some(&two), Decline::NotTerminal),
        (DONE | FAILED, Some(&two), Decline::Failed),
        (TERMINAL | QUERY_LOST, None, Decline::Lost),
        (DONE | QUERY_LOST, Some(&two), Decline::Lost),
        (TERMINAL, Some(&two), Decline::NoCounts),
        (DONE, None, Decline::NoCounts),
        (
            DONE,
            Some(&[1, 2, 3]),
            Decline::SlotCount {
                slots: 2,
                counts: 3,
            },
        ),
    ];
    for (flags, counts, decline) in cases {
        let mut area = Area::new();
        assert_eq!(
            table.write_reports(QueryReceipt { flags, counts }, 0, |o, b| area.write(o, b)),
            Err(WriteError::Declined(decline)),
            "flags {flags:#x}"
        );
        assert!(area.writes.is_empty());
    }
    let mut area = Area::new();
    assert_eq!(
        table.write_reports(
            QueryReceipt {
                flags: DONE,
                counts: Some(&two)
            },
            u64::MAX - 2,
            |o, b| area.write(o, b)
        ),
        Err(WriteError::Declined(Decline::Timestamp))
    );
    assert!(area.writes.is_empty());
    // The last time stamp that fits is accepted.
    assert!(
        table
            .write_reports(
                QueryReceipt {
                    flags: DONE,
                    counts: Some(&two)
                },
                u64::MAX - 3,
                |o, b| area.write(o, b)
            )
            .is_ok()
    );
}

#[test]
fn a_refused_write_stops_the_reports_and_names_the_records_completed() {
    let table = table(Precision::Exact);
    let counts = [3u64, 4];
    // The fourth write is the second record's completion word.
    let mut area = Area::new();
    area.fail_at = Some(3);
    assert_eq!(
        table.write_reports(
            QueryReceipt {
                flags: DONE,
                counts: Some(&counts)
            },
            0,
            |o, b| area.write(o, b)
        ),
        Err(WriteError::Write {
            completed: 1,
            error: RsxReportError::Write(1, "refused")
        })
    );
    assert_eq!(area.writes.len(), 3);
    // The pair is never written once an item's record failed.
    assert!(area.writes.iter().all(|&(o, _)| o < 0x8_1100 + 16 * 31));
    assert!(area.record(0x8_0000).iter().all(|&b| b == 0xEE));
}

#[test]
fn releasing_the_pair_writes_only_completion_words() {
    let table = table(Precision::Exact);
    let mut area = Area::new();
    table.release_final_pair(|o, b| area.write(o, b)).unwrap();
    assert_eq!(area.writes, [(0x8_000C, 4), (0x8_016C, 4)]);
    assert_eq!(area.record(0x8_0000)[..12], [0xEE; 12]);
    assert_eq!(area.record(0x8_0000)[12..], [0; 4]);
    let mut area = Area::new();
    area.fail_at = Some(1);
    assert_eq!(
        table.release_final_pair(|o, b| area.write(o, b)),
        Err(WriteError::Write {
            completed: 1,
            error: RsxReportError::Write(1, "refused")
        })
    );
}
