//! Synthetic checks of `texture-upload.md`: layouts, conversions and every decline.

use mag_render_behavior::guest::SparseMemory;
use mag_render_behavior::rsx_location::FixedAddressMap;
use mag_render_behavior::scene_plan::ImageFormat;
use mag_render_behavior::surfaces::Location;
use mag_render_behavior::texture_upload::*;

const LOCAL: u32 = 0x4000_0000;
const LIMIT: u64 = 1 << 24;

fn map() -> FixedAddressMap {
    FixedAddressMap {
        local: Some((LOCAL, 0x0100_0000)),
        io_pages: vec![(0, 0x3000_0000), (1, 0x3050_0000)],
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
        0x0000_0301,
        0x8000_0000,
        0xaae4,
        0x0202_0000,
        (width << 16) | height,
        pitch,
    ]
}

/// Deterministic test bytes.
fn pattern(length: usize, seed: u8) -> Vec<u8> {
    (0..length)
        .map(|i| (i as u32).wrapping_mul(37).wrapping_add(seed as u32) as u8)
        .collect()
}

fn decode(memory: &SparseMemory, d: &[u32; 8]) -> Result<DecodedTexture, UploadDecline> {
    decode_texture(memory, &map(), d, LIMIT)
}

#[test]
fn swizzle_round_trips_for_every_shape() {
    for (width, height) in [(1, 1), (2, 1), (1, 4), (2, 8), (8, 2), (16, 16), (32, 4)] {
        for (format, bytes) in [(0x81u32, 1usize), (0x8b, 2), (0x9c, 4), (0x9b, 16)] {
            let texels = width as usize * height as usize;
            let linear = pattern(texels * bytes, width as u8 ^ format as u8);
            let stored = swizzle(&linear, width, height, bytes).unwrap();
            // Unswizzling by hand gives the linear image back.
            let mut back = vec![0u8; linear.len()];
            for y in 0..height {
                for x in 0..width {
                    let at = swizzled_index(x, y, width.trailing_zeros(), height.trailing_zeros())
                        as usize
                        * bytes;
                    let to = (y * width + x) as usize * bytes;
                    back[to..to + bytes].copy_from_slice(&stored[at..at + bytes]);
                }
            }
            assert_eq!(back, linear, "{width}x{height} {format:#x}");
            // The decoder reads the same texels (B8 and G8B8 are copied unchanged).
            if bytes <= 2 {
                let mut memory = SparseMemory::new();
                memory.put(LOCAL + 0x1000, &stored);
                let d = descriptor(0x1000, word(format, 1, false, 1), width, height, 0);
                let image = decode(&memory, &d).unwrap();
                assert_eq!(image.subresources[0].bytes, linear, "{width}x{height}");
            }
        }
    }
    assert_eq!(swizzle(&[0; 12], 3, 1, 4), None);
}

#[test]
fn hand_computed_two_by_two() {
    // B8 2×2 stored in Morton order: (0,0), (1,0), (0,1), (1,1).
    let mut memory = SparseMemory::new();
    memory.put(LOCAL, &[1, 2, 3, 4]);
    let image = decode(&memory, &descriptor(0, word(0x81, 1, false, 1), 2, 2, 0)).unwrap();
    assert_eq!(image.format, ImageFormat::R8);
    assert_eq!(image.subresources[0].bytes, vec![1, 2, 3, 4]);
    // 4×2: index 2 is (0,1), index 4 is (2,0).
    memory.put(LOCAL + 0x10, &[0, 1, 2, 3, 4, 5, 6, 7]);
    let image = decode(&memory, &descriptor(0x10, word(0x81, 1, false, 1), 4, 2, 0)).unwrap();
    assert_eq!(image.subresources[0].bytes, vec![0, 1, 4, 5, 2, 3, 6, 7]);
}

