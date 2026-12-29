// The session performance monitor (src/mag_session_monitor.h).
#include "mag_session_monitor.h"

#include <algorithm>
#include <cctype>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <filesystem>
#include <thread>

#if defined(__has_include)
#if __has_include("ps3emu/audio_host_stats.h")
#include "ps3emu/audio_host_stats.h"
#define MAG_SESSION_AUDIO_HOST_STATS 1
#endif
#if __has_include("ps3emu/net_host_observer.h")
#include "ps3emu/net_host_observer.h"
#define MAG_SESSION_NET_OBSERVER 1
#endif
#if __has_include("ps3emu/rsx_build_stats.h")
#include "ps3emu/rsx_build_stats.h"
#define MAG_SESSION_RSX_BUILD_STATS 1
#endif
#if __has_include("ps3emu/fs_host_observer.h")
#include "ps3emu/fs_host_observer.h"
#define MAG_SESSION_FS_OBSERVER 1
#endif
#endif

namespace mag::session {

namespace {
// A gap on an endpoint of the game's data flow (net::game_flow_share); a gap without a known
// endpoint counts as one.
bool game_gap(const net::Gap &g, const net::Snapshot &n) {
    return g.endpoint < 0 || size_t(g.endpoint) >= n.endpoints.size() || n.endpoints[size_t(g.endpoint)].game;
}
// A thread's state for the summary: letters, digits and '_', at most 40; "guest" for none.
std::string state_word(const std::string &state) {
    std::string out;
    for (char c : state.substr(0, 40)) out += std::isalnum((unsigned char)c) || c == '_' ? c : '_';
    return out.empty() ? std::string("guest") : out;
}
// Kept looks at slow frames: frames outside loading before loading ones, each group longest first.
bool state_before(const FrameStates &a, const FrameStates &b) { return a.loading != b.loading ? !a.loading : a.ms > b.ms; }
}  // namespace

size_t bucket_of(uint64_t us) {
    if (us < 50000) return size_t(us / 500);
    if (us < 100000) return 100 + size_t((us - 50000) / 2000);
    if (us < 500000) return 125 + size_t((us - 100000) / 10000);
    if (us < 2000000) return 165 + size_t((us - 500000) / 100000);
    return bucket_count - 1;
}

uint64_t bucket_low_us(size_t b) {
    if (b < 100) return b * 500;
    if (b < 125) return 50000 + (b - 100) * 2000;
    if (b < 165) return 100000 + (b - 125) * 10000;
    if (b < 180) return 500000 + (b - 165) * 100000;
    return 2000000;
}

uint64_t bucket_high_us(size_t b) { return b + 1 < bucket_count ? bucket_low_us(b + 1) : bucket_low_us(b); }

double percentile_ms(const Histogram &h, double percent) {
    uint64_t total = 0;
    for (auto c : h) total += c;
    if (!total) return 0;
    const double target = std::clamp(percent, 0.0, 100.0) / 100.0 * double(total);
    double below = 0;
    for (size_t b = 0; b < bucket_count; ++b) {
        if (!h[b]) continue;
        if (below + double(h[b]) >= target) {
            const double fraction = (target - below) / double(h[b]);
            const double low = double(bucket_low_us(b)), high = double(bucket_high_us(b));
            return (low + std::clamp(fraction, 0.0, 1.0) * (high - low)) / 1000.0;
        }
        below += double(h[b]);
    }
    return double(bucket_low_us(bucket_count - 1)) / 1000.0;
}

const char *phase_name(int phase) {
    static const char *names[MAG_SESSION_PHASE_COUNT] = {"starting", "frontend", "menu", "match"};
    return phase >= 0 && phase < MAG_SESSION_PHASE_COUNT ? names[phase] : "unknown";
}

const char *audio_counter_name(int counter) {
    static const char *names[MAG_SESSION_AUDIO_COUNTER_COUNT] = {
        "periods", "underruns", "starved_frames", "late_periods", "dropped_periods", "device_errors"};
    return counter >= 0 && counter < MAG_SESSION_AUDIO_COUNTER_COUNT ? names[counter] : "unknown";
}

/* A minute whose audio counters show any trouble (everything but the delivered periods). */
static bool minute_audio_trouble(const Minute &m) {
    if (!m.audio_seen) return false;
    for (int c = MAG_SESSION_AUDIO_UNDERRUNS; c < MAG_SESSION_AUDIO_COUNTER_COUNT; ++c)
        if (m.audio[c]) return true;
    return false;
}

Builds Builds::since(const Builds &e) const {
    Builds d;
    d.programs = programs - e.programs; d.program_ns = program_ns - e.program_ns;
    d.translations = translations - e.translations; d.translation_ns = translation_ns - e.translation_ns;
    d.pipelines = pipelines - e.pipelines; d.pipeline_ns = pipeline_ns - e.pipeline_ns;
    d.cache_saves = cache_saves - e.cache_saves; d.cache_save_ns = cache_save_ns - e.cache_save_ns;
    d.uploads = uploads - e.uploads; d.upload_ns = upload_ns - e.upload_ns;
    d.upload_bytes = upload_bytes - e.upload_bytes; d.slow_uploads = slow_uploads - e.slow_uploads;
    d.shader_memory_hits = shader_memory_hits - e.shader_memory_hits;
    d.shader_disk_hits = shader_disk_hits - e.shader_disk_hits;
    d.uploads_new = uploads_new - e.uploads_new; d.new_bytes = new_bytes - e.new_bytes;
    d.uploads_changed = uploads_changed - e.uploads_changed; d.changed_bytes = changed_bytes - e.changed_bytes;
    d.in_place = in_place - e.in_place; d.evictions = evictions - e.evictions;
    for (size_t i = 0; i < size_n.size(); ++i) { d.size_n[i] = size_n[i] - e.size_n[i]; d.size_bytes[i] = size_bytes[i] - e.size_bytes[i]; }
    d.upload_wait_ns = upload_wait_ns - e.upload_wait_ns;
    d.slot_waits = slot_waits - e.slot_waits; d.slot_wait_ns = slot_wait_ns - e.slot_wait_ns;
    return d;
}

bool Monitor::presented(uint64_t guest_flips) {
    // One producer, as in frame().
    presents_.store(presents_.load(std::memory_order_relaxed) + 1, std::memory_order_relaxed);
    if (guest_flips <= guest_flips_.load(std::memory_order_relaxed)) return false;
    guest_flips_.store(guest_flips, std::memory_order_relaxed);
    return true;
}

void Monitor::frame(uint64_t now_ns, const Builds *builds) {
    // One producer (the frame clock thread): plain relaxed loads and stores, no read-modify-write
    // on the previous time or the maxima. Readers only ever see slightly stale counters.
    // What the renderer built since the previous present: the work this frame waited for.
    Builds during;
    if (builds) {
        if (builds_seen_) during = builds->since(previous_builds_);
        previous_builds_ = *builds;
        builds_seen_ = true;
    }
    const uint64_t previous = last_ns_.load(std::memory_order_relaxed);
    last_ns_.store(now_ns, std::memory_order_relaxed);
    if (!previous || now_ns <= previous) {
        if (!previous && phase_.load(std::memory_order_relaxed) == MAG_SESSION_PHASE_STARTING)
            set_phase(default_phase_.load(std::memory_order_relaxed), now_ns);
        return;
    }
    const uint64_t us = (now_ns - previous) / 1000;
    buckets_[bucket_of(us)].fetch_add(1, std::memory_order_relaxed);
    frames_.fetch_add(1, std::memory_order_relaxed);
    frame_us_.fetch_add(us, std::memory_order_relaxed);
    if (us > max_us_.load(std::memory_order_relaxed)) max_us_.store(us, std::memory_order_relaxed);
    if (us > minute_max_us_.load(std::memory_order_relaxed)) minute_max_us_.store(us, std::memory_order_relaxed);
    if (us < slow_thresholds_us[0]) return;
    for (size_t i = 0; i < 4 && us >= slow_thresholds_us[i]; ++i) slow_[i].fetch_add(1, std::memory_order_relaxed);
    if (us < hitch_threshold_us) return;
    // A hitch: rare, so a lock and a small sorted list are fine here.
    Hitch hitch{double(now_ns - start_ns_) / 1e9, double(us) / 1000.0, phase_.load(std::memory_order_relaxed), during};
    std::lock_guard<std::mutex> lock(rare_);
    // Loading: the boot, or outside a match a loading screen's long frame with the slow frames
    // just before it and after it.
    const bool off_match = hitch.phase != MAG_SESSION_PHASE_MATCH;
    auto count_loading = [&](uint64_t frame_us) {
        for (size_t i = 0; i < 4 && frame_us >= slow_thresholds_us[i]; ++i) ++loading_slow_[i];
        loading_seconds_ += double(frame_us) / 1e6;
    };
    if (off_match && us >= load_frame_us) {
        const uint64_t begin = now_ns - us * 1000, lead = begin > load_lead_us * 1000 ? begin - load_lead_us * 1000 : 0;
        // The load's slow frames that came just before its long frame were loading too.
        for (size_t i = 0; i < lead_count_; ++i) {
            const LeadFrame &f = lead_[i];
            if (f.end_ns < lead) continue;
            count_loading(f.us);
            for (Hitch &h : hitches_)
                if (h.at_s == f.at_s) h.loading = true;
            for (FrameStates &st : states_)
                if (st.at_s == f.at_s) st.loading = true;
        }
        std::sort(states_.begin(), states_.end(), state_before);
        lead_count_ = lead_next_ = 0;
        extend_loading(lead, now_ns + load_join_us * 1000);
    }
    hitch.loading = now_ns - start_ns_ < boot_seconds * 1000000000ull || (off_match && now_ns <= loading_until_ns_);
    hitch.map = map_;
    if (hitch.loading) {
        count_loading(us);
    } else if (off_match) {
        lead_[lead_next_] = LeadFrame{now_ns, us, hitch.at_s};
        lead_next_ = (lead_next_ + 1) % load_lead_frames;
        lead_count_ = std::min(lead_count_ + 1, load_lead_frames);
    }
    if (us >= state_frame_us) keep_look(hitch, previous);
    for (size_t i = 0; i < 3 && us >= slow_build_thresholds_us[i]; ++i) {
        SlowBuilds &b = slow_builds_[i];
        ++b.frames;
        b.frame_ms += hitch.ms;
        if (during.built()) { ++b.with_builds; b.build_ms += during.build_ms(); }
        if (during.uploads) { ++b.with_uploads; b.upload_ms += during.upload_ms(); }
        b.uploads_new += during.uploads_new;
        b.uploads_changed += during.uploads_changed;
        b.upload_wait_ms += during.upload_wait_ms();
        b.slot_wait_ms += during.slot_wait_ms();
    }
    if (builds && us >= build_log_us && (during.built() || during.uploads))
        std::fprintf(stderr, "[mag session] slow frame %.0f ms: built %.0f ms (%llu programs, %llu shaders, %llu pipelines, "
                     "%llu cache writes), uploaded %.0f ms (%llu textures, %.1f MB)\n",
                     hitch.ms, during.build_ms(), (unsigned long long)during.programs, (unsigned long long)during.translations,
                     (unsigned long long)during.pipelines, (unsigned long long)during.cache_saves, during.upload_ms(),
                     (unsigned long long)during.uploads, double(during.upload_bytes) / 1048576.0);
    if (us >= frame_dip_us) {
        // A slow frame: it starts a frame-rate dip, or extends the latest one.
        const double end = hitch.at_s, start = end - double(us) / 1e6;
        if (!dips_.empty() && start - dips_.back().end_s <= double(frame_dip_join_us) / 1e6) {
            FrameDip &dip = dips_.back();
            dip.end_s = end;
            ++dip.frames;
            dip.worst_ms = std::max(dip.worst_ms, hitch.ms);
            dip.build_ms += during.build_ms();
            dip.upload_ms += during.upload_ms();
        } else {
            dips_.push_back(FrameDip{start, end, 1, hitch.ms, hitch.phase, false, during.build_ms(), during.upload_ms()});
            if (dips_.size() > frame_dips_kept) dips_.erase(dips_.begin());
        }
    }
    if (hitches_.size() < worst_hitches) hitches_.push_back(hitch);
    else if (hitches_.back().ms < hitch.ms) hitches_.back() = hitch;
    else return;
    std::stable_sort(hitches_.begin(), hitches_.end(), [](const Hitch &a, const Hitch &b) { return a.ms > b.ms; });
}

void Monitor::build_info(const BuildInfo &info) {
    std::lock_guard<std::mutex> lock(rare_);
    build_info_ = info;
}

HostShare Monitor::host_share(const HostTotals &from, const HostTotals &to) const {
    HostShare h;
    if (!host_seen_ || to.ns <= from.ns || to.total_ns <= from.total_ns) return h;
    h.seen = true;
    h.cpu_pct = 100.0 * double(to.busy_ns - from.busy_ns) / double(to.total_ns - from.total_ns);
    // MAG's share against wall time on every CPU, so it does not depend on the system's tick.
    if (host_cpus_ && to.process_ns >= from.process_ns)
        h.mag_pct = std::min(100.0, 100.0 * double(to.process_ns - from.process_ns) / (double(to.ns - from.ns) * double(host_cpus_)));
    h.runnable_known = host_runnable_ && to.runnable_count > from.runnable_count;
    if (h.runnable_known) h.runnable = double(to.runnable_sum - from.runnable_sum) / double(to.runnable_count - from.runnable_count);
    return h;
}

void Monitor::host_cpu(const machine::Sample &sample, uint64_t now_ns) {
    if (!sample.ok) return;
    std::lock_guard<std::mutex> lock(rare_);
    HostTotals next = host_;
    next.ns = now_ns;
    next.busy_ns = sample.busy_ns;
    next.total_ns = sample.total_ns;
    next.process_ns = sample.process_ns;
    if (sample.runnable >= 0) { next.runnable_sum += uint64_t(sample.runnable); ++next.runnable_count; }
    host_cpus_ = sample.cpus;
    host_runnable_ = host_runnable_ || sample.runnable >= 0;
    if (host_seen_) {
        // This second's share for everything but MAG: the minute keeps its busiest.
        const HostShare second = host_share(host_, next);
        if (second.seen) minute_other_max_pct_ = std::max(minute_other_max_pct_, second.other_pct());
    } else {
        host_seen_ = true;
        minute_host_base_ = next;  // the first minute's share starts here
    }
    host_ = next;
}

void Monitor::set_default_phase(int phase) { default_phase_.store(phase, std::memory_order_relaxed); }

// ---- Threads and the RSX walker ----

std::string thread_name(const char *name) {
    std::string out;
    for (const char *c = name; c && *c && out.size() < thread_name_max; ++c)
        out += std::isalnum((unsigned char)*c) || *c == '_' || *c == '-' || *c == '.' ? *c : '_';
    return out.empty() ? std::string("unnamed") : out;
}

const char *walker_state_name(int state) {
    static const char *names[MAG_WALKER_STATE_COUNT] = {"other", "idle", "fifo", "present", "pump"};
    return state >= 0 && state < MAG_WALKER_STATE_COUNT ? names[state] : "unknown";
}

void Monitor::walker(int state, uint64_t now_ns) {
    if (state < 0 || state >= MAG_WALKER_STATE_COUNT) return;
    // One writer (the walker thread): no read-modify-write instructions on its path.
    const uint64_t last = walker_last_ns_.load(std::memory_order_relaxed);
    if (walker_marks_.load(std::memory_order_relaxed) && now_ns > last) {
        std::atomic<uint64_t> &was = walker_ns_[size_t(walker_state_.load(std::memory_order_relaxed))];
        was.store(was.load(std::memory_order_relaxed) + (now_ns - last), std::memory_order_relaxed);
    }
    walker_last_ns_.store(now_ns, std::memory_order_relaxed);
    walker_state_.store(state, std::memory_order_relaxed);
    walker_marks_.store(walker_marks_.load(std::memory_order_relaxed) + 1, std::memory_order_relaxed);
}

bool Monitor::look_due(uint64_t now_ns) const {
    const uint64_t last = last_ns_.load(std::memory_order_relaxed);
    return last && now_ns > last && now_ns - last >= state_look_us * 1000 && looked_frame_ns_.load(std::memory_order_relaxed) != last;
}

void Monitor::look(const std::vector<GuestThread> &guests, uint64_t now_ns) {
    const uint64_t last = last_ns_.load(std::memory_order_relaxed);
    if (!last || now_ns <= last) return;
    std::vector<const GuestThread *> order;
    for (const GuestThread &g : guests)
        if (g.tid >= 1 && g.tid <= guest_thread_ids) order.push_back(&g);
    std::stable_sort(order.begin(), order.end(), [](const GuestThread *a, const GuestThread *b) { return a->tid < b->tid; });
    std::lock_guard<std::mutex> lock(rare_);
    FrameStates f;
    f.look_ms = double(now_ns - last) / 1e6;
    f.walker = walker_marks_.load(std::memory_order_relaxed) ? walker_state_.load(std::memory_order_relaxed) : -1;
    f.ppu_total = order.size();
    for (size_t i = 0; i < order.size() && f.ppu.size() < state_threads; ++i)
        f.ppu.push_back(ThreadState{thread_name_index(thread_name(order[i]->name.c_str())), state_word(order[i]->state)});
    look_ = std::move(f);
    looked_frame_ns_.store(last, std::memory_order_relaxed);
}

// A frame of state_frame_us or more keeps the watcher's look at it, if there was one (under rare_,
// from frame()).
void Monitor::keep_look(const Hitch &hitch, uint64_t frame_start_ns) {
    ++state_frames_;
    if (looked_frame_ns_.load(std::memory_order_relaxed) != frame_start_ns) return;
    ++state_looked_;
    FrameStates f = look_;
    f.at_s = hitch.at_s;
    f.ms = hitch.ms;
    f.phase = hitch.phase;
    f.map = hitch.map;
    f.loading = hitch.loading;
    states_.insert(std::upper_bound(states_.begin(), states_.end(), f, state_before), std::move(f));
    if (states_.size() > states_kept) states_.pop_back();
}

void Monitor::set_states_watched() {
    std::lock_guard<std::mutex> lock(rare_);
    states_watched_ = true;
}

void Monitor::set_display(double refresh_hz, int vsync, int present_thread) {
    std::lock_guard<std::mutex> lock(rare_);
    display_seen_ = true;
    refresh_hz_ = std::isfinite(refresh_hz) && refresh_hz > 0 && refresh_hz < 1000 ? refresh_hz : 0;
    vsync_ = vsync < 0 ? -1 : vsync ? 1 : 0;
    present_thread_ = present_thread < 0 ? -1 : present_thread ? 1 : 0;
}

int Monitor::thread_name_index(const std::string &name) {
    for (size_t i = 0; i < thread_names_.size(); ++i)
        if (thread_names_[i] == name) return int(i);
    if (thread_names_.size() >= thread_names_kept) return -1;
    thread_names_.push_back(name);
    return int(thread_names_.size() - 1);
}

void Monitor::threads(const ThreadSample &sample, uint64_t now_ns) {
    std::lock_guard<std::mutex> lock(rare_);
    ThreadTotals next;
    next.ns = now_ns;
    next.walker_known = sample.walker_known;
    next.main_known = sample.main_known;
    next.walker_ns = sample.walker_ns;
    next.main_ns = sample.main_ns;
    const bool first = !threads_seen_;
    if (first) {
        threads_seen_ = true;
        minute_threads_base_ = next;  // the first minute's share starts here
    } else if (next.walker_known != minute_threads_base_.walker_known || next.main_known != minute_threads_base_.main_known) {
        // A thread registered mid-minute: its share starts at this reading.
        if (next.walker_known && !minute_threads_base_.walker_known) { minute_threads_base_.walker_known = true; minute_threads_base_.walker_ns = next.walker_ns; }
        if (next.main_known && !minute_threads_base_.main_known) { minute_threads_base_.main_known = true; minute_threads_base_.main_ns = next.main_ns; }
    }
    threads_ = next;
    // Guest PPU threads, by id. A thread first seen after the first reading started since the
    // previous one, so all its time counts; at the first reading, only what follows does. A slot
    // whose thread changed (another name, or its time went back) holds a new thread.
    std::array<bool, guest_thread_ids + 1> seen{};
    for (const GuestThread &g : sample.guests) {
        if (g.tid < 1 || g.tid > guest_thread_ids) continue;
        GuestSlot &slot = guests_[g.tid];
        seen[g.tid] = true;
        const int name = thread_name_index(thread_name(g.name.c_str()));
        if (!g.cpu_known) { slot.live = false; slot.name = name; continue; }
        if (g.tid != 1) guest_cpu_ = true;
        if (slot.live && slot.name == name && g.cpu_ns >= slot.last_ns) slot.minute_ns += g.cpu_ns - slot.last_ns;
        else if (!first) slot.minute_ns += g.cpu_ns;
        slot.live = true;
        slot.name = name;
        slot.last_ns = g.cpu_ns;
    }
    for (size_t tid = 1; tid <= guest_thread_ids; ++tid)
        if (!seen[tid]) guests_[tid].live = false;  // gone: a thread reusing the id starts afresh
}

std::string map_from_path(const char *path) {
    if (!path) return {};
    const char *at = std::strstr(path, "/levels/");
    if (!at) return {};
    const char *name = at + 8, *end = std::strstr(name, ".psarc");
    if (!end || end == name || end[6] != '\0') return {};
    std::string out;
    for (const char *c = name; c < end && out.size() < map_name_max; ++c) {
        if (*c == '/') return {};  // a folder under levels, not a map's archive
        out += std::isalnum((unsigned char)*c) || *c == '_' || *c == '-' ? *c : '_';
    }
    return out;
}

void Monitor::set_files_seen() {
    std::lock_guard<std::mutex> lock(rare_);
    files_seen_ = true;
}

void Monitor::file_opened(const char *path, uint64_t now_ns) {
    if (!path || !std::strstr(path, "/levels/")) return;  // the common case: not a map
    const std::string name = map_from_path(path);
    if (name.empty()) return;
    std::lock_guard<std::mutex> lock(rare_);
    files_seen_ = true;
    int index = -1;
    for (size_t i = 0; i < maps_.size(); ++i)
        if (maps_[i] == name) index = int(i);
    if (index < 0 && maps_.size() < maps_kept) {
        maps_.push_back(name);
        index = int(maps_.size() - 1);
    }
    // A new load: another map, or the same one again after a while (the next match on it).
    if (index != map_ || !map_opened_ns_ || now_ns - map_opened_ns_ > map_reload_us * 1000) {
        Snapshot::MapLoad load;
        load.at_s = seconds(now_ns);
        load.map = index;
        map_loads_.push_back(load);
        ++loads_total_;
        if (map_loads_.size() > map_loads_kept) map_loads_.erase(map_loads_.begin());
        // Outside a match, it lasts until the local player is on foot (set_phase).
        load_open_ = phase_.load(std::memory_order_relaxed) != MAG_SESSION_PHASE_MATCH;
        load_builds_base_ = build_info_.totals;
        load_builds_known_ = build_info_.available;
    }
    map_ = index;
    map_opened_ns_ = now_ns;
    map_archive_.clear();
    for (const char *c = path; *c && map_archive_.size() < archive_path_max; ++c)
        map_archive_ += *c > ' ' && *c < 0x7f && *c != '"' && *c != '\\' ? *c : '_';
    // Outside a match, reading a map's archive is a map load: loading.
    if (phase_.load(std::memory_order_relaxed) != MAG_SESSION_PHASE_MATCH) extend_loading(now_ns, now_ns + load_join_us * 1000);
}

MatchView Monitor::match_view(uint64_t now_ns) {
    std::lock_guard<std::mutex> lock(rare_);
    MatchView v;
    v.on_foot = phase_.load(std::memory_order_relaxed) == MAG_SESSION_PHASE_MATCH;
    v.match = matches_ended_;
    if (map_ >= 0) v.map = maps_[size_t(map_)];
    v.archive = map_archive_;
    v.level_loads = loads_total_;
    if (!map_loads_.empty()) v.level_open_s = std::max(0.0, seconds(now_ns) - map_loads_.back().at_s);
    if (on_foot_ns_ && now_ns >= on_foot_ns_) v.on_foot_s = double(now_ns - on_foot_ns_) / 1e9;
    return v;
}

void Monitor::level_problem(LevelProblem problem, uint64_t now_ns) {
    std::lock_guard<std::mutex> lock(rare_);
    problem.at_s = seconds(now_ns);
    level_problems_.push_back(std::move(problem));
    if (level_problems_.size() > level_problems_kept) level_problems_.erase(level_problems_.begin());
}

void Monitor::level_ready_late(uint64_t now_ns) {
    std::lock_guard<std::mutex> lock(rare_);
    if (!level_problems_.empty()) level_problems_.back().ready_s = seconds(now_ns);
}

std::array<double, MAG_SESSION_PHASE_COUNT> Monitor::phase_seconds_at(uint64_t now_ns) const {
    std::array<double, MAG_SESSION_PHASE_COUNT> out = phase_seconds_;
    const uint64_t since = phase_since_ns_ ? phase_since_ns_ : start_ns_;
    if (now_ns > since) out[size_t(phase_.load(std::memory_order_relaxed))] += double(now_ns - since) / 1e9;
    return out;
}

int Minute::phase() const {
    int best = 0;
    for (int p = 1; p < MAG_SESSION_PHASE_COUNT; ++p)
        if (phase_s[size_t(p)] > phase_s[size_t(best)]) best = p;
    return best;
}

void Monitor::extend_loading(uint64_t from_ns, uint64_t until_ns) {
    if (!loading_until_ns_ || from_ns > loading_until_ns_) loading_from_ns_ = from_ns;  // a new span
    else loading_from_ns_ = std::min(loading_from_ns_, from_ns);
    loading_until_ns_ = std::max(loading_until_ns_.load(std::memory_order_relaxed), until_ns);
}

void Monitor::match_ended(uint64_t now_ns) {
    {
        std::lock_guard<std::mutex> lock(rare_);
        extend_loading(now_ns, now_ns + load_join_us * 1000);
        ++matches_ended_;
        on_foot_ns_ = 0;
        match_ends_.push_back(seconds(now_ns));
        if (match_ends_.size() > match_ends_kept) match_ends_.erase(match_ends_.begin());
    }
    set_phase(MAG_SESSION_PHASE_MENU, now_ns);
}

void Monitor::set_phase(int phase, uint64_t now_ns) {
    if (phase < 0 || phase >= MAG_SESSION_PHASE_COUNT || phase_.load(std::memory_order_relaxed) == phase) return;
    std::lock_guard<std::mutex> lock(rare_);
    const int previous = phase_.load(std::memory_order_relaxed);
    const uint64_t since = phase_since_ns_ ? phase_since_ns_ : start_ns_;
    if (now_ns > since) phase_seconds_[size_t(previous)] += double(now_ns - since) / 1e9;
    phase_since_ns_ = now_ns;
    ++phase_changes_;
    phase_.store(phase, std::memory_order_relaxed);
    if (phase == MAG_SESSION_PHASE_MATCH && !on_foot_ns_) on_foot_ns_ = now_ns;
    // The local player is on foot: the map load that was waiting for it ends here.
    if (phase == MAG_SESSION_PHASE_MATCH && load_open_ && !map_loads_.empty()) {
        Snapshot::MapLoad &load = map_loads_.back();
        load.s = std::max(0.0, seconds(now_ns) - load.at_s);
        if (build_info_.available && load_builds_known_) load.builds = build_info_.totals.since(load_builds_base_);
        load_open_ = false;
    }
}

void Monitor::audio(const uint64_t (&counters)[MAG_SESSION_AUDIO_COUNTER_COUNT], uint64_t clock_frames,
                    double clock_seconds, uint32_t rate, const std::string &backend) {
    std::lock_guard<std::mutex> lock(rare_);
    audio_seen_ = true;
    std::copy(std::begin(counters), std::end(counters), std::begin(audio_));
    audio_clock_frames_ = clock_frames;
    audio_clock_seconds_ = clock_seconds;
    audio_rate_ = rate ? rate : 48000;
    audio_backend_ = backend;
}

// ---- Sustained frame-rate drops (the header's DropConfig says how) ----

DropConfig drop_config(const char *(*get)(const char *)) {
    DropConfig c;
    auto value = [&](const char *name, double low, double high, double &target) {
        const char *text = get ? get(name) : nullptr;
        if (!text || !*text) return;
        char *end = nullptr;
        const double v = std::strtod(text, &end);
        if (end && *end == '\0' && std::isfinite(v) && v >= low && v <= high) target = v;
    };
    if (const char *on = get ? get("MAG_FPS_DROPS") : nullptr; on && (!std::strcmp(on, "0") || !std::strcmp(on, "off"))) c.enabled = false;
    value("MAG_FPS_DROP_RATIO", 0.1, 0.95, c.ratio);
    value("MAG_FPS_DROP_FLOOR", 1, 1000, c.floor_fps);
    value("MAG_FPS_DROP_SECONDS", 1, 600, c.min_seconds);
    value("MAG_FPS_DROP_RECOVER", 0.1, 1.0, c.recover_ratio);
    value("MAG_FPS_DROP_RECOVER_SECONDS", 1, 600, c.recover_seconds);
    value("MAG_FPS_DROP_COOLDOWN", 0, 30, c.cooldown_seconds);
    value("MAG_FPS_DROP_BASELINE", 30, double(drop_baseline_windows_max), c.baseline_seconds);
    double keep = double(c.keep);
    value("MAG_FPS_DROP_KEEP", 1, double(drop_keep_max), keep);
    c.keep = size_t(keep);
    // "pre,post" in seconds, or one number for both.
    if (const char *text = get ? get("MAG_FPS_DROP_CAPTURE") : nullptr; text && *text) {
        char *end = nullptr;
        const double pre = std::strtod(text, &end);
        double post = pre;
        bool ok = end != text;
        if (ok && *end == ',') {
            const char *rest = end + 1;
            post = std::strtod(rest, &end);
            ok = end != rest;
        }
        ok = ok && *end == '\0' && std::isfinite(pre) && std::isfinite(post) && pre >= 0 && pre <= 30 && post >= 0 && post <= 30;
        if (ok) { c.pre_roll_seconds = pre; c.post_roll_seconds = post; }
    }
    // Recovery must sit above the drop threshold, or every window would end a drop.
    if (c.recover_ratio <= c.ratio) c.recover_ratio = std::min(1.0, c.ratio + 0.2);
    return c;
}

void Monitor::set_drop_config(const DropConfig &config) {
    std::lock_guard<std::mutex> lock(rare_);
    drop_cfg_ = config;
    drop_cfg_.keep = std::clamp<size_t>(config.keep, 1, drop_keep_max);
    baseline_windows_ = std::clamp<size_t>(size_t(std::lround(config.baseline_seconds)), 1, drop_baseline_windows_max);
    warmup_windows_ = std::clamp<size_t>(size_t(std::lround(config.warmup_seconds)), 1, baseline_windows_);
}

const Monitor::Window &Monitor::ring_before(uint64_t ns, const Histogram *&hist) const {
    // Newest first: the newest start at or before ns, else the oldest kept.
    size_t best = (ring_next_ + drop_ring_windows - ring_count_) % drop_ring_windows;
    for (size_t i = 1; i <= ring_count_; ++i) {
        const size_t at = (ring_next_ + drop_ring_windows - i) % drop_ring_windows;
        if (ring_[at].ns <= ns) { best = at; break; }
    }
    hist = &ring_hist_[best];
    return ring_[best];
}

bool Monitor::ring_after(uint64_t ns, Window &out, const Histogram *&hist) const {
    // Oldest first: the oldest start at or after ns.
    for (size_t i = ring_count_; i >= 1; --i) {
        const size_t at = (ring_next_ + drop_ring_windows - i) % drop_ring_windows;
        if (ring_[at].ns >= ns) { out = ring_[at]; hist = &ring_hist_[at]; return true; }
    }
    return false;
}

double Monitor::baseline(int phase) const {
    const Baseline &b = baselines_[size_t(phase)];
    if (b.count < warmup_windows_) return 0;
    std::array<float, drop_baseline_windows_max> sorted{};
    std::copy(b.fps.begin(), b.fps.begin() + std::ptrdiff_t(b.count), sorted.begin());
    auto middle = sorted.begin() + std::ptrdiff_t(b.count / 2);
    std::nth_element(sorted.begin(), middle, sorted.begin() + std::ptrdiff_t(b.count));
    return double(*middle);
}

void Monitor::current_window(Window &w, uint64_t now_ns) const {
    w.ns = now_ns;
    w.frames = frames_.load(std::memory_order_relaxed);
    std::copy(std::begin(audio_), std::end(audio_), std::begin(w.audio));
    w.host = host_;
}

Drop Monitor::build_drop(uint64_t end_ns, const Span &span, const Window &capture_end, const Histogram &capture_hist, bool open,
                         const net::Snapshot *network) const {
    Drop d = drop_;
    auto seconds = [&](uint64_t ns) { return ns > start_ns_ ? double(ns - start_ns_) / 1e9 : 0.0; };
    d.end_s = seconds(end_ns);
    d.frames = span.frames;
    d.mean_fps = span.seconds > 0 ? double(span.frames) / span.seconds : 0;
    d.min_fps = span.min_fps;
    d.lost_frames = std::max(0.0, (d.baseline_fps - d.mean_fps) * span.seconds);
    d.skipped_windows = span.skipped;
    d.capture_start_s = seconds(drop_base_.ns);
    d.capture_end_s = seconds(capture_end.ns);
    Histogram delta{};
    for (size_t b = 0; b < bucket_count; ++b) delta[b] = capture_hist[b] - drop_base_hist_[b];
    d.capture_frames = capture_end.frames - drop_base_.frames;
    d.p50_ms = percentile_ms(delta, 50);
    d.p95_ms = percentile_ms(delta, 95);
    d.p99_ms = percentile_ms(delta, 99);
    d.max_ms = percentile_ms(delta, 100);
    d.stall = d.phase == MAG_SESSION_PHASE_MATCH && d.max_ms >= stall_frame_ms;
    d.audio = audio_seen_;
    for (int c = 0; c < MAG_SESSION_AUDIO_COUNTER_COUNT; ++c)
        d.audio_delta[c] = capture_end.audio[c] >= drop_base_.audio[c] ? capture_end.audio[c] - drop_base_.audio[c] : 0;
    d.host = host_share(drop_base_.host, capture_end.host);
    d.open = open;
    if (network && network->available) {
        d.network = true;
        std::vector<std::pair<double, double>> gaps;
        for (const net::Gap &g : network->gaps)
            if (game_gap(g, *network)) gaps.emplace_back(g.at_s, g.at_s + g.ms / 1000.0);
        const double length = d.end_s - d.start_s;
        // How much of the drop network gaps cover (overlaps counted once).
        std::sort(gaps.begin(), gaps.end());
        double covered = 0, reach = d.start_s;
        for (auto [a, b] : gaps) {
            a = std::max(a, reach);
            b = std::min(b, d.end_s);
            if (b > a) { covered += b - a; reach = b; }
        }
        d.network_gap_ms = covered * 1000.0;
        d.verdict = length > 0 && covered >= both_cover_share * length ? "both" : "frames";
    }
    return d;
}

std::string drop_line(const Drop &d) {
    char text[512];
    int n = std::snprintf(text, sizeof text,
                          "[mag session] fps drop in %s at %.1f s: %.0f fps for %.1f s (%.0f%% of a %.0f fps baseline, lowest %.0f); "
                          "capture %.1f-%.1f s p99 %.0f ms, longest %.0f ms",
                          phase_name(d.phase), d.start_s, d.mean_fps, d.end_s - d.start_s,
                          d.baseline_fps > 0 ? 100.0 * d.mean_fps / d.baseline_fps : 0.0, d.baseline_fps, d.min_fps, d.capture_start_s,
                          d.capture_end_s, d.p99_ms, d.max_ms);
    std::string line(text, size_t(std::max(0, std::min(n, int(sizeof text) - 1))));
    if (d.skipped_windows) line += "; " + std::to_string(d.skipped_windows) + " stalled s skipped";
    if (d.network) {
        std::snprintf(text, sizeof text, "; network gaps %.0f ms (%s)", d.network_gap_ms, d.verdict);
        line += text;
    }
    if (d.audio)
        line += "; audio underruns +" + std::to_string(d.audio_delta[MAG_SESSION_AUDIO_UNDERRUNS]) + ", starved frames +" +
                std::to_string(d.audio_delta[MAG_SESSION_AUDIO_STARVED_FRAMES]);
    if (d.host.seen) {
        std::snprintf(text, sizeof text, "; host cpu %.0f%% (MAG %.0f%%)", d.host.cpu_pct, d.host.mag_pct);
        line += text;
    }
    return line;
}

// Ends the episode in progress: its capture ends at the window start at or after capture_end_ns,
// or at the current counters when none has come yet.
void Monitor::finish_drop(uint64_t capture_end_ns, const Window *current, const Histogram *current_hist) {
    Window end;
    const Histogram *hist = nullptr;
    if (!ring_after(capture_end_ns, end, hist)) {
        if (!current) return;
        end = *current;
        hist = current_hist;
    }
    const net::Snapshot network = network_.snapshot(end.ns);
    Drop d = build_drop(drop_end_ns_, dip_, end, *hist, false, &network);
    std::fprintf(stderr, "%s\n", drop_line(d).c_str());
    drops_.push_back(d);
    if (drops_.size() > drop_cfg_.keep) {
        // Keep the worst: drop the one that lost the fewest frames.
        auto least = std::min_element(drops_.begin(), drops_.end(), [](const Drop &a, const Drop &b) { return a.lost_frames < b.lost_frames; });
        drops_.erase(least);
    }
    drop_state_ = DropState::Normal;
    resuming_ = false;
    dip_ = recovering_ = cooldown_ = candidate_ = Span{};
}

void Monitor::discard_loading_drops(uint64_t now_ns) {
    if (!loading_until_ns_) return;
    // Finished episodes outside a match: the load's lead can reach back over one.
    const double from = seconds(loading_from_ns_), until = seconds(loading_until_ns_);
    for (auto it = drops_.begin(); it != drops_.end();) {
        if (it->phase == MAG_SESSION_PHASE_MATCH || it->start_s > until || it->end_s < from) { ++it; continue; }
        std::fprintf(stderr, "[mag session] fps drop in %s at %.1f s was loading; discarded\n", phase_name(it->phase), it->start_s);
        it = drops_.erase(it);
        if (drops_total_) --drops_total_;
    }
    auto discard = [&] {
        if (drops_total_) --drops_total_;
        drop_state_ = DropState::Normal;
        resuming_ = false;
        dip_ = recovering_ = cooldown_ = candidate_ = Span{};
    };
    const bool episode_off_match = drop_.phase != MAG_SESSION_PHASE_MATCH;
    const bool candidate_off_match = phase_.load(std::memory_order_relaxed) != MAG_SESSION_PHASE_MATCH;
    switch (drop_state_) {
    case DropState::Normal:
        break;
    case DropState::Candidate:
        if (resuming_ && episode_off_match && loading_overlaps(drop_start_ns_, drop_end_ns_)) {
            discard();
        } else if (candidate_off_match && loading_overlaps(candidate_ns_, now_ns)) {
            // The candidate was the load. One that would have continued an episode leaves it cooling down.
            if (resuming_) { cooldown_.merge(candidate_); drop_state_ = DropState::Cooldown; }
            else drop_state_ = DropState::Normal;
            resuming_ = false;
            candidate_ = Span{};
        }
        break;
    case DropState::Dip:
    case DropState::Recovering:
        if (episode_off_match && loading_overlaps(drop_start_ns_, now_ns)) discard();
        break;
    case DropState::Cooldown:
        if (episode_off_match && loading_overlaps(drop_start_ns_, drop_end_ns_)) discard();
        break;
    }
}

void Monitor::tick(uint64_t now_ns) {
    std::lock_guard<std::mutex> lock(rare_);
    if (!drop_cfg_.enabled) return;
    Window current;
    current_window(current, now_ns);
    Histogram cumulative{};
    for (size_t b = 0; b < bucket_count; ++b) cumulative[b] = buckets_[b].load(std::memory_order_relaxed);
    const bool first = !ticked_;
    const Window previous = first ? Window{} : ring_[(ring_next_ + drop_ring_windows - 1) % drop_ring_windows];
    if (!first && now_ns <= previous.ns) return;
    auto record = [&] {
        ring_[ring_next_] = current;
        ring_hist_[ring_next_] = cumulative;
        ring_next_ = (ring_next_ + 1) % drop_ring_windows;
        ring_count_ = std::min(ring_count_ + 1, drop_ring_windows);
        ticked_ = true;
        tick_phase_changes_ = phase_changes_;
    };
    if (first) return record();
    discard_loading_drops(now_ns);

    const double dt = double(now_ns - previous.ns) / 1e9;
    const uint64_t n = current.frames - previous.frames;
    const double fps = double(n) / dt;
    const int phase = phase_.load(std::memory_order_relaxed);
    const DropConfig &c = drop_cfg_;
    const uint64_t cooldown_ns = uint64_t(std::max(c.cooldown_seconds, c.post_roll_seconds) * 1e9);

    // A phase change ends whatever was going on, at the change; the window is not judged.
    if (phase_changes_ != tick_phase_changes_) {
        const uint64_t change = std::max(phase_since_ns_, previous.ns);
        if (drop_state_ == DropState::Dip || drop_state_ == DropState::Recovering) {
            drop_end_ns_ = drop_state_ == DropState::Recovering ? recovering_ns_ : change;
            finish_drop(now_ns, &current, &cumulative);
        } else if (drop_state_ == DropState::Cooldown || (drop_state_ == DropState::Candidate && resuming_)) {
            finish_drop(std::min(now_ns, drop_end_ns_ + uint64_t(c.post_roll_seconds * 1e9)), &current, &cumulative);
        }
        drop_state_ = DropState::Normal;
        resuming_ = false;
        return record();
    }

    // Skipped windows: no frame in it, a frame of stall_ms or more (loading or a stall), a frame
    // still late now, before the first frame, or just after a phase change.
    size_t top = bucket_count;
    for (size_t b = bucket_count; b-- > 0;)
        if (cumulative[b] != ring_hist_[(ring_next_ + drop_ring_windows - 1) % drop_ring_windows][b]) { top = b; break; }
    const uint64_t last = last_ns_.load(std::memory_order_relaxed);
    const bool skipped = n == 0 || phase == MAG_SESSION_PHASE_STARTING || !last ||
                         (top < bucket_count && double(bucket_low_us(top)) >= c.stall_ms * 1000.0) ||
                         (now_ns > last && double(now_ns - last) >= c.stall_ms * 1e6) ||
                         double(now_ns - std::max(phase_since_ns_, start_ns_)) < c.settle_seconds * 1e9 ||
                         now_ns - start_ns_ < boot_seconds * 1000000000ull || previous.ns <= loading_until_ns_;
    if (!skipped) {
        const double base = baseline(phase);
        // A display that waits for its refresh used to cap the presents counted, and with them the
        // baseline: at 60 Hz a drop began below 36 presents a second, 19 frames. Keep it there.
        const double display = vsync_ == 1 && refresh_hz_ > 0 ? c.ratio * refresh_hz_ / schema1_presents_per_frame : c.floor_fps;
        const double enter = std::min({c.ratio * base, c.floor_fps, display}), leave = enter * c.recover_ratio / c.ratio;
        const bool low = base > 0 && fps < enter;
        auto start_candidate = [&](bool resume) {
            drop_state_ = DropState::Candidate;
            resuming_ = resume;
            candidate_ = Span{};
            candidate_ns_ = previous.ns;
            const Histogram *hist = nullptr;
            candidate_base_ = ring_before(previous.ns - std::min(previous.ns, uint64_t(c.pre_roll_seconds * 1e9)), hist);
            candidate_base_hist_ = *hist;
            candidate_baseline_ = base;
        };
        switch (drop_state_) {
        case DropState::Normal:
            if (low) start_candidate(false);
            break;
        case DropState::Cooldown:
            if (low) start_candidate(true);
            else cooldown_.add(n, dt);
            break;
        case DropState::Candidate:
            if (!low) {
                // A blip: not long enough.
                if (resuming_) { cooldown_.merge(candidate_); cooldown_.add(n, dt); drop_state_ = DropState::Cooldown; }
                else drop_state_ = DropState::Normal;
                candidate_ = Span{};
            }
            break;
        case DropState::Dip:
            if (fps >= leave) { drop_state_ = DropState::Recovering; recovering_ = Span{}; recovering_ns_ = previous.ns; }
            break;
        case DropState::Recovering:
            if (fps < leave) { dip_.merge(recovering_); recovering_ = Span{}; drop_state_ = DropState::Dip; }
            break;
        }
        if (drop_state_ == DropState::Candidate) {
            candidate_.add(n, dt);
            if (candidate_.seconds + 1e-9 >= c.min_seconds) {
                if (resuming_) {
                    // Within the cooldown: the same episode goes on, through the calm between.
                    dip_.merge(cooldown_);
                } else {
                    drop_ = Drop{};
                    drop_.start_s = candidate_ns_ > start_ns_ ? double(candidate_ns_ - start_ns_) / 1e9 : 0.0;
                    drop_.phase = phase;
                    drop_.map = map_;
                    drop_.baseline_fps = candidate_baseline_;
                    drop_start_ns_ = candidate_ns_;
                    drop_base_ = candidate_base_;
                    drop_base_hist_ = candidate_base_hist_;
                    dip_ = Span{};
                    ++drops_total_;
                }
                dip_.merge(candidate_);
                candidate_ = cooldown_ = recovering_ = Span{};
                resuming_ = false;
                drop_state_ = DropState::Dip;
            }
        } else if (drop_state_ == DropState::Dip) {
            dip_.add(n, dt);
        } else if (drop_state_ == DropState::Recovering) {
            recovering_.add(n, dt);
            if (recovering_.seconds + 1e-9 >= c.recover_seconds) {
                drop_end_ns_ = recovering_ns_;
                cooldown_ = recovering_;
                recovering_ = Span{};
                drop_state_ = DropState::Cooldown;
            }
        }
        // Every judged window feeds its phase's baseline, the drop's too, so a drop that lasts
        // longer than half the baseline's span becomes the new normal.
        Baseline &b = baselines_[size_t(phase)];
        b.fps[b.next] = float(fps);
        b.next = (b.next + 1) % baseline_windows_;
        b.count = std::min(b.count + 1, baseline_windows_);
    } else {
        Span *span = drop_state_ == DropState::Dip ? &dip_ : drop_state_ == DropState::Recovering ? &recovering_
                     : drop_state_ == DropState::Candidate ? &candidate_ : nullptr;
        if (span) ++span->skipped;
    }
    // The cooldown is over: the episode is final.
    if (drop_state_ == DropState::Cooldown && now_ns >= drop_end_ns_ + cooldown_ns)
        finish_drop(drop_end_ns_ + uint64_t(c.post_roll_seconds * 1e9), &current, &cumulative);
    record();
}

Snapshot Monitor::snapshot(uint64_t now_ns) {
    Snapshot s;
    Histogram cumulative{};
    for (size_t b = 0; b < bucket_count; ++b) cumulative[b] = buckets_[b].load(std::memory_order_relaxed);
    const uint64_t frames = frames_.load(std::memory_order_relaxed), frame_us = frame_us_.load(std::memory_order_relaxed);
    for (size_t i = 0; i < 4; ++i) s.slow[i] = slow_[i].load(std::memory_order_relaxed);
    s.guest_flips = guest_flips_.load(std::memory_order_relaxed);
    s.presents = presents_.load(std::memory_order_relaxed);
    std::lock_guard<std::mutex> lock(rare_);
    // Close the minutes that ended since the last snapshot. A late snapshot puts what it missed
    // into one record under the first minute it covers, with its real frame time.
    const uint64_t elapsed = now_ns > start_ns_ ? now_ns - start_ns_ : 0, minute = elapsed / 60000000000ull;
    if (minute > minute_index_) {
        Minute m;
        m.index = minute_index_;
        Histogram delta{};
        for (size_t b = 0; b < bucket_count; ++b) delta[b] = cumulative[b] - minute_base_[b];
        m.frames = frames - minute_frames_base_;
        m.guest_flips = s.guest_flips - minute_flips_base_;
        m.presents = s.presents - minute_presents_base_;
        m.seconds = double(frame_us - minute_us_base_) / 1e6;
        m.p50_ms = percentile_ms(delta, 50);
        m.p95_ms = percentile_ms(delta, 95);
        m.p99_ms = percentile_ms(delta, 99);
        m.max_ms = double(minute_max_us_.exchange(0, std::memory_order_relaxed)) / 1000.0;
        m.over_50ms = s.slow[1] - minute_slow_base_;
        m.over_100ms = s.slow[2] - minute_slow100_base_;
        m.net = network_.close_minute(now_ns);
        m.builds = build_info_.totals.since(minute_builds_base_);
        m.slow_with_builds = slow_builds_[0].with_builds - minute_slow_builds_base_;
        minute_builds_base_ = build_info_.totals;
        minute_slow_builds_base_ = slow_builds_[0].with_builds;
        m.host = host_share(minute_host_base_, host_);
        m.host.other_max_pct = minute_other_max_pct_;
        const auto phase_now = phase_seconds_at(now_ns);
        for (size_t p = 0; p < phase_now.size(); ++p) m.phase_s[p] = std::max(0.0, phase_now[p] - minute_phase_base_[p]);
        minute_phase_base_ = phase_now;
        m.map = map_;
        // The audio counters' change: lines underruns and late periods up with the minute's fps.
        m.audio_seen = audio_seen_;
        for (int c = 0; c < MAG_SESSION_AUDIO_COUNTER_COUNT; ++c) {
            m.audio[c] = audio_[c] >= minute_audio_base_[c] ? audio_[c] - minute_audio_base_[c] : 0;
            minute_audio_base_[c] = audio_[c];
        }
        close_thread_minute(m);
        minute_host_base_ = host_;
        minute_other_max_pct_ = 0;
        minutes_.push_back(m);
        if (minutes_.size() > recent_minutes) minutes_.erase(minutes_.begin());
        minute_index_ = minute;
        minute_base_ = cumulative;
        minute_frames_base_ = frames;
        minute_flips_base_ = s.guest_flips;
        minute_presents_base_ = s.presents;
        minute_us_base_ = frame_us;
        minute_slow_base_ = s.slow[1];
        minute_slow100_base_ = s.slow[2];
        const Minute &closed = minutes_.back();
        // One line a minute in the log (not per frame or packet): what the report's minute says.
        std::fprintf(stderr, "[mag session] minute %llu: %.1f fps, longest frame %.0f ms, %llu frames of 100 ms or more; %s",
                     (unsigned long long)closed.index, closed.seconds > 0 ? double(closed.frames) / closed.seconds : 0.0, closed.max_ms,
                     (unsigned long long)closed.over_100ms, phase_name(closed.phase()));
        if (closed.map >= 0) std::fprintf(stderr, " on %s", maps_[size_t(closed.map)].c_str());
        if (closed.net.any)
            std::fprintf(stderr, "; network in %llu out %llu packets, longest gap %.0f ms, rtt %.0f ms",
                         (unsigned long long)closed.net.in.packets, (unsigned long long)closed.net.out.packets,
                         closed.net.longest_gap_ms, closed.net.rtt_ms);
        if (build_info_.available && (closed.builds.built() || closed.builds.uploads))
            std::fprintf(stderr, "; built %llu programs, %llu shaders, %llu pipelines in %.0f ms (%llu slow frames with builds); "
                         "uploaded %llu textures in %.0f ms",
                         (unsigned long long)closed.builds.programs, (unsigned long long)closed.builds.translations,
                         (unsigned long long)closed.builds.pipelines, closed.builds.build_ms(),
                         (unsigned long long)closed.slow_with_builds, (unsigned long long)closed.builds.uploads,
                         closed.builds.upload_ms());
        if (build_info_.version >= 2 && closed.builds.uploads)
            std::fprintf(stderr, " (%.1f MB: %llu new, %llu changed, %llu in place, %llu evictions; GPU slot waits %.0f ms)",
                         double(closed.builds.upload_bytes) / 1048576.0, (unsigned long long)closed.builds.uploads_new,
                         (unsigned long long)closed.builds.uploads_changed, (unsigned long long)closed.builds.in_place,
                         (unsigned long long)closed.builds.evictions, closed.builds.upload_wait_ms());
        if (closed.host.seen)
            std::fprintf(stderr, "; host cpu %.0f%% (MAG %.0f%%, others up to %.0f%%)", closed.host.cpu_pct, closed.host.mag_pct,
                         closed.host.other_max_pct);
        if (closed.threads.seen) {
            std::fprintf(stderr, "; threads (%% of a core)");
            if (closed.threads.walker >= 0) std::fprintf(stderr, " walker %.0f", closed.threads.walker);
            if (closed.threads.main >= 0) std::fprintf(stderr, " main %.0f", closed.threads.main);
            if (closed.threads.ppu >= 0) std::fprintf(stderr, " other ppu %.0f", closed.threads.ppu);
            if (closed.threads.rest >= 0) std::fprintf(stderr, " rest %.0f", closed.threads.rest);
        }
        if (closed.walker.seen)
            std::fprintf(stderr, "; walker fifo %.0f%% idle %.0f%% present %.0f%%", closed.walker.pct[MAG_WALKER_FIFO],
                         closed.walker.pct[MAG_WALKER_IDLE], closed.walker.pct[MAG_WALKER_PRESENT]);
        if (minute_audio_trouble(closed))
            std::fprintf(stderr, "; audio underruns %llu, late periods %llu, dropped periods %llu",
                         (unsigned long long)closed.audio[MAG_SESSION_AUDIO_UNDERRUNS],
                         (unsigned long long)closed.audio[MAG_SESSION_AUDIO_LATE_PERIODS],
                         (unsigned long long)closed.audio[MAG_SESSION_AUDIO_DROPPED_PERIODS]);
        std::fprintf(stderr, "; verdict %s\n", minute_verdict(closed));
    }
    s.uptime_s = double(elapsed) / 1e9;
    s.frames = frames;
    s.frame_seconds = double(frame_us) / 1e6;
    s.max_ms = double(max_us_.load(std::memory_order_relaxed)) / 1000.0;
    s.histogram = cumulative;
    s.phase = phase_.load(std::memory_order_relaxed);
    s.phase_seconds = phase_seconds_;
    const uint64_t since = phase_since_ns_ ? phase_since_ns_ : start_ns_;
    if (now_ns > since) s.phase_seconds[size_t(s.phase)] += double(now_ns - since) / 1e9;
    s.hitches = hitches_;
    std::copy(std::begin(loading_slow_), std::end(loading_slow_), std::begin(s.loading_slow));
    s.loading_seconds = loading_seconds_;
    s.minutes = minutes_;
    s.audio_seen = audio_seen_;
    s.audio_backend = audio_backend_;
    std::copy(std::begin(audio_), std::end(audio_), std::begin(s.audio));
    s.audio_clock_frames = audio_clock_frames_;
    s.audio_clock_seconds = audio_clock_seconds_;
    s.audio_rate = audio_rate_;
    s.builds = build_info_;
    std::copy(std::begin(slow_builds_), std::end(slow_builds_), std::begin(s.slow_builds));
    // The timeline: the frame-rate dips, with a frame that is late right now as an open one.
    std::vector<FrameDip> dips = dips_;
    const uint64_t last = last_ns_.load(std::memory_order_relaxed);
    s.pending_ms = last && now_ns > last ? double(now_ns - last) / 1e6 : 0.0;
    if (last && now_ns > last && now_ns - last >= frame_dip_us * 1000) {
        const double end = double(now_ns - start_ns_) / 1e9, start = double(last - start_ns_) / 1e9;
        const double late_ms = double(now_ns - last) / 1e6;
        if (!dips.empty() && start - dips.back().end_s <= double(frame_dip_join_us) / 1e6) {
            dips.back().end_s = end;
            dips.back().worst_ms = std::max(dips.back().worst_ms, late_ms);
            dips.back().open = true;
        } else {
            dips.push_back(FrameDip{start, end, 0, late_ms, s.phase, true});
        }
    }
    s.network = network_.snapshot(now_ns);
    s.timeline = build_timeline(dips, s.network, match_ends_);
    // Sustained frame-rate drops: the finished ones kept, and the one in progress, so far.
    if (drop_cfg_.enabled) discard_loading_drops(now_ns);
    s.drop_config = drop_cfg_;
    s.match_ends = match_ends_;
    s.host_seen = host_seen_;
    s.host_cpus = host_cpus_;
    s.host_runnable = host_runnable_;
    s.files_seen = files_seen_;
    s.maps = maps_;
    s.map_loads = map_loads_;
    s.level_problems = level_problems_;
    s.drop_count = drops_total_;
    s.drops = drops_;
    s.threads_seen = threads_seen_;
    s.walker_cpu = threads_.walker_known;
    s.main_cpu = threads_.main_known;
    s.guest_cpu = guest_cpu_;
    s.walker_marked = walker_marks_.load(std::memory_order_relaxed) != 0;
    s.thread_names = thread_names_;
    s.display_seen = display_seen_;
    s.refresh_hz = refresh_hz_;
    s.vsync = vsync_;
    s.present_thread = present_thread_;
    s.states_watched = states_watched_;
    s.state_frames = state_frames_;
    s.state_looked = state_looked_;
    s.states = states_;
    const bool dropping = drop_state_ == DropState::Dip || drop_state_ == DropState::Recovering;
    if (drop_cfg_.enabled && (dropping || drop_state_ == DropState::Cooldown || (drop_state_ == DropState::Candidate && resuming_))) {
        Window now_window;
        current_window(now_window, now_ns);
        Span span = dip_;
        if (drop_state_ == DropState::Recovering) span.merge(recovering_);
        Window capture = now_window;
        const Histogram *hist = &cumulative;
        if (!dropping) ring_after(drop_end_ns_ + uint64_t(drop_cfg_.post_roll_seconds * 1e9), capture, hist);
        s.drops.push_back(build_drop(dropping ? now_ns : drop_end_ns_, span, capture, *hist, dropping, &s.network));
    }
    return s;
}

void Monitor::close_thread_minute(Minute &m) {
    // Each thread's CPU over the minute, in percent of one core.
    if (threads_seen_ && threads_.ns > minute_threads_base_.ns) {
        const double span = double(threads_.ns - minute_threads_base_.ns);
        auto share = [&](uint64_t from, uint64_t to) { return to >= from ? 100.0 * double(to - from) / span : 0.0; };
        ThreadShare &ts = m.threads;
        ts.seen = true;
        if (threads_.walker_known && minute_threads_base_.walker_known) ts.walker = share(minute_threads_base_.walker_ns, threads_.walker_ns);
        if (threads_.main_known && minute_threads_base_.main_known) ts.main = share(minute_threads_base_.main_ns, threads_.main_ns);
        if (guest_cpu_) {
            uint64_t total = 0;
            std::vector<std::pair<uint64_t, int>> busy;
            for (size_t tid = 2; tid <= guest_thread_ids; ++tid) {
                total += guests_[tid].minute_ns;
                if (guests_[tid].minute_ns) busy.emplace_back(guests_[tid].minute_ns, guests_[tid].name);
            }
            ts.ppu = 100.0 * double(total) / span;
            std::stable_sort(busy.begin(), busy.end(), [](const auto &a, const auto &b) { return a.first > b.first; });
            for (size_t i = 0; i < busy.size() && i < minute_top_threads; ++i)
                ts.top.emplace_back(busy[i].second, 100.0 * double(busy[i].first) / span);
        }
        // MAG's own CPU over the minute (the host readings of the same seconds), less the above.
        if (host_seen_ && host_.ns > minute_host_base_.ns && host_.process_ns >= minute_host_base_.process_ns) {
            double rest = 100.0 * double(host_.process_ns - minute_host_base_.process_ns) / double(host_.ns - minute_host_base_.ns);
            for (double part : {ts.walker, ts.main, ts.ppu})
                if (part > 0) rest -= part;
            ts.rest = std::max(0.0, rest);
        }
    }
    for (GuestSlot &g : guests_) g.minute_ns = 0;
    minute_threads_base_ = threads_;
    // The walker's loop: each state's share of the time it marked.
    std::array<uint64_t, MAG_WALKER_STATE_COUNT> spent{};
    uint64_t total = 0;
    for (size_t k = 0; k < spent.size(); ++k) {
        const uint64_t now = walker_ns_[k].load(std::memory_order_relaxed);
        spent[k] = now - minute_walker_base_[k];
        minute_walker_base_[k] = now;
        total += spent[k];
    }
    const uint64_t marks = walker_marks_.load(std::memory_order_relaxed);
    if (total) {
        m.walker.seen = true;
        for (size_t k = 0; k < spent.size(); ++k) m.walker.pct[k] = 100.0 * double(spent[k]) / double(total);
        m.walker.marks = marks - minute_walker_marks_base_;
    }
    minute_walker_marks_base_ = marks;
}

const char *minute_verdict(const Minute &m) {
    const bool frames = m.max_ms >= minute_slow_frame_ms || (m.frames && double(m.over_100ms) >= minute_slow_share * double(m.frames));
    const bool network = m.net.stream && m.net.longest_gap_ms >= minute_gap_ms;
    return frames && network ? "both" : frames ? "frames" : network ? "network" : "ok";
}

namespace {
// How much of [start, end] the intervals cover, counting overlaps among them once.
double covered(double start, double end, std::vector<std::pair<double, double>> intervals) {
    for (auto &i : intervals) { i.first = std::max(i.first, start); i.second = std::min(i.second, end); }
    intervals.erase(std::remove_if(intervals.begin(), intervals.end(), [](const auto &i) { return i.second <= i.first; }), intervals.end());
    std::sort(intervals.begin(), intervals.end());
    double total = 0, reach = start;
    for (const auto &[a, b] : intervals) {
        const double from = std::max(a, reach);
        if (b > from) { total += b - from; reach = b; }
    }
    return total;
}
}  // namespace

std::vector<TimelineEvent> build_timeline(const std::vector<FrameDip> &dips, const net::Snapshot &network,
                                          const std::vector<double> &match_ends) {
    std::vector<std::pair<double, double>> dip_spans, gap_spans;
    for (const FrameDip &d : dips) dip_spans.emplace_back(d.start_s, d.end_s);
    for (const net::Gap &g : network.gaps)
        if (game_gap(g, network)) gap_spans.emplace_back(g.at_s, g.at_s + g.ms / 1000.0);
    std::vector<TimelineEvent> events;
    for (const FrameDip &d : dips) {
        TimelineEvent e;
        e.at_s = d.start_s;
        e.ms = (d.end_s - d.start_s) * 1000.0;
        e.phase = d.phase;
        e.open = d.open;
        e.frames = d.frames;
        e.worst_ms = d.worst_ms;
        e.stall = d.phase == MAG_SESSION_PHASE_MATCH && d.worst_ms >= stall_frame_ms;
        e.build_ms = d.build_ms;
        e.upload_ms = d.upload_ms;
        const double length = d.end_s - d.start_s;
        e.verdict = length > 0 && covered(d.start_s, d.end_s, gap_spans) >= both_cover_share * length ? "both" : "frames";
        events.push_back(e);
    }
    for (const net::Gap &g : network.gaps) {
        TimelineEvent e;
        e.network = true;
        e.at_s = g.at_s;
        e.ms = g.ms;
        e.phase = g.phase;
        e.open = g.open;
        if (g.endpoint >= 0 && size_t(g.endpoint) < network.endpoints.size()) {
            const net::EndpointStats &ep = network.endpoints[size_t(g.endpoint)];
            e.endpoint = std::string(net::transport_name(ep.transport)) + " " + net::address_text(ep.address, ep.port);
        }
        e.side = !game_gap(g, network);
        // The server's silence at a match's end: the local player's match was torn down soon after.
        if (g.phase == MAG_SESSION_PHASE_MATCH)
            for (double end : match_ends)
                if (end >= g.at_s && end - g.at_s <= match_end_seconds) e.match_end = true;
        const double length = g.ms / 1000.0;
        e.verdict = length > 0 && covered(g.at_s, g.at_s + length, dip_spans) >= both_cover_share * length ? "both" : "network";
        events.push_back(e);
    }
    std::stable_sort(events.begin(), events.end(), [](const TimelineEvent &a, const TimelineEvent &b) { return a.at_s < b.at_s; });
    if (events.size() > timeline_events) events.erase(events.begin(), events.end() - std::ptrdiff_t(timeline_events));
    return events;
}

namespace {
std::string number(double v, int decimals = 2) {
    if (!std::isfinite(v)) v = 0;
    char text[64];
    std::snprintf(text, sizeof text, "%.*f", decimals, v);
    return text;
}
std::string number(uint64_t v) { return std::to_string(v); }
std::string number(int64_t v) { return std::to_string(v); }
// Role and ending are the program's own short words; anything else is replaced.
std::string word(const std::string &s) {
    std::string out;
    for (char c : s.substr(0, 32)) out += (std::isalnum((unsigned char)c) || c == '_' || c == '-') ? c : '_';
    return "\"" + out + "\"";
}
// A path, a hash or a number as text: printable characters only.
std::string plain(const std::string &s) {
    std::string out;
    for (char c : s.substr(0, archive_path_max)) out += c > ' ' && c < 0x7f && c != '"' && c != '\\' ? c : '_';
    return "\"" + out + "\"";
}
}  // namespace

static std::string network_json(const net::Snapshot &n, double uptime_s) {
    std::string j = "  \"network\": {\"available\": " + std::string(n.available ? "true" : "false");
    if (!n.available) return j + "},\n";
    j += ", \"endpoints\": [";
    for (size_t i = 0; i < n.endpoints.size(); ++i) {
        const net::EndpointStats &e = n.endpoints[i];
        // Rates over the endpoint's span: from its first activity to its latest (or now, while open).
        const double span = std::max(1.0, (e.open ? uptime_s : e.last_s) - e.first_s);
        j += std::string(i ? ",\n    " : "\n    ") + "{\"transport\": \"" + net::transport_name(e.transport) + "\", \"address\": \"" +
             net::address_text(e.address, e.port) + "\", \"open\": " + (e.open ? "true" : "false") +
             ", \"game\": " + (e.game ? "true" : "false") +
             ", \"first_s\": " + number(e.first_s, 1) + ", \"last_s\": " + number(e.last_s, 1) +
             ", \"in\": {\"packets\": " + number(e.in.packets) + ", \"bytes\": " + number(e.in.bytes) +
             ", \"per_s\": " + number(double(e.in.packets) / span, 2) + ", \"bytes_per_s\": " + number(double(e.in.bytes) / span, 0) + "}" +
             ", \"out\": {\"packets\": " + number(e.out.packets) + ", \"bytes\": " + number(e.out.bytes) +
             ", \"per_s\": " + number(double(e.out.packets) / span, 2) + ", \"bytes_per_s\": " + number(double(e.out.bytes) / span, 0) + "}" +
             ", \"streamed\": " + (e.streamed ? "true" : "false") + ", \"longest_gap_ms\": " + number(e.longest_gap_ms, 0) +
             ", \"gap_events\": " + number(e.gap_events) + ", \"gaps_ms\": [";
        bool first = true;
        for (size_t b = 0; b < net::gap_bucket_count; ++b) {
            if (!e.gaps[b]) continue;
            j += std::string(first ? "" : ", ") + "[" + std::to_string(net::gap_bucket_ms[b]) + ", " + number(e.gaps[b]) + "]";
            first = false;
        }
        j += "], \"send_blocked\": " + number(e.send_blocked) + ", \"send_slow\": " + number(e.send_slow) +
             ", \"peer_closed\": " + number(e.peer_closed) + ", \"errors\": {";
        for (size_t k = 0; k < e.errors.size(); ++k) {
            const char *name = net::errno_name(e.errors[k].first);
            j += std::string(k ? ", " : "") + "\"" + (*name ? std::string(name) : "errno_" + std::to_string(e.errors[k].first)) + "\": " +
                 number(e.errors[k].second);
        }
        j += "}";
        if (e.rtt_samples)
            j += ", \"rtt_ms\": {\"last\": " + number(e.rtt_last_ms, 1) + ", \"min\": " + number(e.rtt_min_ms, 1) +
                 ", \"max\": " + number(e.rtt_max_ms, 1) + ", \"mean\": " + number(e.rtt_sum_ms / double(e.rtt_samples), 1) +
                 ", \"samples\": " + number(e.rtt_samples) + "}";
        j += "}";
    }
    j += n.endpoints.empty() ? "]" : "\n  ]";
    j += ", \"other_endpoints\": {\"count\": " + number(n.other.endpoints) + ", \"in_packets\": " + number(n.other.in.packets) +
         ", \"in_bytes\": " + number(n.other.in.bytes) + ", \"out_packets\": " + number(n.other.out.packets) +
         ", \"out_bytes\": " + number(n.other.out.bytes) + ", \"errors\": " + number(n.other.errors) + "}";
    return j + "},\n";
}

// Compact: the series must stay within the report's metrics budget (player_reports.h).
static std::string host_json(const HostShare &h, bool minute) {
    std::string j = ", \"host\": {\"cpu\": " + number(h.cpu_pct, 1) + ", \"mag\": " + number(h.mag_pct, 1);
    j += minute ? ", \"other_max\": " + number(h.other_max_pct, 1) : ", \"other\": " + number(h.other_pct(), 1);
    if (h.runnable_known) j += ", \"run\": " + number(h.runnable, 1);
    return j + "}";
}

// A minute's thread CPU, compact: percent of one core each, left out when not known.
static std::string threads_json(const ThreadShare &t) {
    std::string j = ", \"cpu\": {";
    bool first = true;
    auto part = [&](const char *name, double v) {
        if (v < 0) return;
        j += std::string(first ? "" : ", ") + "\"" + name + "\": " + number(v, 1);
        first = false;
    };
    part("walker", t.walker);
    part("main", t.main);
    part("ppu", t.ppu);
    part("rest", t.rest);
    if (!t.top.empty()) {
        j += std::string(first ? "" : ", ") + "\"top\": [";
        for (size_t i = 0; i < t.top.size(); ++i)
            j += std::string(i ? ", " : "") + "[" + std::to_string(t.top[i].first) + ", " + number(t.top[i].second, 1) + "]";
        j += "]";
    }
    return j + "}";
}

// A map's name for the summary (", \"map\": \"<name>\""), or nothing for none.
static std::string map_json(const Snapshot &s, int map) {
    // Names are already letters, digits, '_' and '-' (map_from_path).
    return map >= 0 && size_t(map) < s.maps.size() ? ", \"map\": \"" + s.maps[size_t(map)] + "\"" : std::string();
}

static std::string drops_json(const Snapshot &s) {
    const DropConfig &c = s.drop_config;
    if (!c.enabled) return "  \"fps_drops\": {\"enabled\": false},\n";
    std::string j = "  \"fps_drops\": {\"count\": " + number(s.drop_count) + ", \"ratio\": " + number(c.ratio) +
                    ", \"floor_fps\": " + number(c.floor_fps, 0) + ", \"min_s\": " + number(c.min_seconds, 1) + ", \"episodes\": [";
    for (size_t i = 0; i < s.drops.size(); ++i) {
        const Drop &d = s.drops[i];
        j += std::string(i ? ",\n    " : "\n    ") + "{\"at_s\": " + number(d.start_s, 2) + ", \"s\": " + number(d.end_s - d.start_s, 1) +
             ", \"phase\": \"" + phase_name(d.phase) + "\"" + map_json(s, d.map) + ", \"baseline_fps\": " + number(d.baseline_fps, 1) +
             ", \"mean_fps\": " + number(d.mean_fps, 1) + ", \"min_fps\": " + number(d.min_fps, 1) + ", \"frames\": " + number(d.frames) +
             ", \"lost_frames\": " + number(d.lost_frames, 0) + ", \"capture\": {\"from_s\": " + number(d.capture_start_s, 1) +
             ", \"to_s\": " + number(d.capture_end_s, 1) + ", \"frames\": " + number(d.capture_frames) +
             ", \"p50_ms\": " + number(d.p50_ms, 1) + ", \"p95_ms\": " + number(d.p95_ms, 1) + ", \"p99_ms\": " + number(d.p99_ms, 1) +
             ", \"max_ms\": " + number(d.max_ms, 1) + "}";
        if (d.skipped_windows) j += ", \"skipped_s\": " + std::to_string(d.skipped_windows);
        if (d.stall) j += ", \"stall\": true";
        if (d.network) j += ", \"network\": {\"gap_ms\": " + number(d.network_gap_ms, 0) + ", \"verdict\": \"" + d.verdict + "\"}";
        if (d.audio) {
            j += ", \"audio\": {";
            for (int k = MAG_SESSION_AUDIO_UNDERRUNS; k < MAG_SESSION_AUDIO_COUNTER_COUNT; ++k)
                j += std::string(k == MAG_SESSION_AUDIO_UNDERRUNS ? "" : ", ") + "\"" + audio_counter_name(k) + "\": " + number(d.audio_delta[k]);
            j += "}";
        }
        if (d.host.seen) j += host_json(d.host, false);
        if (d.open) j += ", \"open\": true";
        j += "}";
    }
    return j + (s.drops.empty() ? "]},\n" : "\n  ]},\n");
}

// Version 2: what the uploads were. Compact: it goes on every minute that uploaded.
static std::string upload_detail_json(const Builds &b, bool sizes) {
    std::string j = ", \"new\": " + number(b.uploads_new) + ", \"changed\": " + number(b.uploads_changed) +
                    ", \"in_place\": " + number(b.in_place) + ", \"evictions\": " + number(b.evictions) +
                    ", \"upload_wait_ms\": " + number(b.upload_wait_ms(), 0) + ", \"slot_wait_ms\": " + number(b.slot_wait_ms(), 0);
    if (sizes) {
        j += ", \"sizes\": [";
        for (size_t i = 0; i < b.size_n.size(); ++i) j += std::string(i ? ", " : "") + number(b.size_n[i]);
        j += "]";
    }
    return j;
}

static std::string builds_json(const Builds &b, bool detail) {
    return "{\"build_ms\": " + number(b.build_ms(), 1) + ", \"programs\": " + number(b.programs) +
           ", \"shaders\": " + number(b.translations) + ", \"pipelines\": " + number(b.pipelines) +
           ", \"cache_writes\": " + number(b.cache_saves) + ", \"upload_ms\": " + number(b.upload_ms(), 1) +
           ", \"uploads\": " + number(b.uploads) + ", \"upload_mb\": " + number(double(b.upload_bytes) / 1048576.0, 2) +
           (detail ? upload_detail_json(b, false) : std::string()) + "}";
}

static std::string build_section_json(const Snapshot &s) {
    const BuildInfo &i = s.builds;
    std::string j = "  \"builds\": {\"available\": " + std::string(i.available ? "true" : "false");
    if (!i.available) return j + "},\n";
    const Builds &t = i.totals;
    j += ", \"backend\": " + word(i.backend) + ", \"spirv_disk_cache\": " + (i.spirv_disk_cache ? "true" : "false") +
         ", \"vk_pipeline_cache\": " + (i.vk_pipeline_cache ? "true" : "false") +
         ", \"pipeline_cache_loaded_bytes\": " + number(i.pipeline_cache_loaded_bytes) +
         ",\n    \"programs\": " + number(t.programs) + ", \"program_ms\": " + number(double(t.program_ns) / 1e6, 1) +
         ", \"shaders\": " + number(t.translations) + ", \"shader_ms\": " + number(double(t.translation_ns) / 1e6, 1) +
         ", \"shader_memory_hits\": " + number(t.shader_memory_hits) + ", \"shader_disk_hits\": " + number(t.shader_disk_hits) +
         ", \"pipelines\": " + number(t.pipelines) + ", \"pipeline_ms\": " + number(double(t.pipeline_ns) / 1e6, 1) +
         ", \"pipeline_worst_ms\": " + number(double(i.pipeline_worst_ns) / 1e6, 1) +
         ", \"cache_writes\": " + number(t.cache_saves) + ", \"cache_write_ms\": " + number(double(t.cache_save_ns) / 1e6, 1) +
         ",\n    \"uploads\": " + number(t.uploads) + ", \"upload_ms\": " + number(t.upload_ms(), 1) +
         ", \"upload_mb\": " + number(double(t.upload_bytes) / 1048576.0, 1) + ", \"slow_uploads\": " + number(t.slow_uploads);
    const bool detail = i.version >= 2;
    if (detail) {
        j += ",\n    \"uploads_new\": " + number(t.uploads_new) + ", \"new_mb\": " + number(double(t.new_bytes) / 1048576.0, 1) +
             ", \"uploads_changed\": " + number(t.uploads_changed) + ", \"changed_mb\": " + number(double(t.changed_bytes) / 1048576.0, 1) +
             ", \"in_place\": " + number(t.in_place) + ", \"evictions\": " + number(t.evictions) +
             ", \"upload_wait_ms\": " + number(t.upload_wait_ms(), 1) + ", \"slot_waits\": " + number(t.slot_waits) +
             ", \"slot_wait_ms\": " + number(t.slot_wait_ms(), 1) + ", \"sizes\": [";
        static const char *bins[4] = {"64KiB", "1MiB", "4MiB", "larger"};
        for (size_t k = 0; k < 4; ++k)
            j += std::string(k ? ", " : "") + "{\"up_to\": \"" + bins[k] + "\", \"uploads\": " + number(t.size_n[k]) +
                 ", \"mb\": " + number(double(t.size_bytes[k]) / 1048576.0, 1) + "}";
        j += "]";
    }
    j += ",\n    \"slow_frames\": {";
    static const char *names[3] = {"over_50ms", "over_100ms", "over_250ms"};
    for (size_t k = 0; k < 3; ++k) {
        const SlowBuilds &b = s.slow_builds[k];
        j += std::string(k ? ", " : "") + "\"" + names[k] + "\": {\"frames\": " + number(b.frames) +
             ", \"frame_ms\": " + number(b.frame_ms, 0) + ", \"with_builds\": " + number(b.with_builds) +
             ", \"build_ms\": " + number(b.build_ms, 0) + ", \"with_uploads\": " + number(b.with_uploads) +
             ", \"upload_ms\": " + number(b.upload_ms, 0) +
             (detail ? ", \"uploads_new\": " + number(b.uploads_new) + ", \"uploads_changed\": " + number(b.uploads_changed) +
                       ", \"upload_wait_ms\": " + number(b.upload_wait_ms, 0) + ", \"slot_wait_ms\": " + number(b.slot_wait_ms, 0)
                     : std::string()) + "}";
    }
    return j + "}},\n";
}

std::string summary_json(const Snapshot &s) {
    std::string j = "{\n";
    j += "  \"schema_version\": " + std::to_string(summary_schema) + ",\n";
    j += "  \"role\": " + word(s.role) + ",\n";
    j += "  \"state\": " + std::string(s.ending.empty() ? "\"running\"" : "\"ended\"") + ",\n";
    if (!s.ending.empty()) j += "  \"ending\": " + word(s.ending) + ",\n";
    j += "  \"started_unix\": " + number(s.started_unix) + ",\n";
    j += "  \"updated_unix\": " + number(s.updated_unix) + ",\n";
    j += "  \"uptime_s\": " + number(s.uptime_s, 1) + ",\n";
    j += "  \"frames\": {\n";
    j += "    \"count\": " + number(s.frames) + ",\n";
    // More presents than flips: repeats. More flips than presents: frames never shown.
    j += "    \"guest_flips\": " + number(s.guest_flips) + ",\n";
    j += "    \"presents\": " + number(s.presents) + ",\n";
    j += "    \"seconds\": " + number(s.frame_seconds, 1) + ",\n";
    j += "    \"mean_fps\": " + number(s.frame_seconds > 0 ? double(s.frames) / s.frame_seconds : 0.0) + ",\n";
    j += "    \"p50_ms\": " + number(percentile_ms(s.histogram, 50)) + ",\n";
    j += "    \"p95_ms\": " + number(percentile_ms(s.histogram, 95)) + ",\n";
    j += "    \"p99_ms\": " + number(percentile_ms(s.histogram, 99)) + ",\n";
    j += "    \"max_ms\": " + number(s.max_ms) + ",\n";
    j += "    \"slow\": {";
    for (size_t i = 0; i < 4; ++i) j += std::string(i ? ", " : "") + "\"" + slow_names[i] + "\": " + number(s.slow[i]);
    j += "},\n";
    // The slow frames that were loading (boot or a loading screen), which the report triggers leave out.
    j += "    \"loading\": {";
    for (size_t i = 1; i < 4; ++i) j += std::string(i > 1 ? ", " : "") + "\"" + slow_names[i] + "\": " + number(s.loading_slow[i]);
    j += ", \"seconds\": " + number(s.loading_seconds, 1) + "},\n";
    j += "    \"pending_ms\": " + number(s.pending_ms, 0) + ",\n";
    // Sparse: [bucket low edge in ms, count] for each non-empty bucket.
    j += "    \"histogram_ms\": [";
    bool first = true;
    for (size_t b = 0; b < bucket_count; ++b) {
        if (!s.histogram[b]) continue;
        j += std::string(first ? "" : ", ") + "[" + number(double(bucket_low_us(b)) / 1000.0, 1) + ", " + number(s.histogram[b]) + "]";
        first = false;
    }
    j += "]\n  },\n";
    j += "  \"phase\": \"" + std::string(phase_name(s.phase)) + "\",\n";
    // A freeze: no frame for frozen_seconds or more when the summary was written.
    if (s.pending_ms >= frozen_seconds * 1000.0)
        j += "  \"frozen\": {\"at_s\": " + number(s.uptime_s - s.pending_ms / 1000.0, 1) + ", \"s\": " + number(s.pending_ms / 1000.0, 1) +
             ", \"phase\": \"" + phase_name(s.phase) + "\"},\n";
    j += "  \"phase_seconds\": {";
    for (int p = 0; p < MAG_SESSION_PHASE_COUNT; ++p)
        j += std::string(p ? ", " : "") + "\"" + phase_name(p) + "\": " + number(s.phase_seconds[size_t(p)], 1);
    j += "},\n";
    // When the local player's matches were torn down (game controls), the latest.
    j += "  \"match_ends_s\": [";
    for (size_t i = 0; i < s.match_ends.size(); ++i) j += std::string(i ? ", " : "") + number(s.match_ends[i], 1);
    j += "],\n";
    // Map loads (the runtime's file observer): when each began, the map, and for a load that
    // reached the local player on foot, how long it took and what the renderer built meanwhile.
    j += "  \"maps\": {\"available\": " + std::string(s.files_seen ? "true" : "false");
    if (s.files_seen) {
        j += ", \"loads\": [";
        for (size_t i = 0; i < s.map_loads.size(); ++i) {
            const Snapshot::MapLoad &load = s.map_loads[i];
            j += std::string(i ? ", " : "") + "{\"at_s\": " + number(load.at_s, 1) +
                 (load.map >= 0 ? map_json(s, load.map) : std::string(", \"map\": null"));
            if (load.s >= 0) {
                j += ", \"s\": " + number(load.s, 1);
                if (s.builds.available)
                    j += ", \"build_ms\": " + number(load.builds.build_ms(), 0) + ", \"shaders\": " + number(load.builds.translations) +
                         ", \"pipelines\": " + number(load.builds.pipelines);
            }
            j += "}";
        }
        j += "]";
    }
    j += "},\n";
    // Levels that loaded without their ground (src/v212_level_check.h): only when there was one.
    if (!s.level_problems.empty()) {
        j += "  \"level_problems\": [";
        for (size_t i = 0; i < s.level_problems.size(); ++i) {
            const LevelProblem &p = s.level_problems[i];
            j += std::string(i ? ", " : "") + "{\"at_s\": " + number(p.at_s, 1) + ", \"map\": " + plain(p.map) + ", \"problem\": " +
                 word(p.problem);
            for (const LevelProblem::Fact &f : p.facts) j += ", " + word(f.key) + ": " + (f.text ? plain(f.value) : f.value);
            if (p.ready_s >= 0) j += ", \"ready_s\": " + number(p.ready_s, 1);
            j += "}";
        }
        j += "],\n";
    }
    j += "  \"hitches\": [";
    for (size_t i = 0; i < s.hitches.size(); ++i)
        j += std::string(i ? ", " : "") + "{\"at_s\": " + number(s.hitches[i].at_s, 2) + ", \"ms\": " + number(s.hitches[i].ms, 1) +
             ", \"phase\": \"" + phase_name(s.hitches[i].phase) + "\"" + map_json(s, s.hitches[i].map) +
             (s.hitches[i].loading ? ", \"loading\": true" : "") +
             (s.builds.available ? ", \"builds\": " + builds_json(s.hitches[i].builds, s.builds.version >= 2) : std::string()) + "}";
    j += "],\n";
    // Frames of state_frame_us or more: what each thread was doing (the watcher's look).
    j += "  \"slow_frame_states\": {\"available\": " + std::string(s.states_watched ? "true" : "false");
    if (s.states_watched) {
        j += ", \"frames\": " + number(s.state_frames) + ", \"looked\": " + number(s.state_looked) + ", \"kept\": [";
        for (size_t i = 0; i < s.states.size(); ++i) {
            const FrameStates &f = s.states[i];
            j += std::string(i ? ",\n    " : "\n    ") + "{\"at_s\": " + number(f.at_s, 2) + ", \"ms\": " + number(f.ms, 0) +
                 ", \"phase\": \"" + phase_name(f.phase) + "\"" + map_json(s, f.map) + (f.loading ? ", \"loading\": true" : "") +
                 ", \"look_ms\": " + number(f.look_ms, 0) +
                 ", \"walker\": " + (f.walker >= 0 ? "\"" + std::string(walker_state_name(f.walker)) + "\"" : std::string("null")) +
                 ", \"threads\": " + number(uint64_t(f.ppu_total)) + ", \"ppu\": [";
            for (size_t k = 0; k < f.ppu.size(); ++k)
                j += std::string(k ? ", " : "") + "[" + std::to_string(f.ppu[k].name) + ", \"" + f.ppu[k].state + "\"]";
            j += "]}";
        }
        j += s.states.empty() ? "]" : "\n  ]";
    }
    j += "},\n";
    j += network_json(s.network, s.uptime_s);
    j += build_section_json(s);
    j += "  \"host\": {\"available\": " + std::string(s.host_seen ? "true" : "false");
    if (s.host_seen) j += ", \"cpus\": " + number(uint64_t(s.host_cpus)) + ", \"runnable\": " + (s.host_runnable ? "true" : "false");
    j += "},\n";
    // Which thread readings the minutes have, and the guest PPU thread names their `top` indexes.
    j += "  \"threads\": {\"available\": " + std::string(s.threads_seen || s.walker_marked ? "true" : "false");
    if (s.threads_seen || s.walker_marked) {
        j += std::string(", \"walker_cpu\": ") + (s.walker_cpu ? "true" : "false") + ", \"main_cpu\": " + (s.main_cpu ? "true" : "false") +
             ", \"guest_cpu\": " + (s.guest_cpu ? "true" : "false") + ", \"walker_states\": " + (s.walker_marked ? "true" : "false") +
             ", \"names\": [";
        for (size_t i = 0; i < s.thread_names.size(); ++i) j += std::string(i ? ", " : "") + "\"" + s.thread_names[i] + "\"";
        j += "]";
    }
    j += "},\n";
    j += "  \"display\": {\"available\": " + std::string(s.display_seen ? "true" : "false");
    if (s.display_seen) {
        j += ", \"refresh_hz\": " + (s.refresh_hz > 0 ? number(s.refresh_hz, 1) : std::string("null"));
        j += ", \"vsync\": " + std::string(s.vsync < 0 ? "null" : s.vsync ? "true" : "false");
        j += ", \"present_thread\": " + std::string(s.present_thread < 0 ? "null" : s.present_thread ? "true" : "false");
    }
    j += "},\n";
    j += "  \"timeline\": [";
    for (size_t i = 0; i < s.timeline.size(); ++i) {
        const TimelineEvent &e = s.timeline[i];
        j += std::string(i ? ",\n    " : "\n    ") + "{\"at_s\": " + number(e.at_s, 2) + ", \"kind\": \"" + (e.network ? "network" : "frames") +
             "\", \"ms\": " + number(e.ms, 0) + ", \"phase\": \"" + phase_name(e.phase) + "\"";
        if (e.network) j += ", \"endpoint\": \"" + e.endpoint + "\", \"flow\": \"" + (e.side ? "side" : "game") + "\"" +
                            (e.match_end ? ", \"match_end\": true" : "");
        else j += ", \"frames\": " + number(e.frames) + ", \"worst_ms\": " + number(e.worst_ms, 0);
        if (e.stall) j += ", \"stall\": true";
        if (!e.network && s.builds.available)
            j += ", \"build_ms\": " + number(e.build_ms, 0) + ", \"upload_ms\": " + number(e.upload_ms, 0);
        if (e.open) j += ", \"open\": true";
        j += std::string(", \"verdict\": \"") + e.verdict + "\"}";
    }
    j += s.timeline.empty() ? "],\n" : "\n  ],\n";
    j += drops_json(s);
    j += "  \"minutes\": [";
    for (size_t i = 0; i < s.minutes.size(); ++i) {
        const Minute &m = s.minutes[i];
        // The minute's phase (where it spent the most time; match_s when it was partly in a match) and map.
        double in_phases = 0;
        for (double p : m.phase_s) in_phases += p;
        const double match_s = m.phase_s[MAG_SESSION_PHASE_MATCH];
        const bool mixed = match_s >= 0.5 && in_phases - match_s >= 0.5;
        j += std::string(i ? ",\n    " : "\n    ") + "{\"minute\": " + number(m.index) + ", \"phase\": \"" + phase_name(m.phase()) + "\"" +
             (mixed ? ", \"match_s\": " + number(match_s, 0) : std::string()) +
             map_json(s, m.map) + ", \"frames\": " + number(m.frames) +
             ", \"guest_flips\": " + number(m.guest_flips) + ", \"presents\": " + number(m.presents) +
             ", \"fps\": " + number(m.seconds > 0 ? double(m.frames) / m.seconds : 0.0, 1) +
             ", \"p50_ms\": " + number(m.p50_ms, 1) + ", \"p95_ms\": " + number(m.p95_ms, 1) + ", \"p99_ms\": " + number(m.p99_ms, 1) +
             ", \"max_ms\": " + number(m.max_ms, 1) + ", \"over_50ms\": " + number(m.over_50ms) +
             ", \"over_100ms\": " + number(m.over_100ms);
        if (m.net.any) {
            j += ", \"net\": {\"in\": " + number(m.net.in.packets) + ", \"out\": " + number(m.net.out.packets) +
                 ", \"in_bytes\": " + number(m.net.in.bytes) + ", \"out_bytes\": " + number(m.net.out.bytes) +
                 ", \"stream\": " + (m.net.stream ? "true" : "false") + ", \"longest_gap_ms\": " + number(m.net.longest_gap_ms, 0) +
                 ", \"gaps\": " + number(m.net.gap_events);
            if (m.net.rtt_ms > 0) j += ", \"rtt_ms\": " + number(m.net.rtt_ms, 1);
            if (m.net.errors) j += ", \"errors\": " + number(m.net.errors);
            if (m.net.send_blocked) j += ", \"send_blocked\": " + number(m.net.send_blocked);
            if (m.net.side_gap_ms >= minute_gap_ms) j += ", \"side_gap_ms\": " + number(m.net.side_gap_ms, 0);
            j += "}";
        }
        // Compact, and only for a minute that built or uploaded something: the series must stay
        // within the report's metrics budget (player_reports.h).
        if (s.builds.available && (m.builds.built() || m.builds.uploads))
            j += ", \"builds\": {\"build_ms\": " + number(m.builds.build_ms(), 0) + ", \"shaders\": " + number(m.builds.translations) +
                 ", \"pipelines\": " + number(m.builds.pipelines) + ", \"upload_ms\": " + number(m.builds.upload_ms(), 0) +
                 ", \"uploads\": " + number(m.builds.uploads) + ", \"slow_with_builds\": " + number(m.slow_with_builds) +
                 (s.builds.version >= 2 && m.builds.uploads
                      ? ", \"upload_mb\": " + number(double(m.builds.upload_bytes) / 1048576.0, 1) + upload_detail_json(m.builds, true)
                      : std::string()) + "}";
        if (m.host.seen) j += host_json(m.host, true);
        if (m.threads.seen) j += threads_json(m.threads);
        if (m.walker.seen) {
            j += ", \"walker\": {";
            for (int k = 0; k < MAG_WALKER_STATE_COUNT; ++k)
                j += std::string(k ? ", " : "") + "\"" + walker_state_name(k) + "\": " + number(m.walker.pct[size_t(k)], 1);
            j += ", \"marks\": " + number(m.walker.marks) + "}";
        }
        // The GPU: every wait for a free recording slot (Vulkan), for uploads or any other work.
        if (s.builds.available && s.builds.version >= 2 && m.builds.slot_waits)
            j += ", \"gpu_wait\": {\"n\": " + number(m.builds.slot_waits) + ", \"ms\": " + number(m.builds.slot_wait_ms(), 1) + "}";
        // The audio counters' change, only for a minute with trouble (the session's "audio" says
        // whether they were reported at all).
        if (minute_audio_trouble(m)) {
            j += ", \"audio\": {";
            for (int k = MAG_SESSION_AUDIO_UNDERRUNS; k < MAG_SESSION_AUDIO_COUNTER_COUNT; ++k)
                j += std::string(k == MAG_SESSION_AUDIO_UNDERRUNS ? "" : ", ") + "\"" + audio_counter_name(k) + "\": " + number(m.audio[k]);
            j += "}";
        }
        j += std::string(", \"verdict\": \"") + minute_verdict(m) + "\"}";
    }
    j += s.minutes.empty() ? "],\n" : "\n  ],\n";
    j += "  \"audio\": {\"available\": " + std::string(s.audio_seen ? "true" : "false");
    if (s.audio_seen) {
        j += ", \"backend\": " + word(s.audio_backend);
        for (int c = 0; c < MAG_SESSION_AUDIO_COUNTER_COUNT; ++c)
            j += std::string(", \"") + audio_counter_name(c) + "\": " + number(s.audio[c]);
        // Drift: frames the audio clock consumed minus what the wall clock expects at its rate.
        const double expected = s.audio_clock_seconds * double(s.audio_rate);
        const double drift = double(s.audio_clock_frames) - expected;
        j += ", \"clock_seconds\": " + number(s.audio_clock_seconds, 1);
        j += ", \"drift_ms\": " + number(drift * 1000.0 / double(s.audio_rate), 1);
        j += ", \"drift_ppm\": " + number(expected > 0 ? drift / expected * 1e6 : 0.0, 1);
    }
    j += "}\n}\n";
    return j;
}
}  // namespace mag::session

