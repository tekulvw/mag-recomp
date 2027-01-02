"""Private experimental local native builds; never launches the resulting game."""
import hashlib
import ast
import json
import os
import re
from pathlib import Path
import stat
import subprocess
import shutil
import tempfile
import time

from .model import InstallerError, host_key
from .pipeline import _exclusive_lock, _write_json, log_tail, run_command
from .platforms import private_directory
from .safety import Cancellation
from . import native_v212

SOURCE_DIRS = ('src', 'tools', 'cmake')
SOURCE_FILES = ('CMakeLists.txt', 'LICENSE', 'LICENSE.ps3recomp', 'NOTICE.md', 'rust-toolchain.toml',
                '.release-please-manifest.json')  # the version, for the supervisor's reports
EXCLUDED = {'.git', '__pycache__', 'target', 'node_modules', '.venv'}


def _ordinary(path, directory=None):
    path = Path(path).absolute()
    for part in (path, *path.parents):
        if part.is_symlink():
            raise InstallerError(f'Symlink input is unsupported: {part}')
    if not path.exists() or (directory is True and not path.is_dir()) or (directory is False and not path.is_file()):
        raise InstallerError(f'Required {"directory" if directory else "file"} is missing: {path}')
    if not (path.is_file() or path.is_dir()):
        raise InstallerError(f'Input must be an ordinary file or directory: {path}')
    return path


def _files(root, token=None, exclude=()):
    root = _ordinary(root, True)
    for base, directories, files in os.walk(root, followlinks=False):
        directories[:] = [d for d in directories if d not in exclude]
        for name in directories + files:
            path = Path(base) / name
            if token: token.check()
            if path.is_symlink() or not (stat.S_ISDIR(path.lstat().st_mode) or stat.S_ISREG(path.lstat().st_mode)):
                raise InstallerError(f'Nonordinary source member: {path}')
        for name in files:
            yield Path(base) / name


def _source_files(root, token=None, render_lab=False):
    """The source allowlist of kits and native builds.

    render_lab adds the 2.12 lab render adapter engine's frontend crates and shaders
    (native_v212.RENDER_LAB); its tools, CMake modules and bridges are in the default directories."""
    for name in SOURCE_FILES:
        if (root / name).exists(): yield _ordinary(root / name, False)
    for name in SOURCE_DIRS:
        yield from _files(root / name, token, EXCLUDED)
    # Keep the public portable core and lockfile, excluding Cargo build output.
    crate = root / 'crates/mag-input'
    if crate.exists():
        yield from _files(crate, token, EXCLUDED)
    if render_lab:
        for path in (*sorted(path for path in (root / 'crates').glob('mag-render*') if path.is_dir()), root / 'shaders'):
            yield from _files(path, token, EXCLUDED)
    for name in ('profiles',):
        for path in (root / name).glob('*.json'):
            # Written per machine from the player's files (prepare_inputs, inventory).
            # The engine hooks require this reviewed public source profile.
            if (('network' in path.name and path.name != 'retail-v2.12-engine-network.json') or 'account' in path.name
                    or re.fullmatch(r'retail-v[0-9]+\.[0-9]+(?:-inventory)?\.json', path.name)):
                continue
            yield _ordinary(path, False)


def _probe(argv, env):
    try:
        return subprocess.run([str(x) for x in argv], env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, errors='replace', check=True, timeout=30).stdout.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        raise InstallerError(f'Prerequisite command failed: {argv[0]} {argv[1:]}; {str(getattr(exc, "stderr", ""))[-1500:]}') from exc


SUPPORTED_HOSTS = ('macos-arm64', 'windows-x86_64', 'linux-x86_64')
# Build trees nest the output path twice in some object paths; keep Windows
# paths well inside MAX_PATH instead of failing deep inside a compile.
WINDOWS_MAX_OUTPUT_PATH = 100


def check_windows_location(output, reserve=0):
    """The runtime opens guest files and its ELF argument through narrow APIs.

    reserve: characters a caller appends to output for its deepest build folder, so the
    reported limit is the one that applies to the chosen location."""
    text = str(output)
    if not text.isascii():
        raise InstallerError('Choose an installation location whose path uses only English letters, digits and punctuation (for example C:\\MAG). The game runtime cannot open paths with other characters yet.')
    limit = WINDOWS_MAX_OUTPUT_PATH - reserve
    if len(text) > limit:
        raise InstallerError(f'Choose a shorter installation location: {text} has {len(text)} characters, and at most '
                             f'{limit} fit (for example C:\\MAG). The build\'s tools and the game runtime need short '
                             'paths, whether or not Windows long paths are turned on. Nothing was changed.')


