"""The lab-only 2.12 render adapter option of the installer recipe (docs/render-frontend/retail-v2.12.md,
"Lab build"): off, nothing changes; on, the recipe prepares, fetches, configures and validates exactly the
lab engine, and no release kit can carry it. Every input here is synthetic."""
import copy
import io
import json
import os
from pathlib import Path
import re
import shutil
import tarfile
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from mag_installer import native_build, native_recipe, native_v212, player_build
from mag_installer.model import InstallerError
from mag_installer.safety import Cancellation
import test_native_recipe as fixtures
import v212_recipe_fixture

TARGET = 'retail-v2.12'
ROOT = Path(__file__).resolve().parents[2]
LAB = native_v212.RENDER_LAB
TOOLS = {'cargo': '/managed/cargo', 'rustc': '/managed/rustc'}
FFMPEG = {'include': '/headers', **{k: f'/{k}' for k in ('avcodec', 'avformat', 'avutil', 'swscale')}}
BASE = {'retail_target': TARGET, 'python': 'python', 'cmake': 'cmake', 'ninja': 'ninja', 'ffmpeg': FFMPEG}
HOSTS = ({'host': 'linux-x86_64', 'linux_toolchain': {'cc': '/cc', 'cxx': '/cxx'}},
         {'msvc': {'clang_cl': 'clang-cl'}, 'managed_prefix': '/deps'}, {'host': 'macos-arm64'})
CONTROLS = {'game_controls': TOOLS, 'build_options': {'game_controls': True, 'voice': False}}


def lab(config):
    """The same recipe with the lab option on."""
    options = {**config.get('build_options', {}), LAB: True}
    return {**config, LAB: dict(TOOLS), 'build_options': options}


def plan(config):
    return {step['id']: step['argv'] for step in native_recipe.build_plan(config, ROOT)}


def generated(name):
    return ROOT / 'generated/retail-v2.12' / name


