//! DepthNormal's occlusion reports on retail 2.12, from native queries.
//!
//! The behaviour is specified in
//! `docs/render-frontend/behavior/material-flush-job-v212.md` ("Reports") and
//! the plan in `docs/render-frontend/design/main-cutover.md` ("Interfaces to
//! build", item 6). In short:
//!
//! - every item the run draws gets one zpass report: the samples that pass
//!   the depth and stencil tests over all of that item's draws. An item the
//!   run does not draw gets none, and its record keeps whatever it held;
//! - an item's report lands in the per-item report array, which starts at
//!   report-area offset [`layout::ITEM_REPORTS`]: the item with index `i`
//!   (its position in the shared item-record array, the value its cohort list
//!   holds) owns the 16-byte record at `ITEM_REPORTS + 16 × i`. Neither the
//!   cohort order nor the item record's contents change the offset;
//! - after the last item, the run reports at `16 × B` and then at `16 × A`
//!   (B and A from the root input). Nothing is drawn and nothing clears the
//!   counter after the last item, so both carry the last item's count. Main's
//!   sort jobs are held until the record at `16 × B` completes (read from the
//!   game's code, not traced), so that record completes only after every
//!   per-item record.
//!
//! Three steps, none of which touches guest memory until the last:
//!
//! 1. [`DepthReportPlan::new`]: from the run's decoded root input and its
//!    owned cohort, the report offset of every cohort item and the final pair.
//! 2. [`DepthReportPlan::query_table`]: from the packet's draw range of each
//!    item, the ABI4 query table: one query bracketing each drawn item's
//!    draws, in draw order, with the report offset of each result slot.
//! 3. [`DepthQueryTable::write_reports`]: once the packet's receipt is
//!    terminal and carries its counts, every per-item record in slot order,
//!    then the pair, each through [`mag_render::occlusion::write_rsx_report`]
//!    (value first, completion word last). Every check is made before the
//!    first write. Lost or missing counts decline, and nothing is written:
//!    never zeros in place of counts.
//!
//! A declined write leaves the record at `16 × B` armed, and Main's sort jobs
//! wait on it. [`DepthQueryTable::release_final_pair`] completes the pair
//! without a value, for a host that must let them go.
//!
//! Report-area offsets are what the RSX's `GET_REPORT` carries. Where the area
//! lies in guest memory is the host's mapping; every write goes through the
//! caller's `write(offset, bytes)`.
//!
//! Nothing here runs unless a host calls it.
use mag_render::occlusion::{OcclusionError, OcclusionQueries, RsxReportError, write_rsx_report};
use mag_render_abi::packet::{OcclusionQuery, QUERY_PRECISE};

use crate::cohort::OwnedVisibilityCohort;
use crate::v212_stream_terminal::{RootInput, RunKind};

/// Report-area interface facts, each with its evidence in the behaviour
/// document.
pub mod layout {
    /// Offset of the report of item 0: the start of the per-item report
    /// array that the sort kick hands to every sort job.
    pub const ITEM_REPORTS: u32 = 0x8_1100;
    /// Bytes of one RSX report record.
    pub const REPORT_BYTES: u32 = 16;
    /// Bytes of the RSX report area: 65,536 records of 16 bytes.
    pub const REPORT_AREA_BYTES: u32 = 0x10_0000;
    /// Where the completion word sits in a record.
    pub const COMPLETION_WORD: u32 = 12;
}

/// The receipt flags this writer reads (`MAG_RENDER_CLIENT_*` in
/// `src/mag_render_client.h`).
pub mod receipt_flags {
    pub const TERMINAL: u32 = 4;
    pub const FAILED: u32 = 8;
    pub const QUERY_RESULTS: u32 = 16;
    pub const QUERY_LOST: u32 = 32;
}

/// The report record one cohort item owns.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ItemReport {
    /// The item's position in the cohort.
    pub item: usize,
    /// The item's index in the shared item-record array.
    pub index: u16,
    /// The report-area offset of its record.
    pub offset: u32,
}

