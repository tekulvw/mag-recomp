#include "mag_game_controls_shapes.h"
#include "mag_game_controls_layout.h"
#include "player_prompt_art.h"
#include "player_sha256.h"
#include <algorithm>
#include <bit>
#include <cmath>
#include <cstdio>
#include <map>
#include <mutex>
#include <utility>

using namespace mag;

std::optional<MagPromptShapeLabels> mag_game_prompts_shape_labels(const MagPromptShapeIdentity& shape,
                                                                  const MagGamePromptSources& sources) {
    MagPromptShapeLabels labels;
    if (shape.role == MagPromptShapeRole::Pad) {
        // Up and down stay empty: the game's picture shows them unlit, and nothing there reads them.
        labels[2] = mag_game_prompts_button_key(MagPadButton::Left, sources);
        labels[3] = mag_game_prompts_button_key(MagPadButton::Right, sources);
        if (labels[2].empty() || labels[3].empty()) return std::nullopt;
        return labels;
    }
    if (shape.role == MagPromptShapeRole::Blank) {
        // The keys of the action, and of the action whose keys also press it while downed (2.3).
        const ActionId action = mag_game_controls_prompt_action(shape.action);
        if (!action || !sources.bindings || !sources.label) return std::nullopt;
        for (const ActionId id : {action, mag_game_controls_downed_alias(action)})
            for (const auto& bound : id ? sources.bindings(id, InputContext::OnFoot) : std::vector<ControlBinding>{})
                if (bound.control.source != InputSource::Controller && sources.label(bound.control) == shape.letter) return labels;
        return std::nullopt;
    }
    if (!shape.action.empty()) labels[0] = mag_game_prompts_label(shape.action, sources);
    else if (sources.keyboard_pad_live && sources.keyboard_pad_live()) labels[0] = mag_game_prompts_button_key(shape.button, sources);
    else labels[0] = mag_game_prompts_element_key(shape.button, sources);
    if (labels[0].empty()) return std::nullopt;
    return labels;
}

namespace {
uint32_t be32(const uint8_t* b) { return uint32_t(b[0]) << 24 | uint32_t(b[1]) << 16 | uint32_t(b[2]) << 8 | b[3]; }
float be_float(const uint8_t* b) { return std::bit_cast<float>(be32(b)); }
void put16(std::vector<uint8_t>& out, uint16_t v) { out.push_back(uint8_t(v >> 8)), out.push_back(uint8_t(v)); }
void put32(std::vector<uint8_t>& out, uint32_t v) { put16(out, uint16_t(v >> 16)), put16(out, uint16_t(v)); }

// The longest outline a table may name, with room for the counts around it.
constexpr size_t PathLimit = 512;
// The formats the movie renderer takes: 16-bit position with a colour, and 16-bit indices.
constexpr uint32_t VertexPositionColour = 3, VertexBytes = 8, Index16 = 1;
// What a key takes of the renderer's cache for kept vertices, which the game's own shapes share (12.7): all
// keys together at most KeptLimit, and none that would leave less than CacheReserve.
constexpr uint32_t KeptLimit = 0x20000, CacheReserve = 0x10000;
// A kept picture's words in the scratch: the renderer's handles for its vertices and its indices (the renderer
// they are kept by and their number in its list, two words each), and for each the pair that hands it to
// the renderer (the handle's address, and a flag the renderer clears).
constexpr uint32_t Slots = 64, SlotBytes = 32, SlotsAt = MagGamePromptShapes::ScratchSize - Slots * SlotBytes;
constexpr uint32_t KeptVertices = 1, KeptIndices = 2;
// A picture is redrawn for another size on screen once it was asked for this often; until then the nearest
// one kept is drawn, so a clip that zooms does not fill the cache with every size it passes.
constexpr unsigned Settled = 8;
// Draws after which a kept picture may give up its place for another.
constexpr uint64_t Idle = 512;
constexpr uint32_t kept_size(uint32_t bytes) { return (bytes + 15) & ~15u; }

// Key art in the renderer's vertex format, and the twips one of its units is.
struct Picture {
    std::vector<uint8_t> bytes;  // vertices, then indices
    uint32_t vertices = 0, indices = 0;
    float unit = 0;
    uint32_t vertex_bytes() const { return vertices * VertexBytes; }
    uint32_t index_bytes() const { return indices * 2; }
};
// What a picture shows: its lettering, whether it is a D-pad or covers what is behind it, and its size.
struct Subject {
    MagPromptShapeLabels labels;
    bool pad = false, cover = false;
    std::array<int, 2> size{};
    auto operator<=>(const Subject&) const = default;
};
struct Kept {
    Subject subject;
    int step = 0;  // of the edge width
    Picture picture;
    uint64_t used = 0;
};
Picture encode(const MagPromptMesh& mesh, float extent) {
    Picture picture;
    if (mesh.empty() || mesh.vertices.size() > 0xFFFF || extent <= 0) return picture;
    const float units = 28000 / extent;
    for (const auto& v : mesh.vertices) {
        for (const float value : {v.x, v.y})
            put16(picture.bytes, uint16_t(int16_t(std::lround(std::clamp(value * units, -32000.0f, 32000.0f)))));
        put32(picture.bytes, uint32_t(v.alpha) << 24 | uint32_t(v.shade) << 16 | uint32_t(v.shade) << 8 | v.shade);
    }
    for (const uint16_t i : mesh.indices) put16(picture.bytes, i);
    picture.vertices = uint32_t(mesh.vertices.size()), picture.indices = uint32_t(mesh.indices.size());
    picture.unit = 1 / units;
    return picture;
}
}  // namespace

