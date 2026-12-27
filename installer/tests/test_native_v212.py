import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from mag_installer import native_build, native_recipe, native_v212
from mag_installer.model import InstallerError
from mag_installer.safety import Cancellation
import test_native_recipe as fixtures
import v212_recipe_fixture


TARGET = 'retail-v2.12'
LINK_ROLE = 'runtime-v212'
LINK_PIN = {'commit': '0b68a8ac137378e0e35921664862278adfe57397',
            'path': 'local/ps3recomp-runtime-v212', 'optional': True}
ROOT = Path(__file__).resolve().parents[2]


def _content_row(key, name, data):
    return {key: name, 'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()}


def _source_profile(workspace, originals=None):
    originals = originals or {}
    settings = 'PS3_GAME/data'
    profile = {'schema': 1, 'title_id': 'BCUS98110', 'app_version': '02.12', 'content_level': '2.12',
               'settings_source': settings, 'disc_files': [_content_row('path', settings, b'disc-data')],
               'update_files': [_content_row('path', 'USRDIR/' + name, data) for name, data in originals.items()],
               'patches': []}
    path = workspace / native_v212.INSTALL_PROFILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(profile))
    return profile


class NativeV212Tests(unittest.TestCase):
    def test_explicit_target_selects_only_its_exact_pinned_roles(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            fixture = fixtures.NativeRecipeTests()
            raw = fixture.config(root)
            raw.pop('disc_root')
            (root / 'installation').mkdir()
            (root / 'pace').write_bytes(b'fixture')
            (root / 'v212-sdk').mkdir()
            raw.update(retail_target=TARGET, installation='installation', pace_prx='pace')
            v212 = {'tag': 'mag-recomp/v212-test', 'commit': 'e'*40,
                    'path': 'local/lifter-v212', 'optional': True}
            pins = {**fixtures.PINS, 'lifter-ppu-v212': v212, LINK_ROLE: LINK_PIN}
            workspace = fixture.workspace(root)
            (workspace / 'profiles/framework.json').write_text(json.dumps({'ps3recomp': pins}))
            selected = {role: pins[role] for role in ('runtime', 'lifter-spu', 'lifter-ppu-v212', 'lifter-ppu', LINK_ROLE)}
            self.assertEqual(native_recipe.framework_pins(workspace, TARGET), selected)
            raw['sdks'] = {role: raw['sdks'][role] for role in ('runtime', 'lifter-spu', 'lifter-ppu')}
            raw['sdks']['lifter-ppu-v212'] = {'path': 'v212-sdk', 'revision': v212['commit']}
            raw['sdks'][LINK_ROLE] = {'path': 'v212-sdk', 'revision': LINK_PIN['commit']}
            config = fixture.load(root, raw)
            self.assertEqual(config['sdks'][LINK_ROLE]['revision'], LINK_PIN['commit'])
            self.assertEqual(config['installation'], str(root / 'installation'))
            self.assertEqual(config['pace_prx'], str(root / 'pace'))
            packages = fixture.load(root, {**raw, 'package_folder': 'installation'})
            self.assertEqual(packages['package_folder'], str(root / 'installation'))
            dlc = fixture.load(root, {**raw, 'dlc': {'interdiction': 'installation', 'escalation': 'installation'}})
            self.assertEqual(dlc['dlc'], {'interdiction': str(root / 'installation'),
                                          'escalation': str(root / 'installation')})
            for fields in ({'retail_target': 'other'}, {'retail_target': None}, {'disc_root': 'disc'},
                           {'sdks': {**raw['sdks'], 'spu-programs': {'path': 'spu-programs', 'revision': 'd'*40}}},
                           {'sdks': {role: sdk for role, sdk in raw['sdks'].items() if role != LINK_ROLE}},
                           {'runtime_candidate': 'candidate'}, {'cmake_args': ['-DMAG_VOICE=ON']},
                           {'build_options': {'game_controls': True}}, {'dlc': {}}, {'dlc': []},
                           {'dlc': {'unknown': 'installation'}}):
                with self.subTest(fields=fields), self.assertRaises(InstallerError):
                    fixture.load(root, {**raw, **fields})

    def test_link_role_is_commit_only_and_required_only_for_2_12(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = fixtures.NativeRecipeTests().workspace(Path(tmp).resolve())
            framework = workspace / 'profiles/framework.json'
            ppu = {'tag': 'mag-recomp/lifter', 'commit': 'e'*40, 'path': 'local/ppu', 'optional': True}
            base = {**fixtures.PINS, 'lifter-ppu-v212': ppu}
            framework.write_text(json.dumps({'ps3recomp': {**base, LINK_ROLE: LINK_PIN}}))
            self.assertEqual(native_recipe.framework_pins(workspace), fixtures.PINS)
            for broken in (None, {**LINK_PIN, 'commit': 'short'}, {**LINK_PIN, 'path': '../outside'},
                           {**LINK_PIN, 'path': 'local/ps3recomp-runtime'},
                           {**LINK_PIN, 'path': './local/ps3recomp-runtime-v212'},
                           {**LINK_PIN, 'path': 'local/./ps3recomp-runtime-v212'},
                           {**LINK_PIN, 'optional': False}, {**LINK_PIN, 'tag': 'mag-recomp/runtime-extra'},
                           {**LINK_PIN, 'splice_after': []}):
                table = base if broken is None else {**base, LINK_ROLE: broken}
                framework.write_text(json.dumps({'ps3recomp': table}))
                with self.subTest(pin=broken):
                    with self.assertRaises(InstallerError):
                        native_recipe.framework_pins(workspace, TARGET)
                    if broken is None or broken['optional'] is True:
                        self.assertEqual(native_recipe.framework_pins(workspace), fixtures.PINS)
            for wrong in ({LINK_ROLE: {**LINK_PIN, 'optional': False}}, {'runtime-new': LINK_PIN}):
                framework.write_text(json.dumps({'ps3recomp': {**base, **wrong}}))
                for target in ('retail-v1.0', TARGET):
                    with self.subTest(pin=wrong, target=target), self.assertRaises(InstallerError):
                        native_recipe.framework_pins(workspace, target)

    def test_plan_uses_the_original_2_12_sources_on_each_host(self):
        config = {'retail_target': TARGET, 'python': 'python', 'cmake': 'cmake', 'ninja': 'ninja',
                  'ffmpeg': {'include': '/headers', **{k: f'/{k}' for k in ('avcodec', 'avformat', 'avutil', 'swscale')}}}
        pins = native_recipe.validate_source_tree(ROOT, TARGET)
        self.assertEqual(set(pins), {'runtime', 'lifter-spu', 'lifter-ppu-v212', 'lifter-ppu', LINK_ROLE})
        self.assertEqual(pins[LINK_ROLE], LINK_PIN)
        for host in ({}, {'host': 'linux-x86_64', 'linux_toolchain': {'cc': '/cc', 'cxx': '/cxx'}},
                     {'msvc': {'clang_cl': 'clang-cl'}, 'managed_prefix': '/deps'}):
            with self.subTest(host=host):
                plan = {s['id']: s['argv'] for s in native_recipe.build_plan({**config, **host}, ROOT)}
                self.assertEqual(list(plan), ['prepare-inputs', 'inventory', 'lift-launcher', 'lift-engine',
                                            'original-spu', 'native-edgegeom', 'pace', 'firmware', 'configure-launcher',
                                            'build-launcher', 'configure-engine', 'build-engine'])
                self.assertEqual(plan['prepare-inputs'][-1], str(ROOT / 'local/retail-v2.12-install'))
                self.assertIn('--nonlocal-profile', plan['lift-engine'])
                self.assertIn('--coherent-reads-profile', plan['lift-engine'])
                self.assertIn(str(ROOT / 'profiles/retail-v2.12-ppu-coherent-reads.json'), plan['lift-engine'])
                self.assertNotIn('--coherent-reads-profile', plan['lift-launcher'])
                self.assertNotIn('--hook', plan['lift-engine'])
                self.assertIn('-DPS3RECOMP_SAIL_FFMPEG=OFF', plan['configure-launcher'])
                self.assertNotIn('-DPS3RECOMP_SAIL_FFMPEG=ON', plan['configure-launcher'])
                self.assertIn('-DPS3RECOMP_SAIL_FFMPEG=ON', plan['configure-engine'])
                self.assertNotIn('--nonlocal-profile', plan['lift-launcher'])
                self.assertIn(str(ROOT / 'local/ps3recomp-lifter-v212'), plan['lift-engine'])
                self.assertIn('libpace_g', plan['pace'])
                self.assertIn(str(ROOT / 'local/ps3recomp-lifter-v212'), plan['pace'])
                # The SPU programs are prepared with the SDK the engine links against (runtime-v212),
                # not the v1.0 runtime.
                self.assertIn(str(ROOT / LINK_PIN['path']), plan['original-spu'])
                self.assertNotIn(str(ROOT / 'local/ps3recomp-runtime'), plan['original-spu'])
                # The payload-override seam goes into the prepared policy; the engine links the
                # native Edge geometry job, on by default once linked.
                self.assertEqual(plan['native-edgegeom'][1:], [str(ROOT / 'tools/payload_override_hooks.py'),
                                                               '--directory', str(ROOT / 'generated/retail-v2.12/spu-original')])
                self.assertIn('-DMAG_NATIVE_EDGEGEOM=ON', plan['configure-engine'])
                self.assertFalse(any('MAG_NATIVE_EDGEGEOM' in arg for arg in plan['configure-launcher']))
                # The SPU preparation takes v1's lifter options and const-indirect unless a build
                # selects others.
                self.assertEqual(plan['original-spu'][-2:], ['--lift-options', 'v1,const-indirect'])

    def test_default_spu_lift_is_v1_with_const_indirect(self):
        from tools import v212_spu_prepare as prepare
        self.assertEqual(prepare.parse_lift_options(native_v212.DEFAULT_SPU_LIFT),
                         frozenset(prepare.V1_LIFT_OPTIONS) | {'const-indirect'})
        # Every option the preparation offers is one the installer accepts.
        self.assertEqual(set(native_v212.SPU_LIFT_OPTIONS), set(prepare.LIFT_OPTIONS))
        # const-indirect reaches the raw job modules only; the WWS policy (whose payload function
        # the native Edge geometry seam pins) lifts as with v1.
        policy = {'kind': 'known_policy'}
        self.assertEqual(prepare.program_lift(policy, prepare.parse_lift_options(native_v212.DEFAULT_SPU_LIFT)),
                         prepare.program_lift(policy, prepare.parse_lift_options('v1')))

    def test_selected_spu_lift_options_reach_the_preparation_only(self):
        config = {'retail_target': TARGET, 'python': 'python', 'cmake': 'cmake', 'ninja': 'ninja',
                  'ffmpeg': {'include': '/headers', **{k: f'/{k}' for k in ('avcodec', 'avformat', 'avutil', 'swscale')}}}
        # v1 alone restores the preparation from before const-indirect was in the default.
        for value in ('v1', 'v1,-merge-chunks', 'v1,-const-indirect', 'promote-regs,inline-channels', 'none'):
            with self.subTest(value=value):
                plan = {s['id']: s['argv'] for s in native_recipe.build_plan({**config, 'v212_spu_lift': value}, ROOT)}
                self.assertEqual(plan['original-spu'][-2:], ['--lift-options', value])
                self.assertFalse(any('--lift-options' in argv for name, argv in plan.items() if name != 'original-spu'))
        for value in ('fast', 'v1;rm', '--promote-regs', ['v1'], 'v1,'):
            with self.subTest(value=value), self.assertRaises(InstallerError):
                native_recipe.build_plan({**config, 'v212_spu_lift': value}, ROOT)
                for name, build in (('launcher', 'build'), ('engine', 'build-engine')):
                    argv = plan['configure-' + name]
                    self.assertIn('-DMAG_RETAIL_TARGET=' + TARGET, argv)
                    cmake_path = Path.as_posix if 'msvc' in host else str
                    self.assertIn('-DPS3RECOMP_DIR=' + cmake_path(ROOT / LINK_PIN['path']), argv)
                    self.assertNotIn('-DPS3RECOMP_DIR=' + cmake_path(ROOT / 'local/ps3recomp-runtime'), argv)
                    self.assertIn('-DMAG_V212_EXPERIMENTAL_BUILD=ON', argv)
                    self.assertEqual(argv[argv.index('-B')+1], str(ROOT / build))
                    for forbidden in ('MAG_RUNTIME_CANDIDATE', 'MAG_GAME_CONTROLS'):
                        self.assertFalse(any(forbidden in arg for arg in argv))
                self.assertFalse(any('retail-v1.0' in arg for args in plan.values() for arg in args))

    def test_managed_controls_select_the_prepared_engine_only(self):
        config = {'retail_target': TARGET, 'python': 'python', 'cmake': 'cmake', 'ninja': 'ninja',
                  'game_controls': {'cargo': '/managed/cargo', 'rustc': '/managed/rustc'},
                  'build_options': {'game_controls': True, 'voice': False},
                  'ffmpeg': {'include': '/headers', **{k: f'/{k}' for k in ('avcodec', 'avformat', 'avutil', 'swscale')}}}
        for host in ({'host': 'linux-x86_64', 'linux_toolchain': {'cc': '/cc', 'cxx': '/cxx'}},
                     {'msvc': {'clang_cl': 'clang-cl'}, 'managed_prefix': '/deps'}, {'host': 'macos-arm64'}):
            with self.subTest(host=host):
                native_v212.validate_options({**config, **host})
                plan = {step['id']: step['argv'] for step in native_recipe.build_plan({**config, **host}, ROOT)}
                self.assertLess(list(plan).index('lift-engine'), list(plan).index('prepare-controls-hooks'))
                self.assertLess(list(plan).index('prepare-controls-hooks'), list(plan).index('configure-engine'))
                self.assertEqual(plan['prepare-controls-hooks'][1:], [str(ROOT / 'tools/v212_controls_hooks.py'),
                    '--base', str(ROOT / 'generated/retail-v2.12/mage_g'),
                    '--output', str(ROOT / 'generated/retail-v2.12/mage_g-controls')])
                engine = plan['configure-engine']
                cmake_path = Path.as_posix if 'msvc' in host else str
                self.assertIn('-DRECOMP_DIR=' + cmake_path(ROOT / 'generated/retail-v2.12/mage_g-controls'), engine)
                for option in ('-DMAG_GAME_CONTROLS=ON', '-DMAG_INPUT_RUST=ON',
                               '-DMAG_INPUT_CARGO=/managed/cargo', '-DMAG_INPUT_RUSTC=/managed/rustc'):
                    self.assertIn(option, engine)
                    self.assertEqual(option in plan['configure-launcher'], host.get('host') == 'macos-arm64')
                self.assertIn('-DRECOMP_DIR=' + cmake_path(ROOT / 'generated/retail-v2.12/EBOOT'),
                              plan['configure-launcher'])

    def test_controls_options_require_managed_tools_on_every_host(self):
        base = {'ffmpeg': {'include': '/headers'}}
        tools = {'cargo': '/managed/cargo', 'rustc': '/managed/rustc'}
        # macOS (no host key, or macos-arm64), Linux and Windows all have a desktop capture.
        for host in ({}, {'host': 'macos-arm64'}, {'host': 'linux-x86_64'}, {'msvc': {'clang_cl': 'clang-cl'}}):
            with self.subTest(host=host):
                native_v212.validate_options({**base, **host, 'game_controls': tools,
                                              'build_options': {'game_controls': True}})
        for config in ({**base, 'host': 'linux-x86_64', 'build_options': {'game_controls': True}},
                       {**base, 'build_options': {'game_controls': True}},
                       {**base, 'game_controls': tools, 'build_options': {'game_controls': False}},
                       {**base, 'host': 'linux-x86_64', 'game_controls': tools,
                        'build_options': {'game_controls': False}},
                       {**base, 'host': 'linux-x86_64', 'game_controls': tools,
                        'build_options': {'voice': True}}):
            with self.subTest(config=config), self.assertRaises(InstallerError):
                native_v212.validate_options(config)

    def test_voice_builds_on_windows_and_macos_with_opus_argument_and_option_together(self):
        # docs/voice-chat-v212.md: 2.12 voice chat is offered on Windows and macOS, not Linux.
        voice = {'opus': {'root': '/managed/prefix-opus'}, 'cmake_args': ['-DMAG_VOICE=ON'],
                 'build_options': {'voice': True}}
        base = {'ffmpeg': {'include': '/headers'}}
        for host in ({'msvc': {'clang_cl': 'clang-cl'}}, {'host': 'macos-arm64'}, {}):
            with self.subTest(host=host):
                native_v212.validate_options({**base, **host, **voice})
                native_v212.validate_options({**base, **host, 'build_options': {'voice': False}})
                for missing in ('opus', 'cmake_args', 'build_options'):
                    partial = {key: value for key, value in voice.items() if key != missing}
                    with self.subTest(missing=missing), self.assertRaisesRegex(InstallerError, 'together'):
                        native_v212.validate_options({**base, **host, **partial})
        with self.assertRaisesRegex(InstallerError, 'Windows and macOS only'):
            native_v212.validate_options({**base, 'host': 'linux-x86_64', **voice})

    def test_windows_voice_plan_passes_voice_and_opus_to_both_images(self):
        config = {'retail_target': TARGET, 'python': 'python', 'cmake': 'cmake', 'ninja': 'ninja',
                  'msvc': {'clang_cl': 'clang-cl'}, 'managed_prefix': '/deps',
                  'opus': {'root': '/managed/prefix-opus'}, 'cmake_args': ['-DMAG_VOICE=ON'],
                  'build_options': {'voice': True, 'game_controls': False},
                  'ffmpeg': {'include': '/headers', **{k: f'/{k}' for k in ('avcodec', 'avformat', 'avutil', 'swscale')}}}
        mac = {key: value for key, value in config.items() if key not in ('msvc', 'managed_prefix')}
        for recipe in (config, {**mac, 'host': 'macos-arm64'}):
            plan = {step['id']: step['argv'] for step in native_recipe.build_plan(recipe, ROOT)}
            for name in ('launcher', 'engine'):
                # The launcher image's settings window shows the Voice rows; only the engine links Opus.
                self.assertIn('-DMAG_VOICE=ON', plan['configure-' + name])
                self.assertIn('-DMAG_OPUS_ROOT=/managed/prefix-opus', plan['configure-' + name])
        without = {key: value for key, value in config.items() if key not in ('opus', 'cmake_args')}
        plan = {step['id']: step['argv'] for step in native_recipe.build_plan(
            {**without, 'build_options': {'voice': False, 'game_controls': False}}, ROOT)}
        for name in ('launcher', 'engine'):
            self.assertFalse(any('MAG_VOICE' in arg or 'MAG_OPUS' in arg for arg in plan['configure-' + name]))

    def test_recipe_receipt_binds_prepared_controls_and_current_source(self):
        from tools.v212_controls_hooks import ELF_SHA256, LIFTER_REVISION
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            config = {'host': 'linux-x86_64', 'game_controls': {'cargo': '/cargo', 'rustc': '/rustc'},
                      'build_options': {'game_controls': True}}
            record = v212_recipe_fixture.recipe(root, {'image_name': 'mage_g', 'elf_sha256': ELF_SHA256,
                'lift_provenance': {'target': TARGET, 'elf_sha256': ELF_SHA256,
                                    'sdk_revision': LIFTER_REVISION, 'lifter_role': 'lifter-ppu-v212'}}, True)
            native_v212.validate_recipe_receipt(root, record, config)
            prepared = root / 'generated/retail-v2.12/mage_g-controls/provenance.json'
            baseline = json.loads((prepared.parent.parent / 'mage_g/provenance.json').read_text())
            with self.assertRaisesRegex(InstallerError, 'selected.*lift'):
                native_v212.validate_recipe_receipt(root, {**record, 'lift_provenance': baseline}, config)
            for field in ('tools', 'base_provenance_sha256', 'target', 'lifter_revision'):
                broken = json.loads(json.dumps(record))
                broken['lift_provenance']['v212_controls_hooks'][field] = 'stale'
                prepared.write_text(json.dumps(broken['lift_provenance']))
                with self.subTest(field=field), self.assertRaisesRegex(InstallerError, 'controls'):
                    native_v212.validate_recipe_receipt(root, broken, config)
            prepared.write_text(json.dumps(record['lift_provenance']))
            with self.assertRaisesRegex(InstallerError, 'controls.*source|controls.*capability'):
                native_v212.validate_recipe_receipt(root, {**record, 'extensions': {}}, config)
            output = prepared.parent / 'ppu_recomp_001.cpp'
            output.write_bytes(b'changed after build')
            with self.assertRaisesRegex(InstallerError, 'output'):
                native_v212.validate_recipe_receipt(root, record, config)

    def test_recipe_receipt_rejects_missing_coherent_review_and_foreign_launcher_hooks(self):
        from tools.v212_controls_hooks import ELF_SHA256, LIFTER_REVISION
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            record = v212_recipe_fixture.recipe(root, {'image_name': 'mage_g', 'elf_sha256': ELF_SHA256,
                'lift_provenance': {'target': TARGET, 'elf_sha256': ELF_SHA256,
                                    'sdk_revision': LIFTER_REVISION, 'lifter_role': 'lifter-ppu-v212'}})
            native_v212.validate_recipe_receipt(root, record, {})
            with self.assertRaisesRegex(InstallerError, 'coherent.*runtime'):
                native_v212.validate_recipe_receipt(root, {**record, 'ppu_coherent_reads_runtime': {}}, {})
            missing = {k: v for k, v in record['lift_provenance'].items() if k != 'v212_ppu_coherent_reads'}
            (root / 'generated/retail-v2.12/mage_g/provenance.json').write_text(json.dumps(missing))
            with self.assertRaisesRegex(InstallerError, 'coherent'):
                native_v212.validate_recipe_receipt(root, {**record, 'lift_provenance': missing}, {})
            with self.assertRaisesRegex(InstallerError, 'launcher'):
                native_v212.validate_recipe_receipt(root, {**record, 'image_name': 'EBOOT'}, {})

    def test_installation_and_primary_pace_are_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            installation = Path(tmp).resolve()
            (installation / 'installation-receipt.json').write_text('{}')
            with self.assertRaisesRegex(InstallerError, 'installation receipt'):
                native_v212.validate_installation_receipt(ROOT, installation)
            pace = ROOT / 'profiles/retail-v2.12-pace.json'
            known = json.loads(pace.read_text())['variants']
            identities = native_v212.reviewed_identities(ROOT)
            self.assertEqual(identities['pace']['elf_sha256'], known['libpace_g']['elf_sha256'])
            self.assertNotEqual(identities['pace']['elf_sha256'], known['libpacePrx_g']['elf_sha256'])

    def test_v1_receipt_foreign_target_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            elf = root / 'launcher.elf'
            elf.write_bytes(b'fixture')
            digest = hashlib.sha256(b'fixture').hexdigest()
            (root / 'profiles').mkdir()
            (root / 'profiles/retail-v1.0.json').write_text(json.dumps({'images': {
                'EBOOT': {'elf': str(elf), 'elf_sha256': digest}}}))
            (root / 'build').mkdir()
            binary = root / 'build/MagRecomp'
            binary.write_bytes(b'fixture')
            binary.with_suffix('.receipt.json').write_text(json.dumps({'target': TARGET, 'image_name': 'EBOOT',
                'binary_sha256': digest, 'sdk_revision': 'pins', 'elf_sha256': digest}))
            with patch.object(native_build, 'binary_name', return_value='MagRecomp'):
                with self.assertRaisesRegex(InstallerError, 'mismatched'):
                    native_build._validate_receipts(root, 'pins')


    def test_stage_keeps_verified_data_and_private_decryption_separate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            install = root / 'prepared'
            data_usrdir = install / native_v212.UPDATE_USRDIR
            (data_usrdir / 'bin').mkdir(parents=True)
            (install / 'disc/PS3_GAME').mkdir(parents=True)
            (install / 'disc/PS3_GAME/data').write_bytes(b'disc-data')
            originals = {path: path.encode() for path in ('EBOOT.BIN', 'bin/mage_g.self', native_v212.PACE_SOURCE)}
            for path, data in originals.items():
                (data_usrdir / path).write_bytes(data)
            (data_usrdir / 'game.psarc.sdat').write_bytes(b'disc-data')
            private_paths = ('EBOOT.elf', 'bin/mage_g.elf', native_v212.PACE_DECRYPTED, 'other-runtime-data')
            for path in private_paths:
                (data_usrdir / path).write_bytes(b'package private')
            workspace = root / 'workspace'
            profile = _source_profile(workspace, originals)
            receipt = native_v212.expected_installation_receipt(profile)
            (install / native_v212.INSTALL_RECEIPT).write_text(json.dumps(receipt))
            config = {}
            for key in ('eboot_elf', 'engine_elf', 'pace_prx', 'firmware'):
                path = root / key
                path.write_bytes(key.encode())
                config[key] = str(path)
            counts = native_v212.stage_inputs(config, install, workspace, Cancellation())
            staged = workspace / native_v212.INSTALL
            usrdir = workspace / native_v212.LOCAL_USRDIR
            self.assertEqual(sum(counts.values()), 13)
            self.assertEqual((staged / 'disc/PS3_GAME/data').read_bytes(), b'disc-data')
            self.assertEqual((usrdir / 'EBOOT.elf').read_bytes(), b'eboot_elf')
            self.assertEqual((usrdir / 'bin/mage_g.elf').read_bytes(), b'engine_elf')
            self.assertEqual((usrdir / native_v212.PACE_DECRYPTED).read_bytes(), b'pace_prx')
            self.assertEqual((usrdir / native_v212.PACE_SOURCE).read_bytes(), native_v212.PACE_SOURCE.encode())
            for path in private_paths:
                self.assertFalse((staged / native_v212.UPDATE_USRDIR / path).exists())
                self.assertEqual((data_usrdir / path).read_bytes(), b'package private')
            receipt['files']['extra'] = _content_row('path', 'extra', b'extra')
            (install / native_v212.INSTALL_RECEIPT).write_text(json.dumps(receipt))
            with self.assertRaisesRegex(InstallerError, 'installation receipt'):
                native_v212.validate_installation_receipt(workspace, install)
            broken = root / 'broken'
            profile = _source_profile(broken, originals)
            (install / native_v212.INSTALL_RECEIPT).write_text(json.dumps(native_v212.expected_installation_receipt(profile)))
            (data_usrdir / 'game.psarc.sdat').write_bytes(b'bad!-data')
            with self.assertRaisesRegex(InstallerError, 'installation file identity'):
                native_v212.stage_inputs(config, install, broken, Cancellation())
            self.assertFalse((broken / native_v212.INSTALL).exists())

    def test_capability_is_checked_in_the_pinned_git_object(self):
        sdk = {'revision': 'a' * 40, 'path': 'local-sdk'}
        expected_argv = ['git', '-C', 'local-sdk', 'show', 'a' * 40 + ':runtime/prx/prx_loader.h']
        with patch('mag_installer.native_build._probe', return_value='old SDK') as probe:
            with self.assertRaisesRegex(InstallerError, 'framework-pinned.*typed loaded-library'):
                native_v212.validate_runtime_pin('git', sdk, {}, probe)
            probe.assert_called_once_with(expected_argv, {})
            probe.return_value = '#define PRX_LOADED_EXPORT_LIMIT 32'
            native_v212.validate_runtime_pin('git', sdk, {}, probe)

    def _preflight_fixture(self, root):
        pins = native_recipe.framework_pins(ROOT, TARGET)
        config = dict(retail_target=TARGET, source_tree=str(ROOT), sdks={})
        for role, pin in pins.items():
            checkout = root / role
            checkout.mkdir()
            config['sdks'][role] = {'path': str(checkout), 'revision': pin['commit']}
        for key in ('eboot_elf', 'engine_elf', 'firmware', 'pace_prx', 'python', 'cmake', 'ninja', 'git'):
            path = root / key
            path.write_bytes(b'fixture')
            config[key] = str(path)
        installation = root / 'installation'
        installation.mkdir()
        (installation / native_v212.INSTALL_RECEIPT).write_text('{}')
        config['installation'] = str(installation)
        config_path = root / 'config.json'
        config_path.write_text('{}')
        return pins, config, config_path

    def test_preflight_checks_the_link_pin_before_input_hashing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            pins, config, config_path = self._preflight_fixture(root)
            checkout = config['sdks'][LINK_ROLE]
            with (patch.object(native_recipe, 'load_config', return_value=config),
                  patch.object(native_build, 'host_key', return_value='macos-arm64'),
                  patch.object(native_build, '_environment', return_value={}),
                  patch.object(native_build, '_probe') as probe,
                  patch.object(native_v212, 'verify_inputs', side_effect=InstallerError('input verification reached')) as verify):
                with self.assertRaisesRegex(InstallerError, 'framework-pinned.*loaded-library'):
                    probe.return_value = 'legacy header'
                    native_build.preflight(config_path, root / 'output')
                probe.assert_called_once_with([config['git'], '-C', checkout['path'], 'show',
                                               LINK_PIN['commit'] + ':runtime/prx/prx_loader.h'], {})
                verify.assert_not_called()
                probe.reset_mock()
                with self.assertRaisesRegex(InstallerError, 'input verification reached'):
                    probe.return_value = '#define PRX_LOADED_EXPORT_LIMIT 32'
                    native_build.preflight(config_path, root / 'output')
                verify.assert_called_once()
                probe.reset_mock()
                checkout['revision'] = pins['runtime']['commit']
                with self.assertRaisesRegex(InstallerError, 'SDK runtime-v212 must be'):
                    native_build.preflight(config_path, root / 'output')
                probe.assert_not_called()

    def test_preflight_overrides_local_git_untracked_setting_only_for_link_runtime(self):
        git = shutil.which('git')
        if git is None:
            self.skipTest('Git is required to check local status settings')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            _, config, config_path = self._preflight_fixture(root)
            link_checkout = root / LINK_ROLE
            subprocess.check_output([git, '-C', link_checkout, 'init', '-q'])
            subprocess.check_output([git, '-C', link_checkout, 'config', 'status.showUntrackedFiles', 'no'])
            (link_checkout / 'untracked.txt').write_text('fixture')
            self.assertEqual(subprocess.check_output([git, '-C', link_checkout, 'status', '--porcelain']), b'')

            generation_status = []

            def probe(argv, env):
                if 'show' in argv:
                    return '#define PRX_LOADED_EXPORT_LIMIT 32'
                if 'rev-parse' in argv:
                    return argv[-1].removesuffix('^{commit}')
                if 'status' in argv:
                    if argv[2] == link_checkout:
                        return subprocess.check_output([git, *argv[1:]], text=True)
                    generation_status.append(argv[-1])
                return ''

            with (patch.object(native_recipe, 'load_config', return_value=config),
                  patch.object(native_build, 'host_key', return_value='macos-arm64'),
                  patch.object(native_build, '_environment', return_value={}),
                  patch.object(native_build, '_probe', side_effect=probe),
                  patch.object(native_build, '_source_files', return_value=[]),
                  patch.object(native_v212, 'verify_inputs', return_value={'files': {}})):
                with self.assertRaisesRegex(InstallerError, 'SDK runtime-v212 has changes'):
                    native_build.preflight(config_path, root / 'output')
                (link_checkout / 'untracked.txt').unlink()
                generation_status.clear()
                native_build.preflight(config_path, root / 'output')
                self.assertEqual(generation_status, ['--untracked-files=no'] * 4)

    def test_receipts_reject_foreign_target_module_profile_and_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            identities = {'executables': {}, 'firmware': [{'sha256': 'firmware'}], 'pace': {'elf_sha256': 'pace'}}
            pins = native_recipe.framework_pins(ROOT, TARGET)
            runtime, v1_runtime, ppu, analysis = (pins[role]['commit'] for role in
                                                   (LINK_ROLE, 'runtime', 'lifter-ppu-v212', 'lifter-spu'))
            spu_runtime = runtime   # the SPU programs are prepared with the runtime-v212 SDK
            generated = root / native_v212.GENERATED
            install = root / native_v212.INSTALL
            def json_file(path, content):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(content), encoding='utf-8')
                return hashlib.sha256(path.read_bytes()).hexdigest()
            framework_hash = json_file(root / 'profiles/framework.json', json.loads((ROOT / 'profiles/framework.json').read_text()))
            pace_hash = json_file(root / native_v212.PACE_PROFILE, {})
            movie_files = ('profiles/retail-v2.12-movie-picture.json', 'tools/v212_movie_picture_hooks.py',
                           'src/v212_movie_picture_hooks.cpp', 'src/v212_movie_picture_hooks.h')
            for relative in movie_files:
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes((ROOT / relative).read_bytes())
            review = json.loads((root / movie_files[0]).read_bytes())
            review.update(profile_sha256=hashlib.sha256((root / movie_files[0]).read_bytes()).hexdigest(),
                          tool_sha256=hashlib.sha256((root / movie_files[1]).read_bytes()).hexdigest(),
                          native_sources_sha256={Path(name).name: hashlib.sha256((root / name).read_bytes()).hexdigest()
                                                 for name in movie_files[2:]})
            install_source = _source_profile(root)
            receipt_hash = json_file(install / native_v212.INSTALL_RECEIPT,
                                     native_v212.expected_installation_receipt(install_source))
            profile = {'target': TARGET, 'title_id': 'BCUS98110', 'app_version': '02.12', 'images': {},
                       'installation': {'root': str(install), 'receipt_sha256': receipt_hash}}
            lifts = {}
            for image, original, _, decrypted in native_v212.IMAGES:
                elf = root / native_v212.LOCAL_USRDIR / decrypted
                elf.parent.mkdir(parents=True, exist_ok=True)
                elf.write_bytes(image.encode())
                digest = review['elf_sha256'] if image == 'mage_g' else hashlib.sha256(elf.read_bytes()).hexdigest()
                profile['images'][image] = {'elf': str(elf), 'elf_sha256': digest, 'source_sha256': 'SELF'}
                identities['executables'][original] = ('SELF', digest)
                lifts[image] = {'status': 'complete', 'target': TARGET, 'elf_sha256': digest,
                                'lifter_role': 'lifter-ppu-v212', 'sdk_revision': ppu, 'analysis_sdk_revision': analysis}
                if image == 'mage_g':
                    lifts[image]['v212_movie_picture_hooks'] = review
                    lifts[image] = v212_recipe_fixture.recipe(root, {'elf_sha256': digest,
                        'lift_provenance': lifts[image]})['lift_provenance']
                json_file(generated / image / 'provenance.json', lifts[image])
            profile_hash = json_file(root / 'profiles/retail-v2.12.json', profile)
            spu = {'target': TARGET, 'status': 'complete', 'not_runtime_verified': True,
                   'sdk_revision': spu_runtime, 'profile_sha256': profile_hash,
                   'framework_sha256': framework_hash, 'executed_todo_policy': 'halt'}
            pace = {'target': TARGET, 'status': 'complete', 'variant': 'libpace_g', 'elf_sha256': 'pace',
                    'profile_sha256': pace_hash, 'framework_sha256': framework_hash,
                    'sdk_revision': ppu, 'lifter_role': 'lifter-ppu-v212'}
            firmware = {'status': 'complete', 'image': identities['firmware'][0]}
            for name, module in (('spu-original', spu), ('pace-native', pace), ('firmware', firmware)):
                json_file(generated / name / 'provenance.json', module)
            binaries = []
            for image, directory in (('EBOOT', 'build'), ('mage_g', 'build-engine')):
                binary = root / directory / 'MagRecomp'
                binary.parent.mkdir()
                binary.write_bytes(image.encode())
                binaries.append(str(binary))
                good = {'target': TARGET, 'experimental': True, 'not_runtime_verified': True,
                        'image_name': image, 'binary_sha256': hashlib.sha256(binary.read_bytes()).hexdigest(),
                        'sdk_revision': runtime, 'sdk_role': LINK_ROLE, 'elf_sha256': profile['images'][image]['elf_sha256'],
                        'lift_provenance': lifts[image], 'spu_provenance': spu, 'pace_provenance': pace,
                        'firmware_provenance': firmware, 'framework': {'sha256': framework_hash}}
                if image == 'mage_g':
                    good['movie_playback'] = True
                    good = v212_recipe_fixture.recipe(root, good)
                json_file(binary.with_suffix('.receipt.json'), good)
            with (patch.object(native_v212, 'reviewed_identities', return_value=identities),
                  patch.object(native_build, '_verify_hash')):
                self.assertEqual(native_v212.validate_receipts(root, runtime, 'MagRecomp'), binaries)
                selected = v212_recipe_fixture.recipe(root, good, controls=True)
                config = {'host': 'linux-x86_64', 'game_controls': {'cargo': '/cargo', 'rustc': '/rustc'},
                          'build_options': {'game_controls': True}}
                json_file(binary.with_suffix('.receipt.json'), selected)
                self.assertEqual(native_v212.validate_receipts(root, runtime, 'MagRecomp', config=config), binaries)
                # The lab render adapter engine is built from, and its receipt binds, the render lift.
                lab_config = {**config, native_v212.RENDER_LAB: {'cargo': '/cargo', 'rustc': '/rustc'},
                              'build_options': {'game_controls': True, native_v212.RENDER_LAB: True}}
                json_file(binary.with_suffix('.receipt.json'),
                          v212_recipe_fixture.recipe(root, good, controls=True, render_lab=True))
                self.assertEqual(native_v212.validate_receipts(root, runtime, 'MagRecomp', config=lab_config), binaries)
                with self.assertRaisesRegex(InstallerError, 'output receipt'):
                    native_v212.validate_receipts(root, runtime, 'MagRecomp', config=config)
                json_file(binary.with_suffix('.receipt.json'), selected)
                with self.assertRaisesRegex(InstallerError, 'output receipt'):
                    native_v212.validate_receipts(root, runtime, 'MagRecomp', config=lab_config)
                json_file(binary.with_suffix('.receipt.json'), good)
                with self.assertRaisesRegex(InstallerError, 'output receipt'):
                    native_v212.validate_receipts(root, runtime, 'MagRecomp', config=config)
                for bad in ({'target': 'retail-v1.0'}, {'runtime_candidate': {'experimental': True}},
                            {'spu_provenance': {**spu, 'profile_sha256': 'foreign'}},
                            {'pace_provenance': {**pace, 'variant': 'libpacePrx_g'}},
                            {'framework': {'sha256': 'foreign'}}, {'movie_playback': False},
                            {'sdk_revision': v1_runtime}, {'sdk_role': 'runtime'}):
                    with self.subTest(bad=bad), self.assertRaisesRegex(InstallerError, 'output receipt'):
                        json_file(binary.with_suffix('.receipt.json'), {**good, **bad})
                        native_v212.validate_receipts(root, runtime, 'MagRecomp')
                no_capture = {key: value for key, value in lifts['mage_g'].items() if key != 'v212_movie_picture_hooks'}
                json_file(generated / 'mage_g/provenance.json', no_capture)
                json_file(binary.with_suffix('.receipt.json'), {**good, 'lift_provenance': no_capture})
                with self.assertRaisesRegex(InstallerError, 'movie picture'):
                    native_v212.validate_receipts(root, runtime, 'MagRecomp')

                json_file(generated / 'mage_g/provenance.json', lifts['mage_g'])
                json_file(binary.with_suffix('.receipt.json'), good)
                json_file(generated / 'spu-original/provenance.json', {**spu, 'sdk_revision': v1_runtime})
                with self.assertRaisesRegex(InstallerError, 'module receipts'):
                    native_v212.validate_receipts(root, runtime, 'MagRecomp')
