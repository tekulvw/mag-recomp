//! The retail 2.12 Main targets over a generated surface table and a stand-in host resolver:
//! the surface keys, Main's binding, the other records, render-target textures, the imports and
//! every refusal. Every value is synthetic.
use mag_render_abi::packet::{ImageView, StencilAttachment, Viewport};
use mag_render_adapter_scene::v212_main_targets::{
    KIND_COLOUR, KIND_DEPTH, LOCATION_LOCAL, LOCATION_MAIN, RETAIL_V212_SURFACE_TABLE,
    ResolveRefusal, ResolvedSurface, SurfaceDeclineReason as R, SurfaceKey, SurfaceResolver,
    V212Surfaces, colour_key, colour_packet_format, depth_key, host_format,
};
use mag_render_adapter_scene::v212_main_window::{
    PLANE_COLOUR, PLANE_DEPTH, PLANE_STENCIL, V212Targets, check_imports,
};
use mag_render_behavior::effects::{LoadOp, consistent_binding};
use mag_render_behavior::producers::{ProjectionBlock, RendererObject, Tagged};
use mag_render_behavior::scene_plan::Selection;
use mag_render_behavior::surfaces::{
    DMA_LOCAL, DMA_MAIN, DepthPlaneKind, DepthSource, Location, SurfaceRecord, select,
};
use mag_render_behavior_glue::abi::{DIMENSION_2D, OwnedPassRecord, SceneBuilder};
use mag_render_behavior_glue::main_packet::{DepthPlaneRequest, MainTargets, TextureRequest};
use mag_render_behavior_glue::packet::{LOAD_CLEAR, LOAD_LOAD};
use std::collections::BTreeMap;

const RENDERER: u32 = 0x0178_0000;
const W: u32 = 1280;
const H: u32 = 720;
/// The runtime's depth allocations cover its canvas, which is larger than these records.
const CANVAS: (u32, u32) = (1920, 1080);

/// A record with the given colour (format, offset, DMA), depth (format, offset, DMA) and
/// anti-aliasing mode, `W`×`H`, pitches 4·W·grid_x.
fn record(colour: (u32, u32, u32), depth: (u32, u32, u32), aa: u32) -> SurfaceRecord {
    let gx = if (3..=5).contains(&aa) { 2 } else { 1 };
    let mut words = [0u32; 21];
    words[1] = W << 16;
    words[2] = H << 16;
    words[3] = colour.0 | (depth.0 << 5) | (aa << 12);
    words[4] = 4 * W * gx;
    words[8] = colour.1;
    words[12] = colour.2;
    words[16] = depth.1;
    words[17] = 4 * W * gx;
    words[18] = depth.2;
    SurfaceRecord { words }
}

fn tagged<T>(address: u32, value: T) -> Tagged<T> {
    Tagged { address, value }
}

