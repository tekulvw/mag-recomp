"""Compile and link the retail 2.12 render adapter lab configuration against a synthetic prepared lift.

    python3 tools/fetch_ps3recomp.py --role runtime-v212 --role lifter-ppu-v212
    python3 tools/check_render_adapter_lab_link.py --build-dir build/render-adapter-lab-link

A lab engine build (MAG_V212_RENDER_ADAPTER_LAB with the native frontend, the adapter and every adapter
stage) compiles adapter sources that no default build does. A break there, such as a header object
that two of its translation units both define, used to surface only in a full engine build. This check
configures tests/fixtures/cmake_render_adapter_lab, which reads the real MagRetailTarget.cmake,
MagRender.cmake and MagRenderAdapter.cmake and the pinned runtime-v212 checkout, and builds one module
from every adapter source those list, the native frontend's host bridge, the frame-end job free that
every 2.12 engine links and the hooked lifted units.
References to the runtime, the lifted program and the Rust archive stay unresolved; the link fails
on a duplicate definition, which a canary target confirms under the same link options.

The prepared lift is synthetic. Its ppu_recomp.h is what the pinned 2.12 PPU lifter
(lifter-ppu-v212) writes for a lift with nonlocal control flow, with the reviewed coherent-read
integration tools/lift.py adds; it declares only the functions the hooks name. Its lifted units hold
one empty body per function the 2.12 hook stages instrument, carrying each seam statement the hooks
anchor on, in the files those functions are pinned to. tools/frame_end_free_hooks.py and
tools/v212_render_hooks.py (candidate seams included) instrument them through their own identity
checks, against the synthetic bodies' hashes, in either order; the check fails if one refuses the
other's lines or the two orders differ. Its provenance.json carries the hook record that tool writes. No game
file is read.

Variants: observe (the Main submission hook), own (with _OWN) and packet (with _OWN and _PACKET).
"""
import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.prepare_inputs import ROOT, WORKSPACE, load_framework
from tools import frame_end_free_hooks, v212_ppu_coherent_reads, v212_render_hooks
from tools.render_hooks import common

FIXTURE = ROOT / 'tests/fixtures/cmake_render_adapter_lab'
LAB = ['-DMAG_RETAIL_TARGET=retail-v2.12', '-DMAG_V212_EXPERIMENTAL_BUILD=ON', '-DMAG_V212_RENDER_ADAPTER_LAB=ON',
       '-DMAG_RENDER_FRONTEND_RUST=ON', '-DMAG_RENDER_FRONTEND_NATIVE=ON', '-DMAG_RENDER_ADAPTER=ON',
       '-DMAG_RENDER_ADAPTER_SHADOW_VIEW=ON', '-DMAG_RENDER_ADAPTER_COHORT=ON',
       '-DMAG_RENDER_ADAPTER_MAIN_SUBMISSION=ON']
VARIANTS = {
    'observe': ['-DMAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN=OFF', '-DMAG_RENDER_ADAPTER_MAIN_SUBMISSION_PACKET=OFF'],
    'own': ['-DMAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN=ON', '-DMAG_RENDER_ADAPTER_MAIN_SUBMISSION_PACKET=OFF'],
    'packet': ['-DMAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN=ON', '-DMAG_RENDER_ADAPTER_MAIN_SUBMISSION_PACKET=ON'],
}
CANARY = 'mag_render_adapter_lab_canary_duplicate'
FUNCTION = re.compile(r'\bfunc_([0-9A-F]{8})\b')
GOTO = re.compile(r'\bgoto (\w+);')


def pinned_path(role):
    return WORKSPACE / load_framework()[0]['ps3recomp'][role]['path']


