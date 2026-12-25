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
                        '-DMAG_V212_FRONTEND_TEST_CLOCK', str(ROOT/'src/v212_frontend_trace.cpp'),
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
        self.assertEqual(result.stderr.count(b'[mag-frontend] '), 512)
        self.assertEqual(result.stderr.count(b'[mag-frontend] start '), 256)
        self.assertNotIn(b' repeated ', result.stderr)

    def test_repeated_records_do_not_use_the_budget(self):
        result = self.run_mode('repeat')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr.decode().splitlines(), [
            '[mag-frontend] event count=1 lr=00ABCDEF arg0.type=4 value=FEvent_KickedFromClan',
            '[mag-frontend] event repeated 5000 times value=FEvent_KickedFromClan',
            '[mag-frontend] start count=1 lr=00ABCDEF arg0.type=4 value=UI_MainMenu',
            '[mag-frontend] start repeated 1 times value=UI_MainMenu',
            '[mag-frontend] start count=1 lr=00ABCDEF arg0.type=4 value=UI_MainMenu',
            '[mag-frontend] event count=1 lr=00ABCDEF arg0.type=4 value=FEvent_KickedFromClan',
            '[mag-frontend] event count=2 lr=00ABCDEF arg0.type=4 value=FEvent_KickedFromClan arg1.type=3',
            '[mag-frontend] load count=0 lr=00ABCDEF',
            '[mag-frontend] load repeated 1 times',
            '[mag-frontend] stop count=1 lr=00ABCDEF arg0.type=4 value=UI_MainMenu'])
        # Summaries never look like a screen or event record to the harness parser.
        self.assertEqual([m.groups() for m in map(HARNESS.search, result.stderr.splitlines()) if m], [
            (b'event', b'FEvent_KickedFromClan'), (b'start', b'UI_MainMenu'), (b'start', b'UI_MainMenu'),
            (b'event', b'FEvent_KickedFromClan'), (b'event', b'FEvent_KickedFromClan'), (b'stop', b'UI_MainMenu')])

    def watch(self, mode):
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run([str(self.binary), mode], capture_output=True, timeout=30,
                                    env={'WATCH_DIR': tmp, 'PATH': '/usr/bin:/bin'})
            marker = Path(tmp)/'sign-in-refused'
            return result, marker.read_text() if marker.exists() else None

    def test_sign_in_watch_marks_a_refused_ticket_sign_in(self):
        result, marker = self.watch('watch-refused')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(marker, 'UI_Error\n\n0')
        self.assertIn(b'[mag-net] error screen before the ticket sign-in completed', result.stderr)
        self.assertNotIn(b'[mag-frontend]', result.stderr)

    def test_sign_in_watch_tells_a_silent_server_from_a_refusal(self):
        result, marker = self.watch('watch-unanswered')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(marker, 'UI_Error\nMAG couldn\'t reach the game server. Check your internet connection, or the '
                                 'server may be down. Then start MAG again.\n1')
        self.assertIn(b'the game server never answered', result.stderr)

    def test_sign_in_watch_tells_a_lost_connection_apart(self):
        result, marker = self.watch('watch-lost')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIsNone(marker)
        self.assertIn(b'[mag-net] game server connection lost after sign-in', result.stderr)

    def test_sign_in_watch_ignores_other_values_and_needs_the_refill_profile(self):
        for mode in ('watch-other', 'watch-off'):
            with self.subTest(mode=mode):
                result, marker = self.watch(mode)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIsNone(marker)
                self.assertEqual(result.stderr, b'')

    def test_sign_in_watch_checks_the_start_identity(self):
        result, marker = self.watch('watch-guard')
        self.assertEqual(result.returncode, 89, result.stderr)
        self.assertIn(b'2.12 frontend trace rejected: start instruction identity mismatch', result.stderr)
        self.assertIsNone(marker)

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
