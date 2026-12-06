"""Attach a verified release installer set to its existing GitHub release.

With `--directory` (CI's publish job) it uploads the exact set once and never replaces or deletes
an asset. With `--signature` (tools/sign_release.py --upload, on the user's own computer) it allows
exactly one later upload, `SHA256SUMS.txt.minisig`: only when the release already carries the full
set and no signature, and the signature verifies over the release's own SHA256SUMS.txt with a
committed public key and names this tag and its source commit.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import quote

INSTALLER_ROOT = Path(__file__).resolve().parents[1]
if str(INSTALLER_ROOT) not in sys.path:
    sys.path.insert(0, str(INSTALLER_ROOT))

from mag_installer import minisign, release_policy  # noqa: E402

SUMS = 'SHA256SUMS.txt'
MANIFEST = 'RELEASE-ASSETS.json'
SIGNATURE = 'SHA256SUMS.txt.minisig'
MAX_SUMS = minisign.MAX_SIGNED_DATA_BYTES
MAX_MANIFEST = 65536
# The committed public keys, at the root of the source checkout this script belongs to.
TRUSTED_KEYS = INSTALLER_ROOT.parent / 'profiles' / 'update-signing.json'


class PublicationError(ValueError):
    pass


def _digest(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def _ordinary(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
        raise PublicationError('Release attachments must be ordinary files, without links')


def archive_names(version, preview=False, policy=release_policy.LEGACY):
    """The exact per-platform archive names of one set."""
    suffix = '-preview' if preview else ''
    return {f'mag-installer-{version}-{host}{suffix}' + ('.tar.gz' if host.startswith('linux-') else '.zip')
            for host in release_policy.targets(policy)}


def set_names(version, preview=False, policy=release_policy.LEGACY):
    """The archives, their `.sha256` companions and SHA256SUMS.txt (not RELEASE-ASSETS.json)."""
    archives = archive_names(version, preview, policy)
    return archives | {name + '.sha256' for name in archives} | {SUMS}


def _manifest_policy(manifest):
    try:
        return release_policy.manifest_policy(manifest)
    except release_policy.PolicyError as exc:
        raise PublicationError(str(exc)) from exc


def check_signing_inputs(sums, manifest_data, version, kind):
    """Check SHA256SUMS.txt against RELEASE-ASSETS.json for one set; return its source commit.

    The manifest must name exactly this version and kind, its record of SHA256SUMS.txt must match
    the bytes, and the sums must hold exactly one `<sha256>  <name>` line for each of the source-selected
    platform archives, agreeing with the manifest's hashes.
    """
    if kind not in ('release', 'preview'):
        raise PublicationError('Unknown set kind')
    if not isinstance(sums, bytes) or not 0 < len(sums) <= MAX_SUMS:
        raise PublicationError(f'{SUMS} is missing or larger than {MAX_SUMS} bytes')
    if not isinstance(manifest_data, bytes) or not 0 < len(manifest_data) <= MAX_MANIFEST:
        raise PublicationError(f'{MANIFEST} is missing or unexpectedly large')
    try:
        manifest = json.loads(manifest_data.decode('utf-8'))
        text = sums.decode('ascii')
    except (UnicodeError, ValueError) as exc:
        raise PublicationError('Invalid release attachment manifest or checksum list') from exc
    if (not isinstance(manifest, dict) or manifest.get('version') != version or manifest.get('kind') != kind
            or not isinstance(manifest.get('source_revision'), str)
            or not re.fullmatch(r'[0-9a-f]{40}', manifest['source_revision'])):
        raise PublicationError(f'{MANIFEST} does not name this {kind} {version} and a full source commit')
    policy = _manifest_policy(manifest)
    records = manifest.get('files')
    names = set_names(version, kind == 'preview', policy)
    if (not isinstance(records, list) or len(records) != len(names)
            or any(not isinstance(record, dict) or not isinstance(record.get('name'), str)
                   or not isinstance(record.get('sha256'), str) or type(record.get('size')) is not int
                   for record in records)
            or {record['name'] for record in records} != names):
        raise PublicationError(f'{MANIFEST} must list the exact per-platform set')
    by_name = {record['name']: record for record in records}
    if by_name[SUMS]['size'] != len(sums) or by_name[SUMS]['sha256'] != hashlib.sha256(sums).hexdigest():
        raise PublicationError(f'{SUMS} differs from the hash {MANIFEST} records for it')
    lines = text.split('\n')
    if lines[-1] != '':
        raise PublicationError(f'{SUMS} must end with a newline')
    seen = {}
    for line in lines[:-1]:
        match = re.fullmatch(r'([0-9a-f]{64})  (\S+)', line)
        if not match or match.group(2) in seen:
            raise PublicationError(f'Unexpected line in {SUMS}')
        seen[match.group(2)] = match.group(1)
    if set(seen) != archive_names(version, kind == 'preview', policy) or any(version not in name for name in seen):
        raise PublicationError(f'{SUMS} must hold exactly the source-selected platform archives of {version}')
    if any(by_name[name]['sha256'] != digest for name, digest in seen.items()):
        raise PublicationError(f'{SUMS} and {MANIFEST} disagree on an archive hash')
    return manifest['source_revision']


def _check_identity(tag, repository):
    if not isinstance(tag, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,79}', tag):
        raise PublicationError('Release version must be a simple tag, at most 80 characters')
    if not isinstance(repository, str) or not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repository):
        raise PublicationError('Expected the current GitHub owner/repository')


def release_metadata(tag, repository, run=subprocess.run):
    """The existing, published and mutable release of `tag`, with its asset list."""
    _check_identity(tag, repository)
    endpoint = f'repos/{repository}/releases/tags/{quote(tag, safe="")}'
    result = run(['gh', 'api', '--method', 'GET', endpoint], check=False,
                 capture_output=True, text=True, timeout=30)
    if result.returncode:
        raise PublicationError('Cannot inspect the existing GitHub release')
    try:
        release = json.loads(result.stdout)
    except (ValueError, TypeError) as exc:
        raise PublicationError('GitHub returned invalid release metadata') from exc
    if (not isinstance(release, dict) or release.get('tag_name') != tag
            or release.get('draft') is not False
            or type(release.get('immutable')) is not bool):
        raise PublicationError('Release identity, publication state or mutability is unknown')
    if release['immutable']:
        raise PublicationError('Release is immutable; attach installers to a draft before publishing')
    existing = release.get('assets')
    if (not isinstance(existing, list) or any(not isinstance(item, dict) for item in existing)
            or any(not isinstance(item.get('name'), str) for item in existing)):
        raise PublicationError('Cannot inspect existing release assets')
    return release


def download_signing_inputs(tag, repository, destination, run=subprocess.run):
    """Download the release's SHA256SUMS.txt and RELEASE-ASSETS.json into an empty folder."""
    _check_identity(tag, repository)
    destination = Path(destination)
    if destination.is_symlink() or not destination.is_dir() or any(destination.iterdir()):
        raise PublicationError('Signing inputs are downloaded into a new, empty folder')
    result = run(['gh', 'release', 'download', tag, '--repo', repository, '--pattern', SUMS,
                  '--pattern', MANIFEST, '--dir', str(destination)], check=False, timeout=120)
    if result.returncode:
        raise PublicationError(f'Cannot download {SUMS} and {MANIFEST} from the release')
    if {path.name for path in destination.iterdir()} != {SUMS, MANIFEST}:
        raise PublicationError(f'The release download holds more or less than {SUMS} and {MANIFEST}')
    data = {}
    for name, limit in ((SUMS, MAX_SUMS), (MANIFEST, MAX_MANIFEST)):
        path = destination / name
        _ordinary(path)
        if path.stat().st_size > limit:
            raise PublicationError(f'{name} is unexpectedly large')
        data[name] = path.read_bytes()
    return data[SUMS], data[MANIFEST]


