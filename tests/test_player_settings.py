"""Exercise native settings without game files or a guest process."""
import hashlib
import os
import pathlib
import platform
import shutil
import subprocess
import tempfile
import unittest

from tests.test_player_settings_portable import RETAIL_LIKE, synthetic_archive
from tools import psarc

ROOT = pathlib.Path(__file__).resolve().parents[1]


@unittest.skipUnless(platform.system() == 'Darwin', 'native macOS settings')
class PlayerSettingsTests(unittest.TestCase):
    @staticmethod
    def debug_object(folder):
        # The panel's Debug page calls src/player_settings_debug.cpp (C++): an object for the
        # Objective-C link, which then needs libc++.
        obj = pathlib.Path(folder) / 'player_settings_debug.o'
        subprocess.run(['xcrun', 'clang++', '-std=c++20', '-Wall', '-Wextra', '-Werror', '-I' + str(ROOT / 'src'), '-c',
                        str(ROOT / 'src/player_settings_debug.cpp'), '-o', str(obj)], check=True, capture_output=True, timeout=60)
        return [str(obj), '-lc++']

    def test_debug_page_switch_and_logs_folder(self):
        """The C interface the macOS panel's Debug page uses (src/player_settings_debug.h), headless."""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            source = root / 'debug.m'
            source.write_text(r"""
#import <Foundation/Foundation.h>
#include "player_settings_debug.h"
#include "player_settings_text.h"
#include <assert.h>
#include <stdlib.h>
#include <string.h>
int main(int argc, char **argv) { @autoreleasepool {
    assert(argc == 2);
    NSString *folder = [NSString stringWithUTF8String:argv[1]];
    NSString *settings = [folder stringByAppendingPathComponent:@"settings.json"];
    NSString *trace = [folder stringByAppendingPathComponent:@MAG_CONTROLS_TRACE_FILE];
    assert(!mag_settings_debug_switch("controls_trace", settings.fileSystemRepresentation));
    assert(mag_settings_set_debug_switch("controls_trace", settings.fileSystemRepresentation, 1));
    assert([NSFileManager.defaultManager fileExistsAtPath:trace] && mag_settings_debug_switch("controls_trace", settings.fileSystemRepresentation));
    assert(mag_settings_set_debug_switch("controls_trace", settings.fileSystemRepresentation, 0) && ![NSFileManager.defaultManager fileExistsAtPath:trace]);
    char logs[4096];
    unsetenv("MAG_PLAYER_LOGS_ROOT"); assert(!mag_settings_logs_folder(logs, sizeof logs));
    setenv("MAG_PLAYER_LOGS_ROOT", "/tmp/mag logs", 1); assert(mag_settings_logs_folder(logs, sizeof logs) && !strcmp(logs, "/tmp/mag logs"));
    assert(!mag_settings_logs_folder(logs, 4));  // does not fit
    puts("debug page interface passed");
} }
""")
            binary = root / 'debug-test'
            result = subprocess.run(['xcrun', 'clang++', '-std=c++20', '-c', str(ROOT / 'src/player_settings_debug.cpp'), '-I' + str(ROOT / 'src'),
                                     '-Wall', '-Wextra', '-Werror', '-o', str(root / 'debug.o')], capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr)
            result = subprocess.run(['xcrun', 'clang', '-fobjc-arc', '-Wall', '-Wextra', '-Werror', '-I' + str(ROOT / 'src'), str(source),
                                     str(root / 'debug.o'), '-lc++', '-framework', 'Foundation', '-o', str(binary)],
                                    capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr)
            result = subprocess.run([str(binary), tmp], capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('debug page interface passed', result.stdout)

    def test_validation_atomic_save_and_corrupt_file_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = pathlib.Path(tmp) / 'settings-test'
            result = subprocess.run([
                'xcrun', 'clang', '-fobjc-arc', '-Wall', '-Wextra', '-Werror',
                '-I' + str(ROOT / 'src'), str(ROOT / 'tests/player_settings_store.m'),
                str(ROOT / 'src/player_settings_store.m'), '-framework', 'Foundation',
                '-o', str(binary)], capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            result = subprocess.run([str(binary), tmp], capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('settings validation and persistence passed', result.stdout)

    def test_native_panel_apply_cancel_and_display_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = pathlib.Path(tmp) / 'window-test'
            result = subprocess.run([
                'xcrun', 'clang', '-fobjc-arc', '-Wall', '-Wextra', '-Werror',
                '-Wno-unused-parameter', '-I' + str(ROOT / 'src'),
                str(ROOT / 'tests/player_settings_window.m'),
                str(ROOT / 'src/player_settings_store.m'), str(ROOT / 'src/player_settings_macos.m'),
                *self.debug_object(tmp), '-framework', 'AppKit', '-framework', 'QuartzCore', '-o', str(binary)],
                capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            result = subprocess.run([str(binary), tmp], capture_output=True, text=True, timeout=25)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('native panel apply/cancel/keep/revert/timeout passed', result.stdout)

    def test_native_update_skip_and_restore_confirmation(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = pathlib.Path(tmp) / 'updates-test'
            build = subprocess.run(['xcrun', 'clang', '-fobjc-arc', '-Wall', '-Wextra', '-Werror',
                '-Wno-unused-parameter', '-I' + str(ROOT / 'src'), str(ROOT / 'tests/player_settings_updates.m'),
                str(ROOT / 'src/player_settings_store.m'), str(ROOT / 'src/player_settings_macos.m'),
                *self.debug_object(tmp), '-framework', 'AppKit', '-framework', 'QuartzCore', '-o', str(binary)],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(build.returncode, 0, build.stderr)
            result = subprocess.run([str(binary), tmp], capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('native update controls passed', result.stdout)

    def test_native_panel_reports_rows(self):
        # Headless: the window is never ordered front and the application may not activate.
        with tempfile.TemporaryDirectory() as tmp:
            binary = pathlib.Path(tmp) / 'reports-test'
            result = subprocess.run([
                'xcrun', 'clang', '-fobjc-arc', '-Wall', '-Wextra', '-Werror',
                '-Wno-unused-parameter', '-I' + str(ROOT / 'src'),
                str(ROOT / 'tests/player_settings_reports.m'),
                str(ROOT / 'src/player_settings_store.m'), str(ROOT / 'src/player_settings_macos.m'),
                *self.debug_object(tmp), '-framework', 'AppKit', '-framework', 'QuartzCore', '-o', str(binary)],
                capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            result = subprocess.run([str(binary), tmp], capture_output=True, text=True, timeout=25)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('native panel reports rows passed', result.stdout)

    def test_native_panel_voice_rows(self):
        # Headless, with and without the voice service: the window is never ordered front.
        for supported in ('0', '1'):
            with self.subTest(voice=supported), tempfile.TemporaryDirectory() as tmp:
                binary = pathlib.Path(tmp) / 'voice-test'
                result = subprocess.run([
                    'xcrun', 'clang', '-fobjc-arc', '-Wall', '-Wextra', '-Werror',
                    '-Wno-unused-parameter', '-DMAG_PLAYER_VOICE_SUPPORTED=' + supported, '-I' + str(ROOT / 'src'),
                    str(ROOT / 'tests/player_settings_voice.m'),
                    str(ROOT / 'src/player_settings_store.m'), str(ROOT / 'src/player_settings_macos.m'),
                    *self.debug_object(tmp), '-framework', 'AppKit', '-framework', 'QuartzCore', '-o', str(binary)],
                    capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr)
                result = subprocess.run([str(binary), tmp], capture_output=True, text=True, timeout=25)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('native panel voice rows passed', result.stdout)

    def test_native_panel_render_scale_row_without_the_adapter(self):
        # Headless, as a retail 2.12 build compiles the panel: the window is never ordered front.
        with tempfile.TemporaryDirectory() as tmp:
            binary = pathlib.Path(tmp) / 'render-scale-test'
            result = subprocess.run([
                'xcrun', 'clang', '-fobjc-arc', '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter',
                '-DMAG_RETAIL_V212=1', '-DMAG_PLAYER_RENDER_SCALE_SUPPORTED=0', '-I' + str(ROOT / 'src'),
                str(ROOT / 'tests/player_settings_render_scale.m'),
                str(ROOT / 'src/player_settings_store.m'), str(ROOT / 'src/player_settings_macos.m'),
                *self.debug_object(tmp), '-framework', 'AppKit', '-framework', 'QuartzCore', '-o', str(binary)],
                capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            result = subprocess.run([str(binary), tmp], capture_output=True, text=True, timeout=25)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('native panel render scale row passed', result.stdout)

    def _build_runtime_fixture(self,root,v212=False):
        (root/'libs/input').mkdir(parents=True);(root/'SDL2').mkdir()
        (root/'libs/input/pad_macos.h').write_text('''#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif
typedef struct { uint16_t buttons; uint8_t analog_lx,analog_ly,analog_rx,analog_ry; } PS3RecompMacOSPadState;
PS3RecompMacOSPadState ps3recomp_pad_macos_state(void);
uint16_t ps3recomp_pad_macos_buttons(void);
#ifdef __cplusplus
}
#endif
''')
        (root/'SDL2/SDL.h').write_text('''#include <stdint.h>
typedef uint8_t Uint8; typedef int16_t Sint16; typedef struct SDL_GameController SDL_GameController;
typedef enum { SDL_CONTROLLER_BUTTON_A } SDL_GameControllerButton;
typedef enum { SDL_CONTROLLER_AXIS_LEFTX } SDL_GameControllerAxis;
typedef enum { SDL_FALSE,SDL_TRUE } SDL_bool;
#ifdef __cplusplus
extern "C" {
#endif
Uint8 SDL_GameControllerGetButton(SDL_GameController*,SDL_GameControllerButton);
Sint16 SDL_GameControllerGetAxis(SDL_GameController*,SDL_GameControllerAxis);
void SDL_GameControllerUpdate(void);
SDL_GameController* SDL_GameControllerOpen(int);
void SDL_GameControllerClose(SDL_GameController*);
SDL_bool SDL_GameControllerGetAttached(SDL_GameController*);
void SDL_GameControllerSetPlayerIndex(SDL_GameController*,int);
#ifdef __cplusplus
}
#endif
''')
        (root/'sdata_decrypt.h').write_text('#include <stddef.h>\n#include <stdint.h>\nstatic inline uint8_t* sdata_decrypt(const uint8_t*,size_t,size_t*) { return NULL; }\n')
        sdk=root/'sdk';(sdk/'runtime/ppu').mkdir(parents=True)
        shutil.copytree(root/'libs',sdk/'libs');shutil.copytree(root/'SDL2',sdk/'SDL2')
        (sdk/'libs/video').mkdir()
        shutil.copyfile(ROOT/'tests/player_render_backend_fixture.h',sdk/'libs/video/rsx_draw_engine.h')
        (sdk/'libs/video/rsx_metal_backend.m').write_text('''#include "rsx_draw_engine.h"
void fixture_video_unregister(void) { rsx_draw_engine_set_backend(0); }
''')
        (sdk/'libs/video/rsx_draw_engine.c').write_text('''#include "rsx_draw_engine.h"
void rsx_draw_engine_set_backend(const rsx_draw_backend *backend) { (void)backend; }
''')
        shutil.copyfile(root/'sdata_decrypt.h',sdk/'runtime/ppu/sdata_decrypt.h')
        (sdk/'libs/input/cellPad.c').write_text('''#include <SDL2/SDL.h>
int fixture_input_button(void) { return SDL_GameControllerGetButton(0,SDL_CONTROLLER_BUTTON_A); }
int fixture_input_axis(void) { return SDL_GameControllerGetAxis(0,SDL_CONTROLLER_AXIS_LEFTX); }
''')
        (sdk/'libs/input/pad_macos.m').write_text('''#include "pad_macos.h"
int fixture_pad_held = 1;
PS3RecompMacOSPadState ps3recomp_pad_macos_state(void) {
    return fixture_pad_held ? (PS3RecompMacOSPadState){7,10,20,30,40} : (PS3RecompMacOSPadState){0,128,128,128,128};
}
uint16_t ps3recomp_pad_macos_buttons(void) { return fixture_pad_held ? 7 : 0; }
''')
        (sdk/'CMakeLists.txt').write_text('''add_library(ps3recomp_runtime STATIC libs/input/cellPad.c libs/input/pad_macos.m libs/video/rsx_metal_backend.m libs/video/rsx_draw_engine.c)
target_include_directories(ps3recomp_runtime PUBLIC "${CMAKE_CURRENT_SOURCE_DIR}")
''')
        # Retail 2.12: the target's own build switches, the SDK's HDD file overlay capability, the
        # 2.12 driver and the made-up settings member's identity.
        target, test, definitions = '', 'player_settings_runtime.mm', 'MAG_CMAKE_INPUT_FIXTURE=1'
        if v212:
            (sdk/'include/ps3emu').mkdir(parents=True)
            (sdk/'include/ps3emu/vfs_overlay.h').write_text('#define PS3RECOMP_HDD0_OVERLAY_VERSION 1\n')
            target = (f'set(MAG_RETAIL_TARGET retail-v2.12 CACHE STRING "")\nset(MAG_V212_EXPERIMENTAL_BUILD ON CACHE BOOL "")\n'
                      f'include("{ROOT}/cmake/MagRetailTarget.cmake")\n')
            test = 'player_settings_runtime_v212.mm'
            definitions = f'MAG_RETAIL_V212=1 MAG_PLAYER_SETTINGS_MEMBER_SHA256="{hashlib.sha256(RETAIL_LIKE).hexdigest()}"'
        (root/'CMakeLists.txt').write_text(f'''cmake_minimum_required(VERSION 3.20)
{target}project(MAGSettingsFixture LANGUAGES C CXX OBJC OBJCXX)
set(CMAKE_CXX_STANDARD 20)
add_subdirectory(sdk)
add_executable(runtime-test "{ROOT}/tests/{test}")
target_include_directories(runtime-test PRIVATE "{ROOT}/src")
target_compile_definitions(runtime-test PRIVATE {definitions})
target_compile_options(runtime-test PRIVATE -Wall -Wextra -Werror -Wno-unused-parameter)
target_link_libraries(runtime-test PRIVATE ps3recomp_runtime)
include("{ROOT}/cmake/MagPlayerSettings.cmake")
mag_enable_player_settings(runtime-test "${{CMAKE_CURRENT_SOURCE_DIR}}/sdk")
''')
        for command in (['cmake','-S',str(root),'-B',str(root/'build')],
                        ['cmake','--build',str(root/'build'),'--parallel','2']):
            result=subprocess.run(command,capture_output=True,text=True,timeout=45)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        return root/'build/runtime-test'

    def test_packaged_controls_fixture_builds_without_a_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(self._build_runtime_fixture(pathlib.Path(tmp)).is_file())

    def test_v212_fixture_builds_with_the_hdd_overlay_and_no_render_scale(self):
        """A retail 2.12 build links MAG Settings with the HDD settings overlay and no Metal render-scale adapter."""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            self.assertTrue(self._build_runtime_fixture(root, v212=True).is_file())
            names = {path.name for path in (root / 'build/CMakeFiles/runtime-test.dir').rglob('*.o')}
            self.assertIn('player_server_overlay_portable.cpp.o', names)
            self.assertNotIn('player_server_overlay.mm.o', names)
            self.assertNotIn('player_render_scale.cpp.o', names)
            self.assertIn('mag_picture_marker.cpp.o', names)
            flags = (root / 'build/sdk/CMakeFiles/ps3recomp_runtime.dir/flags.make').read_text()
            self.assertIn('rsx_draw_engine_set_backend=mag_picture_marker_set_backend', flags)
            self.assertNotIn('mag_player_set_render_backend', flags)

    def test_v212_runtime_snapshot_and_hdd_overlay(self):
        """Headless: setup skipped, no window. The server choice becomes PS3_HDD0_OVERLAY."""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / 'fixture').mkdir()
            binary = self._build_runtime_fixture(root / 'fixture', v212=True)
            hdd, disc = root / 'hdd0', root / 'disc'
            archive = hdd / 'game/BCUS98110/USRDIR/tpps.psarc.sdat'
            archive.parent.mkdir(parents=True)
            archive.write_bytes(synthetic_archive(RETAIL_LIKE))
            (disc / 'PS3_GAME').mkdir(parents=True)
            work = root / 'work'
            work.mkdir()
            env = {k: v for k, v in os.environ.items() if not k.startswith(('MAG_', 'PS3'))}
            result = subprocess.run([str(binary), str(work), str(hdd), str(disc)], env=env,
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('2.12 runtime snapshot and HDD settings overlay passed', result.stdout)
            self.assertIn('Rendering resolution 200%', result.stderr)
            payload = psarc.parse((work / 'owned/server-v212/overlay' / archive.relative_to(hdd)).read_bytes())[2](1)
            self.assertTrue(payload.startswith(RETAIL_LIKE))
            self.assertIn(b'MAPSServerAddr = "127.0.0.1"', payload)
            # Not the 2.12 public world: a blank port keeps the game's own (mag::maps_tcp_port).
            self.assertNotIn(b'MAPSServerTCPPort', payload)
            self.assertTrue(payload.rstrip().endswith(b'MAGClientNetConfig.CheckEntitlements = true'))

    def test_packaged_opt_in_snapshot_menu_and_input_ownership(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary=self._build_runtime_fixture(pathlib.Path(tmp))
            result=subprocess.run([str(binary),tmp],capture_output=True,text=True,timeout=15)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertIn('runtime snapshot, settings menu and input ownership passed',result.stdout)