def load_lifter(lifter):
    """The pinned 2.12 PPU lifter's generator module (it imports its siblings from its own directory)."""
    path = Path(lifter) / 'tools/ppu_lifter.py'
    if not path.is_file():
        raise SystemExit(f'no PPU lifter at {path}: run tools/fetch_ps3recomp.py --role lifter-ppu-v212')
    spec = importlib.util.spec_from_file_location('mag_lab_ppu_lifter', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def synthetic_bodies():
    """The 2.12 hook stages, candidates included, and {pinned lifted file: [function body without hooks]}."""
    stages = v212_render_hooks.select(list(v212_render_hooks.STAGE_TYPES), candidates=True)
    owners = {}
    for stage in stages:
        for name, pin in stage.PINS.items():
            owners.setdefault(name, (pin['file'], []))[1].append(stage)
    files = {}
    for name, (filename, instrumenting) in owners.items():
        statements = []
        for stage in instrumenting:
            for anchor, _ in stage.patches(name):
                if anchor != common.signature(name):
                    statements.append(anchor if anchor.endswith('\n') else anchor + '\n')
            for lr, target, _ in stage.CALLS.get(name, []):
                statements.append(f'        ctx->lr = 0x{lr}; func_{target}(ctx); DRAIN_TRAMPOLINE(ctx);\n')
        body = common.signature(name) + '\n' + ''.join(dict.fromkeys(statements)) + '}'
        labels = set(GOTO.findall(body)) - set(re.findall(r'^(\w+):', body, re.M))
        body = body[:-1] + ''.join(f'{label}:;\n' for label in sorted(labels)) + '}'
        files.setdefault(filename, []).append(body)
    return stages, files


def instrument(stages, sources):
    """`sources` with the frame-end job free and every stage, and that hook's record.

    Both tools check their pins, here the synthetic bodies' hashes; either may run first."""
    elf, key = v212_render_hooks.ELF_SHA256, frame_end_free_hooks.KEY
    pins = {name: {'sha256': common.sha256_text(match[0]), 'file': filename}
            for filename, source in sources.items()
            for name, match in common.bodies(source, set(FUNCTION.findall(source))).items()}
    site = frame_end_free_hooks.SITES[elf]
    site = dict(site, body_sha256=pins[site['function']]['sha256'])

    def frame_end(files):
        return {name: frame_end_free_hooks.instrument_source(source, elf, stages) for name, source in files.items()}

    def render(files, carried=()):
        for stage in stages:
            others = [other for other in stages if other is not stage] + list(carried)
            files = {name: v212_render_hooks.instrument_source(source, stage, others) for name, source in files.items()}
        return files

    with mock.patch.dict(frame_end_free_hooks.SITES, {elf: site}):
        for stage in stages:
            # Only the instrumented functions are in the synthetic lift.
            stage.PINS, stage.DEPENDENCIES = {name: pins[name] for name in stage.PINS}, {}
        review = frame_end_free_hooks.review_record(elf)
        carried = frame_end_free_hooks.carried_by({key: review, 'elf_sha256': elf})
        lifted = render(frame_end(sources), carried)  # as tools/lift.py and then the preparation do
        if frame_end(render(sources)) != lifted:
            raise SystemExit('the frame-end job free and the render hooks give different text in the other order')
        if render(frame_end(lifted), carried) != lifted:
            raise SystemExit('the frame-end job free or a render hook stage does not keep an instrumented lift')
    return lifted, review


def prepare_lift(lifter, directory):
    """Write the synthetic prepared lift into a fresh `directory` and return its hook record."""
    generator = load_lifter(lifter)
    stages, files = synthetic_bodies()
    if directory.exists():
        shutil.rmtree(directory)
    directory.mkdir(parents=True)
    preamble = '\n'.join(generator.PPULifter()._preamble_lines())
    # The record names the real stages, so take it before the stages get the synthetic bodies' pins.
    base = hashlib.sha256(b'synthetic render adapter lab lift').hexdigest()
    record = v212_render_hooks.review_record(stages, base, set(files))
    units, frame_end = instrument(stages, {filename: preamble + '\n' + '\n\n'.join(bodies) + '\n'
                                           for filename, bodies in files.items()})
    defined = {name for bodies in files.values() for body in bodies for name in FUNCTION.findall(body.split('\n', 1)[0])}
    referenced = {name for unit in units.values() for name in FUNCTION.findall(unit)}
    # PPULifter.emit_header: the preamble (with the nonlocal support a 2.12 engine lift carries), then
    # the defined functions and the external call targets.
    lines = [generator.HEADER_PREAMBLE + generator.NONLOCAL_PREAMBLE]
    lines += [f'void func_{name}(ppu_context* ctx);' for name in sorted(defined)]
    lines += [f'void func_{name}(ppu_context* ctx); /* external */' for name in sorted(referenced - defined)]
    header = '\n'.join(lines + [''])
    profile = v212_ppu_coherent_reads.load_profile()
    header = v212_ppu_coherent_reads._instrument_generic_header(header, profile['generic_fragments_sha256'])
    (directory / 'ppu_recomp.h').write_text(header)
    for filename, unit in sorted(units.items()):
        (directory / filename).write_text(unit)
    (directory / 'provenance.json').write_text(json.dumps(
        {'status': 'complete', 'target': v212_render_hooks.TARGET, 'synthetic': __doc__.splitlines()[0],
         v212_render_hooks.KEY: record, frame_end_free_hooks.KEY: frame_end}, indent=2) + '\n')
    return record


def run(command, **kwargs):
    print('+', ' '.join(str(part) for part in command), flush=True)
    return subprocess.run(command, **kwargs)


def configure(build, runtime, lift, variant, args):
    command = ['cmake', '-S', str(FIXTURE), '-B', str(build), '-G', args.generator, f'-DMAG_REPO={ROOT}',
               f'-DPS3RECOMP_DIR={runtime}', f'-DRECOMP_DIR={lift}', '-DCMAKE_BUILD_TYPE=Release',
               *LAB, *VARIANTS[variant]]
    if args.vulkan:
        include = args.vulkan_include
        if include is None:
            # The runtime needs its Vulkan headers only to build itself, which this fixture never does.
            include = build.parent / 'vulkan-headers-unused'
            include.mkdir(parents=True, exist_ok=True)
        command += ['-DPS3RECOMP_RSX_VULKAN=ON', f'-DPS3RECOMP_VULKAN_INCLUDE_DIR={include}']
    command += args.cmake_arg
    if run(command).returncode:
        raise SystemExit(f'{variant}: configure failed')


def build(build_dir, target, jobs, capture=False):
    return run(['cmake', '--build', str(build_dir), '--target', target, '--parallel', str(jobs)],
               capture_output=capture, text=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--runtime', type=Path, help='runtime-v212 checkout (default: its pinned path)')
    parser.add_argument('--lifter', type=Path, help='lifter-ppu-v212 checkout (default: its pinned path)')
    parser.add_argument('--build-dir', type=Path, default=ROOT / 'build/render-adapter-lab-link')
    parser.add_argument('--variant', action='append', choices=list(VARIANTS),
                        help='Main submission variant to build (repeatable; default: all)')
    parser.add_argument('--vulkan', action='store_true',
                        help="configure the runtime's Vulkan backend, as Linux and Windows Vulkan engines do")
    parser.add_argument('--vulkan-include', type=Path, help='Vulkan headers for --vulkan (unused by this check)')
    parser.add_argument('--generator', default='Ninja')
    parser.add_argument('--jobs', type=int, default=2)
    parser.add_argument('--cmake-arg', action='append', default=[], help='extra configure argument (repeatable)')
    args = parser.parse_args(argv)
    runtime = (args.runtime or pinned_path('runtime-v212')).resolve()
    lifter = (args.lifter or pinned_path('lifter-ppu-v212')).resolve()
    if not (runtime / 'CMakeLists.txt').is_file():
        raise SystemExit(f'no runtime at {runtime}: run tools/fetch_ps3recomp.py --role runtime-v212')
    root = args.build_dir.resolve()
    lift = root / 'lift'
    record = prepare_lift(lifter, lift)
    print(f'synthetic lift: stages {", ".join(record["stages"])}; hooked units {", ".join(record["changed_outputs"])}')
    for index, variant in enumerate(args.variant or list(VARIANTS)):
        directory = root / variant
        start = time.monotonic()
        configure(directory, runtime, lift, variant, args)
        sources = (directory / 'lab-sources.txt').read_text().strip().split(';')
        if build(directory, 'mag_render_adapter_lab', args.jobs).returncode:
            raise SystemExit(f'{variant}: the lab adapter units failed to compile or link')
        print(f'{variant}: compiled and linked {len(sources)} units in {time.monotonic() - start:.0f} s:')
        for source in sources:
            print('  ' + os.path.relpath(source, ROOT) if Path(source).is_relative_to(ROOT) else '  ' + source)
        if index == 0:
            canary = build(directory, 'mag_render_adapter_lab_canary', args.jobs, capture=True)
            if canary.returncode == 0 or CANARY not in canary.stdout + canary.stderr:
                print(canary.stdout + canary.stderr)
                raise SystemExit('the link options accepted a duplicate definition: this check would miss one')
            print('canary: a duplicate definition fails the link, as it should')
    return 0


if __name__ == '__main__':
    sys.exit(main())
