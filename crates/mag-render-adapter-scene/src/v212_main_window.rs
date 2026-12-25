//! Retail 2.12 Main window at the material flush submission
//! (`docs/render-frontend/design/main-cutover.md`, "Reading the scene" and "Interfaces to build"
//! item 3; `docs/render-frontend/retail-v2.12.md`, "The 2.12 Main window").
//!
//! While the frame build is held inside Main's flush submission, the submission-level cutover
//! copies Main's sources into memory the adapter owns and plans the Main packet over that copy:
//!
//! 1. [`HeldCopy`]: an owned copy of guest memory. It is filled from the guest only while the
//!    submission is held, and every byte the window reads comes out of it.
//! 2. [`copy_cohort`]: the run's cohort, from its root input, its cohort input record, its pass
//!    record and the cohort marker block, into an [`OwnedVisibilityCohort`].
//! 3. [`copy_setup`]: Main's setup sources, from the user block and the pass record
//!    (`setup::V212MainSetup`), qualified for the planner or declined by name.
//! 4. [`main_window`]: a [`MainWindow`] over the copy, which the planner reads with the 2.12
//!    producer and pass-record layouts (`producers::RETAIL_V212`, `pass_layout::RETAIL_V212`).
//!    Inputs whose 2.12 location is not established are explicit ([`V212FrameInputs`]); while
//!    one is absent the window declines with a named reason instead of guessing a v1.0 location.
//!    The inherited state is a prediction ([`V212FrameInputs::inherited`]) that the host
//!    verifies at the boundary ([`verify_inherited`]) before it commits the packet. The
//!    producer-generation flag comes from the copied renderer, and the colour-target selector
//!    from the prediction.
//! 5. [`build_v212_main`]: the four steps, then `main_packet::build_main_packet`, and the
//!    surfaces the packet imports ([`V212Targets`]). Cohort reads require
//!    [`V212MainSubmission::sort_complete`].
//!
//! Every failure is a typed [`V212MainDecline`]; no partial packet escapes. The guest-data
//! offsets used here are interface facts listed in [`layout`], each with its evidence in the
//! document above. Nothing here writes guest memory.
use mag_render_adapter_core::cohort::{
    CohortBuilder, CohortError, CohortHeader, OwnedVisibilityCohort,
};
use mag_render_behavior::guest::{GuestMemory, SourceError};
use mag_render_behavior::pass_layout::RETAIL_V212 as PASS_V212;
use mag_render_behavior::producers::RETAIL_V212;
use mag_render_behavior::program_compilation::{ProgramCompiler, ProgramTranslator};
use mag_render_behavior::rsx_location::RsxAddressMap;
use mag_render_behavior::scene_plan::SourceIdentity;
use mag_render_behavior::setup::{
    InheritedMainState, MainSetupRecord, SnapshotError, V212MainSetup, decode_inherited_snapshot,
    v212 as setup_v212,
};
use mag_render_behavior_glue::abi::SceneBuilder;
use mag_render_behavior_glue::deformation::DeformationStore;
use mag_render_behavior_glue::main_packet::{
    FogRowSource, MainBudgets, MainDeclineReason, MainSetupSource, MainTargets, MainWindow,
    OmittedItem, WindowProducers, build_main_packet,
};
use std::cell::{Cell, RefCell};
use std::collections::BTreeMap;
use std::fmt;

/// Guest-data offsets of the 2.12 Main window. Identities and interface facts only; the
/// evidence for each is in `docs/render-frontend/retail-v2.12.md`, "The 2.12 Main window".
pub mod layout {
    use mag_render_behavior::pass_layout::RETAIL_V212 as PASS;

