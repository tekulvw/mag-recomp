// src/v212_stats_hooks.cpp with made-up guest memory, stand-ins for the engine's functions and a
// fake transport: v212_stats_hooks_fixture <mode>.
#include "ppu_recomp.h"
#include "v212_stats_hooks.h"
#include "player_portal.h"
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <mutex>
#include <string>
#include <thread>
#include <vector>
#define CHECK(x) do { if (!(x)) { std::fprintf(stderr, "line %d: %s\n", __LINE__, #x); std::exit(1); } } while (0)

static std::vector<uint8_t> memory(0x1800000);
uint8_t* vm_base = memory.data();
uint32_t ppu_vm_size = 0x1800000;
static std::map<uint32_t, void (*)(ppu_context*)> callbacks;
uint8_t vm_read8(uint64_t a) { return memory.at(a); }
uint16_t vm_read16(uint64_t a) { return uint16_t(vm_read8(a) << 8 | vm_read8(a + 1)); }
uint32_t vm_read32(uint64_t a) { return uint32_t(vm_read16(a)) << 16 | vm_read16(a + 2); }
void vm_write8(uint64_t a, uint8_t b) { memory.at(a) = b; }
void vm_write32(uint64_t a, uint32_t b) { for (int i = 0; i < 4; ++i) vm_write8(a + i, uint8_t(b >> (24 - i * 8))); }
void ppu_register_function(uint64_t a, void (*f)(ppu_context*)) { callbacks[uint32_t(a)] = f; }

static std::map<uint32_t, int> original;  // calls of the engine's own functions
static uint64_t begin_result = 1;
void func_008538CC(ppu_context* c) { ++original[0x8538cc]; c->gpr[3] = begin_result; }
void func_0085580C(ppu_context* c) { ++original[0x85580c]; c->gpr[3] = 1; }
void func_00855660(ppu_context* c) { ++original[0x855660]; c->gpr[3] = 2; }
void func_00854DE0(ppu_context* c) { ++original[0x854de0]; c->gpr[3] = 0; }
void func_008551D0(ppu_context* c) { ++original[0x8551d0]; c->gpr[3] = 0; }
void func_0085506C(ppu_context* c) { ++original[0x85506c]; c->gpr[3] = 1; }

static std::mutex lock;
static std::vector<std::string> urls, cookies;
namespace mag::portal {
struct Fake : Transport {
    Response post(const std::string& u, const std::string& b, const Headers& h) override { return send("POST", u, b, h); }
    Response send(const std::string&, const std::string& url, const std::string&, const Headers& headers) override {
        std::lock_guard<std::mutex> l(lock);
        urls.push_back(url);
        const auto* cookie = find_header(headers, "cookie");
        cookies.push_back(cookie ? *cookie : "");
        Response r; r.status = 200; r.body = "<answer/>"; r.headers = {{"Set-Cookie", "S=made-up"}};
        return r;
    }
};
std::unique_ptr<Transport> make_platform_transport() { return std::make_unique<Fake>(); }
}

constexpr uint32_t request = 0x10000, connection = 0x20000, buffer = 0x30000, count = 0x40000, ended = 0x40010;
struct Entry { uint32_t code, descriptor, slot; };
constexpr Entry entries[] = {{0x8538cc, 0x15d1288, 0x1575898}, {0x85580c, 0x15d1318, 0x1575908}, {0x855660, 0x15d1310, 0x157590c},
                             {0x854de0, 0x15d12f8, 0x1575910}, {0x8551d0, 0x15d1308, 0x1575914}, {0x85506c, 0x15d1300, 0x1575918}};
