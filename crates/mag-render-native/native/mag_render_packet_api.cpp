#include "../../../src/mag_render_scene_packet.h"
#include <cstddef>
#include <stddef.h>
#include "mag_render_occlusion.h"
static_assert(MAG_NATIVE_PROGRAM_STORED_DEPTH_AUX == MAG_RENDER_PROGRAM_STORED_DEPTH_AUX,"aux flag must match both public boundaries");
// The handed-over packet owner record matches the Rust PacketOwner (repr(C)).
static_assert(sizeof(MagRenderPacketOwner) == 8 + 2 * sizeof(void *) &&
                  offsetof(MagRenderPacketOwner, userdata) == 8 &&
                  offsetof(MagRenderPacketOwner, release) == 8 + sizeof(void *),
              "packet owner layout");
extern "C" int mag_native_packet_layout(uint32_t *out, uint32_t words) {
    const uint32_t expected[] = {
        sizeof(MagRenderPacketTextureSlot),
        alignof(MagRenderPacketTextureSlot),
        offsetof(MagRenderPacketTextureSlot, slot),
        offsetof(MagRenderPacketTextureSlot, dimension),
        offsetof(MagRenderPacketTextureSlot, sample_kind),
        offsetof(MagRenderPacketTextureSlot, arrayed),
        offsetof(MagRenderPacketTextureSlot, multisampled),
        offsetof(MagRenderPacketTextureSlot, reserved),
        sizeof(MagRenderPacketSamplerSlot),
        alignof(MagRenderPacketSamplerSlot),
        offsetof(MagRenderPacketSamplerSlot, slot),
        offsetof(MagRenderPacketSamplerSlot, comparison),
        sizeof(MagRenderPacketProgram),
        alignof(MagRenderPacketProgram),
        offsetof(MagRenderPacketProgram, stage),
        offsetof(MagRenderPacketProgram, reserved),
        offsetof(MagRenderPacketProgram, shader),
        offsetof(MagRenderPacketProgram, buffers),
        offsetof(MagRenderPacketProgram, buffer_count),
        offsetof(MagRenderPacketProgram, texture_count),
        offsetof(MagRenderPacketProgram, textures),
        offsetof(MagRenderPacketProgram, samplers),
        offsetof(MagRenderPacketProgram, sampler_count),
        offsetof(MagRenderPacketProgram, vertex_location_count),
        offsetof(MagRenderPacketProgram, vertex_locations),
        offsetof(MagRenderPacketProgram, threads),
        offsetof(MagRenderPacketProgram, reserved1),
        sizeof(MagRenderPacketStencilFace),
        alignof(MagRenderPacketStencilFace),
        offsetof(MagRenderPacketStencilFace, compare),
        offsetof(MagRenderPacketStencilFace, fail),
        offsetof(MagRenderPacketStencilFace, depth_fail),
        offsetof(MagRenderPacketStencilFace, pass),
        offsetof(MagRenderPacketStencilFace, reference),
        offsetof(MagRenderPacketStencilFace, read_mask),
        offsetof(MagRenderPacketStencilFace, write_mask),
        offsetof(MagRenderPacketStencilFace, reserved),
        sizeof(MagRenderPacketRasterState),
        alignof(MagRenderPacketRasterState),
        offsetof(MagRenderPacketRasterState, known_fields),
        offsetof(MagRenderPacketRasterState, unresolved_obligations),
        offsetof(MagRenderPacketRasterState, cull_mode),
        offsetof(MagRenderPacketRasterState, front_face),
        offsetof(MagRenderPacketRasterState, depth_enabled),
        offsetof(MagRenderPacketRasterState, depth_compare),
        offsetof(MagRenderPacketRasterState, depth_write),
        offsetof(MagRenderPacketRasterState, blend_enabled),
        offsetof(MagRenderPacketRasterState, src_rgb),
        offsetof(MagRenderPacketRasterState, dst_rgb),
        offsetof(MagRenderPacketRasterState, rgb_equation),
        offsetof(MagRenderPacketRasterState, src_alpha),
        offsetof(MagRenderPacketRasterState, dst_alpha),
        offsetof(MagRenderPacketRasterState, alpha_equation),
        offsetof(MagRenderPacketRasterState, color_write_mask),
        offsetof(MagRenderPacketRasterState, stencil_enabled),
        offsetof(MagRenderPacketRasterState, blend_constant),
        offsetof(MagRenderPacketRasterState, front_stencil),
        offsetof(MagRenderPacketRasterState, back_stencil),
        offsetof(MagRenderPacketRasterState, depth_bounds_enabled),
        offsetof(MagRenderPacketRasterState, bias_enabled),
        offsetof(MagRenderPacketRasterState, topology),
        offsetof(MagRenderPacketRasterState, samples),
        offsetof(MagRenderPacketRasterState, depth_bounds_min),
        offsetof(MagRenderPacketRasterState, depth_bounds_max),
        offsetof(MagRenderPacketRasterState, bias_constant),
        offsetof(MagRenderPacketRasterState, bias_slope),
        offsetof(MagRenderPacketRasterState, bias_clamp),
        offsetof(MagRenderPacketRasterState, reserved),
        sizeof(MagRenderPacketPipeline),
        alignof(MagRenderPacketPipeline),
        offsetof(MagRenderPacketPipeline, vertex_program),
        offsetof(MagRenderPacketPipeline, fragment_program),
        offsetof(MagRenderPacketPipeline, vertex_stride),
        offsetof(MagRenderPacketPipeline, attribute_count),
        offsetof(MagRenderPacketPipeline, attributes),
        offsetof(MagRenderPacketPipeline, color_format),
        offsetof(MagRenderPacketPipeline, depth_format),
        offsetof(MagRenderPacketPipeline, binding_model),
        offsetof(MagRenderPacketPipeline, reserved),
        offsetof(MagRenderPacketPipeline, textures),
        offsetof(MagRenderPacketPipeline, texture_count),
        offsetof(MagRenderPacketPipeline, reserved1),
        offsetof(MagRenderPacketPipeline, state),
        sizeof(MagRenderPacketBuffer),
        alignof(MagRenderPacketBuffer),
        offsetof(MagRenderPacketBuffer, role),
        offsetof(MagRenderPacketBuffer, reserved),
        offsetof(MagRenderPacketBuffer, bytes),
        offsetof(MagRenderPacketBuffer, length),
        sizeof(MagRenderPacketSubresource),
        alignof(MagRenderPacketSubresource),
        offsetof(MagRenderPacketSubresource, mip),
        offsetof(MagRenderPacketSubresource, layer),
        offsetof(MagRenderPacketSubresource, width),
        offsetof(MagRenderPacketSubresource, height),
        offsetof(MagRenderPacketSubresource, depth),
        offsetof(MagRenderPacketSubresource, row_bytes),
        offsetof(MagRenderPacketSubresource, bytes),
        offsetof(MagRenderPacketSubresource, length),
        sizeof(MagRenderPacketImage),
        alignof(MagRenderPacketImage),
        offsetof(MagRenderPacketImage, format),
        offsetof(MagRenderPacketImage, dimension),
        offsetof(MagRenderPacketImage, width),
        offsetof(MagRenderPacketImage, height),
        offsetof(MagRenderPacketImage, depth),
        offsetof(MagRenderPacketImage, layers),
        offsetof(MagRenderPacketImage, mip_count),
        offsetof(MagRenderPacketImage, samples),
        offsetof(MagRenderPacketImage, subresources),
        offsetof(MagRenderPacketImage, subresource_count),
        offsetof(MagRenderPacketImage, reserved),
        sizeof(MagRenderPacketImageView),
        alignof(MagRenderPacketImageView),
        offsetof(MagRenderPacketImageView, image),
        offsetof(MagRenderPacketImageView, base_mip),
        offsetof(MagRenderPacketImageView, mip_count),
        offsetof(MagRenderPacketImageView, base_layer),
        offsetof(MagRenderPacketImageView, layer_count),
        offsetof(MagRenderPacketImageView, remap),
        offsetof(MagRenderPacketImageView, reserved),
        sizeof(MagRenderPacketSampler),
        alignof(MagRenderPacketSampler),
        offsetof(MagRenderPacketSampler, known_fields),
        offsetof(MagRenderPacketSampler, min_filter),
        offsetof(MagRenderPacketSampler, mag_filter),
        offsetof(MagRenderPacketSampler, mip_filter),
        offsetof(MagRenderPacketSampler, wrap_s),
        offsetof(MagRenderPacketSampler, wrap_t),
        offsetof(MagRenderPacketSampler, wrap_r),
        offsetof(MagRenderPacketSampler, comparison_enabled),
        offsetof(MagRenderPacketSampler, comparison),
        offsetof(MagRenderPacketSampler, lod_min),
        offsetof(MagRenderPacketSampler, lod_max),
        offsetof(MagRenderPacketSampler, lod_bias),
        offsetof(MagRenderPacketSampler, max_anisotropy),
        offsetof(MagRenderPacketSampler, border),
        sizeof(MagRenderPacketBufferUse),
        alignof(MagRenderPacketBufferUse),
        offsetof(MagRenderPacketBufferUse, buffer),
        offsetof(MagRenderPacketBufferUse, reserved),
        offsetof(MagRenderPacketBufferUse, offset),
        offsetof(MagRenderPacketBufferUse, length),
        sizeof(MagRenderPacketBinding),
        alignof(MagRenderPacketBinding),
        offsetof(MagRenderPacketBinding, stage),
        offsetof(MagRenderPacketBinding, slot),
        offsetof(MagRenderPacketBinding, view),
        sizeof(MagRenderPacketTextureUse),
        alignof(MagRenderPacketTextureUse),
        offsetof(MagRenderPacketTextureUse, stage),
        offsetof(MagRenderPacketTextureUse, texture_slot),
        offsetof(MagRenderPacketTextureUse, sampler_slot),
        offsetof(MagRenderPacketTextureUse, view),
        offsetof(MagRenderPacketTextureUse, sampler),
        offsetof(MagRenderPacketTextureUse, reserved),
        sizeof(MagRenderPacketDraw),
        alignof(MagRenderPacketDraw),
        offsetof(MagRenderPacketDraw, source_item),
        offsetof(MagRenderPacketDraw, source_partition),
        offsetof(MagRenderPacketDraw, unresolved_obligations),
        offsetof(MagRenderPacketDraw, pipeline),
        offsetof(MagRenderPacketDraw, index_count),
        offsetof(MagRenderPacketDraw, vertices),
        offsetof(MagRenderPacketDraw, indices),
        offsetof(MagRenderPacketDraw, buffers),
        offsetof(MagRenderPacketDraw, buffer_count),
        offsetof(MagRenderPacketDraw, texture_count),
        offsetof(MagRenderPacketDraw, textures),
        sizeof(MagRenderPacketDispatch),
        alignof(MagRenderPacketDispatch),
        offsetof(MagRenderPacketDispatch, program),
        offsetof(MagRenderPacketDispatch, binding_count),
        offsetof(MagRenderPacketDispatch, bindings),
        offsetof(MagRenderPacketDispatch, groups),
        offsetof(MagRenderPacketDispatch, reserved),
        sizeof(MagRenderPacketPass),
        alignof(MagRenderPacketPass),
        offsetof(MagRenderPacketPass, source),
        offsetof(MagRenderPacketPass, color),
        offsetof(MagRenderPacketPass, depth),
        offsetof(MagRenderPacketPass, draws),
        offsetof(MagRenderPacketPass, draw_count),
        offsetof(MagRenderPacketPass, reserved),
        sizeof(MagRenderPacketItem),
        alignof(MagRenderPacketItem),
        offsetof(MagRenderPacketItem, pass),
        offsetof(MagRenderPacketItem, reserved),
        offsetof(MagRenderPacketItem, source_item),
        offsetof(MagRenderPacketItem, unresolved_obligations),
        sizeof(MagRenderScenePacketDesc),
        alignof(MagRenderScenePacketDesc),
        offsetof(MagRenderScenePacketDesc, abi_version),
        offsetof(MagRenderScenePacketDesc, struct_size),
        offsetof(MagRenderScenePacketDesc, flags),
        offsetof(MagRenderScenePacketDesc, reserved),
        offsetof(MagRenderScenePacketDesc, source),
        offsetof(MagRenderScenePacketDesc, intended_items),
        offsetof(MagRenderScenePacketDesc, programs),
        offsetof(MagRenderScenePacketDesc, program_count),
        offsetof(MagRenderScenePacketDesc, pipeline_count),
        offsetof(MagRenderScenePacketDesc, pipelines),
        offsetof(MagRenderScenePacketDesc, buffers),
        offsetof(MagRenderScenePacketDesc, buffer_count),
        offsetof(MagRenderScenePacketDesc, image_count),
        offsetof(MagRenderScenePacketDesc, images),
        offsetof(MagRenderScenePacketDesc, views),
        offsetof(MagRenderScenePacketDesc, view_count),
        offsetof(MagRenderScenePacketDesc, sampler_count),
        offsetof(MagRenderScenePacketDesc, samplers),
        offsetof(MagRenderScenePacketDesc, dispatches),
        offsetof(MagRenderScenePacketDesc, dispatch_count),
        offsetof(MagRenderScenePacketDesc, pass_count),
        offsetof(MagRenderScenePacketDesc, passes),
        offsetof(MagRenderScenePacketDesc, items),
        offsetof(MagRenderScenePacketDesc, item_count),
        offsetof(MagRenderScenePacketDesc, output_image),
        offsetof(MagRenderScenePacketDesc, target),
        offsetof(MagRenderScenePacketDesc, frame),
    };
    if (!out || words != sizeof(expected) / sizeof(expected[0]))
        return -1;
    for (uint32_t i = 0; i < words; ++i)
        out[i] = expected[i];
    return 0;
}
extern "C" int mag_render_scene_packet_limits(MagRenderScenePacketLimits *out) {
    if (!out)
        return -1;
    *out = {MAG_NATIVE_SCENE_MAX_RESOURCES, MAG_NATIVE_SCENE_MAX_IMAGES, MAG_NATIVE_SCENE_MAX_PASSES,
            MAG_NATIVE_SCENE_MAX_DRAWS, MAG_NATIVE_SCENE_MAX_BYTES};
    return 0;
}