/// The surface table: Main's target (role 1, index 0) is A8R8G8B8 with Z24S8; role 1 index 1
/// is a float target with Z16 in main memory; role 0 index 0 has a depth plane the host does
/// not have; the rest repeat Main's record.
fn renderer() -> RendererObject {
    let main = record((8, 0x0010_0000, DMA_LOCAL), (2, 0x0080_0000, DMA_LOCAL), 0);
    let float = record((11, 0x0020_0000, DMA_MAIN), (1, 0x0090_0000, DMA_MAIN), 0);
    let orphan = record((8, 0x0030_0000, DMA_LOCAL), (2, 0x00A0_0000, DMA_LOCAL), 0);
    let mut table = [main; 8];
    table[0] = orphan;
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
        // Bank zero enabled, no role forcing: `select(i, r)` keeps its role.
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

/// A stand-in host: allocations by (kind, location, offset, pitch, format); colour planes match
/// only their exact size and grid, depth planes are found when the key's size fits inside the
/// allocation (as the runtime's canvas-covering depth allocations are).
/// (kind, location, offset, pitch, format) of an allocation.
type Identity = (u32, u32, u32, u32, u32);

struct Host {
    allocations: BTreeMap<Identity, (u32, ResolvedSurface)>,
    refusals: BTreeMap<u32, ResolveRefusal>,
    calls: Vec<SurfaceKey>,
    next: u32,
}

impl Host {
    fn new() -> Self {
        Self {
            allocations: BTreeMap::new(),
            refusals: BTreeMap::new(),
            calls: Vec::new(),
            next: 1,
        }
    }

    fn add(&mut self, key: SurfaceKey, format: u32, size: (u32, u32), cleared: u32) -> u32 {
        let handle = self.next;
        self.next += 1;
        let identity = (key.kind, key.location, key.offset, key.pitch, key.format);
        let resolved = ResolvedSurface {
            surface: handle,
            format,
            width: size.0,
            height: size.1,
            cleared_planes: cleared,
            reserved: 0,
            generation: 1000 + u64::from(handle),
        };
        self.allocations.insert(identity, (key.aa_grid, resolved));
        handle
    }

    /// The table's allocations: Main's colour and Z24S8 depth (D32S8 on the host), the float
    /// target and its Z16 depth (D32F), and the orphan's colour only.
    fn game() -> Self {
        let r = renderer();
        let mut host = Self::new();
        let table = |position: usize| {
            (
                r.surface_table[position].value,
                r.surface_table[position].address,
            )
        };
        let (main, at) = table(2);
        host.add(
            colour_key(&main, at).unwrap(),
            host_format::RGBA8,
            (W, H),
            PLANE_COLOUR,
        );
        host.add(
            depth_key(&main, at).unwrap().unwrap(),
            host_format::D32S8,
            CANVAS,
            PLANE_DEPTH | PLANE_STENCIL,
        );
        let (float, at) = table(3);
        host.add(
            colour_key(&float, at).unwrap(),
            host_format::RGBA16F,
            (W, H),
            PLANE_COLOUR,
        );
        host.add(
            depth_key(&float, at).unwrap().unwrap(),
            host_format::D32F,
            CANVAS,
            0,
        );
        let (orphan, at) = table(0);
        host.add(
            colour_key(&orphan, at).unwrap(),
            host_format::RGBA8,
            (W, H),
            PLANE_COLOUR,
        );
        host
    }
}

impl SurfaceResolver for Host {
    fn resolve(&mut self, key: &SurfaceKey) -> Result<ResolvedSurface, ResolveRefusal> {
        self.calls.push(*key);
        if let Some(refusal) = self.refusals.get(&key.offset) {
            return Err(*refusal);
        }
        let identity = (key.kind, key.location, key.offset, key.pitch, key.format);
        let (grid, resolved) = *self
            .allocations
            .get(&identity)
            .ok_or(ResolveRefusal::Absent)?;
        let found = if key.kind == KIND_COLOUR {
            grid == key.aa_grid && (resolved.width, resolved.height) == (key.width, key.height)
        } else {
            resolved.width >= key.width && resolved.height >= key.height
        };
        if found {
            Ok(resolved)
        } else {
            Err(ResolveRefusal::Absent)
        }
    }
}

fn builder() -> SceneBuilder {
    SceneBuilder::new(mag_render_abi::Source {
        engine_update: 1,
        cohort: 2,
        publication: 3,
        pass_occurrence: 4,
    })
}

fn bind(
    host: &mut Host,
) -> (
    SceneBuilder,
    Result<Vec<mag_render_behavior::effects::SurfaceBinding>, String>,
    Vec<R>,
) {
    let r = renderer();
    let main = select(&r, 0, 1).unwrap();
    let mut b = builder();
    let mut targets = V212Surfaces::retail_v212(Some(host));
    let bound = targets.bind(&mut b, &r, &main);
    let reasons = targets.declines().iter().map(|d| d.reason).collect();
    (b, bound, reasons)
}

#[test]
fn surface_keys_are_the_runtime_allocation_identity() {
    let aa = record((8, 0x7C_0000, DMA_LOCAL), (2, 0x40_0000, DMA_MAIN), 3);
    let colour = colour_key(&aa, 0x10).unwrap();
    assert_eq!(
        colour,
        SurfaceKey {
            kind: KIND_COLOUR,
            location: LOCATION_LOCAL,
            offset: 0x7C_0000,
            pitch: 4 * W * 2,
            format: 8,
            width: 2 * W,
            height: H,
            aa_grid: 0x102,
        }
    );
    let depth = depth_key(&aa, 0x10).unwrap().unwrap();
    assert_eq!(
        (
            depth.kind,
            depth.location,
            depth.format,
            depth.width,
            depth.aa_grid
        ),
        (KIND_DEPTH, LOCATION_MAIN, 2, 2 * W, 0)
    );
    let quad = record((12, 0, DMA_LOCAL), (0, 0, 0), 4);
    assert_eq!(colour_key(&quad, 0).unwrap().aa_grid, 0x202);
    assert_eq!(depth_key(&quad, 0), Ok(None));
    assert_ne!(colour.source_key(), depth.source_key());
    assert_ne!(colour.source_key(), 0);
    assert_eq!(
        [8, 11, 12, 13, 5].map(colour_packet_format),
        [Some(1), Some(11), Some(12), Some(13), None]
    );

    // Records a key cannot be formed from.
    let reason = |mut r: SurfaceRecord, word: usize, value: u32| {
        r.words[word] = value;
        let colour = colour_key(&r, 0).err().map(|d| d.reason);
        let depth = depth_key(&r, 0).err().map(|d| d.reason);
        (colour, depth)
    };
    let base = record((8, 0, DMA_LOCAL), (2, 0, DMA_LOCAL), 0);
    assert_eq!(
        reason(base, 1, (W << 16) | 4),
        (Some(R::Origin), Some(R::Origin))
    );
    assert_eq!(
        reason(base, 2, (H << 16) | 1),
        (Some(R::Origin), Some(R::Origin))
    );
    assert_eq!(reason(base, 3, 5 | (2 << 5)), (Some(R::ColourFormat), None));
    assert_eq!(reason(base, 3, 8 | (3 << 5)), (None, Some(R::DepthFormat)));
    assert_eq!(
        reason(base, 3, 8 | (2 << 5) | (2 << 12)),
        (Some(R::AntiAliasing), Some(R::AntiAliasing))
    );
    assert_eq!(reason(base, 12, 0xFEED_0002), (Some(R::Location), None));
    assert_eq!(reason(base, 18, 0xFEED_0002), (None, Some(R::Location)));
    assert_eq!(reason(base, 1, 0), (Some(R::Size), Some(R::Size)));
}

#[test]
fn main_binds_its_real_colour_and_depth_and_the_other_records_bind_when_they_resolve() {
    let mut host = Host::game();
    let (b, bound, reasons) = bind(&mut host);
    let bindings = bound.unwrap();
    let r = renderer();
    let main = select(&r, 0, 1).unwrap();
    assert_eq!(main.address, RENDERER + 0x2C10 + 0xA8);

    // Main first, then the float target; the orphan's depth plane does not resolve, so it is
    // left unbound, by name. Records repeating Main's contents bind to Main's images.
    assert_eq!(bindings[0].address, main.address);
    assert_eq!(reasons, vec![R::Absent]);
    // The host is asked once per distinct key: Main's, the orphan's and the float target's
    // two planes each.
    assert_eq!(host.calls.len(), 6);
    assert!(
        bindings
            .iter()
            .all(|b| b.address != r.surface_table[0].address)
    );
    assert_eq!(bindings.len(), 7);
    let binding = consistent_binding(&bindings, &main).unwrap();
    assert_eq!(binding.physical, (W, H));
    assert_eq!(
        (binding.colour_format, binding.depth_format),
        (host_format::RGBA8, host_format::D32S8)
    );
    let colour = binding.colour.unwrap();
    let depth = binding.depth.unwrap();
    assert_eq!(binding.stencil.unwrap().image, depth.image);
    assert!(binding.depth_initialised && binding.stencil_initialised);
    assert!([colour.load, depth.load].iter().all(|&l| l == LoadOp::Load));
    assert_eq!(b.output_image, colour.image);
    assert_eq!(
        (
            b.images[colour.image as usize].width,
            b.images[colour.image as usize].format
        ),
        (W, 1)
    );
    // The depth image is the allocation's own size, larger than the record.
    assert_eq!(
        (
            b.images[depth.image as usize].width,
            b.images[depth.image as usize].height
        ),
        CANVAS
    );
    // Z16 on the host's D32F: depth without stencil, not yet cleared.
    let float = bindings
        .iter()
        .find(|b| b.address == r.surface_table[3].address)
        .unwrap();
    assert_eq!(
        (float.colour_format, float.depth_format),
        (11, host_format::D32F)
    );
    assert!(float.stencil.is_none() && !float.depth_initialised);
    // One packet image per distinct key: Main's two, the float target's two and the orphan's
    // colour, which was resolved but not added.
    assert_eq!(b.images.len(), 4);
    for (n, other) in bindings.iter().enumerate().skip(1) {
        if other.address != r.surface_table[3].address {
            assert_eq!(
                (other.colour, other.depth),
                (bindings[0].colour, bindings[0].depth),
                "{n}"
            );
        }
    }
}

#[test]
fn main_declines_where_its_surface_is_unknown_or_unborrowable() {
    let r = renderer();
    let main = select(&r, 0, 1).unwrap();
    let (colour, depth) = (
        colour_key(&main.record, main.address).unwrap(),
        depth_key(&main.record, main.address).unwrap().unwrap(),
    );
    let declined = |host: &mut Host| {
        let (b, bound, reasons) = bind(host);
        assert!(bound.is_err());
        assert!(b.images.is_empty(), "nothing is added for a declined Main");
        reasons[0]
    };
    for (refusal, reason) in [
        (ResolveRefusal::Invalid, R::InvalidKey),
        (ResolveRefusal::Absent, R::Absent),
        (ResolveRefusal::Unborrowable, R::Unborrowable),
        (ResolveRefusal::Busy, R::Busy),
        (ResolveRefusal::Changed, R::Changed),
        (ResolveRefusal::Failed, R::Failed),
    ] {
        let mut host = Host::game();
        host.refusals.insert(colour.offset, refusal);
        assert_eq!(declined(&mut host), reason);
        let mut host = Host::game();
        host.refusals.insert(depth.offset, refusal);
        assert_eq!(declined(&mut host), reason);
    }
    // The host keeps the colour plane in another format, or at another size.
    let mut host = Host::game();
    host.add(colour, 3, (W, H), PLANE_COLOUR);
    assert_eq!(declined(&mut host), R::FormatMismatch);
    let mut host = Host::game();
    host.add(
        SurfaceKey {
            aa_grid: 0x101,
            ..colour
        },
        1,
        (W, H + 1),
        PLANE_COLOUR,
    );
    assert_eq!(declined(&mut host), R::Absent);
    // A Z24S8 record on a host depth image without stencil, or in a colour format.
    let mut host = Host::game();
    host.add(depth, host_format::D32F, CANVAS, PLANE_DEPTH);
    assert_eq!(declined(&mut host), R::NoStencil);
    let mut host = Host::game();
    host.add(depth, host_format::RGBA8, CANVAS, PLANE_DEPTH);
    assert_eq!(declined(&mut host), R::FormatMismatch);
    // A resolver reporting no surface or no generation is not believed.
    let mut host = Host::game();
    host.add(colour, 1, (W, H), PLANE_COLOUR);
    host.allocations
        .values_mut()
        .for_each(|(_, resolved)| resolved.generation = 0);
    assert_eq!(declined(&mut host), R::Failed);
}

#[test]
fn a_resolver_returning_a_smaller_or_other_sized_allocation_declines() {
    let r = renderer();
    let main = select(&r, 0, 1).unwrap();
    let mut wrong = |key: &SurfaceKey| -> Result<ResolvedSurface, ResolveRefusal> {
        Ok(ResolvedSurface {
            surface: 9,
            format: if key.kind == KIND_COLOUR {
                1
            } else {
                host_format::D24S8
            },
            width: key.width - u32::from(key.kind == KIND_DEPTH),
            height: key.height,
            cleared_planes: 7,
            reserved: 0,
            generation: 5,
        })
    };
    let mut targets = V212Surfaces::retail_v212(Some(&mut wrong));
    assert!(targets.bind(&mut builder(), &r, &main).is_err());
    assert_eq!(targets.declines()[0].reason, R::SizeMismatch);
    let mut wider = |key: &SurfaceKey| -> Result<ResolvedSurface, ResolveRefusal> {
        Ok(ResolvedSurface {
            surface: 9,
            format: 1,
            width: key.width + 1,
            height: key.height,
            cleared_planes: 7,
            reserved: 0,
            generation: 5,
        })
    };
    let mut targets = V212Surfaces::retail_v212(Some(&mut wider));
    assert!(targets.bind(&mut builder(), &r, &main).is_err());
    assert_eq!(targets.declines()[0].reason, R::SizeMismatch);
}

#[test]
fn the_surface_table_must_be_where_the_target_puts_it() {
    let r = renderer();
    let main = select(&r, 0, 1).unwrap();
    let check = |targets: &mut V212Surfaces<'_>, r: &RendererObject| {
        assert!(targets.bind(&mut builder(), r, &main).is_err());
        targets.declines()[0].reason
    };
    let mut host = Host::game();
    assert_eq!(
        check(&mut V212Surfaces::new(Some(&mut host), None), &r),
        R::TableLocation
    );
    let mut host = Host::game();
    assert_eq!(
        check(&mut V212Surfaces::new(Some(&mut host), Some(0x2C00)), &r),
        R::TableLocation
    );
    let mut moved = r.clone();
    moved.surface_table[5].address += 4;
    let mut host = Host::game();
    assert_eq!(
        check(&mut V212Surfaces::retail_v212(Some(&mut host)), &moved),
        R::TableLocation
    );
    let mut outside = main;
    outside.address = RENDERER + 0x2BAC;
    let mut host = Host::game();
    let mut targets = V212Surfaces::retail_v212(Some(&mut host));
    assert!(targets.bind(&mut builder(), &r, &outside).is_err());
    assert_eq!(targets.declines()[0].reason, R::MainOutsideTable);
    // No resolver: nothing is looked up.
    let mut targets = V212Surfaces::retail_v212(None);
    assert!(targets.bind(&mut builder(), &r, &main).is_err());
    assert_eq!(targets.declines()[0].reason, R::NoResolver);
}

