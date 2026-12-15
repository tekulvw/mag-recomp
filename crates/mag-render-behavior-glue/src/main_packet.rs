//! One Main scene packet from an owned guest window.
//!
//! [`build_main_packet`] runs the Main plan of `docs/render-frontend/behavior/scene-plan.md` over a
//! [`MainWindow`]: a `GuestMemory` view of a copy the caller owns, the cohort and the inherited
//! state. Planning goes through `scene_plan::traverse` and the [`PacketAssembler`]; the packet
//! goes into a [`SceneBuilder`]. The builder handles a subset of Main and declines the rest with a
//! typed [`MainDecline`]. Nothing here reads live guest memory, writes guest memory or panics on
//! guest data.
//!
//! Handled:
//! - the initial stencil-mask producer, the group-12 texture setup, water rows, group
//!   transitions and the finish (`main-effects.md`, `main-group-twelve.md`,
//!   `main-group-transitions.md`, `main-finish.md`);
//! - prepared items of every group whose fragment program samples no texture unit, with static,
//!   group-0 (`group-zero-deformation.md`), group-4 (`noninstanced-deformation.md`) and group-11
//!   (`skinning-deformation.md`) geometry, one draw per partition.
//!
//! Declined:
//! - the lighting, fog, quincunx and downsample producers, and update-only observation;
//! - textured materials (material texture binding, `scene-plan.md` §7, comes later);
//! - direct geometry, group-3 wind and any other deformation this module does not run;
//! - every refusal of a behaviour reader, of a deformation's admission or of the deformation;
//! - draws the packet cannot express: empty vertex or index ranges, or a vertex stride outside
//!   4..=2048 bytes.
//!
//! Not yet modelled, and so not changed by an item: ordinary material texture bindings and the
//! attribute-6 source (`scene-plan.md` §5 steps 3–5). Items that sample a unit decline, so no
//! draw reads a unit those bindings would have set.
//!
//! The [`DeformationStore`] and the [`ProgramCompiler`] belong to the caller, so prepared
//! deformations (shared with the depth pre-pass) and compiled programs persist across frames.
//! The caller clears the store at the end of each window.

use crate::abi::{
    BindingLayoutRecord, DIMENSION_2D, LANGUAGE_HLSL, OwnedBuffer, OwnedDraw, OwnedPipeline,
    OwnedProgram, PipelineRecord, SceneBuilder, TextureSlotRecord, packet_viewport,
};
use crate::cohort::{MaterialEntry, cohort_header, traversal_items};
use crate::deformation::{
    DeformationKey, DeformationStore, Prepared as Deformed, group_zero, noninstanced, skinned,
};
use crate::packet::{CallerWork, PacketAssembler, PassSource};
use crate::programs::{alpha_reference, program_usage};
use mag_render_abi::packet::{RasterState, Viewport};
use mag_render_abi::{TextureLayout, VertexAttribute};
use mag_render_adapter_core::cohort::OwnedVisibilityCohort;
use mag_render_adapter_core::geometry_bindings::{builtin_output_bindings, decode_output_bindings};
use mag_render_adapter_core::material_programs::{
    FragmentSourceReference, ProgramBudget, decode_fragment_program_source,
    decode_technique_programs, decode_vertex_program_source,
};
use mag_render_behavior::effects::{
    self, ModuleConstants, Routed, SurfaceBinding, consistent_binding,
};
use mag_render_behavior::finish::{CarriedState, FinishSources, finish};
use mag_render_behavior::fragment_builtins::builtin_rows;
use mag_render_behavior::geometry_streams::{
    Lookup, PartitionGeometry, PartitionRecord, PartitionStreams, StreamBases, decode_partition,
    partition_chain, read_partition_streams, slot,
};
use mag_render_behavior::group_twelve::run_group_twelve;
use mag_render_behavior::group_zero::{
    GroupZeroAdmission, GroupZeroInputs, admit_group_zero, read_colour_pool, read_instance_rows,
    required_pool_length,
};
use mag_render_behavior::guest::GuestMemory;
use mag_render_behavior::material_sources::{
    GeometrySource, ItemSources, PassSources, item_sources,
};
use mag_render_behavior::material_values::{
    BindingAction, Identity, ItemInputs, MaterialValueState, PassValues, TransformRecord,
    read_parameter_column, read_technique,
};
use mag_render_behavior::noninstanced::{
    DeformationAdmission, DeformationInputs, admit_noninstanced,
};
use mag_render_behavior::producers::{ProducerInputs, RendererObject, acquire};
use mag_render_behavior::program_compilation::{
    CompiledPair, EffectiveValues, ProgramCompiler, ProgramTranslator, ShaderControls,
    TechniqueSource, Variant,
};
use mag_render_behavior::raster::{
    BlendConstant, KNOWN_ALL, RasterDrawInputs, Topology, translate,
};
use mag_render_behavior::rsx_location::RsxAddressMap;
use mag_render_behavior::scene_plan::{
    self, MainPlanStats, PlanError, PlanStep, ProducerEvent, SetupReferences, SourceIdentity,
    check_association, traverse,
};
use mag_render_behavior::setup::{MainSetupRecord, PipelineState};
use mag_render_behavior::skinning::{SkinningAdmission, SkinningInputs, admit_skinning};
use mag_render_behavior::surfaces::{
    NativeViewport, SelectedSurface, ViewportConstants, map_viewport, select, source_viewport,
    table_position,
};
use mag_render_behavior::texture::TextureUnitRecord;
use mag_render_behavior::transitions::{TransitionSources, primary, transition, water_rows};
use mag_render_behavior::vertex_inputs::{
    AuxiliarySet, GroupZeroPreparation, NonInstancedPreparation, Prepared, StaticSourceFacts,
    VertexBinding, VertexDraw, effective_array_mask, pack_vertex_inputs,
};
use std::fmt;

// --- Inputs -----------------------------------------------------------------------------------

/// Bytes of the Main pass object read for pass values (`material-values.md`,
/// `group-zero-deformation.md`: a 688-byte record).
const PASS_BYTES: usize = 0x2b0;
/// Bytes of the Main setup record (`material-setup.md`).
const SETUP_RECORD_BYTES: usize = 160;
/// Bytes of the object transform record.
const TRANSFORM_BYTES: usize = 112;
/// The largest packet pipeline vertex stride (`mag-render-abi`, the packet validator).
const MAX_VERTEX_STRIDE: u32 = 2048;

/// Read and work limits of one Main window.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct MainBudgets {
    /// Technique, producer vertex and producer fragment program decoding.
    pub programs: ProgramBudget,
    /// Partitions followed per mesh.
    pub partitions: usize,
    /// Stream bytes read per partition.
    pub stream_bytes: usize,
    /// Vertices one deformation may produce.
    pub deformation_vertices: usize,
    /// Packed vertex bytes per draw.
    pub vertex_bytes: u64,
}

impl Default for MainBudgets {
    fn default() -> Self {
        Self {
            programs: ProgramBudget {
                source_bytes: 1 << 16,
                vertex_instructions: 512,
                static_constant_rows: 512,
                fragment_bytes: 1 << 16,
            },
            partitions: 4,
            stream_bytes: 1 << 20,
            deformation_vertices: 1 << 16,
            vertex_bytes: 1 << 20,
        }
    }
}

/// The caller's attachment images for the renderer's surface table.
///
/// `bind` adds the images the window draws into (and samples from) to `builder`, sets
/// `builder.output_image`, and returns one [`SurfaceBinding`] per surface record the frame may
/// touch (`main-effects.md`, "Supplied associations"). `main` is the Main target. The builder
/// never invents a guest image: every attachment comes from here.
pub trait MainTargets {
    fn bind(
        &mut self,
        builder: &mut SceneBuilder,
        renderer: &RendererObject,
        main: &SelectedSurface,
    ) -> Result<Vec<SurfaceBinding>, String>;
}

