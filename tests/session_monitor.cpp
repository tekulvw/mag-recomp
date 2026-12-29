// Synthetic tests and the overhead microbenchmark of the session performance monitor
// (src/mag_session_monitor.h). Usage: session_monitor <empty scratch folder>
// Writes <scratch>/model.json (a summary built from made-up frame times) and, through the
// process-wide monitor, <scratch>/session-engine.json, which the Python test parses.
#include "mag_session_monitor.h"
#include <array>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <sstream>
#include <string>
#include <thread>
#ifndef _WIN32
#include <arpa/inet.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <unistd.h>
#endif

using namespace mag::session;
static int failures = 0;
#define CHECK(c) do { if (!(c)) { std::fprintf(stderr, "%s:%d: CHECK(%s)\n", __FILE__, __LINE__, #c); ++failures; } } while (0)
#define NEAR(a, b, tolerance) CHECK(std::fabs(double(a) - double(b)) <= (tolerance))

static constexpr uint64_t ms = 1000000;  // nanoseconds

static void buckets() {
    for (size_t b = 0; b < bucket_count; ++b) {
        CHECK(bucket_of(bucket_low_us(b)) == b);
        if (b + 1 < bucket_count) {
            CHECK(bucket_of(bucket_high_us(b) - 1) == b);
            CHECK(bucket_high_us(b) > bucket_low_us(b));
        }
    }
    CHECK(bucket_of(0) == 0);
    CHECK(bucket_of(16666) == 33);
    CHECK(bucket_of(10000000) == bucket_count - 1);
    Histogram h{};
    CHECK(percentile_ms(h, 50) == 0);
    h[bucket_of(16666)] = 99;
    h[bucket_of(120000)] = 1;
    NEAR(percentile_ms(h, 50), 16.75, 0.3);
    NEAR(percentile_ms(h, 100), 130, 0.01);  // the top of the 120 ms bucket
}

static Monitor &frames(Monitor &m, uint64_t &t, size_t count, uint64_t step) {
    for (size_t i = 0; i < count; ++i) { t += step; m.frame(t); }
    return m;
}

static void counters(const char *scratch) {
    const uint64_t start = 5 * ms;
    Monitor m(start);
    m.set_default_phase(MAG_SESSION_PHASE_MENU);
    uint64_t t = start + 100 * ms;
    m.frame(t);  // the first frame only starts timing, and enters the default phase
    Snapshot s = m.snapshot(t);
    CHECK(s.frames == 0);
    CHECK(s.phase == MAG_SESSION_PHASE_MENU);
    NEAR(s.phase_seconds[MAG_SESSION_PHASE_STARTING], 0.1, 1e-6);
    frames(m, t, 1000, 16666667);
    m.set_phase(MAG_SESSION_PHASE_MATCH, t);
    frames(m, t, 10, 60 * ms);
    frames(m, t, 2, 300 * ms);
    frames(m, t, 1, 40 * ms);
    frames(m, t, 20, 55 * ms);  // more hitches than the list keeps
    s = m.snapshot(t);
    CHECK(s.frames == 1033);
    CHECK(s.slow[0] == 33);  // over 33 ms: 10 + 2 + 1 + 20
    CHECK(s.slow[1] == 32);
    CHECK(s.slow[2] == 2);
    CHECK(s.slow[3] == 2);
    NEAR(s.max_ms, 300, 1e-6);
    CHECK(s.hitches.size() == worst_hitches);
    NEAR(s.hitches[0].ms, 300, 1e-6);
    NEAR(s.hitches[1].ms, 300, 1e-6);
    NEAR(s.hitches[2].ms, 60, 1e-6);
    NEAR(s.hitches.back().ms, 55, 1e-6);
    CHECK(s.hitches[0].phase == MAG_SESSION_PHASE_MATCH);
    NEAR(s.hitches[0].at_s, (double(t - start) / 1e9) - 0.04 - 20 * 0.055 - 0.3, 1e-3);
    NEAR(percentile_ms(s.histogram, 50), 16.6, 0.5);
    NEAR(percentile_ms(s.histogram, 99), 60.3, 0.7);  // the 1023rd of 1033 frames is one of the ten 60 ms ones
    NEAR(s.frame_seconds, 1000 * 0.016666 + 0.6 + 0.6 + 0.04 + 1.1, 0.01);
    NEAR(s.phase_seconds[MAG_SESSION_PHASE_MENU], 1000 * 0.0166667, 1e-3);
    NEAR(s.phase_seconds[MAG_SESSION_PHASE_MATCH], 0.6 + 0.6 + 0.04 + 1.1, 1e-3);
    CHECK(s.minutes.empty());
    // A clock that does not advance is not a frame.
    m.frame(t);
    CHECK(m.snapshot(t).frames == 1033);

    // Per-minute series: 150 s at 60 fps with a snapshot every 10 s gives two whole minutes. The
    // audio counters (cumulative) rise by 2 underruns in the first minute and 5 in the second.
    Monitor minutes(0);
    uint64_t u = 1;
    minutes.frame(u);
    uint64_t running[MAG_SESSION_AUDIO_COUNTER_COUNT] = {};
    for (int block = 0; block < 15; ++block) {
        frames(minutes, u, 600, 16666667);
        running[MAG_SESSION_AUDIO_PERIODS] += 1875;
        if (block == 2) running[MAG_SESSION_AUDIO_UNDERRUNS] += 2;
        if (block == 8) running[MAG_SESSION_AUDIO_UNDERRUNS] += 5, running[MAG_SESSION_AUDIO_LATE_PERIODS] += 1;
        minutes.audio(running, 0, 0, 48000, "synthetic");
        minutes.snapshot(u);
    }
    s = minutes.snapshot(u);
    CHECK(s.minutes.size() == 2);
    if (s.minutes.size() == 2) {
        CHECK(s.minutes[0].index == 0 && s.minutes[1].index == 1);
        NEAR(double(s.minutes[0].frames) / s.minutes[0].seconds, 60, 0.5);
        NEAR(s.minutes[1].p50_ms, 16.75, 0.3);
        NEAR(s.minutes[0].max_ms, 16.666, 0.01);
        CHECK(s.minutes[0].over_50ms == 0);
        CHECK(s.minutes[0].audio_seen && s.minutes[0].audio[MAG_SESSION_AUDIO_UNDERRUNS] == 2);
        CHECK(s.minutes[1].audio[MAG_SESSION_AUDIO_UNDERRUNS] == 5 && s.minutes[1].audio[MAG_SESSION_AUDIO_LATE_PERIODS] == 1);
        const std::string series = summary_json(s);
        CHECK(series.find("\"audio\": {\"underruns\": 2, \"starved_frames\": 0, \"late_periods\": 0") != std::string::npos);
        CHECK(series.find("\"audio\": {\"underruns\": 5, \"starved_frames\": 0, \"late_periods\": 1") != std::string::npos);
    }
    // A minute without audio trouble carries no audio entry.
    Monitor quiet(0);
    const uint64_t delivered[MAG_SESSION_AUDIO_COUNTER_COUNT] = {11250, 0, 0, 0, 0, 0};
    quiet.audio(delivered, 0, 0, 48000, "synthetic");
    s = quiet.snapshot(61000 * ms);
    CHECK(s.minutes.size() == 1 && s.minutes[0].audio_seen && s.minutes[0].audio[MAG_SESSION_AUDIO_PERIODS] == 11250);
    CHECK(summary_json(s).find("\"minute\": 0") != std::string::npos);
    CHECK(summary_json(s).find("\"audio\": {\"underruns\"") == std::string::npos);
    // Only the latest recent_minutes minutes are kept.
    Monitor hours(0);
    for (uint64_t minute = 1; minute <= recent_minutes + 5; ++minute) hours.snapshot(minute * 60000 * ms);
    s = hours.snapshot((recent_minutes + 5) * 60000 * ms);
    CHECK(s.minutes.size() == recent_minutes);
    CHECK(!s.minutes.empty() && s.minutes.front().index == 5);

    // Audio: counters, and drift against the clock (1 s of 48 kHz audio is 48000 frames; 96 more
    // frames than that is 2 ms ahead).
    const uint64_t audio[MAG_SESSION_AUDIO_COUNTER_COUNT] = {187, 3, 768, 1, 2, 0};
    m.audio(audio, 48096, 1.0, 48000, "sdl2");
    s = m.snapshot(t);
    s.role = "engine";
    s.ending = "exit";
    s.started_unix = 1800000000;
    s.updated_unix = 1800000100;
    const std::string json = summary_json(s);
    CHECK(json.find("\"drift_ms\": 2.0") != std::string::npos);
    CHECK(json.find("\"underruns\": 3") != std::string::npos);
    CHECK(json.find("\"state\": \"ended\"") != std::string::npos);
    std::ofstream(std::string(scratch) + "/model.json") << json;
}