struct MagGamePromptShapes::State {
    MagGameControlsMemory memory;
    uint32_t scratch;
    MagPromptShapeSources sources;
    std::vector<MagPromptShapeIdentity> identities;
    std::vector<MagPromptShapeRect> bounds;  // the distinct bounds of the identities
    std::mutex lock;                         // everything below, the scratch and the guest calls
    std::vector<std::optional<MagPromptShapeLabels>> labels;
    std::array<std::optional<Kept>, Slots> kept;
    std::map<std::pair<Subject, int>, unsigned> asked;  // sizes on screen not drawn yet
    uint64_t turn = 0;
    std::atomic<uint64_t> drawn{0}, failures{0}, uploads{0};
    std::atomic<uint32_t> cache_room{0}, least_cache_room{UINT32_MAX}, cache_used{0};

    bool read(uint32_t address, void* out, size_t size) const { return memory.read && memory.read(memory.user, address, out, size); }
    bool word(uint32_t address, uint32_t& value) const {
        uint8_t bytes[4];
        if (!read(address, bytes, sizeof bytes)) return false;
        value = be32(bytes);
        return true;
    }
    bool fail(const char* what) {
        // Lab branch only: every change of reason, not just the first.
        static std::atomic<const char*> told{nullptr};
        if (failures.fetch_add(1) == 0 || told.load() != what) std::fprintf(stderr, "[game-prompts] left a movie's button picture unchanged: %s\n", what);
        told.store(what);
        return false;
    }

