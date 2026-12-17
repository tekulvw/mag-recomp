//! Retail 2.12 Main targets: the guest surfaces a Main window draws into and samples, imported
//! by surface key (`docs/render-frontend/retail-v2.12.md`, "Surface identities").
//!
//! A Main window never invents a target. Every attachment and every render-target texture it
//! uses is an existing runtime allocation, found by its *surface key* and borrowed:
//!
//! - A **surface key** ([`SurfaceKey`]) names one plane of a surface record: colour or depth,
//!   its RSX location, offset, pitch and guest format code, its physical size (the record's size
//!   times its sample grid) and, for colour, the sample grid. It is the key the runtime's
//!   explicit image lookup takes; nothing else (the current target, a nearby size, another
//!   format) stands in for it.
//! - The host **resolves** a key ([`SurfaceResolver`]): it finds the one existing allocation for
//!   it and borrows it, and reports the backend handle, the host image format and size, the
//!   planes cleared since the allocation was made, and the borrowed generation
//!   ([`ResolvedSurface`]). The resolver refuses an absent or ambiguous key, an allocation it
//!   cannot borrow, and one that changed while it looked.
//! - [`V212Surfaces`] implements [`MainTargets`] over a resolver. `bind` resolves the planes of
//!   every surface-table record and binds those that resolve completely; Main's own record must.
//!   `texture_image` imports a descriptor only when it names a render target of the surface
//!   table (the colour association of `main-producer-inputs.md`). `imports` lists every imported
//!   image with the planes the packet needs initialized, and declines when one of those planes
//!   has not been cleared since its allocation.
//!
//! - `item_textures` reads each item's texture sources by `material-textures.md`
//!   ([`v212_item_textures`]) from the window's own copy.
//!
//! Every surface refusal is a typed [`SurfaceDeclineReason`]. Nothing here writes guest memory,
//! and nothing reads it outside the window's copy; the surface records come from the producer
//! inputs the window already read.
use crate::v212_main_window::{
    PLANE_COLOUR, PLANE_DEPTH, PLANE_STENCIL, PacketImport, V212Targets,
};
use mag_render_abi::packet::COLOUR_SNAPSHOT;
use mag_render_behavior::effects::{AttachmentImage, LoadOp, SurfaceBinding};
use mag_render_behavior::material_textures;
use mag_render_behavior::producers::RendererObject;
use mag_render_behavior::surfaces::{Location, SelectedSurface, SurfaceRecord, associate_colour};
use mag_render_behavior_glue::abi::{OwnedImage, SceneBuilder};
use mag_render_behavior_glue::main_packet::{
    DepthPlaneRequest, ItemTextureInputs, ItemTextureSources, MainTargets, MaterialTextureBinding,
    TextureRequest,
};
use mag_render_behavior_glue::packet::LOAD_LOAD;
use std::fmt;

/// The renderer's surface-record table on retail 2.12: `renderer + 0x2C10`, eight 84-byte
/// records, role `r` and index `i` at `0xA8·r + 0x54·i` (the v1.0 layout; evidence in
/// `retail-v2.12.md`, "Surface identities").
pub const RETAIL_V212_SURFACE_TABLE: u32 = 0x2C10;
/// Bytes of one surface record.
pub const SURFACE_RECORD_BYTES: u32 = 84;

/// [`SurfaceKey::kind`]: a colour plane.
pub const KIND_COLOUR: u32 = 0;
/// [`SurfaceKey::kind`]: a depth (and stencil) plane.
pub const KIND_DEPTH: u32 = 1;
/// [`SurfaceKey::location`]: RSX local memory.
pub const LOCATION_LOCAL: u32 = 0;
/// [`SurfaceKey::location`]: main memory mapped for the RSX.
pub const LOCATION_MAIN: u32 = 1;

/// Host image formats a resolver reports, which are also packet image formats.
pub mod host_format {
    pub const RGBA8: u32 = 1;
    pub const D32F: u32 = 2;
    pub const RGBA16F: u32 = 11;
    pub const RGBA32F: u32 = 12;
    pub const R32F: u32 = 13;
    pub const D24S8: u32 = 15;
    pub const D32S8: u32 = 16;
}

