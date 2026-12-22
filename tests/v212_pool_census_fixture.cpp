// Synthetic guest memory for the 2.12 pool census (tests/test_v212_pool_census.py). No game data:
// every address, token and ID below is invented to exercise the documented layout.
#include "v212_pool_census.h"
#include <cassert>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <string>
#include <thread>
#include <sys/mman.h>
#include <unistd.h>

extern "C" {
uint8_t* vm_base;
uint32_t ppu_vm_size;
}

namespace {
namespace fs = std::filesystem;
constexpr uint32_t kVm = 0x2000000, kRecords = 0x1900000, kTypes = 60;
void w32(uint32_t ea, uint32_t v) { vm_base[ea] = v >> 24; vm_base[ea+1] = v >> 16; vm_base[ea+2] = v >> 8; vm_base[ea+3] = v; }
uint32_t rec(uint32_t t) { return kRecords + t * 160; }
uint32_t handle(uint32_t t, uint32_t slot) { return (0x1000 + t * 0x40 + slot) << 16 | 0x55; }
void family(uint32_t t, uint32_t capacity, uint32_t stride, uint32_t storage, uint32_t record_type) {
    w32(rec(t) + 12, stride); w32(rec(t) + 16, capacity); w32(rec(t) + 20, record_type); w32(rec(t) + 156, storage);
}
void allocate(uint32_t t, uint32_t slot, uint32_t token, uint32_t id) {
    const uint32_t r = rec(t), word = r + 24 + 4 * (slot / 32);
    uint32_t bits = uint32_t(vm_base[word]) << 24 | uint32_t(vm_base[word+1]) << 16 | uint32_t(vm_base[word+2]) << 8 | vm_base[word+3];
    w32(word, bits | 1u << (slot % 32));
    uint32_t count = uint32_t(vm_base[r+152]) << 24 | uint32_t(vm_base[r+153]) << 16 | uint32_t(vm_base[r+154]) << 8 | vm_base[r+155];
    w32(r + 152, count + 1);
    uint32_t stride = uint32_t(vm_base[r+12]) << 24 | uint32_t(vm_base[r+13]) << 16 | uint32_t(vm_base[r+14]) << 8 | vm_base[r+15];
    uint32_t storage = uint32_t(vm_base[r+156]) << 24 | uint32_t(vm_base[r+157]) << 16 | uint32_t(vm_base[r+158]) << 8 | vm_base[r+159];
    const uint32_t e = storage + slot * stride;
    w32(e + 20, token); w32(e + 24, id);
    w32(e + 4, handle(t, slot));
    for (uint32_t i = 48; i < 64; ++i) vm_base[e + i] = uint8_t(0xa0 + i);
}
uint32_t pid(uint32_t t, uint32_t slot) { return t << 24 | 0x800000 | slot; }
void wf(uint32_t ea, float f) { uint32_t v; std::memcpy(&v, &f, 4); w32(ea, v); }
void triggers() {
    // Invented trigger objects (vtable word 0x01567ce8) reachable through the handle table at 0x1680370.
    w32(0x1680370, 0x1c00000);
    // Triggers A and B belong to objective 1, C to objective 0.
    const uint32_t objects[3] = {0x1c80000, 0x1c80100, 0x1c80200}, tokens[3] = {0x7a000001, 0x7a000002, 0x7a000003};
    const uint32_t owners[3] = {1, 1, 0};
    for (uint32_t i = 0; i < 3; ++i) {
        w32(objects[i], 0x01567ce8); w32(objects[i] + 4, (5 + i) << 16 | (0x11 * (i + 1)));
        w32(objects[i] + 172, pid(13, owners[i]));
        w32(objects[i] + 188, tokens[i]); w32(0x1c00000 + 40 + 4 * (5 + i), objects[i]);
    }
    auto array = [&](uint32_t slot, uint32_t begin, uint32_t count, uint32_t capacity) {
        const uint32_t words = 0x1a00000 + slot * 512 + 404;
        w32(words, begin); w32(words + 4, begin + 4 * count); w32(words + 8, begin + 4 * capacity);
    };
    array(0, 0x1c90100, 1, 1); w32(0x1c90100, objects[2]);      // objective 0 holds trigger C
    array(1, 0x1c90000, 2, 4);                                  // objective 1 holds B, A
    w32(0x1c90000, objects[1]); w32(0x1c90004, objects[0]);
    w32(0x1c90008, objects[1]);                                 // spare storage past the end: not an entry
    w32(0x1a00000 + 1 * 512 + 360, 0x1c90100);                  // a pointer to objective 0's array: not its own
    w32(0x1a00000 + 5 * 512 + 320, objects[1]);                 // objective 5 has no array, only a stray pointer
    wf(0x1a20000 + 0 * 128 + 32, 1.5f); wf(0x1a20000 + 0 * 128 + 36, -2.25f); wf(0x1a20000 + 0 * 128 + 40, 100.0f);
}
void level(bool loaded) {
    for (uint32_t t : {13u, 39u, 45u, 14u}) { std::memset(vm_base + rec(t) + 24, 0, 128); w32(rec(t) + 152, 0); }
    if (!loaded) return;
    for (uint32_t s : {0u, 1u, 5u}) allocate(13, s, 0x13000000 + s, pid(13, s));
    // Objective 1: state 3, owner 1, forward spawn point = spawn slot 2. Spawn 2 is gated by emplacement 0.
    w32(0x1a00000 + 1 * 512 + 124, 3); w32(0x1a00000 + 1 * 512 + 180, 1);
    vm_base[0x1a00000 + 1 * 512 + 184] = 0; vm_base[0x1a00000 + 1 * 512 + 185] = 1;
    w32(0x1a00000 + 1 * 512 + 464, handle(39, 2));
    for (uint32_t s = 0; s < 5; ++s) allocate(39, s, 0x39000000 + s, pid(39, s));
    for (uint32_t s : {0u, 1u}) allocate(45, s, 0x45000000 + s, pid(45, s));
    allocate(14, 0, 0x14000000, 14u << 24);  // a creator-named slot: untagged ObjectID
    vm_base[0x1a10000 + 2 * 192 + 125] = 1; w32(0x1a10000 + 2 * 192 + 132, 8);
    vm_base[0x1a10000 + 2 * 192 + 124] = 1; w32(0x1a10000 + 2 * 192 + 128, 1);
    w32(0x1a10000 + 2 * 192 + 136, 3); w32(0x1a10000 + 2 * 192 + 140, 2);
    w32(0x1a10000 + 2 * 192 + 144, handle(14, 0));
}
bool wait_for(const fs::path& path, int ms = 6000) {
    for (int i = 0; i < ms / 10; ++i) { if (fs::exists(path)) return true; std::this_thread::sleep_for(std::chrono::milliseconds(10)); }
    return false;
}
void settle_wait(int ms) { std::this_thread::sleep_for(std::chrono::milliseconds(ms)); }
}

