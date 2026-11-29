"""Acquire the retail update inputs without installing or opening their archives."""
from __future__ import annotations

import http.client
import json
import os
from pathlib import Path
import re
import urllib.error
import urllib.parse
import urllib.request

from .build_cache import _FileLock
from .model import InstallerError, keys, positive_int, relative_path, sha256, string
from .safety import contained, file_digest
from .tools import NETWORK_ATTEMPTS, _RedirectPolicy, _USER_AGENT, _certificate_error, tls_context


_CATALOG = 'profiles/retail-v2.12-updates.json'
_BUCKET = 'https://action-update-pkgs-035326208058-us-west-2-an.s3.us-west-2.amazonaws.com/'
_TARGET = 'retail-v2.12'
_PKG = 'UP9000-BCUS98110_00-MAGPATCH00000001-A0212-V0100-PE.pkg'
_LEVELS = (0, 445230, 465304, 467225, 489979)
_CHUNK = 256 * 1024


def _load_catalog(root: Path, *, allow_loopback: bool) -> dict:
    try:
        catalog = json.loads(contained(root, _CATALOG).read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise InstallerError('Could not read the trusted retail 2.12 update catalog') from exc
    keys(catalog, ('schema', 'target', 'base_url', 'update_pkg', 'patches'))
    if type(catalog['schema']) is not int or catalog['schema'] != 1 or catalog['target'] != _TARGET:
        raise InstallerError('Unsupported retail 2.12 update catalog')
    url = catalog['base_url']
    string(url, 'update bucket URL')
    try:
        parsed = urllib.parse.urlsplit(url)
        loopback = (parsed.scheme == 'http' and parsed.hostname in ('127.0.0.1', '::1')
                    and parsed.port is not None and parsed.path == '/' and
                    parsed.username is None and parsed.password is None and
                    not parsed.query and not parsed.fragment)
    except ValueError as exc:
        raise InstallerError('Invalid update bucket URL') from exc
    if url != _BUCKET and not (allow_loopback and loopback):
        raise InstallerError('Retail 2.12 downloads require the pinned HTTPS update bucket')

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
    return _load_catalog(root, allow_loopback=False)


def _progress(events, event, entry, **fields):
    events({'event': event, 'tool': entry['name'], 'name': entry['name'], **fields})


def _private_file(path, flags):
    return os.open(path, flags | getattr(os, 'O_NOFOLLOW', 0), 0o600)


def _write_body(read, partial, mode, offset, entry, token, events):
    token.check()
    count = offset
    with open(partial, mode, opener=_private_file) as target:
        while True:
            token.check()
            # One extra byte detects an oversized body even without Content-Length.
            block = read(min(_CHUNK, entry['size'] - count + 1))
            if not block:
                break
            count += len(block)
            if count > entry['size']:
                target.close()
                partial.unlink()
                raise InstallerError(f'Update exceeds its pinned size: {entry["name"]}')
            target.write(block)
            _progress(events, 'download', entry, bytes=count, total=entry['size'])
        target.flush()
        os.fsync(target.fileno())
    token.check()
    return count


def _fetch(opener, url, partial, offset, entry, token, events):
    headers = {'User-Agent': _USER_AGENT, 'Accept-Encoding': 'identity'}
    if offset:
        headers['Range'] = f'bytes={offset}-'
    request = urllib.request.Request(url, headers=headers)
    with opener.open(request, timeout=30) as response:
        ranges = response.headers.get_all('Content-Range', [])
        lengths = response.headers.get_all('Content-Length', [])
        encodings = response.headers.get_all('Content-Encoding', [])
        transfers = response.headers.get_all('Transfer-Encoding', [])
        if encodings and encodings != ['identity']:
            raise InstallerError('Unexpected Content-Encoding for the pinned update')
        if transfers and ([value.lower() for value in transfers] != ['chunked'] or lengths):
            raise InstallerError('Ambiguous HTTP framing for the pinned update')

        if response.status == 200:
            if ranges:
                raise InstallerError('Unexpected Content-Range on a full update response')
            offset = 0
        elif response.status == 206 and offset:
            expected_range = f'bytes {offset}-{entry["size"] - 1}/{entry["size"]}'
            if ranges != [expected_range]:
                raise InstallerError('Update server returned an invalid Content-Range')
        else:
            raise InstallerError(f'Unexpected update HTTP status {response.status}')

        expected_length = entry['size'] - offset
        if lengths and (len(lengths) != 1 or not re.fullmatch(r'[0-9]+', lengths[0])
                        or lengths[0].lstrip('0') != str(expected_length)):
            raise InstallerError('Update server Content-Length differs from the pinned size')
        # read1 preserves progress on a connection that closes mid-chunk.
        mode = 'ab' if offset else 'wb'
        count = _write_body(response.read1, partial, mode, offset, entry, token, events)
        if count != entry['size']:
            raise ConnectionError('Update response ended before its pinned size')


def _download(opener, url, partial, entry, token, events):
    for attempt in range(1, NETWORK_ATTEMPTS + 1):
        token.check()
        offset = partial.stat().st_size if partial.exists() else 0
        try:
            _fetch(opener, url, partial, offset, entry, token, events)
            return
        except urllib.error.HTTPError as exc:
            exc.close()
            detail = f'HTTP {exc.code}'
            if exc.code in (401, 403):
                raise InstallerError(f'Update download unavailable ({detail}): {entry["name"]}. '
                                     'Use a local folder containing the matching retail update files.') from exc
            if exc.code not in (408, 429) and not 500 <= exc.code < 600:
                raise InstallerError(f'Update download failed ({detail}): {entry["name"]}') from exc
            failure = exc
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, ConnectionError) as exc:
            token.check()
            if _certificate_error(exc):
                raise InstallerError('The update bucket HTTPS certificate could not be verified') from exc
            detail = str(exc)
            failure = exc
        if attempt == NETWORK_ATTEMPTS:
            raise InstallerError(f'Update download interrupted: {entry["name"]} ({detail}). '
                                 'Retry to resume.') from failure
        _progress(events, 'download-retry', entry, attempt=attempt + 1, detail=detail)