/// A texture descriptor at `offset` in `location`, A8R8G8B8 2D, one mip, `width`×`H`.
fn descriptor(offset: u32, location: u32, format: u32, width: u32, pitch: u32) -> [u32; 8] {
    [
        offset,
        location | (2 << 4) | (format << 8) | (1 << 16),
        0,
        0,
        0,
        0,
        (width << 16) | H,
        pitch,
    ]
}

#[test]
fn render_target_textures_import_by_their_surface_and_other_textures_do_not() {
    let mut host = Host::game();
    let r = renderer();
    let main = select(&r, 0, 1).unwrap();
    let mut b = builder();
    let mut targets = V212Surfaces::retail_v212(Some(&mut host));
    let bindings = targets.bind(&mut b, &r, &main).unwrap();
    let request = |d| TextureRequest {
        unit: 0,
        selection: Selection::ResidentObject,
        address: 0x5000,
        descriptor: d,
    };
    // Main's colour, sampled: the same packet image as the attachment.
    let image = targets
        .texture_image(&mut b, &request(descriptor(0x0010_0000, 1, 0x85, W, 4 * W)))
        .unwrap();
    assert_eq!(image, bindings[0].colour.unwrap().image);
    // The float target in main memory, through its W16Z16Y16X16 texture format.
    let float = targets
        .texture_image(&mut b, &request(descriptor(0x0020_0000, 2, 0x9A, W, 4 * W)))
        .unwrap();
    assert_eq!(b.images[float as usize].format, host_format::RGBA16F);
    // The orphan's colour has no binding, but a texture of it imports it.
    let images = b.images.len();
    let orphan = targets
        .texture_image(&mut b, &request(descriptor(0x0030_0000, 1, 0x85, W, 4 * W)))
        .unwrap();
    assert_eq!((orphan as usize, b.images.len()), (images, images + 1));
    assert_eq!(
        targets
            .texture_image(&mut b, &request(descriptor(0x0030_0000, 1, 0x85, W, 4 * W)))
            .unwrap(),
        orphan
    );
    // An asset texture (no surface at its storage), a wrong pitch, and a depth format.
    let calls = targets.imported().len();
    for (d, reason) in [
        (
            descriptor(0x0400_0000, 1, 0x85, W, 4 * W),
            R::NotARenderTarget,
        ),
        (
            descriptor(0x0010_0000, 1, 0x85, W, 2 * W),
            R::NotARenderTarget,
        ),
        (
            descriptor(0x0010_0000, 1, 0x81, 256, 256),
            R::NotARenderTarget,
        ),
        (descriptor(0x0080_0000, 1, 0x90, W, 4 * W), R::Association),
        (descriptor(0x0010_0000, 3, 0x85, W, 4 * W), R::Association),
    ] {
        assert_eq!(targets.texture_image(&mut b, &request(d)), None);
        assert_eq!(targets.declines().last().unwrap().reason, reason);
    }
    assert_eq!(targets.imported().len(), calls);
    // Without a resolver nothing is imported.
    let mut none = V212Surfaces::retail_v212(None);
    assert_eq!(
        none.texture_image(
            &mut builder(),
            &request(descriptor(0x0010_0000, 1, 0x85, W, 4 * W))
        ),
        None
    );
    assert_eq!(none.declines()[0].reason, R::NoResolver);
}

