"""Windows file errors around Prepare 2.12: folder permissions, access denials, path lengths.

Prepare 2.12 staged its prepared installation and the decryption folder in tempfile folders.
Python 3.12.4 and later give such a folder a protected DACL (SYSTEM, Administrators and its owner
only), and the folder renamed out of it keeps that. A player could then not read the files RPCS3,
run as administrator, decrypted into MAG-2.12-data-decrypted ([Errno 13] Permission denied).
Synthetic only: the preparation runs on invented files.
"""
import errno
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

from mag_installer import platforms, ux
from mag_installer.model import InstallerError

import test_v212_prepare  # a module import, so its tests are not collected twice

INSTALLER = Path(__file__).resolve().parents[1]
REPO = INSTALLER.parent


def prepared_case(test):
    """A synthetic Prepare 2.12 fixture (test_v212_prepare's), set up for this test."""
    case = test_v212_prepare.PreparationTests('test_local_inputs_assemble_verified_disc_and_hdd_without_mutating_source')
    case.setUp()
    test.addCleanup(case.doCleanups)
    return case


@unittest.skipUnless(os.name == 'nt', 'Windows folder permissions')
class PreparedFolderPermissionTests(unittest.TestCase):
    def assertInherits(self, path, reference):
        from test_folder_permissions import dacl
        flags, aces = dacl(path)
        expected_flags, expected = dacl(reference)
        self.assertNotIn('P', flags, f'{path} has a protected DACL: D:{flags}{"".join(f"({a})" for a in aces)}')
        self.assertTrue(all('ID' in ace.split(';')[1] for ace in aces), f'{path} has explicit entries: {aces}')
        self.assertEqual(aces, expected, f'{path} differs from a folder made in place')

    def test_prepared_installation_and_decryption_folder_inherit_from_their_parent(self):
        case = prepared_case(self)
        case.prepare()
        control = case.base / 'made-in-place'
        control.mkdir()
        (control / 'file.bin').write_bytes(b'control')
        installation, decrypted = case.base / 'installation', case.base / 'installation-decrypted'
        for path in (installation, installation / 'dev_hdd0/game/BCUS98110/USRDIR', decrypted, decrypted / 'USRDIR',
                     decrypted / 'USRDIR/bin'):
            self.assertInherits(path, control)
        for path in (installation / 'dev_hdd0/game/BCUS98110/USRDIR/EBOOT.BIN', decrypted / 'USRDIR/EBOOT.BIN'):
            self.assertInherits(path, control / 'file.bin')
        # What RPCS3 writes beside them inherits the same entries.
        (decrypted / 'USRDIR/EBOOT.elf').write_bytes(b'decrypted by the player')
        self.assertInherits(decrypted / 'USRDIR/EBOOT.elf', control / 'file.bin')

    def test_the_kit_assembler_stages_in_an_inheriting_folder(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('_assembler_under_test', REPO / 'tools/prepare_v212_install.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as temp:
            parent = Path(temp)
            control = parent / 'made-in-place'
            control.mkdir()
            with module.staging_directory('.MAG-2.12-data.staging-', parent) as scratch:
                self.assertInherits(Path(scratch), control)
                left = Path(scratch) / 'read-only.bin'
                left.write_bytes(b'x')
                left.chmod(stat.S_IREAD)
            self.assertFalse(Path(scratch).exists())

    def test_an_owner_only_folder_is_found_and_named(self):
        if sys.version_info < (3, 12, 4):
            self.skipTest('This Python ignores mkdir modes on Windows')
        # tempfile's own folders are owner-only too: start from one made with default permissions,
        # in the user's temporary folder, which inherits from the profile.
        plain = Path(tempfile.gettempdir()) / ('mag-acl-' + secrets.token_hex(6))
        plain.mkdir()
        self.addCleanup(shutil.rmtree, plain, ignore_errors=True)
        self.assertIsNone(platforms.owner_only_folder(plain))
        strict = plain / 'MAG-2.12-data-decrypted'
        strict.mkdir(mode=0o700)  # as earlier installers made it
        (strict / 'USRDIR').mkdir()
        (strict / 'USRDIR/EBOOT.elf').write_bytes(b'x')
        self.assertEqual(platforms.owner_only_folder(strict / 'USRDIR/EBOOT.elf'), strict)
        hint = platforms.access_hint(strict / 'USRDIR/EBOOT.elf')
        self.assertIn(f'icacls "{strict}" /reset /T /C', hint)

    def test_long_path_setting_reads(self):
        self.assertIsInstance(platforms.long_paths_enabled(), bool)


class FolderRouteTests(unittest.TestCase):
    def test_prepare_modules_make_folders_through_the_permission_helpers(self):
        # mkdtemp and TemporaryDirectory protect a folder on Windows (platforms.py).
        direct = re.compile(r'mode\s*=\s*0o700|mkdtemp\(|TemporaryDirectory\(')
        for name in ('v212_prepare.py', 'v212_complete.py', 'pkg_import.py'):
            source = (INSTALLER / 'mag_installer' / name).read_text(encoding='utf-8')
            self.assertEqual([line.strip() for line in source.splitlines() if direct.search(line)], [], name)
        tool = (REPO / 'tools/prepare_v212_install.py').read_text(encoding='utf-8')
        before, helper = tool.split('def staging_directory', 1)
        after = helper.split('\ndef ', 1)[1]  # everything but the helper's own POSIX branch
        self.assertNotRegex(before + after, r'TemporaryDirectory\(|mkdtemp\(')


class ExplanationTests(unittest.TestCase):
    def test_an_owner_only_folder_gets_the_exact_repair(self):
        folder = Path('D:/Games/MAG-2.12-data-decrypted')
        with patch.object(platforms, 'owner_only_folder', return_value=folder):
            hint = platforms.access_hint(folder / 'USRDIR/EBOOT.elf', windows=True)
        self.assertIn(f'icacls "{folder}" /reset /T /C', hint)
        self.assertIn('administrator', hint)

    def test_other_denials_name_the_likely_causes(self):
        with patch.object(platforms, 'owner_only_folder', return_value=None):
            hint = platforms.access_hint(Path('D:/OneDrive/MAG-2.12-data/x'), windows=True)
        for cause in ('administrator', 'RPCS3', 'OneDrive', 'Controlled folder access'):
            self.assertIn(cause, hint)

    def test_the_failure_shown_to_the_player_explains_errno_13(self):
        path = str(Path(tempfile.gettempdir()) / 'MAG-2.12-data-decrypted/USRDIR/EBOOT.elf')
        try:
            try:
                raise PermissionError(errno.EACCES, 'Permission denied', path)
            except PermissionError as exc:
                raise InstallerError(str(exc)) from exc
        except InstallerError as exc:
            message = ux.error_message(exc)
        self.assertTrue(message.startswith('[Errno 13] Permission denied'))
        self.assertGreater(len(message.splitlines()), 1)
        self.assertIn(path, message.splitlines()[1])
        self.assertEqual(ux.error_message(InstallerError('plain failure')), 'plain failure')
        self.assertEqual(ux.error_message(ValueError()), 'ValueError')

    def test_a_too_long_path_is_explained(self):
        deep = 'C:/' + 'd' * 300
        hint = platforms.os_error_hint(OSError(errno.ENAMETOOLONG, 'File name too long', deep))
        self.assertIn('too long', hint)
        self.assertIn('LongPathsEnabled', hint)

    def test_preparation_refuses_a_location_too_deep_for_windows_before_copying(self):
        case = prepared_case(self)
        parent = case.base / ('deep' * 60)
        parent.mkdir()
        with patch.object(platforms, 'path_limited', return_value=True), \
                self.assertRaisesRegex(InstallerError, 'too deep for Windows.*LongPathsEnabled'):
            from mag_installer import v212_prepare
            v212_prepare.prepare(case.resources, case.disc, parent / 'installation', case.base / 'cache',
                                 local_dir=case.updates, pkg_extractor=case.extractor)
        self.assertFalse((case.base / 'cache').exists())
        self.assertFalse((parent / 'installation').exists())
        with patch.object(platforms, 'path_limited', return_value=False):
            platforms.check_path_room(parent, 200, 'The preparation folder\'s location', 'C:\\MAG-2.12-data')

    @unittest.skipIf(os.name == 'nt' or (hasattr(os, 'geteuid') and os.geteuid() == 0), 'POSIX permission bits')
    def test_an_unreadable_folder_in_a_complete_installation_is_named(self):
        from mag_installer.safety import Cancellation
        from mag_installer.v212_complete import open_source
        with tempfile.TemporaryDirectory() as temp:
            hidden = Path(temp) / 'complete/disc/PS3_GAME'
            hidden.mkdir(parents=True)
            hidden.chmod(0)
            try:
                with self.assertRaisesRegex(InstallerError, 'Cannot read .*PS3_GAME'):
                    open_source(Path(temp) / 'complete', Cancellation())
            finally:
                hidden.chmod(0o700)


if __name__ == '__main__':
    unittest.main()
