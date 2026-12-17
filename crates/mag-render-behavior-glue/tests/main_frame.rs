//! One synthetic Main frame from guest memory, end to end:
//! hand-built guest memory → `main_packet::build_main_packet` (adapter-core readers, clean-room
//! plan, `SceneBuilder`) → `mag_render_native::validate_scene_packet_v3`.
//!
//! The frame has items in groups 0 (instanced wind), 1 (static), 4 (ripple), 11 (skinned) and
//! 12 (static, after the group-twelve setup), and a stencil-mask producer pass. A second frame
//! gives every material a fragment program that samples unit 0, with texture bindings and images
//! from the caller. Every byte is synthetic.
//!
//! Every guest value is found by a published rule: items, meshes, materials, techniques and
//! microcode by `material-sources.md`; partition streams and attribute banks by
//! `geometry-streams.md`; fragment built-in rows by `fragment-builtins.md`; group-zero instance
//! rows and the colour pool by `group-zero-deformation.md`; the skinned preparation by
//! `vertex-inputs.md`.
//!
//! The library builds the packet; the cross-checks against the adapter core's own readers stay
//! here.
#![allow(unsafe_code)]

use mag_render_adapter_core::cohort::{CohortBuilder, CohortHeader, OwnedVisibilityCohort};
use mag_render_adapter_core::guest_memory::GuestSnapshot;
use mag_render_adapter_core::main_flow::{MainItemRoute, main_item_route};
use mag_render_adapter_core::mesh_sources::{MeshSource, PartitionChain};
use mag_render_behavior::effects::{
    AttachmentImage, LoadOp, ModuleConstants, SurfaceBinding, producer_viewport,
};
use mag_render_behavior::fragment_builtins::builtin_rows;
use mag_render_behavior::geometry_streams::{
    Lookup, StreamBases, decode_partition, partition_chain, read_partition_streams,
};
use mag_render_behavior::material_sources::{GeometrySource, PassSources, item_sources};
use mag_render_behavior::noninstanced::{DeformationInputs, deform_game_wind};
use mag_render_behavior::pass_layout::{
    PassLayout, RETAIL_V1 as PASS_V1, RETAIL_V212 as PASS_V212,
};
use mag_render_behavior::producers::{
    GenerationSource, ProducerLayout, RETAIL_V1, RETAIL_V212, RendererObject, acquire, renderer,
};
use mag_render_behavior::program_compilation::{
    CompileError, FragmentTranslation, NativeProgram, ProgramCompiler, ProgramTranslator,
    ShaderControls, Variant, VertexTranslation,
};
use mag_render_behavior::rsx_location::FixedAddressMap;
use mag_render_behavior::scene_plan::{Attribute6Source, Selection, SourceIdentity};
use mag_render_behavior::setup::{
    MainSetupRecord, PipelineState, decode_inherited_snapshot, inherited_snapshot_methods, v212,
};
use mag_render_behavior::surfaces::{
    SelectedSurface, ViewportConstants, map_viewport, select, source_viewport, table_position,
};
use mag_render_behavior::texture::TextureUnitRecord;
use mag_render_behavior::transitions::BOUNDS_RANGE;
use mag_render_behavior_glue::SnapshotMemory;
use mag_render_behavior_glue::abi::{
    DIMENSION_2D, DIMENSION_CUBE, OwnedBuffer, OwnedImage, OwnedProgram, OwnedSubresource,
    SceneBuilder, packet_viewport,
};
use mag_render_behavior_glue::deformation::{DeformationKey, DeformationStore};
use mag_render_behavior_glue::main_packet::{
    ItemTextureInputs, ItemTextureSources, MainBudgets, MainDecline, MainDeclineReason, MainPacket,
    MainSetupSource, MainTargets, MainWindow, MaterialTextureBinding, OBLIGATION_OMITTED_GEOMETRY,
    OmittedItem, TextureRequest, build_main_packet,
};
use mag_render_behavior_glue::packet::PRODUCER_IDENTITY;
use mag_render_behavior_glue::programs::RsxTranslator;
use std::cell::{Cell, RefCell};
use std::sync::Arc;

// --- Guest memory ----------------------------------------------------------------------------

// --- Guest memory ----------------------------------------------------------------------------

const BASE: u32 = 0x1_0000;
const SIZE: usize = 0x8_0000;

struct Guest(Vec<u8>);

impl Guest {
    fn new() -> Self {
        Self(vec![0; SIZE])
    }
    fn at(&mut self, address: u32, length: usize) -> &mut [u8] {
        let start = (address - BASE) as usize;
        &mut self.0[start..start + length]
    }
    fn bytes(&mut self, address: u32, bytes: &[u8]) {
        self.at(address, bytes.len()).copy_from_slice(bytes);
    }
    fn u8(&mut self, address: u32, value: u8) {
        self.bytes(address, &[value]);
    }
    fn u16(&mut self, address: u32, value: u16) {
        self.bytes(address, &value.to_be_bytes());
    }
    fn u32(&mut self, address: u32, value: u32) {
        self.bytes(address, &value.to_be_bytes());
    }
    fn f32(&mut self, address: u32, value: f32) {
        self.u32(address, value.to_bits());
    }
    fn words(&mut self, address: u32, words: &[u32]) {
        for (i, w) in words.iter().enumerate() {
            self.u32(address + 4 * i as u32, *w);
        }
    }
    fn floats(&mut self, address: u32, values: &[f32]) {
        for (i, v) in values.iter().enumerate() {
            self.f32(address + 4 * i as u32, *v);
        }
    }
}

// Layout of the synthetic image.
const TOC: u32 = 0x8_0000;
const RENDERER: u32 = 0x2_0000;
const PARAMS: u32 = 0x2_4000;
const JITTER: u32 = 0x2_5800;
const COMMON_VC: u32 = 0x2_5a00;
const VP_TABLE: u32 = 0x2_6000;
const FP_TABLE: u32 = 0x2_6400;
const VECTORS: u32 = 0x2_7000;
const PRODUCER_VP: u32 = 0x2_8000;
const PRODUCER_FP: u32 = 0x2_8200;
const SETUP_RECORD: u32 = 0x2_f000;
const PASS: u32 = 0x3_0000;
const GROUP12_DESCRIPTORS: u32 = 0x3_1000;
const ENVIRONMENT: u32 = 0x3_1800;
const MATERIALS: u32 = 0x3_2000;
const CHUNK: u32 = 0x3_8000;
/// The asset-bank base at `PASS+0x284`, also the geometry resource base `G`.
const ASSET_BANK: u32 = 0x3_c000;
const MESHES: u32 = 0x4_0000;
const PARTITIONS: u32 = 0x4_2000;
const STREAMS: u32 = 0x5_0000;
const INSTANCE_ROWS: u32 = 0x6_0000;
const PALETTE: u32 = 0x6_8000;
const COLOUR_POOL: u32 = 0x6_c000;
/// The colour pool's RSX location: main memory, I/O offset `0x200010` (I/O page 2).
const COLOUR_POOL_LOCATION: u32 = 0x8020_0010;
/// Material bytes per item: `MBI+0x1C` length units of 16 bytes.
const MATERIAL_UNITS: u32 = 0x30;
const STENCIL_BANK: u32 = 0x4000;
const RESTORE_BANK: u32 = 0x41c;

const W: u32 = 64;
const H: u32 = 64;

/// The items: (group, material index).
const ITEMS: [(u32, u32); 5] = [(0, 1), (1, 0), (4, 0), (11, 2), (12, 0)];

fn surface_record(position: u32) -> [u32; 21] {
    let mut w = [0u32; 21];
    w[1] = W << 16;
    w[2] = H << 16;
    w[3] = 8 | (2 << 5);
    w[4] = 4 * W;
    w[8] = 0x10_0000 * (position + 1);
    w[12] = 0xfeed_0000;
    w[16] = 0x80_0000 + 0x10_0000 * position;
    w[17] = 4 * W;
    w[18] = 0xfeed_0000;
    w
}

/// One-instruction vertex program: input 0 to the position output.
fn mov() -> [u32; 4] {
    let src = 0x1b02;
    [
        (1 << 30) | (63 << 15),
        (1 << 22) | (src >> 9),
        (src & 511) << 23,
        (15 << 13) | 1,
    ]
}

fn half_exchanged(words: &[u32]) -> Vec<u8> {
    words
        .iter()
        .flat_map(|w| w.rotate_left(16).to_be_bytes())
        .collect()
}

/// A fragment program with one inline constant row.
fn constant_fragment() -> Vec<u8> {
    half_exchanged(&[
        (1 << 24) | (15 << 9) | 1,
        2 | 0x1c800 | (7 << 18),
        0x1c800,
        0x1c800,
        1f32.to_bits(),
        0,
        0,
        1f32.to_bits(),
    ])
}

/// A fragment program that samples unit 0.
fn texture_fragment() -> Vec<u8> {
    half_exchanged(&[
        (0x17 << 24) | (15 << 9) | (4 << 13) | 1,
        1 | 0x1c800 | (7 << 18),
        0x1c800,
        0x1c800,
    ])
}

/// A vertex program object: header, one instruction at offset 32.
fn vertex_object() -> Vec<u8> {
    let mut b = vec![0u8; 48];
    b[0..2].copy_from_slice(&1u16.to_be_bytes());
    b[4..8].copy_from_slice(&1u32.to_be_bytes());
    b[8..12].copy_from_slice(&1u32.to_be_bytes());
    b[18..20].copy_from_slice(&32u16.to_be_bytes());
    for (i, w) in mov().iter().enumerate() {
        b[32 + 4 * i..36 + 4 * i].copy_from_slice(&w.to_be_bytes());
    }
    b
}

/// Positions of the partitions' vertices (float4 rows).
const VERTICES: [[f32; 4]; 3] = [
    [-0.5, -0.5, 0.25, 1.0],
    [0.5, -0.5, 0.25, 1.0],
    [0.0, 0.5, 0.25, 1.0],
];

fn build_guest() -> Guest {
    build_guest_for(&RETAIL_V1)
}

/// The frame's guest memory, with the producer globals and registry entries where `layout`
/// puts them, and v1.0's pass record.
fn build_guest_for(layout: &ProducerLayout) -> Guest {
    build_guest_with(layout, &PASS_V1)
}

