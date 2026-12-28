# Retail 2.12 branch foundation

**Windows retail 2.12 is a supported release target.** Release kits follow a
per-platform table (`.github/scripts/check_release_kit_targets.py`): Windows ships
retail 2.12, and macOS and Linux ship retail v1.0. A tagged build must match it
exactly, unless the maintainer sets `allow_preview_release_target`. The two versions
speak different online protocols: v1.0 speaks 1740, and 2.12 speaks 1793. Windows 2.12
players therefore use a separate public 2.12 server world (`play212.magtest.online`), and v1 live stays on
`play.magtest.online`. The Windows installer starts on retail 2.12. It moves an
existing retail v1.0 MAG to 2.12 through a guided update, which keeps `home/`, logs and
the previous version (Go back). The player supplies the 2.12 inputs: the disc edition
base and the official update PKG and four PSARCs
([preparation guide](retail-v2.12-preparation.md#inputs)). macOS and Linux 2.12 stay
unqualified and are not release targets. The combined main-integration candidate was
PR429. The following historical foundation describes how the branch was isolated;
current runtime authority is [the reviewed runtime record](v212-reviewed-runtime.md).
The reviewed runtime is `0309b64b2e66bda63734baa2f9203c9ce5fd4ffe` (SDK PRs 212–233, 236 and 238–241; 241 is a draft, pinned on this lab branch only; plus two unreviewed sampler commits from fork branch `lab/sampler-proof`, no PR).
On its disc-protection predecessor `13d8e43` (merged SDK PR212), installer-built Windows tests passed required-ticket protocol1793
unlinked refusal → normal link with the same installation → native creation/login →
separate saved-character relogin. All450 original base/additional-package files
remained unchanged, with no restaging. Writable HDD1 cache placement was then
corrected to `home/hdd1`. The v1 live server is not cut over: 2.12 uses its own
server world.


Development of BCUS98110 2.12 takes place on `codex/retail-v2.12`. The intended
outcome is a full switch once the new build works. Permanent player-facing
dual-version support is not the goal. Temporary target selection keeps the
working v1.0 baseline separate while the new port is prepared and audited.

Retail v1.0 remains the default on macOS and Linux and for the source build
(CMake). The 2.12 build, the Windows release target, has separate original-code
modules and source-bound
launcher adapters. Its launcher and engine compile and link. The original launcher has completed
authentication, all four patch-level checks and its engine-spawn request against
an isolated protocol-1793 server. Private native lab runs have since exercised
character creation/login, Training and hosted matches on Windows, using explicit
SDK candidates and private harnesses. This does not establish ordinary packaged
player acceptance or stable behavior on every platform. Never apply v1 addresses, lifted-body pins or
v1 seam tables to the new images. An extension is ported to 2.12 either because it
binds no title address (see [Ported extensions](#ported-extensions)) or through its
own separately qualified 2.12 seam table, found with instruction-word evidence.

The source-defined experimental installer recipe uses the reviewed `runtime-v212`
pin `38213430b5d55644d0af64ebefe3b3b2b465f5a0`, including the coherent-read API,
optional-device/store behavior, entitlement policy and RUDP library calls used by
the lab candidate, command-lifetime semaphore timeout handling, and optional HDD
file overlays for installed settings. It prepares the engine's exact coherent-read profile and, on
Windows/Linux, the managed controls lift. The ordinary v1.0 runtime/lifter pins
are unchanged. Further runtime fixes require their own source review and pin
update; this pin alone is not a claim that intermittent hangs are resolved.

## Inputs and isolated paths

First [assemble and verify the complete installation](retail-v2.12-preparation.md).
`tools/targets.py` pins the original SELF/ELF identity pairs for both images.
Supply independently decrypted copies using the same interpreter and environment
as the rest of the repository. Decryption and all generated content remain private.

| Working data | Existing default | Explicit 2.12 |
| --- | --- | --- |
| Machine image profile | `profiles/retail-v1.0.json` | `profiles/retail-v2.12.json` |
| Inventory | `analysis/retail-v1.0/` | `analysis/retail-v2.12/` |
| PPU source | `generated/retail-v1.0/` | `generated/retail-v2.12/` |
| Default copied USRDIR | `local/retail-v1.0/PS3_GAME/USRDIR` | `local/retail-v2.12/dev_hdd0/game/BCUS98110/USRDIR` |

`MAG_WORKSPACE` relocates these working paths as before. Each copied USRDIR must
contain original `EBOOT.BIN`, `bin/mage_g.self`, and independently decrypted
`EBOOT.elf`, `bin/mage_g.elf`. Preparation verifies these files; it does not perform
decryption or copy them. It requires the complete launcher/engine pair for 2.12.

```sh
.venv/bin/python tools/prepare_inputs.py --target retail-v2.12 \
  --source-root '/path/to/installation/dev_hdd0/game/BCUS98110/USRDIR' \
  --installation '/path/to/installation'
```

`--installation` additionally verifies all 375 installation files and binds the
machine profile to the receipt. It is optional for a binary-only offline audit.
Use `--local-root` only when the copied SELF/ELF directory is elsewhere. Unknown
targets, mixed executable pairs and outputs overlapping the other target's
canonical roots are rejected, including resolved symlink aliases.

## Pinned tools and PPU generation

Fetch the analysis pin and the separately selected 2.12 PPU lifter:

```sh
.venv/bin/python tools/fetch_ps3recomp.py --role runtime --role lifter-spu --role lifter-ppu-v212
.venv/bin/python tools/inventory.py --target retail-v2.12 \
  --sdk local/ps3recomp-lifter-5244db9
.venv/bin/python tools/lift.py --target retail-v2.12 --image EBOOT \
  --sdk local/ps3recomp-lifter-v212
.venv/bin/python tools/lift.py --target retail-v2.12 --image mage_g \
  --sdk local/ps3recomp-lifter-v212 \
  --nonlocal-profile profiles/retail-v2.12-nonlocal.json
```

Inventory uses the clean pinned analysis SDK. The 2.12 generator uses the clean
optional `lifter-ppu-v212` role from `profiles/framework.json`; the existing v1 generation defaults
stay unchanged. Inventory and generation require fresh output directories for
2.12. An explicit `--output` may select another private directory but may not
overlap v1 working roots. Existing evidence is never automatically deleted.

Target and manifest hashes bind each inventory and receipt. The 2.12 path rejects
v1 nonlocal-control-flow profiles and lift hooks, including `MAG_LIFT_HOOKS`.
The independently reviewed 2.12 engine nonlocal profile is accepted only for its
exact ELF, lifter source, restore function and protected continuation. It keeps
Lua's original register restore, then transfers to the saved guest continuation
through the lifter's existing context- and thread-qualified support. An ordinary
host return from this restore corrupts the throwing path. Generation without this
profile remains useful for comparison and audit, rather than engine boot acceptance.
Unsupported generated PPU instructions and unresolved targets retain explicit
execution guards. The normal CMake build defaults to v1.0;
`-DMAG_RETAIL_TARGET=retail-v2.12` also requires the explicit
`-DMAG_V212_EXPERIMENTAL_BUILD=ON` gate. Unported v1 adapter switches are rejected.

## Experimental native preparation

Prepare the original SPU programs and the independently decrypted primary PACE
module into fresh ignored directories:

```sh
.venv/bin/python tools/v212_spu_prepare.py \
  --sdk local/ps3recomp-runtime-v212 --output generated/retail-v2.12/spu-original
.venv/bin/python tools/v212_pace_prepare.py \
  --source /path/to/decrypted/libpace_g.prx \
  --output generated/retail-v2.12/pace-native
.venv/bin/python tools/firmware_lift.py --output generated/retail-v2.12/firmware
```

PACE preparation validates the original module identity and exact lifter sources,
relocates it into a non-overlapping reservation, and preserves its real exports
and module start/stop functions. The alternative `libpacePrx_g` image is retained
for investigation and is rejected as a substitute by native build validation.
The generated source and embedded module image remain private.

### Streamed job code extent

The job manager streams each raw WWS module into the job code buffer at local store
0x4000, and a module runs compiled only inside the span its verified region
registers. By default a module's lifted code ends at the last instruction that
direct branches reach from its header entry. Code that a module reaches only
through function pointers lies past that point, and runs in the SPU interpreter.

Four 2.12 modules are also the executable load of an embedded SPU ELF at the same
guest address, linked at 0x4000: the Boomerang audio images that the
`Wws_Job/BrBDblBufWrkld` workload runs. For these, the ELF's executable sections
give the exact end of the code. Their tails, from 3 to 14 KB of `.text` each, held
the DSP routines the mixer calls through function tables, and a Windows profile of
a 256-bot Domination match showed the audio SPU worker at 90–95% busy, 39% of it
in the interpreter. `v212_spu_prepare.py` now lifts these four modules to the end
of their ELF's executable sections. The prepared source, function census and
unsupported-instruction census (still zero) are recorded in `provenance.json`:
each module has `code_end`, `code_extent_elf` and `direct_code_end`.

`profiles/retail-v2.12-spu-programs.json` lists the reviewed extent of each such
module as `code_extent` (the containing ELF's SHA-256 and the end address).
Preparation derives the extent from the bytes again and refuses to continue if it
differs from that record, in either direction. A derived extent may never end
before code that direct branches reach.

`MAG_V212_WWS_ELF_EXTENT=0` at run time registers these modules with their
direct-branch spans, which restores the earlier split: code past the old end
stays outside the verified span and runs interpreted. Any other value, or none,
uses the ELF extent. The engine log names the arm at start:
`[mag] 2.12 WWS ELF code extent on for 4 module(s)`.

### SPU lift options

The v1.0 build lifts its SPU code with optional SDK lifter options that the 2.12
preparation did not use. The streamed job modules get `--promote-regs`,
`--inline-channels` and `--merge-chunks`, and `wws_job_lift.py --static-indirect`
extends them by proven indirect-branch targets. The WWS policy gets
`--promote-regs` and `--inline-channels`. The embedded SPU ELFs get none. Without
`--inline-channels` in the lift, the compiled default
`PS3RECOMP_SPU_CHANNEL_INLINE=1` changes nothing. The v1.0 measurements for each
option are in `installer/mag_installer/native_recipe.py`, `src/mag_runtime_defaults.h`
and [performance-findings.md](development/performance-findings.md).

`v212_spu_prepare.py --lift-options SPEC` applies them to the 2.12 programs of the
same kinds (`raw_wws`: all of them; `known_policy`: register promotion and inline
channels; `embedded_elf`: none). `SPEC` is applied left to right: `v1` (the four v1.0 uses),
`none`, an option name (`promote-regs`, `inline-channels`, `merge-chunks`,
`static-indirect`, `const-indirect`, `byte-idioms`, `inline-machstat`, `lean-calls`), or `-name`,
to remove one. For example, `v1,-merge-chunks` selects v1's options except chunk merging. `v1`
does not include `const-indirect`, `byte-idioms`, `inline-machstat` or `lean-calls`, which v1.0
does not use. The tool's own default is `none`, which
gives the same generated sources and receipt as a preparation without the options. A
selection is recorded as `lift_options` in `provenance.json`.

**Installer builds of 2.12 use `v1,const-indirect` by default** (`DEFAULT_SPU_LIFT`
in `installer/mag_installer/native_v212.py`), after the A/Bs below: `v1` over `none`,
then `const-indirect` over `v1`. `MAG_V212_SPU_LIFT` in the installer's environment
(`v212_spu_lift` in the build settings) selects another set.
`MAG_V212_SPU_LIFT=v1` restores the preparation without `const-indirect` (the
default before it), and `MAG_V212_SPU_LIFT=none` the preparation without any of
them. The app records an explicit selection in its `build_options`, and in-place
updates keep it. An app without one, including every app built before this default,
takes the default when it updates, which prepares the SPU programs again.

A/B of `v1` on Windows (RTX 5090 PC, the 2.12 player build at main `53f9b76`), with A
(`none`) and B (`v1`) built from the same commit and swapped in place as one binary
each, with runs interleaved:

| Training, 3 rounds | A (`none`) | B (`v1`) |
| --- | --- | --- |
| guest fps per run | 72.22, 72.00, 72.42 | 101.66, 101.45, 100.72 |
| mean fps | 72.21 | 101.28 (+40.3%) |
| p99 frame | 31.1, 30.85, 30.7 ms | 21.9, 22.0, 22.0 ms |
| MAG CPU (cores) | 4.98, 5.00, 5.02 | 5.43, 5.46, 5.43 |
| SPU pool busy (sum of 5 workers) | 272.4%, 273.6%, 275.5% | 293.1%, 293.8%, 292.4% |
| audio underruns / late periods | 0 / 0 in every run | 0 / 0 in every run |

| 256-bot Domination run | Map | Arm | fps (median, p10) | p99 frame | MAG cores | Audio late periods |
| --- | --- | --- | --- | --- | --- | --- |
| d-a1 | Absheron Refinery | A | 39.2 (39.45, 38.2) | 51.0 ms | 5.80 | 1 |
| d-a3 | Absheron Refinery | A | 39.7 (39.95, 38.5) | 50.6 ms | 5.72 | 1 |
| d-b2 | Absheron Refinery | B | 54.0 (54.1, 52.1) | 38.6 ms | 6.43 | 0 |
| d-a2 | Alyeska Terminus | A | 56.9 (57.0, 56.0) | 36.0 ms | 5.21 | 1 |
| d-b3 | Alyeska Terminus | B | 67.0 (67.0, 64.3) | 33.2 ms | 5.10 | 6 |
| d-b1 | Flores Basin | B | 62.4 (62.6, 59.9) | 34.8 ms | 5.91 | 1 |

The map changes with every join, so the Domination pairs come from 2 maps:
- Absheron Refinery: +37% (39.45 mean to 54.0).
- Alyeska Terminus: +18% (56.9 to 67.0).

Flores Basin has a B run only. No run had a frame of 100 ms or more, an audio
underrun, an unsupported-SPU exit, or a non-zero exit. In a sampling profile of both
arms, the main PPU thread's share waiting on SPU jobs fell from 31.9% to 14.3%,
because the jobs finished sooner. Training frame dumps from both arms showed the
same picture: HUD, minimap, foliage and lighting intact, with no missing geometry.

`const-indirect` applies to raw job modules only. The preparation lifts with the
`runtime-v212` SDK, whose pinned lifter has `--const-indirect` (ps3recomp fork #223). The
jobs wrap every DMA wait in an interrupt window, `ila $rX,next ; bid $rX` and a conditional
`bie` back on, and the lift turns each of those into a transfer through the drain loop and the
dispatcher. The material flush jobs (module EAs `0x01362900`, `0x01378F00`, `0x01389B00`, the long
serial jobs the main thread polls on) have about 220 such branches each; their continuations make up
170 of 181 and 230 of 243 of the static-indirect entries, which also split the merged groups. With
the option, a branch whose target is a constant set in the same straight-line run is a direct branch,
except where the drain would take an interrupt at it. In the fork's synthetic DMA-wait loop
(`tools/test_spu_const_indirect.py --bench`, Mac M4 Pro) an iteration takes 8.3 ns instead of
44.5 ns. The WWS policy and the embedded SPU ELFs lift as with `v1`, so the native Edge geometry
seam below pins the same function.

`byte-idioms`, `inline-machstat` and `lean-calls` are further opt-ins that the default does not
select (for example `MAG_V212_SPU_LIFT=v1,const-indirect,byte-idioms`), for raw job modules only.
The `runtime-v212` pin (`0309b64b`) has them (ps3recomp fork #229 for the first two, #230 for
`lean-calls`); a pin before those fails the lift. `inline-machstat` also needs `inline-channels`,
and `lean-calls` needs `promote-regs`. Without them the pin's lifter gives the same output as
before: a relift of the default `v1,const-indirect` at `0109e38b` matches the ones at `d0aef7cd`
and `0a4e6044` byte for byte in all 92 generated sources, and neither `a9a3c96e` (fork #231, a Windows
audio fix), `3242c9a8` (fork #232, NP DRM licence-file answers), `f4afd6b5` (fork #233, an opt-in
Vulkan queue-order deadline and arrival reservations) nor `0a370b67` (fork #236, small texture writes)
changes a lifter source after
`0109e38b`. With `v1,const-indirect,byte-idioms`
the same inputs prepare and pass `--check`; 13,934 shufbs in the 33 raw job modules lift as
insertions. Adding `lean-calls`, 2,645 calls store and re-read only their callees' registers; the
WWS policy and the embedded ELFs are unchanged.

- `byte-idioms`: the material flush jobs write each scalar field as
  `lqd` / `cwd` / `shufb` / `stqd`. The `shufb` takes a mask from `cwd` (or `cbd`, `chd`, `cdd`)
  in 827 of the 1409 shufbs of module `0x01362900`, and the lift ran it as a general byte shuffle
  of about 15 x86-64-v3 instructions. With the option, such a `shufb` (generator in the same
  straight-line run, mask register not written since) is the insertion, about 3 instructions,
  and `rotqby`/`shlqby` by a register is one table-driven permute.
- `inline-machstat`: `rdch SPU_RdMachStat` (the interrupt-enable bit, read around every
  interrupt window) is read in the lifted code under `PS3RECOMP_SPU_CHANNEL_INLINE`, with no
  runtime call and no register store and reload around it. **Not recommended**: it measured slower
  (below). The registers it leaves dirty are stored at the next call instead.
- `lean-calls`: a direct call stores and re-reads only the registers its callee names, and those of
  everything the callee can call or branch to, instead of every dirty and live one. If the callee
  can reach an indirect branch with a computed target, a stop or code outside the lift, the call
  keeps the full store and reload.

**Replay measurements.** These are Mac (M4 Pro) replays of 240 recorded job runs (job I/O
recordings, 24 each of Main, DepthNormal, Shadow, Other and the material bind job `0x013AB880`, in
Training and 256-bot Domination). Each replay supplies the recorded entry state, transfer inputs and
service answers, forces the recorded lost reservations, and uses a deterministic decrementer. Every
arm reproduced the same transfers and exit state as `v1,const-indirect` in all 240. Mean per job
against `v1,const-indirect`, Training / Domination:

| Module | `+byte-idioms` arm64 | `+byte-idioms,lean-calls` arm64 | `+byte-idioms` x86-64-v3 (Rosetta) | `+byte-idioms,lean-calls` x86-64-v3 (Rosetta) |
|---|---|---|---|---|
| Main `0x01362900` | −2.9% / −2.5% | −2.9% / −2.6% | −4.9% / −4.8% | −4.2% / −5.1% |
| DepthNormal `0x01378F00` | −3.2% / −2.5% | −3.7% / −3.6% | −4.0% / −3.9% | −7.0% / −5.9% |
| Shadow `0x01389B00` | −2.1% / −1.7% | −4.2% / −3.8% | −6.9% / −7.1% | −9.6% / −10.2% |
| Other `0x0139A780` | −3.6% / −3.1% | −4.3% / −4.2% | −4.7% / −4.7% | −6.6% / −6.7% |

`inline-machstat` alone, on three Main recordings: +8% on x86-64-v3 under Rosetta and +0–2% on
arm64. With `byte-idioms` (`+byte-idioms,inline-machstat`), Main was 14% slower on x86-64-v3 under
Rosetta across all 48 recordings. Not yet measured in the game.

A/B of `const-indirect` on Windows (RTX 5090 PC, the 2.12 player build at main `15ceffa` with
the `runtime-v212` pin `ec154993`), with A (`v1`, the default then) and B
(`v1,const-indirect`) built from the same commit and swapped in place, with runs
interleaved:

| Training, 3 rounds | A (`v1`) | B (`v1,const-indirect`) |
| --- | --- | --- |
| guest fps per run | 101.56, 99.94, 100.28 | 103.74, 103.56, 104.29 |
| mean fps | 100.59 | 103.86 (+3.3%) |
| p99 frame | 21.95, 22.2, 21.85 ms | 20.95, 21.3, 21.5 ms |
| MAG CPU (cores) | 5.09, 5.07, 5.10 | 5.08, 5.01, 5.09 |
| audio underruns / late periods | 0 / 0 in every run | 0 / 0 in every run |

| 256-bot Domination run | Map | Arm | fps (median, p10) | p99 frame | MAG cores | Audio late periods |
| --- | --- | --- | --- | --- | --- | --- |
| d-a3 | Absheron Refinery | A | 54.5 (54.45, 53.0) | 38.5 ms | 6.04 | 1 |
| d-b3 | Absheron Refinery | B | 57.2 (57.15, 55.6) | 38.0 ms | 6.03 | 1 |
| d-a1 | Alyeska Terminus | A | 66.1 (66.15, 65.7) | 33.2 ms | 4.87 | 1 |
| d-a2 | Alyeska Terminus | A | 67.4 (66.9, 66.9) | 33.1 ms | 4.92 | 1 |
| d-b2 | Alyeska Terminus | B | 69.1 (68.95, 67.9) | 32.2 ms | 4.77 | 1 |
| d-b1 | Flores Basin | B | 63.6 (64.1, 61.5) | 34.5 ms | 5.51 | 1 |

The Domination pairs:
- Absheron Refinery: +5.0% (54.5 to 57.2).
- Alyeska Terminus: +3.5% (66.8 mean to 69.1).

Flores Basin has a B run only. Every run exited normally with no unsupported SPU
code, no frame of 100 ms or more and no audio underrun. Stats runs of each arm (one
Training and one Domination each) show where the time went:

| Measure (mean) | A (`v1`) | B (`v1,const-indirect`) |
| --- | --- | --- |
| Domination: main thread waiting at the SPU-job poll (PPU site `0x001A5BFC`) | 13.85% of time, 622 µs per wait | 7.9%, 396 µs |
| Material flush job `0x01362900`, Training / Domination | 4.62 / 4.78 ms | 4.25 / 4.11 ms |
| Material flush job `0x01378F00` | 3.54 ms | 3.10 ms |
| Material flush job `0x01389B00` | 1.08 ms | 0.98 ms |
| Material bind job `0x013AB880` | 8.9 µs | 8.0 µs |
| Multi-camera cull job `0x013E9280` | 116 µs | 111 µs |

Only Windows is measured. The option changes only the generated SPU code, which is
the same on every host, so 2.12 builds on every host take it, as they take `v1`.

The native Edge geometry seam (`tools/payload_override_hooks.py`) pins the policy's payload
function. With `promote-regs` in the receipt's `lift_options`, it takes the register-promoted
pin. That text is the v1.0 pin's with the 2.12 symbol prefix, because v1.0 lifts the policy with the
same lifter and options. The promoted registers are stored before the guarded call and reloaded
after it, as on v1.0. `inline-channels` does not change that function.

With `static-indirect`, each raw module also extends to the targets that
`wws_job_lift.discover_code` proves, and those targets become function entries
(`static_code_end`, `static_entries` in `provenance.json`). For a module with an
ELF extent, the lift still ends at the ELF extent, so its code is lifted once. A
proven end past that extent is refused. Two switches pick the registered spans at
run time, from one build:

- `MAG_V212_WWS_STATIC_INDIRECT=0` registers the statically extended modules with
  their direct-branch spans. The log line is
  `[mag] 2.12 WWS static indirect extent on|off for N module(s)`.
- `MAG_V212_WWS_ELF_EXTENT=0` registers each ELF-extent module with its statically
  extended span, or with its direct-branch span if that switch is also `0` or there
  was no static lift.

With both switches set to `0`, every module registers the same span as in a lift
without `static-indirect`. The other options only change the generated code and have
no run-time switch, except `--inline-channels`, which `PS3RECOMP_SPU_CHANNEL_INLINE=0`
turns off.

Select the published SDK candidate and its source-bound manifest as absolute
paths in `SDK_CANDIDATE_DIR` and `SDK_CANDIDATE_MANIFEST`. Configure a separate
directory for each image, replacing `EBOOT` with `mage_g` for the engine:

```sh
cmake -S . -B build/retail-v2.12/EBOOT -G Ninja \
  -DMAG_RETAIL_TARGET=retail-v2.12 -DMAG_V212_EXPERIMENTAL_BUILD=ON \
  -DMAG_IMAGE=EBOOT -DPS3RECOMP_DIR="$SDK_CANDIDATE_DIR" \
  -DMAG_RUNTIME_CANDIDATE_MANIFEST="$SDK_CANDIDATE_MANIFEST" \
  -DRECOMP_DIR="$PWD/generated/retail-v2.12/EBOOT" \
  -DMAG_FIRMWARE_DIR="$PWD/generated/retail-v2.12/firmware"
cmake --build build/retail-v2.12/EBOOT --parallel 2
```

The original PACE imports require the typed loaded-library API from
[SDK PR192](https://github.com/tekulvw/ps3recomp/pull/192), which is absent from the
normal runtime baseline. Until that API is part of a reviewed runtime pin, select
its explicit 2.12 SDK candidate with `MAG_RUNTIME_CANDIDATE_MANIFEST`, binding a clean
SDK commit and tree, framework hash, reviewed ancestor revision, target,
`codex/retail-v2.12` integration branch and a focused SDK source PR. This leaves
the ordinary runtime allowlist unchanged. Candidate manifests and local SDK paths
belong in ignored working data; no release tag is required or created by this flow.
The engine also queries optional upgrade licenses. [SDK PR193](https://github.com/tekulvw/ps3recomp/pull/193)
provides the native missing-license result and preserves an explicit error for
present files whose EDAT verification is unsupported. The base-game preparation
does not supply optional-content entitlements.

Native receipts retain `experimental: true` and `not_runtime_verified: true` and
bind the PPU, SPU, firmware, PACE and adapter sources. Execution requires separate
explicit disc and HDD roots. The launcher handoff verifies the exact updated
HDD engine, its native receipt and key hash at the actual spawn request; the
original availability check still runs for both engine and PACE. A test uses a
disposable HDD copy so the verified assembled installation remains unchanged.
The observed launcher settings come from `tpps.psarc.sdat`, which takes precedence
over the same member in `game.psarc.sdat`. A bounded headless bootstrap uses
`tools/v212_boot_probe.py`, requiring a verified private TPPS settings proof with
literal closed-loopback endpoints. It checks ownership and stops/reaps its exact
process group; logs and receipts stay ignored. This tool exposes no live-host or
input-injection option. Its loopback settings checks are not an OS egress sandbox.
The engine has a separately qualified settings callback and original account
setter with its own TOC. Local mode requires configured `UseNPTicket=false` and
a matching selected name, or an empty unlocked name passed to the original setter.
A process handoff must select that fresh engine profile;
the launcher's in-memory identity is not transferred implicitly.

## Entitlements

Retail 2.12 grants an add-on pack only to a player who has it installed. The
game gates each pack's mode by itself, as it did on the PS3.

| Pack | Content ID | Licence file the game checks | Game type ID |
|---|---|---|---|
| Interdiction | `UP9000-BCUS98110_00-MAGPOWERPACK0001` | `/dev_hdd0/game/BCUS98110/USRDIR/edat/power_pack_1.edat` | 3 |
| Escalation | `UP9000-BCUS98110_00-MAGPOWERPACK0002` | `/dev_hdd0/game/BCUS98110/USRDIR/edat/power_pack_2.edat` | 1 |

### How the game decides
- **Products.** The game's unlock table lists its add-on products by name:
  `power_pack_1`, `power_pack_2`, `gear_pack_1`, `demo_mag_unlock` and
  `mag_unlock`. Each pack product names the game type it unlocks.
- **A licence file, not an NP entitlement ID.** At start the engine asks
  `sceNpDrmIsAvailable2` about `edat/<product>.edat` for each product, and
  records "owned" when the answer is `CELL_OK`. A pack's EDAT is a 320-byte
  licence token, copied with the pack's maps.
  - No NP entitlement ID is involved: no `sceNpManagerGetEntitlement*` or
    `sceNpDrmVerifyUpgradeLicense*` query names a pack.
  - `gear_pack_1.edat` comes with the base 2.12 update, so it stays owned.
- **The switch.** `MAGClientNetConfig.CheckEntitlements` makes the engine use
  those answers. With it `false`, every product reads as owned.
  - The retail root settings set it to `true`.
  - The player settings overlay (`src/player_server_overlay_portable.cpp`)
    also writes `true` as its last line.
  - Overlays from earlier versions wrote `false`. Their identity line was
    `entitlement_policy=retail-v212-all-owned-v1`, so they are rebuilt.
- **The runtime answers for the file** (fork
  [#232](https://github.com/tekulvw/ps3recomp/pull/232)). An installed licence
  answers `CELL_OK`. A missing one answers `CELL_ENOENT`, so the game sees the
  pack as not owned. Each answer is logged as `available` or `not installed`.
  A present licence is not verified, so an installed pack needs no console
  licence (RIF or RAP).

### What a player sees
- **Which modes are owned.** After NP sign-in, the client builds a per-game-type
  owned set from the owned products and their game types. A base mode, one no
  product lists, is always owned.
  - The front end asks for each mode's queue status.
  - A mode whose pack is not owned reads `kQueueNotEntitled`. The client
    decides this itself; it is not a server reply.
- **Pack installed:** the mode is offered and plays.
- **Pack not installed:** the mode's tile is shown locked, not hidden.
  - On the deploy screen, the tile dims and shows the game's "not entitled"
    message. Selecting it does nothing.
  - The auto-match widget shows the mode's lock icon and queues it as off.
  - The queue and deploy screens offer no purchase.
  - The pack's Armory items are locked too, as on the PS3.
- **The server.** After NP sign-in, the client sends its owned product indices
  in message 0x0257. With this change they are true, so the server can refuse a
  join for a pack the player does not own.
  - The refusal to use is `kNetJoinGNotEntitled` (NetResult 24).
  - The client shows it as a recoverable join-error popup, like Game Full.

The engine's store and purchase flows stay explicitly unsupported. The
main-menu Store entry and a locked character slot both call the store, and
both stop the menu's input first. With no store they probably leave the menu
without input. A pack that is not installed reaches neither.

### What each launch logs
- `src/v212_addon_packs.h` reports what the game will see. Its list of packs
  matches the installer's DLC profile (`profiles/retail-v2.12-dlc.json`), and
  `tests/test_v212_addon_packs.py` checks that.
- At start, both the launcher log and the engine log carry one line per pack,
  then the granted set:

  ```text
  [mag-2.12] add-on Escalation (UP9000-BCUS98110_00-MAGPOWERPACK0002): not installed; no entitlement, so the game locks its mode
  [mag-2.12] add-on entitlements granted: Interdiction
  ```

- A licence without all of its maps is reported as `INCOMPLETE`: the game would
  offer the mode and then fail to load the map. Add the pack again with the
  installer.
- A map that is not the size of the original is reported as `WRONG MAP FILES`,
  with both sizes: it is damaged, incomplete or another version, and the game
  may load it without its ground. Only the size is checked at launch. The
  installer compares the contents when it imports the pack
  ([Additional local PKGs](../installer/README.md#additional-local-pkgs)).

### NP queries: the runtime grant
`PS3RECOMP_NP_ENTITLEMENTS=*` stays a compiled runtime default for 2.12 builds
only ([ps3recomp-flags.md](ps3recomp-flags.md)). It answers queries by NP ID,
which the add-on packs never use:
- upgrade licences: the demo-to-full-game unlock IDs;
- entitlements by ID: an owned entitlement is non-consumable, with nothing left
  to consume.

`*` lists no IDs, so the engine's consumable products stay unowned until the
server economy is ready. The store and purchase flows stay explicitly
unsupported. `UnlockAllItems` keeps its retail value: it is a local-host debug
switch that unlocks every item, not an entitlement grant.

### Lab-prepared settings
The private lab chain (`tools/v212_settings_author.py`, `tools/v212_boot_probe.py`)
still writes and requires `CheckEntitlements = false` in its prepared settings
archives, so lab runs keep every pack owned. The player path described above
does not use those archives.

## Level check

The game moves the local character only while the ground is ready: the level's
ground and collision block (`resource_blocks/physics.zrb` in its archive) is
loaded, and the collision grid's cell under the character is active. When either
is missing, the game prints nothing and never tries again. The player spawns,
looks around and fires, but cannot move, settle on the ground or land a jump.
Any mode and level can do this, from the disc or from `dev_hdd0`.

A damaged or different level archive is one cause. The game's own logic can do
it with good files too: it can refuse the request for the block, or the grid can
stop following the camera. The grid keeps the camera position it last followed.
Once that is NaN, no later position differs from it by the game's comparison, so
the grid stays where it is.

`src/v212_level_check.h` looks once a second from the session monitor's writer
thread and gives each match one verdict.

| State | `ground` / `problem` | Reinstalling named |
|---|---|---|
| Block loaded, cell under the player active (or no grid) | `ready` | |
| No pointer to the block: never found in the level | `not_found` | yes |
| Request accepted, neither loaded nor pending: the read failed | `load_failed` | yes |
| Pending flag only: the read is still in flight | `still_loading` | yes |
| Block found, accepted byte 0: refused at the start (budget, allocation, or the start of the read) | `request_refused` | no |
| Request count above 1: a stale count, so nothing was asked for | `request_skipped` | no |
| Block loaded, cell under the player inactive | `cell_inactive` | no |
| The same, with a NaN camera position in the grid | `nan_camera` | no |
| Something could not be read or was not plausible | `unreadable` | |

**The engine log** gets:
- **One status line per match**, `[mag-2.12] level <level>: ground=<state> ...`,
  when the ground is ready, or after 10 s on foot without it. After 10 s of
  unreadable values it says `ground=unreadable` and stops.
- **A problem line**, `[mag-2.12] LEVEL PROBLEM in <level>: ...`, when the player
  has been on foot for 10 s in one place without ready ground. A player who
  moves never gets one.
- **A late line**, `ground=ready LATE`, if the ground is ready after one of the
  others said it was not. It tells a very late load from a failed one.

Both longer lines carry the evidence as `key=value` pairs:

| Key | Meaning |
|---|---|
| `block_null`, `block_status` | whether there is a block, and its raw status word: 1 loaded, 4 cancelled, 8 read pending |
| `request_accepted`, `request_count` | the request's accepted byte, and how often the block was asked for (normally 1) |
| `budget_used`, `budget_limit` | the memory budget the request is checked against |
| `grid` | the collision grid's address |
| `first_look_s`, `first_camera`, `first_camera_nan`, `first_grid_started` | the grid's last camera position (x,z) and started byte at the first look that found this level's grid, and how many seconds after the level was opened that was |
| `spawn_camera`, `spawn_camera_nan`, `spawn_grid_started` | the same at the player's first look on foot |
| `camera_nan_looks` | how many looks at this level found a NaN camera |
| `cell`, `cell_active` | the cell under the player and the word the game tests |
| `archive`, `archive_bytes` | the archive the game opened, and its size on disk |
| `archive_expected_bytes`, `file_damaged` | for an add-on pack's map, the original's size; and `true` when the ground did not load and the size on disk differs |
| `level_open_s`, `on_foot_s`, `first_level`, `level_loads` | times since the level was opened and since the player spawned, and whether this was the first level since the engine started |
| `source_commit`, `version` | this client's build |

Looks run from the engine's start, also while a level loads, so the first one
comes within about a second of the grid's creation. A state that lasts less than
a second can be missed; a NaN camera position does not go away by itself.

A problem also adds the evidence to the session summary as a `level_problems`
entry, which makes the session a report
([When a report is made](player-settings.md#when-a-report-is-made)). The report
names the client's version itself, so the entry leaves that out. And the player
gets a message when the game closes, by the same route as a refused sign-in: the
engine leaves `game-notice.txt` in the launch's player folder, and the supervisor
shows it once and keeps it with the launch's logs. It suggests joining again and
restarting MAG, and names reinstalling only for the states above that allow a
bad file. Ground that is ready after all adds `ready_s` to the entry and drops
the message.

One case is not neutral. When the block did not load and the archive on disk is
not the size of the original, the problem line, the report and the message say
that the map's files are damaged or incomplete, and lead with reinstalling. The
sizes come from `src/v212_addon_packs.h`, which lists only the six Interdiction
and Escalation maps. For any other map, the disc's included, no size is known, so
the wording stays neutral and only `archive_bytes` is logged.

The check only reads, and checks every pointer, index and size it reads. It never
writes guest memory, calls guest code or stops a guest thread.
`profiles/retail-v2.12-level-check.json` binds the addresses to the exact engine
image, checked at configure time and again in the loaded image; for any other
image the check says it is off and installs nothing. Retail v1.0 builds do not
compile it. It needs the native controls (which say when the player is on foot)
and a session summary, both on in a packaged player.

To add evidence, read it in `V212LevelReader::probe()` and name it in
`v212_level_facts()`. It then reaches the log lines, the summary and the report.
The source commit comes from the installer (`MAG_SOURCE_REVISION`), which takes it
from its source kit or its own release record, or from the checkout's own HEAD. A
build that knows none of them says `unknown`, and so does one from a kit whose
source files were edited after the commit.

## Original movie playback

Engine generation automatically applies its own exact-image movie-picture review.
It brackets the original graphics-frame selection and binds the selected immutable
picture to the original texture descriptor. The original texture-copy routine
captures that identity at the actual FIFO offset word before publishing the
command. Removing the annotations restores the original generated instructions;
the port does not skip movies or invent completion events. The engine's format
block and functions have independent 2.12 guards, rather than v1 addresses.

Build with the managed FFmpeg 9 dependencies and `PS3RECOMP_SAIL_FFMPEG=ON`, using
explicit include/library paths from the installer dependency prefix when needed.
A decoder-enabled 2.12 engine receipt requires the reviewed picture-capture
metadata and instrumentation. A plain decoder build without that capture can
publish a picture whose FIFO identity the checked renderer must reject, freezing
reference publication. That is an executed failure, not a supported movie mode.

The offline probe's explicit `--movies --image mage_g` mode requires that verified
build capability and enables timed Sail, ATRAC presentation and checked GCM
references together. It retains the same closed-loopback, headless, muted,
no-input and bounded-cleanup behavior. A bounded offline run completed all 179 THX pictures and all 1,806 MAG intro
pictures, performed the original close/finalize and rendered the original title
screen with its Continue prompt. Separate runs of the same binary stopped at
earlier startup boundaries, so startup stability remains unproven. This title
screen does not establish character or login acceptance.

For a complete natural intro, `--image mage_g --movies --full-intro` selects a
fixed 120-second offline diagnostic. The 1,806-picture MAG movie plus THX and
original startup exceed the ordinary one-minute probe budget. This explicit mode
keeps input disabled, checks the decoder and picture-capture receipts and retains
owned cleanup and the log cap. Omit `--seconds`, or supply exactly `120`; other
overrides reject. Ordinary offline, visible, connected and session probes retain
their existing limits.

## Connected character harness

`tools/v212_connected_harness.py` extends the owned controller interface through
the original launcher-to-engine handoff. Its separate owner record must grant
engine and character actions for the isolated actor; auth-only launcher readiness
is rejected. The source-bound canonical images, original installed SELF pair,
settings archive, runtime candidate and handoff request are checked again before
starting the hash-identical engine copy in the stable private MAG bundle.

One explicit maximum of 180 seconds and 8 MiB of console output covers both
processes. The launcher remains headless and requires its genuine exit-90 spawn
request. The engine receives a fresh connected identity and environment, its own
D1 controller/OSK mailboxes and periodic latest-frame capture. The offline
controller CLI retains its loopback-only policy and one-minute limit.

Use this tool's own `status`, `press`, `osk-confirm` and `stop` companions with the
same private run directory. Status and input recheck the current owner GO; exact
owned cleanup remains available after GO revocation. Every process and controller
receipt remains private. These permissions do not enable gameplay services or
establish native character/login acceptance without an actual connected run.

## Offline SPU audit

```sh
.venv/bin/python tools/target_spu_audit.py --target retail-v2.12 \
  --sdk local/ps3recomp-runtime
```

The default output is `analysis/retail-v2.12/spu-lift-audit/`. Use a new `--output`
directory for another audit. It validates the selected profile and framework-pinned
runtime SDK, inventories embedded SPU ELFs and raw WWS modules, and generates fresh
audit-only lifts with diagnostic manifests. The known policy region is accepted
only after its source-bound hash matches. Sectionless SPU images use program headers.

`audit.json` records tool/input hashes, discovery occurrences, unsupported code,
unresolved direct targets, unknown roles, timeouts and failures. Each subprocess is
bounded, and a ten-minute phase limit prevents unbounded generation. No production
registrations are emitted. A nonzero CLI exit with a completed report can mean that
hazards were found; it must not be converted into a coverage pass.

## First real-input audit

The original 2.12 launcher and engine were prepared and inventoried successfully.
The inventory found 6,840 launcher and 56,130 engine function candidates; these are
heuristic discovery counts rather than proof of execution coverage.

| PPU census from the pinned lifter | Launcher | Engine |
| --- | ---: | ---: |
| Non-`.word` unsupported markers | 6 | 10 |
| `.word` markers needing classification | 3,532 | 26,006 |
| Unresolved-target marker stubs | 0 | 0 |
| Fallthrough-into-gap candidates | 0 | 3 |
| Static branch targets outside the input function map | 1,963 | 22,089 |

The non-word markers are `vexptefp` and `vlogefp` in both images, plus `vsubuws`
in the engine. The runtime has helpers for some of these; this does not establish
that the selected older PPU lifter emits the correct calls. Updating or splicing a
lifter requires its own source-bound validation, not a pin/allowlist bypass.

The corrected SPU audit covered 11 unique embedded ELFs, 33 raw WWS modules and
one exact known policy region. All 45 entry symbols were generated. Its census
reported 310 unsupported words: 306 in two sectionless ELFs and four in the known
policy. It also reported 61 unresolved direct targets in embedded ELFs, 150 in
raw WWS modules and one in the policy. Forty-four program roles remain unattributed.

These are initial census findings, not 310 proven reachable failures or a claim
that the raw-module analysis is complete. `.word` sites can include embedded data,
and branch scans can include data interpreted as instructions. Conversely, zero
TODO markers cannot prove indirect-call or ABI coverage. The PPU audit writes a
census baseline by design; a zero exit only means the census was retained.

With the newer explicit lifter role, all 21 launcher/engine PPU translation units
pass syntax checks without non-word TODOs, unresolved targets or missing
continuations. The three engine fallthrough candidates were input-map boundary
errors; their actual next functions are emitted and registered. Word-marker
censuses and executed halt guards remain. All 46 prepared SPU C units also compile.

Source-bound native launcher probes now verify the original local account setter,
configured no-ticket mode, and the rendered three-faction background. Against a
reserved nonserving loopback endpoint, the original SCERT client reaches its
generic connection-failure/retry path. The selected TCP setting reaches the actual
MAPS connect method; later UDP behavior remains unclassified.

The engine probes execute original SPURS work. The optional-license query
was qualified separately; Lua's nonlocal-return gap is handled by the exact
profile above. The engine identity policy runs at the original connection
consumer, after all authored settings tables have been parsed. A private literal
`MAGCharacterData.PlayerName` selects the isolated actor through the original
settings reader. The bounded engine probe now renders its initial Sony intro.
These findings do not establish menu progression, character creation, login or
real-match acceptance. Further connected engine and character probes require
the isolated server owner's availability and source-bound capture handoff.

## Bounded WWS fence observation

The offline interactive harness has an explicit `--trace-wws-fence` option. It
requires a native engine receipt bound to the observer source, header, exact-image
profile, verification helper and generated guard header. It sets only
`MAG_V212_WWS_FENCE_TRACE=1` after the normal environment sanitization; an inherited
value cannot enable the option. The option enables neither sockets nor controller
input. Existing explicit controller commands and focus cancellation remain unchanged.

The engine installs this observer immediately after the real LV2 syscall table is
initialized. With the flag absent, `0`, or any value other than exactly `1`, it
leaves the table untouched. When enabled, it requires the original syscall141
handler to be `sys_timer_usleep`, validates the loaded wait/predicate/veneer spans,
and forwards every timer call to the saved handler exactly once. The handler still
owns the sleep and return value. No generated PPU body needs to change.

Only the exact engine's ten-microsecond wait with LR `0x001A5BFC` or `0x001A5C44`
and `r30 == r28 + 0x2A0` qualifies. After observing the same job, token, handle,
shared address and guest thread for at least250ms, it copies the bounded channel3
marker fields and28 opaque BE32 words at shared offsets `+0x00..+0x6C`.
The raw header remains opaque; the separately qualified next-entry fields below
follow only the stated vector/entry/counter addresses.
At most eight snapshots are emitted per process, at least one second
apart for a given wait. Each record includes the job/token, handle/shared address,
eight BE16 fields, minimum of fields1–7, the unsigned token comparison, module
pointer, countdown and guest thread identity. LR identifies the reviewed wait;
`thread_entry_cia` is stale entry metadata and is not a sampled program counter.

These are sequential observations of concurrently changing fields, explicitly
marked `non_atomic=1`. A matching minimum is diagnostic evidence, not an atomic
completion publication. Out-of-range or changing identities decline capture.
The observer never writes guest memory, advances a fence, changes sleep arguments,
or supplies completion. It leaves existing cache files, HDD mounts and cold/warm
state untouched. There is no generic SPURS log switch enabled by this option.

The separate offline `--trace-spurs-dispatch` option enables the existing generic
SDK scheduler diagnostic with the fixed value `PS3RECOMP_SPURS_DISPATCH_DIAG=10:1`:
one second beginning ten seconds after the first SDK kernel pass. The harness
requires the separately qualified `libs/spurs/cellSpurs.c` source hash, records
that identity, window and cap in the session/result, and verifies that source
remains unchanged after the run. No arbitrary diagnostic window is exposed.
Inherited scheduler variables are discarded by the same clean environment as all
other probe modes. READY_TARGET, freshness, SELF_DISPATCH and module-preemption
behavior flags remain unset. Socket and focus/input policies remain unchanged.

The SDK diagnostic describes workload-admission reasons and paired policy-module
dispatch/return records. It has its own400,000-line maximum; the owned harness's
8MiB console limit and ordinary60-second deadline remain independently enforced.
A missing return inside a one-second capture window does not establish that a
policy invocation never returns. This option requires no native rebuild and can
be combined with the eight-record WWS fence observer to relate scheduler activity
to an actually pending job token. It does not force dispatch or completion.

Fence records also retain `qpc_us`, the existing admission clock sample, beside
`elapsed_us`. It adds no clock call. Correlate it with SDK diagnostic nanoseconds
only after checking their clock origins; aggregate host samples alone cannot
establish ordered dispatch/return events.

The exact original policy at engine EA `0x014D1680` (12,032 bytes,
SHA256 `6a3af90518af72ed790b36b2081ab2040237d378bf3644d4461356b44bcfc58a`)
qualifies one bounded next-entry observation. The profile verifies that module and
its claim, selector-addressing and dependency-counter instruction spans against
the exact engine. The observer reads fixed array3 and, separately, the selected
array when the snapshot's `BE16(shared+0x0A)` is0–3. It retains full `shared+8`
as `selector_word` and its lower half as `selector_low16`. The original policy
rotates the full word; its LS-address and pointer-rotation operations give the
same address selections for these admitted lower-half values. This does not
claim an explicit original u16 extraction or assign meaning to upper-half bits.

For each admitted array it reads the BE32 vector at `shared+0x30+4*index` and the
BE16 next value at `shared+0x40+16*index+2`, then checks `arrayEA+8*N` in64-bit
arithmetic before copying the two entry words. It applies no modulo or capacity
mask. Only raw entry types2 and5 permit following entry word1 to four bounded
counter bytes: BE16 count, u8 workload ID and u8 ready value. Other types remain
raw metadata. Null, overflowing, changing or out-of-bounds entry addresses decline
only that metadata; an invalid counter declines only the counter fields. The
primary fence record and original timer handler still proceed. Every record
remains a sequential, non-atomic observation, not a claim or completion change.

## Fixed Renderer gate writer trace

The offline interactive harness's explicit `--trace-renderer-gate-writes` option
sets exactly these five existing SDK values after environment sanitization:

```text
PPU_WWATCH=01768914
PPU_WWATCH_LEN=32
PPU_WWATCH_MAX=2048
PS3RECOMP_SPU_LINE_WATCH=01768914:0:20
PS3RECOMP_SPU_PUT_WATCH=01768914
```

It requires exact source capabilities for the reviewed SDK's PPU loader/memory
accessors and SPU atomic/DMA/inline-channel paths. Session/result metadata retain
those source hashes, fixed address, windows, caps and coverage limits; the sources
are rehashed after the run. It admits no arbitrary address/window override and
keeps the ordinary60-second deadline and8MiB console limit. It rejects combining
this mode with the separate120-second full-intro diagnostic. The existing fence
observer may be enabled separately; generic dispatch diagnostics are not enabled
implicitly. No native rebuild is required for this harness option.

The fixed gate address came from an observed Renderer type2 dependency entry.
If a later fence record names a different counter, records at `0x01768914` are
unqualified for that new gate; the harness never silently follows another address.
A count of65535 can represent a closed gate and is not proof of underflow.

The PPU watch covers store starting addresses in `0x01768910..0x01768930` with
cap2048. Normal guest stores report before validation/commit;64-bit stores can
report as two32-bit halves. Successful normal conditional stores report after
success. HLE inline reports have a separate cap64, are armed when the guest watch
window initializes, and omit guest function/PC/LR. Raw host memcpy/memset/direct
VM writes can be missed. Presence of PPU_WWATCH routes stores through logging
instead of the inline bypass and can perturb timing.

The SPU atomic watch covers committed PUTLLC/PUTLLUC/PUTQLLUC lines for20 seconds
from its first helper invocation, capped at400,000 reports. It runs after lock
release, so the printed word can race later writers and a line commit need not
change this word. Ordinary PUT/list-element PUT/SDCRZ reports are attempts before
validation/commit, capped at20,000. Their proposed four-byte view can include bytes
outside a short transfer, and writes starting inside later bytes of the watched
word can escape the predicate. ContextPC need not be the exact MFC instruction.
Missing/capped output cannot establish the absence of a writer.

Page-guard variables remain absent, including `PPU_WW_GUARD` even with value0,
`PS3RECOMP_VM_WRITE_WATCH` and its strict variant. Reservation bypass, coherence
scheme and scheduling behavior overrides remain absent. The option changes no
intentional guest state, socket policy, input/focus behavior, cache or HDD mounts.
It is not an all-writer proof or a completion override.

Two mutually exclusive `--renderer-gate-control` choices isolate diagnostic path
selection. They reuse the same six-file source capability and post-run hash check,
keep the60-second/8MiB limits, and reject full-intro mode. They cannot be combined
with `--trace-renderer-gate-writes`; there are no custom values or windows.

| Control | Exact added environment | Meaning |
| --- | --- | --- |
| `ppu-slow` | `PPU_WWATCH=0` only | Presence selects the fallback PPU accessor path; numericEA0 arms no window and emits no target writer capture. No SPU watch is enabled. |
| `spu-only` | `PS3RECOMP_SPU_LINE_WATCH=01768914:0:20`, `PS3RECOMP_SPU_PUT_WATCH=01768914` only | Leaves PPU_WWATCH absent and the compiled PPU fast-store path eligible. Enables only the existing bounded SPU watches. |

Session/result metadata name the control variant, exact environment, active hooks,
PPU path selection and applicable timing/coverage limits. The PPU-slow control
still performs fallback diagnostic checks and can alter timing; it is not a
cost-neutral selector. SPU-only retains the atomic/PUT reporting limits above,
with no PPU/HLE writer coverage. Neither control proves masking, an all-writer
history, or a root cause. The existing clean environment leaves page guards,
coherence schemes, scheduler overrides and opt-in SPU fast switches absent.

## Deferred Renderer producer atomics

`tools.v212_interactive_harness run --trace-renderer-producer-atomics` selects a
separate default-off diagnostic. It requires the exact engine, both qualified
producer modules and the qualified original policy module, a source-bound native receipt, and the reviewed generic SDK
atomic-recorder API. It is exclusive with the full writer trace and both path
controls, rejects the120-second intro mode, and retains the ordinary60-second
owned deadline and8MiB console limit. It implies `--trace-wws-fence` and records
that implication in the session and result. It enables neither host sockets nor
PPU watches, page guards, scheduler overrides or different input behavior.

Before guest threads, the title adapter configures the generic recorder through
the required version1 configure_ex extension once for
wordEA `0x01768914` and resident code IDs308268075/407581476. The loaded original
modules and metadata qualification are verified against
[the exact profile](../profiles/retail-v2.12-renderer-atomics.json). Old SDKs still
build and run with the diagnostic off; requesting it without the configure_ex
capability fails closed.
The harness checks the SDK implementation sources before launch and rehashes them
after the owned run. Source registration does not establish runtime acceptance.

The SDK retains the last256 publication tickets from those two resident programs
and unselected PUTLLC attempts whose proposed watched word differs from their
matching-line reservation snapshot. Unselected GET/UC operations and unchanged
proposals remain excluded. Attempts with invalidated reservations can still be
recorded, with their actual failure status. The adapter labels code0/context379826064
as the source-qualified policy context and retains other admitted PUTLLC writers
as raw_unqualified evidence, without operand decoding.
There is no time window or hot printing. At the first qualified250ms fence wait whose actual gate counter is `0x01768914`,
the adapter snapshots once and prints at most256 numeric records, retained window
bounds and loss/overwrite/skipped counters. These are first/last retained records,
not first-ever history. Snapshot copying can skip busy or overwritten slots and
the counters are not an atomic global cut. GETLLAR values are returned LS data;
PUT values are proposals captured before the operation, with status afterward.
ContextPC and raw preferred register words are observations, not exact storePC or
universal operand meanings. The adapter prints matching earlier GET/PUTLLC pairs
as candidate proposed-minus-returned arithmetic only. It does not decode K,
claim a committed delta, infer underflow, or prove the absence of other writers.
Recording, snapshotting and printing can still perturb timing.

The same one-time dump reads min(observed submitted marker,32) raw headers from
the admitted selected array, with an explicit cap/truncation field. It compares
the validated handle+0x20 PPU writer-array pointer with that selected array and
logs submitted/next/selector values before and after the bounded copy. Changes
are reported; unchanged values are not an atomic-snapshot proof. Narrow type1
job metadata remains limited to the first three entries (indices0–2). Type1 permits only a16-aligned, nonzero, mapped jobslot of0x2B0
bytes and an encoded byte count at most0x100. It copies numeric queued-header,
builder, userdata-address, self, token and handle fields. Only the exact qualified
builder plus self==recordEA admit two gather pairs and one prefix word; userdata
is followed for eight bytes only inside the encoded record span. If the actual
next gate counter is exactly `0x01768914`, it also reads four opaque BE32 words
at the containing fixed image/BSS descriptor `0x01768910`. Every followed range
uses a read-only committed/readable page query; no demand commit or page change
is performed. Invalid metadata declines only that entry. These are current,
sequential, racy reads. Completed slots can be reused, so they establish neither
historical staged K nor admission, completion or generation. There is no broad
memory dump or arbitrary pointer adaptation.

Recorder timestamps follow SDK `spu_host_ns`: Darwin `CLOCK_MONOTONIC_RAW`,
Windows QPC normalized to nanoseconds, and other hosts `CLOCK_MONOTONIC`.
Darwin fence `ps3_qpc_us` uses a different monotonic clock domain. The one-time
dump brackets a fresh RAW reading with two fence-clock readings and logs all
three for approximate origin/skew correlation. Do not directly subtract record
nanoseconds/1000 from fence microseconds. The bracket is a current calibration,
not a clock-synchronized historical snapshot or exact ordering between threads.

A non-target fence wait consumes no recorder snapshot or one-time reservation.
Transient waits at other queue entries can continue normally and do not establish
a persistent counter freeze. Only the existing source-qualified next-counter
admission for `0x01768914` permits this dump; it does not classify all waits.

The owner-GO connected harness accepts the same explicit
`--trace-renderer-producer-atomics` selection. It qualifies the existing native
observer and SDK recorder sources before either phase, enables the recorder and
implied fence trace only for the engine, and retains and rehashes those sources
after cleanup. Its result and session record the exact capabilities and shared
budgets: at most180 seconds total across launcher and engine, and8MiB total logs.
Both phases retain HTTP capture-only protection. Default connected runs leave
the diagnostic flags absent; offline recorder runs retain their60-second cap.
This changes no native code or input admission and adds no new log producer.

## Reviewed inline coherent reads

The optional engine-only profile
`profiles/retail-v2.12-ppu-coherent-reads.json` integrates the standalone SDK201
marked-line read API while keeping `lifter-ppu-v212` pinned to e019. It does not
apply to v1, EBOOT, PACE, SRE or other generated headers. Unselected875 builds
retain their existing path. An engine built with the201 API must carry the
reviewed header transform; a transformed engine must use the matching semantic
SDK sources. Build preflight and runtime receipts reject either mismatch.

Fresh generation selects the profile explicitly:

```sh
python3 -m tools.lift --target retail-v2.12 --image mage_g \
  --sdk <pinned-e019-lifter> --nonlocal-profile profiles/retail-v2.12-nonlocal.json \
  --coherent-reads-profile profiles/retail-v2.12-ppu-coherent-reads.json \
  --output <fresh-generated-directory>
```

For an existing complete reviewed lift, preserve a checkpoint, then use a fresh
output directory. This validates the exact engine and header preimage, every
recorded output, existing nonlocal/movie reviews, and the e019 generator role:

```sh
python3 -m tools.v212_ppu_coherent_reads \
  --base <complete-reviewed-engine-lift> --output <fresh-generated-directory> \
  --elf <exact-engine-ELF> \
  --profile profiles/retail-v2.12-ppu-coherent-reads.json
```

The tool copies and verifies the existing files, changes only `ppu_recomp.h` and
`provenance.json`, and retains every CPP byte and existing review. No root build
or generated directory is edited in place. The changed common header requires
rebuilding its19 engine translation units; it does not regenerate their bodies.

Normal marked inline loads fall back through the original bounds/diagnostic
selection to the SDK reader. Marked raw scalar reads use the raw-copy helper,
and a marked raw quadword uses one16-byte helper call. Unmarked atomic/unaligned
paths, byte order and raw stores remain unchanged. Helper errors fail closed.
The SDK uses existing default/version writer ownership, including nested host
sections, without changing marks, epochs, reservations, notifications or guest
bytes. Unaligned cross-line reads are piecewise. A reader that chose the fast
path before a line's first mark can still overlap that first publication. This
is not an all-memory or all-writer atomicity guarantee.

The review records both header hashes, canonical generic fragment identities,
profile/tool hashes and the semantic component's API/ownership/version/loader
source hashes, with the fork commit and pull request whose files they are
(`semantic_component_revision`, `semantic_component_source_pr`). The actual whole-SDK
revision/tree/framework remains independently bound by the normal target pin or
explicit candidate manifest. A combined source candidate may have another HEAD while
retaining those exact semantic files; no runtime or generator allowlist is expanded
by this profile.

A `runtime-v212` pin move that changes any of those files needs a source review
and a record update in the same pull request: new hashes, the revision and pull
request they come from, and `PROFILE_SHA256` in `tools/v212_ppu_coherent_reads.py`.
Without it every 2.12 engine configure fails ("Coherent-read SDK semantic capability
missing or changed"). `tools/check_runtime_pin_gates.py` runs this and the other
pin gates on the pinned sources in CI (Linux and Windows) and after
`tools/fetch_ps3recomp.py`, without game files.

Semantic source reviews:

- Fork #201 (`e47861c2`): the read API, `ps3_spu_ppu_read_copy`, and its default
  (global lock line) and version (per-line ownership) paths.
- Fork #215 (`328a98aa`, pinned by #464): `ps3_spu_ppu_read_copy` keeps its entry
  points, arguments, results and ownership. An uncontended marked line is now taken
  with one compare-and-swap (`spu_cohv_try_lock`: the same writing mark and release
  fence as `spu_cohv_lock`, never a wait) and falls back to `spu_cohv_lock`; lines
  this thread's host section owns are still not reacquired; release is still
  `spu_cohv_unlock_unchanged`. errno is saved and restored only around the waits
  that can touch it (the default path's lock-line wait, the version path's
  contended `spu_cohv_lock`); the rest of the path calls nothing that sets errno,
  so the header's "preserves errno" contract holds. The read API header, its
  version (1), the marked-line predicate, the loader and the generator are
  unchanged, so the header transform and its fail-closed helper are unaffected.
  The synthetic regression above passes on this source (plain and UBSan) and the
  untransformed control still fails at the manufactured partial publication.
- Fork #219 and #221 (`e9b1ca37`, pinned at `fb5b147d`): #219 adds an opt-in
  lock-free snapshot inside `ps3_spu_ppu_read_copy` (`PS3RECOMP_PPU_READ_SNAPSHOT=1`,
  version counters only). With it, a marked load of 1, 2, 4 or 8 naturally aligned
  bytes, or 16 at 8-byte alignment, inside one line first reads the line's count,
  the value, an acquire fence and the count again (`spu_cohv_try_read`), and keeps
  the value only when no writer owned the line and the count did not move: the
  bytes a reader holding the line would have seen. Otherwise, including a line this
  thread's host section owns, it takes the line as before. Off, the path is that of
  #215 plus one statistics test. The header gains only a test hook
  (`ps3_spu_ppu_read_snapshot_force`); its API version stays 1. #221 changes only
  `ppu_loader.cpp`'s indirect-call table layout and fast path, not its memory
  accessors or coherence. The synthetic regression passes with the snapshot off and
  on, and the untransformed control still fails. With `PS3RECOMP_COH_STATS=1` (a
  diagnostic), the periodic statistics print can run inside the read and change
  errno; ordinary builds leave it off.
- Fork #228 (`0a4e6044`, pinned at `0a4e6044`): adds opt-in quiet coherence lines
  (`PS3RECOMP_COH_QUIET_LINES=1|2`, version counters only, specified in the fork's
  `docs/COH_QUIET_LINES.md`). Its code is `spu_coh_quiet.h` and `spu_coh_quiet.inc`,
  which `spu_coherency.c` includes, so the record now hashes both. With the
  variable unset (the default) the mode word stays 0, and every new call in the
  read, store and reservation paths is behind `quiet_on()`, apart from one atomic
  OR on a line's first mark into a protocol bitmap that nothing reads while the mode
  is off. Reviewed with the mode off:
  - Entry points: `ps3_spu_ppu_read_copy` keeps its signature, arguments, results
    and argument checks. The read API header and its version (1), the marked-line
    predicate and the routing bitmap the generated code reads are unchanged, so the
    header transform and its fail-closed helper are unaffected.
  - `read_copy` semantics: the quiet block (plain load, widening) runs only when the
    mode is on, and the release is followed by `quiet_consider` only then. The
    snapshot, default and version paths are those of #219.
  - Store paths: `ppu_loader.cpp`'s fast store wrappers split their old test into
    `vm_fast_store_gate` (the same non-coherence conditions) and
    `vm_fast_store_marked` (the same bitmap test). An unmarked store is the same
    plain copy. A marked store calls `spu_coh_quiet_store`, which returns 0 without
    storing when the mode is off, and then takes `_slow` as before. In `cohv_write`,
    `cohv_putlluc` (still `spu_cohv_putlluc`), `cohv_getllar`, `cohv_load_reserve`,
    host sections and watch add/remove, the quiet work runs only with the mode on.
    `COH_QUIET_MUTANT` and `COH_QUIET_TEST_DELAY` default to 0 and unset, so the
    test mutants and delays compile out.
  - Layout only: the per-thread section state gains four quiet fields and
    `spu_context` gains `coh_attach[4]` and `coh_attach_next` at its end. Existing
    offsets are unchanged; runtime and SPU sources are rebuilt with the new pin.
  - The `[coh-stats]` line is printed the same way when the mode is off.

  The synthetic regression passes (plain and UBSan) and the untransformed control
  still fails on all 20 cases. The harness clears inherited `PS3RECOMP_` variables,
  so it runs with the mode off. The mode itself is covered by the fork's own race
  tests and mutants, not here. With the mode on, a promotion inside the read can
  yield or, in mode 2 on Linux, call `membarrier`, so the header's errno guarantee is
  claimed only with the mode off, as for `PS3RECOMP_COH_STATS`.

  Measured and not adopted: in an interleaved Windows A/B (RTX 5090), mode 1 cost 4.9%
  in Training and about 18% in 256-bot Domination, and mode 2 was neutral. With
  `PS3RECOMP_COH_STATS=1`, only 1.8% of marked-line stores and 13% of marked-line loads
  went plain, about 9.3k lines were plain at a time, and lines were promoted and demoted
  about 40 times a second each. The marked lines MAG uses most really are held by a
  reservation, watch or waiter, so the scheme cannot help this game, and 2.12 builds
  leave the mode off (numbers in
  [ps3recomp-flags.md](ps3recomp-flags.md#retail-212-ab-switches-mag-recomp-does-not-set)).

The reproducible source-only regression uses synthetic bytes and the published
SDK's real MFC partial-publication fixture:

```sh
python3 -m tools.test_v212_ppu_coherent_reads --sdk <reviewed-runtime>
python3 -m tools.test_v212_ppu_coherent_reads --sdk <reviewed-runtime> --ubsan
python3 -m tools.test_v212_ppu_coherent_reads --sdk <reviewed-runtime> --original-control
```

It checks inline/raw widths1/2/4/8/16 with default/version ownership. The unchanged
header control must fail specifically at the manufactured mixed observation;
the transformed header must pass without reservation-state changes. These tests
establish the generic integration behavior, not the cause of a particular game
freeze or runtime acceptance. Bounded owned verification remains separate.

## Owner-scoped local news HTTP

Connected runs remain HTTP capture-only in both phases by default. An explicit
`--local-news-http --news-receipt <prepared-news-receipt>` selects a narrowly
qualified engine request. It requires a new owner readiness `http_local_route`
object with exactly `method`, `scheme`, `host`, `port` and `path`: GET, http, a
canonical RFC1918/loopback IPv4 literal, integer port and exact news prefix plus
`/index.xml`, without query or fragment. Existing readiness without that route
cannot authorize HTTP. Actual service allocation and readiness belong to its
owner; the harness performs no endpoint preflight or deployment.

The prepared news validator must prove both guarded NewsURL carriers, the exact
34-byte base, final archive and unchanged settings payload through the chain
receipt. It preserves the existing strict archive/settings validator. The
harness matches that prepared route to owner GO, retains the chain receipt and
SDK source hashes, verifies them at handoff, and rehashes all inputs after cleanup.
Only the exact published SDK202 HTTP transport, policy header and URI-parser
source capability permits this mode;
whole-runtime source authority remains independently validated.

The launcher always sets capture1. The selected engine sets capture0 and only
the exact local-method/host/port/path policy. All inherited HTTP policy variables
are dropped. Capture1 takes precedence in the SDK. The policy admits no body,
DNS, credentials, query, fragment or automatic redirect; denied requests retain
the explicit pre-network exit85 outcome at SendRequest. The qualified
ParseUri boundary rejects fragments with its normal INVALID_URI result before
query/fill writes; that API error is not a successful HTTP request. Session/result metadata records the
policy for each phase rather than claiming both phases are capture-only.
The existing180-second total, shared8MiB, D1/focus/ownership, selected account,
optional bounded recorder and cleanup contracts remain in force. No API success,
news consumption, character creation or login acceptance is inferred from cleanup.

## Bounded GCM reference wait observation

The connected harness offers default-off `--trace-gcm-ref-wait`. It supplies only
`MAG_V212_GCM_REF_TRACE=1` to the engine; inherited observer flags are discarded.
The source review in `profiles/retail-v2.12-gcm-ref.json` binds the705a engine,
original frame-wait span, and control-slot TOC word. The timer141 wrapper admits
only the original10us call with LR1B299C, TOC15ECA10, control slot0173FD84,
captured reference target in r30 and renderer identity in r31. A matching
thread/target/renderer/control wait must persist250ms before observation. Eight
attempts maximum, one second apart, share the existing connected180-second total
and8MiB budget. No standalone performance or lifecycle acceptance is inferred.

The optional published SDK204 TRY-query API is bound by exact header and
implementation hashes, separately from the whole runtime candidate identity.
It tries FIFO then REF locks and reports existing control PUT/published GET/REF,
internal GET/call offset, checked state, pending deferred reports, pending REF
queue values/publication count/receipt and the last four existing decoder trace
entries. Busy/unavailable or invalid output declines SDK metadata and retains
only bounded numeric status. These are current, potentially racy observations;
published GET need not identify a current command. The API requires initialized,
live VM storage with no concurrent teardown/unmap or VM-base/size replacement.
The caller must maintain that lifetime; the query does not commit or inspect
pages through VM helpers.

Main installs this observer after the independent WWS observer, if selected.
The wrapper verifies that prior handler, forwards to it exactly once and
preserves context, result, errno and the original sleep. It does not write guest
memory, kick a consumer, decode, flush or add hot-path tracking. Without the SDK
query header the normal default-off build still compiles; an explicit request
fails clearly. Only the small native adapter and main need recompilation; the
19 generated PPU bodies and their compile definitions remain unchanged.

The optional renderer atomic recorder separately accepts its previously reviewed
SDK200 semantic file pair or the exact reviewed SDK203 pair, whose GETLLAR
publication fix preserves that recorder ABI. Unknown file combinations remain
rejected. Each result names the semantic component and actual whole-runtime
candidate independently. Neither observation establishes a lost-work cause or
justifies changing the reference predicate or scheduler.


## Entity pool census (lab)

A lab-only observer records which pool slot the engine gives each level entity after a map load
(objectives, spawn points, supply points, emplacements, vehicles). The 2.12 server data can then be
rebuilt from observed 2.12 behaviour. It is compiled only with `-DMAG_V212_POOL_CENSUS=ON` (the
installer: `MAG_V212_POOL_CENSUS_LAB=1`, refused by release installers). It is armed by
`MAG_V212_POOL_CENSUS=<directory>` and reads guest memory only. Snapshots stay in that private
directory. See [v212-pool-census.md](v212-pool-census.md).

## Explicit ordinary PPU store fallback

The connected harness accepts default-off `--ppu-store-fallback` for a bounded
functional server-flow attempt. After exact SDK loader and memory-header checks,
it sets only `PPU_WWATCH=0` in the engine's sanitized environment. The launcher
retains its default store path. Zero arms no watched address or target logs;
presence selects the existing ordinary scalar `vm_write*` path and disables the
inline store bypass where gated. Raw vector stores are unchanged. The ordinary
path keeps byte-order conversion, bounds/null handling, coherency publication,
raw SPU register side effects and the GCM PUT wake hook. No guest value, wait,
coherence scheme, page guard, server endpoint or input policy is overridden.

The selection is retained in engine/session/result metadata with exact source
hashes, checked before either phase and again before engine launch, and rehashed
after cleanup. The existing180-second total, shared8MiB budget, fresh owner GO,
private HTTP policy and D1/focus/neutral-ACK requirements remain intact. This
changes timing through ordinary slow-path checks; it is a functional
compatibility attempt, not evidence of a fast-store defect or a proven freeze
fix. Omit the flag for the unchanged normal configuration. No native rebuild or
SDK source change is needed for this selection.


## Longer connected functional sessions

The connected harness still defaults to180 seconds. An explicit `--seconds`
selection above180 may be at most360, and requires a fresh single-use owner GO
whose `max_total_seconds` exactly equals that selection and whose shared client
log cap is8MiB. The issued/latest-start/capture-expiry timestamps must be aware,
current at launch, and cover the entire latest-start window plus the selected
run and ten seconds of cleanup margin. The source is rechecked immediately
before the launcher; expiry remains checked at handoff and companion actions.
No older GO authorizes this mode.

Only a visible `focus_checked_mailbox` connected engine identity for the selected
actor, matching session nonce, owner-GO hash and declared total can use the
extended owned-process, supervisor and RPC caps. The launcher retains its
60-second phase cap; its elapsed time and log bytes are subtracted before the
engine starts. Existing phase ownership, cancellation, neutral-ACK and process
group teardown checks remain unchanged. Offline, headless and ordinary visible
probe limits are unchanged;361 seconds is rejected.

For these longer totals only, the engine sets the existing `PS3_VERBOSE=0` quiet
gate after exact SDK logging-header/event/SPU-source qualification. Dominant
per-wait/event reports are suppressed; operations, errors, strict unresolved
halts, network outcomes and the bounded GCM query remain active. These three
hashes qualify the gate and dominant reporters; the independently validated
whole SDK revision/tree still binds its other callers. Logging can change
scheduling cost, so this mode is not a freeze-fix or performance claim. The
shared8MiB cap and bounded postrun classifiers remain intact. Results and session
metadata retain the selected total, owner capture coverage and source capability,
which is rechecked at handoff and rehashed after cleanup.


## Clean player-default baseline

The 2.12 build now applies the same compiled runtime defaults as the selected
platform's player build. The earlier blanket return skipped those defaults and
is unsuitable for a player-default hang comparison. Explicit environment values
still win, including0. Retail v1.0 behavior is unchanged.

Use the connected harness's explicit `--player-baseline` mode for the clean
comparison. It starts from an empty environment and uses the packaged Mac
player's strict unresolved policy and receipt-selected movie settings. A decoder
build selects timed THX, ATRAC and checked references for both images because
that is what the player recipe does. It does not carry the older harness's
consumer0, store watcher, trace observers, network trace or frame-dump settings.
The mode rejects diagnostic observer/store selections and movie-disable overrides.
Both fresh native receipts must bind the shared runtime-default header.

The run remains an experimental 2.12 lab baseline, with explicit exceptions:
controls/Rust input remain off (native Edge geometry runs by default when the engine links it,
and the proof records whether it does); the reviewed 2.12 runtime candidate is separately bound;
private HOME/gamedata, dummy audio with its clock, the isolated server identity
and HTTP policy, and focused D1/OSK transport provide lab safety. Observe the
owned OS window without enabling the old frame-dump path. Use the shared Mac
lane and nice15, and preserve owned-process cleanup and fresh server readiness.

A clean rebuild uses new SDK checkouts, managed dependency sources/prefixes,
PPU/PACE/SPU/firmware generation, native build directories and runtime caches.
Do not restore old compiled/generated caches. Preserve the previous binaries,
receipts, captures and runtime data as evidence. Check the same original
NewsDone, empty-slot, PMC/customization flow; successful intro playback alone
does not establish that the hang is absent. No frame-rate claim follows from
this baseline work.

## RSX semaphore acquires

2.12 adds SPU Edge MLAA, and the RSX waits for those jobs at an NV406E semaphore
acquire, so 2.12 builds alone also default to `GCM_SEMA_ACQUIRE=1` and
`GCM_SEMA_ACQUIRE_MS=100`; without the wait the final composite sampled the MLAA buffer
mid-flight and showed misplaced 128x128 tiles (measurement and opt-out
`GCM_SEMA_ACQUIRE=0` in [ps3recomp-flags.md](ps3recomp-flags.md#compiled-runtime-defaults)).

## SPURS job bookkeeping

Windows 2.12 builds also default to `SPURS_JOB_FAST=1`, the native job manager's lighter
per-job bookkeeping (fork #222); macOS 2.12 builds set it too ([macOS defaults](#macos-defaults)). In an interleaved Windows A/B against the switch unset,
the frame rate was level in Training and 256-bot Domination, which are bound by the main
thread, and MAG used about 7% less CPU (about 0.4 cores); SPURS coordinator wakes fell from
711k/s to 62k/s. Linux and v1.0 builds keep the runtime default. `SPURS_JOB_FAST=0` restores
the original path (measurements in
[ps3recomp-flags.md](ps3recomp-flags.md#compiled-runtime-defaults)).

## RSX walker kick

Windows 2.12 builds also default to `GCM_SEMA_KICK=1`; macOS 2.12 builds set it too
([macOS defaults](#macos-defaults)). An SPU write that lands the awaited value in a label the RSX
holds at an acquire wakes the FIFO walker at once; it acts only with the 2.12
`GCM_SEMA_ACQUIRE=1` and does not change what an acquire waits for. In interleaved Windows A/Bs
on an RTX 5090, 256-bot Domination ran about 11% faster on same-map pairs (Canal 61.5-62.1 to
68.4-68.8 fps, Unalaska 66.7 to 74.2) and Training 2.7-5.2% faster, with p99 and CPU level,
0 acquire timeouts and no MLAA tiles. Linux and v1.0 builds keep the runtime default.
`GCM_SEMA_KICK=0` restores the original path, packaged engines included (measurements in
[ps3recomp-flags.md](ps3recomp-flags.md#windows-retail-212-semaphore-kick-ab)).

## Lightweight mutex and usleep clock

Windows 2.12 builds also default to `LWMUTEX_FAST=1` and `USLEEP_TSC=1` (forks #225 and #226).
An uncontended `sys_lwmutex` is taken and released with an atomic state word and no kernel call,
and a sub-millisecond `sys_timer_usleep` waits on the invariant TSC instead of reading
`QueryPerformanceCounter` on every pass of its poll. In an interleaved Windows A/B on an RTX 5090,
each alone against neither: Training +1.0% (105.0 to 106.0 and 106.1 fps), 256-bot Domination
Canal +1.7% and +2.7%, Unalaska +1.9% and +0.5%, with p99 equal or lower and every run clean;
99.97% of lwmutex acquires took the fast path and none timed out. Linux, macOS and v1.0 builds keep
the runtime defaults. `LWMUTEX_FAST=0` and `USLEEP_TSC=0` restore the original paths, packaged
engines included (measurements in
[ps3recomp-flags.md](ps3recomp-flags.md#windows-retail-212-lwmutex-and-usleep-ab)).

## macOS defaults

macOS 2.12 builds alone also default to the SPU, SPURS and RSX switches Windows and Linux
already set (`PS3RECOMP_SPU_CHANNEL_INLINE`, `PS3RECOMP_SPU_IB_FAST`,
`PS3RECOMP_SPURS_NATIVE_PM`, `PS3RECOMP_RSX_PIPELINE_REUSE`, `PS3RECOMP_RSX_VERTEX_SIMD`,
`PS3RECOMP_RSX_VS_CONSTANT_ROWS`), plus `SPURS_JOB_FAST=1` and `GCM_SEMA_KICK=1` (an SPU write
of an awaited label wakes the RSX walker; it acts only with the 2.12 `GCM_SEMA_ACQUIRE=1`).
In an interleaved Training A/B on an M4 Pro, the eight together against none ran 56.29 against
52.67 fps (+6.9%, ahead in every round), p99 27.9 against 29.1 ms, 1 frame over 50 ms against 37,
and MAG used 3.75 cores against 4.21. Alone, the native job manager cost 2.0%; with
`SPURS_JOB_FAST=1` it gained 0.6% and cut CPU by 9%, so 2.12 macOS sets it only together with
that switch. v1.0 macOS builds set none of the eight and keep the native job manager off (-5.6%
there). Each `NAME=0` restores its original path in an engine launched directly; the packaged
player starts the engine from an empty environment. Per-switch results are in
[ps3recomp-flags.md](ps3recomp-flags.md#macos-retail-212-ab).

## Ported extensions

The v1.0 extensions fall into two groups. Some bind no title address and run on 2.12
through the same opt-in module once its 2.12 rejection is lifted. The others bind v1
functions, data or lifted bodies. Those keep their 2.12 rejection until a separate
2.12 seam table is qualified with instruction-word guards and a match rationale.
v1 and 2.12 engine code generation differs widely, so seams are reviewed one by one
and never carried over by pattern. Each port still needs a game-run confirmation
before a player build may select it.

| Extension | 2.12 status |
| --- | --- |
| Voice (`MAG_VOICE`, [voice-chat.md](voice-chat.md)) | Accepted. It is the same HLE cellVoice service, and 2.12 imports the same thirteen voice functions. Push to talk needs the controls adapter: with `MAG_GAME_CONTROLS` it is on K as on v1.0, otherwise a 2.12 voice build is receive-only (and the lab modes). Off by default. The installer offers it for 2.12 on Windows and macOS (the v1.0 macOS voice path, unchanged); Linux 2.12 builds refuse it. 2.12 changed the relay group numbers and the talk-channel message number, so the server's relay needs its 2.12 numbering ([voice-chat-v212.md](voice-chat-v212.md)). A two-client 2.12 game run is still to come. |
| Game controls, Rust input (`MAG_GAME_CONTROLS`, `MAG_INPUT_RUST`) | The explicit experimental installer target enables the adapter with managed Rust and a separate `mage_g-controls` lift prepared by `tools/v212_controls_hooks.py`, on Windows, Linux and macOS (whose desktop capture comes with MAG Settings, as on v1.0). `MAG_GAME_CONTROLS=0` at installer build time omits the adapter and Rust toolchain. macOS 2.12 controls are built from the same seams and table; they still need a live Mac game run. The [2.12 controls table and seams](native-controls.md) retain their documented platform/gameplay limits; aim assist is off while the keyboard or mouse is in use, as on v1.0; HUD routes stay native, and button prompts show the bound keys for keyboard and mouse. CMake's option remains off by default. Offline recipe checks do not establish live gameplay, authentication or performance acceptance. |
| Native Edge geometry (`MAG_NATIVE_EDGEGEOM`, [native-edgegeom.md](native-edgegeom.md)) | Linked into installer engines with the payload-override seam in the prepared policy; on by default since the Windows A/B (+3.9% fps in 256-bot Domination, MAG CPU −11%), `MAG_NATIVE_EDGEGEOM=0` restores the lifted job. 2.12's Edge geometry job is its own build (module `0x013C1880`, entry `0x15370`); it was qualified black-box against the v1.0 specification ([edge-geometry-job-v212.md](render-frontend/behavior/edge-geometry-job-v212.md)). |
| Render adapter and frontend | Rejected for player builds: address-bound. The 2.12 observer hook seams are pinned (`tools/v212_render_hooks.py`), and the bridges have per-target tables. A lab-only option (`MAG_V212_RENDER_ADAPTER_LAB`) builds the observer adapter to qualify them ([render-frontend/retail-v2.12.md](render-frontend/retail-v2.12.md)). |
| `MAG_EXTENSIONS`, v1 lift hooks | Rejected. |
| `MAG_TRACE_FRONTEND` | Ported with its own 2.12 seam table (below). |

### Experimental installer engine recipe

The installer generates the engine with the reviewed nonlocal and coherent-read
profiles, then prepares its separate controls copy when managed controls are
selected. As on retail v1.0, the macOS launcher also compiles the Rust input
library and controls catalog for setup and [records them in its receipt](native-controls.md#10-building).
Gameplay hooks stay in the engine on every platform. The
launcher keeps its own lift and disables the movie decoder. The engine links the exact reviewed
`runtime-v212` commit from `profiles/framework.json`; original SPU generation and
the e019 PPU lifter keep their separate pins. Private recipe scripts and candidate
runtime manifests are unnecessary for this path. On Windows and macOS a player who
chooses voice chat gets `-DMAG_VOICE=ON` and the pinned Opus for both images. Only the
engine links the service. Linux 2.12 recipes refuse voice
([voice-chat-v212.md](voice-chat-v212.md)).

Build completion and direct packaging check the receipt against the selected
engine lift, its generated output hashes, coherent review and, with controls,
the exact controls hook/tool/base-lift identities and linked native/Rust source
capabilities. A baseline engine receipt cannot advertise controls in the packaged
build options. The generated lift receipts (and `runtime.json`) still carry
`experimental: true` and `not_runtime_verified: true` as their scope markers, because the
launcher handoff and the packaged supervisors check those exact fields. The player-facing
kit manifest (`player-build.json`) and the installer's labels no longer mark Windows 2.12
experimental.

The recipe alone does not establish a working packaged account/settings path.
2.12 reads its authoritative settings from the HDD TPPS archive rather than the
v1 disc archive. Target-specific settings, ticket application and an effective
HDD overlay need their own source and live verification before claiming normal
online-player readiness. A live macOS run of its settings and capture, and sustained real-match
performance acceptance remain separate work.

## Frontend screen and event trace

`MAG_TRACE_FRONTEND` now has its own 2.12 engine observer,
`src/v212_frontend_trace.cpp`. The v1 table in `src/stubs.cpp` is not applied to
the 2.12 images. The observer prints the same `[mag-frontend] <kind> count=...
lr=... arg<i>.type=... value=...` lines as v1, so the existing screen and event
parsers work unchanged. Without the variable it installs nothing.

The five frontend commands were matched to v1 by the frontend's own command
table: both images bind the same command names, in the same order, to one
descriptor each. No direct branch reaches the 2.12 handlers. The table and
addresses are:

| Kind | Command | v1.0 entry | 2.12 entry | 2.12 descriptor |
|---|---|---|---|---|
| event | `Cmd_CallUIEvent` | `0x00263AD0` | `0x003490E0` | `0x015AD0C0` |
| load | `Cmd_LoadUIPackage` | `0x00263458` | `0x00348918` | `0x015AD0A8` |
| unload | `Cmd_UnloadUIPackage` | `0x002633E4` | `0x00348744` | `0x015AD0A0` |
| stop | `Cmd_StopUIPackage` | `0x0026374C` | `0x0034839C` | `0x015AD090` |
| start | `Cmd_StartUIPackage` | `0x002637C0` | `0x00348570` | `0x015AD098` |

The 2.12 argument layout differs from v1. Each script value is 16 bytes, but its
type is the word at +4, which the handlers mask with `0x8F`. A string with bit
`0x40` set holds a pointer to its character pointer at +8 rather than the
character pointer itself. The observer reads both forms and prints the masked
type, so a string still appears as `type=4`.

Before installing any wrapper, the observer checks ten instruction words in each
handler, including the value-layout reads and the per-command call. It also
checks each descriptor's entry and TOC, the command-table slot and the command
name. Any mismatch prints the failing check and exits with status 89. The trace
is read-only and bounded to 512 lines.

A frontend poll can repeat one record every few seconds; on the main menu the
game sends `FEvent_KickedFromClan` about every 3 s. A record identical to the
one printed just before it is therefore counted instead of printed, as long as
it comes within 30 s of the previous occurrence. Identical means the same kind,
count and values; the return address may differ. When a different record
follows, one `[mag-frontend] <kind> repeated <n> times value=<arg0>` line reports
the count; the `value=` part is omitted when the first argument is not a string.
That line does not match the ordinary record format, and it counts toward the
512 lines.

The sign-in watch shares the start hook, as on v1. It is active only in the
single-use ticket profile, which needs `PS3RECOMP_NP_TICKET_REFILL=1` with a
`PS3RECOMP_NP_TICKET_FILE`. Each screen the game starts goes to the shared
`SignInProgress` (`src/player_sign_in_refusal.h`). It reads the first value in the
2.12 layout above. An error screen before a ticket sign-in completed leaves the
`sign-in-refused` marker for the ticket refill, and one after it reports a lost
connection. With the watch alone, only the start command is installed, under the
same identity checks. It writes no guest memory and prints nothing for other
screens. The screen names it compares (`UI_Error`, `UI_MainMenu`, and the deploy,
load, spawn and HUD packages) are game-chosen UI package names. Every 2.12 patch
archive that carries the UI resource still defines all ten, through the newest
(r467225 to r489979). The encrypted HDD `game.psarc.sdat` was not inspected. A
2.12 ticket sign-in game run still has to confirm the marker and the refill.