fn pass(
    colour: u32,
    colour_load: u32,
    depth: u32,
    depth_load: u32,
    stencil_load: u32,
) -> OwnedPassRecord {
    let attachment = |image, load| mag_render_abi::Attachment {
        image,
        load,
        store: 1,
        reserved: 0,
        clear: [0.0; 4],
    };
    OwnedPassRecord {
        source: mag_render_abi::Source {
            engine_update: 1,
            cohort: 2,
            publication: 3,
            pass_occurrence: 4,
        },
        colour: attachment(colour, colour_load),
        depth: attachment(depth, depth_load),
        stencil: StencilAttachment {
            image: depth,
            load: stencil_load,
            store: 1,
            clear_value: 0,
            flags: 0,
            reserved: 0,
        },
        viewport: Viewport {
            x: 0.0,
            y: 0.0,
            width: W as f32,
            height: H as f32,
            min_depth: 0.0,
            max_depth: 1.0,
            scissor_x: 0,
            scissor_y: 0,
            scissor_width: W,
            scissor_height: H,
            known_fields: 0,
            reserved: 0,
        },
        draws: Vec::new(),
    }
}

#[test]
fn imports_require_the_planes_the_packet_loads_or_samples() {
    let mut host = Host::game();
    let r = renderer();
    let main = select(&r, 0, 1).unwrap();
    let mut b = builder();
    let mut targets = V212Surfaces::retail_v212(Some(&mut host));
    let bindings = targets.bind(&mut b, &r, &main).unwrap();
    let colour = bindings[0].colour.unwrap().image;
    let depth = bindings[0].depth.unwrap().image;
    let float = bindings
        .iter()
        .find(|b| b.address == r.surface_table[3].address)
        .unwrap();
    let float_colour = float.colour.unwrap().image;
    // Main draws over its loaded colour, depth and stencil; another pass samples the float
    // target's colour.
    b.passes.push(pass(colour, LOAD_LOAD, depth, LOAD_LOAD, 1));
    b.add_view(
        ImageView {
            image: float_colour,
            base_mip: 0,
            mip_count: 1,
            base_layer: 0,
            layer_count: 1,
            remap: [0, 1, 2, 3],
            reserved: 0,
        },
        DIMENSION_2D,
    );
    let imports = targets.imports(&b).unwrap();
    assert_eq!(imports.len(), 4);
    let find = |image| imports.iter().find(|(i, _)| i.image == image).unwrap();
    assert_eq!(find(colour).0.required_planes, PLANE_COLOUR);
    assert_eq!(find(depth).0.required_planes, PLANE_DEPTH | PLANE_STENCIL);
    assert_eq!(find(float_colour).0.required_planes, PLANE_COLOUR);
    // The float target's depth is bound but unused: imported with nothing required.
    let float_depth = float.depth.unwrap().image;
    assert_eq!(find(float_depth).0.required_planes, 0);
    let surfaces: Vec<_> = targets.imported().to_vec();
    for (import, generation) in &imports {
        let surface = surfaces.iter().find(|s| s.image == import.image).unwrap();
        assert_eq!(import.surface, surface.resolved.surface);
        assert_eq!(*generation, surface.resolved.generation);
        assert_eq!(import.source_key, surface.key.source_key());
    }
    let (list, _): (Vec<_>, Vec<_>) = imports.into_iter().unzip();
    assert!(check_imports(&b, &list).is_ok());

    // A cleared attachment needs nothing; a loaded plane never cleared since allocation does.
    b.passes[0] = pass(colour, LOAD_CLEAR, depth, LOAD_CLEAR, 0);
    let imports = targets.imports(&b).unwrap();
    assert!(
        imports
            .iter()
            .filter(|(i, _)| i.image != float_colour)
            .all(|(i, _)| i.required_planes == 0)
    );
    b.passes
        .push(pass(float_colour, LOAD_LOAD, float_depth, LOAD_LOAD, 0));
    let refused = targets.imports(&b).unwrap_err();
    assert!(refused.contains("Uninitialised"), "{refused}");
    assert_eq!(targets.declines().last().unwrap().reason, R::Uninitialised);
}

