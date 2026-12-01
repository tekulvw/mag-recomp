# Reviewed runtime source for retail 2.12

Native builds for the explicit `retail-v2.12` target select the optional
`runtime-v212` role in `profiles/framework.json`:

- Source commit: `38213430b5d55644d0af64ebefe3b3b2b465f5a0`
- Checkout: `local/ps3recomp-runtime-v212`
- Fetch explicitly: `python3 tools/fetch_ps3recomp.py --role runtime-v212`

This reviewed SDK main commit includes the command-lifetime semaphore timeout fix
and optional HDD file overlays used by 2.12 server settings. Both source PRs passed
Windows and Linux checks. Hosted macOS CI remains unverified; it does not gate
this integration. Native game acceptance remains separate from those checks.

This is a full source commit pin without a tag or release. Fetching it produces
a clean detached checkout. The default fetch continues to fetch the original
four roles and skips optional roles.

The role uses exactly the distinct path above. Fetch refuses symlink components
in that path, including its parents and Git metadata, before running Git or
creating directories. Use a canonical workspace path when fetching this role.
Its clean checks explicitly include all untracked files, independent of Git's
`status.showUntrackedFiles` configuration; 2.12 and candidate source validation
uses the same policy. The normal v1 runtime retains its existing tracked-only
clean check.

Select that checkout explicitly through the existing CMake
`-DPS3RECOMP_DIR=<workspace>/local/ps3recomp-runtime-v212` argument for a normal
2.12 build. This profile change adds validation authority and does not alter
CMake defaults or the experimental target gate.

The default `retail-v1.0` target retains the legacy `runtime` role at e01945e.
Its three runtime revision lists are unchanged. Generation pins are independent:
2.12 SPU generation still uses legacy runtime e01945e, PPU and PACE generation
use `lifter-ppu-v212` at e01945e, and firmware lifting uses dfa7073.

Normal 2.12 build receipts bind the exact selected revision and `sdk_role` to the
current framework hash. Probe and handoff validation recheck the clean source.
A handoff's target, role, commit and framework hash are checked against current
authority; changing its supplied revision list cannot grant a different runtime.

Explicit experimental candidates remain separate. They require the legacy
runtime baseline in both strict revision lists, source ancestry from that
baseline, exact SDK revision/tree, a source PR on the integration branch and the
exact current framework hash. Adding this role does not update or reauthorize
old candidate manifests. Existing private receipts and candidates must not be
silently rewritten to match a new framework.

The installer skips this named optional role on its legacy route. Its explicit
experimental 2.12 route bundles all five required SDK roles, uses `runtime-v212`
for both native links and validates the matching role/revision in packaged
receipts. SPU, PPU, PACE and firmware generation retain their independent pins.
Source integration and runtime acceptance remain separate: the pin and synthetic
tests do not claim native build or client acceptance.
