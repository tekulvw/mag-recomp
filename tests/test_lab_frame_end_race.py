"""LAB ONLY: src/lab_frame_end_race.cpp against a manufactured job manager, list and record."""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CONTEXT = '''#pragma once
#include <stdint.h>
struct spu_channel { uint32_t head; };
struct u128 { uint32_t _u32[4]; };
struct spu_context { uint8_t* ls; u128 gpr[8]; uint32_t pc; spu_channel ch_in_mbox; int rcv_evt_i; };
'''
MANAGER = '''#pragma once
#include <stdint.h>
struct spu_context;
struct spurs_native_pm_run { uint32_t wid; uint64_t wkl_data; };
struct spurs_native_pm { const char* name; uint8_t sha256[32]; int (*run)(spu_context*, const spurs_native_pm_run*); };
#define SPURS_NATIVE_PM_JOB_HALTED 1
enum { SPURS_NATIVE_PM_OFF, SPURS_NATIVE_PM_ON };
extern "C" {
typedef int (*spurs_native_pm_payload_fn)(spu_context*, uint32_t);
void spurs_native_pm_set_payload_hook(spurs_native_pm_payload_fn);
spurs_native_pm_payload_fn spurs_native_pm_payload_hook(void);
int spurs_native_pm_enter_job(spu_context*, uint32_t, uint32_t, uint32_t, uint32_t, uint32_t);
int spurs_native_pm_register(const spurs_native_pm*);
int spurs_native_pm_mode(void);
const spurs_native_pm* spurs_wwsjm_native(void);
}
'''
FIXTURE = r'''
#include "mag_extension.h"
#include "spu_context.h"
#include "spurs_native_pm.h"
#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <thread>
extern "C" {
uint8_t* vm_base = static_cast<uint8_t*>(std::calloc(0x20000000, 1));
void (*mag_lab_frame_end_before)(uint32_t, uint32_t);
void (*mag_lab_frame_end_after)(void);
void spu_halt(spu_context*) { std::abort(); }
}
static void put32(uint32_t a, uint32_t v) { __atomic_store_n(reinterpret_cast<uint32_t*>(vm_base + a), __builtin_bswap32(v), __ATOMIC_RELEASE); }
static void put16(uint32_t a, uint32_t v) { __atomic_store_n(reinterpret_cast<uint16_t*>(vm_base + a), __builtin_bswap16(uint16_t(v)), __ATOMIC_RELEASE); }
#if defined(MAG_RETAIL_V212)
constexpr uint32_t list = 0x01768C00, wrong = 0x01768CF0, first_job = 0x0176A430, last_job = 0x01769730, depth_job = 0x01769800;
constexpr uint32_t slot0 = 0x01687E80, flush_module = 0x01362900;
#else
constexpr uint32_t list = 0x01E82E00, wrong = 0x01E82EF0, first_job = 0x01F6C560, last_job = 0x01F6B930, depth_job = 0x01F6BA00;
constexpr uint32_t slot0 = 0x01F92700, flush_module = 0x01904800;
#endif
constexpr uint32_t line = 0x155EBE00, record = 0x020CE900, depth = 0x020CF000;
constexpr uint32_t words[][2] = {MAG_TEST_WORDS};
static double ms() { using namespace std::chrono; return duration<double, std::milli>(steady_clock::now().time_since_epoch()).count(); }
static void sleep_ms(int n) { std::this_thread::sleep_for(std::chrono::milliseconds(n)); }

static std::atomic<bool> taken;
static int original(spu_context*, const spurs_native_pm_run*) {
    put16(line + 0x72, 3);
    taken = true;
    return 7;
}
static spurs_native_pm_payload_fn payload;
static const spurs_native_pm* manager;
static void (*job)(spu_context*);
extern "C" {
const spurs_native_pm* spurs_wwsjm_native(void) { static const spurs_native_pm pm{"wwsjm", {0}, original}; return &pm; }
int spurs_native_pm_register(const spurs_native_pm* pm) { manager = pm; return 0; }
void spurs_native_pm_set_payload_hook(spurs_native_pm_payload_fn f) { payload = f; }
spurs_native_pm_payload_fn spurs_native_pm_payload_hook(void) { return payload; }
int spurs_native_pm_enter_job(spu_context* c, uint32_t entry, uint32_t, uint32_t, uint32_t, uint32_t) {
    if (payload && payload(c, entry)) return 0;
    job(c);
    return 0;
}
}
int spurs_native_pm_mode(void) { const char* v = std::getenv("PS3RECOMP_SPURS_NATIVE_PM"); return v && !std::strcmp(v, "1"); }
static MagExtensionCallbacks registered;
int mag_extension_register(const MagExtensionCallbacks* c) { registered = *c; return 0; }

static uint8_t store[0x40000];
static void ls32(uint32_t a, uint32_t v) { v = __builtin_bswap32(v); std::memcpy(store + a, &v, 4); }
static void run_flush(uint32_t index, uint32_t kick, void (*body)(spu_context*)) {
    spu_context c{};
    c.ls = store;
    c.gpr[3]._u32[0] = 0x1330;
    ls32(0x1330, 2); ls32(0x1340, 9 << 16 | index); ls32(0xC0C, flush_module);
    ls32(0xC54, 0x15E78D00); ls32(0xC74, 0); ls32(0xC78, slot0);
    put32(slot0, kick);
    sleep_ms(5);
    job = body;
    if (spurs_native_pm_enter_job(&c, 0x4000, 0, 0, 0x1330, 0)) std::puts("not entered");
}
int main(int argc, char** argv) {
    const char* mode = argc > 1 ? argv[1] : "";
    put32(list, line); put32(line + 0x30, line + 0x80); put32(line + 0x80 + 8 * 2 + 4, record);
    put32(first_job + 0x94, record); put32(record + 648, first_job); put32(record + 676, list); put16(record + 672, 3);
    put16(line + 0x72, 2);
    for (int i = 0; i < 7; ++i) put16(line + 0x74 + 2 * i, 0xFFFF);
    if (!std::strcmp(mode, "depth")) {
        put32(depth_job + 0x94, depth); put32(depth + 648, depth_job); put32(depth + 676, list); put16(depth + 672, 9);
    }
    for (const auto& w : words) put32(w[0], w[1]);
    std::memcpy(vm_base + 0x00100000, "engine code", 11);
    if (!std::strcmp(mode, "othercode")) vm_base[0x00100004] ^= 1;
    if (!std::strcmp(mode, "otherword")) put32(words[2][0], 0x01234500);
    registered.start("");
    if (!std::strcmp(mode, "inert")) {
        std::printf("%d %d %d %d\n", manager != nullptr, payload != nullptr, mag_lab_frame_end_before != nullptr, mag_lab_frame_end_after != nullptr);
        std::fflush(stdout);
        std::_Exit(0);
    }
    if (!std::strcmp(mode, "flush")) {
        const spurs_native_pm_run a{9, line}, other{8, 0x02003000};    /* the workload is learnt from the list it runs */
        manager->run(nullptr, &a); manager->run(nullptr, &other);
        mag_lab_frame_end_before(wrong, list); mag_lab_frame_end_after();
        sleep_ms(20);
        run_flush(2, 0x0006D301, [](spu_context*) { put32(slot0, 0x0006D39A); sleep_ms(5); });
        sleep_ms(600);
        std::fputs("NOW BAD\n", stderr);
        run_flush(2, 0, [](spu_context* c) { ++c->ch_in_mbox.head; });
        sleep_ms(600);
        std::_Exit(0);
    }
    const bool wait = std::strcmp(mode, "original") != 0;
    const double start = ms();
    double picked = 0, other = 0;
    std::thread spu([&] {
        const spurs_native_pm_run a{6, line}, b{7, 0x02003000};
        manager->run(nullptr, &b); other = ms(); taken = false; put16(line + 0x72, 2);
        if (manager->run(nullptr, &a) != 7) std::puts("wrong result");
        picked = ms();
    });
    sleep_ms(30);
    double called = ms(), returned = called;
    if (std::strcmp(mode, "never")) {
        mag_lab_frame_end_before(wrong, wait ? list : wrong);
        while (wait && !taken) std::this_thread::yield();
        put32(record + 648, 0);
        mag_lab_frame_end_after();
        returned = ms();
        put32(record + 648, last_job);           /* the last job gets the record */
    }
    spu.join();
    std::printf("other %d picked %.3f after the start, %.3f after the call; call %.3f\n", other - start < 25, picked - start, picked - called, returned - called);
    std::fflush(stdout);
    sleep_ms(300);
    std::_Exit(0);
}
'''
MS, US, TRACE, WAIT, PM = ('MAG_LAB_JOB_PICKUP_DELAY_MS', 'MAG_LAB_JOB_PICKUP_DELAY_US', 'MAG_LAB_JOB_TRACE',
                           'MAG_FRAME_END_JOB_WAIT', 'PS3RECOMP_SPURS_NATIVE_PM')


