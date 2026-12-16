"""The retail 2.12 Main window's surface resolver keeps its contract (synthetic, no game files).

`src/render_adapter/mag_render_main_targets.cpp` turns a surface key into a borrowed host image:
the runtime's exact image lookup, a borrow by the backend handle it names, and a second lookup
that must name the same handle, all under the consumer lease. This test compiles it on its own
against stand-ins for the runtime lookup, the canvas query, the lease and the host bridge's
`borrow_image`, which record every call, and runs one scenario per test. With a pinned runtime
checkout it also compiles the resolver against the real hand-off header.
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BRIDGES = ROOT / 'src/render_adapter'
SOURCE = BRIDGES / 'mag_render_main_targets.cpp'
NATIVE = ROOT / 'crates/mag-render-native/native'
RUNTIME = Path(os.environ.get('PS3RECOMP_DIR') or ROOT / 'local/ps3recomp-runtime')

# The runtime's explicit image lookup records, as the pinned hand-off header declares them.
HANDOFF_STUB = '''#pragma once
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif
enum rsx_native_image_kind { RSX_NATIVE_COLOR_IMAGE=0, RSX_NATIVE_DEPTH_IMAGE=1 };
typedef struct rsx_native_image_key {
    uint32_t abi_version, struct_size, kind, location;
    uint32_t offset, pitch, format, width, height, aa_grid, reserved[2];
} rsx_native_image_key;
typedef struct rsx_native_image_match {
    uint32_t abi_version, struct_size, kind, native_handle;
    uint32_t width, height, queued_clear_planes, reserved;
} rsx_native_image_match;
int rsx_draw_engine_native_image(const rsx_native_image_key*, rsx_native_image_match*);
int rsx_draw_engine_native_canvas(uint32_t dimensions[2]);
#ifdef __cplusplus
}
#endif
'''

HARNESS = r'''
#include "mag_render_main_targets.h"
#include "libs/video/rsx_native_handoff.h"
#include <cstdio>
#include <deque>
#include <string>
#include <vector>

static int failures = 0;
#define CHECK(x) do { if (!(x)) { std::printf("failed: %s (line %d)\n", #x, __LINE__); ++failures; } } while (0)
static std::vector<std::string> calls;
static int depth = 0, max_depth = 0;

/* A scripted runtime. Each lookup takes the next scripted answer (status, handle, size,
 * cleared planes); the canvas and the borrow are fixed per scenario. */
struct Answer { int status; uint32_t handle, width, height, cleared; };
static std::deque<Answer> answers;
static std::vector<rsx_native_image_key> looked;
static uint32_t canvas[2] = {1920, 1080};
static int canvas_status = 0, borrow_status = 0;
static uint32_t borrow_format = 1, borrow_width = 0, borrow_height = 0;
static uint64_t borrow_generation_base = 1000;
static bool borrow_size_from_match = true;
static uint32_t last_match_width = 0, last_match_height = 0;

static void lease_begin() { calls.push_back("lease"); ++depth; if (depth > max_depth) max_depth = depth; }
static void lease_end() { calls.push_back("unlease"); --depth; }
static int lookup(const rsx_native_image_key* key, rsx_native_image_match* out) {
    calls.push_back("lookup:" + std::to_string(key->width) + "x" + std::to_string(key->height));
    CHECK(depth == 1);
    CHECK(key->abi_version == 1 && key->struct_size == sizeof *key && !key->reserved[0] && !key->reserved[1]);
    CHECK(out->abi_version == 1 && out->struct_size == sizeof *out && !out->native_handle);
    looked.push_back(*key);
    const Answer a = answers.empty() ? Answer{0, 0, 0, 0, 0} : answers.front();
    if (!answers.empty()) answers.pop_front();
    if (a.status == 1) {
        out->kind = key->kind; out->native_handle = a.handle;
        out->width = a.width ? a.width : key->width; out->height = a.height ? a.height : key->height;
        out->queued_clear_planes = a.cleared;
        last_match_width = out->width; last_match_height = out->height;
    }
    return a.status;
}
static int canvas_query(uint32_t dimensions[2]) {
    calls.push_back("canvas");
    if (canvas_status) return canvas_status;
    dimensions[0] = canvas[0]; dimensions[1] = canvas[1];
    return 0;
}
static int borrow(uint64_t life, uint32_t surface, MagRenderHostImage* out) {
    calls.push_back("borrow:" + std::to_string(surface));
    CHECK(depth == 1);
    CHECK(out && out->abi_version == MAG_RENDER_HOST_IMAGE_ABI && out->struct_size == sizeof *out);
    if (borrow_status) return borrow_status;
    out->format = borrow_format;
    out->width = borrow_size_from_match ? last_match_width : borrow_width;
    out->height = borrow_size_from_match ? last_match_height : borrow_height;
    out->owner_lifetime = life; out->resource_id = surface;
    out->resource_generation = borrow_generation_base ? borrow_generation_base + surface : 0;
    return 0;
}

/* The production table names the runtime's own calls; they must link. */
extern "C" {
void cellGcm_rsx_consumer_begin(void) {}
void cellGcm_rsx_consumer_end(void) {}
int rsx_draw_engine_native_image(const rsx_native_image_key*, rsx_native_image_match*) { return 0; }
int rsx_draw_engine_native_canvas(uint32_t*) { return -3; }
int mag_render_frontend_borrow_image(uint64_t, uint32_t, MagRenderHostImage*) { return -2; }
}

static const MagRenderMainSurfaceOps ops{lease_begin, lease_end, lookup, canvas_query, borrow};
static MagRenderMainSurfaceResolver resolver{&ops, 7};

static MagRenderV212SurfaceKey colour() { return {0, 0, 0x100000, 5120, 8, 1280, 720, 0x101}; }
static MagRenderV212SurfaceKey depth_key() { return {1, 0, 0x800000, 5120, 2, 1280, 720, 0}; }
static int32_t run(const MagRenderV212SurfaceKey& key, MagRenderV212ResolvedSurface& out) {
    calls.clear(); looked.clear(); depth = 0;
    out = MagRenderV212ResolvedSurface{0xdead, 1, 2, 3, 4, 5, 6};
    const int32_t status = mag_render_main_resolve_surface(&resolver, &key, &out);
    CHECK(depth == 0);
    if (status) {
        const MagRenderV212ResolvedSurface zero{};
        CHECK(out.surface == zero.surface && out.format == zero.format && out.generation == 0);
    }
    return status;
}
static bool logged(std::vector<std::string> expected) { return calls == expected; }

static void found() {
    MagRenderV212ResolvedSurface out{};
    answers = {{1, 12, 0, 0, 1}, {1, 12, 0, 0, 1}};
    CHECK(run(colour(), out) == 0);
    CHECK(logged({"lease", "lookup:1280x720", "borrow:12", "lookup:1280x720", "unlease"}));
    CHECK(out.surface == 12 && out.format == 1 && out.width == 1280 && out.height == 720);
    CHECK(out.cleared_planes == 1 && out.reserved == 0 && out.generation == 1012);
    CHECK(looked.size() == 2 && looked[0].kind == 0 && looked[0].offset == 0x100000 && looked[0].pitch == 5120 &&
          looked[0].format == 8 && looked[0].aa_grid == 0x101 && looked[0].location == 0);
    CHECK(max_depth == 1);
    // The cleared planes are the second lookup's.
    answers = {{1, 12, 0, 0, 0}, {1, 12, 0, 0, 7}};
    CHECK(run(colour(), out) == 0 && out.cleared_planes == 7);
}

static void depth_covers_the_canvas() {
    MagRenderV212ResolvedSurface out{};
    // Not at the record's size, but at the canvas-covering size the runtime gives depth.
    answers = {{0, 0, 0, 0, 0}, {1, 30, 0, 0, 6}, {1, 30, 0, 0, 6}};
    borrow_format = 16;
    CHECK(run(depth_key(), out) == 0);
    CHECK(logged({"lease", "lookup:1280x720", "canvas", "lookup:1920x1080", "borrow:30", "lookup:1920x1080",
                  "unlease"}));
    CHECK(out.surface == 30 && out.format == 16 && out.width == 1920 && out.height == 1080 && out.cleared_planes == 6);
    // A canvas no larger than the record, or no canvas, is not tried again.
    canvas[0] = 1280; canvas[1] = 720;
    answers = {{0, 0, 0, 0, 0}};
    CHECK(run(depth_key(), out) == MAG_RENDER_V212_RESOLVE_ABSENT);
    CHECK(logged({"lease", "lookup:1280x720", "canvas", "unlease"}));
    canvas_status = -4;
    answers = {{0, 0, 0, 0, 0}};
    CHECK(run(depth_key(), out) == MAG_RENDER_V212_RESOLVE_ABSENT);
    canvas_status = 0; canvas[0] = 1920; canvas[1] = 1080;
    // A colour key is never grown.
    answers = {{0, 0, 0, 0, 0}};
    CHECK(run(colour(), out) == MAG_RENDER_V212_RESOLVE_ABSENT);
    CHECK(logged({"lease", "lookup:1280x720", "unlease"}));
    borrow_format = 1;
}

static void lookup_refusals() {
    MagRenderV212ResolvedSurface out{};
    const int statuses[][2] = {{0, MAG_RENDER_V212_RESOLVE_ABSENT}, {-1, MAG_RENDER_V212_RESOLVE_INVALID},
                               {-4, MAG_RENDER_V212_RESOLVE_BUSY}, {-3, MAG_RENDER_V212_RESOLVE_FAILED},
                               {-6, MAG_RENDER_V212_RESOLVE_FAILED}};
    for (const auto& s : statuses) {
        answers = {{s[0], 0, 0, 0, 0}};
        CHECK(run(colour(), out) == s[1]);
        CHECK(logged({"lease", "lookup:1280x720", "unlease"}));
    }
    // A match without a handle is not believed.
    answers = {{1, 0, 0, 0, 0}};
    CHECK(run(colour(), out) == MAG_RENDER_V212_RESOLVE_FAILED);
}

static void borrow_refusals() {
    MagRenderV212ResolvedSurface out{};
    const int statuses[][2] = {{-2, MAG_RENDER_V212_RESOLVE_UNBORROWABLE}, {-3, MAG_RENDER_V212_RESOLVE_UNBORROWABLE},
                               {-1, MAG_RENDER_V212_RESOLVE_UNBORROWABLE}, {-4, MAG_RENDER_V212_RESOLVE_BUSY},
                               {-6, MAG_RENDER_V212_RESOLVE_FAILED}};
    for (const auto& s : statuses) {
        borrow_status = s[0];
        answers = {{1, 12, 0, 0, 1}};
        CHECK(run(colour(), out) == s[1]);
        CHECK(logged({"lease", "lookup:1280x720", "borrow:12", "unlease"}));
    }
    borrow_status = 0;
    // A borrowed image without a format cannot be imported.
    borrow_format = 0;
    answers = {{1, 12, 0, 0, 1}, {1, 12, 0, 0, 1}};
    CHECK(run(colour(), out) == MAG_RENDER_V212_RESOLVE_UNBORROWABLE);
    borrow_format = 1;
}

static void changes_while_resolving() {
    MagRenderV212ResolvedSurface out{};
    // Another allocation, or none, holds the key after the borrow.
    answers = {{1, 12, 0, 0, 1}, {1, 13, 0, 0, 1}};
    CHECK(run(colour(), out) == MAG_RENDER_V212_RESOLVE_CHANGED);
    answers = {{1, 12, 0, 0, 1}, {0, 0, 0, 0, 0}};
    CHECK(run(colour(), out) == MAG_RENDER_V212_RESOLVE_CHANGED);
    // The borrowed image is not the allocation's size, or has no generation.
    borrow_size_from_match = false; borrow_width = 1280; borrow_height = 721;
    answers = {{1, 12, 0, 0, 1}, {1, 12, 0, 0, 1}};
    CHECK(run(colour(), out) == MAG_RENDER_V212_RESOLVE_CHANGED);
    borrow_size_from_match = true;
    borrow_generation_base = 0;
    answers = {{1, 12, 0, 0, 1}, {1, 12, 0, 0, 1}};
    CHECK(run(colour(), out) == MAG_RENDER_V212_RESOLVE_CHANGED);
    borrow_generation_base = 1000;
}

static void invalid() {
    MagRenderV212ResolvedSurface out{};
    const MagRenderV212SurfaceKey key = colour();
    calls.clear();
    CHECK(mag_render_main_resolve_surface(nullptr, &key, &out) == MAG_RENDER_V212_RESOLVE_INVALID);
    CHECK(mag_render_main_resolve_surface(&resolver, nullptr, &out) == MAG_RENDER_V212_RESOLVE_INVALID);
    CHECK(mag_render_main_resolve_surface(&resolver, &key, nullptr) == MAG_RENDER_V212_RESOLVE_INVALID);
    MagRenderV212SurfaceKey bad = key; bad.kind = 2;
    CHECK(run(bad, out) == MAG_RENDER_V212_RESOLVE_INVALID);
    bad = key; bad.location = 2;
    CHECK(run(bad, out) == MAG_RENDER_V212_RESOLVE_INVALID);
    bad = key; bad.height = 0;
    CHECK(run(bad, out) == MAG_RENDER_V212_RESOLVE_INVALID);
    CHECK(calls.empty());
    // No owner lifetime, or no runtime calls: nothing can be borrowed.
    MagRenderMainSurfaceResolver dead{&ops, 0};
    CHECK(mag_render_main_resolve_surface(&dead, &key, &out) == MAG_RENDER_V212_RESOLVE_FAILED);
    MagRenderMainSurfaceResolver none{nullptr, 7};
    CHECK(mag_render_main_resolve_surface(&none, &key, &out) == MAG_RENDER_V212_RESOLVE_FAILED);
    CHECK(calls.empty());
}

static void runtime_ops() {
    const MagRenderMainSurfaceOps& ops = mag_render_main_surface_ops();
    CHECK(ops.lease_begin == cellGcm_rsx_consumer_begin && ops.lease_end == cellGcm_rsx_consumer_end);
    CHECK(ops.lookup == rsx_draw_engine_native_image && ops.canvas == rsx_draw_engine_native_canvas);
    CHECK(ops.borrow == mag_render_frontend_borrow_image);
    // Over the stand-in runtime nothing is found.
    MagRenderMainSurfaceResolver runtime{&ops, 7};
    MagRenderV212ResolvedSurface out{};
    const MagRenderV212SurfaceKey key = depth_key();
    CHECK(mag_render_main_resolve_surface(&runtime, &key, &out) == MAG_RENDER_V212_RESOLVE_ABSENT);
}

int main(int argc, char** argv) {
    if (argc != 2) return 2;
    const std::string scenario = argv[1];
    if (scenario == "found") found();
    else if (scenario == "depth") depth_covers_the_canvas();
    else if (scenario == "lookup") lookup_refusals();
    else if (scenario == "borrow") borrow_refusals();
    else if (scenario == "changed") changes_while_resolving();
    else if (scenario == "invalid") invalid();
    else if (scenario == "runtime") runtime_ops();
    else return 2;
    if (failures) return 1;
    std::printf("ok\n");
    return 0;
}
'''


@unittest.skipUnless(shutil.which('c++'), 'needs a C++ compiler')
class MainTargets(unittest.TestCase):
    binary = None

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix='mag-main-targets-'))
        (cls.tmp / 'stub/libs/video').mkdir(parents=True)
        (cls.tmp / 'stub/libs/video/rsx_native_handoff.h').write_text(HANDOFF_STUB)
        harness = cls.tmp / 'harness.cpp'
        harness.write_text(HARNESS)
        cls.binary = cls.tmp / 'harness'
        subprocess.run(['c++', '-std=c++20', '-Wall', '-Wextra', '-Werror', f'-I{cls.tmp / "stub"}',
                        f'-I{ROOT / "src"}', f'-I{NATIVE}', f'-I{BRIDGES}', str(harness), str(SOURCE),
                        '-o', str(cls.binary)], check=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_scenario(self, name):
        result = subprocess.run([str(self.binary), name], capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout, 'ok\n')

    def test_a_key_resolves_to_its_one_borrowed_allocation(self):
        self.run_scenario('found')

    def test_a_depth_key_also_matches_its_canvas_covering_allocation(self):
        self.run_scenario('depth')

    def test_lookup_refusals_are_named(self):
        self.run_scenario('lookup')

    def test_borrow_refusals_are_named(self):
        self.run_scenario('borrow')

    def test_an_allocation_that_changes_while_resolved_is_refused(self):
        self.run_scenario('changed')

    def test_malformed_requests_reach_nothing(self):
        self.run_scenario('invalid')

    def test_the_runtime_table_names_the_runtime_calls(self):
        self.run_scenario('runtime')

    @unittest.skipUnless((RUNTIME / 'libs/video/rsx_native_handoff.h').is_file(), 'needs a pinned runtime checkout')
    def test_the_resolver_compiles_against_the_pinned_hand_off_header(self):
        subprocess.run(['c++', '-std=c++20', '-fsyntax-only', '-Wall', '-Wextra', '-Werror', f'-I{RUNTIME}',
                        f'-I{ROOT / "src"}', f'-I{NATIVE}', f'-I{BRIDGES}', str(SOURCE)], check=True)


if __name__ == '__main__':
    unittest.main()
