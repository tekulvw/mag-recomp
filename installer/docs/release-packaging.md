# Installer packaging and releases

CI builds one frozen installer per supported host, natively on that host: Windows x86_64 on
Windows, macOS arm64 on macOS, and Linux x86_64 on Ubuntu 24.04. Each installer is a PyInstaller one-file executable that embeds CPython, Tcl/Tk, this
directory's fixed source registry and the source kit; players need no Python.

The platform defaults are the release target table, `RELEASE_TARGETS` in
`.github/scripts/check_release_kit_targets.py`:

| Host | Kit target | Server world |
| --- | --- | --- |
| `windows-x86_64` | `retail-v2.12` | `play212.magtest.online` (separate 2.12 world) |
| `macos-arm64` | `retail-v1.0` | `play.magtest.online` (v1 live) |
| `linux-x86_64` | `retail-v1.0` | `play.magtest.online` (v1 live) |

`player_build.PLATFORM_RETAIL_TARGETS` holds the same table for
`prepare_player_kit.py` without `--target`, and a test keeps the two equal.
release-please's call passes no target, so a release ships exactly this table. The
kit job asks the script for each host's target (`--print-release-target`). It fetches
the 2.12 SDK roles (`lifter-ppu-v212`, `runtime-v212`) whenever any kit holds retail
2.12, and prepares every kit with an explicit `--target`. A manual run can choose one
`retail_target` for every kit, for untagged preview kits. Each kit holds the SDK
checkouts of its own target only, so an installer builds exactly that target. The wizard
and CLI start new installs on it. A Windows kit moves an existing retail 1.0 MAG to 2.12
through a guided update that keeps `home/`, logs and the previous version (Go back).

The kit job's **Tagged builds ship the release target table** step
(`.github/scripts/check_release_kit_targets.py`) reads the host and target each
prepared kit recorded. It fails a tagged build unless there is exactly one kit per host
and each holds its table target. The manual workflow's `allow_preview_release_target`
input overrides that check. It is off by default and release-please never sets it; only
a maintainer deliberately shipping some other set should set it. The kit step also logs
each kit's target and compressed size. A kit must stay within the 128 MiB kit budget
(`releasing.py`); the Windows 2.12 kit was about 71 MB. This policy prepares artifacts;
the human reviews live behavior and cuts every release.

## What an installer contains

- The files listed in `SHIPPABLE_FILES` (`mag_installer/distribution.py`), staged from a clean copy;
  nothing else in the repository is scanned into the stage.
- `release/native-kit.tar.gz`: this repository's `src/`, `tools/`, `cmake/`, `profiles/*.json` and
  top-level build files, plus the target-specific ps3recomp checkouts at the commits pinned in
  `profiles/framework.json`. `release/player-build.json` binds it by size and SHA-256 and names the
  one host the installer is for.
- Python, PyInstaller and packager license notices, `PROVENANCE.json` and a per-member
  size/SHA-256/mode `INVENTORY.json`.

Never: game files, firmware, decrypted executables, generated or lifted sources, a built launcher
or engine, logs or captures. Everything derived from game files is produced on the player's
machine.

## Kinds and names

- `preview`: pull requests and pushes to `main`. Version `preview-<run number>`; archive
  `mag-installer-preview-N-<target>-preview.zip`. Kept as workflow artifacts only.
- `release`: built when release-please creates a release. Version is the release tag
  (`vX.Y.Z`), the repository must be `tekulvw/mag-recomp`, and the frozen launcher must have
  passed its smoke checks. Archive `mag-installer-vX.Y.Z-<target>.zip`.

Linux archives use `.tar.gz` instead of `.zip` to preserve executable permissions.

