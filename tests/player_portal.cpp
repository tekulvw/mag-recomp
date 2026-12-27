// Synthetic tests of the portal link and ticket flow (src/player_portal.cpp) against a fake
// transport. Usage: player_portal <empty scratch folder>
#include "player_portal.h"
#include "player_sign_in_refusal.h"
#include <cstdio>
#include <cstdlib>
#include <deque>
#include <fstream>
#include <iostream>
#include <sstream>
#include <atomic>
#include <chrono>
#include <ctime>
#include <mutex>
#include <thread>
#ifndef _WIN32
#include <sys/stat.h>
#endif

using namespace mag::portal;
namespace fs = std::filesystem;

static int failures = 0;
#define CHECK(condition) do { if (!(condition)) { std::fprintf(stderr, "%s:%d: CHECK(%s)\n", __FILE__, __LINE__, #condition); ++failures; } } while (0)

struct Request { std::string url, body; Headers headers; };
struct FakeTransport : Transport {
    std::deque<Response> replies;
    std::vector<Request> requests;
    Response post(const std::string &url, const std::string &body, const Headers &headers) override {
        requests.push_back({url, body, headers});
        if (replies.empty()) return {0, "", "fake transport has no reply"};
        Response r = replies.front(); replies.pop_front(); return r;
    }
    void add(int status, const std::string &body) { replies.push_back({status, body, ""}); }
};

static std::string read(const fs::path &p) { std::ifstream in(p, std::ios::binary); std::ostringstream b; b << in.rdbuf(); return b.str(); }

// A ticket in the version 1 layout with a dummy signature (docs/portal-ticket.md).
static std::string make_ticket(const std::string &audience, const std::string &name) {
    std::string t = "MAGT";
    t += char(1); t += char(1);
    t += std::string(8, '\0'); t += std::string(7, '\0') + char(100);
    t += std::string(3, '\0') + char(42);
    t += std::string(16, 'n');
    t += char(audience.size()); t += audience;
    t += char(name.size()); t += name;
    t += std::string(64, 's');
    return t;
}
static std::string base64(const std::string &in) {
    static const char *a = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    std::string out;
    for (size_t i = 0; i < in.size(); i += 3) {
        unsigned n = (unsigned char)in[i] << 16 | (i + 1 < in.size() ? (unsigned char)in[i + 1] << 8 : 0) | (i + 2 < in.size() ? (unsigned char)in[i + 2] : 0);
        out += a[n >> 18 & 63]; out += a[n >> 12 & 63];
        out += i + 1 < in.size() ? a[n >> 6 & 63] : '=';
        out += i + 2 < in.size() ? a[n & 63] : '=';
    }
    return out;
}
static std::string ticket_reply(const std::string &bytes, const std::string &name, const std::string &audience = "play.magtest.online") {
    return "{\"ticket\":\"" + base64(bytes) + "\",\"expires_at\":4102444800,\"account_id\":42,\"player_name\":\"" + name +
           "\",\"audience\":\"" + audience + "\"}";
}

static const std::string portal = "https://magtest.online";
static const std::string server = "Play.MagTest.Online";  // as typed; the audience is lowercased
static const std::string token = "mgd_AbCdEfGhIjKlMnOpQrStUvWxYz0123456789-_abcd";

static void urls() {
    struct Case { const char *in, *out; } good[] = {
        {"", ""}, {"https://magtest.online", "https://magtest.online"}, {"  HTTPS://MagTest.Online/  ", "https://magtest.online"},
        {"https://example.org:8443/portal/", "https://example.org:8443/portal"}, {"https://example.org:443", "https://example.org"},
        {"http://localhost:8080", "http://localhost:8080"}, {"http://127.0.0.1:9/", "http://127.0.0.1:9"},
    };
    for (auto &c : good) { std::string u = c.in, e; CHECK(check_portal_url(u, e)); CHECK(u == c.out); }
    for (const char *bad : {"magtest.online", "http://magtest.online", "ftp://x.org", "https://user@x.org", "https://x.org/?a=1",
                            "https://x.org/#f", "https://x.org:0", "https://x.org:70000", "https://", "https://x .org", "https://.x.org",
                            "http://localhost.evil.org", "https://x.org\\y", "javascript:alert(1)", "https://x.org:"}) {
        std::string u = bad, e;
        CHECK(!check_portal_url(u, e)); CHECK(!e.empty());
    }
    CHECK(portal_for("play.magtest.online", "") == portal);
    CHECK(portal_for("PLAY.MAGTEST.ONLINE", "") == portal);
    CHECK(portal_for("play.example.org", "").empty());
    CHECK(portal_for("", "").empty());
    CHECK(portal_for("play.example.org", "https://portal.example.org") == "https://portal.example.org");
    Url u;
    CHECK(split_url("https://h.example:8443/a/b", u) && u.host == "h.example" && u.port == 8443 && u.path == "/a/b");
    CHECK(split_url("http://localhost", u) && u.port == 80 && u.path == "/");
}

static void json() {
    JsonObject o;
    CHECK(parse_json_object(" {\"a\":\"x\\\"\\\\\\/\\n\\u00e9\\ud83d\\ude00\",\"n\":-12,\"f\":1.5e3,\"t\":true,\"z\":null,"
                            "\"nested\":{\"k\":[1,{\"d\":[]},\"s\"]},\"arr\":[]} ", o));
    CHECK(o["a"].kind == JsonValue::Kind::String && o["a"].text == "x\"\\/\n\xc3\xa9\xf0\x9f\x98\x80");
    CHECK(o["n"].integral && o["n"].integer == -12);
    CHECK(o["f"].kind == JsonValue::Kind::Number && !o["f"].integral);
    CHECK(o["t"].kind == JsonValue::Kind::Bool && o["t"].boolean);
    CHECK(o["z"].kind == JsonValue::Kind::Null);
    CHECK(o["nested"].kind == JsonValue::Kind::Nested && o["arr"].kind == JsonValue::Kind::Nested);
    CHECK(parse_json_object("{}", o) && o.empty());
    std::string deep = "{\"a\":" + std::string(40, '[') + std::string(40, ']') + "}";
    for (std::string bad : std::vector<std::string>{"", "[]", "{", "{\"a\"}", "{\"a\":1,}", "{\"a\":1}x", "{\"a\":1,\"a\":2}", "{a:1}", "{\"a\":01}",
                            "{\"a\":\"\x01\"}", "{\"a\":\"\\x\"}", "{\"a\":\"\\udc00\"}", "{\"a\":\"\\ud800\"}", "{\"a\":tru}",
                            "{\"a\":-}", "{\"a\":1.}", "{\"a\":[1,]}", "{\"a\":\"unterminated}", deep, std::string(70000, ' ') + "{}"})
        CHECK(!parse_json_object(bad, o));
    CHECK(json_string("a\"b\\c\n") == "\"a\\\"b\\\\c\\u000a\"");
}

static void base64_decoding() {
    std::string out;
    CHECK(decode_base64("TWFu", out) && out == "Man");
    CHECK(decode_base64("TWE=", out) && out == "Ma");
    CHECK(decode_base64("TQ==", out) && out == "M");
    CHECK(decode_base64("AAD/", out) && out == std::string("\0\0\xff", 3));
    for (const char *bad : {"", "TWF", "TW=u", "T===", "TQ=a", "TWE", "TR==", "TWF=", "TW!u", "TQ==TQ=="})
        CHECK(!decode_base64(bad, out));
    std::string bytes;
    for (int i = 0; i < 256; ++i) bytes += char(i);
    CHECK(decode_base64(base64(bytes), out) && out == bytes);
}

