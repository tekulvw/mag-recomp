"""Optional DLC data contracts; invented files only, no native execution."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from mag_installer.model import InstallerError
from mag_installer.safety import Cancellation
from mag_installer import native_dlc


def fixture(root):
    root = root.resolve()
    workspace = root / 'workspace'; (workspace / 'profiles').mkdir(parents=True)
    tree = root / 'interdiction'; tree.mkdir()
    files = []
    for name, data in [('PARAM.SFO', b'invented metadata'),
                       ('USRDIR/run/mag/ps3/levels/fixture.psarc', b'invented map'),
                       ('USRDIR/edat/power_pack_1.edat', b'invented entitlement')]:
        path = tree / name; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(data)
        files.append(dict(path=name, size=len(data), sha256=hashlib.sha256(data).hexdigest()))
    profile = {'schema': 1, 'target': 'retail-v2.12', 'title_id': 'BCUS98110',
               'packs': {'interdiction': {'content_id': 'UP9000-BCUS98110_00-MAGPOWERPACK0001', 'files': files}}}
    profile_path = workspace / 'profiles/retail-v2.12-dlc.json'
    profile_path.write_text(json.dumps(profile))
    config = {'retail_target': 'retail-v2.12', 'dlc': {'interdiction': str(tree)}}
    return workspace, tree, config, profile_path


class OptionalDlcTests(unittest.TestCase):
    def test_both_mission_packs_are_selected_and_staged_together(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace, _, config, profile_path = fixture(Path(tmp))
            profile = json.loads(profile_path.read_text())
            second = json.loads(json.dumps(profile['packs']['interdiction']))
            second['content_id'] = 'UP9000-BCUS98110_00-MAGPOWERPACK0002'
            tree = Path(tmp).resolve() / 'escalation'
            for row in second['files']:
                row['path'] = row['path'].replace('fixture.psarc', 'escalation.psarc').replace('power_pack_1', 'power_pack_2')
                content = b'invented metadata' if row['path'] == 'PARAM.SFO' else (
                    b'invented map' if row['path'].endswith('.psarc') else b'invented entitlement')
                destination = tree / row['path']; destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(content)
            profile['packs']['escalation'] = second; profile_path.write_text(json.dumps(profile))
            config['dlc']['escalation'] = str(tree)
            files, metadata = native_dlc.load(config, workspace, {}, Cancellation())
            self.assertEqual(set(metadata), {'interdiction', 'escalation'})
            self.assertEqual(native_dlc.stage(files, Path(tmp) / 'game', Cancellation()), 4)

    def test_default_does_not_read_or_stage_optional_data(self):
        self.assertEqual(native_dlc.load({}, Path('/absent'), {}, Cancellation()), ({}, {}))

    def test_verified_pack_stages_only_original_usrdir_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace, tree, config, _ = fixture(Path(tmp))
            files, metadata = native_dlc.load(config, workspace, {}, Cancellation())
            self.assertEqual(set(files), {'dev_hdd0/game/BCUS98110/USRDIR/run/mag/ps3/levels/fixture.psarc',
                                         'dev_hdd0/game/BCUS98110/USRDIR/edat/power_pack_1.edat'})
            self.assertEqual(metadata['interdiction']['file_count'], 2)
            self.assertNotIn(str(tree), json.dumps(metadata))
            output = Path(tmp).resolve() / 'game'
            native_dlc.stage(files, output, Cancellation())
            self.assertEqual((output / 'dev_hdd0/game/BCUS98110/USRDIR/run/mag/ps3/levels/fixture.psarc').read_bytes(), b'invented map')
            self.assertFalse((output / 'dev_hdd0/game/BCUS98110/PARAM.SFO').exists())

    def test_missing_changed_and_unexpected_files_are_rejected(self):
        for change in ('missing', 'changed', 'account'):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as tmp:
                workspace, tree, config, _ = fixture(Path(tmp))
                path = tree / 'PARAM.SFO'
                if change == 'missing': path.unlink()
                elif change == 'changed': path.write_bytes(b'changed')
                else: (tree / 'account.json').write_text('private')
                with self.assertRaises(InstallerError): native_dlc.load(config, workspace, {}, Cancellation())

    def test_v1_unknown_selection_and_base_collisions_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace, _, config, _ = fixture(Path(tmp))
            for broken in ({**config, 'retail_target': 'retail-v1.0'}, {**config, 'dlc': {'unknown': 'ignored'}},
                           {**config, 'dlc': []}):
                with self.subTest(broken=broken), self.assertRaises(InstallerError):
                    native_dlc.load(broken, workspace, {}, Cancellation())
            with self.assertRaises(InstallerError):
                native_dlc.load(config, workspace, {'dev_hdd0/game/BCUS98110/USRDIR/run/mag/ps3/levels/fixture.psarc': {}}, Cancellation())

    def test_symlink_and_profile_path_escape_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace, tree, config, profile = fixture(Path(tmp))
            data = json.loads(profile.read_text()); data['packs']['interdiction']['files'][0]['path'] = '../outside'
            profile.write_text(json.dumps(data))
            with self.assertRaises(InstallerError): native_dlc.load(config, workspace, {}, Cancellation())
        if hasattr(Path, 'symlink_to'):
            with tempfile.TemporaryDirectory() as tmp:
                workspace, tree, config, _ = fixture(Path(tmp))
                path = tree / 'PARAM.SFO'; path.rename(tree.parent / 'outside')
                try: path.symlink_to(tree.parent / 'outside')
                except OSError: self.skipTest('Symlink privilege unavailable')
                with self.assertRaises(InstallerError): native_dlc.load(config, workspace, {}, Cancellation())

    def test_changed_source_at_copy_and_existing_destination_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace, tree, config, _ = fixture(Path(tmp))
            files, _ = native_dlc.load(config, workspace, {}, Cancellation())
            output = Path(tmp).resolve() / 'game'
            native_dlc.stage(files, output, Cancellation())
            with self.assertRaises(InstallerError): native_dlc.stage(files, output, Cancellation())
            (tree / 'USRDIR/run/mag/ps3/levels/fixture.psarc').write_bytes(b'changed after verification')
            with self.assertRaises(InstallerError): native_dlc.stage(files, Path(tmp).resolve() / 'other', Cancellation())
