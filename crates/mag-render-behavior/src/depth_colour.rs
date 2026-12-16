//! Depth planes read as colour (`depth-as-colour.md`).
//!
//! The reference values of the two derivations a packet's depth-colour step produces: the packed
//! Z24S8 texel an A8R8G8B8 descriptor reads over a depth plane, and the normalised depth a
//! DEPTH24_D8 descriptor reads. The GPU step must give exactly these texels (packed) or the
//! stored value (normalised); the native fixtures compare against these functions.

/// The largest 24-bit depth, `2^24 − 1`.
pub const Z24_MAX: u32 = (1 << 24) - 1;
/// The largest 16-bit depth, `2^16 − 1`.
pub const Z16_MAX: u32 = (1 << 16) - 1;

/// What a derived image holds (`depth-as-colour.md`, "The packet step").
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Encoding {
    /// A8R8G8B8 over Z24S8, stored as an RGBA8 image (packet format 1).
    PackedZ24S8,
    /// DEPTH24_D8, stored as an R32F image (packet format 13).
    NormalisedDepth,
}

impl Encoding {
    /// The packet ABI code of the encoding.
    pub const fn code(self) -> u32 {
        match self {
            Self::PackedZ24S8 => 1,
            Self::NormalisedDepth => 2,
        }
    }
    /// The packet image format of the derived image.
    pub const fn packet_format(self) -> u32 {
        match self {
            Self::PackedZ24S8 => 1,
            Self::NormalisedDepth => 13,
        }
    }
}

/// `round_half_up(clamp(d, 0, 1) · max)` for the float with bits `bits`, evaluated exactly; NaN,
/// negative values and negative zero give 0.
fn quantise(bits: u32, max: u32) -> u32 {
    if bits & 0x8000_0000 != 0 || bits > 0x7f80_0000 {
        return 0;
    }
    if bits >= 0x3f80_0000 {
        return max;
    }
    let exponent = bits >> 23;
    let fraction = bits & 0x7f_ffff;
    // d = significand · 2^−shift, with shift ≥ 24 for every d below one.
    let (significand, shift) = if exponent == 0 {
        (fraction, 149)
    } else {
        (fraction | 0x80_0000, 150 - exponent)
    };
    // The product is below 2^48, so from shift 49 on the half step alone exceeds it.
    if shift > 48 {
        return 0;
    }
    let numerator = u64::from(significand) * u64::from(max) + (1u64 << (shift - 1));
    (numerator >> shift) as u32
}

/// `Z24(d)` for a host depth value given by its bits.
pub fn z24(bits: u32) -> u32 {
    quantise(bits, Z24_MAX)
}

/// `Z16(d)` for a host depth value given by its bits.
pub fn z16(bits: u32) -> u32 {
    quantise(bits, Z16_MAX)
}

/// The four bytes of a Z24S8 guest word in memory order.
pub fn z24s8_bytes(z: u32, stencil: u8) -> [u8; 4] {
    ((z << 8) | u32::from(stencil)).to_be_bytes()
}

/// The A8R8G8B8 input lanes `(alpha, red, green, blue)` of a texel whose memory bytes are `bytes`.
pub fn a8r8g8b8_lanes(bytes: [u8; 4]) -> [u8; 4] {
    bytes
}

/// The derived RGBA8 texel (red, green, blue, alpha) of the packed encoding: the A8R8G8B8 lanes
/// of the depth word, with a zero stencil.
pub fn packed_texel(bits: u32) -> [u8; 4] {
    let [alpha, red, green, blue] = a8r8g8b8_lanes(z24s8_bytes(z24(bits), 0));
    [red, green, blue, alpha]
}

/// The derived R32F value of the normalised encoding: `clamp(d, 0, 1)`, NaN to 0.
pub fn normalised(bits: u32) -> f32 {
    let d = f32::from_bits(bits);
    if d.is_nan() || d <= 0.0 {
        0.0
    } else {
        d.min(1.0)
    }
}

