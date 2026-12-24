#include "player_prompt_art.h"
#include "player_prompt_lettering.h"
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
    // An open line of the given width. Where an end stands on the edge of its cell (`edge`), the ink goes
    // on to the edge of the letter: a line that climbs is cut level there, any other is cut square.
    struct End { bool level = false, square = false; };
    void line(const std::vector<Point>& p, float width, End first, End last) {
        const size_t count = p.size();
        if (count < 2) return;
        const float half = width / 2, solid = std::max(width - fringe_, 0.0f) / 2, faded = solid + fringe_;
        const std::array<std::pair<float, uint8_t>, 4> sides{{{faded, 0}, {solid, 255}, {-solid, 255}, {-faded, 0}}};
        const auto direction = [](Point from, Point to) {
            const float dx = to.x - from.x, dy = to.y - from.y, length = std::max(std::hypot(dx, dy), 1e-6f);
            return Point{dx / length, dy / length};
        };
        const auto base = uint16_t(mesh_.vertices.size());
        uint16_t rows = 0;
        const auto cap = [&](Point at, Point out, Point normal, End end, bool rim) {
            for (const auto& [offset, alpha] : sides) {
                const Point side{at.x + normal.x * offset, at.y + normal.y * offset};
                float reach = (end.square ? half : 0) + (rim ? fringe_ / 2 : -fringe_ / 2);
                if (end.level) reach = (at.y + std::copysign(half + (rim ? fringe_ / 2 : -fringe_ / 2), out.y) - side.y) / out.y;
                add(side.x + out.x * reach, side.y + out.y * reach, White, rim ? 0 : alpha);
            }
            ++rows;
        };
        for (size_t i = 0; i < count; ++i) {
            const Point in = direction(p[i ? i - 1 : 0], p[i ? i : 1]), out = direction(p[i + 1 < count ? i : i - 1], p[i + 1 < count ? i + 1 : i]);
            const Point m{in.y, -in.x}, n{out.y, -out.x};
            if (i == 0) {
                cap(p[i], {-out.x, -out.y}, n, first, true), cap(p[i], {-out.x, -out.y}, n, first, false);
            } else if (i + 1 == count) {
                cap(p[i], in, m, last, false), cap(p[i], in, m, last, true);
            } else {
                const float x = m.x + n.x, y = m.y + n.y, dot = std::max(x * m.x + y * m.y, 0.6f);
                for (const auto& [offset, alpha] : sides) add(p[i].x + x / dot * offset, p[i].y + y / dot * offset, White, alpha);
                ++rows;
            }
        }
        for (uint16_t row = 0; row + 1 < rows; ++row)
            for (uint16_t k = 0; k < 3; ++k) {
                const auto a = uint16_t(base + row * 4 + k);
                quad(a, uint16_t(a + 4), uint16_t(a + 5), uint16_t(a + 1));
            }
    }
    float fringe() const { return fringe_; }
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

struct Box { float x0, y0, x1, y1; float width() const { return x1 - x0; } float height() const { return y1 - y0; } };

// How a run of letters is set: the cap height and stroke of the ink, the space between letters, and how
// much narrower than drawn the letters are.
struct Setting { float height = 0, stroke = 0, gap = 0, narrow = 1; };
constexpr float Narrowest = 0.62f;
bool set_text(std::string_view text, const Box& box, float height, float fringe, Setting& out) {
    out.height = std::min(height, box.height());
    out.gap = std::max(fringe * 0.9f, out.height * 0.1f);
    float letters = 0;
    for (const char c : text) letters += mag_prompt_glyph(c).width;
    const float count = float(text.size());
    // Bold where the letters have their full width; a word that must be narrowed takes lighter strokes.
    for (const auto& [least, weight] : {std::pair{1.5f, 0.155f}, {1.25f, 0.13f}, {1.1f, 0.105f}}) {
        out.stroke = std::max(fringe * least, out.height * weight);
        const float room = box.width() - count * out.stroke - (count - 1) * out.gap;
        out.narrow = letters > 0 ? std::min(1.0f, room / (letters * (out.height - out.stroke))) : 1;
        if (out.narrow >= 0.9f) break;
    }
    return out.narrow >= Narrowest || letters == 0;
}

