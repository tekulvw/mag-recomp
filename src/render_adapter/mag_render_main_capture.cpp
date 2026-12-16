/* Lab capture switches for Main on retail 2.12 (see the header). Readers only: nothing here
 * writes guest memory, changes a register or decides whether the original submission runs.
 *
 * Setup banks. The seventeen references at pass +0x208 are I/O offsets (location main). Each is
 * resolved with the runtime's located-range accessor, the mapping its own command reads use, which
 * serves at most to the end of the offset's 1 MiB I/O page. A bank has no size field: it is a
 * command subroutine that ends at a top-level return
 * (docs/render-frontend/behavior/material-setup.md, "Command-stream format"). The capture walks
 * the bank's words in order, stepping over each method packet's payload, and keeps the bytes
 * through the first return word. A jump or an invalid header ends the walk there (the bytes after
 * it are not the bank's). A call does not: its target is named and the walk goes on after it. A
 * bank whose end is not found within the cap is kept to the cap and says so (end=cap).
 *
 * Generation flag. The bank generator's call in Main's preparation passes the flag's low byte in
 * r6; the cohort stage's Producer seam is that call's entry. At the flush submission the renderer
 * is read through its TOC slot and its two selection words give the flag the Main window computes
 * (role forcing off, or the second word nonzero). Each submission line pairs with the last
 * generator call seen since the previous submission. */
#include "mag_render_main_capture.h"
#include "mag_render_adapter_switch.h"
#include "mag_render_cohort_seams.h"
#include "mag_render_main_submission.h"
#include "mag_render_update_loop.h"
#include "ppu_recomp.h"
#include <atomic>
#include <chrono>
#include <cinttypes>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <string>
#ifdef _WIN32
#include <process.h>
#else
#include <unistd.h>
#endif
extern "C" { extern uint32_t ppu_vm_size; extern uint8_t* vm_base; }
/* The runtime's located-range accessor (libs/video/cellGcmSys.h). */
extern "C" int32_t cellGcmNativeReadLocatedRange(uint32_t location, uint32_t offset, uint32_t requested,
                                                 uint32_t* host_ea, uint32_t* host_bytes);

static_assert(mag_render_main_capture_seams.generator_lr == mag_render_cohort_seams_v212.producer_lr,
              "the generator capture is the cohort stage's Producer seam");
static_assert(mag_render_main_capture_seams.generator_arena == mag_render_cohort_seams_v212.renderer_arena,
              "the generator's r3 is the renderer's bank arena");

