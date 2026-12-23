// Picture prompts: icon identity, key cap pictures and when they are shown. Synthetic textures only.
#include "mag_game_controls_icons.h"
#include "player_prompt_keycap.h"
#include "player_sha256.h"
#include <iostream>
#include <set>
#include <stdexcept>
#include <string>
#include <vector>
static void require(bool ok, const char* why) { if (!ok) throw std::runtime_error(why); }

namespace {
// A made-up 24x24 linear DXT5 "icon": our own key cap for a letter, as raw texture bytes.
std::vector<uint8_t> fake_icon(const char* label) { return mag_prompt_keycap_dxt5(mag_prompt_keycap(label, 24, 24)); }
MagPromptTexture texture_of(const std::vector<uint8_t>& bytes, uint32_t format = 0xA8, uint32_t size = 24, uint32_t pitch = 96) {
    return {format, size, size, 1, pitch, uint32_t(bytes.size()), bytes.data()};
}
std::vector<uint8_t> flip_alpha_rows(const MagKeycapImage& image) {
    MagKeycapImage f = image;
    for (uint32_t y = 0; y < image.height; ++y)
        for (uint32_t x = 0; x < image.width; ++x) f.alpha[y * image.width + x] = image.alpha[(image.height - 1 - y) * image.width + x];
    return mag_prompt_keycap_dxt5(f);
}

void identity() {
    const auto cross = fake_icon("A"), circle = fake_icon("B");
    const std::vector<MagPromptIconIdentity> table = {
        {mag::sha256_hex(cross.data(), cross.size()), MagPadButton::Cross},
        {mag::sha256_hex(circle.data(), circle.size()), MagPadButton::Circle}};
    require(mag_game_prompts_icon_button(texture_of(cross), table) == MagPadButton::Cross, "a known icon is recognised");
    require(mag_game_prompts_icon_button(texture_of(circle), table) == MagPadButton::Circle, "by its own identity");
    auto other = cross; other[100] ^= 1;
    require(!mag_game_prompts_icon_button(texture_of(other), table), "one changed byte is another texture");
    require(!mag_game_prompts_icon_button(texture_of(cross, 0x88), table), "swizzled format is not the icon layout");
    require(!mag_game_prompts_icon_button(texture_of(cross, 0xA8, 24, 128), table), "other pitch");
    MagPromptTexture wrong = texture_of(cross); wrong.levels = 2;
    require(!mag_game_prompts_icon_button(wrong, table), "mipmapped textures are not icons");
    // The four face buttons, which stand for whatever their button does; on retail 2.12 also the
    // vehicle HUD's R1, which stands for Smoke screen alone.
    const auto& game = mag_game_prompts_icon_identities();
    std::set<MagPadButton> buttons;
    unsigned actions = 0;
    for (const auto& id : game) {
        require(id.sha256.size() == 64, "identities are SHA-256 digests");
        require(buttons.insert(id.button).second, "each button is listed once");
        if (id.action.empty()) continue;
        ++actions;
        require(id.button == MagPadButton::R1 && mag_game_controls_prompt_action(id.action) == 0xe3dd5118, "R1 is Smoke screen");
    }
#if defined(MAG_RETAIL_V212)
    require(game.size() == 5 && actions == 1, "retail 2.12 lists the vehicle HUD's R1");
#else
    require(game.size() == 4 && actions == 0, "v1.0 lists the four face-button icons only");
#endif
}

void pictures() {
    const auto cross = fake_icon("A");
    const std::vector<MagPromptIconIdentity> table = {{mag::sha256_hex(cross.data(), cross.size()), MagPadButton::Cross}};
    bool keyboard = true;
    std::string label = "X";
    MagPromptIconSources sources;
    sources.keyboard = [&] { return keyboard; };
    sources.label = [&](const MagPromptIconIdentity& icon) {
        require(icon.button == MagPadButton::Cross, "labels asked for listed buttons only");
        return label;
    };
    MagGamePromptIcons icons(sources, table);
    const uint8_t* replacement = reinterpret_cast<const uint8_t*>(1);
    require(icons.answer(texture_of(cross), &replacement) && !replacement, "before the first refresh: interested, no picture");
    require(icons.refresh() && icons.showing_keys(), "keyboard and mouse shows key caps");
    require(!icons.refresh(), "nothing changed, nothing to redo");
    require(icons.answer(texture_of(cross), &replacement) && replacement, "the icon gets a picture");
    // The picture is the key cap for the label, stored bottom-up as the game stores its icons.
    const auto expected = flip_alpha_rows(mag_prompt_keycap("X", 24, 24));
    require(std::vector<uint8_t>(replacement, replacement + 576) == expected, "the X key cap, rows flipped");
    const auto noise = fake_icon("Q");
    const uint8_t* none = nullptr;
    require(!icons.answer(texture_of(noise), &none) && !none, "other textures are declined");

    const uint8_t* before = replacement;
    label = "W";
    require(icons.refresh(), "a new label redoes the pictures");
    icons.answer(texture_of(cross), &replacement);
    require(replacement && replacement != before, "with the new key");
    require(before[0] == expected[0] && std::vector<uint8_t>(before, before + 576) == expected, "the old picture stays valid");

    label = "";
    require(icons.refresh() && icons.showing_keys(), "no key for the button now");
    require(icons.answer(texture_of(cross), &replacement) && !replacement, "keeps the game's icon");
    label = "X"; keyboard = false;
    require(icons.refresh() && !icons.showing_keys(), "a controller player gets the game's icons back");
    require(icons.answer(texture_of(cross), &replacement) && !replacement, "interested, no picture");
    keyboard = true;
    require(icons.refresh(), "keyboard again");
    icons.answer(texture_of(cross), &replacement);
    require(replacement == before, "an earlier picture is reused");
}

// A picture the game draws for one action gets that action's key, beside a face button's.
void action_picture() {
    const auto circle = fake_icon("A"), r1 = fake_icon("B");
    const std::vector<MagPromptIconIdentity> table = {
        {mag::sha256_hex(circle.data(), circle.size()), MagPadButton::Circle},
        {mag::sha256_hex(r1.data(), r1.size()), MagPadButton::R1, "VSmoke"}};
    std::string smoke = "B";
    MagPromptIconSources sources;
    sources.keyboard = [] { return true; };
    sources.label = [&](const MagPromptIconIdentity& icon) { return icon.action == "VSmoke" ? smoke : std::string("E"); };
    MagGamePromptIcons icons(sources, table);
    icons.refresh();
    const auto shows = [&](const std::vector<uint8_t>& icon, const char* key) {
        const uint8_t* replacement = nullptr;
        require(icons.answer(texture_of(icon), &replacement) && replacement, "the icon gets a picture");
        return std::vector<uint8_t>(replacement, replacement + 576) == flip_alpha_rows(mag_prompt_keycap(key, 24, 24));
    };
    require(shows(r1, "B") && shows(circle, "E"), "each picture shows its own key");
    smoke = "N";
    require(icons.refresh() && shows(r1, "N") && shows(circle, "E"), "rebinding the action redraws its picture");
}
}  // namespace

int main(int argc, char** argv) {
    try {
        const std::string which = argc > 1 ? argv[1] : "";
        if (which == "identity") identity();
        else if (which == "pictures") pictures();
        else if (which == "action") action_picture();
        else throw std::runtime_error("unknown test");
    } catch (const std::exception& e) { std::cerr << e.what() << '\n'; return 1; }
    return 0;
}
