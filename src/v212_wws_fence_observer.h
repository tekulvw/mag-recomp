#pragma once
/* Call once after lv2_init_syscalls, before guest threads start. Returns 0 when
 * disabled, 1 when installed, -1 when an explicitly enabled guard is rejected. */
int mag_v212_wws_fence_observer_init();
