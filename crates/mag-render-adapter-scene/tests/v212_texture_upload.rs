//! The retail 2.12 Main targets wrapped with texture upload: render targets keep their import,
//! asset textures are uploaded from guest memory, and textures that alias a render target's
//! memory are refused. Every value is synthetic.
use mag_render_adapter_scene::v212_main_targets::{
    KIND_COLOUR, RETAIL_V212_SURFACE_TABLE, ResolveRefusal, ResolvedSurface, SurfaceKey,
    V212Surfaces, host_format,
};
use mag_render_adapter_scene::v212_main_window::V212Targets;
use mag_render_adapter_scene::v212_texture_upload::record_planes;
use mag_render_behavior::guest::SparseMemory;
use mag_render_behavior::producers::{ProjectionBlock, RendererObject, Tagged};
use mag_render_behavior::rsx_location::FixedAddressMap;
use mag_render_behavior::scene_plan::Selection;
use mag_render_behavior::surfaces::{DMA_LOCAL, DMA_MAIN, Location, SurfaceRecord, select};
use mag_render_behavior::texture_upload::swizzle;
use mag_render_behavior_glue::abi::SceneBuilder;
use mag_render_behavior_glue::main_packet::{MainTargets, TextureRequest};
use mag_render_behavior_glue::texture_upload::{
    RenderTargetAliases, TextureUploadCache, TextureUploadDeclineReason as R, UploadLimits,
    UploadedTextures,
};

const RENDERER: u32 = 0x0178_0000;
const W: u32 = 1280;
const H: u32 = 720;
const LOCAL: u32 = 0x4000_0000;

/// A `W`×`H` record with colour (format, offset, DMA) and depth (format, offset, DMA), no
/// anti-aliasing, pitches 4·W.
fn record(colour: (u32, u32, u32), depth: (u32, u32, u32)) -> SurfaceRecord {
    let mut words = [0u32; 21];
    words[1] = W << 16;
    words[2] = H << 16;
    words[3] = colour.0 | (depth.0 << 5);
    words[4] = 4 * W;
    words[8] = colour.1;
    words[12] = colour.2;
    words[16] = depth.1;
    words[17] = 4 * W;
    words[18] = depth.2;
    SurfaceRecord { words }
}

fn tagged<T>(address: u32, value: T) -> Tagged<T> {
    Tagged { address, value }
}

