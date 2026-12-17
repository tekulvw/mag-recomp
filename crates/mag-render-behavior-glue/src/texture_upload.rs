//! Native upload of guest asset textures for a Main packet (`texture-upload.md`).
//!
//! Lab-only and inert: nothing constructs these types unless a caller does.
//!
//! - [`TextureUploadCache`] keeps decoded images across windows, keyed by content identity: the
//!   storage words of the descriptor (`scene_plan::storage_words`) plus either the exact source
//!   bytes (a digest picks the candidates, a byte comparison decides) or an allocation and
//!   version the guest write watch vouches for ([`SourceVersions`]). A lookup without a version
//!   reads and compares a snapshot of the span and is counted
//!   ([`UploadStats::snapshot_reads`]): that is the counted snapshot fallback of
//!   `architecture.md` until texture writers have coverage. The cache is bounded by entries and
//!   bytes and evicts the least recently used entry; [`TextureUploadCache::revoke_all`] drops
//!   everything after a source failure or a VM change. Images are shared (`Arc`), so a packet that
//!   already holds one keeps it after eviction.
//! - [`UploadedTextures`] wraps another [`MainTargets`] and answers
//!   [`MainTargets::texture_image`] for asset textures from the cache. A request that names a
//!   render target goes to the wrapped targets (their import path) unchanged; a request whose
//!   source span overlaps a render target is refused, because a render target's content lives in
//!   the renderer, not in guest memory. Every refusal is a named [`TextureUploadDecline`].

use crate::abi::{DIMENSION_2D, DIMENSION_CUBE, OwnedImage, OwnedSubresource, SceneBuilder};
use crate::main_packet::{
    DepthPlaneRequest, ItemTextureInputs, ItemTextureSources, MainTargets, TextureRequest,
};
use mag_render_adapter_core::fast_hash::FastHasher;
use mag_render_behavior::effects::SurfaceBinding;
use mag_render_behavior::guest::GuestMemory;
use mag_render_behavior::producers::RendererObject;
use mag_render_behavior::rsx_location::RsxAddressMap;
use mag_render_behavior::scene_plan::storage_words;
use mag_render_behavior::surfaces::{Location, SelectedSurface};
use mag_render_behavior::texture_upload::{
    DecodedTexture, UploadDecline, UploadLayout, decode_upload, plan_upload, read_upload_source,
};
use std::collections::{BTreeMap, HashMap};
use std::hash::Hasher;
use std::sync::Arc;

/// The cache's bounds.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct UploadLimits {
    /// Entries kept at most.
    pub max_entries: usize,
    /// Source plus decoded bytes kept at most.
    pub max_bytes: u64,
    /// The largest source span or decoded image of one texture; larger ones decline `Budget`.
    pub max_texture_bytes: u64,
}

impl Default for UploadLimits {
    fn default() -> Self {
        Self {
            max_entries: 2048,
            max_bytes: 256 << 20,
            max_texture_bytes: 64 << 20,
        }
    }
}

/// A version the guest write watch issued for a span: the allocation it belongs to and the
/// allocation's write version. Equal versions mean no guest write between the two reads.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub struct SourceVersion {
    pub allocation: u64,
    pub version: u64,
}

/// The guest write watch, as the cache sees it.
pub trait SourceVersions {
    /// The version of the RSX span (`location`, `offset`, `length`), or `None` when the watch
    /// cannot vouch for every byte of it (the span is read again).
    fn version(&self, location: Location, offset: u32, length: u64) -> Option<SourceVersion>;
}

impl<F> SourceVersions for F
where
    F: Fn(Location, u32, u64) -> Option<SourceVersion>,
{
    fn version(&self, location: Location, offset: u32, length: u64) -> Option<SourceVersion> {
        self(location, offset, length)
    }
}