def read_signature(path):
    """The bytes of an ordinary `.minisig` file of at most 1 KiB."""
    path = Path(path)
    _ordinary(path)
    if path.stat().st_size > minisign.MAX_SIGNATURE_BYTES:
        raise PublicationError(f'{SIGNATURE} is larger than {minisign.MAX_SIGNATURE_BYTES} bytes')
    return path.read_bytes()


def committed_keys(path=TRUSTED_KEYS):
    """The committed public keys; refuses an invalid or empty list."""
    try:
        profile = minisign.load_signing_profile(path)
    except minisign.MinisignError as exc:
        raise PublicationError(f'Cannot read the committed public keys: {exc}') from exc
    if not profile['keys']:
        raise PublicationError('profiles/update-signing.json lists no public keys yet; add them first '
                               '(installer/docs/release-packaging.md, "Update signing keys")')
    return profile


def publish_signature(signature, tag, repository, run=subprocess.run, trusted_keys=TRUSTED_KEYS):
    """Attach SHA256SUMS.txt.minisig, the one asset that may follow the installer set.

    Refuses unless the release is published and mutable, carries exactly the verified set and no
    signature yet, and the signature verifies over the release's own SHA256SUMS.txt with a
    committed public key and names this tag and its source commit. Never replaces an asset.
    """
    _check_identity(tag, repository)
    if not minisign.RELEASE_TAG.fullmatch(tag):
        raise PublicationError('Only a vX.Y.Z release is signed')
    signature = Path(signature).absolute()
    if signature.name != SIGNATURE:
        raise PublicationError(f'The signature asset is named {SIGNATURE}')
    text = read_signature(signature)
    keys = committed_keys(trusted_keys)['keys']
    release = release_metadata(tag, repository, run)
    names = {item['name'] for item in release['assets']}
    if SIGNATURE in names:
        raise PublicationError(f'The release already has {SIGNATURE}; refusing to replace it')
    work = Path(tempfile.mkdtemp(prefix='mag-signature-check-'))
    try:
        sums, manifest_data = download_signing_inputs(tag, repository, work, run)
        source_revision = check_signing_inputs(sums, manifest_data, tag, 'release')
        if names != set_names(tag, policy=_manifest_policy(json.loads(manifest_data))) | {MANIFEST}:
            raise PublicationError('The release must carry exactly the verified installer set before it is signed')
        records = {record['name']: record for record in json.loads(manifest_data)['files']}
        for item in release['assets']:
            record = records.get(item['name'])
            digest = item.get('digest')
            if record and (item.get('size') != record['size']
                           or (digest is not None and digest != 'sha256:' + record['sha256'])):
                raise PublicationError(f'Release asset {item["name"]} differs from {MANIFEST}')
        try:
            comment = minisign.verify(sums, text, keys)
            minisign.check_trusted_comment(comment, 'release', tag, source_revision)
        except minisign.MinisignError as exc:
            raise PublicationError(f'The signature does not verify: {exc}') from exc
    finally:
        shutil.rmtree(work, ignore_errors=True)
    result = run(['gh', 'release', 'upload', tag, '--repo', repository, str(signature)],
                 check=False, timeout=120)
    if result.returncode:
        raise PublicationError('GitHub rejected the signature upload; no asset was replaced')
    return {'tag': tag, 'source_revision': source_revision, 'uploaded': SIGNATURE}


