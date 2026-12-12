"""Run the build's runtime and lifter source gates against the pinned ps3recomp sources.

A retail 2.12 engine configure (CMakeLists.txt runs tools/provenance.py --validate-runtime), its
build receipt and its lift reject a runtime or lifter whose reviewed source files changed, so a
pin move in profiles/framework.json that changes those files needs a reviewed record update in the
same pull request. This reads only the pinned public sources, never game files, runs the same
validators and fails on a mismatch, so CI rejects a stale record instead of a player's build.

Gates (each names the framework role whose pin it reads):

- runtime-v212: the coherent-read record's SDK semantic sources
  (profiles/retail-v2.12-ppu-coherent-reads.json, tools/v212_ppu_coherent_reads.py
  validate_runtime_capability), which must also be the sources of the record's own
  semantic_component_revision; the typed loaded-library API the 2.12 configure and installer
  require (runtime/prx/prx_loader.h); the 2.12 runtime authority (runtime_pin).
- runtime: the v1.0 runtime authority (allowed and strict revision lists) and the v1.0 coherent-read
  capability, which must stay unused.
- lifter-ppu-v212: the e019 generator source and revision the coherent-read and nonlocal profiles
  bind (tools/lift.py, tools/v212_nonlocal_profile.py).
- lifter-ppu: the v1.0 PPU splice profiles' decoder, parser and lifter blobs
  (tools/installer_ppu_splice.py pinned_blob).

Opt-in lab capabilities (the 2.12 renderer recorder and GCM reference query) are reported for
information only: they are absent from ordinary builds and may lag a pin.

Usage:
    python3 tools/check_runtime_pin_gates.py               # every gate; fetches the pinned commits
    python3 tools/check_runtime_pin_gates.py --role runtime-v212
    python3 tools/check_runtime_pin_gates.py --checkout local/ps3recomp-runtime-v212

Commits come from --repo clones, the pinned checkouts that exist, or a blob-on-demand cache
(local/ps3recomp-pin-gates, a few hundred kilobytes). --checkout checks a role's working tree
instead (the role whose pinned commit is its HEAD), as configure sees it; fetch_ps3recomp.py and
check_ps3recomp_flags.py --runtime use that. Synthetic tests: tests/test_runtime_pin_gates.py.
"""
import argparse
import contextlib
import hashlib
import json
import re
from pathlib import Path
import subprocess
import sys
import tempfile

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.prepare_inputs import ROOT, WORKSPACE, load_framework, runtime_pin, strict_runtime_revisions

CACHE = 'local/ps3recomp-pin-gates'
COHERENT_PROFILE_DOC = 'docs/retail-v2.12-branch.md ("Reviewed inline coherent reads")'
PRX_API = 'runtime/prx/prx_loader.h'
PRX_API_LINE = re.compile(r'^#define PRX_LOADED_EXPORT_LIMIT ', re.MULTILINE)
SPLICE_PROFILES = ('profiles/retail-v1.0-ppu-ctr64-splice.json', 'profiles/retail-v1.0-ppu-jumptable-splice.json')


def git(repo, *args, data=False, check=True):
    result = subprocess.run(['git', '-C', str(repo), *args], capture_output=True, text=not data)
    if check and result.returncode:
        error = result.stderr.decode(errors='replace') if data else result.stderr
        raise ValueError(f"git {' '.join(args)} failed in {repo}: {error.strip()}")
    return result


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def has_commit(repo, commit):
    return git(repo, 'cat-file', '-e', commit + '^{commit}', check=False).returncode == 0


class CommitTree:
    """One pinned commit's files, read from any repository holding it."""

    def __init__(self, repo, commit):
        self.repo, self.commit, self.label = Path(repo), commit, commit[:12]

    def read(self, relative):
        result = git(self.repo, 'cat-file', 'blob', f'{self.commit}:{relative}', data=True, check=False)
        return result.stdout if result.returncode == 0 else None

    @contextlib.contextmanager
    def directory(self, relatives):
        """A temporary SDK root holding only these files (missing ones stay missing)."""
        with tempfile.TemporaryDirectory(prefix='mag-pin-gates-') as name:
            root = Path(name)
            for relative in relatives:
                data = self.read(relative)
                if data is not None:
                    (root / relative).parent.mkdir(parents=True, exist_ok=True)
                    (root / relative).write_bytes(data)
            yield root