# Inherited variables that would redirect or reconfigure a player build: the
# repository's own overrides (workspace, lift hooks, lifter paths), runtime
# diagnostics, CMake/compiler defaults and ccache settings (the build sets its own). macOS builds start from an empty
# environment; Windows needs the system's, so these are removed from it.
INHERITED_PREFIXES = ('MAG_', 'PS3_', 'PS3RECOMP_', 'RSX_', 'SPU_', 'CMAKE_', 'CCACHE_')
INHERITED_NAMES = {'CC', 'CXX', 'CFLAGS', 'CXXFLAGS', 'CPPFLAGS', 'LDFLAGS', 'CL', '_CL_', 'LINK', '_LINK_'}


def _windows_environment(config, home):
    from .managed_tools import msvc_environment
    environment = msvc_environment(config['msvc']['vcvars'])
    for key in [k for k in environment if k.upper().startswith(INHERITED_PREFIXES) or k.upper() in INHERITED_NAMES]:
        environment.pop(key)
    # Windows variable names are case-insensitive; `set` prints Path.
    system_path = ''
    for key in [k for k in environment if k.upper() in ('PATH', 'PYTHONPATH', 'PYTHONHOME')]:
        value = environment.pop(key)
        if key.upper() == 'PATH': system_path = value
    tools = [str(Path(config[k]).parent) for k in ('python', 'cmake', 'ninja', 'git')]
    tools.append(str(Path(config['msvc']['clang_cl']).parent))
    if config.get('game_controls'):
        tools.append(str(Path(config['game_controls']['rustc']).parent))
    if config.get(native_v212.RENDER_LAB):
        tools.append(str(Path(config[native_v212.RENDER_LAB]['rustc']).parent))
    environment.update({'PATH': os.pathsep.join([*dict.fromkeys(tools), system_path]),
                        'TEMP': str(home), 'TMP': str(home), 'PYTHONNOUSERSITE': '1', 'PYTHONUTF8': '1',
                        'PYTHONPYCACHEPREFIX': str(Path(home) / 'pycache'),
                        'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull,
                        'GIT_OPTIONAL_LOCKS': '0', 'GIT_TERMINAL_PROMPT': '0',
                        'CMAKE_BUILD_PARALLEL_LEVEL': str(config.get('jobs', 2))})
    environment.update(_render_lab_environment(config, home))
    return environment


def _render_lab_environment(config, home):
    """The lab render adapter's crates are fetched into, and built offline from, a Cargo home in the build's
    own home; none without the lab option."""
    return {'CARGO_HOME': str(Path(home) / 'cargo')} if config.get(native_v212.RENDER_LAB) else {}


# The build's source gates hash the pinned SDK sources byte for byte: write the committed bytes whatever
# Git configuration reaches the command (core.autocrlf=true writes CRLF), and keep that in the clone.
EXACT_EOL = ('core.autocrlf=false', 'core.eol=lf')


def sdk_checkout_commands(git, source, destination, revision):
    """The (step, argv) pairs that clone an SDK into the workspace and check out its pinned revision."""
    exact = [arg for setting in EXACT_EOL for arg in ('-c', setting)]
    keep = [arg for setting in EXACT_EOL for arg in ('--config', setting)]
    return [('clone', [git, *exact, 'clone', '--no-hardlinks', '--no-checkout', *keep, '--', str(source), str(destination)]),
            ('checkout', [git, *exact, '-C', str(destination), 'checkout', '--detach', revision])]


def _environment(config, home):
    if 'msvc' in config:
        return _windows_environment(config, home)
    tool_dirs = {str(Path(config[k]).parent) for k in ('python', 'cmake', 'ninja', 'git')}
    if config.get('game_controls'):
        tool_dirs.add(str(Path(config['game_controls']['rustc']).parent))
    if config.get(native_v212.RENDER_LAB):
        tool_dirs.add(str(Path(config[native_v212.RENDER_LAB]['rustc']).parent))
    if config.get('managed_prefix'):
        tool_dirs.add(str(Path(config['managed_prefix']) / 'bin'))
    return {'PATH': os.pathsep.join(sorted(tool_dirs)) + os.pathsep + '/usr/bin:/bin:/usr/sbin:/sbin',
            'HOME': str(home), 'TMPDIR': str(home), 'PYTHONNOUSERSITE': '1',
            # Bytecode caches go to scratch, never into the verified managed tools.
            'PYTHONPYCACHEPREFIX': str(Path(home) / 'pycache'),
            'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull,
            'GIT_OPTIONAL_LOCKS': '0', 'GIT_TERMINAL_PROMPT': '0', 'CMAKE_BUILD_PARALLEL_LEVEL': str(config.get('jobs', 2)),
            **_render_lab_environment(config, home)}


