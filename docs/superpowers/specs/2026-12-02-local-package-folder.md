# Generic local PKG folder

The user selected a generic local PKG folder, automatic consumption of its PKGs,
and game-data replacements. No DLC-specific selection is needed in the new flow.

For explicit retail 2.12 builds, expose an optional Additional PKG folder in the
wizard, `build`/`update --packages`, and native recipe `package_folder`. Scan only
ordinary immediate `.pkg` files (case insensitive). Import every selected PKG;
wrong-target, malformed or unsupported contents fail visibly. Empty folders fail.
Apply packages by case-insensitive filename order; later packages win. This order
is an implementation choice, documented beside the picker and in CLI/docs.

Use the existing pinned SDK extractor in private, cancellable, bounded staging.
Reject traversal, duplicate/case-colliding members, unrelated targets and code
payloads. PKG metadata identifies the target and is recorded, not copied over base
metadata. Import USRDIR game data into the existing BCUS98110 HDD tree. Keep exact
launcher/engine/PACE inputs and their recomp identities protected.

Validate the pristine base first, import before compilation, and overlay only the
new final package using independent copies. The original base, original PKGs,
settings, accounts and existing app remain untouched. Record package identities,
order and each added/replaced file in a local receipt. Report replacements in
progress. Keep package selection on update; permit explicit removal. Builds use
the original base and PKGs, not an overlaid app as pristine base input.

Defaults remain unchanged without a selection; v1.0 rejects this option. Existing
local extracted-package recipes stay compatible. No downloads of game content,
new arbitrary ZIP/digital import support, game launches, SDK changes or releases.