/// Vector 2: a linear image with a padded pitch.
#[test]
fn linear_rows_follow_the_pitch() {
    let mut memory = SparseMemory::new();
    let mut stored = vec![0xeeu8; 64];
    for y in 0..2usize {
        for x in 0..4usize {
            let t = (x + 4 * y) as u8;
            stored[y * 32 + x * 4..y * 32 + x * 4 + 4].copy_from_slice(&[
                t,
                0x10 + t,
                0x20 + t,
                0x30 + t,
            ]);
        }
    }
    memory.put(LOCAL + 0x200, &stored);
    let d = descriptor(0x200, word(0xa5, 1, false, 1), 4, 2, 32);
    let layout = plan_upload(&d, LIMIT).unwrap();
    assert_eq!(
        layout.storage,
        Storage::Linear {
            texel_bytes: 4,
            pitch: 32
        }
    );
    assert_eq!(layout.source_bytes, 64);
    let image = decode(&memory, &d).unwrap();
    let expected: Vec<u8> = (0..8u8)
        .flat_map(|t| [0x10 + t, 0x20 + t, 0x30 + t, t])
        .collect();
    assert_eq!(image.subresources[0].bytes, expected);
    // A linear image whose sides are not powers of two is fine.
    memory.put(LOCAL + 0x400, &pattern(3 * 5, 1));
    let d = descriptor(0x400, word(0xa1, 1, false, 1), 3, 5, 3);
    let image = decode(&memory, &d).unwrap();
    assert_eq!(image.subresources[0].bytes, pattern(15, 1));
}

/// Vector 3: DXT blocks pass through, levels packed.
#[test]
fn dxt_blocks_pass_through() {
    let source = pattern(56, 7);
    let mut memory = SparseMemory::new();
    memory.put(LOCAL + 0x800, &source);
    for format in [0x86, 0xa6] {
        let d = descriptor(0x800, word(format, 4, false, 1), 8, 8, 0);
        let layout = plan_upload(&d, LIMIT).unwrap();
        assert_eq!(layout.storage, Storage::Blocks { block_bytes: 8 });
        let sizes: Vec<(u64, u64)> = layout.levels.iter().map(|l| (l.offset, l.bytes)).collect();
        assert_eq!(sizes, vec![(0, 32), (32, 8), (40, 8), (48, 8)]);
        assert_eq!(layout.source_bytes, 56);
        let image = decode(&memory, &d).unwrap();
        assert_eq!(image.format, ImageFormat::Bc1);
        assert_eq!(image.mip_count, 4);
        let levels: Vec<(u32, u32, u32, &[u8])> = image
            .subresources
            .iter()
            .map(|s| (s.width, s.height, s.row_bytes, s.bytes.as_slice()))
            .collect();
        assert_eq!(
            levels,
            vec![
                (8, 8, 16, &source[0..32]),
                (4, 4, 8, &source[32..40]),
                (2, 2, 8, &source[40..48]),
                (1, 1, 8, &source[48..56]),
            ]
        );
    }
    // DXT5 with sides that are not multiples of four: 5×3 is 2×1 blocks of 16 bytes.
    let d = descriptor(0x800, word(0x88, 1, false, 1), 5, 3, 0);
    let image = decode(&memory, &d).unwrap();
    assert_eq!(image.format, ImageFormat::Bc3);
    assert_eq!(image.subresources[0].row_bytes, 32);
    assert_eq!(image.subresources[0].bytes, source[0..32]);
    // DXT3, linear, with its block-row pitch.
    let d = descriptor(0x800, word(0xa7, 1, false, 1), 8, 4, 32);
    assert_eq!(decode(&memory, &d).unwrap().format, ImageFormat::Bc2);
}