extern "C" int mag_native_packet_v2_layout(uint32_t *out, uint32_t words) {
    const uint32_t expected[] = {sizeof(mag_native_viewport),
                                 alignof(mag_native_viewport),
                                 offsetof(mag_native_viewport, x),
                                 offsetof(mag_native_viewport, y),
                                 offsetof(mag_native_viewport, width),
                                 offsetof(mag_native_viewport, height),
                                 offsetof(mag_native_viewport, min_depth),
                                 offsetof(mag_native_viewport, max_depth),
                                 offsetof(mag_native_viewport, scissor_x),
                                 offsetof(mag_native_viewport, scissor_y),
                                 offsetof(mag_native_viewport, scissor_width),
                                 offsetof(mag_native_viewport, scissor_height),
                                 offsetof(mag_native_viewport, known_fields),
                                 offsetof(mag_native_viewport, reserved),
                                 sizeof(MagRenderScenePacketV2Desc),
                                 alignof(MagRenderScenePacketV2Desc),
                                 offsetof(MagRenderScenePacketV2Desc, abi_version),
                                 offsetof(MagRenderScenePacketV2Desc, struct_size),
                                 offsetof(MagRenderScenePacketV2Desc, base),
                                 offsetof(MagRenderScenePacketV2Desc, viewports),
                                 offsetof(MagRenderScenePacketV2Desc, viewport_count),
                                 offsetof(MagRenderScenePacketV2Desc, reserved),
                                 offsetof(MagRenderScenePacketV2Desc, view_dimensions),
                                 offsetof(MagRenderScenePacketV2Desc, view_dimension_count),
                                 offsetof(MagRenderScenePacketV2Desc, reserved1)};
    if (!out || words != sizeof(expected) / sizeof(expected[0]))
        return -1;
    for (uint32_t i = 0; i < words; ++i) {
        out[i] = expected[i];
    }
    return 0;
}
extern "C" int mag_native_owner_v2_layout(uint32_t *out, uint32_t words) {
    const uint32_t expected[] = {sizeof(MagRenderHostOwnerV2),
                                 alignof(MagRenderHostOwnerV2),
                                 offsetof(MagRenderHostOwnerV2, base),
                                 offsetof(MagRenderHostOwnerV2, known_features),
                                 offsetof(MagRenderHostOwnerV2, enabled_features),
                                 uint32_t(MAG_RENDER_HOST_FEATURE_BC),
                                 uint32_t(MAG_RENDER_HOST_FEATURE_ANISOTROPY),
                                 uint32_t(MAG_RENDER_HOST_FEATURE_DEPTH_BOUNDS),
                                 uint32_t(MAG_RENDER_HOST_FEATURE_OCCLUSION_PRECISE)};
    if (!out || words != sizeof(expected) / sizeof(expected[0]))
        return -1;
    for (uint32_t i = 0; i < words; ++i) {
        out[i] = expected[i];
    }
    return 0;
}

