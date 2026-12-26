#include "mag_game_controls_icons.h"
#include "player_prompt_image.h"
#include "player_sha256.h"
#include <algorithm>
#include <cmath>

namespace {
// RSX texture format byte of a linear (pitch layout) DXT5 texture: base format 0x88 with the
// linear bit 0x20. Public hardware format values.
constexpr uint32_t LinearDxt5 = 0x88 | 0x20;
using Use = MagPromptIconUse;

// The game's button pictures (SHA-256 of the texture bytes: identities that verify inputs). Both
// images' movies hold the same ones, except where noted.
const std::vector<MagPromptIconIdentity> game_identities = {
    // The face buttons, everywhere; larger on the title and background screens.
    {"8dd68f3c725f8cd29630e7986c146a36381799ac124e21b8ad49c133fde7142e", MagPadButton::Cross},
    {"19a630eb3bbbb0153175f196c6ecc1dd1cb16866f7e6008ea61b204afd780c8d", MagPadButton::Circle},
    {"3b2669e847aad580cf980fb107dc1ea1fffcbc95d4c4648ef3be361af2d89c77", MagPadButton::Square},
    {"c533b3f519f932b402a40635319f8c4844e7931ae72e822b0f2080b1fa8868ec", MagPadButton::Triangle},
    {"8b9fa136f0f2bfd38e18d705e26a9a7ac01a8c919af22432968bc93ac3439fe1", MagPadButton::Cross, {}, Use::Button, 40, 40},
    {"bd530872ff3f8cdee6ac96455134bd11bfef1f3db753c2dc3700f6c66dc2e69b", MagPadButton::Circle, {}, Use::Button, 40, 40},
    {"ef8fa33d0c63c2bfe641ee893bf747ec26b39d07b65a533c5311183f93120a5f", MagPadButton::Cross, {}, Use::Button, 44, 44},
    {"a427ef91d6011bc41be444e5a03457b3df811f5ba732ceee15046654c6c4630f", MagPadButton::Circle, {}, Use::Button, 44, 44},
    // The HUD's pictures for placeholders in its texts: always an on-foot control.
    {"fe9a77c5334ace524013b3a6e73ce11d2edf8cdcb8a90058b01d75316255424d", MagPadButton::L1, {}, Use::OnFoot},
    {"1508ad89ed53f682c22e5de23643fe8922be2b21cd4c4bbd824e613677f3043b", MagPadButton::R1, {}, Use::OnFoot},
    {"079a0db03d7e2b4f9771e008301ac575044c1057e0ce81560427d3d6a361939b", MagPadButton::L2, {}, Use::OnFoot},
    {"962185010d8862cbfb52ef0580ff5b67c1bb63f34f7136ef932458142951fbc7", MagPadButton::R2, {}, Use::OnFoot},
    {"a8a77dbecae3126ab3a013db56b2fe15317958803cbd02c796bb1665dfd92fc0", MagPadButton::L3, {}, Use::OnFoot, 48, 24},
    {"6ff377a5c57d64559610e3eece94bfecc4c5968d8f8c68add6843e5256e83ad6", MagPadButton::R3, {}, Use::OnFoot, 48, 24},
    {"b6acf11db0e784a5adf5299272aebdd474848bd0c0d199def269215e2e0a4d4a", MagPadButton::Select, {}, Use::OnFoot},
    // The left stick, which the HUD's texts use for walking forward alone.
    {"caf059662a2e5ca3e426c5997707bd58d6d23536fbfb9e92fb245a24c9872934", MagPadButton::Up, "MoveForward", Use::OnFoot, 36, 24},
    // The same in the training screens' texts.
    {"8fb6c9b46e790192faa9ae88e327f378a91a6058aa77743ce3eb46abe790358d", MagPadButton::L1, {}, Use::OnFoot},
    {"cfe6c5cf2a8100cb9668223bf57d9c838a0f64c572ebef8509da09a8f3fc355f", MagPadButton::R1, {}, Use::OnFoot},
    {"01c123b21ae87ed8dcba5641105fde11e2116155f0f099f0a5e58b0078684362", MagPadButton::L2, {}, Use::OnFoot},
    {"e96a19bd8699eb61501839be6a85d3ca0af068f101c8f891c57d87f76ee9ba60", MagPadButton::R2, {}, Use::OnFoot},
    {"c08347ad6395275a928c9ec8ef12faf1f1996b75507eed2ac1bd694f47d886cc", MagPadButton::L3, {}, Use::OnFoot},
    {"b30f2538450f17a30192b2d8a2af9524877c595688bf0cb3bbd95ccb4a3634bd", MagPadButton::R3, {}, Use::OnFoot},
    {"197a9875d3be13029203cf55a0bec4b705216a0e01b3971a1ef2d7570d66e010", MagPadButton::Select, {}, Use::OnFoot, 100, 24},
    // Shared by the two.
    {"deb3d724a960fbc7e9f63d3984eada7f7ddb87aa6d8129795f8a1f5209bf7a98", MagPadButton::Start, {}, Use::OnFoot},
    {"e5480bb7c87c9d5ec561b123ed8c7fcee58b33093a0044eac31e5687a200a140", MagPadButton::Up, {}, Use::OnFoot},
    {"c4176cfc30de9ff559298fc746176e6d64c6780b92dbfe4b902b9d29de71aaf2", MagPadButton::Down, {}, Use::OnFoot},
    {"e0403c77c8ef41f7f0c4a135d42eaba761bc20f618f9a99b208ff68a4222d4f4", MagPadButton::Left, {}, Use::OnFoot},
    {"1e5ef8246528ddfa675d1bafb39d23b2512fd4941abd9492554ff3bed9ca1e4a", MagPadButton::Right, {}, Use::OnFoot},
#if defined(MAG_RETAIL_V212)
    // The driver's seat HUD, the only one with this picture, draws it for Smoke screen alone.
    {"ada3c3d2c58f8df1a8d20c6acd570901008eda6f64044e76117f8965a12b3c3e", MagPadButton::R1, "VSmoke"},
    // The supply depot's left and right.
    {"2fdfdadb5bd07f220a8695d855ced20f36b2dd2176aa8920bcb0a867bf0c3e1a", MagPadButton::Left, {}, Use::LeftRight, 52, 28},
#endif
};
uint32_t pitch_of(const MagPromptIconIdentity& icon) { return icon.width * 4; }        // 16 bytes for 4 pixels
uint32_t span_of(const MagPromptIconIdentity& icon) { return icon.width * icon.height; }  // 16 bytes for 4 x 4
}  // namespace

