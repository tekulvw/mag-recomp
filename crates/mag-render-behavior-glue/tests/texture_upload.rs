//! The texture upload cache and the upload wrapper over stand-in targets: cache hits and misses,
//! versions, bounds, revocation, render-target delegation and every wrapper decline. Every input
//! is synthetic.

use mag_render_abi::Source;
use mag_render_behavior::effects::SurfaceBinding;
use mag_render_behavior::guest::SparseMemory;
use mag_render_behavior::producers::{ProjectionBlock, RendererObject, Tagged};
use mag_render_behavior::rsx_location::FixedAddressMap;
use mag_render_behavior::scene_plan::Selection;
use mag_render_behavior::surfaces::{Location, SelectedSurface, SurfaceRecord};
use mag_render_behavior::texture_upload::{UploadDecline, swizzle};
use mag_render_behavior_glue::abi::{DIMENSION_CUBE, OwnedImage, SceneBuilder};
use mag_render_behavior_glue::main_packet::{MainTargets, TextureRequest};
use mag_render_behavior_glue::texture_upload::{
    RenderTargetAliases, SourceVersion, SourceVersions, TextureUploadCache,
    TextureUploadDeclineReason as R, UploadLimits, UploadedTextures,
};
use std::cell::Cell;

const LOCAL: u32 = 0x4000_0000;
const SOURCE: Source = Source {
    engine_update: 1,
    cohort: 2,
    publication: 3,
    pass_occurrence: 4,
};

fn map() -> FixedAddressMap {
    FixedAddressMap {
        local: Some((LOCAL, 0x0100_0000)),
        io_pages: vec![(0, 0x3000_0000)],
    }
}

/// An A8R8G8B8 (or `format`) 2-D descriptor in local memory with border colour.
fn descriptor(offset: u32, format: u32, levels: u32, cube: bool, size: u32) -> [u32; 8] {
    let word = 1 | if cube { 4 } else { 0 } | 8 | (2 << 4) | (format << 8) | (levels << 16);
    [
        offset,
        word,
        0x0000_0301,
        0x8000_0000,
        0xaae4,
        0x0202_0000,
        (size << 16) | size,
        0,
    ]
}

fn texels(count: usize, seed: u8) -> Vec<u8> {
    (0..count * 4)
        .map(|i| (i as u8).wrapping_mul(13) ^ seed)
        .collect()
}

/// Memory with a 4×4 A8R8G8B8 image at local offset 0x100 and another at 0x200.
fn memory() -> SparseMemory {
    let mut memory = SparseMemory::new();
    memory.put(LOCAL + 0x100, &swizzle(&texels(16, 1), 4, 4, 4).unwrap());
    memory.put(LOCAL + 0x200, &swizzle(&texels(16, 2), 4, 4, 4).unwrap());
    memory
}

#[test]
fn content_hits_skip_the_decode() {
    let mut cache = TextureUploadCache::new(UploadLimits::default());
    let memory = memory();
    let d = descriptor(0x100, 0x85, 1, false, 4);
    let first = cache.upload(&d, &memory, &map(), None).unwrap();
    let again = cache.upload(&d, &memory, &map(), None).unwrap();
    assert_eq!(first.id, again.id);
    assert!(std::sync::Arc::ptr_eq(&first, &again));
    let stats = cache.stats();
    assert_eq!((stats.decodes, stats.content_hits), (1, 1));
    // Without a write watch every lookup reads a snapshot, and is counted.
    assert_eq!(stats.snapshot_reads, 2);
    assert_eq!(stats.entries, 1);
    assert_eq!(stats.resident_bytes, 64 + 64);
    // The image: RGBA8, 4×4, one level, unkeyed.
    let image = &first.image;
    assert_eq!(
        (image.format, image.width, image.mip_count, image.key),
        (1, 4, 1, 0)
    );
    assert_eq!(image.subresources[0].row_bytes, 16);

    // Sampling words do not change the identity; storage words do.
    let mut sampled = d;
    sampled[5] = 0x0101_0000;
    assert_eq!(
        cache.upload(&sampled, &memory, &map(), None).unwrap().id,
        first.id
    );
    let other = descriptor(0x200, 0x85, 1, false, 4);
    assert_ne!(
        cache.upload(&other, &memory, &map(), None).unwrap().id,
        first.id
    );
    assert_eq!(cache.stats().decodes, 2);
}

