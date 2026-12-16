//! Guest texture upload (`texture-upload.md`): the storage layout one compact texture descriptor
//! names in guest memory, and the conversion of its texels into an owned packet image.
//!
//! [`plan_upload`] admits a descriptor and lays out its source span without reading memory;
//! [`read_upload_source`] copies the span through the GCM address map; [`decode_upload`] turns
//! the copied bytes into one subresource per (layer, level). [`decode_texture`] runs all three.
//! Every refusal is a named [`UploadDecline`]; nothing is clamped, guessed or defaulted.

use crate::guest::{GuestMemory, SourceError};
use crate::rsx_location::read_rsx_location;
use crate::scene_plan::ImageFormat;
use crate::surfaces::Location;

/// The largest level-0 side the RSX samples.
pub const MAX_SIDE: u32 = 4096;
/// The alignment of each cube face's start.
pub const FACE_ALIGNMENT: u64 = 128;

/// Why a descriptor has no uploaded image (`texture-upload.md`, "Admission").
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum UploadDecline {
    /// The location bits are neither local (1) nor main (2) memory.
    Location(u32),
    /// The image stores border texels (bit 3 of the format word clear).
    BorderTexels,
    /// The dimension is not 2.
    Dimension(u32),
    /// A 3-D depth (slice count) other than 0 or 1.
    Slices(u32),
    /// A depth format (`0x90..=0x93`).
    DepthFormat(u32),
    /// A format without a conversion here (the base format).
    Format(u32),
    /// A side of zero or above [`MAX_SIDE`].
    Extent { width: u32, height: u32 },
    /// A cube whose sides differ.
    CubeNotSquare { width: u32, height: u32 },
    /// A level count of zero or above the chain down to 1×1.
    Levels { levels: u32, limit: u32 },
    /// A swizzled image whose sides are not both powers of two.
    SwizzledNonPowerOfTwo { width: u32, height: u32 },
    /// A linear uncompressed image with more than one level.
    LinearMipChain(u32),
    /// A pitch that cannot describe the rows: below one packed row for a linear image, or other
    /// than 0 or one packed block row for a compressed one.
    Pitch { pitch: u32, row: u64 },
    /// The offset is not below 2^31 or the span passes the end of its location.
    SourceRange { offset: u32, bytes: u64 },
    /// The source span or the decoded size is above the limit.
    Budget { bytes: u64, limit: u64 },
    /// The span could not be read completely.
    Unreadable(SourceError),
    /// The copied source is not the planned span's length.
    SourceLength { expected: u64, actual: u64 },
    /// Memory for the decoded image could not be reserved.
    Allocation,
}

/// How a level's texels are stored.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Storage {
    /// Rows of 4×4 blocks of `block_bytes`.
    Blocks { block_bytes: u32 },
    /// Morton-ordered texels of `texel_bytes`.
    Swizzled { texel_bytes: u32 },
    /// Rows `pitch` bytes apart, texels of `texel_bytes`.
    Linear { texel_bytes: u32, pitch: u32 },
}

/// One level of face 0.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct UploadLevel {
    pub width: u32,
    pub height: u32,
    /// Byte offset of the level from the start of its face.
    pub offset: u64,
    /// Source bytes of the level.
    pub bytes: u64,
    /// Bytes of one packed output row (a block row for a compressed format).
    pub row_bytes: u64,
    /// Output rows (block rows for a compressed format).
    pub rows: u64,
}

/// An admitted descriptor's layout.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct UploadLayout {
    pub location: Location,
    pub offset: u32,
    /// `format & 0x9f`.
    pub base_format: u32,
    pub format: ImageFormat,
    pub storage: Storage,
    pub cube: bool,
    pub width: u32,
    pub height: u32,
    pub levels: Vec<UploadLevel>,
    /// Bytes from one face's start to the next (0 for a single face).
    pub face_stride: u64,
    /// Bytes of the whole source span.
    pub source_bytes: u64,
    /// Bytes of every decoded subresource together.
    pub decoded_bytes: u64,
}

impl UploadLayout {
    /// 6 for a cube, else 1.
    pub fn layers(&self) -> u32 {
        if self.cube { 6 } else { 1 }
    }