// ---- First-use builds: each hitch carries the build counters' difference across it ----
static void builds(const char *scratch) {
    Monitor m(0);
    Builds b;  // cumulative, as the runtime reports them
    uint64_t t = 1;
    m.frame(t, &b);
    BuildInfo info;
    info.available = true;
    info.backend = "vulkan";
    info.vk_pipeline_cache = true;
    m.build_info(info);
    for (int i = 0; i < 60; ++i) { t += 16666667; m.frame(t, &b); }
    // A 300 ms frame during which two programs were built: four shaders, two pipelines.
    b.programs += 2; b.program_ns += 10 * ms; b.translations += 4; b.translation_ns += 120 * ms;
    b.pipelines += 2; b.pipeline_ns += 150 * ms;
    t += 300 * ms; m.frame(t, &b);
    // A 120 ms frame that only uploaded textures.
    b.uploads += 3; b.upload_ns += 90 * ms; b.upload_bytes += 6u << 20;
    t += 120 * ms; m.frame(t, &b);
    // A 60 ms frame with nothing in it, and builds in an ordinary frame (not a hitch).
    t += 60 * ms; m.frame(t, &b);
    b.pipelines += 1; b.pipeline_ns += 5 * ms;
    t += 16666667; m.frame(t, &b);
    info.totals = b;
    m.build_info(info);
    Snapshot s = m.snapshot(61 * 1000 * ms);  // closes minute 0
    CHECK(s.hitches.size() == 3);
    if (s.hitches.size() == 3) {
        CHECK(s.hitches[0].builds.programs == 2 && s.hitches[0].builds.pipelines == 2 && s.hitches[0].builds.translations == 4);
        NEAR(s.hitches[0].builds.build_ms(), 280, 1e-6);
        CHECK(!s.hitches[1].builds.built() && s.hitches[1].builds.uploads == 3);
        NEAR(s.hitches[1].builds.upload_ms(), 90, 1e-6);
        CHECK(!s.hitches[2].builds.built() && !s.hitches[2].builds.uploads);
    }
    CHECK(s.slow_builds[0].frames == 3 && s.slow_builds[0].with_builds == 1 && s.slow_builds[0].with_uploads == 1);
    CHECK(s.slow_builds[1].frames == 2 && s.slow_builds[2].frames == 1 && s.slow_builds[2].with_builds == 1);
    NEAR(s.slow_builds[2].build_ms, 280, 1e-6);
    CHECK(s.minutes.size() == 1);
    if (!s.minutes.empty()) {
        CHECK(s.minutes[0].builds.pipelines == 3 && s.minutes[0].builds.uploads == 3);
        CHECK(s.minutes[0].slow_with_builds == 1);
    }
    CHECK(s.timeline.size() == 1);  // the 300 ms and 120 ms frames are one dip
    if (!s.timeline.empty()) { NEAR(s.timeline[0].build_ms, 280, 1e-6); NEAR(s.timeline[0].upload_ms, 90, 1e-6); }
    s.role = "engine";
    s.ending = "exit";
    std::ofstream(std::string(scratch) + "/builds.json") << summary_json(s);
    CHECK(summary_json(s).find("\"in_place\"") == std::string::npos);  // version 1: no upload detail

    // Version 2: what the uploads were, per hitch, per minute, per slow-frame threshold and in all.
    Monitor v2(0);
    Builds c;
    uint64_t w = 1;
    v2.frame(w, &c);
    BuildInfo detail;
    detail.available = true;
    detail.version = 2;
    detail.backend = "vulkan";
    v2.build_info(detail);
    for (int i = 0; i < 60; ++i) { w += 16666667; v2.frame(w, &c); }
    // A 200 ms frame: 40 uploads, 30 of changed textures (25 of them in place) and 10 new after 10
    // evictions, mostly small; 60 ms of the 150 ms waited for a GPU recording slot.
    c.uploads += 40; c.upload_ns += 150 * ms; c.upload_bytes += 40u << 20;
    c.uploads_changed += 30; c.changed_bytes += 30u << 20; c.in_place += 25;
    c.uploads_new += 10; c.new_bytes += 10u << 20; c.evictions += 10;
    c.size_n = {20, 10, 8, 2}; c.size_bytes = {1u << 20, 6u << 20, 21u << 20, 12u << 20};
    c.upload_wait_ns += 60 * ms; c.slot_waits += 12; c.slot_wait_ns += 70 * ms;
    w += 200 * ms; v2.frame(w, &c);
    for (int i = 0; i < 60; ++i) { w += 16666667; v2.frame(w, &c); }
    detail.totals = c;
    v2.build_info(detail);
    const Snapshot d = v2.snapshot(61 * 1000 * ms);
    CHECK(d.hitches.size() == 1);
    if (d.hitches.size() == 1) {
        const Builds &h = d.hitches[0].builds;
        CHECK(h.uploads_changed == 30 && h.in_place == 25 && h.uploads_new == 10 && h.evictions == 10 && h.size_n[3] == 2);
        NEAR(h.upload_wait_ms(), 60, 1e-6);
        NEAR(h.slot_wait_ms(), 70, 1e-6);
    }
    CHECK(d.slow_builds[0].uploads_changed == 30 && d.slow_builds[2].frames == 0);
    NEAR(d.slow_builds[1].upload_wait_ms, 60, 1e-6);
    CHECK(d.minutes.size() == 1 && d.minutes[0].builds.in_place == 25);
    const std::string dj = summary_json(d);
    CHECK(dj.find("\"upload_mb\": 40.0, \"new\": 10, \"changed\": 30, \"in_place\": 25, \"evictions\": 10, \"upload_wait_ms\": 60, "
                  "\"slot_wait_ms\": 70, \"sizes\": [20, 10, 8, 2]}") != std::string::npos);  // the minute
    CHECK(dj.find("\"uploads_new\": 10, \"new_mb\": 10.0, \"uploads_changed\": 30, \"changed_mb\": 30.0, \"in_place\": 25") !=
          std::string::npos);  // the totals
    CHECK(dj.find("{\"up_to\": \"larger\", \"uploads\": 2, \"mb\": 12.0}") != std::string::npos);
    CHECK(dj.find("\"upload_mb\": 40.00, \"new\": 10, \"changed\": 30") != std::string::npos);  // the hitch
    CHECK(dj.find("\"gpu_wait\": {\"n\": 12, \"ms\": 70.0}") != std::string::npos);  // the minute's GPU slot waits
    CHECK(summary_json(s).find("\"gpu_wait\"") == std::string::npos);                // version 1: none
    // Without the runtime's counters a summary says so, and its hitches carry no builds.
    Monitor plain(0);
    uint64_t u = 1;
    plain.frame(u);
    u += 300 * ms; plain.frame(u);
    const std::string json = summary_json(plain.snapshot(u));
    CHECK(json.find("\"builds\": {\"available\": false}") != std::string::npos);
    CHECK(json.find("\"build_ms\"") == std::string::npos);
}

// ---- Network health: a synthetic socket stream with injected silences beside a frame stream with
// injected hitches (docs/player-settings.md, "Frame-rate dips and network gaps"). ----
namespace {
constexpr std::array<uint8_t, 4> server{192, 0, 2, 10}, peer{198, 51, 100, 7};

net::Event socket_call(net::Kind kind, int socket, net::Transport transport, const std::array<uint8_t, 4> &address, uint16_t port,
                       int bytes, int error = 0, uint64_t elapsed_ns = 0) {
    net::Event e;
    e.kind = kind;
    e.socket = socket;
    e.transport = transport;
    e.host_socket = -1;  // no real socket: no round-trip sample from the OS
    e.address = address;
    e.port = port;
    e.bytes = bytes;
    e.error = error;
    e.elapsed_ns = elapsed_ns;
    return e;
}
constexpr std::array<uint8_t, 4> none{};

// One simulated session, a millisecond at a time: 60 fps frames, the game server's match stream
// (TCP, 10 packets a second), the client's UDP sends to the server, an idle lobby connection and a
// peer that is not a server. Silences and hitches are injected by time.
struct Session {
    Monitor m{0};
    uint64_t t = 0, next_frame = 0, next_packet = 0, next_send = 0;
    uint64_t frames_held_until = 0;   // a client frame hitch: no frame presented until then
    uint64_t silent_from = 0, silent_until = 0;  // the server sends nothing
    uint64_t hang_from = 0, hang_until = 0;      // the client hangs: no frame and no receive
    uint64_t queued = 0;  // packets the server sent while the client hung, read at once after

    void step() {
        t += ms;
        const bool hung = t >= hang_from && t < hang_until;
        if (!hung && t >= next_frame && t >= frames_held_until) { m.frame(t); next_frame = t + 16666667; }
        const bool silent = t >= silent_from && t < silent_until;
        if (t >= next_packet) {
            next_packet = t + 100 * ms;
            if (!silent) {
                if (hung) ++queued;
                else m.net_event(socket_call(net::Kind::Recv, 4, net::Transport::Stream, none, 0, 120), t);
            }
        }
        if (!hung && queued) {
            for (; queued; --queued) m.net_event(socket_call(net::Kind::Recv, 4, net::Transport::Stream, none, 0, 120), t);
        }
        if (!hung && t >= next_send) {
            next_send = t + 100 * ms;
            m.net_event(socket_call(net::Kind::Send, 3, net::Transport::Datagram, server, 10474, 48), t);
        }
        if ((t - 1) % (20000 * ms) == 0) m.net_event(socket_call(net::Kind::Recv, 1, net::Transport::Stream, none, 0, 300), t);  // lobby, idle
        if ((t - 1) % (10000 * ms) == 0) m.snapshot(t);  // the summary writer
    }
    void until(uint64_t end) { while (t < end) step(); }
};
}  // namespace

