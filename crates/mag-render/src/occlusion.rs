//! Occlusion query sets and the RSX report record they can be written as.
//!
//! A query set brackets ranges of a scene's draws. The backend counts the
//! samples that pass the depth and stencil tests over each range and returns
//! one plain sample count per result slot, once the GPU has completed the
//! submission. Nothing here reads guest memory or knows where a game keeps its
//! reports: [`write_rsx_report`] formats a count into the public 16-byte RSX
//! report record and hands the bytes to a caller-supplied writer.
pub use mag_render_abi::packet::{MAX_OCCLUSION_QUERIES, OcclusionQuery, QUERY_PRECISE};

/// Why a query set was refused. `index` is the offending query's position.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum OcclusionError {
    /// Unknown flag bits, or flags without any query.
    Flags,
    /// More queries than [`MAX_OCCLUSION_QUERIES`].
    Capacity,
    /// The query names a pass the scene does not have.
    Pass { index: usize },
    /// The draw range runs past the end of its pass.
    Range { index: usize },
    /// The query starts before the previous one ends (queries are sorted by
    /// pass, then first draw, and never overlap).
    Order { index: usize },
    /// The result slot is outside `0 .. count` or used twice.
    Slot { index: usize },
}

/// A validated query set. Slots are exactly `0 .. queries.len()`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct OcclusionQueries {
    precise: bool,
    queries: Vec<OcclusionQuery>,
}

impl OcclusionQueries {
    /// Validate `queries` against a scene whose pass `p` has
    /// `pass_draws[p]` draws. `flags` is the packet's query flag word.
    pub fn new(
        queries: Vec<OcclusionQuery>,
        flags: u32,
        pass_draws: &[usize],
    ) -> Result<Self, OcclusionError> {
        validate(&queries, flags, pass_draws)?;
        Ok(Self {
            precise: flags & QUERY_PRECISE != 0,
            queries,
        })
    }
    /// Whether every count must be exact.
    pub fn precise(&self) -> bool {
        self.precise
    }
    pub fn queries(&self) -> &[OcclusionQuery] {
        &self.queries
    }
    /// Number of result slots (equal to the number of queries).
    pub fn slots(&self) -> usize {
        self.queries.len()
    }
}

/// Check a raw query table. Empty tables are valid only with zero flags.
pub fn validate(
    queries: &[OcclusionQuery],
    flags: u32,
    pass_draws: &[usize],
) -> Result<(), OcclusionError> {
    if flags & !QUERY_PRECISE != 0 || (queries.is_empty() && flags != 0) {
        return Err(OcclusionError::Flags);
    }
    if queries.len() > MAX_OCCLUSION_QUERIES as usize {
        return Err(OcclusionError::Capacity);
    }
    let mut used = vec![false; queries.len()];
    // End of the previous query, as (pass, first draw after it).
    let mut previous: Option<(u32, u64)> = None;
    for (index, q) in queries.iter().enumerate() {
        let draws = *pass_draws
            .get(q.pass as usize)
            .ok_or(OcclusionError::Pass { index })?;
        let end = u64::from(q.first_draw) + u64::from(q.draw_count);
        if end > draws as u64 {
            return Err(OcclusionError::Range { index });
        }
        if let Some((pass, after)) = previous
            && (q.pass < pass || q.pass == pass && u64::from(q.first_draw) < after)
        {
            return Err(OcclusionError::Order { index });
        }
        previous = Some((q.pass, end));
        let slot = used
            .get_mut(q.slot as usize)
            .ok_or(OcclusionError::Slot { index })?;
        if std::mem::replace(slot, true) {
            return Err(OcclusionError::Slot { index });
        }
    }
    Ok(())
}

/// Bytes in one RSX report record.
pub const RSX_REPORT_BYTES: u32 = 16;

/// The 16-byte RSX report record, big-endian as the guest reads it: a 64-bit
/// timestamp, the 32-bit value, then a 32-bit zero word that completes it.
pub fn rsx_report_record(timestamp: u64, value: u32) -> [u8; 16] {
    let mut record = [0; 16];
    record[..8].copy_from_slice(&timestamp.to_be_bytes());
    record[8..12].copy_from_slice(&value.to_be_bytes());
    record
}

/// A zpass report value for `samples`: the report's value word is 32 bits,
/// so larger counts saturate rather than wrap.
pub fn rsx_zpass_value(samples: u64) -> u32 {
    u32::try_from(samples).unwrap_or(u32::MAX)
}

/// Why a report was not written.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum RsxReportError<E> {
    /// The offset is not a multiple of 16, or the record would run past the
    /// end of a 32-bit report area offset.
    Offset,
    /// The writer refused; `0` was the first (timestamp and value) write,
    /// `1` the completion word.
    Write(u8, E),
}

