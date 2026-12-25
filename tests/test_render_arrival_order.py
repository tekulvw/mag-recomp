"""The host bridge's arrival order keeps its contract (synthetic, no game files, no GPU).

`src/mag_render_host_bridge.cpp` is compiled for a Vulkan host against a stand-in runtime header
whose version-2 queue order is a recording fake, and driven through the native backend's view of
it (`mag_render_host_vulkan_queue_order_arrival`'s reserve and submit) and the producer's
(`mag_render_frontend_arrival_arm`, `_take`, `_disarm`). Each scenario runs in its own process:
the bridge keeps one arrival order per process. On macOS the host's Vulkan branch is compiled by
undefining `__APPLE__` after the system headers chose their platform ABI, as
tools/test_render_frontend_vulkan_sdk_cpu.py does.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT / 'crates/mag-render-native/native'

RUNTIME_STUB = '''#pragma once
#include "mag_render_host_owner.h"
/* A stand-in for the runtime's Vulkan backend header: its types are the public descriptors the
 * bridge already asserts are layout-identical. No image ABI, so the image calls stay guarded. */
typedef MagRenderHostOwner rsx_native_owner;
typedef MagRenderHostOwnerV2 rsx_native_owner_v2;
#define RSX_NATIVE_OWNER_FEATURE_BC 1
typedef MagRenderVulkanQueueOrder rsx_native_queue_order;
#define RSX_NATIVE_QUEUE_ORDER_ABI 1u
typedef MagRenderVulkanQueueOrderV2 rsx_native_queue_order_v2;
#define RSX_NATIVE_QUEUE_ORDER_V2_ABI 2u
#define RSX_NATIVE_QUEUE_ORDER_EXPIRED (-5)
#ifdef __cplusplus
extern "C" {
#endif
int rsx_vulkan_backend_borrow_owner(rsx_native_owner*);
int rsx_vulkan_backend_borrow_owner_v2(rsx_native_owner_v2*);
int rsx_vulkan_backend_queue_order(rsx_native_queue_order*);
int rsx_vulkan_backend_queue_order_v2(rsx_native_queue_order_v2*);
int rsx_vulkan_backend_owner_shutdown_requested(uint64_t);
int rsx_vulkan_backend_owner_retry_shutdown(uint64_t);
#ifdef __cplusplus
}
#endif
'''

HARNESS = r'''
#include "mag_render_host_bridge.h"
#include "rsx_vulkan_backend.h"
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

static int failures = 0;
#define CHECK(x) do { if (!(x)) { std::printf("failed: %s (line %d)\n", #x, __LINE__); ++failures; } } while (0)
extern "C" uint32_t mag_render_native_abi_version(void) { return 1; }
extern "C" int rsx_vulkan_backend_borrow_owner(rsx_native_owner*) { return -2; }
extern "C" int rsx_vulkan_backend_borrow_owner_v2(rsx_native_owner_v2*) { return -2; }
extern "C" int rsx_vulkan_backend_queue_order(rsx_native_queue_order*) { return -2; }
extern "C" int rsx_vulkan_backend_owner_shutdown_requested(uint64_t) { return 0; }
extern "C" int rsx_vulkan_backend_owner_retry_shutdown(uint64_t) { return 0; }

/* The runtime's version-2 order, as a recording fake. */
static std::vector<std::string> events;
static int v2_status = 0, arm_status = 0, take_status = 0, submit_status = 0;
static uint32_t requested_ms = 0;
static uint64_t life = 41, next_token = 5;
static void (*during_take)() = nullptr;
static const int batch = 1;  // a submit_info: the shim only passes it on
static int v1_reserve(void*, uint64_t, uint64_t*) { events.push_back("v1-reserve"); return 0; }
static int runtime_submit(void*, uint64_t l, uint64_t token, const void* info, void* fence) {
    CHECK(l == life);
    events.push_back(std::string(info ? "submit:" : "abandon:") + std::to_string(token));
    if (info) CHECK(info == &batch && fence == &batch);
    else CHECK(!fence);
    return info ? submit_status : 0;
}
static int runtime_arm(void*, uint64_t l, uint64_t cookie) {
    CHECK(l == life);
    events.push_back("arm:" + std::to_string(cookie));
    return arm_status;
}
static int runtime_take(void*, uint64_t l, uint64_t cookie, uint64_t* token) {
    CHECK(l == life && token);
    events.push_back("take:" + std::to_string(cookie));
    if (during_take) during_take();
    if (take_status) return take_status;
    *token = next_token++;
    return 0;
}
extern "C" int rsx_vulkan_backend_queue_order_v2(rsx_native_queue_order_v2* q) {
    CHECK(q && q->abi_version == RSX_NATIVE_QUEUE_ORDER_V2_ABI && q->struct_size == sizeof *q && !q->reserved);
    requested_ms = q->hold_timeout_ms;
    if (v2_status) return v2_status;
    q->base = MagRenderVulkanQueueOrder{1, sizeof(MagRenderVulkanQueueOrder), life, &events, v1_reserve, runtime_submit};
    q->arm_arrival = runtime_arm;
    q->take_arrival = runtime_take;
    q->stats = nullptr;
    return 0;
}

static MagRenderVulkanQueueOrder order{};
static int adopt() {
    order = MagRenderVulkanQueueOrder{};
    order.abi_version = MAG_RENDER_HOST_QUEUE_ORDER_ABI;
    order.struct_size = sizeof order;
    return mag_render_host_vulkan_queue_order_arrival(&order);
}
static uint64_t reserve() {
    uint64_t name = 0;
    CHECK(order.reserve(order.userdata, order.lifetime, &name) == 0 && name != 0);
    return name;
}
static int submit(uint64_t name, bool with_batch) {
    return order.submit(order.userdata, order.lifetime, name, with_batch ? &batch : nullptr,
                        with_batch ? const_cast<int*>(&batch) : nullptr);
}
static MagRenderArrivalStats stats() {
    MagRenderArrivalStats s{};
    s.abi_version = MAG_RENDER_ARRIVAL_STATS_ABI;
    s.struct_size = sizeof s;
    CHECK(mag_render_frontend_arrival_stats(&s) == 0);
    return s;
}
static bool logged(std::vector<std::string> expected) { return events == expected; }

int main(int argc, char** argv) {
    const std::string scenario = argc > 1 ? argv[1] : "";
    if (scenario == "off") {
        // Without the switch nothing is requested from the runtime and nothing is in use.
        CHECK(adopt() == -2 && requested_ms == 0);
        CHECK(mag_render_frontend_arrival_active() == 0);
        CHECK(mag_render_frontend_arrival_arm(88) == -2 && mag_render_frontend_arrival_take(88) == -2);
        CHECK(mag_render_frontend_arrival_disarm(88) == -2 && events.empty());
        CHECK(stats().active == 0 && stats().adopted == 0);
        MagRenderArrivalStats bad{};
        CHECK(mag_render_frontend_arrival_stats(&bad) == -1);
        MagRenderVulkanQueueOrder wrong{};
        CHECK(mag_render_host_vulkan_queue_order_arrival(&wrong) == -1);
    } else if (scenario == "refused") {
        // A runtime that refuses version 2 leaves the arrival order unused.
        v2_status = -2;
        CHECK(adopt() == -2 && requested_ms == 250);
        CHECK(mag_render_frontend_arrival_active() == 0 && mag_render_frontend_arrival_arm(88) == -2);
    } else if (scenario == "commit") {
        // Reserve names the position (nothing reaches the runtime), arm and take bind the hold the
        // runtime started at the arrival, and submit puts the batch there with that token.
        CHECK(adopt() == 0 && requested_ms == 250);
        CHECK(order.abi_version == MAG_RENDER_HOST_QUEUE_ORDER_ABI && order.struct_size == sizeof order);
        CHECK(order.lifetime == life && order.reserve != v1_reserve && order.submit != runtime_submit);
        CHECK(mag_render_frontend_arrival_active() == 1);
        const uint64_t name = reserve();
        uint64_t second = 0;
        CHECK(order.reserve(order.userdata, order.lifetime, &second) == -4 && second == 0);  // one at a time
        CHECK(events.empty());
        CHECK(mag_render_frontend_arrival_arm(88) == 0 && mag_render_frontend_arrival_take(88) == 0);
        CHECK(mag_render_frontend_arrival_take(89) == -3);  // already bound: left to the runtime
        CHECK(submit(name, true) == 0);
        CHECK(logged({"arm:88", "take:88", "submit:5"}));
        CHECK(submit(name, true) == -3 && events.size() == 3);  // consumed
        const uint64_t next = reserve();
        CHECK(next != name);
        const auto s = stats();
        CHECK(s.adopted == 1 && s.reservations == 2 && s.arms == 1 && s.bound == 1 && s.submitted == 1);
        CHECK(s.take_refused == 1 && s.expired == 0 && s.active == 1 && s.hold_timeout_ms == 250);
    } else if (scenario == "submit-failed") {
        CHECK(adopt() == 0);
        const uint64_t name = reserve();
        CHECK(mag_render_frontend_arrival_arm(88) == 0 && mag_render_frontend_arrival_take(88) == 0);
        submit_status = -4;
        CHECK(submit(name, true) == -4);
        const auto s = stats();
        CHECK(s.expired == 0 && s.submitted == 0 && s.last_status == -4);
    } else if (scenario == "expired") {
        // A hold past its deadline: the runtime refuses the batch, and the native backend sees
        // the expired status, not a device failure.
        CHECK(adopt() == 0);
        const uint64_t name = reserve();
        CHECK(mag_render_frontend_arrival_arm(88) == 0 && mag_render_frontend_arrival_take(88) == 0);
        submit_status = MAG_RENDER_HOST_QUEUE_ORDER_EXPIRED;
        CHECK(submit(name, true) == MAG_RENDER_HOST_QUEUE_ORDER_EXPIRED);
        CHECK(logged({"arm:88", "take:88", "submit:5"}));
        const auto s = stats();
        CHECK(s.expired == 1 && s.submitted == 0 && s.last_status == -5);
    } else if (scenario == "abandon") {
        // A position released unencoded releases its bound hold; one never bound releases nothing.
        CHECK(adopt() == 0);
        uint64_t name = reserve();
        CHECK(mag_render_frontend_arrival_arm(88) == 0 && mag_render_frontend_arrival_take(88) == 0);
        CHECK(submit(name, false) == 0);
        name = reserve();
        CHECK(submit(name, false) == 0);
        CHECK(logged({"arm:88", "take:88", "abandon:5"}));
        CHECK(stats().abandoned == 2);
    } else if (scenario == "unbound") {
        // A batch whose position no arrival placed has no place in the order: refused as
        // expired, and nothing reaches the runtime.
        CHECK(adopt() == 0);
        const uint64_t name = reserve();
        CHECK(submit(name, true) == MAG_RENDER_HOST_QUEUE_ORDER_EXPIRED && events.empty());
        CHECK(stats().unbound == 1);
    } else if (scenario == "take-refused") {
        CHECK(adopt() == 0);
        // No position waiting: the hold is left untaken, for the runtime to abandon.
        CHECK(mag_render_frontend_arrival_take(88) == -3 && events.empty());
        // A hold the runtime did not start: its status, and the position stays unplaced.
        const uint64_t name = reserve();
        take_status = -4;
        CHECK(mag_render_frontend_arrival_take(88) == -4);
        arm_status = -2;
        CHECK(mag_render_frontend_arrival_arm(90) == -2);
        CHECK(submit(name, true) == MAG_RENDER_HOST_QUEUE_ORDER_EXPIRED);
        CHECK(logged({"take:88", "arm:90"}));
        const auto s = stats();
        CHECK(s.take_refused == 2 && s.arm_refused == 1 && s.unbound == 1 && s.last_status == -5);
    } else if (scenario == "lost") {
        // The position is released while the hold is taken: the hold is abandoned at once.
        CHECK(adopt() == 0);
        static uint64_t name = 0;
        name = reserve();
        during_take = [] { CHECK(submit(name, false) == 0); };
        CHECK(mag_render_frontend_arrival_take(88) == -3);
        CHECK(logged({"take:88", "abandon:5"}));
        CHECK(stats().lost == 1 && stats().bound == 0);
    } else if (scenario == "cancelled") {
        // A watch cancelled before it could report is disarmed through take; a hold handed over
        // anyway is abandoned.
        CHECK(adopt() == 0);
        CHECK(mag_render_frontend_arrival_arm(88) == 0);
        take_status = -3;
        CHECK(mag_render_frontend_arrival_disarm(88) == -3);
        take_status = 0;
        CHECK(mag_render_frontend_arrival_disarm(89) == 0);
        CHECK(logged({"arm:88", "take:88", "take:89", "abandon:5"}));
        CHECK(stats().disarmed == 2);
    } else if (scenario == "stale") {
        // Calls of another lifetime, or naming another position, are refused.
        CHECK(adopt() == 0);
        uint64_t name = 0;
        CHECK(order.reserve(order.userdata, order.lifetime + 1, &name) == -3 && name == 0);
        name = reserve();
        CHECK(submit(name + 1, true) == -3);
        CHECK(order.submit(order.userdata, order.lifetime + 1, name, &batch, nullptr) == -3);
        // A new owner lifetime drops the old position; the new one starts clean.
        life = 42;
        CHECK(adopt() == 0 && order.lifetime == 42);
        CHECK(reserve() != 0);
        CHECK(stats().adopted == 2 && events.empty());
    } else {
        std::printf("unknown scenario\n");
        return 2;
    }
    if (!failures) std::printf("ok\n");
    return failures != 0;
}
'''

SCENARIOS = ('off', 'refused', 'commit', 'submit-failed', 'expired', 'abandon', 'unbound', 'take-refused', 'lost', 'cancelled',
             'stale')


@unittest.skipUnless(shutil.which('c++'), 'needs a C++ compiler')
class ArrivalOrderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp_dir = tempfile.TemporaryDirectory(prefix='arrival-order-')
        tmp = Path(cls.tmp_dir.name)
        (tmp / 'rsx_vulkan_backend.h').write_text(RUNTIME_STUB)
        (tmp / 'harness.cpp').write_text(HARNESS)
        flags = ['-std=c++17', '-Wall', '-Wextra', '-Werror', f'-I{tmp}', f'-I{NATIVE}', f'-I{ROOT / "src"}']
        if sys.platform == 'darwin':
            prelude = tmp / 'posix-prelude.h'
            prelude.write_text('#include <cstdint>\n#include <cstddef>\n#include <cstdio>\n#include <cstdlib>\n'
                               '#include <cstring>\n#include <mutex>\n#include <string>\n#include <vector>\n'
                               '#undef __APPLE__\n')
            flags += ['-include', str(prelude)]
        cls.binary = tmp / 'arrival'
        subprocess.run(['c++', *flags, str(ROOT / 'src/mag_render_host_bridge.cpp'), str(tmp / 'harness.cpp'),
                        '-o', str(cls.binary)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp_dir.cleanup()

    def run_scenario(self, name, switch=True):
        env = {key: value for key, value in os.environ.items() if key != 'MAG_RENDER_MAIN_ARRIVAL_COMMIT'}
        if switch:
            env['MAG_RENDER_MAIN_ARRIVAL_COMMIT'] = '1'
        result = subprocess.run([str(self.binary), name], capture_output=True, text=True, timeout=30, env=env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout, 'ok\n')
        return result.stderr

    def test_the_arrival_order_is_off_without_its_switch(self):
        self.assertEqual(self.run_scenario('off', switch=False), '')
        self.assertIn('refused its version-2 queue order: status=-2', self.run_scenario('refused'))

    def test_a_batch_is_submitted_only_with_the_hold_taken_at_its_arrival(self):
        for name in ('commit', 'expired', 'abandon', 'unbound', 'take-refused', 'lost', 'cancelled', 'stale'):
            with self.subTest(scenario=name):
                self.run_scenario(name)

    def test_failed_queue_submission_is_not_counted_as_submitted(self):
        self.run_scenario('submit-failed')

    def test_refusals_are_logged_bounded(self):
        self.assertIn('[mag-render-arrival] hold expired, batch not submitted: count=1 status=-5',
                      self.run_scenario('expired'))
        self.assertIn('[mag-render-arrival] batch without an arrival, not submitted: count=1 status=-5',
                      self.run_scenario('unbound'))


if __name__ == '__main__':
    unittest.main()
