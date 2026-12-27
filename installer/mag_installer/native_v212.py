"""Private input and build contracts for the source-defined retail 2.12 path."""
import ast
import hashlib
import json
from pathlib import Path
import re

from .model import InstallerError, relative_path
from .safety import contained, file_digest

DEFAULT_TARGET = 'retail-v1.0'
TARGET = 'retail-v2.12'
LINK_RUNTIME_ROLE = 'runtime-v212'
ROLES = ('runtime', 'lifter-spu', 'lifter-ppu-v212', 'lifter-ppu', LINK_RUNTIME_ROLE)
INSTALL = Path('local') / (TARGET + '-install')
UPDATE_USRDIR = Path('dev_hdd0/game/BCUS98110/USRDIR')
LOCAL_USRDIR = Path('local') / TARGET / UPDATE_USRDIR
GENERATED = Path('generated') / TARGET
INSTALL_PROFILE = Path('profiles/retail-v2.12-inputs.json')
PACE_PROFILE = Path('profiles/retail-v2.12-pace.json')
MOVIE_PROFILE = Path('profiles/retail-v2.12-movie-picture.json')
MOVIE_TOOL = Path('tools/v212_movie_picture_hooks.py')
MOVIE_SOURCES = ('v212_movie_picture_hooks.cpp', 'v212_movie_picture_hooks.h')
MOVIE_REVIEW = 'v212_movie_picture_hooks'
COHERENT_PROFILE = Path('profiles/retail-v2.12-ppu-coherent-reads.json')
CONTROLS_TOOL = Path('tools/v212_controls_hooks.py')
CONTROLS_TOOLS = ('tools/render_hooks/common.py', 'tools/render_hooks/controls.py', CONTROLS_TOOL.as_posix())
CONTROLS_REVIEW = 'v212_controls_hooks'
# Lab only (docs/render-frontend/retail-v2.12.md, "Lab build"): the render frontend and its observer
# adapter in the engine, to qualify the 2.12 seam table in a game run. Off unless the native build
# configuration names the managed Rust toolchain under this key and its build option together.
RENDER_LAB = 'v212_render_adapter_lab'
RENDER_TOOL = Path('tools/v212_render_hooks.py')
RENDER_REVIEW = 'v212_render_adapter_hooks'
# The stages the lab engine observes; the UI handoff is refused on 2.12 (cmake/MagRetailTarget.cmake).
RENDER_STAGES = ('configuration', 'shadow-view', 'update-loop', 'cohort')
RENDER_LIFT = 'mage_g-render'
RENDER_LINK_CRATE = 'crates/mag-render-adapter-link'
RENDER_CMAKE = ('-DMAG_V212_RENDER_ADAPTER_LAB=ON', '-DMAG_RENDER_FRONTEND_RUST=ON', '-DMAG_RENDER_FRONTEND_NATIVE=ON',
                '-DMAG_RENDER_ADAPTER=ON', '-DMAG_RENDER_ADAPTER_SHADOW_VIEW=ON', '-DMAG_RENDER_ADAPTER_COHORT=ON')
# The adapter link crate and every crate it reaches by path.
RENDER_CRATES = ('mag-render', 'mag-render-abi', 'mag-render-adapter-core', 'mag-render-adapter-link',
                 'mag-render-adapter-scene', 'mag-render-behavior', 'mag-render-behavior-glue', 'mag-render-native',
                 'mag-render-programs', 'mag-render-shaders')
RENDER_SOURCES = ('rust-toolchain.toml', 'cmake/MagRender.cmake', 'cmake/MagRenderAdapter.cmake',
                  RENDER_LINK_CRATE + '/Cargo.lock', *('crates/' + name + '/Cargo.toml' for name in RENDER_CRATES),
                  'crates/mag-render-native/build.rs', 'crates/mag-render-native/CMakeLists.txt',
                  'shaders/render_frontend/scene_vertex.wgsl', 'shaders/render_frontend/scene_fragment.wgsl',
                  'src/mag_render_frontend.h', 'src/mag_render_host_bridge.cpp', 'src/mag_render_host_bridge.h',
                  'src/mag_render_client.h', 'src/mag_render_scene_packet.h',
                  *('src/render_adapter/' + name for name in (
                      'mag_render_frontend_bridge.cpp', 'mag_render_main_owner.cpp', 'mag_render_update_loop.cpp',
                      'mag_render_cohort_bridge.cpp', 'mag_render_texture_bridge.cpp')),
                  RENDER_TOOL.as_posix(), 'tools/render_hooks/__init__.py',
                  *('tools/render_hooks/' + name + '.py' for name in (
                      'common', 'configuration', 'shadow_view', 'update_loop', 'cohort')))