/// Write a zpass sample count as the RSX report record at report-area offset
/// `offset`. `write(offset, bytes)` stores bytes at a report-area offset. The
/// timestamp and value go first, then the zero completion word, so a reader
/// that sees the completion word also sees the value. Nothing else is written.
pub fn write_rsx_report<E>(
    offset: u32,
    timestamp: u64,
    samples: u64,
    mut write: impl FnMut(u32, &[u8]) -> Result<(), E>,
) -> Result<(), RsxReportError<E>> {
    if !offset.is_multiple_of(RSX_REPORT_BYTES) || offset.checked_add(RSX_REPORT_BYTES).is_none() {
        return Err(RsxReportError::Offset);
    }
    let record = rsx_report_record(timestamp, rsx_zpass_value(samples));
    write(offset, &record[..12]).map_err(|e| RsxReportError::Write(0, e))?;
    write(offset + 12, &record[12..]).map_err(|e| RsxReportError::Write(1, e))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn q(pass: u32, first_draw: u32, draw_count: u32, slot: u32) -> OcclusionQuery {
        OcclusionQuery {
            pass,
            first_draw,
            draw_count,
            slot,
        }
    }

    #[test]
    fn sorted_disjoint_ranges_with_a_slot_permutation_are_accepted() {
        let set = OcclusionQueries::new(
            vec![q(0, 0, 2, 2), q(0, 2, 0, 0), q(0, 2, 1, 3), q(1, 0, 4, 1)],
            QUERY_PRECISE,
            &[3, 4],
        )
        .unwrap();
        assert!(set.precise());
        assert_eq!(set.slots(), 4);
        assert_eq!(set.queries()[3], q(1, 0, 4, 1));
        assert_eq!(validate(&[], 0, &[1]), Ok(()));
    }

    #[test]
    fn bad_tables_are_refused_with_the_offending_query() {
        let draws = [3, 4];
        let refused = |queries: &[OcclusionQuery], flags| validate(queries, flags, &draws);
        assert_eq!(refused(&[], QUERY_PRECISE), Err(OcclusionError::Flags));
        assert_eq!(refused(&[q(0, 0, 1, 0)], 2), Err(OcclusionError::Flags));
        assert_eq!(
            refused(&[q(0, 0, 1, 0), q(2, 0, 1, 1)], 0),
            Err(OcclusionError::Pass { index: 1 })
        );
        assert_eq!(
            refused(&[q(0, 2, 2, 0)], 0),
            Err(OcclusionError::Range { index: 0 })
        );
        assert_eq!(
            refused(&[q(0, u32::MAX, 2, 0)], 0),
            Err(OcclusionError::Range { index: 0 })
        );
        assert_eq!(
            refused(&[q(0, 0, 2, 0), q(0, 1, 1, 1)], 0),
            Err(OcclusionError::Order { index: 1 })
        );
        assert_eq!(
            refused(&[q(1, 0, 1, 0), q(0, 2, 1, 1)], 0),
            Err(OcclusionError::Order { index: 1 })
        );
        assert_eq!(
            refused(&[q(0, 0, 1, 0), q(0, 1, 1, 0)], 0),
            Err(OcclusionError::Slot { index: 1 })
        );
        assert_eq!(
            refused(&[q(0, 0, 1, 2), q(0, 1, 1, 0)], 0),
            Err(OcclusionError::Slot { index: 0 })
        );
        let many = vec![q(0, 0, 0, 0); MAX_OCCLUSION_QUERIES as usize + 1];
        assert_eq!(refused(&many, 0), Err(OcclusionError::Capacity));
    }

    #[test]
    fn report_record_is_big_endian_timestamp_value_and_zero_completion() {
        assert_eq!(
            rsx_report_record(0x0102_0304_0506_0708, 0x1122_3344),
            [1, 2, 3, 4, 5, 6, 7, 8, 0x11, 0x22, 0x33, 0x44, 0, 0, 0, 0]
        );
        assert_eq!(rsx_zpass_value(7), 7);
        assert_eq!(rsx_zpass_value(u64::from(u32::MAX) + 1), u32::MAX);
    }

    #[test]
    fn report_is_written_at_the_offset_value_first_and_completion_last() {
        let mut area = [0xAAu8; 64];
        let mut order = Vec::new();
        write_rsx_report(32, 5, 300, |offset, bytes| {
            order.push((offset, bytes.len()));
            area[offset as usize..offset as usize + bytes.len()].copy_from_slice(bytes);
            Ok::<(), ()>(())
        })
        .unwrap();
        assert_eq!(order, [(32, 12), (44, 4)]);
        assert_eq!(&area[32..48], &rsx_report_record(5, 300));
        assert!(area[..32].iter().chain(&area[48..]).all(|&b| b == 0xAA));
    }

    #[test]
    fn misaligned_or_overflowing_offsets_and_writer_refusals_are_reported() {
        let never = |_: u32, _: &[u8]| -> Result<(), ()> { panic!("no write expected") };
        assert_eq!(
            write_rsx_report(8, 0, 1, never),
            Err(RsxReportError::Offset)
        );
        assert_eq!(
            write_rsx_report(u32::MAX - 15, 0, 1, never),
            Err(RsxReportError::Offset)
        );
        let mut calls = 0;
        assert_eq!(
            write_rsx_report(16, 0, 1, |_, _| {
                calls += 1;
                if calls == 2 { Err("full") } else { Ok(()) }
            }),
            Err(RsxReportError::Write(1, "full"))
        );
    }
}
