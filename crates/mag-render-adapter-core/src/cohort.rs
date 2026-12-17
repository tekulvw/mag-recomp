//! Owned retained-visibility records copied at a real source publication.
//!
//! This is not FrameInput: world/camera epochs and asset writer/read lifetimes
//! are not created by these bytes or by the observed producer invocation ID.
use core::mem::size_of;
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum CohortError {
    InvalidIdentity,
    BudgetExceeded,
    AllocationFailed,
    Invalidated,
    GroupPopulation,
    UnsortedShard,
    Incomplete,
}
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CohortHeader {
    pub vm: u64,
    pub source_invocation: u64,
    pub ppu_owner: u64,
    pub pass_occurrence: u64,
    /// Actual accepted execution-loop association; zero means unassociated.
    /// This is not a camera, asset or content publication epoch.
    pub execution_update: u64,
    pub camera: u32,
    pub group_counts: [[u32; 16]; 4],
}
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CohortItem {
    pub shard: u8,
    pub source_index: u16,
    /// The item's census group (0–15). v1.0 keeps it in bits 7–4 of the item record's byte 0
    /// ([`CohortBuilder::push`]); the caller supplies it for a build that keeps it elsewhere
    /// ([`CohortBuilder::push_grouped`]).
    pub group: u8,
    pub mbi: [u8; 32],
    pub transform: Option<[u8; 112]>,
}
#[derive(Debug)]
pub struct OwnedVisibilityCohort {
    header: CohortHeader,
    items: Vec<CohortItem>,
}
impl OwnedVisibilityCohort {
    pub fn header(&self) -> &CohortHeader {
        &self.header
    }
    pub fn items(&self) -> &[CohortItem] {
        &self.items
    }
}
/// Main's authored semantic comparison key. This selects ordering only; it
/// does not interpret material/geometry resources or remove any material group.
///
/// Items compare by census group first. Within group 15 they compare by the record's first 16
/// bytes; within any other group by bytes 4–15, then bytes 0–2. With v1.0's group (byte 0's high
/// nibble) the leading group byte orders exactly as that nibble does.
fn key(item: &CohortItem) -> [u8; 17] {
    let mut result = [0; 17];
    result[0] = item.group;
    if item.group == 15 {
        result[1..].copy_from_slice(&item.mbi[..16]);
    } else {
        result[1..13].copy_from_slice(&item.mbi[4..16]);
        result[13..16].copy_from_slice(&item.mbi[..3]);
    }
    result
}
pub struct CohortBuilder {
    header: CohortHeader,
    shards: [Vec<CohortItem>; 4],
    observed: [[u32; 16]; 4],
    valid: bool,
    total: usize,
}
impl CohortBuilder {
    pub fn new(
        header: CohortHeader,
        item_budget: usize,
        byte_budget: usize,
    ) -> Result<Self, CohortError> {
        if header.vm == 0
            || header.source_invocation == 0
            || header.ppu_owner == 0
            || header.pass_occurrence == 0
            || header.camera > 3
        {
            return Err(CohortError::InvalidIdentity);
        }
        let total = header
            .group_counts
            .iter()
            .flatten()
            .try_fold(0usize, |sum, &n| sum.checked_add(n as usize))
            .ok_or(CohortError::BudgetExceeded)?;
        // The builder plus finalized ordering temporarily own two allocations.
        total
            .checked_mul(size_of::<CohortItem>() * 2)
            .filter(|&n| n <= byte_budget && total <= item_budget)
            .ok_or(CohortError::BudgetExceeded)?;
        let mut shards = core::array::from_fn(|_| Vec::new());
        for (items, counts) in shards.iter_mut().zip(header.group_counts.iter()) {
            let count = counts.iter().map(|&n| n as usize).sum();
            items
                .try_reserve_exact(count)
                .map_err(|_| CohortError::AllocationFailed)?;
        }
        Ok(Self {
            header,
            shards,
            observed: [[0; 16]; 4],
            valid: true,
            total,
        })
    }
    /// Adds the next item of `shard`, with v1.0's census group: bits 7–4 of the item record's
    /// byte 0.
    pub fn push(
        &mut self,
        shard: u8,
        source_index: u16,
        mbi: [u8; 32],
        transform: Option<[u8; 112]>,
    ) -> Result<(), CohortError> {
        self.push_grouped(shard, source_index, mbi[0] >> 4, mbi, transform)
    }