namespace {
constexpr const MagRenderMainCaptureSeams& seams = mag_render_main_capture_seams;
constexpr const MagRenderMainCaptureBounds& bounds = mag_render_main_capture_bounds;
constexpr uint32_t kGcmLocal = 0, kGcmMain = 1, kUnresolved = 0xffffffffu;

bool switch_on(const char* name) noexcept {
    const char* value = std::getenv(name);
    return value && value[0] == '1' && !value[1];
}
/* A decimal override inside [low, high]; anything else keeps the default. */
uint32_t bounded(const char* name, uint32_t fallback, uint32_t low, uint32_t high) noexcept {
    const char* value = std::getenv(name);
    if (!value || !*value) return fallback;
    char* end = nullptr;
    const unsigned long long parsed = std::strtoull(value, &end, 10);
    if (*end || parsed < low || parsed > high) return fallback;
    return uint32_t(parsed);
}
struct Config {
    bool banks, genflag, lighting;
    uint32_t bank_updates, bank_bytes, genflag_lines;
    std::string dir, arm;
};
const Config& config() noexcept {
    static const Config value = [] {
        Config c{};
        c.banks = switch_on("MAG_RENDER_ADAPTER_TRACE_SETUP_BANKS");
        c.genflag = switch_on("MAG_RENDER_ADAPTER_TRACE_GENFLAG");
        c.lighting = switch_on("MAG_RENDER_ADAPTER_TRACE_LIGHTING");
        c.bank_updates = bounded("MAG_RENDER_ADAPTER_TRACE_SETUP_BANKS_MAX", bounds.bank_updates, 1,
                                 bounds.bank_updates_max);
        c.bank_bytes = bounded("MAG_RENDER_ADAPTER_TRACE_SETUP_BANKS_BYTES", bounds.bank_bytes, bounds.bank_bytes_min,
                               bounds.bank_bytes_max) & ~3u;
        c.genflag_lines = bounded("MAG_RENDER_ADAPTER_TRACE_GENFLAG_MAX", bounds.genflag_lines, 1,
                                  bounds.genflag_lines_max);
        if (c.banks || c.genflag || c.lighting) {
            try {
                if (const char* dir = std::getenv("MAG_RENDER_ADAPTER_TRACE_DIR")) c.dir = dir;
                if (const char* arm = std::getenv("MAG_RENDER_ADAPTER_TRACE_ARM")) c.arm = arm;
            } catch (...) {
                c.dir.clear();
                c.arm.clear();
            }
        }
        return c;
    }();
    return value;
}
bool file_exists(const char* path) noexcept {
    std::FILE* file = std::fopen(path, "rb");
    if (file) std::fclose(file);
    return file != nullptr;
}
/* True while the setup-bank and generation-flag captures may count: no arm file named, or it
 * exists. Looked for at most every 250 ms. */
bool armed_by_file() noexcept {
    const Config& c = config();
    if (c.arm.empty()) return true;
    static std::atomic<int64_t> looked{};
    static std::atomic<bool> present{};
    const int64_t now = std::chrono::duration_cast<std::chrono::milliseconds>(
                            std::chrono::steady_clock::now().time_since_epoch()).count() + 1;
    int64_t last = looked.load(std::memory_order_relaxed);
    if ((!last || now - last >= 250) && looked.compare_exchange_strong(last, now, std::memory_order_relaxed))
        present.store(file_exists(c.arm.c_str()), std::memory_order_relaxed);
    return present.load(std::memory_order_relaxed);
}
long process_id() noexcept {
#ifdef _WIN32
    return long(_getpid());
#else
    return long(getpid());
#endif
}
bool range(uint64_t address, uint64_t bytes) noexcept {
    const uint64_t end = ppu_vm_size ? ppu_vm_size : (uint64_t(1) << 32);
    return vm_base && address >= 0x10000 && address < end && bytes <= end - address;
}
uint32_t word(const uint8_t* p) noexcept {
    return uint32_t(p[0]) << 24 | uint32_t(p[1]) << 16 | uint32_t(p[2]) << 8 | p[3];
}
/* The first n bounded lines, then each at a power of two of the count. */
bool sampled(uint64_t count, uint32_t first) noexcept { return count <= first || !(count & (count - 1)); }

/* Hex lines of 32 bytes: "<prefix> +0x<offset> <hex>". */
void hex_lines(std::FILE* out, const char* prefix, const uint8_t* bytes, uint32_t n) noexcept {
    for (uint32_t at = 0; at < n; at += 32) {
        char hex[65];
        const uint32_t row = n - at < 32 ? n - at : 32;
        for (uint32_t i = 0; i < row; ++i) std::snprintf(hex + 2 * i, 3, "%02x", bytes[at + i]);
        hex[2 * row] = 0;
        std::fprintf(out, "%s +0x%04x %s\n", prefix, at, hex);
    }
}
std::FILE* open_private(const char* stem, uint64_t serial) noexcept {
    const Config& c = config();
    if (c.dir.empty()) return nullptr;
    char name[96];
    if (serial) std::snprintf(name, sizeof name, "/%s-%ld-%" PRIu64 ".txt", stem, process_id(), serial);
    else std::snprintf(name, sizeof name, "/%s-%ld.txt", stem, process_id());
    try {
        return std::fopen((c.dir + name).c_str(), "wb");
    } catch (...) {
        return nullptr;
    }
}
constexpr const char* kPrivate =
    "# PRIVATE: retail 2.12 game data from a lab capture switch (docs/render-frontend/retail-v2.12.md, "
    "\"Lab capture switches\"). Keep it under the run directory; never commit, attach or upload it.\n";

/* Main's flush job at its submission: r2 the engine TOC, r3 the job's type, r4 the job, and the job
 * of Main's flush type. */
bool main_flush(const ppu_context* ctx) noexcept {
    const auto& s = mag_render_main_submission_seams;
    const uint64_t job = ctx->gpr[4];
    return ctx->gpr[2] == s.engine_toc && job <= UINT32_MAX && range(job, s.job_bytes) &&
           vm_read32(job + s.job_type_offset) == s.main_flush_type && uint32_t(ctx->gpr[3]) == s.main_flush_type;
}
/* The renderer through its TOC slot, or 0. */
uint32_t renderer_at(uint64_t toc) noexcept {
    const uint64_t slot = toc + seams.renderer_slot;
    return toc <= UINT32_MAX && range(slot, 4) ? vm_read32(slot) : 0;
}
struct Selection {
    uint32_t role_forcing, selection;
    bool read;
};
Selection selection_of(uint32_t renderer) noexcept {
    if (!renderer || !range(uint64_t(renderer) + seams.role_forcing, seams.selection - seams.role_forcing + 4))
        return {0, 0, false};
    return {vm_read32(uint64_t(renderer) + seams.role_forcing), vm_read32(uint64_t(renderer) + seams.selection), true};
}
unsigned flag_of(const Selection& s) noexcept { return s.read && (!s.role_forcing || s.selection) ? 1 : 0; }

/* ---- setup banks ---- */
struct BankWalk {
    uint32_t bytes;      // bytes kept: through the end word, or the cap
    const char* end;     // return, jump, header, cap
    uint32_t at;         // I/O offset of the end word (0 for cap)
    uint32_t target;     // a jump's target
    uint32_t calls[4];   // the first call targets met
    unsigned call_count; // all calls met
};
BankWalk walk_bank(const uint8_t* p, uint32_t n, uint32_t offset) noexcept {
    BankWalk w{n, "cap", 0, 0, {}, 0};
    const auto end = [&](uint32_t at, const char* kind, uint32_t target) {
        w.bytes = at + 4;
        w.end = kind;
        w.at = offset + at;
        w.target = target;
        return w;
    };
    uint32_t i = 0;
    while (n - i >= 4) {
        const uint32_t h = word(p + i);
        if (h == 0x00020000u) return end(i, "return", 0);
        if (h >> 29 == 1) return end(i, "jump", h & 0x1ffffffcu);
        if ((h & 3) == 1) return end(i, "jump", h & ~3u);
        if ((h & 3) == 2) {
            if (w.call_count < 4) w.calls[w.call_count] = h & ~3u;
            ++w.call_count;
            i += 4;
            continue;
        }
        if (h >> 29 != 0 && h >> 29 != 2) return end(i, "header", 0);
        // A method packet (h & 3 is 0 here): the header and its payload words.
        const uint64_t next = uint64_t(i) + 4 + 4 * uint64_t((h >> 18) & 0x7ff);
        if (next > n) break;
        i = uint32_t(next);
    }
    return w;
}
std::mutex bank_mutex;
uint64_t bank_captures{}, bank_last_occurrence{};
std::FILE* bank_file{};
bool bank_file_tried{}, bank_stderr_notice{};

void capture_banks(const ppu_context* ctx, uint64_t occurrence, uint64_t update) noexcept {
    const Config& c = config();
    const auto& s = seams;
    const uint64_t pass = ctx->gpr[19];
    std::lock_guard lock(bank_mutex);
    if (bank_captures >= c.bank_updates || occurrence == bank_last_occurrence) return;
    bank_last_occurrence = occurrence;
    const bool valid = pass <= UINT32_MAX && range(pass, s.pass_bytes) && vm_read32(pass + s.pass_self) == pass;
    const uint64_t serial = ++bank_captures;
    if (!bank_file_tried) {
        bank_file_tried = true;
        bank_file = open_private("mag-setup-banks", 0);
        if (bank_file) std::fputs(kPrivate, bank_file);
        else if (!c.dir.empty())
            std::fprintf(stderr, "[mag-render-setup-banks] cannot write in MAG_RENDER_ADAPTER_TRACE_DIR; bank bytes go to stderr\n");
    }
    std::FILE* out = bank_file ? bank_file : stderr;
    if (!bank_file && !bank_stderr_notice) {
        bank_stderr_notice = true;
        std::fputs("[mag-render-setup-banks] PRIVATE: the [mag-render-setup-bank] lines below are game data; "
                   "keep this log under the run directory and never commit it\n", stderr);
    }
    char offsets[17 * 11 + 1] = "", addresses[17 * 11 + 1] = "", sizes[17 * 7 + 1] = "";
    size_t used_offsets = 0, used_addresses = 0, used_sizes = 0;
    for (uint32_t slot = 0; slot < s.banks; ++slot) {
        const uint32_t offset = valid ? vm_read32(pass + s.bank_table + 4 * slot) : kUnresolved;
        uint32_t ea = 0, mapped = 0;
        const bool resolved = valid && offset != kUnresolved &&
                              !cellGcmNativeReadLocatedRange(kGcmMain, offset, c.bank_bytes, &ea, &mapped) &&
                              mapped && range(ea, mapped);
        BankWalk w{0, valid ? (offset == kUnresolved ? "unresolved" : "unmapped") : "pass", 0, 0, {}, 0};
        if (resolved) w = walk_bank(vm_base + ea, mapped & ~3u, offset);
        else ea = 0;
        used_offsets += size_t(std::snprintf(offsets + used_offsets, sizeof offsets - used_offsets, "%s0x%x",
                                             slot ? "," : "", offset));
        used_addresses += size_t(std::snprintf(addresses + used_addresses, sizeof addresses - used_addresses, "%s0x%x",
                                               slot ? "," : "", ea));
        used_sizes += size_t(std::snprintf(sizes + used_sizes, sizeof sizes - used_sizes, "%s%u", slot ? "," : "", w.bytes));
        std::fprintf(out,
                     "[mag-render-setup-bank] capture=%" PRIu64 " slot=%u offset=0x%x address=0x%x mapped=%u bytes=%u"
                     " end=%s at=0x%x target=0x%x calls=%u:0x%x,0x%x,0x%x,0x%x\n",
                     serial, slot, offset, ea, resolved ? mapped : 0, w.bytes, w.end, w.at, w.target, w.call_count,
                     w.calls[0], w.calls[1], w.calls[2], w.calls[3]);
        if (resolved && w.bytes) {
            char prefix[64];
            std::snprintf(prefix, sizeof prefix, "[mag-render-setup-bank-data] capture=%" PRIu64 " slot=%u", serial, slot);
            hex_lines(out, prefix, vm_base + ea, w.bytes);
        }
    }
    if (bank_file) std::fflush(bank_file);
    std::fprintf(stderr,
                 "[mag-render-setup-banks] capture=%" PRIu64 "/%u arm=%" PRIu64 " update=%" PRIu64 " pass=0x%" PRIx64
                 " pass_valid=%u offsets=%s addresses=%s bytes=%s out=%s\n",
                 serial, c.bank_updates, occurrence, update, pass, unsigned(valid), offsets, addresses, sizes,
                 bank_file ? "file" : "stderr");
}

/* ---- generation flag ---- */
struct Generator {
    bool valid;
    uint64_t serial, update, arms, thread;
    uint32_t r6, renderer;
    Selection words;
};
std::mutex flag_mutex;
Generator last_generator{};
uint64_t generator_calls{}, flag_submissions{}, flag_last_occurrence{}, mismatches{}, mismatch_lines{};

void capture_flag(const ppu_context* ctx, uint64_t occurrence, uint64_t update) noexcept {
    const Config& c = config();
    const uint32_t renderer = renderer_at(ctx->gpr[2]);
    const Selection words = selection_of(renderer);
    const unsigned flag = flag_of(words);
    std::lock_guard lock(flag_mutex);
    if (occurrence == flag_last_occurrence) return;  // one line per armed update
    flag_last_occurrence = occurrence;
    const uint64_t serial = ++flag_submissions;
    const Generator g = last_generator;
    last_generator.valid = false;
    const bool compared = g.valid && words.read;
    const bool mismatch = compared && (g.r6 & 0xff) != flag;
    if (mismatch) ++mismatches;
    const bool print = sampled(serial, c.genflag_lines) || (mismatch && mismatch_lines < bounds.genflag_mismatch_lines);
    if (mismatch && print) ++mismatch_lines;
    if (!print) return;
    char generator[8] = "-";
    if (g.valid) std::snprintf(generator, sizeof generator, "%u", g.r6 & 0xff);
    std::fprintf(stderr,
                 "[mag-render-genflag] submission n=%" PRIu64 " arm=%" PRIu64 " update=%" PRIu64 " renderer=0x%x"
                 " read=%u w3174=0x%x w317c=0x%x flag=%u generator=%s generator_n=%" PRIu64
                 " generator_update=%" PRIu64 " generator_renderer=0x%x same_thread=%u match=%s mismatches=%" PRIu64 "\n",
                 serial, occurrence, update, renderer, unsigned(words.read), words.role_forcing, words.selection, flag,
                 generator, g.serial, g.update, g.renderer, unsigned(g.valid && g.thread == ctx->thread_id),
                 compared ? (mismatch ? "0" : "1") : "-", mismatches);
}

/* ---- lighting unit 0 ---- */
std::mutex lighting_mutex;
uint64_t lighting_captures{};
bool lighting_stopped{};
std::atomic<int64_t> lighting_looked{};

void capture_lighting(const ppu_context* ctx, uint64_t occurrence, uint64_t update) noexcept {
    const Config& c = config();
    if (c.dir.empty()) {
        static std::atomic<bool> said{};
        if (!said.exchange(true))
            std::fputs("[mag-render-lighting] refused: MAG_RENDER_ADAPTER_TRACE_LIGHTING needs MAG_RENDER_ADAPTER_TRACE_DIR\n",
                       stderr);
        return;
    }
    // The arm file is looked for at most every 250 ms.
    const int64_t now = std::chrono::duration_cast<std::chrono::milliseconds>(
                            std::chrono::steady_clock::now().time_since_epoch()).count() + 1;
    int64_t last = lighting_looked.load(std::memory_order_relaxed);
    if ((last && now - last < 250) || !lighting_looked.compare_exchange_strong(last, now, std::memory_order_relaxed))
        return;
    std::lock_guard lock(lighting_mutex);
    if (lighting_stopped || lighting_captures >= bounds.lighting_captures) return;
    std::string arm;
    try {
        arm = c.dir + "/arm-lighting-capture";
    } catch (...) {
        return;
    }
    if (!file_exists(arm.c_str())) return;
    if (std::remove(arm.c_str())) {
        // A file that cannot be taken would capture every look: stop instead.
        lighting_stopped = true;
        std::fputs("[mag-render-lighting] stopped: the arm file cannot be removed\n", stderr);
        return;
    }
    const uint64_t serial = ++lighting_captures;
    std::FILE* out = open_private("mag-lighting", serial);
    if (!out) {
        std::fprintf(stderr, "[mag-render-lighting] capture=%" PRIu64 " failed: cannot write in MAG_RENDER_ADAPTER_TRACE_DIR\n",
                     serial);
        return;
    }
    const uint32_t renderer = renderer_at(ctx->gpr[2]);
    const Selection words = selection_of(renderer);
    const uint64_t params_slot = ctx->gpr[2] + seams.params_slot;
    const uint32_t params = ctx->gpr[2] <= UINT32_MAX && range(params_slot, 4) ? vm_read32(params_slot) : 0;
    const uint64_t unit1 = uint64_t(params) + seams.unit1_descriptor;
    const bool unit1_read = params && range(unit1, seams.unit1_bytes);
    unsigned sources_read = 0;
    std::fputs(kPrivate, out);
    std::fprintf(out,
                 "[mag-render-lighting] capture=%" PRIu64 " arm=%" PRIu64 " update=%" PRIu64 " renderer=0x%x read=%u"
                 " w3174=0x%x w317c=0x%x flag=%u\n",
                 serial, occurrence, update, renderer, unsigned(words.read), words.role_forcing, words.selection,
                 flag_of(words));
    for (unsigned i = 0; i < 2; ++i) {
        const uint64_t source = uint64_t(renderer) + seams.lighting_sources[i];
        const uint64_t record = uint64_t(renderer) + seams.lighting_records[i];
        if (!renderer || !range(source, seams.descriptor_bytes) || !range(record, seams.record_bytes)) {
            std::fprintf(out, "[mag-render-lighting] source=+0x%x unreadable\n", seams.lighting_sources[i]);
            continue;
        }
        // The owning record's depth plane: offset, pitch and DMA context (0xFEED0000 local, 0xFEED0001 main),
        // and the guest address the runtime's located-range accessor gives it. Addresses only.
        const uint32_t offset = vm_read32(record + seams.record_depth_offset);
        const uint32_t pitch = vm_read32(record + seams.record_depth_offset + 4);
        const uint32_t dma = vm_read32(record + seams.record_depth_offset + 8);
        const int location = dma == 0xfeed0000u ? int(kGcmLocal) : dma == 0xfeed0001u ? int(kGcmMain) : -1;
        uint32_t ea = 0, mapped = 0;
        if (location < 0 || cellGcmNativeReadLocatedRange(uint32_t(location), offset, 4, &ea, &mapped)) ea = 0;
        std::fprintf(out,
                     "[mag-render-lighting] source=+0x%x address=0x%" PRIx64 " record=+0x%x record_address=0x%" PRIx64
                     " depth_offset=0x%x depth_pitch=%u depth_dma=0x%x depth_location=%d depth_guest_address=0x%x\n",
                     seams.lighting_sources[i], source, seams.lighting_records[i], record, offset, pitch, dma, location, ea);
        ++sources_read;
        char prefix[64];
        std::snprintf(prefix, sizeof prefix, "[mag-render-lighting-data] descriptor=+0x%x", seams.lighting_sources[i]);
        hex_lines(out, prefix, vm_base + source, seams.descriptor_bytes);
        std::snprintf(prefix, sizeof prefix, "[mag-render-lighting-data] record=+0x%x", seams.lighting_records[i]);
        hex_lines(out, prefix, vm_base + record, seams.record_bytes);
    }
    // Lighting unit 1: the full descriptor in PARAMS, found through its TOC slot.
    std::fprintf(out, "[mag-render-lighting] params=0x%x unit1=+0x%x address=0x%" PRIx64 " read=%u\n", params,
                 seams.unit1_descriptor, unit1_read ? unit1 : 0, unsigned(unit1_read));
    if (unit1_read) {
        char prefix[64];
        std::snprintf(prefix, sizeof prefix, "[mag-render-lighting-data] params=+0x%x", seams.unit1_descriptor);
        hex_lines(out, prefix, vm_base + unit1, seams.unit1_bytes);
    }
    std::fclose(out);
    std::fprintf(stderr,
                 "[mag-render-lighting] capture=%" PRIu64 "/%u arm=%" PRIu64 " update=%" PRIu64 " renderer=0x%x params=0x%x"
                 " flag=%u sources=%u/2 unit1=%u written\n",
                 serial, bounds.lighting_captures, occurrence, update, renderer, params, flag_of(words), sources_read,
                 unsigned(unit1_read));
}
}  // namespace

