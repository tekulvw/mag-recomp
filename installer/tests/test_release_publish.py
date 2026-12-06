import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import minisign_signer as signer  # noqa: E402


SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'publish_release.py'
SPEC = importlib.util.spec_from_file_location('publish_release', SCRIPT)
publisher = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(publisher)


class ReleasePublicationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.tag, self.revision = 'v1.2.3', 'a' * 40
        self.calls = []
        self.remote = {'tag_name': self.tag, 'draft': False, 'immutable': False, 'assets': []}
        self.files = []
        for target, suffix in [('windows-x86_64', '.zip'), ('macos-arm64', '.zip'), ('linux-x86_64', '.tar.gz')]:
            archive = f'mag-installer-{self.tag}-{target}{suffix}'
            self.files.extend([archive, archive + '.sha256'])
        self.files.append('SHA256SUMS.txt')
        records = []
        for name in self.files:
            data = ('synthetic fixture ' + name).encode()
            (self.root / name).write_bytes(data)
            records.append({'name': name, 'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()})
        self.manifest = {'schema_version': 1, 'version': self.tag, 'source_revision': self.revision,
                         'kind': 'release', 'files': records}
        self.save_manifest()

    def save_manifest(self):
        (self.root / 'RELEASE-ASSETS.json').write_text(json.dumps(self.manifest))

    def runner(self, argv, **kwargs):
        self.calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, json.dumps(self.remote))

    def publish(self):
        return publisher.publish(self.root, self.tag, 'example/mag', self.revision, self.runner)

    def test_uploads_exact_verified_set_without_clobber(self):
        names = self.publish()
        self.assertEqual(set(names), set(self.files) | {'RELEASE-ASSETS.json'})
        self.assertEqual(self.calls[0][2], 'verify-set')
        self.assertIn(self.revision, self.calls[0])
        self.assertEqual(self.calls[1][:4], ['gh', 'api', '--method', 'GET'])
        self.assertEqual(self.calls[2][:6], ['gh', 'release', 'upload', self.tag, '--repo', 'example/mag'])
        self.assertEqual({Path(value).name for value in self.calls[2][6:]}, set(names))
        self.assertNotIn('--clobber', self.calls[2])

    def test_explicit_windows_set_still_revalidates_before_upload(self):
        keep = publisher.set_names(self.tag, policy='windows-v212')
        for name in self.files:
            if name not in keep: (self.root / name).unlink()
        self.files = sorted(keep)
        self.manifest.update(schema_version=2, platform_policy='windows-v212', targets=['windows-x86_64'])
        self.manifest['files'] = [row for row in self.manifest['files'] if row['name'] in keep]
        self.save_manifest()
        self.assertEqual(set(self.publish()), keep | {'RELEASE-ASSETS.json'})
        self.assertEqual(self.calls[0][2], 'verify-set')
        self.assertNotIn('--clobber', self.calls[-1])

    def test_changed_bytes_refuse_before_any_command(self):
        (self.root / self.files[0]).write_bytes(b'changed')
        with self.assertRaises(publisher.PublicationError): self.publish()
        self.assertFalse(self.calls)

    def test_extra_private_file_refuses_before_any_command(self):
        (self.root / 'private-capture.log').write_text('synthetic private fixture')
        with self.assertRaises(publisher.PublicationError): self.publish()
        self.assertFalse(self.calls)

    def test_preview_and_wrong_source_refuse_before_any_command(self):
        for field, value in [('kind', 'preview'), ('source_revision', 'b' * 40), ('version', 'v9')]:
            with self.subTest(field=field):
                old = self.manifest[field]
                self.manifest[field] = value
                self.save_manifest()
                with self.assertRaises(publisher.PublicationError): self.publish()
                self.assertFalse(self.calls)
                self.manifest[field] = old

    def test_immutable_or_existing_assets_never_upload(self):
        for change in [{'immutable': True}, {'assets': [{'name': self.files[0]}]}, {'draft': True}]:
            with self.subTest(change=change):
                self.calls.clear()
                self.remote = {'tag_name': self.tag, 'draft': False, 'immutable': False, 'assets': []} | change
                with self.assertRaises(publisher.PublicationError): self.publish()
                self.assertEqual(len(self.calls), 2)

    def test_validator_failure_never_contacts_github(self):
        def refuse(argv, **kwargs):
            self.calls.append(argv)
            return subprocess.CompletedProcess(argv, 2)
        with self.assertRaises(publisher.PublicationError):
            publisher.publish(self.root, self.tag, 'example/mag', self.revision, refuse)
        self.assertEqual(len(self.calls), 1)

    def test_invalid_tag_never_enters_shell_or_command(self):
        self.tag = 'v1; echo unsafe'
        with self.assertRaises(publisher.PublicationError): self.publish()
        self.assertFalse(self.calls)

    def test_a_signature_in_the_set_or_on_the_release_refuses_the_set_upload(self):
        (self.root / 'SHA256SUMS.txt.minisig').write_text('synthetic')
        with self.assertRaises(publisher.PublicationError): self.publish()
        self.assertFalse(self.calls)
        (self.root / 'SHA256SUMS.txt.minisig').unlink()
        self.remote['assets'] = [{'name': 'SHA256SUMS.txt.minisig'}]
        with self.assertRaises(publisher.PublicationError): self.publish()
        self.assertFalse([argv for argv in self.calls if argv[:3] == ['gh', 'release', 'upload']])


class SignaturePublicationTests(unittest.TestCase):
    """publish_signature: the one asset that may follow the set, after it verifies."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.tag, self.revision = 'v1.2.3', 'c' * 40
        self.secret = signer.keypair(b'release test key')[0]
        self.keys = self.root / 'update-signing.json'
        self.keys.write_text(json.dumps({'schema_version': 1, 'repository': 'example/mag', 'keys': [
            {'id': self.secret.key_id_hex, 'role': 'release', 'public_key': self.secret.public_key_line}]}))
        self.files = {}
        sums = ''
        for name in sorted(publisher.archive_names(self.tag)):
            data = ('synthetic fixture ' + name).encode()
            line = f'{hashlib.sha256(data).hexdigest()}  {name}\n'
            self.files[name], self.files[name + '.sha256'] = data, line.encode()
            sums += line
        self.files['SHA256SUMS.txt'] = sums.encode()
        records = [{'name': name, 'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
                   for name, data in sorted(self.files.items())]
        self.files['RELEASE-ASSETS.json'] = json.dumps({'schema_version': 1, 'version': self.tag, 'kind': 'release',
                                                        'source_revision': self.revision, 'files': records}).encode()
        self.remote = {'tag_name': self.tag, 'draft': False, 'immutable': False,
                       'assets': [{'name': name, 'size': len(data)} for name, data in self.files.items()]}
        self.calls = []
        self.signature = self.root / 'SHA256SUMS.txt.minisig'
        self.signature.write_text(signer.sign(self.secret, self.files['SHA256SUMS.txt'],
                                              f'mag-recomp release {self.tag} source {self.revision}'))

    def runner(self, argv, **kwargs):
        self.calls.append(argv)
        if argv[:2] == ['gh', 'api']:
            return subprocess.CompletedProcess(argv, 0, json.dumps(self.remote))
        if argv[:3] == ['gh', 'release', 'download']:
            destination = Path(argv[argv.index('--dir') + 1])
            for name in ('SHA256SUMS.txt', 'RELEASE-ASSETS.json'):
                (destination / name).write_bytes(self.files[name])
        return subprocess.CompletedProcess(argv, 0, '')

    def publish(self):
        return publisher.publish_signature(self.signature, self.tag, 'example/mag', self.runner, self.keys)

    def test_uploads_only_the_verified_signature(self):
        self.assertEqual(self.publish()['source_revision'], self.revision)
        self.assertEqual([argv[:3] for argv in self.calls],
                         [['gh', 'api', '--method'], ['gh', 'release', 'download'], ['gh', 'release', 'upload']])
        self.assertEqual(self.calls[-1], ['gh', 'release', 'upload', self.tag, '--repo', 'example/mag', str(self.signature)])

    def test_windows_set_signature_and_remote_scope_are_checked(self):
        keep = publisher.set_names(self.tag, policy='windows-v212')
        self.files = {name: data for name, data in self.files.items() if name in keep}
        archive = next(name for name in keep if name.endswith('.zip'))
        self.files['SHA256SUMS.txt'] = self.files[archive + '.sha256']
        records = [{'name': name, 'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
                   for name, data in sorted(self.files.items())]
        self.files['RELEASE-ASSETS.json'] = json.dumps(dict(schema_version=2, version=self.tag,
            kind='release', source_revision=self.revision, platform_policy='windows-v212',
            targets=['windows-x86_64'], files=records)).encode()
        self.remote['assets'] = [{'name': name, 'size': len(data)} for name, data in self.files.items()]
        self.signature.write_text(signer.sign(self.secret, self.files['SHA256SUMS.txt'],
            f'mag-recomp release {self.tag} source {self.revision}'))
        self.assertEqual(self.publish()['source_revision'], self.revision)
        self.calls.clear()
        self.remote['assets'].append({'name': 'extra-linux.tar.gz', 'size': 1})
        with self.assertRaisesRegex(publisher.PublicationError, 'exactly'): self.publish()
        self.assertFalse([call for call in self.calls if call[:3] == ['gh', 'release', 'upload']])

    def test_existing_signature_wrong_tag_and_bad_signature_never_upload(self):
        self.remote['assets'].append({'name': 'SHA256SUMS.txt.minisig', 'size': 1})
        with self.assertRaisesRegex(publisher.PublicationError, 'already has'): self.publish()
        self.remote['assets'].pop()
        self.signature.write_text(signer.sign(self.secret, self.files['SHA256SUMS.txt'],
                                              f'mag-recomp release v1.2.4 source {self.revision}'))
        with self.assertRaisesRegex(publisher.PublicationError, 'does not verify'): self.publish()
        self.signature.write_text(signer.sign(signer.keypair(b'stranger')[0], self.files['SHA256SUMS.txt'],
                                              f'mag-recomp release {self.tag} source {self.revision}'))
        with self.assertRaisesRegex(publisher.PublicationError, 'does not verify'): self.publish()
        self.assertFalse([argv for argv in self.calls if argv[:3] == ['gh', 'release', 'upload']])

    def test_empty_key_list_refuses_before_any_command(self):
        self.keys.write_text(json.dumps({'schema_version': 1, 'repository': 'example/mag', 'keys': []}))
        with self.assertRaisesRegex(publisher.PublicationError, 'no public keys'): self.publish()
        self.assertFalse(self.calls)

    def test_command_line_modes(self):
        self.assertEqual(publisher.main(['--signature', str(self.signature), '--tag', self.tag,
                                         '--source-revision', self.revision]), 2)
        self.assertEqual(publisher.main(['--directory', str(self.root), '--tag', self.tag]), 2)


if __name__ == '__main__':
    unittest.main()
