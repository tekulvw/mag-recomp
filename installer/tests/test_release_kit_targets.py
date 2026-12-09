"""Release kits follow the per-platform target table (Windows retail 2.12, macOS and Linux retail
1.0), and a tagged build refuses anything else unless deliberately allowed."""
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
EXPECTED = {'windows-x86_64': 'retail-v2.12', 'macos-arm64': 'retail-v1.0', 'linux-x86_64': 'retail-v1.0'}
DESCRIPTOR = {'sha256': '1' * 64, 'size': 20, 'format': 'tar.gz', 'max_expanded_size': 40, 'max_entries': 2}


def prepare_kits(base, target=None, hosts=HOSTS):
    """Run the real kit-preparation entry point per host, as the workflow does; only kit bytes are synthetic."""
    kits = []
    for host in hosts:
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
    def test_release_table_is_windows_212_and_v1_elsewhere(self):
        from mag_installer import player_build
        self.assertEqual(GUARD.RELEASE_TARGETS, EXPECTED)
        # The installer's platform defaults and the workflow's table are one decision.
        self.assertEqual(player_build.PLATFORM_RETAIL_TARGETS, GUARD.RELEASE_TARGETS)
        self.assertEqual(set(player_build.PLAYER_HOSTS), set(GUARD.RELEASE_TARGETS))
        for host in HOSTS:
            with self.subTest(host=host):
                self.assertEqual(player_build.platform_default_retail_target(host), EXPECTED[host])
                self.assertEqual(run_guard(['--print-release-target', host])[1].strip(), EXPECTED[host])

    def test_platform_default_kits_record_their_target_without_experimental_flags(self):
        with tempfile.TemporaryDirectory() as tmp:
            for kit, host in zip(prepare_kits(Path(tmp)), HOSTS):
                with self.subTest(kit=kit.name):
                    manifest = json.loads((kit / 'player-build.json').read_text())
                    self.assertEqual(manifest['host'], host)
                    self.assertEqual(manifest.get('retail_target', 'retail-v1.0'), EXPECTED[host])
                    self.assertNotIn('experimental', manifest)
                    if EXPECTED[host] == 'retail-v1.0':
                        # Byte-compatible with v1.0 kits earlier installers wrote.
                        self.assertNotIn('retail_target', manifest)
                    self.assertEqual(run_guard(['--print-target', kit])[1].strip(), EXPECTED[host])


class ReleaseKitTargetGuardTests(unittest.TestCase):
    def test_tagged_platform_default_build_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            kits = prepare_kits(Path(tmp))
            code, out, err = run_guard(['--tag', 'v0.17.0', *kits])
            self.assertEqual(code, 0, err)
            self.assertIn('host windows-x86_64, retail target retail-v2.12', out)
            self.assertEqual(out.count('retail target retail-v1.0'), 2)

    def test_tagged_build_with_one_target_everywhere_is_refused(self):
        for target, wrong in (('retail-v2.12', ('macos-arm64', 'linux-x86_64')), ('retail-v1.0', ('windows-x86_64',))):
            with self.subTest(target=target), tempfile.TemporaryDirectory() as tmp:
                kits = prepare_kits(Path(tmp), target)
                code, _out, err = run_guard(['--tag', 'v0.17.0', *kits])
                self.assertEqual(code, 1)
                self.assertIn('does not match the release target table', err)
                for host in HOSTS:
                    if host in wrong:
                        self.assertIn(f'kit-{host} ({host}) holds {target}', err)
                    else:
                        self.assertNotIn(f'kit-{host} ({host})', err)

    def test_one_resolved_kit_is_enough_to_refuse_whatever_was_requested(self):
        # The input string said nothing about targets: the check reads what each kit recorded.
        with tempfile.TemporaryDirectory() as tmp:
            kits = prepare_kits(Path(tmp))
            manifest = json.loads((kits[1] / 'player-build.json').read_text())
            manifest.update(retail_target='retail-v2.12')
            (kits[1] / 'player-build.json').write_text(json.dumps(manifest))
            code, _out, err = run_guard(['--tag', 'v0.17.0', *kits])
            self.assertEqual(code, 1)
            self.assertIn('kit-macos-arm64 (macos-arm64) holds retail-v2.12, not retail-v1.0', err)
            self.assertNotIn('kit-windows-x86_64', err)

    def test_tagged_build_must_cover_every_host_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            kits = prepare_kits(base, hosts=('windows-x86_64', 'macos-arm64'))
            code, _out, err = run_guard(['--tag', 'v0.17.0', *kits])
            self.assertEqual(code, 1)
            self.assertIn('no kit for linux-x86_64', err)
            extra = base / 'kit-windows-again'; extra.mkdir()
            (extra / 'player-build.json').write_bytes((kits[0] / 'player-build.json').read_bytes())
            code, _out, err = run_guard(['--tag', 'v0.17.0', *kits, *prepare_kits(base / 'linux', hosts=('linux-x86_64',)), extra])
            self.assertEqual(code, 1)
            self.assertIn('more than one kit for windows-x86_64', err)
            unknown = base / 'kit-unknown'; unknown.mkdir()
            (unknown / 'player-build.json').write_text(json.dumps({'schema_version': 1, 'host': 'freebsd-x86_64'}))
            code, _out, err = run_guard(['--tag', 'v0.17.0', *prepare_kits(base / 'all'), unknown])
            self.assertEqual(code, 1)
            self.assertIn('unknown host (freebsd-x86_64)', err)

    def test_untagged_preview_and_explicit_opt_in_pass(self):
        for target in ('retail-v2.12', 'retail-v1.0'):
            with self.subTest(target=target), tempfile.TemporaryDirectory() as tmp:
                kits = prepare_kits(Path(tmp), target)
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
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                GUARD.main(['--print-release-target', 'freebsd-x86_64'])


