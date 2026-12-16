/* Real-GPU Metal check of scene V6 occlusion queries. Headless: it borrows the
 * system default Metal device and a new queue through a synthetic host owner
 * (no SDK owner, window, game data or presentation), draws authored quads into
 * an 8x8 target and checks the slot-ordered sample counts taken after each
 * submission is terminal. Run by tools/check_render_frontend_metal_occlusion.py;
 * not part of CI. */
#ifdef NDEBUG
#undef NDEBUG
#endif
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include "mag_render_native_internal.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static int owner_retain(void *u, uint64_t life) { (void)u; return life == 7 ? 0 : -3; }
static void owner_release(void *u, uint64_t life) { (void)u; (void)life; }
static int owner_begin(void *u, uint64_t life) { (void)u; return life == 7 ? 0 : -3; }
static void owner_end(void *u, uint64_t life) { (void)u; (void)life; }

static const char vertex_msl[] =
    "#include <metal_stdlib>\nusing namespace metal;\n"
    "struct In { float4 position [[attribute(0)]]; };\n"
    "vertex float4 occlusion_vertex(In in [[stage_in]]) { return in.position; }\n";
static const char fragment_msl[] =
    "#include <metal_stdlib>\nusing namespace metal;\n"
    "fragment float4 occlusion_fragment() { return float4(1.0, 0.5, 0.25, 1.0); }\n";

static mag_native_buffer upload(mag_native_device *d, const void *bytes, uint64_t length) {
    mag_native_buffer out = {0};
    mag_native_buffer_desc desc = {sizeof(desc), 1, length, bytes};
    assert(mag_native_buffer_create(d, &desc, &out) == 0);
    return out;
}
/* A quad from x0 to x1 (clip space, full height) at depth z: 4 vertices. */
static void quad(float *v, float x0, float x1, float z) {
    const float corners[4][2] = {{x0, -1}, {x1, -1}, {x1, 1}, {x0, 1}};
    for (int k = 0; k < 4; ++k) {
        v[k * 4 + 0] = corners[k][0];
        v[k * 4 + 1] = corners[k][1];
        v[k * 4 + 2] = z;
        v[k * 4 + 3] = 1;
    }
}
static mag_native_event wait_terminal(mag_native_device *d) {
    mag_native_event event = {.struct_size = sizeof(event), .abi_version = 1};
    for (int attempt = 0; attempt < 20000; ++attempt) {
        uint32_t count = 0;
        assert(mag_native_poll(d, &event, 1, &count) == 0);
        if (count) return event;
        usleep(100);
    }
    assert(!"no terminal event within 2 s");
    return event;
}

