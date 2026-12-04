# Remaining updater controls and 2.12 integration

> Implements the already approved launcher-update design. The user explicitly directed “do 1 and 2”: finish remaining phase-D features, then integrate the completed updater with 2.12. No additional design or routine implementation approval is needed.

**Goal:** Add Skip this version, confirmed previous-version restore from startup Settings, and privacy-bounded update-failure reports; integrate the reviewed updater with the current 2.12 source line.
**Spec:** docs/superpowers/specs/2026-11-28-launcher-updates-design.md, Prompt, Go back to the previous version, Failure reports, and Tests.
**Baseline:** refreshed public main 9210bc98e6100517749e2c017af0eb6d6f02a1a1. The current 2.12 integration branch is codex/retail-v2.12 at f330924938098a52ec6b7a881bf3f73acefc97c2; fetch again before publication. Private main is fetched and inspected; preserve its existing dirty mag-recomp submodule and native index.

## Constraints
- Production signing keys remain empty. Never handle real private keys/passwords, create release tags, merge release PRs or publish releases.
- All tests are synthetic and use loopback fixtures and throwaway keys. Python dependency downloads are authorized. Actual client/game qualification is a separate milestone and must use installer-built packages; preserve the December 2 installations, inputs and receipts.
- Public source changes use focused PRs. Shared work starts on current main; the explicit 2.12 adaptation uses the freshly fetched current integration line, preserves its target-specific source and reviewed SDK pins, and never substitutes old lab objects.
- Preserve private history, existing sessions, accounts and services. No deployment, game launch or real portal report is required.

## Interfaces and ownership

### Skip and Settings controls
- Extend update::State with a canonical skipped tag and Checker::skip_version(). Automatic banners stay hidden for that version or older; Check now and the Updates row retain the verified offer and Update now action. Preserve skip choices across concurrent refreshes and clear inappropriate old-version cache state safely.
- Add Skip beside Later in macOS, Win32 and SDL, cancelling any active download before recording the choice.
- Add a startup-only confirmed Go back action in Updates. Use the new restore API below and the existing UpdateRequested result 4. Explain that settings remain and older versions may ignore newer options.
- DownloadController must relinquish its ready-request path only when no worker is active before an externally prepared restore request is published. Cover destructor/cancellation ownership so an old worker/controller cannot remove the restore request.
- UI implementation owns src/player_update.{h,cpp}, player_update_ui.{h,cpp}, all Settings UIs/bridge/text, CMake player links, and affected checker/controller/Settings tests.

### Restore engine
Create src/player_update_restore.{h,cpp}, with:
```
struct RestoreOffer {
    bool available = false;
    std::string version, previous_receipt_sha256, request_json, error;
};
RestoreOffer restore_offer_from_environment();
bool prepare_restore_from_environment(const RestoreOffer& consented, std::string& error);
```
The UI reads available/version/error; the other fields are an opaque, bounded consent snapshot. Offer lookup and request publication are local and non-networking. Recheck the exact consented previous receipt and installer reference before publishing.
- Keep a bounded per-installation reference to the last independently verified cached installer. Bind it to the trusted installation root; protect paths, atomic writes and unknown files. Do not use request-provided keys or configuration.
- Extend the supervisor request protocol explicitly for restore. Independently reverify signed cached bytes, installer provenance, installed version, previous-version receipt identity and paths before launching. Refuse stale/changed/unsigned/unknown requests. Existing schema-1 forward updates remain supported.
- Extend the bound Python handoff/CLI for restore, keeping installer-release/source binding distinct from the intended previous-app version. Validate again before mutation and use player_build.update(..., restore_previous=True), existing locks/journal/receipts and safe relaunch. Do not weaken ordinary manual restore or forward-update validation.
- Preserve forward/backward toggling through the kept previous app when the recorded installer remains trusted. Offer nothing when the cache or previous receipt is absent/invalid.
- Restore implementation owns player_update_install.*, new restore files, native_package* source-copy/build integration, installer CLI/update_handoff.py and focused tests. It does not edit Settings or player_build.py.

