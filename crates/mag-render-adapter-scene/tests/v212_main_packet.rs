//! One retail 2.12 Main window end to end, with uploaded asset textures:
//! a generated guest image → `build_v212_main` (cohort and setup copy, the 2.12 producer and pass
//! layouts, `material-textures.md`) with the surface targets wrapped by the texture upload →
//! `mag_render_native::validate_scene_packet_v3`, or `_v5` once the packet has steps.
//!
//! The window has one static item whose fragment program samples four units: a DXT1 and a DXT5
//! texture in RSX local memory (units 0 and 1, ordinary bindings), a render target of the
//! surface table (unit 2, still imported) and a cube in local memory (unit 14, the producer
//! binding from the item's lighting object `C`).
//!
//! The window's invocation values are read, not supplied: the producer-generation flag from the
//! renderer's selection controls and the colour-target selector from the predicted boundary
//! state (`retail-v2.12.md`, "Main's invocation values"). With role forcing off, as in every
//! recorded run, the flag is enabled: the stencil mask, lighting and, in the finish, fog run, fog
//! with its prepared rows recovered from a group-13 setup bank the image holds on I/O page 2. With
//! bank zero enabled the window then declines at the quincunx resolve; with bank zero disabled,
//! as a Training capture showed, the group-15 producers do nothing and the whole window plans an
//! ABI5 packet. With role forcing on and `+0x317C` clear, the flag is disabled and every producer
//! event is a no-op.
//!
//! A 2.12 setup resolves all seventeen bank references. The same images through the C ABI show
//! where a window prepared by the host stops today. Every byte is synthetic.
#![allow(unsafe_code)]

use core::ffi::c_void;
use mag_render_adapter_scene::v212_main_ffi::{
    FLAG_SORT_COMPLETE, IO_PAGE_UNMAPPED, V212_MAIN_ABI, V212_MAIN_ABI_V2,
    V212_MAIN_INPUT_V2_BYTES, V212MainInput, V212MainResult, V212TextureStats, code,
    mag_render_adapter_v212_main_prepare_with_surfaces, mag_render_adapter_v212_main_release,
    mag_render_adapter_v212_main_reset_textures, mag_render_adapter_v212_main_texture_declines,
    mag_render_adapter_v212_main_texture_stats,
};
use mag_render_adapter_scene::v212_main_targets::{
    KIND_COLOUR, RETAIL_V212_SURFACE_TABLE, ResolveRefusal, ResolvedSurface, SurfaceKey,
    V212Surfaces, host_format,
};
use mag_render_adapter_scene::v212_main_window::{
    HeldCopy, PLANE_DEPTH, PacketImport, V212CopyBudgets, V212FrameInputs,
    V212MainDeclineReason as D, V212MainIdentity, V212MainPacket, V212MainSubmission,
    build_v212_main, copy_cohort, copy_setup, decode_boundary, layout as L, main_window,
    packet_reason_code,
};
use mag_render_behavior::fog_values::{FogValueInputs, FogValues, PreparedFogRows, fog_values};
use mag_render_behavior::guest::{GuestMemory, SourceError};
use mag_render_behavior::material_textures::RETAIL_V212_DEFAULT_UNIT14;
use mag_render_behavior::pass_layout::RETAIL_V212 as PASS_V212;
use mag_render_behavior::producers::{RETAIL_V212, renderer};
use mag_render_behavior::program_compilation::ProgramCompiler;
use mag_render_behavior::rsx_location::FixedAddressMap;
use mag_render_behavior::setup::{InheritedMainState, inherited_snapshot_methods, v212};
use mag_render_behavior::surfaces::{DMA_LOCAL, table_position};
use mag_render_behavior::texture_upload::plan_upload;
use mag_render_behavior_glue::abi::{DIMENSION_CUBE, SceneBuilder};
use mag_render_behavior_glue::deformation::DeformationStore;
use mag_render_behavior_glue::main_packet::{
    MainBudgets, MainDecline, MainDeclineReason, MainSetupSource, build_main_packet,
};
use mag_render_behavior_glue::packet::PRODUCER_IDENTITY;
use mag_render_behavior_glue::programs::RsxTranslator;
use mag_render_behavior_glue::texture_upload::{
    TextureUploadCache, TextureUploadDeclineReason, UploadLimits, UploadedTextures,
};
use std::collections::BTreeMap;
use std::sync::Mutex;

// --- Guest memory ----------------------------------------------------------------------------

const PAGE: u32 = 0x1000;

/// Guest memory in 4 KiB pages: a page exists once written or reserved (zero-filled); a read
/// that touches a missing page fails.
#[derive(Default)]
struct Guest {
    pages: BTreeMap<u32, Vec<u8>>,
}