static void network(const char *scratch) {
    // The gap histogram's buckets.
    CHECK(net::gap_bucket_of(0) == 0 && net::gap_bucket_of(49999) == 0 && net::gap_bucket_of(50000) == 1);
    CHECK(net::gap_bucket_of(2500000) == 6 && net::gap_bucket_of(60000000) == net::gap_bucket_count - 1);

    Session s;
    s.m.set_default_phase(MAG_SESSION_PHASE_MENU);
    s.m.network().set_available();
    s.t = 1;
    s.m.frame(s.t);
    // The lobby connection, the match stream (a nonblocking connect: EINPROGRESS) and a peer.
    s.m.net_event(socket_call(net::Kind::Connect, 1, net::Transport::Stream, server, 10073, 0), s.t);
    s.m.net_event(socket_call(net::Kind::Connect, 4, net::Transport::Stream, server, 10473, -1, net::errno_in_progress), s.t);
    s.m.net_event(socket_call(net::Kind::Recv, 5, net::Transport::Datagram, peer, 3658, 64), s.t);
    s.m.net_event(socket_call(net::Kind::Connect, 6, net::Transport::Stream, server, 10475, -1, 61), s.t);  // refused
    s.m.set_phase(MAG_SESSION_PHASE_MATCH, 1000 * ms);

    s.until(60000 * ms);  // minute 0: nothing wrong
    // Minute 1: an 800 ms frame at 75 s while the server keeps talking: a frame-rate dip.
    s.until(75000 * ms);
    s.frames_held_until = 75800 * ms;
    // Minute 2: the server goes silent for 3 s at 140 s while frames keep coming: a network gap.
    s.silent_from = 140000 * ms;
    s.silent_until = 143000 * ms;
    // Minute 3: the client hangs for 2.5 s at 200 s (no frame, nothing read): both.
    s.hang_from = 200000 * ms;
    s.hang_until = 202500 * ms;
    s.until(229000 * ms);
    // Trouble on the sockets: a blocked send, a slow send, a reset on the lobby connection, round trips.
    s.m.net_event(socket_call(net::Kind::Send, 4, net::Transport::Stream, none, 0, -1, net::errno_would_block), s.t);
    s.m.net_event(socket_call(net::Kind::Send, 4, net::Transport::Stream, none, 0, 200, 0, 80 * ms), s.t);
    s.m.net_event(socket_call(net::Kind::Recv, 1, net::Transport::Stream, none, 0, -1, 54), s.t);
    const auto tcp = s.m.network().tcp_connections();
    CHECK(tcp.empty());  // no real host sockets in this test
    s.m.network().round_trip(1, 14.0);
    s.m.network().round_trip(1, 30.0);
    // At 250 s the server vanishes; the summary at 254 s sees an open silence.
    s.silent_from = 250000 * ms;
    s.silent_until = ~0ull;
    s.until(254000 * ms);
    Snapshot snap = s.m.snapshot(s.t);

    const net::Snapshot &n = snap.network;
    CHECK(n.available);
    CHECK(n.endpoints.size() == 4);  // lobby, match stream, the refused one, the server's UDP port
    const net::EndpointStats *stream = nullptr, *lobby = nullptr, *udp = nullptr, *refused = nullptr;
    for (const auto &e : n.endpoints) {
        if (e.port == 10473) stream = &e;
        if (e.port == 10073) lobby = &e;
        if (e.port == 10474) udp = &e;
        if (e.port == 10475) refused = &e;
    }
    CHECK(stream && lobby && udp && refused);
    if (stream && lobby && udp && refused) {
        CHECK(stream->transport == net::Transport::Stream && stream->server && stream->open && stream->streamed);
        CHECK(stream->in.packets > 2400 && stream->in.bytes == stream->in.packets * 120);
        CHECK(stream->gap_events == 2);  // the silence at 140 s and the hang at 200 s; the open one is not counted yet
        NEAR(stream->longest_gap_ms, 4000, 120);  // the open silence, so far
        CHECK(stream->gaps[0] > 20);  // the burst after the hang reads queued packets back to back
        CHECK(stream->gaps[2] > 2000);  // 100 ms cadence
        CHECK(stream->send_blocked == 1 && stream->send_slow == 1 && stream->out.packets == 1);
        CHECK(stream->rtt_samples == 2);
        NEAR(stream->rtt_max_ms, 30, 1e-9);
        CHECK(!lobby->streamed && lobby->gap_events == 0 && lobby->errors.size() == 1 && lobby->errors[0].first == 54);
        CHECK(udp->transport == net::Transport::Datagram && udp->server && udp->out.packets > 2400 && udp->in.packets == 0);
        CHECK(!refused->open && refused->errors.size() == 1 && refused->errors[0].first == 61);
    }
    CHECK(n.other.endpoints == 1 && n.other.in.packets == 1);

    // The timeline: the 800 ms frame alone is "frames", the 3 s silence alone is "network", the
    // hang is "both" from either side (its silence began at the last packet, just before the last
    // frame), and the open silence is "network".
    std::vector<std::string> kinds;
    for (const auto &e : snap.timeline) kinds.push_back(std::string(e.network ? "network:" : "frames:") + e.verdict);
    const std::vector<std::string> want = {"frames:frames", "network:network", "network:both", "frames:both", "network:network"};
    CHECK(kinds == want);
    if (kinds == want) {
        NEAR(snap.timeline[0].ms, 800, 20);
        NEAR(snap.timeline[0].at_s, 75.0, 0.02);
        CHECK(snap.timeline[0].phase == MAG_SESSION_PHASE_MATCH && snap.timeline[0].frames == 1);
        NEAR(snap.timeline[1].ms, 3000, 110);
        NEAR(snap.timeline[1].at_s, 139.9, 0.11);
        CHECK(snap.timeline[1].endpoint == "tcp 192.0.2.10:10473");
        NEAR(snap.timeline[2].ms, 2500, 110);
        NEAR(snap.timeline[3].ms, 2500, 20);
        CHECK(snap.timeline[4].open);
        NEAR(snap.timeline[4].ms, 4000, 110);
    }
    // The minutes: 0 ok, 1 frames, 2 network, 3 both.
    CHECK(snap.minutes.size() == 4);
    if (snap.minutes.size() == 4) {
        CHECK(std::string(minute_verdict(snap.minutes[0])) == "ok");
        CHECK(std::string(minute_verdict(snap.minutes[1])) == "frames");
        CHECK(std::string(minute_verdict(snap.minutes[2])) == "network");
        CHECK(std::string(minute_verdict(snap.minutes[3])) == "both");
        CHECK(snap.minutes[0].net.stream && snap.minutes[0].net.in.packets > 590);
        NEAR(snap.minutes[2].net.longest_gap_ms, 3000, 110);
        CHECK(snap.minutes[3].net.send_blocked == 1 && snap.minutes[3].net.errors == 1);
        NEAR(snap.minutes[3].net.rtt_ms, 30, 1e-9);
    }
    // A minute's verdict from its numbers alone.
    Minute quiet;
    quiet.frames = 3600;
    quiet.max_ms = 90;
    CHECK(std::string(minute_verdict(quiet)) == "ok");
    quiet.over_100ms = 359;  // under 10% of its 3,600 frames
    CHECK(std::string(minute_verdict(quiet)) == "ok");
    quiet.over_100ms = 360;
    CHECK(std::string(minute_verdict(quiet)) == "frames");
    quiet.over_100ms = 0;
    quiet.net.longest_gap_ms = 5000;  // not streaming: not judged
    CHECK(std::string(minute_verdict(quiet)) == "ok");

    // A late frame at the snapshot is an open dip; with the server silent too, both.
    Session late;
    late.m.network().set_available();
    late.t = 1;
    late.m.frame(late.t);
    late.m.set_phase(MAG_SESSION_PHASE_MATCH, late.t);
    late.m.net_event(socket_call(net::Kind::Connect, 4, net::Transport::Stream, server, 10473, 0), late.t);
    late.until(10000 * ms);
    late.hang_from = 10000 * ms;
    late.hang_until = ~0ull;
    late.until(13000 * ms);
    CHECK(late.m.network().status(late.t).find("tcp 192.0.2.10:10473 last received 3.1 s ago (was streaming)") == 0);
    late.until(21000 * ms);  // past the stall reporter's first threshold
    const Snapshot hung = late.m.snapshot(late.t);
    CHECK(hung.timeline.size() == 2);
    if (hung.timeline.size() == 2) {
        // The silence began at the last packet, just before the last frame.
        CHECK(hung.timeline[0].network && hung.timeline[0].open && std::string(hung.timeline[0].verdict) == "both");
        CHECK(!hung.timeline[1].network && hung.timeline[1].open && std::string(hung.timeline[1].verdict) == "both");
        CHECK(hung.timeline[1].stall && !hung.timeline[0].stall);
    }

    // Without the runtime's observer the summary says so and the timeline has frames only.
    Monitor off(0);
    uint64_t u = 1;
    off.frame(u);
    frames(off, u, 10, 16666667);
    frames(off, u, 1, 400 * ms);
    const Snapshot offline = off.snapshot(u);
    CHECK(!offline.network.available && offline.timeline.size() == 1 && std::string(offline.timeline[0].verdict) == "frames");
    CHECK(summary_json(offline).find("\"network\": {\"available\": false}") != std::string::npos);

    snap.role = "engine";
    snap.ending = "exit";
    const std::string json = summary_json(snap);
    CHECK(json.find("198.51.100.7") == std::string::npos);  // never a peer's address
    CHECK(json.find("\"address\": \"192.0.2.10:10473\"") != std::string::npos);
    CHECK(json.find("\"ECONNRESET\": 1") != std::string::npos);
    CHECK(json.find("\"ECONNREFUSED\": 1") != std::string::npos);
    CHECK(json.find("\"stall\"") == std::string::npos);  // no dip here reached 10 s
    std::ofstream(std::string(scratch) + "/network.json") << json;
}

// ---- Sustained frame-rate drops: generated frame-rate sequences, one second at a time, with the
// summary writer's tick at the end of each second. ----
namespace {
struct Run {
    Monitor m{0};
    uint64_t t = 0;   // the latest tick, on a whole second
    double carry = 0;
    bool stream = false, silent = false;  // the game server's match stream (10 packets a second)
    uint64_t audio[MAG_SESSION_AUDIO_COUNTER_COUNT] = {};
    // The host's CPU, when set: 16 CPUs, this share of them busy, MAG this share, 8 threads ready.
    bool host = false;
    double busy_share = 0.5, mag_share = 0.25;
    machine::Sample cpu{};
    // The detector's own cases use a 60 fps floor; default_thresholds() has the shipped one.
    static DropConfig floor_60() { DropConfig c; c.floor_fps = 60; return c; }
    explicit Run(int phase = MAG_SESSION_PHASE_MATCH, DropConfig c = floor_60()) {
        m.set_drop_config(c);
        m.set_default_phase(phase);
        m.frame(1);
        m.tick(1);
    }
    // `seconds` whole seconds at `fps` (0: no frame at all, a stall).
    Run &at(double fps, int seconds) {
        for (int s = 0; s < seconds; ++s) {
            carry += fps;
            const int count = int(carry + 1e-9);
            carry -= count;
            for (int i = 1; i <= count; ++i) m.frame(t + uint64_t(1e9 * i / count));
            if (stream && !silent)
                for (int i = 1; i <= 10; ++i)
                    m.net_event(socket_call(net::Kind::Recv, 4, net::Transport::Stream, none, 0, 120), t + uint64_t(1e8 * i) - 1);
            t += 1000 * ms;
            m.audio(audio, 0, 0, 48000, "synthetic");
            if (host) {
                cpu.ok = true;
                cpu.cpus = 16;
                cpu.total_ns += 16000 * ms;
                cpu.busy_ns += uint64_t(busy_share * 16000) * ms;
                cpu.process_ns += uint64_t(mag_share * 16000) * ms;
                cpu.runnable = 8;
                m.host_cpu(cpu, t);
            }
            m.tick(t);
        }
        return *this;
    }
    // A repeating pattern of rates, one second each.
    Run &pattern(std::initializer_list<double> rates, int seconds) {
        for (int s = 0; s < seconds; ++s) at(rates.begin()[size_t(s) % rates.size()], 1);
        return *this;
    }
    Run &phase(int p) { m.set_phase(p, t); return *this; }
    Snapshot snap() { return m.snapshot(t); }
};

const char *env_table(const char *name) {
    static const std::pair<const char *, const char *> table[] = {
        {"MAG_FPS_DROP_RATIO", "0.5"}, {"MAG_FPS_DROP_FLOOR", "45"}, {"MAG_FPS_DROP_SECONDS", "5"}, {"MAG_FPS_DROP_RECOVER", "0.4"},
        {"MAG_FPS_DROP_CAPTURE", "2,8"}, {"MAG_FPS_DROP_KEEP", "99"}, {"MAG_FPS_DROP_COOLDOWN", "x"}, {"MAG_FPS_DROP_BASELINE", "120"}};
    for (const auto &[key, value] : table)
        if (!std::strcmp(key, name)) return value;
    return nullptr;
}
const char *env_off(const char *name) { return !std::strcmp(name, "MAG_FPS_DROPS") ? "0" : nullptr; }
}  // namespace

// Loading frames (the boot, a loading screen and the slow frames just after it) are counted apart,
// and a frame still not presented at the snapshot is pending, a freeze from frozen_seconds.
static void loading_and_frozen() {
    Monitor m(0);
    m.set_default_phase(MAG_SESSION_PHASE_MENU);
    uint64_t t = 1;
    m.frame(t);
    auto after = [&](uint64_t duration_ms) { t += duration_ms * ms; m.frame(t); };
    auto steady = [&](uint64_t until_ms) { while (t < until_ms * ms) after(16); };
    after(10000);  // the boot load
    after(16);
    after(400);    // still the boot
    steady(100000);
    after(1500);   // a loading screen in the menu
    after(300);    // its slow frames just after
    steady(t / ms + 20000);
    after(300);    // a menu's slow frame long after the load: not loading
    m.set_phase(MAG_SESSION_PHASE_MATCH, t);
    after(1500);   // on foot: a stall in play, not loading
    after(300);
    Snapshot s = m.snapshot(t);
    CHECK(s.slow[3] == 7 && s.slow[1] == 7);
    CHECK(s.loading_slow[3] == 4 && s.loading_slow[1] == 4);
    NEAR(s.loading_seconds, 12.2, 1e-6);
    unsigned loading = 0;
    for (const Hitch &h : s.hitches) loading += h.loading;
    CHECK(loading == 4);
    CHECK(s.pending_ms == 0);
    CHECK(summary_json(s).find("\"frozen\"") == std::string::npos);
    CHECK(summary_json(s).find("\"loading\": {\"over_50ms\": 4, \"over_100ms\": 4, \"over_250ms\": 4, \"seconds\": 12.2}") !=
          std::string::npos);
    // No frame for 12 s: frozen, in the summary with its phase.
    s = m.snapshot(t + 12000 * ms);
    NEAR(s.pending_ms, 12000, 1e-6);
    const std::string json = summary_json(s);
    CHECK(json.find("\"frozen\": {\"at_s\": " + std::to_string(t / 100000000 / 10) ) != std::string::npos);
    CHECK(json.find(", \"s\": 12.0, \"phase\": \"match\"}") != std::string::npos);
}

