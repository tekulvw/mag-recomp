// Synthetic guest memory for the 2.12 level check (tests/test_v212_level_check.py). No game data:
// every object, position and byte below is invented to exercise the documented layout.
#include "v212_level_check.h"
#include "mag_session_monitor.h"
#include "player_sign_in_refusal.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <limits>
#include <string>
#include <vector>

extern "C" {
uint8_t* vm_base;
uint32_t ppu_vm_size;
}

// Stand-ins for the session monitor's seam (tests/session_monitor.cpp covers the real one).
namespace {
mag::session::SecondHook hook;
}
void mag::session::set_second_hook(SecondHook next) { hook = next; }
void mag::session::record_level_problem(const LevelProblem& p) {
    std::printf("%s|%s", p.map.c_str(), p.problem.c_str());
    for (const auto& f : p.facts) std::printf("|%s=%s%s", f.key.c_str(), f.text ? "'" : "", f.value.c_str());
    std::printf("\n");
}
void mag::session::record_level_ready_late() { std::printf("late\n"); }

namespace {
constexpr uint32_t kVm = 0x1800000, kBlock = 0x1700000, kGrid = 0x1701000, kCells = 0x1702000, kTable = 0x1710000,
                   kActor = 0x1720000, kBody = 0x1721000, kInner = 0x1722000, kPlace = 0x1723000;
constexpr uint32_t kBlockPointer = 0x1784f38, kGridPointer = 0x178319c, kLocalHandle = 0x17842d4, kTablePointer = 0x1680370;
constexpr uint32_t kAccepted = 0x1784f44, kCount = 0x1784f40, kUsed = 0x1784f50, kLimit = 0x1784f5c;
constexpr uint32_t kSide = 10, kHandle = 7u << 16 | 0x55;
void w32(uint32_t ea, uint32_t v) { for (int i = 0; i < 4; ++i) vm_base[ea + i] = uint8_t(v >> (24 - 8 * i)); }
void wf(uint32_t ea, float f) { uint32_t v; std::memcpy(&v, &f, 4); w32(ea, v); }
void block(uint32_t pointer, uint32_t status) {
    w32(kBlockPointer, pointer);
    if (pointer >= kBlock && pointer < kVm - 96) w32(pointer + 92, status);
}
void place(float x, float z, float y = 21) { wf(kPlace + 48, x); wf(kPlace + 52, y); wf(kPlace + 56, z); }
void camera(float x, float z, uint8_t started = 1) { wf(kGrid + 24, x); wf(kGrid + 28, z); vm_base[kGrid + 36] = started; }
void request(uint8_t accepted, uint32_t count) { vm_base[kAccepted] = accepted; w32(kCount, count); }
const float kNaN = std::numeric_limits<float>::quiet_NaN();
void cell(uint32_t index, uint32_t value) { w32(kCells + index * 24 + 20, value); }
// A 10 x 10 grid of 100 m cells centred on the origin, every cell active, with the local character on it.
void world() {
    w32(kGridPointer, kGrid);
    wf(kGrid, 500); wf(kGrid + 4, 500); wf(kGrid + 8, 100); w32(kGrid + 12, kSide); w32(kGrid + 40, kCells);
    for (uint32_t i = 0; i < kSide * kSide; ++i) cell(i, 1);
    w32(kLocalHandle, kHandle); w32(kTablePointer, kTable); w32(kTable + 40 + 4 * 7, kActor);
    w32(kActor, 0x01560cb0); w32(kActor + 4, kHandle); w32(kActor + 1432, kBody);
    w32(kBody + 48, kInner); w32(kInner + 24, kPlace);
    place(-20, 130);  // cell x 4, z 6: 64
    camera(-20, 130.5f);
    request(1, 1); w32(kUsed, 1000); w32(kLimit, 5000);
}
mag::session::MatchView view(uint64_t match, const std::string& archive, bool on_foot = true) {
    mag::session::MatchView v;
    v.on_foot = on_foot;
    v.match = match;
    v.archive = archive;
    v.level_loads = match + 1;
    const size_t slash = archive.rfind('/'), end = archive.rfind(".psarc");
    if (end != std::string::npos) v.map = archive.substr(slash + 1, end - slash - 1);
    return v;
}
int clock_s;
void seconds(int n, mag::session::MatchView v) {
    for (int i = 0; i < n; ++i) {
        v.on_foot_s = ++clock_s;
        v.level_open_s = 40 + clock_s;
        hook(v);
    }
}
void mark(const char* what) { std::fprintf(stderr, "-- %s\n", what); }
}  // namespace

