"""cmake/MagControls.cmake: default-off option and the checks on a prepared lift."""
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / 'tests/fixtures/cmake_game_controls'


def tool_hashes():
    return {path.relative_to(ROOT).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted((ROOT / 'tools/render_hooks').glob('*.py'))}


@unittest.skipUnless(shutil.which('cmake') and shutil.which('ninja'), 'cmake and ninja required')
class GameControlsBuild(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='mag-game-controls-'))
        self.addCleanup(shutil.rmtree, self.tmp)
        self.recomp = self.tmp / 'recomp'
        self.recomp.mkdir()
        for name in ('ppu_recomp_000.cpp', 'ppu_recomp_001.cpp'):
            (self.recomp / name).write_text('// synthetic\n')
        # A synthetic stand-in for the ps3recomp runtime directory and target.
        self.sdk = self.tmp / 'sdk'
        for path in self.SDK_SOURCES:
            (self.sdk / path).parent.mkdir(parents=True, exist_ok=True)
            (self.sdk / path).write_text('/* synthetic */\n')
        (self.sdk / 'CMakeLists.txt').write_text(
            f'add_library(ps3recomp_runtime STATIC EXCLUDE_FROM_ALL {" ".join(self.SDK_SOURCES)})\n')

    def record(self, stages=('controls',), tools=None):
        hooks = dict(schema_version=1, stages=list(stages), changed_outputs=['ppu_recomp_001.cpp'],
                     tools=tool_hashes() if tools is None else tools)
        (self.recomp / 'provenance.json').write_text(json.dumps({'status': 'complete', 'render_adapter_hooks': hooks}))

    def configure(self, *options, image='mage_g', expected=0):
        shutil.rmtree(self.tmp / 'build', ignore_errors=True)
        result = subprocess.run(['cmake', '-S', str(FIXTURE), '-B', str(self.tmp / 'build'), '-G', 'Ninja',
                                 f'-DMAG_REPO={ROOT}', f'-DMAG_IMAGE={image}', f'-DRECOMP_DIR={self.recomp}',
                                 f'-DPS3RECOMP_DIR={self.sdk}', *options], capture_output=True, text=True)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def report(self):
        return dict(line.split('=', 1) for line in (self.tmp / 'build/controls.txt').read_text().splitlines())

    def runtime_sources(self, report):
        return {Path(entry).name for entry in report['runtime'].split(';')}

    SDK_SOURCES = ('libs/input/cellPad.c', 'libs/input/pad_sdl_keyboard.c', 'libs/video/rsx_vulkan_backend.c',
                   'libs/video/rsx_d3d12_backend.c')
    SDK_NAMES = {Path(path).name for path in SDK_SOURCES}
    SDL_SEAMS = {'player_input_sdl_pad.c', 'player_input_sdl_keyboard.c'}
    WIN32_SEAMS = {'player_input_win32_pad.c', 'player_input_win32_window.c'}
    DESKTOP_BACKENDS = {'player_input_desktop_sdl.cpp', 'player_input_desktop_win32.cpp',
                        'mag_game_controls_desktop_none.cpp'}

    def assert_sdk_untouched(self, report, names=None):
        for name in names or self.SDK_NAMES:
            self.assertEqual(report[f'sdk:{name}'], 'NOTFOUND', name)

    def test_default_off_adds_nothing_and_reads_no_lift(self):
        self.configure()  # No provenance.json exists: the default must not read it.
        report = self.report()
        self.assertEqual(report['receipt'], '')
        self.assertEqual(report['sources'], str(self.tmp / 'build/fixture.cpp'))
        self.assertEqual(report['lifted'], 'ppu_recomp_000.cpp:NOTFOUND;ppu_recomp_001.cpp:NOTFOUND')
        self.assertIn('MAG_GAME_CONTROLS:BOOL=OFF', (self.tmp / 'build/CMakeCache.txt').read_text())
        self.assertEqual(self.runtime_sources(report), self.SDK_NAMES)
        self.assert_sdk_untouched(report)

    def test_launcher_image_is_left_alone(self):
        self.configure('-DMAG_GAME_CONTROLS=ON', image='EBOOT')
        self.assertEqual(self.report()['receipt'], '')

    def test_non_macos_launcher_excludes_catalog_even_with_rust_input(self):
        for retail in ('FALSE', 'TRUE'):
            with self.subTest(v212=retail):
                self.configure('-DFIXTURE_APPLE=FALSE', '-DMAG_GAME_CONTROLS=ON', '-DMAG_INPUT_RUST=ON',
                               '-DMAG_RETAIL_V212=' + retail, image='EBOOT')
                report = self.report()
                self.assertEqual(report['sources'], str(self.tmp / 'build/fixture.cpp'))
                self.assertEqual(report['setup'], 'NOTFOUND')
                self.assertEqual(report['receipt'], '')

    def test_macos_launcher_offers_controls_without_gameplay_hooks(self):
        for retail in ('FALSE', 'TRUE'):
            with self.subTest(v212=retail):
                self.configure('-DFIXTURE_APPLE=TRUE', '-DMAG_GAME_CONTROLS=ON', '-DMAG_INPUT_RUST=ON',
                               '-DMAG_RETAIL_V212=' + retail, image='EBOOT')
                report = self.report()
                self.assertEqual(report['setup'], 'MAG_CONTROLS_SETUP=1')
                self.assertEqual({Path(f).name for f in report['sources'].split(';')},
                                 {'fixture.cpp', 'mag_game_controls_catalog.cpp'})
                self.assertIn('controls-catalog=', report['receipt'])
                self.assertEqual(report['lifted'], 'ppu_recomp_000.cpp:NOTFOUND;ppu_recomp_001.cpp:NOTFOUND')
                self.assert_sdk_untouched(report)

    def test_requires_the_rust_engine_and_a_controls_lift(self):
        self.assertIn('MAG_INPUT_RUST', self.configure('-DMAG_GAME_CONTROLS=ON', expected=1).stderr)
        self.assertIn('--stage controls', self.configure('-DMAG_GAME_CONTROLS=ON', '-DMAG_INPUT_RUST=ON', expected=1).stderr)
        self.record(stages=['configuration'])
        self.assertIn('without the controls hook stage',
                      self.configure('-DMAG_GAME_CONTROLS=ON', '-DMAG_INPUT_RUST=ON', expected=1).stderr)
        self.record(tools={name: '0' * 64 for name in tool_hashes()})
        self.assertIn('prepared by a different', self.configure('-DMAG_GAME_CONTROLS=ON', '-DMAG_INPUT_RUST=ON', expected=1).stderr)

    def test_prepared_lift_adds_the_adapter_guard_and_receipt(self):
        self.record()
        self.configure('-DMAG_GAME_CONTROLS=ON', '-DMAG_INPUT_RUST=ON')
        report = self.report()
        sources = report['sources'].split(';')
        self.assertIn(str(ROOT / 'src/game_controls/mag_game_controls_adapter.cpp'), sources)
        self.assertIn(str(ROOT / 'src/game_controls/mag_game_controls_aim_marker.cpp'), sources)
        self.assertIn(str(ROOT / 'src/game_controls/mag_game_controls_runtime.cpp'), sources)
        self.assertEqual(report['lifted'], 'ppu_recomp_000.cpp:NOTFOUND;ppu_recomp_001.cpp:MAG_GAME_CONTROLS_HOOKS=1')
        names = {entry.split('=', 1)[0] for entry in report['receipt'].split(';')}
        self.assertEqual(names, {'game-controls-sources', 'game-controls-build'})
        names = {Path(entry).name for entry in sources}
        if sys.platform == 'darwin':
            # macOS: the player settings module brings the desktop backend and SDK seams.
            self.assertFalse(names & self.DESKTOP_BACKENDS)
            self.assert_sdk_untouched(report)
        elif sys.platform == 'win32':
            self.assertEqual(names & self.DESKTOP_BACKENDS, {'player_input_desktop_win32.cpp'})
        else:
            self.assertEqual(names & self.DESKTOP_BACKENDS, {'player_input_desktop_sdl.cpp'})

    V212_TOOLS = ('tools/render_hooks/common.py', 'tools/render_hooks/controls.py', 'tools/v212_controls_hooks.py')

    def record_v212(self, target='retail-v2.12', tools=None):
        hooks = dict(schema_version=1, stages=['controls'], target=target, changed_outputs=['ppu_recomp_001.cpp'],
                     tools=tools or {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in self.V212_TOOLS})
        (self.recomp / 'provenance.json').write_text(json.dumps({'status': 'complete', 'v212_controls_hooks': hooks}))

    def test_v212_needs_its_own_controls_record(self):
        options = ('-DMAG_GAME_CONTROLS=ON', '-DMAG_INPUT_RUST=ON', '-DMAG_RETAIL_V212=TRUE', '-DMAG_GAME_CONTROLS_DESKTOP=sdl')
        self.record()  # A v1.0 preparation is not a 2.12 one.
        self.assertIn('tools/v212_controls_hooks.py', self.configure(*options, expected=1).stderr)
        self.record_v212(target='retail-v1.0')
        self.assertIn('not for retail-v2.12', self.configure(*options, expected=1).stderr)
        self.record_v212(tools={name: '0' * 64 for name in self.V212_TOOLS})
        self.assertIn('prepared by a different', self.configure(*options, expected=1).stderr)
        self.record_v212()
        self.configure(*options)
        report = self.report()
        self.assertEqual(report['lifted'], 'ppu_recomp_000.cpp:NOTFOUND;ppu_recomp_001.cpp:MAG_GAME_CONTROLS_HOOKS=1')
        self.assertIn(str(ROOT / 'src/game_controls/mag_game_controls_adapter.cpp'), report['sources'].split(';'))

    def test_v212_links_its_own_settings_seams_and_digest(self):
        # 2.12 builds no Windows/Linux settings window, whose sources otherwise supply the digest
        # helper and the pump seams the desktop backends call.
        self.record_v212()
        for desktop in ('win32', 'sdl'):
            self.configure('-DMAG_GAME_CONTROLS=ON', '-DMAG_INPUT_RUST=ON', '-DMAG_RETAIL_V212=TRUE',
                           f'-DMAG_GAME_CONTROLS_DESKTOP={desktop}')
            names = {Path(entry).name for entry in self.report()['sources'].split(';')}
            self.assertIn('mag_game_controls_aim_marker.cpp', names, desktop)
            self.assertTrue({'player_sha256.cpp', 'mag_game_controls_settings_none.cpp'} <= names, desktop)
        self.record()
        self.configure('-DMAG_GAME_CONTROLS=ON', '-DMAG_INPUT_RUST=ON', '-DMAG_GAME_CONTROLS_DESKTOP=win32')
        names = {Path(entry).name for entry in self.report()['sources'].split(';')}
        self.assertNotIn('mag_game_controls_settings_none.cpp', names, 'v1.0 has its settings window')

    def test_v212_macos_capture_comes_with_its_player_settings(self):
        # macOS 2.12: MAG Settings (cmake/MagPlayerSettings.cmake) brings the desktop backend, its
        # SDK seams and the settings seams, as on v1.0; this module adds only the key-name source.
        self.record_v212()
        self.configure('-DMAG_GAME_CONTROLS=ON', '-DMAG_INPUT_RUST=ON', '-DMAG_RETAIL_V212=TRUE',
                       '-DMAG_GAME_CONTROLS_DESKTOP=macos')
        report = self.report()
        names = {Path(entry).name for entry in report['sources'].split(';')}
        self.assertIn('mag_game_controls_adapter.cpp', names)
        self.assertIn('mag_game_controls_aim_marker.cpp', names)
        self.assertIn('player_prompt_labels_macos.mm', names)
        self.assertFalse(names & (self.DESKTOP_BACKENDS | {'mag_game_controls_settings_none.cpp'}))
        self.assert_sdk_untouched(report)

    def test_v1_build_ignores_a_v212_record(self):
        self.record_v212()
        self.assertIn('--stage controls',
                      self.configure('-DMAG_GAME_CONTROLS=ON', '-DMAG_INPUT_RUST=ON', expected=1).stderr)

    def test_v212_with_portable_settings_uses_the_real_settings_seams(self):
        self.record_v212()
        self.configure('-DMAG_GAME_CONTROLS=ON', '-DMAG_INPUT_RUST=ON', '-DMAG_RETAIL_V212=TRUE',
                       '-DMAG_GAME_CONTROLS_DESKTOP=sdl', '-DMAG_PLAYER_PORTABLE_SETTINGS_ENABLED=ON')
        names = {Path(entry).name for entry in self.report()['sources'].split(';')}
        self.assertNotIn('mag_game_controls_settings_none.cpp', names)
        self.assertNotIn('player_sha256.cpp', names, 'the portable settings target supplies the digest')

    def test_sdl_desktop_backend_renames_only_the_sdk_seams(self):
        self.record()
        self.configure('-DMAG_GAME_CONTROLS=ON', '-DMAG_INPUT_RUST=ON', '-DMAG_GAME_CONTROLS_DESKTOP=sdl')
        report = self.report()
        names = {Path(entry).name for entry in report['sources'].split(';')}
        self.assertTrue({'player_desktop_capture_core.cpp', 'player_input_desktop_sdl.cpp'} <= names)
        self.assertNotIn('mag_game_controls_desktop_none.cpp', names)
        self.assertEqual(self.runtime_sources(report), self.SDK_NAMES | self.SDL_SEAMS)
        self.assert_sdk_untouched(report, {'rsx_vulkan_backend.c', 'rsx_d3d12_backend.c'})
        controller = dict(entry.split('=', 1) for entry in report['sdk:cellPad.c'].split(';'))
        self.assertEqual(controller, {
            'SDL_GameControllerGetButton': 'mag_player_controller_button',
            'SDL_GameControllerGetAxis': 'mag_player_controller_axis',
            'SDL_GameControllerUpdate': 'mag_player_controller_update',
            'SDL_GameControllerOpen': 'mag_player_controller_open',
            'SDL_GameControllerClose': 'mag_player_controller_close',
            'SDL_GameControllerGetAttached': 'mag_player_controller_attached',
            'SDL_GameControllerSetPlayerIndex': 'mag_player_controller_set_player_index'})
        keyboard = dict(entry.split('=', 1) for entry in report['sdk:pad_sdl_keyboard.c'].split(';'))
        self.assertEqual(keyboard, {'ps3recomp_pad_sdl_keyboard_sample': 'mag_sdk_pad_sdl_keyboard_sample',
                                    'ps3recomp_pad_sdl_keyboard_state': 'mag_sdk_pad_sdl_keyboard_state'})

    def test_sdl_desktop_backend_needs_the_window_keyboard_seam(self):
        self.record()
        result = self.configure('-DMAG_GAME_CONTROLS=ON', '-DMAG_INPUT_RUST=ON', '-DMAG_GAME_CONTROLS_DESKTOP=sdl',
                                '-DPS3RECOMP_PAD_SDL_KEYBOARD=OFF', expected=1)
        self.assertIn('PS3RECOMP_PAD_SDL_KEYBOARD=ON', result.stderr)

    def test_win32_desktop_backend_renames_only_the_sdk_seams(self):
        self.record()
        self.configure('-DMAG_GAME_CONTROLS=ON', '-DMAG_INPUT_RUST=ON', '-DMAG_GAME_CONTROLS_DESKTOP=win32')
        report = self.report()
        names = {Path(entry).name for entry in report['sources'].split(';')}
        self.assertTrue({'player_desktop_capture_core.cpp', 'player_input_win32_map.c'} <= names)
        self.assertEqual(names & self.DESKTOP_BACKENDS, {'player_input_desktop_win32.cpp'})
        self.assertFalse(names & (self.SDL_SEAMS | self.WIN32_SEAMS), 'the SDK seams build with the runtime')
        self.assertEqual(self.runtime_sources(report), self.SDK_NAMES | self.WIN32_SEAMS)
        pad = dict(entry.split('=', 1) for entry in report['sdk:cellPad.c'].split(';'))
        self.assertEqual(pad, {'XInputGetState': 'mag_player_xinput_get_state',
                               'GetAsyncKeyState': 'mag_player_get_async_key_state'})
        window = {'osk_native_win32_set_window': 'mag_player_win32_set_window',
                  'osk_native_win32_pump': 'mag_player_win32_pump',
                  'osk_native_win32_handle_message': 'mag_player_win32_message'}
        for name in ('rsx_vulkan_backend.c', 'rsx_d3d12_backend.c'):
            self.assertEqual(dict(entry.split('=', 1) for entry in report[f'sdk:{name}'].split(';')), window, name)
        self.assert_sdk_untouched(report, {'pad_sdl_keyboard.c'})

    def test_win32_desktop_backend_with_sdl_controllers(self):
        # PS3RECOMP_PAD_USE_SDL2 (the Windows default, cmake/MagRuntimeOptions.cmake): controllers come
        # through the SDL seam shared with macOS and Linux; the Win32 seam keeps the keyboard fallback.
        self.record()
        self.configure('-DMAG_GAME_CONTROLS=ON', '-DMAG_INPUT_RUST=ON', '-DMAG_GAME_CONTROLS_DESKTOP=win32',
                       '-DPS3RECOMP_PAD_USE_SDL2=ON')
        report = self.report()
        self.assertEqual(self.runtime_sources(report), self.SDK_NAMES | self.WIN32_SEAMS | {'player_input_sdl_pad.c'})
        pad = dict(entry.split('=', 1) for entry in report['sdk:cellPad.c'].split(';'))
        self.assertEqual(pad, {
            'SDL_GameControllerGetButton': 'mag_player_controller_button',
            'SDL_GameControllerGetAxis': 'mag_player_controller_axis',
            'SDL_GameControllerUpdate': 'mag_player_controller_update',
            'SDL_GameControllerOpen': 'mag_player_controller_open',
            'SDL_GameControllerClose': 'mag_player_controller_close',
            'SDL_GameControllerGetAttached': 'mag_player_controller_attached',
            'SDL_GameControllerSetPlayerIndex': 'mag_player_controller_set_player_index',
            'GetAsyncKeyState': 'mag_player_get_async_key_state'})
        self.assertEqual(report['seam:player_input_win32_pad.c'], 'MAG_PAD_SDL2=1')
        self.assert_sdk_untouched(report, {'pad_sdl_keyboard.c'})

    def test_win32_desktop_backend_needs_the_window_pump_seams(self):
        self.record()
        result = self.configure('-DMAG_GAME_CONTROLS=ON', '-DMAG_INPUT_RUST=ON', '-DMAG_GAME_CONTROLS_DESKTOP=win32',
                                '-DPS3RECOMP_NATIVE_OSK_WINDOWS=OFF', expected=1)
        self.assertIn('PS3RECOMP_NATIVE_OSK_WINDOWS=ON', result.stderr)

    def test_unknown_desktop_backend_is_refused(self):
        self.record()
        result = self.configure('-DMAG_GAME_CONTROLS=ON', '-DMAG_INPUT_RUST=ON', '-DMAG_GAME_CONTROLS_DESKTOP=x11',
                                expected=1)
        self.assertIn('macos, win32, sdl or none', result.stderr)

    def test_hosts_without_a_backend_refuse_capture_and_leave_the_sdk_alone(self):
        self.record()
        self.configure('-DMAG_GAME_CONTROLS=ON', '-DMAG_INPUT_RUST=ON', '-DMAG_GAME_CONTROLS_DESKTOP=none')
        report = self.report()
        names = {Path(entry).name for entry in report['sources'].split(';')}
        self.assertEqual(names & self.DESKTOP_BACKENDS, {'mag_game_controls_desktop_none.cpp'})
        self.assertEqual(self.runtime_sources(report), self.SDK_NAMES)
        self.assert_sdk_untouched(report)


if __name__ == '__main__':
    unittest.main()