static void linking() {
    const std::string start = "{\"device_code\":\"mgl_code\",\"user_code\":\"BCDF-GHJK\",\"verification_uri\":\"https://magtest.online/link\","
                              "\"verification_uri_complete\":\"https://magtest.online/link?code=BCDF-GHJK\",\"expires_in\":600,\"interval\":5}";
    {   // pending, slow_down (five seconds longer), then linked
        FakeTransport t;
        t.add(200, start); t.add(400, "{\"error\":\"authorization_pending\"}"); t.add(400, "{\"error\":\"slow_down\"}");
        t.add(400, "{\"error\":\"authorization_pending\"}"); t.add(200, "{\"device_token\":\"" + token + "\",\"player_name\":\"Rook_7\"}");
        std::vector<int> waits; LinkStart shown; Link link;
        Outcome o = run_link(t, portal, "MAG launcher (Linux)\x07\xff", {[&](const LinkStart &s) { shown = s; }, [&](int s) { waits.push_back(s); return true; }}, link);
        CHECK(o.ok());
        CHECK(shown.user_code == "BCDF-GHJK" && shown.verification_uri_complete == "https://magtest.online/link?code=BCDF-GHJK");
        CHECK((waits == std::vector<int>{5, 5, 10, 10}));
        CHECK(link.portal == portal && link.device_token == token && link.player_name == "Rook_7");
        CHECK(t.requests.size() == 5);
        CHECK(t.requests[0].url == portal + "/api/v1/device/start");
        CHECK(t.requests[0].body == "{\"client\":\"MAG launcher (Linux)\"}");  // printable ASCII only
        CHECK(t.requests[1].url == portal + "/api/v1/device/token" && t.requests[1].body == "{\"device_code\":\"mgl_code\"}");
        CHECK(o.message.find(token) == std::string::npos);
    }
    {   // a linked account without a name yet
        FakeTransport t; t.add(200, start); t.add(200, "{\"device_token\":\"" + token + "\",\"player_name\":null}");
        Link link;
        CHECK(run_link(t, portal, "x", {nullptr, [](int) { return true; }}, link).ok() && link.player_name.empty());
    }
    struct Final { int status; const char *body; Status expected; } finals[] = {
        {400, "{\"error\":\"access_denied\"}", Status::Denied}, {400, "{\"error\":\"expired_token\"}", Status::Expired},
        {400, "{\"error\":\"invalid_grant\"}", Status::InvalidCode}, {400, "{\"error\":\"invalid_request\"}", Status::BadResponse},
        {200, "{\"device_token\":\"not-a-token\",\"player_name\":\"Rook\"}", Status::BadResponse},
        {200, "{\"device_token\":\"mgd_abcdefgh\",\"player_name\":\"1bad\"}", Status::BadResponse},
        {404, "not json", Status::BadResponse},
    };
    for (auto &f : finals) {
        FakeTransport t; t.add(200, start); t.add(f.status, f.body); Link link;
        Outcome o = run_link(t, portal, "x", {nullptr, [](int) { return true; }}, link);
        CHECK(o.status == f.expected); CHECK(!o.message.empty());
    }
    {   // brief failures are retried; five in a row end the link
        FakeTransport t; t.add(200, start);
        t.add(503, "{}"); t.replies.push_back({0, "", "connection reset"}); t.add(400, "{\"error\":\"authorization_pending\"}");
        for (int i = 0; i < 5; ++i) t.replies.push_back({0, "", "connection reset"});
        Link link; Outcome o = run_link(t, portal, "x", {nullptr, [](int) { return true; }}, link);
        CHECK(o.status == Status::Unreachable && t.requests.size() == 9);
        CHECK(o.message.find("connection reset") != std::string::npos);
    }
    {   // the code runs out locally
        FakeTransport t; t.add(200, "{\"device_code\":\"c\",\"user_code\":\"U\",\"verification_uri\":\"https://p/link\",\"verification_uri_complete\":\"\",\"expires_in\":12,\"interval\":5}");
        for (int i = 0; i < 9; ++i) t.add(400, "{\"error\":\"authorization_pending\"}");
        std::vector<int> waits; Link link;
        Outcome o = run_link(t, portal, "x", {nullptr, [&](int s) { waits.push_back(s); return true; }}, link);
        CHECK(o.status == Status::Expired && (waits == std::vector<int>{5, 5, 2}));
    }
    {   // cancelled while waiting
        FakeTransport t; t.add(200, start); Link link;
        CHECK(run_link(t, portal, "x", {nullptr, [](int) { return false; }}, link).status == Status::Cancelled);
        CHECK(t.requests.size() == 1);
    }
    struct StartCase { int status; std::string body; Status expected; } starts[] = {
        {429, "{\"error\":\"rate_limited\"}", Status::Busy}, {503, "{\"error\":\"busy\"}", Status::Busy}, {502, "", Status::Busy},
        {0, "", Status::Unreachable}, {400, "{\"error\":\"invalid_request\"}", Status::BadResponse},
        {200, "{\"device_code\":\"c\"}", Status::BadResponse},
        {200, "{\"device_code\":\"c\",\"user_code\":\"U\",\"verification_uri\":\"file:///etc/passwd\",\"verification_uri_complete\":\"\",\"expires_in\":5,\"interval\":5}", Status::BadResponse},
        {200, "{\"device_code\":\"c\",\"user_code\":\"U\",\"verification_uri\":\"https://p/link\",\"verification_uri_complete\":\"https://p/x\\\" & calc\",\"expires_in\":5,\"interval\":5}", Status::BadResponse},
        {200, "{\"device_code\":\"c d\",\"user_code\":\"U\",\"verification_uri\":\"https://p/link\",\"verification_uri_complete\":\"\",\"expires_in\":5,\"interval\":5}", Status::BadResponse},
        {200, "{\"device_code\":\"c\",\"user_code\":\"U\",\"verification_uri\":\"https://p/link\",\"verification_uri_complete\":\"\",\"expires_in\":5,\"interval\":0}", Status::BadResponse},
    };
    for (auto &s : starts) {
        FakeTransport t; t.replies.push_back({s.status, s.body, s.status ? "" : "no route"}); LinkStart out;
        Outcome o = start_link(t, portal, "x", out);
        CHECK(o.status == s.expected); CHECK(!o.message.empty());
    }
}

static void tickets() {
    const std::string bytes = make_ticket("play.magtest.online", "Rook_7");
    CHECK(bytes.size() == 108 + 19 + 6);
    {
        FakeTransport t; t.add(200, ticket_reply(bytes, "Rook_7")); Ticket ticket;
        Outcome o = fetch_ticket(t, portal, token, server, ticket);
        CHECK(o.ok() && ticket.bytes == bytes && ticket.player_name == "Rook_7" && ticket.account_id == 42 && ticket.expires_at == 4102444800);
        CHECK(t.requests.size() == 1 && t.requests[0].url == portal + "/api/v1/ticket");
        CHECK(t.requests[0].headers.size() == 1 && t.requests[0].headers[0].first == "Authorization" &&
              t.requests[0].headers[0].second == "Bearer " + token);
        CHECK(t.requests[0].body.find(token) == std::string::npos);  // only in the header
        CHECK(t.requests[0].body == "{\"audience\":\"play.magtest.online\"}");
    }
    {   // another server: its own audience in the request and in the reply
        const std::string other = make_ticket("test.example.org", "Rook_7");
        FakeTransport t; t.add(200, ticket_reply(other, "Rook_7", "test.example.org")); Ticket ticket;
        CHECK(fetch_ticket(t, portal, token, "TEST.example.org", ticket).ok() && ticket.audience == "test.example.org");
        CHECK(t.requests[0].body == "{\"audience\":\"test.example.org\"}");
    }
    {   // no server: the portal's default audience
        FakeTransport t; t.add(200, ticket_reply(bytes, "Rook_7")); Ticket ticket;
        CHECK(fetch_ticket(t, portal, token, "", ticket).ok() && t.requests[0].body == "{}");
    }
    {   // a well-formed ticket for another server than the one asked for is refused
        const std::string other = make_ticket("test.example.org", "Rook_7");
        FakeTransport t; t.add(200, ticket_reply(other, "Rook_7", "test.example.org")); Ticket ticket;
        Outcome o = fetch_ticket(t, portal, token, server, ticket);
        CHECK(o.status == Status::BadResponse && ticket.bytes.empty());
        CHECK(o.message.find("for test.example.org, not play.magtest.online") != std::string::npos);
    }
    {   // a portal that does not serve the server says so
        FakeTransport t; t.add(400, "{\"error\":\"unknown_audience\"}"); Ticket ticket;
        Outcome o = fetch_ticket(t, portal, token, "test.example.org", ticket);
        CHECK(o.status == Status::UnknownAudience);
        CHECK(o.message.find("doesn't issue tickets for test.example.org") != std::string::npos);
        CHECK(o.message.find(token) == std::string::npos);
    }
    std::string truncated = bytes.substr(0, bytes.size() - 1), wrong_magic = bytes, padded = bytes + "x";
    wrong_magic[0] = 'X';
    struct Bad { std::string bytes, name, audience; } bad[] = {
        {truncated, "Rook_7", "play.magtest.online"}, {wrong_magic, "Rook_7", "play.magtest.online"},
        {padded, "Rook_7", "play.magtest.online"}, {bytes, "Rook_8", "play.magtest.online"}, {bytes, "Rook_7", "other.example"},
        {make_ticket("play.magtest.online", "7bad"), "7bad", "play.magtest.online"},
        {make_ticket("other.example", "Rook_7"), "Rook_7", "play.magtest.online"},  // the layout disagrees with the reply
    };
    for (auto &b : bad) {
        FakeTransport t; t.add(200, ticket_reply(b.bytes, b.name, b.audience)); Ticket ticket;
        CHECK(fetch_ticket(t, portal, token, server, ticket).status == Status::BadResponse);
    }
    {
        FakeTransport t; t.add(200, "{\"ticket\":\"not base64!\",\"expires_at\":1,\"account_id\":42,\"player_name\":\"Rook_7\",\"audience\":\"a\"}");
        Ticket ticket; CHECK(fetch_ticket(t, portal, token, server, ticket).status == Status::BadResponse);
    }
    struct Error { int status; const char *body; Status expected; const char *says; } errors[] = {
        {401, "{\"error\":\"invalid_token\"}", Status::Unlinked, "no longer linked"},
        {403, "{\"error\":\"banned\",\"reason\":\"cheating\\u202e\"}", Status::Banned, "banned from online play: cheating?."},
        {403, "{\"error\":\"banned\",\"reason\":null}", Status::Banned, "banned from online play."},
        {409, "{\"error\":\"no_player_name\"}", Status::NoPlayerName, "https://magtest.online/account"},
        {429, "{\"error\":\"rate_limited\"}", Status::Busy, "busy"}, {500, "", Status::Busy, "busy"},
        {0, "", Status::Unreachable, "Cannot reach the account portal at https://magtest.online: certificate verify failed."},
        {400, "{\"error\":\"invalid_request\"}", Status::BadResponse, "unexpected reply (HTTP 400)"},
    };
    for (auto &e : errors) {
        FakeTransport t; t.replies.push_back({e.status, e.body, e.status ? "" : "certificate verify failed"}); Ticket ticket;
        Outcome o = fetch_ticket(t, portal, token, server, ticket);
        CHECK(o.status == e.expected);
        if (o.message.find(e.says) == std::string::npos) { std::fprintf(stderr, "message: %s\n", o.message.c_str()); ++failures; }
        CHECK(o.message.find(token) == std::string::npos);
    }
    {   // a ticket that has already expired is refused, with what to check
        std::string reply = ticket_reply(bytes, "Rook_7");
        reply.replace(reply.find("4102444800"), 10, std::to_string(static_cast<long long>(std::time(nullptr)) - 5));
        FakeTransport t; t.add(200, reply); Ticket ticket;
        Outcome o = fetch_ticket(t, portal, token, server, ticket);
        CHECK(o.status == Status::Expired && ticket.bytes.empty());
        CHECK(o.message.find("already expired") != std::string::npos && o.message.find("date and time") != std::string::npos);
    }
    {   // a malformed token is never sent
        FakeTransport t; Ticket ticket;
        CHECK(fetch_ticket(t, portal, "mgd_bad token\r\nX: y", server, ticket).status == Status::Unlinked && t.requests.empty());
    }
}

