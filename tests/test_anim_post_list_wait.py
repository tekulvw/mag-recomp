"""Synthetic guest memory, workers and lift units only."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tools import anim_post_list_wait_hooks as hook
from tools import frame_end_free_hooks as frame
from tools import provenance, v212_wide_hooks as wide, v212_fov_hooks as fov, v212_render_hooks as render

ROOT = Path(__file__).resolve().parents[1]
HEADER = """#pragma once
#include <stdint.h>
struct ppu_context { uint64_t gpr[32], thread_id; };
extern "C" {
extern uint8_t *vm_base;
extern uint32_t ppu_vm_size;
uint16_t vm_read16(uint64_t);
uint32_t vm_read32(uint64_t);
uint64_t vm_read64(uint64_t);
void vm_write16(uint64_t, uint16_t);
}
"""


class Wait(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        (folder / 'ppu_recomp.h').write_text(HEADER)
        source = (ROOT / 'src/mag_anim_post_list_wait.cpp').read_text()
        cls.bins = {}
        for name, old, new in [('normal', '', ''), ('no_busy', ' || busy)', ')'),
                               ('no_clear', 'old_records(s.count, true);', ''),
                               ('period', 'LOG_SECONDS 60', 'LOG_SECONDS 0')]:
            if old and source.count(old) != 1:
                raise AssertionError(f'{name} mutation did not match exactly once')
            cpp = folder / (name + '.cpp')
            cpp.write_text(source.replace(old, new))
            binary = folder / (name + ('.exe' if os.name == 'nt' else ''))
            cls.bins[name] = binary
            subprocess.run([os.environ.get('CXX', 'c++'), '-std=c++17', '-O1', '-UNDEBUG',
                            '-Wall', '-Wextra', '-Werror', *([] if os.name == 'nt' else ['-pthread']),
                            '-I' + str(folder), str(cpp), str(ROOT / 'tests/anim_post_list_wait_fixture.cpp'),
                            '-o', str(binary)], check=True)

    def model(self, mode, binary='normal', expected=0, switch=None):
        env = dict(os.environ)
        env.pop('MAG_ANIM_POST_LIST_WAIT', None)
        if switch is not None:
            env['MAG_ANIM_POST_LIST_WAIT'] = switch
        run = subprocess.run([str(self.bins[binary]), mode], env=env, timeout=5, text=True, capture_output=True)
        self.assertEqual(run.returncode, expected, (mode, binary, run.stderr))
        return run.stderr

    def test_original_and_off_stick_while_hook_waits_for_hold(self):
        self.assertFalse(self.model('original'))
        self.assertFalse(self.model('off', switch='0'))
        log = self.model('hold', switch='anything')
        self.assertEqual(log.count('first wait'), 1)
        self.assertIn('session 1 waits', log)
        self.assertIn('longest', log)
        self.assertNotIn('period', log)

    def test_running_result_precedes_free(self):
        self.model('running')

    def test_job_done_before_busy_drops(self):
        self.model('after')

    def test_pending_to_busy_and_counters(self):
        for mode in ('pending', 'lane', 'taken'):
            self.assertIn('first wait', self.model(mode))

    def test_busy_again_after_hook(self):
        self.assertFalse(self.model('rebusy'))

    def test_current_mixed_changed_empty_and_idle(self):
        for mode in ('live', 'mixed', 'changed', 'empty', 'idle'):
            self.assertFalse(self.model(mode))

    def test_invalid_inputs_warn_once_and_keep_original(self):
        for mode in ('job', 'list', 'own', 'thread', 'line', 'unaligned-line', 'instance',
                     'unaligned-instance', 'pool', 'wid'):
            with self.subTest(mode=mode):
                log = self.model(mode)
                self.assertEqual(len(log.splitlines()), 1)
                self.assertRegex(log, r'unexpected .*0x.*keeping original')

    def test_one_second_is_a_warning_only(self):
        log = self.model('slow', 'period')
        self.assertEqual(log.count('still waiting'), 1)
        self.assertIn('busy=1', log)
        self.assertIn('period 1 waits', log)
        self.assertIn('session 1 waits', log)

    def test_mutations_isolate_running_and_rebusy(self):
        # Cross-check both mutants against both safety oracles. A generic
        # crash or timeout cannot pass as the intended failure.
        for binary, running, rebusy in [('no_busy', 12, 0), ('no_clear', 0, 15)]:
            self.model('running', binary, running)
            self.model('rebusy', binary, rebusy)


def unit(site):
    call = f"        ctx->lr = 0x{site['return_address']}; func_{site['callee']}(ctx); DRAIN_TRAMPOLINE(ctx);\n"
    return "void func_" + site['function'] + "(ppu_context* ctx) {\n        synthetic();\n" + call + "}", call


def digest(source):
    return hashlib.sha256(source.encode()).hexdigest()


class Lift(unittest.TestCase):
    def setUp(self):
        self.body, self.call = unit(hook.SITE)
        self.rev = hook.SITE['lifter_revision']
        self.frame, _ = unit(frame.site(hook.ELF))
        for site, body in ((hook.SITE, self.body), (frame.site(hook.ELF), self.frame)):
            change = patch.dict(site, body_sha256=digest(body))
            change.start()
            self.addCleanup(change.stop)
        self.source = self.body + '\n' + self.frame + '\n'

    def test_pins_and_order(self):
        self.assertNotEqual(hook.KEY, frame.KEY)
        a = hook.instrument_source(self.source, hook.ELF)
        self.assertIn(hook.BEFORE + self.call + hook.AFTER, a)
        self.assertEqual(hook.strip_instrumentation(a), self.source)
        self.assertEqual(hook.instrument_source(a, hook.ELF), a)
        both = frame.instrument_source(a, hook.ELF)
        self.assertEqual(both, hook.instrument_source(frame.instrument_source(self.source, hook.ELF), hook.ELF))
        self.assertEqual(frame.strip_instrumentation(hook.strip_instrumentation(both)), self.source)

    def test_refusals(self):
        for source in (self.source.replace('synthetic', 'wrong', 1), self.source * 2,
                       self.source + self.call, self.source + hook.BEFORE, self.source.replace(self.call, self.call * 2)):
            with self.assertRaises(ValueError):
                hook.instrument_source(source, hook.ELF)
        with self.assertRaises(ValueError):
            hook.instrument_source(self.source, '0' * 64)
        with self.assertRaises(ValueError):
            hook.review_record(hook.ELF, '0' * 40)
        with patch.dict(render.Cohort.PINS, {hook.SITE['function']: 'fake'}), self.assertRaises(ValueError):
            hook.review_record(hook.ELF, self.rev)

    def test_finished_lift(self):
        review = hook.review_record(hook.ELF, self.rev)
        record = dict(target='retail-v2.12', elf_sha256=hook.ELF, sdk_revision=self.rev,
                      lifter_role='lifter-ppu-v212', status='complete', exit_code=0, audit_exit=0)
        both = frame.instrument_source(hook.instrument_source(self.source, hook.ELF), hook.ELF)
        record[frame.KEY] = frame.review_record(hook.ELF)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / 'ppu_recomp_000.cpp'

            def validate(source, meta):
                path.write_bytes(source.encode())
                data = dict(meta, outputs={path.name: digest(source)})
                (root / 'provenance.json').write_text(json.dumps(data))
                provenance.validate_lift(root, hook.ELF, 'retail-v2.12')

            with self.assertRaises(ValueError):
                validate(both, record)
            record[hook.KEY] = review
            validate(both, record)
            for value in (dict(review, function='00000000'), frame.review_record(hook.ELF)):
                with self.assertRaises(ValueError):
                    validate(both, dict(record, **{hook.KEY: value}))
            for missing in (hook.BEFORE, hook.AFTER, hook.DECLARATION, frame.BEFORE):
                with self.assertRaises(ValueError):
                    validate(both.replace(missing, ''), record)

    def test_generator_records_both_before_hashing_outputs(self):
        from tools import lift
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            elf = root / 'mage_g.elf'
            elf.write_bytes(b'synthetic')
            functions, imports = root / 'functions.json', root / 'imports.json'
            functions.write_bytes(b'[]')
            imports.write_bytes(b'[]')
            summary = dict(target='retail-v2.12', image='mage_g', elf_sha256=hook.ELF,
                           sdk_revision=lift.SDK_REVISION, code_end='0x100',
                           manifests=dict(functions_sha256=digest('[]'), imports_sha256=digest('[]')))
            (root / 'summary.json').write_text(json.dumps(summary))

            def generate(command, output):
                output.mkdir()
                camera = 'void func_00000100(ppu_context* ctx) {\n' + fov.CALL + '}\n'
                consumers = ''.join(f'void func_{name}(ppu_context* ctx) {{\n}}\n' for name in wide.FUNCTIONS)
                (output / 'ppu_recomp_000.cpp').write_text(self.source + camera + consumers)
                return dict(command=command, exit_code=0)

            out = root / 'out'
            profile = root / 'images.json'
            profile.write_text(json.dumps(dict(images=dict(mage_g=dict(elf_sha256=hook.ELF)))))
            with patch.object(lift, 'validate_target_output'), patch.object(lift, 'check_sdk'), \
                 patch.object(lift, 'data_path', return_value=profile), patch.object(lift, 'validate_target_profile'), \
                 patch.object(lift, 'verify_hash'), patch.object(lift, 'run_generator', side_effect=generate), \
                 patch.object(lift.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0)), \
                 patch('tools.v212_movie_picture_hooks.verify_source', return_value=None):
                meta = lift.generate_lift(elf, functions, imports, root / 'sdk', out, target='retail-v2.12')
            self.assertEqual(meta[hook.KEY], hook.review_record(hook.ELF, self.rev))
            self.assertEqual(meta[wide.KEY], wide.review_record(hook.ELF, self.rev))
            self.assertEqual(meta[fov.KEY], fov.review_record(hook.ELF, self.rev))
            self.assertEqual(meta[frame.KEY], frame.review_record(hook.ELF))
            changed = (out / 'ppu_recomp_000.cpp').read_text()
            self.assertIn(hook.BEFORE, changed)
            self.assertIn(frame.BEFORE, changed)
            self.assertIn(fov.BEFORE + fov.CALL, changed)
            self.assertEqual(meta['outputs']['ppu_recomp_000.cpp'], lift.sha256_file(out / 'ppu_recomp_000.cpp'))
