"""The game's own deletion of a damaged disk cache (src/game_cache_delete.cpp).

The check stands in for the game's start: open both files, compare their headers, and on a failure
delete both and open them again. The files are synthetic."""
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

CHECK = r'''
#include "ppu_context.h"
#undef NDEBUG
#include <algorithm>
#include <cassert>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <map>
#include <string>
namespace fs = std::filesystem;
static uint8_t memory[0x2000];
extern "C" { uint8_t* vm_base = memory; uint32_t ppu_vm_size = sizeof memory; const char* ppu_vfs_root = nullptr; }
static std::map<uint32_t, void (*)(ppu_context*)> first;
extern "C" void ps3_hle_register_ctx(uint32_t nid, const char*, void (*fn)(ppu_context*)) { first.emplace(nid, fn); }
extern "C" void mag_register_cache_delete(void);

static int64_t remove_guest(const std::string& path, uint32_t at = 0x100) {
    std::memset(memory, 0, sizeof memory);
    std::memcpy(memory + at, path.c_str(), std::min(path.size(), sizeof memory - at));
    ppu_context ctx{};
    ctx.gpr[3] = at;
    first.at(0x7F4677A8)(&ctx);
    return int64_t(ctx.gpr[3]);
}
static const std::string header = "synthetic" + std::string(503, 'h');
static void put(const fs::path& file, const std::string& bytes) { std::ofstream(file, std::ios::binary) << bytes; }
static std::string head(const fs::path& file) {
    std::ifstream in(file, std::ios::binary);
    std::string bytes(512, '\0');
    in.read(bytes.data(), 512);
    return bytes.substr(0, size_t(in.gcount()));
}
// How many tries the game's start needs with this pair (10: it would go on for ever).
static int start(const fs::path& folder, const std::string& guest) {
    for (int tries = 1; tries < 10; tries++) {
        for (const char* name : {"cache.idx", "cache.dat"}) std::ofstream(folder / name, std::ios::binary | std::ios::app);
        const std::string idx = head(folder / "cache.idx"), dat = head(folder / "cache.dat");
        if (idx.size() < 512 && dat.size() < 512) { put(folder / "cache.idx", header); put(folder / "cache.dat", header); return tries; }
        if (idx == header && dat == header) return tries;
        for (const char* name : {"cache.idx", "cache.dat"})
            if (remove_guest(guest + name) != 0) return -1;  // the game goes on without its cache
    }
    return 10;
}
int main(int, char** argv) {
    const fs::path root = argv[1];
    mag_register_cache_delete();
    const std::string guest = "/dev_hdd1/cache/TEST00000/data/";
    for (const bool own_mount : {false, true}) {  // v1.0: under the game files; 2.12: PS3_HDD1_ROOT
        const fs::path mount = root / (own_mount ? "hdd1" : "vfs"), folder = mount / "cache/TEST00000/data";
        const std::string vfs = (root / "vfs").string();
        ppu_vfs_root = vfs.c_str();
        if (own_mount) setenv("PS3_HDD1_ROOT", mount.string().c_str(), 1); else unsetenv("PS3_HDD1_ROOT");
        fs::create_directories(folder);
        const auto pair = [&](const char* idx, const char* dat) {
            for (auto [name, state] : {std::pair{"cache.idx", idx}, std::pair{"cache.dat", dat}}) {
                fs::remove(folder / name);
                if (!std::strcmp(state, "empty")) put(folder / name, "");
                if (!std::strcmp(state, "short")) put(folder / name, header.substr(0, 100));
                if (!std::strcmp(state, "other")) put(folder / name, std::string(4096, 'x'));
                if (!std::strcmp(state, "good")) put(folder / name, header + "contents");
            }
            return start(folder, guest);
        };
        assert(pair("missing", "missing") == 1);
        assert(pair("good", "good") == 1 && fs::file_size(folder / "cache.dat") == 520);  // kept
        for (const char* bad : {"missing", "empty", "short", "other"}) {
            assert(pair("good", bad) == 2 && fs::file_size(folder / "cache.idx") == 512);
            assert(pair(bad, "good") == 2 && fs::file_size(folder / "cache.dat") == 512);
        }
        // Only those two files, only there; the runtime's answer (success) for everything else.
        put(folder / "cache.dat.backup", "x"); put(folder / "save.dat", "x"); put(mount / "cache.dat", "x");
        put(root / "cache.dat", "x");
        for (const std::string& path : {guest + "cache.dat.backup", guest + "save.dat", std::string("/dev_hdd1/cache.dat"),
                                        std::string("/dev_hdd0/cache/cache.dat"), std::string("/dev_hdd1/cache/../../cache.dat"),
                                        std::string(""), guest})
            assert(remove_guest(path) == 0);
        assert(fs::exists(folder / "cache.dat.backup") && fs::exists(folder / "save.dat") && fs::exists(mount / "cache.dat") && fs::exists(root / "cache.dat"));
        assert(remove_guest("/dev_hdd1/cache/TEST00000/data/cache.dat", 0x1FF0) == 0);  // runs out of memory
        assert(fs::exists(folder / "cache.dat"));
        // A file that cannot be deleted (here a folder with something in it) is an error, not a success.
        fs::remove(folder / "cache.dat"); fs::create_directories(folder / "cache.dat/inside");
        assert(uint32_t(remove_guest(guest + "cache.dat")) == 0x80010029u);
        fs::remove_all(folder / "cache.dat");
        assert(remove_guest(guest + "cache.dat") == 0);  // already gone
    }
    // What the runtime does by itself: success, and nothing deleted.
    first[0x7F4677A8] = [](ppu_context* ctx) { ctx->gpr[3] = 0; };
    const fs::path folder = root / "hdd1/cache/TEST00000/data";
    put(folder / "cache.idx", header); fs::remove(folder / "cache.dat");
    assert(start(folder, guest) == 10);
}
'''


class GameCacheDeleteTests(unittest.TestCase):
    def test_a_damaged_pair_is_replaced_once_and_nothing_else_is_deleted(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / 'ppu_context.h').write_text('#pragma once\n#include <cstdint>\nstruct ppu_context { uint64_t gpr[32]; };\n')
            (tmp / 'check.cpp').write_text(CHECK)
            subprocess.run(['c++', '-std=c++17', '-Wall', '-Wextra', '-Werror', '-I' + str(tmp), str(ROOT / 'src/game_cache_delete.cpp'),
                            str(tmp / 'check.cpp'), '-o', str(tmp / 'check')], check=True, timeout=120)
            (tmp / 'files').mkdir()
            run = subprocess.run([str(tmp / 'check'), str(tmp / 'files')], capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stderr[-2000:])
            self.assertIn('[mag-cache] the game found its disk cache damaged and deleted /dev_hdd1/cache/TEST00000/data/cache.dat', run.stderr)
            self.assertNotIn(str(tmp), run.stderr)
            # A deletion that is not carried out is said once, however often the game asks.
            self.assertEqual(run.stderr.count('the game deleted /dev_hdd1/cache/TEST00000/data/save.dat; MAG reports success but keeps the file'), 1)

    def test_the_handler_comes_before_the_runtime_s(self):
        main = (ROOT / 'src/main.cpp').read_text()
        self.assertLess(main.index('    mag_register_cache_delete();'), main.index('    ppu_fs_register();'))
        self.assertIn('src/game_cache_delete.cpp', (ROOT / 'CMakeLists.txt').read_text())


if __name__ == '__main__':
    unittest.main()
