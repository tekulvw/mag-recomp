//! Retail 2.12 Main targets with uploaded asset textures (`texture-upload.md`). Lab-only and
//! inert: nothing here runs unless a caller wraps its targets, as the 2.12 Main window's C ABI
//! does (`crate::v212_main_ffi`).
//!
//! [`V212Surfaces`] imports render-target textures by surface key and declines everything else
//! (`NotARenderTarget`). Wrapping it in
//! [`UploadedTextures`](mag_render_behavior_glue::texture_upload::UploadedTextures) keeps that
//! import path for render targets and uploads asset textures from the window's guest memory:
//!
//! ```ignore
//! let targets = UploadedTextures::new(V212Surfaces::retail_v212(resolver), &mut cache, memory, map);
//! ```
//!
//! This module supplies the two pieces the wrapper needs from the 2.12 targets:
//! [`RenderTargetAliases`] for [`V212Surfaces`] (a descriptor names a render target when its
//! colour association matches or fails; a span aliases one when it overlaps any plane of the
//! surface table), and [`V212Targets`] for the wrapper (its imports are the wrapped targets').
//! Uploaded images are owned packet images, not imports.
use crate::v212_main_targets::V212Surfaces;
use crate::v212_main_window::{PacketImport, V212Targets};
use mag_render_behavior::surfaces::{Location, SurfaceRecord, associate_colour};
use mag_render_behavior_glue::abi::SceneBuilder;
use mag_render_behavior_glue::main_packet::TextureRequest;
use mag_render_behavior_glue::texture_upload::{RenderTargetAliases, UploadedTextures};

/// Bytes per sample of a colour plane's guest format; unknown formats take the widest.
fn colour_bytes(format: u32) -> u64 {
    match format {
        8 | 13 => 4,
        11 => 8,
        _ => 16,
    }
}

/// Bytes per sample of a depth plane's guest format (1 Z16, else Z24S8's four).
fn depth_bytes(format: u32) -> u64 {
    if format == 1 { 2 } else { 4 }
}

/// The RSX memory planes of a surface record: `(location, offset, length)` for colour and, when
/// the record has one, depth. A plane's length covers its physical rows at the larger of its
/// pitch and its packed row, so a short or zero pitch never shrinks it. A record whose sample
/// grid is unsupported is taken at twice its size on both axes (the largest grid). A plane
/// whose DMA context is neither location occupies neither.
pub fn record_planes(record: &SurfaceRecord) -> Vec<(Location, u32, u64)> {
    let (width, height) = record
        .physical_size()
        .unwrap_or((record.width() * 2, record.height() * 2));
    let (width, height) = (u64::from(width), u64::from(height));
    let mut planes = Vec::with_capacity(2);
    if let Some(location) = Location::from_dma(record.colour_dma()) {
        let row =
            u64::from(record.colour_pitch()).max(width * colour_bytes(record.colour_format()));
        planes.push((location, record.colour_offset(), row * height));
    }
    if record.depth_format() != 0
        && let Some(location) = Location::from_dma(record.depth_dma())
    {
        let row = u64::from(record.depth_pitch()).max(width * depth_bytes(record.depth_format()));
        planes.push((location, record.depth_offset(), row * height));
    }
    planes
}

impl RenderTargetAliases for V212Surfaces<'_> {
    fn names_render_target(&self, request: &TextureRequest) -> bool {
        !matches!(
            associate_colour(&request.descriptor, self.surface_records()),
            Ok(None)
        )
    }

    fn overlaps_render_target(&self, location: Location, offset: u32, length: u64) -> bool {
        let (start, end) = (u64::from(offset), u64::from(offset) + length);
        self.surface_records().iter().any(|(_, record)| {
            record_planes(record).into_iter().any(|(at, plane, bytes)| {
                let plane = u64::from(plane);
                at == location && start < plane + bytes && plane < end
            })
        })
    }
}

impl<T: V212Targets + RenderTargetAliases> V212Targets for UploadedTextures<'_, T> {
    fn imports(&mut self, builder: &SceneBuilder) -> Result<Vec<(PacketImport, u64)>, String> {
        self.inner_mut().imports(builder)
    }
}
