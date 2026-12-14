"""Prepare retail 2.12 from a complete 2.12 installation the player already has.

The second way to Prepare 2.12, beside the original disc plus the update PKG and four PSARCs
(v212_prepare.prepare). The player supplies one folder, or one .zip of it, that holds:

- the original disc folder (PS3_DISC.SFB and PS3_GAME, unmodified), and
- the installed 2.12 game folder (for the US disc edition dev_hdd0/game/BCUS98110: PARAM.SFO,
  USRDIR with the 2.12 executables) and the four patch PSARCs, anywhere in the tree.

A folder this installer prepared earlier (disc/ and dev_hdd0/game/BCUS98110/) qualifies, as does a
disc dump beside an emulator's installed BCUS98110 game folder. Every file the 2.12 layout needs is
found by its relative path or basename and checked by size and SHA-256 against the edition's
identity profile; other files are ignored. Nothing is decrypted, extracted from a game archive,
executed or downloaded. A .zip is read member by member: names that are absolute, climb out of the
archive, are links, are encrypted or collide by case are refused, and only the members the layout
needs are copied, each bounded by its expected size.

Editions are data: profiles/retail-v2.12-editions.json (installer-owned) names each edition's
title ID, whether it is supported, the kit path of its identity profile and its lift target. A new
edition needs its own identity profile and lift target, then one row there.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import struct
import zipfile

from .model import InstallerError, relative_path
from .platforms import private_temporary_directory
from .safety import Cancellation, contained

EDITIONS = 'profiles/retail-v2.12-editions.json'
TARGET = 'retail-v2.12'
STATUSES = ('supported', 'not-yet-supported')
MAX_ENTRIES = 200000
MAX_DEPTH = 16
MAX_SFO = 64 * 1024
_TITLE = re.compile(r'[A-Z]{4}[0-9]{5}')
_CHUNK = 1024 * 1024


def load_editions(root):
    """The installer-owned 2.12 edition table, validated: {title_id: edition}."""
    try:
        table = json.loads(contained(Path(root), EDITIONS).read_text(encoding='utf-8'))
    except (OSError, ValueError, InstallerError) as exc:
        raise InstallerError('Could not read the trusted retail 2.12 edition table') from exc
    if (not isinstance(table, dict) or set(table) != {'schema', 'target', 'editions'} or table['schema'] != 1
            or table['target'] != TARGET or not isinstance(table['editions'], list) or not table['editions']):
        raise InstallerError('Unsupported retail 2.12 edition table')
    editions = {}
    fields = {'id', 'name', 'title_id', 'status', 'identities', 'lift_target', 'known_sizes'}
    for edition in table['editions']:
        if (not isinstance(edition, dict) or set(edition) != fields or not isinstance(edition['name'], str)
                or not isinstance(edition['id'], str) or not isinstance(edition['title_id'], str)
                or not _TITLE.fullmatch(edition['title_id']) or edition['title_id'] in editions
                or edition['status'] not in STATUSES or not isinstance(edition['known_sizes'], dict)):
            raise InstallerError('Invalid retail 2.12 edition entry')
        for name, size in edition['known_sizes'].items():
            if not isinstance(name, str) or '/' in name or type(size) is not int or size < 1:
                raise InstallerError('Invalid retail 2.12 edition size identity')
        if edition['status'] == 'supported':
            if not isinstance(edition['identities'], str) or not isinstance(edition['lift_target'], str):
                raise InstallerError('A supported retail 2.12 edition needs an identity profile and a lift target')
            relative_path(edition['identities'])
            if not edition['identities'].startswith('profiles/') or not edition['identities'].endswith('.json'):
                raise InstallerError('Invalid retail 2.12 edition identity profile')
        editions[edition['title_id']] = edition
    return editions


def _member_name(name):
    """A .zip member name as a checked relative POSIX path (directories without their slash)."""
    if name.endswith('/'):
        name = name[:-1]
    if (not name or name.startswith('/') or '\\' in name or ':' in name or '\x00' in name
            or any(part in ('', '.', '..') for part in name.split('/'))):
        raise InstallerError(f'The archive holds an unsafe member name: {name!r}. Nothing was extracted.')
    if len(name.split('/')) > MAX_DEPTH:
        raise InstallerError(f'The archive nests folders too deeply: {name}')
    return name


class _Folder:
    """The regular files of a folder tree, by relative POSIX path; a link anywhere is refused."""
    def __init__(self, root, token):
        self.root = Path(root)
        if self.root.is_symlink() or not self.root.is_dir():
            raise InstallerError(f'Choose the folder (or .zip) holding your complete 2.12 installation: {root}')
        self.files = {}
        count = 0
        def unreadable(error):
            # os.walk skips folders it cannot read; a missing disc file would then be reported instead.
            from .platforms import os_error_hint
            hint = os_error_hint(error)
            raise InstallerError(f'Cannot read {error.filename or self.root}: {error.strerror or error}.'
                                 + (' ' + hint if hint else '') + ' Nothing was changed.') from error
        for current, directories, names in os.walk(self.root, onerror=unreadable, followlinks=False):
            token.check()
            here = Path(current)
            base = here.relative_to(self.root).as_posix()
            if base != '.' and len(base.split('/')) > MAX_DEPTH:
                directories[:] = []
                continue
            for name in list(directories) + names:
                count += 1
                if count > MAX_ENTRIES:
                    raise InstallerError('The chosen folder holds too many files to search. Choose a folder holding only '
                                         'the original disc folder, the installed BCUS98110 game folder and the four '
                                         'PSARCs, or RPCS3\'s own folder once RPCS3 lists your MAG disc in its games list.')
                path = here / name
                relative = name if base == '.' else f'{base}/{name}'
                if path.is_symlink() or getattr(path, 'is_junction', lambda: False)():
                    raise InstallerError(f'The chosen folder holds a link ({relative}); links are not accepted. '
                                         'Nothing was changed.')
                if name in names and path.is_file():
                    self.files[relative] = path

    def size(self, name):
        return self.files[name].stat().st_size

    def open(self, name):
        path = self.files[name]
        if path.is_symlink():
            raise InstallerError(f'Input contains a link: {path}')
        return open(path, 'rb')

    def label(self, name):
        return name

    def folder_label(self, name):
        return _parent(name) or 'the chosen folder'

    def close(self):
        pass


class _Combined(_Folder):
    """Separate folders presented as one tree, each under its own prefix: an emulator's installed
    game folder (dev_hdd0/game/<title>) and the original disc folder RPCS3 records for it (disc)."""
    def __init__(self, parts, token):
        self.files = {}
        for prefix, folder in parts:
            for name, path in _Folder(folder, token).files.items():
                self.files[f'{prefix}/{name}'] = path

    def label(self, name):
        return str(self.files[name])

    def folder_label(self, name):
        return str(self.files[name].parent)


class _Zip:
    """The file members of a .zip, by checked relative path; links and encrypted members are refused."""
    def __init__(self, path, token):
        self.path = Path(path)
        if self.path.is_symlink() or not self.path.is_file():
            raise InstallerError(f'Choose the .zip holding your complete 2.12 installation: {path}')
        try:
            self.archive = zipfile.ZipFile(self.path)
        except (OSError, zipfile.BadZipFile) as exc:
            raise InstallerError(f'{self.path.name} is not a readable .zip archive.') from exc
        self.files = {}
        folded = {}
        infos = self.archive.infolist()
        if len(infos) > MAX_ENTRIES:
            self.archive.close()
            raise InstallerError('The archive holds too many members.')
        try:
            for info in infos:
                token.check()
                name = _member_name(info.filename)
                key = name.casefold()
                if key in folded and folded[key] != name:
                    raise InstallerError(f'The archive holds names that differ only by case: {name}')
                if name in self.files:
                    raise InstallerError(f'The archive holds {name} more than once.')
                folded[key] = name
                mode = info.external_attr >> 16
                if stat.S_ISLNK(mode):
                    raise InstallerError(f'The archive holds a link ({name}); links are not accepted. Nothing was extracted.')
                if info.is_dir():
                    continue
                if info.flag_bits & 0x1:
                    raise InstallerError(f'The archive member {name} is encrypted; use an unencrypted .zip.')
                self.files[name] = info
        except BaseException:
            self.archive.close()
            raise

    def size(self, name):
        return self.files[name].file_size

    def open(self, name):
        return self.archive.open(self.files[name])

    def label(self, name):
        return name

    def folder_label(self, name):
        return _parent(name) or 'the archive\'s top folder'

    def close(self):
        self.archive.close()


def emulator_folders(path, editions):
    """For RPCS3's own folder, or an installed game folder inside it (dev_hdd0/game/<title>): the
    installed game folder, its title and the original disc folder RPCS3 records for that title (its
    games list, dev_hdd0/disc or its games folder; None when it records none), or None when path is
    neither. The two folders are then read as one installation; nothing else of RPCS3's is read."""
    from .rpcs3_detect import _data, _resolve, _yaml_map, read_sfo
    path = Path(path)
    if path.parent.name.casefold() == 'game' and path.parent.parent.name.casefold() == 'dev_hdd0':
        data, game, title = path.parents[2], path, path.name
        if title not in editions:
            return None
    elif (path / 'dev_hdd0').is_dir() or (path / 'config/vfs.yml').is_file():
        data = path
        record = _data(data, 'chosen')
        found = [(title, record.dev_hdd0 / 'game' / title) for title in sorted(editions)
                 if (record.dev_hdd0 / 'game' / title / 'USRDIR').is_dir()]
        if len(found) != 1:
            return None
        title, game = found[0]
    else:
        return None
    record = _data(data, 'chosen')
    games = {}
    for name in ('config/games.yml', 'games.yml'):
        for key, value in _yaml_map(data / name).items():
            games.setdefault(key, value)
    candidates = []
    if games.get(title):
        listed = _resolve(games[title], data)
        if listed is not None:
            candidates.append(listed)
    for parent in (record.dev_hdd0 / 'disc', record.games):
        try:
            candidates += sorted(child for child in parent.iterdir() if child.is_dir() and not child.is_symlink())
        except OSError:
            pass
    for candidate in candidates:
        disc = candidate.parent if candidate.name == 'PS3_GAME' else candidate
        if (not disc.is_symlink() and (disc / 'PS3_DISC.SFB').is_file()
                and read_sfo(disc / 'PS3_GAME/PARAM.SFO').get('TITLE_ID') == title):
            return {'game': game, 'title': title, 'disc': disc}
    return {'game': game, 'title': title, 'disc': None}