/// One plane of a guest surface, by the identity the runtime keeps for its allocation.
///
/// `width` and `height` are physical: the record's size times its sample grid. For a colour
/// plane they are the allocation's exact size; for a depth plane they are the least size the
/// allocation must cover (the runtime sizes depth allocations to cover its canvas, so the host
/// may find a larger one). `format` is the guest code: the record's colour format (8, 11, 12 or
/// 13) or depth format (1 Z16, 2 Z24S8). `aa_grid` is `x | y << 8` for colour and 0 for depth.
#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub struct SurfaceKey {
    pub kind: u32,
    pub location: u32,
    pub offset: u32,
    pub pitch: u32,
    pub format: u32,
    pub width: u32,
    pub height: u32,
    pub aa_grid: u32,
}

impl SurfaceKey {
    /// The packet's opaque nonzero source key of this surface: a 64-bit FNV-1a digest of the
    /// key's words.
    pub fn source_key(&self) -> u64 {
        let words = [
            self.kind,
            self.location,
            self.offset,
            self.pitch,
            self.format,
            self.width,
            self.height,
            self.aa_grid,
        ];
        let mut hash = 0xcbf2_9ce4_8422_2325u64;
        for byte in words.iter().flat_map(|w| w.to_be_bytes()) {
            hash = (hash ^ u64::from(byte)).wrapping_mul(0x0000_0100_0000_01b3);
        }
        hash.max(1)
    }
}

/// What a resolver found for a key: the backend surface handle the owner borrows by, the host
/// image format (a packet format), the allocation's size, the planes cleared since it was
/// allocated (`PLANE_*` bits) and the generation it was borrowed at.
#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct ResolvedSurface {
    pub surface: u32,
    pub format: u32,
    pub width: u32,
    pub height: u32,
    pub cleared_planes: u32,
    pub reserved: u32,
    pub generation: u64,
}

/// Why a resolver refused a key. The host ABI returns these as negative statuses
/// ([`ResolveRefusal::status`]).
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum ResolveRefusal {
    /// The key is malformed for the runtime's lookup.
    Invalid,
    /// No allocation has this key, or more than one does.
    Absent,
    /// The allocation exists but cannot be borrowed (its format or kind is not importable).
    Unborrowable,
    /// The runtime could not look now (its decoder is mid-primitive or its owner is busy).
    Busy,
    /// The allocation changed while the host looked it up and borrowed it.
    Changed,
    /// The runtime reported a failure or a stale owner.
    Failed,
}

impl ResolveRefusal {
    pub const fn status(self) -> i32 {
        match self {
            Self::Invalid => -1,
            Self::Absent => -2,
            Self::Unborrowable => -3,
            Self::Busy => -4,
            Self::Changed => -5,
            Self::Failed => -6,
        }
    }

    /// The refusal of a host status; any status that is not one of the above is `Failed`.
    pub fn from_status(status: i32) -> Self {
        match status {
            -1 => Self::Invalid,
            -2 => Self::Absent,
            -3 => Self::Unborrowable,
            -4 => Self::Busy,
            -5 => Self::Changed,
            _ => Self::Failed,
        }
    }
}

/// The host's surface resolution, called only while the submission is held.
pub trait SurfaceResolver {
    fn resolve(&mut self, key: &SurfaceKey) -> Result<ResolvedSurface, ResolveRefusal>;
}

impl<F> SurfaceResolver for F
where
    F: FnMut(&SurfaceKey) -> Result<ResolvedSurface, ResolveRefusal>,
{
    fn resolve(&mut self, key: &SurfaceKey) -> Result<ResolvedSurface, ResolveRefusal> {
        self(key)
    }
}