# Where firmware/libsre.prx comes from. Shown in the installer's folder help, when the file is missing
# and when it fails its identity check; BUILDING.md and installer/README.md repeat it. The steps were
# verified: RPCS3 0.0.43-20623 on Windows produced the reviewed 4.93 module, and a Linux build with it
# played a Training match normally (2026-11-19).
FIRMWARE_PUP_URL = 'https://www.playstation.com/en-us/get-help/ps3-system-software/'
FIRMWARE_PUP_RELEASE = '4.93'
FIRMWARE_PUP_SHA256 = '158471fd834f8ea8036136b6aab43cd86c7ba73d79ca30e0af3c0fe0001cf365'
# Decrypted libsre.prx identities from identified releases that the reviewed profile does not accept.
FIRMWARE_KNOWN_RELEASES = {
    '9ca6200d05891a356ca795030084a27d444d272c200a4f0c8124698f69c73b7f': 'system software 4.92',
}
FIRMWARE_SOURCE_HINT = (f'firmware/libsre.prx is dev_flash/sys/external/libsre.sprx from PS3 system software '
                        f'{FIRMWARE_PUP_RELEASE}, decrypted with RPCS3. If it is missing or refused, the error '
                        'explains how to make it.')
FIRMWARE_SOURCE_STEPS = (
    f'Where to get firmware/libsre.prx (system software {FIRMWARE_PUP_RELEASE}; verified with RPCS3 0.0.43):\n'
    f'1. Download PS3UPDAT.PUP from Sony: {FIRMWARE_PUP_URL}\n'
    f'   The {FIRMWARE_PUP_RELEASE} file has SHA-256 {FIRMWARE_PUP_SHA256}.\n'
    '2. Install it: rpcs3 --installfw PS3UPDAT.PUP\n'
    '3. Decrypt RPCS3\'s dev_flash/sys/external/libsre.sprx: rpcs3 --decrypt libsre.sprx (it writes '
    'libsre.prx beside it). RPCS3 installs it at:\n'
    '   macOS:   ~/Library/Application Support/rpcs3/dev_flash/sys/external/libsre.sprx\n'
    '   Linux:   ~/.config/rpcs3/dev_flash/sys/external/libsre.sprx\n'
    '            (Flatpak: ~/.var/app/net.rpcs3.RPCS3/config/rpcs3/dev_flash/sys/external/libsre.sprx)\n'
    '   Windows: dev_flash\\sys\\external\\libsre.sprx inside the RPCS3 folder (next to rpcs3.exe)\n'
    '4. Place the result as firmware/libsre.prx next to PS3_GAME.\n'
    'What is checked is the decrypted module\'s SHA-256, not the release. Sony only hosts the latest '
    f'release; if it is newer than {FIRMWARE_PUP_RELEASE}, its module may be refused until it is reviewed.')


def identity_problem(path, expected, token=None, decrypted=False, known=None):
    """What a file is, against its accepted SHA-256 identities.

    Returns (kind, sha256, size): kind is 'ok', or for a mismatch 'mismatch' (an original file),
    and for a file that should be decrypted 'encrypted' (an SELF/SPRX container), 'not-elf',
    'known-release' (a correctly decrypted module from a release named in known) or 'other-release'."""
    size = 0
    head = b''
    with Path(path).open('rb') as stream:
        digest = hashlib.sha256()
        while True:
            if token: token.check()
            chunk = stream.read(1024 * 1024)
            if not chunk: break
            if not head: head = chunk[:4]
            size += len(chunk)
            digest.update(chunk)
        actual = digest.hexdigest()
    accepted = {expected} if isinstance(expected, str) else set(expected)
    if actual in accepted:
        kind = 'ok'
    elif not decrypted:
        kind = 'mismatch'
    elif head == b'SCE\x00':
        kind = 'encrypted'
    elif head != b'\x7fELF':
        kind = 'not-elf'
    elif known and actual in known:
        kind = 'known-release'
    else:
        kind = 'other-release'
    return kind, actual, size


