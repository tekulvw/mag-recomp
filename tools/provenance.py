"""Bind the built runner to its generated image and reviewed framework revision."""
import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.prepare_inputs import (ROOT, sha256_file, verify_hash, data_path, load_framework,
                                  runtime_pin, strict_runtime_revisions)
from tools.targets import DEFAULT_TARGET, TARGET_NAMES, get_target, validate_target_profile
from tools import anim_post_list_wait_hooks as anim_wait, frame_end_free_hooks


def validate_v212_lift_extensions(record: dict, elf_hash: str, *, require_nonlocal: bool = False,
                                  require_movie_capture: bool = False) -> None:
    """Accept only the independently reviewed exact-engine extensions."""
    from tools.v212_ppu_coherent_reads import KEY as coherent_key, validate_record as validate_coherent_record
    if coherent_key in record:validate_coherent_record(record[coherent_key],elf_hash)
    from tools import v212_fov_hooks as fov, v212_wide_hooks as wide
    movie_key='v212_movie_picture_hooks'
    from tools.v212_controls_hooks import KEY as controls_key, validate_record as validate_controls_record
    render_key='v212_render_adapter_hooks'
    reviewed = (movie_key, controls_key, render_key, frame_end_free_hooks.KEY, anim_wait.KEY, fov.KEY, wide.KEY)
    if any(value for key,value in record.items() if 'hooks' in key and key not in reviewed):
        raise ValueError('2.12 cannot use stale v1 lift hooks')
    if fov.KEY in record:
        fov.validate_record(record, elf_hash)
    if wide.KEY in record:
        if fov.KEY not in record or record[wide.KEY] != wide.review_record(elf_hash, record.get('sdk_revision')):
            raise ValueError('Wide view needs the camera call and reviewed scopes')
    if anim_wait.KEY in record:
        anim_wait.validate_record(record, elf_hash)
    if frame_end_free_hooks.KEY in record:
        frame_end_free_hooks.validate_record(record[frame_end_free_hooks.KEY], elf_hash)
    if controls_key in record:validate_controls_record(record[controls_key],elf_hash)
    if render_key in record:
        from tools.v212_render_hooks import validate_record as validate_render_record
        validate_render_record(record[render_key],elf_hash)
    if movie_key in record:
        from tools.v212_movie_picture_hooks import validate_record as validate_movie_record
        validate_movie_record(record[movie_key],elf_hash)
    elif require_movie_capture:
        raise ValueError('2.12 movie playback requires exact reviewed movie picture capture')
    keys={key for key in record if key.startswith('nonlocal')}
    if not keys:
        if require_nonlocal:
            raise ValueError('2.12 native engine requires the reviewed nonlocal control-flow profile')
        return
    if keys != {'nonlocal_control_flow','nonlocal_profile_sha256'}:
        raise ValueError('2.12 nonlocal metadata must bind its exact reviewed profile')
    review=record['nonlocal_control_flow']
    if (not isinstance(review,dict) or not review.get('profile_sha256') or
            record['nonlocal_profile_sha256'] != review['profile_sha256']):
        raise ValueError('2.12 nonlocal profile hash binding is missing or changed')
    from tools.v212_nonlocal_profile import validate_record
    validate_record(review,elf_hash)