Each archive has an exact `.sha256` companion. `verify-set` checks the complete per-target set,
writes `SHA256SUMS.txt` and `RELEASE-ASSETS.json`, and `scripts/publish_release.py` re-verifies
the set and attaches it to the existing release without replacing or deleting any asset. The user
later adds one more asset, `SHA256SUMS.txt.minisig`, offline ([Signing a release](#signing-a-release)).
`RELEASE-ASSETS.json` does not list it, because it is made after the manifest.

## CI flow

`.github/workflows/installers.yml` is called by the release-please workflow when a release is
created (release events made with the workflow token do not start other workflows), and runs on
its own for pull requests and pushes to `main`:

1. **kit** (Linux): `tools/fetch_ps3recomp.py`, then `scripts/prepare_player_kit.py` writes the kit
   and a manifest per host.
2. **windows**: unit tests; a clang-cl compile check of MAG's sources and the pinned runtime
   (synthetic header only); the installer's own toolchain route (Build Tools detection, managed
   downloads, managed CMake/Ninja building the runtime library, the `MAG.exe` supervisor); then
   the frozen build, smoke checks and a readiness check of the extracted executable.
3. **macos**: unit tests, frozen build, smoke checks and readiness check.
4. **linux**: unit tests, pinned runtime and MAG source compilation with synthetic headers, native
   supervisor relocation/handoff tests, frozen build, smoke checks and readiness check.
5. **verify** (`main` only, since it needs the macOS installer): the same `verify-set` check a
   release runs, on the preview set. It then makes a throwaway minisign key in `$RUNNER_TEMP`
   (`minisign -G -W`, no password), signs the preview set with `tools/sign_release.py`'s local mode
   (`mag-recomp preview preview-N source <commit>`), and runs `verify-set --public-key` with that
   key. Nothing is uploaded and the key is deleted with the job.
6. **publish** (releases only): `verify-set` and `publish_release.py`.

The kit and its per-host `release/player-build.json` are not part of the fixed source registry:
each installer's kit manifest must name that installer's own target and match its kit's size and
SHA-256, and a release installer must carry one. The registry digest is therefore the same for
every host and matches the release checkout.

To rebuild and attach installers for an existing release (for example after an attach failure),
run the **Installers** workflow by hand from `main` with that release's tag. The kit is built from
the tag's source; the installer tooling and CI scripts come from the commit that runs the workflow,
and each archive records both in `PROVENANCE.json` (`source_revision`, `tooling_revision`).

Smoke checks run the frozen executable with an empty program `PATH`: `--help`, `status`, the
synthetic installation, the player build's job-count check and, when the embedded kit has it,
Prepare 2.12 with an empty synthetic disc, which must reach the kit tool's own missing-file check.

Prepare 2.12 loads the kit's `tools/prepare_v212_install.py` into the frozen interpreter
(`IN_PROCESS_TOOLS` in `mag_installer/releasing.py`). PyInstaller bundles only what the installer
itself imports, so the build reads that tool's imports, from the checkout and the embedded kit,
passes them as hidden imports and refuses the executable if its archive lacks one. Such a tool
may import only the standard library. Installers v0.17.0 to v0.18.0 shipped without
`xml.etree.ElementTree`, so their Prepare 2.12 failed with `No module named 'xml.etree'`.

A checksum inventory is integrity metadata, not a signature: installers
are unsigned, so macOS Gatekeeper and Windows SmartScreen warn on first launch.

## Update signing keys

`profiles/update-signing.json` (at the repository root) lists the public keys that may sign a
release's `SHA256SUMS.txt` ([launcher updates](../../docs/superpowers/specs/2026-11-28-launcher-updates-design.md#release-signing)).
It ships with no keys, so nothing checks or requires a signature until the user adds them:

```json
{
  "schema_version": 1,
  "repository": "tekulvw/mag-recomp",
  "keys": [
    {"id": "<release key id>", "role": "release", "public_key": "<release key line>"},
    {"id": "<recovery key id>", "role": "recovery", "public_key": "<recovery key line>"}
  ]
}
```

Each `.pub` file minisign writes has two lines:

```
untrusted comment: minisign public key 0123456789ABCDEF
RWQ...(56 base64 characters)
```

- `id` is the hex key id at the end of the **first** line (`0123456789ABCDEF` above), copied as it is. minisign drops leading zeros, so it can be shorter than 16 digits.
- `public_key` is the whole **second** line, exactly as written.
- `role` is `release` for the key that signs releases and `recovery` for the offline recovery key.

Only public keys go here. A `.key` file is the secret half: it never enters the repository, CI, an
agent session or a GitHub secret. `tools/check_public_tree.py` refuses minisign secret keys and a
`.key` file beside a `.pub` file.

The list is checked strictly (`mag_installer/minisign.py`, `load_trusted_keys`): only the three
top-level fields and the three per-key fields; `id` must be the key id that the `public_key` line
embeds; roles are `release` or `recovery`; ids and keys are unique; at most two keys per role and
four in all (room for a rotation). Signatures must use minisign's prehashed `ED` algorithm (the
default since minisign 0.11); the legacy `Ed` algorithm is refused.

## Signing a release

