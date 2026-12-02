import io
import json
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from unittest.mock import patch

from mag_installer import native_kit, player_build
from mag_installer.__main__ import main
from mag_installer.model import InstallerError
from mag_installer.safety import Cancellation


class PlayerTargetTests(unittest.TestCase):
    def test_text_preparation_prints_updated_decryption_commands(self):
        event = {'event': 'v212-prepared', 'installation': '/prepared',
                 'decrypted_directory': '/prepared-decrypted',
                 'decryption': {'message': 'Decrypt these updated files with your own RPCS3.',
                                'commands': ['rpcs3 --decrypt EBOOT.BIN',
                                             'rpcs3 --decrypt mage_g.self',
                                             'rpcs3 --decrypt libpace_g.sprx']}}
        def prepared(*args, **kwargs):
            kwargs['events'](event)
            return event
        output = io.StringIO()
        with patch('mag_installer.v212_prepare.prepare', side_effect=prepared), redirect_stdout(output):
            self.assertEqual(main(['prepare-v212', '--disc', '/disc', '--output', '/prepared', '--updates', '/updates', '--human']), 0)
        for command in event['decryption']['commands']:
            self.assertIn(command, output.getvalue())
        self.assertIn('/prepared-decrypted', output.getvalue())
        self.assertIn(event['decryption']['message'], output.getvalue())

    def test_prepare_cli_dispatches_with_verified_update_options(self):
        with patch('mag_installer.v212_prepare.prepare', return_value={}) as prepare, redirect_stdout(io.StringIO()):
            self.assertEqual(main(['prepare-v212', '--disc', '/disc', '--output', '/prepared', '--updates', '/updates']), 0)
        self.assertEqual(prepare.call_args.args[1:3], (Path('/disc'), Path('/prepared')))
        self.assertEqual(prepare.call_args.kwargs['local_dir'], Path('/updates'))

    def test_prepare_cli_requires_explicit_local_update_folder(self):
        error = io.StringIO()
        with patch('mag_installer.v212_prepare.prepare') as prepare, redirect_stderr(error):
            with self.assertRaises(SystemExit) as failure:
                main(['prepare-v212', '--disc', '/disc', '--output', '/prepared'])
        self.assertEqual(failure.exception.code, 2)
        self.assertIn('--updates', error.getvalue())
        prepare.assert_not_called()

    def test_explicit_target_passes_prepared_directory_without_changing_v1_cli(self):
        with patch('mag_installer.player_build.update_plan', return_value=None), \
             patch('mag_installer.player_build.install') as build, redirect_stdout(io.StringIO()):
            self.assertEqual(main(['build', '--source', '/prepared', '--output', '/MAG',
                                   '--target', 'retail-v2.12', '--decrypted-dir', '/decrypted']), 0)
        self.assertEqual(build.call_args.kwargs['retail_target'], 'retail-v2.12')
        self.assertEqual(build.call_args.kwargs['decrypted_dir'], Path('/decrypted'))

    def test_generic_package_folder_and_explicit_removal_reach_player_build(self):
        with patch('mag_installer.player_build.update_plan', return_value=None), \
             patch('mag_installer.player_build.install') as build, redirect_stdout(io.StringIO()):
            self.assertEqual(main(['build', '--source', '/prepared', '--output', '/MAG',
                                   '--target', 'retail-v2.12', '--packages', '/packages']), 0)
        self.assertEqual(build.call_args.kwargs['package_folder'], Path('/packages'))
        with patch('mag_installer.player_build.update') as update, redirect_stdout(io.StringIO()):
            self.assertEqual(main(['update', '--output', '/MAG', '--target', 'retail-v2.12', '--no-packages']), 0)
        self.assertEqual(update.call_args.kwargs['package_folder'], '')

    def test_v1_cannot_select_additional_packages(self):
        with patch('mag_installer.player_build.install') as build, redirect_stderr(io.StringIO()):
            self.assertEqual(main(['build', '--source', '/disc', '--output', '/MAG', '--packages', '/packages']), 2)
        build.assert_not_called()

    def test_v212_inputs_use_updated_executables_and_primary_pace(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); install = root / 'installation'; decrypted = root / 'decrypted'
            for name in ['USRDIR/EBOOT.elf', 'USRDIR/bin/mage_g.elf', 'USRDIR/bin/libpace_g.prx']:
                p = decrypted / name; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(b'synthetic decrypted input')
            install.mkdir(); firmware = root / 'libsre.prx'; firmware.write_bytes(b'firmware')
            inputs = player_build.locate_v212_inputs(install, firmware, decrypted)
            self.assertEqual(inputs['installation'], str(install.resolve()))
            self.assertEqual(inputs['pace_prx'], str(decrypted / 'USRDIR/bin/libpace_g.prx'))
            self.assertEqual(inputs['eboot_elf'], str(decrypted / 'USRDIR/EBOOT.elf'))
            (decrypted / 'USRDIR/bin/libpace_g.prx').unlink()
            with self.assertRaisesRegex(InstallerError, 'libpace_g.prx'):
                player_build.locate_v212_inputs(install, firmware, decrypted)

    def test_source_kit_pins_use_only_target_sdk_roles(self):
        pins = {'runtime': {'path': 'sdk/runtime', 'commit': 'a' * 40},
                'lifter-spu': {'path': 'sdk/analysis', 'commit': 'b' * 40},
                'lifter-ppu-v212': {'path': 'sdk/ppu212', 'commit': 'c' * 40},
                'lifter-ppu': {'path': 'sdk/firmware', 'commit': 'd' * 40},
                'runtime-v212': {'path': 'sdk/runtime212', 'commit': 'e' * 40, 'optional': True}}
        with patch('mag_installer.native_recipe.framework_pins', return_value=pins):
            sdks = native_kit.pinned_sdks(Path('/source'), retail_target='retail-v2.12')
        self.assertEqual(set(sdks), {'runtime', 'lifter-spu', 'lifter-ppu', 'lifter-ppu-v212', 'runtime-v212'})
        self.assertEqual(sdks['lifter-ppu-v212']['revision'], 'c' * 40)
        self.assertEqual(sdks['runtime-v212']['revision'], 'e' * 40)

    def test_build_binding_names_target_and_all_decrypted_input_identities(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); install = root / 'install'; install.mkdir()
            (install / 'installation-receipt.json').write_text('{"profile_sha256":"synthetic-profile"}')
            fields = {'retail_target': 'retail-v2.12', 'installation': str(install)}
            for key in ['eboot_elf', 'engine_elf', 'pace_prx', 'firmware']:
                p = root / key; p.write_bytes(key.encode()); fields[key] = str(p)
            result = player_build._binding(fields, {'host': 'macos-arm64', 'kit': {}}, Cancellation())
            self.assertEqual(result['retail_target'], 'retail-v2.12')
            self.assertEqual(set(result['inputs']), {'installation-receipt', 'eboot_elf', 'engine_elf', 'pace_prx', 'firmware'})

    def test_kit_runtime_gap_is_reported_before_native_tools_or_asset_work(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); header = root / 'sdk/runtime/prx/prx_loader.h'; header.parent.mkdir(parents=True)
            header.write_text('// old pinned API\n')
            kit = {'retail_target': 'retail-v2.12', 'sdks': {'runtime-v212': {'path': 'sdk', 'revision': 'a' * 40}}}
            with self.assertRaisesRegex(InstallerError, 'reviewed 2.12 SDK pin'):
                player_build.validate_target_kit(kit, root, 'retail-v2.12')
            header.write_text('#define PRX_LOADED_EXPORT_LIMIT 256\n')
            player_build.validate_target_kit(kit, root, 'retail-v2.12')
            with self.assertRaisesRegex(InstallerError, 'target'):
                player_build.validate_target_kit(kit, root, 'retail-v1.0')
            kit['sdks']['runtime'] = kit['sdks'].pop('runtime-v212')
            with self.assertRaisesRegex(InstallerError, 'runtime-v212'):
                player_build.validate_target_kit(kit, root, 'retail-v2.12')


    def test_player_install_checks_212_receipt_and_decrypted_identities_before_tools(self):
        import hashlib
        from mag_installer import native_v212
        from test_native_v212 import _source_profile

        class ToolStageReached(Exception):
            pass

        def write(path, content):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            return path

        def digest(content):
            return hashlib.sha256(content).hexdigest()

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            installation = root / 'prepared'
            decrypted = root / 'prepared-decrypted'
            output = root / 'MAG'
            runtime = 'sdk'
            kit = {'retail_target': native_v212.TARGET, 'source_tree': 'source',
                   'sdks': {'runtime-v212': {'path': runtime}}}
            originals = {'EBOOT.BIN': b'original launcher', 'bin/mage_g.self': b'original engine',
                         'bin/libpace_g.sprx': b'original PACE'}
            executables = {'EBOOT.elf': b'\x7fELFlauncher', 'bin/mage_g.elf': b'\x7fELFengine',
                           'bin/libpace_g.prx': b'\x7fELFpace'}
            for name, data in originals.items():
                write(installation / native_v212.UPDATE_USRDIR / name, data)
            for name, data in executables.items():
                write(decrypted / 'USRDIR' / name, data)
            firmware = write(root / 'libsre.prx', b'\x7fELFfirmware')
            reviewed = {'executables': {original: (digest(originals[original]), digest(executables[elf]))
                                        for _, original, _, elf in native_v212.IMAGES},
                        'pace': {'self_sha256': digest(originals['bin/libpace_g.sprx']),
                                 'elf_sha256': digest(executables['bin/libpace_g.prx'])},
                        'firmware': [{'sha256': digest(firmware.read_bytes())}]}

            profile = _source_profile(root / 'kit-fixture', originals)
            receipt = native_v212.expected_installation_receipt(profile)
            write(installation / native_v212.INSTALL_RECEIPT, json.dumps(receipt).encode())

            def load_kit(_root, _record, destination, _cache, _token, _events):
                write(destination / runtime / 'runtime/prx/prx_loader.h', b'#define PRX_LOADED_EXPORT_LIMIT 256\n')
                write(destination / 'source' / native_v212.INSTALL_PROFILE, json.dumps(profile).encode())
                return kit

            with patch.dict('os.environ', {'MAG_BUILD_CACHE': '0', 'MAG_VOICE': '0', 'MAG_GAME_CONTROLS': '0'}), \
                    patch.object(player_build, 'readiness', return_value={'ready': True}), \
                    patch.object(player_build, '_manifest', return_value={
                        'retail_target': native_v212.TARGET, 'kit': {}, 'host': 'macos-arm64'}), \
                    patch.object(player_build, '_load_kit', side_effect=load_kit), \
                    patch.object(native_v212, 'reviewed_identities', return_value=reviewed), \
                    patch('mag_installer.native_build._verify_identities',
                          side_effect=AssertionError('The 1.0 verifier must never run for a 2.12 install')), \
                    patch('mag_installer.managed_tools.ensure_apple_sdk', side_effect=ToolStageReached) as sdk:
                with self.assertRaises(ToolStageReached):
                    player_build.install(root, installation, output, root / 'cache', firmware=firmware,
                                         retail_target=native_v212.TARGET, decrypted_dir=decrypted)
                sdk.assert_called_once()
                sdk.reset_mock()
                write(decrypted / 'USRDIR/bin/libpace_g.prx', b'\x7fELFwrong PACE')
                with self.assertRaisesRegex(InstallerError, 'primary updated libpace_g'):
                    player_build.install(root, installation, root / 'other-MAG', root / 'cache', firmware=firmware,
                                         retail_target=native_v212.TARGET, decrypted_dir=decrypted)
                sdk.assert_not_called()


if __name__ == '__main__':
    unittest.main()
