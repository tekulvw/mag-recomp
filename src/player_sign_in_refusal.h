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
#include <vector>
#ifdef _WIN32
// As <windows.h> declares it, without that header's macros in every user of this one.
extern "C" __declspec(dllimport) int __stdcall AllowSetForegroundWindow(unsigned long process);
#ifdef _MSC_VER
#pragma comment(lib, "user32.lib")
#endif
#endif

namespace mag {
// The process's TCP traffic so far (mag_session_network_tcp in mag_session_monitor.h). Only the
// game's own sockets count, and the launcher opens those to the game server alone.
struct SignInTraffic {
    bool known = false;
    unsigned long long connects = 0, received = 0;  // connections tried, bytes received
};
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
// `kind` tells the refill what to do about the ticket (player_portal.h, RefillPolicy::reuse).
enum class FailedSignIn {
    Refused,     // the server answered and did not let the player in: a fresh ticket may help
    Unanswered,  // the server sent nothing (down, restarting): the ticket is not to blame
    Retry,       // refused, and the launcher tries again by itself: no note
    Stopped,     // the launcher gave up: ask the portal why, whatever was asked before
};
inline void mark_refused_sign_in(const std::filesystem::path &ticket_file, const std::string &screen, const std::string &note = "",
                                 FailedSignIn kind = FailedSignIn::Refused) {
    // Whole at once: the refill may look at any moment.
    const std::filesystem::path marker = refused_sign_in_marker(ticket_file);
    std::filesystem::path partial = marker;
    partial += ".new";
    { std::ofstream(partial, std::ios::binary | std::ios::trunc) << screen << "\n" << note << "\n" << int(kind); }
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
inline FailedSignIn failed_sign_in_kind(const std::filesystem::path &ticket_file) {
    std::ifstream in(refused_sign_in_marker(ticket_file), std::ios::binary);
    std::string line;
    for (int i = 0; i < 3; i++) if (!std::getline(in, line)) return FailedSignIn::Refused;
    return line == "1" ? FailedSignIn::Unanswered : line == "2" ? FailedSignIn::Retry
           : line == "3" ? FailedSignIn::Stopped : FailedSignIn::Refused;
}
// The ticket file a refill keeps filled for this process, or "" (any other sign-in profile).
inline std::string refilled_ticket_file() {
    const char *refill = std::getenv("PS3RECOMP_NP_TICKET_REFILL"), *file = std::getenv("PS3RECOMP_NP_TICKET_FILE");
    return refill && std::string(refill) == "1" && file ? file : "";
}
// The launcher's sign-in was refused (error 12) and it is about to try again: have the refill take
// back the waiting ticket and fetch a fresh one, so the next try does not present the refused one.
// Returns once the refill has seen it, which takes a poll, or after `wait_ms`.
inline void report_refused_try(const std::filesystem::path &ticket_file, int wait_ms = 500) {
    if (ticket_file.empty()) return;
    mark_refused_sign_in(ticket_file, "launcher sign-in refused", "", FailedSignIn::Retry);
    std::error_code code;
    for (int waited = 0; waited < wait_ms && std::filesystem::exists(refused_sign_in_marker(ticket_file), code); waited += 10)
        std::this_thread::sleep_for(std::chrono::milliseconds(10));
}
// The engine leaves this beside the ticket when a sign-in goes through after one it marked: the
// refill then drops the note about the earlier one.
inline std::filesystem::path completed_sign_in_marker(const std::filesystem::path &ticket_file) {
    return ticket_file.parent_path() / "sign-in-completed";
}
// What the player is told when the game server sent nothing at all (`server`: MAG_SERVER_ADDRESS).
inline std::string server_silent_notice(const char *server) {
    return "MAG couldn't reach the game server" + (server && *server ? " " + std::string(server) : std::string()) +
           ". Check your internet connection, or the server may be down. Then start MAG again.";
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
    SignInUnanswered,  // the same, but the server sent nothing since the ticket was taken: marked
    ConnectionLost,  // after the sign-in completed, with no ticket taken since
};
// What one game process has shown since it started (the engine's frontend observer feeds it every
// screen it starts). Not thread-safe: the caller serialises.
class SignInProgress {
public:
    explicit SignInProgress(std::filesystem::path ticket_file)
        : ticket_file_(std::move(ticket_file)), seen_taken_(latest_sign_in_taken(ticket_file_)) {}
    // A screen the game starts. For its error screen ("UI_Error"), says what it followed, and for a
    // refused sign-in leaves the marker for the refill. `traffic` is as of now.
    ErrorScreen screen_started(const std::string &screen, long long window_seconds = 60, const SignInTraffic &traffic = {}) {
        // The counters as of the last screen before the ticket of the sign-in now under way was taken.
        const std::string taken = latest_sign_in_taken(ticket_file_);
        const SignInTraffic before = before_;
        if (taken == seen_taken_ || screen == "UI_Error" || screen_after_sign_in(screen)) { before_ = traffic; seen_taken_ = taken; }
        if (screen != "UI_Error") {
            if (screen_after_sign_in(screen)) {
                if (std::exchange(failed_, false)) std::ofstream(completed_sign_in_marker(ticket_file_)) << screen << "\n";
                completed_ = true;
                completed_after_ = latest_sign_in_taken(ticket_file_);
            }
            return ErrorScreen::None;
        }
        if (completed_ && latest_sign_in_taken(ticket_file_) == completed_after_) return ErrorScreen::ConnectionLost;
        if (!error_follows_sign_in(ticket_file_, window_seconds)) return ErrorScreen::None;
        const bool unanswered = traffic.known && before.known && traffic.received == before.received;
        std::error_code code;
        std::filesystem::remove(completed_sign_in_marker(ticket_file_), code);
        failed_ = true;
        mark_refused_sign_in(ticket_file_, screen, unanswered ? server_silent_notice(std::getenv("MAG_SERVER_ADDRESS")) : "",
                             unanswered ? FailedSignIn::Unanswered : FailedSignIn::Refused);
        return unanswered ? ErrorScreen::SignInUnanswered : ErrorScreen::SignInRefused;
    }
private:
    std::filesystem::path ticket_file_;
    bool completed_ = false;       // a screen after a sign-in was shown
    std::string completed_after_;  // the stamp then: the sign-in it completed
    bool failed_ = false;          // the latest sign-in was marked
    SignInTraffic before_;
    std::string seen_taken_;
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
//   1  no connection could be started, the attempt failed, or a ticket request was still waiting
//      for its answer when the next sign-in asked for another;
//   2  a step took too long: the ticket, the connection or the server's answer;
//   4  the connection is gone: refused, or closed by the server at any point;
//   8  the network went away; only the system's report of a lost link gives it;
//   10 the ticket request failed;
//   12 the server answered the sign-in with "no".
// Only 12 is a refusal. A server that is down and one that drops the connection share 1, 2 and 4,
// and a ticket that never came shares 1 and 2 with both, so two things tell them apart: whether a
// connection was tried in that attempt at all, and whether the server sent anything (every server
// that is up answers the greeting before it looks at the account). Code 8 needs neither. A server
// name that is not found is no case here: the launch looks it up before the game starts and gives
// the game the address, so a computer that is offline fails in a connection it did try.
enum class SignInFailure {
    Refused,      // the server said no, every time
    Unreachable,  // every attempt lost the network, or tried a connection and got not a byte back
    Unclear,      // anything else: mixed causes, a connection lost half-way, none tried, or no counters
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
        if (event == 2) {
            failed_ = refused_ = unreachable_ = 0;
            errors_.clear();
            return false;
        }
        const bool unanswered = traffic.known && traffic.connects != before.connects && traffic.received == before.received;
        if (error == 12) ++refused_;
        else if (error == 8 || (unanswered && (error == 1 || error == 2 || error == 4))) ++unreachable_;
        ++failed_;
        for (auto &[code, times] : errors_)
            if (code == error) { ++times; return limit_ && failed_ >= limit_; }
        errors_.emplace_back(error, 1u);
        return limit_ && failed_ >= limit_;
    }
    unsigned failed() const { return failed_; }
    // Each error code since the last accepted sign-in, in the order they first came, and how often.
    const std::vector<std::pair<unsigned, unsigned>> &errors() const { return errors_; }
    // A cause is only named when every failure since the last accepted sign-in had it.
    SignInFailure why() const {
        return failed_ && refused_ == failed_       ? SignInFailure::Refused
               : failed_ && unreachable_ == failed_ ? SignInFailure::Unreachable
                                                    : SignInFailure::Unclear;
    }
private:
    unsigned limit_, failed_ = 0, refused_ = 0, unreachable_ = 0;
    std::vector<std::pair<unsigned, unsigned>> errors_;
    SignInTraffic traffic_;
};
// What the player is told. `ticket_profile`: the sign-in presented a portal ticket. `server`: the
// address the player set (MAG_SERVER_ADDRESS), or "" when it is not known.
inline std::string sign_in_stopped_notice(const SignInAttempts &attempts, const std::string &server, bool ticket_profile) {
    const unsigned failed = attempts.failed();
    const SignInFailure why = attempts.why();
    // "error 00000004", or with several codes "error 0000000C once, 00000004 twice": no attempt is
    // counted under a code it did not have.
    std::string errors = "error ";
    for (const auto &[error, times] : attempts.errors()) {
        char code[16];
        std::snprintf(code, sizeof code, "%08X", error);
        if (error != attempts.errors().front().first) errors += ", ";
        errors += code;
        if (attempts.errors().size() > 1)
            errors += times == 1 ? " once" : times == 2 ? " twice" : " " + std::to_string(times) + " times";
    }
    const std::string tries = std::to_string(failed) + (failed == 1 ? " try" : " tries");
    const std::string name = server.empty() ? "the game server" : "the game server " + server;
    if (why == SignInFailure::Unreachable)
        return "MAG couldn't reach " + name + " (" + tries + ", " + errors + "), so MAG stopped instead of trying again. "
               "Check your internet connection, or the server may be down. Then start MAG again.";
    if (why == SignInFailure::Unclear)
        return "MAG couldn't finish signing in to " + name + " (" + tries + ", " + errors + "), so MAG stopped instead of trying "
               "again. Check your internet connection, or the server may be having problems: start MAG again in a few minutes. "
               "If it keeps happening, " +
               (ticket_profile ? "check your account on the account portal, or link it again in MAG Settings (Account)."
                               : "the server may accept only players signed in with an account: link your magtest.online account in "
                                 "MAG Settings (Account).");
    const std::string head = "The game server refused MAG's sign-in " + std::to_string(failed) + (failed == 1 ? " time (" : " times (") +
                             errors + "), so MAG stopped instead of trying again. ";
    if (ticket_profile)
        return head + "Restart MAG to sign in again. If it keeps happening, check your account on the account portal, or link it "
                      "again in MAG Settings (Account).";
    return head + "This server may accept only players signed in with an account: link your magtest.online account in MAG "
                  "Settings (Account), then start MAG again.";
}
// Windows gives a new window the keyboard only when the process in front allows it. MAG's setup
// window, the launcher and the engine call this just before they end, so the supervisor's next
// message comes to the front and Enter closes it. It changes nothing when the player is in another
// program.
inline void let_supervisor_come_to_front() {
#ifdef _WIN32
    AllowSetForegroundWindow(static_cast<unsigned long>(-1));  // ASFW_ANY
#endif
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
    let_supervisor_come_to_front();
    const std::filesystem::path notice = folder / "sign-in-notice.txt";
    if (!refill_ticket.empty()) {
        mark_refused_sign_in(refill_ticket, refused ? "launcher sign-in refused" : "launcher sign-in failed", refused ? "" : text,
                             FailedSignIn::Stopped);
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