def _verify_hash(path, expected, token=None, decrypted=False, advice=None, known=None):
    kind, actual, size = identity_problem(path, expected, token, decrypted, known)
    if kind == 'ok':
        return
    accepted = {expected} if isinstance(expected, str) else set(expected)
    message = f'Input identity does not match the reviewed native profile: {path}'
    if kind == 'encrypted':
        message += ('\nThis file is still an encrypted SELF/SPRX container. Supply the decrypted ELF of the '
                    'same file instead.')
    elif kind == 'not-elf':
        message += '\nThis file is not an ELF, so it is not a decrypted executable or firmware module.'
    elif kind == 'known-release':
        message += (f'\nThis is the module from {known[actual]}, decrypted correctly, but this build is not '
                    'reviewed for it yet.')
    elif kind == 'other-release':
        message += ('\nThis is a decrypted ELF, but not the reviewed one: it comes from a different game or '
                    'firmware release, or it was modified.')
    wanted = ' or '.join(sorted(accepted))
    message += f'\nFound SHA-256 {actual} ({size} bytes); expected SHA-256 {wanted}.'
    if advice: message += '\n' + advice
    raise InstallerError(message)


def reviewed_identities(source):
    """The reviewed input identities a source tree accepts, as plain JSON data.

    Read from tools/prepare_inputs.py (literal assignments only; nothing is executed) and
    profiles/retail-v1.0-firmware.json. The installer manifest carries a copy (reviewed_inputs)
    so the wizard can check files the moment they are chosen; builds read the kit's own."""
    source = Path(source)
    module = ast.parse((source / 'tools/prepare_inputs.py').read_text(encoding='utf-8'))
    literal = {node.targets[0].id: node.value for node in module.body
               if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)}
    if 'RETAIL' not in literal or not isinstance(ast.literal_eval(literal['RETAIL']), dict):
        raise InstallerError('Native source has no literal reviewed RETAIL input identities')
    retail = ast.literal_eval(literal['RETAIL'])
    firmware = json.loads((source / 'profiles/retail-v1.0-firmware.json').read_text(encoding='utf-8'))
    # Older kits record one identity; current kits list each reviewed release's module.
    images = ([{'release': str(image.get('release', '')), 'sha256': image['sha256']} for image in firmware['images']]
              if 'images' in firmware else [{'release': '', 'sha256': firmware['image_sha256']}])
    settings = ast.literal_eval(literal['RETAIL_SETTINGS_ARCHIVE_SHA256'])
    return {'schema_version': 1,
            'executables': {name: list(retail[name]) for name in ('EBOOT.BIN', 'bin/mage_g.self')},
            'firmware': images,
            'settings_archive': {'path': ast.literal_eval(literal['RETAIL_SETTINGS_ARCHIVE']),
                                 'sha256': [settings] if isinstance(settings, str) else list(settings)}}


def _verify_identities_unwrapped(source, disc, config, token=None):
    reviewed = reviewed_identities(source)
    for name, key in (('EBOOT.BIN', 'eboot_elf'), ('bin/mage_g.self', 'engine_elf')):
        original, decrypted = reviewed['executables'][name]
        _verify_hash(disc / 'USRDIR' / name, original, token)
        _verify_hash(config[key], decrypted, token, decrypted=True)
    _verify_hash(config['firmware'], [image['sha256'] for image in reviewed['firmware']], token, decrypted=True,
                 advice=FIRMWARE_SOURCE_STEPS, known=FIRMWARE_KNOWN_RELEASES)
    # The server overlay rewrites one member of this archive at launch; a copy an
    # earlier tool already changed would only fail there, after the whole build.
    archive = disc / 'USRDIR' / reviewed['settings_archive']['path']
    accepted = reviewed['settings_archive']['sha256']
    _ordinary(archive, False)
    with archive.open('rb') as stream:
        hasher = hashlib.sha256()
        while chunk := stream.read(1024 * 1024):
            if token: token.check()
            hasher.update(chunk)
    if hasher.hexdigest() not in accepted:
        raise InstallerError(SETTINGS_ARCHIVE_CHANGED)


SETTINGS_ARCHIVE_CHANGED = ('USRDIR/run/mag/ps3/game.psarc.sdat is not the unmodified retail file (an earlier tool may '
                            'have changed its settings). Copy it from your disc again, then retry.')


def _verify_identities(source, disc, config, token=None):
    try:
        _verify_identities_unwrapped(source, disc, config, token)
    except (SyntaxError, ValueError, TypeError, KeyError, StopIteration) as exc:
        raise InstallerError(f'Native input identity metadata is malformed: {exc}') from exc