impl<F> MainTargets for F
where
    F: FnMut(
        &mut SceneBuilder,
        &RendererObject,
        &SelectedSurface,
    ) -> Result<Vec<SurfaceBinding>, String>,
{
    fn bind(
        &mut self,
        builder: &mut SceneBuilder,
        renderer: &RendererObject,
        main: &SelectedSurface,
    ) -> Result<Vec<SurfaceBinding>, String> {
        self(builder, renderer, main)
    }
}

/// One owned Main source window.
pub struct MainWindow<'a> {
    /// A view over the caller's owned copy of guest memory, never live memory (for example a
    /// [`SnapshotMemory`](crate::SnapshotMemory)).
    pub memory: &'a dyn GuestMemory,
    /// The table-of-contents base the producer inputs are read from (`main-producer-inputs.md`).
    pub toc: u32,
    /// The Main pass object.
    pub pass: u32,
    /// The Main setup record (`material-setup.md`).
    pub setup_record: u32,
    pub cohort: &'a OwnedVisibilityCohort,
    /// The window's identity; the packet's source.
    pub source: SourceIdentity,
    /// The pipeline state inherited from before Main (`setup::decode_inherited_snapshot`).
    pub pipeline: PipelineState,
    /// The texture units inherited from before Main.
    pub units: [TextureUnitRecord; 16],
    /// The GCM address map for RSX locations (the group-0 colour pool).
    pub address_map: &'a dyn RsxAddressMap,
    /// `[x, y]` samples of the Main target.
    pub sample_grid: (u32, u32),
    /// The Main target index `k`: the target is `select(k, 1)` (`main-producer-inputs.md`,
    /// "Required surfaces before Main").
    pub target_index: u32,
    /// The active colour-target selector (`main-effects.md`, "Supplied associations").
    pub colour_target: Option<u32>,
    /// The producer-generation flag (`main-effects.md`, "Generation guard").
    pub generation: Option<u32>,
    /// Words 1..3 of the fragment alpha constant (`scene-plan.md`, "Plan inputs").
    pub alpha_window_tail: [u32; 3],
    pub budgets: MainBudgets,
}

// --- Outputs ----------------------------------------------------------------------------------

/// A planned Main packet.
pub struct MainPacket {
    /// The packet arena, ready for [`SceneBuilder::view`] and validation.
    pub builder: SceneBuilder,
    /// The carried state after the finish.
    pub carried: CarriedState,
    pub stats: MainPlanStats,
    /// The group the walk ended in (the finish's previous group; −1 if nothing was committed).
    pub last_group: i32,
    /// The mapped viewport of the Main passes.
    pub main_viewport: NativeViewport,
}

impl fmt::Debug for MainPacket {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("MainPacket")
            .field("passes", &self.builder.passes.len())
            .field("items", &self.builder.items.len())
            .field("stats", &self.stats)
            .field("last_group", &self.last_group)
            .finish_non_exhaustive()
    }
}

// --- Declines ---------------------------------------------------------------------------------

/// Why a Main window was declined.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum MainDeclineReason {
    /// The producer inputs could not be acquired from the TOC.
    ProducerInputs,
    /// The setup record could not be read or decoded.
    SetupRecord,
    /// The pass object could not be read or its sources are invalid.
    PassObject,
    /// The cohort, its items or their sources do not associate with the window.
    Association,
    /// An item's material, mesh or technique sources could not be read.
    ItemSources,
    /// The plan refused the window (`scene-plan.md`).
    Plan,
    /// The Main target could not be selected, bound or mapped.
    Target,
    /// A producer event this builder does not run.
    UnsupportedProducerEvent,
    /// A plan step this builder does not run (update-only observation).
    UnsupportedStep,
    /// A producer this builder runs refused (stencil mask, group 12, finish).
    Producer,
    /// A group transition refused.
    Transition,
    /// Material value composition or primary-material state refused.
    MaterialValues,
    /// The technique's programs could not be decoded.
    Technique,
    /// The item's fragment program samples texture units.
    TexturedMaterial,
    /// The item draws direct geometry.
    DirectGeometry,
    /// The item's group and geometry source need a preparation this builder does not run.
    UnsupportedGeometry,
    /// Partition streams could not be read or decoded.
    Geometry,
    /// A deformation's admission or the deformation itself refused.
    DeformationRefused,
    /// Shader controls or program compilation refused.
    Programs,
    /// Vertex-input packing refused.
    VertexInputs,
    /// The effective raster state is not fully known.
    RasterState,
    /// The packet could not be assembled.
    Packet,
}

/// A typed decline with its context. No partial packet escapes a decline.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct MainDecline {
    pub reason: MainDeclineReason,
    /// The cohort item, when the decline belongs to one.
    pub item: Option<usize>,
    /// The partition ordinal, when the decline belongs to one.
    pub partition: Option<usize>,
    /// The refusing reader's own error.
    pub detail: String,
}

impl MainDecline {
    pub fn new(reason: MainDeclineReason, detail: impl Into<String>) -> Self {
        Self {
            reason,
            item: None,
            partition: None,
            detail: detail.into(),
        }
    }

    fn at_item(mut self, item: usize) -> Self {
        self.item.get_or_insert(item);
        self
    }

    fn at_partition(mut self, partition: usize) -> Self {
        self.partition.get_or_insert(partition);
        self
    }
}

impl fmt::Display for MainDecline {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "Main declined ({:?}", self.reason)?;
        if let Some(item) = self.item {
            write!(f, ", item {item}")?;
        }
        if let Some(partition) = self.partition {
            write!(f, ", partition {partition}")?;
        }
        write!(f, "): {}", self.detail)
    }
}

impl std::error::Error for MainDecline {}

trait OrDecline<T> {
    fn or_decline(self, reason: MainDeclineReason) -> Result<T, MainDecline>;
}

impl<T, E: fmt::Debug> OrDecline<T> for Result<T, E> {
    fn or_decline(self, reason: MainDeclineReason) -> Result<T, MainDecline> {
        self.map_err(|error| MainDecline::new(reason, format!("{error:?}")))
    }
}

fn missing(reason: MainDeclineReason, what: &str) -> MainDecline {
    MainDecline::new(reason, what)
}

use MainDeclineReason as R;

// --- Byte helpers -----------------------------------------------------------------------------

/// The big-endian word at `at` of a fixed-size record; every caller passes an offset inside it.
fn be(bytes: &[u8], at: usize) -> u32 {
    let mut word = [0u8; 4];
    word.copy_from_slice(&bytes[at..at + 4]);
    u32::from_be_bytes(word)
}

fn be16(bytes: &[u8], at: usize) -> u16 {
    u16::from_be_bytes([bytes[at], bytes[at + 1]])
}

/// The big-endian word at `at` of a variable-length copy.
fn checked_be(bytes: &[u8], at: usize, reason: MainDeclineReason) -> Result<u32, MainDecline> {
    bytes
        .get(at..at.saturating_add(4))
        .map(|w| u32::from_be_bytes([w[0], w[1], w[2], w[3]]))
        .ok_or_else(|| missing(reason, "short copy"))
}

fn read_exact(
    memory: &dyn GuestMemory,
    address: u32,
    length: usize,
    reason: MainDeclineReason,
) -> Result<Vec<u8>, MainDecline> {
    let bytes = memory.read(address, length as u32).or_decline(reason)?;
    if bytes.len() != length {
        return Err(missing(reason, "short read"));
    }
    Ok(bytes)
}

fn ne(indices: &[u32]) -> Vec<u8> {
    indices.iter().flat_map(|i| i.to_ne_bytes()).collect()
}

// --- Packet helpers ---------------------------------------------------------------------------