    /// Main's user block follows its job command list of ten 8-byte commands.
    pub const COMMAND_TO_USER: u32 = 0x50;
    /// The command-list word that holds the cohort input record's guest address.
    pub const COHORT_RECORD_WORD: u32 = 0x1C;
    /// Bytes of the cohort input record read: its seven entries and the zeros after them.
    pub const COHORT_RECORD_BYTES: u32 = 80;
    /// The record is a list of 8-byte transfer entries, each a byte count then a guest address
    /// (PC arm C6, at the submission): entry 0 (`0x100` bytes in the job), entry 1 the pass
    /// record, entry 2 Main's marker block, entries 3 to 6 the first bytes of the four shard
    /// lists.
    pub const RECORD_ENTRY_BYTES: u32 = 8;
    pub const RECORD_PASS_ENTRY: u32 = 1;
    pub const RECORD_MARKER_ENTRY: u32 = 2;
    pub const RECORD_FIRST_SHARD_ENTRY: u32 = 3;
    /// Bytes the record hands over from the start of each shard list: its first eight indices.
    pub const LIST_HEAD_BYTES: u32 = 0x10;
    /// Bytes a shard list may span: the run reads the rest of the list from its own head on.
    pub const LIST_BYTES: u32 = 0x1000;
    /// Where a list's 16-bit item indices begin: its first byte. (The job manager delivers a
    /// list's first 16 bytes, its first eight indices, with the job, and the run reads the rest
    /// from `+0x10` on; both are indices.)
    pub const LIST_FIRST_INDEX: u32 = 0;
    /// The most item indices one list can hold.
    pub const LIST_CAPACITY: u32 = (LIST_BYTES - LIST_FIRST_INDEX) / 2;
    /// Main's cohort marker block, from the marker base. Its block index is 0.
    pub const MARKER_BLOCK: u32 = 0x2FB0;
    /// Per shard in the marker block, 80 bytes: sixteen u32 group counts, a seventeenth word that
    /// read 0, the shard's total at `+0x44`, then two words that read 0 (all 144 recorded Main,
    /// Depth and Shadow runs). v1.0 keeps the total at `+0x40`.
    pub const MARKER_SHARD_BYTES: u32 = 80;
    pub const MARKER_SPARE: u32 = 0x40;
    pub const MARKER_TOTAL: u32 = 0x44;
    /// The marker base's words holding the item-record base and the transform base.
    pub const MARKER_ITEMS: u32 = 0x4;
    pub const MARKER_TRANSFORMS: u32 = 0xC;
    /// Pass records: the first at the marker base + this, then one every [`PASS_BYTES`].
    pub const PASS_FIRST: u32 = 0xB0;
    /// Bytes of a 2.12 pass record (v1.0: 0x2B0), from the 2.12 pass layout
    /// (`pass_layout::RETAIL_V212`), as are the pass-record offsets below.
    pub const PASS_BYTES: u32 = PASS.bytes;
    /// Pass records one update can use.
    pub const PASS_RECORDS: u32 = 15;
    /// The pass record's word that holds its own address.
    pub const PASS_SELF: u32 = PASS.self_reference;
    /// The pass record's transform base and item-record base words.
    pub const PASS_TRANSFORMS: u32 = PASS.transforms;
    pub const PASS_ITEMS: u32 = PASS.items;
    /// The pass record's camera (u16, 0..=3).
    pub const PASS_CAMERA: u32 = PASS.camera;
    /// Bytes of an item record and of a transform.
    pub const ITEM_BYTES: u32 = 32;
    /// The item's census group is byte 0 shifted right by this (v1.0: 4). The group's counts in
    /// the marker block partition each shard list in order, and the shard is ordered by group,
    /// then bytes 4–15, then bytes 0–2 (48 of 48 recorded Main runs, 97,038 items).
    pub const ITEM_GROUP_SHIFT: u32 = 3;
    pub const TRANSFORM_BYTES: u32 = 112;
    /// Main's setup sources (`setup::v212`): the user block's first bytes, and the pass
    /// record's table of setup-bank references.
    pub const SETUP_USER_BYTES: u32 = mag_render_behavior::setup::v212::USER_BYTES as u32;
    pub const PASS_SETUP_REFERENCES: u32 = mag_render_behavior::setup::v212::PASS_REFERENCES;
    pub const SETUP_REFERENCE_BYTES: u32 = 4 * mag_render_behavior::setup::v212::REFERENCES as u32;
}

use layout as L;

// --- Declines ---------------------------------------------------------------------------------

/// Why a 2.12 Main window was declined. Each has a stable code for the host's counters
/// ([`V212MainDeclineReason::code`]).
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum V212MainDeclineReason {
    /// The user block is not where a command list can precede it, or the command list's
    /// cohort-record word could not be read.
    CommandList,
    /// The cohort input record could not be read, or a shard entry is not a list delivery.
    CohortRecord,
    /// The pass record is not on the pass-record grid or does not name itself.
    PassObject,
    /// The pass record's camera is outside 0..=3.
    Camera,
    /// The pass record's item or transform base differs from the marker base's.
    ItemBases,
    /// The marker block could not be read, its counts do not add up, or a shard's total exceeds
    /// what its list can hold.
    MarkerBlock,
    /// A list's item indices could not be read.
    Lists,
    /// An item record could not be read.
    ItemRecords,
    /// A transform could not be read.
    Transforms,
    /// The cohort builder refused (identity, budget, group population or order).
    Cohort,
    /// The copy reached its byte budget.
    CopyBudget,
    /// Main's sort jobs are not known to have completed, so no lists are read.
    SortUnconfirmed,
    /// Main's 2.12 setup sources could not be read, or hold a value 2.12 was not observed with
    /// (`setup::V212SetupError`).
    SetupRecordUnqualified,
    /// No TOC was given for the producer inputs. (Their 2.12 layout itself is established:
    /// `producers::RETAIL_V212`.)
    ProducerLayoutUnqualified,
    /// No predicted state inherited at Main's position was given, or it does not decode.
    InheritedStateUnavailable,
    /// The packet's imports are inconsistent with its images, or a plane the packet loads or
    /// samples was not cleared since its surface's allocation.
    Imports,
    /// `build_main_packet` declined; [`V212MainDecline::packet`] says why.
    Packet,
    /// Retired, never returned: the planner reads the pass record with the established 2.12
    /// layout (`pass_layout::RETAIL_V212`). Until that layout was established every window that
    /// reached the planner declined here; the code stays reserved so the host's counters keep
    /// their meaning.
    PassLayoutUnqualified,
}

impl V212MainDeclineReason {
    /// The stable code of this reason (16 and up; lower codes are the host ABI's).
    pub fn code(self) -> u32 {
        16 + match self {
            Self::CommandList => 0,
            Self::CohortRecord => 1,
            Self::PassObject => 2,
            Self::Camera => 3,
            Self::ItemBases => 4,
            Self::MarkerBlock => 5,
            Self::Lists => 6,
            Self::ItemRecords => 7,
            Self::Transforms => 8,
            Self::Cohort => 9,
            Self::CopyBudget => 10,
            Self::SortUnconfirmed => 11,
            Self::SetupRecordUnqualified => 12,
            Self::ProducerLayoutUnqualified => 13,
            Self::InheritedStateUnavailable => 14,
            Self::Imports => 15,
            Self::Packet => 16,
            Self::PassLayoutUnqualified => 17,
        }
    }
}

