// Movie button shapes drawn as keys (docs/native-controls.md, section 12.7); synthetic guest data only.
#include "mag_game_controls_layout.h"
#include "mag_game_controls_shapes.h"
#include "player_prompt_art_raster.h"
#include "player_prompt_lettering.h"
#include "player_prompt_labels.h"
#include "player_sha256.h"
#include <bit>
#include <chrono>
#include <clocale>
#include <cmath>
#include <cstring>
#include <iostream>
#include <map>
#include <set>
#include <stdexcept>
#include <thread>
using namespace mag;
static void require(bool ok, const char* why) { if (!ok) throw std::runtime_error(why); }
static bool near(float a, float b, float e) { return std::fabs(a - b) <= e; }

namespace {
// ---- A synthetic guest: shapes, one draw call's parameters, a renderer that records what it is told ----
constexpr uint32_t Base = 0x10000000, Parameters = Base + 0x1000, Context = Base + 0x2000, Config = Base + 0x3000,
                   Renderer = Base + 0x4000, Descriptors = Base + 0x5000, Scratch = Base + 0x10000, Shapes = Base + 0x20000;
struct Call { uint32_t slot; std::vector<uint32_t> arguments; };
struct Guest {
    std::vector<uint8_t> bytes = std::vector<uint8_t>(0x80000);
    std::vector<uint8_t> image = std::vector<uint8_t>(0x80);  // the renderer's vtable
    std::vector<Call> calls;
    std::vector<float> matrix, vertices;  // vertices: x, y each, in movie pixels
    std::vector<uint32_t> colours;
    std::vector<uint16_t> indices;
    uint32_t next = Shapes;
    bool writable = true;

    uint8_t* at(uint32_t a, size_t n) {
        const uint32_t vtable = mag_guest::MovieRendererVtable;
        if (a >= vtable && a - vtable + n <= image.size()) return image.data() + (a - vtable);
        return a >= Base && a - Base + n <= bytes.size() ? bytes.data() + (a - Base) : nullptr;
    }
    void put(uint32_t a, uint32_t v) { for (int i = 0; i < 4; ++i) at(a, 4)[i] = uint8_t(v >> (24 - 8 * i)); }
    void put(uint32_t a, float v) { put(a, std::bit_cast<uint32_t>(v)); }
    uint32_t get(uint32_t a) { const uint8_t* p = at(a, 4); return uint32_t(p[0]) << 24 | uint32_t(p[1]) << 16 | uint32_t(p[2]) << 8 | p[3]; }
    static bool read(void* user, uint32_t a, void* out, size_t n) {
        const uint8_t* p = static_cast<Guest*>(user)->at(a, n);
        if (p) std::memcpy(out, p, n);
        return p != nullptr;
    }
    static bool write(void* user, uint32_t a, const void* in, size_t n) {
        auto* guest = static_cast<Guest*>(user);
        uint8_t* p = guest->writable ? guest->at(a, n) : nullptr;
        if (p) std::memcpy(p, in, n);
        return p != nullptr;
    }
    MagGameControlsMemory memory() { return {this, read, write}; }

