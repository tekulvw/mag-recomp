"""Compile the pinned Linux runtime and MAG translation units using synthetic headers.

MAG's own CMake project is configured for both images of retail 1.0 and 2.12 as Build MAG configures
it, over a synthetic lift, and every source of src/ in the result is compiled with its own command: the players'
compiler, C++20 and each file's flags. So a source added to the game is compiled here with no list to
update (player_social.cpp was missing from one, and stopped the engine build on Ubuntu 24.04).

No game inputs or generated title code are read. Full player builds are separate.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'installer'))
from mag_installer.managed_tools import LINUX_COMPILERS  # noqa: E402
# The boot scaffold MAG compiles from the SDK, because it includes the lift's header.
SCAFFOLD = ['runtime/ppu/ppu_loader.cpp', 'runtime/ppu/ppu_hle.cpp', 'runtime/ppu/ppu_fs.cpp', 'runtime/ppu/ppu_sysprx.cpp']


def run(argv, **kwargs):
    print('+', ' '.join(map(str, argv)), flush=True)
    return subprocess.run([str(a) for a in argv], **kwargs)


def script(path, text):
    path.write_text('#!/bin/sh\n' + text)
    path.chmod(0o755)
    return path


# What the 2.12 configuration reads from the game: its checks of the images pass, the PACE library
# (lifted code) is left out, and each guard header comes from its tool's own profile in this repository.
STAND_IN_212 = r"""
import importlib, pathlib, sys
def after(name): return pathlib.Path(sys.argv[sys.argv.index(name) + 1])
if '--header' in sys.argv:
    tool = importlib.import_module(after('-m').name)
    after('--header').write_bytes(tool.guard_header(tool.load_profile()).encode('ascii'))
elif '--sources-out' in sys.argv:
    after('--sources-out').write_text('set(MAG_V212_PACE_SOURCES "")\nset(MAG_V212_PACE_INCLUDE_DIRS "%s")\n' % after('--check').as_posix())