/// A depth-plane request for a linear DEPTH24_D8 descriptor at local `offset`, `width`×`height`.
fn depth_plane(offset: u32, (width, height): (u32, u32)) -> DepthPlaneRequest {
    DepthPlaneRequest {
        unit: 1,
        address: 0x0004_1530,
        descriptor: descriptor(offset, 1, 0xB0, width, 4 * width),
        plane: DepthSource {
            kind: DepthPlaneKind::NormalisedDepth,
            location: Location::Local,
            offset,
            pitch: 4 * width,
            width,
            height,
            owner: None,
        },
    }
}

#[test]
fn a_depth_plane_outside_the_table_imports_by_its_depth_key() {
    // The shadow map: a Z24S8 plane no surface record names, which the host keeps as D32S8 at
    // a larger size.
    const SHADOW: u32 = 0x00C0_0000;
    let mut host = Host::game();
    let request = depth_plane(SHADOW, (512, 256));
    let key = V212Surfaces::depth_plane_key(&request).unwrap();
    assert_eq!(
        key,
        SurfaceKey {
            kind: KIND_DEPTH,
            location: LOCATION_LOCAL,
            offset: SHADOW,
            pitch: 2048,
            format: 2,
            width: 512,
            height: 256,
            aa_grid: 0,
        }
    );
    host.add(key, host_format::D32S8, (1024, 512), PLANE_DEPTH);
    // A plane the host keeps as colour, and a plane smaller than the descriptor, refuse.
    let colour = depth_plane(0x00D0_0000, (64, 64));
    host.add(
        V212Surfaces::depth_plane_key(&colour).unwrap(),
        host_format::RGBA8,
        (64, 64),
        PLANE_COLOUR,
    );

    let r = renderer();
    let main = select(&r, 0, 1).unwrap();
    let mut b = builder();
    let mut targets = V212Surfaces::retail_v212(Some(&mut host));
    targets.bind(&mut b, &r, &main).unwrap();
    let image = targets.depth_plane_image(&mut b, &request).unwrap();
    assert_eq!(
        (
            b.images[image as usize].format,
            b.images[image as usize].width
        ),
        (host_format::D32S8, 1024)
    );
    // Asked again, the same key gives the same image.
    assert_eq!(targets.depth_plane_image(&mut b, &request), Some(image));
    assert_eq!(targets.depth_plane_image(&mut b, &colour), None);
    assert_eq!(targets.declines().last().unwrap().reason, R::FormatMismatch);
    assert_eq!(
        targets.depth_plane_image(&mut b, &depth_plane(0x00E0_0000, (64, 64))),
        None
    );
    assert_eq!(targets.declines().last().unwrap().reason, R::Absent);

    // A depth-colour step that reads it requires its depth plane, which was cleared.
    b.add_depth_colour_step(
        0,
        image,
        mag_render_abi::packet::DEPTH_COLOUR_NORMALISED,
        512,
        256,
    );
    let imports = targets.imports(&b).unwrap();
    let (import, generation) = imports.iter().find(|(i, _)| i.image == image).unwrap();
    assert_eq!(import.required_planes, PLANE_DEPTH);
    assert_ne!(*generation, 0);

    // A colour snapshot of Main's colour (`colour-snapshot.md`) requires its colour plane.
    let main_colour = b.output_image;
    let before = targets.imports(&b).unwrap();
    let (import, _) = before.iter().find(|(i, _)| i.image == main_colour).unwrap();
    assert_eq!(import.required_planes, 0);
    b.add_colour_snapshot_step(0, main_colour).unwrap();
    let imports = targets.imports(&b).unwrap();
    let (import, _) = imports
        .iter()
        .find(|(i, _)| i.image == main_colour)
        .unwrap();
    assert_eq!(import.required_planes, PLANE_COLOUR);
}

