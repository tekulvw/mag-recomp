"""The Windows and Linux settings window: its form, the SDL2 panel and the Win32 window.

All synthetic. The form and the SDL2 panel run against synthetic SDL events and a software
renderer (no window, no display). The Win32 window is compiled where a MinGW-w64 cross compiler
or Windows is available, and driven with synthetic messages on Windows.
"""
from pathlib import Path
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
SDK = Path(os.environ.get('MAG_TEST_SDK') or ROOT / 'local/ps3recomp-runtime')
FORM = ['src/player_settings_form.cpp', 'src/player_report_request.cpp', 'src/player_settings_portable.cpp', 'src/player_settings_file.cpp',
        'src/player_portal.cpp', 'src/player_server_overlay_portable.cpp',
        'src/player_archive.cpp', 'src/player_inflate.cpp', 'src/player_sha256.cpp',
        'src/player_controls_settings.cpp', 'src/player_controls_store.cpp', 'src/player_controls_rust.cpp',
        'src/player_preferences_file.cpp', 'src/player_update.cpp', 'src/player_update_download.cpp', 'src/player_update_ui.cpp', 'src/player_update_restore.cpp', 'src/player_update_install.cpp']
# The update check's Ed25519 (vendored Monocypher, C): compiled apart, as CMake does.
MONOCYPHER = ['src/third_party/monocypher/monocypher.c', 'src/third_party/monocypher/monocypher-ed25519.c']


def monocypher_objects(folder, clang_cl=None):
    objects = []
    for source in MONOCYPHER:
        if clang_cl:
            target = Path(folder) / (Path(source).stem + '.obj')
            subprocess.run([clang_cl, '/nologo', '/c', '/TC', '/w', '/MT', str(ROOT / source), '/Fo' + str(target)], check=True, timeout=120)
        else:
            target = Path(folder) / (Path(source).stem + '.o')
            compiler = shutil.which('cc') or shutil.which('clang') or shutil.which('gcc')
            subprocess.run([compiler, '-O1', '-w', '-c', str(ROOT / source), '-o', str(target)], check=True, timeout=120)
        objects.append(str(target))
    return objects


def sdl_flags():
    tool = ['sdl2-config', '--cflags', '--libs'] if shutil.which('sdl2-config') else ['pkg-config', '--cflags', '--libs', 'sdl2']
    if not shutil.which(tool[0]):
        return None
    result = subprocess.run(tool, capture_output=True, text=True)
    if result.returncode:
        return None
    flags = shlex.split(result.stdout)
    # The sources include <SDL2/SDL.h>: also search the folder above SDL2's own.
    return flags + ['-I' + str(Path(f[2:]).parent) for f in flags if f.startswith('-I') and Path(f[2:]).name == 'SDL2']


