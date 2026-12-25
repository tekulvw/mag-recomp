"""The host terminal I/O bridge compiles and keeps its contract (synthetic, no game files).

`src/render_adapter/mag_render_terminal_io.cpp` is built only by the retail 2.12 lab option
MAG_RENDER_ADAPTER_MAIN_SUBMISSION, so this test checks it on its own: a syntax check against small stand-ins for the lifted header and the
runtime's ring hand-off header (and against the real hand-off header when a pinned runtime
checkout is present), and a run against stand-ins that record what the bridge does.
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BRIDGES = ROOT / 'src/render_adapter'
SOURCE = BRIDGES / 'mag_render_terminal_io.cpp'
RUNTIME = Path(os.environ.get('PS3RECOMP_DIR') or ROOT / 'local/ps3recomp-runtime')

# The declarations the bridge uses from the lifted header, as the PPU lifter declares them.
PPU_STUB = '''#pragma once
#include <cstdint>
struct ppu_context { uint64_t gpr[32]; uint64_t lr, ctr, xer, cr, reserve_addr, reserve_value; int reserve_valid; };
extern "C" {
extern uint8_t* vm_base;
extern uint32_t ppu_vm_size;
uint32_t vm_read32(uint64_t addr);
void vm_write32(uint64_t addr, uint32_t val);
uint32_t ppu_load_reserve32(ppu_context* ctx, uint64_t addr);
int ppu_store_conditional32(ppu_context* ctx, uint64_t addr, uint32_t val);
}
'''
# The runtime's ring hand-off declarations the bridge uses (libs/video/rsx_native_handoff.h).
HANDOFF_STUB = '''#pragma once
#include <stdint.h>
extern "C" {
#define RSX_NATIVE_HANDOFF_ABI 1u
typedef struct rsx_native_handoff_ring_event rsx_native_handoff_ring_event;
typedef void (*rsx_native_handoff_ring_fn)(void*, const rsx_native_handoff_ring_event*);
typedef struct rsx_native_handoff_ring_arm {
    uint32_t abi_version, struct_size;
    uint64_t vm_identity, source_observation;
    uint32_t writer_state_ea, ring_begin_ea, ring_bytes, header_ea;
    uint32_t expected_header, expected_argument;
    void* userdata;
    rsx_native_handoff_ring_fn consume;
} rsx_native_handoff_ring_arm;
int cellGcm_native_handoff_ring_arm(const rsx_native_handoff_ring_arm*, uint64_t* cookie);
int cellGcm_native_handoff_ring_publish(uint64_t cookie);
typedef void (*rsx_native_handoff_watch_fn)(void*, const rsx_native_handoff_ring_event*, int32_t status);
typedef struct rsx_native_handoff_ring_watch {
    uint32_t abi_version, struct_size;
    uint64_t vm_identity, source_observation;
    uint32_t writer_state_ea, ring_begin_ea, ring_bytes, header_ea;
    uint32_t expected_header, expected_argument;
    uint32_t expected_tail[2], tail_mask[2];
    uint32_t max_flips, reserved;
    void* userdata;
    rsx_native_handoff_watch_fn consume;
} rsx_native_handoff_ring_watch;
int cellGcm_native_handoff_ring_watch(const rsx_native_handoff_ring_watch*, uint64_t* cookie);
int cellGcm_native_handoff_cancel(uint64_t cookie);
}
'''
# Stand-ins that record what the bridge does, and an adapter entry that drives its table
# through one scenario per call.
HARNESS = r'''
#include "mag_render_terminal_io.h"
#include "ppu_recomp.h"
#include "libs/video/rsx_native_handoff.h"
#include <cstdio>
#include <cstring>
#include <vector>
static uint8_t memory[0x40000];
extern "C" { uint8_t* vm_base = memory; uint32_t ppu_vm_size = sizeof memory; }
static int enabled = 1, lost_reservations = 0, scenario = 0;
static std::vector<uint32_t> stores;
static uint64_t armed_cookie = 0, cancelled = 0, published = 0;
static int cancel_status = 0;
static rsx_native_handoff_ring_arm last_arm;
static rsx_native_handoff_ring_watch last_watch;
extern "C" uint32_t mag_render_adapter_enabled(void) { return enabled; }
extern "C" void mag_render_adapter_enable(void) { enabled = 1; }
extern "C" uint32_t vm_read32(uint64_t a) {
    return uint32_t(memory[a]) << 24 | uint32_t(memory[a + 1]) << 16 | uint32_t(memory[a + 2]) << 8 | memory[a + 3];
}
extern "C" void vm_write32(uint64_t a, uint32_t v) {
    stores.push_back(uint32_t(a));
    for (int i = 0; i < 4; ++i) memory[a + i] = uint8_t(v >> (24 - 8 * i));
}
extern "C" uint32_t ppu_load_reserve32(ppu_context* c, uint64_t a) {
    c->reserve_addr = a; c->reserve_valid = 1; return c->reserve_value = vm_read32(a);
}
extern "C" int ppu_store_conditional32(ppu_context* c, uint64_t a, uint32_t v) {
    const bool held = c->reserve_valid && c->reserve_addr == a;
    c->reserve_valid = 0;
    if (!held || lost_reservations-- > 0) return 0;
    vm_write32(a, v);
    return 1;
}
extern "C" int cellGcm_native_handoff_ring_arm(const rsx_native_handoff_ring_arm* a, uint64_t* cookie) {
    last_arm = *a; *cookie = armed_cookie = 77; return 0;
}
extern "C" int cellGcm_native_handoff_ring_publish(uint64_t cookie) {
    if (cookie != armed_cookie) return -3;
    published = cookie; return 0;
}
extern "C" int cellGcm_native_handoff_ring_watch(const rsx_native_handoff_ring_watch* w, uint64_t* cookie) {
    last_watch = *w; *cookie = armed_cookie = 88; return 0;
}
extern "C" int cellGcm_native_handoff_cancel(uint64_t cookie) { cancelled = cookie; return cancel_status; }
static void consume(void*, const rsx_native_handoff_ring_event*) {}
static void watched(void*, const rsx_native_handoff_ring_event*, int32_t) {}
// The optional armed callback: the cookie and userdata it was told, and whether the watch's
// publish could already have happened (it must not).
static uint64_t armed_seen = 0;
static void* armed_user = nullptr;
static void armed(void* user, uint64_t cookie) { armed_user = user; armed_seen = cookie; }
static int failures = 0;
#define CHECK(x) do { if (!(x)) { std::printf("failed: %s (line %d)\n", #x, __LINE__); ++failures; } } while (0)
extern "C" MagRenderMainTerminalResult mag_render_adapter_main_terminal(const MagRenderMainTerminalInput* input,
                                                                        const MagRenderTerminalHost* t) {
    MagRenderMainTerminalResult r{};
    CHECK(input && input->step_budget == 9);
    CHECK(t->abi_version == MAG_RENDER_TERMINAL_HOST_ABI && t->struct_bytes == sizeof *t && t->context);
    void* c = t->context;
    uint32_t value = 0, observed = 0, stored = 0;
    uint64_t cookie = 0;
    const MagRenderRingHeader header{0x10010, 0x20000, 0x8000, 0x20100, 0x41d6c, 0x480};
    switch (scenario) {
    case 0: {  // reads, writes and refusals
        CHECK(t->write_word(c, 0x10000, 0x11223344) == 0 && memory[0x10000] == 0x11);
        CHECK(t->read_word(c, 0x10000, &value) == 0 && value == 0x11223344);
        CHECK(t->read_word(c, 0x10002, &value) == MAG_RENDER_TERMINAL_IO_BOUNDS);
        CHECK(t->read_word(c, 0x8000, &value) == MAG_RENDER_TERMINAL_IO_BOUNDS);
        CHECK(t->read_word(c, sizeof memory - 2, &value) == MAG_RENDER_TERMINAL_IO_BOUNDS);
        const uint8_t bytes[8] = {1, 2, 3, 4, 5, 6, 7, 8};
        CHECK(t->copy_bytes(c, 0x10100, bytes, 8) == 0 && std::memcmp(memory + 0x10100, bytes, 8) == 0);
        CHECK(t->copy_bytes(c, 0x10100, bytes, 6) == MAG_RENDER_TERMINAL_IO_BOUNDS);
        uint32_t table[16] = {};
        CHECK(t->read_words(c, 0x10100, table, 16) == 0 && table[0] == 0x01020304 && table[1] == 0x05060708);
        CHECK(t->read_words(c, 0x10100, table, 65) == MAG_RENDER_TERMINAL_IO_BOUNDS);
        stores.clear();
        CHECK(t->publish_put(c, 0x10200, 0x180) == 0 && vm_read32(0x10200) == 0x180);
        CHECK(stores.size() == 1 && stores[0] == 0x10200);
        r.status = MAG_RENDER_TERMINAL_PUBLISHED;
        break;
    }
    case 1: {  // compare-exchange through a reservation
        vm_write32(0x10300, 40);
        CHECK(t->compare_exchange(c, 0x10300, 39, 41, &observed, &stored) == 0 && observed == 40 && !stored);
        CHECK(vm_read32(0x10300) == 40);
        lost_reservations = 3;
        CHECK(t->compare_exchange(c, 0x10300, 40, 41, &observed, &stored) == 0 && observed == 40 && stored == 1);
        CHECK(vm_read32(0x10300) == 41);
        lost_reservations = 100;
        CHECK(t->compare_exchange(c, 0x10300, 41, 42, &observed, &stored) == 0 && observed == 41 && !stored);
        CHECK(vm_read32(0x10300) == 41);
        lost_reservations = 0;
        CHECK(t->compare_exchange(c, 0x10301, 41, 42, &observed, &stored) == MAG_RENDER_TERMINAL_IO_BOUNDS);
        r.status = MAG_RENDER_TERMINAL_PUBLISHED;
        break;
    }
    case 2:  // armed, then a failure before publish
        CHECK(t->arm_ring(c, &header, &cookie) == 0 && cookie == 77);
        CHECK(last_arm.abi_version == RSX_NATIVE_HANDOFF_ABI && last_arm.struct_size == sizeof last_arm);
        CHECK(last_arm.vm_identity == 5 && last_arm.source_observation == 6 && last_arm.consume == consume);
        CHECK(last_arm.writer_state_ea == 0x10010 && last_arm.ring_begin_ea == 0x20000 && last_arm.ring_bytes == 0x8000);
        CHECK(last_arm.header_ea == 0x20100 && last_arm.expected_header == 0x41d6c && last_arm.expected_argument == 0x480);
        CHECK(t->arm_ring(c, &header, &cookie) == MAG_RENDER_TERMINAL_IO_BUSY && cookie == 0);
        CHECK(t->publish_ring(c, 78) == MAG_RENDER_TERMINAL_IO_STALE && !published);
        r.status = MAG_RENDER_TERMINAL_FAILED;
        break;
    case 3:  // armed and published
        CHECK(t->arm_ring(c, &header, &cookie) == 0);
        CHECK(t->publish_ring(c, cookie) == 0 && published == 77);
        CHECK(t->publish_ring(c, cookie) == MAG_RENDER_TERMINAL_IO_STALE);
        r.status = MAG_RENDER_TERMINAL_PUBLISHED;
        break;
    }
    return r;
}
extern "C" MagRenderV212StreamResult mag_render_adapter_v212_stream_terminal(const MagRenderV212StreamInput* input,
                                                                            const MagRenderTerminalHost* t) {
    MagRenderV212StreamResult r{};
    CHECK(input && input->kind == MAG_RENDER_V212_RUN_MAIN);
    CHECK(t->abi_version == MAG_RENDER_TERMINAL_HOST_ABI && t->struct_bytes == sizeof *t && t->watch_ring);
    void* c = t->context;
    uint64_t cookie = 0;
    const MagRenderRingHeader header{0x10010, 0x20000, 0x8000, 0x20100, 0x41d6c, 0x480};
    const MagRenderRingWatch watch{0x10010, 0x20000, 0x8000, 0x20100, 0x41d6c, 0x480,
                                   {0x41d74, 0x40000010}, {0xffffffff, 0xffffffff}, 6};
    switch (scenario) {
    case 10:  // watched, then published: the consumer keeps it
        CHECK(t->arm_ring(c, &header, &cookie) == MAG_RENDER_TERMINAL_IO_STALE && cookie == 0);
        CHECK(t->watch_ring(c, &watch, &cookie) == 0 && cookie == 88);
        CHECK(last_watch.abi_version == RSX_NATIVE_HANDOFF_ABI && last_watch.struct_size == sizeof last_watch);
        CHECK(last_watch.vm_identity == 5 && last_watch.source_observation == 6 && last_watch.consume == watched);
        CHECK(last_watch.writer_state_ea == 0x10010 && last_watch.ring_begin_ea == 0x20000 &&
              last_watch.ring_bytes == 0x8000 && last_watch.header_ea == 0x20100);
        CHECK(last_watch.expected_header == 0x41d6c && last_watch.expected_argument == 0x480);
        CHECK(last_watch.expected_tail[0] == 0x41d74 && last_watch.expected_tail[1] == 0x40000010);
        CHECK(last_watch.tail_mask[0] == 0xffffffff && last_watch.tail_mask[1] == 0xffffffff);
        CHECK(last_watch.max_flips == 6 && last_watch.reserved == 0);
        CHECK(t->watch_ring(c, &watch, &cookie) == MAG_RENDER_TERMINAL_IO_BUSY && cookie == 0);
        r.status = MAG_RENDER_TERMINAL_PUBLISHED;
        r.ring_cookie = 88;
        break;
    case 11:  // watched, then failed: cancelled
    case 12:  // watched, then waiting is impossible, but a decline is cancelled too
        CHECK(t->watch_ring(c, &watch, &cookie) == 0);
        r.status = scenario == 11 ? MAG_RENDER_TERMINAL_FAILED : MAG_RENDER_TERMINAL_DECLINED;
        break;
    case 13:  // the v1.0 binding has no watch report
        CHECK(t->watch_ring(c, &watch, &cookie) == MAG_RENDER_TERMINAL_IO_STALE && cookie == 0);
        r.status = MAG_RENDER_TERMINAL_DECLINED;
        break;
    }
    return r;
}
int main() {
    const MagRenderTerminalBinding binding{5, 6, consume, nullptr, nullptr};
    MagRenderMainTerminalInput input{};
    input.step_budget = 9;
    for (scenario = 0; scenario < 4; ++scenario) {
        cancelled = published = 0;
        const auto r = mag_render_terminal_io_run(binding, input);
        CHECK(r.status == (scenario == 2 ? MAG_RENDER_TERMINAL_FAILED : MAG_RENDER_TERMINAL_PUBLISHED));
        CHECK(cancelled == (scenario == 2 ? 77u : 0u));
    }
    scenario = 99;
    const MagRenderTerminalBinding unbound{0, 6, consume, nullptr, nullptr};
    auto r = mag_render_terminal_io_run(unbound, input);
    CHECK(r.status == MAG_RENDER_TERMINAL_DECLINED && r.error == MAG_RENDER_TERMINAL_DETAIL_INPUT);

    const MagRenderTerminalBinding watching{5, 6, nullptr, nullptr, watched};
    MagRenderV212StreamInput stream{};
    stream.kind = MAG_RENDER_V212_RUN_MAIN;
    stream.flags = MAG_RENDER_V212_FLAG_WATCH;
    for (scenario = 10; scenario < 13; ++scenario) {
        cancelled = 0;
        bool pending = scenario != 10;
        const auto v = mag_render_terminal_io_run_v212(watching, stream, &pending);
        CHECK(v.status == (scenario == 10 ? MAG_RENDER_TERMINAL_PUBLISHED
                           : scenario == 11 ? MAG_RENDER_TERMINAL_FAILED : MAG_RENDER_TERMINAL_DECLINED));
        CHECK(cancelled == (scenario == 10 ? 0u : 88u));
        CHECK(pending == (scenario == 10));
    }
    CHECK(armed_seen == 0);  // no armed callback bound
    // With an armed callback, the runtime's cookie is handed over as soon as the watch is armed,
    // with the binding's userdata; a run that then fails still cancels that watch.
    int slot = 0;
    const MagRenderTerminalBinding arming{5, 6, nullptr, &slot, watched, armed};
    scenario = 11;
    cancelled = 0;
    CHECK(mag_render_terminal_io_run_v212(arming, stream).status == MAG_RENDER_TERMINAL_FAILED);
    CHECK(armed_seen == 88 && armed_user == &slot && cancelled == 88);
    armed_seen = 0;
    scenario = 13;  // a refused watch is never reported as armed
    CHECK(mag_render_terminal_io_run_v212(MagRenderTerminalBinding{5, 6, nullptr, &slot, nullptr, armed}, stream)
              .detail == MAG_RENDER_TERMINAL_DETAIL_INPUT);
    CHECK(armed_seen == 0);
    // A refused cancel leaves cleanup with the report, including a report
    // that already finished before the run failed.
    scenario = 11;
    for (int status : {-4, -3}) {
        cancel_status = status;
        bool pending = false;
        CHECK(mag_render_terminal_io_run_v212(watching, stream, &pending).status == MAG_RENDER_TERMINAL_FAILED);
        CHECK(pending);
    }
    cancel_status = 0;
    scenario = 13;
    stream.flags = 0;
    cancelled = 0;
    CHECK(mag_render_terminal_io_run_v212(binding, stream).status == MAG_RENDER_TERMINAL_DECLINED && !cancelled);
    stream.flags = MAG_RENDER_V212_FLAG_WATCH;
    auto v = mag_render_terminal_io_run_v212(binding, stream);
    CHECK(v.status == MAG_RENDER_TERMINAL_DECLINED && v.detail == MAG_RENDER_TERMINAL_DETAIL_INPUT);
    v = mag_render_terminal_io_run_v212(MagRenderTerminalBinding{0, 6, nullptr, nullptr, watched}, stream);
    CHECK(v.status == MAG_RENDER_TERMINAL_DECLINED && v.detail == MAG_RENDER_TERMINAL_DETAIL_INPUT);

    enabled = 0;
    r = mag_render_terminal_io_run(binding, input);
    CHECK(r.status == MAG_RENDER_TERMINAL_DECLINED && r.error == MAG_RENDER_TERMINAL_DETAIL_SWITCH_OFF);
    v = mag_render_terminal_io_run_v212(watching, stream);
    CHECK(v.status == MAG_RENDER_TERMINAL_DECLINED && v.detail == MAG_RENDER_TERMINAL_DETAIL_SWITCH_OFF);
    return failures != 0;
}
'''


def compiler():
    return shutil.which('c++')


@unittest.skipUnless(compiler(), 'needs a C++ compiler')
class TerminalIo(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        (self.tmp / 'ppu_recomp.h').write_text(PPU_STUB)
        (self.tmp / 'stub/libs/video').mkdir(parents=True)
        (self.tmp / 'stub/libs/video/rsx_native_handoff.h').write_text(HANDOFF_STUB)

    def compile(self, *arguments, runtime=None):
        subprocess.run(['c++', '-std=c++20', f'-I{self.tmp}',
                        f'-I{runtime or self.tmp / "stub"}', f'-I{BRIDGES}', *arguments], check=True)

    def test_the_bridge_compiles_against_the_runtime_declarations(self):
        self.compile('-fsyntax-only', str(SOURCE))

    @unittest.skipUnless((RUNTIME / 'libs/video/rsx_native_handoff.h').is_file(), 'needs a pinned runtime checkout')
    def test_the_bridge_compiles_against_the_pinned_hand_off_header(self):
        self.compile('-fsyntax-only', str(SOURCE), runtime=RUNTIME)

    def test_the_bridge_keeps_its_contract(self):
        harness = self.tmp / 'harness.cpp'
        harness.write_text(HARNESS)
        binary = self.tmp / 'harness'
        self.compile(str(harness), str(SOURCE), '-o', str(binary))
        run = subprocess.run([str(binary)], capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_only_the_v212_main_submission_lab_option_compiles_it(self):
        adapter = ROOT / 'cmake/MagRenderAdapter.cmake'
        for path in [ROOT / 'CMakeLists.txt', *ROOT.glob('cmake/**/*.cmake'), *ROOT.glob('src/**/CMakeLists.txt')]:
            if path != adapter:
                self.assertNotIn('mag_render_terminal_io', path.read_text(), path)
        text = adapter.read_text()
        start = text.index('    if(MAG_RENDER_ADAPTER_MAIN_SUBMISSION)\n')
        end = text.index('\n    endif()\n', text.index('list(APPEND _sources', start))
        self.assertEqual(text.count('mag_render_terminal_io'), 1)
        self.assertIn('mag_render_terminal_io', text[start:end])


if __name__ == '__main__':
    unittest.main()