// The text centred in a box.
void write(Pen& pen, std::string_view text, const Box& box, float height) {
    if (text.empty() || box.width() <= 0 || box.height() <= 0) return;
    Setting set;
    set_text(text, box, height, pen.fringe(), set);
    set.narrow = std::max(set.narrow, 0.2f);
    const float tall = set.height - set.stroke, scale = tall * set.narrow;
    float total = float(text.size()) * set.stroke + float(text.size() - 1) * set.gap;
    for (const char c : text) total += mag_prompt_glyph(c).width * scale;
    float x = (box.x0 + box.x1 - total) / 2 + set.stroke / 2;
    const float top = (box.y0 + box.y1 - tall) / 2;
    for (const char c : text) {
        const auto& glyph = mag_prompt_glyph(c);
        const float wide = glyph.width * scale;
        for (const auto& stroke : glyph.strokes) {
            if (c == '0' && text.size() > 1 && &stroke != &glyph.strokes.front()) continue;  // the slash tells a lone 0 from O
            std::vector<Point> points;
            for (const auto& p : stroke.points) points.push_back({x + p.x * wide, top + p.y * tall});
            if (stroke.closed) {
                pen.stroke(points, set.stroke);
                continue;
            }
            const auto end = [&](size_t at, size_t before) {
                const auto &p = stroke.points[at];
                const auto &q = points[before];
                const bool climbs = std::fabs(points[at].y - q.y) > 0.3f * std::hypot(points[at].x - q.x, points[at].y - q.y);
                return Pen::End{climbs && (p.y == 0 || p.y == 1), !climbs && (p.x == 0 || p.x == 1)};
            };
            pen.line(points, set.stroke, end(0, 1), end(points.size() - 1, points.size() - 2));
        }
        x += wide + set.stroke + set.gap;
    }
}