One signature covers a release: `SHA256SUMS.txt.minisig`, a minisign signature of
`SHA256SUMS.txt` (which holds the three archives' SHA-256 hashes). Its trusted comment is exactly
`mag-recomp release vX.Y.Z source <40-hex commit>`, so it cannot be replayed under another tag or
mistaken for a preview signature (`mag-recomp preview preview-N source <commit>`). Players can
check it by hand with `minisign -V -p mag-release.pub -m SHA256SUMS.txt`.

The private key never leaves the user's computer: there is no CI secret and no signing job. Agents
never create, read or handle the keys (AGENTS.md). After CI has attached the installers to a
published release, the user runs, from a checkout of `main` on their own computer:

```sh
python3 tools/sign_release.py --tag vX.Y.Z --key "$HOME/mag-release-signing/mag-release.key"
```

1. It refuses a `--key` inside the repository working tree and refuses to run while
   `profiles/update-signing.json` lists no keys.
2. It downloads `SHA256SUMS.txt` and `RELEASE-ASSETS.json` with
   `gh release download vX.Y.Z --pattern SHA256SUMS.txt --pattern RELEASE-ASSETS.json` into a new
   temporary folder (the repository is the one `profiles/update-signing.json` names).
3. It checks that `RELEASE-ASSETS.json` names exactly this tag and `kind: release`, that its hash
   and size for `SHA256SUMS.txt` match, and that `SHA256SUMS.txt` holds exactly the three platform
   archives of this tag with the manifest's hashes. The source commit comes from
   `RELEASE-ASSETS.json`'s `source_revision`.
4. It prints the lines to be signed and the trusted comment. Compare them with the CI run if in
   doubt.
5. It runs `minisign -S -s <key> -m SHA256SUMS.txt -x SHA256SUMS.txt.minisig -t "mag-recomp release
   vX.Y.Z source <commit>"` (adding `-H` for minisign older than 0.11, so the signature is always
   prehashed `ED`). minisign asks for the password itself; the script never opens the key file or
   reads a password.
6. It verifies the new signature with the committed public keys.
7. Without `--upload` it stops there and prints where the signature is. With `--upload` it hands
   the file to `publish_release.py --signature`, which checks the release again (published,
   mutable, exactly the verified set, no signature yet, sizes and digests matching
   `RELEASE-ASSETS.json`), verifies the signature over the release's own `SHA256SUMS.txt`, and runs
   `gh release upload vX.Y.Z SHA256SUMS.txt.minisig` without `--clobber`. A release is signed once;
   the signature is never replaced.

```sh
python3 tools/sign_release.py --tag vX.Y.Z --key "$HOME/mag-release-signing/mag-release.key" --upload
```

Until a release is signed, launchers that check for updates ignore it. If the user later turns on
GitHub's immutable releases, signing has to move before publication.

### Adding the public keys

The user creates two keys offline (the spec's
[key steps](../../docs/superpowers/specs/2026-11-28-launcher-updates-design.md#release-signing)):
`mag-release` and a separately stored `mag-recovery`. Then, in a pull request:

1. `cat mag-release.pub mag-recovery.pub`.
2. For each file, add one entry to `keys` in `profiles/update-signing.json`
   ([Update signing keys](#update-signing-keys)): the hex key id after
   `minisign public key` on the first line as `id`, the second line as `public_key`, and the role
   (`release` or `recovery`).
3. Run `python3 -m unittest tests.test_minisign` from `installer/` (it loads the committed list)
   and `python3 tools/check_public_tree.py`.

### Key rotation

Launchers accept a signature from any key in the list they were built with. To rotate the release
key, a release signed with the current key ships a list with the new key; later releases are signed
with the new key. If the release key is lost or leaked, sign the next release with the recovery
key (`--key .../mag-recovery.key`) and drop the old release key from the list in that release;
add a new release key there too. Launchers built before the recovery key was listed need one manual
installer download.

## Commands

```sh
python3 scripts/release_installer.py check --version VERSION [--preview]
python3 scripts/release_installer.py stage --output PATH
python3 scripts/release_installer.py build --output PATH --version VERSION [--preview]
python3 scripts/release_installer.py verify --artifact PATH
python3 scripts/release_installer.py verify-set --directory PATH --version VERSION --source-revision COMMIT [--preview [--public-key THROWAWAY.pub]]
python3 scripts/publish_release.py --directory PATH --tag TAG --source-revision COMMIT   # CI publish job, GH_REPO set
python3 scripts/publish_release.py --signature SHA256SUMS.txt.minisig --tag TAG         # one later upload, GH_REPO set
python3 ../tools/sign_release.py --tag TAG --key PATH [--upload]                         # the user, offline
```

`verify-set` accepts the set with or without `SHA256SUMS.txt.minisig`. When it is present, the
signature must verify over `SHA256SUMS.txt`: for a release with a key in
`profiles/update-signing.json`, for a preview only with the `--public-key` given (which a release
refuses), and its trusted comment must name this kind, version and source commit.

`INSTALLER_SOURCE_REVISION` supplies the full source commit and `EXPECTED_TARGET` must equal the
native host. Build-only pins (PyInstaller and its dependencies, with wheel hashes) are in
`requirements-release.txt` and `release/packager-lock.json`; install them with
`--require-hashes --only-binary=:all:` in an isolated environment.