extern "C" int mag_native_packet_v3_layout(uint32_t *out,uint32_t words){
 const uint32_t expected[]={sizeof(MagRenderPacketStencilAttachment),alignof(MagRenderPacketStencilAttachment),offsetof(MagRenderPacketStencilAttachment,image),offsetof(MagRenderPacketStencilAttachment,load),offsetof(MagRenderPacketStencilAttachment,store),offsetof(MagRenderPacketStencilAttachment,clear_value),offsetof(MagRenderPacketStencilAttachment,flags),offsetof(MagRenderPacketStencilAttachment,reserved),
 sizeof(MagRenderScenePacketV3Desc),alignof(MagRenderScenePacketV3Desc),offsetof(MagRenderScenePacketV3Desc,abi_version),offsetof(MagRenderScenePacketV3Desc,struct_size),offsetof(MagRenderScenePacketV3Desc,base),offsetof(MagRenderScenePacketV3Desc,stencils),offsetof(MagRenderScenePacketV3Desc,stencil_count),offsetof(MagRenderScenePacketV3Desc,reserved)};
 if(!out||words!=sizeof(expected)/sizeof(expected[0]))return -1;
 for(uint32_t i=0;i<words;++i){out[i]=expected[i];}
 return 0;
}

extern "C" int mag_native_admission_layout(uint32_t *out,uint32_t words){
 const uint32_t fields[]={sizeof(MagRenderSceneAdmission),alignof(MagRenderSceneAdmission),offsetof(MagRenderSceneAdmission,abi_version),offsetof(MagRenderSceneAdmission,struct_size),offsetof(MagRenderSceneAdmission,worker),offsetof(MagRenderSceneAdmission,token),offsetof(MagRenderSceneAdmission,native_generation),offsetof(MagRenderSceneAdmission,source),offsetof(MagRenderSceneAdmission,intended_items),offsetof(MagRenderSceneAdmission,draws),offsetof(MagRenderSceneAdmission,flags),offsetof(MagRenderSceneAdmission,reserved)};
 if(!out||words!=sizeof(fields)/sizeof(fields[0]))return -1;
 for(uint32_t i=0;i<words;++i){out[i]=fields[i];}return 0;
}
extern "C" int mag_native_packet_import_layout(uint32_t *out,uint32_t words){
 const uint32_t expected[]={sizeof(MagRenderPacketImageRequirement),alignof(MagRenderPacketImageRequirement),offsetof(MagRenderPacketImageRequirement,image),offsetof(MagRenderPacketImageRequirement,required_initialized_planes),offsetof(MagRenderPacketImageRequirement,source_key),sizeof(MagRenderPacketImageBinding),alignof(MagRenderPacketImageBinding),offsetof(MagRenderPacketImageBinding,image),offsetof(MagRenderPacketImageBinding,reserved),offsetof(MagRenderPacketImageBinding,source_key),offsetof(MagRenderPacketImageBinding,host),offsetof(MagRenderPacketImageBinding,validate_planes),MAG_RENDER_PROGRAM_STORED_DEPTH_AUX};
 if(!out||words!=sizeof(expected)/sizeof(expected[0]))return -1;
 for(uint32_t i=0;i<words;++i){out[i]=expected[i];}return 0;
}