/// The run's two closing reports, written in this order after every item.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct FinalPair {
    /// `16 × B`: the record Main's sort jobs wait on.
    pub b: u32,
    /// `16 × A`.
    pub a: u32,
}

/// Why no plan was made.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum PlanRefusal {
    /// The root input is not DepthNormal's.
    NotDepth(RunKind),
    /// The root input carries no report pair.
    NoReportPair,
    /// B and A name the same record (never recorded).
    FinalPairShared(u16),
    /// The item's record would lie past the end of the report area.
    OutsideArea { item: usize, index: u16 },
    /// Two cohort items share an index, so they would share a record.
    DuplicateIndex { item: usize, index: u16 },
    /// The item's record is one of the final pair's.
    OnFinalPair { item: usize, index: u16 },
}

/// The report offset of every cohort item, in cohort order, and the final
/// pair.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct DepthReportPlan {
    items: Vec<ItemReport>,
    final_pair: FinalPair,
}

/// The report-area offset of item `index`'s record, if it fits the area.
pub fn item_report_offset(index: u16) -> Option<u32> {
    let offset = layout::ITEM_REPORTS + layout::REPORT_BYTES * u32::from(index);
    (offset + layout::REPORT_BYTES <= layout::REPORT_AREA_BYTES).then_some(offset)
}

impl DepthReportPlan {
    /// Plans the reports of a DepthNormal run over its owned cohort.
    pub fn new(input: &RootInput, cohort: &OwnedVisibilityCohort) -> Result<Self, PlanRefusal> {
        Self::from_indices(input, cohort.items().iter().map(|item| item.source_index))
    }

    /// Plans the reports of a DepthNormal run whose cohort holds `indices`,
    /// in cohort order.
    pub fn from_indices(
        input: &RootInput,
        indices: impl IntoIterator<Item = u16>,
    ) -> Result<Self, PlanRefusal> {
        if input.kind != RunKind::Depth {
            return Err(PlanRefusal::NotDepth(input.kind));
        }
        let pair = input.reports.ok_or(PlanRefusal::NoReportPair)?;
        if pair.a == pair.b {
            return Err(PlanRefusal::FinalPairShared(pair.a));
        }
        let final_pair = FinalPair {
            b: layout::REPORT_BYTES * u32::from(pair.b),
            a: layout::REPORT_BYTES * u32::from(pair.a),
        };
        let mut used = vec![false; usize::from(u16::MAX) + 1];
        let mut items = Vec::new();
        for (item, index) in indices.into_iter().enumerate() {
            let offset =
                item_report_offset(index).ok_or(PlanRefusal::OutsideArea { item, index })?;
            if offset == final_pair.b || offset == final_pair.a {
                return Err(PlanRefusal::OnFinalPair { item, index });
            }
            if std::mem::replace(&mut used[usize::from(index)], true) {
                return Err(PlanRefusal::DuplicateIndex { item, index });
            }
            items.push(ItemReport {
                item,
                index,
                offset,
            });
        }
        Ok(Self { items, final_pair })
    }

    /// Every cohort item's record, in cohort order.
    pub fn items(&self) -> &[ItemReport] {
        &self.items
    }

    pub fn final_pair(&self) -> FinalPair {
        self.final_pair
    }

