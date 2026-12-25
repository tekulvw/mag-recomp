// Scenarios and expectations for the actual frame_clock() loop (see frame_clock_present_once.h).
static int failures;
#define CHECK(cond) do { if (!(cond)) { std::printf("FAIL %s: %s\n", w.s.name, #cond); ++failures; } } while (0)

struct Result { unsigned long flips = 0, presents = 0, missed = 0, repeated = 0, boot = 0, ticks = 0; double fps = 0; };

static Result run(const Scenario& s, bool repeats = false)
{
    setenv("MAG_REPEAT_PRESENTS", repeats ? "1" : "0", 1);
    w = World{};
    w.s = s;
    try { frame_clock(nullptr); } catch (Stop) {}
    Result r;
    r.flips = w.receipts.count;
    r.ticks = w.ticks;
    w.presents.resize(r.flips + 1);
    r.boot = w.presents[0];
    for (unsigned long i = 1; i <= r.flips; ++i) {
        r.presents += w.presents[i];
        r.repeated += w.presents[i] > 1;
        r.missed += w.presents[i] == 0;
    }
    r.fps = r.flips / s.seconds;
    double sum = 0, square = 0;
    const size_t n = w.first_shown.size() > 1 ? w.first_shown.size() - 1 : 1;
    for (size_t i = 1; i < w.first_shown.size(); ++i) {
        const double d = w.first_shown[i] - w.first_shown[i - 1];
        sum += d;
        square += d * d;
    }
    const double mean = sum / n, spread = std::sqrt(std::max(0.0, square / n - mean * mean));
    std::printf("%-38s %-8s new fps=%5.1f presents/s=%5.1f repeated=%-4lu missed=%lu vblanks=%lu "
                "interval %.1f+-%.1f ms\n", s.name, repeats ? "repeats" : "once", r.fps, r.presents / s.seconds,
                r.repeated, r.missed, r.ticks, mean, spread);
    return r;
}

int main()
{
    std::setvbuf(stdout, nullptr, _IONBF, 0);
    struct { const char* name; bool waits; double render, walk; } guests[] = {
        {"flip every tick", true, 5, 0.5}, {"flip every other tick", true, 25, 3},
        {"free-running, 40 fps", false, 25, 1}, {"free-running, 100 fps", false, 10, 1}};
    for (const double hz : {59.94, 60.0, 62.5, 120.0, 144.0, 0.0})
        for (const auto& guest : guests) {
            char name[64];
            std::snprintf(name, sizeof name, "%.5g Hz, %s", hz, guest.name);
            Scenario s;
            s.name = name; s.refresh_hz = hz; s.waits_for_flip = guest.waits;
            s.render_ms = guest.render; s.walk_ms = guest.walk;
            const Result old = run(s, true);
            const Result now = run(s);
            // One present for each guest flip: none repeated, none left out (the last may be cut
            // off by the end of the run).
            CHECK(now.repeated == 0);
            CHECK(now.presents + 1 >= now.flips && now.missed <= 1);
            CHECK(w.max_delay < 1);   // a flip still reaches the display queue as soon as it is walked
            // The guest loses nothing by it. A clock that keeps up gives the same vblanks (within the
            // tick or two the end of the run cuts off); one that vsync holds back gives no fewer.
            CHECK(now.flips + 1 >= old.flips);
            CHECK(now.ticks + 2 >= old.ticks && now.ticks <= s.seconds * 62.5 + 2);
        }

    // MAG_REPEAT_PRESENTS=1 is the old path: this scenario repeats most flips there.
    Scenario repeats;
    repeats.name = "switch"; repeats.refresh_hz = 62.5; repeats.render_ms = 25; repeats.walk_ms = 3;
    CHECK(run(repeats, true).repeated > 1000);

    // Repeats that are needed: until the first flip the window is presented at the idle cadence.
    Scenario boot;
    boot.name = "boots for 10 s"; boot.first_flip_at_ms = 10000; boot.refresh_hz = 144;
    const Result before = run(boot, true), after = run(boot);
    CHECK(after.boot == before.boot && after.boot > 1000);
    CHECK(after.repeated == 0 && after.missed <= 1);

    // A flip prepared without queueing it is never pending; the outer pass alone presents it.
    Scenario prepared;
    prepared.name = "prepared flips"; prepared.prepares = true; prepared.waits_for_flip = false; prepared.render_ms = 20;
    const Result p = run(prepared);
    CHECK(p.flips > 1000 && p.repeated == 0 && p.missed <= 1);

    // A guest that stops flipping: its last picture was presented, and as before nothing follows.
    Scenario frozen;
    frozen.name = "frozen after 10 s"; frozen.freeze_at_ms = 10000;
    for (const bool old : {true, false}) {
        const Result f = run(frozen, old);
        CHECK(f.flips > 100 && w.presents[f.flips] >= 1 && w.presents[f.flips] <= (old ? 2u : 1u));
    }

    std::printf("[frame_clock_present_once] %s (%d failed)\n", failures ? "FAIL" : "PASS", failures);
    return failures != 0;
}