/// Why a surface could not be bound or imported. Codes from 1 in declaration order
/// ([`SurfaceDeclineReason::code`]).
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum SurfaceDeclineReason {
    /// The host gave no resolver.
    NoResolver,
    /// The renderer's surface table is not where the target's layout puts it.
    TableLocation,
    /// The selected Main surface is not a record of the surface table.
    MainOutsideTable,
    /// The record's x or y origin is not zero.
    Origin,
    /// The record's colour format is not 8, 11, 12 or 13.
    ColourFormat,
    /// The record's depth format is not 0, 1 or 2.
    DepthFormat,
    /// The record's anti-aliasing mode has no supported sample grid.
    AntiAliasing,
    /// A plane's DMA context is neither local nor main memory.
    Location,
    /// The record's physical size is zero or does not fit the runtime's surfaces.
    Size,
    /// The resolver refused the key as malformed.
    InvalidKey,
    /// No allocation has the key, or more than one does.
    Absent,
    /// The allocation cannot be borrowed.
    Unborrowable,
    /// The runtime could not look now.
    Busy,
    /// The allocation changed while it was resolved.
    Changed,
    /// The runtime reported a failure.
    Failed,
    /// The host image format is not the one the guest format maps to.
    FormatMismatch,
    /// The record uses stencil, but the host depth image has no stencil plane.
    NoStencil,
    /// The borrowed size is not the key's (colour) or does not cover it (depth).
    SizeMismatch,
    /// A plane the packet loads or samples has not been cleared since its allocation.
    Uninitialised,
    /// A texture descriptor's colour association failed (depth as colour, a bad location, an
    /// unsupported mode or an ambiguous source).
    Association,
    /// A texture descriptor names no render target of the surface table; the runtime keeps
    /// such textures in its texture cache, which has no import.
    NotARenderTarget,
}

impl SurfaceDeclineReason {
    /// Every reason, in code order.
    pub const ALL: [Self; 21] = [
        Self::NoResolver,
        Self::TableLocation,
        Self::MainOutsideTable,
        Self::Origin,
        Self::ColourFormat,
        Self::DepthFormat,
        Self::AntiAliasing,
        Self::Location,
        Self::Size,
        Self::InvalidKey,
        Self::Absent,
        Self::Unborrowable,
        Self::Busy,
        Self::Changed,
        Self::Failed,
        Self::FormatMismatch,
        Self::NoStencil,
        Self::SizeMismatch,
        Self::Uninitialised,
        Self::Association,
        Self::NotARenderTarget,
    ];

    /// The stable code of this reason, from 1.
    pub fn code(self) -> u32 {
        1 + Self::ALL
            .iter()
            .position(|&reason| reason == self)
            .expect("every reason is listed") as u32
    }

    fn of(refusal: ResolveRefusal) -> Self {
        match refusal {
            ResolveRefusal::Invalid => Self::InvalidKey,
            ResolveRefusal::Absent => Self::Absent,
            ResolveRefusal::Unborrowable => Self::Unborrowable,
            ResolveRefusal::Busy => Self::Busy,
            ResolveRefusal::Changed => Self::Changed,
            ResolveRefusal::Failed => Self::Failed,
        }
    }
}

/// A surface decline with the record or descriptor it belongs to.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct SurfaceDecline {
    pub reason: SurfaceDeclineReason,
    /// The surface record's guest address, or the texture descriptor's.
    pub address: u32,
    /// The key involved, when one was formed.
    pub key: Option<SurfaceKey>,
}

impl fmt::Display for SurfaceDecline {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "surface {:#x}: {:?}", self.address, self.reason)?;
        if let Some(key) = self.key {
            write!(f, " ({key:?})")?;
        }
        Ok(())
    }
}

fn refuse(reason: SurfaceDeclineReason, address: u32, key: Option<SurfaceKey>) -> SurfaceDecline {
    SurfaceDecline {
        reason,
        address,
        key,
    }
}

fn location(dma: u32, address: u32) -> Result<u32, SurfaceDecline> {
    match Location::from_dma(dma) {
        Some(Location::Local) => Ok(LOCATION_LOCAL),
        Some(Location::Main) => Ok(LOCATION_MAIN),
        None => Err(refuse(SurfaceDeclineReason::Location, address, None)),
    }
}

/// `(width, height)` or `(x, y)`.
type Pair = (u32, u32);

/// The physical size and sample grid of a record a key may be formed from: zero origins, a
/// supported anti-aliasing mode and a nonzero size within the runtime's 16384 limit.
fn geometry(record: &SurfaceRecord, address: u32) -> Result<(Pair, Pair), SurfaceDecline> {
    use SurfaceDeclineReason as R;
    if record.x_origin() != 0 || record.y_origin() != 0 {
        return Err(refuse(R::Origin, address, None));
    }
    let grid = record
        .sample_grid()
        .ok_or_else(|| refuse(R::AntiAliasing, address, None))?;
    let (width, height) = record.physical_size().expect("the grid is supported");
    if !(1..=16384).contains(&width) || !(1..=16384).contains(&height) {
        return Err(refuse(R::Size, address, None));
    }
    Ok(((width, height), grid))
}