/// The frame's guest memory, with the producer inputs where `layout` puts them and the pass
/// record's fields where `pass` puts them.
fn build_guest_with(layout: &ProducerLayout, pass: &PassLayout) -> Guest {
    let mut g = Guest::new();
    let at = |displacement: i32| TOC.wrapping_add_signed(displacement);
    let slots = &layout.globals;

    // Producer globals around the TOC.
    for (displacement, value) in [
        (slots.renderer, RENDERER),
        (slots.params, PARAMS),
        (slots.jitter, JITTER),
        (slots.common_vc, COMMON_VC),
        (slots.vp_table, VP_TABLE),
        (slots.fp_table, FP_TABLE),
        (slots.v_one, VECTORS),
        (slots.s_depth, VECTORS + 0x10),
        (slots.basis_a, VECTORS + 0x20),
        (slots.basis_b, VECTORS + 0x30),
        (slots.basis_c, VECTORS + 0x40),
    ] {
        g.u32(at(displacement), value);
    }
    for (displacement, value) in [
        (slots.z0, 0.0),
        (slots.z1, 1.0),
        (slots.t_lo, -1.0),
        (slots.t_hi, 1.0),
        (slots.t_far, 3.0),
        (slots.t_uvfar, 2.0),
        (slots.vp_hx, 0.5),
        (slots.vp_hy, -0.5),
        (slots.clip_min, 0.0),
        (slots.clip_max, 1.0),
    ] {
        g.f32(at(displacement), value);
    }

    // Renderer: surface table, descriptors, bank zero enabled.
    for position in 0..8 {
        g.words(
            RENDERER + renderer::SURFACE_TABLE + 84 * position,
            &surface_record(position),
        );
    }
    let s = table_position(1, 0) as u32;
    g.words(
        RENDERER + renderer::SURFACE_DESCRIPTORS + 32 * s,
        &[
            0x10_0000 * (s + 1),
            0x0001_8521,
            0x0003_0303,
            0x8000_0000,
            0xaae4,
            0x0202_0000,
            (W << 16) | H,
            4 * W,
        ],
    );
    g.u32(RENDERER + renderer::SURFACE_BRANCH, 1);
    g.u8(RENDERER + renderer::STENCIL_BRANCH, 1);

    // Producer programs: stencil mask (v1.0: vertex 3, fragment 0x41).
    let (stencil_vertex, stencil_fragment) = layout.registry.stencil;
    g.u32(VP_TABLE + 12 * stencil_vertex + 4, PRODUCER_VP);
    g.bytes(PRODUCER_VP, &vertex_object());
    let fragment = texture_fragment();
    g.u32(FP_TABLE + 16 * stencil_fragment + 4, PRODUCER_FP);
    g.u32(
        FP_TABLE + 16 * stencil_fragment + 8,
        24 + fragment.len() as u32,
    );
    g.u32(PRODUCER_FP, fragment.len() as u32);
    g.u32(PRODUCER_FP + 8, 0x40);
    g.u32(PRODUCER_FP + 16, 24);
    g.bytes(PRODUCER_FP + 24, &fragment);

    // Main setup record: lists on, initial bank 0 (stencil mask), restore bank.
    g.u8(SETUP_RECORD + 0x4c, 1);
    g.u32(SETUP_RECORD + 0x50, STENCIL_BANK);
    g.u32(SETUP_RECORD + 0x6c, RESTORE_BANK);

    // Pass object: its own binding payload, render mode 0, no override, the asset bank.
    let at = |offset: u32| PASS + offset;
    g.u32(at(pass.self_reference), PASS);
    g.u32(at(pass.asset_bank), ASSET_BANK);
    g.f32(at(pass.alpha_modulation), 0.5);
    g.f32(at(pass.depth_anchor), 2.0);
    g.floats(
        at(pass.view),
        &[
            1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0,
        ],
    );
    g.f32(at(pass.binding_lane3), 7.0);
    g.u32(at(pass.unit11_full), GROUP12_DESCRIPTORS);
    g.floats(at(pass.distance_words), &[10.0, 20.0, 30.0, 1.0, 2.0, 4.0]);
    g.u32(at(pass.control), 3);
    g.floats(
        at(pass.water_rows),
        &[1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0],
    );
    g.u32(at(pass.unit12_compact), GROUP12_DESCRIPTORS + 0x40);
    g.u32(at(pass.unit13_compact), GROUP12_DESCRIPTORS + 0x60);
    g.f32(at(pass.depth_scale), 1.0);
    g.u32(at(pass.workers), 2);
    g.u32(at(pass.geometry_mode), 8);
    g.u32(at(pass.environment), ENVIRONMENT);
    g.floats(at(pass.wind), &[1.0, 0.0, 0.5, 0.5, 12.5]);
    g.words(
        GROUP12_DESCRIPTORS,
        &[
            0x10,
            0x0001_8521,
            0,
            0x8000_0000,
            0xaae4,
            0x0202_0000,
            0x0010_0010,
            0,
            64,
            0,
            0,
            0,
        ],
    );
    g.words(
        GROUP12_DESCRIPTORS + 0x40,
        &[
            0x20,
            0x0001_8521,
            0,
            0x8000_0000,
            0xaae4,
            0x0202_0000,
            0x0010_0010,
            64,
        ],
    );
    g.words(
        GROUP12_DESCRIPTORS + 0x60,
        &[
            0x30,
            0x0001_8521,
            0,
            0x8000_0000,
            0xaae4,
            0x0202_0000,
            0x0010_0010,
            64,
        ],
    );
    // View environment rows E0..E3 at +0x10..+0x40.
    for row in 0..4u32 {
        let mut values = [0.0f32; 4];
        values[row as usize] = 1.0;
        g.floats(ENVIRONMENT + 0x10 + 16 * row, &values);
    }

    // Materials: 0 ordinary, 1 group-zero (flag bit 0), 2 skinned (flag 0x20).
    for (index, flags) in [(0u32, 0u32), (1, 0x01), (2, 0x20)] {
        let m = MATERIALS + 0x400 * index;
        g.floats(
            m,
            &[0.5, 1.0, 0.0, 1.0, 0.5, 0.25, 2.0, 0.0, 0.25, 1.0, 4.0, 0.0],
        );
        g.u32(m + 0x38, CHUNK);
        g.u16(m + 0x44, 0x100);
        g.u16(m + 0x46, 0x200);
        g.u16(m + 0x48, 0x80);
        g.u16(m + 0x4a, 0x2c0);
        g.u16(m + 0x4c, 1);
        g.u32(m + 0x58, flags);
        g.u8(m + 0x5c, 51);
        // Technique map record 0: table index (and membership bit) 0, flags bit 7 (transform rows).
        g.u8(m + 0x80 + 1, 0);
        g.bytes(m + 0x88, &(1u64 << 7).to_be_bytes());
        // Technique table entry 0: the chunk at the resource base, 0x140 bytes.
        g.words(m + 0x2c0, &[0, 0x140]);
        // One 4-float parameter to fragment slot 0; its destination word is chunk +0x100.
        g.u32(m + 0x100 + 4, 1);
        g.u8(m + 0x100 + 10, 7);
        g.u16(m + 0x100 + 12, 0x100);
        g.floats(m + 0x200, &[0.25, 0.5, 0.75, 1.0]);
        if index == 0 {
            // One alpha-transfer built-in (kind 3) to fragment slot 0, destination chunk +0x104.
            g.u16(m + 0x42, 0x2e0);
            g.u8(m + 0x53, 1);
            g.words(m + 0x2e0, &[0, 3, 1, 0x104]);
        }
    }

    // Technique chunk (shared): objects a, b, vertex and fragment descriptors, programs.
    g.u32(CHUNK, 0x10);
    g.u32(CHUNK + 0x10 + 12, 0x10);
    g.u32(CHUNK + 0x20 + 12, 0x20);
    g.u32(CHUNK + 0x20 + 16, 0x40);
    g.u32(CHUNK + 0x40 + 16, 0x40);
    g.u32(CHUNK + 0x60 + 16, 0x60);
    g.bytes(CHUNK + 0x80, &vertex_object());
    let microcode = constant_fragment();
    g.u32(CHUNK + 0xc0, microcode.len() as u32);
    g.u32(CHUNK + 0xc0 + 8, 0x40);
    // Storage word: tag 2, asset-bank offset 0.
    g.u32(CHUNK + 0xc0 + 12, 0x2);
    // Relocation directory: slot 0 → list at +0x30 naming inline row 1 (byte offset 16).
    g.u32(CHUNK + 0xc0 + 24, 0x30);
    g.u16(CHUNK + 0xc0 + 0x30, 1);
    g.u16(CHUNK + 0xc0 + 0x32, 1);
    g.u32(CHUNK + 0x100, 3 << 24);
    g.u32(CHUNK + 0x104, 3 << 24);
    g.bytes(ASSET_BANK, &microcode);

    // Meshes and partitions, one per item.
    for (index, &(group, _)) in ITEMS.iter().enumerate() {
        let index = index as u32;
        let mesh = MESHES + 0x100 * index;
        let partition = PARTITIONS + 0x300 * index;
        let streams = STREAMS + 0x1000 * index;
        g.floats(mesh + 0x20, &[1.0, 2.0, 3.0, 4.0]);
        g.u32(mesh + 0x34, 2);
        // The first partition, relative to the geometry resource base (bit 31 ignored).
        g.u32(mesh + 0x50, 0x8000_0000 | (partition - ASSET_BANK));
        g.u32(
            mesh + 0x9c,
            if matches!(group, 1 | 4 | 12) {
                0x1000
            } else {
                0
            },
        );
        g.u8(mesh + 0xa2, 1);
        g.u16(mesh + 0xbc, group as u16);
        let stream = |k: u32| partition + 0x30 + 8 * k;

        // Configuration (slot 19): position codec, secondary layout 255, output selector,
        // V = K = 3.
        let codec: u8 = match group {
            1 => 0,
            12 => 6,
            _ => 255,
        };
        let mut config = [0u8; 16];
        config[2] = codec;
        config[3] = 255;
        config[4] = if group == 0 { 0 } else { 4 };
        config[8..10].copy_from_slice(&3u16.to_be_bytes());
        config[10..12].copy_from_slice(&3u16.to_be_bytes());
        if group == 11 {
            config[0] = 0x83;
            config[6] = 17;
            config[12..].fill(0xff);
        }
        g.bytes(streams + 0x600, &config);
        g.words(stream(19), &[16, streams + 0x600]);

        // Custom output layout (slot 0): one float3 position (semantic 1) in register 0.
        g.bytes(
            streams + 0x700,
            &[1, 16, 0, 0, 0, 0, 0, 0, 0, 2, 3, 1, 12, 0, 0, 0],
        );
        g.words(stream(0), &[16, streams + 0x700]);

        // Index list (slot 1): big-endian u16.
        g.bytes(streams + 0x400, &[0, 0, 0, 1, 0, 2]);
        g.words(stream(1), &[6, streams + 0x400]);

        // Vertex data (slot 7).
        match codec {
            0 => {
                for (v, p) in VERTICES.iter().enumerate() {
                    g.floats(streams + 12 * v as u32, &p[..3]);
                }
                g.words(stream(7), &[36, streams]);
            }
            6 => {
                for (v, p) in VERTICES.iter().enumerate() {
                    for (lane, value) in p[..3].iter().enumerate() {
                        g.u16(streams + 6 * v as u32 + 2 * lane as u32, half(*value));
                    }
                }
                g.words(stream(7), &[18, streams]);
                // A secondary list (slot 10, described by slot 21): float normals, stride 16.
                g.bytes(
                    streams + 0x800,
                    &[1, 16, 0, 0, 0, 0, 0, 0, 0, 2, 3, 2, 12, 0, 0, 0],
                );
                g.words(stream(21), &[16, streams + 0x800]);
                g.floats(streams + 0x900, &[0.0, 0.0, 1.0, 0.0].repeat(3));
                g.u32(stream(10) + 4, streams + 0x900);
                g.u16(partition + 0x0a, 48);
            }
            _ => {
                // Stride 32: float position at 0, packed spherical normal (codec 9) at 12,
                // unsigned-byte weights at 16, packed tangent (codec 6) at 20.
                let normal = (511u32 << 14) | (511 << 4) | 11;
                for (v, p) in VERTICES.iter().enumerate() {
                    let row = streams + 32 * v as u32;
                    g.floats(row, &p[..3]);
                    g.bytes(row + 12, &normal.to_be_bytes()[1..]);
                    g.bytes(row + 16, &[255, 128, 64, 0]);
                    g.u32(row + 20, 0x0000_03ff);
                }
                g.words(stream(7), &[96, streams]);
                let mut table = vec![4u8, 32, 0, 0, 0, 0, 0, 0];
                table.extend([0, 2, 3, 1, 12, 0, 0, 0]);
                table.extend([12, 9, 3, 2, 3, 0, 0, 0]);
                table.extend([16, 4, 4, 9, 4, 0, 0, 0]);
                table.extend([20, 6, 4, 3, 4, 0, 0, 0]);
                g.bytes(streams + 0x500, &table);
                g.words(stream(20), &[table.len() as u32, streams + 0x500]);
            }
        }
        g.u32(partition + 0xfc, 1);
        if group == 11 {
            // One palette matrix in segment 0 at PALETTE + 0x10 (the slot-3 address word is
            // replaced by the palette base); influences in slot 5.
            g.u16(partition + 0x14, 0x10);
            g.words(stream(3), &[48, 0]);
            g.floats(
                PALETTE + 0x10,
                &[1.0, 0.0, 0.0, 0.25, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0],
            );
            g.bytes(streams + 0xa00, &[255, 0, 0, 0, 0, 0, 0, 0].repeat(3));
            g.words(stream(5), &[24, streams + 0xa00]);
        }
    }
    // Group-zero instance rows (two instances) and colour pool.
    g.u16(INSTANCE_ROWS, 0x3c00);
    g.u16(INSTANCE_ROWS + 6, 0x3c00);
    g.u16(INSTANCE_ROWS + 14, 0x3c00);
    g.u16(INSTANCE_ROWS + 16 + 2, 0x3800);
    g.u16(INSTANCE_ROWS + 16 + 6, 0x3800);
    g.u16(INSTANCE_ROWS + 16 + 14, 0x3c00);
    g.bytes(COLOUR_POOL, &[200, 100, 50, 255].repeat(8));
    g
}