#[test]
fn changed_bytes_miss() {
    let mut cache = TextureUploadCache::new(UploadLimits::default());
    let mut memory = memory();
    let d = descriptor(0x100, 0x85, 1, false, 4);
    let first = cache.upload(&d, &memory, &map(), None).unwrap();
    // One byte changes: same storage words, same address, a new image.
    memory.put(LOCAL + 0x13f, &[0xab]);
    let second = cache.upload(&d, &memory, &map(), None).unwrap();
    assert_ne!(first.id, second.id);
    assert_ne!(first.image, second.image);
    assert_eq!(cache.stats().decodes, 2);
    // Both contents stay cached, each found by its own bytes.
    // The original byte (texel 15 is last in Morton order too).
    memory.put(LOCAL + 0x13f, &[texels(16, 1)[63]]);
    assert_eq!(
        cache.upload(&d, &memory, &map(), None).unwrap().id,
        first.id
    );
}

/// A write watch stand-in: one allocation whose version the test sets.
struct Watch {
    version: Cell<Option<u64>>,
    asked: Cell<u32>,
}

impl SourceVersions for Watch {
    fn version(&self, location: Location, offset: u32, length: u64) -> Option<SourceVersion> {
        assert_eq!((location, offset, length), (Location::Local, 0x100, 64));
        self.asked.set(self.asked.get() + 1);
        self.version.get().map(|version| SourceVersion {
            allocation: 7,
            version,
        })
    }
}

#[test]
fn versions_answer_without_reads() {
    let mut cache = TextureUploadCache::new(UploadLimits::default());
    let mut memory = memory();
    let d = descriptor(0x100, 0x85, 1, false, 4);
    let watch = Watch {
        version: Cell::new(Some(1)),
        asked: Cell::new(0),
    };
    let first = cache.upload(&d, &memory, &map(), Some(&watch)).unwrap();
    assert_eq!(cache.stats().version_reads, 1);
    // The watch vouches for version 1: no read at all, even if memory now reads differently
    // (the watch is the proof, not the bytes).
    let empty = SparseMemory::new();
    assert_eq!(
        cache.upload(&d, &empty, &map(), Some(&watch)).unwrap().id,
        first.id
    );
    assert_eq!(cache.stats().version_hits, 1);
    // A new version reads again; equal bytes are a content hit and remember the version.
    watch.version.set(Some(2));
    assert_eq!(
        cache.upload(&d, &memory, &map(), Some(&watch)).unwrap().id,
        first.id
    );
    let stats = cache.stats();
    assert_eq!(
        (stats.version_reads, stats.content_hits, stats.decodes),
        (2, 1, 1)
    );
    assert_eq!(
        cache.upload(&d, &empty, &map(), Some(&watch)).unwrap().id,
        first.id
    );
    assert_eq!(cache.stats().version_hits, 2);
    // Version 3 with new bytes decodes.
    watch.version.set(Some(3));
    memory.put(LOCAL + 0x100, &[0x55]);
    assert_ne!(
        cache.upload(&d, &memory, &map(), Some(&watch)).unwrap().id,
        first.id
    );
    // The watch cannot vouch: a counted snapshot read.
    watch.version.set(None);
    cache.upload(&d, &memory, &map(), Some(&watch)).unwrap();
    let stats = cache.stats();
    assert_eq!((stats.snapshot_reads, stats.decodes), (1, 2));
    assert_eq!(watch.asked.get(), 6);
}

