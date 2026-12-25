//! Host-only rigid object lifetime model. See docs/render-frontend/design/retained-scene.md.
//! Source copies must already be safe. The registry detects invalidation during a
//! copy, but provides no synchronization for external memory or GPU resources.

use std::collections::HashMap;
use std::sync::atomic::{AtomicU64, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};

/// Host allocation token. Reusable only after retirement.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub struct Slot(pub u64);

/// Opaque incarnation captured when the allocation is created.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub struct Id {
    slot: Slot,
    generation: u64,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Asset {
    pub key: u64,
    pub generation: u64,
}

#[derive(Clone, Debug, PartialEq)]
pub struct Rigid {
    pub mesh: Asset,
    pub material: Asset,
    pub world_from_local: [[f32; 4]; 3],
}

#[derive(Debug, PartialEq, Eq)]
pub enum Error {
    Occupied,
    Stale,
    Writing,
    Dirty,
    Changed,
    Capacity,
    Exhausted,
    Poisoned,
}

type Result<T> = std::result::Result<T, Error>;

/// An immutable host copy. Holding it pins only this version, including
/// after eviction. Asset identities are not backing storage leases.
#[derive(Clone, Debug)]
pub struct Lease(Arc<Version>);

impl Lease {
    pub fn id(&self) -> Id {
        self.0.id
    }

    pub fn revision(&self) -> u64 {
        self.0.revision
    }

    pub fn rigid(&self) -> &Rigid {
        &self.0.value
    }
}

#[derive(Debug)]
struct Version {
    id: Id,
    revision: u64,
    value: Rigid,
    allocated: Arc<AtomicUsize>,
}

impl Drop for Version {
    fn drop(&mut self) {
        self.allocated.fetch_sub(1, Ordering::Relaxed);
    }
}

struct Entry {
    id: Id,
    revision: u64,
    writing: bool,
    current: Option<Lease>,
}

impl Entry {
    fn stable(&self) -> Result<()> {
        if self.writing {
            return Err(Error::Writing);
        }
        Ok(())
    }
}

type Table = HashMap<Slot, Entry>;

fn lookup(table: &Table, id: Id) -> Result<&Entry> {
    table
        .get(&id.slot)
        .filter(|e| e.id == id)
        .ok_or(Error::Stale)
}

/// One writer per object. An interrupted writer leaves the object unavailable
/// until retirement. Only the original writer can complete its publication.
#[must_use]
pub struct Write<'a> {
    mirror: &'a Mirror,
    id: Id,
}

impl Write<'_> {
    pub fn finish(self) -> Result<()> {
        let mut table = self.mirror.lock()?;
        let entry = lookup_mut(&mut table, self.id)?;
        // Overflow leaves the entry unavailable.
        entry.revision = entry.revision.checked_add(1).ok_or(Error::Exhausted)?;
        entry.writing = false;
        Ok(())
    }
}

pub struct Mirror {
    table: Mutex<Table>,
    max_live: usize,
    max_versions: usize,
    allocated: Arc<AtomicUsize>,
}

fn lookup_mut(table: &mut Table, id: Id) -> Result<&mut Entry> {
    table
        .get_mut(&id.slot)
        .filter(|e| e.id == id)
        .ok_or(Error::Stale)
}

impl Mirror {
    pub fn new(max_live: usize, max_versions: usize) -> Self {
        Self {
            table: Mutex::new(Table::new()),
            max_live,
            max_versions,
            allocated: Arc::new(AtomicUsize::new(0)),
        }
    }

    fn lock(&self) -> Result<MutexGuard<'_, Table>> {
        self.table.lock().map_err(|_| Error::Poisoned)
    }

    /// Call after initial contents are stable. Never recycle generations, even
    /// when a world is torn down and a fresh mirror takes its place.
    pub fn create(&self, slot: Slot) -> Result<Id> {
        static NEXT: AtomicU64 = AtomicU64::new(1);
        let mut table = self.lock()?;
        if table.contains_key(&slot) {
            return Err(Error::Occupied);
        }
        if table.len() >= self.max_live {
            return Err(Error::Capacity);
        }
        let generation = NEXT
            .try_update(Ordering::Relaxed, Ordering::Relaxed, |n| n.checked_add(1))
            .map_err(|_| Error::Exhausted)?;
        let id = Id { slot, generation };
        table.insert(
            slot,
            Entry {
                id,
                revision: 0,
                writing: false,
                current: None,
            },
        );
        Ok(id)
    }

    /// Retire exactly the supplied incarnations. The count exposes late or
    /// duplicate notifications. Already acquired groups keep their versions.
    pub fn unload(&self, ids: &[Id]) -> Result<usize> {
        let mut table = self.lock()?;
        let mut removed = 0;
        for &id in ids {
            if lookup(&table, id).is_ok() {
                table.remove(&id.slot);
                removed += 1;
            }
        }
        Ok(removed)
    }

    /// Must precede any mutation of the source.
    pub fn begin_write(&self, id: Id) -> Result<Write<'_>> {
        let mut table = self.lock()?;
        let entry = lookup_mut(&mut table, id)?;
        entry.stable()?;
        entry.writing = true;
        entry.current = None;
        Ok(Write { mirror: self, id })
    }

    /// Copy on demand without holding the table lock. On conflict discard the
    /// speculative copy. Readers can retry at a new stable boundary.
    pub fn refresh(&self, id: Id, copy: impl FnOnce() -> Result<Rigid>) -> Result<Lease> {
        let revision = {
            let table = self.lock()?;
            let entry = lookup(&table, id)?;
            entry.stable()?;
            if let Some(lease) = &entry.current {
                return Ok(lease.clone());
            }
            entry.revision
        };

        let value = copy()?;
        let mut table = self.lock()?;
        let entry = lookup_mut(&mut table, id)?;
        entry.stable()?;
        if entry.revision != revision {
            return Err(Error::Changed);
        }
        if let Some(lease) = &entry.current {
            return Ok(lease.clone());
        }
        // Only this lock admits versions. Readers may concurrently free them.
        if self.allocated.load(Ordering::Relaxed) >= self.max_versions {
            return Err(Error::Capacity);
        }
        self.allocated.fetch_add(1, Ordering::Relaxed);
        let lease = Lease(Arc::new(Version {
            id,
            revision,
            value,
            allocated: self.allocated.clone(),
        }));
        entry.current = Some(lease.clone());
        Ok(lease)
    }

    /// Take the whole group at one registry instant, in caller order. The
    /// caller is responsible for choosing a single coherent update boundary.
    pub fn read_group(&self, ids: &[Id]) -> Result<Vec<Lease>> {
        if ids.len() > self.max_live {
            return Err(Error::Capacity);
        }
        let table = self.lock()?;
        ids.iter()
            .map(|&id| {
                let entry = lookup(&table, id)?;
                entry.stable()?;
                entry.current.clone().ok_or(Error::Dirty)
            })
            .collect()
    }
}

#[cfg(test)]
mod tests;