/// The rebased half of a value that has one (sign, exponent `E − 15`, ten mantissa bits).
fn half(value: f32) -> u16 {
    if value == 0.0 {
        return 0;
    }
    let bits = value.to_bits();
    let exponent = (bits >> 23) & 0xff;
    assert_eq!(bits & 0x1fff, 0, "exact in a rebased half");
    (((bits >> 16) & 0x8000) | ((exponent - 112) << 10) | ((bits >> 13) & 0x3ff)) as u16
}

/// The GCM address map: I/O page 2 holds the colour pool.
fn address_map() -> FixedAddressMap {
    FixedAddressMap {
        local: None,
        io_pages: vec![(2, COLOUR_POOL - 0x10)],
    }
}

/// The 112-byte transform record of item `index`.
fn transform(index: usize, group: u32) -> [u8; 112] {
    let mut t = [0u8; 112];
    let mut put =
        |at: usize, value: f32| t[at..at + 4].copy_from_slice(&value.to_bits().to_be_bytes());
    put(0x0c, 1.0);
    put(0x10, index as f32);
    put(0x1c, 1.0);
    for row in 0..4 {
        put(0x20 + 20 * row, 1.0);
    }
    if group == 0 {
        // Instance rows at G + offset; the colour pool at an RSX main-memory location.
        t[0x60..0x64]
            .copy_from_slice(&(0x8000_0000u32 | (INSTANCE_ROWS - ASSET_BANK)).to_be_bytes());
        t[0x64..0x68].copy_from_slice(&COLOUR_POOL_LOCATION.to_be_bytes());
        t[0x6c] = 2;
    }
    t
}

fn item_mbi(index: usize, group: u32, material: u32) -> [u8; 32] {
    let mut mbi = [0u8; 32];
    mbi[0] = (group << 4) as u8;
    // Technique selector byte 0; the primary material address (bits 31–8) and its length.
    mbi[4] = 0;
    let address = MATERIALS + 0x400 * material;
    mbi[6..9].copy_from_slice(&address.to_be_bytes()[0..3]);
    mbi[0x1c..0x20].copy_from_slice(&MATERIAL_UNITS.to_be_bytes());
    // The mesh index: the mesh's address in 16-byte units.
    let mesh = MESHES + 0x100 * index as u32;
    mbi[0x0c..0x10].copy_from_slice(&(mesh / 16).to_be_bytes());
    if group == 11 {
        mbi[20..24].copy_from_slice(&PALETTE.to_be_bytes());
    }
    mbi
}

// --- Plan inputs -------------------------------------------------------------------------------

fn be(bytes: &[u8], at: usize) -> u32 {
    u32::from_be_bytes([bytes[at], bytes[at + 1], bytes[at + 2], bytes[at + 3]])
}

fn snapshot_state() -> (PipelineState, [TextureUnitRecord; 16]) {
    // A fully known inherited state: front face CCW, cull back, blend factors one/zero and add,
    // depth LEQUAL, alpha ALWAYS, stencil faces ALWAYS/KEEP, every mask on, no offset, no bounds.
    let values = [
        (0x1834, 0x901),
        (0x1830, 0x405),
        (0x314, 0x0001_0001),
        (0x318, 0),
        (0x320, 0x8006_8006),
        (0xa6c, 0x203),
        (0x308, 0x207),
        (0x324, 0x0101_0101),
        (0x370, 0xffff),
        (0x388, 0x3f80_0000),
    ];
    let mut pairs: Vec<(u32, u32)> = inherited_snapshot_methods()
        .into_iter()
        .map(|m| (m, 0))
        .collect();
    for (method, value) in values {
        pairs.iter_mut().find(|(m, _)| *m == method).unwrap().1 = value;
    }
    for base in [0x32c, 0x34c] {
        for (i, value) in [0xff, 0x207, 0, 0xff, 0x1e00, 0x1e00, 0x1e00]
            .into_iter()
            .enumerate()
        {
            pairs
                .iter_mut()
                .find(|(m, _)| *m == base + 4 * i as u32)
                .unwrap()
                .1 = value;
        }
    }
    let state = decode_inherited_snapshot(&pairs).unwrap();
    (state.pipeline, state.texture_units)
}

// --- The window ------------------------------------------------------------------------------

const SOURCE: SourceIdentity = SourceIdentity {
    engine_update: 1,
    cohort: 2,
    publication: 9,
    pass_occurrence: 4,
};

/// The cohort of `ITEMS` through the adapter core's builder, for the window `source`.
fn cohort(source: &SourceIdentity) -> OwnedVisibilityCohort {
    let mut counts = [[0u32; 16]; 4];
    for &(group, _) in &ITEMS {
        counts[0][group as usize] += 1;
    }
    let header = CohortHeader {
        vm: 1,
        source_invocation: source.cohort,
        ppu_owner: 3,
        pass_occurrence: source.pass_occurrence,
        execution_update: source.engine_update,
        camera: 0,
        group_counts: counts,
    };
    let mut cohort = CohortBuilder::new(header, 64, 1 << 20).unwrap();
    for (index, &(group, material)) in ITEMS.iter().enumerate() {
        cohort
            .push(
                0,
                index as u16,
                item_mbi(index, group, material),
                Some(transform(index, group)),
            )
            .unwrap();
    }
    cohort.finish().unwrap()
}

fn window<'a>(
    memory: &'a SnapshotMemory<'a>,
    cohort: &'a OwnedVisibilityCohort,
    map: &'a FixedAddressMap,
    source: SourceIdentity,
) -> MainWindow<'a> {
    window_for(memory, cohort, map, source, &RETAIL_V1)
}

fn window_for<'a>(
    memory: &'a SnapshotMemory<'a>,
    cohort: &'a OwnedVisibilityCohort,
    map: &'a FixedAddressMap,
    source: SourceIdentity,
    layout: &'a ProducerLayout,
) -> MainWindow<'a> {
    window_with(memory, cohort, map, source, layout, &PASS_V1)
}

fn window_with<'a>(
    memory: &'a SnapshotMemory<'a>,
    cohort: &'a OwnedVisibilityCohort,
    map: &'a FixedAddressMap,
    source: SourceIdentity,
    layout: &'a ProducerLayout,
    pass_layout: &'a PassLayout,
) -> MainWindow<'a> {
    let (pipeline, units) = snapshot_state();
    MainWindow {
        memory,
        toc: TOC,
        producer_layout: layout,
        pass: PASS,
        pass_layout,
        setup: MainSetupSource::Record(SETUP_RECORD),
        cohort,
        source,
        pipeline,
        units,
        address_map: map,
        sample_grid: (1, 1),
        target_index: 0,
        colour_target: Some(1),
        // Supplied on v1.0; 2.12 reads it from the renderer, whose selection controls are clear
        // here, so it is enabled on both.
        generation: (layout.generation == GenerationSource::Supplied).then_some(1),
        alpha_window_tail: [0; 3],
        budgets: MainBudgets::default(),
        // The v1.0 window declines at the lighting producer.
        producers: Default::default(),
        omit_unsupported_geometry: false,
        // The v1.0 window declines at group-3 wind.
        group_three_wind: false,
    }
}

/// The caller's attachments: the Main colour and depth images, and the stencil-mask target's
/// depth. Every other surface of the table shares the Main images.
fn targets(
    builder: &mut SceneBuilder,
    renderer: &RendererObject,
    main: &SelectedSurface,
) -> Result<Vec<SurfaceBinding>, String> {
    let mask_target = select(renderer, 1, 0).map_err(|e| format!("{e:?}"))?;
    let main_colour = builder.add_image(OwnedImage::attachment(1, W, H));
    let main_depth = builder.add_image(OwnedImage::attachment(15, W, H));
    let mask_depth = builder.add_image(OwnedImage::attachment(15, W, H));
    builder.output_image = main_colour;
    let binding = |address, colour, depth| SurfaceBinding {
        address,
        physical: (W, H),
        colour_format: 1,
        depth_format: 15,
        colour: Some(AttachmentImage {
            image: colour,
            load: LoadOp::Load,
        }),
        depth: Some(AttachmentImage {
            image: depth,
            load: LoadOp::Load,
        }),
        stencil: Some(AttachmentImage {
            image: depth,
            load: LoadOp::Load,
        }),
        depth_initialised: true,
        stencil_initialised: true,
    };
    let mut bindings = vec![
        binding(main.address, main_colour, main_depth),
        binding(mask_target.address, main_colour, mask_depth),
    ];
    for entry in &renderer.surface_table {
        if bindings.iter().all(|b| b.address != entry.address) {
            bindings.push(binding(entry.address, main_colour, main_depth));
        }
    }
    Ok(bindings)
}

/// Builds one retail v1.0 frame over `guest` with the caller's caches.
fn build<T: ProgramTranslator>(
    guest: &Guest,
    source: SourceIdentity,
    compiler: &mut ProgramCompiler<T>,
    store: &mut DeformationStore,
) -> Result<MainPacket, MainDecline> {
    build_for(guest, &RETAIL_V1, source, compiler, store)
}

/// Builds one frame over `guest`, reading the producer inputs with `layout`.
fn build_for<T: ProgramTranslator>(
    guest: &Guest,
    layout: &ProducerLayout,
    source: SourceIdentity,
    compiler: &mut ProgramCompiler<T>,
    store: &mut DeformationStore,
) -> Result<MainPacket, MainDecline> {
    build_with_pass(guest, layout, &PASS_V1, source, compiler, store)
}

/// Builds one frame over `guest`, reading the producer inputs with `layout` and the pass record
/// with `pass`.
fn build_with_pass<T: ProgramTranslator>(
    guest: &Guest,
    layout: &ProducerLayout,
    pass: &PassLayout,
    source: SourceIdentity,
    compiler: &mut ProgramCompiler<T>,
    store: &mut DeformationStore,
) -> Result<MainPacket, MainDecline> {
    let memory = SnapshotMemory(GuestSnapshot::new(BASE, &guest.0).unwrap());
    let cohort = cohort(&source);
    let map = address_map();
    let mut targets = targets;
    build_main_packet(
        &window_with(&memory, &cohort, &map, source, layout, pass),
        &mut targets,
        compiler,
        store,
    )
}

fn validate(builder: &SceneBuilder) {
    let view = builder.view();
    // SAFETY: the descriptor points into `builder` and `view`, both alive and unchanged.
    let status = unsafe { mag_render_native::validate_scene_packet_v3(view.desc()) };
    assert_eq!(status, Ok(()));
}

fn bytes(builder: &SceneBuilder, buffer: u32) -> &[u8] {
    match &builder.buffers[buffer as usize] {
        OwnedBuffer::Bytes(bytes) => bytes,
        OwnedBuffer::Produced(_) => panic!("CPU-prepared buffers only"),
    }
}

/// The Main item draws in packet order: (group, index count, first vertex x, fragment uniform).
fn item_draws(builder: &SceneBuilder) -> Vec<(u32, usize, f32, Vec<u8>)> {
    builder
        .passes
        .iter()
        .flat_map(|p| &p.draws)
        .filter(|d| d.source_item & PRODUCER_IDENTITY == 0)
        .map(|d| {
            let vertices = bytes(builder, d.vertices.0);
            let fragment = d.buffers.iter().find(|b| b.0 == 1).unwrap();
            (
                ITEMS[d.source_item as usize].0,
                d.index_count as usize,
                f32::from_le_bytes(vertices[0..4].try_into().unwrap()),
                bytes(builder, fragment.2).to_vec(),
            )
        })
        .collect()
}

