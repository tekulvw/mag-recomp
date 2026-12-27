"""Synthetic wide camera, presentation, consumer lifetimes and lift provenance."""
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from tests.test_v212_field_of_view import ROOT, HEADER, synthetic_calls
from tests.test_render_hooks import synthetic_lift
from tools import v212_controls_hooks as controls, v212_fov_hooks as fov, v212_wide_hooks as wide
from tools.provenance import validate_v212_lift_extensions, validate_lift
from tools.render_hooks import common


def consumers(include_assist=True):
    return ''.join(common.signature(name) + '''
        consumer_body(ctx);
        if (ctx->gpr[0] == 1) return;
        if (ctx->gpr[0] == 4) throw 7;
}
''' for name in ('00474954', '00462E54', '00465A04', '00C6FE48')
        if include_assist or name != '00474954')


class WideLift(unittest.TestCase):
    def test_provenance(self):
        source = consumers()
        hooked = wide.instrument_source(source, fov.ELF)
        self.assertEqual(hooked.count(wide.SCOPE), 4)
        self.assertEqual(hooked.replace(wide.SCOPE, '').replace(wide.INCLUDE, ''), source)
        record = {wide.KEY: wide.review_record(fov.ELF, fov.LIFTER), 'sdk_revision': fov.LIFTER}
        with self.assertRaises(ValueError):
            validate_v212_lift_extensions(record, fov.ELF)
        record[fov.KEY] = fov.review_record(fov.ELF, fov.LIFTER)
        validate_v212_lift_extensions(record, fov.ELF)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'ppu_recomp_001.cpp'
            path.write_text(hooked)
            wide.validate_lift(tmp, record, fov.ELF)
            with self.assertRaises(ValueError):
                wide.validate_lift(tmp, {}, fov.ELF)
            for bad in (source, hooked * 2, hooked.replace(wide.SCOPE, '', 1),
                        hooked.replace('00474954', '00474958'), hooked.replace('mag_wide_scope', 'other')):
                path.write_text(bad)
                with self.assertRaises(ValueError):
                    wide.validate_lift(tmp, record, fov.ELF)

    def test_controls_share_the_assist_pin(self):
        files, pins, deps = synthetic_lift(controls)
        source = files[pins['00474954']['file']] + consumers(False)
        base = wide.instrument_source(source, fov.ELF)

        def prepare(text):
            return common.instrument_source(text, controls, pins, deps, others=(wide,))

        both = prepare(base)
        self.assertEqual(prepare(both), both)
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'ppu_recomp_001.cpp').write_text(both)
            wide.validate_lift(tmp, {controls.KEY: {}, wide.KEY: {}}, fov.ELF)
        with self.assertRaisesRegex(ValueError, 'does not match its pin'):
            prepare(base.replace(wide.SCOPE, wide.SCOPE + 'changed();\n', 1))

    def test_control_preparation_preserves_scope_and_original_pin(self):
        files, pins, _ = synthetic_lift(controls)
        files['ppu_recomp_009.cpp'] = fov.instrument_source(synthetic_calls(), fov.ELF) + consumers(False)
        record = dict(status='complete', exit_code=0, audit_exit=0, target='retail-v2.12',
                      elf_sha256=fov.ELF, lifter_role='lifter-ppu-v212', sdk_revision=fov.LIFTER, outputs={})
        for stage in (fov, wide):
            record[stage.KEY] = stage.review_record(fov.ELF, fov.LIFTER)
        with tempfile.TemporaryDirectory() as tmp, patch.object(controls, 'PINS', pins):
            base, output = Path(tmp) / 'base', Path(tmp) / 'out'
            base.mkdir()
            for name, text in files.items():
                body = wide.instrument_source(text, fov.ELF)
                (base / name).write_bytes(body.encode())
                record['outputs'][name] = common.sha256_text(body)
            (base / 'provenance.json').write_text(json.dumps(record))
            with redirect_stdout(io.StringIO()) as stdout:
                controls.print_pins(base)
            self.assertEqual(json.loads(stdout.getvalue())['functions'], pins)
            controls.prepare(base, output)
            prepared = validate_lift(output, fov.ELF, 'retail-v2.12')
            self.assertIn(controls.KEY, prepared)
            self.assertEqual(prepared[wide.KEY], record[wide.KEY])