#[test]
fn bounds_evict_the_least_recently_used() {
    let memory = memory();
    let a = descriptor(0x100, 0x85, 1, false, 4);
    let b = descriptor(0x200, 0x85, 1, false, 4);
    let mut cache = TextureUploadCache::new(UploadLimits {
        max_entries: 1,
        ..UploadLimits::default()
    });
    let first = cache.upload(&a, &memory, &map(), None).unwrap();
    cache.upload(&b, &memory, &map(), None).unwrap();
    let stats = cache.stats();
    assert_eq!((stats.entries, stats.evictions), (1, 1));
    // `a` was evicted: decoded again, under a new identity. The image handed out earlier stays
    // valid for its holder.
    let again = cache.upload(&a, &memory, &map(), None).unwrap();
    assert_ne!(again.id, first.id);
    assert_eq!(again.image, first.image);
    assert_eq!(cache.stats().decodes, 3);

    // A byte bound: two entries of 128 bytes fit in 256, a third evicts the oldest.
    let mut cache = TextureUploadCache::new(UploadLimits {
        max_bytes: 256,
        ..UploadLimits::default()
    });
    let mut memory = memory;
    memory.put(LOCAL + 0x300, &texels(16, 3));
    let c = descriptor(0x300, 0x85, 1, false, 4);
    cache.upload(&a, &memory, &map(), None).unwrap();
    cache.upload(&b, &memory, &map(), None).unwrap();
    cache.upload(&a, &memory, &map(), None).unwrap(); // `a` is now the most recent
    cache.upload(&c, &memory, &map(), None).unwrap();
    assert_eq!(cache.stats().evictions, 1);
    assert_eq!(cache.stats().resident_bytes, 256);
    let decodes = cache.stats().decodes;
    cache.upload(&a, &memory, &map(), None).unwrap();
    assert_eq!(cache.stats().decodes, decodes, "a stayed");
    cache.upload(&b, &memory, &map(), None).unwrap();
    assert_eq!(cache.stats().decodes, decodes + 1, "b was evicted");

    // An image larger than the whole bound is returned but not kept.
    let mut cache = TextureUploadCache::new(UploadLimits {
        max_bytes: 100,
        ..UploadLimits::default()
    });
    cache.upload(&a, &memory, &map(), None).unwrap();
    let stats = cache.stats();
    assert_eq!((stats.uncached, stats.entries), (1, 0));
}

#[test]
fn revocation_drops_every_entry() {
    let memory = memory();
    let mut cache = TextureUploadCache::new(UploadLimits::default());
    let d = descriptor(0x100, 0x85, 1, false, 4);
    let held = cache.upload(&d, &memory, &map(), None).unwrap();
    cache.revoke_all();
    let stats = cache.stats();
    assert_eq!(
        (stats.entries, stats.resident_bytes, stats.revocations),
        (0, 0, 1)
    );
    assert_eq!(held.image.width, 4);
    assert_ne!(cache.upload(&d, &memory, &map(), None).unwrap().id, held.id);
}

#[test]
fn native_keys_are_opt_in_and_unique() {
    let memory = memory();
    let mut cache = TextureUploadCache::new(UploadLimits::default()).with_native_keys();
    let a = cache
        .upload(&descriptor(0x100, 0x85, 1, false, 4), &memory, &map(), None)
        .unwrap();
    let b = cache
        .upload(&descriptor(0x200, 0x85, 1, false, 4), &memory, &map(), None)
        .unwrap();
    assert_ne!(a.image.key, 0);
    assert_ne!(a.image.key, b.image.key);
}