EMULATOR_DISC_HINT = ('This looks like RPCS3\'s folder, but RPCS3 lists no original MAG disc folder (holding PS3_DISC.SFB '
                      'and PS3_GAME) for it in its games list, dev_hdd0/disc or games folder. Add the disc dump to RPCS3 '
                      '(File > Add Games), or choose a folder holding both the disc folder and the installed game folder.')


def open_source(path, token):
    path = Path(path).expanduser().absolute()
    if path.is_file() and not path.is_symlink() and path.suffix.lower() == '.zip':
        return _Zip(path, token)
    return _Folder(path, token)


def sfo_title(data):
    """TITLE_ID from a PARAM.SFO's bytes, or None (a small read-only parse of its key table)."""
    if len(data) < 20 or data[:4] != b'\0PSF':
        return None
    keys, values, count = struct.unpack_from('<III', data, 8)
    if count > 256 or 20 + count * 16 > len(data):
        return None
    for index in range(count):
        key_offset, _fmt, length, _maximum, value_offset = struct.unpack_from('<HHIII', data, 20 + index * 16)
        start = keys + key_offset
        end = data.find(b'\0', start)
        if start >= len(data) or end < 0:
            return None
        if data[start:end] == b'TITLE_ID':
            value = data[values + value_offset:values + value_offset + length].split(b'\0', 1)[0]
            try:
                return value.decode('ascii')
            except UnicodeDecodeError:
                return None
    return None