void text(uint32_t at, const char* s) { do vm_write8(at++, uint8_t(*s)); while (*s++); }
void address(const char* scheme, const char* host, unsigned port) {
    text(request + 0x34, scheme); text(request + 0x44, host);
    vm_write8(request + 0xc4, uint8_t(port >> 8)); vm_write8(request + 0xc5, uint8_t(port));
    vm_write32(request + 0x0c, connection);
}
uint64_t call(uint32_t code, uint64_t a = 0, uint64_t b = 0, uint64_t c = 0, uint64_t d = 0, uint64_t e = 0) {
    ppu_context ctx; ctx.gpr[1] = 0x7000; ctx.gpr[2] = 0x160c978; ctx.lr = 0xabc;
    ctx.gpr[3] = a; ctx.gpr[4] = b; ctx.gpr[5] = c; ctx.gpr[6] = d; ctx.gpr[7] = e;
    callbacks.at(code)(&ctx);
    CHECK(ctx.gpr[1] == 0x7000 && ctx.gpr[2] == 0x160c978 && ctx.lr == 0xabc);
    return ctx.gpr[3];
}
std::string host() { return reinterpret_cast<char*>(vm_base + request + 0x44); }
uint64_t send(const std::string& s) {
    std::memcpy(vm_base + buffer, s.data(), s.size());
    return call(0x854de0, connection, buffer, s.size(), count);
}
std::string receive_all() {
    std::string out;
    const auto until = std::chrono::steady_clock::now() + std::chrono::seconds(20);
    while (std::chrono::steady_clock::now() < until) {
        vm_write32(count, 77); vm_write8(ended, 9);
        CHECK(call(0x8551d0, connection, buffer, 16, count, ended) == 1);
        const auto n = vm_read32(count);
        CHECK(n <= 16 && vm_read8(ended) <= 1 && !(n && vm_read8(ended)));  // never data and the end at once
        if (vm_read8(ended)) return out;
        out.append(reinterpret_cast<char*>(vm_base + buffer), n);
        if (!n) std::this_thread::sleep_for(std::chrono::milliseconds(1));
    }
    CHECK(!"no answer"); return "";
}
const std::string login = "POST /svo/account/SP_Login_Submit_MAG.do?sig=ff HTTP/1.0\r\nContent-Length: 4\r\n\r\nfake";
const std::string stats = "GET /svo/stats/Stats_CareerStatsByID.do?PlayerID=5&gameMode=0 HTTP/1.0\r\n\r\n";
std::string exchange(const std::string& r) {
    address("https", "mag-stats.invalid", 443);
    CHECK(call(0x8538cc, request) == 1 && host() == "224.0.0.1");
    CHECK(call(0x85580c, connection, 443) == 1 && call(0x855660, connection) == 1);
    CHECK(send(r) == 1 && vm_read32(count) == r.size());
    const auto answer = receive_all();
    CHECK(call(0x85506c, connection) == 1);
    return answer;
}
void never_connects() {
    CHECK(call(0x8538cc, request) == 1 && host() == "224.0.0.1");
    CHECK(call(0x85580c, connection, 443) == 1 && call(0x855660, connection) == 2);
    CHECK(send(login) == 0 && vm_read32(count) == 0 && call(0x8551d0, connection, buffer, 16, count, ended) == 0);
    CHECK(call(0x85506c, connection) == 1 && urls.empty());
    CHECK(original[0x8538cc] == 1 && original[0x85506c] == 1 && !original[0x85580c] && !original[0x855660] && !original[0x854de0] && !original[0x8551d0]);
}
int main(int argc, char** argv) {
    CHECK(argc == 2);
    const std::string mode = argv[1];
    for (const auto& e : entries) { vm_write32(e.slot, e.descriptor); vm_write32(e.descriptor, e.code); vm_write32(e.descriptor + 4, 0x160c978); }
    for (const char* name : {"MAG_V212_STATS_SERVICE", "MAG_LAB_STATS_HOST", "MAG_SERVER_ADDRESS"}) unsetenv(name);
    if (mode != "no-server") setenv("MAG_SERVER_ADDRESS", mode == "ip-server" ? "10.0.0.5" : "one.example.test", 1);
    if (mode == "off" || mode == "zero") {
        if (mode == "zero") setenv("MAG_V212_STATS_SERVICE", "0", 1);
        mag_v212_stats_register(); CHECK(callbacks.empty()); return 0;
    }
    setenv("MAG_V212_STATS_SERVICE", "1", 1);
    if (mode == "slot") vm_write32(0x1575910, 1);
    if (mode == "code") vm_write32(0x15d1308, 1);
    if (mode == "toc") vm_write32(0x15d1304, 1);
    mag_v212_stats_register();
    if (mode == "slot" || mode == "code" || mode == "toc") { CHECK(callbacks.empty()); return 0; }
    CHECK(callbacks.size() == 6);
    if (mode == "no-server" || mode == "ip-server") {  // the connection fails, without the engine looking the name up
        address("https", "mag-stats.invalid", 443);
        never_connects();
        return 0;
    }
    if (mode == "other") {
        // Any other address is the engine's business, whatever a server announces.
        struct { const char* scheme; const char* name; unsigned port; } others[] = {
            {"https", "evil.example.test", 443}, 
            {"https", "mag-stats.invalid.test", 443}, {"https", "one.example.test", 443}};
        int n = 0;
        for (const auto& o : others) {
            address(o.scheme, o.name, o.port);
            CHECK(call(0x8538cc, request) == 1 && host() == o.name);
            call(0x85580c, connection); call(0x855660, connection); CHECK(send(stats) == 0);
            CHECK(call(0x8551d0, connection, buffer, 16, count, ended) == 0); call(0x85506c, connection);
            ++n; for (const auto& e : entries) CHECK(original[e.code] == n);
        }
        // The reserved name with anything else wrong is never looked up either.
        struct { const char* scheme; const char* name; unsigned port; } wrong[] = {
            {"http", "mag-stats.invalid", 443}, {"https", "mag-stats.invalid", 444}, {"https", "mag-stats.invalid", 0}, {"http", "Mag-Stats.invalid.", 80}};
        for (const auto& o : wrong) { original.clear(); address(o.scheme, o.name, o.port); never_connects(); }
        // A begin that failed attaches nothing.
        begin_result = 0; address("https", "mag-stats.invalid", 443);
        CHECK(call(0x8538cc, request) == 0 && host() == "mag-stats.invalid");
        CHECK(call(0x855660, connection) == 2 && urls.empty());
        return 0;
    }
    if (mode == "lab") setenv("MAG_LAB_STATS_HOST", "lab.example.test:8443", 1);
    const std::string base = mode == "lab" ? "https://lab.example.test:8443/svo/" : "https://one.example.test:443/svo/";
    CHECK(exchange(login) == "HTTP/1.0 200 OK\r\nContent-Type: text/xml\r\nContent-Length: 9\r\nConnection: close\r\n\r\n<answer/>");
    CHECK(exchange(stats).find("<answer/>") != std::string::npos);
    CHECK(urls.size() == 2 && urls[0] == base + "account/SP_Login_Submit_MAG.do" && urls[1] == base + "stats/Stats_CareerStatsByID.do?PlayerID=5&gameMode=0");
    CHECK(cookies[0].empty() && cookies[1] == "S=made-up");
    CHECK(original[0x85506c] == 2 && !original[0x85580c] && !original[0x855660] && !original[0x854de0] && !original[0x8551d0]);
    if (mode == "lab") return 0;
    // Another server: nothing of the old session goes there.
    setenv("MAG_SERVER_ADDRESS", "two.example.test", 1);
    exchange(stats);
    CHECK(urls.size() == 3 && urls[2].rfind("https://two.example.test:443/", 0) == 0 && cookies[2].empty());
    // A connection object reused without a close, for another address: the engine's own again.
    address("https", "mag-stats.invalid", 443); call(0x8538cc, request);
    address("http", "other.example.test", 80); call(0x8538cc, request);
    CHECK(call(0x855660, connection) == 2);
    // Bad guest pointers and refused requests fail the request, nothing else.
    address("https", "mag-stats.invalid", 443); call(0x8538cc, request);
    CHECK(call(0x854de0, connection, 0x17ffff0, 0x100, count) == 0);
    CHECK(call(0x8551d0, connection, buffer, 16, 0, ended) == 0);
    CHECK(send("GET /elsewhere HTTP/1.0\r\n\r\n") == 0 && vm_read32(count) == 0);
    CHECK(call(0x8551d0, connection, buffer, 16, count, ended) == 0);
    CHECK(urls.size() == 3);
    return 0;
}
