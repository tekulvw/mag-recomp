// One synthetic window owner and a camera with three adjacent call sites.
#include "ppu_recomp.h"
#include "v212_field_of_view.h"
#include "v212_wide_view.h"
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <thread>

#define CHECK(c) do { if (!(c)) { std::fprintf(stderr, "line %d: %s\n", __LINE__, #c); std::exit(1); } } while (0)
extern void (*mag_v212_fov_hook)(double&);
extern "C" {
uint8_t dummy;
uint8_t* vm_base = &dummy;
uint32_t ppu_vm_size = 0x017915DC;
}
uint32_t bits(float f) {
    uint32_t u;
    std::memcpy(&u, &f, 4);
    return u;
}
constexpr uint32_t camera = 0x017856E0, alternate = 0x01230000;
constexpr double ordinary = 16.0/9, wide = 64.0/27, super = 32.0/9;
uint32_t ready = 2, screen = bits(ordinary), shadow = bits(1.1f), bound = camera;
uint32_t effective = bits(wide);
unsigned reads, screens, refits, corrections, calls, drains, presents;
double shown = ordinary, expected_angle = 55;
bool reject, resize_in_setter;

uint32_t vm_read32(uint32_t address) {
    ++reads;
    switch (address) {
    case 0x01785470: return ready;
    case 0x0168B980: return bound;
    case 0x01786104: return effective;
    default: std::abort();
    }
}
void vm_write32(uint32_t address, uint32_t value) {
    switch (address) {
    case 0x01786018: ++screens; screen = value; break;
    case 0x017915D8: ++refits; shadow = value; break;
    case 0x01786104: ++corrections; effective = value; break;
    default: std::abort();
    }
}
extern "C" int rsx_vulkan_backend_set_present_aspect(uint32_t w, uint32_t h) {
    CHECK(w && h && w <= 65535 && h <= 65535);
    if (reject) return -1;
    shown = double(w)/h;
    ++presents;
    return 0;
}
unsigned before_picture;
void func_001E60C4(ppu_context* ctx) {
    CHECK(ctx->lr == 0x001DC0E0 + 4*calls);
    CHECK(ctx->fpr[1] == (calls == 1 ? expected_angle : 55));
    if (!calls) CHECK(screens == before_picture);
    if (calls == 1) {
        before_picture = screens;
        if (resize_in_setter) {
            CHECK(mag_wide_drawable(3000, 1440) == wide);
            CHECK(mag_wide_drawable(3001, 1440) == wide);
            resize_in_setter = false;
        }
    }
    ++calls;
}
void DRAIN_TRAMPOLINE(ppu_context*) { ++drains; }
void camera_calls(ppu_context*, double);
void picture(double ratio, bool write, bool refit) {
    ppu_context ctx{};
    calls = drains = 0;
    const unsigned old = screens, fits = refits, sent = presents;
    before_picture = old;
    shadow = bits(1.1f);
    camera_calls(&ctx, 55);
    CHECK(calls == 3 && drains == 3 && screens == before_picture && screens == old + write);
    CHECK(screen == bits(ratio));
    CHECK(refits == fits + refit && shadow == bits(refit ? -1.f : 1.1f));
#ifdef MAG_WIDE_VULKAN
    CHECK(shown == ratio && presents == sent + refit);
#else
    CHECK(presents == sent);
#endif
}

void func_00474954(ppu_context*);
void func_00462E54(ppu_context*);
void func_00465A04(ppu_context*);
void func_00C6FE48(ppu_context*);
void consumer_body(ppu_context* ctx) {
    if (!ctx->gpr[0]) return;
    CHECK(effective == bits(ordinary));
    if (ctx->gpr[0] == 3) {
        ctx->gpr[0] = 2;
        func_00462E54(ctx);
        CHECK(effective == bits(ordinary));
        bound = alternate;
        func_00465A04(ctx);
        CHECK(effective == bits(ordinary));
        // The outer exit must restore the original camera even after rebinding.
    }
}
void consumers() {
    ppu_context ctx{};
    for (auto fn : {func_00474954, func_00462E54, func_00465A04, func_00C6FE48}) {
        for (int path : {1, 2, 3, 4}) {
            bound = camera;
            ctx.gpr[0] = path;
            try { fn(&ctx); CHECK(path != 4); } catch (int error) { CHECK(path == 4 && error == 7); }
            CHECK(effective == bits(wide));
        }
        effective = 0x7fc12345; // Preserve even a NaN payload across an early return.
        ctx.gpr[0] = 1;
        fn(&ctx);
        CHECK(effective == 0x7fc12345);
        effective = bits(wide);
        // An aligned, in-range camera is still foreign. Any attempt to access
        // its aspect aborts in the VM, and the scene field must also stay idle.
        const auto writes = corrections;
        bound = alternate;
        ctx.gpr[0] = 0;
        fn(&ctx);
        CHECK(corrections == writes);
    }
    const unsigned writes = corrections;
    ctx.gpr[0] = 0;
    for (uint32_t bad : {0u, 1u, camera + 1, ppu_vm_size - 4, 0xfffffffcu}) {
        bound = bad;
        func_00474954(&ctx);
    }
    ppu_vm_size = 0;
    func_00474954(&ctx);
    bound = camera;
    ready = 1;
    func_00474954(&ctx);
    ready = 2;
    CHECK(corrections == writes);
}

