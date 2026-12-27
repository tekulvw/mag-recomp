"""The BUILDING.md recipe as explicit commands: prepare, inventory, lift, build.

The four ps3recomp checkouts are the roles pinned in profiles/framework.json;
each is cloned to its pinned repository-relative path inside the private
workspace, where the profiles and tools expect it. The caller checks host,
Python, SDK cleanliness/revisions and the toolchain before running anything.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re

from .model import InstallerError
from .safety import contained
from . import native_v212

# Roles of the ps3recomp table in profiles/framework.json.
ROLES = ('runtime', 'lifter-spu', 'lifter-ppu', 'spu-programs')
_REQUIRED = {'schema_version', 'source_tree', 'eboot_elf', 'engine_elf',
             'firmware', 'python', 'cmake', 'ninja', 'git', 'sdks'}
# ffmpeg: required on macOS/Linux. msvc/linux_toolchain: host compiler records.
# sdl2: Windows only, the pinned prebuilt's CMake package, DLL and licence (controller input).
# game_controls: opt-in keyboard and mouse controls (docs/native-controls.md), with the
# pinned Rust toolchain's cargo and rustc executables (not rustup proxies).
# build_cache: the per-user build cache folder, ccache's base_dir and (optionally) the pinned ccache (build_cache.py,
# compile_cache.py and lift_cache.py).
# opus: the install prefix of the pinned Opus a voice build (-DMAG_VOICE=ON, docs/voice-chat.md) links.
# build_options: what packaging records in the app's runtime.json (voice, game_controls, x86_level, and on
# 2.12 an explicit v212_spu_lift), so
# an in-place update keeps the options the app was built with; the build itself ignores it.
# v212_render_adapter_lab (retail 2.12 only): lab-only render adapter engine (docs/render-frontend/retail-v2.12.md,
# "Lab build"), with the pinned Rust toolchain's cargo and rustc, and build_options.v212_render_adapter_lab true.
_OPTIONAL = {'jobs', 'cmake_args', 'native_graphics', 'managed_prefix', 'ffmpeg', 'sdl2', 'msvc', 'host', 'linux_toolchain',
             'game_controls', 'build_cache', 'opus', 'build_options'}


def is_windows(config):
    return 'msvc' in config


def config_host(config):
    """The host a configuration builds for: Windows has msvc, Linux names itself."""
    if is_windows(config):
        return 'windows-x86_64'
    return config.get('host') or 'macos-arm64'


# SDK lifter options for the streamed job modules, per host. --promote-regs keeps
# SPU registers in C locals between sync points: Training flips +6.8% on Windows
# x86-64, +1.4% on macOS arm64 (no regression in 6 alternating rounds).
# --inline-channels lets the lifted code perform the MFC parameter latches and
# the latched status reads itself, without the runtime call and its register
# sync, when PS3RECOMP_SPU_CHANNEL_INLINE=1 is set (src/mag_runtime_defaults.h);
# with the switch unset the lifted code calls the runtime as before.
STREAMED_JOB_LIFTER_ARGS = {
    'windows-x86_64': ('--promote-regs', '--inline-channels'),
    'linux-x86_64': ('--promote-regs', '--inline-channels'),
    'macos-arm64': ('--promote-regs', '--inline-channels'),
}


def _object(value, required, optional, label):
    if not isinstance(value, dict) or set(value) - required - optional or required - set(value):
        raise InstallerError(f'{label} requires {", ".join(sorted(required))}; unknown fields are unsupported')


def _path(value, base, label, directory=False, executable=False, dependency=False, keep_name=False):
    if not isinstance(value, str) or not value or '\x00' in value:
        raise InstallerError(f'{label} must name an existing local path')
    path = Path(value).expanduser()
    if not path.is_absolute(): path = base / path
    path = path.absolute()
    if (path.is_symlink() and not (executable or dependency)) or not (path.is_dir() if directory else path.is_file()):
        raise InstallerError(f'{label} must name an existing ordinary {"directory" if directory else "file"}: {path}')
    if executable and not os.access(path, os.X_OK):
        raise InstallerError(f'{label} must be executable: {path}')
    # A compiler driver picks its language from the name it is run as: Ubuntu's
    # /usr/bin/clang++ resolves to llvm-18/bin/clang, a C driver that links without
    # the C++ runtime defaults (libstdc++, libm). Keep such paths unresolved.
    return str(path) if keep_name else str(path.resolve())


def load_config(path):
    """Load strict local configuration; resolve relative paths beside the file.

    ffmpeg explicitly supplies include plus avcodec/avformat/avutil/swscale paths.
    SDK revisions are checked against profiles/framework.json by preflight.
    This performs no execution.
    """
    path = Path(path).absolute()
    try: raw = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc: raise InstallerError(f'Cannot read native build configuration: {path}') from exc
    if not isinstance(raw, dict):
        raise InstallerError('Native build configuration (including ffmpeg) must be a JSON object')
    target = raw.get('retail_target', native_v212.DEFAULT_TARGET)
    roles = sdk_roles(target)
    target_required = {'installation', 'pace_prx', 'retail_target'} if target == native_v212.TARGET else {'disc_root'}
    _object(raw, _REQUIRED | target_required, _OPTIONAL | {'retail_target'} |
            ({'dlc', 'package_folder', 'v212_spu_lift', native_v212.RENDER_LAB} if target == native_v212.TARGET else set()),
            'Native build configuration (including ffmpeg)')
    if target == native_v212.TARGET:
        native_v212.validate_options(raw)
    if type(raw['schema_version']) is not int or raw['schema_version'] != 1:
        raise InstallerError('Native build configuration schema_version must be 1')
    result = dict(raw)
    if raw.get('host') not in (None, 'macos-arm64', 'windows-x86_64', 'linux-x86_64'):
        raise InstallerError('Unsupported native configuration host')
    if raw.get('host') == 'linux-x86_64':
        if 'msvc' in raw or 'linux_toolchain' not in raw:
            raise InstallerError('Linux configuration requires linux_toolchain')
        _object(raw['linux_toolchain'], {'cc', 'cxx'}, set(), 'linux_toolchain')
        result['linux_toolchain'] = {key: _path(raw['linux_toolchain'][key], path.parent, 'linux_toolchain.' + key, executable=True, keep_name=True) for key in ('cc', 'cxx')}
    elif 'linux_toolchain' in raw:
        raise InstallerError('linux_toolchain requires host=linux-x86_64')
    for key in ('source_tree', 'installation' if target == native_v212.TARGET else 'disc_root'):
        result[key] = _path(raw[key], path.parent, key, directory=True)
    if 'package_folder' in raw:
        result['package_folder'] = _path(raw['package_folder'], path.parent, 'package_folder', directory=True)
    if 'dlc' in raw:
        from .native_dlc import PACKS
        if not isinstance(raw['dlc'], dict) or not raw['dlc'] or set(raw['dlc']) - PACKS.keys():
            raise InstallerError('dlc must select local interdiction and/or escalation extracted directories')
        result['dlc'] = {key: _path(value, path.parent, 'dlc.' + key, directory=True)
                         for key, value in raw['dlc'].items()}
    for key in ('eboot_elf', 'engine_elf', 'firmware') + (('pace_prx',) if target == native_v212.TARGET else ()):
        result[key] = _path(raw[key], path.parent, key)
    for key in ('python', 'cmake', 'ninja', 'git'):
        result[key] = _path(raw[key], path.parent, key, executable=True)
    _object(raw['sdks'], set(roles), set(), 'sdks')
    result['sdks'] = {}
    for role in roles:
        sdk = raw['sdks'][role]
        _object(sdk, {'path', 'revision'}, set(), f'sdks.{role}')
        revision = sdk['revision']
        if not isinstance(revision, str) or re.fullmatch('[0-9a-f]{40}', revision) is None:
            raise InstallerError(f'sdks.{role}.revision must be an exact lowercase 40-character Git SHA')
        result['sdks'][role] = {'path': _path(sdk['path'], path.parent, f'sdks.{role}.path', directory=True),
                                'revision': revision}
    if 'msvc' in raw:
        _object(raw['msvc'], {'vcvars', 'clang_cl'}, {'installation', 'version', 'product'}, 'msvc')
        result['msvc'] = {**raw['msvc'],
                          'vcvars': _path(raw['msvc']['vcvars'], path.parent, 'msvc.vcvars'),
                          'clang_cl': _path(raw['msvc']['clang_cl'], path.parent, 'msvc.clang_cl', executable=True)}
    elif 'ffmpeg' not in raw:
        raise InstallerError('Native build configuration requires ffmpeg on macOS and Linux')
    if 'ffmpeg' in raw:   # optional on Windows: the movie decoder, from the pinned prebuilt
        fields = {'include', 'avcodec', 'avformat', 'avutil', 'swscale'}
        _object(raw['ffmpeg'], fields, set(), 'ffmpeg')
        result['ffmpeg'] = {key: _path(raw['ffmpeg'][key], path.parent, f'ffmpeg.{key}', directory=key == 'include', dependency=True) for key in fields}
    if 'sdl2' in raw:   # Windows: controller input, from the pinned prebuilt
        if 'msvc' not in raw: raise InstallerError('sdl2 requires a Windows (msvc) configuration')
        fields = {'cmake_dir', 'dll', 'license'}
        _object(raw['sdl2'], fields, set(), 'sdl2')
        result['sdl2'] = {key: _path(raw['sdl2'][key], path.parent, f'sdl2.{key}', directory=key == 'cmake_dir', dependency=True) for key in fields}
    from .build_jobs import MIN_JOBS, MAX_JOBS
    jobs = raw.get('jobs', 2)
    if type(jobs) is not int or not MIN_JOBS <= jobs <= MAX_JOBS:
        raise InstallerError(f'jobs must be an integer from {MIN_JOBS} to {MAX_JOBS}')
    result['jobs'] = jobs
    if type(raw.get('native_graphics', False)) is not bool or raw.get('native_graphics', False):
        raise InstallerError('native_graphics must be false')
    result['native_graphics'] = False
    arguments = raw.get('cmake_args', [])
    # Arbitrary CMake -D options can inject executable hooks/toolchains or defeat
    # provenance. Keep this optional tuning surface deliberately narrow.
    if not isinstance(arguments, list) or any(not isinstance(a, str) or re.fullmatch(
            r'-D(?:MAG_GENERATED_PPU_OPT=[012]|MAG_X86_LEVEL=(?:auto|v4|v3|baseline)|MAG_VOICE=(?:ON|OFF)'
            r'|MAG_V212_POOL_CENSUS=(?:ON|OFF)|MAG_SOURCE_REVISION=[0-9a-f]{40}'
            r'|CMAKE_OSX_DEPLOYMENT_TARGET=[0-9]+(?:\.[0-9]+){0,2})', a) is None for a in arguments):
        raise InstallerError('cmake_args supports only MAG_GENERATED_PPU_OPT=0|1|2, MAG_X86_LEVEL=auto|v4|v3|baseline, '
                             'MAG_VOICE=ON|OFF, MAG_V212_POOL_CENSUS=ON|OFF, MAG_SOURCE_REVISION=<commit> and numeric CMAKE_OSX_DEPLOYMENT_TARGET')
    result['cmake_args'] = list(arguments)
    if 'opus' in raw:   # the Opus a voice build links (MAG_OPUS_ROOT); without it CMake searches the system
        _object(raw['opus'], {'root'}, set(), 'opus')
        result['opus'] = {'root': _path(raw['opus']['root'], path.parent, 'opus.root', directory=True)}
    if raw.get('managed_prefix'):
        result['managed_prefix'] = _path(raw['managed_prefix'], path.parent, 'managed_prefix', directory=True)
    if 'build_options' in raw:
        _object(raw['build_options'], set(), {'voice', 'game_controls', 'x86_level', 'v212_spu_lift',
                                              native_v212.RENDER_LAB}, 'build_options')
        options = raw['build_options']
        if native_v212.RENDER_LAB in options and target != native_v212.TARGET:
            raise InstallerError('The render adapter lab build applies only to retail-v2.12')
        if 'v212_spu_lift' in options:
            if target != native_v212.TARGET or options['v212_spu_lift'] is None:
                raise InstallerError('build_options holds an unsupported value')
            native_v212.spu_lift_option(options['v212_spu_lift'])
        if any(key in options and type(options[key]) is not bool for key in ('voice', 'game_controls', native_v212.RENDER_LAB)) or \
                options.get('x86_level') not in (None, 'auto', 'v4', 'v3', 'baseline'):
            raise InstallerError('build_options holds an unsupported value')
    if 'build_cache' in raw:
        _object(raw['build_cache'], {'root', 'base_dir'}, {'ccache'}, 'build_cache')
        result['build_cache'] = {'root': _path(raw['build_cache']['root'], path.parent, 'build_cache.root', directory=True),
                                 'base_dir': _path(raw['build_cache']['base_dir'], path.parent, 'build_cache.base_dir', directory=True)}
        if 'ccache' in raw['build_cache']:   # the compile cache, where supported (compile_cache.SUPPORTED_HOSTS)
            result['build_cache']['ccache'] = _path(raw['build_cache']['ccache'], path.parent, 'build_cache.ccache', executable=True)
    if 'game_controls' in raw:
        _object(raw['game_controls'], {'cargo', 'rustc'}, set(), 'game_controls')
        result['game_controls'] = {key: _path(raw['game_controls'][key], path.parent, 'game_controls.' + key, executable=True)
                                   for key in ('cargo', 'rustc')}
    if native_v212.RENDER_LAB in raw:
        label = native_v212.RENDER_LAB
        _object(raw[label], {'cargo', 'rustc'}, set(), label)
        result[label] = {key: _path(raw[label][key], path.parent, label + '.' + key, executable=True)
                         for key in ('cargo', 'rustc')}
    return result



def x86_level_override(environ, host):
    """The cmake_args of a MAG_X86_LEVEL troubleshooting override; [] when it is unset.

    Player builds pass nothing: CMake's default (auto) uses x86-64-v4 or v3 when the build CPU has it.
    Setting MAG_X86_LEVEL=baseline (or v3, v4 or auto) in the installer's environment forces a level
    on Windows and Linux. The build environment itself never inherits MAG_* variables.
    """
    value = environ.get('MAG_X86_LEVEL', '')
    if not value:
        return []
    if host not in ('windows-x86_64', 'linux-x86_64'):
        raise InstallerError('MAG_X86_LEVEL applies only to Windows and Linux builds; unset it')
    if value not in ('auto', 'v4', 'v3', 'baseline'):
        raise InstallerError(f'MAG_X86_LEVEL must be auto, v4, v3 or baseline, not {value!r}')
    return ['-DMAG_X86_LEVEL=' + value]


def game_controls_enabled(environ):
    """Whether a player build includes the game controls adapter (docs/native-controls.md).

    On by default: keyboard and mouse play with mouse aim, beside any controller. Setting
    MAG_GAME_CONTROLS=0 in the installer's environment builds without it (and without the Rust
    toolchain it needs); 1 or unset keeps it. At run time the same variable set to 0 turns a built
    adapter off. The build environment itself never inherits MAG_* variables.
    """
    value = environ.get('MAG_GAME_CONTROLS', '')
    if value not in ('', '0', '1'):
        raise InstallerError(f'MAG_GAME_CONTROLS must be 0 or 1, not {value!r}')
    return value != '0'


def splice_pins(pin):
    """A role's extra tagged commits (the fixed lifters the PPU splices read), as a list.

    `splice_after` is one {tag, commit} or a list of them; a missing key is none."""
    extra = pin.get('splice_after')
    if extra is None:
        return []
    if isinstance(extra, dict):
        return [extra]
    if isinstance(extra, list) and extra:
        return extra
    raise ValueError('splice_after')


def sdk_roles(retail_target):
    if retail_target == native_v212.DEFAULT_TARGET:
        return ROLES
    if retail_target == native_v212.TARGET:
        return native_v212.ROLES
    raise InstallerError(f'Unsupported retail_target: {retail_target!r}')


def framework_pins(workspace, retail_target=native_v212.DEFAULT_TARGET):
    """Return the selected framework-pinned SDK roles and checkout metadata."""
    roles = sdk_roles(retail_target)
    try:
        table = json.loads(contained(Path(workspace), 'profiles/framework.json').read_text(encoding='utf-8'))['ps3recomp']
        # Only these named optional profiles may extend the legacy pin table.
        # The v1 recipe filters them out. The 2.12 recipe requires both.
        additional = set(table) - set(ROLES)
        if (additional - {'lifter-ppu-v212', native_v212.LINK_RUNTIME_ROLE} or any(
                not isinstance(table[role], dict) or table[role].get('optional') is not True
                for role in additional)):
            raise ValueError('roles')
        if set(roles) - set(table): raise ValueError('roles')
        table = {role: pin for role, pin in table.items() if role in roles}
        for role, pin in table.items():
            if not isinstance(pin, dict):
                raise ValueError(role)
            if (not isinstance(pin.get('commit'), str)
                    or re.fullmatch('[0-9a-f]{40}', pin['commit']) is None
                    or not isinstance(pin.get('path'), str)):
                raise ValueError(role)
            contained(Path(workspace), pin['path'])
            if role == native_v212.LINK_RUNTIME_ROLE:
                if set(pin) != {'commit', 'path', 'optional'} or pin['optional'] is not True:
                    raise ValueError(role + ' requires an optional full source commit pin without a tag')
                if pin['path'] != 'local/ps3recomp-runtime-v212':
                    raise ValueError(role + ' requires its canonical checkout path')
                continue
            if not isinstance(pin.get('tag'), str):
                raise ValueError(role)
            for extra in splice_pins(pin):
                if (not isinstance(extra, dict) or set(extra) != {'tag', 'commit'}
                        or re.fullmatch('[0-9a-f]{40}', str(extra.get('commit', ''))) is None
                        or not str(extra.get('tag', '')).startswith('mag-recomp/')):
                    raise ValueError(role)
            if retail_target == native_v212.TARGET and 'splice_after' in pin:
                if role != 'lifter-ppu':
                    raise ValueError(role)
                # This checkout only supplies the separately verified firmware lifter.
                table[role] = {key: value for key, value in pin.items() if key != 'splice_after'}
        return table
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise InstallerError('profiles/framework.json has no complete ps3recomp pin table') from exc


REQUIRED_SOURCE_FILES = (
    'CMakeLists.txt', 'cmake/MagWin32Posix.cmake',
    'tools/prepare_inputs.py', 'tools/inventory.py', 'tools/lift.py',
    'tools/spu_lift.py', 'tools/engine_spu_lift.py', 'tools/firmware_lift.py',
    'tools/spu_programs_lift.py', 'tools/provenance.py',
    'tools/wws_job_lift.py', 'tools/verified_spu_jobs.py', 'tools/payload_override_hooks.py',
    'tools/movie_picture_hooks.py', 'tools/graphics_trace_hooks.py', 'tools/frame_end_free_hooks.py',
    'tools/anim_post_list_wait_hooks.py', 'tools/installer_ppu_splice.py', 'tools/ppu_function_splice.py',
    'profiles/retail-v1.0-ppu-jumptable-splice.json', 'profiles/retail-v1.0-ppu-ctr64-splice.json',
    'profiles/framework.json', 'profiles/retail-v1.0-spu.json',
    'profiles/retail-v1.0-engine-spu.json', 'profiles/retail-v1.0-firmware.json',
    'profiles/retail-v1.0-engine-modules.json', 'profiles/retail-v1.0-spu-programs.json',
    'profiles/retail-v1.0-spu-coverage.json', 'profiles/retail-v1.0-EBOOT-reservations.json',
    'profiles/retail-v1.0-nonlocal.json',
)


def validate_source_tree(workspace, retail_target=native_v212.DEFAULT_TARGET, render_lab=False):
    """Fail early for missing recipe inputs, without reading private assets.

    render_lab also requires the sources of the 2.12 lab render adapter engine."""
    if retail_target == native_v212.TARGET:
        pins = framework_pins(workspace, retail_target)
        native_v212.validate_source_tree(workspace, pins, render_lab)
        return pins
    if render_lab:
        raise InstallerError('The render adapter lab build applies only to retail-v2.12')
    for name in REQUIRED_SOURCE_FILES:
        if not contained(workspace, name).is_file():
            raise InstallerError(f'Native source tree is incomplete: missing {name}')
    # The PPU configurations are named by their reviewed profile and must remain
    # beside that profile. Check their bytes before expensive disc copying.
    for name in ('retail-v1.0-EBOOT-reservations.json', 'retail-v1.0-nonlocal.json'):
        try:
            profile = json.loads(contained(workspace, 'profiles/' + name).read_text(encoding='utf-8'))
            configuration = profile['configuration']
            if not isinstance(configuration, str) or Path(configuration).name != configuration:
                raise InstallerError('Native nonlocal configuration must be a profile-adjacent basename')
            path = contained(workspace, 'profiles/' + configuration)
            if hashlib.sha256(path.read_bytes()).hexdigest() != profile['configuration_sha256']:
                raise InstallerError('Native nonlocal configuration identity mismatch: ' + name)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise InstallerError('Native nonlocal configuration is missing or incompatible: ' + name) from exc
    return framework_pins(workspace, retail_target)


def controls_cmake_options(config, name, cmake_path):
    # The macOS launcher hosts the controls editor during setup. Only the engine
    # attaches gameplay hooks. Windows and Linux run setup in the engine binary.
    controls = config.get('game_controls')
    if not controls or (name == 'launcher' and config_host(config) != 'macos-arm64'):
        return []
    return ['-DMAG_GAME_CONTROLS=ON', '-DMAG_INPUT_RUST=ON',
            '-DMAG_INPUT_CARGO=' + cmake_path(controls['cargo']), '-DMAG_INPUT_RUSTC=' + cmake_path(controls['rustc'])]


def build_plan(config, workspace):
    """Return explicit argv only; the caller runs it in the owned source workspace.

    The SDK checkouts already sit at their pinned paths inside the workspace,
    and the copied disc already contains the supplied decrypted ELFs.
    """
    workspace = Path(workspace).absolute()
    retail_target = config.get('retail_target', native_v212.DEFAULT_TARGET)
    pins = framework_pins(workspace, retail_target)
    sdk = {role: workspace / pin['path'] for role, pin in pins.items()}
    python, cmake = config['python'], config['cmake']
    generated = workspace / 'generated/retail-v1.0'
    paths = {'launcher': generated / 'EBOOT', 'engine': generated / 'mage_g', 'worker-spu': generated / 'spu-eboot',
             'engine-spu': generated / 'spu-engine', 'firmware': generated / 'libsre',
             'spu-programs': workspace / 'local/spu-programs'}
    plan = []
    def command(name, *argv): plan.append({'id': name, 'argv': [str(a) for a in argv]})
    def script(name, tool, *args): command(name, python, workspace / 'tools' / tool, *args)
    if retail_target == native_v212.TARGET:
        native_v212.build_stages(config, workspace, sdk, script, command, cmake_options)
        return plan
    if config.get(native_v212.RENDER_LAB) or (config.get('build_options') or {}).get(native_v212.RENDER_LAB):
        raise InstallerError('The render adapter lab build applies only to retail-v2.12')
    disc = workspace / 'local/retail-v1.0/PS3_GAME/USRDIR'
    script('prepare-inputs', 'prepare_inputs.py', '--source-root', disc, '--local-root', disc)
    script('inventory', 'inventory.py', '--sdk', sdk['lifter-spu'])
    for name, image, profile in [('launcher', 'EBOOT', 'retail-v1.0-EBOOT-reservations.json'),
                                  ('engine', 'mage_g', 'retail-v1.0-nonlocal.json')]:
        script('lift-' + name, 'lift.py', '--image', image, '--sdk', sdk['lifter-ppu'],
               '--nonlocal-profile', workspace / 'profiles' / profile, '--output', paths[name])
    # Single-function lifter fixes, chained in order, each reading the previous output.
    # Each after lifter is a tagged fix on the pinned PPU lifter, fetched with it.
    for step, output, work, profile in (
            ('splice-engine-dispatcher', 'mage_g-dispatcher', 'dispatcher-splice', 'retail-v1.0-ppu-jumptable-splice.json'),
            # Full-width CTR in the audio command builder: without it gameplay audio is silent.
            ('splice-engine-ctr64', 'mage_g-ctr64', 'ctr64-splice', 'retail-v1.0-ppu-ctr64-splice.json')):
        engine_base = paths['engine']
        paths['engine'] = generated / output
        script(step, 'installer_ppu_splice.py',
               '--base', engine_base, '--output', paths['engine'],
               '--work', workspace.parent / 'logs' / work,
               '--elf', disc / 'bin/mage_g.elf', '--inventory', workspace / 'analysis/retail-v1.0/mage_g',
               '--nonlocal-profile', workspace / 'profiles/retail-v1.0-nonlocal.json',
               '--before-sdk', sdk['lifter-ppu'], '--after-sdk', sdk['lifter-ppu'],
               '--profile', workspace / 'profiles' / profile)
    controls = config.get('game_controls')
    if controls:
        # Opt-in keyboard and mouse controls: a copy of the engine lift (after every splice)
        # with the controls seams.
        spliced = paths['engine']
        paths['engine'] = generated / 'mage_g-controls'
        script('prepare-controls-hooks', 'render_hooks/prepare.py', '--base', spliced,
               '--output', paths['engine'], '--stage', 'controls')
    script('worker-spu', 'spu_lift.py', '--output', paths['worker-spu'])
    script('engine-spu', 'engine_spu_lift.py', '--output', paths['engine-spu'])
    # The policy/task lift alone leaves streamed render jobs interpreted.
    # Generate and register every discovered WWS module before configuring CMake.
    # --static-indirect also lifts the code each job reaches only through
    # indirect branches; bounded by direct branches alone, that code ran in the
    # SPU interpreter (most of the workers' interpreted time in Training).
    engine_spu_base = paths['engine-spu']
    paths['engine-spu'] = generated / 'spu-engine-retained'
    script('streamed-jobs', 'wws_job_lift.py',
           '--engine-elf', disc / 'bin/mage_g.elf',
           '--engine-profile', workspace / 'profiles/retail-v1.0-engine-spu.json',
           '--sdk', sdk['runtime'], '--sdk-revision', pins['runtime']['commit'],
           '--baseline', engine_spu_base, '--output', paths['engine-spu'],
           '--merge-chunks', '--require-complete', '--static-indirect',
           *('--lifter-arg=' + a for a in STREAMED_JOB_LIFTER_ARGS[config_host(config)]))
    script('native-edgegeom', 'payload_override_hooks.py', '--directory', paths['engine-spu'])
    script('firmware', 'firmware_lift.py', '--output', paths['firmware'])
    script('spu-programs', 'spu_programs_lift.py', '--sdk', sdk['spu-programs'],
           '--sdk-revision', pins['spu-programs']['commit'], '--output', paths['spu-programs'])
    common, cmake_path = cmake_options(config, sdk['runtime'], paths['firmware'])
    for name, image, spu, build in [('launcher', 'EBOOT', 'worker-spu', 'build'),
                                    ('engine', 'mage_g', 'engine-spu', 'build-engine')]:
        extra = ['-DMAG_SPU_PROGRAMS_DIR=' + cmake_path(paths['spu-programs'])] if name == 'engine' else []
        if name == 'engine':
            extra += ['-DMAG_NATIVE_EDGEGEOM=ON']
        extra += controls_cmake_options(config, name, cmake_path)
        command('configure-' + name, cmake, '-S', workspace, '-B', workspace / build, *common,
                '-DMAG_IMAGE=' + image, '-DRECOMP_DIR=' + cmake_path(paths[name]), '-DSPU_DIR=' + cmake_path(paths[spu]), *extra)
        command('build-' + name, cmake, '--build', workspace / build, '--target', 'MagRecomp', '--parallel', config.get('jobs', 2))
    # CMake's POST_BUILD provenance command writes adjacent .receipt.json files;
    # no standalone fabricated receipt is produced by the installer.
    return plan


def cmake_options(config, runtime, firmware):
    if is_windows(config):
        # CMake reads backslashes in -D values as escapes in later string use.
        def cmake_path(value): return Path(value).as_posix()
        clang_cl = cmake_path(config['msvc']['clang_cl'])
        common = ['-G', 'Ninja', '-DCMAKE_BUILD_TYPE=Release',
                  '-DCMAKE_C_COMPILER=' + clang_cl, '-DCMAKE_CXX_COMPILER=' + clang_cl,
                  # Static CRT: the packaged executables need no VC++ redistributable.
                  '-DCMAKE_MSVC_RUNTIME_LIBRARY=MultiThreaded']
        if config.get('managed_prefix'):
            # The player presents through the runtime's Vulkan backend: Vulkan-Headers and
            # glslang come from the managed prefix (glslang through CMAKE_PREFIX_PATH below).
            common += ['-DPS3RECOMP_RSX_VULKAN=ON',
                       '-DPS3RECOMP_VULKAN_INCLUDE_DIR=' + cmake_path(Path(config['managed_prefix']) / 'include')]
        if config.get('ffmpeg'):
            # Movies: the same decoder options as Linux, against the prebuilt's MSVC import libraries.
            ffmpeg = config['ffmpeg']
            common += ['-DPS3RECOMP_SAIL_FFMPEG=ON', '-DPS3RECOMP_FFMPEG_RUNTIME=ON',
                       '-DPS3RECOMP_FFMPEG_INCLUDE_DIR=' + cmake_path(ffmpeg['include'])]
            for name in ('avcodec', 'avformat', 'avutil', 'swscale'):
                common.append('-DPS3RECOMP_FFMPEG_' + name.upper() + '_LIBRARY=' + cmake_path(ffmpeg[name]))
        # Controllers: SDL2's game controller API (PlayStation pads too); a configuration
        # written before SDL2 was pinned keeps the runtime's XInput pads.
        common += (['-DPS3RECOMP_PAD_USE_SDL2=ON', '-DSDL2_DIR=' + cmake_path(config['sdl2']['cmake_dir'])]
                   if config.get('sdl2') else ['-DPS3RECOMP_PAD_USE_SDL2=OFF'])
    else:
        def cmake_path(value): return str(value)
        ffmpeg = config['ffmpeg']
        common = ['-G', 'Ninja', '-DCMAKE_BUILD_TYPE=Release',
                  '-DPS3RECOMP_SAIL_FFMPEG=ON', '-DPS3RECOMP_FFMPEG_INCLUDE_DIR=' + ffmpeg['include']]
        for name in ('avcodec', 'avformat', 'avutil', 'swscale'):
            common.append('-DPS3RECOMP_FFMPEG_' + name.upper() + '_LIBRARY=' + ffmpeg[name])
    if config.get('host') == 'linux-x86_64':
        common += ['-DPS3RECOMP_RSX_VULKAN=ON', '-DPS3RECOMP_FFMPEG_RUNTIME=ON',
                   '-DCMAKE_C_COMPILER=' + config['linux_toolchain']['cc'],
                   '-DCMAKE_CXX_COMPILER=' + config['linux_toolchain']['cxx']]
    common += ['-DPS3RECOMP_DIR=' + cmake_path(runtime), '-DPython3_EXECUTABLE=' + cmake_path(config['python']),
               '-DCMAKE_MAKE_PROGRAM=' + cmake_path(config['ninja']), '-DMAG_FIRMWARE_DIR=' + cmake_path(firmware)]
    common += config.get('cmake_args', [])
    from .compile_cache import cmake_arguments
    common += cmake_arguments(config, cmake_path)
    if config.get('managed_prefix'):
        common.append('-DCMAKE_PREFIX_PATH=' + cmake_path(config['managed_prefix']))
    if config.get('opus'):
        # The pinned static Opus for MAG_VOICE (only the engine image links it); never a system copy.
        common.append('-DMAG_OPUS_ROOT=' + cmake_path(config['opus']['root']))
    return common, cmake_path
