#pragma once
// Retail 2.12 only. One update-thread target, with a read-only snapshot for
// presentation. See docs/native-controls.md 7.5.
#include "mag_game_controls_gun_camera.h"
#include "mag_picture_marker.h"
#include <cstdio>
#include <mutex>

namespace mag_gun {
class GunMarker {
    static constexpr MagPictureMarker Ring{0, 0, 0.022f, 0, {0.94f, 0.95f, 0.96f, 0.92f}};

    // A stationary reading away from an end stop can mean the gun was
    // disabled. Time only sustained pushes and restart on actual progress.
    struct Stall {
        int direction{};
        uint64_t since{};
        bool stuck(double push, double motion, uint64_t previous, uint64_t now) {
            const int sign = std::abs(push) < 0.05 ? 0 : push > 0 ? 1 : -1;
            if (sign != direction) since = previous;
            if (!sign || std::abs(motion) >= MinStep / 2) since = now;
            direction = sign;
            return sign && now - since >= 1'000'000'000;
        }
    };
    struct Turn {
        MagGunIdentity identity;
        MagGunSkills skills;
        uint32_t state{};
        uint8_t state_id{};
        uint64_t poll{}, last_picture_ns{};
        bool gap{};
        WorldHold hold;
        MagGunAimState aim;
        Stick push;
        PitchDirection direction;
        Stall yaw, pitch;
    } turn;

    std::mutex mutex;
    MagGunAimState published;

    void publish(const MagGunAimState& aim) {
        std::lock_guard lock(mutex);
        published = aim;
    }

public:
    void clear() {
        if (!turn.poll) return;
        turn = {};
        publish({});
    }
    uint64_t poll() const { return turn.poll; }
    Stick stick() const { return turn.push; }

    bool present(MagPictureMarker& out, uint64_t now) noexcept {
        MagGunAimState aim;
        {
            std::unique_lock lock(mutex, std::try_to_lock);
            if (!lock || !published.visible) return false;
            aim = published;
        }
        const auto total = mag::mag_controls_try_mouse_total();
        if (!total) return false;
        // A resize can precede the next poll. The wrapper has already
        // published the aspect of this flip, including any render scale.
        const double aspect = mag_picture_marker_aspect();
        aim.tan_half_h = aim.tan_half_v * aspect;
        const auto marker = mag_gun_aim_marker(aim, {total->total_dx, total->total_dy,
            total->capture_generation, now}, Ring.radius, aspect);
        if (!marker) return false;
        out = Ring;
        out.x = float(marker->x);
        out.y = float(marker->y);
        out.style = marker->aim.state;
        return true;
    }