def validate_lift(directory: Path, elf_hash: str, target: str = DEFAULT_TARGET) -> dict:
    record=json.loads((directory/'provenance.json').read_text())
    get_target(target)
    if target != DEFAULT_TARGET:
        pin = load_framework()[0].get('ps3recomp', {}).get('lifter-ppu-v212', {})
        if (record.get('target') != target or record.get('lifter_role') != 'lifter-ppu-v212' or
                not pin.get('commit') or record.get('sdk_revision') != pin['commit']):
            raise ValueError('2.12 lift must bind its target and reviewed lifter-ppu-v212 revision')
        validate_v212_lift_extensions(record,elf_hash)
    elif record.get('target', target) != target:
        raise ValueError('Lift belongs to a different retail target')
    if target == DEFAULT_TARGET and ('v212_fov_hooks' in record or 'v212_wide_hooks' in record):
        raise ValueError('2.12 field of view cannot apply to v1')
    if target == DEFAULT_TARGET and 'v212_ppu_coherent_reads' in record:
        raise ValueError('2.12 coherent-read review cannot apply to v1')
    if record.get('status') != 'complete' or record.get('exit_code') != 0 or record.get('audit_exit') != 0:
        raise ValueError('Lift generation and audit must both have completed successfully')
    if record['elf_sha256'] != elf_hash or not record.get('outputs'):
        raise ValueError('Lift identity/output hashes are missing or do not match the selected ELF')
    files={p.name for pattern in ('*.c','*.cpp','*.h') for p in directory.glob(pattern)}
    if files != set(record['outputs']):
        raise ValueError('Generated source set has changed since lifting')
    for name, digest in record['outputs'].items():
        if Path(name).name != name:
            raise ValueError('Generated output name must be a basename')
        verify_hash(directory/name, digest)
    if anim_wait.KEY in record:
        anim_wait.validate_lift(directory, record, elf_hash)
    elif elf_hash == anim_wait.ELF and any('mag_anim_post_list_wait' in path.read_text()
                                          for path in directory.glob('ppu_recomp_*.cpp')):
        raise ValueError('AnimPost list wait lines without provenance')
    if target != DEFAULT_TARGET:
        from tools import v212_fov_hooks as fov, v212_wide_hooks as wide
        if elf_hash == fov.ELF:
            fov.validate_lift(directory, record, elf_hash)
            wide.validate_lift(directory, record, elf_hash)
    if frame_end_free_hooks.KEY in record:
        frame_end_free_hooks.validate_lift(directory, record, elf_hash)
    if target != DEFAULT_TARGET and 'v212_ppu_coherent_reads' in record:
        from tools.v212_ppu_coherent_reads import validate_header
        validate_header((directory/'ppu_recomp.h').read_bytes().decode('utf-8'),record['v212_ppu_coherent_reads'])
    if target != DEFAULT_TARGET and 'v212_movie_picture_hooks' in record:
        from tools.v212_movie_picture_hooks import instrument_source as instrument_movie
        review=record['v212_movie_picture_hooks']
        census={name:0 for name in review['generated_body_sha256']}
        for path in directory.glob('ppu_recomp_*.cpp'):
            source=path.read_text()
            if instrument_movie(source) != source:
                raise ValueError('2.12 movie capture metadata is missing original source instrumentation')
            for name in census:
                census[name] += source.count('void func_'+name+'(ppu_context* ctx) {')
        if any(count != 1 for count in census.values()):
            raise ValueError('2.12 movie capture needs both exact original bodies once')
    return record


def validate_receipt(binary: Path, elf_hash: str, target: str = DEFAULT_TARGET) -> dict:
    record=json.loads(binary.with_suffix('.receipt.json').read_text())
    get_target(target)
    if record.get('target', DEFAULT_TARGET) != target:
        raise ValueError('Native receipt belongs to a different retail target')
    if target != DEFAULT_TARGET and (record.get('experimental') is not True or record.get('not_runtime_verified') is not True):
        raise ValueError('2.12 receipt must retain experimental/unverified scope')
    if record['elf_sha256'] != elf_hash:
        raise ValueError('Native binary was built for a different ELF')
    if target != DEFAULT_TARGET and record.get('movie_playback') and record.get('image_name') == 'mage_g':
        validate_v212_lift_extensions(record.get('lift_provenance',{}),elf_hash,
                                     require_nonlocal=True,require_movie_capture=True)
    verify_hash(binary, record['binary_sha256'])
    return record


