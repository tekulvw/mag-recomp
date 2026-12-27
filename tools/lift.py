"""Generate one image into a fresh directory and retain the audit evidence."""
import argparse
import importlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.prepare_inputs import ROOT, sha256_file, verify_hash, data_path, load_framework
from tools import prepare_inputs
from tools.inventory import check_sdk, SDK_REVISION
from tools.targets import (DEFAULT_TARGET, TARGET_NAMES, get_target,
                           validate_target_profile, validate_target_output)
from tools.movie_picture_hooks import instrument_source, RETAIL_ELF
from tools.graphics_trace_hooks import instrument_source as instrument_graphics
from tools import anim_post_list_wait_hooks as anim_wait, frame_end_free_hooks


def guard_generated_source(source: str, retail_entry: bool = True) -> str:
    source = '#include <stdio.h>\n#include <stdlib.h>\n' + source
    source = re.sub(r'(/\* (?:TODO:.*?|unresolved target.*?) \*/);?',
                    lambda m: m[1] + ' do { fprintf(stderr, "[mag] unsupported lifted code in %s\\n", __func__); _Exit(86); } while (0);', source)
    entry = 'void func_00010230(ppu_context* ctx) {'
    if retail_entry:
        source = source.replace(entry, entry + '\n        fprintf(stderr, "[mag] retail_entry 0x00010230\\n");', 1)
    return source


def run_generator(command: list, output_dir: Path) -> dict:
    if output_dir.exists() and any(output_dir.iterdir()):
        raise FileExistsError(f'Use a fresh output directory: {output_dir}')
    output_dir.mkdir(parents=True, exist_ok=True)
    with (output_dir/'generation.log').open('w') as log:
        result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT)
    if result.returncode or not (output_dir/'ppu_recomp.h').is_file() or not list(output_dir.glob('*.cpp')) + list(output_dir.glob('*.c')):
        raise RuntimeError(f'Generation incomplete (exit {result.returncode}); see {output_dir}/generation.log')
    return dict(command=command, exit_code=result.returncode)


def validate_nonlocal_profile(profile_path: Path, sdk_root: Path, elf_path: Path, image_name: str) -> tuple[Path, dict]:
    """Keep optional control-flow configuration tied to one reviewed image/tool."""
    profile=json.loads(profile_path.read_text())
    if profile.get('image_name') != image_name:
        raise ValueError('Nonlocal profile belongs to a different image')
    verify_hash(elf_path,profile['elf_sha256'])
    name=profile['configuration']
    if Path(name).name != name or not name:
        raise ValueError('Nonlocal configuration must be a local basename')
    config=profile_path.parent/name
    if config.is_symlink() or not config.is_file():
        raise ValueError('Nonlocal configuration must be a regular local file')
    verify_hash(config,profile['configuration_sha256'])
    framework=load_framework()[0]
    revision=subprocess.check_output(['git','-C',str(sdk_root),'rev-parse','HEAD'],text=True).strip()
    dirty=subprocess.check_output(['git','-C',str(sdk_root),'status','--porcelain','--untracked-files=no'],text=True)
    if revision != profile['sdk_revision'] or revision not in framework.get('allowed_lifter_revisions',[]) or dirty:
        raise ValueError('Nonlocal generation requires its clean reviewed SDK revision')
    return config,profile


def load_hooks(names) -> list:
    """Import extension hook modules; each must expose instrument_source(source) -> source."""
    hooks = []
    for name in names:
        module = importlib.import_module(name)
        if not callable(getattr(module, 'instrument_source', None)):
            raise ValueError(f'Lift hook {name} has no instrument_source(source)')
        hooks.append((name, module))
    return hooks


def apply_hooks(source: str, hooks) -> str:
    for name, module in hooks:
        source = module.instrument_source(source)
        if not isinstance(source, str):
            raise ValueError(f'Lift hook {name} returned {type(source).__name__}, not source text')
    return source


def hook_records(hooks) -> list:
    return [{'module': name, 'path': module.__file__, 'sha256': sha256_file(Path(module.__file__))} for name, module in hooks]