/// Cross-checks of the frame's sources against the adapter core's own readers.
fn cross_check_sources(guest: &Guest) {
    let snapshot = GuestSnapshot::new(BASE, &guest.0).unwrap();
    let memory = SnapshotMemory(GuestSnapshot::new(BASE, &guest.0).unwrap());
    let pass_sources = PassSources::read(&memory, PASS, &PASS_V1).unwrap();
    let pass_control = be(&snapshot.copy_bytes(PASS as u64 + 0x144, 4).unwrap(), 0);
    for (i, &(group, material)) in ITEMS.iter().enumerate() {
        let mbi = item_mbi(i, group, material);
        let source = item_sources(&memory, &pass_sources, &mbi, transform(i, group)[0x6f]).unwrap();
        // The adapter core's mesh reader sees the same record and group.
        let mesh = MeshSource::copy(&snapshot, source.mesh_address).unwrap();
        assert_eq!(mesh.bytes(), &source.mesh);
        assert_eq!(mesh.material_group() as u32, group);
        assert_eq!(source.microcode_address, ASSET_BANK);
        // The adapter core's route agrees with the planner's.
        assert!(matches!(
            main_item_route(group as u16, pass_control),
            Ok(MainItemRoute::Prepare(_))
        ));
        // Material 0 carries one alpha-transfer built-in: α = 51, μ = 0.5.
        let builtins =
            builtin_rows(&memory, PASS, &PASS_V1, &source.material, &source.chunk, 0).unwrap();
        assert_eq!(builtins.len(), usize::from(material == 0));
        if let Some(row) = builtins.first() {
            assert_eq!(f32::from_bits(row.1[0]), 5.0);
        }
        let first = match source.geometry {
            GeometrySource::GroupZero { first }
            | GeometrySource::Static { first }
            | GeometrySource::Skinned { first, .. } => first,
            GeometrySource::Direct { .. } => panic!("no direct draws in this frame"),
        };
        assert_eq!(
            matches!(source.geometry, GeometrySource::Static { .. }),
            matches!(group, 1 | 4 | 12)
        );
        // The adapter core follows the same partition chain.
        let chain = partition_chain(&memory, first, 4).unwrap();
        let core_chain = PartitionChain::copy(&snapshot, first, 4).unwrap();
        assert_eq!(core_chain.partitions().len(), chain.len());
        assert_eq!(core_chain.partitions()[0].bytes(), &chain[0].bytes);
        if group == 12 {
            // Positions from rebased halves; normals from the secondary list.
            let streams = read_partition_streams(
                &memory,
                &chain[0],
                &StreamBases {
                    palette_base: 0,
                    extra_stream: 0,
                    environment: 0,
                },
                1 << 20,
            );
            let geometry = decode_partition(&chain[0], &streams).unwrap();
            let Lookup::Found(normals) = geometry.lookup(2) else {
                panic!("secondary normals")
            };
            assert_eq!(normals, &[[0, 0, 1f32.to_bits(), 0]; 3]);
        }
    }
}

/// Whether a uniform block holds `value` as a little-endian word.
fn contains_word(bytes: &[u8], value: f32) -> bool {
    bytes
        .as_chunks::<4>()
        .0
        .iter()
        .any(|w| *w == value.to_le_bytes())
}

#[test]
fn one_main_frame_from_guest_memory() {
    let guest = build_guest();
    cross_check_sources(&guest);

    let mut compiler = ProgramCompiler::new(RsxTranslator, true);
    let mut store = DeformationStore::new();
    let packet = build(&guest, SOURCE, &mut compiler, &mut store).unwrap();
    assert_eq!(packet.stats.emitted_items, 5);
    assert_eq!(packet.last_group, 12);
    // The finish restores the role-2 surface.
    assert_eq!(packet.carried.current.role, 2);
    let builder = &packet.builder;

    // Draw groups and order, index counts and first vertices.
    let draws = item_draws(builder);
    assert_eq!(
        draws.iter().map(|d| d.0).collect::<Vec<_>>(),
        vec![0, 1, 4, 11, 12]
    );
    // Group 0 expands two instances; group 1 draws the decoded positions unchanged; group 11
    // applies the palette's 0.25 translation.
    assert_eq!(draws[0].1, 6);
    assert_eq!(draws[1].2, VERTICES[0][0]);
    assert_eq!(draws[3].2, VERTICES[0][0] + 0.25);
    // Group 12 decodes rebased-half positions exactly.
    assert_eq!(draws[4].2, VERTICES[0][0]);
    // Built-in rows follow the ordinary rows, so material 0's built-in (5.0) wins at fragment
    // slot 0 over the ordinary parameter (0.25); the other materials keep the parameter.
    for ((_, material), draw) in ITEMS.iter().zip(&draws) {
        assert_eq!(contains_word(&draw.3, 5.0), *material == 0, "{draw:?}");
        assert_eq!(contains_word(&draw.3, 0.25), *material != 0, "{draw:?}");
    }

    // One producer pass with its own viewport; the Main passes use the Main target's.
    let memory = SnapshotMemory(GuestSnapshot::new(BASE, &guest.0).unwrap());
    let inputs = acquire(&memory, TOC).unwrap();
    let main_surface = select(&inputs.renderer, 0, 1).unwrap();
    let mask_target = select(&inputs.renderer, 1, 0).unwrap();
    let main_viewport = map_viewport(
        &source_viewport(&main_surface, &ViewportConstants::of(&inputs)).unwrap(),
        (W, H),
        (1, 1),
    )
    .unwrap();
    assert_eq!(packet.main_viewport, main_viewport);
    let constants = ModuleConstants::of(&inputs);
    let mask_viewport = producer_viewport(
        &mask_target.record,
        (W, H),
        f32::from_bits(constants.zmin),
        f32::from_bits(constants.zmax),
    )
    .unwrap();
    let producer_passes: Vec<_> = builder
        .passes
        .iter()
        .filter(|p| {
            p.draws
                .iter()
                .any(|d| d.source_item & PRODUCER_IDENTITY != 0)
        })
        .collect();
    assert_eq!(producer_passes.len(), 1);
    for pass in &builder.passes {
        let expected = if pass
            .draws
            .iter()
            .any(|d| d.source_item & PRODUCER_IDENTITY != 0)
        {
            packet_viewport(&mask_viewport.native)
        } else {
            packet_viewport(&main_viewport)
        };
        assert_eq!(pass.viewport, expected);
    }
    // The producer samples the Main colour through unit 0, as the stencil-mask contract says.
    let producer_draw = &producer_passes[0].draws[0];
    assert_eq!(producer_draw.textures.len(), 1);
    assert_eq!(
        builder.views[producer_draw.textures[0].3 as usize].0.image,
        builder.output_image
    );

    // The depth pre-pass would ask for the same keys and receive the same results: groups 0, 4
    // and 11 deformed once each.
    assert_eq!(store.runs(), 3);
    for item in [0, 2, 3] {
        let key = DeformationKey {
            cohort: SOURCE.cohort,
            item,
            partition: 0,
        };
        let first = store.prepare(key, || unreachable!("prepared once"));
        assert!(first.is_ok());
        assert!(Arc::ptr_eq(
            &first,
            &store.prepare(key, || unreachable!("prepared once"))
        ));
    }

    // Five prepared items and one producer item.
    assert_eq!(builder.items.len(), 6);
    validate(builder);
}

#[test]
fn one_main_frame_from_a_retail_v212_image() {
    let reference = build(
        &build_guest(),
        SOURCE,
        &mut ProgramCompiler::new(RsxTranslator, true),
        &mut DeformationStore::new(),
    )
    .unwrap();
    // The same frame with the producer globals and the stencil-mask programs where 2.12 keeps
    // them gives the same packet.
    let guest = build_guest_for(&RETAIL_V212);
    let packet = build_for(
        &guest,
        &RETAIL_V212,
        SOURCE,
        &mut ProgramCompiler::new(RsxTranslator, true),
        &mut DeformationStore::new(),
    )
    .unwrap();
    assert_eq!(packet.stats, reference.stats);
    assert_eq!(packet.last_group, reference.last_group);
    assert_eq!(packet.main_viewport, reference.main_viewport);
    assert_eq!(packet.builder.buffers, reference.builder.buffers);
    assert_eq!(packet.builder.programs, reference.builder.programs);
    assert_eq!(item_draws(&packet.builder), item_draws(&reference.builder));
    validate(&packet.builder);

    // 2.12 reads the generation flag from the renderer and refuses a supplied one.
    let memory = SnapshotMemory(GuestSnapshot::new(BASE, &guest.0).unwrap());
    let cohort = cohort(&SOURCE);
    let map = address_map();
    let mut supplied = window_with(&memory, &cohort, &map, SOURCE, &RETAIL_V212, &PASS_V1);
    supplied.generation = Some(1);
    let mut targets = targets;
    let decline = build_main_packet(
        &supplied,
        &mut targets,
        &mut ProgramCompiler::new(RsxTranslator, true),
        &mut DeformationStore::new(),
    )
    .unwrap_err();
    assert_eq!(decline.reason, MainDeclineReason::ProducerInputs);
    assert!(
        decline.detail.contains("generation flag"),
        "{}",
        decline.detail
    );

    // Each build reads only its own layout: neither image is read through the other's.
    for (guest, layout) in [(&guest, &RETAIL_V1), (&build_guest(), &RETAIL_V212)] {
        let decline = build_for(
            guest,
            layout,
            SOURCE,
            &mut ProgramCompiler::new(RsxTranslator, true),
            &mut DeformationStore::new(),
        )
        .unwrap_err();
        assert_eq!(decline.reason, MainDeclineReason::ProducerInputs);
    }
}

/// The packets of two builds agree in everything the frame's pass record feeds.
fn assert_same_packet(packet: &MainPacket, reference: &MainPacket) {
    assert_eq!(packet.stats, reference.stats);
    assert_eq!(packet.last_group, reference.last_group);
    assert_eq!(packet.main_viewport, reference.main_viewport);
    assert_eq!(packet.carried.pipeline, reference.carried.pipeline);
    assert_eq!(packet.builder.buffers, reference.builder.buffers);
    assert_eq!(packet.builder.programs, reference.builder.programs);
    assert_eq!(item_draws(&packet.builder), item_draws(&reference.builder));
}

/// Sets the stencil-use and shader-packer words, which the frame otherwise leaves clear, where
/// `pass` keeps them.
fn with_stencil_and_shader_packer(mut guest: Guest, pass: &PassLayout) -> Guest {
    guest.u32(PASS + pass.stencil_use, 0x0100_0000);
    guest.u32(PASS + pass.shader_packer, 0xffff_ffff);
    guest
}

#[test]
fn one_main_frame_with_the_retail_v212_pass_record() {
    let build_one = |guest: &Guest, layout: &ProducerLayout, pass: &PassLayout| {
        build_with_pass(
            guest,
            layout,
            pass,
            SOURCE,
            &mut ProgramCompiler::new(RsxTranslator, true),
            &mut DeformationStore::new(),
        )
    };
    // The frame's pass record laid out as 2.12 keeps it, and the setup-reference table filled
    // where v1.0 keeps the shader packer, the worker count, the geometry mode and the
    // environment record. Read with the 2.12 producer and pass layouts, it gives the v1.0
    // frame's packet: every group-0, group-4, group-11 and group-12 input reaches the planner.
    let v212_guest = || {
        let mut guest = build_guest_with(&RETAIL_V212, &PASS_V212);
        for slot in 0..v212::REFERENCES as u32 {
            guest.u32(
                PASS + v212::PASS_REFERENCES + 4 * slot,
                0x0080_0000 + 0x100 * slot,
            );
        }
        guest
    };
    let reference = build_one(&build_guest(), &RETAIL_V1, &PASS_V1).unwrap();
    let packet = build_one(&v212_guest(), &RETAIL_V212, &PASS_V212).unwrap();
    assert_same_packet(&packet, &reference);
    validate(&packet.builder);

    // The stencil-use and shader-packer words are read where each build keeps them: set in both
    // images they change the frame's state the same way.
    let flagged_reference = build_one(
        &with_stencil_and_shader_packer(build_guest(), &PASS_V1),
        &RETAIL_V1,
        &PASS_V1,
    )
    .unwrap();
    assert_ne!(
        flagged_reference.carried.pipeline,
        reference.carried.pipeline
    );
    let flagged = build_one(
        &with_stencil_and_shader_packer(v212_guest(), &PASS_V212),
        &RETAIL_V212,
        &PASS_V212,
    )
    .unwrap();
    assert_same_packet(&flagged, &flagged_reference);

    // Neither image plans through the other build's pass layout: the geometry resource base is
    // read where the other build keeps it, so the first item's sources are not found.
    for (guest, layout, pass) in [
        (v212_guest(), &RETAIL_V212, &PASS_V1),
        (build_guest(), &RETAIL_V1, &PASS_V212),
    ] {
        let decline = build_one(&guest, layout, pass).unwrap_err();
        assert_eq!(
            (decline.reason, decline.item),
            (MainDeclineReason::ItemSources, Some(0)),
            "{}",
            pass.target
        );
    }
}

