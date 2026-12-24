"""Check every file under src/ that a player build compiles, with the real CMake target's own
compile commands and the pinned runtimes' headers. No game data.

CMakeLists.txt is configured four times, as the installer does: launcher and engine, retail v1.0 and
2.12. Its lifted inputs are synthetic, and the configure-time checks that read game files are answered
by a stand-in (STAND_IN below). The commands CMake exports then run as syntax checks, so an include
path or a define that only the real target has, or lacks, shows here instead of in a player's build.
On Linux, where CI runs this, a file no configuration compiles must be in NOT_COMPILED with the reason.

  python tools/fetch_ps3recomp.py --role runtime --role runtime-v212 --role lifter-ppu
  python .github/scripts/player_sources.py --work <empty directory>
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
SUFFIXES = {'.c', '.cpp', '.m', '.mm'}
LINUX = sys.platform == 'linux'

# As installer/mag_installer/native_recipe.py configures Linux.
LINUX_OPTIONS = ['-DCMAKE_C_COMPILER=clang', '-DCMAKE_CXX_COMPILER=clang++', '-DPS3RECOMP_RSX_VULKAN=ON',
                 '-DPS3RECOMP_SAIL_FFMPEG=ON', '-DPS3RECOMP_FFMPEG_RUNTIME=ON']

# What the Linux player build under src/ leaves out, by path, folder ('/') or name ending.
NOT_COMPILED = {
    '.m': 'macOS',
    '.mm': 'macOS',
    '_win32.cpp': 'Windows (windows_native_check.py compiles some of these)',
    '_wasapi.cpp': 'Windows',
    'src/mag_env_cache_win.cpp': 'Windows',
    'src/player_input_win32_map.c': 'Windows',
    'src/player_input_win32_pad.c': 'Windows',
    'src/player_input_win32_window.c': 'Windows',
    'src/player_portal_winhttp.cpp': 'Windows',
    'src/game_controls/mag_game_controls_desktop_none.cpp': 'hosts without a desktop capture backend',
    'src/game_controls/mag_game_controls_settings_none.cpp': 'builds without the settings window',
    'src/player_prompt_labels_none.cpp': 'hosts without a desktop capture backend',
    'src/mag_render_backend_bridge.cpp': 'opt-in render frontend (render-frontend.yml)',
    'src/mag_render_host_bridge.cpp': 'opt-in render frontend (render-frontend.yml)',
    'src/render_adapter/': 'opt-in render adapter (render-frontend.yml)',
    'src/v212_pool_census.cpp': 'opt-in lab census (MAG_V212_POOL_CENSUS)',
}

# Runs inside every Python that CMake starts (PYTHONPATH). Only the tools that check game files, or
# what was made from them, are answered here; the 2.12 guard headers come from the tools' own profiles.
STAND_IN = r'''
import os, sys
from pathlib import Path
_root = Path(os.environ['MAG_PLAYER_SOURCES_ROOT'])
_argv = sys.orig_argv[1:]
_tool = ''
if _argv[:1] == ['-m'] and len(_argv) > 1: _tool = _argv[1].rpartition('.')[2]
elif _argv and Path(_argv[0]).parent == _root / 'tools': _tool = Path(_argv[0]).stem
def _after(name): return Path(_argv[_argv.index(name) + 1]) if name in _argv else None
_sources = {'v212_spu_prepare': 'set(MAG_V212_SPU_SOURCES "")\nset(MAG_V212_SPU_INCLUDE_DIRS "")\n',
            'v212_pace_prepare': 'set(MAG_V212_PACE_SOURCES "")\nset(MAG_V212_PACE_INCLUDE_DIRS "%s")\n' % os.environ['MAG_PLAYER_SOURCES_LIFT'],
            'spu_programs_lift': 'set(SPU_GENERATED_SOURCES "")\n'}
_profiles = ('v212_wws_fence_profile', 'v212_gcm_ref_profile', 'v212_renderer_atomics', 'v212_level_check_profile')
if _tool in _sources:
    _after('--sources-out').write_text(_sources[_tool]); os._exit(0)
if _tool in _profiles:
    sys.path.insert(0, str(_root))
    import importlib
    _module = importlib.import_module('tools.' + _tool)
    _after('--header').write_bytes(_module.guard_header(_module.load_profile()).encode('ascii')); os._exit(0)
if _tool in ('provenance', 'v212_launcher_profile', 'v212_engine_profile'): os._exit(0)
'''


def synthetic_inputs(work, ppu_sdk):
    """The lift, firmware, SPU and Rust inputs CMake looks for, holding nothing."""
    paths = {name: work / name for name in ('stand-in', 'workspace/profiles', 'lift', 'firmware', 'spu', 'programs', 'rust')}
    for path in paths.values(): path.mkdir(parents=True, exist_ok=True)
    (paths['stand-in'] / 'sitecustomize.py').write_text(STAND_IN)
    subprocess.run([sys.executable, str(ppu_sdk / 'tools/make_smoke_elf.py'), '--header', str(paths['lift'] / 'ppu_recomp.h')], check=True)
    # The lifted functions src/ calls by name; whether a real lift has them only a real build shows.
    called = {name for p in (ROOT / 'src').rglob('*') if p.suffix in SUFFIXES
              for name in re.findall(r'\bfunc_[0-9A-F]{8}\b', p.read_text(encoding='utf-8'))}
    with (paths['lift'] / 'ppu_recomp.h').open('a') as header:
        header.write(''.join(f'void {name}(ppu_context* ctx);\n' for name in sorted(called)))
    for path in (paths['lift'] / 'ppu_recomp_000.cpp', paths['firmware'] / 'firmware.cpp'):
        path.write_text('// synthetic\n')
    tools = [*sorted((ROOT / 'tools/render_hooks').glob('*.py')), ROOT / 'tools/v212_controls_hooks.py']
    hashes = {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in tools}
    hooks = dict(schema_version=1, target='retail-v2.12', stages=['controls'], tools=hashes, changed_outputs=[])
    (paths['lift'] / 'provenance.json').write_text(json.dumps(dict(render_adapter_hooks=hooks, v212_controls_hooks=hooks)))
    (paths['spu'] / 'provenance.json').write_text(json.dumps(dict(payload_override_hooks={})))
    # The per-machine profile of a 2.12 player; its images are named, never opened.
    images = {name: dict(elf='synthetic.elf') for name in ('EBOOT', 'mage_g')}
    (paths['workspace/profiles'] / 'retail-v2.12.json').write_text(json.dumps(dict(images=images)))
    # CMake only asks the compiler for its version; nothing here is built.
    channel = re.search(r'channel\s*=\s*"([^"]+)"', (ROOT / 'rust-toolchain.toml').read_text())[1]
    for name in ('cargo', 'rustc'):
        tool = paths['rust'] / name
        tool.write_text(f'#!/bin/sh\necho "{name} {channel} synthetic"\n')
        tool.chmod(0o755)
        paths[name] = tool
    return paths


def configure(name, options, work, sdk, paths, extra):
    build = work / 'build' / name
    shutil.rmtree(build, ignore_errors=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith(('MAG_', 'CMAKE_'))}
    env.update(PYTHONPATH=str(paths['stand-in']), MAG_PLAYER_SOURCES_ROOT=ROOT.as_posix(), MAG_PLAYER_SOURCES_LIFT=paths['lift'].as_posix())
    argv = ['cmake', '-S', ROOT, '-B', build, '-G', 'Ninja', '-DCMAKE_BUILD_TYPE=Release', '-DCMAKE_EXPORT_COMPILE_COMMANDS=ON',
            '-DCMAKE_CXX_SCAN_FOR_MODULES=OFF', '-DPS3RECOMP_DIR=' + sdk.as_posix(), '-DPython3_EXECUTABLE=' + Path(sys.executable).as_posix(),
            '-DMAG_WORKSPACE=' + paths['workspace/profiles'].parent.as_posix(), '-DRECOMP_DIR=' + paths['lift'].as_posix(), '-DSPU_DIR=' + paths['spu'].as_posix(),
            '-DMAG_FIRMWARE_DIR=' + paths['firmware'].as_posix(), '-DMAG_VOICE=ON', *(LINUX_OPTIONS if LINUX else []), *options, *extra]
    ran = subprocess.run([str(a) for a in argv], env=env, capture_output=True, text=True)
    if ran.returncode:
        raise SystemExit(f'{name}: CMake did not configure\n{ran.stdout[-3000:]}\n{ran.stderr[-6000:]}')
    return json.loads((build / 'compile_commands.json').read_text())


def check(entry):
    """Run one exported command as a syntax check; returns the compiler's messages, or ''."""
    words, argv = iter(shlex.split(entry['command'])), []
    for word in words:
        if word == '-o': next(words)
        elif word != '-c': argv.append(word)
    argv += ['-fsyntax-only', '-w']
    ran = subprocess.run(argv, cwd=entry['directory'], capture_output=True, text=True)
    return (ran.stdout + ran.stderr) or f'exit code {ran.returncode}' if ran.returncode else ''


