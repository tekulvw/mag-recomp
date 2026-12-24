# MAG installer

> **MAG local preparation and research tool**
>
> Inspect supported MAG game files, verify update and DLC inputs, and build a
> separate installation for personal use. Preparation preserves your original
> files and records the inputs used. Research references document package
> provenance and version history.
>
> **Local game files only.** Supply game, update and DLC files locally. The
> installer does not download game content. Project source and build tools may
> be downloaded separately.

See the [2.12 research sources and file identities](../docs/retail-v2.12-research-sources.md)
for package provenance, edition differences and checksums. These references do not
configure game-content downloads; preparation uses the local files you select.

## Retail 2.12 (Windows)

Each installer builds the version its kit holds. The Windows release installer builds
**Retail 2.12**, for the separate public 2.12 server world (`play212.magtest.online`). The macOS and Linux release
installers build **Retail 1.0**, for `play.magtest.online`. The window starts on that
version. When the kit holds only one version, the version list offers only that one, and
a note under it says so. A Windows installer holds no retail 1.0 build kit. Build retail
1.0 with the macOS or Linux installer, or with an earlier Windows release.

**Moving an existing retail 1.0 MAG to 2.12.** Choose the folder that holds your retail 1.0
MAG in the Windows installer. **Update MAG to 2.12** first asks for the prepared 2.12 files
(below). The update then replaces the app and game data together. It keeps `home/` (your
saves and settings) and `logs/`. It keeps the previous retail 1.0 app and its game data in
`MAG-build/previous`, so **Go back** (or `update --restore-previous`) returns to it. From the
command line, `mag-installer update --output /path/to/MAG` with this installer says which
files it needs. Add `--source /path/to/MAG-2.12-data` once they are prepared.

**Retail 1.0 and 2.12 on one computer.** To keep playing retail 1.0 as well, build 2.12 in
another installation location: both are called `MAG`, so a second one needs another parent
folder. Each MAG folder then holds its own app, game files, saves and trophies, system cache,
logs and waiting reports (`home/`, `logs/`), and its own build folder beside it. Outside the
MAG folders:

