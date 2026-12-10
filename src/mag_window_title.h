#ifndef MAG_WINDOW_TITLE_H
#define MAG_WINDOW_TITLE_H
/* The game window's default title, shared by every backend (Metal, D3D12, Vulkan, null) and so
 * naming no platform. It names the retail version the engine plays: builds with MAG_RETAIL_V212
 * play 2.12, every other build plays v1.0. PS3_TITLE overrides it at launch. */
#ifdef MAG_RETAIL_V212
#define MAG_WINDOW_TITLE "MAG 2.12"
#else
#define MAG_WINDOW_TITLE "MAG v1.0"
#endif
#endif