/// The stable code of a packet decline reason, from 1, in declaration order.
pub fn packet_reason_code(reason: MainDeclineReason) -> u32 {
    use MainDeclineReason as R;
    1 + match reason {
        R::ProducerInputs => 0,
        R::SetupRecord => 1,
        R::PassObject => 2,
        R::Association => 3,
        R::ItemSources => 4,
        R::Plan => 5,
        R::Target => 6,
        R::UnsupportedProducerEvent => 7,
        R::UnsupportedStep => 8,
        R::Producer => 9,
        R::Transition => 10,
        R::MaterialValues => 11,
        R::Technique => 12,
        R::TexturedMaterial => 13,
        R::TextureSources => 14,
        R::MaterialTexture => 15,
        R::TextureImageUnavailable => 16,
        R::DepthTexture => 17,
        R::UnsupportedTextureFormat => 18,
        R::UnsupportedTexture => 19,
        R::TextureSampler => 20,
        R::GeometryCurrentSix => 21,
        R::DirectGeometry => 22,
        R::UnsupportedGeometry => 23,
        R::Geometry => 24,
        R::DeformationRefused => 25,
        R::Programs => 26,
        R::VertexInputs => 27,
        R::RasterState => 28,
        R::Packet => 29,
    }
}

/// A typed decline with its context.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct V212MainDecline {
    pub reason: V212MainDeclineReason,
    /// The packet builder's own reason, for [`V212MainDeclineReason::Packet`].
    pub packet: Option<MainDeclineReason>,
    /// The cohort item, when the decline belongs to one.
    pub item: Option<usize>,
    /// Items of the copied cohort, when the decline came after it was copied.
    pub cohort_items: Option<usize>,
    /// Bytes copied before the decline (set by [`build_v212_main`]).
    pub copied_bytes: u64,
    pub detail: String,
}

impl V212MainDecline {
    /// The same decline, with `context` appended to its detail.
    pub fn with_context(mut self, context: impl AsRef<str>) -> Self {
        self.detail = format!("{}; {}", self.detail, context.as_ref());
        self
    }

    pub fn new(reason: V212MainDeclineReason, detail: impl Into<String>) -> Self {
        Self {
            reason,
            packet: None,
            item: None,
            cohort_items: None,
            copied_bytes: 0,
            detail: detail.into(),
        }
    }
}

impl fmt::Display for V212MainDecline {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "2.12 Main declined ({:?}", self.reason)?;
        if let Some(packet) = self.packet {
            write!(f, ", {packet:?}")?;
        }
        if let Some(item) = self.item {
            write!(f, ", item {item}")?;
        }
        write!(f, "): {}", self.detail)
    }
}

impl std::error::Error for V212MainDecline {}

use V212MainDeclineReason as D;

fn decline(reason: D, error: impl fmt::Debug) -> V212MainDecline {
    V212MainDecline::new(reason, format!("{error:?}"))
}

// --- The held copy ----------------------------------------------------------------------------

/// An owned copy of guest memory, filled from `source` only while the submission is held.
///
/// A read inside a range already copied is served from that copy. Any other read copies the
/// uncovered gaps from the source first, unless the copy is sealed or the byte budget would be exceeded;
/// then it fails. So two reads of one address in a window always agree, and nothing is read from
/// the guest after [`HeldCopy::seal`].
pub struct HeldCopy<'s> {
    source: Cell<Option<&'s dyn GuestMemory>>,
    regions: RefCell<BTreeMap<u32, Vec<u8>>>,
    copied: Cell<u64>,
    budget: u64,
    over_budget: Cell<bool>,
}

impl<'s> HeldCopy<'s> {
    /// A copy of at most `budget` bytes from `source`, which must be read only while the
    /// submission is held.
    pub fn new(source: &'s dyn GuestMemory, budget: u64) -> Self {
        Self {
            source: Cell::new(Some(source)),
            regions: RefCell::new(BTreeMap::new()),
            copied: Cell::new(0),
            budget,
            over_budget: Cell::new(false),
        }
    }

    /// Ends copying: every later read is served from the copy or fails.
    pub fn seal(&self) {
        self.source.set(None);
    }

    /// Bytes copied so far.
    pub fn copied_bytes(&self) -> u64 {
        self.copied.get()
    }

    /// Ranges copied so far.
    pub fn regions(&self) -> usize {
        self.regions.borrow().len()
    }

    /// Whether a read was refused for the byte budget.
    pub fn over_budget(&self) -> bool {
        self.over_budget.get()
    }

    fn refuse(address: u32, length: u32, reason: &str) -> SourceError {
        SourceError {
            address,
            length,
            reason: reason.into(),
        }
    }
}

impl GuestMemory for HeldCopy<'_> {
    fn read(&self, address: u32, length: u32) -> Result<Vec<u8>, SourceError> {
        let end = u64::from(address) + u64::from(length);
        if end > 1 << 32 {
            return Err(Self::refuse(address, length, "guest range overflow"));
        }
        // Keep disjoint intervals. A read can start inside one, cross several
        // gaps and end inside another. Never replace a byte already observed.
        let mut out = Vec::new();
        let mut cursor = u64::from(address);
        while cursor < end {
            let at = cursor as u32;
            let gap_end = {
                let regions = self.regions.borrow();
                if let Some((&base, bytes)) = regions.range(..=at).next_back() {
                    let offset = (at - base) as usize;
                    if offset < bytes.len() {
                        let n = (bytes.len() - offset).min((end - cursor) as usize);
                        out.extend_from_slice(&bytes[offset..offset + n]);
                        cursor += n as u64;
                        continue;
                    }
                }
                regions
                    .range(at..)
                    .next()
                    .map_or(end, |(&next, _)| end.min(u64::from(next)))
            };
            let Some(source) = self.source.get() else {
                return Err(Self::refuse(address, length, "outside the sealed copy"));
            };
            let gap = (gap_end - cursor) as u32;
            let total = self.copied.get() + u64::from(gap);
            if total > self.budget {
                self.over_budget.set(true);
                return Err(Self::refuse(address, length, "copy budget"));
            }
            let bytes = source.read(at, gap)?;
            if bytes.len() != gap as usize {
                return Err(Self::refuse(at, gap, "short guest read"));
            }
            out.extend_from_slice(&bytes);
            self.regions.borrow_mut().insert(at, bytes);
            self.copied.set(total);
            cursor = gap_end;
        }
        Ok(out)
    }
}

