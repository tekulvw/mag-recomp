/* Synthetic group-3 wind vectors through the native Edge geometry core
 * (docs/render-frontend/behavior/noninstanced-deformation.md, "Group 3 with the game's wind values").
 *
 * The cases are generated here from a fixed seed. `--write` prints them with the core's produced
 * positions; given the file, the core must reproduce every position bit for bit. The behaviour
 * crate's binary32 deformation (`noninstanced::deform_game_wind`) checks the same file, so the two
 * implementations agree on every case. Every input is generated; no title data. */
#include "native_edgegeom_cases.h"

#include <cinttypes>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

namespace {

uint32_t bits(float f) { uint32_t u; std::memcpy(&u, &f, 4); return u; }

struct Rng {
    uint64_t s;
    uint32_t next() { s ^= s << 13; s ^= s >> 7; s ^= s << 17; return uint32_t(s >> 32); }
    float in(float lo, float hi) { return lo + (hi - lo) * float(next() >> 8) * (1.0f / 16777216.0f); }
    uint8_t byte() { return uint8_t(next() >> 24); }
};

constexpr int kCases = 64;
constexpr int kVertices = 3;

struct Generated {
    float w0, w2, w3, theta, m0x, m0y, m1x, t[3];
    Vertex v[kVertices];
    uint8_t weights[kVertices][3];
};

Generated generate(Rng& r) {
    Generated g{};
    g.w0 = r.in(0.5f, 3.0f); g.w2 = r.in(0.0f, 0.1f); g.w3 = r.in(0.0f, 0.1f);
    g.theta = r.in(0.0f, 1000.0f);
    g.m0x = r.in(0.0f, 1.0f); g.m0y = r.in(0.0f, 1.0f); g.m1x = r.in(0.2f, 2.0f);
    /* The translation moves the triangle for culling, so its sum (the phase coupling, in the
     * hundreds to thousands in recordings) is carried by z, which no culling rule reads here. */
    g.t[0] = r.in(-0.2f, 0.2f); g.t[1] = r.in(-0.2f, 0.2f); g.t[2] = r.in(0.0f, 2000.0f);
    /* A large triangle in front of the identity view, so no culling rule removes both windings. */
    const float corner[kVertices][2] = {{-0.5f, -0.5f}, {0.5f, -0.5f}, {0.0f, 0.5f}};
    const float z = r.in(-0.05f, 0.05f);
    for (int k = 0; k < kVertices; ++k) {
        Vertex& v = g.v[k];
        /* One draw per statement: argument evaluation order differs between compilers. */
        const float x = corner[k][0] + r.in(-0.1f, 0.1f);
        const float y = corner[k][1] + r.in(-0.1f, 0.1f);
        v = at(x, y, z + r.in(-0.05f, 0.05f));
        for (float& n : v.n) n = r.in(-1.0f, 1.0f);
        for (int l = 0; l < 3; ++l) { g.weights[k][l] = r.byte(); v.w[l] = float(g.weights[k][l]) / 255.0f; }
        v.w[3] = 1.0f;
    }
    return g;
}

/* The core's produced positions for one case; false when it did not draw it. */
bool produce(const Generated& g, float out[kVertices][3]) {
    std::vector<Vertex> vs(g.v, g.v + kVertices);
    Case c = wind_case(vs, {0, 1, 2, 0, 2, 1});
    putf(c.userdata, 0x20, g.m0x); putf(c.userdata, 0x24, g.m0y); putf(c.userdata, 0x30, g.m1x);
    for (int l = 0; l < 3; ++l) putf(c.userdata, 0x70 + 4 * l, g.t[l]);
    putf(c.userdata, 0x80, g.w0); putf(c.userdata, 0x88, g.w2); putf(c.userdata, 0x8C, g.w3);
    putf(c.userdata, 0x90, g.theta);
    static Engine engine;
    Prepared p;
    const Reason reason = engine.prepare(c.inputs(), p);
    if (reason != kHandled || p.kind != kWind || !p.data || p.produced != kVertices) {
        std::printf("not drawn: %s kind=%d surviving=%u produced=%u\n", reason_name(reason), int(p.kind), p.surviving,
                    p.produced);
        return false;
    }
    for (int k = 0; k < kVertices; ++k)
        for (int l = 0; l < 3; ++l) out[k][l] = getf(p.data + p.index_bytes + 20 * k + 4 * l);
    return true;
}

std::vector<std::string> lines(const Generated& g, const float out[kVertices][3]) {
    char line[512];
    std::vector<std::string> result;
    std::snprintf(line, sizeof line, "case %08x %08x %08x %08x %08x %08x %08x %08x %08x %08x", bits(g.w0),
                  bits(g.w2), bits(g.w3), bits(g.theta), bits(g.m0x), bits(g.m0y), bits(g.m1x), bits(g.t[0]),
                  bits(g.t[1]), bits(g.t[2]));
    result.emplace_back(line);
    for (int k = 0; k < kVertices; ++k) {
        const Vertex& v = g.v[k];
        std::snprintf(line, sizeof line,
                      "vertex %08x %08x %08x %08x %08x %08x %08x %08x %08x %08x %08x %08x", bits(v.p[0]),
                      bits(v.p[1]), bits(v.p[2]), bits(v.n[0]), bits(v.n[1]), bits(v.n[2]), bits(v.w[0]),
                      bits(v.w[1]), bits(v.w[2]), bits(out[k][0]), bits(out[k][1]), bits(out[k][2]));
        result.emplace_back(line);
    }
    return result;
}

}  // namespace