// ---- The process-wide monitor ----
namespace {
using namespace mag::session;
constexpr int write_seconds = 10;  // MAG_SESSION_WRITE_SECONDS: how stale a crashed session's summary can be

uint64_t now_ns() {
    return uint64_t(std::chrono::duration_cast<std::chrono::nanoseconds>(
                        std::chrono::steady_clock::now().time_since_epoch()).count());
}

Monitor *g_monitor = nullptr;   // set once, never freed: other threads may still present at exit
std::atomic<bool> g_started{false}, g_finished{false};
std::mutex g_write;
std::string g_role;
std::filesystem::path g_file;
int64_t g_started_unix = 0;

void poll_audio() {
#ifdef MAG_SESSION_AUDIO_HOST_STATS
    struct ps3recomp_audio_host_stats stats;
    std::memset(&stats, 0, sizeof stats);
    if (ps3recomp_audio_host_stats(&stats) != 0) return;
    const uint64_t counters[MAG_SESSION_AUDIO_COUNTER_COUNT] = {stats.periods, stats.underruns, stats.starved_frames,
                                                                 stats.late_periods, stats.dropped_periods, stats.device_errors};
    std::string backend(stats.backend, strnlen(stats.backend, sizeof stats.backend));
    g_monitor->audio(counters, stats.clock_frames, double(stats.clock_ns) / 1e9, stats.sample_rate, backend);
#endif
}

#ifdef MAG_SESSION_RSX_BUILD_STATS
Builds read_builds(struct ps3recomp_rsx_build_stats &st) {
    std::memset(&st, 0, sizeof st);
    ps3recomp_rsx_build_stats(&st);
    Builds b;
    b.programs = st.programs; b.program_ns = st.program_ns;
    b.translations = st.shader_translations; b.translation_ns = st.shader_translation_ns;
    b.pipelines = st.pipelines; b.pipeline_ns = st.pipeline_ns;
    b.cache_saves = st.pipeline_cache_saves; b.cache_save_ns = st.pipeline_cache_save_ns;
    b.uploads = st.texture_uploads; b.upload_ns = st.texture_upload_ns;
    b.upload_bytes = st.texture_upload_bytes; b.slow_uploads = st.slow_texture_uploads;
    b.shader_memory_hits = st.shader_memory_hits; b.shader_disk_hits = st.shader_disk_hits;
#if PS3RECOMP_RSX_BUILD_STATS_VERSION >= 2
    if (st.version >= 2) {
        b.uploads_new = st.texture_upload_new; b.new_bytes = st.texture_upload_new_bytes;
        b.uploads_changed = st.texture_upload_changed; b.changed_bytes = st.texture_upload_changed_bytes;
        b.in_place = st.texture_upload_in_place; b.evictions = st.texture_evictions;
        for (size_t i = 0; i < 4; ++i) { b.size_n[i] = st.texture_upload_size_n[i]; b.size_bytes[i] = st.texture_upload_size_bytes[i]; }
        b.upload_wait_ns = st.texture_upload_wait_ns;
        b.slot_waits = st.gpu_slot_waits; b.slot_wait_ns = st.gpu_slot_wait_ns;
    }
#endif
    return b;
}
#endif

// The runtime's build counters and facts, with the audio counters.
void poll_builds() {
#ifdef MAG_SESSION_RSX_BUILD_STATS
    struct ps3recomp_rsx_build_stats st;
    BuildInfo info;
    info.totals = read_builds(st);
    info.available = st.version >= 1;
    // What this build reads: the runtime may be newer than the header it was built against.
    info.version = std::min<unsigned>(st.version, PS3RECOMP_RSX_BUILD_STATS_VERSION);
    info.backend.assign(st.backend, strnlen(st.backend, sizeof st.backend));
    info.spirv_disk_cache = (st.flags & RSX_BUILD_FLAG_SPIRV_DISK_CACHE) != 0;
    info.vk_pipeline_cache = (st.flags & RSX_BUILD_FLAG_VK_PIPELINE_CACHE) != 0;
    info.pipeline_cache_loaded_bytes = st.pipeline_cache_loaded_bytes;
    info.pipeline_worst_ns = st.pipeline_worst_ns;
    g_monitor->build_info(info);
#endif
}

#ifdef MAG_SESSION_FS_OBSERVER
// The runtime's file observer: on the guest thread that opened the file. Only a map's archive
// takes the monitor's lock.
void on_file_open(const struct ps3recomp_fs_event *event) {
    Monitor *m = g_monitor;
    if (!m || !event || event->version < 1 || event->kind != PS3RECOMP_FS_OPEN || event->fd < 0 || !event->path) return;
    m->file_opened(event->path, now_ns());
}
#endif

#ifdef MAG_SESSION_NET_OBSERVER
// The runtime's socket observer: runs on the guest thread that made the call, so it only copies
// the event into the monitor's counters.
void on_socket_call(const struct ps3recomp_net_event *event) {
    Monitor *m = g_monitor;
    if (!m || !event || event->version < 1) return;
    net::Event e;
    e.kind = net::Kind(event->kind);
    e.socket = event->socket;
    e.transport = event->transport == PS3RECOMP_NET_STREAM ? net::Transport::Stream
                  : event->transport == PS3RECOMP_NET_DATAGRAM ? net::Transport::Datagram : net::Transport::Unknown;
    e.host_socket = event->host_socket;
    std::memcpy(e.address.data(), event->peer_addr, 4);
    e.port = event->peer_port;
    e.bytes = event->bytes;
    e.error = event->error;
    e.elapsed_ns = event->elapsed_ns;
    if (event->kind < PS3RECOMP_NET_CONNECT || event->kind > PS3RECOMP_NET_RECV) return;
    m->net_event(e, now_ns());
}
#endif

// The threads the monitor follows: registered on themselves, read by the summary writer.
machine::ThreadClock g_thread_clocks[MAG_SESSION_THREAD_COUNT];
std::atomic<bool> g_thread_registered[MAG_SESSION_THREAD_COUNT] = {};
std::atomic<GuestProbe> g_guest_probe{nullptr};
std::atomic<SecondHook> g_second_hook{nullptr};

// The threads' CPU time, once a second, outside the monitor's lock.
void read_threads(ThreadSample &t) {
    if (g_thread_registered[MAG_SESSION_THREAD_WALKER].load(std::memory_order_acquire))
        t.walker_known = machine::thread_cpu_ns(g_thread_clocks[MAG_SESSION_THREAD_WALKER], t.walker_ns);
    if (g_thread_registered[MAG_SESSION_THREAD_PPU_MAIN].load(std::memory_order_acquire))
        t.main_known = machine::thread_cpu_ns(g_thread_clocks[MAG_SESSION_THREAD_PPU_MAIN], t.main_ns);
    if (GuestProbe probe = g_guest_probe.load(std::memory_order_acquire)) t.guests = probe();
}

// The open TCP connections' round-trip times, once a second.
void poll_network() {
    for (const auto &[endpoint, socket] : g_monitor->network().tcp_connections())
        g_monitor->network().round_trip(endpoint, net::tcp_round_trip_ms(socket));
}

void write_summary(const char *ending) {
    if (g_file.empty()) return;
    std::lock_guard<std::mutex> lock(g_write);
    poll_audio();
    poll_builds();
    Snapshot s = g_monitor->snapshot(now_ns());
    s.role = g_role;
    if (ending) s.ending = ending;
    s.started_unix = g_started_unix;
    s.updated_unix = int64_t(std::time(nullptr));
    if (ending && s.pending_ms >= frozen_seconds * 1000.0)
        std::fprintf(stderr, "[mag session] no frame for %.1f s before the session ended (%s)\n", s.pending_ms / 1000.0, phase_name(s.phase));
    const std::string text = summary_json(s);
    std::filesystem::path temporary = g_file;
    temporary += ".tmp";
    if (FILE *f = std::fopen(temporary.string().c_str(), "wb")) {
        const bool ok = std::fwrite(text.data(), 1, text.size(), f) == text.size();
        if (std::fclose(f) == 0 && ok) {
            std::error_code error;
            std::filesystem::rename(temporary, g_file, error);  // replaces the previous summary
        }
    }
}

void writer() {
    for (uint64_t second = 1;; ++second) {
        std::this_thread::sleep_for(std::chrono::seconds(1));
        if (g_finished.load()) return;
        poll_network();
        machine::Sample host;
        machine::sample(host);  // the computer's CPU, read outside the lock
        ThreadSample threads;
        read_threads(threads);  // and the threads'
        {
            std::lock_guard<std::mutex> lock(g_write);
            poll_audio();
            const uint64_t now = now_ns();
            g_monitor->host_cpu(host, now);
            if (threads.walker_known || threads.main_known || !threads.guests.empty()) g_monitor->threads(threads, now);
            poll_builds();  // a few relaxed loads: map loads' first-use work, to the second
            g_monitor->tick(now);  // the frame-rate window of this second, for the drop detector
        }
        if (SecondHook hook = g_second_hook.load(std::memory_order_acquire)) hook(g_monitor->match_view(now_ns()));
        if (second % write_seconds == 0) write_summary(nullptr);
    }
}

// The slow-frame watcher: every state_watch_us, whether the frame due now has been due for
// state_look_us; if so, one look at what each guest thread and the walker are doing. Nothing
// else, so it costs a wake-up and a load while frames come.
void watcher() {
    for (;;) {
        std::this_thread::sleep_for(std::chrono::microseconds(state_watch_us));
        if (g_finished.load()) return;
        const uint64_t now = now_ns();
        if (!g_monitor->look_due(now)) continue;
        std::vector<GuestThread> guests;
        if (GuestProbe probe = g_guest_probe.load(std::memory_order_acquire)) guests = probe();
        g_monitor->look(guests, now);
    }
}

void finish_at_exit() { mag_session_monitor_finish("exit"); }
}  // namespace

