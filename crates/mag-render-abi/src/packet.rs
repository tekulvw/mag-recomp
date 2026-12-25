// C-compatible synchronous views. Owned packet copies never retain these pointers.
use crate::TextureLayout as NativeTextureLayout;
use crate::packet as raw;
use crate::*;
use core::mem::{align_of, offset_of, size_of};
#[repr(C)]
#[derive(Clone, Copy)]
pub struct TextureSlot {
    pub slot: u32,
    pub dimension: u32,
    pub sample_kind: u32,
    pub arrayed: u32,
    pub multisampled: u32,
    pub reserved: u32,
}
#[repr(C)]
#[derive(Clone, Copy)]
pub struct SamplerSlot {
    pub slot: u32,
    pub comparison: u32,
}
#[repr(C)]
#[derive(Clone, Copy)]
pub struct Program {
    pub stage: u32,
    pub reserved: u32,
    pub shader: ShaderStage,
    pub buffers: *const BindingLayout,
    pub buffer_count: u32,
    pub texture_count: u32,
    pub textures: *const TextureSlot,
    pub samplers: *const SamplerSlot,
    pub sampler_count: u32,
    pub vertex_location_count: u32,
    pub vertex_locations: *const u32,
    pub threads: [u32; 3],
    pub reserved1: u32,
}
#[repr(C)]
#[derive(Clone, Copy, PartialEq, Eq, Hash)]
pub struct StencilFace {
    pub compare: u32,
    pub fail: u32,
    pub depth_fail: u32,
    pub pass: u32,
    pub reference: u32,
    pub read_mask: u32,
    pub write_mask: u32,
    pub reserved: u32,
}
#[repr(C)]
#[derive(Clone, Copy)]
pub struct RasterState {
    pub known_fields: u64,
    pub unresolved_obligations: u64,
    pub cull_mode: u32,
    pub front_face: u32,
    pub depth_enabled: u32,
    pub depth_compare: u32,
    pub depth_write: u32,
    pub blend_enabled: u32,
    pub src_rgb: u32,
    pub dst_rgb: u32,
    pub rgb_equation: u32,
    pub src_alpha: u32,
    pub dst_alpha: u32,
    pub alpha_equation: u32,
    pub color_write_mask: u32,
    pub stencil_enabled: u32,
    pub blend_constant: [f32; 4],
    pub front_stencil: StencilFace,
    pub back_stencil: StencilFace,
    pub depth_bounds_enabled: u32,
    pub bias_enabled: u32,
    pub topology: u32,
    pub samples: u32,
    pub depth_bounds_min: f32,
    pub depth_bounds_max: f32,
    pub bias_constant: f32,
    pub bias_slope: f32,
    pub bias_clamp: f32,
    pub reserved: u32,
}
#[repr(C)]
#[derive(Clone, Copy)]
pub struct Pipeline {
    pub vertex_program: u32,
    pub fragment_program: u32,
    pub vertex_stride: u32,
    pub attribute_count: u32,
    pub attributes: *const VertexAttribute,
    pub color_format: u32,
    pub depth_format: u32,
    pub binding_model: u32,
    pub reserved: u32,
    pub textures: *const NativeTextureLayout,
    pub texture_count: u32,
    pub reserved1: u32,
    pub state: RasterState,
}
#[repr(C)]
#[derive(Clone, Copy)]
pub struct Buffer {
    pub role: u32,
    pub reserved: u32,
    pub bytes: *const std::ffi::c_void,
    pub length: u64,
}
#[repr(C)]
#[derive(Clone, Copy)]
pub struct Subresource {
    pub mip: u32,
    pub layer: u32,
    pub width: u32,
    pub height: u32,
    pub depth: u32,
    pub row_bytes: u32,
    pub bytes: *const std::ffi::c_void,
    pub length: u64,
}
#[repr(C)]
#[derive(Clone, Copy)]
pub struct Image {
    pub format: u32,
    pub dimension: u32,
    pub width: u32,
    pub height: u32,
    pub depth: u32,
    pub layers: u32,
    pub mip_count: u32,
    pub samples: u32,
    pub subresources: *const Subresource,
    pub subresource_count: u32,
    pub reserved: u32,
}
#[repr(C)]
#[derive(Clone, Copy)]
pub struct ImageView {
    pub image: u32,
    pub base_mip: u32,
    pub mip_count: u32,
    pub base_layer: u32,
    pub layer_count: u32,
    pub remap: [u32; 4],
    pub reserved: u32,
}
#[repr(C)]
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Sampler {
    pub known_fields: u64,
    pub min_filter: u32,
    pub mag_filter: u32,
    pub mip_filter: u32,
    pub wrap_s: u32,
    pub wrap_t: u32,
    pub wrap_r: u32,
    pub comparison_enabled: u32,
    pub comparison: u32,
    pub lod_min: f32,
    pub lod_max: f32,
    pub lod_bias: f32,
    pub max_anisotropy: f32,
    pub border: [f32; 4],
}
#[repr(C)]
#[derive(Clone, Copy)]
pub struct BufferUse {
    pub buffer: u32,
    pub reserved: u32,
    pub offset: u64,
    pub length: u64,
}
#[repr(C)]
#[derive(Clone, Copy)]
pub struct Binding {
    pub stage: u32,
    pub slot: u32,
    pub view: BufferUse,
}
#[repr(C)]
#[derive(Clone, Copy)]
pub struct TextureUse {
    pub stage: u32,
    pub texture_slot: u32,
    pub sampler_slot: u32,
    pub view: u32,
    pub sampler: u32,
    pub reserved: u32,
}
#[repr(C)]
#[derive(Clone, Copy)]
pub struct Draw {
    pub source_item: u64,
    pub source_partition: u64,
    pub unresolved_obligations: u64,
    pub pipeline: u32,
    pub index_count: u32,
    pub vertices: BufferUse,
    pub indices: BufferUse,
    pub buffers: *const Binding,
    pub buffer_count: u32,
    pub texture_count: u32,
    pub textures: *const TextureUse,
}
#[repr(C)]
#[derive(Clone, Copy)]
pub struct Dispatch {
    pub program: u32,
    pub binding_count: u32,
    pub bindings: *const Binding,
    pub groups: [u32; 3],
    pub reserved: u32,
}
#[repr(C)]
#[derive(Clone, Copy)]
pub struct Pass {
    pub source: Source,
    pub color: Attachment,
    pub depth: Attachment,
    pub draws: *const Draw,
    pub draw_count: u32,
    pub reserved: u32,
}
/// Named extension of Item.reserved; the wire layout is unchanged.
pub const ITEM_DRAW_REQUIRED: u32 = 0;
pub const ITEM_SOURCE_REPEATED: u32 = 1;
pub const ITEM_SOURCE_UPDATE_ONLY: u32 = 2;
pub const ITEM_SOURCE_LISTS_DISABLED: u32 = 3;
pub const ITEM_POC_OMITTED_PRODUCER: u32 = 4;
#[repr(C)]
#[derive(Clone, Copy)]
pub struct Item {
    pub pass: u32,
    /// ITEM_* kind. Source-complete no-draw items remain logical admissions;
    /// explicit POC producer omissions never become admitted items or draws.
    pub reserved: u32,
    pub source_item: u64,
    pub unresolved_obligations: u64,
}
#[repr(C)]
#[derive(Clone, Copy)]
pub struct Desc {
    pub abi_version: u32,
    pub struct_size: u32,
    /// Bit 0: the producer declares unresolved obligations. Validation then
    /// accepts draw-required items with obligations and no draw; admission
    /// omits them (reported in the receipt) but still refuses unresolved
    /// draws. Other bits are invalid.
    pub flags: u32,
    pub reserved: u32,
    pub source: Source,
    pub intended_items: u64,
    pub programs: *const Program,
    pub program_count: u32,
    pub pipeline_count: u32,
    pub pipelines: *const Pipeline,
    pub buffers: *const Buffer,
    pub buffer_count: u32,
    pub image_count: u32,
    pub images: *const Image,
    pub views: *const ImageView,
    pub view_count: u32,
    pub sampler_count: u32,
    pub samplers: *const Sampler,
    pub dispatches: *const Dispatch,
    pub dispatch_count: u32,
    pub pass_count: u32,
    pub passes: *const Pass,
    pub items: *const Item,
    pub item_count: u32,
    pub output_image: u32,
    pub target: *const HostImage,
    pub frame: *const HostFrame,
}
pub fn layout() -> Vec<u32> {
    vec![
        size_of::<raw::TextureSlot>() as u32,
        align_of::<raw::TextureSlot>() as u32,
        offset_of!(raw::TextureSlot, slot) as u32,
        offset_of!(raw::TextureSlot, dimension) as u32,
        offset_of!(raw::TextureSlot, sample_kind) as u32,
        offset_of!(raw::TextureSlot, arrayed) as u32,
        offset_of!(raw::TextureSlot, multisampled) as u32,
        offset_of!(raw::TextureSlot, reserved) as u32,
        size_of::<raw::SamplerSlot>() as u32,
        align_of::<raw::SamplerSlot>() as u32,
        offset_of!(raw::SamplerSlot, slot) as u32,
        offset_of!(raw::SamplerSlot, comparison) as u32,
        size_of::<raw::Program>() as u32,
        align_of::<raw::Program>() as u32,
        offset_of!(raw::Program, stage) as u32,
        offset_of!(raw::Program, reserved) as u32,
        offset_of!(raw::Program, shader) as u32,
        offset_of!(raw::Program, buffers) as u32,
        offset_of!(raw::Program, buffer_count) as u32,
        offset_of!(raw::Program, texture_count) as u32,
        offset_of!(raw::Program, textures) as u32,
        offset_of!(raw::Program, samplers) as u32,
        offset_of!(raw::Program, sampler_count) as u32,
        offset_of!(raw::Program, vertex_location_count) as u32,
        offset_of!(raw::Program, vertex_locations) as u32,
        offset_of!(raw::Program, threads) as u32,
        offset_of!(raw::Program, reserved1) as u32,
        size_of::<raw::StencilFace>() as u32,
        align_of::<raw::StencilFace>() as u32,
        offset_of!(raw::StencilFace, compare) as u32,
        offset_of!(raw::StencilFace, fail) as u32,
        offset_of!(raw::StencilFace, depth_fail) as u32,
        offset_of!(raw::StencilFace, pass) as u32,
        offset_of!(raw::StencilFace, reference) as u32,
        offset_of!(raw::StencilFace, read_mask) as u32,
        offset_of!(raw::StencilFace, write_mask) as u32,
        offset_of!(raw::StencilFace, reserved) as u32,
        size_of::<raw::RasterState>() as u32,
        align_of::<raw::RasterState>() as u32,
        offset_of!(raw::RasterState, known_fields) as u32,
        offset_of!(raw::RasterState, unresolved_obligations) as u32,
        offset_of!(raw::RasterState, cull_mode) as u32,
        offset_of!(raw::RasterState, front_face) as u32,
        offset_of!(raw::RasterState, depth_enabled) as u32,
        offset_of!(raw::RasterState, depth_compare) as u32,
        offset_of!(raw::RasterState, depth_write) as u32,
        offset_of!(raw::RasterState, blend_enabled) as u32,
        offset_of!(raw::RasterState, src_rgb) as u32,
        offset_of!(raw::RasterState, dst_rgb) as u32,
        offset_of!(raw::RasterState, rgb_equation) as u32,
        offset_of!(raw::RasterState, src_alpha) as u32,
        offset_of!(raw::RasterState, dst_alpha) as u32,
        offset_of!(raw::RasterState, alpha_equation) as u32,
        offset_of!(raw::RasterState, color_write_mask) as u32,
        offset_of!(raw::RasterState, stencil_enabled) as u32,
        offset_of!(raw::RasterState, blend_constant) as u32,
        offset_of!(raw::RasterState, front_stencil) as u32,
        offset_of!(raw::RasterState, back_stencil) as u32,
        offset_of!(raw::RasterState, depth_bounds_enabled) as u32,
        offset_of!(raw::RasterState, bias_enabled) as u32,
        offset_of!(raw::RasterState, topology) as u32,
        offset_of!(raw::RasterState, samples) as u32,
        offset_of!(raw::RasterState, depth_bounds_min) as u32,
        offset_of!(raw::RasterState, depth_bounds_max) as u32,
        offset_of!(raw::RasterState, bias_constant) as u32,
        offset_of!(raw::RasterState, bias_slope) as u32,
        offset_of!(raw::RasterState, bias_clamp) as u32,
        offset_of!(raw::RasterState, reserved) as u32,
        size_of::<raw::Pipeline>() as u32,
        align_of::<raw::Pipeline>() as u32,
        offset_of!(raw::Pipeline, vertex_program) as u32,
        offset_of!(raw::Pipeline, fragment_program) as u32,
        offset_of!(raw::Pipeline, vertex_stride) as u32,
        offset_of!(raw::Pipeline, attribute_count) as u32,
        offset_of!(raw::Pipeline, attributes) as u32,
        offset_of!(raw::Pipeline, color_format) as u32,
        offset_of!(raw::Pipeline, depth_format) as u32,
        offset_of!(raw::Pipeline, binding_model) as u32,
        offset_of!(raw::Pipeline, reserved) as u32,
        offset_of!(raw::Pipeline, textures) as u32,
        offset_of!(raw::Pipeline, texture_count) as u32,
        offset_of!(raw::Pipeline, reserved1) as u32,
        offset_of!(raw::Pipeline, state) as u32,
        size_of::<raw::Buffer>() as u32,
        align_of::<raw::Buffer>() as u32,
        offset_of!(raw::Buffer, role) as u32,
        offset_of!(raw::Buffer, reserved) as u32,
        offset_of!(raw::Buffer, bytes) as u32,
        offset_of!(raw::Buffer, length) as u32,
        size_of::<raw::Subresource>() as u32,
        align_of::<raw::Subresource>() as u32,
        offset_of!(raw::Subresource, mip) as u32,
        offset_of!(raw::Subresource, layer) as u32,
        offset_of!(raw::Subresource, width) as u32,
        offset_of!(raw::Subresource, height) as u32,
        offset_of!(raw::Subresource, depth) as u32,
        offset_of!(raw::Subresource, row_bytes) as u32,
        offset_of!(raw::Subresource, bytes) as u32,
        offset_of!(raw::Subresource, length) as u32,
        size_of::<raw::Image>() as u32,
        align_of::<raw::Image>() as u32,
        offset_of!(raw::Image, format) as u32,
        offset_of!(raw::Image, dimension) as u32,
        offset_of!(raw::Image, width) as u32,
        offset_of!(raw::Image, height) as u32,
        offset_of!(raw::Image, depth) as u32,
        offset_of!(raw::Image, layers) as u32,
        offset_of!(raw::Image, mip_count) as u32,
        offset_of!(raw::Image, samples) as u32,
        offset_of!(raw::Image, subresources) as u32,
        offset_of!(raw::Image, subresource_count) as u32,
        offset_of!(raw::Image, reserved) as u32,
        size_of::<raw::ImageView>() as u32,
        align_of::<raw::ImageView>() as u32,
        offset_of!(raw::ImageView, image) as u32,
        offset_of!(raw::ImageView, base_mip) as u32,
        offset_of!(raw::ImageView, mip_count) as u32,
        offset_of!(raw::ImageView, base_layer) as u32,
        offset_of!(raw::ImageView, layer_count) as u32,
        offset_of!(raw::ImageView, remap) as u32,
        offset_of!(raw::ImageView, reserved) as u32,
        size_of::<raw::Sampler>() as u32,
        align_of::<raw::Sampler>() as u32,
        offset_of!(raw::Sampler, known_fields) as u32,
        offset_of!(raw::Sampler, min_filter) as u32,
        offset_of!(raw::Sampler, mag_filter) as u32,
        offset_of!(raw::Sampler, mip_filter) as u32,
        offset_of!(raw::Sampler, wrap_s) as u32,
        offset_of!(raw::Sampler, wrap_t) as u32,
        offset_of!(raw::Sampler, wrap_r) as u32,
        offset_of!(raw::Sampler, comparison_enabled) as u32,
        offset_of!(raw::Sampler, comparison) as u32,
        offset_of!(raw::Sampler, lod_min) as u32,
        offset_of!(raw::Sampler, lod_max) as u32,
        offset_of!(raw::Sampler, lod_bias) as u32,
        offset_of!(raw::Sampler, max_anisotropy) as u32,
        offset_of!(raw::Sampler, border) as u32,
        size_of::<raw::BufferUse>() as u32,
        align_of::<raw::BufferUse>() as u32,
        offset_of!(raw::BufferUse, buffer) as u32,
        offset_of!(raw::BufferUse, reserved) as u32,
        offset_of!(raw::BufferUse, offset) as u32,
        offset_of!(raw::BufferUse, length) as u32,
        size_of::<raw::Binding>() as u32,
        align_of::<raw::Binding>() as u32,
        offset_of!(raw::Binding, stage) as u32,
        offset_of!(raw::Binding, slot) as u32,
        offset_of!(raw::Binding, view) as u32,
        size_of::<raw::TextureUse>() as u32,
        align_of::<raw::TextureUse>() as u32,
        offset_of!(raw::TextureUse, stage) as u32,
        offset_of!(raw::TextureUse, texture_slot) as u32,
        offset_of!(raw::TextureUse, sampler_slot) as u32,
        offset_of!(raw::TextureUse, view) as u32,
        offset_of!(raw::TextureUse, sampler) as u32,
        offset_of!(raw::TextureUse, reserved) as u32,
        size_of::<raw::Draw>() as u32,
        align_of::<raw::Draw>() as u32,
        offset_of!(raw::Draw, source_item) as u32,
        offset_of!(raw::Draw, source_partition) as u32,
        offset_of!(raw::Draw, unresolved_obligations) as u32,
        offset_of!(raw::Draw, pipeline) as u32,
        offset_of!(raw::Draw, index_count) as u32,
        offset_of!(raw::Draw, vertices) as u32,
        offset_of!(raw::Draw, indices) as u32,
        offset_of!(raw::Draw, buffers) as u32,
        offset_of!(raw::Draw, buffer_count) as u32,
        offset_of!(raw::Draw, texture_count) as u32,
        offset_of!(raw::Draw, textures) as u32,
        size_of::<raw::Dispatch>() as u32,
        align_of::<raw::Dispatch>() as u32,
        offset_of!(raw::Dispatch, program) as u32,
        offset_of!(raw::Dispatch, binding_count) as u32,
        offset_of!(raw::Dispatch, bindings) as u32,
        offset_of!(raw::Dispatch, groups) as u32,
        offset_of!(raw::Dispatch, reserved) as u32,
        size_of::<raw::Pass>() as u32,
        align_of::<raw::Pass>() as u32,
        offset_of!(raw::Pass, source) as u32,
        offset_of!(raw::Pass, color) as u32,
        offset_of!(raw::Pass, depth) as u32,
        offset_of!(raw::Pass, draws) as u32,
        offset_of!(raw::Pass, draw_count) as u32,
        offset_of!(raw::Pass, reserved) as u32,
        size_of::<raw::Item>() as u32,
        align_of::<raw::Item>() as u32,
        offset_of!(raw::Item, pass) as u32,
        offset_of!(raw::Item, reserved) as u32,
        offset_of!(raw::Item, source_item) as u32,
        offset_of!(raw::Item, unresolved_obligations) as u32,
        size_of::<raw::Desc>() as u32,
        align_of::<raw::Desc>() as u32,
        offset_of!(raw::Desc, abi_version) as u32,
        offset_of!(raw::Desc, struct_size) as u32,
        offset_of!(raw::Desc, flags) as u32,
        offset_of!(raw::Desc, reserved) as u32,
        offset_of!(raw::Desc, source) as u32,
        offset_of!(raw::Desc, intended_items) as u32,
        offset_of!(raw::Desc, programs) as u32,
        offset_of!(raw::Desc, program_count) as u32,
        offset_of!(raw::Desc, pipeline_count) as u32,
        offset_of!(raw::Desc, pipelines) as u32,
        offset_of!(raw::Desc, buffers) as u32,
        offset_of!(raw::Desc, buffer_count) as u32,
        offset_of!(raw::Desc, image_count) as u32,
        offset_of!(raw::Desc, images) as u32,
        offset_of!(raw::Desc, views) as u32,
        offset_of!(raw::Desc, view_count) as u32,
        offset_of!(raw::Desc, sampler_count) as u32,
        offset_of!(raw::Desc, samplers) as u32,
        offset_of!(raw::Desc, dispatches) as u32,
        offset_of!(raw::Desc, dispatch_count) as u32,
        offset_of!(raw::Desc, pass_count) as u32,
        offset_of!(raw::Desc, passes) as u32,
        offset_of!(raw::Desc, items) as u32,
        offset_of!(raw::Desc, item_count) as u32,
        offset_of!(raw::Desc, output_image) as u32,
        offset_of!(raw::Desc, target) as u32,
        offset_of!(raw::Desc, frame) as u32,
    ]
}

