"""Synthetic wide camera, presentation, consumer lifetimes and lift provenance."""
import io
import json
import os
from pathlib import Path
import shutil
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
        restored = hooked.replace(wide.INCLUDE, '')
        for name in wide.FUNCTIONS:
            self.assertEqual(hooked.count(wide.scope(name)), 1)
            restored = wide.strip_body(restored, name)
        self.assertEqual(restored, source)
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
            for bad in (source, hooked * 2, hooked.replace(wide.scope('00474954'), ''),
                        hooked.replace('00474954', '00474958'), hooked.replace('mag_wide_scope', 'other')):
                path.write_text(bad)
                with self.assertRaises(ValueError):
                    wide.validate_lift(tmp, record, fov.ELF)

    def test_finished_lift_checks_scopes_and_tail_exits(self):
        # A trampoline in the caller is safe. Only an exit from a guarded body
        # would restore the aspect before the continuation runs.
        caller = common.signature('00474940') + '\n    g_trampoline_fn = func_00474954;\n}\n'
        source = caller + consumers().replace('consumer_body(ctx);',
                                               'if (g_trampoline_fn == nullptr) consumer_body(ctx);')
        hooked = wide.instrument_source(source, fov.ELF)
        record = dict(status='complete', exit_code=0, audit_exit=0, target='retail-v2.12',
                      elf_sha256=fov.ELF, lifter_role='lifter-ppu-v212', sdk_revision=fov.LIFTER)
        for stage in (fov, wide):
            record[stage.KEY] = stage.review_record(fov.ELF, fov.LIFTER)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / 'ppu_recomp_000.cpp'

            def validate(text):
                # Rehash even the broken inputs so only the scope check can reject them.
                text += fov.instrument_source(synthetic_calls(), fov.ELF)
                path.write_bytes(text.encode())
                record['outputs'] = {path.name: common.sha256_text(text)}
                (root / 'provenance.json').write_text(json.dumps(record))
                validate_lift(root, fov.ELF, 'retail-v2.12')

            validate(hooked)
            with self.assertRaisesRegex(ValueError, 'Misplaced wide view scope'):
                validate(hooked.replace(wide.scope('00465A04'), ''))
            for name in wide.FUNCTIONS:
                with self.subTest(function=name):
                    entry = common.signature(name)
                    tail = '\n    if (ctx) { g_trampoline_fn\t=func_00000000; return; }'
                    with self.assertRaisesRegex(ValueError, 'trampoline exit in ' + name):
                        wide.instrument_source(source.replace(entry, entry + tail), fov.ELF)
                    with self.assertRaisesRegex(ValueError, 'trampoline exit in ' + name):
                        validate(hooked.replace(wide.scope(name), wide.scope(name) + tail))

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
        scope = wide.scope('00474954')
        with self.assertRaisesRegex(ValueError, 'does not match its pin'):
            prepare(base.replace(scope, scope + 'changed();\n', 1))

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
                            *flags, *([] if os.name == 'nt' else ['-pthread']),
                            '-I' + str(root), '-I' + str(ROOT / 'src'), str(source),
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
                                ['aspect ' + pair for pair in changes] +
                                ['off projection thread, first 00C6FE48, counts '
                                 '00474954=2 00462E54=3 00465A04=4 00C6FE48=1',
                                 'aspect 3001:1440', 'aspect 16:9'])


class HostWiring(unittest.TestCase):
    @unittest.skipUnless(shutil.which('cmake') and shutil.which('ninja'), 'cmake and ninja required')
    def test_cmake_renames_only_the_selected_sdk_keyboard(self):
        # Configure the real block with an SDK subdirectory. The rename must
        # land in that directory's source properties, outside the wrapper.
        cmake = (ROOT / 'CMakeLists.txt').read_text()
        start = cmake.index('    set(_mag_wide_host "")')
        block = cmake[start:cmake.index('    string(JSON _mag_anim_hooks', start)]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sdk = root / 'sdk'
            (sdk / 'libs/misc').mkdir(parents=True)
            (sdk / 'CMakeLists.txt').touch()
            for host in ('win32', 'sdl'):
                (sdk / f'libs/misc/osk_{host}.c').touch()
            (root / 'src').mkdir()
            for name in ('main.cpp', 'v212_wide_view.cpp', 'v212_wide_window.cpp'):
                (root / 'src' / name).touch()
            (root / 'CMakeLists.txt').write_text('''
cmake_minimum_required(VERSION 3.20)
project(wide CXX)
set(PS3RECOMP_DIR "${CMAKE_CURRENT_SOURCE_DIR}/sdk")
add_subdirectory(sdk)
add_library(wide OBJECT src/main.cpp)
set(APPLE OFF)
set(WIN32 "${TEST_WINDOWS}")
set(CMAKE_SYSTEM_NAME Linux)
set(PS3RECOMP_RSX_VULKAN ON)
set(PS3RECOMP_NATIVE_OSK_WINDOWS ON)
set(PS3RECOMP_NATIVE_OSK_SDL ON)
set(_mag_lift_record [[{"v212_wide_hooks":{}}]])
''' + block + '''
foreach(host win32 sdl)
    get_source_file_property(rename "sdk/libs/misc/osk_${host}.c" DIRECTORY sdk COMPILE_DEFINITIONS)
    file(WRITE "${CMAKE_BINARY_DIR}/${host}.txt" "${rename}")
endforeach()
''')
            build = root / 'build'
            for selected in ('win32', 'sdl', None):
                with self.subTest(selected=selected):
                    result = subprocess.run(['cmake', '-S', root, '-B', build, '-G', 'Ninja',
                                             '-DTEST_WINDOWS=' + str(selected == 'win32'),
                                             '-D_mag_fov_missing=' + str(selected is None)],
                                            capture_output=True, text=True, timeout=60)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    for host in ('win32', 'sdl'):
                        expected = f'osk_native_{host}_set_window=mag_sdk_set_game_window'
                        self.assertEqual((build / f'{host}.txt').read_text(),
                                         expected if host == selected else 'NOTFOUND')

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

    def test_metal_rollback_preserves_the_new_fit_only_when_enabled(self):
        mac = (ROOT / 'src/player_settings_macos.m').read_text()
        start = mac.index('    [self resizeLayer];', mac.index('- (void)restoreDisplay {'))
        rollback = mac[start:mac.index('\n}', start)]
        source = '''
#define MAG_V212_WIDE_VIEW 1
struct { int drawableSize; operator bool() const { return true; } } _metal;
constexpr int _oldDrawable = 2560;
bool enabled;
bool mag_wide_enabled() { return enabled; }
void restore() {
''' + rollback.replace('[self resizeLayer]', '_metal.drawableSize = 3413') + '''
}
int main() {
    restore();
    if (_metal.drawableSize != _oldDrawable) return 1;
    enabled = true;
    restore();
    if (_metal.drawableSize != 3413) return 2;
}
'''
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run([self.build(Path(tmp), source)], timeout=10)
            self.assertEqual(result.returncode, 0, 'rollback must keep the refitted drawable only in wide mode')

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
