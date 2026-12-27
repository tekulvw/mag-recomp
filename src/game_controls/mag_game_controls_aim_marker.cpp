#include "mag_game_controls_aim_marker.h"

#include <algorithm>
#include <cmath>
#include <numbers>

namespace {
constexpr double pi = std::numbers::pi;
constexpr double degree = pi / 180;
constexpr double epsilon = 1e-12;

double wrap(double yaw) {
    return std::remainder(yaw, 2 * pi);
}

struct Ray {
    double right, up, forward;
};

struct View {
    double yaw, cp, sp, cr, sr, h, v;

    Ray project(MagGunAimDirection d) const {
        const double a = d.yaw - yaw, t = std::cos(d.pitch);
        const double right = t * std::sin(a), ahead = t * std::cos(a);
        const double up = std::sin(d.pitch) * cp - ahead * sp;
        return {(right * cr + up * sr) / h, (up * cr - right * sr) / v,
                ahead * cp + std::sin(d.pitch) * sp};
    }

    // Inverse on the plane one unit ahead. Coordinates here are centred,
    // positive up, in units of half the picture width and height.
    MagGunAimDirection direction(double x, double y) const {
        const double right = x * h * cr - y * v * sr, up = y * v * cr + x * h * sr;
        const double ahead = cp - up * sp;
        return {wrap(yaw + std::atan2(right, ahead)), std::atan2(sp + up * cp, std::hypot(right, ahead))};
    }
};

std::optional<View> view_of(const MagGunAimState& s) {
    double h = s.tan_half_h, v = s.tan_half_v;
    if (s.projection_aspect > 0 && std::isfinite(s.projection_aspect)) {
        if (h == 0) h = v * s.projection_aspect;
        if (v == 0) v = h / s.projection_aspect;
    }
    if (!(h > 0 && v > 0) || !std::isfinite(h) || !std::isfinite(v) ||
        !std::isfinite(s.camera_yaw) || !std::isfinite(s.camera_roll) || !(std::abs(s.camera_pitch) <= pi / 2))
        return {};
    return View{wrap(s.camera_yaw), std::cos(s.camera_pitch), std::sin(s.camera_pitch),
                std::cos(s.camera_roll), std::sin(s.camera_roll), h, v};
}

struct SafePicture {
    View view;
    double w, h;

    bool inside(Ray r) const {
        return r.forward > 0.05 && std::abs(r.right) <= w * r.forward + epsilon &&
               std::abs(r.up) <= h * r.forward + epsilon;
    }

    MagGunAimDirection clip(MagGunAimDirection from, MagGunAimDirection to) const {
        const double a = to.yaw - from.yaw, b = to.pitch - from.pitch;
        const double span = std::max(std::abs(a), std::abs(b));
        if (span == 0) return to;
        auto move = [&](double t) { return MagGunAimDirection{from.yaw + t * a, from.pitch + t * b}; };
        // Bracket the first exit, even on a sweep that would wrap back
        // into view. Probe just ahead when already against an edge.
        const double end = span > 2 * pi ? 2 * pi / span : 1;
        const auto origin = view.project(from);
        const bool on_edge = std::abs(origin.right) >= w * origin.forward - epsilon ||
                             std::abs(origin.up) >= h * origin.forward - epsilon;
        double step = (on_edge ? 1e-6 : degree) / span;
        double lo = 0;
        while (lo < end) {
            double hi = std::min(end, lo + step);
            if (inside(view.project(move(hi)))) {
                lo = hi;
                step = degree / span;
                continue;
            }
            for (int i = 0; i < 45; ++i) {
                const double mid = (lo + hi) / 2;
                if (inside(view.project(move(mid)))) lo = mid;
                else hi = mid;
            }
            return move(lo);
        }
        return to;
    }
};

enum class Axis { Yaw, Pitch };

struct Limits {
    std::optional<double> low, high;
    bool unrestricted{};

    bool normalize(Axis axis) {
        if ((low && !std::isfinite(*low)) || (high && !std::isfinite(*high))) return false;
        if (low && high) {
            // Decode the live pair before unwrapping yaw or clipping pitch.
            // Allow for float rounding at both ends of a turn centred up to +/- 2 pi.
            constexpr double turn_tolerance = 2e-6;
            const double span = *high - *low;
            if (std::abs(span) < 0.0005 || (axis == Axis::Yaw && span >= 2 * pi - turn_tolerance)) {
                unrestricted = true;
                low.reset();
                high.reset();
                return true;
            }
            if (axis == Axis::Yaw && span < 0) *high += 2 * pi;
            if (*low > *high) return false;
        }
        if (axis == Axis::Pitch) {
            if (low) *low = std::clamp(*low, -pi / 2, pi / 2);
            if (high) *high = std::clamp(*high, -pi / 2, pi / 2);
        }
        return true;
    }

    double clamp(double a) const {
        if (low && a < *low) return *low;
        if (high && a > *high) return *high;
        return a;
    }