    // The outline data (12.7): a header byte, the block's size, two optional style counts, the outline,
    // and two counts at the end. Only the outline is the shape's identity.
    const MagPromptShapeIdentity* recognise(const MagPromptShapeRect& rect, uint32_t path) const {
        std::array<uint8_t, PathLimit + 16> block{};
        if (!read(path, block.data(), 5)) return nullptr;
        const unsigned header = block[0], size_bytes = ((header >> 3) & 3) + 1, count_bytes = ((header >> 5) & 3) + 1;
        size_t size = 0;
        for (unsigned i = 0; i < size_bytes; ++i) size |= size_t(block[1 + i]) << (8 * i);
        const size_t begin = 1 + size_bytes + (header & 1 ? 2 : 0) + (header & 2 ? 2 : 0);
        if (size > block.size() || size < begin + 2 * count_bytes) return nullptr;
        const size_t outline = size - begin - 2 * count_bytes;
        if (std::none_of(identities.begin(), identities.end(), [&](const auto& i) { return i.size == outline && i.bounds == rect; })) return nullptr;
        if (!read(path, block.data(), size)) return nullptr;
        const std::string digest = sha256_hex(block.data() + begin, outline);
        for (const auto& identity : identities)
            if (identity.size == outline && identity.bounds == rect && identity.sha256 == digest) return &identity;
        return nullptr;
    }

    // ---- Pictures the renderer keeps ----
    struct Entry { uint32_t code = 0, toc = 0; };
    static void call(const MagPromptGuestCall& guest, Entry entry, std::initializer_list<uint32_t> arguments) {
        guest.call(guest.user, entry.code, entry.toc, std::span(arguments.begin(), arguments.size()));
    }
    uint32_t handle(size_t slot, uint32_t kind) const { return scratch + SlotsAt + uint32_t(slot) * SlotBytes + (kind == KeptIndices ? 8 : 0); }
    static uint32_t pair_of(uint32_t handle) { return handle + 16; }
    // Whether this renderer keeps the handle's data now. The renderer's own list must say so as well: one that
    // was made anew at the same address doesn't know the handles of the one before.
    bool keeps(uint32_t renderer, uint32_t handle) const {
        uint32_t owner = 0, number = 0, begin = 0, end = 0, listed = 0;
        return word(handle, owner) && owner == renderer && word(handle + 4, number) &&
               word(renderer + mag_guest::MovieRendererKept, begin) && word(renderer + mag_guest::MovieRendererKept + 4, end) &&
               end >= begin && number < (end - begin) / 8 && word(begin + 8 * number, listed) && listed == handle;
    }
    bool clear_slot(size_t slot) const {
        std::vector<uint8_t> words;
        for (const uint32_t value : {0u, 0u, 0u, 0u, handle(slot, KeptVertices), 0u, handle(slot, KeptIndices), 0u}) put32(words, value);
        return memory.write && memory.write(memory.user, handle(slot, KeptVertices), words.data(), words.size());
    }
    uint32_t kept_bytes(uint32_t renderer, size_t slot) const {
        const Picture& p = kept[slot]->picture;
        return (keeps(renderer, handle(slot, KeptVertices)) ? kept_size(p.vertex_bytes()) : 0) +
               (keeps(renderer, handle(slot, KeptIndices)) ? kept_size(p.index_bytes()) : 0);
    }
    // Gives a picture's place up. The renderer empties its cache at its next frame, and what is still drawn
    // is copied again; what was drawn already this frame stays valid.
    bool give_up(size_t slot, uint32_t renderer, Entry release, const MagPromptGuestCall& guest) {
        for (const uint32_t kind : {KeptVertices, KeptIndices})
            if (keeps(renderer, handle(slot, kind))) call(guest, release, {renderer, handle(slot, kind), kind});
        kept[slot].reset();
        return clear_slot(slot);
    }
    // The place of the picture idle the longest, if any has been idle.
    std::optional<size_t> idle() const {
        std::optional<size_t> oldest;
        for (size_t i = 0; i < Slots; ++i)
            if (kept[i] && kept[i]->used + Idle < turn && (!oldest || kept[i]->used < kept[*oldest]->used)) oldest = i;
        return oldest;
    }
    std::optional<size_t> picture(const Subject& subject, float width, float height, float fringe, uint32_t renderer, Entry release,
                                  const MagPromptGuestCall& guest) {
        // Edge widths in quarter powers of two, and none so wide that a small key is all edge.
        const int step = int(std::lround(std::log2(std::min(fringe, std::min(width, height) / 12)) * 4));
        std::optional<size_t> nearest;
        for (size_t i = 0; i < Slots; ++i)
            if (kept[i] && kept[i]->subject == subject && (!nearest || std::abs(kept[i]->step - step) < std::abs(kept[*nearest]->step - step))) nearest = i;
        if (nearest && kept[*nearest]->step != step) {
            if (asked.size() > 256) asked.clear();
            if (++asked[{subject, step}] >= Settled) nearest.reset();
        }
        if (!nearest) {
            const auto free = std::find(kept.begin(), kept.end(), std::nullopt);
            nearest = free != kept.end() ? std::optional(size_t(free - kept.begin())) : idle();
            if (!nearest || !(kept[*nearest] ? give_up(*nearest, renderer, release, guest) : clear_slot(*nearest))) return std::nullopt;
            asked.erase({subject, step});
            const MagPromptArtBox box{width, height, std::exp2(float(step) / 4), subject.cover};
            kept[*nearest] = Kept{subject, step, encode(subject.pad ? mag_prompt_art_pad(subject.labels, box) : mag_prompt_art_key(subject.labels[0], box),
                                                        std::max(width, height))};
        }
        kept[*nearest]->used = turn;
        return nearest;
    }

