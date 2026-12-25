"""Validate cumulative 2.12 pass reports against a steady, fully lit map."""
import argparse
import json
import math
from pathlib import Path
import re

PASSES = ('unassigned', 'DepthNormal', 'Other', 'Shadow0', 'Shadow1', 'Main', 'post', 'UI')
WORLD = PASSES[1:6]
STAGES = ('fifo', 'vertex', 'bind', 'encode', 'wait', 'gpu_wait', 'idle', 'gap')
COUNTS = ('runs', 'seen', 'skipped', 'reports')
MASK = {'base': 0, 'main': 32, 'depth-main': 34, 'world': 62}
SECOND = 1_000_000_000
FRAME = re.compile(r'\[mag\] guest frame presented (\d+) t=([\d.]+)')


class EngineLog:
    def __init__(self, lines):
        self.snapshots = {}
        self.frames = []
        self.armed = None
        self.losses = []
        self.recoveries = []
        for index, line in enumerate(lines):
            match = FRAME.search(line)
            if match:
                self.frames.append((index, int(match[1]), float(match[2])))
            marker = line.partition('[rsx pass] ')[2]
            if marker.startswith('lost synchronization'):
                fields = dict(re.findall(r'(\w+)=([^\s]+)', marker))
                required = {'reason', 'label', 'io', 'value', 'expected', 'pending',
                            'pass', 'flip', 'losses', 'disarmed'}
                if not required <= fields.keys():
                    raise ValueError('unscoped synchronization loss, use the recovery SDK')
                for key in ('flip', 'pass', 'pending', 'losses', 'disarmed'):
                    fields[key] = int(fields[key])
                self.losses.append(fields)
                continue
            if marker.startswith('RECOVERED '):
                values = dict(item.split('=', 1) for item in marker.split()[1:])
                self.recoveries.append(dict(flip=int(values['flip']), losses=int(values['losses'])))
                continue
            if marker.startswith('ARMED'):
                if self.armed is not None:
                    raise ValueError('multiple ARMED markers')
                self.armed = dict((k, int(v)) for k, v in re.findall(r'(\w+)=(\d+)', marker))
                if not {'flip', 'mask', 'now_ns', 'base_ns'} <= self.armed.keys():
                    raise ValueError('need timestamped ARMED marker from updated lab SDK')
                continue
            if not marker.startswith('flip='):
                continue
            fields = dict(item.split('=', 1) for item in marker.split())
            name = fields.pop('pass')
            row = {k: int(v) for k, v in fields.items()}
            if not {'gpu_wait_ns', 'idle_ns', 'base_ns', 'now_ns'} <= row.keys():
                raise ValueError('need updated lab SDK with split waits and timestamped pass reports')
            flip = row['flip']
            if not {'losses', 'sync', 'peak'} <= row.keys():
                raise ValueError('need loss counters and synchronization state from the recovery SDK')
            if flip % 128 or row['samples'] * 32 != flip or min(row.values()) < 0:
                raise ValueError(f'invalid sample count or negative counter at {flip}')
            block = self.snapshots.setdefault(flip, {})
            if name in block or name not in PASSES:
                raise ValueError('duplicate or unknown pass')
            row['line'] = index
            block[name] = row

    def guest(self, start):
        if not math.isfinite(start) or start < 0:
            raise ValueError('need a guest start time in seconds')
        frames = self.frames
        if any(b[1] <= a[1] or b[2] < a[2] for a, b in zip(frames, frames[1:])):
            raise ValueError('guest frame clock or count reset')
        selected = [r for r in frames if start <= r[2] <= start+120]
        if not selected or selected[-1][2]-selected[0][2] < 100:
            raise ValueError('need at least 100 s of guest frame lines inside the 120 s window')
        first, last = selected[0], selected[-1]
        seconds, count = last[2]-first[2], last[1]-first[1]
        # Guest lines print tenths. Two rounded endpoints can differ by 0.1 s.
        return dict(first_s=first[2], last_s=last[2], pictures=count,
                    ms=1000*seconds/count, rounding_ms=100/count), first[0], last[0]

    def boundaries(self, first_line, last_line):
        before = [f for f, rows in self.snapshots.items()
                  if max(r['line'] for r in rows.values()) < first_line]
        after = [f for f, rows in self.snapshots.items()
                 if min(r['line'] for r in rows.values()) > last_line]
        if not before or not after:
            raise ValueError('need complete pass reports around the guest window')
        return max(before), min(after)

    def measure(self, arm, first, last, base=None):
        if arm != 'base' and (not base or base['arm'] != 'base'):
            raise ValueError('supply matched base reports for skip coverage')
        if first >= last or first % 128 or last % 128:
            raise ValueError('choose two increasing 128-flip report boundaries')
        # A row at F closes (F-128, F]. A dirty row can be the starting
        # baseline if recovery already completed at that boundary.
        for event in self.losses:
            if first < event['flip'] <= last:
                raise ValueError(f"synchronization loss at {event['flip']}: {event['reason']}")
            if arm != 'base' and event['disarmed'] and event['flip'] <= first:
                raise ValueError(f"skip disarmed at {event['flip']}, restart the launch")
        blocks = []
        for flip in range(first, last+1, 128):
            rows = self.snapshots.get(flip, {})
            if rows.keys() != set(PASSES):
                raise ValueError(f'incomplete pass report at flip {flip}')
            status = {(r['losses'], r['bad'], r['sync']) for r in rows.values()}
            if len(status) != 1:
                raise ValueError(f'inconsistent synchronization state at flip {flip}')
            serial, bad, sync = status.pop()
            if sync != 1 or (blocks and (bad or serial != blocks[0]['Main']['losses'])):
                raise ValueError(f'unusable synchronization interval ending at flip {flip}')
            if any(r['mask'] != MASK[arm] for r in rows.values()):
                raise ValueError(f'wrong mask at flip {flip}, expected {MASK[arm]}')
            blocks.append(rows)
        out = {}
        pictures = last-first
        for i, name in enumerate(PASSES):
            rows = [block[name] for block in blocks]
            per = out[name] = {}
            for key in (*COUNTS, 'ends', *(k+'_ns' for k in STAGES)):
                if any(b[key] < a[key] for a, b in zip(rows, rows[1:])):
                    raise ValueError(f'{name} {key} reset')
                delta = rows[-1][key]-rows[0][key]
                if key in COUNTS:
                    per[key] = delta / pictures
                elif key == 'ends':
                    per['sampled_ends'] = delta * 32 / pictures
                else:
                    per[key[:-3]+'_ms'] = delta * 32 / pictures / 1e6
            if per['skipped'] != (per['seen'] if MASK[arm] & (1 << i) else 0):
                raise ValueError(f'incomplete or unexpected skip for {name}')
            if name not in WORLD:
                continue
            rate = per['runs']
            if name != 'Other' and (not .95 <= rate <= 1.05 or not per['seen']):
                raise ValueError(f'{name}: {rate:.3f} runs/picture, need 0.95–1.05 and eligible draws')
            reference = base and base['per_picture'][name]
            if rate > 1.05 or (reference and abs(rate-reference['runs']) > .05):
                raise ValueError(f'{name}: {rate:.3f} runs/picture, check against matched base')
            if reference and bool(reference['seen']) != bool(per['seen']):
                raise ValueError(f'{name}: eligible draws present in only one arm')
        ends = sum(p['sampled_ends'] for p in out.values())
        if not ends:
            raise ValueError('no sampled draws')
        share = out['unassigned']['sampled_ends']/ends
        if share > .05 or (base and abs(share-base['unassigned_share']) > .02):
            raise ValueError(f'unassigned draws {share:.2%}, limit 5% and 2 percentage points from base')
        cap = sum(out[p][k+'_ms'] for p in WORLD for k in ('vertex', 'bind', 'encode'))
        return dict(arm=arm, first=first, last=last, pictures=pictures, samples=pictures//32,
                    per_picture=out, unassigned_share=share, world_cpu_ms=cap,
                    losses_before=blocks[0]['Main']['losses'], peak_pending=blocks[-1]['Main']['peak'],
                    gpu_wait_ms=sum(p['gpu_wait_ms'] for p in out.values()),
                    idle_ms=sum(p['idle_ms'] for p in out.values()))

    def smoke(self, first=None, last=None):
        """Show evidence even on failure. Never search for a passing interval."""
        if first is None and last is None:
            last = max((f for f, rows in self.snapshots.items() if len(rows) == len(PASSES)), default=0)
            first = last-512
        if first is None or last is None or first >= last:
            raise ValueError('use both FIRST and LAST in increasing order')
        before = self.snapshots.get(first, {})
        after = self.snapshots.get(last, {})
        rates = {p: (after[p]['runs']-before[p]['runs'])/(last-first)
                 for p in WORLD if p in before and p in after}
        progress = {key: after['Main'][key]-before['Main'][key]
                    for key in ('progress12', 'progress20', 'progress36')
                    if key in before.get('Main', {}) and key in after.get('Main', {})}
        result = dict(first=first, last=last, runs_per_picture=rates, progress_markers=progress,
                      losses=self.losses, recoveries=self.recoveries,
                      peak_pending=max((r['peak'] for rows in self.snapshots.values()
                                        for r in rows.values()), default=0))
        try:
            if self.armed:
                raise ValueError('smoke requires unarmed B')
            measured = self.measure('base', first, last)
            serials = sorted(e['losses'] for e in self.losses if e['flip'] <= first)
            if len(serials) != measured['losses_before'] or any(n != i for i, n in enumerate(serials, 1)):
                raise ValueError('missing loss diagnostics, provide full engine stderr')
            result.update(usable=True, unassigned_share=measured['unassigned_share'])
        except (KeyError, ValueError) as exc:
            result.update(usable=False, reason=str(exc))
        return result

    def traced(self, arm, timing, base=None, guest_start=None):
        origin, start, end = timing
        if arm != 'base':
            a = self.armed
            if (not a or a['mask'] != MASK[arm] or a['base_ns'] != origin
                    or not origin <= a['now_ns'] < start):
                raise ValueError(f'need ARMED mask={MASK[arm]} on this clock before trace start')
        elif self.armed:
            raise ValueError('base was armed')
        times = {}
        for flip, rows in self.snapshots.items():
            stamps = {(r['base_ns'], r['now_ns']) for r in rows.values()}
            if len(stamps) != 1 or next(iter(stamps))[0] != origin:
                raise ValueError('pass log does not match trace base_ns')
            times[flip] = stamps.pop()[1]
        stamps = list(times.values())
        if list(times) != sorted(times) or any(y <= x for x, y in zip(stamps, stamps[1:])):
            raise ValueError('out-of-order pass reports')
        before = [f for f, t in times.items() if t <= start]
        after = [f for f, t in times.items() if t >= end]
        if not before or not after:
            raise ValueError('need pass reports bracketing trace, keep running after dump')
        first, last = max(before), min(after)
        result = {'trace': self.measure(arm, first, last, base and base['trace'])}
        if guest_start is not None:
            guest, lo, hi = self.guest(guest_start)
            begin, finish = self.boundaries(lo, hi)
            if times[finish] > start or end-start != 8*SECOND:
                raise ValueError('schedule the 8 s trace after the counted window and one report')
            if self.armed and times[begin]-self.armed['now_ns'] < 15*SECOND:
                raise ValueError('allow 15 s settle before the first counted report')
            result.update(guest=guest, counted=self.measure(arm, begin, finish, base and base['counted']))
            first = begin
        if self.armed and (self.armed['flip'] >= first or self.armed['now_ns'] >= times[first]):
            raise ValueError('ARMED must precede first measured report')
        return result


def summarize(lines, arm, first, last, base=None):
    return EngineLog(lines).measure(arm, first, last, base)


def read_log(path):
    with Path(path).open(errors='replace') as lines:
        return EngineLog(lines)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('arm', choices=(*MASK, 'smoke'))
    parser.add_argument('log', type=Path)
    parser.add_argument('first', type=int, nargs='?')
    parser.add_argument('last', type=int, nargs='?')
    parser.add_argument('--base', nargs=3, metavar=('LOG', 'FIRST', 'LAST'))
    args = parser.parse_args()
    try:
        log = read_log(args.log)
        if args.arm == 'smoke':
            smoke = log.smoke(args.first, args.last)
            print(json.dumps(smoke, indent=2))
            raise SystemExit(0 if smoke['usable'] else 1)
        if args.first is None or args.last is None:
            parser.error('supply FIRST and LAST flip boundaries')
        base = None
        if args.base:
            path, first, last = args.base
            base = read_log(path).measure('base', int(first), int(last))
        print(json.dumps(log.measure(args.arm, args.first, args.last, base), indent=2))
    except (ValueError, KeyError, OSError) as error:
        parser.error(str(error))