class CheckoutTree(CommitTree):
    """A role's checkout as configure sees it: its working tree at its HEAD."""

    def __init__(self, path):
        path = Path(path).resolve()
        super().__init__(path, git(path, 'rev-parse', 'HEAD').stdout.strip())
        self.label = f'{self.commit[:12]} ({path.name})'

    def read(self, relative):
        path = self.repo / relative
        return path.read_bytes() if path.is_file() and not path.is_symlink() else None

    @contextlib.contextmanager
    def directory(self, relatives):
        yield self.repo


class Commits:
    """Find pinned commits in local clones, else fetch them (trees only; blobs on demand)."""

    def __init__(self, url, repos=(), cache=None, offline=False):
        self.url, self.repos, self.offline = url, [Path(r) for r in repos], offline
        self.cache = Path(cache) if cache else WORKSPACE / CACHE

    def _cache(self):
        if not (self.cache / 'HEAD').is_file():
            self.cache.mkdir(parents=True, exist_ok=True)
            git(self.cache, 'init', '--quiet', '--bare')
            for key, value in (('remote.origin.url', self.url), ('remote.origin.promisor', 'true'),
                               ('remote.origin.partialclonefilter', 'blob:none')):
                git(self.cache, 'config', key, value)
        elif git(self.cache, 'config', 'remote.origin.url').stdout.strip() != self.url:
            git(self.cache, 'config', 'remote.origin.url', self.url)
        return self.cache

    def _repositories(self):
        return [r for r in (*self.repos, self.cache) if r.is_dir()]

    def prefetch(self, commits):
        missing = [c for c in dict.fromkeys(commits) if not any(has_commit(r, c) for r in self._repositories())]
        if missing and not self.offline:
            git(self._cache(), 'fetch', '--quiet', '--depth=1', '--filter=blob:none', 'origin', *missing)

    def tree(self, commit):
        for repo in self._repositories():
            if has_commit(repo, commit):
                return CommitTree(repo, commit)
        if self.offline:
            raise ValueError(f'Pinned commit {commit} is in none of the given repositories (offline)')
        self.prefetch([commit])
        return CommitTree(self._cache(), commit)


# --- gates ---------------------------------------------------------------------------------------

def coherent_review():
    from tools import v212_ppu_coherent_reads as coherent
    review = coherent.review_record()
    return coherent, review, {coherent.KEY: review, 'elf_sha256': coherent.ELF_SHA256}


def coherent_sources(tree):
    """validate_runtime_capability for the 2.12 engine, exactly as configure calls it."""
    coherent, review, lift = coherent_review()
    files = review['sdk_semantic_sources_sha256']
    with tree.directory([*files, 'runtime/spu/spu_ppu_read.h']) as sdk:
        try:
            return coherent.validate_runtime_capability(sdk, lift, target='retail-v2.12', image='mage_g')
        except ValueError as error:
            changed = []
            for relative, expected in files.items():
                data = tree.read(relative)
                actual = 'missing' if data is None else sha256(data)
                if actual != expected:
                    changed.append(f'  {relative}: pinned {actual}, record {expected}')
            raise ValueError(f'{error}\n' + '\n'.join(changed) + '\nReview the changed coherence sources against '
                             f'{COHERENT_PROFILE_DOC}, then update profiles/retail-v2.12-ppu-coherent-reads.json '
                             '(sources, semantic_component_revision and source PR) and PROFILE_SHA256 in '
                             'tools/v212_ppu_coherent_reads.py.') from None


def gate_coherent_runtime(framework, commits, tree):
    coherent_sources(tree)
    return 'coherent-read semantic sources match profiles/retail-v2.12-ppu-coherent-reads.json'


def gate_coherent_record_revision(framework, commits, tree):
    _, review, _ = coherent_review()
    revision = review['semantic_component_revision']
    try:
        coherent_sources(commits.tree(revision))
    except ValueError as error:
        raise ValueError(f'The coherent-read record semantic_component_revision {revision} does not hold its '
                         f'recorded sources: {error}') from None
    return f'coherent-read record sources are those of its semantic_component_revision {revision[:12]}'


def gate_typed_prx_api(framework, commits, tree):
    """CMakeLists.txt (MAG_RETAIL_V212) and the installer's validate_runtime_pin require this line."""
    data = tree.read(PRX_API)
    if data is None or not PRX_API_LINE.search(data.decode('utf-8', 'replace')):
        raise ValueError(f'{PRX_API} lacks the typed loaded-library API (#define PRX_LOADED_EXPORT_LIMIT) '
                         'that 2.12 original PACE linkage requires')
    return 'typed loaded-library API (PRX_LOADED_EXPORT_LIMIT) present'


def checkout_identity(framework, tree, target):
    """provenance.runtime_identity on a checkout: its HEAD and cleanliness, as configure checks."""
    if isinstance(tree, CheckoutTree):
        from tools.provenance import runtime_identity
        runtime_identity(tree.repo, framework, ROOT / 'profiles/framework.json', target=target)


