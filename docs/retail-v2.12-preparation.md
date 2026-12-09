# Prepare an offline US disc 2.12 installation

`tools/prepare_v212_install.py` assembles a separate BCUS98110 disc installation from
local inputs. It verifies all 355 original disc files, all 15 official update files,
the four patch PSARCs and their embedded dependency chain. The result is an offline
verified layout at APP_VER `02.12`, content level `489979`.

The installer also requires local game inputs: `prepare-v212 --updates` selects
an existing folder containing the original update PKG and all four patch archives.
It does not download game, update or DLC content. Project-source and build-tool
acquisition is separate; optional DLC continues to use complete local inputs.

**Windows retail 2.12 is a supported release target.** The Windows release installer
builds retail 2.12 natively from the prepared installation, for the separate public 2.12
server world. The macOS and Linux release installers stay on retail v1.0 for
`play.magtest.online`. Preparation itself does not change v1.0 build profiles,
decrypt or lift executables, configure an emulator or boot the game. No PS3 is needed,
and neither are the former game download servers, which no longer serve the update: you
supply every file. The installer's **Prepare 2.12…** button (or `mag-installer
prepare-v212`) runs this preparation for you; see the
[installer guide](../installer/README.md#retail-212-windows). Qualification notes are in
the [2.12 branch foundation and lift audit](retail-v2.12-branch.md).

## Inputs

A retail 2.12 build needs exactly these files, all from your own copy.

1. **The base disc:** an extracted, original US retail disc root, BCUS98110 (disc edition),
   containing `PS3_DISC.SFB` and `PS3_GAME/`. It must keep its original encrypted SDATs and
   SELF executables. All 355 disc files are checked against
   `profiles/retail-v2.12-inputs.json`, and a modified or decrypted disc tree fails
   verification. The tool accepts directories, not ISO or 7z containers; extract those
   beforehand.
2. **The firmware module:** the decrypted `libsre.prx`, exactly as a retail v1.0 build
   uses it. RPCS3's `--decrypt` writes it beside its `libsre.sprx`.
3. **The five update files**, in one folder:

| File | Bytes | SHA-256 | Role |
| --- | ---: | --- | --- |
| `UP9000-BCUS98110_00-MAGPATCH00000001-A0212-V0100-PE.pkg` | 36,198,816 | `428e422ef55955f8d6de4c9489250788d038c6e56bd9c5f9929358ce734670c3` | Official application update (2.12 executables and metadata) |
| `patch_r000000_445230.psarc` | 1,397,283,797 | `9039e71359bb253cc64ebcb0350e7ab511b62c3fcb48164d08328cf3be65f61e` | Content 0 → 445230 |
| `patch_r445230_465304.psarc` | 163,343,555 | `e257098c92b144c20fa8cb216ba48dbfd6d4ba749bb4ce6d28ed2312cbb8a7bc` | Content 445230 → 465304 |
| `patch_r465304_467225.psarc` | 684,130 | `2ab2276a7c0376d908f1233b5a867dabcfc6a2b18621970fc1b9a659582216eb` | Content 465304 → 467225 |
| `patch_r467225_489979.psarc` | 40,166,221 | `b5aa3361c57ba1c021b4caf705ba549b223a9503d77b282c7562c85237964b4d` | Content 467225 → 489979 |

4. **Your own RPCS3**, after preparation, to decrypt the three updated executables the
   installer names: `EBOOT.BIN`, `bin/mage_g.self` and `bin/libpace_g.sprx`. They become
   `EBOOT.elf`, `bin/mage_g.elf` and `bin/libpace_g.prx`. The installer never decrypts files.

**Or, instead of items 1 and 3: a complete disc-edition 2.12 installation** you already have,
as a folder or a `.zip` of one (`mag-installer prepare-v212 --complete PATH`, or the second
choice in **Prepare 2.12…**). It must hold three things, anywhere in the tree:

- the original disc folder (`PS3_DISC.SFB` and `PS3_GAME`);
- the installed 2.12 game folder `BCUS98110` (`PARAM.SFO` and `USRDIR` with the 2.12
  executables);
- the four PSARCs.

Two examples qualify: a disc dump beside an emulator's `dev_hdd0/game/BCUS98110`, and a
prepared layout from an earlier run. Every file the layout needs is checked against the same
identities, and other files are ignored.
- **Archives:** a `.zip` is read member by member, never unpacked as a whole. Names that are
  absolute or climb out of the archive are refused, and so are links, encrypted members and
  names that differ only by case.
- **Folders:** links in a folder are refused.
- **Edition:** the digital edition (`NPUA70126`) is refused as not yet supported. It has
  different executables and two differently sized PSARCs, and no verified per-file identities
  yet. The edition table `installer/profiles/retail-v2.12-editions.json` names each edition's
  title ID, status, identity profile and lift target, so another edition is added as data.
- **Decrypted files:** an emulator's PKG install can leave SDATs decrypted. Such files fail
  their identity; prepare from the original PKG instead.

Sizes and SHA-256 identities are pinned in `profiles/retail-v2.12-inputs.json` (and, for
the installer's immediate checks, `installer/profiles/retail-v2.12-updates.json`). Only
the disc edition is accepted: digital-edition copies of the first two PSARCs have the same
names but different contents, and they are rejected. These are the installed PSARCs, so
the earlier `.dlarc` transfer containers are unnecessary. Optional Interdiction and
Escalation DLC and their entitlements are outside this base update layout.

## Assemble

Use Python 3.11+ as for the rest of the repository. Fetch only the pinned runtime SDK
to obtain its existing PKG extraction helper. No keys are included in this tool.
Installing pycryptodome avoids the helper's much slower pure Python AES fallback.
The extraction subprocess has a three-minute limit and fails without finalizing an
installation if it times out.

```sh
python3 tools/fetch_ps3recomp.py --role runtime
python3 -m venv .venv
.venv/bin/python -m pip install pycryptodome
.venv/bin/python tools/prepare_v212_install.py assemble \
  --disc '/path/to/original-disc' \
  --patches '/path/to/patch-backup' \
  --update-pkg '/path/to/patch-backup/UP9000-BCUS98110_00-MAGPATCH00000001-A0212-V0100-PE.pkg' \
  --output 'local/retail-v2.12-install'
