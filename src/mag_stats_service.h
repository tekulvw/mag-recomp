#pragma once
// The retail 2.12 career statistics service (docs/stats-service.md): the game's finished HTTP
// requests, sent over this computer's own HTTPS instead of the game's.
//
// The 2.12 engine speaks a TLS version no current server accepts. src/v212_stats_hooks.cpp takes
// each request where the engine hands it to its secure connection and gives it to an Exchange
// here; the reply goes back the same way. This file knows nothing about guest memory, so the
// synthetic tests drive it directly.
//
// Rules that hold whatever the game server says:
//  * the host comes from the player's own configuration (resolve_target), in this one place;
//  * only the paths and fields in the table in mag_stats_service.cpp are sent, in a request built
//    from scratch: the game's own headers and every other field stay on this computer;
//  * HTTPS with certificate and host name checks, no redirects, bounded time and size;
//  * the sign-in ticket and the session cookie stay in memory and never appear in a log line.
#include "player_portal.h"
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <deque>
#include <functional>
#include <memory>
#include <mutex>
#include <string>

namespace mag::stats {

// The address a server announces for this service: exactly https://mag-stats.invalid:443/svo/.
// The name is reserved (RFC 2606) and never resolves, so it can only ever mean "use the service of
// the server the player chose"; clients without this code find nothing there.
inline constexpr const char *reserved_host = "mag-stats.invalid";
inline constexpr std::uint16_t reserved_port = 443;
inline constexpr const char *base_path = "/svo/";

// ---- Where requests go ----
struct Target {
    std::string host;  // empty: the service is off
    int port = 443;
    bool lab = false;
    std::string problem;  // why it is off, for the log
    bool usable() const { return !host.empty(); }
};
// `server` is the game server the player chose (MAG_SERVER_ADDRESS): a DNS name; an IP address or a
// name without a dot cannot carry a publicly trusted certificate and turns the service off.
// `lab` is MAG_LAB_STATS_HOST, name[:port], for test servers only: it replaces the host, and
// nothing else. An invalid one turns the service off rather than falling back to `server`.
Target resolve_target(const char *server, const char *lab);

// ---- Requests ----
enum class Kind { SignIn, SignOut, Stats };
struct Request {
    Kind kind = Kind::Stats;
    std::string method, path, query, body;  // path: after base_path; query: rebuilt, allowed fields only
};
enum class Parse { Incomplete, Complete, Refused };
// The engine's HTTP/1.0 request so far. Refused: not one this service sends (`reason` names the
// rule, never the content).
Parse parse_request(const std::string &bytes, Request &out, const char *&reason);

// One session cookie, "name=value", from a Set-Cookie header; empty when it is not a plain one.
std::string session_cookie(const std::string &set_cookie);
// How many cookies a reply sets. macOS joins several headers into one, separated by commas.
int count_cookies(const portal::Headers &headers);

struct Settings {
    Target target;
    std::function<std::unique_ptr<portal::Transport>()> transport = portal::make_platform_transport;
    std::function<void(const std::string &)> log;  // one line per request; no field values
    int request_seconds = 15;   // one HTTPS request
    int exchange_seconds = 25;  // from the game's connection to its reply, waiting included
};

class Service;

// One game connection: bytes in, the reply out. Never blocks on the network.
class Exchange {
public:
    // Without a service (the configured server cannot be used), the exchange fails at once.
    explicit Exchange(std::shared_ptr<Service> service);
    bool usable() const { return service_ != nullptr; }
    ~Exchange();
    Exchange(const Exchange &) = delete;
    Exchange &operator=(const Exchange &) = delete;
    // Takes more of the game's request. False once the request is refused or the exchange is over.
    bool send(const char *data, std::size_t size);
    enum class Read { Pending, Data, End, Failed };
    Read receive(char *out, std::size_t capacity, std::size_t &count);
private:
    friend class Service;
    struct State;
    void gave_up_collecting();
    std::shared_ptr<Service> service_;
    std::shared_ptr<State> state_;
};

// Sends requests one at a time, in order, from its own thread, which starts with the first
// request. Holds the session: the cookie the server set at sign-in, and the ticket of that sign-in
// for one repeat when the server has forgotten the session.
//
// Every sign-in and sign-out the game makes starts a new epoch, also one that is lost on the way
// (refused, given up, queue full). A session serves only requests of the epoch its sign-in began,
// so a lost sign-out or sign-in can never leave the earlier account's session in use.
class Service : public std::enable_shared_from_this<Service> {
public:
    explicit Service(Settings settings);
    ~Service();
    // Ends the worker, which forgets the session. Waits at most `most` for a request in progress.
    void stop(std::chrono::milliseconds most);
private:
    friend class Exchange;
    using Work = std::shared_ptr<Exchange::State>;
    bool submit(Work work);
    void session_change_lost();
    bool still_current(unsigned epoch);
    void run();
    void perform(Exchange::State &work);
    portal::Response transfer(const Request &request, bool repeat);
    bool sign_in(const std::string &ticket, bool repeat, portal::Response &response);
    void forget_session();
    void finish(Exchange::State &work, std::string reply);
    void note(const std::string &line) const;

    const Settings settings_;
    std::mutex mutex_;  // queue_, running_, stopping_, epoch_, stale_
    std::condition_variable wake_, idle_;
    std::deque<Work> queue_;
    bool running_ = false, stopping_ = false;
    unsigned epoch_ = 0;
    bool stale_ = false;  // a sign-in or sign-out was lost: forget its session without waiting for a request
    // Used by the worker only.
    std::unique_ptr<portal::Transport> transport_;
    std::string cookie_, ticket_;
    unsigned session_epoch_ = 0;
    bool may_sign_in_again_ = false;
    unsigned requests_ = 0;
    std::chrono::steady_clock::time_point started_, unreachable_at_{};
};
}