class WorkflowWiringTests(unittest.TestCase):
    def test_installers_workflow_prepares_the_table_and_runs_the_guard_on_every_kit(self):
        workflow = (INSTALLER.parent / '.github/workflows/installers.yml').read_text(encoding='utf-8')
        self.assertIn('.github/scripts/check_release_kit_targets.py --tag "$RELEASE_TAG"', workflow)
        self.assertIn('kit-windows-x86_64 kit-macos-arm64 kit-linux-x86_64', workflow)
        self.assertIn("RETAIL_TARGET: ${{ inputs.retail_target || 'platform-defaults' }}", workflow)
        # Platform defaults come from the guard's own table, and each kit is prepared for an explicit target.
        self.assertIn('check_release_kit_targets.py --print-release-target "$host"', workflow)
        self.assertIn('--host "$host" --target "$target"', workflow)
        # The 2.12 SDK roles are fetched whenever any kit holds retail 2.12, not only for an explicit input.
        self.assertIn("grep -q ' retail-v2.12$'", workflow)
        self.assertIn('--role lifter-ppu-v212 --role runtime-v212', workflow)
        self.assertNotIn('if [ "$RETAIL_TARGET" = retail-v2.12 ]', workflow)


class InstalledV1UpdateTests(unittest.TestCase):
    """An installed v1.0 MAG updates with a v1.0 kit, by hand and through the bound handoff; with a
    2.12 kit (the Windows release) it becomes a guided migration to 2.12. Real updater locks and
    target resolution; only the native build is synthetic."""
    def fixture(self, stack, root, host, kit_target):
        import sys
        from mag_installer import player_build, update as updating
        from test_update_handoff import REVISION
        from test_v212_migration import make_pair
        output = root / 'MAG'; output.mkdir()
        make_pair(output, host, '1.2.0', 'retail-v1.0')
        (output / 'home').mkdir(); (output / 'home/save').write_bytes(b'keep save')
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
        stack.enter_context(patch.object(player_build, 'locate_v212_inputs', return_value={}))
        calls = []
        def native_build(kit_root, source, destination, cache, **arguments):
            target = arguments.get('retail_target', 'retail-v1.0')
            # What install() checks first: the kit must hold the requested target.
            if player_build.bundled_retail_target(kit_root) != target:
                raise player_build.InstallerError(player_build.kit_target_message(
                    player_build.bundled_retail_target(kit_root), target))
            calls.append((target, source))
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
                        self.assertEqual(calls, [('retail-v1.0', root / 'game')])

    def test_212_kit_asks_an_installed_v1_for_the_prepared_212_files_first(self):
        from contextlib import ExitStack
        from mag_installer import player_build
        from mag_installer.model import InstallerError
        from test_update import digest_tree
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            root = Path(tmp).resolve()
            output, calls = self.fixture(stack, root, 'windows-x86_64', 'retail-v2.12')
            before = digest_tree(output)
            with self.assertRaisesRegex(InstallerError, 'moves your retail 1.0 MAG to retail 2.12') as caught:
                player_build.update(root, output, root / 'cache')
            for named in ('Prepare 2.12', 'BCUS98110', 'four patch PSARCs', 'RPCS3', 'Go back', 'Nothing was changed'):
                self.assertIn(named, str(caught.exception))
            self.assertEqual(calls, [])
            self.assertEqual(digest_tree(output), before)
            # An explicit v1.0 request names what this kit holds instead.
            with self.assertRaisesRegex(InstallerError, 'builds retail 2.12 only'):
                player_build.update(root, output, root / 'cache', retail_target='retail-v1.0')
            self.assertEqual(digest_tree(output), before)

    def test_212_kit_migrates_an_installed_v1_with_the_prepared_folder(self):
        from contextlib import ExitStack
        from mag_installer import player_build
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            root = Path(tmp).resolve()
            output, calls = self.fixture(stack, root, 'windows-x86_64', 'retail-v2.12')
            prepared = root / 'MAG-2.12-data'
            player_build.update(root, output, root / 'cache', source=prepared)
            self.assertEqual(calls, [('retail-v2.12', prepared)])
            self.assertEqual((output / 'home/save').read_bytes(), b'keep save')

    def test_v1_kit_refuses_an_installed_212(self):
        from contextlib import ExitStack
        from mag_installer import player_build
        from mag_installer.model import InstallerError
        from test_v212_migration import make_pair
        import shutil
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            root = Path(tmp).resolve()
            output, calls = self.fixture(stack, root, 'macos-arm64', 'retail-v1.0')
            shutil.rmtree(output); output.mkdir()
            make_pair(output, 'macos-arm64', '1.2.0', 'retail-v2.12')
            with self.assertRaisesRegex(InstallerError, 'built by the Windows installer'):
                player_build.update(root, output, root / 'cache', source=root / 'MAG-2.12-data')
            self.assertEqual(calls, [])


if __name__ == '__main__':
    unittest.main()
