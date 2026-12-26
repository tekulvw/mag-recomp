#include "v212_frontend_trace.h"
#include "ppu_recomp.h"
#include "player_sign_in_refusal.h"
#include <cstdarg>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <string>

// Frontend command observer for the exact retail 2.12 mage_g image (ELF sha256
// 705a6ec6...a2b3). It names the original command seams by address only and
// copies no original code: each wrapper prints the command's arguments and then
// calls the original handler unchanged, without guest writes.
//
// The 2.12 handlers are reached only through their OPDs, which the frontend's
// command table binds to the names below; no direct branch reaches them. Their
// arguments are an array of 16-byte script values (r4) and a count (r5). Unlike
// v1, the value type is the word at +4: the handlers mask it with 0x8F and test
// bit 0x40 of a string, which then holds a pointer to its character pointer at
// +8 instead of the character pointer itself. The output keeps v1's format, so
// a masked type of 4 prints as arg<i>.type=4 with its value.

extern "C" {
int mag_session_network_tcp(unsigned long long*, unsigned long long*);
extern uint8_t* vm_base;
extern uint32_t ppu_vm_size;
void ppu_register_function(uint64_t, void (*)(ppu_context*));
}
void func_003490E0(ppu_context*);
void func_00348918(ppu_context*);
void func_00348744(ppu_context*);
void func_0034839C(ppu_context*);
void func_00348570(ppu_context*);

