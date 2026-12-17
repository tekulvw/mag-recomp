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
//! - the lighting producer, when the window asks for it ([`WindowProducers::lighting`], the
//!   lab-only retail 2.12 window): its producer texture bindings, an ABI5 depth-colour step for
//!   each depth-classified texture it samples, and its one or two passes (`main-lighting.md`, "In
//!   a packet"; `main-producer-inputs.md`, "Producer texture bindings"; `depth-as-colour.md`);
//! - the quincunx resolve and the depth downsample at the group-15 events, when the window asks
//!   for them ([`WindowProducers::group_fifteen`]): their passes, the resolve's partner surface as
//!   the new current Main surface, so later Main passes attach it (`main-quincunx.md`,
//!   `main-downsample.md`, "In a packet");
//! - the fog producer, when the window names where its prepared rows come from
//!   ([`WindowProducers::fog`]; the 2.12 window recovers them from the group-13 setup bank): its
//!   one or two passes, a colour snapshot for a draw that samples the surface it writes, and the
//!   restore of the current surface (`main-fog.md`, "In a packet"; `colour-snapshot.md`);
//! - prepared items of every group, with static, group-0 (`group-zero-deformation.md`), group-4
//!   (`noninstanced-deformation.md`) and group-11 (`skinning-deformation.md`) geometry, and
//!   group-3 wind with the game's wind values when the window asks for it
//!   ([`MainWindow::group_three_wind`], the lab-only retail 2.12 window;
//!   `noninstanced-deformation.md`, "Group 3 with the game's wind values"), one draw per
//!   partition;
//! - material texture binding (`scene-plan.md` §5 steps 3–5 and §7) and the textures of each
//!   draw (§8 step 6), when the caller supplies the item's texture sources and their images
//!   through [`MainTargets`]: units decode, sample and remap by `texture-unit-controls.md`, and
//!   the packet de-duplicates views and samplers.
//!
//! Declined:
//! - the lighting, fog and group-15 producers when the window does not ask for them (with bank
//!   zero disabled the group-15 producers do nothing either way), and update-only observation. Their events are validated against the setup
//!   references and the generation guard first, so a disabled flag makes them no-ops
//!   (`main-effects.md`, "Producer events");
//! - an item that samples a texture unit when the caller supplied no texture sources for it or
//!   for an earlier item ([`MainDeclineReason::TexturedMaterial`]): the guest texture records are
//!   build-specific (retail 2.12: `material-textures.md`), so this module never reads them; the
//!   caller does, through [`MainTargets::item_textures`];
//! - a sampled unit without an image, with a depth-classified request, with a packet image format
//!   outside the planner's list, or with controls the planner or the native sampler refuses;
//! - direct geometry, group-3 wind when the window does not ask for it, and any other
//!   deformation this module does not run
//!   ([`geometry_support`]). Under the lab diagnostic [`MainWindow::omit_unsupported_geometry`]
//!   such an item is left out instead: its state effects apply, it adds no draw, and the packet
//!   declares it as an unresolved item ([`MainPacket::omitted`]; `scene-plan.md`, "Omitted
//!   items");
//! - every refusal of a behaviour reader, of a deformation's admission or of the deformation;
//! - draws the packet cannot express: empty vertex or index ranges, or a vertex stride outside
//!   4..=2048 bytes.
//!
//! Texture images come only from the caller ([`MainTargets::texture_image`]), by the exact
//! provenance of the bound descriptor; the builder never invents one. An item whose texture
//! sources the caller does not supply keeps the carried units and attribute-6 value unchanged,
//! and every later item that samples a unit declines, because the units that item would have
//! bound are unknown.
//!
//! The [`DeformationStore`] and the [`ProgramCompiler`] belong to the caller, so prepared
//! deformations (shared with the depth pre-pass) and compiled programs persist across frames.
//! The caller clears the store at the end of each window.

use crate::abi::{
    BindingLayoutRecord, DIMENSION_2D, DIMENSION_CUBE, LANGUAGE_HLSL, OwnedBuffer, OwnedDraw,
    OwnedImage, OwnedPipeline, OwnedProgram, PipelineRecord, SceneBuilder, TextureSlotRecord,
    packet_viewport,
};
use crate::cohort::{MaterialEntry, cohort_header, traversal_items};
use crate::deformation::{
    DeformationKey, DeformationStore, Prepared as Deformed, game_wind, group_zero, noninstanced,
    skinned,
};
use crate::packet::{CallerWork, PacketAssembler, PassSource};
use crate::programs::{alpha_reference, program_usage};
use mag_render_abi::packet::{
    DEPTH_COLOUR_NORMALISED, DEPTH_COLOUR_PACKED_Z24S8, ImageView, RasterState, Sampler, Viewport,
};
use mag_render_abi::{TextureLayout, VertexAttribute};
use mag_render_adapter_core::cohort::OwnedVisibilityCohort;
use mag_render_adapter_core::geometry_bindings::{builtin_output_bindings, decode_output_bindings};
use mag_render_adapter_core::material_programs::{
    FragmentSourceReference, ProgramBudget, decode_fragment_program_source,
    decode_technique_programs, decode_vertex_program_source,
};
use mag_render_behavior::downsample::{DepthImageInfo, downsample};
use mag_render_behavior::effects::{
    self, LoadOp, ModuleConstants, Routed, SurfaceBinding, consistent_binding,
};
use mag_render_behavior::finish::{CarriedState, FinishSources, finish};
use mag_render_behavior::fog::{CurrentSurface, FogProducerInputs, run_fog};
use mag_render_behavior::fog_bank::{FogProgram, check_against_bank, recover_fog_rows};
use mag_render_behavior::fog_values::{
    FogValueInputs, PreparedFogRows, acquire_fog_camera_with_layout, fog_values,
};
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
use mag_render_behavior::guest::{GuestMemory, SourceError};
use mag_render_behavior::lighting::run_lighting;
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
use mag_render_behavior::pass_layout::PassLayout;
use mag_render_behavior::producer::{
    ImageInfo, ProducerDraw, ProducerResources, ProgramUsage, TargetInfo,
};
use mag_render_behavior::producers::{
    DEFAULT_READ_BUDGET, GenerationSource, ProducerInputs, ProducerLayout, RendererObject,
    acquire_with_layout,
};
use mag_render_behavior::producers::{FragmentProgramFile, ProgramPair, VertexProgramObject};
use mag_render_behavior::program_compilation::{
    CompiledPair, EffectiveValues, ProgramCompiler, ProgramTranslator, ShaderControls,
    TechniqueSource, Variant,
};
use mag_render_behavior::quincunx::quincunx;
use mag_render_behavior::raster::{
    BlendConstant, KNOWN_ALL, RasterDrawInputs, Topology, translate,
};
use mag_render_behavior::rsx_location::{RsxAddressMap, read_rsx_location};
use mag_render_behavior::scene_plan::{
    self, Attribute6Source, BindingPayload, CpuImage, CpuImageError, DrawImage, ImageFormat,
    MainPlanStats, PacketContext, PacketImage, PacketImageBinding, PlanError, PlanStep,
    ProducerEvent, Selection, SetupReferences, SourceIdentity, TextureBindingRequest, UnitState,
    attribute6_view, bind, bind_packet_image, check_association, draw_textures, traverse,
};
use mag_render_behavior::setup::{
    MAIN_BANK_BRANCH_BUDGET, MAIN_BANK_WORD_BUDGET, MainSetupRecord, PipelineState, copy_setup_bank,
};
use mag_render_behavior::skinning::{SkinningAdmission, SkinningInputs, admit_skinning};
use mag_render_behavior::surfaces::{
    BindingSource, DepthPlaneKind, DepthSource, NativeViewport, ProducerBindingPlan,
    ProducerTextureRequest, SelectedSurface, SourceViewport, SurfaceRecord, ViewportConstants,
    lighting_requests, map_viewport, plan_producer_bindings, select, source_viewport,
    table_position,
};
use mag_render_behavior::texture::{
    DecodedUnit, TextureUnitRecord, decode, native_sampler, view_parameters,
};
use mag_render_behavior::transitions::{TransitionSources, primary, transition, water_rows};
use mag_render_behavior::vertex_inputs::{
    AuxiliarySet, GroupZeroPreparation, NonInstancedPreparation, Prepared, StaticSourceFacts,
    VertexBinding, VertexDraw, effective_array_mask, pack_vertex_inputs,
};
use std::fmt;

// --- Inputs -----------------------------------------------------------------------------------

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

/// The caller's images: attachments for the renderer's surface table and, optionally, the
/// material texture sources of each item and their images.
///
/// `bind` adds the images the window draws into (and samples from) to `builder`, sets
/// `builder.output_image`, and returns one [`SurfaceBinding`] per surface record the frame may
/// touch (`main-effects.md`, "Supplied associations"). `main` is the Main target. The builder
/// never invents a guest image: every attachment and texture image comes from here.
///
/// The two texture methods have defaults that supply nothing, so a plain closure is a valid
/// implementation; with them, every item that samples a texture unit declines.
pub trait MainTargets {
    fn bind(
        &mut self,
        builder: &mut SceneBuilder,
        renderer: &RendererObject,
        main: &SelectedSurface,
    ) -> Result<Vec<SurfaceBinding>, String>;

    /// The texture sources of one prepared item (`scene-plan.md`, "Material sources":
    /// ordinary texture bindings, producer texture bindings and the attribute-6 source), asked
    /// once per prepared item in plan order. `None`: not supplied. `Some(Err)`: the caller could
    /// not produce them, and the window declines.
    ///
    /// The guest records these come from are outside `material-sources.md`: the build's own
    /// specification names them (retail 2.12: `material-textures.md`), and the caller reads them
    /// through `inputs.memory`, the window's own copy.
    fn item_textures(
        &mut self,
        inputs: &ItemTextureInputs<'_>,
    ) -> Option<Result<ItemTextureSources, String>> {
        let _ = inputs;
        None
    }

    /// The packet image of one bound descriptor, looked up by its exact provenance (guest
    /// descriptor address and the eight words, whose format word carries the location), or
    /// `None` when the caller has none. The image must already be in `builder` (the caller may
    /// add it now). Nothing near a match may stand in for it.
    fn texture_image(
        &mut self,
        builder: &mut SceneBuilder,
        request: &TextureRequest,
    ) -> Option<u32> {
        let _ = (builder, request);
        None
    }

    /// The packet image of a depth plane a producer samples through a derived colour image
    /// (`main-producer-inputs.md`, "Producer texture bindings") when no bound surface record
    /// owns it: the shadow map lighting's unit 1 names, or the downsample record's plane. The
    /// image must already be in `builder` (the caller may add it now), with a depth packet
    /// format (2, 15 or 16) and at least the plane's size. `None`: the caller has none, and the
    /// producer that samples it declines.
    fn depth_plane_image(
        &mut self,
        builder: &mut SceneBuilder,
        request: &DepthPlaneRequest,
    ) -> Option<u32> {
        let _ = (builder, request);
        None
    }
}

/// A request for the packet image of a depth plane a producer texture names.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct DepthPlaneRequest {
    pub unit: u32,
    /// The guest address of the producer's descriptor.
    pub address: u32,
    pub descriptor: [u32; 8],
    /// The plane, from the descriptor's depth classification. Its size is the descriptor's
    /// `IMAGE_RECT`; the plane is Z24S8 (`main-producer-inputs.md`, "Depth classification of the
    /// lighting source").
    pub plane: DepthSource,
}

