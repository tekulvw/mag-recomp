#pragma once
/* Picture prompts (docs/native-controls.md, section 12.5). Some prompts are pictures a movie takes from
 * a texture (the face-button icons beside "DELETE", "REWARDS", a tutorial hint...), so no text reaches
 * them. While the player uses keyboard and mouse, the renderer decodes our own key or mouse button
 * (player_prompt_art.h), for the control that does the picture's job now, in place of the game's
 * texture. Guest memory is never written; controller players keep the game's pictures. */
#include "mag_game_controls_prompts.h"
#include <array>
#include <cstdint>
#include <functional>
#include <map>
#include <mutex>
#include <optional>
#include <string>
#include <utility>
#include <vector>

// A guest texture as the renderer describes it (the fields the decision needs).
struct MagPromptTexture {
    uint32_t format = 0, width = 0, height = 0, levels = 0, pitch = 0, span = 0;
    const uint8_t* bytes = nullptr;
};

enum class MagPromptIconUse {
    Button,    // the button, whatever it does now
    OnFoot,    // the button in a text about on-foot controls, shown in menus too
    LeftRight  // the D-pad's left and right side by side
};
// A known picture: the SHA-256 (lower-case hex) of its texture bytes, the button it depicts and its
// size. A picture the game draws for one action alone also names that action's placeholder: its key is
// that action's, not the button's.
struct MagPromptIconIdentity {
    std::string sha256;
    MagPadButton button;
    std::string action{};
    MagPromptIconUse use = MagPromptIconUse::Button;
    uint32_t width = 24, height = 24;
};
// The game's button pictures: one level, linear DXT5, rows next to each other (section 12.5).
const std::vector<MagPromptIconIdentity>& mag_game_prompts_icon_identities();

// The identity a texture has, from its layout and bytes; null for any other texture.
const MagPromptIconIdentity* mag_game_prompts_icon(const MagPromptTexture&, const std::vector<MagPromptIconIdentity>&);

// The keys a picture shows now: up, down, left, right for LeftRight, otherwise one key in the first
// place. Nothing when a key is missing: the game's picture stays.
using MagPromptIconLabels = std::array<std::string, 4>;
std::optional<MagPromptIconLabels> mag_game_prompts_icon_labels(const MagPromptIconIdentity&, const MagGamePromptSources&);
// Our picture for those keys as texture bytes of the identity's size, rows from the bottom up.
std::vector<uint8_t> mag_game_prompts_icon_picture(const MagPromptIconIdentity&, const MagPromptIconLabels&);

struct MagPromptIconSources {
    std::function<bool()> keyboard;  // prompts are for keyboard and mouse (section 12.2)
    std::function<std::optional<MagPromptIconLabels>(const MagPromptIconIdentity&)> labels;
};

class MagGamePromptIcons {
public:
    explicit MagGamePromptIcons(MagPromptIconSources,
                                std::vector<MagPromptIconIdentity> = mag_game_prompts_icon_identities());
    // Renderer question for one texture: whether it is a game icon (true) and, when keys are shown,
    // the replacement bytes (same span and layout). Replacement bytes stay valid for the object's
    // lifetime. Any thread.
    bool answer(const MagPromptTexture&, const uint8_t** replacement);
    // Re-reads the sources; true when the pictures to show changed (the renderer must ask again).
    bool refresh();
    bool showing_keys() const;
private:
    MagPromptIconSources sources_;
    std::vector<MagPromptIconIdentity> identities_;
    mutable std::mutex lock_;
    bool keys_ = false;
    std::vector<std::optional<MagPromptIconLabels>> labels_;       // by identity
    std::vector<const std::vector<uint8_t>*> shown_;               // by identity, null: the game's
    // Every picture made so far, by identity and keys; never erased, so a pointer handed to the
    // renderer outlives any later change.
    std::map<std::pair<size_t, MagPromptIconLabels>, std::vector<uint8_t>> pictures_;
};
