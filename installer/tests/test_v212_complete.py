"""Prepare 2.12 from a complete installation (folder or .zip): synthetic files and identities only."""
import hashlib
import io
import json
from pathlib import Path
import shutil
import stat
import struct
import tempfile
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from mag_installer import v212_complete, v212_prepare
from mag_installer.model import InstallerError
from mag_installer.safety import Cancellation
from test_v212_prepare import identity, psarc

REPO = Path(__file__).resolve().parents[2]
INSTALLER = REPO / 'installer'


def mark_encrypted(archive, name):
    """Set the 'encrypted' flag of one member in both of its headers (zipfile never writes it)."""
    data = bytearray(archive.read_bytes())
    encoded = name.encode()
    for signature, flag, length, start in ((b'PK\x01\x02', 8, 28, 46), (b'PK\x03\x04', 6, 26, 30)):
        offset = data.find(signature)
        while offset >= 0:
            size = int.from_bytes(data[offset + length:offset + length + 2], 'little')
            if bytes(data[offset + start:offset + start + size]) == encoded:
                data[offset + flag] |= 0x1
            offset = data.find(signature, offset + 4)
    archive.write_bytes(bytes(data))


def sfo(title):
    """A minimal synthetic PARAM.SFO holding only TITLE_ID."""
    keys = b'TITLE_ID\0\0\0\0'
    value = title.encode() + b'\0' * (16 - len(title))
    key_start = 20 + 16
    data_start = key_start + len(keys)
    return (b'\0PSF' + struct.pack('<IIII', 0x101, key_start, data_start, 1)
            + struct.pack('<HHIII', 0, 0x0204, len(title) + 1, 16, 0) + keys + value)


class CompleteInstallTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.source = self.base / 'source'; (self.source / 'tools').mkdir(parents=True)
        (self.source / 'profiles').mkdir()
        shutil.copyfile(REPO / 'tools/prepare_v212_install.py', self.source / 'tools/prepare_v212_install.py')
        self.resources = self.source / 'installer'; (self.resources / 'profiles').mkdir(parents=True)
        shutil.copyfile(INSTALLER / 'profiles/retail-v2.12-editions.json',
                        self.resources / 'profiles/retail-v2.12-editions.json')
        self.disc_files = {'PS3_DISC.SFB': b'disc metadata', 'PS3_GAME/PARAM.SFO': sfo('BCUS98110'),
                           'PS3_GAME/USRDIR/EBOOT.BIN': b'old launcher',
                           'PS3_GAME/USRDIR/settings.sdat': b'original settings'}
        self.update_files = {'PARAM.SFO': sfo('BCUS98110'), 'USRDIR/EBOOT.BIN': b'new launcher',
                             'USRDIR/bin/mage_g.self': b'new engine', 'USRDIR/bin/libpace_g.sprx': b'new pace',
                             'USRDIR/tpps.psarc.sdat': b'original tpps'}
        self.patches = {f'patch{i}.psarc': psarc(i, i + 1) for i in range(4)}
        patch_rows = [{'name': name, 'size': len(data), 'sha256': hashlib.sha256(data).hexdigest(),
                       'requires': i, 'provides': i + 1, 'member_count': 1}
                      for i, (name, data) in enumerate(self.patches.items())]
        self.profile = {'schema': 1, 'title_id': 'BCUS98110', 'app_version': '02.12', 'content_level': 4,
                        'disc_files': [identity(p, d) for p, d in self.disc_files.items()],
                        'update_files': [identity(p, d) for p, d in self.update_files.items()],
                        'patches': patch_rows, 'update_pkg': {'name': 'update.pkg', 'size': 1, 'sha256': '0' * 64},
                        'settings_source': 'PS3_GAME/USRDIR/settings.sdat', 'pkg_extractor_sha256': '0' * 64}
        (self.source / 'profiles/retail-v2.12-inputs.json').write_text(json.dumps(self.profile))
        self.output = self.base / 'MAG-2.12-data'

    def write(self, root, files):
        for name, data in files.items():
            path = root / name; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(data)

    def emulator_tree(self, root, title='BCUS98110', patches_at='downloads'):
        """A disc dump beside an emulator's installed game folder, patches elsewhere, plus unrelated files."""
        self.write(root / 'disc dump', self.disc_files)
        self.write(root / 'dev_hdd0/game' / title, self.update_files)
        self.write(root / patches_at, self.patches)
        self.write(root, {'notes.txt': b'unrelated', 'dev_hdd0/game/OTHER/readme.txt': b'unrelated'})
        return root

    def zip_tree(self, tree, archive, extra=()):
        with zipfile.ZipFile(archive, 'w') as handle:
            for path in sorted(tree.rglob('*')):
                if path.is_file():
                    handle.write(path, path.relative_to(tree).as_posix())
            for info, data in extra:
                handle.writestr(info, data)
        return archive

    def prepare(self, complete, output=None):
        return v212_prepare.prepare(self.resources, None, output or self.output, self.base / 'cache', complete=complete)

    def assert_prepared(self, result, output=None):
        output = output or self.output
        self.assertEqual(result['state'], 'decryption-required')
        self.assertEqual(result['retail_target'], 'retail-v2.12')
        self.assertEqual((output / 'disc/PS3_DISC.SFB').read_bytes(), b'disc metadata')
        hdd = output / 'dev_hdd0/game/BCUS98110'
        self.assertEqual((hdd / 'USRDIR/EBOOT.BIN').read_bytes(), b'new launcher')
        self.assertEqual((hdd / 'USRDIR/game.psarc.sdat').read_bytes(), b'original settings')
        self.assertEqual((hdd / 'USRDIR/patches/patch3.psarc').read_bytes(), self.patches['patch3.psarc'])
        self.assertFalse((output / 'notes.txt').exists())
        self.assertTrue((Path(result['decrypted_directory']) / 'USRDIR/bin/libpace_g.sprx').is_file())
        # The kit's own verifier accepts the result, receipt included.
        module, profile = v212_prepare.load_preparer(self.source, Cancellation(), lambda event: None)
        module.verify(output, profile)

    def test_folder_with_disc_dump_and_installed_game_folder(self):
        tree = self.emulator_tree(self.base / 'complete')
        before = {p: p.read_bytes() for p in tree.rglob('*') if p.is_file()}
        self.assert_prepared(self.prepare(tree))
        self.assertEqual({p: p.read_bytes() for p in tree.rglob('*') if p.is_file()}, before)
        # Prepared again into the same folder: verified and reused.
        self.assertTrue(self.prepare(tree)['reused'])

    def test_zip_of_the_folder_and_of_an_earlier_prepared_layout(self):
        archive = self.zip_tree(self.emulator_tree(self.base / 'complete'), self.base / 'complete.zip')
        self.assert_prepared(self.prepare(archive))
        # A MAG-2.12-data folder prepared earlier, zipped, prepares again elsewhere.
        again = self.zip_tree(self.output, self.base / 'prepared.zip')
        second = self.base / 'second' / 'MAG-2.12-data'; second.parent.mkdir()
        self.assert_prepared(self.prepare(again, second), second)

    def test_unsafe_zip_members_are_refused_before_anything_is_written(self):
        tree = self.emulator_tree(self.base / 'complete')
        link = zipfile.ZipInfo('dev_hdd0/link'); link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for name, extra, message in (
            ('climb', [(zipfile.ZipInfo('../escape.txt'), b'x')], 'unsafe member name'),
            ('absolute', [(zipfile.ZipInfo('/etc/escape.txt'), b'x')], 'unsafe member name'),
            ('drive', [(zipfile.ZipInfo('C:/escape.txt'), b'x')], 'unsafe member name'),
            ('link', [(link, b'/etc/passwd')], 'link'),
            ('case', [(zipfile.ZipInfo('NOTES.TXT'), b'x')], 'only by case'),
            ('encrypted', [(zipfile.ZipInfo('locked.bin'), b'x')], 'encrypted'),
        ):
            with self.subTest(name=name):
                archive = self.zip_tree(tree, self.base / f'{name}.zip', extra)
                if name == 'encrypted':
                    mark_encrypted(archive, 'locked.bin')
                with self.assertRaisesRegex(InstallerError, message):
                    self.prepare(archive)
                self.assertFalse(self.output.exists())
                self.assertFalse((self.base / 'escape.txt').exists())

    def test_digital_edition_is_refused_as_not_yet_supported(self):
        tree = self.emulator_tree(self.base / 'digital', title='NPUA70126')
        with self.assertRaisesRegex(InstallerError, r'US digital edition of MAG 2.12 \(NPUA70126\), which is not yet supported'):
            self.prepare(tree)
        self.assertFalse(self.output.exists())
        # Identified by its PARAM.SFO too, whatever the folder is called.
        renamed = self.base / 'renamed'
        self.write(renamed / 'disc', self.disc_files)
        self.write(renamed / 'game', {**self.update_files, 'PARAM.SFO': sfo('NPUA70126')})
        with self.assertRaisesRegex(InstallerError, 'not yet supported'):
            self.prepare(renamed)

    def test_digital_edition_archives_are_named_when_the_disc_copies_are_missing(self):
        table = json.loads((self.resources / 'profiles/retail-v2.12-editions.json').read_text())
        digital = next(e for e in table['editions'] if e['title_id'] == 'NPUA70126')
        digital['known_sizes'] = {'patch0.psarc': 12345}
        (self.resources / 'profiles/retail-v2.12-editions.json').write_text(json.dumps(table))
        tree = self.emulator_tree(self.base / 'complete')
        (tree / 'downloads/patch0.psarc').write_bytes(b'd' * 12345)
        with self.assertRaisesRegex(InstallerError, "patch0.psarc is the digital edition's copy, which is not yet supported"):
            self.prepare(tree)
        self.assertFalse(self.output.exists())

    def test_changed_or_decrypted_files_and_missing_parts_are_refused(self):
        cases = (
            ('changed', lambda t: (t / 'dev_hdd0/game/BCUS98110/USRDIR/EBOOT.BIN').write_bytes(b'NEW launcher'), 'SHA-256 differs'),
            ('decrypted sdat', lambda t: (t / 'dev_hdd0/game/BCUS98110/USRDIR/tpps.psarc.sdat').write_bytes(b'decrypted tpps!'),
             'emulator'),
            ('no disc', lambda t: shutil.rmtree(t / 'disc dump'), 'No complete original disc folder'),
            ('no patch', lambda t: (t / 'downloads/patch2.psarc').unlink(), 'patch2.psarc'),
            ('no game folder', lambda t: shutil.rmtree(t / 'dev_hdd0/game/BCUS98110'), 'No installed MAG 2.12 game folder'),
        )
        for name, change, message in cases:
            with self.subTest(name=name):
                tree = self.emulator_tree(self.base / name.replace(' ', '-'))
                change(tree)
                with self.assertRaisesRegex(InstallerError, message):
                    self.prepare(tree)
                self.assertFalse(self.output.exists())

    def rpcs3_tree(self, root, disc, games_list=True):
        """RPCS3's own folder: its installed game folder (2.12 with the PSARCs where the game keeps them),
        firmware and config, and a games list naming a disc dump kept elsewhere."""
        self.write(root / 'dev_hdd0/game/BCUS98110', {**self.update_files,
                                                      **{f'USRDIR/patches/{n}': d for n, d in self.patches.items()}})
        self.write(root, {'dev_flash/sys/external/libsre.sprx': b'firmware', 'dev_hdd0/game/OTHER00000/USRDIR/x': b'y',
                          'config/config.yml': b'Core: {}\n'})
        self.write(disc, self.disc_files)
        if games_list:
            self.write(root, {'config/games.yml': f'BCUS98110: "{disc.as_posix()}/"\n'.encode()})
        return root

    def test_rpcs3_folder_with_the_disc_its_games_list_names(self):
        root = self.rpcs3_tree(self.base / 'RPCS3', self.base / 'Games/MAG')
        events = []
        result = v212_prepare.prepare(self.resources, None, self.output, self.base / 'cache', complete=root,
                                      events=events.append)
        self.assert_prepared(result)
        self.assertTrue(any(event['event'] == 'v212-emulator-folders' for event in events))
        # Its installed game folder alone works too: the disc comes from the same games list.
        second = self.base / 'second/MAG-2.12-data'; second.parent.mkdir()
        self.assert_prepared(self.prepare(root / 'dev_hdd0/game/BCUS98110', second), second)

    def test_rpcs3_games_folder_disc_without_a_games_list(self):
        root = self.base / 'RPCS3'
        self.rpcs3_tree(root, root / 'games/MAG', games_list=False)
        self.assert_prepared(self.prepare(root))

    def test_rpcs3_folder_without_a_known_disc_says_how_to_add_it(self):
        root = self.rpcs3_tree(self.base / 'RPCS3', self.base / 'Games/MAG', games_list=False)
        with self.assertRaisesRegex(InstallerError, 'No complete original disc folder.*RPCS3.*games list'):
            self.prepare(root)
        self.assertFalse(self.output.exists())

    def test_game_metadata_replaced_by_a_mission_pack_is_named(self):
        dlc_sfo = sfo('BCUS98110') + b'mission pack'
        (self.source / 'profiles/retail-v2.12-dlc.json').write_text(json.dumps({'packs': {
            'interdiction': {'files': [identity('PARAM.SFO', dlc_sfo)]},
            'escalation': {'files': [identity('PARAM.SFO', dlc_sfo)]}}}))
        root = self.rpcs3_tree(self.base / 'RPCS3', self.base / 'Games/MAG')
        (root / 'dev_hdd0/game/BCUS98110/PARAM.SFO').write_bytes(dlc_sfo)  # installed after the update
        with self.assertRaises(InstallerError) as caught:
            self.prepare(root)
        message = str(caught.exception)
        self.assertIn("a mission pack (DLC: Escalation or Interdiction)'s copy", message)
        self.assertIn('Use the other Prepare 2.12 choice', message)
        self.assertIn('Additional PKG folder', message)
        self.assertIn(str(root / 'dev_hdd0/game/BCUS98110/USRDIR/patches'), message)
        self.assertFalse(self.output.exists())
        # Replaced by something else: still named as not the update's copy.
        (root / 'dev_hdd0/game/BCUS98110/PARAM.SFO').write_bytes(sfo('BCUS98110') + b'other')
        with self.assertRaisesRegex(InstallerError, "not the 2.12 update's copy"):
            self.prepare(root)

    def test_links_in_a_folder_are_refused(self):
        tree = self.emulator_tree(self.base / 'complete')
        try:
            (tree / 'shortcut').symlink_to(tree / 'notes.txt')
        except OSError:
            self.skipTest('symlinks unavailable')
        with self.assertRaisesRegex(InstallerError, 'link'):
            self.prepare(tree)

    def test_output_must_stay_outside_the_complete_installation(self):
        tree = self.emulator_tree(self.base / 'complete')
        with self.assertRaisesRegex(InstallerError, 'overlap'):
            self.prepare(tree, tree / 'MAG-2.12-data')

    def test_sfo_title(self):
        self.assertEqual(v212_complete.sfo_title(sfo('BCUS98110')), 'BCUS98110')
        self.assertIsNone(v212_complete.sfo_title(b'not an sfo'))
        self.assertIsNone(v212_complete.sfo_title(sfo('BCUS98110')[:30]))


