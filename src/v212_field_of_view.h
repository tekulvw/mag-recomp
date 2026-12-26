#pragma once

#include "mag_field_of_view.h"
#include <cmath>

namespace mag {
// See docs/field-of-view.md. Keep the input in PPU register precision, including
// on the bypass paths. The game handles storage in the camera's own format.
inline double map_vertical_fov(double angle, int setting) {
    if (setting <= MAG_FOV_DEFAULT || setting > MAG_FOV_MAX || angle <= 40.0 || !std::isfinite(angle))
        return angle;
    if (angle >= 100.0) return 100.0;
    const double scale = std::tan(mag_fov_half_radians(setting)) /
                         std::tan(mag_fov_half_radians(MAG_FOV_DEFAULT));
    const double blend = angle >= 50.0 ? 1.0 : (angle - 40.0) / 10.0;
    const double slope = std::tan(mag_fov_half_radians(angle)) * (1.0 + blend * (scale - 1.0));
    return std::fmin(100.0, std::atan(slope) / mag_fov_half_radians(1.0));
}

void install_v212_fov(const char* value);
}