/// The window depth a program reconstructs from packed lanes:
/// `(alpha · 65536 + red · 256 + green) / (2^24 − 1)`.
pub fn reconstructed(texel: [u8; 4]) -> f64 {
    let [red, green, _, alpha] = texel.map(f64::from);
    (alpha * 65536.0 + red * 256.0 + green) / f64::from(Z24_MAX)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// `depth-as-colour.md`, "Synthetic test vectors".
    const Z24_VECTORS: [(u32, u32); 16] = [
        (0x0000_0000, 0x00_0000),
        (0x3f80_0000, 0xff_ffff),
        (0x3f00_0000, 0x80_0000),
        (0x3e80_0000, 0x40_0000),
        (0x3f7f_ffff, 0xff_fffe),
        (0x3f7f_fffe, 0xff_fffd),
        (0x3f2a_aaab, 0xaa_aaaa),
        (0x3c23_d70a, 0x02_8f5c),
        (0x3380_0000, 0x00_0001),
        (0x3300_0000, 0x00_0000),
        (0x0000_0001, 0x00_0000),
        (0xbf80_0000, 0x00_0000),
        (0x8000_0000, 0x00_0000),
        (0x7fc0_0000, 0x00_0000),
        (0x7f80_0000, 0xff_ffff),
        (0x4000_0000, 0xff_ffff),
    ];

    #[test]
    fn z24_vectors() {
        for (bits, expected) in Z24_VECTORS {
            assert_eq!(z24(bits), expected, "{bits:08x}");
        }
    }

    #[test]
    fn z24_matches_a_double_evaluation_over_many_values() {
        // Doubles hold d · (2^24 − 1) exactly for every float below one, so this is an
        // independent exact reference.
        let mut bits = 0x3300_0000u32;
        while bits < 0x3f80_0000 {
            let d = f64::from(f32::from_bits(bits));
            let expected = (d * f64::from(Z24_MAX) + 0.5).floor() as u32;
            assert_eq!(z24(bits), expected, "{bits:08x}");
            bits += 0x1357;
        }
    }

    #[test]
    fn a_d24_host_value_returns_its_integer() {
        for k in [
            0u32,
            1,
            2,
            0x7f_ffff,
            0x80_0000,
            0xab_cdef,
            Z24_MAX - 1,
            Z24_MAX,
        ] {
            let d = (f64::from(k) / f64::from(Z24_MAX)) as f32;
            assert_eq!(z24(d.to_bits()), k, "{k:06x}");
        }
    }

    #[test]
    fn z16_rounds_half_up() {
        assert_eq!(z16(0x3f00_0000), 0x8000);
        assert_eq!(z16(0x3f80_0000), 0xffff);
        assert_eq!(z16(0x7fc0_0000), 0);
    }

    #[test]
    fn packed_texel_vectors() {
        assert_eq!(packed_texel(0x3e80_0000), [0x00, 0x00, 0x00, 0x40]);
        assert_eq!(packed_texel(0x3f2a_aaab), [0xaa, 0xaa, 0x00, 0xaa]);
        assert_eq!(packed_texel(0x3c23_d70a), [0x8f, 0x5c, 0x00, 0x02]);
        assert_eq!(packed_texel(0x3f80_0000), [0xff, 0xff, 0x00, 0xff]);
        let depth = reconstructed(packed_texel(0x3c23_d70a));
        assert!((depth - 0.01).abs() < 1e-7, "{depth}");
    }

    #[test]
    fn guest_word_lanes() {
        assert_eq!(z24s8_bytes(0x12_3456, 0x78), [0x12, 0x34, 0x56, 0x78]);
        assert_eq!(
            a8r8g8b8_lanes(z24s8_bytes(0x12_3456, 0x78)),
            [0x12, 0x34, 0x56, 0x78]
        );
    }

    #[test]
    fn normalised_vectors() {
        assert_eq!(normalised(0x3e80_0000), 0.25);
        assert_eq!(normalised(0x8000_0000).to_bits(), 0);
        assert_eq!(normalised(0x7fc0_0000), 0.0);
        assert_eq!(normalised(0x4000_0000), 1.0);
        assert_eq!(normalised(0xbf80_0000), 0.0);
    }

    #[test]
    fn encodings_name_their_packet_formats() {
        assert_eq!(Encoding::PackedZ24S8.code(), 1);
        assert_eq!(Encoding::PackedZ24S8.packet_format(), 1);
        assert_eq!(Encoding::NormalisedDepth.code(), 2);
        assert_eq!(Encoding::NormalisedDepth.packet_format(), 13);
    }
}