def preflight(config_path, output, token=None):
    from .native_recipe import load_config, validate_source_tree
    token = token or Cancellation()
    token.check()
    config = load_config(config_path)
    host = host_key()
    if host not in SUPPORTED_HOSTS:
        raise InstallerError('Native MAG builds support Apple Silicon Macs, 64-bit Windows PCs and Ubuntu 24.04+ x86_64')
    if (host == 'windows-x86_64') != ('msvc' in config):
        raise InstallerError('Native build configuration does not match this host toolchain')
    if host == 'linux-x86_64' and config.get('host') != host:
        raise InstallerError('Linux native configuration must explicitly set host=linux-x86_64')
    if config.get('host') and config['host'] != host:
        raise InstallerError('Native configuration host does not match this computer')
    output = Path(output).absolute()
    if host == 'windows-x86_64':
        check_windows_location(output)
    _ordinary(output.parent, True)
    if output.exists() or output.is_symlink():
        raise InstallerError('Native build destination already exists; choose a new destination')
    source = _ordinary(config['source_tree'], True)
    target = config.get('retail_target', native_v212.DEFAULT_TARGET)
    is_v212 = target == native_v212.TARGET
    render_lab = bool(config.get(native_v212.RENDER_LAB))
    pins = validate_source_tree(source, target, render_lab=render_lab)
    private_keys = ('eboot_elf', 'engine_elf', 'firmware')
    if is_v212:
        data_root = _ordinary(config['installation'], True)
        private_keys += ('pace_prx',)
    else:
        data_root = _ordinary(config['disc_root'], True)
        if (data_root / 'PS3_GAME').is_dir(): data_root = _ordinary(data_root / 'PS3_GAME', True)
        for name in ('USRDIR/EBOOT.BIN', 'USRDIR/bin/mage_g.self', 'PARAM.SFO', 'USRDIR/run/mag/ps3/game.psarc.sdat'):
            _ordinary(data_root / name, False)
    inputs = [source, data_root, _ordinary(config_path, False)]
    if config.get('package_folder'):
        from .pkg_import import scan
        scan(config['package_folder'], token)
        inputs.append(_ordinary(config['package_folder'], True))
    for key in private_keys + ('python', 'cmake', 'ninja', 'git'):
        inputs.append(_ordinary(config[key], False))
    for key, value in config.get('ffmpeg', {}).items():
        inputs.append(_ordinary(value, key == 'include'))
    if is_v212:
        runtime_role = native_v212.LINK_RUNTIME_ROLE
        runtime = config['sdks'][runtime_role]
        if runtime['revision'] != pins[runtime_role]['commit']:
            raise InstallerError(f'SDK {runtime_role} must be the 2.12 commit pinned in profiles/framework.json')
        env = _environment(config, Path(tempfile.gettempdir()))
        native_v212.validate_runtime_pin(config['git'], runtime, env, _probe)
        receipt = native_v212.verify_inputs(source, data_root, config, token)
        data_bytes = sum(record['size'] for record in receipt['files'].values())
        data_bytes += (data_root / native_v212.INSTALL_RECEIPT).stat().st_size
    else:
        _verify_identities(source, data_root, config, token)
    if config.get('build_cache'):
        base = Path(config['build_cache']['base_dir'])
        if base != output.parent:
            raise InstallerError('build_cache.base_dir must be the folder that holds the build destination')
        cache_root = Path(config['build_cache']['root'])
        if cache_root.is_relative_to(output) or output.is_relative_to(cache_root):
            raise InstallerError('The build cache must be separate from the build destination')
    if config.get('native_graphics', False):
        raise InstallerError('Experimental local build supports only the legacy renderer; current private native graphics registrations are not configured')
    files = list(_source_files(source, token, render_lab))
    if not is_v212:
        data_bytes = sum(path.stat().st_size for path in _files(data_root, token))
    known_bytes = (sum(p.stat().st_size for p in files) + data_bytes
                   + sum(Path(config[k]).stat().st_size for k in private_keys))
    free_bytes = shutil.disk_usage(output.parent).free
    if free_bytes < known_bytes:
        raise InstallerError('Insufficient free space even for known native source/disc copies; generated/build space is additional')
    if 'msvc' in config:
        env = _environment(config, Path(tempfile.gettempdir()))
        _probe([config['msvc']['clang_cl'], '--version'], env)
    elif host == 'linux-x86_64':
        from .managed_tools import linux_toolchain_probe
        toolchain, detail = linux_toolchain_probe()
        if not toolchain: raise InstallerError(detail)
        env = _environment(config, Path(tempfile.gettempdir()))
        for compiler in ('cc', 'cxx'):
            _probe([config['linux_toolchain'][compiler], '--version'], env)
    else:
        env = _environment(config, Path(tempfile.gettempdir()))
        _probe(['/usr/bin/xcrun', '--find', 'clang'], env)
        _probe(['/usr/bin/xcrun', '--show-sdk-path'], env)
    _probe([config['python'], '-c', 'import sys,json,hashlib,struct,concurrent.futures,Crypto,capstone,construct,tabulate,tqdm; assert sys.version_info >= (3,11), "Python 3.11+ required"'], env)
    for tool in ('cmake', 'ninja', 'git'): _probe([config[tool], '--version'], env)
    for option in ('game_controls', native_v212.RENDER_LAB):
        if not config.get(option):
            continue
        channel = re.search(r'channel\s*=\s*"([0-9]+\.[0-9]+\.[0-9]+)"', (source / 'rust-toolchain.toml').read_text(encoding='utf-8'))
        for tool in ('cargo', 'rustc'):
            inputs.append(_ordinary(config[option][tool], False))
            version = _probe([config[option][tool], '--version'], env)
            if not channel or not version.startswith(f'{tool} {channel[1]} '):
                raise InstallerError(f'{option}.{tool} must be Rust {channel[1] if channel else "of rust-toolchain.toml"}, not: {version}')
    for role, sdk in config['sdks'].items():
        if sdk['revision'] != pins[role]['commit']:
            identity = pins[role].get('tag', pins[role]['commit'])
            raise InstallerError(f'SDK {role} must be the commit pinned in profiles/framework.json ({identity})')
        tree = _ordinary(sdk['path'], True); inputs.append(tree)
        revision = _probe([config['git'], '-C', tree, 'rev-parse', sdk['revision'] + '^{commit}'], env)
        if revision != sdk['revision']:
            raise InstallerError(f'SDK {role} revision must be an exact full commit identity')
        # Kit repositories are created on POSIX; Windows extraction has no
        # executable bits, so compare content there, not file modes.
        mode = ['-c', 'core.filemode=false'] if 'msvc' in config else []
        strict = role == native_v212.LINK_RUNTIME_ROLE
        untracked = '--untracked-files=all' if strict else '--untracked-files=no'
        status = [config['git'], '-C', tree, *mode, 'status', '--porcelain', untracked]
        if _probe(status, env):
            changes = 'changes' if strict else 'tracked changes'
            raise InstallerError(f'SDK {role} has {changes}; provide a clean local checkout')
    for path in inputs:
        if output == path or output.is_relative_to(path) or path.is_relative_to(output):
            raise InstallerError(f'Native destination overlaps source input: {path}')
    return {'event': 'native-preflight', 'experimental': True, 'config': config,
            ('installation' if is_v212 else 'disc_root'): str(data_root), 'required_bytes': known_bytes, 'free_bytes': free_bytes,
            'estimate_complete': False, 'message': 'Known copy size only; SDK clones, generated sources and build scratch are additional. Existing platform compiler toolchain required.'}


