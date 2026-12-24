"""Compile the pinned Linux runtime and check MAG's sources (player_sources.py), with synthetic inputs.

No game inputs or generated title code are read. Full player builds are separate.
"""
import argparse
import os
from pathlib import Path
import subprocess
import sys

import player_sources

ROOT = Path(__file__).resolve().parents[2]
SCAFFOLD = ['runtime/ppu/ppu_loader.cpp', 'runtime/ppu/ppu_hle.cpp', 'runtime/ppu/ppu_fs.cpp', 'runtime/ppu/ppu_sysprx.cpp']


def run(argv, **kwargs):
    print('+', ' '.join(map(str, argv)), flush=True)
    return subprocess.run([str(a) for a in argv], **kwargs)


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
    base = [ROOT / 'src', header_dir, sdk / 'include', sdk / 'runtime/ppu', sdk / 'runtime/spu',
            sdk / 'runtime/memory', sdk / 'runtime/syscalls', sdk / 'runtime/platform', sdk / 'libs/video', ROOT]
    flags = ['-c', '-w', '-fno-strict-aliasing', '-O1', '-DPS3RECOMP_CRITICAL_WRITE_AVAILABLE=1', '-DPS3RECOMP_RSX_VULKAN=1']
    jobs = []
    for name in SCAFFOLD:
        jobs.append(('runtime', sdk / name, list(base), []))
    # The musttail SPU dispatch path MAG compiles itself (CMake: SPU_USE_DISPATCH_MT, -O2).
    jobs.append(('mage_g', sdk / 'runtime/spu/spu_dispatch_mt.c', [sdk / 'runtime/spu'] + base, ['-DSPU_USE_DISPATCH_MT', '-O2']))
    # CI's compiler cache, when the job set one up (the same launcher CMake takes from the environment).
    launcher = [os.environ['CMAKE_C_COMPILER_LAUNCHER']] if os.environ.get('CMAKE_C_COMPILER_LAUNCHER') else []
    failures = []
    for image, source, includes, defines in jobs:
        out = work / 'obj' / image / (source.stem + '.obj')
        out.parent.mkdir(parents=True, exist_ok=True)
        language = ['-std=gnu17'] if source.suffix == '.c' else ['-std=gnu++20']
        result = run([*launcher, 'clang' if source.suffix == '.c' else 'clang++', *flags, *language, *defines, *(f'-I{p}' for p in includes),
                      '-o', out, source], capture_output=True, text=True)
        if result.returncode:
            failures.append(f'{image}: {source.name}')
            print(result.stdout[-6000:], result.stderr[-6000:], sep='\n', flush=True)

    # Every file under src/ that a player build compiles, with the real CMake target's own commands.
    failures += player_sources.verify(work / 'player-sources', sdk, args.runtime_v212_sdk.resolve(), args.ppu_sdk.resolve())

    # Native synthetic supervisor execution is exercised by this platform-specific suite.
    supervisor = run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests',
                      '-p', 'test_native_package_linux.py'], cwd=ROOT / 'installer')
    if runtime.returncode: failures.append('runtime library')
    if supervisor.returncode: failures.append('Linux supervisor tests')
    if failures:
        print('FAILED:\n  ' + '\n  '.join(failures))
        return 1
    print(f'{len(jobs)} Linux runtime translation units, the player sources and the supervisor checks passed')
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
