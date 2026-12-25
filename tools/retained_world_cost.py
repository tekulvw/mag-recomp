#!/usr/bin/env python3
"""Compare matched retail 2.12 ps3_ftrace captures in ms per FIFO picture.

Each arm takes one file per repeat in the same order. Positive savings mean a
shorter flip interval. Scheduling changes can affect this contrast. The
exclusive path breakdown is a timing hypothesis, never an extra saving.
"""
import argparse
import bisect
from collections import Counter, defaultdict, namedtuple
from decimal import Decimal, InvalidOperation
import json
import math
from pathlib import Path
import random
import statistics
import struct

if __package__:
    from . import retained_pass_cost as passes
else:
    import retained_pass_cost as passes

# v212_spu_prepare.assign_image_ids applied to the identities in
# docs/render-frontend/behavior/material-flush-job-v212.md.
MAIN = 0x16211BE0
FLUSH = {MAIN: 'Main', 0x1404FB6E: 'DepthNormal', 0x1709B458: 'Shadow', 0x15A19B87: 'Other'}
# Timing matches from the Linux critical.py study. No world attribution.
PREP, MID, LAST = 0x10274F25, 0x17FBD837, 0x1369DD54
FORK, JOIN = 0x10814B93, 0x1F44EB30
POLL_MATCH = {0x541F84: (JOIN,), 0x47F04: (JOIN,),
              0x1A5BFC: (FORK, 0x1DE7743F, 0x1709B458)}
PATH = ('drain', 'main_elapsed', 'main_wait', 'spu_flush', 'spu_w5', 'spu_other', 'unassigned')
Event = namedtuple('Event', 's t lane a b')
PACK = struct.Struct('<ddIIII')
BLOCK = 16
mean = statistics.fmean


def trace_time(meta):
    try:
        origin = int(meta[b'base_ns'])
        start, end = (origin + int(Decimal(meta[key].decode())*1000)
                      for key in (b'start_us', b'end_us'))
    except (KeyError, InvalidOperation, OverflowError, ValueError) as error:
        raise ValueError('need trace base_ns, start_us and end_us') from error
    if not 0 < origin <= start < end:
        raise ValueError('invalid trace window')
    return origin, start, end


def pictures(path):
    """Index complete kind-8 intervals before reading end-ordered, overlapping spans."""
    flips = []
    tids = set()
    count = 0
    with path.open('rb') as src:
        header = next(src, b'').split()
        meta = dict(word.split(b'=', 1) for word in header if b'=' in word)
        if header[:2] != [b'#', b'ps3_ftrace'] or meta.get(b'dropped') != b'0':
            raise ValueError('need a zero-drop ps3_ftrace')
        if meta.get(b'clock') not in (b'CLOCK_MONOTONIC', b'QPC'):
            raise ValueError('unsupported clock')
        origin, start, end = trace_time(meta)
        for line in src:
            if line.startswith(b'T '):
                if line.split()[2:] == [b'main']:
                    tids.add(int(line.split()[1]))
            elif line[:1].isdigit():
                count += 1
                if line.startswith(b'8 '):
                    flips.append(float(line.split()[4]))
                if line.startswith(b'6 '):
                    raise ValueError('acquire gave up')
            elif line.strip() and not line.startswith(b'#'):
                raise ValueError('invalid trace row')
        if count != int(meta.get(b'spans', -1)) or len(flips) < 2 or len(tids) != 1:
            raise ValueError('span count mismatch, insufficient flips or ambiguous main thread')
        flips.sort()
        if any(b <= a for a, b in zip(flips, flips[1:])):
            raise ValueError('duplicate flip')
        if flips[0] < (start-origin)/1000 or flips[-1] > (end-origin)/1000:
            raise ValueError('flip outside trace window')
        buckets = [bytearray() for _ in flips[1:]]
        src.seek(0)
        for line in src:
            if not line[:1].isdigit():
                continue
            kind, who, a, b, s, t = line.split()
            kind, who, s, t = int(kind), int(who), float(s), float(t)
            if not (0 <= s <= t and math.isfinite(t)) or (kind == 8 and s != t):
                raise ValueError('invalid timestamp')
            if kind not in (1, 2, 4, 5, 7, 9, 15) or (kind in (1, 2) and who not in tids):
                continue
            i = max(0, bisect.bisect_right(flips, s) - 1)
            while i < len(buckets) and s < flips[i+1] and (t > flips[i] or s == flips[i]):
                buckets[i].extend(PACK.pack((s-flips[i])/1000, (t-flips[i])/1000,
                                            kind, who, int(a, 16), int(b, 16)))
                i += 1
    for i, data in enumerate(buckets):
        by = defaultdict(list)
        for s, t, kind, who, a, b in PACK.iter_unpack(data):
            by[kind].append(Event(s, t, who, a, b))
        for events in by.values():
            events.sort()
        yield meta[b'clock'].decode(), (flips[i+1]-flips[i])/1000, by, (origin, start, end)
        buckets[i] = None


