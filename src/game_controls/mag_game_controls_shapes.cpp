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
        constexpr MagPadButton directions[] = {MagPadButton::Up, MagPadButton::Down, MagPadButton::Left, MagPadButton::Right};
        for (size_t i = 0; i < 4; ++i)
            if ((labels[i] = mag_game_prompts_button_key(directions[i], sources)).empty()) return std::nullopt;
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
// Room the game's own drawing keeps in the frame's vertex pool.
constexpr uint32_t RoomReserve = 0x1000;

// Key art in the renderer's vertex format, and the twips one of its units is.
struct Picture {
    std::vector<uint8_t> bytes;  // vertices, then indices
    uint32_t vertices = 0, indices = 0;
    float unit = 0;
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
    std::map<std::pair<size_t, int>, Picture> pictures;  // by identity and edge width, for `labels`
    std::atomic<uint64_t> drawn{0}, failures{0};

    bool read(uint32_t address, void* out, size_t size) const { return memory.read && memory.read(memory.user, address, out, size); }
    bool word(uint32_t address, uint32_t& value) const {
        uint8_t bytes[4];
        if (!read(address, bytes, sizeof bytes)) return false;
        value = be32(bytes);
        return true;
    }
    bool fail(const char* what) {
        if (failures.fetch_add(1) == 0) std::fprintf(stderr, "[game-prompts] left a movie's button picture unchanged: %s\n", what);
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

    const Picture& picture(size_t index, const MagPromptShapeIdentity& shape, float width, float height, float fringe) {
        // Edge widths in quarter powers of two: a movie that animates a scale does not build art each frame.
        const int step = int(std::lround(std::log2(fringe) * 4));
        if (pictures.size() > 256) pictures.clear();
        auto [entry, made] = pictures.try_emplace({index, step});
        if (made) {
            const MagPromptArtBox box{width, height, std::exp2(float(step) / 4), shape.role == MagPromptShapeRole::Cover};
            const auto& text = *labels[index];
            const bool pad = shape.role == MagPromptShapeRole::Pad;
            entry->second = encode(pad ? mag_prompt_art_pad(text, box) : mag_prompt_art_key(text[0], box), std::max(width, height));
        }
        return entry->second;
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
        if (!word(config + ConfigRenderer, renderer) || !word(renderer, vtable) || !word(renderer + MovieRendererRoom, room))
            return fail("renderer unreadable");
        if (vtable != MovieRendererVtable) return fail("another renderer");
        struct Entry { uint32_t code = 0, toc = 0; } set_matrix, set_colour, set_vertices, set_indices, triangles, fill;
        for (const auto& [slot, entry] : {std::pair{RendererSetMatrix, &set_matrix}, {RendererSetColour, &set_colour},
                                          {RendererSetVertices, &set_vertices}, {RendererSetIndices, &set_indices},
                                          {RendererDrawTriangles, &triangles}, {RendererFillVertexColour, &fill}}) {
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
        const Picture& art = picture(index, *identity, width, height, 1 / scale);
        if (!art.vertices || 24 + art.bytes.size() > ScratchSize) return fail("picture too large");
        if (room < art.bytes.size() + 2 * 16 + RoomReserve) return fail("the frame's vertex pool is nearly full");
        // Lettering reads left to right and upright even where the movie mirrors the shape.
        const float ux = m[0] < 0 ? -art.unit : art.unit, uy = m[4] < 0 ? -art.unit : art.unit;
        const float ox = m[0] < 0 ? x0 + width : x0, oy = m[4] < 0 ? y0 + height : y0;
        const float place[6] = {m[0] * ux, m[1] * uy, m[0] * ox + m[1] * oy + m[2], m[3] * ux, m[4] * uy, m[3] * ox + m[4] * oy + m[5]};
        std::vector<uint8_t> bytes;
        bytes.reserve(24 + art.bytes.size());
        for (const float value : place) put32(bytes, std::bit_cast<uint32_t>(value));
        bytes.insert(bytes.end(), art.bytes.begin(), art.bytes.end());
        if (!memory.write || !memory.write(memory.user, scratch, bytes.data(), bytes.size())) return fail("scratch unwritable");

        const uint32_t vertices = scratch + 24, indices = vertices + art.vertices * VertexBytes;
        const auto call = [&](Entry entry, std::initializer_list<uint32_t> arguments) {
            guest.call(guest.user, entry.code, entry.toc, std::span(arguments.begin(), arguments.size()));
        };
        // From the first call on the shape is ours: the renderer's state has changed, and part of the key may
        // be drawn.
        try {
            call(set_matrix, {renderer, scratch});
            call(set_colour, {renderer, parameters + ShapeDrawColour});
            call(set_vertices, {renderer, vertices, art.vertices, VertexPositionColour, 0});
            call(set_indices, {renderer, indices, art.indices, Index16, 0});
            call(fill, {renderer, 0, 0, 0, 0});
            call(triangles, {renderer, 0, 0, art.vertices, 0, art.indices / 3});
            call(set_vertices, {renderer, 0, 0, 0, 0});
            call(set_indices, {renderer, 0, 0, 0, 0});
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
    state_->pictures.clear();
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
