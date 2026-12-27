#pragma once

#include <math.h>

#define MAG_FOV_DEFAULT 55
#define MAG_FOV_MAX 75
#ifdef MAG_RETAIL_V212
#define MAG_FOV_SUPPORTED 1
#else
#define MAG_FOV_SUPPORTED 0
#endif

/* Convert a full angle in degrees to a half angle in radians. */
static inline double mag_fov_half_radians(double degrees) {
    return degrees * (3.14159265358979323846 / 360.0);
}

static inline int mag_fov_horizontal_degrees(int vertical) {
    return (int)(atan(tan(mag_fov_half_radians(vertical)) * (16.0 / 9.0)) /
                 mag_fov_half_radians(1.0) + 0.5);
}

#ifdef __cplusplus
#include <string_view>
namespace mag {
inline int parse_fov(std::string_view value) {
    if (value.size() != 2 || value.find_first_not_of("0123456789") != value.npos)
        return 0;
    const int degrees = (value[0] - '0') * 10 + (value[1] - '0');
    return degrees >= MAG_FOV_DEFAULT && degrees <= MAG_FOV_MAX ? degrees : 0;
}
}
#endif
