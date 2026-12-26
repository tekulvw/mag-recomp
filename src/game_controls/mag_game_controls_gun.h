#pragma once
// Mounted weapon steering (docs/native-controls.md, 7.5). All angles are in radians,
// positive left and down. Only the returned stick uses the controls' right/up convention.
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <limits>
#include <numbers>
#include <optional>

struct MagGunAxis {
    double world{}, relative{}, low{}, high{};
    double speed{}, top{}, ramp{}, push{}, step{}, correction{};
    double skill{1};
};
struct MagGun {
    uint32_t pointer{};
    MagGunAxis yaw, pitch;
    bool inverted{};
};

namespace mag_gun {
constexpr double Circle = 2 * std::numbers::pi;
constexpr double MinStep = 0.0001;

// A stop constrains the travel from here, even when the base moves underneath the gun.
inline double reachable(const MagGunAxis& axis, double delta) {
    if (std::abs(axis.high - axis.low) < 0.0005) return delta;
    return std::clamp(delta, std::min(0.0, axis.low - axis.relative), std::max(0.0, axis.high - axis.relative));
}

// Invert the increasing branch of the speed ceiling, including the small linear term.
inline double push_for_speed(const MagGunAxis& axis, double speed) {
    if (speed >= axis.top) return 1;
    const double base = 0.01 * axis.skill;
    const double quadratic = (axis.top - base) / (0.99 * 0.99);
    const double offset = base / (2 * quadratic);
    return 0.01 - offset + std::sqrt(std::max(0.0, offset * offset + (speed - 0.01 * base) / quadratic));
}

inline double steer_axis(const MagGunAxis& axis, double error, double dt, double remaining) {
    const double distance = std::abs(error);
    if (distance <= MinStep + 1e-9 || dt <= 0) return 0;

    // Leave a little headroom for rounding to a float at the drop threshold.
    // Close a fraction of the gap per second so that separate mouse counts at low
    // speed don't repeatedly centre the stick. Finish with a step the gun will keep.
    double step = std::max(MinStep * 1.01, distance * -std::expm1(-dt / 0.032));
    // Near a deadline, leave enough speed to cover the gap even while slowing
    // linearly to rest. The one-tick ceiling below still bounds the last push.
    step = std::max(step, distance * (2 * dt / std::max(dt, remaining)));
    if (distance - step < MinStep) step = distance;
    const double speed = std::min(axis.top, step / dt);
    const double current = axis.push * error > 0 ? std::abs(axis.speed) : 0;
    // The push must allow both the speed and the acceleration to reach it. Even
    // with a start kick, the instantaneous ceiling must not let us pass the goal.
    const double ramp_push = (speed - current) / (axis.ramp * dt);
    const double push = std::min(push_for_speed(axis, distance / dt),
                                 std::max(push_for_speed(axis, speed), ramp_push));
    return std::copysign(push, -error);
}

struct Direction { double yaw{}, pitch{}; };
struct Stick { double x{}, y{}; };

struct TimeLeft {
    double yaw = std::numeric_limits<double>::infinity();
    double pitch = std::numeric_limits<double>::infinity();
};

inline Stick steer(const MagGun& gun, Direction wanted, double dt, TimeLeft remaining = {}) {
    const double yaw = reachable(gun.yaw, std::remainder(wanted.yaw - gun.yaw.world, Circle));
    const double pitch = reachable(gun.pitch, wanted.pitch - gun.pitch.world);
    return {steer_axis(gun.yaw, yaw, dt, remaining.yaw),
            steer_axis(gun.pitch, pitch, dt, remaining.pitch) * (gun.inverted ? -1 : 1)};
}

// Policy for an invisible target. Clamp before storing it so even a single count
// back from a stop or from the lead limit moves the target away from that limit.
struct Target {
    static constexpr uint64_t Lifetime = 250'000'000;
    static constexpr double Seconds = Lifetime / 1e9;
    struct Axis {
        double world{};
        std::optional<uint64_t> last_motion;
        double time_left(uint64_t now) const {
            return last_motion ? Seconds - (now - *last_motion) / 1e9 : 0;
        }
        double move(const MagGunAxis& axis, double counts_angle, uint64_t now, bool yaw) {
            // A long poll can contain movement throughout the interval.
            if (!counts_angle && last_motion && now - *last_motion >= Lifetime) last_motion.reset();
            if (!last_motion) world = axis.world;
            if (counts_angle != 0) last_motion = now;
            const double old = world - axis.world;
            const double delta = (yaw ? std::remainder(old, Circle) : old) - counts_angle;
            const double lead = Seconds * axis.top;
            world = axis.world + reachable(axis, std::clamp(delta, -lead, lead));
            if (yaw) world = std::remainder(world, Circle);
            else world = std::clamp(world, -Circle / 4, Circle / 4);
            return world;
        }
    };
    Axis yaw, pitch;
    TimeLeft time_left(uint64_t now) const {
        return {yaw.time_left(now), pitch.time_left(now)};
    }
    Direction move(const MagGun& gun, double right, double up, uint64_t now) {
        return {yaw.move(gun.yaw, right, now, true), pitch.move(gun.pitch, up, now, false)};
    }
};

// A zero reading just after a push can mean the sample is one tick behind.
// In that case one push is still missing from each measured pose. Estimate
// only that step, never integrating a prediction into the next measurement.
struct AxisFeedback {
    bool missed{}, delayed{};

    void observe(const MagGunAxis& axis, double stick, Target::Axis& target) {
        const bool idle = !axis.push && !axis.speed;
        if (idle) {
            if (stick && missed) target = {};
            delayed = stick && !missed;
        }
        missed = idle && stick;
    }

    void predict(MagGunAxis& axis, double input, double dt) const {
        if (!delayed) return;
        const double p = std::abs(input);
        const double base = 0.01 * axis.skill;
        const double scaled = (p - 0.01) / 0.99;
        const double ceiling = base * p + (axis.top - base) * scaled * scaled;
        const double start = input * axis.push > 0 ? std::abs(axis.speed) : 0.01;
        axis.speed = p ? std::min(ceiling, start + axis.ramp * p * dt) : 0;
        axis.push = input;
        const double distance = axis.speed * dt;
        if (distance < MinStep) return;
        const double step = reachable(axis, std::copysign(distance, input));
        axis.world += step;
        axis.relative += step;
    }
};

struct PitchDirection {
    std::optional<bool> observed;
    bool contradicted{};

    bool check(const MagGun& gun, double stick) {
        // Positive stick is up, positive gun input is down unless inverted.
        const double push = gun.pitch.push;
        const bool inverted = stick * push > 0;
        const bool mismatch = std::abs(stick) >= 0.05 && std::abs(push) >= 0.05 &&
                              inverted != observed.value_or(gun.inverted);
        if (mismatch && contradicted) {
            observed = inverted;
            contradicted = false;
            return true;
        }
        contradicted = mismatch;
        return false;
    }
};
}  // namespace mag_gun
