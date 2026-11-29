"""Synthetic source/receipt and actual timer-wrapper checks; no game inputs."""
import importlib.util
import json
from pathlib import Path
import tempfile
import subprocess
from unittest.mock import patch
import unittest

ROOT=Path(__file__).resolve().parents[1]

class GcmRefObserverTests(unittest.TestCase):
    def test_profile_rejects_unreviewed_wait_or_image(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.v212_gcm_ref_profile'),
            'reviewed GCM reference wait profile is missing')
        from tools import v212_gcm_ref_profile as ref
        profile=ref.load_profile()
        self.assertEqual(profile['elf_sha256'],'705a6ec6a25458b2401b869e75e2904597304e2c06d9534a171a1dcd54aca2b3')
        self.assertEqual(profile['wait'],dict(syscall=141,sleep_us=10,guest_sc=0x1b29c8,
            admission_lr=0x1b299c,toc=0x15eca10,control_slot=0x173fd84,
            target_register=30,renderer_register=31,control_slot_register=28))
        self.assertEqual(profile['limits'],dict(minimum_wait_us=250000,interval_us=1000000,records=8))
        for record in ({},dict(profile,target='retail-v1.0'),dict(profile,unknown=True),
                dict(profile,wait=dict(profile['wait'],guest_sc=0x1b29cc)),
                dict(profile,wait=dict(profile['wait'],sleep_us=True)),
                dict(profile,limits=dict(profile['limits'],records=9))):
            with self.subTest(record=record),self.assertRaises(ValueError):ref.validate_profile(record)
        with tempfile.TemporaryDirectory() as td:
            image=Path(td)/'wrong.elf';image.write_bytes(b'synthetic wrong image')
            with self.assertRaisesRegex(ValueError,'ELF identity'):ref.verify_engine(image)

    def test_actual_timer_wrapper_preserves_original_and_read_only_contract(self):
        with tempfile.TemporaryDirectory() as td:
            out=Path(td);headers=out/'runtime/syscalls';headers.mkdir(parents=True)
            (headers/'lv2_syscall_table.h').write_text('''#pragma once
#include <cstdint>
struct ppu_context {uint64_t gpr[32]{},lr{},cia{},thread_id{};};
extern "C" {typedef int64_t (*lv2_syscall_fn)(ppu_context*);
struct lv2_syscall_table {lv2_syscall_fn handlers[1024];};
extern lv2_syscall_table g_lv2_syscalls;int64_t sys_timer_usleep(ppu_context*);}
''')
            def fnv(n):
                h=14695981039346656037
                for _ in range(n):h=(h*1099511628211)&((1<<64)-1)
                return h
            (out/'mag_v212_gcm_ref_guards.h').write_text(
                'static constexpr RefGuard ref_guards[]={'+
                f'{{0x1b2624,1192,0x{fnv(1192):x}ULL}},{{0x15ee7b4,4,0x{fnv(4):x}ULL}}'+'};')
            # Standalone public SDK declarations, not original title bytes.
            api=out/'libs/video';api.mkdir(parents=True)
            (api/'gcm_read_snapshot.h').write_text(ABI)
            cases=('off','zero','invalid-flag','capture','spacing','early','reset-target','reset-renderer',
                'reset-thread','reset-control','wrong-usec','wrong-lr','wrong-toc','wrong-slot','wrong-syscall',
                'high-target','high-renderer','null-renderer','bad-code','bad-toc','null-vm','small-vm',
                'unknown-handler','null-handler','wws-chain','fifo-busy','ref-busy','unavailable',
                'bad-version','bad-size','bad-validity','bad-racy','bad-trace','missing-trace','empty-queue')
            for supported in (True,False):
                if not supported:(api/'gcm_read_snapshot.h').unlink()
                binary=out/('fixture-query' if supported else 'fixture-legacy')
                subprocess.run(['c++','-std=c++17','-pthread',*(['-DFIXTURE_QUERY'] if supported else []),
                    '-I',str(out),'-I',str(ROOT/'src'),str(ROOT/'src/v212_gcm_ref_observer.cpp'),
                    str(ROOT/'tests/v212_gcm_ref_fixture.cpp'),'-o',str(binary)],check=True)
                for mode in cases:
                    with self.subTest(supported=supported,mode=mode):
                        result=subprocess.run([str(binary),mode],capture_output=True,text=True)
                        self.assertEqual(result.returncode,0,result.stderr)
                        count=2 if mode=='spacing' else 8 if mode in ('capture','wws-chain','fifo-busy','ref-busy',
                            'unavailable','bad-version','bad-size','bad-validity','bad-racy','bad-trace',
                            'missing-trace','empty-queue') else 0
                        self.assertEqual(result.stderr.count(' snapshot='),count if supported else 0,result.stderr)
                        if supported and mode in ('capture','wws-chain'):
                            self.assertIn('target_ref=00001234',result.stderr)
                            self.assertIn('published_get=0017B4D0',result.stderr)
                            self.assertIn('trace=00000100:20000100,00000104:20000104,00000108:20000108,0000010C:2000010C',result.stderr)
                            self.assertIn('suppressed after 8 records',result.stderr)
                        if supported and (mode.startswith('bad-') or mode in ('fifo-busy','ref-busy','unavailable','missing-trace')):
                            self.assertNotIn(' published_get=',result.stderr)
                        if supported and mode=='empty-queue':
                            self.assertIn('ref_next_valid=0 ref_next=00000000',result.stderr)
                            self.assertNotIn('CAFEBABE',result.stderr)
                        if not supported and mode not in ('off','zero','invalid-flag'):
                            self.assertIn('unsupported:',result.stderr)

    def test_receipt_and_sdk_sources_are_exact_and_retained(self):
        from tools import v212_gcm_ref_profile as ref
        from tools.prepare_inputs import sha256_file
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);binary=root/'native';binary.write_bytes(b'fixture')
            api=root/'libs/video/gcm_read_snapshot.h';api.parent.mkdir(parents=True);api.write_text('synthetic API')
            impl=api.with_name('cellGcmSys.c');impl.write_text('synthetic implementation')
            sources={str(p.relative_to(root)):sha256_file(p) for p in (api,impl)}
            extensions={key:dict(sha256=sha256_file(ROOT/name)) for key,name in ref.SOURCES.items()}
            import hashlib
            extensions['v212-gcm-ref-guard']=dict(sha256=hashlib.sha256(ref.guard_header(ref.load_profile()).encode()).hexdigest())
            extensions['v212-gcm-ref-sdk-api']=dict(sha256=sources['libs/video/gcm_read_snapshot.h'])
            receipt=binary.with_suffix('.receipt.json')
            with patch.dict(ref.SDK_SOURCES,sources,clear=True):
                for failure in ('none','native','guard','api','sdk-missing','sdk-tamper'):
                    data=json.loads(json.dumps(extensions));api.write_text('synthetic API')
                    if failure=='native':data.pop('v212-gcm-ref-adapter')
                    if failure in ('guard','api'):data['v212-gcm-ref-'+('guard' if failure=='guard' else 'sdk-api')]['sha256']='0'*64
                    if failure=='sdk-missing':api.unlink()
                    if failure=='sdk-tamper':api.write_text('changed')
                    receipt.write_text(json.dumps(dict(extensions=data)))
                    runtime=dict(sdk_path=str(root),sdk_revision='independent-whole-candidate')
                    if failure=='none':
                        proof=ref.validate_capability(binary,runtime)
                        self.assertEqual(proof['sdk_source_sha256'],sources)
                        self.assertEqual(proof['component']['source_revision'],'f066b60ca98fbb2ed8260878ef03fe5d06f4e389')
                        self.assertEqual(proof['source_revision'],'independent-whole-candidate')
                    else:
                        with self.subTest(failure=failure),self.assertRaises(ValueError):ref.validate_capability(binary,runtime)


