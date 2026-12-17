//! ABI5 depth-colour steps (`docs/render-frontend/behavior/depth-as-colour.md`, "The packet
//! step") and colour snapshots (`colour-snapshot.md`, encoding 3 of the same record): their
//! validation, their internal programs and the pass each one runs as.
//!
//! A step is not a packet pass. It has no item, source identity, query, depth bounds or stencil,
//! and receipts never count it. At preparation it becomes one scene pass, placed before the
//! packet pass it names: a full-screen triangle into the target whose fragment program reads the
//! source's depth with a nearest, non-comparison sampler and writes the encoding. The programs are
//! authored in `shaders/render_frontend/depth_colour_*.wgsl` and translated at build time.
use super::*;

/// The import plane bit that certifies a depth plane's contents.
const DEPTH_PLANE: u32 = 2;
/// The import plane bit that certifies a colour plane's contents.
const COLOUR_PLANE: u32 = 1;
/// Bytes of a step's geometry: three float4 corners, then three u32 indices.
const CORNER_BYTES: u64 = 3 * 16;
const GEOMETRY_BYTES: u64 = CORNER_BYTES + 3 * 4;
/// Native pass limit shared by packet passes and steps.
const MAX_SCENE_PASSES: usize = 16;

/// The packet image format a step writes from a source of `source` format, or `None` for an
/// unknown encoding or a source the encoding does not read: a depth format for the depth-colour
/// encodings, a colour format a shader reads as floats for a snapshot (which keeps it).
pub(super) fn target_format(encoding: u32, source: ImageFormat) -> Option<u32> {
    let info = source.info();
    match encoding {
        raw::DEPTH_COLOUR_PACKED_Z24S8 if info.depth_attachment => Some(1),
        raw::DEPTH_COLOUR_NORMALISED if info.depth_attachment => Some(13),
        raw::COLOUR_SNAPSHOT if info.color_attachment && info.sample_kind == 0 => {
            Some(source.native_id())
        }
        _ => None,
    }
}

fn single_2d(image: &ImagePayload) -> bool {
    image.layout.as_ref().is_none_or(|l| {
        l.dimension == Dimension::D2
            && l.depth <= 1
            && l.layers == 1
            && l.mip_count == 1
            && l.samples == 1
            && l.subresources.is_empty()
    })
}

/// The corners of the full-screen triangle (clip x, y, then the source coordinate it maps to)
/// for a `target` read from the top-left of a `source` at least as large, and the indices.
/// Canonical clip space has y up and texture space y down; each backend applies its own single
/// conversion, as for every scene pass.
pub(super) fn geometry(target: (u32, u32), source: (u32, u32)) -> Vec<u8> {
    let sx = target.0 as f32 / source.0 as f32;
    let sy = target.1 as f32 / source.1 as f32;
    let corners: [[f32; 4]; 3] = [
        [-1.0, -1.0, 0.0, sy],
        [3.0, -1.0, 2.0 * sx, sy],
        [-1.0, 3.0, 0.0, -sy],
    ];
    let mut bytes = Vec::with_capacity(GEOMETRY_BYTES as usize);
    for value in corners.iter().flatten() {
        bytes.extend(value.to_ne_bytes());
    }
    for index in [0u32, 1, 2] {
        bytes.extend(index.to_ne_bytes());
    }
    bytes
}

/// One stage of the internal programs in `language` (1 MSL, 2 HLSL, 3 SPIR-V).
fn internal_program(language: u32, stage: u32, encoding: u32) -> Result<Program, i32> {
    use super::super::shaders::*;
    let (msl, msl_entry, hlsl, hlsl_entry, spirv, spirv_entry) = match (stage, encoding) {
        (0, _) => (
            DEPTH_COLOUR_VERTEX_MSL,
            DEPTH_COLOUR_VERTEX_MSL_ENTRY,
            DEPTH_COLOUR_VERTEX_HLSL,
            DEPTH_COLOUR_VERTEX_HLSL_ENTRY,
            DEPTH_COLOUR_VERTEX_SPIRV,
            DEPTH_COLOUR_VERTEX_SPIRV_ENTRY,
        ),
        (1, raw::DEPTH_COLOUR_PACKED_Z24S8) => (
            DEPTH_COLOUR_PACKED_MSL,
            DEPTH_COLOUR_PACKED_MSL_ENTRY,
            DEPTH_COLOUR_PACKED_HLSL,
            DEPTH_COLOUR_PACKED_HLSL_ENTRY,
            DEPTH_COLOUR_PACKED_SPIRV,
            DEPTH_COLOUR_PACKED_SPIRV_ENTRY,
        ),
        (1, raw::DEPTH_COLOUR_NORMALISED) => (
            DEPTH_COLOUR_NORMALISED_MSL,
            DEPTH_COLOUR_NORMALISED_MSL_ENTRY,
            DEPTH_COLOUR_NORMALISED_HLSL,
            DEPTH_COLOUR_NORMALISED_HLSL_ENTRY,
            DEPTH_COLOUR_NORMALISED_SPIRV,
            DEPTH_COLOUR_NORMALISED_SPIRV_ENTRY,
        ),
        (1, raw::COLOUR_SNAPSHOT) => (
            COLOUR_SNAPSHOT_MSL,
            COLOUR_SNAPSHOT_MSL_ENTRY,
            COLOUR_SNAPSHOT_HLSL,
            COLOUR_SNAPSHOT_HLSL_ENTRY,
            COLOUR_SNAPSHOT_SPIRV,
            COLOUR_SNAPSHOT_SPIRV_ENTRY,
        ),
        _ => return Err(-1),
    };
    let (source, spirv, entry) = match language {
        1 => (msl.as_bytes().to_vec(), Vec::new(), msl_entry),
        2 => (hlsl.as_bytes().to_vec(), Vec::new(), hlsl_entry),
        3 => (Vec::new(), spirv.to_vec(), spirv_entry),
        _ => return Err(-2),
    };
    // The reflection of the authored stages (checked by mag-render-shaders' graphics tests):
    // the vertex stage reads one float4 at location 0; the fragment stage reads a depth
    // texture (a float texture for a snapshot) at slot 0 through a plain sampler at slot 1.
    Ok(Program {
        flags: 0,
        stage,
        language,
        source,
        spirv,
        entry: entry.as_bytes().to_vec(),
        buffers: Vec::new(),
        textures: if stage == 1 {
            vec![raw::TextureSlot {
                slot: 0,
                dimension: 2,
                sample_kind: if encoding == raw::COLOUR_SNAPSHOT {
                    0
                } else {
                    3
                },
                arrayed: 0,
                multisampled: 0,
                reserved: 0,
            }]
        } else {
            Vec::new()
        },
        samplers: if stage == 1 {
            vec![raw::SamplerSlot {
                slot: 1,
                comparison: 0,
            }]
        } else {
            Vec::new()
        },
        vertex_locations: if stage == 0 { vec![0] } else { Vec::new() },
        threads: [0; 3],
    })
}