class WideRuntime(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / 'ppu_recomp.h').write_text(HEADER + 'void vm_write32(uint32_t, uint32_t);\n')
        source = root / 'camera.cpp'
        source.write_text((ROOT / 'tests/v212_wide_view.cpp').read_text() +
                          fov.instrument_source(synthetic_calls(), fov.ELF) +
                          wide.instrument_source(consumers(), fov.ELF))
        cls.binaries = []
        for host in ('metal', 'vulkan'):
            binary = root / (host + ('.exe' if os.name == 'nt' else ''))
            flags = ['-DMAG_WIDE_VULKAN=1'] if host == 'vulkan' else []
            subprocess.run([os.environ.get('CXX', 'c++'), '-std=c++17', '-Wall', '-Wextra', '-Werror',
                            '-DMAG_RETAIL_V212=1', '-DMAG_V212_FOV_SITE=1', '-DMAG_V212_WIDE_VIEW=1',
                            *flags, '-I' + str(root), '-I' + str(ROOT / 'src'), str(source),
                            str(ROOT / 'src/v212_field_of_view.cpp'), str(ROOT / 'src/v212_wide_view.cpp'),
                            '-o', str(binary)], check=True, timeout=60)
            cls.binaries.append(binary)

    def run_camera(self, mode, setting, messages):
        for binary in self.binaries:
            with self.subTest(mode=mode, setting=setting, host=binary.name):
                result = subprocess.run([binary, mode, setting], capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)
                lines = ['[mag] Vertical field of view: 65'] if setting == '65' else []
                self.assertEqual(result.stderr.splitlines(), lines + ['[mag] Wide view ' + m for m in messages])

    def test_off_and_unavailable(self):
        for mode in ('absent', '', '0'):
            for fov_value in ('55', '65'):
                self.run_camera(mode, fov_value, [])
        for mode in ('short', 'null', '2', '32', '1 '):
            self.run_camera(mode, '55', ['unavailable (requires 1 or 32:9 and camera memory)'])

    def test_resize_and_consumers(self):
        for mode, cap in (('1', '64:27'), ('32:9', '32:9')):
            changes = ['64:27'] if mode == '1' else ['32:9', '64:27']
            for setting in ('55', '65'):
                self.run_camera(mode, setting, ['enabled up to ' + cap + ' when a window attaches'] +
                                ['aspect ' + pair for pair in changes + ['3001:1440', '16:9']])


