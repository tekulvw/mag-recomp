"""The retail 2.12 Main submission hook's bridge keeps its contract (synthetic, no game files).

`src/render_adapter/mag_render_main_submission.cpp` is compiled on its own against stand-ins for
the lifted header, the runtime's hand-off header, the host terminal I/O, the adapter's root-input
decode, the cohort bridge's statistics, Main's worker owner and the game's single-job return. Two
binaries: one with ownership compiled out (it must not even reference the job return) and one with
MAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN. Each scenario runs in its own process, because the runtime
switch MAG_RENDER_MAIN_CUTOVER is read once.
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BRIDGES = ROOT / 'src/render_adapter'
SOURCE = BRIDGES / 'mag_render_main_submission.cpp'
NATIVE = ROOT / 'crates/mag-render-native/native'
RUNTIME = Path(os.environ.get('PS3RECOMP_DIR') or ROOT / 'local/ps3recomp-runtime')

PPU_STUB = '''#pragma once
#include <cstdint>
struct ppu_context { uint64_t gpr[32]; uint64_t lr, ctr, xer, cr; uint64_t thread_id; };
extern "C" {
extern uint8_t* vm_base;
extern uint32_t ppu_vm_size;
uint32_t vm_read32(uint64_t addr);
extern thread_local void (*g_trampoline_fn)(void*);
}
'''
HANDOFF_STUB = '''#pragma once
#include <stdint.h>
extern "C" {
typedef struct rsx_native_handoff_ring_event rsx_native_handoff_ring_event;
#define RSX_NATIVE_WATCH_ARRIVED 0
#define RSX_NATIVE_WATCH_MISMATCH (-3)
#define RSX_NATIVE_WATCH_SKIPPED (-4)
#define RSX_NATIVE_WATCH_EXPIRED (-6)
#define RSX_NATIVE_WATCH_VM_RETIRED (-7)
}
'''
HARNESS = r'''
#include "mag_render_main_submission.h"
#include "mag_render_cohort_bridge.h"
#include "mag_render_terminal_io.h"
#include "ppu_recomp.h"
#include "libs/video/rsx_native_handoff.h"
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>
#ifdef OWN
#include "mag_render_main_owner.h"
#endif

static uint8_t memory[0x40000];
extern "C" { uint8_t* vm_base = memory; uint32_t ppu_vm_size = sizeof memory; }
extern "C" { thread_local void (*g_trampoline_fn)(void*) = nullptr; }
extern "C" uint32_t vm_read32(uint64_t a) {
    return uint32_t(memory[a]) << 24 | uint32_t(memory[a + 1]) << 16 | uint32_t(memory[a + 2]) << 8 | memory[a + 3];
}
static void put32(uint64_t a, uint32_t v) { for (int i = 0; i < 4; ++i) memory[a + i] = uint8_t(v >> (24 - 8 * i)); }
static int enabled = 1, failures = 0;
static uint64_t cohort_vm = 9;
static uint32_t root_refusal = 0;
static std::vector<std::string> calls;
#define CHECK(x) do { if (!(x)) { std::printf("failed: %s (line %d)\n", #x, __LINE__); ++failures; } } while (0)
extern "C" uint32_t mag_render_adapter_enabled(void) { return enabled; }
extern "C" void mag_render_adapter_enable(void) { enabled = 1; }
MagRenderCohortStats mag_render_cohort_stats() noexcept { MagRenderCohortStats s{}; s.vm = cohort_vm; return s; }
extern "C" uint32_t mag_render_adapter_v212_root_input(uint32_t kind, const uint8_t* block, uint32_t bytes,
                                                       MagRenderV212RootInput* out) {
    calls.push_back("decode");
    if (kind != MAG_RENDER_V212_RUN_MAIN || bytes != 0x50 || !block || !out) return 3;
    // The stand-in checks one field: the cursor the harness wrote at +4.
    if (block[4] != 0x00 || block[5] != 0x12) return 70;
    *out = MagRenderV212RootInput{};
    out->refusal = root_refusal;
    return root_refusal;
}

constexpr uint32_t JOB = 0x20000, USER = 0x21000, MAIN = 0x1769730;
static ppu_context ctx{};
static void build(uint32_t type = MAIN) {
    std::memset(memory, 0, sizeof memory);
    put32(JOB + 0x288, type);
    put32(JOB + 0x28c, USER);
    put32(USER + 4, 0x00120400);
    ctx = ppu_context{};
    ctx.gpr[2] = 0x15eca10; ctx.gpr[3] = type; ctx.gpr[4] = JOB; ctx.gpr[5] = 5;
}
static bool submit() { return mag_render_main_submission(&ctx); }
static bool armed_submit() {
    ctx.lr = 0x1b7d74;
    MagRenderMainSubmissionArm arm(&ctx);
    return submit();
}

#ifdef OWN
/* The game's single-job return: the stub hands on through a trampoline. */
static uint64_t return_lr = 0, return_r4 = 0;
static void returned(void* c) { put32(static_cast<ppu_context*>(c)->gpr[4] + 0x288, 0); calls.push_back("returned"); }
void func_00B7F874(ppu_context* c) { return_lr = c->lr; return_r4 = c->gpr[4]; g_trampoline_fn = returned; }

/* Main's worker owner, at link time. */
static int create_status = 0, reserve_status = 0;
static unsigned creates = 0;
MagRenderMainOwner::~MagRenderMainOwner() {}
MagRenderMainOutcome MagRenderMainOwner::create(uint64_t vm, uint32_t, uint64_t) noexcept {
    ++creates; calls.push_back("create:" + std::to_string(vm));
    return {create_status ? MagRenderMainStatus::CreateFailed : MagRenderMainStatus::Ok, create_status};
}
MagRenderMainOutcome MagRenderMainOwner::start_receipt_thread(uint32_t) noexcept { return {MagRenderMainStatus::Ok, 0}; }
MagRenderMainOutcome MagRenderMainOwner::reserve(const MagRenderMainImport* imports, uint32_t count, uint64_t* ticket,
                                                 MagRenderClientReceipt*) noexcept {
    calls.push_back("reserve");
    CHECK(!imports && !count);
    if (reserve_status) return {MagRenderMainStatus::Refused, reserve_status};
    *ticket = 31;
    return {MagRenderMainStatus::Ok, 0};
}
MagRenderMainOutcome MagRenderMainOwner::decline(uint64_t ticket) noexcept {
    calls.push_back("decline:" + std::to_string(ticket)); return {MagRenderMainStatus::Ok, 0};
}
MagRenderMainOutcome MagRenderMainOwner::abandon(uint64_t ticket) noexcept {
    calls.push_back("abandon:" + std::to_string(ticket)); return {MagRenderMainStatus::Ok, 0};
}

/* The host terminal I/O: a scripted result, and a watch report before or after it. */
static uint32_t terminal_status = MAG_RENDER_TERMINAL_PUBLISHED;
static int report_before = 1, report_status = RSX_NATIVE_WATCH_ARRIVED, pending_override = -1;
static MagRenderTerminalBinding last_binding{};
static MagRenderV212StreamInput last_input{};
MagRenderV212StreamResult mag_render_terminal_io_run_v212(const MagRenderTerminalBinding& b,
                                                          const MagRenderV212StreamInput& input,
                                                          bool* report_pending) noexcept {
    calls.push_back("terminal");
    last_binding = b; last_input = input;
    if (report_before) b.watched(b.consume_userdata, nullptr, report_status);
    MagRenderV212StreamResult r{};
    r.status = terminal_status;
    // A report already made, or (when published) one still to come.
    *report_pending = pending_override >= 0 ? pending_override != 0
                                            : report_before || terminal_status == MAG_RENDER_TERMINAL_PUBLISHED;
    r.detail = 57;
    return r;
}
static void report_now(int status) { last_binding.watched(last_binding.consume_userdata, nullptr, status); }
#endif

[[maybe_unused]] static bool contains(const std::string& call) {
    for (const auto& c : calls) if (c == call) return true;
    return false;
}
static size_t occurrences(const std::string& call) {
    size_t n = 0;
    for (const auto& c : calls) n += c == call;
    return n;
}

int main(int argc, char** argv) {
    const std::string scenario = argc > 1 ? argv[1] : "";
    if (scenario == "switch-off") {
        enabled = 0; build();
        CHECK(!armed_submit());
        const auto s = mag_render_main_submission_stats();
        CHECK(s.calls == 0 && s.arms == 0 && calls.empty());
    } else if (scenario == "cutover-off") {
        build();
        CHECK(!armed_submit());
        const auto s = mag_render_main_submission_stats();
        CHECK(s.calls == 1 && s.cutover_off == 1 && s.arms == 1 && calls.empty());
    } else if (scenario == "refusals") {
        build();
        CHECK(!submit());  // outside the Main phase
        ctx.lr = 0x1b3b50;
        { MagRenderMainSubmissionArm other(&ctx); CHECK(!submit()); }  // another caller arms nothing
        ctx.gpr[2] = 0x15eca14; CHECK(!armed_submit()); ctx.gpr[2] = 0x15eca10;
        ctx.gpr[4] = 0x8; CHECK(!armed_submit()); ctx.gpr[4] = JOB;
        ctx.gpr[3] = 0x1769800; CHECK(!armed_submit());
        build(0x1769800); CHECK(!armed_submit());
        build(); put32(JOB + 0x28c, 0x10); CHECK(!armed_submit());
        build(); put32(USER + 4, 0); CHECK(!armed_submit());
        const auto s = mag_render_main_submission_stats();
        CHECK(s.calls == 8 && s.arms == 6);
        CHECK(s.not_armed == 2 && s.toc == 1 && s.job_range == 1 && s.job_type == 1 && s.not_main == 1);
        CHECK(s.user_range == 1 && s.root_input == 1 && s.last_root_refusal == 70);
        CHECK(occurrences("decode") == 1);
        // A nested arm on the same context stays armed until the outer one ends.
        build();
        ctx.lr = 0x1b7e68;
        {
            MagRenderMainSubmissionArm outer(&ctx);
            { ctx.lr = 0x1b7d74; MagRenderMainSubmissionArm inner(&ctx); }
            CHECK(mag_render_main_submission_stats().arms == 8);
            submit();
        }
        CHECK(mag_render_main_submission_stats().not_armed == 2);
#ifndef OWN
    } else if (scenario == "compiled-out") {
        build();
        CHECK(!armed_submit());
        const auto s = mag_render_main_submission_stats();
        CHECK(s.compiled_out == 1 && s.owned == 0 && vm_read32(JOB + 0x288) == MAIN);
#else
    } else if (scenario == "owned") {
        build();
        CHECK(armed_submit());
        // The job went back through the game's return path, from the submit's return address.
        CHECK(return_lr == 0x1ad8bc && return_r4 == JOB && vm_read32(JOB + 0x288) == 0 && !g_trampoline_fn);
        CHECK(last_input.abi_version == MAG_RENDER_V212_STREAM_INPUT_ABI && last_input.struct_bytes == sizeof last_input);
        CHECK(last_input.kind == MAG_RENDER_V212_RUN_MAIN);
        CHECK(last_input.flags == (MAG_RENDER_V212_FLAG_WATCH | MAG_RENDER_V212_FLAG_MAIN_COUNTERS));
        CHECK(last_input.user_block[5] == 0x12 && last_input.max_flips == 4);
        CHECK(last_input.chunk_limit == 8192 && last_input.wrap_threshold == 8320 && last_input.state_limit == 0x1fec);
        CHECK(last_input.main_counters[0] == 0x1788648 && last_input.main_counters[1] == 1);
        CHECK(last_input.main_counters[2] == 0x162427c && last_input.main_counters[3] == 1000);
        CHECK(last_binding.vm_identity == 9 && last_binding.source_observation == 1 && last_binding.watched);
        CHECK(!last_binding.consume);
        CHECK(contains("create:9") && contains("decline:31") && !contains("abandon:31"));
        // A later report for the same position does nothing.
        report_now(RSX_NATIVE_WATCH_EXPIRED);
        CHECK(occurrences("decline:31") == 1);
        const auto s = mag_render_main_submission_stats();
        CHECK(s.owned == 1 && s.jobs_returned == 1 && s.watch_arrived == 1 && s.watch_expired == 1);
        CHECK(s.position_declines == 1 && s.position_abandons == 0);
        // The next update reuses the owner.
        build();
        CHECK(armed_submit() && creates == 1);
    } else if (scenario == "report-later") {
        build();
        report_before = 0;
        CHECK(armed_submit());
        CHECK(!contains("decline:31") && !contains("abandon:31"));
        report_now(RSX_NATIVE_WATCH_SKIPPED);
        CHECK(occurrences("decline:31") == 1);
        CHECK(mag_render_main_submission_stats().watch_skipped == 1);
    } else if (scenario == "declined") {
        report_before = 0;
        build();
        terminal_status = MAG_RENDER_TERMINAL_DECLINED;
        CHECK(!armed_submit());
        CHECK(vm_read32(JOB + 0x288) == MAIN && return_r4 == 0);
        build();
        terminal_status = MAG_RENDER_TERMINAL_WAITING;
        CHECK(!armed_submit());
        CHECK(occurrences("abandon:31") == 2 && !contains("decline:31"));
        const auto s = mag_render_main_submission_stats();
        CHECK(s.terminal_declined == 1 && s.terminal_waiting == 1 && s.position_abandons == 2);
        CHECK(s.last_terminal_detail == 57 && !s.session_latched);
    } else if (scenario == "failed") {
        report_before = 0;
        build();
        terminal_status = MAG_RENDER_TERMINAL_FAILED;
        CHECK(armed_submit());
        CHECK(vm_read32(JOB + 0x288) == 0 && contains("abandon:31"));
        build();
        CHECK(!armed_submit());
        const auto s = mag_render_main_submission_stats();
        CHECK(s.terminal_failed == 1 && s.session_latched && s.latched == 1 && s.jobs_returned == 1);
        CHECK(occurrences("terminal") == 1);
    } else if (scenario == "failed-while-reported") {
        build();
        terminal_status = MAG_RENDER_TERMINAL_FAILED;
        CHECK(armed_submit());
        // The report claimed the position first: declined once, never abandoned.
        CHECK(occurrences("decline:31") == 1 && !contains("abandon:31"));
    } else if (scenario == "failed-report-running") {
        // The cancel was refused because the report is running; it has not claimed
        // the position yet. The host leaves the slot to it.
        build();
        report_before = 0;
        terminal_status = MAG_RENDER_TERMINAL_FAILED;
        pending_override = 1;
        CHECK(armed_submit());
        CHECK(!contains("decline:31") && !contains("abandon:31"));
        report_now(RSX_NATIVE_WATCH_ARRIVED);
        CHECK(occurrences("decline:31") == 1 && !contains("abandon:31"));
    } else if (scenario == "owner-refusals") {
        build();
        cohort_vm = 0;
        CHECK(!armed_submit());
        cohort_vm = 9;
        create_status = -5;
        for (int i = 0; i < 10; ++i) CHECK(!armed_submit());
        CHECK(creates == 8);
        auto s = mag_render_main_submission_stats();
        CHECK(s.no_vm == 1 && s.owner == 10 && s.last_owner_status == uint32_t(MagRenderMainStatus::CreateFailed));
    } else if (scenario == "reserve-refused") {
        build();
        reserve_status = -4;
        CHECK(!armed_submit());
        const auto s = mag_render_main_submission_stats();
        CHECK(s.reserve == 1 && !contains("terminal") && vm_read32(JOB + 0x288) == MAIN);
#endif
    } else {
        std::printf("unknown scenario %s\n", scenario.c_str());
        return 2;
    }
    if (!failures) std::printf("ok\n");
    return failures != 0;
}
'''


def compiler():
    return shutil.which('c++')


@unittest.skipUnless(compiler(), 'needs a C++ compiler')
class MainSubmission(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix='mag-main-submission-'))
        (cls.tmp / 'ppu_recomp.h').write_text(PPU_STUB)
        (cls.tmp / 'stub/libs/video').mkdir(parents=True)
        (cls.tmp / 'stub/libs/video/rsx_native_handoff.h').write_text(HANDOFF_STUB)
        harness = cls.tmp / 'harness.cpp'
        harness.write_text(HARNESS)
        cls.binaries = {}
        for name, defines in (('observe', []), ('own', ['-DOWN', '-DMAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN=1'])):
            binary = cls.tmp / name
            subprocess.run(['c++', '-std=c++20', '-Wall', '-Wextra', '-Werror', '-pthread', *defines,
                            f'-I{cls.tmp}', f'-I{cls.tmp / "stub"}', f'-I{ROOT / "src"}', f'-I{NATIVE}',
                            f'-I{BRIDGES}', str(harness), str(SOURCE), '-o', str(binary)], check=True)
            cls.binaries[name] = binary

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_scenario(self, binary, name, cutover=True, trace=False):
        env = {key: value for key, value in os.environ.items()
               if key not in ('MAG_RENDER_MAIN_CUTOVER', 'MAG_RENDER_ADAPTER_SEAM_TRACE')}
        if cutover:
            env['MAG_RENDER_MAIN_CUTOVER'] = '1'
        if trace:
            env['MAG_RENDER_ADAPTER_SEAM_TRACE'] = '1'
        result = subprocess.run([str(self.binaries[binary]), name], capture_output=True, text=True, timeout=60,
                                env=env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout, 'ok\n')
        return result.stderr

    def test_switch_and_cutover_off_decline_first(self):
        for binary in self.binaries:
            self.run_scenario(binary, 'switch-off')
            self.run_scenario(binary, 'cutover-off', cutover=False)

    def test_every_refusal_runs_the_original_submit(self):
        for binary in self.binaries:
            self.run_scenario(binary, 'refusals')

    def test_ownership_compiled_out_declines_last(self):
        self.run_scenario('observe', 'compiled-out')

    def test_counters_print_bounded_under_the_seam_trace(self):
        self.assertEqual(self.run_scenario('observe', 'compiled-out'), '')
        lines = self.run_scenario('observe', 'refusals', trace=True).splitlines()
        self.assertTrue(lines and all(line.startswith('[mag-render-main-submission] ') for line in lines))
        self.assertIn('compiled_out=0', lines[-1])
        self.assertLessEqual(len(lines), 64)

    def test_an_owned_main_returns_its_job_and_declines_its_position(self):
        self.run_scenario('own', 'owned')
        self.run_scenario('own', 'report-later')

    def test_a_declined_or_waiting_terminal_runs_the_original_submit(self):
        self.run_scenario('own', 'declined')

    def test_a_failed_terminal_is_final_and_latches(self):
        self.run_scenario('own', 'failed')
        self.run_scenario('own', 'failed-while-reported')
        self.run_scenario('own', 'failed-report-running')

    def test_owner_and_reservation_refusals_run_the_original_submit(self):
        self.run_scenario('own', 'owner-refusals')
        self.run_scenario('own', 'reserve-refused')

    @unittest.skipUnless((RUNTIME / 'libs/video/rsx_native_handoff.h').is_file(), 'needs a pinned runtime checkout')
    def test_the_bridge_compiles_against_the_pinned_hand_off_header(self):
        for defines in ([], ['-DMAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN=1']):
            subprocess.run(['c++', '-std=c++20', '-fsyntax-only', *defines, f'-I{self.tmp}', f'-I{RUNTIME}',
                            f'-I{ROOT / "src"}', f'-I{NATIVE}', f'-I{BRIDGES}', str(SOURCE)], check=True)


if __name__ == '__main__':
    unittest.main()
