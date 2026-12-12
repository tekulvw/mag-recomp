"""The opt-in payload-override seam: guards only the original payload call, composes with the trace hooks, records itself."""
import hashlib
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import tools.payload_override_hooks as hooks
from tools.graphics_payload_hooks import instrument_source as trace_instrument

ROOT = Path(__file__).resolve().parents[1]
ORIGINAL = ("void mag_wws_policy_spu_func_00003190(spu_context* ctx) {\n"
            " ctx->host_depth++; spu_indirect_branch(ctx); spu_drain_call(ctx, 0x3260); ctx->host_depth--;\n}\n")
PIN = hashlib.sha256(ORIGINAL.rstrip('\n').encode()).hexdigest()


class PayloadOverrideHooks(unittest.TestCase):
    def test_guards_the_original_call_only(self):
        new = hooks.instrument_source(ORIGINAL, PIN)
        self.assertIn(hooks.GUARD_OPEN + hooks.CALL + hooks.GUARD_CLOSE, new)
        self.assertEqual(new.count('spu_indirect_branch'), 1)
        self.assertTrue(new.startswith(hooks.DECLARATION))
        self.assertEqual(new, hooks.instrument_source(new, PIN))

    def test_after_trace_hooks(self):
        traced = trace_instrument(ORIGINAL, PIN)
        new = hooks.instrument_source(traced, PIN)
        self.assertLess(new.index('mag_graphics_payload_begin'), new.index(hooks.GUARD_OPEN))
        self.assertGreater(new.index('mag_graphics_payload_end'), new.index(hooks.GUARD_CLOSE + ' '))
        self.assertEqual(hooks.original_body(new[new.index('void '):].rstrip('\n')), ORIGINAL.rstrip('\n'))

    def test_guards_a_promoted_call_site_after_its_register_stores(self):
        promoted = ("void mag_wws_policy_spu_func_00003190(spu_context* ctx) {\n"
                    " ctx->host_depth++; ctx->gpr[0] = SPU_PR_U(rg0); spu_indirect_branch(ctx); "
                    "spu_drain_call(ctx, 0x3260); ctx->host_depth--; rg78 = SPU_PR_V(ctx->gpr[78]);\n}\n")
        pin = hashlib.sha256(promoted.rstrip('\n').encode()).hexdigest()
        new = hooks.instrument_source(trace_instrument(promoted, pin), pin)
        self.assertLess(new.index('ctx->gpr[0] = SPU_PR_U(rg0);'), new.index('mag_graphics_payload_begin'))
        self.assertLess(new.index('mag_graphics_payload_begin'), new.index(hooks.GUARD_OPEN))
        self.assertLess(new.index(hooks.GUARD_CLOSE), new.index('rg78 = SPU_PR_V(ctx->gpr[78]);'))
        self.assertEqual(hooks.original_body(new[new.index('void '):].rstrip('\n')), promoted.rstrip('\n'))

    def test_mismatch_closed(self):
        with self.assertRaises(ValueError):
            hooks.instrument_source(ORIGINAL.replace('0x3260', '0x3264'), PIN)
        with self.assertRaises(ValueError):
            hooks.instrument_source('void mag_wws_policy_spu_func_00003190(spu_context* ctx) {\n return;\n}', None)

    def test_apply_records_receipt_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp); (directory / 'mag_wws_policy').mkdir()
            path = directory / 'mag_wws_policy/spu_recomp.c'; path.write_text(ORIGINAL)
            record = dict(status='complete', policy_sha256=hooks.POLICY_SHA,
                          outputs={'mag_wws_policy/spu_recomp.c': hashlib.sha256(path.read_bytes()).hexdigest()})
            (directory / 'provenance.json').write_text(json.dumps(record))
            with mock.patch.object(hooks, 'FUNCTION_SHA', PIN):
                first = hooks.apply_hooks(directory)
                self.assertEqual(first['payload_override_hooks']['call_pc'], '0x325C')
                self.assertEqual(first['outputs']['mag_wws_policy/spu_recomp.c'],
                                 hashlib.sha256(path.read_bytes()).hexdigest())
                text = path.read_text()
                self.assertEqual(hooks.apply_hooks(directory), first)
                self.assertEqual(path.read_text(), text)

    def test_apply_keeps_a_windows_receipt_key(self):
        # Lifts on Windows record outputs with backslashes; the hash must replace that entry.
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp); (directory / 'mag_wws_policy').mkdir()
            path = directory / 'mag_wws_policy/spu_recomp.c'; path.write_text(ORIGINAL)
            key = 'mag_wws_policy\\spu_recomp.c'
            record = dict(status='complete', policy_sha256=hooks.POLICY_SHA,
                          outputs={key: hashlib.sha256(path.read_bytes()).hexdigest()})
            (directory / 'provenance.json').write_text(json.dumps(record))
            with mock.patch.object(hooks, 'FUNCTION_SHA', PIN), \
                    mock.patch.object(hooks, 'verify_hash', lambda p, d: None):
                result = hooks.apply_hooks(directory)
            self.assertEqual(list(result['outputs']), [key])
            self.assertEqual(result['outputs'][key], hashlib.sha256(path.read_bytes()).hexdigest())

    def test_retail_v212_preparation(self):
        # tools/v212_spu_prepare.py output: the same policy bytes, lifted under the preparation's
        # symbol prefix in known_policy_<sha>/, with POSIX receipt keys and a target field.
        original = ORIGINAL.replace('mag_wws_policy_', hooks.V212_PREFIX)
        pin = hashlib.sha256(original.rstrip('\n').encode()).hexdigest()
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            path = directory / hooks.V212_POLICY_SOURCE
            path.parent.mkdir()
            path.write_text(original)
            other = directory / 'raw_wws_x/spu_recomp.c'
            other.parent.mkdir()
            other.write_text('/* another program */\n')
            record = dict(status='complete', target='retail-v2.12',
                          programs=[dict(kind='known_policy', sha256=hooks.POLICY_SHA), dict(kind='raw_wws', sha256='0' * 64)],
                          outputs={hooks.V212_POLICY_SOURCE: hashlib.sha256(path.read_bytes()).hexdigest(),
                                   'raw_wws_x/spu_recomp.c': hashlib.sha256(other.read_bytes()).hexdigest()})
            (directory / 'provenance.json').write_text(json.dumps(record))
            with mock.patch.object(hooks, 'V212_FUNCTION_SHA', pin):
                first = hooks.apply_hooks(directory)
                self.assertEqual(first['payload_override_hooks']['original_function_sha256'], pin)
                self.assertEqual(first['target'], 'retail-v2.12')
                self.assertEqual(first['outputs'][hooks.V212_POLICY_SOURCE], hashlib.sha256(path.read_bytes()).hexdigest())
                self.assertEqual(first['outputs']['raw_wws_x/spu_recomp.c'], record['outputs']['raw_wws_x/spu_recomp.c'])
                text = path.read_text()
                self.assertIn(hooks.GUARD_OPEN + hooks.CALL + hooks.GUARD_CLOSE, text)
                self.assertEqual(hooks.apply_hooks(directory), first)
                self.assertEqual(path.read_text(), text)
            # the v1 pin never applies to the 2.12 lift, nor the 2.12 pin to the v1 lift
            with self.assertRaises(ValueError):
                hooks.instrument_source(original, None)
            with self.assertRaises(ValueError):
                hooks.instrument_source(ORIGINAL, pin, hooks.V212_FUNCTION)

    def test_retail_v212_lift_options_select_the_promoted_pin(self):
        policy = [dict(kind='known_policy', sha256=hooks.POLICY_SHA)]
        for options, pin in (([], hooks.V212_FUNCTION_SHA), (None, hooks.V212_FUNCTION_SHA),
                             (['inline-channels'], hooks.V212_FUNCTION_SHA),
                             (['promote-regs'], hooks.V212_PROMOTED_FUNCTION_SHA),
                             (['promote-regs', 'inline-channels', 'merge-chunks', 'static-indirect'],
                              hooks.V212_PROMOTED_FUNCTION_SHA)):
            record = dict(status='complete', target='retail-v2.12', programs=policy)
            if options is not None:
                record['lift_options'] = options
            with self.subTest(options=options):
                self.assertEqual(hooks.policy_lift(record)[2], pin)
        self.assertNotEqual(hooks.V212_FUNCTION_SHA, hooks.V212_PROMOTED_FUNCTION_SHA)
        with self.assertRaises(ValueError):
            hooks.policy_lift(dict(status='complete', target='retail-v2.12', programs=policy,
                                   lift_options='promote-regs'))

    def test_retail_v212_preparation_with_and_without_lift_options(self):
        # The two forms the preparation emits for the payload function: plain (no options) and
        # register-promoted (lift options with promote-regs), each applied end to end.
        plain = ORIGINAL.replace('mag_wws_policy_', hooks.V212_PREFIX)
        promoted = ('void ' + hooks.V212_PREFIX + 'spu_func_00003190(spu_context* ctx) {\n'
                    ' { ctx->host_depth++; ctx->gpr[0] = SPU_PR_U(rg0); spu_indirect_branch(ctx); '
                    'spu_drain_call(ctx, 0x3260); ctx->host_depth--; rg78 = SPU_PR_V(ctx->gpr[78]); ls = ctx->ls; }\n}\n')
        pins = {text: hashlib.sha256(text.rstrip('\n').encode()).hexdigest() for text in (plain, promoted)}
        for text, options in ((plain, None), (plain, ['inline-channels']), (promoted, ['promote-regs', 'inline-channels'])):
            with self.subTest(options=options), tempfile.TemporaryDirectory() as tmp:
                directory = Path(tmp)
                path = directory / hooks.V212_POLICY_SOURCE
                path.parent.mkdir()
                path.write_text(text)
                record = dict(status='complete', target='retail-v2.12',
                              programs=[dict(kind='known_policy', sha256=hooks.POLICY_SHA)],
                              outputs={hooks.V212_POLICY_SOURCE: hashlib.sha256(path.read_bytes()).hexdigest()})
                if options is not None:
                    record['lift_options'] = options
                (directory / 'provenance.json').write_text(json.dumps(record))
                with mock.patch.object(hooks, 'V212_FUNCTION_SHA', pins[plain]), \
                        mock.patch.object(hooks, 'V212_PROMOTED_FUNCTION_SHA', pins[promoted]):
                    result = hooks.apply_hooks(directory)
                    self.assertEqual(result['payload_override_hooks']['original_function_sha256'], pins[text])
                    new = path.read_text()
                    self.assertEqual(new.count(hooks.GUARD_OPEN + hooks.CALL + hooks.GUARD_CLOSE), 1)
                    if text is promoted:
                        # The promoted registers are stored before the guard and reloaded after it.
                        self.assertLess(new.index('ctx->gpr[0] = SPU_PR_U(rg0);'), new.index(hooks.GUARD_OPEN))
                        self.assertLess(new.index(hooks.GUARD_CLOSE + ' ctx->host_depth--'),
                                        new.index('rg78 = SPU_PR_V(ctx->gpr[78]);'))
                    # The other form's text is refused under this receipt's options.
                    other = promoted if text is plain else plain
                    path.write_text(other)
                    record['outputs'][hooks.V212_POLICY_SOURCE] = hashlib.sha256(path.read_bytes()).hexdigest()
                    record.pop('payload_override_hooks', None)
                    (directory / 'provenance.json').write_text(json.dumps(record))
                    with self.assertRaises(ValueError):
                        hooks.apply_hooks(directory)

    def test_retail_v212_policy_identity(self):
        for programs in ([], [dict(kind='known_policy', sha256='0' * 64)],
                         [dict(kind='known_policy', sha256=hooks.POLICY_SHA)] * 2):
            with self.subTest(programs=programs), self.assertRaises(ValueError):
                hooks.policy_lift(dict(status='complete', target='retail-v2.12', programs=programs))
        with self.assertRaises(ValueError):
            hooks.policy_lift(dict(status='incomplete', target='retail-v2.12',
                                   programs=[dict(kind='known_policy', sha256=hooks.POLICY_SHA)]))
        self.assertEqual(hooks.policy_lift(dict(status='complete', policy_sha256=hooks.POLICY_SHA))[0],
                         'mag_wws_policy/spu_recomp.c')

    @unittest.skipUnless(shutil.which('clang++') and shutil.which('clang'), 'clang required')
    def test_seam_runs_or_skips_the_lifted_job(self):
        stub = ('typedef struct spu_context { unsigned pc; int host_depth; } spu_context;\n'
                'extern int lifted_runs;\n'
                'static void spu_indirect_branch(spu_context* ctx) { (void)ctx; lifted_runs++; }\n'
                'static void spu_drain_call(spu_context* ctx, unsigned pc) { ctx->pc = pc; }\n')
        policy = hooks.instrument_source(ORIGINAL, PIN).replace(hooks.DECLARATION, hooks.DECLARATION + stub, 1)
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / 'policy.c').write_text(policy)
            binary = tmp / 'seam'
            subprocess.run(['clang', '-c', '-std=c11', '-Wall', '-Werror', str(tmp / 'policy.c'), '-o', str(tmp / 'policy.o')],
                           check=True, capture_output=True, text=True)
            subprocess.run(['clang++', '-std=c++20', '-Wall', '-Wextra', '-Werror', '-I' + str(ROOT / 'src'),
                            str(ROOT / 'src/mag_extension.cpp'), str(ROOT / 'tests/fixtures/payload_override_seam.cpp'),
                            str(tmp / 'policy.o'), '-o', str(binary)], check=True, capture_output=True, text=True)
            run = subprocess.run([str(binary)], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertIn('PASS payload override seam', run.stdout)


if __name__ == '__main__':
    unittest.main()