#[test]
fn swizzled_mip_chain_layout() {
    // A8R8G8B8 8×4 with 4 levels: 8×4, 4×2, 2×1, 1×1.
    let d = descriptor(0, word(0x85, 4, false, 1), 8, 4, 0);
    let layout = plan_upload(&d, LIMIT).unwrap();
    let levels: Vec<(u32, u32, u64, u64)> = layout
        .levels
        .iter()
        .map(|l| (l.width, l.height, l.offset, l.bytes))
        .collect();
    assert_eq!(
        levels,
        vec![
            (8, 4, 0, 128),
            (4, 2, 128, 32),
            (2, 1, 160, 8),
            (1, 1, 168, 4)
        ]
    );
    assert_eq!(layout.source_bytes, 172);
    assert_eq!(layout.decoded_bytes, 172);
    // Each level is swizzled in itself.
    let level1: Vec<u8> = (0..8u8).flat_map(|t| [t, 1, 2, 3]).collect();
    let mut memory = SparseMemory::new();
    memory.put(LOCAL, &[0; 172]);
    memory.put(LOCAL + 128, &swizzle(&level1, 4, 2, 4).unwrap());
    let image = decode(&memory, &d).unwrap();
    let expected: Vec<u8> = (0..8u8).flat_map(|t| [1, 2, 3, t]).collect();
    assert_eq!(image.subresources[1].bytes, expected);
    assert_eq!(image.subresources.len(), 4);
}

/// Vector 4: cube faces are complete chains 128 bytes apart.
#[test]
fn cube_faces_and_layout() {
    let d = descriptor(0x1000, word(0x85, 3, true, 1), 4, 4, 0);
    let layout = plan_upload(&d, LIMIT).unwrap();
    assert_eq!(layout.face_stride, 128);
    assert_eq!(layout.source_bytes, 724);
    assert_eq!(layout.layers(), 6);
    let mut memory = SparseMemory::new();
    let source = pattern(724, 3);
    memory.put(LOCAL + 0x1000, &source);
    let image = decode(&memory, &d).unwrap();
    assert!(image.cube);
    assert_eq!((image.layers, image.mip_count), (6, 3));
    let order: Vec<(u32, u32)> = image
        .subresources
        .iter()
        .map(|s| (s.layer, s.mip))
        .collect();
    assert_eq!(order[0..4], [(0, 0), (0, 1), (0, 2), (1, 0)]);
    assert_eq!(order.len(), 18);
    // Face 2, level 1 (2×2, swizzled) starts at 256 + 64.
    let start = 256 + 64;
    let stored = &source[start..start + 16];
    let s = &image.subresources[2 * 3 + 1];
    assert_eq!((s.layer, s.mip, s.width), (2, 1, 2));
    // Morton order of a 2×2 is row order.
    let expected: Vec<u8> = stored
        .chunks(4)
        .flat_map(|c| [c[1], c[2], c[3], c[0]])
        .collect();
    assert_eq!(s.bytes, expected);
    // A linear single-level cube: faces are pitch·height rounded up to 128.
    let d = descriptor(0, word(0xa5, 1, true, 1), 4, 4, 20);
    let layout = plan_upload(&d, LIMIT).unwrap();
    assert_eq!(
        (layout.face_stride, layout.source_bytes),
        (128, 5 * 128 + 80)
    );
}

#[test]
fn main_memory_reads_through_io_pages() {
    // Offset 0xffff0 in main memory crosses from I/O page 0 into page 1.
    let source = pattern(64, 9);
    let mut memory = SparseMemory::new();
    memory.put(0x3000_0000 + 0xffff0, &source[..16]);
    memory.put(0x3050_0000, &source[16..]);
    let d = descriptor(0xffff0, word(0x85, 1, false, 2), 4, 4, 0);
    let layout = plan_upload(&d, LIMIT).unwrap();
    assert_eq!(layout.location, Location::Main);
    assert_eq!(layout.location_word(), 0x800f_fff0);
    assert_eq!(
        read_upload_source(&memory, &map(), &layout).unwrap(),
        source
    );
}