def gate_runtime_v212_authority(framework, commits, tree):
    _, pin = runtime_pin(framework, 'retail-v2.12')
    if tree.commit != pin['commit'] or pin['commit'] not in strict_runtime_revisions(framework, 'retail-v2.12'):
        raise ValueError(f"runtime-v212 checkout {tree.commit} is not the pinned {pin['commit']}")
    checkout_identity(framework, tree, 'retail-v2.12')
    return 'runtime-v212 is the reviewed 2.12 runtime authority'


def gate_runtime_v1(framework, commits, tree):
    from tools import v212_ppu_coherent_reads as coherent
    commit = framework['ps3recomp']['runtime']['commit']
    if commit not in framework.get('allowed_runtime_revisions', []):
        raise ValueError('The v1.0 runtime pin is not in allowed_runtime_revisions (runtime_identity rejects it)')
    if commit not in strict_runtime_revisions(framework):
        raise ValueError('The v1.0 runtime pin is not in both strict revision lists (validate_runtime_record rejects it)')
    checkout_identity(framework, tree, 'retail-v1.0')
    with tree.directory(['runtime/spu/spu_ppu_read.h']) as sdk:
        for image in ('EBOOT', 'mage_g'):
            if coherent.validate_runtime_capability(sdk, {}, target='retail-v1.0', image=image) is not None:
                raise ValueError('The v1.0 runtime must not carry a coherent-read capability')
    return 'v1.0 runtime is allowed and strict; no coherent-read capability'


def gate_lifter_v212(framework, commits, tree):
    from tools import v212_ppu_coherent_reads as coherent
    from tools import v212_nonlocal_profile as nonlocal_profile
    _, review, _ = coherent_review()
    _, nonlocal_record = nonlocal_profile._review(ROOT / 'profiles' / nonlocal_profile.PROFILE_NAME)
    pinned = framework['ps3recomp']['lifter-ppu-v212']['commit']
    revisions = {'framework lifter-ppu-v212': pinned, 'coherent-read lifter_revision': review['lifter_revision'],
                 'tools/v212_ppu_coherent_reads.py LIFTER_REVISION': coherent.LIFTER_REVISION,
                 'nonlocal sdk_revision': nonlocal_record['sdk_revision'],
                 'tools/v212_nonlocal_profile.py SDK_REVISION': nonlocal_profile.SDK_REVISION}
    if len(set(revisions.values())) != 1 or tree.commit != pinned:
        raise ValueError('2.12 lifter revisions disagree: ' + json.dumps(revisions))
    data = tree.read('tools/ppu_lifter.py')
    actual = 'missing' if data is None else sha256(data)
    for name, expected in (('coherent-read lifter_tool_sha256', review['lifter_tool_sha256']),
                           ('nonlocal lifter_sha256', nonlocal_record['lifter_sha256'])):
        if actual != expected:
            raise ValueError(f'tools/ppu_lifter.py at {tree.label} is {actual}; {name} is {expected}')
    return 'e019 generator source matches the coherent-read and nonlocal profiles'


def gate_ppu_splices(framework, commits, tree):
    from tools.installer_ppu_splice import pinned_blob
    checked = 0
    for name in SPLICE_PROFILES:
        profile = json.loads((ROOT / name).read_text())
        blobs = [(profile['before']['revision'], 'tools/ppu_disasm.py', profile['decoder_sha256']),
                 (profile['before']['revision'], 'tools/elf_parser.py', profile['parser_sha256'])]
        blobs += [(profile[side]['revision'], 'tools/ppu_lifter.py', profile[side]['lifter_sha256'])
                  for side in ('before', 'after')]
        for revision, relative, expected in blobs:
            try:
                pinned_blob(commits.tree(revision).repo, revision, relative, expected)
            except (ValueError, subprocess.CalledProcessError) as error:
                raise ValueError(f'{name}: {relative} at {revision}: {error}') from None
            checked += 1
    return f'{checked} v1.0 splice tool blobs match their profiles'


GATES = {
    'runtime-v212': (gate_runtime_v212_authority, gate_coherent_runtime, gate_coherent_record_revision,
                     gate_typed_prx_api),
    'runtime': (gate_runtime_v1,),
    'lifter-ppu-v212': (gate_lifter_v212,),
    'lifter-ppu': (gate_ppu_splices,),
}