// --- The cohort -------------------------------------------------------------------------------

/// The identity of one owned Main window: the cohort header's identities and the packet's
/// source. Every field but `execution_update` must be nonzero.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct V212MainIdentity {
    pub vm: u64,
    pub invocation: u64,
    pub ppu_owner: u64,
    pub pass_occurrence: u64,
    /// The accepted update this submission belongs to; zero when unassociated.
    pub execution_update: u64,
    pub publication: u64,
}

impl V212MainIdentity {
    /// The packet source of this window.
    pub fn source(&self) -> SourceIdentity {
        SourceIdentity {
            engine_update: self.execution_update,
            cohort: self.invocation,
            publication: self.publication,
            pass_occurrence: self.pass_occurrence,
        }
    }
}

/// What the PPU holds at Main's flush submission: the job's user block (job `+0x28C`), the
/// cohort marker base (r25) and the run's pass record (r19).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct V212MainSubmission {
    pub user_block: u32,
    pub marker_base: u32,
    pub pass: u32,
    pub identity: V212MainIdentity,
    /// The host has seen Main's sort jobs complete. The sort jobs write the lists and the
    /// marker block and may still run at the submission. The packet arm's host sets this only
    /// after this update's sort tickets have completed; otherwise no cohort data is read.
    pub sort_complete: bool,
}

/// Item and byte budgets of the cohort and of the whole copy.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct V212CopyBudgets {
    pub items: usize,
    pub cohort_bytes: usize,
    pub copy_bytes: u64,
}

impl Default for V212CopyBudgets {
    fn default() -> Self {
        Self {
            items: 4 * L::LIST_CAPACITY as usize,
            cohort_bytes: 8 << 20,
            copy_bytes: 32 << 20,
        }
    }
}

/// The copied cohort of one Main run.
#[derive(Debug)]
pub struct V212MainCohort {
    pub cohort: OwnedVisibilityCohort,
    /// The pass record (its 0x2F0 bytes are in the copy).
    pub pass: u32,
    pub camera: u32,
    /// Per shard: the list address and the number of items.
    pub lists: [u32; 4],
    pub populations: [u32; 4],
}

fn word(bytes: &[u8], at: u32) -> u32 {
    let at = at as usize;
    u32::from_be_bytes([bytes[at], bytes[at + 1], bytes[at + 2], bytes[at + 3]])
}

fn half(bytes: &[u8], at: u32) -> u16 {
    let at = at as usize;
    u16::from_be_bytes([bytes[at], bytes[at + 1]])
}

/// Big-endian words as hex, for a decline's detail.
fn hex_words(bytes: &[u8]) -> String {
    let (words, _) = bytes.as_chunks::<4>();
    words
        .iter()
        .map(|w| format!("{:08x}", u32::from_be_bytes(*w)))
        .collect::<Vec<_>>()
        .join(" ")
}

fn add(base: u32, offset: u64, reason: D) -> Result<u32, V212MainDecline> {
    u32::try_from(u64::from(base) + offset)
        .map_err(|_| V212MainDecline::new(reason, format!("{base:#x} + {offset:#x} overflows")))
}

fn read(
    copy: &HeldCopy<'_>,
    address: u32,
    length: u32,
    reason: D,
) -> Result<Vec<u8>, V212MainDecline> {
    copy.read(address, length).map_err(|error| {
        if copy.over_budget() {
            V212MainDecline::new(D::CopyBudget, error.to_string())
        } else {
            V212MainDecline::new(reason, error.to_string())
        }
    })
}

/// The transform slot of an item for `camera`, if the item has one (the rule the v1.0 cohort
/// observer reads, `src/render_adapter/mag_render_cohort_bridge.cpp`): an item carries a
/// transform for camera `c` when bit `3 − c` of its word `+0x14` is set. Its slot is the low 15
/// bits of its half-word `+0x1C`, plus the number of set bits of word `+0x10` below that bit.
pub fn transform_slot(item: &[u8; 32], camera: u32) -> Option<u32> {
    let bit = 1u32 << (3 - camera.min(3));
    if word(item, 0x14) & bit == 0 {
        return None;
    }
    let earlier = (word(item, 0x10) & 0xF & (bit - 1)).count_ones();
    Some(u32::from(half(item, 0x1C) & 0x7FFF) + earlier)
}

/// An item's census group on 2.12: bits 6–3 of the item record's byte 0 (v1.0: bits 7–4). Bit 7
/// was clear in every recorded item, so a value above 15 is refused as a population error.
/// Evidence: `docs/render-frontend/behavior/material-flush-job-v212.md`, "Item groups and
/// order".
pub fn item_group(item: &[u8; 32]) -> u8 {
    item[0] >> L::ITEM_GROUP_SHIFT
}

