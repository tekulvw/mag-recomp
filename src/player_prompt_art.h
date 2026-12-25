#pragma once
/* Key and mouse pictures as triangles, for prompts a game movie draws as filled shapes
 * (docs/native-controls.md, section 12.7). The art is our own: a white rounded key outline on a
 * near-black body with the key's name (player_prompt_lettering.h), an arrowhead, or the mark of the
 * Space, Return or Shift key; a mouse with the button or wheel picked out for mouse controls; four keys
 * in a cross for the D-pad. Edges fade over one `fringe`, and no stroke is thinner than that, so a
 * picture is smooth and clear at any size. Nothing here reads or derives from game data. */
#include <array>
#include <cstdint>
#include <string>
#include <string_view>
#include <vector>

struct MagPromptVertex {
    float x = 0, y = 0;
    uint8_t shade = 255, alpha = 255;  // a grey level (the pictures have no hue) and its coverage
};
struct MagPromptMesh {
    std::vector<MagPromptVertex> vertices;
    std::vector<uint16_t> indices;  // three a triangle, drawn in order
    bool empty() const { return indices.empty(); }
};

struct MagPromptArtBox {
    float width = 0, height = 0;  // the picture fills [0, width] x [0, height], y down
    float fringe = 0;             // how far an edge fades, in the same units: about one screen pixel
    bool cover = false;           // the body fills the corners too, to hide a square box behind it
};

// A key cap or mouse for a label (player_prompt_labels.h). An empty label draws the empty key; a name
// that does not fit is shortened.
MagPromptMesh mag_prompt_art_key(std::string_view label, const MagPromptArtBox&);
// Keys where a D-pad's directions are, in the order up, down, left, right. With only left and right
// labelled, the two stand at the ends of the box.
MagPromptMesh mag_prompt_art_pad(const std::array<std::string, 4>& labels, const MagPromptArtBox&);
