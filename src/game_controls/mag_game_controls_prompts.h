#pragma once
/* Keyboard and mouse button prompts (docs/native-controls.md, section 12). The game's UI text
 * carries [Name] placeholders that its movies draw as PlayStation button icons. While the player
 * uses keyboard and mouse, the text handed to a movie has each placeholder the controls can name
 * replaced by the bound key, drawn by the movie in the game's own font. Controller players keep
 * the game's text and icons. */
#include "mag_game_controls_adapter.h"
#include "mag_game_controls_catalog.h"
#include "player_controls.h"
#include <array>
#include <cstdint>
#include <functional>
#include <memory>
#include <optional>
#include <span>
#include <string>
#include <string_view>
#include <vector>

// What a prompt decision reads. The runtime fills it from the input engine; tests fill it directly.
struct MagGamePromptSources {
    std::function<mag::InputDevice()> last_device;
    std::function<mag::InputPolicy()> policy;  // the profile mode
    std::function<std::vector<mag::ControlBinding>(mag::ActionId, mag::InputContext)> bindings;
    std::function<std::string(mag::PhysicalControl)> label;
    // Whether the SDK keyboard pad serves menu buttons now (not muted, section 8.2).
    std::function<bool()> keyboard_pad_live;
    // Whether the adapter answers a system button (Start, Select, the D-pad; by pad channel) in the menus
    // from the profile's keys (section 12.6). Its keyboard pad key may then do nothing; otherwise only
    // that one works.
    std::function<bool(unsigned channel)> system_button_bound;
    // The action the game's active controller layout puts on a button on foot (section 12.6); nothing
    // before the game's own controls have been read.
    std::function<std::optional<mag::ActionId>(MagPadButton)> layout;
    // Whether a HUD element reads this button (by pad channel) from the key of its layout action now, on foot
    // (section 12.6): the tactical menu's shoulder buttons.
    std::function<bool(unsigned channel)> element_button;
    // Advances with every change of the profile the bindings come from.
    std::function<uint64_t()> revision;
    // Optional diagnostics (MAG_GAME_CONTROLS_TRACE=1): one line per text that holds a placeholder.
    std::function<void(const std::string&)> trace;
};

// True when prompts should name keyboard and mouse controls (section 12.2).
bool mag_game_prompts_keyboard(const MagGamePromptSources&);
// The label for one placeholder name ("Action" for "[Action]"), or empty to keep the game's icon.
std::string mag_game_prompts_label(std::string_view name, const MagGamePromptSources&);
// Whether the picture a movie puts in a placeholder's place already becomes a drawn key that is right
// (section 12.3), so the placeholder stays. `text` is the id of the text that holds it, 0 when unknown:
// it tells a prompt of the HUD, read while playing, from a text a menu shows.
bool mag_game_prompts_picture_right(std::string_view name, uint32_t text, const MagGamePromptSources&);
// The text with every other resolvable placeholder replaced by "(LABEL)"; nothing when no placeholder
// changed. Does not check the device.
std::optional<std::string> mag_game_prompts_rewrite(std::string_view text, uint32_t id, const MagGamePromptSources&);
// The key that presses a pad button now (section 12.6): in a menu (keyboard pad live) the keyboard
// pad's key for it; on foot the first keyboard or mouse binding of the action the game's active
// controller layout puts on that button. Empty when there is none, or the layout is not known yet: a
// wrong key is worse than the game's own prompt.
std::string mag_game_prompts_button_key(MagPadButton, const MagGamePromptSources&);
// The on-foot key of a button whatever the context, for a picture that only explains on-foot controls.
// Empty until the active layout is known.
std::string mag_game_prompts_gameplay_key(MagPadButton, const MagGamePromptSources&);
// The on-foot key of a shoulder button drawn by a movie: only while a HUD element reads the button from it.
std::string mag_game_prompts_element_key(MagPadButton, const MagGamePromptSources&);
// The active layout, as the adapter reads it from the player's handler: the on-foot action on each pad
// channel (0 where none, section 7.4). Any thread.
constexpr size_t MagGamePromptChannels = 16;
void mag_game_prompts_set_layout(std::span<const mag::ActionId, MagGamePromptChannels>);
std::optional<mag::ActionId> mag_game_prompts_layout(MagPadButton);
// The key a button's picture stands for now (section 12.5): the key bound to `action` (a placeholder
// name) for a picture the game draws for that action alone, otherwise the button's key.
std::string mag_game_prompts_picture_key(MagPadButton, std::string_view action, const MagGamePromptSources&);

// Everything a picture's label is read from but the host's keyboard layout (section 12.5). Equal inputs give
// equal labels, so the labels need not be read again.
struct MagGamePromptInputs {
    bool keyboard = false;  // the rest stays empty without: every picture is then the game's
    bool pad_live = false;
    uint32_t system_buttons = 0, element_buttons = 0;  // by pad channel
    uint64_t revision = 0;
    std::array<std::optional<mag::ActionId>, MagGamePromptChannels> layout{};
    bool operator==(const MagGamePromptInputs&) const = default;
};
MagGamePromptInputs mag_game_prompts_inputs(const MagGamePromptSources&);
// When to read the pictures' labels again. The renderer's thread asks every time it wakes, some fifteen times
// a picture, and reading them all takes too long for that. One thread.
class MagGamePromptWatch {
public:
    // The labels are read again this long after the last time even if nothing changed: a change of the host's
    // keyboard layout, which not every host reports, shows after that at most.
    static constexpr uint64_t AgainNs = 250'000'000;
    // Whether to read them now. `inputs` were taken before, so a change during the reading is seen at the next call.
    bool due(const MagGamePromptInputs& inputs, uint64_t now_ns) {
        if (seen_ && *seen_ == inputs && now_ns - read_ns_ < AgainNs) return false;
        seen_ = inputs, read_ns_ = now_ns;
        return true;
    }
    // The labels read last could not be taken over: the next call is due.
    void retry() { seen_.reset(); }
private:
    std::optional<MagGamePromptInputs> seen_;
    uint64_t read_ns_ = 0;
};

// The kind of a plain UTF-8 string in the seam's value record (section 12.1). Any other kind, one
// with further bits included, is left alone.
constexpr uint32_t MagGamePromptStringKind = 4;
// The scratch ring the rewritten texts live in: slots of this size, NUL included.
constexpr uint32_t MagGamePromptSlotSize = 1024, MagGamePromptSlots = 16;

// The seam handler. At PromptText r3 is the value record: PromptText swaps the record's string for
// the rewritten text in the scratch ring, PromptTextDone puts the game's pointer back.
class MagGamePrompts {
    struct State;
    std::unique_ptr<State> state_;
public:
    // `scratch` is the guest address of MagGamePromptSlots * MagGamePromptSlotSize writable bytes.
    MagGamePrompts(MagGameControlsMemory, uint32_t scratch, MagGamePromptSources);
    ~MagGamePrompts();
    MagGamePrompts(const MagGamePrompts&) = delete;
    MagGamePrompts& operator=(const MagGamePrompts&) = delete;
    // Handles PromptText and PromptTextDone; other events are ignored. Never skips game code.
    void dispatch(MagControlsHook, MagGameControlsCpu) noexcept;
    uint64_t rewritten() const noexcept;  // texts changed so far
    uint64_t failures() const noexcept;   // reads or writes that failed
};