/// Shader viewport scale and offset words of a mapped viewport.
fn shader_viewport(v: &NativeViewport) -> ([u32; 4], [u32; 4]) {
    (
        [1f32.to_bits(), 1f32.to_bits(), v.z_scale.to_bits(), 0],
        [0, 0, v.z_offset.to_bits(), 0],
    )
}

/// The raster state of a Main draw: fully known with no unresolved obligations, otherwise
/// `Source("effective raster state")` (`scene-plan.md` §5 step 9, `raster-state.md`).
fn complete_raster(state: &PipelineState) -> Result<RasterState, MainDecline> {
    let raster = translate(
        state,
        &RasterDrawInputs {
            topology: Some(Topology::Triangles),
            samples: Some(1),
            colour_attachment: 0,
            blend_constant: BlendConstant::Unobserved,
            bias_clamp: None,
            obligations: 0,
        },
    )
    .or_decline(R::RasterState)?;
    if (raster.known_fields, raster.unresolved_obligations) != (KNOWN_ALL, 0) {
        return Err(missing(R::RasterState, "effective raster state"));
    }
    Ok(raster)
}

/// A technique's static vertex constant rows: `(slot, words)`.
type StaticRows = Vec<(u32, [u32; 4])>;

/// One fragment texture: its unit and packet image format.
#[derive(Clone, Copy)]
struct SampledUnit {
    unit: u32,
    format: u32,
}

/// Adds the compiled programs and a pipeline. Sampled units use texture and sampler slot `u`
/// in the fragment stage (`scene-plan.md` §8 step 6).
fn add_pipeline(
    builder: &mut SceneBuilder,
    pair: &CompiledPair,
    sampled: &[SampledUnit],
    stride: u32,
    attributes: Vec<VertexAttribute>,
    (colour_format, depth_format): (u32, u32),
    state: RasterState,
) -> u32 {
    let vertex = builder.add_program(OwnedProgram {
        stage: 0,
        flags: 0,
        language: LANGUAGE_HLSL,
        source: pair.vertex.bytes.clone(),
        entry: b"main".to_vec(),
        buffers: vec![BindingLayoutRecord::uniform(
            0,
            pair.vertex_uniform.len() as u64,
        )],
        textures: Vec::new(),
        samplers: Vec::new(),
        vertex_locations: pair.vertex.vertex_input_locations.clone(),
        threads: [0; 3],
    });
    let fragment = builder.add_program(OwnedProgram {
        stage: 1,
        flags: 0,
        language: LANGUAGE_HLSL,
        source: pair.fragment.bytes.clone(),
        entry: b"main".to_vec(),
        buffers: vec![BindingLayoutRecord::uniform(
            1,
            pair.fragment_uniform.len() as u64,
        )],
        textures: sampled
            .iter()
            .map(|s| TextureSlotRecord {
                slot: s.unit,
                dimension: DIMENSION_2D,
                sample_kind: 0,
            })
            .collect(),
        samplers: sampled.iter().map(|s| (s.unit, 0)).collect(),
        vertex_locations: Vec::new(),
        threads: [0; 3],
    });
    builder.add_pipeline(OwnedPipeline {
        record: PipelineRecord {
            vertex,
            fragment,
            stride,
            colour_format,
            depth_format,
            binding_model: 1,
            state,
        },
        attributes,
        textures: sampled
            .iter()
            .map(|s| TextureLayout {
                stage: 1,
                texture_slot: s.unit,
                sampler_slot: s.unit,
                format: s.format,
                comparison: 0,
                reserved: 0,
            })
            .collect(),
    })
}

/// The vertex and fragment uniform buffers of a compiled pair, as draw bindings.
fn uniforms(builder: &mut SceneBuilder, pair: &CompiledPair) -> Vec<(u32, u32, u32, u64, u64)> {
    let vu = builder.add_buffer(OwnedBuffer::Bytes(pair.vertex_uniform.clone()));
    let fu = builder.add_buffer(OwnedBuffer::Bytes(pair.fragment_uniform.clone()));
    vec![
        (0, 0, vu, 0, pair.vertex_uniform.len() as u64),
        (1, 1, fu, 0, pair.fragment_uniform.len() as u64),
    ]
}

// --- The window's fixed inputs ----------------------------------------------------------------

/// The pass object fields the plan reads (`material-values.md`, `main-group-transitions.md`,
/// the deformation specifications).
struct PassObject {
    bytes: Vec<u8>,
}

impl PassObject {
    fn word(&self, at: usize) -> u32 {
        be(&self.bytes, at)
    }
    fn control(&self) -> u32 {
        self.word(0x144)
    }
    fn mode(&self) -> u32 {
        self.word(0x230)
    }
    fn workers(&self) -> u32 {
        self.word(0x22c)
    }
    fn wind(&self) -> [u32; 5] {
        std::array::from_fn(|i| self.word(0x260 + 4 * i))
    }
    fn values(&self) -> PassValues {
        PassValues {
            depth_anchor: self.word(0x68),
            depth_scale: self.word(0x1dc),
            view: std::array::from_fn(|i| self.word(0x80 + 4 * i)),
            lane3: self.word(0xd0),
            distance_words: std::array::from_fn(|i| self.word(0x118 + 4 * i)),
            parameter_column_base: self.word(0x140),
            control: self.control(),
        }
    }
}

/// Everything the walk shares.
struct Frame<'w, 'c, T: ProgramTranslator> {
    window: &'w MainWindow<'w>,
    inputs: ProducerInputs,
    setup: MainSetupRecord,
    references: SetupReferences,
    pass: PassObject,
    pass_sources: PassSources,
    /// Transition sources with the event references cleared (`scene-plan.md` §4).
    walk_transitions: TransitionSources,
    finish_sources: FinishSources,
    bindings: Vec<SurfaceBinding>,
    main_surface: SelectedSurface,
    main_binding: SurfaceBinding,
    main_viewport: NativeViewport,
    constants: ViewportConstants,
    compiler: &'c mut ProgramCompiler<T>,
    store: &'c mut DeformationStore,
    pipeline: PipelineState,
    units: [TextureUnitRecord; 16],
    values: MaterialValueState,
}

// --- Entry point ------------------------------------------------------------------------------