// Signs drawn whole: the arrow keys' solid arrowheads, and the Space, Return and Shift keys' own marks.
enum class Sign { None, Up, Down, Left, Right, Space, Return, Shift };
void arrowhead(Pen& pen, Sign way, Point centre, float size) {
    const float half = size / 2, long_ = size * 0.42f;  // the head is a little flatter than an even triangle
    std::vector<Point> p;
    if (way == Sign::Up) p = {{0, -long_}, {half, long_}, {-half, long_}};
    else if (way == Sign::Down) p = {{0, long_}, {-half, -long_}, {half, -long_}};
    else if (way == Sign::Left) p = {{-long_, 0}, {long_, -half}, {long_, half}};
    else p = {{long_, 0}, {-long_, half}, {-long_, -half}};
    for (auto& point : p) point.x += centre.x, point.y += centre.y;
    pen.fill(p, White);
}
void draw_sign(Pen& pen, Sign sign, const Box& box) {
    const float side = std::min(box.width(), box.height()), stroke = std::max(pen.fringe() * 1.5f, side * 0.13f);
    const Point centre{(box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2};
    if (sign == Sign::Space) {  // an open bracket lying down
        const float wide = std::min(box.width(), side * 1.12f) / 2 - stroke / 2, up = side * 0.18f;
        pen.line({{centre.x - wide, centre.y - up}, {centre.x - wide, centre.y + up}, {centre.x + wide, centre.y + up}, {centre.x + wide, centre.y - up}}, stroke, {}, {});
    } else if (sign == Sign::Return) {  // down, then back to the left
        const float half = std::min(box.width(), side * 1.2f) / 2, low = centre.y + side * 0.17f, head = side * 0.56f;
        const float tip = centre.x - half, right = centre.x + half - stroke / 2;
        pen.line({{right, centre.y - side * 0.45f}, {right, low}, {tip + head * 0.6f, low}}, stroke, {}, {});
        arrowhead(pen, Sign::Left, {tip + head * 0.42f, low}, head);
    } else if (sign == Sign::Shift) {  // an open arrow upwards
        const float half = side * 0.5f - stroke * 0.4f, top = centre.y - half, wing = centre.y + side * 0.06f, foot = centre.y + half, stem = side * 0.2f;
        pen.stroke({{centre.x, top}, {centre.x + half, wing}, {centre.x + stem, wing}, {centre.x + stem, foot},
                    {centre.x - stem, foot}, {centre.x - stem, wing}, {centre.x - half, wing}}, stroke * 0.85f);
    } else {
        arrowhead(pen, sign, centre, side);
    }
}

// What a key says: a name in full where it fits, else a sign or a short form.
struct Inscription { std::string text; Sign sign = Sign::None; };
Inscription inscription(std::string_view label, const Box& box, float height, float fringe) {
    struct Special { std::string_view label; Sign sign; };
    for (const auto& [name, sign] : {Special{"UP", Sign::Up}, {"DOWN", Sign::Down}, {"LEFT", Sign::Left}, {"RIGHT", Sign::Right}})
        if (label == name) return {"", sign};
    Setting set;
    const bool fits = label.size() <= 1 || set_text(label, box, height, fringe, set);
    const bool roomy = label.size() <= 1 || set.narrow >= 0.9f;  // a mark is clearer than a squeezed name
    for (const auto& [name, sign] : {Special{"SPACE", Sign::Space}, {"ENTER", Sign::Return}, {"NUMENT", Sign::Return}, {"SHIFT", Sign::Shift}})
        if (label == name && !roomy) return {"", sign};
    if (fits) return {std::string(label), Sign::None};
    struct Short { std::string_view label, text; };
    for (const auto& [name, text] : {Short{"PRTSC", "PRT"}, {"SCRLK", "SCR"}, {"PAUSE", "PSE"}, {"NUMLK", "NLK"},
                                     {"RCTRL", "RCTL"}, {"RSHIFT", "RSFT"}})
        if (label == name) return {std::string(text), Sign::None};
    // Numbered names keep what tells them apart.
    if (label.size() == 6 && label.starts_with("KEY")) return {std::string("K").append(label.substr(3)), Sign::None};
    if (label.size() == 4 && label.starts_with("NUM")) return {std::string("N") + label[3], Sign::None};
    return {std::string(label.substr(0, 4)), Sign::None};
}

// Mouse controls get a mouse, not a key: which part of it is picked out, and what its body says.
struct Mouse { int button = -1; bool wheel = false; Sign arrow = Sign::None; std::string text; };
bool mouse_for(std::string_view label, Mouse& mouse) {
    if (label == "LMB") mouse.button = 0;
    else if (label == "RMB") mouse.button = 1;
    else if (label == "MMB") mouse.wheel = true;
    else if (label == "WHEEL UP") mouse.wheel = true, mouse.arrow = Sign::Up;
    else if (label == "WHEEL DN") mouse.wheel = true, mouse.arrow = Sign::Down;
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
    const Box body{x0 + stroke, split + line / 2, x1 - stroke, y1 - stroke};
    if (mouse.arrow != Sign::None) arrowhead(pen, mouse.arrow, {middle, (body.y0 + body.y1) / 2}, width * 0.56f);
    write(pen, mouse.text, body, body.height() * 0.78f);
}

void draw_key(MagPromptMesh& mesh, std::string_view label, float ox, float oy, const MagPromptArtBox& box) {
    const float w = box.width, h = box.height, side = std::min(w, h);
    if (side <= 0) return;
    const float fringe = std::clamp(box.fringe, side / 400, side / 16);
    Pen pen(mesh, ox, oy, fringe);
    if (box.cover) pen.fill({{0, 0}, {w, 0}, {w, h}, {0, h}}, Body);
    if (Mouse mouse; mouse_for(label, mouse)) return draw_mouse(pen, mouse, w, h, fringe);
    // A word needs the key's width: its frame is thinner and stands at the very edge.
    const bool arrow = label == "UP" || label == "DOWN" || label == "LEFT" || label == "RIGHT", word = label.size() > 1 && !arrow;
    const float stroke = word ? std::max(fringe, side / 18) : std::max(fringe * 1.2f, side / 13);
    const float inset = word ? stroke / 2 : stroke / 2 + side / 40, radius = side / 5, frame = inset + stroke / 2;
    if (!box.cover) pen.fill(rounded(0, 0, w, h, radius + inset), Body);
    pen.stroke(rounded(inset, inset, w - inset, h - inset, radius), stroke);
    const float space = word ? frame + std::max(fringe * 0.9f, side * 0.045f) : frame + side * 0.1f, height = side * (word ? 0.52f : 0.6f);
    const Box inside{space, space, w - space, h - space};
    const auto [text, sign] = inscription(label, inside, height, fringe);
    if (sign == Sign::None) return write(pen, text, inside, height);
    const float reach = side * (arrow ? 0.29f : 0.3f);
    draw_sign(pen, sign, {std::max(space, w / 2 - reach * 1.5f), h / 2 - reach, std::min(w - space, w / 2 + reach * 1.5f), h / 2 + reach});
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
