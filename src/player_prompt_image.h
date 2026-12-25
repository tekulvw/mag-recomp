#pragma once
/* Prompt art (player_prompt_art.h) as a small picture, for prompts a game movie draws from a texture
 * (docs/native-controls.md, section 12.5): greys with coverage, and the block-compressed layout those
 * textures use. */
#include "player_prompt_art.h"
#include <cstdint>
#include <vector>

struct MagPromptImage {
    uint32_t width = 0, height = 0;
    std::vector<uint8_t> shade, alpha;  // a byte each per pixel, row-major from the top; not premultiplied
};
// The mesh over nothing, one unit a pixel. Empty for a zero or huge size.
MagPromptImage mag_prompt_image(const MagPromptMesh&, uint32_t width, uint32_t height);
// Rows from the bottom up, as the game stores its icons.
MagPromptImage mag_prompt_image_flipped(MagPromptImage);
// DXT5 blocks, little-endian. Empty unless width and height are multiples of 4.
std::vector<uint8_t> mag_prompt_image_dxt5(const MagPromptImage&);