def binary_name():
    return 'MagRecomp.exe' if host_key().startswith('windows-') else 'MagRecomp'


def _copy_file(source, destination, token):
    _ordinary(source, False)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with source.open('rb') as incoming, destination.open('xb') as outgoing:
        while True:
            token.check()
            chunk = incoming.read(1024 * 1024)
            if not chunk: break
            outgoing.write(chunk)


def link_or_copy(source, destination, token):
    """Hard-link an ordinary file where its volume allows, otherwise copy it; True when linked.

    A link shares the file's data, so the game files take their space once across the player's
    game folder, the build workspace and the MAG folder. Nothing here writes into a linked file.
    Windows keeps the read-only attribute per file, not per link, and a read-only link could not
    be deleted with its folder, so read-only files are copied there.
    """
    source = _ordinary(source, False)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() or destination.is_symlink():
        raise InstallerError(f'Destination already exists: {destination}')
    if os.name != 'nt' or source.stat().st_mode & stat.S_IWRITE:
        try:
            os.link(source, destination)
            return True
        except FileExistsError:
            raise
        except OSError:
            pass  # another volume, or a file system without hard links
    _copy_file(source, destination, token)
    return False


def link_tree(source, destination, token, skip=()):
    """Mirror an ordinary directory tree file by file with link_or_copy; returns the counts."""
    source = _ordinary(source, True)
    destination.mkdir(parents=True)
    counts = {'linked': 0, 'copied': 0}
    for path in _files(source, token):
        if path.resolve() in skip: continue
        counts['linked' if link_or_copy(path, destination / path.relative_to(source), token) else 'copied'] += 1
    return counts