def check_window_closes_with_game(test, binary, end, environment):
    """tests/player_settings_game_end.cpp: a game process opens the real settings window as its own
    process, then exits or is killed. With nothing unsaved, the window stays while the game runs and
    closes after it."""
    with tempfile.TemporaryDirectory(prefix='mag-settings-game-end-') as folder:
        opened, closed, settings = (Path(folder) / name for name in ('window-opened', 'window-closed', 'settings.json'))
        saved = '{"server_address": "example.org", "player_name": "Rook_7"}'
        settings.write_text(saved)
        game = subprocess.Popen([str(binary)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                env={**os.environ, **environment, 'MAG_PLAYER_SETTINGS_PATH': str(settings)})
        # The window's process inherits the game's output, so its end of file is the end of both.
        output = []
        reader = threading.Thread(target=lambda: output.append(game.stdout.read()), daemon=True)
        reader.start()

        def written(path, seconds):
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                if path.is_file() and path.read_text().endswith('\n'):
                    return int(path.read_text())
                time.sleep(0.05)
            return None
        window = None
        try:
            window = written(opened, 30)
            test.assertIsNotNone(window, 'the settings window did not start')
            time.sleep(2)
            test.assertFalse(closed.exists(), 'the settings window closed while the game ran')
            test.assertIsNone(game.poll())
            if end == 'kill':
                game.kill()
            else:
                game.stdin.write(b'quit\n'); game.stdin.flush()
            game.wait(30)
            # 3: closed without saving, by itself.
            test.assertEqual(written(closed, 15), 3, f'the settings window outlived the game ({end})')
            reader.join(15)
            test.assertFalse(reader.is_alive(), f'the settings window process outlived the game ({end})')
            window = None
            test.assertEqual(settings.read_text(), saved)
        finally:
            if game.poll() is None:
                game.kill()
            game.wait()
            if window:
                try:
                    os.kill(window, signal.SIGTERM)
                except OSError:
                    pass
            reader.join(15)
            try:
                game.stdin.close()
            except OSError:
                pass
            if not reader.is_alive():
                game.stdout.close()


@unittest.skipIf(os.name == 'nt', 'C++ and SDL2 fixture; the Win32 window has its own test below')
class SdlSettingsPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.compiler = shutil.which('clang++') or shutil.which('g++')
        cls.sdl = sdl_flags()
        if not cls.compiler or not shutil.which('cargo') or cls.sdl is None:
            raise unittest.SkipTest('C++20, SDL2 development files and the pinned Rust toolchain required')
        if not (SDK / 'libs/misc/osk_font8x8.h').is_file():
            raise unittest.SkipTest('set MAG_TEST_SDK to the pinned runtime (its bitmap font)')
        cls.tmp = tempfile.TemporaryDirectory(prefix='mag-settings-window-')
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.root = Path(cls.tmp.name)
        env = {**os.environ, 'CARGO_TARGET_DIR': str(cls.root / 'cargo')}
        subprocess.run(['cargo', 'build', '--manifest-path', str(ROOT / 'crates/mag-input/Cargo.toml'), '--release',
                        '--locked', '--offline'], cwd=ROOT, env=env, check=True)
        (cls.root / 'sdata_decrypt.h').write_text('#include <stddef.h>\n#include <stdint.h>\n'
            'static inline uint8_t* sdata_decrypt(const uint8_t*,size_t,size_t*) { return NULL; }\n')
        link = ['-framework', 'Security', '-framework', 'SystemConfiguration', '-liconv', '-lresolv'] \
            if sys.platform == 'darwin' else ['-ldl', '-lm']
        cls.binary = cls.root / 'driver'
        cls.build(cls.binary, link, ROOT / 'tests/player_settings_window.cpp')
        if sys.platform.startswith('linux'):  # the session finds its own binary through /proc/self/exe
            cls.game = cls.root / 'game'
            cls.build(cls.game, link, ROOT / 'tests/player_settings_game_end.cpp', ROOT / 'src/player_settings_session.cpp')

    @classmethod
    def build(cls, output, link, *sources):
        # As Linux players build it: the Vulkan renderer, so with rendering scale, and the voice service.
        subprocess.run([cls.compiler, '-std=c++20', '-Wall', '-Wextra', '-Werror', '-pthread', '-DMAG_PLAYER_ARCHIVE_NO_ZLIB=1', '-DMAG_PLAYER_SETTINGS_CONTROLS=1',
                        '-DMAG_PLAYER_RENDER_SCALE_SUPPORTED=1', '-DMAG_PLAYER_VOICE_SUPPORTED=1',
                        '-I' + str(ROOT / 'src'), '-I' + str(SDK), '-I' + str(cls.root),
                        *[f for f in cls.sdl if not f.startswith('-l') and not f.startswith('-L') and f != '-framework'],
                        *map(str, sources), str(ROOT / 'src/player_settings_sdl.cpp'),
                        str(ROOT / 'src/player_settings_sdl_x11.cpp'),
                        str(ROOT / 'src/player_settings_account.cpp'), str(ROOT / 'src/player_settings_debug.cpp'),
                        *[str(ROOT / s) for s in FORM], *monocypher_objects(cls.root), str(cls.root / 'cargo/release/libmag_input.a'),
                        *[f for f in cls.sdl if f.startswith(('-l', '-L', '-Wl'))], *link, '-o', str(output)],
                       check=True, timeout=300)

    def test_form_and_panel(self):
        with tempfile.TemporaryDirectory() as folder:
            result = subprocess.run([str(self.binary), folder], capture_output=True, text=True, timeout=60,
                                    env={**os.environ, 'SDL_VIDEODRIVER': 'dummy'})
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('settings window checks passed', result.stdout)

    @unittest.skipUnless(sys.platform.startswith('linux'), 'the Linux settings session')
    def test_window_closes_when_the_game_ends(self):
        for end in ('exit', 'kill'):
            with self.subTest(end=end):
                check_window_closes_with_game(self, self.game, end, {'SDL_VIDEODRIVER': 'dummy'})


@unittest.skipUnless(sys.platform.startswith('linux'), 'X11: SDL\'s X11 driver and libX11')
class SdlSettingsWindowX11Tests(unittest.TestCase):
    """The settings window's second activation request on X11, sent to a private Xvfb server."""

    def test_pager_activation_request_reaches_the_root_window(self):
        compiler = shutil.which('clang++') or shutil.which('g++')
        sdl = sdl_flags()
        if not compiler or sdl is None or not shutil.which('Xvfb'):
            self.skipTest('C++20, SDL2 and libX11 development files and Xvfb required')
        with tempfile.TemporaryDirectory(prefix='mag-settings-x11-') as tmp:
            root = Path(tmp)
            binary = root / 'activation'
            build = subprocess.run([compiler, '-std=c++20', '-Wall', '-Wextra', '-Werror', '-pthread', '-I' + str(ROOT / 'src'),
                                    *[f for f in sdl if not f.startswith(('-l', '-L', '-Wl'))],
                                    str(ROOT / 'tests/player_settings_x11_activation.cpp'), str(ROOT / 'src/player_settings_sdl_x11.cpp'),
                                    *[f for f in sdl if f.startswith(('-l', '-L', '-Wl'))], '-lX11', '-ldl', '-o', str(binary)],
                                   capture_output=True, text=True, timeout=300)
            if build.returncode and 'X11/Xlib.h' in build.stderr:
                self.skipTest('libX11 development files required')
            self.assertEqual(build.returncode, 0, build.stderr)
            display = ':' + str(90 + os.getpid() % 100)
            server = subprocess.Popen(['Xvfb', display, '-screen', '0', '640x480x24', '-nolisten', 'tcp'],
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.addCleanup(server.wait)
            self.addCleanup(server.terminate)
            env = {**os.environ, 'DISPLAY': display, 'SDL_VIDEODRIVER': 'x11'}
            for _ in range(50):
                result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60, env=env)
                if result.returncode != 77:
                    break
                time.sleep(0.1)  # the server is still starting
            if result.returncode == 77:
                self.skipTest('no X server came up')
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('x11 activation checks passed', result.stdout)


@unittest.skipUnless(sys.platform.startswith('linux'), 'the Linux settings session (its own binary through /proc/self/exe)')
class SdlSettingsSessionTests(unittest.TestCase):
    """The Linux game's side of the settings window: F10 in the game window starts the window's
    process, which previews a display change and saves controls over the events pipe; the game
    window's pump applies the preview and undoes it when the window closes."""

    def test_f10_preview_controls_and_restore(self):
        compiler = shutil.which('clang++') or shutil.which('g++')
        sdl = sdl_flags()
        if not compiler or sdl is None:
            self.skipTest('C++20 and SDL2 development files required')
        with tempfile.TemporaryDirectory(prefix='mag-settings-session-') as tmp:
            root = Path(tmp)
            binary = root / 'session'
            subprocess.run([compiler, '-std=c++20', '-Wall', '-Wextra', '-Werror', '-pthread', '-DMAG_PLAYER_INPUT_HOLD=1',
                            '-I' + str(ROOT / 'src'), *[f for f in sdl if not f.startswith(('-l', '-L', '-Wl'))],
                            str(ROOT / 'tests/player_settings_session_sdl.cpp'), str(ROOT / 'src/player_settings_session.cpp'),
                            *[f for f in sdl if f.startswith(('-l', '-L', '-Wl'))], '-o', str(binary)],
                           check=True, timeout=300)
            (root / 'MAG').mkdir()
            env = {**os.environ, 'SDL_VIDEODRIVER': 'dummy', 'MAG_PLAYER_SETTINGS_PATH': str(root / 'MAG/settings.json'),
                   'MAG_PLAYER_OUTPUT_SIZE': '200x100'}
            result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60, env=env)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('settings session checks passed', result.stdout)
            self.assertEqual(result.stderr.count('[mag settings] settings window opened'), 1, result.stderr)
            # Each change of the game window's focus while the window is open is said once.
            self.assertEqual(result.stderr.count('[mag settings] the game window has the focus; gameplay input is live '
                                                 'while the settings window stays open'), 2, result.stderr)
            self.assertEqual(result.stderr.count('[mag settings] gameplay input is held while the settings window is open '
                                                 'and the game window does not have the focus'), 2, result.stderr)
            # "controls" from the window: the game applies saved controls at once (this build has none).
            self.assertIn('[mag settings] saved; server and display changes apply at the next launch', result.stderr)
            self.assertIn('[mag settings] settings window closed without saving', result.stderr)


