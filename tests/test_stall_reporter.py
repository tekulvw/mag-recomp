"""The match stall reporter (src/mag_stall_reporter.h): when to report, what a report says, and the
real thread against a synthetic clock and probe. No game files."""
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
COMPILER = shutil.which('c++') or shutil.which('clang++') or shutil.which('g++')


@unittest.skipUnless(COMPILER, 'C++ compiler')
class StallReporterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.binary = pathlib.Path(cls.tmp.name) / 'stall_reporter'
        build = subprocess.run([COMPILER, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror', '-I' + str(ROOT / 'src'),
                                str(ROOT / 'tests/stall_reporter.cpp'), str(ROOT / 'src/mag_stall_reporter.cpp'),
                                '-o', str(cls.binary), '-pthread'], capture_output=True, text=True, timeout=120)
        assert build.returncode == 0, build.stderr

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_decisions_and_text(self):
        result = subprocess.run([str(self.binary)], capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('[stall_reporter] PASS', result.stdout)

    def test_live_thread_reports_a_frozen_match(self):
        env = dict(os.environ, MAG_STALL_REPORT_SECONDS='1,2')
        # Longer than the binary's own limits (30 s for each of five waits), which say what went wrong.
        result = subprocess.run([str(self.binary), 'live'], capture_output=True, text=True, timeout=180, env=env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = ['[mag-stall] guest-tid 3 inside firmware call sys_lwcond_wait', '[mag-stall] audio periods 1',
                  '[mag-stall] guest link registers follow ([WATCHDOG] guest-tid lr r3 sp)',
                  '[WATCHDOG]   guest-tid 3 lr=0x00010000']
        head = '[mag-stall] no guest frame for {} s in a match (report {}); process CPU over the stall 0.0 s'
        self.assertEqual(result.stderr.splitlines(), [
            head.format('1.5', 1), *report, head.format('2.5', 2), *report,
            '[mag-stall] guest frames resumed after 7.0 s'])

    def test_off_writes_nothing(self):
        env = dict(os.environ, MAG_STALL_REPORT_SECONDS='off')
        result = subprocess.run([str(self.binary), 'off'], capture_output=True, text=True, timeout=60, env=env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stderr, '')
        self.assertIn('looks=0 listings=0', result.stdout)

    def test_built_into_the_engine(self):
        cmake = (ROOT / 'CMakeLists.txt').read_text()
        self.assertIn('src/mag_stall_reporter.cpp', cmake)
        self.assertIn('src/mag_stall_probe.cpp', cmake)
        main = (ROOT / 'src/main.cpp').read_text()
        self.assertIn('mag_stall_reporter_start()', main)


if __name__ == '__main__':
    unittest.main()