def _matches(path, entry, token):
    return (path.stat().st_size == entry['size']
            and file_digest(path, token, entry['size']) == (entry['size'], entry['sha256']))


def _acquire_entry(get_opener, base_url, cache, local_dir, entry, token, events):
    token.check()
    digest = entry['sha256']
    blob = contained(cache, f'{digest}.blob')
    partial = contained(cache, f'{digest}.part')
    lock = _FileLock(contained(cache, f'{digest}.lock'))
    lock.acquire(token)
    try:
        token.check()
        if blob.exists():
            if not blob.is_file():
                raise InstallerError('Update cache collision is not a regular file')
            if _matches(blob, entry, token):
                _progress(events, 'cache-hit', entry)
                return blob
            blob.unlink()
        if partial.exists():
            if not partial.is_file() or partial.stat().st_nlink != 1:
                raise InstallerError('Update partial must be an ordinary, unlinked cache file')
            if partial.stat().st_size >= entry['size']:
                # Cancellation can leave the last chunk written but unpublished.
                if _matches(partial, entry, token):
                    partial.replace(blob)
                    _progress(events, 'update-verified', entry)
                    return blob
                partial.unlink()

        if local_dir is not None:
            source = contained(local_dir, entry['name'])
            if not source.is_file():
                raise InstallerError(f'Missing required local update: {entry["name"]}')
            if source.stat().st_size != entry['size']:
                raise InstallerError(f'Local update differs from its pinned size: {entry["name"]}')
            with source.open('rb') as stream:
                _write_body(stream.read, partial, 'wb', 0, entry, token, events)
        else:
            url = base_url + urllib.parse.quote(entry['name'], safe='')
            _download(get_opener(), url, partial, entry, token, events)

        if not _matches(partial, entry, token):
            partial.unlink()
            raise InstallerError(f'Update failed SHA-256 or size verification: {entry["name"]}')
        token.check()
        partial.replace(blob)
        _progress(events, 'update-verified', entry)
        return blob
    finally:
        lock.release()


def acquire_updates(root, cache, token, events, local_dir=None, *, allow_loopback=False) -> dict[str, Path]:
    """Return five verified cache blobs by original basename; retain resumable partials."""
    token.check()
    catalog = _load_catalog(Path(root), allow_loopback=allow_loopback)
    cache = Path(cache).absolute()
    if cache.is_symlink():
        raise InstallerError('Update cache root must not be a symlink')
    if local_dir is not None:
        local_dir = Path(local_dir).absolute()
        if not local_dir.is_dir() or local_dir.is_symlink():
            raise InstallerError('Select an existing ordinary update folder')

    opener = None

    def get_opener():
        nonlocal opener
        if opener is None:
            opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=tls_context()),
                                                _RedirectPolicy(allow_loopback))
        return opener

    try:
        cache.mkdir(mode=0o700, parents=True, exist_ok=True)
        return {entry['name']: _acquire_entry(get_opener, catalog['base_url'], cache,
                                              local_dir, entry, token, events)
                for entry in [catalog['update_pkg'], *catalog['patches']]}
    except OSError as exc:
        raise InstallerError(f'Could not access retail update inputs or the cache ({exc})') from exc
