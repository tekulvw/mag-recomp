#pragma once
// A reference rasteriser for prompt art (4x4 samples a pixel, triangles in order): what a GPU draws.
#include "player_prompt_art.h"
#include <algorithm>
#include <cmath>
#include <vector>
struct MagPromptArtRaster {
    int width = 0, height = 0;
    std::vector<float> shade, alpha;  // premultiplied grey (0..1) and coverage per sample
    static constexpr int S = 4;
    MagPromptArtRaster(const MagPromptMesh& mesh, int w, int h, float scale = 1) : width(w), height(h) {
        shade.assign(size_t(w * h * S * S), 0), alpha = shade;
        const int W = w * S, H = h * S;
        for (size_t t = 0; t + 2 < mesh.indices.size(); t += 3) {
            const auto &a = mesh.vertices[mesh.indices[t]], &b = mesh.vertices[mesh.indices[t + 1]], &c = mesh.vertices[mesh.indices[t + 2]];
            const float k = scale * S, ax = a.x * k, ay = a.y * k, bx = b.x * k, by = b.y * k, cx = c.x * k, cy = c.y * k;
            const float area = (bx - ax) * (cy - ay) - (cx - ax) * (by - ay);
            if (std::fabs(area) < 1e-9f) continue;
            const int x0 = std::max(0, int(std::floor(std::min({ax, bx, cx})))), x1 = std::min(W - 1, int(std::ceil(std::max({ax, bx, cx}))));
            const int y0 = std::max(0, int(std::floor(std::min({ay, by, cy})))), y1 = std::min(H - 1, int(std::ceil(std::max({ay, by, cy}))));
            for (int y = y0; y <= y1; ++y)
                for (int x = x0; x <= x1; ++x) {
                    const float px = float(x) + 0.5f, py = float(y) + 0.5f;
                    const float u = ((bx - px) * (cy - py) - (cx - px) * (by - py)) / area;
                    const float v = ((cx - px) * (ay - py) - (ax - px) * (cy - py)) / area, q = 1 - u - v;
                    if (u < 0 || v < 0 || q <= 0) continue;
                    const float f = (u * a.alpha + v * b.alpha + q * c.alpha) / 255, g = (u * a.shade + v * b.shade + q * c.shade) / 255;
                    const size_t i = size_t(y * W + x);
                    shade[i] = shade[i] * (1 - f) + g * f, alpha[i] = alpha[i] * (1 - f) + f;
                }
        }
    }
    // One pixel over a background grey: {result, coverage}.
    float over(int x, int y, float background, float* coverage = nullptr) const {
        float s = 0, a = 0;
        for (int j = 0; j < S; ++j)
            for (int i = 0; i < S; ++i) {
                const size_t k = size_t((y * S + j) * width * S + x * S + i);
                s += shade[k], a += alpha[k];
            }
        if (coverage) *coverage = a / (S * S);
        return (s + background * (S * S - a)) / (S * S);
    }
};