/// A step's internal programs (vertex, fragment) and its pipeline, whose program indices refer
/// to those two.
pub(super) fn internal_pipeline(
    step: &raw::DepthColourStep,
    source_format: u32,
    language: u32,
) -> Result<([Program; 2], Pipeline), i32> {
    let color = ImageFormat::from_native(source_format)
        .ok()
        .and_then(|format| target_format(step.encoding, format))
        .ok_or(-1)?;
    let programs = [
        internal_program(language, 0, step.encoding)?,
        internal_program(language, 1, step.encoding)?,
    ];
    // Everything known: no depth, stencil, blending or culling; all channels written.
    let mut state: raw::RasterState = unsafe { std::mem::zeroed() };
    state.known_fields = 511;
    state.color_write_mask = 15;
    state.samples = 1;
    let pipeline = Pipeline {
        vertex: 0,
        fragment: 1,
        stride: 16,
        attributes: vec![VertexAttribute {
            location: 0,
            format: 4,
            offset: 0,
            reserved: 0,
        }],
        color,
        depth: 0,
        binding_model: 0,
        textures: vec![NativeTextureLayout {
            stage: 1,
            texture_slot: 0,
            sampler_slot: 1,
            format: source_format,
            comparison: 0,
            reserved: 0,
        }],
        state,
    };
    Ok((programs, pipeline))
}

impl ScenePacket {
    /// The rules of `depth-as-colour.md`, "The packet step". Any failure refuses the packet.
    pub(super) fn validate_depth_colour(&self) -> Result<(), i32> {
        let steps = &self.derives;
        if steps.is_empty() {
            return Ok(());
        }
        let refuse = |stage: &'static str, index: Option<usize>, reason: &dyn std::fmt::Debug| {
            packet_failure(self.source, stage, index, reason, -1)
        };
        if steps.len() > raw::MAX_DEPTH_COLOUR_STEPS as usize
            || self.passes.len() + steps.len() > MAX_SCENE_PASSES
        {
            return Err(refuse(
                "validate/depth-colour-count",
                None,
                &(steps.len(), self.passes.len()),
            ));
        }
        let mut targets = BTreeSet::new();
        let mut previous = 0;
        for (index, step) in steps.iter().enumerate() {
            if !matches!(
                step.encoding,
                raw::DEPTH_COLOUR_PACKED_Z24S8
                    | raw::DEPTH_COLOUR_NORMALISED
                    | raw::COLOUR_SNAPSHOT
            ) {
                return Err(refuse("validate/depth-colour-step", Some(index), step));
            }
            if step.flags != 0
                || step.reserved != 0
                || step.before_pass < previous
                || step.before_pass as usize > self.passes.len()
                || step.source_image == step.target_image
            {
                return Err(refuse("validate/depth-colour-step", Some(index), step));
            }
            previous = step.before_pass;
            let (Some(source), Some(target)) = (
                self.images.get(step.source_image as usize),
                self.images.get(step.target_image as usize),
            ) else {
                return Err(refuse("validate/depth-colour-image", Some(index), step));
            };
            let format = target_format(step.encoding, source.desc.format);
            let Some(format) = format.filter(|_| single_2d(source)) else {
                return Err(refuse(
                    "validate/depth-colour-source",
                    Some(index),
                    &(step.source_image, source.desc),
                ));
            };
            // An imported source's requirement certifies the plane the step reads.
            let plane = if step.encoding == raw::COLOUR_SNAPSHOT {
                COLOUR_PLANE
            } else {
                DEPTH_PLANE
            };
            if self
                .imports
                .iter()
                .find(|r| r.image == step.source_image)
                .is_some_and(|r| r.required_initialized_planes & plane == 0)
            {
                return Err(refuse(
                    "validate/depth-colour-source-plane",
                    Some(index),
                    &step.source_image,
                ));
            }
            if self.imports.iter().any(|r| r.image == step.target_image)
                || target.bytes.is_some()
                || !single_2d(target)
                || target.desc.format.native_id() != format
                || target.desc.width > source.desc.width
                || target.desc.height > source.desc.height
                || !targets.insert(step.target_image)
            {
                return Err(refuse(
                    "validate/depth-colour-target",
                    Some(index),
                    &(step.target_image, target.desc, source.desc),
                ));
            }
            for (pass_index, pass) in self.passes.iter().enumerate() {
                let stencil = self
                    .stencils
                    .as_ref()
                    .and_then(|s| s.get(pass_index))
                    .is_some_and(|s| s.image == step.target_image);
                let sampled = pass.draws.iter().any(|d| {
                    d.textures.iter().any(|t| {
                        self.views
                            .get(t.view as usize)
                            .is_some_and(|v| v.image == step.target_image)
                    })
                });
                if pass.color.image == step.target_image
                    || pass.depth.image == step.target_image
                    || stencil
                    || (sampled && pass_index < step.before_pass as usize)
                {
                    return Err(refuse(
                        "validate/depth-colour-target-use",
                        Some(index),
                        &(step.target_image, pass_index, step.before_pass),
                    ));
                }
            }
        }
        Ok(())
    }

    /// Steps that run before packet pass `pass` (`passes.len()`: after the last pass).
    pub(super) fn steps_before(&self, pass: usize) -> impl Iterator<Item = usize> + '_ {
        self.derives
            .iter()
            .enumerate()
            .filter(move |(_, s)| s.before_pass as usize == pass)
            .map(|(index, _)| index)
    }

    /// Steps that run before packet pass `pass`, counted: the scene pass index of packet pass
    /// `pass` is `pass + steps_up_to(pass)`.
    pub(super) fn steps_up_to(&self, pass: u32) -> u32 {
        self.derives
            .iter()
            .filter(|s| s.before_pass <= pass)
            .count() as u32
    }

    /// Authors step `index` as one scene pass. `ids[pipeline]` is its internal pipeline and
    /// `geometry` its uploaded corners and indices.
    pub(super) fn depth_colour_pass(
        &self,
        scene: &mut SceneBuilder,
        images: &[Image],
        index: usize,
        pipeline: u64,
        geometry: ReadSource,
    ) -> Result<(), i32> {
        let step = self.derives[index];
        let fail = |stage: &'static str, error: SceneError| {
            packet_failure(self.source, stage, Some(index), (step, error), -1)
        };
        let target = &self.images[step.target_image as usize].desc;
        let source = scene
            .current(images[step.source_image as usize])
            .map_err(|e| fail("scene/depth-colour-source", e))?;
        let source = scene
            .view(
                source,
                ViewDesc {
                    dimension: Dimension::D2,
                    base_mip: 0,
                    mip_count: 1,
                    base_layer: 0,
                    layer_count: 1,
                    remap: [0, 1, 2, 3],
                },
            )
            .map_err(|e| fail("scene/depth-colour-view", e))?;
        let pass = RenderPass {
            color: Some(ColorAttachment {
                image: images[step.target_image as usize],
                load: Load::Clear([0.0; 4]),
                store: Store::Store,
            }),
            depth: None,
            draws: vec![SceneDraw {
                pipeline,
                vertices: geometry,
                indices: geometry,
                vertex_range: ByteRange {
                    offset: 0,
                    length: CORNER_BYTES,
                },
                index_range: ByteRange {
                    offset: CORNER_BYTES,
                    length: GEOMETRY_BYTES - CORNER_BYTES,
                },
                index_count: 3,
                buffers: Vec::new(),
                textures: vec![SampledImage {
                    stage: Stage::Fragment,
                    texture_slot: 0,
                    sampler_slot: 1,
                    image: source,
                    sampler: mag_render::scene::Sampler::NearestClamp,
                }],
            }],
        };
        // A packet with explicit viewports needs one for every scene pass: the whole target.
        let viewport = self.viewports.as_ref().map(|_| Viewport {
            x: 0.0,
            y: 0.0,
            width: target.width as f32,
            height: target.height as f32,
            min_depth: 0.0,
            max_depth: 1.0,
            scissor_x: 0,
            scissor_y: 0,
            scissor_width: target.width,
            scissor_height: target.height,
            known_fields: 7,
            reserved: 0,
        });
        scene
            .render_pass_with_aspects(pass, viewport, None)
            .map_err(|e| fail("scene/depth-colour-pass", e))?;
        Ok(())
    }
}