// A map load's slow frames before its long frame are loading too (the lead), and so is the
// transition after a match is torn down; the teardown ends the match at once.
static void loading_lead_and_teardown() {
    Monitor m(0);
    m.set_default_phase(MAG_SESSION_PHASE_MENU);
    uint64_t t = 1;
    m.frame(t);
    auto after = [&](uint64_t duration_ms) { t += duration_ms * ms; m.frame(t); };
    auto steady = [&](uint64_t until_ms) { while (t < until_ms * ms) after(16); };
    steady(100000);
    after(400);    // a menu stutter long before any load: stays a slow frame
    steady(120000);
    after(900);    // a map load's first frames, under a second each...
    after(600);
    steady(123000);
    after(1500);   // ...then its loading screen: the two before it were the load too
    after(300);
    steady(160000);
    Snapshot s = m.snapshot(t);
    CHECK(s.slow[3] == 5);
    CHECK(s.loading_slow[3] == 4);  // 900, 600, 1500 and 300; not the 400 ms frame at 100 s
    NEAR(s.loading_seconds, 3.3, 1e-6);
    unsigned loading = 0;
    for (const Hitch &h : s.hitches) loading += h.loading;
    CHECK(loading == 4);
    // On foot, then the match is torn down: the phase is menu at once and the frames of the
    // transition are loading.
    m.set_phase(MAG_SESSION_PHASE_MATCH, t);
    steady(200000);
    m.match_ended(t);
    CHECK(m.phase() == MAG_SESSION_PHASE_MENU);
    steady(203000);
    after(700);
    steady(230000);
    after(300);  // past the transition: a slow menu frame again
    s = m.snapshot(t);
    CHECK(s.loading_slow[3] == 5 && s.slow[3] == 7);
    CHECK(s.match_ends.size() == 1);
    if (s.match_ends.size() == 1) NEAR(s.match_ends[0], 200, 0.02);
    CHECK(summary_json(s).find("\"match_ends_s\": [200.0]") != std::string::npos);
}

// The network gaps the report trigger must not count: a side connection's silence and the
// server's silence at a match's end; and a gap after the teardown is no longer in the match.
static void network_flows() {
    Run r;
    r.m.network().set_available();
    r.m.net_event(socket_call(net::Kind::Connect, 4, net::Transport::Stream, server, 10473, 0), 1);
    r.m.net_event(socket_call(net::Kind::Connect, 7, net::Transport::Stream, server, 10478, 0), 1);
    r.stream = true;
    // The lobby connection: a burst of 12 packets every 30 s (streaming by the 10-in-5-s rule), so
    // each pause between bursts is a 29 s silence of a streaming endpoint, at 0.4 packets a second.
    auto burst = [&] { for (int i = 0; i < 12; ++i) r.m.net_event(socket_call(net::Kind::Recv, 7, net::Transport::Stream, none, 0, 40), r.t + uint64_t(i) * 50 * ms); };
    for (int k = 0; k < 6; ++k) { burst(); r.at(100, 30); }
    // The game server goes silent for 3 s, and 20 s later the local player's match is torn down.
    r.silent = true;
    r.at(100, 3);
    r.silent = false;
    r.at(100, 20);
    r.m.match_ended(r.t);
    // 3 s after the teardown the server is silent for 9 s (the client reconnects).
    r.at(100, 3);
    r.silent = true;
    r.at(100, 9);
    r.silent = false;
    r.at(100, 20);
    const Snapshot s = r.snap();
    const net::EndpointStats *stream = nullptr, *lobby = nullptr;
    for (const auto &e : s.network.endpoints) {
        if (e.port == 10473) stream = &e;
        if (e.port == 10478) lobby = &e;
    }
    CHECK(stream && lobby);
    if (stream && lobby) {
        CHECK(stream->game && !lobby->game);
        CHECK(lobby->streamed && lobby->gap_events >= 5);
    }
    int side = 0, end = 0, menu = 0, counted = 0;
    for (const TimelineEvent &e : s.timeline) {
        if (!e.network) continue;
        if (e.side) { ++side; continue; }
        if (e.match_end) { ++end; NEAR(e.ms, 3000, 110); continue; }
        if (e.phase != MAG_SESSION_PHASE_MATCH) { ++menu; NEAR(e.ms, 9000, 110); continue; }
        ++counted;
    }
    CHECK(side >= 5 && end == 1 && menu == 1 && counted == 0);
    if (!(side >= 5 && end == 1 && menu == 1 && counted == 0))
        for (const TimelineEvent &e : s.timeline)
            if (e.network) std::fprintf(stderr, "gap at %.2f %.0f ms phase %d side %d end %d %s\n", e.at_s, e.ms, e.phase, e.side, e.match_end, e.verdict);
    const std::string json = summary_json(s);
    CHECK(json.find("\"flow\": \"side\"") != std::string::npos && json.find("\"match_end\": true") != std::string::npos);
    CHECK(json.find("\"game\": true") != std::string::npos);
    // The minutes judge the game's data flow only: the lobby's silences are side gaps.
    bool side_minute = false;
    for (const Minute &m : s.minutes) {
        CHECK(m.net.longest_gap_ms < 20000);
        side_minute = side_minute || m.net.side_gap_ms >= 20000;
    }
    CHECK(side_minute);
}

static void drops(const char *scratch) {
    // The environment's switches; bad values keep the defaults, recovery stays above the drop.
    const DropConfig defaults = drop_config(nullptr), tuned = drop_config(env_table);
    CHECK(defaults.enabled && defaults.ratio == 0.6 && defaults.floor_fps == 32 && defaults.min_seconds == 3 && defaults.keep == 8);
    CHECK(defaults.baseline_seconds == 600 && defaults.warmup_seconds == 60);
    CHECK(tuned.ratio == 0.5 && tuned.floor_fps == 45 && tuned.min_seconds == 5 && tuned.baseline_seconds == 120);
    NEAR(tuned.recover_ratio, 0.7, 1e-9);  // 0.4 is below the drop ratio: ratio + 0.2
    CHECK(tuned.pre_roll_seconds == 2 && tuned.post_roll_seconds == 8);
    CHECK(tuned.keep == 8 && tuned.cooldown_seconds == 10);  // 99 and "x" are out of range
    CHECK(!drop_config(env_off).enabled);

    // A steady match at about 100 fps, with ordinary jitter: no drop.
    {
        Run r;
        r.pattern({92, 100, 108, 97, 85, 115}, 600);
        const Snapshot s = r.snap();
        CHECK(s.drop_count == 0 && s.drops.empty());
    }
    // A sustained drop: 100 fps, then 35 fps for 41 s, then back.
    {
        Run r;
        r.at(100, 120).at(35, 41).at(100, 30);
        const Snapshot s = r.snap();
        CHECK(s.drop_count == 1 && s.drops.size() == 1);
        if (s.drops.size() == 1) {
            const Drop &d = s.drops[0];
            NEAR(d.start_s, 120, 1e-6);
            NEAR(d.end_s, 161, 1e-6);
            CHECK(d.phase == MAG_SESSION_PHASE_MATCH && !d.open);
            NEAR(d.baseline_fps, 100, 1e-3);
            NEAR(d.mean_fps, 35, 1e-6);
            NEAR(d.min_fps, 35, 1e-6);
            CHECK(d.frames == 41 * 35);
            NEAR(d.lost_frames, 65 * 41, 1e-6);
            NEAR(d.capture_start_s, 115, 1e-6);  // 5 s before
            NEAR(d.capture_end_s, 166, 1e-6);    // 5 s after
            CHECK(d.capture_frames == 500 + 41 * 35 + 500);
            NEAR(d.p50_ms, 28.6, 0.5);  // a 35 fps frame
            NEAR(d.max_ms, 29, 0.6);
            CHECK(!d.stall && !d.network && d.skipped_windows == 0);
            CHECK(drop_line(d).find("fps drop in match at 120.0 s: 35 fps for 41.0 s (35% of a 100 fps baseline, lowest 35)") !=
                  std::string::npos);
        }
        // While it lasts, the drop is in the summary as an open one.
        Run open;
        open.at(100, 120).at(30, 10);
        const Snapshot o = open.snap();
        CHECK(o.drop_count == 1 && o.drops.size() == 1 && o.drops[0].open);
        if (o.drops.size() == 1) NEAR(o.drops[0].end_s, 130, 1e-6);
        CHECK(summary_json(o).find("\"open\": true") != std::string::npos);
    }
    // A blip shorter than the minimum: none.
    {
        Run r;
        r.at(100, 120).at(30, 2).at(100, 60).at(20, 1).at(100, 1).at(20, 2).at(100, 30);
        CHECK(r.snap().drop_count == 0);
    }
    // Flapping around the thresholds is one episode: the band between 60% and 80% of the baseline
    // stays in the drop, short recoveries do not end it, and a drop within the cooldown continues it.
    {
        Run r;
        r.at(100, 120).at(40, 4).at(70, 1).at(40, 3).at(90, 2).at(40, 2).at(100, 5).at(40, 4).at(100, 30);
        const Snapshot s = r.snap();
        CHECK(s.drop_count == 1 && s.drops.size() == 1);
        if (s.drops.size() == 1) {
            NEAR(s.drops[0].start_s, 120, 1e-6);
            NEAR(s.drops[0].end_s, 141, 1e-6);
            CHECK(s.drops[0].frames == 4 * 40 + 70 + 3 * 40 + 2 * 90 + 2 * 40 + 5 * 100 + 4 * 40);
            NEAR(s.drops[0].min_fps, 40, 1e-6);
        }
        // Rates just either side of the drop threshold: one episode, not one per crossing.
        Run edge;
        edge.at(100, 120).pattern({55, 58, 63, 57, 61, 56}, 60).at(100, 30);
        CHECK(edge.snap().drop_count == 1);
        // Past the cooldown, a second drop is a second episode.
        Run two;
        two.at(100, 120).at(40, 5).at(100, 20).at(40, 5).at(100, 30);
        CHECK(two.snap().drop_count == 2);
    }
    // Phases have their own baselines: front-end menus at the 120 fps cap, matches at 55 fps, a
    // loading screen (one long frame) between them. No drop.
    {
        Run r(MAG_SESSION_PHASE_MENU);
        r.at(120, 200).phase(MAG_SESSION_PHASE_MATCH).at(0, 4).at(55, 120).phase(MAG_SESSION_PHASE_MENU).at(120, 60);
        r.phase(MAG_SESSION_PHASE_MATCH).at(1, 2).at(55, 120);
        CHECK(r.snap().drop_count == 0);
        // A drop that a phase change interrupts ends at the change.
        Run cut;
        cut.at(100, 120).at(30, 10).phase(MAG_SESSION_PHASE_MENU).at(100, 30);
        const Snapshot s = cut.snap();
        CHECK(s.drop_count == 1 && s.drops.size() == 1 && !s.drops[0].open);
        if (s.drops.size() == 1) { NEAR(s.drops[0].end_s, 130, 1e-6); CHECK(s.drops[0].phase == MAG_SESSION_PHASE_MATCH); }
        // A stall or loading screen inside a match (no frames for 6 s) is not a drop: the stall
        // reporter and the frame-rate dips cover those.
        Run stall;
        stall.at(100, 120).at(0, 6).at(100, 30);
        CHECK(stall.snap().drop_count == 0);
        // Nor is the stutter of a loading screen outside a match (a 1.5 s frame, then 20 fps), nor
        // the boot: the first minute is never judged.
        Run load(MAG_SESSION_PHASE_MENU);
        load.at(120, 120).at(0, 1).at(0.67, 1).at(20, 12).at(120, 30);
        CHECK(load.snap().drop_count == 0);
        Run boot(MAG_SESSION_PHASE_MENU);
        boot.at(5, 20).at(120, 30).at(20, 9).at(120, 60);
        CHECK(boot.snap().drop_count == 0);
        // A map load whose stutter starts before its loading screen: 20 fps for 6 s (a drop by
        // then), then the loading screen. The episode was the load, and is discarded.
        Run map(MAG_SESSION_PHASE_MENU);
        map.at(120, 120).at(20, 6);
        CHECK(map.snap().drop_count == 1);
        map.at(0, 1).at(0.67, 1).at(20, 3).at(120, 30);
        const Snapshot loaded = map.snap();
        CHECK(loaded.drop_count == 0 && loaded.drops.empty());
        CHECK(loaded.loading_slow[1] >= 6 * 20);  // the lead's 50 ms frames are loading too
        // So is one that had recovered before its loading screen came.
        Run late(MAG_SESSION_PHASE_MENU);
        late.at(120, 120).at(20, 4).at(120, 4).at(0, 1).at(0.67, 1).at(120, 30);
        CHECK(late.snap().drop_count == 0);
        // A match drop just before the match is torn down stays.
        Run end;
        end.at(100, 120).at(30, 10).at(100, 5);
        end.m.match_ended(end.t);
        end.at(0, 2).at(120, 30);
        CHECK(end.snap().drop_count == 1);
    }
    // The absolute floor: a machine at 240 fps that falls to 130 has not dropped; at 50 it has. A
    // machine that runs at 40 fps with ordinary jitter has not dropped either.
    {
        Run high;
        high.at(240, 120).at(130, 30).at(240, 30);
        CHECK(high.snap().drop_count == 0);
        high.at(50, 10).at(240, 30);
        const Snapshot s = high.snap();
        CHECK(s.drop_count == 1);
        if (s.drops.size() == 1) NEAR(s.drops[0].baseline_fps, 240, 1e-3);
        Run low;
        low.pattern({38, 42, 31, 45, 40, 36}, 600);
        CHECK(low.snap().drop_count == 0);
        // ...but its collapse to 15 fps is a drop.
        low.at(15, 10).at(40, 30);
        CHECK(low.snap().drop_count == 1);
    }
    // A match's quiet opening does not set the baseline: ten minutes of a busy match at 55 fps, a
    // menu, then the next match opens at 115 fps for two minutes and settles at 50. Against the
    // session's busy-match level that is no drop. A 180 s baseline (MAG_FPS_DROP_BASELINE=180, the
    // old default) would be the opening itself and call it one.
    {
        auto session = [](Run &r) {
            r.at(55, 660).phase(MAG_SESSION_PHASE_MENU).at(120, 30).phase(MAG_SESSION_PHASE_MATCH).at(115, 120).at(50, 30).at(55, 60);
            return r.snap();
        };
        Run steady;
        const Snapshot s = session(steady);
        CHECK(s.drop_count == 0);
        DropConfig short_span = Run::floor_60();
        short_span.baseline_seconds = 180;
        short_span.warmup_seconds = 30;
        Run quick(MAG_SESSION_PHASE_MATCH, short_span);
        const Snapshot q = session(quick);
        CHECK(q.drop_count == 1);
        if (q.drops.size() == 1) NEAR(q.drops[0].baseline_fps, 115, 1e-3);
        // A real collapse in that match is still a drop, against the busy-match level.
        Run deep;
        session(deep);
        deep.at(15, 10).at(55, 30);
        const Snapshot d = deep.snap();
        CHECK(d.drop_count == 1);
        if (d.drops.size() == 1) CHECK(d.drops[0].baseline_fps < 60);
    }
    // The cap: six drops, the worst three kept, oldest first.
    {
        DropConfig c = Run::floor_60();
        c.keep = 3;
        Run r(MAG_SESSION_PHASE_MATCH, c);
        r.at(100, 120);
        const double rates[] = {50, 20, 45, 10, 55, 30};
        for (double rate : rates) r.at(rate, 10).at(100, 60);
        const Snapshot s = r.snap();
        CHECK(s.drop_count == 6 && s.drops.size() == 3);
        if (s.drops.size() == 3) {
            NEAR(s.drops[0].mean_fps, 20, 1e-6);
            NEAR(s.drops[1].mean_fps, 10, 1e-6);
            NEAR(s.drops[2].mean_fps, 30, 1e-6);
            CHECK(s.drops[0].start_s < s.drops[1].start_s && s.drops[1].start_s < s.drops[2].start_s);
        }
        CHECK(summary_json(s).find("\"count\": 6") != std::string::npos);
    }
    // Context: the server went silent through the drop (both), and audio underran during it.
    {
        Run r;
        r.m.network().set_available();
        r.m.net_event(socket_call(net::Kind::Connect, 4, net::Transport::Stream, server, 10473, 0), 1);
        r.stream = true;
        r.at(100, 120);
        r.silent = true;
        r.audio[MAG_SESSION_AUDIO_UNDERRUNS] = 7;
        r.at(30, 20);
        r.silent = false;
        r.at(100, 30);
        const Snapshot s = r.snap();
        CHECK(s.drops.size() == 1);
        if (s.drops.size() == 1) {
            const Drop &d = s.drops[0];
            CHECK(d.network && std::string(d.verdict) == "both");
            NEAR(d.network_gap_ms, 20000, 150);
            CHECK(d.audio && d.audio_delta[MAG_SESSION_AUDIO_UNDERRUNS] == 7);
            CHECK(drop_line(d).find("network gaps") != std::string::npos && drop_line(d).find("underruns +7") != std::string::npos);
        }
    }
    // Off: nothing is detected and the summary says so.
    {
        Run r(MAG_SESSION_PHASE_MATCH, drop_config(env_off));
        r.at(100, 120).at(30, 20).at(100, 30);
        const Snapshot s = r.snap();
        CHECK(s.drop_count == 0 && summary_json(s).find("\"fps_drops\": {\"enabled\": false}") != std::string::npos);
    }
    // The summary the Python test reads: a drop of 34 fps from 98 for 41 s in a match.
    Run r;
    r.at(98, 180).at(34, 41).at(98, 30);
    Snapshot s = r.snap();
    s.role = "engine";
    s.ending = "exit";
    std::ofstream(std::string(scratch) + "/drops.json") << summary_json(s);
}