"""


def game_commands(image, sdk, work, header, v212=False):
    """The compile commands of MAG's own sources in `image`, from its real CMake project."""
    lift, firmware = work / 'game-lift', work / 'game-firmware'
    for folder in (lift, firmware):
        folder.mkdir(exist_ok=True)
        (folder / 'synthetic.cpp').write_text('/* synthetic, not game code */\n')
    # The real header declares every lifted function; the synthetic one, those MAG's stubs name.
    called = sorted(set(re.findall(r'\bfunc_[0-9A-F]{8}\b', (ROOT / 'src/stubs.cpp').read_text(encoding='utf-8'))))
    (lift / 'ppu_recomp.h').write_text(header.read_text() + ''.join(f'void {name}(ppu_context*);\n' for name in called))
    hooks = ['tools/v212_controls_hooks.py',
             *(path.relative_to(ROOT).as_posix() for path in sorted((ROOT / 'tools/render_hooks').glob('*.py')))]
    record = {'schema_version': 1, 'target': 'retail-v2.12', 'stages': ['controls'], 'changed_outputs': [],
              'tools': {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in hooks}}
    (lift / 'provenance.json').write_text(json.dumps({'render_adapter_hooks': record, 'v212_controls_hooks': record}))
    spu = work / 'game-spu'
    spu.mkdir(exist_ok=True)
    (spu / 'provenance.json').write_text('{"payload_override_hooks": {}}')
    # Stand-ins for what compiling needs no real one of: the lift's identity check, and Rust (the
    # input library is only linked).
    stand_in = work / 'stand_in_212.py'
    stand_in.write_text(STAND_IN_212)
    python = script(work / 'python3', 'case " $* " in\n*" --validate-image "*|*" --validate-runtime "*) exit 0;;\n'
                    '*/v212_pace_prepare.py*|*/v212_launcher_profile.py*|*" tools.v212_engine_profile "*|*" --header "*)\n'
                    f'PYTHONPATH={shlex.quote(str(ROOT))} exec {shlex.quote(sys.executable)} {shlex.quote(str(stand_in))} "$@";;\nesac\n'
                    f'exec {shlex.quote(sys.executable)} "$@"\n')
    options = []
    if v212:
        # The player's own profile names the images; here they are never opened.
        profiles = work / 'workspace-212/profiles'
        profiles.mkdir(parents=True, exist_ok=True)
        (profiles / 'retail-v2.12.json').write_text(json.dumps({'images': {name: {'elf': 'synthetic.elf'} for name in ('EBOOT', 'mage_g')}}))
        options = ['-DMAG_RETAIL_TARGET=retail-v2.12', '-DMAG_V212_EXPERIMENTAL_BUILD=ON', f'-DMAG_WORKSPACE={profiles.parent}',
                   f'-DMAG_V212_PACE_DIR={lift}']
    rustc = script(work / 'rustc', 'echo "rustc $RUSTUP_TOOLCHAIN (synthetic)"\n')
    # Opus in a prefix of its own, as the installer gives it. Its folder must not be /usr/include:
    # named on the command line, that hides the C library's headers from the C++ library's.
    opus = work / 'opus'
    for folder in ('include', 'lib'):
        (opus / folder).mkdir(parents=True, exist_ok=True)
    if not (opus / 'include/opus').exists():
        (opus / 'include/opus').symlink_to('/usr/include/opus')
    (opus / 'lib/libopus.a').touch()  # only linked
    build = work / ('game-' + image + ('-212' if v212 else ''))
    run(['cmake', '-S', ROOT, '-B', build, '-G', 'Ninja', '-DCMAKE_BUILD_TYPE=Release', '-DCMAKE_EXPORT_COMPILE_COMMANDS=ON',
         '-DCMAKE_C_COMPILER=' + LINUX_COMPILERS['cc'], '-DCMAKE_CXX_COMPILER=' + LINUX_COMPILERS['cxx'],
         '-DPS3RECOMP_RSX_VULKAN=ON', '-DPS3RECOMP_FFMPEG_RUNTIME=ON', f'-DPS3RECOMP_DIR={sdk}', f'-DRECOMP_DIR={lift}',
         f'-DMAG_FIRMWARE_DIR={firmware}', f'-DMAG_IMAGE={image}', '-DPORT_ENABLE_SPU=OFF', f'-DPython3_EXECUTABLE={python}',
         f'-DSPU_DIR={spu}', '-DMAG_NATIVE_EDGEGEOM=' + ('ON' if image == 'mage_g' else 'OFF'),
         '-DMAG_GAME_CONTROLS=ON', '-DMAG_INPUT_RUST=ON', '-DMAG_INPUT_CARGO=/bin/false', f'-DMAG_INPUT_RUSTC={rustc}',
         '-DMAG_VOICE=ON', f'-DMAG_OPUS_ROOT={opus}', *options], check=True)
    wanted = {sdk / name for name in SCAFFOLD}
    commands = json.loads((build / 'compile_commands.json').read_text())
    return [entry for entry in commands
            if Path(entry['file']).is_relative_to(ROOT / 'src')
            or Path(entry['file']) in wanted and 'CMakeFiles/MagRecomp.dir/' in entry['command']]


