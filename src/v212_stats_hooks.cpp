#include "v212_stats_hooks.h"
#include "mag_stats_service.h"
#include "ppu_recomp.h"
#include <cctype>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <memory>
#include <mutex>
#include <string>

extern "C" {
extern uint8_t* vm_base;
extern uint32_t ppu_vm_size;
void ppu_register_function(uint64_t, void (*)(ppu_context*));
}
void func_008538CC(ppu_context*);
void func_0085580C(ppu_context*);
void func_00855660(ppu_context*);
void func_00854DE0(ppu_context*);
void func_008551D0(ppu_context*);
void func_0085506C(ppu_context*);

namespace {
using mag::stats::Exchange;
using mag::stats::Service;

// A request's fields the adapter reads: its secure connection and its parsed address.
constexpr unsigned request_connection = 0x0c, request_url = 0x34;
constexpr unsigned url_host = 0x10, url_port = 0x90;
// A numeric address, for which the engine skips its name lookup. Its secure connection is replaced
// below, so nothing is sent there; and no system opens a TCP connection to a multicast address, so
// neither does the engine's plain one, which is used when the announced address is not https.
constexpr char unrouted[] = "224.0.0.1";
static_assert(sizeof unrouted <= sizeof "mag-stats.invalid", "written over the reserved name");

// By the engine's connection object. Never destroyed: game threads may still run at process exit.
std::mutex& table_mutex = *new std::mutex;
auto& table = *new std::map<uint32_t, std::shared_ptr<Exchange>>;

bool readable(uint64_t address, uint64_t length) {
    const uint64_t end = ppu_vm_size ? ppu_vm_size : UINT64_C(0x100000000);
    return vm_base && address && address < end && length <= end - address;
}
void log_line(const std::string& line) {
    std::fprintf(stderr, "[mag-stats] %s\n", line.c_str());
    std::fflush(stderr);
}
struct Active {
    std::mutex mutex;
    std::shared_ptr<Service> service;
    std::string host;
    int port = 0;
    bool reported = false, exiting = false;
};
Active& active = *new Active;  // never destroyed, as above

// The service for the server configured now, or null. A different server gets a new one: nothing of
// an earlier session (its cookie, its ticket) is carried over.
std::shared_ptr<Service> service() {
    std::lock_guard<std::mutex> lock(active.mutex);
    if (active.exiting) return nullptr;
    const auto target = mag::stats::resolve_target(std::getenv("MAG_SERVER_ADDRESS"), std::getenv("MAG_LAB_STATS_HOST"));
    const auto retire = [] { if (active.service) { active.service->stop(std::chrono::milliseconds(0)); active.service.reset(); } };
    if (!target.usable()) {
        if (!active.reported) log_line("off: " + target.problem);
        active.reported = true;
        retire();
        return nullptr;
    }
    if (!active.service || active.host != target.host || active.port != target.port) {
        retire();
        mag::stats::Settings settings;
        settings.target = target;
        settings.log = log_line;
        active.service = std::make_shared<Service>(std::move(settings));
        active.host = target.host; active.port = target.port;
        log_line(std::string("on") + (target.lab ? " (lab address)" : ""));
    }
    return active.service;
}
// At exit: no new requests, and a moment for the one in progress. The worker is not joined, so a
// slow server cannot hold the game up; what it runs must survive the exit without it.
void stop_at_exit() {
    std::shared_ptr<Service> last;
    {
        std::lock_guard<std::mutex> lock(active.mutex);
        active.exiting = true;
        last = std::move(active.service);
    }
    if (last) last->stop(std::chrono::milliseconds(500));
}
std::shared_ptr<Exchange> find(uint64_t connection) {
    std::lock_guard<std::mutex> lock(table_mutex);
    const auto found = table.find(uint32_t(connection));
    return found == table.end() ? nullptr : found->second;
}
void set(uint32_t connection, std::shared_ptr<Exchange> exchange) {
    std::shared_ptr<Exchange> old;  // released outside the lock
    std::lock_guard<std::mutex> lock(table_mutex);
    auto& slot = table[connection];
    old = std::move(slot);
    if (exchange) slot = std::move(exchange); else table.erase(connection);
}
// Guest text equal to `text`, ignoring case and, with `dot`, one final dot.
bool same_text(uint64_t at, const char* text, bool dot) {
    for (; *text; ++text, ++at) if (std::tolower(vm_read8(at)) != *text) return false;
    return !vm_read8(at) || (dot && vm_read8(at) == '.' && !vm_read8(at + 1));
}
bool is_reserved_name(uint64_t url) { return readable(url, url_port + 2) && same_text(url + url_host, mag::stats::reserved_host, true); }
bool is_service(uint64_t url) { return same_text(url, "https", false) && vm_read16(url + url_port) == mag::stats::reserved_port; }

// The engine starts a request: afterwards the request holds its address and its connection object.
void begin(ppu_context* ctx) {
    const uint64_t request = uint32_t(ctx->gpr[3]);
    func_008538CC(ctx);
    if (!(ctx->gpr[3] & 0xff) || !readable(request, request_url)) return;
    const uint32_t connection = vm_read32(request + request_connection);
    if (!connection) return;
    std::shared_ptr<Exchange> exchange;
    // The reserved name never reaches the engine's own lookup, which some networks would answer:
    // when it cannot be served (the service is off, or the address is not the exact one), the
    // exchange has no service and the connection fails.
    if (is_reserved_name(request + request_url)) exchange = std::make_shared<Exchange>(is_service(request + request_url) ? service() : nullptr);
    if (exchange)
        for (std::size_t i = 0; i < sizeof unrouted; ++i) vm_write8(request + request_url + url_host + i, uint8_t(unrouted[i]));
    // Also drops an exchange left by an earlier connection object at the same address.
    set(connection, std::move(exchange));
}
void connect(ppu_context* ctx) {
    if (!find(ctx->gpr[3])) return func_0085580C(ctx);
    ctx->gpr[3] = 1;
}
void connected(ppu_context* ctx) {
    const auto exchange = find(ctx->gpr[3]);
    if (!exchange) return func_00855660(ctx);
    ctx->gpr[3] = exchange->usable() ? 1 : 2;  // connected, or failed
}
// (connection, data, size, sent*)
void send(ppu_context* ctx) {
    const auto exchange = find(ctx->gpr[3]);
    if (!exchange) return func_00854DE0(ctx);
    const uint64_t data = uint32_t(ctx->gpr[4]), size = uint32_t(ctx->gpr[5]), sent = uint32_t(ctx->gpr[6]);
    bool taken = false;
    if (size <= 0x10000 && readable(data, size) && readable(sent, 4)) {
        taken = exchange->send(reinterpret_cast<const char*>(vm_base + data), std::size_t(size));
        vm_write32(sent, taken ? uint32_t(size) : 0);
    }
    ctx->gpr[3] = taken;
}
// (connection, buffer, capacity, received*, ended*)
void receive(ppu_context* ctx) {
    const auto exchange = find(ctx->gpr[3]);
    if (!exchange) return func_008551D0(ctx);
    const uint64_t buffer = uint32_t(ctx->gpr[4]), capacity = uint32_t(ctx->gpr[5]);
    const uint64_t received = uint32_t(ctx->gpr[6]), ended = uint32_t(ctx->gpr[7]);
    ctx->gpr[3] = 0;
    if (!readable(buffer, capacity) || !readable(received, 4) || !readable(ended, 1)) return;
    std::size_t count = 0;
    const auto result = exchange->receive(reinterpret_cast<char*>(vm_base + buffer), std::size_t(capacity), count);
    vm_write32(received, uint32_t(count));
    vm_write8(ended, result == Exchange::Read::End);
    ctx->gpr[3] = result != Exchange::Read::Failed;
}
void close(ppu_context* ctx) {
    set(uint32_t(ctx->gpr[3]), nullptr);
    func_0085506C(ctx);  // the object's own tidying; it has no open socket of ours
}

struct Entry { uint32_t code, descriptor, slot; void (*replacement)(ppu_context*); };
constexpr Entry entries[] = {
    {0x8538cc, 0x15d1288, 0x1575898, begin},     {0x85580c, 0x15d1318, 0x1575908, connect},
    {0x855660, 0x15d1310, 0x157590c, connected}, {0x854de0, 0x15d12f8, 0x1575910, send},
    {0x8551d0, 0x15d1308, 0x1575914, receive},   {0x85506c, 0x15d1300, 0x1575918, close},
};
}

extern "C" void mag_v212_stats_register() {
    const char* value = std::getenv("MAG_V212_STATS_SERVICE");
    if (!value || std::strcmp(value, "1")) return;
    for (const auto& entry : entries)
        if (!readable(entry.slot, 4) || !readable(entry.descriptor, 8) || vm_read32(entry.slot) != entry.descriptor ||
            vm_read32(entry.descriptor) != entry.code || vm_read32(entry.descriptor + 4) != 0x160c978) {
            std::fprintf(stderr, "[mag-stats] off: not the reviewed 2.12 engine\n");
            return;
        }
    for (const auto& entry : entries) ppu_register_function(entry.code, entry.replacement);
    std::atexit(stop_at_exit);
}
