import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from mag_installer import update as updating
from mag_installer import player_build
from mag_installer.pipeline import _write_json
from mag_installer.model import InstallerError
from mag_installer.safety import Cancellation
from test_update import make_app, HOSTS, Killed


REBUILD_INPUTS = (
    ('installation_receipt_sha256', 'installation receipt', 'installation-receipt.json'),
    ('pace_prx_sha256', 'primary PACE module', 'dev_hdd0/game/BCUS98110/USRDIR/bin/libpace_g.prx'),
)


def make_pair(root, host, version, target):
    usrdir = root / 'game' / ('dev_hdd0/game/BCUS98110/USRDIR' if target == 'retail-v2.12' else 'PS3_GAME/USRDIR')
    for name in ['EBOOT.elf', 'bin/mage_g.elf', 'EBOOT.BIN', 'bin/mage_g.self']:
        p = usrdir / name; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes((target + name).encode())
    if target == 'retail-v2.12': (root / 'game/disc/PS3_GAME').mkdir(parents=True)
    app = make_app(root / updating.app_name(host), host, version)
    if target == 'retail-v2.12':
        runtime = json.loads(updating.runtime_path(app, host).read_text())
        runtime.update(retail_target=target, content_profile=target, content_profile_sha256='a' * 64, experimental=True,
                       launcher_self_sha256=hashlib.sha256((usrdir / 'EBOOT.BIN').read_bytes()).hexdigest(),
                       engine_self_sha256=hashlib.sha256((usrdir / 'bin/mage_g.self').read_bytes()).hexdigest())
        for field, _, relative in REBUILD_INPUTS:
            item = root / 'game' / relative
            item.write_bytes(relative.encode())
            runtime[field] = hashlib.sha256(item.read_bytes()).hexdigest()
        updating.runtime_path(app, host).write_text(json.dumps(runtime))
        for role, name in [('launcher', 'EBOOT.elf'), ('engine', 'bin/mage_g.elf')]:
            path = updating.receipts_folder(app, host) / (role + '.json')
            receipt = json.loads(path.read_text()); receipt.update(target=target, content_profile_sha256='a' * 64,
                elf_sha256=hashlib.sha256((usrdir / name).read_bytes()).hexdigest())
            path.write_text(json.dumps(receipt))
    return app