/// Builds the Main scene packet of one owned window.
///
/// On success the builder holds every pass, item and draw, ready for
/// `mag_render_native::validate_scene_packet_v3`. On a decline nothing escapes: the caller runs
/// the original Main work. The compiler and the deformation store stay usable either way.
pub fn build_main_packet<T: ProgramTranslator>(
    window: &MainWindow<'_>,
    targets: &mut dyn MainTargets,
    compiler: &mut ProgramCompiler<T>,
    store: &mut DeformationStore,
) -> Result<MainPacket, MainDecline> {
    let memory = window.memory;

    // Producer inputs and the Main setup record (`main-producer-inputs.md`, `material-setup.md`).
    let inputs = acquire(memory, window.toc).or_decline(R::ProducerInputs)?;
    let setup = MainSetupRecord::decode(&read_exact(
        memory,
        window.setup_record,
        SETUP_RECORD_BYTES,
        R::SetupRecord,
    )?)
    .or_decline(R::SetupRecord)?;
    let references = SetupReferences {
        lists_enabled: setup.lists_enabled,
        initial: setup.initial,
        group_thirteen: setup.group_thirteen,
        group_fifteen: setup.group_fifteen,
    };
    let pass = PassObject {
        bytes: read_exact(memory, window.pass, PASS_BYTES, R::PassObject)?,
    };
    let pass_sources = PassSources::read(memory, window.pass).or_decline(R::PassObject)?;
    let finish_transitions = TransitionSources {
        lists_enabled: setup.lists_enabled,
        depth_control: setup.depth_control,
        initial: setup.initial,
        group_thirteen: setup.group_thirteen,
        group_fifteen: setup.group_fifteen,
        stencil_use: pass.word(0x114) >> 24 != 0,
        shader_packer: pass.word(0x220) != 0,
    };
    let walk_transitions = TransitionSources {
        initial: [0; 3],
        group_thirteen: 0,
        group_fifteen: [0; 2],
        ..finish_transitions
    };

    // Item sources (`material-sources.md`) and the planner's material entries. A refused source
    // is a refused entry; the plan decides whether the item needs it (`scene-plan.md` §3).
    let pass_control = pass.control();
    let cohort_items = window.cohort.items();
    let mut sources = Vec::with_capacity(cohort_items.len());
    let mut materials: Vec<MaterialEntry> = Vec::with_capacity(cohort_items.len());
    for item in cohort_items {
        let source = match item.transform {
            Some(transform) => item_sources(memory, &pass_sources, &item.mbi, transform[0x6f])
                .map_err(|e| MainDecline::new(R::ItemSources, format!("{e:?}"))),
            None => Err(missing(R::ItemSources, "transform")),
        };
        materials.push(match (&source, item.transform) {
            (Ok(source), Some(transform)) => Some(Some(scene_plan::DrawSources {
                group: source.mesh_group as u32,
                transform,
                pass_control,
            })),
            _ => None,
        });
        sources.push(source);
    }

    // Association and traversal (`scene-plan.md` §1–§4).
    let items = traversal_items(cohort_items, &materials)
        .ok_or_else(|| missing(R::Association, "one material entry per item"))?;
    let ordinals: Vec<usize> = (0..items.len()).collect();
    check_association(
        &window.source,
        &cohort_header(window.cohort.header()),
        window.sample_grid,
        window.sample_grid,
        items.len(),
        &ordinals,
        &ordinals,
        true,
    )
    .or_decline(R::Association)?;
    let (steps, stats) = traverse(&items, &references, pass_control).map_err(|error| {
        // A refused material entry is reported with the source reader's own error.
        if matches!(error, PlanError::Source("material item"))
            && let Some((index, Err(decline))) =
                sources.iter().enumerate().find(|(_, s)| s.is_err())
        {
            return decline.clone().at_item(index);
        }
        MainDecline::new(R::Plan, format!("{error:?}"))
    })?;

    // The Main target, the caller's attachments and the Main viewport.
    let mut builder = SceneBuilder::new(mag_render_abi::Source {
        engine_update: window.source.engine_update,
        cohort: window.source.cohort,
        publication: window.source.publication,
        pass_occurrence: window.source.pass_occurrence,
    });
    let main_surface = select(&inputs.renderer, window.target_index, 1).or_decline(R::Target)?;
    let bindings = targets
        .bind(&mut builder, &inputs.renderer, &main_surface)
        .map_err(|e| MainDecline::new(R::Target, e))?;
    let main_binding = *consistent_binding(&bindings, &main_surface).or_decline(R::Target)?;
    let constants = ViewportConstants::of(&inputs);
    let main_viewport = map_viewport(
        &source_viewport(&main_surface, &constants).or_decline(R::Target)?,
        main_binding.physical,
        window.sample_grid,
    )
    .or_decline(R::Target)?;

    let mut values = MaterialValueState::new();
    values.begin_window();
    let mut frame = Frame {
        window,
        inputs,
        setup,
        references,
        pass,
        pass_sources,
        walk_transitions,
        finish_sources: FinishSources {
            transitions: finish_transitions,
            restore: setup.restore,
        },
        bindings,
        main_surface,
        main_binding,
        main_viewport,
        constants,
        compiler,
        store,
        pipeline: window.pipeline,
        units: window.units,
        values,
    };

    let mut assembler = PacketAssembler::<OwnedDraw>::new();
    let mut producer_viewports: Vec<(usize, Viewport)> = Vec::new();
    let mut finished: Option<(i32, CarriedState)> = None;
    for step in steps {
        let Some(work) = assembler
            .apply(step, &frame.main_binding, window.colour_target)
            .or_decline(R::Packet)?
        else {
            continue;
        };
        match work {
            CallerWork::Step(PlanStep::Event(ProducerEvent::Initial { slot, target })) => {
                let routed = effects::route_event(
                    ProducerEvent::Initial { slot, target },
                    &frame.references,
                    window.generation,
                )
                .or_decline(R::Producer)?;
                match routed {
                    // A disabled generation flag and initial slot 2 do nothing
                    // (`main-effects.md`, "Producer events").
                    Routed::NoOp => {}
                    Routed::StencilMask => {
                        if let Some(viewport) = frame.stencil_mask(&mut builder, &mut assembler)? {
                            producer_viewports.push((assembler.passes.len() - 1, viewport));
                        }
                    }
                    other => {
                        return Err(MainDecline::new(
                            R::UnsupportedProducerEvent,
                            format!("initial slot {slot} routes to {other:?}"),
                        ));
                    }
                }
            }
            CallerWork::Step(PlanStep::Event(ProducerEvent::Group12Textures)) => {
                frame.group_twelve()?;
            }
            CallerWork::Step(PlanStep::Event(ProducerEvent::Finish { previous_group })) => {
                let carried = frame.finish(previous_group)?;
                frame.pipeline = carried.pipeline;
                frame.units = carried.units;
                finished = Some((previous_group, carried));
            }
            CallerWork::Step(PlanStep::Event(other)) => {
                return Err(MainDecline::new(
                    R::UnsupportedProducerEvent,
                    format!("{other:?}"),
                ));
            }
            CallerWork::Step(PlanStep::Transition { from, to }) => {
                transition(
                    &mut frame.pipeline,
                    from,
                    to as i32,
                    &frame.walk_transitions,
                )
                .or_decline(R::Transition)?;
            }
            CallerWork::Step(PlanStep::WaterRows) => {
                write_water_rows(&mut frame.values, window.memory, window.pass)?;
            }
            CallerWork::Step(other) => {
                return Err(MainDecline::new(R::UnsupportedStep, format!("{other:?}")));
            }
            CallerWork::Prepare { item, group } => {
                let source = match sources.get(item) {
                    Some(Ok(source)) => source,
                    Some(Err(decline)) => return Err(decline.clone().at_item(item)),
                    None => return Err(missing(R::Association, "plan item").at_item(item)),
                };
                frame
                    .prepare(&mut builder, &mut assembler, item, group, source)
                    .map_err(|d| d.at_item(item))?;
            }
        }
    }
    let Some((last_group, carried)) = finished else {
        return Err(missing(R::Plan, "the plan ended without the finish"));
    };

    // Pass viewports: producer passes use their own, Main passes the Main target's.
    let main_packet_viewport = packet_viewport(&frame.main_viewport);
    let viewports: Vec<Viewport> = assembler
        .passes
        .iter()
        .enumerate()
        .map(|(index, pass)| match pass.source {
            PassSource::Producer { .. } => producer_viewports
                .iter()
                .find(|(at, _)| *at == index)
                .map(|(_, v)| *v)
                .ok_or_else(|| missing(R::Packet, "producer pass viewport")),
            PassSource::Main { .. } => Ok(main_packet_viewport),
            PassSource::RetainedClear => Err(missing(R::Packet, "retained clear pass")),
        })
        .collect::<Result<_, _>>()?;
    builder
        .add_assembled(assembler, &viewports)
        .map_err(|e| MainDecline::new(R::Packet, e))?;

    Ok(MainPacket {
        builder,
        carried,
        stats,
        last_group,
        main_viewport: frame.main_viewport,
    })
}

/// Writes the two water-constant rows into vertex constant rows 46 and 47 (`scene-plan.md` §4,
/// `main-group-transitions.md`).
fn write_water_rows(
    values: &mut MaterialValueState,
    memory: &dyn GuestMemory,
    pass: u32,
) -> Result<(), MainDecline> {
    let rows = water_rows(memory, pass).ok_or_else(|| missing(R::PassObject, "water rows"))?;
    values
        .bank
        .write(46, rows[0])
        .or_decline(R::MaterialValues)?;
    values
        .bank
        .write(47, rows[1])
        .or_decline(R::MaterialValues)?;
    Ok(())
}

