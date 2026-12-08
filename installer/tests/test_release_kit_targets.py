"""Release kits default to retail v1.0 on every host, and a tagged build refuses any other target."""
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

INSTALLER = Path(__file__).resolve().parents[1]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


PREPARE = _load('prepare_player_kit_release_targets', INSTALLER / 'scripts/prepare_player_kit.py')
GUARD = _load('check_release_kit_targets', INSTALLER.parent / '.github/scripts/check_release_kit_targets.py')
HOSTS = ('windows-x86_64', 'macos-arm64', 'linux-x86_64')
DESCRIPTOR = {'sha256': '1' * 64, 'size': 20, 'format': 'tar.gz', 'max_expanded_size': 40, 'max_entries': 2}


def prepare_kits(base, target=None):
    """Run the real kit-preparation entry point per host, as the workflow does; only kit bytes are synthetic."""
    kits = []
    for host in HOSTS:
        root = base / f'installer-{host}'
        (root / 'release').mkdir(parents=True)
        with patch.object(PREPARE, 'pinned_sdks', return_value={}), \
             patch.object(PREPARE, 'prepare', return_value=DESCRIPTOR), \
             patch.object(PREPARE, 'reviewed_identities', return_value={}), \
             redirect_stdout(io.StringIO()):
            args = ['--root', str(root), '--source', str(root), '--host', host]
            if target is not None:
                args += ['--target', target]
            assert PREPARE.main(args) == 0
        kit = base / f'kit-{host}'
        kit.mkdir()
        (kit / 'player-build.json').write_bytes((root / 'release/player-build.json').read_bytes())
        kits.append(kit)
    return kits


