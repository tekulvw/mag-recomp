"""Verified local 2.12 data preparation; no game, emulator or decryption runs."""
from contextlib import contextmanager
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time

from .model import InstallerError
from .pipeline import _exclusive_lock
from .platforms import private_temporary_directory
from .safety import Cancellation, contained, file_digest

TARGET = 'retail-v2.12'
DECRYPT = ('EBOOT.BIN', 'bin/mage_g.self', 'bin/libpace_g.sprx')


@contextmanager
def source_context(root, cache, token, events):
    root = Path(root)
    source = root.parent
    if (source / 'tools/prepare_v212_install.py').is_file():
        yield source, source / 'local/ps3recomp-runtime/tools/pkg_extract.py'
        return
    from .player_build import _manifest, _load_kit
    record = _manifest(root)
    cache = Path(cache); cache.mkdir(parents=True, exist_ok=True)
    with private_temporary_directory(prefix='v212-source-', dir=cache) as scratch:
        kit_root = Path(scratch) / 'kit'
        kit = _load_kit(root, record['kit'], kit_root, cache, token, events)
        yield kit_root / kit['source_tree'], kit_root / kit['sdks']['runtime']['path'] / 'tools/pkg_extract.py'


def extraction_python(cache, token, events, workspace=None):
    if not getattr(sys, 'frozen', False) and importlib.util.find_spec('Crypto') is not None:
        return Path(sys.executable)
    from . import managed_tools
    from .model import host_key
    locks = {'macos-arm64': managed_tools.LOCK, 'windows-x86_64': managed_tools.WINDOWS_LOCK,
             'linux-x86_64': managed_tools.LINUX_LOCK}
    selected = locks.get(host_key())
    if selected is None:
        raise InstallerError('2.12 preparation needs a supported installer platform.')
    root = Path(cache) / 'update-tools/artifacts'
    python = managed_tools.materialize(selected['python'], root, cache, token, events)
    wheel = managed_tools.materialize(selected['wheel-pycryptodome'], root, cache, token, events)
    if workspace is None:
        raise InstallerError('Frozen extraction requires an owned temporary Python environment.')
    # Wheel installation and imports may write files. Keep the verified shared
    # cache immutable, including when cancellation interrupts provisioning.
    private_python = Path(workspace) / 'python'
    def copy(source, destination):
        token.check()
        result = shutil.copy2(source, destination)
        token.check()
        return result
    shutil.copytree(python, private_python, copy_function=copy)
    managed_tools._install_wheels(private_python, [wheel], token,
                                  selected['python'].get('site_packages', 'python/lib/python3.12/site-packages'))
    return private_python / selected['python']['executable']


INPUT_PROFILE = 'profiles/retail-v2.12-inputs.json'


