// Retail 2.12 only. No recording and no replacement. The native WWS manager
// supplies a staged parameter block before the job can publish its first
// marker. See behavior/material-flush-job-v212.md, Identity, Root input,
// Ordering and Stream. The block belongs to the worker only during this call.
#include "mag_extension.h"
#include "spu_context.h"
#include "spurs_native_pm.h"
#include "libs/video/rsx_pass_cost.h"

#include <cstdio>
#include <cstdlib>
#include <cstring>

namespace {
spurs_native_pm_payload_fn previous;

struct Writer {
    uint32_t module, entry, groups;
    unsigned pass;
};
constexpr Writer writers[] = {
    {0x01378F00, 0x12818, 0x0CFE, RP_DEPTH},
    {0x0139A780, 0x12D38, 0x0002, RP_OTHER},
    {0x01389B00, 0x129E8, 0x00FE, RP_SHADOW0}, // numbered at the consumer
    {0x01362900, 0x17988, 0x1FFFF, RP_MAIN},
};

void observe(const spu_context* c, const Writer& w) {
    for (const auto& m : c->resident_code) {
        if (!m.image_id || m.source_ea != w.module || w.entry < m.lsa ||
            w.entry - m.lsa >= m.size) continue;

        // Native WWS public job context, as constructed by wwsjm_context_build.
        const uint32_t context = c->gpr[3]._u32[0];
        if (!c->ls || context > SPU_LS_MASK - 0x23) break;
        const uint32_t p = spu_ls_read32(c, context + 0x20);
        if (p > SPU_LS_MASK - 0x4F || (p & 15)) break;
        auto field = [=](unsigned offset) { return spu_ls_read32(c, p + offset); };
        const uint32_t start = field(0), cursor = field(4), size = field(8);
        const uint32_t epoch = field(0x1C), base = field(0x20), fence = field(0x24);
        if (field(0x40) != w.groups || fence >= 32 || (cursor & 127) ||
            start < base || cursor < start || size < 128 || cursor - start > size - 128 ||
            uint64_t(start - base) + size > (1ull << 30) || (epoch & 0x3FFFFFFF)) break;
        rsx_pass_tag(epoch | (cursor - base + 12), w.pass, fence);
        return;
    }
    // Entry addresses alone are ambiguous. Leave unrelated modules alone.
}

int hook(spu_context* c, uint32_t entry) {
    for (const auto& w : writers)
        if (entry == w.entry) observe(c, w);
    return previous ? previous(c, entry) : 0;
}

void start(const char*) {
    const char* pm = std::getenv("PS3RECOMP_SPURS_NATIVE_PM");
    if (!pm || !*pm || !std::strcmp(pm, "0")) {
        std::fprintf(stderr, "[world cost] native WWS manager required, disabled\n");
        return;
    }
    rsx_pass_enable(0x480);
    const char* skip = std::getenv("MAG_WORLD_SKIP");
    if (skip && *skip && std::strcmp(skip, "0") &&
        !rsx_pass_ablate(skip, std::getenv("MAG_WORLD_ARM")))
        std::fprintf(stderr, "[world cost] invalid arm or stale arm file, no skips\n");
    previous = spurs_native_pm_payload_hook();
    spurs_native_pm_set_payload_hook(hook);
}

struct Registration {
    Registration() {
        const char* on = std::getenv("MAG_WORLD_COST");
        if (!on || std::strcmp(on, "1")) return;
        MagExtensionCallbacks callbacks{};
        callbacks.start = start;
        if (mag_extension_register(&callbacks))
            std::fprintf(stderr, "[world cost] registration failed\n");
    }
} registration;
} // namespace