/// Main's target (role 1, index 0) is A8R8G8B8 with Z24S8 in local memory; position 3 is a float
/// target with Z16 in main memory.
fn renderer() -> RendererObject {
    let main = record((8, 0x0010_0000, DMA_LOCAL), (2, 0x0080_0000, DMA_LOCAL));
    let float = record((11, 0x0020_0000, DMA_MAIN), (1, 0x0090_0000, DMA_MAIN));
    let mut table = [main; 8];
    table[3] = float;
    let zero = SurfaceRecord { words: [0; 21] };
    RendererObject {
        address: RENDERER,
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
        surface_table: std::array::from_fn(|position| {
            tagged(
                RENDERER + RETAIL_V212_SURFACE_TABLE + 84 * position as u32,
                table[position],
            )
        }),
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

/// A host that has every allocation asked for, at the key's size, every plane cleared.
fn resolve(key: &SurfaceKey) -> Result<ResolvedSurface, ResolveRefusal> {
    let format = if key.kind == KIND_COLOUR {
        match key.format {
            8 => host_format::RGBA8,
            11 => host_format::RGBA16F,
            _ => return Err(ResolveRefusal::Unborrowable),
        }
    } else {
        host_format::D32S8
    };
    Ok(ResolvedSurface {
        surface: 1 + key.offset,
        format,
        width: key.width,
        height: key.height,
        cleared_planes: 7,
        reserved: 0,
        generation: 1,
    })
}

fn builder() -> SceneBuilder {
    SceneBuilder::new(mag_render_abi::Source {
        engine_update: 1,
        cohort: 2,
        publication: 3,
        pass_occurrence: 4,
    })
}

/// A 2-D, one-level descriptor with border colour: `format` at `offset` in `location`,
/// `width`×`height`, `pitch`.
fn descriptor(
    offset: u32,
    location: u32,
    format: u32,
    (width, height): (u32, u32),
    pitch: u32,
) -> [u32; 8] {
    [
        offset,
        location | 8 | (2 << 4) | (format << 8) | (1 << 16),
        0x0000_0301,
        0x8000_0000,
        0xaae4,
        0x0202_0000,
        (width << 16) | height,
        pitch,
    ]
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
fn record_planes_cover_colour_and_depth() {
    let r = renderer();
    let main = r.surface_table[0].value;
    assert_eq!(
        record_planes(&main),
        vec![
            (Location::Local, 0x0010_0000, u64::from(4 * W * H)),
            (Location::Local, 0x0080_0000, u64::from(4 * W * H)),
        ]
    );
    // A zero pitch never shrinks a plane: the float target's colour is 8 bytes a sample.
    let mut float = r.surface_table[3].value;
    float.words[4] = 0;
    assert_eq!(
        record_planes(&float)[0],
        (Location::Main, 0x0020_0000, u64::from(8 * W * H))
    );
    // No depth format, no depth plane; an unknown DMA context, no colour plane.
    let mut bare = main;
    bare.words[3] = 8;
    bare.words[12] = 0x1234;
    assert!(record_planes(&bare).is_empty());
}

#[test]
fn wrapped_targets_import_render_targets_and_upload_assets() {
    let mut memory = SparseMemory::new();
    let texels: Vec<u8> = (0..64u8).collect();
    memory.put(LOCAL + 0x0400_0000, &swizzle(&texels, 4, 4, 4).unwrap());
    memory.put(LOCAL + 0x0010_0000, &[0x77; 64]);
    let map = FixedAddressMap {
        local: Some((LOCAL, 0x0800_0000)),
        io_pages: Vec::new(),
    };
    let mut cache = TextureUploadCache::new(UploadLimits::default());
    let r = renderer();
    let main = select(&r, 0, 1).unwrap();
    let mut host = resolve;
    let mut b = builder();
    let mut targets = UploadedTextures::new(
        V212Surfaces::retail_v212(Some(&mut host)),
        &mut cache,
        &memory,
        &map,
    );

    // Not bound yet.
    let asset = request(0, descriptor(0x0400_0000, 1, 0x85, (4, 4), 0));
    assert_eq!(targets.texture_image(&mut b, &asset), None);
    assert_eq!(targets.declines()[0].reason, R::NotBound);
    assert!(!targets.inner().names_render_target(&asset));

    targets.bind(&mut b, &r, &main).unwrap();

    // Main's colour target: imported by its surface key, never uploaded.
    let target = request(1, descriptor(0x0010_0000, 1, 0x85, (W, H), 4 * W));
    assert!(targets.inner().names_render_target(&target));
    let imported = targets.texture_image(&mut b, &target).unwrap();
    assert!(b.images[imported as usize].subresources.is_empty());

    // An asset texture: uploaded, with its texels.
    let uploaded = targets.texture_image(&mut b, &asset).unwrap();
    let image = &b.images[uploaded as usize];
    assert_eq!((image.format, image.width), (1, 4));
    assert_eq!(&image.subresources[0].bytes[..4], &[1, 2, 3, 0]);

    // Textures over render-target memory that do not name one are refused: a small view into
    // Main's colour plane, one into its depth plane, and one into the float target in main
    // memory.
    for (unit, d) in [
        (2, descriptor(0x0010_0000, 1, 0x85, (4, 4), 0)),
        (3, descriptor(0x00B0_0000, 1, 0x85, (4, 4), 0)),
        (4, descriptor(0x0020_0000, 2, 0x81, (4, 4), 0)),
    ] {
        let alias = request(unit, d);
        assert!(!targets.inner().names_render_target(&alias), "unit {unit}");
        assert_eq!(targets.texture_image(&mut b, &alias), None);
        assert_eq!(
            targets.declines().last().unwrap().reason,
            R::AliasesRenderTarget
        );
    }
    // The same offset in the other location is not an alias (here it is simply unreadable).
    let elsewhere = request(5, descriptor(0x0010_0000, 2, 0x81, (4, 4), 0));
    assert_eq!(targets.texture_image(&mut b, &elsewhere), None);
    assert!(matches!(
        targets.declines().last().unwrap().reason,
        R::Upload(_)
    ));
    // Just past the end of Main's colour plane: not an alias.
    let after = u64::from(0x0010_0000 + 4 * W * H);
    assert!(
        !targets
            .inner()
            .overlaps_render_target(Location::Local, after as u32, 64)
    );
    assert!(
        targets
            .inner()
            .overlaps_render_target(Location::Local, after as u32 - 1, 64)
    );

    // The window's imports are the wrapped targets' only: the uploaded image is owned.
    let imports = targets.imports(&b).unwrap();
    assert!(imports.iter().all(|(import, _)| import.image != uploaded));
    assert!(imports.iter().any(|(import, _)| import.image == imported));
}