    // Return true on a confirmed pitch sign correction.
    bool update(const MagGameControlsGuest& guest, const MagGuestOwner& owner,
                const mag::HostInputFrame& frame, const mag::MouseLookSettings& mouse,
                uint64_t poll, uint64_t now, double dt, bool trace) {
        if (!mag_picture_marker_available()) {
            clear();
            return false;
        }
        MagGunIdentity id;
        auto skills = turn.skills;
        const auto gun = guest.gun(mag_guest::GunHandler, skills, &id);
        const bool same = id.pointer && id == turn.identity && owner.state == turn.state &&
                          owner.state_id == turn.state_id && frame.capture_generation == turn.aim.capture_generation;
        if (same && turn.poll == poll) return false;
        if (!same || turn.poll + 1 != poll) clear();
        if (!gun && (!turn.poll || turn.gap)) {
            clear();
            return false;
        }

        auto& a = turn.aim;
        // A missing flip hides the ring at present. Only an existing turn
        // may use the last good picture, for at most one publication lifetime.
        const double aspect = mag_picture_marker_aspect();
        if (aspect > 0 && std::isfinite(aspect)) {
            turn.last_picture_ns = now;
            a.projection_aspect = aspect;
        } else if (!turn.poll || now - turn.last_picture_ns > 250'000'000) {
            clear();
            return false;
        }
        const auto& counts = frame.mouse_total;
        if (!turn.poll) {
            // Include this poll's motion, never that of an earlier owner.
            a.total_dx = counts.total_dx - frame.mouse_dx;
            a.total_dy = counts.total_dy - frame.mouse_dy;
            a.capture_generation = frame.capture_generation;
            a.visible = true;
            const auto gains = mag::mag_controls_mouse_look(1, 1, mouse, mag::AimMode::Hip);
            a.yaw_per_count = gains.yaw;
            a.pitch_per_count = gains.pitch;
        }
        turn.identity = id;
        turn.state = owner.state;
        turn.state_id = owner.state_id;
        turn.poll = poll;
        turn.gap = !gun;
        const auto previous = a.time_ns;
        a.time_ns = now;
        const bool moved = counts.total_dx != a.total_dx || counts.total_dy != a.total_dy;
        if (moved) turn.hold.reanchor();
        const char* source = "bridge";
        bool corrected = false;
        if (gun) {
            turn.skills = skills;
            corrected = turn.direction.check(*gun, turn.push.y);
            const double yaw_motion = std::remainder(gun->yaw.relative + a.gun_yaw - gun->yaw.correction, Circle);
            const double pitch_motion = gun->pitch.relative + a.gun_pitch - gun->pitch.correction;
            source = turn.hold.update(guest.reads(), *gun, a, dt);
            a.yaw_min = -gun->yaw.high;
            a.yaw_max = -gun->yaw.low;
            a.pitch_min = -gun->pitch.high;
            a.pitch_max = -gun->pitch.low;
            const bool yaw_stalled = turn.yaw.stuck(turn.push.x, yaw_motion, previous, now);
            const bool pitch_stalled = turn.pitch.stuck(turn.push.y, pitch_motion, previous, now);
            if (yaw_stalled) a.target_yaw = a.gun_yaw;
            if (pitch_stalled) a.target_pitch = a.gun_pitch;
            if (yaw_stalled || pitch_stalled) turn.hold.reanchor();
        } else {
            turn.hold.gap(a);
            turn.direction.contradicted = false;
            turn.yaw = turn.pitch = {};
        }
        a.tan_half_h = a.tan_half_v * a.projection_aspect;
        const auto marker = mag_gun_aim_marker(a, {counts.total_dx, counts.total_dy, counts.capture_generation, now},
                                               Ring.radius, a.projection_aspect);
        if (!marker) {
            clear();
            return false;
        }
        // Never replay an old world direction over new input, arrival or a
        // clipped target. The first clean camera will use this visible aim.
        if (moved || marker->aim.state != MagGunAimState::Turning ||
            std::abs(std::remainder(marker->aim.target_yaw - a.target_yaw, Circle)) > 1e-9 ||
            std::abs(marker->aim.target_pitch - a.target_pitch) > 1e-9)
            turn.hold.reanchor();
        a = marker->aim;
        if (gun) {
            // The marker already applied the live stops. Both errors are in
            // the mount frame even when world yaw is changing under a roll.
            const double yaw = std::remainder(a.gun_yaw - a.target_yaw, Circle);
            const double pitch = a.gun_pitch - a.target_pitch;
            constexpr double unlimited = std::numeric_limits<double>::infinity();
            turn.push.x = steer_axis(gun->yaw, yaw, dt, unlimited);
            turn.push.y = steer_axis(gun->pitch, pitch, dt, unlimited);
            if (turn.direction.observed.value_or(gun->inverted)) turn.push.y *= -1;
        }
        publish(a);
        if (trace)
            std::fprintf(stderr, "[game-controls] trace marker: poll=%llu target=%.7f,%.7f gun=%.7f,%.7f "
                         "position=%.7f,%.7f state=%s hold=%s push=%.7f,%.7f\n",
                         static_cast<unsigned long long>(poll), a.target_yaw, a.target_pitch, a.gun_yaw, a.gun_pitch,
                         marker->x, marker->y, a.state == MagGunAimState::Turning ? "turning" :
                         a.state == MagGunAimState::Arrived ? "arrived" : "stop", source, turn.push.x, turn.push.y);
        return corrected;
    }
};
} // namespace mag_gun
