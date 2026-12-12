"""Check out every pinned ps3recomp revision from profiles/framework.json and verify it.

Each role is cloned (or fetched) into its pinned path, checked out detached at the
pinned commit, and refused unless the checkout is clean. Tagged roles also verify
the tag. The optional runtime-v212 role is explicitly source-commit-only.
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path
if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.prepare_inputs import ROOT, WORKSPACE, load_framework, runtime_pin


# The build's source gates hash pinned sources byte for byte, so every checkout writes the committed
# bytes whatever the user's Git configuration (core.autocrlf=true, common on Windows, writes CRLF).
EXACT_EOL = ('core.autocrlf=false', 'core.eol=lf')
EXACT = tuple(arg for setting in EXACT_EOL for arg in ('-c', setting))


def git(path, *args):
    return subprocess.run(['git', *EXACT, '-C', str(path), *args], check=True, capture_output=True, text=True).stdout.strip()


def converted_files(path):
    """Tracked regular files whose working-tree bytes are not their committed blob's (a checkout an
    earlier Git configuration wrote with converted line endings, which a stat-clean status hides)."""
    listing = subprocess.run(['git', '-C', str(path), 'ls-files', '--stage', '-z'],
                             check=True, capture_output=True).stdout
    expected = {}
    for record in filter(None, listing.split(b'\0')):
        meta, name = record.split(b'\t', 1)
        mode, blob = meta.split(b' ')[:2]
        if mode in (b'100644', b'100755') and b'\n' not in name:
            expected[name] = blob.decode()
    if not expected:
        return []
    names = list(expected)
    hashed = subprocess.run(['git', '-C', str(path), 'hash-object', '--no-filters', '--stdin-paths'],
                            input=b'\n'.join(names) + b'\n', check=True, capture_output=True).stdout.split()
    return [name.decode(errors='replace') for name, digest in zip(names, hashed) if digest.decode() != expected[name]]


def exact(path, role):
    converted = converted_files(path)
    if converted:
        raise ValueError(f'{role}: checkout at {path} differs from its committed bytes in {len(converted)} files '
                         f'(first: {converted[0]}), likely converted line endings; remove it and fetch again')
    return path


def pins(framework):
    table = framework['ps3recomp']
    for role, pin in table.items():
        if role == 'runtime-v212':
            runtime_pin(framework, 'retail-v2.12')
            continue
        if not all(isinstance(pin.get(k), str) and pin[k] for k in ('tag', 'commit', 'path')):
            raise ValueError(f'Incomplete ps3recomp pin for {role}')
    return table


def fetch(root, url, role, pin):
    commit_only = role == 'runtime-v212'
    if commit_only:
        runtime_pin({'ps3recomp': {role: pin}}, 'retail-v2.12')
    path = root / pin['path']
    if commit_only:
        # Inspect lexical components before any Git command, mkdir or clone;
        # resolving them first would hide a redirect into a legacy checkout.
        metadata = (path / '.git').absolute()
        if any(component.is_symlink() for component in (metadata, *metadata.parents)):
            raise ValueError(f'{role}: checkout path must not contain a symlink')
    existing = (path / '.git').exists()
    if commit_only and existing and git(path, 'status', '--porcelain', '--untracked-files=all'):
        raise ValueError(f'{role}: checkout at {path} must be clean before fetching')
    if not existing:
        path.parent.mkdir(parents=True, exist_ok=True)
        # --config keeps the exact checkout settings in the clone for later Git commands there too.
        subprocess.run(['git', *EXACT, 'clone', '--quiet', '--no-checkout',
                        *(arg for setting in EXACT_EOL for arg in ('--config', setting)), url, str(path)], check=True)
    elif not commit_only:
        git(path, 'fetch', '--quiet', '--tags', url)
    if commit_only:
        try:
            git(path, 'cat-file', '-e', pin['commit'] + '^{commit}')
        except subprocess.CalledProcessError:
            git(path, 'fetch', '--quiet', url, pin['commit'])
        git(path, 'checkout', '--quiet', '--detach', pin['commit'])
        if git(path, 'rev-parse', 'HEAD') != pin['commit'] or git(path, 'status', '--porcelain', '--untracked-files=all'):
            raise ValueError(f'{role}: checkout at {path} is not clean at the pinned commit')
        return exact(path, role)
    tagged = git(path, 'rev-parse', '--verify', '--quiet', f"refs/tags/{pin['tag']}^{{commit}}")
    if tagged != pin['commit']:
        raise ValueError(f"{role}: tag {pin['tag']} is {tagged}, pinned commit is {pin['commit']}")
    # Further tagged commits the role's checkout must also hold (the PPU splices'
    # fixed lifters, read from the PPU lifter checkout by revision). `splice_after`
    # is one {tag, commit} or a list of them.
    extras = pin.get('splice_after') or []
    for extra in [extras] if isinstance(extras, dict) else extras:
        tagged = git(path, 'rev-parse', '--verify', '--quiet', f"refs/tags/{extra['tag']}^{{commit}}")
        if tagged != extra['commit']:
            raise ValueError(f"{role}: tag {extra['tag']} is {tagged}, pinned splice commit is {extra['commit']}")
    git(path, 'checkout', '--quiet', '--detach', pin['commit'])
    if git(path, 'rev-parse', 'HEAD') != pin['commit'] or git(path, 'status', '--porcelain', '--untracked-files=no'):
        raise ValueError(f'{role}: checkout at {path} is not clean at the pinned commit')
    return exact(path, role)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--root', type=Path, default=ROOT, help='repository whose profiles/framework.json is used')
    parser.add_argument('--url', help='fork URL (default: the "fork" entry of profiles/framework.json)')
    parser.add_argument('--role', action='append', help='only this role (repeatable)')
    args = parser.parse_args()
    # Run against this repository, the pins in effect (workspace overlay included) are checked out
    # into the workspace; with an explicit --root, that repository's own pins and paths are used.
    own = args.root.resolve() == ROOT
    framework = load_framework()[0] if own else json.loads((args.root / 'profiles/framework.json').read_text())
    target = WORKSPACE if own else args.root
    url = args.url or framework['fork'] + '.git'
    table = pins(framework)
    if args.role and set(args.role) - set(table):
        raise ValueError('Unknown ps3recomp role: ' + ', '.join(sorted(set(args.role) - set(table))))
    fetched = {}
    for role, pin in table.items():
        if args.role and role not in args.role:
            continue
        if not args.role and pin.get('optional', False):
            continue
        path = fetched[role] = fetch(target, url, role, pin)
        print(f"{role}: {pin.get('tag', 'source commit')} = {pin['commit'][:12]} at {path.relative_to(target)}")
    return gate(framework, url, fetched)


def gate(framework, url, fetched):
    """Run the build's source gates on the fetched checkouts (tools/check_runtime_pin_gates.py), so a
    pin whose reviewed records are stale fails here rather than at a later configure."""
    from tools.check_runtime_pin_gates import GATES, check_checkout
    problems = []
    for role, path in fetched.items():
        if role not in GATES or not (Path(path) / '.git').exists():
            continue
        found, lines = check_checkout(path, framework, url, roles=[role])
        for line in lines:
            print(line)
        problems += found
    for problem in problems:
        print('FAIL: ' + problem, file=sys.stderr)
    if problems:
        print('The checkouts are in place, but a build of these pins would be rejected; '
              'see tools/check_runtime_pin_gates.py.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