/// Copies the cohort of one Main run, from its root input onward, into `copy`. See the module
/// documentation and [`layout`].
pub fn copy_cohort(
    copy: &HeldCopy<'_>,
    submission: &V212MainSubmission,
    budgets: &V212CopyBudgets,
) -> Result<V212MainCohort, V212MainDecline> {
    if !submission.sort_complete {
        return Err(V212MainDecline::new(
            D::SortUnconfirmed,
            "Main's sort jobs are not known to have completed",
        ));
    }
    // The command list before the user block names the cohort input record.
    let command = submission
        .user_block
        .checked_sub(L::COMMAND_TO_USER)
        .filter(|&c| c != 0)
        .ok_or_else(|| V212MainDecline::new(D::CommandList, "user block below its command list"))?;
    // A decline here names the command list it read: on real data the record's location is the
    // first thing to check.
    let commands = |copy: &HeldCopy<'_>| match copy.read(command, L::COMMAND_TO_USER) {
        Ok(bytes) => format!("commands@{command:#x}=[{}]", hex_words(&bytes)),
        Err(error) => format!("commands@{command:#x} unreadable ({error})"),
    };
    let record_word = read(copy, command + L::COHORT_RECORD_WORD, 4, D::CommandList)
        .map_err(|decline| decline.with_context(commands(copy)))?;
    let record_address = word(&record_word, 0);
    let record = read(
        copy,
        record_address,
        L::COHORT_RECORD_BYTES,
        D::CohortRecord,
    )
    .map_err(|decline| {
        decline.with_context(format!(
            "record word +{:#x} = {record_address:#x}; {}",
            L::COHORT_RECORD_WORD,
            commands(copy)
        ))
    })?;
    // The record's transfer entries: the pass record and the marker block must be the ones the
    // submission names, and each shard entry hands over its list's head.
    let entry = |index: u32| {
        let at = L::RECORD_ENTRY_BYTES * index;
        (word(&record, at), word(&record, at + 4))
    };
    let refuse = |what: String| {
        V212MainDecline::new(
            D::CohortRecord,
            format!(
                "{what}; record@{record_address:#x}=[{}]",
                hex_words(&record)
            ),
        )
    };
    let (bytes, address) = entry(L::RECORD_PASS_ENTRY);
    if bytes != L::PASS_BYTES || address != submission.pass {
        return Err(refuse(format!(
            "pass entry {bytes:#x} {address:#x}, not {:#x} {:#x}",
            L::PASS_BYTES,
            submission.pass
        )));
    }
    let marker_block = add(
        submission.marker_base,
        u64::from(L::MARKER_BLOCK),
        D::CohortRecord,
    )?;
    let (bytes, address) = entry(L::RECORD_MARKER_ENTRY);
    if bytes != 4 * L::MARKER_SHARD_BYTES || address != marker_block {
        return Err(refuse(format!(
            "marker entry {bytes:#x} {address:#x}, not {:#x} {marker_block:#x}",
            4 * L::MARKER_SHARD_BYTES
        )));
    }
    let mut lists = [0u32; 4];
    for (shard, list) in lists.iter_mut().enumerate() {
        let (bytes, address) = entry(L::RECORD_FIRST_SHARD_ENTRY + shard as u32);
        if bytes != L::LIST_HEAD_BYTES || address == 0 {
            let field = if address == 0 { "address" } else { "length" };
            return Err(refuse(format!(
                "shard {shard} {field} (entry {}: {bytes:#x} {address:#x})",
                L::RECORD_FIRST_SHARD_ENTRY + shard as u32
            )));
        }
        *list = address;
    }

    // The pass record: on the grid after the marker base, naming itself.
    let first = add(
        submission.marker_base,
        u64::from(L::PASS_FIRST),
        D::PassObject,
    )?;
    let index = submission
        .pass
        .checked_sub(first)
        .filter(|offset| offset % L::PASS_BYTES == 0)
        .map(|offset| offset / L::PASS_BYTES)
        .filter(|&index| index < L::PASS_RECORDS)
        .ok_or_else(|| {
            V212MainDecline::new(
                D::PassObject,
                format!("{:#x} is not a pass record", submission.pass),
            )
        })?;
    let pass = read(copy, submission.pass, L::PASS_BYTES, D::PassObject)?;
    if word(&pass, L::PASS_SELF) != submission.pass {
        return Err(V212MainDecline::new(
            D::PassObject,
            format!("pass record {index} does not name itself"),
        ));
    }
    let camera = u32::from(half(&pass, L::PASS_CAMERA));
    if camera > 3 {
        return Err(V212MainDecline::new(D::Camera, format!("camera {camera}")));
    }
    let (items, transforms) = (word(&pass, L::PASS_ITEMS), word(&pass, L::PASS_TRANSFORMS));
    let bases = read(copy, submission.marker_base, 0x10, D::ItemBases)?;
    if items != word(&bases, L::MARKER_ITEMS) || transforms != word(&bases, L::MARKER_TRANSFORMS) {
        return Err(V212MainDecline::new(
            D::ItemBases,
            "the pass record's item bases differ from the marker base's",
        ));
    }

    // The marker block's group counts give each list's population.
    let block = add(
        submission.marker_base,
        u64::from(L::MARKER_BLOCK),
        D::MarkerBlock,
    )?;
    let block = read(copy, block, 4 * L::MARKER_SHARD_BYTES, D::MarkerBlock)?;
    let mut group_counts = [[0u32; 16]; 4];
    let mut populations = [0u32; 4];
    for shard in 0..4 {
        let base = L::MARKER_SHARD_BYTES * shard as u32;
        let mut sum = 0u64;
        for (group, count) in group_counts[shard].iter_mut().enumerate() {
            *count = word(&block, base + 4 * group as u32);
            sum += u64::from(*count);
        }
        let spare = word(&block, base + L::MARKER_SPARE);
        if spare != 0 {
            return Err(V212MainDecline::new(
                D::MarkerBlock,
                format!("shard {shard}: word +0x40 {spare:#x}, 0 in every recorded run"),
            ));
        }
        let total = word(&block, base + L::MARKER_TOTAL);
        if sum != u64::from(total) || total > L::LIST_CAPACITY {
            return Err(V212MainDecline::new(
                D::MarkerBlock,
                format!("shard {shard}: counts {sum}, total {total}"),
            ));
        }
        populations[shard] = total;
    }

    let identity = &submission.identity;
    let header = CohortHeader {
        vm: identity.vm,
        source_invocation: identity.invocation,
        ppu_owner: identity.ppu_owner,
        pass_occurrence: identity.pass_occurrence,
        execution_update: identity.execution_update,
        camera,
        group_counts,
    };
    let mut builder =
        CohortBuilder::new(header, budgets.items, budgets.cohort_bytes).map_err(cohort_error)?;
    let mut ordinal = 0usize;
    for shard in 0..4 {
        let count = populations[shard];
        if count == 0 {
            continue;
        }
        let indices = read(
            copy,
            add(lists[shard], u64::from(L::LIST_FIRST_INDEX), D::Lists)?,
            2 * count,
            D::Lists,
        )?;
        for i in 0..count {
            let index = half(&indices, 2 * i);
            let at = |reason| V212MainDecline {
                item: Some(ordinal),
                ..V212MainDecline::new(reason, format!("shard {shard} index {index}"))
            };
            let address = add(
                items,
                u64::from(L::ITEM_BYTES) * u64::from(index),
                D::ItemRecords,
            )?;
            let mbi: [u8; 32] = read(copy, address, L::ITEM_BYTES, D::ItemRecords)?
                .try_into()
                .map_err(|_| at(D::ItemRecords))?;
            let transform = match transform_slot(&mbi, camera) {
                Some(slot) => {
                    let address = add(
                        transforms,
                        u64::from(L::TRANSFORM_BYTES) * u64::from(slot),
                        D::Transforms,
                    )?;
                    let bytes: [u8; 112] = read(copy, address, L::TRANSFORM_BYTES, D::Transforms)?
                        .try_into()
                        .map_err(|_| at(D::Transforms))?;
                    Some(bytes)
                }
                None => None,
            };
            let group = item_group(&mbi);
            builder
                .push_grouped(shard as u8, index, group, mbi, transform)
                .map_err(|error| {
                    let detail = match error {
                        CohortError::GroupPopulation if group > 15 => {
                            format!("{error:?}: byte 0 {:#04x} has bit 7 set", mbi[0])
                        }
                        CohortError::GroupPopulation => format!(
                            "{error:?}: group {group} (byte 0 {:#04x}) in shard {shard} \
                             exceeds the marker block's count {}",
                            mbi[0],
                            group_counts[shard][usize::from(group)]
                        ),
                        CohortError::UnsortedShard => format!(
                            "{error:?}: group {group} (byte 0 {:#04x}) in shard {shard} \
                             at list position {i}",
                            mbi[0]
                        ),
                        error => format!("{error:?}"),
                    };
                    V212MainDecline {
                        item: Some(ordinal),
                        ..V212MainDecline::new(D::Cohort, detail)
                    }
                })?;
            ordinal += 1;
        }
    }
    let cohort = builder.finish().map_err(cohort_error)?;
    Ok(V212MainCohort {
        cohort,
        pass: submission.pass,
        camera,
        lists,
        populations,
    })
}

