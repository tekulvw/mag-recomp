/* The host queue orders behind reserve_scene, through the same injected CPU
 * dispatch: which order a device takes, and a reserved batch that the arrival
 * order refuses as expired. A recording order stands in for the host's; no
 * device, driver or queue is executed. */
static int cpu_arrival_offer = MAG_NATIVE_UNSUPPORTED, cpu_reserved_offer = MAG_NATIVE_UNSUPPORTED;
static uint64_t cpu_order_life = 17;
static int cpu_order_result, cpu_order_lease_at_reserve;
static unsigned cpu_order_reserves, cpu_order_submits, cpu_order_abandons;
static uint64_t cpu_order_token;
static int cpu_order_reserve(void *user, uint64_t life, uint64_t *token) {
  assert(user == &cpu_order_life && life == 17 && token);
  cpu_order_lease_at_reserve = owner_active;
  *token = 1000 + ++cpu_order_reserves;
  return 0;
}
static int cpu_order_submit(void *user, uint64_t life, uint64_t token, const void *info, void *fence) {
  assert(user == &cpu_order_life && life == 17);
  assert(!owner_active); /* never under the native lease */
  cpu_order_token = token;
  if (!info) {
    assert(!fence);
    ++cpu_order_abandons;
    return 0;
  }
  const VkSubmitInfo *submit = info;
  assert(fence && submit->sType == VK_STRUCTURE_TYPE_SUBMIT_INFO && submit->commandBufferCount == 1);
  ++cpu_order_submits;
  return cpu_order_result;
}
static MagRenderVulkanQueueOrder cpu_order(void) {
  return (MagRenderVulkanQueueOrder){.abi_version = MAG_RENDER_HOST_QUEUE_ORDER_ABI,
                                     .struct_size = sizeof(MagRenderVulkanQueueOrder),
                                     .lifetime = cpu_order_life,
                                     .userdata = &cpu_order_life,
                                     .reserve = cpu_order_reserve,
                                     .submit = cpu_order_submit};
}
/* The host's providers, which the backend otherwise resolves weakly. */
int mag_render_host_vulkan_queue_order_arrival(MagRenderVulkanQueueOrder *out) {
  assert(out && out->abi_version == MAG_RENDER_HOST_QUEUE_ORDER_ABI && out->struct_size == sizeof(*out));
  if (cpu_arrival_offer) return cpu_arrival_offer;
  *out = cpu_order();
  return 0;
}
int mag_render_host_vulkan_queue_order(MagRenderVulkanQueueOrder *out) {
  assert(out && out->abi_version == MAG_RENDER_HOST_QUEUE_ORDER_ABI && out->struct_size == sizeof(*out));
  if (cpu_reserved_offer) return cpu_reserved_offer;
  *out = cpu_order();
  return 0;
}
static void test_vulkan_arrival_order_cpu(frontend_vk *c) {
  /* Which order a device takes: the arrival order whenever the host offers
   * it (no backend switch), else the reserved order only with its switch. */
  assert(!lookup_env("MAG_RENDER_VULKAN_RESERVED_COMMIT", NULL));
  cpu_arrival_offer = 0;
  queue_order_configure(c, 17);
  assert(c->order_ok && c->order_arrival && c->order.reserve == cpu_order_reserve);
  cpu_arrival_offer = MAG_NATIVE_UNSUPPORTED;
  c->order_ok = c->order_arrival = 0;
  c->order = (MagRenderVulkanQueueOrder){0};
  queue_order_configure(c, 17);
  assert(!c->order_ok && !c->order_arrival);
  cpu_reserved_offer = 0;
  queue_order_configure(c, 17);
  assert(!c->order_ok); /* the reserved order needs its switch */
  assert(!lookup_env("MAG_RENDER_VULKAN_RESERVED_COMMIT", "1"));
  queue_order_configure(c, 17);
  assert(c->order_ok && !c->order_arrival);
  c->order_ok = 0;
  cpu_arrival_offer = 0;
  cpu_order_life = 18; /* another owner lifetime: neither order is taken */
  cpu_reserved_offer = MAG_NATIVE_UNSUPPORTED;
  queue_order_configure(c, 17);
  assert(!c->order_ok && !c->order_arrival && !c->order.reserve);
  cpu_order_life = 17;
  assert(!lookup_env("MAG_RENDER_VULKAN_RESERVED_COMMIT", NULL));
  queue_order_configure(c, 17);
  assert(c->order_ok && c->order_arrival);

  /* A clear-only V5 scene with no imports, committed into reservations. */
  mag_native_scene_image image = {MAG_NATIVE_SCENE_RGBA8, 4, 4, 0, {0}};
  mag_native_scene_pass pass = {
      .color = {0, MAG_NATIVE_SCENE_CLEAR, MAG_NATIVE_SCENE_STORE, 0, {.5f, 0, 0, 1}},
      .depth = {.image = MAG_NATIVE_SCENE_NONE}};
  mag_native_scene scene = {.struct_size = sizeof(scene), .abi_version = 1, .images = &image,
                            .image_count = 1, .passes = &pass, .pass_count = 1, .output_image = 0};
  mag_native_stencil_attachment stencil = {.image = MAG_NATIVE_SCENE_NONE};
  mag_native_scene_v5 desc = {
      .struct_size = sizeof(desc),
      .abi_version = 5,
      .base = {.struct_size = sizeof(desc.base),
               .abi_version = 4,
               .base = {.struct_size = sizeof(desc.base.base),
                        .abi_version = 3,
                        .base = {sizeof(desc.base.base.base), 2, &scene, NULL, 0, 0}},
               .stencils = &stencil,
               .stencil_count = 1}};
  assert(!c->slots[0].occupied && !c->slots[1].occupied && !c->failed);
  const unsigned queues = queue_calls;

  /* Committed: the order submits the batch with its token, off the lease. */
  mag_native_ticket reserved = {0}, ticket = {0};
  assert(reserve_scene(c, NULL, 0, &reserved) == MAG_NATIVE_OK && reserved.submission_id);
  assert(cpu_order_reserves == 1 && cpu_order_lease_at_reserve && c->reserved);
  assert(submit_scene_v5(c, &desc, NULL, NULL, &ticket) == MAG_NATIVE_OK);
  assert(ticket.submission_id == reserved.submission_id && cpu_order_submits == 1 && cpu_order_token == 1001);
  assert(!c->reserved && !c->failed && queue_calls == queues && c->slots[0].occupied);
  slot_release(c, &c->slots[0]);

  /* Expired: the order refuses the batch (its hold ended first). Nothing was
   * submitted: a definite refusal that releases the slot, not a device loss,
   * and the next reservation proceeds. */
  cpu_order_result = MAG_RENDER_HOST_QUEUE_ORDER_EXPIRED;
  mag_native_ticket expired = {0};
  assert(reserve_scene(c, NULL, 0, &reserved) == MAG_NATIVE_OK);
  vk_refusal_begin();
  assert(submit_scene_v5(c, &desc, NULL, NULL, &expired) == MAG_NATIVE_STALE);
  assert(vk_refusal_file && strstr(vk_refusal_file, "mag_render_vulkan_scene.inc"));
  assert(!expired.submission_id && cpu_order_submits == 2 && cpu_order_token == 1002);
  assert(!c->reserved && !c->failed && c->order_expired == 1 && queue_calls == queues);
  assert(!c->slots[0].occupied && !c->slots[1].occupied);
  cpu_order_result = 0;

  /* Abandoned unencoded: the order is told once, with no batch. */
  assert(reserve_scene(c, NULL, 0, &reserved) == MAG_NATIVE_OK);
  assert(abandon_scene_reservation(c) == MAG_NATIVE_OK);
  assert(cpu_order_abandons == 1 && cpu_order_token == 1003 && !c->reserved);
  assert(abandon_scene_reservation(c) == MAG_NATIVE_STALE && cpu_order_abandons == 1);

  /* After the expiry the order still commits. */
  assert(reserve_scene(c, NULL, 0, &reserved) == MAG_NATIVE_OK);
  assert(submit_scene_v5(c, &desc, NULL, NULL, &ticket) == MAG_NATIVE_OK && cpu_order_submits == 3);
  slot_release(c, &c->slots[0]);
  c->order_ok = c->order_arrival = 0;
  c->order = (MagRenderVulkanQueueOrder){0};
  puts("PASS Vulkan host queue orders: arrival order first, reserved order behind its switch, "
       "commit/expired/abandon through the order; CPU dispatch only");
}
