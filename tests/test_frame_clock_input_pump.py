"""The window is pumped for every displayed frame, however far the frame clock is behind.

Compiles the actual frame_clock() of src/main.cpp against a virtual clock, vsync display, guest and
player (tests/frame_clock_input_pump.h), so the loop itself is under test, not a copy of it."""
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def frame_clock_source():
    source = pathlib.Path(os.environ.get('MAG_TEST_FRAME_CLOCK_SOURCE', ROOT / 'src/main.cpp')).read_text(encoding='utf-8')
    start = source.index('static DWORD WINAPI frame_clock(LPVOID)')
    return source[start:source.index('\n/* ----', start)]


@unittest.skipUnless(os.name != 'nt' and shutil.which('c++'), 'C++ compiler')
class FrameClockInputPumpTests(unittest.TestCase):
    def test_window_is_pumped_for_every_displayed_frame(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            (tmp / 'loop.cpp').write_text('#include "frame_clock_input_pump.h"\n' + frame_clock_source() +
                                          '\n#include "frame_clock_input_pump.cpp"\n', encoding='utf-8')
            result = subprocess.run(['c++', '-std=c++20', '-O1', '-Wall', '-I' + str(ROOT / 'src'), '-I' + str(ROOT / 'tests'),
                                     str(tmp / 'loop.cpp'), '-o', str(tmp / 'loop')],
                                    capture_output=True, text=True, timeout=120)
            self.assertEqual(result.returncode, 0, result.stderr)
            result = subprocess.run([str(tmp / 'loop')], capture_output=True, text=True, timeout=60)
            print(result.stdout, end='')
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