    Guest() {
        using namespace mag_guest;
        for (uint32_t slot = 0; slot < 0x80; slot += 4) {
            put(MovieRendererVtable + slot, Descriptors + 2 * slot);
            put(Descriptors + 2 * slot, 0x400000u + slot);  // the code names its slot
            put(Descriptors + 2 * slot + 4, 0x500000u);
        }
        put(Parameters + ShapeDrawContext, Context);
        place({0.05f, 0, 100, 0, 0.05f, 200});
        put(Context + DisplayConfig, Config);
        put(Context + DisplayPixelScale, 4.0f / 3);
        put(Config + ConfigRenderer, Renderer);
        put(Renderer, MovieRendererVtable);
        put(Renderer + MovieRendererRoom, 0x40000u);
    }
    void place(std::array<float, 6> m) { for (uint32_t i = 0; i < 6; ++i) put(Parameters + mag_guest::ShapeDrawMatrix + 4 * i, m[i]); }
    // A shape whose outline is `outline`, kept as the movie system keeps one.
    uint32_t shape(MagPromptShapeRect bounds, const std::vector<uint8_t>& outline, unsigned header = 0x03) {
        const uint32_t record = next, path = next + 0x40;
        for (uint32_t i = 0; i < 4; ++i) put(record + mag_guest::ShapeBounds + 4 * i, float(bounds[i]));
        put(record + mag_guest::ShapePath, path);
        const unsigned size_bytes = ((header >> 3) & 3) + 1, count_bytes = ((header >> 5) & 3) + 1;
        const size_t total = 1 + size_bytes + (header & 1 ? 2 : 0) + (header & 2 ? 2 : 0) + outline.size() + 2 * count_bytes;
        std::vector<uint8_t> block{uint8_t(header)};
        for (unsigned i = 0; i < size_bytes; ++i) block.push_back(uint8_t(total >> (8 * i)));
        for (const unsigned bit : {1u, 2u}) if (header & bit) block.insert(block.end(), {7, 0});  // counts are not identity
        block.insert(block.end(), outline.begin(), outline.end());
        block.resize(total, 9);
        std::memcpy(at(path, block.size()), block.data(), block.size());
        next += 0x40 + uint32_t(block.size() + 15) / 16 * 16;
        return record;
    }
    static void call(void* user, uint32_t code, uint32_t toc, std::span<const uint32_t> a) {
        using namespace mag_guest;
        auto& g = *static_cast<Guest*>(user);
        require(toc == 0x500000u && !a.empty() && a[0] == Renderer, "calls the renderer with its table of contents");
        const uint32_t slot = code - 0x400000u;
        g.calls.push_back({slot, {a.begin(), a.end()}});
        if (slot == RendererSetMatrix) {
            g.matrix.clear();
            for (uint32_t i = 0; i < 6; ++i) g.matrix.push_back(std::bit_cast<float>(g.get(a[1] + 4 * i)));
        } else if (slot == RendererSetVertices && a[1]) {
            require(a[3] == 3 && a[4] == 0, "coloured 16-bit positions, not kept");
            g.vertices.clear(), g.colours.clear();
            for (uint32_t i = 0; i < a[2]; ++i) {
                const uint32_t xy = g.get(a[1] + 8 * i);
                const float x = int16_t(xy >> 16), y = int16_t(xy & 0xFFFF);
                g.vertices.push_back(g.matrix[0] * x + g.matrix[1] * y + g.matrix[2]);
                g.vertices.push_back(g.matrix[3] * x + g.matrix[4] * y + g.matrix[5]);
                g.colours.push_back(g.get(a[1] + 8 * i + 4));
            }
        } else if (slot == RendererSetIndices && a[1]) {
            require(a[3] == 1 && a[4] == 0, "16-bit indices, not kept");
            g.indices.clear();
            for (uint32_t i = 0; i < a[2]; ++i) { const uint8_t* p = g.at(a[1] + 2 * i, 2); g.indices.push_back(uint16_t(p[0] << 8 | p[1])); }
        }
    }
    MagPromptGuestCall caller() { return {this, call}; }
    // The drawn picture's extent: left, top, right, bottom.
    std::array<float, 4> extent() const {
        std::array<float, 4> e{1e9f, 1e9f, -1e9f, -1e9f};
        for (size_t i = 0; i + 1 < vertices.size(); i += 2) {
            e[0] = std::min(e[0], vertices[i]), e[2] = std::max(e[2], vertices[i]);
            e[1] = std::min(e[1], vertices[i + 1]), e[3] = std::max(e[3], vertices[i + 1]);
        }
        return e;
    }
};
bool extends(const Guest& g, std::array<float, 4> want, float within) {
    const auto e = g.extent();
    for (size_t i = 0; i < 4; ++i) if (!near(e[i], want[i], within)) return false;
    return true;
}

std::vector<uint8_t> outline(unsigned seed, size_t size) {
    std::vector<uint8_t> out(size);
    for (size_t i = 0; i < size; ++i) out[i] = uint8_t(seed * 31 + i * 7);
    return out;
}
using Role = MagPromptShapeRole;
MagPromptShapeIdentity identity(MagPromptShapeRect bounds, const std::vector<uint8_t>& data, MagPadButton button,
                                Role role = Role::Key, MagPromptShapeRect area = {}, std::string action = {}, std::string letter = {}) {
    return {bounds, uint16_t(data.size()), sha256_hex(data.data(), data.size()), button, role, area, std::move(action), std::move(letter)};
}
constexpr MagPromptShapeRect Tab{-10, -10, 413, 331};

ActionId action(const char* name) { return mag_game_controls_prompt_action(name); }
// The game's first controller layout.
inline std::optional<mag::ActionId> first_layout(MagPadButton button) {
    const auto act = [](const char* name) { return mag_game_controls_prompt_action(name); };
    switch (button) {
    case MagPadButton::R1: return act("Fire"); case MagPadButton::L1: return act("AimHold");
    case MagPadButton::R2: return act("SwapNextPri"); case MagPadButton::L2: return act("SwapNextSec");
    case MagPadButton::L3: return act("Sprint"); case MagPadButton::R3: return 0xDB59E9A9u;  // melee
    case MagPadButton::Cross: return act("Jump"); case MagPadButton::Circle: return act("Action");
    case MagPadButton::Square: return act("Reload"); case MagPadButton::Triangle: return act("ChangeStance");
    case MagPadButton::Start: return 0x163AAB24u; case MagPadButton::Select: return act("CommandScreen");
    case MagPadButton::Up: return 0xA5BC1361u; case MagPadButton::Down: return 0x8C2ADBA2u;
    case MagPadButton::Left: return 0xEAB2ACF1u; case MagPadButton::Right: return 0x3D898BBFu;
    }
    return std::nullopt;
}

// ---- A player whose device, context and bindings a test changes ----
struct Player {
    bool keyboard = true, menu = true, in_match = false;  // in a match the adapter answers the system buttons
    ControlsProfile profile = mag_game_controls_default_profile();
    MagGamePromptSources sources() {
        MagGamePromptSources s;
        s.last_device = [this] { return keyboard ? InputDevice::KeyboardMouse : InputDevice::Controller; };
        s.policy = [] { return InputPolicy{}; };
        s.keyboard_pad_live = [this] { return menu; };
        s.system_button_bound = [this](unsigned) { return in_match; };
        s.bindings = [this](ActionId id, InputContext context) {
            std::vector<ControlBinding> out;
            for (const auto& b : profile.bindings) if (b.action == id && (b.contexts & uint32_t(context))) out.push_back(b);
            return out;
        };
        s.label = [](PhysicalControl c) { return mag_prompt_fallback_label(c); };
        s.layout = first_layout;
        return s;
    }
    MagPromptShapeSources shapes() {
        return {[this] { return mag_game_prompts_keyboard(sources()); },
                [this](const MagPromptShapeIdentity& i) { return mag_game_prompts_shape_labels(i, sources()); }};
    }
    void unbind(const char* name) {
        std::erase_if(profile.bindings, [&](const auto& b) { return b.action == action(name) && b.control.source != InputSource::Controller; });
    }
    void rebind(const char* name, PhysicalControl to) { unbind(name), profile.bindings.push_back({to, action(name)}); }
};

void table() {
    std::set<std::string> seen;
    std::set<MagPadButton> buttons;
    for (const auto& i : mag_game_prompts_shape_identities()) {
        require(i.sha256.size() == 64 && i.sha256.find_first_not_of("0123456789abcdef") == std::string::npos, "a SHA-256");
        require(seen.insert(i.sha256).second, "each outline is listed once");
        require(i.size > 0 && i.size <= 256 && i.bounds[0] < i.bounds[2] && i.bounds[1] < i.bounds[3], "bounds and size");
        require(i.action.empty() || action(i.action.c_str()), "names a known action");
        require((i.role == Role::Cover) == (i.area != MagPromptShapeRect{}), "lettering names the box it covers");
        require((i.role == Role::Blank) == !i.letter.empty(), "an empty button names the movie's letter");
        // The spawn bar's left and right: the movie prints its own "L" and "R" over them (12.7).
        require(i.bounds != MagPromptShapeRect{1328, 260, 2532, 663}, "no key under letters the movie writes itself");
        buttons.insert(i.button);
    }
    for (const auto b : {MagPadButton::L1, MagPadButton::R1, MagPadButton::L2, MagPadButton::R2, MagPadButton::R3,
                         MagPadButton::Start, MagPadButton::Square, MagPadButton::Triangle, MagPadButton::Up})
        require(buttons.contains(b), "covers the button");
}

void recognise() {
    Guest guest;
    Player player;
    const auto data = outline(1, 61);
    MagGamePromptShapes shapes(guest.memory(), Scratch, player.shapes(), {identity(Tab, data, MagPadButton::L1)});
    shapes.refresh();
    require(shapes.showing_keys(), "keys for keyboard and mouse");
    // The same outline however the loader stored its size and counts.
    for (const unsigned header : {0x00u, 0x03u, 0x0Bu, 0x2Bu, 0x13u})
        require(shapes.draw(guest.shape(Tab, data, header), Parameters, guest.caller()), "recognised");
    const auto count = guest.calls.size();
    require(!shapes.draw(guest.shape(Tab, outline(2, 61)), Parameters, guest.caller()), "another outline of the same size and bounds");
    require(!shapes.draw(guest.shape(Tab, outline(1, 62)), Parameters, guest.caller()), "another size");
    require(!shapes.draw(guest.shape({-10, -10, 414, 331}, data), Parameters, guest.caller()), "other bounds");
    require(!shapes.draw(guest.shape(Tab, outline(1, 900), 0x08), Parameters, guest.caller()), "a large shape with a button's bounds");
    require(!shapes.draw(0x20, Parameters, guest.caller()) && !shapes.draw(Base + 0x7FFF8, Parameters, guest.caller()), "no shape there");
    const uint32_t lost = guest.shape(Tab, data);
    guest.put(lost + mag_guest::ShapePath, 0u);
    require(!shapes.draw(lost, Parameters, guest.caller()), "no outline data");
    require(guest.calls.size() == count && shapes.failures() == 0 && shapes.drawn() == 5, "foreign shapes stay the game's, untouched");
}

void drawing() {
    using namespace mag_guest;
    Guest guest;
    Player player;
    const auto whole = outline(1, 61), letters = outline(3, 132);
    constexpr MagPromptShapeRect Letters{76, 79, 317, 223};
    MagGamePromptShapes shapes(guest.memory(), Scratch, player.shapes(),
        {identity(Tab, whole, MagPadButton::L1), identity(Letters, letters, MagPadButton::R2, Role::Cover, {-10, -10, 406, 416})});
    shapes.refresh();
    const uint32_t tab = guest.shape(Tab, whole), lettering = guest.shape(Letters, letters);
    require(shapes.draw(tab, Parameters, guest.caller()), "draws");
    const std::vector<uint32_t> order = {RendererSetMatrix, RendererSetColour, RendererSetVertices, RendererSetIndices,
                                         RendererFillVertexColour, RendererDrawTriangles, RendererSetVertices, RendererSetIndices};
    require(guest.calls.size() == order.size(), "one draw, then the buffers are let go");
    for (size_t i = 0; i < order.size(); ++i) require(guest.calls[i].slot == order[i], "call order");
    require(guest.calls[1].arguments[1] == Parameters + ShapeDrawColour, "the movie's own colour transform: tint and fade are kept");
    require(guest.calls[5].arguments == std::vector<uint32_t>({Renderer, 0, 0, uint32_t(guest.colours.size()), 0, uint32_t(guest.indices.size() / 3)}), "all triangles");
    for (const uint16_t i : guest.indices) require(i < guest.colours.size(), "indices in range");
    require(guest.calls[6].arguments[1] == 0 && guest.calls[7].arguments[1] == 0, "buffers released");
    // 423 x 341 twips at 0.05 from (100, 200): the shape's own place and size, within its faded edge.
    require(extends(guest, {99.5f, 199.5f, 120.65f, 216.55f}, 0.5f), "in the shape's place");
    bool clear = false, solid = false;
    for (const uint32_t c : guest.colours) {
        clear |= c >> 24 == 0, solid |= c >> 24 == 255;
        require(((c >> 16) & 255) == (c & 255) && ((c >> 8) & 255) == (c & 255), "greys only");
    }
    require(clear && solid, "edges fade out");
    // A turned and stretched clip turns and stretches the key with it.
    guest.place({0, -0.1f, 640, 0.05f, 0, 360});
    require(shapes.draw(tab, Parameters, guest.caller()) && extends(guest, {640 - 33.1f, 359.5f, 641, 380.65f}, 0.7f), "follows the matrix");
    // A mirrored clip keeps its place, and the key still reads left to right.
    guest.place({-0.05f, 0, 100, 0, 0.05f, 200});
    require(shapes.draw(tab, Parameters, guest.caller()) && extends(guest, {79.35f, 199.5f, 100.5f, 216.55f}, 0.5f), "mirrored place");
    require(guest.matrix[0] > 0 && guest.matrix[4] > 0, "upright label");
    guest.place({0.05f, 0, 100, 0, 0.05f, 200});
    // Lettering: one key over the box behind it.
    require(shapes.draw(lettering, Parameters, guest.caller()), "lettering");
    const auto e = guest.extent();
    require(e[0] < 99.5f && e[1] < 199.5f && e[2] > 120.3f && e[3] > 220.8f && extends(guest, {99.5f, 199.5f, 120.3f, 220.8f}, 1.5f), "covers the box, and little more");
    // The game draws its own when the shape is a mask or has no size on screen.
    const auto before = guest.calls.size();
    guest.put(Context + DisplayMask, 1u);
    require(!shapes.draw(tab, Parameters, guest.caller()), "a mask");
    guest.put(Context + DisplayMask, 0u);
    guest.place({0, 0, 1, 0, 0, 1});
    require(!shapes.draw(tab, Parameters, guest.caller()), "a clip scaled to nothing");
    require(guest.calls.size() == before && shapes.failures() == 0, "no call, no error");
}

void failures() {
    using namespace mag_guest;
    const auto data = outline(1, 61);
    const auto refused = [&](const char* why, auto&& change) {
        Guest guest;
        Player player;
        MagGamePromptShapes shapes(guest.memory(), Scratch, player.shapes(), {identity(Tab, data, MagPadButton::L1)});
        shapes.refresh();
        const uint32_t tab = guest.shape(Tab, data);
        uint32_t parameters = Parameters;
        change(guest, parameters);
        require(!shapes.draw(tab, parameters, guest.caller()) && guest.calls.empty() && shapes.failures() == 1 && shapes.drawn() == 0, why);
    };
    refused("parameters", [](Guest&, uint32_t& p) { p = 0x40; });
    refused("context", [](Guest& g, uint32_t&) { g.put(Parameters + ShapeDrawContext, 0u); });
    refused("renderer", [](Guest& g, uint32_t&) { g.put(Config + ConfigRenderer, 0u); });
    refused("another renderer", [](Guest& g, uint32_t&) { g.put(Renderer, Descriptors); });
    refused("a function", [](Guest& g, uint32_t&) { g.put(MovieRendererVtable + RendererDrawTriangles, 0u); });
    refused("a nearly full vertex pool", [](Guest& g, uint32_t&) { g.put(Renderer + MovieRendererRoom, 0x1200u); });
    refused("scratch", [](Guest& g, uint32_t&) { g.writable = false; });
    // Once the renderer has been called the game must not draw too, whichever call fails.
    for (int bad = 0; bad < 8; ++bad) {
        Guest guest;
        Player player;
        MagGamePromptShapes shapes(guest.memory(), Scratch, player.shapes(), {identity(Tab, data, MagPadButton::L1)});
        shapes.refresh();
        int left = bad;
        require(shapes.draw(guest.shape(Tab, data), Parameters, {&left, [](void* user, uint32_t, uint32_t, std::span<const uint32_t>) {
            if ((*static_cast<int*>(user))-- == 0) throw std::runtime_error("the renderer failed");
        }}), "a key cut short is still ours");
        require(shapes.failures() == 1 && shapes.drawn() == 0, "and counted as a failure");
    }
}

void labels() {
    Player player;
    const auto data = outline(1, 8);
    const auto label = [&](const MagPromptShapeIdentity& i) {
        const auto l = mag_game_prompts_shape_labels(i, player.sources());
        return l ? (*l)[0] : std::string("-");
    };
    const auto button = [&](MagPadButton b) { return label(identity(Tab, data, b)); };
    require(button(MagPadButton::L1) == "Q" && button(MagPadButton::R1) == "E" && button(MagPadButton::L2) == "R" &&
            button(MagPadButton::R2) == "T" && button(MagPadButton::R3) == "G" && button(MagPadButton::Start) == "ENTER" &&
            button(MagPadButton::Square) == "Z" && button(MagPadButton::Triangle) == "V", "a menu's keys are the keyboard pad's");
    const auto gun = identity(Tab, data, MagPadButton::R1, Role::Key, {}, "Fire"), second = identity(Tab, data, MagPadButton::R2, Role::Key, {}, "AimHold");
    const auto pad = identity(Tab, data, MagPadButton::Up, Role::Pad);
    const auto bleed = identity(Tab, data, MagPadButton::Cross, Role::Blank, {}, "Bleedout", "X");
    require(label(gun) == "LMB" && label(second) == "RMB", "a gunner's weapons are Fire's and Aim's keys");
    player.menu = false;
    require(button(MagPadButton::L1) == "-" && button(MagPadButton::R3) == "-", "no key presses a menu's button while the keyboard pad is muted");
    require(label(gun) == "LMB" && label(second) == "RMB", "in the seat too");
    player.rebind("Fire", {InputSource::Mouse, 3});
    require(label(gun) == "M4", "a rebound Fire");
    player.unbind("Fire");
    require(label(gun) == "-", "no key for Fire: the game's picture");
    for (const bool menu : {true, false}) {
        player.menu = menu;
        const auto four = mag_game_prompts_shape_labels(pad, player.sources());
        require(four && *four == MagPromptShapeLabels{"UP", "DOWN", "LEFT", "RIGHT"}, "the D-pad's arrows");
    }
    std::erase_if(player.profile.bindings, [](const auto& b) { return b.control == PhysicalControl{InputSource::Keyboard, 80}; });
    require(!mag_game_prompts_shape_labels(pad, player.sources()), "a direction without a key keeps the whole D-pad");
    // In a match's menus the adapter answers Start and the D-pad from the profile, and the keyboard pad's
    // keys for them (Return, the arrows) do nothing.
    player.profile = mag_game_controls_default_profile();
    player.menu = player.in_match = true;
    require(button(MagPadButton::Start) == "ESC" && button(MagPadButton::Square) == "Z", "Escape, not Return; the pad's own buttons stay");
    std::erase_if(player.profile.bindings, [](const auto& b) { return b.control == PhysicalControl{InputSource::Keyboard, 80}; });
    require(!mag_game_prompts_shape_labels(pad, player.sources()), "a direction no key presses: the game's D-pad");
    player.profile.bindings.push_back({{InputSource::Keyboard, 13}, mag_game_controls_token_action(0xEAB2ACF1), uint32_t(InputContext::OnFoot) | uint32_t(InputContext::Menu)});
    const auto moved = mag_game_prompts_shape_labels(pad, player.sources());
    require(moved && *moved == MagPromptShapeLabels{"UP", "DOWN", "J", "RIGHT"}, "a rebound direction");
    player.in_match = false;
    // The movie's own X stands over the empty button: right while X bleeds out, by either action's keys.
    require(mag_game_prompts_shape_labels(bleed, player.sources()).has_value(), "X confirms, so it bleeds out while downed");
    player.rebind("OS_Enter", {InputSource::Keyboard, 28});
    require(!mag_game_prompts_shape_labels(bleed, player.sources()), "no key named X does it: the game's picture");
    player.rebind("Bleedout", {InputSource::Keyboard, 27});
    require(mag_game_prompts_shape_labels(bleed, player.sources()).has_value(), "Bleed out itself on X");
}

void live() {
    Guest guest;
    Player player;
    const auto tab = outline(1, 61), gun = outline(2, 109), beside = outline(4, 176);
    constexpr MagPromptShapeRect Beside{1602, 208, 1965, 436};
    MagGamePromptShapes shapes(guest.memory(), Scratch, player.shapes(),
        {identity(Tab, tab, MagPadButton::L1), identity(Tab, gun, MagPadButton::R1, Role::Key, {}, "Fire"), identity(Beside, beside, MagPadButton::R3, Role::Beside)});
    const uint32_t a = guest.shape(Tab, tab), b = guest.shape(Tab, gun), c = guest.shape(Beside, beside);
    const auto draw = [&](uint32_t shape) { return shapes.draw(shape, Parameters, guest.caller()); };
    require(!draw(a), "nothing before the first refresh");
    require(shapes.refresh() && !shapes.refresh(), "changes once");
    require(draw(a) && draw(b), "keyboard");
    const auto calls = guest.calls.size();
    require(draw(c) && guest.calls.size() == calls, "the lettering beside a key is not drawn");
    const auto mouse = guest.vertices;
    player.keyboard = false;
    require(shapes.refresh() && !shapes.showing_keys() && !draw(a) && !draw(b) && !draw(c), "a controller press: the game's pictures");
    player.keyboard = true;
    require(shapes.refresh() && draw(a), "and back");
    player.menu = false;
    require(shapes.refresh() && !draw(a) && !draw(c), "out of the menu");
    require(draw(b) && guest.vertices == mouse, "the gunner's key stays");
    player.rebind("Fire", {InputSource::Keyboard, 9});
    require(shapes.refresh() && draw(b) && guest.vertices != mouse, "a rebinding shows at once");
    // A frame that comes while a picture is being drawn does not wait for it.
    player.keyboard = false;
    struct Asked { Guest* guest; MagGamePromptShapes* shapes; int changed = 0; } asked{&guest, &shapes};
    require(shapes.draw(b, Parameters, {&asked, [](void* user, uint32_t, uint32_t, std::span<const uint32_t>) {
        auto& a = *static_cast<Asked*>(user);
        std::thread([&] { a.changed += a.shapes->refresh(); }).join();
    }}) && asked.changed == 0, "a frame in the middle of a draw");
    require(shapes.refresh() && !draw(b), "and the next one changes the pictures");
    require(shapes.failures() == 0, "no errors");
}

// Letters are the same in every language of the host: a decimal comma must not tear them apart.
void locale() {
    for (const char* name : {"de_DE.UTF-8", "de_DE.utf8", "de_DE", "German_Germany.1252", "fr_FR.UTF-8", "fr_FR.utf8"})
        if (std::setlocale(LC_ALL, name)) break;
    if (std::strcmp(std::localeconv()->decimal_point, ",")) {
        std::cout << "no decimal comma\n";
        return;
    }
    const auto& e = mag_prompt_glyph('E').strokes;
    const auto at = [](const MagPromptPoint& p, float x, float y) { return p.x == x && p.y == y; };
    require(e.size() == 2 && e[0].points.size() == 4 && e[1].points.size() == 2, "E's two lines");
    require(at(e[0].points[0], 1, 0) && at(e[0].points[3], 1, 1) && at(e[1].points[0], .02f, .49f) && at(e[1].points[1], .86f, .49f), "E's points");
}

void art() {
    const auto check = [](const MagPromptMesh& mesh, float w, float h, const char* why) {
        require(!mesh.empty() && mesh.indices.size() % 3 == 0 && mesh.vertices.size() < 2000, why);
        for (const uint16_t i : mesh.indices) require(i < mesh.vertices.size(), why);
        for (const auto& v : mesh.vertices) require(v.x >= -1.01f && v.y >= -1.01f && v.x <= w + 1.01f && v.y <= h + 1.01f, why);
    };
    const auto key = [&](const char* label, float w = 30, float h = 24, bool cover = false) {
        const auto mesh = mag_prompt_art_key(label, {w, h, 1, cover});
        check(mesh, w, h, label);
        return MagPromptArtRaster(mesh, int(w), int(h));
    };
    const auto q = key("Q"), empty = key("");
    float a = 0;
    require(empty.over(15, 12, 1, &a) < 0.15f && a > 0.95f, "a dark body");
    require(empty.over(15, 1, 0) > 0.8f && empty.over(1, 12, 0) > 0.8f && empty.over(15, 4, 0) < 0.15f, "a white outline");
    (void)empty.over(0, 0, 0, &a);
    require(a < 0.5f, "round corners");
    (void)key("", 30, 24, true).over(0, 0, 0, &a);
    require(a > 0.7f, "unless a box behind must be hidden");
    float ink = 0;
    for (int y = 6; y < 18; ++y) for (int x = 8; x < 22; ++x) ink += q.over(x, y, 0) - empty.over(x, y, 0);
    require(ink > 20, "a letter that fills the key");
    const auto left = key("LMB", 24, 24), right = key("RMB", 24, 24);
    for (int y = 0; y < 24; ++y) for (int x = 0; x < 24; ++x) require(near(left.over(x, y, 0.5f), right.over(23 - x, y, 0.5f), 0.2f), "the two mouse buttons mirror each other");
    require(left.over(8, 7, 0) > 0.7f && left.over(15, 8, 0) < 0.4f, "the left button is filled");
    require(mag_prompt_art_key("WHEEL UP", {24, 24, 1}).vertices.size() > mag_prompt_art_key("MMB", {24, 24, 1}).vertices.size(), "a wheel step has an arrow");
    // Every character a label can hold has its own letter, within its cell (a comma hangs below it).
    const auto* box = &mag_prompt_glyph('\t');
    for (char c = '!'; c <= '~'; ++c) {
        const auto& glyph = mag_prompt_glyph(c);
        require(&glyph != box && !glyph.strokes.empty(), "a letter for every character");
        for (const auto& stroke : glyph.strokes) {
            require(stroke.points.size() > 1, "a line has two ends");
            for (const auto& p : stroke.points) require(p.x >= 0 && p.x <= 1.05f && p.y >= -0.14f && p.y <= 1.21f, "inside its cell");
        }
        (void)key(std::string(1, c).c_str());
    }
    require(&mag_prompt_glyph('q') == &mag_prompt_glyph('Q') && &mag_prompt_glyph('\xE9') == box, "capitals; an empty box for the rest");
    // Every key there is, in a square key and a wide one: ink stays inside the frame.
    for (uint32_t usage = 4; usage < 232; ++usage) {
        const std::string label = mag_prompt_fallback_label({InputSource::Keyboard, usage});
        (void)key(label.c_str(), 24, 24), (void)key(label.c_str(), 100, 24);
    }
    const auto same = [](const char* x, const char* y, float w) {
        const auto p = mag_prompt_art_key(x, {w, 24, 1}), q = mag_prompt_art_key(y, {w, 24, 1});
        return p.indices == q.indices && std::equal(p.vertices.begin(), p.vertices.end(), q.vertices.begin(), q.vertices.end(),
                                                     [](const auto& a, const auto& b) { return a.x == b.x && a.y == b.y && a.alpha == b.alpha; });
    };
    // Names are written out where there is room and stay apart where there is not.
    require(same("ENTER", "NUMENT", 24) && !same("ENTER", "NUMENT", 100), "Return's mark in a small key, the name in a wide one");
    std::vector<std::string> small;
    for (const char* label : {"ENTER", "SPACE", "SHIFT", "RSHIFT", "CTRL", "RCTRL", "ALT", "RALT", "NUM0", "NUM1", "NUM/", "KEY100", "KEY101",
                              "PGUP", "PGDN", "PRTSC", "PAUSE", "SCRLK", "NUMLK", "UP", "DOWN", "LEFT", "RIGHT", "0", "O"}) {
        for (const auto& other : small) require(!same(label, other.c_str(), 24), "two keys never look the same");
        small.push_back(label);
    }
    const auto pad = mag_prompt_art_pad({"UP", "DOWN", "LEFT", "RIGHT"}, {62, 68, 1});
    check(pad, 62, 68, "pad");
    const MagPromptArtRaster cross(pad, 62, 68);
    (void)cross.over(31, 34, 0, &a);
    require(a == 0, "an open middle");
    for (const auto& [x, y] : {std::pair{31, 11}, {31, 56}, {11, 34}, {50, 34}}) { (void)cross.over(x, y, 0, &a); require(a > 0.9f, "a key each way"); }
    const auto pair = mag_prompt_art_pad({"", "", "LEFT", "RIGHT"}, {60, 20, 1});
    check(pair, 60, 20, "pair");
    (void)MagPromptArtRaster(pair, 60, 20).over(30, 10, 0, &a);
    require(a == 0, "two keys apart");
    require(mag_prompt_art_key("Q", {0, 10, 1}).empty(), "no size");
}

// The host's work per frame, printed for a menu and for the HUD (docs, section 12.7).
void cost() {
    Guest guest;
    Player player;
    auto all = mag_game_prompts_shape_identities();
    for (unsigned i = 0; i < 6; ++i) all.push_back(identity(Tab, outline(40 + i, 113), MagPadButton::R1));
    MagGamePromptShapes shapes(guest.memory(), Scratch, player.shapes(), all);
    shapes.refresh();
    std::vector<uint32_t> foreign, twins, known;
    for (unsigned i = 0; i < 64; ++i) foreign.push_back(guest.shape({0, 0, int16_t(500 + i), 700}, outline(i, 90)));
    for (unsigned i = 0; i < 6; ++i) twins.push_back(guest.shape(Tab, outline(80 + i, 113))), known.push_back(guest.shape(Tab, outline(40 + i, 113)));
    const MagPromptGuestCall silent{&guest, [](void*, uint32_t, uint32_t, std::span<const uint32_t>) {}};
    const auto frame = [&](const char* name, int others, int same, int buttons) {
        constexpr int frames = 400;
        const auto start = std::chrono::steady_clock::now();
        for (int f = 0; f < frames; ++f) {
            for (int i = 0; i < others; ++i) (void)shapes.draw(foreign[size_t(i) % foreign.size()], Parameters, silent);
            for (int i = 0; i < same; ++i) (void)shapes.draw(twins[size_t(i) % twins.size()], Parameters, silent);
            for (int i = 0; i < buttons; ++i) (void)shapes.draw(known[size_t(i) % known.size()], Parameters, silent);
        }
        const double us = std::chrono::duration<double, std::micro>(std::chrono::steady_clock::now() - start).count() / frames;
        std::cout << name << ": " << others << " shapes, " << same << " with a button's bounds, " << buttons << " buttons: " << us << " us a frame\n";
    };
    frame("menu", 400, 10, 8);
    frame("HUD", 800, 10, 2);
    frame("HUD without a button", 800, 0, 0);
    frame("one button", 0, 0, 1);
    const auto start = std::chrono::steady_clock::now();
    for (int i = 0; i < 1000; ++i) (void)shapes.refresh();
    std::cout << "keys re-read: " << std::chrono::duration<double, std::micro>(std::chrono::steady_clock::now() - start).count() / 1000 << " us a frame\n";
    require(shapes.failures() == 0 && shapes.drawn() > 0, "drew");
}
}  // namespace

int main(int argc, char** argv) {
    try {
        const std::string which = argc > 1 ? argv[1] : "";
        if (which == "table") table();
        else if (which == "recognise") recognise();
        else if (which == "drawing") drawing();
        else if (which == "failures") failures();
        else if (which == "labels") labels();
        else if (which == "live") live();
        else if (which == "art") art();
        else if (which == "locale") locale();
        else if (which == "cost") cost();
        else throw std::runtime_error("unknown case");
    } catch (const std::exception& e) { std::cerr << "FAIL: " << e.what() << '\n'; return 1; }
    return 0;
}