fn cohort_error(error: CohortError) -> V212MainDecline {
    decline(D::Cohort, error)
}

// --- The window -------------------------------------------------------------------------------

/// Main's setup sources from the copy: the user block's first bytes and the pass record's
/// reference table (`setup::V212MainSetup`), and the planner's record once each value is one
/// 2.12 was observed with. Declines with [`V212MainDeclineReason::SetupRecordUnqualified`].
pub fn copy_setup(
    copy: &HeldCopy<'_>,
    submission: &V212MainSubmission,
    cohort: &V212MainCohort,
) -> Result<(V212MainSetup, MainSetupRecord), V212MainDecline> {
    let user = read(
        copy,
        submission.user_block,
        L::SETUP_USER_BYTES,
        D::SetupRecordUnqualified,
    )?;
    let at = add(
        cohort.pass,
        u64::from(L::PASS_SETUP_REFERENCES),
        D::SetupRecordUnqualified,
    )?;
    let references = read(
        copy,
        at,
        L::SETUP_REFERENCE_BYTES,
        D::SetupRecordUnqualified,
    )?;
    let setup = V212MainSetup::decode(&user, &references)
        .map_err(|error| decline(D::SetupRecordUnqualified, error))?;
    let record = setup
        .record()
        .map_err(|error| decline(D::SetupRecordUnqualified, error))?;
    Ok((setup, record))
}

