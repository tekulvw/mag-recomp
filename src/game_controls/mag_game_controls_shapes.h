#pragma once
/* Prompts a movie draws as filled shapes (docs/native-controls.md, section 12.7): tab boxes, the
 * pause menu's footer, the results screen's Start arrow, the spawn bar's D-pad, a gunner's sight. While
 * the player uses keyboard and mouse, the seam at the movie system's shape drawing recognises such a
 * shape by its outline's identity and draws our own key picture (player_prompt_art.h) in its place,
 * through the movie's own renderer with the shape's matrix and colour transform. The game's movies are
 * never changed; controller players keep the game's pictures. */
#include "mag_game_controls_adapter.h"
#include "mag_game_controls_catalog.h"
#include "mag_game_controls_prompts.h"
#include <array>
#include <atomic>
#include <cstdint>
#include <functional>
#include <memory>
#include <optional>
#include <span>
#include <string>
#include <vector>

// What our picture does with a recognised shape.
enum class MagPromptShapeRole : uint8_t {
    Key,     // the shape is the whole picture: the key takes its place
    Cover,   // the shape is the lettering over a box or stick drawn before it: the key covers both
    Blank,   // the movie writes `letter` over the shape: an empty key, only while that is the key
    Beside,  // the lettering beside a shape that already carries the key: not drawn
    Pad,     // a D-pad with left and right lit: the two keys
};
// Left, top, right, bottom in twips.
using MagPromptShapeRect = std::array<int16_t, 4>;
// A known shape: its bounds, and the size and SHA-256 (lower-case hex) of its outline data, which do not
// depend on where, how large or in which colour a movie draws it (section 12.7).
struct MagPromptShapeIdentity {
    MagPromptShapeRect bounds;
    uint16_t size;
    std::string sha256;
    MagPadButton button;
    MagPromptShapeRole role = MagPromptShapeRole::Key;
    MagPromptShapeRect area{};  // where the key goes, in the shape's own coordinates; all zero: `bounds`
    std::string action{};       // the placeholder of the one action the picture stands for (as in 12.5)
    std::string letter{};
};
const std::vector<MagPromptShapeIdentity>& mag_game_prompts_shape_identities();

// The labels to draw for a shape now, or nothing to keep the game's: one, or a D-pad's four (up, down,
// left, right). A menu's shape has a key only while the keyboard pad serves the menu.
using MagPromptShapeLabels = std::array<std::string, 4>;
std::optional<MagPromptShapeLabels> mag_game_prompts_shape_labels(const MagPromptShapeIdentity&, const MagGamePromptSources&);

struct MagPromptShapeSources {
    std::function<bool()> keyboard;  // prompts are for keyboard and mouse (section 12.2)
    std::function<std::optional<MagPromptShapeLabels>(const MagPromptShapeIdentity&)> labels;
};
// Calls a guest function: its code address, table of contents and integer arguments.
struct MagPromptGuestCall {
    void* user{};
    void (*call)(void* user, uint32_t code, uint32_t toc, std::span<const uint32_t> arguments){};
};
// The renderer's cache as the keys drawn last saw it, in bytes.
struct MagPromptShapeCache {
    uint64_t uploads = 0;                                  // copies of pictures into the cache
    uint32_t used = 0, room = 0, least_room = UINT32_MAX;  // by keys at the last copy; free now; free at the least
};

class MagGamePromptShapes {
    struct State;
    std::unique_ptr<State> state_;
    std::atomic<bool> keys_{false};
public:
    // `scratch` is the guest address of ScratchSize writable bytes.
    static constexpr uint32_t ScratchSize = 0x8000;
    MagGamePromptShapes(MagGameControlsMemory, uint32_t scratch, MagPromptShapeSources,
                        std::vector<MagPromptShapeIdentity> = mag_game_prompts_shape_identities());
    ~MagGamePromptShapes();
    MagGamePromptShapes(const MagGamePromptShapes&) = delete;
    MagGamePromptShapes& operator=(const MagGamePromptShapes&) = delete;
    // Re-reads the sources (MagGamePromptWatch says when); true when the pictures to show changed. Never waits:
    // sets `busy` and changes nothing while a picture is being drawn, and has to be called again.
    bool refresh(bool* busy = nullptr);
    bool showing_keys() const noexcept { return keys_.load(std::memory_order_acquire); }
    // The seam: r3 the shape, r4 the draw parameters. True when our picture was drawn and the game must
    // not draw the shape; false leaves the shape to the game, with nothing drawn or changed. An error once
    // the renderer has been called counts as drawn: the game must not draw over it. Any thread.
    bool draw(uint32_t shape, uint32_t parameters, const MagPromptGuestCall&) noexcept;
    uint64_t drawn() const noexcept;     // key pictures drawn
    MagPromptShapeCache cache() const noexcept;
    uint64_t failures() const noexcept;  // recognised shapes left to the game after an error
};
