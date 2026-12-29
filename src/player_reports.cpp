// Performance and error reports (src/player_reports.h).
#include "player_reports.h"
#include "mag_field_of_view.h"
#include "player_gzip.h"
#include "player_report_request.h"
#include <algorithm>
#include <cctype>
#include <cerrno>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <random>
#include <regex>
#include <sstream>
#include <string_view>
#include <system_error>
#include <thread>

#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX  // std::min and std::max, not the Windows macros
#endif
#include <windows.h>
#else
#include <fcntl.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>
#endif
#ifdef __APPLE__
#include <sys/sysctl.h>
#endif
#ifdef __linux__
#include <sys/utsname.h>
#endif

namespace mag::reports {
namespace {
std::string read_file(const fs::path &path, uintmax_t limit) {
    std::error_code code;
    const auto status = fs::symlink_status(path, code);
    if (code || !fs::is_regular_file(status)) return {};
    const uintmax_t size = fs::file_size(path, code);
    if (code || size > limit) return {};
    std::ifstream in(path, std::ios::binary);
    std::ostringstream text;
    text << in.rdbuf();
    return in.fail() && !in.eof() ? std::string() : text.str();
}

std::time_t current(std::time_t now) { return now ? now : std::time(nullptr); }

std::string lower(std::string s) {
    for (auto &c : s) c = char(std::tolower((unsigned char)c));
    return s;
}

std::string clip(const std::string &s, size_t limit) { return s.size() <= limit ? s : s.substr(0, limit) + "..."; }
}  // namespace

// ---- JSON ----
const Json *Json::get(const std::string &key) const {
    if (kind != Kind::Object) return nullptr;
    for (const auto &[name, value] : members)
        if (name == key) return &value;
    return nullptr;
}

double Json::number(double fallback) const {
    if (kind != Kind::Number) return fallback;
    char *end = nullptr;
    const double v = std::strtod(text.c_str(), &end);
    return end && *end == 0 && std::isfinite(v) ? v : fallback;
}

namespace {
struct Parser {
    const std::string &s;
    size_t i = 0;
    void space() { while (i < s.size() && (s[i] == ' ' || s[i] == '\t' || s[i] == '\n' || s[i] == '\r')) ++i; }
    bool literal(const char *word) {
        const size_t n = std::strlen(word);
        if (s.compare(i, n, word)) return false;
        i += n;
        return true;
    }
    static void utf8(std::string &out, unsigned code) {
        if (code < 0x80) out += char(code);
        else if (code < 0x800) { out += char(0xC0 | code >> 6); out += char(0x80 | (code & 0x3F)); }
        else if (code < 0x10000) { out += char(0xE0 | code >> 12); out += char(0x80 | (code >> 6 & 0x3F)); out += char(0x80 | (code & 0x3F)); }
        else { out += char(0xF0 | code >> 18); out += char(0x80 | (code >> 12 & 0x3F)); out += char(0x80 | (code >> 6 & 0x3F)); out += char(0x80 | (code & 0x3F)); }
    }
    bool hex4(unsigned &unit) {
        if (i + 4 > s.size()) return false;
        unit = 0;
        for (int k = 0; k < 4; ++k) {
            const char h = s[i++];
            if (!std::isxdigit((unsigned char)h)) return false;
            unit = unit * 16 + unsigned(std::isdigit((unsigned char)h) ? h - '0' : std::tolower((unsigned char)h) - 'a' + 10);
        }
        return true;
    }
    bool string(std::string &out) {
        if (i >= s.size() || s[i] != '"') return false;
        for (++i; i < s.size();) {
            const char c = s[i++];
            if (c == '"') return true;
            if ((unsigned char)c < 0x20) return false;
            if (c != '\\') { out += c; continue; }
            if (i >= s.size()) return false;
            const char e = s[i++];
            switch (e) {
            case '"': case '\\': case '/': out += e; break;
            case 'b': out += '\b'; break;
            case 'f': out += '\f'; break;
            case 'n': out += '\n'; break;
            case 'r': out += '\r'; break;
            case 't': out += '\t'; break;
            case 'u': {
                unsigned code = 0, low = 0;
                if (!hex4(code) || (code >= 0xDC00 && code < 0xE000)) return false;
                if (code >= 0xD800 && code < 0xDC00) {
                    if (i + 2 > s.size() || s[i] != '\\' || s[i + 1] != 'u') return false;
                    i += 2;
                    if (!hex4(low) || low < 0xDC00 || low >= 0xE000) return false;
                    code = 0x10000 + ((code - 0xD800) << 10) + (low - 0xDC00);
                }
                utf8(out, code);
                break;
            }
            default: return false;
            }
        }
        return false;
    }
    bool number(std::string &out) {
        const size_t start = i;
        if (i < s.size() && s[i] == '-') ++i;
        if (i >= s.size() || !std::isdigit((unsigned char)s[i])) return false;
        if (s[i] == '0') ++i;
        else while (i < s.size() && std::isdigit((unsigned char)s[i])) ++i;
        if (i < s.size() && s[i] == '.') {
            ++i;
            if (i >= s.size() || !std::isdigit((unsigned char)s[i])) return false;
            while (i < s.size() && std::isdigit((unsigned char)s[i])) ++i;
        }
        if (i < s.size() && (s[i] == 'e' || s[i] == 'E')) {
            ++i;
            if (i < s.size() && (s[i] == '+' || s[i] == '-')) ++i;
            if (i >= s.size() || !std::isdigit((unsigned char)s[i])) return false;
            while (i < s.size() && std::isdigit((unsigned char)s[i])) ++i;
        }
        out = s.substr(start, i - start);
        return true;
    }
    bool value(Json &out, int depth) {
        if (depth > 32) return false;
        space();
        if (i >= s.size()) return false;
        const char c = s[i];
        if (c == '{') {
            out.kind = Json::Kind::Object;
            ++i;
            space();
            if (i < s.size() && s[i] == '}') { ++i; return true; }
            for (;;) {
                space();
                std::string key;
                if (!string(key)) return false;
                for (const auto &member : out.members)
                    if (member.name == key) return false;
                space();
                if (i >= s.size() || s[i++] != ':') return false;
                Json item;
                if (!value(item, depth + 1)) return false;
                out.members.push_back({std::move(key), std::move(item)});
                space();
                if (i < s.size() && s[i] == ',') { ++i; continue; }
                if (i < s.size() && s[i] == '}') { ++i; return true; }
                return false;
            }
        }
        if (c == '[') {
            out.kind = Json::Kind::Array;
            ++i;
            space();
            if (i < s.size() && s[i] == ']') { ++i; return true; }
            for (;;) {
                Json item;
                if (!value(item, depth + 1)) return false;
                out.items.push_back(std::move(item));
                space();
                if (i < s.size() && s[i] == ',') { ++i; continue; }
                if (i < s.size() && s[i] == ']') { ++i; return true; }
                return false;
            }
        }
        if (c == '"') { out.kind = Json::Kind::String; return string(out.text); }
        if (literal("true")) { out.kind = Json::Kind::Bool; out.boolean = true; return true; }
        if (literal("false")) { out.kind = Json::Kind::Bool; out.boolean = false; return true; }
        if (literal("null")) { out.kind = Json::Kind::Null; return true; }
        out.kind = Json::Kind::Number;
        return number(out.text);
    }
};
}  // namespace

bool parse_json(const std::string &text, Json &out, size_t limit) {
    if (text.size() > limit) return false;
    Parser parser{text};
    Json value;
    if (!parser.value(value, 0)) return false;
    parser.space();
    if (parser.i != text.size()) return false;
    out = std::move(value);
    return true;
}

std::string quote(const std::string &value) {
    std::string out = "\"";
    for (size_t i = 0; i < value.size();) {
        const unsigned char c = (unsigned char)value[i];
        if (c == 0) { ++i; continue; }  // never NUL (see the header)
        if (c < 0x80) {
            switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (c < 0x20 || c == 0x7F) {
                    char escape[8];
                    std::snprintf(escape, sizeof escape, "\\u%04x", c);
                    out += escape;
                } else out += char(c);
            }
            ++i;
            continue;
        }
        // A well-formed UTF-8 sequence is copied; anything else becomes U+FFFD.
        size_t n = c >= 0xF0 && c < 0xF5 ? 4 : c >= 0xE0 ? 3 : c >= 0xC2 && c < 0xE0 ? 2 : 0;
        bool ok = n && i + n <= value.size();
        for (size_t k = 1; ok && k < n; ++k) ok = ((unsigned char)value[i + k] & 0xC0) == 0x80;
        if (ok && n == 3) {
            const unsigned char d = (unsigned char)value[i + 1];
            ok = !(c == 0xE0 && d < 0xA0) && !(c == 0xED && d >= 0xA0);
        }
        if (ok && n == 4) {
            const unsigned char d = (unsigned char)value[i + 1];
            ok = !(c == 0xF0 && d < 0x90) && !(c == 0xF4 && d >= 0x90);
        }
        if (ok) { out.append(value, i, n); i += n; }
        else { out += "\xEF\xBF\xBD"; ++i; }
    }
    return out + "\"";
}