    /// The query table of a DepthNormal packet. `draws[k]` is the packet's
    /// draw range of cohort item `k` (`None` or an empty range when the packet
    /// does not draw it); `pass_draws[p]` is the number of draws of packet
    /// pass `p`. Each drawn item gets one query over its range. Slots follow
    /// draw order (pass, then first draw), which is the order the original
    /// writes its reports in.
    pub fn query_table(
        &self,
        draws: &[Option<ItemDraws>],
        pass_draws: &[usize],
        precision: Precision,
    ) -> Result<DepthQueryTable, TableRefusal> {
        if draws.len() != self.items.len() {
            return Err(TableRefusal::ItemCount {
                items: self.items.len(),
                ranges: draws.len(),
            });
        }
        let mut drawn: Vec<(ItemDraws, usize)> = draws
            .iter()
            .enumerate()
            .filter_map(|(item, range)| {
                range
                    .filter(|range| range.draw_count != 0)
                    .map(|range| (range, item))
            })
            .collect();
        drawn.sort_by_key(|(range, _)| (range.pass, range.first_draw));
        let queries = drawn
            .iter()
            .enumerate()
            .map(|(slot, (range, _))| OcclusionQuery {
                pass: range.pass,
                first_draw: range.first_draw,
                draw_count: range.draw_count,
                slot: slot as u32,
            })
            .collect();
        let flags = if drawn.is_empty() {
            0
        } else {
            precision.flags()
        };
        let queries = OcclusionQueries::new(queries, flags, pass_draws).map_err(|error| {
            TableRefusal::Queries {
                item: query_item(error).map(|slot| drawn[slot].1),
                error,
            }
        })?;
        Ok(DepthQueryTable {
            queries,
            flags,
            slots: drawn.iter().map(|&(_, item)| self.items[item]).collect(),
            final_pair: self.final_pair,
        })
    }
}

fn query_item(error: OcclusionError) -> Option<usize> {
    match error {
        OcclusionError::Pass { index }
        | OcclusionError::Range { index }
        | OcclusionError::Order { index }
        | OcclusionError::Slot { index } => Some(index),
        OcclusionError::Flags | OcclusionError::Capacity => None,
    }
}

/// The packet draws of one item: `draw_count` draws of pass `pass` from
/// `first_draw` on (packet-local indices).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ItemDraws {
    pub pass: u32,
    pub first_draw: u32,
    pub draw_count: u32,
}

/// What the counts must be.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Precision {
    /// Exact sample counts, as the RSX reports them. Which reading the game's
    /// consumers make of a count is not established, so this is the default
    /// choice.
    Exact,
    /// Zero for no sample, any non-zero count otherwise. Correct only if every
    /// consumer reads the records as visible or not.
    Visibility,
}

impl Precision {
    fn flags(self) -> u32 {
        match self {
            Self::Exact => QUERY_PRECISE,
            Self::Visibility => 0,
        }
    }
}

/// Why no query table was made.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum TableRefusal {
    /// One draw range per cohort item is needed.
    ItemCount { items: usize, ranges: usize },
    /// The ranges do not make a valid query set: a pass the packet lacks, a
    /// range past its pass's draws, two items' ranges overlapping, or more
    /// queries than a packet takes. `item` names the cohort item when one
    /// query is at fault.
    Queries {
        item: Option<usize>,
        error: OcclusionError,
    },
}

/// The query table of one DepthNormal packet and the record each result slot
/// is written to.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct DepthQueryTable {
    queries: OcclusionQueries,
    flags: u32,
    slots: Vec<ItemReport>,
    final_pair: FinalPair,
}

/// The terminal receipt of a DepthNormal packet as far as its queries go:
/// its flags and the counts taken for its ticket, one per slot in slot order.
#[derive(Clone, Copy, Debug)]
pub struct QueryReceipt<'a> {
    pub flags: u32,
    pub counts: Option<&'a [u64]>,
}

/// Why nothing was written.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Decline {
    /// The receipt is not terminal yet.
    NotTerminal,
    /// The submission failed.
    Failed,
    /// The counts could not be read.
    Lost,
    /// The packet has queries, but the receipt carries no counts for them.
    NoCounts,
    /// The counts do not match the table's slots.
    SlotCount { slots: usize, counts: usize },
    /// The records' time stamps would pass the end of 64 bits.
    Timestamp,
}

/// Why writing stopped. Nothing is written again; `completed` records were
/// written whole before the failure.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum WriteError<E> {
    Declined(Decline),
    Write {
        completed: usize,
        error: RsxReportError<E>,
    },
}

