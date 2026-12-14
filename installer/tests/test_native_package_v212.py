"""Synthetic 2.12 workspace and package contracts shared by the desktop platforms."""
import hashlib
import importlib.util
import json
import os
import platform
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from mag_installer.model import InstallerError
from mag_installer.safety import Cancellation
from mag_installer import native_package, native_package_linux, native_package_windows
import v212_recipe_fixture


TARGET = 'retail-v2.12'
HDD = Path('dev_hdd0/game/BCUS98110/USRDIR')
SPU_GENERATOR = 'e01945ed11bb63989066e0be9e711b4d33621013'
LINK_RUNTIME = '87525643fd37721d9ce0825b8c5a972547ddb4fb'
LIFTER = SPU_GENERATOR
REPOSITORY = Path(__file__).resolve().parents[2]
ASSEMBLER_SPEC = importlib.util.spec_from_file_location(
    'prepare_v212_install_fixture', REPOSITORY / 'tools/prepare_v212_install.py')
ASSEMBLER = importlib.util.module_from_spec(ASSEMBLER_SPEC)
ASSEMBLER_SPEC.loader.exec_module(ASSEMBLER)


def digest(content):
    return hashlib.sha256(content).hexdigest()


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode())
    return path


def fixture(root, windows=False):
    workspace = root / 'workspace'
    installation = workspace / 'local/retail-v2.12-install'
    disc = write(installation / 'disc/PS3_GAME/PARAM.SFO', b'synthetic disc')
    write(installation / HDD / 'game.psarc.sdat', disc.read_bytes())
    patch_file = write(installation / HDD / 'patches/fixture.psarc', b'synthetic patch')
    framework = write(workspace / 'profiles/framework.json', {
        'ps3recomp': {
            'runtime': {'commit': SPU_GENERATOR},
            'runtime-v212': {'commit': LINK_RUNTIME, 'path': 'local/ps3recomp-runtime-v212', 'optional': True},
            'lifter-ppu-v212': {'commit': LIFTER},
        },
        'strict_runtime_revisions': [SPU_GENERATOR], 'strict_hle_runtime_revisions': [SPU_GENERATOR],
    })
    write(workspace / 'profiles/retail-v2.12-launcher.json',
          {'target': TARGET, 'handoff': {'key_source': {'address': 0x445500, 'sha256': '1' * 64}}})
    pace = write(workspace / 'local/retail-v2.12' / HDD / 'bin/libpace_g.prx', b'synthetic primary PACE')
    pace_source = write(installation / HDD / 'bin/libpace_g.sprx', b'synthetic encrypted primary PACE')
    pace_profile = write(workspace / 'profiles/retail-v2.12-pace.json', {
        'target': TARGET, 'lifter_role': 'lifter-ppu-v212',
        'variants': {'libpace_g': {'guest_path': '/' + (HDD / 'bin/libpace_g.sprx').as_posix(),
                                   'runtime_path_proven': True, 'elf_sha256': digest(pace.read_bytes()),
                                   'self_sha256': digest(pace_source.read_bytes())}},
    })
    images = {}
    receipts = {}
    for role, image, elf, self_file in (
        ('build', 'EBOOT', 'EBOOT.elf', 'EBOOT.BIN'),
        ('build-engine', 'mage_g', 'bin/mage_g.elf', 'bin/mage_g.self'),
    ):
        source = write(installation / HDD / self_file, ('SELF ' + image).encode())
        runtime = workspace / 'local/retail-v2.12' / HDD
        write(runtime / self_file, source.read_bytes())
        lifted = write(runtime / elf, ('ELF ' + image).encode())
        images[image] = {'elf': str(lifted), 'elf_sha256': digest(lifted.read_bytes()),
                         'source_sha256': digest(source.read_bytes())}
        binary = write(workspace / role / ('MagRecomp.exe' if windows else 'MagRecomp'),
                       ('binary ' + image).encode())
        receipts[binary.with_suffix('.receipt.json')] = {
            'target': TARGET, 'experimental': True, 'not_runtime_verified': True,
            'image_name': image, 'elf_sha256': images[image]['elf_sha256'],
            'binary_sha256': digest(binary.read_bytes()), 'sdk_revision': LINK_RUNTIME, 'sdk_role': 'runtime-v212',
            'framework': {'sha256': digest(framework.read_bytes())},
            'lift_provenance': {'target': TARGET, 'sdk_revision': LIFTER,
                                'lifter_role': 'lifter-ppu-v212', 'elf_sha256': images[image]['elf_sha256']},
            'pace_provenance': {'target': TARGET, 'sdk_revision': LIFTER, 'variant': 'libpace_g',
                                'lifter_role': 'lifter-ppu-v212', 'framework_sha256': digest(framework.read_bytes()),
                                'profile_sha256': digest(pace_profile.read_bytes()),
                                'elf_sha256': digest(pace.read_bytes())},
        }
    def identity(path, relative):
        return {'path': relative, 'size': path.stat().st_size, 'sha256': digest(path.read_bytes())}

    update_root = installation / 'dev_hdd0/game/BCUS98110'
    trusted_installation = {
        'schema': 1, 'title_id': 'BCUS98110', 'app_version': '02.12', 'content_level': 4,
        'settings_source': 'PS3_GAME/PARAM.SFO',
        'disc_files': [identity(disc, 'PS3_GAME/PARAM.SFO')],
        'update_files': [identity(update_root / name, name) for name in
                         ('USRDIR/EBOOT.BIN', 'USRDIR/bin/mage_g.self', 'USRDIR/bin/libpace_g.sprx')],
        'patches': [{'name': 'fixture.psarc', 'requires': 0, 'provides': 4, 'member_count': 2,
                     'size': patch_file.stat().st_size, 'sha256': digest(patch_file.read_bytes())}],
    }
    write(workspace / 'profiles/retail-v2.12-inputs.json', trusted_installation)
    marker = write(installation / 'installation-receipt.json', ASSEMBLER.receipt_for(trusted_installation))
    profile = write(workspace / f'profiles/{TARGET}.json', {
        'target': TARGET, 'title_id': 'BCUS98110', 'app_version': '02.12', 'images': images,
        'installation': {'root': str(installation), 'receipt_sha256': digest(marker.read_bytes())},
    })
    for path, record in receipts.items():
        if record['image_name'] == 'mage_g':
            record = v212_recipe_fixture.recipe(workspace, record)
        write(path, {**record, 'spu_provenance': {
            'target': TARGET, 'framework_sha256': digest(framework.read_bytes()),
            'sdk_revision': LINK_RUNTIME, 'profile_sha256': digest(profile.read_bytes()),
        }})
    write(workspace / '.release-please-manifest.json', {'.': '9.8.7'})
    for name in set(native_package.SUPERVISOR_SOURCES + native_package_linux.SUPERVISOR_SOURCES):
        write(workspace / 'src' / name, (REPOSITORY / 'src' / name).read_bytes())
    return workspace, installation, profile, list(receipts)


