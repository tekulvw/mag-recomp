//! Compact the owned retail 2.12 Main plan before admission. See
//! docs/render-frontend/behavior/main-packet-v212.md.
use mag_render_behavior_glue::abi::{OwnedBuffer, OwnedPipeline, SceneBuilder};
use std::collections::HashMap;
use std::hash::Hash;

#[derive(Debug, PartialEq, Eq)]
pub enum PackError {
    Program(u32),
    Pipeline(u32),
    Buffer(u32),
    Range(u32),
    Alignment(u32),
    Capacity(&'static str),
}

/// Assign numbers in declaration order. A hash hit must compare equal, including
/// the complete source and reflection for a program.
fn intern<'a, T: Clone + 'a, K: Eq + Hash>(
    table: &'a [T],
    distance: usize,
    key: impl Fn(&'a T) -> K,
    name: &'static str,
) -> Result<(Vec<T>, Vec<u32>), PackError> {
    let mut seen = HashMap::new();
    let mut unique = Vec::new();
    let mut ids = Vec::with_capacity(table.len());
    for (n, item) in table.iter().enumerate() {
        // Most draws append a vertex/fragment pair and one pipeline. Avoid hashing
        // long shader sources on a repeat, even when each draw owns its own copy.
        let candidate = key(item);
        if n >= distance && candidate == key(&table[n - distance]) {
            ids.push(ids[n - distance]);
            continue;
        }
        let id = seen.entry(candidate).or_insert_with(|| {
            unique.push(item.clone());
            unique.len() - 1
        });
        // MAG_RENDER_PACKET_MAX_PROGRAMS and MAG_RENDER_PACKET_MAX_PIPELINE_ENTRIES.
        // The worker separately bounds the active native pipeline cache.
        if *id >= 1024 {
            return Err(PackError::Capacity(name));
        }
        ids.push(*id as u32);
    }
    Ok((unique, ids))
}

fn pipeline_key(p: &OwnedPipeline) -> impl Eq + Hash {
    let r = p.record;
    let s = r.state;
    // Compare floating-point fields by representation (including signed zero).
    // No object padding or host pointer participates.
    (
        [
            r.vertex,
            r.fragment,
            r.stride,
            r.colour_format,
            r.depth_format,
            r.binding_model,
        ],
        &p.attributes,
        &p.textures,
        s.known_fields,
        s.unresolved_obligations,
        [
            s.cull_mode,
            s.front_face,
            s.depth_enabled,
            s.depth_compare,
            s.depth_write,
            s.blend_enabled,
            s.src_rgb,
            s.dst_rgb,
            s.rgb_equation,
            s.src_alpha,
            s.dst_alpha,
            s.alpha_equation,
            s.color_write_mask,
            s.stencil_enabled,
            s.depth_bounds_enabled,
            s.bias_enabled,
            s.topology,
            s.samples,
            s.reserved,
        ],
        s.blend_constant.map(f32::to_bits),
        s.front_stencil,
        s.back_stencil,
        [
            s.depth_bounds_min,
            s.depth_bounds_max,
            s.bias_constant,
            s.bias_slope,
            s.bias_clamp,
        ]
        .map(f32::to_bits),
    )
}

struct Slice {
    buffer: u32,
    start: u64,
    length: u64,
}

fn rebase(
    slices: &[Slice],
    id: &mut u32,
    offset: &mut u64,
    length: u64,
    alignment: u64,
) -> Result<(), PackError> {
    let slice = slices.get(*id as usize).ok_or(PackError::Buffer(*id))?;
    // Validate against the original extent. An overrun must never become valid
    // merely because an unrelated upload follows this one.
    if length == 0
        || offset
            .checked_add(length)
            .is_none_or(|end| end > slice.length)
    {
        return Err(PackError::Range(*id));
    }
    *offset = slice
        .start
        .checked_add(*offset)
        .ok_or(PackError::Range(*id))?;
    if !offset.is_multiple_of(alignment) {
        return Err(PackError::Alignment(*id));
    }
    *id = slice.buffer;
    Ok(())
}

/// Pack immutable bytes once and preserve every produced buffer as an independent
/// allocation. Align binding bases for Vulkan, leaving ordinary geometry 4-aligned.
fn pack_buffers(scene: &mut SceneBuilder) -> Result<(), PackError> {
    let mut alignment = vec![4usize; scene.buffers.len()];
    let mut binding = |id: u32| -> Result<(), PackError> {
        *alignment
            .get_mut(id as usize)
            .ok_or(PackError::Buffer(id))? = 256;
        Ok(())
    };
    for dispatch in &scene.dispatches {
        for &(_, id, _, _) in &dispatch.bindings {
            binding(id)?;
        }
    }
    for draw in scene.passes.iter().flat_map(|pass| &pass.draws) {
        for &(_, _, id, _, _) in &draw.buffers {
            binding(id)?;
        }
    }

    let mut slices = Vec::with_capacity(scene.buffers.len());
    let mut packed = Vec::new();
    let mut size = 0usize;
    for (i, (buffer, &align)) in scene.buffers.iter().zip(&alignment).enumerate() {
        match buffer {
            OwnedBuffer::Bytes(bytes) if !bytes.is_empty() => {
                size = size
                    .checked_next_multiple_of(align)
                    .ok_or(PackError::Capacity("buffer offset"))?
                    .checked_add(bytes.len())
                    .ok_or(PackError::Capacity("buffer size"))?;
            }
            OwnedBuffer::Produced(n) if *n > 0 => {}
            _ => return Err(PackError::Range(i as u32)),
        }
    }
    let mut arena = Vec::new();
    if size != 0 {
        arena
            .try_reserve_exact(size)
            .map_err(|_| PackError::Capacity("upload arena"))?;
        packed.push(OwnedBuffer::Bytes(Vec::new()));
    }
    for (buffer, align) in scene.buffers.drain(..).zip(alignment) {
        let slice = match buffer {
            OwnedBuffer::Bytes(bytes) => {
                // Same immutable lengths and alignments as the checked sizing pass.
                let start = arena.len().next_multiple_of(align);
                arena.resize(start, 0);
                arena.extend_from_slice(&bytes);
                Slice {
                    buffer: 0,
                    start: start as u64,
                    length: bytes.len() as u64,
                }
            }
            OwnedBuffer::Produced(length) => {
                let buffer =
                    u32::try_from(packed.len()).map_err(|_| PackError::Capacity("buffers"))?;
                packed.push(OwnedBuffer::Produced(length));
                Slice {
                    buffer,
                    start: 0,
                    length,
                }
            }
        };
        slices.push(slice);
    }
    if !arena.is_empty() {
        packed[0] = OwnedBuffer::Bytes(arena);
    }
    scene.buffers = packed;
    for dispatch in &mut scene.dispatches {
        for (_, id, offset, length) in &mut dispatch.bindings {
            rebase(&slices, id, offset, *length, 4)?;
        }
    }
    for draw in scene.passes.iter_mut().flat_map(|pass| &mut pass.draws) {
        for (id, offset, length) in [&mut draw.vertices, &mut draw.indices] {
            rebase(&slices, id, offset, *length, 4)?;
        }
        for (_, _, id, offset, length) in &mut draw.buffers {
            rebase(&slices, id, offset, *length, 256)?;
        }
    }
    Ok(())
}

/// Consume the plan so a failed rewrite cannot leave a partially remapped packet.
pub fn pack(mut scene: SceneBuilder) -> Result<SceneBuilder, PackError> {
    let (programs, ids) = intern(&scene.programs, 2, |p| p, "programs")?;
    scene.programs = programs;
    let program = |id: u32| ids.get(id as usize).copied().ok_or(PackError::Program(id));
    for dispatch in &mut scene.dispatches {
        dispatch.program = program(dispatch.program)?;
    }
    for pipeline in &mut scene.pipelines {
        let record = &mut pipeline.record;
        record.vertex = program(record.vertex)?;
        if record.fragment != u32::MAX {
            record.fragment = program(record.fragment)?;
        }
    }
    let (pipelines, ids) = intern(&scene.pipelines, 1, pipeline_key, "pipelines")?;
    scene.pipelines = pipelines;
    for draw in scene.passes.iter_mut().flat_map(|pass| &mut pass.draws) {
        draw.pipeline = ids
            .get(draw.pipeline as usize)
            .copied()
            .ok_or(PackError::Pipeline(draw.pipeline))?;
    }
    pack_buffers(&mut scene)?;
    Ok(scene)
}