/// What [`MainTargets::item_textures`] may read for one prepared item.
#[derive(Clone, Copy)]
pub struct ItemTextureInputs<'a> {
    /// The item's ordinal in the window's cohort.
    pub item: usize,
    pub source: &'a ItemSources,
    /// The item record.
    pub mbi: &'a [u8; 32],
    /// The Main pass object.
    pub pass: u32,
    /// The window's view of the caller's owned copy, never live memory.
    pub memory: &'a dyn GuestMemory,
}

/// One texture binding of an item's material (`scene-plan.md` §7).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct MaterialTextureBinding {
    /// The fragment texture unit; 16 or more is refused by the binding.
    pub unit: u32,
    pub selection: Selection,
    /// The guest address of the descriptor (its provenance).
    pub address: u32,
    /// The compact descriptor `w[0..7]` (`texture-unit-controls.md`).
    pub descriptor: [u32; 8],
    /// The border colour inherited with the binding, if any.
    pub inherited_border: Option<u32>,
}

/// An item's texture sources (`scene-plan.md`, "Material sources").
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ItemTextureSources {
    /// Bound in record order when the item's binding action is not "unchanged" (§5 step 3).
    pub ordinary: Vec<MaterialTextureBinding>,
    /// Always bound (§5 step 4).
    pub producer: Vec<MaterialTextureBinding>,
    /// The geometry attribute-6 source, or the reason it was refused (§5 step 5).
    pub attribute6: Result<Attribute6Source, String>,
}

/// A request for the packet image of one bound descriptor.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct TextureRequest {
    pub unit: u32,
    pub selection: Selection,
    /// The guest address of the descriptor.
    pub address: u32,
    pub descriptor: [u32; 8],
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

/// Where a window's Main setup record comes from.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum MainSetupSource {
    /// Retail v1.0: the 160-byte record at this guest address, read from the window's memory.
    Record(u32),
    /// A record the caller decoded from its build's own sources (retail 2.12:
    /// `setup::V212MainSetup`), with the depth-bounds range that build's group transitions use.
    Decoded {
        record: MainSetupRecord,
        bounds_range: [u32; 2],
    },
}

/// One owned Main source window.
pub struct MainWindow<'a> {
    /// A view over the caller's owned copy of guest memory, never live memory (for example a
    /// [`SnapshotMemory`](crate::SnapshotMemory)).
    pub memory: &'a dyn GuestMemory,
    /// The table-of-contents base the producer inputs are read from (`material-producers.md`).
    pub toc: u32,
    /// Where the window's build keeps the producer inputs: `producers::RETAIL_V1`, or
    /// `producers::RETAIL_V212` for the lab-only 2.12 window.
    pub producer_layout: &'a ProducerLayout,
    /// The Main pass object.
    pub pass: u32,
    /// Where the window's build keeps the pass-record fields: `pass_layout::RETAIL_V1`, or
    /// `pass_layout::RETAIL_V212` for the lab-only 2.12 window.
    pub pass_layout: &'a PassLayout,
    /// The Main setup record (`material-setup.md`).
    pub setup: MainSetupSource,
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
    /// The producer-generation flag the caller observed (`main-effects.md`, "Generation guard"),
    /// for a build whose flag is supplied (`GenerationSource::Supplied`, retail v1.0). A build
    /// that reads it from the renderer (`GenerationSource::RendererSelection`, retail 2.12) takes
    /// it from the window's producer inputs, and a supplied value is refused.
    pub generation: Option<u32>,
    /// Words 1..3 of the fragment alpha constant (`scene-plan.md`, "Plan inputs").
    pub alpha_window_tail: [u32; 3],
    pub budgets: MainBudgets,
    /// The producers the builder runs for this window; every other routed producer event
    /// declines ([`MainDeclineReason::UnsupportedProducerEvent`]).
    pub producers: WindowProducers,
    /// Lab diagnostic, off by default: an item whose geometry this builder cannot produce
    /// (direct geometry, or a group and geometry source without a preparation here; see
    /// [`geometry_support`]) is left out of the packet instead of declining the window. Its state
    /// effects still apply, so the items after it plan as they would; it adds no draw, and the
    /// packet declares it as an unresolved item ([`OBLIGATION_OMITTED_GEOMETRY`]). The packet
    /// then draws an incomplete Main (`scene-plan.md`, "Omitted items").
    pub omit_unsupported_geometry: bool,
    /// Whether the builder runs group-3 wind with the game's wind values
    /// (`noninstanced-deformation.md`, "Group 3 with the game's wind values"): the lab-only
    /// retail 2.12 window does, because its Main tests group 3 for depth equality against the
    /// original depth pass, which uses those values. Otherwise a group-3 item with static
    /// geometry declines ([`MainDeclineReason::UnsupportedGeometry`]).
    pub group_three_wind: bool,
}

/// The unresolved obligation an omitted item carries in the packet (`scene-plan.md`, "Omitted
/// items"): its geometry was not produced.
pub const OBLIGATION_OMITTED_GEOMETRY: u64 = 1 << 32;

/// An item left out of the packet under [`MainWindow::omit_unsupported_geometry`].
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct OmittedItem {
    /// The cohort item.
    pub item: usize,
    /// The decline it would have caused: [`MainDeclineReason::DirectGeometry`] or
    /// [`MainDeclineReason::UnsupportedGeometry`].
    pub reason: MainDeclineReason,
}

/// The producers a window runs beyond the stencil mask and the group-12 setup.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct WindowProducers {
    /// The lighting producer (`main-lighting.md`) at initial slot 1: the lab-only retail 2.12
    /// window runs it.
    pub lighting: bool,
    /// The fog producer (`main-fog.md`) at the group-13 event, with the source of its prepared
    /// rows (`main-fog-values.md`). `None`: the event declines.
    pub fog: Option<FogRowSource>,
    /// The quincunx resolve and the depth downsample (`main-quincunx.md`, `main-downsample.md`)
    /// at the group-15 events. Without them those events decline while bank zero is enabled.
    pub group_fifteen: bool,
}

/// Where the fog producer's prepared rows come from (`main-fog-values.md`, "Prepared rows").
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum FogRowSource {
    /// Rows the caller observed.
    Supplied(PreparedFogRows),
    /// The group-13 setup bank the window's I/O map reaches, with the computed values checked
    /// against it (`main-fog-values.md`, "Prepared rows on retail 2.12").
    GroupThirteenBank,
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
    /// The items left out under [`MainWindow::omit_unsupported_geometry`], in plan order.
    pub omitted: Vec<OmittedItem>,
}

impl fmt::Debug for MainPacket {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("MainPacket")
            .field("passes", &self.builder.passes.len())
            .field("items", &self.builder.items.len())
            .field("stats", &self.stats)
            .field("last_group", &self.last_group)
            .field("omitted", &self.omitted.len())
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
    /// The item's fragment program samples texture units, and the caller supplied no texture
    /// sources for it or for an earlier prepared item, so the units are unknown.
    TexturedMaterial,
    /// The caller could not produce an item's texture sources.
    TextureSources,
    /// A texture binding or the attachment of its packet image failed (`scene-plan.md` §7).
    MaterialTexture,
    /// A sampled unit has no image: the caller has none for its provenance, or the unit carries
    /// words no binding of this window associated with an image.
    TextureImageUnavailable,
    /// A sampled unit's request is depth-classified: a depth descriptor format (`0x90..=0x93`)
    /// or a depth packet image (formats 2, 15 and 16).
    DepthTexture,
    /// A sampled unit's packet image has a format outside the planner's list (`scene-plan.md`
    /// §8 step 6).
    UnsupportedTextureFormat,
    /// The planner refuses a sampled unit's controls: disabled, alpha kill or a dimension other
    /// than 2 (`scene-plan.md` §6).
    UnsupportedTexture,
    /// A sampled unit fails to decode, or its native sampler is refused
    /// (`texture-unit-controls.md`).
    TextureSampler,
    /// The item's attribute-6 source was refused (`scene-plan.md` §5 step 5).
    GeometryCurrentSix,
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

/// One fragment texture: its unit, packet image format and view dimension.
#[derive(Clone, Copy)]
struct SampledUnit {
    unit: u32,
    format: u32,
    dimension: u32,
}

/// Adds the compiled programs and a pipeline. The fragment program declares exactly the sampled
/// units, each with texture slot = sampler slot = unit, and the pipeline has one fragment
/// texture layout per unit in the same slots (`scene-plan.md` §8 step 6,
/// `behavior-integration.md`, "`ProgramTranslator`"). Depth comparison happens in the shader, so
/// no layout compares (`texture-unit-controls.md`, "Native sampler").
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
                dimension: s.dimension,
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

// --- Texture units ----------------------------------------------------------------------------

/// Why a bound request has no packet image.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum ImageBlock {
    /// The caller has no image for the provenance.
    Unavailable,
    /// The descriptor format or the image's packet format is a depth format.
    Depth,
    /// The image's packet format is outside the planner's list.
    Format(u32),
}

/// One unit's image association, beside its carried words (`scene-plan.md`, "Initial state").
#[derive(Clone, Debug, Default)]
struct UnitImage {
    cpu_image: Option<Result<CpuImage, CpuImageError>>,
    packet_image: Option<PacketImageBinding>,
    selection: Option<Selection>,
    /// Why the last binding of the unit has no image, with the descriptor it bound.
    blocked: Option<(ImageBlock, [u32; 8])>,
}

/// Packet image format codes a draw may sample (`scene-plan.md` §8 step 6).
fn sampled_format(code: u32) -> Option<ImageFormat> {
    Some(match code {
        1 => ImageFormat::Rgba8,
        4 => ImageFormat::R8,
        5 => ImageFormat::Rg8,
        6 => ImageFormat::Bc1,
        7 => ImageFormat::Bc2,
        8 => ImageFormat::Bc3,
        9 => ImageFormat::R16,
        10 => ImageFormat::Rg16,
        11 => ImageFormat::Rgba16f,
        12 => ImageFormat::Rgba32f,
        13 => ImageFormat::R32f,
        14 => ImageFormat::Rg16f,
        _ => return None,
    })
}

/// Packet depth formats: D32, D24S8 and D32S8 (`main-producer-inputs.md`, "Producer texture
/// bindings").
fn is_depth_packet_format(code: u32) -> bool {
    matches!(code, 2 | 15 | 16)
}

/// Whether a descriptor's format, without its linear and unnormalised bits, is a depth format
/// (`texture-unit-controls.md`, `base`; `scene-plan.md` §5, "texture capability").
fn is_depth_descriptor(descriptor: &[u32; 8]) -> bool {
    matches!((descriptor[1] >> 8) & 0x9f, 0x90..=0x93)
}

/// The linear bit of a descriptor's format byte (`texture-unit-controls.md`).
const LINEAR_FORMAT: u32 = 0x20;

/// The images and targets a producer asks for (`ProducerResources`), gathered before it runs.
#[derive(Default)]
struct PreparedResources {
    /// `(source address, descriptor, image)`: provenance-exact images.
    images: Vec<(u32, [u32; 8], ImageInfo)>,
    targets: Vec<(u32, TargetInfo)>,
    /// The current surface and the stand-in for its colour snapshot.
    snapshot: Option<(u32, ImageInfo)>,
}

