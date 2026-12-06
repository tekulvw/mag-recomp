"""Synthetic syscall/VM fixtures only; never launch original code."""
import importlib.util
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class FenceObserverTests(unittest.TestCase):
    def test_actual_wrapper_preserves_timer_and_bounds_observation(self):
        source = ROOT/'src/v212_wws_fence_observer.cpp'
        self.assertTrue(source.is_file(), 'bounded syscall141 observer is missing')
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            headers = out/'runtime/syscalls'; headers.mkdir(parents=True)
            (headers/'lv2_syscall_table.h').write_text('''#pragma once
#include <cstdint>
struct ppu_context { uint64_t gpr[32]{}, lr{}, cia{}, thread_id{}; };
extern "C" {
typedef int64_t (*lv2_syscall_fn)(ppu_context*);
struct lv2_syscall_table { lv2_syscall_fn handlers[1024]; };
extern lv2_syscall_table g_lv2_syscalls;
int64_t sys_timer_usleep(ppu_context*);
}
''')
            (out/'mag_v212_wws_fence_guards.h').write_text('''#pragma once
static constexpr FenceGuard fence_guards[] = {
 {0x1a5ba8, 204, 0xb14747087aa06395ULL},
 {0x7ffd40, 156, 0xeb4f61260020abd5ULL},
 {0xb7f814, 16, 0x88201fb960ff6465ULL}};
''')
            subprocess.run(['c++','-std=c++17','-pthread','-I',str(out),'-I',str(ROOT/'src'),
                str(source),str(ROOT/'src/v212_renderer_atomics.cpp'),str(ROOT/'tests/v212_wws_fence_fixture.cpp'),'-o',str(out/'fixture')], check=True)
            cases = ('off','zero','invalid-flag','capture','spacing','reset-token','reset-handle',
                     'reset-job','reset-thread','malformed-object','malformed-handle','malformed-shared',
                     'high-pointer','wrong-r30','wrong-lr','wrong-usec','wrong-syscall','guard',
                     'wrong-handler','null-handler','idempotent','predicate-guard','veneer-guard',
                     'early','null-vm','alternate-lr','complete',
                     'entries-gate','entries-zero','entries-bad-counter','entries-null-counter',
                     'entries-other-type','entries-bad-array','entries-null-array','entries-overflow',
                     'entries-selector-bad','entries-selector-upper','entries-last-index','atomic-missing')
            for mode in cases:
                with self.subTest(mode=mode):
                    result = subprocess.run([str(out/'fixture'),mode],capture_output=True,text=True)
                    self.assertEqual(result.returncode,0,result.stderr)
                    if mode == 'capture':
                        self.assertEqual(result.stderr.count(' snapshot='),8,result.stderr)
                        self.assertIn('markers=42,41,65535,39,65535,65535,65535,65535 min7=39 complete=0',result.stderr)
                        self.assertIn('module=0x00006000 countdown=59999 thread=17',result.stderr)
                        self.assertIn('qpc_us=2000000',result.stderr)
                        self.assertIn('shared_be32_00_6c='+','.join(f'{0xaabb0000+i:08X}' for i in range(28)),result.stderr)
                        self.assertIn('suppressed after 8 snapshots',result.stderr)
                    elif mode.startswith('entries-'):
                        self.assertEqual(result.stderr.count(' snapshot='),8,result.stderr)
                        self.assertIn('selected_valid='+('0' if mode=='entries-selector-bad' else '1'),result.stderr)
                        if mode=='entries-selector-upper':
                            self.assertIn('selector_word=0xA55A0002 selector_low16=2 selector_valid=1',result.stderr)
                        if mode in ('entries-bad-array','entries-null-array','entries-overflow'):
                            self.assertIn('wait3_valid=0',result.stderr)
                        else:
                            self.assertIn('wait3_valid=1',result.stderr)
                        if mode in ('entries-bad-counter','entries-null-counter','entries-other-type'):
                            self.assertIn('wait3_counter_valid=0',result.stderr)
                        if mode in ('entries-gate','entries-zero','entries-last-index'):
                            self.assertIn('wait3_counter_valid=1 wait3_counter=0x00009000 wait3_count='+('0' if mode=='entries-zero' else '7')+' wait3_wid=6 wait3_ready=1',result.stderr)
                            self.assertIn('selected_words=DEF00005,00009100 selected_type=5 selected_counter_valid=1 selected_counter=0x00009100 selected_count=0 selected_wid=11 selected_ready=2',result.stderr)
                        if mode=='entries-gate':
                            self.assertIn('wait3_array=0x00007000 wait3_next=3 wait3_entry=0x00007018 wait3_words=ABC00002,00009000 wait3_type=2',result.stderr)
                        if mode=='entries-last-index':
                            self.assertIn('wait3_next=65535 wait3_entry=0x00086FF8',result.stderr)
                    elif mode in ('alternate-lr','complete'):
                        self.assertEqual(result.stderr.count(' snapshot='),8,result.stderr)
                        if mode=='complete':self.assertIn('min7=41 complete=1',result.stderr)
                        if mode=='alternate-lr':self.assertIn('lr=0x001A5C44',result.stderr)
                    elif mode == 'spacing':
                        self.assertEqual(result.stderr.count(' snapshot='),2,result.stderr)
                    else:
                        self.assertNotIn(' snapshot=',result.stderr)

    def test_recorder_trigger_preserves_actual_timer_context_and_errno(self):
        from tests.test_v212_renderer_atomics import ABI, PLATFORM
        with tempfile.TemporaryDirectory() as directory:
            out=Path(directory);(out/'runtime/syscalls').mkdir(parents=True)
            (out/'runtime/spu').mkdir();(out/'runtime/platform').mkdir()
            (out/'runtime/spu/spu_atomic_record.h').write_text(ABI)
            (out/'runtime/platform/win32_compat.h').write_text(PLATFORM)
            (out/'runtime/syscalls/lv2_syscall_table.h').write_text('''#pragma once
#include <cstdint>
struct ppu_context {uint64_t gpr[32]{},lr{},cia{},thread_id{};};
extern "C" {typedef int64_t (*lv2_syscall_fn)(ppu_context*);
struct lv2_syscall_table {lv2_syscall_fn handlers[1024];};
extern lv2_syscall_table g_lv2_syscalls;int64_t sys_timer_usleep(ppu_context*);}
''')
            (out/'mag_v212_wws_fence_guards.h').write_text('''static constexpr FenceGuard fence_guards[]={
{0x1a5ba8,204,0xb14747087aa06395ULL},{0x7ffd40,156,0xeb4f61260020abd5ULL},{0xb7f814,16,0x88201fb960ff6465ULL}};
''')
            (out/'mag_v212_renderer_atomic_guards.h').write_text('''static constexpr RendererAtomicGuard renderer_atomic_guards[]={
{0x100,16,0x88201fb960ff6465ULL},{0x200,16,0x88201fb960ff6465ULL},{0x300,16,0x88201fb960ff6465ULL}};
''')
            subprocess.run(['c++','-std=c++17','-pthread','-DFIXTURE_ATOMIC_API','-I',str(out),'-I',str(ROOT/'src'),
                str(ROOT/'src/v212_wws_fence_observer.cpp'),str(ROOT/'src/v212_renderer_atomics.cpp'),
                str(ROOT/'tests/v212_wws_fence_fixture.cpp'),'-o',str(out/'fixture')],check=True)
            result=subprocess.run([str(out/'fixture'),'atomic-enabled'],capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(result.stderr.count(' retained_window '),1,result.stderr)
            self.assertEqual(result.stderr.count(' snapshot='),8,result.stderr)

    def test_profile_has_exact_engine_and_wait_predicate_guards(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.v212_wws_fence_profile'),
                             'source-qualified fence profile helper is missing')
        from tools import v212_wws_fence_profile as fence
        profile=fence.load_profile()
        self.assertEqual(profile['elf_sha256'],'705a6ec6a25458b2401b869e75e2904597304e2c06d9534a171a1dcd54aca2b3')
        self.assertEqual([(s['address'],s['length']) for s in profile['guard_spans']],
                         [(0x1a5ba8,204),(0x7ffd40,156),(0xb7f814,16)])
        self.assertEqual(profile['sleep_lrs'],[0x1a5bfc,0x1a5c44])
        self.assertIn('policy',profile)
        self.assertEqual(profile['policy']['sha256'],'6a3af90518af72ed790b36b2081ab2040237d378bf3644d4461356b44bcfc58a')
        self.assertIn('fence_guards',fence.guard_header(profile))
        for value in ({},dict(profile,target='retail-v1.0'),dict(profile,sleep_lrs=[0x1a5bfc]),
                      dict(profile,guard_spans=[]), dict(profile,guard_spans=[{}]),
                      dict(profile,semantics={'read_only':False}),dict(profile,unknown=True),
                      dict(profile,policy=dict(profile['policy'],sha256='0'*64))):
            with self.assertRaises(ValueError): fence.validate_profile(value)
        with tempfile.TemporaryDirectory() as directory:
            image=Path(directory)/'engine.elf'; image.write_bytes(b'synthetic wrong image')
            with self.assertRaisesRegex(ValueError,'ELF identity'): fence.verify_engine(image)

    def test_capability_requires_all_bound_sources_and_generated_guards(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.v212_wws_fence_profile'))
        from tools import v212_wws_fence_profile as fence
        from tools.prepare_inputs import sha256_file
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); binary=root/'native'; binary.write_text('synthetic')
            guard=root/'guard.h';guard.write_text(fence.guard_header(fence.load_profile()))
            extensions={name:dict(path=str(ROOT/relative),sha256=sha256_file(ROOT/relative))
                        for name,relative in fence.CAPABILITY_SOURCES.items()}
            extensions['v212-wws-fence-guard']=dict(path=str(guard),sha256=sha256_file(guard))
            receipt=binary.with_suffix('.receipt.json')
            for change in ('missing','tamper','valid'):
                data=json.loads(json.dumps(extensions))
                if change=='missing':del data['v212-wws-fence-adapter']
                if change=='tamper':data['v212-wws-fence-profile']['sha256']='0'*64
                receipt.write_text(json.dumps(dict(extensions=data)))
                if change=='valid':
                    self.assertEqual(fence.validate_capability(binary)['snapshot_limit'],8)
                else:
                    with self.assertRaises(ValueError):fence.validate_capability(binary)
            data['v212-wws-fence-guard']['sha256']='0'*64
            receipt.write_text(json.dumps(dict(extensions=data)))
            with self.assertRaises(ValueError):fence.validate_capability(binary)


if __name__=='__main__':unittest.main()