class TargetMigrationTests(unittest.TestCase):
    def test_self_check_uses_hdd_images_and_rejects_foreign_target_or_data(self):
        for host, _ in HOSTS:
            with self.subTest(host=host), tempfile.TemporaryDirectory() as temp:
                output = Path(temp); app = make_pair(output, host, 'next', 'retail-v2.12')
                updating.verify_app(app, host, output)
                engine = output / 'game/dev_hdd0/game/BCUS98110/USRDIR/bin/mage_g.elf'
                engine.write_bytes(b'wrong target engine')
                with self.assertRaisesRegex(InstallerError, 'not the ones'):
                    updating.verify_app(app, host, output)
                runtime = json.loads(updating.runtime_path(app, host).read_text()); runtime['retail_target'] = 'unknown'
                updating.runtime_path(app, host).write_text(json.dumps(runtime))
                with self.assertRaisesRegex(InstallerError, 'target'):
                    updating.verify_app(app, host, output)

    def test_update_keeps_or_explicitly_changes_additional_package_selection(self):
        from contextlib import ExitStack
        for request, expected in ((None, '/remembered/packages'), ('', ''), ('/new/packages', '/new/packages')):
            with self.subTest(request=request), tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
                root = Path(temp); output = root / 'MAG'; output.mkdir()
                app = make_pair(output, 'macos-arm64', 'old', 'retail-v2.12')
                stack.enter_context(patch.object(player_build, '_manifest', return_value={
                    'host': 'macos-arm64', 'retail_target': 'retail-v2.12'}))
                stack.enter_context(patch.object(player_build, 'host_key', return_value='macos-arm64'))
                stack.enter_context(patch.object(player_build, 'readiness', return_value={'ready': True}))
                stack.enter_context(patch.object(player_build, 'locate_v212_inputs', return_value={}))
                stack.enter_context(patch.object(updating, 'running_reason', return_value=None))
                stack.enter_context(patch.object(player_build, 'update_plan', return_value={
                    'options': {}, 'remembered': {'package_folder': '/remembered/packages'},
                    'from_version': 'old', 'to_version': 'new'}))
                install = stack.enter_context(patch.object(player_build, 'install', return_value=output))
                player_build.update(root, output, root / 'cache', source=root / 'original-base',
                                    firmware=root / 'firmware', retail_target='retail-v2.12', package_folder=request)
                self.assertEqual(install.call_args.kwargs['package_folder'], expected)

    def test_rebuild_inputs_are_required_and_rejected_updates_restore_the_old_pair(self):
        for host, _ in HOSTS:
            for _, typename, relative in REBUILD_INPUTS:
                with self.subTest(host=host, entry=relative), tempfile.TemporaryDirectory() as temp:
                    root = Path(temp); output = root / 'MAG'; output.mkdir(); build = root / 'MAG-build'; build.mkdir()
                    old_app = make_pair(output, host, 'old', 'retail-v1.0')
                    stage = build / 'package'; stage.mkdir(); staged_app = make_pair(stage, host, 'next', 'retail-v2.12')
                    item = stage / 'game' / relative
                    original = item.read_bytes()
                    item.unlink()
                    with self.assertRaisesRegex(InstallerError, typename):
                        updating.verify_app(staged_app, host, stage)
                    item.write_bytes(b'changed rebuild input')
                    status = {'schema_version': 2, 'layout': 2, 'state': 'building',
                              'output': str(output), 'build': str(build)}
                    write = lambda record: _write_json(build / 'build.json', record)
                    updating.start_swap(output, build, status, host, 'update')
                    with self.assertRaisesRegex(InstallerError, typename):
                        updating.run_swap(output, build, status, host, write)
                    self.assertEqual(status['swap']['phase'], 'rolled-back')
                    self.assertEqual(updating.app_version(old_app, host), 'old')
                    updating.verify_app(old_app, host, output)
                    self.assertEqual(item.read_bytes(), b'changed rebuild input')
                    item.write_bytes(original)
                    updating.verify_app(staged_app, host, stage)

    def test_interrupted_data_migration_recovers_and_keeps_matched_previous_pair(self):
        for host, _ in HOSTS:
            with self.subTest(host=host), tempfile.TemporaryDirectory() as temp:
                root = Path(temp); output = root / 'MAG'; output.mkdir(); build = root / 'MAG-build'; build.mkdir()
                make_pair(output, host, 'old', 'retail-v1.0')
                home = output / 'home'; home.mkdir(); (home / 'save').write_bytes(b'keep save')
                (output / 'logs').mkdir(); (output / 'logs/old.log').write_bytes(b'keep log')
                stage = build / 'package'; stage.mkdir(); make_pair(stage, host, 'next', 'retail-v2.12')
                status = {'schema_version': 2, 'layout': 2, 'state': 'building', 'output': str(output), 'build': str(build)}
                write = lambda record: _write_json(build / 'build.json', record)
                updating.start_swap(output, build, status, host, 'update')
                def interrupt(step):
                    if step == 'verify': raise Killed()
                with patch.object(updating, '_step', side_effect=interrupt):
                    with self.assertRaises(Killed): updating.run_swap(output, build, status, host, write)
                self.assertEqual(updating.app_version(output / updating.app_name(host), host), 'old')
                self.assertTrue((output / 'game/PS3_GAME/USRDIR/EBOOT.elf').is_file())
                updating.start_swap(output, build, status, host, 'update')
                updating.run_swap(output, build, status, host, write)
                self.assertEqual(updating.app_version(output / updating.app_name(host), host), 'next')
                self.assertTrue((output / 'game/dev_hdd0/game/BCUS98110/USRDIR/EBOOT.elf').is_file())
                self.assertTrue((build / 'previous/game/PS3_GAME/USRDIR/EBOOT.elf').is_file())
                self.assertEqual((home / 'save').read_bytes(), b'keep save')
                self.assertEqual((output / 'logs/old.log').read_bytes(), b'keep log')
                # Verify the previous app against its kept data, then restore both.
                updating.verify_app(build / 'previous' / updating.app_name(host), host, build / 'previous')
                player_build._restore_previous(output, build, host, root / 'cache', write, Cancellation(), lambda event: None)
                self.assertEqual(updating.app_version(output / updating.app_name(host), host), 'old')
                self.assertTrue((output / 'game/PS3_GAME/USRDIR/EBOOT.elf').is_file())
                self.assertEqual((home / 'save').read_bytes(), b'keep save')


if __name__ == '__main__': unittest.main()