def merged(events, low, high):
    """Union sorted spans clipped at both ends."""
    for event in events:
        start, end = max(low, event.s), min(high, event.t)
        if end > start:
            yield start, end, event
            low = end


def duration(events, high):
    return sum(b-a for a, b, _ in merged(events, 0, high))


def latest(events, bound):
    return max((e for e in events if e.t <= bound), key=lambda e: e.t, default=None)


def path_cost(ms, by, link=.080):
    """Walk backward from the flip, spending each instant on at most one branch.

    The acquire is a join. Follow the candidate producer chain instead of
    charging both it and the overlapping stall. Long gaps stay unexplained.
    """
    costs = Counter()

    def unknown(reason):
        return Counter(unassigned=ms), reason

    if len(by[5]) != 1 or by[5][0].a != 0x680:
        return unknown('unexpected_acquire')
    start, matched = by[5][0][:2]
    if not 0 <= start < matched <= ms:
        return unknown('crossing_acquire')
    busy = [r for r in by[4] if r.lane < 5]
    jobs = [r for r in by[15] if r.lane < 5]
    launch = next((r.s for r in busy if r.b == 7), None)
    if launch is None:
        return unknown('no_W7')
    work5 = [r for r in busy if r.b == 5]

    def in_policy(job):
        return any(r.lane == job.lane and r.s <= job.s+.00001 and r.t >= job.t-.00001
                   for r in work5)

    # Timing evidence for W5 on lanes 0..4. Do not silently transfer the
    # interpretation to captures without this policy and endpoint pattern.
    tail = []
    bound = matched
    for image in (LAST, PREP, MID, PREP):
        job = latest((r for r in jobs if r.a == image), bound)
        if not job or not in_policy(job) or (len(tail) == 3 and bound-job.t > min(.05, link)):
            break
        tail.append(job)
        bound = job.s + .00001
    if len(tail) < 3 or tail[2].s < start-1 or tail[0].t <= start:
        return unknown('missing_W5_chain')

    cursor = ms

    def take(until, category='unassigned'):
        nonlocal cursor
        until = max(0., min(cursor, until))
        costs[category] += cursor-until
        cursor = until

    def graphics(low):
        for a, b, _ in reversed(list(merged(by[7], low, cursor))):
            take(b)
            take(a, 'drain')
        take(low)

    graphics(matched)
    for job in tail:
        take(job.t)
        take(job.s, 'spu_w5')

    # A worker still occupied after the FIFO stalls can expose the earlier
    # main launch. Without the request -> W7 -> acquire order use the FIFO.
    predecessors = []
    edge = cursor
    for run in reversed(busy):
        if run.lane != tail[-1].lane or run.s >= edge or run.s < launch-.8:
            continue
        if run.b not in (4, 5, 6, 7, 8) or edge-run.t > link:
            break
        predecessors.append(run)
        edge = run.s
    via_main = (any(r.b in (6, 7, 8) and r.t > start for r in predecessors)
                and any(r.b in (7, 8) for r in predecessors)
                and any(r.b == 1 and 0 <= r.s < launch < start for r in by[9]))
    floor = launch if via_main else start
    for run in predecessors:
        if cursor <= floor or run.t <= floor:
            break
        take(run.t)
        low = max(floor, run.s)
        for job in reversed(jobs):
            if job.lane == run.lane and low <= job.s < cursor and job.t <= run.t+.00001:
                take(job.t, 'spu_other')
                take(job.s, 'spu_flush' if job.a in FLUSH else 'spu_other')
        take(low, 'spu_other')
    take(floor)

    if via_main:
        # As in critical.py, return to graphics only at a W4 launch beside
        # a drain end followed by the observed fork job before the Main job.
        release = 0.
        first_main = next((r.s for r in jobs if r.a == MAIN and r.s >= 0), launch)
        for job in jobs:
            if job.a == FORK and 0 <= job.s <= min(first_main, cursor):
                w4 = latest((r for r in busy if r.b == 4), job.s)
                if w4 and job.s-w4.t < link and any(abs(r.t-w4.s) < .1 for r in by[7]):
                    release = max(release, w4.s)
        waits = sorted(by[1] + by[2])
        for a, b, r in reversed(list(merged(waits, release, cursor))):
            take(b, 'main_elapsed')
            candidates = POLL_MATCH.get(r.b, ())
            job = latest((j for j in jobs if j.a in candidates), b)
            if job and job.t > a and b-job.t <= link:
                take(job.t)
                take(max(a, job.s), 'spu_flush' if job.a in FLUSH else 'spu_other')
            take(a, 'main_wait')
        take(release, 'main_elapsed')
    graphics(0.)
    return costs, 'via_main' if via_main else 'via_fifo'