static void storage_and_launch(const fs::path &scratch) {
    const fs::path settings = scratch / "config" / "settings.json", link_file = link_path(settings);
    const fs::path ticket_file = scratch / "state" / "portal-ticket.bin";
    CHECK(link_file == scratch / "config" / "portal-link.json");
    Link link; bool exists = true; std::string error;
    CHECK(load_link(link_file, link, exists, error) && !exists);
    CHECK(save_link(link_file, {portal, token, "Rook_7"}, error));
    CHECK(load_link(link_file, link, exists, error) && exists && link.portal == portal && link.device_token == token && link.player_name == "Rook_7");
#ifndef _WIN32
    struct stat st{};
    CHECK(stat(link_file.c_str(), &st) == 0 && (st.st_mode & 0777) == 0600);
#endif
    CHECK(!save_link(link_file, {portal, "bad token", ""}, error));
    CHECK(load_link(link_file, link, exists, error) && link.device_token == token);  // unchanged
    {   // damaged links are reported, not used
        const fs::path damaged = scratch / "damaged.json";
        for (std::string text : std::vector<std::string>{"{", "{\"schema_version\":2,\"portal\":\"https://magtest.online\",\"device_token\":\"" + token + "\",\"player_name\":\"\"}",
                                 "{\"schema_version\":1,\"portal\":\"http://magtest.online\",\"device_token\":\"" + token + "\",\"player_name\":\"\"}",
                                 "{\"schema_version\":1,\"portal\":\"https://magtest.online\",\"device_token\":\"abc\",\"player_name\":\"\"}"}) {
            CHECK(write_private_file(damaged, text, error));
            CHECK(!load_link(damaged, link, exists, error) && exists && error.find("damaged") != std::string::npos);
        }
    }
    const std::string bytes = make_ticket("play.magtest.online", "Rook_8");
    {   // no portal, then a portal this computer is not linked to
        FakeTransport t;
        CHECK(prepare_launch_ticket(t, link_file, ticket_file, "", server, "Run ./MAG --link.").state == LaunchTicket::State::NoPortal);
        auto other = prepare_launch_ticket(t, link_file, ticket_file, "https://portal.example.org", server, "Run ./MAG --link.");
        CHECK(other.state == LaunchTicket::State::NotLinked && other.message.find("https://magtest.online") != std::string::npos);
        CHECK(prepare_launch_ticket(t, scratch / "none.json", ticket_file, portal, server, "x").state == LaunchTicket::State::NotLinked);
        CHECK(t.requests.empty());
    }
    {   // ready: the ticket is written owner-only and the name it carries wins
        FakeTransport t; t.add(200, ticket_reply(bytes, "Rook_8"));
        auto ready = prepare_launch_ticket(t, link_file, ticket_file, portal, server, "Run ./MAG --link.");
        CHECK(ready.state == LaunchTicket::State::Ready && ready.file == ticket_file && ready.player_name == "Rook_8");
        CHECK(t.requests.size() == 1 && t.requests[0].body == "{\"audience\":\"play.magtest.online\"}");
        CHECK(read(ticket_file) == bytes);
#ifndef _WIN32
        CHECK(stat(ticket_file.c_str(), &st) == 0 && (st.st_mode & 0777) == 0600);
#endif
        CHECK(load_link(link_file, link, exists, error) && link.player_name == "Rook_8");
        int leftovers = 0;
        for (auto &entry : fs::directory_iterator(ticket_file.parent_path())) leftovers += entry.path() != ticket_file;
        CHECK(leftovers == 0);
    }
    {   // a portal that does not serve this server: the link is kept, and the player told why
        FakeTransport t; t.add(400, "{\"error\":\"unknown_audience\"}");
        auto failed = prepare_launch_ticket(t, link_file, ticket_file, portal, "test.example.org", "Run ./MAG --link.");
        CHECK(failed.state == LaunchTicket::State::Failed && failed.status == Status::UnknownAudience && fs::exists(link_file));
        CHECK(failed.message.find("test.example.org") != std::string::npos);
    }
    {   // a failure keeps the link and says why
        FakeTransport t; t.add(403, "{\"error\":\"banned\",\"reason\":\"griefing\"}");
        auto failed = prepare_launch_ticket(t, link_file, ticket_file, portal, server, "Run ./MAG --link.");
        CHECK(failed.state == LaunchTicket::State::Failed && failed.status == Status::Banned);
        CHECK(failed.message.find("griefing") != std::string::npos && fs::exists(link_file));
    }
    {   // unlinked on the website: the token is forgotten and the player is told how to link again
        FakeTransport t; t.add(401, "{\"error\":\"invalid_token\"}");
        auto unlinked = prepare_launch_ticket(t, link_file, ticket_file, portal, server, "Run ./MAG --link.");
        CHECK(unlinked.state == LaunchTicket::State::Failed && unlinked.status == Status::Unlinked);
        CHECK(unlinked.message.find("Run ./MAG --link.") != std::string::npos && !fs::exists(link_file));
        CHECK(prepare_launch_ticket(t, link_file, ticket_file, portal, server, "x").state == LaunchTicket::State::NotLinked);
    }
    CHECK(forget_link(link_file, error));  // already gone: fine
}

// The single-use ticket file (PS3RECOMP_NP_TICKET_REFILL): the game takes a ticket for each sign-in,
// as the runtime does (rename aside, read, delete), and the refill keeps a fresh one waiting.
// The longest any wait for the refill thread may take: a safety limit for loaded machines, not a
// timing expectation (every wait ends as soon as its condition holds).
static constexpr int kWait = 60000;
static bool take(const fs::path &file, std::string &out) {
    const fs::path claimed = file.string() + ".claimed";
    std::error_code code;
    fs::rename(file, claimed, code);
    if (code) return false;
    out = read(claimed);
    fs::remove(claimed, code);
    return true;
}
// Wait (real time) for the refill to put a ticket back; the runtime waits the same way.
static bool take_within(const fs::path &file, std::string &out, int milliseconds) {
    for (int waited = 0; waited <= milliseconds; waited += 10) {
        if (take(file, out)) return true;
        std::this_thread::sleep_for(std::chrono::milliseconds(10));
    }
    return false;
}
static bool present_within(const fs::path &file, int milliseconds) {
    for (int waited = 0; waited <= milliseconds; waited += 5) {
        std::error_code code;
        if (fs::exists(file, code)) return true;
        std::this_thread::sleep_for(std::chrono::milliseconds(5));
    }
    return false;
}
static bool gone_within(const fs::path &file, int milliseconds) {
    for (int waited = 0; waited <= milliseconds; waited += 5) {
        std::error_code code;
        if (!fs::exists(file, code)) return true;
        std::this_thread::sleep_for(std::chrono::milliseconds(5));
    }
    return false;
}

// TicketRefill reads its clock once to set up expiry, then at the start of each poll.
// A later poll proves the previous one finished, including its file and notice writes.
struct RefillClock {
    std::atomic<long long> &now;
    std::atomic<int> &reads;
    const SessionTicket *session = nullptr;

    long long operator()() const {
        // start_ticket_refill copies the session clock. Ignore reads of the original
        // during fetch and reuse: those happen before the ticket is published.
        if (!session || this != session->clock.target<RefillClock>()) ++reads;
        return now.load();
    }
    void wait_for_poll() const {
        // Wait for a whole poll that started after the test's last change.
        const int target = std::max(1, reads.load()) + 2;
        for (int waited = 0; reads < target && waited < kWait; waited += 5)
            std::this_thread::sleep_for(std::chrono::milliseconds(5));
        CHECK(reads >= target);
    }
};