std::string to_json(const Json &v) {
    switch (v.kind) {
    case Json::Kind::Null: return "null";
    case Json::Kind::Bool: return v.boolean ? "true" : "false";
    case Json::Kind::Number: return v.text;
    case Json::Kind::String: return quote(v.text);
    case Json::Kind::Array: {
        std::string out = "[";
        for (size_t i = 0; i < v.items.size(); ++i) out += (i ? "," : "") + to_json(v.items[i]);
        return out + "]";
    }
    case Json::Kind::Object: {
        std::string out = "{";
        for (size_t i = 0; i < v.members.size(); ++i) out += (i ? "," : "") + quote(v.members[i].name) + ":" + to_json(v.members[i].value);
        return out + "}";
    }
    }
    return "null";
}

// ---- Redaction ----
namespace {
bool token_char(char c) { return std::isalnum((unsigned char)c) || c == '_' || c == '-'; }
bool credential_char(char c) { return std::isalnum((unsigned char)c) || std::strchr("-._~+/=", c); }

// Replace each occurrence of `prefix` (case-insensitive when asked) followed by a run of
// characters `run` accepts (at least `minimum` of them): the prefix and run become `with`.
template <class Accept>
std::string replace_runs(const std::string &text, const std::string &prefix, bool fold, size_t minimum, Accept run,
                         const std::string &with) {
    std::string out;
    const std::string haystack = fold ? lower(text) : text, needle = fold ? lower(prefix) : prefix;
    size_t at = 0;
    for (;;) {
        const size_t found = haystack.find(needle, at);
        if (found == std::string::npos) break;
        size_t end = found + needle.size();
        while (end < text.size() && run(text[end])) ++end;
        if (end - found - needle.size() < minimum) {
            out.append(text, at, found + needle.size() - at);
            at = found + needle.size();
            continue;
        }
        out.append(text, at, found - at);
        out += with;
        at = end;
    }
    out.append(text, at, std::string::npos);
    return out;
}

// Replace a folder path where it is a whole folder name (not the start of a longer one).
std::string replace_folder(const std::string &text, const std::string &folder, bool fold, const std::string &label = "~") {
    if (folder.size() < 2) return text;
    std::string out;
    const std::string haystack = fold ? lower(text) : text, needle = fold ? lower(folder) : folder;
    size_t at = 0;
    for (;;) {
        const size_t found = haystack.find(needle, at);
        if (found == std::string::npos) break;
        const size_t end = found + needle.size();
        if (end < text.size() && (std::isalnum((unsigned char)text[end]) || text[end] == '.' || text[end] == '_' || text[end] == '-')) {
            out.append(text, at, end - at);
            at = end;
            continue;
        }
        out.append(text, at, found - at);
        out += label;
        at = end;
    }
    out.append(text, at, std::string::npos);
    return out;
}

// A folder in each of the ways a log may spell it: as given, with either slash, and with doubled
// backslashes (as a JSON or C string writes a Windows path); longest first.
std::vector<std::string> spellings(const std::string &folder) {
    std::vector<std::string> forms{folder};
    std::string slashes = folder, backslashes = folder, doubled;
    std::replace(slashes.begin(), slashes.end(), '\\', '/');
    std::replace(backslashes.begin(), backslashes.end(), '/', '\\');
    for (char c : backslashes) doubled += c == '\\' ? std::string("\\\\") : std::string(1, c);
    forms.insert(forms.end(), {slashes, backslashes, doubled});
    std::sort(forms.begin(), forms.end(), [](const std::string &a, const std::string &b) { return a.size() > b.size(); });
    forms.erase(std::unique(forms.begin(), forms.end()), forms.end());
    return forms;
}
bool windows_path(const std::string &p) { return p.find('\\') != std::string::npos || (p.size() > 1 && p[1] == ':'); }

// Other profile folders: <base><name>, where the name runs to the next separator.
std::string replace_profiles(const std::string &text, const std::string &base, bool fold, const std::vector<std::string> &keep) {
    std::string out;
    const std::string haystack = fold ? lower(text) : text, needle = fold ? lower(base) : base;
    size_t at = 0;
    for (;;) {
        const size_t found = haystack.find(needle, at);
        if (found == std::string::npos) break;
        size_t end = found + needle.size();
        while (end < text.size() && text[end] != '/' && text[end] != '\\' && text[end] != '"' && text[end] != '\'' &&
               !std::isspace((unsigned char)text[end]) && text[end] != ':' && text[end] != ',' && end - found < needle.size() + 128)
            ++end;
        const std::string name = text.substr(found + needle.size(), end - found - needle.size());
        bool kept = name.empty() || name == "~";
        for (const auto &k : keep) kept = kept || lower(name) == lower(k);
        if (kept) {
            out.append(text, at, end - at);
            at = end;
            continue;
        }
        out.append(text, at, found - at);
        out += "~";
        at = end;
    }
    out.append(text, at, std::string::npos);
    return out;
}
}  // namespace

std::string redact(const std::string &input, const Redaction &r) {
    std::string text = input;
    for (const auto &secret : r.secrets) {
        if (secret.size() < 8) continue;
        std::string out;
        size_t at = 0;
        for (size_t found; (found = text.find(secret, at)) != std::string::npos; at = found + secret.size())
            out.append(text, at, found - at) += "[redacted]";
        text = out + text.substr(at);
    }
    text = replace_runs(text, "mgd_", false, 8, token_char, "mgd_[redacted]");
    text = replace_runs(text, "Bearer ", true, 8, credential_char, "Bearer [redacted]");
    for (const auto &[folder, label] : r.folders)
        if (folder.size() >= 2)
            for (const auto &form : spellings(folder)) text = replace_folder(text, form, windows_path(folder), label);
    for (const auto &home : r.homes)
        if (home.size() >= 2)
            for (const auto &form : spellings(home)) text = replace_folder(text, form, windows_path(home));
    text = replace_profiles(text, "/Users/", false, {"Shared"});
    text = replace_profiles(text, "/home/", false, {});
    static const std::vector<std::string> windows_keep{"Public", "Default", "All Users", "Default User"};
    for (const char *separator : {"\\", "\\\\", "/"}) {
        for (char drive = 'a'; drive <= 'z'; ++drive) {
            const std::string base = std::string(1, drive) + ":" + separator + "users" + separator;
            if (lower(text).find(base) == std::string::npos) continue;
            text = replace_profiles(text, base, true, windows_keep);
        }
    }
    return text;
}

// ---- Triggers ----
const char *trigger_name(Trigger t) {
    switch (t) {
    case Trigger::Crash: return "crash";
    case Trigger::LaunchError: return "launch_error";
    case Trigger::Halt: return "halt";
    case Trigger::SlowFrames: return "slow_frames";
    case Trigger::Audio: return "audio";
    case Trigger::Network: return "network";
    case Trigger::Manual: return "manual";
    case Trigger::UpdateFailed: return "update_failed";
    case Trigger::Sample: return "sample";
    case Trigger::None: break;
    }
    return "none";
}

bool is_halt_exit(long long code) { return code == 87 || code == 88; }

bool is_crash_exit(long long code, const std::string &platform) {
    if (platform == "windows") return code >= 0xC0000000LL && code <= 0xFFFFFFFFLL;
    return code > 128 && code < 128 + 65;
}

namespace {
bool load_summary(const fs::path &path, Json &out) {
    const std::string text = read_file(path, 1u << 20);
    return !text.empty() && parse_json(text, out) && out.kind == Json::Kind::Object;
}

double field(const Json &root, std::initializer_list<const char *> path, double fallback = 0) {
    const Json *at = &root;
    for (const char *key : path) {
        at = at->get(key);
        if (!at) return fallback;
    }
    return at->number(fallback);
}

std::string percent(double share) {
    char text[32];
    std::snprintf(text, sizeof text, "%.1f%%", share * 100);
    return text;
}

// The runtime's halt line, when a log has one.
std::string halt_line(const fs::path &logs) {
    for (const char *name : {"engine.log", "launcher.log", "launcher-2.log", "launcher-3.log", "launcher-4.log"}) {
        const std::string text = read_file(logs / name, 256u << 20);
        for (const char *marker : {"[hle] UNRESOLVED NID", "[ppu] UNRESOLVED syscall"}) {
            size_t at = text.rfind(marker);
            if (at == std::string::npos) continue;
            const size_t end = text.find('\n', at);
            const std::string line = text.substr(at, end == std::string::npos ? std::string::npos : end - at);
            if (std::string(marker).find("NID") == std::string::npos || line.find("halting") != std::string::npos) return clip(line, 300);
        }
    }
    return {};
}

struct Settings {
    bool usable = false, send_reports = true;
    std::string server, portal_url, display_mode = "windowed", anti_aliasing = "off";
    long long width = 1280, height = 720, render_scale = 100;
};

Settings load_settings(const fs::path &path) {
    Settings s;
    std::error_code code;
    if (!fs::exists(fs::symlink_status(path, code))) { s.usable = true; s.server = portal::official_server; return s; }
    Json root;
    if (!parse_json(read_file(path, 65536), root) || root.kind != Json::Kind::Object) return s;
    s.usable = true;
    auto text = [&](const char *key, std::string &target) { if (const Json *v = root.get(key); v && v->kind == Json::Kind::String) target = v->text; };
    auto integer = [&](const char *key, long long &target) { if (const Json *v = root.get(key); v && v->kind == Json::Kind::Number) target = (long long)v->number(); };
    s.server = portal::official_server;
    text("server_address", s.server);
    text("portal_url", s.portal_url);
    text("display_mode", s.display_mode);
    text("anti_aliasing", s.anti_aliasing);
    integer("output_width", s.width);
    integer("output_height", s.height);
    integer("render_scale", s.render_scale);
    // send_reports: on unless the file says false.
    if (const Json *v = root.get("send_reports"); v && v->kind == Json::Kind::Bool) s.send_reports = v->boolean;
    return s;
}

std::string category(Trigger t) {
    if (t == Trigger::Manual) return "manual";
    if (t == Trigger::SlowFrames || t == Trigger::Audio) return "performance";
    if (t == Trigger::Network) return "network";
    if (t == Trigger::Sample) return "sample";
    return "error";
}

// Whether a session with no trigger is a sample: the engine's summary ran long enough to judge,
// and the session's draw falls in the first 1 / sample_one_in.
bool sampled(const Session &s, std::vector<std::string> &reasons) {
    Json summary;
    if (!load_summary(s.logs / "session-engine.json", summary)) return false;
    const Json *frames = summary.get("frames");
    const double count = frames && frames->get("count") ? frames->get("count")->number() : 0;
    const double seconds = frames && frames->get("seconds") ? frames->get("seconds")->number() : 0;
    if (count < double(judge_min_frames) || seconds < judge_min_seconds) return false;
    // MAG_REPORT_SAMPLE=0 never samples, =1 always does (automation and tests).
    const char *forced = std::getenv("MAG_REPORT_SAMPLE");
    if (forced && !std::strcmp(forced, "0")) return false;
    double draw = forced && !std::strcmp(forced, "1") ? 0.0 : s.sample_draw;
    if (draw < 0) {
        std::random_device device;
        draw = std::uniform_real_distribution<double>(0.0, 1.0)(device);
    }
    if (draw >= 1.0 / sample_one_in) return false;
    reasons.push_back("a sample of a session with no problem (one in " + std::to_string(sample_one_in) + ")");
    return true;
}
}  // namespace