// The shipped drop thresholds, converted from presents to frames (docs/player-settings.md,
// "Counting frames"): what was a drop from 144 or 93 presents a second to 56 or less still is one.
static void default_thresholds() {
    auto drops = [](double baseline, double low, double refresh_hz) {
        Run r(MAG_SESSION_PHASE_MATCH, DropConfig{});
        if (refresh_hz > 0) r.m.set_display(refresh_hz, 1, 0);
        r.at(baseline, 120).at(low, 10).at(baseline, 30);
        return r.snap().drop_count;
    };
    for (double hz : {0.0, 144.0}) {
        CHECK(drops(80, 34, hz) == 0 && drops(80, 30, hz) == 1);  // 60 presents were the limit
        CHECK(drops(50, 34, hz) == 0 && drops(50, 28, hz) == 1);
        CHECK(drops(30, 20, hz) == 0 && drops(30, 16, hz) == 1);  // 60% of the baseline
    }
    // At 60 Hz the display held the baseline to 60 presents, and the limit to 36: 19 frames.
    CHECK(drops(50, 21, 60) == 0 && drops(50, 18, 60) == 1);
}

// A present of a flip already shown is a present, not a frame: the frame's time is not split, and
// the summary has both counts, for the session and for each minute.
static void repeated_presents() {
    Monitor m(0);
    uint64_t t = 1, flips = 0;
    auto present = [&](uint64_t flip) { if (m.presented(flip)) m.frame(t); };
    present(++flips);
    while (t < 60000 * ms) {  // 64 ms frames, each presented again 16 ms later
        t += 16 * ms;
        present(flips);
        t += 48 * ms;
        present(++flips);
    }
    Snapshot s = m.snapshot(t);
    CHECK(s.guest_flips == flips && s.presents == 2 * flips - 1 && s.frames == flips - 1);
    CHECK(s.slow[1] == s.frames);  // every one over 50 ms, none hidden
    CHECK(s.minutes.size() == 1);
    // A minute without repeats, in which the FIFO passed two flips that were never presented.
    const uint64_t before = flips;
    flips += 2;
    while (t < 120000 * ms) { t += 20 * ms; present(++flips); }
    s = m.snapshot(t);
    CHECK(s.minutes.size() == 2);
    if (s.minutes.size() == 2) {
        CHECK(s.minutes[0].guest_flips == before && s.minutes[0].presents == 2 * before - 1 && s.minutes[0].frames == before - 1);
        CHECK(s.minutes[1].guest_flips == flips - before && s.minutes[1].presents == flips - before - 2);
        CHECK(s.minutes[1].frames == s.minutes[1].presents);
        CHECK(minute_verdict(s.minutes[1]) == std::string("ok"));
    }
    const std::string json = summary_json(s);
    CHECK(json.find("\"schema_version\": 2,") != std::string::npos);
    CHECK(json.find("\"guest_flips\": " + std::to_string(flips) + ",\n    \"presents\": " + std::to_string(s.presents)) != std::string::npos);
    CHECK(json.find("\"frames\": " + std::to_string(before - 1) + ", \"guest_flips\": " + std::to_string(before) + ", \"presents\": ") !=
          std::string::npos);
}

