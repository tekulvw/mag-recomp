"""Headless download-controller lifecycle tests, with an injected bounded worker."""
import pathlib
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]

class DownloadUiTests(unittest.TestCase):
    def test_cancel_race_cannot_handoff_and_retry_preserves_ready_request(self):
        compiler = shutil.which('c++') or shutil.which('clang++')
        if not compiler:
            self.skipTest('C++ compiler required')
        with tempfile.TemporaryDirectory() as folder:
            binary = pathlib.Path(folder) / 'ui-test'
            build = subprocess.run([compiler, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-pthread',
                '-I' + str(ROOT / 'src'), str(ROOT / 'tests/player_update_ui.cpp'),
                str(ROOT / 'src/player_update_ui.cpp'), '-o', str(binary)], capture_output=True, text=True, timeout=120)
            self.assertEqual(build.returncode, 0, build.stderr)
            result = subprocess.run([str(binary), folder], capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('lifecycle checks passed', result.stdout)
