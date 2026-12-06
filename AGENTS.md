# Contributor and agent rules

## Rust rendering frontend integration

The user approved the portable Rust frontend plan and resumed implementation and bounded testing on November 1, 2026. Use `codex/render-frontend-integration` for this work. The frontend remains opt-in and main keeps proven viable defaults. Run the same portable checks on macOS, Windows and Linux; real GPU/game acceptance remains separate from compile/test CI. The user requests GPT-6.1 Sol implementation and parallel independent work. Dead code may be removed after checking its actual dependencies. Preserve accepted controls and required original rendering/non-render SPU coverage until replacement gates pass. Releases, tags and release-PR merging remain exclusively human actions.

These rules apply to everyone, including coding agents.

## Never commit game content

- No original game files, firmware, keys or licences, in any form or encoding.
- Nothing extracted, decrypted, recompiled or lifted from them: no generated C/C++, SPU objects,
  embedded byte arrays, disassembly, decompiler output or hex dumps.
- No runtime captures, logs, screenshots, frame dumps or traces from running the game.
- Keep all of the above under the Git-ignored `local/`, `analysis/`, `generated/`, `build/` and
  `runs/` directories.

Identities that verify inputs (SHA-256 hashes, sizes, offsets, addresses, generated-function hashes)
are allowed. Run `python3 tools/check_public_tree.py` before committing; CI runs it too.

## Clean-room native code

The game's SPU jobs run as recompiled original programs. Any native replacement must follow
[docs/native-graphics-reimplementation-method.md](docs/native-graphics-reimplementation-method.md):
specify behaviour in your own words first, then implement from that specification. Never port,
transliterate or paste original code structure, and never re-use the original program's internal
memory layout, register use or call order.

## Portability

- No absolute or user-specific paths. Take locations from arguments, environment variables or
  repository-relative defaults.
- Retail v1.0 is the only supported build. Do not apply addresses from other builds without evidence.
- Keep unsupported runtime behaviour visible instead of silently skipping it.

## Extension points

The workspace, pin overlay, `MAG_EXTENSIONS`, `--receipt-extra`, lift hook modules and runtime
callbacks (BUILDING.md, "Extending a build") must stay inert by default: with none of them set, the
build, its outputs and its receipts are unchanged. Keep them generic. They name no particular
extension. Code that uses them lives outside this repository, except in-repository code that is
off by default (such as the opt-in render adapter), which may register through them; with it
disabled, the extension points stay unused and inert. In-repository code may register by default
only after a documented A/B run shows a gain on the platforms where it is on (as native Edge
geometry does on Linux), with an explicit switch that restores the original path; record the
measurement and the switch in docs/ps3recomp-flags.md or the code's own documentation.

## Testing

Tests must be synthetic: generate their inputs and never require game files. Tests that compare
against the original program belong outside this repository.

## Commits and releases

Use [Conventional Commits](https://www.conventionalcommits.org/): `feat:`, `fix:`, `perf:`,
`refactor:`, `docs:`, `test:`, `build:`, `ci:` or `chore:`, with `!` (or a `BREAKING CHANGE:` footer)
for incompatible changes. [release-please](https://github.com/googleapis/release-please) reads them on
`main` to keep a release pull request with the next version and `CHANGELOG.md`; merging it tags the
release. Squash-merged pull requests need a conventional title. The actual squash commit subject
must preserve that title: release-please reads the commit on `main`, not just PR metadata.

The **PR title** check validates types from `release-please-config.json`. Changes to
`profiles/framework.json` (the single source of SDK/runtime/lifter pins and revision policy), including
renames from that path, require `fix:`, `perf:` or `feat:` with an optional scope and `!`. Use the type
that describes the delivered change, for example `fix(sdk): update the reviewed runtime pin` or
`perf(sdk): adopt faster job execution`. Do not label an SDK update only `build:`, `chore:`, `ci:` or
`docs:`; hidden maintenance types can leave a delivered SDK change without a release PR. Ordinary
docs, CI and maintenance PRs keep their appropriate conventional types, and the release bot's
`chore(main): release ...` title is valid when it does not change the SDK profile. A breaking SDK
change still uses `fix(sdk)!:`, `perf(sdk)!:` or `feat(sdk)!:`.

Releases, release tags and merging release PRs are manual human actions. A passing title check or
an open release candidate PR does not authorize an agent to publish or cut a release.

Release assets are only the installers CI builds from the release's own source
(`.github/workflows/installers.yml`) and their metadata: exactly the installers selected by `profiles/installer-release.json`, their
`.sha256` files, `SHA256SUMS.txt` and `RELEASE-ASSETS.json`. The one later addition is
`SHA256SUMS.txt.minisig`, which the user makes offline with `tools/sign_release.py` and their own
key. An installer may contain this repository's tooling and source and the pinned ps3recomp source;
never a built launcher or engine (`MagRecomp`), generated or lifted sources, firmware, or anything
else derived from game files. Never attach anything else to a release, and never commit installer
builds. The current `windows-v212` release policy permits only Windows x86_64 with a 2.12 kit.
Previews retain all three hosts; historical tags without a policy retain the original three-host release set.

Release signing keys belong to the user alone. Agents never create, read, copy, ask for or handle
them or their passwords, and never run `minisign -G` or `-S` with a real key. Tests and CI preview
runs use throwaway keys made at run time, which are never committed or uploaded.

## Start from current main

Before a new feature or agent task, fetch `origin main`, inspect the working tree, and fast-forward a clean `main` checkout with `git merge --ff-only origin/main`. Create focused PR branches from that updated main. Never use a historical feature branch, unpublished SDK checkout, or temporary linked objects as an implicit baseline. Preserve existing edits and indices; use an isolated checkout from current main when necessary. Reconcile against freshly fetched main before publishing.

`profiles/framework.json` is the single source of runtime and lifter pins. Use `tools/fetch_ps3recomp.py` to obtain those exact revisions. SDK changes require source, applicable synthetic checks, and an explicit pin update; do not bypass revision checks by adding local commits to allowlists. Keep required build and launch defaults versioned with the feature. Diagnostic captures and experimental rendering options remain opt-in.

- When you add, remove or change a ps3recomp switch mag-recomp sets (a compiled runtime default, a
  packaged supervisor's environment, a player setting or a CMake option), update
  [docs/ps3recomp-flags.md](docs/ps3recomp-flags.md) and run `python3 tools/check_ps3recomp_flags.py`.
  When you move the runtime pin, also run it with `--runtime local/ps3recomp-runtime` and review the
  runtime's new opt-in switches for ones worth an A/B run.
