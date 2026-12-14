"""Moving and deleting the folders the installer owns: read-only Git files, busy files, links.

Windows refuses to delete read-only files (Git writes its pack and index files read-only) and to
move or delete a folder while a program holds a file in it open. Synthetic only: tiny generated
files stand in for the build files; the Windows runners exercise the real read-only and
open-file behaviour.
"""
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from mag_installer import platforms, player_build
from mag_installer.model import InstallerError
from mag_installer.safety import Cancellation


def git_like_tree(root):
    """A folder shaped like an SDK checkout: a read-only pack index and pack, and a read-only folder."""
    pack = root / '.git/objects/pack'
    pack.mkdir(parents=True)
    for name in ('pack-0123.idx', 'pack-0123.pack'):
        (pack / name).write_bytes(b'synthetic pack data')
        (pack / name).chmod(stat.S_IREAD)
    (root / 'src').mkdir()
    (root / 'src/file.c').write_text('int x;\n')
    if os.name == 'nt':
        (root / 'src').chmod(stat.S_IREAD)  # the read-only attribute on a folder
    return pack / 'pack-0123.idx'


def hold_open(path, seconds):
    """Keep path open for seconds in a thread; on Windows that blocks deleting or moving it."""
    opened = threading.Event()
    def run():
        with open(path, 'rb'):
            opened.set()
            time.sleep(seconds)
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    opened.wait(5)
    return thread


class RemoveTreeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_read_only_git_files_and_folders_are_deleted(self):
        tree = self.root / 'build-work'
        index = git_like_tree(tree / 'workspace/local/ps3recomp-runtime')
        if os.name == 'nt':
            with self.assertRaises(PermissionError):
                os.unlink(index)  # what shutil.rmtree alone meets on Windows
        platforms.remove_tree(tree)
        self.assertFalse(tree.exists())

    def test_a_single_read_only_file_and_a_missing_path(self):
        path = self.root / 'notes.txt'
        path.write_text('x')
        path.chmod(stat.S_IREAD)
        platforms.remove_tree(path)
        self.assertFalse(path.exists())
        platforms.remove_tree(self.root / 'missing')

    def test_links_are_removed_without_following_them(self):
        outside = self.root / 'outside'
        outside.mkdir()
        (outside / 'keep.txt').write_text('keep')
        tree = self.root / 'tree'
        tree.mkdir()
        try:
            (tree / 'linked').symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest('This account cannot make symbolic links')
        platforms.remove_tree(tree)
        self.assertFalse(tree.exists())
        self.assertEqual((outside / 'keep.txt').read_text(), 'keep')

    def test_a_briefly_busy_file_is_retried(self):
        tree = self.root / 'tree'
        tree.mkdir()
        busy = tree / 'scanned.bin'
        busy.write_bytes(b'x')
        if os.name == 'nt':
            thread = hold_open(busy, 0.6)  # as an antivirus scan holds a new file for a moment
            platforms.remove_tree(tree)
            thread.join()
        else:
            real = os.unlink
            calls = []
            def unlink(name, *args, **kwargs):
                calls.append(name)
                if len(calls) == 1:
                    raise PermissionError(13, 'Permission denied', name)
                return real(name, *args, **kwargs)
            with patch.object(platforms, '_busy_delays', return_value=(0.01,)), patch('os.unlink', unlink):
                platforms.remove_tree(tree)
            self.assertGreaterEqual(len(calls), 2)
        self.assertFalse(tree.exists())

    def test_a_file_that_stays_busy_is_named(self):
        tree = self.root / 'tree'
        tree.mkdir()
        busy = tree / 'held.log'
        busy.write_bytes(b'x')
        if os.name == 'nt':
            thread = hold_open(busy, 3)
            with patch.object(platforms, 'BUSY_DELAYS', (0.05, 0.05)), self.assertRaises(PermissionError) as caught:
                platforms.remove_tree(tree)
            thread.join()
        else:
            def unlink(name, *args, **kwargs):
                raise PermissionError(13, 'Permission denied', name)
            with patch.object(platforms, '_busy_delays', return_value=(0.01,)), patch('os.unlink', unlink), \
                    self.assertRaises(PermissionError) as caught:
                platforms.remove_tree(tree)
        message = platforms.in_use_message('remove the build files', tree, caught.exception, (self.root,))
        self.assertIn(str(busy), message)
        self.assertIn('Nothing was deleted', message)
        self.assertIn('Explorer window', message)


class MoveDirectoryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_a_briefly_busy_folder_is_moved_after_a_retry(self):
        source = self.root / 'build-work'
        (source / 'logs').mkdir(parents=True)
        (source / 'logs/stage.log').write_text('log')
        destination = self.root / 'kept'
        if os.name == 'nt':
            thread = hold_open(source / 'logs/stage.log', 0.6)
            platforms.move_directory(source, destination)
            thread.join()
        else:
            real = Path.rename
            calls = []
            def rename(self, target):
                calls.append(target)
                if len(calls) == 1:
                    raise PermissionError(13, 'Permission denied', str(self))
                return real(self, target)
            with patch.object(platforms, '_busy_delays', return_value=(0.01,)), patch('pathlib.Path.rename', rename):
                platforms.move_directory(source, destination)
            self.assertEqual(len(calls), 2)
        self.assertEqual((destination / 'logs/stage.log').read_text(), 'log')
        self.assertFalse(source.exists())

    def test_other_errors_are_not_retried(self):
        with patch.object(platforms, '_busy_delays', return_value=(5,)), \
                patch('pathlib.Path.rename', side_effect=FileExistsError(17, 'exists')), self.assertRaises(FileExistsError):
            platforms.move_directory(self.root / 'a', self.root / 'b')