/// The inputs of a [`MainWindow`] that are not read from the copy. Those whose 2.12 location is
/// not established are options or flags: the window declines while one is absent.
///
/// Two invocation values are not inputs here, because the window reads them
/// (`docs/render-frontend/retail-v2.12.md`, "Main's invocation values"):
///
/// - the producer-generation flag, which the planner reads from the copied renderer's selection
///   controls (`producers::GenerationSource::RendererSelection`);
/// - the colour-target selector, which is the prediction's (`InheritedMainState::colour_target`,
///   method `0x220` of the boundary snapshot), checked at the boundary with the rest of it.
pub struct V212FrameInputs<'a> {
    /// The TOC the producer inputs are read from, with the 2.12 producer layout
    /// (`producers::RETAIL_V212`, whose `toc` is the executable's).
    pub toc: Option<u32>,
    /// The predicted state inherited at Main's position: the last boundary state the host
    /// observed (`setup::decode_inherited_snapshot`). The packet is planned with it, and the host
    /// verifies it at the boundary before the commit ([`verify_inherited`]).
    pub inherited: Option<InheritedMainState>,
    pub address_map: &'a dyn RsxAddressMap,
    pub sample_grid: (u32, u32),
    /// The Main target index `k` (`main-producer-inputs.md`, "Invocation values"). The 2.12
    /// Main phase generates the producer banks for the current index, which it sets to 0 just
    /// before, so the host passes 0.
    pub target_index: u32,
    pub alpha_window_tail: [u32; 3],
    pub budgets: MainBudgets,
    /// Lab diagnostic, off by default: leave items whose geometry the builder cannot produce out
    /// of the packet instead of declining (`MainWindow::omit_unsupported_geometry`). The host
    /// sets it from `MAG_RENDER_MAIN_OMIT_UNSUPPORTED_GEOMETRY=1`.
    pub omit_unsupported_geometry: bool,
}

/// The Main window over `copy` with the decoded `setup`, or the first input that is not
/// established.
pub fn main_window<'a>(
    copy: &'a HeldCopy<'_>,
    cohort: &'a V212MainCohort,
    identity: &V212MainIdentity,
    setup: MainSetupRecord,
    inputs: &V212FrameInputs<'a>,
) -> Result<MainWindow<'a>, V212MainDecline> {
    let toc = inputs.toc.ok_or_else(|| {
        V212MainDecline::new(
            D::ProducerLayoutUnqualified,
            "no TOC was given for the producer inputs",
        )
    })?;
    let inherited = inputs.inherited.as_ref().ok_or_else(|| {
        V212MainDecline::new(
            D::InheritedStateUnavailable,
            "no predicted state inherited at Main's position",
        )
    })?;
    Ok(MainWindow {
        memory: copy,
        toc,
        producer_layout: &RETAIL_V212,
        pass: cohort.pass,
        pass_layout: &PASS_V212,
        setup: MainSetupSource::Decoded {
            record: setup,
            bounds_range: setup_v212::BOUNDS_RANGE,
        },
        cohort: &cohort.cohort,
        source: identity.source(),
        pipeline: inherited.pipeline,
        units: inherited.texture_units,
        address_map: inputs.address_map,
        sample_grid: inputs.sample_grid,
        target_index: inputs.target_index,
        // In effect where Main's stream begins: Main's stream never writes it, and neither does
        // the game's surface setting (retail-v2.12.md, "Main's invocation values").
        colour_target: Some(inherited.colour_target),
        // Read from the copied renderer by the planner (`GenerationSource::RendererSelection`).
        generation: None,
        alpha_window_tail: inputs.alpha_window_tail,
        budgets: inputs.budgets,
        // The 2.12 window runs the lighting producer, the fog producer with its prepared rows
        // recovered from the group-13 setup bank, and the group-15 producers (`retail-v2.12.md`,
        // "The producers the builder runs").
        producers: WindowProducers {
            lighting: true,
            fog: Some(FogRowSource::GroupThirteenBank),
            group_fifteen: true,
        },
        omit_unsupported_geometry: inputs.omit_unsupported_geometry,
        // Main's group 3 is tested for depth equality against the original depth pass, whose
        // Edge jobs use the game's wind values (`retail-v2.12.md`, "Group-3 wind on 2.12").
        group_three_wind: true,
    })
}

// --- The inherited state at the boundary ------------------------------------------------------

/// Why an observed boundary state does not confirm a prediction.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum InheritedCheck {
    /// The snapshot does not decode (`setup::SnapshotError`).
    Unreadable(SnapshotError),
    /// It decodes to another pipeline state or other texture units.
    Mismatch,
}

/// Decodes a boundary snapshot given as values in `setup::inherited_snapshot_methods` order.
pub fn decode_boundary(values: &[u32]) -> Result<InheritedMainState, SnapshotError> {
    let methods = mag_render_behavior::setup::inherited_snapshot_methods();
    if values.len() != methods.len() {
        return Err(SnapshotError::Shape);
    }
    let pairs: Vec<(u32, u32)> = methods.into_iter().zip(values.iter().copied()).collect();
    decode_inherited_snapshot(&pairs)
}

/// Checks the state observed at the boundary (`values`, as [`decode_boundary`] takes them)
/// against the prediction a packet was planned with. The plan used the decoded pipeline state,
/// the sixteen texture units and the colour-target selector, so those must be equal; the other
/// snapshot words (the vertex bases and the blend constant) are not compared.
pub fn verify_inherited(
    predicted: &InheritedMainState,
    values: &[u32],
) -> Result<(), InheritedCheck> {
    let observed = decode_boundary(values).map_err(InheritedCheck::Unreadable)?;
    if observed.pipeline != predicted.pipeline
        || observed.texture_units != predicted.texture_units
        || observed.colour_target != predicted.colour_target
    {
        return Err(InheritedCheck::Mismatch);
    }
    Ok(())
}

// --- Targets and imports ----------------------------------------------------------------------

/// Planes of an import the commit requires initialized (the host owner's import record).
pub const PLANE_COLOUR: u32 = 1;
pub const PLANE_DEPTH: u32 = 2;
pub const PLANE_STENCIL: u32 = 4;

