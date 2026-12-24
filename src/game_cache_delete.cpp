// Lets the game delete its own damaged disk cache.
//
// The launcher and the engine keep a cache of disc data in two files, cache.idx and cache.dat, under
// /dev_hdd1/cache (up to about 534 MB). At its start the game compares the header of both. When one
// is missing or cut short, or a header is not the expected one, it deletes the pair, opens it again
// and starts an empty cache. The runtime's cellFsUnlink reports success without deleting anything,
// so the game found the same broken pair again, without end, behind a black window.
//
// This handler deletes those two files and nothing else; every other path keeps the runtime's
// answer, with a log line. The game alone decides that a cache is broken. ps3recomp should do this itself; drop this
// file once a pinned runtime does.
#include "ppu_context.h"
#include <cerrno>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <set>
#include <string>

extern "C" uint8_t* vm_base;
extern "C" uint32_t ppu_vm_size;
extern "C" const char* ppu_vfs_root;
extern "C" void ps3_hle_register_ctx(uint32_t nid, const char* name, void (*fn)(ppu_context*));

namespace {
// The host file of a guest path that names one of the two cache files, else "". The mapping is the
// runtime's own (runtime/ppu/ppu_fs.cpp, host_path).
std::string cache_file(const std::string& guest) {
    const std::string mount = "/dev_hdd1/", cache = mount + "cache/";
    if (guest.compare(0, cache.size(), cache) != 0 || guest.find("..") != std::string::npos ||
        guest.find('\\') != std::string::npos) return "";
    const std::string name = guest.substr(guest.rfind('/') + 1);
    if (name != "cache.idx" && name != "cache.dat") return "";
    const char* root = std::getenv("PS3_HDD1_ROOT");
    if (!root || !*root) root = ppu_vfs_root;
    return root && *root ? std::string(root) + "/" + guest.substr(mount.size()) : "";
}
// A deletion the game believes happened: said once per path, for the first 20 paths.
void ignored(const std::string& guest) {
    static std::mutex lock;
    static std::set<std::string> said;
    std::lock_guard<std::mutex> hold(lock);
    if (said.size() < 20 && said.insert(guest).second)
        std::fprintf(stderr, "[mag-cache] the game deleted %s; MAG reports success but keeps the file\n", guest.c_str());
}
void unlink_file(ppu_context* ctx) {
    std::string guest;
    for (uint32_t at = uint32_t(ctx->gpr[3]); guest.size() < 1024 && (!ppu_vm_size || at < ppu_vm_size) && vm_base[at]; ++at)
        guest += char(vm_base[at]);
    ctx->gpr[3] = 0;
    const std::string file = cache_file(guest);
    if (file.empty()) return ignored(guest);
    if (std::remove(file.c_str()) == 0) {
        std::fprintf(stderr, "[mag-cache] the game found its disk cache damaged and deleted %s; it builds a new one\n", guest.c_str());
    } else if (errno != ENOENT) {
        // The game then runs without this cache instead of trying again.
        std::fprintf(stderr, "[mag-cache] cannot delete the damaged %s: %s\n", guest.c_str(), std::strerror(errno));
        ctx->gpr[3] = uint64_t(int64_t(int32_t(0x80010029)));  // CELL_FS_EACCES
    }
}
}
// Before ppu_fs_register: the runtime calls the handler that was registered first.
extern "C" void mag_register_cache_delete(void) {
    ps3_hle_register_ctx(0x7F4677A8u, "cellFsUnlink [MAG disk cache]", unlink_file);
}