static void refill(const fs::path &scratch) {
    const fs::path file = scratch / "refill" / "portal-ticket.bin";
    std::string error;
    std::atomic<long long> now{1000};                // a fake clock, in seconds
    std::mutex lock; std::vector<std::string> said;  // the log lines
    std::atomic<int> issued{0}, refusing{0};
    // A fake portal: each ticket is new, lives 60 s from the fake now, and is written as
    // prepare_launch_ticket writes it. While `refusing`, the portal is down.
    auto fetch = [&]() {
        LaunchTicket t;
        if (refusing) { t.state = LaunchTicket::State::Failed; t.status = Status::Busy; t.message = "The account portal is busy."; return t; }
        const long long at = now;  // issued now: the lifetime counts from here, whatever the clock does next
        const std::string bytes = "MAGT-ticket-" + std::to_string(++issued);
        std::string why;
        CHECK(write_private_file(file, bytes, why));
        t.state = LaunchTicket::State::Ready; t.file = file; t.expires_at = at + 60;
        return t;
    };
    auto report = [&](const std::string &line) { std::lock_guard<std::mutex> g(lock); said.push_back(line); };
    RefillPolicy policy; policy.renew_before_seconds = 10; policy.poll_milliseconds = 5; policy.retry_seconds = 1;
    policy.notice_file = sign_in_notice_path(file);
    CHECK(policy.notice_file == scratch / "refill" / "sign-in-notice.txt");
    CHECK(write_private_file(file, "MAGT-ticket-0", error));  // the ticket fetched before the phase
    {
        TicketRefill refill(file, now + 60, fetch, report, policy, [&] { return now.load(); });
        std::string got;
        // The first sign-in takes the launch ticket; every later one gets a ticket never presented before.
        CHECK(take(file, got) && got == "MAGT-ticket-0");
        std::vector<std::string> seen{got};
        for (int i = 0; i < 4; i++) {
            CHECK(take_within(file, got, kWait));
            for (auto &earlier : seen) CHECK(got != earlier);
            seen.push_back(got);
        }
        // Never move the fake clock while a fetch is in flight: wait until the refill has taken
        // in every ticket it fetched and one is waiting in the file.
        auto settle = [&] {
            for (int waited = 0; waited < kWait; waited += 5) {
                std::error_code code;
                if (fs::exists(file, code) && int(refill.fetches()) == issued) return true;
                std::this_thread::sleep_for(std::chrono::milliseconds(5));
            }
            return false;
        };
        // A reconnect long after the lifetime (the server dropped the players, then recovered):
        // the waiting ticket was replaced before it expired, so what the game gets is still valid.
        CHECK(settle());  // publishing a file precedes incrementing fetches()
        CHECK(refill.fetches() == 5);  // four taken, one waiting
        const int before = issued;
        now += 55;  // within renew_before_seconds of the waiting ticket's expiry
        for (int waited = 0; int(refill.fetches()) == before && waited < kWait; waited += 5)
            std::this_thread::sleep_for(std::chrono::milliseconds(5));
        CHECK(settle());
        CHECK(issued == before + 1);  // renewed once ahead of expiry, without a sign-in asking
        now += 30;                     // past the old ticket's lifetime, inside the new one's
        // What the game gets now is the renewal (or a later ticket), never the expired one.
        CHECK(take_within(file, got, kWait) && got.rfind("MAGT-ticket-", 0) == 0 &&
              std::stoi(got.substr(12)) >= before + 1);
        // The portal is down and the waiting ticket expires: it is removed, never presented.
        CHECK(settle());
        refusing = 1;
        now += 120;
        bool gone = false;
        for (int waited = 0; waited < kWait && !gone; waited += 5) {
            std::error_code code;
            gone = !fs::exists(file, code);
            if (!gone) std::this_thread::sleep_for(std::chrono::milliseconds(5));
        }
        CHECK(gone);
        CHECK(!take(file, got));  // a reconnect now waits rather than sending an expired ticket
        // ... and the player would be told why, after the game exits.
        const std::string expired_note = "Your MAG sign-in expired (The account portal is busy). Restart MAG to sign in again.\n";
        for (int waited = 0; read(policy.notice_file) != expired_note && waited < kWait; waited += 5)
            std::this_thread::sleep_for(std::chrono::milliseconds(5));
        CHECK(read(policy.notice_file) == expired_note);
        // The portal recovers: the next fetch (after the retry delay) fills the file again.
        const int before_recovery = issued;
        refusing = 0;
        now += 2;
        CHECK(take_within(file, got, kWait) && got == "MAGT-ticket-" + std::to_string(before_recovery + 1));
        std::error_code ignored;
        for (int waited = 0; fs::exists(policy.notice_file, ignored) && waited < kWait; waited += 5)
            std::this_thread::sleep_for(std::chrono::milliseconds(5));
        CHECK(!fs::exists(policy.notice_file, ignored));  // recovered: nothing to tell
    }
    {   // the log says what happened, once per problem, and never holds the token
        std::lock_guard<std::mutex> g(lock);
        bool expired = false, busy = false;
        int busy_lines = 0;
        for (auto &line : said) {
            expired |= line.find("expired before a fresh one arrived") != std::string::npos;
            if (line.find("The account portal is busy.") != std::string::npos) { busy = true; ++busy_lines; }
            CHECK(line.find(token) == std::string::npos);
        }
        CHECK(expired && busy && busy_lines == 1);
    }
    // Stopping joins the thread: nothing is written afterwards.
    std::error_code code;
    fs::remove(file, code);
    {
        TicketRefill refill(file, 0, fetch, {}, policy, [&] { return now.load(); });
        std::string got;
        CHECK(take_within(file, got, kWait));
        CHECK(present_within(file, kWait));  // the next one waits, still valid
    }
    CHECK(!fs::exists(file, code));  // and does not outlive the session
    {   // a session that ended without its cleanup (a crash): the next start removes what it left
        const fs::path folder = scratch / "leftover", waiting = folder / "portal-ticket.bin";
        const auto put = [&](const char *name) { std::string why; CHECK(write_private_file(folder / name, "MAGT-old", why)); };
        const auto names = [&] {
            std::vector<std::string> all;
            for (auto &entry : fs::directory_iterator(folder)) all.push_back(entry.path().filename().string());
            std::sort(all.begin(), all.end()); return all;
        };
        const auto fill = [&] { for (const char *name : {"portal-ticket.bin", "portal-ticket.bin.claimed", "portal-ticket.bin.new-aB3xYz",
                                                         "portal-ticket.bin.new", "portal-ticket.bin.backup", "my-ticket.bin", "save.dat"}) put(name); };
        using Names = std::vector<std::string>;
        const Names others{"my-ticket.bin", "portal-ticket.bin.backup", "save.dat"};
        fill(); remove_waiting_ticket(waiting);
        CHECK(names() == others);
        fill(); remove_waiting_ticket(waiting, folder / "my-ticket.bin");  // the player's own file, elsewhere
        CHECK(names() == others);
        fill(); remove_waiting_ticket(waiting, folder / "." / "portal-ticket.bin");  // or at MAG's own place
        CHECK(names() == (Names{"my-ticket.bin", "portal-ticket.bin", "portal-ticket.bin.backup", "save.dat"}));
        fs::remove(waiting, code); fs::create_hard_link(folder / "my-ticket.bin", waiting, code); CHECK(!code);
        remove_waiting_ticket(waiting, folder / "my-ticket.bin");  // or reached by another name
        CHECK(fs::exists(waiting));
        fs::remove(waiting, code); fs::create_directory(waiting, code);
        remove_waiting_ticket(waiting); CHECK(fs::is_directory(waiting));  // not a ticket MAG wrote
        remove_waiting_ticket(scratch / "nowhere" / "portal-ticket.bin");
    }
    {   // start_ticket_refill: tickets come from the linked account through prepare_launch_ticket
        const fs::path settings = scratch / "refill" / "settings.json", link_file = link_path(settings);
        CHECK(save_link(link_file, {portal, token, "Rook_7"}, error));
        const std::string first = make_ticket("play.magtest.online", "Rook_7");
        auto make = [&]() -> std::unique_ptr<Transport> {
            auto t = std::make_unique<FakeTransport>(); t->add(200, ticket_reply(first, "Rook_7")); return t;
        };
        std::error_code ignored; fs::remove(file, ignored);
        auto started = start_ticket_refill(make, link_file, file, portal, server, "Link it again.", 0);
        std::string got;
        CHECK(take_within(file, got, kWait) && got == first);
        started.reset();
        fs::remove(file, ignored);
        auto none = start_ticket_refill(nullptr, link_file, file, portal, server, "x", 0);
        std::this_thread::sleep_for(std::chrono::milliseconds(300));
        CHECK(!fs::exists(file, ignored));  // no transport: nothing is written
    }
    {   // a refusal (the computer was unlinked on the website) leaves a note to link again, shown once
        std::error_code ignored; fs::remove(file, ignored);
        RefillPolicy noted = policy;
        auto refused = [&]() {
            LaunchTicket t; t.state = LaunchTicket::State::Failed; t.status = Status::Unlinked;
            t.message = "This computer is no longer linked to your account (it was unlinked on the website). Link it again."; return t;
        };
        {
            TicketRefill refill(file, 0, refused, {}, noted, [&] { return now.load(); });
            CHECK(present_within(noted.notice_file, kWait));
        }
        std::string text;
        CHECK(take_sign_in_notice(file, text));
        CHECK(text == "Your MAG sign-in was refused: this computer is no longer linked to your account. "
                      "Link your account again in MAG Settings (Account), then restart MAG.");
        CHECK(!take_sign_in_notice(file, text) && text.empty());  // shown once
        CHECK(sign_in_notice(Status::Banned, "Your account is banned from online play: griefing.") ==
              "Your MAG sign-in was refused (Your account is banned from online play: griefing). Restart MAG to sign in again.");
        CHECK(sign_in_notice(Status::Expired, "") == "Your MAG sign-in expired. Restart MAG to sign in again.");
    }
    std::atomic<int> reads{0};
    const RefillClock clock{now, reads};
    {   // the game server refused a sign-in (the engine left its marker): the refill asks the portal
        std::error_code ignored; fs::remove(file, ignored); fs::remove(policy.notice_file, ignored);
        CHECK(mag::error_follows_sign_in(file));  // taken and not refilled: a sign-in just happened
        CHECK(write_private_file(file, "MAGT-waiting", error));
        CHECK(mag::error_follows_sign_in(file));  // refilled just now
        CHECK(!mag::error_follows_sign_in(file, -1));  // a ticket older than the window: unrelated
        {
            TicketRefill refill(file, now + 3600, fetch, {}, policy, clock);
            // The game took the ticket at its sign-in screen and showed its error screen before the
            // main menu: a refused sign-in.
            mag::SignInProgress game(file);
            CHECK(game.screen_started("UI_Character_Master") == mag::ErrorScreen::None);
            CHECK(game.screen_started("UI_Error") == mag::ErrorScreen::SignInRefused);
            const std::string expected = "Your MAG sign-in was refused by the game server. Restart MAG to sign in again.\n";
            for (int waited = 0; read(policy.notice_file) != expected && waited < kWait; waited += 5)
                std::this_thread::sleep_for(std::chrono::milliseconds(5));
            CHECK(read(policy.notice_file) == expected);
            CHECK(!fs::exists(mag::refused_sign_in_marker(file), ignored));
            // A later successful refill keeps the refusal: the session still ended on it.
            std::string got; CHECK(take_within(file, got, kWait));
            clock.wait_for_poll();
            CHECK(fs::exists(file, ignored));
            CHECK(read(policy.notice_file) == expected);
            // A later sign-in that goes through removes it; a server that then says nothing has its own text.
            CHECK(game.screen_started("UI_MainMenu", 60, {true, 1, 500}) == mag::ErrorScreen::None);
            CHECK(gone_within(policy.notice_file, kWait));
            const std::string stamp = mag::latest_sign_in_taken(file);
            CHECK(take_within(file, got, kWait));
            for (int waited = 0; mag::latest_sign_in_taken(file) == stamp && waited < kWait; waited += 5)
                std::this_thread::sleep_for(std::chrono::milliseconds(5));
            CHECK(game.screen_started("UI_Error", 60, {true, 2, 500}) == mag::ErrorScreen::SignInUnanswered);
            CHECK(present_within(policy.notice_file, kWait) && read(policy.notice_file) == mag::server_silent_notice(nullptr) + "\n");
            CHECK(game.screen_started("UI_MainMenu", 60, {true, 3, 900}) == mag::ErrorScreen::None);
            CHECK(gone_within(policy.notice_file, kWait));
            CHECK(game.screen_started("UI_Error", 60, {true, 3, 900}) == mag::ErrorScreen::ConnectionLost);
            mag::mark_refused_sign_in(file, "UI_Error");
            CHECK(present_within(policy.notice_file, kWait));
        }
        std::string text;
        CHECK(take_sign_in_notice(file, text) && text.find("refused by the game server") != std::string::npos);
        // When the portal no longer accepts the token, the note says to link again.
        std::atomic<bool> forgotten{false};
        auto unlinked = [&]() {
            LaunchTicket t; t.state = LaunchTicket::State::NotLinked; if (forgotten) return t;
            t.state = LaunchTicket::State::Failed; t.status = Status::Unlinked; t.message = "No longer linked."; return t;
        };
        {
            TicketRefill refill(file, now + 3600, unlinked, {}, policy, [&] { return now.load(); });
            mag::mark_refused_sign_in(file, "UI_Error");
            for (int waited = 0; !fs::exists(policy.notice_file, ignored) && waited < kWait; waited += 5)
                std::this_thread::sleep_for(std::chrono::milliseconds(5));
            // The link is forgotten now, so the portal is not asked again: the advice stays at later failures.
            forgotten = true;
            mag::mark_refused_sign_in(file, "UI_Error", "another reason");
            CHECK(gone_within(mag::refused_sign_in_marker(file), kWait));
        }  // joining the refill finishes the second refusal
        forgotten = false;
        CHECK(take_sign_in_notice(file, text) && text.find("Link your account again in MAG Settings") != std::string::npos);
        // The launcher could not reach the game server: its own note stands, also once the ticket the
        // last attempt took is replaced, unless the portal refuses the account.
        const std::string down = "MAG couldn't reach the game server.";
        {
            fs::remove(file, ignored);  // the last attempt took it
            TicketRefill refill(file, now + 3600, fetch, {}, policy, clock);
            mag::leave_sign_in_stopped_notice(file.parent_path(), file, down, false, kWait);
            clock.wait_for_poll();
            CHECK(read(policy.notice_file) == down + "\n");
            std::string got; CHECK(take_within(file, got, kWait));
            clock.wait_for_poll();
            CHECK(fs::exists(file, ignored));
            CHECK(read(policy.notice_file) == down + "\n");
        }
        CHECK(take_sign_in_notice(file, text) && text == down);
        {
            TicketRefill refill(file, now + 3600, unlinked, {}, policy, [&] { return now.load(); });
            mag::leave_sign_in_stopped_notice(file.parent_path(), file, down, false, kWait);
        }
        CHECK(take_sign_in_notice(file, text) && text.find("Link your account again in MAG Settings") != std::string::npos);
    }
    {   // an error screen after the sign-in completed (the main menu, then a match) is a lost
        // connection, not a refusal: no marker and no note, even right after a refill
        std::error_code ignored; fs::remove(file, ignored); fs::remove(policy.notice_file, ignored);
        fs::remove(mag::sign_in_taken_stamp(file), ignored);
        CHECK(write_private_file(file, "MAGT-launch", error));
        auto taken_within = [&](const std::string &before) {
            for (int waited = 0; waited < kWait; waited += 5) {
                if (mag::latest_sign_in_taken(file) != before && fs::exists(file, ignored)) return true;
                std::this_thread::sleep_for(std::chrono::milliseconds(5));
            }
            return false;
        };
        {
            TicketRefill refill(file, now + 3600, fetch, {}, policy, clock);
            mag::SignInProgress game(file);
            using mag::ErrorScreen;
            for (const char *screen : {"UI_Legal", "UI_Splash", "UI_Frontend_Background_Animation", "UI_Character_Master"})
                CHECK(game.screen_started(screen) == ErrorScreen::None);
            std::string got, stamp = mag::latest_sign_in_taken(file);
            CHECK(take_within(file, got, kWait) && got == "MAGT-launch");  // the sign-in
            CHECK(taken_within(stamp));  // stamped, and a fresh ticket waits
            stamp = mag::latest_sign_in_taken(file);
            for (const char *screen : {"UI_MainMenu", "UI_PlayerCard", "UI_Deploy", "UI_Pre_Battle", "UI_Load", "UI_SpawnHud",
                                       "UI_HUD_MASTER", "HUD_MiniMap"})
                CHECK(game.screen_started(screen) == ErrorScreen::None);
            CHECK(mag::error_follows_sign_in(file));  // a ticket written just now: the old rule called this a refusal
            CHECK(game.screen_started("UI_Error") == ErrorScreen::ConnectionLost);
            CHECK(!fs::exists(mag::refused_sign_in_marker(file), ignored));
            clock.wait_for_poll();
            CHECK(!fs::exists(policy.notice_file, ignored));
            // Back to the front end and a sign-in again (a return to the lobby): refused before the
            // main menu, so the marker and the note follow.
            for (const char *screen : {"UI_Splash", "UI_Character_Master"}) CHECK(game.screen_started(screen) == ErrorScreen::None);
            CHECK(take_within(file, got, kWait));
            CHECK(taken_within(stamp));
            CHECK(game.screen_started("UI_Error") == ErrorScreen::SignInRefused);
            const std::string expected = "Your MAG sign-in was refused by the game server. Restart MAG to sign in again.\n";
            for (int waited = 0; read(policy.notice_file) != expected && waited < kWait; waited += 5)
                std::this_thread::sleep_for(std::chrono::milliseconds(5));
            CHECK(read(policy.notice_file) == expected);
        }
        std::string text;
        CHECK(take_sign_in_notice(file, text) && text.find("refused by the game server") != std::string::npos);
        {   // an error screen with neither a completed sign-in nor a recent one: nothing to say
            CHECK(write_private_file(file, "MAGT-untouched", error));  // a ticket that waits, not taken
            mag::SignInProgress game(file);
            CHECK(game.screen_started("UI_Error", -1) == mag::ErrorScreen::None);
            CHECK(!fs::exists(mag::refused_sign_in_marker(file), ignored));
        }
    }
    {   // unlinked mid-session, then the last ticket expires: the note still says to link again
        std::error_code ignored; fs::remove(file, ignored); fs::remove(policy.notice_file, ignored);
        std::atomic<int> asked{0};
        auto revoked = [&]() {  // the first fetch is refused (the link is forgotten), later ones find no link
            LaunchTicket t;
            if (asked++ == 0) { t.state = LaunchTicket::State::Failed; t.status = Status::Unlinked; t.message = "No longer linked."; }
            else t.state = LaunchTicket::State::NotLinked;
            return t;
        };
        {
            TicketRefill refill(file, now + 3, revoked, {}, policy, [&] { return now.load(); });
            for (int waited = 0; !fs::exists(policy.notice_file, ignored) && waited < kWait; waited += 5)
                std::this_thread::sleep_for(std::chrono::milliseconds(5));
            now += 10;  // past the last ticket's lifetime, with no way to replace it
            for (int waited = 0; asked < 3 && waited < kWait; waited += 5) {
                now += 2;  // past each retry delay
                std::this_thread::sleep_for(std::chrono::milliseconds(20));
            }
        }
        std::string text;
        CHECK(take_sign_in_notice(file, text) && text.find("Link your account again in MAG Settings") != std::string::npos);
        CHECK(text.find("expired") == std::string::npos);
    }
    {   // a short-lived ticket is renewed once, half-way, not refetched on every poll
        std::error_code ignored; fs::remove(file, ignored);
        RefillPolicy eager; eager.poll_milliseconds = 5;  // renew_before (300 s) far exceeds the lifetime
        const int before = issued;
        CHECK(write_private_file(file, "MAGT-short", error));
        reads = 0;
        TicketRefill refill(file, now + 4, [&] { LaunchTicket t = fetch(); t.expires_at = now + 4; return t; }, {}, eager, clock);
        clock.wait_for_poll();
        CHECK(issued == before);       // fresh: nothing fetched
        now += 2;                       // half-way through its 4 s
        clock.wait_for_poll();
        clock.wait_for_poll();          // another poll must not renew it again
        CHECK(issued == before + 1);   // exactly one renewal for this half-life
    }
    const int final_count = issued;
    fs::remove(file, code);
    std::this_thread::sleep_for(std::chrono::milliseconds(50));
    CHECK(issued == final_count && !fs::exists(file, code));
}

