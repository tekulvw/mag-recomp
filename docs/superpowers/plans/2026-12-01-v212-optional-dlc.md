# Optional original 2.12 DLC preparation

The base update deliberately excludes optional DLC. Native Raven Interdiction testing reached the squad screen but failed loading the absent map archive. Add an explicit local `dlc` recipe mapping for original extracted Interdiction/Escalation packages. Verify their entire known file sets against public identity metadata, stage only original USRDIR payloads into the existing HDD layout, and bind selected packs in package metadata and functional-session verification. Original metadata must not overwrite the base update. No downloads, license synthesis, binary patching, SDK/default change or automatic release.

Use the existing isolated clone, branch `codex/v212-optional-dlc`, from freshly fetched integration6dbbfa4. Preserve old source/build receipts; data-only packaging may reuse those exact binaries. All game data, logs and captures stay private.

- [x] Reproduce native missing-map failure and correlate package input scope.
- [x] Add expected-failing synthetic checks for complete identity verification, source mutation, collisions, unknown/private inputs and default-off behavior.
- [ ] Implement optional profile/config/package staging and session verification.
- [ ] Run affected checks; verify both original local DLC trees and stage a fresh private package through the normal recipe.
- [ ] Integrate focused source PR after applicable non-mac checks.
- [ ] Acquire fresh client/server window and retest Raven native entry/movement/respawn/capture.
