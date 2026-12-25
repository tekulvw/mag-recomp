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


class RetainedWorldCost(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def trace(self, name, ms=20, n=32, clock='QPC', extra=(), lost=0):
        path = self.root/name
        events = [f'8 0 0 0 {i*ms*1000} {i*ms*1000}' for i in range(n+1)]
        events.extend([f'7 0 0 0 0 {n*ms*1000}', *extra])
        path.write_text(f'# ps3_ftrace spans={len(events)} dropped={lost} clock={clock}\n'
                        '# lane 0 test\nT 7 main\n'+'\n'.join(reversed(events))+'\n')
        return path

    def test_full_contrasts_without_linux_chain(self):
        inputs = {name: [self.trace(name, ms)] for name, ms in
                  [('base', 25), ('main', 22), ('depth_main', 19), ('world', 17),
                   ('empty_main', 21), ('off', 20)]}
        result = cost.report(inputs)
        world = result['vs_base']['world']
        self.assertEqual(world['removable_ms'], 8)
        self.assertEqual(world['interval95_ms'], [8, 8])
        self.assertTrue(world['exploratory'])
        self.assertEqual(world['delta_overlapping_ms']['drain_ex_wait'], 8)
        self.assertEqual(world['drain_ex_wait']['interval95_ms'], [8, 8])
        self.assertEqual(world['plus_flush_and_main']['removable_ms'], 8)
        self.assertEqual(result['runs']['base'][0]['routes'], {'unexpected_acquire': 32})
        self.assertEqual(result['runs']['base'][0]['path_ms']['unassigned'], 25)
        self.assertEqual(result['main_to_empty']['removable_ms'], 1)
        self.assertEqual(result['profiling_overhead_pct']['overhead_pct'], 25)

    def test_equal_run_weight_and_uncertainty(self):
        result = cost.report(dict(
            base=[self.trace(f'b{i}', 20, n=40+i) for i in range(3)],
            world=[self.trace(f'w{i}', 18-i, n=32+9*i) for i in range(3)]))
        world = result['vs_base']['world']
        self.assertEqual(world['removable_ms'], 3)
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
        events = ['1 7 0 0 1000 3000', '4 0 0 7 4000 9940', '4 0 0 5 10000 14000',
                  '5 0 680 1 9000 15000', '9 0 0 1 1000 1000', '15 0 16211be0 0 5000 7000',
                  '15 0 17fbd837 0 10000 11000', '15 0 10274f25 0 11000 13000',
                  '15 0 1369dd54 0 13000 14000']
        base = self.trace('base', 25, 1, 'CLOCK_MONOTONIC', events)
        world = self.trace('world', 20, 1, 'CLOCK_MONOTONIC', events)
        for link, extra in [(40, 0), (80, 4)]:
            output = subprocess.check_output([sys.executable, cost.__file__, '--base', base,
                                              '--world', world, '--link-us', str(link)])
            result = json.loads(output)
            self.assertEqual(result['runs']['world'][0]['modeled_fraction'], 1)
            contrast = result['vs_base']['world']
            self.assertEqual(contrast['removable_ms'], 5)
            self.assertEqual(contrast['plus_flush_and_main']['removable_ms'], 5+extra)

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
        lines = []
        for f in (128, 256):
            for i, name in enumerate(counters.PASSES):
                ns = ' '.join(f'{k}_ns={f//32*500000}' for k in counters.STAGES)
                lines.append(f'[rsx pass] flip={f} samples={f//32} bad=0 pass={name} runs={f} '
                             f'ends={f//32} {ns} seen={f} skipped={f if i==5 else 0} reports=0 mask=32')
        out = counters.summarize(lines, 'main', 128, 256)['per_picture']
        self.assertEqual(out['Main']['fifo_ms'], .5)
        self.assertEqual(out['Main']['skipped'], 1)
        self.assertEqual(out['unassigned']['sampled_ends'], 1)
        for rows in (lines*2, lines+['[rsx pass] lost synchronization'],
                     [r.replace('skipped=256', 'skipped=255') for r in lines]):
            with self.assertRaises(ValueError):
                counters.summarize(rows, 'main', 128, 256)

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