/// The cache's counters.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct UploadStats {
    /// Lookups the write watch answered without a read.
    pub version_hits: u64,
    /// Lookups answered by equal source bytes (no decode).
    pub content_hits: u64,
    /// Images decoded.
    pub decodes: u64,
    /// Spans read because no version was available: the counted snapshot fallback.
    pub snapshot_reads: u64,
    /// Spans read because their version was new to the cache.
    pub version_reads: u64,
    /// Decoded images returned but too large to keep.
    pub uncached: u64,
    pub evictions: u64,
    /// Entries dropped by [`TextureUploadCache::revoke_all`].
    pub revocations: u64,
    /// Declines by [`decline_name`].
    pub declines: BTreeMap<&'static str, u64>,
    pub entries: usize,
    pub resident_bytes: u64,
}

/// The stable name of a decline, for counting.
pub fn decline_name(decline: &UploadDecline) -> &'static str {
    match decline {
        UploadDecline::Location(_) => "location",
        UploadDecline::BorderTexels => "border-texels",
        UploadDecline::Dimension(_) => "dimension",
        UploadDecline::Slices(_) => "slices",
        UploadDecline::DepthFormat(_) => "depth-format",
        UploadDecline::Format(_) => "format",
        UploadDecline::Extent { .. } => "extent",
        UploadDecline::CubeNotSquare { .. } => "cube-not-square",
        UploadDecline::Levels { .. } => "levels",
        UploadDecline::SwizzledNonPowerOfTwo { .. } => "swizzled-non-power-of-two",
        UploadDecline::LinearMipChain(_) => "linear-mip-chain",
        UploadDecline::Pitch { .. } => "pitch",
        UploadDecline::SourceRange { .. } => "source-range",
        UploadDecline::Budget { .. } => "budget",
        UploadDecline::Unreadable(_) => "unreadable",
        UploadDecline::SourceLength { .. } => "source-length",
        UploadDecline::Allocation => "allocation",
    }
}

/// An uploaded packet image and its cache identity.
#[derive(Debug, PartialEq, Eq)]
pub struct UploadedImage {
    /// The cache entry's identity, unique for the cache's lifetime (never reused for other
    /// content).
    pub id: u64,
    pub image: OwnedImage,
}

/// Versions kept per entry; older ones are forgotten.
const VERSIONS_PER_ENTRY: usize = 4;

struct Entry {
    storage: [u32; 4],
    digest: u64,
    source: Vec<u8>,
    image: Arc<UploadedImage>,
    bytes: u64,
    used: u64,
    versions: Vec<SourceVersion>,
}

type ContentKey = ([u32; 4], u64);
type VersionKey = ([u32; 4], SourceVersion);

/// Decoded guest textures kept across windows (see the module documentation).
pub struct TextureUploadCache {
    limits: UploadLimits,
    native_keys: bool,
    entries: HashMap<u64, Entry>,
    by_content: HashMap<ContentKey, Vec<u64>>,
    by_version: HashMap<VersionKey, u64>,
    clock: u64,
    next_id: u64,
    bytes: u64,
    stats: UploadStats,
}

fn digest(bytes: &[u8]) -> u64 {
    let mut hasher = FastHasher::default();
    hasher.write(bytes);
    hasher.finish()
}

fn owned_image(decoded: DecodedTexture, key: u32) -> OwnedImage {
    OwnedImage {
        format: decoded.format as u32,
        dimension: if decoded.cube {
            DIMENSION_CUBE
        } else {
            DIMENSION_2D
        },
        width: decoded.width,
        height: decoded.height,
        depth: 1,
        layers: decoded.layers,
        mip_count: decoded.mip_count,
        samples: 1,
        subresources: decoded
            .subresources
            .into_iter()
            .map(|s| OwnedSubresource {
                mip: s.mip,
                layer: s.layer,
                width: s.width,
                height: s.height,
                depth: 1,
                row_bytes: s.row_bytes,
                bytes: s.bytes,
            })
            .collect(),
        key,
    }
}

