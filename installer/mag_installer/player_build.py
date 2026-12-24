"""One player action: validate inputs, acquire tools, build, and package MAG.

The recipe is bundled maintainer data. Players never select SDKs or JSON files.

Layout, in the installation location the player chooses:

- ``MAG``: the self-contained MAG folder: the app (``MAG.app``, or ``MAG/`` holding ``MAG.exe`` or
  ``MAG``), the game files it reads (``game/``) and, once played, its saves (``home/``) and launch
  logs (``logs/``). Nothing in it refers to the build folder; it can be moved or copied as a whole.
- ``MAG-build``: everything the build needs and leaves: its journal (``build.json``), settings,
  source kit, managed tools, workspace and build logs. A retry reuses it; once MAG works the player
  may delete it to reclaim space.

Installers before this layout (v0.5.6 and earlier) kept the build files inside the MAG folder. A
failed build's files become the build folder, ready for Retry build. A finished MAG is updated
from this installer's own source: the new MAG folder is built beside it as for a first build, gets
a copy of the saves, and takes its place; the old folder stays whole in ``MAG-old``
(`_replace_legacy`).

An existing MAG folder is updated in place (`update`; the swap is in update.py): the new app is
built and packaged in the build folder as for a first build, then only the app folder is swapped,
through a journal. After a successful update the build folder keeps only its logs, the previous
app (``MAG-build/previous``) and the journal.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from contextlib import contextmanager, nullcontext

from .model import InstallerError, host_key
from .native_build import FIRMWARE_SOURCE_STEPS
from .native_recipe import x86_level_override
from .pipeline import _exclusive_lock, _write_json
from .platforms import private_directory
from .safety import Cancellation, contained, file_digest


PLAYER_HOSTS = {'macos-arm64': 'Apple Silicon Macs', 'windows-x86_64': '64-bit Windows PCs', 'linux-x86_64': '64-bit Linux PCs'}


def _manifest(root):
    try:
        record = json.loads((Path(root) / 'release/player-build.json').read_text(encoding='utf-8'))
        if record.get('schema_version') != 1 or record.get('host') not in PLAYER_HOSTS:
            raise ValueError('unsupported manifest')
        return record
    except (OSError, ValueError, TypeError) as exc:
        raise InstallerError('This installer is missing its maintained MAG build kit. Obtain a complete installer build.') from exc


# The original target, and the one a kit manifest without retail_target was written for.
DEFAULT_RETAIL_TARGET = 'retail-v1.0'
V212_TARGET = 'retail-v2.12'
RETAIL_TARGETS = (DEFAULT_RETAIL_TARGET, V212_TARGET)
# The target each host's release kit holds when none is chosen: Windows ships retail 2.12 (its
# players use the separate 2.12 server world); macOS and Linux stay on retail 1.0 (the v1 live
# service). .github/scripts/check_release_kit_targets.py holds the same table for tagged builds.
# Hosts whose retail 2.12 build may include voice chat (docs/voice-chat-v212.md): the same service,
# capture and talker playback as their v1.0 builds. Linux 2.12 stays without it.
V212_VOICE_HOSTS = ('windows-x86_64', 'macos-arm64')
PLATFORM_RETAIL_TARGETS = {'windows-x86_64': V212_TARGET, 'macos-arm64': DEFAULT_RETAIL_TARGET,
                           'linux-x86_64': DEFAULT_RETAIL_TARGET}
TARGET_NAMES = {DEFAULT_RETAIL_TARGET: 'retail 1.0', V212_TARGET: 'retail 2.12'}


def platform_default_retail_target(host):
    """The kit target a player host gets when no target is chosen (PLATFORM_RETAIL_TARGETS)."""
    if host not in PLAYER_HOSTS:
        raise InstallerError(f'Unsupported player host: {host}')
    return PLATFORM_RETAIL_TARGETS[host]


def bundled_retail_target(root):
    """The target recorded in the bundled kit; unconfigured source checkouts report v1.0."""
    try:
        target = _manifest(root).get('retail_target', DEFAULT_RETAIL_TARGET)
    except InstallerError:
        return DEFAULT_RETAIL_TARGET  # readiness still reports the missing/invalid kit before a build
    if target not in RETAIL_TARGETS:
        raise InstallerError('The installer source kit declares an unsupported retail target.')
    return target


def supported_retail_targets(root):
    """The targets this installer can build: exactly the one its kit holds.

    A kit carries only the SDK checkouts its own target needs (native_recipe.sdk_roles), so the
    Windows release kit builds retail 2.12 and the macOS and Linux kits build retail 1.0. A source
    checkout without a kit offers both; readiness still refuses to build there."""
    try:
        _manifest(root)
    except InstallerError:
        return RETAIL_TARGETS
    return (bundled_retail_target(root),)


def default_retail_target(root):
    """The target a new install uses when none is chosen: the one the bundled kit holds.

    An existing MAG folder keeps its installed target when the kit holds it; an existing retail 1.0
    MAG meeting a 2.12 kit moves to 2.12 through a guided update (update())."""
    return bundled_retail_target(root)


def kit_target_message(kit_target, requested):
    """Why this installer cannot build `requested`, naming what its kit holds. Nothing is changed."""
    if kit_target == V212_TARGET:
        return ('This installer builds retail 2.12 only: its source kit holds the retail 2.12 tools, not the retail 1.0 '
                'ones. Choose retail 2.12 (Prepare 2.12 in the window, or --target retail-v2.12), or use a retail 1.0 '
                'installer (macOS, Linux, or an earlier Windows release) for a retail 1.0 MAG. Nothing was changed.')
    return (f'This installer builds {TARGET_NAMES.get(kit_target, kit_target)} only, not '
            f'{TARGET_NAMES.get(requested, requested)}. '
            + ('Retail 2.12 is built by the Windows installer. ' if requested == V212_TARGET else '')
            + 'Nothing was changed.')


V212_MIGRATION_NEEDS_INPUTS = (
    'This installer moves your retail 1.0 MAG to retail 2.12, which needs the 2.12 game files first. Choose Prepare 2.12 '
    '(or run prepare-v212) with your original BCUS98110 disc and the folder holding the 2.12 update PKG and its four patch '
    'PSARCs, decrypt the updated files with your own RPCS3, then choose the prepared folder (--source) and update again. '
    'Your current MAG, its saves and settings (home/), logs and previous version (Go back) stay unchanged until the update '
    'finishes. Nothing was changed.')


def readiness(root):
    try:
        record = _manifest(root)
        if host_key() != record['host']:
            raise InstallerError(f'This build of the MAG installer supports {PLAYER_HOSTS[record["host"]]}. Download the installer for this computer.')
        if not record.get('kit'):
            raise InstallerError(record.get('reason') or 'The maintained MAG source kit is missing from this installer.')
        kit = record['kit']
        if 'embedded' in kit:
            path = contained(Path(root), kit['embedded'])
            if not path.is_file() or path.stat().st_size != kit['size']:
                raise InstallerError('The installer’s MAG source kit is missing or incomplete. Obtain a complete installer build.')
        elif not str(kit.get('url', '')).startswith('https://'):
            raise InstallerError('The installer has no supported source-kit download.')
        from .managed_tools import readiness as tools_ready
        tools = tools_ready(root)
        if not tools.get('ready'):
            raise InstallerError(tools.get('reason', 'Managed build tools are unavailable.'))
        return {'ready': True, 'reason': ''}
    except InstallerError as exc:
        return {'ready': False, 'reason': str(exc)}


def locate_inputs(source, firmware=None):
    """Accept a prepared input folder or its PS3_GAME child, without searching the disk.

    firmware: the decrypted firmware module the player chose (for example the libsre.prx RPCS3's
    --decrypt wrote in its own dev_flash); without it, firmware/libsre.prx next to PS3_GAME."""
    source = Path(source).expanduser().resolve()
    if not source.is_dir():
        raise InstallerError('Choose the folder containing your MAG game files.')
    disc = source / 'PS3_GAME' if (source / 'PS3_GAME').is_dir() else source
    base = disc.parent if disc.name == 'PS3_GAME' else source
    selected = {
        'disc_root': disc,
        'eboot_elf': disc / 'USRDIR/EBOOT.elf',
        'engine_elf': disc / 'USRDIR/bin/mage_g.elf',
        # Its folder is resolved like the game folder's; the file itself must not be a link.
        'firmware': (Path(firmware).expanduser().absolute().parent.resolve() / Path(firmware).name if firmware
                     else base / 'firmware/libsre.prx'),
    }
    if firmware and selected['firmware'].is_dir():
        raise InstallerError(f'The firmware file you chose is a folder: {selected["firmware"]}. Choose the decrypted libsre.prx.')
    required = [disc / 'PARAM.SFO', disc / 'USRDIR/EBOOT.BIN', disc / 'USRDIR/bin/mage_g.self',
                selected['eboot_elf'], selected['engine_elf'], selected['firmware']]
    absent = [path for path in required if not path.is_file() or path.is_symlink()]
    missing = [path.relative_to(base).as_posix() if path.is_relative_to(base) else str(path) for path in absent]
    if missing:
        raise InstallerError('Your game folder is missing required prepared files: ' + ', '.join(missing) +
                             '. The installer needs the original game plus the executables and firmware you decrypted with '
                             'your own RPCS3; it never decrypts files itself. The guide command (or the installer window) '
                             'finds RPCS3\'s files and shows the exact commands.' +
                             ('\n' + FIRMWARE_SOURCE_STEPS if selected['firmware'] in absent else ''))
    return {key: str(value) for key, value in selected.items()}


def locate_v212_inputs(source, firmware=None, decrypted_dir=None):
    from .v212_prepare import decrypted_directory
    installation = Path(source).expanduser().absolute()
    if installation.is_symlink() or not installation.is_dir():
        raise InstallerError('Choose the verified 2.12 installation made by Prepare 2.12.')
    installation = installation.resolve()
    prepared = Path(decrypted_dir).expanduser().absolute() if decrypted_dir else decrypted_directory(installation)
    if decrypted_dir is None and not prepared.exists():
        prepared = installation / 'dev_hdd0/game/BCUS98110'
    selected = {'retail_target': 'retail-v2.12', 'installation': str(installation),
                'eboot_elf': str(prepared / 'USRDIR/EBOOT.elf'),
                'engine_elf': str(prepared / 'USRDIR/bin/mage_g.elf'),
                'pace_prx': str(prepared / 'USRDIR/bin/libpace_g.prx'),
                'firmware': str(Path(firmware).expanduser().absolute() if firmware else installation.parent / 'firmware/libsre.prx')}
    missing = [value for key, value in selected.items() if key not in ('retail_target', 'installation')
               and (not Path(value).is_file() or Path(value).is_symlink())]
    if missing:
        raise InstallerError('Prepare and decrypt the updated 2.12 inputs with your own RPCS3 first: ' + ', '.join(missing)
                             + '. Use prepare-v212 or the Prepare 2.12 window for the exact commands.')
    return selected


def _load_kit(root, record, destination, cache, token, events):
    from .tools import acquire
    from .managed_tools import extract_managed
    if 'embedded' in record:
        archive = contained(Path(root), record['embedded'])
    else:
        archive = acquire({**record, 'id': 'mag-source-kit'}, cache / 'downloads', token, events)
    size, digest = file_digest(archive, token, record['size'])
    if size != record['size'] or digest != record['sha256']:
        raise InstallerError('The MAG source kit failed verification. Obtain a fresh installer build.')
    extraction = {**record, 'archive': record.get('archive', record.get('format', 'tar.gz')),
                  'max_expanded_bytes': record.get('max_expanded_bytes', record.get('max_expanded_size'))}
    extract_managed(archive, destination, extraction, token=token)
    try:
        metadata = json.loads((destination / 'KIT.json').read_text(encoding='utf-8'))
        kit = {key: metadata[key] for key in ('schema_version', 'source_tree', 'sdks', 'jobs', 'native_graphics')}
        if 'retail_target' in metadata: kit['retail_target'] = metadata['retail_target']
        if 'source_revision' in metadata: kit['source_revision'] = metadata['source_revision']
        if 'v212_render_adapter_lab' in metadata: kit['v212_render_adapter_lab'] = metadata['v212_render_adapter_lab']
        for item in metadata['source_inventory']:
            path = contained(contained(destination, kit['source_tree']), item['path'])
            found_size, found_hash = file_digest(path, token, item['size'])
            if (found_size, found_hash) != (item['size'], item['sha256']):
                raise InstallerError('The native source kit inventory does not match its files.')
        return kit
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise InstallerError('The maintained native source kit metadata is incomplete.') from exc


def _binding(inputs, record, token):
    identities = {}
    if inputs.get('retail_target') == 'retail-v2.12':
        files = {key: Path(inputs[key]) for key in ('eboot_elf', 'engine_elf', 'pace_prx', 'firmware')}
        files['installation-receipt'] = Path(inputs['installation']) / 'installation-receipt.json'
        for key, path in files.items():
            size, digest = file_digest(path, token)
            identities[key] = {'path': str(path.resolve()), 'size': size, 'sha256': digest}
        result = {'host': record['host'], 'kit': record['kit'], 'inputs': identities, 'retail_target': 'retail-v2.12'}
        if inputs.get('package_folder'):
            from .pkg_import import scan
            result['additional_packages'] = scan(inputs['package_folder'], token)
        return result
    disc = Path(inputs['disc_root'])
    files = {**{key: Path(inputs[key]) for key in ('eboot_elf', 'engine_elf', 'firmware')},
             **{name: disc / name for name in ('PARAM.SFO', 'USRDIR/EBOOT.BIN', 'USRDIR/bin/mage_g.self')}}
    for key, path in files.items():
        size, digest = file_digest(path, token)
        identities[key] = {'path': str(path.resolve()), 'size': size, 'sha256': digest}
    return {'host': record['host'], 'kit': record['kit'], 'input_identities': record.get('input_identities'), 'inputs': identities}


def validate_target_kit(kit, root, target):
    if kit.get('retail_target', 'retail-v1.0') != target:
        raise InstallerError('The source kit target differs from the requested installation.')
    if target == 'retail-v2.12':
        runtime = kit.get('sdks', {}).get('runtime-v212')
        if not isinstance(runtime, dict):
            raise InstallerError('The source kit lacks the reviewed runtime-v212 role. Obtain an updated retail 2.12 installer.')
        path = contained(contained(root, runtime['path']), 'runtime/prx/prx_loader.h')
        if not path.is_file() or b'#define PRX_LOADED_EXPORT_LIMIT ' not in path.read_bytes():
            raise InstallerError('The source kit runtime lacks the typed loaded-library API required by original '
                                 'libpace_g. A reviewed 2.12 SDK pin is required before building; the current MAG was not changed.')


BUILD_SUFFIX = '-build'
# What a build folder may hold. MAG and MAG.app are package stages of a failed build an
# earlier installer made inside its MAG folder (adopted by _adopt_failed_legacy).
BUILD_ENTRIES = {'logs', 'build.json', 'build-kit', 'managed-tools', 'build-settings.json', 'build-work', 'package',
                 'MAG', 'MAG.app', '.build-work.native-lock', 'build.pending', 'build-settings.pending',
                 'previous', 'previous.old'}  # the app an update replaced (update.py)
BUILD_STAGES = ('build-kit', 'build-work', 'package', 'MAG', 'MAG.app')
# A finished MAG folder of the earlier layout: the build folder's entries plus the player's own.
LEGACY_ENTRIES = BUILD_ENTRIES | {'home', 'launch-error.log'}
# The deepest build path below the installation location on Windows: <MAG>-build\build-work.
WINDOWS_BUILD_RESERVE = len(BUILD_SUFFIX + '\\build-work')


def build_folder(output):
    """The build folder beside a MAG folder."""
    output = Path(output)
    return output.with_name(output.name + BUILD_SUFFIX)


def app_name(host):
    return 'MAG.app' if host == 'macos-arm64' else 'MAG'


def _read_journal(path):
    if path.is_symlink() or not path.is_file():
        return None
    try:
        status = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return status if isinstance(status, dict) and status.get('schema_version') == 2 else None


def legacy_journal(output):
    """The journal of a MAG folder that an earlier installer built with its build files inside it."""
    output = Path(output)
    if output.is_symlink() or not output.is_dir():
        return None
    status = _read_journal(output / 'build.json')
    return status if status is not None and status.get('layout', 1) == 1 else None


def _retry_status(build, output, binding):
    if build.is_symlink() or not build.is_dir() or (build / 'build.json').is_symlink():
        raise InstallerError('Retry requires an owned incomplete MAG build folder, without symlinks.')
    try:
        status = json.loads((build / 'build.json').read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise InstallerError('Unknown build folder; no matching MAG retry journal. Existing files are preserved.') from exc
    if not isinstance(status, dict) or status.get('schema_version') != 2 or status.get('state') not in ('incomplete', 'building') or status.get('output') != str(output):
        raise InstallerError('Retry requires a matching incomplete build with the same input identities, source kit and host. Existing files are preserved.')
    if status.get('binding') != binding:
        previous = status.get('binding', {})
        # A rejected preflight has never entered tool setup or a build. Permit
        # correction of those same selected files, while retaining the failed
        # attempt evidence. Host/source-kit changes still require a fresh folder.
        compatible = isinstance(previous, dict) and all(previous.get(key) == binding.get(key)
                     for key in ('host', 'kit', 'input_identities'))
        old_inputs = previous.get('inputs', {}) if isinstance(previous, dict) else {}
        same_paths = isinstance(old_inputs, dict) and set(old_inputs) == set(binding['inputs']) and all(
            isinstance(old_inputs[key], dict) and old_inputs[key].get('path') == value['path']
            for key, value in binding['inputs'].items())
        if not (status.get('state') == 'incomplete' and status.get('preflight_rejected') is True and status.get('tools_started') is False and compatible and same_paths):
            raise InstallerError('Retry requires a matching incomplete build with the same input identities, source kit and host. Existing files are preserved.')
    if type(status.get('attempt')) is not int or status['attempt'] < 1 or type(status.get('managed_complete')) is not bool:
        raise InstallerError('Unknown retry journal; existing files are preserved.')
    if any(p.name not in BUILD_ENTRIES or p.is_symlink() for p in build.iterdir()):
        raise InstallerError('Unknown files or symlinks in the build folder; existing files are preserved.')
    # Stage directories are renamed intact, so their legitimate SDK/tool symlinks
    # are never followed. Log destinations, which we write into, must be ordinary.
    if _logs_hold_links(build / 'logs'):
        raise InstallerError('Retry logs contain symlinks; existing files are preserved.')
    return status


def _logs_hold_links(logs):
    """Whether the build logs hold a link where a retry writes. A failed attempt's kept build files
    (logs/attempts/<n>/<stage>) can hold hundreds of thousands of files and their own SDK links; a
    retry writes only into their logs/ folder, so only that is walked there."""
    if logs.is_symlink():
        return True
    pending = [(logs, ())] if logs.is_dir() else []
    while pending:
        folder, parts = pending.pop()
        with os.scandir(folder) as entries:
            for entry in entries:
                path = Path(entry.path)
                if entry.is_symlink() or getattr(os.path, 'isjunction', lambda _p: False)(path):
                    return True
                if not entry.is_dir(follow_symlinks=False):
                    continue
                inner = (*parts, entry.name)
                if len(inner) == 3 and inner[0] == 'attempts' and entry.name in (*BUILD_STAGES, 'managed-tools'):
                    kept = path / 'logs'
                    if kept.is_symlink():
                        return True
                    if kept.is_dir():
                        pending.append((kept, (*inner, 'logs')))
                    continue
                pending.append((path, inner))
    return False


def _prepare_retry(build, status, token, events=None):
    """Retain diagnostics, and move the failed attempt's journal-owned scratch roots
    beside its journal (keeping its output) instead of deleting them.

    This is replayable after a power failure: the attempt number changes only
    after all cleanup succeeds, and the original attempt journal is never replaced.
    """
    native_lock = build / '.build-work.native-lock'
    with (_exclusive_lock(native_lock, True) if native_lock.exists() else nullcontext()):
        _clean_retry_scratch(build, status, token, events or (lambda event: None))


def _in_use(action, path, error, build):
    from .platforms import in_use_message
    return InstallerError(in_use_message(action, path, error, (build,)))


def _clean_retry_scratch(build, status, token, events=lambda event: None):
    from .platforms import move_directory, remove_tree
    attempt = build / 'logs' / 'attempts' / str(status['attempt'])
    events({'event': 'retry-cleanup', 'path': str(attempt),
            'message': f'Setting the failed attempt\'s build files aside in {attempt}'})
    attempt.mkdir(parents=True, exist_ok=True)
    prior = attempt / 'build.json'
    if not prior.exists():
        _write_json(prior, status)
    diagnostics = [('build-settings.json', 'build-settings.json'),
                   ('build-work/native-build.json', 'native-build.json')]
    for stage in ('build', 'build-engine'):
        parent = build / 'build-work/workspace' / stage
        if parent.is_symlink() or not parent.resolve().is_relative_to(build.resolve()):
            continue
        for path in parent.glob('*.receipt.json'):
            diagnostics.append((str(path.relative_to(build)), stage + '-' + path.name))
    for source, target in diagnostics:
        path = build / source
        if path.is_file() and not path.is_symlink():
            shutil.copy2(path, attempt / target)
    stages = list(BUILD_STAGES)
    if not status['managed_complete']:
        stages.append('managed-tools')
    # Only the most recent failed attempt keeps its output: older attempts keep
    # their logs and journal, so a series of retries holds at most one extra copy.
    for older in (build / 'logs' / 'attempts').iterdir():
        token.check()
        if older == attempt or older.is_symlink() or not older.is_dir():
            continue
        for name in (*BUILD_STAGES, 'managed-tools'):
            kept = older / name
            if kept.is_symlink() or not kept.is_dir():
                continue
            for entry in kept.iterdir():
                if entry.name == 'logs':
                    continue
                token.check()
                try:
                    remove_tree(entry)
                except OSError as exc:
                    raise _in_use(f'remove an older attempt\'s build files ({kept})', entry, exc, build) from exc
    for name in stages:
        token.check()
        stage = build / name
        if not stage.exists():
            continue
        if stage.is_symlink() or not stage.is_dir():
            raise InstallerError('Retry scratch must be an ordinary owned directory.')
        logs = stage / 'logs'
        if logs.is_dir() and not logs.is_symlink() and any(path.is_symlink() for path in logs.rglob('*')):
            raise InstallerError('Stage logs contain symlinks; retry cleanup was stopped.')
        # The failed attempt's output is kept, not deleted: these exact roots are
        # owned scratch recorded by the matching journal, moved intact (their SDK
        # and tool symlinks are never followed) beside that attempt's journal.
        kept = attempt / name
        if not kept.exists():
            try:
                move_directory(stage, kept)
            except OSError as exc:
                raise _in_use(f'move {stage} to {kept}', stage, exc, build) from exc
            continue
        # An interrupted earlier cleanup already kept a copy: keep its logs too.
        if logs.is_dir() and not logs.is_symlink():
            shutil.copytree(logs, kept / 'logs', dirs_exist_ok=True)
        try:
            remove_tree(stage)
        except OSError as exc:
            raise _in_use(f'remove {stage} (its logs are kept in {kept})', stage, exc, build) from exc
    for name in ('build-settings.json', 'build.pending', 'build-settings.pending'):
        path = build / name
        if path.exists():
            path.unlink()


def _adopt_failed_legacy(output, build, status, events):
    """A failed build an earlier installer made inside its MAG folder becomes the build folder.

    Its managed tools record their old absolute location, so the retry rebuilds them.
    """
    if status.get('state') not in ('incomplete', 'building') or status.get('output') != str(output):
        raise InstallerError(f'{output} holds an unknown or mismatched MAG build journal. Existing files are preserved.')
    unknown = sorted(p.name for p in output.iterdir() if p.name not in BUILD_ENTRIES or p.is_symlink())
    if unknown:
        raise InstallerError(f'{output} holds files this installer does not know ({", ".join(unknown)}). Move them aside, then retry. Existing files are preserved.')
    output.rename(build)
    status.update(layout=2, build=str(build), managed_complete=False)
    _write_json(build / 'build.json', status)
    events({'event': 'layout-migrated', 'build': str(build),
            'message': f'Moved the earlier failed build out of the MAG folder, to {build}. The retry continues from there.'})


OLD_SUFFIX = '-old'
# The verified copy of the game a finished build of the earlier layout kept in its workspace.
LEGACY_GAME = 'build-work/workspace/local/retail-v1.0'


def old_folder(output):
    """Where an update puts a MAG folder of the earlier layout, whole."""
    output = Path(output)
    return output.with_name(output.name + OLD_SUFFIX)


def _check_legacy(output, legacy, host, token):
    """Refuse, changing nothing, a MAG folder of the earlier layout that an update cannot replace."""
    from .update import DESKTOP_ENTRIES
    built = (legacy.get('binding') or {}).get('host')
    if built != host:
        raise InstallerError(f'{output} was built for {PLAYER_HOSTS.get(built, "another kind of computer")}. Nothing was changed.')
    home = output / 'home'
    if home.is_symlink():
        raise InstallerError(f'{home} is a link, so your saves are kept outside {output} and this update cannot bring them over. '
                             'Put the folder it points to in its place, then update again. Nothing was changed.')
    unknown = sorted(p.name for p in output.iterdir()
                     if p.name not in LEGACY_ENTRIES | DESKTOP_ENTRIES or p.is_symlink())
    if unknown:
        raise InstallerError(f'{output} holds files this installer does not know ({", ".join(unknown)}). Move them aside, '
                             'then update again. Nothing was changed.')
    old = old_folder(output)
    if old.exists() or old.is_symlink():
        raise InstallerError(f'The update moves {output} to {old}, which already exists. Move that folder aside, then update '
                             'again. Nothing was changed.')
    # Every save must be readable now, not only after the build.
    for path in _home_files(home):
        token.check()
        if path.is_symlink():
            if os.name == 'nt':
                raise InstallerError(f'{path} is a link, which this update cannot bring over. Put the file or folder it points '
                                     'to in its place, then update again. Nothing was changed.')
        elif path.is_file():
            try:
                with path.open('rb') as stream:
                    stream.read(1)
            except OSError as exc:
                raise _unreadable_save(exc, path) from exc


def _unreadable_save(error, path):
    return InstallerError(f'Your saves cannot be copied: {error.filename or path} ({error.strerror or error}). Close programs '
                          'that use it and check that you may read it, then update again. Your MAG was not changed.')


def _home_files(home):
    """Everything in home/ that an update of the earlier layout brings over: files, folders and
    links. Left out is player/server, a second view of all the game's files that MAG 0.9.0 and
    earlier linked there: it is no player data, MAG makes its own again, and a copy could take the
    game's full size."""
    def unreadable(error):
        raise _unreadable_save(error, home) from error
    if not home.is_dir():
        return
    for folder, folders, files in os.walk(home, onerror=unreadable):
        folder = Path(folder)
        if folder == home / 'player' and 'server' in folders:
            folders.remove('server')
        for name in folders + files:
            path = folder / name
            if path.is_symlink() or path.is_dir() or path.is_file():
                yield path


