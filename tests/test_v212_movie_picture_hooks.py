import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


class V212MoviePictureTests(unittest.TestCase):
    def module(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.v212_movie_picture_hooks'),
                             'exact 2.12 movie helper is missing')
        from tools import v212_movie_picture_hooks
        return v212_movie_picture_hooks

    def test_preserves_guest_instructions_and_captures_before_pointer_exposure(self):
        m = self.module()
        binder = ('void func_00B459A8(ppu_context* ctx) {\n'
                  '        if(ctx->gpr[4]) return;\n'
                  '        ctx->lr = 0x00B459EC; func_00B8B944(ctx); DRAIN_TRAMPOLINE(ctx);\n'
                  '        return;\n}\n')
        copier = ('void func_0077E6B4(ppu_context* ctx) {\n'
                  '        vm_write32(ctx->gpr[11] + 0x4, ctx->gpr[10]);\n'
                  '        vm_write32(ctx->gpr[30] + 0x8, ctx->gpr[6]);\n'
                  '        return;\n}\n')
        source = binder + copier
        reviews = {n: hashlib.sha256(b.rstrip('\n').encode()).hexdigest()
                   for n, b in [('00B459A8', binder), ('0077E6B4', copier)]}
        changed = m._instrument_source(source, reviews)
        self.assertEqual(m._instrument_source(changed, reviews), changed)
        self.assertEqual(m.strip_instrumentation(changed), source)
        self.assertEqual(changed.count('return;'), source.count('return;'))
        self.assertEqual(changed.count('V212MoviePictureScope mag_v212_picture_scope'), 1)
        self.assertLess(changed.index('mag_v212_movie_picture_command('),
                        changed.index('vm_write32(ctx->gpr[30]'))
        self.assertIn('func_00B8B944(ctx); DRAIN_TRAMPOLINE(ctx);', changed)
        with self.assertRaises(ValueError):
            m._instrument_source(source.replace('if(ctx->gpr[4])', 'if(ctx->gpr[5])'), reviews)

    def test_exact_record_and_image_guard_rejects_forgery(self):
        m = self.module()
        record = m.review_record()
        m.validate_record(record, m.ELF_SHA256)
        for key, value in [('target', 'retail-v1.0'), ('tool_sha256', '0'*64),
                           ('profile_sha256', '0'*64), ('unknown', True)]:
            bad = dict(record, **{key: value})
            with self.assertRaises(ValueError):
                m.validate_record(bad, m.ELF_SHA256)
        with self.assertRaises(ValueError):
            m.verify_source(b'not the reviewed image')
        with self.assertRaises(ValueError):
            m.instrument_source('void func_00B459A8(ppu_context* ctx) { return; }\n')
        other = 'void func_00E14D48(ppu_context* ctx) { return; }\n'
        self.assertEqual(m.instrument_source(other), other)

    def test_native_token_ownership_and_unwind(self):
        self.assertTrue((ROOT/'src/v212_movie_picture_hooks.cpp').is_file(),
                        '2.12 movie native adapter is missing')
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp/'ppu_recomp.h').write_text('#pragma once\n#include <stdint.h>\n'
                'extern "C" uint32_t vm_read32(uint64_t);\n')
            binary = tmp/'fixture'
            subprocess.run(['c++', '-std=c++17', '-I'+str(tmp), '-I'+str(ROOT/'src'),
                            str(ROOT/'src/v212_movie_picture_hooks.cpp'),
                            str(ROOT/'tests/v212_movie_picture_fixture.cpp'),
                            '-o', str(binary)], check=True)
            for mode in ('disabled', 'selected', 'fallback', 'unwind', 'command',
                         'mismatch', 'bad-object', 'bind-error', 'bad-command', 'command-error'):
                result = subprocess.run([str(binary), mode], capture_output=True, text=True)
                self.assertEqual(result.returncode, 89 if mode in
                    ('mismatch', 'bad-object', 'bind-error', 'bad-command', 'command-error')
                    else 0, mode+': '+result.stderr)

    def test_missing_second_body_does_not_partially_modify_first_file(self):
        m = self.module()
        binder = 'void func_00B459A8(ppu_context* ctx) {\n        return;\n}\n'
        copier = ('void func_0077E6B4(ppu_context* ctx) {\n'
                  '        vm_write32(ctx->gpr[11] + 0x4, ctx->gpr[10]);\n'
                  '        return;\n}\n')
        review = m.review_record()
        review['generated_body_sha256'] = {n:hashlib.sha256(b.rstrip('\n').encode()).hexdigest()
            for n,b in [('00B459A8',binder),('0077E6B4',copier)]}
        with tempfile.TemporaryDirectory() as tmp:
            tmp=Path(tmp); elf=tmp/'mage_g.elf';elf.write_bytes(b'synthetic fixture')
            first=tmp/'ppu_recomp_003.cpp';first.write_text(copier)
            second=tmp/'ppu_recomp_004.cpp';second.write_text('void unrelated() {}\n')
            record=dict(target='retail-v2.12',lifter_role='lifter-ppu-v212',
                elf_sha256=m.ELF_SHA256,status='complete',sdk_revision=review['lifter_revision'],
                nonlocal_control_flow={'fixture':'preserve verbatim'},
                outputs={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in [first,second]})
            provenance=tmp/'provenance.json';provenance.write_text(json.dumps(record))
            before={p:p.read_bytes() for p in [first,second,provenance]}
            # Synthetic source identities replace only the original-image read
            # seam; filesystem validation/planning/instrumentation remain real.
            with patch.object(m,'verify_source',return_value=review), \
                 patch.object(m,'review_record',return_value=review):
                with self.assertRaisesRegex(ValueError,'both exact original bodies'):
                    m.apply_hooks(tmp,elf)
                self.assertEqual({p:p.read_bytes() for p in before},before)
                second.write_text(binder)
                record['outputs'][second.name]=hashlib.sha256(second.read_bytes()).hexdigest()
                provenance.write_text(json.dumps(record))
                result=m.apply_hooks(tmp,elf)
                self.assertEqual(result['nonlocal_control_flow'],record['nonlocal_control_flow'])
                self.assertEqual(m.apply_hooks(tmp,elf),result)
                first.write_text(first.read_text()+'// tampered\n')
                with self.assertRaisesRegex(ValueError,'output identity'):
                    m.apply_hooks(tmp,elf)


if __name__ == '__main__':
    unittest.main()