/// The GPU probe's report (`mag_render_native_depth_colour_probe`).
#[repr(C)]
#[derive(Default)]
pub struct DepthColourProbeReport {
    pub abi_version: u32,
    pub struct_size: u32,
    pub cases: u32,
    pub texels: u32,
    pub mismatches: u32,
    /// The first mismatch: its case, texel and the expected and actual RGBA words.
    pub first_case: u32,
    pub first_texel: u32,
    pub first_expected: u32,
    pub first_actual: u32,
}

/// `Z24(d)` for the probe's expectations (the specification's definition).
fn probe_z24(bits: u32) -> u32 {
    let d = f64::from(f32::from_bits(bits));
    if d.is_nan() || d <= 0.0 {
        0
    } else if d >= 1.0 {
        0xff_ffff
    } else {
        (d * f64::from(0xff_ffffu32) + 0.5).floor() as u32
    }
}

const PROBE_SOURCE: (u32, u32) = (64, 32);
const PROBE_TARGET: (u32, u32) = (48, 24);
/// The depth a draw writes over the source's top-left quadrant.
const PROBE_DRAWN: f32 = 0.75;
/// Cleared depths, as float bits (`depth-as-colour.md`, "Synthetic test vectors").
const PROBE_CLEARS: [u32; 6] = [
    0x3e80_0000,
    0x3f00_0000,
    0x3f2a_aaab,
    0x3c23_d70a,
    0x3f80_0000,
    0x0000_0000,
];

