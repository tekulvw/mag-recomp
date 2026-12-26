"""Synthetic target runtime authority, separate from legacy generation pins."""
import copy
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tools import prepare_inputs as inputs, provenance, fetch_ps3recomp as fetcher

ROOT = Path(__file__).resolve().parents[1]
REVIEWED = '4bb72dcf3812d1d5051a922e48f91c44a1fd5ab8'
LEGACY = '1ae24611f6f8c54075f7c43dc76cac616dafe663'
PPU_LIFTER_V212 = 'e01945ed11bb63989066e0be9e711b4d33621013'


class TargetRuntimeSelectionTests(unittest.TestCase):
    def setUp(self):
        self.framework = json.loads((ROOT / 'profiles/framework.json').read_text())

    def test_runtime_roles_are_closed_and_generation_pins_are_unchanged(self):
        select = getattr(inputs, 'runtime_pin', None)
        self.assertIsNotNone(select, 'Central target runtime selection is missing')
        self.assertEqual(select(self.framework)[0], 'runtime')
        self.assertEqual(select(self.framework)[1]['commit'], LEGACY)
        role, pin = select(self.framework, 'retail-v2.12')
        self.assertEqual(role, 'runtime-v212')
        self.assertEqual(pin, dict(commit=REVIEWED, path='local/ps3recomp-runtime-v212', optional=True))
        for name in ('allowed_runtime_revisions', 'strict_runtime_revisions', 'strict_hle_runtime_revisions'):
            self.assertEqual(self.framework[name], [LEGACY])
        self.assertEqual(self.framework['ps3recomp']['lifter-ppu-v212']['commit'], PPU_LIFTER_V212)
        self.assertEqual(self.framework['ps3recomp']['lifter-spu']['commit'],
                         '5244db92669b54831c6d3ebb7a96d58c4dbfa6df')
        self.assertEqual(self.framework['ps3recomp']['lifter-ppu']['commit'],
                         'dfa7073d2e164aec6890866c4951d8dedc28619d')
        self.assertEqual(inputs.strict_runtime_revisions(self.framework), {LEGACY})
        self.assertEqual(inputs.strict_runtime_revisions(self.framework, 'retail-v2.12'), {REVIEWED})

    def test_default_fetch_retains_exact_original_four_roles(self):
        with patch('sys.argv', ['fetch_ps3recomp.py']), \
             patch('tools.fetch_ps3recomp.load_framework', return_value=(self.framework, ROOT / 'profiles/framework.json')), \
             patch('tools.fetch_ps3recomp.fetch', side_effect=lambda root, url, role, pin: root / pin['path']) as mocked:
            fetcher.main()
        self.assertEqual([c.args[2] for c in mocked.call_args_list],
                         ['runtime', 'lifter-spu', 'lifter-ppu', 'spu-programs'])

    def test_unknown_target_and_missing_or_malformed_selected_role_do_not_fallback(self):
        select = getattr(inputs, 'runtime_pin', None)
        self.assertIsNotNone(select, 'Central target runtime selection is missing')
        with self.assertRaises(ValueError): select(self.framework, 'retail-v9.99')
        for target, role in [('retail-v1.0', 'runtime'), ('retail-v2.12', 'runtime-v212')]:
            bad = copy.deepcopy(self.framework)
            bad['ps3recomp'].pop(role)
            with self.subTest(target=target), self.assertRaises(ValueError): select(bad, target)
        for change in ({'commit': '8752564'}, {'commit': 'g' * 40}, {'commit': True},
                       {'optional': False}, {'tag': 'invented-tag'}, {'path': ''}):
            bad = copy.deepcopy(self.framework)
            bad['ps3recomp']['runtime-v212'].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError): select(bad, 'retail-v2.12')

    def test_runtime_role_refuses_workspace_root_and_legacy_checkout_aliases(self):
        for path in ('.', 'local/ps3recomp-runtime', 'local/ps3recomp-runtime-v212/child'):
            bad = copy.deepcopy(self.framework)
            bad['ps3recomp']['runtime-v212']['path'] = path
            with self.subTest(path=path), self.assertRaises(ValueError):
                inputs.runtime_pin(bad, 'retail-v2.12')


class TargetRuntimeGitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve(); self.sdk = self.root / 'sdk'; self.sdk.mkdir()
        self.git('init', '-q')
        self.base = self.commit('baseline')
        self.reviewed = self.commit('reviewed')
        self.framework = dict(fork='https://example.invalid/sdk', ps3recomp={
            'runtime': dict(commit=self.base, tag='legacy', path='local/runtime'),
            'runtime-v212': dict(commit=self.reviewed, path='local/ps3recomp-runtime-v212', optional=True)},
            allowed_runtime_revisions=[self.base], strict_runtime_revisions=[self.base],
            strict_hle_runtime_revisions=[self.base])
        self.framework_path = self.root / 'framework.json'; self.save_framework()

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.sdk), *args], text=True).strip()

    def commit(self, text):
        (self.sdk / 'runtime.c').write_text(text)
        self.git('add', 'runtime.c')
        self.git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-qm', text)
        return self.git('rev-parse', 'HEAD')

    def save_framework(self): self.framework_path.write_text(json.dumps(self.framework))

    def validate(self, target='retail-v2.12', candidate=None):
        return provenance.runtime_identity(self.sdk, self.framework, self.framework_path, candidate, target)

    def test_normal_target_matrix_requires_exact_reviewed_role_and_clean_source(self):
        self.assertEqual(self.validate()['sdk_revision'], self.reviewed)
        with self.assertRaises(ValueError): self.validate('retail-v1.0')
        self.git('checkout', '--quiet', '--detach', self.base)
        self.assertEqual(self.validate('retail-v1.0')['sdk_revision'], self.base)
        with self.assertRaises(ValueError): self.validate()
        self.git('checkout', '--quiet', '--detach', self.reviewed)
        (self.sdk / 'runtime.c').write_text('unreviewed')
        with self.assertRaisesRegex(ValueError, 'clean'): self.validate()
        self.git('checkout', '--', 'runtime.c')
        (self.sdk / 'untracked.c').write_text('unreviewed')
        with self.assertRaisesRegex(ValueError, 'clean'): self.validate()

    def test_spu_preparation_uses_the_linked_v212_runtime(self):
        # The 2.12 SPU programs are prepared with the runtime-v212 SDK, the one the engine links.
        from tools import v212_spu_prepare as prepare
        manifest = self.root / 'spu-manifest.json'; manifest.write_text(json.dumps({'programs': []}))
        output = self.root / 'prepared'; output.mkdir()
        source = output / 'synthetic.cpp'; source.write_text('void synthetic() {}')
        record = dict(status='complete', target='retail-v2.12', executed_todo_policy='halt',
                      guarded_todo_count=0, unsupported_count=0, manifest_sha256=inputs.sha256_file(manifest),
                      sdk_revision=self.reviewed, programs=[], outputs={source.name: inputs.sha256_file(source)})
        receipt = output / 'provenance.json'; receipt.write_text(json.dumps(record))
        with patch('tools.v212_spu_prepare.MANIFEST', manifest), \
             patch('tools.v212_spu_prepare.load_framework', return_value=(self.framework, self.framework_path)):
            self.assertEqual(prepare.check(output)[0]['sdk_revision'], self.reviewed)
            record['sdk_revision'] = self.base; receipt.write_text(json.dumps(record))
            with self.assertRaisesRegex(ValueError, 'SDK revision'): prepare.check(output)

    def test_probe_requires_selected_role_and_current_framework_receipt(self):
        from tools import v212_boot_probe as probe
        receipt = dict(sdk_revision=self.reviewed, sdk_path=str(self.sdk), sdk_role='runtime-v212',
                       framework={'sha256': inputs.sha256_file(self.framework_path)})
        with patch('tools.v212_boot_probe.load_framework', return_value=(self.framework, self.framework_path)):
            self.assertEqual(probe.validate_runtime_receipt(receipt)['sdk_revision'], self.reviewed)
            for bad in ({**receipt, 'sdk_revision': self.base},
                        {**receipt, 'sdk_role': 'runtime'},
                        {**receipt, 'framework': {'sha256': '0' * 64}}):
                with self.subTest(receipt=bad), self.assertRaises(ValueError): probe.validate_runtime_receipt(bad)

    def test_candidate_keeps_legacy_ancestor_strict_intersection_and_current_framework_hash(self):
        revision = self.commit('candidate')
        manifest = self.root / 'candidate.json'
        data = dict(schema_version=1, purpose='synthetic source candidate', sdk_revision=revision,
                    sdk_tree=self.git('rev-parse', 'HEAD^{tree}'), framework_sha256=inputs.sha256_file(self.framework_path),
                    target='retail-v2.12', base_runtime_revision=self.base,
                    integration_branch='codex/retail-v2.12', source_pr='https://github.com/tekulvw/ps3recomp/pull/123')
        def save(): manifest.write_text(json.dumps(data))
        save()
        self.assertEqual(self.validate(candidate=manifest)['runtime_candidate']['base_runtime_revision'], self.base)
        data['base_runtime_revision'] = self.reviewed; save()
        with self.assertRaises(ValueError): self.validate(candidate=manifest)
        data['base_runtime_revision'] = self.base; save()
        self.framework['strict_hle_runtime_revisions'] = []; self.save_framework()
        data['framework_sha256'] = inputs.sha256_file(self.framework_path); save()
        with self.assertRaises(ValueError): self.validate(candidate=manifest)
        self.framework['strict_hle_runtime_revisions'] = [self.base]; self.save_framework()
        data['framework_sha256'] = inputs.sha256_file(self.framework_path); save()
        (self.sdk / 'untracked.c').write_text('unreviewed')
        with self.assertRaisesRegex(ValueError, 'clean'): self.validate(candidate=manifest)
        (self.sdk / 'untracked.c').unlink()
        self.framework['ps3recomp']['runtime-v212']['commit'] = 'f' * 40; self.save_framework()
        with self.assertRaisesRegex(ValueError, 'framework'): self.validate(candidate=manifest)

    def test_commit_only_fetch_handles_cold_checkout_and_missing_local_commit(self):
        path = fetcher.fetch(self.root / 'workspace', str(self.sdk), 'runtime-v212',
                             self.framework['ps3recomp']['runtime-v212'])
        self.assertEqual(subprocess.check_output(['git', '-C', str(path), 'rev-parse', 'HEAD'], text=True).strip(), self.reviewed)
        self.assertNotEqual(subprocess.run(['git', '-C', str(path), 'symbolic-ref', '-q', 'HEAD'], capture_output=True).returncode, 0)
        newer = self.commit('new source revision')
        self.assertNotEqual(subprocess.run(['git', '-C', str(path), 'cat-file', '-e', newer], capture_output=True).returncode, 0)
        pin = dict(self.framework['ps3recomp']['runtime-v212'], commit=newer)
        self.assertEqual(fetcher.fetch(self.root / 'workspace', str(self.sdk), 'runtime-v212', pin), path)
        self.assertEqual((path / 'runtime.c').read_text(), 'new source revision')
        (path / 'runtime.c').write_text('owned dirty file')
        with self.assertRaisesRegex(ValueError, 'clean'):
            fetcher.fetch(self.root / 'workspace', str(self.sdk), 'runtime-v212', pin)
        self.assertEqual((path / 'runtime.c').read_text(), 'owned dirty file')
        subprocess.run(['git', '-C', str(path), 'checkout', '--', 'runtime.c'], check=True)
        (path / 'untracked.c').write_text('owned untracked file')
        with self.assertRaisesRegex(ValueError, 'clean'):
            fetcher.fetch(self.root / 'workspace', str(self.sdk), 'runtime-v212', pin)
        self.assertTrue((path / 'untracked.c').exists())

    def test_commit_only_pin_validation_and_default_optional_fetch(self):
        pin = self.framework['ps3recomp']['runtime-v212']
        for commit in ('abc', 'g' * 40, '--all', True):
            with self.subTest(commit=commit), self.assertRaises(ValueError):
                fetcher.pins({'ps3recomp': {'runtime-v212': {**pin, 'commit': commit}}})
        for selected, expected in [(None, ['runtime']), ('runtime-v212', ['runtime-v212'])]:
            argv = ['fetch_ps3recomp.py'] + (['--role', selected] if selected else [])
            with patch('sys.argv', argv), patch('tools.fetch_ps3recomp.load_framework', return_value=(self.framework, self.framework_path)), \
                 patch('tools.fetch_ps3recomp.fetch', side_effect=lambda root, url, role, pin: root / pin['path']) as mocked:
                fetcher.main()
            self.assertEqual([c.args[2] for c in mocked.call_args_list], expected)
        with patch('sys.argv', ['fetch_ps3recomp.py', '--role', 'unknown']), \
             patch('tools.fetch_ps3recomp.load_framework', return_value=(self.framework, self.framework_path)), \
             self.assertRaises(ValueError): fetcher.main()

    def test_fetch_rejects_source_or_parent_symlink_before_touching_legacy_checkout(self):
        for kind in ('source', 'parent', 'metadata'):
            with self.subTest(kind=kind):
                workspace = self.root / ('fetch-' + kind)
                workspace.mkdir()
                if kind == 'source':
                    legacy = workspace / 'local/ps3recomp-runtime'
                    source = workspace / 'local/ps3recomp-runtime-v212'
                elif kind == 'parent':
                    legacy = self.root / 'separate-parent/ps3recomp-runtime-v212'
                    source = workspace / 'local'
                else:
                    legacy = self.root / 'separate-metadata/legacy'
                    source = workspace / 'local/ps3recomp-runtime-v212'
                legacy.parent.mkdir(parents=True)
                subprocess.run(['git', 'clone', '--quiet', str(self.sdk), str(legacy)], check=True)
                subprocess.run(['git', '-C', str(legacy), 'checkout', '--quiet', '--detach', self.base], check=True)
                if kind == 'metadata':
                    source.mkdir(parents=True)
                    (source / 'runtime.c').write_bytes((legacy / 'runtime.c').read_bytes())
                    (source / '.git').symlink_to(legacy / '.git', target_is_directory=True)
                else:
                    source.symlink_to(legacy if kind == 'source' else legacy.parent, target_is_directory=True)
                pin = dict(self.framework['ps3recomp']['runtime-v212'], path='local/ps3recomp-runtime-v212')
                before_head = (legacy / '.git/HEAD').read_bytes()
                before_source = (legacy / 'runtime.c').read_bytes()
                try:
                    with self.assertRaisesRegex(ValueError, 'symlink'):
                        fetcher.fetch(workspace, str(self.sdk), 'runtime-v212', pin)
                finally:
                    self.assertEqual((legacy / '.git/HEAD').read_bytes(), before_head, 'Legacy HEAD was changed')
                    self.assertEqual((legacy / 'runtime.c').read_bytes(), before_source, 'Legacy source was changed')

    def test_fetch_refuses_direct_legacy_and_workspace_root_paths_without_mutation(self):
        for alias in ('.', 'local/ps3recomp-runtime'):
            with self.subTest(alias=alias):
                workspace = self.root / ('direct-root' if alias == '.' else 'direct-legacy')
                legacy = workspace / alias
                legacy.parent.mkdir(parents=True, exist_ok=True)
                subprocess.run(['git', 'clone', '--quiet', str(self.sdk), str(legacy)], check=True)
                subprocess.run(['git', '-C', str(legacy), 'checkout', '--quiet', '--detach', self.base], check=True)
                before_head = (legacy / '.git/HEAD').read_bytes()
                before_source = (legacy / 'runtime.c').read_bytes()
                with self.assertRaisesRegex(ValueError, 'canonical'):
                    fetcher.fetch(workspace, str(self.sdk), 'runtime-v212',
                                  {**self.framework['ps3recomp']['runtime-v212'], 'path': alias})
                self.assertEqual((legacy / '.git/HEAD').read_bytes(), before_head)
                self.assertEqual((legacy / 'runtime.c').read_bytes(), before_source)

    def test_hidden_untracked_source_is_rejected_for_v212_normal_and_candidates(self):
        self.git('config', 'status.showUntrackedFiles', 'no')
        (self.sdk / 'untracked.c').write_text('hidden source')
        self.assertEqual(self.git('status', '--porcelain'), '')
        with self.subTest(mode='normal'), self.assertRaisesRegex(ValueError, 'clean'): self.validate()
        revision = self.commit('candidate with hidden untracked source')
        manifest = self.root / 'candidate-hidden.json'
        manifest.write_text(json.dumps(dict(schema_version=1, purpose='synthetic candidate',
            sdk_revision=revision, sdk_tree=self.git('rev-parse', 'HEAD^{tree}'),
            framework_sha256=inputs.sha256_file(self.framework_path), target='retail-v2.12',
            base_runtime_revision=self.base, integration_branch='codex/retail-v2.12',
            source_pr='https://github.com/tekulvw/ps3recomp/pull/123')))
        self.assertEqual(self.git('status', '--porcelain'), '')
        for target in ('retail-v2.12', 'retail-v1.0'):
            with self.subTest(mode='candidate', target=target), self.assertRaisesRegex(ValueError, 'clean'):
                self.validate(target, candidate=manifest)
        self.git('checkout', '--quiet', '--detach', self.base)
        self.git('config', 'status.showUntrackedFiles', 'all')
        self.assertIn('untracked.c', self.git('status', '--porcelain'))
        self.assertEqual(self.validate('retail-v1.0')['sdk_revision'], self.base)

    def test_fetch_rejects_hidden_untracked_source_without_changing_checkout(self):
        pin = dict(self.framework['ps3recomp']['runtime-v212'], path='local/ps3recomp-runtime-v212')
        path = fetcher.fetch(self.root / 'fetch-hidden', str(self.sdk), 'runtime-v212', pin)
        subprocess.run(['git', '-C', str(path), 'config', 'status.showUntrackedFiles', 'no'], check=True)
        (path / 'untracked.c').write_text('owned hidden source')
        before_head = (path / '.git/HEAD').read_bytes()
        with self.assertRaisesRegex(ValueError, 'clean'):
            fetcher.fetch(self.root / 'fetch-hidden', str(self.sdk), 'runtime-v212', pin)
        self.assertEqual((path / '.git/HEAD').read_bytes(), before_head)
        self.assertEqual((path / 'untracked.c').read_text(), 'owned hidden source')


if __name__ == '__main__': unittest.main()