def validate_generated(directory: Path, profile: dict, kind: str, target: str = DEFAULT_TARGET) -> dict:
    record=json.loads((directory/'provenance.json').read_text())
    if record.get('status') != 'complete':
        raise ValueError('Generated module must be complete')
    if kind == 'spu':
        count=record.get('unsupported_count')
        if type(count) is not int or count < 0:
            raise ValueError('SPU generation must report its unsupported count')
        if profile.get('executed_todo_policy') == 'halt':
            if record.get('executed_todo_policy') != 'halt' or record.get('guarded_todo_count') != count:
                raise ValueError('Engine SPU unsupported sites must all halt')
            if profile.get('expected_unsupported_count') != count:
                raise ValueError('Engine SPU unsupported census differs from its reviewed profile')
            if 'training_task' in profile:
                image_counts=[]
                for key,name in [('policy','policy_unsupported_count'),('training_task','training_unsupported_count'),
                                 ('queued_training_task','queued_training_unsupported_count')]:
                    if key not in profile:continue
                    value=record.get(name)
                    if type(value) is not int or value<0 or value!=profile[key]['expected_unsupported_count']:
                        raise ValueError('Engine SPU image unsupported census differs: '+key)
                    image_counts.append(value)
                if sum(image_counts)!=count:
                    raise ValueError('Engine SPU image censuses do not match the aggregate')
        elif count != 0:
            raise ValueError('SPU generation must complete without unsupported code')
    if kind == 'firmware' and record.get('executed_todo_policy') != 'halt':
        raise ValueError('Firmware lift must stop at executed unsupported code')
    if record.get('profile') != profile or not record.get('outputs'):
        raise ValueError('Generated image/profile identity does not match this build')
    # Output names are relative paths. Compare them in one separator form, so a
    # module generated on one host validates on another (Windows writes '\\').
    files={p.relative_to(directory).as_posix() for p in directory.rglob('*')
           if p.is_file() and p.suffix in ('.c','.h','.cpp')}
    if files != {name.replace('\\','/') for name in record['outputs']}:
        raise ValueError('Generated source set has changed')
    for name,digest in record['outputs'].items():
        path=directory/name.replace('\\','/')
        if path.is_symlink() or not path.resolve().is_relative_to(directory.resolve()):
            raise ValueError('Generated source must stay inside its output directory')
        verify_hash(path,digest)
    return record


def validate_spu(directory: Path, profile: dict, target: str = DEFAULT_TARGET) -> dict:
    if target != DEFAULT_TARGET:
        from tools.v212_spu_prepare import check
        return check(directory)[0]
    return validate_generated(directory,profile,'spu')


def validate_modules(image: dict, image_name: str, spu: Path | None,
                     firmware: Path | None, target: str = DEFAULT_TARGET) -> dict:
    if target != DEFAULT_TARGET:
        selected = get_target(target)
        expected = {Path(name).stem: pair[1] for name, pair in selected.executables.items()}
        if image.get('elf_sha256') != expected.get(image_name):
            raise ValueError('2.12 module carrier does not match selected image')
        result = {'launcher_network_hooks': False}
        if spu is not None:
            from tools.v212_spu_prepare import check
            result['spu_provenance'] = check(spu)[0]
        if firmware is not None:
            # This explicitly shared firmware profile is independently hash-bound;
            # no v1 title SPU/engine profile or title address is applied here.
            profile = json.loads((ROOT/'profiles/retail-v1.0-firmware.json').read_text())
            result['firmware_provenance'] = validate_generated(firmware, profile, 'firmware', target)
        return result
    result={'launcher_network_hooks': image_name == 'EBOOT' and firmware is not None}
    if spu is None and firmware is None:
        return result
    if image_name == 'mage_g':
        review_path=ROOT/'profiles/retail-v1.0-engine-modules.json'
        if not review_path.is_file():
            raise ValueError('Engine module review is required')
        review=json.loads(review_path.read_text())
        if review.get('image_name') != image_name or review.get('elf_sha256') != image['elf_sha256']:
            raise ValueError('Engine module review does not match selected image')
        # A matching dispatch fingerprint is insufficient: bind every embedded
        # SPU byte to the already audited worker and the selected full ELF hash.
        profile=json.loads((ROOT/'profiles/retail-v1.0-spu.json').read_text())
        worker=data_path(profile['image']);verify_hash(worker,profile['image_sha256'])
        embedded=review['embedded_spu']
        if (embedded['sha256'] != profile['image_sha256'] or
                embedded['size'] != profile['image_bytes'] or
                embedded['offset'] < 0 or worker.stat().st_size != embedded['size']):
            raise ValueError('Engine embedded SPU identity/size does not match audited worker')
        with Path(image['elf']).open('rb') as stream:
            stream.seek(embedded['offset']); data=stream.read(embedded['size'])
        if len(data) != embedded['size'] or hashlib.sha256(data).hexdigest() != embedded['sha256']:
            raise ValueError('Engine embedded SPU bytes do not match audited worker')
        result['module_review']=review
    for kind,directory in [('spu',spu),('firmware',firmware)]:
        if directory is None:
            continue
        profile_path=ROOT/f'profiles/retail-v1.0-{kind}.json'
        if image_name == 'mage_g':
            specific=review.get('image_profiles',{}).get(kind)
            if specific:
                expected=f'profiles/retail-v1.0-engine-{kind}.json'
                if specific.get('path') != expected:
                    raise ValueError('Engine module profile path is not the reviewed image profile')
                profile_path=ROOT/expected
                if specific.get('sha256') != sha256_file(profile_path):
                    raise ValueError('Engine module review does not match image-specific '+kind+' profile')
            elif review.get('shared_profiles',{}).get(kind) != sha256_file(profile_path):
                raise ValueError('Engine module review does not match shared '+kind+' profile')
        profile=json.loads(profile_path.read_text())
        if image_name == 'mage_g' and review.get('image_profiles',{}).get(kind):
            if profile.get('image_name') != image_name or profile.get('elf_sha256') != image['elf_sha256']:
                raise ValueError('Engine module profile does not match the selected ELF')
        result[kind+'_provenance']=validate_generated(directory,profile,kind)
    return result


