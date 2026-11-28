# Retail 2.12 installer support

The user approved implementing the outlined installer changes on the 2.12
integration branch with direct AWS S3 downloads. Main remains the v1.0 baseline;
releases and the final runtime acceptance/cutover remain manual.

## Distribution

Download the original PKG and four installed PSARCs from the bucket root at
`https://action-update-pkgs-035326208058-us-west-2-an.s3.us-west-2.amazonaws.com/`.
The bucket is in us-west-2 and anonymous reads are not yet enabled. Do not change
bucket policy, ask for credentials, package game content or require CloudFront.
Ship trusted sizes/SHA-256/dependencies from retail-v2.12-inputs.json in a small
installer catalog. Support a local folder with the same five verified inputs.

Use a content-addressed verified cache and resumable partial downloads. Validate
Content-Range/length on resume; restart safely when Range is ignored; reject
oversized/wrong-hash content; retain bounded partials across cancellation. Do not
treat ETag as a digest. HTTP exists only for synthetic loopback tests.

## Preparation and build

Keep disc and HDD update separate. Reuse the offline assembler, with progress,
cancellation and existing-output verification/reuse. Accept the v1 install's
PS3_GAME layout without inventing required original disc metadata; ask for an
original disc root when a missing profile input is actually required. Never
modify source files or mutate hard-linked bytes. Keep verified inputs private.

Executable decryption remains explicit through the user's RPCS3. The guide must
name updated EBOOT.BIN, mage_g.self and primary libpace_g.sprx, verify the resulting
ELF/PRX identities and reject libpacePrx_g as a substitute. Firmware stays local.

Add explicit retail_target='retail-v2.12', installation=<verified data root> and
pace_prx=<decrypted module> native config fields. The v1 config/default remains
byte-for-byte behavior-compatible. Use only framework-pinned SDK roles, including
the explicit optional lifter-ppu-v212 for this target; no experimental checkout or
runtime allowlist widening. Build the source-defined 2.12 original SPU/PACE path,
with no v1 splices/hooks/controls silently reused. Reject unsupported options.

Packagers on macOS/Windows/Linux must bind target/profile/receipt hashes and use
the HDD update executable paths and handoff guest path for 2.12. Package the disc
and HDD data together, preserve the normal MAG app identity and launch path, and
keep diagnostic capture/test environments out of player defaults. Mark 2.12 as
experimental until separate native acceptance is complete.

## Player flow and migration

Expose preparation/download/guide and explicit target build through CLI and the
installer UI. A failed/preparation-required result must retain the verified
downloads and usable previous MAG. Stage the matched app and game-data pair and
reuse the updater's session guard, journal, swap/recovery and previous-pair
rollback. Preserve home, logs, accounts, settings and unrelated files. Explicit
target/content profile binding separates build/lift caches and remembered inputs.

## Verification

Synthetic tests cover resume/restart/corruption/cancel, local-file validation,
assembly failure/reuse, target recipe and receipt rejection, all three package
contracts and matched data/app rollback. Run affected installer tests and public
boundary checks. CI performs platform compilation/source checks. Real-input
preparation and platform/game acceptance stay private and are reported separately.

## Alternatives

Direct S3 was selected by the user over a CDN/private-origin distribution. Local
files remain an equivalent input path. Flattening patches into the original disc
and distributing prepared/decrypted game files were excluded. RPCS3 decryption
guidance preserves the current policy rather than introducing automatic decryption.
