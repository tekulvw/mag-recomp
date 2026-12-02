import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import struct
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from mag_installer import v212_prepare
from mag_installer.model import InstallerError
from mag_installer.safety import Cancellation, Cancelled

REPO = Path(__file__).resolve().parents[2]


def identity(path, data):
    return {'path': path, 'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()}


def psarc(requires, provides):
    names = b'/patch.xml\n'
    xml = f'<patch><requires>{requires}</requires><provides>{provides}</provides></patch>'.encode()
    toc = 32 + 60 + 4
    def entry(first, data, offset):
        return b'\0' * 16 + struct.pack('>I', first) + len(data).to_bytes(5, 'big') + offset.to_bytes(5, 'big')
    return (struct.pack('>4sI4sIIIII', b'PSAR', 0x10003, b'zlib', toc, 30, 2, 65536, 0)
            + entry(0, names, toc) + entry(1, xml, toc + len(names))
            + struct.pack('>HH', len(names), len(xml)) + names + xml)


class PreparationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.source = self.base / 'source'; (self.source / 'tools').mkdir(parents=True)
        (self.source / 'profiles').mkdir()
        shutil.copyfile(REPO / 'tools/prepare_v212_install.py', self.source / 'tools/prepare_v212_install.py')
        self.resources = self.source / 'installer'; (self.resources / 'profiles').mkdir(parents=True)
        self.disc = self.base / 'disc'; self.disc.mkdir()
        self.updates = self.base / 'updates'; self.updates.mkdir()
        disc_rows = []
        for name, data in [('PS3_DISC.SFB', b'disc metadata'), ('PS3_GAME/USRDIR/settings.sdat', b'original settings')]:
            path = self.disc / name; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(data)
            disc_rows.append(identity(name, data))
        self.pkg = b'synthetic pkg'; pkg_name = 'update.pkg'; (self.updates / pkg_name).write_bytes(self.pkg)
        update = identity('USRDIR/EBOOT.BIN', b'new launcher')
        updates = [update, identity('USRDIR/bin/mage_g.self', b'new engine'),
                   identity('USRDIR/bin/libpace_g.sprx', b'new pace')]
        extractor = self.source / 'extract.py'
        extractor.write_text("from pathlib import Path\nimport sys\nr=Path(sys.argv[2])\nfor n,b in [('USRDIR/EBOOT.BIN',b'new launcher'),('USRDIR/bin/mage_g.self',b'new engine'),('USRDIR/bin/libpace_g.sprx',b'new pace')]:\n p=r/n\n p.parent.mkdir(parents=True,exist_ok=True)\n p.write_bytes(b)\n")
        patches = []
        for i in range(4):
            name = f'patch{i}.psarc'; data = psarc(i, i + 1); (self.updates / name).write_bytes(data)
            patches.append({'name': name, 'size': len(data), 'sha256': hashlib.sha256(data).hexdigest(),
                            'requires': i, 'provides': i + 1, 'member_count': 1})
        pkg_row = {'name': pkg_name, 'size': len(self.pkg), 'sha256': hashlib.sha256(self.pkg).hexdigest()}
        self.profile = {'schema': 1, 'title_id': 'BCUS98110', 'app_version': '02.12', 'content_level': 4,
                        'disc_files': disc_rows, 'update_files': updates, 'patches': patches,
                        'update_pkg': pkg_row, 'settings_source': disc_rows[1]['path'],
                        'pkg_extractor_sha256': hashlib.sha256(extractor.read_bytes()).hexdigest()}
        (self.source / 'profiles/retail-v2.12-inputs.json').write_text(json.dumps(self.profile))
        catalog = {'schema': 1, 'target': 'retail-v2.12',
                   'update_pkg': pkg_row, 'patches': patches}
        (self.resources / 'profiles/retail-v2.12-updates.json').write_text(json.dumps(catalog))
        # Network/catalog policy is tested by test_game_updates. Inject only
        # trusted synthetic metadata here; acquisition and assembly stay real.
        loader = patch('mag_installer.game_updates._load_catalog', return_value=catalog)
        loader.start(); self.addCleanup(loader.stop)
        # The toy extractor only uses the standard library. Real extraction's
        # dependency provisioning is exercised separately below.
        crypto = patch('mag_installer.v212_prepare.importlib.util.find_spec', return_value=object())
        crypto.start(); self.addCleanup(crypto.stop)
        self.extractor = extractor

    def prepare(self, **kwargs):
        return v212_prepare.prepare(self.resources, self.disc, self.base / 'installation', self.base / 'cache',
                                    local_dir=self.updates, pkg_extractor=self.extractor, **kwargs)

    def test_local_inputs_assemble_verified_disc_and_hdd_without_mutating_source(self):
        result = self.prepare()
        install = self.base / 'installation'
        self.assertEqual((install / 'disc/PS3_DISC.SFB').read_bytes(), b'disc metadata')
        self.assertEqual((install / 'dev_hdd0/game/BCUS98110/USRDIR/EBOOT.BIN').read_bytes(), b'new launcher')
        self.assertEqual((self.disc / 'PS3_GAME/USRDIR/settings.sdat').read_bytes(), b'original settings')
        self.assertEqual(result['state'], 'decryption-required')
        self.assertFalse(result['native_accepted'])
        self.assertIn('libpace_g.sprx', json.dumps(result['decryption']))

    def test_missing_local_folder_fails_before_source_or_tool_acquisition(self):
        with patch.object(v212_prepare, 'source_context', side_effect=AssertionError('unexpected source acquisition')):
            with self.assertRaisesRegex(InstallerError, 'local update folder'):
                v212_prepare.prepare(self.resources, self.disc, self.base / 'installation',
                                     self.base / 'cache')
        self.assertFalse((self.base / 'cache').exists())
        self.assertFalse((self.base / 'installation').exists())

    def test_verified_layout_reused_but_tampered_layout_refused(self):
        self.prepare()
        self.assertTrue(self.prepare()['reused'])
        (self.base / 'installation/disc/PS3_DISC.SFB').write_bytes(b'changed')
        with self.assertRaisesRegex(InstallerError, 'identity|mismatch'):
            self.prepare()

    def test_missing_disc_metadata_fails_before_download_or_output(self):
        (self.disc / 'PS3_DISC.SFB').unlink()
        with self.assertRaisesRegex(InstallerError, 'PS3_DISC.SFB'):
            self.prepare()
        self.assertFalse((self.base / 'installation').exists())
        self.assertFalse((self.base / 'cache').exists())

    def test_cache_cannot_write_into_original_inputs_or_prepared_layout(self):
        for cache in (self.disc / 'cache', self.updates / 'cache', self.base / 'installation/cache'):
            with self.subTest(cache=cache), self.assertRaisesRegex(InstallerError, 'overlap|separate'):
                v212_prepare.prepare(self.resources, self.disc, self.base / 'installation', cache,
                                     local_dir=self.updates, pkg_extractor=self.extractor)
            self.assertFalse(cache.exists())

    def test_cancellation_never_publishes_installation(self):
        token = Cancellation(); token.cancel()
        with self.assertRaises(Cancelled):
            self.prepare(token=token)
        self.assertFalse((self.base / 'installation').exists())

    def test_updated_decryption_paths_and_existing_inputs_checked(self):
        result = self.prepare()
        guide = v212_prepare.decryption_guide(self.base / 'installation', rpcs3=['rpcs3'], host='linux-x86_64')
        self.assertEqual(len(guide['files']), 3)
        self.assertTrue(all(Path(p).is_relative_to(self.base / 'installation-decrypted/USRDIR')
                            for p in guide['files']))
        self.assertTrue(all('--decrypt' in command for command in guide['commands']))
        self.assertEqual(result['state'], 'decryption-required')

    def test_windows_decryption_commands_use_command_prompt_quoting(self):
        from mag_installer.input_guide import decrypt_commands
        rpcs3 = [r'C:\Program Files\RPCS3\rpcs3.exe']
        guide = v212_prepare.decryption_guide(self.base / 'installation with spaces', rpcs3, 'windows-x86_64')
        self.assertEqual(guide['commands'], decrypt_commands(rpcs3, guide['files'], 'windows'))

    def test_frozen_preparation_uses_managed_python_and_installs_crypto_only(self):
        for host, site in [('macos-arm64', 'python/lib/python3.12/site-packages'),
                           ('linux-x86_64', 'python/lib/python3.12/site-packages'),
                           ('windows-x86_64', 'python/Lib/site-packages')]:
            with self.subTest(host=host):
                python_root = self.base / host / 'python'; python_root.mkdir(parents=True)
                wheel = self.base / host / 'crypto'; (wheel / 'Crypto').mkdir(parents=True)
                (wheel / 'Crypto/__init__.py').write_text('# synthetic crypto wheel')
                with patch('mag_installer.v212_prepare.sys.frozen', True, create=True), \
                     patch('mag_installer.model.host_key', return_value=host), \
                     patch('mag_installer.managed_tools.materialize', side_effect=[python_root, wheel]):
                    workspace = self.base / host / 'private'; workspace.mkdir()
                    executable = v212_prepare.extraction_python(self.base / 'cache', Cancellation(), lambda event: None, workspace)
                self.assertNotEqual(executable, Path(v212_prepare.sys.executable))
                self.assertEqual((workspace / 'python' / site / 'Crypto/__init__.py').read_text(), '# synthetic crypto wheel')
                self.assertFalse((python_root / site / 'Crypto').exists())

    def test_cancelled_crypto_install_does_not_poison_shared_python_on_retry(self):
        python_root = self.base / 'shared-python'; python_root.mkdir()
        (python_root / 'MANAGED-INVENTORY.json').write_text('original inventory')
        wheel = self.base / 'crypto'; wheel.mkdir()
        def interrupted(private, *args):
            (private / 'partial-wheel').write_text('partial')
            raise Cancelled('cancelled')
        workspace = self.base / 'private'; workspace.mkdir()
        with patch('mag_installer.v212_prepare.sys.frozen', True, create=True), \
             patch('mag_installer.model.host_key', return_value='macos-arm64'), \
             patch('mag_installer.managed_tools.materialize', side_effect=[python_root, wheel]), \
             patch('mag_installer.managed_tools._install_wheels', side_effect=interrupted):
            with self.assertRaises(Cancelled):
                v212_prepare.extraction_python(self.base / 'cache', Cancellation(), lambda event: None, workspace)
        self.assertEqual(sorted(p.name for p in python_root.iterdir()), ['MANAGED-INVENTORY.json'])
        self.assertEqual((python_root / 'MANAGED-INVENTORY.json').read_text(), 'original inventory')

    def test_source_python_without_crypto_uses_the_pinned_private_environment(self):
        python_root = self.base / 'managed-python'; python_root.mkdir()
        wheel = self.base / 'crypto-wheel'; (wheel / 'Crypto').mkdir(parents=True)
        (wheel / 'Crypto/__init__.py').write_text('# pinned wheel fixture')
        workspace = self.base / 'private-python'; workspace.mkdir()
        with patch('mag_installer.v212_prepare.sys.frozen', False, create=True), \
             patch('mag_installer.v212_prepare.importlib.util.find_spec', return_value=None), \
             patch('mag_installer.model.host_key', return_value='macos-arm64'), \
             patch('mag_installer.managed_tools.materialize', side_effect=[python_root, wheel]):
            executable = v212_prepare.extraction_python(self.base / 'cache', Cancellation(), lambda event: None, workspace)
        self.assertTrue(executable.is_relative_to(workspace))
        self.assertFalse((python_root / 'python/lib/python3.12/site-packages/Crypto').exists())

    def test_first_tool_download_does_not_consume_extraction_deadline(self):
        clock = [0]
        def provision(*args):
            clock[0] += 250  # A slow first managed-Python download.
            return Path(v212_prepare.sys.executable)
        with patch.object(v212_prepare, 'time', SimpleNamespace(monotonic=lambda: clock[0])), \
             patch.object(v212_prepare, 'extraction_python', side_effect=provision):
            result = self.prepare()
        self.assertEqual(result['state'], 'decryption-required')


if __name__ == '__main__':
    unittest.main()
