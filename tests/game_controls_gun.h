// Synthetic mounted guns for the two builds of game_controls_adapter.cpp.
namespace guns {
using namespace mag_guest;
// Pin the two independent paths to the gun and the samples that drive feedback.
#if defined(MAG_RETAIL_V212)
static_assert(GunControllerState == 0x017A5A78 && GunController == 0x017A5A94 && GunPointer == 0x017A5A98 &&
              GunHandler == 0x017A5A9C && GunVehicle == 0xAA && GunInvert == 0x01782F89 && GunMotionController == 0x016208D0);
static_assert(GunYaw.world == 0x340 && GunPitch.world == 0x360 && GunYaw.relative == 0x324 && GunPitch.relative == 0x344);
static_assert(GunYaw.top == 0x2B8 && GunPitch.top == 0x30C && GunYaw.ramp == 0x2B0 && GunPitch.ramp == 0x304);
#else
static_assert(GunControllerState == 0x01FD4230 && GunController == 0x01FD4244 && GunPointer == 0x01FD4248 &&
              GunHandler == 0x01FD424C && GunVehicle == 0xA8 && GunInvert == 0x01FAFD59 && GunMotionController == 0);
static_assert(GunYaw.world == 0x330 && GunPitch.world == 0x350 && GunYaw.relative == 0x314 && GunPitch.relative == 0x334);
static_assert(GunYaw.top == 0x2A8 && GunPitch.top == 0x2FC && GunYaw.ramp == 0x2A0 && GunPitch.ramp == 0x2F4);
#endif
constexpr uint32_t Object = 0x10300000;
void install(Memory& m, uint32_t gun = Object) {
    m.put32(GunControllerState, 2);
    m.put32(GunController, GunControllerVtable);
    m.put32(GunHandler, GunHandlerVtable);
    m.put32(GunPointer, gun);
    m.put32(gun, GunVtable);
    m.put32(gun + GunOwner, GunController);
    m.put8(gun + GunVehicle, 0);
    m.put8(gun + GunVehicle + 1, 7);
    m.put32(GunInvertState, 2);
    m.put8(GunInvert, 0);
    if constexpr (GunHasSkills) m.put32(GunMotionController, ~0u);
    for (auto a : {GunYaw, GunPitch}) {
        for (auto f : {a.world, a.relative, a.low, a.high, a.speed, a.push, a.step, a.correction})
            m.putf(gun + f, 0);
        m.putf(gun + a.top, a.top == GunYaw.top ? 1.f : 0.6f);
        m.putf(gun + a.ramp, 5);
        m.putf(gun + a.exponent, 2);
        m.putf(gun + a.base_speed, 0.01f);
        m.putf(gun + a.start_push, 0.01f);
        if constexpr (GunHasSkills) m.putf(gun + a.plain_speed, 0);
    }
}

void equip(GunnerSeat& g) {
    g.turret = add_seat(g.h.m, GunHandler);
    install(g.h.m);
    g.h.m.put32(GunHandlerVtable + UpdateSlot, BaseDescriptor);
}

void reader() {
    Memory m;
    install(m);
    MagGameControlsGuest guest(m.view());
    MagGunSkills skills;
    const auto sample = [&] { return guest.gun(GunHandler, skills); };
    require(!guest.gun(GunHandler + 4, skills) && !m.reads, "foreign gun handler followed a pointer");
    require(sample().has_value(), "good gun unreadable");
    // Each missing byte of the chain, settings and axis fields must invalidate the whole sample.
    const auto good = m.bytes;
    for (auto [address, byte] : good) {
        m.bytes.erase(address);
        require(!sample() && !skills.pointer, "unreadable gun field accepted");
        m.put8(address, byte);
    }
    const auto bad = [&](uint32_t address, uint32_t value, unsigned expected_reads = 0) {
        m.put32(address, value);
        m.reads = 0;
        require(!sample() && !skills.pointer, "invalid gun accepted");
        if (expected_reads) require(m.reads == expected_reads, "read past failed gun identity check");
        m.bytes = good;
    };
    bad(GunControllerState, 1, 1);
    bad(GunController, 0, 2);
    bad(GunHandler, 0, 3);
    for (auto p : {0u, 0x100u, Object + 1}) bad(GunPointer, p, 4);
    bad(GunPointer, 0xFFFFFFFC);
    bad(Object, GunHandlerVtable, 5);
    bad(Object + GunOwner, GunController + 4, 6);
    bad(Object + GunVehicle, 0, 7);
    bad(GunInvertState, 0);
    if constexpr (GunHasSkills) bad(GunMotionController, 0);
    for (auto a : {GunYaw, GunPitch}) {
        const auto invalid = [&](uint32_t offset, float value) { bad(Object + offset, std::bit_cast<uint32_t>(value)); };
        for (auto f : {a.world, a.relative, a.low, a.high, a.speed, a.push, a.step, a.correction,
                       a.top, a.ramp, a.exponent, a.start_push, a.base_speed}) {
            invalid(f, std::numeric_limits<float>::quiet_NaN());
            invalid(f, -std::numeric_limits<float>::infinity());
        }
        for (float sign : {-1.f, 1.f}) {
            invalid(a.world, sign * (a.world == GunYaw.world ? 3.15f : 1.58f));
            invalid(a.relative, sign * (a.world == GunYaw.world ? 6.29f : 1.58f));
            invalid(a.speed, sign * 1.1f);
            invalid(a.push, sign * 1.1f);
        }
        invalid(a.low, 0.1f);
        invalid(a.high, 7);
        invalid(a.top, 0.049f);
        invalid(a.top, 10.01f);
        invalid(a.ramp, 0.49f);
        invalid(a.ramp, 101);
        invalid(a.exponent, 1);
        invalid(a.start_push, 0);
        invalid(a.base_speed, 0);
        if constexpr (GunHasSkills) {
            invalid(a.plain_speed, std::numeric_limits<float>::quiet_NaN());
            invalid(a.plain_speed, 2);
            invalid(a.plain_speed, 0.1f);  // Cannot reconcile with the zero speed.
        }
    }
    m.put8(GunInvert, 3);
    m.putf(Object + GunYaw.world, -2.75f);
    m.putf(Object + GunYaw.relative, 5.5f);
    m.putf(Object + GunPitch.low, -0.25f);
    m.putf(Object + GunPitch.high, 0.125f);
    m.putf(Object + GunYaw.speed, 0.75f);
    m.putf(Object + GunPitch.speed, 0.25f);
    if constexpr (GunHasSkills) {
        m.putf(Object + GunYaw.plain_speed, 0.5f);
        m.putf(Object + GunPitch.plain_speed, 0.125f);
    }
    auto gun = sample();
    require(gun && gun->inverted && gun->yaw.world == -2.75 && gun->yaw.relative == 5.5 &&
            gun->pitch.low == -0.25 && gun->pitch.high == 0.125, "gun fields mixed up");
    const auto stick = mag_gun::steer(*gun, {-2.8, -0.1}, 0.02);
    require(stick.x > 0 && stick.y < 0, "inverted gun steered the wrong way");
    if constexpr (GunHasSkills) {
        require(gun->yaw.top == 1.5 && gun->pitch.ramp == 10, "skill multiplier not applied per axis");
        install(m);
        gun = sample();
        require(gun && gun->yaw.ramp == 7.5 && std::abs(gun->pitch.top - 1.2) < 1e-6, "idle gun lost skill");
        install(m, Object + 0x1000);
        gun = sample();
        require(gun && gun->yaw.top == 1 && gun->pitch.ramp == 5, "another gun inherited skill");
    }
}

void fallback() {
    GunnerSeat g;
    equip(g);
    require(g.h.idle_tick() == Attached, "gun setup failed");
    mag_controls_set_window_capture(true, true);
    g.mount(true, true, "gun mount failed");
    mag_controls_push_relative_mouse(100, 0);
    require(g.poll(20'000'000).turret_right == 1, "initial turn missing");
    for (auto address : {GunPointer, Object + GunPitch.ramp, Object + GunYaw.top, GunInvertState}) {
        const auto saved = g.h.m.get32(address);
        g.h.m.put32(address, 0);
        if (address != GunPointer) g.poll(20'000'000);  // Exhaust the same-gun grace poll.
        mag_controls_push_relative_mouse(6, -3);
        auto read = g.poll(20'000'000);
        require(std::abs(read.turret_right - 0.1) < 1e-6 && std::abs(read.turret_up - 0.05) < 1e-6 &&
                read.look_right == read.turret_right, "bad gun did not fall back to speed stick");
        g.h.m.put32(address, saved);
        read = g.poll(20'000'000);
        require(!read.turret_right && !read.turret_up, "recovery replayed old movement");
    }
}

// Independent forward simulation. The adapter sees the result only at the next poll.
// A rotating base changes the relative angle and leaves the world direction fixed.
struct Axis {
    double top, ramp, world, relative, low{}, high{};
    double speed{}, push{}, step{}, correction{}, travel{};
    void write(Memory& m, const GunAxisLayout& f) const {
        m.putf(Object + f.top, top);
        m.putf(Object + f.ramp, ramp);
        m.putf(Object + f.world, world);
        m.putf(Object + f.relative, relative);
        m.putf(Object + f.low, low);
        m.putf(Object + f.high, high);
        m.putf(Object + f.speed, speed);
        m.putf(Object + f.push, push);
        m.putf(Object + f.step, step);
        m.putf(Object + f.correction, correction);
    }
    void advance(double input, double dt, double base = 0, double kick = 0.01) {
        const double p = std::abs(input);
        require(p <= 1, "push exceeded full stick");
        const double ceiling = 0.01 * p + (top - 0.01) * std::pow((p - 0.01) / 0.99, 2);
        if (push * input <= 0) speed = kick;
        push = input;
        speed = p ? std::min(ceiling, speed + ramp * p * dt) : 0;
        step = speed * dt < 0.0001 ? 0 : std::copysign(speed * dt, input);
        correction = -base;
        if (std::abs(high - low) >= 0.0005)
            step = std::clamp(relative + correction + step, low, high) - relative - correction;
        relative += step + correction;
        world = std::remainder(world + step, 2 * std::numbers::pi);
        travel += step;
    }
};

constexpr uint64_t Tick = 20'000'000;

void mount_gun(GunnerSeat& g) {
    equip(g);
    require(g.h.idle_tick() == Attached, "gun setup failed");
    mag_controls_set_window_capture(true, true);
    g.mount(true, true, "gun mount failed");
}

void polls() {
    GunnerSeat g;
    mount_gun(g);
    auto& m = g.h.m;
    m.putf(Object + GunYaw.push, -1);
    const auto start = [&] {
        mag_controls_push_relative_mouse(100, 0);
        require(g.poll(Tick).turret_right == 1, "flick missing");
    };
    start();
    require(g.poll(Tick, true).turret_right == 1, "second handler update lost the target");
    test_poll_ns += Tick;
    m.put32(Pad + 0x80, 0);
    g.h.idle_tick();  // Gun remains registered but its handler never runs.
    require(!g.poll(Tick).turret_right, "skipped poll retained the target");
    start();
    g.poll(Tick, false, true);  // Look already consumed before either seat handler.
    require(!g.poll(Tick).turret_right, "menu hold retained the target before lock release");

    // A missing reading breaks the streak needed to declare the gun disabled.
    m.putf(Object + GunYaw.push, 0);
    start();
    require(g.poll(Tick).turret_right, "disabled on first zero");
    m.put32(GunInvertState, 0);
    require(g.poll(Tick).turret_right, "gap lost pending push");
    m.put32(GunInvertState, 2);
    require(g.poll(Tick).turret_right, "nonconsecutive zeros disabled the gun");
    require(!g.poll(Tick).turret_right, "two consecutive zeros ignored");
}

void gap() {
    GunnerSeat g;
    mount_gun(g);
    auto& m = g.h.m;
    Axis yaw{1, 5, 0, 0}, pitch{0.6, 5, 0, 0};
    float last = 0;
    for (int i = 0; i < 50; ++i) {
        yaw.write(m, GunYaw);
        pitch.write(m, GunPitch);
        if (i == 25) m.bytes.erase(Object + GunYaw.world);
        if (i < 35) mag_controls_push_relative_mouse(8, i == 25 ? -12 : 0);
        auto r = g.poll(Tick, i == 25);
        if (i == 25) require(r.turret_right == last && !r.turret_up, "bad sample changed the stick");
        last = r.turret_right;
        yaw.advance(r.turret_left - r.turret_right, 0.02);
        pitch.advance(r.turret_down - r.turret_up, 0.02);
        if (i >= 24 && i < 35) require(std::abs(yaw.speed - 0.4) < 0.01, "sweep jerked across missing sample");
    }
    require(std::abs(yaw.travel + 0.28) < 0.000101 && std::abs(pitch.travel + 0.012) < 0.000101,
            "motion during unreadable poll was lost or counted twice");

    enum Change { None, Cleared, OtherGun, OtherVehicle, OtherState };
    for (auto change : {None, Cleared, OtherGun, OtherVehicle, OtherState}) {
        install(m);
        mag_controls_push_relative_mouse(100, 0);
        require(g.poll(Tick).turret_right == 1, "missing pre-gap turn");
        if (change == Cleared) m.put32(GunPointer, 0);
        if (change == OtherGun) install(m, Object + 0x1000);
        if (change == OtherVehicle) m.put8(Object + GunVehicle + 1, 8);
        if (change == OtherState) m.put8(State + StateId, 15);
        m.put32(GunInvertState, 0);
        mag_controls_push_relative_mouse(6, 0);
        auto r = g.poll(Tick);
        if (change == None) {
            require(r.turret_right == 1, "same gun lost first missing poll");
            mag_controls_push_relative_mouse(6, 0);
            r = g.poll(Tick);
        }
        require(std::abs(r.turret_right - 0.1) < 1e-6, "held past grace or across gun identity change");
        install(m);
        seat_state(m);
        require(!g.poll(Tick).turret_right, "fallback replayed stale counts");
    }
}

void inversion() {
    GunnerSeat g;
    mount_gun(g);
    for (bool actual : {false, true})
        for (bool late : {false, true}) {
            Axis pitch{0.6, 5, 0, 0};
            auto& m = g.h.m;
            pitch.write(m, GunPitch);
            m.put8(GunInvert, !actual);
            mag_controls_set_window_capture(true, false);
            mag_controls_set_window_capture(true, true);
            for (int n = 0; n < 45; ++n) {
                if (n == 10) m.putf(Object + GunPitch.push, -m.getf(Object + GunPitch.push));
                if (n < 30) mag_controls_push_relative_mouse(0, -4);
                auto r = g.poll(Tick);
                const double stick = r.turret_up - r.turret_down;
                if (n >= 3 && n < 30) require(actual ? stick < 0 : stick > 0, "pitch sign failed to converge or flapped");
                if (late) pitch.write(m, GunPitch);
                pitch.advance(actual ? stick : -stick, 0.02);
                if (!late) pitch.write(m, GunPitch);
            }
            require(std::abs(pitch.travel + 0.12) < 0.000101, "wrong flag ran away from the pitch target");
        }
}

void delay() {
    GunnerSeat g;
    mount_gun(g);
    // Publish before advancing for a two-poll delay, after advancing for one.
    for (int hz : {20, 30, 60, 100, 144})
        for (bool late : {false, true})
            for (int counts : {5, 20, 50, 80, 100}) {
                Axis yaw{1, 5, 0, 0};
                yaw.write(g.h.m, GunYaw);
                g.poll(300'000'000);
                mag_controls_push_relative_mouse(counts, 0);
                const double goal = counts * 0.001;
                double peak = 0;
                for (int n = 0; n < hz / 2; ++n) {
                    auto r = g.poll(1'000'000'000 / hz);
                    if (late) yaw.write(g.h.m, GunYaw);
                    yaw.advance(r.turret_left - r.turret_right, 1.0 / hz);
                    if (!late) yaw.write(g.h.m, GunYaw);
                    peak = std::max(peak, -yaw.travel);
                }
                std::cout.precision(10);
                std::cout << hz << " " << late << " " << goal << " " << -yaw.travel << " " << peak << "\n";
                require(peak <= goal * 1.05 + 0.000101, "delayed flick overshot");
                require(std::abs(-yaw.travel - goal) <= 0.000101, "delayed flick lost travel");
            }
}

void steering() {
    Axis ref{1, 5, 0, 0};
    ref.advance(1, 0.02);
    ref.advance(1, 0.02);
    require(ref.speed > 0.2, "ramp never built");
    ref.advance(0, 0.02);
    require(!ref.speed && !ref.step, "centred gun coasted");
    ref.advance(1, 0.02);
    ref.advance(-1, 0.02);
    require(std::abs(ref.speed - (0.01 + 5 * 0.02)) < 1e-9, "reverse kept speed");
    ref.advance(-0.02, 0.02);
    require(!ref.step && ref.speed > 0, "tiny step was not dropped");

    // Same requested speed, different acceleration needed. A cold, slow ramp needs
    // more stick even though the two guns have identical top speeds.
    MagGun gun{};
    gun.yaw.top = 1;
    gun.yaw.ramp = 5;
    const auto turn = [&] { return mag_gun::steer(gun, {-0.001, 0}, 0.01).x; };
    const double cold = turn();
    gun.yaw.ramp = 20;
    const double fast = turn();
    gun.yaw.ramp = 5;
    gun.yaw.speed = 0.03;
    gun.yaw.push = -0.25;
    require(cold > fast + 0.1 && std::abs(turn() - fast) < 1e-8, "steering ignored live ramp or speed");
    gun.yaw.push = 0.25;
    require(turn() == cold, "reverse assumed the old ramp");
    mag_gun::Target target;
    gun.pitch.top = 0.4;
    auto wanted = target.move(gun, 4, 4, 1);
    require(wanted.yaw == -0.25 && wanted.pitch == -0.1, "lead cap did not use each axis's top speed");
    wanted = target.move(gun, -0.001, 0, 20'000'001);
    require(std::abs(wanted.yaw + 0.249) < 1e-9, "one count reset the target or met stored excess");
    wanted = target.move(gun, 0, 0, 250'000'001);
    require(wanted.yaw < 0 && !wanted.pitch, "idle deadline was not per axis");
    require(!target.move(gun, 0, 0, 270'000'001).yaw, "lead outlived 250 ms");

    gun.yaw.world = 0.5;
    gun.yaw.low = -0.3;
    gun.yaw.high = 0.3;
    gun.yaw.relative = 0.29;
    wanted = target.move(gun, -1, 0, 280'000'001);
    require(std::abs(wanted.yaw - 0.51) < 1e-9, "new motion after expiry used a stale world angle");
    gun.yaw.relative = 0.3;
    gun.yaw.world = 0.51;
    require(!mag_gun::steer(gun, {1, 0}, 0.02).x, "nonzero speed kept pushing at the stop");
    wanted = target.move(gun, 0.001, 0, 300'000'001);
    require(std::abs(wanted.yaw - 0.509) < 1e-9, "backing off a stop met stored excess");

    // Every integral game frequency, both ends of the possible startup kick,
    // and goals straddling the smallest turn the gun retains.
    for (int hz = 20; hz <= 144; ++hz)
        for (double kick : {0.0, 0.01})
            for (double goal : {0.00009, 0.0001, 0.000101, 0.00019, 0.001, 0.025, 0.17, 0.35}) {
                Axis a{0.5, 5, 0, 0};
                MagGun g{};
                g.yaw.top = a.top;
                g.yaw.ramp = a.ramp;
                double push = 0;
                for (int n = 0; n < hz * 2; ++n) {
                    g.yaw.world = a.world;
                    g.yaw.push = a.push;
                    g.yaw.speed = a.speed;
                    push = mag_gun::steer(g, {goal, 0}, 1.0 / hz).x;
                    require(push <= 0, "steering oscillated");
                    a.advance(-push, 1.0 / hz, 0, kick);
                    require(a.travel <= goal + 1e-9, "steering overshot");
                }
                require(push == 0 && goal - a.travel <= 0.000100001, "tiny error hung or kept stick active");
            }
}

void angles() {
    GunnerSeat g;
    equip(g);
    require(g.h.idle_tick() == Attached, "gun setup failed");
    mag_controls_set_window_capture(true, true);
    g.mount(true, true, "gun mount failed");
    auto& m = g.h.m;
    m.putf(Tuning + 8, 0.10f);
    m.putf(Tuning + 0x0C, 0.90f);
    m.putf(Tuning + 0x14, 0.30f);
    const auto run = [&](const char* name, int hz, int mouse, int rate, bool bunker, bool invert,
                         int pause_ms = 0, bool hitch = false, bool stops = false, bool gains = false) {
        Axis yaw{bunker ? 0.5 : 1, 5, -3.13, 0.4, 0, 0.0004}, pitch{bunker ? 0.4 : 0.6, 5, 0.25, 0.1};
        if (stops) {
            yaw.low = 0.375;
            yaw.high = 0.7;
            pitch.low = 0.082;
            pitch.high = 0.2;
        }
        m.put8(GunInvert, invert);
        // Expire the previous case and publish the new starting pose.
        yaw.write(m, GunYaw);
        pitch.write(m, GunPitch);
        g.poll(300'000'000);
        int counts = 0, tick = 0;
        uint64_t ns = 0;
        double goal_x = 0, goal_y = 0;
        bool paused = false, hitched = false;
        constexpr uint64_t Second = 1'000'000'000;
        while (ns < 1400'000'000) {
            uint64_t elapsed = hz ? Second / hz : std::array{7, 13, 42, 19, 50, 9}[tick % 6] * 1'000'000;
            if (hitch && !hitched && ns >= Second / 3) {
                hitched = true;
                elapsed = 300'000'000;
            }
            const bool pause = !paused && pause_ms && ns >= Second / 2;
            if (pause) {
                elapsed = pause_ms * 1'000'000;
                paused = true;
            }
            ns += elapsed;
            ++tick;
            const uint64_t active = ns - (paused ? pause_ms * 1'000'000 : 0);
            const int events = int(std::min(active, Second) * mouse / Second);
            const int next = events * rate / mouse;
            const int delta = next - counts;
            counts = next;
            if (delta) mag_controls_push_relative_mouse(delta, -delta);
            const auto read = g.poll(elapsed);
            const double x = read.turret_right - read.turret_left, y = read.turret_up - read.turret_down;
            require(read.turret_taken && x >= 0 && (invert != gains ? y <= 0 : y >= 0), "wrong sign or inversion");
            require(std::abs(read.look_right - std::min(1.0, delta * (gains ? 0.0015 : 0.001) /
                        std::min(0.1, elapsed / 1e9) / 3)) < 1e-5, "passenger stick changed");
            goal_x = stops ? -std::min(0.025, counts * 0.001) : -counts * (gains ? 0.0015 : 0.001);
            goal_y = stops ? -std::min(0.018, counts * 0.001) : counts * (gains ? 0.00125 : -0.001);
            const double dt = elapsed / 1e9;
            yaw.advance(-x, dt, stops ? 0 : 0.2 * dt);
            pitch.advance(invert ? y : -y, dt, stops ? 0 : -0.1 * dt);
            require(yaw.travel >= goal_x - 1e-6 && std::abs(pitch.travel) <= std::abs(goal_y) + 1e-6,
                    "overshot the current count total");
            if (!pause && !stops && !hitch && hz && ns > Second / 8 && ns < Second && !pause_ms) {
                require(x > 0 && y != 0, "steady mouse movement restarted the ramp");
                require(yaw.speed < 2 * rate * 0.0015, "steady sweep jerked");
            }
            if (ns > 1300'000'000) require(!x && !y, "push survived the deadline");
            yaw.write(m, GunYaw);
            pitch.write(m, GunPitch);
        }
        std::cout << name << " " << hz << " " << mouse << " " << rate << " " << goal_x << " " << yaw.travel
                  << " " << goal_y << " " << pitch.travel << "\n";
        require(counts == rate && std::abs(yaw.travel - goal_x) < 0.000101 &&
                std::abs(pitch.travel - goal_y) < 0.000101, "missed world target");
    };
    for (int mouse : {125, 500, 1000})
        for (int rate : {40, 80}) {
            run("vehicle", 144, mouse, rate, false, true);
            run("bunker", 20, mouse, rate, true, false);
        }
    run("sweep", 60, 1000, 400, false, false);
    run("pause20", 60, 500, 200, false, false, 20);
    run("pause50", 30, 125, 200, true, true, 50);
    run("uneven", 0, 1000, 250, true, false);
    run("hitch", 0, 125, 200, false, true, 0, true);
    run("stops", 60, 500, 80, true, false, 0, false, true);
    // One count back during the ramp should reduce the final turn by one count.
    // A saturated flick, on the other hand, runs out of time before reaching the cap.
    for (int counts : {50, 100, 150, 1000}) {
        Axis a{1, 5, 0, 0};
        a.write(m, GunYaw);
        g.poll(300'000'000);
        Axis full{1, 5, 0, 0};
        for (int n = 0; n < 30; ++n) {
            if (n == 0) mag_controls_push_relative_mouse(counts, 0);
            if (n == 1 && counts == 50) mag_controls_push_relative_mouse(-1, 0);
            const auto read = g.poll(10'000'000);
            require(!read.turret_left, "one count reversed the entire turn");
            a.advance(-read.turret_right, 0.01);
            a.write(m, GunYaw);
            if (n < 25) full.advance(-1, 0.01);
            if (n >= (counts == 50 ? 26 : 25)) require(!read.turret_right, "flick kept turning at the deadline");
        }
        const double goal = counts == 50 ? -0.049 : -std::min(0.25, counts * 0.001);
        std::cout << (counts == 50 ? "reverse" : "flick") << " 100 0 " << counts << " " << goal << " "
                  << a.travel << " 0 0\n";
        require(std::abs(a.travel - std::max(goal, full.travel)) < 0.000101, "wrong net turn or early flick cutoff");
    }
    auto profile = mag_game_controls_default_profile();
    profile.mouse.radians_per_count = 0.002;
    profile.mouse.x_gain = 0.75;
    profile.mouse.y_gain = 0.625;
    profile.mouse.invert_y = true;
    g.h.adapter->request_profile(profile);
    g.poll();
    mag_controls_set_window_capture(true, true);
    run("profile", 60, 500, 160, false, true, 0, false, false, true);
}
}  // namespace guns