def _parent(name):
    return name.rsplit('/', 1)[0] if '/' in name else ''


def _join(prefix, name):
    return f'{prefix}/{name}' if prefix else name


def installed_titles(source):
    """Title IDs of installed game folders (a folder holding USRDIR, named like a title or whose
    PARAM.SFO says so); disc PS3_GAME folders do not count."""
    titles = set()
    for name in source.files:
        parts = name.split('/')
        for index, part in enumerate(parts[:-1]):
            if _TITLE.fullmatch(part) and index + 1 < len(parts) - 1 and parts[index + 1] == 'USRDIR':
                titles.add(part)
        if parts[-1] == 'PARAM.SFO' and (len(parts) < 2 or parts[-2] != 'PS3_GAME'):
            folder = _parent(name)
            if _join(folder, 'USRDIR/EBOOT.BIN') in source.files and source.size(name) <= MAX_SFO:
                with source.open(name) as stream:
                    title = sfo_title(stream.read(MAX_SFO + 1))
                if title and _TITLE.fullmatch(title):
                    titles.add(title)
    return titles


def choose_edition(source, editions):
    """The supported edition whose installed game folder is in source, or a clear refusal."""
    titles = installed_titles(source)
    supported = sorted(t for t in titles if t in editions and editions[t]['status'] == 'supported')
    pending = sorted(t for t in titles if t in editions and editions[t]['status'] != 'supported')
    # An edition also shows by archives only it has (for example the digital edition's PSARCs).
    sized = sorted({edition['title_id'] for edition in editions.values() if edition['status'] != 'supported'
                    for name in source.files
                    if edition['known_sizes'].get(name.rsplit('/', 1)[-1]) == source.size(name)})
    if len(supported) == 1 and not pending:
        return editions[supported[0]]
    if pending or (sized and not supported):
        edition = editions[(pending or sized)[0]]
        raise InstallerError(
            f'This is the {edition["name"]} of MAG 2.12 ({edition["title_id"]}), which is not yet supported: the '
            'installer has no verified identities for its files yet. Use the US disc edition (BCUS98110): its '
            'original disc plus the 2.12 update PKG and four patch PSARCs, or a complete disc-edition 2.12 '
            'installation. Nothing was changed.')
    if len(supported) > 1:
        raise InstallerError('The chosen folder holds more than one installed MAG game folder; choose one installation.')
    unknown = sorted(titles - set(editions))
    if unknown:
        raise InstallerError(f'The installed game folder {unknown[0]} is not a MAG 2.12 edition this installer knows. '
                             'Nothing was changed.')
    raise InstallerError('No installed MAG 2.12 game folder was found (for the disc edition, dev_hdd0/game/BCUS98110 '
                         'holding PARAM.SFO and USRDIR). For the original disc plus the update files, use the other '
                         'Prepare 2.12 choice. Nothing was changed.')