impl TextureUploadCache {
    pub fn new(limits: UploadLimits) -> Self {
        Self {
            limits,
            native_keys: false,
            entries: HashMap::new(),
            by_content: HashMap::new(),
            by_version: HashMap::new(),
            clock: 0,
            next_id: 1,
            bytes: 0,
            stats: UploadStats::default(),
        }
    }

    /// Opt-in: give each image the native content key of its entry (`OwnedImage::key`), so the
    /// native worker keeps the uploaded bytes resident across packets. The native key table is
    /// process-wide; enable this only when no other packet producer sets keys. Keys are the
    /// entry identity's low 32 bits and stop (key 0) once identities pass `u32::MAX`, so a key
    /// never names two contents.
    pub fn with_native_keys(mut self) -> Self {
        self.native_keys = true;
        self
    }

    pub fn limits(&self) -> UploadLimits {
        self.limits
    }

    pub fn stats(&self) -> UploadStats {
        UploadStats {
            entries: self.entries.len(),
            resident_bytes: self.bytes,
            ..self.stats.clone()
        }
    }

    /// Drops every entry: a source failure or a VM change revokes every retained source.
    /// Images already handed out stay valid for their holders.
    pub fn revoke_all(&mut self) {
        self.stats.revocations += self.entries.len() as u64;
        self.entries.clear();
        self.by_content.clear();
        self.by_version.clear();
        self.bytes = 0;
    }

    /// Counts and returns a decline.
    pub fn note(&mut self, decline: UploadDecline) -> UploadDecline {
        *self
            .stats
            .declines
            .entry(decline_name(&decline))
            .or_default() += 1;
        decline
    }

    fn touch(&mut self, id: u64) -> Arc<UploadedImage> {
        self.clock += 1;
        let entry = self.entries.get_mut(&id).expect("indexed entries exist");
        entry.used = self.clock;
        Arc::clone(&entry.image)
    }

    fn remember_version(&mut self, id: u64, storage: [u32; 4], version: SourceVersion) {
        let entry = self.entries.get_mut(&id).expect("indexed entries exist");
        if entry.versions.contains(&version) {
            return;
        }
        if entry.versions.len() == VERSIONS_PER_ENTRY {
            let old = entry.versions.remove(0);
            if self.by_version.get(&(storage, old)) == Some(&id) {
                self.by_version.remove(&(storage, old));
            }
        }
        entry.versions.push(version);
        self.by_version.insert((storage, version), id);
    }

    fn remove(&mut self, id: u64) {
        let Some(entry) = self.entries.remove(&id) else {
            return;
        };
        self.bytes -= entry.bytes;
        let key = (entry.storage, entry.digest);
        if let Some(ids) = self.by_content.get_mut(&key) {
            ids.retain(|other| *other != id);
            if ids.is_empty() {
                self.by_content.remove(&key);
            }
        }
        for version in entry.versions {
            if self.by_version.get(&(entry.storage, version)) == Some(&id) {
                self.by_version.remove(&(entry.storage, version));
            }
        }
    }

    /// Plans, then uploads, `descriptor` (see [`Self::upload_planned`]).
    pub fn upload(
        &mut self,
        descriptor: &[u32; 8],
        memory: &dyn GuestMemory,
        map: &dyn RsxAddressMap,
        versions: Option<&dyn SourceVersions>,
    ) -> Result<Arc<UploadedImage>, UploadDecline> {
        let layout =
            plan_upload(descriptor, self.limits.max_texture_bytes).map_err(|d| self.note(d))?;
        self.upload_planned(descriptor, &layout, memory, map, versions)
    }