    bool draw(uint32_t shape, uint32_t parameters, const MagPromptGuestCall& guest) {
        using namespace mag_guest;
        uint8_t head[16];
        // Nearly every shape is refused here: nothing else is as large as a button's picture.
        if (!read(shape + ShapeBounds, head, sizeof head)) return false;
        MagPromptShapeRect rect;
        for (size_t i = 0; i < 4; ++i) {
            const float value = be_float(head + 4 * i);
            if (!(value > -30000 && value < 30000)) return false;
            rect[i] = int16_t(value);
        }
        if (std::find(bounds.begin(), bounds.end(), rect) == bounds.end()) return false;
        uint32_t path = 0;
        if (!word(shape + ShapePath, path)) return false;
        const auto* identity = recognise(rect, path);
        if (!identity) return false;

        const auto index = size_t(identity - identities.data());
        std::lock_guard guard(lock);
        if (index >= labels.size() || !labels[index]) return false;
        uint8_t raw[ShapeDrawColour + 32];
        uint32_t mask = 0, config = 0, renderer = 0, vtable = 0, pixel_scale = 0, room = 0;
        if (!read(parameters, raw, sizeof raw)) return fail("draw parameters unreadable");
        const uint32_t context = be32(raw + ShapeDrawContext);
        if (!word(context + DisplayMask, mask) || !word(context + DisplayPixelScale, pixel_scale) || !word(context + DisplayConfig, config))
            return fail("display context unreadable");
        if (mask) return false;  // the shape cuts other pictures out: that is no button
        if (identity->role == MagPromptShapeRole::Beside) return true;
        if (!word(config + ConfigRenderer, renderer) || !word(renderer, vtable) || !word(renderer + MovieRendererCacheRoom, room))
            return fail("renderer unreadable");
        if (vtable != MovieRendererVtable) return fail("another renderer");
        Entry set_matrix, set_colour, set_vertices, set_indices, triangles, fill, release;
        for (const auto& [slot, entry] : {std::pair{RendererSetMatrix, &set_matrix}, {RendererSetColour, &set_colour},
                                          {RendererSetVertices, &set_vertices}, {RendererSetIndices, &set_indices},
                                          {RendererDrawTriangles, &triangles}, {RendererFillVertexColour, &fill}, {RendererRelease, &release}}) {
            uint32_t descriptor = 0;
            if (!word(vtable + slot, descriptor) || !word(descriptor, entry->code) || !word(descriptor + 4, entry->toc) || !entry->code)
                return fail("renderer functions unreadable");
        }

        std::array<float, 6> m;
        for (size_t i = 0; i < 6; ++i) m[i] = be_float(raw + ShapeDrawMatrix + 4 * i);
        const float scale = std::sqrt(std::fabs(m[0] * m[4] - m[1] * m[3])) * std::bit_cast<float>(pixel_scale);
        if (!(scale > 1e-4f && scale < 1e4f)) return false;  // flat or not a number: the game draws nothing either
        MagPromptShapeRect area = identity->area == MagPromptShapeRect{} ? rect : identity->area;
        float x0 = area[0], y0 = area[1], width = float(area[2] - area[0]), height = float(area[3] - area[1]);
        if (identity->role == MagPromptShapeRole::Cover) {
            const float more = 0.03f * std::min(width, height);
            x0 -= more, y0 -= more, width += 2 * more, height += 2 * more;
        }
        ++turn;
        const bool pad = identity->role == MagPromptShapeRole::Pad;
        MagPromptShapeLabels text = *labels[index];
        if (!pad) std::fill(text.begin() + 1, text.end(), std::string());
        const Subject subject{std::move(text), pad, identity->role == MagPromptShapeRole::Cover, {area[2] - area[0], area[3] - area[1]}};
        const auto slot = picture(subject, width, height, 1 / scale, renderer, release, guest);
        if (!slot) return fail("no place for another key");
        const Picture& art = kept[*slot]->picture;
        const uint32_t vertices = scratch + 24, indices = vertices + art.vertex_bytes();
        const uint32_t vertex_handle = handle(*slot, KeptVertices), index_handle = handle(*slot, KeptIndices);
        if (!art.vertices || 24 + art.bytes.size() > SlotsAt) return fail("picture too large");
        // Make sure of the room before anything is copied: the cache is the game's too.
        const uint32_t missing = (keeps(renderer, vertex_handle) ? 0 : kept_size(art.vertex_bytes())) +
                                 (keeps(renderer, index_handle) ? 0 : kept_size(art.index_bytes()));
        cache_room.store(room, std::memory_order_relaxed);
        if (room < least_cache_room.load(std::memory_order_relaxed)) least_cache_room.store(room, std::memory_order_relaxed);
        if (missing) {
            if (room < missing + CacheReserve) return fail("the movie renderer's cache is nearly full");
            uint32_t used = missing;
            for (size_t i = 0; i < Slots; ++i) if (kept[i]) used += kept_bytes(renderer, i);
            while (used > KeptLimit) {
                const auto old = idle();
                if (!old) return fail("too many keys at once");
                used -= kept_bytes(renderer, *old);
                if (!give_up(*old, renderer, release, guest)) return fail("scratch unwritable");
            }
            cache_used.store(used, std::memory_order_relaxed);
            // The renderer believes a handle that names it. One it doesn't keep starts empty.
            constexpr uint8_t none[8]{};
            for (const uint32_t handle : {vertex_handle, index_handle})
                if (!keeps(renderer, handle) && !(memory.write && memory.write(memory.user, handle, none, sizeof none))) return fail("scratch unwritable");
        }
        // Lettering reads left to right and upright even where the movie mirrors the shape.
        const float ux = m[0] < 0 ? -art.unit : art.unit, uy = m[4] < 0 ? -art.unit : art.unit;
        const float ox = m[0] < 0 ? x0 + width : x0, oy = m[4] < 0 ? y0 + height : y0;
        const float place[6] = {m[0] * ux, m[1] * uy, m[0] * ox + m[1] * oy + m[2], m[3] * ux, m[4] * uy, m[3] * ox + m[4] * oy + m[5]};
        std::vector<uint8_t> bytes;
        bytes.reserve(24 + (missing ? art.bytes.size() : 0));
        for (const float value : place) put32(bytes, std::bit_cast<uint32_t>(value));
        if (missing) bytes.insert(bytes.end(), art.bytes.begin(), art.bytes.end());
        if (!memory.write || !memory.write(memory.user, scratch, bytes.data(), bytes.size())) return fail("scratch unwritable");

        // From the first call on the shape is ours: the renderer's state has changed, and part of the key may
        // be drawn. Only a renderer that didn't take the vertices has done nothing yet.
        try {
            call(guest, set_vertices, {renderer, vertices, art.vertices, VertexPositionColour, pair_of(vertex_handle)});
            call(guest, set_indices, {renderer, indices, art.indices, Index16, pair_of(index_handle)});
            const bool taken = keeps(renderer, vertex_handle) && keeps(renderer, index_handle);
            if (taken) {
                if (missing) uploads.fetch_add(1, std::memory_order_relaxed);
                call(guest, set_matrix, {renderer, scratch});
                call(guest, set_colour, {renderer, parameters + ShapeDrawColour});
                call(guest, fill, {renderer, 0, 0, 0, 0});
                call(guest, triangles, {renderer, 0, 0, art.vertices, 0, art.indices / 3});
            }
            call(guest, set_vertices, {renderer, 0, 0, 0, 0});
            call(guest, set_indices, {renderer, 0, 0, 0, 0});
            if (!taken) return fail("the renderer kept no copy");
        } catch (...) {
            if (failures.fetch_add(1) == 0) std::fprintf(stderr, "[game-prompts] a button's key was cut short: the renderer failed\n");
            return true;
        }
        drawn.fetch_add(1, std::memory_order_relaxed);
        return true;
    }
};