    /// The RSX location word of the span: bit 31 main memory, bits 0..30 the offset.
    pub fn location_word(&self) -> u32 {
        match self.location {
            Location::Local => self.offset,
            Location::Main => self.offset | 0x8000_0000,
        }
    }
}

/// One decoded (layer, level).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct DecodedSubresource {
    pub layer: u32,
    pub mip: u32,
    pub width: u32,
    pub height: u32,
    /// Bytes of one packed row (a block row for a compressed format).
    pub row_bytes: u32,
    pub bytes: Vec<u8>,
}

/// An owned decoded image.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct DecodedTexture {
    pub format: ImageFormat,
    pub cube: bool,
    pub width: u32,
    pub height: u32,
    pub mip_count: u32,
    pub layers: u32,
    /// Layer-major, level-minor.
    pub subresources: Vec<DecodedSubresource>,
}

/// A conversion of the format table.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Convert {
    /// The block bytes as stored.
    Blocks(u32),
    /// The texel bytes as stored.
    Copy(u32),
    /// Big-endian components of this width, written little-endian in order: (count, width).
    Swap(u32, u32),
    /// Four bytes A, R, G, B to R, G, B, A; `true` forces alpha to 255.
    Argb8(bool),
    /// A packed 16-bit texel to RGBA8.
    Packed(Packed),
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Packed {
    A1R5G5B5,
    A4R4G4B4,
    R5G6B5,
    R5G5B5A1,
    D1R5G5B5,
}

/// The format table: packet format and conversion of a base format.
fn conversion(base: u32) -> Option<(ImageFormat, Convert)> {
    use Convert::*;
    use ImageFormat as F;
    Some(match base {
        0x81 => (F::R8, Copy(1)),
        0x82 => (F::Rgba8, Packed(self::Packed::A1R5G5B5)),
        0x83 => (F::Rgba8, Packed(self::Packed::A4R4G4B4)),
        0x84 => (F::Rgba8, Packed(self::Packed::R5G6B5)),
        0x85 => (F::Rgba8, Argb8(false)),
        0x86 => (F::Bc1, Blocks(8)),
        0x87 => (F::Bc2, Blocks(16)),
        0x88 => (F::Bc3, Blocks(16)),
        0x8b => (F::Rg8, Copy(2)),
        0x94 => (F::R16, Swap(1, 2)),
        0x95 => (F::Rg16, Swap(2, 2)),
        0x97 => (F::Rgba8, Packed(self::Packed::R5G5B5A1)),
        0x9a => (F::Rgba16f, Swap(4, 2)),
        0x9b => (F::Rgba32f, Swap(4, 4)),
        0x9c => (F::R32f, Swap(1, 4)),
        0x9d => (F::Rgba8, Packed(self::Packed::D1R5G5B5)),
        0x9e => (F::Rgba8, Argb8(true)),
        0x9f => (F::Rg16f, Swap(2, 2)),
        _ => return None,
    })
}

impl Convert {
    /// Source bytes of one texel (0 for blocks).
    fn source_bytes(self) -> u32 {
        match self {
            Self::Blocks(_) => 0,
            Self::Copy(n) => n,
            Self::Swap(count, width) => count * width,
            Self::Argb8(_) => 4,
            Self::Packed(_) => 2,
        }
    }

    /// Output bytes of one texel (0 for blocks).
    fn output_bytes(self) -> u32 {
        match self {
            Self::Argb8(_) | Self::Packed(_) => 4,
            other => other.source_bytes(),
        }
    }
}

/// Widens an `n`-bit field to 8 bits by bit replication.
pub fn widen(field: u32, bits: u32) -> u8 {
    debug_assert!((1..=8).contains(&bits));
    let field = field & ((1 << bits) - 1);
    let mut out = 0u32;
    let mut filled = 0;
    while filled < 8 {
        out = (out << bits) | field;
        filled += bits;
    }
    (out >> (filled - 8)) as u8
}

