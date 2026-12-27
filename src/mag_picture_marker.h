#pragma once

#include <stdint.h>
#include <cstdlib>
#include <cstring>
#include <optional>

// The lab override also governs later profile applications in this session.
inline std::optional<bool> mag_gun_marker_override() {
    const char* value = std::getenv("MAG_GUN_AIM_MARKER");
    if (!value || !*value) return {};
    return !std::strcmp(value, "1");
}

struct MagPictureMarker {
    float x, y;       // 0..1 inside the picture, origin at top left
    float radius;     // fraction of picture height
    uint32_t style;   // 0 ring, 1 ring with dot, 2 broken ring
    float rgba[4];    // straight colour and opacity, 0..1
    float aspect{};   // displayed picture width / height, zero for unstretched storage
};

// Called on the presenting thread. Return false to hide. Do not block, throw,
// change providers or call the backend. Unsetting waits for a current call to finish.
using MagPictureMarkerProvider = bool (*)(void* user, MagPictureMarker* out);
void mag_picture_marker_set_provider(MagPictureMarkerProvider provider, void* user);
// Settings may open before registration or before a pipeline has been requested.
bool mag_picture_marker_supported();
bool mag_picture_marker_available();
// Storage width / height before display stretch, zero without a usable flip.
double mag_picture_marker_aspect();

struct rsx_draw_backend;
const rsx_draw_backend* mag_picture_marker_backend(const rsx_draw_backend* backend);
extern "C" void mag_picture_marker_set_backend(const rsx_draw_backend* backend);
