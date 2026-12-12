"""Runtime pin gates on a synthetic fork: invented source files only, no network or game files."""
import contextlib
import copy
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tools import check_runtime_pin_gates as gates
from tools import fetch_ps3recomp
from tools import v212_ppu_coherent_reads as coherent
from tools.prepare_inputs import ROOT

PRX = '#pragma once\n#define PRX_LOADED_EXPORT_LIMIT 64\n'


def git(repo, *args):
    return subprocess.run(['git', '-C', str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


class RuntimePinGateTests(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        self.origin = self.root / 'fork'
        subprocess.run(['git', 'init', '-q', str(self.origin)], check=True)
        for key, value in (('core.autocrlf', 'false'), ('user.email', 'synthetic@example.invalid'),
                           ('user.name', 'synthetic'), ('uploadpack.allowFilter', 'true'),
                           ('uploadpack.allowAnySHA1InWant', 'true')):
            git(self.origin, 'config', key, value)
        self.names = list(coherent.load_profile()['sdk_semantic_sources_sha256'])
        # A: the reviewed sources. B: one coherence file changed. C: the PRX API removed.
        self.a = self.commit({name: f'reviewed {name}\n' for name in self.names} | {gates.PRX_API: PRX})
        self.b = self.commit({'runtime/spu/spu_coherency.c': 'changed coherence\n'})
        self.c = self.commit({'runtime/spu/spu_coherency.c': 'reviewed runtime/spu/spu_coherency.c\n',
                              gates.PRX_API: '#pragma once\n'})
        profile = coherent.load_profile()
        profile['sdk_semantic_sources_sha256'] = {name: gates.sha256(f'reviewed {name}\n'.encode())
                                                  for name in self.names}
        profile['semantic_component_revision'] = self.a
        self.profile = profile
        self.review(stack, profile)
        self.framework = copy.deepcopy(json.loads((ROOT / 'profiles/framework.json').read_text()))
        self.framework['ps3recomp']['runtime-v212']['commit'] = self.a
        self.url = self.origin.as_uri()

    def commit(self, files):
        for name, text in files.items():
            path = self.origin / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text.encode())  # exact bytes on every host
            git(self.origin, 'add', name)
        git(self.origin, 'commit', '-q', '-m', 'synthetic')
        return git(self.origin, 'rev-parse', 'HEAD')

    def review(self, stack, profile):
        path = self.root / f"profile-{profile['semantic_component_revision'][:8]}.json"
        path.write_text(json.dumps(profile))
        stack.enter_context(patch.object(coherent, 'PROFILE', path))
        stack.enter_context(patch.object(coherent, 'PROFILE_SHA256', gates.sha256(path.read_bytes())))

    def run_gates(self, commit, **kwargs):
        self.framework['ps3recomp']['runtime-v212']['commit'] = commit
        commits = gates.Commits(self.url, cache=self.root / 'cache', **kwargs)
        return gates.check(self.framework, commits, ['runtime-v212'])

    def test_reviewed_pin_passes_from_a_blob_on_demand_cache(self):
        problems, lines = self.run_gates(self.a)
        self.assertEqual(problems, [])
        self.assertEqual(sum(line.startswith('ok: runtime-v212') for line in lines), 4)
        self.assertEqual(git(self.root / 'cache', 'config', 'remote.origin.partialclonefilter'), 'blob:none')

    def test_changed_coherence_source_fails_and_names_the_pinned_hash(self):
        problems, _ = self.run_gates(self.b)
        self.assertEqual(len(problems), 1)
        self.assertIn('runtime/spu/spu_coherency.c', problems[0])
        self.assertIn(gates.sha256(b'changed coherence\n'), problems[0])
        self.assertIn('gate_coherent_runtime', problems[0])

    def test_record_revision_must_hold_the_recorded_sources(self):
        with contextlib.ExitStack() as stack:
            self.review(stack, dict(self.profile, semantic_component_revision=self.b))
            problems, _ = self.run_gates(self.a)
        self.assertEqual(len(problems), 1)
        self.assertIn('gate_coherent_record_revision', problems[0])

    def test_missing_typed_prx_api_fails(self):
        problems, _ = self.run_gates(self.c)
        self.assertEqual(len(problems), 1)
        self.assertIn('gate_typed_prx_api', problems[0])

    def test_offline_without_the_commit_fails_instead_of_passing(self):
        problems, _ = self.run_gates(self.a, offline=True)
        self.assertTrue(problems)
        self.assertIn('offline', problems[0])

    def test_checkout_mode_gates_only_a_pinned_head(self):
        checkout = self.root / 'checkout'
        subprocess.run(['git', 'clone', '-q', '-c', 'core.autocrlf=false', self.url, str(checkout)], check=True)
        git(checkout, 'checkout', '-q', '--detach', self.b)
        with patch.object(gates, 'WORKSPACE', self.root):
            problems, lines = gates.check_checkout(checkout, self.framework, self.url)
            self.assertEqual(problems, [])
            self.assertIn('not a gated pinned commit', lines[0])
            git(checkout, 'checkout', '-q', '--detach', self.a)
            problems, lines = gates.check_checkout(checkout, self.framework, self.url, roles=['runtime-v212'])
            self.assertEqual(problems, [])
            self.assertTrue(any('coherent-read semantic sources match' in line for line in lines))
            (checkout / 'runtime/spu/spu_coherency.c').write_bytes(b'edited in the working tree\n')
            problems, _ = gates.check_checkout(checkout, self.framework, self.url, roles=['runtime-v212'])
        # The working tree is what configure reads: both the edit and the dirty tree are rejected.
        self.assertTrue(any('gate_coherent_runtime' in p for p in problems))
        self.assertTrue(any('must be clean' in p for p in problems))

    def test_fetch_runs_the_gates_on_fetched_checkouts(self):
        checkout = self.root / 'checkout'
        subprocess.run(['git', 'clone', '-q', '-c', 'core.autocrlf=false', self.url, str(checkout)], check=True)
        git(checkout, 'checkout', '-q', '--detach', self.b)
        self.framework['ps3recomp']['runtime-v212']['commit'] = self.b
        with patch.object(gates, 'WORKSPACE', self.root), contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(fetch_ps3recomp.gate(self.framework, self.url, {'runtime-v212': checkout}), 1)
            self.assertIn('spu_coherency.c', errors.getvalue())
            self.assertEqual(fetch_ps3recomp.gate(self.framework, self.url, {'runtime-v212': self.root / 'absent'}), 0)


if __name__ == '__main__':
    unittest.main()