class EditionTableTests(unittest.TestCase):
    def test_shipped_table_supports_the_disc_edition_and_names_the_digital_one(self):
        editions = v212_complete.load_editions(INSTALLER)
        disc = editions['BCUS98110']
        self.assertEqual(disc['status'], 'supported')
        self.assertTrue((REPO / disc['identities']).is_file())
        self.assertEqual(json.loads((REPO / disc['identities']).read_text())['title_id'], 'BCUS98110')
        import importlib.util
        spec = importlib.util.spec_from_file_location('targets_for_editions', REPO / 'tools/targets.py')
        targets = importlib.util.module_from_spec(spec); spec.loader.exec_module(targets)
        self.assertIn(disc['lift_target'], targets.TARGET_NAMES)
        self.assertEqual(editions['NPUA70126']['status'], 'not-yet-supported')
        # The digital sizes are the research reference's (docs/retail-v2.12-research-sources.md).
        self.assertEqual(editions['NPUA70126']['known_sizes'],
                         {'patch_r000000_445230.psarc': 1356861654, 'patch_r445230_465304.psarc': 161377260})

    def test_malformed_tables_are_refused(self):
        good = json.loads((INSTALLER / 'profiles/retail-v2.12-editions.json').read_text())
        def broken(change):
            table = json.loads(json.dumps(good)); change(table); return table
        for name, table in (
            ('schema', broken(lambda t: t.update(schema=2))),
            ('target', broken(lambda t: t.update(target='retail-v1.0'))),
            ('status', broken(lambda t: t['editions'][0].update(status='maybe'))),
            ('title', broken(lambda t: t['editions'][0].update(title_id='bad'))),
            ('duplicate', broken(lambda t: t['editions'].append(dict(t['editions'][0])))),
            ('escape', broken(lambda t: t['editions'][0].update(identities='../secret.json'))),
            ('no lift target', broken(lambda t: t['editions'][0].update(lift_target=None))),
            ('extra field', broken(lambda t: t['editions'][0].update(url='https://example.invalid'))),
        ):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                (Path(tmp) / 'profiles').mkdir()
                (Path(tmp) / 'profiles/retail-v2.12-editions.json').write_text(json.dumps(table))
                with self.assertRaises(InstallerError):
                    v212_complete.load_editions(Path(tmp))