// --link-token: a service-account token installed without the device-code page.
static void token_import(const fs::path &scratch) {
    const fs::path link_file = scratch / "import" / "portal-link.json";
    std::string read_back;
    CHECK(read_device_token("  " + token + "\r\n", read_back) && read_back == token);
    for (std::string bad : std::vector<std::string>{"", "\n", "mgd_", "mgd_abc", "nope_" + token.substr(4), token + " extra",
                                                     "mgd_" + std::string(300, 'a'), std::string(5000, ' ') + token})
        CHECK(!read_device_token(bad, read_back));
    const std::string audience = "test.example.org", bytes = make_ticket(audience, "Svc_Bot");
    Link link; bool exists = false; std::string error;
    {   // malformed input: nothing stored, nothing sent
        FakeTransport t;
        Outcome o = import_device_token(t, portal, audience, "not a token\n", link_file, link);
        CHECK(o.status == Status::Unlinked && t.requests.empty() && !fs::exists(link_file));
    }
    {   // a good token: stored owner-only, verified by one ticket for the server, the name kept
        FakeTransport t; t.add(200, ticket_reply(bytes, "Svc_Bot", audience));
        Outcome o = import_device_token(t, portal, "Test.Example.org", token + "\n", link_file, link);
        CHECK(o.ok() && link.portal == portal && link.device_token == token && link.player_name == "Svc_Bot");
        CHECK(t.requests.size() == 1 && t.requests[0].url == portal + "/api/v1/ticket");
        CHECK(t.requests[0].body == "{\"audience\":\"test.example.org\"}");
        CHECK(t.requests[0].headers.size() == 1 && t.requests[0].headers[0].second == "Bearer " + token);
        Link stored;
        CHECK(load_link(link_file, stored, exists, error) && exists && stored.device_token == token && stored.player_name == "Svc_Bot");
#ifndef _WIN32
        struct stat st{};
        CHECK(stat(link_file.c_str(), &st) == 0 && (st.st_mode & 0777) == 0600);
#endif
        CHECK(o.message.find(token) == std::string::npos);
    }
    {   // the portal does not serve the server: the token stays stored and the player is told why
        FakeTransport t; t.add(400, "{\"error\":\"unknown_audience\"}");
        Outcome o = import_device_token(t, portal, audience, token, link_file, link);
        CHECK(o.status == Status::UnknownAudience && fs::exists(link_file));
        CHECK(o.message.find("doesn't issue tickets for test.example.org") != std::string::npos);
        CHECK(o.message.find("The token is saved") != std::string::npos);
    }
    {   // a refused (revoked) token is not kept
        FakeTransport t; t.add(401, "{\"error\":\"invalid_token\"}");
        Outcome o = import_device_token(t, portal, audience, token, link_file, link);
        CHECK(o.status == Status::Unlinked && !fs::exists(link_file));
        CHECK(o.message.find("does not accept this token") != std::string::npos && o.message.find(token) == std::string::npos);
    }
}

