#pragma once
/* When a controller's stick counts as a press for the device in use (docs/native-controls.md, 12.2).
 * A new push does: from rest to past half way. A stick that stays out, such as a worn one that no
 * longer centres, counts once and not again until it has come back, so it cannot keep taking the
 * prompts from the keyboard. The two sticks are told apart, and a stick already out in a connection's
 * first reading is only noted. Both input engines keep one, under their own lock. */
#include "player_controls.h"
#include <algorithm>
#include <array>
#include <cmath>
#include <optional>

namespace mag {
class StickPush {
public:
    // A reading of a connected controller, normalized; true for a new push.
    bool read(const ControllerAxes& axes) {
        const std::array<double, 2> travel{std::max(std::abs(axes.move_x), std::abs(axes.move_y)),
                                           std::max(std::abs(axes.look_x), std::abs(axes.look_y))};
        const bool first = !out_;
        if (first) out_.emplace();
        bool pushed = false;
        for (size_t stick = 0; stick < travel.size(); ++stick) {
            bool& out = (*out_)[stick];
            if (!out && travel[stick] > Out) out = true, pushed |= !first;
            else if (out && travel[stick] <= Back) out = false;
        }
        return pushed;
    }
    void disconnected() { out_.reset(); }

private:
    // The gap keeps a stick that trembles about half way from counting again and again.
    static constexpr double Out = 0.5, Back = 0.4;
    std::optional<std::array<bool, 2>> out_;
};
}