def load_preparer(source, token, events, cache=None, identities=INPUT_PROFILE):
    """The kit's assembly tool and one edition's identity profile (identities: its kit path)."""
    path = Path(source) / 'tools/prepare_v212_install.py'
    spec = importlib.util.spec_from_file_location('_mag_installer_v212_assembly', path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    profile = json.loads(contained(Path(source), identities).read_text())
    module.validate_profile(profile)
    original_copy = module.copy_file
    def copy(source, destination):
        token.check(); original_copy(source, destination); token.check()
        events({'event': 'update-file-staged', 'name': destination.name})
    module.copy_file = copy
    module.digest = lambda path: file_digest(path, token)[1]
    # The assembler's standalone subprocess is bounded; the installer also
    # needs cancellation and owned process-tree cleanup during extraction.
    def extract(pkg, destination, extractor, selected):
        from .pipeline import run_command
        module.check_identity(pkg, selected['update_pkg'])
        if extractor.is_symlink() or not extractor.is_file() or module.digest(extractor) != selected['pkg_extractor_sha256']:
            raise InstallerError('The pinned SDK PKG extractor is missing or differs from the reviewed source.')
        env = {'PATH': os.environ.get('PATH', os.defpath), 'PYTHONNOUSERSITE': '1',
               'HOME': str(destination.parent), 'LANG': 'C.UTF-8'}
        if os.name == 'nt':
            for key in ('SystemRoot', 'WINDIR', 'TEMP', 'TMP'):
                if os.environ.get(key): env[key] = os.environ[key]
        class ExtractionToken:
            def check(self):
                token.check()
                if time.monotonic() > deadline:
                    raise InstallerError('Update PKG extraction exceeded its three-minute deadline.')
        logs = Path(cache) / 'update-logs'; logs.mkdir(parents=True, exist_ok=True)
        handle, name = tempfile.mkstemp(prefix='pkg-extract-', suffix='.log', dir=logs); os.close(handle)
        with private_temporary_directory(prefix='v212-python-', dir=Path(cache)) as work:
            python = extraction_python(cache, token, events, Path(work))
            deadline = time.monotonic() + 180
            run_command([str(python), str(extractor), str(pkg), str(destination)], destination.parent,
                        Path(name), ExtractionToken(), env, events, 'extract-update-pkg')
        module.validate_files(destination, selected['update_files'])
        return destination
    module.extract_package = extract
    return module, profile


def decrypted_directory(installation):
    installation = Path(installation)
    return installation.with_name(installation.name + '-decrypted')


def decryption_guide(installation, rpcs3=None, host=None):
    from .input_guide import decrypt_commands
    from .model import host_key
    root = decrypted_directory(installation) / 'USRDIR'
    files = [str(root / name) for name in DECRYPT]
    shell_host = (host or host_key()).split('-', 1)[0]
    return {'files': files, 'commands': decrypt_commands(rpcs3 or ['rpcs3'], files, shell_host),
            'message': 'Decrypt these three updated files with your own RPCS3. Keep EBOOT.elf, bin/mage_g.elf and '
                       'bin/libpace_g.prx beside them. The installer does not run RPCS3 or decrypt files.'}


def _stage_decryption(module, profile, installation, token):
    destination = decrypted_directory(installation)
    original = installation / 'dev_hdd0/game/BCUS98110/USRDIR'
    expected = {row['path']: row for row in profile['update_files']}
    if destination.is_symlink():
        raise InstallerError('The decryption workspace must not be a symlink.')
    if destination.exists():
        for name in DECRYPT:
            module.check_identity(module.checked_file(destination, 'USRDIR/' + name), expected['USRDIR/' + name])
        return destination
    with private_temporary_directory(prefix='.v212-decrypt-', dir=destination.parent) as scratch:
        work = Path(scratch) / 'inputs'; work.mkdir()
        for name in DECRYPT:
            token.check()
            row = expected['USRDIR/' + name]
            module.check_identity(module.checked_file(original, name), row)
            module.copy_file(original / name, work / 'USRDIR' / name)
        token.check()
        if destination.exists() or destination.is_symlink():
            raise InstallerError('Decryption workspace appeared during preparation; existing files preserved.')
        work.rename(destination)
    return destination


# The deepest relative path a preparation writes below its output (a disc file under disc/) and the
# staging folder it is assembled in first (.<output name>.staging-<16 hex>/install/), in characters.
PREPARED_DEPTH = 120
STAGING_DEPTH = len('..staging-0123456789abcdef/install/')


def check_path_room(output, inputs=()):
    """Windows without long paths: refuse before copying anything when the prepared files (or the
    original inputs' deepest files) would need longer paths than Windows allows."""
    from .platforms import check_path_room as room
    room(output.parent, len(output.name) + STAGING_DEPTH + PREPARED_DEPTH, 'The preparation folder\'s location',
         'C:\\MAG-2.12-data')
    for folder, deepest, what in inputs:
        room(folder, deepest, what, 'C:\\MAG-inputs')


def check_separate(inputs, output, cache):
    """Refuse overlapping trees before the source-kit loader or cache can create anything: each
    writable tree (the output, its decryption workspace and the cache) stays apart from the inputs."""
    writable = [output, decrypted_directory(output), cache]
    for index, destination in enumerate(writable):
        for other in list(inputs) + writable[index + 1:]:
            left, right = destination.resolve(), other.resolve()
            if left == right or left.is_relative_to(right) or right.is_relative_to(left):
                raise InstallerError('Preparation output, decryption workspace, cache and original inputs must be separate; paths overlap.')
    if cache.is_symlink():
        raise InstallerError('The preparation cache must not be a symlink.')
    if not output.parent.is_dir() or output.parent.is_symlink():
        raise InstallerError('Choose a preparation folder inside an existing ordinary directory.')


def finish(module, profile, output, reused, token, events, retail_target=TARGET):
    """Stage the files to decrypt and report the prepared installation (both preparation paths)."""
    token.check()
    prepared = _stage_decryption(module, profile, output, token)
    result = {'event': 'v212-prepared', 'state': 'decryption-required', 'retail_target': retail_target,
              'installation': str(output), 'decrypted_directory': str(prepared), 'reused': reused,
              'native_accepted': False, 'decryption': decryption_guide(output)}
    events(result)
    return result


def prepare(root, disc, output, cache, *, local_dir=None, complete=None, pkg_extractor=None, token=None, events=None):
    """Prepare 2.12 from the original disc plus the local update PKG and four PSARCs (local_dir), or
    from a complete 2.12 installation the player already has, as a folder or a .zip (complete;
    v212_complete.py). Both verify every file by its identity and never download game content."""
    if complete is not None and str(complete).strip():
        from .v212_complete import prepare_complete
        return prepare_complete(root, complete, output, cache, token=token, events=events)
    from .game_updates import acquire_updates, local_update_directory
    token = token or Cancellation(); events = events or (lambda event: None)
    token.check()
    local_dir = local_update_directory(local_dir)
    disc, output, cache = [Path(p).expanduser().absolute() for p in (disc, output, cache)]
    if disc.name == 'PS3_GAME': disc = disc.parent
    check_separate([disc, local_dir], output, cache)
    check_path_room(output, [(disc, PREPARED_DEPTH, 'The disc folder')])
    with source_context(root, cache, token, events) as (source, default_extractor):
        module, profile = load_preparer(source, token, events, cache)
        try:
            # Reject wrong/missing disc inputs before preparation, even when the
            # old installer retained only PS3_GAME without PS3_DISC.SFB.
            module.validate_files(disc, profile['disc_files'])
            with _exclusive_lock(output.with_name('.' + output.name + '.v212-lock'), True, events):
                reused = output.exists() or output.is_symlink()
                if reused:
                    module.verify(output, profile)
                else:
                    extractor = Path(pkg_extractor or default_extractor).absolute()
                    if not extractor.is_file() or extractor.is_symlink() or module.digest(extractor) != profile['pkg_extractor_sha256']:
                        raise InstallerError('The pinned SDK PKG extractor is missing. Use a complete installer source kit '
                                             'or fetch its pinned runtime SDK before preparing 2.12.')
                    files = acquire_updates(root, cache, token, events, local_dir=local_dir)
                    # The cache is hash-addressed; expose original names only
                    # within owned scratch for the assembler's strict profile.
                    with private_temporary_directory(prefix='.v212-inputs-', dir=output.parent) as scratch:
                        inputs = Path(scratch)
                        for name, path in files.items():
                            token.check()
                            try: os.link(path, inputs / name)
                            except OSError: shutil.copyfile(path, inputs / name)
                        events({'event': 'stage-start', 'stage': 'assemble-v212', 'message': 'Preparing the separate 2.12 update layout'})
                        module.assemble(disc, inputs, output, profile, update_pkg=inputs / profile['update_pkg']['name'], pkg_extractor=extractor)
                return finish(module, profile, output, reused, token, events)
        except (ValueError, OSError, KeyError) as exc:
            raise InstallerError(str(exc)) from exc
