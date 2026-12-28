#pragma once
#include <stdint.h>
typedef uint8_t u8; typedef uint32_t u32; typedef uint64_t u64;
typedef enum { RSX_BE_FMT_NONE, RSX_BE_FMT_R8, RSX_BE_FMT_R8G8, RSX_BE_FMT_R8G8B8A8,
 RSX_BE_FMT_BC1, RSX_BE_FMT_BC2, RSX_BE_FMT_BC3, RSX_BE_FMT_R16, RSX_BE_FMT_R16G16,
 RSX_BE_FMT_R16G16F, RSX_BE_FMT_R16G16B16A16F, RSX_BE_FMT_R32F, RSX_BE_FMT_R32G32B32A32F } rsx_be_format;
#define RSX_BE_CLEAR_DEPTH 0x1u
#define RSX_BE_CLEAR_STENCIL 0x2u
typedef struct rsx_be_render_state { u32 depth_test, depth_write, color_mask, stencil_enable, depth_bounds_test; } rsx_be_render_state;
typedef struct rsx_vertex_layout_plan { u32 mask, stride; u8 count; } rsx_vertex_layout_plan;
typedef struct rsx_be_sampler_desc { u8 wrap_s, wrap_t, wrap_r; } rsx_be_sampler_desc;
typedef enum { RSX_TOPOLOGY_TRIANGLES = 4 } rsx_topology;
typedef struct rsx_draw_backend {
 void *user;
 void (*shutdown)(void*);
 u32 (*color_target_create)(void*,rsx_be_format,u32,u32,const void*,u32);
 void (*color_target_release)(void*,u32);
 void (*color_target_write)(void*,u32,u32,u32,u32,u32,const void*,u32);
 u32 (*depth_target_create)(void*,u32,u32);
 void (*depth_target_release)(void*,u32);
 void (*texture_release)(void*,u32);
 u32 (*surface_view)(void*,u32,u32,u32);
 u32 (*color_snapshot)(void*,u32);
 u32 (*depth_snapshot)(void*,u32,u32,u32);
 u32 (*depth_as_color)(void*,u32,u32,u32,u32);
 u32 (*pipeline_create)(void*,const char*,const char*,const rsx_be_render_state*,const rsx_vertex_layout_plan*,u32,rsx_be_format,u32);
 void (*pipeline_release)(void*,u32);
 void (*bind_pipeline)(void*,u32);
 void (*bind_vs_constants)(void*,const void*,u32);
 void (*bind_vs_constant_rows)(void*,const void*,u32,const u32*);
 int (*rebind_vs_constants)(void*);
 void (*bind_ps_constants)(void*,const void*,u32);
 void (*bind_textures)(void*,const u32*,const rsx_be_sampler_desc*,u32);
 void (*bind_vertex_textures)(void*,const u32*,const rsx_be_sampler_desc*,u32);
 void (*draw)(void*,rsx_topology,const void*,u32,u32,const u32*,u32);
 void (*present)(void*,u32);
 void (*bind_targets)(void*,const u32*,u32,u32);
 void (*set_viewport)(void*,float,float,float,float);
 void (*set_scissor)(void*,u32,u32,u32,u32);
 void (*clear_depth_stencil)(void*,u32,u32,float,u8);
 void (*clear_color_rect)(void*,u32,const float*,u32,u32,u32,u32);
 void (*clear_depth_stencil_rect)(void*,u32,u32,float,u8,u32,u32,u32,u32);
 void (*readback)(void*,u32,u32,u32,u32,u32,void*,u32);
 int (*depth_readback)(void*,u32,u32,u32,u32,u32,float*,u32);
 int (*depth_store_z24)(void*,u32,u32,u32,u8*,u32);
 u32 (*depth_z24_texture)(void*,u32,u32,u32,u32);
 u32 (*depth_z24_view)(void*,u32,u32,u32,u32,u32);
 u32 (*pipeline_create_host)(void*,const char*,const char*,const rsx_be_render_state*,const rsx_vertex_layout_plan*,const u8*,rsx_be_format,u32);
} rsx_draw_backend;
#ifdef __cplusplus
extern "C" {
#endif
void rsx_draw_engine_set_backend(const rsx_draw_backend*);
#ifdef __cplusplus
}
#endif
