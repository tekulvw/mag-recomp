// The adapter reads only synthetic guest records. Observe the target through
// the picture API and the actual pushes through the seat's four control tuples.
namespace markers {
using namespace guns;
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
    return std::atan((picture().x * 2 - 1) * aspect * std::tan(fov * std::numbers::pi / 360));
}
void motion() {
    GunnerSeat g;
    mount_gun(g);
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

    aspect = 4.0 / 3;
    mag_controls_push_mouse(3000, 0);
    require(std::abs(picture().x - (.95 - .022 / aspect)) < .00001, "late motion missed resized edge");
    g.poll(Tick);
    const float edge = picture().x;
    require(std::abs(edge - (.95 - .022 / aspect)) < .00001 && !picture().style, "wrong picture margin");
    mag_controls_push_mouse(-1, 0);
    require(picture().x < edge, "edge stored excess");
    g.poll(Tick);
    require(picture().x < edge - .0005 && picture().x > edge - .0013, "poll did not store edge reversal");
    aspect = 16.0 / 9;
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
    mount_gun(g);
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

void lifetime() {
    GunnerSeat g;
    mount_gun(g);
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
    mount_gun(g);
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
void hold() {
    static_assert(GunCameraState == 0x01783F80 && GunCameraPointer == 0x01783FDC && GunCameraVtable == 0x015584B8);
    static_assert(GunCameraFov == 0x01784028 && GunCameraRight == 0x01784050 &&
                  GunCameraUp == 0x01784060 && GunCameraBack == 0x01784070);
    GunnerSeat g;
    mount_gun(g);
    auto& m = g.h.m;
    m.put32(GunCameraState, 2);
    m.put32(GunCameraPointer, Object + 0x2000);
    m.put32(Object + 0x2000, GunCameraVtable);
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
            aspect = i < 15 ? 16.0 / 9 : 4.0 / 3;
            m.putf(GunCameraFov, fov);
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
        g.poll(Tick);
        require(std::abs(yaw_at_centre(68) - .2) < 1e-6, "camera recovery accumulated shake");
    }
}
} // namespace markers