class RecipeTests(unittest.TestCase):
    def test_off_the_recipe_has_no_lab_stage_argument_or_lift(self):
        for host in HOSTS:
            for controls in ({}, CONTROLS):
                config = {**BASE, **host, **controls}
                with self.subTest(host=host, controls=bool(controls)):
                    steps = plan(config)
                    self.assertNotIn('prepare-render-hooks', steps)
                    self.assertNotIn('fetch-render-crates', steps)
                    text = json.dumps(steps)
                    for marker in ('MAG_RENDER', 'MAG_V212_RENDER_ADAPTER_LAB', 'mage_g-render', 'v212_render_hooks',
                                   'mag-render', 'candidate-seams'):
                        self.assertNotIn(marker, text)
                    expected = generated('mage_g-controls' if controls else 'mage_g')
                    self.assertEqual(native_v212.lift_directory(ROOT, 'mage_g', config), expected)
                    # An explicit false build option is the same recipe.
                    explicit = {**config, 'build_options': {**config.get('build_options', {}), LAB: False}}
                    self.assertEqual(plan(explicit), steps)

    def test_on_the_recipe_adds_only_the_lab_stages_and_engine_arguments(self):
        for host in HOSTS:
            for controls in ({}, CONTROLS):
                config = {**BASE, **host, **controls}
                cmake_path = Path.as_posix if 'msvc' in host else str
                with self.subTest(host=host, controls=bool(controls)):
                    native_v212.validate_options(lab(config))
                    off, on = plan(config), plan(lab(config))
                    order = list(on)
                    base = generated('mage_g-controls' if controls else 'mage_g')
                    # After the engine lift and the controls preparation, before the SPU preparation.
                    after = 'prepare-controls-hooks' if controls else 'lift-engine'
                    self.assertEqual(order[order.index(after) + 1], 'prepare-render-hooks')
                    self.assertEqual(on['prepare-render-hooks'][1:], [
                        str(ROOT / 'tools/v212_render_hooks.py'), '--base', str(base),
                        '--output', str(generated('mage_g-render')), '--candidate-seams',
                        '--stage', 'configuration', '--stage', 'shadow-view',
                        '--stage', 'update-loop', '--stage', 'cohort'])
                    # The locked crates are fetched once, before the first configure; CMake builds offline.
                    self.assertEqual(order[order.index('configure-launcher') - 1], 'fetch-render-crates')
                    self.assertEqual(on['fetch-render-crates'], [
                        '/managed/cargo', 'fetch', '--manifest-path',
                        str(ROOT / 'crates/mag-render-adapter-link/Cargo.toml'), '--locked'])
                    self.assertEqual([name for name in order if name not in ('prepare-render-hooks', 'fetch-render-crates')],
                                     list(off))
                    engine = on['configure-engine']
                    added = ['-DMAG_V212_RENDER_ADAPTER_LAB=ON', '-DMAG_RENDER_FRONTEND_RUST=ON',
                             '-DMAG_RENDER_FRONTEND_NATIVE=ON', '-DMAG_RENDER_ADAPTER=ON',
                             '-DMAG_RENDER_ADAPTER_SHADOW_VIEW=ON', '-DMAG_RENDER_ADAPTER_COHORT=ON',
                             '-DMAG_RENDER_CARGO=/managed/cargo', '-DMAG_RENDER_RUSTC=/managed/rustc']
                    self.assertEqual(engine[-len(added):], added)
                    recomp = lambda name: '-DRECOMP_DIR=' + cmake_path(generated(name))
                    self.assertEqual(engine[:-len(added)], [recomp('mage_g-render') if arg == recomp(base.name) else arg
                                                            for arg in off['configure-engine']])
                    self.assertFalse(any('UI_HANDOFF' in arg for argv in on.values() for arg in argv))
                    for name in off:
                        if name != 'configure-engine':
                            self.assertEqual(on[name], off[name])
                    if 'msvc' in host:
                        # The Windows frontend borrows the runtime's Vulkan device and headers.
                        self.assertIn('-DPS3RECOMP_RSX_VULKAN=ON', engine)
                        self.assertIn('-DPS3RECOMP_VULKAN_INCLUDE_DIR=/deps/include', engine)
                    self.assertEqual(native_v212.lift_directory(ROOT, 'mage_g', lab(config)), generated('mage_g-render'))
                    self.assertEqual(native_v212.lift_directory(ROOT, 'EBOOT', lab(config)), generated('EBOOT'))

    def test_hook_stages_are_the_tools_own_and_exclude_the_ui_handoff(self):
        from tools import v212_render_hooks
        stages = v212_render_hooks.select(native_v212.RENDER_STAGES, candidates=True)
        self.assertEqual([stage.NAME for stage in stages], list(native_v212.RENDER_STAGES))
        self.assertNotIn('ui-handoff', native_v212.RENDER_STAGES)
        self.assertTrue(all(stage.applied_candidates() is not None for stage in stages))
        # The installer reads the tool's identity from literal tables: they must stay literal.
        table = native_v212._literals(ROOT / native_v212.RENDER_TOOL,
                                      {'SCHEMA_VERSION', 'TARGET', 'ELF_SHA256', 'LIFTER_REVISION', 'KEY', 'tool_files'})
        self.assertEqual(table, {'SCHEMA_VERSION': v212_render_hooks.SCHEMA_VERSION, 'TARGET': TARGET,
                                 'ELF_SHA256': v212_render_hooks.ELF_SHA256, 'KEY': native_v212.RENDER_REVIEW,
                                 'LIFTER_REVISION': v212_render_hooks.LIFTER_REVISION,
                                 'tool_files': v212_render_hooks.tool_files()})
        # CMake hashes the same 2.12 tool set (cmake/MagRenderAdapter.cmake).
        adapter = (ROOT / 'cmake/MagRenderAdapter.cmake').read_text()
        listed = re.search(r'set\(_tools ((?:tools/\S+\s*)+)\)', adapter)[1].split()
        self.assertEqual(sorted(listed), sorted(v212_render_hooks.tool_files()))

    def test_receipt_table_matches_what_cmake_records(self):
        variables = {'_root': '', '_crate': 'crates/mag-render-native/', '_build_crate': native_v212.RENDER_LINK_CRATE + '/',
                     '_bridges': 'src/render_adapter/', 'CMAKE_CURRENT_FUNCTION_LIST_DIR': 'cmake/'}
        recorded = {}
        for name in ('MagRender.cmake', 'MagRenderAdapter.cmake'):
            text = (ROOT / 'cmake' / name).read_text()
            for entry, variable, rest in re.findall(r'"((?:rust-render|render-adapter)-[a-z-]+)=\$\{(\w+)\}([^"]*)"', text):
                if variable in variables:
                    recorded[entry] = (variables[variable] + rest.lstrip('/')).rstrip('/')
        self.assertEqual(recorded, native_v212.RENDER_RECEIPT)
        for relative in (*native_v212.RENDER_RECEIPT.values(), *native_v212.RENDER_SOURCES):
            self.assertTrue((ROOT / relative).exists(), relative)

    def test_option_is_refused_without_its_parts_on_v1_and_without_windows_vulkan_headers(self):
        native_v212.validate_options(lab({**BASE, 'host': 'macos-arm64'}))
        for broken in ({**BASE, LAB: TOOLS}, {**BASE, 'build_options': {LAB: True}},
                       {**BASE, LAB: {'cargo': '/cargo'}, 'build_options': {LAB: True}},
                       {**lab(BASE), 'build_options': {LAB: 'yes'}},
                       {**lab(BASE), 'native_graphics': True},
                       lab({**BASE, 'msvc': {'clang_cl': 'clang-cl'}})):
            with self.subTest(config=broken), self.assertRaises(InstallerError):
                native_v212.validate_options(broken)
        v1 = {key: value for key, value in lab({**BASE, 'host': 'macos-arm64'}).items() if key != 'retail_target'}
        with self.assertRaisesRegex(InstallerError, 'retail-v2.12'):
            native_recipe.build_plan(v1, ROOT)
        with self.assertRaisesRegex(InstallerError, 'retail-v2.12'):
            native_recipe.validate_source_tree(ROOT, 'retail-v1.0', render_lab=True)

    def test_load_config_accepts_the_option_for_2_12_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            raw = fixtures.NativeRecipeTests().config(root)
            for name in ('cargo', 'rustc'):
                path = root / name
                path.write_text('#!/bin/sh\n')
                path.chmod(0o755)
            tools = {'cargo': 'cargo', 'rustc': 'rustc'}
            path = root / 'native.json'
            path.write_text(json.dumps({**raw, LAB: tools, 'build_options': {LAB: True}}))
            with self.assertRaises(InstallerError):
                native_recipe.load_config(path)   # retail v1.0
            path.write_text(json.dumps({**raw, 'build_options': {LAB: True}}))
            with self.assertRaisesRegex(InstallerError, 'retail-v2.12'):
                native_recipe.load_config(path)
            raw.pop('disc_root')
            (root / 'installation').mkdir()
            (root / 'pace').write_bytes(b'fixture')
            raw.update(retail_target=TARGET, installation='installation', pace_prx='pace')
            raw['sdks'] = {role: raw['sdks'][role] for role in ('runtime', 'lifter-spu', 'lifter-ppu')}
            raw['sdks'].update({role: raw['sdks']['runtime'] for role in ('lifter-ppu-v212', 'runtime-v212')})
            path.write_text(json.dumps({**raw, LAB: tools, 'build_options': {LAB: True}}))
            config = native_recipe.load_config(path)
            self.assertEqual(config[LAB], {name: str(root / name) for name in ('cargo', 'rustc')})
            self.assertIs(config['build_options'][LAB], True)
            for broken in ({LAB: tools}, {'build_options': {LAB: True}}, {LAB: {**tools, 'extra': 'x'},
                                                                           'build_options': {LAB: True}}):
                path.write_text(json.dumps({**raw, **broken}))
                with self.subTest(broken=broken), self.assertRaises(InstallerError):
                    native_recipe.load_config(path)


