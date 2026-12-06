"""Sign a release's SHA256SUMS.txt with minisign, offline, on the user's own computer.

    python3 tools/sign_release.py --tag vX.Y.Z --key PATH/TO/mag-release.key [--upload]

The script downloads SHA256SUMS.txt and RELEASE-ASSETS.json from the published release with `gh`,
checks that they describe exactly this tag's source-selected platform archives, prints what will be signed,
and runs `minisign -S` with the trusted comment `mag-recomp release <tag> source <commit>`. minisign
itself asks for the key's password: this script never opens, reads, copies or logs the key file
and never reads a password. It then verifies the signature with the committed public keys
(profiles/update-signing.json) and, only with --upload, attaches SHA256SUMS.txt.minisig to the
release without replacing anything (installer/scripts/publish_release.py --signature).

CI's preview runs use the local mode with a throwaway key made in the job, never a real one:

    python3 tools/sign_release.py --directory SET --preview --version preview-N \\
        --source-revision COMMIT --key THROWAWAY.key --public-key THROWAWAY.pub

See installer/docs/release-packaging.md ("Signing a release").
"""
from __future__ import annotations

import argparse
import importlib.util
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PUBLISHER_PATH = ROOT / 'installer' / 'scripts' / 'publish_release.py'
TRUSTED_KEYS = ROOT / 'profiles' / 'update-signing.json'


