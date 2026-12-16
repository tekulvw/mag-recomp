//! Where one retail build keeps the Main pass-record fields (`scene-plan.md`, "Pass-record
//! layouts").
//!
//! The specifications name each pass-record field by its retail v1.0 offset. Retail 2.12 keeps
//! the same fields in a larger record with some of them moved, so every reader of the pass record
//! takes one of these tables. Only the locations differ between builds, never what is read or how
//! it is checked.

/// The byte offsets of the pass-record fields the Main planner and its readers use.
///
/// Multi-word fields give their first word; the length is the specification's.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct PassLayout {
    /// The build, for declines and logs.
    pub target: &'static str,
    /// Bytes of one pass record.
    pub bytes: u32,
    /// Sixteen words: the pass matrix `X` of fragment built-in kind 4 (`fragment-builtins.md`).
    pub pass_matrix: u32,
    /// The depth anchor `a` (`material-values.md`).
    pub depth_anchor: u32,
    /// Sixteen words: the world-to-view matrix `W` (`material-values.md`).
    pub view: u32,
    /// The binding lane-3 word (`material-values.md`).
    pub binding_lane3: u32,
    /// The alpha modulation `μ` (`fragment-builtins.md`).
    pub alpha_modulation: u32,
    /// The render mode, `i32` (`material-sources.md`, `scene-plan.md`).
    pub render_mode: u32,
    /// The transform base and the item-record base.
    pub transforms: u32,
    pub items: u32,
    /// The address of unit 11's full texture descriptor (`main-group-twelve.md`).
    pub unit11_full: u32,
    /// The stencil-use word: in use when its top byte is nonzero (`main-group-transitions.md`).
    pub stencil_use: u32,
    /// Six words: three distance words, then three denominators (`material-values.md`).
    pub distance_words: u32,
    /// The parameter-column table base (`material-values.md`).
    pub parameter_column: u32,
    /// The pass control word (`scene-plan.md`).
    pub control: u32,
    /// The override mode and the technique override mask (`material-sources.md`).
    pub override_mode: u32,
    pub override_mask: u32,
    /// The camera, `u16`.
    pub camera: u32,
    /// Eight words: the two water-constant rows (`main-group-transitions.md`).
    pub water_rows: u32,
    /// The addresses of unit 12's and unit 13's compact descriptors (`main-group-twelve.md`).
    pub unit12_compact: u32,
    pub unit13_compact: u32,
    /// The depth scale `k` (`material-values.md`).
    pub depth_scale: u32,
    /// The animation time `t` (`fragment-builtins.md`).
    pub time: u32,
    /// The word that holds the record's own address (`material-sources.md`).
    pub self_reference: u32,
    /// Shader packer (sRGB output) use: nonzero (`main-group-transitions.md`).
    pub shader_packer: u32,
    /// The worker count of the deformation admissions.
    pub workers: u32,
    /// The geometry mode of the deformation admissions.
    pub geometry_mode: u32,
    /// The address of the view environment record (`group-zero-deformation.md`).
    pub environment: u32,
    /// Five words: the wind values `ω0`, `ω1`, `ω2`, `ω3`, `θ` (`group-zero-deformation.md`).
    pub wind: u32,
    /// The asset-bank base, also the geometry resource base `G` (`material-sources.md`).
    pub asset_bank: u32,
}

