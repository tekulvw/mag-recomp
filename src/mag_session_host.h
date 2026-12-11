#pragma once
/* Host CPU contention for the session monitor (docs/player-settings.md, "Host CPU").
 *
 * Once a second the summary writer reads how busy the whole computer's CPUs were, how much CPU
 * time MAG's own process used, and, where the operating system says so cheaply, how many threads
 * were ready to run. The monitor turns the readings' change into each minute's share and each FPS
 * drop's share, so a report can tell a slow game from a computer busy with something else. The
 * readings are cumulative, so a late or missed second loses nothing; nothing here runs per frame.
 *
 * Sources:
 * - Linux: /proc/stat (the "cpu" line's busy and idle time, and procs_running, the threads ready
 *   to run now) and CLOCK_PROCESS_CPUTIME_ID.
 * - macOS: host_statistics(HOST_CPU_LOAD_INFO) and CLOCK_PROCESS_CPUTIME_ID; no runnable count.
 * - Windows: GetSystemTimes and GetProcessTimes; no runnable count.
 *
 * One thread's CPU time (the threads the monitor follows, src/mag_session_monitor.h): a thread
 * takes a ThreadClock on itself, and any thread reads it later. Linux pthread_getcpuclockid, macOS
 * thread_info(THREAD_BASIC_INFO), Windows GetThreadTimes on a duplicate of the thread's handle. */
#include <cstdint>

namespace mag::session::machine {

struct Sample {
    bool ok = false;
    uint64_t busy_ns = 0, total_ns = 0;  /* every logical CPU's busy time, and busy plus idle, cumulative */
    uint64_t process_ns = 0;             /* this process's CPU time (user and system), cumulative */
    int runnable = -1;                   /* threads ready to run now, system-wide; -1 when not known */
    unsigned cpus = 0;                   /* logical CPUs */
};

/* This computer's readings now. False (and ok false) when the system's counters cannot be read. */
bool sample(Sample &out);

/* A way to read one thread's CPU time from any thread. */
struct ThreadClock {
    bool ok = false;
    uint64_t handle = 0;  /* the platform's: a clockid_t, a mach port or a HANDLE */
};
/* The calling thread's clock. Taken once; never released (the threads it is for live as long as
 * the process). */
ThreadClock this_thread_clock();
/* That thread's CPU time (user and system), cumulative. False when it cannot be read. */
bool thread_cpu_ns(const ThreadClock &clock, uint64_t &out);

}  // namespace mag::session::machine