#[test]
fn surface_decline_codes_are_stable_and_distinct() {
    let codes: Vec<u32> = R::ALL.iter().map(|r| r.code()).collect();
    assert_eq!(codes, (1..=R::ALL.len() as u32).collect::<Vec<_>>());
    assert_eq!(
        (
            R::NoResolver.code(),
            R::Uninitialised.code(),
            R::NotARenderTarget.code()
        ),
        (1, 19, 21)
    );
    for refusal in [
        ResolveRefusal::Invalid,
        ResolveRefusal::Absent,
        ResolveRefusal::Unborrowable,
        ResolveRefusal::Busy,
        ResolveRefusal::Changed,
        ResolveRefusal::Failed,
    ] {
        assert_eq!(ResolveRefusal::from_status(refusal.status()), refusal);
    }
    assert_eq!(ResolveRefusal::from_status(-99), ResolveRefusal::Failed);
}

/// `material-textures.md` through the 2.12 targets: the item's ordinary binding, the producer
/// unit-14 binding from its lighting object `C`, no attribute-6 value; a non-resident ordinary
/// object is a supplied error, so the window declines visibly.
#[test]
fn item_textures_follow_the_v212_material_texture_records() {
    use mag_render_behavior::guest::SparseMemory;
    use mag_render_behavior::material_sources::{GeometrySource, ItemSources, MESH_BYTES};
    use mag_render_behavior::scene_plan::Attribute6Source;
    use mag_render_behavior_glue::main_packet::{ItemTextureInputs, MaterialTextureBinding};

    const OBJECT: u32 = 0x0200_0000;
    const LIGHT: u32 = 0x0300_0200;
    let words = |d: u32| {
        [
            d,
            0x0001_8629,
            0x0003_0121,
            0x8007_8020,
            0x0000_AAE4,
            0x0206_2000,
            0x0100_0100,
            0x0010_0000,
        ]
    };
    let mut memory = SparseMemory::new();
    for (object, residency) in [(OBJECT, 2u8), (LIGHT, 2)] {
        memory.put(object, &[0u8; 0x50]);
        memory.put(object + 0x10, &[residency]);
        memory.put_words(object + 0x30, &words(object));
    }
    let mut material = vec![0u8; 0x100];
    material[0x55] = 2;
    let mut chunk = vec![0u8; 0x80];
    for (index, (object, code, offset, word)) in [
        (OBJECT, 3u8, 0x40u32, 0x6000_0012u32),
        (LIGHT, 2, 0x48, 0x6003_8012),
    ]
    .into_iter()
    .enumerate()
    {
        let at = 0x60 + 32 * index;
        material[at + 4..at + 8].copy_from_slice(&object.to_be_bytes());
        material[at + 8..at + 12].copy_from_slice(&1u32.to_be_bytes());
        material[at + 12] = code;
        material[at + 16..at + 20].copy_from_slice(&offset.to_be_bytes());
        chunk[offset as usize..offset as usize + 4].copy_from_slice(&word.to_be_bytes());
    }
    let source = ItemSources {
        mesh_address: 0x0700_0000,
        mesh: [0; MESH_BYTES],
        mesh_group: 5,
        material_address: 0x0100_0000,
        material,
        selector: 0,
        table_index: 0,
        chunk_address: 0x0400_0000,
        chunk,
        microcode_address: 0,
        microcode: Vec::new(),
        flags: 0,
        alpha: 0,
        geometry: GeometrySource::Static { first: 0 },
        recorded_partitions: 1,
    };
    let mut mbi = [0u8; 32];
    mbi[0x1b] = 1;
    mbi[9..13].copy_from_slice(&0x0300_0001u32.to_be_bytes());
    mbi[0x10..0x14].copy_from_slice(&0x0300_0108u32.to_be_bytes());
    mbi[0x14..0x18].copy_from_slice(&(LIGHT | 8).to_be_bytes());

    let mut targets = V212Surfaces::retail_v212(None);
    let ask = |targets: &mut V212Surfaces<'_>, memory: &SparseMemory| {
        targets.item_textures(&ItemTextureInputs {
            item: 0,
            source: &source,
            mbi: &mbi,
            pass: 0x0600_0000,
            memory,
        })
    };
    let sources = ask(&mut targets, &memory)
        .expect("2.12 targets supply texture sources")
        .expect("the records qualify");
    let binding = |unit, object| MaterialTextureBinding {
        unit,
        selection: Selection::ResidentObject,
        address: object + 0x30,
        descriptor: words(object),
        inherited_border: None,
    };
    assert_eq!(sources.ordinary, vec![binding(0, OBJECT)]);
    assert_eq!(sources.producer, vec![binding(14, LIGHT)]);
    assert_eq!(sources.attribute6, Ok(Attribute6Source::None));

    memory.put(OBJECT + 0x10, &[1]);
    let declined = ask(&mut targets, &memory).expect("supplied");
    assert!(declined.unwrap_err().contains("NotResident"));
}