/// The colour plane's key of the record at `address`.
pub fn colour_key(record: &SurfaceRecord, address: u32) -> Result<SurfaceKey, SurfaceDecline> {
    let ((width, height), (gx, gy)) = geometry(record, address)?;
    if !matches!(record.colour_format(), 8 | 11 | 12 | 13) {
        return Err(refuse(SurfaceDeclineReason::ColourFormat, address, None));
    }
    Ok(SurfaceKey {
        kind: KIND_COLOUR,
        location: location(record.colour_dma(), address)?,
        offset: record.colour_offset(),
        pitch: record.colour_pitch(),
        format: record.colour_format(),
        width,
        height,
        aa_grid: gx | (gy << 8),
    })
}

/// The depth plane's key of the record at `address`, or `None` when the record has no depth
/// plane (depth format 0).
pub fn depth_key(
    record: &SurfaceRecord,
    address: u32,
) -> Result<Option<SurfaceKey>, SurfaceDecline> {
    let ((width, height), _) = geometry(record, address)?;
    match record.depth_format() {
        0 => Ok(None),
        format @ (1 | 2) => Ok(Some(SurfaceKey {
            kind: KIND_DEPTH,
            location: location(record.depth_dma(), address)?,
            offset: record.depth_offset(),
            pitch: record.depth_pitch(),
            format,
            width,
            height,
            aa_grid: 0,
        })),
        _ => Err(refuse(SurfaceDeclineReason::DepthFormat, address, None)),
    }
}

/// The packet format a colour plane of guest format `format` must have on the host: the
/// runtime keeps A8R8G8B8 surfaces as RGBA8, and the float formats as themselves.
pub fn colour_packet_format(format: u32) -> Option<u32> {
    match format {
        8 => Some(host_format::RGBA8),
        11 => Some(host_format::RGBA16F),
        12 => Some(host_format::RGBA32F),
        13 => Some(host_format::R32F),
        _ => None,
    }
}

fn depth_packet_format(format: u32) -> bool {
    matches!(
        format,
        host_format::D32F | host_format::D24S8 | host_format::D32S8
    )
}

fn has_stencil(format: u32) -> bool {
    matches!(format, host_format::D24S8 | host_format::D32S8)
}

/// One imported host surface and the packet image that stands for it.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ImportedSurface {
    /// The surface record, or the texture descriptor, that first imported it.
    pub address: u32,
    pub key: SurfaceKey,
    pub resolved: ResolvedSurface,
    pub image: u32,
}

/// The planes of a binding's record, resolved and checked but not yet added to the packet.
struct Planes {
    physical: (u32, u32),
    colour: (SurfaceKey, ResolvedSurface),
    depth: Option<(SurfaceKey, ResolvedSurface)>,
    stencil: bool,
}

/// The 2.12 Main targets over a host resolver (see the module documentation).
pub struct V212Surfaces<'r> {
    resolver: Option<&'r mut dyn SurfaceResolver>,
    table_offset: Option<u32>,
    imported: Vec<ImportedSurface>,
    candidates: Vec<(u32, SurfaceRecord)>,
    declines: Vec<SurfaceDecline>,
    /// The host's answer for each key asked in this window.
    answers: Vec<(SurfaceKey, Result<ResolvedSurface, SurfaceDeclineReason>)>,
}

impl<'r> V212Surfaces<'r> {
    /// Targets resolved through `resolver` (none: every bind declines), with the renderer's
    /// surface table at `renderer + table_offset` (none: not established, and every bind
    /// declines).
    pub fn new(resolver: Option<&'r mut dyn SurfaceResolver>, table_offset: Option<u32>) -> Self {
        Self {
            resolver,
            table_offset,
            imported: Vec::new(),
            candidates: Vec::new(),
            declines: Vec::new(),
            answers: Vec::new(),
        }
    }