def validate_build_image(recomp: Path, image_name: str = 'EBOOT',
                         firmware: Path | None = None,
                         spu: Path | None = None, target: str = DEFAULT_TARGET) -> tuple[dict, dict]:
    if image_name not in ('EBOOT', 'mage_g'):
        raise ValueError('Image must be EBOOT or mage_g')
    definition = get_target(target)
    manifest = json.loads(data_path(definition.profile).read_text())
    if target != DEFAULT_TARGET:
        validate_target_profile(manifest, target)
    image = manifest['images'][image_name]
    verify_hash(Path(image['elf']), image['elf_sha256'])
    lift=validate_lift(recomp, image['elf_sha256'], target)
    if target != DEFAULT_TARGET and image_name == 'mage_g':
        validate_v212_lift_extensions(lift,image['elf_sha256'],require_nonlocal=True)
    if firmware is not None or spu is not None:
        validate_modules(image,image_name,spu,firmware,target)
    return image,lift


def extension_record(extras: dict | None) -> dict:
    """Hash each extension input: a file's SHA-256, or every file of a directory."""
    record = {}
    for name, path in (extras or {}).items():
        if not re.fullmatch('[a-z0-9_-]+', name):
            raise ValueError(f'Receipt extra name must be lowercase [a-z0-9_-]: {name!r}')
        path = Path(path)
        if path.is_file():
            record[name] = {'sha256': sha256_file(path)}
        elif path.is_dir():
            record[name] = {'files': {p.relative_to(path).as_posix(): sha256_file(p) for p in sorted(path.rglob('*')) if p.is_file()}}
        else:
            raise ValueError(f'Receipt extra {name} is missing: {path}')
    return record


def runtime_identity(sdk: Path, framework: dict, framework_path: Path,
                     candidate: Path | None = None, target: str = DEFAULT_TARGET) -> dict:
    """Validate normal pins, or an explicit source-bound experimental exception.

    The candidate manifest is a local build input, not a change to the normal
    framework allowlist and not evidence of runtime acceptance.
    """
    get_target(target)
    revision=subprocess.check_output(['git','-C',str(sdk),'rev-parse','HEAD'],text=True).strip()
    status=['git','-C',str(sdk),'status','--porcelain']
    status.append('--untracked-files=no' if candidate is None and target == DEFAULT_TARGET
                  else '--untracked-files=all')
    dirty=subprocess.check_output(status,text=True)
    if dirty:
        raise ValueError('Runtime SDK must be clean')
    result=dict(sdk_revision=revision, sdk_path=str(sdk))
    if candidate is None:
        role, pin = runtime_pin(framework, target)
        if target != DEFAULT_TARGET:
            if revision != pin['commit']:
                raise ValueError('2.12 requires the exact reviewed runtime role revision')
            result['sdk_role'] = role
        elif revision not in framework['allowed_runtime_revisions']:
            raise ValueError('Runtime SDK must be recorded in profiles/framework.json')
        return result
    data=json.loads(candidate.read_text())
    tree=subprocess.check_output(['git','-C',str(sdk),'rev-parse','HEAD^{tree}'],text=True).strip()
    if (data.get('schema_version') != 1 or not isinstance(data.get('purpose'),str)
            or not data['purpose'].strip() or data.get('sdk_revision') != revision
            or data.get('sdk_tree') != tree
            or data.get('framework_sha256') != sha256_file(framework_path)):
        raise ValueError('Runtime candidate does not match SDK revision/tree and framework baseline')
    if target != DEFAULT_TARGET:
        base = framework['ps3recomp']['runtime']['commit']
        if (data.get('target') != target or data.get('base_runtime_revision') != base
                or base not in strict_runtime_revisions(framework)
                or data.get('integration_branch') != 'codex/retail-v2.12'
                or not re.fullmatch(r'https://github\.com/tekulvw/ps3recomp/pull/[1-9][0-9]*',
                                    str(data.get('source_pr', '')))):
            raise ValueError('2.12 runtime candidate requires its target, reviewed base and integration source PR')
        if subprocess.run(['git', '-C', str(sdk), 'merge-base', '--is-ancestor', base, revision],
                          capture_output=True).returncode != 0:
            raise ValueError('2.12 runtime candidate must descend from the reviewed runtime baseline')
    result['runtime_candidate']=dict(experimental=True, purpose=data['purpose'], sdk_tree=tree,
        manifest_path=str(candidate.resolve()), manifest_sha256=sha256_file(candidate),
        framework_sha256=data['framework_sha256'])
    if target != DEFAULT_TARGET:
        result['runtime_candidate'].update(target=target, base_runtime_revision=base,
            integration_branch=data['integration_branch'], source_pr=data['source_pr'])
    return result


