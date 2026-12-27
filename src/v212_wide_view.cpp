#include "v212_wide_view.h"
#include "ppu_recomp.h"
#include <atomic>
#include <cstdio>
#include <cstring>
#include <numeric>

extern "C" {
extern uint8_t* vm_base;
extern uint32_t ppu_vm_size;
#ifdef MAG_WIDE_VULKAN
int rsx_vulkan_backend_set_present_aspect(uint32_t, uint32_t);
#endif
}

namespace {
constexpr uint32_t screen = 0x01786018;
constexpr uint32_t shadow_fit = 0x017915D8;
constexpr uint32_t bound_camera = 0x0168B980;
constexpr uint32_t scene_camera = 0x017856E0;
constexpr uint32_t scene_aspect = scene_camera + 0xA24;
constexpr uint32_t renderer = 0x01785470;

// Both sides of the Vulkan contract fit in 16 bits. Keep the fraction
// intact for presentation, rounding only the game's single-precision value.
constexpr uint32_t pack(uint32_t w, uint32_t h) { return w << 16 | h; }
constexpr uint32_t width(uint32_t pair) { return pair >> 16; }
constexpr uint32_t height(uint32_t pair) { return pair & 65535; }
constexpr double aspect(uint32_t pair) { return double(width(pair)) / height(pair); }
constexpr uint32_t normal = pack(16, 9);
uint32_t limit;  // immutable after launch
static_assert(std::atomic<uint64_t>::is_always_lock_free && std::atomic<uint32_t>::is_always_lock_free);
std::atomic<uint32_t> accepted{normal};
// High half acknowledges the last change seen by the owner. This keeps
// logging and AppKit off the PPU thread without losing transitions or
// making the camera wait for a stalled window pump.
std::atomic<uint64_t> offer{0};
thread_local bool projection_thread;
std::atomic<uint32_t> projection_started{0};

struct Consumer {
    uint32_t function;
    std::atomic<uint64_t> mismatches{0};
};
Consumer consumers[] = {{0x00474954}, {0x00462E54}, {0x00465A04}, {0x00C6FE48}};
std::atomic<uint32_t> first_mismatch{0};

void count_mismatch(uint32_t function) {
    for (auto& consumer : consumers) {
        if (consumer.function != function) continue;
        if (consumer.mismatches.fetch_add(1, std::memory_order_relaxed) == 0) {
            uint32_t none = 0;
            first_mismatch.compare_exchange_strong(none, function);
        }
        return;
    }
}

void report_mismatches() {
    static bool reported = false;  // Window owner only.
    if (reported) return;
    const auto first = first_mismatch.load();
    if (!first) return;
    reported = true;
    auto count = [](const Consumer& c) {
        return static_cast<unsigned long long>(c.mismatches.load(std::memory_order_relaxed));
    };
    std::fprintf(stderr, "[mag] Wide view off projection thread, first %08X, counts"
                 " %08X=%llu %08X=%llu %08X=%llu %08X=%llu\n", first,
                 consumers[0].function, count(consumers[0]), consumers[1].function, count(consumers[1]),
                 consumers[2].function, count(consumers[2]), consumers[3].function, count(consumers[3]));
}

uint32_t bits(float value) {
    uint32_t word;
    std::memcpy(&word, &value, sizeof word);
    return word;
}

bool enter_consumer(uint32_t function, uint32_t& saved) {
    if (!projection_thread) {
        if (projection_started.load(std::memory_order_relaxed)) count_mismatch(function);
        return false;
    }
    if (accepted.load(std::memory_order_relaxed) == normal || vm_read32(renderer) != 2 ||
        vm_read32(bound_camera) != scene_camera) return false;
    saved = vm_read32(scene_aspect);
    vm_write32(scene_aspect, bits(aspect(normal)));
    return true;
}
}  // namespace

bool (*MagWideScope::enter)(uint32_t, uint32_t&) = nullptr;

void MagWideScope::restore(uint32_t saved) {
    vm_write32(scene_aspect, saved);
}

bool mag::enable_wide_view(const char* value) {
    if (!value || !*value || !std::strcmp(value, "0")) return false;
    if (vm_base && (!ppu_vm_size || ppu_vm_size >= shadow_fit + 4)) {
        if (!std::strcmp(value, "1")) limit = pack(64, 27);
        if (!std::strcmp(value, "32:9")) limit = pack(32, 9);
    }
    if (!limit) {
        std::fprintf(stderr, "[mag] Wide view unavailable (requires 1 or 32:9 and camera memory)\n");
        return false;
    }
    MagWideScope::enter = enter_consumer;
    std::fprintf(stderr, "[mag] Wide view enabled up to %u:%u when a window attaches\n",
                 width(limit), height(limit));
    return true;
}

extern "C" int mag_wide_enabled() { return limit != 0; }

extern "C" double mag_wide_drawable(int w, int h) {
    if (!limit) return aspect(normal);
    report_mismatches();
    static uint32_t shown = normal;
    const uint32_t current = accepted.load();
    if (shown != current) {
        shown = current;
        std::fprintf(stderr, "[mag] Wide view aspect %u:%u\n", width(shown), height(shown));
    }
    uint32_t next = 0;
    if (w > 0 && h > 0) {
        if (uint64_t(w) * 9 <= uint64_t(h) * 16) next = normal;
        else if (uint64_t(w) * height(limit) >= uint64_t(h) * width(limit)) next = limit;
        else {
            const int divisor = std::gcd(w, h);
            if (w / divisor <= 65535) next = pack(w / divisor, h / divisor);
        }
    }
    offer.store(uint64_t(current) << 32 | next);
    return aspect(current);
}

void mag::project_wide_view() {
    // Pin the first ready projection even if no window has attached yet.
    if (!projection_thread && !projection_started.exchange(1)) projection_thread = true;
    const uint64_t sample = offer.load();
    const uint32_t next = uint32_t(sample);
    if (!next) return;
    const uint32_t last = accepted.load();
    if ((sample >> 32) == last && float(aspect(next)) != float(aspect(last))) {
#ifdef MAG_WIDE_VULKAN
        if (rsx_vulkan_backend_set_present_aspect(width(next), height(next)) != 0) return;
#endif
        vm_write32(screen, bits(aspect(next)));
        vm_write32(shadow_fit, bits(-1.0f));
        accepted.store(next);
    } else {
        vm_write32(screen, bits(aspect(last)));
    }
}
