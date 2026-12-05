"""The ps3recomp table in profiles/framework.json is the single source of SDK pins."""
import json
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from tools.fetch_ps3recomp import fetch, main

ROOT = Path(__file__).resolve().parents[1]
PROFILES = ROOT / 'profiles'


def load(name):
    return json.loads((PROFILES / name).read_text())


class PinTableTests(unittest.TestCase):
    def setUp(self):
        self.framework = load('framework.json')
        self.table = self.framework['ps3recomp']

    def test_accept_lists_name_only_the_pinned_runtime_and_ppu_lifter(self):
        runtime = self.table['runtime']['commit']
        for key in ('allowed_runtime_revisions', 'strict_runtime_revisions', 'strict_hle_runtime_revisions'):
            self.assertEqual(self.framework[key], [runtime], key)
        self.assertTrue(set(self.framework['first_nonblack_capture_revisions']) <= {runtime})
        self.assertEqual(self.framework['allowed_lifter_revisions'], [self.table['lifter-ppu']['commit']])

    def test_profiles_use_the_table(self):
        spu, ppu = self.table['lifter-spu'], self.table['lifter-ppu']
        for name, pin in (('retail-v1.0-spu.json', spu), ('retail-v1.0-engine-spu.json', spu), ('retail-v1.0-firmware.json', ppu)):
            profile = load(name)
            self.assertEqual((profile['lifter_repository'], profile['lifter_revision']), (pin['path'], pin['commit']), name)
        for name in ('retail-v1.0-EBOOT-reservations.json', 'retail-v1.0-nonlocal.json'):
            self.assertEqual(load(name)['sdk_revision'], ppu['commit'], name)
        self.assertEqual(load('retail-v1.0-spu-coverage.json')['lifter_revision'], spu['commit'])

    def test_splices_use_the_pinned_lifter_and_tagged_fixes(self):
        names = ('retail-v1.0-ppu-jumptable-splice.json', 'retail-v1.0-ppu-ctr64-splice.json')
        profiles = [load(name) for name in names]
        # Every fix is pinned in the table too, in splice order, so every checkout and kit holds it.
        self.assertEqual(self.table['lifter-ppu']['splice_after'],
                         [{'tag': p['after']['tag'], 'commit': p['after']['revision']} for p in profiles])
        for name, profile in zip(names, profiles):
            with self.subTest(profile=name):
                self.assertEqual(profile['before']['revision'], self.table['lifter-ppu']['commit'])
                self.assertEqual(profile['elf_sha256'], load('retail-v1.0-nonlocal.json')['elf_sha256'])
                self.assertRegex(profile['after']['revision'], '^[0-9a-f]{40}$')
                self.assertRegex(profile['body_sha256'], '^[0-9a-f]{64}$')
                self.assertTrue(profile['after']['tag'].startswith('mag-recomp/lifter-'))
                # Both runs read the same decoder and ELF parser from the before revision.
                self.assertEqual((profile['decoder_sha256'], profile['parser_sha256']),
                                 (profiles[0]['decoder_sha256'], profiles[0]['parser_sha256']))
        self.assertEqual(len({p['function'] for p in profiles}), len(profiles))

    def test_splice_lifters_are_named_in_the_building_guide(self):
        guide = (ROOT / 'BUILDING.md').read_text()
        for extra in self.table['lifter-ppu']['splice_after']:
            self.assertIn(extra['tag'], guide)
            self.assertIn(extra['commit'][:7], guide)

    def test_building_guide_uses_the_table(self):
        guide = (ROOT / 'BUILDING.md').read_text()
        for role, pin in self.table.items():
            if role == 'runtime-v212':
                runtime_guide = (ROOT / 'docs/v212-reviewed-runtime.md').read_text()
                self.assertIn(pin['commit'], runtime_guide, role)
                self.assertIn(pin['path'], runtime_guide, role)
                self.assertNotIn('tag', pin)
            else:
                self.assertIn(pin['tag'], guide, role)
                self.assertIn(pin['path'], guide, role)


class FetchTests(unittest.TestCase):
    def test_optional_target_lifter_is_fetched_only_when_explicitly_selected(self):
        framework = {'fork': 'https://example.invalid/sdk', 'ps3recomp': {
            'runtime': {'tag': 'runtime-tag', 'commit': 'runtime-revision', 'path': 'local/runtime'},
            'lifter-ppu-v212': {'tag': 'target-tag', 'commit': 'target-revision',
                                'path': 'local/target', 'optional': True}}}
        for selected, expected in [(None, ['runtime']), ('lifter-ppu-v212', ['lifter-ppu-v212'])]:
            argv = ['fetch_ps3recomp.py'] + (['--role', selected] if selected else [])
            with self.subTest(selected=selected), patch('sys.argv', argv), \
                 patch('tools.fetch_ps3recomp.load_framework', return_value=(framework, Path('framework.json'))), \
                 patch('tools.fetch_ps3recomp.fetch', side_effect=lambda root, url, role, pin: root/pin['path']) as fetcher:
                main()
            self.assertEqual([call.args[2] for call in fetcher.call_args_list], expected)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.origin = base / 'origin'
        self.root = base / 'repo'
        git = lambda *a: subprocess.run(['git', '-C', str(self.origin), *a], check=True, capture_output=True, text=True).stdout.strip()
        subprocess.run(['git', 'init', '-q', str(self.origin)], check=True)
        for n in ('one', 'two'):
            (self.origin / 'f').write_text(n)
            git('add', 'f')
            git('-c', 'user.name=t', '-c', 'user.email=t@example.invalid', 'commit', '-q', '-m', n)
            git('-c', 'user.name=t', '-c', 'user.email=t@example.invalid', 'tag', '-a', f'mag-recomp/x-{n}', '-m', n)
        self.first = git('rev-parse', 'mag-recomp/x-one^{commit}')
        self.second = git('rev-parse', 'HEAD')

    def test_checks_out_the_pinned_commit(self):
        path = fetch(self.root, str(self.origin), 'x', {'tag': 'mag-recomp/x-one', 'commit': self.first, 'path': 'local/x'})
        self.assertEqual((path / 'f').read_text(), 'one')

    def test_refuses_a_tag_that_names_another_commit(self):
        with self.assertRaisesRegex(ValueError, 'tag mag-recomp/x-two'):
            fetch(self.root, str(self.origin), 'x', {'tag': 'mag-recomp/x-two', 'commit': self.first, 'path': 'local/x'})


if __name__ == '__main__':
    unittest.main()