int main(int argc, char** argv) {
    if (argc != 2) return 2;
    const std::string mode = argv[1];
    std::vector<uint8_t> memory(kVm);
    vm_base = memory.data();
    ppu_vm_size = kVm;
    if (mode == "wrong-image") {
        vm_base[0x262dd4] = 1;  // one byte of a guarded span differs: another build
        return mag_v212_level_check_start() || hook ? 1 : 0;
    }
    if (mode == "no-memory") {
        vm_base = nullptr;
        return mag_v212_level_check_start() || hook ? 1 : 0;
    }
    if (!mag_v212_level_check_start() || !hook) return 1;
    world();
    const std::string levels = "USRDIR/run/mag/ps3/levels/";
    const std::string addon = "/dev_hdd0/game/BCUS98110/" + levels + "mag_3fsabotage_valor_final.psarc";
    const std::string update = "/dev_hdd0/game/BCUS98110/" + levels + "mag_synthetic_final.psarc";
    const std::string disc = "/dev_bdvd/PS3_GAME/" + levels + "mag_synthetic_final.psarc";
    if (mode == "ready") {
        block(kBlock, 1);
        seconds(30, view(0, disc));                   // one line for the whole match
        block(0, 0);
        seconds(30, view(0, disc));                   // the level unloading later changes nothing
        block(kBlock, 1 | 8);                         // loaded, with another read in flight
        w32(kGridPointer, 0);                         // no grid: the game asks only for the block
        seconds(5, view(1, addon));                   // the next match gets its own line
    } else if (mode == "null") {
        block(0, 0); request(0, 1);
        seconds(10, view(0, addon));
        mark("ten seconds");
        seconds(60, view(0, addon));
    } else if (mode == "refused") {
        block(kBlock, 0); request(0, 1); w32(kUsed, 4900);
        seconds(5, view(0, addon));
        seconds(1, view(0, addon, false));            // off foot: the seconds start again
        seconds(10, view(0, addon));
        mark("ten seconds");
        seconds(60, view(0, addon));
    } else if (mode == "failed") {
        block(kBlock, 4);
        seconds(70, view(1, disc));
    } else if (mode == "pending") {
        block(kBlock, 8);
        seconds(70, view(0, update));
    } else if (mode == "skipped") {
        block(0, 0); request(1, 2);
        seconds(70, view(1, addon));
    } else if (mode == "slow-load") {
        block(kBlock, 8);
        seconds(8, view(0, disc));
        block(kBlock, 1);
        seconds(10, view(0, disc));
    } else if (mode == "late") {
        block(kBlock, 0x10);
        seconds(30, view(0, disc));
        mark("ground");
        block(kBlock, 1);
        seconds(30, view(0, disc));
    } else if (mode == "moving") {                    // it moves, so it is no problem, whatever the state says
        block(kBlock, 0x10);
        for (int i = 0; i < 60; ++i) { place(float(i), 130); seconds(1, view(0, disc)); }
        mark("ground");
        block(kBlock, 1);
        seconds(5, view(0, disc));
    } else if (mode == "cell") {
        block(kBlock, 1);
        cell(64, 0);                                  // only the cell under the player
        camera(0, 0, 0);                              // the grid never started
        seconds(30, view(0, disc));
        mark("next cell");
        place(-20, 230);
        seconds(5, view(0, disc));
    } else if (mode == "cell-addon") {                // the ground is loaded: its file did its part
        block(kBlock, 1);
        cell(64, 0);
        seconds(30, view(0, addon));
    } else if (mode == "nan-camera" || mode == "nan-recovers") {
        w32(kGridPointer, 0);
        seconds(20, view(0, disc, false));            // the level loads, without a grid yet
        w32(kGridPointer, kGrid);
        camera(kNaN, kNaN);
        seconds(3, view(0, disc, false));
        block(kBlock, 1);
        for (uint32_t i = 0; i < kSide * kSide; ++i) cell(i, 0);
        if (mode == "nan-recovers") { camera(-20, 130.5f); cell(64, 1); }
        seconds(30, view(0, disc));
    } else if (mode == "old-grid") {                  // the last level's grid is not the new level's
        block(kBlock, 1);
        seconds(3, view(0, disc));
        camera(kNaN, kNaN);
        seconds(4, view(1, update, false));           // still there while the next level opens
        w32(kGridPointer, 0);
        seconds(2, view(1, update, false));
        w32(kGridPointer, kGrid);                     // the same address again
        camera(0, 0, 0);
        seconds(2, view(1, update, false));
        camera(-20, 130.5f);
        seconds(3, view(1, update));
    } else if (mode == "cell-edge") {
        block(kBlock, 1);
        for (uint32_t i = 0; i < kSide * kSide; ++i) cell(i, 0);
        cell(9, 1);                                   // x clamped to 9, z to 0
        place(99999, -99999);
        seconds(5, view(0, disc));
    } else if (mode == "implausible") {
        const std::string spoils[] = {"handle", "vtable", "own", "table", "body", "position", "size", "side", "cells", "odd-cells",
                                      "grid", "block", "block-high"};
        for (uint64_t i = 0; i < std::size(spoils); ++i) {
            world();
            block(kBlock, 1);
            for (uint32_t c = 0; c < kSide * kSide; ++c) cell(c, 0);  // would be a problem, were it readable
            const std::string& s = spoils[i];
            if (s == "handle") w32(kLocalHandle, 0);
            if (s == "vtable") w32(kActor, 0x01234567);
            if (s == "own") w32(kActor + 4, kHandle + 1);
            if (s == "table") w32(kTablePointer, 0xfffffff0);
            if (s == "body") w32(kActor + 1432, 0);
            if (s == "position") place(kNaN, 0);
            if (s == "size") wf(kGrid + 8, 0);
            if (s == "side") w32(kGrid + 12, 1000000);
            if (s == "cells") w32(kGrid + 40, 0xfffffff0);
            if (s == "odd-cells") w32(kGrid + 40, kCells + 1);
            if (s == "grid") w32(kGridPointer, 12);
            if (s == "block") block(kVm - 4, 0);      // points outside guest memory
            if (s == "block-high") block(0xfffffff0, 0);
            seconds(10, view(i, disc));
            mark(s.c_str());
            seconds(30, view(i, disc));
        }
    } else if (mode == "off-foot") {
        block(0, 0);
        seconds(120, view(0, addon, false));          // menus and loading screens are not judged
    } else if (mode == "unknown-file") {
        block(0, 0);
        mag::session::MatchView v;                    // the runtime reported nothing
        v.on_foot = true;
        for (int i = 0; i < 20; ++i) hook(v);
    } else {
        return 2;
    }
    return 0;
}