fn packed_texel(kind: Packed, v: u32) -> [u8; 4] {
    match kind {
        Packed::A1R5G5B5 | Packed::D1R5G5B5 => [
            widen(v >> 10, 5),
            widen(v >> 5, 5),
            widen(v, 5),
            if kind == Packed::D1R5G5B5 || v & 0x8000 != 0 {
                255
            } else {
                0
            },
        ],
        Packed::A4R4G4B4 => [
            widen(v >> 8, 4),
            widen(v >> 4, 4),
            widen(v, 4),
            widen(v >> 12, 4),
        ],
        Packed::R5G6B5 => [widen(v >> 11, 5), widen(v >> 5, 6), widen(v, 5), 255],
        Packed::R5G5B5A1 => [
            widen(v >> 11, 5),
            widen(v >> 6, 5),
            widen(v >> 1, 5),
            if v & 1 != 0 { 255 } else { 0 },
        ],
    }
}

/// Converts one stored texel `src` into `dst`.
fn convert_texel(convert: Convert, src: &[u8], dst: &mut [u8]) {
    match convert {
        Convert::Blocks(_) | Convert::Copy(_) => dst.copy_from_slice(src),
        Convert::Swap(_, width) => {
            for (d, s) in dst
                .chunks_exact_mut(width as usize)
                .zip(src.chunks_exact(width as usize))
            {
                for (to, from) in d.iter_mut().zip(s.iter().rev()) {
                    *to = *from;
                }
            }
        }
        Convert::Argb8(opaque) => {
            dst.copy_from_slice(&[src[1], src[2], src[3], if opaque { 255 } else { src[0] }])
        }
        Convert::Packed(kind) => {
            let v = u32::from(u16::from_be_bytes([src[0], src[1]]));
            dst.copy_from_slice(&packed_texel(kind, v));
        }
    }
}

/// The Morton index of texel `(x, y)` in a `2^log2_width × 2^log2_height` level: bits of `x` and
/// `y` alternate from the least significant end, `x` first, while both have bits left; the
/// longer axis's remaining bits follow.
pub fn swizzled_index(x: u32, y: u32, log2_width: u32, log2_height: u32) -> u64 {
    let (mut x, mut y) = (u64::from(x), u64::from(y));
    let (mut xb, mut yb) = (log2_width, log2_height);
    let mut index = 0u64;
    let mut bit = 0;
    while xb > 0 || yb > 0 {
        if xb > 0 {
            index |= (x & 1) << bit;
            x >>= 1;
            xb -= 1;
            bit += 1;
        }
        if yb > 0 {
            index |= (y & 1) << bit;
            y >>= 1;
            yb -= 1;
            bit += 1;
        }
    }
    index
}

/// Stores a row-major `width × height` image of `texel_bytes` texels in Morton order (the
/// inverse of the swizzled read). Both sides must be powers of two.
pub fn swizzle(linear: &[u8], width: u32, height: u32, texel_bytes: usize) -> Option<Vec<u8>> {
    if !width.is_power_of_two()
        || !height.is_power_of_two()
        || linear.len() != width as usize * height as usize * texel_bytes
    {
        return None;
    }
    let (a, b) = (width.trailing_zeros(), height.trailing_zeros());
    let mut out = vec![0u8; linear.len()];
    for y in 0..height {
        for x in 0..width {
            let from = (y as usize * width as usize + x as usize) * texel_bytes;
            let to = swizzled_index(x, y, a, b) as usize * texel_bytes;
            out[to..to + texel_bytes].copy_from_slice(&linear[from..from + texel_bytes]);
        }
    }
    Some(out)
}

