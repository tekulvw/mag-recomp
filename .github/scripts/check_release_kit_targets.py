#!/usr/bin/env python3
"""Refuse a tagged installer build whose prepared kits are not all retail v1.0.

Run from .github/workflows/installers.yml after installer/scripts/prepare_player_kit.py, with each
prepared kit directory (holding its player-build.json). The check reads the target each kit actually recorded, not the workflow's
requested target, so a default that resolves to 2.12 on some host is caught too. Without --tag
(pull requests, main, untagged previews) it only reports the targets. With a tag, every kit must
be retail-v1.0 unless --allow-preview-target is given: retail 2.12 speaks a different online
protocol from the live service, so a release defaulting to it could not play there.
"""
import argparse
import json
from pathlib import Path
import sys

RELEASE_TARGET = 'retail-v1.0'
MANIFEST = 'player-build.json'


def resolved_targets(directories):
    """{directory name: (host, retail target)} from each prepared kit's manifest."""
    targets = {}
    for directory in directories:
        path = Path(directory) / MANIFEST
        try:
            record = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError) as exc:
            raise ValueError(f'{path}: unreadable kit manifest ({exc})') from exc
        if not isinstance(record, dict) or record.get('schema_version') != 1:
            raise ValueError(f'{path}: unrecognized kit manifest')
        target = record.get('retail_target', RELEASE_TARGET)
        if not isinstance(target, str):
            raise ValueError(f'{path}: unrecognized retail target')
        targets[str(directory)] = (record.get('host'), target)
    return targets


def check(directories, tag=None, allow_preview_target=False):
    """Return the problems that block this build; an empty list passes."""
    if not directories:
        return ['No prepared kits to check.']
    targets = resolved_targets(directories)
    for directory, (host, target) in targets.items():
        print(f'{directory}: host {host}, retail target {target}')
    if not tag:
        return []
    other = {directory: target for directory, (_host, target) in targets.items() if target != RELEASE_TARGET}
    if not other:
        return []
    names = ', '.join(f'{directory} ({target})' for directory, target in sorted(other.items()))
    if allow_preview_target:
        print(f'warning: tagged build {tag} ships non-{RELEASE_TARGET} kits by explicit opt-in: {names}')
        return []
    return [f'Tagged build {tag} would ship kits that are not {RELEASE_TARGET}: {names}. Release installers stay on '
            f'{RELEASE_TARGET} (the live service speaks its protocol). Rebuild with the platform defaults, or set the '
            'documented allow_preview_release_target opt-in deliberately.']


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('kits', nargs='*', type=Path, help='Prepared kit directories, each holding player-build.json')
    parser.add_argument('--tag', default='', help='The release tag; empty for untagged builds')
    parser.add_argument('--allow-preview-target', action='store_true',
                        help='Explicitly allow a tagged build to ship kits that are not retail-v1.0')
    parser.add_argument('--print-target', type=Path, metavar='KIT',
                        help='Only print the retail target one prepared kit recorded')
    args = parser.parse_args(argv)
    if args.print_target is not None:
        try:
            print(resolved_targets([args.print_target])[str(args.print_target)][1])
            return 0
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 1
    try:
        problems = check(args.kits, args.tag, args.allow_preview_target)
    except ValueError as exc:
        problems = [str(exc)]
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == '__main__':
    raise SystemExit(main())