void mag_render_main_capture_generator(const ppu_context* ctx) noexcept {
    const Config& c = config();
    if (!c.genflag || !ctx || !mag_render_hooks_enabled() || ctx->lr != seams.generator_lr || !armed_by_file()) return;
    const uint64_t r3 = ctx->gpr[3];
    const uint32_t renderer = r3 >= seams.generator_arena && r3 <= UINT32_MAX ? uint32_t(r3 - seams.generator_arena) : 0;
    const Selection words = selection_of(renderer);
    const uint64_t update = mag_render_update_current(ctx);
    const uint64_t arms = mag_render_main_submission_stats().arms;
    std::lock_guard lock(flag_mutex);
    const uint64_t serial = ++generator_calls;
    last_generator = {true, serial, update, arms, ctx->thread_id, uint32_t(ctx->gpr[6]), renderer, words};
    if (!sampled(serial, c.genflag_lines)) return;
    std::fprintf(stderr,
                 "[mag-render-genflag] generator n=%" PRIu64 " arms=%" PRIu64 " update=%" PRIu64 " flag=%u r6=0x%" PRIx64
                 " renderer=0x%x read=%u w3174=0x%x w317c=0x%x words_flag=%u\n",
                 serial, arms, update, unsigned(ctx->gpr[6] & 0xff), ctx->gpr[6], renderer, unsigned(words.read),
                 words.role_forcing, words.selection, flag_of(words));
}

void mag_render_main_capture_submission(const ppu_context* ctx, uint64_t arm_occurrence) noexcept {
    const Config& c = config();
    if (!(c.banks || c.genflag || c.lighting) || !ctx || !arm_occurrence || !mag_render_hooks_enabled() ||
        !main_flush(ctx))
        return;
    const uint64_t update = mag_render_update_current(ctx);
    if ((c.banks || c.genflag) && armed_by_file()) {
        if (c.banks) capture_banks(ctx, arm_occurrence, update);
        if (c.genflag) capture_flag(ctx, arm_occurrence, update);
    }
    if (c.lighting) capture_lighting(ctx, arm_occurrence, update);
}