const std::vector<MagPromptIconIdentity>& mag_game_prompts_icon_identities() { return game_identities; }

const MagPromptIconIdentity* mag_game_prompts_icon(const MagPromptTexture& texture, const std::vector<MagPromptIconIdentity>& identities) {
    if (texture.format != LinearDxt5 || texture.levels > 1 || !texture.bytes) return nullptr;
    const auto shaped = [&](const MagPromptIconIdentity& icon) {
        return texture.width == icon.width && texture.height == icon.height && texture.pitch == pitch_of(icon) && texture.span == span_of(icon);
    };
    if (std::none_of(identities.begin(), identities.end(), shaped)) return nullptr;
    const std::string digest = mag::sha256_hex(texture.bytes, texture.span);
    for (const auto& icon : identities)
        if (shaped(icon) && digest == icon.sha256) return &icon;
    return nullptr;
}

std::optional<MagPromptIconLabels> mag_game_prompts_icon_labels(const MagPromptIconIdentity& icon, const MagGamePromptSources& sources) {
    MagPromptIconLabels labels;
    if (icon.use == MagPromptIconUse::LeftRight) {
        labels[2] = mag_game_prompts_button_key(MagPadButton::Left, sources);
        labels[3] = mag_game_prompts_button_key(MagPadButton::Right, sources);
        if (labels[2].empty() || labels[3].empty()) return std::nullopt;
        return labels;
    }
    labels[0] = icon.use == MagPromptIconUse::OnFoot && icon.action.empty() ? mag_game_prompts_gameplay_key(icon.button, sources)
                                                                            : mag_game_prompts_picture_key(icon.button, icon.action, sources);
    if (labels[0].empty()) return std::nullopt;
    return labels;
}

std::vector<uint8_t> mag_game_prompts_icon_picture(const MagPromptIconIdentity& icon, const MagPromptIconLabels& labels) {
    const auto width = float(icon.width), height = float(icon.height);
    MagPromptMesh mesh;
    if (icon.use == MagPromptIconUse::LeftRight) {
        mesh = mag_prompt_art_pad(labels, {width, height, 1});
    } else {
        // In a wide picture the key is as wide as its name needs, in the middle.
        const float needed = labels[0].size() < 2 ? 1.25f : 0.55f * float(labels[0].size()) + 0.6f;
        const float key = width <= height * 1.5f ? width : std::min(width, std::round(height * needed / 2) * 2);
        mesh = mag_prompt_art_key(labels[0], {key, height, 1});
        for (auto& vertex : mesh.vertices) vertex.x += (width - key) / 2;
    }
    auto bytes = mag_prompt_image_dxt5(mag_prompt_image_flipped(mag_prompt_image(mesh, icon.width, icon.height)));
    if (bytes.size() != span_of(icon)) bytes.clear();
    return bytes;
}

MagGamePromptIcons::MagGamePromptIcons(MagPromptIconSources sources, std::vector<MagPromptIconIdentity> identities)
    : sources_(std::move(sources)), identities_(std::move(identities)), labels_(identities_.size()), shown_(identities_.size()) {}

bool MagGamePromptIcons::refresh() {
    const bool keys = sources_.keyboard && sources_.keyboard();
    std::vector<std::optional<MagPromptIconLabels>> labels(identities_.size());
    if (keys && sources_.labels)
        for (size_t i = 0; i < identities_.size(); ++i) labels[i] = sources_.labels(identities_[i]);
    std::lock_guard guard(lock_);
    if (keys == keys_ && labels == labels_) return false;
    keys_ = keys;
    labels_ = std::move(labels);
    for (size_t i = 0; i < identities_.size(); ++i) {
        shown_[i] = nullptr;
        if (!labels_[i]) continue;
        auto [entry, made] = pictures_.try_emplace({i, *labels_[i]});
        if (made) entry->second = mag_game_prompts_icon_picture(identities_[i], *labels_[i]);
        if (!entry->second.empty()) shown_[i] = &entry->second;
    }
    return true;
}

bool MagGamePromptIcons::showing_keys() const {
    std::lock_guard guard(lock_);
    return keys_;
}

bool MagGamePromptIcons::answer(const MagPromptTexture& texture, const uint8_t** replacement) {
    const auto* icon = mag_game_prompts_icon(texture, identities_);
    if (!icon) return false;
    if (replacement) {
        std::lock_guard guard(lock_);
        const auto* picture = shown_[size_t(icon - identities_.data())];
        *replacement = keys_ && picture ? picture->data() : nullptr;
    }
    return true;
}