def _roots(source, paths, exclude=None):
    """Every folder (relative prefix) under which all of paths exist as files, except folders named exclude."""
    first = paths[0]
    candidates = {name[:-len(first)].rstrip('/') for name in source.files
                  if name == first or name.endswith('/' + first)}
    return sorted(prefix for prefix in candidates if (exclude is None or prefix.rsplit('/', 1)[-1] != exclude)
                  and all(_join(prefix, path) in source.files for path in paths))


# The game folder's own metadata files. Every PKG installed into the same game folder brings its own,
# so installing DLC after the 2.12 update (RPCS3 does) replaces the update's.
GAME_METADATA = ('PARAM.SFO', 'ICON0.PNG', 'PIC0.PNG', 'PIC1.PNG', 'PIC2.PNG', 'PS3LOGO.DAT')
MAX_METADATA = 16 * 1024 * 1024


def replaced_metadata(kit):
    """{(size, sha256): description} of the game metadata files the known DLC packs install
    (profiles/retail-v2.12-dlc.json in the kit), to name what replaced the update's."""
    try:
        profile = json.loads((Path(kit) / 'profiles/retail-v2.12-dlc.json').read_text(encoding='utf-8'))
        owners = {}
        for pack, definition in profile['packs'].items():
            for row in definition['files']:
                if row['path'] in GAME_METADATA:
                    owners.setdefault((row['size'], row['sha256']), set()).add(pack.capitalize())
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}
    return {key: (f'the {next(iter(packs))} mission pack (DLC)' if len(packs) == 1 else
                  f'a mission pack (DLC: {" or ".join(sorted(packs))})') for key, packs in owners.items()}


def _metadata_refusal(source, name, row, profile, replaced):
    """Why an installed game folder whose metadata file differs from the 2.12 update's cannot be used."""
    size = source.size(name)
    owner = None
    if size <= MAX_METADATA:
        with source.open(name) as stream:
            owner = replaced.get((size, hashlib.sha256(stream.read(MAX_METADATA + 1)).hexdigest()))
    found = sorted({source.folder_label(member) for patch in profile['patches'] for member in source.files
                    if member.rsplit('/', 1)[-1] == patch['name'] and source.size(member) == patch['size']})
    where = (' This installation\'s patch PSARCs are in ' + ', '.join(found) + '; copy them beside the update PKG.'
             if found else '')
    return InstallerError(
        f'{source.label(name)} is ' + (f'{owner}\'s copy' if owner else 'not the 2.12 update\'s copy')
        + f' ({size:,} bytes; the 2.12 update\'s has {row["size"]:,}). Installing DLC or another package into the '
        'same game folder after the 2.12 update replaces this file, so this folder no longer holds the 2.12 update '
        'exactly. Use the other Prepare '
        '2.12 choice instead: your original disc folder, and one folder holding the 2.12 update PKG and the four '
        f'patch PSARCs.{where} Add the mission packs afterwards with Additional PKG folder (their PKG files). '
        'Nothing was changed.')