    /// Adds the next item of `shard` with a census group the caller read from the build's own
    /// location (retail 2.12: bits 6–3 of byte 0). A group above 15 is a population error.
    pub fn push_grouped(
        &mut self,
        shard: u8,
        source_index: u16,
        group: u8,
        mbi: [u8; 32],
        transform: Option<[u8; 112]>,
    ) -> Result<(), CohortError> {
        if !self.valid {
            return Err(CohortError::Invalidated);
        }
        let result = (|| {
            let index = usize::from(shard);
            if index >= 4 {
                return Err(CohortError::GroupPopulation);
            }
            if group > 15 {
                return Err(CohortError::GroupPopulation);
            }
            let slot = usize::from(group);
            if self.observed[index][slot] >= self.header.group_counts[index][slot] {
                return Err(CohortError::GroupPopulation);
            }
            let item = CohortItem {
                shard,
                source_index,
                group,
                mbi,
                transform,
            };
            if self.shards[index]
                .last()
                .is_some_and(|prior| key(prior) > key(&item))
            {
                return Err(CohortError::UnsortedShard);
            }
            self.shards[index].push(item);
            self.observed[index][slot] += 1;
            Ok(())
        })();
        if result.is_err() {
            self.valid = false;
        }
        result
    }
    pub fn finish(self) -> Result<OwnedVisibilityCohort, CohortError> {
        if !self.valid {
            return Err(CohortError::Invalidated);
        }
        if self.observed != self.header.group_counts {
            return Err(CohortError::Incomplete);
        }
        let mut items = Vec::new();
        items
            .try_reserve_exact(self.total)
            .map_err(|_| CohortError::AllocationFailed)?;
        let mut streams = self.shards.map(Vec::into_iter);
        let mut heads = core::array::from_fn::<_, 4, _>(|i| streams[i].next());
        let mut priority = [0usize, 1, 2, 3];
        let reorder = |order: &mut [usize; 4], heads: &[Option<CohortItem>; 4]| {
            order.sort_by_key(|&i| {
                heads[i]
                    .as_ref()
                    .map(|x| (false, key(x)))
                    .unwrap_or((true, [0; 17]))
            });
        };
        reorder(&mut priority, &heads);
        while items.len() < self.total {
            let first = priority[0];
            let item = heads[first].take().ok_or(CohortError::Incomplete)?;
            items.push(item);
            heads[first] = streams[first].next();
            reorder(&mut priority, &heads);
        }
        Ok(OwnedVisibilityCohort {
            header: self.header,
            items,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn header(counts: &[(usize, usize, u32)]) -> CohortHeader {
        let mut group_counts = [[0; 16]; 4];
        for &(shard, group, n) in counts {
            group_counts[shard][group] = n;
        }
        CohortHeader {
            vm: 1,
            source_invocation: 1,
            ppu_owner: 1,
            pass_occurrence: 1,
            execution_update: 0,
            camera: 0,
            group_counts,
        }
    }

    fn record(byte0: u8, order: u8) -> [u8; 32] {
        let mut mbi = [0; 32];
        mbi[0] = byte0;
        mbi[4] = order;
        mbi
    }

    #[test]
    fn push_takes_the_high_nibble_and_push_grouped_the_callers_group() {
        // v1.0: group from byte 0's high nibble, ordered by group before bytes 4–15.
        let mut v1 = CohortBuilder::new(header(&[(0, 1, 1), (0, 2, 1)]), 8, 1 << 20).unwrap();
        v1.push(0, 0, record(0x10, 9), None).unwrap();
        v1.push(0, 1, record(0x20, 1), None).unwrap();
        let items = v1.finish().unwrap();
        assert_eq!(
            items.items().iter().map(|i| i.group).collect::<Vec<_>>(),
            [1, 2]
        );
        // The same two records with groups 0 and 1 kept elsewhere: the nibble is 0 for both, and
        // only the supplied group orders them.
        let mut v212 = CohortBuilder::new(header(&[(0, 0, 1), (0, 1, 1)]), 8, 1 << 20).unwrap();
        v212.push_grouped(0, 0, 0, record(0x00, 9), None).unwrap();
        v212.push_grouped(0, 1, 1, record(0x08, 1), None).unwrap();
        assert_eq!(v212.finish().unwrap().items()[1].group, 1);
        let mut nibble = CohortBuilder::new(header(&[(0, 0, 2)]), 8, 1 << 20).unwrap();
        nibble.push(0, 0, record(0x00, 9), None).unwrap();
        assert_eq!(
            nibble.push(0, 1, record(0x08, 1), None),
            Err(CohortError::UnsortedShard)
        );
        // A group past 15, or one the counts do not hold, is a population error.
        let mut wide = CohortBuilder::new(header(&[(0, 0, 1)]), 8, 1 << 20).unwrap();
        assert_eq!(
            wide.push_grouped(0, 0, 16, record(0x80, 0), None),
            Err(CohortError::GroupPopulation)
        );
    }
}
