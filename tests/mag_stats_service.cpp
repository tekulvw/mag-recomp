// src/mag_stats_service.cpp against a fake transport. Every address, ticket and cookie is made up.
#include "mag_stats_service.h"
#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <thread>
#include <vector>
using namespace mag::stats;
using Clock = std::chrono::steady_clock;
#define CHECK(x) do { if (!(x)) { std::fprintf(stderr, "line %d: %s\n", __LINE__, #x); std::exit(1); } } while (0)
namespace mag::portal { std::unique_ptr<Transport> make_platform_transport() { return nullptr; } }

struct Call { std::string method, url, body; mag::portal::Headers headers; };
struct World {
    std::mutex mutex;
    std::vector<Call> calls;
    std::vector<std::string> log;
    std::function<mag::portal::Response(const Call &, std::size_t)> answer;
    std::size_t count() { std::lock_guard<std::mutex> l(mutex); return calls.size(); }
    Call call(std::size_t i) { std::lock_guard<std::mutex> l(mutex); return calls.at(i); }
    std::string logged() { std::lock_guard<std::mutex> l(mutex); std::string s; for (auto &x : log) s += x + "\n"; return s; }
};
struct Fake : mag::portal::Transport {
    World &world;
    explicit Fake(World &w) : world(w) {}
    mag::portal::Response post(const std::string &u, const std::string &b, const mag::portal::Headers &h) override { return send("POST", u, b, h); }
    mag::portal::Response send(const std::string &m, const std::string &u, const std::string &b, const mag::portal::Headers &h) override {
        Call call{m, u, b, h};
        std::size_t index;
        { std::lock_guard<std::mutex> l(world.mutex); index = world.calls.size(); world.calls.push_back(call); }
        return world.answer(call, index);
    }
};
mag::portal::Response reply(int status, std::string body = "", mag::portal::Headers headers = {}) {
    mag::portal::Response r; r.status = status; r.body = std::move(body); r.headers = std::move(headers); return r;
}
std::shared_ptr<Service> make(World &world, int exchange_seconds = 25) {
    Settings s;
    s.target = resolve_target("game.example.test", nullptr);
    s.transport = [&world] { return std::make_unique<Fake>(world); };
    s.log = [&world](const std::string &l) { std::lock_guard<std::mutex> g(world.mutex); world.log.push_back(l); };
    s.exchange_seconds = exchange_seconds;
    return std::make_shared<Service>(std::move(s));
}
const std::string ticket = std::string("made-up\0ticket", 14);
std::string sign_in() {
    return "POST /svo/account/SP_Login_Submit_MAG.do?MediusAccountID=777001&MediusAccountName=SecretName&sig=abcdef HTTP/1.0\r\n"
           "Host: mag-stats.invalid\r\nX-SVOMac: 00aa11bb\r\nContent-Type: application/octet-stream\r\nContent-Length: 14\r\n\r\n" + ticket;
}
std::string career(int mode) {
    return "GET /svo/stats/Stats_CareerStatsByID.do?userContext=5&PlayerID=777002&gameMode=" + std::to_string(mode) +
           "&sig=abcdef HTTP/1.0\r\nHost: mag-stats.invalid\r\nCookie: game=own\r\nX-SVOMac: 00aa11bb\r\n\r\n";
}
const std::string sign_out = "GET /svo/account/Account_Logout.do?x=1 HTTP/1.0\r\nHost: mag-stats.invalid\r\n\r\n";
// What the game reads, or "FAILED".
std::string drain(Exchange &e, std::size_t step = 7) {
    std::string out;
    for (const auto until = Clock::now() + std::chrono::seconds(20); Clock::now() < until;) {
        std::vector<char> buffer(step);
        std::size_t n = 99;
        switch (e.receive(buffer.data(), step, n)) {
        case Exchange::Read::Failed: CHECK(!n); return "FAILED";
        case Exchange::Read::End: CHECK(!n); return out;
        case Exchange::Read::Data: CHECK(n && n <= step); out.append(buffer.data(), n); break;
        case Exchange::Read::Pending: CHECK(!n); std::this_thread::sleep_for(std::chrono::milliseconds(1));
        }
    }
    CHECK(!"no answer"); return "";
}
std::string run(std::shared_ptr<Service> s, const std::string &request) {
    Exchange e(s);
    return e.send(request.data(), request.size()) ? drain(e) : "FAILED";
}
std::string header(const Call &c, const char *name) { const auto *v = mag::portal::find_header(c.headers, name); return v ? *v : ""; }
bool has(const std::string &text, const std::string &part) { return text.find(part) != std::string::npos; }

