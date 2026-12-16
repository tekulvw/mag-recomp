#!/usr/bin/env python3
"""Refuse a tagged installer build whose prepared kits do not match the release target table.

Run from .github/workflows/installers.yml after installer/scripts/prepare_player_kit.py, with each
prepared kit directory (holding its player-build.json). The check reads the host and target each kit
actually recorded, not the workflow's requested target, so a default that resolves elsewhere on some
host is caught too. Without --tag (pull requests, main, untagged previews) it only reports the
targets. With a tag, the kits must cover every player host once and each must hold exactly the
target RELEASE_TARGETS names for its host, unless --allow-preview-target is given. Windows ships
retail 2.12 (its players use the separate 2.12 server world); macOS and Linux stay on retail 1.0.
A lab kit (prepare_player_kit.py --v212-render-adapter-lab, which records v212_render_adapter_lab in
its manifest) is never a release kit: a tagged build refuses it, with or without
--allow-preview-target.

The workflow also asks this script (--print-release-target HOST) which target to prepare for each
host, so the table below is the single list of release targets; the installer's own platform
defaults (player_build.platform_default_retail_target) are tested to agree with it.
"""
import argparse
import json
from pathlib import Path
import sys

# The target each player host's release kit holds. Matched exactly for tagged builds.
RELEASE_TARGETS = {
    'windows-x86_64': 'retail-v2.12',
    'macos-arm64': 'retail-v1.0',
    'linux-x86_64': 'retail-v1.0',
}
# A manifest without retail_target was written for the original target.
UNRECORDED_TARGET = 'retail-v1.0'
MANIFEST = 'player-build.json'
# Lab-only kit contents a release never carries (installer/scripts/prepare_player_kit.py).
LAB_FLAGS = ('v212_render_adapter_lab',)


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
        target = record.get('retail_target', UNRECORDED_TARGET)
        if not isinstance(target, str):
            raise ValueError(f'{path}: unrecognized retail target')
        targets[str(directory)] = (record.get('host'), target)
    return targets


def lab_kits(directories):
    """{directory name: [lab flags]} for each prepared kit whose manifest records lab-only contents."""
    found = {}
    for directory in directories:
        record = json.loads((Path(directory) / MANIFEST).read_text(encoding='utf-8'))
        flags = [flag for flag in LAB_FLAGS if record.get(flag) not in (None, False)]
        if flags:
            found[str(directory)] = flags
    return found


def mismatches(targets):
    """What keeps {directory: (host, target)} from matching the release table; empty when it matches."""
    problems = []
    hosts = [host for host, _target in targets.values()]
    for host in sorted({host for host in hosts if isinstance(host, str)}):
        if hosts.count(host) > 1:
            problems.append(f'more than one kit for {host}')
    missing = sorted(set(RELEASE_TARGETS) - set(hosts))
    if missing:
        problems.append('no kit for ' + ', '.join(missing))
    for directory, (host, target) in sorted(targets.items()):
        expected = RELEASE_TARGETS.get(host)
        if expected is None:
            problems.append(f'{directory} is for an unknown host ({host})')
        elif target != expected:
            problems.append(f'{directory} ({host}) holds {target}, not {expected}')
    return problems


def check(directories, tag=None, allow_preview_target=False):
    """Return the problems that block this build; an empty list passes."""
    if not directories:
        return ['No prepared kits to check.']
    targets = resolved_targets(directories)
    labs = lab_kits(directories)
    for directory, (host, target) in targets.items():
        print(f'{directory}: host {host}, retail target {target}'
              + (f' (lab kit: {", ".join(labs[directory])})' if directory in labs else ''))
    if not tag:
        return []
    if labs:
        # Never allowed in a release, not even by the preview-target opt-in.
        return [f'Tagged build {tag} holds lab kits, which a release never carries: '
                + '; '.join(f'{directory} ({", ".join(flags)})' for directory, flags in sorted(labs.items()))
                + '. Prepare the release kits without --v212-render-adapter-lab.']
    problems = mismatches(targets)
    if not problems:
        return []
    names = '; '.join(problems)
    table = ', '.join(f'{host} {target}' for host, target in RELEASE_TARGETS.items())
    if allow_preview_target:
        print(f'warning: tagged build {tag} differs from the release target table ({table}) by explicit opt-in: {names}')
        return []
    return [f'Tagged build {tag} does not match the release target table ({table}): {names}. Rebuild with the '
            'platform defaults, or set the documented allow_preview_release_target opt-in deliberately.']


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('kits', nargs='*', type=Path, help='Prepared kit directories, each holding player-build.json')
    parser.add_argument('--tag', default='', help='The release tag; empty for untagged builds')
    parser.add_argument('--allow-preview-target', action='store_true',
                        help='Explicitly allow a tagged build whose kits differ from the release target table')
    parser.add_argument('--print-target', type=Path, metavar='KIT',
                        help='Only print the retail target one prepared kit recorded')
    parser.add_argument('--print-release-target', choices=sorted(RELEASE_TARGETS), metavar='HOST',
                        help='Only print the retail target the release kit for HOST holds')
    args = parser.parse_args(argv)
    if args.print_release_target is not None:
        print(RELEASE_TARGETS[args.print_release_target])
        return 0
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
