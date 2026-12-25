"""Synthetic, end-ordered ps3_ftrace captures. No game inputs."""
from collections import defaultdict
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tools import retained_world_cost as cost
from tools import retained_pass_cost as counters


CHAIN = ['1 7 0 0 1000 3000', '4 0 0 7 4000 9940', '4 0 0 5 10000 14000',
         '5 0 680 1 9000 15000', '9 0 0 1 1000 1000', '15 0 16211be0 0 5000 7000',
         '15 0 17fbd837 0 10000 11000', '15 0 10274f25 0 11000 13000',
         '15 0 1369dd54 0 13000 14000']


def log_rows(arm, origin=1, ms=32, cap=15, gpu=0, unknown=1, shadow=1, other=1, presents=60, rate=None):
    mask = counters.MASK.get(arm, 0)
    if mask:
        yield f'[rsx pass] ARMED flip=16 mask={mask} base_ns={origin} now_ns={origin+60*10**9} INVALID PICTURE'
    rate = 1000/ms if rate is None else rate
    flip = 128
    for second in range(61, 249):
        while arm != 'off' and 60+flip*ms/1000 <= second:
            for i, name in enumerate(counters.PASSES):
                runs = shadow if name.startswith('Shadow') else other if name == 'Other' else 1
                times = {k: 40 for k in counters.STAGES}
                times['vertex'] = times['bind'] = times['encode'] = cap/15 if name in counters.WORLD else 40
                times['gpu_wait'] = gpu if i == 5 else 0
                ns = ' '.join(f'{k}_ns={round(flip//32*v*1e6)}' for k, v in times.items())
                seen = flip*30 if runs else 0
                ends = flip//32*(unknown if not i else 30)
                yield (f'[rsx pass] flip={flip} samples={flip//32} bad=0 sync=1 losses=0 peak=2 pass={name} runs={int(flip*runs)} '
                       f'progress12={flip} progress20=0 progress36=0 ends={ends} {ns} seen={seen} skipped={seen if mask & (1<<i) else 0} '
                       f'reports=0 mask={mask} base_ns={origin} now_ns={origin+60*10**9+round(flip*ms*1e6)}')
            flip += 128
        yield f'[RSX FPS] display={presents:.2f} guest={presents:.2f} clock=host_present_call window=1 guest_flips={rate:.2f}'
        if second % 2 == 0:
            yield f'[mag] guest frame presented {round(second*presents)} t={second}.0'


def with_loss(lines, flip, recovery, disarmed=0):
    """Model a quarantine, including a possible recovery between reports."""
    announced = recovered = False
    for line in lines:
        if line.startswith('[rsx pass] flip='):
            boundary = int(line.split()[2].split('=')[1])
            if boundary >= flip:
                if not announced:
                    yield (f'[rsx pass] lost synchronization reason=tag-duplicate label=0x480 '
                           f'io=0x10c value=0x10c expected=0x10c pending=2 pass=1 '
                           f'flip={flip} losses=1 disarmed={disarmed}')
                    announced = True
                if boundary >= recovery and not recovered:
                    yield f'[rsx pass] RECOVERED flip={recovery} losses=1'
                    recovered = True
                line = line.replace('losses=0', 'losses=1')
                if boundary < recovery:
                    line = line.replace('sync=1', 'sync=0')
                if boundary-128 < recovery:
                    line = line.replace('bad=0', 'bad=1')
                if disarmed:
                    line = line.replace(f'mask={disarmed}', 'mask=0')
        yield line