int main(void) {
    @autoreleasepool {
        id<MTLDevice> device = MTLCreateSystemDefaultDevice();
        if (!device) { puts("SKIP no Metal device"); return 0; }
        id<MTLCommandQueue> queue = [device newCommandQueue];
        assert(queue);
        MagRenderHostOwner owner = {
            .abi_version = MAG_RENDER_HOST_OWNER_ABI, .struct_size = sizeof(owner), .backend = MAG_RENDER_HOST_METAL,
            .lifetime = 7, .device = (__bridge void *)device, .queue = (__bridge void *)queue,
            .retain = owner_retain, .release = owner_release, .try_begin = owner_begin, .end = owner_end};
        mag_native_device *d = NULL;
        assert(mag_native_create(&owner, &d) == 0 && d);

        mag_native_scene_graphics_desc g = {
            .struct_size = sizeof(g), .abi_version = 1,
            .vertex = {vertex_msl, sizeof(vertex_msl) - 1, "occlusion_vertex", 16, MAG_NATIVE_MSL},
            .fragment = {fragment_msl, sizeof(fragment_msl) - 1, "occlusion_fragment", 18, MAG_NATIVE_MSL},
            .vertex_stride = 16, .color_format = MAG_NATIVE_SCENE_RGBA8, .depth_format = MAG_NATIVE_SCENE_D32,
            .depth_compare = MAG_NATIVE_SCENE_DEPTH_LESS, .depth_write = 1, .blend = MAG_NATIVE_SCENE_OPAQUE};
        mag_native_pipeline pipeline = {0};
        assert(mag_native_scene_graphics_create(d, &g, &pipeline) == 0);

        /* Quads: A full at 0.5, B full at 0.9 (behind A), C left half at 0.2,
         * D full at 0.1, E full at 0.05. */
        float v[5 * 16];
        quad(v + 0, -1, 1, 0.5f);
        quad(v + 16, -1, 1, 0.9f);
        quad(v + 32, -1, 0, 0.2f);
        quad(v + 48, -1, 1, 0.1f);
        quad(v + 64, -1, 1, 0.05f);
        const uint32_t indices[6] = {0, 1, 2, 0, 2, 3};
        mag_native_buffer vertices = upload(d, v, sizeof(v)), index = upload(d, indices, sizeof(indices));
        mag_native_batch_resource resources[2] = {{vertices, MAG_NATIVE_UPLOAD, 0}, {index, MAG_NATIVE_UPLOAD, 0}};
        mag_native_scene_draw draws[5];
        for (int k = 0; k < 5; ++k)
            draws[k] = (mag_native_scene_draw){.pipeline = pipeline, .vertices = vertices, .indices = index,
                .vertex_offset = (uint64_t)k * 64, .vertex_length = 64, .index_length = sizeof(indices), .index_count = 6};
        mag_native_scene_image images[2] = {{MAG_NATIVE_SCENE_RGBA8, 8, 8, 0, {0}}, {MAG_NATIVE_SCENE_D32, 8, 8, 0, {0}}};
        mag_native_scene_pass passes[2] = {
            {.color = {0, MAG_NATIVE_SCENE_CLEAR, MAG_NATIVE_SCENE_STORE, 0, {0, 0, 0, 0}},
             .depth = {1, MAG_NATIVE_SCENE_CLEAR, MAG_NATIVE_SCENE_STORE, 0, {1, 0, 0, 0}}, .draws = draws, .draw_count = 3},
            {.color = {0, MAG_NATIVE_SCENE_LOAD, MAG_NATIVE_SCENE_STORE, 0, {0}},
             .depth = {1, MAG_NATIVE_SCENE_LOAD, MAG_NATIVE_SCENE_STORE, 0, {0}}, .draws = draws + 3, .draw_count = 2}};
        mag_native_scene scene = {.struct_size = sizeof(scene), .abi_version = 1, .resources = resources, .resource_count = 2,
            .image_count = 2, .images = images, .pass_count = 2, .passes = passes, .output_image = 0};
        mag_native_stencil_attachment stencils[2] = {{.image = MAG_NATIVE_SCENE_NONE}, {.image = MAG_NATIVE_SCENE_NONE}};
        /* Slots out of table order on purpose. */
        mag_native_occlusion_query q[5] = {
            {0, 0, 1, 2},  /* A: fully visible, 64 samples */
            {0, 1, 1, 0},  /* B: entirely behind A, 0 */
            {0, 2, 1, 3},  /* C: left half in front, 32 */
            {0, 3, 0, 4},  /* no draws, 0 */
            {1, 0, 2, 1}}; /* D and E together in the next pass, 128 */
        mag_native_scene_v6 v6 = {.struct_size = sizeof(v6), .abi_version = 6,
            .base = {.struct_size = sizeof(v6.base), .abi_version = 5,
                .base = {.struct_size = sizeof(v6.base.base), .abi_version = 4,
                    .base = {.struct_size = sizeof(v6.base.base.base), .abi_version = 3,
                        .base = {sizeof(v6.base.base.base.base), 2, &scene, NULL, 0, 0}},
                    .stencils = stencils, .stencil_count = 2}},
            .queries = q, .query_count = 5, .flags = MAG_NATIVE_OCCLUSION_PRECISE};
        const uint64_t expected[5] = {0, 128, 64, 32, 0};

        mag_native_ticket ticket = {0};
        assert(mag_native_submit_scene_v6(d, &v6, NULL, NULL, &ticket) == 0 && ticket.submission_id);
        uint64_t counts[5] = {0};
        mag_native_event event = wait_terminal(d);
        assert(event.succeeded == 1 && event.ticket.submission_id == ticket.submission_id);
        assert(mag_native_scene_query_results(d, ticket, counts, 4) == MAG_NATIVE_INVALID);
        assert(mag_native_scene_query_results(d, ticket, counts, 5) == 0);
        printf("counts slot0..4 = %llu %llu %llu %llu %llu\n", (unsigned long long)counts[0], (unsigned long long)counts[1],
               (unsigned long long)counts[2], (unsigned long long)counts[3], (unsigned long long)counts[4]);
        assert(!memcmp(counts, expected, sizeof(counts)));
        /* Taken once. */
        assert(mag_native_scene_query_results(d, ticket, counts, 5) == MAG_NATIVE_STALE);

        /* Plain V5 of the same scene holds nothing. */
        mag_native_ticket plain = {0};
        assert(mag_native_submit_scene_v5(d, &v6.base, NULL, NULL, &plain) == 0);
        event = wait_terminal(d);
        assert(event.succeeded == 1 && mag_native_scene_query_results(d, plain, counts, 5) == MAG_NATIVE_STALE);

        /* An empty scissor skips pass 0's draws: its counts stay zero while
         * the second pass still counts. */
        mag_native_viewport viewports[2] = {{0, 0, 8, 8, 0, 1, 0, 0, 0, 0, 7, 0},
                                            {0, 0, 8, 8, 0, 1, 0, 0, 8, 8, 7, 0}};
        v6.base.base.base.viewports = viewports;
        v6.base.base.base.viewport_count = 2;
        assert(mag_native_submit_scene_v6(d, &v6, NULL, NULL, &ticket) == 0);
        event = wait_terminal(d);
        assert(event.succeeded == 1 && mag_native_scene_query_results(d, ticket, counts, 5) == 0);
        printf("skipped-pass counts slot0..4 = %llu %llu %llu %llu %llu\n", (unsigned long long)counts[0], (unsigned long long)counts[1],
               (unsigned long long)counts[2], (unsigned long long)counts[3], (unsigned long long)counts[4]);
        const uint64_t skipped[5] = {0, 128, 0, 0, 0};
        assert(!memcmp(counts, skipped, sizeof(counts)));
        v6.base.base.base.viewports = NULL;
        v6.base.base.base.viewport_count = 0;

        /* Untaken sets are bounded: the oldest is dropped first. */
        mag_native_ticket tickets[MAG_NATIVE_OCCLUSION_HELD + 1];
        for (unsigned k = 0; k < MAG_NATIVE_OCCLUSION_HELD + 1; ++k) {
            assert(mag_native_submit_scene_v6(d, &v6, NULL, NULL, &tickets[k]) == 0);
            event = wait_terminal(d);
            assert(event.succeeded == 1);
        }
        assert(mag_native_scene_query_results(d, tickets[0], counts, 5) == MAG_NATIVE_STALE);
        for (unsigned k = 1; k < MAG_NATIVE_OCCLUSION_HELD + 1; ++k) {
            assert(mag_native_scene_query_results(d, tickets[k], counts, 5) == 0);
            assert(!memcmp(counts, expected, sizeof(counts)));
        }

        /* A malformed table is refused by the common entry before the queue. */
        q[1].first_draw = 0;
        assert(mag_native_submit_scene_v6(d, &v6, NULL, NULL, &ticket) == MAG_NATIVE_INVALID);
        q[1].first_draw = 1;

        /* A reserved position: the counts ride the positioned encoding too. */
        mag_native_ticket reserved = {0};
        assert(mag_native_reserve_scene_v5(d, NULL, 0, &reserved) == 0 && reserved.submission_id);
        assert(mag_native_submit_scene_v6(d, &v6, NULL, NULL, &ticket) == 0);
        assert(ticket.submission_id == reserved.submission_id);
        event = wait_terminal(d);
        assert(event.succeeded == 1 && mag_native_scene_query_results(d, ticket, counts, 5) == 0);
        assert(!memcmp(counts, expected, sizeof(counts)));
        uint64_t chunks[3] = {0};
        assert(mag_native_scene_chunk_stats(d, chunks, 3) == 0);
        printf("reserved encoding: chunked submissions=%llu slots=%llu used=%llu\n", (unsigned long long)chunks[0],
               (unsigned long long)chunks[1], (unsigned long long)chunks[2]);
        if (getenv("MAG_RENDER_MAIN_CHUNKED_COMMIT")) assert(chunks[0] == 1 && chunks[2] == 2);

        assert(mag_native_buffer_release(d, vertices) == 0 && mag_native_buffer_release(d, index) == 0);
        assert(mag_native_pipeline_release(d, pipeline) == 0);
        assert(mag_native_close(d) == 0);
        if (getenv("MAG_RENDER_MAIN_CHUNKED_COMMIT")) {
            /* Chunked: each pass got its own command buffer, every query stayed
             * inside its pass. */
            puts("chunked reserved encoding exercised");
        }
        printf("PASS Metal occlusion queries on %s: exact counts per slot, occluded 0, zero-draw 0, "
               "multi-draw range across passes, skipped pass 0, take once after terminal, bounded holding\n",
               device.name.UTF8String);
    }
    return 0;
}
