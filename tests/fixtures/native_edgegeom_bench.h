/* Built only by bench_edgegeom_ring.py. One FIFO alternates between short
 * bursts and stalls. In the chained case each release needs the previous
 * job's hole. Independent releases instead need only their own waiting job.
 * Distinct words share a coherence line, as with 16-byte label spacing. */
#include <ctime>
#ifdef __linux__
#include <sys/prctl.h>
#elif defined(_WIN32)
#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#include <timeapi.h>
#endif

extern bool mag_edgegeom_bench_sleep(uint64_t ns);

// Two additional candidates confined to the synthetic executable.
static bool spin_first, short_sleep;
bool mag_edgegeom_bench_pause(uint64_t elapsed_ns) {
    if (spin_first && elapsed_ns < 32'000) {
#if defined(__x86_64__) || defined(__i386__)
        __builtin_ia32_pause();
#elif defined(__aarch64__)
        __asm__ volatile("yield");
#else
        std::atomic_signal_fence(std::memory_order_seq_cst);
#endif
        return true;
    }
    if (!short_sleep) return false;
    mag_edgegeom_bench_sleep(20'000);
    return true;
}

namespace {
using Clock = std::chrono::steady_clock;
constexpr unsigned workers = 4, rounds = 600;
constexpr uint32_t labels = 0xB0000600u;
struct alignas(128) Slot {
    std::atomic<unsigned> ready{}, done{};
    std::atomic<bool> free{};
    Clock::time_point released;
    double latency[rounds], cpu_seconds;
};
thread_local Slot* slot;
thread_local unsigned sequence;

void sample(uint32_t ea) {
    if (!refreshes) {
        slot->ready.store(sequence);
        slot->ready.notify_one();
        return;  // the first sample was already full when we announced readiness
    }
    if (slot->free.load(std::memory_order_acquire)) guest_put32(ea, release_cursor);
}

void await_job(std::atomic<unsigned>& counter, unsigned target) {
    for (unsigned n; (n = counter.load()) < target;) counter.wait(n);
}

double thread_seconds() {
#ifdef _WIN32
    FILETIME created{}, exited{}, kernel{}, user{};
    if (!GetThreadTimes(GetCurrentThread(), &created, &exited, &kernel, &user)) std::abort();
    auto ticks = [](FILETIME t) { return (uint64_t(t.dwHighDateTime) << 32) | t.dwLowDateTime; };
    return (ticks(kernel) + ticks(user)) * 1e-7;
#else
    timespec t{};
    if (clock_gettime(CLOCK_THREAD_CPUTIME_ID, &t)) std::abort();
    return t.tv_sec + t.tv_nsec * 1e-9;
#endif
}

// Dedicated worker threads exit after each trial. Never alter the consumer
// or game threads. Fail a mislabeled trial instead of timing the wrong slack.
void set_worker_slack(const char* slack) {
#ifdef __linux__
    if (std::strcmp(slack, "50000") && std::strcmp(slack, "1")) std::abort();
    const unsigned long ns = std::strtoul(slack, nullptr, 10);
    if (prctl(PR_SET_TIMERSLACK, ns, 0UL, 0UL, 0UL) != 0) {
        std::perror("PR_SET_TIMERSLACK");
        std::exit(EXIT_FAILURE);
    }
    const int actual = prctl(PR_GET_TIMERSLACK, 0UL, 0UL, 0UL, 0UL);
    if (actual != static_cast<int>(ns)) {
        std::fprintf(stderr, "worker timer slack requested=%lu ns observed=%d ns\n", ns, actual);
        std::exit(EXIT_FAILURE);
    }
#else
    if (std::strcmp(slack, "native")) std::abort();
#endif
}

void calibrate(const char* slack) {
    set_worker_slack(slack);
    constexpr unsigned samples = 2000;
    for (unsigned us : {20u, 50u, 250u}) {
        std::vector<double> elapsed(samples);
        unsigned fallbacks = 0;
        mag_edgegeom_bench_sleep(us * 1000);
        for (double& delay : elapsed) {
            const auto start = Clock::now();
            if (!mag_edgegeom_bench_sleep(us * 1000)) ++fallbacks;
            delay = std::chrono::duration<double, std::micro>(Clock::now() - start).count();
        }
        std::sort(elapsed.begin(), elapsed.end());
        std::printf("worker_slack_ns=%s request_us=%u n=%u p50_us=%.2f p99_us=%.2f sleep1_fallbacks=%u\n",
                    slack, us, samples, elapsed[samples / 2 - 1], elapsed[samples * 99 / 100 - 1], fallbacks);
    }
}

int benchmark(const char* mode, const char* candidate, const char* slack) {
#ifdef _WIN32
    // Match the engine's process-local timer requests in this headless executable.
    struct Resolution {
        bool active = timeBeginPeriod(1) == 0;
        ~Resolution() { if (active) timeEndPeriod(1); }
    } resolution;
    PROCESS_POWER_THROTTLING_STATE state{};
    state.Version = 1;
    state.ControlMask = 0x4;  // PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION
    const BOOL applied = SetProcessInformation(GetCurrentProcess(), ProcessPowerThrottling, &state, sizeof state);
    std::fprintf(stderr, "timer_1ms=%d honor_resolution=%d\n", int(resolution.active), int(applied));
#endif
    if (!std::strcmp(mode, "timers")) {
        std::thread(calibrate, slack).join();
        return 0;
    }
    spin_first = !std::strcmp(candidate, "spin");
    short_sleep = !std::strcmp(candidate, "short");
    Slot slots[workers];
    const bool chained = !std::strcmp(mode, "chain");
    const char* budget = std::getenv("MAG_NATIVE_EDGEGEOM_RING_WAIT");
    const bool fallback = budget && !std::strcmp(budget, "0");
    std::latch start(workers + 1);
    std::thread threads[workers];
    for (unsigned i = 0; i < workers; ++i) threads[i] = std::thread([&, i] {
        set_worker_slack(slack);
        slot = &slots[i];
        sample_label = sample;
        auto draw = wind_triangle();
        put32(draw.userdata, 0x98, 0x70000000 + 256 * i);
        const uint32_t label = labels + 16 * i;
        start.arrive_and_wait();
        const double cpu = thread_seconds();
        for (sequence = 1; sequence <= rounds; ++sequence) {
            reset();
            const bool wrap = (sequence + i) % 2;
            const uint32_t blocked = wrap ? 0xCF000080u : 0xCF000180u;
            ring(0xCF000000u, 0xCF010000u, wrap ? 0xCF010000u : 0xCF000100u, blocked, label, i);
            guest_put32(label, blocked);
            slot->free.store(false);
            const bool handled = mag_payload_override(make_context(draw, true, i), kJobEntry);
            if (handled == fallback || !refreshes) std::abort();
            if (fallback) {
                // Real refusal, then only model the original's busy label poll.
                while (!slot->free.load(std::memory_order_acquire)) {}
                placed = Clock::now();
            }
            slot->latency[sequence - 1] =
                std::chrono::duration<double, std::micro>(placed - slot->released).count();
            slot->done.store(sequence);
            slot->done.notify_one();
        }
        slot->cpu_seconds = thread_seconds() - cpu;
    });
    // One worker waits through roughly four successive gaps. Synthetic
    // bursts put 22%, 44%, 34% of rolling sums in the <1, 1-4, 4-8 ms
    // bands. Timers and probe costs can push the longest waits past 8 ms.
    constexpr unsigned gaps[] = {
        22, 83, 141, 35, 62, 130, 72, 29, 90, 45, 110, 51, 20,
        650, 355, 812, 261, 430, 720, 510, 220, 831, 388, 461, 635,
        545, 287, 674, 850, 310, 710, 1450, 1230, 1640, 1120, 1150,
        1640, 820, 1581, 1100, 1220, 1810, 2220, 2600, 860, 890,
        1840, 1170, 1440, 1100
    };
    const auto begin = Clock::now();
    start.arrive_and_wait();
    unsigned step = 0;
    for (unsigned n = 1; n <= rounds; ++n) for (unsigned i = 0; i < workers; ++i) {
        auto& s = slots[i];
        await_job(s.ready, n);
        // Model FIFO work, keeping the consumer off the workers' timers.
        // Sleeping here let timer coalescing change the release cadence.
        using namespace std::chrono;
        const auto due = Clock::now() + microseconds(gaps[step++ % std::size(gaps)]);
        while (Clock::now() < due) {}
        const uint32_t ea = labels + 16 * i;
        // Model the coherent vm_write32 store. The shared payload is atomic
        // so the synthetic label GET needs no access to another worker's map.
        spu_lockline_lock();
        s.released = Clock::now();
        s.free.store(true, std::memory_order_release);
        if (spu_coh_is_reserved(ea)) spu_coh_notify_write(ea);
        spu_lockline_unlock();
        if (chained) await_job(s.done, n);
    }
    for (auto& t : threads) t.join();
    const double seconds = std::chrono::duration<double>(Clock::now() - begin).count();
    double cores = 0;
    for (const auto& s : slots) cores += s.cpu_seconds / seconds;
    std::vector<double> delays;
    for (auto& s : slots) delays.insert(delays.end(), s.latency, s.latency + rounds);
    double mean = 0;
    for (double d : delays) mean += d / delays.size();
    std::sort(delays.begin(), delays.end());
    if (delays.front() < 0) std::abort();
    const size_t n = delays.size();
    std::printf("%s n=%zu p50_us=%.2f p99_us=%.2f mean_us=%.2f jobs_s=%.1f worker_cores=%.2f\n",
                mode, n, delays[n / 2 - 1], delays[99 * n / 100 - 1], mean, n / seconds, cores);
    mag_extension()->stop();
    return failures ? 1 : 0;
}
}
