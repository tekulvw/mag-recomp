#pragma once
// A sign-in the game server refused (C++17; shared by the game, the portal core and the tests).
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <string>
#include <system_error>
#include <thread>
#include <utility>

namespace mag {
// ---- A sign-in the game server refused ----
// The server's refusal carries no reason, and the game falls through to its connection timeout
// and its generic error screen (UI_Error, "(9:12)"). The engine leaves this marker beside the
// single-use ticket file when that screen follows a ticket sign-in that had not completed
// (SignInProgress below); the ticket refill then asks the portal why (player_portal.h) and keeps
// the note for the player.
inline std::filesystem::path refused_sign_in_marker(const std::filesystem::path &ticket_file) {
    return ticket_file.parent_path() / "sign-in-refused";
}
// Whether an error screen now follows a ticket sign-in: the game took the ticket file within the
// last `window_seconds`. A taken file is refilled at once, so the file was written (or is still
// missing) within the window; a ticket waiting untouched for longer means no sign-in was involved.
inline bool error_follows_sign_in(const std::filesystem::path &ticket_file, long long window_seconds = 60) {
    std::error_code code;
    const auto status = std::filesystem::symlink_status(ticket_file, code);
    if (!std::filesystem::exists(status)) return true;  // taken, and not refilled yet
    const auto written = std::filesystem::last_write_time(ticket_file, code);
    if (code) return false;
    const auto age = std::filesystem::file_time_type::clock::now() - written;
    return age <= std::chrono::seconds(window_seconds);
}
// Leave the marker (best effort); `screen` is what the game showed, for the log.
// `note`, when given, is what the refill tells the player if the portal has nothing against the
// account: the sign-in failed, but the game server is not known to have refused it.
inline void mark_refused_sign_in(const std::filesystem::path &ticket_file, const std::string &screen, const std::string &note = "") {
    // Whole at once: the refill may look at any moment.
    const std::filesystem::path marker = refused_sign_in_marker(ticket_file);
    std::filesystem::path partial = marker;
    partial += ".new";
    { std::ofstream(partial, std::ios::binary | std::ios::trunc) << screen << "\n" << note; }
    std::error_code code;
    std::filesystem::rename(partial, marker, code);
}
// The marker's note ("" for none).
inline std::string refused_sign_in_note(const std::filesystem::path &ticket_file) {
    std::ifstream in(refused_sign_in_marker(ticket_file), std::ios::binary);
    std::string screen, note;
    std::getline(in, screen);
    std::getline(in, note);
    return note;
}

// ---- Whether the sign-in had completed ----
// A connection lost after the sign-in (a server restart, a kick, a network failure) ends on the same
// error screen as a refused one, so the screens before it decide. The ticket refill writes a new
// value to this stamp, beside the ticket, each time the game takes a ticket (player_portal.cpp).
inline std::filesystem::path sign_in_taken_stamp(const std::filesystem::path &ticket_file) {
    return ticket_file.parent_path() / "sign-in-taken";
}
// The stamp's value: which ticket the game took last ("" before any).
inline std::string latest_sign_in_taken(const std::filesystem::path &ticket_file) {
    std::ifstream in(sign_in_taken_stamp(ticket_file));
    std::string value;
    std::getline(in, value);
    return value;
}
// Screens the game shows only once a sign-in went through: its main menu, and the deployment,
// loading, spawn and match screens that follow it. The sign-in screens before them are not.
inline bool screen_after_sign_in(const std::string &screen) {
    static const char *const after[] = {"UI_MainMenu", "UI_Deploy", "UI_Deploy_Load", "UI_Pre_Battle", "UI_Load",
                                        "UI_Load_Training", "UI_Training", "UI_SpawnHud", "UI_HUD_MASTER"};
    for (const char *name : after)
        if (screen == name) return true;
    return screen.rfind("HUD_", 0) == 0;
}
enum class ErrorScreen {
    None,            // not the error screen, or one with no sign-in to blame
    SignInRefused,   // before the sign-in completed, within the window of a ticket sign-in: marked
    ConnectionLost,  // after the sign-in completed, with no ticket taken since
};
// What one game process has shown since it started (the engine's frontend observer feeds it every
// screen it starts). Not thread-safe: the caller serialises.
class SignInProgress {
public:
    explicit SignInProgress(std::filesystem::path ticket_file) : ticket_file_(std::move(ticket_file)) {}
    // A screen the game starts. For its error screen ("UI_Error"), says what it followed, and for a
    // refused sign-in leaves the marker for the refill.
    ErrorScreen screen_started(const std::string &screen, long long window_seconds = 60) {
        if (screen != "UI_Error") {
            if (screen_after_sign_in(screen)) {
                completed_ = true;
                completed_after_ = latest_sign_in_taken(ticket_file_);
            }
            return ErrorScreen::None;
        }
        if (completed_ && latest_sign_in_taken(ticket_file_) == completed_after_) return ErrorScreen::ConnectionLost;
        if (!error_follows_sign_in(ticket_file_, window_seconds)) return ErrorScreen::None;
        mark_refused_sign_in(ticket_file_, screen);
        return ErrorScreen::SignInRefused;
    }
private:
    std::filesystem::path ticket_file_;
    bool completed_ = false;       // a screen after a sign-in was shown
    std::string completed_after_;  // the stamp then: the sign-in it completed
};

// ---- A sign-in the launcher would retry without end ----
// When the launcher's sign-in fails, the launcher gets a sign-in result with an error code, shows
// its "sign-in failed" message and signs in again, as often as it fails. The runtime has no dialog
// to show that message in: it answers it OK at once, so the player only saw a launcher that never
// got anywhere. The launcher hooks (stubs.cpp, v212_launcher_hooks.cpp) count failures since the
// last accepted sign-in, and after `limit` in a row they stop the launch with a note for the
// player instead. MAG_SIGN_IN_ATTEMPTS sets the limit (default 3); 0 keeps the
// game's own endless retry, for a lab that waits for its server to come back.
inline constexpr unsigned default_sign_in_attempts = 3;
inline unsigned sign_in_attempt_limit(const char *value) {
    if (!value || !*value) return default_sign_in_attempts;
    unsigned long limit = 0;
    for (const char *c = value; *c; ++c) {
        if (*c < '0' || *c > '9' || limit > 1000) return default_sign_in_attempts;
        limit = limit * 10 + unsigned(*c - '0');
    }
    return limit > 1000 ? default_sign_in_attempts : unsigned(limit);
}
// The launcher's error codes (the same in v1.0 and 2.12) that say something about the cause:
//   1  no connection could be started (the server's name was not found) or the attempt failed;
//   2  a step took too long: the ticket, the connection or the server's answer;
//   4  the connection is gone: refused, or closed by the server at any point;
//   8  the network cable (the host's network) is disconnected;
//   12 the server answered the sign-in with "no".
// Only 12 is a refusal. A server that is down and one that drops the connection share 1, 2 and 4,
// so what tells them apart is whether the server sent anything at all: every server that is up
// answers the greeting before it looks at the account.
enum class SignInFailure {
    Refused,      // the server said no
    Unreachable,  // no attempt got a single byte back from a server
    Unclear,      // anything else: a connection lost half-way, no ticket, or no socket counters
};
// The process's TCP traffic so far (mag_session_network_tcp in mag_session_monitor.h).
struct SignInTraffic {
    bool known = false;
    unsigned long long connects = 0, received = 0;  // connections tried, bytes received
};
class SignInAttempts {
public:
    explicit SignInAttempts(unsigned limit) : limit_(limit) {}
    // A sign-in result from the launcher: event 1 with a non-zero error is a failure, event 2 an
    // accepted sign-in; anything else changes nothing. `traffic` is as of now. True when this
    // failure is the last one allowed: stop the launch now.
    bool result(unsigned event, unsigned error, const SignInTraffic &traffic = {}) {
        if (event != 2 && (event != 1 || !error)) return false;
        const SignInTraffic before = std::exchange(traffic_, traffic);
        if (event == 2) { failed_ = 0; refused_ = unclear_ = false; return false; }
        const bool tried = traffic.connects != before.connects;
        const bool unanswered = traffic.known && traffic.received == before.received &&
                                (error == 1 || error == 4 || error == 8 || (error == 2 && tried));
        if (error == 12) refused_ = true;
        else if (!unanswered) unclear_ = true;
        last_error_ = error;
        ++failed_;
        return limit_ && failed_ >= limit_;
    }
    unsigned failed() const { return failed_; }
    unsigned last_error() const { return last_error_; }
    // Over every failure since the last accepted sign-in: one refusal decides it, and one unclear
    // failure is enough not to blame the connection.
    SignInFailure why() const {
        return refused_ ? SignInFailure::Refused : unclear_ ? SignInFailure::Unclear : SignInFailure::Unreachable;
    }
private:
    unsigned limit_, failed_ = 0, last_error_ = 0;
    bool refused_ = false, unclear_ = false;
    SignInTraffic traffic_;
};
// What the player is told. `ticket_profile`: the sign-in presented a portal ticket. `server`: the
// address the player set (MAG_SERVER_ADDRESS), or "" when it is not known.
inline std::string sign_in_stopped_notice(SignInFailure why, const std::string &server, bool ticket_profile, unsigned failed,
                                          unsigned error) {
    char code[16];
    std::snprintf(code, sizeof code, "%08X", error);
    const std::string times = std::to_string(failed) + (failed == 1 ? " time" : " times");
    const std::string tries = std::to_string(failed) + (failed == 1 ? " try" : " tries");
    const std::string name = server.empty() ? "the game server" : "the game server " + server;
    if (why == SignInFailure::Unreachable)
        return "MAG couldn't reach " + name + " (" + tries + ", error " + code + "), so MAG stopped instead of trying again. "
               "Check your internet connection, or the server may be down. Then start MAG again.";
    if (why == SignInFailure::Unclear)
        return "MAG couldn't finish signing in to " + name + " (" + tries + ", error " + code + "), so MAG stopped instead of trying "
               "again. Check your internet connection, or the server may be having problems: start MAG again in a few minutes. "
               "If it keeps happening, " +
               (ticket_profile ? "check your account on the account portal, or link it again in MAG Settings (Account)."
                               : "the server may accept only players signed in with an account: link your magtest.online account in "
                                 "MAG Settings (Account).");
    const std::string head = "The game server refused MAG's sign-in " + times + " (error " + code +
                             "), so MAG stopped instead of trying again. ";
    if (ticket_profile)
        return head + "Restart MAG to sign in again. If it keeps happening, check your account on the account portal, or link it "
                      "again in MAG Settings (Account).";
    return head + "This server may accept only players signed in with an account: link your magtest.online account in MAG "
                  "Settings (Account), then start MAG again.";
}
// Leave the note where the supervisors look after the game exits: sign-in-notice.txt in the
// launch's private player folder (MAG_PLAYER_OVERLAY_ROOT), as the ticket refill does
// (player_portal.h). With the single-use ticket refill (`refill_ticket`, the ticket file), this
// first leaves the refused-sign-in marker so the refill asks the portal why, and waits up to
// `wait_ms` for it to do so: its note (link again, a ban and its reason) says more than this one,
// which is written only when no note is there by then. Unless the server `refused` the sign-in, the
// marker carries this note, and the refill uses it when the portal has nothing against the account.
inline void leave_sign_in_stopped_notice(const std::filesystem::path &owned, const std::filesystem::path &refill_ticket,
                                         const std::string &text, bool refused = true, int wait_ms = 3000) {
    std::error_code code;
    const std::filesystem::path folder = refill_ticket.empty() ? owned : refill_ticket.parent_path();
    if (folder.empty()) return;
    const std::filesystem::path notice = folder / "sign-in-notice.txt";
    if (!refill_ticket.empty()) {
        mark_refused_sign_in(refill_ticket, refused ? "launcher sign-in refused" : "launcher sign-in failed", refused ? "" : text);
        for (int waited = 0; waited < wait_ms && std::filesystem::exists(refused_sign_in_marker(refill_ticket), code); waited += 50)
            std::this_thread::sleep_for(std::chrono::milliseconds(50));
        if (std::filesystem::exists(notice, code)) return;
    }
    const std::filesystem::path partial = folder / "sign-in-notice.txt.new";
    { std::ofstream(partial, std::ios::binary | std::ios::trunc) << text << "\n"; }
    std::filesystem::rename(partial, notice, code);
}

// ---- A problem with the game files, found while playing ----
// The same route as the sign-in note, in a file of its own: the ticket refill removes the sign-in
// note whenever a ticket arrives. The supervisors show it once, when the game closes.
inline std::filesystem::path game_notice_path(const std::filesystem::path &owned) { return owned / "game-notice.txt"; }
inline void leave_game_notice(const std::filesystem::path &owned, const std::string &text) {
    std::error_code code;
    std::filesystem::path partial = game_notice_path(owned);
    partial += ".new";
    { std::ofstream(partial, std::ios::binary | std::ios::trunc) << text << "\n"; }
    std::filesystem::rename(partial, game_notice_path(owned), code);
}
// The problem went away while the game ran.
inline void clear_game_notice(const std::filesystem::path &owned) {
    std::error_code code;
    std::filesystem::remove(game_notice_path(owned), code);
}
}