    /// The retail 2.12 targets: the table at [`RETAIL_V212_SURFACE_TABLE`].
    pub fn retail_v212(resolver: Option<&'r mut dyn SurfaceResolver>) -> Self {
        Self::new(resolver, Some(RETAIL_V212_SURFACE_TABLE))
    }

    /// Every surface the window declined, in the order it met them. A declined record other
    /// than Main's is left unbound; Main's own decline also declines the window.
    pub fn declines(&self) -> &[SurfaceDecline] {
        &self.declines
    }

    /// The surfaces imported so far.
    pub fn imported(&self) -> &[ImportedSurface] {
        &self.imported
    }

    /// The surface-table records `(address, record)` of the bound window, in table order without
    /// repeats; empty before `bind`.
    pub fn surface_records(&self) -> &[(u32, SurfaceRecord)] {
        &self.candidates
    }

    fn note(&mut self, decline: SurfaceDecline) -> SurfaceDecline {
        self.declines.push(decline);
        decline
    }

    /// Checks that the table the producer inputs read is at the target's location.
    fn check_table(
        &self,
        renderer: &RendererObject,
        main: &SelectedSurface,
    ) -> Result<(), SurfaceDecline> {
        use SurfaceDeclineReason as R;
        let offset = self
            .table_offset
            .ok_or_else(|| refuse(R::TableLocation, renderer.address, None))?;
        for (position, entry) in renderer.surface_table.iter().enumerate() {
            let expected = u64::from(renderer.address)
                + u64::from(offset)
                + u64::from(SURFACE_RECORD_BYTES) * position as u64;
            if u64::from(entry.address) != expected {
                return Err(refuse(R::TableLocation, entry.address, None));
            }
        }
        let inside = renderer
            .surface_table
            .iter()
            .any(|entry| entry.address == main.address && entry.value == main.record);
        if !inside {
            return Err(refuse(R::MainOutsideTable, main.address, None));
        }
        Ok(())
    }

    /// Resolves `key` once per window: a later request for the same key gets the first answer,
    /// so one key never stands for two allocations and the host is asked once.
    fn resolve(
        &mut self,
        key: SurfaceKey,
        address: u32,
    ) -> Result<ResolvedSurface, SurfaceDecline> {
        let answer = match self.answers.iter().find(|(asked, _)| *asked == key) {
            Some((_, answer)) => *answer,
            None => {
                let resolver = self
                    .resolver
                    .as_deref_mut()
                    .ok_or_else(|| refuse(SurfaceDeclineReason::NoResolver, address, Some(key)))?;
                let answer = match resolver.resolve(&key) {
                    Ok(found)
                        if found.surface == 0 || found.generation == 0 || found.reserved != 0 =>
                    {
                        Err(SurfaceDeclineReason::Failed)
                    }
                    Ok(found) => Ok(found),
                    Err(refusal) => Err(SurfaceDeclineReason::of(refusal)),
                };
                self.answers.push((key, answer));
                answer
            }
        };
        answer.map_err(|reason| refuse(reason, address, Some(key)))
    }

    /// Resolves and checks every plane the record's target uses, without touching the packet.
    fn planes(&mut self, record: &SurfaceRecord, address: u32) -> Result<Planes, SurfaceDecline> {
        use SurfaceDeclineReason as R;
        let colour = colour_key(record, address)?;
        let depth = depth_key(record, address)?;
        let expected = colour_packet_format(colour.format).expect("colour_key checked the format");
        let resolved = self.resolve(colour, address)?;
        if resolved.format != expected {
            return Err(refuse(R::FormatMismatch, address, Some(colour)));
        }
        if (resolved.width, resolved.height) != (colour.width, colour.height) {
            return Err(refuse(R::SizeMismatch, address, Some(colour)));
        }
        let uses = record.target_uses();
        let depth = match depth {
            Some(key) => {
                let found = self.resolve(key, address)?;
                if !depth_packet_format(found.format) {
                    return Err(refuse(R::FormatMismatch, address, Some(key)));
                }
                if uses.stencil && !has_stencil(found.format) {
                    return Err(refuse(R::NoStencil, address, Some(key)));
                }
                if found.width < key.width || found.height < key.height {
                    return Err(refuse(R::SizeMismatch, address, Some(key)));
                }
                Some((key, found))
            }
            None => None,
        };
        Ok(Planes {
            physical: (colour.width, colour.height),
            colour: (colour, resolved),
            depth,
            stencil: uses.stencil,
        })
    }