class StagingTests(unittest.TestCase):
    def test_lab_staging_adds_exactly_the_frontend_crates_and_shaders(self):
        off = {path.relative_to(ROOT).as_posix() for path in native_build._source_files(ROOT, Cancellation())}
        on = {path.relative_to(ROOT).as_posix() for path in native_build._source_files(ROOT, Cancellation(), True)}
        self.assertTrue(off < on)
        self.assertFalse(any(name.startswith(('crates/mag-render', 'shaders/')) for name in off))
        added = on - off
        self.assertTrue(all(name.startswith(('crates/mag-render', 'shaders/')) for name in added))
        for name in native_v212.RENDER_CRATES:
            self.assertIn(f'crates/{name}/Cargo.toml', added)
        self.assertIn('crates/mag-render-adapter-link/Cargo.lock', added)
        self.assertIn('shaders/render_frontend/scene_vertex.wgsl', added)
        self.assertFalse(any('/target/' in name for name in added))
        # The hook tools, CMake modules and bridges are already in the default allowlist.
        for name in native_v212.RENDER_SOURCES:
            self.assertIn(name, on)
            if not name.startswith(('crates/', 'shaders/')):
                self.assertIn(name, off)

    def test_lab_source_tree_validation_needs_every_lab_source(self):
        pins = native_recipe.framework_pins(ROOT, TARGET)
        native_v212.validate_source_tree(ROOT, pins)
        native_v212.validate_source_tree(ROOT, pins, render_lab=True)
        real = native_v212.contained
        for missing in ('tools/anim_post_list_wait_hooks.py', 'src/mag_anim_post_list_wait.cpp',
                        'tools/v212_wide_hooks.py', 'src/v212_wide_view.h',
                        'src/v212_wide_view.cpp', 'src/v212_wide_window.cpp',
                        'tools/v212_fov_hooks.py', 'src/mag_field_of_view.h', 'src/mag_edge_smoothing.h',
                        'src/v212_field_of_view.h', 'src/v212_field_of_view.cpp',
                        'tools/v212_render_hooks.py', 'tools/render_hooks/cohort.py'):
            with self.subTest(missing=missing), patch.object(native_v212, 'contained',
                    lambda root, name: real(root, name + '.absent' if name == missing else name)):
                with self.assertRaisesRegex(InstallerError, 'native source tree is incomplete'):
                    native_v212.validate_source_tree(ROOT, pins)
        for missing in ('crates/mag-render-adapter-link/Cargo.lock',
                        'src/render_adapter/mag_render_cohort_bridge.cpp', 'shaders/render_frontend/scene_fragment.wgsl'):
            def contained(root, name, missing=missing):
                return real(root, name + '.absent' if name == missing else name)
            with self.subTest(missing=missing), patch.object(native_v212, 'contained', contained):
                native_v212.validate_source_tree(ROOT, pins)   # off: not needed
                with self.assertRaisesRegex(InstallerError, 'lab source tree is incomplete: missing ' + re.escape(missing)):
                    native_v212.validate_source_tree(ROOT, pins, render_lab=True)

    def test_environment_gains_a_private_cargo_home_only_with_the_option(self):
        home = Path('/tmp/build-home')
        config = {'python': '/t/python', 'cmake': '/t/cmake', 'ninja': '/t/ninja', 'git': '/t/git'}
        off = native_build._environment(config, home)
        on = native_build._environment({**config, LAB: {'cargo': '/rust/cargo/bin/cargo', 'rustc': '/rust/bin/rustc'}}, home)
        self.assertNotIn('CARGO_HOME', off)
        self.assertEqual(on.pop('CARGO_HOME'), str(home / 'cargo'))
        self.assertEqual(Path(on.pop('PATH').split(os.pathsep)[0]), Path('/rust/bin'))
        off.pop('PATH')
        self.assertEqual(on, off)