#[test]
fn cache_declines_are_counted() {
    let memory = memory();
    let mut cache = TextureUploadCache::new(UploadLimits {
        max_texture_bytes: 32,
        ..UploadLimits::default()
    });
    let too_big = descriptor(0x100, 0x85, 1, false, 4);
    assert_eq!(
        cache.upload(&too_big, &memory, &map(), None).unwrap_err(),
        UploadDecline::Budget {
            bytes: 64,
            limit: 32
        }
    );
    let unreadable = descriptor(0x800, 0x81, 1, false, 4);
    assert!(matches!(
        cache.upload(&unreadable, &memory, &map(), None),
        Err(UploadDecline::Unreadable(_))
    ));
    let declines = cache.stats().declines;
    assert_eq!(declines.get("budget"), Some(&1));
    assert_eq!(declines.get("unreadable"), Some(&1));
}

// --- The wrapper ------------------------------------------------------------------------------

fn tagged<T>(address: u32, value: T) -> Tagged<T> {
    Tagged { address, value }
}

fn renderer() -> RendererObject {
    let zero = SurfaceRecord { words: [0; 21] };
    RendererObject {
        address: 0x0100_0000,
        depth_distance_a: tagged(0, 0),
        depth_distance_b: tagged(0, 0),
        fog_block: tagged(0, [0; 16]),
        projection: ProjectionBlock {
            address: 0,
            scale: 0,
            far: 0,
            slope: 0,
            matrix: [0; 16],
            aspect: 0,
        },
        downsample_record: tagged(0, zero),
        surface_table: std::array::from_fn(|_| tagged(0, zero)),
        current_index: 0,
        surface_descriptors: std::array::from_fn(|_| tagged(0, [0; 8])),
        lighting_source_bank_zero: tagged(0, [0; 8]),
        lighting_source_no_bank_zero: tagged(0, [0; 8]),
        surface_branch: 1,
        explicit_width: 0,
        explicit_height: 0,
        selection_controls: [0; 3],
        fog_controls: 0,
        srgb: 0,
        stencil_branch: 1,
        aa_enable: 1,
    }
}

fn main_surface() -> SelectedSurface {
    SelectedSurface {
        index: 0,
        role: 1,
        address: 0x2000,
        record: SurfaceRecord { words: [0; 21] },
    }
}

/// Stand-in targets: one render target at local offset 0x1000..0x2000, imported for a descriptor
/// at exactly that offset.
#[derive(Default)]
struct Targets {
    imports: u32,
}

impl MainTargets for Targets {
    fn bind(
        &mut self,
        builder: &mut SceneBuilder,
        _renderer: &RendererObject,
        _main: &SelectedSurface,
    ) -> Result<Vec<SurfaceBinding>, String> {
        builder.output_image = builder.add_image(OwnedImage::attachment(1, 64, 64));
        Ok(Vec::new())
    }

    fn texture_image(
        &mut self,
        builder: &mut SceneBuilder,
        _request: &TextureRequest,
    ) -> Option<u32> {
        self.imports += 1;
        Some(builder.add_image(OwnedImage::attachment(1, 32, 32)))
    }
}

impl RenderTargetAliases for Targets {
    fn names_render_target(&self, request: &TextureRequest) -> bool {
        request.descriptor[0] == 0x1000
    }

    fn overlaps_render_target(&self, location: Location, offset: u32, length: u64) -> bool {
        location == Location::Local
            && u64::from(offset) < 0x2000
            && u64::from(offset) + length > 0x1000
    }
}

fn request(unit: u32, descriptor: [u32; 8]) -> TextureRequest {
    TextureRequest {
        unit,
        selection: Selection::ResidentObject,
        address: 0x0300_0000 + 0x20 * unit,
        descriptor,
    }
}