#[test]
fn a_decoded_setup_plans_like_its_record_with_the_builds_bounds_range() {
    let guest = build_guest();
    let reference = build(
        &guest,
        SOURCE,
        &mut ProgramCompiler::new(RsxTranslator, true),
        &mut DeformationStore::new(),
    )
    .unwrap();
    let start = (SETUP_RECORD - BASE) as usize;
    let record = MainSetupRecord::decode(&guest.0[start..start + 160]).unwrap();
    let decoded = |bounds_range| {
        let memory = SnapshotMemory(GuestSnapshot::new(BASE, &guest.0).unwrap());
        let cohort = cohort(&SOURCE);
        let map = address_map();
        let mut targets = targets;
        let window = MainWindow {
            setup: MainSetupSource::Decoded {
                record,
                bounds_range,
            },
            ..window(&memory, &cohort, &map, SOURCE)
        };
        build_main_packet(
            &window,
            &mut targets,
            &mut ProgramCompiler::new(RsxTranslator, true),
            &mut DeformationStore::new(),
        )
        .unwrap()
    };
    // With v1.0's range the decoded record gives the record's packet.
    let same = decoded(BOUNDS_RANGE);
    assert_eq!(same.stats, reference.stats);
    assert_eq!(same.carried.pipeline, reference.carried.pipeline);
    assert_eq!(item_draws(&same.builder), item_draws(&reference.builder));
    // With 2.12's range the walk crosses group 3 with that range instead.
    let v212 = decoded(v212::BOUNDS_RANGE);
    assert_eq!(v212.stats, reference.stats);
    assert_eq!(reference.carried.pipeline.depth_bounds, Some(BOUNDS_RANGE));
    assert_eq!(v212.carried.pipeline.depth_bounds, Some(v212::BOUNDS_RANGE));
    validate(&v212.builder);
}

// --- Declines --------------------------------------------------------------------------------

fn decline(guest: &Guest) -> MainDecline {
    let mut compiler = ProgramCompiler::new(RsxTranslator, true);
    let mut store = DeformationStore::new();
    match build(guest, SOURCE, &mut compiler, &mut store) {
        Ok(_) => panic!("the frame was expected to decline"),
        Err(decline) => decline,
    }
}

#[test]
fn unsupported_producer_events_decline_and_leave_the_caches_usable() {
    let mut compiler = ProgramCompiler::new(RsxTranslator, true);
    let mut store = DeformationStore::new();
    let reference = build(
        &build_guest(),
        SOURCE,
        &mut ProgramCompiler::new(RsxTranslator, true),
        &mut DeformationStore::new(),
    )
    .unwrap();

    // Initial slot 1 routes to the lighting producer, which this builder does not run.
    let mut lighting = build_guest();
    lighting.u32(SETUP_RECORD + 0x54, STENCIL_BANK + 0x100);
    let decline = build(&lighting, SOURCE, &mut compiler, &mut store).unwrap_err();
    assert_eq!(decline.reason, MainDeclineReason::UnsupportedProducerEvent);
    assert_eq!(decline.item, None);

    // A group-13 reference raises the fog producer in the finish, after every item was
    // prepared and deformed.
    let mut fog = build_guest();
    fog.u32(SETUP_RECORD + 0x5c, STENCIL_BANK + 0x200);
    let decline = build(&fog, SOURCE, &mut compiler, &mut store).unwrap_err();
    assert_eq!(decline.reason, MainDeclineReason::UnsupportedProducerEvent);
    assert!(decline.detail.contains("Group13"), "{decline}");
    assert_eq!(store.runs(), 3);

    // The same caches then build the frame, reusing the shared deformations, and the packet is
    // the one fresh caches build.
    let packet = build(&build_guest(), SOURCE, &mut compiler, &mut store).unwrap();
    assert_eq!(store.runs(), 3);
    assert_eq!(packet.builder.buffers, reference.builder.buffers);
    assert_eq!(packet.builder.programs, reference.builder.programs);
    validate(&packet.builder);
}

#[test]
fn group_thirteen_and_fifteen_events_follow_the_generation_guard() {
    // Group-13 and group-15 references, as every 2.12 setup has: the finish raises their events.
    let mut guest = build_guest();
    guest.u32(SETUP_RECORD + 0x5c, STENCIL_BANK + 0x200);
    guest.u32(SETUP_RECORD + 0x60, STENCIL_BANK + 0x300);
    guest.u32(SETUP_RECORD + 0x64, STENCIL_BANK + 0x400);
    let memory = SnapshotMemory(GuestSnapshot::new(BASE, &guest.0).unwrap());
    let cohort = cohort(&SOURCE);
    let map = address_map();
    let plan = |generation: Option<u32>| {
        let mut window = window_for(&memory, &cohort, &map, SOURCE, &RETAIL_V1);
        window.generation = generation;
        let mut targets = targets;
        build_main_packet(
            &window,
            &mut targets,
            &mut ProgramCompiler::new(RsxTranslator, true),
            &mut DeformationStore::new(),
        )
    };

    // Enabled: the first of them routes to the fog producer, which the builder does not run.
    let decline = plan(Some(1)).unwrap_err();
    assert_eq!(decline.reason, MainDeclineReason::UnsupportedProducerEvent);
    assert!(
        decline.detail.contains("Group13") && decline.detail.contains("in the finish"),
        "{decline}"
    );
    assert!(decline.detail.ends_with("routes to Fog"), "{decline}");

    // Disabled: every producer event is a no-op (the initial stencil mask too), so the finish
    // completes and the packet holds the items alone.
    let packet = plan(Some(0x100)).unwrap();
    validate(&packet.builder);
    assert!(
        packet
            .builder
            .passes
            .iter()
            .flat_map(|p| &p.draws)
            .all(|d| d.source_item & PRODUCER_IDENTITY == 0)
    );

    // Unknown: the guard cannot decide, and the first guarded event declines by its own reason.
    let decline = plan(None).unwrap_err();
    assert_eq!(decline.reason, MainDeclineReason::Producer);
    assert!(decline.detail.contains("GenerationFlag"), "{decline}");
}

/// Builds the frame of `guest` over `cohort` (v1.0 layouts) with the omission diagnostic set as
/// `omit`, with fresh caches.
fn build_omitting(
    guest: &Guest,
    cohort: &OwnedVisibilityCohort,
    omit: bool,
) -> Result<MainPacket, MainDecline> {
    let memory = SnapshotMemory(GuestSnapshot::new(BASE, &guest.0).unwrap());
    let map = address_map();
    let mut targets = targets;
    let window = MainWindow {
        omit_unsupported_geometry: omit,
        ..window(&memory, cohort, &map, SOURCE)
    };
    build_main_packet(
        &window,
        &mut targets,
        &mut ProgramCompiler::new(RsxTranslator, true),
        &mut DeformationStore::new(),
    )
}

/// What a draw puts on the GPU, resolved out of the packet's tables: its item and partition, its
/// programs and vertex stride, and the bytes of its vertices, indices and uniform blocks.
type ResolvedDraw = (
    u64,
    u64,
    Vec<OwnedProgram>,
    u32,
    Vec<u8>,
    Vec<u8>,
    Vec<Vec<u8>>,
);

fn resolved_draws(builder: &SceneBuilder) -> Vec<ResolvedDraw> {
    material_draws(builder)
        .into_iter()
        .map(|d| {
            let pipeline = &builder.pipelines[d.pipeline as usize].record;
            let programs = [pipeline.vertex, pipeline.fragment]
                .into_iter()
                .filter(|&p| p != u32::MAX)
                .map(|p| builder.programs[p as usize].clone())
                .collect();
            (
                d.source_item,
                d.source_partition,
                programs,
                pipeline.stride,
                bytes(builder, d.vertices.0).to_vec(),
                bytes(builder, d.indices.0).to_vec(),
                d.buffers
                    .iter()
                    .map(|b| bytes(builder, b.2).to_vec())
                    .collect(),
            )
        })
        .collect()
}

#[test]
fn an_omitted_item_keeps_its_state_effects_and_declares_its_omission() {
    // Item 1 (group 1, material 0) draws direct geometry: its mesh does not name the static
    // source, and its material is not skinned (`material-sources.md`).
    let mut guest = build_guest();
    guest.u32(MESHES + 0x100 + 0x9c, 0);
    let cohort = cohort(&SOURCE);

    // Off (the default): the window declines at the item, as before.
    let decline = build_omitting(&guest, &cohort, false).unwrap_err();
    assert_eq!(
        (decline.reason, decline.item),
        (MainDeclineReason::DirectGeometry, Some(1))
    );

    // On: the item is left out and named; everything else plans, validates and draws exactly as
    // in the frame where the item draws, because its state effects still apply.
    let packet = build_omitting(&guest, &cohort, true).unwrap();
    assert_eq!(
        packet.omitted,
        vec![OmittedItem {
            item: 1,
            reason: MainDeclineReason::DirectGeometry
        }]
    );
    let reference = build_omitting(&build_guest(), &cohort, true).unwrap();
    assert!(reference.omitted.is_empty());
    assert_eq!(reference.builder.flags, 0);
    let expected: Vec<ResolvedDraw> = resolved_draws(&reference.builder)
        .into_iter()
        .filter(|d| d.0 != 1)
        .collect();
    assert_eq!(resolved_draws(&packet.builder), expected);
    assert_eq!(packet.carried.pipeline, reference.carried.pipeline);
    assert_eq!(packet.carried.units, reference.carried.units);
    assert_eq!(packet.last_group, reference.last_group);
    assert_eq!(packet.stats, reference.stats);

    // The item keeps its draw-required record, with the omission as its unresolved obligation,
    // and the packet declares unresolved items; the validator admits it without a draw.
    let records: Vec<_> = packet
        .builder
        .items
        .iter()
        .filter(|i| i.source_item & PRODUCER_IDENTITY == 0)
        .map(|i| (i.source_item, i.reserved, i.unresolved_obligations))
        .collect();
    assert_eq!(
        records,
        vec![
            (0, 0, 0),
            (1, 0, OBLIGATION_OMITTED_GEOMETRY),
            (2, 0, 0),
            (3, 0, 0),
            (4, 0, 0)
        ]
    );
    assert_eq!(packet.builder.flags, 1);
    validate(&packet.builder);
}

#[test]
fn group_three_without_a_preparation_is_omitted_by_name() {
    // Item 1 becomes a group-3 item with static geometry: its mesh group and its record's
    // group say 3.
    let mut guest = build_guest();
    guest.u16(MESHES + 0x100 + 0xbc, 3);
    let records: Vec<_> = ITEMS
        .iter()
        .enumerate()
        .map(|(index, &(group, material))| {
            let group = if index == 1 { 3 } else { group };
            (item_mbi(index, group, material), transform(index, group))
        })
        .collect();
    let cohort = cohort_of(&records).unwrap();

    let decline = build_omitting(&guest, &cohort, false).unwrap_err();
    assert_eq!(
        (decline.reason, decline.item),
        (MainDeclineReason::UnsupportedGeometry, Some(1))
    );
    assert!(decline.detail.contains("group 3 with Static"), "{decline}");

    let packet = build_omitting(&guest, &cohort, true).unwrap();
    assert_eq!(
        packet.omitted,
        vec![OmittedItem {
            item: 1,
            reason: MainDeclineReason::UnsupportedGeometry
        }]
    );
    assert_eq!(
        material_draws(&packet.builder)
            .iter()
            .map(|d| d.source_item)
            .collect::<Vec<_>>(),
        vec![0, 2, 3, 4]
    );
    validate(&packet.builder);
}