def validate_runtime_record(receipt: dict, framework: dict, framework_path: Path,
                            target: str = DEFAULT_TARGET) -> dict:
    """Recheck normal target authority or an independently bound source candidate."""
    candidate = receipt.get('runtime_candidate')
    if candidate is not None:
        if (not isinstance(candidate, dict) or
                candidate.get('base_runtime_revision') not in strict_runtime_revisions(framework)):
            raise ValueError('Runtime candidate base must support both strict failure policies')
        manifest = Path(candidate['manifest_path'])
        verify_hash(manifest, candidate['manifest_sha256'])
        actual = runtime_identity(Path(receipt['sdk_path']), framework, framework_path, manifest, target)
        if actual.get('runtime_candidate') != candidate:
            raise ValueError('Runtime candidate identity changed since build')
    else:
        if receipt['sdk_revision'] not in strict_runtime_revisions(framework, target):
            raise ValueError('Runtime must support the selected target strict failure policies')
        actual = runtime_identity(Path(receipt['sdk_path']), framework, framework_path, target=target)
        if target != DEFAULT_TARGET and (receipt.get('sdk_role') != actual.get('sdk_role') or
                receipt.get('framework', {}).get('sha256') != sha256_file(framework_path)):
            raise ValueError('Runtime role or framework identity changed since build')
    if actual['sdk_revision'] != receipt['sdk_revision'] or actual['sdk_path'] != receipt['sdk_path']:
        raise ValueError('Runtime SDK identity changed since build')
    from tools.v212_ppu_coherent_reads import validate_runtime_capability
    coherent=validate_runtime_capability(Path(receipt['sdk_path']),receipt.get('lift_provenance',{}),
        target=target,image=receipt.get('image_name'))
    if coherent != receipt.get('ppu_coherent_reads_runtime'):
        raise ValueError('Coherent-read runtime review changed since build')
    return actual


def record_build(binary: Path, sdk: Path, recomp: Path, spu: Path | None = None,
                 firmware: Path | None = None, image_name: str = 'EBOOT', extras: dict | None = None,
                 runtime_candidate: Path | None = None, movie_playback: bool = False,
                 x86_level: str | None = None, target: str = DEFAULT_TARGET) -> dict:
    image,lift=validate_build_image(recomp,image_name,target=target)
    if target != DEFAULT_TARGET and image_name == 'mage_g' and movie_playback:
        validate_v212_lift_extensions(lift,image['elf_sha256'],require_movie_capture=True)
    framework,framework_path=load_framework()
    runtime=runtime_identity(sdk,framework,framework_path,runtime_candidate,target)
    from tools.v212_ppu_coherent_reads import validate_runtime_capability
    coherent=validate_runtime_capability(sdk,lift,target=target,image=image_name)
    extensions=extension_record(extras)
    record=dict(binary_sha256=sha256_file(binary), image_name=image_name, elf_sha256=image['elf_sha256'],
                **runtime, lift_provenance=lift,
                runner_sources={str(p.relative_to(ROOT)):sha256_file(p) for p in
                                [ROOT/'CMakeLists.txt', *sorted((ROOT/'src').glob('*'))] if p.is_file()},
                framework=dict(path=str(framework_path), sha256=sha256_file(framework_path)))
    if extensions:
        record['extensions']=extensions
    if movie_playback:
        # Built with the runtime's FFmpeg movie decoder; runners enable the playback switches.
        record['movie_playback']=True
    if x86_level is not None:
        # x86-64 Linux and Windows builds: the code generation level MAG_X86_LEVEL selected.
        if x86_level not in ('v4','v3','baseline'):
            raise ValueError(f'Unknown x86-64 level: {x86_level!r}')
        record['x86_level']=x86_level
    if coherent is not None:record['ppu_coherent_reads_runtime']=coherent
    if target != DEFAULT_TARGET:
        record.update(target=target, experimental=True, not_runtime_verified=True)
        if extras and 'v212-pace-prepared' in extras:
            from tools.v212_pace_prepare import check
            record['pace_provenance'] = check(Path(extras['v212-pace-prepared']))[0]
    record.update(validate_modules(image,image_name,spu,firmware,target))
    if target != DEFAULT_TARGET and image_name == 'EBOOT':
        record['launcher_network_hooks'] = 'v212-launcher-profile' in extensions and 'v212-launcher-hooks' in extensions
    if target != DEFAULT_TARGET and image_name == 'mage_g':
        enabled='v212-engine-network-profile' in extensions and 'v212-engine-network-hooks' in extensions
        if enabled:
            from tools.v212_engine_profile import verify_engine
            record['engine_network_profile'] = verify_engine(Path(image['elf']))
        record['engine_network_hooks'] = enabled
    binary.with_suffix('.receipt.json').write_text(json.dumps(record,indent=2)+'\n')
    return record