/// Admits `descriptor` and lays out its source span (`texture-upload.md`, "Admission" and
/// "Layout"). `limit` bounds the source span and the decoded size.
pub fn plan_upload(descriptor: &[u32; 8], limit: u64) -> Result<UploadLayout, UploadDecline> {
    let [offset, word, _, _, _, _, rect, control3] = *descriptor;
    let location = match word & 3 {
        1 => Location::Local,
        2 => Location::Main,
        other => return Err(UploadDecline::Location(other)),
    };
    if word & 8 == 0 {
        return Err(UploadDecline::BorderTexels);
    }
    let dimension = (word >> 4) & 0xf;
    if dimension != 2 {
        return Err(UploadDecline::Dimension(dimension));
    }
    let slices = control3 >> 20;
    if slices > 1 {
        return Err(UploadDecline::Slices(slices));
    }
    let format = (word >> 8) & 0xff;
    let base = format & 0x9f;
    if (0x90..=0x93).contains(&base) {
        return Err(UploadDecline::DepthFormat(base));
    }
    let (image_format, convert) = conversion(base).ok_or(UploadDecline::Format(base))?;
    let (width, height) = (rect >> 16, rect & 0xffff);
    if !(1..=MAX_SIDE).contains(&width) || !(1..=MAX_SIDE).contains(&height) {
        return Err(UploadDecline::Extent { width, height });
    }
    let cube = word & 4 != 0;
    if cube && width != height {
        return Err(UploadDecline::CubeNotSquare { width, height });
    }
    let levels = word >> 16;
    let limit_levels = 32 - width.max(height).leading_zeros();
    if levels == 0 || levels > limit_levels {
        return Err(UploadDecline::Levels {
            levels,
            limit: limit_levels,
        });
    }
    let linear = format & 0x20 != 0;
    let pitch = control3 & 0xf_ffff;
    let storage = match convert {
        Convert::Blocks(block_bytes) => {
            let row = u64::from(width.div_ceil(4)) * u64::from(block_bytes);
            if linear && pitch != 0 && u64::from(pitch) != row {
                return Err(UploadDecline::Pitch { pitch, row });
            }
            Storage::Blocks { block_bytes }
        }
        _ if !linear => {
            if !width.is_power_of_two() || !height.is_power_of_two() {
                return Err(UploadDecline::SwizzledNonPowerOfTwo { width, height });
            }
            Storage::Swizzled {
                texel_bytes: convert.source_bytes(),
            }
        }
        _ => {
            if levels > 1 {
                return Err(UploadDecline::LinearMipChain(levels));
            }
            let row = u64::from(width) * u64::from(convert.source_bytes());
            if u64::from(pitch) < row {
                return Err(UploadDecline::Pitch { pitch, row });
            }
            Storage::Linear {
                texel_bytes: convert.source_bytes(),
                pitch,
            }
        }
    };

    let mut level_list = Vec::with_capacity(levels as usize);
    let mut face_bytes = 0u64;
    let mut face_output = 0u64;
    for n in 0..levels {
        let (w, h) = ((width >> n).max(1), (height >> n).max(1));
        let (source, row_bytes, rows) = match storage {
            Storage::Blocks { block_bytes } => {
                let row = u64::from(w.div_ceil(4)) * u64::from(block_bytes);
                let rows = u64::from(h.div_ceil(4));
                (row * rows, row, rows)
            }
            Storage::Swizzled { texel_bytes } => {
                let row = u64::from(w) * u64::from(texel_bytes);
                (row * u64::from(h), u64::from(w), u64::from(h))
            }
            Storage::Linear { pitch, .. } => {
                (u64::from(pitch) * u64::from(h), u64::from(w), u64::from(h))
            }
        };
        // Output rows: blocks keep their bytes; texels are converted.
        let row_bytes = match convert {
            Convert::Blocks(_) => row_bytes,
            _ => row_bytes * u64::from(convert.output_bytes()),
        };
        level_list.push(UploadLevel {
            width: w,
            height: h,
            offset: face_bytes,
            bytes: source,
            row_bytes,
            rows,
        });
        face_bytes += source;
        face_output += row_bytes * rows;
    }
    let (face_stride, source_bytes) = if cube {
        let stride = face_bytes.div_ceil(FACE_ALIGNMENT) * FACE_ALIGNMENT;
        (stride, stride * 5 + face_bytes)
    } else {
        (0, face_bytes)
    };
    let decoded_bytes = face_output * if cube { 6 } else { 1 };
    if offset >= 0x8000_0000 || u64::from(offset) + source_bytes > 0x8000_0000 {
        return Err(UploadDecline::SourceRange {
            offset,
            bytes: source_bytes,
        });
    }
    for bytes in [source_bytes, decoded_bytes] {
        if bytes > limit {
            return Err(UploadDecline::Budget { bytes, limit });
        }
    }
    Ok(UploadLayout {
        location,
        offset,
        base_format: base,
        format: image_format,
        storage,
        cube,
        width,
        height,
        levels: level_list,
        face_stride,
        source_bytes,
        decoded_bytes,
    })
}

/// Copies the planned source span through the GCM address map.
pub fn read_upload_source<M: GuestMemory + ?Sized>(
    memory: &M,
    map: &dyn crate::rsx_location::RsxAddressMap,
    layout: &UploadLayout,
) -> Result<Vec<u8>, UploadDecline> {
    let length = u32::try_from(layout.source_bytes).map_err(|_| UploadDecline::SourceRange {
        offset: layout.offset,
        bytes: layout.source_bytes,
    })?;
    read_rsx_location(memory, map, layout.location_word(), length)
        .map_err(UploadDecline::Unreadable)
}