/// Actual canonical source viewport/scissor, not inferred from target extent.
#[repr(C)]
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Viewport {
    pub x: f32,
    pub y: f32,
    pub width: f32,
    pub height: f32,
    pub min_depth: f32,
    pub max_depth: f32,
    pub scissor_x: u32,
    pub scissor_y: u32,
    pub scissor_width: u32,
    pub scissor_height: u32,
    pub known_fields: u32,
    pub reserved: u32,
}
#[repr(C)]
#[derive(Clone, Copy)]
pub struct DescV2 {
    pub abi_version: u32,
    pub struct_size: u32,
    pub base: Desc,
    pub viewports: *const Viewport,
    pub viewport_count: u32,
    pub reserved: u32,
    pub view_dimensions: *const u32,
    pub view_dimension_count: u32,
    pub reserved1: u32,
}
pub fn v2_layout() -> Vec<u32> {
    vec![
        size_of::<Viewport>() as u32,
        align_of::<Viewport>() as u32,
        offset_of!(Viewport, x) as u32,
        offset_of!(Viewport, y) as u32,
        offset_of!(Viewport, width) as u32,
        offset_of!(Viewport, height) as u32,
        offset_of!(Viewport, min_depth) as u32,
        offset_of!(Viewport, max_depth) as u32,
        offset_of!(Viewport, scissor_x) as u32,
        offset_of!(Viewport, scissor_y) as u32,
        offset_of!(Viewport, scissor_width) as u32,
        offset_of!(Viewport, scissor_height) as u32,
        offset_of!(Viewport, known_fields) as u32,
        offset_of!(Viewport, reserved) as u32,
        size_of::<DescV2>() as u32,
        align_of::<DescV2>() as u32,
        offset_of!(DescV2, abi_version) as u32,
        offset_of!(DescV2, struct_size) as u32,
        offset_of!(DescV2, base) as u32,
        offset_of!(DescV2, viewports) as u32,
        offset_of!(DescV2, viewport_count) as u32,
        offset_of!(DescV2, reserved) as u32,
        offset_of!(DescV2, view_dimensions) as u32,
        offset_of!(DescV2, view_dimension_count) as u32,
        offset_of!(DescV2, reserved1) as u32,
    ]
}