def capture(path, link_us=80):
    rows = []
    routes = Counter()
    observed = Counter()
    for clock, ms, by, timing in pictures(path):
        costs, route = path_cost(ms, by, link_us/1000)
        routes[route] += 1
        observed.update(FLUSH[r.a] for r in by[15] if r.a in FLUSH and r.s >= 0)
        # Union(drain, acquire) minus acquire also removes retries that
        # straddle the satisfied read. These columns overlap the path.
        wait = duration(by[5], ms)
        main_wait = duration(sorted(by[1]+by[2]), ms)
        raw = dict(drain_ex_wait=duration(sorted(by[7]+by[5]), ms)-wait,
                   acquire=wait, main_wait=main_wait, main_outside_wait=ms-main_wait,
                   spu_busy=duration(by[4], ms),
                   spu_flush=duration([r for r in by[15] if r.a in FLUSH], ms))
        rows.append((ms, costs, raw))
    if not any(raw['drain_ex_wait'] for _, _, raw in rows):
        raise ValueError('missing drain activity')
    times = [ms for ms, _, _ in rows]
    # For a stop test even an unmodeled picture could disappear entirely.
    extra = [0 if costs['unassigned'] == ms else ms-costs['main_elapsed']-costs['spu_flush']
             for ms, costs, _ in rows]
    summary = dict(file=path.name, trace_window_ns=timing, span_ms=sum(times),
                   pictures=len(rows), mean_ms=mean(times), upstream_ceiling_ms=mean(times)-mean(extra),
                   p95_ms=sorted(times)[math.ceil(.95*len(rows))-1], pps=1000/mean(times),
                   routes=dict(routes), modeled_fraction=(routes['via_main']+routes['via_fifo'])/len(rows),
                   observed_job_starts={name: observed[name] for name in FLUSH.values()},
                   path_ms={k: mean(c[k] for _, c, _ in rows) for k in PATH},
                   overlapping_ms={k: mean(r[k] for _, _, r in rows) for k in rows[0][2]})
    return clock, summary, times, extra, [r['drain_ex_wait'] for _, _, r in rows]