# The receipt entries cmake/MagRender.cmake and cmake/MagRenderAdapter.cmake record for the lab
# engine (the native frontend built through the adapter link crate), by repository-relative input.
# The hook tools add one render-adapter-hooks-<stem> entry each, and rust-render-library is the built
# archive.
RENDER_RECEIPT = {
    'rust-render-abi-sources': 'crates/mag-render-abi/src', 'rust-render-abi-manifest': 'crates/mag-render-abi/Cargo.toml',
    'rust-render-sources': 'crates/mag-render-native/src', 'rust-render-manifest': 'crates/mag-render-native/Cargo.toml',
    'rust-render-lock': 'crates/mag-render-native/Cargo.lock', 'rust-render-toolchain': 'rust-toolchain.toml',
    'rust-render-build': 'cmake/MagRender.cmake', 'rust-render-header': 'src/mag_render_frontend.h',
    'rust-render-native-sources': 'crates/mag-render-native/native',
    'rust-render-native-build': 'crates/mag-render-native/CMakeLists.txt',
    'rust-render-native-builder': 'crates/mag-render-native/build.rs',
    'rust-render-native-core': 'crates/mag-render/src',
    'rust-render-host-bridge': 'src/mag_render_host_bridge.cpp', 'rust-render-host-header': 'src/mag_render_host_bridge.h',
    'rust-render-client-header': 'src/mag_render_client.h', 'rust-render-packet-header': 'src/mag_render_scene_packet.h',
    'rust-render-client-shader-generator': 'crates/mag-render-shaders/src',
    'rust-render-client-shader-manifest': 'crates/mag-render-shaders/Cargo.toml',
    'rust-render-client-vertex': 'shaders/render_frontend/scene_vertex.wgsl',
    'rust-render-client-fragment': 'shaders/render_frontend/scene_fragment.wgsl',
    'render-adapter-bridges': 'src/render_adapter',
    'rust-render-adapter-core-sources': 'crates/mag-render-adapter-core/src',
    'rust-render-adapter-core-manifest': 'crates/mag-render-adapter-core/Cargo.toml',
    'rust-render-adapter-link-sources': RENDER_LINK_CRATE + '/src',
    'rust-render-adapter-link-manifest': RENDER_LINK_CRATE + '/Cargo.toml',
    'rust-render-adapter-link-lock': RENDER_LINK_CRATE + '/Cargo.lock',
    'rust-render-adapter-build': 'cmake/MagRenderAdapter.cmake',
}
RENDER_RECEIPT_PREFIXES = ('rust-render-', 'render-adapter-')
INSTALL_RECEIPT = 'installation-receipt.json'
PACE_SOURCE = 'bin/libpace_g.sprx'
PACE_DECRYPTED = 'bin/libpace_g.prx'
IMAGES = (('EBOOT', 'EBOOT.BIN', 'eboot_elf', 'EBOOT.elf'),
          ('mage_g', 'bin/mage_g.self', 'engine_elf', 'bin/mage_g.elf'))


# 2.12 SPU lifter options (tools/v212_spu_prepare.py --lift-options; docs/retail-v2.12-branch.md,
# "SPU lift options"). Default v1,const-indirect: v1, the options the v1.0 build lifts its SPU code
# with (Windows Training +40% and 256-bot Domination +18% to +37% over none), and const-indirect,
# constant-target indirect branches lifted as direct ones (Windows Training +3.3% and 256-bot
# Domination +3.5% to +5.0% over v1; same doc). v212_spu_lift (MAG_V212_SPU_LIFT in the installer's
# environment) selects others: v1 restores the preparation without const-indirect, none the one
# without any of them.
# byte-idioms, inline-machstat and lean-calls are further opt-ins for A/B builds (v212_spu_prepare.py).
SPU_LIFT_OPTIONS = ('promote-regs', 'inline-channels', 'merge-chunks', 'static-indirect', 'const-indirect',
                    'byte-idioms', 'inline-machstat', 'lean-calls')
DEFAULT_SPU_LIFT = 'v1,const-indirect'
_SPU_LIFT_TOKEN = '(?:v1|none|-?(?:' + '|'.join(SPU_LIFT_OPTIONS) + '))'


def spu_lift_option(value):
    """A checked --lift-options value for the 2.12 SPU preparation, or None for the default."""
    if value in (None, ''):
        return None
    if not isinstance(value, str) or re.fullmatch(_SPU_LIFT_TOKEN + '(?:,' + _SPU_LIFT_TOKEN + ')*', value) is None:
        raise InstallerError('v212_spu_lift (MAG_V212_SPU_LIFT) must be v1, none, or a comma-separated list of '
                             + ', '.join(SPU_LIFT_OPTIONS) + ' and -<option>')
    return value


def validate_options(config):
    spu_lift_option(config.get('v212_spu_lift'))
    if not config.get('ffmpeg'):
        raise InstallerError('Retail 2.12 requires managed FFmpeg for the original engine intro')
    options = config.get('build_options')
    # Voice chat (docs/voice-chat-v212.md) is offered on Windows and macOS (no host key, or
    # macos-arm64), not Linux: the pinned Opus, the -DMAG_VOICE=ON argument and the recorded build
    # option come together or not at all.
    voice_option = isinstance(options, dict) and options.get('voice') is True
    voice_cmake = isinstance(config.get('cmake_args'), list) and '-DMAG_VOICE=ON' in config['cmake_args']
    if 'opus' in config or voice_option or voice_cmake:
        if 'msvc' not in config and config.get('host', 'macos-arm64') != 'macos-arm64':
            raise InstallerError('Voice chat for retail-v2.12 is offered on Windows and macOS only')
        if not ('opus' in config and voice_option and voice_cmake):
            raise InstallerError('A 2.12 voice build needs the pinned Opus, -DMAG_VOICE=ON and the voice build option together')
    # Keyboard and mouse controls: every player host has a desktop capture (macOS: with MAG Settings).
    controls = bool(config.get('game_controls'))
    if isinstance(options, dict) and 'game_controls' in options and options['game_controls'] != controls:
        raise InstallerError('The 2.12 game_controls build option must match its managed controls toolchain')
    validate_render_lab(config)


def validate_render_lab(config):
    """The lab render adapter: its managed Rust toolchain and its build option come together or not at all.

    The build option marks the packaged app as a lab build. The stages are fixed (RENDER_STAGES): the UI
    handoff the 2.12 CMake guard refuses is never requested, and cmake_args cannot add it."""
    options = config.get('build_options')
    lab = config.get(RENDER_LAB)
    option = options.get(RENDER_LAB) if isinstance(options, dict) else None
    if not lab and option in (None, False):
        return False
    if not (isinstance(lab, dict) and set(lab) == {'cargo', 'rustc'} and option is True):
        raise InstallerError('A 2.12 render adapter lab build needs the managed Rust toolchain (v212_render_adapter_lab) '
                             'and the v212_render_adapter_lab build option together')
    if 'msvc' in config and not config.get('managed_prefix'):
        # cmake/MagRender.cmake: the Windows frontend borrows the runtime's Vulkan device and needs the
        # Vulkan headers the managed prefix provides (PS3RECOMP_VULKAN_INCLUDE_DIR).
        raise InstallerError('A Windows 2.12 render adapter lab build needs the managed Vulkan headers (managed_prefix)')
    if config.get('native_graphics'):
        raise InstallerError('A 2.12 render adapter lab build cannot add other native graphics registrations')
    return True