/// The guest of `one_main_frame_with_the_retail_v212_pass_record`: the frame laid out as 2.12
/// keeps it, with the setup-reference table filled.
fn build_v212_guest() -> Guest {
    let mut guest = build_guest_with(&RETAIL_V212, &PASS_V212);
    for slot in 0..v212::REFERENCES as u32 {
        guest.u32(
            PASS + v212::PASS_REFERENCES + 4 * slot,
            0x0080_0000 + 0x100 * slot,
        );
    }
    guest
}

/// Item 1 as a group-3 static item over item 2's partition, whose vertices carry positions,
/// packed normals, weight bytes and tangents; its cohort says group 3 too.
fn group_three_item(mut guest: Guest) -> (Guest, OwnedVisibilityCohort) {
    guest.u16(MESHES + 0x100 + 0xbc, 3);
    guest.u32(
        MESHES + 0x100 + 0x50,
        0x8000_0000 | (PARTITIONS + 0x300 * 2 - ASSET_BANK),
    );
    let records: Vec<_> = ITEMS
        .iter()
        .enumerate()
        .map(|(index, &(group, material))| {
            let group = if index == 1 { 3 } else { group };
            (item_mbi(index, group, material), transform(index, group))
        })
        .collect();
    (guest, cohort_of(&records).unwrap())
}

/// Builds `guest` over `cohort` with the 2.12 producer and pass layouts and the window's
/// group-3 wind set as `wind`.
fn build_v212_wind(
    guest: &Guest,
    cohort: &OwnedVisibilityCohort,
    wind: bool,
) -> Result<MainPacket, MainDecline> {
    let memory = SnapshotMemory(GuestSnapshot::new(BASE, &guest.0).unwrap());
    let map = address_map();
    let mut targets = targets;
    let window = MainWindow {
        group_three_wind: wind,
        ..window_with(&memory, cohort, &map, SOURCE, &RETAIL_V212, &PASS_V212)
    };
    build_main_packet(
        &window,
        &mut targets,
        &mut ProgramCompiler::new(RsxTranslator, true),
        &mut DeformationStore::new(),
    )
}

#[test]
fn group_three_runs_the_games_wind_when_the_window_asks() {
    let (guest, cohort) = group_three_item(build_v212_guest());

    // Without the window's group-3 wind, the item declines by name.
    let decline = build_v212_wind(&guest, &cohort, false).unwrap_err();
    assert_eq!(
        (decline.reason, decline.item),
        (MainDeclineReason::UnsupportedGeometry, Some(1))
    );

    // With it, the item's positions are the game's wind over its decoded banks, with the wind
    // words read where 2.12 keeps them (`+0x2A0..+0x2B0`), the primary material's rows and the
    // object origin.
    let packet = build_v212_wind(&guest, &cohort, true).unwrap();
    validate(&packet.builder);
    let memory = SnapshotMemory(GuestSnapshot::new(BASE, &guest.0).unwrap());
    let chain = partition_chain(&memory, PARTITIONS + 0x300 * 2, 4).unwrap();
    let streams = read_partition_streams(
        &memory,
        &chain[0],
        &StreamBases {
            palette_base: 0,
            extra_stream: 0,
            environment: 0,
        },
        1 << 20,
    );
    let geometry = decode_partition(&chain[0], &streams).unwrap();
    let bank = |semantic| match geometry.lookup(semantic) {
        Lookup::Found(rows) => rows,
        other => panic!("semantic {semantic}: {other:?}"),
    };
    let word = |address: u32| be(&guest.0, (address - BASE) as usize);
    let material = MATERIALS;
    let expected = deform_game_wind(
        &DeformationInputs {
            group: 3,
            wind: std::array::from_fn(|i| word(PASS + PASS_V212.wind + 4 * i as u32)),
            material: std::array::from_fn(|r| {
                std::array::from_fn(|l| word(material + 16 * r as u32 + 4 * l as u32))
            }),
            origin: std::array::from_fn(|i| be(&transform(1, 3), 0x10 + 4 * i)),
            positions: bank(1),
            normals: bank(2),
            weights: bank(9),
            tangents: None,
        },
        1 << 20,
    )
    .unwrap();
    assert_eq!(PASS_V212.wind, 0x2a0);
    let draw = material_draws(&packet.builder)
        .into_iter()
        .find(|d| d.source_item == 1)
        .expect("the group-3 draw");
    let vertices = bytes(&packet.builder, draw.vertices.0);
    let stride = packet.builder.pipelines[draw.pipeline as usize]
        .record
        .stride as usize;
    for (v, row) in expected.positions.iter().enumerate() {
        let got: Vec<u32> = (0..3)
            .map(|l| {
                let at = v * stride + 4 * l;
                u32::from_le_bytes(vertices[at..at + 4].try_into().unwrap())
            })
            .collect();
        assert_eq!(got, row[..3].to_vec(), "vertex {v}");
    }
    // The wind moved the positions.
    assert_ne!(expected.positions[0][..3], bank(1)[0][..3]);
}

#[test]
fn group_three_without_produced_vertices_plans_as_static_geometry() {
    // Item 1's own partition with an output layout of no declarations: whatever the group, no
    // vertex is produced and the decoded positions are drawn (`edge-geometry-job.md`, "Index
    // only"). As group 3 it plans exactly as it does as group 1: no deformation is asked for, so
    // the missing normal and weight banks are not looked up. (This synthetic vertex program then
    // reads no array, so both stop at the empty draw.)
    let plan = |group: u32| {
        let mut guest = build_v212_guest();
        guest.u16(MESHES + 0x100 + 0xbc, group as u16);
        guest.u8(STREAMS + 0x1000 + 0x700, 0);
        let records: Vec<_> = ITEMS
            .iter()
            .enumerate()
            .map(|(index, &(g, material))| {
                let g = if index == 1 { group } else { g };
                (item_mbi(index, g, material), transform(index, g))
            })
            .collect();
        build_v212_wind(&guest, &cohort_of(&records).unwrap(), true)
    };
    let static_item = plan(1).unwrap_err();
    let wind_item = plan(3).unwrap_err();
    assert_eq!(wind_item, static_item);
    assert_eq!(
        (wind_item.reason, wind_item.item, wind_item.detail.as_str()),
        (MainDeclineReason::Packet, Some(1), "empty draw")
    );
}

#[test]
fn textured_materials_decline() {
    let mut guest = build_guest();
    // Every material's technique now names a fragment program that samples unit 0, and the
    // caller (a plain closure) supplies no texture sources.
    let microcode = texture_fragment();
    guest.bytes(ASSET_BANK, &[0; 32]);
    guest.bytes(ASSET_BANK, &microcode);
    guest.u32(CHUNK + 0xc0, microcode.len() as u32);
    let decline = decline(&guest);
    assert_eq!(decline.reason, MainDeclineReason::TexturedMaterial);
    // The first prepared item declines.
    assert_eq!(decline.item, Some(0));
}

#[test]
fn corrupted_windows_decline_without_panicking() {
    // A pass object outside the owned copy.
    {
        let guest = build_guest();
        let memory = SnapshotMemory(GuestSnapshot::new(BASE, &guest.0).unwrap());
        let cohort = cohort(&SOURCE);
        let map = address_map();
        let mut w = window(&memory, &cohort, &map, SOURCE);
        w.pass = BASE + SIZE as u32 + 0x1000;
        let mut targets = targets;
        let decline = build_main_packet(
            &w,
            &mut targets,
            &mut ProgramCompiler::new(RsxTranslator, true),
            &mut DeformationStore::new(),
        )
        .unwrap_err();
        assert_eq!(decline.reason, MainDeclineReason::PassObject);
    }

    // A pass whose geometry resource base sends every mesh's partitions outside the copy.
    let mut guest = build_guest();
    guest.u32(PASS + 0x284, 0xf000_0000);
    let reason = decline(&guest).reason;
    assert!(
        matches!(
            reason,
            MainDeclineReason::ItemSources | MainDeclineReason::Geometry
        ),
        "{reason:?}"
    );

    // A cohort whose window identity differs from the window's.
    {
        let guest = build_guest();
        let memory = SnapshotMemory(GuestSnapshot::new(BASE, &guest.0).unwrap());
        let cohort = cohort(&SourceIdentity {
            cohort: 7,
            ..SOURCE
        });
        let map = address_map();
        let mut targets = targets;
        let decline = build_main_packet(
            &window(&memory, &cohort, &map, SOURCE),
            &mut targets,
            &mut ProgramCompiler::new(RsxTranslator, true),
            &mut DeformationStore::new(),
        )
        .unwrap_err();
        assert_eq!(decline.reason, MainDeclineReason::Association);
    }

    // A cohort item whose mesh index points outside the copy.
    {
        let guest = build_guest();
        let memory = SnapshotMemory(GuestSnapshot::new(BASE, &guest.0).unwrap());
        let mut counts = [[0u32; 16]; 4];
        counts[0][1] = 1;
        let mut builder = CohortBuilder::new(
            CohortHeader {
                vm: 1,
                source_invocation: SOURCE.cohort,
                ppu_owner: 3,
                pass_occurrence: SOURCE.pass_occurrence,
                execution_update: SOURCE.engine_update,
                camera: 0,
                group_counts: counts,
            },
            64,
            1 << 20,
        )
        .unwrap();
        let mut mbi = item_mbi(1, 1, 0);
        mbi[0x0c..0x10].copy_from_slice(&0x0fff_fff0u32.to_be_bytes());
        builder.push(0, 0, mbi, Some(transform(1, 1))).unwrap();
        let cohort = builder.finish().unwrap();
        let map = address_map();
        let mut targets = targets;
        let decline = build_main_packet(
            &window(&memory, &cohort, &map, SOURCE),
            &mut targets,
            &mut ProgramCompiler::new(RsxTranslator, true),
            &mut DeformationStore::new(),
        )
        .unwrap_err();
        assert_eq!(decline.reason, MainDeclineReason::ItemSources);
        assert_eq!(decline.item, Some(0));
    }

    // Deterministic corruption of the pass object, setup record, materials, technique chunk,
    // meshes, partitions, streams and instance rows: every frame builds or declines.
    let regions: [(u32, u32); 8] = [
        (PASS, 0x2b0),
        (SETUP_RECORD, 0xa0),
        (MATERIALS, 0xc00),
        (CHUNK, 0x140),
        (MESHES, 0x500),
        (PARTITIONS, 0xf00),
        (STREAMS, 0x5000),
        (INSTANCE_ROWS, 0x20),
    ];
    let mut state = 0x9e37_79b9_7f4a_7c15u64;
    let mut next = move || {
        state ^= state << 13;
        state ^= state >> 7;
        state ^= state << 17;
        state
    };
    let mut compiler = ProgramCompiler::new(RsxTranslator, true);
    let mut store = DeformationStore::new();
    let mut outcomes = [0usize; 2];
    for _ in 0..400 {
        let mut guest = build_guest();
        for _ in 0..1 + next() % 4 {
            let (start, length) = regions[(next() % regions.len() as u64) as usize];
            let address = start + (next() % length as u64) as u32;
            guest.u8(address, next() as u8);
        }
        store.clear();
        let result = build(&guest, SOURCE, &mut compiler, &mut store);
        outcomes[usize::from(result.is_ok())] += 1;
        if let Ok(packet) = result {
            validate(&packet.builder);
        }
    }
    assert!(outcomes[0] > 0 && outcomes[1] > 0, "{outcomes:?}");

    // Deterministic corruption of the cohort's item and transform records.
    let guest = build_guest();
    let memory = SnapshotMemory(GuestSnapshot::new(BASE, &guest.0).unwrap());
    let map = address_map();
    let mut outcomes = [0usize; 2];
    for _ in 0..COHORT_CORRUPTIONS {
        let mut records: Vec<([u8; 32], [u8; 112])> = ITEMS
            .iter()
            .enumerate()
            .map(|(i, &(group, material))| (item_mbi(i, group, material), transform(i, group)))
            .collect();
        for _ in 0..1 + next() % 3 {
            let record = &mut records[(next() % ITEMS.len() as u64) as usize];
            let at = (next() % 144) as usize;
            let value = next() as u8;
            if at < 32 {
                record.0[at] = value;
            } else {
                record.1[at - 32] = value;
            }
        }
        // The adapter core's builder refuses records out of its sort order.
        let Some(cohort) = cohort_of(&records) else {
            continue;
        };
        store.clear();
        let mut targets = targets;
        let result = build_main_packet(
            &window(&memory, &cohort, &map, SOURCE),
            &mut targets,
            &mut compiler,
            &mut store,
        );
        outcomes[usize::from(result.is_ok())] += 1;
        if let Ok(packet) = result {
            validate(&packet.builder);
        }
    }
    assert!(outcomes[0] > 0 && outcomes[1] > 0, "{outcomes:?}");
}

