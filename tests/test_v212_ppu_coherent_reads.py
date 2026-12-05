"""Synthetic public memory-helper ABI; no game files or original execution."""
import contextlib
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
FIXTURE=ROOT/'tests/fixtures/v212_ppu_memory_helpers.h'


class CoherentHeaderTests(unittest.TestCase):
    def tool(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.v212_ppu_coherent_reads'),
            'reviewed engine header postpass is missing')
        from tools import v212_ppu_coherent_reads
        return v212_ppu_coherent_reads

    def test_generic_transform_has_exact_census_and_preserves_raw_stores(self):
        tool=self.tool();source=FIXTURE.read_text();profile=tool.load_profile()
        result=tool._instrument_generic_header(source,profile['generic_fragments_sha256'])
        self.assertIn('#include "spu_ppu_read.h"',result)
        self.assertIn('!ps3_spu_ppu_read_marked(ea, n)',result)
        self.assertIn('ps3_spu_ppu_read_marked((uint32_t)ea, 16)',result)
        self.assertIn('mag_v212_ppu_read_copy((uint32_t)ea, vm_base + (uint32_t)ea, dst, 16)',result)
        self.assertEqual(tool._instrument_generic_header(result,profile['generic_fragments_sha256']),result)
        stores=lambda text:[line for line in text.splitlines() if line.startswith('#define VM_RAW_ST')]
        self.assertEqual(stores(source),stores(result))
        for bad in (source.replace('static inline int vm_inl_ok','static inline int renamed'),
                    source+source,source.replace('ea >= 0x10000u','ea >= 0x20000u'),
                    result.replace('#include "spu_ppu_read.h"','')):
            with self.assertRaises(ValueError):tool._instrument_generic_header(bad,profile['generic_fragments_sha256'])

    def test_direct_cli_reaches_source_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);(root/'base').mkdir();(root/'wrong.elf').write_bytes(b'synthetic wrong image')
            result=subprocess.run([sys.executable,str(ROOT/'tools/v212_ppu_coherent_reads.py'),
                '--base',str(root/'base'),'--output',str(root/'fresh'),'--elf',str(root/'wrong.elf')],
                cwd=root,capture_output=True,text=True)
            self.assertNotEqual(result.returncode,0)
            self.assertIn('ELF identity mismatch',result.stderr)
            self.assertNotIn('ModuleNotFoundError',result.stderr)
            self.assertFalse((root/'fresh').exists())

    def test_actual_generated_routes_widths_quadword_and_diagnostics(self):
        tool=self.tool();source=FIXTURE.read_text()
        header=tool._instrument_generic_header(source,tool.load_profile()['generic_fragments_sha256'])
        with tempfile.TemporaryDirectory() as directory:
            out=Path(directory);(out/'ppu_recomp.h').write_text(header)
            (out/'spu_ppu_read.h').write_text('''#pragma once
#include <stdint.h>
#define PS3_SPU_PPU_READ_VERSION 1u
extern "C" {int ps3_spu_ppu_read_marked(uint32_t,uint32_t);int ps3_spu_ppu_read_copy(uint32_t,const void*,void*,uint32_t);}
''')
            subprocess.run(['c++','-std=gnu++17','-pthread','-I',str(out),
                str(ROOT/'tests/v212_ppu_coherent_fixture.cpp'),'-o',str(out/'fixture')],check=True)
            for mode in ('routes','helper-error'):
                run=subprocess.run([str(out/'fixture'),mode],capture_output=True,text=True)
                if mode=='routes':self.assertEqual(run.returncode,0,run.stderr)
                else:self.assertNotEqual(run.returncode,0)

    def test_strict_profile_rejects_wrong_image_or_header(self):
        tool=self.tool();review=tool.review_record();profile=tool.load_profile()
        self.assertEqual(profile['elf_sha256'],'705a6ec6a25458b2401b869e75e2904597304e2c06d9534a171a1dcd54aca2b3')
        self.assertEqual(profile['lifter_revision'],'e01945ed11bb63989066e0be9e711b4d33621013')
        tool.validate_record(review,profile['elf_sha256'])
        for record,sha in (({},profile['elf_sha256']),(dict(review,unknown=True),profile['elf_sha256']),(dict(review,api_version=True),profile['elf_sha256']),(review,'0'*64)):
            with self.assertRaises(ValueError):tool.validate_record(record,sha)
        with self.assertRaises(ValueError):tool.instrument_header(FIXTURE.read_text())

    @contextlib.contextmanager
    def synthetic_review(self):
        tool=self.tool()
        with tempfile.TemporaryDirectory() as directory,contextlib.ExitStack() as stack:
            root=Path(directory);elf=root/'mage_g.elf';elf.write_bytes(b'synthetic engine')
            profile=tool.load_profile();profile['elf_sha256']=tool.digest(elf.read_bytes())
            source=FIXTURE.read_text();profile['input_header_sha256']=tool.digest(source.encode())
            changed=tool._instrument_generic_header(source,profile['generic_fragments_sha256'])
            profile['output_header_sha256']=tool.digest(changed.encode())
            sdk=root/'sdk';sdk.mkdir()
            (sdk/'tools').mkdir();(sdk/'tools/ppu_lifter.py').write_bytes(b'synthetic pinned generator')
            profile['lifter_tool_sha256']=tool.digest(b'synthetic pinned generator')
            profile['sdk_semantic_sources_sha256']={name:tool.digest(name.encode()) for name in profile['sdk_semantic_sources_sha256']}
            for name in profile['sdk_semantic_sources_sha256']:
                path=sdk/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(name.encode())
            path=root/'review.json';path.write_text(json.dumps(profile))
            stack.enter_context(patch.object(tool,'PROFILE',path))
            stack.enter_context(patch.object(tool,'PROFILE_SHA256',tool.digest(path.read_bytes())))
            stack.enter_context(patch.object(tool,'ELF_SHA256',profile['elf_sha256']))
            base=root/'base';base.mkdir();(base/'ppu_recomp.h').write_text(source)
            for index in range(19):(base/f'ppu_recomp_{index:03}.cpp').write_text(f'void synthetic_{index}() {{}}\n')
            record=dict(target='retail-v2.12',elf_sha256=profile['elf_sha256'],lifter_role='lifter-ppu-v212',
                sdk_revision=tool.LIFTER_REVISION,status='complete',exit_code=0,audit_exit=0,
                nonlocal_control_flow={'profile_sha256':'b'*64},nonlocal_profile_sha256='b'*64,
                v212_movie_picture_hooks={'generated_body_sha256':{},'retained':'synthetic review'},
                outputs={p.name:tool.digest(p.read_bytes()) for p in base.iterdir()})
            (base/'provenance.json').write_text(json.dumps(record))
            stack.enter_context(patch('tools.v212_nonlocal_profile.validate_record',side_effect=lambda value,sha:value))
            stack.enter_context(patch('tools.v212_movie_picture_hooks.validate_record',side_effect=lambda value,sha:value))
            yield tool,root,elf,base,sdk,record

    def test_verified_fresh_copy_changes_header_only_and_rejects_tamper(self):
        with self.synthetic_review() as (tool,root,elf,base,sdk,record):
            before={p.name:p.read_bytes() for p in base.iterdir()}
            with self.assertRaises(ValueError):tool.apply_profile(base,base/'nested-output',elf)
            self.assertFalse((base/'nested-output').exists())
            result=tool.apply_profile(base,root/'output',elf)
            self.assertIn(tool.KEY,result)
            self.assertEqual(result['nonlocal_control_flow'],record['nonlocal_control_flow'])
            self.assertEqual(result['v212_movie_picture_hooks'],record['v212_movie_picture_hooks'])
            self.assertEqual(result['outputs']['ppu_recomp.h'],tool.load_profile()['output_header_sha256'])
            for name,data in before.items():
                self.assertEqual((base/name).read_bytes(),data)
                if name not in ('ppu_recomp.h','provenance.json'):self.assertEqual((root/'output'/name).read_bytes(),data)
            from tools import provenance
            provenance.validate_lift(root/'output',tool.ELF_SHA256,'retail-v2.12')
            with self.assertRaises(ValueError):tool.apply_profile(base,root/'output',elf)
            crlf=FIXTURE.read_bytes().replace(b'\n',b'\r\n')
            (base/'ppu_recomp.h').write_bytes(crlf)
            altered=dict(record,outputs=dict(record['outputs'],**{'ppu_recomp.h':tool.digest(crlf)}))
            (base/'provenance.json').write_text(json.dumps(altered))
            with self.assertRaises(ValueError):tool.apply_profile(base,root/'newline-tamper',elf)
            self.assertFalse((root/'newline-tamper').exists())
            (base/'ppu_recomp.h').write_bytes(FIXTURE.read_bytes())
            (base/'provenance.json').write_text(json.dumps(record))
            (base/'ppu_recomp_003.cpp').write_text('tampered')
            with self.assertRaises(ValueError):tool.apply_profile(base,root/'rejected',elf)
            self.assertFalse((root/'rejected').exists())

    def test_runtime_semantics_independent_of_whole_candidate_and_fail_closed(self):
        with self.synthetic_review() as (tool,root,elf,base,sdk,record):
            with self.assertRaises(ValueError):tool.validate_runtime_capability(sdk,record,target='retail-v2.12',image='mage_g')
            result=tool.apply_profile(base,root/'output',elf)
            result['sdk_revision']='different whole-runtime candidate'
            proof=tool.validate_runtime_capability(sdk,result,target='retail-v2.12',image='mage_g')
            self.assertEqual(proof['semantic_component_revision'],tool.load_profile()['semantic_component_revision'])
            self.assertIsNone(tool.validate_runtime_capability(sdk,{},target='retail-v1.0',image='mage_g'))
            with self.assertRaises(ValueError):tool.validate_runtime_capability(sdk,result,target='retail-v2.12',image='EBOOT')
            for name in tool.load_profile()['sdk_semantic_sources_sha256']:
                path=sdk/name;payload=path.read_bytes();path.unlink()
                with self.subTest(missing=name),self.assertRaises(ValueError):tool.validate_runtime_capability(sdk,result,target='retail-v2.12',image='mage_g')
                path.write_bytes(payload+b'tamper')
                with self.subTest(changed=name),self.assertRaises(ValueError):tool.validate_runtime_capability(sdk,result,target='retail-v2.12',image='mage_g')
                path.write_bytes(payload)
            (sdk/'runtime/spu/spu_ppu_read.h').unlink()
            self.assertIsNone(tool.validate_runtime_capability(sdk,record,target='retail-v2.12',image='mage_g'))

    def test_provenance_rejects_forged_or_removed_header_transform(self):
        from tools import provenance
        with self.synthetic_review() as (tool,root,elf,base,sdk,record):
            result=tool.apply_profile(base,root/'output',elf)
            result[tool.KEY]['tool_sha256']='0'*64
            (root/'output/provenance.json').write_text(json.dumps(result))
            with self.assertRaises(ValueError):provenance.validate_lift(root/'output',tool.ELF_SHA256,'retail-v2.12')
            result[tool.KEY]=tool.review_record()
            (root/'output/ppu_recomp.h').write_text(FIXTURE.read_text())
            result['outputs']['ppu_recomp.h']=tool.digest(FIXTURE.read_bytes())
            (root/'output/provenance.json').write_text(json.dumps(result))
            with self.assertRaises(ValueError):provenance.validate_lift(root/'output',tool.ELF_SHA256,'retail-v2.12')

    def test_receipt_rechecks_semantics_after_independent_runtime_authority(self):
        from tools import provenance
        with self.synthetic_review() as (tool,root,elf,base,sdk,record):
            result=tool.apply_profile(base,root/'output',elf)
            proof=tool.validate_runtime_capability(sdk,result,target='retail-v2.12',image='mage_g')
            framework=root/'framework.json';framework.write_text('{}')
            revision='9'*40
            authority=dict(sdk_revision=revision,sdk_path=str(sdk))
            receipt=dict(authority,image_name='mage_g',framework={'sha256':tool.digest(framework.read_bytes())},
                lift_provenance=result,ppu_coherent_reads_runtime=proof)
            with patch.object(provenance,'runtime_identity',return_value=authority) as validate, \
                 patch.object(provenance,'strict_runtime_revisions',return_value={revision}):
                provenance.validate_runtime_record(receipt,{},framework,'retail-v2.12')
                validate.assert_called_once_with(sdk,{},framework,target='retail-v2.12')
                broken=dict(receipt,ppu_coherent_reads_runtime=dict(proof,semantic_component_revision=revision))
                with self.assertRaises(ValueError):provenance.validate_runtime_record(broken,{},framework,'retail-v2.12')
                stale=dict(receipt,lift_provenance=record)
                with self.assertRaises(ValueError):provenance.validate_runtime_record(stale,{},framework,'retail-v2.12')

    def test_generation_selection_records_transform_before_outputs_and_rejects_v1(self):
        from tools import lift
        with self.synthetic_review() as (tool,root,elf,base,sdk,record):
            analysis=root/'analysis';analysis.mkdir();functions=analysis/'functions.json';imports=analysis/'imports.json'
            functions.write_text('[]');imports.write_text('[]')
            (analysis/'summary.json').write_text(json.dumps(dict(target='retail-v2.12',image='mage_g',
                elf_sha256=tool.ELF_SHA256,sdk_revision=lift.SDK_REVISION,code_end='0x100',
                manifests=dict(functions_sha256=tool.digest(functions.read_bytes()),imports_sha256=tool.digest(imports.read_bytes())))))
            (root/'images.json').write_text(json.dumps(dict(images=dict(mage_g=dict(elf_sha256=tool.ELF_SHA256)))))
            def generate(command,output):
                output.mkdir();(output/'ppu_recomp.h').write_bytes(FIXTURE.read_bytes())
                (output/'ppu_recomp_000.cpp').write_text('void synthetic() {}\n')
                return dict(command=command,exit_code=0)
            with patch.object(lift,'get_target',return_value=SimpleNamespace(profile='images.json')), \
                 patch.object(lift,'validate_target_output'),patch.object(lift,'validate_target_profile'), \
                 patch.object(lift,'data_path',side_effect=lambda p:root/p), \
                 patch.object(lift,'load_framework',return_value=({'ps3recomp':{'lifter-ppu-v212':{'commit':tool.LIFTER_REVISION}}},root/'framework')), \
                 patch.object(lift,'check_sdk'),patch.object(lift,'run_generator',side_effect=generate), \
                 patch.object(lift.subprocess,'run',return_value=subprocess.CompletedProcess([],0)), \
                 patch('tools.v212_movie_picture_hooks.verify_source',return_value={'generated_body_sha256':{}}), \
                 patch('tools.v212_movie_picture_hooks.instrument_source',side_effect=lambda x:x):
                result=lift.generate_lift(elf,functions,imports,sdk,root/'new',target='retail-v2.12',coherent_reads_profile=tool.PROFILE)
                self.assertEqual(result[tool.KEY],tool.review_record())
                self.assertEqual(result['outputs']['ppu_recomp.h'],tool.load_profile()['output_header_sha256'])
                with self.assertRaises(ValueError):lift.generate_lift(elf,functions,imports,sdk,root/'v1',target='retail-v1.0',coherent_reads_profile=tool.PROFILE)
                with self.assertRaises(ValueError):lift.generate_lift(root/'EBOOT.elf',functions,imports,sdk,root/'launcher',target='retail-v2.12',coherent_reads_profile=tool.PROFILE)


if __name__=='__main__':unittest.main()