    /// The packet image of a resolved surface, added once per key.
    fn image(
        &mut self,
        builder: &mut SceneBuilder,
        address: u32,
        key: SurfaceKey,
        resolved: ResolvedSurface,
    ) -> u32 {
        if let Some(found) = self.imported.iter().find(|s| s.key == key) {
            return found.image;
        }
        let image = builder.add_image(OwnedImage::attachment(
            resolved.format,
            resolved.width,
            resolved.height,
        ));
        self.imported.push(ImportedSurface {
            address,
            key,
            resolved,
            image,
        });
        image
    }

    fn binding(
        &mut self,
        builder: &mut SceneBuilder,
        address: u32,
        planes: &Planes,
    ) -> SurfaceBinding {
        let (colour_key, colour) = planes.colour;
        let colour_image = self.image(builder, address, colour_key, colour);
        let load = |image| AttachmentImage {
            image,
            load: LoadOp::Load,
        };
        let depth = planes
            .depth
            .map(|(key, resolved)| (self.image(builder, address, key, resolved), resolved));
        SurfaceBinding {
            address,
            physical: planes.physical,
            colour_format: colour.format,
            depth_format: depth.map_or(0, |(_, resolved)| resolved.format),
            colour: Some(load(colour_image)),
            depth: depth.map(|(image, _)| load(image)),
            stencil: depth
                .filter(|_| planes.stencil)
                .map(|(image, _)| load(image)),
            depth_initialised: depth.is_some_and(|(_, r)| r.cleared_planes & PLANE_DEPTH != 0),
            stencil_initialised: planes.stencil
                && depth.is_some_and(|(_, r)| r.cleared_planes & PLANE_STENCIL != 0),
        }
    }

    /// A depth-only binding of `record`'s depth plane, or `None` when it has no depth format.
    fn depth_only(
        &mut self,
        builder: &mut SceneBuilder,
        record: &SurfaceRecord,
        address: u32,
    ) -> Result<Option<SurfaceBinding>, SurfaceDecline> {
        use SurfaceDeclineReason as R;
        if record.depth_format() == 0 {
            return Ok(None);
        }
        let Some(key) = depth_key(record, address)? else {
            return Ok(None);
        };
        let found = self.resolve(key, address)?;
        if !depth_packet_format(found.format) {
            return Err(refuse(R::FormatMismatch, address, Some(key)));
        }
        let stencil = record.target_uses().stencil;
        if stencil && !has_stencil(found.format) {
            return Err(refuse(R::NoStencil, address, Some(key)));
        }
        if found.width < key.width || found.height < key.height {
            return Err(refuse(R::SizeMismatch, address, Some(key)));
        }
        let image = self.image(builder, address, key, found);
        let load = AttachmentImage {
            image,
            load: LoadOp::Load,
        };
        Ok(Some(SurfaceBinding {
            address,
            physical: (key.width, key.height),
            colour_format: 0,
            depth_format: found.format,
            colour: None,
            depth: Some(load),
            stencil: stencil.then_some(load),
            depth_initialised: found.cleared_planes & PLANE_DEPTH != 0,
            stencil_initialised: stencil && found.cleared_planes & PLANE_STENCIL != 0,
        }))
    }

    /// The key of the depth plane a producer texture names (`depth_plane_image`): a Z24S8 plane
    /// at the descriptor's location, offset and pitch, at least the descriptor's size.
    pub fn depth_plane_key(request: &DepthPlaneRequest) -> Result<SurfaceKey, SurfaceDecline> {
        let plane = &request.plane;
        if !(1..=16384).contains(&plane.width) || !(1..=16384).contains(&plane.height) {
            return Err(refuse(SurfaceDeclineReason::Size, request.address, None));
        }
        Ok(SurfaceKey {
            kind: KIND_DEPTH,
            location: match plane.location {
                Location::Local => LOCATION_LOCAL,
                Location::Main => LOCATION_MAIN,
            },
            offset: plane.offset,
            pitch: plane.pitch,
            format: 2,
            width: plane.width,
            height: plane.height,
            aa_grid: 0,
        })
    }