/// One host surface the packet imports: the packet image, the planes the commit requires
/// initialized, the packet's opaque nonzero source key and the host surface key borrowed for it.
#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct PacketImport {
    pub image: u32,
    pub required_planes: u32,
    pub source_key: u64,
    pub surface: u32,
    pub reserved: u32,
}

/// [`MainTargets`] that also report the host surfaces they imported. The 2.12 implementation is
/// [`crate::v212_main_targets::V212Surfaces`].
pub trait V212Targets: MainTargets {
    /// The imports of the images the targets added to `builder` (the planned packet), in any
    /// order, each with the generation its host surface was borrowed at (0: not checked), or
    /// why the packet cannot import them.
    fn imports(&mut self, builder: &SceneBuilder) -> Result<Vec<(PacketImport, u64)>, String>;
}

// --- The packet -------------------------------------------------------------------------------

/// A planned 2.12 Main packet, owned: nothing in it refers to guest memory.
pub struct V212MainPacket {
    pub builder: SceneBuilder,
    pub imports: Vec<PacketImport>,
    /// The generation each import's host surface was borrowed at, in import order (0: none to
    /// check). The owner's reservation refuses a surface borrowed at another generation.
    pub generations: Vec<u64>,
    pub items: usize,
    pub draws: u32,
    /// Items left out under [`V212FrameInputs::omit_unsupported_geometry`], in plan order.
    pub omitted: Vec<OmittedItem>,
    pub copied_bytes: u64,
    /// The setup the packet was planned with, including the end-of-Main references a 2.12
    /// terminal would have to call (`V212MainSetup::terminal_targets`).
    pub setup: Option<V212MainSetup>,
    /// The predicted inherited state the packet was planned with; the host verifies it at the
    /// boundary ([`verify_inherited`]) before the commit.
    pub inherited: Option<InheritedMainState>,
}

impl fmt::Debug for V212MainPacket {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("V212MainPacket")
            .field("passes", &self.builder.passes.len())
            .field("images", &self.builder.images.len())
            .field("imports", &self.imports)
            .field("generations", &self.generations)
            .field("items", &self.items)
            .field("draws", &self.draws)
            .field("omitted", &self.omitted.len())
            .field("copied_bytes", &self.copied_bytes)
            .field("setup", &self.setup)
            .finish_non_exhaustive()
    }
}

/// Checks that every import names one packet image once, with a nonzero source key.
pub fn check_imports(
    builder: &SceneBuilder,
    imports: &[PacketImport],
) -> Result<(), V212MainDecline> {
    for (n, import) in imports.iter().enumerate() {
        let valid = (import.image as usize) < builder.images.len()
            && import.source_key != 0
            && import.reserved == 0
            && import.required_planes & !(PLANE_COLOUR | PLANE_DEPTH | PLANE_STENCIL) == 0
            && imports[..n].iter().all(|other| other.image != import.image);
        if !valid {
            return Err(V212MainDecline::new(
                D::Imports,
                format!("import {n}: {import:?}"),
            ));
        }
    }
    Ok(())
}

/// Copies one Main run's sources from `guest` and plans its packet. `guest` is read only during
/// this call, which the host makes while the submission is held. The deformation store is
/// cleared at the end of the window either way.
pub fn build_v212_main<T: ProgramTranslator>(
    guest: &dyn GuestMemory,
    submission: &V212MainSubmission,
    inputs: &V212FrameInputs<'_>,
    budgets: &V212CopyBudgets,
    targets: &mut dyn V212Targets,
    compiler: &mut ProgramCompiler<T>,
    store: &mut DeformationStore,
) -> Result<V212MainPacket, V212MainDecline> {
    let copy = HeldCopy::new(guest, budgets.copy_bytes);
    let mut cohort_items = None;
    let result = (|| {
        let cohort = copy_cohort(&copy, submission, budgets)?;
        cohort_items = Some(cohort.cohort.items().len());
        let (setup, record) = copy_setup(&copy, submission, &cohort)?;
        let window = main_window(&copy, &cohort, &submission.identity, record, inputs)?;
        let packet = build_main_packet(&window, targets, compiler, store).map_err(|decline| {
            if copy.over_budget() {
                V212MainDecline::new(D::CopyBudget, decline.to_string())
            } else {
                V212MainDecline {
                    packet: Some(decline.reason),
                    item: decline.item,
                    ..V212MainDecline::new(D::Packet, decline.detail)
                }
            }
        })?;
        let builder =
            crate::v212_packet_pack::pack(packet.builder).map_err(|error| V212MainDecline {
                packet: Some(MainDeclineReason::Packet),
                ..V212MainDecline::new(D::Packet, format!("Main packet packing: {error:?}"))
            })?;
        let (imports, generations): (Vec<PacketImport>, Vec<u64>) = targets
            .imports(&builder)
            .map_err(|detail| V212MainDecline::new(D::Imports, detail))?
            .into_iter()
            .unzip();
        check_imports(&builder, &imports)?;
        Ok(V212MainPacket {
            // Traversal counts items before partition expansion and producer
            // insertion. Report the physical draws the worker will receive.
            draws: builder
                .passes
                .iter()
                .map(|pass| pass.draws.len() as u32)
                .sum(),
            omitted: packet.omitted,
            builder,
            imports,
            generations,
            items: cohort.cohort.items().len(),
            copied_bytes: copy.copied_bytes(),
            setup: Some(setup),
            inherited: inputs.inherited.clone(),
        })
    })();
    copy.seal();
    store.clear();
    result.map_err(|decline| V212MainDecline {
        cohort_items,
        copied_bytes: copy.copied_bytes(),
        ..decline
    })
}