namespace {
constexpr uint32_t kCommandToc = 0x15fc994;
constexpr unsigned kTypeMask = 0x8f, kStringType = 4, kIndirectString = 0x40;

bool readable(uint64_t address, uint64_t length) {
    const uint64_t end = ppu_vm_size ? ppu_vm_size : UINT64_C(0x100000000);
    return vm_base && address && address < end && length <= end-address;
}

[[noreturn]] void reject(const char* hook, const char* reason) {
    std::fprintf(stderr, "[mag-frontend] 2.12 frontend trace rejected: %s %s\n", hook, reason);
    std::fflush(stderr);
    std::_Exit(89);
}

struct Word { uint16_t offset; uint32_t value; };
struct Hook {
    const char* kind;
    uint32_t code, opd, table_slot, name;
    const char* command;
    Word words[10];
    void (*wrapper)(ppu_context*);
};

void append(char* line, size_t size, size_t& used, const char* format, ...) {
    if (used >= size) return;
    va_list args;
    va_start(args, format);
    const int wrote = std::vsnprintf(line+used, size-used, format, args);
    va_end(args);
    if (wrote > 0) used = used+size_t(wrote) < size ? used+size_t(wrote) : size-1;
}

// The text of a string script value whose type word is `raw`, in the 2.12 layout above; empty when
// unreadable. Nonprinting bytes become '?'.
void string_text(uint64_t value, unsigned raw, char (&text)[128]) {
    std::memset(text, 0, sizeof text);
    uint64_t data = vm_read32(value+8);
    if ((raw & kIndirectString) && readable(data, 4)) data = vm_read32(data);
    else if (raw & kIndirectString) data = 0;
    for (unsigned j = 0; j+1 < sizeof text && readable(data+j, 1); ++j) {
        const unsigned ch = vm_read8(data+j);
        if (!ch) break;
        text[j] = (ch >= 32 && ch < 127) ? char(ch) : '?';
    }
}

// A record identical to the one printed just before it (same kind, count and values; the return
// address may differ) within kRepeatWindowMs of its last occurrence is counted instead of printed,
// so a frontend poll repeating on one screen cannot use up the record budget. When a different
// record follows, one "[mag-frontend] <kind> repeated <n> times[ value=<arg0>]" line reports the
// suppressed repeats; it does not match the ordinary record format.
constexpr unsigned kRecordLimit = 512;
constexpr uint64_t kRepeatWindowMs = 30000;

#ifdef MAG_V212_FRONTEND_TEST_CLOCK
extern "C" uint64_t mag_v212_frontend_test_clock_ms();
uint64_t clock_ms() { return mag_v212_frontend_test_clock_ms(); }
#else
uint64_t clock_ms() {
    using namespace std::chrono;
    return uint64_t(duration_cast<milliseconds>(steady_clock::now().time_since_epoch()).count());
}
#endif

struct TraceState {
    std::mutex lock;
    unsigned records = 0, repeats = 0;
    std::string last_key, last_kind, last_value;
    bool last_has_value = false;
    uint64_t last_seen = 0;
};
TraceState& trace_state() { static TraceState state; return state; }

void record(ppu_context* ctx, const char* kind) {
    const uint32_t args = uint32_t(ctx->gpr[4]), count = uint32_t(ctx->gpr[5]);
    char detail[1536];
    size_t used = 0;
    detail[0] = 0;
    char first[128]{};
    bool has_first = false;
    for (unsigned i = 0; i < count && i < 8; ++i) {
        const uint64_t value = uint64_t(args)+16*i;
        if (!readable(value, 16)) break;
        const unsigned raw = vm_read32(value+4), type = raw & kTypeMask;
        append(detail, sizeof detail, used, " arg%u.type=%u", i, type);
        if (type != kStringType) continue;
        char text[128];
        string_text(value, raw, text);
        append(detail, sizeof detail, used, " value=%s", text);
        if (i == 0) { std::memcpy(first, text, sizeof first); has_first = true; }
    }
    std::string key = std::string(kind)+" count="+std::to_string(count)+detail;
    const uint64_t now = clock_ms();
    TraceState& state = trace_state();
    std::lock_guard<std::mutex> hold(state.lock);
    if (key == state.last_key && now-state.last_seen < kRepeatWindowMs) {
        ++state.repeats;
        state.last_seen = now;
        return;
    }
    // A repeat summary counts toward the record budget like any other line.
    if (state.repeats && state.records < kRecordLimit) {
        ++state.records;
        if (state.last_has_value)
            std::fprintf(stderr, "[mag-frontend] %s repeated %u times value=%s\n",
                state.last_kind.c_str(), state.repeats, state.last_value.c_str());
        else
            std::fprintf(stderr, "[mag-frontend] %s repeated %u times\n", state.last_kind.c_str(), state.repeats);
    }
    state.repeats = 0;
    if (state.records >= kRecordLimit) return;
    ++state.records;
    std::fprintf(stderr, "[mag-frontend] %s count=%u lr=%08X%s\n", kind, count, unsigned(ctx->lr), detail);
    state.last_key = std::move(key);
    state.last_kind = kind;
    state.last_value = first;
    state.last_has_value = has_first;
    state.last_seen = now;
}

void trace(ppu_context* ctx, const char* kind, void (*original)(ppu_context*)) {
    record(ctx, kind);
    original(ctx);
}

// The sign-in watch (player_sign_in_refusal.h), the 2.12 form of the v1 one in stubs.cpp: in the
// single-use ticket profile, every screen the game starts goes to SignInProgress, which marks an
// error screen shown before a ticket sign-in completed for the ticket refill and tells a refused
// sign-in from a lost connection. It reads the start command's first value only and writes no guest
// memory. The screen names it compares (UI_Error, UI_MainMenu and the deploy, load, spawn and HUD
// screens) are package names of the game's UI resource, which the 2.12 patch archives still define.
const char* sign_in_watch_file() {
    static const char* file = []() -> const char* {
        const char* refill = std::getenv("PS3RECOMP_NP_TICKET_REFILL");
        const char* path = std::getenv("PS3RECOMP_NP_TICKET_FILE");
        return refill && !std::strcmp(refill, "1") && path && *path ? path : nullptr;
    }();
    return file;
}

void watch_sign_in(ppu_context* ctx, const char* file) {
    const uint32_t args = uint32_t(ctx->gpr[4]), count = uint32_t(ctx->gpr[5]);
    char screen[128]{};
    if (count >= 1 && readable(args, 16)) {
        const unsigned raw = vm_read32(uint64_t(args)+4);
        if ((raw & kTypeMask) == kStringType) string_text(args, raw, screen);
    }
    static std::mutex lock;
    static mag::SignInProgress progress{file};
    mag::ErrorScreen error;
    mag::SignInTraffic traffic;
    traffic.known = mag_session_network_tcp(&traffic.connects, &traffic.received) != 0;
    { std::lock_guard<std::mutex> hold(lock); error = progress.screen_started(screen, 60, traffic); }
    if (error == mag::ErrorScreen::SignInRefused)
        std::fprintf(stderr, "[mag-net] error screen before the ticket sign-in completed: the game server refused it or dropped the connection\n");
    else if (error == mag::ErrorScreen::SignInUnanswered)
        std::fprintf(stderr, "[mag-net] error screen before the ticket sign-in completed: the game server never answered\n");
    else if (error == mag::ErrorScreen::ConnectionLost)
        std::fprintf(stderr, "[mag-net] game server connection lost after sign-in (error screen after the sign-in completed; not a sign-in refusal)\n");
}

bool tracing() {
    static const bool on = std::getenv("MAG_TRACE_FRONTEND") != nullptr;
    return on;
}

void event(ppu_context* c) { trace(c, "event", func_003490E0); }
void load(ppu_context* c) { trace(c, "load", func_00348918); }
void unload(ppu_context* c) { trace(c, "unload", func_00348744); }
void stop(ppu_context* c) { trace(c, "stop", func_0034839C); }
void start(ppu_context* c) {
    if (const char* file = sign_in_watch_file()) watch_sign_in(c, file);
    if (tracing()) trace(c, "start", func_00348570);
    else func_00348570(c);
}

// The guarded words cover each entry, the per-command manager call and the
// value-layout reads (type at +4, mask 0x8F, bit 0x40, indirect string) that
// the observer relies on. The four package commands share one shape.
#define PACKAGE_WORDS(call) {{0x000,0x80c29964},{0x004,0x7c0802a6},{0x008,0xf821ff61},{0x074,call}, \
    {0x098,0x801e0004},{0x09c,0x3960008f},{0x11c,0x54000672},{0x128,0x813e0008},{0x12c,0x80890000},{0x1d0,0x4bfffe5c}}