extern "C" void mag_session_monitor_start(const char *role) {
    if (g_started.exchange(true)) return;
    g_monitor = new Monitor(now_ns());
    g_role = role && *role ? role : "game";
    g_started_unix = int64_t(std::time(nullptr));
    g_monitor->set_default_phase(g_role == "launcher" ? MAG_SESSION_PHASE_FRONTEND : MAG_SESSION_PHASE_MENU);
    g_monitor->set_drop_config(drop_config([](const char *name) -> const char * { return std::getenv(name); }));
    const char *dir = std::getenv("MAG_SESSION_DIR");
    if (!dir || !*dir) return;
    std::error_code error;
    if (!std::filesystem::is_directory(dir, error)) return;
    std::string name;
    for (char c : g_role.substr(0, 32)) name += std::isalnum((unsigned char)c) ? c : '-';
    g_file = std::filesystem::path(dir) / ("session-" + name + ".json");
#ifdef MAG_SESSION_NET_OBSERVER
    // Network health, while a summary is written; MAG_SESSION_NETWORK=0 leaves the observer off.
    const char *network = std::getenv("MAG_SESSION_NETWORK");
    if (!network || std::strcmp(network, "0") != 0) {
        g_monitor->network().set_available();
        ps3recomp_net_set_observer(on_socket_call);
    }
#endif
#ifdef MAG_SESSION_FS_OBSERVER
    // Match context (the map), while a summary is written.
    g_monitor->set_files_seen();
    ps3recomp_fs_set_observer(on_file_open);
#endif
    std::atexit(finish_at_exit);
    write_summary(nullptr);
    std::thread(writer).detach();
    // What a slow frame was doing (MAG_SESSION_STATES=0 leaves the watcher off).
    const char *states = std::getenv("MAG_SESSION_STATES");
    if (!states || std::strcmp(states, "0") != 0) {
        g_monitor->set_states_watched();
        std::thread(watcher).detach();
    }
}