    /// The planes `image` is loaded or sampled through in `builder`.
    fn used_planes(builder: &SceneBuilder, image: u32) -> u32 {
        let mut planes = 0;
        for pass in &builder.passes {
            if pass.colour.image == image && pass.colour.load == LOAD_LOAD {
                planes |= PLANE_COLOUR;
            }
            if pass.depth.image == image && pass.depth.load == LOAD_LOAD {
                planes |= PLANE_DEPTH;
            }
            // A stencil record's load 1 keeps the plane's contents.
            if pass.stencil.image == image && pass.stencil.load == 1 {
                planes |= PLANE_STENCIL;
            }
        }
        // A depth-colour step reads its source's depth plane (`depth-as-colour.md`, "The packet
        // step") and a colour snapshot its colour plane (`colour-snapshot.md`), so the host must
        // certify it.
        for step in &builder.depth_colour {
            if step.source_image == image {
                planes |= if step.encoding == COLOUR_SNAPSHOT {
                    PLANE_COLOUR
                } else {
                    PLANE_DEPTH
                };
            }
        }
        if builder.views.iter().any(|(view, _)| view.image == image) {
            let depth = builder
                .images
                .get(image as usize)
                .is_some_and(|i| depth_packet_format(i.format));
            planes |= if depth { PLANE_DEPTH } else { PLANE_COLOUR };
        }
        planes
    }

    /// The window's imports, with the planes the packet needs initialized and the generation
    /// each surface was borrowed at, or the first imported surface whose needed planes were
    /// not cleared since its allocation.
    pub fn plan_imports(
        &self,
        builder: &SceneBuilder,
    ) -> Result<Vec<(PacketImport, u64)>, SurfaceDecline> {
        let mut imports = Vec::with_capacity(self.imported.len());
        for surface in &self.imported {
            let required = Self::used_planes(builder, surface.image);
            if required & !surface.resolved.cleared_planes != 0 {
                return Err(refuse(
                    SurfaceDeclineReason::Uninitialised,
                    surface.address,
                    Some(surface.key),
                ));
            }
            imports.push((
                PacketImport {
                    image: surface.image,
                    required_planes: required,
                    source_key: surface.key.source_key(),
                    surface: surface.resolved.surface,
                    reserved: 0,
                },
                surface.resolved.generation,
            ));
        }
        Ok(imports)
    }
}