const COHORT_CORRUPTIONS: usize = 300;

/// A cohort of arbitrary item and transform records for the window `SOURCE`, if the adapter
/// core's builder accepts them.
fn cohort_of(records: &[([u8; 32], [u8; 112])]) -> Option<OwnedVisibilityCohort> {
    let mut counts = [[0u32; 16]; 4];
    for (mbi, _) in records {
        counts[0][(mbi[0] >> 4) as usize] += 1;
    }
    let mut cohort = CohortBuilder::new(
        CohortHeader {
            vm: 1,
            source_invocation: SOURCE.cohort,
            ppu_owner: 3,
            pass_occurrence: SOURCE.pass_occurrence,
            execution_update: SOURCE.engine_update,
            camera: 0,
            group_counts: counts,
        },
        64,
        1 << 20,
    )
    .unwrap();
    for (index, (mbi, transform)) in records.iter().enumerate() {
        cohort.push(0, index as u16, *mbi, Some(*transform)).ok()?;
    }
    cohort.finish().ok()
}

// --- Caches across frames --------------------------------------------------------------------

/// The production translator, counting translations.
struct Counting {
    inner: RsxTranslator,
    fragments: Cell<u32>,
    vertices: Cell<u32>,
}

impl ProgramTranslator for Counting {
    fn translate_fragment(
        &self,
        microcode: &[u8],
        shader_control: u32,
        controls: &ShaderControls,
        texcoord_controls: &[u32; 10],
        variant: Variant,
    ) -> Result<FragmentTranslation, CompileError> {
        self.fragments.set(self.fragments.get() + 1);
        self.inner.translate_fragment(
            microcode,
            shader_control,
            controls,
            texcoord_controls,
            variant,
        )
    }
    fn translate_vertex(
        &self,
        instructions: &[[u32; 4]],
        load_slot: u32,
        vertex_texture_mask: u16,
        enabled_arrays: u16,
        known_current: u16,
    ) -> Result<VertexTranslation, CompileError> {
        self.vertices.set(self.vertices.get() + 1);
        self.inner.translate_vertex(
            instructions,
            load_slot,
            vertex_texture_mask,
            enabled_arrays,
            known_current,
        )
    }
    fn lower_vertex(&self, translation: &VertexTranslation) -> Result<NativeProgram, CompileError> {
        self.inner.lower_vertex(translation)
    }
    fn lower_fragment(
        &self,
        translation: &FragmentTranslation,
        stored_depth: bool,
    ) -> Result<NativeProgram, CompileError> {
        self.inner.lower_fragment(translation, stored_depth)
    }
}

#[test]
fn consecutive_frames_reuse_the_deformation_store_and_compiler() {
    let guest = build_guest();
    let mut compiler = ProgramCompiler::new(
        Counting {
            inner: RsxTranslator,
            fragments: Cell::new(0),
            vertices: Cell::new(0),
        },
        true,
    );
    let mut store = DeformationStore::new();
    let translations =
        |c: &ProgramCompiler<Counting>| (c.translator.fragments.get(), c.translator.vertices.get());

    let first = build(&guest, SOURCE, &mut compiler, &mut store).unwrap();
    let after_first = translations(&compiler);
    assert!(after_first.0 > 0 && after_first.1 > 0);
    assert_eq!(store.runs(), 3);

    // The same window again (the depth pre-pass and Main of one update): the store hands out
    // the prepared deformations and the compiler its prepared programs.
    let second = build(&guest, SOURCE, &mut compiler, &mut store).unwrap();
    assert_eq!(store.runs(), 3);
    assert_eq!(translations(&compiler), after_first);
    assert_eq!(second.builder.buffers, first.builder.buffers);

    // The next window: the caller clears the store, the deformations run again, the programs
    // are still reused.
    store.clear();
    let next = SourceIdentity {
        engine_update: 2,
        cohort: 3,
        publication: 10,
        pass_occurrence: 5,
    };
    let third = build(&guest, next, &mut compiler, &mut store).unwrap();
    assert_eq!(store.runs(), 6);
    assert_eq!(translations(&compiler), after_first);
    assert_eq!(third.builder.buffers, first.builder.buffers);
    assert_eq!(third.builder.source.cohort, 3);
    validate(&third.builder);
}

// --- A textured frame ------------------------------------------------------------------------

/// Unit 0's descriptor: `texture-unit-controls.md` vector 1 (A8R8G8B8, linear filters with
/// linear mips, s repeat, t clamp to edge) with the 8 × 8 rectangle of `scene-plan.md` vector 10.
const TEXTURE: [u32; 8] = [
    0x0001_0000,
    0x0001_8521,
    0x0000_0301,
    0x8006_8030,
    0x0000_aae4,
    0x0206_1f80,
    0x0008_0008,
    0x0000_0400,
];
/// The same storage with nearest magnification: another sampler over the same image.
const TEXTURE_NEAREST: [u32; 8] = {
    let mut w = TEXTURE;
    w[5] = 0x0106_1f80;
    w
};
/// Guest addresses of the material texture descriptors. They are provenance only: the caller
/// supplies the binding records, and the builder never reads them.
const DESCRIPTOR_A: u32 = 0x3_1c00;
const DESCRIPTOR_B: u32 = 0x3_1c40;
/// A known attribute-6 value.
const ATTRIBUTE6: [u32; 4] = [0x3f80_0000, 0, 0x3f00_0000, 0x3f80_0000];

/// A fragment program that samples unit 0 into R0, then multiplies R0 by one inline constant
/// row: TEX, MUL with the constant after it.
fn textured_fragment() -> Vec<u8> {
    half_exchanged(&[
        (0x17 << 24) | (15 << 9) | (4 << 13),
        1 | 0x1c800 | (7 << 18),
        0x1c800,
        0x1c800,
        (2 << 24) | (15 << 9) | 1,
        0x1c800 | (7 << 18),
        2 | 0x1c800,
        0x1c800,
        1f32.to_bits(),
        0,
        0,
        1f32.to_bits(),
    ])
}

/// The frame of `build_guest` with every material's technique naming `textured_fragment`.
fn build_textured_guest() -> Guest {
    let mut g = build_guest();
    let microcode = textured_fragment();
    g.bytes(ASSET_BANK, &microcode);
    g.u32(CHUNK + 0xc0, microcode.len() as u32);
    // The relocation list of fragment slot 0 names the inline row at byte offset 32.
    g.u16(CHUNK + 0xc0 + 0x32, 2);
    g
}

/// An 8 × 8 RGBA8 image with contents, or a cube of six such faces.
fn texture_image(format: u32, cube: bool) -> OwnedImage {
    let layers = if cube { 6 } else { 1 };
    OwnedImage {
        dimension: if cube { DIMENSION_CUBE } else { DIMENSION_2D },
        layers,
        subresources: (0..layers)
            .map(|layer| OwnedSubresource {
                mip: 0,
                layer,
                width: 8,
                height: 8,
                depth: 1,
                row_bytes: 32,
                bytes: vec![0x80; 256],
            })
            .collect(),
        ..OwnedImage::attachment(format, 8, 8)
    }
}

/// The caller of the textured frame: the attachments of `targets`, each material's texture
/// bindings, and images by exact provenance, added to the packet once per image.
struct Textures {
    /// Per material index: (ordinary, producer) bindings.
    bindings: Vec<(Vec<MaterialTextureBinding>, Vec<MaterialTextureBinding>)>,
    /// Per item: the attribute-6 source.
    attribute6: Vec<Result<Attribute6Source, String>>,
    /// Provenance (descriptor address and words) → caller image.
    provenance: Vec<((u32, [u32; 8]), usize)>,
    images: Vec<OwnedImage>,
    added: Vec<Option<u32>>,
    /// Items whose sources are not supplied.
    unsupplied: Vec<usize>,
    requests: Vec<TextureRequest>,
}

fn binding(selection: Selection, address: u32, descriptor: [u32; 8]) -> MaterialTextureBinding {
    MaterialTextureBinding {
        unit: 0,
        selection,
        address,
        descriptor,
        inherited_border: None,
    }
}

impl Textures {
    /// Material 1 binds unit 0 through a producer binding, materials 0 and 2 through ordinary
    /// resident-object bindings; material 2 uses another sampler over the same image. Item 3
    /// carries a known attribute-6 value and item 4 an attribute-6 stream.
    fn new() -> Self {
        Self {
            bindings: vec![
                (
                    vec![binding(Selection::ResidentObject, DESCRIPTOR_A, TEXTURE)],
                    vec![],
                ),
                (
                    vec![],
                    vec![binding(Selection::Producer, DESCRIPTOR_A, TEXTURE)],
                ),
                (
                    vec![binding(
                        Selection::ResidentObject,
                        DESCRIPTOR_B,
                        TEXTURE_NEAREST,
                    )],
                    vec![],
                ),
            ],
            attribute6: vec![
                Ok(Attribute6Source::None),
                Ok(Attribute6Source::None),
                Ok(Attribute6Source::None),
                Ok(Attribute6Source::Known(ATTRIBUTE6)),
                Ok(Attribute6Source::Stream),
            ],
            provenance: vec![
                ((DESCRIPTOR_A, TEXTURE), 0),
                ((DESCRIPTOR_B, TEXTURE_NEAREST), 0),
            ],
            images: vec![texture_image(1, false)],
            added: vec![None],
            unsupplied: Vec::new(),
            requests: Vec::new(),
        }
    }

    /// Every binding of every material uses `descriptor` and the image `image`.
    fn with(descriptor: [u32; 8], image: Option<OwnedImage>) -> Self {
        let mut t = Self::new();
        for (ordinary, producer) in &mut t.bindings {
            for b in ordinary.iter_mut().chain(producer) {
                b.descriptor = descriptor;
            }
        }
        t.provenance = vec![
            ((DESCRIPTOR_A, descriptor), 0),
            ((DESCRIPTOR_B, descriptor), 0),
        ];
        t.images = image.into_iter().collect();
        t.added = vec![None; t.images.len()];
        t
    }
}

impl MainTargets for Textures {
    fn bind(
        &mut self,
        builder: &mut SceneBuilder,
        renderer: &RendererObject,
        main: &SelectedSurface,
    ) -> Result<Vec<SurfaceBinding>, String> {
        targets(builder, renderer, main)
    }

    fn item_textures(
        &mut self,
        inputs: &ItemTextureInputs<'_>,
    ) -> Option<Result<ItemTextureSources, String>> {
        let (item, source) = (inputs.item, inputs.source);
        if self.unsupplied.contains(&item) {
            return None;
        }
        let material = source.material_address.wrapping_sub(MATERIALS) as usize / 0x400;
        let (ordinary, producer) = self.bindings.get(material).cloned().unwrap_or_default();
        Some(Ok(ItemTextureSources {
            ordinary,
            producer,
            attribute6: self
                .attribute6
                .get(item)
                .cloned()
                .unwrap_or(Ok(Attribute6Source::None)),
        }))
    }

    fn texture_image(
        &mut self,
        builder: &mut SceneBuilder,
        request: &TextureRequest,
    ) -> Option<u32> {
        self.requests.push(*request);
        let (_, texture) = self
            .provenance
            .iter()
            .find(|(key, _)| *key == (request.address, request.descriptor))?;
        let image = self.images.get(*texture)?;
        Some(*self.added[*texture].get_or_insert_with(|| builder.add_image(image.clone())))
    }
}

fn build_with<T: ProgramTranslator>(
    guest: &Guest,
    targets: &mut dyn MainTargets,
    compiler: &mut ProgramCompiler<T>,
) -> Result<MainPacket, MainDecline> {
    let memory = SnapshotMemory(GuestSnapshot::new(BASE, &guest.0).unwrap());
    let cohort = cohort(&SOURCE);
    let map = address_map();
    build_main_packet(
        &window(&memory, &cohort, &map, SOURCE),
        targets,
        compiler,
        &mut DeformationStore::new(),
    )
}

