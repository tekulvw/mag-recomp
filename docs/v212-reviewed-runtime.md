# Reviewed runtime source for retail 2.12

Native builds for the explicit `retail-v2.12` target select the optional
`runtime-v212` role in `profiles/framework.json`:

- Source commit: `0309b64b2e66bda63734baa2f9203c9ce5fd4ffe`
- Checkout: `local/ps3recomp-runtime-v212`
- Fetch explicitly: `python3 tools/fetch_ps3recomp.py --role runtime-v212`

This source commit retains the command-lifetime semaphore timeout fix and optional HDD
file overlays used by 2.12 server settings. It also refuses mutations of the read-only
`/dev_bdvd` mount before host I/O, including disc archive rename/truncation. The filesystem
fix is reviewed in [SDK PR212](https://github.com/tekulvw/ps3recomp/pull/212). Synthetic
file-I/O regressions and the local runtime CTest suite pass; Windows/Linux CI and
installer-built native relaunch qualification are tracked separately. Hosted macOS
CI does not gate this Windows qualification. No release is implied by this source pin.

The source commit also carries fork PRs
[213](https://github.com/tekulvw/ps3recomp/pull/213),
[214](https://github.com/tekulvw/ps3recomp/pull/214),
[215](https://github.com/tekulvw/ps3recomp/pull/215),
[216](https://github.com/tekulvw/ps3recomp/pull/216),
[218](https://github.com/tekulvw/ps3recomp/pull/218),
[219](https://github.com/tekulvw/ps3recomp/pull/219),
[220](https://github.com/tekulvw/ps3recomp/pull/220),
[221](https://github.com/tekulvw/ps3recomp/pull/221),
[222](https://github.com/tekulvw/ps3recomp/pull/222),
[223](https://github.com/tekulvw/ps3recomp/pull/223),
[224](https://github.com/tekulvw/ps3recomp/pull/224),
[225](https://github.com/tekulvw/ps3recomp/pull/225),
[226](https://github.com/tekulvw/ps3recomp/pull/226),
[227](https://github.com/tekulvw/ps3recomp/pull/227),
[228](https://github.com/tekulvw/ps3recomp/pull/228),
[229](https://github.com/tekulvw/ps3recomp/pull/229),
[230](https://github.com/tekulvw/ps3recomp/pull/230),
[231](https://github.com/tekulvw/ps3recomp/pull/231),
[232](https://github.com/tekulvw/ps3recomp/pull/232),
[233](https://github.com/tekulvw/ps3recomp/pull/233),
[236](https://github.com/tekulvw/ps3recomp/pull/236),
[238](https://github.com/tekulvw/ps3recomp/pull/238),
[239](https://github.com/tekulvw/ps3recomp/pull/239) and
[240](https://github.com/tekulvw/ps3recomp/pull/240). PR215's PPU hot-path fixes, PR221's
indirect-call fast path and PR224's library-free VMX conversion scaling (`vmx_ldexpf`, bit-identical
to the C library's `ldexpf`) have no switch and are active in every 2.12 build at this pin. PRs 213,
214, 216, 219, 220 and 222 add opt-in semaphore, MLAA-pricing, audio, PPU read snapshot, SPU job
latency and native job bookkeeping switches that mag-recomp does not set, so the 2.12 defaults
are unchanged
([ps3recomp-flags.md](ps3recomp-flags.md#retail-212-ab-switches-mag-recomp-does-not-set)). PR218
adds runtime tests only. PR223 adds the opt-in SPU lifter option `--const-indirect` and its test and
changes no runtime source; without the option the lift is unchanged. The 2.12 SPU programs are
prepared with this commit's lifter (`tools/v212_spu_prepare.py`, `SDK_ROLE`), the same SDK the
engine links against; its SPU lifter is the one the v1.0 `runtime` pin (`1ae24611`) has, apart from
PR223's option. PRs 225–228 add the opt-in `LWMUTEX_FAST`, `LWMUTEX_SPIN`,
`LWMUTEX_STATS`, `USLEEP_TSC`, `PAD_FILE_POLL_MS`, `OSK_NATIVE_CONTROL_IDLE_SKIP` and
`PS3RECOMP_COH_QUIET_LINES` switches. Retail 2.12 Windows builds set `LWMUTEX_FAST=1` and
`USLEEP_TSC=1` after a measured A/B ([ps3recomp-flags.md](ps3recomp-flags.md#windows-retail-212-lwmutex-and-usleep-ab));
mag-recomp sets none of the others, and `PS3RECOMP_COH_QUIET_LINES` was measured and not adopted
([ps3recomp-flags.md](ps3recomp-flags.md#retail-212-ab-switches-mag-recomp-does-not-set)).
PRs 224–228 change no SPU lifter source (`tools/` gains only tests). PR229 adds the opt-in SPU
lifter options `--byte-idioms` and `--inline-machstat` and the runtime helpers their output calls
(`spu_helpers.h`, `spu_channel_inline.h`); they are the 2.12 lift tokens `byte-idioms` and
`inline-machstat` ([retail-v2.12-branch.md](retail-v2.12-branch.md#spu-lift-options)), which the
default (`v1,const-indirect`) does not select. PR230 adds the opt-in SPU lifter option
`--lean-calls` (the 2.12 lift token `lean-calls`, which needs `promote-regs`) and its runtime side:
`spu_drain_call_lean`, the context's `lean_depth` count and a report when a restart abandons a lean
call frame; nothing changes for a lift without the option. A relift of the default from the same
2.12 inputs at this pin, at `d0aef7cd` and at `0a4e6044` gives byte-identical generated sources (92
files), so the default 2.12 SPU lift output is unchanged. PRs 222, 224–227, 229 and 230 touch none
of the coherent-read SDK semantic sources.
PRs 215, 219, 221 and 228 change them; their review is in [retail-v2.12-branch.md](retail-v2.12-branch.md#reviewed-inline-coherent-reads).
PR231 changes only the Windows WASAPI audio backend (`libs/audio/cellAudio.c`), with no switch: the
mixing thread reopens the default output after Windows invalidates the stream (a device removed or
disabled, its format changed, a virtual mixer such as Voicemeeter restarting its engine) or when it
failed to open at `cellAudioInit`, at once and then every 2 s, where before the game stayed silent
for the rest of the session. The engine log now names the output it opened, the output's mix format
and the stream (`[cellAudio] WASAPI output "<name>", mix format ...`), and a failed open names the
failing step, its HRESULT, the output and its mix format. It changes no SPU lifter source (`tools/`
gains only its test) and none of the coherent-read SDK semantic sources, so the 2.12 SPU lift
output is unchanged.
PR232 changes only `sceNpDrmIsAvailable[2]` (`libs/network/sceNp.c`), with no switch. Each
answer is now for the named file: an ordinary file is `CELL_OK`, as before; no file, or a
directory, is `CELL_ENOENT`; and an empty path is `SCE_NP_DRM_ERROR_INVALID_PARAM`. 2.12 asks
about each add-on pack's licence file, so a pack that is not installed is no longer owned
([retail-v2.12-branch.md](retail-v2.12-branch.md#entitlements)). The other paths 2.12 asks about
(the engine SELF, the PACE PRX) exist in every installation. It changes no SPU lifter source and
none of the coherent-read SDK semantic sources.
PR233 changes only the Vulkan backend's reserved queue order and the GCM ring watch, all opt-in
([its design note](https://github.com/tekulvw/ps3recomp/blob/main/docs/native-queue-order-at-arrival.md)).
`PS3RECOMP_VK_ORDER_HOLD_TIMEOUT_MS=N` (1 to 60000) puts a deadline on every reserved-order hold. The
API `rsx_vulkan_backend_queue_order_v2` does the same with its own timeout, and adds reservations that
start at a ring watch's arrival on the FIFO consumer, with a watch observer that sees each outcome.
A hold past its deadline releases the held work in order, refuses the late native batch, and refuses
further reservations for that owner lifetime. Without either, nothing registers or changes: holds stay
untimed, and the watch report is the same. mag-recomp sets neither
([ps3recomp-flags.md](ps3recomp-flags.md#retail-212-ab-switches-mag-recomp-does-not-set)). D3D12 and
Metal report the version-2 API as unsupported. It changes no SPU lifter source (`tools/` gains only its test) and
none of the coherent-read SDK semantic sources.
PR236 changes only the draw engine's check of cached textures, on every backend: a letter the game
adds to its glyph cache no longer shows up to seven presents late. A CPU write after the texture's first
use in a frame still shows one frame late.
Textures with one uncompressed level of at most 4 MiB, and those that recently had a small write the
sampled check missed, are read in full every frame. `PS3RECOMP_ENG_TEXHASH_PARTIAL=0` restores the old
check ([ps3recomp-flags.md](ps3recomp-flags.md#retail-212-ab-switches-mag-recomp-does-not-set)). It
changes no SPU lifter source and none of the coherent-read SDK semantic sources.
PR238 changes only the Vulkan window. A window that has no area while it is minimised is suspended instead
of being dropped for good, and a lost swapchain or surface is recreated. After 30 seconds of visible time with
failed attempts, or a lost device, the message pump returns `-2`, and MAG ends the session with exit code 7. It
changes no SPU lifter source and none of the coherent-read SDK semantic sources.
PR239 lets a SPURS worker report a finished job list before any diagnostics run, and writes the timeline
trace on its own thread. It changes no SPU lifter source.
PR240 changes only the Vulkan window under Wayland. FIFO presents run on a queue and thread of their own, so
a present that blocks while the window is covered no longer stops the game; without a spare queue the
backend uses paced MAILBOX. `PS3RECOMP_VK_WAYLAND_GUARD=0` restores the old path
([ps3recomp-flags.md](ps3recomp-flags.md#runtime-defaults-mag-recomp-relies-on)). It changes no SPU lifter
source and none of the coherent-read SDK semantic sources.
[PR241](https://github.com/tekulvw/ps3recomp/pull/241) is a draft, pinned on this lab branch only. With the
Vulkan backend it shows the picture undistorted, with black bars, in windows of another shape. It has no switch.
Two more commits, from the fork branch `lab/sampler-proof`, have no PR and no review yet and are pinned on this
lab branch only. They change only the Vulkan backend's sampler cache and its test. `484ebaef` keeps 256
sampler states and replaces the least recently used one, where the 65th and later states used to sample
nearest, repeat, level 0. `0309b64b` is for lab comparisons and must not reach a release:
`PS3RECOMP_VK_SAMPLER_LIMIT=64` restores the old cache and the log counts states and fallbacks once a minute
([ps3recomp-flags.md](ps3recomp-flags.md#retail-212-ab-switches-mag-recomp-does-not-set)). They change no SPU
lifter source and none of the coherent-read SDK semantic sources.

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

The default `retail-v1.0` target uses the `runtime` role at 1ae2461, which is
e01945e with the texture check of fork PR237, and its three runtime revision lists
name that commit. Generation pins are independent:
2.12 SPU generation uses `runtime-v212` too, PPU and PACE generation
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
