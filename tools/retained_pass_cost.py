"""Difference two cumulative rsx pass reports from one stable lab arm."""
import argparse
import json
from pathlib import Path

PASSES = ('unassigned', 'DepthNormal', 'Other', 'Shadow0', 'Shadow1', 'Main', 'post', 'UI')
STAGES = ('fifo', 'vertex', 'bind', 'encode', 'wait', 'gap')
COUNTS = ('runs', 'seen', 'skipped', 'reports')
MASK = {'base': 0, 'main': 32, 'depth-main': 34, 'world': 62}


def summarize(lines, arm, first, last):
    snapshots = {}
    for line in lines:
        marker = line.partition('[rsx pass] ')[2]
        if 'lost synchronization' in marker:
            raise ValueError('discard desynchronized capture')
        if not marker.startswith('flip='):
            continue
        fields = dict(item.split('=', 1) for item in marker.split())
        flip = int(fields['flip'])
        if not first <= flip <= last:
            continue
        name = fields.pop('pass')
        if name in snapshots.setdefault(flip, {}) or name not in PASSES:
            raise ValueError('duplicate or unknown pass')
        row = snapshots[flip][name] = {k: int(v) for k, v in fields.items()}
        if row['bad'] or row['mask'] != MASK[arm] or row['samples'] * 32 != flip:
            raise ValueError('wrong arm, sample count or synchronization')
    if first >= last or sorted(snapshots) != list(range(first, last+1, 128)) or last not in snapshots:
        raise ValueError('select complete first and last flip reports 128 flips apart or multiples')
    out = {}
    for i, name in enumerate(PASSES):
        rows = [snapshots[f][name] for f in sorted(snapshots)]
        per = out[name] = {}
        for key in (*COUNTS, 'ends', *(k+'_ns' for k in STAGES)):
            if any(b[key] < a[key] for a, b in zip(rows, rows[1:])):
                raise ValueError('counters reset')
            delta = rows[-1][key] - rows[0][key]
            pictures = last - first
            if key in COUNTS:
                per[key] = delta / pictures
            elif key == 'ends':
                per['sampled_ends'] = delta * 32 / pictures
            else:
                per[key[:-3]+'_ms'] = delta * 32 / pictures / 1e6
        if per['skipped'] != (per['seen'] if MASK[arm] & (1 << i) else 0):
            raise ValueError(f'incomplete or unexpected skip for {name}')
        if MASK[arm] & (1 << i) and name != 'Other' and not per['seen']:
            raise ValueError(f'no draws reached selected pass {name}')
    if not out['Main']['seen']:
        raise ValueError('no tagged Main draws')
    return dict(arm=arm, pictures=last-first, samples=(last-first)//32, per_picture=out)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('arm', choices=MASK)
    parser.add_argument('log', type=Path)
    parser.add_argument('first', type=int)
    parser.add_argument('last', type=int)
    args = parser.parse_args()
    try:
        with args.log.open(errors='replace') as src:
            print(json.dumps(summarize(src, args.arm, args.first, args.last), indent=2))
    except (ValueError, KeyError, OSError) as error:
        parser.error(str(error))