// Match context: the map from the archives the game opens, map loads as loading, and each
// minute's, hitch's and drop's phase and map.
static void match_context() {
    CHECK(map_from_path("/dev_bdvd/PS3_GAME/USRDIR/run/mag/ps3/levels/mag_canal_final.psarc") == "mag_canal_final");
    CHECK(map_from_path("/levels/mag_canal_final.psarc.sdat").empty());
    CHECK(map_from_path("/audio/levels.psarc").empty() && map_from_path("/levels/.psarc").empty());
    CHECK(map_from_path("/levels/sub/mag_canal_final.psarc").empty() && map_from_path(nullptr).empty());
    CHECK(map_from_path("/levels/odd name;x.psarc") == "odd_name_x");
    const char *canal = "/dev_bdvd/PS3_GAME/USRDIR/run/mag/ps3/levels/mag_canal_final.psarc";
    const char *kennicott = "/dev_bdvd/PS3_GAME/USRDIR/run/mag/ps3/levels/mag_kennicott_final.psarc";

    Monitor m(0);
    m.set_default_phase(MAG_SESSION_PHASE_MENU);
    uint64_t t = 1;
    m.frame(t);
    CHECK(m.loading(t));  // boot
    uint64_t written = 0;  // the summary writer's snapshots, every 10 s
    auto after = [&](uint64_t duration_ms) {
        t += duration_ms * ms;
        m.frame(t);
        if (t / (10000 * ms) != written) { written = t / (10000 * ms); m.snapshot(t); }
    };
    auto steady = [&](uint64_t until_ms) { while (t < until_ms * ms) after(16); };
    steady(100000);
    m.file_opened("/dev_bdvd/PS3_GAME/USRDIR/run/mag/ps3/main.psarc", t);  // not a map
    Snapshot s = m.snapshot(t);
    CHECK(!s.files_seen && s.maps.empty());
    MatchView view = m.match_view(t);
    CHECK(!view.on_foot && view.match == 0 && view.archive.empty() && view.level_open_s < 0 && view.on_foot_s < 0 && !view.level_loads);
    CHECK(!m.loading(t));
    // A map load: its archive opened many times over 40 s, with sub-second stutter, all loading.
    for (int i = 0; i < 20; ++i) {
        m.file_opened(canal, t);
        after(i % 5 == 0 ? 700 : 16);
        steady(t / ms + 2000);
    }
    CHECK(m.loading(t + 60000 * ms));  // still waiting for the first on-foot signal
    m.set_phase(MAG_SESSION_PHASE_MATCH, t);
    CHECK(!m.loading(t));
    steady(200000);
    after(300);  // a hitch on foot, on the map
    // The match a level check sees, and what it records (src/v212_level_check.h).
    view = m.match_view(t);
    CHECK(view.on_foot && view.match == 0 && view.map == "mag_canal_final" && view.archive == canal && view.level_loads == 1);
    CHECK(view.level_open_s > 100 && view.on_foot_s > 50 && view.on_foot_s < 60);
    m.set_phase(MAG_SESSION_PHASE_MENU, t);  // the pause menu: still the same spawn
    m.set_phase(MAG_SESSION_PHASE_MATCH, t);
    CHECK(m.match_view(t).on_foot_s == view.on_foot_s);
    CHECK(summary_json(m.snapshot(t)).find("level_problems") == std::string::npos);
    m.level_problem(LevelProblem{0, view.map, "not_found", {{"block_null", "true", false}, {"archive", "a \"b\\", true}}}, t);
    CHECK(summary_json(m.snapshot(t)).find("\"map\": \"mag_canal_final\", \"problem\": \"not_found\", \"block_null\": true, "
                                           "\"archive\": \"a__b_\"}],") != std::string::npos);
    m.level_ready_late(t + 5000 * ms);
    CHECK(summary_json(m.snapshot(t)).find("\"archive\": \"a__b_\", \"ready_s\": ") != std::string::npos);
    steady(260000);
    m.match_ended(t);
    CHECK(m.loading(t) && !m.loading(t + 16000 * ms));
    steady(270000);
    m.file_opened(kennicott, t);  // the next match, on another map
    view = m.match_view(t);
    CHECK(!view.on_foot && view.match == 1 && view.map == "mag_kennicott_final" && view.level_loads == 2 && view.on_foot_s < 0);
    CHECK(view.level_open_s < 0.1);
    steady(300000);
    m.set_phase(MAG_SESSION_PHASE_MATCH, t);
    steady(450000);
    m.match_ended(t);
    steady(650000);
    m.file_opened(kennicott, t);  // the same map again, much later: another load
    steady(651000);
    s = m.snapshot(t);
    CHECK(s.files_seen && s.maps.size() == 2);
    CHECK(s.map_loads.size() == 3);
    if (s.map_loads.size() == 3 && s.maps.size() == 2) {
        NEAR(s.map_loads[0].at_s, 100, 0.1);
        CHECK(s.maps[size_t(s.map_loads[0].map)] == "mag_canal_final");
        CHECK(s.maps[size_t(s.map_loads[1].map)] == "mag_kennicott_final" && s.map_loads[2].map == s.map_loads[1].map);
        // Load times: to the local player on foot; the last load never got there.
        CHECK(s.map_loads[0].s > 40 && s.map_loads[0].s < 46);  // twenty openings about 2 s apart
        NEAR(s.map_loads[1].s, 30, 0.1);
        CHECK(s.map_loads[2].s < 0);
    }
    CHECK(s.loading_slow[3] == 4);  // the four 700 ms frames of the canal load; not the 300 ms frame on foot
    bool on_foot = false;
    for (const Hitch &h : s.hitches)
        if (h.phase == MAG_SESSION_PHASE_MATCH) { on_foot = true; CHECK(h.map >= 0 && s.maps[size_t(h.map)] == "mag_canal_final" && !h.loading); }
    CHECK(on_foot);
    // Minutes: 0 in the menu without a map, 2 partly in the match, 3 a match on canal, 6 a match on kennicott.
    CHECK(s.minutes.size() >= 7);
    if (s.minutes.size() >= 7) {
        CHECK(s.minutes[0].phase() == MAG_SESSION_PHASE_MENU && s.minutes[0].map == -1);
        CHECK(s.minutes[2].phase_s[MAG_SESSION_PHASE_MATCH] > 1 && s.minutes[2].phase_s[MAG_SESSION_PHASE_MATCH] < 59);
        CHECK(s.minutes[3].phase() == MAG_SESSION_PHASE_MATCH && s.maps[size_t(s.minutes[3].map)] == "mag_canal_final");
        NEAR(s.minutes[3].phase_s[MAG_SESSION_PHASE_MATCH], 60, 0.1);
        CHECK(s.minutes[6].phase() == MAG_SESSION_PHASE_MATCH && s.maps[size_t(s.minutes[6].map)] == "mag_kennicott_final");
    }
    const std::string json = summary_json(s);
    CHECK(json.find("\"maps\": {\"available\": true, \"loads\": [{\"at_s\": 100.0, \"map\": \"mag_canal_final\", \"s\": 4") != std::string::npos);
    CHECK(json.find("{\"minute\": 3, \"phase\": \"match\", \"map\": \"mag_canal_final\"") != std::string::npos);
    CHECK(json.find("\"phase\": \"match\", \"map\": \"mag_canal_final\", \"builds\"") != std::string::npos ||
          json.find("\"phase\": \"match\", \"map\": \"mag_canal_final\"}") != std::string::npos);
    CHECK(json.find("\"match_s\": ") != std::string::npos);  // a minute partly in a match
    // Without the runtime's file observer the summary says so.
    Monitor plain(0);
    CHECK(summary_json(plain.snapshot(1)).find("\"maps\": {\"available\": false}") != std::string::npos);

    // The drop detector: a map load in a menu whose frames never reach a second (a slower machine
    // shows 0.9 s at most) is loading from its archive's opening, so it is never a drop.
    Run load(MAG_SESSION_PHASE_MENU);
    load.at(120, 120);
    load.m.file_opened(canal, load.t);
    load.at(20, 6).at(120, 30);
    CHECK(load.snap().drop_count == 0);
    Run control(MAG_SESSION_PHASE_MENU);  // the same stutter without the archive is a menu drop
    control.at(120, 120).at(20, 6).at(120, 30);
    CHECK(control.snap().drop_count == 1);
    // A match drop carries the map.
    Run match;
    match.m.file_opened(kennicott, 1);
    match.at(100, 120).at(30, 10).at(100, 30);
    const Snapshot d = match.snap();
    CHECK(d.drops.size() == 1 && d.drops[0].map == 0 && summary_json(d).find("\"phase\": \"match\", \"map\": \"mag_kennicott_final\", \"baseline_fps\"") != std::string::npos);
}

// The host's CPU: each minute's shares and a drop's, from cumulative readings; and this computer's.
static void host_cpu() {
    Run r;
    r.host = true;
    r.at(100, 30);
    r.busy_share = 0.875;  // one second with something else taking 10 of the 16 CPUs
    r.at(100, 1);
    r.busy_share = 0.5;
    r.at(100, 30);
    r.snap();  // the summary writer closes minute 0
    r.at(100, 60);
    r.snap();
    // Contention: the computer is busy with something else while the frame rate drops.
    r.busy_share = 0.95;
    r.mag_share = 0.2;
    r.at(30, 10);
    r.busy_share = 0.5;
    r.mag_share = 0.25;
    r.at(100, 30);
    const Snapshot s = r.snap();
    CHECK(s.host_seen && s.host_cpus == 16 && s.host_runnable);
    CHECK(s.minutes.size() >= 2);
    if (s.minutes.size() >= 2) {
        const HostShare &first = s.minutes[0].host;
        CHECK(first.seen && first.runnable_known);
        NEAR(first.mag_pct, 25, 0.5);
        NEAR(first.other_max_pct, 62.5, 0.5);
        NEAR(first.runnable, 8, 1e-9);
        CHECK(first.cpu_pct > 50 && first.cpu_pct < 51.5);
        NEAR(s.minutes[1].host.other_max_pct, 25, 0.5);
    }
    CHECK(s.drops.size() == 1);
    if (s.drops.size() == 1) {
        const HostShare &h = s.drops[0].host;
        CHECK(h.seen);
        // The capture is 5 s before, the 10 s drop and 5 s after.
        NEAR(h.cpu_pct, (10 * 95 + 10 * 50) / 20.0, 1.0);
        NEAR(h.mag_pct, (10 * 20 + 10 * 25) / 20.0, 1.0);
        CHECK(drop_line(s.drops[0]).find("; host cpu 72% (MAG 22%)") != std::string::npos);
    }
    const std::string json = summary_json(s);
    CHECK(json.find("\"host\": {\"available\": true, \"cpus\": 16, \"runnable\": true}") != std::string::npos);
    CHECK(json.find("\"host\": {\"cpu\": ") != std::string::npos && json.find("\"other_max\": 62.5") != std::string::npos);
    CHECK(json.find("\"other\": ") != std::string::npos && json.find("\"run\": 8.0") != std::string::npos);
    // Without readings the summary says so, and minutes carry none.
    Run plain;
    plain.at(100, 70);
    const Snapshot p = plain.snap();
    CHECK(!p.host_seen && !p.minutes.empty() && !p.minutes[0].host.seen);
    CHECK(summary_json(p).find("\"host\": {\"available\": false}") != std::string::npos);
    // This computer: the readings move, busy within total, and MAG's own time grows as it works.
    machine::Sample a, b;
    CHECK(machine::sample(a) && a.ok && a.cpus > 0 && a.busy_ns <= a.total_ns);
    volatile double sink = 0;
    const auto until = std::chrono::steady_clock::now() + std::chrono::milliseconds(30);
    while (std::chrono::steady_clock::now() < until) sink = sink + 1;
    CHECK(machine::sample(b) && b.process_ns > a.process_ns && b.total_ns >= a.total_ns);
#if defined(__linux__)
    CHECK(b.runnable >= 1);
#endif
    std::printf("[session_monitor] host cpus=%u runnable=%d process_ms=%.1f\n", b.cpus, b.runnable, double(b.process_ns) / 1e6);
}