impl ProducerResources for PreparedResources {
    fn image(&self, source_address: u32, descriptor: &[u32; 8]) -> Option<ImageInfo> {
        self.images
            .iter()
            .find(|(address, words, _)| *address == source_address && words == descriptor)
            .map(|(_, _, image)| *image)
    }

    fn target(&self, record_address: u32) -> Option<TargetInfo> {
        self.targets
            .iter()
            .find(|(address, _)| *address == record_address)
            .map(|(_, target)| *target)
    }

    fn colour_snapshot(&self, record_address: u32) -> Option<ImageInfo> {
        self.snapshot
            .filter(|(address, _)| *address == record_address)
            .map(|(_, image)| image)
    }
}

/// A packet image as a producer sees it.
fn image_info(builder: &SceneBuilder, image: u32) -> Option<ImageInfo> {
    let found = builder.images.get(image as usize)?;
    Some(ImageInfo {
        id: image,
        width: found.width,
        height: found.height,
        mip_count: found.mip_count,
        samples: found.samples,
        layers: found.layers,
        two_dimensional: found.dimension == DIMENSION_2D,
        depth: is_depth_packet_format(found.format),
    })
}

/// A bound surface as a producer sees it: the record's guest formats where the bound images can
/// hold them (colour by the runtime's format rule, Z24S8 only with a stencil-capable depth
/// image), otherwise 0, so the producer's target check refuses the binding.
fn target_info(binding: &SurfaceBinding, record: &SurfaceRecord) -> TargetInfo {
    let colour_format = match (binding.colour_format, record.colour_format()) {
        (1, 8) | (11, 11) | (12, 12) | (13, 13) => record.colour_format(),
        _ => 0,
    };
    let depth_format = match (
        binding.depth.is_some(),
        binding.depth_format,
        record.depth_format(),
    ) {
        (true, 15 | 16, 2) => 2,
        (true, 2 | 15 | 16, 1) => 1,
        _ => 0,
    };
    let (width, height) = binding.physical;
    TargetInfo {
        physical: binding.physical,
        colour_format,
        colour_image: binding.colour.map(|colour| ImageInfo {
            id: colour.image,
            width,
            height,
            mip_count: 1,
            samples: 1,
            layers: 1,
            two_dimensional: true,
            depth: false,
        }),
        colour_initialised: binding
            .colour
            .is_some_and(|colour| colour.load == LoadOp::Load),
        depth_format,
        depth_initialised: binding.depth_initialised,
        stencil_initialised: binding.stencil_initialised,
    }
}

/// The packet images as the planner's resolve check sees them. An image no draw may sample
/// keeps its index with zero samples, so it never resolves.
fn packet_images(images: &[OwnedImage]) -> Vec<PacketImage> {
    images
        .iter()
        .map(|image| PacketImage {
            format: sampled_format(image.format).unwrap_or(ImageFormat::Rgba8),
            samples: if sampled_format(image.format).is_some() {
                image.samples
            } else {
                0
            },
            depth: image.depth,
            dimension: image.dimension,
            layers: image.layers,
            mip_count: image.mip_count,
            width: image.width,
            height: image.height,
        })
        .collect()
}

/// One sampled unit of an item's draws: its view, native sampler and layout.
#[derive(Clone, Copy)]
struct ItemTexture {
    unit: u32,
    view: ImageView,
    dimension: u32,
    sampler: Sampler,
    format: u32,
}

/// The decline of a shader-controls refusal (`scene-plan.md` §6).
fn controls_decline(error: PlanError) -> MainDecline {
    let reason = match error {
        PlanError::Unsupported(
            "sampled disabled texture" | "texture alpha kill" | "texture dimension",
        ) => R::UnsupportedTexture,
        PlanError::Sampler(_) => R::TextureSampler,
        _ => R::Programs,
    };
    MainDecline::new(reason, format!("{error:?}"))
}

/// The decline of a texture-unit refusal by the planner.
fn texture_decline(unit: Option<u32>, error: PlanError) -> MainDecline {
    let reason = match &error {
        PlanError::Unsupported("producer texture requires native image")
        | PlanError::Source("texture image carry" | "texture payload") => {
            R::TextureImageUnavailable
        }
        PlanError::Unsupported(_) => R::UnsupportedTexture,
        PlanError::Sampler(_) => R::TextureSampler,
        _ => R::MaterialTexture,
    };
    match unit {
        Some(unit) => MainDecline::new(reason, format!("unit {unit}: {error:?}")),
        None => MainDecline::new(reason, format!("{error:?}")),
    }
}

// --- The window's fixed inputs ----------------------------------------------------------------

/// The pass object fields the plan reads (`material-values.md`, `main-group-transitions.md`,
/// the deformation specifications), at the window's pass layout. The whole record is read once.
struct PassObject {
    bytes: Vec<u8>,
    layout: PassLayout,
}

impl PassObject {
    fn word(&self, at: u32) -> u32 {
        be(&self.bytes, at as usize)
    }
    fn words<const N: usize>(&self, at: u32) -> [u32; N] {
        std::array::from_fn(|i| self.word(at + 4 * i as u32))
    }
    fn control(&self) -> u32 {
        self.word(self.layout.control)
    }
    fn mode(&self) -> u32 {
        self.word(self.layout.geometry_mode)
    }
    fn workers(&self) -> u32 {
        self.word(self.layout.workers)
    }
    fn wind(&self) -> [u32; 5] {
        self.words(self.layout.wind)
    }
    fn stencil_use(&self) -> bool {
        self.word(self.layout.stencil_use) >> 24 != 0
    }
    fn shader_packer(&self) -> bool {
        self.word(self.layout.shader_packer) != 0
    }
    fn environment(&self) -> u32 {
        self.word(self.layout.environment)
    }
    fn values(&self) -> PassValues {
        let l = &self.layout;
        PassValues {
            depth_anchor: self.word(l.depth_anchor),
            depth_scale: self.word(l.depth_scale),
            view: self.words(l.view),
            lane3: self.word(l.binding_lane3),
            distance_words: self.words(l.distance_words),
            parameter_column_base: self.word(l.parameter_column),
            control: self.control(),
        }
    }
}

/// Everything the walk shares.
struct Frame<'w, 'c, T: ProgramTranslator> {
    window: &'w MainWindow<'w>,
    inputs: ProducerInputs,
    /// The producer-generation flag: supplied, or read from the renderer
    /// ([`generation_flag`]).
    generation: Option<u32>,
    setup: MainSetupRecord,
    references: SetupReferences,
    pass: PassObject,
    pass_sources: PassSources,
    /// Transition sources with the event references cleared (`scene-plan.md` §4).
    walk_transitions: TransitionSources,
    finish_sources: FinishSources,
    bindings: Vec<SurfaceBinding>,
    main_surface: SelectedSurface,
    main_viewport: NativeViewport,
    /// The surface Main draws into now (`main-effects.md`, "Current surface"); producers change
    /// it, and every Main pass opens on it.
    current: CurrentTarget,
    constants: ViewportConstants,
    compiler: &'c mut ProgramCompiler<T>,
    store: &'c mut DeformationStore,
    targets: &'c mut dyn MainTargets,
    pipeline: PipelineState,
    units: [TextureUnitRecord; 16],
    /// Each unit's image association; the words are `units`.
    unit_images: [UnitImage; 16],
    /// An earlier prepared item's texture sources were not supplied, so the carried units are
    /// unknown to every later draw.
    units_unknown: bool,
    values: MaterialValueState,
    /// The producer texture binding list, built at the first producer that samples a producer
    /// texture (`main-producer-inputs.md`, "Producer texture bindings").
    producer_bindings: Option<ProducerBindingPlan>,
    /// The packet image of each derived image of the list, once a step makes it.
    derived_images: Vec<Option<u32>>,
    /// Set when the lighting producer ran (`main-lighting.md`, "Outputs"); the fog producer
    /// reads it.
    lighting_ran: bool,
    /// Items left out under [`MainWindow::omit_unsupported_geometry`].
    omitted: Vec<OmittedItem>,
}

/// The current Main surface with what its draws need (`main-effects.md`, "Main draw inputs
/// after producers").
#[derive(Clone, Copy, Debug)]
struct CurrentTarget {
    surface: SelectedSurface,
    /// The role originally requested for it.
    requested_role: u32,
    binding: SurfaceBinding,
    viewport: NativeViewport,
    grid: (u32, u32),
}

/// The packet image id a producer sees for a colour snapshot before the step exists.
const SNAPSHOT_PLACEHOLDER: u32 = u32::MAX - 1;

/// The window's guest memory read by RSX I/O offset through its address map, for the setup
/// banks.
struct IoView<'a> {
    memory: &'a dyn GuestMemory,
    map: &'a dyn RsxAddressMap,
}

impl GuestMemory for IoView<'_> {
    fn read(&self, address: u32, length: u32) -> Result<Vec<u8>, SourceError> {
        read_rsx_location(self.memory, self.map, 0x8000_0000 | address, length)
    }
}

// --- Entry point ------------------------------------------------------------------------------