#[test]
fn wide_formats_swap_each_component() {
    let mut memory = SparseMemory::new();
    // W16_Z16_Y16_X16_FLOAT 1×1: halves 0x3c00, 0x4000, 0xc000, 0x0001.
    memory.put(LOCAL, &[0x3c, 0x00, 0x40, 0x00, 0xc0, 0x00, 0x00, 0x01]);
    let image = decode(&memory, &descriptor(0, word(0x9a, 1, false, 1), 1, 1, 0)).unwrap();
    assert_eq!(image.format, ImageFormat::Rgba16f);
    assert_eq!(
        image.subresources[0].bytes,
        vec![0x00, 0x3c, 0x00, 0x40, 0x00, 0xc0, 0x01, 0x00]
    );
    // X32_FLOAT 1.0.
    memory.put(LOCAL + 0x40, &1.0f32.to_bits().to_be_bytes());
    let image = decode(&memory, &descriptor(0x40, word(0x9c, 1, false, 1), 1, 1, 0)).unwrap();
    assert_eq!(image.format, ImageFormat::R32f);
    assert_eq!(image.subresources[0].bytes, 1.0f32.to_le_bytes().to_vec());
    // W32_Z32_Y32_X32_FLOAT.
    let values = [1.0f32, -2.0, 0.5, 8.0];
    let stored: Vec<u8> = values.iter().flat_map(|v| v.to_be_bytes()).collect();
    memory.put(LOCAL + 0x80, &stored);
    let image = decode(&memory, &descriptor(0x80, word(0x9b, 1, false, 1), 1, 1, 0)).unwrap();
    let expected: Vec<u8> = values.iter().flat_map(|v| v.to_le_bytes()).collect();
    assert_eq!(image.subresources[0].bytes, expected);
    // X16, Y16_X16 and Y16_X16_FLOAT.
    memory.put(LOCAL + 0xc0, &[0x12, 0x34, 0x56, 0x78]);
    for (format, packet, expected) in [
        (0x94, ImageFormat::R16, vec![0x34, 0x12]),
        (0x95, ImageFormat::Rg16, vec![0x34, 0x12, 0x78, 0x56]),
        (0x9f, ImageFormat::Rg16f, vec![0x34, 0x12, 0x78, 0x56]),
        (0x8b, ImageFormat::Rg8, vec![0x12, 0x34]),
    ] {
        let image = decode(
            &memory,
            &descriptor(0xc0, word(format, 1, false, 1), 1, 1, 0),
        )
        .unwrap();
        assert_eq!(
            (image.format, &image.subresources[0].bytes),
            (packet, &expected)
        );
    }
    // D8R8G8B8 forces alpha; packed 16-bit formats widen.
    memory.put(LOCAL + 0x100, &[0x00, 0x11, 0x22, 0x33, 0xf8, 0x00]);
    let image = decode(
        &memory,
        &descriptor(0x100, word(0x9e, 1, false, 1), 1, 1, 0),
    )
    .unwrap();
    assert_eq!(image.subresources[0].bytes, vec![0x11, 0x22, 0x33, 0xff]);
    let image = decode(
        &memory,
        &descriptor(0x104, word(0x84, 1, false, 1), 1, 1, 0),
    )
    .unwrap();
    assert_eq!(image.subresources[0].bytes, vec![255, 0, 0, 255]);
}