def _check_build_receipt(stage, log):
    """Stop right after a MagRecomp compile that wrote no build receipt. The receipt is the build's
    last step; a batch file cmd.exe misread can fail there while the build tool reports success
    (cmake/MagProvenance.cmake), so name the log and what it says instead of a missing file."""
    argv = [str(item) for item in stage['argv']]
    if '--build' not in argv or 'MagRecomp' not in argv:
        return
    receipt = (Path(argv[argv.index('--build') + 1]) / binary_name()).with_suffix('.receipt.json')
    if not receipt.is_file():
        raise InstallerError(f'The build reported success, but its last step, writing the build receipt {receipt.name}, '
                             f'failed; inspect {log}{log_tail(log)}')


def _validate_receipts(workspace, runtime_revision, token=None):
    manifest = json.loads((workspace / 'profiles/retail-v1.0.json').read_text(encoding='utf-8'))
    results = []
    for name, image in (('build', 'EBOOT'), ('build-engine', 'mage_g')):
        binary = _ordinary(workspace / name / binary_name(), False)
        receipt = _ordinary(binary.with_suffix('.receipt.json'), False)
        record = json.loads(receipt.read_text(encoding='utf-8'))
        with binary.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        expected = manifest['images'][image]
        elf = _ordinary(expected['elf'], False)
        if not elf.is_relative_to(workspace): raise InstallerError('Receipt ELF must remain in the owned workspace')
        _verify_hash(elf, expected['elf_sha256'], token)
        if (record.get('target', native_v212.DEFAULT_TARGET) != native_v212.DEFAULT_TARGET
                or record.get('image_name') != image or record.get('binary_sha256') != digest
                or record.get('sdk_revision') != runtime_revision or record.get('elf_sha256') != expected['elf_sha256']):
            raise InstallerError(f'Native output receipt is missing or mismatched: {receipt}')
        results.append(str(binary))
    return results


