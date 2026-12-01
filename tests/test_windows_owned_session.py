"""Native Windows ownership checks use only invented fixture processes."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
HEADER = ROOT / 'tools/windows_session/owned_session.h'
DRIVER = ROOT / 'tests/windows_owned_session_driver.cpp'
FIXTURE = ROOT / 'tests/windows_owned_session_fixture.cpp'


class NativeFixture:
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.folder = Path(cls.temp.name) / 'session fixture'
        cls.folder.mkdir()
        compiler = shutil.which('clang-cl') or shutil.which('cl')
        if not compiler:
            raise unittest.SkipTest('Windows C++ compiler')
        cls.driver, cls.fixture = cls.folder / 'driver.exe', cls.folder / 'fixture.exe'
        for source, output in [(DRIVER, cls.driver), (FIXTURE, cls.fixture)]:
            result = subprocess.run([compiler, '/nologo', '/std:c++20', '/EHsc', '/W4', '/WX',
                                     '/DUNICODE', '/D_UNICODE', str(source), '/Fe' + str(output),
                                     '/link', 'user32.lib', 'gdi32.lib'], cwd=cls.folder,
                                    capture_output=True, text=True, timeout=120)
            if result.returncode:
                raise AssertionError(result.stdout + result.stderr)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def check(self, mode):
        result = subprocess.run([str(self.driver), mode, str(self.fixture)],
                                capture_output=True, text=True, timeout=20)
        if result.returncode == 77:
            self.skipTest(result.stdout + result.stderr)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('PASS ' + mode, result.stdout)

@unittest.skipUnless(os.name == 'nt', 'Windows API fixture execution only')
class WindowsOwnedSessionTests(NativeFixture, unittest.TestCase):
    def test_descendants_are_selected_by_owned_job_and_exact_executable(self):
        self.check('ownership')

    def test_unrelated_process_survives_owned_job_cleanup(self):
        self.check('unrelated')

    def test_startup_failure_leaves_no_child(self):
        self.check('startup-failure')

    def test_cleanup_reaps_children_after_supervisor_exit(self):
        self.check('root-exit')


@unittest.skipUnless(os.name == 'nt' and os.environ.get('MAG_TEST_WINDOWS_UI') == '1',
                     'Explicit Windows CI synthetic-window check only')
class WindowsWindowSessionTests(NativeFixture, unittest.TestCase):
    def test_independent_interactive_task_starts_exact_fixture_and_is_removed(self):
        from tools import windows_session_task as task
        self.assertTrue(hasattr(task, 'OwnedTask'), 'Independent task registration is missing')
        ready, stop = self.folder / 'task ready.txt', self.folder / 'task stop.txt'
        name = 'MAG212-' + uuid.uuid4().hex
        xml = task.task_xml(name=name, sid=task.current_user_sid(),
                            executable=str(self.fixture), arguments=['--task', str(ready), str(stop)],
                            directory=str(self.folder), seconds=30)
        with task.OwnedTask(name, xml, self.folder / 'task.xml') as owned:
            try:
                owned.start()
                until = time.monotonic() + 8
                while not ready.exists() and time.monotonic() < until:
                    time.sleep(0.02)
                self.assertTrue(ready.exists(), 'Independent task did not execute its exact fixture arguments')
                self.assertGreater(int(ready.read_text()), 0)
            finally:
                stop.write_text('stop')
        self.assertFalse(task.task_exists(name), 'Owned task survived cleanup')

    def test_owned_window_capture_and_normal_close(self):
        self.check('capture')

    def test_native_key_events_reach_the_owned_fixture(self):
        self.check('input')

    def test_focus_loss_releases_the_owned_key_without_stopping_the_game(self):
        self.check('focus-loss')


if __name__ == '__main__':
    unittest.main()