int main(int argc, char** argv) {
    assert(argc == 3);
    const std::string mode = argv[1];
    const fs::path dir = argv[2];
    vm_base = static_cast<uint8_t*>(mmap(nullptr, kVm, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0));
    assert(vm_base != MAP_FAILED);
    ppu_vm_size = kVm;
    w32(0x1784280, mode == "not-ready" ? 1 : 2);
    w32(0x1784290 + 40, kTypes); w32(0x1784290 + 48, kRecords);
    for (uint32_t t = 0; t < kTypes; ++t) w32(rec(t) + 20, 255);
    family(13, 32, 512, 0x1a00000, 13); family(39, 128, 192, 0x1a10000, 39);
    family(45, 32, 128, 0x1a20000, 45); family(14, 16, 512, 0x1a30000, 14);
    family(2, 8, 256, 0x1a40000, 2);
    family(21, 8, 256, 0x1a60000, 21);
    allocate(21, 0, 0x21000000, pid(21, 0));
    w32(0x1a60000 + 200, 0x1a30000);       // turret 0 points at emplacement 0
    w32(0x1a60000 + 204, 0x1a30004);       // not an element start: ignored
    allocate(2, 3, 0x02000003, mode == "faults" ? pid(2, 4) : pid(2, 3));
    level(true);
    triggers();
    if (mode == "faults") {
        family(46, 4, 64, 0x1a50000, 47);  // record names another type
        allocate(46, 0, 0x46000000, pid(46, 0));
        family(45, 32, 4096, 0x1b00000, 45);  // storage in a protected page
        assert(mprotect(vm_base + 0x1b00000, 0x10000, PROT_NONE) == 0);
        w32(0x1a00000 + 0 * 512 + 408, 0x1c900fc);  // objective 0's trigger array ends before it begins
        w32(0x1c90004, 0x1c90200);                  // objective 1's second entry is not a trigger
        family(39, 4, 192, 0x1a10000, 39);  // slot 4 is allocated beyond the capacity
    }
    if (mode == "bad-guard") vm_base[0x25ebb0 + 7] ^= 0x5a;
    std::ofstream(dir / "census-label.txt") << "sab/synthetic\"map/row-1\\join\x01" << "\nsecond line\n";
    if (mode == "off") unsetenv("MAG_V212_POOL_CENSUS");
    else setenv("MAG_V212_POOL_CENSUS", (mode == "bad-dir" ? dir / "missing" : dir).c_str(), 1);
    setenv("MAG_V212_POOL_CENSUS_POLL_MS", mode == "bad-poll" ? "10" : "50", 1);
    if (mode == "raw") setenv("MAG_V212_POOL_CENSUS_RAW_BYTES", "64", 1);
    if (mode == "raw-families") { setenv("MAG_V212_POOL_CENSUS_RAW_BYTES", "1024", 1); setenv("MAG_V212_POOL_CENSUS_RAW_FAMILIES", "13,45", 1); }
    if (mode == "bad-families") setenv("MAG_V212_POOL_CENSUS_RAW_FAMILIES", "13", 1);
    if (mode == "timed") setenv("MAG_V212_POOL_CENSUS_TIMED_S", "1,2", 1);
    if (mode == "bad-timed") setenv("MAG_V212_POOL_CENSUS_TIMED_S", "1,0", 1);
    if (mode == "bad-raw") setenv("MAG_V212_POOL_CENSUS_RAW_BYTES", "30", 1);
    const int rc = mag_v212_pool_census_init();
    std::printf("init=%d\n", rc);
    std::fflush(stdout);
    if (rc != 1) { settle_wait(400); return 0; }
    assert(mag_v212_pool_census_init() == 1);
    if (mode == "not-ready") {
        settle_wait(600);
        std::ofstream(dir / "census-request") << "";
        assert(wait_for(dir / "pool-census-001.json"));
        return 0;
    }
    assert(wait_for(dir / "pool-census-001.json"));
    if (mode == "timed") {
        assert(wait_for(dir / "pool-census-003.json", 8000));
        return 0;
    }
    if (mode != "capture") return 0;
    settle_wait(600);  // unchanged pools: no second settled snapshot
    assert(!fs::exists(dir / "pool-census-002.json"));
    level(false);
    settle_wait(300);
    level(true);  // the same map again
    assert(wait_for(dir / "pool-census-002.json"));
    std::ofstream(dir / "census-request") << "";
    assert(wait_for(dir / "pool-census-003.json"));
    settle_wait(200);
    assert(!fs::exists(dir / "census-request"));
    return 0;
}