def install(config_path, output, resume=False, token=None, events=None, retry_lock=False):
    from .native_recipe import build_plan, framework_pins
    if resume:
        raise InstallerError('Experimental native build resume is unsupported; retained logs explain the failure. Choose a new destination.')
    token = token or Cancellation()
    events = events or (lambda event: None)
    report = preflight(config_path, output, token=token)
    config = report['config']; output = Path(output).absolute()
    target = config.get('retail_target', native_v212.DEFAULT_TARGET)
    is_v212 = target == native_v212.TARGET
    lock = output.with_name('.' + output.name + '.native-lock')
    with _exclusive_lock(lock, retry_lock, events):
        private_directory(output)
        journal = output / 'native-build.json'
        state = {'schema_version': 1, 'kind': 'experimental-private-native-build', 'status': 'incomplete', 'output': str(output)}
        if is_v212:
            state['retail_target'] = target
        _write_json(journal, state)
        logs = output / 'logs'; logs.mkdir()
        home = output / 'home'; home.mkdir()
        env = _environment(config, home)
        workspace = output / 'workspace'; workspace.mkdir()
        try:
            source = Path(config['source_tree'])
            render_lab = bool(config.get(native_v212.RENDER_LAB))
            if render_lab and config.get('game_controls'):
                events({'event': 'render-adapter-lab', 'status': 'warning',
                        'message': 'Lab render adapter build with the keyboard and mouse controls: linking the Rust input '
                                   'engine beside the adapter\'s Rust library is untested. MAG_GAME_CONTROLS=0 builds the '
                                   'tested shape.'})
            events({'event': 'stage-start', 'stage': 'copy-source'})
            for path in _source_files(source, token, render_lab):
                _copy_file(path, workspace / path.relative_to(source), token)
            events({'event': 'stage-start', 'stage': 'copy-inputs'})
            if is_v212:
                counts = native_v212.stage_inputs(config, Path(report['installation']), workspace, token)
            else:
                disc = Path(report['disc_root'])
                # The player layout keeps the decrypted ELFs inside PS3_GAME; they are
                # copied once, explicitly, to their fixed workspace names below.
                # Hard links where the volume allows: the build only reads these files.
                prepared = {Path(config[key]).resolve() for key in ('eboot_elf', 'engine_elf')}
                counts = link_tree(disc, workspace / 'local/retail-v1.0/PS3_GAME', token, skip=prepared)
                for key, relative in (('eboot_elf', 'EBOOT.elf'), ('engine_elf', 'bin/mage_g.elf')):
                    counts['linked' if link_or_copy(Path(config[key]), workspace / 'local/retail-v1.0/PS3_GAME/USRDIR' / relative, token) else 'copied'] += 1
                counts['linked' if link_or_copy(Path(config['firmware']), workspace / 'local/firmware/libsre.prx', token) else 'copied'] += 1
            events({'event': 'inputs-staged', **counts,
                    'message': f'Game files in the build workspace: {counts["linked"]} linked, {counts["copied"]} copied'})
            # Each checkout goes to its pinned repository-relative path, where the
            # profiles and tools look for it (as tools/fetch_ps3recomp.py lays it out).
            for role, pin in framework_pins(workspace, target).items():
                if not role.replace('-', '').replace('_', '').isalnum(): raise InstallerError('Invalid SDK role')
                sdk = config['sdks'][role]; destination = workspace / pin['path']
                destination.parent.mkdir(parents=True, exist_ok=True)
                for step, argv in sdk_checkout_commands(config['git'], sdk['path'], destination, sdk['revision']):
                    run_command(argv, output, logs / f'{step}-{role}.log', token, env, events, f'{step}-{role}')
            if config.get('package_folder'):
                from .pkg_import import prepare as import_packages
                import_packages(config, workspace, token, events, logs=logs)
            plan = build_plan(config, workspace)
            if any(not stage['id'].replace('-', '').replace('_', '').isalnum() for stage in plan):
                raise InstallerError('Invalid native stage identifier')
            def run_stage(stage, stage_env=None):
                token.check()
                events({'event': 'stage-start', 'stage': stage['id']})
                log = logs / (stage['id'] + '.log')
                run_command(stage['argv'], workspace, log, token, stage_env or env, events, stage['id'])
                _check_build_receipt(stage, log)
            # Generation (prepare, inventory, lift, splices) runs before the first configure step.
            first_configure = next((i for i, stage in enumerate(plan) if stage['id'].startswith('configure-')), len(plan))
            if config.get('build_cache') and not is_v212:
                from .lift_cache import run_generation
                run_generation(config, workspace, plan[:first_configure], run_stage, env, token, events)
            else:
                for stage in plan[:first_configure]:
                    run_stage(stage)
            compiler = None
            if config.get('build_cache', {}).get('ccache'):
                from . import compile_cache
                compiler = compile_cache.compiler_identity(config, env)
            for stage in plan[first_configure:]:
                if compiler is None:
                    run_stage(stage)
                    continue
                stats = logs / ('ccache-' + stage['id'] + '.log')
                building = stage['id'].startswith('build-') and '--build' in stage['argv']
                build_dir = Path(stage['argv'][stage['argv'].index('--build') + 1]) if building else None
                started = time.monotonic()
                compile_env = compile_cache.environment(config, compiler, stats)
                if is_v212:
                    compile_env['CCACHE_NAMESPACE'] = native_v212.cache_namespace(workspace)
                run_stage(stage, {**env, **compile_env})
                if building:
                    summary = compile_cache.summarize(stage['id'], build_dir, stats, config['ninja'], env,
                                                      compile_cache.timings_path(config), time.monotonic() - started)
                    events({**summary, 'message': compile_cache.message(summary)})
            if is_v212:
                revision = config['sdks'][native_v212.LINK_RUNTIME_ROLE]['revision']
                binaries = native_v212.validate_receipts(workspace, revision, binary_name(), token, config=config)
            else:
                binaries = _validate_receipts(workspace, config['sdks']['runtime']['revision'], token)
            token.check()
            # Translate the game's shaders into the player's cache (Windows); never fails the build.
            from .shader_warm import warm
            shader_warm = warm(config, workspace, logs, env, token, events, target=target)
            token.check()
            state.update(status='complete', binaries=binaries, shader_warm=shader_warm)
            _write_json(journal, state)
            events({'event': 'experimental-local-build-complete', 'output': str(output), 'logs': str(logs), 'message': 'Experimental local native build complete. No game was launched; gameplay and portable distribution are unverified.'})
            return output
        except BaseException as exc:
            state.update(status='incomplete', error=str(exc), logs=str(logs))
            _write_json(journal, state)
            raise
