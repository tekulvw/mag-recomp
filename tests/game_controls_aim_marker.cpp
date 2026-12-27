#include "mag_game_controls_aim_marker.h"

#include <cmath>
#include <cstdio>
#include <initializer_list>
#include <limits>
#include <numbers>
#include <stdexcept>

namespace {
constexpr double pi = std::numbers::pi, degree = pi / 180;
constexpr double nan_value = std::numeric_limits<double>::quiet_NaN();
constexpr MagGunAimSample current{120, -90, 7, 1'000'000'000};

#define CHECK(expression) do { if (!(expression)) throw std::runtime_error(#expression); } while (false)

bool close(double a, double b) { return std::abs(a - b) < 1e-10; }

MagGunAimState initial() {
    MagGunAimState s{};
    s.visible = true;
    s.capture_generation = current.capture_generation;
    s.time_ns = current.time_ns;
    s.total_dx = current.total_dx;
    s.total_dy = current.total_dy;
    s.tan_half_h = 1;
    s.tan_half_v = 0.5;
    s.yaw_per_count = 0.01;
    s.pitch_per_count = -0.005;
    return s;
}

MagGunAimSample motion(double dx, double dy) {
    auto m = current;
    m.total_dx += dx;
    m.total_dy += dy;
    return m;
}

MagGunAimMarker marker(MagGunAimState s, MagGunAimSample now = current) {
    return mag_gun_aim_marker(s, now, 0.02, 2).value();
}

void projection() {
    auto s = initial();
    CHECK(close(marker(s).x, 0.5) && close(marker(s).y, 0.5));
    s.target_yaw = std::atan(0.25);
    CHECK(close(marker(s).x, 0.625));
    s.tan_half_h = 0.5;
    CHECK(close(marker(s).x, 0.75));
    s.tan_half_h = 0;
    s.projection_aspect = 1.5;
    CHECK(close(marker(s).x, 0.5 + 0.25 / 1.5));
    s.tan_half_h = 0.75;
    s.tan_half_v = 0;
    s.camera_roll = pi / 2;
    CHECK(close(marker(s).x, 0.5) && close(marker(s).y, 0.75));
    CHECK(!mag_gun_aim_direction(s, -0.01, 0.5));
    CHECK(!mag_gun_aim_direction(s, 0.5, 1.01));
    s.projection_aspect = 0;
    CHECK(!mag_gun_aim_marker(s, current, 0.02, 2));

    s = initial();
    s.camera_yaw = 179 * degree;
    s.camera_pitch = 0.4;
    s.camera_roll = -0.61;
    s.target_pitch = s.camera_pitch;
    s.target_yaw = s.camera_yaw;
    CHECK(close(marker(s).x, 0.5) && close(marker(s).y, 0.5));
    for (double x : {0.06, 0.15, 0.5, 0.8, 0.94}) {
        for (double y : {0.07, 0.25, 0.5, 0.75, 0.93}) {
            const auto d = mag_gun_aim_direction(s, x, y).value();
            s.target_yaw = d.yaw;
            s.target_pitch = d.pitch;
            const auto p = marker(s);
            CHECK(close(p.x, x) && close(p.y, y));
        }
    }
}

// Synthetic mount pose. Rotate Cartesian rays independently of the marker's
// projection so a round trip through the marker alone cannot mask a frame error.
struct Ray {
    double right, up, forward;
};

void rotate(double& x, double& y, double angle) {
    const double next = x * std::cos(angle) - y * std::sin(angle);
    y = x * std::sin(angle) + y * std::cos(angle);
    x = next;
}

struct Mount {
    double yaw, pitch, roll;

    Ray local(Ray v) const {
        rotate(v.forward, v.right, -yaw);
        rotate(v.forward, v.up, -pitch);
        rotate(v.right, v.up, -roll);
        return v;
    }

    Ray world(double azimuth, double elevation) const {
        Ray v{0, 0, 1};
        rotate(v.forward, v.up, elevation);
        rotate(v.forward, v.right, azimuth);
        rotate(v.right, v.up, roll);
        rotate(v.forward, v.up, pitch);
        rotate(v.forward, v.right, yaw);
        return v;
    }
};

void moving_mount() {
    auto s = initial();
    auto now = current;
    // Fixed world aim with no steering. The camera looks along the mount.
    for (auto pose : {Mount{0.15, -0.08, 0.24}, Mount{-0.21, 0.12, -0.32}, Mount{0, 0, 0}}) {
        const Ray gun = pose.local({0, 0, 1});
        const double yaw = std::atan2(gun.right, gun.forward), pitch = std::asin(gun.up);
        s.target_yaw += std::remainder(yaw - s.gun_yaw, 2 * pi);
        s.target_pitch += pitch - s.gun_pitch;
        s.gun_yaw = yaw;
        s.gun_pitch = pitch;
        now.time_ns += 16'000'000;
        s.time_ns = now.time_ns;
        s = marker(s, now).aim;
        const auto present = marker(s, now);
        CHECK(present.aim.state == MagGunAimState::Arrived);
        CHECK(close(present.x, 0.5 + 0.5 * gun.right / gun.forward));
        CHECK(close(present.y, 0.5 - gun.up / gun.forward));
        const auto d = mag_gun_aim_direction(s, present.x, present.y).value();
        const Ray world = pose.world(d.yaw, d.pitch);
        CHECK(close(world.right, 0) && close(world.up, 0) && close(world.forward, 1));
    }

    // Camera rolls with the vehicle. Mouse right stays horizontal on screen
    // even though it also raises the world ray.
    const Mount bank{0, 0, 20 * degree};
    s = initial();
    const auto right = marker(s, motion(10, 0));
    CHECK(right.x > 0.5 && close(right.y, 0.5));
    CHECK(bank.world(right.aim.target_yaw, right.aim.target_pitch).up > 0);

    // Rolling about a forward gun gives zero gun correction, but a target
    // looking to the right needs the whole roll removed from its elevation.
    s.camera_yaw = s.target_yaw = pi / 2;
    s.target_pitch = 14 * degree;
    s.pitch_min = -6 * degree;
    const Ray fixed = Mount{}.world(s.target_yaw, s.target_pitch);
    const Ray local = bank.local(fixed);
    s.target_yaw = std::atan2(local.right, local.forward);
    s.target_pitch = std::asin(local.up);
    CHECK(close(s.target_pitch, *s.pitch_min));
    const auto stop = marker(s, motion(0, 10));
    CHECK(close(stop.aim.target_pitch, -6 * degree) && stop.aim.state == MagGunAimState::AtStop);
    CHECK(close(stop.y, 0.5 + std::tan(6 * degree)));
    CHECK(close(std::asin(bank.world(stop.aim.target_yaw, stop.aim.target_pitch).up), 14 * degree));
}

void edges() {
    auto s = initial();
    CHECK(close(marker(s, motion(0, 900)).y, 0.93));
    CHECK(close(marker(s, motion(0, -900)).y, 0.07));
    CHECK(close(marker(s, motion(-900, 0)).x, 0.06));
    const auto right = marker(s, motion(900, 0));
    CHECK(close(right.x, 0.94));
    CHECK(close(right.aim.target_yaw, std::atan(0.88)));
    CHECK(right.aim.state == MagGunAimState::Turning);
    CHECK(close(marker(right.aim, motion(899, 0)).aim.target_yaw, std::atan(0.88) - 0.01));
    auto zoom = right.aim;
    zoom.tan_half_h = 0.3;
    const auto narrower = marker(zoom, motion(900, 0));
    CHECK(close(narrower.x, 0.94) && close(narrower.aim.target_yaw, right.aim.target_yaw));
    CHECK(close(marker(narrower.aim, motion(899, 0)).aim.target_yaw, std::atan(0.88 * 0.3) - 0.01));
    zoom = narrower.aim;
    zoom.camera_yaw = zoom.target_yaw;
    CHECK(close(marker(zoom, motion(900, 0)).x, 0.5));

    s.target_yaw = -0.75 * pi;
    CHECK(close(marker(s).x, 0.06));
    s.target_yaw = pi;
    CHECK(close(marker(s).x, 0.94));
    s.target_yaw = std::acos(0.03);
    s.camera_roll = pi / 2;
    CHECK(close(marker(s).y, 0.93));
    s.target_yaw = 0.75 * pi;
    s.target_pitch = 0.1;
    const auto behind = marker(s);
    CHECK(behind.x > 0.5 && close(behind.y, 0.93));
    CHECK(close(marker(behind.aim).x, behind.x));
}

void clipping_boundaries() {
    // A wide lens puts the depth cutoff inside the horizontal margins.
    auto s = initial();
    s.tan_half_h = 30;
    s.target_yaw = std::acos(0.05001);
    CHECK(close(marker(s).aim.target_yaw, s.target_yaw));
    s.target_yaw = std::acos(0.04999);
    CHECK(close(marker(s).aim.target_yaw, std::acos(0.05)));

    // Looking straight up, a yaw sweep traces an ellipse. Start on the
    // right edge a quarter degree before its widest point. The sweep exits
    // immediately and re-enters before the first whole degree.
    s = initial();
    s.camera_pitch = pi / 2;
    s.target_yaw = pi / 2 - 0.25 * degree;
    s.target_pitch = std::atan(std::sin(s.target_yaw) / 0.88);
    CHECK(close(marker(s).x, 0.94));
    CHECK(std::abs(marker(s, motion(2, 0)).aim.target_yaw - s.target_yaw) < 1e-8);
    CHECK(marker(s, motion(-2, 0)).x < 0.94);

    // A smaller ellipse stays entirely inside. Only one revolution needs
    // probing even with a huge count total. Keep the actual wrapped endpoint.
    s.target_pitch = pi / 2 - 0.1;
    s.target_yaw = 0;
    const auto sweep = marker(s, motion(1e12, 0));
    CHECK(close(sweep.aim.target_yaw, std::remainder(1e10, 2 * pi)));
    CHECK(close(sweep.aim.target_pitch, s.target_pitch));
}

void splits(MagGunAimState s, double dx, double dy) {
    const auto whole = marker(s, motion(dx, dy));
    for (int i = 0; i <= 100; ++i) {
        const auto poll = marker(s, motion(dx * i / 100, dy * i / 100));
        const auto present = marker(poll.aim, motion(dx, dy));
        CHECK(close(present.x, whole.x) && close(present.y, whole.y));
        CHECK(close(present.aim.target_yaw, whole.aim.target_yaw));
        CHECK(close(present.aim.target_pitch, whole.aim.target_pitch));
        CHECK(present.aim.total_dx == current.total_dx + dx && present.aim.total_dy == current.total_dy + dy);
    }
}

void movement() {
    auto s = initial();
    const auto p = marker(s, motion(2, -3));
    CHECK(close(p.aim.target_yaw, 0.02) && close(p.aim.target_pitch, 0.015));
    splits(s, 12, -10);
    splits(s, 700, 0);
    s.camera_yaw = s.target_yaw = 179 * degree;
    s.camera_pitch = s.target_pitch = 0.3;
    s.camera_roll = 0.4;
    s.yaw_min = -pi;
    s.yaw_max = pi;
    CHECK(close(marker(s, motion(2, 0)).aim.target_yaw, -181 * degree + 0.02));
    splits(s, 30, 15);
    splits(s, 120, -140);
    s.yaw_min = 170 * degree;
    s.yaw_max = -170 * degree;
    splits(s, 90, -120);
    const auto stop = marker(s, motion(50, 0));
    CHECK(close(stop.aim.target_yaw, 190 * degree) && stop.aim.state == MagGunAimState::AtStop);
    CHECK(close(marker(stop.aim, motion(49, 0)).aim.target_yaw, 190 * degree - 0.01));

    s = initial();
    s.pitch_max = 0.12;
    s.yaw_min = -0.07;
    const auto corner = marker(s, motion(-200, -200));
    CHECK(close(corner.aim.target_pitch, 0.12) && close(corner.aim.target_yaw, -0.07));
    CHECK(corner.aim.state == MagGunAimState::AtStop);
    const auto reverse = marker(corner.aim, motion(-199, -199));
    CHECK(close(reverse.aim.target_pitch, 0.115) && close(reverse.aim.target_yaw, -0.06));
    CHECK(reverse.aim.state == MagGunAimState::Turning);

    // Under zoom and roll this sweep hits the bottom before the pitch
    // stop. Looking only at the endpoint would put it back inside.
    s = initial();
    s.tan_half_h = 0.30;
    s.tan_half_v = 0.18;
    s.camera_pitch = -0.07;
    s.camera_roll = 0.29;
    s.target_yaw = 0.325;
    s.target_pitch = -0.14;
    s.pitch_min = -0.27;
    s.yaw_min = -0.6;
    splits(s, -96, 172);
    const auto clipped = marker(s, motion(-96, 172));
    CHECK(close(clipped.y, 0.93));
    CHECK(clipped.aim.target_pitch > *s.pitch_min);
    CHECK(marker(clipped.aim, motion(-95, 170)).y < clipped.y);
}

void free_axes() {
    // A known free axis must neither clamp nor infer a stop from a stalled push.
    for (double gap : {0.0, 0.00049999, -0.00049999}) {
        auto s = initial();
        s.yaw_min = s.pitch_min = 0.0;
        s.yaw_max = s.pitch_max = gap;
        s.yaw_push = {1, 300'000'000, 0};
        s.pitch_push = {-1, 300'000'000, 0};
        CHECK(marker(s).aim.state == MagGunAimState::Arrived);
        const auto moved = marker(s, motion(10, 20)).aim;
        CHECK(close(moved.target_yaw, 0.1) && close(moved.target_pitch, -0.1));
        CHECK(moved.state == MagGunAimState::Turning);
        const auto back = marker(moved, motion(-10, -20)).aim;
        CHECK(close(back.target_yaw, -0.1) && close(back.target_pitch, 0.1));
    }

    auto s = initial();
    s.yaw_min = s.yaw_max = 1.5;
    s.pitch_max = 0.1;
    const auto mixed = marker(s, motion(-5, -30)).aim;
    CHECK(close(mixed.target_yaw, -0.05) && close(mixed.target_pitch, 0.1));
    CHECK(mixed.state == MagGunAimState::AtStop);

    s = initial();
    s.yaw_min = s.pitch_min = 0;
    s.yaw_max = s.pitch_max = 0.0005;
    const auto narrow = marker(s, motion(1, -1)).aim;
    CHECK(close(narrow.target_yaw, 0.0005) && close(narrow.target_pitch, 0.0005));
    CHECK(narrow.state == MagGunAimState::AtStop);

    // Float endpoints on either side of a changing heading can round inward.
    // Cross the would-be high stop, including headings past the yaw seam.
    for (int i = -360; i <= 360; ++i) {
        const float centre = static_cast<float>(i * degree);
        const float half = std::numbers::pi_v<float>;
        s = initial();
        s.yaw_min = centre - half;
        s.yaw_max = centre + half;
        s.camera_yaw = s.target_yaw = s.gun_yaw = *s.yaw_max - 0.01;
        s.yaw_push = {1, 300'000'000, 0};
        const auto crossed = marker(s, motion(2, 0)).aim;
        CHECK(close(crossed.target_yaw, std::remainder(*s.yaw_max + 0.01, 2 * pi)));
        CHECK(crossed.state == MagGunAimState::Turning);
    }
    s = initial();
    // Pin both sides of the float allowance. A larger missing sector is real.
    s.yaw_min = 0;
    s.yaw_max = 2 * pi - 2e-6;
    s.target_yaw = s.camera_yaw = 2 * pi - 0.01;
    CHECK(close(marker(s, motion(2, 0)).aim.target_yaw, 0.01));
    s.yaw_max = 2 * pi - 2.1e-6;
    const auto limited = marker(s, motion(2, 0)).aim;
    CHECK(close(limited.target_yaw, *s.yaw_max) && limited.state == MagGunAimState::AtStop);
}

void stops() {
    auto s = initial();
    s.yaw_min = 170 * degree;
    s.yaw_max = -170 * degree;
    s.target_yaw = s.camera_yaw = -175 * degree;
    s.gun_yaw = 185 * degree;
    const auto inside = marker(s).aim;
    CHECK(close(inside.target_yaw, 185 * degree) && inside.state == MagGunAimState::Arrived);
    const auto left = marker(s, motion(-40, 0)).aim;
    CHECK(close(left.target_yaw, *s.yaw_min) && left.state == MagGunAimState::AtStop);
    CHECK(close(marker(left, motion(-39, 0)).aim.target_yaw, *s.yaw_min + 0.01));
    s.target_yaw = -165 * degree;
    CHECK(close(marker(s).aim.target_yaw, 190 * degree));
    CHECK(close(marker(s, motion(-1, 0)).aim.target_yaw, 190 * degree - 0.01));
    s.target_yaw = 165 * degree;
    CHECK(close(marker(s).aim.target_yaw, 170 * degree));

    for (double sign : {-1., 1.}) {
        s = initial();
        s.pitch_min = -0.13;
        s.pitch_max = 0.13;
        const auto pitch = marker(s, motion(0, -40 * sign)).aim;
        CHECK(close(pitch.target_pitch, sign * 0.13) && pitch.state == MagGunAimState::AtStop);
        CHECK(marker(pitch, motion(0, -39 * sign)).aim.state == MagGunAimState::Turning);
        s.target_pitch = sign * 0.2;
        CHECK(close(marker(s).aim.target_pitch, sign * 0.13));
        // A tighter live stop must rebase the old target before new counts.
        CHECK(close(marker(s, motion(0, sign)).aim.target_pitch, sign * 0.125));

        s.pitch_min = -92 * degree;
        s.pitch_max = 92 * degree;
        s.target_pitch = s.camera_pitch = s.gun_pitch = sign * 85 * degree;
        const auto pole = marker(s, motion(0, -40 * sign)).aim;
        CHECK(close(pole.target_pitch, sign * pi / 2) && pole.state == MagGunAimState::AtStop);
        CHECK(close(marker(pole, motion(0, -39 * sign)).aim.target_pitch, sign * (pi / 2 - 0.005)));
    }
}

void states() {
    auto s = initial();
    s.gun_yaw = 0.5 * degree;
    CHECK(marker(s).aim.state == MagGunAimState::Turning);
    s.gun_yaw = 0.4 * degree;
    s.gun_pitch = 0.4 * degree;
    CHECK(marker(s).aim.state == MagGunAimState::Turning);
    s.gun_pitch = 0;
    s = marker(s).aim;
    CHECK(s.state == MagGunAimState::Arrived);
    s.gun_yaw = 0.8 * degree;
    CHECK(marker(s).aim.state == MagGunAimState::Arrived);
    s.gun_yaw = degree;
    CHECK(marker(s).aim.state == MagGunAimState::Arrived);
    s.gun_yaw = 1.01 * degree;
    s = marker(s).aim;
    CHECK(s.state == MagGunAimState::Turning);
    s.gun_yaw = 0.8 * degree;
    CHECK(marker(s).aim.state == MagGunAimState::Turning);
    s.gun_yaw = -179.8 * degree;
    s.target_yaw = s.camera_yaw = 179.8 * degree;
    CHECK(marker(s).aim.state == MagGunAimState::Arrived);
    s.yaw_push = {-1, 300'000'000, 0};
    CHECK(marker(s).aim.state == MagGunAimState::AtStop);
    s.yaw_push.direction = 1;
    CHECK(marker(s).aim.state == MagGunAimState::Arrived);

    s = initial();
    s.gun_pitch = s.target_pitch = s.camera_pitch = 80 * degree;
    s.target_yaw = 2 * degree;
    CHECK(marker(s).aim.state == MagGunAimState::Arrived);

    s = initial();
    s.target_pitch = -0.1;
    s.pitch_push = {-1, 299'999'999, 0.19 * degree};
    CHECK(marker(s).aim.state == MagGunAimState::Turning);
    ++s.pitch_push.duration_ns;
    CHECK(marker(s).aim.state == MagGunAimState::AtStop);
    s.pitch_push.travel = 0.2 * degree;
    CHECK(marker(s).aim.state == MagGunAimState::Turning);
    s.pitch_push = {1, 400'000'000, 0};
    CHECK(marker(s).aim.state == MagGunAimState::Turning);
    s.pitch_push.direction = -1;
    s.pitch_min = -0.2;
    CHECK(marker(s).aim.state == MagGunAimState::Turning);
    s.yaw_push = {1, 300'000'000, 0};
    s.target_yaw = 0.1;
    CHECK(marker(s).aim.state == MagGunAimState::AtStop);
    s.yaw_min = -pi;
    CHECK(marker(s).aim.state == MagGunAimState::AtStop);
    s.yaw_max = 0.2;
    CHECK(marker(s).aim.state == MagGunAimState::Turning);
    s.yaw_max = pi;
    CHECK(marker(s).aim.state == MagGunAimState::Turning);
}

void hidden() {
    auto s = initial();
    auto now = current;
    now.time_ns += 250'000'000;
    CHECK(marker(s, now).aim.time_ns == s.time_ns);
    ++now.time_ns;
    CHECK(!mag_gun_aim_marker(s, now, 0.02, 2));
    now = current;
    ++now.capture_generation;
    CHECK(!mag_gun_aim_marker(s, now, 0.02, 2));
    --now.capture_generation;
    --now.time_ns;
    CHECK(!mag_gun_aim_marker(s, now, 0.02, 2));
    s.visible = false;
    CHECK(!mag_gun_aim_marker(s, current, 0.02, 2));
    s = initial();
    CHECK(!mag_gun_aim_marker(s, motion(nan_value, 0), 0.02, 2));
    CHECK(!mag_gun_aim_marker(s, current, -0.01, 2));
    CHECK(!mag_gun_aim_marker(s, current, 0.46, 2));
    CHECK(!mag_gun_aim_marker(s, current, 0.02, 0));
    CHECK(!mag_gun_aim_marker(s, current, 0.02, std::numeric_limits<double>::infinity()));
    for (double bad : {nan_value, 0.0, -1.0, std::numeric_limits<double>::infinity()}) {
        s.tan_half_v = bad;
        CHECK(!mag_gun_aim_marker(s, current, 0.02, 2));
        CHECK(!mag_gun_aim_direction(s, 0.5, 0.5));
    }
    s = initial();
    s.yaw_max = nan_value;
    CHECK(!mag_gun_aim_marker(s, current, 0.02, 2));
    s = initial();
    s.pitch_min = 0.0005;
    s.pitch_max = 0;
    CHECK(!mag_gun_aim_marker(s, current, 0.02, 2));
    for (double bad : {nan_value, std::numeric_limits<double>::infinity()}) {
        s = initial();
        s.pitch_max = bad;
        CHECK(!mag_gun_aim_marker(s, current, 0.02, 2));
        s = initial();
        s.pitch_min = -bad;
        CHECK(!mag_gun_aim_marker(s, current, 0.02, 2));
        s = initial();
        s.yaw_max = bad;
        s.yaw_min = 0;
        CHECK(!mag_gun_aim_marker(s, current, 0.02, 2));
    }
    s = initial();
    s.gun_pitch = 91 * degree;
    CHECK(!mag_gun_aim_marker(s, current, 0.02, 2));
    s = initial();
    s.camera_pitch = -91 * degree;
    CHECK(!mag_gun_aim_marker(s, current, 0.02, 2));
    s = initial();
    s.camera_roll = nan_value;
    CHECK(!mag_gun_aim_marker(s, current, 0.02, 2));
}

} // namespace

int main() {
    try {
        projection();
        moving_mount();
        edges();
        clipping_boundaries();
        movement();
        free_axes();
        stops();
        states();
        hidden();
    } catch (const std::exception& e) {
        std::fprintf(stderr, "%s\n", e.what());
        return 1;
    }
}