extern "C" void mag_session_frame_presented(uint64_t guest_flips) {
    Monitor *m = g_monitor;
    if (!m || !m->presented(guest_flips)) return;
#ifdef MAG_SESSION_RSX_BUILD_STATS
    // A few relaxed loads: what the renderer built while this frame was being made.
    struct ps3recomp_rsx_build_stats st;
    const Builds builds = read_builds(st);
    m->frame(now_ns(), &builds);
#else
    m->frame(now_ns());
#endif
}

extern "C" void mag_session_set_phase(enum MagSessionPhase phase) {
    if (Monitor *m = g_monitor) m->set_phase(phase, now_ns());
}

extern "C" void mag_session_match_ended(void) {
    if (Monitor *m = g_monitor) m->match_ended(now_ns());
}

extern "C" void mag_session_monitor_finish(const char *ending) {
    if (!g_monitor || g_finished.exchange(true)) return;
    write_summary(ending && *ending ? ending : "exit");
}

extern "C" uint64_t mag_session_now_ns(void) { return now_ns(); }

extern "C" double mag_session_seconds(void) {
    const Monitor *m = g_monitor;
    return m ? m->seconds(now_ns()) : 0.0;
}

extern "C" int mag_session_network_tcp(unsigned long long *connects, unsigned long long *received) {
    uint64_t tried = 0, bytes = 0;
    Monitor *m = g_monitor;
    const bool known = m && m->network().tcp_totals(tried, bytes);
    *connects = known ? tried : 0;
    *received = known ? bytes : 0;
    return known ? 1 : 0;
}