impl Guest {
    fn clone_pages(&self) -> Self {
        Self {
            pages: self.pages.clone(),
        }
    }
    fn page(&mut self, address: u32) -> &mut Vec<u8> {
        self.pages
            .entry(address / PAGE)
            .or_insert_with(|| vec![0; PAGE as usize])
    }
    fn reserve(&mut self, address: u32, bytes: u32) {
        let mut at = address & !(PAGE - 1);
        while at < address + bytes {
            self.page(at);
            at += PAGE;
        }
    }
    fn bytes(&mut self, address: u32, bytes: &[u8]) {
        for (i, byte) in bytes.iter().enumerate() {
            let at = address + i as u32;
            self.page(at)[(at % PAGE) as usize] = *byte;
        }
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

impl GuestMemory for Guest {
    fn read(&self, address: u32, length: u32) -> Result<Vec<u8>, SourceError> {
        let mut out = Vec::with_capacity(length as usize);
        let end = u64::from(address) + u64::from(length);
        let mut at = u64::from(address);
        while at < end {
            let page = self
                .pages
                .get(&((at / u64::from(PAGE)) as u32))
                .ok_or(SourceError {
                    address,
                    length,
                    reason: "unmapped".into(),
                })?;
            let within = (at % u64::from(PAGE)) as usize;
            let take = (end - at).min(u64::from(PAGE) - within as u64) as usize;
            out.extend_from_slice(&page[within..within + take]);
            at += take as u64;
        }
        Ok(out)
    }
}

// --- Layout of the generated image -----------------------------------------------------------

/// The executable's TOC, where the C ABI reads the producer inputs.
const TOC: u32 = RETAIL_V212.toc;
const RENDERER: u32 = 0x2_0000;
const PARAMS: u32 = 0x2_4000;
const JITTER: u32 = 0x2_5800;
const COMMON_VC: u32 = 0x2_5a00;
const VP_TABLE: u32 = 0x2_6000;
const FP_TABLE: u32 = 0x2_6400;
const VECTORS: u32 = 0x2_7000;
const PRODUCER_VP: u32 = 0x2_8000;
const PRODUCER_FP: u32 = 0x2_8200;
/// The lighting producer's vertex program object and fragment program file.
const LIGHTING_VP: u32 = 0x2_8600;
const LIGHTING_FP: u32 = 0x2_8800;
/// The fog producer's vertex program object and untinted fragment program file.
const FOG_VP: u32 = 0x2_8a00;
const FOG_FP: u32 = 0x2_8c00;
/// The quincunx resolve's and the downsample's programs.
const QUINCUNX_VP: u32 = 0x2_8e00;
const QUINCUNX_FP: u32 = 0x2_8e80;
const DOWNSAMPLE_VP: u32 = 0x2_8f00;
const DOWNSAMPLE_FP: u32 = 0x2_8f80;
/// The downsample record's depth plane: a local offset no table record names.
const DOWNSAMPLE_DEPTH: u32 = 0x0280_0000;
const GROUP12_DESCRIPTORS: u32 = 0x3_1000;
const ENVIRONMENT: u32 = 0x3_1800;
const DEFAULT_UNIT14: u32 = 0x3_1900;
const MATERIAL: u32 = 0x3_2000;
/// Texture objects: the two asset textures, the render target, and the lighting objects.
const OBJECT_DXT1: u32 = 0x3_4000;
const OBJECT_DXT5: u32 = 0x3_4100;
const OBJECT_TARGET: u32 = 0x3_4200;
const OBJECT_A: u32 = 0x3_4300;
const OBJECT_B: u32 = 0x3_4400;
const OBJECT_C: u32 = 0x3_4500;
const CHUNK: u32 = 0x3_8000;
const ASSET_BANK: u32 = 0x3_c000;
const MARKER: u32 = 0x4_0000;
const PASS: u32 = MARKER + L::PASS_FIRST;
const MESH: u32 = 0x4_4000;
const PARTITION: u32 = 0x4_6000;
const STREAMS: u32 = 0x5_0000;
const USER: u32 = 0x6_0050;
const COMMAND: u32 = USER - L::COMMAND_TO_USER;
const RECORD: u32 = 0x6_1000;
const LISTS: u32 = 0x6_2000;
const ITEMS: u32 = 0x7_0000;
const TRANSFORMS: u32 = 0x7_8000;

/// RSX local memory: its guest base and size.
const LOCAL: u32 = 0xc000_0000;
const LOCAL_SIZE: u32 = 0x1000_0000;
/// Local offsets of the asset textures.
const DXT1_AT: u32 = 0x0400_0000;
const DXT5_AT: u32 = 0x0400_1000;
const CUBE_AT: u32 = 0x0400_2000;
/// The shadow map: a Z24S8 plane in local memory that no surface record names, and its size.
const SHADOW_AT: u32 = 0x0300_0000;
const SHADOW: (u32, u32) = (128, 64);

const W: u32 = 64;
const H: u32 = 64;
/// The camera of the pass, and the cohort's one item.
const CAMERA: u16 = 1;
const ITEM_INDEX: u16 = 4;
/// The surface-table position whose colour plane unit 2 samples.
const TARGET_POSITION: u32 = 5;
/// Units the fragment program samples.
const UNITS: [u32; 4] = [0, 1, 2, 14];

const IDENTITY: V212MainIdentity = V212MainIdentity {
    vm: 7,
    invocation: 11,
    ppu_owner: 3,
    pass_occurrence: 5,
    execution_update: 13,
    publication: 17,
};
const SUBMISSION: V212MainSubmission = V212MainSubmission {
    user_block: USER,
    marker_base: MARKER,
    pass: PASS,
    identity: IDENTITY,
    sort_complete: true,
};

fn colour_offset(position: u32) -> u32 {
    0x0100_0000 + 0x10_0000 * position
}

fn depth_offset(position: u32) -> u32 {
    0x0200_0000 + 0x10_0000 * position
}

/// A `W`×`H` record: A8R8G8B8 colour and Z24S8 depth in local memory, no anti-aliasing.
fn surface_record(position: u32) -> [u32; 21] {
    let mut w = [0u32; 21];
    w[1] = W << 16;
    w[2] = H << 16;
    w[3] = 8 | (2 << 5);
    w[4] = 4 * W;
    w[8] = colour_offset(position);
    w[12] = DMA_LOCAL;
    w[16] = depth_offset(position);
    w[17] = 4 * W;
    w[18] = DMA_LOCAL;
    w
}

/// The words of a one-level 2-D or cube descriptor at local `offset` with border colour, clamp
/// to edge on every axis, `format` and size `width`×`height`, and `pitch`.
fn descriptor(
    offset: u32,
    format: u32,
    cube: bool,
    (width, height): (u32, u32),
    pitch: u32,
) -> [u32; 8] {
    [
        offset,
        (1 << 16) | (format << 8) | (2 << 4) | 8 | (u32::from(cube) << 2) | 1,
        0x0003_0303,
        0x8000_0000,
        0xaae4,
        0x0202_0000,
        (width << 16) | height,
        pitch,
    ]
}

fn dxt1() -> [u32; 8] {
    descriptor(DXT1_AT, 0x86, false, (8, 8), 0)
}
fn dxt5() -> [u32; 8] {
    descriptor(DXT5_AT, 0x88, false, (8, 8), 0)
}
fn cube() -> [u32; 8] {
    descriptor(CUBE_AT, 0x85, true, (4, 4), 0)
}
/// The colour plane of the surface at [`TARGET_POSITION`], as a texture.
fn render_target() -> [u32; 8] {
    descriptor(colour_offset(TARGET_POSITION), 0x85, false, (W, H), 4 * W)
}

/// Lighting's unit-0 source at renderer `+0x3120` (bank zero enabled): a linear A8R8G8B8
/// descriptor (`0xA5`) over the Z24S8 depth plane of the role-1, index-0 record, its packed alias
/// (`main-producer-inputs.md`, "Depth classification of the lighting source").
fn lighting_alias() -> [u32; 8] {
    let owner = table_position(1, 0) as u32;
    descriptor(depth_offset(owner), 0xA5, false, (W, H), 4 * W)
}

/// Lighting's unit-1 source at `PARAMS+0x1530`: the full descriptor of the shadow map, linear
/// DEPTH24_D8 (`0xB0`), depth comparison greater-or-equal, s and t clamped to the border, which
/// is white.
fn shadow_map() -> [u32; 12] {
    let compact = descriptor(SHADOW_AT, 0xB0, false, SHADOW, 4 * SHADOW.0);
    [
        compact[0],
        compact[1],
        (6 << 28) | 0x0003_0404,
        compact[3],
        compact[4],
        compact[5],
        compact[6],
        0xffff_ffff,
        compact[7],
        0,
        0,
        0,
    ]
}

/// The IO offset of setup-bank reference `slot`.
fn reference(slot: u32) -> u32 {
    if slot == 3 {
        GROUP13_BANK
    } else {
        0x0012_0400 + 0x80 * slot
    }
}

/// The group-13 setup bank: I/O page 2, which the window's map puts at [`IO_GUEST`].
const GROUP13_BANK: u32 = 0x0020_0100;
const IO_GUEST: u32 = 0x3020_0000;
/// Where the group-13 bank says the fog program's copy is: a local offset.
const FOG_COPY: u32 = 0x0360_0200;
/// Logical slots the fog fragment file maps: slot `s` to the inline row after its `s`-th
/// constant instruction, 16-byte unit `3 + 2s` of the microcode.
const FOG_SLOTS: u32 = 7;
/// The fog camera: its pointer variable and the camera object.
const FOG_VARIABLE: u32 = 0x2_9000;
const FOG_CAMERA: u32 = 0x2_9100;

/// The prepared rows the game would have put in the group-13 bank (untinted: `R0.w = 0`, the
/// atmosphere limit `R2.w = 2`).
fn prepared_rows() -> PreparedFogRows {
    let f = |v: [f32; 4]| v.map(f32::to_bits);
    PreparedFogRows {
        vertex: [f([0.25, 0.5, 0.0, 0.0]), f([1.0, 2.0, 3.0, 4.0])],
        fragment: [
            f([0.1, 0.2, 0.3, 0.0]),
            f([0.4, 0.5, 0.6, 0.7]),
            f([0.75, 0.5, 0.25, 2.0]),
            f([1.5, 1.5, 1.5, 1.5]),
            f([0.0, 0.0, 1.0, 1.0]),
        ],
    }
}

/// The fog parameter block: every lane 1 but the fog distance (4) and range (2), the
/// specification's vector F1.
fn fog_block() -> [f32; 16] {
    let mut block = [1.0f32; 16];
    block[4] = 4.0;
    block[5] = 2.0;
    block
}

/// The fog values the game computes from the image's inputs (`main-fog-values.md`).
fn fog_values_of(rows: PreparedFogRows, block: [f32; 16]) -> FogValues {
    fog_values(&FogValueInputs {
        prepared: rows,
        block: block.map(f32::to_bits),
        camera_slope: 0,
        camera_aspect: 0,
        z0: 0f32.to_bits(),
        z1: 1f32.to_bits(),
        pa: (-2f32).to_bits(),
        pb: 1f32.to_bits(),
        pc: 0,
        pd: 1f32.to_bits(),
        zh: 0.5f32.to_bits(),
        ftop: 1f32.to_bits(),
    })
    .unwrap()
}

/// A group-13 bank as the game writes it for `values` (`main-fog-values.md`, "Prepared rows on
/// retail 2.12"): the vertex program's static row, vertex rows 1 and 0, the program copy, one
/// 16-byte inline transfer per fragment row into the copy, the depth-bounds range, then return.
fn fog_bank(values: &FogValues) -> Vec<u8> {
    let header =
        |subchannel: u32, method: u32, count: u32| (count << 18) | (subchannel << 13) | method;
    let mut w = vec![header(0, 0x1efc, 5), 0x1d3, 0, 0, 0, 0];
    for row in [1u32, 0] {
        w.extend([header(0, 0x1efc, 5), row]);
        w.extend(values.vertex_rows[row as usize]);
    }
    w.extend([header(0, 0x08e4, 1), FOG_COPY | 1]);
    for (slot, row) in values.fragment_rows.iter().enumerate() {
        w.extend([header(3, 0x184, 2), DMA_LOCAL, DMA_LOCAL]);
        w.extend([header(3, 0x30c, 1), FOG_COPY]);
        w.extend([header(3, 0x300, 2), 0xb, 0x1000_1000]);
        let unit = 3 + 2 * slot as u32;
        w.extend([header(5, 0x304, 3), 4 * unit, 0x0001_0004, 0x0001_0004]);
        w.push(header(5, 0x400, 4));
        w.extend(row.iter().map(|v| v.rotate_left(16)));
    }
    w.extend([header(0, 0x380, 3), 1, values.bounds[0], values.bounds[1]]);
    w.push(0x0002_0000);
    w.iter().flat_map(|v| v.to_be_bytes()).collect()
}

// --- Programs ----------------------------------------------------------------------------------

fn half_exchanged(words: &[u32]) -> Vec<u8> {
    words
        .iter()
        .flat_map(|w| w.rotate_left(16).to_be_bytes())
        .collect()
}

/// One-instruction vertex program object: input 0 to the position output.
fn vertex_object() -> Vec<u8> {
    let src: u32 = 0x1b02;
    let mov: [u32; 4] = [
        (1 << 30) | (63 << 15),
        (1 << 22) | (src >> 9),
        (src & 511) << 23,
        (15 << 13) | 1,
    ];
    let mut b = vec![0u8; 48];
    b[0..2].copy_from_slice(&1u16.to_be_bytes());
    b[4..8].copy_from_slice(&1u32.to_be_bytes());
    b[8..12].copy_from_slice(&1u32.to_be_bytes());
    b[18..20].copy_from_slice(&32u16.to_be_bytes());
    for (i, w) in mov.iter().enumerate() {
        b[32 + 4 * i..36 + 4 * i].copy_from_slice(&w.to_be_bytes());
    }
    b
}

/// A fragment program that samples unit 0.
fn producer_fragment() -> Vec<u8> {
    half_exchanged(&[
        (0x17 << 24) | (15 << 9) | (4 << 13) | 1,
        1 | 0x1c800 | (7 << 18),
        0x1c800,
        0x1c800,
    ])
}

/// The item's fragment program: `TEX R0..R3` from texture coordinate 0 through units 0, 1, 2 and
/// 14, then `MUL R0, R0, c` with the constant row after it (row 5).
fn item_fragment() -> Vec<u8> {
    let mut words = Vec::new();
    for (register, unit) in UNITS.iter().enumerate() {
        words.extend([
            (0x17 << 24) | (unit << 17) | (15 << 9) | (4 << 13) | ((register as u32) << 1),
            1 | 0x1c800 | (7 << 18),
            0x1c800,
            0x1c800,
        ]);
    }
    words.extend([
        (2 << 24) | (15 << 9) | 1,
        0x1c800 | (7 << 18),
        2 | 0x1c800,
        0x1c800,
        1f32.to_bits(),
        0,
        0,
        1f32.to_bits(),
    ]);
    half_exchanged(&words)
}

/// The lighting fragment program file: `TEX R0` through unit 0 and `TEX R1` through unit 1, then
/// `MUL R0, R0, c` with one inline row. Its relocation directory maps logical slot 0 (lighting's
/// fragment row 0) to that row and slots 1 to 7 to none.
fn lighting_file() -> Vec<u8> {
    let mut words = Vec::new();
    for unit in [0u32, 1] {
        words.extend([
            (0x17 << 24) | (unit << 17) | (15 << 9) | (4 << 13) | (unit << 1),
            1 | 0x1c800 | (7 << 18),
            0x1c800,
            0x1c800,
        ]);
    }
    words.extend([
        (2 << 24) | (15 << 9) | 1,
        0x1c800 | (7 << 18),
        2 | 0x1c800,
        0x1c800,
        1f32.to_bits(),
        0,
        0,
        1f32.to_bits(),
    ]);
    let microcode = half_exchanged(&words);
    let start = 0x40usize;
    let lists = start + microcode.len();
    let mut file = vec![0u8; lists + 8];
    file[0..4].copy_from_slice(&(microcode.len() as u32).to_be_bytes());
    file[8..12].copy_from_slice(&0x40u32.to_be_bytes());
    file[16..20].copy_from_slice(&(start as u32).to_be_bytes());
    file[start..lists].copy_from_slice(&microcode);
    for slot in 0..8 {
        let list = if slot == 0 { lists } else { lists + 4 };
        file[24 + 4 * slot..28 + 4 * slot].copy_from_slice(&(list as u32).to_be_bytes());
    }
    // Slot 0: one row, the inline row after the third instruction (byte 48 = 16 · 3).
    file[lists..lists + 2].copy_from_slice(&1u16.to_be_bytes());
    file[lists + 2..lists + 4].copy_from_slice(&3u16.to_be_bytes());
    file
}

/// The untinted fog fragment program file: `TEX R0` through unit 0 and `TEX R1` through unit 1,
/// then seven `MUL` instructions, each with one inline row. Its relocation directory maps
/// logical slot `s < 7` to the row after the `s`-th `MUL` and slot 7 to none.
fn fog_file() -> Vec<u8> {
    let mut words = Vec::new();
    for unit in [0u32, 1] {
        words.extend([
            (0x17 << 24) | (unit << 17) | (15 << 9) | (4 << 13) | (unit << 1),
            1 | 0x1c800 | (7 << 18),
            0x1c800,
            0x1c800,
        ]);
    }
    for n in 0..FOG_SLOTS {
        words.extend([
            (2 << 24) | (15 << 9) | u32::from(n + 1 == FOG_SLOTS),
            0x1c800 | (7 << 18),
            2 | 0x1c800,
            0x1c800,
            0,
            0,
            0,
            0,
        ]);
    }
    let microcode = half_exchanged(&words);
    let start = 0x40usize;
    let lists = start + microcode.len();
    let mut file = vec![0u8; lists + 4 * 8];
    file[0..4].copy_from_slice(&(microcode.len() as u32).to_be_bytes());
    file[8..12].copy_from_slice(&0x40u32.to_be_bytes());
    file[16..20].copy_from_slice(&(start as u32).to_be_bytes());
    file[start..lists].copy_from_slice(&microcode);
    for slot in 0..8usize {
        let list = lists + 4 * slot;
        file[24 + 4 * slot..28 + 4 * slot].copy_from_slice(&(list as u32).to_be_bytes());
        if slot < FOG_SLOTS as usize {
            file[list..list + 2].copy_from_slice(&1u16.to_be_bytes());
            file[list + 2..list + 4].copy_from_slice(&(3 + 2 * slot as u16).to_be_bytes());
        }
    }
    file
}

const VERTICES: [[f32; 3]; 3] = [[-0.5, -0.5, 0.25], [0.5, -0.5, 0.25], [0.0, 0.5, 0.25]];

/// Synthetic texels for `descriptor`: its whole source span, a ramp.
fn texels(descriptor: &[u32; 8]) -> Vec<u8> {
    let layout = plan_upload(descriptor, u64::MAX).unwrap();
    (0..layout.source_bytes)
        .map(|n| (n * 7 + 3) as u8)
        .collect()
}

// --- The image ---------------------------------------------------------------------------------

fn build_guest() -> Guest {
    let mut g = Guest::default();
    g.reserve(0x1_0000, 0x7_0000);
    g.reserve(TOC, 0x4000);
    g.reserve(ITEMS, 0x1_0000);
    let at = |displacement: i32| TOC.wrapping_add_signed(displacement);
    let slots = &RETAIL_V212.globals;

    // Producer globals at the TOC, with the 2.12 layout.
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

    // Renderer: the surface table where 2.12 keeps it, Main's descriptor, bank zero enabled.
    assert_eq!(renderer::SURFACE_TABLE, RETAIL_V212_SURFACE_TABLE);
    for position in 0..8 {
        g.words(
            RENDERER + renderer::SURFACE_TABLE + 84 * position,
            &surface_record(position),
        );
    }
    let s = table_position(1, 0) as u32;
    assert_ne!(s, TARGET_POSITION);
    // Each record's colour as a texture: the descriptors fog samples the current surface with.
    for position in 0..8 {
        g.words(
            RENDERER + renderer::SURFACE_DESCRIPTORS + 32 * position,
            &descriptor(colour_offset(position), 0x85, false, (W, H), 4 * W),
        );
    }
    g.u32(RENDERER + renderer::SURFACE_BRANCH, 1);
    g.u8(RENDERER + renderer::STENCIL_BRANCH, 1);

    // The stencil-mask producer's programs, where 2.12 registers them.
    let (stencil_vertex, stencil_fragment) = RETAIL_V212.registry.stencil;
    g.u32(VP_TABLE + 12 * stencil_vertex + 4, PRODUCER_VP);
    g.bytes(PRODUCER_VP, &vertex_object());
    let fragment = producer_fragment();
    g.u32(FP_TABLE + 16 * stencil_fragment + 4, PRODUCER_FP);
    g.u32(
        FP_TABLE + 16 * stencil_fragment + 8,
        24 + fragment.len() as u32,
    );
    g.u32(PRODUCER_FP, fragment.len() as u32);
    g.u32(PRODUCER_FP + 8, 0x40);
    g.u32(PRODUCER_FP + 16, 24);
    g.bytes(PRODUCER_FP + 24, &fragment);

    // The lighting producer (`main-lighting.md`): its programs where 2.12 registers them, the
    // camera and depth inputs of the specification's vectors L1 and L6, the explicit producer
    // size, and its two texture sources.
    let (lighting_vertex, lighting_fragment) = RETAIL_V212.registry.lighting;
    g.u32(VP_TABLE + 12 * lighting_vertex + 4, LIGHTING_VP);
    g.bytes(LIGHTING_VP, &vertex_object());
    let file = lighting_file();
    g.u32(FP_TABLE + 16 * lighting_fragment + 4, LIGHTING_FP);
    g.u32(FP_TABLE + 16 * lighting_fragment + 8, file.len() as u32);
    g.bytes(LIGHTING_FP, &file);
    let projection = RENDERER + renderer::PROJECTION;
    g.f32(projection + 0x54, 2.0);
    g.f32(projection + 0x58, 100.0);
    g.f32(projection + 0x60, 0.5);
    g.floats(
        projection + 0x70,
        &[
            0.0, 2.0, 0.0, 0.0, -4.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.5, 0.0, 1.0, 2.0, 3.0, 1.0,
        ],
    );
    g.f32(projection + 0xa24, 1.75);
    g.f32(RENDERER + renderer::DEPTH_DISTANCE + 4, 3.0);
    g.f32(RENDERER + renderer::DEPTH_DISTANCE + 0x10, 5.0);
    g.u32(RENDERER + renderer::EXPLICIT_WIDTH, W);
    g.u32(RENDERER + renderer::EXPLICIT_HEIGHT, H);
    g.words(
        RENDERER + renderer::LIGHTING_SOURCE_BANK_ZERO,
        &lighting_alias(),
    );
    g.floats(VECTORS, &[1.0; 4]);
    g.f32(VECTORS + 0x10, 1.0);
    g.floats(VECTORS + 0x20, &[0.5, 0.0, 0.0, 0.0]);
    g.floats(VECTORS + 0x30, &[-0.5, 0.0, 0.0, 0.0]);
    g.floats(VECTORS + 0x40, &[0.5, 0.0, 0.0, 0.0]);
    for (displacement, value) in [
        (slots.zh, 0.5),
        (slots.pa, -2.0),
        (slots.pb, 1.0),
        (slots.pc, 0.0),
        (slots.pd, 1.0),
        (slots.loff, 0.0),
    ] {
        g.f32(at(displacement), value);
    }
    let identity = [
        1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0,
    ];
    g.floats(PARAMS + RETAIL_V212.params.transform0, &identity);
    g.floats(PARAMS + RETAIL_V212.params.transform1, &identity);
    g.words(PARAMS + RETAIL_V212.params.lighting_unit1, &shadow_map());

    // The fog producer (`main-fog.md`): its programs where 2.12 registers them (the untinted
    // fragment program only), the camera through its pointer variable, the fog parameter block
    // and `FTOP`, and the group-13 bank the game would have written for those inputs.
    let registry = &RETAIL_V212.registry;
    g.u32(VP_TABLE + 12 * registry.fog_vertex + 4, FOG_VP);
    g.bytes(FOG_VP, &vertex_object());
    let file = fog_file();
    g.u32(FP_TABLE + 16 * registry.fog_untinted + 4, FOG_FP);
    g.u32(FP_TABLE + 16 * registry.fog_untinted + 8, file.len() as u32);
    g.bytes(FOG_FP, &file);
    g.u32(at(slots.camera), FOG_VARIABLE);
    g.u32(FOG_VARIABLE, FOG_CAMERA);
    g.f32(FOG_CAMERA + 0x60, 0.0);
    g.f32(FOG_CAMERA + 0xa24, 0.0);
    g.f32(at(slots.ftop), 1.0);
    g.floats(RENDERER + renderer::FOG_BLOCK, &fog_block());
    // The group-15 producers' programs where 2.12 registers them: each samples unit 0. The
    // downsample record outside the table: a depth-only Z24S8 plane of Main's size.
    for (vertex, fragment, vp, fp) in [
        (
            registry.quincunx.0,
            registry.quincunx.1,
            QUINCUNX_VP,
            QUINCUNX_FP,
        ),
        (
            registry.downsample.0,
            registry.downsample.1,
            DOWNSAMPLE_VP,
            DOWNSAMPLE_FP,
        ),
    ] {
        g.u32(VP_TABLE + 12 * vertex + 4, vp);
        g.bytes(vp, &vertex_object());
        let fragment_bytes = producer_fragment();
        g.u32(FP_TABLE + 16 * fragment + 4, fp);
        g.u32(
            FP_TABLE + 16 * fragment + 8,
            24 + fragment_bytes.len() as u32,
        );
        g.u32(fp, fragment_bytes.len() as u32);
        g.u32(fp + 8, 0x40);
        g.u32(fp + 16, 24);
        g.bytes(fp + 24, &fragment_bytes);
    }
    let mut q = surface_record(0);
    q[8] = 0;
    q[12] = 0;
    q[16] = DOWNSAMPLE_DEPTH;
    g.words(RENDERER + renderer::DOWNSAMPLE_RECORD, &q);
    g.reserve(IO_GUEST, 0x1000);
    g.bytes(
        IO_GUEST + (GROUP13_BANK & 0xf_ffff),
        &fog_bank(&fog_values_of(prepared_rows(), fog_block())),
    );

    // The pass record, with the 2.12 layout, on the marker grid.
    let pass = PASS_V212;
    let p = |offset: u32| PASS + offset;
    g.u32(p(pass.self_reference), PASS);
    g.u32(p(pass.asset_bank), ASSET_BANK);
    g.f32(p(pass.alpha_modulation), 0.5);
    g.f32(p(pass.depth_anchor), 2.0);
    g.floats(
        p(pass.view),
        &[
            1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0,
        ],
    );
    g.f32(p(pass.binding_lane3), 7.0);
    g.u32(p(pass.unit11_full), GROUP12_DESCRIPTORS);
    g.floats(p(pass.distance_words), &[10.0, 20.0, 30.0, 1.0, 2.0, 4.0]);
    g.u32(p(pass.control), 3);
    g.floats(
        p(pass.water_rows),
        &[1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0],
    );
    g.u32(p(pass.unit12_compact), GROUP12_DESCRIPTORS + 0x40);
    g.u32(p(pass.unit13_compact), GROUP12_DESCRIPTORS + 0x60);
    g.f32(p(pass.depth_scale), 1.0);
    g.u32(p(pass.workers), 2);
    g.u32(p(pass.geometry_mode), 8);
    g.u32(p(pass.environment), ENVIRONMENT);
    g.floats(p(pass.wind), &[1.0, 0.0, 0.5, 0.5, 12.5]);
    g.u32(p(RETAIL_V212_DEFAULT_UNIT14), DEFAULT_UNIT14);
    g.words(DEFAULT_UNIT14, &cube());
    for (offset, address) in [(0, 0x10), (0x40, 0x20), (0x60, 0x30)] {
        g.words(
            GROUP12_DESCRIPTORS + offset,
            &[
                address,
                0x0001_8521,
                0,
                0x8000_0000,
                0xaae4,
                0x0202_0000,
                0x0010_0010,
                64,
            ],
        );
    }
    for row in 0..4u32 {
        let mut values = [0.0f32; 4];
        values[row as usize] = 1.0;
        g.floats(ENVIRONMENT + 0x10 + 16 * row, &values);
    }

    // Main's setup on 2.12: the user block's group word, lists enabled, depth control 0, and
    // seventeen resolved setup-bank references at pass +0x208.
    g.u32(USER + 0x40, 0x0001_ffff);
    g.u32(USER + 0x44, 0x015a_5a5a);
    for slot in 0..v212::REFERENCES as u32 {
        g.u32(PASS + L::PASS_SETUP_REFERENCES + 4 * slot, reference(slot));
    }

    // The cohort: one item, group 1, in shard 0, for camera 1.
    g.u32(COMMAND + L::COHORT_RECORD_WORD, RECORD);
    // The record's transfer entries (the job's own bytes, the pass record, the marker block, then
    // each shard list's head).
    g.words(
        RECORD,
        &[
            0x100,
            COMMAND + 0x180,
            L::PASS_BYTES,
            PASS,
            4 * L::MARKER_SHARD_BYTES,
            MARKER + L::MARKER_BLOCK,
        ],
    );
    for shard in 0..4 {
        let entry = RECORD + 8 * (L::RECORD_FIRST_SHARD_ENTRY + shard);
        g.words(entry, &[L::LIST_HEAD_BYTES, LISTS + 0x2000 * shard]);
        g.reserve(LISTS + 0x2000 * shard, L::LIST_BYTES);
    }
    g.u16(LISTS, ITEM_INDEX);
    g.u32(MARKER + L::MARKER_ITEMS, ITEMS);
    g.u32(MARKER + L::MARKER_TRANSFORMS, TRANSFORMS);
    g.u32(PASS + L::PASS_ITEMS, ITEMS);
    g.u32(PASS + L::PASS_TRANSFORMS, TRANSFORMS);
    g.u16(PASS + L::PASS_CAMERA, CAMERA);
    let block = MARKER + L::MARKER_BLOCK;
    g.reserve(block, 4 * L::MARKER_SHARD_BYTES);
    g.u32(block + 4, 1);
    g.u32(block + L::MARKER_TOTAL, 1);

    // The item record: group 1, technique selector 0, the material, lighting object A at +9 (its
    // last byte is the mesh index's first, 0 here), B at +0x10 with one earlier camera bit, C at
    // +0x14 with camera 1's transform bit, three lighting objects (+0x1B bit 0), and the
    // transform base slot 0 above the material's length (0x30 units).
    let item = ITEMS + L::ITEM_BYTES * u32::from(ITEM_INDEX);
    let mut mbi = [0u8; 32];
    // 2.12 keeps the group in bits 6–3 of byte 0 (the low three bits are other data). Byte 0's
    // high nibble reads 0 here: the planner must take the cohort's group, which matches the
    // mesh's group 1, not v1.0's nibble.
    mbi[0] = 1 << L::ITEM_GROUP_SHIFT | 0b101;
    assert_eq!(mbi[0] >> 4, 0);
    mbi[6..9].copy_from_slice(&MATERIAL.to_be_bytes()[0..3]);
    mbi[9..13].copy_from_slice(&OBJECT_A.to_be_bytes());
    assert_eq!((MESH / 16) >> 24, OBJECT_A & 0xff);
    mbi[13..16].copy_from_slice(&(MESH / 16).to_be_bytes()[1..]);
    mbi[0x10..0x14].copy_from_slice(&(OBJECT_B | 0b0001).to_be_bytes());
    mbi[0x14..0x18].copy_from_slice(&(OBJECT_C | 0b0110).to_be_bytes());
    mbi[0x1b] = 1;
    mbi[0x1c..0x20].copy_from_slice(&0x30u32.to_be_bytes());
    g.bytes(item, &mbi);
    // Slot 0 + one earlier camera bit.
    let transform = TRANSFORMS + L::TRANSFORM_BYTES;
    g.f32(transform + 0x0c, 1.0);
    g.f32(transform + 0x1c, 1.0);
    for row in 0..4 {
        g.f32(transform + 0x20 + 20 * row, 1.0);
    }

    // The material: values, technique map at +0x280 and table at +0x2C0, one parameter, and
    // four texture records at +0x60 for technique 0.
    let m = MATERIAL;
    g.floats(
        m,
        &[0.5, 1.0, 0.0, 1.0, 0.5, 0.25, 2.0, 0.0, 0.25, 1.0, 4.0, 0.0],
    );
    g.u32(m + 0x38, CHUNK);
    g.u16(m + 0x44, 0x100);
    g.u16(m + 0x46, 0x200);
    g.u16(m + 0x48, 0x280);
    g.u16(m + 0x4a, 0x2c0);
    g.u16(m + 0x4c, 1);
    g.u8(m + 0x5c, 51);
    g.u8(m + 0x280 + 1, 0);
    g.bytes(m + 0x288, &(1u64 << 7).to_be_bytes());
    g.words(m + 0x2c0, &[0, 0x140]);
    g.u32(m + 0x100 + 4, 1);
    g.u8(m + 0x100 + 10, 7);
    g.u16(m + 0x100 + 12, 0x100);
    g.floats(m + 0x200, &[0.25, 0.5, 0.75, 1.0]);
    // Records: (object, semantic code, cube flag, destination offset in the chunk).
    let records = [
        (OBJECT_DXT1, 3, 1, 0x110),
        (OBJECT_DXT5, 3, 1, 0x114),
        (OBJECT_TARGET, 3, 1, 0x118),
        (OBJECT_C, 2, 3, 0x11c),
    ];
    g.u8(m + 0x55, records.len() as u8);
    for (i, &(object, semantic, cube_flag, offset)) in records.iter().enumerate() {
        let r = m + 0x60 + 32 * i as u32;
        g.words(r, &[CHUNK + offset, object, 1]);
        g.u8(r + 12, semantic);
        g.u8(r + 13, cube_flag);
        g.u32(r + 16, offset);
    }

    // Texture objects: resident, each with its descriptor at +0x30. A and B are placeholders.
    for (object, words, residency) in [
        (OBJECT_DXT1, dxt1(), 2),
        (OBJECT_DXT5, dxt5(), 2),
        (OBJECT_TARGET, render_target(), 2),
        (OBJECT_A, dxt1(), 1),
        (OBJECT_B, dxt1(), 1),
        (OBJECT_C, cube(), 2),
    ] {
        g.u8(object + 0x10, residency);
        g.words(object + 0x30, &words);
    }

    // The technique chunk: objects, vertex and fragment descriptors, the parameter's
    // destination word at +0x100, and the four texture destination words (units 0, 1, 2, 14).
    g.u32(CHUNK, 0x10);
    g.u32(CHUNK + 0x10 + 12, 0x10);
    g.u32(CHUNK + 0x20 + 12, 0x20);
    g.u32(CHUNK + 0x20 + 16, 0x40);
    g.u32(CHUNK + 0x40 + 16, 0x40);
    g.u32(CHUNK + 0x60 + 16, 0x60);
    g.bytes(CHUNK + 0x80, &vertex_object());
    let microcode = item_fragment();
    g.u32(CHUNK + 0xc0, microcode.len() as u32);
    g.u32(CHUNK + 0xc0 + 8, 0x40);
    g.u32(CHUNK + 0xc0 + 12, 0x2);
    // Relocation directory: slot 0 → the inline constant row 5.
    g.u32(CHUNK + 0xc0 + 24, 0x30);
    g.u16(CHUNK + 0xc0 + 0x30, 1);
    g.u16(CHUNK + 0xc0 + 0x32, 5);
    g.u32(CHUNK + 0x100, 3 << 24);
    g.u32(CHUNK + 0x104, 3 << 24);
    for (n, unit) in UNITS.iter().enumerate() {
        g.u32(CHUNK + 0x110 + 4 * n as u32, 0x6000_0012 | (unit << 14));
    }
    g.bytes(ASSET_BANK, &microcode);

    // The mesh and its one static partition: float positions, three indices.
    g.floats(MESH + 0x20, &[1.0, 2.0, 3.0, 4.0]);
    g.u32(MESH + 0x34, 2);
    g.u32(MESH + 0x50, 0x8000_0000 | (PARTITION - ASSET_BANK));
    g.u32(MESH + 0x9c, 0x1000);
    g.u8(MESH + 0xa2, 1);
    g.u16(MESH + 0xbc, 1);
    let stream = |k: u32| PARTITION + 0x30 + 8 * k;
    let mut config = [0u8; 16];
    config[3] = 255;
    config[4] = 4;
    config[8..10].copy_from_slice(&3u16.to_be_bytes());
    config[10..12].copy_from_slice(&3u16.to_be_bytes());
    g.bytes(STREAMS + 0x600, &config);
    g.words(stream(19), &[16, STREAMS + 0x600]);
    g.bytes(
        STREAMS + 0x700,
        &[1, 16, 0, 0, 0, 0, 0, 0, 0, 2, 3, 1, 12, 0, 0, 0],
    );
    g.words(stream(0), &[16, STREAMS + 0x700]);
    g.bytes(STREAMS + 0x400, &[0, 0, 0, 1, 0, 2]);
    g.words(stream(1), &[6, STREAMS + 0x400]);
    for (v, position) in VERTICES.iter().enumerate() {
        g.floats(STREAMS + 12 * v as u32, position);
    }
    g.words(stream(7), &[36, STREAMS]);
    g.u32(PARTITION + 0xfc, 1);

    // The asset textures' texels in local memory.
    for words in [dxt1(), dxt5(), cube()] {
        g.bytes(LOCAL + words[0], &texels(&words));
    }
    g
}

/// The values of a fully known boundary snapshot, in method order (`main_frame.rs`'s).
fn boundary() -> Vec<u32> {
    let mut pairs: Vec<(u32, u32)> = inherited_snapshot_methods()
        .into_iter()
        .map(|m| (m, 0))
        .collect();
    let mut set = |method: u32, value: u32| {
        pairs.iter_mut().find(|(m, _)| *m == method).unwrap().1 = value;
    };
    for (method, value) in [
        // Colour target A, the only selector a Main pass opens with.
        (0x220, 1),
        (0x1834, 0x901),
        (0x1830, 0x405),
        (0x314, 0x0001_0001),
        (0x320, 0x8006_8006),
        (0xa6c, 0x203),
        (0x308, 0x207),
        (0x324, 0x0101_0101),
        (0x370, 0xffff),
        (0x388, 0x3f80_0000),
    ] {
        set(method, value);
    }
    for base in [0x32c, 0x34c] {
        for (i, value) in [0xff, 0x207, 0, 0xff, 0x1e00, 0x1e00, 0x1e00]
            .into_iter()
            .enumerate()
        {
            set(base + 4 * i as u32, value);
        }
    }
    pairs.into_iter().map(|(_, value)| value).collect()
}

fn inherited() -> InheritedMainState {
    decode_boundary(&boundary()).unwrap()
}

/// A host that has every allocation asked for, at the key's size, every plane cleared.
fn resolve(key: &SurfaceKey) -> Result<ResolvedSurface, ResolveRefusal> {
    let format = if key.kind == KIND_COLOUR {
        match key.format {
            8 => host_format::RGBA8,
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

/// RSX local memory, and I/O page 2 where the group-13 bank is.
fn local_map() -> FixedAddressMap {
    FixedAddressMap {
        local: Some((LOCAL, LOCAL_SIZE)),
        io_pages: vec![(2, IO_GUEST)],
    }
}

/// The window's inputs: everything the host passes. The generation flag and the colour target
/// are read by the window itself.
fn inputs(map: &FixedAddressMap) -> V212FrameInputs<'_> {
    V212FrameInputs {
        toc: Some(TOC),
        inherited: Some(inherited()),
        address_map: map,
        sample_grid: (1, 1),
        target_index: 0,
        alpha_window_tail: [0; 3],
        budgets: MainBudgets::default(),
        omit_unsupported_geometry: false,
    }
}

/// Role forcing on (`+0x3174`) with `+0x317C` clear: the 2.12 rule disables the producer-generation
/// flag, so the setup banks' producers do nothing (`main-effects.md`, "Generation guard"). Every
/// surface selection is forced to role 2, so Main draws into the role-2 record of index 0.
fn without_generation(g: &mut Guest) {
    g.u32(RENDERER + renderer::SELECTION_CONTROLS, 1);
    g.u32(RENDERER + renderer::SELECTION_CONTROLS + 8, 0);
}

/// The guest with the generation flag disabled ([`without_generation`]).
fn build_guest_without_generation() -> Guest {
    let mut g = build_guest();
    without_generation(&mut g);
    g
}

type Decline = mag_render_adapter_scene::v212_main_window::V212MainDecline;

/// The texture outcome of one window: its declines and how many images it uploaded.
type Textures = (Vec<TextureUploadDeclineReason>, usize);

fn textures<T>(targets: &UploadedTextures<'_, T>) -> Textures {
    (
        targets
            .declines()
            .iter()
            .map(|d| d.reason.clone())
            .collect(),
        targets.uploaded().len(),
    )
}

/// The whole window over `guest` (`build_v212_main`), its targets wrapped with `cache`.
fn build(
    guest: &Guest,
    inputs: &V212FrameInputs<'_>,
    cache: &mut TextureUploadCache,
) -> (Result<V212MainPacket, Decline>, Textures) {
    let mut host = resolve;
    let mut targets = UploadedTextures::new(
        V212Surfaces::retail_v212(Some(&mut host)),
        cache,
        guest,
        inputs.address_map,
    );
    let built = build_v212_main(
        guest,
        &SUBMISSION,
        inputs,
        &V212CopyBudgets::default(),
        &mut targets,
        &mut ProgramCompiler::new(RsxTranslator, true),
        &mut DeformationStore::new(),
    );
    (built, textures(&targets))
}

fn validate(builder: &SceneBuilder) {
    let view = builder.view();
    // SAFETY: the descriptor points into `builder` and `view`, both alive and unchanged.
    let status = unsafe { mag_render_native::validate_scene_packet_v3(view.desc()) };
    assert_eq!(status, Ok(()));
}

// --- The window --------------------------------------------------------------------------------

#[test]
fn an_unmodified_window_uploads_its_asset_textures_and_validates() {
    // The whole window, every setup reference resolved as on 2.12, with the inputs the host
    // passes. With the generation flag disabled the initial, group-13 and group-15 producer events
    // are no-ops, so the walk prepares the item, the finish completes and the packet validates.
    let guest = build_guest_without_generation();
    let map = local_map();
    let mut cache = TextureUploadCache::new(UploadLimits::default());
    let (built, (declines, uploaded)) = build(&guest, &inputs(&map), &mut cache);
    let packet = built.unwrap();
    assert!(declines.is_empty(), "{declines:?}");
    let setup = packet.setup.unwrap().record().unwrap();
    assert!(setup.initial.iter().all(|r| *r != 0));
    assert!(setup.group_thirteen != 0 && setup.group_fifteen.iter().all(|r| *r != 0));
    assert_eq!(packet.items, 1);
    validate(&packet.builder);
    let (b, imports) = (&packet.builder, &packet.imports);

    // The item's draw samples the four units, in unit order, each through a view of its image.
    let draw = b
        .passes
        .iter()
        .flat_map(|p| &p.draws)
        .find(|d| d.source_item & PRODUCER_IDENTITY == 0)
        .unwrap();
    assert_eq!(draw.textures.len(), 4);
    let images: Vec<u32> = (0..4)
        .map(|n| b.views[draw.textures[n].3 as usize].0.image)
        .collect();

    // Units 0, 1 and 14 are uploaded: owned images with their texels, never imports. DXT1 and
    // DXT5 stay block-compressed (BC1, BC3); the cube is six RGBA8 faces.
    assert_eq!(uploaded, 3);
    for (n, format, layers) in [(0, 6, 1), (1, 8, 1), (3, 1, 6)] {
        let image = &b.images[images[n] as usize];
        assert_eq!(
            (image.format, image.layers),
            (format, layers),
            "unit {}",
            UNITS[n]
        );
        assert_eq!(image.subresources.len(), layers as usize);
        assert!(imports.iter().all(|i| i.image != images[n]));
    }
    assert_eq!(b.images[images[3] as usize].dimension, DIMENSION_CUBE);
    assert_eq!(b.views[draw.textures[3].3 as usize].1, DIMENSION_CUBE);

    // Unit 2 names a render target: imported, by the surface key of its colour plane, with no
    // texels, and its colour plane required.
    assert!(b.images[images[2] as usize].subresources.is_empty());
    let import = imports
        .iter()
        .find(|i| i.image == images[2])
        .expect("the render target stays an import");
    assert_eq!(import.surface, 1 + colour_offset(TARGET_POSITION));
    assert_eq!(import.required_planes, 1);

    // The cache read each source once (no write watch: counted snapshot reads) and decoded it.
    let stats = cache.stats();
    assert_eq!(
        (stats.decodes, stats.snapshot_reads, stats.entries),
        (3, 3, 3)
    );

    // A second window over the same memory reuses the decoded images by content.
    let (again, (declines, uploaded)) = build(&guest, &inputs(&map), &mut cache);
    assert!(declines.is_empty());
    assert_eq!(uploaded, 3);
    validate(&again.unwrap().builder);
    let stats = cache.stats();
    assert_eq!(
        (stats.decodes, stats.content_hits, stats.snapshot_reads),
        (3, 3, 6)
    );
}

#[test]
fn asset_textures_decline_by_name_without_a_map() {
    let guest = build_guest_without_generation();
    // No local mapping: the asset textures cannot be read, and the window declines at the first.
    let map = FixedAddressMap::default();
    let mut cache = TextureUploadCache::new(UploadLimits::default());
    let (built, (declines, uploaded)) = build(&guest, &inputs(&map), &mut cache);
    let decline = built.unwrap_err();
    assert_eq!(
        (decline.reason, decline.packet),
        (D::Packet, Some(MainDeclineReason::TextureImageUnavailable))
    );
    assert_eq!(uploaded, 0);
    assert!(!declines.is_empty());
    assert!(
        declines
            .iter()
            .all(|d| matches!(d, TextureUploadDeclineReason::Upload(_)))
    );
    assert_eq!(
        cache.stats().declines.get("unreadable"),
        Some(&(declines.len() as u64))
    );

    // A local map too small for the texels declines the same way.
    let short = FixedAddressMap {
        local: Some((LOCAL, DXT1_AT + 16)),
        io_pages: Vec::new(),
    };
    let (built, _) = build(&guest, &inputs(&short), &mut cache);
    assert_eq!(
        built.unwrap_err().packet,
        Some(MainDeclineReason::TextureImageUnavailable)
    );
}

#[test]
fn the_window_reads_its_generation_flag_and_colour_target() {
    let map = local_map();
    let mut cache = TextureUploadCache::new(UploadLimits::default());

    // Role forcing off, as in every recorded run: the flag is enabled, so the walk starts with
    // the initial producers. The stencil mask and the lighting producer run, the Main pass
    // opens, the item is prepared with its textures uploaded, and the finish runs fog from the
    // group-13 bank, then the quincunx resolve and the downsample: the whole window plans.
    let guest = build_guest();
    let (built, (declines, uploaded)) = build(&guest, &inputs(&map), &mut cache);
    let packet = built.unwrap();
    assert_eq!(packet.builder.passes.len(), 8);
    assert!(declines.is_empty(), "{declines:?}");
    assert_eq!(uploaded, 3);
    assert_eq!(validate_v5(&packet.builder), Ok(()));

    // Role forcing on keeps the flag enabled while `+0x317C` is set. The stencil mask then
    // samples the role-2 record of index 0, so its descriptor is the one written here. Role
    // forcing stops the fog producer before its draws, and the quincunx resolve does nothing
    // because the current surface is a role-2 record; the downsample still runs.
    let mut forced = build_guest();
    without_generation(&mut forced);
    forced.u32(RENDERER + renderer::SELECTION_CONTROLS + 8, 1);
    let (built, _) = build(&forced, &inputs(&map), &mut cache);
    let packet = built.unwrap();
    let producers = packet
        .builder
        .passes
        .iter()
        .filter(|p| p.draws[0].source_item & PRODUCER_IDENTITY != 0)
        .count();
    // The stencil mask, lighting's two draws and the downsample.
    assert_eq!(producers, 4);
    assert_eq!(validate_v5(&packet.builder), Ok(()));

    // With it clear the flag is disabled: the initial events do nothing, and the Main pass opens
    // with the predicted boundary's colour-target selector. Any selector but colour target A
    // declines there (packet reason 30), before the first draw.
    let guest = build_guest_without_generation();
    for selector in [0, 2, 0x13] {
        let mut values = boundary();
        let at = inherited_snapshot_methods()
            .iter()
            .position(|m| *m == 0x220)
            .unwrap();
        values[at] = selector;
        let predicted = decode_boundary(&values).unwrap();
        assert_eq!(predicted.colour_target, selector);
        let host = V212FrameInputs {
            inherited: Some(predicted),
            ..inputs(&map)
        };
        let (built, _) = build(&guest, &host, &mut cache);
        let decline = built.unwrap_err();
        assert_eq!(
            (decline.reason, decline.packet),
            (D::Packet, Some(MainDeclineReason::Packet)),
            "selector {selector:#x}"
        );
        assert!(
            decline.detail.contains("colour target"),
            "{}",
            decline.detail
        );
        assert_eq!(packet_reason_code(MainDeclineReason::Packet), 30);
    }

    // A 2.12 window reads the flag: one supplied by a caller is refused rather than preferred.
    let budgets = V212CopyBudgets::default();
    let copy = HeldCopy::new(&guest, budgets.copy_bytes);
    let cohort = copy_cohort(&copy, &SUBMISSION, &budgets).unwrap();
    let (_, record) = copy_setup(&copy, &SUBMISSION, &cohort).unwrap();
    let inputs = inputs(&map);
    let mut window = main_window(&copy, &cohort, &IDENTITY, record, &inputs).unwrap();
    assert_eq!(window.colour_target, Some(1));
    window.generation = Some(1);
    let mut host = resolve;
    let decline = build_main_packet(
        &window,
        &mut V212Surfaces::retail_v212(Some(&mut host)),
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
}

// --- Lighting ----------------------------------------------------------------------------------

/// The flag-enabled window, planned by `build_main_packet` with its group-13 and group-15
/// references cleared, so its finish raises no producer the builder does not run. Returns the
/// planned packet (or decline) and the targets' imports.
fn plan_with_lighting(
    guest: &Guest,
    host: &mut dyn FnMut(&SurfaceKey) -> Result<ResolvedSurface, ResolveRefusal>,
) -> (
    Result<mag_render_behavior_glue::main_packet::MainPacket, MainDecline>,
    Vec<PacketImport>,
) {
    plan_cleared(guest, host, Clear::FogAndGroupFifteen)
}

/// As [`plan_with_lighting`], with the references `clear` names cleared.
/// Which producer references a planned window has cleared.
#[derive(Clone, Copy, PartialEq, Eq)]
enum Clear {
    Nothing,
    GroupFifteen,
    FogAndGroupFifteen,
}

fn plan_cleared(
    guest: &Guest,
    host: &mut dyn FnMut(&SurfaceKey) -> Result<ResolvedSurface, ResolveRefusal>,
    clear: Clear,
) -> (
    Result<mag_render_behavior_glue::main_packet::MainPacket, MainDecline>,
    Vec<PacketImport>,
) {
    let map = local_map();
    let budgets = V212CopyBudgets::default();
    let copy = HeldCopy::new(guest, budgets.copy_bytes);
    let cohort = copy_cohort(&copy, &SUBMISSION, &budgets).unwrap();
    let (_, mut record) = copy_setup(&copy, &SUBMISSION, &cohort).unwrap();
    if clear == Clear::FogAndGroupFifteen {
        record.group_thirteen = 0;
    }
    if clear != Clear::Nothing {
        record.group_fifteen = [0; 2];
    }
    let inputs = inputs(&map);
    let mut window = main_window(&copy, &cohort, &IDENTITY, record, &inputs).unwrap();
    window.setup = MainSetupSource::Decoded {
        record,
        bounds_range: v212::BOUNDS_RANGE,
    };
    let mut cache = TextureUploadCache::new(UploadLimits::default());
    let mut resolver = |key: &SurfaceKey| host(key);
    let mut targets = UploadedTextures::new(
        V212Surfaces::retail_v212(Some(&mut resolver)),
        &mut cache,
        guest,
        &map,
    );
    let planned = build_main_packet(
        &window,
        &mut targets,
        &mut ProgramCompiler::new(RsxTranslator, true),
        &mut DeformationStore::new(),
    );
    let imports = match &planned {
        Ok(packet) => targets
            .inner()
            .plan_imports(&packet.builder)
            .unwrap()
            .into_iter()
            .map(|(import, _)| import)
            .collect(),
        Err(_) => Vec::new(),
    };
    (planned, imports)
}

fn validate_v5(builder: &SceneBuilder) -> Result<(), i32> {
    let view = builder.view();
    let desc = view.desc_v5();
    // SAFETY: the descriptor points into `builder` and `view`, both alive and unchanged.
    unsafe { mag_render_native::validate_scene_packet_v5(&desc) }
}

#[test]
fn a_window_with_lighting_plans_a_validated_abi5_packet() {
    let guest = build_guest();
    let (planned, imports) = plan_with_lighting(&guest, &mut resolve);
    let packet = planned.unwrap();
    let b = &packet.builder;

    // Passes: the stencil mask, lighting's two draws (bank zero is enabled), then Main's pass.
    let producers: Vec<u64> = b
        .passes
        .iter()
        .flat_map(|p| &p.draws)
        .map(|d| d.source_item)
        .filter(|item| item & PRODUCER_IDENTITY != 0)
        .collect();
    assert_eq!(producers.len(), 3);
    assert!(b.passes.len() >= 4);
    let draw1 = &b.passes[1];
    let draw2 = &b.passes[2];

    // Two depth-colour steps before lighting's first pass: the packed alias of the role-1,
    // index-0 record's depth into RGBA8, and the shadow map's normalised depth into R32F.
    assert_eq!(b.depth_colour.len(), 2);
    let (alias, shadow) = (b.depth_colour[0], b.depth_colour[1]);
    assert_eq!((alias.before_pass, shadow.before_pass), (1, 1));
    assert_eq!(
        (alias.encoding, shadow.encoding),
        (
            mag_render_abi::packet::DEPTH_COLOUR_PACKED_Z24S8,
            mag_render_abi::packet::DEPTH_COLOUR_NORMALISED
        )
    );
    let image = |i: u32| &b.images[i as usize];
    assert_eq!(
        (
            image(alias.target_image).format,
            image(alias.target_image).width
        ),
        (host_format::RGBA8, W)
    );
    assert_eq!(
        (
            image(shadow.target_image).format,
            image(shadow.target_image).width,
            image(shadow.target_image).height
        ),
        (host_format::R32F, SHADOW.0, SHADOW.1)
    );
    // The alias reads Main's own depth (the role-1, index-0 record): the image Main's pass
    // attaches as its depth.
    assert_eq!(alias.source_image, b.passes[3].depth.image);
    assert_ne!(alias.source_image, draw2.depth.image);
    assert_eq!(image(shadow.source_image).format, host_format::D32S8);

    // Each lighting draw samples the derived images through units 0 and 1.
    for pass in [draw1, draw2] {
        let draw = &pass.draws[0];
        let sampled: Vec<(u32, u32)> = draw
            .textures
            .iter()
            .map(|t| (t.1, b.views[t.3 as usize].0.image))
            .collect();
        assert_eq!(
            sampled,
            vec![(0, alias.target_image), (1, shadow.target_image)]
        );
    }

    // The shadow map is imported by its depth surface key, with its depth plane required.
    let import = imports
        .iter()
        .find(|i| i.image == shadow.source_image)
        .expect("the shadow map is imported");
    assert_eq!(import.surface, 1 + SHADOW_AT);
    assert_eq!(import.required_planes, PLANE_DEPTH);

    // The native validator accepts the ABI5 packet. (Its ABI3 form carries no steps, so the
    // derived images would be sampled unwritten: the host commits a packet with steps through
    // ABI5.)
    assert_eq!(validate_v5(b), Ok(()));
}

#[test]
fn lighting_declines_by_name() {
    // A swizzled descriptor over Main's depth plane is not derived.
    let mut swizzled = build_guest();
    let mut alias = lighting_alias();
    alias[1] &= !(0x20 << 8);
    swizzled.words(RENDERER + renderer::LIGHTING_SOURCE_BANK_ZERO, &alias);
    let (planned, _) = plan_with_lighting(&swizzled, &mut resolve);
    let decline = planned.unwrap_err();
    assert_eq!(decline.reason, MainDeclineReason::Producer);
    assert!(decline.detail.contains("swizzled"), "{}", decline.detail);

    // A host without an allocation for the shadow map: lighting's unit 1 has no image.
    let guest = build_guest();
    let mut no_shadow = |key: &SurfaceKey| {
        if key.offset == SHADOW_AT {
            Err(ResolveRefusal::Absent)
        } else {
            resolve(key)
        }
    };
    let (planned, _) = plan_with_lighting(&guest, &mut no_shadow);
    let decline = planned.unwrap_err();
    assert_eq!(decline.reason, MainDeclineReason::Producer);
    assert!(
        decline
            .detail
            .contains("unit 1: no image for the depth plane"),
        "{}",
        decline.detail
    );

    // A lighting program that is absent declines (`main-lighting.md`, "Edge cases").
    let mut absent = build_guest();
    let (_, lighting_fragment) = RETAIL_V212.registry.lighting;
    absent.u32(FP_TABLE + 16 * lighting_fragment + 4, 0);
    let (planned, _) = plan_with_lighting(&absent, &mut resolve);
    let decline = planned.unwrap_err();
    assert_eq!(decline.reason, MainDeclineReason::Producer);
    assert!(
        decline.detail.contains("ProgramAbsent"),
        "{}",
        decline.detail
    );
}

// --- Fog ---------------------------------------------------------------------------------------

/// The image as a Training capture of 2.12 showed it: bank zero disabled, so every selection of
/// role 0 or 1 is forced to role 2 (Main draws into the role-2 record of index 0), lighting reads
/// its unit-0 source at `+0x3140`, an alias of the downsample record's depth, which is Main's own
/// depth plane, and the stencil-mask, quincunx and downsample producers do nothing.
fn training(g: &mut Guest) {
    g.u8(RENDERER + renderer::STENCIL_BRANCH, 0);
    let main = table_position(2, 0) as u32;
    let mut record = surface_record(main);
    record[8] = 0;
    record[12] = 0;
    g.words(RENDERER + renderer::DOWNSAMPLE_RECORD, &record);
    g.words(
        RENDERER + renderer::LIGHTING_SOURCE_NO_BANK_ZERO,
        &descriptor(depth_offset(main), 0xA5, false, (W, H), 4 * W),
    );
}

/// The texture bindings of a pass's one draw: (unit, image).
fn sampled(b: &SceneBuilder, pass: usize) -> Vec<(u32, u32)> {
    b.passes[pass].draws[0]
        .textures
        .iter()
        .map(|t| (t.1, b.views[t.3 as usize].0.image))
        .collect()
}

#[test]
fn an_unmodified_training_window_runs_fog_and_validates_as_abi5() {
    // The whole window, every setup reference resolved, the flag enabled and bank zero disabled:
    // the stencil mask does nothing, lighting draws once, the item is prepared, and the finish
    // runs fog with its rows recovered from the group-13 bank; the group-15 events do nothing.
    let mut guest = build_guest();
    training(&mut guest);
    let map = local_map();
    let mut cache = TextureUploadCache::new(UploadLimits::default());
    let (built, (declines, uploaded)) = build(&guest, &inputs(&map), &mut cache);
    let packet = built.unwrap();
    assert!(declines.is_empty(), "{declines:?}");
    assert_eq!(uploaded, 3);
    let setup = packet.setup.unwrap().record().unwrap();
    assert!(setup.group_thirteen != 0 && setup.group_fifteen.iter().all(|r| *r != 0));
    let b = &packet.builder;

    // Passes: lighting's one draw, Main's pass with the item, then fog's one draw into Main's
    // own target.
    let kinds: Vec<bool> = b
        .passes
        .iter()
        .map(|p| p.draws[0].source_item & PRODUCER_IDENTITY != 0)
        .collect();
    assert_eq!(kinds, vec![true, false, true]);
    assert_eq!(packet.draws, 3);
    let (main, fog) = (&b.passes[1], &b.passes[2]);
    assert_eq!(fog.colour.image, main.colour.image);
    assert_eq!(fog.depth.image, main.depth.image);

    // Steps: the alias of Main's depth and the shadow map before lighting, then a snapshot of
    // Main's colour before fog.
    let steps: Vec<(u32, u32)> = b
        .depth_colour
        .iter()
        .map(|s| (s.before_pass, s.encoding))
        .collect();
    assert_eq!(
        steps,
        vec![
            (0, mag_render_abi::packet::DEPTH_COLOUR_PACKED_Z24S8),
            (0, mag_render_abi::packet::DEPTH_COLOUR_NORMALISED),
            (2, mag_render_abi::packet::COLOUR_SNAPSHOT),
        ]
    );
    let (alias, snapshot) = (b.depth_colour[0], b.depth_colour[2]);
    // The `+0x3140` alias names Main's own depth plane: one image.
    assert_eq!(alias.source_image, main.depth.image);
    assert_eq!(snapshot.source_image, main.colour.image);

    // Fog samples the snapshot through unit 0 and lighting's derived alias through unit 1.
    assert_eq!(
        sampled(b, 2),
        vec![(0, snapshot.target_image), (1, alias.target_image)]
    );
    assert_eq!(sampled(b, 0)[0], (0, alias.target_image));

    // Main's colour import requires its colour plane, which the snapshot reads.
    let import = packet
        .imports
        .iter()
        .find(|i| i.image == main.colour.image)
        .unwrap();
    assert_eq!(import.required_planes & 1, 1);
    assert_eq!(validate_v5(b), Ok(()));
}

#[test]
fn fog_with_bank_zero_enabled_draws_twice_and_validates() {
    // Bank zero enabled, the group-15 references cleared: fog's second draw targets the role-0
    // record of index 0, and samples Main's colour through an ordinary view.
    let guest = build_guest();
    let (planned, _) = plan_cleared(&guest, &mut resolve, Clear::GroupFifteen);
    let packet = planned.unwrap();
    let b = &packet.builder;
    let producers: Vec<usize> = (0..b.passes.len())
        .filter(|&p| b.passes[p].draws[0].source_item & PRODUCER_IDENTITY != 0)
        .collect();
    // The stencil mask, lighting's two draws, then fog's two after Main's pass.
    assert_eq!(producers, vec![0, 1, 2, 4, 5]);
    let main_colour = b.passes[3].colour.image;
    assert_eq!(b.passes[4].colour.image, main_colour);
    assert_ne!(b.passes[5].colour.image, main_colour);
    let snapshot = b.depth_colour.last().unwrap();
    assert_eq!(
        (
            snapshot.encoding,
            snapshot.before_pass,
            snapshot.source_image
        ),
        (mag_render_abi::packet::COLOUR_SNAPSHOT, 4, main_colour)
    );
    assert_eq!(sampled(b, 4)[0], (0, snapshot.target_image));
    assert_eq!(sampled(b, 5)[0], (0, main_colour));
    assert_eq!(validate_v5(b), Ok(()));
}

#[test]
fn fog_declines_by_name() {
    let mut base = build_guest();
    training(&mut base);
    let decline = |guest: &Guest| {
        let (planned, _) = plan_cleared(guest, &mut resolve, Clear::GroupFifteen);
        let decline = planned.unwrap_err();
        assert_eq!(decline.reason, MainDeclineReason::Producer, "{decline:?}");
        decline.detail
    };

    // A fog block other than the one the bank was computed from: row 5 differs.
    let mut other_block = base.clone_pages();
    let mut block = fog_block();
    block[12] = 3.0;
    other_block.floats(RENDERER + renderer::FOG_BLOCK, &block);
    let detail = decline(&other_block);
    assert!(detail.contains("group-13 bank: Row(5)"), "{detail}");

    // A depth-bounds range moved past its tolerance.
    let mut moved = base.clone_pages();
    let mut values = fog_values_of(prepared_rows(), fog_block());
    values.bounds[0] = (f32::from_bits(values.bounds[0]) + 2f32.powi(-20)).to_bits();
    moved.bytes(IO_GUEST + (GROUP13_BANK & 0xf_ffff), &fog_bank(&values));
    let detail = decline(&moved);
    assert!(detail.contains("group-13 bank: Bounds"), "{detail}");

    // A bank that does not load vertex row 1.
    let mut values = fog_values_of(prepared_rows(), fog_block());
    values.fragment_rows.truncate(7);
    let mut words = fog_bank(&values);
    words.drain(24..48);
    let mut short = base.clone_pages();
    short.bytes(IO_GUEST + (GROUP13_BANK & 0xf_ffff), &words);
    let detail = decline(&short);
    assert!(detail.contains("group-13 bank: VertexRow(1)"), "{detail}");

    // A host without an I/O mapping for the bank's page.
    let map = FixedAddressMap {
        local: Some((LOCAL, LOCAL_SIZE)),
        io_pages: Vec::new(),
    };
    let mut cache = TextureUploadCache::new(UploadLimits::default());
    let (built, _) = build(&base, &inputs(&map), &mut cache);
    let decline = built.unwrap_err();
    assert_eq!(decline.packet, Some(MainDeclineReason::Producer));
    assert!(
        decline.detail.contains("fog: group-13 bank: Source"),
        "{}",
        decline.detail
    );
}

// --- Group 15 ----------------------------------------------------------------------------------

#[test]
fn the_group_fifteen_producers_switch_the_current_surface_and_validate() {
    // The unmodified flag-enabled image with bank zero enabled, planned by `build_main_packet` to
    // see the carried state. After fog's two draws, the quincunx resolve reads Main's colour
    // (the role-1, index-0 record) and writes the role-2 record of index 1, which becomes the
    // current surface; the downsample then writes the downsample record's depth from the
    // derived alias lighting made, and makes `select(1, 2)` current again.
    let guest = build_guest();
    let (planned, imports) = plan_cleared(&guest, &mut resolve, Clear::Nothing);
    let packet = planned.unwrap();
    let b = &packet.builder;
    assert_eq!(b.passes.len(), 8);
    let (main, quincunx, downsample) = (&b.passes[3], &b.passes[6], &b.passes[7]);
    for pass in [quincunx, downsample] {
        assert_ne!(pass.draws[0].source_item & PRODUCER_IDENTITY, 0);
    }

    // The resolve: its own colour target, sampling Main's colour through unit 0.
    assert_ne!(quincunx.colour.image, main.colour.image);
    assert_eq!(sampled(b, 6), vec![(0, main.colour.image)]);
    let partner = table_position(2, 1) as u32;
    let current = packet.carried.current;
    assert_eq!(
        current.address,
        RENDERER + renderer::SURFACE_TABLE + 84 * partner
    );

    // The downsample: no colour, the downsample record's depth, the alias derived for lighting.
    assert_eq!(downsample.colour.image, u32::MAX);
    let alias = b.depth_colour[0];
    assert_eq!(sampled(b, 7), vec![(0, alias.target_image)]);
    let q = imports
        .iter()
        .find(|i| i.image == downsample.depth.image)
        .expect("the downsample record's depth is imported");
    assert_eq!(q.surface, 1 + DOWNSAMPLE_DEPTH);
    assert_eq!(validate_v5(b), Ok(()));

    // Without the downsample record's plane the downsample declines by name.
    let mut absent = |key: &SurfaceKey| {
        if key.offset == DOWNSAMPLE_DEPTH {
            Err(ResolveRefusal::Absent)
        } else {
            resolve(key)
        }
    };
    let (planned, _) = plan_cleared(&guest, &mut absent, Clear::Nothing);
    let decline = planned.unwrap_err();
    assert_eq!(decline.reason, MainDeclineReason::Producer);
    assert!(decline.detail.contains("downsample"), "{}", decline.detail);
}

// --- The C ABI ---------------------------------------------------------------------------------

// The adapter's texture counters are process-wide: the ABI tests take turns.
static TURN: Mutex<()> = Mutex::new(());

unsafe extern "C" fn read_guest(
    userdata: *mut c_void,
    address: u32,
    bytes: u32,
    out: *mut u8,
) -> i32 {
    // SAFETY: the tests pass a live `Guest` and the callee's buffer.
    let guest = unsafe { &*userdata.cast::<Guest>() };
    match guest.read(address, bytes) {
        Ok(copy) => {
            // SAFETY: `out` has `bytes` writable bytes.
            unsafe { core::ptr::copy_nonoverlapping(copy.as_ptr(), out, copy.len()) };
            0
        }
        Err(_) => -1,
    }
}

unsafe extern "C" fn resolve_surface(
    _: *mut c_void,
    key: *const SurfaceKey,
    out: *mut ResolvedSurface,
) -> i32 {
    // SAFETY: the window passes a key and a writable record.
    match resolve(unsafe { &*key }) {
        Ok(found) => {
            unsafe { out.write(found) };
            0
        }
        Err(_) => -3,
    }
}

fn stats() -> V212TextureStats {
    let mut stats = V212TextureStats::default();
    assert_eq!(
        unsafe { mag_render_adapter_v212_main_texture_stats(&mut stats) },
        1
    );
    stats
}

fn host_input(io: &[u32]) -> V212MainInput {
    V212MainInput {
        abi_version: V212_MAIN_ABI,
        struct_bytes: size_of::<V212MainInput>() as u32,
        user_block: USER,
        marker_base: MARKER,
        pass: PASS,
        flags: FLAG_SORT_COMPLETE,
        vm: IDENTITY.vm,
        invocation: IDENTITY.invocation,
        ppu_owner: IDENTITY.ppu_owner,
        pass_occurrence: IDENTITY.pass_occurrence,
        execution_update: IDENTITY.execution_update,
        publication: IDENTITY.publication,
        local_address: LOCAL,
        local_size: LOCAL_SIZE,
        io_pages: if io.is_empty() {
            std::ptr::null()
        } else {
            io.as_ptr()
        },
        io_page_count: io.len() as u32,
        ..V212MainInput::default()
    }
}

#[test]
fn the_c_abi_takes_the_address_map_and_counts_the_window() {
    exercise_abi(false);
}

#[cfg(feature = "v212-vulkan")]
#[test]
#[ignore = "requires spirv-val to check the actual Main commit payload"]
fn validate_main_spirv() {
    exercise_abi(true);
}

fn exercise_abi(_validate_binary: bool) {
    let _turn = TURN.lock().unwrap_or_else(|e| e.into_inner());
    mag_render_adapter_core::runtime::enable();
    let mut guest = build_guest();
    let userdata = (&mut guest as *mut Guest).cast::<c_void>();
    let values = boundary();
    let prepare = |input: &V212MainInput, out: &mut V212MainResult| unsafe {
        mag_render_adapter_v212_main_prepare_with_surfaces(
            input,
            Some(read_guest),
            userdata,
            Some(resolve_surface),
            std::ptr::null_mut(),
            out,
        )
    };

    // A version-3 input with local memory and two mapped I/O pages. The window reaches the
    // planner and its targets, reads its generation flag (enabled) and colour target, runs the
    // stencil mask and the lighting producer, prepares the item, and runs fog from the group-13
    // bank, the quincunx resolve and the downsample in the finish: the host gets a handle.
    let mut io = vec![IO_PAGE_UNMAPPED; 8];
    io[2] = 0x3020_0000;
    let mut input = host_input(&io);
    input.inherited = values.as_ptr();
    input.inherited_count = values.len() as u32;
    let before = stats();
    let mut out = V212MainResult::default();
    let status = prepare(&input, &mut out);
    assert_eq!(status, code::PREPARED, "{out:?}");
    assert_eq!((out.abi_version, out.cohort_items), (V212_MAIN_ABI, 1));
    assert_ne!(out.handle, 0);
    assert_eq!(mag_render_adapter_v212_main_release(out.handle), 1);
    let after = stats();
    assert_eq!(after.abi_version, 1);
    assert_eq!(after.struct_bytes as usize, size_of::<V212TextureStats>());
    assert_eq!(after.windows - before.windows, 1);
    assert_eq!(after.local_maps - before.local_maps, 1);
    assert_eq!(after.io_maps - before.io_maps, 1);
    assert_eq!(after.declines, before.declines);
    assert_eq!(mag_render_adapter_v212_main_reset_textures(), 3);

    // With the generation flag disabled in the guest, the same input prepares a packet: the host
    // gets a handle, and releasing it drops the packet.
    let mut disabled = build_guest_without_generation();
    let mut prepared = V212MainResult::default();
    let status = unsafe {
        mag_render_adapter_v212_main_prepare_with_surfaces(
            &input,
            Some(read_guest),
            (&mut disabled as *mut Guest).cast::<c_void>(),
            Some(resolve_surface),
            std::ptr::null_mut(),
            &mut prepared,
        )
    };
    assert_eq!(status, code::PREPARED, "{prepared:?}");
    assert_ne!(prepared.handle, 0);
    assert_eq!(prepared.cohort_items, 1);
    assert_eq!(mag_render_adapter_v212_main_release(prepared.handle), 1);
    assert_eq!(mag_render_adapter_v212_main_release(prepared.handle), 0);
    // Its three asset textures stay cached until the reset, which the next test relies on.
    assert_eq!(stats().uploaded - after.uploaded, 3);
    assert_eq!(mag_render_adapter_v212_main_reset_textures(), 3);

    // The Training image (flag enabled, bank zero disabled) prepares a whole packet: lighting,
    // the item, and fog from the group-13 bank on I/O page 2.
    let mut trained = build_guest();
    training(&mut trained);
    let mut prepared = V212MainResult::default();
    let status = unsafe {
        mag_render_adapter_v212_main_prepare_with_surfaces(
            &input,
            Some(read_guest),
            (&mut trained as *mut Guest).cast::<c_void>(),
            Some(resolve_surface),
            std::ptr::null_mut(),
            &mut prepared,
        )
    };
    assert_eq!(status, code::PREPARED, "{prepared:?}");
    assert_eq!(prepared.draws, 3);
    #[cfg(feature = "v212-vulkan")]
    {
        use mag_render_adapter_scene::v212_main_ffi::mag_render_adapter_v212_main_commit;
        unsafe extern "C" fn check(user: *mut c_void, desc: *const c_void) -> i32 {
            // SAFETY: the callback borrows a live descriptor. Check the version
            // before reading the extended table. Never unwind across the ABI.
            if unsafe { desc.cast::<u32>().read() } != 5 {
                return -1;
            }
            let desc = unsafe { &*desc.cast::<mag_render_abi::packet::DescV5>() };
            if let Err(code) = unsafe { mag_render_native::validate_scene_packet_v5(desc) } {
                return code;
            }
            let base = &desc.base.base.base.base;
            if base.program_count == 0 || desc.step_count == 0 {
                return -2;
            }
            for index in 0..base.program_count as usize {
                let shader = unsafe { &(*base.programs.add(index)).shader };
                let ptr = shader.source.cast::<u32>();
                if shader.language != 3
                    || !ptr.is_aligned()
                    || shader.source_length < 20
                    || unsafe { ptr.read() } != 0x0723_0203
                {
                    return -3;
                }
                // SAFETY: the ABI validator checked the extent. The caller supplies
                // an exclusive vector for this synchronous callback.
                let words =
                    unsafe { std::slice::from_raw_parts(ptr, shader.source_length as usize / 4) };
                let modules = unsafe { &mut *user.cast::<Vec<Vec<u8>>>() };
                modules.push(words.iter().flat_map(|word| word.to_le_bytes()).collect());
            }
            0
        }
        let mut modules = Vec::<Vec<u8>>::new();
        let mut result = -4;
        let committed = unsafe {
            mag_render_adapter_v212_main_commit(
                prepared.handle,
                Some(check),
                std::ptr::from_mut(&mut modules).cast(),
                &mut result,
            )
        };
        assert_eq!((committed, result), (code::PREPARED, 0));
        assert!(!modules.is_empty());
        if _validate_binary {
            use std::io::Write;
            use std::process::{Command, Stdio};
            for module in modules {
                let mut child = Command::new("spirv-val")
                    .args(["--target-env", "vulkan1.1", "-"])
                    .stdin(Stdio::piped())
                    .spawn()
                    .unwrap();
                child.stdin.take().unwrap().write_all(&module).unwrap();
                assert!(child.wait().unwrap().success());
            }
        }
        assert_eq!(mag_render_adapter_v212_main_release(prepared.handle), 0);
    }
    #[cfg(not(feature = "v212-vulkan"))]
    assert_eq!(mag_render_adapter_v212_main_release(prepared.handle), 1);
    assert_eq!(mag_render_adapter_v212_main_reset_textures(), 3);
    let after = stats();

    // A version-2 record (96 bytes) is still accepted, and has no map.
    let mut old = input;
    old.abi_version = V212_MAIN_ABI_V2;
    old.struct_bytes = V212_MAIN_INPUT_V2_BYTES;
    let status = prepare(&old, &mut out);
    assert_eq!(
        (status, out.abi_version),
        (D::Packet.code(), V212_MAIN_ABI_V2)
    );
    let later = stats();
    assert_eq!(later.windows - after.windows, 1);
    assert_eq!(later.local_maps - after.local_maps, 0);
    assert_eq!(later.io_maps - after.io_maps, 0);

    // Malformed maps and records are refused before any read.
    let pages = vec![IO_PAGE_UNMAPPED; 4097];
    let mut bad = Vec::new();
    let mut long = host_input(&pages);
    long.inherited = values.as_ptr();
    bad.push(long);
    let mut null_table = input;
    null_table.io_pages = std::ptr::null();
    bad.push(null_table);
    let mut no_count = input;
    no_count.io_page_count = 0;
    bad.push(no_count);
    let mut past_end = input;
    past_end.local_address = 0xf000_0000;
    past_end.local_size = 0x1000_0001;
    bad.push(past_end);
    let mut reserved = input;
    reserved.map_reserved = 1;
    bad.push(reserved);
    let mut short_v3 = input;
    short_v3.struct_bytes = V212_MAIN_INPUT_V2_BYTES;
    bad.push(short_v3);
    let mut long_v2 = old;
    long_v2.struct_bytes = size_of::<V212MainInput>() as u32;
    bad.push(long_v2);
    for record in &bad {
        assert_eq!(prepare(record, &mut out), code::INPUT, "{record:?}");
    }
    assert_eq!(stats().windows, later.windows);
}

#[test]
fn texture_declines_are_listed_by_name_and_the_reset_drops_the_cache() {
    let _turn = TURN.lock().unwrap_or_else(|e| e.into_inner());
    let mut text = [0 as core::ffi::c_char; 256];
    let length = unsafe {
        mag_render_adapter_v212_main_texture_declines(text.as_mut_ptr(), text.len() as u32)
    };
    let written = unsafe { core::ffi::CStr::from_ptr(text.as_ptr()) }
        .to_str()
        .unwrap()
        .to_owned();
    assert_eq!(written.len(), length as usize);
    assert!(
        written.is_empty()
            || written.split(',').all(|pair| pair
                .split_once(':')
                .is_some_and(|(_, n)| n.parse::<u64>().is_ok()))
    );
    // A short buffer still ends in a NUL, cut at a pair.
    let mut tiny = [1 as core::ffi::c_char; 1];
    unsafe { mag_render_adapter_v212_main_texture_declines(tiny.as_mut_ptr(), 1) };
    assert_eq!(tiny[0], 0);
    assert_eq!(
        unsafe { mag_render_adapter_v212_main_texture_declines(std::ptr::null_mut(), 0) },
        length
    );
    assert_eq!(
        unsafe { mag_render_adapter_v212_main_texture_stats(std::ptr::null_mut()) },
        0
    );
    // Nothing is cached while windows decline before their textures (a window that prepares
    // resets the cache before it lets go of its turn); the reset says so.
    assert_eq!(mag_render_adapter_v212_main_reset_textures(), 0);
    assert_eq!(stats().entries, 0);
}

// --- Full-size transport ---------------------------------------------------------------------

fn unpacked_training() -> SceneBuilder {
    let mut guest = build_guest();
    training(&mut guest);
    plan_cleared(&guest, &mut resolve, Clear::Nothing)
        .0
        .unwrap()
        .builder
}

#[test]
fn two_thousand_main_draws_fit_the_abi_without_losing_state_or_data() {
    use mag_render_adapter_scene::v212_packet_pack::pack;
    use mag_render_behavior_glue::abi::OwnedBuffer;

    let mut scene = unpacked_training();
    let template = scene.passes[1].draws[0].clone();
    let original = scene.pipelines[template.pipeline as usize].clone();
    // Reproduce the planner's append-per-partition output, including distinct
    // uniform data. Keep the original lighting, fog and depth-colour steps.
    for partition in 1..2000u64 {
        let mut draw = template.clone();
        draw.source_partition = partition;
        let mut pipeline = original.clone();
        let record = &mut pipeline.record;
        record.vertex = scene.add_program(scene.programs[record.vertex as usize].clone());
        record.fragment = scene.add_program(scene.programs[record.fragment as usize].clone());
        record.state.blend_constant[0] = if partition % 2 == 0 { 0.0 } else { -0.0 };
        draw.pipeline = scene.add_pipeline(pipeline);
        for id in [&mut draw.vertices.0, &mut draw.indices.0] {
            *id = scene.add_buffer(scene.buffers[*id as usize].clone());
        }
        for (_, _, id, _, _) in &mut draw.buffers {
            let OwnedBuffer::Bytes(mut bytes) = scene.buffers[*id as usize].clone() else {
                panic!()
            };
            bytes[..8].copy_from_slice(&partition.to_le_bytes());
            *id = scene.add_buffer(OwnedBuffer::Bytes(bytes));
        }
        scene.passes[1].draws.push(draw);
    }
    assert!(scene.programs.len() > 1024 && scene.buffers.len() > 4096);
    assert!(validate_v5(&scene).is_err());
    let packed = pack(scene).unwrap();
    assert!(packed.programs.len() <= 6);
    assert!(packed.pipelines.len() <= 5);
    assert_eq!(packed.depth_colour.len(), 3);
    assert_eq!(packed.passes[1].draws.len(), 2000);
    let [OwnedBuffer::Bytes(arena)] = packed.buffers.as_slice() else {
        panic!()
    };
    for (n, draw) in packed.passes[1].draws.iter().enumerate().skip(1) {
        assert_eq!(draw.source_item, template.source_item);
        assert_eq!(draw.source_partition, n as u64);
        let sign = packed.pipelines[draw.pipeline as usize]
            .record
            .state
            .blend_constant[0];
        assert_eq!(sign.to_bits(), ((n % 2) as u32) << 31);
        for &(_, _, id, offset, _) in &draw.buffers {
            assert_eq!((id, offset % 256), (0, 0));
            assert_eq!(&arena[offset as usize..][..8], &(n as u64).to_le_bytes());
        }
    }
    assert_eq!(validate_v5(&packed), Ok(()));
}

#[test]
fn packing_rejects_dangling_references_and_cross_buffer_reads() {
    use mag_render_adapter_scene::v212_packet_pack::{PackError, pack};
    let scene = unpacked_training();
    let mut bad = scene.clone();
    bad.pipelines[0].record.vertex = 999;
    assert_eq!(pack(bad).err(), Some(PackError::Program(999)));
    let mut bad = scene.clone();
    bad.passes[1].draws[0].pipeline = 999;
    assert_eq!(pack(bad).err(), Some(PackError::Pipeline(999)));
    let mut bad = scene.clone();
    bad.passes[1].draws[0].buffers[0].2 = 999;
    assert_eq!(pack(bad).err(), Some(PackError::Buffer(999)));
    let mut bad = scene.clone();
    let (_, _, id, offset, length) = &mut bad.passes[1].draws[0].buffers[0];
    *offset = 16;
    *length -= 16;
    let expected = PackError::Alignment(*id);
    assert_eq!(pack(bad).err(), Some(expected));
    let mut excess = scene.clone();
    for n in 0..1025u32 {
        let mut distinct = scene.programs[0].clone();
        distinct.source = n.to_le_bytes().to_vec();
        excess.add_program(distinct);
    }
    assert_eq!(pack(excess).err(), Some(PackError::Capacity("programs")));
    for offset in [4, u64::MAX] {
        let mut bad = scene.clone();
        let (id, _, length) = bad.passes[1].draws[0].indices;
        bad.passes[1].draws[0].indices = (id, offset, length);
        assert_eq!(pack(bad).err(), Some(PackError::Range(id)));
    }
}

#[test]
fn packing_preserves_generated_buffers_and_exact_program_interfaces() {
    use mag_render_adapter_scene::v212_packet_pack::pack;
    use mag_render_behavior_glue::abi::{OwnedBuffer, OwnedDispatch};

    let mut scene = unpacked_training();
    let mut compute = scene.programs[0].clone();
    compute.stage = 2;
    let first = scene.add_program(compute.clone());
    let same = scene.add_program(compute.clone());
    compute.buffers[0].minimum_bytes += 16;
    let distinct = scene.add_program(compute);
    let a = scene.add_buffer(OwnedBuffer::Produced(64));
    let input = scene.add_buffer(OwnedBuffer::Bytes(vec![42; 512]));
    let b = scene.add_buffer(OwnedBuffer::Produced(64));
    for (program, id, offset) in [(first, input, 256), (same, a, 0), (distinct, b, 0)] {
        scene.add_dispatch(OwnedDispatch {
            program,
            bindings: vec![(0, id, offset, 64)],
            groups: [1; 3],
        });
    }
    let packed = pack(scene).unwrap();
    let dispatches = &packed.dispatches;
    assert_eq!(dispatches[0].program, dispatches[1].program);
    assert_ne!(dispatches[1].program, dispatches[2].program);
    let (_, id, offset, _) = dispatches[0].bindings[0];
    let OwnedBuffer::Bytes(arena) = &packed.buffers[id as usize] else {
        panic!()
    };
    assert_eq!(offset % 256, 0);
    assert_eq!(&arena[offset as usize..], &[42; 256]);
    assert_ne!(dispatches[1].bindings[0].1, dispatches[2].bindings[0].1);
    for dispatch in &dispatches[1..] {
        let (_, id, offset, length) = dispatch.bindings[0];
        assert_eq!((offset, length), (0, 64));
        assert_eq!(packed.buffers[id as usize], OwnedBuffer::Produced(64));
    }
}

#[test]
fn packed_repeats_match_serial_descriptor_numbers_and_upload_bytes() {
    use mag_render_adapter_scene::v212_packet_pack::pack;
    use mag_render_behavior_glue::abi::OwnedBuffer;

    let mut scene = unpacked_training();
    let (view, dim) = scene.views[0];
    let mut sampler = scene.samplers[0];
    let mut seen = Vec::new();
    scene.views.clear();
    scene.samplers.clear();
    for (image, dimension, sign) in [
        (2, 2, 0.0),
        (2, 2, -0.0),
        (2, 4, 0.0),
        (3, 2, 0.0),
        (2, 2, 0.0),
    ] {
        let mut v = view;
        v.image = image;
        sampler.border[3] = sign;
        let vid = scene.add_view(v, dimension);
        let sid = scene.add_sampler(sampler);
        seen.push((vid, sid));
    }
    assert_eq!(seen, [(0, 0), (0, 1), (1, 0), (2, 0), (0, 0)]);
    assert_eq!(scene.samplers[1].border[3].to_bits(), (-0.0f32).to_bits());
    assert_eq!(scene.views[0].1, dim);

    let pair = scene.programs[..2].to_vec();
    scene.programs.clear();
    scene.pipelines.clear();
    scene.passes.clear();
    scene.buffers.clear();
    let mut serial = Vec::new();
    let mut bytes = Vec::new();
    for n in [0, 1, 0, 1, 2, 1, 0, 1, 2, 1] {
        let mut p = pair[n % 2].clone();
        if n == 2 {
            p.source.push(42);
        }
        if !serial.contains(&p) {
            serial.push(p.clone());
        }
        scene.add_program(p);
        let payload = vec![n as u8; n + 1];
        bytes.resize(bytes.len().next_multiple_of(4), 0);
        bytes.extend_from_slice(&payload);
        scene.add_buffer(OwnedBuffer::Bytes(payload));
    }
    let packed = pack(scene).unwrap();
    assert_eq!(packed.programs, serial);
    assert_eq!(packed.buffers, [OwnedBuffer::Bytes(bytes)]);
}