int main(int argc, char** argv) {
    const bool write = argc == 2 && std::strcmp(argv[1], "--write") == 0;
    std::vector<std::string> expected;
    if (!write) {
        if (argc != 2) { std::printf("usage: %s --write | <vectors>\n", argv[0]); return 2; }
        std::FILE* file = std::fopen(argv[1], "r");
        if (!file) { std::printf("FAIL cannot open %s\n", argv[1]); return 1; }
        char line[512];
        while (std::fgets(line, sizeof line, file)) {
            std::string text(line);
            while (!text.empty() && (text.back() == '\n' || text.back() == '\r')) text.pop_back();
            if (!text.empty() && text[0] != '#') expected.push_back(text);
        }
        std::fclose(file);
    }
    Rng rng{0x9E3779B97F4A7C15ull};
    std::vector<std::string> produced;
    for (int n = 0; n < kCases; ++n) {
        const Generated g = generate(rng);
        float out[kVertices][3];
        if (!produce(g, out)) { std::printf("FAIL case %d was not drawn\n", n); return 1; }
        for (auto& line : lines(g, out)) produced.push_back(line);
    }
    if (write) {
        std::printf("# Group-3 wind with the game's wind values: %d synthetic cases of %d vertices.\n", kCases, kVertices);
        std::printf("# Written by tests/fixtures/native_edgegeom_wind.cpp --write from the native Edge geometry core.\n");
        std::printf("# case: w0 w2 w3 theta M0.x M0.y M1.x T.x T.y T.z; vertex: P.xyz N.xyz W.xyz, then the produced\n");
        std::printf("# position xyz. Every value is a binary32 bit pattern in hex.\n");
        for (auto& line : produced) std::printf("%s\n", line.c_str());
        return 0;
    }
    if (produced != expected) {
        for (size_t i = 0; i < produced.size() && i < expected.size(); ++i)
            if (produced[i] != expected[i]) {
                std::printf("FAIL line %zu\n  core %s\n  file %s\n", i, produced[i].c_str(), expected[i].c_str());
                return 1;
            }
        std::printf("FAIL %zu lines, file has %zu\n", produced.size(), expected.size());
        return 1;
    }
    std::printf("PASS native edgegeom wind vectors (%d cases)\n", kCases);
    return 0;
}