// The portal-link.json format that automation may write itself (docs/player-settings.md): a
// hand-written, compact file without player_name loads; near misses are refused.
static void handwritten_link(const fs::path &scratch) {
    const fs::path file = scratch / "handwritten.json";
    Link link; bool exists = false; std::string error;
    CHECK(write_private_file(file, "{\"schema_version\":1,\"portal\":\"https://portal.example.org\",\"device_token\":\"" + token + "\"}", error));
    CHECK(load_link(file, link, exists, error) && exists && link.portal == "https://portal.example.org" && link.device_token == token &&
          link.player_name.empty());
    for (std::string bad : std::vector<std::string>{
             "{\"schema_version\":1,\"portal\":\"https://portal.example.org/\",\"device_token\":\"" + token + "\"}",   // not normalised
             "{\"schema_version\":1,\"portal\":\"HTTPS://Portal.example.org\",\"device_token\":\"" + token + "\"}",
             "{\"schema_version\":1,\"portal\":\"https://portal.example.org\",\"device_token\":\"" + token + " \"}",
             "{\"schema_version\":\"1\",\"portal\":\"https://portal.example.org\",\"device_token\":\"" + token + "\"}",
             "{\"portal\":\"https://portal.example.org\",\"device_token\":\"" + token + "\"}"}) {
        CHECK(write_private_file(file, bad, error));
        CHECK(!load_link(file, link, exists, error) && exists);
    }
}

// The official server accepts only a linked account's ticket: an unlinked launch is stopped before
// the game starts, and a failed ticket fetch no longer falls back to the name sign-in there.
static void ticket_required_servers() {
    CHECK(server_requires_ticket("play.magtest.online"));
    CHECK(server_requires_ticket("PLAY.MAGTEST.ONLINE"));
    CHECK(!server_requires_ticket("play212.magtest.online"));  // the other build's world (this build is v1.0)
    CHECK(!server_requires_ticket("127.0.0.1"));
    CHECK(!server_requires_ticket("play.example.org"));
    CHECK(!server_requires_ticket(""));
    CHECK(!falls_back_to_name_sign_in("play.magtest.online"));
    CHECK(falls_back_to_name_sign_in("192.0.2.5"));
    const std::string message = link_required_message("Play.MagTest.Online", "Click Link Account.");
    CHECK(message.rfind("play.magtest.online accepts only players signed in with a magtest.online account", 0) == 0);
    CHECK(message.find("Click Link Account.") != std::string::npos);
    CHECK(message.find("https://magtest.online") != std::string::npos);
}

