"""The retail 2.12 Main lab capture switches keep their bounds and formats (synthetic, no game files).

`src/render_adapter/mag_render_main_capture.cpp` is compiled on its own against stand-ins for the
lifted header, the adapter's master switch, the update identity, the Main submission's counters and
the runtime's located-range accessor, over a generated guest image: a pass record whose seventeen
setup-bank references name synthetic command words of every ending the capture distinguishes, a
renderer with its selection words and lighting sources, and a TOC slot naming it. Each scenario
runs in its own process, because the switches are read once.
"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BRIDGES = ROOT / 'src/render_adapter'
SOURCE = BRIDGES / 'mag_render_main_capture.cpp'

PPU_STUB = '''#pragma once
#include <cstdint>
struct ppu_context { uint64_t gpr[32]; uint64_t lr, ctr, xer, cr; uint64_t thread_id; };
extern "C" {
extern uint8_t* vm_base;
extern uint32_t ppu_vm_size;
uint32_t vm_read32(uint64_t addr);
}
'''

HARNESS = r'''
#include "mag_render_main_capture.h"
#include "mag_render_main_submission.h"
#include "ppu_recomp.h"
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <thread>
#include <vector>

// The TOC is the engine's, so the image reaches past it.
static std::vector<uint8_t> image(0x1600000);
extern "C" { uint8_t* vm_base = image.data(); uint32_t ppu_vm_size = uint32_t(0x1600000); }
extern "C" uint32_t vm_read32(uint64_t a) {
    return uint32_t(image[a]) << 24 | uint32_t(image[a + 1]) << 16 | uint32_t(image[a + 2]) << 8 | image[a + 3];
}
static void put32(uint64_t a, uint32_t v) { for (int i = 0; i < 4; ++i) image[a + i] = uint8_t(v >> (24 - 8 * i)); }
static uint32_t enabled = 1, located_calls = 0;
static uint64_t update_id = 0, arms = 0;
extern "C" uint32_t mag_render_adapter_enabled(void) { return enabled; }
extern "C" void mag_render_adapter_enable(void) { enabled = 1; }
uint64_t mag_render_update_current(const ppu_context*) noexcept { return update_id; }
MagRenderMainSubmissionStats mag_render_main_submission_stats() noexcept {
    MagRenderMainSubmissionStats s{};
    s.arms = arms;
    return s;
}
/* The located-range stand-in: I/O offsets 0x100000..0x10FFFF at guest 0x60000 in 16 KiB pages (a
 * request is served to its page's end); local memory at guest 0x70000. */
extern "C" int32_t cellGcmNativeReadLocatedRange(uint32_t location, uint32_t offset, uint32_t requested,
                                                 uint32_t* ea, uint32_t* bytes) {
    ++located_calls;
    if (location == 0 && offset < 0x10000 && requested <= 0x10000 - offset) {
        *ea = 0x70000 + offset;
        *bytes = requested;
        return 0;
    }
    if (location != 1 || offset < 0x100000 || offset >= 0x110000) return -1;
    const uint32_t left = 0x4000 - (offset & 0x3fff);
    *ea = 0x60000 + (offset - 0x100000);
    *bytes = requested < left ? requested : left;
    return 0;
}

constexpr uint32_t JOB = 0x20000, MAIN = 0x1769730, PASS = 0x2f0b0, RENDERER = 0x40000, PARAMS = 0x50000, TOC = 0x15eca10;
static uint32_t io(uint32_t offset) { return 0x60000 + (offset - 0x100000); }
static ppu_context ctx{};
static void build() {
    std::fill(image.begin(), image.end(), 0);
    put32(JOB + 0x288, MAIN);
    put32(PASS + 0x1fc, PASS);
    put32(TOC + 0x233c, RENDERER);
    put32(TOC + 0x235c, PARAMS);
    for (uint32_t i = 0; i < 48; i += 4) put32(PARAMS + 0x1530 + i, 0xa0000000 + i);
    // Banks by slot: 0 a packet and a return; 1 unresolved; 2 a call, a packet and a return; 3 an
    // empty packet and a jump; 4 an invalid header; 5 empty packets to its page's end; 6 unmapped;
    // 8 empty packets past the cap; the others a lone return.
    const uint32_t offsets[17] = {0x100000, 0xffffffff, 0x100100, 0x100200, 0x100300, 0x103f00, 0x200000, 0,
                                  0x101000, 0, 0, 0, 0, 0, 0, 0, 0};
    for (uint32_t slot = 0; slot < 17; ++slot) {
        const uint32_t offset = offsets[slot] ? offsets[slot] : 0x100400 + 0x40 * slot;
        put32(PASS + 0x208 + 4 * slot, offset);
        if (!offsets[slot]) put32(io(offset), 0x00020000);
    }
    put32(io(0x100000), 0x00080300); put32(io(0x100004), 1); put32(io(0x100008), 2); put32(io(0x10000c), 0x00020000);
    put32(io(0x100100), 0x00100802); put32(io(0x100104), 0x00040304); put32(io(0x100108), 3);
    put32(io(0x10010c), 0x00020000);
    put32(io(0x100204), 0x20100400);
    put32(io(0x100300), 0x60000000);
    // Lighting: the two compact descriptors and their owning records, whose depth planes are in
    // local memory and in I/O memory.
    for (uint32_t i = 0; i < 32; i += 4) { put32(RENDERER + 0x3120 + i, 0x85000000 + i); put32(RENDERER + 0x3140 + i, 0x90000000 + i); }
    put32(RENDERER + 0x2cb8 + 0x40, 0x1000); put32(RENDERER + 0x2cb8 + 0x44, 5120); put32(RENDERER + 0x2cb8 + 0x48, 0xfeed0000);
    put32(RENDERER + 0x2bac + 0x40, 0x100000); put32(RENDERER + 0x2bac + 0x44, 2560); put32(RENDERER + 0x2bac + 0x48, 0xfeed0001);
    ctx = ppu_context{};
    ctx.gpr[2] = TOC; ctx.gpr[3] = MAIN; ctx.gpr[4] = JOB; ctx.gpr[19] = PASS; ctx.thread_id = 41;
}
static void submit(uint64_t occurrence) { mag_render_main_capture_submission(&ctx, occurrence); }
static void generator(uint64_t r6, uint64_t lr = 0x1b3998) {
    ppu_context g = ctx;
    g.lr = lr;
    g.gpr[3] = RENDERER + 0x31d0;
    g.gpr[6] = r6;
    mag_render_main_capture_generator(&g);
}
static void selection(uint32_t forcing, uint32_t chosen) {
    put32(RENDERER + 0x3174, forcing);
    put32(RENDERER + 0x317c, chosen);
}
static void touch(const std::string& path) {
    if (std::FILE* f = std::fopen(path.c_str(), "wb")) std::fclose(f);
}
static void settle() { std::this_thread::sleep_for(std::chrono::milliseconds(300)); }

int main(int argc, char** argv) {
    const std::string scenario = argc > 1 ? argv[1] : "";
    build();
    if (scenario == "updates") {
        // Ten armed updates; also a repeated occurrence, an unarmed submission, another job type
        // and the master switch off, none of which captures.
        for (uint64_t n = 1; n <= 10; ++n) {
            update_id = 100 + n;
            arms = n - 1;
            generator(0x100000001ull);
            generator(0, 0x1b3000);
            submit(n);
            submit(n);
        }
        submit(0);
        ctx.gpr[3] = 0x1769800; submit(11); ctx.gpr[3] = MAIN;
        put32(JOB + 0x288, 0x1769800); submit(12); put32(JOB + 0x288, MAIN);
        ctx.gpr[2] = TOC + 4; submit(13); ctx.gpr[2] = TOC;
        enabled = 0; submit(14); generator(1); enabled = 1;
    } else if (scenario == "unnamed-pass") {
        put32(PASS + 0x1fc, 0);
        submit(1);
    } else if (scenario == "genflag") {
        // After one submission alone, forty updates with role forcing off, except update 25: the generator was called with
        // the flag enabled, then the words changed before the submission.
        selection(0, 0);
        submit(100);  // no generator call before it: nothing to compare
        for (uint64_t n = 1; n <= 40; ++n) {
            update_id = 200 + n;
            arms = n - 1;
            generator(0xabcdef01ull);
            if (n == 25) selection(2, 0);
            submit(n);
            if (n == 25) selection(0, 0);
        }
    } else if (scenario == "lighting") {
        const char* dir = std::getenv("MAG_RENDER_ADAPTER_TRACE_DIR");
        const std::string arm = std::string(dir ? dir : ".") + "/arm-lighting-capture";
        selection(2, 7);
        submit(1);
        touch(arm);
        settle();
        submit(2);
        submit(3);  // taken: nothing until the file is back
        settle();
        touch(arm);
        settle();
        submit(4);
    } else if (scenario == "arm") {
        const char* path = std::getenv("MAG_RENDER_ADAPTER_TRACE_ARM");
        submit(1);
        generator(1);
        touch(path);
        settle();
        generator(1);
        submit(2);
    } else {
        std::printf("unknown scenario %s\n", scenario.c_str());
        return 2;
    }
    std::printf("ok located=%u\n", located_calls);
    return 0;
}
'''

SWITCHES = ('MAG_RENDER_ADAPTER_TRACE_SETUP_BANKS', 'MAG_RENDER_ADAPTER_TRACE_SETUP_BANKS_MAX',
            'MAG_RENDER_ADAPTER_TRACE_SETUP_BANKS_BYTES', 'MAG_RENDER_ADAPTER_TRACE_GENFLAG',
            'MAG_RENDER_ADAPTER_TRACE_GENFLAG_MAX', 'MAG_RENDER_ADAPTER_TRACE_LIGHTING',
            'MAG_RENDER_ADAPTER_TRACE_DIR', 'MAG_RENDER_ADAPTER_TRACE_ARM')


def compiler():
    return shutil.which('c++')


def fields(line):
    return dict(re.findall(r'(\w+)=(\S+)', line))


@unittest.skipUnless(compiler(), 'needs a C++ compiler')
class MainCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix='mag-main-capture-'))
        (cls.tmp / 'ppu_recomp.h').write_text(PPU_STUB)
        harness = cls.tmp / 'harness.cpp'
        harness.write_text(HARNESS)
        cls.binary = cls.tmp / 'capture'
        subprocess.run(['c++', '-std=c++20', '-Wall', '-Wextra', '-Werror', '-pthread', f'-I{cls.tmp}',
                        f'-I{BRIDGES}', f'-I{ROOT / "src"}', str(harness), str(SOURCE), '-o', str(cls.binary)],
                       check=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix='run-', dir=self.tmp))

    def run_scenario(self, name, **switches):
        env = {key: value for key, value in os.environ.items() if key not in SWITCHES}
        env.update(switches)
        # In the run's own directory: without a trace directory the lighting scenario touches its arm
        # file in the working directory.
        result = subprocess.run([str(self.binary), name], capture_output=True, text=True, timeout=60, env=env,
                                cwd=self.dir)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(result.stdout.startswith('ok '), result.stdout)
        return result.stderr, int(result.stdout.split('located=')[1])

    def files(self, pattern):
        return sorted(self.dir.glob(pattern))

    def test_every_switch_is_off_by_default(self):
        for scenario in ('updates', 'genflag', 'lighting'):
            stderr, located = self.run_scenario(scenario, MAG_RENDER_ADAPTER_TRACE_DIR=str(self.dir))
            self.assertEqual((stderr, located), ('', 0))
        # A switch set to anything but 1 is off.
        stderr, located = self.run_scenario('updates', MAG_RENDER_ADAPTER_TRACE_SETUP_BANKS='true',
                                            MAG_RENDER_ADAPTER_TRACE_GENFLAG='01')
        self.assertEqual((stderr, located), ('', 0))
        self.assertEqual(self.files('mag-*'), [])

    def test_setup_banks_go_to_a_private_file_for_the_first_updates(self):
        stderr, _ = self.run_scenario('updates', MAG_RENDER_ADAPTER_TRACE_SETUP_BANKS='1',
                                      MAG_RENDER_ADAPTER_TRACE_DIR=str(self.dir))
        summaries = [fields(line) for line in stderr.splitlines()]
        self.assertEqual([s['capture'] for s in summaries], [f'{n}/8' for n in range(1, 9)])
        self.assertEqual([s['arm'] for s in summaries], [str(n) for n in range(1, 9)])
        self.assertEqual(summaries[0]['update'], '101')
        self.assertEqual(summaries[0]['out'], 'file')
        self.assertEqual(summaries[0]['pass_valid'], '1')
        offsets = summaries[0]['offsets'].split(',')
        self.assertEqual(len(offsets), 17)
        self.assertEqual(offsets[:3], ['0x100000', '0xffffffff', '0x100100'])
        addresses = summaries[0]['addresses'].split(',')
        self.assertEqual(addresses[:3], ['0x60000', '0x0', '0x60100'])
        self.assertEqual(addresses[6], '0x0')
        self.assertEqual(summaries[0]['bytes'].split(',')[:9], ['16', '0', '16', '8', '4', '256', '0', '4', '4096'])
        [dump] = self.files('mag-setup-banks-*.txt')
        text = dump.read_text()
        self.assertTrue(text.startswith('# PRIVATE: retail 2.12 game data'))
        banks = [fields(line) for line in text.splitlines() if line.startswith('[mag-render-setup-bank] ')]
        self.assertEqual(len(banks), 8 * 17)
        first = {int(b['slot']): b for b in banks if b['capture'] == '1'}
        self.assertEqual(first[0]['end'], 'return')
        self.assertEqual(first[0]['at'], '0x10000c')
        self.assertEqual(first[1]['end'], 'unresolved')
        self.assertEqual((first[2]['end'], first[2]['calls']), ('return', '1:0x100800,0x0,0x0,0x0'))
        self.assertEqual((first[3]['end'], first[3]['target']), ('jump', '0x100400'))
        self.assertEqual(first[4]['end'], 'header')
        self.assertEqual((first[5]['end'], first[5]['mapped']), ('cap', '256'))
        self.assertEqual(first[6]['end'], 'unmapped')
        self.assertEqual((first[8]['end'], first[8]['bytes']), ('cap', '4096'))
        data = [line for line in text.splitlines() if line.startswith('[mag-render-setup-bank-data] capture=1 slot=0 ')]
        self.assertEqual(data, ['[mag-render-setup-bank-data] capture=1 slot=0 +0x0000 '
                                '00080300000000010000000200020000'])
        # 32 bytes per line: slot 8's 4096 bytes are 128 lines.
        self.assertEqual(sum(line.startswith('[mag-render-setup-bank-data] capture=1 slot=8 ')
                             for line in text.splitlines()), 128)

    def test_setup_bank_bounds_and_overrides(self):
        stderr, _ = self.run_scenario('updates', MAG_RENDER_ADAPTER_TRACE_SETUP_BANKS='1',
                                      MAG_RENDER_ADAPTER_TRACE_SETUP_BANKS_MAX='3',
                                      MAG_RENDER_ADAPTER_TRACE_SETUP_BANKS_BYTES='64',
                                      MAG_RENDER_ADAPTER_TRACE_DIR=str(self.dir))
        summaries = [fields(line) for line in stderr.splitlines()]
        self.assertEqual([s['capture'] for s in summaries], ['1/3', '2/3', '3/3'])
        self.assertEqual(summaries[0]['bytes'].split(',')[8], '64')
        # Out-of-range overrides keep the defaults.
        for updates, size in (('0', '64'), ('257', '32772'), ('x', '63')):
            stderr, _ = self.run_scenario('updates', MAG_RENDER_ADAPTER_TRACE_SETUP_BANKS='1',
                                          MAG_RENDER_ADAPTER_TRACE_SETUP_BANKS_MAX=updates,
                                          MAG_RENDER_ADAPTER_TRACE_SETUP_BANKS_BYTES=size)
            summaries = [fields(line) for line in stderr.splitlines() if line.startswith('[mag-render-setup-banks] capture=')]
            self.assertEqual(summaries[-1]['capture'], '8/8')
            self.assertEqual(summaries[0]['bytes'].split(',')[8], '64' if size == '64' else '4096')

    def test_without_a_directory_bank_bytes_go_to_stderr_marked_private(self):
        stderr, _ = self.run_scenario('updates', MAG_RENDER_ADAPTER_TRACE_SETUP_BANKS='1',
                                      MAG_RENDER_ADAPTER_TRACE_SETUP_BANKS_MAX='1')
        lines = stderr.splitlines()
        self.assertTrue(lines[0].startswith('[mag-render-setup-banks] PRIVATE: '))
        self.assertEqual(sum(line.startswith('[mag-render-setup-bank] ') for line in lines), 17)
        self.assertIn('[mag-render-setup-bank-data] capture=1 slot=0 +0x0000 00080300000000010000000200020000', lines)
        self.assertEqual(fields(lines[-1])['out'], 'stderr')
        # An unwritable directory falls back the same way and says so.
        stderr, _ = self.run_scenario('updates', MAG_RENDER_ADAPTER_TRACE_SETUP_BANKS='1',
                                      MAG_RENDER_ADAPTER_TRACE_SETUP_BANKS_MAX='1',
                                      MAG_RENDER_ADAPTER_TRACE_DIR=str(self.dir / 'missing'))
        self.assertIn('cannot write in MAG_RENDER_ADAPTER_TRACE_DIR', stderr)
        self.assertEqual(fields(stderr.splitlines()[-1])['out'], 'stderr')

    def test_a_pass_record_that_does_not_name_itself_resolves_nothing(self):
        stderr, located = self.run_scenario('unnamed-pass', MAG_RENDER_ADAPTER_TRACE_SETUP_BANKS='1',
                                            MAG_RENDER_ADAPTER_TRACE_DIR=str(self.dir))
        summary = fields(stderr.splitlines()[-1])
        self.assertEqual((summary['pass_valid'], located), ('0', 0))
        self.assertEqual(set(summary['offsets'].split(',')), {'0xffffffff'})
        [dump] = self.files('mag-setup-banks-*.txt')
        self.assertNotIn('-data]', dump.read_text())

    def test_generation_flag_lines_are_bounded_and_pair_each_update(self):
        stderr, _ = self.run_scenario('genflag', MAG_RENDER_ADAPTER_TRACE_GENFLAG='1')
        generators = [fields(line) for line in stderr.splitlines() if line.startswith('[mag-render-genflag] generator ')]
        submissions = [fields(line) for line in stderr.splitlines() if line.startswith('[mag-render-genflag] submission ')]
        self.assertEqual([g['n'] for g in generators], [str(n) for n in [*range(1, 17), 32]])
        self.assertEqual(generators[0], {'n': '1', 'arms': '0', 'update': '201', 'flag': '1', 'r6': '0xabcdef01',
                                         'renderer': '0x40000', 'read': '1', 'w3174': '0x0', 'w317c': '0x0',
                                         'words_flag': '1'})
        # The first sixteen, every disagreement, then powers of two.
        self.assertEqual([s['n'] for s in submissions], [str(n) for n in [*range(1, 17), 26, 32]])
        self.assertEqual((submissions[0]['generator'], submissions[0]['match']), ('-', '-'))
        self.assertEqual(submissions[1]['match'], '1')
        self.assertEqual((submissions[1]['arm'], submissions[1]['update'], submissions[1]['generator_update'],
                          submissions[1]['same_thread']), ('1', '201', '201', '1'))
        mismatch = submissions[16]
        self.assertEqual((mismatch['arm'], mismatch['flag'], mismatch['generator'], mismatch['match'],
                          mismatch['mismatches'], mismatch['w3174']), ('25', '0', '1', '0', '1', '0x2'))
        stderr, _ = self.run_scenario('genflag', MAG_RENDER_ADAPTER_TRACE_GENFLAG='1',
                                      MAG_RENDER_ADAPTER_TRACE_GENFLAG_MAX='4')
        generators = [fields(line)['n'] for line in stderr.splitlines() if ' generator ' in line]
        self.assertEqual(generators, ['1', '2', '3', '4', '8', '16', '32'])

    def test_only_the_preparations_generator_call_is_recorded(self):
        stderr, _ = self.run_scenario('updates', MAG_RENDER_ADAPTER_TRACE_GENFLAG='1')
        generators = [fields(line) for line in stderr.splitlines() if ' generator ' in line]
        self.assertEqual(len(generators), 10)
        self.assertTrue(all(g['flag'] == '1' and g['r6'] == '0x100000001' for g in generators))
        submissions = [fields(line) for line in stderr.splitlines() if ' submission ' in line]
        self.assertEqual([s['arm'] for s in submissions], [str(n) for n in range(1, 11)])

    def test_the_arm_file_gates_banks_and_flags(self):
        arm = self.dir / 'arm'
        stderr, _ = self.run_scenario('arm', MAG_RENDER_ADAPTER_TRACE_SETUP_BANKS='1', MAG_RENDER_ADAPTER_TRACE_GENFLAG='1',
                                      MAG_RENDER_ADAPTER_TRACE_ARM=str(arm))
        lines = stderr.splitlines()
        self.assertEqual([fields(line)['n'] for line in lines if ' generator ' in line], ['1'])
        self.assertEqual([fields(line)['arm'] for line in lines if line.startswith('[mag-render-setup-banks] capture=')],
                         ['2'])
        self.assertEqual([fields(line)['arm'] for line in lines if ' submission ' in line], ['2'])

    def test_the_lighting_capture_is_one_shot_per_arm_file(self):
        stderr, _ = self.run_scenario('lighting', MAG_RENDER_ADAPTER_TRACE_LIGHTING='1',
                                      MAG_RENDER_ADAPTER_TRACE_DIR=str(self.dir))
        summaries = [fields(line) for line in stderr.splitlines()]
        self.assertEqual([s['arm'] for s in summaries], ['2', '4'])
        self.assertEqual((summaries[0]['renderer'], summaries[0]['params'], summaries[0]['sources'], summaries[0]['unit1']),
                         ('0x40000', '0x50000', '2/2', '1'))
        captures = self.files('mag-lighting-*-*.txt')
        self.assertEqual(len(captures), 2)
        self.assertFalse((self.dir / 'arm-lighting-capture').exists())
        text = captures[0].read_text()
        self.assertTrue(text.startswith('# PRIVATE: retail 2.12 game data'))
        lines = text.splitlines()
        self.assertEqual(fields(lines[1])['flag'], '1')
        sources = [fields(line) for line in lines if line.startswith('[mag-render-lighting] source=')]
        self.assertEqual([(s['source'], s['record'], s['depth_location'], s['depth_guest_address']) for s in sources],
                         [('+0x3120', '+0x2cb8', '0', '0x71000'), ('+0x3140', '+0x2bac', '1', '0x60000')])
        self.assertIn('[mag-render-lighting-data] descriptor=+0x3120 +0x0000 '
                      '8500000085000004850000088500000c85000010850000148500001885' '00001c', text)
        self.assertIn('[mag-render-lighting] params=0x50000 unit1=+0x1530 address=0x51530 read=1', lines)
        self.assertEqual([line for line in lines if line.startswith('[mag-render-lighting-data] params=+0x1530 ')], [
            '[mag-render-lighting-data] params=+0x1530 +0x0000 '
            'a0000000a0000004a0000008a000000ca0000010a0000014a0000018a000001c',
            '[mag-render-lighting-data] params=+0x1530 +0x0020 a0000020a0000024a0000028a000002c'])
        # 32 descriptor bytes are one line; 84 record bytes are three.
        self.assertEqual(sum(line.startswith('[mag-render-lighting-data] record=+0x2cb8 ') for line in lines), 3)

    def test_the_lighting_capture_needs_a_directory(self):
        stderr, _ = self.run_scenario('lighting', MAG_RENDER_ADAPTER_TRACE_LIGHTING='1')
        self.assertEqual(stderr, '[mag-render-lighting] refused: MAG_RENDER_ADAPTER_TRACE_LIGHTING needs '
                                 'MAG_RENDER_ADAPTER_TRACE_DIR\n')

    def test_the_generator_seam_is_the_cohort_stages_producer_entry(self):
        cohort = (BRIDGES / 'mag_render_cohort_bridge.cpp').read_text()
        self.assertIn('if(role==MagRenderCohortRole::Producer)mag_render_main_capture_generator(c);', cohort)
        hooks = (ROOT / 'tools/v212_render_hooks.py').read_text()
        self.assertIn("'001BD278': 'Producer'", hooks)


if __name__ == '__main__':
    unittest.main()