/// What a completed write wrote.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Written {
    /// Per-item records.
    pub items: usize,
    /// The value both records of the final pair carry.
    pub final_value: u64,
}

impl DepthQueryTable {
    /// The packet's query table, sorted, with slots `0 .. slots()`.
    pub fn queries(&self) -> &[OcclusionQuery] {
        self.queries.queries()
    }
    /// The packet's query flag word.
    pub fn flags(&self) -> u32 {
        self.flags
    }
    pub fn slots(&self) -> usize {
        self.slots.len()
    }
    /// The record result slot `slot` is written to.
    pub fn slot(&self, slot: usize) -> Option<ItemReport> {
        self.slots.get(slot).copied()
    }
    pub fn final_pair(&self) -> FinalPair {
        self.final_pair
    }

    /// Writes the run's reports from the packet's terminal receipt: each
    /// slot's count into its item's record, in slot order, then the final
    /// pair (B, then A) with the last slot's count, or 0 when the packet drew
    /// nothing. Record `k` carries time stamp `timestamp + k`. Each record's
    /// value goes before its completion word. Every check comes before the
    /// first write; a writer failure stops the writes.
    pub fn write_reports<E>(
        &self,
        receipt: QueryReceipt<'_>,
        timestamp: u64,
        mut write: impl FnMut(u32, &[u8]) -> Result<(), E>,
    ) -> Result<Written, WriteError<E>> {
        let counts = self.check(receipt).map_err(WriteError::Declined)?;
        // The pair follows the slots: the last record is number `slots + 1`.
        timestamp
            .checked_add(self.slots.len() as u64 + 1)
            .ok_or(WriteError::Declined(Decline::Timestamp))?;
        let final_value = counts.last().copied().unwrap_or(0);
        let pair = [self.final_pair.b, self.final_pair.a];
        let records = self
            .slots
            .iter()
            .zip(counts)
            .map(|(report, &count)| (report.offset, count))
            .chain(pair.into_iter().map(|offset| (offset, final_value)));
        for (completed, (offset, count)) in records.enumerate() {
            write_rsx_report(offset, timestamp + completed as u64, count, &mut write)
                .map_err(|error| WriteError::Write { completed, error })?;
        }
        Ok(Written {
            items: counts.len(),
            final_value,
        })
    }

    /// Completes the final pair (B, then A) without writing a value or a time
    /// stamp: only each record's completion word. For a host whose packet's
    /// counts were lost or never came, so that Main's sort jobs, which wait on
    /// the record at `16 × B`, are not held for ever. The per-item records
    /// keep what they held.
    pub fn release_final_pair<E>(
        &self,
        mut write: impl FnMut(u32, &[u8]) -> Result<(), E>,
    ) -> Result<(), WriteError<E>> {
        for (completed, offset) in [self.final_pair.b, self.final_pair.a]
            .into_iter()
            .enumerate()
        {
            write(offset + layout::COMPLETION_WORD, &[0; 4]).map_err(|error| {
                WriteError::Write {
                    completed,
                    error: RsxReportError::Write(1, error),
                }
            })?;
        }
        Ok(())
    }

    fn check<'a>(&self, receipt: QueryReceipt<'a>) -> Result<&'a [u64], Decline> {
        use receipt_flags::*;
        if receipt.flags & TERMINAL == 0 {
            return Err(Decline::NotTerminal);
        }
        if receipt.flags & FAILED != 0 {
            return Err(Decline::Failed);
        }
        if receipt.flags & QUERY_LOST != 0 {
            return Err(Decline::Lost);
        }
        let counts = if self.slots.is_empty() {
            receipt.counts.unwrap_or(&[])
        } else if receipt.flags & QUERY_RESULTS == 0 {
            return Err(Decline::NoCounts);
        } else {
            receipt.counts.ok_or(Decline::NoCounts)?
        };
        if counts.len() != self.slots.len() {
            return Err(Decline::SlotCount {
                slots: self.slots.len(),
                counts: counts.len(),
            });
        }
        Ok(counts)
    }
}