MagGamePromptShapes::MagGamePromptShapes(MagGameControlsMemory memory, uint32_t scratch, MagPromptShapeSources sources,
                                         std::vector<MagPromptShapeIdentity> identities)
    : state_(std::make_unique<State>()) {
    state_->memory = memory;
    state_->scratch = scratch;
    state_->sources = std::move(sources);
    state_->identities = std::move(identities);
    for (const auto& identity : state_->identities)
        if (std::find(state_->bounds.begin(), state_->bounds.end(), identity.bounds) == state_->bounds.end())
            state_->bounds.push_back(identity.bounds);
}
MagGamePromptShapes::~MagGamePromptShapes() = default;

bool MagGamePromptShapes::refresh() {
    const bool keys = state_->sources.keyboard && state_->sources.keyboard();
    std::vector<std::optional<MagPromptShapeLabels>> labels(state_->identities.size());
    if (keys && state_->sources.labels) {
        // Many identities are the same button: ask once for each run of them.
        for (size_t i = 0; i < labels.size(); ++i) {
            const auto &now = state_->identities[i], *before = i ? &state_->identities[i - 1] : nullptr;
            const bool same = before && now.button == before->button && now.role == before->role && now.action == before->action && now.letter == before->letter;
            labels[i] = same ? labels[i - 1] : state_->sources.labels(now);
        }
    }
    // Never wait: a drawing thread may itself be waiting for this one to take commands. The next frame asks again.
    std::unique_lock guard(state_->lock, std::try_to_lock);
    if (!guard) return false;
    const bool any = std::any_of(labels.begin(), labels.end(), [](const auto& l) { return l.has_value(); });
    if (any == keys_.load(std::memory_order_relaxed) && labels == state_->labels) return false;
    state_->labels = std::move(labels);
    keys_.store(any, std::memory_order_release);
    return true;
}

bool MagGamePromptShapes::draw(uint32_t shape, uint32_t parameters, const MagPromptGuestCall& guest) noexcept {
    if (!showing_keys() || !guest.call) return false;
    try {
        return state_->draw(shape, parameters, guest);
    } catch (...) {
        return state_->fail("internal error");
    }
}
uint64_t MagGamePromptShapes::drawn() const noexcept { return state_->drawn.load(); }
uint64_t MagGamePromptShapes::failures() const noexcept { return state_->failures.load(); }
MagPromptShapeCache MagGamePromptShapes::cache() const noexcept {
    return {state_->uploads.load(), state_->cache_used.load(), state_->cache_room.load(), state_->least_cache_room.load()};
}
