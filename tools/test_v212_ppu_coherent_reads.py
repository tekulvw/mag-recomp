#!/usr/bin/env python3
"""Real MFC / transformed public e019 inline and raw readers; synthetic bytes only."""
import argparse
import ast
import os
from pathlib import Path
import subprocess
import sys
import tempfile

if __package__ in (None,''):
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from tools import v212_ppu_coherent_reads as review


def run(sdk,*,ubsan=False,original_control=False):
    sdk=Path(sdk).resolve();profile=review.load_profile()
    review.validate_runtime_capability(sdk,{review.KEY:review.review_record(),'elf_sha256':review.ELF_SHA256},
                                      target='retail-v2.12',image='mage_g')
    lifter=sdk/'tools/ppu_lifter.py'
    if review.digest(lifter.read_bytes())!=profile['lifter_tool_sha256']:
        raise ValueError('Synthetic header needs the unchanged public e019 generator source')
    # Reuse the reviewed SDK's actual MFC pause/ownership fixture. Only a public
    # literal is read; its top-level script is never executed or modified.
    tree=ast.parse((sdk/'tools/test_ppu_dma_scalar_read.py').read_text())
    values={node.targets[0].id:ast.literal_eval(node.value) for node in tree.body
            if isinstance(node,ast.Assign) and len(node.targets)==1 and isinstance(node.targets[0],ast.Name)
            and node.targets[0].id in ('driver','common')}
    driver=values['driver'].replace('#define PPU_NO_INLINE_LOADS\n','')
    old='assert(ps3_spu_ppu_read_copy(aligned,vm_base+aligned,raw,16)==0);'
    if driver.count(old)!=1:raise ValueError('Unknown public SDK quadword fixture shape')
    driver=driver.replace(old,'vm_raw_ld16(raw,aligned);')
    owned='spu_coh_write_begin(base,128);assert(vm_read16(base+20)==1);spu_coh_write_end();'
    if driver.count(owned)!=1:raise ValueError('Unknown public SDK owned-section fixture shape')
    driver=driver.replace(owned,"""spu_coh_write_begin(base,128);assert(vm_read16(base+20)==1);
    assert(__builtin_bswap16(VM_RAW_LD(uint16_t,base+20))==1);
    unsigned char owned_quad[16];vm_raw_ld16(owned_quad,base+16);assert(owned_quad[4]==0&&owned_quad[5]==1);
    spu_coh_write_end();""")
    driver=driver.replace('static uint16_t half(','''template<class T> static T raw_read(uint32_t ea) {
 T value=VM_RAW_LD(T,ea);
 if constexpr(sizeof(T)==2)return __builtin_bswap16(value);
 if constexpr(sizeof(T)==4)return __builtin_bswap32(value);
 if constexpr(sizeof(T)==8)return __builtin_bswap64(value);
 return value;
}
static uint16_t half(''')
    sys.path.insert(0,str(sdk/'tools'))
    import ppu_lifter as L
    from ppu_disasm import Instruction
    lifter=L.PPULifter();lifter.lift_function([Instruction(0x1000,0,'blr','')],0x1000,0x1004)
    header=lifter.emit_header()
    if not original_control:header=review._instrument_generic_header(header,profile['generic_fragments_sha256'])
    clean={k:v for k,v in os.environ.items() if not k.startswith(('PPU_','SPU_','SPURS_','PS3RECOMP_','PS3_','YDKJ_','LBP_','GH3_'))}
    spu=sdk/'runtime/spu'
    with tempfile.TemporaryDirectory(prefix='v212-ppu-read-') as directory:
        out=Path(directory);(out/'ppu_recomp.h').write_text(header);(out/'lifted.cpp').write_text(lifter.emit_source())
        flags=['-O1','-fno-common','-UNDEBUG','-ffunction-sections','-fdata-sections','-pthread']
        if ubsan:flags+=['-fsanitize=undefined','-fno-sanitize-recover=all']
        inc=['-I'+str(sdk/'include'),'-I'+str(spu),'-I'+str(sdk/'runtime/ppu'),'-I'+str(sdk/'runtime/platform'),'-I'+str(out)]
        units=[spu/'tests/test_ppu_dma_scalar_read.c',*[spu/(name+'.c') for name in values['common']],sdk/'runtime/platform/win32_compat.c',spu/'spu_coherency.c']
        objects=[]
        for index,unit in enumerate(units):
            obj=out/f'{index}.o';extra=['-include',str(spu/'tests/ppu_dma_store_intercept.h')] if unit.name=='spu_coherency.c' else []
            subprocess.run(['cc','-std=gnu17',*flags,*inc,*extra,'-c',str(unit),'-o',str(obj)],check=True,capture_output=True,text=True,timeout=120)
            objects.append(str(obj))
        results=[]
        for raw in (False,True):
            text=driver
            if raw:
                for width,bits in ((1,8),(2,16),(4,32),(8,64)):
                    text=text.replace(f'vm_read{bits}(ea)',f'raw_read<uint{bits}_t>(ea)')
                text=text.replace('vm_read8(ea+1)','raw_read<uint8_t>(ea+1)').replace('vm_read64(ea&~7u)','raw_read<uint64_t>(ea&~7u)')
            path=out/('raw.cpp' if raw else 'inline.cpp');path.write_text(text);exe=path.with_suffix('')
            subprocess.run(['c++','-std=gnu++17',*flags,*inc,'-DPS3RECOMP_VM_FAST_ACCESSORS=1',str(sdk/'runtime/ppu/ppu_loader.cpp'),str(path),str(out/'lifted.cpp'),*objects,
                '-Wl,-dead_strip' if sys.platform=='darwin' else '-Wl,--gc-sections','-lm','-o',str(exe)],check=True,capture_output=True,text=True,timeout=120)
            for version in (False,True):
                for width in (1,2,4,8,16):
                    result=subprocess.run([str(exe),str(width)],env=dict(clean,PS3RECOMP_COH_VERSIONS=str(int(version))),capture_output=True,text=True,timeout=15)
                    results.append(result.returncode)
                    print(f'raw={raw} versions={version} width={width}: '+result.stdout,end='',flush=True)
                    if original_control:
                        if result.returncode!=1 or 'FAIL: actual scalar loads saw new count and old held slot inside PUTLLC' not in result.stderr:
                            raise AssertionError('Unexpected untransformed control failure: '+result.stderr)
                    elif result.returncode:raise AssertionError(result.stderr)
        if original_control and not any(results):raise AssertionError('Untransformed control did not expose the manufactured partial publication')
        return dict(cases=len(results),failures=sum(bool(x) for x in results),original_control=original_control)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sdk',type=Path,required=True);parser.add_argument('--ubsan',action='store_true')
    parser.add_argument('--original-control',action='store_true')
    args=parser.parse_args();print(run(args.sdk,ubsan=args.ubsan,original_control=args.original_control))


if __name__=='__main__':main()