    /// The image of `descriptor`, whose admitted layout is `layout`: from a version the watch
    /// vouches for, else from equal source bytes, else decoded now and kept.
    pub fn upload_planned(
        &mut self,
        descriptor: &[u32; 8],
        layout: &UploadLayout,
        memory: &dyn GuestMemory,
        map: &dyn RsxAddressMap,
        versions: Option<&dyn SourceVersions>,
    ) -> Result<Arc<UploadedImage>, UploadDecline> {
        let storage = storage_words(descriptor);
        let version =
            versions.and_then(|v| v.version(layout.location, layout.offset, layout.source_bytes));
        match version {
            Some(version) => {
                if let Some(&id) = self.by_version.get(&(storage, version)) {
                    self.stats.version_hits += 1;
                    return Ok(self.touch(id));
                }
                self.stats.version_reads += 1;
            }
            None => self.stats.snapshot_reads += 1,
        }
        let source = read_upload_source(memory, map, layout).map_err(|d| self.note(d))?;
        let digest = digest(&source);
        let found = self.by_content.get(&(storage, digest)).and_then(|ids| {
            ids.iter()
                .copied()
                .find(|id| self.entries.get(id).is_some_and(|e| e.source == source))
        });
        if let Some(id) = found {
            self.stats.content_hits += 1;
            if let Some(version) = version {
                self.remember_version(id, storage, version);
            }
            return Ok(self.touch(id));
        }
        let decoded = decode_upload(layout, &source).map_err(|d| self.note(d))?;
        self.stats.decodes += 1;
        let id = self.next_id;
        self.next_id += 1;
        let key = if self.native_keys {
            u32::try_from(id).unwrap_or(0)
        } else {
            0
        };
        let image = Arc::new(UploadedImage {
            id,
            image: owned_image(decoded, key),
        });
        let bytes = source.len() as u64 + layout.decoded_bytes;
        if bytes > self.limits.max_bytes || self.limits.max_entries == 0 {
            self.stats.uncached += 1;
            return Ok(image);
        }
        while !self.entries.is_empty()
            && (self.entries.len() >= self.limits.max_entries
                || self.bytes + bytes > self.limits.max_bytes)
        {
            let victim = self
                .entries
                .iter()
                .min_by_key(|(_, e)| e.used)
                .map(|(id, _)| *id)
                .expect("non-empty");
            self.remove(victim);
            self.stats.evictions += 1;
        }
        self.clock += 1;
        self.entries.insert(
            id,
            Entry {
                storage,
                digest,
                source,
                image: Arc::clone(&image),
                bytes,
                used: self.clock,
                versions: Vec::new(),
            },
        );
        self.bytes += bytes;
        self.by_content
            .entry((storage, digest))
            .or_default()
            .push(id);
        if let Some(version) = version {
            self.remember_version(id, storage, version);
        }
        Ok(image)
    }
}

/// What the wrapped targets know about the window's render targets.
pub trait RenderTargetAliases {
    /// Whether `request` names a render target the targets import, or might (an ambiguous or
    /// failed association). Such a request is answered by the targets' own import path.
    fn names_render_target(&self, request: &TextureRequest) -> bool;

    /// Whether the RSX span (`location`, `offset`, `length`) overlaps memory a render target of
    /// the window occupies.
    fn overlaps_render_target(&self, location: Location, offset: u32, length: u64) -> bool;
}

/// Why [`UploadedTextures`] has no image for a request.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum TextureUploadDeclineReason {
    /// A texture was asked for before the targets were bound.
    NotBound,
    /// The source span overlaps a render target's memory.
    AliasesRenderTarget,
    /// The decoder or the cache declined.
    Upload(UploadDecline),
}

/// A decline with the request it belongs to.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct TextureUploadDecline {
    /// The descriptor's guest address.
    pub address: u32,
    pub descriptor: [u32; 8],
    pub reason: TextureUploadDeclineReason,
}

/// Targets that upload asset textures (see the module documentation).
pub struct UploadedTextures<'a, T> {
    inner: T,
    cache: &'a mut TextureUploadCache,
    memory: &'a dyn GuestMemory,
    map: &'a dyn RsxAddressMap,
    versions: Option<&'a dyn SourceVersions>,
    bound: bool,
    /// Packet images added by this window, by cache identity.
    added: Vec<(u64, u32)>,
    declines: Vec<TextureUploadDecline>,
}

