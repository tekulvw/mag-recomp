# Windows 2.12 release readiness implementation plan

> **For agentic workers:** Use superpowers:executing-plans. The user approved direct execution of this scope.

**Goal:** Qualify the real Windows upgrade and make release publication enforce the Windows-only first2.12 platform policy.

**Architecture:** Source-controlled release policy selects exact release hosts/game targets; previews retain all supported build hosts. Existing verifier/publisher/signing boundaries consume the same validated scope. Native checks use official released/main installer artifacts and private local inputs.

**Tech Stack:** Python, GitHub Actions, existing Win32 ownership harness.

**Spec:** `docs/superpowers/specs/2026-12-06-windows-v212-release-readiness.md`

## Global constraints

- Installer-only client builds; original data and private runtime evidence stay private.
- Releases/tags/release-PR merges and LIVE cutover remain human actions.
- Preserve original installations, indices, accounts and sessions; bounded exact-owned cleanup.

## Review focus

- Legacy source/manifest without a policy still means all three original hosts.
- Missing/extra/wrong-game-target artifacts cannot become an accepted release subset.
- Malformed, linked or unknown policy data fails before publication.
- Existing signing/source/version/no-replacement checks survive reduced release sets.
- Upgrade/rollback preserve the matched app/data pair and player state.

## Task1 — exact release policy

- [x] Add failing synthetic tests for Windows-only release verification/publication, three-host previews, historical fallback, unknown/empty/duplicate policy, missing/extra hosts, wrong retail target, and signed-set binding.
- [x] Implement the minimal shared policy parser and explicit subset-manifest schema in installer release tooling. Update the workflow to build/verify/publish only the selected release hosts while keeping previews on all hosts.
- [ ] Update asset-free source registry, release documentation and contributor policy; run affected synthetic checks/public-tree guard and create a focused PR from main.

## Task2 — actual installer upgrade and rollback

- [ ] Verify published/main Windows installer checksums and provenance; inspect Windows ownership and approved v1/local2.12 inputs.
- [ ] Build the isolated v0.16.0 baseline using its frozen installer and the normal managed cache.
- [ ] Preserve state/input identities; use the main frozen installer for the real2.12 in-place upgrade. Verify target/image/data/previous-pair/player-state receipts.
- [ ] Exercise normal native login/relaunch using fresh server readiness and the existing ownership harness, then verify rollback to the exact previous pair. Reapply the upgrade through the installer if needed for final match review.
- [ ] Add focused regressions and source fixes for concrete failures; publish results without private content.

## Task3 — final candidate

- [ ] Coordinate the server owner's production-policy/data compatibility result and isolated readiness.
- [ ] Complete one ordinary connected match and persistence check on an exact installer-built candidate; preserve prior mode evidence.
- [ ] Record remaining human live-review/cutover/release decisions; never publish a release automatically.