def controls_directory(workspace):
    return workspace / GENERATED / 'mage_g-controls'


def render_base(workspace, config):
    """The engine lift the lab render hooks are prepared on: the controls lift when controls are on."""
    return controls_directory(workspace) if config.get('game_controls') else workspace / GENERATED / 'mage_g'


def lift_directory(workspace, image, config=None):
    """Select the generated input from the recipe, never from leftover directories."""
    config = config or {}
    if image == 'mage_g' and config.get(RENDER_LAB):
        return workspace / GENERATED / RENDER_LIFT
    name = 'mage_g-controls' if image == 'mage_g' and config.get('game_controls') else image
    return workspace / GENERATED / name


def _json(path):
    from .native_build import _ordinary
    path = _ordinary(path, False)
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise InstallerError(f'Cannot read 2.12 identity metadata: {path}') from exc
    if not isinstance(value, dict):
        raise InstallerError(f'Invalid 2.12 identity metadata: {path}')
    return value


def _sha256(path, token=None):
    from .native_build import _ordinary
    path = _ordinary(path, False)
    if token is not None:
        return file_digest(path, token)[1]
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _profile_hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def validate_source_tree(workspace, pins, render_lab=False):
    for name in ('CMakeLists.txt', 'cmake/MagRetailTarget.cmake', 'cmake/MagWin32Posix.cmake',
                 'cmake/MagLinuxCompat.cmake', 'tools/prepare_inputs.py', 'tools/prepare_v212_install.py',
                 'tools/targets.py', 'tools/inventory.py', 'tools/lift.py', 'tools/provenance.py',
                 'tools/v212_spu_prepare.py', 'tools/v212_pace_prepare.py', 'tools/firmware_lift.py',
                 'tools/payload_override_hooks.py', 'tools/graphics_payload_hooks.py', 'cmake/MagNativeEdgeGeom.cmake',
                 'tools/v212_nonlocal_profile.py', MOVIE_TOOL.as_posix(), 'tools/frame_end_free_hooks.py',
                 'tools/v212_wide_hooks.py', 'src/v212_wide_view.h',
                 'src/v212_wide_view.cpp', 'src/v212_wide_window.cpp',
                 'tools/v212_fov_hooks.py', 'src/v212_field_of_view.cpp', 'src/v212_field_of_view.h',
                 'src/mag_field_of_view.h', 'src/mag_edge_smoothing.h',
                 'tools/anim_post_list_wait_hooks.py', 'src/mag_anim_post_list_wait.cpp',
                 # The base lift checks the render stages for a conflicting function pin.
                 RENDER_TOOL.as_posix(), *('tools/render_hooks/' + stage + '.py' for stage in
                                           ('configuration', 'shadow_view', 'update_loop', 'cohort')),
                 'tools/v212_launcher_profile.py', 'tools/v212_engine_profile.py',
                 INSTALL_PROFILE.as_posix(), PACE_PROFILE.as_posix(), 'profiles/retail-v2.12-nonlocal.json',
                 'profiles/retail-v2.12-nonlocal-config.json', 'profiles/retail-v2.12-spu-programs.json',
                 'profiles/retail-v2.12-launcher.json', 'profiles/retail-v2.12-engine-network.json',
                 MOVIE_PROFILE.as_posix(), COHERENT_PROFILE.as_posix(), 'tools/v212_ppu_coherent_reads.py',
                 *CONTROLS_TOOLS, 'profiles/retail-v1.0-firmware.json',
                 'profiles/retail-v1.0-engine-spu.json', 'src/v212_stubs.cpp', 'src/v212_pace.cpp',
                 *('src/' + name for name in MOVIE_SOURCES)):
        if not contained(workspace, name).is_file():
            raise InstallerError(f'2.12 native source tree is incomplete: missing {name}')
    for name in RENDER_SOURCES if render_lab else ():
        if not contained(workspace, name).is_file():
            raise InstallerError(f'2.12 render adapter lab source tree is incomplete: missing {name}')
    firmware = _json(workspace / 'profiles/retail-v1.0-firmware.json')
    if (firmware.get('lifter_repository') != pins['lifter-ppu']['path']
            or firmware.get('lifter_revision') != pins['lifter-ppu']['commit']):
        raise InstallerError('2.12 firmware recipe requires its reviewed framework lifter checkout')
    profile = _json(workspace / 'profiles/retail-v2.12-nonlocal.json')
    if (profile.get('configuration') != 'retail-v2.12-nonlocal-config.json'
            or profile.get('configuration_sha256') != _sha256(workspace / 'profiles/retail-v2.12-nonlocal-config.json')):
        raise InstallerError('2.12 engine nonlocal configuration identity mismatch')


