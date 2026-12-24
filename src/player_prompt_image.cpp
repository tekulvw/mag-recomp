#include "player_prompt_image.h"
#include <algorithm>
#include <array>
#include <cmath>

MagPromptImage mag_prompt_image(const MagPromptMesh& mesh, uint32_t width, uint32_t height) {
    MagPromptImage image;
    if (!width || !height || width > 1024 || height > 1024) return image;
    image.width = width, image.height = height;
    constexpr int samples = 4;  // each way per pixel
    const int columns = int(width) * samples, rows = int(height) * samples;
    struct Ink { float shade = 0, alpha = 0; };  // premultiplied
    std::vector<Ink> ink(size_t(columns) * size_t(rows));
    for (size_t t = 0; t + 2 < mesh.indices.size(); t += 3) {
        const auto &a = mesh.vertices[mesh.indices[t]], &b = mesh.vertices[mesh.indices[t + 1]], &c = mesh.vertices[mesh.indices[t + 2]];
        const float area = (b.x - a.x) * (c.y - a.y) - (c.x - a.x) * (b.y - a.y);
        if (std::fabs(area) < 1e-9f) continue;
        const auto first = [](float v) { return std::max(0, int(std::floor(v * samples))); };
        const auto last = [](float v, int limit) { return std::min(limit - 1, int(std::ceil(v * samples))); };
        const int x1 = last(std::max({a.x, b.x, c.x}), columns), y1 = last(std::max({a.y, b.y, c.y}), rows);
        for (int y = first(std::min({a.y, b.y, c.y})); y <= y1; ++y)
            for (int x = first(std::min({a.x, b.x, c.x})); x <= x1; ++x) {
                const float px = (float(x) + 0.5f) / samples, py = (float(y) + 0.5f) / samples;
                const float u = ((b.x - px) * (c.y - py) - (c.x - px) * (b.y - py)) / area;
                const float v = ((c.x - px) * (a.y - py) - (a.x - px) * (c.y - py)) / area, w = 1 - u - v;
                if (u < 0 || v < 0 || w <= 0) continue;
                const float cover = (u * a.alpha + v * b.alpha + w * c.alpha) / 255, grey = u * a.shade + v * b.shade + w * c.shade;
                auto& at = ink[size_t(y) * size_t(columns) + size_t(x)];
                at.shade = at.shade * (1 - cover) + grey * cover, at.alpha = at.alpha * (1 - cover) + cover;
            }
    }
    for (uint32_t y = 0; y < height; ++y)
        for (uint32_t x = 0; x < width; ++x) {
            Ink sum;
            for (int j = 0; j < samples; ++j)
                for (int i = 0; i < samples; ++i) {
                    const auto& at = ink[(size_t(y) * samples + size_t(j)) * size_t(columns) + size_t(x) * samples + size_t(i)];
                    sum.shade += at.shade, sum.alpha += at.alpha;
                }
            image.shade.push_back(uint8_t(std::lround(sum.alpha > 0 ? std::min(sum.shade / sum.alpha, 255.0f) : 0.0f)));
            image.alpha.push_back(uint8_t(std::lround(sum.alpha * 255 / (samples * samples))));
        }
    return image;
}

MagPromptImage mag_prompt_image_flipped(MagPromptImage image) {
    for (auto* plane : {&image.shade, &image.alpha})
        for (uint32_t y = 0; y < image.height / 2; ++y)
            std::swap_ranges(plane->begin() + ptrdiff_t(y * image.width), plane->begin() + ptrdiff_t((y + 1) * image.width),
                             plane->begin() + ptrdiff_t((image.height - 1 - y) * image.width));
    return image;
}

namespace {
// The nearest of a block's steps between two ends for each of 16 values; `values` lists the steps.
template <size_t N>
uint64_t choose(const std::array<uint8_t, 16>& block, const std::array<int, N>& values, int bits) {
    uint64_t out = 0;
    for (size_t i = 0; i < 16; ++i) {
        size_t best = 0;
        for (size_t k = 1; k < N; ++k)
            if (std::abs(values[k] - block[i]) < std::abs(values[best] - block[i])) best = k;
        out |= uint64_t(best) << (size_t(bits) * i);
    }
    return out;
}
uint16_t grey565(int shade) {
    const int five = (shade * 31 + 127) / 255, six = (shade * 63 + 127) / 255;
    return uint16_t(five << 11 | six << 5 | five);
}
}  // namespace

std::vector<uint8_t> mag_prompt_image_dxt5(const MagPromptImage& image) {
    std::vector<uint8_t> out;
    if (!image.width || !image.height || image.width % 4 || image.height % 4) return out;
    const auto put = [&](uint64_t value, int bytes) { for (int i = 0; i < bytes; ++i) out.push_back(uint8_t(value >> (8 * i))); };
    for (uint32_t by = 0; by < image.height; by += 4)
        for (uint32_t bx = 0; bx < image.width; bx += 4) {
            std::array<uint8_t, 16> shade{}, alpha{};
            uint8_t dark = 255, light = 0;
            for (uint32_t i = 0; i < 16; ++i) {
                const size_t at = size_t(by + i / 4) * image.width + bx + i % 4;
                shade[i] = image.shade[at], alpha[i] = image.alpha[at];
                if (alpha[i]) dark = std::min(dark, shade[i]), light = std::max(light, shade[i]);
            }
            if (dark > light) dark = light = 0;
            // Pixels that do not show take the darkest shade, so they add no light at a filtered edge.
            for (uint32_t i = 0; i < 16; ++i) if (!alpha[i]) shade[i] = dark;
            const int a0 = *std::max_element(alpha.begin(), alpha.end()), a1 = *std::min_element(alpha.begin(), alpha.end());
            put(uint64_t(a0), 1), put(uint64_t(a1), 1);
            std::array<int, 8> steps{a0, a1};
            for (int k = 1; k < 7; ++k) steps[size_t(k) + 1] = ((7 - k) * a0 + k * a1) / 7;
            put(a0 > a1 ? choose(alpha, steps, 3) : 0, 6);
            const uint16_t c0 = grey565(light), c1 = grey565(dark);
            put(c0, 2), put(c1, 2);
            put(c0 > c1 ? choose(shade, std::array<int, 4>{light, dark, (2 * light + dark) / 3, (light + 2 * dark) / 3}, 2) : 0, 4);
        }
    return out;
}