// What a slow frame was doing: the watcher's look at a frame due 200 ms, kept when the frame ends
// at 250 ms or more; and a map load's time and builds.
static void slow_frame_states(const char *scratch) {
    auto guest = [](unsigned tid, const char *name, const char *state) {
        GuestThread g;
        g.tid = tid;
        g.name = name;
        g.state = state;
        return g;
    };
    const std::vector<GuestThread> guests = {guest(7, "Streamer", "sys_fs_read"), guest(1, "main", "sys_lwcond_queue_wait"),
                                             guest(2, "RenderThread", ""), guest(3, "Audio", "cellAudio Port;x")};
    Monitor m(0);
    m.set_states_watched();
    m.set_default_phase(MAG_SESSION_PHASE_MATCH);
    uint64_t t = 1;
    m.frame(t);
    auto steady = [&](uint64_t until_ms) { while (t < until_ms * ms) { t += 10 * ms; m.frame(t); } };
    // A frame due for 410 ms, out of boot (loading) and in a match: the watcher looks at 200 ms.
    steady(70000);
    m.walker(MAG_WALKER_PRESENT, t);
    CHECK(!m.look_due(t + 150 * ms) && m.look_due(t + 200 * ms));
    m.look(guests, t + 210 * ms);
    CHECK(!m.look_due(t + 260 * ms));  // one look per frame
    t += 410 * ms;
    m.frame(t);
    // A 300 ms frame nobody looked at, and a 220 ms one that was looked at: neither is kept.
    steady(71000);
    t += 300 * ms;
    m.frame(t);
    steady(72000);
    m.look(guests, t + 200 * ms);
    t += 220 * ms;
    m.frame(t);
    // Fourteen more looked-at frames, 260 to 520 ms: only the longest states_kept stay.
    for (int i = 0; i < 14; ++i) {
        steady(73000 + 1000 * uint64_t(i));
        m.look(guests, t + 200 * ms);
        t += (260 + 20 * uint64_t(i)) * ms;
        m.frame(t);
    }
    const Snapshot s = m.snapshot(t);
    CHECK(s.states_watched && s.state_frames == 16 && s.state_looked == 15);
    CHECK(s.states.size() == states_kept);
    if (s.states.size() == states_kept) {
        const FrameStates &worst = s.states[0];
        NEAR(worst.ms, 520, 0.1);
        CHECK(!worst.loading && worst.phase == MAG_SESSION_PHASE_MATCH && worst.ppu_total == 4 && worst.ppu.size() == 4);
        CHECK(s.thread_names[size_t(worst.ppu[0].name)] == "main" && worst.ppu[0].state == "sys_lwcond_queue_wait");
        CHECK(worst.ppu[1].state == "guest" && worst.ppu[2].state == "cellAudio_Port_x" && worst.ppu[3].state == "sys_fs_read");
        NEAR(worst.look_ms, 200, 0.1);
        bool found = false;  // the 410 ms frame, with the walker presenting
        for (const FrameStates &f : s.states)
            if (std::fabs(f.ms - 410) < 0.1) { found = true; CHECK(f.walker == MAG_WALKER_PRESENT); NEAR(f.look_ms, 210, 0.1); }
        CHECK(found);
        for (size_t i = 1; i < s.states.size(); ++i) CHECK(s.states[i - 1].ms >= s.states[i].ms);
    }
    const std::string json = summary_json(s);
    CHECK(json.find("\"slow_frame_states\": {\"available\": true, \"frames\": 16, \"looked\": 15, \"kept\": [") != std::string::npos);
    CHECK(json.find("\"ms\": 520, \"phase\": \"match\", \"look_ms\": 200, \"walker\": \"present\", \"threads\": 4, \"ppu\": [[0, "
                    "\"sys_lwcond_queue_wait\"], [1, \"guest\"], [2, \"cellAudio_Port_x\"], [3, \"sys_fs_read\"]]}") != std::string::npos);
    std::ofstream(std::string(scratch) + "/states.json") << json;
    // Boot frames are loading: kept after every frame outside loading.
    Monitor boot(0);
    boot.set_states_watched();
    uint64_t b = 1;
    boot.frame(b);
    b += 10 * ms; boot.frame(b);
    boot.look(guests, b + 200 * ms);
    b += 900 * ms; boot.frame(b);
    b += 70000 * ms; boot.frame(b);  // a 70 s frame: past the boot, outside a match: a loading screen
    for (uint64_t i = 0; i < 3; ++i) { b += 10 * ms; boot.frame(b); }
    boot.set_phase(MAG_SESSION_PHASE_MATCH, b);
    for (uint64_t i = 0; i < 3; ++i) { b += 10 * ms; boot.frame(b); }
    boot.look(guests, b + 200 * ms);
    b += 300 * ms; boot.frame(b);
    const Snapshot bs = boot.snapshot(b);
    CHECK(bs.states.size() == 2 && !bs.states[0].loading && bs.states[1].loading && bs.states[1].ms > bs.states[0].ms);
    // Without the watcher the summary says so.
    Monitor plain(0);
    CHECK(summary_json(plain.snapshot(1)).find("\"slow_frame_states\": {\"available\": false}") != std::string::npos);

    // A map load's time and builds: the archive opens in the menu, the player is on foot 25 s later.
    Monitor maps(0);
    BuildInfo info;
    info.available = true;
    info.version = 2;
    info.totals.pipelines = 10;
    maps.build_info(info);
    maps.set_default_phase(MAG_SESSION_PHASE_MENU);
    maps.frame(1);
    maps.file_opened("/dev_bdvd/PS3_GAME/USRDIR/run/mag/ps3/levels/mag_canal_final.psarc", 5000 * ms);
    info.totals.pipelines = 250;
    info.totals.pipeline_ns = 4000 * ms;
    info.totals.translations = 80;
    maps.build_info(info);
    maps.set_phase(MAG_SESSION_PHASE_MATCH, 30000 * ms);
    const std::string mj = summary_json(maps.snapshot(31000 * ms));
    CHECK(mj.find("\"loads\": [{\"at_s\": 5.0, \"map\": \"mag_canal_final\", \"s\": 25.0, \"build_ms\": 4000, \"shaders\": 80, "
                  "\"pipelines\": 240}]") != std::string::npos);
}

// Threads and the RSX walker: each minute's CPU per thread and the walker loop's split, from
// synthetic cumulative readings; and this computer's per-thread CPU clock.
static void threads_and_walker(const char *scratch) {
    CHECK(thread_name("Main Thread/1") == "Main_Thread_1" && thread_name("") == "unnamed" && thread_name(nullptr) == "unnamed");
    CHECK(thread_name(std::string(80, 'x').c_str()).size() == thread_name_max);
    Run r;
    r.host = true;  // MAG at 25% of 16 CPUs: 400% of one core
    ThreadSample sample;
    sample.walker_known = sample.main_known = true;
    // Guest PPU threads: main (its CPU comes from its own clock), a renderer at half a core, audio
    // at a tenth, and a loader that starts 30 s in at a fifth.
    auto guest = [](unsigned tid, const char *name, uint64_t cpu) {
        GuestThread g;
        g.tid = tid;
        g.name = name;
        g.cpu_known = tid != 1;
        g.cpu_ns = tid != 1 ? cpu : 0;
        return g;
    };
    uint64_t render = 3000 * ms, audio = 700 * ms, loader = 0;  // time they had used before the first reading
    for (int second = 1; second <= 60; ++second) {
        // The walker's loop over this second: 100 ms waiting, 700 walking the FIFO, 150 presenting, 50 pumping.
        const uint64_t from = r.t;
        r.m.walker(MAG_WALKER_IDLE, from);
        r.m.walker(MAG_WALKER_FIFO, from + 100 * ms);
        r.m.walker(MAG_WALKER_PRESENT, from + 800 * ms);
        r.m.walker(MAG_WALKER_PUMP, from + 950 * ms);
        r.at(100, 1);
        r.m.walker(MAG_WALKER_IDLE, r.t);  // closes the pump segment at the second's end
        sample.walker_ns += 900 * ms;      // 90% of a core
        sample.main_ns += 600 * ms;        // 60%
        render += 500 * ms;
        audio += 100 * ms;
        if (second > 30) loader += 200 * ms;
        sample.guests = {guest(1, "main", 0), guest(2, "RenderThread", render), guest(3, "Audio Mixer", audio)};
        if (second > 30) sample.guests.push_back(guest(5, "Loader", loader));
        r.m.threads(sample, r.t);
    }
    const Snapshot s = r.snap();
    CHECK(s.threads_seen && s.walker_cpu && s.main_cpu && s.guest_cpu && s.walker_marked);
    CHECK(s.thread_names.size() == 4);
    CHECK(!s.minutes.empty());
    if (!s.minutes.empty()) {
        const ThreadShare &t = s.minutes[0].threads;
        CHECK(t.seen);
        NEAR(t.walker, 90, 0.01);
        NEAR(t.main, 60, 0.01);
        // The first reading is the baseline: 59 s of the renderer and audio, 30 of the loader.
        NEAR(t.ppu, 50 + 10 + 20.0 * 30 / 59, 0.01);
        NEAR(t.rest, 400 - 90 - 60 - (60 + 20.0 * 30 / 59), 0.01);
        CHECK(t.top.size() == 2);
        if (t.top.size() == 2) {
            CHECK(s.thread_names[size_t(t.top[0].first)] == "RenderThread" && s.thread_names[size_t(t.top[1].first)] == "Loader");
            NEAR(t.top[0].second, 50, 0.01);
        }
        const WalkerShare &w = s.minutes[0].walker;
        CHECK(w.seen && w.marks == 60 * 5);
        NEAR(w.pct[MAG_WALKER_IDLE], 10, 0.01);
        NEAR(w.pct[MAG_WALKER_FIFO], 70, 0.01);
        NEAR(w.pct[MAG_WALKER_PRESENT], 15, 0.01);
        NEAR(w.pct[MAG_WALKER_PUMP], 5, 0.01);
        NEAR(w.pct[MAG_WALKER_OTHER], 0, 0.01);
    }
    // A thread id reused by another thread, and a minute where the guests' CPU is not known.
    for (int second = 61; second <= 121; ++second) {
        r.at(100, 1);
        sample.walker_ns += 500 * ms;
        sample.main_ns += 600 * ms;
        render += 500 * ms;
        sample.guests = {guest(1, "main", 0), guest(2, "RenderThread", render), guest(5, "Streamer", (second - 60) * 300 * ms)};
        r.m.threads(sample, r.t);
    }
    Snapshot two = r.snap();
    CHECK(two.minutes.size() >= 2);
    if (two.minutes.size() >= 2) {
        const ThreadShare &t = two.minutes[1].threads;
        NEAR(t.walker, 50, 0.01);
        NEAR(t.ppu, 50 + 30, 0.6);  // the Streamer's first second counts in full
        CHECK(t.top.size() == 2 && two.thread_names[size_t(t.top[1].first)] == "Streamer");
        CHECK(!two.minutes[1].walker.seen);  // the walker marked nothing this minute
    }
    r.m.set_display(143.9, 1, 0);
    two = r.snap();
    const std::string json = summary_json(two);
    CHECK(json.find("\"threads\": {\"available\": true, \"walker_cpu\": true, \"main_cpu\": true, \"guest_cpu\": true, "
                    "\"walker_states\": true, \"names\": [\"main\", \"RenderThread\", \"Audio_Mixer\", \"Loader\", \"Streamer\"]}") !=
          std::string::npos);
    CHECK(json.find("\"cpu\": {\"walker\": 90.0, \"main\": 60.0, \"ppu\": 70.2, \"rest\": 179.8, \"top\": [[1, 50.0], [3, 10.2]]}") !=
          std::string::npos);
    CHECK(json.find("\"walker\": {\"other\": 0.0, \"idle\": 10.0, \"fifo\": 70.0, \"present\": 15.0, \"pump\": 5.0, \"marks\": 300}") !=
          std::string::npos);
    CHECK(json.find("\"display\": {\"available\": true, \"refresh_hz\": 143.9, \"vsync\": true, \"present_thread\": false}") !=
          std::string::npos);
    std::ofstream(std::string(scratch) + "/threads.json") << json;
    // Without readings: no thread section, no per-minute keys.
    Run plain;
    plain.at(100, 70);
    const std::string none = summary_json(plain.snap());
    CHECK(none.find("\"threads\": {\"available\": false}") != std::string::npos && none.find("\"cpu\": {") == std::string::npos);
    CHECK(none.find("\"display\": {\"available\": false}") != std::string::npos && none.find("\"walker\": {") == std::string::npos);
    // Only some readings: the walker's, and guests without CPU (macOS, Linux): no ppu, no top.
    Run some;
    ThreadSample partial;
    partial.walker_known = true;
    for (int second = 1; second <= 61; ++second) {
        some.at(100, 1);
        partial.walker_ns += 250 * ms;
        partial.guests = {guest(1, "main", 0)};
        partial.guests[0].cpu_known = false;
        some.m.threads(partial, some.t);
    }
    const Snapshot p = some.snap();
    CHECK(!p.minutes.empty() && p.minutes[0].threads.seen && p.minutes[0].threads.ppu < 0 && p.minutes[0].threads.main < 0);
    CHECK(summary_json(p).find("\"cpu\": {\"walker\": 25.0}") != std::string::npos);  // no host readings: no rest

    // This computer: a thread's own clock moves while it works, and another thread can read it.
    machine::ThreadClock self = machine::this_thread_clock();
    uint64_t before = 0, after = 0;
    CHECK(self.ok && machine::thread_cpu_ns(self, before));
    volatile double sink = 0;
    const auto until = std::chrono::steady_clock::now() + std::chrono::milliseconds(40);
    while (std::chrono::steady_clock::now() < until) sink = sink + 1;
    bool read = false;
    std::thread([&] { read = machine::thread_cpu_ns(self, after); }).join();
    CHECK(read && after > before && after - before >= 10 * ms);
    machine::ThreadClock none_clock;
    uint64_t zero = 1;
    CHECK(!machine::thread_cpu_ns(none_clock, zero) && zero == 0);
}