def verify(work, sdk, sdk_v212, ppu_sdk, extra=(), jobs=2):
    """Configure, check and account for every source; returns the failures as text."""
    paths = synthetic_inputs(work, ppu_sdk)
    v212 = ['-DMAG_RETAIL_TARGET=retail-v2.12', '-DMAG_V212_EXPERIMENTAL_BUILD=ON', '-DMAG_V212_PACE_DIR=' + paths['lift'].as_posix()]
    engine = ['-DMAG_IMAGE=mage_g', '-DMAG_NATIVE_EDGEGEOM=ON', '-DMAG_GAME_CONTROLS=ON', '-DMAG_INPUT_RUST=ON',
              '-DMAG_INPUT_CARGO=' + paths['cargo'].as_posix(), '-DMAG_INPUT_RUSTC=' + paths['rustc'].as_posix()]
    builds = {'v1.0 launcher': (sdk, []), 'v1.0 engine': (sdk, [*engine, '-DMAG_SPU_PROGRAMS_DIR=' + paths['programs'].as_posix()]),
              '2.12 launcher': (sdk_v212, v212), '2.12 engine': (sdk_v212, [*engine, *v212])}
    source = ROOT / 'src'
    entries, compiled = [], set()
    for name, (runtime, options) in builds.items():
        exported = configure(name.replace(' ', '-'), options, work, runtime, paths, extra)
        own = [e for e in exported if Path(e['file']).resolve().is_relative_to(source)]
        print(f'{name}: {len(own)} files under src/', flush=True)
        entries += [(name, e) for e in own]
        compiled |= {Path(e['file']).resolve().relative_to(ROOT).as_posix() for e in own}
    failures = []
    with ThreadPoolExecutor(jobs) as pool:
        for (name, entry), output in zip(entries, pool.map(lambda item: check(item[1]), entries)):
            if output:
                failures.append(f'{name}: {Path(entry["file"]).relative_to(ROOT).as_posix()}')
                print(failures[-1], output[-3000:], sep='\n', flush=True)
    print(f'{len(entries)} checks of {len(compiled)} files under src/')
    if not LINUX: return failures
    def reason(path):
        return next((why for key, why in NOT_COMPILED.items()
                     if path == key or path.endswith(key) or (key.endswith('/') and path.startswith(key))), None)
    everything = {p.relative_to(ROOT).as_posix() for p in source.rglob('*') if p.suffix in SUFFIXES}
    print('Not checked here:')
    for path in sorted(everything - compiled):
        print(f'  {path}: {reason(path) or "NOT LISTED"}')
        if not reason(path): failures.append(f'{path}: no player build compiles it and NOT_COMPILED does not say why')
    failures += [f'{path}: in NOT_COMPILED, but a player build compiles it' for path in sorted(compiled) if reason(path)]
    return failures


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--runtime-sdk', type=Path, default=ROOT / 'local/ps3recomp-runtime')
    parser.add_argument('--runtime-v212-sdk', type=Path, default=ROOT / 'local/ps3recomp-runtime-v212')
    parser.add_argument('--ppu-sdk', type=Path, default=ROOT / 'local/ps3recomp-lifter-dfa7073')
    parser.add_argument('--jobs', type=int, default=2)
    parser.add_argument('cmake', nargs='*', help='further CMake options, after --')
    args = parser.parse_args()
    failures = verify(args.work.resolve(), args.runtime_sdk.resolve(), args.runtime_v212_sdk.resolve(), args.ppu_sdk.resolve(),
                      args.cmake, args.jobs)
    if failures: print('FAILED:\n  ' + '\n  '.join(failures))
    return 1 if failures else 0


if __name__ == '__main__':
    raise SystemExit(main())
