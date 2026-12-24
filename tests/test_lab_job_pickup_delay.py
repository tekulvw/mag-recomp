"""LAB ONLY: src/lab_job_pickup_delay.cpp against a manufactured job manager interface."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
RECOMP = '''#pragma once
#include <stdint.h>
extern "C" uint16_t vm_read16(uint64_t);
extern "C" uint32_t vm_read32(uint64_t);
'''
MANAGER = '''#pragma once
#include <stdint.h>
struct spu_context;
struct spurs_native_pm_run { uint32_t wid; uint64_t wkl_data; };
struct spurs_native_pm { const char* name; uint8_t sha256[32]; int (*run)(spu_context*, const spurs_native_pm_run*); };
extern "C" int spurs_native_pm_register(const spurs_native_pm*);
extern "C" const spurs_native_pm* spurs_wwsjm_native(void);
'''
FIXTURE = r'''
#include "ppu_recomp.h"
#include "spurs_native_pm.h"
#include <atomic>
#include <chrono>
#include <cstdio>
#include <thread>
static const spurs_native_pm* registered;
static int runs;
static std::atomic<uint32_t> owner{0x0176A430};
static uint32_t taken = 2;
extern "C" uint32_t vm_read32(uint64_t a) {
    switch (a) {
    case 0x01768C00: return 0x02001000;            /* the list's line */
    case 0x0176A430 + 0x94: return 0x02002000;     /* the job's last record */
    case 0x02002000 + 648: return owner;
    case 0x02002000 + 676: return 0x01768C00;
    }
    return 0;
}
extern "C" uint16_t vm_read16(uint64_t a) {
    return a == 0x02001072 ? taken : a == 0x02002000 + 672 ? 3 : 0;
}
static int original(spu_context*, const spurs_native_pm_run*) { ++runs; return 7; }
extern "C" const spurs_native_pm* spurs_wwsjm_native(void) { static const spurs_native_pm pm{"wwsjm", {0}, original}; return &pm; }
extern "C" int spurs_native_pm_register(const spurs_native_pm* pm) { registered = pm; return 0; }
static double enter(uint32_t line) {
    const spurs_native_pm_run a{6, line};
    const auto start = std::chrono::steady_clock::now();
    if (registered->run(nullptr, &a) != 7) return -1;
    return std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - start).count();
}
int main() {
    if (!registered) { std::puts("not registered"); return 0; }
    const double held = enter(0x02001000), other = enter(0x02003000);
    std::thread release([] { std::this_thread::sleep_for(std::chrono::milliseconds(20)); owner = 0; });
    const double freed = enter(0x02001000);
    release.join();
    owner = 0x0176A430; taken = 3;
    const double done = enter(0x02001000);
    std::printf("%d %d %d %d runs %d hash %02x\n", held >= 100, other < 50, freed >= 15 && freed < 90, done < 50, runs, registered->sha256[0]);
}
'''


class LabPickupDelayTests(unittest.TestCase):
    def test_holds_only_the_waiting_job_and_is_absent_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp/'ppu_recomp.h').write_text(RECOMP)
            (tmp/'spurs_native_pm.h').write_text(MANAGER)
            (tmp/'fixture.cpp').write_text(FIXTURE)
            subprocess.run(['c++', '-std=c++17', '-pthread', '-I'+str(tmp), str(ROOT/'src/lab_job_pickup_delay.cpp'),
                            str(tmp/'fixture.cpp'), '-o', str(tmp/'fixture')], check=True)
            env = {k: v for k, v in os.environ.items() if k != 'MAG_LAB_JOB_PICKUP_DELAY_MS'}
            for value, expected in ((None, 'not registered\n'), ('0', 'not registered\n'), ('100', '1 1 1 1 runs 4 hash 6a\n')):
                result = subprocess.run([str(tmp/'fixture')], capture_output=True, text=True,
                                        env=env if value is None else dict(env, MAG_LAB_JOB_PICKUP_DELAY_MS=value))
                self.assertEqual(result.stdout, expected, result.stderr)


if __name__ == '__main__':
    unittest.main()