class HostWiring(unittest.TestCase):
    def build(self, root, source):
        binary = root / ('fixture.exe' if os.name == 'nt' else 'fixture')
        fixture = root / 'fixture.cpp'
        fixture.write_text(source)
        subprocess.run([os.environ.get('CXX', 'c++'), '-std=c++17', '-Wall', '-Wextra', '-Werror',
                        '-I' + str(root), '-I' + str(ROOT / 'src'), str(fixture), '-o', str(binary)],
                       check=True, timeout=60)
        return binary

    def test_unavailable_and_launcher(self):
        main = (ROOT / 'src/main.cpp').read_text()
        end = main.index('    if (auto start = mag_extension()->start)')
        start = main.rindex('#ifdef MAG_V212_WIDE_VIEW', 0, end)
        with tempfile.TemporaryDirectory() as tmp:
            for guard, expected in (('MAG_V1_ENGINE', 'ignored on retail v1.0'),
                                    ('MAG_V212_ENGINE', 'unavailable with this lift or presenter'),
                                    ('LAUNCHER', '')):
                source = ('#include <stdio.h>\n#include <stdlib.h>\n#include <string.h>\n#define ' + guard +
                          ' 1\nint main(){\n' + main[start:end] + '}\n')
                exe = self.build(Path(tmp), source)
                for mode in ('', '0', '1', '32:9'):
                    run = subprocess.run([exe], env=dict(os.environ, MAG_WIDE_VIEW=mode),
                                         check=True, capture_output=True, text=True, timeout=10)
                    message = '[mag] Wide view ' + expected + '\n' if expected and mode in ('1', '32:9') else ''
                    self.assertEqual(run.stderr, message)

    def test_vulkan_owner(self):
        # Compile both real host paths against fake physical-pixel APIs.
        source = '''
#include <cassert>
#include "v212_wide_view.h"
static bool enabled, hidden;
static int forwarded, samples, queries, handle;
extern "C" int mag_wide_enabled() { return enabled; }
extern "C" void mag_sdk_set_game_window(void* w) { assert(!w || w == &handle); ++forwarded; }
extern "C" double mag_wide_drawable(int w, int h) {
    if (samples++ == 0) assert(w == 3440 && h == 1440);
    else assert(w == 0 && h == 0);
    return 16.0/9;
}
#undef _WIN32
#ifdef TEST_WIN32
#define _WIN32 1
using HWND = void*;
struct RECT { int left, top, right, bottom; };
bool IsIconic(HWND w) { assert(w == &handle); return hidden; }
bool GetClientRect(HWND w, RECT* r) { assert(w == &handle); ++queries; *r = {0,0,3440,1440}; return true; }
#define attach osk_native_win32_set_window
#else
using SDL_Window = void;
enum { SDL_WINDOW_HIDDEN = 1, SDL_WINDOW_MINIMIZED = 2 };
int SDL_GetWindowFlags(void* w) { assert(w == &handle); return hidden ? SDL_WINDOW_MINIMIZED : 0; }
void SDL_Vulkan_GetDrawableSize(void* w, int* x, int* y) {
    assert(w == &handle); ++queries; *x = 3440; *y = 1440;
}
#define attach osk_native_sdl_set_window
#endif
#include "v212_wide_window.cpp"
int main() {
    attach(&handle);
    mag::poll_wide_window();
    assert(forwarded == 1 && !queries && !samples);
    enabled = true;
    attach(&handle);
    mag::poll_wide_window();
    hidden = true;
    mag::poll_wide_window();
    attach(nullptr);
    mag::poll_wide_window();
    assert(forwarded == 3 && queries == 1 && samples == 3);
}
'''
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'SDL2').mkdir()
            for name in ('windows.h', 'SDL2/SDL.h', 'SDL2/SDL_vulkan.h'):
                (root / name).touch()
            for prefix in ('', '#define TEST_WIN32\n'):
                subprocess.run([self.build(root, prefix + source)], check=True, timeout=10)

    def test_metal_fit_uses_parent_pixels_and_accepted_ratio(self):
        # Exercise resizeLayer's arithmetic with plain values. No AppKit or UI.
        mac = (ROOT / 'src/player_settings_macos.m').read_text()
        start = mac.index('    CGFloat width=bounds.size.width', mac.index('- (void)resizeLayer'))
        fit = mac[start:mac.index('    if(CGRectEqualToRect', start)]
        source = '''
#include <cassert>
#include <cmath>
#define MAG_V212_WIDE_VIEW 1
#define MAX(a,b) ((a)>(b)?(a):(b))
using CGFloat = double;
struct CGSize { double width,height; };
struct CGRect { double x,y,width,height; };
CGSize CGSizeMake(double x,double y) { return {x,y}; }
CGRect CGRectMake(double x,double y,double w,double h) { return {x,y,w,h}; }
struct { bool miniaturized,visible; } _gameWindow{false,true};
static double accepted;
static int w,h;
bool mag_wide_enabled() { return accepted != 0; }
double mag_wide_drawable(int x,int y) { w=x; h=y; return accepted; }
void test(CGSize parent,double scale,CGFloat expectedWidth,CGFloat expectedHeight) {
    struct { CGSize size; } bounds{parent};
''' + fit + '''
    assert(size.width==expectedWidth && size.height==expectedHeight);
    assert(std::abs(frame.x*2 + frame.width - parent.width)<1e-6);
    assert(std::abs(frame.y*2 + frame.height - parent.height)<1e-6);
}
int main() {
    test({1720,720},2,2560,1440);
    assert(!w && !h);
    accepted=64.0/27;
    test({1720,720},2,3413,1440);
    assert(w==3440 && h==1440);
    test({1920,1200},1,1920,810);
    accepted=16.0/9;
    test({1920,1200},1,1920,1080);
    accepted=32.0/9;
    test({2560,720},2,5120,1440);
    _gameWindow.miniaturized=true;
    test({2560,720},2,5120,1440);
    assert(!w && !h);
}
'''
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run([self.build(Path(tmp), source)], check=True, timeout=10)