def compile_game(sdk, sdk_212, work, header):
    """Compile every one of those sources; returns how many there were and the failures."""
    jobs = [(image, entry) for image in ('EBOOT', 'mage_g')
            for entry in game_commands(image, sdk, work, header)]
    jobs += [('2.12 ' + image, entry) for image in ('EBOOT', 'mage_g')
             for entry in game_commands(image, sdk_212, work, header, v212=True)]
    # The musttail SPU dispatch path MAG compiles itself beside an SPU lift (CMake: SPU_USE_DISPATCH_MT, -O2).
    dispatch = sdk / 'runtime/spu/spu_dispatch_mt.c'
    jobs.append(('mage_g', {'directory': str(work), 'file': str(dispatch), 'command': shlex.join(
        [LINUX_COMPILERS['cc'], '-c', '-w', '-fno-strict-aliasing', '-O2', '-std=gnu17', '-DSPU_USE_DISPATCH_MT',
         *(f'-I{sdk / name}' for name in ('runtime/spu', 'include', 'runtime/ppu', 'runtime/memory', 'runtime/platform')),
         '-o', str(work / 'spu_dispatch_mt.o'), str(dispatch)])}))
    # CI's compiler cache, when the job set one up (compile_commands.json leaves the launcher out).
    launcher = os.environ.get('CMAKE_CXX_COMPILER_LAUNCHER')

    def compile_unit(job):
        image, entry = job
        argv = shlex.split(entry['command'])
        if launcher and argv[0] != launcher:
            argv.insert(0, launcher)
        (Path(entry['directory']) / argv[argv.index('-o') + 1]).parent.mkdir(parents=True, exist_ok=True)
        return image, entry['file'], subprocess.run(argv, cwd=entry['directory'], capture_output=True, text=True)

    failures = []
    with ThreadPoolExecutor(2) as pool:
        for image, source, result in pool.map(compile_unit, jobs):
            print(image, source, 'FAILED' if result.returncode else 'ok', flush=True)
            if result.returncode:
                failures.append(f'{image}: {Path(source).name}')
                # The first errors: the cause. A template error's notes can run to many pages.
                errors = [line for line in result.stderr.splitlines() if 'error:' in line]
                print('\n'.join(errors[:10]), result.stderr[-6000:], sep='\n', flush=True)
    return len(jobs), failures


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--runtime-sdk', type=Path, required=True)
    parser.add_argument('--runtime-v212-sdk', type=Path, required=True)
    parser.add_argument('--ppu-sdk', type=Path, required=True)
    parser.add_argument('--work', type=Path, required=True)
    args = parser.parse_args()
    sdk, work = args.runtime_sdk.resolve(), args.work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    header_dir = work / 'synthetic-lift'
    header_dir.mkdir(exist_ok=True)
    run([sys.executable, args.ppu_sdk.resolve() / 'tools/make_smoke_elf.py', '--header', header_dir / 'ppu_recomp.h'], check=True)

    # The x86-64 level (cmake/MagX86Level.cmake, default auto) is chosen first, as the MAG build does.
    wrapper = work / 'runtime-project'; wrapper.mkdir(exist_ok=True)
    (wrapper / 'CMakeLists.txt').write_text(
        'cmake_minimum_required(VERSION 3.20)\nproject(linux_runtime_check C CXX)\n'
        f'include("{(ROOT / "cmake/MagX86Level.cmake").as_posix()}")\n'
        'mag_x86_level_apply()\n'
        f'add_subdirectory("{sdk.as_posix()}" sdk EXCLUDE_FROM_ALL)\n'
        f'include("{(ROOT / "cmake/MagLinuxCompat.cmake").as_posix()}")\n'
        f'mag_linux_compat_runtime("{sdk.as_posix()}")\n')
    build = work / 'runtime'
    run(['cmake', '-S', wrapper, '-B', build, '-G', 'Ninja', '-DCMAKE_BUILD_TYPE=Release',
         '-DCMAKE_C_COMPILER=clang', '-DCMAKE_CXX_COMPILER=clang++',
         '-DPS3RECOMP_RSX_VULKAN=ON', '-DPS3RECOMP_FFMPEG_RUNTIME=ON'], check=True)
    runtime = run(['cmake', '--build', build, '--target', 'ps3recomp_runtime', '--parallel', '2'])
    count, failures = compile_game(sdk, args.runtime_v212_sdk.resolve(), work, header_dir / 'ppu_recomp.h')

    # Native synthetic supervisor execution is exercised by this platform-specific suite.
    supervisor = run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests',
                      '-p', 'test_native_package_linux.py'], cwd=ROOT / 'installer')
    if runtime.returncode: failures.append('runtime library')
    if supervisor.returncode: failures.append('Linux supervisor tests')
    if failures:
        print('FAILED: ' + ', '.join(failures))
        return 1
    print(f'{count} Linux translation units and supervisor checks passed')
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