def plan(source, profile, other_sizes=None, replaced=None, disc_hint=''):
    """{installation path: (source member, identity row)} for the complete 2.12 layout, or a refusal
    naming what is missing. Sizes are checked here, hashes while copying. other_sizes: {basename: size}
    of same-named archives from editions that are not supported yet, named in the refusal. replaced:
    replaced_metadata(), to name a DLC pack that replaced the update's game metadata. disc_hint: added
    to the refusal when no disc folder is found."""
    other_sizes = other_sizes or {}
    title = profile['title_id']
    disc_paths = [row['path'] for row in profile['disc_files']]
    update_paths = [row['path'] for row in profile['update_files']]
    discs = _roots(source, disc_paths)
    if not discs:
        near = _roots(source, disc_paths[:1])
        missing = [path for path in disc_paths if near and _join(near[0], path) not in source.files]
        raise InstallerError('No complete original disc folder was found (PS3_DISC.SFB and PS3_GAME with all '
                             f'{len(disc_paths)} original files)' + (f'; missing {missing[0]}' if missing else '')
                             + '.' + (' ' + disc_hint if disc_hint else '') + ' Nothing was changed.')
    if len(discs) > 1:
        raise InstallerError('The chosen folder holds more than one original disc folder; choose one installation.')
    # A disc's own PS3_GAME holds many same-named files, but it is never the installed update.
    installed = _roots(source, update_paths, exclude='PS3_GAME')
    preferred = [prefix for prefix in installed if prefix.rsplit('/', 1)[-1] == title]
    installed = preferred or installed
    if not installed:
        raise InstallerError(f'No complete installed 2.12 game folder ({title}: PARAM.SFO and USRDIR with the 2.12 '
                             'executables) was found. Nothing was changed.')
    if len(installed) > 1:
        raise InstallerError('The chosen folder holds more than one installed 2.12 game folder; choose one installation.')
    disc, hdd = discs[0], installed[0]
    prefix = f'dev_hdd0/game/{title}/'
    layout = {}
    for row in profile['disc_files']:
        layout['disc/' + row['path']] = (_join(disc, row['path']), row)
    for row in profile['update_files']:
        layout[prefix + row['path']] = (_join(hdd, row['path']), row)
    settings = next(row for row in profile['disc_files'] if row['path'] == profile['settings_source'])
    layout[prefix + 'USRDIR/game.psarc.sdat'] = (_join(disc, settings['path']), settings)
    for row in profile['patches']:
        named = [name for name in source.files if name.rsplit('/', 1)[-1] == row['name']]
        matching = [name for name in named if source.size(name) == row['size']]
        inside = [name for name in matching if name.startswith(_join(hdd, ''))]
        chosen = inside or matching
        if not chosen:
            if row['name'] in other_sizes and any(source.size(name) == other_sizes[row['name']] for name in named):
                raise InstallerError(f'{row["name"]} is the digital edition\'s copy, which is not yet supported; the disc '
                                     'edition needs its own copy. Nothing was changed.')
            raise InstallerError(f'The patch archive {row["name"]} ({row["size"]:,} bytes) was not found in the chosen '
                                 'installation. Nothing was changed.')
        layout[prefix + 'USRDIR/patches/' + row['name']] = (chosen[0], row)
    for target, (name, row) in layout.items():
        if source.size(name) != row['size'] and target[len(prefix):] in GAME_METADATA:
            raise _metadata_refusal(source, name, row, profile, replaced or {})
        if source.size(name) != row['size']:
            hint = (' An emulator\'s PKG install may have decrypted it; use the other Prepare 2.12 choice with the '
                    'original update PKG.' if name.lower().endswith('.sdat') else '')
            raise InstallerError(f'{source.label(name)} is not the original file ({source.size(name):,} bytes, expected '
                                 f'{row["size"]:,}).{hint} Nothing was changed.')
    return layout


