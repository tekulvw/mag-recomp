"""Synthetic tests of tools/sign_release.py with a fake `gh` and a fake `minisign`.

Throwaway keys come from installer/tests/minisign_signer.py at run time; nothing is committed and
no real key is used. When the minisign command is installed, one test signs with real minisign and
a throwaway key it generates (-W, no password).
"""
import builtins
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'installer' / 'tests'))

import minisign_signer as signer  # noqa: E402
from tools import sign_release  # noqa: E402

publisher = sign_release.publisher
TAG = 'v1.2.3'
REVISION = '0123456789abcdef0123456789abcdef01234567'
REPOSITORY = 'example/mag'


def completed(argv, code=0, stdout=''):
    return subprocess.CompletedProcess(argv, code, stdout, '')


def option(argv, name):
    return argv[argv.index(name) + 1]


class FakeTools:
    """A fake `gh` (one release) and a fake `minisign` that signs with a test key."""

    def __init__(self, root, version=TAG, kind='release', revision=REVISION, minisign_version='0.11'):
        self.root, self.version, self.kind, self.revision = root, version, kind, revision
        self.minisign_version = minisign_version
        self.calls = []
        self.secret = signer.keypair(b'fake minisign key')[0]
        self.legacy = False
        self.files = {}
        preview = kind == 'preview'
        records = []
        sums = ''
        for name in sorted(publisher.archive_names(version, preview)):
            data = ('synthetic archive ' + name).encode()
            digest = hashlib.sha256(data).hexdigest()
            self.files[name] = data
            self.files[name + '.sha256'] = f'{digest}  {name}\n'.encode()
            sums += f'{digest}  {name}\n'
        self.files['SHA256SUMS.txt'] = sums.encode()
        for name, data in sorted(self.files.items()):
            records.append({'name': name, 'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()})
        self.manifest = {'schema_version': 1, 'version': version, 'source_revision': revision, 'kind': kind,
                         'files': records}
        self.files['RELEASE-ASSETS.json'] = json.dumps(self.manifest, indent=2).encode()
        self.release = {'tag_name': version, 'draft': False, 'immutable': False,
                        'assets': [{'name': name, 'size': len(data),
                                    'digest': 'sha256:' + hashlib.sha256(data).hexdigest()}
                                   for name, data in self.files.items()]}
        self.downloads = {}

    def write_set(self, directory):
        directory.mkdir(parents=True, exist_ok=True)
        for name, data in self.files.items():
            (directory / name).write_bytes(data)
        return directory

    def keys_file(self, *secrets, role='release'):
        path = self.root / 'update-signing.json'
        keys = [{'id': secret.key_id_hex, 'role': role, 'public_key': secret.public_key_line}
                for secret in (secrets or (self.secret,))]
        path.write_text(json.dumps({'schema_version': 1, 'repository': REPOSITORY, 'keys': keys}))
        return path

    def commands(self):
        return [argv[:2] if argv[0] == 'minisign' else argv[:3] for argv in self.calls]

    def __call__(self, argv, **kwargs):
        argv = list(argv)
        self.calls.append(argv)
        if argv[0] == 'minisign' and argv[1] == '-v':
            return completed(argv, 0, f'minisign {self.minisign_version}\n')
        if argv[0] == 'minisign' and argv[1] == '-S':
            data = Path(option(argv, '-m')).read_bytes()
            text = signer.sign(self.secret, data, option(argv, '-t'), prehashed=not self.legacy)
            Path(option(argv, '-x')).write_text(text)
            return completed(argv)
        if argv[:2] == ['gh', 'api']:
            return completed(argv, 0, json.dumps(self.release))
        if argv[:3] == ['gh', 'release', 'download']:
            destination = Path(option(argv, '--dir'))
            for name in ('SHA256SUMS.txt', 'RELEASE-ASSETS.json'):
                (destination / name).write_bytes(self.downloads.get(name, self.files[name]))
            for name, data in self.downloads.items():
                if name not in ('SHA256SUMS.txt', 'RELEASE-ASSETS.json'):
                    (destination / name).write_bytes(data)
            return completed(argv)
        if argv[:3] == ['gh', 'release', 'upload']:
            for path in argv[6:]:
                self.release['assets'].append({'name': Path(path).name, 'size': Path(path).stat().st_size})
            return completed(argv)
        raise AssertionError(f'unexpected command {argv}')


@contextlib.contextmanager
def key_never_opened(key):
    """Fail if anything in this process opens or reads the key path."""
    key = os.path.abspath(key)
    real_open, real_os_open, real_io_open = builtins.open, os.open, io.open

    def guard(path):
        if isinstance(path, (str, bytes, os.PathLike)) and os.path.abspath(os.fsdecode(path)) == key:
            raise AssertionError('the signing tool opened the secret key')

    def guarded_open(file, *args, **kwargs):
        guard(file)
        return real_open(file, *args, **kwargs)

    def guarded_os_open(path, *args, **kwargs):
        guard(path)
        return real_os_open(path, *args, **kwargs)

    def guarded_io_open(file, *args, **kwargs):
        guard(file)
        return real_io_open(file, *args, **kwargs)

    with patch('builtins.open', guarded_open), patch('os.open', guarded_os_open), patch('io.open', guarded_io_open):
        yield


class SignReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.tools = FakeTools(self.root)
        # The key path is a directory: anything but minisign opening it would fail.
        self.key = self.root / 'keys' / 'mag-release.key'
        self.key.mkdir(parents=True)
        self.keys = self.tools.keys_file()
        self.output = io.StringIO()

    def sign(self, *extra, keys=None, tag=TAG, key=None):
        argv = ['--tag', tag, '--key', str(key or self.key), *extra]
        with contextlib.redirect_stdout(self.output), contextlib.redirect_stderr(self.output), \
                key_never_opened(key or self.key), patch('tempfile.tempdir', str(self.root)):
            return sign_release.main(argv, run=self.tools, trusted_keys=keys or self.keys)

    def uploads(self):
        return [argv for argv in self.tools.calls if argv[:3] == ['gh', 'release', 'upload']]

    def test_signs_and_verifies_without_uploading_by_default(self):
        self.assertEqual(self.sign(), 0, self.output.getvalue())
        self.assertEqual(self.tools.commands(), [['gh', 'release', 'download'], ['minisign', '-v'], ['minisign', '-S']])
        download, _, signing = self.tools.calls
        self.assertEqual(download[3:], [TAG, '--repo', REPOSITORY, '--pattern', 'SHA256SUMS.txt',
                                        '--pattern', 'RELEASE-ASSETS.json', '--dir', download[-1]])
        self.assertEqual(option(signing, '-s'), str(self.key))
        self.assertEqual(option(signing, '-t'), f'mag-recomp release {TAG} source {REVISION}')
        self.assertNotIn('-H', signing)
        self.assertEqual(Path(option(signing, '-m')).name, 'SHA256SUMS.txt')
        self.assertEqual(Path(option(signing, '-x')).name, 'SHA256SUMS.txt.minisig')
        self.assertFalse(self.uploads())
        printed = self.output.getvalue()
        self.assertIn(self.tools.files['SHA256SUMS.txt'].decode(), printed)
        self.assertIn('Not uploaded', printed)
        self.assertNotIn(str(self.key), printed)

    def test_upload_attaches_only_the_signature_without_clobber(self):
        self.assertEqual(self.sign('--upload'), 0, self.output.getvalue())
        self.assertEqual(self.tools.commands(), [['gh', 'release', 'download'], ['minisign', '-v'], ['minisign', '-S'],
                                                 ['gh', 'api', '--method'], ['gh', 'release', 'download'],
                                                 ['gh', 'release', 'upload']])
        upload, = self.uploads()
        self.assertEqual(upload[:6], ['gh', 'release', 'upload', TAG, '--repo', REPOSITORY])
        self.assertEqual([Path(path).name for path in upload[6:]], ['SHA256SUMS.txt.minisig'])
        self.assertNotIn('--clobber', upload)
        # A second run finds the signature on the release and never replaces it.
        self.tools.calls.clear()
        self.assertEqual(self.sign('--upload'), 2)
        self.assertFalse(self.uploads())
        self.assertIn('already has', self.output.getvalue())

    def test_key_path_is_only_passed_to_minisign(self):
        for key in (self.root / 'missing' / 'mag-release.key', self.key):
            with self.subTest(key=key):
                self.tools.calls.clear()
                self.assertEqual(self.sign(key=key), 0, self.output.getvalue())
                signing = self.tools.calls[-1]
                self.assertEqual(option(signing, '-s'), str(key))
                self.assertEqual(sum(str(key) in ' '.join(argv) for argv in self.tools.calls), 1)

    def test_key_inside_the_working_tree_is_refused_before_any_command(self):
        for key in (ROOT / 'mag-release.key', ROOT / 'local' / 'keys' / 'mag-release.key', Path('relative.key')):
            with self.subTest(key=key):
                self.tools.calls.clear()
                cwd = os.getcwd()
                os.chdir(ROOT)
                try:
                    self.assertEqual(self.sign(key=key), 2)
                finally:
                    os.chdir(cwd)
                self.assertFalse(self.tools.calls)
                self.assertIn('outside the repository', self.output.getvalue())

    def test_no_committed_keys_refuses_before_any_command(self):
        empty = self.root / 'empty.json'
        empty.write_text(json.dumps({'schema_version': 1, 'repository': REPOSITORY, 'keys': []}))
        self.assertEqual(self.sign(keys=empty), 2)
        self.assertFalse(self.tools.calls)
        self.assertIn('no public keys', self.output.getvalue())
        # The committed list ships empty, so until the user adds keys the real defaults refuse too.
        if not sign_release.minisign.load_trusted_keys(sign_release.TRUSTED_KEYS):
            with contextlib.redirect_stderr(self.output):
                self.assertEqual(sign_release.main(['--tag', TAG, '--key', str(self.key)], run=self.tools), 2)
            self.assertFalse(self.tools.calls)

    def test_signature_from_an_uncommitted_key_is_never_uploaded(self):
        other = signer.keypair(b'another key')[0]
        self.assertEqual(self.sign('--upload', keys=self.tools.keys_file(other)), 2)
        self.assertEqual(self.tools.commands()[-1], ['minisign', '-S'])
        self.assertFalse(self.uploads())
        self.assertIn('does not verify', self.output.getvalue())

    def test_older_minisign_gets_the_prehash_flag_and_legacy_output_is_refused(self):
        self.tools.minisign_version = '0.10'
        self.assertEqual(self.sign(), 0, self.output.getvalue())
        self.assertIn('-H', self.tools.calls[-1])
        self.tools.minisign_version = '0.7'
        self.assertEqual(self.sign(), 2)
        self.tools.minisign_version = '0.11'
        self.tools.legacy = True
        self.assertEqual(self.sign('--upload'), 2)
        self.assertIn('Legacy', self.output.getvalue())
        self.assertFalse(self.uploads())

    def test_inconsistent_release_inputs_refuse_before_signing(self):
        manifest = self.tools.manifest
        sums = self.tools.files['SHA256SUMS.txt']
        cases = {
            'another tag': {'RELEASE-ASSETS.json': json.dumps(manifest | {'version': 'v9.9.9'}).encode()},
            'preview kind': {'RELEASE-ASSETS.json': json.dumps(manifest | {'kind': 'preview'}).encode()},
            'short commit': {'RELEASE-ASSETS.json': json.dumps(manifest | {'source_revision': 'abc'}).encode()},
            'changed sums': {'SHA256SUMS.txt': sums.replace(b'0', b'1', 1)},
            'extra sums line': {'SHA256SUMS.txt': sums + b'0' * 64 + b'  extra-v1.2.3.zip\n'},
            'extra download': {'SHA256SUMS.txt.minisig': b'x'},
        }
        for name, downloads in cases.items():
            with self.subTest(case=name):
                self.tools.calls.clear()
                self.tools.downloads = downloads
                self.assertEqual(self.sign('--upload'), 2)
                self.assertEqual(self.tools.commands(), [['gh', 'release', 'download']])

    def test_tag_and_mode_arguments(self):
        for argv in (['--tag', 'v1.2', '--key', str(self.key)],
                     ['--tag', 'preview-3', '--key', str(self.key)],
                     ['--key', str(self.key)],
                     ['--tag', TAG, '--key', str(self.key), '--public-key', str(self.root / 'x.pub')],
                     ['--tag', TAG, '--key', str(self.key), '--directory', str(self.root), '--preview'],
                     ['--key', str(self.key), '--directory', str(self.root), '--preview', '--version', 'preview-3',
                      '--source-revision', REVISION, '--public-key', str(self.root / 'x.pub'), '--upload']):
            with self.subTest(argv=argv), contextlib.redirect_stderr(self.output):
                self.tools.calls.clear()
                self.assertEqual(sign_release.main(argv, run=self.tools, trusted_keys=self.keys), 2)
                self.assertFalse(self.tools.calls)


class PublishSignatureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.tools = FakeTools(self.root)
        self.keys = self.tools.keys_file()
        self.signature = self.root / 'SHA256SUMS.txt.minisig'
        self.write(f'mag-recomp release {TAG} source {REVISION}')

    def write(self, comment, secret=None, data=None, prehashed=True):
        self.signature.write_text(signer.sign(secret or self.tools.secret,
                                              self.tools.files['SHA256SUMS.txt'] if data is None else data,
                                              comment, prehashed=prehashed))

    def publish(self):
        return publisher.publish_signature(self.signature, TAG, REPOSITORY, self.tools, self.keys)

    def uploads(self):
        return [argv for argv in self.tools.calls if argv[:3] == ['gh', 'release', 'upload']]

    def test_verified_signature_is_uploaded_once(self):
        self.assertEqual(self.publish()['source_revision'], REVISION)
        self.assertEqual(len(self.uploads()), 1)
        with self.assertRaisesRegex(publisher.PublicationError, 'already has'):
            self.publish()
        self.assertEqual(len(self.uploads()), 1)

    def test_bad_signatures_are_refused(self):
        cases = {
            'other tag': lambda: self.write(f'mag-recomp release v1.2.4 source {REVISION}'),
            'other commit': lambda: self.write(f'mag-recomp release {TAG} source {"f" * 40}'),
            'preview comment': lambda: self.write(f'mag-recomp preview preview-3 source {REVISION}'),
            'other data': lambda: self.write(f'mag-recomp release {TAG} source {REVISION}', data=b'other\n'),
            'unknown key': lambda: self.write(f'mag-recomp release {TAG} source {REVISION}',
                                              secret=signer.keypair(b'stranger')[0]),
            'legacy': lambda: self.write(f'mag-recomp release {TAG} source {REVISION}', prehashed=False),
            'oversized': lambda: self.signature.write_text('x' * 2000),
        }
        for name, change in cases.items():
            with self.subTest(case=name):
                change()
                with self.assertRaises(publisher.PublicationError):
                    self.publish()
                self.assertFalse(self.uploads())

    def test_incomplete_or_unpublished_release_is_refused(self):
        original = json.loads(json.dumps(self.tools.release))
        cases = {
            'missing asset': lambda release: release['assets'].pop(),
            'extra asset': lambda release: release['assets'].append({'name': 'notes.txt', 'size': 1}),
            'draft': lambda release: release.update(draft=True),
            'immutable': lambda release: release.update(immutable=True),
            'changed size': lambda release: release['assets'][0].update(size=1),
            'changed digest': lambda release: release['assets'][0].update(digest='sha256:' + '0' * 64),
        }
        for name, change in cases.items():
            with self.subTest(case=name):
                self.tools.release = json.loads(json.dumps(original))
                change(self.tools.release)
                with self.assertRaises(publisher.PublicationError):
                    self.publish()
                self.assertFalse(self.uploads())

    def test_signature_name_and_tag_shape(self):
        renamed = self.root / 'sums.minisig'
        shutil.copy(self.signature, renamed)
        with self.assertRaisesRegex(publisher.PublicationError, 'named'):
            publisher.publish_signature(renamed, TAG, REPOSITORY, self.tools, self.keys)
        with self.assertRaises(publisher.PublicationError):
            publisher.publish_signature(self.signature, 'preview-3', REPOSITORY, self.tools, self.keys)
        self.assertFalse(self.tools.calls)


class SignPreviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.tools = FakeTools(self.root, version='preview-42', kind='preview')
        self.set = self.tools.write_set(self.root / 'installer-set')
        self.key = self.root / 'throwaway.key'
        self.public = signer.write_public_key(self.root / 'throwaway.pub', self.tools.secret)
        self.output = io.StringIO()

    def sign(self, version='preview-42', revision=REVISION, public=None, key=None):
        argv = ['--directory', str(self.set), '--preview', '--version', version, '--source-revision', revision,
                '--key', str(key or self.key), '--public-key', str(public or self.public)]
        with contextlib.redirect_stdout(self.output), contextlib.redirect_stderr(self.output), \
                key_never_opened(key or self.key):
            return sign_release.main(argv, run=self.tools)

    def test_preview_set_is_signed_locally_and_verified_with_the_given_key(self):
        self.assertEqual(self.sign(), 0, self.output.getvalue())
        self.assertEqual(self.tools.commands(), [['minisign', '-v'], ['minisign', '-S']])
        text = (self.set / 'SHA256SUMS.txt.minisig').read_text()
        comment = f'mag-recomp preview preview-42 source {REVISION}'
        self.assertIn('trusted comment: ' + comment + '\n', text)
        minisign = sign_release.minisign
        self.assertEqual(minisign.verify(self.tools.files['SHA256SUMS.txt'], text, [self.public.read_text()]), comment)
        # A preview signature never checks as a release one.
        with self.assertRaises(minisign.MinisignError):
            minisign.check_trusted_comment(comment, 'release', 'preview-42', REVISION)
        # Signing again would replace the signature: refused.
        self.assertEqual(self.sign(), 2)

    def test_preview_refusals(self):
        other = signer.write_public_key(self.root / 'other.pub', signer.keypair(b'other')[0])
        self.assertEqual(self.sign(public=other), 2)
        self.assertFalse((self.set / 'SHA256SUMS.txt.minisig').exists())
        self.tools.calls.clear()
        for kwargs in ({'version': 'preview-43'}, {'revision': 'f' * 40}, {'version': 'v1.2.3'},
                       {'key': ROOT / 'throwaway.key'}):
            with self.subTest(kwargs=kwargs):
                self.assertEqual(self.sign(**kwargs), 2)
                self.assertFalse([argv for argv in self.tools.calls if argv[1] == '-S'])
        release = FakeTools(self.root, kind='release')
        shutil.rmtree(self.set)
        release.write_set(self.set)
        self.assertEqual(self.sign(version=TAG), 2)


MINISIGN = shutil.which('minisign')


@unittest.skipUnless(MINISIGN, 'the minisign command is not installed')
class RealMinisignSigningTests(unittest.TestCase):
    """Real minisign with a throwaway key it generates; `gh` stays fake."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        subprocess.run([MINISIGN, '-G', '-W', '-p', str(self.root / 't.pub'), '-s', str(self.root / 't.key')],
                       check=True, timeout=60, stdin=subprocess.DEVNULL, capture_output=True)
        self.public = (self.root / 't.pub').read_text()

    def hybrid(self, tools):
        def run(argv, **kwargs):
            if argv[0] == 'minisign':
                tools.calls.append(list(argv))
                return subprocess.run([MINISIGN, *argv[1:]], stdin=subprocess.DEVNULL, **kwargs)
            return tools(argv, **kwargs)
        return run

    def test_release_signed_by_real_minisign_verifies_and_uploads(self):
        tools = FakeTools(self.root)
        key_id, public_key_line = self.public.splitlines()[0].split()[-1], self.public.splitlines()[1]
        keys = self.root / 'update-signing.json'
        keys.write_text(json.dumps({'schema_version': 1, 'repository': REPOSITORY,
                                    'keys': [{'id': key_id, 'role': 'release', 'public_key': public_key_line}]}))
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            code = sign_release.main(['--tag', TAG, '--key', str(self.root / 't.key'), '--upload'],
                                     run=self.hybrid(tools), trusted_keys=keys)
        self.assertEqual(code, 0, output.getvalue())
        self.assertEqual(len([argv for argv in tools.calls if argv[:3] == ['gh', 'release', 'upload']]), 1)

    def test_preview_signed_by_real_minisign_verifies(self):
        tools = FakeTools(self.root, version='preview-42', kind='preview')
        directory = tools.write_set(self.root / 'set')
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            code = sign_release.main(['--directory', str(directory), '--preview', '--version', 'preview-42',
                                      '--source-revision', REVISION, '--key', str(self.root / 't.key'),
                                      '--public-key', str(self.root / 't.pub')], run=self.hybrid(tools))
        self.assertEqual(code, 0, output.getvalue())
        text = (directory / 'SHA256SUMS.txt.minisig').read_text()
        self.assertEqual(sign_release.minisign.parse_signature(text).algorithm, b'ED')


if __name__ == '__main__':
    unittest.main()