/// Builds the Main scene packet of one owned window.
///
/// On success the builder holds every pass, item and draw, ready for
/// `mag_render_native::validate_scene_packet_v3`, or `validate_scene_packet_v5` when it has
/// depth-colour steps (lighting). On a decline nothing escapes: the caller runs
/// the original Main work. The compiler and the deformation store stay usable either way.
pub fn build_main_packet<T: ProgramTranslator>(
    window: &MainWindow<'_>,
    targets: &mut dyn MainTargets,
    compiler: &mut ProgramCompiler<T>,
    store: &mut DeformationStore,
) -> Result<MainPacket, MainDecline> {
    let memory = window.memory;

    // Producer inputs and the Main setup record (`main-producer-inputs.md`, `material-setup.md`).
    let inputs = acquire_with_layout(
        memory,
        window.toc,
        window.producer_layout,
        DEFAULT_READ_BUDGET,
    )
    .or_decline(R::ProducerInputs)?;
    let generation = generation_flag(window, &inputs.renderer)?;
    let (setup, bounds_range) = match window.setup {
        MainSetupSource::Record(address) => (
            MainSetupRecord::decode(&read_exact(
                memory,
                address,
                SETUP_RECORD_BYTES,
                R::SetupRecord,
            )?)
            .or_decline(R::SetupRecord)?,
            None,
        ),
        MainSetupSource::Decoded {
            record,
            bounds_range,
        } => (record, Some(bounds_range)),
    };
    let references = SetupReferences {
        lists_enabled: setup.lists_enabled,
        initial: setup.initial,
        group_thirteen: setup.group_thirteen,
        group_fifteen: setup.group_fifteen,
    };
    // The pass record (`material-values.md`, `group-zero-deformation.md`), at the build's
    // layout: 688 bytes on v1.0, 752 on 2.12.
    let pass_layout = *window.pass_layout;
    let pass = PassObject {
        bytes: read_exact(
            memory,
            window.pass,
            pass_layout.bytes as usize,
            R::PassObject,
        )?,
        layout: pass_layout,
    };
    let pass_sources =
        PassSources::read(memory, window.pass, &pass_layout).or_decline(R::PassObject)?;
    let finish_transitions = TransitionSources {
        lists_enabled: setup.lists_enabled,
        depth_control: setup.depth_control,
        initial: setup.initial,
        group_thirteen: setup.group_thirteen,
        group_fifteen: setup.group_fifteen,
        stencil_use: pass.stencil_use(),
        shader_packer: pass.shader_packer(),
        bounds_range,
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
        generation,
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
        main_viewport,
        current: CurrentTarget {
            surface: main_surface,
            requested_role: 1,
            binding: main_binding,
            viewport: main_viewport,
            grid: window.sample_grid,
        },
        constants,
        compiler,
        store,
        targets,
        pipeline: window.pipeline,
        units: window.units,
        // Units inherited from before Main carry no image of this packet.
        unit_images: Default::default(),
        units_unknown: false,
        values,
        producer_bindings: None,
        derived_images: Vec::new(),
        lighting_ran: false,
        omitted: Vec::new(),
    };

    let mut assembler = PacketAssembler::<OwnedDraw>::new();
    // Each pass's viewport: a producer pass's own, a Main pass's the current surface's when it
    // opened.
    let mut producer_viewports: Vec<(usize, Viewport)> = Vec::new();
    let mut finished: Option<(i32, CarriedState)> = None;
    for step in steps {
        let passes = assembler.passes.len();
        let applied = assembler
            .apply(step, &frame.current.binding, window.colour_target)
            .or_decline(R::Packet)?;
        if assembler.passes.len() > passes {
            producer_viewports.push((passes, packet_viewport(&frame.current.viewport)));
        }
        let Some(work) = applied else {
            continue;
        };
        match work {
            CallerWork::Step(PlanStep::Event(ProducerEvent::Initial { slot, target })) => {
                let routed = effects::route_event(
                    ProducerEvent::Initial { slot, target },
                    &frame.references,
                    frame.generation,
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
                    Routed::Lighting if window.producers.lighting => {
                        producer_viewports.extend(frame.lighting(&mut builder, &mut assembler)?);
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
                let carried = frame.finish(
                    previous_group,
                    &mut builder,
                    &mut assembler,
                    &mut producer_viewports,
                )?;
                frame.pipeline = carried.pipeline;
                frame.units = carried.units;
                finished = Some((previous_group, carried));
            }
            CallerWork::Step(PlanStep::Event(
                event @ (ProducerEvent::Group13 { .. } | ProducerEvent::Group15 { .. }),
            )) => {
                producer_viewports.extend(frame.group_event(
                    event,
                    &mut builder,
                    &mut assembler,
                    "",
                )?);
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
                write_water_rows(
                    &mut frame.values,
                    window.memory,
                    window.pass,
                    window.pass_layout,
                )?;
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

    // Pass viewports: producer passes use their own, Main passes the current surface's when
    // they opened.
    let viewports: Vec<Viewport> = assembler
        .passes
        .iter()
        .enumerate()
        .map(|(index, pass)| match pass.source {
            PassSource::Producer { .. } | PassSource::Main { .. } => producer_viewports
                .iter()
                .find(|(at, _)| *at == index)
                .map(|(_, v)| *v)
                .ok_or_else(|| missing(R::Packet, "pass viewport")),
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
        omitted: frame.omitted,
    })
}

/// The window's producer-generation flag (`main-effects.md`, "Generation guard"): the caller's
/// for a build that supplies it, or the renderer's selection rule for a build that reads it
/// (`main-producer-inputs.md`, "Invocation values"). A deriving build refuses a supplied value,
/// so the flag has one source.
fn generation_flag(
    window: &MainWindow<'_>,
    renderer: &RendererObject,
) -> Result<Option<u32>, MainDecline> {
    match (window.producer_layout.generation, window.generation) {
        (GenerationSource::Supplied, supplied) => Ok(supplied),
        (GenerationSource::RendererSelection, None) => {
            Ok(Some(renderer.selection_generation_flag()))
        }
        (GenerationSource::RendererSelection, Some(flag)) => Err(MainDecline::new(
            R::ProducerInputs,
            format!(
                "{} reads the generation flag from the renderer; {flag:#x} was supplied",
                window.producer_layout.target
            ),
        )),
    }
}

/// Writes the two water-constant rows into vertex constant rows 46 and 47 (`scene-plan.md` §4,
/// `main-group-transitions.md`).
fn write_water_rows(
    values: &mut MaterialValueState,
    memory: &dyn GuestMemory,
    pass: u32,
    layout: &PassLayout,
) -> Result<(), MainDecline> {
    let rows =
        water_rows(memory, pass, layout).ok_or_else(|| missing(R::PassObject, "water rows"))?;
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
            self.window.pass_layout,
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
    /// which run here exactly as in the walk, adding their passes; other producers decline.
    fn finish(
        &mut self,
        previous_group: i32,
        builder: &mut SceneBuilder,
        assembler: &mut PacketAssembler<OwnedDraw>,
        viewports: &mut Vec<(usize, Viewport)>,
    ) -> Result<CarriedState, MainDecline> {
        let mut carried = CarriedState {
            pipeline: self.pipeline,
            units: self.units,
            current: self.current.surface,
            viewport: None,
        };
        let renderer = self.inputs.renderer.clone();
        let bindings = self.bindings.clone();
        let constants = self.constants;
        let sources = self.finish_sources;
        let generation = self.generation;
        let mut raised: Option<MainDecline> = None;
        let outcome = {
            let mut run_step = |step: PlanStep, state: &mut CarriedState| {
                let result = match step {
                    PlanStep::Event(ProducerEvent::Group12Textures) => run_group_twelve(
                        self.window.memory,
                        self.setup.lists_enabled,
                        self.window.pass,
                        self.window.pass,
                        self.window.pass_layout,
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
                    PlanStep::WaterRows => write_water_rows(
                        &mut self.values,
                        self.window.memory,
                        self.window.pass,
                        self.window.pass_layout,
                    ),
                    PlanStep::Event(
                        event @ (ProducerEvent::Group13 { .. } | ProducerEvent::Group15 { .. }),
                    ) => {
                        // The producer works on the carried state, then hands it back.
                        self.pipeline = state.pipeline;
                        self.units = state.units;
                        let ran = self
                            .group_event(event, builder, assembler, " in the finish")
                            .map(|added| viewports.extend(added));
                        state.pipeline = self.pipeline;
                        state.units = self.units;
                        state.current = self.current.surface;
                        ran
                    }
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
                Some(&sources),
                generation,
                &renderer,
                &bindings,
                &constants,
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

    /// A group-13 or group-15 producer event (`main-effects.md`, "Producer events"): its
    /// reference is validated and the generation guard applied. A disabled flag makes it a
    /// no-op; an enabled one runs the producer it routes to when the window runs it, and
    /// otherwise declines naming it. `place` says where the event was raised, for the detail.
    /// Returns each added pass's index and viewport.
    fn group_event(
        &mut self,
        event: ProducerEvent,
        builder: &mut SceneBuilder,
        assembler: &mut PacketAssembler<OwnedDraw>,
        place: &str,
    ) -> Result<Vec<(usize, Viewport)>, MainDecline> {
        match effects::route_event(event, &self.references, self.generation)
            .or_decline(R::Producer)?
        {
            Routed::NoOp => Ok(Vec::new()),
            Routed::Fog if self.window.producers.fog.is_some() => self.fog(builder, assembler),
            Routed::Quincunx if self.window.producers.group_fifteen => {
                self.quincunx(builder, assembler)
            }
            Routed::Downsample if self.window.producers.group_fifteen => {
                self.downsample(builder, assembler)
            }
            // Both group-15 producers do nothing while bank zero is disabled, their first step
            // (`main-quincunx.md`, `main-downsample.md`): no state changes.
            Routed::Quincunx | Routed::Downsample if !self.inputs.renderer.bank_zero_enabled() => {
                Ok(Vec::new())
            }
            routed => Err(MainDecline::new(
                R::UnsupportedProducerEvent,
                format!("{event:?}{place} routes to {routed:?}"),
            )),
        }
    }

    /// Makes `surface` the current Main surface (`main-effects.md`, "Current surface"), with
    /// `viewport` as its current viewport. Its binding must be consistent.
    fn set_current(
        &mut self,
        surface: SelectedSurface,
        requested_role: u32,
        viewport: NativeViewport,
    ) -> Result<(), MainDecline> {
        let binding = *consistent_binding(&self.bindings, &surface).or_decline(R::Producer)?;
        let grid = if surface.address == self.main_surface.address {
            self.window.sample_grid
        } else {
            surface
                .record
                .sample_grid()
                .ok_or_else(|| missing(R::Producer, "current surface sample grid"))?
        };
        self.current = CurrentTarget {
            surface,
            requested_role,
            binding,
            viewport,
            grid,
        };
        Ok(())
    }

    /// `surface` with its jittered source viewport mapped to its binding.
    fn set_current_source(
        &mut self,
        surface: SelectedSurface,
        requested_role: u32,
        viewport: &SourceViewport,
    ) -> Result<(), MainDecline> {
        let binding = *consistent_binding(&self.bindings, &surface).or_decline(R::Producer)?;
        let grid = surface
            .record
            .sample_grid()
            .ok_or_else(|| missing(R::Producer, "current surface sample grid"))?;
        let mapped = map_viewport(viewport, binding.physical, grid).or_decline(R::Producer)?;
        self.set_current(surface, requested_role, mapped)
    }

    /// A program's usage, or no sampled units when it is absent (the producer is then a no-op
    /// and reads no usage).
    fn usage_of(file: &Option<FragmentProgramFile>) -> Result<ProgramUsage, MainDecline> {
        match file {
            Some(file) => program_usage(file.microcode()).or_decline(R::Producer),
            None => Ok(ProgramUsage::default()),
        }
    }

    /// One full-screen pass of the effects framework (`main-effects.md`, "Common producer draw
    /// contract"): the vertex program's static rows into the carried bank, the programs compiled
    /// with the units as they are during the draw (`during`), the target's sample `grid` and
    /// `colour_format`, and the pass's own textures. Returns the pass's viewport.
    #[allow(clippy::too_many_arguments)]
    fn effects_pass(
        &mut self,
        builder: &mut SceneBuilder,
        assembler: &mut PacketAssembler<OwnedDraw>,
        programs: &ProgramPair,
        usage: &ProgramUsage,
        pass: &effects::ProducerPass,
        during: &[TextureUnitRecord; 16],
        grid: (u32, u32),
        colour_format: u32,
        bias_clamp: Option<u32>,
    ) -> Result<Viewport, MainDecline> {
        let (Some(vertex_file), Some(fragment_file)) = (&programs.vertex, &programs.fragment)
        else {
            return Err(missing(R::Producer, "producer programs"));
        };
        let technique = self.producer_technique(vertex_file, fragment_file)?;
        self.values
            .bank
            .write_batch(&technique.1)
            .or_decline(R::MaterialValues)?;
        let controls = scene_plan::shader_controls(
            &pass.state,
            during,
            usage.sampled_units,
            grid,
            colour_format,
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
                &technique.0,
                Variant::Source,
                &shader_controls,
                &EffectiveValues {
                    vertex_bank: (0..512).map(|r| self.values.bank.row(r)).collect(),
                    viewport_scale: scale,
                    viewport_offset: offset,
                    current: [None; 16],
                    fragment_writes: Vec::new(),
                    alpha_window: controls.alpha_constant,
                },
            )
            .or_decline(R::Programs)?;
        let raster = effects::producer_raster(&pass.state, bias_clamp).or_decline(R::Producer)?;
        let sampled: Vec<SampledUnit> = pass
            .textures
            .iter()
            .map(|t| SampledUnit {
                unit: t.unit,
                format: t.format,
                dimension: DIMENSION_2D,
            })
            .collect();
        // The producer vertex layout (see `stencil_mask`).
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
            &sampled,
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
            pass,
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
        Ok(packet_viewport(&pass.viewport.native))
    }

    /// The quincunx resolve (`main-quincunx.md`): its one pass from the current surface into its
    /// partner, which becomes the current Main surface with its producer viewport.
    fn quincunx(
        &mut self,
        builder: &mut SceneBuilder,
        assembler: &mut PacketAssembler<OwnedDraw>,
    ) -> Result<Vec<(usize, Viewport)>, MainDecline> {
        let programs = self.inputs.programs.quincunx.clone();
        let usage = Self::usage_of(&programs.fragment)?;
        let out = quincunx(
            &self.inputs.renderer,
            programs.both_present(),
            &usage,
            &self.current.surface,
            &self.bindings,
            self.window.colour_target,
            &ModuleConstants::of(&self.inputs),
            &self.pipeline,
            &self.units,
        )
        .map_err(|e| MainDecline::new(R::Producer, format!("quincunx: {e:?}")))?;
        let mut viewports = Vec::new();
        if let (Some(pass), Some(compatibility), Some((target, _))) =
            (&out.result.pass, out.compatibility, &out.current)
        {
            // Translation sees unit 0 with the compatibility descriptor (step 11).
            let mut during = self.units;
            during[0].apply_compact(&compatibility);
            let grid = target
                .record
                .sample_grid()
                .ok_or_else(|| missing(R::Producer, "quincunx target sample grid"))?;
            let viewport = self.effects_pass(
                builder,
                assembler,
                &programs,
                &usage,
                pass,
                &during,
                grid,
                target.record.colour_format(),
                None,
            )?;
            viewports.push((assembler.passes.len() - 1, viewport));
        }
        self.apply_producer(&out.result);
        if out.result.pass.is_some() {
            for image in &mut self.unit_images[..3] {
                *image = UnitImage::default();
            }
        }
        if let Some((surface, viewport)) = out.current {
            self.set_current(surface, 2, viewport.native)?;
        }
        Ok(viewports)
    }

    /// The depth downsample (`main-downsample.md`): its one pass into the downsample record's
    /// depth, sampling the derived image bound to the depth-source descriptor; the current Main
    /// surface becomes `select(i0, 2)`.
    fn downsample(
        &mut self,
        builder: &mut SceneBuilder,
        assembler: &mut PacketAssembler<OwnedDraw>,
    ) -> Result<Vec<(usize, Viewport)>, MainDecline> {
        let programs = self.inputs.programs.downsample.clone();
        let usage = Self::usage_of(&programs.fragment)?;
        let renderer = self.inputs.renderer.clone();
        let draws = renderer.bank_zero_enabled() && programs.both_present();
        let dsrc = renderer.lighting_source_bank_zero;
        let q = renderer.downsample_record;

        // The producer texture binding for `Dsrc` (step 7): its derived image, made before this
        // pass if lighting made none.
        let mut producer_bindings = Vec::new();
        if draws && usage.samples(0) {
            let plan = self.producer_bindings()?;
            if let Some((request, BindingSource::Derived(index))) = plan
                .requests
                .iter()
                .find(|(r, _)| r.source_address == dsrc.address && r.descriptor == dsrc.value)
                .cloned()
            {
                let image = self.derived_image(builder, assembler.passes.len(), index, &request)?;
                let found = &builder.images[image as usize];
                producer_bindings.push(effects::ProducerTextureBinding {
                    address: dsrc.address,
                    words: dsrc.value,
                    image,
                    format: found.format,
                    width: found.width,
                    height: found.height,
                });
            }
        }
        let images: Vec<effects::PacketImageInfo> = builder
            .images
            .iter()
            .map(|i| effects::PacketImageInfo {
                format: i.format,
                width: i.width,
                height: i.height,
                dimension: i.dimension,
                samples: i.samples,
                layers: i.layers,
            })
            .collect();
        let depth_image = self
            .bindings
            .iter()
            .find(|b| b.address == q.address)
            .and_then(|b| b.depth)
            .and_then(|depth| builder.images.get(depth.image as usize))
            .map(|i| DepthImageInfo {
                format: i.format,
                width: i.width,
                height: i.height,
                dimension: i.dimension,
                samples: i.samples,
            });
        let out = downsample(
            &renderer,
            programs.both_present(),
            &usage,
            self.current.surface.index,
            &self.bindings,
            depth_image,
            &producer_bindings,
            &images,
            &ModuleConstants::of(&self.inputs),
            &self.constants,
            &self.pipeline,
            &self.units,
            false,
        )
        .map_err(|e| MainDecline::new(R::Producer, format!("downsample: {e:?}")))?;
        let mut viewports = Vec::new();
        if let Some(pass) = &out.result.pass {
            // Translation sees unit 0 as `Dsrc` with nearest filtering (step 8).
            let mut source = dsrc.value;
            source[5] = effects::nearest(source[5]);
            let mut during = self.units;
            during[0].apply_compact(&source);
            let grid = q
                .value
                .sample_grid()
                .ok_or_else(|| missing(R::Producer, "downsample target sample grid"))?;
            let viewport = self.effects_pass(
                builder,
                assembler,
                &programs,
                &usage,
                pass,
                &during,
                grid,
                q.value.colour_format(),
                Some(0),
            )?;
            viewports.push((assembler.passes.len() - 1, viewport));
        }
        self.apply_producer(&out.result);
        if out.result.pass.is_some() {
            self.unit_images[0] = UnitImage::default();
        }
        if let Some((surface, viewport)) = out.current {
            self.set_current_source(surface, 2, &viewport)?;
        }
        Ok(viewports)
    }

    /// The fog producer's prepared rows (`main-fog-values.md`): the caller's, or recovered from
    /// the group-13 setup bank. Returns them with the bank's own rows for the checks.
    fn fog_rows(
        &self,
    ) -> Result<
        (
            PreparedFogRows,
            Option<mag_render_behavior::fog_bank::BankFogRows>,
        ),
        MainDecline,
    > {
        match self.window.producers.fog {
            Some(FogRowSource::Supplied(rows)) => Ok((rows, None)),
            Some(FogRowSource::GroupThirteenBank) => {
                let io = IoView {
                    memory: self.window.memory,
                    map: self.window.address_map,
                };
                let bank = copy_setup_bank(
                    &io,
                    self.setup.group_thirteen,
                    MAIN_BANK_WORD_BUDGET,
                    MAIN_BANK_BRANCH_BUDGET,
                )
                .map_err(|e| MainDecline::new(R::Producer, format!("fog: group-13 bank: {e:?}")))?;
                let budget = self.budget();
                let programs = &self.inputs.programs.fog;
                let mut decoded = Vec::new();
                for file in [&programs.untinted, &programs.tinted] {
                    decoded.push(match file {
                        Some(file) => Some((
                            file.microcode().to_vec(),
                            decode_fragment_program_source(
                                &file.bytes,
                                budget,
                                FragmentSourceReference::AssetBankOffset(0),
                            )
                            .or_decline(R::Producer)?
                            .relocation_directory,
                        )),
                        None => None,
                    });
                }
                let program = |n: usize| {
                    decoded[n]
                        .as_ref()
                        .map(|(microcode, directory)| FogProgram {
                            microcode,
                            directory,
                        })
                };
                let recovered = recover_fog_rows(
                    &bank,
                    [program(0), program(1)],
                    self.inputs.scalars.z0.value,
                )
                .map_err(|e| MainDecline::new(R::Producer, format!("fog: group-13 bank: {e:?}")))?;
                Ok((recovered.prepared, Some(recovered)))
            }
            None => Err(missing(R::UnsupportedProducerEvent, "fog")),
        }
    }

    /// The fog producer (`main-fog.md`) with its one or two draws, each in its own pass. Unit 1
    /// binds the lighting source by provenance (a derived image for a depth request); a draw
    /// that samples the surface it writes samples a colour snapshot (`colour-snapshot.md`).
    /// Returns each pass's index and viewport.
    fn fog(
        &mut self,
        builder: &mut SceneBuilder,
        assembler: &mut PacketAssembler<OwnedDraw>,
    ) -> Result<Vec<(usize, Viewport)>, MainDecline> {
        let programs = self.inputs.programs.fog.clone();
        let usage = [&programs.untinted, &programs.tinted].map(|file| {
            file.as_ref()
                .map(|file| program_usage(file.microcode()).or_decline(R::Producer))
        });
        let usage = [usage[0].clone().transpose()?, usage[1].clone().transpose()?];
        let draws_possible = !self.inputs.renderer.role_forcing()
            && programs.vertex.is_some()
            && (programs.untinted.is_some() || programs.tinted.is_some());
        let (prepared, bank) = if draws_possible {
            let (rows, bank) = self.fog_rows()?;
            (Some(rows), bank)
        } else {
            (None, None)
        };
        let camera = acquire_fog_camera_with_layout(
            self.window.memory,
            self.window.toc,
            self.window.producer_layout,
        )
        .ok();

        // Unit 1: the lighting source, bound by provenance, when either variant samples it.
        let mut resources = PreparedResources::default();
        let lighting = self.inputs.renderer.lighting_source();
        if draws_possible && usage.iter().flatten().any(|u| u.samples(1)) {
            let plan = self.producer_bindings()?;
            let found = plan
                .requests
                .iter()
                .find(|(request, _)| {
                    request.source_address == lighting.address
                        && request.descriptor == lighting.value
                })
                .cloned();
            let image = match found {
                Some((request, BindingSource::Derived(index))) => {
                    Some(self.derived_image(builder, assembler.passes.len(), index, &request)?)
                }
                _ => self.targets.texture_image(
                    builder,
                    &TextureRequest {
                        unit: 1,
                        selection: Selection::Producer,
                        address: lighting.address,
                        descriptor: lighting.value,
                    },
                ),
            };
            if let Some(info) = image.and_then(|image| image_info(builder, image)) {
                resources
                    .images
                    .push((lighting.address, lighting.value, info));
            }
        }
        resources.targets = self
            .inputs
            .renderer
            .surface_table
            .iter()
            .filter_map(|entry| {
                let binding = self.bindings.iter().find(|b| b.address == entry.address)?;
                Some((entry.address, target_info(binding, &entry.value)))
            })
            .collect();
        // A snapshot of the current surface's colour stands in until the step exists.
        resources.snapshot = self
            .current
            .binding
            .colour
            .and_then(|colour| image_info(builder, colour.image))
            .map(|info| ImageInfo {
                id: SNAPSHOT_PLACEHOLDER,
                ..info
            })
            .map(|info| (self.current.surface.address, info));

        let out = run_fog(
            &self.inputs,
            &FogProducerInputs {
                camera,
                prepared,
                current: CurrentSurface {
                    surface: self.current.surface,
                    requested_role: self.current.requested_role,
                },
                lighting_ran: self.lighting_ran,
                usage,
            },
            &self.units,
            &self.pipeline,
            &resources,
        )
        .map_err(|e| MainDecline::new(R::Producer, format!("fog: {e:?}")))?;

        let mut viewports = Vec::new();
        if out.stopped.is_none() {
            // The values the bank holds must be the ones computed (`main-fog-values.md`,
            // "Checks against the bank").
            if let (Some(bank), Some(camera)) = (&bank, camera) {
                let values = fog_values(&FogValueInputs::of(&self.inputs, &camera, bank.prepared))
                    .map_err(|e| MainDecline::new(R::Producer, format!("fog: {e:?}")))?;
                check_against_bank(&values, bank).map_err(|e| {
                    MainDecline::new(R::Producer, format!("fog: group-13 bank: {e:?}"))
                })?;
            }
            let tinted = out.tinted.unwrap_or(false);
            let fragment_file = if tinted {
                &programs.tinted
            } else {
                &programs.untinted
            };
            let (Some(vertex_file), Some(fragment_file), Some(usage)) =
                (&programs.vertex, fragment_file, usage[usize::from(tinted)])
            else {
                return Err(missing(R::Producer, "fog programs"));
            };
            // The vertex program's static rows, then rows 0 and 1, which win (`main-fog.md`,
            // step 9).
            let technique = self.producer_technique(vertex_file, fragment_file)?;
            self.values
                .bank
                .write_batch(&technique.1)
                .or_decline(R::MaterialValues)?;
            let rows = out
                .vertex_rows
                .ok_or_else(|| missing(R::Producer, "fog vertex rows"))?;
            for (row, value) in rows.iter().enumerate() {
                self.values
                    .bank
                    .write(row as u32, *value)
                    .or_decline(R::MaterialValues)?;
            }
            let mut draws = out.draws.clone();
            if draws
                .iter()
                .flat_map(|d| &d.textures)
                .any(|t| t.image.id == SNAPSHOT_PLACEHOLDER)
            {
                let colour = self
                    .current
                    .binding
                    .colour
                    .ok_or_else(|| missing(R::Producer, "fog snapshot source"))?;
                let snapshot = builder
                    .add_colour_snapshot_step(assembler.passes.len() as u32, colour.image)
                    .ok_or_else(|| missing(R::Producer, "fog snapshot source image"))?;
                for texture in draws.iter_mut().flat_map(|d| d.textures.iter_mut()) {
                    if texture.image.id == SNAPSHOT_PLACEHOLDER {
                        texture.image.id = snapshot;
                    }
                }
            }
            for draw in &draws {
                let viewport =
                    self.producer_draw(builder, assembler, &technique.0, &usage, &out.units, draw)?;
                viewports.push((assembler.passes.len() - 1, viewport));
            }
        }

        // The state fog leaves (`main-fog.md`, steps 13 and 14). Units 0 and 1 keep fog's words;
        // their images are forgotten.
        self.pipeline = out.state;
        self.units = out.units;
        if out.stopped.is_none() {
            for image in &mut self.unit_images[..2] {
                *image = UnitImage::default();
            }
        }
        if let Some(value) = out.attribute0 {
            self.values.current[0] = Some(value);
        }
        if let Some(value) = out.attribute8 {
            self.values.current[8] = Some(value);
        }
        if let Some((surface, viewport)) = out.current {
            self.set_current_source(surface, 1, &viewport)?;
        }
        Ok(viewports)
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
                dimension: DIMENSION_2D,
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

    /// The producer texture binding list (`main-producer-inputs.md`, "Producer texture
    /// bindings"), built once per window over lighting units 0 and 1. An unsupported
    /// classification declines the window.
    fn producer_bindings(&mut self) -> Result<ProducerBindingPlan, MainDecline> {
        if self.producer_bindings.is_none() {
            let plan =
                plan_producer_bindings(&self.inputs.renderer, &lighting_requests(&self.inputs))
                    .map_err(|e| {
                        MainDecline::new(R::Producer, format!("producer texture bindings: {e:?}"))
                    })?;
            self.derived_images = vec![None; plan.derived.len()];
            self.producer_bindings = Some(plan);
        }
        Ok(self
            .producer_bindings
            .clone()
            .expect("the list was built above"))
    }

    /// The packet image of derived image `index` of the binding list. Its first use adds the
    /// depth-colour step that makes it, before the next assembled pass (`before_pass`), from
    /// the depth image of the plane `request` names (`depth-as-colour.md`, "The packet step"):
    /// the owning record's bound depth for a packed alias, otherwise the caller's
    /// ([`MainTargets::depth_plane_image`]).
    fn derived_image(
        &mut self,
        builder: &mut SceneBuilder,
        before_pass: usize,
        index: usize,
        request: &ProducerTextureRequest,
    ) -> Result<u32, MainDecline> {
        if let Some(Some(image)) = self.derived_images.get(index) {
            return Ok(*image);
        }
        let unit = request.unit;
        let source = self
            .producer_bindings
            .as_ref()
            .and_then(|plan| plan.derived.get(index))
            .ok_or_else(|| missing(R::Producer, "derived image"))?
            .source;
        // Depth planes are linear; the derivation reads linear storage only.
        if request.descriptor[1] & (LINEAR_FORMAT << 8) == 0 {
            return Err(MainDecline::new(
                R::Producer,
                format!("unit {unit}: a swizzled descriptor names a depth plane"),
            ));
        }
        let owned = match (source.kind, source.owner) {
            (DepthPlaneKind::PackedAlias, Some(owner)) => self
                .bindings
                .iter()
                .find(|b| b.address == owner)
                .and_then(|b| b.depth)
                .map(|depth| depth.image),
            _ => None,
        };
        let image = match owned {
            Some(image) => Some(image),
            None => self.targets.depth_plane_image(
                builder,
                &DepthPlaneRequest {
                    unit,
                    address: request.source_address,
                    descriptor: request.descriptor,
                    plane: source,
                },
            ),
        }
        .ok_or_else(|| {
            MainDecline::new(
                R::Producer,
                format!("unit {unit}: no image for the depth plane {source:?}"),
            )
        })?;
        let found = builder
            .images
            .get(image as usize)
            .ok_or_else(|| missing(R::Producer, "depth plane image"))?;
        if !is_depth_packet_format(found.format)
            || found.width < source.width
            || found.height < source.height
        {
            return Err(MainDecline::new(
                R::Producer,
                format!(
                    "unit {unit}: image {image} (format {}, {}x{}) cannot derive {}x{}",
                    found.format, found.width, found.height, source.width, source.height
                ),
            ));
        }
        let encoding = match source.kind {
            DepthPlaneKind::PackedAlias => DEPTH_COLOUR_PACKED_Z24S8,
            DepthPlaneKind::NormalisedDepth => DEPTH_COLOUR_NORMALISED,
        };
        let derived = builder.add_depth_colour_step(
            before_pass as u32,
            image,
            encoding,
            source.width,
            source.height,
        );
        self.derived_images[index] = Some(derived);
        Ok(derived)
    }

    /// The lighting producer (`main-lighting.md`) with its one or two draws, each in its own
    /// pass. Each unit its program samples is bound by provenance from the producer texture
    /// binding list: a depth request to its derived image, any other to the caller's image.
    /// Returns each pass's index and viewport.
    fn lighting(
        &mut self,
        builder: &mut SceneBuilder,
        assembler: &mut PacketAssembler<OwnedDraw>,
    ) -> Result<Vec<(usize, Viewport)>, MainDecline> {
        let programs = self.inputs.programs.lighting.clone();
        let usage = match &programs.fragment {
            Some(file) => Some(program_usage(file.microcode()).or_decline(R::Producer)?),
            None => None,
        };
        let mut resources = PreparedResources::default();
        if let Some(usage) = usage {
            let plan = self.producer_bindings()?;
            for (request, source) in &plan.requests {
                if request.unit > 1 || !usage.samples(request.unit) {
                    continue;
                }
                let image = match *source {
                    BindingSource::Derived(index) => {
                        Some(self.derived_image(builder, assembler.passes.len(), index, request)?)
                    }
                    BindingSource::Guest => self.targets.texture_image(
                        builder,
                        &TextureRequest {
                            unit: request.unit,
                            selection: Selection::Producer,
                            address: request.source_address,
                            descriptor: request.descriptor,
                        },
                    ),
                };
                if let Some(info) = image.and_then(|image| image_info(builder, image)) {
                    resources
                        .images
                        .push((request.source_address, request.descriptor, info));
                }
            }
        }
        resources.targets = self
            .inputs
            .renderer
            .surface_table
            .iter()
            .filter_map(|entry| {
                let binding = self.bindings.iter().find(|b| b.address == entry.address)?;
                Some((entry.address, target_info(binding, &entry.value)))
            })
            .collect();
        let out = run_lighting(&self.inputs, usage, &self.pipeline, &resources)
            .map_err(|e| MainDecline::new(R::Producer, format!("lighting: {e:?}")))?;
        let (Some(vertex_file), Some(fragment_file), Some(usage)) =
            (&programs.vertex, &programs.fragment, usage)
        else {
            return Err(missing(R::Producer, "lighting programs"));
        };

        // Vertex constant row 4, then the program's static constants, into the carried bank
        // before compilation (`main-lighting.md`, "Outputs"; `main-effects.md`, "Common
        // producer draw contract").
        let technique = self.producer_technique(vertex_file, fragment_file)?;
        self.values
            .bank
            .write(4, out.vertex_row4)
            .or_decline(R::MaterialValues)?;
        self.values
            .bank
            .write_batch(&technique.1)
            .or_decline(R::MaterialValues)?;

        let mut units = self.units;
        units[..2].copy_from_slice(&out.units);
        let mut viewports = Vec::with_capacity(out.draws.len());
        for draw in &out.draws {
            let viewport =
                self.producer_draw(builder, assembler, &technique.0, &usage, &units, draw)?;
            viewports.push((assembler.passes.len() - 1, viewport));
        }

        // The state lighting leaves (`main-lighting.md`, "State after the producer"). Units 0
        // and 1 keep lighting's words; their images are forgotten.
        self.pipeline = out.state_after;
        self.units = units;
        for image in &mut self.unit_images[..2] {
            *image = UnitImage::default();
        }
        self.values.current[0] = Some(out.attribute0);
        self.values.current[8] = Some(out.attribute8);
        self.lighting_ran = out.lighting_ran;
        Ok(viewports)
    }

    /// A producer's programs through the common contract (`main-effects.md`, "Common producer
    /// draw contract"), with the fragment file's relocation directory, so the producer's
    /// fragment rows are its logical constant slots (`program-compilation.md`, "Fragment
    /// constants"), and the vertex program's static constant rows.
    fn producer_technique(
        &self,
        vertex_file: &VertexProgramObject,
        fragment_file: &FragmentProgramFile,
    ) -> Result<(TechniqueSource, StaticRows), MainDecline> {
        let budget = self.budget();
        let vertex =
            decode_vertex_program_source(&vertex_file.bytes, budget).or_decline(R::Producer)?;
        let fragment = decode_fragment_program_source(
            &fragment_file.bytes,
            budget,
            FragmentSourceReference::AssetBankOffset(0),
        )
        .or_decline(R::Producer)?;
        let microcode = fragment_file.microcode().to_vec();
        let static_rows = vertex
            .static_constants
            .iter()
            .map(|c| (c.slot, c.words))
            .collect();
        Ok((
            TechniqueSource {
                vertex_instructions: vertex.instructions,
                load_slot: vertex.load_slot as u32,
                declared_input_mask: vertex.input_mask as u16,
                declared_output_mask: vertex.output_mask,
                transform_word: vertex.unresolved_transform_word,
                semantic_bytes: microcode.len(),
                transfer_bytes: microcode.len(),
                fragment_bytes: microcode,
                shader_control: fragment.shader_control,
                texcoord_controls: fragment.texcoord_controls,
                directory: fragment.relocation_directory,
            },
            static_rows,
        ))
    }

    /// One full-screen producer draw (`producer.rs`, `ProducerDraw`) in its own pass into its
    /// target's bound images. Returns the pass's viewport.
    fn producer_draw(
        &mut self,
        builder: &mut SceneBuilder,
        assembler: &mut PacketAssembler<OwnedDraw>,
        technique: &TechniqueSource,
        usage: &ProgramUsage,
        units: &[TextureUnitRecord; 16],
        draw: &ProducerDraw,
    ) -> Result<Viewport, MainDecline> {
        let binding = *consistent_binding(&self.bindings, &draw.target).or_decline(R::Producer)?;
        let grid = draw
            .target
            .record
            .sample_grid()
            .ok_or_else(|| missing(R::Producer, "producer target sample grid"))?;
        let controls = scene_plan::shader_controls(
            &draw.state,
            units,
            usage.sampled_units,
            grid,
            draw.target.record.colour_format(),
            self.window.alpha_window_tail,
            0,
            &alpha_reference,
        )
        .or_decline(R::Programs)?;
        let mut shader_controls: ShaderControls = controls.controls;
        shader_controls.enabled_arrays = effects::PRODUCER_ARRAYS;
        let (scale, offset) = shader_viewport(&draw.viewport);
        let pair = self
            .compiler
            .compile(
                technique,
                Variant::Source,
                &shader_controls,
                &EffectiveValues {
                    vertex_bank: (0..512).map(|r| self.values.bank.row(r)).collect(),
                    viewport_scale: scale,
                    viewport_offset: offset,
                    current: [None; 16],
                    fragment_writes: draw
                        .fragment_rows
                        .iter()
                        .enumerate()
                        .map(|(slot, row)| (slot as u32, *row))
                        .collect(),
                    alpha_window: controls.alpha_constant,
                },
            )
            .or_decline(R::Programs)?;
        let raster = effects::producer_raster(&draw.state, None).or_decline(R::Producer)?;

        // Each sampled unit through its image, with the unit's view and native sampler.
        let mut sampled = Vec::with_capacity(draw.textures.len());
        let mut textures = Vec::with_capacity(draw.textures.len());
        for texture in &draw.textures {
            let unit = texture.unit;
            let controls = match decode(&units[unit as usize]) {
                Ok(DecodedUnit::Enabled(controls)) => controls,
                other => {
                    return Err(MainDecline::new(
                        R::TextureSampler,
                        format!("producer unit {unit}: {other:?}"),
                    ));
                }
            };
            let mut view = view_parameters(&controls);
            view.mip_count = 1;
            view.layer_count = 1;
            let sampler = native_sampler(&controls).map_err(|e| {
                MainDecline::new(R::TextureSampler, format!("producer unit {unit}: {e:?}"))
            })?;
            let format = builder
                .images
                .get(texture.image.id as usize)
                .ok_or_else(|| missing(R::Producer, "producer texture image"))?
                .format;
            sampled.push(SampledUnit {
                unit,
                format,
                dimension: DIMENSION_2D,
            });
            let view = builder.add_view(view.to_packet(texture.image.id), DIMENSION_2D);
            let sampler = builder.add_sampler(sampler);
            textures.push((1, unit, unit, view, sampler));
        }

        // The producer vertex layout (see `stencil_mask`).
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
            &sampled,
            32,
            attributes,
            (binding.colour_format, binding.depth_format),
            raster,
        );
        let vertices: Vec<u8> = draw
            .vertices
            .iter()
            .flatten()
            .flat_map(|w| w.to_le_bytes())
            .collect();
        let indices = [0u32, 1, 2];
        let vertex_bytes = vertices.len() as u64;
        let vb = builder.add_buffer(OwnedBuffer::Bytes(vertices));
        let ib = builder.add_buffer(OwnedBuffer::Bytes(ne(&indices)));
        let buffers = uniforms(builder, &pair);
        let identity = assembler.add_producer_target_pass(
            draw.target.address,
            [binding.colour, binding.depth, binding.stencil],
            OwnedDraw {
                source_item: 0,
                source_partition: 0,
                obligations: 0,
                pipeline,
                index_count: indices.len() as u32,
                vertices: (vb, 0, vertex_bytes),
                indices: (ib, 0, 4 * indices.len() as u64),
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
        Ok(packet_viewport(&draw.viewport))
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

    /// The planner's view of the sixteen units: carried words and image associations.
    fn unit_states(&self) -> [UnitState; 16] {
        std::array::from_fn(|u| UnitState {
            record: self.units[u],
            cpu_image: self.unit_images[u].cpu_image.clone(),
            packet_image: self.unit_images[u].packet_image,
            selection: self.unit_images[u].selection,
        })
    }

    fn store_units(&mut self, states: [UnitState; 16]) {
        for (u, state) in states.into_iter().enumerate() {
            self.units[u] = state.record;
            let image = &mut self.unit_images[u];
            image.cpu_image = state.cpu_image;
            image.packet_image = state.packet_image;
            image.selection = state.selection;
        }
    }

    /// This packet as the planner's resolve check sees it: the window's publication and cohort
    /// identify the packet and its source, so no binding crosses windows.
    fn packet_context(&self, builder: &SceneBuilder) -> PacketContext {
        PacketContext {
            packet: self.window.source.publication,
            source: self.window.source.cohort,
            images: packet_images(&builder.images),
        }
    }

    /// Binds one material texture binding (`scene-plan.md` §7) and attaches the caller's image
    /// for its exact provenance. A depth-classified descriptor is never looked up. The decline
    /// of a missing image waits for a draw that samples the unit.
    fn bind_texture(
        &mut self,
        builder: &mut SceneBuilder,
        binding: &MaterialTextureBinding,
    ) -> Result<(), MainDecline> {
        let fail = |error: PlanError| {
            MainDecline::new(
                R::MaterialTexture,
                format!("unit {}: {error:?}", binding.unit),
            )
        };
        let resolved: Result<(u32, ImageFormat), ImageBlock> =
            if is_depth_descriptor(&binding.descriptor) {
                Err(ImageBlock::Depth)
            } else {
                let request = TextureRequest {
                    unit: binding.unit,
                    selection: binding.selection,
                    address: binding.address,
                    descriptor: binding.descriptor,
                };
                match self.targets.texture_image(builder, &request) {
                    None => Err(ImageBlock::Unavailable),
                    Some(index) => {
                        let format = builder
                            .images
                            .get(index as usize)
                            .ok_or_else(|| fail(PlanError::Association))?
                            .format;
                        match sampled_format(format) {
                            Some(sampled) => Ok((index, sampled)),
                            None if is_depth_packet_format(format) => Err(ImageBlock::Depth),
                            None => Err(ImageBlock::Format(format)),
                        }
                    }
                }
            };
        // A producer selection carries a native-producer payload; every other selection the
        // caller's image as its image result (`scene-plan.md` §7).
        let payload = if binding.selection == Selection::Producer {
            BindingPayload::NativeProducer
        } else {
            BindingPayload::Cpu(match resolved {
                Ok((index, format)) => Ok(CpuImage {
                    descriptor: binding.descriptor,
                    format,
                    packet_image: Some(index),
                }),
                Err(_) => Err(CpuImageError::MissingSource),
            })
        };
        let mut states = self.unit_states();
        bind(
            &mut states,
            TextureBindingRequest {
                unit: binding.unit,
                selection: binding.selection,
                descriptor: binding.descriptor,
                inherited_border: binding.inherited_border,
                payload,
            },
        )
        .map_err(fail)?;
        if let Ok((index, _)) = resolved {
            let packet = self.packet_context(builder);
            bind_packet_image(
                &mut states,
                binding.unit,
                &packet,
                &binding.descriptor,
                index,
            )
            .map_err(fail)?;
        }
        self.store_units(states);
        // `bind` refused units of 16 or more.
        self.unit_images[binding.unit as usize].blocked =
            resolved.err().map(|block| (block, binding.descriptor));
        Ok(())
    }

    /// The textures of the item's draws for the units in `used` (`scene-plan.md` §8 step 6), in
    /// ascending unit order.
    fn item_textures(
        &self,
        builder: &SceneBuilder,
        used: u16,
    ) -> Result<Vec<ItemTexture>, MainDecline> {
        if used == 0 {
            return Ok(Vec::new());
        }
        let states = self.unit_states();
        let packet = self.packet_context(builder);
        let mut out = Vec::new();
        for unit in 0..16u32 {
            if used & (1 << unit) == 0 {
                continue;
            }
            let state = &states[unit as usize];
            if state.packet_image.is_none()
                && let Some((block, descriptor)) = self.unit_images[unit as usize].blocked
                && state.record.compact == Some(descriptor)
            {
                let (reason, what) = match block {
                    ImageBlock::Unavailable => (R::TextureImageUnavailable, "no caller image"),
                    ImageBlock::Depth => (R::DepthTexture, "depth-classified request"),
                    ImageBlock::Format(_) => (R::UnsupportedTextureFormat, "packet image format"),
                };
                return Err(MainDecline::new(
                    reason,
                    format!("unit {unit}: {what} ({block:?})"),
                ));
            }
            let texture = draw_textures(&states, 1 << unit, &packet)
                .map_err(|e| texture_decline(Some(unit), e))?
                .pop()
                .ok_or_else(|| missing(R::MaterialTexture, "draw texture"))?;
            let image = match texture.image {
                DrawImage::Packet(image) => image,
                DrawImage::Cpu(_) => {
                    return Err(MainDecline::new(
                        R::MaterialTexture,
                        format!("unit {unit}: image not attached to the packet"),
                    ));
                }
            };
            let cube = state.record.compact.is_some_and(|w| w[1] & 4 != 0);
            out.push(ItemTexture {
                unit,
                view: texture.view.to_packet(image),
                dimension: if cube { DIMENSION_CUBE } else { DIMENSION_2D },
                sampler: texture.sampler,
                format: texture.layout.3,
            });
        }
        Ok(out)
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

        // The fragment texture units the technique samples (`scene-plan.md` §5 step 6).
        let used = program_usage(&source.microcode)
            .or_decline(R::Programs)?
            .sampled_units;
        // Geometry (`geometry-streams.md`) from the source the dispatch chose. Under the omission
        // diagnostic, geometry this builder cannot produce is found after the item's state
        // effects, below, and the item is left out there.
        let omit = self.window.omit_unsupported_geometry;
        let (first, palette_base) = match source.geometry {
            GeometrySource::GroupZero { first } | GeometrySource::Static { first } => (first, 0),
            GeometrySource::Skinned { first, palette } => (first, palette),
            GeometrySource::Direct { .. } if omit => (0, 0),
            GeometrySource::Direct { .. } => {
                return geometry_support(group, source.geometry, self.window.group_three_wind);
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
            self.window.pass_layout,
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
        let textures = self
            .targets
            .item_textures(&ItemTextureInputs {
                item,
                source,
                mbi: &mbi,
                pass: self.window.pass,
                memory,
            })
            .transpose()
            .map_err(|e| MainDecline::new(R::TextureSources, e))?;
        // A changed binding applies the primary material state with the window's render mode,
        // then binds the ordinary texture bindings in record order (`scene-plan.md` §5 step 3,
        // `main-group-transitions.md`, "Per primary material").
        let changed = composition.action != BindingAction::Unchanged;
        if changed {
            let mode = u32::try_from(self.pass_sources.render_mode)
                .map_err(|_| missing(R::MaterialValues, "negative render mode"))?;
            primary(&mut self.pipeline, source.flags, source.alpha, mode)
                .or_decline(R::MaterialValues)?;
        }
        let attribute6 = match &textures {
            Some(textures) => {
                if changed {
                    for binding in &textures.ordinary {
                        self.bind_texture(builder, binding)?;
                    }
                }
                // Producer texture bindings, always (§5 step 4).
                for binding in &textures.producer {
                    self.bind_texture(builder, binding)?;
                }
                // A known attribute-6 value becomes the carried current value (§5 step 5).
                let attribute6 = textures
                    .attribute6
                    .clone()
                    .map_err(|e| MainDecline::new(R::GeometryCurrentSix, e))?;
                if let Attribute6Source::Known(value) = attribute6 {
                    self.values.current[6] = Some(value);
                }
                attribute6
            }
            None => {
                // Not supplied: the bindings this item would have made are unknown from here on;
                // the carried attribute-6 value stays as it is.
                self.units_unknown = true;
                Attribute6Source::None
            }
        };
        // The omission diagnostic (`scene-plan.md`, "Omitted items"): the item's state effects
        // above stand, as they do in the guest's stream; its draw-only work below (sampled units,
        // shader controls, raster state, programs, geometry) is not done.
        if omit
            && let Err(decline) =
                geometry_support(group, source.geometry, self.window.group_three_wind)
        {
            assembler
                .omit_last_item(OBLIGATION_OMITTED_GEOMETRY)
                .or_decline(R::Packet)?;
            self.omitted.push(OmittedItem {
                item,
                reason: decline.reason,
            });
            return Ok(());
        }
        if used != 0 && self.units_unknown {
            return Err(MainDecline::new(
                R::TexturedMaterial,
                format!("fragment samples units {used:#06x}; texture sources not supplied"),
            ));
        }

        // Shader controls for the sampled units (`scene-plan.md` §6), the raster state (§5 step
        // 9) and the textures every draw of the item uses (§8 step 6; the units do not change
        // between partitions).
        let controls = scene_plan::shader_controls(
            &self.pipeline,
            &self.units,
            used,
            self.current.grid,
            self.current.surface.record.colour_format(),
            self.window.alpha_window_tail,
            0,
            &alpha_reference,
        )
        .map_err(controls_decline)?;
        let raster = complete_raster(&self.pipeline)?;
        let item_textures = self.item_textures(builder, used)?;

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
                    census: cohort_item.group,
                    source,
                    mbi: &mbi,
                    transform: &transform,
                    partition,
                    palette_base,
                    technique: &technique,
                    controls: &controls,
                    raster,
                    textures: &item_textures,
                    attribute6,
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
        // An output layout without declarations draws the decoded positions: no vertex is
        // produced, whatever the group (`edge-geometry-job.md`, section 3, "Index only").
        let shared = self.deform(&d, &geometry, &streams, key, outputs.is_empty())?;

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
        // Attribute 6 (`scene-plan.md` §8 step 2): a stream source without array 6 leaves the
        // compile view's current value unknown; the carried value is not changed. Reduced
        // fidelity is off, so the default never applies.
        let mut current = self.values.current;
        current[6] = attribute6_view(
            current[6],
            d.attribute6,
            array_mask & (1 << 6) != 0,
            false,
            false,
        )
        .0;
        let (scale, offset) = shader_viewport(&self.current.viewport);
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
                    current,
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
        let sampled: Vec<SampledUnit> = d
            .textures
            .iter()
            .map(|t| SampledUnit {
                unit: t.unit,
                format: t.format,
                dimension: t.dimension,
            })
            .collect();
        let pipeline = add_pipeline(
            builder,
            &pair,
            &sampled,
            packed.stride,
            attributes,
            (
                self.current.binding.colour_format,
                self.current.binding.depth_format,
            ),
            d.raster,
        );
        let vb = builder.add_buffer(OwnedBuffer::Bytes(packed.vertices.clone()));
        let ib = builder.add_buffer(OwnedBuffer::Bytes(ne(&packed.indices)));
        let buffers = uniforms(builder, &pair);
        // Views and native samplers, de-duplicated by the packet (`scene-plan.md` §8 step 6).
        let textures = d
            .textures
            .iter()
            .map(|t| {
                let view = builder.add_view(t.view, t.dimension);
                let sampler = builder.add_sampler(t.sampler);
                (1, t.unit, t.unit, view, sampler)
            })
            .collect();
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
                textures,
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
        index_only: bool,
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
                    draw_batch_byte0: admission_byte0(d.census, mbi),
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
                let environment = self.pass.environment();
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
                self.noninstanced_admission(d, geometry)?;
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
                    draw_batch_byte0: admission_byte0(d.census, mbi),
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
            (3, GeometrySource::Static { .. }) if self.window.group_three_wind && index_only => {
                // Group 3 without produced vertices draws its decoded positions.
                Ok(None)
            }
            (3, GeometrySource::Static { .. }) if self.window.group_three_wind => {
                // `noninstanced-deformation.md`, "Group 3 with the game's wind values".
                self.noninstanced_admission(d, geometry)?;
                // Group 3 reads no tangent, and its 20-byte vertices carry none.
                let inputs = DeformationInputs {
                    group: d.group,
                    wind: self.pass.wind(),
                    material: material_rows()?,
                    origin: std::array::from_fn(|i| be(transform, 0x10 + 4 * i)),
                    positions: bank(1)?,
                    normals: bank(2)?,
                    weights: bank(9)?,
                    tangents: None,
                };
                Ok(Some(self.store.prepare(key, || game_wind(&inputs, budget))))
            }
            (group, geometry) => {
                geometry_support(group, geometry, self.window.group_three_wind).map(|()| None)
            }
        }
    }
}

impl<T: ProgramTranslator> Frame<'_, '_, T> {
    /// The group-3 and group-4 admission (`noninstanced-deformation.md`, "Admission").
    fn noninstanced_admission(
        &self,
        d: &PartitionDraw<'_>,
        geometry: &PartitionGeometry,
    ) -> Result<u32, MainDecline> {
        admit_noninstanced(&DeformationAdmission {
            mesh_group: d.group as u16,
            draw_batch_byte0: admission_byte0(d.census, d.mbi),
            pass_address: self.window.pass,
            draw_batch_byte18: d.mbi[0x18],
            draw_batch_byte1b: d.mbi[0x1b],
            palette_lengths: [
                d.partition.control(slot::PALETTE_0),
                d.partition.control(slot::PALETTE_1),
            ],
            pass_mode: self.pass.mode(),
            pass_workers: self.pass.workers(),
            material_flags: d.source.flags,
            has_tangents: matches!(geometry.lookup(3), Lookup::Found(_)),
        })
        .or_decline(R::DeformationRefused)
    }
}

/// Whether this builder can produce the geometry of an item of `group` with `geometry`: static
/// geometry of a group without a deformation, group 0 with its instance source, group 4 static
/// (ripple), group 11 skinned, and group 3 static (wind) when `group_three_wind`
/// ([`MainWindow::group_three_wind`]). Anything else declines with
/// [`MainDeclineReason::DirectGeometry`] or [`MainDeclineReason::UnsupportedGeometry`], or is
/// left out under [`MainWindow::omit_unsupported_geometry`].
pub fn geometry_support(
    group: u32,
    geometry: GeometrySource,
    group_three_wind: bool,
) -> Result<(), MainDecline> {
    match (group, geometry) {
        (_, GeometrySource::Direct { instanced }) => Err(MainDecline::new(
            R::DirectGeometry,
            format!("direct draw (instanced: {instanced})"),
        )),
        (0, GeometrySource::GroupZero { .. })
        | (4, GeometrySource::Static { .. })
        | (11, GeometrySource::Skinned { .. }) => Ok(()),
        (3, GeometrySource::Static { .. }) if group_three_wind => Ok(()),
        (0 | 3 | 4 | 11, _)
        | (_, GeometrySource::GroupZero { .. } | GeometrySource::Skinned { .. }) => {
            Err(MainDecline::new(
                R::UnsupportedGeometry,
                format!("group {group} with {geometry:?}"),
            ))
        }
        (_, GeometrySource::Static { .. }) => Ok(()),
    }
}

/// Byte 0 of the item record as the deformation admissions read it: the batch group in its high
/// nibble. On v1.0 that is the record's own byte 0. Retail 2.12 keeps the group in bits 6–3
/// (`material-flush-job-v212.md`, "Item groups and order"), so the cohort's carried group goes in
/// the high nibble, over the record's low nibble.
fn admission_byte0(census: u8, mbi: &[u8; 32]) -> u8 {
    (census << 4) | (mbi[0] & 0x0f)
}

/// One partition's inputs.
struct PartitionDraw<'a> {
    item: usize,
    ordinal: usize,
    group: u32,
    /// The cohort item's census group, as the cohort carries it.
    census: u8,
    source: &'a ItemSources,
    mbi: &'a [u8; 32],
    transform: &'a [u8; TRANSFORM_BYTES],
    partition: &'a PartitionRecord,
    palette_base: u32,
    technique: &'a TechniqueSource,
    controls: &'a scene_plan::ControlsWithAlpha,
    raster: RasterState,
    textures: &'a [ItemTexture],
    attribute6: Attribute6Source,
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
    fn texture_formats_follow_the_planner_list() {
        // `scene-plan.md` §8 step 6: RGBA8 1, R8 4 … RG16F 14; nothing else is sampled.
        for code in [1, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14] {
            assert_eq!(sampled_format(code).map(|f| f as u32), Some(code));
        }
        for code in [0, 2, 3, 15, 16, 17] {
            assert_eq!(sampled_format(code), None);
        }
        assert!([2, 15, 16].iter().all(|&c| is_depth_packet_format(c)));
        // Depth descriptor formats are 0x90..=0x93 without the linear (0x20) and unnormalised
        // (0x40) bits.
        let words = |format: u32| [0, 0x0001_0021 | (format << 8), 0, 0, 0, 0, 0, 0];
        assert!(is_depth_descriptor(&words(0x92)));
        assert!(is_depth_descriptor(&words(0xb0)));
        assert!(is_depth_descriptor(&words(0xd3)));
        assert!(!is_depth_descriptor(&words(0x85)));
        assert!(!is_depth_descriptor(&words(0x94)));
        // An image no draw may sample never resolves.
        let image = |format| OwnedImage::attachment(format, 8, 8);
        let images = packet_images(&[image(1), image(15)]);
        assert_eq!((images[0].samples, images[1].samples), (1, 0));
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