/// Decodes the copied span `source` of `layout` (`texture-upload.md`, "Formats" and "Output").
pub fn decode_upload(
    layout: &UploadLayout,
    source: &[u8],
) -> Result<DecodedTexture, UploadDecline> {
    if source.len() as u64 != layout.source_bytes {
        return Err(UploadDecline::SourceLength {
            expected: layout.source_bytes,
            actual: source.len() as u64,
        });
    }
    let (_, convert) =
        conversion(layout.base_format).ok_or(UploadDecline::Format(layout.base_format))?;
    let layers = layout.layers();
    let mut subresources = Vec::new();
    subresources
        .try_reserve_exact(layers as usize * layout.levels.len())
        .map_err(|_| UploadDecline::Allocation)?;
    let in_bytes = convert.source_bytes() as usize;
    let out_bytes = convert.output_bytes() as usize;
    for layer in 0..layers {
        let face = u64::from(layer) * layout.face_stride;
        for (mip, level) in layout.levels.iter().enumerate() {
            let start = (face + level.offset) as usize;
            let data = &source[start..start + level.bytes as usize];
            let length = (level.row_bytes * level.rows) as usize;
            let mut bytes = Vec::new();
            bytes
                .try_reserve_exact(length)
                .map_err(|_| UploadDecline::Allocation)?;
            match layout.storage {
                Storage::Blocks { .. } => bytes.extend_from_slice(data),
                Storage::Swizzled { .. } | Storage::Linear { .. } => {
                    bytes.resize(length, 0);
                    let (w, h) = (level.width, level.height);
                    let (a, b) = (w.trailing_zeros(), h.trailing_zeros());
                    for y in 0..h {
                        for x in 0..w {
                            let at = match layout.storage {
                                Storage::Linear { pitch, .. } => {
                                    y as usize * pitch as usize + x as usize * in_bytes
                                }
                                _ => swizzled_index(x, y, a, b) as usize * in_bytes,
                            };
                            let to = (y as usize * w as usize + x as usize) * out_bytes;
                            convert_texel(
                                convert,
                                &data[at..at + in_bytes],
                                &mut bytes[to..to + out_bytes],
                            );
                        }
                    }
                }
            }
            subresources.push(DecodedSubresource {
                layer,
                mip: mip as u32,
                width: level.width,
                height: level.height,
                row_bytes: level.row_bytes as u32,
                bytes,
            });
        }
    }
    Ok(DecodedTexture {
        format: layout.format,
        cube: layout.cube,
        width: layout.width,
        height: layout.height,
        mip_count: layout.levels.len() as u32,
        layers,
        subresources,
    })
}

