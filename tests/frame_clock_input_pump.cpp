// Scenarios and expectations for the actual frame_clock() loop (see frame_clock_input_pump.h).
static int failures;
#define CHECK(cond) do { if (!(cond)) { std::printf("FAIL %s: %s\n", w.s.name, #cond); ++failures; } } while (0)

static void run(const Scenario& s)
{
    w = World{};
    w.s = s;
    try { frame_clock(nullptr); } catch (Stop) {}
    const double sec = w.t / 1000;
    w.taps = (int)sec - 1;
    std::printf("%-34s pumps/10s=%6.1f frames/s=%5.1f vblanks/s=%5.2f longest gap=%7.1f ms frames per pump<=%-3u "
                "burst<=%-3u taps %d/%d\n", s.name, w.pumps * 10 / sec, w.presents / sec, w.ticks / sec,
                w.max_pump_gap, w.max_frames_since_pump, w.max_burst, w.seen, w.taps);
}

int main()
{
    std::setvbuf(stdout, nullptr, _IONBF, 0);
    const double rates[] = {59.94, 60, 62, 75, 120, 144, 0};
    for (const bool waits : {true, false})
        for (const double hz : rates) {
            char name[64];
            std::snprintf(name, sizeof name, "%s, %s%.5g Hz", waits ? "flip-paced title" : "free-running title",
                          hz ? "" : "no vsync wait, ", hz);
            Scenario s;
            s.name = name; s.refresh_hz = hz; s.waits_for_flip = waits;
            run(s);
            CHECK(w.max_frames_since_pump <= 1);   // the window is pumped for every displayed frame
            CHECK(w.max_pump_gap < 40);
            CHECK(w.seen >= w.taps);
            CHECK(w.settings_polls == w.pumps);
            CHECK(!w.reentered);
            CHECK(w.max_burst <= 240);
            // The guest's vblank rate is what it was: 1000/16 ms, or about the display's when presents
            // hold every tick longer than that.
            CHECK(w.ticks / (w.t / 1000) > (hz > 0 && hz < 62.5 ? hz * 0.97 : 62.4) && w.ticks / (w.t / 1000) < 62.6);
        }

    // A walker slower than the tick starves the pump at any refresh rate.
    Scenario slow;
    slow.name = "20 ms FIFO walk, 144 Hz"; slow.refresh_hz = 144; slow.walk_ms = 20; slow.render_ms = 0; slow.waits_for_flip = false;
    run(slow);
    CHECK(w.max_frames_since_pump <= 1);
    CHECK(w.max_pump_gap < 60);
    CHECK(w.seen >= w.taps);

    // One 2 s host stall: every vblank it held back is still delivered, so guest time does not slip.
    Scenario stall;
    stall.name = "2 s stall, 144 Hz"; stall.refresh_hz = 144; stall.stall_at_ms = 10000; stall.stall_ms = 2000;
    run(stall);
    CHECK(w.max_burst >= 120 && w.max_burst <= 240);
    CHECK(w.ticks / (w.t / 1000) > 62.4);

    // Closing the window ends the session within a frame or two, whatever the backlog.
    Scenario close;
    close.name = "window closed at 90 s, 60 Hz"; close.close_at_ms = 90000;
    run(close);
    CHECK(w.closed && w.t < 90040);

    std::printf("[frame_clock_input_pump] %s (%d failed)\n", failures ? "FAIL" : "PASS", failures);
    return failures != 0;
}