def reviewed_identities(source):
    """Read the source-defined executable identities without importing kit code."""
    source = Path(source)
    try:
        tree = ast.parse((source / 'tools/targets.py').read_text(encoding='utf-8'))
        definitions = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
                       and isinstance(node.func, ast.Name) and node.func.id == 'RetailTarget'
                       and node.args and isinstance(node.args[0], ast.Constant) and node.args[0].value == TARGET]
        target, = definitions
        pairs = ast.literal_eval(target.args[2].args[0])
        executables = {name: pairs[name] for _, name, _, _ in IMAGES}
        if any(not isinstance(pair, tuple) or len(pair) != 2 for pair in executables.values()):
            raise ValueError('exact original and decrypted hashes required')
        pace_profile = _json(source / PACE_PROFILE)
        primary = pace_profile['variants']['libpace_g']
        if (pace_profile.get('target') != TARGET or pace_profile.get('lifter_role') != 'lifter-ppu-v212'
                or primary.get('guest_path') != '/' + (UPDATE_USRDIR / PACE_SOURCE).as_posix()
                or primary.get('runtime_path_proven') is not True):
            raise ValueError('reviewed primary PACE module unavailable')
        pace = {field: primary[field] for field in ('self_sha256', 'elf_sha256')}
        firmware_profile = _json(source / 'profiles/retail-v1.0-firmware.json')
        firmware = firmware_profile['images']
        identities = [value for pair in executables.values() for value in pair] + list(pace.values())
        identities += [row['sha256'] for row in firmware]
        if not firmware or any(re.fullmatch('[0-9a-f]{64}', value) is None for value in identities):
            raise ValueError('invalid reviewed SHA-256 identities')
    except (OSError, SyntaxError, ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
        raise InstallerError(f'2.12 native input identity metadata is malformed: {exc}') from exc
    return {'executables': executables, 'firmware': firmware, 'pace': pace}


def expected_installation_receipt(profile):
    """Mirror the offline assembler's portable receipt using the trusted input profile."""
    files = {}
    normalized = set()

    def add(name, entry):
        relative_path(name)
        size, digest = entry['size'], entry['sha256']
        if (name.casefold() in normalized or type(size) is not int or size <= 0
                or not isinstance(digest, str) or re.fullmatch('[0-9a-f]{64}', digest) is None):
            raise ValueError(f'Invalid or duplicate installation entry: {name}')
        normalized.add(name.casefold())
        files[name] = {'size': size, 'sha256': digest}

    try:
        if (profile['schema'] != 1 or profile['title_id'] != 'BCUS98110' or profile['app_version'] != '02.12'
                or not profile.get('content_level')):
            raise ValueError('installation target')
        for entry in profile['disc_files']:
            add('disc/' + entry['path'], entry)
        update = UPDATE_USRDIR.parent.as_posix() + '/'
        for entry in profile['update_files']:
            add(update + entry['path'], entry)
        for entry in profile['patches']:
            add((UPDATE_USRDIR / 'patches').as_posix() + '/' + entry['name'], entry)
        settings = next(entry for entry in profile['disc_files'] if entry['path'] == profile['settings_source'])
        add((UPDATE_USRDIR / 'game.psarc.sdat').as_posix(), settings)
    except (KeyError, TypeError, ValueError, StopIteration) as exc:
        raise InstallerError(f'The trusted 2.12 installation profile is incompatible: {exc}') from exc
    return {'schema': 1, 'status': 'offline_verified_installation_layout', 'title_id': 'BCUS98110',
            'app_version': '02.12', 'content_level': profile['content_level'],
            'profile_sha256': _profile_hash(profile), 'runtime_verified': False, 'native_v212_supported': False,
            'files': files}


def validate_installation_receipt(source, installation):
    """Bind the original data file set to the trusted source profile."""
    profile = _json(source / INSTALL_PROFILE)
    record = _json(installation / INSTALL_RECEIPT)
    if record != expected_installation_receipt(profile):
        raise InstallerError('The 2.12 installation receipt does not match the verified retail profile')
    return record


def verify_inputs(source, installation, config, token):
    from .native_build import _verify_hash, FIRMWARE_SOURCE_STEPS, FIRMWARE_KNOWN_RELEASES
    receipt = validate_installation_receipt(source, installation)
    reviewed = reviewed_identities(source)
    usrdir = installation / UPDATE_USRDIR
    for _, original, key, _ in IMAGES:
        source_hash, elf_hash = reviewed['executables'][original]
        _verify_hash(usrdir / original, source_hash, token)
        _verify_hash(config[key], elf_hash, token, decrypted=True,
                     advice=f'Decrypt the updated {original} from the verified 2.12 HDD update in RPCS3.')
    _verify_hash(usrdir / PACE_SOURCE, reviewed['pace']['self_sha256'], token)
    _verify_hash(config['pace_prx'], reviewed['pace']['elf_sha256'], token, decrypted=True,
                 advice='Decrypt the primary updated libpace_g.sprx in RPCS3. The alternate libpacePrx_g is a different module.')
    _verify_hash(config['firmware'], [image['sha256'] for image in reviewed['firmware']], token,
                 decrypted=True, advice=FIRMWARE_SOURCE_STEPS, known=FIRMWARE_KNOWN_RELEASES)
    return receipt


def validate_runtime_pin(git, runtime, env, probe):
    revision = runtime['revision']
    message = (f'The framework-pinned retail-v2.12 runtime ({revision}) lacks the typed '
               'loaded-library API required for original libpace_g. A reviewed 2.12 SDK pin is required.')
    try:
        header = probe([git, '-C', runtime['path'], 'show', revision + ':runtime/prx/prx_loader.h'], env)
    except InstallerError as exc:
        raise InstallerError(message) from exc
    if not re.search(r'^#define PRX_LOADED_EXPORT_LIMIT ', header, re.MULTILINE):
        raise InstallerError(message)


def stage_inputs(config, installation, workspace, token):
    from .native_build import _ordinary, link_or_copy
    files = validate_installation_receipt(workspace, installation)['files']
    for name, entry in files.items():
        token.check()
        path = _ordinary(contained(installation, name), False)
        size = entry['size']
        if path.stat().st_size != size or file_digest(path, token, size) != (size, entry['sha256']):
            raise InstallerError(f'2.12 installation file identity mismatch: {path}')
    staged = workspace / INSTALL
    staged.mkdir(parents=True)
    counts = {'linked': 0, 'copied': 0}
    usrdir = workspace / LOCAL_USRDIR
    for source, dest in (
            *((installation / name, staged / name) for name in (*files, INSTALL_RECEIPT)),
            *((staged / UPDATE_USRDIR / original, usrdir / original) for _, original, _, _ in IMAGES),
            *((Path(config[key]), usrdir / elf) for _, _, key, elf in IMAGES),
            (staged / UPDATE_USRDIR / PACE_SOURCE, usrdir / PACE_SOURCE),
            (Path(config['pace_prx']), usrdir / PACE_DECRYPTED),
            (Path(config['firmware']), workspace / 'local/firmware/libsre.prx')):
        counts['linked' if link_or_copy(source, dest, token) else 'copied'] += 1
    return counts


def shader_warm_inputs(workspace):
    """MagShaderWarm's game arguments (docs/shader-warm.md): the staged disc's archives, the HDD
    patch archives over them in the trusted profile's dependency order (a later archive's member
    wins, as in the game), and the 2.12 set, whose manifest keeps a v1.0 warm-up from pruning its
    names in a shared cache folder."""
    profile = _json(workspace / INSTALL_PROFILE)
    installation = workspace / INSTALL
    try:
        names = [entry['name'] for entry in profile['patches']]
        for name in names:
            relative_path(name)
    except (KeyError, TypeError, ValueError) as exc:
        raise InstallerError(f'The trusted 2.12 installation profile lists no usable patch archives: {exc}') from exc
    if not names:
        raise InstallerError('The trusted 2.12 installation profile lists no patch archives')
    arguments = ['--game', str(contained(installation, 'disc/PS3_GAME')), '--set', TARGET]
    for name in names:
        arguments += ['--overlay', str(contained(installation, (UPDATE_USRDIR / 'patches' / name).as_posix()))]
    return arguments


def build_stages(config, workspace, sdk, script, command, cmake_options):
    validate_options(config)
    generated = workspace / GENERATED
    spu = generated / 'spu-original'
    pace = generated / 'pace-native'
    firmware = generated / 'firmware'
    usrdir = workspace / LOCAL_USRDIR
    installation = workspace / INSTALL
    script('prepare-inputs', 'prepare_inputs.py', '--target', TARGET, '--source-root',
           installation / UPDATE_USRDIR, '--local-root', usrdir, '--installation', installation)
    script('inventory', 'inventory.py', '--target', TARGET, '--sdk', sdk['lifter-spu'])
    for name, image in (('launcher', 'EBOOT'), ('engine', 'mage_g')):
        # tools/lift.py applies the source-qualified movie capture for this target and engine.
        extra = ('--nonlocal-profile', workspace / 'profiles/retail-v2.12-nonlocal.json',
                 '--coherent-reads-profile', workspace / COHERENT_PROFILE) if name == 'engine' else ()
        script('lift-' + name, 'lift.py', '--target', TARGET, '--image', image,
               '--sdk', sdk['lifter-ppu-v212'], '--output', generated / image, *extra)
    controls = config.get('game_controls')
    if controls:
        script('prepare-controls-hooks', CONTROLS_TOOL.name, '--base', generated / 'mage_g',
               '--output', controls_directory(workspace))
    lab = config.get(RENDER_LAB)
    if lab:
        # Lab only: the render adapter's observer hooks, candidate seams included, on the engine lift
        # (after the controls stage when it is on). The engine is built from this copy.
        script('prepare-render-hooks', RENDER_TOOL.name, '--base', render_base(workspace, config),
               '--output', lift_directory(workspace, 'mage_g', config), '--candidate-seams',
               *(argument for stage in RENDER_STAGES for argument in ('--stage', stage)))
    lift = spu_lift_option(config.get('v212_spu_lift')) or DEFAULT_SPU_LIFT
    script('original-spu', 'v212_spu_prepare.py', '--sdk', sdk[LINK_RUNTIME_ROLE], '--output', spu,
           '--lift-options', lift)
    # The payload-override seam in the prepared policy, for the engine's native Edge geometry
    # job (docs/native-edgegeom.md). Unregistered, it leaves every job lifted.
    script('native-edgegeom', 'payload_override_hooks.py', '--directory', spu)
    script('pace', 'v212_pace_prepare.py', '--source', usrdir / PACE_DECRYPTED,
           '--variant', 'libpace_g', '--sdk', sdk['lifter-ppu-v212'], '--output', pace)
    script('firmware', 'firmware_lift.py', '--output', firmware)
    if lab:
        # The frontend's locked third-party crates, fetched once; CMake's cargo build runs offline.
        command('fetch-render-crates', lab['cargo'], 'fetch', '--manifest-path',
                workspace / RENDER_LINK_CRATE / 'Cargo.toml', '--locked')
    common, cmake_path = cmake_options(config, sdk[LINK_RUNTIME_ROLE], firmware)
    common += ['-DMAG_RETAIL_TARGET=' + TARGET, '-DMAG_V212_EXPERIMENTAL_BUILD=ON',
               '-DSPU_DIR=' + cmake_path(spu), '-DMAG_V212_PACE_DIR=' + cmake_path(pace)]
    launcher = [arg for arg in common if not arg.startswith(('-DPS3RECOMP_FFMPEG_', '-DPS3RECOMP_SAIL_FFMPEG='))]
    launcher.append('-DPS3RECOMP_SAIL_FFMPEG=OFF')
    cmake = config['cmake']
    for name, image, build, options in (('launcher', 'EBOOT', 'build', launcher),
                                        ('engine', 'mage_g', 'build-engine', common)):
        extra = (['-DMAG_GAME_CONTROLS=ON', '-DMAG_INPUT_RUST=ON',
                  '-DMAG_INPUT_CARGO=' + cmake_path(controls['cargo']),
                  '-DMAG_INPUT_RUSTC=' + cmake_path(controls['rustc'])] if name == 'engine' and controls else [])
        # On by default once linked, as on v1.0; MAG_NATIVE_EDGEGEOM=0 restores the lifted job.
        extra += ['-DMAG_NATIVE_EDGEGEOM=ON'] if name == 'engine' else []
        # Lab only: the Windows frontend's Vulkan headers are the runtime's (PS3RECOMP_VULKAN_INCLUDE_DIR,
        # from the managed prefix, which validate_render_lab requires there).
        extra += [*RENDER_CMAKE, '-DMAG_RENDER_CARGO=' + cmake_path(lab['cargo']),
                  '-DMAG_RENDER_RUSTC=' + cmake_path(lab['rustc'])] if name == 'engine' and lab else []
        command('configure-' + name, cmake, '-S', workspace, '-B', workspace / build, *options,
                '-DMAG_IMAGE=' + image, '-DRECOMP_DIR=' + cmake_path(lift_directory(workspace, image, config)), *extra)
        command('build-' + name, cmake, '--build', workspace / build, '--target', 'MagRecomp',
                '--parallel', config.get('jobs', 2))


def cache_namespace(workspace):
    return TARGET + '-' + _sha256(workspace / INSTALL_PROFILE) + '-' + _sha256(workspace / 'profiles/framework.json')


def validate_movie_review(workspace, lift, elf_hash, lifter):
    # The source lifter and CMake already check exact original function bodies and generated instrumentation.
    # At package/build boundaries, also bind their resulting receipt to this workspace's checked-in review.
    profile = workspace / MOVIE_PROFILE
    expected = _json(profile)
    if (expected.get('target') != TARGET or expected.get('image') != 'mage_g'
            or expected.get('elf_sha256') != elf_hash or expected.get('lifter_revision') != lifter
            or expected.get('lifter_role') != 'lifter-ppu-v212'):
        raise InstallerError('2.12 movie picture profile does not match the selected engine and lifter')
    expected.update(profile_sha256=_sha256(profile), tool_sha256=_sha256(workspace / MOVIE_TOOL),
                    native_sources_sha256={name: _sha256(workspace / 'src' / name) for name in MOVIE_SOURCES})
    if lift.get(MOVIE_REVIEW) != expected:
        raise InstallerError('2.12 engine lift is missing the exact source-bound movie picture review')


def _literals(path, names):
    """A kit tool's literal module-level tables and literal-returning functions, read without running it."""
    table = {}
    for node in ast.parse(path.read_text(encoding='utf-8')).body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name) and node.targets[0].id in names):
            table[node.targets[0].id] = ast.literal_eval(node.value)
        elif isinstance(node, ast.FunctionDef) and node.name in names:
            returned, = [item for item in node.body if isinstance(item, ast.Return)]
            table[node.name] = ast.literal_eval(returned.value)
    return table


