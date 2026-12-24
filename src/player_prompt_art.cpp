#include "player_prompt_art.h"
#include "player_prompt_keycap.h"
#include <algorithm>
#include <cmath>
#include <numbers>
#include <utility>

namespace {
constexpr uint8_t White = 255, Body = 22;
struct Point { float x, y; };

class Pen {
    MagPromptMesh& mesh_;
    float ox_, oy_, fringe_;
    uint16_t add(float x, float y, uint8_t shade, uint8_t alpha) {
        mesh_.vertices.push_back({x + ox_, y + oy_, shade, alpha});
        return uint16_t(mesh_.vertices.size() - 1);
    }
    void quad(uint16_t a, uint16_t b, uint16_t c, uint16_t d) {
        mesh_.indices.insert(mesh_.indices.end(), {a, b, c, a, c, d});
    }
public:
    Pen(MagPromptMesh& mesh, float ox, float oy, float fringe) : mesh_(mesh), ox_(ox), oy_(oy), fringe_(fringe) {}

    // A closed convex outline, clockwise on screen. Each point's offset direction is the mean of its
    // two edges' outward normals, long enough to keep the offset edges parallel.
    static std::vector<Point> normals(const std::vector<Point>& p) {
        std::vector<Point> out(p.size());
        for (size_t i = 0; i < p.size(); ++i) {
            const Point a = p[(i + p.size() - 1) % p.size()], b = p[i], c = p[(i + 1) % p.size()];
            auto normal = [](Point from, Point to) {
                const float dx = to.x - from.x, dy = to.y - from.y, length = std::max(std::hypot(dx, dy), 1e-6f);
                return Point{dy / length, -dx / length};
            };
            const Point m = normal(a, b), n = normal(b, c);
            const float x = m.x + n.x, y = m.y + n.y, dot = std::max((x * m.x + y * m.y), 0.5f);
            out[i] = {x / dot, y / dot};
        }
        return out;
    }
    // Bands along an outline: consecutive (offset, alpha) pairs are joined by a strip.
    template <size_t N>
    void bands(const std::vector<Point>& p, const std::array<std::pair<float, uint8_t>, N>& steps, uint8_t shade) {
        const auto n = normals(p);
        const auto base = uint16_t(mesh_.vertices.size());
        for (size_t i = 0; i < p.size(); ++i)
            for (const auto& [offset, alpha] : steps) add(p[i].x + n[i].x * offset, p[i].y + n[i].y * offset, shade, alpha);
        for (size_t i = 0; i < p.size(); ++i) {
            const size_t j = (i + 1) % p.size();
            for (size_t k = 0; k + 1 < N; ++k)
                quad(uint16_t(base + i * N + k), uint16_t(base + j * N + k), uint16_t(base + j * N + k + 1), uint16_t(base + i * N + k + 1));
        }
    }
    void fill(const std::vector<Point>& p, uint8_t shade) {
        const auto first = uint16_t(mesh_.vertices.size());
        bands<2>(p, {{{fringe_ / 2, 0}, {-fringe_ / 2, 255}}}, shade);
        for (size_t i = 1; i + 1 < p.size(); ++i)
            mesh_.indices.insert(mesh_.indices.end(), {uint16_t(first + 1), uint16_t(first + i * 2 + 1), uint16_t(first + i * 2 + 3)});
    }
    void stroke(const std::vector<Point>& p, float width) {
        const float solid = std::max(width - fringe_, 0.0f) / 2, faded = solid + fringe_;
        bands<4>(p, {{{faded, 0}, {solid, 255}, {-solid, 255}, {-faded, 0}}}, White);
    }
    // One row's run of glyph cells; `up` and `down` say whether the sides face an empty cell.
    void cells(float x0, float x1, float y0, float y1, bool left, bool right, bool up, bool down) {
        const float f = fringe_ / 2;
        const float ix0 = x0 + (left ? f : 0), ix1 = x1 - (right ? f : 0), iy0 = y0 + (up ? f : 0), iy1 = y1 - (down ? f : 0);
        const uint16_t a = add(ix0, iy0, White, 255), b = add(ix1, iy0, White, 255), c = add(ix1, iy1, White, 255), d = add(ix0, iy1, White, 255);
        quad(a, b, c, d);
        const float ox0 = left ? x0 - f : ix0, ox1 = right ? x1 + f : ix1, oy0 = up ? y0 - f : iy0, oy1 = down ? y1 + f : iy1;
        const uint16_t none = 0xFFFF;
        const uint16_t e = up ? add(ox0, oy0, White, 0) : none, g = up ? add(ox1, oy0, White, 0) : none;
        const uint16_t h = down ? add(ox1, oy1, White, 0) : none, i = down ? add(ox0, oy1, White, 0) : none;
        if (up) quad(e, g, b, a);
        if (down) quad(d, c, h, i);
        if (left) quad(up ? e : add(ox0, iy0, White, 0), a, d, down ? i : add(ox0, iy1, White, 0));
        if (right) quad(b, up ? g : add(ox1, iy0, White, 0), down ? h : add(ox1, iy1, White, 0), c);
    }
};

std::vector<Point> rounded(float x0, float y0, float x1, float y1, float radius) {
    radius = std::min({radius, (x1 - x0) / 2, (y1 - y0) / 2});
    if (radius <= 0) return {{x0, y0}, {x1, y0}, {x1, y1}, {x0, y1}};
    constexpr int steps = 5;
    std::vector<Point> out;
    const Point centres[] = {{x1 - radius, y0 + radius}, {x1 - radius, y1 - radius}, {x0 + radius, y1 - radius}, {x0 + radius, y0 + radius}};
    for (int corner = 0; corner < 4; ++corner)
        for (int i = 0; i <= steps; ++i) {
            const float angle = std::numbers::pi_v<float> / 2 * (float(corner) - 1 + float(i) / steps);
            out.push_back({centres[corner].x + radius * std::cos(angle), centres[corner].y + radius * std::sin(angle)});
        }
    // A radius of half a side makes two corners meet in one point.
    out.erase(std::unique(out.begin(), out.end(), [](Point a, Point b) { return std::hypot(a.x - b.x, a.y - b.y) < 1e-3f; }), out.end());
    while (out.size() > 1 && std::hypot(out.front().x - out.back().x, out.front().y - out.back().y) < 1e-3f) out.pop_back();
    return out;
}

// The text centred in a box, each glyph 5x7 cells with an empty column between glyphs.
void write(Pen& pen, const std::string& text, float x0, float y0, float x1, float y1) {
    if (text.empty()) return;
    const int columns = int(text.size()) * 6 - 1;
    const float cell = std::min((x1 - x0) / float(columns), (y1 - y0) / 7);
    if (cell <= 0) return;
    const float left = (x0 + x1 - float(columns) * cell) / 2, top = (y0 + y1 - 7 * cell) / 2;
    auto on = [&](int column, int row) {
        if (column < 0 || column >= columns || row < 0 || row > 6 || column % 6 == 5) return false;
        return (mag_prompt_keycap_glyph(text[size_t(column / 6)])[size_t(row)] & (0x10 >> (column % 6))) != 0;
    };
    for (int row = 0; row < 7; ++row)
        for (int column = 0; column < columns;) {
            if (!on(column, row)) { ++column; continue; }
            const bool up = !on(column, row - 1), down = !on(column, row + 1);
            int end = column + 1;
            while (on(end, row) && up == !on(end, row - 1) && down == !on(end, row + 1)) ++end;
            pen.cells(left + float(column) * cell, left + float(end) * cell, top + float(row) * cell, top + float(row + 1) * cell,
                      !on(column - 1, row), !on(end, row), up, down);
            column = end;
        }
}

// Mouse controls get a mouse, not a key: which part of it is picked out, and what its body says.
struct Mouse { int button = -1; bool wheel = false; std::string text; };
bool mouse_for(std::string_view label, Mouse& mouse) {
    if (label == "LMB") mouse.button = 0;
    else if (label == "RMB") mouse.button = 1;
    else if (label == "MMB") mouse.wheel = true;
    else if (label == "WHEEL UP") mouse.wheel = true, mouse.text = "\x01";
    else if (label == "WHEEL DN") mouse.wheel = true, mouse.text = "\x02";
    else if (label.size() == 2 && label[0] == 'M' && label[1] >= '4' && label[1] <= '9') mouse.text = std::string(1, label[1]);
    else return false;
    return true;
}

void draw_mouse(Pen& pen, const Mouse& mouse, float w, float h, float fringe) {
    const float side = std::min(w, h), stroke = std::max(fringe * 1.2f, side / 14), inset = stroke / 2 + side / 40;
    const float height = h - 2 * inset, width = std::min(height * 0.72f, w - 2 * inset);
    const float x0 = (w - width) / 2, x1 = x0 + width, y0 = inset, y1 = y0 + height, middle = (x0 + x1) / 2;
    const float split = y0 + height * 0.44f, radius = width * 0.46f;
    const auto outline = rounded(x0, y0, x1, y1, radius);
    pen.fill(outline, Body);
    if (mouse.button >= 0) {
        // The outline's top corner on that side, closed along the split and the middle.
        std::vector<Point> button;
        if (mouse.button == 0) button = {{middle, y0}, {middle, split}, {x0, split}};
        else button = {{x1, split}, {middle, split}, {middle, y0}};
        for (const Point p : outline)
            if (p.y < split - radius * 0.02f && (mouse.button == 0 ? p.x < middle - 1e-3f : p.x > middle + 1e-3f)) button.push_back(p);
        pen.fill(button, White);
    }
    pen.stroke(outline, stroke);
    const float line = stroke * 0.7f;
    pen.fill({{x0, split - line / 2}, {x1, split - line / 2}, {x1, split + line / 2}, {x0, split + line / 2}}, White);
    if (mouse.wheel) {
        const float half = width * 0.15f;
        pen.fill(rounded(middle - half, y0 + height * 0.1f, middle + half, split - height * 0.07f, half), White);
    } else {
        pen.fill({{middle - line / 2, y0}, {middle + line / 2, y0}, {middle + line / 2, split}, {middle - line / 2, split}}, White);
    }
    if (!mouse.text.empty())
        write(pen, mouse.text, x0 + width * 0.18f, split + height * 0.09f, x1 - width * 0.18f, y1 - height * 0.09f);
}

void draw_key(MagPromptMesh& mesh, std::string_view label, float ox, float oy, const MagPromptArtBox& box) {
    const float w = box.width, h = box.height, side = std::min(w, h);
    if (side <= 0) return;
    const float fringe = std::clamp(box.fringe, side / 400, side / 16);
    Pen pen(mesh, ox, oy, fringe);
    // The outline and label measures of mag_prompt_keycap.
    const float stroke = std::max(fringe, side / 12), inset = stroke / 2 + side / 24, radius = side / 5;
    if (box.cover) pen.fill({{0, 0}, {w, 0}, {w, h}, {0, h}}, Body);
    if (Mouse mouse; mouse_for(label, mouse)) return draw_mouse(pen, mouse, w, h, fringe);
    if (!box.cover) pen.fill(rounded(0, 0, w, h, radius + inset), Body);
    pen.stroke(rounded(inset, inset, w - inset, h - inset, radius), stroke);
    const float margin = inset + stroke + side / 16;
    write(pen, mag_prompt_keycap_text(label, (w - 2 * margin) / std::max(h - 2 * margin, 1e-6f)), margin, margin, w - margin, h - margin);
}
}  // namespace

MagPromptMesh mag_prompt_art_key(std::string_view label, const MagPromptArtBox& box) {
    MagPromptMesh mesh;
    draw_key(mesh, label, 0, 0, box);
    return mesh;
}

MagPromptMesh mag_prompt_art_pad(const std::array<std::string, 4>& labels, const MagPromptArtBox& box) {
    MagPromptMesh mesh;
    const float w = box.width, h = box.height;
    const bool pair = labels[0].empty() && labels[1].empty();
    const float key = pair ? std::min(h, w * 0.46f) : std::min(w, h) * 0.37f;
    const Point corners[] = {{(w - key) / 2, 0}, {(w - key) / 2, h - key}, {0, (h - key) / 2}, {w - key, (h - key) / 2}};
    if (key <= 0) return mesh;
    for (size_t i = pair ? 2 : 0; i < 4; ++i)
        draw_key(mesh, labels[i], corners[i].x, corners[i].y, {key, key, box.fringe, false});
    return mesh;
}
