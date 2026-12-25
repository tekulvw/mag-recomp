//! CPU-only admission of the owned 2.12 Main stages. See main-packet-v212.md.
use super::{V212MainDecline, V212MainPacket};
use crate::v212_main_window::V212MainDeclineReason;
use mag_render_behavior_glue::abi::{
    BindingLayoutRecord, DIMENSION_2D, DIMENSION_CUBE, LANGUAGE_HLSL, LANGUAGE_SPIRV, OwnedProgram,
};
use mag_render_behavior_glue::main_packet::MainDeclineReason;
use mag_render_programs::HlslProgram;
use mag_render_programs::native_compile::{
    CacheLimits, NativeCompilerCache, Stage, TextureDimension, TextureSampleKind,
};

pub(super) struct Compiler(NativeCompilerCache);

impl Default for Compiler {
    fn default() -> Self {
        Self(NativeCompilerCache::new(CacheLimits {
            entries: 512,
            retained_payload_bytes: 64 << 20,
        }))
    }
}

impl Compiler {
    pub(super) fn prepare(
        &mut self,
        mut packet: V212MainPacket,
    ) -> Result<V212MainPacket, V212MainDecline> {
        for (index, program) in packet.builder.programs.iter_mut().enumerate() {
            if let Err(error) = self.lower(program) {
                return Err(V212MainDecline {
                    packet: Some(MainDeclineReason::Programs),
                    cohort_items: Some(packet.items),
                    copied_bytes: packet.copied_bytes,
                    ..V212MainDecline::new(
                        V212MainDeclineReason::Packet,
                        format!("Vulkan program {index} stage {}: {error}", program.stage),
                    )
                });
            }
        }
        Ok(packet)
    }

    fn lower(&mut self, p: &mut OwnedProgram) -> Result<(), String> {
        let stage = match p.stage {
            0 => Stage::Vertex,
            1 => Stage::Fragment,
            _ => return Err("unexpected Main stage".into()),
        };
        if p.language != LANGUAGE_HLSL || p.entry != b"main" || p.flags != 0 {
            return Err("unexpected Main program".into());
        }
        let [block] = p.buffers.as_slice() else {
            return Err("expected one uniform block".into());
        };
        if *block != BindingLayoutRecord::uniform(p.stage, block.minimum_bytes) {
            return Err("unexpected uniform layout".into());
        }
        // Lowering only consumes the translated text and the declared uniform extent.
        let input = HlslProgram {
            source: String::from_utf8(std::mem::take(&mut p.source))
                .map_err(|_| "invalid HLSL text")?,
            constant_buffer_bytes: block.minimum_bytes.try_into().map_err(|_| "uniform size")?,
            instructions: 0,
            constant_slots: 0,
            input_mask: 0,
            current_attribute_mask: 0,
        };
        let native = self.0.compile(&input, stage)?;
        // Optimization may discard declarations. Keep the planned descriptor layout
        // but never let a newly required binding or location reach the device.
        if native.stage != stage
            || native.spirv.is_empty()
            || native.spirv_entry.is_empty()
            || native.stored_depth_aux.is_some()
            || native
                .buffers
                .iter()
                .any(|b| b.slot != block.slot || u64::from(b.bytes) != block.minimum_bytes)
            || native
                .vertex_locations
                .iter()
                .any(|v| !p.vertex_locations.contains(v))
            || native
                .sampler_bindings
                .iter()
                .any(|s| s.comparison || !p.samplers.contains(&(s.slot, 0)))
            || native.texture_bindings.iter().any(|t| {
                let dimension = match t.dimension {
                    TextureDimension::D2 => DIMENSION_2D,
                    TextureDimension::Cube => DIMENSION_CUBE,
                    _ => return true,
                };
                t.arrayed
                    || t.multisampled
                    || t.sample_kind != TextureSampleKind::Float
                    || !p
                        .textures
                        .iter()
                        .any(|u| u.slot == t.slot && u.dimension == dimension && u.sample_kind == 0)
            })
        {
            return Err("reflected interface differs from Main layout".into());
        }
        p.source = native
            .spirv
            .iter()
            .flat_map(|word| word.to_le_bytes())
            .collect();
        p.entry = native.spirv_entry.as_bytes().to_vec();
        p.language = LANGUAGE_SPIRV;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reuse_checks_the_current_interface_even_on_a_cache_hit() {
        let mut compiler = Compiler::default();
        let mut input = OwnedProgram {
            stage: 0,
            flags: 0,
            language: LANGUAGE_HLSL,
            source: br#"
                struct VSOutput { float4 pos : SV_Position; };
                VSOutput main([[vk::location(3)]] float4 vertex : POSITION) {
                    VSOutput result;
                    result.pos = vertex;
                    return result;
                }
            "#
            .to_vec(),
            entry: b"main".to_vec(),
            buffers: vec![BindingLayoutRecord::uniform(0, 16)],
            textures: vec![],
            samplers: vec![],
            vertex_locations: vec![3],
            threads: [0; 3],
        };
        let mut output = input.clone();
        compiler.lower(&mut output).unwrap();
        assert_eq!(output.language, LANGUAGE_SPIRV);
        assert_eq!(output.source[..4], 0x0723_0203u32.to_le_bytes());
        input.vertex_locations.clear();
        assert!(
            compiler
                .lower(&mut input)
                .unwrap_err()
                .contains("interface")
        );
        assert_eq!(compiler.0.stats().hits, 1);
        assert!(compiler.lower(&mut output).is_err());
    }
}