// The launcher's endless sign-in retry is bounded (player_sign_in_refusal.h).
static void sign_in_attempts(const fs::path &scratch) {
    CHECK(mag::sign_in_attempt_limit(nullptr) == 3);
    CHECK(mag::sign_in_attempt_limit("") == 3);
    CHECK(mag::sign_in_attempt_limit("5") == 5);
    CHECK(mag::sign_in_attempt_limit("0") == 0);
    for (const char *bad : {"-1", "x", "3x", " 3", "99999999999"}) CHECK(mag::sign_in_attempt_limit(bad) == 3);
    {
        mag::SignInAttempts attempts(3);
        CHECK(!attempts.result(1, 0xC) && !attempts.result(1, 0xC));
        CHECK(!attempts.result(2, 0));  // accepted: the count starts again
        CHECK(!attempts.result(1, 0xC) && !attempts.result(1, 0xC));
        CHECK(!attempts.result(0, 0xC) && !attempts.result(1, 0) && !attempts.result(3, 0x5));  // not refusals
        CHECK(attempts.result(1, 0xD) && attempts.failed() == 3);
        CHECK((attempts.errors() == std::vector<std::pair<unsigned, unsigned>>{{0xC, 2}, {0xD, 1}}));
        mag::SignInAttempts endless(0);
        for (int i = 0; i < 50; ++i) CHECK(!endless.result(1, 0xC));
    }
    // Why it failed: each way a sign-in ends, as (error code, connections tried, bytes received).
    using Why = mag::SignInFailure;
    struct Attempt { unsigned error; unsigned long long connects, received; };
    const auto run = [](const std::vector<Attempt> &attempts, bool known = true) {
        mag::SignInAttempts failures(3);
        mag::SignInTraffic traffic; traffic.known = known;
        for (const Attempt &a : attempts) {
            if (known) { traffic.connects += a.connects; traffic.received += a.received; }
            failures.result(1, a.error, traffic);
        }
        return failures;
    };
    const auto why = [&](std::vector<Attempt> attempts, bool known = true) { return run(attempts, known).why(); };
    const auto always = [&](Attempt a, bool known = true) { return why({a, a, a}, known); };
    CHECK(always({4, 1, 0}) == Why::Unreachable);     // connection refused: nothing listens there
    CHECK(always({1, 1, 0}) == Why::Unreachable);     // the attempt failed (no route, network off)
    CHECK(always({8, 0, 0}) == Why::Unreachable);     // no network: only a lost link gives this code
    CHECK(always({8, 1, 300}) == Why::Unreachable && always({8, 0, 0}, false) == Why::Unreachable);
    CHECK(why({{8, 0, 0}, {4, 1, 0}, {1, 1, 0}}) == Why::Unreachable);  // offline, however it shows
    CHECK(always({2, 1, 0}) == Why::Unreachable);     // no answer in time
    CHECK(always({4, 1, 300}) == Why::Unclear);       // the server closed the connection half-way
    CHECK(always({2, 1, 300}) == Why::Unclear);       // it answered the greeting, then nothing
    CHECK(always({12, 1, 300}) == Why::Refused);      // it said no: no ticket, expired, another server's
    // No connection was tried: nothing is known about the game server.
    // Code 1 with neither a lookup nor a connection is a ticket request that still waited. A failed
    // name lookup would look the same; the launch does that lookup before the game starts.
    CHECK(always({1, 0, 0}) == Why::Unclear);
    CHECK(always({2, 0, 0}) == Why::Unclear);         // no ticket in time
    CHECK(always({4, 0, 0}) == Why::Unclear);
    CHECK(always({10, 0, 0}) == Why::Unclear);        // the ticket request failed
    CHECK(always({14, 1, 300}) == Why::Unclear);      // an answer the launcher did not understand
    for (unsigned error : {1u, 2u, 4u, 10u}) CHECK(always({error, 1, 300}, false) == Why::Unclear);  // no socket counters
    CHECK(always({12, 0, 0}, false) == Why::Refused);
    CHECK(why({{12, 1, 300}, {4, 1, 0}, {4, 1, 0}}) == Why::Unclear);  // refused, then the server went down
    CHECK(why({{4, 1, 0}, {4, 1, 0}, {12, 1, 300}}) == Why::Unclear);  // the server came back, and refused
    CHECK(why({{12, 1, 300}, {8, 0, 0}, {8, 0, 0}}) == Why::Unclear);  // refused, then offline
    CHECK(why({{8, 0, 0}, {8, 0, 0}, {12, 1, 300}}) == Why::Unclear);  // offline, then refused
    CHECK(why({{2, 0, 0}, {1, 0, 0}, {4, 1, 0}}) == Why::Unclear);     // the ticket never came, then no server
    CHECK(why({{4, 1, 300}, {4, 1, 0}, {4, 1, 0}}) == Why::Unclear);   // the server went down while signing in
    {
        mag::SignInAttempts attempts(3);  // an accepted sign-in clears the cause as well as the count
        attempts.result(1, 12, {true, 1, 300});
        attempts.result(2, 0, {true, 2, 900});
        CHECK(!attempts.result(1, 4, {true, 3, 900}) && !attempts.result(1, 4, {true, 4, 900}));
        CHECK(attempts.result(1, 4, {true, 5, 900}) && attempts.why() == Why::Unreachable && attempts.failed() == 3);
    }
    // Only a refusal says the server refused, and only an unreachable server says nothing of accounts.
    const auto notice = [&](std::vector<Attempt> attempts, const std::string &server, bool ticket) {
        return mag::sign_in_stopped_notice(run(attempts), server, ticket);
    };
    for (bool ticket : {false, true}) {
        const std::string server = "play.example.org", account = ticket ? "check your account on the account portal" : "link your magtest.online account";
        const std::string down = notice({{4, 1, 0}, {4, 1, 0}, {4, 1, 0}}, server, ticket);
        CHECK(down.rfind("MAG couldn't reach the game server play.example.org (3 tries, error 00000004)", 0) == 0);
        CHECK(down.find("Check your internet connection, or the server may be down.") != std::string::npos);
        CHECK(down.find("account") == std::string::npos && down.find("refused") == std::string::npos);
        const std::string offline = notice({{8, 0, 0}, {8, 0, 0}, {8, 0, 0}}, server, ticket);
        CHECK(offline.rfind("MAG couldn't reach the game server play.example.org (3 tries, error 00000008)", 0) == 0);
        CHECK(offline.find("account") == std::string::npos);
        // Mixed causes and lost connections: both advices, and every code with its own count.
        const struct { std::vector<Attempt> attempts; const char *what; } both[] = {
            {{{4, 1, 300}, {4, 1, 300}, {4, 1, 300}}, "(3 tries, error 00000004)"},
            {{{12, 1, 300}, {4, 1, 0}, {4, 1, 0}}, "(3 tries, error 0000000C once, 00000004 twice)"},
            {{{4, 1, 0}, {4, 1, 0}, {12, 1, 300}}, "(3 tries, error 00000004 twice, 0000000C once)"},
            {{{4, 1, 0}, {12, 1, 300}, {4, 1, 0}}, "(3 tries, error 00000004 twice, 0000000C once)"},
            {{{12, 1, 300}, {8, 0, 0}, {8, 0, 0}}, "(3 tries, error 0000000C once, 00000008 twice)"},
            {{{1, 0, 0}, {1, 0, 0}, {1, 0, 0}}, "(3 tries, error 00000001)"},
        };
        for (const auto &c : both) {
            const std::string text = notice(c.attempts, server, ticket);
            CHECK(text.rfind("MAG couldn't finish signing in to the game server play.example.org " + std::string(c.what), 0) == 0);
            CHECK(text.find("Check your internet connection") != std::string::npos && text.find("refused") == std::string::npos);
            CHECK(text.find(account) != std::string::npos);
        }
        // One cause under two codes keeps its text.
        CHECK(notice({{2, 1, 0}, {4, 1, 0}, {4, 1, 0}}, server, ticket).rfind(
                  "MAG couldn't reach the game server play.example.org (3 tries, error 00000002 once, 00000004 twice)", 0) == 0);
    }
    CHECK(notice({{2, 1, 0}}, "", false).rfind("MAG couldn't reach the game server (1 try, error 00000002)", 0) == 0);
    CHECK(notice({{4, 1, 0}, {4, 1, 0}, {4, 1, 0}, {2, 1, 0}}, "", false).find("(4 tries, error 00000004 3 times, 00000002 once)") != std::string::npos);
    const std::string name_profile = notice({{12, 1, 300}, {12, 1, 300}, {12, 1, 300}}, "play.example.org", false);
    CHECK(name_profile.find("refused MAG's sign-in 3 times (error 0000000C)") != std::string::npos);
    CHECK(name_profile.find("link your magtest.online account in MAG Settings (Account)") != std::string::npos);
    CHECK(notice({{12, 1, 300}}, "", true).find("1 time (error 0000000C)") != std::string::npos);
    CHECK(notice({{12, 1, 300}, {12, 1, 300}, {12, 1, 300}}, "", true).find("Restart MAG") != std::string::npos);
    // No ticket refill: the note goes straight to the player folder, where the supervisors look.
    const fs::path owned = scratch / "stopped";
    fs::create_directories(owned);
    mag::leave_sign_in_stopped_notice(owned, "", "stopped note", true, 0);
    CHECK(read(owned / "sign-in-notice.txt") == "stopped note\n");
    CHECK(!fs::exists(owned / "sign-in-notice.txt.new"));
    // A problem with the game files takes the same route in its own file, and is taken once.
    std::string told;
    CHECK(!take_game_notice(owned / "portal-ticket.bin", told) && told.empty());
    mag::leave_game_notice(owned, "earlier map note");
    mag::leave_game_notice(owned, "map note");
    CHECK(!fs::exists(owned / "game-notice.txt.new"));
    CHECK(take_game_notice(owned / "portal-ticket.bin", told) && told == "map note");
    CHECK(!take_game_notice(owned / "portal-ticket.bin", told) && !fs::exists(owned / "game-notice.txt"));
    mag::leave_game_notice(owned, "map note");
    mag::clear_game_notice(owned);
    mag::clear_game_notice(owned);  // nothing left: no error
    CHECK(!fs::exists(owned / "game-notice.txt"));
    CHECK(read(owned / "sign-in-notice.txt") == "stopped note\n");
    fs::remove(owned / "sign-in-notice.txt");
    // With the refill: the refused marker goes first, and the refill's own note (it asked the
    // portal why) is kept.
    const fs::path ticket = owned / "portal-ticket.bin";
    std::thread refill([&] {
        for (int i = 0; i < 200 && !fs::exists(mag::refused_sign_in_marker(ticket)); ++i)
            std::this_thread::sleep_for(std::chrono::milliseconds(10));
        std::ofstream(owned / "sign-in-notice.txt") << "relink note\n";
        fs::remove(mag::refused_sign_in_marker(ticket));
    });
    mag::leave_sign_in_stopped_notice(owned, ticket, "stopped note", true, 5000);
    refill.join();
    CHECK(read(owned / "sign-in-notice.txt") == "relink note\n");
    // A refill that never answers: the marker stays for it, and this note is written after the wait.
    fs::remove(owned / "sign-in-notice.txt");
    mag::leave_sign_in_stopped_notice(owned, ticket, "stopped note", true, 100);
    CHECK(fs::exists(mag::refused_sign_in_marker(ticket)) && mag::refused_sign_in_note(ticket).empty());
    CHECK(read(owned / "sign-in-notice.txt") == "stopped note\n");
}

// Tickets as the portal issues them, for one MAG session with a clock the test moves. Tickets are told
// apart by a serial number in their nonce; their bytes are never printed.
struct FakePortal {
    std::atomic<int> issued{0}, status{200};
    std::atomic<long long> lifetime{43200};
    std::string audience = "play.magtest.online";
};
struct PortalTransport : Transport {
    explicit PortalTransport(FakePortal &p) : fake(p) {}
    FakePortal &fake;
    Response post(const std::string &, const std::string &body, const Headers &) override {
        switch (fake.status.load()) {
        case 0: return {0, "", "no network"};
        case 401: return {401, "{\"error\":\"invalid_token\"}", ""};
        case 403: return {403, "{\"error\":\"banned\",\"reason\":\"griefing\"}", ""};
        }
        const std::string audience = body.find("other.example.org") != std::string::npos ? "other.example.org" : fake.audience;
        std::string bytes = make_ticket(audience, "Rook_7");
        const long long issued_at = 1700000000, expires_at = issued_at + fake.lifetime;  // the portal's clock is its own
        for (int i = 0; i < 8; i++) { bytes[6 + i] = char(issued_at >> (56 - 8 * i)); bytes[14 + i] = char(expires_at >> (56 - 8 * i)); }
        bytes[26] = char(++fake.issued);
        return {200, ticket_reply(bytes, "Rook_7", audience), ""};
    }
};
static int serial(const std::string &bytes) { return bytes.size() > 26 ? static_cast<unsigned char>(bytes[26]) : 0; }

static void ticket_times() {
    std::string bytes = make_ticket("play.magtest.online", "Rook_7");
    CHECK(ticket_lifetime(bytes) == 100);
    bytes[12] = 1; CHECK(ticket_lifetime(bytes) == 0);           // over before it began
    bytes[12] = 0; bytes[16] = 1; CHECK(ticket_lifetime(bytes) == 43200);  // never more than the format allows
    CHECK(ticket_lifetime("MAGT") == 0);
    const long long a = ticket_clock(); std::this_thread::sleep_for(std::chrono::milliseconds(1100));
    CHECK(ticket_clock() > a && ticket_clock() - a < 60);
}