impl<T: ProgramTranslator> Frame<'_, '_, T> {
    fn budget(&self) -> ProgramBudget {
        self.window.budgets.programs
    }

    /// The source colour format of the Main target (`scene-plan.md`, "Plan inputs").
    fn source_colour_format(&self) -> u32 {
        self.main_surface.record.colour_format()
    }

    /// The group-12 texture setup (`main-group-twelve.md`).
    fn group_twelve(&mut self) -> Result<(), MainDecline> {
        if let Some(out) = run_group_twelve(
            self.window.memory,
            self.setup.lists_enabled,
            self.window.pass,
            self.window.pass,
            &self.units,
            &self.pipeline,
        )
        .or_decline(R::Producer)?
        {
            self.units = out.units;
            self.pipeline = out.state;
        }
        Ok(())
    }

    /// The finish (`main-finish.md`). Its remaining transitions raise the walk's own events,
    /// which run here exactly as in the walk; other producers decline.
    fn finish(&mut self, previous_group: i32) -> Result<CarriedState, MainDecline> {
        let mut carried = CarriedState {
            pipeline: self.pipeline,
            units: self.units,
            current: self.main_surface,
            viewport: None,
        };
        let mut raised: Option<MainDecline> = None;
        let outcome = {
            let memory = self.window.memory;
            let pass = self.window.pass;
            let lists_enabled = self.setup.lists_enabled;
            let values = &mut self.values;
            let mut run_step = |step: PlanStep, state: &mut CarriedState| {
                let result = match step {
                    PlanStep::Event(ProducerEvent::Group12Textures) => run_group_twelve(
                        memory,
                        lists_enabled,
                        pass,
                        pass,
                        &state.units,
                        &state.pipeline,
                    )
                    .or_decline(R::Producer)
                    .map(|out| {
                        if let Some(out) = out {
                            state.units = out.units;
                            state.pipeline = out.state;
                        }
                    }),
                    PlanStep::WaterRows => write_water_rows(values, memory, pass),
                    other => Err(MainDecline::new(
                        R::UnsupportedProducerEvent,
                        format!("{other:?} in the finish"),
                    )),
                };
                result.map_err(|decline| {
                    raised = Some(decline);
                    effects::EffectsError::Unsupported("declined finish step")
                })
            };
            finish(
                previous_group,
                Some(&self.finish_sources),
                self.window.generation,
                &self.inputs.renderer,
                &self.bindings,
                &self.constants,
                &mut carried,
                &mut run_step,
            )
        };
        if let Some(decline) = raised {
            return Err(decline);
        }
        outcome.or_decline(R::Producer)?;
        Ok(carried)
    }

    /// The stencil-mask producer (`main-effects.md`, "Stencil mask") and its one draw. Returns
    /// the producer pass's viewport when it added a pass.
    fn stencil_mask(
        &mut self,
        builder: &mut SceneBuilder,
        assembler: &mut PacketAssembler<OwnedDraw>,
    ) -> Result<Option<Viewport>, MainDecline> {
        let programs = &self.inputs.programs.stencil;
        let usage = match &programs.fragment {
            Some(file) => program_usage(file.microcode()).or_decline(R::Producer)?,
            // Without both programs the producer is a no-op and reads no usage.
            None => mag_render_behavior::producer::ProgramUsage {
                sampled_units: 0,
                discards: false,
            },
        };
        let result = effects::stencil_mask(
            &self.inputs.renderer,
            programs.both_present(),
            &usage,
            &self.bindings,
            &ModuleConstants::of(&self.inputs),
            &self.pipeline,
            &self.units,
        )
        .or_decline(R::Producer)?;
        let Some(pass) = result.pass.clone() else {
            self.apply_producer(&result);
            return Ok(None);
        };
        let (Some(vertex_file), Some(fragment_file)) = (&programs.vertex, &programs.fragment)
        else {
            return Err(missing(R::Producer, "stencil-mask programs"));
        };

        // The producer's programs through the common contract (`main-effects.md`, "Common
        // producer draw contract").
        let budget = self.budget();
        let vertex =
            decode_vertex_program_source(&vertex_file.bytes, budget).or_decline(R::Producer)?;
        let fragment_source = decode_fragment_program_source(
            &fragment_file.bytes,
            budget,
            FragmentSourceReference::AssetBankOffset(0),
        )
        .or_decline(R::Producer)?;
        let microcode = fragment_file.microcode().to_vec();
        let technique = TechniqueSource {
            vertex_instructions: vertex.instructions,
            load_slot: vertex.load_slot as u32,
            declared_input_mask: vertex.input_mask as u16,
            declared_output_mask: vertex.output_mask,
            transform_word: vertex.unresolved_transform_word,
            semantic_bytes: microcode.len(),
            transfer_bytes: microcode.len(),
            fragment_bytes: microcode,
            shader_control: fragment_source.shader_control,
            texcoord_controls: fragment_source.texcoord_controls,
            directory: Vec::new(),
        };
        // Shader controls see unit 0 as it is during the draw (enabled by the sampled surface's
        // descriptor), not as the producer leaves it.
        let sampled = select(&self.inputs.renderer, 0, 1).or_decline(R::Producer)?;
        let descriptor = self
            .inputs
            .renderer
            .surface_descriptors
            .get(table_position(sampled.role, sampled.index))
            .ok_or_else(|| missing(R::Producer, "sampled surface descriptor"))?
            .value;
        let mut during = result.units;
        if let Some(words) = &mut during[0].compact {
            words[3] = descriptor[3];
        }
        let controls = scene_plan::shader_controls(
            &pass.state,
            &during,
            usage.sampled_units,
            self.window.sample_grid,
            self.source_colour_format(),
            self.window.alpha_window_tail,
            0,
            &alpha_reference,
        )
        .or_decline(R::Programs)?;
        let mut shader_controls: ShaderControls = controls.controls;
        shader_controls.enabled_arrays = effects::PRODUCER_ARRAYS;
        let (scale, offset) = shader_viewport(&pass.viewport.native);
        let pair = self
            .compiler
            .compile(
                &technique,
                Variant::Source,
                &shader_controls,
                &EffectiveValues {
                    vertex_bank: vec![None; 512],
                    viewport_scale: scale,
                    viewport_offset: offset,
                    current: [None; 16],
                    fragment_writes: Vec::new(),
                    alpha_window: [0; 4],
                },
            )
            .or_decline(R::Programs)?;
        let raster = effects::producer_raster(&pass.state, None).or_decline(R::Producer)?;
        let sampled_units: Vec<SampledUnit> = pass
            .textures
            .iter()
            .map(|t| SampledUnit {
                unit: t.unit,
                format: t.format,
            })
            .collect();
        // The producer vertex layout: position at byte 0 and texture coordinate (input 8) at
        // byte 16 of each 32-byte vertex; the packet's attributes are exactly the program's
        // reflected inputs (`main-effects.md`, `program-compilation.md`).
        let attributes = pair
            .vertex
            .vertex_input_locations
            .iter()
            .map(|&location| VertexAttribute {
                location,
                format: 4,
                offset: if location == 8 { 16 } else { 0 },
                reserved: 0,
            })
            .collect();
        let pipeline = add_pipeline(
            builder,
            &pair,
            &sampled_units,
            32,
            attributes,
            (pass.colour_format, pass.depth_format),
            raster,
        );
        let geometry = &pass.geometry;
        let vb = builder.add_buffer(OwnedBuffer::Bytes(geometry.vertices.clone()));
        let ib = builder.add_buffer(OwnedBuffer::Bytes(ne(&geometry.indices)));
        let textures = pass
            .textures
            .iter()
            .map(|t| {
                let view = builder.add_view(t.view.to_packet(t.image), DIMENSION_2D);
                let sampler = builder.add_sampler(t.sampler);
                (1, t.unit, t.unit, view, sampler)
            })
            .collect();
        let buffers = uniforms(builder, &pair);
        let identity = assembler.add_producer_pass(
            &pass,
            OwnedDraw {
                source_item: 0,
                source_partition: 0,
                obligations: 0,
                pipeline,
                index_count: geometry.indices.len() as u32,
                vertices: (vb, 0, geometry.vertices.len() as u64),
                indices: (ib, 0, 4 * geometry.indices.len() as u64),
                buffers,
                textures,
            },
        );
        if let Some(draw) = assembler
            .passes
            .last_mut()
            .and_then(|p| p.draws.first_mut())
        {
            draw.source_item = identity;
        }
        let viewport = packet_viewport(&pass.viewport.native);
        self.apply_producer(&result);
        Ok(Some(viewport))
    }