def _input_identity(workspace, relative):
    """A receipt extension's identity, as tools/provenance.py records it: a file's SHA-256 or a directory's files."""
    path = contained(workspace, relative)
    return ({'files': {p.relative_to(path).as_posix(): _sha256(p) for p in sorted(path.rglob('*')) if p.is_file()}}
            if path.is_dir() else {'sha256': _sha256(path)})


def _render_extensions(record):
    return sorted(name for name in record.get('extensions', {}) if name.startswith(RENDER_RECEIPT_PREFIXES))


def _validate_render_review(workspace, record, lift, config):
    """The lab engine lift is exactly tools/v212_render_hooks.py's preparation of the recipe's base lift.

    Mirrors that tool's validate_record identity (schema, target, engine and lifter) and its
    review_record shape from the kit tool's literal tables, without importing it. Returns the base
    lift and the hook tool files the review hashes."""
    base_path = render_base(workspace, config) / 'provenance.json'
    base = _json(base_path)
    try:
        table = _literals(workspace / RENDER_TOOL,
                          {'SCHEMA_VERSION', 'TARGET', 'ELF_SHA256', 'LIFTER_REVISION', 'KEY', 'tool_files'})
        review = lift[RENDER_REVIEW]
        if (table['KEY'] != RENDER_REVIEW or table['TARGET'] != TARGET or table['ELF_SHA256'] != record['elf_sha256']
                or table['LIFTER_REVISION'] != lift.get('sdk_revision')):
            raise ValueError('render hook engine/lifter identity')
        carried = {key: value for key, value in lift.items() if key not in ('outputs', RENDER_REVIEW)}
        if RENDER_REVIEW in base or carried != {key: value for key, value in base.items() if key != 'outputs'}:
            raise ValueError('render lift is not prepared from the recipe base lift')
        outputs, original = lift['outputs'], base['outputs']
        changed = sorted(name for name in outputs if outputs[name] != original.get(name))
        if set(outputs) != set(original) or not changed:
            raise ValueError('render changed output identities')
        stages = list(RENDER_STAGES)
        candidates = review['candidate_seams']
        for name in ('functions', 'dependencies'):
            if set(review[name]) != set(stages) or any(
                    not isinstance(rows, list) or any(re.fullmatch('[0-9A-F]{8}', str(row)) is None for row in rows)
                    for rows in review[name].values()):
                raise ValueError('render hook ' + name)
        # A lab build installs the candidate seams (--candidate-seams); the record names each one.
        if (not isinstance(candidates, dict) or not candidates or not set(candidates) <= set(stages)
                or any(not isinstance(rows, list) or not rows or any(not isinstance(row, str) for row in rows)
                       for rows in candidates.values())):
            raise ValueError('render hook candidate seams')
        tools = table['tool_files']
        if not isinstance(tools, list) or RENDER_TOOL.as_posix() not in tools:
            raise ValueError('render hook tool set')
        expected = {'schema_version': table['SCHEMA_VERSION'], 'stages': stages, 'target': TARGET,
                    'elf_sha256': table['ELF_SHA256'], 'lifter_revision': table['LIFTER_REVISION'],
                    'base_provenance_sha256': _sha256(base_path),
                    'tools': {name: _sha256(contained(workspace, name)) for name in tools},
                    'functions': review['functions'], 'dependencies': review['dependencies'],
                    'candidate_seams': candidates,
                    'base_hooks': [CONTROLS_REVIEW] if config.get('game_controls') else [],
                    'changed_outputs': changed,
                    'meaning': 'Guarded observer hooks only; removing them restores every original body'}
        if review != expected:
            raise ValueError('render hook review')
    except (OSError, SyntaxError, ValueError, TypeError, KeyError, AttributeError) as exc:
        raise InstallerError(f'The 2.12 lab engine render hook review is missing, stale or foreign: {exc}') from exc
    return base, tools


