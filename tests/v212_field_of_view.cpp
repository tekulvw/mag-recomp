/* Synthetic renderer, three calls to one camera setter and a no-op trampoline. */
#include "ppu_recomp.h"
#include "v212_field_of_view.h"
#include "player_settings_text.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <limits>

extern void (*mag_v212_fov_hook)(double&);
constexpr uint32_t state = 0x01785470;
uint8_t memory[4];
extern "C" {
uint8_t* vm_base = memory;
uint32_t ppu_vm_size = state + 4;
}
unsigned reads, calls, drains;
double observed[3];

uint32_t vm_read32(uint32_t address) {
    if (address != state || !vm_base) std::abort();
    ++reads;
    return uint32_t(memory[0]) << 24 | uint32_t(memory[1]) << 16 |
           uint32_t(memory[2]) << 8 | memory[3];
}

void func_001E60C4(ppu_context* ctx) {
    if (calls >= 3 || ctx->lr != 0x001DC0E0 + calls * 4 || ctx->gpr[3] != 123) std::abort();
    observed[calls++] = ctx->fpr[1];
}

void DRAIN_TRAMPOLINE(ppu_context*) { ++drains; }
void camera_calls(ppu_context*, double);

#define CHECK(condition) do { if (!(condition)) { std::fprintf(stderr, "%s\n", #condition); return 1; } } while (0)

int mapping() {
    using mag::map_vertical_fov;
    CHECK(MAG_SETTINGS_FOV_CHOICES == 21);
    char title[32];
    mag_settings_fov_label(title, sizeof title, 0);
    CHECK(!std::strcmp(title, "86° (game default)"));
    mag_settings_fov_label(title, sizeof title, 20);
    CHECK(!std::strcmp(title, "108°"));
    constexpr int labels[] = {86, 91, 97, 102, 108};
    constexpr double horizontal[] = {85.6, 91.5, 97.1, 102.4, 107.5};
    for (int s = 55; s <= 75; ++s) {
        const double h = std::atan(std::tan(mag_fov_half_radians(s)) * 16 / 9) / mag_fov_half_radians(1);
        CHECK(std::abs(mag_fov_horizontal_degrees(s) - h) < 0.52);
        if (s % 5 == 0) {
            CHECK(mag_fov_horizontal_degrees(s) == labels[(s - 55) / 5]);
            CHECK(std::abs(h - horizontal[(s - 55) / 5]) < 0.051);
        }
        mag_settings_fov_label(title, sizeof title, s - 55);
        char expected[32];
        std::snprintf(expected, sizeof expected, "%d°%s", int(h + 0.5), s == 55 ? " (game default)" : "");
        CHECK(!std::strcmp(title, expected));
        double previous = -1;
        for (int i = 0; i <= 17900; ++i) {
            const double v = i / 100.0, mapped = map_vertical_fov(v, s);
            CHECK(mapped >= v);
            if (s == 55 || v <= 40 || v >= 100) CHECK(mapped == v);
            if (v < 100) CHECK(mapped <= 100);
            if (previous < 100 || v > 100) CHECK(mapped > previous);
            else CHECK(mapped == 100);
            previous = mapped;
        }
        for (double angle : {std::nextafter(40.0, 50.0), std::nextafter(100.0, 110.0), 120.0})
            CHECK(map_vertical_fov(angle, s) >= angle);
        for (int edge : {40, 50}) {
            const double at = map_vertical_fov(edge, s);
            CHECK(std::abs(at - map_vertical_fov(edge - 1e-7, s)) < 1e-6);
            CHECK(std::abs(at - map_vertical_fov(edge + 1e-7, s)) < 1e-6);
        }
        CHECK(std::abs(map_vertical_fov(55, s) - s) < 1e-10);
        CHECK(map_vertical_fov(58, s) > s);
        for (int v : {41, 45, 49, 50, 58}) {
            auto slope = [](double degrees) { return std::tan(degrees * std::acos(-1.0) / 360); };
            const double k = slope(s) / slope(55);
            const double factor = v < 50 ? ((50 - v) + (v - 40) * k) / 10 : k;
            CHECK(std::abs(slope(map_vertical_fov(v, s)) - factor * slope(v)) < 1e-12);
        }
    }
    CHECK(map_vertical_fov(99, 75) == 100);
    CHECK(map_vertical_fov(55, 54) == 55 && map_vertical_fov(55, 76) == 55);
    CHECK(std::isnan(map_vertical_fov(std::numeric_limits<double>::quiet_NaN(), 75)));
    CHECK(std::signbit(map_vertical_fov(-0.0, 75)));
    return 0;
}

int main(int argc, char** argv) {
    if (argc == 1) return mapping();
    if (argc != 4) return 2;
    const int expected = std::atoi(argv[2]);
    if (!std::strcmp(argv[3], "short")) --ppu_vm_size;
    if (!std::strcmp(argv[3], "null")) vm_base = nullptr;
    if (!std::strcmp(argv[3], "full")) ppu_vm_size = 0;
    mag::install_v212_fov(!std::strcmp(argv[1], "absent") ? nullptr : argv[1]);
    CHECK((mag_v212_fov_hook != nullptr) == (expected != 55));
    for (int ready : {0, 1, 2, 3, 2}) {
        memory[3] = uint8_t(ready);
        for (double v : {7., 25., 35., 40., 45., 50., 55., 58., 97., 100., 100.25, 120.}) {
            reads = calls = drains = 0;
            ppu_context guest{};
            guest.gpr[3] = 123;
            camera_calls(&guest, v);
            CHECK(calls == 3 && drains == 3);
            CHECK(observed[0] == v && observed[2] == v);
            CHECK(observed[1] == (ready == 2 ? mag::map_vertical_fov(v, expected) : v));
            CHECK(reads == unsigned(expected != 55));
            CHECK(memory[3] == ready);
        }
    }
}
