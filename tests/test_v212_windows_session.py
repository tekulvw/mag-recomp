"""2.12 session preparation from invented package/build inputs; launches nothing."""
import copy
import importlib
import importlib.util
import json
import shutil
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT / 'installer', ROOT / 'installer/tests'):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))
from mag_installer import native_package_windows as windows
from test_native_package_v212 import fixture


class WindowsSessionPreparationTests(unittest.TestCase):
    def tool(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.v212_windows_session'),
                             '2.12 Windows source-only session preparation is missing')
        return importlib.import_module('tools.v212_windows_session')

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.workspace, self.installation, _, _ = fixture(self.root, windows=True)
        self.config = {'retail_target': 'retail-v2.12', 'installation': str(self.installation),
                       'msvc': {'clang_cl': 'synthetic compiler'}}
        for name in windows.SUPERVISOR_SOURCES:
            (self.workspace / 'src' / name).write_bytes((ROOT / 'src' / name).read_bytes())
        parent = self.root / 'candidate'; parent.mkdir()
        with patch.object(windows, '_compile', side_effect=lambda cc, env, folder, output, token:
                          output.write_bytes(b'synthetic supervisor, never executed')):
            self.package = windows.package(self.config, self.workspace, parent / 'MAG', environment={})

    def prepare(self, **changes):
        tool = self.tool()
        source_root = changes.pop('source_root', self.workspace)
        args = dict(config=self.config, workspace=self.workspace, package=self.package,
                    supervisor_sha256=tool.sha256(self.package / 'MAG.exe'),
                    server='test.example.invalid', tcp_port=10073, player_name='fixture212', seconds=600)
        args.update(changes)
        with patch.object(tool, 'ROOT', source_root):
            return tool.prepare(**args)

    def test_normal_package_preparation_does_not_claim_runtime_or_launch(self):
        with patch('subprocess.Popen', side_effect=AssertionError('Preparation created a process')):
            plan = self.prepare()
        self.assertEqual(plan['target'], 'retail-v2.12')
        self.assertEqual(plan['server'], {'host': 'test.example.invalid', 'tcp_port': 10073,
                                          'player_name': 'fixture212', 'ticket_mode': 'off'})
        self.assertEqual(plan['command'], [str(self.package / 'MAG.exe'), '--mute', '--no-prompt'])
        self.assertEqual(plan['seconds'], 600)
        self.assertFalse(plan['runtime_qualified'])
        self.assertEqual(plan['verified_capabilities'], [])
        self.assertFalse(plan['server_ready'])
        self.assertEqual(plan['package']['engine']['sha256'], self.tool().sha256(self.package / 'bin/MagEngine.exe'))
        self.assertFalse((self.package.parent / 'home').exists())

    def test_selected_dlc_is_packaged_and_verified_separately_from_base_update(self):
        from test_native_dlc import fixture as dlc_fixture
        _, tree, selected, profile = dlc_fixture(self.root / 'addon')
        shutil.copyfile(profile, self.workspace / 'profiles/retail-v2.12-dlc.json')
        self.config['dlc'] = selected['dlc']
        parent = self.root / 'with-dlc'; parent.mkdir()
        with patch.object(windows, '_compile', side_effect=lambda cc, env, folder, output, token:
                          output.write_bytes(b'synthetic supervisor, never executed')):
            self.package = windows.package(self.config, self.workspace, parent / 'MAG', environment={})
        plan = self.prepare()
        data = self.package.parent / 'game/dev_hdd0/game/BCUS98110/USRDIR/run/mag/ps3/levels/fixture.psarc'
        self.assertEqual(data.read_bytes(), b'invented map')
        runtime_path = self.package / 'resources/runtime.json'
        runtime = json.loads(runtime_path.read_text())
        self.assertEqual(runtime['optional_dlc']['interdiction']['file_count'], 2)
        self.assertNotIn(str(tree), json.dumps(runtime))
        self.assertGreater(plan['data']['file_count'], 2)
        source_root = self.root / 'selected-source'; (source_root / 'profiles').mkdir(parents=True)
        shutil.copyfile(self.workspace / 'profiles/framework.json', source_root / 'profiles/framework.json')
        (source_root / 'profiles/retail-v2.12-dlc.json').write_text('{}')
        with self.assertRaisesRegex(ValueError, 'DLC profile'):
            self.prepare(source_root=source_root)
        data.write_bytes(b'changed packaged DLC')
        with self.assertRaisesRegex(ValueError, 'data identity'):
            self.prepare()
        data.write_bytes(b'invented map')
        runtime.pop('optional_dlc'); runtime_path.write_text(json.dumps(runtime))
        with self.assertRaisesRegex(ValueError, 'DLC selection'):
            self.prepare()

    def test_changed_packaged_binary_is_rejected(self):
        (self.package / 'bin/MagEngine.exe').write_bytes(b'other image')
        with self.assertRaisesRegex(ValueError, 'engine.*identity'):
            self.prepare()

    def test_requires_explicit_matching_supervisor_build_digest(self):
        with self.assertRaisesRegex(ValueError, 'supervisor.*identity'):
            self.prepare(supervisor_sha256='0' * 64)
        with self.assertRaises(ValueError):
            self.prepare(supervisor_sha256='')

    def test_mixed_target_and_unreviewed_runtime_are_rejected(self):
        bad = copy.deepcopy(self.config); bad['retail_target'] = 'retail-v1.0'
        with self.assertRaisesRegex(ValueError, '2.12'):
            self.prepare(config=bad)
        receipt = self.package / 'resources/package-receipts/launcher.json'
        row = json.loads(receipt.read_text()); row['sdk_revision'] = 'f' * 40
        receipt.write_text(json.dumps(row))
        with self.assertRaisesRegex(ValueError, 'launcher.*receipt'):
            self.prepare()

    def test_workspace_framework_must_match_selected_public_source(self):
        tool = self.tool()
        authority = self.root / 'authority'; (authority / 'profiles').mkdir(parents=True)
        (authority / 'profiles/framework.json').write_text('{}')
        with patch.object(tool, 'ROOT', authority), self.assertRaisesRegex(ValueError, 'framework'):
            tool.prepare(self.config, self.workspace, self.package, tool.sha256(self.package / 'MAG.exe'),
                         server='test.example.invalid', tcp_port=10073, player_name='fixture212', seconds=600)

    def test_no_implicit_endpoint_identity_or_unbounded_duration(self):
        for changes in ({'server': 'http://test.example.invalid'}, {'server': ''},
                        {'player_name': 'other person'}, {'tcp_port': 0}, {'seconds': 0},
                        {'seconds': 36000}, {'seconds': float('nan')}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.prepare(**changes)

    def test_changed_runtime_metadata_or_receipt_cannot_redefine_package_layout(self):
        path = self.package / 'resources/runtime.json'
        row = json.loads(path.read_text()); row['game'] = '../../unrelated'
        path.write_text(json.dumps(row))
        with self.assertRaisesRegex(ValueError, 'layout'):
            self.prepare()

    def test_packaged_data_and_decrypted_image_must_match_verified_inputs(self):
        path = self.package.parent / 'game/dev_hdd0/game/BCUS98110/USRDIR/bin/mage_g.elf'
        path.write_bytes(b'other decrypted image')
        with self.assertRaisesRegex(ValueError, 'data identity'):
            self.prepare()


if __name__ == '__main__':
    unittest.main()
