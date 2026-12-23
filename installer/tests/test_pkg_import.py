"""Generic local packages: invented containers and payloads only."""
import base64
import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

from mag_installer import pkg_import
from mag_installer.model import InstallerError
from mag_installer.safety import Cancellation, Cancelled

HDD = 'dev_hdd0/game/BCUS98110/USRDIR/'


def sfo(**values):
    names = bytearray(); body = bytearray(); rows = bytearray()
    for name, value in values.items():
        raw = value.encode() + b'\0'
        rows += struct.pack('<HHIII', len(names), 0x204, len(raw), len(raw), len(body))
        names += name.encode() + b'\0'; body += raw
    start = 20 + len(rows)
    return struct.pack('<4sIIII', b'\0PSF', 0x101, start, start + len(names), len(values)) + rows + names + body


def package(path, files, *, title='BCUS98110', content='UP0001-BCUS98110_00-LOCALMOD00000001'):
    entries = [('PARAM.SFO', sfo(TITLE_ID=title, TITLE='Invented local package')), *files]
    data = json.dumps([(name, base64.b64encode(body).decode()) for name, body in entries]).encode()
    header = bytearray(192); header[:4] = b'\x7fPKG'
    struct.pack_into('>HH', header, 4, 0, 1)
    struct.pack_into('>I', header, 0x14, len(entries))
    struct.pack_into('>QQQ', header, 0x18, len(header) + len(data), len(header), len(data))
    header[0x30:0x30 + len(content)] = content.encode()
    path.write_bytes(header + data)
    return path


EXTRACTOR = '''import base64,json,os,sys
from pathlib import Path
def out_path(root,name): return str(Path(root)/name)
def main():
 for name,body in json.loads(Path(sys.argv[1]).read_bytes()[192:]):
  if '--list' in sys.argv:
   print(f'  {len(base64.b64decode(body)):12}  {name}  [debug]');continue
  target=Path(out_path(sys.argv[2],name));target.parent.mkdir(parents=True,exist_ok=True)
  target.write_bytes(base64.b64decode(body))
'''


class PackageImportTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(); self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.folder = self.root / 'packages'; self.folder.mkdir()
        self.workspace = self.root / 'workspace'; (self.workspace / 'profiles').mkdir(parents=True)
        sdk = self.workspace / 'sdk'; (sdk / 'tools').mkdir(parents=True)
        helper = sdk / 'tools/pkg_extract.py'; helper.write_text(EXTRACTOR)
        (self.workspace / 'profiles/retail-v2.12-inputs.json').write_text(json.dumps(
            {'pkg_extractor_sha256': hashlib.sha256(helper.read_bytes()).hexdigest()}))
        self.config = {'retail_target': 'retail-v2.12', 'package_folder': str(self.folder),
                       'python': sys.executable, 'sdks': {'runtime': {'path': str(sdk)}}}
        self.token = Cancellation()
        self.data = 'run/mag/ps3/levels/invented.psarc'

    def prepare(self, events=lambda _event: None):
        return pkg_import.prepare(self.config, self.workspace, self.token, events)

    def test_no_selection_is_inert_and_v1_rejects_selection(self):
        self.assertIsNone(pkg_import.prepare({}, self.workspace, self.token, lambda _event: None))
        self.assertEqual(pkg_import.load({}, self.workspace, {}, self.token), ({}, {}))
        with self.assertRaisesRegex(InstallerError, '2.12'):
            pkg_import.prepare({**self.config, 'retail_target': 'retail-v1.0'}, self.workspace, self.token, lambda _event: None)

    def test_local_folder_imports_every_pkg_in_order_and_replaces_data_independently(self):
        first = package(self.folder / '10-first.pkg', [('USRDIR/' + self.data, b'first data')])
        second = package(self.folder / '20-second.PKG', [('USRDIR/' + self.data, b'second data'),
                                                       ('USRDIR/edat/invented.edat', b'invented metadata')])
        originals = [path.read_bytes() for path in (first, second)]
        self.prepare()
        base = {HDD + self.data: {'size': 4, 'sha256': hashlib.sha256(b'base').hexdigest()}}
        files, metadata = pkg_import.load(self.config, self.workspace, base, self.token)
        self.assertEqual([item['name'] for item in metadata['packages']], ['10-first.pkg', '20-second.PKG'])
        self.assertEqual(metadata['packages'][0]['title'], 'Invented local package')
        game = self.root / 'game'; target = game / HDD / self.data
        target.parent.mkdir(parents=True); target.write_bytes(b'base')
        baseline = self.root / 'original-data'; baseline.write_bytes(b'base')
        target.unlink(); target.hardlink_to(baseline)
        pkg_import.stage(files, metadata, game, self.token)
        self.assertEqual(target.read_bytes(), b'second data')
        self.assertEqual(baseline.read_bytes(), b'base')
        self.assertFalse((game / 'dev_hdd0/game/BCUS98110/PARAM.SFO').exists())
        receipt = json.loads((game / pkg_import.RECEIPT).read_text())
        self.assertEqual(receipt['files'][HDD + self.data]['action'], 'replace')
        self.assertEqual(receipt['files'][HDD + self.data]['previous_sha256'], base[HDD + self.data]['sha256'])
        self.assertEqual(receipt['files'][HDD + self.data]['package'], '20-second.PKG')
        self.assertEqual([path.read_bytes() for path in (first, second)], originals)
        self.assertNotIn(str(self.root), json.dumps(receipt))

    def test_trophy_data_is_skipped_and_reported(self):
        # Like the official 2.12 update: trophy data beside the game data.
        package(self.folder / 'a.pkg', [('TROPDIR/NPWR99999_00/TROPHY.TRP', b'invented trophies'),
                                        ('USRDIR/' + self.data, b'new data')])
        events = []
        manifest = self.prepare(events.append)
        self.assertEqual(list(manifest['files']), [HDD + self.data])
        imported = next(event for event in events if event['event'] == 'package-imported')
        self.assertEqual(imported['trophy_files'], 1)
        self.assertIn('trophy', imported['message'])
        files, metadata = pkg_import.load(self.config, self.workspace, {}, self.token)
        self.assertEqual(list(files), [HDD + self.data])
        self.assertNotIn('TROPDIR', json.dumps(metadata))

    def test_a_package_with_trophies_only_still_has_no_game_data(self):
        package(self.folder / 'a.pkg', [('TROPDIR/NPWR99999_00/TROPHY.TRP', b'invented trophies')])
        with self.assertRaisesRegex(InstallerError, 'no supported game data'):
            self.prepare()

    def test_other_paths_name_the_package_and_what_is_supported(self):
        package(self.folder / 'odd.pkg', [('LICDIR/LIC.DAT', b'x')])
        with self.assertRaisesRegex(InstallerError, r'odd\.pkg: LICDIR/LIC\.DAT.*USRDIR'):
            self.prepare()

    def known_packs(self, **files):
        """The kit's add-on pack profile, listing invented files as the known-good Escalation ones."""
        (self.workspace / 'profiles/retail-v2.12-dlc.json').write_text(json.dumps({'packs': {'escalation': {'files': [
            {'path': 'PARAM.SFO', 'size': 1, 'sha256': '0' * 64},
            *({'path': 'USRDIR/' + name, 'size': len(body), 'sha256': hashlib.sha256(body).hexdigest()}
              for name, body in files.items())]}}}))

    def mismatches(self, events):
        return [event for event in events if event['event'] == 'package-identity-mismatch']

    def test_known_pack_files_are_checked_without_a_word(self):
        self.known_packs(**{self.data: b'known good level'})
        package(self.folder / 'a.pkg', [('USRDIR/' + self.data, b'known good level'), ('USRDIR/run/other.dat', b'unlisted')])
        events = []
        manifest = self.prepare(events.append)
        self.assertEqual(manifest['identity'], {'checked': 1, 'mismatches': []})
        self.assertEqual([event['event'] for event in events if 'identity' in event['event']], [])

    def test_truncated_pack_level_warns_and_still_installs(self):
        self.known_packs(**{self.data: b'known good level'})
        package(self.folder / 'pack.pkg', [('USRDIR/' + self.data, b'known')])
        events = []
        self.prepare(events.append)
        warning, = self.mismatches(events)
        self.assertEqual((warning['status'], warning['name'], warning['pack']), ('warning', 'pack.pkg', 'Escalation'))
        self.assertEqual(warning['files'], [HDD + self.data])
        for part in ('WARNING: pack.pkg', f'{self.data} is 5 bytes, expected 16', 'may load without working ground',
                     'copy the original Escalation PKG again'):
            self.assertIn(part, warning['message'])
        from mag_installer.ux import format_event
        self.assertEqual(format_event(warning), warning['message'])  # the wizard's and the console's text
        # The build goes on, says it again when the file is staged, and records it.
        files, metadata = pkg_import.load(self.config, self.workspace, {}, self.token)
        game = self.root / 'game'; game.mkdir(); staged = []
        self.assertEqual(pkg_import.stage(files, metadata, game, self.token, staged.append), 1)
        self.assertEqual(self.mismatches(staged), [warning])
        self.assertEqual((game / HDD / self.data).read_bytes(), b'known')
        receipt = json.loads((game / pkg_import.RECEIPT).read_text())
        self.assertEqual(receipt['identity'], {'checked': 1, 'mismatches': [{
            'file': HDD + self.data, 'package': 'pack.pkg', 'pack': 'Escalation', 'size': 5,
            'sha256': hashlib.sha256(b'known').hexdigest(), 'expected_size': 16,
            'expected_sha256': hashlib.sha256(b'known good level').hexdigest()}]})

    def test_same_size_with_other_contents_is_a_mismatch(self):
        self.known_packs(**{self.data: b'known good level'})
        package(self.folder / 'a.pkg', [('USRDIR/' + self.data, b'other good level')])
        events = []; self.prepare(events.append)
        warning, = self.mismatches(events)
        self.assertIn('has the expected size (16 bytes) but different contents (SHA-256 '
                      + hashlib.sha256(b'other good level').hexdigest()[:12], warning['message'])

    def test_the_last_package_decides_and_each_package_warns_once(self):
        names = [f'run/audio/{i}.xvag' for i in range(5)]
        self.known_packs(**{self.data: b'level', **{name: b'sound' for name in names}})
        package(self.folder / '1.pkg', [('USRDIR/' + self.data, b'bad'), *(('USRDIR/' + name, b'x') for name in names)])
        package(self.folder / '2.pkg', [('USRDIR/' + self.data, b'level')])  # replaces the bad level
        events = []; self.prepare(events.append)
        warning, = self.mismatches(events)
        self.assertEqual((warning['name'], len(warning['files'])), ('1.pkg', 5))
        self.assertIn('and 2 more, listed in additional-packages.json', warning['message'])
        self.assertIn('Parts of Escalation may not work.', warning['message'])
        self.assertNotIn('ground', warning['message'])

    def test_unrelated_files_are_not_judged_and_a_missing_profile_is_said(self):
        self.known_packs(**{'run/mag/ps3/levels/other.psarc': b'level'})
        package(self.folder / 'mod.pkg', [('USRDIR/' + self.data, b'a local mod')])
        events = []
        self.assertEqual(self.prepare(events.append)['identity'], {'checked': 0, 'mismatches': []})
        self.assertEqual([event['event'] for event in events if 'identity' in event['event']], [])
        import shutil
        shutil.rmtree(self.workspace / 'local')
        (self.workspace / 'profiles/retail-v2.12-dlc.json').write_text('not json')
        events = []; self.prepare(events.append)
        self.assertIn('package-identity-unchecked', [event['event'] for event in events])

    def base_update(self, path, files):
        """Make path the kit profile's official 2.12 update PKG (by its size and SHA-256)."""
        package(path, files, content='UP9000-BCUS98110_00-MAGPATCH00000001')
        profile = self.workspace / 'profiles/retail-v2.12-inputs.json'
        data = json.loads(profile.read_text())
        data['update_pkg'] = {'name': path.name, 'size': path.stat().st_size,
                              'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
        profile.write_text(json.dumps(data))
        return path

    def test_the_official_update_pkg_is_skipped_beside_other_packages(self):
        # A folder holding the update PKG Prepare 2.12 already applied, plus a DLC-like package.
        self.base_update(self.folder / 'UP9000-BCUS98110_00-MAGPATCH00000001-A0212-V0100-PE.pkg',
                         [('TROPDIR/NPWR99999_00/TROPHY.TRP', b'trophies'), ('USRDIR/EBOOT.BIN', b'SCE\0invented')])
        package(self.folder / 'dlc.pkg', [('USRDIR/' + self.data, b'dlc data')])
        events = []
        manifest = self.prepare(events.append)
        self.assertEqual([row['name'] for row in manifest['packages']], ['dlc.pkg'])
        self.assertEqual([row['reason'] for row in manifest['skipped']], ['base-update'])
        skipped = [event for event in events if event['event'] == 'package-skipped']
        self.assertEqual(len(skipped), 1)
        self.assertIn('official 2.12 update', skipped[0]['message'])
        files, metadata = pkg_import.load(self.config, self.workspace, {}, self.token)
        self.assertEqual(list(files), [HDD + self.data])
        self.assertEqual([row['name'] for row in metadata['packages']], ['dlc.pkg'])

    def test_a_folder_with_only_the_official_update_changes_nothing(self):
        self.base_update(self.folder / 'update.pkg', [('USRDIR/EBOOT.BIN', b'SCE\0invented')])
        self.assertEqual(self.prepare()['packages'], [])
        self.assertEqual(pkg_import.load(self.config, self.workspace, {}, self.token), ({}, {}))
        game = self.root / 'game'; game.mkdir()
        self.assertEqual(pkg_import.stage({}, {}, game, self.token), 0)
        self.assertFalse((game / pkg_import.RECEIPT).exists())

    def test_a_changed_update_pkg_is_no_longer_skipped(self):
        path = self.base_update(self.folder / 'update.pkg', [('USRDIR/EBOOT.BIN', b'SCE\0invented')])
        package(path, [('USRDIR/EBOOT.BIN', b'SCE\0changed')], content='UP9000-BCUS98110_00-MAGPATCH00000001')
        with self.assertRaisesRegex(InstallerError, 'executable inputs.*update.pkg'):
            self.prepare()

    def test_extraction_logs_stay_in_the_build_logs_after_a_failure(self):
        logs = self.workspace.parent / 'logs'; logs.mkdir()
        helper = Path(self.config['sdks']['runtime']['path']) / 'tools/pkg_extract.py'
        helper.write_text(EXTRACTOR + '\n if "--list" not in sys.argv: raise SystemExit(3)\n')
        profile = self.workspace / 'profiles/retail-v2.12-inputs.json'
        profile.write_text(json.dumps({'pkg_extractor_sha256': hashlib.sha256(helper.read_bytes()).hexdigest()}))
        package(self.folder / 'a.pkg', [('USRDIR/' + self.data, b'new')])
        with self.assertRaises(InstallerError) as caught:
            self.prepare()
        log = logs / 'import-local-pkg-000.log'
        self.assertIn(str(log), str(caught.exception))
        self.assertTrue(log.is_file())
        self.assertTrue((logs / 'import-local-pkg-000.list.log').is_file())

    def test_wrong_target_and_missing_payload_are_rejected(self):
        path = package(self.folder / 'wrong.pkg', [('USRDIR/a', b'x')], title='OTHER0000')
        with self.assertRaisesRegex(InstallerError, 'target|title'):
            self.prepare()
        path.unlink(); package(path, [])
        with self.assertRaisesRegex(InstallerError, 'payload|game data'):
            self.prepare()

    def test_traversal_duplicate_case_collision_and_code_are_rejected(self):
        for files in ([('../outside', b'x')], [('USRDIR/data', b'a'), ('USRDIR/data', b'b')],
                      [('USRDIR/data', b'a'), ('USRDIR/DATA', b'b')],
                      [('USRDIR/run/Levels/a', b'a'), ('USRDIR/run/levels/b', b'b')], [('USRDIR/EBOOT.BIN', b'x')],
                      [('USRDIR/bin/mage_g.self', b'x')], [('USRDIR/run/code.prx', b'x')],
                      [('USRDIR/run/disguised.dat', b'\x7fELFfake')]):
            with self.subTest(files=files):
                package(self.folder / 'bad.pkg', files)
                with self.assertRaises(InstallerError):
                    self.prepare()
                self.assertFalse((self.root / 'outside').exists())
                self.assertFalse((self.workspace / pkg_import.IMPORTED).exists())

    def test_changed_package_or_imported_payload_is_rejected_before_staging(self):
        path = package(self.folder / 'a.pkg', [('USRDIR/' + self.data, b'new')])
        self.prepare()
        original = path.read_bytes(); path.write_bytes(original + b'changed')
        with self.assertRaises(InstallerError): pkg_import.load(self.config, self.workspace, {}, self.token)
        path.write_bytes(original)
        files, _ = pkg_import.load(self.config, self.workspace, {}, self.token)
        next(iter(files.values()))['source'].write_bytes(b'changed')
        with self.assertRaises(InstallerError): pkg_import.load(self.config, self.workspace, {}, self.token)

    def test_cancel_during_import_does_not_publish(self):
        package(self.folder / 'a.pkg', [('USRDIR/' + self.data, b'new')])
        def events(event):
            if event['event'] == 'package-imported': self.token.cancel()
        with self.assertRaises(Cancelled): self.prepare(events)
        self.assertFalse((self.workspace / pkg_import.IMPORTED).exists())

    def test_empty_folder_case_colliding_pkg_names_and_symlinks_are_rejected(self):
        with self.assertRaisesRegex(InstallerError, 'PKG'): pkg_import.scan(self.folder, self.token)
        file = package(self.folder / 'a.pkg', [('USRDIR/' + self.data, b'new')])
        link = self.folder / 'b.pkg'
        try: link.symlink_to(file)
        except OSError: self.skipTest('symlinks unavailable')
        with self.assertRaises(InstallerError): pkg_import.scan(self.folder, self.token)

    def test_build_binding_changes_when_selected_pkg_bytes_change(self):
        from mag_installer.player_build import _binding
        path = package(self.folder / 'a.pkg', [('USRDIR/' + self.data, b'first')])
        installation = self.root / 'base'; installation.mkdir()
        (installation / 'installation-receipt.json').write_text('{}')
        inputs = {'retail_target': 'retail-v2.12', 'installation': str(installation),
                  'package_folder': str(self.folder)}
        for key in ('eboot_elf', 'engine_elf', 'pace_prx', 'firmware'):
            file = self.root / key; file.write_bytes(b'invented input'); inputs[key] = str(file)
        record = {'host': 'linux-x86_64', 'kit': {}}
        before = _binding(inputs, record, self.token)
        package(path, [('USRDIR/' + self.data, b'second')])
        after = _binding(inputs, record, self.token)
        self.assertNotEqual(before['additional_packages'], after['additional_packages'])

    def test_shared_desktop_staging_applies_packages_after_verified_base(self):
        from mag_installer.native_package_target import load_package_inputs, stage_update
        from test_native_package_v212 import fixture
        base_root = self.root / 'base-fixture'; base_root.mkdir()
        workspace, installation, _, _ = fixture(base_root)
        package(self.folder / 'a.pkg', [('USRDIR/game.psarc.sdat', b'modified game data')])
        # Use the real synthetic import plus the existing complete native-package fixture.
        self.prepare()
        import shutil
        shutil.copytree(self.workspace / pkg_import.IMPORTED, workspace / pkg_import.IMPORTED)
        config = {'retail_target': 'retail-v2.12', 'package_folder': str(self.folder)}
        inputs = load_package_inputs(config, workspace, 'MagRecomp', self.token)
        game = self.root / 'packaged-game'
        original_write = Path.write_text
        def windows_text_default(path, data, *args, **kwargs):
            kwargs.setdefault('newline', '\r\n')
            return original_write(path, data, *args, **kwargs)
        # Reproduce Windows text-mode translation even on Unix test hosts.
        with patch.object(Path, 'write_text', windows_text_default):
            stage_update(inputs, game, self.token)
        self.assertNotIn(b'\r\n', (game / pkg_import.RECEIPT).read_bytes())
        self.assertEqual((game / HDD / 'game.psarc.sdat').read_bytes(), b'modified game data')
        self.assertEqual((installation / HDD / 'game.psarc.sdat').read_bytes(), b'synthetic disc')
        self.assertEqual(inputs.runtime_metadata['additional_packages'][0]['name'], 'a.pkg')
        self.assertEqual(inputs.runtime_metadata['package_overlay_sha256'],
                         hashlib.sha256((game / pkg_import.RECEIPT).read_bytes()).hexdigest())

    def test_copy_stops_before_writing_beyond_the_bound_identity(self):
        source = self.root / 'growing-input'; source.write_bytes(b'x' * 1000000)
        target = self.root / 'bounded-copy'
        row = {'size': 10, 'sha256': hashlib.sha256(b'x' * 10).hexdigest()}
        with self.assertRaises(InstallerError): pkg_import._copy(source, target, row, self.token)
        self.assertLessEqual(target.stat().st_size, row['size'])

    def test_declared_oversize_and_out_of_bounds_reads_fail_before_decryption(self):
        helper = Path(self.config['sdks']['runtime']['path']) / 'tools/pkg_extract.py'
        package(self.folder / 'a.pkg', [('USRDIR/' + self.data, b'new')])
        malicious = EXTRACTOR.replace('len(base64.b64decode(body)):12', '(1 << 50):12')
        for code in (malicious, EXTRACTOR.replace(" for name,body", " open(sys.argv[1], 'rb').read(1 << 50)\n for name,body")):
            helper.write_text(code)
            (self.workspace / 'profiles/retail-v2.12-inputs.json').write_text(json.dumps(
                {'pkg_extractor_sha256': hashlib.sha256(helper.read_bytes()).hexdigest()}))
            with self.assertRaises(InstallerError): self.prepare()
            self.assertFalse((self.workspace / pkg_import.IMPORTED).exists())

    def test_prefix_case_collisions_across_packages_and_base_are_rejected(self):
        first = package(self.folder / 'a.pkg', [('USRDIR/run/Levels/a', b'a')])
        package(self.folder / 'b.pkg', [('USRDIR/run/levels/b', b'b')])
        with self.assertRaises(InstallerError): self.prepare()
        (self.folder / 'b.pkg').unlink()
        self.prepare()
        with self.assertRaises(InstallerError):
            pkg_import.load(self.config, self.workspace, {HDD + 'run/levels/base': {}}, self.token)

    def test_pinned_extractor_cannot_be_substituted(self):
        package(self.folder / 'a.pkg', [('USRDIR/' + self.data, b'new')])
        helper = Path(self.config['sdks']['runtime']['path']) / 'tools/pkg_extract.py'
        helper.write_text('raise RuntimeError("unreviewed helper")')
        with self.assertRaisesRegex(InstallerError, 'extractor'): self.prepare()


class FailureLogFolderTests(unittest.TestCase):
    def test_a_failure_points_at_logs_that_exist(self):
        from mag_installer.gui import PlayerBuildController
        controller = PlayerBuildController(Path('/kit'), readiness=lambda root: {'ready': True})
        with tempfile.TemporaryDirectory() as temp:
            build_logs = Path(temp) / 'MAG-build/logs'; build_logs.mkdir(parents=True)
            controller.base_logs = build_logs
            # The last event named a step log inside scratch that the failure removed.
            controller.events.put({'event': 'stage-activity', 'log': str(Path(temp) / '.pkg-import-x/000.log')})
            controller.events.put({'event': '_failed', 'message': 'Unsupported PKG payload'})
            controller.poll()
            self.assertEqual(controller.logs_folder(), build_logs)
            step = Path(temp) / 'MAG-build/build-work/logs'; step.mkdir(parents=True)
            controller.events.put({'event': 'stage-activity', 'log': str(step / 'import-local-pkg-000.log')})
            controller.poll()
            self.assertEqual(controller.logs_folder(), step)