std::string mag::session::network_status() {
    Monitor *m = g_monitor;
    return m ? m->network().status(now_ns()) : std::string();
}

extern "C" uint64_t mag_session_last_frame_ns(void) {
    const Monitor *m = g_monitor;
    return m ? m->last_frame_ns() : 0;
}

extern "C" int mag_session_loading(void) {
    const Monitor *m = g_monitor;
    return m && m->loading(now_ns());
}

extern "C" int mag_session_in_match(void) {
    const Monitor *m = g_monitor;
    return m && m->phase() == MAG_SESSION_PHASE_MATCH;
}

void mag::session::set_second_hook(SecondHook hook) { g_second_hook.store(hook, std::memory_order_release); }

void mag::session::record_level_problem(const LevelProblem &problem) {
    if (Monitor *m = g_monitor) m->level_problem(problem, now_ns());
}

void mag::session::record_level_ready_late() {
    if (Monitor *m = g_monitor) m->level_ready_late(now_ns());
}

void mag::session::set_guest_probe(GuestProbe probe) { g_guest_probe.store(probe, std::memory_order_release); }

extern "C" void mag_session_register_thread(enum MagSessionThread which) {
    const int w = int(which);
    if (w < 0 || w >= MAG_SESSION_THREAD_COUNT || g_thread_registered[w].load(std::memory_order_acquire)) return;
    g_thread_clocks[w] = machine::this_thread_clock();
    if (g_thread_clocks[w].ok) g_thread_registered[w].store(true, std::memory_order_release);
}

extern "C" void mag_session_walker(enum MagWalkerState state) {
    if (Monitor *m = g_monitor) m->walker(state, now_ns());
}

extern "C" void mag_session_set_display(double refresh_hz, int vsync, int present_thread) {
    if (Monitor *m = g_monitor) m->set_display(refresh_hz, vsync, present_thread);
}