    bool stopped(double target, double error, MagGunAimPush push) const {
        if (unrestricted) return false;
        if ((low && target <= *low + epsilon) || (high && target >= *high - epsilon)) return true;
        const bool unknown = (push.direction == 1 && !high) || (push.direction == -1 && !low);
        return unknown && push.direction * error > 0 && push.duration_ns >= 300'000'000 &&
               std::abs(push.travel) < 0.2 * degree;
    }
};

void classify(MagGunAimState& s, const Limits& yaw, const Limits& pitch) {
    const double a = wrap(s.target_yaw - s.gun_yaw), p = s.target_pitch - s.gun_pitch;
    if (yaw.stopped(s.target_yaw, a, s.yaw_push) || pitch.stopped(s.target_pitch, p, s.pitch_push)) {
        s.state = MagGunAimState::AtStop;
        return;
    }
    // Angular separation on the sphere, including across the yaw seam.
    const double hav = std::pow(std::sin(p / 2), 2) +
                       std::cos(s.target_pitch) * std::cos(s.gun_pitch) * std::pow(std::sin(a / 2), 2);
    if (hav < std::pow(std::sin(0.25 * degree), 2)) s.state = MagGunAimState::Arrived;
    else if (s.state != MagGunAimState::Arrived || hav > std::pow(std::sin(0.5 * degree), 2))
        s.state = MagGunAimState::Turning;
}
} // namespace

std::optional<MagGunAimDirection> mag_gun_aim_direction(const MagGunAimState& s, double x, double y) noexcept {
    const auto view = view_of(s);
    if (!view || !(x >= 0 && x <= 1 && y >= 0 && y <= 1)) return {};
    return view->direction(2 * x - 1, 1 - 2 * y);
}

std::optional<MagGunAimMarker> mag_gun_aim_marker(MagGunAimState s, MagGunAimSample now,
                                                  double radius, double picture_aspect) noexcept {
    if (!s.visible || now.capture_generation != s.capture_generation || now.time_ns < s.time_ns ||
        now.time_ns - s.time_ns > 250'000'000) return {};
    const auto view = view_of(s);
    const double dx = (now.total_dx - s.total_dx) * s.yaw_per_count;
    const double dy = (now.total_dy - s.total_dy) * s.pitch_per_count;
    if (!view || !std::isfinite(dx) || !std::isfinite(dy) || !std::isfinite(s.target_yaw) ||
        !std::isfinite(s.target_pitch) || !std::isfinite(s.gun_yaw) || !(std::abs(s.gun_pitch) <= pi / 2) ||
        !(picture_aspect > 0 && std::isfinite(picture_aspect)) || !(radius >= 0)) return {};
    const double w = 0.9 - 2 * radius / picture_aspect, h = 0.9 - 2 * radius;
    if (!(w > 0 && h > 0)) return {};

    Limits yaw{s.yaw_min, s.yaw_max}, pitch{s.pitch_min, s.pitch_max};
    if (!yaw.normalize(Axis::Yaw) || !pitch.normalize(Axis::Pitch)) return {};
    // Keep a limited arc continuous even if its ends straddle +/- pi.
    auto bounded = [&](MagGunAimDirection d) {
        if (yaw.low && yaw.high) {
            const double mid = (*yaw.low + *yaw.high) / 2;
            d.yaw = mid + wrap(d.yaw - mid);
        }
        return MagGunAimDirection{yaw.clamp(d.yaw), pitch.clamp(std::clamp(d.pitch, -pi / 2, pi / 2))};
    };
    const SafePicture picture{*view, w, h};

    // A narrower view can put a pending aim beyond the margin. Draw at
    // the edge but keep steering to the original direction until new input.
    const auto held = bounded({s.target_yaw, s.target_pitch});
    auto start = held;
    Ray r = view->project(start);
    const bool keep_direction = dx == 0 && dy == 0 && r.forward > 0.05;
    if (!picture.inside(r)) {
        double scale = std::max(std::abs(r.right) / w, std::abs(r.up) / h);
        if (r.forward <= 0.05 && scale < epsilon) {
            // Exactly opposite has no unique edge. Choose camera right.
            r.right = w;
            r.up = 0;
            scale = 1;
        }
        if (!(scale > 0 && std::isfinite(scale))) return {};
        start = bounded(view->direction(r.right / scale, r.up / scale));
        // A mechanical stop may have pushed the inverse projection outside
        // another edge. Approach it from the closest allowed camera direction.
        if (!picture.inside(view->project(start))) {
            const auto centre = bounded({s.camera_yaw, s.camera_pitch});
            if (!picture.inside(view->project(centre))) return {};
            start = picture.clip(centre, start);
        }
    }

    // Split at each mechanical stop. A diagonal can leave the picture
    // before one axis stops and re-enter it as the other keeps moving.
    const auto finish = MagGunAimDirection{yaw.clamp(start.yaw + dx),
        pitch.clamp(std::clamp(start.pitch + dy, -pi / 2, pi / 2))};
    const double tx = dx == 0 ? 1 : std::clamp((finish.yaw - start.yaw) / dx, 0.0, 1.0);
    const double ty = dy == 0 ? 1 : std::clamp((finish.pitch - start.pitch) / dy, 0.0, 1.0);
    const MagGunAimDirection bend{tx <= ty ? finish.yaw : start.yaw + ty * dx,
                                  ty <= tx ? finish.pitch : start.pitch + tx * dy};
    auto target = picture.clip(start, bend);
    if (target.yaw == bend.yaw && target.pitch == bend.pitch)
        target = picture.clip(bend, finish);
    r = view->project(target);
    if (!picture.inside(r)) return {};
    if (keep_direction) target = held;
    s.target_yaw = yaw.low || yaw.high ? target.yaw : wrap(target.yaw);
    s.target_pitch = target.pitch;
    s.total_dx = now.total_dx;
    s.total_dy = now.total_dy;
    classify(s, yaw, pitch);
    // Keep the tolerance used for angular round trips out of the final margins.
    const double x = 0.5 + 0.5 * std::clamp(r.right / r.forward, -w, w);
    const double y = 0.5 - 0.5 * std::clamp(r.up / r.forward, -h, h);
    return MagGunAimMarker{x, y, s};
}