void foreign_entries() {
    const auto before = reads, writes = corrections;
    std::thread worker([] {
        ppu_context ctx{};
        func_00C6FE48(&ctx);
        for (int i = 0; i < 2; ++i) func_00474954(&ctx);
        for (int i = 0; i < 3; ++i) func_00462E54(&ctx);
        for (int i = 0; i < 4; ++i) func_00465A04(&ctx);
    });
    worker.join();
    CHECK(reads == before && corrections == writes && effective == bits(wide));
}

void angles(double ratio, const double (&horizontal)[5]) {
    for (int i = 0; i < 5; ++i) {
        const double v = mag::map_vertical_fov(55, 55 + 5*i);
        double h = std::atan(std::tan(mag_fov_half_radians(v)) * ratio) / mag_fov_half_radians(1);
        CHECK(std::abs(h - horizontal[i]) < 0.051);
    }
}

int main(int argc, char** argv) {
    angles(ordinary, {85.6, 91.5, 97.1, 102.4, 107.5});
    angles(wide, {102.0, 107.7, 113.0, 117.9, 122.4});
    angles(super, {123.2, 128.1, 132.4, 136.2, 139.7});
    CHECK(argc == 3);
    const char* mode = argv[1];
    bool enabled = !std::strcmp(mode, "1") || !std::strcmp(mode, "32:9");
    if (!std::strcmp(mode, "short")) { --ppu_vm_size; mode = "1"; }
    if (!std::strcmp(mode, "null")) { vm_base = nullptr; mode = "1"; }
    mag::install_v212_fov(argv[2]);
    mag::install_v212_wide(!std::strcmp(mode, "absent") ? nullptr : mode);
    const bool fov = !std::strcmp(argv[2], "65");
    CHECK((mag_v212_fov_hook != nullptr) == (enabled || fov));
    CHECK((MagWideScope::enter != nullptr) == enabled && mag_wide_enabled() == enabled);
    expected_angle = fov ? mag::map_vertical_fov(55, 65) : 55;
    foreign_entries(); // No projection thread yet, so no warning.
    picture(ordinary, false, false); // no window
    CHECK(mag_wide_drawable(5120, 1440) == ordinary);
    if (!enabled) {
        picture(ordinary, false, false);
        ppu_context ctx{};
        for (auto fn : {func_00474954, func_00462E54, func_00465A04, func_00C6FE48}) fn(&ctx);
        foreign_entries();
        CHECK(mag_wide_drawable(3440, 1440) == ordinary);
        CHECK(!corrections && !presents && reads == (fov ? 2u : 0u));
        return 0;
    }
    ready = 1;
    const double mapped = expected_angle;
    expected_angle = 55;
    picture(ordinary, false, false);
    ready = 2;
    expected_angle = mapped;
#ifdef MAG_WIDE_VULKAN
    reject = true;
    picture(ordinary, false, false);
    reject = false;
#endif
    const double cap = !std::strcmp(mode, "1") ? wide : super;
    mag_wide_drawable(10000, 1000);
    picture(cap, true, true);
    picture(cap, true, false); // owner hasn't refreshed yet
    CHECK(mag_wide_drawable(3440, 1440) == cap);
    CHECK(mag_wide_drawable(0, 0) == cap);
    picture(cap, false, false);
    CHECK(mag_wide_drawable(2560, 1080) == cap);
    picture(wide, true, cap != wide);
    CHECK(mag_wide_drawable(128000, 54000) == wide);
    picture(wide, true, false);
    consumers();
    foreign_entries();
    CHECK(mag_wide_drawable(2560, 1080) == wide);
    foreign_entries(); // Later polls must not repeat the warning.

    // Two changes while this picture is in flight. No new aspect before
    // the next final camera call. A queued old blit can then see the new one.
    resize_in_setter = true;
    picture(wide, true, false);
    CHECK(!resize_in_setter && screen == bits(wide));
#ifdef MAG_WIDE_VULKAN
    CHECK(shown == wide);
#endif
    picture(3001.0/1440, true, true);
    CHECK(mag_wide_drawable(900, 1600) == 3001.0/1440);
    picture(ordinary, true, true);
    CHECK(mag_wide_drawable(1920, 1080) == ordinary);
    picture(ordinary, true, false);
    const unsigned old = corrections;
    ppu_context ctx{};
    func_00474954(&ctx);
    CHECK(corrections == old);
}
