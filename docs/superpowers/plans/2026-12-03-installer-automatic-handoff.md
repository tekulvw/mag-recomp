# Automatic installer download and handoff implementation plan

> Execute the already approved launcher-update design. The user explicitly directed continuation with controlled test payloads, throwaway keys, and macOS plus Windows tests; Windows and k8s access are allowed when needed. No further design approval is required for this scope.

**Goal:** Connect Update now to a verified installer download, extraction, detached installer update and relaunch, with bounded synthetic acceptance on macOS and Windows.
**Spec:** docs/superpowers/specs/2026-11-28-launcher-updates-design.md, sections 3–5, Tests and phase D.
**Architecture:** Retain the portable C++ checker and native supervisors. Add streaming transport/download, a supervisor-side verifier/extractor/launcher, and Python installer handoff arguments. Reuse the existing journaled update and session guard.

## Constraints
- Production keys stay empty until the human supplies public keys; no real private keys or releases.
- Tests use loopback fake metadata and locally signed synthetic release-shaped installer archives. Updater traffic must stay on the loopback fixture origin, without production endpoint fallback. The user subsequently authorized Python dependency downloads; use the exact hash-pinned PyPI wheels in an isolated environment. GitHub reads, fetches, pushes, PRs and hosted CI are now prohibited pending a new instruction. Windows access is explicitly allowed; cluster changes require existing-owner coordination.
- Preserve installations, game sessions, accounts and services. All actual client packages must be installer-built; synthetic fixture executables are not gameplay qualification.
- Production validation remains strict: stable tag and source binding, signed sums, hash/size limits, private staging, exact inventory, no links/path escapes, re-verification immediately before executing.
- Supervisor and Settings exchange a single per-launch request path via MAG_UPDATE_REQUEST, plus MAG_UPDATE_INSTALL_ROOT and MAG_UPDATE_CACHE from the trusted parent. Request JSON schema_version1: tag, archive, archive_sha256, archive_size, sums_sha256, source_revision, output, from_version. Keys/config are never trusted from this request.
- Download cache contains <tag>/<archive>, SHA256SUMS.txt, SHA256SUMS.txt.minisig. Supervisor independently receives build-bound Config and installed root, compares request output/from_version, re-verifies all bytes and provenance.
- Dedicated Settings result code4 means update requested, distinct from Play0, Cancel3 and game handoff90. The supervisor launches the installer then exits to release locks. Installer waits at most60 seconds and independently takes the existing guard.

## Task 1: Streaming transport and portable downloader
- [x] Add bounded streaming GET to the platform transports; keep existing portal behavior.
- [x] Add player_update_download.{h,cpp}: resumable .part, progress/cancel, exact expected hash/size, allowed redirects, retained verified metadata and atomic ready request. Re-fetch and verify the consented release tag; do not silently choose a different release.
- [x] Red/green synthetic fake-transport and loopback cases: cancel/resume, Range206 validation/200 restart, wrong size/hash/signature/tag, redirect refusal, no external fallback.

## Task 2: Installer process handoff
- [x] Add update --from-version --expect-version --expect-source --wait-pid --relaunch; validate frozen provenance and old version before waiting/updating, bounded wait, current normal update function, detached relaunch on success or safe rollback.
- [x] Tests use synthetic folders/processes and injected build boundaries; fail before changing files on mismatches/timeouts. Preserve target/build/input selection; unsupported targets fail explicitly.

## Task 3: Supervisor verification, extraction and detached launch
- [x] Add player_update_install.{h,cpp} and Windows C bridge; independently validate request against parent Config/root and signed cache bytes.
- [x] Use system extractor only on verified archive; preflight members before extraction, then validate exact ordinary-file inventory/provenance/modes and macOS codesign. Bound extraction/time and reject malformed paths/links/collisions/oversized payloads.
- [x] Wire all three generated supervisors, preserving session ownership and normal desktop environment; Windows child must outlive job cleanup. Pass version/source/PID/relaunch arguments safely, without shell interpolation.
- [x] Red/green synthetic handoff, hostile archive, changed cache, wrong provenance, detached survival tests.