def _validate_render_capability(workspace, record, tools):
    """The lab engine's receipt names exactly the frontend and adapter inputs this kit holds."""
    extensions = record.get('extensions', {})
    expected = {name: _input_identity(workspace, relative) for name, relative in RENDER_RECEIPT.items()}
    expected.update({'render-adapter-hooks-' + Path(name).stem: _input_identity(workspace, name) for name in tools})
    found = {name: extensions[name] for name in _render_extensions(record) if name != 'rust-render-library'}
    if found != expected:
        stale = sorted(name for name in set(found) | set(expected) if found.get(name) != expected.get(name))
        raise InstallerError('The 2.12 lab engine render source capability is missing or stale: ' + ', '.join(stale))
    library = extensions.get('rust-render-library', {})
    if not isinstance(library, dict) or re.fullmatch('[0-9a-f]{64}', str(library.get('sha256', ''))) is None:
        raise InstallerError('The 2.12 lab engine render capability lacks its built Rust library identity')


def validate_recipe_receipt(workspace, record, config):
    """Bind a build/package to the selected engine recipe without importing kit code."""
    controls = bool(config.get('game_controls'))
    options = config.get('build_options', {})
    if 'game_controls' in options and options['game_controls'] != controls:
        raise InstallerError('2.12 controls build option does not match the managed controls toolchain')
    lab = validate_render_lab(config)
    lift = record.get('lift_provenance', {})
    if record.get('image_name') == 'EBOOT':
        if (CONTROLS_REVIEW in lift or RENDER_REVIEW in lift or 'v212_ppu_coherent_reads' in lift
                or _render_extensions(record)):
            raise InstallerError('The 2.12 launcher cannot carry engine controls, render or coherent-read hooks')
        return
    selected = lift_directory(workspace, 'mage_g', config)
    if lift != _json(selected / 'provenance.json'):
        raise InstallerError('The 2.12 receipt does not match the selected engine lift')
    profile = workspace / COHERENT_PROFILE
    expected = _json(profile)
    if (expected.get('target') != TARGET or expected.get('image') != 'mage_g'
            or expected.get('elf_sha256') != record.get('elf_sha256')
            or expected.get('lifter_revision') != lift.get('sdk_revision')):
        raise InstallerError('The 2.12 coherent-read profile does not match the engine and lifter')
    expected.update(profile_sha256=_sha256(profile),
                    tool_sha256=_sha256(workspace / 'tools/v212_ppu_coherent_reads.py'))
    if lift.get('v212_ppu_coherent_reads') != expected:
        raise InstallerError('The 2.12 engine requires the exact source-bound coherent-read review')
    capability = {'semantic_component_revision': expected['semantic_component_revision'],
                  'source_pr': expected['semantic_component_source_pr'],
                  'source_sha256': expected['sdk_semantic_sources_sha256'], 'runtime_accepted': False}
    if record.get('ppu_coherent_reads_runtime') != capability:
        raise InstallerError('The 2.12 coherent-read runtime receipt does not match its source review')
    outputs = lift.get('outputs')
    if not isinstance(outputs, dict) or not outputs:
        raise InstallerError('The selected 2.12 engine lift has no generated output identities')
    for name, digest in outputs.items():
        if Path(name).name != name or _sha256(contained(selected, name)) != digest:
            raise InstallerError('The selected 2.12 engine lift output changed: ' + name)
    if lab:
        # The controls review below applies to the lift the render hooks were prepared on.
        lift, tools = _validate_render_review(workspace, record, lift, config)
        outputs = lift['outputs']
        _validate_render_capability(workspace, record, tools)
    elif RENDER_REVIEW in lift or _render_extensions(record):
        raise InstallerError('The 2.12 recipe without the render adapter lab cannot use a render adapter engine')
    if not controls:
        if CONTROLS_REVIEW in lift or 'game-controls-build' in record.get('extensions', {}):
            raise InstallerError('The 2.12 controls-disabled recipe cannot use a controls engine')
        return
    # Read only literal identity tables. Importing a hook tool from the selected kit would execute it.
    try:
        table = _literals(workspace / CONTROLS_TOOL,
                          {'SCHEMA_VERSION', 'TARGET', 'ELF_SHA256', 'LIFTER_REVISION', 'NAME', 'PINS', 'DEPENDENCIES'})
        if (table['TARGET'] != TARGET or table['ELF_SHA256'] != record['elf_sha256']
                or table['LIFTER_REVISION'] != lift.get('sdk_revision')):
            raise ValueError('controls engine/lifter identity')
        base_path = workspace / GENERATED / 'mage_g/provenance.json'
        base = _json(base_path)
        changed = sorted(name for name in outputs if outputs[name] != base.get('outputs', {}).get(name))
        if set(outputs) != set(base.get('outputs', {})) or changed != sorted({pin['file'] for pin in table['PINS'].values()}):
            raise ValueError('controls changed output identities')
        expected = {'schema_version': table['SCHEMA_VERSION'], 'target': TARGET, 'elf_sha256': table['ELF_SHA256'],
                    'lifter_revision': table['LIFTER_REVISION'], 'stages': [table['NAME']],
                    'base_provenance_sha256': _sha256(base_path),
                    'tools': {name: _sha256(workspace / name) for name in CONTROLS_TOOLS},
                    'functions': {table['NAME']: sorted(table['PINS'])},
                    'dependencies': {table['NAME']: sorted(table['DEPENDENCIES'])},
                    'changed_outputs': changed,
                    'meaning': 'Guarded observer hooks only; removing them restores every original body'}
        if lift.get(CONTROLS_REVIEW) != expected:
            raise ValueError('controls hook review')
    except (OSError, SyntaxError, ValueError, TypeError, KeyError, AttributeError) as exc:
        raise InstallerError(f'The 2.12 engine controls review is missing, stale or foreign: {exc}') from exc
    extensions = record.get('extensions', {})
    for name, relative in (
            ('game-controls-sources', 'src/game_controls'), ('game-controls-build', 'cmake/MagControls.cmake'),
            ('rust-input-sources', 'crates/mag-input/src'), ('rust-input-manifest', 'crates/mag-input/Cargo.toml'),
            ('rust-input-lock', 'crates/mag-input/Cargo.lock'), ('rust-input-toolchain', 'rust-toolchain.toml'),
            ('rust-input-build', 'cmake/MagInput.cmake')):
        if extensions.get(name) != _input_identity(workspace, relative):
            raise InstallerError('The 2.12 controls source capability is missing or stale: ' + name)
    library = extensions.get('rust-input-library', {})
    if not isinstance(library, dict) or re.fullmatch('[0-9a-f]{64}', str(library.get('sha256', ''))) is None:
        raise InstallerError('The 2.12 controls capability lacks its built Rust input library identity')