static_assert(MAG_RENDER_PACKET_QUERY_PRECISE == MAG_NATIVE_OCCLUSION_PRECISE &&
                  MAG_RENDER_PACKET_MAX_OCCLUSION_QUERIES == MAG_NATIVE_MAX_OCCLUSION_QUERIES &&
                  sizeof(MagRenderPacketOcclusionQuery) == sizeof(mag_native_occlusion_query),
              "packet and native occlusion queries must match");
extern "C" int mag_native_packet_v4_layout(uint32_t *out, uint32_t words) {
    const uint32_t expected[] = {sizeof(MagRenderPacketOcclusionQuery),
                                 alignof(MagRenderPacketOcclusionQuery),
                                 offsetof(MagRenderPacketOcclusionQuery, pass),
                                 offsetof(MagRenderPacketOcclusionQuery, first_draw),
                                 offsetof(MagRenderPacketOcclusionQuery, draw_count),
                                 offsetof(MagRenderPacketOcclusionQuery, slot),
                                 sizeof(MagRenderScenePacketV4Desc),
                                 alignof(MagRenderScenePacketV4Desc),
                                 offsetof(MagRenderScenePacketV4Desc, abi_version),
                                 offsetof(MagRenderScenePacketV4Desc, struct_size),
                                 offsetof(MagRenderScenePacketV4Desc, base),
                                 offsetof(MagRenderScenePacketV4Desc, queries),
                                 offsetof(MagRenderScenePacketV4Desc, query_count),
                                 offsetof(MagRenderScenePacketV4Desc, query_flags),
                                 MAG_RENDER_PACKET_QUERY_PRECISE,
                                 MAG_RENDER_PACKET_MAX_OCCLUSION_QUERIES,
                                 MAG_RENDER_CLIENT_QUERY_RESULTS,
                                 MAG_RENDER_CLIENT_QUERY_LOST};
    if (!out || words != sizeof(expected) / sizeof(expected[0]))
        return -1;
    for (uint32_t i = 0; i < words; ++i)
        out[i] = expected[i];
    return 0;
}

