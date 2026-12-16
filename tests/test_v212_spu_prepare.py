"""Synthetic preparation and registration boundaries for the 2.12 SPU source set."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from tools import v212_spu_prepare as prepare


def program(kind='embedded_elf', sha='1' * 64):
    return dict(kind=kind, sha256=sha, size=4, entry=0x3000, role=None,
                abi_verified=False, occurrences=[dict(image='mage_g', file_offset=0x100, guest_ea=0x10100)],
                expected_unsupported_count=0)


class PreparationTests(unittest.TestCase):
    def test_changed_occurrence_or_missing_program_rejects_registration_plan(self):
        expected = program()
        manifest = dict(programs=[expected])
        prepare.validate_inventory(manifest, [dict(expected)])
        changed = dict(expected, occurrences=[dict(image='mage_g', file_offset=0x110, guest_ea=0x10110)])
        with self.assertRaises(ValueError):
            prepare.validate_inventory(manifest, [changed])
        with self.assertRaises(ValueError):
            prepare.validate_inventory(manifest, [])

    def test_duplicate_content_id_rejects_instead_of_registering_wrong_functions(self):
        a = program(sha='1234567' + '0' * 57)
        b = program(sha='1234567' + 'f' * 57)
        with self.assertRaises(ValueError):
            prepare.assign_image_ids([a, b])

    def test_ids_are_bound_to_content_and_not_input_order_or_old_role(self):
        a, b = program(), program(sha='2' * 64)
        ids = prepare.assign_image_ids([b, a])
        self.assertEqual(ids[a['sha256']], 0x11111111)
        self.assertEqual(ids[b['sha256']], 0x12222222)
        self.assertEqual(ids, prepare.assign_image_ids([a, b]))

    def test_ambiguous_full_or_text_runtime_fingerprint_rejects_registration(self):
        a = dict(program(), _raw=bytes(4) + b'a', _layout=dict(executable=[dict(off=0, filesz=4)]))
        b = dict(program(sha='2' * 64), _raw=bytes(4) + b'b', _layout=dict(executable=[dict(off=0, filesz=4)]))
        with self.assertRaises(ValueError):
            prepare.registration_plan([a, b], prepare.assign_image_ids([a, b]))

    @unittest.skipUnless(shutil.which('cc'), 'C compiler required')
    def test_executed_unsupported_site_halts_with_diagnostic(self):
        source = 'int main(void) { /* TODO spu: .word 0x12345678 */ spu_unsupported(0x20, ".word"); return 0; }'
        guarded, count = prepare.guard_source(source)
        self.assertEqual(count, 1)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'test.c').write_text(guarded)
            subprocess.run(['cc', str(root / 'test.c'), '-o', str(root / 'test')], check=True, capture_output=True)
            run = subprocess.run([str(root / 'test')], capture_output=True, text=True)
            self.assertEqual(run.returncode, 86)
            self.assertIn('unsupported 2.12 SPU', run.stderr)

    @unittest.skipUnless(shutil.which('cc'), 'C compiler required')
    def test_compiled_registry_binds_exact_workload_job_and_explicit_taskset_policy(self):
        elf = dict(program(), _raw=bytes(4), _layout=dict(executable=[dict(off=0, filesz=4)]))
        job = dict(program('raw_wws', '2' * 64), _raw=bytes(0x34), size=0x34,
                   entry=0x4030, unexamined_tail_bytes=0,
                   occurrences=[dict(image='mage_g', file_offset=0x200, guest_ea=0x20200)])
        rows = [elf, job]
        generated = prepare.render_registration(rows, prepare.assign_image_ids(rows))
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'mag_v212_spu_registration.h').write_text(prepare.CALLBACK_HEADER)
            (root / 'spu_workload.h').write_text("""#include <stdint.h>
                typedef struct { int unused; } spu_context;
                void spu_workload_register_img(uint64_t, void(*)(spu_context*), int, const char*);
                """)
            (root / 'spu_overlay_residency.h').write_text("""typedef struct {
                uint32_t lsa, size; const uint8_t *bytes; } spu_overlay_code_segment;
                int spu_overlay_register_verified_region(uint32_t,uint32_t,uint32_t,int,const spu_overlay_code_segment*,unsigned);
                """)
            (root / 'registry.c').write_text(generated)
            (root / 'driver.c').write_text("""#include <stdint.h>
                #include <assert.h>
                #include "mag_v212_spu_registration.h"
                typedef struct { int unused; } spu_context;
                typedef struct { uint32_t lsa,size; const uint8_t *bytes; } segment;
                static int images,workloads,jobs,tasks,last_image;
                void spu_begin_image(int id) { last_image=id; }
                void audit_1111111111111111_spu_recomp_register(void) { assert(last_image==0x11111111);images++; }
                void audit_2222222222222222_spu_recomp_register(void) { assert(last_image==0x12222222);images++; }
                void audit_1111111111111111_spu_func_00003000(spu_context *c) { (void)c; }
                void audit_2222222222222222_spu_func_00004030(spu_context *c) { (void)c; }
                void spu_workload_register_img(uint64_t fp,void(*entry)(spu_context*),int id,const char *name) {
                    uint64_t want=1469598103934665603ULL;
                    for(int i=0;i<4;i++) want*=1099511628211ULL;
                    assert(fp==want);assert(id==0x11111111);assert(entry==audit_1111111111111111_spu_func_00003000);
                    assert(name);workloads++;
                }
                int spu_overlay_register_verified_region(uint32_t ea,uint32_t load,uint32_t span,int id,const segment *code,unsigned count) {
                    assert(ea==0x20200);assert(load==0x4000);assert(span==0x34);assert(id==0x12222222);
                    assert(count==1);assert(code->lsa==0x4030);assert(code->size==4);assert(code->bytes[0]==0);jobs++;return 1;
                }
                void spu_taskset_register_task_elf(uint32_t ea,int image,int policy) {
                    assert(ea==0x10100);assert(image==0x11111111);assert(policy==777);tasks++;
                }
                int main(void) {
                    mag_v212_spu_register_all();mag_v212_spu_register_tasksets(777);mag_v212_spu_register_tasksets(777);
                    assert(images==2);assert(workloads==1);assert(jobs==1);assert(tasks==1);assert(last_image==0);return 0;
                }
                """)
            subprocess.run(['cc', '-I', str(root), str(root / 'registry.c'), str(root / 'driver.c'),
                            '-o', str(root / 'test')], check=True, capture_output=True)
            subprocess.run([str(root / 'test')], check=True, capture_output=True)

    def elf_and_module(self):
        """A synthetic SPU ELF whose executable load at 0x4000 is a WWS module image."""
        body = bytes((n * 7) & 0xFF for n in range(0x200))
        elf_raw = bytes(0x80) + body + bytes(0x40)
        elf = dict(program(sha='a' * 64), _raw=elf_raw, size=len(elf_raw),
                   _layout=dict(executable=[dict(addr=0x4000, off=0x80, filesz=len(body))]),
                   executable_ranges=[(0x4000, 0x4010), (0x4080, 0x4180)],
                   occurrences=[dict(image='mage_g', file_offset=0x1000, guest_ea=0x11000)])
        module = dict(program('raw_wws', 'b' * 64), _raw=body + bytes(0x20), size=len(body) + 0x20,
                      entry=0x4080, occurrences=[dict(image='mage_g', file_offset=0x1080, guest_ea=0x11080)])
        return elf, module

    def test_wws_module_inside_spu_elf_takes_the_elf_executable_extent(self):
        elf, module = self.elf_and_module()
        self.assertEqual(prepare.containing_elf_extents([elf, module]), {'b' * 64: ('a' * 64, 0x4180)})
        reviewed = dict(module, code_extent=dict(basis='test', elf_sha256='a' * 64, end=0x4180))
        prepare.apply_code_extents(dict(programs=[elf, reviewed]), [elf, module])
        self.assertEqual((module['code_extent_elf'], module['code_end']), ('a' * 64, 0x4180))

    def test_wws_extent_must_match_its_reviewed_record_both_ways(self):
        elf, module = self.elf_and_module()
        with self.assertRaises(ValueError):
            prepare.apply_code_extents(dict(programs=[elf, module]), [elf, module])
        wrong = dict(module, code_extent=dict(basis='test', elf_sha256='a' * 64, end=0x4100))
        with self.assertRaises(ValueError):
            prepare.apply_code_extents(dict(programs=[elf, wrong]), [elf, module])
        elsewhere = dict(module, occurrences=[dict(image='mage_g', file_offset=0x2000, guest_ea=0x12000)])
        right = dict(module, code_extent=dict(basis='test', elf_sha256='a' * 64, end=0x4180))
        with self.assertRaises(ValueError):
            prepare.apply_code_extents(dict(programs=[elf, right]), [elf, elsewhere])
        self.assertNotIn('code_end', elsewhere)

    def test_wws_module_with_other_bytes_than_its_elf_load_is_rejected(self):
        elf, module = self.elf_and_module()
        module['_raw'] = b'\xff' + module['_raw'][1:]
        with self.assertRaises(ValueError):
            prepare.containing_elf_extents([elf, module])

    @unittest.skipUnless(shutil.which('cc'), 'C compiler required')
    def test_elf_extent_registration_has_a_direct_span_restore_switch(self):
        job = dict(program('raw_wws', '2' * 64), _raw=bytes(range(0x80)), size=0x80,
                   entry=0x4030, unexamined_tail_bytes=0x10, direct_code_end=0x4040,
                   code_extent_elf='a' * 64, code_end=0x4070,
                   occurrences=[dict(image='mage_g', file_offset=0x200, guest_ea=0x20200)])
        generated = prepare.render_registration([job], prepare.assign_image_ids([job]))
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'mag_v212_spu_registration.h').write_text(prepare.CALLBACK_HEADER)
            (root / 'spu_workload.h').write_text('#include <stdint.h>\ntypedef struct { int unused; } spu_context;\n')
            (root / 'spu_overlay_residency.h').write_text("""typedef struct {
                uint32_t lsa, size; const uint8_t *bytes; } spu_overlay_code_segment;
                int spu_overlay_register_verified_region(uint32_t,uint32_t,uint32_t,int,const spu_overlay_code_segment*,unsigned);
                """)
            (root / 'registry.c').write_text(generated)
            (root / 'driver.c').write_text("""#include <stdint.h>
                #include <stdio.h>
                typedef struct { int unused; } spu_context;
                typedef struct { uint32_t lsa,size; const uint8_t *bytes; } segment;
                void spu_begin_image(int id) { (void)id; }
                void audit_2222222222222222_spu_recomp_register(void) {}
                void audit_2222222222222222_spu_func_00004030(spu_context *c) { (void)c; }
                int spu_overlay_register_verified_region(uint32_t ea,uint32_t load,uint32_t span,int id,const segment *code,unsigned count) {
                    printf("%x %x %x %u %x %x\\n", ea, load, span, count, code->lsa, code->size);
                    return code->bytes[code->size - 1] == (uint8_t)(code->lsa - load + code->size - 1);
                }
                void spu_taskset_register_task_elf(uint32_t ea,int image,int policy) { (void)ea;(void)image;(void)policy; }
                int main(void) { return 0; }
                """)
            subprocess.run(['cc', '-I', str(root), str(root / 'registry.c'), str(root / 'driver.c'),
                            '-o', str(root / 'test')], check=True, capture_output=True)
            arms = {}
            for value in (None, '1', '0'):
                env = {k: v for k, v in os.environ.items() if k != 'MAG_V212_WWS_ELF_EXTENT'}
                if value is not None:
                    env['MAG_V212_WWS_ELF_EXTENT'] = value
                run = subprocess.run([str(root / 'test')], check=True, capture_output=True, text=True, env=env)
                arms[value] = (run.stdout.strip(), run.stderr)
            self.assertEqual(arms[None][0], '20200 4000 70 1 4030 40')
            self.assertEqual(arms['1'], arms[None])
            self.assertIn('extent on for 1 module', arms[None][1])
            self.assertEqual(arms['0'][0], '20200 4000 40 1 4030 10')
            self.assertIn('extent off for 1 module', arms['0'][1])

    def test_lift_options_default_off_and_apply_left_to_right(self):
        self.assertEqual(prepare.parse_lift_options('none'), frozenset())
        self.assertEqual(prepare.parse_lift_options(''), frozenset())
        self.assertEqual(prepare.parse_lift_options('v1'), frozenset(prepare.V1_LIFT_OPTIONS))
        self.assertNotIn('const-indirect', prepare.parse_lift_options('v1'))
        self.assertEqual(prepare.parse_lift_options('v1,-merge-chunks'),
                         frozenset(prepare.V1_LIFT_OPTIONS) - {'merge-chunks'})
        self.assertEqual(prepare.parse_lift_options('v1,const-indirect'),
                         frozenset(prepare.V1_LIFT_OPTIONS) | {'const-indirect'})
        self.assertEqual(prepare.parse_lift_options('v1,none,promote-regs'), frozenset({'promote-regs'}))
        for name in ('byte-idioms', 'inline-machstat'):
            self.assertNotIn(name, prepare.parse_lift_options('v1,const-indirect'))
        self.assertEqual(prepare.parse_lift_options('v1,const-indirect,byte-idioms,inline-machstat'),
                         frozenset(prepare.V1_LIFT_OPTIONS) | {'const-indirect', 'byte-idioms', 'inline-machstat'})
        # The SDK lifter reads the machine status inline only with inline channels.
        with self.assertRaisesRegex(ValueError, 'inline-machstat requires inline-channels'):
            prepare.parse_lift_options('v1,-inline-channels,inline-machstat')
        self.assertNotIn('lean-calls', prepare.parse_lift_options('v1,const-indirect'))
        self.assertEqual(prepare.parse_lift_options('v1,const-indirect,byte-idioms,lean-calls'),
                         frozenset(prepare.V1_LIFT_OPTIONS) | {'const-indirect', 'byte-idioms', 'lean-calls'})
        with self.assertRaisesRegex(ValueError, 'lean-calls requires promote-regs'):
            prepare.parse_lift_options('v1,-promote-regs,lean-calls')
        for bad in ('fast', 'v1,-v1', '--promote-regs', 'promote_regs'):
            with self.assertRaises(ValueError):
                prepare.parse_lift_options(bad)

    def test_lift_options_follow_the_v1_kinds(self):
        every = prepare.parse_lift_options('v1')
        self.assertEqual(prepare.program_lift(program('raw_wws'), every),
                         (('--promote-regs', '--inline-channels', '--merge-chunks'), True))
        self.assertEqual(prepare.program_lift(program('known_policy'), every),
                         (('--promote-regs', '--inline-channels'), False))
        self.assertEqual(prepare.program_lift(program('embedded_elf'), every), ((), False))
        self.assertEqual(prepare.program_lift(program('raw_wws'), frozenset()), ((), False))
        extra = every | {'const-indirect'}
        self.assertEqual(prepare.program_lift(program('raw_wws'), extra),
                         (('--promote-regs', '--inline-channels', '--merge-chunks', '--const-indirect'), True))
        self.assertEqual(prepare.program_lift(program('known_policy'), extra),
                         (('--promote-regs', '--inline-channels'), False))
        idioms = extra | {'byte-idioms', 'inline-machstat', 'lean-calls'}
        self.assertEqual(prepare.program_lift(program('raw_wws'), idioms),
                         (('--promote-regs', '--inline-channels', '--merge-chunks', '--const-indirect',
                           '--byte-idioms', '--inline-machstat', '--lean-calls'), True))
        # The WWS policy (the native Edge geometry seam pins its payload function) and the embedded
        # ELFs lift as before.
        self.assertEqual(prepare.program_lift(program('known_policy'), idioms),
                         (('--promote-regs', '--inline-channels'), False))
        self.assertEqual(prepare.program_lift(program('embedded_elf'), idioms), ((), False))

    def span_arms(self, jobs):
        """stdout per switch arm of a compiled registration of `jobs`."""
        generated = prepare.render_registration(jobs, prepare.assign_image_ids(jobs))
        externs = ''.join(f"void audit_{job['sha256'][:16]}_spu_recomp_register(void) {{}}\n"
                          f"void audit_{job['sha256'][:16]}_spu_func_{job['entry']:08X}(spu_context *c) {{ (void)c; }}\n"
                          for job in jobs)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'mag_v212_spu_registration.h').write_text(prepare.CALLBACK_HEADER)
            (root / 'spu_workload.h').write_text('#include <stdint.h>\ntypedef struct { int unused; } spu_context;\n')
            (root / 'spu_overlay_residency.h').write_text("""typedef struct {
                uint32_t lsa, size; const uint8_t *bytes; } spu_overlay_code_segment;
                int spu_overlay_register_verified_region(uint32_t,uint32_t,uint32_t,int,const spu_overlay_code_segment*,unsigned);
                """)
            (root / 'registry.c').write_text(generated)
            (root / 'driver.c').write_text("""#include <stdint.h>
                #include <stdio.h>
                typedef struct { int unused; } spu_context;
                typedef struct { uint32_t lsa,size; const uint8_t *bytes; } segment;
                void spu_begin_image(int id) { (void)id; }
                """ + externs + """
                int spu_overlay_register_verified_region(uint32_t ea,uint32_t load,uint32_t span,int id,const segment *code,unsigned count) {
                    printf("%x:%x:%x ", ea, span, code->size);
                    return span - (code->lsa - load) == code->size;
                }
                void spu_taskset_register_task_elf(uint32_t ea,int image,int policy) { (void)ea;(void)image;(void)policy; }
                int main(void) { return 0; }
                """)
            subprocess.run(['cc', '-I', str(root), str(root / 'registry.c'), str(root / 'driver.c'),
                            '-o', str(root / 'test')], check=True, capture_output=True)
            arms = {}
            for elf in (None, '0'):
                for static in (None, '0'):
                    env = {k: v for k, v in os.environ.items()
                           if k not in ('MAG_V212_WWS_ELF_EXTENT', 'MAG_V212_WWS_STATIC_INDIRECT')}
                    env.update({k: v for k, v in (('MAG_V212_WWS_ELF_EXTENT', elf),
                                                  ('MAG_V212_WWS_STATIC_INDIRECT', static)) if v is not None})
                    run = subprocess.run([str(root / 'test')], check=True, capture_output=True, text=True, env=env)
                    arms[(elf, static)] = (run.stdout.strip(), run.stderr)
            return arms

    @unittest.skipUnless(shutil.which('cc'), 'C compiler required')
    def test_static_indirect_registration_keeps_both_restore_switches(self):
        audio = dict(program('raw_wws', '2' * 64), _raw=bytes(range(0x80)), size=0x80,
                     entry=0x4030, unexamined_tail_bytes=0x10, direct_code_end=0x4040,
                     static_code_end=0x4050, code_extent_elf='a' * 64, code_end=0x4070,
                     occurrences=[dict(image='mage_g', file_offset=0x200, guest_ea=0x20200)])
        job = dict(program('raw_wws', '3' * 64), _raw=bytes(range(0x80)), size=0x80,
                   entry=0x4030, unexamined_tail_bytes=0x20, direct_code_end=0x4048, static_code_end=0x4060,
                   occurrences=[dict(image='mage_g', file_offset=0x300, guest_ea=0x30300)])
        arms = self.span_arms([audio, job])
        self.assertEqual(arms[(None, None)][0], '20200:70:40 30300:60:30')
        self.assertEqual(arms[(None, '0')][0], '20200:70:40 30300:48:18')
        self.assertEqual(arms[('0', None)][0], '20200:50:20 30300:60:30')
        self.assertEqual(arms[('0', '0')][0], '20200:40:10 30300:48:18')
        self.assertIn('ELF code extent on for 1 module', arms[(None, None)][1])
        self.assertIn('static indirect extent on for 2 module', arms[(None, None)][1])
        self.assertIn('static indirect extent off for 2 module', arms[('0', '0')][1])

    @unittest.skipUnless(shutil.which('cc'), 'C compiler required')
    def test_static_extent_reaching_the_elf_extent_leaves_only_the_static_switch(self):
        audio = dict(program('raw_wws', '2' * 64), _raw=bytes(range(0x80)), size=0x80,
                     entry=0x4030, unexamined_tail_bytes=0x10, direct_code_end=0x4040,
                     static_code_end=0x4070, code_extent_elf='a' * 64, code_end=0x4070,
                     occurrences=[dict(image='mage_g', file_offset=0x200, guest_ea=0x20200)])
        arms = self.span_arms([audio])
        self.assertEqual(arms[(None, None)][0], '20200:70:40')
        self.assertEqual(arms[('0', None)][0], '20200:70:40')
        self.assertEqual(arms[(None, '0')][0], '20200:40:10')
        self.assertNotIn('ELF code extent', arms[(None, None)][1])

    def test_a_module_lifted_past_its_proven_extent_is_refused(self):
        job = dict(program('raw_wws', '3' * 64), _raw=bytes(range(0x80)), size=0x80,
                   entry=0x4030, unexamined_tail_bytes=0x10, direct_code_end=0x4048, static_code_end=0x4060,
                   occurrences=[dict(image='mage_g', file_offset=0x300, guest_ea=0x30300)])
        with self.assertRaises(ValueError):
            prepare.registration_plan([job], prepare.assign_image_ids([job]))

    def test_source_check_rejects_escape_drift_and_added_translation_units(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'one.c').write_text('int x;')
            outputs = {'one.c': prepare.sha256_file(root / 'one.c')}
            self.assertEqual(prepare.checked_source_files(root, outputs), [root.resolve() / 'one.c'])
            with self.assertRaises(ValueError):
                prepare.checked_source_files(root, {'../outside.c': '0' * 64})
            (root / 'one.c').write_text('int y;')
            with self.assertRaises(ValueError):
                prepare.checked_source_files(root, outputs)
            (root / 'one.c').write_text('int x;')
            (root / 'extra.c').write_text('int z;')
            with self.assertRaises(ValueError):
                prepare.checked_source_files(root, outputs)

    def test_cmake_paths_rebase_to_checked_directory(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            output = root / 'moved'
            output.mkdir()
            (output / 'one.c').write_text('int x;')
            prepare.write_sources(root / 'sources.cmake', output, [output / 'one.c'])
            if shutil.which('cmake'):
                script = root / 'probe.cmake'
                script.write_text('include("' + (root / 'sources.cmake').as_posix() + '")\n'
                                  'if(NOT EXISTS "${MAG_V212_SPU_SOURCES}")\nmessage(FATAL_ERROR "missing")\nendif()\n')
                subprocess.run(['cmake', '-P', str(script)], check=True, capture_output=True)


if __name__ == '__main__':
    unittest.main()