class NativePackageV212Tests(unittest.TestCase):
    def test_package_rejects_controls_advertised_from_a_baseline_engine(self):
        from mag_installer import native_package_target
        with tempfile.TemporaryDirectory() as tmp:
            workspace, _, _, _ = fixture(Path(tmp).resolve())
            config = {'retail_target': TARGET, 'build_options': {'game_controls': True}}
            with self.assertRaisesRegex(InstallerError, 'controls'):
                native_package_target.load_package_inputs(config, workspace, 'MagRecomp', Cancellation())
            receipt = workspace / 'build-engine/MagRecomp.receipt.json'
            record = json.loads(receipt.read_text())
            v212_recipe_fixture.recipe(workspace, record, controls=True)
            config['game_controls'] = {'cargo': '/managed/cargo', 'rustc': '/managed/rustc'}
            with self.assertRaisesRegex(InstallerError, 'selected engine lift'):
                native_package_target.load_package_inputs(config, workspace, 'MagRecomp', Cancellation())

    def test_each_desktop_package_binds_hdd_layout_runtime_and_supervisor(self):
        for host in ('macos', 'linux', 'windows'):
            with self.subTest(host=host), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                workspace, installation, profile, _ = fixture(root, host == 'windows')
                folder = root / 'MAG'
                folder.mkdir()
                captured = {}

                def capture(scratch, output):
                    captured['config'] = (scratch / 'supervisor_config.h').read_text()
                    write(output, b'synthetic supervisor')

                def run(argv, _token):
                    if '-o' in argv:
                        output = Path(argv[argv.index('-o') + 1])
                        candidate = next(Path(arg) for arg in argv if arg.endswith(('launcher.mm', 'supervisor.cpp')))
                        capture(candidate.parent, output)
                    return ''

                write(installation / 'disc/PS3_GAME/unknown.txt', b'preserve in source')
                config = {'retail_target': TARGET, 'installation': str(installation)}
                with patch.object(native_package, '_run_tool', side_effect=run):
                    if host == 'macos':
                        app = native_package.package(config, workspace, folder / 'MAG.app')
                        resources = app / 'Contents/Resources'
                    elif host == 'linux':
                        with patch.object(native_package_linux, '_copy_dependencies', return_value=[]):
                            app = native_package_linux.package(config, workspace, folder / 'MAG')
                        resources = app / 'resources'
                    else:
                        config['msvc'] = {'clang_cl': 'fixture'}
                        with patch.object(native_package_windows, '_compile',
                                          side_effect=lambda _, env, scratch, output, token: capture(scratch, output)), \
                             patch.object(native_package_windows, 'copy_supervisor_sources'):
                            app = native_package_windows.package(config, workspace, folder / 'MAG', environment={})
                        resources = app / 'resources'

                runtime = json.loads((resources / 'runtime.json').read_text())
                self.assertEqual(runtime['retail_target'], TARGET)
                self.assertEqual(runtime['content_profile'], TARGET)
                self.assertEqual(runtime['content_profile_sha256'], digest(profile.read_bytes()))
                self.assertTrue(runtime['experimental'])
                self.assertEqual(runtime['launcher_self_sha256'],
                                 digest((installation / HDD / 'EBOOT.BIN').read_bytes()))
                self.assertEqual(Path(runtime['game']), Path('../game'))
                self.assertEqual(runtime['environment'], {})
                for role in ('launcher', 'engine'):
                    receipt = json.loads((resources / 'package-receipts' / (role + '.json')).read_text())
                    self.assertEqual(receipt['target'], TARGET)
                    self.assertEqual(receipt['sdk_revision'], LINK_RUNTIME)
                    self.assertEqual(receipt['content_profile_sha256'], runtime['content_profile_sha256'])
                self.assertTrue((folder / 'game/disc/PS3_GAME/PARAM.SFO').is_file())
                marker = folder / 'game/installation-receipt.json'
                self.assertEqual(marker.read_bytes(), (installation / 'installation-receipt.json').read_bytes())
                self.assertEqual(runtime['installation_receipt_sha256'], digest(marker.read_bytes()))
                self.assertFalse((folder / 'game/disc/PS3_GAME/unknown.txt').exists())
                self.assertEqual((installation / 'disc/PS3_GAME/unknown.txt').read_bytes(), b'preserve in source')
                prx = folder / 'game' / HDD / 'bin/libpace_g.prx'
                self.assertEqual(runtime['pace_prx_sha256'], digest(prx.read_bytes()))
                for elf in ('EBOOT.elf', 'bin/mage_g.elf', 'bin/libpace_g.prx'):
                    packaged = folder / 'game' / HDD / elf
                    staged = workspace / 'local/retail-v2.12' / HDD / elf
                    self.assertEqual(packaged.read_bytes(), staged.read_bytes())
                    self.assertFalse(packaged.samefile(staged))
                    self.assertFalse((installation / HDD / elf).exists())
                self.assertIn('/dev_hdd0/game/BCUS98110/USRDIR/EBOOT.BIN', captured['config'])
                self.assertIn('/dev_hdd0/game/BCUS98110/USRDIR/bin/mage_g.self', captured['config'])
                self.assertIn(str(0x445500), captured['config'])
                self.assertNotIn('/dev_bdvd/', captured['config'])

    def test_mixed_target_or_candidate_receipts_fail_before_writing(self):
        changes = (
            ('target', 'retail-v1.0'),
            ('runtime_candidate', {}),
            ('runtime_candidate', None),
            ('sdk_role', 'runtime'),
            ('sdk_role', None),
            ('sdk_revision', SPU_GENERATOR),
            ('framework', {'sha256': '0' * 64}),
            ('pace_provenance', {'variant': 'libpacePrx_g'}),
            # The SPU programs are prepared with the runtime-v212 SDK, not the v1.0 runtime.
            ('spu_provenance', {'sdk_revision': SPU_GENERATOR}),
            ('spu_provenance', {'profile_sha256': '0' * 64}),
            ('lift_provenance', {'sdk_revision': LINK_RUNTIME}),
        )
        hosts = ('macos', 'linux', 'windows')
        for host in hosts:
            for field, value in changes:
                with self.subTest(host=host, field=field, value=value), tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp).resolve()
                    workspace, installation, _, receipts = fixture(root, host == 'windows')
                    path = receipts[1]
                    record = json.loads(path.read_text())
                    if field.endswith('_provenance'):
                        value = record[field] | value
                    write(path, record | {field: value})
                    folder = root / 'MAG'
                    folder.mkdir()
                    config = {'retail_target': TARGET, 'installation': installation}
                    if host == 'linux':
                        config['host'] = 'linux-x86_64'
                    elif host == 'windows':
                        config['msvc'] = {}
                    with self.assertRaisesRegex(InstallerError, 'receipt'):
                        native_package.package(config, workspace, folder / ('MAG.app' if host == 'macos' else 'MAG'))
                    self.assertEqual(list(folder.iterdir()), [])

    def test_reviewed_runtime_pin_requires_its_exact_checkout_path(self):
        from mag_installer.native_package_target import _update_runtime_pin

        framework = {'ps3recomp': {'runtime-v212': {'commit': LINK_RUNTIME, 'optional': True}}}
        pin = framework['ps3recomp']['runtime-v212']
        pin['path'] = 'local/ps3recomp-runtime-v212'
        self.assertEqual(_update_runtime_pin(framework), LINK_RUNTIME)
        for path in ('local/ps3recomp-runtime', 'local/./ps3recomp-runtime-v212',
                     './local/ps3recomp-runtime-v212'):
            with self.subTest(path=path):
                pin['path'] = path
                with self.assertRaisesRegex(InstallerError, 'local/ps3recomp-runtime-v212'):
                    _update_runtime_pin(framework)

    def test_changed_installation_data_cleans_up_new_pair(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            workspace, installation, _, _ = fixture(root)
            changed = installation / 'disc/PS3_GAME/PARAM.SFO'
            changed.write_bytes(b'corrupted disc')
            folder = root / 'MAG'
            folder.mkdir()
            with self.assertRaisesRegex(InstallerError, 'package data identity mismatch'):
                native_package.package({'retail_target': TARGET}, workspace, folder / 'MAG.app')
            self.assertEqual(list(folder.iterdir()), [])
            self.assertEqual(changed.read_bytes(), b'corrupted disc')

    def test_changed_primary_pace_input_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            workspace, _, _, _ = fixture(root)
            change = workspace / 'local/retail-v2.12' / HDD / 'bin/libpace_g.prx'
            change.write_bytes(b'another module')
            folder = root / 'MAG'
            folder.mkdir()
            with self.assertRaisesRegex(InstallerError, 'decrypted primary PACE module identity mismatch'):
                native_package.package({'retail_target': TARGET}, workspace, folder / 'MAG.app')
            self.assertEqual(list(folder.iterdir()), [])

    @unittest.skipUnless(platform.system() in ('Darwin', 'Linux'), 'native POSIX supervisor fixture')
    def test_native_supervisor_accepts_only_hdd_handoff(self):
        mac = platform.system() == 'Darwin'
        compiler = ['xcrun', 'clang'] if mac else ['cc']
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            workspace, _, profile, receipts = fixture(root)
            key = bytes(range(16))
            elf = bytearray(136)
            elf[:7] = b'\x7fELF\x02\x02\x01'
            struct.pack_into('>Q', elf, 32, 64)
            struct.pack_into('>HH', elf, 54, 56, 1)
            struct.pack_into('>I', elf, 64, 1)
            struct.pack_into('>Q', elf, 72, 120)
            struct.pack_into('>Q', elf, 80, 0x445500)
            struct.pack_into('>Q', elf, 96, 16)
            elf[120:] = key
            write(workspace / 'local/retail-v2.12' / HDD / 'EBOOT.elf', bytes(elf))
            launcher_profile = workspace / 'profiles/retail-v2.12-launcher.json'
            write(launcher_profile, {'target': TARGET, 'handoff': {
                'key_source': {'address': 0x445500, 'sha256': digest(key)}}})
            machine = json.loads(profile.read_text())
            machine['images']['EBOOT']['elf_sha256'] = digest(elf)
            write(profile, machine)
            # Only this small synthetic process is executed, through the ordinary supervisor entry point.
            source = root / 'fixture.c'
            source.write_text(r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
int main(int argc, char **argv) {
    if (argc != 2) return 61;
    const int launcher = strstr(argv[1], "EBOOT.elf") != NULL;
    const char *boot = getenv("PS3_BOOT_PATH"), *disc = getenv("PS3_VFS_ROOT"), *hdd = getenv("PS3_HDD0_ROOT");
    const char *cache = getenv("PS3_HDD1_ROOT"), *home = getenv("HOME");
    char cache_file[4096], expected_cache[4096];
    if (!cache || !home) return 65;
    snprintf(expected_cache, sizeof expected_cache, "%s/hdd1", home);
    if (strcmp(cache, expected_cache)) return 66;
    snprintf(cache_file, sizeof cache_file, "%s/synthetic-cache", cache);
    FILE *cached = fopen(cache_file, launcher ? "w" : "r");
    if (!cached) return 67;
    if (launcher) fputs("persistent synthetic cache", cached);
    else if (fgetc(cached) != 'p') return 68;
    fclose(cached);
    /* 2.12's own settings folder, beside the v1.0 player's; on Linux the launcher saves into it. */
    const char *settings = getenv("MAG_PLAYER_SETTINGS_PATH"), *own = "/MAG/retail-v2.12/settings.json";
    if (!settings || strlen(settings) < strlen(own) || strcmp(settings + strlen(settings) - strlen(own), own)) return 69;
#ifndef __APPLE__
    if (launcher) {
        FILE *saved = fopen(settings, "w");
        if (!saved) return 70;
        fputs("{\"server_address\":\"v212.example.org\",\"player_name\":\"Rook_7\"}\n", saved);
        fclose(saved);
    }
#endif
    const char *prefix = "/dev_hdd0/game/BCUS98110/USRDIR/";
    const char *engine = "/dev_hdd0/game/BCUS98110/USRDIR/bin/mage_g.self";
    if (!disc || !strstr(disc, "/game/disc") || !hdd || !strstr(hdd, "/game/dev_hdd0") ||
        !boot || strncmp(boot, prefix, strlen(prefix)) ||
        strcmp(boot + strlen(prefix), launcher ? "EBOOT.BIN" : "bin/mage_g.self") ||
        getenv("MAG_LOCAL_NO_TICKET") || getenv("PS3_NET_TRACE")) return 62;
    /* MAG Settings runs in the launcher phase on every platform; --no-prompt skips its window. */
    if ((getenv("MAG_PLAYER_SETUP") != NULL) != launcher) return 62;
#ifdef __APPLE__
    if ((getenv("MAG_SKIP_SETUP") != NULL) != launcher || getenv("MAG_PLAYER_OVERLAY_ROOT") == NULL) return 62;
#endif
    if (!launcher) return getenv("MAG_HANDOFF_TOKEN") ? 63 : 17;
    char bad_request[4096];
    snprintf(bad_request, sizeof bad_request, "%s/wrong-path", getenv("PS3_GAMEDATA_ROOT"));
    FILE *bad = fopen(bad_request, "r");
    if (bad) { fclose(bad); engine = "/dev_bdvd/PS3_GAME/USRDIR/bin/mage_g.self"; }
    FILE *request = fopen(getenv("MAG_HANDOFF_REQUEST"), "w");
    if (!request) return 64;
    fprintf(request, "{\"version\":1,\"token\":\"%s\",\"guest_path\":\"%s\",\"kind\":\"mage_g\"}\n",
            getenv("MAG_HANDOFF_TOKEN"), engine);
    fclose(request);
    return 90;
}
""")
            binary = root / 'fixture'
            subprocess.run([*compiler, str(source), '-o', str(binary)], check=True, capture_output=True)
            for path in receipts:
                old = json.loads(path.read_text())
                target = path.parent / 'MagRecomp'
                shutil.copyfile(binary, target)
                elf_digest = machine['images'][old['image_name']]['elf_sha256']
                write(path, {**old, 'binary_sha256': digest(binary.read_bytes()),
                             'elf_sha256': elf_digest,
                             'lift_provenance': {**old['lift_provenance'], 'elf_sha256': elf_digest},
                             'spu_provenance': {**old['spu_provenance'],
                                                'profile_sha256': digest(profile.read_bytes())}})
            folder = root / 'MAG'
            folder.mkdir()
            config = {'retail_target': TARGET}
            if mac:
                app = native_package.package(config, workspace, folder / 'MAG.app')
                supervisor = app / 'Contents/MacOS/MAG'
            else:
                app = native_package_linux.package(config, workspace, folder / 'MAG')
                supervisor = app / 'MAG'
            # A private home: the player's settings folders are found from HOME and XDG_CONFIG_HOME,
            # and on macOS from CFFIXED_USER_HOME (Foundation's home folder does not follow HOME), so
            # the test never writes into the real ~/Library/Application Support/MAG.
            user = root / 'user'
            config_home = user / '.config'
            env = dict(os.environ, MAG_REPORTS='0', MAG_LOCAL_NO_TICKET='1',
                       PS3_NET_TRACE='1', PS3_HDD0_ROOT='/wrong/root',
                       PS3_HDD1_ROOT='/wrong/inherited/cache', HOME=str(user), XDG_CONFIG_HOME=str(config_home),
                       CFFIXED_USER_HOME=str(user))
            env.pop('MAG_PLAYER_SETTINGS_PATH', None)
            # The v1.0 player's own settings, account link and controls, which 2.12 must never change.
            v1_state = {name: write(config_home / 'MAG' / name, data) for name, data in (
                ('settings.json', b'{"server_address":"v1.example.org","player_name":"Old_Name"}\n'),
                ('portal-link.json', b'{"synthetic":"v1 link"}\n'),
                ('controls.json', b'{"synthetic":"v1 controls"}\n'))}
            v1_bytes = {name: path.read_bytes() for name, path in v1_state.items()}
            passed = subprocess.run([supervisor, '--mag-verify-install'], env=env, capture_output=True, timeout=30)
            self.assertEqual(passed.returncode, 0, passed.stderr)
            for relative in ('installation-receipt.json', (HDD / 'bin/libpace_g.prx').as_posix()):
                rebuild_input = folder / 'game' / relative
                original = rebuild_input.read_bytes()
                rebuild_input.unlink()
                missing = subprocess.run([supervisor, '--mag-verify-install'], env=env,
                                         capture_output=True, timeout=30)
                self.assertEqual(missing.returncode, 1, missing.stderr)
                rebuild_input.write_bytes(b'changed rebuild input')
                changed = subprocess.run([supervisor, '--mag-verify-install'], env=env,
                                         capture_output=True, timeout=30)
                self.assertEqual(changed.returncode, 1, changed.stderr)
                self.assertIn(b'Local input identity changed', changed.stderr)
                rebuild_input.write_bytes(original)
            good = subprocess.run([supervisor, '--no-prompt'], env=env, capture_output=True, timeout=30)
            self.assertEqual(good.returncode, 17, good.stderr)
            self.assertEqual((folder / 'home/hdd1/synthetic-cache').read_bytes(),
                             b'persistent synthetic cache')
            self.assertFalse((folder / 'game/disc/cache').exists())
            if not mac:
                # The launcher saved into 2.12's own folder; the v1.0 files are untouched.
                own = config_home / 'MAG' / TARGET
                self.assertIn(b'v212.example.org', (own / 'settings.json').read_bytes())
                self.assertEqual(own.stat().st_mode & 0o777, 0o700)
                # Unlinking 2.12 forgets only 2.12's account link.
                write(own / 'portal-link.json', b'{"synthetic":"2.12 link"}\n')
                unlinked = subprocess.run([supervisor, '--unlink'], env=env, capture_output=True, timeout=30)
                self.assertEqual(unlinked.returncode, 0, unlinked.stderr)
                self.assertFalse((own / 'portal-link.json').exists())
            self.assertEqual({name: path.read_bytes() for name, path in v1_state.items()}, v1_bytes)
            write(folder / 'home/gamedata/wrong-path', b'synthetic trigger')
            rejected = subprocess.run([supervisor, '--no-prompt'], env=env, capture_output=True, timeout=30)
            self.assertEqual(rejected.returncode, 1, rejected.stderr)
            self.assertIn(b'Engine handoff request identity mismatch', rejected.stderr)
            resources = app / ('Contents/Resources' if mac else 'resources')
            receipt = resources / 'package-receipts/engine.json'
            write(receipt, {**json.loads(receipt.read_text()), 'target': 'retail-v1.0'})
            mixed = subprocess.run([supervisor, '--mag-verify-install'], env=env, capture_output=True, timeout=30)
            self.assertEqual(mixed.returncode, 1, mixed.stderr)
            self.assertIn(b'Local input identity changed', mixed.stderr)

    @unittest.skipUnless(shutil.which('x86_64-w64-mingw32-gcc'), 'MinGW-w64 cross compiler')
    def test_windows_212_supervisor_cross_compiles(self):
        from mag_installer import native_package_target
        from mag_installer.safety import Cancellation

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            workspace, _, _, _ = fixture(root, windows=True)
            inputs = native_package_target.load_package_inputs(
                {'retail_target': TARGET}, workspace, 'MagRecomp.exe', Cancellation())
            native_package_windows.copy_supervisor_sources(REPOSITORY, root)
            definitions = {'MAG_GAME_ROOT': r'L"..\\game"',
                           'MAG_RUNTIME_DEFAULTS': '{{NULL, NULL}}', 'MAG_VERSION': '"0"'}
            definitions.update({name: '"' + '0' * 64 + '"' for name in (
                'MAG_LAUNCHER_SHA256', 'MAG_ENGINE_SHA256', 'MAG_LAUNCHER_ELF_SHA256',
                'MAG_ENGINE_ELF_SHA256', 'MAG_ENGINE_SELF_SHA256',
                'MAG_TARGET_LAUNCHER_RECEIPT_SHA256', 'MAG_TARGET_ENGINE_RECEIPT_SHA256')})
            (root / 'supervisor_config.h').write_text(
                inputs.supervisor_config(native_package_windows._c_wide)
                + ''.join(f'#define {name} {value}\n' for name, value in definitions.items()))
            source = root / 'supervisor.c'
            source.write_text(native_package_windows._SUPERVISOR)
            result = subprocess.run(['x86_64-w64-mingw32-gcc', '-std=c11', '-c', str(source),
                                     '-o', str(root / 'supervisor.o')], capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr.decode())
