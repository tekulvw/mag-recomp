#pragma once
// The largest session summary the monitor can write (src/mag_session_monitor.h): every list at its
// cap, every optional field present, and the longest numbers a long session gives. Synthetic.
// tests/player_reports.cpp checks that a report of it stays within the metrics' limit.
#include "mag_session_monitor.h"
#include <string>

inline mag::session::Snapshot largest_session(const std::string &role) {
    using namespace mag::session;
    // Eight hours in, at 60 frames a second.
    const double late = 28799.88, ms = 1234.88;
    const uint64_t frames = 1727999, ns = 9999888777ull, bytes = 1ull << 30;
    auto name = [](const std::string &start, size_t index, size_t length) {
        std::string text = start + std::to_string(index) + "_";
        return text + std::string(length - text.size(), 'x');
    };
    auto counters = [](uint64_t (&to)[MAG_SESSION_AUDIO_COUNTER_COUNT], uint64_t value) { for (uint64_t &v : to) v = value; };
    // A minute's builds are smaller than a session's: `count` is the scale.
    auto builds = [&](uint64_t count, uint64_t time, uint64_t size) {
        Builds b;
        b.programs = b.translations = b.pipelines = b.cache_saves = b.uploads = b.slow_uploads = count;
        b.shader_memory_hits = b.shader_disk_hits = b.uploads_new = b.uploads_changed = b.in_place = b.evictions = b.slot_waits = count;
        b.program_ns = b.translation_ns = b.pipeline_ns = b.cache_save_ns = b.upload_ns = b.upload_wait_ns = b.slot_wait_ns = time;
        b.upload_bytes = b.new_bytes = b.changed_bytes = size;
        b.size_n.fill(count);
        b.size_bytes.fill(size);
        return b;
    };
    HostShare host;
    host.seen = host.runnable_known = true;
    host.cpu_pct = 99.9; host.mag_pct = 88.8; host.other_max_pct = 99.9; host.runnable = 28.8;

    Snapshot s;
    s.role = role;
    s.ending = "window_closed";
    s.started_unix = 1800000000; s.updated_unix = 1800028800;
    s.uptime_s = late;
    s.frames = s.guest_flips = s.presents = frames;
    s.frame_seconds = late;
    s.max_ms = ms;
    s.histogram.fill(9999);
    for (size_t i = 0; i < 4; ++i) s.slow[i] = s.loading_slow[i] = 99999;
    s.loading_seconds = late;
    s.pending_ms = 12345;  // frozen
    s.phase_seconds.fill(late);
    s.phase = MAG_SESSION_PHASE_FRONTEND;  // the longest name but "starting"
    for (size_t i = 0; i < maps_kept; ++i) s.maps.push_back(name("map_", i, map_name_max));
    const int map = int(maps_kept - 1);
    s.files_seen = true;
    s.map_loads.assign(map_loads_kept, {late, map, 88.8, builds(9999, ns, bytes)});
    s.match_ends.assign(match_ends_kept, late);
    // Its facts as src/v212_level_check.h writes them (v212_level_facts).
    LevelProblem problem;
    problem.at_s = problem.ready_s = late;
    problem.map = name("map_", 0, map_name_max);
    problem.problem = "cell_inactive";
    for (const char *key : {"block_status", "grid"}) problem.facts.push_back({key, "0x12345678", true});
    for (const char *key : {"block_null", "first_camera_nan", "spawn_camera_nan", "file_damaged", "first_level"}) problem.facts.push_back({key, "false", false});
    for (const char *key : {"request_accepted", "request_count", "first_grid_started", "spawn_grid_started", "cell_active", "level_loads"})
        problem.facts.push_back({key, "255", false});
    for (const char *key : {"budget_used", "budget_limit", "archive_bytes", "archive_expected_bytes"}) problem.facts.push_back({key, "1234567890", false});
    for (const char *key : {"first_look_s", "camera_nan_looks", "cell", "level_open_s", "on_foot_s"}) problem.facts.push_back({key, "28799", false});
    for (const char *key : {"first_camera", "spawn_camera"}) problem.facts.push_back({key, "-12345.6,-12345.6", true});
    problem.facts.push_back({"archive", "/dev_hdd0/game/SYNTHETIC/USRDIR/levels/" + problem.map + ".psarc", true});
    problem.facts.push_back({"source_commit", std::string(40, 'a'), true});
    s.level_problems.assign(level_problems_kept, problem);

    s.builds.available = s.builds.spirv_disk_cache = s.builds.vk_pipeline_cache = true;
    s.builds.version = 2;
    s.builds.backend = "vulkan";
    s.builds.pipeline_cache_loaded_bytes = bytes;
    s.builds.pipeline_worst_ns = ns;
    s.builds.totals = builds(999999, ns * 100, bytes * 100);
    for (SlowBuilds &b : s.slow_builds) {
        b.frames = b.with_builds = b.with_uploads = b.uploads_new = b.uploads_changed = 99999;
        b.frame_ms = b.build_ms = b.upload_ms = b.upload_wait_ms = b.slot_wait_ms = 9999999;
    }
    Hitch hitch;
    hitch.at_s = late; hitch.ms = ms; hitch.phase = s.phase; hitch.map = map; hitch.loading = true;
    hitch.builds = builds(999, ns / 10, bytes);
    s.hitches.assign(worst_hitches, hitch);

    s.threads_seen = s.walker_cpu = s.main_cpu = s.guest_cpu = s.walker_marked = true;
    for (size_t i = 0; i < thread_names_kept; ++i) s.thread_names.push_back(name("thread_", i, thread_name_max));
    s.states_watched = true;
    s.state_frames = s.state_looked = 99999;
    FrameStates look;
    look.at_s = late; look.ms = look.look_ms = ms; look.phase = s.phase; look.map = map; look.loading = true;
    look.walker = MAG_WALKER_PRESENT;
    look.ppu_total = guest_thread_ids;
    look.ppu.assign(state_threads, {int(thread_names_kept - 1), "sys_event_queue_receive"});
    s.states.assign(states_kept, look);
    s.display_seen = true;
    s.refresh_hz = 143.9; s.vsync = 1; s.present_thread = 0;
    s.host_seen = s.host_runnable = true;
    s.host_cpus = 128;

    s.network.available = true;
    net::EndpointStats endpoint;
    endpoint.transport = net::Transport::Datagram;
    endpoint.address = {192, 168, 100, 100};
    endpoint.port = 65535;
    endpoint.first_s = 0; endpoint.last_s = late;
    endpoint.in = endpoint.out = {9999999, bytes};
    endpoint.gaps.fill(99999);
    endpoint.longest_gap_ms = 99999;
    endpoint.gap_events = endpoint.send_blocked = endpoint.send_slow = endpoint.peer_closed = 9999;
    for (int32_t error : {49, 53, 54, 57, 60, 61, 64, 65}) endpoint.errors.push_back({error, 9999});
    endpoint.errors.resize(net::max_error_kinds);
    endpoint.rtt_samples = 99999;
    endpoint.rtt_last_ms = endpoint.rtt_min_ms = endpoint.rtt_max_ms = 1234.5; endpoint.rtt_sum_ms = 1234.5 * 99999;
    s.network.endpoints.assign(net::max_endpoints, endpoint);
    s.network.other = {256, endpoint.in, endpoint.out, 9999};
    TimelineEvent event;  // a dip with every field; a gap's entry is shorter
    event.at_s = late; event.ms = event.worst_ms = 99999; event.phase = s.phase;
    event.frames = 9999; event.stall = event.open = true;
    event.build_ms = event.upload_ms = 99999;
    event.verdict = "network";
    s.timeline.assign(timeline_events, event);

    s.drop_count = 9999;
    Drop drop;
    drop.start_s = drop.capture_start_s = 100; drop.end_s = drop.capture_end_s = late; drop.phase = s.phase; drop.map = map;
    drop.baseline_fps = drop.mean_fps = drop.min_fps = 119.9;
    drop.frames = drop.capture_frames = 99999; drop.lost_frames = 99999;
    drop.skipped_windows = 999;
    drop.p50_ms = drop.p95_ms = drop.p99_ms = drop.max_ms = ms;
    drop.stall = drop.network = drop.audio = drop.open = true;
    drop.network_gap_ms = 99999;
    counters(drop.audio_delta, 99999);
    drop.host = host;
    s.drops.assign(s.drop_config.keep, drop);

    s.audio_seen = true;
    s.audio_backend = "coreaudio";
    counters(s.audio, 99999999);
    s.audio_clock_frames = 48000ull * 28800; s.audio_clock_seconds = late;

    Minute m;
    m.frames = m.guest_flips = m.presents = 3599;
    m.seconds = 59.9;
    m.p50_ms = m.p95_ms = m.p99_ms = m.max_ms = ms;
    m.over_50ms = m.over_100ms = m.slow_with_builds = 999;
    m.net.any = true;
    m.net.in = m.net.out = {9999, 9999999};
    m.net.longest_gap_ms = m.net.side_gap_ms = 59999;
    m.net.gap_events = m.net.errors = m.net.send_blocked = 999;
    m.net.rtt_ms = 1234.5;
    m.builds = builds(9999, ns, bytes);
    m.host = host;
    m.phase_s = {0, 30.4, 0, 29.6};
    m.map = map;
    m.threads.seen = m.walker.seen = m.audio_seen = true;
    m.threads.walker = m.threads.main = 99.9; m.threads.ppu = m.threads.rest = 1234.5;
    m.threads.top.assign(minute_top_threads, {int(thread_names_kept - 1), 99.9});
    m.walker.pct.fill(99.9);
    m.walker.marks = 9999999;
    counters(m.audio, 99999);
    for (uint64_t i = 0; i < recent_minutes; ++i) {
        m.index = 480 - recent_minutes + i;
        s.minutes.push_back(m);
    }
    return s;
}