def informational(framework, commits, trees):
    """Opt-in lab capabilities: say whether the pinned 2.12 runtime still qualifies them."""
    tree = trees.get('runtime-v212')
    if tree is None:
        return []
    lines = []
    from tools import v212_renderer_atomics, v212_gcm_ref_profile
    for name, sources in (('renderer recorder (v212_renderer_atomics, opt-in)',
                           [v212_renderer_atomics.SDK_SOURCES, v212_renderer_atomics.SDK_SOURCES_203]),
                          ('GCM reference query (v212_gcm_ref_profile, opt-in)', [v212_gcm_ref_profile.SDK_SOURCES])):
        ok = any(all((data := tree.read(r)) is not None and sha256(data) == d for r, d in s.items())
                 for s in sources if s)
        lines.append(f"info: {name}: {'qualified' if ok else 'not qualified'} at runtime-v212 {tree.label}")
    return lines


def required_commits(framework, roles):
    table = framework['ps3recomp']
    commits = [table[role]['commit'] for role in roles]
    if 'runtime-v212' in roles:
        commits.append(coherent_review()[1]['semantic_component_revision'])
    if 'lifter-ppu' in roles:
        for name in SPLICE_PROFILES:
            profile = json.loads((ROOT / name).read_text())
            commits += [profile['before']['revision'], profile['after']['revision']]
    return commits


def check(framework, commits, roles=None, checkouts=None):
    """Run the gates; returns (problems, report lines). checkouts maps role -> CheckoutTree."""
    roles = list(roles or GATES)
    checkouts = dict(checkouts or {})
    problems, lines, trees = [], [], {}
    commits.prefetch([c for c in required_commits(framework, roles)
                      if c not in {t.commit for t in checkouts.values()}])
    for role in roles:
        commit = framework['ps3recomp'][role]['commit']
        try:
            tree = trees[role] = checkouts.get(role) or commits.tree(commit)
        except ValueError as error:
            problems.append(f'{role}: {error}')
            continue
        for gate in GATES[role]:
            try:
                lines.append(f'ok: {role} {tree.label}: {gate(framework, commits, tree)}')
            except (ValueError, KeyError, OSError) as error:
                problems.append(f'{role} {tree.label} ({gate.__name__}): {error}')
    return problems, lines + informational(framework, commits, trees)


def roles_for_checkout(framework, path):
    """The gated roles whose pinned commit is this checkout's HEAD (none for an unpinned candidate)."""
    tree = CheckoutTree(path)
    table = framework.get('ps3recomp', {})
    return tree, [role for role in GATES if table.get(role, {}).get('commit') == tree.commit]


def check_checkout(path, framework=None, url=None, roles=None):
    """Gates for a fetched role checkout (optionally only these roles). Returns (problems, lines);
    a HEAD that is no gated pin has none."""
    framework = framework or load_framework()[0]
    tree, matched = roles_for_checkout(framework, path)
    roles = [role for role in matched if roles is None or role in roles]
    if not roles:
        return [], [f'note: {tree.label} is not a gated pinned commit; no pin gates run']
    commits = Commits(url or framework['fork'] + '.git', repos=[tree.repo])
    return check(framework, commits, roles, {role: tree for role in roles})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--role', action='append', choices=sorted(GATES), help='only this role (repeatable)')
    parser.add_argument('--checkout', type=Path, help="a role checkout's working tree, matched by its HEAD")
    parser.add_argument('--repo', type=Path, action='append', default=[],
                        help='a clone of the fork to read pinned commits from before fetching (repeatable)')
    parser.add_argument('--cache', type=Path, help=f'blob-on-demand cache (default: {CACHE} in the workspace)')
    parser.add_argument('--url', help='fork URL (default: the "fork" entry of profiles/framework.json)')
    parser.add_argument('--offline', action='store_true', help='never fetch; every commit must already be local')
    args = parser.parse_args(argv)
    framework = load_framework()[0]
    url = args.url or framework['fork'] + '.git'
    if args.checkout:
        problems, lines = check_checkout(args.checkout, framework, url)
    else:
        pinned = [data_path for role in GATES
                  if (data_path := WORKSPACE / framework['ps3recomp'][role].get('path', '')).is_dir()
                  and (data_path / '.git').exists()]
        commits = Commits(url, [*args.repo, *pinned], args.cache, args.offline)
        problems, lines = check(framework, commits, args.role)
    for line in lines:
        print(line)
    for problem in problems:
        print('FAIL: ' + problem, file=sys.stderr)
    if problems:
        print(f'{len(problems)} runtime pin gate(s) failed; a 2.12 or v1.0 build of these pins would be rejected.',
              file=sys.stderr)
        return 1
    print('Every runtime pin gate passes.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
