// Manufactured native WWS job and a stand-in downstream hook.
#include "mag_extension.h"
#include "spu_context.h"
#include "spurs_native_pm.h"
#include "libs/video/rsx_pass_cost.h"
#include <cassert>
#include <memory>
#include <string>

static unsigned calls, tags, kind, slot;
static int downstream(spu_context*, uint32_t) { ++calls; return 7; }
static spurs_native_pm_payload_fn payload = downstream;
extern "C" {
void spurs_native_pm_set_payload_hook(spurs_native_pm_payload_fn h) { payload = h; }
spurs_native_pm_payload_fn spurs_native_pm_payload_hook() { return payload; }
int rsx_pass_enabled;
int rsx_pass_ablate(const char*, const char*) { assert(false); return 0; }
void rsx_pass_enable(uint32_t label) { assert(label == 0x480); ++rsx_pass_enabled; }
void rsx_pass_tag(uint32_t release, unsigned pass, unsigned fence) {
    assert(release == 0x8000108C && pass == kind && fence == slot);
    ++tags;
}
}

int main(int argc, char** argv) {
    assert(argc == 2);
    if (auto start = mag_extension()->start) start("synthetic");
    if (std::string(argv[1]) == "off") {
        assert(!rsx_pass_enabled && payload == downstream);
        return 0;
    }
    assert(rsx_pass_enabled == 1 && payload != downstream);
    auto c = std::make_unique<spu_context>();
    c->ls = c->ls_store;
    c->gpr[3]._u32[0] = 0x200;
    spu_ls_write32(c.get(), 0x220, 0x400);
    auto set = [&](unsigned at, uint32_t v) { spu_ls_write32(c.get(), 0x400 + at, v); };
    set(0, 0x11000);
    set(4, 0x11080);
    set(8, 0x8000);
    set(0x1C, 0x80000000);
    set(0x20, 0x10000);
    auto& m = c->resident_code[0];
    m.image_id = 5;
    m.lsa = 0x4000;
    m.size = 0x20000;
    auto run = [&](unsigned module, unsigned entry, unsigned groups, unsigned pass, unsigned fence) {
        kind = pass;
        slot = fence;
        m.source_ea = module;
        set(0x24, fence);
        set(0x40, groups);
        assert(payload(c.get(), entry) == 7);
    };
    run(0x01378F00, 0x12818, 0xCFE, RP_DEPTH, 0);
    run(0x0139A780, 0x12D38, 2, RP_OTHER, 1);
    run(0x01389B00, 0x129E8, 0xFE, RP_SHADOW0, 2);
    run(0x01362900, 0x17988, 0x1FFFF, RP_MAIN, 4);
    assert(tags == 4);
    run(0x01362900, 0x17988, 2, RP_MAIN, 0);
    run(0x01378F00, 0x17988, 0x1FFFF, RP_MAIN, 0);
    set(4, 0x19000);
    run(0x01362900, 0x17988, 0x1FFFF, RP_MAIN, 0);
    c->gpr[3]._u32[0] = 0xFFFFFFFF;
    run(0x01362900, 0x17988, 0x1FFFF, RP_MAIN, 0);
    assert(tags == 4 && calls == 8);
}