Trigger judge_summary(const Json &summary, std::vector<std::string> &reasons) {
    const std::string role = summary.get("role") && summary.get("role")->kind == Json::Kind::String ? summary.get("role")->text : "game";
    Trigger result = Trigger::None;
    const double frames = field(summary, {"frames", "count"}), seconds = field(summary, {"frames", "seconds"});
    if (frames >= double(judge_min_frames) && seconds >= judge_min_seconds) {
        const double over_250 = field(summary, {"frames", "slow", "over_250ms"});
        double slow = 0;  // from the histogram: [bucket low edge in ms, count]
        if (const Json *histogram = summary.get("frames")->get("histogram_ms"); histogram && histogram->kind == Json::Kind::Array)
            for (const Json &bucket : histogram->items)
                if (bucket.items.size() == 2 && bucket.items[0].number() >= slow_frame_ms) slow += bucket.items[1].number();
        if (slow / frames > slow_frame_share) {
            reasons.push_back(role + ": " + percent(slow / frames) + " of frames took " + std::to_string((int)slow_frame_ms) + " ms or more");
            result = Trigger::SlowFrames;
        }
        // Loading (the boot and loading screens) is left out; older summaries have no count of it.
        const double in_play = over_250 - field(summary, {"frames", "loading", "over_250ms"});
        if (in_play >= double(long_frame_count)) {
            reasons.push_back(role + ": " + std::to_string((long long)in_play) + " frames took 250 ms or more outside loading");
            result = Trigger::SlowFrames;
        }
    }
    auto text_of = [](const Json &object, const char *key) {
        const Json *v = object.get(key);
        return v && v->kind == Json::Kind::String ? v->text : std::string();
    };
    // Sustained frame-rate drops in a match (the engine's fps_drops), the worst named.
    if (const Json *drops = summary.get("fps_drops"); drops && drops->get("episodes") && drops->get("episodes")->kind == Json::Kind::Array) {
        int count = 0;
        const Json *worst = nullptr;
        for (const Json &e : drops->get("episodes")->items) {
            if (e.kind != Json::Kind::Object || text_of(e, "phase") != "match") continue;
            ++count;
            if (!worst || field(e, {"lost_frames"}) > field(*worst, {"lost_frames"})) worst = &e;
        }
        if (worst) {
            const double mean = field(*worst, {"mean_fps"}), baseline = field(*worst, {"baseline_fps"});
            reasons.push_back(role + ": FPS fell to " + std::to_string(std::lround(mean)) + " (" +
                              std::to_string(baseline > 0 ? std::lround(100 * mean / baseline) : 0) + "% of " +
                              std::to_string(std::lround(baseline)) + ") for " + std::to_string(std::lround(field(*worst, {"s"}))) +
                              " s in a match" + (count > 1 ? " (" + std::to_string(count) + " drops)" : std::string()));
            result = Trigger::SlowFrames;
        }
    }
    // A freeze: the engine presented no frame for frozen_report_seconds before its summary.
    const double frozen = field(summary, {"frozen", "s"});
    if (role == "engine" && frozen >= frozen_report_seconds) {
        const std::string phase = summary.get("frozen") ? text_of(*summary.get("frozen"), "phase") : std::string();
        reasons.push_back(role + ": no frame for " + std::to_string(std::lround(frozen)) + " s " +
                          (text_of(summary, "state") == "ended" ? "before the session ended" : "at the last summary") +
                          (phase == "match" ? " (frozen in a match)" : phase.empty() ? "" : " (frozen in the " + phase + ")"));
        result = Trigger::SlowFrames;
    }
    // Network gaps: the server went silent during a match while frames kept coming. A silence still
    // open when the summary was written counts only if the session was still in a match then. Gaps
    // outside the game's data flow ("flow": "side", a lobby connection) and the server's silence at
    // a match's end ("match_end") do not count.
    if (const Json *timeline = summary.get("timeline"); timeline && timeline->kind == Json::Kind::Array) {
        auto text = [](const Json &object, const char *key) {
            const Json *v = object.get(key);
            return v && v->kind == Json::Kind::String ? v->text : std::string();
        };
        const bool still_in_match = text(summary, "phase") == "match";
        int gaps = 0;
        double longest = 0;
        for (const Json &event : timeline->items) {
            if (event.kind != Json::Kind::Object || text(event, "kind") != "network" || text(event, "verdict") != "network" ||
                text(event, "phase") != "match" || text(event, "flow") == "side")
                continue;
            if (const Json *end = event.get("match_end"); end && end->kind == Json::Kind::Bool && end->boolean) continue;
            const double length = field(event, {"ms"});
            const Json *open = event.get("open");
            if (length < network_gap_report_ms || (open && open->boolean && !still_in_match)) continue;
            ++gaps;
            longest = std::max(longest, length);
        }
        if (gaps) {
            reasons.push_back(role + ": the game server went silent for " + std::to_string((long long)(longest / 1000)) + " s during a match (" +
                              std::to_string(gaps) + (gaps == 1 ? " gap" : " gaps") + " of 2 s or more while frames kept coming)");
            if (result == Trigger::None) result = Trigger::Network;
        }
    }
    const Json *audio = summary.get("audio");
    if (audio && audio->get("available") && audio->get("available")->boolean) {
        const double clock = field(*audio, {"clock_seconds"}), underruns = field(*audio, {"underruns"});
        const double errors = field(*audio, {"device_errors"}), drift = field(*audio, {"drift_ms"});
        bool problem = false;
        if (underruns >= double(underrun_floor) + clock / underrun_every_seconds) {
            reasons.push_back(role + ": " + std::to_string((long long)underruns) + " audio underruns in " +
                              std::to_string((long long)clock) + " s");
            problem = true;
        }
        if (errors > 0) {
            reasons.push_back(role + ": " + std::to_string((long long)errors) + " audio device errors");
            problem = true;
        }
        // A stall drops the audio backlog, which puts the clock behind by the time dropped: that
        // much of a negative drift is the stall's, not the audio path's.
        double stalls_ms = frozen * 1000;
        if (const Json *hitches = summary.get("hitches"); hitches && hitches->kind == Json::Kind::Array)
            for (const Json &h : hitches->items)
                if (field(h, {"ms"}) >= 1000) stalls_ms += field(h, {"ms"});
        const double dropped_ms = field(*audio, {"dropped_periods"}) * audio_period_frames / audio_rate * 1000;
        const double explained = drift < 0 ? std::min({dropped_ms, stalls_ms, -drift}) : 0, residual = drift + explained;
        if (clock >= judge_min_seconds && std::fabs(residual) >= audio_drift_limit_ms) {
            reasons.push_back(role + ": audio clock drifted " + std::to_string((long long)residual) + " ms" +
                              (explained > 0 ? " beyond its stalls (" + std::to_string((long long)drift) + " ms in all)" : std::string()));
            problem = true;
        }
        if (problem && result == Trigger::None) result = Trigger::Audio;
    }
    // A level that loaded without its ground (the engine's level_problems): the player could not
    // play it, whatever its frames did, so it is named first and outranks the others. The portal
    // accepts a fixed set of triggers; launch_error is its one for files that do not work.
    if (const Json *levels = summary.get("level_problems"); levels && levels->kind == Json::Kind::Array)
        for (const Json &level : levels->items) {
            if (level.kind != Json::Kind::Object) continue;
            // Neutral, unless the check found the file itself wrong: a load can fail with good files.
            // The entry itself, in the metrics, has the rest.
            const Json *damaged = level.get("file_damaged");
            const std::string file = damaged && damaged->boolean
                ? "; its file is damaged or incomplete (" + std::to_string((long long)field(level, {"archive_bytes"})) + " bytes, expected " +
                      std::to_string((long long)field(level, {"archive_expected_bytes"})) + ")" : std::string();
            const std::string archive = text_of(level, "archive"), status = text_of(level, "block_status");
            const double at = field(level, {"at_s"}), ready = field(level, {"ready_s"});
            reasons.insert(reasons.begin(), role + ": the player could not move on " + text_of(level, "map") +
                                                ", its ground was not ready (" + text_of(level, "problem") +
                                                (status.empty() ? "" : ", status " + status) + ")" + file +
                                                (ready > at ? "; it was ready " + std::to_string(std::lround(ready - at)) + " s later" : "") +
                                                (archive.empty() ? "" : ": " + archive));
            result = Trigger::LaunchError;
        }
    return result;
}