static void reuse(const fs::path &scratch) {
    const fs::path folder = scratch / "reuse", file = folder / "portal-ticket.bin", link_file = link_path(folder / "settings.json");
    const fs::path notice = sign_in_notice_path(file);
    std::string error;
    CHECK(save_link(link_file, {portal, token, "Rook_7"}, error));
    FakePortal fake;
    std::atomic<long long> now{5000};
    SessionTicket session;
    std::atomic<int> reads{0};
    const RefillClock clock{now, reads, &session};
    session.clock = clock;
    std::unique_ptr<TicketRefill> running;
    std::string log; std::mutex log_lock;
    const auto phase = [&](const std::string &to = server) {
        running.reset();
        reads = 0;
        PortalTransport transport(fake);
        const LaunchTicket ticket = prepare_phase_ticket(session, transport, link_file, file, portal, to, "Link it again.");
        if (ticket.state == LaunchTicket::State::Ready)
            running = start_ticket_refill([&] { return std::make_unique<PortalTransport>(fake); }, link_file, file, portal, to, "Link it again.",
                                          ticket.expires_at, [&](const std::string &line) { std::lock_guard<std::mutex> hold(log_lock); log += line + "\n"; }, &session);
        return ticket;
    };
    // A sign-in: which ticket the game got. Returns once the refill has put the next one there.
    const auto sign_in = [&] { std::string got; CHECK(take_within(file, got, kWait)); CHECK(present_within(file, kWait)); return serial(got); };
    const auto failed = [&](mag::FailedSignIn kind) {
        mag::mark_refused_sign_in(file, "UI_Error", "", kind);
        CHECK(gone_within(mag::refused_sign_in_marker(file), kWait));
        // The marker goes before fetch(), and fake.issued advances before the rename.
        clock.wait_for_poll();
    };
    const auto start_over = [&] { running.reset(); session.clear(); fake.issued = 0; fake.status = 200; fake.lifetime = 43200; std::error_code c; fs::remove(notice, c); };
    using Kind = mag::FailedSignIn;

    {   // launcher to engine: one ticket, eight sign-ins, counted across the phases
        CHECK(phase().state == LaunchTicket::State::Ready);
        CHECK(sign_in() == 1 && sign_in() == 1);
        std::string got; CHECK(take_within(file, got, kWait) && serial(got) == 1);  // the launcher's last act: counted at the end
        const LaunchTicket engine = phase();
        CHECK(engine.state == LaunchTicket::State::Ready && engine.player_name == "Rook_7" && fake.issued == 1);
#ifndef _WIN32
        struct stat st{}; CHECK(stat(file.c_str(), &st) == 0 && (st.st_mode & 0777) == 0600);
#endif
        for (int i = 0; i < 5; i++) CHECK(sign_in() == 1);
        CHECK(sign_in() == 2 && fake.issued == 2);  // the ninth
        CHECK(session.taken == 1);
        for (int i = 0; i < 12; i++) phase();       // a phase that ends with its ticket untouched uses nothing
        CHECK(session.taken == 1 && sign_in() == 2 && fake.issued == 2);
    }
    {   // less than 30 minutes left: replaced while it waits; and in a phase start
        start_over(); phase(); CHECK(sign_in() == 1);
        now += 43200 - 1801; clock.wait_for_poll(); CHECK(fake.issued == 1 && sign_in() == 1);
        now += 2; clock.wait_for_poll(); CHECK(fake.issued == 2 && sign_in() == 2);
        running.reset(); now += 43200 - 1799; phase(); CHECK(fake.issued == 3 && sign_in() == 3);
        fake.lifetime = 600; start_over(); fake.lifetime = 600; phase();  // a portal with short tickets: at half
        now += 299; clock.wait_for_poll(); CHECK(fake.issued == 1 && serial(read(file)) == 1);
        now += 2; clock.wait_for_poll(); CHECK(fake.issued == 2 && serial(read(file)) == 2);
    }
    {   // sleep, for longer than the ticket lives and with no network after it: never the expired one
        start_over(); phase(); CHECK(sign_in() == 1);
        fake.status = 0; now += 43201; clock.wait_for_poll();
        std::error_code code; CHECK(!fs::exists(file, code));
        CHECK(read(notice).find("Your MAG sign-in expired") == 0);
        fake.status = 200; now += 5; CHECK(sign_in() == 2); CHECK(!fs::exists(notice, code));
    }
    {   // another account, another server, unlinked: never the old ticket
        start_over(); phase(); CHECK(sign_in() == 1);
        std::string other = token; other.back() = 'X';
        CHECK(save_link(link_file, {portal, other, "Rook_7"}, error));  // linked again in MAG Settings while playing
        std::string got; CHECK(take_within(file, got, kWait));           // the one that already waited
        CHECK(present_within(file, kWait) && sign_in() == 2);
        phase("other.example.org"); CHECK(fake.issued == 3 && session.audience == "other.example.org");
        phase(); CHECK(fake.issued == 4 && session.audience == "play.magtest.online");
        std::error_code code; running.reset(); fs::remove(link_file, code);
        CHECK(phase().state == LaunchTicket::State::NotLinked && fake.issued == 4);
        CHECK(save_link(link_file, {portal, token, "Rook_7"}, error));
    }
    {   // one refusal: a new ticket at once
        start_over(); phase(); CHECK(sign_in() == 1);
        failed(Kind::Refused); CHECK(fake.issued == 2 && sign_in() == 2);
        CHECK(read(notice) == "Your MAG sign-in was refused by the game server. Restart MAG to sign in again.\n");
        now += 121; clock.wait_for_poll(); failed(Kind::Refused); CHECK(fake.issued == 3);  // that one worked: a first refusal again
        CHECK(sign_in() == 3);  // the game shows its menu after a refusal: worked too, without any wait
        { std::ofstream(mag::completed_sign_in_marker(file)) << "UI_MainMenu\n"; }
        CHECK(gone_within(notice, kWait)); clock.wait_for_poll();
        CHECK(sign_in() == 3); failed(Kind::Refused); CHECK(fake.issued == 4 && serial(read(file)) == 4);
        // The launcher's own retry: the refused ticket is gone before it can take it again, and no note.
        start_over(); phase(); CHECK(sign_in() == 1);
        mag::report_refused_try(file, kWait);
        std::string got; CHECK(take_within(file, got, kWait) && serial(got) == 2);
        std::error_code code; CHECK(!fs::exists(notice, code));
        fake.status = 0; start_over(); phase(); CHECK(sign_in() == 1); fake.status = 0;  // with the portal down: the old one again
        mag::report_refused_try(file, kWait); CHECK(sign_in() == 1);
    }
    {   // refused again and again: each new ticket waits longer, the game never does
        start_over(); phase(); CHECK(sign_in() == 1);
        failed(Kind::Refused); CHECK(fake.issued == 2);
        int have = 2;
        for (long long wait : {60, 120, 300, 600, 600}) {
            for (int i = 0; i < 3; i++) { CHECK(sign_in() == have); failed(Kind::Refused); }  // more refusals add nothing
            now += wait - 1; clock.wait_for_poll(); CHECK(fake.issued == have);
            now += 1; clock.wait_for_poll(); CHECK(fake.issued == ++have && serial(read(file)) == have);
        }
        for (int i = 0; i < 12; i++) { CHECK(sign_in() == have); if (!i) failed(Kind::Refused); }  // past eight: still no new one
        // The launcher giving up asks the portal at once, whatever the wait: its answer is the note.
        fake.status = 403;
        mag::leave_sign_in_stopped_notice(folder, file, "stopped", true, kWait); running.reset();
        CHECK(read(notice).find("griefing") != std::string::npos && session.bytes.empty());
    }
    {   // the server restarts and answers nothing: no refusal, nothing fetched, nothing to wait for later
        start_over(); phase(); CHECK(sign_in() == 1);
        for (int i = 0; i < 5; i++) { failed(Kind::Unanswered); CHECK(sign_in() == 1); now += 20; }
        CHECK(fake.issued == 1);
        failed(Kind::Refused); CHECK(fake.issued == 2);  // the first refusal still counts as the first
        CHECK(sign_in() == 2); failed(Kind::Unanswered); CHECK(fake.issued == 2 && sign_in() == 2);
    }
    {   // the portal is down: a ticket that still works is used on, also past eight sign-ins
        start_over(); phase(); fake.status = 0;
        for (int i = 0; i < 10; i++) CHECK(sign_in() == 1);
        CHECK(phase().state == LaunchTicket::State::Ready && sign_in() == 1);
        fake.status = 200; now += 61; clock.wait_for_poll(); CHECK(sign_in() == 1 && sign_in() == 2);
    }
    {   // unlinked on the website: found at the next fetch, with today's text, and the ticket is forgotten
        start_over(); phase(); fake.status = 401; CHECK(sign_in() == 1);
        failed(Kind::Refused); running.reset();
        CHECK(read(notice).find("Link your account again in MAG Settings") != std::string::npos && session.bytes.empty());
    }
    CHECK(log.find("MAGT") == std::string::npos && log.find(std::string(16, 'n')) == std::string::npos && log.find(token) == std::string::npos);
}

// The engine's own evidence: an error screen with nothing received since the ticket was taken.
static void unanswered(const fs::path &scratch) {
    const fs::path file = scratch / "unanswered" / "portal-ticket.bin";
    std::string error; std::error_code code;
    using mag::ErrorScreen;
    const auto taken = [&](const char *value) {
        CHECK(write_private_file(mag::sign_in_taken_stamp(file), value, error)); fs::remove(file, code);
    };
    taken("one");
    mag::SignInProgress game(file);
    CHECK(game.screen_started("UI_Splash", 60, {true, 1, 500}) == ErrorScreen::None);
    taken("two");
    CHECK(game.screen_started("UI_Character_Master", 60, {true, 2, 500}) == ErrorScreen::None);
    CHECK(game.screen_started("UI_Error", 60, {true, 3, 500}) == ErrorScreen::SignInUnanswered);
    CHECK(mag::failed_sign_in_kind(file) == mag::FailedSignIn::Unanswered);
    taken("three");  // the server is back: it answers, and refuses
    CHECK(game.screen_started("UI_Splash", 60, {true, 4, 900}) == ErrorScreen::None);
    CHECK(game.screen_started("UI_Error", 60, {true, 4, 900}) == ErrorScreen::SignInRefused);
    CHECK(mag::failed_sign_in_kind(file) == mag::FailedSignIn::Refused);
    taken("four");   // no counters: as before
    CHECK(game.screen_started("UI_Error") == ErrorScreen::SignInRefused);
    mag::mark_refused_sign_in(file, "x", "note", mag::FailedSignIn::Stopped);
    CHECK(mag::failed_sign_in_kind(file) == mag::FailedSignIn::Stopped && mag::refused_sign_in_note(file) == "note");
}

int main(int argc, char **argv) {
    if (argc != 2) return 2;
    ticket_required_servers();
    sign_in_attempts(argv[1]);
    urls();
    json();
    ticket_times();
    base64_decoding();
    linking();
    tickets();
    storage_and_launch(argv[1]);
    token_import(argv[1]);
    handwritten_link(argv[1]);
    refill(argv[1]);
    reuse(argv[1]);
    unanswered(argv[1]);
    if (failures) { std::fprintf(stderr, "%d portal checks failed\n", failures); return 1; }
    std::puts("portal link and ticket checks passed");
    return 0;
}
