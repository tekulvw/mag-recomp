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
inline void mark_refused_sign_in(const std::filesystem::path &ticket_file, const std::string &screen) {
    std::ofstream(refused_sign_in_marker(ticket_file)) << screen << "\n";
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
// When the game server refuses the launcher's sign-in, the launcher gets a sign-in result with an
// error code, shows its "sign-in failed" message and signs in again, as often as it is refused. The
// runtime has no dialog to show that message in: it answers it OK at once, so a refused player only
// saw a launcher that never got anywhere. The launcher hooks (stubs.cpp, v212_launcher_hooks.cpp)
// count refusals since the last accepted sign-in, and after `limit` in a row they stop the launch
// with a note for the player instead. MAG_SIGN_IN_ATTEMPTS sets the limit (default 3); 0 keeps the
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
class SignInAttempts {
public:
    explicit SignInAttempts(unsigned limit) : limit_(limit) {}
    // A sign-in result from the launcher: event 1 with a non-zero error is a refusal, event 2 an
    // accepted sign-in; anything else changes nothing. True when this refusal is the last one
    // allowed: stop the launch now.
    bool result(unsigned event, unsigned error) {
        if (event == 2) { refused_ = 0; return false; }
        if (event != 1 || !error) return false;
        last_error_ = error;
        ++refused_;
        return limit_ && refused_ >= limit_;
    }
    unsigned refused() const { return refused_; }
    unsigned last_error() const { return last_error_; }
private:
    unsigned limit_, refused_ = 0, last_error_ = 0;
};
// What the player is told. `ticket_profile`: the sign-in presented a portal ticket.
inline std::string sign_in_stopped_notice(bool ticket_profile, unsigned refused, unsigned error) {
    char code[16];
    std::snprintf(code, sizeof code, "%08X", error);
    const std::string head = "The game server refused MAG's sign-in " + std::to_string(refused) + (refused == 1 ? " time" : " times") +
                             " (error " + code + "), so MAG stopped instead of trying again. ";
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
// which is written only when no note is there by then.
inline void leave_sign_in_stopped_notice(const std::filesystem::path &owned, const std::filesystem::path &refill_ticket,
                                         const std::string &text, int wait_ms = 3000) {
    std::error_code code;
    const std::filesystem::path folder = refill_ticket.empty() ? owned : refill_ticket.parent_path();
    if (folder.empty()) return;
    const std::filesystem::path notice = folder / "sign-in-notice.txt";
    if (!refill_ticket.empty()) {
        mark_refused_sign_in(refill_ticket, "launcher sign-in refused");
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