```

On Windows, use `.venv\Scripts\python.exe` and one command line or PowerShell
continuations. Extraction uses the interpreter running this command. All input and
output locations come from arguments; assembly and verification do not download files.
The default helper path is `local/ps3recomp-runtime/tools/pkg_extract.py` relative to
the repository. `--pkg-extractor` can point to another copy of that identical helper;
its source hash must match the shipped profile.

An already extracted, byte-identical official package tree can replace `--update-pkg`:

```sh
python3 tools/prepare_v212_install.py assemble \
  --disc '/path/to/original-disc' --patches '/path/to/patch-backup' \
  --update-tree '/path/to/extracted-update' --output 'local/retail-v2.12-install'
```

This alternative needs only Python's standard library. The extraction tree must have
`PARAM.SFO` and `USRDIR/` directly beneath it. RPCS3's installed tree can contain
automatically decrypted SDATs, which this byte-preserving profile rejects; use a raw
PKG extractor for this mode.

The output must be a new directory outside every input. The tool refuses existing
outputs and symlink inputs, checks every input identity, builds and verifies a staging
directory, then renames it into place. It copies only the known profile files, so
extra prepared ELFs or account files in an input directory are omitted. It never
hardlinks files. macOS uses independent APFS clones when available; other filesystems
need about 16.7 GB free for full copies, plus temporary PKG extraction space.

## Output and verification

```text
retail-v2.12-install/
  disc/
    PS3_DISC.SFB
    PS3_GAME/                       original disc, unchanged
  dev_hdd0/game/BCUS98110/
    PARAM.SFO                      official update metadata
    USRDIR/EBOOT.BIN                official 2.12 launcher
    USRDIR/bin/mage_g.self          official 2.12 engine
    ...                            all other official package files
    USRDIR/game.psarc.sdat          original disc settings archive
    USRDIR/patches/                 four PSARCs, retained as overlays
  installation-receipt.json
