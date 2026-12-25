"""The opt-in native Edge geometry job: synthetic specification vectors for the core, and the
engine shim against a stand-in runtime. No title data; see docs/native-edgegeom.md."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / 'src/native_edgegeom'
FIXTURES = ROOT / 'tests/fixtures'


def compiler():
    return shutil.which('clang++')


def runtime_checkout():
    for candidate in (os.environ.get('MAG_TEST_SDK'), ROOT / 'local/ps3recomp-runtime'):
        if candidate and (Path(candidate) / 'runtime/spu/spu_context.h').is_file():
            return Path(candidate)
    return None


def build(binary, sources, includes, defines=()):
    flags = ['-std=c++20', '-O2', '-Wall', '-Wextra', '-Werror', '-ffp-contract=off', *('-D' + d for d in defines)]
    if sys.platform == 'win32':
        flags += ['-D_CRT_SECURE_NO_WARNINGS']
    else:
        flags += ['-pthread']
    subprocess.run([compiler(), *flags, *('-I' + str(i) for i in includes), *map(str, sources), '-o', str(binary)],
                   check=True, capture_output=True, text=True)


@unittest.skipUnless(compiler(), 'clang++ required')
class NativeEdgeGeomCore(unittest.TestCase):
    def test_specification_vectors(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / ('core.exe' if sys.platform == 'win32' else 'core')
            build(binary, [SOURCES / 'edgegeom_core.cpp', FIXTURES / 'native_edgegeom_core.cpp'], [SOURCES, FIXTURES])
            run = subprocess.run([str(binary)], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn('PASS native edgegeom core', run.stdout)

    def test_game_wind_vectors(self):
        # The group-3 vectors the behaviour crate's binary32 wind also reproduces bit for bit
        # (noninstanced::deform_game_wind), so the two implementations agree on every case.
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / ('wind.exe' if sys.platform == 'win32' else 'wind')
            build(binary, [SOURCES / 'edgegeom_core.cpp', FIXTURES / 'native_edgegeom_wind.cpp'], [SOURCES, FIXTURES])
            run = subprocess.run([str(binary), str(FIXTURES / 'native_edgegeom_wind_vectors.txt')],
                                 capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn('PASS native edgegeom wind vectors (64 cases)', run.stdout)


def build_shim(binary, sdk, defines):
    # Use the actual watch list and its removal barriers with synthetic MFC traffic.
    objects = []
    for source in (sdk / 'runtime/spu/spu_coherency.c', FIXTURES / 'native_edgegeom_vm.c'):
        obj = binary.with_suffix('.' + source.stem + '.o')
        subprocess.run([compiler(), '-x', 'c', '-std=gnu11', '-O2', '-I' + str(sdk / 'include'),
                        '-I' + str(sdk), '-I' + str(sdk / 'runtime'), '-c', str(source), '-o', str(obj)], check=True)
        objects.append(obj)
    stub = [] if (sdk / 'runtime/spu/spurs_native_pm.h').is_file() else [FIXTURES / 'native_pm_stub']
    libs = ['-lwinmm'] if sys.platform == 'win32' and 'MAG_EDGEGEOM_BENCH=1' in defines else []
    build(binary, [ROOT / 'src/mag_extension.cpp', SOURCES / 'edgegeom_core.cpp', SOURCES / 'edgegeom_runtime.cpp',
                   FIXTURES / 'native_edgegeom_shim.cpp', *objects, *libs],
          [ROOT / 'src', SOURCES, FIXTURES, *stub, sdk / 'runtime/spu', sdk / 'runtime', sdk],
          (*defines, 'MAG_EDGEGEOM_TEST_CLOCK=1'))


@unittest.skipUnless(compiler() and runtime_checkout(), 'clang++ and a ps3recomp runtime checkout required')
class NativeEdgeGeomShim(unittest.TestCase):
    def test_integration_contract(self):
        self.check_integration_contract(())

    def test_integration_contract_retail_v212(self):
        # The retail 2.12 engine compiles the same shim with MAG_RETAIL_V212: its own module
        # address, entry and image, and the v1 module refused (and the reverse in a v1 build).
        self.check_integration_contract(('MAG_RETAIL_V212=1',))

    def check_integration_contract(self, defines):
        sdk = runtime_checkout()
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / ('shim.exe' if sys.platform == 'win32' else 'shim')
            build_shim(binary, sdk, defines)
            env = {k: v for k, v in os.environ.items()
                   if not k.startswith('MAG_NATIVE_EDGEGEOM') and k not in ('PS3RECOMP_SPURS_NATIVE_PM', 'SPU_LOCKSTEP', 'MAG_PLAYER_OVERLAY_ROOT')}
            env['PS3RECOMP_COH_VERSIONS'] = '1' if defines else '0'
            off = subprocess.run([str(binary), 'disabled'], capture_output=True, text=True, env=env)
            self.assertEqual(off.returncode, 0, off.stdout + off.stderr)
            self.assertIn('PASS native edgegeom shim disabled', off.stdout)
            self.assertNotIn('native-edgegeom', off.stderr)
            short = dict(env, MAG_NATIVE_EDGEGEOM='1', MAG_NATIVE_EDGEGEOM_RING_WAIT='50ms')
            on = subprocess.run([str(binary)], capture_output=True, text=True, timeout=10,
                                env=short)
            self.assertEqual(on.returncode, 0, on.stdout + on.stderr)
            self.assertIn('PASS native edgegeom shim', on.stdout)
            self.assertNotIn('native SPURS policy modules', on.stderr)
            # PS3RECOMP_SPURS_NATIVE_PM selects the runtime's native policy modules: the job manager
            # then enters jobs from host code, and the same override is offered there.
            npm = subprocess.run([str(binary), 'native-pm'], capture_output=True, text=True,
                                 env=dict(env, MAG_NATIVE_EDGEGEOM='1', PS3RECOMP_SPURS_NATIVE_PM='1'))
            self.assertEqual(npm.returncode, 0, npm.stdout + npm.stderr)
            self.assertIn('PASS native edgegeom shim native-pm', npm.stdout)
            self.assertIn('also offered to native SPURS policy modules', npm.stderr)
            for value in ('0', ''):
                zero = subprocess.run([str(binary)], capture_output=True, text=True,
                                      env=dict(short, PS3RECOMP_SPURS_NATIVE_PM=value))
                self.assertEqual(zero.returncode, 0, zero.stdout + zero.stderr)
                self.assertNotIn('native SPURS policy modules', zero.stderr)
            # The diagnostic forced refusal refuses every invocation, including those that draw
            # nothing and so never reach the ring reservation (a Windows run had 6% handled).
            forced = subprocess.run([str(binary), 'force-refuse'], capture_output=True, text=True,
                                    env=dict(env, MAG_NATIVE_EDGEGEOM='1', MAG_NATIVE_EDGEGEOM_FORCE_REFUSE='1'))
            self.assertEqual(forced.returncode, 0, forced.stdout + forced.stderr)
            self.assertIn('PASS native edgegeom shim force-refuse', forced.stdout)
            for setting in ('wind:2', 'wind:0', 'wind:2junk', 'wind:-2', 'wind:4294967296'):
                case = 'partial' if setting == 'wind:2' else 'no-force'
                sample = subprocess.run([str(binary), case], capture_output=True, text=True,
                                        env=dict(env, MAG_NATIVE_EDGEGEOM='1', MAG_NATIVE_EDGEGEOM_FORCE_REFUSE=setting))
                self.assertEqual(sample.returncode, 0, setting + sample.stdout + sample.stderr)
            stats = dict(env, MAG_NATIVE_EDGEGEOM='1', MAG_NATIVE_EDGEGEOM_STATS='1')
            for mode in (None, 'watch', 'legacy', 'poll', 'invalid'):
                options = dict(stats, MAG_NATIVE_EDGEGEOM_RING_WAIT='1ms')
                if mode:
                    options['MAG_NATIVE_EDGEGEOM_RING_POLICY'] = mode
                policy = subprocess.run([str(binary), 'clock', 'policy'], capture_output=True, text=True,
                                        env=options, timeout=5)
                self.assertEqual(policy.returncode, 0, policy.stdout + policy.stderr)
                # Immediate retries on registration and retargeting. One
                # coalesced wake, a timeout, a stale write, then a new wake.
                parks = [] if mode in ('legacy', 'poll') else ['0', '800000', '600000', '0']
                self.assertEqual(re.findall(r'park_ns=(\d+)', policy.stdout), parks)
                self.assertIn('total_us=600 probes=6 probes_per_wait=6.00', policy.stderr)
            stalls = subprocess.run([str(binary), 'stalls'], capture_output=True, text=True, timeout=8, env=stats)
            self.assertEqual(stalls.returncode, 0, stalls.stdout + stalls.stderr)
            for delay in (60, 200, 1000):
                self.assertIn(f'stall_ms={delay} handled=1', stalls.stdout)
            self.assertNotIn('refused=ring_', stalls.stderr)
            self.assertEqual(stalls.stderr.count('recovered=ring '), 5)
            self.assertEqual(stalls.stderr.count('consumer_moved=yes'), 5)
            self.assertIn('kind=skinned configuration=2', stalls.stderr)
            for hole in ('70000000', '70000100'):
                self.assertIn('refused=configuration group=7 kind=skinned pass=unknown '
                              f'view=0x20110000 hole=0x{hole} ring=0x10000180', stalls.stderr)
            for kind, count, minimum in [('wind', 3, 1000000), ('skinned', 1, 200000), ('index_only', 1, 150000)]:
                row = re.search(rf'kind={kind} ring_wait=recovered max_us=(\d+) bins=[0-9,]+ over_34ms=(\d+)',
                                stalls.stderr)
                self.assertIsNotNone(row, stalls.stderr)
                self.assertGreaterEqual(int(row[1]), minimum)
                self.assertEqual(int(row[2]), count)
            # Warning events must still be visible with stats off and a zero event cap.
            for options in (stats, dict(env, MAG_NATIVE_EDGEGEOM='1', MAG_NATIVE_EDGEGEOM_RING_LOG_LIMIT='0')):
                long = subprocess.run([str(binary), 'long'], capture_output=True, text=True, timeout=5, env=options)
                self.assertEqual(long.returncode, 0, long.stdout + long.stderr)
                self.assertEqual(long.stderr.count('spare_configured='), 1)
                self.assertIn('spare_configured=0 record_zero=1 capacity_bytes=0 remaining_bytes=0', long.stderr)
                warnings = re.findall(r'waiting=ring group=\d+ kind=(\w+) pass=unknown view=0x20110000 '
                                      r'hole=0x70000000 ring=0x10000180 label=0xB00005D0 '
                                      r'wait_us=(\d+) consumer_moved=no', long.stderr)
                self.assertEqual(warnings, [('wind', '2000000')] + [('skinned', str(t * 1000000))
                                                                   for t in (2, 12, 22, 32)])
                if options == stats:
                    self.assertIn('losses_64=1 waits_over_2s=2 wait_warnings=5', long.stderr)
                    self.assertIn('invocations=5 handled=5 refused=0', long.stderr)
                    self.assertIn('total_us=33001000 probes=33001 probes_per_wait=33001.00', long.stderr)
            # A blocked walker can leave the label still even as the worker keeps probing.
            # Pause after 29 s, resume at t=90. Only the next second counts toward the stop.
            notice = Path(tmp) / 'game-notice.txt'
            for case, seconds in [('still', 30), ('move', 59), ('back', 88), ('gap', 89), ('pause', 91),
                                  ('load', 91), ('race', 30), ('host', 0), ('host-fit', 0),
                                  ('recover', 0), ('bounded', 0)]:
                options = dict(env, MAG_NATIVE_EDGEGEOM='1', MAG_NATIVE_EDGEGEOM_RING_LOG_LIMIT='0',
                               MAG_PLAYER_OVERLAY_ROOT=tmp)
                if case in ('race', 'bounded'):
                    options = dict(stats, MAG_PLAYER_OVERLAY_ROOT=tmp)
                if case == 'bounded':
                    options['MAG_NATIVE_EDGEGEOM_RING_WAIT'] = '40s'
                run = subprocess.run([str(binary), 'clock', case], capture_output=True, text=True,
                                     env=options, timeout=5)
                self.assertEqual(run.returncode, 86 if seconds else 0, case + run.stdout + run.stderr)
                self.assertEqual(run.stderr.count('fatal='), int(bool(seconds)), run.stderr)
                self.assertEqual(notice.exists(), bool(seconds))
                if seconds:
                    moved = 'yes' if case in ('move', 'back') else 'no'
                    self.assertRegex(run.stderr, r'utc_ms=\d+ fatal=ring_stalled group=3 kind=wind pass=unknown '
                                     r'view=0x20110000 hole=0x70000000 ring=0x[0-9A-F]{8} label=0xB0000[56][0-9A-F]0 '
                                     rf'wait_us={seconds}000000 consumer_moved={moved} still_us=30000000\n')
                    self.assertNotIn('refused=ring_', run.stderr)
                    self.assertIn('30 seconds', notice.read_text())
                    notice.unlink()
                elif case == 'bounded':
                    self.assertIn('refused=ring_full', run.stderr)
            spare = subprocess.run([str(binary), 'spare'], capture_output=True, text=True, timeout=5, env=stats)
            self.assertEqual(spare.returncode, 0, spare.stdout + spare.stderr)
            self.assertIn('spare_configured=0 record_zero=0 capacity_bytes=0 remaining_bytes=0', spare.stderr)
            self.assertEqual(spare.stderr.count('WARNING unexpected spare_configured=1'), 1)
            self.assertIn('capacity_bytes=256 remaining_bytes=128', spare.stderr)
            self.assertIn('spare_nonempty=5 spare_draws=2 ring_omitted=4', spare.stderr)
            permanent = subprocess.run([str(binary), 'permanent'], capture_output=True, text=True, timeout=6,
                                       env=dict(stats, MAG_NATIVE_EDGEGEOM_RING_WAIT='2s'))
            self.assertEqual(permanent.returncode, 0, permanent.stdout + permanent.stderr)
            self.assertEqual(permanent.stderr.count('spare_configured='), 1)
            self.assertEqual(permanent.stderr.count('refused=ring_full '), 2)
            self.assertEqual(permanent.stderr.count('consumer_moved=no'), 2)
            self.assertEqual(permanent.stderr.count('over_34ms=1'), 2)
            for ring in ('10000180', '10000200'):
                self.assertRegex(permanent.stderr, rf'refused=ring_full .*ring=0x{ring} .*wait_us=2\d{{6}} ')
            for case in ('store', 'shared'):
                wake = subprocess.run([str(binary), case], capture_output=True, text=True, timeout=90, env=stats)
                self.assertEqual(wake.returncode, 0, case + wake.stdout + wake.stderr)
            for options in (stats, dict(env, MAG_NATIVE_EDGEGEOM='1')):
                stop = subprocess.run([str(binary), 'stop'], capture_output=True, text=True, timeout=30, env=options)
                self.assertEqual(stop.returncode, 0, stop.stdout + stop.stderr)
                self.assertEqual('refused=ring_stopped ' in stop.stderr, options == stats)
            waited = subprocess.run([str(binary), 'wait'], capture_output=True, text=True, timeout=10,
                                    env=dict(short, MAG_NATIVE_EDGEGEOM_STATS='1'))
            self.assertEqual(waited.returncode, 0, waited.stdout + waited.stderr)
            self.assertIn('kind=wind ring_recovered=4\n', waited.stderr)
            self.assertIn('kind=wind ring_full=1\n', waited.stderr)
            self.assertIn('kind=index_only ring_full=2\n', waited.stderr)
            # Count only invocations that actually entered the wait. A lost store
            # after recovery can still lead to refusal, distinct from a timeout.
            rows = re.findall(r'kind=(\w+) ring_wait=(\w+) max_us=(\d+) bins=([0-9,]+)', waited.stderr)
            self.assertEqual(len(rows), 4, waited.stderr)
            expected = {('wind', 'recovered'): 4, ('wind', 'refused'): 2,
                        ('index_only', 'recovered'): 2, ('index_only', 'refused'): 2}
            for kind, result, maximum, counts in rows:
                bins = list(map(int, counts.split(',')))
                self.assertEqual(len(bins), 8)
                self.assertEqual(sum(bins), expected.pop((kind, result)))
                peak = int(maximum)
                index = sum(peak >= edge for edge in (100, 1000, 4000, 8000, 16000, 34000, 50000))
                self.assertGreater(bins[index], 0)
                self.assertFalse(any(bins[index + 1:]))
                if (kind, result) == ('wind', 'recovered'):
                    self.assertGreaterEqual(peak, 12000)
                if result == 'refused':
                    self.assertGreaterEqual(peak, 50000)
            self.assertIn('kind=index_only ring_recovered=2\n', waited.stderr)
            self.assertIn('refused=ring_full group=1 kind=index_only', waited.stderr)
            self.assertIn('refused=ring_contention group=3 kind=wind', waited.stderr)
            self.assertRegex(waited.stderr, r'refused=ring_contention .*consumer_moved=yes')
            self.assertIn('kind=wind inputs=1\n', waited.stderr)
            self.assertIn('kind=index_only inputs=1\n', waited.stderr)
            self.assertIn('kind=none service=1\n', waited.stderr)
            self.assertNotIn('utc_ms=', on.stderr)
            for limit, logged_full in ((None, 200), ('0', 0), ('3', 3), ('5000', 201), ('4oops', 200),
                                       ('-1', 200), ('4294967296', 200)):
                option = {'SPU_LOCKSTEP': '1'} if limit is None else {
                    'MAG_NATIVE_EDGEGEOM_RING_WAIT': '0', 'MAG_NATIVE_EDGEGEOM_RING_LOG_LIMIT': limit}
                evidence = subprocess.run([str(binary), 'ring-evidence'], capture_output=True, text=True,
                                          timeout=10, env=dict(stats, **option))
                self.assertEqual(evidence.returncode, 0, evidence.stdout + evidence.stderr)
                self.assertNotIn('ring_wait=', evidence.stderr)
                for reason, logged, total in [('ring_full', logged_full, 201), ('ring_contention', min(1, logged_full), 1)]:
                    pattern = rf'utc_ms=\d{{13}} refused={reason} group=3 kind=wind'
                    self.assertEqual(len(re.findall(pattern, evidence.stderr)), logged)
                    self.assertIn(f'kind=wind {reason}={total}\n', evidence.stderr)
                self.assertIn('invocations=203 handled=1 refused=202', evidence.stderr)
            # without the native job itself nothing is offered, whatever the policy module
            off_npm = subprocess.run([str(binary), 'disabled'], capture_output=True, text=True,
                                     env=dict(env, PS3RECOMP_SPURS_NATIVE_PM='1'))
            self.assertEqual(off_npm.returncode, 0, off_npm.stdout + off_npm.stderr)
            self.assertIn('PASS native edgegeom shim disabled', off_npm.stdout)


class NativeEdgeGeomBuild(unittest.TestCase):
    def test_off_by_default_and_needs_the_lift_step(self):
        module = (ROOT / 'cmake/MagNativeEdgeGeom.cmake').read_text()
        self.assertRegex(module, r'option\(MAG_NATIVE_EDGEGEOM "[^"]*" OFF\)')
        self.assertIn('payload_override_hooks', module)
        self.assertIn('native-edgegeom-sources=', module)
        self.assertIn('target_compile_definitions(${target} PRIVATE MAG_HAS_NATIVE_EDGEGEOM=1)', module)
        self.assertLess(module.index('if(_missing)'), module.index('MAG_HAS_NATIVE_EDGEGEOM=1'))
        top = (ROOT / 'CMakeLists.txt').read_text()
        self.assertEqual(len(re.findall(r'mag_enable_native_edgegeom\(', top)), 1)
        self.assertIn('${MAG_NATIVE_EDGEGEOM_RECEIPT_EXTRA}', top)

    def test_residency_record_is_the_lifted_code_span(self):
        # The shim's identity check expects what the streamed-job lift registers: the module at
        # LS 0x4000 with a span of its lifted code (shorter than the module image), not the
        # image size. A span equal to the image size would hide this mismatch.
        lift = (ROOT / 'tools/wws_job_lift.py').read_text()
        self.assertIn('LOAD_BASE = 0x4000', lift)
        self.assertIn("span = m['code_end'] - LOAD_BASE", lift)
        shim = (SOURCES / 'edgegeom_runtime.cpp').read_text()
        self.assertIn('spu_lifted_lookup(c, kEntry)', shim)
        self.assertNotIn('m.size == kModuleImage', shim)

    def test_no_clock_read_on_fast_path_without_counters(self):
        # A failed refresh can start a deadline. Successful placements still
        # skip all clocks unless statistics are enabled.
        shim = (SOURCES / 'edgegeom_runtime.cpp').read_text()
        self.assertEqual(shim.count('steady_clock::now'), 1)
        body = shim[shim.index('bool run(spu_context* c)'):shim.index('bool payload_override(')]
        self.assertEqual(body.count('retry_ring(wait,'), 2)
        self.assertRegex(body, r'if \(a == Allocation::kFull\) \{\s*if \(retry_ring\(wait,')
        self.assertRegex(body, r'if \(\+\+losses < 64\) continue;[^}]+kRingContention; break; \}\s*if \(retry_ring')
        calls = [m.start() for m in re.finditer(r'clock_ns\(\)', body)]
        self.assertTrue(calls)
        for at in calls:
            self.assertRegex(body[max(0, at - 80):at], r'stats \? $|if \(stats && wait.started\(\)\) \{\s+wait_ns = $')
        self.assertIn('const bool stats = [] {', shim)

    def test_runtime_switch_is_exact(self):
        shim = (SOURCES / 'edgegeom_runtime.cpp').read_text()
        self.assertIn('getenv("MAG_NATIVE_EDGEGEOM")', shim)
        self.assertIn('!std::strcmp(e, "1")', shim)

    def test_native_pm_hook_is_opt_in(self):
        # The native policy-module hook is set only from Register(), after the override registered,
        # and only when PS3RECOMP_SPURS_NATIVE_PM selects native policy modules; it compiles out
        # against a runtime without the seam.
        shim = (SOURCES / 'edgegeom_runtime.cpp').read_text()
        self.assertEqual(shim.count('spurs_native_pm_set_payload_hook('), 1)
        register = shim[shim.index('struct Register {'):]
        self.assertIn('if (native_pm_selected())', register)
        self.assertLess(register.index('if (!enabled) return;'), register.index('spurs_native_pm_set_payload_hook('))
        self.assertIn('__has_include("spurs_native_pm.h")', shim)
        self.assertIn('getenv("PS3RECOMP_SPURS_NATIVE_PM")', shim)


if __name__ == '__main__':
    unittest.main()