/// Independent plane operations. Full-write is an explicit source qualification,
/// never inferred from a draw or discard-load. Image indexes are packet-local.
#[repr(C)]
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct StencilAttachment {
    pub image: u32,
    pub load: u32,
    pub store: u32,
    pub clear_value: u32,
    pub flags: u32,
    pub reserved: u32,
}
#[repr(C)]
#[derive(Clone, Copy)]
pub struct DescV3 {
    pub abi_version: u32,
    pub struct_size: u32,
    pub base: DescV2,
    pub stencils: *const StencilAttachment,
    pub stencil_count: u32,
    pub reserved: u32,
}
pub fn v3_layout() -> Vec<u32> {
    vec![
        size_of::<StencilAttachment>() as u32,
        align_of::<StencilAttachment>() as u32,
        offset_of!(StencilAttachment, image) as u32,
        offset_of!(StencilAttachment, load) as u32,
        offset_of!(StencilAttachment, store) as u32,
        offset_of!(StencilAttachment, clear_value) as u32,
        offset_of!(StencilAttachment, flags) as u32,
        offset_of!(StencilAttachment, reserved) as u32,
        size_of::<DescV3>() as u32,
        align_of::<DescV3>() as u32,
        offset_of!(DescV3, abi_version) as u32,
        offset_of!(DescV3, struct_size) as u32,
        offset_of!(DescV3, base) as u32,
        offset_of!(DescV3, stencils) as u32,
        offset_of!(DescV3, stencil_count) as u32,
        offset_of!(DescV3, reserved) as u32,
    ]
}

