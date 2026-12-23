"""Local PS3 package imports and game-data overlays; no content downloads."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import struct
import tempfile
import time

from .model import InstallerError, relative_path
from .platforms import private_temporary_directory
from .safety import contained, file_digest

TARGET = 'retail-v2.12'
HDD = 'dev_hdd0/game/BCUS98110/USRDIR/'
IMPORTED = 'local/additional-packages'
RECEIPT = 'additional-packages.json'
DLC_PROFILE = 'profiles/retail-v2.12-dlc.json'
MAX_PACKAGES = 256
MAX_ENTRIES = 100000
MAX_BYTES = 16 * 1024 ** 3
MAX_MEMBER_BYTES = 2 * 1024 ** 3
_METADATA = {'PARAM.SFO', 'ICON0.PNG', 'PIC0.PNG', 'PIC1.PNG', 'PIC2.PNG', 'PS3LOGO.DAT'}
# Trophy data (TROPDIR/<set>/TROPHY.TRP; the 2.12 update carries one). A console installs it into the
# player's trophy store, not the game folder; MAG reads none of it, so it is reported and skipped.
_TROPHIES = 'tropdir'
_CODE = {'.self', '.sprx', '.elf', '.prx', '.spu', '.exe', '.dll', '.dylib', '.so', '.o', '.a'}

# The SDK provides decryption; this adapter rejects names instead of sanitizing
# them, including duplicate names that could otherwise overwrite during extraction.
_DRIVER = r'''
import builtins, importlib.util, os, pathlib, re, struct, sys
helper, package, output = sys.argv[1:4]
listing = sys.argv[4:]
spec = importlib.util.spec_from_file_location('pkg_helper', helper)
module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
seen = set(); prefixes = {}
def strict_path(root, name):
    parts = name.split('/')
    reserved = {'CON','PRN','AUX','NUL'} | {p+str(i) for p in ('COM','LPT') for i in range(1,10)}
    if (not parts or any(not p or p in ('.','..') or p.endswith(('.', ' ')) or
        p.split('.')[0].upper() in reserved or any(ord(c)<32 or c in '<>:"|?*\\' for c in p)
        for p in parts) or name.casefold() in seen):
        raise ValueError('Invalid or duplicate package member: '+name)
    for i in range(1, len(parts)+1):
        prefix = '/'.join(parts[:i]); folded = prefix.casefold()
        if folded in prefixes and prefixes[folded] != prefix:
            raise ValueError('Case-colliding package directory: '+name)
        prefixes[folded] = prefix
    seen.add(name.casefold())
    if len(seen)>100000: raise ValueError('Package has too many members')
    return str(pathlib.Path(root).joinpath(*parts))
# Decryption reads before it resolves the output name. Reject oversized/out-of-
# region reads before the helper allocates its keystream or payload buffers.
with builtins.open(package, 'rb') as source:
    header = source.read(192)
start, length = struct.unpack_from('>QQ', header, 0x20)
end = min(os.path.getsize(package), start + ((length+15)//16)*16)
count = struct.unpack_from('>I', header, 0x14)[0]
table_span = min(length, count*32+(1<<20))
class CheckedStruct:
    def __init__(self): self.total = 0
    def __getattr__(self, name): return getattr(struct, name)
    def unpack(self, fmt, value):
        result = struct.unpack(fmt, value)
        if fmt == '>II':
            offset, size = result
            if size < 1 or size > 1024 or offset < count*32 or offset+size > table_span:
                raise ValueError('PKG name exceeds table bounds')
        elif fmt == '>QQ':
            offset, size = result
            self.total += size
            if offset+size > length or size > 2*1024**3 or self.total > length:
                raise ValueError('PKG payload exceeds extraction bounds')
        return result
module.struct = CheckedStruct()
class Reader:
    def __init__(self, stream): self.stream = stream
    def __getattr__(self, name): return getattr(self.stream, name)
    def read(self, count=-1):
        position = self.stream.tell()
        if count < 0 or count > 2*1024**3+16 or not (
            (position == 0 and count <= 192) or
            (start <= position <= end and position+count <= end)):
            raise ValueError('PKG read exceeds extraction bounds')
        return self.stream.read(count)
def bounded_open(path, mode='r', *args, **kwargs):
    stream = builtins.open(path, mode, *args, **kwargs)
    return Reader(stream) if str(path) == package and mode == 'rb' else stream
module.open = bounded_open
module.out_path = strict_path
sys.argv = [helper, package, output, *listing]
module.main()
'''


def _directory(value):
    if value is None or not str(value).strip():
        raise InstallerError('Choose a local PKG folder')
    root = Path(value).expanduser().absolute()
    if root.is_symlink() or not root.is_dir():
        raise InstallerError('Choose an existing ordinary local PKG folder')
    return root


def scan(folder, token):
    root = _directory(folder)
    paths = sorted((p for p in root.iterdir() if p.suffix.lower() == '.pkg'),
                   key=lambda p: (p.name.casefold(), p.name))
    if not paths or len(paths) > MAX_PACKAGES:
        raise InstallerError(f'Select a folder with 1–{MAX_PACKAGES} local PKG files')
    rows = []; names = set()
    for path in paths:
        token.check(); relative_path(path.name)
        if path.name.casefold() in names or path.is_symlink() or not path.is_file():
            raise InstallerError('PKG names must be distinct ordinary local files: ' + path.name)
        names.add(path.name.casefold())
        size = path.stat().st_size
        if not 192 <= size <= MAX_BYTES:
            raise InstallerError('Unsupported PKG size: ' + path.name)
        with path.open('rb') as stream: header = stream.read(192)
        if len(header) != 192 or header[:4] != b'\x7fPKG' or struct.unpack_from('>H', header, 6)[0] != 1:
            raise InstallerError('Not a supported PS3 PKG: ' + path.name)
        count = struct.unpack_from('>I', header, 0x14)[0]
        total, start, length = struct.unpack_from('>QQQ', header, 0x18)
        if total != size or not 0 < count <= MAX_ENTRIES or start < 192 or start + length > size:
            raise InstallerError('Invalid PKG bounds: ' + path.name)
        try: content_id = header[0x30:0x60].split(b'\0', 1)[0].decode('ascii')
        except UnicodeError as exc: raise InstallerError('Invalid PKG content identity') from exc
        if not re.fullmatch(r'[A-Z]{2}[0-9]{4}-BCUS98110_[0-9]{2}-[A-Z0-9_]{1,16}', content_id):
            raise InstallerError('PKG targets an unsupported title: ' + path.name)
        size, digest = file_digest(path, token, MAX_BYTES)
        rows.append(dict(name=path.name, size=size, sha256=digest, content_id=content_id))
    return rows


def _target(config):
    if config.get('retail_target') != TARGET:
        raise InstallerError('Additional PKGs require retail 2.12')


def _base_update(workspace):
    """(size, sha256) of the official 2.12 update PKG in the kit's input profile, or None. Prepare 2.12
    already applied it to the base installation, so a copy in the PKG folder adds nothing."""
    try:
        profile = json.loads(contained(Path(workspace), 'profiles/retail-v2.12-inputs.json').read_text(encoding='utf-8'))
        package = profile['update_pkg']
        return int(package['size']), str(package['sha256'])
    except (OSError, ValueError, KeyError, TypeError, InstallerError):
        return None


def _known_files(workspace):
    """The kit's known-good add-on pack files, {game path: (pack name, size, sha256)}, or None when
    the kit has no readable profile (profiles/retail-v2.12-dlc.json)."""
    try:
        profile = json.loads(contained(Path(workspace), DLC_PROFILE).read_text(encoding='utf-8'))
        return {HDD + row['path'][len('USRDIR/'):]: (pack.capitalize(), int(row['size']), str(row['sha256']))
                for pack, definition in profile['packs'].items() for row in definition['files']
                if row['path'].startswith('USRDIR/')}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, InstallerError):
        return None


def _identity(files, known):
    """What comparing the imported files with the known-good add-on pack files found. A file no pack
    lists is not judged: other packages may hold any game data."""
    listed = {name: known[name] for name in files if name in known} if known else {}
    return {'checked': len(listed), 'mismatches': [
        {'file': name, 'package': files[name]['package'], 'pack': pack, 'size': files[name]['size'],
         'sha256': files[name]['sha256'], 'expected_size': size, 'expected_sha256': digest}
        for name, (pack, size, digest) in sorted(listed.items(), key=lambda item: ('/levels/' not in item[0], item[0]))
        if (files[name]['size'], files[name]['sha256']) != (size, digest)]}


def identity_warnings(identity):
    """One warning event for each package that holds add-on pack files other than the known-good ones.
    The import goes on: only the player can say whether a different file is meant."""
    groups = {}
    for row in (identity or {}).get('mismatches', ()):
        groups.setdefault((row['package'], row['pack']), []).append(row)
    result = []
    for (package, pack), rows in groups.items():
        details = [f'{row["file"][len(HDD):]} is {row["size"]:,} bytes, expected {row["expected_size"]:,}'
                   if row['size'] != row['expected_size'] else
                   f'{row["file"][len(HDD):]} has the expected size ({row["size"]:,} bytes) but different contents '
                   f'(SHA-256 {row["sha256"][:12]}..., expected {row["expected_sha256"][:12]}...)' for row in rows[:3]]
        if len(rows) > 3:
            details.append(f'and {len(rows) - 3} more, listed in {RECEIPT}')
        effect = (f'{pack} may load without working ground: you would spawn but not be able to move.'
                  if any('/levels/' in row['file'] for row in rows) else f'Parts of {pack} may not work.')
        result.append({'event': 'package-identity-mismatch', 'status': 'warning', 'name': package, 'pack': pack,
                       'files': [row['file'] for row in rows],
                       'message': f'WARNING: {package} does not hold the known-good {pack} files: ' + '; '.join(details) + '. '
                                  f'The PKG is damaged, incomplete or a different version. {effect} The build continues with it. '
                                  f'To fix it, copy the original {pack} PKG again from your PS3 or your backup into the PKG '
                                  'folder in place of this one, then build or update MAG again.'})
    return result


def _applicable(rows, base):
    """The scanned rows to import, and those skipped as the official 2.12 update itself."""
    skipped = [row for row in rows if base is not None and (row['size'], row['sha256']) == base]
    return [row for row in rows if row not in skipped], skipped


def _prefixes(name, known):
    relative_path(name)
    parts = name.split('/')
    for index in range(1, len(parts) + 1):
        prefix = '/'.join(parts[:index]); folded = prefix.casefold()
        if folded in known and known[folded] != prefix:
            raise InstallerError('Case-colliding package path: ' + name)
        known[folded] = prefix


def _payload(name, path):
    relative_path(name)
    if not name.startswith(HDD) or name == HDD:
        raise InstallerError('Unsupported package game-data path: ' + name)
    subpath = name[len(HDD):]
    if (subpath.casefold().startswith('bin/') or subpath.casefold().split('/')[0].startswith('eboot.')
            or Path(subpath).suffix.lower() in _CODE):
        raise InstallerError('PKGs cannot replace recomp executable inputs: ' + name)
    with path.open('rb') as stream: magic = stream.read(4)
    if magic.startswith((b'\x7fELF', b'SCE\0', b'MZ')):
        raise InstallerError('Executable payload is not supported: ' + name)


def _files(root, token):
    result = []
    for path in sorted(root.rglob('*')):
        token.check()
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise InstallerError('Package output must contain ordinary files')
        if path.is_file():
            relative_path(path.relative_to(root).as_posix()); result.append(path)
    if len(result) > MAX_ENTRIES or sum(path.stat().st_size for path in result) > MAX_BYTES:
        raise InstallerError('Package output exceeds its file or size bound')
    return result


def _copy(source, target, row, token):
    target.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with source.open('rb') as src, target.open('xb') as dst:
        while True:
            token.check(); block = src.read(min(256 * 1024, row['size'] - count + 1))
            if not block: break
            count += len(block)
            if count > row['size']:
                raise InstallerError('Local package input grew beyond its bound: ' + source.name)
            dst.write(block)
    if file_digest(target, token, row['size']) != (row['size'], row['sha256']):
        raise InstallerError('Local package input changed while copying: ' + source.name)


def _extract(config, workspace, package, destination, token, events, log):
    from .pipeline import run_command
    helper = Path(config['sdks']['runtime']['path']) / 'tools/pkg_extract.py'
    profile = json.loads(contained(workspace, 'profiles/retail-v2.12-inputs.json').read_text())
    if (helper.is_symlink() or not helper.is_file()
            or file_digest(helper, token)[1] != profile['pkg_extractor_sha256']):
        raise InstallerError('The pinned PKG extractor is missing or changed')
    deadline = time.monotonic() + 180
    class ExtractionToken:
        def check(self):
            token.check()
            if time.monotonic() > deadline:
                raise InstallerError('Local PKG extraction exceeded its three-minute deadline')
    env = {'PATH': os.environ.get('PATH', os.defpath), 'PYTHONNOUSERSITE': '1',
           'HOME': str(destination.parent), 'LANG': 'C.UTF-8'}
    for key in ('SystemRoot', 'WINDIR', 'TEMP', 'TMP'):
        if os.name == 'nt' and key in os.environ: env[key] = os.environ[key]
    argv = [str(config['python']), '-c', _DRIVER, str(helper), str(package), str(destination)]
    listing = log.with_suffix('.list.log')
    run_command([*argv, '--list'], destination.parent, listing, ExtractionToken(), env, events, 'inspect-local-pkg')
    members = {}; folded_names = set(); prefixes = {}; total = 0
    for line in listing.read_text(encoding='utf-8', errors='strict').splitlines():
        ExtractionToken().check()
        if line.startswith('rev=0x'): continue
        match = re.fullmatch(r'  *([0-9]+)  (.*)  \[(?:debug|finalized|psp)\]', line)
        if not match: raise InstallerError('Unsupported PKG member listing')
        size, name = int(match[1]), match[2]
        # Zero-sized directory entries are not written by the pinned helper, but
        # their names and prefixes must still be unambiguous and portable.
        name = name.rstrip('/') if size == 0 else name
        _prefixes(name, prefixes)
        if name.casefold() in folded_names:
            raise InstallerError('Duplicate PKG member: ' + name)
        if size > MAX_MEMBER_BYTES: raise InstallerError('PKG member exceeds its size bound')
        folded_names.add(name.casefold())
        members[name] = size; total += size
        if len(members) > MAX_ENTRIES or total > min(MAX_BYTES, package.stat().st_size):
            raise InstallerError('PKG declared output exceeds extraction bounds')
    if not members: raise InstallerError('PKG has no members')
    if total > shutil.disk_usage(destination.parent).free:
        raise InstallerError('Not enough free space to extract local PKG')
    run_command(argv, destination.parent, log, ExtractionToken(), env, events, 'import-local-pkg')
    actual = {p.relative_to(destination).as_posix(): p.stat().st_size for p in _files(destination, token)}
    if actual != {name: size for name, size in members.items() if size}:
        raise InstallerError('Extracted PKG differs from its declared members')


def prepare(config, workspace, token, events, logs=None):
    """Import every PKG of the selected folder into the workspace. logs: the build's logs folder,
    where each extraction log stays after a failure (default: the folder beside the workspace)."""
    if not config.get('package_folder'): return None
    _target(config)
    workspace = Path(workspace)
    logs = Path(logs) if logs is not None else workspace.parent / 'logs'
    rows, skipped = _applicable(scan(config['package_folder'], token), _base_update(workspace))
    for row in skipped:
        events({'event': 'package-skipped', 'name': row['name'], 'reason': 'base-update',
                'message': f'Skipped {row["name"]}: it is the official 2.12 update, which your prepared 2.12 '
                           'installation already holds. Only other PKGs (such as DLC) are added.'})
    destination = contained(workspace, IMPORTED)
    if destination.exists() or destination.is_symlink():
        raise InstallerError('Additional PKG workspace already exists')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with private_temporary_directory(prefix='.pkg-import-', dir=destination.parent) as temporary:
        work = Path(temporary); files = {}; packages = []; prefixes = {}
        if not logs.is_dir():
            logs = work
        for index, row in enumerate(rows):
            token.check()
            snapshot = work / f'{index:03d}.pkg'
            _copy(contained(Path(config['package_folder']), row['name']), snapshot, row, token)
            tree = work / f'payloads/{index:03d}'; tree.parent.mkdir(exist_ok=True)
            _extract(config, workspace, snapshot, tree, token, events, logs / f'import-local-pkg-{index:03d}.log')
            from .rpcs3_detect import read_sfo
            metadata = read_sfo(contained(tree, 'PARAM.SFO'))
            if not metadata or metadata.get('TITLE_ID') not in (None, 'BCUS98110'):
                raise InstallerError('PKG metadata has a missing or incompatible title: ' + row['name'])
            title = metadata.get('TITLE', row['name'])
            package = {**row, 'title': title, 'order': index}; count = 0; trophies = 0
            for path in _files(tree, token):
                name = path.relative_to(tree).as_posix()
                if name in _METADATA: continue
                if name.split('/', 1)[0].casefold() == _TROPHIES:
                    trophies += 1
                    continue
                if not name.startswith('USRDIR/'):
                    raise InstallerError(f'Unsupported PKG payload in {row["name"]}: {name}. Additional PKGs may hold '
                                         'game data under USRDIR, their own metadata and trophy data only.')
                target = HDD + name[len('USRDIR/'):]
                try:
                    _payload(target, path)
                except InstallerError as exc:
                    raise InstallerError(f'{exc} (in {row["name"]})') from exc
                _prefixes(target, prefixes)
                size, digest = file_digest(path, token)
                previous = files.get(target)
                history = ([] if previous is None else
                           [*previous.get('overrides', []), {k: previous[k] for k in ('package', 'sha256')}])
                files[target] = dict(source=path.relative_to(work).as_posix(), size=size, sha256=digest,
                                     package=row['name'], overrides=history)
                count += 1
            if not count: raise InstallerError('PKG has no supported game data payload: ' + row['name'])
            packages.append({**package, 'file_count': count})
            snapshot.unlink()
            events({'event': 'package-imported', 'name': row['name'], 'title': title, 'files': count,
                    'trophy_files': trophies,
                    'message': f'Imported local package {row["name"]}: {title} ({count} game-data files'
                               + (f'; skipped {trophies} trophy data file{"s" if trophies != 1 else ""}, which MAG '
                                  'does not read' if trophies else '') + ')'})
        # The files as they will be installed: a later package's replacement is what counts.
        known = _known_files(workspace)
        identity = _identity(files, known)
        if known is None:
            events({'event': 'package-identity-unchecked',
                    'message': f'Could not compare the local packages with the known add-on packs: {DLC_PROFILE} is missing or unreadable.'})
        for warning in identity_warnings(identity): events(warning)
        manifest = {'schema': 1, 'target': TARGET, 'packages': packages, 'files': files, 'identity': identity,
                    'skipped': [{**row, 'reason': 'base-update'} for row in skipped]}
        serialized = json.dumps(manifest, indent=2) + '\n'
        if len(serialized.encode()) > 32 * 1024 * 1024:
            raise InstallerError('Local package manifest exceeds its size bound')
        (work / 'manifest.json').write_text(serialized, encoding='utf-8')
        token.check(); work.rename(destination)
    return manifest


def load(config, workspace, base_files, token):
    if not config.get('package_folder'): return {}, {}
    _target(config)
    root = contained(Path(workspace), IMPORTED)
    marker = contained(root, 'manifest.json')
    if not marker.is_file() or marker.stat().st_size > 32 * 1024 * 1024:
        raise InstallerError('Missing or oversized local package manifest')
    manifest = json.loads(marker.read_text(encoding='utf-8'))
    if manifest.get('schema') != 1 or manifest.get('target') != TARGET:
        raise InstallerError('Invalid local package manifest')
    current, _skipped = _applicable(scan(config['package_folder'], token), _base_update(workspace))
    expected = [{key: row[key] for key in ('name', 'size', 'sha256', 'content_id')}
                for row in manifest['packages']]
    if current != expected: raise InstallerError('Selected local PKG files changed after import')
    if not manifest['packages']:
        return {}, {}  # only the official update was selected: the build stays as without a PKG folder
    files = {}; records = {}; prefixes = {}
    for name in base_files: _prefixes(name, prefixes)
    for name, row in manifest['files'].items():
        source = contained(root, row['source'])
        if source.is_symlink() or not source.is_file(): raise InstallerError('Missing imported package payload')
        _payload(name, source)
        if file_digest(source, token, row['size']) != (row['size'], row['sha256']):
            raise InstallerError('Imported package payload changed: ' + name)
        _prefixes(name, prefixes)
        original = base_files.get(name)
        records[name] = {key: row[key] for key in ('size', 'sha256', 'package', 'overrides')}
        records[name]['action'] = 'replace' if original is not None else 'add'
        if original is not None: records[name]['previous_sha256'] = original['sha256']
        files[name] = dict(source=source, size=row['size'], sha256=row['sha256'])
    return files, {'schema': 1, 'target': TARGET, 'packages': manifest['packages'], 'files': records,
                   'identity': manifest.get('identity', {'checked': 0, 'mismatches': []})}


def stage(files, metadata, game, token, events=None):
    if not metadata: return 0
    events = events or (lambda _event: None)
    game = Path(game)
    # Validate all inputs before replacing any file in the new private output.
    for name, row in files.items():
        _payload(name, row['source'])
        if file_digest(row['source'], token, row['size']) != (row['size'], row['sha256']):
            raise InstallerError('Imported package changed before staging: ' + name)
    for name, row in files.items():
        target = contained(game, name)
        if target.exists() and not target.is_file(): raise InstallerError('PKG destination is not a file: ' + name)
        target.parent.mkdir(parents=True, exist_ok=True)
        handle, path = tempfile.mkstemp(prefix='.pkg-', dir=target.parent); os.close(handle)
        temporary = Path(path)
        try:
            temporary.unlink(); _copy(row['source'], temporary, row, token)
            token.check(); temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
        record = metadata['files'][name]
        events({'event': 'package-file-staged', 'name': name, 'action': record['action'],
                'message': f'{record["action"].capitalize()} game data: {name} ({record["package"]})'})
    # Again near the end of the build, and for a resumed one, which does not import a second time.
    for warning in identity_warnings(metadata.get('identity')): events(warning)
    # Runtime metadata hashes these exact UTF-8/LF bytes on every platform.
    contained(game, RECEIPT).write_bytes((json.dumps(metadata, indent=2) + '\n').encode('utf-8'))
    return len(files)