/// Plans, reads and decodes `descriptor` in one call.
pub fn decode_texture<M: GuestMemory + ?Sized>(
    memory: &M,
    map: &dyn crate::rsx_location::RsxAddressMap,
    descriptor: &[u32; 8],
    limit: u64,
) -> Result<DecodedTexture, UploadDecline> {
    let layout = plan_upload(descriptor, limit)?;
    let source = read_upload_source(memory, map, &layout)?;
    decode_upload(&layout, &source)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::guest::SparseMemory;
    use crate::rsx_location::FixedAddressMap;

    const LOCAL: u32 = 0x4000_0000;

    fn map() -> FixedAddressMap {
        FixedAddressMap {
            local: Some((LOCAL, 0x0100_0000)),
            io_pages: vec![(0, 0x3000_0000), (1, 0x3010_0000)],
        }
    }

    /// A format word: location, cube, border colour, 2-D, format, levels.
    fn word(format: u32, levels: u32, cube: bool, location: u32) -> u32 {
        location | if cube { 4 } else { 0 } | 8 | (2 << 4) | (format << 8) | (levels << 16)
    }

    fn descriptor(offset: u32, word: u32, width: u32, height: u32, pitch: u32) -> [u32; 8] {
        [
            offset,
            word,
            0,
            0x8000_0000,
            0xaae4,
            0,
            (width << 16) | height,
            pitch,
        ]
    }

    /// Vector 1: a 4×2 swizzled A8R8G8B8 image.
    #[test]
    fn swizzled_argb_vector() {
        // Stored A, R, G, B for texel t = x + 4y.
        let linear: Vec<u8> = (0..8u8)
            .flat_map(|t| [t, 0x10 + t, 0x20 + t, 0x30 + t])
            .collect();
        let stored = swizzle(&linear, 4, 2, 4).unwrap();
        assert_eq!(&stored[16..20], &[2, 0x12, 0x22, 0x32], "(2,0) at index 4");
        assert_eq!(&stored[8..12], &[4, 0x14, 0x24, 0x34], "(0,1) at index 2");
        let mut memory = SparseMemory::new();
        memory.put(LOCAL + 0x100, &stored);
        let d = descriptor(0x100, word(0x85, 1, false, 1), 4, 2, 0);
        let image = decode_texture(&memory, &map(), &d, 1 << 20).unwrap();
        assert_eq!(image.format, ImageFormat::Rgba8);
        let s = &image.subresources[0];
        assert_eq!((s.width, s.height, s.row_bytes), (4, 2, 16));
        assert_eq!(&s.bytes[0..4], &[0x10, 0x20, 0x30, 0x00]);
        assert_eq!(&s.bytes[8..12], &[0x12, 0x22, 0x32, 0x02]);
        let expected: Vec<u8> = (0..8u8)
            .flat_map(|t| [0x10 + t, 0x20 + t, 0x30 + t, t])
            .collect();
        assert_eq!(s.bytes, expected);
    }

    #[test]
    fn swizzled_index_orders() {
        let order: Vec<u64> = [
            (0, 0),
            (1, 0),
            (0, 1),
            (1, 1),
            (2, 0),
            (3, 0),
            (2, 1),
            (3, 1),
        ]
        .iter()
        .map(|&(x, y)| swizzled_index(x, y, 2, 1))
        .collect();
        assert_eq!(order, (0..8).collect::<Vec<_>>());
        // A tall image: y keeps going once x runs out.
        assert_eq!(swizzled_index(1, 7, 1, 3), 1 + 2 + 4 + 8);
        assert_eq!(swizzled_index(0, 4, 1, 3), 8);
        // 4×4: x0 y0 x1 y1.
        assert_eq!(swizzled_index(3, 0, 2, 2), 1 + 4);
        assert_eq!(swizzled_index(0, 3, 2, 2), 2 + 8);
    }

    #[test]
    fn widen_replicates_bits() {
        assert_eq!(widen(0, 5), 0);
        assert_eq!(widen(31, 5), 255);
        assert_eq!(widen(1, 5), 8);
        assert_eq!(widen(63, 6), 255);
        assert_eq!(widen(2, 6), 8);
        assert_eq!(widen(15, 4), 255);
        assert_eq!(widen(1, 4), 17);
        for bits in [4, 5, 6] {
            let max = (1u32 << bits) - 1;
            for f in 0..=max {
                let exact = f as f64 * 255.0 / max as f64;
                assert!((widen(f, bits) as f64 - exact).abs() <= 1.0, "{bits} {f}");
            }
        }
    }

    /// Vector 5.
    #[test]
    fn packed_vectors() {
        assert_eq!(packed_texel(Packed::R5G6B5, 0xf800), [255, 0, 0, 255]);
        assert_eq!(packed_texel(Packed::R5G6B5, 0x07e0), [0, 255, 0, 255]);
        assert_eq!(packed_texel(Packed::R5G6B5, 0x0841), [8, 8, 8, 255]);
        assert_eq!(packed_texel(Packed::A1R5G5B5, 0x8000), [0, 0, 0, 255]);
        assert_eq!(packed_texel(Packed::A1R5G5B5, 0x7c00), [255, 0, 0, 0]);
        assert_eq!(packed_texel(Packed::D1R5G5B5, 0x001f), [0, 0, 255, 255]);
        assert_eq!(packed_texel(Packed::A4R4G4B4, 0xf0a5), [0, 170, 85, 255]);
        assert_eq!(packed_texel(Packed::R5G5B5A1, 0x0001), [0, 0, 0, 255]);
        assert_eq!(packed_texel(Packed::R5G5B5A1, 0x003e), [0, 0, 255, 0]);
    }
}
