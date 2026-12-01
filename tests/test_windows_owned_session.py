"""Native Windows ownership checks use only invented fixture processes."""
import os
import json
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
        cls.host = cls.folder / 'session.exe'
        for source, output in [(DRIVER, cls.driver), (FIXTURE, cls.fixture),
                               (ROOT / 'tools/windows_session/main.cpp', cls.host)]:
            result = subprocess.run([compiler, '/nologo', '/std:c++20', '/EHsc', '/W4', '/WX',
                                     '/DUNICODE', '/D_UNICODE', str(source), '/Fe' + str(output),
                                     '/link', 'user32.lib', 'gdi32.lib', 'd3d11.lib', 'dxgi.lib'], cwd=cls.folder,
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
    def test_supervisor_exit_before_engine_fails_promptly_and_records_the_boundary(self):
        with tempfile.TemporaryDirectory() as name:
            folder=Path(name)
            session=folder/'session'; session.mkdir()
            result = subprocess.run([str(self.host), '--supervisor', str(self.fixture),
                '--engine', str(self.fixture), '--directory', str(session),
                '--appdata', name, '--local-appdata', name, '--seconds', '10',
                '--', '--exit-supervisor'], capture_output=True, text=True, timeout=4)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse((session/'ready.json').exists())
            self.assertIn('Supervisor exited', (session/'failed.txt').read_text())

    def test_explicit_close_before_engine_cleans_the_owned_startup(self):
        with tempfile.TemporaryDirectory() as name:
            folder=Path(name)
            session=folder/'session'; session.mkdir()
            process = subprocess.Popen([str(self.host), '--supervisor', str(self.fixture),
                '--engine', str(self.fixture), '--directory', str(session),
                '--appdata', name, '--local-appdata', name, '--seconds', '10',
                '--', '--idle-supervisor'], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                until=time.monotonic()+2
                while not (session/'started.json').exists() and process.poll() is None and time.monotonic()<until:
                    time.sleep(.02)
                self.assertTrue((session/'started.json').exists(), 'Startup ownership not observed')
                (session/'request.txt').write_text('1 close\n')
                out,err=process.communicate(timeout=5)
                self.assertEqual(process.returncode,0,out+err)
                self.assertEqual(json.loads((session/'finished.json').read_text())['reason'],'close')
                self.assertFalse((session/'ready.json').exists())
            finally:
                if process.poll() is None:
                    process.kill(); process.communicate(timeout=5)

    def host_session(self, seconds, close):
        with tempfile.TemporaryDirectory() as name:
            base = Path(name)
            folder, roaming, local = base / 'session', base / 'roaming', base / 'local'
            for path in (folder, roaming, local):
                path.mkdir()
            command = [str(self.host), '--supervisor', str(self.fixture), '--engine', str(self.fixture),
                       '--directory', str(folder), '--appdata', str(roaming), '--local-appdata', str(local),
                       '--seconds', str(seconds), '--', '--environment-supervisor']
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                until = time.monotonic() + 5
                while not (folder / 'ready.json').exists() and process.poll() is None and time.monotonic() < until:
                    time.sleep(0.02)
                self.assertTrue((folder / 'ready.json').exists(), 'Standalone session never established an owned engine')
                ready = json.loads((folder / 'ready.json').read_text())
                self.assertEqual((roaming / 'observed-local.txt').read_text(encoding='utf-8'), str(local))
                self.assertNotEqual(ready['engine_pid'], ready['supervisor_pid'])
                if close:
                    (folder / 'request.tmp').write_text('1 close\n')
                    (folder / 'request.tmp').rename(folder / 'request.txt')
                stdout, stderr = process.communicate(timeout=10)
                self.assertEqual(process.returncode, 0, stdout + stderr)
                final = json.loads((folder / 'finished.json').read_text())
                self.assertEqual(final['reason'], 'close' if close else 'deadline')
                self.assertEqual(final['remaining'], 0)
                if close:
                    self.assertEqual((folder / 'reply-1.txt').read_text().strip(), 'closed')
            finally:
                if process.poll() is None:
                    process.terminate()
                process.communicate(timeout=10)

    def test_standalone_host_owns_startup_and_requested_cleanup(self):
        self.host_session(10, True)

    def test_standalone_host_cleans_its_tree_at_deadline(self):
        self.host_session(1, False)

    def test_descendants_are_selected_by_owned_job_and_exact_executable(self):
        self.check('ownership')

    def test_unrelated_process_survives_owned_job_cleanup(self):
        self.check('unrelated')

    def test_startup_failure_leaves_no_child(self):
        self.check('startup-failure')

    def test_cleanup_reaps_children_after_supervisor_exit(self):
        self.check('root-exit')

    def test_nested_supervisor_job_keeps_the_engine_in_the_owned_tree(self):
        self.check('nested-job')


@unittest.skipUnless(os.name == 'nt' and os.environ.get('MAG_TEST_WINDOWS_UI') == '1',
                     'Explicit Windows CI synthetic-window check only')
class WindowsWindowSessionTests(NativeFixture, unittest.TestCase):
    def test_independent_interactive_task_starts_exact_fixture_and_is_removed(self):
        from tools import windows_session_task as task
        name = 'MAG212-' + uuid.uuid4().hex
        folder = self.folder / 'task session'
        folder.mkdir()
        roaming, local = self.folder / 'task roaming', self.folder / 'task local'
        roaming.mkdir(); local.mkdir()
        xml = task.task_xml(name=name, sid=task.current_user_sid(),
                            executable=str(self.host), arguments=['--supervisor', str(self.fixture),
                                '--engine', str(self.fixture), '--directory', str(folder),
                                '--appdata', str(roaming), '--local-appdata', str(local),
                                '--seconds', '10', '--', '--supervisor'],
                            directory=str(self.folder), seconds=30)
        with task.OwnedTask(name, xml, self.folder / 'task.xml') as owned:
            owned.start()
            ready = folder / 'ready.json'
            until = time.monotonic() + 8
            while not ready.exists() and time.monotonic() < until:
                time.sleep(0.02)
            self.assertTrue(ready.exists(), 'Independent task did not start the exact owned host')
            self.assertGreater(json.loads(ready.read_text())['engine_pid'], 0)
            (folder / 'request.txt').write_text('1 close\n')
            until = time.monotonic() + 6
            while not (folder / 'finished.json').exists() and time.monotonic() < until:
                time.sleep(0.02)
            self.assertTrue((folder / 'finished.json').exists(), 'Independent task lost owned cleanup')
            self.assertEqual(json.loads((folder / 'finished.json').read_text())['remaining'], 0)
        self.assertFalse(task.task_exists(name), 'Owned task survived cleanup')

    def test_owned_window_capture_and_normal_close(self):
        self.check('capture')

    @unittest.skipUnless(os.environ.get('MAG_TEST_WINDOWS_GPU') == '1', 'Explicit real-GPU desktop qualification only')
    def test_gpu_copy_contains_the_owned_native_window_pixels(self):
        self.check('capture-gpu')

    def test_foreign_foreground_blocks_gpu_capture(self):
        self.check('foreign-gpu')

    def test_foreign_overlap_blocks_gpu_capture(self):
        self.check('occlusion-gpu')

    def test_native_key_events_reach_the_owned_fixture(self):
        self.check('input')

    def test_native_raw_keyboard_make_code_reaches_the_owned_fixture(self):
        self.check('raw-input')

    def test_owned_modal_receives_capture_and_native_key_events(self):
        self.check('modal')

    def test_foreign_foreground_receives_no_owned_key_or_capture(self):
        self.check('foreign')

    def test_overlapping_raw_keys_reach_native_window_with_bounded_timing(self):
        self.check('chord')

    def test_focus_loss_releases_both_inserted_chord_keys(self):
        self.check('chord-focus-loss')

    def test_invalid_chord_is_rejected_before_any_key_is_inserted(self):
        self.check('chord-invalid')

    def test_objective_length_hold_reaches_native_window_and_releases(self):
        self.check('hold')

    def test_foreign_overlay_pauses_visible_capture_without_writing_a_frame(self):
        self.check('occlusion')

    def test_focus_loss_releases_the_owned_key_without_stopping_the_game(self):
        self.check('focus-loss')


if __name__ == '__main__':
    unittest.main()
