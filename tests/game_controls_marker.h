// The adapter reads only synthetic guest records. Observe the target through
// the picture API and the actual pushes through the seat's four control tuples.
namespace markers {
using namespace guns;
constexpr double standard = 16.0 / 9, wide = 64.0 / 27, widest = 32.0 / 9;
constexpr double half_degree = std::numbers::pi / 360;
void projection(Memory& m, double v, double aspect) {
    m.put32(SceneCameraState, 2);
    m.putf(SceneCameraDegrees, std::atan(v) / half_degree);
    m.putf(SceneCameraTanHalfV, v);
    m.putf(SceneCameraAspect, aspect);
}
void mount_camera(GunnerSeat& g) {
    mount_gun(g);
    auto& m = g.h.m;
    m.put32(GunCameraState, 2);
    m.put32(GunCameraPointer, Object + 0x2000);
    m.put32(Object + 0x2000, GunCameraVtable);
    projection(m, std::tan(50 * half_degree), standard);
}

std::optional<MagPictureMarker> present() {
    MagPictureMarker m{};
    if (!provider || !provider(provider_user, &m)) return {};
    return m;
}
MagPictureMarker picture() {
    auto m = present();
    require(m.has_value(), "missing marker");
    return *m;
}
double yaw_at_centre(double fov = 50) {
    const auto ring = picture();
    return std::atan((ring.x * 2 - 1) * ring.aspect * std::tan(fov * half_degree));
}
void motion() {
    GunnerSeat g;
    mount_camera(g);
    auto& m = g.h.m;
    Axis yaw{0.3, 5, 0, 0}, pitch{0.4, 5, 0, 0};
    auto advance = [&] {
        yaw.write(m, GunYaw);
        pitch.write(m, GunPitch);
        m.putf(Object + GunYaw.plain_speed, yaw.speed);
        m.putf(Object + GunPitch.plain_speed, pitch.speed);
        const auto r = g.poll(Tick);
        yaw.advance(r.turret_left - r.turret_right, .02);
        pitch.advance(r.turret_down - r.turret_up, .02);
        return r;
    };
    mag_controls_push_mouse(400, -120);
    auto start = advance();
    auto ring = picture();
    require(start.turret_right == 1 && start.turret_up == 1 && start.look_right == 1 &&
            ring.x > .7 && ring.y < .4 && !ring.style && ring.radius == .022f &&
            ring.rgba[0] > .9f && ring.rgba[3] > .85f, "wrong initial flick or style");
    for (int i = 0; i < 85; ++i) {
        auto r = advance();
        if (i == 25 || i == 55) require(r.turret_right == 1 && !r.look_right, "flick expired or drove passenger");
    }
    ring = picture();
    require(ring.style == 1 && std::abs(ring.x - .5) < .0002 && std::abs(ring.y - .5) < .0002 &&
            std::abs(yaw.travel + .4) < .000101 && std::abs(pitch.travel + .12) < .000101, "missed arrival");
    for (int i = 0; i < 50; ++i) {
        mag_controls_push_mouse(1, 0);
        auto r = advance();
        require(r.turret_right > 0 && r.turret_right < .5, "slow motion lifted or dropped");
    }
    mag_controls_push_mouse(-180, 0);
    require(advance().turret_left > 0, "reversal kept turning right");
    for (int i = 0; i < 45; ++i) advance();
    require(std::abs(yaw.travel + .27) < .000101, "slow or reversed travel lost");

    m.putf(SceneCameraAspect, wide);
    g.poll(Tick);
    mag_controls_push_mouse(3000, 0);
    require(std::abs(picture().x - (.95 - .022 / wide)) < .00001, "late motion missed resized edge");
    g.poll(Tick);
    const float edge = picture().x;
    require(std::abs(edge - (.95 - .022 / wide)) < .00001 && !picture().style, "wrong picture margin");
    mag_controls_push_mouse(-1, 0);
    require(picture().x < edge, "edge stored excess");
    g.poll(Tick);
    require(picture().x < edge - .0005 && picture().x > edge - .0013, "poll did not store edge reversal");
    m.putf(SceneCameraAspect, widest);
    g.poll(Tick);
    require(picture().x < .85, "poll stored offscreen travel on narrow picture");
    m.putf(Object + GunYaw.low, -.32);
    g.poll(Tick);
    require(picture().style == 2 && picture().x < .55, "missing stop");
    mag_controls_push_mouse(-1, 0);
    require(!picture().style, "reversal stuck at stop");
    g.poll(Tick);
    require(!picture().style, "poll lost stop reversal");
    m.putf(Object + GunYaw.low, 0);
    for (int i = 0; i < 52; ++i) {
        const auto r = g.poll(Tick);
        if (i == 40) require(r.turret_right > 0, "stall guard fired early");
        if (i == 51) require(!r.turret_right && picture().style == 1, "stalled gun kept pushing");
    }
    mag_controls_push_mouse(0, -50);
    require(g.poll(Tick).turret_up > 0, "initial pitch reversed");
    m.putf(Object + GunPitch.push, .5);
    require(g.poll(Tick).turret_up > 0 && g.poll(Tick).turret_down > 0, "pitch sign not cross-checked");
}

void split() {
    GunnerSeat g;
    mount_camera(g);
    for (int n = 0; n <= 24; ++n) {
        mag_controls_push_mouse(n, 0);
        g.poll(Tick, true);
        mag_controls_push_mouse(24 - n, 0);
        const auto reads = g.h.m.reads;
        require(std::abs(yaw_at_centre() - .024) < 1e-6 && std::abs(yaw_at_centre() - .024) < 1e-6 &&
                reads == g.h.m.reads, "present read guest or lost split counts");
        mag_controls_push_mouse(-12, 0);
        g.poll(Tick);
        mag_controls_push_mouse(-12, 0);
        g.poll(Tick);
        require(picture().x == .5, "two polls spent counts twice");
    }
    auto& h = g.h;
    h.m.put32(Pad + 0x80, 0);
    mag_controls_push_mouse(12, 0);
    test_poll_ns += Tick;
    h.begin_tick(); // sealed, still presenting the previous poll
    mag_controls_push_mouse(10, 0);
    require(std::abs(yaw_at_centre() - .022) < 1e-6, "sealed motion disappeared before publish");
    h.enter_handler(GunHandler);
    h.recognize_record(g.turret.right, GunHandler);
    // Twelve sealed counts allow at most 0.6 rad/s. Including all
    // twenty-two early would give the gun a full push.
    require(g.value(g.turret.right) > .7 && g.value(g.turret.right) < .85, "gun spent motion after seal");
    require(std::abs(yaw_at_centre() - .022) < 1e-6, "motion during seal counted twice");
    h.end_poll();
    h.end_tick();
    g.poll(Tick);
    require(std::abs(yaw_at_centre() - .022) < 1e-6, "seal lost late motion");
    test_poll_ns += 250'000'001;
    require(!present(), "stale marker");

    auto profile = mag_game_controls_default_profile();
    profile.mouse.radians_per_count = .002;
    profile.mouse.x_gain = .75;
    profile.mouse.y_gain = .625;
    profile.mouse.invert_y = true;
    h.adapter->request_profile(profile);
    g.poll(Tick);
    mag_controls_set_window_capture(true, true);
    g.poll(Tick);
    mag_controls_push_mouse(50, -40);
    const auto preview = picture();
    const auto r = g.poll(Tick);
    require(std::abs(yaw_at_centre() - .075) < 1e-6 && r.turret_down > 0 &&
            preview.x == picture().x && preview.y == picture().y &&
            std::abs(preview.y - (.5 + .5 * std::tan(.05) / std::cos(.075) /
                                   std::tan(25 * std::numbers::pi / 180))) < 1e-6,
            "profile changed between poll and present");
}

void marker_regressions() {
    GunnerSeat g;
    mount_camera(g);
    auto& m = g.h.m;

    // A full-circle gun can reach the ring across either end of the yaw scale.
    for (int sign : {-1, 1}) {
        mag_controls_set_window_capture(true, false);
        mag_controls_set_window_capture(true, true);
        m.putf(Object + GunYaw.low, -std::numbers::pi_v<float>);
        m.putf(Object + GunYaw.high, std::numbers::pi_v<float>);
        m.putf(Object + GunYaw.relative, -sign * 3.13);
        m.putf(Object + GunYaw.world, -sign * 3.13);
        mag_controls_push_mouse(sign * 30, 0);
        const auto r = g.poll(Tick);
        require(sign * (r.turret_right - r.turret_left) > 0 &&
                std::abs(yaw_at_centre() - sign * .03) < 1e-6, "took the long way across the yaw seam");
    }

    // Leave the gun and handler registered. Only the movement state changes.
    m.put32(State, SeatState + 0x100); // another state that uses stick look
    g.poll(Tick);
    require(!present(), "non-weapon state kept the ring");
    seat_state(m);
    install(m);
    const auto start = [&] {
        mag_controls_push_mouse(150, 0);
        require(g.poll(Tick).turret_right == 1 && picture().x > .58, "missing turn before seat change");
    };
    start();
    m.put8(State + StateId, 15);
    require(!g.poll(Tick).turret_right && picture().x == .5, "new state id inherited the target");
    start();
    constexpr uint32_t other = State + 0x100;
    m.put32(other, SeatState);
    m.put32(other + 4, Actor);
    m.put8(other + StateId, 15);
    m.put32(Actor + ActorState, other);
    require(!g.poll(Tick).turret_right && picture().x == .5, "new seat object inherited the target");

    // Learn distinct speed multipliers while moving. From rest a 12-count
    // step in 20 ms caps the push at the stick value for 0.6 rad/s.
    m.putf(Object + GunYaw.plain_speed, .25);
    m.putf(Object + GunYaw.speed, .5);
    m.putf(Object + GunPitch.plain_speed, .25);
    m.putf(Object + GunPitch.speed, .375);
    g.poll(Tick);
    install(m); // same gun at rest
    mag_controls_push_mouse(12, -12);
    const auto idle = g.poll(Tick);
    require(idle.turret_right > .54 && idle.turret_right < .56 &&
            idle.turret_up > .81 && idle.turret_up < .83, "idle gun forgot its per-axis skills");

    // Interrupt both a nearly complete stall interval and a single pitch
    // contradiction. Neither piece of evidence survives a bridged reading.
    mag_controls_push_mouse(150, -100);
    for (int i = 0; i < 45; ++i) g.poll(Tick);
    m.putf(Object + GunPitch.push, .5);
    require(g.poll(Tick).turret_up > 0, "first contradiction inverted pitch");
    m.put32(GunInvertState, 0);
    require(g.poll(Tick).turret_up > 0 && present(), "missing gap bridge");
    m.put32(GunInvertState, 2);
    const auto resumed = g.poll(Tick);
    require(!resumed.turret_down && resumed.turret_up > 0, "contradictions counted across a gap");
    m.putf(Object + GunPitch.push, 0);
    for (int i = 1; i < 49; ++i) {
        const auto r = g.poll(Tick);
        require(r.turret_right > 0 && r.turret_up > 0, "stall interval crossed a gap");
    }
    const auto stalled = g.poll(Tick);
    require(!stalled.turret_right && !stalled.turret_up && picture().style == 1, "stall timer did not restart");
}

void lifetime() {
    GunnerSeat g;
    mount_camera(g);
    auto& m = g.h.m;
    const auto start = [&] {
        mag_controls_push_mouse(150, 0);
        require(g.poll(Tick).turret_right == 1 && picture().x > .58, "turn not acquired");
    };
    const auto clean = [&] {
        auto r = g.poll(Tick);
        require(!r.turret_right && !r.turret_left && (!present() || picture().x == .5), "old target survived");
    };
    start();
    m.put32(GunInvertState, 0);
    mag_controls_push_mouse(7, 0);
    require(g.poll(Tick, true).turret_right == 1 && present(), "one-poll bridge missing");
    m.put32(GunInvertState, 2);
    g.poll(Tick);
    require(std::abs(yaw_at_centre() - .157) < 1e-6, "bridge counts lost");
    m.put32(GunInvertState, 0);
    g.poll(Tick);
    g.poll(Tick);
    require(!present(), "bridged two failures");
    install(m);
    clean();
    start();
    install(m, Object + 0x1000);
    clean();
    install(m);
    start();
    m.put8(Object + GunVehicle + 1, 8);
    clean();
    for (auto address : {GunPointer, GunControllerState, Object + GunOwner, GunMotionController}) {
        start();
        m.put32(address, 0);
        g.poll(Tick);
        require(!present(), "unverified gun or motion controller kept marker");
        install(m);
        clean();
    }
    start();
    g.seat(true, false);
    g.poll(Tick);
    require(!present(), "passenger kept marker");
    g.seat(false, true);
    clean();
    start();
    g.seat(false, false);
    g.poll(Tick);
    require(!present(), "dismount kept marker");
    g.seat(false, true);
    clean();
    start();
    g.poll(Tick, false, true);
    require(!present(), "menu kept marker");
    clean();
    start();
    m.put32(mag_guest::PauseState + PauseStatePaused, 1);
    g.poll(Tick);
    require(!present(), "pause retained turn");
    m.put32(mag_guest::PauseState + PauseStatePaused, 0);
    clean();
    start();
    m.put32(State, AwaitingSpawnStateVtable);
    g.poll(Tick);
    require(!present(), "respawn kept marker");
    seat_state(m);
    clean();
    start();
    m.put32(Pad + 0x80, 0);
    g.h.idle_tick();
    require(!present(), "skipped handler kept marker");
    clean();
    for (bool focus : {false, true}) {
        start();
        mag_controls_set_window_capture(focus, false);
        require(!present(), "capture loss did not hide immediately");
        mag_controls_set_window_capture(true, true);
        require(!present(), "old generation visible");
        clean();
    }
    FrontEndWindow window;
    DesktopCaptureEngineSink sink;
    DesktopCaptureCore core{window, sink};
    core.request_enabled(true);
    core.request_mouse(true);
    core.refresh();
    start();
    window.blocked = true; // F10 settings panel takes input
    core.refresh();
    require(!present(), "settings retained marker");
    window.blocked = false;
    core.refresh();
    clean();
    start();
    available = false;
    clean();
    require(!present(), "failed backend kept target");
    available = true;
    clean();
    start();
    mag_controls_set_controller_connection(true);
    g.poll(Tick);
    m.putf(mag_guest::InputManager + ChannelValues + 4 * 21, .75);
    g.poll(Tick);
    require(mag_controls_current_policy().look_owner == LookOwner::Controller && !present(), "stick takeover");
    mag_controls_push_mouse(0, -10);
    clean();
    g.h.cpu.gpr[4] = GunHandler;
    g.h.fire(Hook::HandlerRemove);
    require(!present(), "removed weapon handler kept marker");
    g.h.adapter.reset();
    require(!provider && !provider_user, "dangling provider");
}

void threads() {
    GunnerSeat g;
    mount_camera(g);
    g.poll(Tick);
    std::atomic<bool> done{}, bad{};
    std::atomic<unsigned> seen{};
    std::thread reader([&] {
        while (!done) {
            if (auto m = present()) {
                if (!(m->x >= .49 && m->x <= .57 && m->y == .5)) bad = true;
                ++seen;
            }
        }
    });
    for (int i = 0; i < 200; ++i) {
        mag_controls_push_mouse(i % 2 ? -100 : 100, 0);
        g.poll(Tick);
    }
    done = true;
    reader.join();
    require(seen && !bad && picture().x == .5, "inconsistent concurrent presentation");
}

// Apply queues a copy. Only the next outer update may change provider lifetime,
// and no motion (including counts after the last seal) may cross that boundary.
void change_aiming() {
    auto profile = mag_game_controls_default_profile();
    profile.mouse.gun_aim_marker = true;
    GunnerSeat g(profile);
    mount_camera(g);
    const char* lab = std::getenv("MAG_GUN_AIM_MARKER");
    auto expected = [&] { return lab ? std::string(lab) == "1" : profile.mouse.gun_aim_marker; };
    auto neutral = [](GunnerSeat::Read r) {
        return !(r.turret_left || r.turret_right || r.turret_up || r.turret_down || r.look_right);
    };
    require(bool(provider) == expected(), "saved aiming choice ignored at startup");
    for (int i = 0; i < 4; ++i) {
        const bool was_marker = expected();
        mag_controls_push_mouse(450, -180);
        auto turn = g.poll(Tick);
        require(turn.turret_right && turn.turret_up, "turn did not start");
        require(present().has_value() == was_marker, "wrong ring at start of turn");
        if (was_marker) require(picture().x > .6 && picture().y < .45, "ring did not move");
        mag_controls_push_mouse(32, 25);
        profile.mouse.gun_aim_marker = !profile.mouse.gun_aim_marker;
        g.h.adapter->request_profile(profile);
        require(bool(provider) == was_marker, "settings thread changed the provider");
        require(neutral(g.poll(Tick)), "old push at update boundary");
        require(bool(provider) == expected(), "aiming change ignored at update boundary");
        if (!expected()) require(!provider_user && !present(), "old ring remained after Direct");
        mag_controls_set_window_capture(true, true);
        for (int n = 0; n < 3; ++n) {
            require(neutral(g.poll(Tick)), "old turn still pushing after Apply");
            if (expected()) require(picture().x == .5 && picture().y == .5, "old ring returned after Apply");
            else require(!present(), "Direct drew a ring after Apply");
        }
    }
}

// Compare the output of this stream update by update with the unmodified
// direct rule. Print float bits so no decimal rounding can mask a change.
void direct() {
    GunnerSeat g;
    const auto* setting = std::getenv("MAG_GUN_AIM_MARKER");
    require(bool(provider) == (setting && std::string(setting) == "1"), "wrong provider switch");
    available = !provider; // switch off with a working backend, or enabled with a failed backend
    mount_gun(g);
    for (unsigned i = 0; i < 240; ++i) {
        if (i == 60 || i == 180) {
            mag_controls_set_window_capture(true, false);
            mag_controls_set_window_capture(true, true);
        }
        if (i % 60 == 0) mag_controls_push_mouse(450, -130);
        if (i % 60 > 24) mag_controls_push_mouse(int(i % 23) - 11, int(i % 13) - 6);
        const auto r = g.poll((7 + i % 19) * 1'000'000);
        for (auto v : {r.turret_left, r.turret_right, r.turret_up, r.turret_down, r.look_right})
            std::cout << std::bit_cast<uint32_t>(v) << " ";
        std::cout << "\n";
        require(!present(), "direct rule drew a marker");
    }
}

// Independent 3D fixture. Compose three elementary rotations and reconstruct
// the world ray under the ring from the actual simulated camera.
struct Point {
    double x, y, z;
    static void rotate(double& u, double& v, double a) {
        const double old = u;
        u = old * std::cos(a) - v * std::sin(a);
        v = v * std::cos(a) + old * std::sin(a);
    }
    Point turn(double yaw, double pitch, double roll = 0) const {
        auto p = *this;
        rotate(p.x, p.y, roll);
        rotate(p.y, p.z, pitch);
        rotate(p.z, p.x, yaw);
        return p;
    }
    Point local(double yaw, double pitch, double roll) const {
        auto p = *this;
        rotate(p.z, p.x, -yaw);
        rotate(p.y, p.z, -pitch);
        rotate(p.x, p.y, -roll);
        return p;
    }
    void write(Memory& m, uint32_t at) const {
        m.putf(at, x);
        m.putf(at + 4, y);
        m.putf(at + 8, z);
    }
    double yaw() const { return std::atan2(x, z); }
    double pitch() const { return std::atan2(-y, std::hypot(x, z)); }
};

void scene_projection() {
    static_assert(SceneCameraState == 0x01785470 && SceneCameraDegrees == 0x01785734 &&
                  SceneCameraTanHalfV == 0x01785740 && SceneCameraAspect == 0x01786104);
    GunnerSeat g;
    mount_camera(g);
    auto& m = g.h.m;
    constexpr Point forward{0, 0, 1};
    // The synthetic camera applies the setting once, before publishing.
    // Tilt the mount so a horizontal flick also changes world elevation.
    const auto mount = [](Point p) { return p.turn(-.3, .17, .24); };
    const auto mapped = [](double normal, double gun = 50) {
        return std::tan(gun * half_degree) * std::tan(normal * half_degree) / std::tan(55 * half_degree);
    };
    auto run = [&](double normal, double aspect, bool changing = false) {
        mag_controls_set_window_capture(true, false);
        mag_controls_set_window_capture(true, true);
        Axis yaw{.5, 5, 0, .23}, pitch{.35, 5, 0, .09};
        const auto goal = mount(forward.turn(.23 - .48, .09 - .135));
        auto scene = [&](int tick) {
            const auto setting = changing && tick >= 6 ? 75 : normal;
            const auto gun = changing && tick >= 17 && tick < 25 ? 36 : 50;
            const auto ratio = changing && tick >= 12 ? widest : aspect;
            return std::pair{mapped(setting, gun), ratio};
        };
        auto publish = [&](int tick) {
            auto write = [&](Point p, uint32_t address) {
                mount(p.turn(yaw.relative, pitch.relative)).write(m, address);
            };
            write({-1, 0, 0}, GunCameraRight);
            write({0, 1, 0}, GunCameraUp);
            write({0, 0, -1}, GunCameraBack);
            const auto [v, ratio] = scene(tick);
            projection(m, v, ratio);
            // The degree field checks plausibility. It must never replace
            // the tangent, even when their rounding differs slightly.
            if (tick == 3) m.putf(SceneCameraDegrees, m.getf(SceneCameraDegrees) + .002f);
        };
        double peak = 0;
        publish(-1);
        for (int i = -1; i < 70; ++i) {
            const auto sight = mount(forward.turn(yaw.relative, pitch.relative));
            yaw.world = sight.yaw();
            pitch.world = sight.pitch();
            yaw.write(m, GunYaw);
            pitch.write(m, GunPitch);
            m.putf(Object + GunYaw.plain_speed, yaw.speed);
            m.putf(Object + GunPitch.plain_speed, pitch.speed);
            if (i == 0) mag_controls_push_mouse(480, -135);
            const auto input = g.poll(Tick);
            // The next camera is ready by presentation. The ring must still
            // use the scene available at the poll.
            publish(i + 1);
            const auto [v, ratio] = scene(i);
            if (i >= 0) {
                const auto ring = picture();
                require(ring.aspect == float(ratio), "ring received the wrong picture aspect");
                const auto point = goal.local(-.3, .17, .24).local(yaw.relative, pitch.relative, 0);
                const double x = .5 - .5 * point.x / (point.z * v * ratio);
                const double y = .5 - .5 * point.y / (point.z * v);
                const double pixels = 720 * std::hypot((x - ring.x) * ratio, y - ring.y);
                peak = std::max(peak, pixels);
                require(pixels < .001, "ring missed the projected world point");
            }
            yaw.advance(input.turret_left - input.turret_right, .02);
            pitch.advance(input.turret_down - input.turret_up, .02);
        }
        const auto hit = mount(forward.turn(yaw.relative, pitch.relative));
        const double miss = std::hypot(hit.yaw() - goal.yaw(), hit.pitch() - goal.pitch());
        std::cout << "normal " << normal << " aspect " << aspect << " changes " << changing
                  << " peak pixels " << peak << " final radians " << miss << "\n";
        require(miss < .00015 && picture().style == 1, "gun missed the simulated point");
    };
    for (double normal : {55, 65, 75})
        for (double aspect : {standard, wide, widest}) run(normal, aspect);
    run(55, standard, true);

    // The same flick can be visible at first, then far outside the zoomed
    // picture. The rim is a display constraint until the mouse moves again.
    mag_controls_set_window_capture(true, false);
    mag_controls_set_window_capture(true, true);
    install(m);
    Axis yaw{1, 5, 0, 0};
    mag_controls_push_mouse(900, 0);
    for (int i = 0; i < 70; ++i) {
        yaw.write(m, GunYaw);
        m.putf(Object + GunYaw.plain_speed, yaw.speed);
        projection(m, i < 5 ? mapped(75) : mapped(55, 25), i < 5 ? widest : standard);
        const auto input = g.poll(Tick);
        if (i == 5) require(std::abs(picture().x - (.95 - .022 / standard)) < 1e-6, "zoom lost the margin");
        Point{-1, 0, 0}.turn(yaw.relative, 0).write(m, GunCameraRight);
        Point{0, 1, 0}.write(m, GunCameraUp);
        Point{0, 0, -1}.turn(yaw.relative, 0).write(m, GunCameraBack);
        yaw.advance(input.turret_left - input.turret_right, .02);
    }
    require(std::abs(yaw.travel + .9) < .000101 && picture().style == 1, "zoom shortened the turn");
}

void invalid_projection() {
    GunnerSeat g;
    mount_camera(g);
    auto& m = g.h.m;
    m.put32(SceneCameraState, 1);
    g.poll(Tick);
    require(!present(), "invented a projection before the first camera");
    Point{-1, 0, 0}.write(m, GunCameraRight);
    Point{0, 1, 0}.write(m, GunCameraUp);
    Point{0, 0, -1}.write(m, GunCameraBack);
    const double v = std::tan(62 * half_degree);
    const float nan = std::numeric_limits<float>::quiet_NaN();
    const float inf = std::numeric_limits<float>::infinity();
    auto check = [&](auto corrupt) {
        mag_controls_set_window_capture(true, false);
        mag_controls_set_window_capture(true, true);
        projection(m, v, wide);
        m.putf(Object + GunYaw.correction, 0);
        mag_controls_push_mouse(200, 0);
        g.poll(Tick);
        g.poll(Tick);
        projection(m, std::tan(71 * half_degree), widest);
        corrupt();
        m.putf(Object + GunYaw.correction, .012);
        g.poll(Tick, true);
        require(picture().aspect == float(wide) && std::abs(yaw_at_centre(62) - .188) < 1e-6,
                "invalid scene mixed projections or ignored the gun correction");
    };
    check([&] { m.put32(SceneCameraState, 0); });
    for (auto address : {SceneCameraAspect, SceneCameraDegrees, SceneCameraTanHalfV}) {
        check([&] { m.bytes.erase(address); });
        for (float bad : {nan, inf, -inf, 0.f, -1.f}) check([&] { m.putf(address, bad); });
    }
    for (double bad : {.009, 2.01}) check([&] { projection(m, bad, widest); });
    for (float bad : {1.77f, 3.56f}) check([&] { m.putf(SceneCameraAspect, bad); });
    check([&] { m.putf(SceneCameraDegrees, 70); });
}

void missing_picture() {
    GunnerSeat g;
    mount_camera(g);
    auto& m = g.h.m;
    for (int missing : {1, 5, 12, 13}) {
        mag_controls_set_window_capture(true, false);
        mag_controls_set_window_capture(true, true);
        Axis yaw{1, 5, 0, 0};
        mag_controls_push_mouse(500, 0);
        for (int i = 0; i < 65; ++i) {
            const bool gap = i >= 8 && i < 8 + missing;
            storage_aspect = gap ? 0 : standard;
            yaw.write(m, GunYaw);
            m.putf(Object + GunYaw.plain_speed, yaw.speed);
            const auto r = g.poll(Tick);
            if (gap) require(!present(), "drew on an unusable picture");
            if (i == 8 + missing) {
                const double goal = yaw_at_centre() - yaw.relative;
                require(std::abs(goal - (missing == 13 ? -yaw.relative : .5)) < 1e-6,
                        "wrong target after picture gap");
            }
            yaw.advance(r.turret_left - r.turret_right, .02);
        }
        require(picture().style == 1, "gun did not settle after picture gap");
        if (missing == 13) require(-yaw.travel < .35, "kept steering without a picture");
        else require(std::abs(yaw.travel + .5) < .000101, "short picture gap cut the turn short");
    }

    // A resize can coincide with the one bridged gun reading. The next
    // missing flip must still clip new motion to that narrower picture.
    install(m);
    mag_controls_set_window_capture(true, false);
    mag_controls_set_window_capture(true, true);
    m.putf(SceneCameraAspect, widest);
    g.poll(Tick);
    m.putf(SceneCameraAspect, standard);
    m.put32(GunInvertState, 0);
    g.poll(Tick);
    require(picture().aspect == float(standard), "bridge missed the new projection");
    m.put32(GunInvertState, 2);
    storage_aspect = 0;
    mag_controls_push_mouse(1000, 0);
    g.poll(Tick);
    storage_aspect = standard;
    const double edge = std::atan((.9 * standard - .044) * std::tan(25 * std::numbers::pi / 180));
    require(std::abs(yaw_at_centre() - edge) < 1e-6, "lost the last usable picture aspect");
}

void shake() {
    GunnerSeat g;
    mount_camera(g);
    auto& m = g.h.m;
    constexpr Point forward{0, 0, 1};
    constexpr double degree = std::numbers::pi / 180;
    const double v = std::tan(25 * degree);
    const auto goal = forward.turn(-.524, 0);
    auto run = [&](double roll, int recovery, std::optional<int> adjust = {}) {
        mag_controls_set_window_capture(true, false);
        mag_controls_set_window_capture(true, true);
        Axis yaw{.5, 5, 0, 0}, pitch{.4, 5, 0, 0};
        const bool parked = roll == 0;
        double last_yaw = 0, last_pitch = 0, peak = 0, step = 0;
        for (int i = -3; i < 110; ++i) {
            if (i == 0) mag_controls_push_mouse(524, 0);
            const double r = roll * std::clamp((i - 2) / 48., 0., 1.);
            const auto local = forward.turn(yaw.world, pitch.world).local(0, 0, r);
            yaw.correction = local.yaw() - yaw.relative;
            pitch.correction = local.pitch() - pitch.relative;
            yaw.relative = local.yaw();
            pitch.relative = local.pitch();
            yaw.write(m, GunYaw);
            pitch.write(m, GunPitch);
            m.putf(Object + GunYaw.plain_speed, yaw.speed);
            m.putf(Object + GunPitch.plain_speed, pitch.speed);
            // Aim back at the original spot using the actual ring on the
            // picture. The roll has stopped, but the camera is still shaking.
            if (i == adjust) {
                const auto wanted = goal.local(0, 0, r);
                mag_controls_push_mouse(std::round((last_yaw - wanted.yaw()) * 1000),
                                        std::round((wanted.pitch() - last_pitch) * 1000));
            }
            const auto input = g.poll(Tick);
            const auto ring = picture();
            const Point screen{(1 - 2 * ring.x) * standard * v, (1 - 2 * ring.y) * v, 1};
            const auto target = screen.turn(yaw.relative, pitch.relative);
            if (i >= recovery && i != adjust) {
                const double error = std::hypot(target.yaw() - last_yaw, target.pitch() - last_pitch);
                step = std::max(step, error / degree);
            }
            if (i >= 0 && parked) {
                peak = std::max(peak, std::abs(target.pitch()) / degree);
                require(!input.turret_up && !input.turret_down, "parked camera shake drove the gun");
            }
            last_yaw = target.yaw();
            last_pitch = target.pitch();
            // The camera that arrives next poll shakes around its sight on
            // the parked vehicle and across the sight on the rolling one.
            auto camera = [&](Point p) {
                const bool shaking = i >= 1 && i + 1 < recovery;
                const double twist = parked && shaking ? .9 * degree * std::sin(i * 1.2) : 0;
                return p.turn(yaw.relative, pitch.relative, twist).turn(!parked && shaking ? .04 : 0, 0, r);
            };
            camera({-1, 0, 0}).write(m, GunCameraRight);
            camera({0, 1, 0}).write(m, GunCameraUp);
            camera({0, 0, -1}).write(m, GunCameraBack);
            yaw.advance(input.turret_left - input.turret_right, .02);
            pitch.advance(input.turret_down - input.turret_up, .02);
            const auto next = forward.turn(yaw.relative, pitch.relative).turn(0, 0, r);
            yaw.world = next.yaw();
            pitch.world = next.pitch();
        }
        const double miss = std::hypot(yaw.world - goal.yaw(), pitch.world - goal.pitch()) / degree;
        std::cout << "roll " << roll << " recovery " << recovery << " adjust " << adjust.value_or(-1)
                  << " max step " << step << " final error " << miss << " parked peak " << peak << "\n";
        require(step < .1 && picture().style == 1, "camera recovery jumped or failed to settle");
        if (adjust || parked) require(miss < .05, "camera undid the player's aim");
        if (recovery == 75 || adjust) require(step < .001, "camera moved an arrived or adjusted target");
        if (parked) require(peak < .05, "roll-only shake moved the ring");
    };
    for (double roll : {.1, .2, .3}) {
        run(roll, 75);      // shake lasts past arrival
        run(roll, 75, 68);  // correct by hand after arrival
        run(roll, 52, 51);  // correct while the gun is still turning
        run(roll, 52, 52);  // correct on the first clean poll
        run(roll, 52);
    }
    run(0, 50);
}

void hold() {
    static_assert(GunCameraState == 0x01783F80 && GunCameraPointer == 0x01783FDC && GunCameraVtable == 0x015584B8);
    static_assert(GunCameraRight == 0x01784050 &&
                  GunCameraUp == 0x01784060 && GunCameraBack == 0x01784070);
    GunnerSeat g;
    mount_camera(g);
    auto& m = g.h.m;
    double worst = 0;
    constexpr Point forward{0, 0, 1};
    for (int axis = 0; axis < 4; ++axis) {
        mag_controls_set_window_capture(true, false);
        mag_controls_set_window_capture(true, true);
        Axis yaw{.5, 5, .3, .3}, pitch{.4, 5, .1, .1};
        const auto goal = forward.turn(.3 - .36, .1 - .12);
        mag_controls_push_mouse(360, -120);
        for (int i = 0; i < 46; ++i) {
            const double a = .008 * i;
            const double y = axis == 0 || axis == 3 ? a : 0;
            const double p = axis == 1 || axis == 3 ? -.7 * a : 0;
            // Ramp into roll so its first (unobservable) increment
            // stays small, then run fast enough to require prediction.
            const double r = axis == 2 ? .008 * i + .012 * std::max(0, i - 1) : axis == 3 ? a : 0;
            // Stabilize the gun's own ray. Its corrections differ from the
            // motion of a distant target, especially under roll.
            auto relative = forward.turn(yaw.world, pitch.world).local(y, p, r);
            yaw.correction = relative.yaw() - yaw.relative;
            pitch.correction = relative.pitch() - pitch.relative;
            yaw.relative = relative.yaw();
            pitch.relative = relative.pitch();
            yaw.write(m, GunYaw);
            pitch.write(m, GunPitch);
            m.putf(Object + GunYaw.plain_speed, yaw.speed);
            m.putf(Object + GunPitch.plain_speed, pitch.speed);
            const double fov = i < 10 ? 55 : 68;
            const double aspect = i < 15 ? standard : wide;
            projection(m, std::tan(fov * half_degree), aspect);
            const auto input = g.poll(Tick);
            const auto ring = picture();
            const double v = std::tan(fov * std::numbers::pi / 360);
            const Point screen{(1 - 2 * ring.x) * aspect * v, (1 - 2 * ring.y) * v, 1};
            auto world = [&](Point q) { return q.turn(yaw.relative, pitch.relative).turn(y, p, r); };
            auto d = world(screen);
            const double cosine = (d.x * goal.x + d.y * goal.y + d.z * goal.z) / std::hypot(d.x, d.y, d.z);
            worst = std::max(worst, std::acos(std::clamp(cosine, -1., 1.)) * 180 / std::numbers::pi);
            // The camera produced here arrives one controls update later.
            world({-1, 0, 0}).write(m, GunCameraRight);
            world({0, 1, 0}).write(m, GunCameraUp);
            world({0, 0, -1}).write(m, GunCameraBack);
            yaw.advance(input.turret_left - input.turret_right, .02);
            pitch.advance(input.turret_down - input.turret_up, .02);
            const auto next = world(forward);
            yaw.world = next.yaw();
            pitch.world = next.pitch();
        }
        std::cout << "axis " << axis << " peak degrees " << worst << "\n";
        require(worst < .3, "world hold drifted");
        worst = 0;
    }

    // Entry blend, clean camera, shake with an inconsistent roll, then
    // recover the original direction after approximating for one update.
    install(m);
    mag_controls_set_window_capture(true, false);
    mag_controls_set_window_capture(true, true);
    mag_controls_push_mouse(200, 0);
    auto camera = [&](double yaw, double roll) {
        Point{-1, 0, 0}.turn(yaw, 0, roll).write(m, GunCameraRight);
        Point{0, 1, 0}.turn(yaw, 0, roll).write(m, GunCameraUp);
        Point{0, 0, -1}.turn(yaw, 0, roll).write(m, GunCameraBack);
    };
    camera(.3, .1);
    g.poll(Tick);
    g.poll(Tick);
    require(std::abs(yaw_at_centre(68) - .2) < 1e-6, "blended view steered the gun");
    camera(0, 0);
    g.poll(Tick);
    g.poll(Tick);
    for (int failure = 0; failure < 4; ++failure) {
        if (failure == 0) camera(.04, .03);
        if (failure == 1) camera(0, .12);
        if (failure == 2) m.put32(GunCameraState, 1);
        if (failure == 3) m.putf(GunCameraUp, .4f);
        m.putf(Object + GunYaw.correction, .012);
        g.poll(Tick, true);
        require(std::abs(yaw_at_centre(68) - .188) < 1e-6, "bad camera did not use correction once");
        m.put32(GunCameraState, 2);
        camera(0, 0);
        m.putf(Object + GunYaw.correction, 0);
        double last = .188;
        for (int i = 0; i < 9; ++i) {
            g.poll(Tick);
            const double yaw = yaw_at_centre(68);
            require(yaw >= last - 1e-6 && yaw < last + .00151, "abrupt or reversed recovery");
            last = yaw;
        }
        require(std::abs(last - .2) < 1e-6, "camera recovery accumulated shake");
    }
}
} // namespace markers
