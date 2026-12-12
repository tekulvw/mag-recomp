"""Reviewed engine-only generated-header integration for SDK marked-line reads."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys

if __package__ in (None,''):
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

ROOT=Path(__file__).resolve().parents[1]
PROFILE=ROOT/'profiles/retail-v2.12-ppu-coherent-reads.json'
PROFILE_SHA256='40b970907e402f3159a2182c239af081405e028c70b1b9ddccd3a5ff4b438efc'
KEY='v212_ppu_coherent_reads'
ELF_SHA256='705a6ec6a25458b2401b869e75e2904597304e2c06d9534a171a1dcd54aca2b3'
LIFTER_REVISION='e01945ed11bb63989066e0be9e711b4d33621013'
PATTERNS={
    'inline_predicate':re.compile(r'^static inline int vm_inl_ok\([^\n]*\)\n\{.*?^\}',re.M|re.S),
    'raw_load':re.compile(r'^#define VM_RAW_LD\(T, ea\)[^\n]*',re.M),
    'raw_quadword':re.compile(r'^static inline void vm_raw_ld16\([^\n]*\).*?^.*?\}',re.M|re.S)}
INCLUDE='''/* Reviewed retail2.12 engine marked-line read integration. */
#include "spu_ppu_read.h"
#if !defined(PS3_SPU_PPU_READ_VERSION) || PS3_SPU_PPU_READ_VERSION != 1
#error "retail2.12 coherent reads require reviewed SDK read API version1"
#endif
#include <stdlib.h>
static inline void mag_v212_ppu_read_copy(uint32_t ea, const void* src, void* dst, uint32_t size)
{
    if (ps3_spu_ppu_read_copy(ea, src, dst, size) != 0) abort();
}
'''
PREDICATE=' && !ps3_spu_ppu_read_marked(ea, n)'
RAW_BRANCH='if (ps3_spu_ppu_read_marked((uint32_t)(_p - vm_base), sizeof(T))) mag_v212_ppu_read_copy((uint32_t)(_p - vm_base), _p, &_v, sizeof(T)); else '
QUAD_BRANCH='\n    if (ps3_spu_ppu_read_marked((uint32_t)ea, 16)) { mag_v212_ppu_read_copy((uint32_t)ea, vm_base + (uint32_t)ea, dst, 16); return; }'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def load_profile(path=None):
    path=Path(path) if path is not None else PROFILE
    if path.is_symlink() or not path.is_file() or digest(path.read_bytes())!=PROFILE_SHA256:
        raise ValueError('2.12 coherent-read profile identity mismatch')
    return json.loads(path.read_text())


def review_record(profile_path=None):
    return dict(load_profile(profile_path),profile_sha256=PROFILE_SHA256,
                tool_sha256=digest(Path(__file__).read_bytes()))


def validate_record(record,elf_hash):
    if elf_hash!=ELF_SHA256 or json.dumps(record,sort_keys=True)!=json.dumps(review_record(),sort_keys=True):
        raise ValueError('2.12 coherent-read review identity mismatch')
    return dict(record)


def _original(source):
    return source.replace(INCLUDE,'').replace(PREDICATE,'').replace(RAW_BRANCH,'').replace(QUAD_BRANCH,'')


def _instrument_generic_header(source,fragments):
    """Canonical public SDK fragments only; this pure helper writes no files."""
    original=_original(source)
    changed=original
    for name,pattern in PATTERNS.items():
        found=list(pattern.finditer(original))
        if len(found)!=1 or digest(found[0].group().encode())!=fragments[name]:
            raise ValueError('Unknown/duplicate e019 coherent-read header fragment: '+name)
        before=found[0].group()
        if name=='inline_predicate':
            if before.count('<= ppu_vm_size);')!=1:raise ValueError('Inline predicate shape mismatch')
            after=before.replace('<= ppu_vm_size);','<= ppu_vm_size)'+PREDICATE+';')
        elif name=='raw_load':
            if before.count('T _v;')!=1:raise ValueError('Raw load shape mismatch')
            after=before.replace('T _v;','T _v;'+RAW_BRANCH,1)
        else:
            if before.count('{')!=1:raise ValueError('Raw quadword shape mismatch')
            after=before.replace('{','{'+QUAD_BRANCH,1)
        changed=changed.replace(before,after,1)
    if changed.count('#include <string.h>')!=1:raise ValueError('Header include anchor mismatch')
    changed=changed.replace('#include <string.h>',INCLUDE+'#include <string.h>',1)
    if _original(changed)!=original or (source!=original and source!=changed):
        raise ValueError('Moved, partial or forged coherent-read instrumentation')
    return changed


def instrument_header(source,profile_path=None):
    profile=load_profile(profile_path)
    before=digest(_original(source).encode())
    if before!=profile['input_header_sha256']:
        raise ValueError('Engine header preimage identity mismatch')
    changed=_instrument_generic_header(source,profile['generic_fragments_sha256'])
    if digest(changed.encode())!=profile['output_header_sha256']:
        raise ValueError('Engine coherent-read header postimage mismatch')
    return changed


def validate_header(source,record):
    validate_record(record,record.get('elf_sha256'))
    if digest(source.encode())!=record['output_header_sha256'] or instrument_header(source)!=source:
        raise ValueError('Reviewed coherent-read instrumentation is missing or changed')


def validate_runtime_capability(sdk,lift,*,target,image):
    """Semantic component identity is separate from whole-SDK authority."""
    review=lift.get(KEY)
    api=Path(sdk)/'runtime/spu/spu_ppu_read.h'
    if target!='retail-v2.12' or image!='mage_g':
        if review is not None:raise ValueError('Coherent-read review is engine-only')
        return None
    if review is None:
        if api.exists():raise ValueError('201 engine runtime requires reviewed inline coherent reads')
        return None
    validate_record(review,lift.get('elf_sha256'))
    for relative,expected in review['sdk_semantic_sources_sha256'].items():
        path=Path(sdk)/relative
        if path.is_symlink() or not path.is_file() or digest(path.read_bytes())!=expected:
            raise ValueError('Coherent-read SDK semantic capability missing or changed: '+relative)
    return dict(semantic_component_revision=review['semantic_component_revision'],
                source_pr=review['semantic_component_source_pr'],
                source_sha256=dict(review['sdk_semantic_sources_sha256']),runtime_accepted=False)


def apply_profile(base,output,elf,profile_path=None):
    """Verified fresh copy; no original output is edited or regenerated."""
    from tools.provenance import validate_lift
    base,output,elf=Path(base).resolve(),Path(output),Path(elf)
    profile=load_profile(profile_path)
    if output.exists() or output.is_symlink():raise ValueError('Coherent-read output must be fresh')
    output=output.resolve()
    if output==base or base in output.parents:raise ValueError('Fresh output must be outside the immutable base')
    if digest(elf.read_bytes())!=ELF_SHA256:raise ValueError('Coherent-read engine ELF identity mismatch')
    record=validate_lift(base,ELF_SHA256,'retail-v2.12')
    if record.get('sdk_revision')!=LIFTER_REVISION or record.get('lifter_role')!='lifter-ppu-v212':
        raise ValueError('Coherent-read generation requires the pinned e019 lifter role')
    header=base/'ppu_recomp.h'
    changed=instrument_header(header.read_bytes().decode('utf-8'),profile_path)
    review=review_record(profile_path)
    # All validation/planning above precedes creation. Existing reviews and every
    # other generated byte are retained; no symlink/private subtree is followed.
    if any(path.is_symlink() for path in base.iterdir()):raise ValueError('Generated input symlinks are not supported')
    sources={path.name:digest(path.read_bytes()) for path in base.iterdir() if path.is_file()}
    output.mkdir(parents=True)
    for name,expected in sources.items():
        shutil.copy2(base/name,output/name)
        if digest((output/name).read_bytes())!=expected:
            raise ValueError('Generated source changed while copying: '+name)
    (output/'ppu_recomp.h').write_bytes(changed.encode())
    record[KEY]=review
    record['outputs']['ppu_recomp.h']=digest(changed.encode())
    (output/'provenance.json').write_text(json.dumps(record,indent=2)+'\n')
    return record


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--elf',type=Path,required=True)
    parser.add_argument('--profile',type=Path,default=PROFILE)
    args=parser.parse_args()
    result=apply_profile(args.base,args.output,args.elf,args.profile)
    print(json.dumps(dict(output=str(args.output),header_sha256=result['outputs']['ppu_recomp.h'],
                         changed_outputs=['ppu_recomp.h','provenance.json'],runtime_accepted=False),indent=2))


if __name__=='__main__':main()