Decision decide(const Session &s) {
    Decision d;
    std::error_code code;
    d.manual = fs::is_regular_file(fs::symlink_status(s.logs / "report-requested", code));
    if (d.manual) {
        d.request_id = requested_report_id(s.logs / "report-requested");
        d.user_comment = requested_comment(s.logs / "report-requested");
    }
    const std::string halt = halt_line(s.logs);
    auto exit_reason = [&](const char *phase, long long exit) {
        return std::string(phase) + " exited with code " + std::to_string(exit);
    };
    const bool launcher_failed = !s.player_stop && s.launcher_exit >= 0 && s.launcher_exit != 0 && s.launcher_exit != 90;
    const bool engine_failed = s.engine_exit > 0;
    if ((launcher_failed && is_halt_exit(s.launcher_exit)) || (engine_failed && is_halt_exit(s.engine_exit))) {
        d.trigger = Trigger::Halt;
        d.reasons.push_back(exit_reason(engine_failed ? "the engine" : "the launcher", engine_failed ? s.engine_exit : s.launcher_exit));
        if (!halt.empty()) d.reasons.push_back(halt);
    } else if (launcher_failed || engine_failed) {
        d.trigger = Trigger::Crash;
        if (launcher_failed) d.reasons.push_back(exit_reason("the launcher", s.launcher_exit));
        if (engine_failed) d.reasons.push_back(exit_reason("the engine", s.engine_exit));
    } else if (!s.launch_error.empty() && !s.player_stop) {
        d.trigger = Trigger::LaunchError;
        d.reasons.push_back("the launch stopped with an error");
    } else {
        for (const char *role : {"engine", "launcher"}) {
            Json summary;
            if (!load_summary(s.logs / (std::string("session-") + role + ".json"), summary)) continue;
            const Trigger t = judge_summary(summary, d.reasons);
            // A level without its ground, then slow frames, then network gaps, then audio.
            auto rank = [](Trigger x) { return x == Trigger::LaunchError ? 4 : x == Trigger::SlowFrames ? 3 : x == Trigger::Network ? 2 : x == Trigger::Audio ? 1 : 0; };
            if (rank(t) > rank(d.trigger)) d.trigger = t;
        }
        if (d.trigger == Trigger::None && d.manual) d.trigger = Trigger::Manual;
        if (d.trigger == Trigger::None && sampled(s, d.reasons)) d.trigger = Trigger::Sample;
    }
    return d;
}

// ---- Building the report ----
namespace {
bool valid_id(const std::string &id);
}

std::string requested_report_id(const fs::path &marker) {
    Json request;
    if (!parse_json(read_file(marker, 64u << 10), request) || request.kind != Json::Kind::Object) return {};
    const Json *id = request.get("report_id");
    if (!id || id->kind != Json::Kind::String || !valid_id(id->text)) return {};
    for (char c : id->text)
        if (c >= 'A' && c <= 'F') return {};
    return id->text;
}
std::string requested_comment(const fs::path &marker) {
    Json request;
    if (!parse_json(read_file(marker, 64u << 10), request) || request.kind != Json::Kind::Object) return {};
    const Json *comment = request.get("comment");
    return comment && comment->kind == Json::Kind::String ? clip_report_comment(comment->text) : std::string();
}

std::string utf8_prefix(const std::string &text, size_t bytes) {
    if (text.size() <= bytes) return text;
    size_t end = bytes;
    while (end > 0 && ((unsigned char)text[end] & 0xC0) == 0x80) --end;  // back to a sequence's start
    return text.substr(0, end);
}

std::string new_report_id() {
    std::random_device device;
    std::seed_seq seed{device(), device(), device(), device(),
                       unsigned(std::chrono::steady_clock::now().time_since_epoch().count()),
                       unsigned(std::chrono::system_clock::now().time_since_epoch().count() >> 7)};
    std::mt19937_64 generator(seed);
    unsigned char b[16];
    for (int i = 0; i < 16; i += 8) {
        const uint64_t v = generator();
        std::memcpy(b + i, &v, 8);
    }
    b[6] = (unsigned char)((b[6] & 0x0F) | 0x40);
    b[8] = (unsigned char)((b[8] & 0x3F) | 0x80);
    char text[37];
    std::snprintf(text, sizeof text, "%02x%02x%02x%02x-%02x%02x-%02x%02x-%02x%02x-%02x%02x%02x%02x%02x%02x", b[0], b[1], b[2], b[3],
                  b[4], b[5], b[6], b[7], b[8], b[9], b[10], b[11], b[12], b[13], b[14], b[15]);
    return text;
}

std::string log_tail(const fs::path &path, size_t limit, const Redaction &redaction) {
    std::error_code code;
    if (!fs::is_regular_file(fs::symlink_status(path, code))) return {};
    const uintmax_t size = fs::file_size(path, code);
    if (code) return {};
    std::ifstream in(path, std::ios::binary);
    if (!in) return {};
    const uintmax_t start = size > limit ? size - limit : 0;
    in.seekg(std::streamoff(start));
    std::string text(size_t(size - start), '\0');
    in.read(text.data(), std::streamsize(text.size()));
    text.resize(size_t(in.gcount()));
    if (start) {
        const size_t line = text.find('\n');
        text = line == std::string::npos ? std::string() : text.substr(line + 1);
    }
    return redact(text, redaction);
}

std::string gpu_from_log(const std::string &text) {
    const std::string marker = "[RSX vulkan] using device ";
    const size_t at = text.rfind(marker);
    if (at == std::string::npos) return {};
    const size_t colon = text.find(": ", at + marker.size()), end = text.find('\n', at);
    if (colon == std::string::npos || (end != std::string::npos && colon > end)) return {};
    std::string name = text.substr(colon + 2, end == std::string::npos ? std::string::npos : end - colon - 2);
    while (!name.empty() && (name.back() == '\r' || name.back() == ' ')) name.pop_back();
    return clip(name, 120);
}