def fnv1a(data):
    value = 0xCBF29CE484222325
    for byte in data:
        value = (value ^ byte) * 0x100000001B3 % 2**64
    return value


class LabRaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        tmp = Path(cls.tmp.name)
        (tmp/'spu_context.h').write_text(CONTEXT)
        (tmp/'spurs_native_pm.h').write_text(MANAGER)
        (tmp/'fixture.cpp').write_text(FIXTURE)
        source = (ROOT/'src/lab_frame_end_race.cpp').read_text()
        blocks = [m.replace('\n', ' ') for m in re.findall(r'constexpr Word words\[\] = \{\n(.*?)\};', source, re.S)]
        assert len(blocks) == 2
        code = '{0x00100000, 11, 0x%016Xull}' % fnv1a(b'engine code')
        cls.fixtures = {}
        for target, block in zip(('2.12', 'v1.0'), blocks):
            cls.fixtures[target] = tmp/target
            subprocess.run(['c++', '-std=c++17', '-Wall', '-Wextra', '-Werror', '-pthread', '-I'+str(tmp), '-I'+str(ROOT/'src'),
                            '-DMAG_LAB_RACE_CODE='+code, '-DMAG_TEST_WORDS='+block, *(['-DMAG_RETAIL_V212=1'] if target == '2.12' else []),
                            str(ROOT/'src/lab_frame_end_race.cpp'), str(tmp/'fixture.cpp'), '-o', str(tmp/target)], check=True)

    target = 'v1.0'
    list, named, record = '0x01E82E00', '0x01E82EF0', '0x020CE900'

    def start(self, *args, **settings):
        env = {k: v for k, v in os.environ.items() if k not in (MS, US, TRACE, WAIT, PM)}
        return subprocess.run([str(self.fixtures[self.target]), *args], capture_output=True, text=True,
                              env=dict(env, **{PM: '1', **settings}), timeout=60)

    def times(self, result):
        match = re.fullmatch(r'other 1 picked (\S+) after the start, (\S+) after the call; call (\S+)\n', result.stdout)
        self.assertTrue(match, result.stdout + result.stderr)
        return [float(value) for value in match.groups()]

    def test_the_job_is_pending_at_the_call_with_and_without_the_wait(self):
        for us in ('20000', '100'):
            with self.subTest(us=us):
                fixed = self.start('fixed', **{US: us})
                _, after_call, call = self.times(fixed)
                self.assertGreaterEqual(call, int(us) / 1000)
                self.assertIn('MAG_FRAME_END_JOB_WAIT=unset (FIXED call), SPUs held until '+us+' us after the call', fixed.stderr)
                self.assertRegex(fixed.stderr, r'RACE OPEN at frame end 1: first job not taken up \(2 of 3\); called with list '
                                               +self.list+r', returned after \d+\.\d+ ms; then taken 3, job done, record freed')
                self.assertRegex(fixed.stderr, r'frame ends 1, 1 called with list '+self.list+r'.*not taken up 1, freed untaken 0')
                original = self.start('original', **{US: us, WAIT: '0'})
                _, after_call, call = self.times(original)
                self.assertGreaterEqual(after_call, int(us) / 1000)      # held although the record was freed and used again
                self.assertLess(call, after_call)
                self.assertIn('MAG_FRAME_END_JOB_WAIT=0 (ORIGINAL call)', original.stderr)
                self.assertRegex(original.stderr, r'called with list '+self.named+r', returned after \S+ ms; then taken 2, '
                                                  r'job not taken up, record FREED UNTAKEN')
                self.assertRegex(original.stderr, r'frame ends 1, 0 called with list '+self.list+r'.*freed untaken 1')
                self.assertIn('ended by the frame-end call 1,', original.stderr)

    def test_a_hold_ends_where_the_main_thread_waits_anyway(self):
        from_start, *_ = self.times(self.start('depth', **{US: '20000'}))
        self.assertLess(from_start, 25)                                  # before the call
        from_start, *_ = self.times(self.start('never', **{MS: '20'}))
        self.assertGreaterEqual(from_start, 100)

    def test_inert_by_default(self):
        """One line, and nothing installed, whatever the engine or the job manager."""
        for settings in ({}, {MS: '0'}, {TRACE: '0'}, {WAIT: '0'}, {PM: '0'}):
            result = self.start('inert', **settings)
            self.assertEqual((result.returncode, result.stdout), (0, '0 0 0 0\n'))
            call = '0 (ORIGINAL call)' if WAIT in settings else 'unset (FIXED call)'
            self.assertRegex(result.stderr, r'\A\[mag lab\] frame-end race build 3, retail '+re.escape(self.target)
                             +': MAG_FRAME_END_JOB_WAIT='+re.escape(call)+r', NO hold, NO job trace: inert, nothing installed\n\Z')
        self.assertEqual(self.start('inert', **{US: '100'}).stdout, '1 0 1 1\n')
        self.assertEqual(self.start('inert', **{TRACE: '1'}).stdout, '1 1 1 1\n')

    def test_another_engine_is_refused(self):
        for asked in ({US: '100'}, {TRACE: '1'}):
            for mode, text in (('othercode', "the engine's bytes at 0x00100000 are not retail"), ('otherword', 'is 0x01234500, not 0x')):
                result = self.start(mode, **asked)
                self.assertEqual((result.returncode, result.stdout), (2, ''))
                self.assertIn(text, result.stderr)
                self.assertIn('refused', result.stderr)
            result = self.start('inert', **{**asked, PM: '0'})
            self.assertEqual((result.returncode, result.stdout), (2, ''))
            self.assertIn('needs the native job manager', result.stderr)

    def test_the_ring_is_written_for_a_flush_job_with_a_wrong_slot(self):
        good, bad = self.start('flush', **{TRACE: '1'}).stderr.split('NOW BAD\n')
        self.assertNotIn('RING', good)
        self.assertRegex(bad, 'RING \\(flush job started with a slot that is not active; flush job used its mailbox; \\)')
        for text in ('lane 2 starts flush job at list position 2, record 0x020CE900 (its own position 2), slot 0 0x0006D301 active',
                     'slot 0: 0x0006D301 active -> 0x0006D39A finished', 'slot 0: 0x0006D39A finished -> 0x00000000 unused',
                     'slot 0 0x00000000 unused, cursor 0x15E78D00', 'USED ITS MAILBOX', 'RING END'):
            self.assertIn(text, bad)

    def test_a_value_it_cannot_use_stops_the_start(self):
        for delay in ({MS: '0.1'}, {MS: '201'}, {MS: ''}, {MS: '-1'}, {MS: '5ms'}, {US: '0.5'}, {US: '200001'},
                      {US: ' 5'}, {US: '9'*30}, {MS: '1', US: '100'}, {TRACE: 'yes'}):
            result = self.start(**delay)
            self.assertEqual((result.returncode, result.stdout), (2, ''), delay)
            self.assertIn('refused', result.stderr)



class LabRaceV212Tests(LabRaceTests):
    target = '2.12'
    list, named = '0x01768C00', '0x01768CF0'


if __name__ == '__main__':
    unittest.main()