- **Settings.** 2.12 keeps its settings, account link, controls and update state in a
  `retail-v2.12` folder inside the retail 1.0 settings folder
  ([Where settings live](../docs/player-settings.md#where-settings-live)). Its first launch
  copies the retail 1.0 account link, name and choices once; after that, neither changes the
  other's.
- **Shared on purpose**, because their contents are keyed by what made them: the installer's
  cache (downloads, the build cache, the kept firmware copy, and `installs.json` with one entry
  per MAG folder), the update downloads (`MAG/updates` in the per-user cache folder), and on
  Windows the shader and pipeline caches in `%LOCALAPPDATA%\MAG\cache` (both versions' engines
  read each other's shaders).
- **On macOS** the two apps have separate identities (`local.mag.native` and
  `local.mag.native.v212`), so each keeps its own microphone and local network permission.

`installer/tests/test_target_coexistence.py` runs both packages' launchers with one shared
user folder and checks that neither writes the other's files.

**What you need for 2.12.** These are your own files. The installer never downloads game
content, and the former update servers are gone.

1. **Your original US disc, BCUS98110 (disc edition), extracted unmodified.** Use the
   folder holding `PS3_DISC.SFB` and `PS3_GAME/`, with its original encrypted SELF and
   SDAT files. The 2.12 update builds on this base, and preparation verifies all 355 disc
   files.
2. **The decrypted firmware module `libsre.prx`**, as for retail 1.0. RPCS3's `--decrypt`
   writes it beside its `libsre.sprx`.
3. **One folder holding the official 2.12 update files** (sizes in bytes; the
   [preparation guide](../docs/retail-v2.12-preparation.md#inputs) lists their SHA-256 values):

   | File | Bytes |
   | --- | ---: |
   | `UP9000-BCUS98110_00-MAGPATCH00000001-A0212-V0100-PE.pkg` | 36,198,816 |
   | `patch_r000000_445230.psarc` | 1,397,283,797 |
   | `patch_r445230_465304.psarc` | 163,343,555 |
   | `patch_r465304_467225.psarc` | 684,130 |
   | `patch_r467225_489979.psarc` | 40,166,221 |

   The PKG carries the 2.12 executables and metadata. The four PSARCs carry the content
   changes from the disc's level to 2.12 (content level 489979). The installer accepts the
   disc-edition PSARCs only: digital-edition copies of the first two have the same names but
   other contents, and are refused.
4. **Your own RPCS3**, to decrypt three updated executables after preparation:
   `EBOOT.BIN`, `bin/mage_g.self` and `bin/libpace_g.sprx`. The installer shows the commands;
   it never decrypts files itself.

**Prepare 2.12…** offers two ways to supply items 1 and 3:

1. **Original disc + update files.** Choose the disc folder and the folder holding the PKG and
   four PSARCs (`prepare-v212 --disc … --updates …`).
2. **A complete disc-edition 2.12 installation you already have, as a folder or a `.zip`**
   (`prepare-v212 --complete …`). It must hold the original disc folder (`PS3_DISC.SFB` and
   `PS3_GAME`), the installed 2.12 game folder `BCUS98110` (`PARAM.SFO` and `USRDIR` with the
   2.12 executables) and the four PSARCs, anywhere in the tree. Three examples qualify:
   - a disc dump beside an emulator's `dev_hdd0/game/BCUS98110`;
   - a `MAG-2.12-data` folder this installer prepared earlier;
   - RPCS3's own folder (the one holding `dev_hdd0`), or its `dev_hdd0/game/BCUS98110`. The
     installer reads only that game folder and the disc folder RPCS3 records for BCUS98110,
     which it looks for in `config/games.yml`, then `dev_hdd0/disc`, then RPCS3's games folder.
     The disc dump may be elsewhere, but it must still hold `PS3_DISC.SFB`. The PSARCs must be
     in the game folder, where the game keeps them (`USRDIR/patches`).

   The installer finds each needed file by its path or name and checks it against the same
   sizes and SHA-256 values. It ignores everything else and copies only the needed files.
   - **Archives:** a `.zip` is read member by member. Names that are absolute or climb out of
     the archive are refused, and so are links, encrypted members and names that differ only by
     case. Nothing else is unpacked.
   - **Folders:** a link anywhere in a chosen folder is refused.
   - **Edition:** only the disc edition is supported. A digital-edition installation (title
     `NPUA70126`, recognized by its game folder, its `PARAM.SFO` or its differently sized first
     two PSARCs) is refused as not yet supported.
   - **Decrypted files:** an emulator's PKG install can leave SDAT files decrypted. Those differ
     from the originals and are refused; use the first way with the original PKG instead.
   - **DLC installed afterwards:** each PKG installed into the game folder brings its own
     `PARAM.SFO` and pictures. DLC installed after the 2.12 update therefore replaces the
     update's copies, and the folder no longer matches 2.12. The installer names the
     mission pack whose copy it found. Use the first way with the update PKG, then add the
     DLC PKGs as [additional PKGs](#additional-local-pkgs).

Either way, the decryption step with your own RPCS3 follows. Missing files are reported by
name; there is no download fallback. The catalog records file identities and patch
relationships, with no game-content download location. Editions are data
(`profiles/retail-v2.12-editions.json`): each names its title ID, its status, the kit
identity profile and its lift target. Supporting another edition needs only its own identity
profile and lift target, then one row in that table.

Preparation retains the original disc and HDD update separately. Choose the
original disc root containing both `PS3_GAME` and `PS3_DISC.SFB`; an older MAG
folder holding only `PS3_GAME` needs the missing original disc metadata supplied
from the user's copy. The installer does not invent it or modify the original.
A previously verified local cache can avoid copying the update files again, but
an explicitly selected folder with matching originals is still required.
Interdiction and Escalation DLC use the existing [local DLC recipe](../docs/retail-v2.12-preparation.md#include-the-interdiction-and-escalation-mission-packs);
complete local DLC inputs are verified separately and are never fetched.

```sh
mag-installer prepare-v212 --disc /path/to/original-disc \
  --updates /path/to/five-update-files --output /path/to/MAG-2.12-data
# Or from a complete disc-edition 2.12 installation (a folder, or a .zip of one):
mag-installer prepare-v212 --complete /path/to/MAG-2.12-complete.zip --output /path/to/MAG-2.12-data
```

### Additional local PKGs

For a 2.12 build, choose an optional **Additional PKG folder** in the
wizard, or pass `--packages /path/to/packages`. No package-specific selections
are required. Every immediate `.pkg` file (including `.PKG`) is inspected and
imported; other files and subdirectories are not scanned. Packages must target
BCUS98110 and contain supported PS3 game data.

```sh
mag-installer build --target retail-v2.12 --source /path/to/MAG-2.12-data \
  --firmware /path/to/libsre.prx --output /path/to/MAG \
  --packages /path/to/packages
```

Packages apply in case-insensitive filename order. Later packages replace earlier
game data, so names such as `10-base.pkg` and `20-custom.pkg` express precedence.
The importer reports the detected titles and files added or replaced. It preserves
the original base installation and PKGs, and applies independent copies only to
new package staging. Replacements are limited to game data under the title's
`USRDIR`; executable inputs, base package metadata and unrelated paths are rejected.
Trophy data (`TROPDIR/`) is not game data. MAG reads none of it, so it is skipped,
and the import reports how many trophy files it skipped. The official 2.12 update PKG,
recognized by its size and SHA-256, is also skipped with a notice: Prepare 2.12 already
applied it to the base installation. A folder holding the update PKG beside DLC PKGs
therefore works as it is. Other invalid or incompatible PKGs stop the build rather than
being silently skipped. Each PKG's extraction log stays in the build's
`build-work/logs` (`import-local-pkg-<n>.log`).

Files of the Interdiction and Escalation packs are compared, by size and SHA-256, with
the known originals in `profiles/retail-v2.12-dlc.json`. A file that differs does not
stop the build, but the installer warns when it imports the PKG, when it adds the files
and again beside the build's result. The warning names the PKG, the file and the actual
and expected sizes. A damaged or different level archive can load without working ground:
you spawn, but cannot move. To fix it, copy the pack's original PKG again from your PS3
or your backup into the PKG folder, then build or update MAG again. Files that no known
pack lists are not judged. (The older [DLC recipe](../docs/retail-v2.12-preparation.md#include-the-interdiction-and-escalation-mission-packs)
accepts only the known originals.)

The final `game/additional-packages.json` records package hashes, content IDs,
application order, final file identities, replacement history and, under `identity`,
each pack file that differs from its known original. It contains no
source-machine paths. The ordinary installation receipt continues to describe the
original base subset; the additional receipt describes its game-data overrides.
A hash records which local bytes were used; it does not establish package authorship
or compatibility with every game behavior.

Updates keep the remembered PKG folder and verify its current files. Use
`--packages /another/folder` to change it, or `--no-packages` (uncheck **Use additional
packages** in the wizard) to remove it from the next build. Retain the original
base installation and PKGs for rebuilding; an overlaid game folder is not a pristine
base input. Additional PKGs are not read from ZIP/7z archives or digital-edition layouts
(a complete base installation may be a `.zip`; see Prepare 2.12 above).
Without a selected package folder, existing build behavior is unchanged. v1.0 does
not accept additional PKGs. All package content remains local.

An ordinary `mag-installer update --output /path/to/MAG` keeps the installed retail
target when `--target` is omitted and the kit holds it. An installed retail 1.0 app
meeting a 2.12 kit (the Windows release) becomes the guided migration above. An
explicit conflicting v1.0 target is refused for an installed 2.12 app. The release-bound Settings updater also reads the canonical
installed target, then uses the same normal update path with the remembered prepared
source, decryption folder, firmware copy and additional-package selection. Missing
required inputs or a missing package selection stops before rebuilding. To change a
PKG selection explicitly, include `--target retail-v2.12` with `--packages` or
`--no-packages`.

### Windows access and path-length errors

- **Folder permissions.** Prepare 2.12 makes `MAG-2.12-data` and `MAG-2.12-data-decrypted`
  with the permissions of the folder you chose. Earlier installers gave them permissions that
  admit only administrators and the folder's owner. A file RPCS3 decrypted there while run as
  administrator was then unreadable to the installer (`[Errno 13] Permission denied`).
- **Access denied.** The installer now names the folder and the likely cause:
  - a program run as administrator made the file;
  - RPCS3 still has the file open;
  - OneDrive is syncing the folder;
  - Controlled folder access blocks Documents and Desktop.
- **Folders an earlier installer prepared.** For such a folder, the message shows the
  one-time repair. Run `icacls "<folder>" /reset /T /C` from an administrator Command
  Prompt, or delete the two folders and prepare again.
- **Path length.** Without Windows long paths, Prepare 2.12 refuses up front a location that
  would need paths over 259 characters, and says how to turn long paths on. The MAG
  installation location has its own, shorter limit, whether or not long paths are on: the
  build's tools and the game runtime need short paths.

### Build the prepared 2.12 installation

The wizard prints copyable RPCS3 commands for three independent copies in
`MAG-2.12-data-decrypted/USRDIR`: `EBOOT.BIN`, `bin/mage_g.self`, and
`bin/libpace_g.sprx`. Run those commands yourself to create `EBOOT.elf`,
`bin/mage_g.elf`, and `bin/libpace_g.prx`. This leaves the verified installation
unchanged. The alternative `libpacePrx_g` module is not interchangeable.

```sh
mag-installer build --target retail-v2.12 --source /path/to/MAG-2.12-data \
  --output /path/to/MAG --firmware /path/to/libsre.prx
# For an already installed MAG, the same command updates its matched app/data.
# --decrypted-dir selects a different prepared decryption workspace.
mag-installer update --output /path/to/MAG
# Restore the kept previous app without rebuilding.
mag-installer update --output /path/to/MAG --restore-previous
```

This build needs an updated 2.12 source kit with the reviewed, commit-only
`runtime-v212` framework role. It links that runtime while preserving the
existing SPU, PPU/PACE and firmware generation pins. The installer checks the
typed PACE API before native tool compilation and rejects older kits without
the separate role. No local unreviewed SDK is silently accepted. Data
preparation is usable separately. Windows retail 2.12 is a supported release target.
The installer-built Windows build has passed required-ticket launcher/engine
authentication, native character creation/login and saved-character relogin without
changing any original game file; see the [2.12 notes](../docs/retail-v2.12-branch.md).
macOS/Linux native 2.12 remains unqualified and is not a release target.
[Voice chat](#voice-chat) on 2.12 is offered on Windows and macOS
([voice-chat-v212.md](../docs/voice-chat-v212.md)).

A 2.12 package keeps both updated executable ELFs, the primary PACE PRX and the
original-subset installation receipt locally for later rebuilds. Updates stage
and verify the new app and data together, retaining the matched previous pair
for rollback while preserving `home/` and `logs/`. Game-derived inputs stay on
the player's computer and are never included in installer artifacts.

Maintainers can create target-specific source kits with
`prepare_player_kit.py --target <target>`. Without `--target` it uses the platform
release target: retail-v2.12 for Windows, retail-v1.0 for macOS and Linux. The
Installers workflow prepares that table by default, and a tagged build fails unless every
kit matches it (see [release packaging](docs/release-packaging.md)). Its manual
`retail_target` input builds every kit for one target, for untagged preview artifacts.
The wizard and CLI start new installs on the target the kit holds. Releases remain manual.

A one-button wizard that builds mag-recomp on the player's own computer from the player's own
BCUS98110 v1.0 copy: **choose your game folder and an installation folder → Build MAG**. It runs the
same steps as [BUILDING.md](../BUILDING.md) (prepare inputs, inventory, lift, compile) and packages the
result in a self-contained `MAG` folder: `MAG.app` on macOS, `MAG\MAG.exe` on Windows, or `MAG/MAG` on
Linux, beside the game files it reads.

New macOS builds include the [compact native settings panel](../docs/player-settings.md).
It opens before the game at every launch (`--no-prompt` skips it); use **MAG → Settings…** or F10 during play.
Windows builds have the same window ([player-settings.md](../docs/player-settings.md)).

The installer contains tooling only: this directory, a source kit with this repository's tools,
sources and profiles, and the four ps3recomp checkouts pinned in `profiles/framework.json` (MIT).
It never contains game files, firmware, decrypted executables, generated or lifted code, or a built
launcher or engine. Everything game-derived is created on the player's machine, inside the chosen
installation location, and must not be shared.

| Host | Status |
| --- | --- |
| macOS, Apple Silicon | Build MAG verified end to end from a clean checkout; packages `MAG.app` |
| Ubuntu 24.04 or later, x86_64 | Build MAG verified end to end on Ubuntu 24.04 with a Vulkan driver; packages `MAG/MAG`, which signs in, plays Training and has joined online matches |
| Windows 10/11, x86_64 | Build MAG verified with real game files; packages `MAG\MAG.exe`, which signs in, plays Training and has joined online matches. Toolchain, source compilation and the frozen installer are also checked in CI |

Release builds are attached to each GitHub release by CI. Builds of pull requests and of `main` are
workflow artifacts.

The macOS app is ad-hoc signed, not notarized by Apple. The first time you open it, macOS says it
cannot verify the developer. Open System Settings → Privacy & Security, click **Open Anyway** next to
"MAG Installer", and confirm. macOS remembers the choice.

Need help installing? Ask in the [MAG Recomp Discord](https://discord.gg/HBB95hUQ5f).

## Using it

1. Prepare your files with your own RPCS3. The installer never downloads RPCS3 or firmware and never
   decrypts anything; it finds what RPCS3 already has and shows the exact commands to run (see
   [Getting your files ready](#getting-your-files-ready)). You need:
   - the complete `PS3_GAME` tree of your BCUS98110 v1.0 disc copy, with the decrypted
     `USRDIR/EBOOT.elf` and `USRDIR/bin/mage_g.elf` beside their originals (BUILDING.md step 3);
   - the decrypted queue firmware module `libsre.prx`: `dev_flash/sys/external/libsre.sprx` from PS3
     system software 4.93, decrypted with RPCS3 (`rpcs3 --installfw PS3UPDAT.PUP`, then
     `rpcs3 --decrypt libsre.sprx`, which writes `libsre.prx` beside it). Choose it as **Firmware
     file** (`build --firmware`), or place it at `firmware/libsre.prx` next to `PS3_GAME`. What is
     checked is the module's SHA-256, not the release; the 4.93 and 4.86 modules are accepted, and the
     4.93 steps are verified end to end. Sony only hosts the latest release.
2. Start the installer. It looks for RPCS3's files, fills in **Game folder** and **Firmware file**
   when it finds them, and checks each file the moment it is chosen. Choose where to install
   (**Install inside**), then click **Build MAG**. Every identity is checked again before anything is
   downloaded. **Compile jobs** sets how many compiles run at once; the default suits your computer
   (see [Compile jobs](#compile-jobs)).
3. Play from the new `MAG` folder. It is self-contained: the app, the game files it reads (`game/`),
   and, once you play, your saves and trophies (`home/gamedata`) and launch logs (`logs/`). Nothing
   in it refers to anything outside it, so you can move or copy the whole folder elsewhere. Back up
   `home/gamedata`, and keep it when you rebuild MAG.

### Getting your files ready

The installer window opens with a checklist, **Getting your files ready**, and `guide` prints the same
text in a terminal (`guide --json` for scripts; `--source` and `--firmware` check other files than the
ones found). Each step is marked **Done**, **To do** or **Problem**:

1. Install RPCS3: a link to <https://rpcs3.net/download>.
2. Get PS3 system software: a link to Sony's official
   [PS3 system software page](https://www.playstation.com/en-us/get-help/ps3-system-software/) and
   the 4.93 `PS3UPDAT.PUP` SHA-256.
3. Install it in RPCS3: `rpcs3 --installfw <PS3UPDAT.PUP>` (or RPCS3's File > Install Firmware).
4. Decrypt the firmware module: `rpcs3 --decrypt <dev_flash/sys/external/libsre.sprx>`.
5. Copy your MAG disc's `PS3_GAME` folder.
6. Decrypt the game's two executables: one `rpcs3 --decrypt` per file, for `USRDIR/EBOOT.BIN` and
   `USRDIR/bin/mage_g.self`.
7. Choose the files and build.

Commands use the RPCS3 and the paths the installer found, quoted for this computer's terminal
(Terminal on macOS, a terminal on Linux, Command Prompt on Windows); **Copy commands** copies them.
You run them yourself. A file that fails its check gets a fix in plain words: a folder without
`PS3_GAME`, a different game or release (from `PARAM.SFO`), an update RPCS3 installed instead of the
disc, a missing file, an original that is not the retail v1.0 file or was already decrypted, a
decrypted file that is still encrypted (a renamed `.self`/`.sprx`), not an ELF or from a different
release, a firmware module from a known but unreviewed system software release, or a changed settings
archive. Build MAG still checks everything, with each file's SHA-256 and size in its errors.

Where it looks, read-only, for at most 3 seconds and 20,000 folder entries (the guide says when it
stopped early). It reads RPCS3's `vfs.yml` (moved `dev_flash`, `dev_hdd0` and games folders) and
`games.yml` (the folder RPCS3 has for BCUS98110), and lists MAG folders in `dev_hdd0/disc`, the games
folder and `dev_hdd0/game` by their `PARAM.SFO`:

| Host | RPCS3 data and program |
| --- | --- |
| macOS | `~/Library/Application Support/rpcs3`; `RPCS3.app` in `/Applications` or `~/Applications` (and its `portable` folder). Downloads, Desktop and Documents are not searched, because macOS would ask for permission. |
| Linux | `$XDG_CONFIG_HOME/rpcs3` or `~/.config/rpcs3`; Flatpak `~/.var/app/net.rpcs3.RPCS3/config/rpcs3`; `rpcs3` on `PATH`; `rpcs3*.AppImage` in `~`, `~/Applications`, `~/Downloads`, `~/Desktop`, `~/.local/bin`, `~/bin` and `/opt`, with their `.config` and `portable` folders. `PS3UPDAT.PUP` in Downloads or Desktop. |
| Windows | RPCS3 keeps its data next to `rpcs3.exe` (or in `RPCS3_CONFIG_DIR`, or a `portable` folder), so `rpcs3.exe` is looked for two folders deep in your user folder, Downloads, Desktop, Documents, `%LOCALAPPDATA%\Programs`, WinGet and Scoop packages, Program Files and each fixed drive (`C:\RPCS3` and the like), never in `AppData`, `Windows` or linked folders. The folders RPCS3's file dialogs last used (`GuiConfigs/CurrentSettings.ini`), Downloads and Desktop are checked for `PS3UPDAT.PUP`. |

Found paths fill only empty fields and never replace a file you chose; nothing is copied, moved or
written. Build MAG links or copies the chosen files into `MAG-build`, as before.

### What goes where

Inside the installation location you chose:

| Folder | Holds | Needed to play |
| --- | --- | --- |
| `MAG` | `MAG.app` (macOS), `MAG\MAG.exe` (Windows) or `MAG/MAG` (Linux) with its libraries; `game/`, the game files the game reads; `home/` and `logs/` once you play | yes |
| `MAG-build` | the build journal (`build.json`) and settings, the source kit, the managed tools, the build workspace and the build logs; after an [update](#updating-mag), only the journal, the logs and the previous version (`previous/`) | no |

Each launch writes its logs to `MAG/logs/launch-*`: `launcher.log`, `engine.log`, `supervisor.log`,
and the engine's session summaries (`session-launcher.json`, `session-engine.json`: frame pacing,
slow frames, hitches and audio timing). While the game runs, Windows File Explorer can list
`engine.log` as 0 KB: Windows updates the listed size of a file another program is still writing
only when that program closes it or the file is opened, so open the file to read it. When you have linked an account, MAG sends a performance and
error report to that account's portal after a session that crashed, failed to start or ran badly, or
when you press **Send report** in MAG Settings. Reports waiting to be sent are kept in
`home/reports` inside the MAG folder. Turn reports off in MAG Settings → General → Reports. See
[Reports](../docs/player-settings.md#reports) for exactly what a report holds and when one is sent.

On Windows, the last build step translates the game's shaders into
`%LOCALAPPDATA%\MAG\cache\shaders`, the folder the game reads them from, so the first session
loads them instead of translating them during play (about 2,000 shaders: a few seconds;
[shader-warm.md](../docs/shader-warm.md)). It does this for retail v1.0 and retail 2.12 builds;
for 2.12 it reads the disc's archives with the four installed patch archives over them, as the game
does. The files are made from your own game files and stay on
your computer. This step never fails a build: if it cannot finish, the installer says so and the
game translates on first use as before. Its log is `MAG-build\build-work\logs\shader-warm.log`.
`MAG_SHADER_CACHE=0` skips it.

The game files are hard links where the volume allows: your game folder, the build workspace and
`MAG/game` then share one copy on disk, and deleting any of them leaves the others intact (a file
edited in place changes in all of them; MAG checks its executables' identities at every start). Where
links are not possible (another drive, a file system without them, or a read-only file on Windows),
they are copied. A **Retry build** reuses `MAG-build`. A build that ended, or an installer that was closed or
crashed, never blocks the next Build MAG there; only an installer that is still running does. Once MAG works you may delete `MAG-build` to reclaim
space. The firmware module is only used to build, so it never goes into `MAG`. The installer keeps a
private copy of it in its cache folder (`firmware/libsre.prx`, beside `installs.json`; see
[Updating MAG](#updating-mag)), so that an update never asks for it again.

### Updating MAG

Release-built MAG also offers **Update now** in its startup Settings window when a newer installer
has a valid signature from a key built into that MAG. It downloads and verifies the installer,
closes the launcher, and opens the installer update window for this same MAG folder. That window
shows progress, cancellation, retry and the choice to start MAG when finished. It uses the update
transaction described below, including its locks, remembered local inputs, cache and rollback.
The update result appears once in the next startup Settings window. Downloads and the unpacked
installer stay in a private update cache of the desktop user (`~/Library/Caches/MAG/updates`,
`%LOCALAPPDATA%\MAG\updates` or `~/.cache/MAG/updates`). A later startup removes, in the background,
an unpacked installer once it has exited and is an hour old (a day old when its process was not
recorded), and a downloaded release that is not newer than the installed MAG, is not the one a
**Go back** restore needs and has not changed for a day. Links and anything not private to the user
are left alone. Automatic updates remain
disabled until production public keys are configured in `profiles/update-signing.json`; the
synthetic test keys are never installed there. None are configured yet, so in every release so
far players download each new installer from the release page by hand and run it as below.

To move to a newer MAG, run the newer installer and choose the same **Install inside** location.
When it holds a MAG folder, the main button becomes **Update MAG (0.15.0 → 0.16.0)** ("an earlier
MAG" for a folder that does not record its version). Leave the game folder and firmware fields empty
to use the ones from last time, or choose them again. Then:

1. The installer checks that MAG is not running from that folder (close MAG and its settings window
   first; MAG holds `home/.session-lock` while it runs, and a MAG started during the update says
   "MAG is being updated" instead of starting), that the folder holds nothing it does not know, and
   that the drive has room: the build
   folder's size at its fullest (measured by the last build on this computer, else about 40 GB), one
   more copy of the app and 2 GB to spare. Any of these stops the update with nothing changed.
2. It finds your inputs: the game folder used last time, else the game files already in `MAG/game`,
   else the ones RPCS3 holds; the firmware module from the copy it keeps, else the file used last
   time, else RPCS3's. Each must pass the same checks as a first build. If one is missing, it asks
   for it and changes nothing.
3. It builds the new version in `MAG-build` with the [build cache](#build-cache), with the options
   this MAG was built with (voice chat, game controls), unless you change them.
4. It replaces only the app (`MAG.app`, or `MAG\MAG` on Windows and `MAG/MAG` on Linux). The
   `MAG` folder, `game/`, `home/` and `logs/` stay where they are, so MAG starts from the same path,
   your shortcuts keep working and Windows asks no new firewall questions. The new app must pass the
   installer's checks and its own (`MAG --mag-verify-install`, which checks the same identities as
   every start and opens no window). On Windows the new app gets exactly the previous app's
   permissions; if they cannot be matched, the update is undone.
5. The previous version is kept in `MAG-build/previous`, and the rest of `MAG-build` is removed
   except its logs and journal. Deleting `MAG-build` afterwards only removes that copy.

Until the new app is in place and has passed its checks, the previous one is not changed: a failed or
cancelled update leaves MAG as it was, and **Update MAG** again continues from where it stopped. If
the computer loses power during the swap, run the installer again for the same location: it
finishes the swap (or undoes it) before anything else, without rebuilding.

From the command line, `build --output <MAG folder>` (or `--parent`) on an existing MAG folder
updates it the same way, and `update --output <MAG folder>` does so with every input optional:

```sh
mag-installer update --output ~/MAG                          # remembered inputs
mag-installer update --output ~/MAG --source ~/MAG-game     # choose the game folder again
mag-installer update --output ~/MAG --restore-previous       # go back to the version the update replaced
```

`--restore-previous` builds nothing: it swaps the kept previous version back in and keeps the newer
one in `MAG-build/previous` instead, so running it again goes forward. Settings the newer version
wrote stay as they are; the older one may ignore or reset options it does not know.

What the installer remembers lives in its cache folder, never in the `MAG` folder: `installs.json`
holds, per MAG folder, the game folder and firmware paths, the version built, how long each build
stage took and the build folder's peak size; `firmware/libsre.prx` is the private firmware copy.
Both stay on this computer. The app itself records only the options it was built with
(`build_options` in its `runtime.json`), so a moved MAG folder updates the same way.

### Backing up or zipping the MAG folder

The `MAG` folder holds the game data once, in `game/`, so a zip or backup of the whole folder is
about the size of your game files plus a few hundred MB for the app, saves and logs. Everything else
the game needs is small: `home/gamedata` (saves and trophies), `home/player` (your launch settings
and, with a server chosen, one rewritten settings archive of a few MB; see
[Player settings](../docs/player-settings.md)) and `logs/`, which you may leave out.

- **Windows:** use a zip tool that handles files over 4 GB (ZIP64), such as 7-Zip, or
  `tar -a -c -f MAG.zip MAG` in a Command Prompt from the installation location.
- **macOS:** Finder's **Compress "MAG"**, or `ditto -c -k --keepParent MAG MAG.zip`.
- **Linux:** `zip -r MAG.zip MAG`, or `tar -czf MAG.tar.gz MAG`.

Close MAG first. An unzipped or moved folder plays as it is: the first launch there rebuilds the
small server overlay for the new location. Its `game/` files are then ordinary files rather than
links to your original game folder, which is expected.

MAG 0.9.0 and earlier also kept a second, linked view of all game files in
`home/player/server/vfs`, which zip tools count at full size. The first launch after updating
removes it once it has checked that it holds nothing but the game's files at their places and
files of its own; if the launch log says it was left in place, delete that folder yourself before
zipping.

Installers before this layout kept the build files inside the `MAG` folder, whose app read its game
files from there (v0.5.6 and earlier). Such a `MAG` folder keeps working as it is. Selecting the
same location and clicking **Update MAG** builds the new MAG in `MAG-build` from the installer's own
source, with the game folder and firmware file used last time, and checks it. This is a full build,
so the wizard says how long it can take and how much space it needs, and asks before it starts. It
then copies `home/` (saves and game data) into the new MAG, compares every byte, renames the earlier
`MAG` to `MAG-old` and puts the new one in its place.

`MAG-old` is the earlier MAG as it was, with its own saves, and still starts. Its launch logs are
only there, and so are the separate saves MAG v0.3 and earlier kept for each launch, in
`logs/launch-*/gamedata`: which of them you would want is not known, so the installer names them
instead of copying one. Keep `MAG-old` at least until you have started the new MAG and seen your
saves in it. Your settings are outside both folders and stay.

A failed or cancelled update leaves the earlier `MAG` in its place. If the computer loses power
during the renames, run the installer again for the same location: it keeps the new MAG only if it
is in place and whole, else it puts the earlier one back, with anything played in it since, and
updates again. The update is refused before the build, with nothing changed, when the folder holds
files the installer does not know, a save cannot be read, `home` is a link, `MAG-old` exists, or the
drive cannot rename folders safely (exFAT).

An earlier failed build in the `MAG` folder becomes `MAG-build` when you click **Retry build**; its
managed tools are then rebuilt, because they record their old location.

The installer downloads pinned Python, CMake and Ninja (plus MinGit on Windows) into `MAG-build`;
players install neither Python nor a package manager. The operating system vendor owns the
compiler:

- **macOS** uses Apple's Command Line Tools. If they are missing, Build MAG opens Apple's standard
  installer and continues once it finishes. SDL2, glslang, SPIRV-Cross and FFmpeg are built from
  pinned sources.
- **Windows** uses Visual Studio Build Tools (MSVC x64 tools, C++ Clang, Windows SDK). If no
  installation has them, Build MAG downloads Microsoft's bootstrapper, checks that it is validly
  signed by Microsoft, and runs it with its own progress window, license and UAC prompt. Choose an
  installation path that is ASCII and at most 83 characters, such as `C:\MAG`, so that the deepest
  build folder (`MAG-build\build-work`) stays within Windows' path limit. The executables use
  the static C runtime. MAG presents through Vulkan: glslang and the Vulkan headers are built from
  pinned sources, and the Vulkan loader comes with the GPU driver. Movies play through a pinned
  prebuilt FFmpeg 9 (LGPL shared build) and controllers, PlayStation pads included, through the
  official prebuilt SDL2 2.32.10; their DLLs and licences are packaged beside MAG.

- **Linux** targets Ubuntu 24.04 or later on x86_64 with a graphical desktop and Vulkan driver.
  Build MAG requests Ubuntu authorization for required compiler and desktop development packages
  if missing, then downloads the pinned tools and builds dependencies privately. No system Python
  installation is required to use the bundled wizard. Other distributions and ARM Linux are not
  supported by this installer yet. Without PolicyKit (for example over SSH or in a container),
  install the packages yourself first:

  ```sh
  sudo apt-get update && sudo apt-get install --yes --no-install-recommends clang lld build-essential git pkg-config ca-certificates libssl-dev zlib1g-dev libx11-dev libxext-dev libxrandr-dev libxcursor-dev libxi-dev libxfixes-dev libxss-dev libxkbcommon-dev libwayland-dev libgl1-mesa-dev libasound2-dev libpulse-dev libudev-dev libvulkan-dev libvulkan1 mesa-vulkan-drivers
  ```

### Compile jobs

Compiling the launcher and engine takes most of a build, and runs several compiles at once. The
**Compile jobs** field in the wizard (or `build --jobs N` from the command line) sets how many: a
whole number from 1 to 64. More jobs finish sooner on a computer with many CPU cores, but each job
can need about 3.5 GB of memory for the largest generated sources, so too many make a computer
with little memory swap heavily, or (on Linux without swap) stop the build.

The default is chosen from the computer's memory and CPUs: one job per 4 GiB of memory after 4 GiB
kept for the system, at most one per logical CPU, and at least 2, the count every earlier installer
used. For example, 16 GiB gives 3 jobs, 32 GiB gives 7, and 64 GiB gives 15 (with at least as many
logical CPUs). The wizard shows the default beside the field, and the build log says how many jobs
ran and why.

Your choice is remembered for later builds, in `preferences.json` in the installer's cache folder
(see [Downloads](#downloads); never in the `MAG` folder). `build --jobs N` overrides it and is
remembered too; `build --jobs auto`, or setting the field back to the default, returns to the
computer's default. The job count changes nothing else: it is not part of the
[build cache](#build-cache)'s keys or the retry checks, so another count reuses earlier work and a
**Retry build** (or `build --retry --jobs N`) may use another count. The libraries the installer
builds from source (see [Build cache](#build-cache)) keep 2 jobs; they are built once and then
reused.

### Voice chat

In-match [voice chat](../docs/voice-chat.md) (push to talk) is being tested and is **not built by
default**. To build MAG with it, tick **Voice chat: Include** in the wizard before **Build MAG**.
Your choice is remembered for later builds on this computer (in `preferences.json` in the
installer's cache folder, beside the [compile job count](#compile-jobs)), so building again for a
new MAG version keeps voice chat until you untick the box. Once MAG is built, turn voice chat on in
MAG Settings → General → **Voice** ([player-settings.md](../docs/player-settings.md#voice)) and hold
**K** in a match to talk. For the retail 2.12 target the box (and `--voice`) is offered on Windows
and macOS; on Linux a 2.12 build stays without voice chat and refuses `--voice` or
`MAG_VOICE=1` ([voice-chat-v212.md](../docs/voice-chat-v212.md)).

From a terminal, `build --voice` (or `--no-voice`) does the same and is remembered too. Setting
`MAG_VOICE=1` in the installer's environment also turns it on (and `MAG_VOICE=0` off) for that build
and later ones; the box or `--voice`/`--no-voice` wins over it. Started from the folder you
unpacked the installer into:

- **Windows** (PowerShell):

  ```powershell
  $env:MAG_VOICE = "1"
  .\mag-installer.exe
  ```

- **macOS** (Terminal, from the folder holding `MAG Installer.app`):

  ```sh
  MAG_VOICE=1 "./MAG Installer.app/Contents/MacOS/mag-installer"
  ```

- **Linux**:

  ```sh
  MAG_VOICE=1 ./mag-installer
  ```

The build log then says `Building with voice chat (...)`, and `MAG-build/build.json` records
`"voice": true`. A voice build also downloads the pinned Opus 1.5.2 source (about 8 MB, from the
Opus project's GitHub release) and builds it once into `MAG-build/managed-tools/prefix-opus`; it
is linked into the game engine, so nothing more is packaged beside MAG, and the
[build cache](#build-cache) reuses it in later builds. The game's other generated sources and
compiled objects are reused as usual; the parts voice chat changes are compiled again. Without
voice chat the Voice rows in MAG Settings say "Not in this build yet". With `MAG_GAME_CONTROLS=0`
there is no push to talk, so voice chat only plays other players.

On macOS the first time MAG opens the microphone (when you join a match with voice chat on), macOS
asks whether MAG may use it. Every MAG.app declares why it would ask, whether or not it was built
with voice chat; one without it never opens the microphone, so it never asks.

### Downloads

Every downloaded tool is pinned by size and SHA-256, so its source does not matter. If a GitHub
release download fails with a server error or times out, the installer fetches the same asset
through GitHub's REST API (one unauthenticated request per tool). Errors name the HTTP status and
host, and a certificate failure says so instead of retrying.

The keyboard and mouse controls add the pinned Rust compiler, standard library and cargo from
`static.rust-lang.org` (about 110 MB). Set `MAG_GAME_CONTROLS=0` before starting the installer to
build without the controls and skip that download.

A lab build of the retail 2.12 render adapter engine (`MAG_V212_RENDER_ADAPTER_LAB=1`, from a lab kit
only; never a release, see [local-native-build.md](docs/local-native-build.md)) uses the same Rust
toolchain and also downloads the render frontend's locked crates from `crates.io` during the build.

Two optional fallbacks cover longer outages:

- **A pre-filled cache:** `build --cache <folder>` reads `<folder>/<sha256>.blob` files before
  downloading. Copy them from a previous installation's cache: by default `~/Library/Caches/MAG Installer`,
  `%LOCALAPPDATA%\MAG Installer\Cache` or `~/.cache/mag-installer`. Copy only the `.blob` files,
  never its `build-cache` folder (see [Build cache](#build-cache)).
- **Mirrors:** set `MAG_INSTALLER_MIRRORS` to one or more space-separated HTTPS base URLs. Each is
  tried after GitHub, as `<base>/<sha256>.blob`, which is the same layout as the cache. A plain
  static copy of a cache folder's `.blob` files therefore works as a mirror.

### Build cache

Building MAG again on the same computer, for example for a new MAG version, reuses the work of
earlier builds that would come out the same. The installer keeps that work in `build-cache` inside
its cache folder (above), and reuses:

- **tool builds:** the libraries it builds from source (SDL2, glslang, SPIRV-Cross and FFmpeg; on
  Windows the Vulkan headers, SPIRV-Tools and glslang), when their recipe, pinned sources, compiler
  and target are unchanged;
- **generated sources:** the output of the prepare, lift and splice steps, when you build in the
  same installation location again (move the old `MAG` folder aside and delete `MAG-build` first)
  and the commands, the Python that runs them, the recipe's tools and profiles (with the pinned
  ps3recomp revisions), the game executables and every other file those steps read are unchanged.
  The installer records what the steps read while they run, and keeps nothing if they read or
  start anything it cannot account for: they may start only the build's Python and read-only git
  checks of the pinned ps3recomp checkouts and of whether the build folder is in a Git repository,
  whose answers (what each checkout's pinned commits and tags resolve to, and where the build
  folder lies) are part of the key (see
  [What generation may run](docs/design.md#what-generation-may-run-generated-sources-cache)).
  Their records name the build folder, so a build in another location generates again;
- **compiled objects:** through a pinned ccache (downloaded and checked like the other tools), per
  source file, when the compiler, its options, and the file with everything it includes are
  unchanged. This includes the large generated sources whenever they come out byte-identical,
  wherever MAG is built. macOS and Linux only for now: on Windows every clang-cl compilation
  carries options ccache cannot cache, so Windows builds compile everything and reuse the tool
  builds and generated sources.

The build log reports what was reused: the generated sources and tool builds it restored, the
compile cache's hit rate per compile step with an estimate of the time saved, and a total at the
end. Reused work gives the same files a full build would: every stored file is checked against its
SHA-256 when it is restored, and the receipts are made the same way as without the cache.

The cache is limited to 20 GiB; the least recently used tool builds and generated sources go
first, and compiled objects keep within their share. `python3 -m mag_installer build-cache` (or
the bundled installer's `build-cache` command) shows what it holds, `build-cache --max-size 10GiB`
changes the limit, and **Clear build cache…** in the wizard or `build-cache --clear` deletes it
(downloads are kept); the next build then does all of its work again. To build once without it,
set `MAG_BUILD_CACHE=0` before starting the installer.

The build cache is made from your own game files. It stays on this computer, in your user cache
folder: it is never copied into the MAG folder, never sent anywhere, and must not be shared.

Progress, cancellation, *Open output* and *Open logs* are in the wizard. On failure, use **Retry build**
to keep the same installation location. The installer checks your inputs again, reuses verified
downloads and completed tool dependencies, and rebuilds unfinished work. Earlier logs remain under
`MAG-build/logs/attempts/`, and the most recent failed attempt's output is kept beside its logs there (older
attempts keep only their logs). The `MAG` folder appears only when the build is complete. A retry
may use another [compile job count](#compile-jobs), for example fewer after running out of memory.
Changed inputs, a different installer kit, and unknown output folders are preserved
and require a new destination. From the command line, use `build --retry` with the same paths. See
[docs/testing.md](docs/testing.md) for what to report.

## Developing

Python 3.11+ with Tk runs the same wizard from source (`python3 -m mag_installer`), and
`python3 -m mag_installer --help` lists the CLI. Tests are synthetic:

```sh
cd installer && python3 -m unittest discover -s tests
```

The test that opens the wizard window runs only with `MAG_INSTALLER_WINDOW_TESTS=1`; CI sets it (on
Linux under `xvfb-run`), so a developer's run opens no window.

Design and safety rules are in [docs/design.md](docs/design.md); the profile and tool contract is in
[docs/profile-format.md](docs/profile-format.md); developer builds against existing tools are in
[docs/local-native-build.md](docs/local-native-build.md); CI packaging and releases are in
[docs/release-packaging.md](docs/release-packaging.md).

`python3 -m mag_installer install --synthetic` runs a labelled synthetic demonstration of the
transaction core (no network, no compiler); it creates a text file, not MAG.
