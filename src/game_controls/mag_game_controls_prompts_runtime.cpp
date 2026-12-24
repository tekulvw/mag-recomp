/* Lifetime of the keyboard and mouse button prompts (docs/native-controls.md, section 12). Built with
 * the controls adapter; on with it unless MAG_GAME_PROMPTS=0. The controls hook callback hands the
 * prompt events here (mag_game_prompts_hook). */
#include "mag_extension.h"
#include "mag_game_controls_memory.h"
#include "mag_game_controls_icons.h"
#include "mag_game_controls_prompts.h"
#include "mag_game_controls_shapes.h"
#include "player_input_capture.h"
#include "player_prompt_labels.h"
#include "libs/video/rsx_draw_engine.h"
#include "ppu_recomp.h"
#include "memory/vm.h"
#include <algorithm>
#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <string>

extern "C" void ps3_indirect_call(ppu_context*);
bool mag_game_prompts_hook(MagControlsHook, ppu_context*) noexcept;

namespace {
std::unique_ptr<MagGamePrompts> prompts;
// Picture prompts (section 12.5). Made once and kept for the process: the renderer may still be
// decoding one of its pictures when the session stops.
MagGamePromptIcons* icons;
std::atomic<bool> icons_on{false};
std::atomic<MagGamePrompts*> active{};
// Pictures the movies draw as shapes (section 12.7). Kept for the process like the icons: a game
// thread may still be drawing when the adapter stops.
MagGamePromptShapes* shapes = nullptr;
std::atomic<MagGamePromptShapes*> active_shapes{};
// The rewritten texts live in the last 16 KB of the runtime's HLE window: guest memory the game is
// never given (it learns HLE addresses only through the SDK's own queries) and that the SDK's fixed
// uses (GCM labels and tables, RSX device records, codec scratch) leave free at the bottom. The
// key pictures on their way to the movie renderer have the 32 KB before them.
constexpr uint32_t TextSize = MagGamePromptSlotSize * MagGamePromptSlots;
constexpr uint32_t ScratchSize = MagGamePromptShapes::ScratchSize + TextSize;
uint32_t scratch_base() { return VM_HLE_INJECT_BASE + VM_HLE_INJECT_SIZE - ScratchSize; }

bool in_scratch(uint32_t address, size_t size) {
    const uint32_t base = scratch_base();
    return address >= base && size <= ScratchSize && address - base <= ScratchSize - size;
}
bool in_guest(uint32_t address, size_t size) {
    return mag_game_controls_memory_range(VM_READY, ppu_vm_size, address, size) || in_scratch(address, size);
}
bool read(void*, uint32_t address, void* output, size_t size) {
    if (!in_guest(address, size)) return false;
    std::memcpy(output, vm_to_host(address), size);
    return true;
}
bool write(void*, uint32_t address, const void* input, size_t size) {
    if (!in_guest(address, size)) return false;
    std::memcpy(vm_to_host(address), input, size);
    return true;
}
bool enabled() {
    const char* controls = std::getenv("MAG_GAME_CONTROLS");
    const char* value = std::getenv("MAG_GAME_PROMPTS");
    return (!controls || std::strcmp(controls, "0")) && (!value || std::strcmp(value, "0"));
}

int answer_texture(void* user, const rsx_texture_source* source, const u8** replacement) {
    auto* handler = static_cast<MagGamePromptIcons*>(user);
    if (!handler || !source) return 0;
    const MagPromptTexture texture{source->format, source->width, source->height, source->levels,
                                   source->pitch, source->span, source->bytes};
    return handler->answer(texture, replacement) ? RSX_TEXTURE_OVERRIDE_INTEREST : 0;
}
MagGamePromptSources live_sources() {
    MagGamePromptSources sources;
    sources.last_device = mag::mag_controls_last_device;
    sources.policy = mag::mag_controls_current_policy;
    sources.bindings = mag::mag_controls_action_bindings;
    sources.label = mag::mag_prompt_label;
    sources.keyboard_pad_live = [] { return !mag_input_capture_keyboard_pad_muted(); };
    sources.system_button_bound = [](unsigned channel) {
        return mag_input_capture_keyboard_owned() && (mag_input_capture_system_keys(1) >> channel & 1);
    };
    sources.layout = mag_game_prompts_layout;
    sources.element_button = [](unsigned channel) {
        return mag_input_capture_keyboard_owned() && (mag_input_capture_element_buttons() >> channel & 1);
    };
    return sources;
}
bool keyboard_prompts() {
    static const MagGamePromptSources sources = live_sources();
    return mag_game_prompts_keyboard(sources);
}
bool traced() {
    const char* trace = std::getenv("MAG_GAME_CONTROLS_TRACE");
    return trace && !std::strcmp(trace, "1");
}
void start_icons() {
    if (!icons) {
        MagPromptIconSources sources;
        sources.keyboard = keyboard_prompts;
        sources.labels = [](const MagPromptIconIdentity& icon) {
            static const MagGamePromptSources keys = live_sources();
            return mag_game_prompts_icon_labels(icon, keys);
        };
        icons = new MagGamePromptIcons(std::move(sources));
    }
    icons->refresh();
    rsx_draw_engine_set_texture_override(answer_texture, icons);
    icons_on.store(true, std::memory_order_release);
}
// Lab branch only, not for a pull request: what the keys take of the movie renderer's cache, at most every
// 120 frames and only while keys are drawn or refused.
void count_shapes(const MagGamePromptShapes& handler) {
    static unsigned frames = 0;
    static uint64_t drawn = 0, failed = 0;
    if (++frames % 120 || (handler.drawn() == drawn && handler.failures() == failed)) return;
    const auto cache = handler.cache();
    std::fprintf(stderr, "[game-prompts] movie keys: %llu drawn (+%llu), %llu refused (+%llu), %llu copies, %u KB kept, cache free %u KB (least %u KB)\n",
                 static_cast<unsigned long long>(handler.drawn()), static_cast<unsigned long long>(handler.drawn() - drawn),
                 static_cast<unsigned long long>(handler.failures()), static_cast<unsigned long long>(handler.failures() - failed),
                 static_cast<unsigned long long>(cache.uploads), cache.used >> 10, cache.room >> 10, cache.least_room >> 10);
    drawn = handler.drawn(), failed = handler.failures();
}
// Once per host frame: a change of device, menu or key labels makes the renderer ask again.
void frame_poll() {
    if (const auto* handler = active_shapes.load(std::memory_order_acquire)) count_shapes(*handler);
    if (auto* handler = active_shapes.load(std::memory_order_acquire); handler && handler->refresh() && traced())
        std::fprintf(stderr, "[game-prompts] movie button shapes: %s\n", handler->showing_keys() ? "keys" : "the game's");
    if (!icons_on.load(std::memory_order_acquire) || !icons->refresh()) return;
    rsx_draw_engine_set_texture_override(answer_texture, icons);
    if (traced()) std::fprintf(stderr, "[game-prompts] menu icons: %s\n", icons->showing_keys() ? "key caps" : "the game's");
}
// A guest function called from inside a seam, on a frame below the seam's caller; the registers the
// interrupted function was entered with are put back, also when the call ends in an exception.
void guest_call(void* user, uint32_t code, uint32_t toc, std::span<const uint32_t> arguments) {
    auto* ctx = static_cast<ppu_context*>(user);
    struct Registers {
        ppu_context* ctx;
        uint64_t gpr[32];
        decltype(ppu_context::lr) lr;
        decltype(ppu_context::ctr) ctr;
        decltype(ppu_context::cr) cr;
        explicit Registers(ppu_context* c) : ctx(c), lr(c->lr), ctr(c->ctr), cr(c->cr) {
            std::copy(std::begin(c->gpr), std::end(c->gpr), gpr);
        }
        ~Registers() {
            std::copy(std::begin(gpr), std::end(gpr), ctx->gpr);
            ctx->lr = lr, ctx->ctr = ctr, ctx->cr = cr;
        }
    } const entry(ctx);
    ctx->gpr[1] = (entry.gpr[1] - 0x200) & ~uint64_t{15};
    ctx->gpr[2] = toc;
    for (size_t i = 0; i < arguments.size() && i < 8; ++i) ctx->gpr[3 + i] = arguments[i];
    ctx->ctr = code;
    ps3_indirect_call(ctx);
}

void start(const char*) {
    if (!enabled()) {
        std::fprintf(stderr, "[game-prompts] off\n");
        return;
    }
    start_icons();
    const uint32_t base = scratch_base();
    if ((ppu_vm_size && uint64_t(base) + ScratchSize > ppu_vm_size) || vm_commit(base, ScratchSize) != CELL_OK) {
        std::fprintf(stderr, "[game-prompts] off: no guest scratch for prompt texts and shapes\n");
        return;
    }
    MagGamePromptSources sources = live_sources();
    if (traced()) sources.trace = [](const std::string& line) { std::fprintf(stderr, "[game-prompts] %s\n", line.c_str()); };
    prompts = std::make_unique<MagGamePrompts>(MagGameControlsMemory{nullptr, read, write}, base + MagGamePromptShapes::ScratchSize,
                                               std::move(sources));
    active.store(prompts.get(), std::memory_order_release);
    MagPromptShapeSources pictures;
    pictures.keyboard = keyboard_prompts;
    pictures.labels = [](const MagPromptShapeIdentity& shape) {
        static const MagGamePromptSources keys = live_sources();
        return mag_game_prompts_shape_labels(shape, keys);
    };
    if (!shapes) shapes = new MagGamePromptShapes(MagGameControlsMemory{nullptr, read, write}, base, std::move(pictures));
    shapes->refresh();
    active_shapes.store(shapes, std::memory_order_release);
    std::fprintf(stderr, "[game-prompts] keyboard and mouse prompts on (MAG_GAME_PROMPTS=0 turns them off)\n");
}
void stop() {
    if (icons_on.exchange(false)) rsx_draw_engine_set_texture_override(nullptr, nullptr);
    active.store(nullptr, std::memory_order_release);
    active_shapes.store(nullptr, std::memory_order_release);
    if (shapes && (shapes->drawn() || shapes->failures())) {
        const auto cache = shapes->cache();
        std::fprintf(stderr, "[game-prompts] %llu movie button shapes drawn as keys, %llu left unchanged after errors; %llu copies, %u KB kept, at least %u KB of the movie cache free\n",
                     static_cast<unsigned long long>(shapes->drawn()), static_cast<unsigned long long>(shapes->failures()),
                     static_cast<unsigned long long>(cache.uploads), cache.used >> 10, cache.least_room >> 10);
    }
    if (prompts && (prompts->rewritten() || prompts->failures()))
        std::fprintf(stderr, "[game-prompts] %llu texts rewritten, %llu left unchanged after errors\n",
                     static_cast<unsigned long long>(prompts->rewritten()),
                     static_cast<unsigned long long>(prompts->failures()));
    prompts.reset();
}

const bool registered = [] {
    MagExtensionCallbacks callbacks{};
    callbacks.start = start;
    callbacks.frame_poll = frame_poll;
    callbacks.stop = stop;
    if (mag_extension_register(&callbacks) != 0) {
        std::fprintf(stderr, "[game-prompts] extension callbacks are full\n");
        std::abort();
    }
    return true;
}();
}  // namespace

bool mag_game_prompts_hook(MagControlsHook event, ppu_context* ctx) noexcept {
    if (event == MagControlsHook::MovieShape) {
        MagGamePromptShapes* handler = active_shapes.load(std::memory_order_acquire);
        return handler && ctx && handler->draw(uint32_t(ctx->gpr[3]), uint32_t(ctx->gpr[4]), {ctx, guest_call});
    }
    if (MagGamePrompts* handler = active.load(std::memory_order_acquire); handler && ctx)
        handler->dispatch(event, {ctx->gpr, ctx->fpr, ctx->lr, ctx->thread_id});
    return false;
}