### Failure reporting
- Implement a Python metadata-only failure recorder and integrate it into normal player_build.update so manual and bound updates share the existing transaction. Capture only platform, from/to versions, bounded journal phase, a whitelisted error class and bounded stage durations. Exclude paths, filenames, raw error/log text and credentials. User cancellation is not a failure report.
- Persist diagnostics safely without altering app/game/settings state or overwriting unknown files. Respect existing preflight/rollback guarantees; use a documented fixed diagnostic path discoverable by the next supervisor.
- Extend the existing reports queue/lifecycle with update_failed metadata. Honor send_reports, linked account, MAG_REPORTS=0, daily limits, queue limits and one-time consumption. The installer never contacts the portal; normal supervisor reporting sends at the next start.
- Confirm the portal report schema accepts the trigger. Identify any needed source-only backend compatibility change; do not deploy or contact the real endpoint.
- Reporting implementation owns player_reports.*, new installer/mag_installer/update_reporting.py, player_build.py, paired Python distribution registries and its tests. Coordinate if any source-copy list needs an addition; prefer existing report sources to preserve default packaging.

## Tasks
- [x] Add red/green skip persistence, refresh-race and all-three-UI coverage.
- [x] Add red/green restore consent/cache/receipt security, journal/rollback, controller ownership and Settings confirmation coverage.
- [x] Add red/green failure metadata, privacy, opt-out/account/rate-limit/consumption and report-queue coverage.
- [ ] Run critical affected checks, a focused independent final review and normal source CI; integrate the shared main PR without any release.
- [x] Prepare a separate clean 2.12 integration checkout from freshly fetched source. Backport the reviewed updater changes selectively, preserving target-aware packaging and current pins.
- [x] Extend target_update_options to recognize actual 2.12 runtime metadata and forward retail_target='retail-v2.12'. Reuse remembered source/firmware/decryption/PKG selection and generic additional-package receipts; never silently fall back to v1.
- [x] Test synthetic 2.12 normal/automatic update and restore, input-selection preservation, missing-input refusal and target mismatch on macOS and Windows. Keep actual client acceptance separate.
- [ ] Review and integrate the focused 2.12 source PR; record exact source/tool/test identities and remaining qualification limits.

## Review focus
- Skip while a background check or download completes must persist the user choice and cannot hand off.
- Restore must never execute arbitrary cached files, change a different installation or swap a different previous version than the confirmed one.
- An inactive old DownloadController must not delete a newly prepared restore request on destruction.
- Failure telemetry must remain metadata-only even when exceptions, journal fields or stage events contain paths/tokens; disabled/unlinked reports must not be uploaded.
- Backport conflicts must preserve 2.12 target/input/package semantics, keep the exact reviewed SDK pins and retain the working default-off behavior.

## Verification and qualification boundary

The affected installer suite passes 441 tests (25 platform/tool-dependent skips). Native Windows updater coverage passes 38 checks, and nine connected scenarios pass with the actual frozen PyInstaller executable, including forward update, restore in both directions, stale consent, cancellation, timeout and rollback/relaunch. Updater Settings controls pass on macOS, SDL and a private Windows desktop. Existing full-window sizing assertions on this macOS host and the private Windows desktop also reproduce on unchanged main; no layout behavior is changed here.

The 2.12 synthetic transaction suite checks canonical target inference, remembered local source/decryption/firmware/package choices, missing-input refusal and previous-app restoration. Its framework profile remains byte-identical to the reviewed 2.12 integration base. These checks do not qualify an actual game installation or a live match. Production signing keys remain empty.

The required portal trigger/schema migration is source-only in mag-recomp-server PR556, reviewed and merged as b36a563984c2bbf74e14a1abdd00e9816e6cd6b0. No migration is applied to a live database by this work.

## 2.12 integration identity

This branch applies the reviewed recovery/Later and download/handoff work to target base f330924938098a52ec6b7a881bf3f73acefc97c2, followed by the shared completion implementation published in PR426 (source 8c925ce0bbea632de4cfa7a4d36a4c06d464b301) and target-specific option/receipt handling. The framework profile SHA-256 remains 15dc215328a87b811724dc916d6afddbde386a38e4c02da9fe140e6e2b905ba0; runtime-v212 remains 38213430b5d55644d0af64ebefe3b3b2b465f5a0. Eight target-specific synthetic tests pass on both macOS and native Windows; the build boundary is mocked and no original game inputs are used.