    /// The carried state a producer leaves: pipeline, units and current attributes 0 and 8
    /// (`main-effects.md`, "Outputs").
    fn apply_producer(&mut self, result: &effects::ProducerResult) {
        self.pipeline = result.state;
        self.units = result.units;
        if let Some(value) = result.attribute0 {
            self.values.current[0] = Some(value);
        }
        if let Some(value) = result.attribute8 {
            self.values.current[8] = Some(value);
        }
    }

    /// The technique's programs (`material-sources.md`, `program-compilation.md`): the decoded
    /// chunk with the item's fragment microcode, whose asset-bank reference must name it.
    fn technique(
        &self,
        source: &ItemSources,
    ) -> Result<(TechniqueSource, StaticRows), MainDecline> {
        let programs =
            decode_technique_programs(&source.chunk, self.budget()).or_decline(R::Technique)?;
        let FragmentSourceReference::AssetBankOffset(offset) = programs.fragment.reference else {
            return Err(missing(
                R::Technique,
                "fragment reference is not an asset-bank offset",
            ));
        };
        if self.pass_sources.asset_bank.wrapping_add(offset) != source.microcode_address
            || programs.fragment.semantic_bytes as usize != source.microcode.len()
        {
            return Err(missing(R::Association, "technique fragment reference"));
        }
        let static_rows = programs
            .vertex
            .static_constants
            .iter()
            .map(|c| (c.slot, c.words))
            .collect();
        Ok((
            TechniqueSource {
                vertex_instructions: programs.vertex.instructions.clone(),
                load_slot: programs.vertex.load_slot as u32,
                declared_input_mask: programs.vertex.input_mask as u16,
                declared_output_mask: programs.vertex.output_mask,
                transform_word: programs.vertex.unresolved_transform_word,
                fragment_bytes: source.microcode.clone(),
                semantic_bytes: source.microcode.len(),
                transfer_bytes: source.microcode.len(),
                shader_control: programs.fragment.shader_control,
                texcoord_controls: programs.fragment.texcoord_controls,
                directory: programs.fragment.relocation_directory.clone(),
            },
            static_rows,
        ))
    }

    /// One prepared item (`scene-plan.md` §5): material values, then one draw per partition.
    fn prepare(
        &mut self,
        builder: &mut SceneBuilder,
        assembler: &mut PacketAssembler<OwnedDraw>,
        item: usize,
        group: u32,
        source: &ItemSources,
    ) -> Result<(), MainDecline> {
        let memory = self.window.memory;
        let cohort_item = self
            .window
            .cohort
            .items()
            .get(item)
            .ok_or_else(|| missing(R::Association, "plan item"))?;
        let mbi = cohort_item.mbi;
        let transform = cohort_item
            .transform
            .ok_or_else(|| missing(R::ItemSources, "transform"))?;

        // Material texture binding (`scene-plan.md` §7) is not built yet: decline any item whose
        // fragment program samples a unit.
        let usage = program_usage(&source.microcode).or_decline(R::Programs)?;
        if usage.sampled_units != 0 {
            return Err(MainDecline::new(
                R::TexturedMaterial,
                format!("fragment samples units {:#06x}", usage.sampled_units),
            ));
        }
        // Geometry (`geometry-streams.md`) from the source the dispatch chose.
        let (first, palette_base) = match source.geometry {
            GeometrySource::GroupZero { first } | GeometrySource::Static { first } => (first, 0),
            GeometrySource::Skinned { first, palette } => (first, palette),
            GeometrySource::Direct { instanced } => {
                return Err(MainDecline::new(
                    R::DirectGeometry,
                    format!("direct draw (instanced: {instanced})"),
                ));
            }
        };
        let (technique, static_rows) = self.technique(source)?;

        // Material values (`material-values.md`, `fragment-builtins.md`).
        let material_bytes = &source.material;
        let (technique_record, parameters) = read_technique(
            memory,
            source.material_address,
            source.chunk_address,
            source.selector,
        )
        .or_decline(R::MaterialValues)?;
        let parameter_column = read_parameter_column(
            memory,
            technique_record.flags,
            &mbi,
            self.pass.values().parameter_column_base,
        )
        .or_decline(R::MaterialValues)?;
        let builtins = builtin_rows(
            memory,
            self.window.pass,
            material_bytes,
            &source.chunk,
            source.selector,
        )
        .or_decline(R::MaterialValues)?;
        let material_class = *material_bytes
            .get(0x56)
            .ok_or_else(|| missing(R::MaterialValues, "material class"))?;
        let item_inputs = ItemInputs {
            identity: Identity {
                material: source.material_address,
                technique: source.chunk_address,
                selector: source.selector,
                group,
            },
            technique: technique_record,
            parameters: &parameters,
            material_class,
            material_flags: source.flags,
            mbi,
            transform: Some(TransformRecord::from_bytes(&transform)),
            parameter_column,
            mesh_constant: std::array::from_fn(|lane| be(&source.mesh, 0x20 + 4 * lane)),
            pass: self.pass.values(),
            static_rows: &static_rows,
            builtin_rows: &builtins,
        };
        let composition = self
            .values
            .compose(&item_inputs, memory)
            .or_decline(R::MaterialValues)?;
        // A changed binding applies the primary material state with the window's render mode
        // (`scene-plan.md` §5 step 3, `main-group-transitions.md`, "Per primary material").
        if composition.action != BindingAction::Unchanged {
            let mode = u32::try_from(self.pass_sources.render_mode)
                .map_err(|_| missing(R::MaterialValues, "negative render mode"))?;
            primary(&mut self.pipeline, source.flags, source.alpha, mode)
                .or_decline(R::MaterialValues)?;
        }

        // Shader controls for an untextured item (`scene-plan.md` §6) and its raster state
        // (§5 step 9).
        let controls = scene_plan::shader_controls(
            &self.pipeline,
            &self.units,
            0,
            self.window.sample_grid,
            self.source_colour_format(),
            self.window.alpha_window_tail,
            0,
            &alpha_reference,
        )
        .or_decline(R::Programs)?;
        let raster = complete_raster(&self.pipeline)?;

        let chain = partition_chain(memory, first, self.window.budgets.partitions)
            .or_decline(R::Geometry)?;
        for (ordinal, partition) in chain.iter().enumerate() {
            self.draw_partition(
                builder,
                assembler,
                PartitionDraw {
                    item,
                    ordinal,
                    group,
                    source,
                    mbi: &mbi,
                    transform: &transform,
                    partition,
                    palette_base,
                    technique: &technique,
                    controls: &controls,
                    raster,
                },
            )
            .map_err(|d| d.at_partition(ordinal))?;
        }
        Ok(())
    }

