// Synthetic guest memory for the 2.12 level check (tests/test_v212_level_check.py). No game data:
// the block address and every byte below are invented to exercise the documented state words.
#include "v212_level_check.h"
#include "mag_session_monitor.h"
#include "player_sign_in_refusal.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

extern "C" {
uint8_t* vm_base;
uint32_t ppu_vm_size;
}

// Stand-ins for the session monitor's seam (tests/session_monitor.cpp covers the real one).
namespace {
mag::session::SecondHook hook;
std::vector<std::string> problems;
}
void mag::session::set_second_hook(SecondHook next) { hook = next; }
void mag::session::record_level_problem(const std::string& map, const std::string& archive, const std::string& problem) {
    problems.push_back(map + "|" + archive + "|" + problem);
}

namespace {
constexpr uint32_t kVm = 0x1800000, kPointer = 0x1784f38, kBlock = 0x1700000;
void w32(uint32_t ea, uint32_t v) { for (int i = 0; i < 4; ++i) vm_base[ea + i] = uint8_t(v >> (24 - 8 * i)); }
void block(uint32_t pointer, uint32_t status) {
    w32(kPointer, pointer);
    if (pointer >= kBlock && pointer < kVm - 96) w32(pointer + 92, status);
}
mag::session::MatchView view(uint64_t match, const std::string& archive, bool on_foot = true) {
    mag::session::MatchView v;
    v.on_foot = on_foot;
    v.match = match;
    v.archive = archive;
    const size_t slash = archive.rfind('/'), end = archive.rfind(".psarc");
    if (end != std::string::npos) v.map = archive.substr(slash + 1, end - slash - 1);
    return v;
}
void seconds(int n, const mag::session::MatchView& v) { for (int i = 0; i < n; ++i) hook(v); }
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
    const std::string levels = "USRDIR/run/mag/ps3/levels/";
    const std::string addon = "/dev_hdd0/game/BCUS98110/" + levels + "mag_3fsabotage_valor_final.psarc";
    const std::string update = "/dev_hdd0/game/BCUS98110/" + levels + "mag_synthetic_final.psarc";
    const std::string disc = "/dev_bdvd/PS3_GAME/" + levels + "mag_synthetic_final.psarc";
    if (mode == "loaded") {
        block(kBlock, 1);
        seconds(30, view(0, disc));                   // one line for the whole match
        block(0, 0);
        seconds(30, view(0, disc));                   // the level unloading later changes nothing
        block(kBlock, 1 | 8);                         // loaded, with another read in flight
        seconds(5, view(1, addon));                   // the next match gets its own line
    } else if (mode == "null") {
        block(0, 0);
        seconds(9, view(0, addon));
        mark("nine seconds");
        seconds(60, view(0, addon));
    } else if (mode == "failed") {
        block(kBlock, 0x10);
        seconds(5, view(0, disc));
        seconds(1, view(0, disc, false));             // off foot: the seconds start again
        seconds(9, view(0, disc));
        mark("nine seconds");
        seconds(60, view(0, disc));
    } else if (mode == "pending") {
        block(kBlock, 8);
        seconds(59, view(0, update));
        mark("fifty-nine seconds");
        seconds(60, view(0, update));
    } else if (mode == "slow-load") {
        block(kBlock, 8);
        seconds(40, view(0, disc));
        block(kBlock, 1);
        seconds(10, view(0, disc));
    } else if (mode == "off-foot") {
        block(0, 0);
        seconds(120, view(0, addon, false));          // menus and loading screens are not judged
    } else if (mode == "unreadable") {
        block(kVm - 4, 0);                            // points outside guest memory
        seconds(120, view(0, addon));
        block(0xffffffff, 0);
        seconds(120, view(1, addon));
    } else if (mode == "unknown-file") {
        block(0, 0);
        seconds(20, view(0, ""));                     // the runtime did not report the archive
    } else {
        return 2;
    }
    for (const auto& p : problems) std::printf("%s\n", p.c_str());
    return 0;
}