const Hook hooks[] = {
    {"event", 0x3490e0, 0x15ad0c0, 0x15f6408, 0x1226030, "Cmd_CallUIEvent",
        {{0x000,0x2f850000},{0x004,0x7c0802a6},{0x008,0xf821fe21},{0x038,0x80040004},{0x03c,0x3900008f},
         {0x040,0x7c004038},{0x044,0x2f800004},{0x124,0x55200672},{0x130,0x812a0004},{0x134,0x80090000}}, event},
    {"load", 0x348918, 0x15ad0a8, 0x15f633c, 0x1225ec0, "Cmd_LoadUIPackage", PACKAGE_WORDS(0x4800b159), load},
    {"unload", 0x348744, 0x15ad0a0, 0x15f6344, 0x1225ed8, "Cmd_UnloadUIPackage", PACKAGE_WORDS(0x4800b2a9), unload},
    {"stop", 0x34839c, 0x15ad090, 0x15f6354, 0x1225f08, "Cmd_StopUIPackage", PACKAGE_WORDS(0x4800b5cd), stop},
    {"start", 0x348570, 0x15ad098, 0x15f634c, 0x1225ef0, "Cmd_StartUIPackage", PACKAGE_WORDS(0x4800a0ed), start},
};
#undef PACKAGE_WORDS

void verify(const Hook& hook) {
    for (const Word& word : hook.words)
        if (!readable(hook.code+word.offset, 4) || vm_read32(hook.code+word.offset) != word.value)
            reject(hook.kind, "instruction identity mismatch");
    if (!readable(hook.opd, 8) || vm_read32(hook.opd) != hook.code || vm_read32(hook.opd+4) != kCommandToc)
        reject(hook.kind, "descriptor identity mismatch");
    if (!readable(hook.table_slot, 8) || vm_read32(hook.table_slot) != hook.name ||
        vm_read32(hook.table_slot+4) != hook.opd)
        reject(hook.kind, "command table identity mismatch");
    const size_t length = std::strlen(hook.command);
    if (!readable(hook.name, length+1)) reject(hook.kind, "command name identity mismatch");
    for (size_t i = 0; i <= length; ++i)
        if (vm_read8(hook.name+i) != static_cast<unsigned char>(hook.command[i]))
            reject(hook.kind, "command name identity mismatch");
}
}

extern "C" void mag_v212_frontend_register() {
    if (tracing()) {
        // Verify all before installing any, so a mismatch never leaves a partial trace.
        for (const Hook& hook : hooks) verify(hook);
        for (const Hook& hook : hooks) ppu_register_function(hook.code, hook.wrapper);
        return;
    }
    // The sign-in watch alone needs only the start command, under the same identity checks.
    if (!sign_in_watch_file()) return;
    for (const Hook& hook : hooks) {
        if (std::strcmp(hook.kind, "start")) continue;
        verify(hook);
        ppu_register_function(hook.code, hook.wrapper);
    }
}