/// One probe packet: a depth-only pass clears a D32S8 source to `clear` and draws
/// `PROBE_DRAWN` over its top-left quadrant; then one packed step derives the RGBA8 output. With
/// `snapshot`, a colour-snapshot step (`colour-snapshot.md`) copies the derived image into the
/// output, which must then hold the same texels.
fn probe_packet(clear: f32, language: u32, case: u64, snapshot: bool) -> Result<ScenePacket, i32> {
    use super::super::shaders::*;
    let (source, spirv, entry) = match language {
        1 => (VERTEX_MSL.as_bytes().to_vec(), Vec::new(), VERTEX_MSL_ENTRY),
        3 => (Vec::new(), VERTEX_SPIRV.to_vec(), VERTEX_SPIRV_ENTRY),
        _ => return Err(-2),
    };
    let vertex = Program {
        flags: 0,
        stage: 0,
        language,
        source,
        spirv,
        entry: entry.as_bytes().to_vec(),
        buffers: Vec::new(),
        textures: Vec::new(),
        samplers: Vec::new(),
        vertex_locations: vec![0],
        threads: [0; 3],
    };
    let mut state: raw::RasterState = unsafe { std::mem::zeroed() };
    state.known_fields = 511;
    state.samples = 1;
    state.depth_enabled = 1;
    state.depth_compare = 7;
    state.depth_write = 1;
    let z = PROBE_DRAWN;
    let corners: [f32; 16] = [
        -1.0, 0.0, z, 1.0, 0.0, 0.0, z, 1.0, -1.0, 1.0, z, 1.0, 0.0, 1.0, z, 1.0,
    ];
    let indices = [0u32, 1, 2, 2, 1, 3];
    let use_of = |buffer, length| raw::BufferUse {
        buffer,
        reserved: 0,
        offset: 0,
        length,
    };
    let source_identity = Source {
        engine_update: 1,
        cohort: 1,
        publication: case + 1,
        pass_occurrence: 1,
    };
    let fresh = |width, height, format| ImagePayload {
        layout: None,
        desc: ImageDesc {
            width,
            height,
            format,
        },
        bytes: None,
    };
    Ok(ScenePacket {
        source: source_identity,
        intended: 1,
        flags: 0,
        programs: vec![vertex],
        pipelines: vec![Pipeline {
            vertex: 0,
            fragment: u32::MAX,
            stride: 16,
            attributes: vec![VertexAttribute {
                location: 0,
                format: 4,
                offset: 0,
                reserved: 0,
            }],
            color: 0,
            depth: 16,
            binding_model: 1,
            textures: Vec::new(),
            state,
        }],
        buffers: vec![
            corners
                .iter()
                .flat_map(|v| v.to_ne_bytes())
                .collect::<Vec<u8>>()
                .into(),
            indices
                .iter()
                .flat_map(|v| v.to_ne_bytes())
                .collect::<Vec<u8>>()
                .into(),
        ],
        produced: BTreeMap::new(),
        dispatches: Vec::new(),
        images: [
            fresh(PROBE_SOURCE.0, PROBE_SOURCE.1, ImageFormat::Depth32Stencil8),
            fresh(PROBE_TARGET.0, PROBE_TARGET.1, ImageFormat::Rgba8),
            fresh(PROBE_TARGET.0, PROBE_TARGET.1, ImageFormat::Rgba8),
        ][..2 + usize::from(snapshot)]
            .to_vec(),
        imports: Vec::new(),
        views: Vec::new(),
        view_dimensions: Vec::new(),
        viewports: None,
        stencils: Some(vec![raw::StencilAttachment {
            image: 0,
            load: 0,
            store: 0,
            clear_value: 0,
            flags: 0,
            reserved: 0,
        }]),
        samplers: Vec::new(),
        passes: vec![PacketPass {
            source: source_identity,
            color: Attachment {
                image: u32::MAX,
                load: 0,
                store: 0,
                reserved: 0,
                clear: [0.0; 4],
            },
            depth: Attachment {
                image: 0,
                load: 0,
                store: 0,
                reserved: 0,
                clear: [clear, 0.0, 0.0, 0.0],
            },
            draws: vec![PacketDraw {
                item: 0,
                partition: 0,
                obligations: 0,
                pipeline: 0,
                count: 6,
                vertices: use_of(0, 64),
                indices: use_of(1, 24),
                buffers: Vec::new(),
                textures: Vec::new(),
            }],
        }],
        items: vec![raw::Item {
            pass: 0,
            reserved: raw::ITEM_DRAW_REQUIRED,
            source_item: 0,
            unresolved_obligations: 0,
        }],
        output: 1 + u32::from(snapshot),
        queries: None,
        derives: [
            raw::DepthColourStep {
                before_pass: 1,
                source_image: 0,
                target_image: 1,
                encoding: raw::DEPTH_COLOUR_PACKED_Z24S8,
                flags: 0,
                reserved: 0,
            },
            raw::DepthColourStep {
                before_pass: 1,
                source_image: 1,
                target_image: 2,
                encoding: raw::COLOUR_SNAPSHOT,
                flags: 0,
                reserved: 0,
            },
        ][..1 + usize::from(snapshot)]
            .to_vec(),
    })
}

/// The expected texel and whether its 24-bit value may differ by one (drawn depth comes from
/// the rasteriser's interpolation; cleared depth is exact).
fn probe_expected(clear_bits: u32, x: u32, y: u32) -> (u32, bool) {
    let drawn = x < PROBE_SOURCE.0 / 2 && y < PROBE_SOURCE.1 / 2;
    let z = if drawn {
        probe_z24(PROBE_DRAWN.to_bits())
    } else {
        probe_z24(clear_bits)
    };
    (z, drawn)
}

/// The 24-bit value an RGBA8 derived texel carries (red z[15:8], green z[7:0], alpha z[23:16]),
/// or `None` when its blue lane is not zero.
fn probe_value(texel: [u8; 4]) -> Option<u32> {
    (texel[2] == 0)
        .then(|| u32::from(texel[3]) << 16 | u32::from(texel[0]) << 8 | u32::from(texel[1]))
}

