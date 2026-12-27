"""Headless mounted gun marker math, with synthetic camera and motion samples."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class GameControlsAimMarkerTests(unittest.TestCase):
    def test_projection_motion_and_state(self):
        compiler = shutil.which('clang++') or shutil.which('g++')
        if not compiler:
            self.skipTest('C++20 compiler required')
        with tempfile.TemporaryDirectory(prefix='mag-aim-marker-') as tmp:
            binary = Path(tmp) / 'marker.exe'
            controls = ROOT / 'src/game_controls'
            subprocess.run([compiler, '-std=c++20', '-Wall', '-Wextra', '-Werror', f'-I{controls}',
                            str(ROOT / 'tests/game_controls_aim_marker.cpp'),
                            str(controls / 'mag_game_controls_aim_marker.cpp'), '-o', str(binary)],
                           cwd=tmp, check=True)
            subprocess.run([str(binary)], cwd=tmp, check=True, timeout=10)


if __name__ == '__main__':
    unittest.main()