ABI='''#pragma once
#include <stdint.h>
#define PS3_GCM_READ_SNAPSHOT_VERSION 1u
#define PS3_GCM_READ_SNAPSHOT_TRACE_CAPACITY 4u
#define PS3_GCM_READ_SNAPSHOT_OK 0
#define PS3_GCM_READ_SNAPSHOT_VALID_CONTROL 1u
#define PS3_GCM_READ_SNAPSHOT_VALID_FIFO 2u
#define PS3_GCM_READ_SNAPSHOT_VALID_REF 4u
#define PS3_GCM_READ_SNAPSHOT_VALID_TRACE 8u
#define PS3_GCM_READ_SNAPSHOT_VALID_REF_NEXT 16u
#define PS3_GCM_READ_SNAPSHOT_VALID_REF_LAST 32u
struct ps3_gcm_read_snapshot_trace {uint32_t io,header;};
struct ps3_gcm_read_snapshot_data {
 uint32_t version,struct_size,validity,current_racy;
 uint32_t control_ea,control_put,control_get,control_ref;
 uint32_t internal_get,calloff,context_ea,checked_failed;
 uint32_t deferred_reports,ref_qhead,ref_qtail,ref_pending,ref_next,ref_last,trace_count,reserved;
 uint64_t ref_pub_count,checked_receipt;
 ps3_gcm_read_snapshot_trace trace[4];
};
static_assert(sizeof(ps3_gcm_read_snapshot_data)==128,"SDK snapshot ABI");
extern "C" int ps3_gcm_read_snapshot(ps3_gcm_read_snapshot_data*,uint32_t);
'''

if __name__=='__main__':unittest.main()