/// Real-GPU check of the packed depth-colour step (`depth-as-colour.md`): for each cleared depth,
/// a depth pass, one step and a readback of the derived image, compared texel by texel with
/// `Z24`; then the same with a colour snapshot of the derived image read back instead
/// (`colour-snapshot.md`), so cases 6 to 11 check the copy. Metal and Vulkan only; other backends return -2. Not part of CI's CPU tests.
/// # Safety
/// `owner` is a genuine host owner descriptor; `report` is writable with its ABI header set.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn mag_render_native_depth_colour_probe(
    owner: *const crate::HostOwner,
    report: *mut DepthColourProbeReport,
) -> i32 {
    if owner.is_null()
        || report.is_null()
        || unsafe {
            (*report).abi_version != 1
                || (*report).struct_size != size_of::<DepthColourProbeReport>() as u32
        }
    {
        return -1;
    }
    let result = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| -> Result<(), i32> {
        let language = match unsafe { (*owner).backend } {
            1 => 1,
            2 => 3,
            _ => return Err(-2),
        };
        let context = unsafe { crate::NativeContext::from_host(&*owner) }?;
        let device = SceneDevice::from_owned_context(
            context,
            crate::batch_device::BatchDeviceLimits {
                max_bytes: 1 << 20,
                max_pipelines: 8,
                diagnostic_readback: true,
            },
        )?;
        let mut backend = RenderBackend::new(
            super::super::Driver(std::cell::RefCell::new(device)),
            BackendLimits {
                max_leases_per_submission: crate::batch_device::scene_device::MAX_SCENE_RESOURCES,
                max_bytes_per_submission: 1 << 20,
            },
        )
        .map_err(|_| -5)?;
        let mut cache = PipelineCache::default();
        let runs = [false, true]
            .into_iter()
            .flat_map(|snapshot| PROBE_CLEARS.iter().map(move |&bits| (snapshot, bits)));
        for (case, (snapshot, clear_bits)) in runs.enumerate() {
            let packet = probe_packet(f32::from_bits(clear_bits), language, case as u64, snapshot)?;
            packet.validate(16, 1 << 20)?;
            let ids = cache.resolve(&mut *backend.device().0.borrow_mut(), &packet, language)?;
            let scene = packet.prepare_scene(
                &*backend.device().0.borrow(),
                &ids,
                16,
                1 << 20,
                None,
                true,
            )?;
            let (commands, leases) = scene.into_submission();
            let ticket = backend
                .submit_diagnostic(
                    packet.source.publication,
                    std::rc::Rc::new(commands),
                    leases,
                )
                .map_err(|_| -6)?;
            let deadline = std::time::Instant::now() + std::time::Duration::from_secs(5);
            while backend.pending_count() > 0 {
                if std::time::Instant::now() > deadline {
                    return Err(-4);
                }
                let poll = backend.poll().map_err(|_| -6)?;
                if !poll.errors.is_empty()
                    || poll.events.iter().any(|e| {
                        matches!(e, BackendEvent::Terminal { status, .. }
                            if *status != TerminalStatus::Succeeded)
                    })
                {
                    return Err(-6);
                }
                std::thread::sleep(std::time::Duration::from_millis(1));
            }
            let pixels = backend.device().0.borrow().readback(ticket)?;
            let (width, height) = PROBE_TARGET;
            if pixels.len() != (width * height * 4) as usize {
                return Err(-6);
            }
            for y in 0..height {
                for x in 0..width {
                    let at = ((y * width + x) * 4) as usize;
                    let texel: [u8; 4] = pixels[at..at + 4].try_into().map_err(|_| -1)?;
                    let (expected, drawn) = probe_expected(clear_bits, x, y);
                    let good = probe_value(texel)
                        .is_some_and(|z| z == expected || drawn && z.abs_diff(expected) <= 1);
                    unsafe {
                        (*report).texels += 1;
                        if !good {
                            if (*report).mismatches == 0 {
                                (*report).first_case = case as u32;
                                (*report).first_texel = y * width + x;
                                (*report).first_expected = expected;
                                (*report).first_actual = u32::from_le_bytes(texel);
                            }
                            (*report).mismatches += 1;
                        }
                    }
                }
            }
            unsafe { (*report).cases += 1 };
        }
        Ok(())
    }));
    match result {
        Ok(Ok(())) if unsafe { (*report).mismatches } == 0 => 0,
        Ok(Ok(())) => 1,
        Ok(Err(status)) => status,
        Err(_) => -6,
    }
}

#[cfg(test)]
mod tests {
    use super::super::packet_tests::{Catalog, fixture};
    use super::*;

    /// The step's two-word integer evaluation of `Z24`, as the authored fragment program does it
    /// (`depth_colour_packed.wgsl`), checked against the behaviour crate's reference.
    fn z24_two_words(bits: u32) -> u32 {
        if bits & 0x8000_0000 != 0 || bits > 0x7f80_0000 {
            return 0;
        }
        if bits >= 0x3f80_0000 {
            return 0xff_ffff;
        }
        let exponent = bits >> 23;
        let mut significand = bits & 0x7f_ffff;
        let mut shift = 149;
        if exponent != 0 {
            significand |= 0x80_0000;
            shift = 150 - exponent;
        }
        if shift > 48 {
            return 0;
        }
        let mut high = significand >> 8;
        let mut low = significand << 24;
        if low < significand {
            high -= 1;
        }
        low = low.wrapping_sub(significand);
        let half = shift - 1;
        if half < 32 {
            let sum = low.wrapping_add(1 << half);
            if sum < low {
                high += 1;
            }
            low = sum;
        } else {
            high += 1 << (half - 32);
        }
        if shift < 32 {
            (low >> shift) | (high << (32 - shift))
        } else {
            high >> (shift - 32)
        }
    }

    #[test]
    fn the_programs_integer_method_matches_the_reference() {
        let mut bits = 0u32;
        loop {
            assert_eq!(
                z24_two_words(bits),
                mag_render_behavior_reference::z24(bits),
                "{bits:08x}"
            );
            match bits.checked_add(0x0000_7ff1) {
                Some(next) => bits = next,
                None => break,
            }
        }
        for bits in [
            0x3f00_0000,
            0x3f7f_ffff,
            0x3380_0000,
            0x3300_0000,
            0x0000_0001,
        ] {
            assert_eq!(
                z24_two_words(bits),
                mag_render_behavior_reference::z24(bits)
            );
        }
    }

    /// An independent exact reference (the specification's definition), kept here so this crate
    /// does not depend on the behaviour crate.
    mod mag_render_behavior_reference {
        pub fn z24(bits: u32) -> u32 {
            let d = f64::from(f32::from_bits(bits));
            if d.is_nan() || d <= 0.0 {
                return 0;
            }
            if d >= 1.0 {
                return 0xff_ffff;
            }
            (d * f64::from(0xff_ffffu32) + 0.5).floor() as u32
        }
    }

    const DEPTH: u32 = 2;
    const TARGET: u32 = 3;

    /// Removes `stepped`'s depth pass, leaving the fixture's pass first.
    fn without_depth_pass(p: &mut ScenePacket) {
        p.passes.remove(0);
        p.stencils.as_mut().unwrap().remove(0);
        p.items[0].pass = 0;
        p.derives[0].before_pass = 0;
    }

