"""Verify and privately copy local retail update inputs without opening their archives."""
from __future__ import annotations

import json
import os
from pathlib import Path

from .build_cache import _FileLock
from .model import InstallerError, keys, positive_int, relative_path, sha256
from .safety import contained, file_digest


_CATALOG = 'profiles/retail-v2.12-updates.json'
_TARGET = 'retail-v2.12'
_PKG = 'UP9000-BCUS98110_00-MAGPATCH00000001-A0212-V0100-PE.pkg'
_LEVELS = (0, 445230, 465304, 467225, 489979)
_CHUNK = 256 * 1024


def _load_catalog(root: Path) -> dict:
    try:
        catalog = json.loads(contained(root, _CATALOG).read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise InstallerError('Could not read the trusted retail 2.12 update catalog') from exc
    keys(catalog, ('schema', 'target', 'update_pkg', 'patches'))
    if type(catalog['schema']) is not int or catalog['schema'] != 1 or catalog['target'] != _TARGET:
        raise InstallerError('Unsupported retail 2.12 update catalog')
    package = catalog['update_pkg']
    patches = catalog['patches']
    keys(package, ('name', 'size', 'sha256'))
    if not isinstance(patches, list) or len(patches) != len(_LEVELS) - 1:
        raise InstallerError('The retail 2.12 catalog requires four patch archives')
    for patch in patches:
        keys(patch, ('name', 'size', 'sha256', 'requires', 'provides', 'member_count'))
    hashes = set()
    for entry in [package, *patches]:
        name = entry['name']
        if not isinstance(name, str) or '/' in name or '\\' in name:
            raise InstallerError('Update catalog entries must be original basenames')
        relative_path(name)
        positive_int(entry['size'], 'update size')
        sha256(entry['sha256'])
        if entry['sha256'] in hashes:
            raise InstallerError('Duplicate update catalog SHA-256')
        hashes.add(entry['sha256'])
    if package['name'] != _PKG:
        raise InstallerError('Unexpected retail 2.12 PKG basename')
    for patch, before, after in zip(patches, _LEVELS, _LEVELS[1:]):
        positive_int(patch['requires'], 'patch dependency', zero=True)
        positive_int(patch['provides'], 'patch version')
        positive_int(patch['member_count'], 'patch member count')
        if (patch['requires'], patch['provides']) != (before, after):
            raise InstallerError('Invalid retail 2.12 patch dependency order')
        if patch['name'] != f'patch_r{before:06d}_{after:06d}.psarc':
            raise InstallerError('Unexpected retail 2.12 patch basename')
    return catalog


def load_catalog(root: Path) -> dict:
    """Load the installer-owned retail 2.12 catalog from the resource root."""
    return _load_catalog(root)


def _progress(events, event, entry, **fields):
    events({'event': event, 'tool': entry['name'], 'name': entry['name'], **fields})


def _private_file(path, flags):
    return os.open(path, flags | getattr(os, 'O_NOFOLLOW', 0), 0o600)


def _write_body(read, partial, entry, token, events):
    token.check()
    count = 0
    with open(partial, 'wb', opener=_private_file) as target:
        while True:
            token.check()
            # One extra byte also detects a source that grows during the copy.
            block = read(min(_CHUNK, entry['size'] - count + 1))
            if not block:
                break
            count += len(block)
            if count > entry['size']:
                target.close()
                partial.unlink()
                raise InstallerError(f'Local update exceeds its pinned size: {entry["name"]}')
            target.write(block)
            _progress(events, 'local-copy', entry, bytes=count, total=entry['size'])
        target.flush()
        os.fsync(target.fileno())
    token.check()


def _matches(path, entry, token):
    return (path.stat().st_size == entry['size']
            and file_digest(path, token, entry['size']) == (entry['size'], entry['sha256']))


def _acquire_entry(cache, local_dir, entry, token, events):
    token.check()
    source = contained(local_dir, entry['name'])
    digest = entry['sha256']
    blob = contained(cache, f'{digest}.blob')
    partial = contained(cache, f'{digest}.part')
    lock = _FileLock(contained(cache, f'{digest}.lock'))
    lock.acquire(token, events, 'Waiting for another MAG installer that is copying the same 2.12 update file')
    try:
        token.check()
        if blob.exists():
            if not blob.is_file():
                raise InstallerError('Update cache collision is not a regular file')
            if _matches(blob, entry, token):
                if not _matches(source, entry, token):
                    raise InstallerError(f'Local update failed SHA-256 verification: {entry["name"]}')
                _progress(events, 'cache-hit', entry)
                return blob
            blob.unlink()
        if partial.exists():
            if not partial.is_file() or partial.stat().st_nlink != 1:
                raise InstallerError('Update partial must be an ordinary, unlinked cache file')
        # Local copies restart from the selected original after cancellation.
        with source.open('rb') as stream:
            _write_body(stream.read, partial, entry, token, events)

        if not _matches(partial, entry, token):
            partial.unlink()
            raise InstallerError(f'Update failed SHA-256 or size verification: {entry["name"]}')
        token.check()
        partial.replace(blob)
        _progress(events, 'update-verified', entry)
        return blob
    finally:
        lock.release()


def local_update_directory(local_dir) -> Path:
    """Require an explicit local source, even if a cache or prepared output exists."""
    if local_dir is None or not str(local_dir).strip():
        raise InstallerError('Choose a local update folder containing the original PKG and four PSARCs. '
                             'The installer does not download game files.')
    directory = Path(local_dir).expanduser().absolute()
    if not directory.is_dir() or directory.is_symlink():
        raise InstallerError('Select an existing ordinary local update folder')
    return directory


def acquire_updates(root, cache, token, events, local_dir=None) -> dict[str, Path]:
    """Return five verified private copies of explicitly selected local originals."""
    token.check()
    local_dir = local_update_directory(local_dir)
    catalog = _load_catalog(Path(root))
    cache = Path(cache).absolute()
    if cache.is_symlink():
        raise InstallerError('Update cache root must not be a symlink')
    entries = [catalog['update_pkg'], *catalog['patches']]
    try:
        missing = [entry['name'] for entry in entries
                   if not contained(local_dir, entry['name']).is_file()]
        if missing:
            raise InstallerError('Missing required local update files: ' + ', '.join(missing))
        for entry in entries:
            token.check()
            if contained(local_dir, entry['name']).stat().st_size != entry['size']:
                raise InstallerError(f'Local update differs from its pinned size: {entry["name"]}')
        cache.mkdir(mode=0o700, parents=True, exist_ok=True)
        return {entry['name']: _acquire_entry(cache, local_dir, entry, token, events)
                for entry in entries}
    except OSError as exc:
        raise InstallerError(f'Could not access local retail update inputs or the cache ({exc})') from exc