#[test]
fn every_decline_is_named() {
    let ok = descriptor(0, word(0x85, 1, false, 1), 4, 4, 0);
    let plan = |d: [u32; 8]| plan_upload(&d, LIMIT);
    assert!(plan(ok).is_ok());
    let with_word = |w: u32| {
        let mut d = ok;
        d[1] = w;
        d
    };
    assert_eq!(plan(with_word(ok[1] & !3)), Err(UploadDecline::Location(0)));
    assert_eq!(plan(with_word(ok[1] | 3)), Err(UploadDecline::Location(3)));
    assert_eq!(
        plan(with_word(ok[1] & !8)),
        Err(UploadDecline::BorderTexels)
    );
    assert_eq!(
        plan(with_word((ok[1] & !0xf0) | 0x10)),
        Err(UploadDecline::Dimension(1))
    );
    assert_eq!(
        plan(with_word((ok[1] & !0xf0) | 0x30)),
        Err(UploadDecline::Dimension(3))
    );
    let mut slices = ok;
    slices[7] = 2 << 20;
    assert_eq!(plan(slices), Err(UploadDecline::Slices(2)));
    assert_eq!(
        plan(descriptor(0, word(0x90, 1, false, 1), 4, 4, 0)),
        Err(UploadDecline::DepthFormat(0x90))
    );
    assert_eq!(
        plan(descriptor(0, word(0xb3, 1, false, 1), 4, 4, 0)),
        Err(UploadDecline::DepthFormat(0x93))
    );
    for format in [0x98, 0x99, 0x8f, 0x8d, 0x8e, 0x80, 0x00, 0xd8] {
        let base = format & 0x9f;
        assert_eq!(
            plan(descriptor(0, word(format, 1, false, 1), 4, 4, 0)),
            Err(UploadDecline::Format(base)),
            "{format:#x}"
        );
    }
    assert_eq!(
        plan(descriptor(0, word(0x85, 1, false, 1), 0, 4, 0)),
        Err(UploadDecline::Extent {
            width: 0,
            height: 4
        })
    );
    assert_eq!(
        plan(descriptor(0, word(0x85, 1, false, 1), 4096, 4097, 0)),
        Err(UploadDecline::Extent {
            width: 4096,
            height: 4097
        })
    );
    assert_eq!(
        plan(descriptor(0, word(0x85, 1, true, 1), 8, 4, 0)),
        Err(UploadDecline::CubeNotSquare {
            width: 8,
            height: 4
        })
    );
    assert_eq!(
        plan(descriptor(0, word(0x85, 0, false, 1), 4, 4, 0)),
        Err(UploadDecline::Levels {
            levels: 0,
            limit: 3
        })
    );
    assert_eq!(
        plan(descriptor(0, word(0x85, 4, false, 1), 4, 4, 0)),
        Err(UploadDecline::Levels {
            levels: 4,
            limit: 3
        })
    );
    assert_eq!(
        plan(descriptor(0, word(0x85, 1, false, 1), 6, 4, 0)),
        Err(UploadDecline::SwizzledNonPowerOfTwo {
            width: 6,
            height: 4
        })
    );
    assert_eq!(
        plan(descriptor(0, word(0xa5, 2, false, 1), 4, 4, 16)),
        Err(UploadDecline::LinearMipChain(2))
    );
    assert_eq!(
        plan(descriptor(0, word(0xa5, 1, false, 1), 4, 4, 12)),
        Err(UploadDecline::Pitch { pitch: 12, row: 16 })
    );
    assert_eq!(
        plan(descriptor(0, word(0xa5, 1, false, 1), 4, 4, 0)),
        Err(UploadDecline::Pitch { pitch: 0, row: 16 })
    );
    assert_eq!(
        plan(descriptor(0, word(0xa6, 1, false, 1), 8, 8, 64)),
        Err(UploadDecline::Pitch { pitch: 64, row: 16 })
    );
    assert_eq!(
        plan(descriptor(0x8000_0000, word(0x85, 1, false, 1), 4, 4, 0)),
        Err(UploadDecline::SourceRange {
            offset: 0x8000_0000,
            bytes: 64
        })
    );
    assert_eq!(
        plan(descriptor(0x7fff_ffc8, word(0x85, 1, false, 1), 4, 4, 0)),
        Err(UploadDecline::SourceRange {
            offset: 0x7fff_ffc8,
            bytes: 64
        })
    );
    assert_eq!(
        plan_upload(&ok, 63),
        Err(UploadDecline::Budget {
            bytes: 64,
            limit: 63
        })
    );
    // The decoded size counts too: R5G6B5 4×4 is 32 bytes stored and 64 decoded.
    assert_eq!(
        plan_upload(&descriptor(0, word(0x84, 1, false, 1), 4, 4, 0), 48),
        Err(UploadDecline::Budget {
            bytes: 64,
            limit: 48
        })
    );
    // Unmapped: nothing at this local offset, and an unmapped I/O page.
    let memory = SparseMemory::new();
    assert!(matches!(
        decode(&memory, &ok),
        Err(UploadDecline::Unreadable(_))
    ));
    let d = descriptor(0x0030_0000, word(0x85, 1, false, 2), 4, 4, 0);
    assert!(matches!(
        decode(&memory, &d),
        Err(UploadDecline::Unreadable(_))
    ));
    // A copied span of the wrong length.
    let layout = plan(ok).unwrap();
    assert_eq!(
        decode_upload(&layout, &[0; 63]),
        Err(UploadDecline::SourceLength {
            expected: 64,
            actual: 63
        })
    );
}