    /// The fixture plus a fresh D32S8 depth image (2), written by a new first pass, and an RGBA8
    /// target (3) derived before the fixture's own pass, which samples it.
    fn stepped() -> ScenePacket {
        let mut packet = fixture();
        packet.images.push(ImagePayload {
            layout: None,
            desc: ImageDesc {
                width: 4,
                height: 4,
                format: ImageFormat::Depth32Stencil8,
            },
            bytes: None,
        });
        packet.images.push(ImagePayload {
            layout: None,
            desc: ImageDesc {
                width: 2,
                height: 2,
                format: ImageFormat::Rgba8,
            },
            bytes: None,
        });
        let mut depth_pass = packet.passes[0].clone();
        depth_pass.color.image = u32::MAX;
        depth_pass.depth = Attachment {
            image: DEPTH,
            load: 0,
            store: 0,
            reserved: 0,
            clear: [0.25, 0.0, 0.0, 0.0],
        };
        depth_pass.draws.clear();
        packet.passes.insert(0, depth_pass);
        let none = raw::StencilAttachment {
            image: u32::MAX,
            load: 0,
            store: 0,
            clear_value: 0,
            flags: 0,
            reserved: 0,
        };
        packet.stencils = Some(vec![
            raw::StencilAttachment {
                image: DEPTH,
                ..none
            },
            none,
        ]);
        packet.items[0].pass = 1;
        packet.views[0].image = TARGET;
        packet.pipelines[0].textures[0].format = 1;
        packet.derives = vec![raw::DepthColourStep {
            before_pass: 1,
            source_image: DEPTH,
            target_image: TARGET,
            encoding: raw::DEPTH_COLOUR_PACKED_Z24S8,
            flags: 0,
            reserved: 0,
        }];
        packet
    }

    #[test]
    fn a_step_between_a_depth_pass_and_its_sampler_validates() {
        stepped().validate(32, 1 << 20).unwrap();
        let mut after = stepped();
        after.derives[0].before_pass = 2;
        after.views[0].image = 1;
        after.validate(32, 1 << 20).unwrap();
        let mut output = stepped();
        output.output = TARGET;
        output.passes[1].color.image = 0;
        output.validate(32, 1 << 20).unwrap();
    }

    #[test]
    fn every_step_rule_refuses_the_packet() {
        let refused = |change: &dyn Fn(&mut ScenePacket)| {
            let mut packet = stepped();
            change(&mut packet);
            assert!(packet.validate(32, 1 << 20).is_err());
        };
        refused(&|p| p.derives[0].encoding = 4);
        // A snapshot reads a colour image, never a depth one.
        refused(&|p| p.derives[0].encoding = raw::COLOUR_SNAPSHOT);
        refused(&|p| p.derives[0].flags = 1);
        refused(&|p| p.derives[0].reserved = 1);
        refused(&|p| p.derives[0].before_pass = 3);
        // The source is not a depth image.
        refused(&|p| p.derives[0].source_image = 0);
        // The target has the other encoding's format, or is the source.
        refused(&|p| p.derives[0].encoding = raw::DEPTH_COLOUR_NORMALISED);
        refused(&|p| p.derives[0].target_image = DEPTH);
        // The target has bytes, or is larger than the source.
        refused(&|p| p.images[TARGET as usize].bytes = Some(vec![0; 16].into()));
        refused(&|p| p.images[TARGET as usize].desc.width = 5);
        // Two steps with one target.
        refused(&|p| {
            let again = p.derives[0];
            p.derives.push(again)
        });
        // Unsorted steps.
        refused(&|p| {
            let mut early = p.derives[0];
            early.before_pass = 0;
            early.target_image = 4;
            p.images.push(p.images[TARGET as usize].clone());
            p.derives.push(early);
        });
        // The target is attached, or sampled before the step.
        refused(&|p| p.passes[1].color.image = TARGET);
        refused(&|p| p.derives[0].before_pass = 2);
        // An imported source whose requirement lacks the depth plane.
        refused(&|p| {
            without_depth_pass(p);
            p.imports.push(raw::ImageRequirement {
                image: DEPTH,
                required_initialized_planes: 4,
                source_key: 9,
            });
        });
        // Packet passes and steps beyond the native pass limit.
        let mut sixteen = stepped();
        while sixteen.passes.len() < 16 {
            let mut copy = sixteen.passes[0].clone();
            copy.depth.load = 1;
            sixteen.passes.push(copy);
            let stencil = sixteen.stencils.as_ref().unwrap()[0];
            sixteen
                .stencils
                .as_mut()
                .unwrap()
                .push(raw::StencilAttachment { load: 1, ..stencil });
        }
        let mut fifteen = sixteen.clone();
        fifteen.passes.pop();
        fifteen.stencils.as_mut().unwrap().pop();
        fifteen.validate(32, 1 << 20).unwrap();
        assert!(sixteen.validate(32, 1 << 20).is_err());
    }

    #[test]
    fn an_imported_source_with_its_depth_plane_validates() {
        let mut packet = stepped();
        without_depth_pass(&mut packet);
        packet.imports.push(raw::ImageRequirement {
            image: DEPTH,
            required_initialized_planes: 6,
            source_key: 9,
        });
        packet.validate(32, 1 << 20).unwrap();
    }

    /// A catalog that sees the packet's pipeline (id 1) and the step's internal pipeline (id 2),
    /// with its own two programs.
    fn with_internal_pipeline(packet: &ScenePacket) -> ScenePacket {
        let (programs, mut internal) =
            internal_pipeline(&packet.derives[0], 16, 1).expect("internal pipeline");
        let mut catalog = packet.clone();
        internal.vertex = catalog.programs.len() as u32;
        internal.fragment = internal.vertex + 1;
        catalog.programs.extend(programs);
        catalog.pipelines.push(internal);
        catalog
    }