    /// One partition's draw (`scene-plan.md` §8).
    fn draw_partition(
        &mut self,
        builder: &mut SceneBuilder,
        assembler: &mut PacketAssembler<OwnedDraw>,
        d: PartitionDraw<'_>,
    ) -> Result<(), MainDecline> {
        let memory = self.window.memory;
        let streams = read_partition_streams(
            memory,
            d.partition,
            &StreamBases {
                palette_base: d.palette_base,
                extra_stream: 0,
                environment: 0,
            },
            self.window.budgets.stream_bytes,
        );
        let geometry: PartitionGeometry =
            decode_partition(d.partition, &streams).or_decline(R::Geometry)?;
        let selector = geometry.configuration.output_selector;
        let core_outputs = if selector <= 3 {
            builtin_output_bindings(selector).or_decline(R::Geometry)?
        } else {
            let layout = streams.slot(slot::OUTPUT_LAYOUT).or_decline(R::Geometry)?;
            decode_output_bindings(&layout.bytes).or_decline(R::Geometry)?
        };
        let outputs: Vec<VertexBinding> = core_outputs
            .iter()
            .map(|b| VertexBinding {
                declaration: b.declaration as u32,
                semantic: b.semantic as u32,
                slot: b.slot as u32,
                format: b.format as u32,
                components: b.components as u32,
            })
            .collect();

        let key = DeformationKey {
            cohort: self.window.source.cohort,
            item: d.item as u32,
            partition: d.ordinal as u32,
        };
        let shared = self.deform(&d, &geometry, &streams, key)?;

        let mut draw = VertexDraw {
            output_bindings: Some(outputs),
            auxiliary: Some(AuxiliarySet::default()),
            primary: geometry.primary.attribute_list(),
            secondary: geometry.secondary.attribute_list(),
            positions: &geometry.positions,
            raw_indices: &geometry.indices,
            direct: None,
            group_zero: Prepared::Absent,
            non_instanced: Prepared::Absent,
        };
        let geometry_mode = self.pass.mode() | if d.source.flags & 1 != 0 { 0x20 } else { 0 };
        let skinned_rows: [Vec<[u32; 4]>; 3];
        match shared.as_deref() {
            None => {}
            Some(Ok(Deformed::GroupZero(out))) => {
                draw.group_zero = Prepared::Present(GroupZeroPreparation {
                    positions: &out.positions,
                    indices: &out.indices,
                    colours: &out.colours,
                    auxiliary: AuxiliarySet::default(),
                    gpu: None,
                });
            }
            Some(Ok(Deformed::Ripple(out))) => {
                draw.non_instanced = Prepared::Present(NonInstancedPreparation {
                    positions: &out.positions,
                    normals: &out.normals,
                    weights: &out.weights,
                    tangents: out.tangents.as_deref(),
                    mesh_group: d.group,
                    geometry_mode,
                    static_facts: Some(StaticSourceFacts {
                        configuration_byte6: geometry.configuration.bytes[6],
                        palette_controls: [
                            d.partition.control(slot::PALETTE_0),
                            d.partition.control(slot::PALETTE_1),
                        ],
                    }),
                });
            }
            Some(Ok(Deformed::Skinned(out))) => {
                // `vertex-inputs.md`: a skinning result packs as a non-instanced preparation
                // with skinned positions, normals and tangents.
                let bits = |rows: &[[f32; 4]]| -> Vec<[u32; 4]> {
                    rows.iter().map(|r| r.map(f32::to_bits)).collect()
                };
                skinned_rows = [
                    bits(&out.positions),
                    bits(&out.normals),
                    bits(&out.tangents),
                ];
                draw.non_instanced = Prepared::Present(NonInstancedPreparation::skinned(
                    &skinned_rows[0],
                    &skinned_rows[1],
                    &skinned_rows[2],
                    geometry_mode,
                ));
            }
            Some(Ok(Deformed::GroupZeroGpu(_))) => {
                return Err(missing(
                    R::UnsupportedGeometry,
                    "GPU group-zero preparation",
                ));
            }
            Some(Err(error)) => {
                return Err(MainDecline::new(
                    R::DeformationRefused,
                    format!("{error:?}"),
                ));
            }
        }

        // Programs with this item's values and this draw's arrays (`program-compilation.md`).
        let array_mask = effective_array_mask(&draw).or_decline(R::VertexInputs)?;
        let mut shader_controls = d.controls.controls.clone();
        shader_controls.enabled_arrays = array_mask;
        let (scale, offset) = shader_viewport(&self.main_viewport);
        let pair = self
            .compiler
            .compile(
                d.technique,
                Variant::Source,
                &shader_controls,
                &EffectiveValues {
                    vertex_bank: (0..512).map(|r| self.values.bank.row(r)).collect(),
                    viewport_scale: scale,
                    viewport_offset: offset,
                    current: self.values.current,
                    fragment_writes: self.values.fragment_writes.clone(),
                    alpha_window: d.controls.alpha_constant,
                },
            )
            .or_decline(R::Programs)?;
        let required = pair.required_arrays(array_mask).or_decline(R::Programs)?;
        let packed = pack_vertex_inputs(&draw, required, self.window.budgets.vertex_bytes)
            .or_decline(R::VertexInputs)?;
        // A packet draw has non-empty vertex and index ranges, and its pipeline's vertex stride
        // is 4..=2048 bytes in steps of 4; a program that reads no vertex array has no such
        // layout.
        if packed.indices.is_empty() || packed.vertices.is_empty() {
            return Err(missing(R::Packet, "empty draw"));
        }
        if !(4..=MAX_VERTEX_STRIDE).contains(&packed.stride) || !packed.stride.is_multiple_of(4) {
            return Err(MainDecline::new(
                R::Packet,
                format!("vertex stride {} outside the packet's range", packed.stride),
            ));
        }
        // Reflected attributes only (`program-compilation.md`, "Packet vertex attributes").
        let attributes = packed
            .attributes
            .iter()
            .map(|&(location, offset)| VertexAttribute {
                location,
                format: 4,
                offset,
                reserved: 0,
            })
            .collect();
        let pipeline = add_pipeline(
            builder,
            &pair,
            &[],
            packed.stride,
            attributes,
            (
                self.main_binding.colour_format,
                self.main_binding.depth_format,
            ),
            d.raster,
        );
        let vb = builder.add_buffer(OwnedBuffer::Bytes(packed.vertices.clone()));
        let ib = builder.add_buffer(OwnedBuffer::Bytes(ne(&packed.indices)));
        let buffers = uniforms(builder, &pair);
        assembler
            .add_draw(OwnedDraw {
                source_item: d.item as u64,
                source_partition: d.ordinal as u64,
                obligations: 0,
                pipeline,
                index_count: packed.indices.len() as u32,
                vertices: (vb, 0, packed.vertices.len() as u64),
                indices: (ib, 0, 4 * packed.indices.len() as u64),
                buffers,
                textures: Vec::new(),
            })
            .or_decline(R::Packet)
    }

