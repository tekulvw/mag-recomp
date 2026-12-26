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
    CHECK(close(narrower.x, 0.94) && close(narrower.aim.target_yaw, std::atan(0.88 * 0.3)));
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
    CHECK(!mag_gun_aim_marker(s, current, 0.46, 2));
    CHECK(!mag_gun_aim_marker(s, current, 0.02, 0));
    for (double bad : {nan_value, 0.0, -1.0, std::numeric_limits<double>::infinity()}) {
        s.tan_half_v = bad;
        CHECK(!mag_gun_aim_marker(s, current, 0.02, 2));
        CHECK(!mag_gun_aim_direction(s, 0.5, 0.5));
    }
    s = initial();
    s.yaw_max = nan_value;
    CHECK(!mag_gun_aim_marker(s, current, 0.02, 2));
    s = initial();
    s.camera_roll = nan_value;
    CHECK(!mag_gun_aim_marker(s, current, 0.02, 2));
}

} // namespace

int main() {
    try {
        projection();
        edges();
        movement();
        states();
        hidden();
    } catch (const std::exception& e) {
        std::fprintf(stderr, "%s\n", e.what());
        return 1;
    }
}