/// CPU preparation identity only; never a native GPU/completion ticket.
#[repr(C)]
#[derive(Clone, Copy, Default)]
pub struct Admission {
    pub abi_version: u32,
    pub struct_size: u32,
    pub worker: u64,
    pub token: u64,
    pub native_generation: u64,
    pub source: Source,
    pub intended_items: u64,
    pub draws: u64,
    pub flags: u32,
    pub reserved: u32,
}
pub fn admission_layout() -> Vec<u32> {
    vec![
        size_of::<Admission>() as u32,
        align_of::<Admission>() as u32,
        offset_of!(Admission, abi_version) as u32,
        offset_of!(Admission, struct_size) as u32,
        offset_of!(Admission, worker) as u32,
        offset_of!(Admission, token) as u32,
        offset_of!(Admission, native_generation) as u32,
        offset_of!(Admission, source) as u32,
        offset_of!(Admission, intended_items) as u32,
        offset_of!(Admission, draws) as u32,
        offset_of!(Admission, flags) as u32,
        offset_of!(Admission, reserved) as u32,
    ]
}

#[repr(C)]
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ImageRequirement {
    pub image: u32,
    pub required_initialized_planes: u32,
    pub source_key: u64,
}
pub type ValidateImagePlanes =
    unsafe extern "C" fn(*mut core::ffi::c_void, u64, u64, u64, u32) -> i32;
