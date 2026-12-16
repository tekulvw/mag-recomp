/* Scene V6 occlusion queries through the actual Vulkan encoder, with injected
 * CPU dispatch only: the exact reset/begin/end/copy calls around the draws
 * and render passes, the counts held at the terminal poll and taken once,
 * the precise refusal without the owner fact, and cleanup. No device. */
static char occ_log[512];
static unsigned occ_pools, occ_pools_destroyed, occ_buffers, occ_buffers_destroyed, occ_memory, occ_memory_freed, occ_maps, occ_unmaps;
static VkQueryControlFlags occ_flags;
static uint32_t occ_pool_size;
static VkBuffer occ_copy_target;
static uint64_t occ_mapped[16];
static void occ_note(const char *entry) {
    assert(strlen(occ_log) + strlen(entry) + 2 < sizeof(occ_log));
    if (occ_log[0]) strcat(occ_log, " ");
    strcat(occ_log, entry);
}
#define OCC_POOL ((VkQueryPool)(uintptr_t)7001)
#define OCC_BUFFER ((VkBuffer)(uintptr_t)7002)
#define OCC_MEMORY ((VkDeviceMemory)(uintptr_t)7003)
static VKAPI_ATTR VkResult VKAPI_CALL occ_create_pool(VkDevice d, const VkQueryPoolCreateInfo *i, const VkAllocationCallbacks *a, VkQueryPool *out) {
    (void)d; (void)a; assert(i->queryType == VK_QUERY_TYPE_OCCLUSION && i->queryCount);
    occ_pool_size = i->queryCount; ++occ_pools; *out = OCC_POOL; return VK_SUCCESS;
}
static VKAPI_ATTR void VKAPI_CALL occ_destroy_pool(VkDevice d, VkQueryPool p, const VkAllocationCallbacks *a) { (void)d; (void)a; assert(p == OCC_POOL); ++occ_pools_destroyed; }
static VKAPI_ATTR VkResult VKAPI_CALL occ_create_buffer(VkDevice d, const VkBufferCreateInfo *i, const VkAllocationCallbacks *a, VkBuffer *out) {
    (void)d; (void)a; assert(i->usage == VK_BUFFER_USAGE_TRANSFER_DST_BIT && i->size == (VkDeviceSize)occ_pool_size * 8u && i->size <= sizeof(occ_mapped));
    ++occ_buffers; *out = OCC_BUFFER; return VK_SUCCESS;
}
static VKAPI_ATTR void VKAPI_CALL occ_destroy_buffer(VkDevice d, VkBuffer b, const VkAllocationCallbacks *a) { (void)d; (void)a; assert(b == OCC_BUFFER); ++occ_buffers_destroyed; }
static VKAPI_ATTR void VKAPI_CALL occ_buffer_requirements(VkDevice d, VkBuffer b, VkMemoryRequirements *out) {
    (void)d; assert(b == OCC_BUFFER); *out = (VkMemoryRequirements){sizeof(occ_mapped), 8, 1u << 1}; /* the host type only */
}
static VKAPI_ATTR VkResult VKAPI_CALL occ_allocate(VkDevice d, const VkMemoryAllocateInfo *i, const VkAllocationCallbacks *a, VkDeviceMemory *out) {
    if (!i->memoryTypeIndex) return allocate_memory(d, i, a, out);   /* attachments */
    assert(i->memoryTypeIndex == 1); ++occ_memory; *out = OCC_MEMORY; return VK_SUCCESS;
}
static VKAPI_ATTR void VKAPI_CALL occ_free(VkDevice d, VkDeviceMemory m, const VkAllocationCallbacks *a) {
    if (m != OCC_MEMORY) { free_memory(d, m, a); return; }
    ++occ_memory_freed;
}
static VKAPI_ATTR VkResult VKAPI_CALL occ_bind(VkDevice d, VkBuffer b, VkDeviceMemory m, VkDeviceSize o) { (void)d; assert(b == OCC_BUFFER && m == OCC_MEMORY && !o); return VK_SUCCESS; }
static VKAPI_ATTR VkResult VKAPI_CALL occ_map(VkDevice d, VkDeviceMemory m, VkDeviceSize o, VkDeviceSize n, VkMemoryMapFlags f, void **out) {
    (void)d; (void)n; (void)f; assert(m == OCC_MEMORY && !o); ++occ_maps; *out = occ_mapped; return VK_SUCCESS;
}
static VKAPI_ATTR void VKAPI_CALL occ_unmap(VkDevice d, VkDeviceMemory m) { (void)d; assert(m == OCC_MEMORY); ++occ_unmaps; }
static VKAPI_ATTR void VKAPI_CALL occ_reset(VkCommandBuffer b, VkQueryPool p, uint32_t first, uint32_t n) {
    (void)b; assert(p == OCC_POOL && !first); char e[32]; snprintf(e, sizeof(e), "R%u", n); occ_note(e);
}
static VKAPI_ATTR void VKAPI_CALL occ_begin(VkCommandBuffer b, VkQueryPool p, uint32_t q, VkQueryControlFlags f) {
    (void)b; assert(p == OCC_POOL && f == occ_flags); char e[32]; snprintf(e, sizeof(e), "Q%u", q); occ_note(e);
}
static VKAPI_ATTR void VKAPI_CALL occ_end(VkCommandBuffer b, VkQueryPool p, uint32_t q) {
    (void)b; assert(p == OCC_POOL); char e[32]; snprintf(e, sizeof(e), "q%u", q); occ_note(e);
}
static VKAPI_ATTR void VKAPI_CALL occ_copy(VkCommandBuffer b, VkQueryPool p, uint32_t first, uint32_t n, VkBuffer to, VkDeviceSize offset, VkDeviceSize stride, VkQueryResultFlags f) {
    (void)b; assert(p == OCC_POOL && !first && !offset && stride == 8 && f == (VK_QUERY_RESULT_64_BIT | VK_QUERY_RESULT_WAIT_BIT));
    occ_copy_target = to; char e[32]; snprintf(e, sizeof(e), "C%u", n); occ_note(e);
}
static VKAPI_ATTR void VKAPI_CALL occ_barrier(VkCommandBuffer b, VkPipelineStageFlags a, VkPipelineStageFlags z, VkDependencyFlags f, uint32_t m, const VkMemoryBarrier *mb, uint32_t c, const VkBufferMemoryBarrier *bb, uint32_t n, const VkImageMemoryBarrier *im) {
    (void)b; (void)f; (void)c; (void)bb; (void)n; (void)im;
    if (a == VK_PIPELINE_STAGE_TRANSFER_BIT && z == VK_PIPELINE_STAGE_HOST_BIT && m == 1 &&
        mb[0].srcAccessMask == VK_ACCESS_TRANSFER_WRITE_BIT && mb[0].dstAccessMask == VK_ACCESS_HOST_READ_BIT) occ_note("H");
}
static VKAPI_ATTR void VKAPI_CALL occ_begin_pass(VkCommandBuffer b, const VkRenderPassBeginInfo *i, VkSubpassContents c) { (void)b; (void)i; (void)c; occ_note("P"); }
static VKAPI_ATTR void VKAPI_CALL occ_end_pass(VkCommandBuffer b) { (void)b; occ_note("E"); }
static VKAPI_ATTR void VKAPI_CALL occ_draw(VkCommandBuffer b, uint32_t n, uint32_t i, uint32_t f, int32_t v, uint32_t fi) { (void)b; (void)f; (void)v; (void)fi; assert(n == 3 && i == 1); occ_note("D"); }
static VKAPI_ATTR void VKAPI_CALL occ_descriptors(VkDevice d, uint32_t n, const VkWriteDescriptorSet *w, uint32_t c, const VkCopyDescriptorSet *copy) { (void)d; (void)w; (void)copy; assert(!n && !c); }
static VKAPI_ATTR VkResult VKAPI_CALL occ_queue(VkQueue q, uint32_t n, const VkSubmitInfo *s, VkFence f) { (void)q; (void)f; assert(n == 1 && s->commandBufferCount == 1); occ_note("S"); return VK_SUCCESS; }
static frontend_vk_slot *occ_pending(frontend_vk *c, mag_native_ticket ticket) {
    for (unsigned i = 0; i < 2; ++i)
        if (c->slots[i].occupied && c->slots[i].ticket.submission_id == ticket.submission_id) return &c->slots[i];
    assert(0 && "no pending slot");
    return NULL;
}
static void occ_complete(frontend_vk *c, frontend_vk_slot *slot, mag_native_ticket ticket) {
    mag_native_event events[2]; uint32_t count = 0;
    fence_ready_mask = 1u << (unsigned)(slot - c->slots);
    assert(!poll(c, events, 2, &count) && count == 1 && events[0].ticket.submission_id == ticket.submission_id && events[0].succeeded == 1);
    fence_ready_mask = 0;
}
static void test_vulkan_occlusion_cpu(frontend_vk *c) {
    frontend_vk saved = *c;
    c->vkCreateQueryPool = occ_create_pool; c->vkDestroyQueryPool = occ_destroy_pool; c->vkCmdResetQueryPool = occ_reset;
    c->vkCmdBeginQuery = occ_begin; c->vkCmdEndQuery = occ_end; c->vkCmdCopyQueryPoolResults = occ_copy;
    c->vkCreateBuffer = occ_create_buffer; c->vkDestroyBuffer = occ_destroy_buffer; c->vkGetBufferMemoryRequirements = occ_buffer_requirements;
    c->vkAllocateMemory = occ_allocate; c->vkFreeMemory = occ_free; c->vkBindBufferMemory = occ_bind; c->vkMapMemory = occ_map; c->vkUnmapMemory = occ_unmap;
    c->vkCmdPipelineBarrier = occ_barrier; c->vkCmdBeginRenderPass = occ_begin_pass; c->vkCmdEndRenderPass = occ_end_pass;
    c->vkCmdDrawIndexed = occ_draw; c->vkUpdateDescriptorSets = occ_descriptors; c->vkQueueSubmit = occ_queue;
    c->owner.memory.memoryTypeCount = 2;
    c->owner.memory.memoryTypes[1].propertyFlags = VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT;
    c->occlusion_ok = 1;
    /* Two passes over one colour target: three draws, then one. */
    frontend_vk_buffer vb = {.id = 31, .version = 1, .length = 48, .public_ref = 1, .gpu = (VkBuffer)(uintptr_t)31},
                       ib = {.id = 32, .version = 1, .length = 12, .public_ref = 1, .gpu = (VkBuffer)(uintptr_t)32};
    frontend_vk_buffer *old_buffers = c->buffers; vb.next = &ib; ib.next = old_buffers; c->buffers = &vb;
    frontend_vk_pipeline gp = {.id = 41, .public_ref = 1, .scene = 1, .graphics = 1, .gpu = (VkPipeline)(uintptr_t)41};
    gp.scene_desc = (mag_native_scene_graphics_desc){.struct_size = sizeof(gp.scene_desc), .abi_version = 1, .vertex_stride = 16,
                                                     .color_format = MAG_NATIVE_SCENE_RGBA8, .fragment = {.source_length = 1}};
    frontend_vk_pipeline *old_pipelines = c->pipelines; gp.next = old_pipelines; c->pipelines = &gp;
    mag_native_scene_draw d = {.pipeline = {1, 41}, .vertices = {1, 31, 1}, .indices = {1, 32, 1}, .vertex_length = 48, .index_length = 12, .index_count = 3};
    mag_native_scene_draw draws[4] = {d, d, d, d};
    mag_native_scene_image target = {MAG_NATIVE_SCENE_RGBA8, 4, 4, 0, {0}};
    mag_native_scene_pass passes[2] = {
        {.color = {0, MAG_NATIVE_SCENE_CLEAR, MAG_NATIVE_SCENE_STORE, 0, {.5f, 0, 0, 1}}, .depth = {.image = MAG_NATIVE_SCENE_NONE}, .draws = draws, .draw_count = 3},
        {.color = {0, MAG_NATIVE_SCENE_LOAD, MAG_NATIVE_SCENE_STORE, 0, {0}}, .depth = {.image = MAG_NATIVE_SCENE_NONE}, .draws = draws + 3, .draw_count = 1}};
    mag_native_batch_resource resources[2] = {{{1, 31, 1}, 0, 0}, {{1, 32, 1}, 0, 0}};
    mag_native_scene scene = {.struct_size = sizeof(scene), .abi_version = 1, .resources = resources, .resource_count = 2,
                              .image_count = 1, .images = &target, .pass_count = 2, .passes = passes, .output_image = 0};
    mag_native_stencil_attachment stencils[2] = {{.image = MAG_NATIVE_SCENE_NONE}, {.image = MAG_NATIVE_SCENE_NONE}};
    /* Sorted and disjoint, slots permuted; zero-draw queries inside and at
     * the end of a pass. */
    mag_native_occlusion_query queries[5] = {{0, 0, 2, 1}, {0, 2, 0, 2}, {0, 2, 1, 0}, {1, 0, 1, 3}, {1, 1, 0, 4}};
    mag_native_scene_v6 v6 = {.struct_size = sizeof(v6), .abi_version = 6,
        .base = {.struct_size = sizeof(v6.base), .abi_version = 5,
                 .base = {.struct_size = sizeof(v6.base.base), .abi_version = 4,
                          .base = {.struct_size = sizeof(v6.base.base.base), .abi_version = 3, .base = {sizeof(v6.base.base.base.base), 2, &scene, NULL, 0, 0}},
                          .stencils = stencils, .stencil_count = 2}},
        .queries = queries, .query_count = 5, .flags = MAG_NATIVE_OCCLUSION_PRECISE};
    assert(!mag_native_occlusion_validate(&scene, queries, 5, v6.flags));
    mag_native_ticket ticket = {0};
    /* Precise without the owner's enabled fact (known, not enabled): refused
     * before anything is recorded or allocated. */
    c->known_features = MAG_RENDER_HOST_FEATURE_OCCLUSION_PRECISE; c->enabled_features = 0;
    vk_refusal_begin();
    assert(reported_submit_scene_v6(c, &v6, NULL, NULL, &ticket) == MAG_NATIVE_UNSUPPORTED);
    assert(!occ_log[0] && !occ_pools && !c->slots[0].occupied && !c->slots[1].occupied);
    /* No occlusion entry points on this host: refused the same way. */
    c->enabled_features = MAG_RENDER_HOST_FEATURE_OCCLUSION_PRECISE; c->occlusion_ok = 0;
    assert(submit_scene_v6(c, &v6, NULL, NULL, &ticket) == MAG_NATIVE_UNSUPPORTED && !occ_log[0] && !occ_pools);
    c->occlusion_ok = 1;
    /* A target or frame stays refused, as on V5. */
    mag_native_image some = {1, 1};
    assert(submit_scene_v6(c, &v6, &some, NULL, &ticket) == MAG_NATIVE_UNSUPPORTED && !occ_log[0]);
    /* Precise with the fact: the exact call order around passes and draws. */
    occ_flags = VK_QUERY_CONTROL_PRECISE_BIT;
    assert(submit_scene_v6(c, &v6, NULL, NULL, &ticket) == MAG_NATIVE_OK);
    assert(!strcmp(occ_log, "R5 P Q1 D D q1 Q2 q2 Q0 D q0 E P Q3 D q3 Q4 q4 E C5 H S"));
    frontend_vk_slot *slot = occ_pending(c, ticket);
    assert(slot->occlusion_count == 5 && occ_pools == 1 && occ_pool_size == 5 && occ_copy_target == OCC_BUFFER && occ_maps == 1);
    /* Not terminal yet: nothing is held. */
    uint64_t counts[6] = {0};
    mag_native_event events[2]; uint32_t count = 0;
    fence_ready_mask = 0;
    assert(!poll(c, events, 2, &count) && !count);
    assert(scene_query_results(c, ticket, counts, 5) == MAG_NATIVE_STALE);
    /* The GPU resolved slot-ordered counts; the terminal poll holds them. */
    const uint64_t resolved[5] = {40, 1234, 0, 7, 0};
    memcpy(occ_mapped, resolved, sizeof(resolved));
    occ_complete(c, slot, ticket);
    assert(!slot->occupied && !slot->occlusion_count && c->occlusion_held_count == 1);
    memset(occ_mapped, 0xA5, sizeof(occ_mapped));                           /* copied out at the poll */
    assert(scene_query_results(c, ticket, counts, 4) == MAG_NATIVE_INVALID && c->occlusion_held_count == 1);
    assert(scene_query_results(c, ticket, counts, 5) == MAG_NATIVE_OK && !memcmp(counts, resolved, sizeof(resolved)));
    assert(scene_query_results(c, ticket, counts, 5) == MAG_NATIVE_STALE && !c->occlusion_held_count);
    assert(operations.submit_scene_v6 == reported_submit_scene_v6 && operations.scene_query_results == scene_query_results);
    /* Not precise: no fact needed. An empty scissor skips the draws, but the
     * queries still open and close inside their pass (counting zero). The
     * slot's storage is reused for fewer queries. */
    c->enabled_features = 0; v6.flags = 0; occ_flags = 0; occ_log[0] = 0;
    mag_native_viewport hidden[2] = {{0, 0, 4, 4, 0, 1, 0, 0, 0, 4, 7, 0}, {0, 0, 4, 4, 0, 1, 0, 0, 0, 4, 7, 0}};
    v6.base.base.base.viewports = hidden; v6.base.base.base.viewport_count = 2;
    mag_native_occlusion_query whole[2] = {{0, 0, 3, 1}, {1, 0, 1, 0}};
    v6.queries = whole; v6.query_count = 2;
    assert(submit_scene_v6(c, &v6, NULL, NULL, &ticket) == MAG_NATIVE_OK);
    slot = occ_pending(c, ticket);
    assert(!strcmp(occ_log, "R2 P Q1 q1 E P Q0 q0 E C2 H S"));
    memset(occ_mapped, 0, sizeof(occ_mapped));
    occ_complete(c, slot, ticket);
    assert(scene_query_results(c, ticket, counts, 2) == MAG_NATIVE_OK && !counts[0] && !counts[1]);
    /* One query per draw: the storage grows to hold six. */
    v6.base.base.base.viewports = NULL; v6.base.base.base.viewport_count = 0;
    mag_native_occlusion_query per_draw[6] = {{0, 0, 1, 0}, {0, 1, 1, 1}, {0, 2, 1, 2}, {0, 3, 0, 3}, {1, 0, 1, 4}, {1, 1, 0, 5}};
    v6.queries = per_draw; v6.query_count = 6; occ_log[0] = 0;
    assert(submit_scene_v6(c, &v6, NULL, NULL, &ticket) == MAG_NATIVE_OK);
    slot = occ_pending(c, ticket);
    assert(!strcmp(occ_log, "R6 P Q0 D q0 Q1 D q1 Q2 D q2 Q3 q3 E P Q4 D q4 Q5 q5 E C6 H S"));
    assert(slot->occlusion_capacity == 6 && occ_pool_size == 6);
    occ_complete(c, slot, ticket);
    /* Held sets are bounded: the oldest untaken one is dropped first. */
    frontend_vk_slot fake = {.occlusion_mapped = occ_mapped};
    for (uint64_t n = 0; n < MAG_NATIVE_OCCLUSION_HELD; ++n) {
        fake.ticket = (mag_native_ticket){1, 100 + n}; fake.occlusion_count = 1; occ_mapped[0] = n; occlusion_hold(c, &fake);
    }
    assert(c->occlusion_held_count == MAG_NATIVE_OCCLUSION_HELD);
    assert(scene_query_results(c, ticket, counts, 6) == MAG_NATIVE_STALE);   /* dropped */
    assert(scene_query_results(c, (mag_native_ticket){1, 101}, counts, 1) == MAG_NATIVE_OK && counts[0] == 1);
    occlusion_held_clear(c); assert(!c->occlusion_held_count);
    /* Cleanup: every pool, buffer and memory is released exactly once. */
    for (unsigned i = 0; i < 2; ++i) occlusion_slot_destroy(c, &c->slots[i]);
    assert(occ_pools == occ_pools_destroyed && occ_buffers == occ_buffers_destroyed && occ_memory == occ_memory_freed && occ_maps == occ_unmaps && occ_pools >= 2);
    assert(!c->slots[0].occlusion && !c->slots[1].occlusion && !c->slots[0].occlusion_capacity && !c->slots[1].occlusion_capacity);
    /* Restore the shared fixture context (its dispatch, lists and features). */
    frontend_vk restored = saved;
    restored.next_submission = c->next_submission; restored.allocated_bytes = c->allocated_bytes;
    memcpy(restored.slots, c->slots, sizeof(restored.slots));
    *c = restored;
    puts("PASS Vulkan occlusion queries: reset/begin/end/copy order, precise refusal, held counts taken once, cleanup; CPU dispatch only");
}
