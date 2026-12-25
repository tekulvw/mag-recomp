"""The window is pumped for every displayed frame, however far the frame clock is behind.

Compiles the actual frame_clock() of src/main.cpp against a virtual clock, vsync display, guest and
player (tests/frame_clock_input_pump.h), so the loop itself is under test, not a copy of it. Mouse motion goes on through the capture core and
the controls engine to a guest that samples at its own rate, and must arrive whole."""
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def frame_clock_source():
    source = pathlib.Path(os.environ.get('MAG_TEST_FRAME_CLOCK_SOURCE', ROOT / 'src/main.cpp')).read_text(encoding='utf-8')
    start = source.index('static DWORD WINAPI frame_clock(LPVOID)')
    return source[start:source.index('\n/* ----', start)]


@unittest.skipUnless(os.name != 'nt' and shutil.which('c++'), 'C++ compiler')
class FrameClockInputPumpTests(unittest.TestCase):
    def run_loop(self, tmp, controls, libraries=()):
        """Builds the loop with one controls engine behind the pump and runs every scenario."""
        (tmp / 'loop.cpp').write_text('#include "frame_clock_input_pump.h"\n' + frame_clock_source() +
                                      '\n#include "frame_clock_input_pump.cpp"\n', encoding='utf-8')
        result = subprocess.run(['c++', '-std=c++20', '-O1', '-Wall', '-pthread', '-I' + str(ROOT / 'src'),
                                 '-I' + str(ROOT / 'tests'), str(tmp / 'loop.cpp'),
                                 str(ROOT / 'src/player_desktop_capture_core.cpp'), str(ROOT / 'src' / controls),
                                 *libraries, '-o', str(tmp / 'loop')], capture_output=True, text=True, timeout=240)
        self.assertEqual(result.returncode, 0, result.stderr)
        result = subprocess.run([str(tmp / 'loop')], capture_output=True, text=True, timeout=120)
        print(result.stdout, end='')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_window_is_pumped_for_every_displayed_frame(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.run_loop(pathlib.Path(tmp), 'player_controls.cpp')

    def test_mouse_motion_reaches_the_shipped_controls_engine_whole(self):
        """The same scenarios with the Rust engine player builds link (cmake/MagPlayerSettings.cmake)."""
        if not shutil.which('cargo'):
            self.skipTest('Rust toolchain required')
        if shutil.which('rustup') and subprocess.run(['rustup', 'run', '1.99.0', 'cargo', '--version'],
                                                     capture_output=True).returncode:
            self.skipTest('installed pinned Rust toolchain required')
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            subprocess.run(['cargo', 'build', '--manifest-path', str(ROOT / 'crates/mag-input/Cargo.toml'), '--release',
                            '--locked', '--offline'], cwd=ROOT, env={**os.environ, 'CARGO_TARGET_DIR': str(tmp / 'cargo')},
                           check=True, capture_output=True)
            system = (['-framework', 'Security', '-framework', 'SystemConfiguration', '-liconv', '-lresolv']
                      if sys.platform == 'darwin' else ['-ldl', '-lm'])
            self.run_loop(tmp, 'player_controls_rust.cpp', [str(tmp / 'cargo/release/libmag_input.a'), *system])


if __name__ == '__main__':
    unittest.main()
