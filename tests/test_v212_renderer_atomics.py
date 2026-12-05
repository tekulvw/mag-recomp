"""Synthetic generic-recorder ABI/VM only; no SDK adoption or original execution."""
import importlib.util
import json
import hashlib
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
ABI='''#pragma once
#include <stdint.h>
#define PS3_SPU_ATOMIC_RECORD_VERSION 1u
#define PS3_SPU_ATOMIC_RECORD_HAS_CONFIGURE_EX 1u
#define PS3_SPU_ATOMIC_RECORD_INCLUDE_OTHER_PUT_WORD_CHANGES 1u
#define PS3_SPU_ATOMIC_RECORD_CAPACITY 256u
#define PS3_SPU_ATOMIC_RECORD_MAX_IMAGES 4u
extern "C" {
struct ps3_spu_atomic_record_entry {
 uint64_t sequence,begin_qpc_ns,end_qpc_ns,context;
 uint32_t cmd,line_ea,lsa,word_ea,word_value,atomic_status;
 uint32_t spu_id,context_image_id,code_image_id,ctx_pc,r0_link,wid;
 uint32_t gpr3,gpr4,gpr6,gpr7,gpr8,gpr9,gpr13,gpr80;
};
struct ps3_spu_atomic_record_snapshot_data {
 uint32_t version,configured,word_ea,code_image_count,code_image_ids[4],count,skipped;
 uint64_t first_sequence,last_sequence,published,dropped,overwritten;
 ps3_spu_atomic_record_entry records[256];
};
int ps3_spu_atomic_record_configure_ex(uint32_t,const uint32_t*,uint32_t,uint32_t);
int ps3_spu_atomic_record_snapshot(ps3_spu_atomic_record_snapshot_data*);
}
'''


PLATFORM='''#pragma once
#include <cstddef>
#include <cstdint>
#define MEM_COMMIT 0x1000
#define PAGE_READONLY 2
#define PAGE_READWRITE 4
#define PAGE_WRITECOPY 8
#define PAGE_EXECUTE_READ 32
#define PAGE_EXECUTE_READWRITE 64
#define PAGE_EXECUTE_WRITECOPY 128
#define PAGE_GUARD 256
struct MEMORY_BASIC_INFORMATION {void* BaseAddress;size_t RegionSize;uint32_t State,Protect;};
extern "C" size_t VirtualQuery(const void*,MEMORY_BASIC_INFORMATION*,size_t);
'''


