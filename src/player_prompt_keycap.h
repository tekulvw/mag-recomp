#pragma once
/* Key cap images for button prompts that a game movie draws as a picture (docs/native-controls.md,
 * section 12.5). The picture is our own: a rounded key outline with the key's label in a 5x7 pixel
 * font authored for this file, white on transparent, rendered at any size with box-filtered
 * edges. Encoders turn it into the block-compressed or plain layouts textures use. Nothing here
 * reads or derives from game data. */
#include <array>
#include <cstdint>
#include <string>
#include <string_view>
#include <vector>

struct MagKeycapImage {
    uint32_t width = 0, height = 0;
    std::vector<uint8_t> alpha;  // one coverage byte per pixel, row-major; the colour is white
};

// The key cap for a label (upper-case ASCII letters, digits, a few symbols; the arrows are the
// labels "UP", "DOWN", "LEFT" and "RIGHT"). Unknown characters draw as a small box. Returns an
// empty image for a zero size.
MagKeycapImage mag_prompt_keycap(std::string_view label, uint32_t width, uint32_t height);

// The font's 5x7 cells for one character: a byte per row from the top, bit 4 the left column.
const std::array<uint8_t, 7>& mag_prompt_keycap_glyph(char);
// What a key of this width-to-height ratio (inside its outline) writes for a label: the name in full
// where there is room, otherwise a short form, arrows and the Return and Shift signs as one glyph.
std::string mag_prompt_keycap_text(std::string_view label, float aspect);

// Encodings. Block formats need width and height that are multiples of 4; otherwise they return
// an empty vector. All are little-endian as stored in textures and DDS files.
std::vector<uint8_t> mag_prompt_keycap_bgra(const MagKeycapImage&);  // B, G, R, A per pixel
std::vector<uint8_t> mag_prompt_keycap_dxt1(const MagKeycapImage&);  // 1-bit alpha (cut at half)
std::vector<uint8_t> mag_prompt_keycap_dxt5(const MagKeycapImage&);  // interpolated alpha