    /// The item's shared deformation, through the store so the depth pre-pass receives the same
    /// result (`behavior-integration.md`). `None` for undeformed static geometry.
    fn deform(
        &mut self,
        d: &PartitionDraw<'_>,
        geometry: &PartitionGeometry,
        streams: &PartitionStreams,
        key: DeformationKey,
    ) -> Result<Option<crate::deformation::Shared>, MainDecline> {
        let memory = self.window.memory;
        let bank = |semantic: u8| match geometry.lookup(semantic) {
            Lookup::Found(rows) => Ok(rows),
            other => Err(MainDecline::new(
                R::Geometry,
                format!("semantic {semantic}: {other:?}"),
            )),
        };
        let mbi = d.mbi;
        let transform = d.transform;
        let partition = d.partition;
        let material_flags = d.source.flags;
        let material_rows = || -> Result<[[u32; 4]; 3], MainDecline> {
            let mut rows = [[0u32; 4]; 3];
            for (r, row) in rows.iter_mut().enumerate() {
                for (l, lane) in row.iter_mut().enumerate() {
                    *lane = checked_be(&d.source.material, 16 * r + 4 * l, R::MaterialValues)?;
                }
            }
            Ok(rows)
        };
        let object: [u32; 8] = std::array::from_fn(|i| be(transform, 4 * i));
        let budget = self.window.budgets.deformation_vertices;
        match (d.group, d.source.geometry) {
            (0, GeometrySource::GroupZero { .. }) => {
                // `group-zero-deformation.md`.
                let colour_frequency = be(&d.source.mesh, 0x34) & 0xffff;
                let instance_location = be(transform, 0x60);
                admit_group_zero(&GroupZeroAdmission {
                    draw_batch_byte0: mbi[0],
                    pass_control: self.pass.control(),
                    pass_mode: self.pass.mode(),
                    pass_workers: self.pass.workers(),
                    material_flags,
                    output_selector: geometry.configuration.output_selector,
                    instance_count: transform[0x6c],
                    instance_location,
                    auxiliary_slot12: false,
                    colour_frequency,
                    batch_max: partition.batch_max(),
                })
                .or_decline(R::DeformationRefused)?;
                let count = transform[0x6c] as usize;
                let instances = read_instance_rows(
                    memory,
                    self.pass_sources.geometry_base(),
                    instance_location,
                    count,
                )
                .or_decline(R::DeformationRefused)?;
                let entries = required_pool_length(
                    count as u64,
                    geometry.vertex_count as u64,
                    colour_frequency as u64,
                    partition.batch_max() as u64,
                );
                let entries = usize::try_from(entries)
                    .map_err(|_| missing(R::DeformationRefused, "colour pool length"))?;
                let pool = read_colour_pool(
                    memory,
                    self.window.address_map,
                    be(transform, 0x64),
                    entries,
                )
                .or_decline(R::DeformationRefused)?;
                let environment = self.pass.word(0x238);
                let rows = read_exact(
                    memory,
                    environment.wrapping_add(0x10),
                    64,
                    R::DeformationRefused,
                )?;
                let environment: [[u32; 4]; 4] =
                    std::array::from_fn(|r| std::array::from_fn(|l| be(&rows, 16 * r + 4 * l)));
                let material = material_rows()?;
                let inputs = GroupZeroInputs {
                    wind: self.pass.wind(),
                    material: [material[0], material[1]],
                    object,
                    fade: [be16(transform, 0x68), be16(transform, 0x6a)],
                    environment,
                    instances: &instances,
                    colour_frequency,
                    batch_max: partition.batch_max(),
                    colour_pool: &pool,
                    positions: bank(1)?,
                    normals: bank(2)?,
                    weights: bank(9)?,
                    indices: &geometry.indices,
                };
                Ok(Some(
                    self.store
                        .prepare(key, || group_zero(&inputs, budget as u64)),
                ))
            }
            (4, GeometrySource::Static { .. }) => {
                // `noninstanced-deformation.md`.
                admit_noninstanced(&DeformationAdmission {
                    mesh_group: d.group as u16,
                    draw_batch_byte0: mbi[0],
                    pass_address: self.window.pass,
                    draw_batch_byte18: mbi[0x18],
                    draw_batch_byte1b: mbi[0x1b],
                    palette_lengths: [
                        partition.control(slot::PALETTE_0),
                        partition.control(slot::PALETTE_1),
                    ],
                    pass_mode: self.pass.mode(),
                    pass_workers: self.pass.workers(),
                    material_flags,
                    has_tangents: matches!(geometry.lookup(3), Lookup::Found(_)),
                })
                .or_decline(R::DeformationRefused)?;
                let inputs = DeformationInputs {
                    group: d.group,
                    wind: self.pass.wind(),
                    material: material_rows()?,
                    origin: std::array::from_fn(|i| be(transform, 0x10 + 4 * i)),
                    positions: bank(1)?,
                    normals: bank(2)?,
                    weights: bank(9)?,
                    tangents: Some(bank(3)?),
                };
                Ok(Some(
                    self.store.prepare(key, || noninstanced(&inputs, budget)),
                ))
            }
            (11, GeometrySource::Skinned { .. }) => {
                // `skinning-deformation.md`.
                let configuration = streams.slot(slot::CONFIGURATION).or_decline(R::Geometry)?;
                let location = admit_skinning(&SkinningAdmission {
                    mesh_group: d.group as u16,
                    draw_batch_byte0: mbi[0],
                    mesh_flags: be(&d.source.mesh, 0x9c),
                    object_byte_6f: transform[0x6f],
                    material_flags,
                    pass_address: self.window.pass,
                    draw_batch_byte18: mbi[0x18],
                    draw_batch_byte1b: mbi[0x1b],
                    draw_batch_palette: be(mbi, 20),
                    pass_mode: self.pass.mode(),
                    pass_workers: self.pass.workers(),
                    configuration: configuration.bytes.clone(),
                    segment_offsets: partition.palette_offsets(),
                    segment_lengths: [
                        partition.control(slot::PALETTE_0),
                        partition.control(slot::PALETTE_1),
                    ],
                })
                .or_decline(R::DeformationRefused)?;
                let segment = |s: usize| streams.slot(slot::PALETTE_0 + s).or_decline(R::Geometry);
                let segments = [segment(0)?, segment(1)?];
                // The admission's palette segments are the slot-3 and slot-4 reads.
                for (s, read) in segments.iter().enumerate() {
                    if location.segments[s] != (read.address, read.bytes.len() as u32) {
                        return Err(missing(R::Association, "palette segment"));
                    }
                }
                let influences = streams.slot(slot::INFLUENCES).or_decline(R::Geometry)?;
                let f = |rows: &[[u32; 4]]| -> Vec<[f32; 4]> {
                    rows.iter().map(|r| r.map(f32::from_bits)).collect()
                };
                let (p, n, t) = (f(bank(1)?), f(bank(2)?), f(bank(3)?));
                let inputs = SkinningInputs {
                    segments: [&segments[0].bytes, &segments[1].bytes],
                    influences: &influences.bytes,
                    positions: &p,
                    normals: &n,
                    tangents: &t,
                    object,
                };
                Ok(Some(self.store.prepare(key, || skinned(&inputs, budget))))
            }
            (0 | 3 | 4 | 11, other) => Err(MainDecline::new(
                R::UnsupportedGeometry,
                format!("group {} with {other:?}", d.group),
            )),
            (_, GeometrySource::Static { .. }) => Ok(None),
            (group, other) => Err(MainDecline::new(
                R::UnsupportedGeometry,
                format!("group {group} with {other:?}"),
            )),
        }
    }
}

/// One partition's inputs.
struct PartitionDraw<'a> {
    item: usize,
    ordinal: usize,
    group: u32,
    source: &'a ItemSources,
    mbi: &'a [u8; 32],
    transform: &'a [u8; TRANSFORM_BYTES],
    partition: &'a PartitionRecord,
    palette_base: u32,
    technique: &'a TechniqueSource,
    controls: &'a scene_plan::ControlsWithAlpha,
    raster: RasterState,
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn declines_name_their_context() {
        let decline = MainDecline::new(R::Geometry, "semantic 1")
            .at_partition(2)
            .at_item(5)
            .at_item(7);
        assert_eq!((decline.item, decline.partition), (Some(5), Some(2)));
        assert_eq!(
            decline.to_string(),
            "Main declined (Geometry, item 5, partition 2): semantic 1"
        );
    }

    #[test]
    fn checked_words_refuse_short_copies() {
        let bytes = [0u8, 0, 0, 7, 1];
        assert_eq!(checked_be(&bytes, 0, R::MaterialValues), Ok(7));
        assert_eq!(
            checked_be(&bytes, 2, R::MaterialValues).unwrap_err().reason,
            R::MaterialValues
        );
        assert!(checked_be(&bytes, usize::MAX - 1, R::MaterialValues).is_err());
    }
}