    #[test]
    fn a_step_becomes_one_scene_pass_before_the_pass_it_names() {
        let packet = stepped();
        packet.validate(32, 1 << 20).unwrap();
        let catalog = with_internal_pipeline(&packet);
        let prepared = packet
            .prepare(&Catalog(&catalog), &[1, 2], 32, 1 << 20)
            .unwrap();
        let (commands, _) = prepared.into_submission();
        let passes = commands.passes();
        assert_eq!(passes.len(), 3);
        // The depth pass, then the step, then the fixture's pass sampling the target.
        assert!(passes[0].depth.is_some() && passes[0].draws.is_empty());
        let step = &passes[1];
        assert!(step.depth.is_none());
        assert_eq!(step.draws.len(), 1);
        assert_eq!(step.draws[0].pipeline, 2);
        assert_eq!(step.draws[0].index_count, 3);
        assert_eq!(step.draws[0].textures.len(), 1);
        assert_eq!(step.draws[0].textures[0].texture_slot, 0);
        assert_eq!(step.draws[0].textures[0].sampler_slot, 1);
        assert_eq!(passes[2].draws[0].pipeline, 1);
    }

    #[test]
    fn an_uninitialised_owned_source_is_refused_at_preparation() {
        let mut packet = stepped();
        packet.passes[0].depth.store = 1;
        packet.validate(32, 1 << 20).unwrap();
        let catalog = with_internal_pipeline(&packet);
        assert!(
            packet
                .prepare(&Catalog(&catalog), &[1, 2], 32, 1 << 20)
                .is_err()
        );
    }

    /// `stepped` with explicit viewports, so it has an ABI3 view.
    fn stepped_v3() -> ScenePacket {
        let mut packet = stepped();
        let viewport = |side: u32| Viewport {
            x: 0.0,
            y: 0.0,
            width: side as f32,
            height: side as f32,
            min_depth: 0.0,
            max_depth: 1.0,
            scissor_x: 0,
            scissor_y: 0,
            scissor_width: side,
            scissor_height: side,
            known_fields: 7,
            reserved: 0,
        };
        packet.viewports = Some(vec![viewport(4), viewport(2)]);
        packet
    }

    #[test]
    fn a_step_in_a_packet_with_viewports_gets_the_whole_target() {
        let packet = stepped_v3();
        packet.validate(32, 1 << 20).unwrap();
        let catalog = with_internal_pipeline(&packet);
        let prepared = packet
            .prepare(&Catalog(&catalog), &[1, 2], 32, 1 << 20)
            .unwrap();
        let viewports = prepared.viewports();
        assert_eq!(viewports.len(), 3);
        let step = viewports[1].expect("step viewport");
        assert_eq!((step.width, step.height), (2.0, 2.0));
        assert_eq!((step.scissor_width, step.scissor_height), (2, 2));
    }

    #[test]
    fn the_abi5_descriptor_copies_its_steps() {
        let packet = stepped_v3();
        let steps = packet.derives.clone();
        super::super::packet_tests::with_raw_v3(&packet, |base| {
            let v4 = raw::DescV4 {
                abi_version: 4,
                struct_size: size_of::<raw::DescV4>() as u32,
                base: *base,
                queries: std::ptr::null(),
                query_count: 0,
                query_flags: 0,
            };
            let v5 = |abi_version, step_count, steps: *const raw::DepthColourStep| raw::DescV5 {
                abi_version,
                struct_size: size_of::<raw::DescV5>() as u32,
                base: v4,
                steps,
                step_count,
                reserved: 0,
            };
            let copied =
                unsafe { ScenePacket::copy_v5(&v5(5, 1, steps.as_ptr()), 32, 1 << 20) }.unwrap();
            assert_eq!(copied.derives, steps);
            for bad in [v5(4, 1, steps.as_ptr()), v5(5, 0, steps.as_ptr())] {
                assert_eq!(
                    unsafe { ScenePacket::copy_v5(&bad, 32, 1 << 20) }.err(),
                    Some(-1)
                );
            }
            // Without its step the copy validates; preparation then refuses the unwritten target.
            let unstepped =
                unsafe { ScenePacket::copy_v5(&v5(5, 0, std::ptr::null()), 32, 1 << 20) }.unwrap();
            assert!(unstepped.derives.is_empty());
        });
    }

    #[test]
    fn internal_programs_exist_in_every_backend_language() {
        for language in [1, 2, 3] {
            for (encoding, source, kind, colour) in [
                (raw::DEPTH_COLOUR_PACKED_Z24S8, 15, 3, 1),
                (raw::DEPTH_COLOUR_NORMALISED, 15, 3, 13),
                (raw::COLOUR_SNAPSHOT, 1, 0, 1),
                (raw::COLOUR_SNAPSHOT, 11, 0, 11),
            ] {
                let step = raw::DepthColourStep {
                    encoding,
                    ..raw::DepthColourStep::default()
                };
                let ([vertex, fragment], pipeline) =
                    internal_pipeline(&step, source, language).unwrap();
                assert_eq!(vertex.language, language);
                assert!(!vertex.source.is_empty() || !vertex.spirv.is_empty());
                assert!(!fragment.source.is_empty() || !fragment.spirv.is_empty());
                assert_eq!(fragment.textures[0].sample_kind, kind);
                assert_eq!(pipeline.color, colour);
                assert_eq!(pipeline.textures[0].format, source);
            }
        }
        assert_eq!(
            internal_pipeline(&raw::DepthColourStep::default(), 15, 1).err(),
            Some(-1)
        );
        let packed = raw::DepthColourStep {
            encoding: 1,
            ..raw::DepthColourStep::default()
        };
        assert_eq!(internal_pipeline(&packed, 15, 0).err(), Some(-2));
        // A snapshot of a depth image, or a depth encoding of a colour image, has no program.
        let snapshot = raw::DepthColourStep {
            encoding: raw::COLOUR_SNAPSHOT,
            ..raw::DepthColourStep::default()
        };
        assert_eq!(internal_pipeline(&snapshot, 15, 1).err(), Some(-1));
        assert_eq!(internal_pipeline(&packed, 1, 1).err(), Some(-1));
    }

    const SNAPSHOT: u32 = 4;