def run_guard(args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = GUARD.main([str(arg) for arg in args])
    return code, out.getvalue(), err.getvalue()


class PlatformDefaultTargetTests(unittest.TestCase):
    def test_platform_defaults_are_v1_on_every_host(self):
        from mag_installer import player_build
        for host in HOSTS:
            with self.subTest(host=host):
                self.assertEqual(player_build.platform_default_retail_target(host), 'retail-v1.0')
        with tempfile.TemporaryDirectory() as tmp:
            kits = prepare_kits(Path(tmp))
            for kit in kits:
                with self.subTest(kit=kit.name):
                    manifest = json.loads((kit / 'player-build.json').read_text())
                    self.assertEqual(manifest.get('retail_target', 'retail-v1.0'), 'retail-v1.0')
                    self.assertNotIn('experimental', manifest)
                    self.assertEqual(run_guard(['--print-target', kit])[1].strip(), 'retail-v1.0')


class ReleaseKitTargetGuardTests(unittest.TestCase):
    def test_tagged_platform_default_build_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            kits = prepare_kits(Path(tmp))
            code, out, err = run_guard(['--tag', 'v0.17.0', *kits])
            self.assertEqual(code, 0, err)
            self.assertEqual(out.count('retail target retail-v1.0'), 3)

    def test_tagged_build_that_would_produce_212_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            kits = prepare_kits(Path(tmp), 'retail-v2.12')
            code, _out, err = run_guard(['--tag', 'v0.17.0', *kits])
            self.assertEqual(code, 1)
            self.assertIn('not retail-v1.0', err)
            for host in HOSTS:
                self.assertIn(f'kit-{host} (retail-v2.12)', err)

    def test_one_resolved_212_kit_is_enough_to_refuse_whatever_was_requested(self):
        # The input string said nothing about 2.12: the check reads what each kit recorded.
        with tempfile.TemporaryDirectory() as tmp:
            kits = prepare_kits(Path(tmp))
            manifest = json.loads((kits[0] / 'player-build.json').read_text())
            manifest.update(retail_target='retail-v2.12', experimental=True)
            (kits[0] / 'player-build.json').write_text(json.dumps(manifest))
            code, _out, err = run_guard(['--tag', 'v0.17.0', *kits])
            self.assertEqual(code, 1)
            self.assertIn('kit-windows-x86_64 (retail-v2.12)', err)
            self.assertNotIn('kit-macos-arm64', err)

    def test_untagged_preview_and_explicit_opt_in_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            kits = prepare_kits(Path(tmp), 'retail-v2.12')
            self.assertEqual(run_guard(['--tag', '', *kits])[0], 0)
            code, out, _err = run_guard(['--tag', 'v0.17.0', '--allow-preview-target', *kits])
            self.assertEqual(code, 0)
            self.assertIn('explicit opt-in', out)

    def test_missing_or_unrecognized_manifests_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            self.assertEqual(run_guard(['--tag', 'v0.17.0'])[0], 1)
            empty = base / 'empty'; empty.mkdir()
            self.assertEqual(run_guard(['--tag', '', empty])[0], 1)
            (empty / 'player-build.json').write_text(json.dumps({'schema_version': 2}))
            self.assertEqual(run_guard(['--tag', 'v0.17.0', empty])[0], 1)
            (empty / 'player-build.json').write_text(json.dumps({'schema_version': 1, 'retail_target': ['retail-v1.0']}))
            self.assertEqual(run_guard(['--tag', 'v0.17.0', empty])[0], 1)


class WorkflowWiringTests(unittest.TestCase):
    def test_installers_workflow_runs_the_guard_on_every_prepared_kit(self):
        workflow = (INSTALLER.parent / '.github/workflows/installers.yml').read_text(encoding='utf-8')
        self.assertIn('.github/scripts/check_release_kit_targets.py --tag "$RELEASE_TAG"', workflow)
        self.assertIn('kit-windows-x86_64 kit-macos-arm64 kit-linux-x86_64', workflow)
        self.assertIn("RETAIL_TARGET: ${{ inputs.retail_target || 'platform-defaults' }}", workflow)
        self.assertNotIn('Windows 2.12', workflow)


class RetailV1UpdateTests(unittest.TestCase):
    """An installed v1.0 MAG updates with a v1.0 kit, by hand and through the bound handoff;
    a 2.12 kit never takes it over unasked. Real updater locks and target resolution; only the
    native build is synthetic."""
    def fixture(self, stack, root, host, kit_target):
        import sys
        from mag_installer import player_build, update as updating
        from test_update_handoff import REVISION
        from test_v212_migration import make_pair
        output = root / 'MAG'; output.mkdir()
        make_pair(output, host, '1.2.0', 'retail-v1.0')
        manifest = {'schema_version': 1, 'host': host, 'kit': {'retail_target': kit_target} if kit_target else {}}
        if kit_target:
            manifest['retail_target'] = kit_target
        stack.enter_context(patch.object(player_build, '_manifest', return_value=manifest))
        stack.enter_context(patch.object(player_build, 'host_key', return_value=host))
        stack.enter_context(patch.object(player_build, 'readiness', return_value={'ready': True}))
        stack.enter_context(patch.object(player_build, 'installer_provenance', return_value={
            'kind': 'release', 'version': 'v1.3.0', 'source_revision': REVISION,
            'source_repository': player_build.UPDATE_REPOSITORY}))
        stack.enter_context(patch.object(sys, 'frozen', True, create=True))
        stack.enter_context(patch.object(updating, 'running_reason', return_value=None))
        stack.enter_context(patch.object(player_build, 'update_plan', return_value={
            'options': {}, 'remembered': {}, 'from_version': '1.2.0', 'to_version': '1.3.0'}))
        stack.enter_context(patch.object(player_build, '_resolve_update_inputs',
                                         return_value=(root / 'game', root / 'firmware/libsre.prx')))
        calls = []
        def native_build(kit_root, source, destination, cache, **arguments):
            target = arguments.get('retail_target', 'retail-v1.0')
            # What install() checks before building: the kit must match the requested target.
            player_build.validate_target_kit(manifest['kit'], kit_root, target)
            calls.append(target)
            return destination
        stack.enter_context(patch.object(player_build, 'install', side_effect=native_build))
        return output, calls

    def test_installed_v1_updates_with_v1_kit_by_hand_and_through_the_handoff(self):
        from contextlib import ExitStack
        from mag_installer import player_build, update_handoff
        from test_update_handoff import REVISION
        for host in HOSTS:
            for kit_target in (None, 'retail-v1.0'):
                for mode in ('normal', 'bound'):
                    with self.subTest(host=host, kit=kit_target, mode=mode), \
                         tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
                        root = Path(tmp).resolve()
                        output, calls = self.fixture(stack, root, host, kit_target)
                        if mode == 'bound':
                            with patch.object(update_handoff, '_safe_supervisor'), \
                                 patch.object(update_handoff, '_record_result', return_value=True):
                                update_handoff.run(root, output, root / 'cache', from_version='1.2.0',
                                                   expect_version='v1.3.0', expect_source=REVISION)
                        else:
                            player_build.update(root, output, root / 'cache')
                        self.assertEqual(calls, ['retail-v1.0'])

    def test_212_kit_never_takes_over_an_installed_v1_without_an_explicit_choice(self):
        from contextlib import ExitStack
        from mag_installer import player_build
        from mag_installer.model import InstallerError
        from test_update import digest_tree
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            root = Path(tmp).resolve()
            output, calls = self.fixture(stack, root, 'windows-x86_64', 'retail-v2.12')
            before = digest_tree(output)
            with self.assertRaisesRegex(InstallerError, 'unless 2.12 is chosen explicitly'):
                player_build.update(root, output, root / 'cache')
            self.assertEqual(calls, [])
            self.assertEqual(digest_tree(output), before)


if __name__ == '__main__':
    unittest.main()
