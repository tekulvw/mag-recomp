// Picture prompts (docs/native-controls.md, section 12.5): identities, pictures and when they show.
// Synthetic textures only.
#include "mag_game_controls_icons.h"
#include "mag_game_controls_layout.h"
#include "player_prompt_art_raster.h"
#include "player_prompt_image.h"
#include "player_prompt_labels.h"
#include "player_sha256.h"
#include <iostream>
#include <set>
#include <stdexcept>
using namespace mag;
static void require(bool ok, const char* why) { if (!ok) throw std::runtime_error(why); }

namespace {
using Use = MagPromptIconUse;
// A made-up linear DXT5 "icon": noise from a seed.
std::vector<uint8_t> fake_icon(unsigned seed, uint32_t width = 24, uint32_t height = 24) {
    std::vector<uint8_t> out(width * height);
    for (size_t i = 0; i < out.size(); ++i) out[i] = uint8_t(seed * 77 + i * 13 + i / 7);
    return out;
}
MagPromptTexture texture_of(const std::vector<uint8_t>& bytes, uint32_t width = 24, uint32_t height = 24) {
    return {0xA8, width, height, 1, width * 4, uint32_t(bytes.size()), bytes.data()};
}
MagPromptIconIdentity known(const std::vector<uint8_t>& bytes, MagPadButton button, std::string action = {}, Use use = Use::Button,
                            uint32_t width = 24, uint32_t height = 24) {
    return {sha256_hex(bytes.data(), bytes.size()), button, std::move(action), use, width, height};
}
MagPromptIconLabels one(const char* label) { return {label, "", "", ""}; }

// A reference DXT5 decoder: grey and alpha, 0..255.
struct Decoded { std::vector<int> shade, alpha; };
Decoded decode(const std::vector<uint8_t>& bytes, uint32_t width, uint32_t height) {
    Decoded out{std::vector<int>(width * height), std::vector<int>(width * height)};
    for (uint32_t block = 0; block < bytes.size() / 16; ++block) {
        const uint8_t* b = &bytes[block * 16];
        uint64_t bits = 0;
        for (int i = 0; i < 6; ++i) bits |= uint64_t(b[2 + i]) << (8 * i);
        const int a0 = b[0], a1 = b[1], c0 = b[8] | b[9] << 8, c1 = b[10] | b[11] << 8;
        const uint32_t picks = uint32_t(b[12]) | uint32_t(b[13]) << 8 | uint32_t(b[14]) << 16 | uint32_t(b[15]) << 24;
        const auto grey = [](int c) { return (c >> 5 & 63) * 255 / 63; };
        const int g0 = grey(c0), g1 = grey(c1), greys[4] = {g0, g1, (2 * g0 + g1) / 3, (g0 + 2 * g1) / 3};
        for (uint32_t i = 0; i < 16; ++i) {
            const int k = int(bits >> (3 * i) & 7);
            const int alpha = k == 0 ? a0 : k == 1 ? a1 : a0 > a1 ? ((8 - k) * a0 + (k - 1) * a1) / 7 : k == 6 ? 0 : k == 7 ? 255 : ((6 - k) * a0 + (k - 1) * a1) / 5;
            const size_t at = size_t(block / (width / 4) * 4 + i / 4) * width + block % (width / 4) * 4 + i % 4;
            out.alpha[at] = alpha, out.shade[at] = greys[picks >> (2 * i) & 3];
        }
    }
    return out;
}

void identity() {
    const auto cross = fake_icon(1), circle = fake_icon(2), wide = fake_icon(3, 48, 24);
    const std::vector<MagPromptIconIdentity> table = {known(cross, MagPadButton::Cross), known(circle, MagPadButton::Circle),
                                                      known(wide, MagPadButton::R3, {}, Use::OnFoot, 48, 24)};
    const auto button = [&](const MagPromptTexture& t) { const auto* i = mag_game_prompts_icon(t, table); return i ? std::optional(i->button) : std::nullopt; };
    require(button(texture_of(cross)) == MagPadButton::Cross && button(texture_of(circle)) == MagPadButton::Circle, "each by its own identity");
    require(button(texture_of(wide, 48, 24)) == MagPadButton::R3, "a wide picture");
    auto other = cross; other[100] ^= 1;
    require(!button(texture_of(other)), "one changed byte is another texture");
    const auto wrong = [&](auto&& change) { auto t = texture_of(cross); change(t); return !button(t); };
    require(wrong([](auto& t) { t.format = 0x88; }), "swizzled format");
    require(wrong([](auto& t) { t.pitch = 128; }), "other pitch");
    require(wrong([](auto& t) { t.levels = 2; }), "mipmapped");
    require(wrong([](auto& t) { t.width = 48, t.height = 12, t.pitch = 192; }), "the same bytes as another shape");
    require(wrong([](auto& t) { t.bytes = nullptr; }), "no bytes");

    std::set<std::string> seen;
    std::set<MagPadButton> on_foot;
    unsigned actions = 0, faces = 0;
    for (const auto& id : mag_game_prompts_icon_identities()) {
        require(id.sha256.size() == 64 && id.sha256.find_first_not_of("0123456789abcdef") == std::string::npos, "SHA-256 digests");
        require(seen.insert(id.sha256).second, "each picture is listed once");
        require(id.width % 4 == 0 && id.height % 4 == 0 && id.width <= 100 && id.height <= 44, "whole blocks");
        require(id.action.empty() || mag_game_controls_prompt_action(id.action), "names a known action");
        actions += !id.action.empty(), faces += id.use == Use::Button && id.action.empty();
        if (id.use == Use::OnFoot && id.action.empty()) on_foot.insert(id.button);
    }
    require(faces == 8, "the face buttons in every size");
    require(on_foot.size() == 12, "every shoulder, stick, D-pad, Start and Select button of the texts");
#if defined(MAG_RETAIL_V212)
    require(actions == 2, "walking forward, and Smoke screen in the driver's HUD");
#else
    require(actions == 1, "walking forward");
#endif
}

void image() {
    // The production rasteriser against the tests' own, and the encoding against a decoder.
    for (const auto& [label, width] : {std::pair{"X", 24u}, {"CTRL", 24u}, {"LMB", 24u}, {"SHIFT", 48u}, {"TAB", 100u}}) {
        const auto mesh = mag_prompt_art_key(label, {float(width), 24, 1});
        const auto image = mag_prompt_image(mesh, width, 24);
        const MagPromptArtRaster reference(mesh, int(width), 24);
        require(image.shade.size() == width * 24 && image.alpha.size() == width * 24, "a byte a pixel");
        const auto blocks = mag_prompt_image_dxt5(image);
        require(blocks.size() == width * 24, "16 bytes a block");
        const auto decoded = decode(blocks, width, 24);
        double off = 0;  // Four greys a block: at most a sixth off, a twelfth on average.
        for (uint32_t y = 0; y < 24; ++y)
            for (uint32_t x = 0; x < width; ++x) {
                const size_t i = y * width + x;
                float alpha = 0;
                const float over = reference.over(int(x), int(y), 0.5f, &alpha);
                const auto blend = [](int shade, int a) { return (float(shade * a) / 255 + 0.5f * float(255 - a)) / 255; };
                require(std::fabs(over - blend(image.shade[i], image.alpha[i])) < 0.01f, "the same pixels as the reference");
                const float shown = blend(decoded.shade[i], decoded.alpha[i]);
                require(std::fabs(over - shown) < 0.2f, "each pixel within a colour step");
                off += std::fabs(over - shown);
            }
        require(off / (width * 24) < 0.05, "a faithful picture");
    }
    const auto twice = mag_prompt_image_flipped(mag_prompt_image_flipped(mag_prompt_image(mag_prompt_art_key("F", {24, 24, 1}), 24, 24)));
    require(twice.alpha == mag_prompt_image(mag_prompt_art_key("F", {24, 24, 1}), 24, 24).alpha, "flipping twice changes nothing");
    require(mag_prompt_image_dxt5(mag_prompt_image(mag_prompt_art_key("X", {30, 30, 1}), 30, 30)).empty(), "blocks need multiples of 4");
    require(mag_prompt_image({}, 0, 24).alpha.empty(), "no size, no picture");
}

void pictures() {
    const auto cross = fake_icon(1), r3 = fake_icon(2, 48, 24), pair = fake_icon(3, 52, 28);
    const std::vector<MagPromptIconIdentity> table = {known(cross, MagPadButton::Cross), known(r3, MagPadButton::R3, {}, Use::OnFoot, 48, 24),
                                                      known(pair, MagPadButton::Left, {}, Use::LeftRight, 52, 28)};
    bool keyboard = true;
    std::optional<MagPromptIconLabels> label = one("X");
    MagGamePromptIcons icons({[&] { return keyboard; }, [&](const MagPromptIconIdentity& icon) {
        return icon.button == MagPadButton::Cross ? label : icon.button == MagPadButton::R3 ? std::optional(one("F"))
                                                          : std::optional(MagPromptIconLabels{"", "", "LEFT", "RIGHT"});
    }}, table);
    const auto ask = [&](const MagPromptTexture& t) {
        const uint8_t* picture = reinterpret_cast<const uint8_t*>(1);
        require(icons.answer(t, &picture), "a known picture");
        return picture;
    };
    const auto shows = [&](const MagPromptTexture& t, const std::vector<uint8_t>& want) {
        const uint8_t* got = ask(t);
        return got && std::vector<uint8_t>(got, got + t.span) == want;
    };
    require(!ask(texture_of(cross)), "before the first refresh: interested, no picture");
    require(icons.refresh() && icons.showing_keys() && !icons.refresh(), "changes once");
    // Stored from the bottom row up, as the game stores its icons.
    const auto x = mag_prompt_image_dxt5(mag_prompt_image_flipped(mag_prompt_image(mag_prompt_art_key("X", {24, 24, 1}), 24, 24)));
    require(shows(texture_of(cross), x), "the X key");
    const auto wide = decode(mag_game_prompts_icon_picture(table[1], one("F")), 48, 24);
    require(shows(texture_of(r3, 48, 24), mag_game_prompts_icon_picture(table[1], one("F"))), "its own size");
    require(wide.alpha[12 * 48 + 2] == 0 && wide.alpha[12 * 48 + 45] == 0 && wide.alpha[12 * 48 + 24] > 200, "a one-letter key in the middle of a wide picture");
    const auto word = decode(mag_game_prompts_icon_picture(table[1], one("SHIFT")), 48, 24);
    require(word.alpha[12 * 48 + 2] > 200 && word.alpha[12 * 48 + 45] > 200, "a long name uses the width");
    const auto both = decode(mag_game_prompts_icon_picture(table[2], {"", "", "LEFT", "RIGHT"}), 52, 28);
    require(both.alpha[14 * 52 + 12] > 200 && both.alpha[14 * 52 + 40] > 200 && both.alpha[14 * 52 + 26] == 0, "two keys apart");
    const uint8_t* none = nullptr;
    require(!icons.answer(texture_of(fake_icon(9)), &none) && !none, "other textures are declined");

    const uint8_t* before = ask(texture_of(cross));
    label = one("W");
    require(icons.refresh() && ask(texture_of(cross)) && ask(texture_of(cross)) != before, "a new label shows a new picture");
    require(std::vector<uint8_t>(before, before + 576) == x, "the old picture stays valid");
    label.reset();
    require(icons.refresh() && icons.showing_keys() && !ask(texture_of(cross)) && ask(texture_of(r3, 48, 24)), "no key: the game's icon, the others stay");
    label = one("X"), keyboard = false;
    require(icons.refresh() && !icons.showing_keys() && !ask(texture_of(cross)) && !ask(texture_of(r3, 48, 24)), "a controller player gets the game's icons");
    keyboard = true;
    require(icons.refresh() && ask(texture_of(cross)) == before, "keyboard again: the earlier picture");
}

// Which key each kind of picture names, in a menu and on foot, whatever the controller layout.
void keys() {
    auto profile = mag_game_controls_default_profile();
    bool menu = true;
    std::map<MagPadButton, ActionId> layout;
    MagGamePromptSources s;
    s.keyboard_pad_live = [&] { return menu; };
    s.label = [](PhysicalControl c) { return mag_prompt_fallback_label(c); };
    s.bindings = [&](ActionId action, InputContext context) {
        std::vector<ControlBinding> out;
        for (const auto& b : profile.bindings) if (b.action == action && (b.contexts & uint32_t(context))) out.push_back(b);
        return out;
    };
    s.layout = [&](MagPadButton b) -> std::optional<ActionId> {
        if (layout.empty()) return std::nullopt;
        const auto found = layout.find(b);
        return found == layout.end() ? 0 : found->second;
    };
    const auto label = [&](MagPadButton button, Use use = Use::Button, const char* action = "") {
        const auto l = mag_game_prompts_icon_labels({"", button, action, use}, s);
        return l ? (*l)[0] : std::string("-");
    };
    const auto act = [](const char* name) { return mag_game_controls_prompt_action(name); };
    require(label(MagPadButton::Circle) == "C" && label(MagPadButton::Square) == "Z", "a menu's keys");
    require(label(MagPadButton::R1, Use::OnFoot) == "-", "an on-foot text before the layout is known: the game's picture");
    require(label(MagPadButton::Up, Use::OnFoot, "MoveForward") == "W" && label(MagPadButton::R1, Use::Button, "VSmoke") == "B", "one action's picture needs no layout");
    layout = {{MagPadButton::R1, act("Fire")}, {MagPadButton::L1, act("AimHold")}, {MagPadButton::L3, act("Sprint")}, {MagPadButton::Circle, act("Action")}};
    require(label(MagPadButton::R1, Use::OnFoot) == "LMB" && label(MagPadButton::L3, Use::OnFoot) == "SHIFT", "on-foot keys, in a menu too");
    require(label(MagPadButton::R1) == "E" && label(MagPadButton::Circle) == "C", "a menu's own buttons do not change");
    require(label(MagPadButton::R2, Use::OnFoot) == "-", "a button without an action");
    // Another controller layout: the picture is the button, so its key follows the button's new action.
    layout = {{MagPadButton::R2, act("Fire")}, {MagPadButton::R1, act("SwapNextPri")}, {MagPadButton::Circle, act("ChangeStance")}};
    require(label(MagPadButton::R2, Use::OnFoot) == "LMB" && label(MagPadButton::R1, Use::OnFoot) == "Q", "another layout");
    menu = false;
    require(label(MagPadButton::Circle) == "C" && label(MagPadButton::R1) == "Q", "on foot the face buttons follow it too");
    layout.clear();
    require(label(MagPadButton::Circle) == "-", "on foot with an unknown layout: the game's picture");
    menu = true;
    const auto pair = mag_game_prompts_icon_labels({"", MagPadButton::Left, "", Use::LeftRight}, s);
    require(pair && *pair == MagPromptIconLabels{"", "", "LEFT", "RIGHT"}, "left and right");
#if defined(MAG_RETAIL_V212)
    // The pictures of the supply depot's [dPad_LR] and [PadSquare], and of [SQUARE] elsewhere.
    unsigned pairs = 0, squares = 0;
    for (const auto& icon : mag_game_prompts_icon_identities()) {
        const auto shown = mag_game_prompts_icon_labels(icon, s);
        pairs += icon.use == Use::LeftRight && shown == pair;
        squares += icon.button == MagPadButton::Square && icon.width == 24 && shown == MagPromptIconLabels{"Z", "", "", ""};
    }
    require(pairs == 1 && squares == 1, "their buttons' keys are drawn");
#endif

    // Prompt texts leave Smoke screen's placeholder to its picture only where the table has one (12.3).
    const auto& known_icons = mag_game_prompts_icon_identities();
    require(mag_guest::SmokePictureKnown == std::any_of(known_icons.begin(), known_icons.end(), [](const auto& i) { return i.action == "VSmoke"; }),
            "Smoke screen's picture");

    // What the adapter reports, by pad channel.
    require(!mag_game_prompts_layout(MagPadButton::R1), "not known at first");
    std::array<ActionId, MagGamePromptChannels> channels{};
    channels[10] = act("Fire"), channels[0] = 77, channels[15] = 78;
    mag_game_prompts_set_layout(channels);
    require(mag_game_prompts_layout(MagPadButton::R1) == act("Fire") && mag_game_prompts_layout(MagPadButton::Up) == 77u &&
            mag_game_prompts_layout(MagPadButton::R3) == 78u && mag_game_prompts_layout(MagPadButton::L1) == 0u, "each button's channel");
}
}  // namespace

int main(int argc, char** argv) {
    try {
        const std::string which = argc > 1 ? argv[1] : "";
        if (which == "identity") identity();
        else if (which == "image") image();
        else if (which == "pictures") pictures();
        else if (which == "keys") keys();
        else throw std::runtime_error("unknown test");
    } catch (const std::exception& e) { std::cerr << "FAIL: " << e.what() << '\n'; return 1; }
    return 0;
}