def validate_receipts(workspace, runtime_revision, binary_file, token=None, config=None):
    from .native_build import _verify_hash
    from .native_recipe import framework_pins
    profile_path = workspace / f'profiles/{TARGET}.json'
    manifest = _json(profile_path)
    installation = workspace / INSTALL
    binding = manifest.get('installation')
    if (manifest.get('target') != TARGET or manifest.get('title_id') != 'BCUS98110'
            or manifest.get('app_version') != '02.12' or not isinstance(binding, dict)
            or binding.get('root') != str(installation.resolve())
            or binding.get('receipt_sha256') != _sha256(installation / INSTALL_RECEIPT)):
        raise InstallerError('The 2.12 machine profile is missing its verified installation binding')
    validate_installation_receipt(workspace, installation)
    pins = framework_pins(workspace, TARGET)
    if runtime_revision != pins[LINK_RUNTIME_ROLE]['commit']:
        raise InstallerError('The 2.12 native receipts require the framework-pinned runtime revision')
    reviewed = reviewed_identities(workspace)
    generated = workspace / GENERATED
    spu = _json(generated / 'spu-original/provenance.json')
    pace = _json(generated / 'pace-native/provenance.json')
    firmware = _json(generated / 'firmware/provenance.json')
    framework_hash = _sha256(workspace / 'profiles/framework.json')
    lifter = pins['lifter-ppu-v212']['commit']
    if (spu.get('target') != TARGET or spu.get('sdk_revision') != pins[LINK_RUNTIME_ROLE]['commit']
            or spu.get('profile_sha256') != _sha256(profile_path)
            or spu.get('framework_sha256') != framework_hash or spu.get('executed_todo_policy') != 'halt'
            or spu.get('status') != 'complete' or spu.get('not_runtime_verified') is not True
            or pace.get('target') != TARGET or pace.get('variant') != 'libpace_g'
            or pace.get('elf_sha256') != reviewed['pace']['elf_sha256']
            or pace.get('profile_sha256') != _sha256(workspace / PACE_PROFILE)
            or pace.get('framework_sha256') != framework_hash or pace.get('sdk_revision') != lifter
            or pace.get('lifter_role') != 'lifter-ppu-v212' or pace.get('status') != 'complete'
            or firmware.get('status') != 'complete' or firmware.get('image') not in reviewed['firmware']):
        raise InstallerError('2.12 native module receipts do not match the selected content and toolkit')
    images = manifest.get('images')
    if not isinstance(images, dict) or set(images) != {row[0] for row in IMAGES}:
        raise InstallerError('The 2.12 machine profile must contain both target images')
    results = []
    for (image, original, _, decrypted), name in zip(IMAGES, ('build', 'build-engine'), strict=True):
        binary = workspace / name / binary_file
        receipt = binary.with_suffix('.receipt.json')
        record = _json(receipt)
        expected = images[image]
        elf = workspace / LOCAL_USRDIR / decrypted
        original_hash, elf_hash = reviewed['executables'][original]
        lift = _json(lift_directory(workspace, image, config) / 'provenance.json')
        expected_fields = {'target': TARGET, 'image_name': image, 'binary_sha256': _sha256(binary, token),
                           'sdk_revision': runtime_revision, 'sdk_role': LINK_RUNTIME_ROLE,
                           'elf_sha256': elf_hash, 'lift_provenance': lift,
                           'spu_provenance': spu, 'pace_provenance': pace, 'firmware_provenance': firmware}
        framework = record.get('framework')
        if (not isinstance(expected, dict) or expected.get('elf') != str(elf)
                or expected.get('elf_sha256') != elf_hash or expected.get('source_sha256') != original_hash
                or not isinstance(framework, dict) or framework.get('sha256') != framework_hash
                or record.get('experimental') is not True or record.get('not_runtime_verified') is not True
                or (record.get('movie_playback') is True) != (image == 'mage_g')
                or 'runtime_candidate' in record or lift.get('target') != TARGET
                or lift.get('elf_sha256') != elf_hash or lift.get('lifter_role') != 'lifter-ppu-v212'
                or lift.get('sdk_revision') != lifter or lift.get('analysis_sdk_revision') != pins['lifter-spu']['commit']
                or lift.get('status') != 'complete'
                or any(record.get(key) != value for key, value in expected_fields.items())):
            raise InstallerError(f'2.12 native output receipt is missing or mismatched: {receipt}')
        if image == 'mage_g':
            validate_movie_review(workspace, lift, elf_hash, lifter)
        validate_recipe_receipt(workspace, record, config or {})
        _verify_hash(elf, elf_hash, token)
        results.append(str(binary))
    return results
