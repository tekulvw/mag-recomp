#pragma once
#include <cstdint>
#include <optional>

// Evidence from a continuous full push on one axis. Reset on release or change
// of direction. Travel is the gun's angular travel in radians over that interval.
struct MagGunAimPush {
    int direction{}; // -1, 0 (no full push), +1
    uint64_t duration_ns{};
    double travel{};
};

// One completed poll. Angles are radians, right and up positive. Positive roll
// raises the camera's right axis. Visibility includes seat, ownership, lock,
// focus and UI eligibility. The caller clears it immediately on losing any.
struct MagGunAimState {
    bool visible{};
    double target_yaw{}, target_pitch{};
    double camera_yaw{}, camera_pitch{}, camera_roll{};
    double tan_half_h{}, tan_half_v{};
    double yaw_per_count{}, pitch_per_count{}; // includes sensitivity and inversion
    double total_dx{}, total_dy{};
    // Empty sides are unknown. A yaw span of a full turn is unrestricted.
    // A smaller arc can cross the seam (e.g. +170 to -170 degrees).
    std::optional<double> pitch_min, pitch_max, yaw_min, yaw_max;
    enum { Turning, Arrived, AtStop } state{Turning};
    uint64_t capture_generation{}, time_ns{};

    double gun_yaw{}, gun_pitch{}; // the gun may lag both target and camera
    MagGunAimPush yaw_push{}, pitch_push{};
    double projection_aspect{}; // required only to derive one missing (zero) tangent
};

struct MagGunAimSample {
    double total_dx{}, total_dy{};
    uint64_t capture_generation{}, time_ns{};
};

struct MagGunAimDirection {
    double yaw, pitch;
};

struct MagGunAimMarker {
    double x, y; // fraction of the game picture, origin at top left
    MagGunAimState aim;
};

std::optional<MagGunAimDirection> mag_gun_aim_direction(const MagGunAimState&, double x, double y) noexcept;

// Same operation for poll and present. Keep the returned aim at poll, discard
// it at present. Only a fresh poll supplies a new time_ns. Process changes of
// motion direction in order if a reversal at a limit must be preserved.
// Radius is a fraction of picture height. Picture aspect is width / height.
std::optional<MagGunAimMarker> mag_gun_aim_marker(MagGunAimState, MagGunAimSample,
                                                  double radius, double picture_aspect) noexcept;
