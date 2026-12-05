"""Explicit original optional DLC data; no download, license synthesis or game execution."""
import json
from pathlib import Path
import re

from .model import InstallerError, relative_path
from .safety import contained, file_digest

PROFILE = 'profiles/retail-v2.12-dlc.json'
HDD = 'dev_hdd0/game/BCUS98110/'
PACKS = {'interdiction': 'UP9000-BCUS98110_00-MAGPOWERPACK0001',
         'escalation': 'UP9000-BCUS98110_00-MAGPOWERPACK0002'}


def load(config, workspace, base_files, token):
    """Verify complete extracted originals and return separately owned HDD payload inputs."""
    if 'dlc' not in config:
        return {}, {}
    selection = config['dlc']
    if (config.get('retail_target') != 'retail-v2.12' or not isinstance(selection, dict)
            or not selection or set(selection) - PACKS.keys()):
        raise InstallerError('Optional DLC requires explicit known retail-v2.12 packs')
    from .native_build import _ordinary, _files
    try:
        profile_path = _ordinary(contained(workspace, PROFILE), False)
        profile = json.loads(profile_path.read_text(encoding='utf-8'))
        if (profile['schema'] != 1 or profile['target'] != 'retail-v2.12'
                or profile['title_id'] != 'BCUS98110'):
            raise ValueError('DLC profile target differs')
        _, profile_sha = file_digest(profile_path, token)
        files, metadata = {}, {}
        occupied = {name.casefold() for name in base_files}
        for pack, value in sorted(selection.items()):
            if not isinstance(value, str) or not value:
                raise ValueError('DLC input must name an extracted local directory')
            root = _ordinary(Path(value), True)
            definition = profile['packs'][pack]
            if definition['content_id'] != PACKS[pack]:
                raise ValueError('DLC content identity differs')
            expected, folded = {}, set()
            for row in definition['files']:
                name = row['path']; relative_path(name)
                if (name.casefold() in folded or type(row['size']) is not int or row['size'] <= 0
                        or not re.fullmatch('[0-9a-f]{64}', row['sha256'])
                        or not (name in ('PARAM.SFO', 'ICON0.PNG', 'PIC1.PNG', 'PS3LOGO.DAT')
                                or name.startswith(('USRDIR/run/mag/ps3/', 'USRDIR/edat/')))):
                    raise ValueError('Invalid DLC profile file')
                folded.add(name.casefold()); expected[name] = row
            if not expected or not any(name.startswith('USRDIR/run/mag/ps3/levels/') for name in expected):
                raise ValueError('DLC profile has no map payload')
            actual = {p.relative_to(root).as_posix() for p in _files(root, token)}
            if actual != set(expected):
                raise ValueError('DLC directory differs from the complete original file set')
            count = 0
            for name, row in expected.items():
                source = _ordinary(contained(root, name), False)
                size, sha = file_digest(source, token, expected_size=row['size'])
                if size != row['size'] or sha != row['sha256']:
                    raise ValueError('DLC file identity mismatch: ' + name)
                if name.startswith('USRDIR/'):
                    destination = HDD + name
                    if destination.casefold() in occupied:
                        raise ValueError('DLC would replace an existing package input: ' + name)
                    occupied.add(destination.casefold())
                    files[destination] = dict(source=source, size=size, sha256=sha)
                    count += 1
            metadata[pack] = dict(content_id=definition['content_id'], profile_sha256=profile_sha, file_count=count)
        return files, metadata
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise InstallerError(f'Invalid optional DLC input: {exc}') from exc


def stage(files, game, token):
    from .native_build import _ordinary, _copy_file
    for name, row in files.items():
        destination = contained(game, name)
        if destination.exists() or destination.is_symlink():
            raise InstallerError('Optional DLC destination already exists: ' + name)
        source = _ordinary(row['source'], False)
        size, sha = file_digest(source, token, expected_size=row['size'])
        if size != row['size'] or sha != row['sha256']:
            raise InstallerError('Optional DLC source changed before copying: ' + name)
        _copy_file(source, destination, token)
        size, sha = file_digest(destination, token, expected_size=row['size'])
        if size != row['size'] or sha != row['sha256']:
            raise InstallerError('Optional DLC copied identity mismatch: ' + name)
    return len(files)
