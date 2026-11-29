"""Synthetic guest memory only; never loads or launches original code."""
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# The screen/event parser the game-driving harnesses use on v1 output.
HARNESS = re.compile(rb'\[mag-frontend\] (start|stop|unload|event)\b.*?\barg0\.type=4 value=(\S+)')


class FrontendTraceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        out = Path(cls.tmp.name)
        (out/'ppu_recomp.h').write_text('''#pragma once
#include <cstdint>
struct ppu_context { uint64_t gpr[32]{}; uint64_t lr{}; };
extern "C" {
extern uint8_t* vm_base;
extern uint32_t ppu_vm_size;
uint8_t vm_read8(uint64_t);
uint32_t vm_read32(uint64_t);
void vm_write8(uint64_t,uint8_t);
void vm_write32(uint64_t,uint32_t);
void ppu_register_function(uint64_t,void(*)(ppu_context*));
}
''')
        cls.binary = out/'fixture'
        subprocess.run(['c++', '-std=c++17', '-I'+str(out), '-I'+str(ROOT/'src'),
                        str(ROOT/'src/v212_frontend_trace.cpp'),
                        str(ROOT/'tests/v212_frontend_trace_fixture.cpp'), '-o', str(cls.binary)],
                       check=True, timeout=60)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_mode(self, mode):
        return subprocess.run([str(self.binary), mode], capture_output=True, timeout=30)

    def test_disabled_installs_nothing(self):
        result = self.run_mode('disabled')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, b'')

    def test_trace_keeps_v1_format_for_the_2_12_value_layout(self):
        result = self.run_mode('trace')
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stderr.decode().splitlines()
        self.assertEqual(lines, [
            '[mag-frontend] start count=1 lr=00ABCDEF arg0.type=4 value=UI_MainMenu',
            '[mag-frontend] event count=2 lr=00ABCDEF arg0.type=4 value=FEvent_Create_New_Character arg1.type=3',
            '[mag-frontend] load count=0 lr=00ABCDEF',
            '[mag-frontend] stop count=1 lr=00ABCDEF arg0.type=132',
            '[mag-frontend] unload count=1 lr=00ABCDEF arg0.type=4 value=UI_?Bad',
            '[mag-frontend] stop count=3 lr=00ABCDEF arg0.type=4 value=UI_MainMenu'])
        self.assertEqual([m.groups() for m in map(HARNESS.search, result.stderr.splitlines()) if m], [
            (b'start', b'UI_MainMenu'), (b'event', b'FEvent_Create_New_Character'),
            (b'unload', b'UI_?Bad'), (b'stop', b'UI_MainMenu')])

    def test_trace_is_bounded_and_originals_always_run(self):
        result = self.run_mode('bound')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr.count(b'[mag-frontend] start '), 512)

    def test_identity_mismatch_rejects_before_installing(self):
        for mode, reason in (('word-guard', b'start instruction identity mismatch'),
                             ('layout-guard', b'event instruction identity mismatch'),
                             ('opd-guard', b'start descriptor identity mismatch'),
                             ('toc-guard', b'event descriptor identity mismatch'),
                             ('table-guard', b'stop command table identity mismatch'),
                             ('name-guard', b'load command name identity mismatch'),
                             ('range-guard', b'event command table identity mismatch')):
            with self.subTest(mode=mode):
                result = self.run_mode(mode)
                self.assertEqual(result.returncode, 89, result.stderr)
                self.assertIn(b'[mag-frontend] 2.12 frontend trace rejected: '+reason, result.stderr)
                self.assertNotIn(b'count=', result.stderr)


if __name__ == '__main__':
    unittest.main()
