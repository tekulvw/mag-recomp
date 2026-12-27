#pragma once
// Retail 2.12 mounted camera (docs/native-controls.md, 7.5). Poll thread only.
#include "mag_game_controls_aim_marker.h"
#include "mag_game_controls_guest.h"

namespace mag_gun {
class WorldHold {
    // Use left, up, forward throughout so the world and mount have the same
    // handedness. Guest yaw is positive left and pitch positive down.
    struct Vec {
        double x, y, z;
        Vec operator+(Vec v) const { return {x + v.x, y + v.y, z + v.z}; }
        Vec operator*(double s) const { return {x * s, y * s, z * s}; }
        double dot(Vec v) const { return x * v.x + y * v.y + z * v.z; }
        Vec cross(Vec v) const { return {y * v.z - z * v.y, z * v.x - x * v.z, x * v.y - y * v.x}; }
        Vec unit() const { return *this * (1 / std::sqrt(dot(*this))); }
    };

    struct Frame {
        Vec left, up, forward;
        Vec apply(Vec v) const { return left * v.x + up * v.y + forward * v.z; }
        Frame operator*(const Frame& b) const { return {apply(b.left), apply(b.up), apply(b.forward)}; }
        Frame inverse() const {
            return {{left.x, up.x, forward.x}, {left.y, up.y, forward.y}, {left.z, up.z, forward.z}};
        }
        static Frame sight(double yaw, double pitch) {
            const Vec left{std::cos(yaw), 0, -std::sin(yaw)};
            const Vec forward{std::sin(yaw) * std::cos(pitch), -std::sin(pitch), std::cos(yaw) * std::cos(pitch)};
            return {left, forward.cross(left), forward};
        }
    };

    struct Pose {
        Frame relative;
        Vec world;
    };
    std::optional<Pose> previous;
    std::optional<Frame> measured, estimated;
    bool acquired{};
    double fov = 50;

    static std::optional<Vec> axis(MagGuestReads& r, uint32_t address) {
        const auto x = r.f32(address), y = r.f32(address + 4), z = r.f32(address + 8);
        if (!x || !y || !z) return {};
        const Vec v{*x, *y, *z};
        if (!(std::abs(v.dot(v) - 1) < 0.001)) return {};
        return v;
    }

    std::optional<Frame> read_mount(MagGuestReads& r) {
        using namespace mag_guest;
        if (r.u32(GunCameraState) != 2u) return {};
        const auto camera = r.u32(GunCameraPointer);
        if (!camera || !mag_guest_pointer_like(*camera) || r.u32(*camera) != GunCameraVtable) return {};
        const auto degrees = r.f32(GunCameraFov);
        if (degrees && *degrees > 0 && *degrees < 180) fov = *degrees;
        if (!previous) return {};

        // The published axes belong to the *previous* gun reading. Reject
        // blended or shaken views, then take only roll from the camera.
        const auto right = axis(r, GunCameraRight), up = axis(r, GunCameraUp), back = axis(r, GunCameraBack);
        if (!right || !up || !back || std::abs(right->dot(*up)) > 0.001 ||
            std::abs(up->dot(*back)) > 0.001 || std::abs(back->dot(*right)) > 0.001 ||
            right->cross(*up).dot(*back) < 0.998) return {};
        const Vec forward = previous->world;
        if (-back->unit().dot(forward) < 0.999998) return {};
        const Vec left = up->cross(forward).unit();
        // A sudden roll inconsistent with our last prediction is also
        // suspect. Break the pair and let the next clean sample re-anchor.
        if (measured && estimated->apply(previous->relative.left).dot(left) < 0.9994) return {};
        return Frame{left, forward.cross(left), forward} * previous->relative.inverse();
    }

    bool transport(const Frame& mount, const Pose& now, MagGunAimState& s) {
        // Only twist around the current sight is still unobserved. Predict
        // one step of base motion, then align its sight to the measured gun
        // by the shortest rotation. Never extrapolate a previous prediction.
        const auto forecast = measured ? mount * measured->inverse() * mount : mount;
        const auto view = forecast * now.relative;
        const double cosine = view.forward.dot(now.world);
        if (cosine < -0.99) return false;
        const Vec left = (view.left + (view.forward + now.world) *
                          (-view.left.dot(now.world) / (1 + cosine))).unit();
        const Frame current = Frame{left, now.world.cross(left), now.world} * now.relative.inverse();

        // Undo exactly the transform used last poll, including its prediction.
        // This preserves a fixed world ray even when the roll estimate changes.
        const Vec ray = Frame::sight(-s.target_yaw, -s.target_pitch).forward;
        const auto world = estimated.value_or(mount).apply(ray);
        const auto target = current.inverse().apply(world);
        s.target_yaw = std::atan2(-target.x, target.z);
        s.target_pitch = std::atan2(target.y, std::hypot(target.x, target.z));
        measured = mount;
        estimated = current;
        return true;
    }

public:
    void gap() {
        previous.reset();
        measured.reset();
    }

    const char* update(MagGuestReads r, const MagGun& gun, MagGunAimState& s, double aspect) {
        const auto mount = read_mount(r);
        s.tan_half_v = std::tan(fov * Circle / 720);
        s.tan_half_h = s.tan_half_v * aspect;
        s.projection_aspect = aspect;
        s.gun_yaw = s.camera_yaw = -gun.yaw.relative;
        s.gun_pitch = s.camera_pitch = std::clamp(-gun.pitch.relative, -Circle / 4, Circle / 4);
        s.camera_roll = 0;
        const Pose now{Frame::sight(gun.yaw.relative, gun.pitch.relative),
                       Frame::sight(gun.yaw.world, gun.pitch.world).forward};
        const char* source;
        if (!acquired) {
            s.target_yaw = s.gun_yaw;
            s.target_pitch = s.gun_pitch;
            acquired = true;
            source = "seed";
        } else if (mount && transport(*mount, now, s)) {
            source = "camera";
        } else {
            // Retain the last world anchor across shake or a missed poll.
            // Treat the correction as a change of frame so reacquiring
            // the camera removes its approximation, even for a distant lead.
            const auto before = Frame::sight(-s.target_yaw, -s.target_pitch);
            s.target_yaw -= std::remainder(gun.yaw.correction, Circle);
            s.target_pitch -= gun.pitch.correction;
            if (estimated)
                estimated = *estimated * before * Frame::sight(-s.target_yaw, -s.target_pitch).inverse();
            gap();
            source = "correction";
        }
        previous = now;
        return source;
    }
};
}  // namespace mag_gun