    /// `stepped` plus an RGBA8 snapshot (4) of the derived target (3), taken before the same
    /// pass, which samples the snapshot instead.
    fn snapshotted() -> ScenePacket {
        let mut packet = stepped();
        packet.images.push(packet.images[TARGET as usize].clone());
        packet.derives.push(raw::DepthColourStep {
            before_pass: 1,
            source_image: TARGET,
            target_image: SNAPSHOT,
            encoding: raw::COLOUR_SNAPSHOT,
            flags: 0,
            reserved: 0,
        });
        packet.views[0].image = SNAPSHOT;
        packet
    }

    #[test]
    fn a_colour_snapshot_validates_and_runs_as_one_pass() {
        let packet = snapshotted();
        packet.validate(32, 1 << 20).unwrap();
        // The fixture's own colour image (0), written by its pass, snapshotted after it.
        let mut after = stepped();
        after.images.push(after.images[TARGET as usize].clone());
        after.derives.push(raw::DepthColourStep {
            before_pass: 2,
            source_image: 0,
            target_image: SNAPSHOT,
            encoding: raw::COLOUR_SNAPSHOT,
            flags: 0,
            reserved: 0,
        });
        after.validate(32, 1 << 20).unwrap();

        // Two internal pipelines (ids 2 and 3): the depth step's and the snapshot's.
        let mut catalog = with_internal_pipeline(&packet);
        let (programs, mut internal) =
            internal_pipeline(&packet.derives[1], 1, 1).expect("snapshot pipeline");
        internal.vertex = catalog.programs.len() as u32;
        internal.fragment = internal.vertex + 1;
        catalog.programs.extend(programs);
        catalog.pipelines.push(internal);
        let prepared = packet
            .prepare(&Catalog(&catalog), &[1, 2, 3], 32, 1 << 20)
            .unwrap();
        let (commands, _) = prepared.into_submission();
        let passes = commands.passes();
        assert_eq!(passes.len(), 4);
        assert_eq!(passes[1].draws[0].pipeline, 2);
        assert_eq!(passes[2].draws[0].pipeline, 3);
        assert!(passes[2].depth.is_none());
        assert_eq!(passes[3].draws[0].pipeline, 1);
    }

    #[test]
    fn every_snapshot_rule_refuses_the_packet() {
        let refused = |change: &dyn Fn(&mut ScenePacket)| {
            let mut packet = snapshotted();
            change(&mut packet);
            assert!(packet.validate(32, 1 << 20).is_err());
        };
        // A depth source, a block-compressed source.
        refused(&|p| p.derives[1].source_image = DEPTH);
        refused(&|p| p.images[TARGET as usize].desc.format = ImageFormat::Bc1);
        // A target in another format, or larger than the source.
        refused(&|p| p.images[SNAPSHOT as usize].desc.format = ImageFormat::R32Float);
        refused(&|p| p.images[SNAPSHOT as usize].desc.width = 3);
        // A target a pass attaches.
        refused(&|p| p.passes[1].color.image = SNAPSHOT);
        // An imported colour source whose requirement names only the depth plane.
        let imported = |planes: u32| {
            let mut packet = fixture();
            packet.images.push(packet.images[0].clone());
            let target = packet.images.len() as u32 - 1;
            packet.imports.push(raw::ImageRequirement {
                image: 0,
                required_initialized_planes: planes,
                source_key: 9,
            });
            packet.derives.push(raw::DepthColourStep {
                before_pass: 1,
                source_image: 0,
                target_image: target,
                encoding: raw::COLOUR_SNAPSHOT,
                flags: 0,
                reserved: 0,
            });
            packet.validate(32, 1 << 20)
        };
        assert!(imported(2).is_err());
        assert!(imported(1).is_ok(), "{:?}", imported(1));
    }

    #[test]
    fn the_gpu_probe_packets_validate_and_expect_the_specified_texels() {
        for language in [1, 3] {
            for snapshot in [false, true] {
                for (case, &bits) in PROBE_CLEARS.iter().enumerate() {
                    let packet =
                        probe_packet(f32::from_bits(bits), language, case as u64, snapshot)
                            .unwrap();
                    packet.validate(16, 1 << 20).unwrap();
                    assert_eq!(packet.derives.len(), 1 + usize::from(snapshot));
                }
            }
        }
        assert_eq!(probe_packet(0.5, 2, 0, false).err(), Some(-2));
        // Drawn top-left quadrant of the source, cleared elsewhere.
        assert_eq!(probe_expected(0x3e80_0000, 0, 0), (0xbf_ffff, true));
        assert_eq!(probe_expected(0x3e80_0000, 31, 15), (0xbf_ffff, true));
        assert_eq!(probe_expected(0x3e80_0000, 32, 0), (0x40_0000, false));
        assert_eq!(probe_expected(0x3e80_0000, 0, 16), (0x40_0000, false));
        assert_eq!(probe_value([0x8f, 0x5c, 0x00, 0x02]), Some(0x02_8f5c));
        assert_eq!(probe_value([0x8f, 0x5c, 0x01, 0x02]), None);
        for (bits, z) in [(0x3f00_0000, 0x80_0000), (0x3c23_d70a, 0x02_8f5c)] {
            assert_eq!(probe_z24(bits), z);
        }
    }

    #[test]
    fn geometry_maps_the_target_onto_the_sources_top_left() {
        let bytes = geometry((2560, 720), (2560, 1440));
        assert_eq!(bytes.len() as u64, GEOMETRY_BYTES);
        let f = |i: usize| f32::from_ne_bytes(bytes[4 * i..4 * i + 4].try_into().unwrap());
        // Corner 0 (clip -1, -1) is the bottom-left: source (0, 0.5).
        assert_eq!([f(0), f(1), f(2), f(3)], [-1.0, -1.0, 0.0, 0.5]);
        assert_eq!([f(4), f(5), f(6), f(7)], [3.0, -1.0, 2.0, 0.5]);
        assert_eq!([f(8), f(9), f(10), f(11)], [-1.0, 3.0, 0.0, -0.5]);
    }
}