class Win32SettingsWindowTests(unittest.TestCase):
    """The Win32 window: compiled by MinGW-w64 off Windows; built and driven on Windows."""

    def test_win32_window_compiles(self):
        compiler = shutil.which('x86_64-w64-mingw32-g++')
        if not compiler:
            self.skipTest('MinGW-w64 cross compiler')
        with tempfile.TemporaryDirectory() as folder:
            sources = ('src/player_settings_win32.cpp', 'src/player_settings_session.cpp', 'src/player_settings_form.cpp',
                       'src/player_settings_account.cpp', 'src/player_report_request.cpp', 'src/player_settings_debug.cpp',
                       'src/player_update.cpp', 'tests/player_settings_win32_driver.cpp',
                       'tests/player_settings_game_end.cpp')
            for source in sources:
                for controls in ([], ['-DMAG_PLAYER_SETTINGS_CONTROLS=1', '-DMAG_PLAYER_INPUT_HOLD=1',
                                      '-DMAG_PLAYER_RENDER_SCALE_SUPPORTED=1', '-DMAG_PLAYER_VOICE_SUPPORTED=1']):
                    result = subprocess.run([compiler, '-std=c++20', '-Wall', '-Wextra', '-Werror', '-Wno-unknown-pragmas',
                                             '-DUNICODE', '-D_UNICODE', *controls, '-I' + str(ROOT / 'src'), '-c',
                                             str(ROOT / source), '-o', str(Path(folder) / 'object.o')],
                                            capture_output=True, text=True, timeout=120)
                    self.assertEqual(result.returncode, 0, source + ' ' + str(controls) + '\n' + result.stderr)

    @unittest.skipUnless(os.name == 'nt', 'drives a real Win32 window')
    def test_win32_window_edits_and_saves(self):
        compiler = shutil.which('clang-cl')
        if not compiler or not shutil.which('cargo'):
            self.skipTest('clang-cl and the pinned Rust toolchain')
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            env = {**os.environ, 'CARGO_TARGET_DIR': str(root / 'cargo')}
            subprocess.run(['cargo', 'build', '--manifest-path', str(ROOT / 'crates/mag-input/Cargo.toml'), '--release',
                            '--locked', '--offline'], cwd=ROOT, env=env, check=True)
            (root / 'sdata_decrypt.h').write_text('#include <stddef.h>\n#include <stdint.h>\n'
                'static inline uint8_t* sdata_decrypt(const uint8_t*,size_t,size_t*) { return NULL; }\n')
            binary = root / 'driver.exe'
            subprocess.run([compiler, '/nologo', '/c', '/W3', '/WX', '/MT', str(ROOT / 'src/player_input_win32_map.c'),
                            '/Fo' + str(root / 'map.obj')], check=True, timeout=120)
            monocypher = monocypher_objects(root, compiler)

            def build(output, *sources):
                subprocess.run([compiler, '/nologo', '/std:c++20', '/EHsc', '/W3', '/WX', '/MT', '/DUNICODE', '/D_UNICODE',
                            '/DMAG_PLAYER_ARCHIVE_NO_ZLIB=1', '/DMAG_PLAYER_SETTINGS_CONTROLS=1', '/DMAG_PLAYER_RENDER_SCALE_SUPPORTED=1',
                            '/DMAG_PLAYER_VOICE_SUPPORTED=1',
                            '/D_CRT_SECURE_NO_WARNINGS', '/I' + str(ROOT / 'src'), '/I' + str(root),
                            *map(str, sources), str(ROOT / 'src/player_settings_win32.cpp'),
                            str(ROOT / 'src/player_settings_account.cpp'), str(ROOT / 'src/player_settings_debug.cpp'), str(root / 'map.obj'), *[str(ROOT / s) for s in FORM],
                            *monocypher,
                            '/Fo' + str(root) + '\\', '/Fe' + str(output), '/link', '/SUBSYSTEM:CONSOLE', str(root / 'cargo/release/mag_input.lib'),
                            'user32.lib', 'gdi32.lib', 'comctl32.lib', 'xinput.lib', 'shell32.lib', 'userenv.lib', 'ws2_32.lib',
                            'bcrypt.lib', 'ntdll.lib', 'advapi32.lib', 'dbghelp.lib'], check=True, timeout=300)
            build(binary, ROOT / 'tests/player_settings_win32_driver.cpp')
            result = subprocess.run([str(binary), str(root / 'work'),
                                     *(['--updates-only'] if os.environ.get('MAG_TEST_WIN32_UPDATES_ONLY')=='1' else [])],
                                    capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('win32 settings window checks passed', result.stdout)
            # The session's own part: F10's window process, handed the game's process to watch.
            game = root / 'game.exe'
            build(game, ROOT / 'tests/player_settings_game_end.cpp', ROOT / 'src/player_settings_session.cpp')
            for end in ('exit', 'kill'):
                with self.subTest(end=end):
                    check_window_closes_with_game(self, game, end, {})


if __name__ == '__main__':
    unittest.main()
