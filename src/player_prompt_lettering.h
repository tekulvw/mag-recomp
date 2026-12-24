#pragma once
/* Letters for key pictures (player_prompt_art.h): a narrow sans alphabet as strokes, drawn for this file.
 * A glyph is a few lines whose middles run through a cell one cap height tall; whoever draws it chooses
 * the stroke's width, so a small or narrow word keeps the same clear strokes. Printable ASCII, with
 * small letters drawn as capitals. No font file or game glyph is used. */
#include <vector>

struct MagPromptPoint { float x = 0, y = 0; };
struct MagPromptStroke {
    std::vector<MagPromptPoint> points;  // x from 0 to 1 across the glyph, y from 0 (cap line) to 1 (base line)
    bool closed = false;
};
struct MagPromptGlyph {
    float width = 0;  // between the outer strokes' middles, in cap heights
    std::vector<MagPromptStroke> strokes;
};
// A character without a glyph draws as an empty box.
const MagPromptGlyph& mag_prompt_glyph(char);