#[test]
fn wrapper_uploads_assets_and_delegates_render_targets() {
    let memory = memory();
    let address_map = map();
    let mut cache = TextureUploadCache::new(UploadLimits::default());
    let mut builder = SceneBuilder::new(SOURCE);
    {
        let mut targets =
            UploadedTextures::new(Targets::default(), &mut cache, &memory, &address_map);
        // Before binding nothing is answered.
        let asset = request(0, descriptor(0x100, 0x85, 1, false, 4));
        assert_eq!(targets.texture_image(&mut builder, &asset), None);
        assert_eq!(targets.declines()[0].reason, R::NotBound);

        targets
            .bind(&mut builder, &renderer(), &main_surface())
            .unwrap();
        let image = targets.texture_image(&mut builder, &asset).unwrap();
        assert_eq!(builder.images[image as usize].subresources.len(), 1);
        // The same content again (another unit, other sampling words): the same packet image.
        let mut again = request(3, asset.descriptor);
        again.descriptor[5] = 0x0101_0000;
        assert_eq!(targets.texture_image(&mut builder, &again), Some(image));
        assert_eq!(targets.uploaded().len(), 1);

        // A render target goes to the wrapped targets.
        let target = request(1, descriptor(0x1000, 0x85, 1, false, 4));
        let imported = targets.texture_image(&mut builder, &target).unwrap();
        assert!(builder.images[imported as usize].subresources.is_empty());
        assert_eq!(targets.inner().imports, 1);

        // A span that overlaps the render target is refused, not uploaded.
        let alias = request(2, descriptor(0x0fe0, 0x85, 1, false, 4));
        assert_eq!(targets.texture_image(&mut builder, &alias), None);
        assert_eq!(
            targets.declines().last().unwrap().reason,
            R::AliasesRenderTarget
        );
        assert_eq!(targets.inner().imports, 1);

        // Decoder declines are named.
        let depth = request(4, descriptor(0x100, 0x90, 1, false, 4));
        assert_eq!(targets.texture_image(&mut builder, &depth), None);
        assert_eq!(
            targets.declines().last().unwrap().reason,
            R::Upload(UploadDecline::DepthFormat(0x90))
        );
        let unreadable = request(5, descriptor(0x0080_0000, 0x85, 1, false, 4));
        assert_eq!(targets.texture_image(&mut builder, &unreadable), None);
        assert!(matches!(
            targets.declines().last().unwrap().reason,
            R::Upload(UploadDecline::Unreadable(_))
        ));
        assert_eq!(targets.declines().len(), 4);
        assert_eq!(targets.declines()[2].address, 0x0300_0080);
    }
    // A second window over the same cache: no decode.
    let mut builder = SceneBuilder::new(SOURCE);
    let mut targets = UploadedTextures::new(Targets::default(), &mut cache, &memory, &address_map);
    targets
        .bind(&mut builder, &renderer(), &main_surface())
        .unwrap();
    let asset = request(0, descriptor(0x100, 0x85, 1, false, 4));
    assert!(targets.texture_image(&mut builder, &asset).is_some());
    drop(targets);
    let stats = cache.stats();
    assert_eq!((stats.decodes, stats.content_hits), (1, 2));
    assert_eq!(stats.declines.get("depth-format"), Some(&1));
}

#[test]
fn cube_and_mip_images_have_packet_shapes() {
    let mut memory = SparseMemory::new();
    // A swizzled A8R8G8B8 cube 4×4 with 3 levels: a 724-byte span.
    memory.put(LOCAL, &vec![0x11; 724]);
    let mut cache = TextureUploadCache::new(UploadLimits::default());
    let cube = cache
        .upload(&descriptor(0, 0x85, 3, true, 4), &memory, &map(), None)
        .unwrap();
    let image = &cube.image;
    assert_eq!(
        (
            image.dimension,
            image.layers,
            image.mip_count,
            image.subresources.len()
        ),
        (DIMENSION_CUBE, 6, 3, 18)
    );
    let shapes: Vec<(u32, u32, u32, u32, usize)> = image.subresources[..3]
        .iter()
        .map(|s| (s.layer, s.mip, s.width, s.row_bytes, s.bytes.len()))
        .collect();
    assert_eq!(
        shapes,
        vec![(0, 0, 4, 16, 64), (0, 1, 2, 8, 16), (0, 2, 1, 4, 4)]
    );
}