## Task 4: Settings and package integration
- [x] Background Download controller in three Settings UIs: progress, Cancel/Retry, ready exit4, no downloads in in-game settings. Thread lifetime must survive window close safely, with no background handoff after cancellation.
- [x] Add CMake/source packaging integration for the new portable code and supervisor dependencies. Update docs/flag inventory as applicable.
- [x] Verify connected success/cancel/failure/rollback flow with throwaway keys on macOS and Windows, using separate temporary test roots and existing tools. Check Windows process ownership first; preserve ir212 and Mac existing installations.
- [x] Focused tests, affected installer suite, public-tree/whitespace checks, final independent review, source commits. Record any remaining platform/real-client acceptance gap honestly.

## Verification and remaining acceptance boundaries

The bounded synthetic mechanism is verified, with no original game inputs, MAG launches,
production signing keys, public release endpoints or hosted CI test runs:

- The macOS updater suite ran 34 tests successfully (6 platform skips), and a later focused
  checker run passed the result-notice UTF-8 preservation regression.
- A real cached-tools PyInstaller 6.22.3 onefile payload completed all five connected transaction
  cases on macOS. That fixture uses the Linux archive layout; the actual signed macOS ZIP app
  layout and codesign refusal are tested separately in the 11 core extraction checks.
- Native Windows checks passed: checker 8, downloader 3, supervisor bridge/extraction 5,
  connected source-bootstrap transaction 5, and a withdrawn real Tk window 1. After the user
  authorized Python dependency downloads, a real Windows PyInstaller onefile payload passed
  all six connected cases in 25.526 seconds, including the bundled-Tk update window kept
  withdrawn throughout. The native tests preserve Unicode paths, desktop environment, job
  survival and strict cache ACLs. Final checks found no owned fixture process remaining.
- The cached Linux container ran 34 updater tests successfully (7 platform skips), with
  `--network=none`, a read-only source mount, and bounded CPU/memory.
- The affected installer suite ran 429 tests successfully (25 platform skips). The subsequent
  strict notice-schema regression passed in the focused 13-test handoff suite.
- SDL panel and Windows syntax checks ran five tests successfully (3 platform skips).
  The generated update-enabled macOS supervisor compiles and verifies a synthetic package;
  the Windows generated supervisor also cross-links. Public-tree, flag inventory and whitespace
  checks pass.
- The unchanged macOS native settings layout fixture fails its frame-containment assertion at
  `tests/player_settings_window.m:97` in this host context. An untouched archive of main at
  `7716043411061ea5ce0e1eecac270a7e5e53d80a` reproduces the same failure.

The initial Windows source-bootstrap qualification is now complemented by actual frozen-payload
acceptance. On December 3 the user authorized Python dependency downloads and clarified that
GitHub interaction remains prohibited. Seven Windows wheels were downloaded from PyPI with
exact requirement hashes, then installed offline into an isolated fixture environment using
Python 3.12.10 and PyInstaller 6.22.3. All six frozen-payload cases passed. The GUI case verified
that both `_tkinter` and the Tcl library came from the extracted frozen bundle, with no window
mapping. A test-only process-lifetime race found in the first run was fixed by waiting for the
recorded child and matching onefile-parent creation identities before temporary-tree cleanup;
production updater code was unchanged. The portable pipeline also passes (six tests, one
Windows-only GUI skip). This follow-up is committed locally without further GitHub interaction.
The preserved installer-built 2.12 packages were not used or changed. This main-based work does
not add 2.12 retail-target adaptation or qualify any real MAG client. Production keys remain empty,
releases remain manual, and the wider phase-D Skip/Go-back/report UI is outside this bounded
automatic-download/handoff step. Test logs and source-bound receipts are kept privately under
`local/` and the dedicated Windows fixture tree.
