#pragma once
// Account linking and ticket fetch for a player portal (magtest.online), shared by the packaged
// Linux and Windows supervisors and the macOS settings panel. Standard C++ only: the HTTPS
// transport is injected (player_portal_openssl.cpp, player_portal_winhttp.cpp,
// player_portal_macos.mm), so the synthetic tests drive every flow with a fake one.
//
// The device token is a secret: it is stored owner-only next to the settings file, sent only to
// the portal it came from, and never logged or put in a message.
#include "player_servers.h"
#include <algorithm>
#include <filesystem>
#include <functional>
#include <map>
#include <memory>
#include <string>
#include <utility>
#include <vector>

namespace mag::portal {

// ---- Transport ----
using Headers = std::vector<std::pair<std::string, std::string>>;
// Why no response arrived, as one of a fixed set: for logs that must not carry an address.
enum class Failure { None, Other, NameLookup, Connect, Certificate, Tls, TimedOut, Lost, TooLarge, BadReply };
const char *failure_text(Failure failure);
struct Response {
    int status = 0;     // HTTP status; 0 when no HTTP response arrived
    std::string body;
    std::string error;  // why no response arrived (status 0), for the player
    int retry_after = -1;  // a Retry-After header given in seconds; -1 when absent or a date
    // The reply's headers as received (names in any case; player_update.h reads ETag, Location
    // and the rate-limit headers). The platform transports fill it; fakes may leave it empty.
    Headers headers = {};
    Failure failure = Failure::None;  // the platform transports set it with `error`
};
// Overwrites a secret before letting it go. Copies the system's own libraries made stay out of reach.
void wipe(std::string &secret);
// A Retry-After value: whole seconds (at most a day); -1 for anything else.
int parse_retry_after(const std::string &value);
using StreamHeaders = std::function<bool(const Response &)>;
// The value of a header given to a transport (its name in any case), or nullptr.
const std::string *find_header(const Headers &headers, const std::string &name);
// Tighter bounds for a transport's requests; 0 keeps its own. `total_seconds` covers a whole
// request, however slowly the other side answers (on Linux the system's name lookup, which cannot be
// interrupted, can run over it); `reply_bytes` is the largest reply body accepted.
struct Limits { int total_seconds = 0; std::size_t reply_bytes = 0; };
using StreamData = std::function<bool(const char *, std::size_t)>;
class Transport {
public:
    virtual ~Transport() = default;
    // POST a JSON body (Content-Type: application/json) with these extra headers. Implementations
    // verify TLS certificates and the host name, time out rather than hang, and never follow a
    // redirect (a 3xx reply is returned as it is). An Accept or Content-Type header given here
    // replaces the default (application/json). No cookie is kept between requests.
    virtual Response post(const std::string &url, const std::string &json_body, const Headers &headers) = 0;
    // Any of GET, POST, PUT and DELETE. A request without a body (an empty `json_body` on GET or
    // DELETE) carries no Content-Type. The platform transports answer every method; this default
    // passes POST to post() and refuses the others (status 0), which suits fakes that only post.
    virtual Response send(const std::string &method, const std::string &url, const std::string &json_body,
                          const Headers &headers) {
        if (method == "POST") return post(url, json_body, headers);
        Response refused;
        refused.error = "this transport sends only POST";
        return refused;
    }
    // No automatic redirects. Headers arrive before data; false from either callback aborts.
    // The returned body is empty. Production transports stream bounded chunks; this compatibility
    // default permits existing small fake transports, and checks the bound before callbacks.
    virtual Response get_stream(const std::string &url, const Headers &headers, std::size_t limit,
                                const StreamHeaders &on_headers, const StreamData &on_data) {
        Response r = send("GET", url, "", headers);
        std::string body = std::move(r.body); r.body.clear();
        if (body.size() > limit) { r.status = 0; r.error = "the reply was too large"; return r; }
        if (on_headers && !on_headers(r)) { r.error = "the stream was stopped"; return r; }
        for (size_t at = 0; at < body.size(); at += 16384) {
            const size_t n = std::min<size_t>(16384, body.size() - at);
            if (on_data && !on_data(body.data() + at, n)) { r.error = "the stream was stopped"; break; }
        }
        return r;
    }
    void set_limits(Limits limits) { limits_ = limits; }
protected:
    Limits limits_;
};
// The platform's HTTPS transport, where one is built in; nullptr otherwise.
std::unique_ptr<Transport> make_platform_transport();

// ---- Portal address ----
// This build's public server (player_servers.h): the v1.0 world's for retail v1.0, the 2.12
// world's for retail 2.12. The official portal serves it, for that server's audience.
inline constexpr const char *official_server = MAG_DEFAULT_SERVER_HOST;
inline constexpr const char *official_portal = "https://magtest.online";

struct Url { std::string scheme, host, path; int port = 0; };
// An absolute http(s) URL without user information, query or fragment.
bool split_url(const std::string &url, Url &out);
// split_url for a request: a query ("?...", printable ASCII) is allowed and kept in `path`, as
// the signed redirect targets of GitHub's asset downloads carry one.
bool split_request_url(const std::string &url, Url &out);
// The portal_url setting: empty, or https://host[:port][/path]. Plain http is accepted only for
// localhost and 127.0.0.1 (tests). Normalises (lowercase scheme and host, no trailing slash).
bool check_portal_url(std::string &url, std::string &error);
// The portal for a server: the portal_url setting when given; the official portal for the
// official server; otherwise none ("").
std::string portal_for(const std::string &server, const std::string &portal_setting);

// ---- JSON (the portal's flat replies) ----
struct JsonValue {
    enum class Kind { Null, Bool, Number, String, Nested } kind = Kind::Null;
    std::string text;         // a string's value, or a number's literal
    bool boolean = false;
    bool integral = false;    // a number that fits a long long
    long long integer = 0;
};
using JsonObject = std::map<std::string, JsonValue>;
// One JSON object of at most 64 KiB. Nested values are checked and skipped; duplicate keys and
// trailing text are errors.
bool parse_json_object(const std::string &text, JsonObject &out);
std::string json_string(const std::string &value);  // a quoted JSON string

// ---- Outcomes ----
enum class Status {
    Ok,
    Pending, SlowDown,                    // linking: keep waiting
    Denied, Expired, InvalidCode,         // linking: the code is finished
    Unlinked, Banned, NoPlayerName,       // tickets: the account needs the player's attention
    UnknownAudience,                      // tickets: this portal does not serve the game server
    Busy, Unreachable, BadResponse,       // the portal, the network, or an unexpected reply
    Cancelled, Storage,
};
struct Outcome {
    Status status = Status::Ok;
    std::string message;  // for the player; never holds the device token
    bool ok() const { return status == Status::Ok; }
};

// ---- Linking (an RFC 8628 style device code) ----
struct LinkStart {
    std::string device_code, user_code, verification_uri, verification_uri_complete;
    int expires_in = 600, interval = 5;
};
struct Link { std::string portal, device_token, player_name; };

// `client` describes this launcher to the player: at most 64 printable ASCII characters.
Outcome start_link(Transport &transport, const std::string &portal, const std::string &client, LinkStart &out);
Outcome poll_link(Transport &transport, const std::string &portal, const std::string &device_code, Link &out);

struct LinkUi {
    std::function<void(const LinkStart &)> show;  // show the code; may open verification_uri_complete
    std::function<bool(int seconds)> wait;        // wait this long; false cancels the link
};
// Start, show the code, then poll every `interval` seconds (five more after each slow_down) until
// the player approves or refuses, the code expires, or `wait` cancels. Brief network failures
// while polling are retried.
Outcome run_link(Transport &transport, const std::string &portal, const std::string &client, const LinkUi &ui, Link &out);

// ---- Tickets (docs/portal-ticket.md) ----
struct Ticket {
    std::string bytes, player_name, audience;
    long long expires_at = 0, account_id = 0;
};
bool decode_base64(const std::string &text, std::string &out);  // standard alphabet, padded
// The version 1 layout: exact length 108 + A + N, magic, version, and the audience and name
// fields matching the reply. The signature is the game server's to verify.
bool check_ticket(const Ticket &ticket, std::string &error);
// Seconds the portal gave the ticket, from its own issue and expiry times (at most 12 hours, the
// format's limit); 0 when they make no sense. Independent of this computer's clock.
long long ticket_lifetime(const std::string &bytes);
// Seconds on a clock that only this computer's running time moves: setting the date does not, and
// sleep counts. Not comparable with the time of day.
long long ticket_clock();
// The ticket's audience: the game server's host name (or IPv4 address), lowercased.
std::string ticket_audience(const std::string &server);
// POST <portal>/api/v1/ticket with {"audience": ticket_audience(server)} (an empty server sends {}
// for the portal's default audience). The reply's audience must be the one requested.
Outcome fetch_ticket(Transport &transport, const std::string &portal, const std::string &device_token,
                     const std::string &server, Ticket &out);

// ---- Storage ----
// The link lives next to the player's settings file (portal-link.json).
std::filesystem::path link_path(const std::filesystem::path &settings_file);
bool load_link(const std::filesystem::path &path, Link &out, bool &exists, std::string &error);
bool save_link(const std::filesystem::path &path, const Link &link, std::string &error);
bool forget_link(const std::filesystem::path &path, std::string &error);
// Replace a file atomically (a temporary file, then rename) with owner-only permissions (0600 on
// POSIX; on Windows the file inherits the per-user profile folder's access).
bool write_private_file(const std::filesystem::path &path, const std::string &bytes, std::string &error);

// ---- Servers that sign players in only with a portal ticket ----
// This build's official server (official_server above: the v1.0 world for retail v1.0, the 2.12
// world for retail 2.12) refuses the community no-ticket profile's name sign-in: only a ticket from a linked
// account signs in there. The game cannot tell why it was refused, so it says its sign-in failed and
// tries again without end. A launch on such a server without a ticket therefore stops before the
// game starts and asks the player to link (link_required_message). Any other server keeps the
// no-ticket profile when no account is linked.
bool server_requires_ticket(const std::string &server);
// What a player without an account link is told for such a server. `how` says where to link on
// this platform, as a full sentence ("Click Link Account… in MAG Settings (Account).").
std::string link_required_message(const std::string &server, const std::string &how);

// ---- Before each launch phase ----
// While the game server still accepts plain name sign-in, a linked player whose ticket cannot be
// fetched is told why and signs in by name for that launch. On a server that requires portal
// tickets the launch stops with the message instead.
inline bool falls_back_to_name_sign_in(const std::string &server) { return !server_requires_ticket(server); }

struct LaunchTicket {
    enum class State { NoPortal, NotLinked, Ready, Failed } state = State::NoPortal;
    std::filesystem::path file;  // Ready: the ticket, written owner-only
    std::string player_name;     // Ready: the name the ticket signs in with
    std::string message;         // Failed (and a NotLinked link to another portal): for the player
    Status status = Status::Ok;
    long long expires_at = 0;    // Ready: when the ticket expires (on ticket_clock)
    long long lifetime = 0;      // Ready: the seconds it was issued for
};
// One MAG session's ticket, kept in memory only. The game takes the ticket file at each sign-in;
// the same bytes go back into it for the next one, from the launcher to the engine and for every
// reconnect. The game server accepts a ticket 32 times per service and remembers at most 128 tickets
// per account for their lifetime, so a new ticket for each sign-in could lock a player out for hours.
struct SessionTicket {
    std::string portal, audience, device_token;  // whom it is for: another account or server needs its own
    std::string bytes, player_name;              // never logged
    long long expires_at = 0, lifetime = 0;      // on ticket_clock, and in seconds
    unsigned taken = 0;                          // sign-ins that took it
    std::function<long long()> clock = ticket_clock;
    void clear() { auto keep = std::move(clock); *this = {}; clock = std::move(keep); }
};
// One sign-in can count twice on a service (the account service also serves the statistics login),
// and the game can present its copy again without asking, so this is well under the server's 32.
inline constexpr unsigned session_ticket_sign_ins = 8;
// A ticket with less than this left is replaced (at most half its lifetime).
inline constexpr long long session_ticket_renew_seconds = 1800;
// Write the session's ticket back into `ticket_file`. Ready when it was: it is for this link, portal
// and server, and has time and sign-ins left. `last_resort`, while no new one can be had: any that
// has not expired. Otherwise NoPortal, with nothing written.
LaunchTicket reuse_session_ticket(const SessionTicket &session, const std::filesystem::path &link_file,
                                  const std::filesystem::path &ticket_file, const std::string &portal,
                                  const std::string &server, bool last_resort);
// Fetch a fresh ticket for `server` into `ticket_file` when a portal applies and this computer is
// linked to it. An unlinked device token is forgotten; `relink` says how to link again
// ("Run ./MAG --link."). A `session` keeps the new ticket, and forgets its own when the portal
// refuses the account.
LaunchTicket prepare_launch_ticket(Transport &transport, const std::filesystem::path &link_file,
                                   const std::filesystem::path &ticket_file, const std::string &portal,
                                   const std::string &server, const std::string &relink, SessionTicket *session = nullptr);
// The ticket for a launch phase: the session's while it can be reused, else a new one, else (the
// portal cannot be reached) the session's as a last resort.
LaunchTicket prepare_phase_ticket(SessionTicket &session, Transport &transport, const std::filesystem::path &link_file,
                                  const std::filesystem::path &ticket_file, const std::string &portal,
                                  const std::string &server, const std::string &relink);

// ---- Keeping a single-use ticket file filled (the runtime's PS3RECOMP_NP_TICKET_REFILL=1) ----
// With that switch the game's ticket request takes the ticket file (renames, reads and deletes it),
// and the next sign-in, a reconnect or a return to the lobby, waits for another. A TicketRefill
// keeps the file filled from its own thread: a ticket as soon as the file is taken (a fresh one, or
// the session's again, RefillPolicy::reuse), and a replacement before the waiting one expires. A
// waiting ticket that expires with no replacement is removed, so the game never presents an expired one. Failed fetches are
// retried; the device token stays wherever `fetch` keeps it.
struct RefillPolicy {
    long long renew_before_seconds = 300;  // replace a waiting ticket this long before it expires
                                           // (at most half its lifetime, so short tickets are not refetched in a loop)
    int poll_milliseconds = 100;
    int retry_seconds = 5;
    // While the account's sign-in is refused or has expired, the note for the player is kept here
    // (sign_in_notice), and removed again once a ticket arrives; empty: not kept.
    std::filesystem::path notice_file;
    int renew_retry_seconds = 5;  // the same as retry_seconds, while a ticket is waiting that still works
    // Reusing one ticket (SessionTicket); empty: every sign-in gets a new one. `reuse` puts the held
    // ticket back into the file (its argument: as a last resort), and `taken` counts a sign-in.
    // After the server refused a sign-in, a new ticket is fetched at once. When that one is refused
    // too, the ticket is not what is wrong, and each new one waits longer: refusal_waits, the last one
    // from then on. The game never waits for that: it keeps trying with the held ticket. A sign-in the
    // server did not answer changes nothing. refusal_reset_seconds after a sign-in that was not
    // refused, the next refusal is a first one again.
    std::function<LaunchTicket(bool last_resort)> reuse;
    std::function<void()> taken;
    long long ticket_lifetime = 0;  // of the ticket already in the file; 0: what is left of it
    std::vector<long long> refusal_waits = {60, 120, 300, 600};
    long long refusal_reset_seconds = 120;
};
// What the player is told after the game exits when a sign-in during the session was refused or
// expired and never recovered: "Your MAG sign-in expired (reason). Restart MAG to sign in again.",
// "... was refused (reason) ...", and for an unlinked computer, to link again in MAG Settings.
std::string sign_in_notice(Status status, const std::string &reason);
// Where a refill for this ticket file keeps that note (beside the ticket).
std::filesystem::path sign_in_notice_path(const std::filesystem::path &ticket_file);
// The note the session left, if any; it is removed, so each is shown once. Supervisors call this
// after the game exits, and once before a launch to drop a note from an earlier one.
bool take_sign_in_notice(const std::filesystem::path &ticket_file, std::string &text);
// The same for a problem the game found with its own files (leave_game_notice), beside the ticket.
bool take_game_notice(const std::filesystem::path &ticket_file, std::string &text);
// Remove a ticket MAG fetched into `ticket_file` and left waiting (it can stay valid for hours), with
// what a crash can leave beside it: the copy the game had claimed and a half-written replacement.
// A file the player's own ticket_file setting names is never touched. Supervisors call this at each
// start, for a session that ended without its cleanup, unless another MAG is running from the same
// folder (the waiting ticket is then its own); a TicketRefill removes its own at its end.
void remove_waiting_ticket(const std::filesystem::path &ticket_file, const std::filesystem::path &own_ticket_file = {});
class TicketRefill {
public:
    using Fetch = std::function<LaunchTicket()>;              // writes a fresh ticket into the file
    using Report = std::function<void(const std::string &)>;  // a line for the log; never the token
    using Clock = std::function<long long()>;                 // seconds; ticket_clock by default
    TicketRefill(std::filesystem::path file, long long expires_at, Fetch fetch, Report report = {},
                 RefillPolicy policy = {}, Clock clock = {});
    ~TicketRefill();  // stops the thread, waits for it and removes the waiting ticket
    TicketRefill(const TicketRefill &) = delete;
    TicketRefill &operator=(const TicketRefill &) = delete;
    unsigned fetches() const;  // tickets fetched since it started
private:
    struct State;
    std::unique_ptr<State> state_;
};
// The refill for a launch phase: every ticket comes from prepare_launch_ticket (same link, portal
// and server) over a new transport from `make_transport` (make_platform_transport in the
// supervisors). `expires_at` is the ticket already in the file. With a `session`, which must outlive
// the refill, its ticket is reused as RefillPolicy::reuse says.
using TransportFactory = std::function<std::unique_ptr<Transport>()>;
std::unique_ptr<TicketRefill> start_ticket_refill(TransportFactory make_transport,
                                                  const std::filesystem::path &link_file, const std::filesystem::path &ticket_file,
                                                  const std::string &portal, const std::string &server,
                                                  const std::string &relink, long long expires_at,
                                                  TicketRefill::Report report = {}, SessionTicket *session = nullptr);

// ---- A link without the device-code page (--link-token) ----
// A device token minted on the portal (a staff-made service account) and installed on a test
// computer. `text` is what was read from standard input: surrounding white space is dropped.
bool read_device_token(const std::string &text, std::string &token);
// Store the token for `portal` (portal-link.json, owner-only, atomic), then check it by fetching
// one ticket for `server`. On success `out` names the account's player. A token the portal refuses
// is forgotten again; after any other failure it stays stored, and each launch tries it again.
Outcome import_device_token(Transport &transport, const std::string &portal, const std::string &server,
                            const std::string &text, const std::filesystem::path &link_file, Link &out);
}