impl MainTargets for V212Surfaces<'_> {
    fn bind(
        &mut self,
        builder: &mut SceneBuilder,
        renderer: &RendererObject,
        main: &SelectedSurface,
    ) -> Result<Vec<SurfaceBinding>, String> {
        if self.resolver.is_none() {
            return Err(self
                .note(refuse(SurfaceDeclineReason::NoResolver, main.address, None))
                .to_string());
        }
        self.check_table(renderer, main)
            .map_err(|decline| self.note(decline).to_string())?;
        self.candidates.clear();
        for entry in &renderer.surface_table {
            if self
                .candidates
                .iter()
                .all(|(address, _)| *address != entry.address)
            {
                self.candidates.push((entry.address, entry.value));
            }
        }

        // Main's record must bind completely; the others bind when they resolve.
        let main_planes = self
            .planes(&main.record, main.address)
            .map_err(|decline| self.note(decline).to_string())?;
        let mut staged = vec![(main.address, main_planes)];
        let others: Vec<(u32, SurfaceRecord)> = self
            .candidates
            .iter()
            .filter(|(address, _)| *address != main.address)
            .copied()
            .collect();
        for (address, record) in others {
            match self.planes(&record, address) {
                Ok(planes) => staged.push((address, planes)),
                Err(decline) => {
                    self.note(decline);
                }
            }
        }
        let mut bindings: Vec<SurfaceBinding> = staged
            .iter()
            .map(|(address, planes)| self.binding(builder, *address, planes))
            .collect();
        builder.output_image = bindings[0].colour.expect("every binding has colour").image;
        // The downsample record, outside the table, binds depth-only when its plane resolves
        // (`retail-v2.12.md`, "Main's targets").
        let q = renderer.downsample_record;
        if bindings.iter().all(|b| b.address != q.address) {
            match self.depth_only(builder, &q.value, q.address) {
                Ok(Some(binding)) => bindings.push(binding),
                Ok(None) => {}
                Err(decline) => {
                    self.note(decline);
                }
            }
        }
        Ok(bindings)
    }

    /// The item's texture sources by `material-textures.md`
    /// (`material_textures::read_retail_v212`), read from the window's copy. Every case the
    /// specification does not establish declines the window with the reader's error.
    fn item_textures(
        &mut self,
        inputs: &ItemTextureInputs<'_>,
    ) -> Option<Result<ItemTextureSources, String>> {
        Some(v212_item_textures(inputs))
    }

    fn texture_image(
        &mut self,
        builder: &mut SceneBuilder,
        request: &TextureRequest,
    ) -> Option<u32> {
        use SurfaceDeclineReason as R;
        if self.resolver.is_none() {
            self.note(refuse(R::NoResolver, request.address, None));
            return None;
        }
        let position = match associate_colour(&request.descriptor, &self.candidates) {
            Ok(Some(position)) => position,
            Ok(None) => {
                self.note(refuse(R::NotARenderTarget, request.address, None));
                return None;
            }
            Err(_) => {
                self.note(refuse(R::Association, request.address, None));
                return None;
            }
        };
        let (address, record) = self.candidates[position];
        let resolved = colour_key(&record, address).and_then(|key| {
            let found = self.resolve(key, address)?;
            if Some(found.format) != colour_packet_format(key.format) {
                return Err(refuse(R::FormatMismatch, address, Some(key)));
            }
            if (found.width, found.height) != (key.width, key.height) {
                return Err(refuse(R::SizeMismatch, address, Some(key)));
            }
            Ok((key, found))
        });
        match resolved {
            Ok((key, found)) => Some(self.image(builder, request.address, key, found)),
            Err(decline) => {
                self.note(decline);
                None
            }
        }
    }

    /// Imports the depth plane by its surface key (`retail-v2.12.md`, "Surface identities"), as
    /// any record's depth plane: the shadow map lighting's unit 1 names is not in the surface
    /// table. The allocation must be a depth image of at least the plane's size; Z24S8 needs a
    /// stencil-capable host format only when a pass uses the stencil, which no derivation does.
    fn depth_plane_image(
        &mut self,
        builder: &mut SceneBuilder,
        request: &DepthPlaneRequest,
    ) -> Option<u32> {
        use SurfaceDeclineReason as R;
        if self.resolver.is_none() {
            self.note(refuse(R::NoResolver, request.address, None));
            return None;
        }
        let resolved = Self::depth_plane_key(request).and_then(|key| {
            let found = self.resolve(key, request.address)?;
            if !depth_packet_format(found.format) {
                return Err(refuse(R::FormatMismatch, request.address, Some(key)));
            }
            if found.width < key.width || found.height < key.height {
                return Err(refuse(R::SizeMismatch, request.address, Some(key)));
            }
            Ok((key, found))
        });
        match resolved {
            Ok((key, found)) => Some(self.image(builder, request.address, key, found)),
            Err(decline) => {
                self.note(decline);
                None
            }
        }
    }
}

/// One item's texture sources on retail 2.12 (`material-textures.md`), in the planner's types.
pub fn v212_item_textures(inputs: &ItemTextureInputs<'_>) -> Result<ItemTextureSources, String> {
    let textures =
        material_textures::read_retail_v212(inputs.memory, inputs.source, inputs.mbi, inputs.pass)
            .map_err(|error| error.to_string())?;
    let binding = |b: &material_textures::TextureBinding| MaterialTextureBinding {
        unit: b.unit,
        selection: b.selection,
        address: b.address,
        descriptor: b.descriptor,
        inherited_border: None,
    };
    Ok(ItemTextureSources {
        ordinary: textures.ordinary.iter().map(binding).collect(),
        producer: textures.producer.iter().map(binding).collect(),
        attribute6: Ok(textures.attribute6),
    })
}

impl V212Targets for V212Surfaces<'_> {
    fn imports(&mut self, builder: &SceneBuilder) -> Result<Vec<(PacketImport, u64)>, String> {
        self.plan_imports(builder)
            .map_err(|decline| self.note(decline).to_string())
    }
}