def _copy(source, name, row, target, token, events):
    target.parent.mkdir(parents=True, exist_ok=True)
    digest, size = hashlib.sha256(), 0
    with source.open(name) as stream, open(target, 'xb') as output:
        while True:
            token.check()
            block = stream.read(min(_CHUNK, row['size'] - size + 1))
            if not block:
                break
            size += len(block)
            if size > row['size']:
                raise InstallerError(f'{name} is larger than the original file. Nothing was changed.')
            digest.update(block)
            output.write(block)
    if size != row['size'] or digest.hexdigest() != row['sha256']:
        raise InstallerError(f'{name} is not the original file (its SHA-256 differs). Nothing was changed.')
    events({'event': 'update-file-staged', 'name': target.name, 'preparation': True})


def prepare_complete(root, complete, output, cache, *, token=None, events=None):
    """Prepare the verified 2.12 layout in output from a complete installation (folder or .zip)."""
    from .pipeline import _exclusive_lock
    from .v212_prepare import check_path_room, check_separate, finish, load_preparer, source_context
    token = token or Cancellation(); events = events or (lambda event: None)
    token.check()
    complete, output, cache = [Path(p).expanduser().absolute() for p in (complete, output, cache)]
    if not complete.exists():
        raise InstallerError(f'Choose the folder or .zip holding your complete 2.12 installation: {complete} does not exist.')
    check_separate([complete], output, cache)
    check_path_room(output)
    editions = load_editions(root)
    other_sizes = {name: size for edition in editions.values() if edition['status'] != 'supported'
                   for name, size in edition['known_sizes'].items()}
    events({'event': 'stage-start', 'stage': 'scan-v212', 'preparation': True,
            'message': 'Looking through the complete 2.12 installation'})
    emulator = emulator_folders(complete, editions) if complete.is_dir() and not complete.is_symlink() else None
    disc_hint = EMULATOR_DISC_HINT if emulator is not None else ''
    if emulator is not None and emulator['disc'] is not None:
        events({'event': 'v212-emulator-folders', 'preparation': True, 'game': str(emulator['game']),
                'disc': str(emulator['disc']),
                'message': f'Using RPCS3\'s installed game folder {emulator["game"]} and the disc folder it records, '
                           f'{emulator["disc"]}'})
        source = _Combined([('disc', emulator['disc']), (f'dev_hdd0/game/{emulator["title"]}', emulator['game'])], token)
    else:
        source = open_source(complete, token)
    try:
        edition = choose_edition(source, editions)
        with source_context(root, cache, token, events) as (kit, _extractor):
            module, profile = load_preparer(kit, token, events, cache, identities=edition['identities'])
            if profile.get('title_id') != edition['title_id']:
                raise InstallerError('The edition table and its identity profile disagree; obtain a complete installer.')
            try:
                with _exclusive_lock(output.with_name('.' + output.name + '.v212-lock'), True, events):
                    reused = output.exists() or output.is_symlink()
                    if reused:
                        module.verify(output, profile)
                    else:
                        layout = plan(source, profile, other_sizes, replaced_metadata(kit), disc_hint)
                        expected = module.output_files(profile)
                        if set(layout) != set(expected):
                            raise InstallerError('The 2.12 layout plan differs from the identity profile.')
                        events({'event': 'stage-start', 'stage': 'assemble-v212', 'preparation': True,
                                'message': 'Copying and checking the 2.12 installation files'})
                        with private_temporary_directory(prefix=f'.{output.name}.staging-', dir=output.parent) as scratch:
                            stage = Path(scratch) / 'install'
                            for target, (name, row) in sorted(layout.items()):
                                _copy(source, name, row, stage / PurePosixPath(target), token, events)
                            (stage / module.RECEIPT).write_text(json.dumps(module.receipt_for(profile), indent=2) + '\n')
                            module.verify(stage, profile)
                            token.check()
                            if output.exists() or output.is_symlink():
                                raise InstallerError('The preparation folder appeared during preparation; existing files preserved.')
                            stage.rename(output)
                    return finish(module, profile, output, reused, token, events, retail_target=edition['lift_target'])
            except (ValueError, OSError, KeyError) as exc:
                raise InstallerError(str(exc)) from exc
    finally:
        source.close()