extern "C" int mag_native_packet_v5_layout(uint32_t *out, uint32_t words) {
    const uint32_t expected[] = {sizeof(MagRenderPacketDepthColourStep),
                                 alignof(MagRenderPacketDepthColourStep),
                                 offsetof(MagRenderPacketDepthColourStep, before_pass),
                                 offsetof(MagRenderPacketDepthColourStep, source_image),
                                 offsetof(MagRenderPacketDepthColourStep, target_image),
                                 offsetof(MagRenderPacketDepthColourStep, encoding),
                                 offsetof(MagRenderPacketDepthColourStep, flags),
                                 offsetof(MagRenderPacketDepthColourStep, reserved),
                                 sizeof(MagRenderScenePacketV5Desc),
                                 alignof(MagRenderScenePacketV5Desc),
                                 offsetof(MagRenderScenePacketV5Desc, abi_version),
                                 offsetof(MagRenderScenePacketV5Desc, struct_size),
                                 offsetof(MagRenderScenePacketV5Desc, base),
                                 offsetof(MagRenderScenePacketV5Desc, steps),
                                 offsetof(MagRenderScenePacketV5Desc, step_count),
                                 offsetof(MagRenderScenePacketV5Desc, reserved),
                                 MAG_RENDER_PACKET_DEPTH_COLOUR_PACKED_Z24S8,
                                 MAG_RENDER_PACKET_DEPTH_COLOUR_NORMALISED,
                                 MAG_RENDER_PACKET_COLOUR_SNAPSHOT,
                                 MAG_RENDER_PACKET_MAX_DEPTH_COLOUR_STEPS};
    if (!out || words != sizeof(expected) / sizeof(expected[0]))
        return -1;
    for (uint32_t i = 0; i < words; ++i)
        out[i] = expected[i];
    return 0;
}