class RetainedWorldCost(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.origin = 10000

    def trace(self, name, ms=20, n=32, clock='QPC', extra=(), lost=0, **log):
        path = self.root/name
        events = [f'8 0 0 0 {i*ms*1000} {i*ms*1000}' for i in range(n+1)]
        events.extend([f'7 0 0 0 0 {n*ms*1000}', *extra])
        self.origin += 1
        arm = 'world' if name.startswith('w') else name.replace('_', '-')
        path.with_suffix('.log').write_text('\n'.join(log_rows(arm, self.origin, ms, **log)))
        events = [' '.join(e.split()[:4]+[str(230000000+float(v)) for v in e.split()[4:]]) for e in events]
        path.write_text(f'# ps3_ftrace base_ns={self.origin} start_us=230000000.000 end_us=238000000.000 '
                        f'spans={len(events)} dropped={lost} clock={clock}\n'
                        '# lane 0 test\nT 7 main\n'+'\n'.join(reversed(events))+'\n')
        return path

    def test_full_contrasts_without_linux_chain(self):
        inputs = {name: [self.trace(name, ms)] for name, ms in
                  [('base', 25), ('main', 22), ('depth_main', 19), ('world', 17),
                   ('empty_main', 21), ('off', 20)]}
        result = cost.report(inputs)
        world = result['vs_base']['world']
        self.assertEqual(world['gross_ms'], 8)
        self.assertEqual(world['interval95_ms'], [8, 8])
        self.assertTrue(world['exploratory'])
        self.assertEqual(world['delta_overlapping_ms']['drain_ex_wait'], 8)
        self.assertEqual(world['drain_ex_wait']['interval95_ms'], [8, 8])
        self.assertEqual(world['plus_flush_and_main']['gross_ms'], 25)
        self.assertEqual(result['runs']['base'][0]['routes'], {'unexpected_acquire': 32})
        self.assertEqual(result['runs']['base'][0]['path_ms']['unassigned'], 25)
        self.assertEqual(result['main_to_empty']['gross_ms'], 1)
        self.assertEqual(result['profiling_overhead_pct']['overhead_pct'], 25)

    def test_equal_run_weight_and_uncertainty(self):
        result = cost.report(dict(
            base=[self.trace(f'b{i}', 20, n=40+i) for i in range(3)],
            world=[self.trace(f'w{i}', 18-i, n=32+9*i) for i in range(3)]))
        world = result['vs_base']['world']
        self.assertEqual(world['gross_ms'], 3)
        self.assertEqual(world['per_repeat_ms'], [2, 3, 4])
        self.assertLess(world['interval95_ms'][0], 3)
        self.assertGreater(world['interval95_ms'][1], 3)
        self.assertFalse(world['exploratory'])

    def test_union_wait_overlap_straddling_spans_and_lanes(self):
        _, summary, *_ = cost.capture(self.trace('cross', n=2, extra=[
            '7 0 0 0 19000 30000', '5 0 680 1 18000 22000', '1 7 0 0 0 3000',
            '2 7 0 0 1000 4000', '2 8 0 0 0 40000', '4 0 0 4 0 10000',
            '4 1 0 5 2000 12000', '15 1 16211be0 0 500 10500',
            '15 2 1709b458 0 1000 11000']))
        self.assertEqual(summary['routes'], {'crossing_acquire': 2})
        self.assertEqual(summary['overlapping_ms'], dict(acquire=2, drain_ex_wait=18, main_wait=2,
                                                         main_outside_wait=18, spu_busy=6, spu_flush=5.25))
        self.assertEqual(summary['observed_job_starts']['Shadow'], 1)

    def test_cli_residual_credit_and_adjacency(self):
        # A 60 us gap before W5 selects main at 80 us and FIFO at 40 us.
        events = CHAIN
        base = self.trace('base', 25, 1, 'CLOCK_MONOTONIC', events)
        world = self.trace('world', 20, 1, 'CLOCK_MONOTONIC', events)
        for link, extra in [(40, 0), (80, 4)]:
            output = subprocess.check_output([sys.executable, cost.__file__, '--base', base,
                                              '--world', world, '--link-us', str(link)])
            result = json.loads(output)
            self.assertEqual(result['runs']['world'][0]['modeled_fraction'], 1)
            contrast = result['vs_base']['world']
            self.assertEqual(contrast['gross_ms'], 5)
            self.assertEqual(contrast['plus_flush_and_main']['gross_ms'], 5+extra)

    def test_terminal_chain_and_branch_switch(self):
        by = defaultdict(list)

        def add(kind, s, t, lane=0, a=0, b=0):
            by[kind].append(cost.Event(s, t, lane, a, b))

        add(1, 1, 3, b=0x1A5BFC)
        add(2, 2, 4)
        add(4, 4, 10, b=7)
        add(4, 10, 14, b=5)
        add(5, 9, 15, a=0x680)
        add(7, 0, 16)
        add(9, 1, 1, b=1)
        add(15, 2, 3, lane=1, a=0x1709B458)
        add(15, 5, 7, a=cost.MAIN)
        add(15, 10, 11, a=cost.MID)
        add(15, 11, 13, a=cost.PREP)
        add(15, 13, 14, a=cost.LAST)
        costs, route = cost.path_cost(17, by)
        self.assertEqual(route, 'via_main')
        self.assertEqual(sum(costs.values()), 17)
        self.assertEqual(costs, dict(main_elapsed=1, main_wait=2, spu_flush=3, spu_other=4,
                                     spu_w5=4, drain=1, unassigned=2))
        by[9].clear()
        costs, route = cost.path_cost(17, by)
        self.assertEqual(route, 'via_fifo')
        self.assertEqual(sum(costs.values()), 17)
        self.assertEqual(costs['drain'], 10)
        self.assertEqual(costs['spu_flush'], 0)
        by[4].pop()
        self.assertEqual(cost.path_cost(17, by), ({'unassigned': 17}, 'missing_W5_chain'))

    def test_pass_differences_and_skip_coverage(self):
        lines = list(log_rows('main'))
        base = counters.EngineLog(log_rows('base')).measure('base', 128, 256)
        out = counters.EngineLog(lines).measure('main', 128, 256, base)
        self.assertEqual(out['per_picture']['Main']['fifo_ms'], 40)
        self.assertEqual(out['per_picture']['Main']['skipped'], 30)
        self.assertEqual(out['per_picture']['unassigned']['sampled_ends'], 1)
        self.assertEqual(out['world_cpu_ms'], 15)
        self.assertEqual(out['idle_ms'], 8*40)
        self.assertEqual(out['gpu_wait_ms'], 0)
        for rows in (lines*2, lines+['[rsx pass] lost synchronization'],
                     [r.replace('skipped=7680', 'skipped=7679') for r in lines]):
            with self.assertRaises(ValueError):
                counters.EngineLog(rows).measure('main', 128, 256, base)

    def test_half_shadows_and_unassigned(self):
        def measure(arm, base=None, **kw):
            return counters.EngineLog(log_rows(arm, **kw)).measure(arm, 128, 256, base)
        base = measure('base')
        for arm, ref in [('base', None), ('world', base)]:
            with self.assertRaisesRegex(ValueError, 'Shadow0.*0.500 runs/picture'):
                measure(arm, ref, shadow=.5)
            with self.assertRaisesRegex(ValueError, 'unassigned draws'):
                measure(arm, ref, unknown=20)
        with self.assertRaisesRegex(ValueError, 'Other.*matched base'):
            measure('world', base, other=0)
        measure('world', measure('base', other=0), other=0)
        with self.assertRaisesRegex(ValueError, 'percentage points'):
            measure('world', base, unknown=7)
        with self.assertRaisesRegex(ValueError, 'matched base'):
            measure('world')

    def test_identical_unarmed_traces_and_bad_evidence(self):
        arms = {a: [self.trace(a+str(i)) for i in range(3)] for a in ['base', 'world']}
        path = arms['world'][0].with_suffix('.log')
        source = path.read_text()
        marker, rows = source.split('\n', 1)
        for invalid in ['', marker.replace('mask=62', 'mask=32'),
                        marker.replace('base_ns=10004', 'base_ns=7'),
                        marker.replace('60000010004', '230000010004'),
                        marker.replace('60000010004', '231000010004')]:
            path.write_text(invalid+'\n'+rows)
            with self.assertRaisesRegex(ValueError, 'ARMED mask=62'):
                cost.report(arms)
        path.write_text(marker+'\n'+rows.replace('base_ns=10004', 'base_ns=5'))
        with self.assertRaisesRegex(ValueError, 'base_ns'):
            cost.report(arms)
        path.write_text(marker+'\n'+rows.split('flip=5504')[0].rsplit('[rsx pass]', 1)[0])
        with self.assertRaisesRegex(ValueError, 'bracketing'):
            cost.report(arms)
        path.unlink()
        with self.assertRaisesRegex(ValueError, 'world0.log'):
            cost.report(arms)

    def test_smoke_uses_recovered_window_and_shows_all_rates(self):
        path = self.root/'smoke.log'
        path.write_text('\n'.join(with_loss(log_rows('base'), 92, 245)))
        cmd = [sys.executable, counters.__file__, 'smoke', str(path)]
        smoke = json.loads(subprocess.check_output(cmd))
        self.assertTrue(smoke['usable'])
        self.assertEqual(smoke['runs_per_picture'], dict.fromkeys(counters.WORLD, 1))
        self.assertEqual(smoke['losses'][0]['reason'], 'tag-duplicate')
        self.assertEqual(smoke['progress_markers']['progress12'], 512)
        self.assertEqual(smoke['recoveries'], [dict(flip=245, losses=1)])
        result = subprocess.run(cmd+['128', '512'], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertFalse(json.loads(result.stdout)['usable'])
        # The dirty interval ends at 256. Its cumulative endpoints can
        # still serve as the baseline for a new, clean interval.
        self.assertTrue(counters.read_log(path).smoke(256, 512)['usable'])

    def test_reject_loss_even_when_recovered_between_snapshots(self):
        lines = list(with_loss(log_rows('base'), 150, 166))
        with self.assertRaisesRegex(ValueError, 'tag-duplicate'):
            counters.summarize(lines, 'base', 128, 384)
        # Even if the diagnostic is missing, either independent guard suffices.
        for drop in ('bad=1', 'losses=1'):
            silent = [line.replace(drop, drop[:-1]+'0') for line in lines if 'lost synchronization' not in line]
            with self.assertRaisesRegex(ValueError, 'unusable synchronization'):
                counters.summarize(silent, 'base', 128, 384)
        self.assertTrue(counters.summarize(lines, 'base', 256, 384))

    def test_counted_and_traced_losses_only_invalidate_affected_windows(self):
        timing = (1, 230000000001, 238000000001)
        for flip, window in [(2000, 'counted'), (5450, 'trace')]:
            log = counters.EngineLog(with_loss(log_rows('base'), flip, flip+1))
            with self.assertRaisesRegex(ValueError, 'tag-duplicate'):
                log.traced('base', timing, guest_start=100)
            if window == 'counted':
                self.assertTrue(log.traced('base', timing)['trace'])
            else:
                self.assertTrue(log.measure('base', 1280, 5248))
        for flip in (55, 5800):
            log = counters.EngineLog(with_loss(log_rows('base'), flip, flip+1))
            self.assertTrue(log.traced('base', timing, guest_start=100)['counted'])

    def test_report_refuses_disarmed_world_after_recovery(self):
        arms = dict(base=[self.trace('base')], world=[self.trace('world')])
        path = self.root/'world.log'
        lines = path.read_text().splitlines()
        path.write_text('\n'.join(with_loss(lines, 512, 513, disarmed=62)))
        with self.assertRaisesRegex(ValueError, 'skip disarmed'):
            cost.report(arms)

    def test_guest_windows_and_overhead(self):
        off, base = self.trace('off', 32), self.trace('base', 32)
        args = [sys.executable, cost.__file__, '--control', '100',
                off.with_suffix('.log'), base.with_suffix('.log')]
        result = json.loads(subprocess.check_output(args))
        self.assertEqual(result['base']['pictures'], result['counted']['pictures'])
        self.assertEqual(result['base']['ms'], 32)
        self.assertEqual(result['off']['ms'], 32)
        self.assertAlmostEqual(result['off']['repeat_share'], 1-31.25/60)
        self.assertEqual(result['overhead_pct'], 0)
        self.assertEqual(result['overhead_status'], 'unresolved')
        self.assertAlmostEqual(result['bound_ms'], .32)
        self.assertLess(result['base']['margin_ms'], 1e-8)
        self.assertGreater(result['off']['margin_ms'], 0)
        log = counters.EngineLog(log_rows('base'))
        with self.assertRaisesRegex(ValueError, '100 s'):
            log.guest(180)
        timing = (1, 230000000001, 238000000001)
        ref = log.traced('base', timing, guest_start=100)
        with self.assertRaisesRegex(ValueError, 'settle'):
            counters.EngineLog(log_rows('world')).traced('world', timing, ref, 72)
        with self.assertRaisesRegex(ValueError, 'after the counted'):
            log.traced('base', timing, guest_start=110)

    def test_flip_sources_must_agree_and_have_coverage(self):
        for rate in (0, 24, 36):
            with self.subTest(rate=rate), self.assertRaisesRegex(ValueError, 'guest_flips'):
                counters.EngineLog(log_rows('base', rate=rate)).guest(100)
        for arm in ('base', 'off'):
            lines = [r for r in log_rows(arm) if 'RSX FPS' not in r]
            with self.assertRaisesRegex(ValueError, 'coverage'):
                counters.EngineLog(lines).guest(100)
        no_clock = [r.split(' base_ns=')[0]+' base_ns=0 now_ns=0' if 'flip=' in r else r
                    for r in log_rows('base')]
        b = counters.EngineLog(no_clock).guest(100)
        self.assertEqual(b['source'], 'pass_flips_session_bracket')
        self.assertLess(abs(b['ms']-32), b['margin_ms'])
        with self.assertRaisesRegex(ValueError, 'disagree'):
            counters.EngineLog(r.replace('guest_flips=31.25', 'guest_flips=20.00')
                               for r in no_clock).guest(100)

    def test_off_rate_weighting_and_control_noise(self):
        # One 2 s interval at 20 Hz among 1 s intervals at 40 Hz.
        rows = [r for r in log_rows('off', ms=25)]
        ix = [i for i, r in enumerate(rows) if 'RSX FPS' in r]
        rows[ix[60]] = rows[ix[60]].replace('guest_flips=40.00', 'guest_flips=20.00')
        del rows[ix[59]]
        run = counters.EngineLog(rows).guest(100)
        exact = 1000*119/(117*40+2*20)
        self.assertLess(abs(run['ms']-exact), run['margin_ms'])
        off, base = self.root/'off.log', self.root/'base.log'
        off.write_text('\n'.join(log_rows('off', ms=32)))
        base.write_text('\n'.join(log_rows('base', ms=33)))
        control = cost.control_pair(100, off, base)
        self.assertEqual(control['overhead_status'], 'unresolved')
        self.assertGreater(control['bound_ms'], 1)
        self.assertAlmostEqual(control['overhead_pct'], 3.125)

    def test_gate_stresses_gpu_mlaa_cap_routes_and_upstream(self):
        def full(name, ms):
            n = 8000//ms
            events = []
            for i in range(n):
                for row in CHAIN:
                    fields = row.split()
                    events.append(' '.join(fields[:4]+[str(int(t)+i*ms*1000) for t in fields[4:]]))
            return self.trace(name, ms, n, extra=events)
        arms = {a: [full(a+str(i), ms) for i in range(3)] for a, ms in [('base', 32), ('world', 20)]}
        control = cost.control_pair(100, self.trace('off', 32).with_suffix('.log'),
                                    self.trace('control_b', 32).with_suffix('.log'))
        result = cost.report(arms, control=control)
        self.assertEqual(result['gate']['status'], 'go')
        self.assertAlmostEqual(result['gate']['guest_deltas_ms'][0], 12)
        # Identical presentation rates would give the old gate 0 ms and
        # hold. New pictures accelerate by 12 ms, flipping hold to go.
        rates = result['rates']
        self.assertEqual(set(rates), {'O', 'B0', 'B1', 'B2', 'B3', 'W1', 'W2', 'W3'})
        self.assertEqual(rates['B1']['presented_fps'], rates['W1']['presented_fps'])
        self.assertGreater(rates['B1']['repeat_share'], rates['W1']['repeat_share'])
        self.assertEqual(rates['B1']['ms']-rates['W1']['ms'], 12)
        self.assertAlmostEqual(result['gate']['stressed_lower_ms'], 11.68)
        self.assertAlmostEqual(result['gate']['optimistic_upper_ms'], 16.32)
        contrast = result['vs_base']['world']
        runs = [result['runs'][a] for a in ('base', 'world')]

        def gate():
            return cost.decision(*runs, contrast, control)['status']

        # Conversely a host-only gain can masquerade as corroboration
        # for an optimistic short trace. Keep the path/trace fixed and
        # substitute slower W counted windows with more presentations.
        for run in runs[0]:
            run['passes']['guest'] = counters.EngineLog(log_rows('base', ms=32, presents=40)).guest(100)
        for run in runs[1]:
            run['passes']['guest'] = counters.EngineLog(log_rows('world', ms=26, presents=80)).guest(100)
        self.assertGreater(1000/40-1000/80, 8)
        self.assertEqual(gate(), 'hold')  # only 6 ms on new pictures
        for run in runs[1]:
            run['passes']['guest'] = counters.EngineLog(log_rows('world', ms=20)).guest(100)
        self.assertEqual(gate(), 'go')
        base = runs[0][0]
        control['bound_ms'] = 4.1
        self.assertEqual(gate(), 'hold')
        control['bound_ms'] = .32
        base['passes']['counted']['world_cpu_ms'] = 7
        self.assertEqual(gate(), 'hold')
        base['passes']['counted']['world_cpu_ms'] = 15
        base['passes']['counted']['gpu_wait_ms'] = 3
        base['path_ms']['spu_w5'] += 2
        self.assertEqual(gate(), 'hold')
        contrast['interval95_ms'] = [3, 3]
        for r in runs[0]:
            r['passes']['guest']['ms'] = 23
        self.assertEqual(gate(), 'hold')  # optimistic trace still high
        contrast['plus_flush_and_main']['interval95_ms'] = [7, 7]
        self.assertEqual(gate(), 'stop')
        control['bound_ms'] = 1.1
        self.assertEqual(gate(), 'hold')
        control['bound_ms'] = .32
        base['modeled_fraction'] = .94
        self.assertEqual(gate(), 'hold')
        # Verify the optimistic stop with full traces, including the 4 ms
        # main/flush residual. A 5 ms gross delta still leaves a 9 ms case.
        for ms, expected in [(25, 'hold'), (23, 'stop')]:
            arms['base'] = [full('base'+str(i), ms) for i in range(3)]
            self.assertEqual(cost.report(arms, control=control)['gate']['status'], expected)

    def test_reject_bad_captures(self):
        cases = [self.trace('dropped', lost=1), self.trace('timeout', extra=['6 0 0 0 1 2']),
                 self.trace('short', n=0), self.trace('clock', clock='unverified'),
                 self.trace('duplicate', extra=['8 0 0 0 0 0']),
                 self.trace('reverse', extra=['4 0 0 0 10 9']),
                 self.trace('nan', extra=['7 0 0 0 nan 5'])]
        truncated = self.trace('truncated')
        truncated.write_text(truncated.read_text().rsplit('\n', 2)[0])
        for path in cases+[truncated]:
            with self.subTest(path.name), self.assertRaises(ValueError):
                cost.capture(path)

    def test_reject_unpaired_or_mixed_clocks(self):
        base = self.trace('base')
        linux = self.trace('linux', clock='CLOCK_MONOTONIC')
        for group in [[linux], [base], [linux, base]]:
            with self.assertRaises(ValueError):
                cost.report(dict(base=[base], main=group))


if __name__ == '__main__':
    unittest.main()