def expand_arguments_file(argv: list[str]) -> list[str]:
    """Replace --arguments-file FILE with the arguments in FILE: UTF-8, one per line, each taken
    literally. cmake/MagProvenance.cmake passes the build's arguments this way, because Windows
    batch files mangle a command line past 8191 characters."""
    if '--arguments-file' not in argv[:-1]:
        return argv
    at=argv.index('--arguments-file')
    lines=Path(argv[at+1]).read_bytes().decode('utf-8').replace('\r\n','\n').removesuffix('\n')
    return [*argv[:at], *(lines.split('\n') if lines else []), *argv[at+2:]]


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--arguments-file',metavar='FILE',help='Read further arguments from a UTF-8 file, one per line')
    parser.add_argument('--binary',type=Path)
    parser.add_argument('--sdk',type=Path)
    parser.add_argument('--recomp',type=Path,required=True)
    parser.add_argument('--image',choices=['EBOOT','mage_g'],default='EBOOT')
    parser.add_argument('--target',choices=TARGET_NAMES,default=DEFAULT_TARGET)
    parser.add_argument('--validate-image',action='store_true',help='Validate the selected ELF and lift without creating a receipt')
    parser.add_argument('--validate-runtime',action='store_true',help='Validate runtime identity without creating a receipt')
    parser.add_argument('--runtime-candidate',type=Path,help='Explicit experimental SDK revision/tree manifest; normal pins stay unchanged')
    parser.add_argument('--spu',type=Path)
    parser.add_argument('--firmware',type=Path)
    parser.add_argument('--receipt-extra',action='append',default=[],metavar='NAME=PATH',help='Record an extension input in the receipt')
    parser.add_argument('--movie-playback',action='store_true',help='The binary was built with the runtime FFmpeg movie decoder')
    parser.add_argument('--x86-level',choices=['v4','v3','baseline'],help='The x86-64 code generation level the binary was built at')
    args=parser.parse_args(expand_arguments_file(sys.argv[1:]))
    if args.validate_runtime:
        if args.sdk is None:
            parser.error('--sdk is required to validate runtime identity')
        framework,framework_path=load_framework()
        runtime_identity(args.sdk,framework,framework_path,args.runtime_candidate,args.target)
        if args.target != DEFAULT_TARGET:
            _,lift=validate_build_image(args.recomp,args.image,target=args.target)
            from tools.v212_ppu_coherent_reads import validate_runtime_capability
            validate_runtime_capability(args.sdk,lift,target=args.target,image=args.image)
    elif args.validate_image:
        validate_build_image(args.recomp,args.image,args.firmware,args.spu,args.target)
    else:
        if args.binary is None or args.sdk is None:
            parser.error('--binary and --sdk are required when recording a build')
        extras={}
        for item in args.receipt_extra:
            name,sep,value=item.partition('=')
            if not sep: parser.error('--receipt-extra needs NAME=PATH')
            extras[name]=Path(value)
        record_build(args.binary,args.sdk,args.recomp,args.spu,args.firmware,args.image,extras,args.runtime_candidate,
                     args.movie_playback,args.x86_level,args.target)