class RunningProgramTests(unittest.TestCase):
    def test_programs_running_from_a_folder_are_named(self):
        executable = Path(os.path.realpath(sys.executable))
        process = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])
        try:
            found = []
            for _ in range(40):
                found = platforms.programs_running_from([executable.parents[1]])
                if found:
                    break
                time.sleep(0.1)
            self.assertTrue(found)
            self.assertEqual(platforms.programs_running_from([Path(tempfile.gettempdir()) / 'no-such-folder']), [])
        finally:
            process.kill()
            process.wait()

    def test_the_message_names_running_tools(self):
        with patch.object(platforms, 'programs_running_from', return_value=['git.exe', 'python.exe']):
            message = platforms.in_use_message('move it', Path('build-work'), PermissionError(13, 'Access is denied'),
                                               (Path('MAG-build'),))
        self.assertIn('git.exe, python.exe', message)
        self.assertIn('MAG-build', message)


class RetryCleanupTests(unittest.TestCase):
    """The retry of a failed build sets the failed attempt's build files aside (player_build)."""
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.build = Path(temporary.name) / 'MAG-build'
        (self.build / 'logs').mkdir(parents=True)
        self.status = {'schema_version': 2, 'state': 'incomplete', 'attempt': 3, 'managed_complete': True}
        (self.build / 'build.json').write_text(json.dumps(self.status))
        work = self.build / 'build-work'
        (work / 'logs').mkdir(parents=True)
        (work / 'logs/import-local-pkg.log').write_text('failure evidence')
        self.index = git_like_tree(work / 'workspace/local/ps3recomp-runtime')

    def test_a_kept_folder_made_by_hand_still_lets_the_retry_remove_read_only_git_files(self):
        # The player made logs/attempts/3/build-work by hand after the move failed.
        (self.build / 'logs/attempts/3/build-work').mkdir(parents=True)
        player_build._clean_retry_scratch(self.build, self.status, Cancellation())
        self.assertFalse((self.build / 'build-work').exists())
        self.assertEqual((self.build / 'logs/attempts/3/build-work/logs/import-local-pkg.log').read_text(),
                         'failure evidence')

    def test_the_failed_attempt_is_moved_aside_and_older_kept_outputs_go(self):
        older = self.build / 'logs/attempts/2/build-work'
        (older / 'logs').mkdir(parents=True)
        (older / 'logs/old.log').write_text('older evidence')
        git_like_tree(older / 'workspace/local/ps3recomp-lifter')
        events = []
        player_build._clean_retry_scratch(self.build, self.status, Cancellation(), events.append)
        self.assertTrue((self.build / 'logs/attempts/3/build-work/workspace/local/ps3recomp-runtime/src/file.c').is_file())
        self.assertEqual(sorted(p.name for p in older.iterdir()), ['logs'])
        self.assertEqual((older / 'logs/old.log').read_text(), 'older evidence')
        self.assertTrue(any(event['event'] == 'retry-cleanup' for event in events))

    def test_a_folder_that_cannot_be_moved_is_kept_and_named(self):
        with patch.object(platforms, '_busy_delays', return_value=(0.01,)), \
                patch('pathlib.Path.rename', side_effect=PermissionError(13, 'Access is denied')), \
                self.assertRaises(InstallerError) as caught:
            player_build._clean_retry_scratch(self.build, self.status, Cancellation())
        message = str(caught.exception)
        self.assertIn(str(self.build / 'build-work'), message)
        self.assertIn(str(self.build / 'logs/attempts/3/build-work'), message)
        self.assertIn('Nothing was deleted', message)
        self.assertTrue(self.index.is_file())
        self.assertEqual((self.build / 'build-work/logs/import-local-pkg.log').read_text(), 'failure evidence')

    def test_kept_build_files_are_not_walked_for_links(self):
        logs = self.build / 'logs'
        kept = logs / 'attempts/1/build-work'
        (kept / 'workspace/sdk').mkdir(parents=True)
        (kept / 'logs').mkdir()
        self.assertFalse(player_build._logs_hold_links(logs))
        try:
            (kept / 'workspace/sdk/link').symlink_to(kept / 'workspace', target_is_directory=True)
        except OSError:
            self.skipTest('This account cannot make symbolic links')
        with patch('pathlib.Path.rglob', side_effect=AssertionError('walked the kept build files')):
            self.assertFalse(player_build._logs_hold_links(logs))
        (kept / 'logs/link').symlink_to(kept / 'workspace', target_is_directory=True)
        self.assertTrue(player_build._logs_hold_links(logs))
        (kept / 'logs/link').unlink()
        (logs / 'attempts/1/link.json').symlink_to(kept)
        self.assertTrue(player_build._logs_hold_links(logs))


if __name__ == '__main__':
    unittest.main()