def block_sampler(values):
    # Circular moving blocks retain short-range autocorrelation. Last block
    # can be partial so unequal trace lengths have no effect on run weights.
    n = len(values)
    width = min(BLOCK, max(1, n//2))
    full, partial = divmod(n, width)
    sums = [0.]
    for value in values + values[:width]:
        sums.append(sums[-1]+value)

    def sample(rng):
        indices = rng.choices(range(n), k=full+1)
        total = sum(sums[i+width]-sums[i] for i in indices[:-1])
        i = indices[-1]
        return (total+sums[i+partial]-sums[i])/n

    return sample


def compare(control, treatment, optimistic=False, percent=False, drain=False):
    # Pair by repeat, never by frame index. Runs, then contiguous blocks
    # independently within each capture. No IID assumption about pictures.
    column = 4 if drain else 2
    pairs = [(a[column], b[3 if optimistic else column]) for a, b in zip(control, treatment)]
    samplers = [(block_sampler(a), block_sampler(b)) for a, b in pairs]
    rng = random.Random(212)

    def effect(a, b):
        return 100*(a/b-1) if percent else a-b

    points = [effect(mean(a), mean(b)) for a, b in pairs]
    draws = sorted(mean(effect(a(rng), b(rng)) for a, b in rng.choices(samplers, k=len(pairs)))
                   for _ in range(2000))
    units = 'pct' if percent else 'ms'
    return {('overhead_pct' if percent else 'gross_ms'): mean(points),
            'per_repeat_'+units: points, 'interval95_'+units: [draws[49], draws[1949]],
            'exploratory': len(pairs) < 3 or any(min(len(a), len(b)) < 2*BLOCK for a, b in pairs)}


def control_pair(start, off, base):
    off, base = passes.read_log(off), passes.read_log(base)
    if off.snapshots or off.armed or base.armed or not base.snapshots:
        raise ValueError('need an uninstrumented O and an unarmed B control')
    o, b = off.guest(start), base.guest(start)
    measured = base.measure('base', b['first_flip'], b['last_flip'])
    # One pair cannot identify run-to-run noise or certify 1%. Stress
    # the gate with the full observed control spread, allowing each arm
    # to vary as much as its contiguous quarter rates and clock bounds.
    # This sensitivity budget is not a confidence limit on true overhead.
    limits = []
    for run in (o, b):
        for rate in run['quarter_hz'] + [run['guest_flips_hz']]:
            center = run['ms'] * run['guest_flips_hz']/rate
            limits.extend((center-run['margin_ms'], center+run['margin_ms']))
    spread = max(limits)-min(limits)
    bound = max(.01*o['ms'], spread)
    return dict(start_s=start, off=o, base=b, counted=measured,
                overhead_pct=100*(b['ms']/o['ms']-1), overhead_status='unresolved',
                observed_spread_ms=spread, bound_ms=bound, bound_pct=100*bound/o['ms'],
                note='Single O/B0 pair. Sensitivity allowance uses the control spread with a 1% floor.')


def rate_summary(run):
    return {key: run[key] for key in ('ms', 'new_fps', 'presented_fps', 'repeat_share', 'source')}


def decision(bases, worlds, contrast, control):
    coverage = min(r['modeled_fraction'] for r in bases+worlds)
    result = dict(status='hold', min_route_fraction=coverage)
    if control is None:
        return dict(result, reason='need --control and counted guest windows')
    caps, guest, discounts, upper = [], [], [], []
    for b, w in zip(bases, worlds):
        bc, wc = b['passes'], w['passes']
        caps.append(bc['counted']['world_cpu_ms'])
        # A positive GPU or MLAA delta might be entirely incidental. These
        # are conservative stresses on go, never added to the path totals.
        gpu = max(0, bc['counted']['gpu_wait_ms']-wc['counted']['gpu_wait_ms'])
        mlaa = max(0, b['path_ms']['spu_w5']-w['path_ms']['spu_w5'])
        discounts.append(gpu+mlaa)
        delta = bc['guest']['ms']-wc['guest']['ms']
        error = bc['guest']['margin_ms']+wc['guest']['margin_ms']
        guest.append((delta, error))
        upper.append(delta+error+w['upstream_ceiling_ms'])
    # B and W both instrument the FIFO. Allow the entire budget to
    # affect one member and none of the other, in either direction.
    overhead = control['bound_ms']
    low = contrast['interval95_ms'][0]
    lower = min(low, min(d-e for d, e in guest))-max(discounts)-overhead
    optimistic = max(max(upper), contrast['plus_flush_and_main']['interval95_ms'][1])+overhead
    cap_floor = min(caps)-overhead
    result.update(base_caps_ms=caps, guest_deltas_ms=[d for d, _ in guest],
                  overhead_bound_ms=overhead, stressed_cap_ms=cap_floor,
                  gpu_mlaa_discounts_ms=discounts, stressed_lower_ms=lower,
                  optimistic_upper_ms=optimistic)
    if contrast['exploratory'] or min(r['span_ms'] for r in bases+worlds) < 7000:
        return dict(result, reason='need three full matched repeats with at least 7 s of flips each')
    if coverage < .95:
        return dict(result, reason='less than 95% modeled routes')
    if lower >= 8 and cap_floor >= 8:
        return dict(result, status='go', reason='new-picture, trace and world CPU bounds clear 8 ms')
    if optimistic < 8:
        return dict(result, status='stop', reason='optimistic upper including upstream below 8 ms')
    return dict(result, reason='threshold unresolved')


def report(arms, link_us=80, control=None):
    seen = set()
    clocks = set()
    runs = defaultdict(list)
    origins = set()
    for name in sorted(arms, key=lambda k: k != 'base'):
        paths = arms[name]
        if len(paths) != len(arms['base']):
            raise ValueError('use equal repeat counts in matched order')
        for path in paths:
            if path.resolve() in seen:
                raise ValueError('trace reused across arms or repeats')
            seen.add(path.resolve())
            try:
                run = capture(path, link_us)
                if name.replace('_', '-') in passes.MASK:
                    timing = run[1]['trace_window_ns']
                    if timing[0] in origins:
                        raise ValueError('reused trace clock origin')
                    origins.add(timing[0])
                    log = passes.read_log(path.with_suffix('.log'))
                    base = runs['base'][len(runs[name])][1]['passes'] if name != 'base' else None
                    run[1]['passes'] = log.traced(name.replace('_', '-'), timing, base,
                                                  control and control['start_s'])
            except (ValueError, KeyError, OSError, IndexError, struct.error) as exc:
                raise ValueError(f'{path.name}: {exc}') from exc
            runs[name].append(run)
            clocks.add(run[0])
    if len(clocks) != 1:
        raise ValueError('compare one clock and host at a time')
    results = dict(clock=clocks.pop(), link_us=link_us, control=control,
                   runs={k: [run[1] for run in group] for k, group in runs.items()},
                   vs_base={}, notes=[
                       'FIFO flip interval savings include scheduling changes and omit replacement costs.',
                       '95% paired-run and circular block bootstrap (up to 16 pictures) excludes scene drift.',
                       'Path inferred. Main includes preemption. W5 tail at acquire 0x680 is MLAA-associated.',
                       'plus_flush_and_main also erases residual modeled SPU flush and all main elapsed.',
                       'Optimistic case also erases entire W intervals with missing routes.',
                       'Gross savings include GPU and MLAA changes. Check the gate across link tolerances.'])
    if control:
        rates = results['rates'] = {'O': rate_summary(control['off']), 'B0': rate_summary(control['base'])}
        for name, group in results['runs'].items():
            prefix = {'base': 'B', 'world': 'W'}.get(name, name)
            for i, run in enumerate(group, 1):
                if 'passes' in run:
                    rates[f'{prefix}{i}'] = rate_summary(run['passes']['guest'])
    for name, group in runs.items():
        if name in ('base', 'off'):
            continue
        contrast = compare(runs['base'], group)
        contrast['drain_ex_wait'] = compare(runs['base'], group, drain=True)
        for category in ('path_ms', 'overlapping_ms'):
            contrast['delta_'+category] = {
                k: mean(a[1][category][k]-b[1][category][k] for a, b in zip(runs['base'], group))
                for k in group[0][1][category]}
        if name == 'world':
            scenario = compare(runs['base'], group, optimistic=True)
            if any(run[1]['modeled_fraction'] < .95 for run in runs['base']+group):
                scenario['exploratory'] = True
            contrast['plus_flush_and_main'] = scenario
            results['gate'] = decision(results['runs']['base'], results['runs']['world'], contrast, control)
        results['vs_base'][name] = contrast
    if 'main' in runs and 'empty_main' in runs:
        results['main_to_empty'] = compare(runs['main'], runs['empty_main'])
    if 'off' in runs:
        results['profiling_overhead_pct'] = compare(runs['base'], runs['off'], percent=True)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--link-us', type=int, choices=(40, 80, 160), default=80,
                        help='lane and poll adjacency for path sensitivity (default 80)')
    parser.add_argument('--control', nargs=3, metavar=('START_S', 'O_LOG', 'B_LOG'),
                        help='count new flips over 120 s from session START_S, estimate O/B overhead')
    for name in ('base', 'main', 'depth-main', 'world', 'empty-main', 'off'):
        parser.add_argument('--'+name, type=Path, nargs='+',
                            help={'base': 'timers on, no skip', 'off': 'timers off, no skip',
                                  'empty-main': 'separate owned empty Main experiment'}.get(name))
    args = parser.parse_args()
    arms = {k: v for k, v in vars(args).items() if v and k not in ('link_us', 'control')}
    if (arms or not args.control) and ('base' not in arms or len(arms) < 2):
        parser.error('supply a base and comparison arm')
    try:
        control = None
        if args.control:
            start, off, base = args.control
            control = control_pair(float(start), off, base)
        result = report(arms, args.link_us, control) if arms else control
        print(json.dumps(result, indent=2, allow_nan=False))
    except (OSError, ValueError, KeyError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