impl<'a, T> UploadedTextures<'a, T> {
    /// `inner` answers binding, item sources and render-target textures; asset textures are read
    /// from `memory` (the window's owned copy) through `map` and kept in `cache`.
    pub fn new(
        inner: T,
        cache: &'a mut TextureUploadCache,
        memory: &'a dyn GuestMemory,
        map: &'a dyn RsxAddressMap,
    ) -> Self {
        Self {
            inner,
            cache,
            memory,
            map,
            versions: None,
            bound: false,
            added: Vec::new(),
            declines: Vec::new(),
        }
    }

    /// Uses the guest write watch's versions for reuse without reads.
    pub fn with_versions(mut self, versions: &'a dyn SourceVersions) -> Self {
        self.versions = Some(versions);
        self
    }

    pub fn inner(&self) -> &T {
        &self.inner
    }

    pub fn inner_mut(&mut self) -> &mut T {
        &mut self.inner
    }

    pub fn into_inner(self) -> T {
        self.inner
    }

    /// Every request this window declined, in order.
    pub fn declines(&self) -> &[TextureUploadDecline] {
        &self.declines
    }

    /// The packet images uploaded in this window, with their cache identities.
    pub fn uploaded(&self) -> &[(u64, u32)] {
        &self.added
    }

    fn decline(&mut self, request: &TextureRequest, reason: TextureUploadDeclineReason) {
        self.declines.push(TextureUploadDecline {
            address: request.address,
            descriptor: request.descriptor,
            reason,
        });
    }
}

impl<T: MainTargets + RenderTargetAliases> MainTargets for UploadedTextures<'_, T> {
    fn bind(
        &mut self,
        builder: &mut SceneBuilder,
        renderer: &RendererObject,
        main: &SelectedSurface,
    ) -> Result<Vec<SurfaceBinding>, String> {
        let bindings = self.inner.bind(builder, renderer, main)?;
        self.bound = true;
        Ok(bindings)
    }

    fn item_textures(
        &mut self,
        inputs: &ItemTextureInputs<'_>,
    ) -> Option<Result<ItemTextureSources, String>> {
        self.inner.item_textures(inputs)
    }

    fn depth_plane_image(
        &mut self,
        builder: &mut SceneBuilder,
        request: &DepthPlaneRequest,
    ) -> Option<u32> {
        self.inner.depth_plane_image(builder, request)
    }

    fn texture_image(
        &mut self,
        builder: &mut SceneBuilder,
        request: &TextureRequest,
    ) -> Option<u32> {
        use TextureUploadDeclineReason as R;
        if !self.bound {
            self.decline(request, R::NotBound);
            return None;
        }
        if self.inner.names_render_target(request) {
            return self.inner.texture_image(builder, request);
        }
        let layout = match plan_upload(&request.descriptor, self.cache.limits().max_texture_bytes) {
            Ok(layout) => layout,
            Err(decline) => {
                let decline = self.cache.note(decline);
                self.decline(request, R::Upload(decline));
                return None;
            }
        };
        if self
            .inner
            .overlaps_render_target(layout.location, layout.offset, layout.source_bytes)
        {
            self.decline(request, R::AliasesRenderTarget);
            return None;
        }
        let uploaded = match self.cache.upload_planned(
            &request.descriptor,
            &layout,
            self.memory,
            self.map,
            self.versions,
        ) {
            Ok(uploaded) => uploaded,
            Err(decline) => {
                self.decline(request, R::Upload(decline));
                return None;
            }
        };
        if let Some(&(_, image)) = self.added.iter().find(|(id, _)| *id == uploaded.id) {
            return Some(image);
        }
        let image = builder.add_image(uploaded.image.clone());
        self.added.push((uploaded.id, image));
        Some(image)
    }
}