// The OS's round-trip time for a real loopback TCP connection (POSIX here; Windows' SIO_TCP_INFO is
// checked on a Windows machine with the same function). Not a socket: no time.
static void round_trip() {
    CHECK(net::tcp_round_trip_ms(-1) < 0);
#ifndef _WIN32
    const int listener = socket(AF_INET, SOCK_STREAM, 0), client = socket(AF_INET, SOCK_STREAM, 0);
    sockaddr_in a{};
    a.sin_family = AF_INET;
    a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    socklen_t length = sizeof a;
    CHECK(bind(listener, (sockaddr *)&a, sizeof a) == 0 && listen(listener, 1) == 0);
    CHECK(getsockname(listener, (sockaddr *)&a, &length) == 0);
    CHECK(connect(client, (sockaddr *)&a, sizeof a) == 0);
    const int server_side = accept(listener, nullptr, nullptr);
    char buffer[64] = {};
    for (int i = 0; i < 20; ++i) {
        CHECK(send(client, "ping", 4, 0) == 4);
        CHECK(recv(server_side, buffer, sizeof buffer, 0) == 4);
        CHECK(send(server_side, "pong", 4, 0) == 4);
        CHECK(recv(client, buffer, sizeof buffer, 0) == 4);
    }
    const double rtt = net::tcp_round_trip_ms(client);
    std::printf("[session_monitor] loopback tcp rtt %.3f ms\n", rtt);
    CHECK(rtt >= 0 && rtt < 1000);  // known, and a loopback one is short
    CHECK(net::tcp_round_trip_ms(listener) < 1000);
    close(server_side);
    close(client);
    close(listener);
#endif
}

#ifdef MAG_TEST_FS_STUB
extern "C" void stub_fs_open(const char *path, int fd);
#endif

// What tells a server that never answered from one that did (player_sign_in_refusal.h): TCP
// connections tried and bytes received, over every socket and peer.
static void tcp_totals() {
    Monitor m(0);
    uint64_t connects = 9, received = 9;
    CHECK(!m.network().tcp_totals(connects, received) && connects == 0 && received == 0);  // no socket reports
    m.network().set_available();
    CHECK(m.network().tcp_totals(connects, received) && connects == 0 && received == 0);
    m.net_event(socket_call(net::Kind::Connect, 4, net::Transport::Stream, server, 10073, -1, 61), 1000);  // ECONNREFUSED
    m.net_event(socket_call(net::Kind::Connect, 4, net::Transport::Stream, server, 10073, 0), 2000);
    m.net_event(socket_call(net::Kind::Send, 4, net::Transport::Stream, none, 0, 80), 3000);
    m.net_event(socket_call(net::Kind::Recv, 4, net::Transport::Stream, none, 0, 0), 4000);  // closed at once
    m.net_event(socket_call(net::Kind::Recv, 4, net::Transport::Stream, none, 0, -1, 54), 5000);  // ECONNRESET
    m.net_event(socket_call(net::Kind::Recv, 5, net::Transport::Datagram, server, 10074, 48), 6000);  // not TCP
    CHECK(m.network().tcp_totals(connects, received) && connects == 2 && received == 0);
    m.net_event(socket_call(net::Kind::Recv, 4, net::Transport::Stream, none, 0, 120), 7000);
    CHECK(m.network().tcp_totals(connects, received) && connects == 2 && received == 120);
}

static void process_monitor(const char *scratch) {
    unsigned long long connects = 9, received = 9;
    CHECK(mag_session_network_tcp(&connects, &received) == 0 && connects == 0 && received == 0);  // not started
#ifdef _WIN32
    _putenv_s("MAG_SESSION_DIR", scratch);
#else
    setenv("MAG_SESSION_DIR", scratch, 1);
#endif
    mag_session_monitor_start("engine");
    mag_session_monitor_start("launcher");  // ignored: one monitor per process
#ifdef MAG_TEST_FS_STUB
    // The runtime's file observer (a stand-in): a failed open, another file, then a map's archive.
    stub_fs_open("/dev_bdvd/PS3_GAME/USRDIR/run/mag/ps3/levels/mag_missing.psarc", -1);
    stub_fs_open("/dev_bdvd/PS3_GAME/USRDIR/run/mag/ps3/main.psarc", 7);
    stub_fs_open("/dev_bdvd/PS3_GAME/USRDIR/run/mag/ps3/levels/mag_test_map.psarc", 9);
#endif
    // The engine's frame clock thread: it registers as the walker, says what the display is, and
    // marks its loop.
    mag_session_register_thread(MAG_SESSION_THREAD_WALKER);
    mag_session_register_thread(MAG_SESSION_THREAD_PPU_MAIN);
    mag_session_set_display(60, 1, 1);
    uint64_t flips = 0;
    for (int i = 0; i < 5; ++i) {
        mag_session_walker(MAG_WALKER_PRESENT);
        mag_session_frame_presented(++flips);
        mag_session_walker(MAG_WALKER_IDLE);
        std::this_thread::sleep_for(std::chrono::milliseconds(2));
    }
    // A frame due 450 ms: the watcher looks at it through the guest probe (a stand-in for the
    // runtime's thread table), and the frame keeps the look.
    set_guest_probe([] {
        GuestThread g;
        g.tid = 1;
        g.name = "main";
        g.state = "sys_event_queue_receive";
        return std::vector<GuestThread>{g};
    });
    std::this_thread::sleep_for(std::chrono::milliseconds(450));
    mag_session_frame_presented(++flips);
    mag_session_set_phase(MAG_SESSION_PHASE_MATCH);
    mag_session_monitor_finish("window_closed");
    mag_session_monitor_finish("exit");  // ignored: the first ending stays
    std::ifstream in(std::string(scratch) + "/session-engine.json");
    std::stringstream text;
    text << in.rdbuf();
    CHECK(text.str().find("\"ending\": \"window_closed\"") != std::string::npos);
    CHECK(text.str().find("\"phase\": \"match\"") != std::string::npos);
    CHECK(text.str().find("\"walker_states\": true") != std::string::npos);
    CHECK(text.str().find("\"display\": {\"available\": true, \"refresh_hz\": 60.0, \"vsync\": true, \"present_thread\": true}") !=
          std::string::npos);
    CHECK(text.str().find("\"slow_frame_states\": {\"available\": true, \"frames\": 1, \"looked\": 1") != std::string::npos);
    CHECK(text.str().find("\"walker\": \"idle\", \"threads\": 1, \"ppu\": [[0, \"sys_event_queue_receive\"]]") != std::string::npos);
}

// The hot path's cost: Monitor::frame alone (made-up times), and the process-wide entry point
// with its clock read.
static void benchmark() {
    Monitor m(0);
    constexpr int n = 20000000;
    uint64_t t = 1;
    auto begin = std::chrono::steady_clock::now();
    for (int i = 0; i < n; ++i) { t += (i % 97 == 0) ? 70 * ms : 16666667; m.frame(t); }
    const double frame_ns = std::chrono::duration<double, std::nano>(std::chrono::steady_clock::now() - begin).count() / n;
    constexpr int calls = 5000000;
    begin = std::chrono::steady_clock::now();
    for (int i = 0; i < calls; ++i) mag_session_frame_presented(uint64_t(i) + 1000);
    const double presented_ns = std::chrono::duration<double, std::nano>(std::chrono::steady_clock::now() - begin).count() / calls;
    // One socket call into the network counters (a packet received on a streaming endpoint).
    Monitor sockets(0);
    sockets.net_event(socket_call(net::Kind::Connect, 4, net::Transport::Stream, server, 10473, 0), 1);
    constexpr int packets = 2000000;
    uint64_t when = 1;
    begin = std::chrono::steady_clock::now();
    for (int i = 0; i < packets; ++i) { when += 30 * ms; sockets.net_event(socket_call(net::Kind::Recv, 4, net::Transport::Stream, none, 0, 120), when); }
    const double socket_ns = std::chrono::duration<double, std::nano>(std::chrono::steady_clock::now() - begin).count() / packets;
    std::printf("[session_monitor] bench frame_ns=%.1f presented_ns=%.1f socket_ns=%.1f frames=%llu\n", frame_ns, presented_ns, socket_ns,
                (unsigned long long)m.snapshot(t).frames);
    CHECK(socket_ns < 2000);
    // Generous bounds against noisy machines: a 60 fps frame is 16.7 million ns.
    CHECK(frame_ns < 1000);
    CHECK(presented_ns < 2000);
    // The walker's mark: Monitor::walker alone, and the process-wide entry point with its clock
    // read (what the frame clock thread pays a few times per loop).
    Monitor walker(0);
    constexpr int marks = 20000000;
    uint64_t at = 1;
    begin = std::chrono::steady_clock::now();
    for (int i = 0; i < marks; ++i) { at += 1000; walker.walker(i % MAG_WALKER_STATE_COUNT, at); }
    const double mark_ns = std::chrono::duration<double, std::nano>(std::chrono::steady_clock::now() - begin).count() / marks;
    begin = std::chrono::steady_clock::now();
    for (int i = 0; i < calls; ++i) mag_session_walker(MagWalkerState(i % MAG_WALKER_STATE_COUNT));
    const double walker_ns = std::chrono::duration<double, std::nano>(std::chrono::steady_clock::now() - begin).count() / calls;
    // One thread's CPU reading (the summary writer takes two, plus the guest probe's, a second).
    const machine::ThreadClock self = machine::this_thread_clock();
    constexpr int reads = 200000;
    uint64_t cpu = 0, sum = 0;
    begin = std::chrono::steady_clock::now();
    for (int i = 0; i < reads; ++i) { machine::thread_cpu_ns(self, cpu); sum += cpu; }
    const double thread_read_ns = std::chrono::duration<double, std::nano>(std::chrono::steady_clock::now() - begin).count() / reads;
    std::printf("[session_monitor] bench walker_mark_ns=%.1f walker_ns=%.1f thread_cpu_read_ns=%.1f (%llu)\n", mark_ns, walker_ns,
                thread_read_ns, (unsigned long long)(sum & 1));
    CHECK(mark_ns < 1000 && walker_ns < 2000 && thread_read_ns < 100000);
}

int main(int argc, char **argv) {
    if (argc != 2) { std::fprintf(stderr, "usage: session_monitor <scratch>\n"); return 2; }
    buckets();
    counters(argv[1]);
    builds(argv[1]);
    network(argv[1]);
    loading_and_frozen();
    loading_lead_and_teardown();
    network_flows();
    drops(argv[1]);
    default_thresholds();
    repeated_presents();
    host_cpu();
    threads_and_walker(argv[1]);
    slow_frame_states(argv[1]);
    match_context();
    round_trip();
    tcp_totals();
    process_monitor(argv[1]);
    benchmark();
    if (failures) { std::fprintf(stderr, "%d failures\n", failures); return 1; }
    std::printf("[session_monitor] PASS\n");
    return 0;
}