class RendererAtomicTests(unittest.TestCase):
    def test_native_adapter_defaults_missing_api_and_bounded_numeric_records(self):
        source=ROOT/'src/v212_renderer_atomics.cpp'
        self.assertTrue(source.is_file(),'deferred renderer atomic adapter is missing')
        with tempfile.TemporaryDirectory() as directory:
            out=Path(directory)
            (out/'mag_v212_renderer_atomic_guards.h').write_text('''#pragma once
static constexpr RendererAtomicGuard renderer_atomic_guards[] = {
 {0x100,16,0x88201fb960ff6465ULL},{0x200,16,0x88201fb960ff6465ULL},{0x300,16,0x88201fb960ff6465ULL}};
''')
            platform=out/'runtime/platform';platform.mkdir(parents=True)
            (platform/'win32_compat.h').write_text(PLATFORM)
            sdk=out/'runtime/spu';sdk.mkdir(parents=True)
            for available in (False,'old-api',True):
                header=sdk/'spu_atomic_record.h'
                if available:header.write_text(ABI if available is True else ABI.replace('#define PS3_SPU_ATOMIC_RECORD_HAS_CONFIGURE_EX 1u',''))
                binary=out/('with-api' if available is True else str(available)+'-without-ex')
                args=['c++','-std=c++17','-pthread','-I',str(out),'-I',str(ROOT/'src'),
                    str(source),str(ROOT/'tests/v212_renderer_atomics_fixture.cpp'),'-o',str(binary)]
                if available is True:args.insert(1,'-DFIXTURE_ATOMIC_API=1')
                subprocess.run(args,check=True)
                cases=('off','zero','invalid-flag','missing') if available is not True else (
                    'off','zero','invalid-flag','capture','bound','filtered','guard','configure-error',
                    'snapshot-error','bad-count','bad-sequence','wrong-config','metadata','unmapped','bad-slot','bad-builder','bad-userdata','bad-array','not-admitted','noaccess','zero-region','bad-region','unmapped-slot','bad-bytes','bad-self','policy','policy-get','policy-other-context','policy-other-resident','queue-cap','queue-array-mismatch','queue-selector-change','queue-bad-handle','wrong-record-word','wrong-record-line','nontarget-then-target')
                for mode in cases:
                    with self.subTest(api=available,mode=mode):
                        result=subprocess.run([str(binary),mode],capture_output=True,text=True)
                        self.assertEqual(result.returncode,0,result.stderr)
                        records=[line for line in result.stderr.splitlines() if ' record_seq=' in line]
                        if mode=='capture':
                            self.assertEqual(len(records),3,result.stderr)
                            self.assertIn('record_clock=',result.stderr)
                            if __import__('sys').platform=='darwin':
                                self.assertIn('record_clock=CLOCK_MONOTONIC_RAW',result.stderr)
                                self.assertRegex(result.stderr,r'qpc_before_us=4000000 record_clock_now_ns=[1-9][0-9]* qpc_after_us=4000000')
                            self.assertIn('gpr6=0x00000006 gpr7=0x00000007 gpr8=0x00000008 gpr9=0x00000009 gpr13=0x0000000D gpr80=0x00000050',result.stderr)
                            self.assertIn('prior_get_sequence=1 delta_u32_mod=0x00020000 delta_hi16_mod=2 delta_is_proposal=1',result.stderr)
                        elif mode=='not-admitted':
                            self.assertEqual(records,[],result.stderr)
                            for marker in (' retained_window ',' queue_before ',' prior_header_index=',' descriptor_ea=','record_clock='):
                                self.assertNotIn(marker,result.stderr)
                        elif mode in ('metadata','unmapped','bad-slot','bad-builder','bad-userdata','bad-array','noaccess','zero-region','bad-region','unmapped-slot','bad-bytes','bad-self'):
                            self.assertEqual(len(records),3)
                            self.assertEqual(result.stderr.count(' descriptor_ea='),0 if mode in ('unmapped','noaccess','zero-region','bad-region') else 1)
                            if mode=='metadata':
                                self.assertIn('words=11223344,FFFF0605,00000003,AABBCCDD',result.stderr)
                                self.assertEqual(result.stderr.count(' prior_header_index='),22)
                                self.assertIn('writer_array=0x00003000 selected_array=0x00003000 writer_matches_selected=1 submitted_before=22 next_before=3',result.stderr)
                                self.assertIn('builder=0x0176A430',result.stderr)
                                self.assertIn('gather_words=00000100,00004180,00000010,01768910',result.stderr)
                                self.assertIn('userdata_words=01768910,00000000',result.stderr)
                            if mode in ('bad-builder','bad-slot','unmapped','bad-array','noaccess','zero-region','bad-region','unmapped-slot','bad-bytes','bad-self','queue-cap','queue-array-mismatch','queue-selector-change','queue-bad-handle'):
                                self.assertNotIn('gather_words=',result.stderr)
                            if mode=='bad-userdata':self.assertNotIn('userdata_words=',result.stderr)
                        elif mode.startswith('policy'):
                            self.assertEqual(len(records),2 if mode=='policy-get' else 3,result.stderr)
                            if mode=='policy':
                                self.assertIn('context_image=379826064 resident_code=0',records[1])
                                self.assertIn('prior_get_sequence=0',records[1])
                                self.assertIn('pair_candidate=0',records[1])
                            elif mode=='policy-get':self.assertNotIn('resident_code=0',result.stderr)
                            else:self.assertIn('qualification=raw_unqualified',records[1])
                        elif mode in ('queue-cap','queue-array-mismatch','queue-selector-change','queue-bad-handle'):
                            self.assertEqual(len(records),3)
                            if mode=='queue-cap':
                                self.assertEqual(result.stderr.count(' prior_header_index='),32)
                                self.assertIn('header_cap=32 header_count=32 truncated=1',result.stderr)
                            if mode=='queue-array-mismatch':self.assertIn('writer_matches_selected=0',result.stderr)
                            if mode=='queue-selector-change':self.assertIn('queue_changed=1',result.stderr)
                            if mode=='queue-bad-handle':self.assertIn('writer_valid=0',result.stderr)
                        elif mode in ('wrong-record-word','wrong-record-line'):
                            self.assertEqual(len(records),2,result.stderr)
                            self.assertIn('filtered=1',result.stderr)
                        elif mode in ('bound','nontarget-then-target'):
                            self.assertEqual(len(records),256,result.stderr)
                            self.assertIn(' record_seq=45 ',records[0])
                            self.assertIn(' record_seq=300 ',records[-1])
                            self.assertIn('overwritten=44',result.stderr)
                        elif mode=='filtered':
                            self.assertEqual(len(records),3,result.stderr)
                            self.assertIn('qualification=raw_unqualified',records[1])
                            self.assertIn('resident_code=999',records[1])
                        else:self.assertEqual(records,[],result.stderr)
                        self.assertNotIn('decoded_K',result.stderr)

    def test_capability_rejects_missing_api_or_any_source_tamper(self):
        import hashlib
        from tools import v212_renderer_atomics as tool
        from tools.prepare_inputs import sha256_file
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);sdk=root/'sdk';sdk.mkdir();binary=root/'native';binary.write_text('fixture')
            sources={name:hashlib.sha256(name.encode()).hexdigest() for name in
                ('runtime/spu/spu_atomic_record.h','runtime/spu/spu_atomic_record.c')}
            for relative in sources:
                file=sdk/relative;file.parent.mkdir(parents=True,exist_ok=True);file.write_bytes(relative.encode())
            extensions={name:{'sha256':sha256_file(tool.ROOT/relative)} for name,relative in tool.SOURCES.items()}
            extensions['v212-renderer-atomics-guard']={'sha256':hashlib.sha256(tool.guard_header(tool.load_profile()).encode()).hexdigest()}
            extensions['v212-renderer-atomics-sdk-api']={'sha256':sources['runtime/spu/spu_atomic_record.h']}
            receipt=binary.with_suffix('.receipt.json');runtime=dict(sdk_path=str(sdk),sdk_revision='synthetic')
            with patch.dict(tool.SDK_SOURCES,sources,clear=True):
                for change in ('valid','missing-api','native-tamper','guard-tamper','sdk-tamper','sdk-missing'):
                    data=json.loads(json.dumps(extensions))
                    if change=='missing-api':data.pop('v212-renderer-atomics-sdk-api')
                    if change=='native-tamper':data['v212-renderer-atomics-adapter']['sha256']='0'*64
                    if change=='guard-tamper':data['v212-renderer-atomics-guard']['sha256']='0'*64
                    receipt.write_text(json.dumps(dict(extensions=data)))
                    file=sdk/'runtime/spu/spu_atomic_record.c';file.write_bytes(b'bad' if change=='sdk-tamper' else b'runtime/spu/spu_atomic_record.c')
                    if change=='sdk-missing':file.unlink()
                    if change=='valid':
                        result=tool.validate_capability(binary,runtime)
                        self.assertEqual(result['capacity'],256);self.assertFalse(result['runtime_accepted'])
                        self.assertEqual(result['sdk_source_sha256'],sources)
                    else:
                        with self.subTest(change=change),self.assertRaises(ValueError):tool.validate_capability(binary,runtime)

    def test_203_semantic_variant_preserves_old_pair_and_rejects_unknown(self):
        from tools import v212_renderer_atomics as tool
        with tempfile.TemporaryDirectory() as td:
            sdk=Path(td);api=sdk/'api.h';impl=sdk/'channels.c';api.write_bytes(b'api')
            old={'api.h':hashlib.sha256(b'api').hexdigest(),'channels.c':hashlib.sha256(b'old').hexdigest()}
            new=dict(old,**{'channels.c':hashlib.sha256(b'203').hexdigest()})
            with patch.dict(tool.SDK_SOURCES,old,clear=True),patch.dict(tool.SDK_SOURCES_203,new,clear=True):
                for content,revision in ((b'old','b17c25aced5332229a05f33dfd0202bd17e3a567'),
                        (b'203','8e3196273cf5b66158577d8da518363f526a9e16')):
                    impl.write_bytes(content);sources,component=tool.qualify_sdk_sources(sdk)
                    self.assertEqual(sources,new if content==b'203' else old)
                    self.assertEqual(component['source_revision'],revision)
                impl.write_bytes(b'unknown')
                with self.assertRaises(ValueError):tool.qualify_sdk_sources(sdk)
                impl.write_bytes(b'203');api.write_bytes(b'tampered API')
                with self.assertRaises(ValueError):tool.qualify_sdk_sources(sdk)
                api.unlink()
                with self.assertRaises(ValueError):tool.qualify_sdk_sources(sdk)

    def test_exact_module_profile_and_native_receipt_capability(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.v212_renderer_atomics'),
                             'exact renderer recorder profile helper is missing')
        from tools import v212_renderer_atomics as tool
        profile=tool.load_profile()
        self.assertEqual(profile['word_ea'],0x01768914)
        self.assertEqual([m['code_image_id'] for m in profile['modules'][:2]],[308268075,407581476])
        self.assertEqual(profile['modules'][0]['sha256'],'25fcc2bfde6a6825a737c942bd36db0b62a66346d539d048150ee59774c314aa')
        self.assertEqual(profile['modules'][1]['sha256'],'84b3324dc89e348d24d53fb172c79e3f08cdb4118dc453bcdc2b5c12042ef29d')
        self.assertIn('renderer_atomic_guards',tool.guard_header(profile))
        for value in ({},dict(profile,word_ea=1),dict(profile,modules=[]),dict(profile,target='retail-v1.0')):
            with self.assertRaises(ValueError):tool.validate_profile(value)
        with tempfile.TemporaryDirectory() as directory:
            image=Path(directory)/'engine';image.write_bytes(b'wrong')
            with self.assertRaises(ValueError):tool.verify_engine(image)


if __name__=='__main__':unittest.main()