void targets() {
    auto t = resolve_target("Play212.Example.test", nullptr);
    CHECK(t.usable() && t.host == "play212.example.test" && t.port == 443 && !t.lab);
    CHECK(resolve_target("play212.example.test", "").host == "play212.example.test");
    for (const char *bad : {"", "127.0.0.1", "10.0.0.5", "::1", "[::1]", "localhost", "host", "a.b:443", "a.b/x", "user@a.b", "a..b", "-a.b",
                            "a-.b", "a.b.", ".a.b", "a b.c", "a.b\r\nX: y", "1.2.3.0x4:1", "a.123"}) {
        const auto r = resolve_target(bad, nullptr);
        CHECK(!r.usable() && !r.problem.empty());
    }
    CHECK(!resolve_target(nullptr, nullptr).usable());
    t = resolve_target("play212.example.test", "lab.example.test:8443");
    CHECK(t.host == "lab.example.test" && t.port == 8443 && t.lab);
    CHECK(resolve_target(nullptr, "lab.example.test").port == 443);
    // An invalid lab address never falls back to the player's server.
    for (const char *bad : {"http://lab.example.test", "lab.example.test:0", "lab.example.test:65536", "lab.example.test:", "lab.example.test:4x", "127.0.0.1:8443", "localhost:1"})
        CHECK(!resolve_target("play212.example.test", bad).usable());
}
void parsing() {
    Request r; const char *why = nullptr;
    auto parse = [&](const std::string &s) { r = Request{}; return parse_request(s, r, why); };
    CHECK(parse(career(3)) == Parse::Complete);
    CHECK(r.query == "PlayerID=777002&gameMode=3" && r.path == "stats/Stats_CareerStatsByID.do" && r.body.empty());
    const auto login = sign_in();
    for (std::size_t n = 0; n < login.size(); ++n) CHECK(parse(login.substr(0, n)) == Parse::Incomplete);
    CHECK(parse(login) == Parse::Complete && r.query.empty() && r.body == ticket && r.kind == Kind::SignIn);
    CHECK(parse(sign_out) == Parse::Complete && r.query.empty() && r.kind == Kind::SignOut);
    CHECK(parse("GET /svo/stats/Stats_BinaryStatsDownload_Submit.do?blobType=1&accountID=9&gameMode=0 HTTP/1.0\r\n\r\n") == Parse::Complete);
    CHECK(r.query == "accountID=9&gameMode=0&blobType=1");
    auto get = [](const std::string &t) { return "GET " + t + " HTTP/1.0\r\n\r\n"; };
    const std::string c = "/svo/stats/Stats_CareerStatsByID.do";
    for (const auto &bad : {get("/other"), get("/svo/"), get("/svo/stats/Other.do"), get("/svo/../x"), get("https://evil.test" + c + "?PlayerID=1&gameMode=1"),
                            get("//evil.test" + c), get(c), get(c + "?PlayerID=1"), get(c + "?PlayerID=&gameMode=1"), get(c + "?PlayerID=1&PlayerID=2&gameMode=1"),
                            get(c + "?PlayerID=1%0d&gameMode=1"), get(c + "?PlayerID=-1&gameMode=1"), get(c + "?PlayerID=12345678901&gameMode=1"),
                            std::string("POST ") + c + "?PlayerID=1&gameMode=1 HTTP/1.0\r\n\r\n", std::string("junk\r\n\r\n"),
                            "GET " + c + "?PlayerID=1&gameMode=1 HTTP/1.0\r\nContent-Length: 5\r\n\r\nhello",
                            std::string("POST /svo/account/SP_Login_Submit_MAG.do HTTP/1.0\r\n\r\n"),
                            std::string("POST /svo/account/SP_Login_Submit_MAG.do HTTP/1.0\r\nContent-Length: 4097\r\n\r\n"),
                            std::string(70000, 'x')}) {
        why = nullptr;
        CHECK(parse(bad) == Parse::Refused && why);
    }
    CHECK(session_cookie("JSESSIONID=abc.DEF-1; Path=/svo; HttpOnly") == "JSESSIONID=abc.DEF-1");
    CHECK(session_cookie("t=a=b") == "t=a=b");
    for (const auto &bad : {std::string(""), std::string("x"), std::string("=x"), std::string("x="), std::string("a b=c"), std::string("a=b c"),
                            std::string("a=b\r\nX: y"), std::string("a=b,c=d"), "a=" + std::string(600, 'x')}) CHECK(session_cookie(bad).empty());
}
void flow() {
    World w;
    w.answer = [](const Call &c, std::size_t) {
        if (has(c.url, "SP_Login")) return reply(200, "<in/>", {{"Set-Cookie", "S=cookie-secret; Path=/"}, {"X-SVONonce", "n"}});
        if (has(c.url, "Logout")) return reply(200, "<out/>");
        return reply(200, "<stats>" + c.url.substr(c.url.size() - 1) + "</stats>");
    };
    auto s = make(w);
    CHECK(run(s, sign_in()) == "HTTP/1.0 200 OK\r\nContent-Type: text/xml\r\nContent-Length: 5\r\nConnection: close\r\n\r\n<in/>");
    // Several requests at once: answered in order, each on its own connection.
    Exchange a(s), b(s);
    const auto one = career(0), two = career(1);
    for (char ch : one) CHECK(a.send(&ch, 1));
    CHECK(b.send(two.data(), two.size()));
    CHECK(has(drain(b), "<stats>1</stats>")); CHECK(has(drain(a, 4096), "<stats>0</stats>"));
    CHECK(!a.send("x", 1));
    CHECK(w.count() == 3);
    const auto in = w.call(0), first = w.call(1);
    CHECK(in.method == "POST" && in.url == "https://game.example.test:443/svo/account/SP_Login_Submit_MAG.do" && in.body == ticket);
    CHECK(header(in, "content-type") == "application/octet-stream" && header(in, "cookie").empty());
    CHECK(first.method == "GET" && first.url == "https://game.example.test:443/svo/stats/Stats_CareerStatsByID.do?PlayerID=777002&gameMode=0");
    CHECK(header(first, "cookie") == "S=cookie-secret" && first.headers.size() == 2 && first.body.empty());
    CHECK(has(w.call(2).url, "gameMode=1"));
    // After the sign-out neither the cookie nor the ticket is used again.
    w.answer = [](const Call &c, std::size_t) { return has(c.url, "Logout") ? reply(200) : reply(401, "who"); };
    run(s, sign_out);
    CHECK(header(w.call(3), "cookie") == "S=cookie-secret");
    CHECK(has(run(s, career(2)), "HTTP/1.0 401 ")); CHECK(w.count() == 5 && header(w.call(4), "cookie").empty());
    // One line per request: nothing but method, path, status, time and size.
    const auto log = w.logged();
    CHECK(has(log, "POST account/SP_Login_Submit_MAG.do status=200 ms=") && has(log, "GET stats/Stats_CareerStatsByID.do status=200 ms="));
    for (const char *secret : {"ticket", "cookie", "secret", "77700", "SecretName", "abcdef", "00aa11bb", "PlayerID", "gameMode", "?", "example.test"}) CHECK(!has(log, secret));
    s->stop();
    CHECK(run(s, career(0)) == "FAILED" && w.count() == 5);
}
void one_new_sign_in() {
    World w;
    int sign_ins = 0; bool known = true, accept = true;
    w.answer = [&](const Call &c, std::size_t) {
        if (has(c.url, "SP_Login")) { ++sign_ins; if (!accept) return reply(403); return reply(200, "<in/>", {{"Set-Cookie", "S=" + std::to_string(sign_ins)}}); }
        if (!known) { known = accept; return reply(401); }
        return reply(200, "ok");
    };
    auto s = make(w);
    run(s, sign_in());
    known = false;  // the server restarted
    CHECK(has(run(s, career(0)), "200 OK"));
    CHECK(sign_ins == 2 && w.count() == 4 && w.call(2).body == ticket && header(w.call(3), "cookie") == "S=2");
    CHECK(has(w.logged(), "SP_Login_Submit_MAG.do (again) status=200"));
    // It refuses for good: one more sign-in, then none until the game itself signs in.
    known = false; accept = false;
    for (int i = 0; i < 4; ++i) CHECK(has(run(s, career(i)), "HTTP/1.0 401 "));
    CHECK(sign_ins == 3);
    accept = known = true;
    run(s, sign_in()); CHECK(has(run(s, career(0)), "200 OK")); CHECK(sign_ins == 4);
    // The sign-in works and every request is still refused: still one.
    const auto before = w.count(); int again = 0;
    w.answer = [&](const Call &c, std::size_t) { if (has(c.url, "SP_Login")) { ++again; return reply(200, "", {{"Set-Cookie", "S=x"}}); } return reply(401); };
    for (int i = 0; i < 4; ++i) CHECK(has(run(s, career(i)), "HTTP/1.0 401 "));
    CHECK(again == 1 && w.count() == before + 6);
    s->stop();
}
void failures() {
    World w;
    w.answer = [](const Call &, std::size_t) { return reply(302, "", {{"Location", "https://evil.test/"}}); };
    auto s = make(w);
    CHECK(run(s, career(0)) == "FAILED" && w.count() == 1 && has(w.logged(), "refused a redirect") && !has(w.logged(), "evil"));
    w.answer = [](const Call &, std::size_t) { return reply(500, "details"); };
    CHECK(run(s, career(0)) == "HTTP/1.0 500 Error\r\nContent-Type: text/xml\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
    const std::string bad = "GET /svo/elsewhere?sig=abcdef HTTP/1.0\r\n\r\n";
    CHECK(run(s, bad) == "FAILED" && w.count() == 2 && has(w.logged(), "refused a request: path not allowed") && !has(w.logged(), "elsewhere"));
    // Unreachable: what is already waiting fails with the request in progress; later ones try again.
    std::atomic<bool> go{false};
    w.answer = [&](const Call &, std::size_t) { while (!go) std::this_thread::sleep_for(std::chrono::milliseconds(1)); mag::portal::Response r; r.error = "cannot\r\nconnect"; return r; };
    Exchange a(s), b(s), c(s);
    const auto q = career(0);
    const auto began = Clock::now();
    CHECK(a.send(q.data(), q.size()) && b.send(q.data(), q.size()) && c.send(q.data(), q.size()));
    char buffer[8]; std::size_t n = 0;
    CHECK(a.receive(buffer, sizeof buffer, n) == Exchange::Read::Pending);
    CHECK(Clock::now() - began < std::chrono::seconds(1));  // the game's thread never waits
    go = true;
    CHECK(drain(a) == "FAILED" && drain(b) == "FAILED" && drain(c) == "FAILED" && w.count() == 3);
    CHECK(has(w.logged(), "status=0") && has(w.logged(), "error=cannot??connect"));
    CHECK(run(s, career(0)) == "FAILED" && w.count() == 4);
    s->stop();
    // A server that stalls: the game gets its failure at the exchange's own deadline.
    World slow; std::atomic<bool> release{false};
    slow.answer = [&](const Call &, std::size_t) { while (!release) std::this_thread::sleep_for(std::chrono::milliseconds(1)); return reply(200); };
    auto t = make(slow, 1);
    CHECK(run(t, career(0)) == "FAILED");
    {   // Closed before it was sent: not sent at all.
        Exchange gone(t); CHECK(gone.send(q.data(), q.size()));
    }
    release = true; CHECK(has(run(t, career(1)), "200 OK")); CHECK(slow.count() == 2);
    t->stop();
    Settings off; auto none = std::make_shared<Service>(std::move(off));
    CHECK(run(none, career(0)) == "FAILED");
}
int main() {
    targets(); parsing(); flow(); one_new_sign_in(); failures();
    std::puts("stats service checks passed");
}