namespace {
// The settings file can already describe the next launch. Read the engine's startup
// result instead. The default is silent, so require proof that startup passed the hook.
struct SessionGraphics {
    int fov = 0;
    const char *smoothing = nullptr;
};

SessionGraphics session_graphics(const fs::path &path, std::string_view log) {
    constexpr size_t limit = 1u << 20;
    std::string prefix;
    if (log.empty()) {
        // read_file skips very large logs. Only the beginning matters here.
        std::error_code code;
        if (!fs::is_regular_file(fs::symlink_status(path, code))) return {};
        std::ifstream in(path, std::ios::binary);
        prefix.resize(limit);
        in.read(prefix.data(), std::streamsize(prefix.size()));
        prefix.resize(size_t(in.gcount()));
        log = prefix;
    }
    log = log.substr(0, limit);
    constexpr std::string_view marker = "[mag] Vertical field of view: ";
    SessionGraphics result;
    bool saw_fov = false, saw_smoothing = false;
    bool started = false;
    for (size_t end; (end = log.find('\n')) != std::string_view::npos; log.remove_prefix(end + 1)) {
        auto line = log.substr(0, end);
        if (!line.empty() && line.back() == '\r') line.remove_suffix(1);
        if (line == "=== ps3recomp game runner ===") started = true;
        if (!started) continue;
        if (line.find("[boot] VFS root:") == 0) {
            if (!saw_fov) result.fov = MAG_FOV_DEFAULT;
            if (!saw_smoothing) result.smoothing = "on";
            break;
        }
        if (!saw_fov && line.find(marker) == 0) {
            saw_fov = true;
            result.fov = mag::parse_fov(line.substr(marker.size()));
        }
        if (!saw_smoothing && line.find("[mag] Edge smoothing ") == 0) {
            saw_smoothing = true;
            if (line == "[mag] Edge smoothing disabled" ||
                line == "[mag] Edge smoothing unchanged: expected 1, found 0") result.smoothing = "off";
        }
    }
    return result;
}

std::string receipt(const fs::path &path) {
    Json root;
    if (!parse_json(read_file(path, 65536), root) || root.kind != Json::Kind::Object) return "null";
    Json out;
    out.kind = Json::Kind::Object;
    // Identities only: image names, revisions and SHA-256 digests.
    for (const char *key : {"image_name", "sdk_revision", "binary_sha256", "elf_sha256", "source_receipt_sha256", "original_binary_sha256", "kind"})
        if (const Json *v = root.get(key); v && v->kind == Json::Kind::String && v->text.size() <= 128) out.members.push_back({key, *v});
    return to_json(out);
}

// A summary without its bulkier series, for when the metrics would be too large: the per-minute
// series and the histograms go; the timeline and the endpoints' totals stay.
Json slim(Json summary) {
    summary.members.erase(std::remove_if(summary.members.begin(), summary.members.end(),
                                         [](const auto &m) { return m.name == "minutes"; }),
                          summary.members.end());
    for (auto &m : summary.members)
        if (m.name == "network")
            for (auto &n : m.value.members)
                if (n.name == "endpoints")
                    for (auto &endpoint : n.value.items)
                        endpoint.members.erase(std::remove_if(endpoint.members.begin(), endpoint.members.end(),
                                                              [](const auto &f) { return f.name == "gaps_ms"; }),
                                               endpoint.members.end());
    for (auto &m : summary.members)
        if (m.name == "frames")
            m.value.members.erase(std::remove_if(m.value.members.begin(), m.value.members.end(),
                                                 [](const auto &f) { return f.name == "histogram_ms"; }),
                                  m.value.members.end());
    return summary;
}

// Drops the oldest `count` minutes of the summary with the most, and counts them in its
// "minutes_trimmed". False when no summary has a minute left.
bool trim_minutes(std::vector<std::pair<std::string, Json>> &summaries, size_t count) {
    Json *longest = nullptr;
    for (auto &[role, summary] : summaries) {
        const Json *m = summary.get("minutes");
        if (m && m->kind == Json::Kind::Array && !m->items.empty() &&
            (!longest || m->items.size() > longest->get("minutes")->items.size()))
            longest = &summary;
    }
    if (!longest) return false;
    for (auto &[key, value] : longest->members) {
        if (key != "minutes") continue;
        const size_t n = std::min(count, value.items.size());
        value.items.erase(value.items.begin(), value.items.begin() + std::ptrdiff_t(n));
        auto trimmed = std::find_if(longest->members.begin(), longest->members.end(), [](const auto &m) { return m.name == "minutes_trimmed"; });
        Json total;
        total.kind = Json::Kind::Number;
        total.text = std::to_string((trimmed == longest->members.end() ? 0 : (long long)trimmed->value.number()) + (long long)n);
        if (trimmed == longest->members.end()) longest->members.push_back({"minutes_trimmed", total});
        else trimmed->value = total;
        return true;
    }
    return false;
}

std::string log_name(const std::string &file) {
    std::string name;
    for (char c : lower(file)) name += std::isalnum((unsigned char)c) || c == '.' || c == '_' || c == '-' ? c : '-';
    return name.substr(0, 64);
}
}  // namespace

const char *build_retail_target() {
#ifdef MAG_RETAIL_V212
    return "retail-v2.12";
#else
    return "retail-v1.0";
#endif
}

std::string build_report(const Session &s, const Decision &d, const std::string &report_id) {
    // Update failures have a separate strictly validated metadata-only path below.
    if (d.trigger == Trigger::UpdateFailed) return {};
    const Settings settings = load_settings(s.settings);
    const Redaction &r = s.redaction;
    // client
    std::string engine_log = read_file(s.logs / "engine.log", 256u << 20);
    std::string gpu = gpu_from_log(engine_log);
    const auto graphics = s.retail_target == "retail-v2.12" && s.engine_exit != -1
                              ? session_graphics(s.logs / "engine.log", engine_log) : SessionGraphics{};
    engine_log.clear();
    std::string client = "{\"version\":" + quote(clip(s.version.empty() ? "unknown" : s.version, 60)) + ",\"platform\":" + quote(s.platform) +
                         ",\"retail_target\":" + quote(s.retail_target);
    // Counts go as numbers (cpu_threads, memory_mb); everything else as text.
    auto whole = [](const std::string &v) { return !v.empty() && v.size() <= 15 && v.find_first_not_of("0123456789") == std::string::npos; };
    for (const auto &[key, value] : s.system)
        if (key != "gpu") client += "," + quote(key) + ":" + (whole(value) ? value : quote(clip(redact(value, r), 200)));
    if (gpu.empty() && s.system.count("gpu")) gpu = s.system.at("gpu");
    if (!gpu.empty()) client += ",\"gpu\":" + quote(redact(gpu, r));
    if (!s.backend.empty()) client += ",\"renderer\":" + quote(s.backend);
    client += ",\"server_address\":" + quote(clip(settings.server, 253));
    client += ",\"render\":{\"display_mode\":" + quote(clip(settings.display_mode, 32)) + ",\"output\":" +
              quote(std::to_string(settings.width) + "x" + std::to_string(settings.height)) +
              ",\"render_scale\":" + std::to_string(settings.render_scale) + ",\"anti_aliasing\":" + quote(clip(settings.anti_aliasing, 32));
    if (graphics.smoothing) client += ",\"edge_smoothing\":" + quote(graphics.smoothing);
    if (graphics.fov) client += ",\"vertical_fov_degrees\":" + std::to_string(graphics.fov);
    client += "}";
    // Whether the controls census was recording: the Debug page's switch, a file next to the
    // settings (MAG_CONTROLS_TRACE_FILE in player_settings_text.h; docs/native-controls.md, Census).
    std::error_code no_trace;
    client += std::string(",\"controls_trace\":") +
              (!s.settings.empty() && fs::exists(s.settings.parent_path() / "controls-trace", no_trace) ? "true" : "false");
    client += ",\"build\":{\"launcher\":" + receipt(s.receipts / "launcher.json") + ",\"engine\":" + receipt(s.receipts / "engine.json") + "}}";
    if (client.size() > client_max_bytes)
        client = "{\"version\":" + quote(clip(s.version, 60)) + ",\"platform\":" + quote(s.platform) + ",\"retail_target\":" + quote(s.retail_target) + "}";
    // session
    std::string session = "{\"launch\":" + quote(log_name(s.logs.filename().string())) +
                          ",\"ended_unix\":" + std::to_string((long long)current(s.now)) +
                          ",\"launcher_exit\":" + std::to_string(s.launcher_exit) + ",\"engine_exit\":" + std::to_string(s.engine_exit) +
                          ",\"manual\":" + (d.manual ? "true" : "false") + ",\"send_reports\":" + (settings.send_reports ? "true" : "false");
    std::string reasons;
    for (size_t i = 0; i < d.reasons.size() && i < 8; ++i) reasons += (i ? "," : "") + quote(clip(redact(d.reasons[i], r), 300));
    session += ",\"reasons\":[" + reasons + "]";
    if (!s.launch_error.empty() && !s.player_stop) session += ",\"launch_error\":" + quote(clip(redact(s.launch_error, r), 1000));
    // The player's own words, only in a report the player asked for: redacted like the logs, and
    // cut between code points so the session stays within its limit.
    if (d.manual && !d.user_comment.empty()) {
        const std::string comment = clip_report_comment(redact(d.user_comment, r));
        const std::string key = ",\"user_comment\":", cut = ",\"user_comment_truncated\":true";
        const size_t room = session_max_bytes > session.size() + key.size() + cut.size() + 1 ? session_max_bytes - session.size() - key.size() - cut.size() - 1 : 0;
        std::string kept = comment;
        while (!kept.empty() && quote(kept).size() > room) kept = utf8_prefix(kept, kept.size() - std::max<size_t>(1, (quote(kept).size() - room) / 2));
        if (!kept.empty()) session += key + quote(kept) + (kept.size() < comment.size() ? cut : std::string());
    }
    session += "}";
    if (session.size() > session_max_bytes) session = "{\"launch\":" + quote(log_name(s.logs.filename().string())) + "}";
    // metrics: the session summaries as they are, slimmed when too large
    std::vector<std::pair<std::string, Json>> summaries;
    for (const char *role : {"launcher", "engine"}) {
        Json summary;
        if (load_summary(s.logs / (std::string("session-") + role + ".json"), summary)) summaries.emplace_back(role, std::move(summary));
    }
    auto metrics_of = [&](bool slimmed) {
        std::string m = "{";
        for (size_t i = 0; i < summaries.size(); ++i)
            m += (i ? "," : "") + quote(summaries[i].first) + ":" + to_json(slimmed ? slim(summaries[i].second) : summaries[i].second);
        return m + "}";
    };
    std::string metrics = metrics_of(false);
    // Too large: the oldest minutes go first, ten at a time, so the series keeps its latest part;
    // then the bulkier series go altogether.
    while (metrics.size() > metrics_max_bytes && trim_minutes(summaries, 10)) metrics = metrics_of(false);
    if (metrics.size() > metrics_max_bytes) metrics = metrics_of(true);
    // Two sessions with every list full: the engine's stays, since the game is what it measures.
    if (metrics.size() > metrics_max_bytes && summaries.size() == 2) {
        parse_json("{\"omitted\":\"too large\"}", summaries.front().second);
        metrics = metrics_of(true);
    }
    if (metrics.size() > metrics_max_bytes) metrics = "{\"omitted\":\"too large\"}";
    // logs: tails of each, compressed, the largest halved until all fit
    std::vector<std::string> names = {"engine.log", "launcher.log"};
    for (int attempt = 4; attempt >= 2; --attempt) {
        const std::string retry = "launcher-" + std::to_string(attempt) + ".log";
        std::error_code code;
        if (fs::is_regular_file(fs::symlink_status(s.logs / retry, code))) { names.push_back(retry); break; }
    }
    names.push_back("supervisor.log");
    names.push_back("settings.log");
    struct Blob { std::string name; size_t tail; std::string gz; };
    std::vector<Blob> blobs;
    for (const auto &name : names) {
        if (blobs.size() >= logs_max_count) break;
        std::error_code code;
        if (!fs::is_regular_file(fs::symlink_status(s.logs / name, code))) continue;
        Blob blob{log_name(name), log_tail_bytes, {}};
        blob.gz = gzip_compress(log_tail(s.logs / name, blob.tail, r));
        blobs.push_back(std::move(blob));
    }
    for (int round = 0; round < 64; ++round) {
        size_t total = 0;
        for (const auto &b : blobs) total += b.gz.size();
        if (total <= logs_max_compressed) break;
        auto largest = std::max_element(blobs.begin(), blobs.end(), [](const Blob &a, const Blob &b) { return a.gz.size() < b.gz.size(); });
        largest->tail /= 2;
        auto source = std::find(names.begin(), names.end(), largest->name);
        largest->gz = gzip_compress(largest->tail < 1024 ? std::string() : log_tail(s.logs / *source, largest->tail, r));
    }
    std::string logs = "{";
    for (size_t i = 0; i < blobs.size(); ++i)
        logs += (i ? "," : "") + quote(blobs[i].name) + ":{\"encoding\":\"gzip+base64\",\"data\":" + quote(base64_encode(blobs[i].gz)) + "}";
    logs += "}";
    return "{\"schema_version\":1,\"report_id\":" + quote(report_id) + ",\"trigger\":" + quote(trigger_name(d.trigger)) +
           ",\"client\":" + client + ",\"session\":" + session + ",\"metrics\":" + metrics + ",\"logs\":" + logs + "}";
}