def generate_lift(elf_path: Path, functions_path: Path, imports_path: Path, sdk_root: Path, output_dir: Path, nonlocal_profile: Path | None = None, hooks=(), target: str = DEFAULT_TARGET, coherent_reads_profile: Path | None = None) -> dict:
    if coherent_reads_profile is not None and (target != 'retail-v2.12' or elf_path.stem != 'mage_g'):
        raise ValueError('Coherent-read profile is reviewed only for the2.12 engine')
    definition = get_target(target)
    validate_target_output(output_dir, target, workspace=prepare_inputs.WORKSPACE)
    if target != DEFAULT_TARGET and hooks:
        raise ValueError('The selected target cannot use v1 lift hooks')
    if target != DEFAULT_TARGET and nonlocal_profile is not None and elf_path.stem != 'mage_g':
        raise ValueError('2.12 nonlocal control flow is reviewed only for the exact engine')
    extension_hooks = load_hooks(hooks)
    config=None; control_profile=None; generator_revision=SDK_REVISION
    if target != DEFAULT_TARGET:
        generator_role = 'lifter-ppu-v212'
        pin = load_framework()[0].get('ps3recomp', {}).get(generator_role)
        if not pin:
            raise ValueError('The selected target requires its reviewed lifter-ppu-v212 SDK role')
        generator_revision = pin['commit']
        check_sdk(sdk_root, expected_revision=generator_revision, role=generator_role)
        if nonlocal_profile is not None:
            from tools.v212_nonlocal_profile import validate_profile
            config,control_profile=validate_profile(nonlocal_profile,sdk_root,elf_path,elf_path.stem)
    elif nonlocal_profile is None:
        check_sdk(sdk_root)
    else:
        config,control_profile=validate_nonlocal_profile(nonlocal_profile,sdk_root,elf_path,elf_path.stem)
        generator_revision=control_profile['sdk_revision']
    manifest = json.loads(data_path(definition.profile).read_text())
    validate_target_profile(manifest, target)
    image = manifest['images'][elf_path.stem]
    verify_hash(elf_path, image['elf_sha256'])
    movie_review=None
    if target != DEFAULT_TARGET and elf_path.stem == 'mage_g':
        from tools.v212_movie_picture_hooks import verify_source as verify_movie_source
        movie_review=verify_movie_source(elf_path.read_bytes())
    summary = json.loads((functions_path.parent/'summary.json').read_text())
    if target != DEFAULT_TARGET and (summary.get('target') != target or summary.get('image') != elf_path.stem):
        raise ValueError('Inventory target/image does not match the selected target')
    if summary['elf_sha256'] != image['elf_sha256'] or summary['sdk_revision'] != SDK_REVISION:
        raise ValueError('Inventory identity does not match current image/framework')
    manifests=summary.get('manifests',{})
    if not manifests.get('functions_sha256') or not manifests.get('imports_sha256'):
        raise ValueError('Inventory is missing function/import manifest hashes; regenerate it')
    verify_hash(functions_path, manifests['functions_sha256'])
    verify_hash(imports_path, manifests['imports_sha256'])
    coherent_review=None
    if coherent_reads_profile is not None:
        from tools.v212_ppu_coherent_reads import review_record
        coherent_review=review_record(coherent_reads_profile)
        if (image['elf_sha256'] != coherent_review['elf_sha256'] or
                generator_revision != coherent_review['lifter_revision'] or
                sha256_file(sdk_root/'tools/ppu_lifter.py') != coherent_review['lifter_tool_sha256']):
            raise ValueError('Coherent-read profile must bind the exact engine and e019 generator')
    result = run_generator([sys.executable, str(sdk_root/'tools/ppu_lifter.py'), str(elf_path),
                            '--functions', str(functions_path), '--hle-stubs', str(imports_path),
                            '--code-end', summary['code_end'], '--jobs', '2', '--output', str(output_dir)] +
                           (['--nonlocal-control-flow',str(config)] if config else []), output_dir)
    result.update(elf_sha256=sha256_file(elf_path), functions_sha256=sha256_file(functions_path),
                  imports_sha256=sha256_file(imports_path), sdk_revision=generator_revision,
                  analysis_sdk_revision=SDK_REVISION)
    if target != DEFAULT_TARGET:
        result['target'] = target
        result['lifter_role'] = generator_role
    if control_profile is not None:
        result['nonlocal_control_flow']=control_profile
        result['nonlocal_profile_sha256']=sha256_file(nonlocal_profile)
    movie_census={name:0 for name in movie_review['generated_body_sha256']} if movie_review else {}
    frame_end = frame_end_free_hooks.site(image['elf_sha256']) is not None
    frame_end_bodies = 0
    camera = False
    if target != DEFAULT_TARGET and elf_path.stem == 'mage_g':
        from tools import v212_fov_hooks as fov, v212_wide_hooks as wide
        camera = image['elf_sha256'] == fov.ELF
    if camera:
        result[fov.KEY] = fov.review_record(image['elf_sha256'], generator_revision)
        result[wide.KEY] = wide.review_record(image['elf_sha256'], generator_revision)
    camera_calls = 0
    anim = image['elf_sha256'] == anim_wait.ELF
    if anim:
        result[anim_wait.KEY] = anim_wait.review_record(image['elf_sha256'], generator_revision)
    anim_bodies = 0
    for path in output_dir.glob('ppu_recomp_*.cpp'):
        source=guard_generated_source(path.read_text(), retail_entry=target == DEFAULT_TARGET)
        if movie_review is not None:
            from tools.v212_movie_picture_hooks import instrument_source as instrument_v212_movie
            for name in movie_census:
                movie_census[name] += source.count('void func_'+name+'(ppu_context* ctx) {')
            source=instrument_v212_movie(source)
        if frame_end:
            frame_end_bodies += frame_end_free_hooks.holds_site(source, image['elf_sha256'])
            source = frame_end_free_hooks.instrument_source(source, image['elf_sha256'])
        if anim:
            source = anim_wait.instrument_source(source, image['elf_sha256'])
            anim_bodies += source.count(anim_wait.BEFORE)
        if camera:
            source = fov.instrument_source(source, image['elf_sha256'])
            camera_calls += source.count(fov.BEFORE)
            source = wide.instrument_source(source, image['elf_sha256'])
        path.write_text(apply_hooks(instrument_graphics(instrument_source(source)), extension_hooks) if target == DEFAULT_TARGET and image['elf_sha256']==RETAIL_ELF else source)
    if camera:
        wide.validate_lift(output_dir, result, image['elf_sha256'])
    if camera and camera_calls != 1:
        raise ValueError('Field of view requires exactly one camera call')
    if anim and anim_bodies != 1:
        raise ValueError('AnimPost list wait needs the reviewed call exactly once')
    if frame_end:
        if frame_end_bodies != 1:
            raise ValueError('The frame-end job free hook needs the exact original body once')
        result[frame_end_free_hooks.KEY] = frame_end_free_hooks.review_record(image['elf_sha256'])
    if movie_review is not None:
        if any(count != 1 for count in movie_census.values()):
            raise ValueError('2.12 movie capture needs both exact original bodies once')
        result['v212_movie_picture_hooks']=movie_review
    if coherent_review is not None:
        from tools.v212_ppu_coherent_reads import instrument_header, KEY
        header=output_dir/'ppu_recomp.h'
        # The generator writes text-mode CRLF on Windows; the reviewed preimage is LF.
        source=header.read_bytes().decode('utf-8').replace('\r\n','\n')
        header.write_bytes(instrument_header(source,coherent_reads_profile).encode())
        result[KEY]=coherent_review
    result['postprocessing'] = ('Fail at executed TODO/unresolved code; tools/lift.py' if target != DEFAULT_TARGET else
                                'Fail at executed TODO/unresolved code; log verified retail entry function; tools/lift.py')
    if target == DEFAULT_TARGET and image['elf_sha256']==RETAIL_ELF:
        result['movie_picture_hooks']=dict(tool_sha256=sha256_file(ROOT/'tools/movie_picture_hooks.py'),elf_sha256=RETAIL_ELF)
    if extension_hooks and target == DEFAULT_TARGET and image['elf_sha256']==RETAIL_ELF:
        # Hooks run only on the retail image, so they are recorded only there.
        result['extension_hooks'] = hook_records(extension_hooks)
    result['generator_sha256'] = sha256_file(Path(__file__))
    result['outputs'] = {p.name:sha256_file(p) for pattern in ('*.c','*.cpp','*.h')
                         for p in sorted(output_dir.glob(pattern))}
    audit_cmd = [sys.executable, str(sdk_root/'tools/lift_audit.py'), '--elf', str(elf_path),
                 '--functions', str(functions_path), '--recomp-dir', str(output_dir),
                 '--baseline', str(output_dir/'audit-baseline.txt'), '--update-baseline']
    with (output_dir/'audit.log').open('w') as log:
        audit = subprocess.run(audit_cmd, stdout=log, stderr=subprocess.STDOUT)
    result.update(audit_command=audit_cmd, audit_exit=audit.returncode,
                  status='complete' if audit.returncode == 0 else 'failed',
                  audit_meaning='Census baseline only, not an assertion of correctness or zero hazards.')
    (output_dir/'provenance.json').write_text(json.dumps(result, indent=2)+'\n')
    if audit.returncode:
        raise RuntimeError('Lift audit failed; inspect audit.log')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image', choices=['EBOOT','mage_g'], default='EBOOT')
    parser.add_argument('--target', choices=TARGET_NAMES, default=DEFAULT_TARGET)
    parser.add_argument('--sdk', type=Path, default=os.environ.get('PS3RECOMP_DIR'), required='PS3RECOMP_DIR' not in os.environ,
                        help='ps3recomp checkout (default: $PS3RECOMP_DIR)')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--nonlocal-profile', type=Path, help='Exact-image configuration for reviewed nonlocal control flow')
    parser.add_argument('--coherent-reads-profile',type=Path,help='Reviewed engine-only e019 header transform for201 marked-line reads')
    parser.add_argument('--hook', action='append', default=[], help='Extension hook module applied after the built-in hooks (repeatable)')
    a=parser.parse_args()
    definition=get_target(a.target)
    image=json.loads(data_path(definition.profile).read_text())['images'][a.image]
    analysis=data_path(definition.analysis)/a.image
    out=a.output or data_path(definition.generated)/a.image
    hooks = a.hook + [h for h in os.environ.get('MAG_LIFT_HOOKS', '').split(os.pathsep) if h]
    generate_lift(Path(image['elf']), analysis/'reviewed-functions.json', analysis/f'{a.image}.imports.json', a.sdk, out, a.nonlocal_profile, hooks, target=a.target, coherent_reads_profile=a.coherent_reads_profile)
    print('Generated and audited', out)
