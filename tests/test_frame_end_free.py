"""The frame-end job free (docs/frame-end-job-free.md): the shipped hook against a manufactured job
list and record pool, and the lift hook against manufactured generated sources."""
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tools import frame_end_free_hooks as hooks
from tools import provenance

ROOT = Path(__file__).resolve().parents[1]
HEADER = '''#pragma once
#include <stdint.h>
typedef struct ppu_context { uint64_t gpr[32]; } ppu_context;
extern "C" uint16_t vm_read16(uint64_t);
extern "C" uint32_t vm_read32(uint64_t);
'''


class FrameEndFreeRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        (root/'ppu_recomp.h').write_text(HEADER)
        cls.binaries = {}
        for target, flags in (('v1.0', []), ('v2.12', ['-DMAG_RETAIL_V212=1']),
                              ('log', ['-DMAG_RETAIL_V212=1', '-DMAG_FRAME_END_LOG_SECONDS=0'])):
            cls.binaries[target] = root/target
            subprocess.run(['c++', '-std=c++17', '-Wall', '-Wextra', '-Werror', *flags, '-I'+str(root),
                            str(ROOT/'src/mag_frame_end_free.cpp'), str(ROOT/'tests/frame_end_free_fixture.cpp'),
                            '-o', str(cls.binaries[target])], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_model(self, target, *args, wait=None):
        env = {k: v for k, v in os.environ.items() if k != 'MAG_FRAME_END_JOB_WAIT'}
        if wait is not None:
            env['MAG_FRAME_END_JOB_WAIT'] = wait
        return subprocess.run([str(self.binaries[target]), *map(str, args)], capture_output=True, text=True,
                              env=env, timeout=60)

    def test_a_late_pickup_freezes_the_original_call_and_not_the_hooked_one(self):
        for target in self.binaries:
            for args, wait in ((('no-hook',), None), ((), '0')):
                with self.subTest(target=target, original=args or wait):
                    frozen = self.run_model(target, 50, 20, *args, wait=wait)
                    self.assertEqual((frozen.returncode, frozen.stdout), (1, 'frozen at frame 1\n'), frozen.stderr)
            with self.subTest(target=target):
                fixed = self.run_model(target, 50, 20)
                self.assertEqual((fixed.returncode, fixed.stdout), (0, 'ran 50 frames, 0 records left\n'), fixed.stderr)

    def test_an_early_pickup_never_froze(self):
        for wait in (None, '0'):
            result = self.run_model('v2.12', 50, 0, wait=wait)
            self.assertEqual((result.returncode, result.stdout), (0, 'ran 50 frames, 0 records left\n'))
            self.assertEqual(result.stderr, '')

    def test_near_misses_are_counted_with_the_wait_on_or_off(self):
        fixed = self.run_model('v2.12', 50, 20).stderr
        self.assertIn('frame end 1 is the first whose job no SPU had taken up; waiting for it', fixed)
        self.assertRegex(fixed, r'wait on: job still pending at 50 of 50 frame ends in \d+ s \(50 not taken up, 0 running\)')
        # Picked up at the last step before the frame end: running, which the original call survives.
        for wait, word in ((None, 'on'), ('0', 'off')):
            running = self.run_model('v2.12', 5, 2, wait=wait)
            self.assertEqual(running.returncode, 0, running.stdout)
            self.assertRegex(running.stderr, f'wait {word}: job still pending at 5 of 5 frame ends '
                                             r'in \d+ s \(0 not taken up, 5 running\)')
        original = self.run_model('v2.12', 50, 20, wait='0').stderr
        self.assertIn('MAG_FRAME_END_JOB_WAIT=0: freeing it without waiting', original)

    def test_the_job_is_seen_wherever_the_engine_can_keep_its_list(self):
        # A 2.12 engine's list line is at 0x155EBE00. The first version of the hook read nothing from
        # 0x10000000 up, so it never counted; the wait itself worked.
        counted = r'pending at 5 of 5 frame ends in \d+ s \(5 not taken up'
        for target in ('v1.0', 'v2.12'):
            for line in ('00010000', '0FFFFF00', '10000000', '155EBE00', '2FFFFF00'):
                with self.subTest(target=target, line=line):
                    seen = self.run_model(target, 5, 20, 'line='+line)
                    self.assertEqual(seen.returncode, 0, seen.stdout)
                    self.assertRegex(seen.stderr, counted)
            for line in ('30000000', 'FFFFFF00', '0000FF00', '155EBE02'):
                with self.subTest(target=target, line=line):
                    fixed = self.run_model(target, 5, 20, 'line='+line)
                    self.assertEqual((fixed.returncode, fixed.stdout), (0, 'ran 5 frames, 0 records left\n'))
                    self.assertEqual(fixed.stderr.count(f'or list line 0x{line}: pending jobs are not counted'), 1)
                    self.assertNotIn('still pending', fixed.stderr)
                    self.assertEqual(self.run_model(target, 5, 20, 'line='+line, wait='0').returncode, 1)

    def test_each_log_line_has_its_own_period_and_the_session(self):
        # With a period of no length, every frame end reports the one before it.
        lines = [line for line in self.run_model('log', 3, 20).stderr.splitlines() if 'session' in line]
        number = r'(\d+\.\d\d) ms'
        found = [re.search(r'at 1 of 1 frame ends in 0 s \(1 not taken up, 0 running\), ' + number + ' in the call, longest '
                           + number + r'; session: (\d) of (\d), ' + number + ', longest ' + number + '$', line)
                 for line in lines]
        self.assertEqual([(match[3], match[4]) for match in found], [('1', '1'), ('2', '2'), ('3', '3')])
        for match in found:
            self.assertEqual(match[1], match[2])
            self.assertLessEqual(float(match[2]), float(match[6]))
            self.assertLessEqual(float(match[6]), float(match[5]) + 0.01)

    def test_a_job_submitted_twice_is_waited_for_twice(self):
        for target in ('v1.0', 'v2.12'):
            with self.subTest(target=target):
                # No SPU took either one up: the last job gets the first record.
                frozen = self.run_model(target, 50, 20, 'twice', 'no-hook')
                self.assertEqual((frozen.returncode, frozen.stdout), (1, 'frozen at frame 1\n'), frozen.stderr)
                # Delay 1: the first is done and only the second is pending. Its record is the one counted.
                for delay in (20, 1, 0):
                    fixed = self.run_model(target, 50, delay, 'twice')
                    self.assertEqual((fixed.returncode, fixed.stdout), (0, 'ran 50 frames, 0 records left\n'), fixed.stderr)
                    self.assertRegex(fixed.stderr, r'pending at 50 of 50 frame ends in \d+ s \(50 not taken up')

    def test_another_call_and_a_frame_without_the_job_are_left_alone(self):
        foreign = self.run_model('v2.12', 3, 0, 'bad-list')
        self.assertEqual(foreign.returncode, 0, foreign.stdout)
        self.assertEqual(foreign.stderr.count('the original call is kept'), 1)
        idle = self.run_model('v2.12', 3, 20, 'unsubmitted')
        self.assertEqual((idle.returncode, idle.stderr), (0, ''), idle.stdout)


class FrameEndFreeHookTests(unittest.TestCase):
    ELF = '1'*64

    def setUp(self):
        self.call = '        ctx->lr = 0x00000124; func_00000200(ctx); DRAIN_TRAMPOLINE(ctx);\n'
        self.body = 'void func_00000100(ppu_context* ctx) {\n        ctx->gpr[4] = 1;\n' + self.call + '        return;\n}'
        self.source = '#include "ppu_recomp.h"\nvoid func_00000080(ppu_context* ctx) {\n}\n' + self.body + '\n'
        site = dict(lifter_revision='a'*40, function='00000100', return_address='00000124', callee='00000200',
                    body_sha256=hashlib.sha256(self.body.encode()).hexdigest())
        patcher = patch.dict(hooks.SITES, {self.ELF: site})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_adds_only_lines_around_the_one_call(self):
        changed = hooks.instrument_source(self.source, self.ELF)
        self.assertIn(hooks.BEFORE + self.call + hooks.AFTER, changed)
        self.assertIn(hooks.DECLARATION + 'void func_00000100', changed)
        self.assertEqual(hooks.strip_instrumentation(changed), self.source)
        self.assertEqual(hooks.instrument_source(changed, self.ELF), changed)
        other = 'void func_00000080(ppu_context* ctx) {\n}\n'
        self.assertEqual(hooks.instrument_source(other, self.ELF), other)

    def test_refuses_any_other_build(self):
        for wrong in (self.source.replace('gpr[4] = 1', 'gpr[4] = 2'), self.source.replace('0x00000124', '0x00000128'),
                      self.source + self.body + '\n', self.source.replace(self.call, self.call + hooks.BEFORE),
                      '// mag_frame_end_job_free\n' + self.source):
            with self.assertRaises(ValueError):
                hooks.instrument_source(wrong, self.ELF)
        with self.assertRaises(ValueError):
            hooks.review_record('2'*64)

    def test_provenance_accepts_only_the_exact_record_and_lines(self):
        record = hooks.review_record(self.ELF)
        with tempfile.TemporaryDirectory() as tmp:
            unit = Path(tmp)/'ppu_recomp_000.cpp'
            unit.write_text(hooks.instrument_source(self.source, self.ELF))
            hooks.validate_lift(tmp, {hooks.KEY: record}, self.ELF)
            for key, value in (('tool_sha256', '0'*64), ('return_address', '00000128'), ('extra', True)):
                with self.assertRaises(ValueError):
                    hooks.validate_lift(tmp, {hooks.KEY: dict(copy.deepcopy(record), **{key: value})}, self.ELF)
            unit.write_text(self.source)
            with self.assertRaises(ValueError):
                hooks.validate_lift(tmp, {hooks.KEY: record}, self.ELF)
        provenance.validate_v212_lift_extensions({hooks.KEY: record}, self.ELF)
        with self.assertRaises(ValueError):
            provenance.validate_v212_lift_extensions({hooks.KEY: dict(record, function='00000101')}, self.ELF)

    def test_the_sites_follow_the_pinned_lifters_and_engines(self):
        framework = json.loads((ROOT/'profiles/framework.json').read_text())['ps3recomp']
        elfs = {'retail-v1.0': 'lifter-ppu', 'retail-v2.12': 'lifter-ppu-v212'}
        pinned = {elf: site['lifter_revision'] for elf, site in hooks.SITES.items() if elf != self.ELF}
        from tools.targets import get_target
        from tools.movie_picture_hooks import RETAIL_ELF
        expected = {RETAIL_ELF: framework[elfs['retail-v1.0']]['commit']}
        engine, = [pair[1] for name, pair in get_target('retail-v2.12').executables.items() if Path(name).stem == 'mage_g']
        expected[engine] = framework[elfs['retail-v2.12']]['commit']
        self.assertEqual(pinned, expected)

    def test_both_engines_link_the_hook_and_the_docs_name_the_switch(self):
        cmake = (ROOT/'CMakeLists.txt').read_text()
        self.assertRegex(cmake, r'if\(MAG_IMAGE STREQUAL "mage_g"\)\n    target_sources\([^)]*src/mag_frame_end_free.cpp\)')
        self.assertIn('MAG_FRAME_END_JOB_WAIT=0', (ROOT/'docs/frame-end-job-free.md').read_text())
        source = (ROOT/'src/mag_frame_end_free.cpp').read_text()
        for name in re.findall(r'void (mag_\w+)\(', hooks.DECLARATION):
            self.assertIn('extern "C" void ' + name + '(', source)


if __name__ == '__main__':
    unittest.main()
