#include "player_prompt_lettering.h"
#include <array>
#include <cmath>
#include <numbers>

namespace {
/* A glyph's lines: M starts one, L goes straight, h and v follow a quarter of an ellipse that sets out
 * horizontally or vertically, Z closes. An end on the edge of the cell reaches the edge of the letter;
 * an end just inside it (0.01, 0.99) stays hidden within the stroke it meets. */
struct Drawn { char c; float width; const char* path; };
constexpr Drawn alphabet[] = {
    {'A', .56f, "M0 1 L.42 0 L.58 0 L1 1 M.15 .67 L.85 .67"},
    {'B', .50f, "M.02 .48 L.5 .48 h.94 .24 v.5 0 L0 0 L0 1 L.5 1 h1 .74 v.5 .48"},
    {'C', .50f, "M1 .3 L1 .27 v.5 0 h0 .27 L0 .73 v.5 1 h1 .73 L1 .7"},
    {'D', .52f, "M.4 0 h1 .3 L1 .7 v.4 1 L0 1 L0 0 Z"},
    {'E', .42f, "M1 0 L0 0 L0 1 L1 1 M.02 .49 L.86 .49"},
    {'F', .42f, "M1 0 L0 0 L0 1 M.02 .51 L.84 .51"},
    {'G', .52f, "M1 .28 L1 .27 v.5 0 h0 .27 L0 .73 v.5 1 h1 .73 L1 .53 L.55 .53"},
    {'H', .52f, "M0 0 L0 1 M1 0 L1 1 M.02 .49 L.98 .49"},
    {'I', .00f, "M0 0 L0 1"},
    {'J', .42f, "M1 0 L1 .73 v.5 1 h0 .73 L0 .7"},
    {'K', .52f, "M0 0 L0 1 M1 0 L.04 .62 M.36 .42 L1 1"},
    {'L', .42f, "M0 0 L0 1 L1 1"},
    {'M', .66f, "M0 0 L0 1 M1 0 L1 1 M.01 .01 L.46 .66 L.54 .66 L.99 .01"},
    {'N', .54f, "M0 0 L0 1 M1 0 L1 1 M.01 .01 L.99 .99"},
    {'O', .56f, "M.5 0 h1 .28 L1 .72 v.5 1 h0 .72 L0 .28 v.5 0 Z"},
    {'P', .50f, "M0 1 L0 0 L.5 0 h1 .28 v.5 .56 L.02 .56"},
    {'Q', .56f, "M.5 0 h1 .28 L1 .72 v.5 1 h0 .72 L0 .28 v.5 0 Z M.56 .7 L1.04 1.05"},
    {'R', .52f, "M0 1 L0 0 L.5 0 h1 .275 v.5 .55 L.02 .55 M.5 .55 L1 1"},
    {'S', .48f, "M1 .27 L1 .25 v.5 0 h0 .25 v.5 .49 h1 .745 v.5 1 h0 .75 L0 .73"},
    {'T', .52f, "M0 0 L1 0 M.5 0 L.5 1"},
    {'U', .52f, "M0 0 L0 .72 v.5 1 h1 .72 L1 0"},
    {'V', .56f, "M0 0 L.43 1 L.57 1 L1 0"},
    {'W', .82f, "M0 0 L.21 1 L.28 1 L.47 .22 L.53 .22 L.72 1 L.79 1 L1 0"},
    {'X', .54f, "M0 0 L1 1 M1 0 L0 1"},
    {'Y', .54f, "M0 0 L.5 .54 M1 0 L.5 .54 M.5 .5 L.5 1"},
    {'Z', .50f, "M0 0 L1 0 M0 1 L1 1 M.98 .01 L.02 .99"},
    {'0', .50f, "M.5 0 h1 .28 L1 .72 v.5 1 h0 .72 L0 .28 v.5 0 Z M.42 .6 L.58 .4"},
    {'1', .26f, "M0 .24 L.98 .02 M1 0 L1 1"},
    {'2', .48f, "M0 .29 L0 .27 v.5 0 h1 .27 L.98 .36 L.9 .48 L.01 .98 M0 1 L1 1"},
    {'3', .48f, "M0 .25 v.5 0 h.96 .24 v.5 .48 M.28 .48 L.5 .48 h1 .74 v.5 1 h0 .75"},
    {'4', .54f, "M.74 0 L.74 1 M.72 .01 L.02 .7 M0 .71 L1 .71"},
    {'5', .48f, "M.94 0 L.1 0 L.05 .43 L.5 .41 h1 .705 v.5 1 h0 .77"},
    {'6', .50f, "M.94 .23 v.5 0 h0 .3 L0 .7 v.5 1 h1 .71 v.5 .42 h0 .7"},
    {'7', .48f, "M0 0 L1 0 M.98 .01 L.32 1"},
    {'8', .50f, "M.5 .47 h.04 .235 v.5 0 h.96 .235 v.5 .47 Z M.5 .47 h0 .735 v.5 1 h1 .735 v.5 .47 Z"},
    {'9', .50f, "M.06 .77 v.5 1 h1 .7 L1 .3 v.5 0 h0 .29 v.5 .58 h1 .3"},
    {'.', .00f, "M0 .9 L0 1"},
    {',', .08f, "M1 .9 L1 1 L0 1.2"},
    {':', .00f, "M0 .28 L0 .4 M0 .88 L0 1"},
    {';', .08f, "M1 .28 L1 .4 M1 .9 L1 1 L0 1.2"},
    {'\'', .00f, "M0 0 L0 .28"},
    {'"', .24f, "M0 0 L0 .28 M1 0 L1 .28"},
    {'`', .20f, "M0 0 L1 .22"},
    {'-', .38f, "M0 .53 L1 .53"},
    {'_', .50f, "M0 1 L1 1"},
    {'=', .46f, "M0 .37 L1 .37 M0 .68 L1 .68"},
    {'+', .50f, "M0 .53 L1 .53 M.5 .26 L.5 .8"},
    {'*', .56f, "M.5 .16 L.5 .84 M0 .32 L1 .68 M1 .32 L0 .68"},
    {'/', .42f, "M1 0 L0 1"},
    {'\\', .42f, "M0 0 L1 1"},
    {'|', .00f, "M0 0 L0 1"},
    {'!', .00f, "M0 0 L0 .62 M0 .9 L0 1"},
    {'?', .46f, "M0 .25 v.5 0 h1 .26 v.5 .53 L.5 .64 M.5 .9 L.5 1"},
    {'[', .24f, "M1 0 L0 0 L0 1 L1 1"},
    {']', .24f, "M0 0 L1 0 L1 1 L0 1"},
    {'(', .22f, "M1 0 h0 .35 L0 .65 v1 1"},
    {')', .22f, "M0 0 h1 .35 L1 .65 v0 1"},
    {'{', .30f, "M1 0 h.5 .2 L.5 .36 v0 .5 M0 .5 h.5 .64 L.5 .8 v1 1"},
    {'}', .30f, "M0 0 h.5 .2 L.5 .36 v1 .5 M1 .5 h.5 .64 L.5 .8 v0 1"},
    {'<', .46f, "M1 .2 L.04 .51 L.04 .55 L1 .86"},
    {'>', .46f, "M0 .2 L.96 .51 L.96 .55 L0 .86"},
    {'#', .70f, "M.36 .08 L.22 .92 M.78 .08 L.64 .92 M0 .35 L1 .35 M0 .65 L1 .65"},
    {'%', .72f, "M.86 0 L.14 1 M.17 .04 h.34 .2 v.17 .36 h0 .2 v.17 .04 Z M.83 .64 h1 .8 v.83 .96 h.66 .8 v.83 .64 Z"},
    {'&', .62f, "M1 1 L.2 .34 L.14 .2 v.41 0 h.68 .2 L.62 .32 L.08 .6 L0 .74 v.38 1 h.95 .58"},
    {'@', .78f, "M.9 .98 L.5 1 h0 .72 L0 .28 v.5 0 h1 .28 L1 .7 L.7 .7 L.7 .34 L.36 .34 L.36 .7 L.7 .7"},
    {'$', .48f, "M1 .27 L1 .25 v.5 0 h0 .25 v.5 .49 h1 .745 v.5 1 h0 .75 L0 .73 M.5 -.13 L.5 .02 M.5 .98 L.5 1.13"},
    {'^', .46f, "M0 .34 L.46 0 L.54 0 L1 .34"},
    {'~', .50f, "M0 .6 v.25 .46 h.5 .53 v.75 .6 h1 .46"},
};
constexpr Drawn unknown{'\0', .50f, "M0 .1 L1 .1 L1 .9 L0 .9 Z"};

// A decimal such as "1", ".67" or "-.13", leaving `at` behind it. Not strtof: that reads the number as the
// host's language writes it, and a decimal comma would tear the letters apart.
float decimal(const char*& at) {
    while (*at == ' ') ++at;
    const bool negative = *at == '-';
    if (negative) ++at;
    float digits = 0, divisor = 1;
    for (bool fraction = false; *at == '.' || (*at >= '0' && *at <= '9'); ++at) {
        if (*at == '.') { fraction = true; continue; }
        digits = digits * 10 + float(*at - '0');
        if (fraction) divisor *= 10;
    }
    return (negative ? -digits : digits) / divisor;
}

MagPromptGlyph read(const Drawn& drawn) {
    MagPromptGlyph glyph;
    glyph.width = drawn.width;
    const char* at = drawn.path;
    while (*at) {
        const char step = *at++;
        if (step == ' ') continue;
        if (step == 'Z') { glyph.strokes.back().closed = true; continue; }
        const float x = decimal(at), y = decimal(at);
        if (step == 'M') glyph.strokes.emplace_back();
        auto& points = glyph.strokes.back().points;
        if (step == 'h' || step == 'v') {
            constexpr int parts = 6;
            const MagPromptPoint from = points.back();
            for (int i = 1; i < parts; ++i) {
                const float angle = std::numbers::pi_v<float> / 2 * float(i) / parts, s = std::sin(angle), c = 1 - std::cos(angle);
                points.push_back({from.x + (x - from.x) * (step == 'h' ? s : c), from.y + (y - from.y) * (step == 'h' ? c : s)});
            }
        }
        points.push_back({x, y});
    }
    for (auto& stroke : glyph.strokes) {  // a line that returned to its start is closed without its last point
        const auto &first = stroke.points.front(), &last = stroke.points.back();
        if (stroke.closed && first.x == last.x && first.y == last.y) stroke.points.pop_back();
    }
    return glyph;
}
}  // namespace

const MagPromptGlyph& mag_prompt_glyph(char c) {
    static const auto glyphs = [] {
        std::array<MagPromptGlyph, 129> table;
        table[128] = read(unknown);
        for (const auto& drawn : alphabet) table[size_t(drawn.c)] = read(drawn);
        return table;
    }();
    if (c >= 'a' && c <= 'z') c = char(c - 'a' + 'A');
    const auto code = static_cast<unsigned char>(c);
    return code < 128 && !glyphs[code].strokes.empty() ? glyphs[code] : glyphs[128];
}