class CompleteInstallEntryPointTests(unittest.TestCase):
    def test_cli_dispatches_complete_and_refuses_mixed_inputs(self):
        from mag_installer import __main__ as entry
        with patch.object(v212_prepare, 'prepare') as prepare, redirect_stdout(io.StringIO()):
            self.assertEqual(entry.main(['prepare-v212', '--complete', '/in/MAG-2.12.zip', '--output', '/out/data']), 0)
            self.assertEqual(prepare.call_args.kwargs['complete'], Path('/in/MAG-2.12.zip'))
            self.assertNotIn('local_dir', prepare.call_args.kwargs)
            prepare.reset_mock()
            for args in (['--complete', '/in/x', '--disc', '/disc'], ['--disc', '/disc'], []):
                with self.subTest(args=args), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as failure:
                    entry.main(['prepare-v212', '--output', '/out/data', *args])
                self.assertEqual(failure.exception.code, 2)
            prepare.assert_not_called()

    def test_window_controller_dispatches_complete_without_disc_or_update_folder(self):
        from mag_installer.gui import PlayerBuildController
        calls = []
        def prepare(root, disc, output, cache, **kwargs):
            calls.append((disc, output, kwargs.get('complete'), kwargs.get('local_dir')))
            return {'state': 'decryption-required', 'installation': str(output), 'decryption': {'commands': []}}
        with tempfile.TemporaryDirectory() as tmp:
            controller = PlayerBuildController(Path(tmp), readiness=lambda _root: {'ready': True}, preparer=prepare)
            controller.start_prepare(None, Path(tmp) / 'MAG-2.12-data', Path(tmp) / 'cache', complete=Path(tmp) / 'MAG.zip')
            controller.worker.join(5)
            controller.poll()
            self.assertEqual(calls, [(None, Path(tmp) / 'MAG-2.12-data', Path(tmp) / 'MAG.zip', None)])
            with self.assertRaisesRegex(InstallerError, 'preparation location'):
                controller.start_prepare(None, '', Path(tmp) / 'cache', complete=Path(tmp) / 'MAG.zip')


if __name__ == '__main__':
    unittest.main()
