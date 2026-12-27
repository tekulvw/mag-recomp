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

// One poll in the vehicle/emplacement frame. Zero is the gun's rest direction.
// Target, gun, camera and limits all use radians, right and up positive. Convert
// the whole camera basis into the mount frame before extracting its angles.
// For a rigid gun camera at the same update, camera yaw and pitch equal the
// gun's relative yaw and pitch, and camera roll is zero even on a tilted mount.
// Positive roll raises camera right relative to that frame. Negate left/down
// positive readings and corrections, exchanging low and high when negating.
//
// On acquisition seed the target from the gun, baseline the count totals and
// reset push history. Read the last completed gun update and matching camera
// and limits each poll. Before new counts, add the game's vehicle-motion
// correction to the target once per new gun update, excluding steering. Use
// the shortest yaw delta. Never repeat it at present. For an offset target
// under pitch or roll this gun delta is approximate. For exact world hold,
// transform the old target ray through the old mount to world and into the new
// mount instead.
// Drop the state on a gun change, invalid sample or loss of seat, ownership,
// lock, focus or UI eligibility.
struct MagGunAimState {
    bool visible{};
    double target_yaw{}, target_pitch{};
    double camera_yaw{}, camera_pitch{}, camera_roll{};
    double tan_half_h{}, tan_half_v{};
    double yaw_per_count{}, pitch_per_count{}; // includes sensitivity and inversion
    double total_dx{}, total_dy{};
    // Pass both live ends even when equal. A gap < 0.0005 rad on either axis
    // or a full yaw turn means unrestricted. Empty sides mean unknown stops.
    // Yaw arcs can cross the seam (+170 to -170 degrees). Pitch bounds
    // saturate at +/- pi/2.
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

// Inverse projection from picture fractions to mount-relative angles.
std::optional<MagGunAimDirection> mag_gun_aim_direction(const MagGunAimState&, double x, double y) noexcept;

// Same operation for poll and present. Keep the returned aim at poll, discard
// it at present. Only a fresh poll supplies a new time_ns. Process changes of
// motion direction in order if a reversal at a limit must be preserved.
// Radius is a fraction of picture height. Picture aspect is width / height.
std::optional<MagGunAimMarker> mag_gun_aim_marker(MagGunAimState, MagGunAimSample,
                                                  double radius, double picture_aspect) noexcept;