def _home_contents(home, token):
    """What home/ holds (_home_files), to compare a copy with it: links by target, files by bytes."""
    found = {}
    for path in _home_files(home):
        try:
            found[path.relative_to(home).as_posix()] = (os.readlink(path) if path.is_symlink() else
                                                         'folder' if path.is_dir() else file_digest(path, token))
        except OSError as exc:
            raise _unreadable_save(exc, path) from exc
    return found


def _copy_home(home, destination, token):
    """Copy home/ (_home_files) and flush every file to the drive; home itself is only read."""
    folders = [(home, destination)]
    destination.mkdir()
    for path in _home_files(home):
        token.check()
        copy = destination / path.relative_to(home)
        try:
            if path.is_symlink():
                os.symlink(os.readlink(path), copy)
            elif path.is_dir():
                copy.mkdir()
                folders.append((path, copy))
            else:
                with path.open('rb') as source, copy.open('xb') as target:
                    shutil.copyfileobj(source, target, 1024 * 1024)
                    target.flush()
                    os.fsync(target.fileno())
                shutil.copystat(path, copy)
        except OSError as exc:
            raise _unreadable_save(exc, path) from exc
    for source, copy in reversed(folders):
        shutil.copystat(source, copy)
        _flush(copy)


def _flush(path):
    """Ask the drive to keep a file or folder now. Best effort: some cannot be opened for it."""
    try:
        handle = os.open(path, (os.O_RDWR | os.O_BINARY) if os.name == 'nt' else os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(handle)
    except OSError:
        pass
    finally:
        os.close(handle)


def _early_saves(output):
    """The saves MAG v0.1 to v0.3 kept in each launch's own log folder, newest first."""
    found = [path for path in (output / 'logs').glob('launch-*/gamedata') if any(item.is_file() for item in path.rglob('*'))]
    return sorted(found, key=lambda path: path.stat().st_mtime, reverse=True)


def new_build_steps(output, where):
    """How to get the new version when the MAG in output cannot be updated, and what comes along."""
    saves, early = output / 'home/gamedata', _early_saves(output)
    copy = ('after the build and before you first start the new MAG, make a folder named home inside the MAG folder the build '
            'made (beside its game folder) and copy ')
    lines = [f'To get the new version, build a new MAG: make a new folder {where}, choose it as the installation location and '
             'click Build MAG. This is a full build: it can take most of an hour or more, and up to about 40 GB of free space '
             'while it runs.',
             f'The MAG in {output} stays as it is and keeps working as it does now.']
    if saves.is_dir() and any(path.is_file() for path in saves.rglob('*')):
        lines.append(f'Your saves do not come along by themselves. To take them along, {copy}{saves} into it.')
    elif not early:
        lines.append(f'No saves were found in {output}.')
    if early:
        more = f' and {len(early) - 3} more in {output / "logs"}' if len(early) > 3 else ''
        lines.append(f'MAG 0.1 to 0.3 kept separate saves for every launch. Yours, newest first: {", ".join(map(str, early[:3]))}{more}. '
                     f'To use one of them, {copy}that gamedata folder into it.')
    lines.append('Your settings, controls and any linked account are kept outside the MAG folder, and the new MAG picks them up by '
                 'itself. Both share them, so the old MAG may ignore or reset options the new one saves.')
    return '\n\n'.join(lines)


def _launch_saves_text(folder, where):
    """Names those saves, as they are (or will be) found below the folder where; '' without any."""
    found = [str(Path(where) / path.relative_to(folder)) for path in _early_saves(Path(folder))]
    if not found:
        return ''
    more = f', and {len(found) - 3} more in {Path(where) / "logs"}' if len(found) > 3 else ''
    return (' MAG v0.3 and earlier kept separate saves for each launch. Those are not copied to the new MAG; they stay in '
            + ', '.join(found[:3]) + more + '.')


def _has_saves(home):
    return any(path.is_file() for path in _home_files(home / 'gamedata'))


def _replace_legacy(output, build, status, host, write, token, events):
    """Put the new MAG folder in the place of one of the earlier layout.

    The old folder is only read and then renamed: it stays whole, saves and logs included, in
    MAG-old, and starts from there. The new one is complete and checked, with a copy of the saves,
    before the two renames; a failure between them puts the old folder back, and so does the next
    run after an interruption (_recover_legacy_swap).
    """
    from . import update as updating
    stage, old, home = build / 'package', old_folder(output), output / 'home'
    app = stage / app_name(host)
    events({'event': 'stage-start', 'stage': 'update-swap'})
    updating.verify_app(app, host, stage, token)
    updating.supervisor_check(app, host)
    swap = status['swap'] = {'kind': 'legacy', 'phase': 'copying', 'old': str(old),
                             'from_version': status['update']['from_version'],
                             'to_version': updating.app_version(app, host),
                             'app': file_digest(updating.runtime_path(app, host), token)[1]}
    write(status)
    for path in stage.rglob('*'):
        token.check()
        if path.is_file() and not path.is_symlink():
            _flush(path)
    # The saves last, right before the renames: a MAG played meanwhile must not lose that session.
    for attempt in range(3):
        if home.is_dir():
            _copy_home(home, stage / 'home', token)
        reason = updating.running_reason(output, host, events, check_lock=False)
        if reason:
            raise InstallerError(reason)
        if _home_contents(home, token) == _home_contents(stage / 'home', token):
            break
        updating._remove(stage / 'home')
    else:
        raise InstallerError(f'Your saves could not be copied completely: {home} keeps changing, or the drive returns other '
                             'data than was written. Your MAG was not changed.')
    updating.validate_mag_folder(stage, host)
    token.check()
    swap['phase'] = 'renaming'
    write(status)
    _flush(build)
    moved = False
    try:
        # Neither rename ever replaces or merges into an existing folder (platforms.publish_directory).
        # On Windows both fail while a program holds a file inside open.
        updating._step('legacy-before')
        updating._rename(output, old)
        moved = True
        updating._step('legacy-between')
        updating._rename(stage, output)
    except Exception as exc:
        if moved:
            try:
                updating._rename(old, output)
            except Exception as again:
                raise InstallerError(f'The update could not finish ({exc}), and the earlier MAG could not be renamed back '
                                     f'({again}). Nothing is lost: it is whole in {old}. Close programs that use these '
                                     f'folders and run the installer again for {output}: it puts it back first.') from exc
        swap['phase'] = 'rolled-back'
        raise InstallerError(f'{exc}. The earlier MAG is in {output}, unchanged. Close MAG and any program or window that uses '
                             'that folder, then update again.') from exc
    updating._step('legacy-after')
    return _legacy_replaced(output, build, status, host, write)


def _legacy_replaced(output, build, status, host, write):
    """Record that the new MAG folder is in place, and remove the build's work."""
    from . import update as updating
    status['swap']['phase'] = 'cleaning'
    status.update(state='complete', app=str(output / app_name(host)))
    write(status)
    updating._step('legacy-cleaning')
    updating.clean_workspace(build, status)
    status['swap']['phase'] = 'done'
    write(status)
    return output / app_name(host)


def _legacy_done(output, swap):
    old = Path(swap['old'])
    saves = (f'The saves and game data in its home folder were copied to {output / "home"}.' if _has_saves(old / 'home') else
             'It had no saves in its home folder to copy.')
    return (f'MAG was updated{" to " + swap["to_version"] if swap.get("to_version") else ""} in {output}. The earlier MAG is '
            f'whole in {old}. {saves}{_launch_saves_text(old, old)} Its launch logs are only there. Your settings, controls and '
            f'any linked account were kept; the earlier MAG shares them and may ignore or reset options the new one saves. Keep {old} at least until you have started the new MAG and seen your saves in it.')


def legacy_notice(plan):
    """What a player is told before an update of the earlier layout starts: earlier installers only
    moved such a folder, in minutes, so a full build must not come as a surprise."""
    from .update import DEFAULT_PEAK_BYTES, size_text
    peak, folder = plan['remembered'].get('peak_build_bytes'), plan['folder']
    saves = ('The saves and game data in its home folder are copied to the new MAG.' if _has_saves(folder / 'home') else
             'It has no saves in its home folder to copy.')
    return (f'{plan["output"]} was built by an earlier installer, so this update is a full build: it can take most of an hour or '
            f'more and needs about {size_text(peak if type(peak) is int and peak > 0 else DEFAULT_PEAK_BYTES)} free while it runs. '
            f'{saves}{_launch_saves_text(folder, plan["legacy"])} Your settings, controls and any linked account stay. The '
            f'earlier MAG is not changed, only renamed to {plan["legacy"]} at the end; its launch logs stay there.')


def _interrupted_legacy_swap(output, build):
    """The journal of a replacement (_replace_legacy) that stopped at its renames or after, or None."""
    status = _read_journal(build / 'build.json') if build.is_dir() and not build.is_symlink() else None
    swap = (status or {}).get('swap')
    return (status if isinstance(swap, dict) and swap.get('kind') == 'legacy' and swap.get('phase') in ('renaming', 'cleaning')
            and status.get('output') == str(output) else None)


def _recover_legacy_swap(root, output, build, token, events):
    """After a replacement that stopped at its renames (power loss, a kill): keep the new MAG folder
    only when it is in place and proves whole, else put the earlier one back, with whatever was
    played in it since; the update then starts again. Returns whether the new one is in place."""
    if _interrupted_legacy_swap(output, build) is None:
        return False
    from . import update as updating
    host, old, stage = _manifest(root)['host'], old_folder(output), build / 'package'
    with _exclusive_lock(output.with_name('.' + output.name + '.player-lock'), True, events, reclaim=True):
        status = _interrupted_legacy_swap(output, build)
        if status is None:
            return False
        swap = status['swap']
        def write(value):
            _write_json(build / 'build.json', value)
        for folder in (output, old):
            reason = updating.running_reason(folder, host, events)
            if reason:
                raise InstallerError(reason)
        problem = 'it stopped between its last steps'
        if output.exists() or output.is_symlink():
            if legacy_journal(output) is not None:
                swap['phase'] = 'rolled-back'  # it never left its place
                write(status)
                return False
            record = updating.runtime_path(output / app_name(host), host)
            if output.is_symlink() or not record.is_file() or file_digest(record, token)[1] != swap.get('app'):
                raise InstallerError(f'An interrupted update left the earlier MAG in {old}, whole, but {output} is now something '
                                     'else. Move that aside, then run the installer again: it puts the earlier MAG back first. '
                                     'Nothing was changed.')
            try:
                updating.verify_app(output / app_name(host), host, output, token)
                updating.supervisor_check(output / app_name(host), host)
                # Until the new MAG is started for the first time its saves are the copy, so any
                # difference is damage, or progress made in the earlier one.
                started = (output / 'logs').exists()
                if not started and old.is_dir() and _home_contents(old / 'home', token) != _home_contents(output / 'home', token):
                    raise InstallerError('its saves are not the same as the earlier MAG\'s')
            except InstallerError as exc:
                if not old.is_dir():
                    raise
                problem = str(exc)
                updating._rename(output, stage)
            else:
                _legacy_replaced(output, build, status, host, write)
                events({'event': 'player-build-complete', 'output': str(output), 'app': status['app'], 'build': str(build),
                        'logs': status['logs'], 'updated': True, 'message': _legacy_done(output, swap)})
                return True
        if not old.is_dir():
            raise InstallerError(f'An interrupted update left the earlier MAG in {old}, but it is no longer there. Put it back '
                                 f'there and run the installer again. A copy of its saves is in {stage / "home"}.')
        updating._rename(old, output)
        swap['phase'] = 'rolled-back'
        status['state'] = 'incomplete'
        write(status)
        events({'event': 'update-notice', 'message': f'The last update did not finish ({problem}). The earlier MAG is back in '
                                                     f'{output}, with everything it holds.'})
        return False


def _resume_migration(output, build, status, name, events):
    """Finish a move to the self-contained layout that an earlier installer began and that stopped
    while the player's files moved. (Updates now build a new MAG folder instead.)"""
    stage, phase = output / 'package', status['migration']
    if phase == 'moving':
        if not (stage / name).is_dir():
            raise InstallerError(f'{stage} is incomplete. Existing files are preserved.')
        # The player's own files: saves, the server overlay and launch logs.
        for entry in ('home', 'launch-error.log'):
            if (output / entry).exists() and not (stage / entry).exists():
                (output / entry).rename(stage / entry)
        (stage / 'logs').mkdir(exist_ok=True)
        for launch in sorted((output / 'logs').glob('launch-*')) if (output / 'logs').is_dir() else ():
            if not launch.is_symlink() and not (stage / 'logs' / launch.name).exists():
                launch.rename(stage / 'logs' / launch.name)
        status.update(layout=2, build=str(build), output=str(output), app=str(output / name), migration='swapping')
        _write_json(output / 'build.json', status)
        output.rename(build)
        phase = 'swapping'
    if phase != 'swapping':
        raise InstallerError(f'Unknown migration journal in {output}. Existing files are preserved.')
    return _finish_migration(output, build, status, name, events)


def _finish_migration(output, build, status, name, events):
    """The last migration step: publish the staged MAG folder, then drop the superseded app."""
    if output.exists() or output.is_symlink():
        raise InstallerError(f'{output} appeared during the move; the new MAG folder is kept in {build / "package"}.')
    (build / 'package').rename(output)
    old_app = build / name
    if old_app.is_dir() and not old_app.is_symlink():
        shutil.rmtree(old_app)
    status.update(migration='complete', migrated_from_layout=1)
    _write_json(build / 'build.json', status)
    message = (f'MAG is now self-contained in {output}: move or copy that folder as a whole. Its build files are in '
               f'{build}; delete that folder to reclaim space. Nothing was rebuilt.')
    events({'event': 'player-build-complete', 'output': str(output), 'app': str(output / name), 'build': str(build),
            'logs': str(build / 'logs'), 'migrated': True, 'message': message})
    return output


def _publish(output, build, status, name):
    """Move the staged MAG folder into place; the journal records each side of the rename."""
    if output.exists() or output.is_symlink():
        raise InstallerError(f'{output} already exists; the new MAG folder is kept in {build / "package"}. Move the existing folder aside and retry.')
    status['state'] = 'publishing'
    _write_json(build / 'build.json', status)
    (build / 'package').rename(output)
    status.update(state='complete', app=str(output / name))
    _write_json(build / 'build.json', status)


def install(root, source, output, cache, token=None, events=None, retry=False, jobs=None, voice=None, firmware=None,
            _update=None, retail_target='retail-v1.0', decrypted_dir=None, package_folder=None):
    """firmware: the decrypted firmware module the player chose, else firmware/libsre.prx next to PS3_GAME.
    jobs: the compile job count the player chose (a number, or 'auto' for this computer's
    default); None uses the remembered choice or the default (build_jobs.py). Checked first.
    voice: True or False to build with or without voice chat; None uses MAG_VOICE, else the
    remembered choice, else off (voice_option.py). Also checked first.
    _update: set only by update(), which holds the player lock, prepares the build folder and
    swaps the new app into the existing MAG folder instead of publishing a new one."""
    token = token or Cancellation()
    reported = events or (lambda event: None)
    stages, started = [], time.monotonic()
    package_warnings = {}  # add-on pack files that differ from the known-good ones (pkg_import.py)
    def events(event):
        # When each stage starts, for the durations installs.json records.
        if event.get('event') == 'stage-start' and event.get('stage'):
            stages.append((event['stage'], time.monotonic()))
        if event.get('event') == 'package-identity-mismatch':
            package_warnings[event['name'], event['pack']] = event
        reported(event)
    root, source, output, cache = (Path(p).expanduser().absolute() for p in (root, source, output, cache))
    if retail_target not in ('retail-v1.0', 'retail-v2.12'):
        raise InstallerError('Choose retail-v1.0 or retail-v2.12.')
    v212 = retail_target == 'retail-v2.12'
    build = build_folder(output)
    legacy = None
    if _update is None:
        if _recover_legacy_swap(root, output, build, token, events):
            return output
        legacy = legacy_journal(output)
        if legacy is not None and legacy.get('state') == 'complete' and legacy.get('migration') != 'moving':
            # A finished MAG folder of the earlier layout: build the new MAG and put it in its place.
            return update(root, output, cache, source=source, firmware=firmware, token=token, events=reported, jobs=jobs,
                          voice=voice, retail_target=retail_target, decrypted_dir=decrypted_dir, package_folder=package_folder)
    from . import build_jobs, voice_option
    jobs, jobs_source = build_jobs.resolve(cache, jobs)
    environ = _update['environ'] if _update else os.environ
    unavailable = False
    if v212 and host_key() not in V212_VOICE_HOSTS:
        # Voice chat on 2.12 is offered on Windows and macOS (docs/voice-chat-v212.md).
        if voice is True or environ.get('MAG_VOICE') == '1':
            raise InstallerError('Voice chat for the 2.12 build is offered on Windows and macOS only; choose --no-voice.')
        # Built without it. The remembered choice is shared with this computer's retail 1.0 builds,
        # so only an explicit choice (--no-voice, MAG_VOICE=0) changes it, as it always does.
        unavailable = voice is None and voice_option.from_environment(environ) is None
        voice = False
    if unavailable:
        voice_source = 'default'
    elif _update and voice is None and voice_option.from_environment(environ) is None and _update.get('voice') is not None:
        voice, voice_source = _update['voice'], 'kept'  # the option the app being updated was built with
    else:
        voice, voice_source = voice_option.resolve(cache, environ, voice)
    state = readiness(root)
    if not state['ready']:
        raise InstallerError(state['reason'])
    if bundled_retail_target(root) != retail_target:
        raise InstallerError(kit_target_message(bundled_retail_target(root), retail_target))
    if not output.parent.is_dir() or output.parent.is_symlink():
        raise InstallerError('Choose an installation location inside an existing ordinary folder')
    lock = output.with_name('.' + output.name + '.player-lock')
    if legacy is not None and legacy.get('state') == 'complete':
        if build.exists() or build.is_symlink():
            raise InstallerError(f'{output} was built by an earlier installer, and {build} already exists, so its build files '
                                 'cannot move there. Move that folder aside, then Build MAG again. Existing files are preserved.')
        with _exclusive_lock(lock, True, events, reclaim=True):
            return _resume_migration(output, build, legacy_journal(output) or legacy, app_name(_manifest(root)['host']), events)
    journal_now = (_read_journal(build / 'build.json') if _update is None and build.is_dir() and not build.is_symlink()
                   else None)
    if journal_now is not None and journal_now.get('migration') == 'swapping' and not output.exists() and (build / 'package').is_dir():
        with _exclusive_lock(lock, True, events, reclaim=True):
            return _finish_migration(output, build, journal_now, app_name(_manifest(root)['host']), events)
    if journal_now is not None and journal_now.get('state') == 'publishing' and output.is_dir() and not (build / 'package').exists():
        # Interrupted between moving the MAG folder into place and recording it.
        with _exclusive_lock(lock, True, events, reclaim=True):
            name = app_name(_manifest(root)['host'])
            journal_now.update(state='complete', app=str(output / name))
            _write_json(build / 'build.json', journal_now)
            events({'event': 'player-build-complete', 'output': str(output), 'app': str(output / name),
                    'build': str(build), 'logs': str(build / 'logs'), 'message': f'MAG was built in {output}.'})
            return output
    if retry and legacy is None and (output.exists() or output.is_symlink()):
        raise InstallerError(f'{output} already exists; a retry creates a new MAG folder there. Move it aside, then retry. Existing files are preserved.')
    if not retry and _update is None:
        if output.exists() or output.is_symlink():
            raise InstallerError('Output already exists. Use Retry build or build --retry for a matching failed build.')
        if build.exists() or build.is_symlink():
            raise InstallerError(f'Build files from an earlier MAG build are in {build}. Use Retry build for a failed build, '
                                 'or delete that folder (or choose another installation location) to build again. Existing files are preserved.')
    source_real, cache_real = source.resolve(), cache.resolve()
    for writable in (output.resolve(), build.resolve(), cache_real):
        if writable.is_relative_to(source_real) or source_real.is_relative_to(writable):
            if _update is not None and writable == output.resolve() and source_real in (
                    (output / 'game').resolve(), (output / LEGACY_GAME).resolve()):
                continue  # an update may read the MAG folder's own game files, which it never changes
            raise InstallerError('Output and cache must be separate from the owned input tree')
    for folder in (output.resolve(), build.resolve()):
        if cache_real.is_relative_to(folder) or folder.is_relative_to(cache_real):
            raise InstallerError('Output and cache must be separate directories')
    token.check()
    events({'event': 'stage-start', 'stage': 'validate', 'message': 'Checking your game files'})
    if package_folder and not v212:
        raise InstallerError('Additional PKGs require --target retail-v2.12.')
    inputs = locate_v212_inputs(source, firmware, decrypted_dir) if v212 else locate_inputs(source, firmware)
    if package_folder:
        from .pkg_import import scan
        package_folder = Path(package_folder).expanduser().absolute()
        scan(package_folder, token)
        inputs['package_folder'] = str(package_folder)
    record = _manifest(root)
    if v212 and record.get('retail_target') != retail_target:
        raise InstallerError(kit_target_message(record.get('retail_target', DEFAULT_RETAIL_TARGET), retail_target))
    host = record.get('host', host_key())
    windows = host == 'windows-x86_64'
    linux = host == 'linux-x86_64'
    name = app_name(host)
    # A troubleshooting override of the x86-64 code generation level; checked before any download.
    x86_level = x86_level_override(environ, host)
    # Keyboard and mouse controls (mouse aim) unless MAG_GAME_CONTROLS=0; also checked before downloads.
    from .native_recipe import game_controls_enabled
    controls = game_controls_enabled(environ)
    # 2.12 SPU lifter options: v1,const-indirect unless MAG_V212_SPU_LIFT selects others (v1: without
    # const-indirect; none: without any).
    from .native_v212 import spu_lift_option
    spu_lift = spu_lift_option(environ.get('MAG_V212_SPU_LIFT'))
    if spu_lift and not v212:
        raise InstallerError('MAG_V212_SPU_LIFT applies only to retail 2.12 builds; unset it')
    # Lab only: the 2.12 render adapter engine (MAG_V212_RENDER_ADAPTER_LAB=1, from a lab kit).
    render_lab = render_adapter_lab_enabled(environ, v212)
    # Lab only: the 2.12 entity pool census (MAG_V212_POOL_CENSUS_LAB=1; docs/v212-pool-census.md).
    census_lab = pool_census_lab_enabled(environ, v212)
    # The per-user build cache (build_cache.py) unless MAG_BUILD_CACHE=0; also checked before downloads.
    from . import build_cache as build_caches
    reuse = build_caches.enabled(os.environ)
    binding = _binding(inputs, record, token)
    # The OS vendor owns the compiler/SDK installation; settle it before downloads.
    from .managed_tools import bootstrap, ensure_apple_sdk, ensure_windows_build_tools
    from .native_build import install as build_native, _verify_identities, check_windows_location
    from .native_package import package
    if windows:
        check_windows_location(output, WINDOWS_BUILD_RESERVE)
    reused = {'tools': 0.0, 'lift': 0.0, 'compile': 0.0}
    reused_unestimated = [0]
    def counted(event):
        if event.get('event') == 'build-cache-hit' and event.get('kind') in reused:
            reused[event['kind']] += event.get('saved_seconds', 0) or 0
        elif event.get('event') == 'compile-cache':
            reused['compile'] += event.get('saved_seconds', 0) or 0
            reused_unestimated[0] += event.get('unestimated_hits', 0) or 0
        events(event)
    cache_store = build_caches.BuildCache.for_cache(cache, token, counted) if reuse else None
    # An update holds the player lock already (update()).
    with (_exclusive_lock(lock, retry, events, reclaim=True) if _update is None else nullcontext()), \
            (cache_store.session() if cache_store else nullcontext()):
        if _update is not None:
            status, recovering = _update['prepare'](binding)
        elif retry:
            if not build.exists() and not build.is_symlink():
                legacy = legacy_journal(output)
                if legacy is None:
                    raise InstallerError('Retry requires a matching failed build; none was found. Existing files are preserved.')
                _adopt_failed_legacy(output, build, legacy, events)
            status = _retry_status(build, output, binding)
            recovering = True
        else:
            recovering = False
            private_directory(build)
            status = {'schema_version': 2, 'layout': 2, 'state': 'building', 'output': str(output), 'build': str(build),
                      'binding': binding, 'attempt': 1, 'managed_complete': False, 'tools_started': False}
        logs = build / 'logs'; logs.mkdir(exist_ok=True)
        journal = build / 'build.json'
        retry_prepared = False
        checking_inputs = False
        try:
            if recovering:
                _prepare_retry(build, status, token, events)
                status.update(state='building', attempt=status['attempt'] + 1, binding=binding)
                retry_prepared = True
            if voice:
                status['voice'] = True   # this attempt builds with voice chat (absent without it)
            else:
                status.pop('voice', None)
            _write_json(journal, status)
            checking_inputs = True
            events({'event': 'stage-start', 'stage': 'prepare-source', 'logs': str(logs)})
            kit_root = build / 'build-kit'
            if 'embedded' not in record['kit'] and record['kit']:
                from .native_build import _verify_hash
                identities = record.get('input_identities')
                if not isinstance(identities, dict) or set(identities) != set(binding['inputs']):
                    raise InstallerError('Remote source kits require bound input_identities in the maintained installer manifest before downloading. Obtain a complete embedded installer.')
                for key, identity in binding['inputs'].items():
                    _verify_hash(identity['path'], identities[key], token)
            kit = _load_kit(root, record['kit'], kit_root, cache, token, events)
            validate_target_kit(kit, kit_root, retail_target)
            if render_lab and kit.get('v212_render_adapter_lab') is not True:
                raise InstallerError('MAG_V212_RENDER_ADAPTER_LAB needs a lab kit (installer/scripts/prepare_player_kit.py '
                                     '--v212-render-adapter-lab); this installer\'s kit has no render adapter sources.')
            source_tree = contained(kit_root, kit['source_tree'])
            # Hash-check prepared inputs before fetching or compiling tools.
            if v212:
                from .native_v212 import verify_inputs
                verify_inputs(source_tree, Path(inputs['installation']), inputs, token)
            else:
                _verify_identities(source_tree, Path(inputs['disc_root']), inputs, token)
            checking_inputs = False
            status['preflight_rejected'] = False
            status['tools_started'] = True
            _write_json(journal, status)
            if windows:
                toolchain = ensure_windows_build_tools(cache=cache, token=token, events=events)
            elif linux:
                from .managed_tools import ensure_linux_build_tools
                toolchain = ensure_linux_build_tools(cache=cache, token=token, events=events)
            else:
                ensure_apple_sdk(token=token, events=events)
            events({'event': 'stage-start', 'stage': 'acquire', 'logs': str(build / 'managed-tools/logs')})
            managed = bootstrap(build / 'managed-tools', cache=cache, token=token, events=counted,
                                **({'build_cache': cache_store} if cache_store else {}))
            status['managed_complete'] = True
            _write_json(journal, status)
            if _update is not None:
                _update['after_tools']()  # the disk-space check again, now the tools are here
            toolchain_fields = ({'msvc': {key: toolchain[key] for key in ('vcvars', 'clang_cl', 'installation', 'version', 'product')},
                                 **{key: managed[key] for key in ('ffmpeg', 'sdl2') if managed.get(key)}}
                                if windows else {'ffmpeg': managed['ffmpeg']})
            config = {'schema_version': 1, 'source_tree': str(source_tree), **inputs,
                      **{key: managed[key] for key in ('python', 'cmake', 'ninja', 'git')}, **toolchain_fields,
                      'jobs': jobs, 'native_graphics': False,
                      # Recorded in the app (no paths), so an update keeps the options it was built with.
                      'build_options': {'voice': bool(voice), 'game_controls': bool(controls),
                                        'x86_level': environ.get('MAG_X86_LEVEL') or None,
                                        # 2.12: an explicit SPU lift selection, kept by in-place updates.
                                        **({'v212_spu_lift': spu_lift} if spu_lift else {}),
                                        # Lab only: marks the app as a render adapter lab build.
                                        **({'v212_render_adapter_lab': True} if render_lab else {})},
                      **({'host': host, 'linux_toolchain': {key: toolchain[key] for key in ('cc', 'cxx')}} if linux else {}),
                      'sdks': {role: {'path': str(contained(kit_root, item['path'])), 'revision': item['revision']}
                               for role, item in kit['sdks'].items()}}
            if managed.get('prefix'):
                config['managed_prefix'] = str(managed['prefix'])
            # The update check, for release installers only (none from preview or source installers).
            if (updates := update_channel(source_tree, environ)) is not None:
                config['updates'] = updates
            if controls:
                # The pinned Rust toolchain, beside the other managed tools.
                from .managed_tools import rust_toolchain
                config['game_controls'] = rust_toolchain(managed['root'], cache=cache, token=token, events=events)
            if render_lab:
                # The same pinned Rust toolchain, for the render frontend and adapter crates.
                from .managed_tools import rust_toolchain
                config['v212_render_adapter_lab'] = dict(config.get('game_controls') or rust_toolchain(
                    managed['root'], cache=cache, token=token, events=events))
            if voice:
                # The pinned static Opus, beside the other managed tools; -DMAG_VOICE=ON for both images
                # (the launcher image's settings windows show the Voice rows; only the engine links Opus).
                from .managed_tools import opus_prefix
                config['opus'] = {'root': opus_prefix(managed, cache=cache, token=token, events=counted,
                                                      **({'build_cache': cache_store} if cache_store else {}),
                                                      toolchain=(toolchain if windows or linux else None), host=host)}
            if spu_lift:
                config['v212_spu_lift'] = spu_lift
            # The 2.12 engine names the commit it was built from in its evidence (src/v212_level_check.h).
            revision = source_revision(source_tree, kit) if v212 else None
            if x86_level or voice or census_lab or revision:
                config['cmake_args'] = [*x86_level, *(['-DMAG_VOICE=ON'] if voice else []),
                                        *(['-DMAG_V212_POOL_CENSUS=ON'] if census_lab else []),
                                        *([f'-DMAG_SOURCE_REVISION={revision}'] if revision else [])]
            if cache_store:
                # Reused generation and compiled objects; they stay in the per-user cache only.
                from .compile_cache import SUPPORTED_HOSTS, ccache_tool
                config['build_cache'] = {'root': str(cache_store.root), 'base_dir': str(build)}
                if host in SUPPORTED_HOSTS:
                    config['build_cache']['ccache'] = ccache_tool(managed['root'], host, cache=cache, token=token, events=events)
            config_path = build / 'build-settings.json'
            _write_json(config_path, config)
            native_output = build / 'build-work'
            def progress(event):
                if event.get('event') == 'experimental-local-build-complete':
                    return
                counted(event)
            events({'event': 'stage-start', 'stage': 'build', 'logs': str(native_output / 'logs')})
            events({'event': 'build-jobs', 'jobs': jobs, 'source': jobs_source,
                    'message': build_jobs.describe(jobs, jobs_source)})
            if voice_option.describe(voice, voice_source):
                events({'event': 'build-voice', 'voice': voice, 'source': voice_source,
                        'message': voice_option.describe(voice, voice_source)})
            build_native(config_path, native_output, token=token, events=progress, **({'retry_lock': True} if recovering else {}))
            events({'event': 'stage-start', 'stage': 'package', 'logs': str(native_output / 'logs')})
            # The MAG folder is assembled in the build folder and moved into place when complete.
            stage = build / 'package'
            private_directory(stage)
            package(config, native_output / 'workspace', stage / name, token=token, events=progress)
            token.check()
            if cache_store:
                saved = sum(reused.values())
                unestimated = reused_unestimated[0]
                summary = {'event': 'build-cache-summary', **{k + '_saved_seconds': round(v, 1) for k, v in reused.items()},
                           'message': ('Build cache: this build reused earlier work, saving about '
                                       f'{build_caches.duration_text(saved)} (tools {build_caches.duration_text(reused["tools"])}, '
                                       f'generated sources {build_caches.duration_text(reused["lift"])}, compiler time '
                                       f'{build_caches.duration_text(reused["compile"])}'
                                       + (', plus compilations reused without a recorded time' if unestimated else '') + ').'
                                       if saved >= 1 or unestimated else
                                       'Build cache: nothing was reused this time; this build\'s work is kept for later builds on this computer.')}
                events(summary)
                status['build_cache'] = {k: round(v, 1) for k, v in reused.items()}
            status['logs'] = str(native_output / 'logs')
            from .update import workspace_bytes
            peak = workspace_bytes(build)  # the build folder at its fullest: the workspace and the packaged app
            app = output / name
            if _update is not None:
                _update['swap'](status)
                start = app / 'MAG.exe' if windows else (app / 'MAG' if linux else app)
                swap = status['swap']
                done = (f'MAG was updated{" to " + swap["to_version"] if swap.get("to_version") else ""} in place, in {output}. '
                        f'Start it as before ({start}). Your saves, settings and logs were kept. The previous version is kept in '
                        f'{build / "previous"}; the rest of the build files were removed.')
                if swap['kind'] == 'legacy':
                    done = _legacy_done(output, swap)
            else:
                _publish(output, build, status, name)
                done = (f'MAG was built. Start {app / "MAG.exe"}.' if windows
                        else (f'MAG was built. Start {app / "MAG"}.' if linux else f'MAG.app was built in {output}.'))
                done += (f' That MAG folder is self-contained: move or copy it as a whole. '
                         f'The build files are in {build}; you may delete that folder once MAG works.')
            _remember(cache, source, output, host, inputs, binding, app, stages, started, peak, token, events)
            for warning in package_warnings.values():
                reported(warning)  # again beside the result: the build's start is long gone by now
            events({'event': 'player-build-complete', 'output': str(output), 'app': str(app), 'build': str(build),
                    'logs': status['logs'], 'message': done,
                    **({'updated': True, 'from_version': status['swap'].get('from_version'),
                        'to_version': status['swap'].get('to_version')} if _update is not None else {})})
            return output
        except BaseException as exc:
            if (status.get('swap') or {}).get('phase') in ('keeping', 'cleaning', 'done'):
                raise  # the new app is in place and verified; the next run finishes (update.run_swap)
            status['state'] = 'incomplete'
            if checking_inputs:
                status['preflight_rejected'] = True
            if recovering and not retry_prepared:
                status.setdefault('error', str(exc))
                status['retry_error'] = str(exc)
            else:
                status['error'] = str(exc)
            try:
                _write_json(journal, status)
            except OSError:
                pass  # Preserve the original build/cancellation error.
            raise


def _remember(cache, source, output, host, inputs, binding, app, stages, started, peak, token, events):
    """installs.json and the private firmware copy, after a successful build or update. A failure
    here never fails the build: it is reported, and the next update asks for what it lacks."""
    from . import installs
    from .update import app_version
    now = time.monotonic()
    durations = {}
    for index, (stage, began) in enumerate(stages):
        ended = stages[index + 1][1] if index + 1 < len(stages) else now
        durations[stage] = round(durations.get(stage, 0) + ended - began, 1)
    try:
        kept = installs.keep_firmware(cache, inputs['firmware'], binding['inputs']['firmware']['sha256'], token)
        installs.record(cache, output, host=host, game_folder=str(source), firmware=str(inputs['firmware']),
                        firmware_copy=kept, version=app_version(app, host), build_seconds=round(now - started, 1),
                        stage_seconds=durations, peak_build_bytes=peak,
                        **({'retail_target': inputs['retail_target'], 'decrypted_dir': str(Path(inputs['eboot_elf']).parents[1]),
                            'package_folder': inputs.get('package_folder')}
                           if inputs.get('retail_target') == 'retail-v2.12' else {}))
    except (OSError, InstallerError, KeyError, TypeError) as exc:
        events({'event': 'install-record-failed',
                'message': f'Could not remember this build\'s inputs for later updates ({exc}). The next update asks for them.'})


def installer_provenance():
    """This frozen installer's PROVENANCE.json, or None (running from source)."""
    if not getattr(sys, 'frozen', False):
        return None
    executable = Path(sys.executable).resolve()
    for path in [executable.parent / 'PROVENANCE.json', *[parent / 'PROVENANCE.json' for parent in executable.parents[3:4]]]:
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            return data
    return None


def source_revision(source_tree, kit=None):
    """The mag-recomp commit a build comes from: its source kit's record, else this installer's own, or
    the checkout an installer run from source builds. None when none of them says."""
    import re
    revision = (kit or {}).get('source_revision') or (installer_provenance() or {}).get('source_revision')
    if revision is None and (Path(source_tree) / '.git').exists() and (git := shutil.which('git')):
        try:
            revision = subprocess.run([git, '-C', str(source_tree), 'rev-parse', 'HEAD'], stdin=subprocess.DEVNULL,
                                      capture_output=True, text=True, timeout=30).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return None
    return revision if isinstance(revision, str) and re.fullmatch('[0-9a-f]{40}', revision) else None


UPDATE_REPOSITORY = 'tekulvw/mag-recomp'
UPDATE_API = 'https://api.github.com'


def _update_keys(records):
    """The base64 public keys of a key list (profiles/update-signing.json's `keys`), checked."""
    import base64
    import binascii
    import re
    if not isinstance(records, list) or len(records) > 8:
        raise InstallerError('The update signing key list is invalid')
    keys = []
    for record in records:
        key = record.get('public_key') if isinstance(record, dict) else record
        try:
            raw = base64.b64decode(key, validate=True) if isinstance(key, str) and re.fullmatch(r'[A-Za-z0-9+/=]{56}', key) else b''
        except (binascii.Error, ValueError):
            raw = b''
        if len(raw) != 42 or raw[:2] != b'Ed':
            raise InstallerError('An update signing key is not a minisign public key')
        keys.append(key)
    return keys


def render_adapter_lab_enabled(environ, v212, provenance=None):
    """Whether this build makes the lab render adapter engine (docs/render-frontend/retail-v2.12.md, "Lab build").

    Off unless MAG_V212_RENDER_ADAPTER_LAB=1 is set in the installer's environment. It applies to retail 2.12
    only, needs a lab kit (checked once the kit is open) and is refused by a release installer. The app records
    it (build_options.v212_render_adapter_lab); an update does not keep it unless the variable is set again.
    """
    value = environ.get('MAG_V212_RENDER_ADAPTER_LAB', '')
    if value not in ('', '0', '1'):
        raise InstallerError(f'MAG_V212_RENDER_ADAPTER_LAB must be 0 or 1, not {value!r}')
    if value != '1':
        return False
    if not v212:
        raise InstallerError('MAG_V212_RENDER_ADAPTER_LAB applies only to retail 2.12 builds; unset it')
    provenance = installer_provenance() if provenance is None else provenance
    if isinstance(provenance, dict) and provenance.get('kind') == 'release':
        raise InstallerError('A release installer refuses MAG_V212_RENDER_ADAPTER_LAB; lab builds use a lab kit '
                             'from a preview or source installer')
    return True


def pool_census_lab_enabled(environ, v212, provenance=None):
    """Whether this build compiles the lab-only 2.12 entity pool census (docs/v212-pool-census.md).

    Off unless MAG_V212_POOL_CENSUS_LAB=1 is set in the installer's environment. It applies to retail 2.12
    only and is refused by a release installer. The engine still records nothing until it is started with
    MAG_V212_POOL_CENSUS=<directory>; an update does not keep the option unless the variable is set again.
    """
    value = environ.get('MAG_V212_POOL_CENSUS_LAB', '')
    if value not in ('', '0', '1'):
        raise InstallerError(f'MAG_V212_POOL_CENSUS_LAB must be 0 or 1, not {value!r}')
    if value != '1':
        return False
    if not v212:
        raise InstallerError('MAG_V212_POOL_CENSUS_LAB applies only to retail 2.12 builds; unset it')
    provenance = installer_provenance() if provenance is None else provenance
    if isinstance(provenance, dict) and provenance.get('kind') == 'release':
        raise InstallerError('A release installer refuses MAG_V212_POOL_CENSUS_LAB; lab builds use a preview '
                             'or source installer')
    return True


def update_channel(source_tree, environ=None, provenance=None):
    """The update check this build's app gets (docs/superpowers/specs/2026-11-28-launcher-updates-design.md,
    "Inert outside release builds"), or None for none.

    Only a release installer from tekulvw/mag-recomp gives one, with the keys of the kit's
    profiles/update-signing.json (none listed: none). Preview and from-source installers give none,
    except a lab's test channel: MAG_UPDATE_TEST_CHANNEL=<file> naming an API base on this computer
    and its test keys, which a release installer refuses.
    """
    environ = os.environ if environ is None else environ
    provenance = installer_provenance() if provenance is None else provenance
    release = (isinstance(provenance, dict) and provenance.get('kind') == 'release'
               and provenance.get('source_repository') == UPDATE_REPOSITORY)
    test = environ.get('MAG_UPDATE_TEST_CHANNEL')
    if test:
        if release:
            raise InstallerError('A release installer refuses MAG_UPDATE_TEST_CHANNEL; use a preview installer for update tests')
        import re
        try:
            channel = json.loads(Path(test).read_text(encoding='utf-8'))
        except (OSError, ValueError) as exc:
            raise InstallerError(f'Cannot read the update test channel {test}: {exc}') from exc
        api = channel.get('api') if isinstance(channel, dict) else None
        if not isinstance(api, str) or not re.fullmatch(r'https?://(127\.0\.0\.1|localhost)(:[0-9]{1,5})?', api):
            raise InstallerError('The update test channel needs an "api" on 127.0.0.1 or localhost, such as http://127.0.0.1:8080')
        keys = _update_keys(channel.get('keys'))
        if not keys:
            raise InstallerError('The update test channel lists no test keys')
        return {'repository': UPDATE_REPOSITORY, 'api': api, 'channel': 'test', 'keys': keys}
    if not release:
        return None
    path = Path(source_tree) / 'profiles/update-signing.json'
    try:
        profile = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise InstallerError(f'Cannot read {path}: {exc}') from exc
    if not isinstance(profile, dict) or profile.get('repository', UPDATE_REPOSITORY) != UPDATE_REPOSITORY:
        raise InstallerError('profiles/update-signing.json names another repository')
    keys = _update_keys(profile.get('keys', []))
    return {'repository': UPDATE_REPOSITORY, 'api': UPDATE_API, 'keys': keys} if keys else None


def installer_version(root):
    """This installer's release version ("0.16.0"), or None when it does not know it."""
    candidates = []
    if getattr(sys, 'frozen', False):
        executable = Path(sys.executable).resolve()
        # PROVENANCE.json sits beside mag-installer(.exe), or beside MAG Installer.app on macOS.
        candidates += [executable.parent / 'PROVENANCE.json', *[parent / 'PROVENANCE.json' for parent in executable.parents[3:4]]]
    candidates.append(Path(root).parent / '.release-please-manifest.json')
    for path in candidates:
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        version = data.get('version', data.get('.')) if isinstance(data, dict) else None
        if isinstance(version, str) and version:
            return version.removeprefix('v')
    return None


def update_plan(root, output, cache=None):
    """What updating an existing MAG folder in place would do, for the wizard; None when output is
    not one (it does not exist, or it is not a complete self-contained MAG folder)."""
    from . import installs
    from . import update as updating
    try:
        host = _manifest(root)['host']
    except InstallerError:
        return None
    output = Path(output).expanduser().absolute()
    folder = output  # after an interrupted replacement the earlier MAG may still be in MAG-old
    if not output.exists() and _interrupted_legacy_swap(output, build_folder(output)) is not None:
        folder = old_folder(output)
    if (legacy_journal(folder) or {}).get('state') == 'complete':
        return _legacy_plan(root, output, folder, host, cache)
    if not updating.is_mag_folder(output, host):
        return None
    app = output / app_name(host)
    remembered = installs.entry(cache, output) if cache is not None else None
    from .update_handoff import target_update_options
    try:
        installed = target_update_options(updating.read_runtime(app, host) or {}).get('retail_target', DEFAULT_RETAIL_TARGET)
    except InstallerError:
        installed = None  # the update itself reports an unreadable app
    return {'output': output, 'app': app, 'host': host, 'retail_target': installed,
            'from_version': updating.app_version(app, host) or (remembered or {}).get('version'),
            'to_version': installer_version(root), 'remembered': remembered or {},
            'options': updating.app_options(app, host)}


def _legacy_plan(root, output, folder, host, cache):
    """update_plan for a finished MAG folder of the earlier layout: its app records no version."""
    from . import installs
    from .native_package import product_version
    try:
        settings = json.loads((folder / 'build-settings.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        settings = None
    version = product_version(folder / 'build-work/workspace')
    return {'output': output, 'app': output / app_name(host), 'host': host, 'retail_target': DEFAULT_RETAIL_TARGET,
            'from_version': None if version == 'unknown' else version, 'to_version': installer_version(root),
            'remembered': (installs.entry(cache, output) if cache is not None else None) or {}, 'options': None,
            'folder': folder, 'legacy': str(old_folder(output)), 'settings': settings if isinstance(settings, dict) else {}}


@contextmanager
def _session_guard(output, host, events):
    """Refuse while MAG runs from output, and hold its session lock (when MAG made one) so MAG does
    not start from it until the update ends. The lock file is never created here."""
    from . import update as updating
    reason = updating.running_reason(output, host, events)
    if reason:
        raise InstallerError(reason)
    path = Path(output) / updating.SESSION_LOCK
    flags = os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    try:
        handle = os.open(path, flags)
    except FileNotFoundError:
        handle = None
    if handle is None:
        yield
        return
    try:
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise InstallerError(reason or f'MAG is running from {output}. Close MAG, then update again. Nothing was changed.') from exc
        yield
    finally:
        os.close(handle)  # closing releases the lock


def _resolve_update_inputs(root, output, cache, source, firmware, host, token, events, earlier=None):
    """The game folder and firmware file for an update: the player's choice, else what was
    remembered, else the MAG folder's own game files and the private firmware copy, else RPCS3's.
    Each candidate must pass the reviewed-identity checks; nothing is guessed.
    earlier: the build-settings.json of a MAG folder of the earlier layout."""
    from . import input_guide, installs
    reviewed = input_guide.load_reviewed(root)
    remembered = installs.entry(cache, output) or {}
    def accepted(findings):
        return bool(findings) and all(finding.level == input_guide.DONE for finding in findings)
    def game_ok(path):
        try:
            check = input_guide.check_game(path, reviewed, ['rpcs3'], host, token)
        except (OSError, InstallerError, ValueError):
            return False
        return check.disc is not None and accepted(check.findings)
    def firmware_ok(path):
        try:
            return accepted(input_guide.check_firmware(path, reviewed, ['rpcs3'], host, token))
        except (OSError, InstallerError, ValueError):
            return False
    detection = []
    def detected():
        if not detection:
            from . import rpcs3_detect
            try:
                found = input_guide.survey(rpcs3_detect.detect(), reviewed, None, None, token)
                detection.append((found[3], found[4]))
            except Exception:  # detection is a convenience; a missing input is reported below
                detection.append((None, None))
        return detection[0]
    if source is None:
        candidates = [(remembered.get('game_folder'), 'the game folder used last time'),
                      (output / 'game', 'the game files in the MAG folder'),
                      *([(output / LEGACY_GAME, 'the game files in the MAG folder')] if earlier is not None else []),
                      (lambda: detected()[0], 'RPCS3')]
        for candidate, where in candidates:
            path = candidate() if callable(candidate) else candidate
            if path and game_ok(Path(path)):
                source = Path(path)
                events({'event': 'update-input', 'input': 'game', 'path': str(source),
                        'message': f'Game files: {where} ({source})'})
                break
        else:
            raise InstallerError('Choose your MAG game folder to continue the update: the one used last time has moved '
                                 'or changed, and the MAG folder\'s own game files are missing or changed. Nothing was changed.')
    if firmware is None:
        copy = installs.firmware_copy(cache, reviewed, token)
        default = input_guide.default_firmware(source)
        candidates = [(copy, 'the copy the installer keeps'), (remembered.get('firmware'), 'the file used last time'),
                      ((earlier or {}).get('firmware'), 'the file used last time'),
                      (default if default and default.is_file() else None, 'beside the game folder'),
                      (lambda: detected()[1], 'RPCS3')]
        for candidate, where in candidates:
            path = candidate() if callable(candidate) else candidate
            if path and firmware_ok(Path(path)):
                firmware = Path(path)
                events({'event': 'update-input', 'input': 'firmware', 'path': str(firmware),
                        'message': f'Firmware module: {where} ({firmware})'})
                break
        else:
            raise InstallerError('Choose your firmware file (libsre.prx) again to continue the update. Nothing was changed.\n'
                                 + FIRMWARE_SOURCE_STEPS)
    return Path(source), Path(firmware)


def _archive_build(build, status, token):
    """Set an earlier build's work aside before a new one: keep its journal and logs under
    logs/attempts/<n>, remove its workspace. Returns the next attempt number."""
    from . import update as updating
    attempt = status.get('attempt') if type(status.get('attempt')) is int and status['attempt'] >= 1 else 1
    folder = build / 'logs' / 'attempts' / str(attempt)
    folder.mkdir(parents=True, exist_ok=True)
    if not (folder / 'build.json').exists():
        _write_json(folder / 'build.json', status)
    from .platforms import move_directory
    for stage in ('build-work', 'managed-tools'):
        logs = build / stage / 'logs'
        if logs.is_dir() and not logs.is_symlink() and not (folder / stage).exists():
            try:
                move_directory(logs, folder / stage)
            except OSError as exc:
                raise _in_use(f'move {logs} to {folder / stage}', logs, exc, build) from exc
    for name in ('build-settings.json',):
        if (build / name).is_file() and not (folder / name).exists():
            shutil.copy2(build / name, folder / name)
    for name in updating.WORKSPACE_STAGES:
        token.check()
        if (build / name).exists():
            try:
                updating._remove(build / name)
            except OSError as exc:
                raise _in_use(f'remove the earlier build\'s {name} folder', build / name, exc, build) from exc
    for name in updating.WORKSPACE_FILES:
        if (build / name).exists():
            (build / name).unlink()
    return attempt + 1


def _prepare_update_folder(build, output, binding, token, events):
    """The build folder an update builds in, and its journal: new, a retry of this update's own
    failed attempt, or a fresh attempt after an earlier finished (or other) build. Returns
    (status, retrying)."""
    fresh = {'schema_version': 2, 'layout': 2, 'state': 'building', 'output': str(output), 'build': str(build),
             'binding': binding, 'attempt': 1, 'managed_complete': False, 'tools_started': False}
    if build.is_symlink():
        raise InstallerError(f'{build} is a symlink. Move it aside, then update again. Nothing was changed.')
    if not build.exists():
        private_directory(build)
        return fresh, False
    if build.is_dir() and not any(build.iterdir()):
        return fresh, False  # made by an update that stopped before writing its journal
    if not build.is_dir():
        raise InstallerError(f'{build} is not a folder. Move it aside, then update again. Nothing was changed.')
    unknown = sorted(p.name for p in build.iterdir() if p.name not in BUILD_ENTRIES or p.is_symlink())
    if unknown:
        raise InstallerError(f'{build} holds files this installer does not know ({", ".join(unknown)}). Move them aside, '
                             'then update again. Nothing was changed.')
    status = _read_journal(build / 'build.json')
    if status is None:
        raise InstallerError(f'{build} has no MAG build journal this installer knows. Move it aside, then update again. '
                             'Nothing was changed.')
    if status.get('output') != str(output):
        raise InstallerError(f'{build} belongs to another MAG folder ({status.get("output")}). Move it aside, then update '
                             'again. Nothing was changed.')
    if status.get('state') in ('incomplete', 'building') and status.get('binding') == binding:
        events({'event': 'update-retry', 'message': 'Continuing the earlier update attempt, reusing its work'})
        return _retry_status(build, output, binding), True
    if status.get('state') not in ('complete', 'incomplete', 'building'):
        raise InstallerError(f'{build} holds a build in an unknown state. Move it aside, then update again. Nothing was changed.')
    fresh['attempt'] = _archive_build(build, status, token)
    return fresh, False


def update(root, output, cache, source=None, firmware=None, token=None, events=None, jobs=None, voice=None,
           restore_previous=False, retail_target=None, decrypted_dir=None, package_folder=None,
           expected_previous_version=None, expected_previous_receipt_sha256=None):
    """The normal manual and bound update path, with best-effort metadata-only diagnostics."""
    from .update_reporting import FailureRecorder
    recorder = FailureRecorder(output)
    reported = events or (lambda event: None)
    def observe(event):
        recorder.event(event)
        reported(event)
    try:
        return _update(root, output, cache, source=source, firmware=firmware, token=token, events=observe,
                       jobs=jobs, voice=voice, restore_previous=restore_previous, retail_target=retail_target,
                       decrypted_dir=decrypted_dir, package_folder=package_folder,
                       expected_previous_version=expected_previous_version,
                       expected_previous_receipt_sha256=expected_previous_receipt_sha256)
    except BaseException as error:
        recorder.failed(error)
        raise


def _update(root, output, cache, source=None, firmware=None, token=None, events=None, jobs=None, voice=None,
            restore_previous=False, retail_target=None, decrypted_dir=None, package_folder=None,
            expected_previous_version=None, expected_previous_receipt_sha256=None):
    """Update the MAG folder output in place, or (restore_previous) put back the previous app kept
    by the last update. Only the app folder is replaced; game/, home/ and logs/ stay as they are.

    source and firmware: the player's choice, or None for the remembered inputs and their fallbacks
    (_resolve_update_inputs). The build options are the ones the app was built with, unless the
    player chooses otherwise (voice) or sets MAG_GAME_CONTROLS or MAG_X86_LEVEL."""
    from . import installs
    from . import update as updating
    consented = expected_previous_version is not None or expected_previous_receipt_sha256 is not None
    if consented and (not restore_previous or expected_previous_version is None or expected_previous_receipt_sha256 is None):
        raise InstallerError('A complete previous-version consent is required only for a previous-version restore.')
    token = token or Cancellation()
    events = events or (lambda event: None)
    root, output, cache = (Path(p).expanduser().absolute() for p in (root, output, cache))
    record = _manifest(root)
    host = record['host']
    if host_key() != host:
        raise InstallerError(f'This build of the MAG installer supports {PLAYER_HOSTS[host]}. Download the installer for this computer.')
    if not restore_previous:
        state = readiness(root)
        if not state['ready']:
            raise InstallerError(state['reason'])
    if not output.parent.is_dir() or output.parent.is_symlink():
        raise InstallerError('Choose an installation location inside an existing ordinary folder')
    if _recover_legacy_swap(root, output, build_folder(output), token, events):
        return output
    if output.is_symlink() or not output.is_dir():
        raise InstallerError(f'There is no MAG folder to update at {output}. Choose the folder that holds MAG, or build a new one.')
    build = build_folder(output)
    journal = build / 'build.json'
    def write(status):
        _write_json(journal, status)
    lock = output.with_name('.' + output.name + '.player-lock')
    with _exclusive_lock(lock, True, events, reclaim=True):
        # An interrupted swap is finished before anything else, whichever installer started it.
        status = _read_journal(journal) if build.is_dir() and not build.is_symlink() else None
        swap = (status or {}).get('swap')
        if isinstance(swap, dict) and swap.get('phase') in updating.OPEN_PHASES:
            if expected_previous_version is not None or expected_previous_receipt_sha256 is not None:
                raise InstallerError('An interrupted update must be recovered before confirming a previous version.')
            # Recovery can rename the app and game files too. Take the same session guard
            # as a fresh update, before even reversing an interrupted swap.
            with _session_guard(output, host, events):
                updating.recover(output, build, status, host, write, token, events)
            message = (f'Finished the interrupted update: MAG{" " + swap["to_version"] if swap.get("to_version") else ""} '
                       f'is in {output}.' if swap.get('kind') == 'update' else f'Finished putting back the previous MAG in {output}.')
            events({'event': 'player-build-complete', 'output': str(output), 'app': str(output / app_name(host)),
                    'build': str(build), 'logs': str(build / 'logs'), 'updated': True, 'message': message})
            return output
        legacy = legacy_journal(output)
        if legacy is None or legacy.get('state') != 'complete' or restore_previous:
            legacy = None
        elif legacy.get('migration') == 'moving':
            if build.exists() or build.is_symlink():
                raise InstallerError(f'{output} was built by an earlier installer, and {build} already exists, so its build '
                                     'files cannot move there. Move that folder aside, then update again. Nothing was changed.')
            _resume_migration(output, build, legacy, app_name(host), events)
            legacy = None
        if legacy is None:
            updating.validate_mag_folder(output, host)
        else:
            _check_legacy(output, legacy, host, token)
        if restore_previous:
            return _restore_previous(output, build, host, cache, write, token, events,
                                     expected_previous_version, expected_previous_receipt_sha256)
        from .update_handoff import target_update_options
        installed_options = {} if legacy else target_update_options(updating.read_runtime(output / app_name(host), host))
        installed_target = installed_options.get('retail_target', DEFAULT_RETAIL_TARGET)
        kit_target = bundled_retail_target(root)
        # A retail 1.0 MAG meeting a 2.12 kit (the Windows release) moves to 2.12: the guided
        # migration below asks for the prepared 2.12 files, and like any update it keeps home/,
        # logs/ and the previous app (Go back).
        migrating = retail_target is None and installed_target == DEFAULT_RETAIL_TARGET and kit_target == V212_TARGET
        if retail_target is None:
            retail_target = kit_target if migrating else installed_target
        if installed_target == V212_TARGET and retail_target != V212_TARGET:
            raise InstallerError('This MAG uses retail-v2.12. Select --target retail-v2.12 to update it; '
                                 'an explicit v1.0 target cannot replace it. Nothing was changed.')
        if kit_target != retail_target:
            raise InstallerError(kit_target_message(kit_target, retail_target))
        plan = update_plan(root, output, cache)
        options = plan['options'] or {}
        environ = dict(os.environ)
        if not environ.get('MAG_GAME_CONTROLS') and options.get('game_controls') is False:
            environ['MAG_GAME_CONTROLS'] = '0'
        if not environ.get('MAG_X86_LEVEL') and options.get('x86_level'):
            environ['MAG_X86_LEVEL'] = options['x86_level']
        # An explicit 2.12 SPU lift selection (none, say) is kept; an app without one takes the default.
        if retail_target == V212_TARGET and not environ.get('MAG_V212_SPU_LIFT') and options.get('v212_spu_lift'):
            environ['MAG_V212_SPU_LIFT'] = options['v212_spu_lift']
        kept_voice = options.get('voice') if isinstance(options.get('voice'), bool) else None
        if kept_voice is None and not legacy and status is not None and isinstance(status.get('binding'), dict):
            kept_voice = status.get('voice') is True  # an app made before build_options: its build's journal
        with _session_guard(output, host, events):
            if retail_target == 'retail-v2.12':
                remembered = plan.get('remembered') or {}
                if package_folder is None:
                    package_folder = remembered.get('package_folder')
                    if package_folder is None and (output / 'game/additional-packages.json').exists():
                        raise InstallerError('Select the original local PKG folder with --packages, or explicitly use --no-packages. The current MAG was not changed.')
                if source is None:
                    if remembered.get('retail_target') == retail_target:
                        source = Path(remembered['game_folder'])
                    elif (output / 'game/installation-receipt.json').is_file():
                        source = output / 'game'
                    elif installed_target == DEFAULT_RETAIL_TARGET:
                        raise InstallerError(V212_MIGRATION_NEEDS_INPUTS)
                    else:
                        raise InstallerError('Prepare the 2.12 update first, then choose its installation folder with --source. The current MAG was not changed.')
                if firmware is None:
                    from .input_guide import load_reviewed
                    # firmware_copy records whether the installer kept a copy, never its path.
                    candidate = installs.firmware_copy(cache, load_reviewed(root), token) or remembered.get('firmware')
                    if candidate: firmware = Path(candidate)
                if decrypted_dir is None and remembered.get('retail_target') == retail_target:
                    decrypted_dir = remembered.get('decrypted_dir')
                locate_v212_inputs(source, firmware, decrypted_dir)
            else:
                source, firmware = _resolve_update_inputs(root, output, cache, None if source is None else Path(source),
                                                          None if firmware is None else Path(firmware), host, token, events,
                                                          plan.get('settings'))
            app = output / app_name(host)
            app_bytes = updating.tree_bytes(app)
            if legacy:  # and the copy of the saves
                app_bytes += sum(path.lstat().st_size for path in _home_files(output / 'home'))
            peak = (plan['remembered'] or {}).get('peak_build_bytes')
            peak = peak if type(peak) is int and peak > 0 else None
            def prepare(binding):
                # Before anything is written: a shortfall changes nothing, not even the build folder.
                updating.check_space(output, peak, app_bytes, updating.workspace_bytes(build))
                updating.check_rename(output)
                status, retrying = _prepare_update_folder(build, output, binding, token, events)
                status['update'] = {'from_version': plan['from_version'], 'to_version': plan['to_version'],
                                    'requested': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}
                return status, retrying
            def swap(status):
                # MAG built before the session lock is found by its processes; check again just before.
                reason = updating.running_reason(output, host, events, check_lock=False)
                if reason:
                    raise InstallerError(reason)
                if legacy:
                    return _replace_legacy(output, build, status, host, write, token, events)
                events({'event': 'stage-start', 'stage': 'update-swap'})
                updating.start_swap(output, build, status, host, 'update')
                return updating.run_swap(output, build, status, host, write, token, events)
            events({'event': 'update-start', 'output': str(output), 'from_version': plan['from_version'],
                    'to_version': plan['to_version'],
                    'message': f'Updating MAG in {output} ({plan["from_version"] or "an earlier MAG"} → '
                               f'{plan["to_version"] or "this version"}). It stays as it is until the update finishes.'
                               + (' ' + legacy_notice(plan) if legacy else '')})
            return install(root, source, output, cache, token=token, events=events, jobs=jobs, voice=voice, firmware=firmware,
                           _update={'environ': environ, 'voice': kept_voice, 'prepare': prepare, 'swap': swap,
                                    'after_tools': lambda: updating.check_space(output, peak, app_bytes,
                                                                                updating.workspace_bytes(build))},
                           **({'retail_target': retail_target, 'decrypted_dir': decrypted_dir,
                               'package_folder': package_folder} if retail_target != 'retail-v1.0' else {}))


def _restore_previous(output, build, host, cache, write, token, events,
                      expected_previous_version=None, expected_previous_receipt_sha256=None):
    """Put back the app the last update kept in MAG-build/previous; the newer one is kept there instead."""
    from . import installs
    from . import update as updating
    kept, record = updating.kept_previous(build, host)
    status = _read_journal(build / 'build.json') if build.is_dir() and not build.is_symlink() else None
    if kept is None or status is None:
        raise InstallerError(f'No previous version of MAG is kept in {build / updating.PREVIOUS}. Nothing was changed.')
    with _session_guard(output, host, events):
        updating.verify_app(kept, host, kept.parent if (kept.parent / updating.GAME).is_dir() else output, token)
        if expected_previous_version is not None or expected_previous_receipt_sha256 is not None:
            from .update_handoff import verify_previous_snapshot
            verify_previous_snapshot(output, host, expected_previous_version, expected_previous_receipt_sha256, token)
        events({'event': 'stage-start', 'stage': 'update-swap'})
        record = updating.start_swap(output, build, status, host, 'restore')
        app = updating.run_swap(output, build, status, host, write, token, events)
    version = updating.app_version(app, host)
    try:
        entry = installs.entry(cache, output)
        if entry is not None:
            installs.record(cache, output, **{**{k: v for k, v in entry.items() if k not in ('output', 'recorded')},
                                              'version': version})
    except (OSError, InstallerError) as exc:
        events({'event': 'install-record-failed', 'message': f'Could not update the record of this MAG folder ({exc}).'})
    message = (f'MAG{" " + version if version else ""} is back in {output}, as before the last update. The newer version '
               f'{record.get("from_version") or ""} is kept in {build / updating.PREVIOUS}; going back again puts it back. '
               'Settings the newer version wrote stay as they are; this version may ignore or reset options it does not know.')
    events({'event': 'player-build-complete', 'output': str(output), 'app': str(app), 'build': str(build),
            'logs': str(build / 'logs'), 'updated': True, 'restored': True, 'message': message.replace('  ', ' ')})
    return output