def _load_publisher():
    spec = importlib.util.spec_from_file_location('mag_publish_release', PUBLISHER_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


publisher = _load_publisher()
minisign = publisher.minisign
SUMS, MANIFEST, SIGNATURE = publisher.SUMS, publisher.MANIFEST, publisher.SIGNATURE


class SigningError(ValueError):
    pass


def _inside(path, folder):
    try:
        path.relative_to(folder)
        return True
    except ValueError:
        return False


def check_key_location(key):
    """Refuse a key path inside this working tree. The key itself is never opened or examined."""
    if not key:
        raise SigningError('--key names the minisign secret key file')
    tree = Path(os.path.realpath(ROOT))
    for candidate in (Path(os.path.abspath(key)), Path(os.path.realpath(key))):
        if _inside(candidate, tree) or _inside(candidate, ROOT):
            raise SigningError('The secret key must live outside the repository working tree')
    return str(key)


def minisign_flags(run=subprocess.run, command='minisign'):
    """The flags that make this minisign write prehashed (`ED`) signatures."""
    try:
        result = run([command, '-v'], check=False, capture_output=True, text=True, timeout=30)
    except OSError as exc:
        raise SigningError('minisign is not installed (version 0.11 or later is recommended)') from exc
    match = re.search(r'minisign\s+(\d+)\.(\d+)', f'{result.stdout or ""}\n{result.stderr or ""}')
    if not match:
        raise SigningError('Cannot tell which minisign version is installed')
    version = int(match.group(1)), int(match.group(2))
    if version < (0, 8):
        raise SigningError('minisign 0.8 or later is needed for prehashed signatures')
    # 0.11 made prehashed signatures the default; earlier versions need -H.
    return [] if version >= (0, 11) else ['-H']


def sign_file(key, data_path, signature_path, comment, run=subprocess.run, command='minisign'):
    """Run minisign; it reads the key and asks for its password on the terminal itself."""
    flags = minisign_flags(run, command)
    argv = [command, '-S', *flags, '-s', key, '-m', str(data_path), '-x', str(signature_path), '-t', comment]
    result = run(argv, check=False, timeout=600)
    if result.returncode:
        raise SigningError('minisign did not sign the checksum list')
    if not signature_path.is_file():
        raise SigningError('minisign wrote no signature')
    return publisher.read_signature(signature_path)


def _verify(sums, signature, keys, kind, version, source_revision):
    try:
        comment = minisign.verify(sums, signature, keys)
        minisign.check_trusted_comment(comment, kind, version, source_revision)
    except minisign.MinisignError as exc:
        raise SigningError(f'The new signature does not verify with the expected public keys: {exc}') from exc
    return minisign.key_id_hex(minisign.parse_signature(signature).key_id)


def _show(kind, version, source_revision, sums, comment):
    print(f'Signing the {kind} {version}, source commit {source_revision}.')
    print(f'{SUMS}:')
    print(sums.decode('ascii'), end='')
    print(f'Trusted comment: {comment}')
    sys.stdout.flush()


def sign_release(tag, key, upload=False, run=subprocess.run, trusted_keys=TRUSTED_KEYS, command='minisign',
                 work_parent=None):
    """Download, check, sign and verify one release's SHA256SUMS.txt; upload only when asked."""
    if not isinstance(tag, str) or not minisign.RELEASE_TAG.fullmatch(tag):
        raise SigningError('--tag must be a release tag such as v1.2.3')
    key = check_key_location(key)
    profile = publisher.committed_keys(trusted_keys)
    repository = profile['repository']
    work = Path(tempfile.mkdtemp(prefix=f'mag-sign-{tag}-', dir=work_parent))
    downloads = work / 'release'
    downloads.mkdir()
    sums, manifest = publisher.download_signing_inputs(tag, repository, downloads, run)
    source_revision = publisher.check_signing_inputs(sums, manifest, tag, 'release')
    comment = minisign.release_comment(tag, source_revision)
    _show('release', tag, source_revision, sums, comment)
    signature_path = work / SIGNATURE
    signature = sign_file(key, downloads / SUMS, signature_path, comment, run, command)
    key_id = _verify(sums, signature, profile['keys'], 'release', tag, source_revision)
    print(f'The signature verifies with committed key {key_id}.')
    if not upload:
        print(f'Not uploaded. The signature is {signature_path}; to attach it, run this again with --upload, or:')
        print(f'  GH_REPO={repository} python3 installer/scripts/publish_release.py --signature {signature_path} --tag {tag}')
        return {'tag': tag, 'source_revision': source_revision, 'key_id': key_id, 'signature': str(signature_path),
                'uploaded': False}
    publisher.publish_signature(signature_path, tag, repository, run, trusted_keys)
    print(f'Uploaded {SIGNATURE} to {repository} {tag}.')
    shutil.rmtree(work, ignore_errors=True)
    return {'tag': tag, 'source_revision': source_revision, 'key_id': key_id, 'uploaded': True}


def sign_preview(directory, version, source_revision, key, public_key, run=subprocess.run, command='minisign'):
    """Sign a local preview set (CI, with a throwaway key) and verify it with the given public key."""
    if not isinstance(version, str) or not minisign.PREVIEW_VERSION.fullmatch(version):
        raise SigningError('--version must be a preview version such as preview-123')
    if not isinstance(source_revision, str) or not minisign.REVISION.fullmatch(source_revision):
        raise SigningError('--source-revision must be the full lowercase source commit')
    key = check_key_location(key)
    public_key = Path(public_key)
    if public_key.is_symlink() or not public_key.is_file() or public_key.stat().st_size > 1024:
        raise SigningError('--public-key must be an ordinary .pub file')
    try:
        keys = [minisign.parse_public_key(public_key.read_bytes())]
    except minisign.MinisignError as exc:
        raise SigningError(f'Invalid --public-key: {exc}') from exc
    directory = Path(directory).absolute()
    if directory.is_symlink() or not directory.is_dir():
        raise SigningError('--directory must be an ordinary folder holding a verified preview set')
    signature_path = directory / SIGNATURE
    if signature_path.exists() or signature_path.is_symlink():
        raise SigningError(f'The set already has {SIGNATURE}')
    inputs = {}
    for name in (SUMS, MANIFEST):
        path = directory / name
        publisher._ordinary(path)
        if path.stat().st_size > publisher.MAX_MANIFEST:
            raise SigningError(f'{name} is unexpectedly large')
        inputs[name] = path.read_bytes()
    found = publisher.check_signing_inputs(inputs[SUMS], inputs[MANIFEST], version, 'preview')
    if found != source_revision:
        raise SigningError(f'{MANIFEST} names source commit {found}, not {source_revision}')
    comment = minisign.preview_comment(version, source_revision)
    _show('preview', version, source_revision, inputs[SUMS], comment)
    try:
        signature = sign_file(key, directory / SUMS, signature_path, comment, run, command)
        key_id = _verify(inputs[SUMS], signature, keys, 'preview', version, source_revision)
    except (SigningError, publisher.PublicationError):
        signature_path.unlink(missing_ok=True)
        raise
    print(f'The preview signature verifies with throwaway key {key_id}.')
    return {'version': version, 'source_revision': source_revision, 'key_id': key_id, 'signature': str(signature_path)}


def main(argv=None, run=subprocess.run, trusted_keys=TRUSTED_KEYS):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--key', required=True, help='the minisign secret key; only minisign opens it')
    parser.add_argument('--tag', help='the published release to sign (vX.Y.Z)')
    parser.add_argument('--upload', action='store_true', help=f'attach {SIGNATURE} to the release')
    parser.add_argument('--directory', type=Path, help='local mode: a verified preview set (CI only)')
    parser.add_argument('--preview', action='store_true', help='local mode: the set is a preview')
    parser.add_argument('--version', help='local mode: the preview version (preview-N)')
    parser.add_argument('--source-revision', help='local mode: the source commit of the preview set')
    parser.add_argument('--public-key', type=Path, help='local mode: the throwaway public key to verify with')
    args = parser.parse_args(argv)
    try:
        local = (args.directory, args.version, args.source_revision, args.public_key)
        if args.directory is not None or args.preview:
            if args.tag is not None or args.upload:
                raise SigningError('The local mode signs a preview set only; it takes no --tag and never uploads')
            if not args.preview or any(value is None for value in local):
                raise SigningError('The local mode needs --directory, --preview, --version, --source-revision '
                                   'and --public-key')
            sign_preview(args.directory, args.version, args.source_revision, args.key, args.public_key, run)
        else:
            if args.tag is None:
                raise SigningError('--tag names the release to sign')
            if any(value is not None for value in local):
                raise SigningError('--version, --source-revision and --public-key belong to the preview mode')
            sign_release(args.tag, args.key, args.upload, run, trusted_keys)
    except (SigningError, publisher.PublicationError, minisign.MinisignError, OSError,
            subprocess.SubprocessError) as exc:
        print(f'Signing refused: {exc}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