/// The production translator, recording the known current attributes of each vertex
/// translation.
struct Recording {
    known: RefCell<Vec<u16>>,
}

impl ProgramTranslator for Recording {
    fn translate_fragment(
        &self,
        microcode: &[u8],
        shader_control: u32,
        controls: &ShaderControls,
        texcoord_controls: &[u32; 10],
        variant: Variant,
    ) -> Result<FragmentTranslation, CompileError> {
        RsxTranslator.translate_fragment(
            microcode,
            shader_control,
            controls,
            texcoord_controls,
            variant,
        )
    }
    fn translate_vertex(
        &self,
        instructions: &[[u32; 4]],
        load_slot: u32,
        vertex_texture_mask: u16,
        enabled_arrays: u16,
        known_current: u16,
    ) -> Result<VertexTranslation, CompileError> {
        self.known.borrow_mut().push(known_current);
        RsxTranslator.translate_vertex(
            instructions,
            load_slot,
            vertex_texture_mask,
            enabled_arrays,
            known_current,
        )
    }
    fn lower_vertex(&self, translation: &VertexTranslation) -> Result<NativeProgram, CompileError> {
        RsxTranslator.lower_vertex(translation)
    }
    fn lower_fragment(
        &self,
        translation: &FragmentTranslation,
        stored_depth: bool,
    ) -> Result<NativeProgram, CompileError> {
        RsxTranslator.lower_fragment(translation, stored_depth)
    }
}

/// The item draws of a packet, in packet order.
fn material_draws(builder: &SceneBuilder) -> Vec<&mag_render_behavior_glue::abi::OwnedDraw> {
    builder
        .passes
        .iter()
        .flat_map(|p| &p.draws)
        .filter(|d| d.source_item & PRODUCER_IDENTITY == 0)
        .collect()
}

#[test]
fn textured_frame_binds_units_through_the_caller() {
    let guest = build_textured_guest();
    let mut textures = Textures::new();
    let mut compiler = ProgramCompiler::new(
        Recording {
            known: RefCell::new(Vec::new()),
        },
        false,
    );
    let packet = build_with(&guest, &mut textures, &mut compiler).unwrap();
    assert_eq!(packet.stats.emitted_items, 5);
    let builder = &packet.builder;
    validate(builder);

    // The caller was asked by exact provenance, and its image entered the packet once.
    assert!(!textures.requests.is_empty());
    for request in &textures.requests {
        assert_eq!(request.unit, 0);
        assert!(matches!(
            (request.address, request.descriptor),
            (DESCRIPTOR_A, TEXTURE) | (DESCRIPTOR_B, TEXTURE_NEAREST)
        ));
    }
    assert_eq!(
        textures
            .requests
            .iter()
            .map(|r| r.selection)
            .collect::<Vec<_>>()[..2],
        [Selection::Producer, Selection::ResidentObject]
    );
    let image = textures.added[0].unwrap();
    assert_eq!(builder.images.len(), 4);

    // Every draw samples unit 0 in texture and sampler slot 0, through one view of the
    // caller's image; materials 0 and 1 share one sampler, material 2 has its own.
    let draws = material_draws(builder);
    assert_eq!(draws.len(), 5);
    let view = draws[0].textures[0].3;
    let (linear, nearest) = (draws[0].textures[0].4, draws[3].textures[0].4);
    for (draw, &(_, material)) in draws.iter().zip(&ITEMS) {
        assert_eq!(draw.textures.len(), 1);
        let (stage, slot, sampler_slot, v, sampler) = draw.textures[0];
        assert_eq!((stage, slot, sampler_slot, v), (1, 0, 0, view));
        assert_eq!(sampler, if material == 2 { nearest } else { linear });
        let pipeline = &builder.pipelines[draw.pipeline as usize];
        assert_eq!(pipeline.textures.len(), 1);
        let layout = pipeline.textures[0];
        assert_eq!(
            (
                layout.stage,
                layout.texture_slot,
                layout.sampler_slot,
                layout.format,
                layout.comparison
            ),
            (1, 0, 0, 1, 0)
        );
        let fragment = &builder.programs[pipeline.record.fragment as usize];
        assert_eq!(fragment.textures.len(), 1);
        assert_eq!(
            (fragment.textures[0].slot, fragment.textures[0].dimension),
            (0, DIMENSION_2D)
        );
        assert_eq!(fragment.samplers, vec![(0, 0)]);
    }
    assert_ne!(linear, nearest);
    let (packet_view, dimension) = builder.views[view as usize];
    assert_eq!(dimension, DIMENSION_2D);
    assert_eq!(
        (
            packet_view.image,
            packet_view.base_mip,
            packet_view.mip_count,
            packet_view.base_layer,
            packet_view.layer_count,
            packet_view.remap
        ),
        (image, 0, 1, 0, 1, [2, 3, 4, 5])
    );
    // The native sampler of vector 1.
    let s = builder.samplers[linear as usize];
    assert_eq!(
        (
            s.known_fields,
            s.min_filter,
            s.mag_filter,
            s.mip_filter,
            [s.wrap_s, s.wrap_t, s.wrap_r]
        ),
        (63, 1, 1, 2, [1, 0, 0])
    );
    assert_eq!(
        (s.lod_min, s.lod_max, s.lod_bias, s.max_anisotropy, s.border),
        (0.0, 13.0, -0.5, 6.0, [0.0; 4])
    );
    assert_eq!(builder.samplers[nearest as usize].mag_filter, 0);
    // One view for the five draws besides the producer's own view.
    assert_eq!(
        builder
            .views
            .iter()
            .filter(|(v, _)| v.image == image)
            .count(),
        1
    );

    // Attribute 6: the producer and items 0 to 2 compile without it, item 3's known value is
    // carried into its compile view, and item 4's stream without array 6 leaves it unknown.
    let known: Vec<bool> = compiler
        .translator
        .known
        .borrow()
        .iter()
        .map(|mask| mask & (1 << 6) != 0)
        .collect();
    assert_eq!(known, vec![false, false, false, false, true, false]);
}

#[test]
fn textured_cube_units_use_cube_views() {
    let guest = build_textured_guest();
    // A cube (bit 2 of the format word) observes r, so it gets clamp to edge.
    let mut cube = TEXTURE;
    cube[1] |= 4;
    cube[2] = 0x0003_0301;
    let mut textures = Textures::with(cube, Some(texture_image(1, true)));
    let packet = build_with(
        &guest,
        &mut textures,
        &mut ProgramCompiler::new(RsxTranslator, true),
    )
    .unwrap();
    validate(&packet.builder);
    let draws = material_draws(&packet.builder);
    let (view, dimension) = packet.builder.views[draws[0].textures[0].3 as usize];
    assert_eq!((dimension, view.layer_count), (DIMENSION_CUBE, 6));
    let pipeline = &packet.builder.pipelines[draws[0].pipeline as usize];
    let fragment = &packet.builder.programs[pipeline.record.fragment as usize];
    assert_eq!(fragment.textures[0].dimension, DIMENSION_CUBE);
}

fn textured_decline(textures: &mut Textures) -> MainDecline {
    match build_with(
        &build_textured_guest(),
        textures,
        &mut ProgramCompiler::new(RsxTranslator, true),
    ) {
        Ok(_) => panic!("the textured frame was expected to decline"),
        Err(decline) => decline,
    }
}

#[test]
fn textured_frame_declines() {
    use MainDeclineReason as R;
    let image = || Some(texture_image(1, false));
    let with = |descriptor: [u32; 8], image: Option<OwnedImage>| {
        textured_decline(&mut Textures::with(descriptor, image))
    };

    // No caller image for the provenance.
    let decline = with(TEXTURE, None);
    assert_eq!(
        (decline.reason, decline.item),
        (R::TextureImageUnavailable, Some(0))
    );
    assert!(decline.detail.contains("unit 0"), "{decline}");

    // Depth-classified requests: a depth16 descriptor (never looked up), and a depth image.
    let mut depth = TEXTURE;
    depth[1] = 0x0001_9221;
    assert_eq!(with(depth, image()).reason, R::DepthTexture);
    assert_eq!(
        with(TEXTURE, Some(texture_image(15, false))).reason,
        R::DepthTexture
    );

    // A packet format outside the planner's list (3, BGRA8).
    assert_eq!(
        with(TEXTURE, Some(texture_image(3, false))).reason,
        R::UnsupportedTextureFormat
    );

    // A 3-D unit (r is observed, so it gets clamp to edge), alpha kill and a sampled disabled
    // unit.
    let mut volume = TEXTURE;
    volume[1] = 0x0001_8531;
    volume[2] = 0x0003_0301;
    assert_eq!(with(volume, image()).reason, R::UnsupportedTexture);
    let mut kill = TEXTURE;
    kill[3] |= 4;
    assert_eq!(with(kill, image()).reason, R::UnsupportedTexture);
    let mut disabled = TEXTURE;
    disabled[3] &= !0x8000_0000;
    assert_eq!(with(disabled, image()).reason, R::UnsupportedTexture);

    // Clamp (half-border) addressing has no native sampler; an invalid wrap does not decode.
    let mut clamp = TEXTURE;
    clamp[2] = 0x0000_0305;
    assert_eq!(with(clamp, image()).reason, R::TextureSampler);
    let mut invalid = TEXTURE;
    invalid[2] = 0x0000_0309;
    assert_eq!(with(invalid, image()).reason, R::TextureSampler);

    // An image whose shape is not the descriptor's fails the attachment.
    let mut wide = texture_image(1, false);
    wide.width = 16;
    wide.subresources[0].width = 16;
    wide.subresources[0].row_bytes = 64;
    wide.subresources[0].bytes = vec![0; 512];
    assert_eq!(with(TEXTURE, Some(wide)).reason, R::MaterialTexture);

    // A unit beyond the sixteen.
    let mut textures = Textures::new();
    textures.bindings[1].1[0].unit = 16;
    assert_eq!(textured_decline(&mut textures).reason, R::MaterialTexture);

    // A refused attribute-6 source.
    let mut textures = Textures::new();
    textures.attribute6[2] = Err("stream refused".into());
    let decline = textured_decline(&mut textures);
    assert_eq!(
        (decline.reason, decline.item),
        (R::GeometryCurrentSix, Some(2))
    );

    // Sources not supplied for an item: it and every later textured item decline.
    let mut textures = Textures::new();
    textures.unsupplied = vec![2];
    let decline = textured_decline(&mut textures);
    assert_eq!(
        (decline.reason, decline.item),
        (R::TexturedMaterial, Some(2))
    );
}

#[test]
fn corrupted_textured_windows_decline_without_panicking() {
    let regions: [(u32, u32); 6] = [
        (PASS, 0x2b0),
        (MATERIALS, 0xc00),
        (CHUNK, 0x140),
        (ASSET_BANK, 0x30),
        (MESHES, 0x500),
        (PARTITIONS, 0xf00),
    ];
    let mut state = 0x2545_f491_4f6c_dd1du64;
    let mut next = move || {
        state ^= state << 13;
        state ^= state >> 7;
        state ^= state << 17;
        state
    };
    let mut compiler = ProgramCompiler::new(RsxTranslator, true);
    let mut outcomes = [0usize; 2];
    for round in 0..400 {
        let mut guest = build_textured_guest();
        for _ in 0..1 + next() % 4 {
            let (start, length) = regions[(next() % regions.len() as u64) as usize];
            let address = start + (next() % length as u64) as u32;
            guest.u8(address, next() as u8);
        }
        // Corrupt the caller's records too: descriptor words and image shapes.
        let mut textures = Textures::new();
        if round % 3 == 0 {
            let word = (next() % 8) as usize;
            textures.bindings[0].0[0].descriptor[word] ^= 1 << (next() % 32);
        }
        if round % 5 == 0 {
            textures.images[0].mip_count = (next() % 3) as u32;
        }
        let result = build_with(&guest, &mut textures, &mut compiler);
        outcomes[usize::from(result.is_ok())] += 1;
        if let Ok(packet) = result {
            validate(&packet.builder);
        }
    }
    assert!(outcomes[0] > 0 && outcomes[1] > 0, "{outcomes:?}");
}