// ---- The queue ----
namespace {
fs::path body_path(const fs::path &queue, const std::string &id) { return queue / (id + ".json"); }
fs::path state_path(const fs::path &queue, const std::string &id) { return queue / (id + ".state"); }

bool valid_id(const std::string &id) {
    if (id.size() != 36) return false;
    for (size_t i = 0; i < id.size(); ++i) {
        const bool dash = i == 8 || i == 13 || i == 18 || i == 23;
        if (dash ? id[i] != '-' : !std::isxdigit((unsigned char)id[i])) return false;
    }
    return true;
}

// <trigger> <attempts> <next attempt (unix seconds)> <created (unix milliseconds, for the order)>
// A fifth field, the 500 replies so far, came later; a state without it has had none.
struct State { std::string trigger; int attempts = 0; long long next = 0, created = 0; int server_errors = 0; };
bool read_state(const fs::path &path, State &out) {
    std::istringstream in(read_file(path, 256));
    if (!(in >> out.trigger >> out.attempts >> out.next >> out.created)) return false;
    if (!(in >> out.server_errors)) out.server_errors = 0;
    return true;
}
bool write_state(const fs::path &path, const State &state) {
    std::string error;
    return portal::write_private_file(path, state.trigger + " " + std::to_string(state.attempts) + " " + std::to_string(state.next) +
                                                " " + std::to_string(state.created) + " " + std::to_string(state.server_errors) + "\n", error);
}
void remove_report(const fs::path &queue, const std::string &id) {
    std::error_code code;
    fs::remove(state_path(queue, id), code);  // the state first: a body without it is incomplete and swept
    fs::remove(body_path(queue, id), code);
}

std::vector<std::pair<Queued, long long>> scan(const fs::path &queue) {
    std::vector<std::pair<Queued, long long>> out;
    std::error_code code;
    if (!fs::is_directory(queue, code)) return out;
    for (const auto &entry : fs::directory_iterator(queue, code)) {
        const fs::path path = entry.path();
        const std::string stem = path.stem().string();
        if (path.extension() != ".json" || !valid_id(stem)) continue;
        State state;
        if (!read_state(state_path(queue, stem), state)) {
            // Incomplete (written without its state): swept once it is a minute old.
            std::error_code age;
            const auto written = fs::last_write_time(path, age);
            if (!age && fs::file_time_type::clock::now() - written > std::chrono::minutes(1)) fs::remove(path, age);
            continue;
        }
        Queued q{stem, state.trigger, state.attempts, state.next, fs::file_size(path, code), state.server_errors};
        out.emplace_back(q, state.created);
    }
    std::sort(out.begin(), out.end(), [](const auto &a, const auto &b) { return a.second != b.second ? a.second < b.second : a.first.report_id < b.first.report_id; });
    return out;
}

// The daily limits: one line per report created, "<unix time> <category>".
fs::path history_path(const fs::path &queue) { return queue / "history"; }
int created_since(const fs::path &queue, const std::string &kind, long long since) {
    std::istringstream in(read_file(history_path(queue), 65536));
    long long when;
    std::string what;
    int count = 0;
    while (in >> when >> what)
        if (when >= since && what == kind) ++count;
    return count;
}
void note_created(const fs::path &queue, const std::string &kind, long long now) {
    std::istringstream in(read_file(history_path(queue), 65536));
    std::string kept;
    long long when;
    std::string what;
    while (in >> when >> what)
        if (when >= now - 86400) kept += std::to_string(when) + " " + what + "\n";
    kept += std::to_string(now) + " " + kind + "\n";
    std::string error;
    portal::write_private_file(history_path(queue), kept, error);
}

bool private_directory(const fs::path &path) {
    std::error_code code;
    if (fs::is_directory(fs::symlink_status(path, code))) return true;
#ifdef _WIN32
    return fs::create_directories(path, code) || fs::is_directory(path, code);
#else
    if (!fs::is_directory(fs::symlink_status(path.parent_path(), code))) fs::create_directories(path.parent_path(), code);
    return ::mkdir(path.c_str(), 0700) == 0 || fs::is_directory(fs::symlink_status(path, code));
#endif
}

// The single-sender lock: a file created exclusively, presumed stale after lock_stale_seconds.
bool lock_queue(const fs::path &queue, long long now) {
    const fs::path lock = queue / "send.lock";
    for (int attempt = 0; attempt < 2; ++attempt) {
#ifdef _WIN32
        HANDLE file = CreateFileW(lock.wstring().c_str(), GENERIC_WRITE, 0, nullptr, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr);
        if (file != INVALID_HANDLE_VALUE) {
            const std::string when = std::to_string(now) + "\n";
            DWORD written = 0;
            WriteFile(file, when.data(), DWORD(when.size()), &written, nullptr);
            CloseHandle(file);
            return true;
        }
#else
        const int fd = ::open(lock.c_str(), O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
        if (fd >= 0) {
            const std::string when = std::to_string(now) + "\n";
            if (::write(fd, when.data(), when.size()) < 0) {}
            ::close(fd);
            return true;
        }
#endif
        std::istringstream in(read_file(lock, 64));
        long long since = 0;
        if (in >> since && now - since < lock_stale_seconds && since <= now) return false;
        std::error_code code;
        fs::remove(lock, code);
    }
    return false;
}
void unlock_queue(const fs::path &queue) {
    std::error_code code;
    fs::remove(queue / "send.lock", code);
}
}  // namespace

std::vector<Queued> queued(const fs::path &queue) {
    std::vector<Queued> out;
    for (auto &entry : scan(queue)) out.push_back(entry.first);
    return out;
}

bool queue_has_work(const fs::path &queue) { return !scan(queue).empty(); }

bool enqueue(const fs::path &queue, const std::string &report_id, Trigger trigger, const std::string &body, std::string &error) {
    if (!valid_id(report_id)) { error = "invalid report id"; return false; }
    if (!private_directory(queue)) { error = "cannot create the report queue"; return false; }
    if (body.size() > queue_max_bytes) { error = "the report is too large"; return false; }
    if (!portal::write_private_file(body_path(queue, report_id), body, error)) return false;
    // Creation order, in milliseconds, strictly after every report already queued.
    long long created = (long long)std::chrono::duration_cast<std::chrono::milliseconds>(
                            std::chrono::system_clock::now().time_since_epoch()).count();
    for (const auto &entry : scan(queue)) created = std::max(created, entry.second + 1);
    if (!write_state(state_path(queue, report_id), State{trigger_name(trigger), 0, 0, created})) {
        remove_report(queue, report_id);
        error = "cannot write the report queue";
        return false;
    }
    // Bound the queue: the oldest reports go first.
    auto entries = scan(queue);
    uintmax_t total = 0;
    for (const auto &e : entries) total += e.first.bytes;
    for (size_t i = 0; i < entries.size() && (entries.size() - i > queue_max_reports || total > queue_max_bytes); ++i) {
        if (entries[i].first.report_id == report_id) continue;
        total -= entries[i].first.bytes;
        remove_report(queue, entries[i].first.report_id);
    }
    return true;
}

Finished finish_session(const Session &s) {
    Finished f;
    const Decision d = decide(s);
    if (d.trigger == Trigger::None) return f;
    const Settings settings = load_settings(s.settings);
    if (!settings.usable) { f.line = "reports: none (the settings file is damaged)"; return f; }
    if (d.trigger != Trigger::Manual && !settings.send_reports && !d.manual) {
        f.line = std::string("reports: off (a ") + trigger_name(d.trigger) + " report was not created)";
        return f;
    }
    portal::Link link;
    bool linked = false;
    std::string error;
    portal::load_link(portal::link_path(s.settings), link, linked, error);
    if (!linked || link.device_token.empty() || link.portal.empty()) {
        f.line = std::string("reports: not linked to an account (a ") + trigger_name(d.trigger) + " report was not created)";
        return f;
    }
    // A manual request with reports off still sends; an automatic trigger alongside it rides along.
    Trigger trigger = d.trigger;
    if (!settings.send_reports && d.manual) trigger = Trigger::Manual;
    const long long now = (long long)current(s.now);
    const std::string kind = category(trigger);
    const int limit = kind == "manual" ? daily_manual_reports
                      : kind == "performance" ? daily_performance_reports
                      : kind == "network" ? daily_network_reports
                      : kind == "sample" ? daily_sample_reports
                                          : daily_error_reports;
    if (created_since(s.queue, kind, now - 86400) >= limit) {
        f.line = std::string("reports: the daily limit for ") + kind + " reports is reached (a " + trigger_name(trigger) + " report was not created)";
        return f;
    }
    Decision chosen = d;
    chosen.trigger = trigger;
    Session session = s;
    session.redaction.secrets.push_back(link.device_token);
    // The id Send report showed the player, so staff can match the report; otherwise a new one.
    const std::string id = d.manual && !d.request_id.empty() ? d.request_id : new_report_id();
    const std::string body = build_report(session, chosen, id);
    if (!enqueue(s.queue, id, trigger, body, error)) { f.line = "reports: could not queue a report: " + error; return f; }
    note_created(s.queue, kind, now);
    f.trigger = trigger;
    f.report_id = id;
    f.line = std::string("reports: queued a ") + trigger_name(trigger) + " report " + id + " (" + std::to_string(body.size() / 1024) + " KiB)";
    return f;
}

namespace {
bool update_member(const Json &object, const char *name, Json::Kind kind) {
    const Json *value = object.get(name);
    return value && value->kind == kind;
}
bool update_choice(const Json &object, const char *name, const std::vector<std::string> &choices) {
    const Json *value = object.get(name);
    return value && value->kind == Json::Kind::String && std::find(choices.begin(), choices.end(), value->text) != choices.end();
}
bool update_version(const Json &object, const char *name) {
    const Json *value = object.get(name);
    static const std::regex pattern("v?[0-9]{1,6}(\\.[0-9]{1,6}){1,3}(-[A-Za-z0-9.]{1,24})?");
    return value && value->kind == Json::Kind::String && value->text.size() <= 60 &&
           (value->text == "unknown" || std::regex_match(value->text, pattern));
}
bool update_integer(const Json &value, long long maximum) {
    return value.kind == Json::Kind::Number && !value.text.empty() &&
           value.text.find_first_not_of("0123456789") == std::string::npos &&
           value.number(-1) >= 0 && value.number(-1) <= double(maximum);
}
bool update_metadata(const std::string &raw, Json &record) {
    if (!parse_json(raw, record, 4096) || record.kind != Json::Kind::Object || record.members.size() != 9) return false;
    const std::vector<std::string> stages = {"validate", "prepare-source", "acquire", "build", "package", "update-swap", "migrate-layout"};
    if (!update_member(record, "schema_version", Json::Kind::Number) || record.get("schema_version")->text != "1" ||
        !update_member(record, "created_at", Json::Kind::Number) || !update_integer(*record.get("created_at"), 4102444800LL) ||
        !update_choice(record, "platform", {"macos", "windows", "linux"}) ||
        !update_version(record, "from_version") || !update_version(record, "to_version") ||
        !update_choice(record, "phase", {"validate", "prepare-source", "acquire", "build", "package", "update-swap", "migrate-layout",
                                        "preflight", "staging", "swapping", "verifying", "keeping", "cleaning", "done", "rolled-back"}) ||
        !update_choice(record, "error_class", {"acl", "disk-space", "locked", "io", "verify", "build", "installer"}) ||
        !update_member(record, "rollback", Json::Kind::Bool) || !update_member(record, "stage_durations_ms", Json::Kind::Object)) return false;
    const Json &durations = *record.get("stage_durations_ms");
    if (durations.members.size() > stages.size()) return false;
    for (const auto &[key, value] : durations.members)
        if (std::find(stages.begin(), stages.end(), key) == stages.end() || !update_integer(value, 86400000)) return false;
    return true;
}
}

Finished consume_update_failure(const Session &s) {
    Finished result;
    // All three supervisors put the reports queue inside the installation root, under home.
    if (s.queue.filename() != "reports" || s.queue.parent_path().filename() != "home") return result;
    const fs::path output = s.queue.parent_path().parent_path();
    const fs::path build = output.parent_path() / (output.filename().string() + "-build");
    const fs::path logs = build / "logs", marker = logs / "update-failure.json";
    std::error_code code;
    for (const auto &path : {output.parent_path(), output, build, logs})
        if (!fs::is_directory(fs::symlink_status(path, code)) || code) return result;
    const auto home_status = fs::symlink_status(s.queue.parent_path(), code);
    if (fs::exists(home_status) && !fs::is_directory(home_status)) return result;
    const std::string raw = read_file(marker, 4096);
    Json record;
    if (!update_metadata(raw, record) || record.get("platform")->text != s.platform) return result;
    const long long now = (long long)current(s.now);
    if (!private_directory(s.queue) || !lock_queue(s.queue, now)) return result;
    struct Unlock { fs::path queue; ~Unlock() { unlock_queue(queue); } } unlock{s.queue};
    // Remove before queueing for at-most-once semantics across supervisors and crashes.
    // A final reread preserves a file another writer changed while the lock was acquired.
    if (read_file(marker, 4096) != raw || !fs::remove(marker, code) || code) return result;
    const long long created = (long long)record.get("created_at")->number();
    if (reports_disabled() || created > now + 300 || now - created > queue_max_age_seconds) return result;
    const Settings settings = load_settings(s.settings);
    if (!settings.usable || !settings.send_reports) return result;
    portal::Link link;
    bool linked = false;
    std::string error;
    portal::load_link(portal::link_path(s.settings), link, linked, error);
    if (!linked || link.device_token.empty() || link.portal.empty()) return result;
    if (created_since(s.queue, "error", now - 86400) >= daily_error_reports) return result;
    const std::string id = new_report_id();
    const std::string version = record.get("to_version")->text == "unknown" ? record.get("from_version")->text : record.get("to_version")->text;
    std::string metadata = "{";
    for (const char *key : {"from_version", "to_version", "phase", "error_class", "stage_durations_ms", "rollback"}) {
        if (metadata.size() > 1) metadata += ",";
        metadata += quote(key) + ":" + to_json(*record.get(key));
    }
    metadata += "}";
    const std::string body = "{\"schema_version\":1,\"report_id\":" + quote(id) + ",\"trigger\":\"update_failed\",\"client\":{\"platform\":" +
        quote(s.platform) + ",\"version\":" + quote(version) + ",\"retail_target\":" + quote(s.retail_target) +
        "},\"session\":{\"update\":" + metadata + "},\"metrics\":{},\"logs\":{}}";
    if (!enqueue(s.queue, id, Trigger::UpdateFailed, body, error)) return result;
    note_created(s.queue, "error", now);
    result.trigger = Trigger::UpdateFailed;
    result.report_id = id;
    result.line = "reports: queued an update_failed report " + id;
    return result;
}

Sent send_queued(portal::Transport &transport, const fs::path &queue, const fs::path &settings_file, std::time_t when) {
    Sent result;
    const long long now = (long long)current(when);
    if (scan(queue).empty()) return result;
    if (!lock_queue(queue, now)) { result.line = "reports: another sender is running"; return result; }
    const Settings settings = load_settings(settings_file);
    portal::Link link;
    bool linked = false;
    std::string error, last;
    portal::load_link(portal::link_path(settings_file), link, linked, error);
    const auto started = std::chrono::steady_clock::now();
    for (auto &[item, created] : scan(queue)) {
        if (created / 1000 < now - queue_max_age_seconds) {  // too old to be useful
            remove_report(queue, item.report_id);
            ++result.dropped;
            last = "expired";
            continue;
        }
        if (settings.usable && !settings.send_reports && item.trigger != "manual") {
            remove_report(queue, item.report_id);
            ++result.dropped;
            last = "off";
            continue;
        }
        if (!linked || link.device_token.empty() || link.portal.empty() || item.next_attempt > now ||
            std::chrono::steady_clock::now() - started > std::chrono::minutes(3)) {
            ++result.kept;
            continue;
        }
        const std::string body = read_file(body_path(queue, item.report_id), queue_max_bytes);
        if (body.empty()) { remove_report(queue, item.report_id); ++result.dropped; continue; }
        const portal::Response reply =
            transport.post(link.portal + "/api/v1/reports", body, {{"Authorization", "Bearer " + link.device_token}});
        last = reply.status ? std::to_string(reply.status) : "no connection";
        State state{item.trigger, item.attempts, item.next_attempt, created, item.server_errors};
        if (reply.status == 200 || reply.status == 201) {
            remove_report(queue, item.report_id);
            ++result.sent;
            continue;
        }
        if (reply.status == 429) {
            state.next = now + (reply.retry_after >= 0 ? reply.retry_after : rate_limited_seconds);
            write_state(state_path(queue, item.report_id), state);
            ++result.kept;
            linked = false;  // keep the rest for later
            continue;
        }
        if (reply.status == 0 || reply.status >= 500) {
            if (reply.status == 500) ++state.server_errors;
            if (++state.attempts >= send_max_attempts || state.server_errors >= server_error_max) {
                remove_report(queue, item.report_id);
                ++result.dropped;
            } else {
                long long delay = retry_first_seconds;
                for (int i = 1; i < state.attempts && delay < retry_max_seconds; ++i) delay *= 2;
                state.next = now + std::min(delay, retry_max_seconds);
                if (reply.status == 503 && reply.retry_after >= 0) state.next = now + reply.retry_after;
                write_state(state_path(queue, item.report_id), state);
                ++result.kept;
            }
            linked = false;  // the portal or the network is down: try the rest next time
            continue;
        }
        // 400, 401, 403, 409, 413 and anything else: this report cannot be sent.
        remove_report(queue, item.report_id);
        ++result.dropped;
        if (reply.status == 401 || reply.status == 403) linked = false;
    }
    unlock_queue(queue);
    result.line = "reports: sent " + std::to_string(result.sent) + ", kept " + std::to_string(result.kept) + ", dropped " +
                  std::to_string(result.dropped) + (last.empty() ? std::string() : " (last reply: " + last + ")");
    return result;
}

// ---- Supervisor plumbing ----
void log_line(const fs::path &logs, const std::string &line) {
    if (line.empty()) return;
    char stamp[32] = "";
    const std::time_t now = std::time(nullptr);
    std::tm utc{};
#ifdef _WIN32
    gmtime_s(&utc, &now);
#else
    gmtime_r(&now, &utc);
#endif
    std::strftime(stamp, sizeof stamp, "%Y-%m-%dT%H:%M:%SZ", &utc);
    std::ofstream out(logs / "supervisor.log", std::ios::binary | std::ios::app);
    out << stamp << " " << line << "\n";
}

bool spawn_sender(const fs::path &self, const fs::path &logs) {
#ifdef _WIN32
    std::wstring command = L"\"" + self.wstring() + L"\" --send-reports \"" + logs.wstring() + L"\"";
    STARTUPINFOW startup{};
    startup.cb = sizeof startup;
    PROCESS_INFORMATION process{};
    if (!CreateProcessW(self.wstring().c_str(), command.data(), nullptr, nullptr, FALSE,
                        DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW, nullptr, nullptr, &startup, &process))
        return false;
    CloseHandle(process.hThread);
    CloseHandle(process.hProcess);
    return true;
#else
    const std::string program = self.string(), folder = logs.string();
    const pid_t first = fork();
    if (first < 0) return false;
    if (first == 0) {
        // A new session, then a grandchild, so the sender is no one's child and no terminal's.
        setsid();
        const pid_t second = fork();
        if (second != 0) _exit(second < 0 ? 1 : 0);
        const int null = ::open("/dev/null", O_RDWR);
        if (null >= 0) { dup2(null, 0); dup2(null, 1); dup2(null, 2); if (null > 2) ::close(null); }
        execl(program.c_str(), program.c_str(), "--send-reports", folder.c_str(), (char *)nullptr);
        _exit(127);
    }
    int status = 0;
    while (waitpid(first, &status, 0) < 0 && errno == EINTR) {}
    return WIFEXITED(status) && WEXITSTATUS(status) == 0;
#endif
}

bool reports_disabled() {
    const char *value = std::getenv("MAG_REPORTS");
    return value && std::strcmp(value, "0") == 0;
}

void start_session(const Session &s, const fs::path &self) {
    try {
        const Finished update = consume_update_failure(s);
        log_line(s.logs, update.line);
        if (reports_disabled() || !queue_has_work(s.queue)) return;
        if (!spawn_sender(self, s.logs)) log_line(s.logs, "reports: could not start the sender");
    } catch (...) {}
}

void end_session(const Session &s, const fs::path &self) {
    try {
        if (reports_disabled()) return;
        std::error_code code;
        if (s.logs.empty() || !fs::is_directory(s.logs, code)) return;
        Session session = s;
        if (session.system.empty()) session.system = system_info();
        const Finished f = finish_session(session);
        log_line(s.logs, f.line);
        if (queue_has_work(s.queue) && !spawn_sender(self, s.logs)) log_line(s.logs, "reports: could not start the sender");
    } catch (...) {}
}

int run_sender(const fs::path &queue, const fs::path &settings, const fs::path &logs) {
    try {
        if (reports_disabled()) return 0;
        auto transport = portal::make_platform_transport();
        if (!transport) return 1;
        const Sent sent = send_queued(*transport, queue, settings);
        std::error_code code;
        if (!sent.line.empty() && fs::is_directory(logs, code)) log_line(logs, sent.line);
        return 0;
    } catch (...) {
        return 1;
    }
}

std::map<std::string, std::string> system_info() {
    std::map<std::string, std::string> info;
    const unsigned threads = std::thread::hardware_concurrency();
    if (threads) info["cpu_threads"] = std::to_string(threads);
#if defined(__APPLE__)
    auto text = [](const char *name) {
        char value[256] = "";
        size_t size = sizeof value;
        return sysctlbyname(name, value, &size, nullptr, 0) == 0 ? std::string(value, strnlen(value, sizeof value)) : std::string();
    };
    info["os"] = "macOS";
    info["os_version"] = text("kern.osproductversion");
    info["cpu"] = text("machdep.cpu.brand_string");
    info["model"] = text("hw.model");
    uint64_t memory = 0;
    size_t size = sizeof memory;
    if (sysctlbyname("hw.memsize", &memory, &size, nullptr, 0) == 0) info["memory_mb"] = std::to_string(memory >> 20);
    if (info["cpu"].rfind("Apple", 0) == 0) info["gpu"] = info["cpu"];  // Apple silicon: the GPU is on the chip
#elif defined(__linux__)
    std::istringstream release(read_file("/etc/os-release", 65536));
    for (std::string line; std::getline(release, line);)
        if (line.rfind("PRETTY_NAME=", 0) == 0) {
            std::string name = line.substr(12);
            if (name.size() >= 2 && name.front() == '"' && name.back() == '"') name = name.substr(1, name.size() - 2);
            info["os"] = name;
        }
    if (!info.count("os")) info["os"] = "Linux";
    utsname uts{};
    if (uname(&uts) == 0) info["os_version"] = uts.release;
    std::ifstream cpuinfo("/proc/cpuinfo");
    for (std::string line; std::getline(cpuinfo, line);)
        if (line.rfind("model name", 0) == 0 && line.find(':') != std::string::npos) {
            info["cpu"] = line.substr(line.find(':') + 2);
            break;
        }
    std::ifstream meminfo("/proc/meminfo");
    for (std::string line; std::getline(meminfo, line);)
        if (line.rfind("MemTotal:", 0) == 0) {
            info["memory_mb"] = std::to_string(std::strtoull(line.c_str() + 9, nullptr, 10) / 1024);
            break;
        }
#elif defined(_WIN32)
    info["os"] = "Windows";
    using RtlGetVersionFn = LONG(WINAPI *)(OSVERSIONINFOW *);
    if (HMODULE ntdll = GetModuleHandleW(L"ntdll.dll"))
        if (auto get = reinterpret_cast<RtlGetVersionFn>(reinterpret_cast<void *>(GetProcAddress(ntdll, "RtlGetVersion")))) {
            OSVERSIONINFOW version{};
            version.dwOSVersionInfoSize = sizeof version;
            if (get(&version) == 0)
                info["os_version"] = std::to_string(version.dwMajorVersion) + "." + std::to_string(version.dwMinorVersion) + "." +
                                     std::to_string(version.dwBuildNumber);
        }
    HKEY key = nullptr;
    if (RegOpenKeyExW(HKEY_LOCAL_MACHINE, L"HARDWARE\\DESCRIPTION\\System\\CentralProcessor\\0", 0, KEY_READ, &key) == ERROR_SUCCESS) {
        wchar_t name[256] = L"";
        DWORD size = sizeof name - sizeof(wchar_t), type = 0;
        if (RegQueryValueExW(key, L"ProcessorNameString", nullptr, &type, reinterpret_cast<LPBYTE>(name), &size) == ERROR_SUCCESS && type == REG_SZ) {
            std::string cpu;
            for (const wchar_t *c = name; *c; ++c) cpu += *c < 128 ? char(*c) : '?';
            while (!cpu.empty() && cpu.back() == ' ') cpu.pop_back();
            info["cpu"] = cpu;
        }
        RegCloseKey(key);
    }
    MEMORYSTATUSEX memory{};
    memory.dwLength = sizeof memory;
    if (GlobalMemoryStatusEx(&memory)) info["memory_mb"] = std::to_string(memory.ullTotalPhys >> 20);
#endif
    for (auto it = info.begin(); it != info.end();) it = it->second.empty() ? info.erase(it) : std::next(it);
    return info;
}
}  // namespace mag::reports