def publish(directory, tag, repository, source_revision, run=subprocess.run):
    _check_identity(tag, repository)
    if not re.fullmatch(r'[0-9a-f]{40}', source_revision):
        raise PublicationError('Expected the checked-out source commit SHA')
    directory = Path(directory).absolute()
    if directory.is_symlink() or not directory.is_dir():
        raise PublicationError('Release directory must be an ordinary local directory')
    manifest_path = directory / MANIFEST
    _ordinary(manifest_path)
    if manifest_path.stat().st_size > MAX_MANIFEST:
        raise PublicationError('Release attachment manifest is unexpectedly large')
    try:
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise PublicationError('Invalid release attachment manifest') from exc
    if (not isinstance(manifest, dict) or manifest.get('version') != tag
            or manifest.get('source_revision') != source_revision
            or manifest.get('kind') != 'release'):
        raise PublicationError('Only release assets bound to this tag and commit may be uploaded')
    expected = set_names(tag, policy=_manifest_policy(manifest))
    records = manifest.get('files')
    if (not isinstance(records, list) or len(records) != len(expected)
            or any(not isinstance(record, dict) for record in records)
            or any(not isinstance(record.get('name'), str) for record in records)
            or {record.get('name') for record in records} != expected):
        raise PublicationError('Release manifest must contain the exact per-platform attachment set')
    if {path.name for path in directory.iterdir()} != expected | {MANIFEST}:
        raise PublicationError('Unexpected file or directory in release attachments')
    for record in records:
        path = directory / record['name']
        _ordinary(path)
        if (type(record.get('size')) is not int or record['size'] < 1
                or path.stat().st_size != record['size']
                or not isinstance(record.get('sha256'), str)
                or not re.fullmatch(r'[0-9a-f]{64}', record['sha256'])
                or _digest(path) != record['sha256']):
            raise PublicationError('Release attachment bytes differ from the verified set')

    # Revalidate archive contents at the publication boundary, after retrieval.
    validator = Path(__file__).with_name('release_installer.py')
    result = run([sys.executable, str(validator), 'verify-set', '--directory', str(directory),
                  '--version', tag, '--source-revision', source_revision],
                 check=False, timeout=120)
    if result.returncode:
        raise PublicationError('Release archive verification refused publication')

    release = release_metadata(tag, repository, run)
    upload_names = expected | {MANIFEST}
    if any(item.get('name') in upload_names | {SIGNATURE} for item in release['assets']):
        raise PublicationError('Installer assets already exist; refusing to replace or delete them')
    paths = [str(directory / name) for name in sorted(upload_names)]
    result = run(['gh', 'release', 'upload', tag, '--repo', repository, *paths],
                 check=False, timeout=300)
    if result.returncode:
        raise PublicationError('GitHub rejected upload; existing assets were not replaced or deleted')
    return sorted(upload_names)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--directory', type=Path, help='the verified installer set to attach')
    mode.add_argument('--signature', type=Path, help=f'a verified {SIGNATURE} to attach afterwards')
    parser.add_argument('--tag', required=True)
    parser.add_argument('--source-revision', help='the release source commit (with --directory)')
    args = parser.parse_args(argv)
    repository = os.environ.get('GH_REPO', '')
    try:
        if args.signature is not None:
            if args.source_revision is not None:
                raise PublicationError('A signature names its source commit itself')
            publish_signature(args.signature, args.tag, repository)
            event = {'event': 'release-signature-uploaded', 'files': [SIGNATURE]}
        else:
            if args.source_revision is None:
                raise PublicationError('--source-revision is required with --directory')
            event = {'event': 'installer-assets-uploaded',
                     'files': publish(args.directory, args.tag, repository, args.source_revision)}
    except (PublicationError, OSError, subprocess.SubprocessError) as exc:
        print(f'Installer publication refused: {exc}', file=sys.stderr)
        return 2
    print(json.dumps(event))
    return 0


if __name__ == '__main__':
    sys.exit(main())