```

The disc retains its v1.0 files and metadata. The separate HDD update supplies 2.12
executables and metadata. The PSARCs are installed overlays, not binary patches to
apply directly to individual disc files. No user profiles, accounts, DLC licenses or
emulator configuration are created. The tool does not flatten this into a modified disc.

Recheck the installation at any time:

```sh
python3 tools/prepare_v212_install.py verify --install 'local/retail-v2.12-install'
```

Verification reads all 375 installed files against the shipped profile, checks the
patch manifests, rejects unexpected files and checks the receipt. It does not trust
hashes supplied by the receipt. The receipt explicitly records `runtime_verified: false`
and `native_v212_supported: false`: it describes the offline data set and layout only, not
a successful boot or server availability. Its fields and identity are unchanged, because
existing 2.12 builds bind their installation receipt by SHA-256. Native support is a
property of the build (Windows release kits), not of this data-set receipt.

Keep the installation and original inputs private. Back up the five input files and
their checksum manifest separately from the original disc.

## Additional local PKG folder

The installer accepts `build --target retail-v2.12 --packages /path/to/packages`
and the equivalent wizard field. Native build recipes use:

```json
"package_folder": "/path/to/packages"
```

Every immediate local PKG is inspected and extracted with the pinned helper into
private staging. Packages apply by filename, case insensitive; later packages
replace earlier game data in the new BCUS98110 HDD `USRDIR`. Exact executable
inputs and package-level metadata remain protected. The original base and PKGs
are preserved. Import happens before compilation; the final overlay happens after
base verification and records its additions/replacements in
`game/additional-packages.json`. There is no game-content download provider.
See the [installer guide](../installer/README.md#additional-local-pkgs) for ordering,
update continuity and supported input boundaries. The older extracted-package
recipe below remains supported.

## Include the Interdiction and Escalation mission packs

The base update above does not contain the DLC map archives. A complete mission-pack
installation also needs the original US `MAGPOWERPACK0001` (Interdiction) and
`MAGPOWERPACK0002` (Escalation) files. The native recipe accepts explicit local,
extracted package roots with `PARAM.SFO` and `USRDIR/` directly inside each:

```json
"dlc": {
  "interdiction": "/path/to/MAGPOWERPACK0001/pkg",
  "escalation": "/path/to/MAGPOWERPACK0002/pkg"
}
```

Use both entries when packaging the complete 2.12 client. The recipe verifies every
original file against `profiles/retail-v2.12-dlc.json`, then stages all 71 original
USRDIR payload files into `game/dev_hdd0/game/BCUS98110/USRDIR/`. It verifies the DLC
metadata without copying it over the base update's metadata. Selected pack identities
are recorded as `optional_dlc` in the package's runtime metadata, and Windows session
preparation verifies those selections and every packaged DLC file.

Inputs must be complete original extracted packages. Missing, changed, unexpected or
symlinked files and overlapping destinations are rejected. The packager copies local
files; it does not fetch packages, create licenses or change entitlement policy. DLC
payloads and extracted metadata stay private. Omitting `dlc` retains the base-only
package; the v1.0 recipe does not accept this field.

Set both local extracted package roots in the native build configuration before
packaging:

```json
"dlc": {
  "interdiction": "/path/to/MAGPOWERPACK0001/pkg",
  "escalation": "/path/to/MAGPOWERPACK0002/pkg"
}
```

Each root contains `PARAM.SFO` and `USRDIR/` directly. Packaging verifies every
original file against `profiles/retail-v2.12-dlc.json`, then copies the 71 combined
USRDIR payload files, including all six maps and their original audio, under
`game/dev_hdd0/game/BCUS98110/USRDIR/`. DLC package icons and PARAM.SFO are verified
but do not replace the base application's metadata. Selected pack identities are
recorded under `optional_dlc` in `resources/runtime.json`; source-only Windows
session preparation verifies the same selection and every packaged DLC payload.

Without this configuration the base-only package remains available. DLC inputs
are local and explicit: this does not fetch packages or create license data.
Keep all extracted files private. Native playtesting, account entitlements and
complete mode behavior are separate from byte verification.