impl PassLayout {
    /// Every field's `(name, offset, bytes)`, in declaration order.
    pub fn fields(&self) -> [(&'static str, u32, u32); 29] {
        [
            ("pass_matrix", self.pass_matrix, 64),
            ("depth_anchor", self.depth_anchor, 4),
            ("view", self.view, 64),
            ("binding_lane3", self.binding_lane3, 4),
            ("alpha_modulation", self.alpha_modulation, 4),
            ("render_mode", self.render_mode, 4),
            ("transforms", self.transforms, 4),
            ("items", self.items, 4),
            ("unit11_full", self.unit11_full, 4),
            ("stencil_use", self.stencil_use, 4),
            ("distance_words", self.distance_words, 24),
            ("parameter_column", self.parameter_column, 4),
            ("control", self.control, 4),
            ("override_mode", self.override_mode, 4),
            ("override_mask", self.override_mask, 4),
            ("camera", self.camera, 2),
            ("water_rows", self.water_rows, 32),
            ("unit12_compact", self.unit12_compact, 4),
            ("unit13_compact", self.unit13_compact, 4),
            ("depth_scale", self.depth_scale, 4),
            ("time", self.time, 4),
            ("self_reference", self.self_reference, 4),
            ("shader_packer", self.shader_packer, 4),
            ("workers", self.workers, 4),
            ("geometry_mode", self.geometry_mode, 4),
            ("environment", self.environment, 4),
            ("wind", self.wind, 20),
            ("asset_bank", self.asset_bank, 4),
            ("record", 0, self.bytes),
        ]
    }

    /// The bytes from the record's start through the end of the last field the planner reads:
    /// the shortest prefix of the record that holds every field.
    pub fn read_bytes(&self) -> u32 {
        self.fields()
            .iter()
            .filter(|(name, ..)| *name != "record")
            .map(|&(_, at, length)| at + length)
            .max()
            .unwrap_or(0)
    }
}

/// Retail v1.0: a 688-byte record, at the offsets the specifications name.
pub const RETAIL_V1: PassLayout = PassLayout {
    target: "retail v1.0",
    bytes: 0x2b0,
    pass_matrix: 0x00,
    depth_anchor: 0x68,
    view: 0x80,
    binding_lane3: 0xd0,
    alpha_modulation: 0xd8,
    render_mode: 0xdc,
    transforms: 0xe0,
    items: 0xe4,
    unit11_full: 0x110,
    stencil_use: 0x114,
    distance_words: 0x118,
    parameter_column: 0x140,
    control: 0x144,
    override_mode: 0x190,
    override_mask: 0x194,
    camera: 0x19a,
    water_rows: 0x19c,
    unit12_compact: 0x1bc,
    unit13_compact: 0x1c0,
    depth_scale: 0x1dc,
    time: 0x1e0,
    self_reference: 0x1fc,
    shader_packer: 0x220,
    workers: 0x22c,
    geometry_mode: 0x230,
    environment: 0x238,
    wind: 0x260,
    asset_bank: 0x284,
};

/// Retail 2.12: a 752-byte record. One word was added at `+0x104`, moving the fields from there
/// through the pass control by four bytes. The setup-reference table at
/// `+0x208` (`material-setup.md`, "Retail 2.12") takes the place of the block that holds the
/// shader packer, the worker count and the geometry mode, which moves to `+0x258` in another
/// order, and the fields after that block move by `0x40` (`docs/render-frontend/retail-v2.12.md`,
/// "The pass record").
pub const RETAIL_V212: PassLayout = PassLayout {
    target: "retail 2.12",
    bytes: 0x2f0,
    unit11_full: 0x114,
    stencil_use: 0x118,
    distance_words: 0x11c,
    parameter_column: 0x144,
    control: 0x148,
    shader_packer: 0x258,
    workers: 0x260,
    geometry_mode: 0x268,
    environment: 0x278,
    wind: 0x2a0,
    asset_bank: 0x2c4,
    ..RETAIL_V1
};

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn retail_v1_offsets_are_the_specifications() {
        let l = RETAIL_V1;
        assert_eq!(l.bytes, 0x2b0);
        assert_eq!(
            l.fields()[..28]
                .iter()
                .map(|&(_, at, _)| at)
                .collect::<Vec<_>>(),
            [
                0x00, 0x68, 0x80, 0xd0, 0xd8, 0xdc, 0xe0, 0xe4, 0x110, 0x114, 0x118, 0x140, 0x144,
                0x190, 0x194, 0x19a, 0x19c, 0x1bc, 0x1c0, 0x1dc, 0x1e0, 0x1fc, 0x220, 0x22c, 0x230,
                0x238, 0x260, 0x284,
            ]
        );
        assert_eq!(l.read_bytes(), 0x288);
    }

    #[test]
    fn retail_v212_offsets() {
        let l = RETAIL_V212;
        assert_eq!(l.bytes, 0x2f0);
        assert_eq!(
            l.fields()[..28]
                .iter()
                .map(|&(_, at, _)| at)
                .collect::<Vec<_>>(),
            [
                0x00, 0x68, 0x80, 0xd0, 0xd8, 0xdc, 0xe0, 0xe4, 0x114, 0x118, 0x11c, 0x144, 0x148,
                0x190, 0x194, 0x19a, 0x19c, 0x1bc, 0x1c0, 0x1dc, 0x1e0, 0x1fc, 0x258, 0x260, 0x268,
                0x278, 0x2a0, 0x2c4,
            ]
        );
        assert_eq!(l.read_bytes(), 0x2c8);
    }

    #[test]
    fn fields_fit_and_do_not_overlap() {
        for l in [RETAIL_V1, RETAIL_V212] {
            let mut spans: Vec<(u32, u32, &str)> = l.fields()[..28]
                .iter()
                .map(|&(name, at, length)| (at, at + length, name))
                .collect();
            spans.sort();
            for pair in spans.windows(2) {
                assert!(pair[0].1 <= pair[1].0, "{}: {pair:?}", l.target);
            }
            assert!(l.read_bytes() <= l.bytes, "{}", l.target);
            for (name, at, _) in l.fields() {
                assert_eq!(at % if name == "camera" { 2 } else { 4 }, 0, "{name}");
            }
        }
    }

    #[test]
    fn retail_v212_fields_avoid_the_setup_reference_table() {
        let table = crate::setup::v212::PASS_REFERENCES;
        let end = table + 4 * crate::setup::v212::REFERENCES as u32;
        for (name, at, length) in &RETAIL_V212.fields()[..28] {
            assert!(at + length <= table || *at >= end, "{name}");
        }
    }
}