#[repr(C)]
#[derive(Clone, Copy)]
pub struct ImageBinding {
    pub image: u32,
    pub reserved: u32,
    pub source_key: u64,
    pub host: HostImage,
    pub validate_planes: Option<ValidateImagePlanes>,
}

/// Program.reserved flags: checked compiler-injected Metal stored-depth input.
pub const PROGRAM_STORED_DEPTH_AUX: u32 = 1;

/// One occlusion query of an ABI4 packet: the samples that pass the depth and
/// stencil tests over draws `first_draw .. first_draw + draw_count` of pass
/// `pass` (packet-local indices) are counted and delivered in result slot
/// `slot`. A zero `draw_count` brackets no draw and counts zero.
#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct OcclusionQuery {
    pub pass: u32,
    pub first_draw: u32,
    pub draw_count: u32,
    pub slot: u32,
}
/// DescV4.query_flags: every count must be exact (a precise sample count, not
/// only zero versus nonzero). Backends that cannot count exactly refuse it.
pub const QUERY_PRECISE: u32 = 1;
/// Most queries in one packet: one per draw at most.
pub const MAX_OCCLUSION_QUERIES: u32 = 16384;
/// ABI4 adds a packet-wide occlusion query set to ABI3. Queries are sorted by
/// pass and first draw and never overlap; their slots are exactly
/// `0 .. query_count`. A zero `query_count` (with zero flags and a null table)
/// is the ABI3 packet. Results arrive with the submission's terminal receipt.
#[repr(C)]
#[derive(Clone, Copy)]
pub struct DescV4 {
    pub abi_version: u32,
    pub struct_size: u32,
    pub base: DescV3,
    pub queries: *const OcclusionQuery,
    pub query_count: u32,
    pub query_flags: u32,
}
pub fn v4_layout() -> Vec<u32> {
    vec![
        size_of::<OcclusionQuery>() as u32,
        align_of::<OcclusionQuery>() as u32,
        offset_of!(OcclusionQuery, pass) as u32,
        offset_of!(OcclusionQuery, first_draw) as u32,
        offset_of!(OcclusionQuery, draw_count) as u32,
        offset_of!(OcclusionQuery, slot) as u32,
        size_of::<DescV4>() as u32,
        align_of::<DescV4>() as u32,
        offset_of!(DescV4, abi_version) as u32,
        offset_of!(DescV4, struct_size) as u32,
        offset_of!(DescV4, base) as u32,
        offset_of!(DescV4, queries) as u32,
        offset_of!(DescV4, query_count) as u32,
        offset_of!(DescV4, query_flags) as u32,
        QUERY_PRECISE,
        MAX_OCCLUSION_QUERIES,
    ]
}
/// One depth-colour step of an ABI5 packet (`depth-as-colour.md`, "The packet step"): before
/// pass `before_pass` (or after the last pass when it equals the pass count), every texel of
/// `target_image` is derived from the same texel of the depth image `source_image` with
/// `encoding`. `flags` and `reserved` are zero.
#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct DepthColourStep {
    pub before_pass: u32,
    pub source_image: u32,
    pub target_image: u32,
    pub encoding: u32,
    pub flags: u32,
    pub reserved: u32,
}
/// DepthColourStep.encoding: the A8R8G8B8 lanes of the Z24S8 word into an RGBA8 target.
pub const DEPTH_COLOUR_PACKED_Z24S8: u32 = 1;
/// DepthColourStep.encoding: the clamped depth value into an R32F target.
pub const DEPTH_COLOUR_NORMALISED: u32 = 2;
/// DepthColourStep.encoding: a copy of a colour image into a target of its format
/// (`colour-snapshot.md`, "The packet step").
pub const COLOUR_SNAPSHOT: u32 = 3;
/// Most depth-colour steps in one packet (each runs as one native pass).
pub const MAX_DEPTH_COLOUR_STEPS: u32 = 16;
/// ABI5 adds depth-colour steps to an ABI4 packet. A zero `step_count` (with a null table) is
/// the ABI4 packet.
#[repr(C)]
#[derive(Clone, Copy)]
pub struct DescV5 {
    pub abi_version: u32,
    pub struct_size: u32,
    pub base: DescV4,
    pub steps: *const DepthColourStep,
    pub step_count: u32,
    pub reserved: u32,
}
pub fn v5_layout() -> Vec<u32> {
    vec![
        size_of::<DepthColourStep>() as u32,
        align_of::<DepthColourStep>() as u32,
        offset_of!(DepthColourStep, before_pass) as u32,
        offset_of!(DepthColourStep, source_image) as u32,
        offset_of!(DepthColourStep, target_image) as u32,
        offset_of!(DepthColourStep, encoding) as u32,
        offset_of!(DepthColourStep, flags) as u32,
        offset_of!(DepthColourStep, reserved) as u32,
        size_of::<DescV5>() as u32,
        align_of::<DescV5>() as u32,
        offset_of!(DescV5, abi_version) as u32,
        offset_of!(DescV5, struct_size) as u32,
        offset_of!(DescV5, base) as u32,
        offset_of!(DescV5, steps) as u32,
        offset_of!(DescV5, step_count) as u32,
        offset_of!(DescV5, reserved) as u32,
        DEPTH_COLOUR_PACKED_Z24S8,
        DEPTH_COLOUR_NORMALISED,
        COLOUR_SNAPSHOT,
        MAX_DEPTH_COLOUR_STEPS,
    ]
}