@unittest.skipIf(os.name == 'nt', 'kit preparation is a POSIX maintainer step (CI prepares kits on Linux)')
class KitTests(unittest.TestCase):
    def test_lab_kit_carries_the_lab_sources_and_says_so(self):
        import test_native_kit
        from mag_installer import native_kit
        helper = test_native_kit.NativeKitTests()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            source, sdks = helper.fixture(root)
            for relative in ('crates/mag-render-native/Cargo.toml', 'shaders/render_frontend/scene_vertex.wgsl'):
                (source / relative).parent.mkdir(parents=True, exist_ok=True)
                (source / relative).write_text('public source\n')
            pins = {role: {'commit': record['revision'], 'tag': 'fixture'} for role, record in sdks.items()}
            kits = {}
            for name, options in (('off', {}), ('on', {'render_lab': True})):
                with patch('mag_installer.native_kit.validate_source_tree', return_value=pins) as checked:
                    native_kit.prepare(source, sdks, root / f'{name}.tar.gz', retail_target=TARGET, **options)
                self.assertEqual(checked.call_args.kwargs.get('render_lab', False), bool(options))
                with tarfile.open(root / f'{name}.tar.gz') as archive:
                    kits[name] = json.load(archive.extractfile('KIT.json'))
            self.assertNotIn(LAB, kits['off'])
            self.assertIs(kits['on'][LAB], True)
            paths = {name: {item['path'] for item in kit['source_inventory']} for name, kit in kits.items()}
            self.assertEqual(paths['on'] - paths['off'], {'crates/mag-render-native/Cargo.toml',
                                                          'shaders/render_frontend/scene_vertex.wgsl'})
            with self.assertRaisesRegex(InstallerError, 'retail-v2.12'):
                native_kit.prepare(source, sdks, root / 'v1.tar.gz', render_lab=True)

    def test_copied_lab_kit_source_passes_the_lab_source_preflight(self):
        from mag_installer import native_kit
        with tempfile.TemporaryDirectory() as temporary:
            for render_lab in (False, True):
                snapshot = Path(temporary).resolve() / f'source-{render_lab}'
                for path in native_kit._source_files(ROOT, Cancellation(), render_lab):
                    copied = snapshot / path.relative_to(ROOT)
                    copied.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(path, copied)
                native_recipe.validate_source_tree(snapshot, TARGET)
                if render_lab:
                    native_recipe.validate_source_tree(snapshot, TARGET, render_lab=True)
                else:
                    with self.assertRaisesRegex(InstallerError, 'lab source tree'):
                        native_recipe.validate_source_tree(snapshot, TARGET, render_lab=True)


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        from tools.v212_controls_hooks import ELF_SHA256, LIFTER_REVISION
        self.engine = {'image_name': 'mage_g', 'elf_sha256': ELF_SHA256,
                       'lift_provenance': {'target': TARGET, 'elf_sha256': ELF_SHA256,
                                           'sdk_revision': LIFTER_REVISION, 'lifter_role': 'lifter-ppu-v212'}}

    def receipt(self, root, controls):
        record = v212_recipe_fixture.recipe(root, self.engine, controls, render_lab=True)
        config = lab({'host': 'linux-x86_64', **(CONTROLS if controls else {})})
        return record, config

    def test_lab_engine_receipt_is_accepted_with_and_without_controls(self):
        for controls in (False, True):
            with self.subTest(controls=controls), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                record, config = self.receipt(root, controls)
                native_v212.validate_recipe_receipt(root, record, config)
                review = record['lift_provenance'][native_v212.RENDER_REVIEW]
                self.assertEqual(review['base_hooks'], ['v212_controls_hooks'] if controls else [])
                self.assertTrue(review['candidate_seams'])

    def test_the_root_cause_a_lab_receipt_against_the_controls_or_plain_lift(self):
        # The engine's receipt binds the lift it was built from (RECOMP_DIR, mage_g-render). Selected
        # without the option, the recipe compares it with mage_g or mage_g-controls and refuses it.
        for controls in (False, True):
            with self.subTest(controls=controls), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                record, config = self.receipt(root, controls)
                plain = {key: value for key, value in config.items() if key != LAB}
                plain['build_options'] = {key: value for key, value in config['build_options'].items() if key != LAB}
                with self.assertRaisesRegex(InstallerError, 'selected engine lift'):
                    native_v212.validate_recipe_receipt(root, record, plain)
                # Even pointed at the render lift, a recipe without the option refuses a render engine.
                with patch.object(native_v212, 'lift_directory', return_value=root / 'generated/retail-v2.12/mage_g-render'), \
                        self.assertRaisesRegex(InstallerError, 'render adapter'):
                    native_v212.validate_recipe_receipt(root, record, plain)

    def test_lab_recipe_refuses_a_plain_engine_and_mismatched_reviews(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            record, config = self.receipt(root, True)
            prepared = root / 'generated/retail-v2.12/mage_g-render/provenance.json'
            controls_lift = json.loads((root / 'generated/retail-v2.12/mage_g-controls/provenance.json').read_text())
            with self.assertRaisesRegex(InstallerError, 'selected engine lift'):
                native_v212.validate_recipe_receipt(root, {**record, 'lift_provenance': controls_lift}, config)
            for field, value in (('tools', {}), ('base_provenance_sha256', 'stale'), ('stages', ['configuration']),
                                 ('candidate_seams', {}), ('base_hooks', []), ('lifter_revision', 'stale'),
                                 ('changed_outputs', ['ppu_recomp_000.cpp']), ('schema_version', 2),
                                 ('functions', {}), ('extra', True)):
                broken = copy.deepcopy(record)
                broken['lift_provenance'][native_v212.RENDER_REVIEW][field] = value
                prepared.write_text(json.dumps(broken['lift_provenance']))
                with self.subTest(field=field), self.assertRaisesRegex(InstallerError, 'render hook review'):
                    native_v212.validate_recipe_receipt(root, broken, config)
            # A carried base field that differs from the recipe's base lift.
            broken = copy.deepcopy(record)
            broken['lift_provenance']['v212_controls_hooks']['meaning'] = 'other'
            prepared.write_text(json.dumps(broken['lift_provenance']))
            with self.assertRaisesRegex(InstallerError, 'render hook review'):
                native_v212.validate_recipe_receipt(root, broken, config)
            prepared.write_text(json.dumps(record['lift_provenance']))
            native_v212.validate_recipe_receipt(root, record, config)
            # A hook tool changed after the build.
            tool = root / 'tools/render_hooks/cohort.py'
            original = tool.read_bytes()
            tool.write_bytes(original + b'# changed\n')
            with self.assertRaisesRegex(InstallerError, 'render hook review'):
                native_v212.validate_recipe_receipt(root, record, config)
            tool.write_bytes(original)

    def test_lab_recipe_binds_exactly_the_frontend_and_adapter_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            record, config = self.receipt(root, False)
            for name in ('rust-render-adapter-link-lock', 'render-adapter-bridges', 'render-adapter-hooks-v212_render_hooks',
                         'rust-render-native-sources'):
                broken = copy.deepcopy(record)
                del broken['extensions'][name]
                with self.subTest(missing=name), self.assertRaisesRegex(InstallerError, 'render source capability.*' + name):
                    native_v212.validate_recipe_receipt(root, broken, config)
            extra = copy.deepcopy(record)
            extra['extensions']['rust-render-other'] = {'sha256': 'c' * 64}
            with self.assertRaisesRegex(InstallerError, 'rust-render-other'):
                native_v212.validate_recipe_receipt(root, extra, config)
            for library in (None, {'sha256': 'short'}):
                broken = copy.deepcopy(record)
                if library is None:
                    del broken['extensions']['rust-render-library']
                else:
                    broken['extensions']['rust-render-library'] = library
                with self.subTest(library=library), self.assertRaisesRegex(InstallerError, 'built Rust library'):
                    native_v212.validate_recipe_receipt(root, broken, config)
            (root / 'crates/mag-render-adapter-link/Cargo.lock').write_text('changed after build\n')
            with self.assertRaisesRegex(InstallerError, 'rust-render-adapter-link-lock'):
                native_v212.validate_recipe_receipt(root, record, config)

    def test_launcher_and_plain_recipes_refuse_render_receipts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            plain = v212_recipe_fixture.recipe(root, self.engine)
            native_v212.validate_recipe_receipt(root, plain, {})
            entries = copy.deepcopy(plain)
            entries['extensions'] = {'rust-render-library': {'sha256': 'b' * 64}}
            with self.assertRaisesRegex(InstallerError, 'render adapter'):
                native_v212.validate_recipe_receipt(root, entries, {})
            launcher = {'image_name': 'EBOOT', 'lift_provenance': {},
                        'extensions': {'render-adapter-bridges': {'files': {}}}}
            with self.assertRaisesRegex(InstallerError, 'launcher'):
                native_v212.validate_recipe_receipt(root, launcher, lab({'host': 'linux-x86_64'}))


class PlayerTests(unittest.TestCase):
    def test_environment_switch_is_2_12_only_and_refused_by_release_installers(self):
        enabled = player_build.render_adapter_lab_enabled
        preview = {'kind': 'preview', 'source_repository': player_build.UPDATE_REPOSITORY}
        release = {'kind': 'release', 'source_repository': player_build.UPDATE_REPOSITORY}
        for value in ('', '0'):
            self.assertFalse(enabled({'MAG_V212_RENDER_ADAPTER_LAB': value}, True, release))
            self.assertFalse(enabled({'MAG_V212_RENDER_ADAPTER_LAB': value}, False, release))
        self.assertFalse(enabled({}, True, release))
        self.assertTrue(enabled({'MAG_V212_RENDER_ADAPTER_LAB': '1'}, True, preview))
        for environ, v212, provenance, message in (
                ({'MAG_V212_RENDER_ADAPTER_LAB': 'yes'}, True, preview, '0 or 1'),
                ({'MAG_V212_RENDER_ADAPTER_LAB': '1'}, False, preview, 'retail 2.12'),
                ({'MAG_V212_RENDER_ADAPTER_LAB': '1'}, True, release, 'release installer')):
            with self.subTest(environ=environ, v212=v212), self.assertRaisesRegex(InstallerError, message):
                enabled(environ, v212, provenance)


class ReleaseKitTests(unittest.TestCase):
    def test_lab_kit_is_2_12_only_and_never_passes_a_tagged_build(self):
        import test_release_kit_targets as release
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            kits = release.prepare_kits(base / 'release')
            lab_root = base / 'lab/installer-windows-x86_64'
            (lab_root / 'release').mkdir(parents=True)
            with patch.object(release.PREPARE, 'pinned_sdks', return_value={}), \
                    patch.object(release.PREPARE, 'prepare', return_value=release.DESCRIPTOR) as prepared, \
                    patch.object(release.PREPARE, 'reviewed_identities', return_value={}), \
                    redirect_stdout(io.StringIO()):
                self.assertEqual(release.PREPARE.main(['--root', str(lab_root), '--source', str(lab_root),
                                                       '--host', 'windows-x86_64', '--v212-render-adapter-lab']), 0)
            self.assertIs(prepared.call_args.kwargs['render_lab'], True)
            manifest = json.loads((lab_root / 'release/player-build.json').read_text())
            self.assertEqual((manifest['retail_target'], manifest[LAB]), (TARGET, True))
            for host in ('macos-arm64', 'linux-x86_64'):
                with redirect_stderr(io.StringIO()):
                    self.assertEqual(release.PREPARE.main(['--root', str(lab_root), '--source', str(lab_root),
                                                           '--host', host, '--v212-render-adapter-lab']), 2)
            lab_kit = base / 'kit-lab'
            lab_kit.mkdir()
            (lab_kit / 'player-build.json').write_bytes((lab_root / 'release/player-build.json').read_bytes())
            # The release kits pass; the lab kit in place of the Windows one never does, opt-in or not.
            self.assertEqual(release.run_guard(['--tag', 'v9.9.9', *kits])[0], 0)
            mixed = [lab_kit if 'windows' in kit.name else kit for kit in kits]
            for opt_in in ([], ['--allow-preview-target']):
                code, _, err = release.run_guard(['--tag', 'v9.9.9', *opt_in, *mixed])
                self.assertEqual(code, 1)
                self.assertIn('lab kits', err)
            # Untagged builds only report it.
            code, out, _ = release.run_guard(mixed)
            self.assertEqual(code, 0)
            self.assertIn('lab kit: v212_render_adapter_lab', out)


if __name__ == '__main__':
    unittest.main()
