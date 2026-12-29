# ps3recomp switches mag-recomp uses

The experimental 2.12 branch build defines `MAG_RETAIL_V212`. It applies the same
compiled defaults as the platform's player build
([retail-v2.12-branch.md](retail-v2.12-branch.md#clean-player-default-baseline)),
plus the rows below marked "retail 2.12 builds only"; explicit environment values
still win. These v1 performance settings are not assumed validated for 2.12.

The ps3recomp runtime keeps most of its behaviour behind opt-in switches: environment variables
it reads at run time and CMake options it reads at configure time. This page lists every one
mag-recomp sets, with the value, the platforms, the file that sets it, the reason and how to turn
it off for a comparison. It applies to the runtime pinned in
[`profiles/framework.json`](../profiles/framework.json) (`mag-recomp/runtime-2026.12.24-textwrites`, `1ae24611`);
retail 2.12 builds use the `runtime-v212` source commit (`c9f8c386`, [v212-reviewed-runtime.md](v212-reviewed-runtime.md)).

`tools/check_ps3recomp_flags.py` extracts the switches from the sources and fails when this page
is missing one, lists one nothing sets any more, or gives a value or file the sources no longer
have. `tests/test_check_ps3recomp_flags.py` runs it, so the test suite fails too.

```sh
python3 tools/check_ps3recomp_flags.py           # this page against the sources
python3 tools/check_ps3recomp_flags.py --list    # every switch found, its value and file
python3 tools/check_ps3recomp_flags.py --runtime local/ps3recomp-runtime   # also against a runtime checkout
```

When you add, remove or change a switch mag-recomp sets, update the matching row here. When you
move the runtime pin, run the check with `--runtime` against the new checkout, and look through
the runtime's new opt-in switches for ones worth an A/B run.

What counts: environment names the runtime owns (`PS3RECOMP_`, `PS3_`, `SPU_`, `SPURS_`, `RSX_`,
`PPU_`, `GCM_`, `LWMUTEX_`, `USLEEP_`, and `MAG_NATIVE_CONSUMER`, which the runtime reads), and the runtime's CMake cache
entries and compile definitions. `MAG_*` variables are mag-recomp's own and fall outside the switch inventory. The
check scans `src/`, `tools/`, `installer/mag_installer/`, `CMakeLists.txt` and `cmake/`; tests
and CI scripts are out of scope.

## How the defaults apply and how to turn one off

- **Compiled defaults** (`src/mag_runtime_defaults.h`). `mag_apply_runtime_defaults()` sets each
  variable only when it is absent, so an explicit value wins, `0` included. It runs from a
  constructor in `src/mag_runtime_defaults_early.cpp` (before the runtime's own constructors read
  their switches) and again from `main()`. The Windows Vulkan and macOS blocks in `src/main.cpp`
  follow the same rule.
- **Packaged players** start the game from an environment they build themselves: macOS from an
  empty one, Linux from a fixed map, Windows after removing inherited `MAG_`, `PS3_`,
  `PS3RECOMP_`, `RSX_` and `SPU_` variables. `tools/boot.py` also removes inherited runtime
  variables. To compare a switch, launch `MagRecomp` directly with the variable set.
- **CMake options** set in mag-recomp's CMake files are cache entries: `-DNAME=OFF` on the first
  configure (or in an existing cache) wins. Options the installer recipe passes are arguments:
  drop them from the recipe, or override them with the recipe's `cmake_args`.

On retail 2.12 with game controls, **Mounted gun aiming** defaults to **Direct**.
**Marker** enables the [picture marker](picture-marker.md) and mouse target steering
on Metal and Vulkan. For lab runs, launch the engine with `MAG_GUN_AIM_MARKER=1`
to force Marker or `MAG_GUN_AIM_MARKER=0` to force Direct. The override takes
priority over the saved choice and later F10 changes. Leave the variable unset
to follow the player setting. If the backend declines, the usual seat controls
apply. Retail v1.0 keeps its own gun steering.
The marker declines when `PS3RECOMP_RSX_NATIVE_OWNER=1` because native presentation
requires the original surface handle.

## Compiled runtime defaults

Every launch gets these unless the variable is already set. The RSX, PPU and SPU set from #136 is
the one every accepted hosted run used: it took an installer-built Linux client from 4.6 to 21.5
guest fps (3.7 to 13.1 guest flips/s). Applied in `main()` only, the deferred-report and
early-release switches came too late for the runtime's constructor and Linux reached 11.5 fps;
applied before the constructors it reached 21.0.

| Switch | Kind | Value | Platforms | Set in | Why | Opt out |
|---|---|---|---|---|---|---|
| `SPU_DISPATCH_CACHE` | env | `1` | all | `src/mag_runtime_defaults.h` | Per-thread cache of lifted SPU function lookups for indirect dispatch (#15). | `0`; `shadow` checks every hit against the full resolver |
| `SPU_MFC_LOOKUP_CACHE` | env | `1` | all | `src/mag_runtime_defaults.h` | Per-thread cache of the last MFC engine lookup (#15). | `0` |
| `PS3RECOMP_COH_VERSIONS` | env | `1` | all | `src/mag_runtime_defaults.h` | Per-line coherence versions replace global context scans on ordinary writes. Training fps rose 12.6% on Linux (with a clean 15-minute soak), 10.2% on macOS and 8.3% on Windows (fork #78); the pinned runtime tests the guest-visible coherence contract under both schemes. | `0` restores the earlier scheme |
| `PS3RECOMP_GCM_SPU_PUT_KICK` | env | `1` | all | `src/mag_runtime_defaults.h` | An SPU transfer that writes the FIFO put word wakes the FIFO walker, as a PPU put store already does. Without it the walker slept out its 4 ms wait while new commands waited, 170–210 ms a second in Training. Training guest fps rose 16.6% on Windows (36.56 to 42.62) and 6.5% on Linux (33.95 to 36.15), and p95 frame time fell about 5 ms and 7 ms, over three interleaved rounds each (fork #107). macOS is not yet measured. | `0` |
| `PS3RECOMP_MFC_FAST` | env | `1` | Windows, Linux, macOS | `src/mag_runtime_defaults.h` | The SPU MFC command path, the channel entries and the overlay note run their compact form, built from the same source as the full form without the environment-armed diagnostic blocks; it is taken only while none of those diagnostics is set (the full form runs then, so each still reports). Training guest fps, interleaved rounds against main: Windows +5.6% (48.31 to 51.01; the switch off is within noise of main, -0.7%), macOS +4.1% (81.60 to 84.96). Linux was level while the RSX walker thread set the frame (41.00 both, the switch off +0.8%); once the walker was trimmed (fork #134, #135, #136) it pays there too: three interleaved Training rounds on the same build, medians 42.99 vs 43.98, 42.99 vs 43.995, 42.635 vs 43.99 (+2.3% in every round; median of medians +2.3%, in-match means 42.62 vs 43.74, +2.6%), every run clean and load-guarded. | `PS3RECOMP_MFC_FAST=0` |
| `GCM_SEMA_ACQUIRE` | env | `1` | all; retail 2.12 builds (`MAG_RETAIL_V212`) only | `src/mag_runtime_defaults.h` | The FIFO drain stops at an NV406E `SEMAPHORE_ACQUIRE` until the label holds the awaited value, as the hardware does; the runtime's default consumes acquires at once. Retail 2.12 adds SPU Edge MLAA, and the RSX waits for those jobs through an acquire: without the wait the final composite sampled the MLAA buffer mid-flight, which showed as misplaced 128x128 tiles in the top left of gameplay frames (Windows runs pc06, pc07 and pc09 had them; pc09's pass dump showed the composite reading the buffer before the SPU jobs finished). With this switch and `GCM_SEMA_ACQUIRE_MS=100`, Windows Training run pc10 (2026-11-29) had no tiles in 8 of 8 gameplay frames, the minimap present and no black world, and the owner accepted the image. Guest fps 49.8 against 51.3 in the pc08 baseline (about -3%, within the noise of different walking paths; one run each, so not a measured cost). A correctness switch, not a performance one. v1.0 has no SPU MLAA and never sets it. | `GCM_SEMA_ACQUIRE=0` |
| `GCM_SEMA_ACQUIRE_MS` | env | `100` | all; retail 2.12 builds (`MAG_RETAIL_V212`) only | `src/mag_runtime_defaults.h` | Bounds each wait `GCM_SEMA_ACQUIRE=1` makes: after 100 ms on the same acquire the drain consumes it and logs `[SEMA] acquire ... gave up` (first 12 only), so a label nothing writes cannot wedge the RSX. Run pc10 above logged 12 acquires at boot and no `gave up` line, so no wait reached the bound. | `GCM_SEMA_ACQUIRE=0` (the bound then has no effect); `0` waits without a bound |
| `GCM_SEMA_KICK` | env | `1` | Windows, macOS; retail 2.12 builds (`MAG_RETAIL_V212`) only | `src/mag_runtime_defaults.h` | With `GCM_SEMA_ACQUIRE=1` (the 2.12 default above), an SPU transfer that lands the awaited value in the label an acquire holds wakes the FIFO walker at once, and the walker's idle wait is at most 1 ms while held; otherwise the walker waits for the next put kick or its 4 ms idle wait. It does not change what an acquire waits for, so it cannot bring the MLAA tiles back. Retail 2.12 macOS ([macOS 2.12 A/B](#macos-retail-212-ab), both arms with `GCM_SEMA_STATS=1`): +2.9% (52.52 to 54.05 fps, ahead in every round); 28 kicks/s, 0 acquires timed out in either arm, no MLAA tiles. Retail 2.12 Windows ([Windows 2.12 semaphore kick A/B](#windows-retail-212-semaphore-kick-ab), RTX 5090, both arms `GCM_SEMA_STATS=1`, interleaved): 256-bot Domination about +11% on same-map pairs (Canal 61.5-62.1 to 68.4-68.8 fps, Unalaska 66.7 to 74.2), Training +5.2% and +2.7%; p99 and MAG CPU level, 0 acquires timed out, no MLAA tiles. Linux is not measured, so Linux and v1.0 builds keep the runtime default (off). With `GCM_SEMA_ACQUIRE=0` it has no effect. The packaged Windows supervisor passes `GCM_` variables, so the opt-out reaches a packaged engine there; the macOS player starts the engine from an empty environment, so there it reaches only an engine launched directly. | `GCM_SEMA_KICK=0` |
| `LWMUTEX_FAST` | env | `1` | Windows; retail 2.12 builds (`MAG_RETAIL_V212`) only | `src/mag_runtime_defaults.h` | `sys_lwmutex` takes and releases an uncontended mutex with an atomic state word and no kernel call (fork [#225](https://github.com/tekulvw/ps3recomp/pull/225)); a contended lock sleeps on the slot's semaphore. Owner stamps, recursion, unlock from any thread, timeouts and errors are unchanged; unlike the original path, an unlock no longer hands the mutex straight to a sleeping waiter, so a running thread can take it first. Retail 2.12 Windows ([Windows 2.12 lwmutex and usleep A/B](#windows-retail-212-lwmutex-and-usleep-ab), RTX 5090, interleaved): Training 105.0 to 106.0 fps (+1.0%), 256-bot Domination Canal 66.7 to 67.8 (+1.7%) and Unalaska 73.4 to 74.8 (+1.9%); p99 equal or lower, every run exited normally. With `LWMUTEX_STATS=1`, 99.97% of acquires took the fast path, 0.035% blocked and 0 timed out. Linux, macOS and v1.0 builds are not measured and keep the runtime default (off). The packaged Windows supervisor does not clear `LWMUTEX_` variables, so the opt-out reaches a packaged engine. | `LWMUTEX_FAST=0` |
| `USLEEP_TSC` | env | `1` | Windows; retail 2.12 builds (`MAG_RETAIL_V212`) only | `src/mag_runtime_defaults.h` | A sub-millisecond `sys_timer_usleep` still sets its deadline from `QueryPerformanceCounter`, then waits on the invariant TSC, calibrated against QPC, instead of reading QPC on every pass of the poll (fork [#226](https://github.com/tekulvw/ps3recomp/pull/226)); it makes each pass cheaper, not the sleep shorter. x86-64 CPUs without an invariant TSC, and other CPUs, log that they keep QPC. Retail 2.12 Windows ([Windows 2.12 lwmutex and usleep A/B](#windows-retail-212-lwmutex-and-usleep-ab), RTX 5090, interleaved): Training 105.0 to 106.1 fps (+1.0%), 256-bot Domination Canal 66.7 to 68.5 (+2.7%) and Unalaska 73.4 to 73.8 (+0.5%); p99 equal or lower, every run exited normally. The switch acts only on Windows, so other hosts and v1.0 builds keep the runtime default (off). The packaged Windows supervisor does not clear `USLEEP_` variables, so the opt-out reaches a packaged engine. | `USLEEP_TSC=0` |
| `PS3RECOMP_SPURS_NATIVE_PM` | env | `1` | Windows, Linux; macOS retail 2.12 builds (`MAG_RETAIL_V212`) | `src/mag_runtime_defaults.h` | The runtime's native WWS job manager (fork #150, written clean-room from a behavioural specification) runs MAG's Main-instance SPURS job lists in place of the lifted policy module. Claims, staging, the job API context and fixed low local store, services, retires, dependency wakes and ready counts run in host code. The 1-SPU instance (workload 11) keeps the lifted module. Native Edge geometry is offered to it through the payload hook (`src/native_edgegeom/edgegeom_runtime.cpp`). `shadow` and `check` run the comparison against the lifted module and the self-checks instead. Training, 3 interleaved rounds against the switch unset on the same build: Windows +1.8% flips/s (54.11 to 55.11; the switch ahead in every round, +0.75/+1.40/+0.84), SPU worker CPU 40.7 to 33.1 ms/frame (-19%), summed SPU busy 65.1 to 57.5 ms/frame; Linux at parity, SPU worker CPU -9%. 40 minutes of chained Windows Training (6 runs) and a 2,098,807-run shadow comparison: 0 halts, 0 mismatches, flat memory and fps. macOS: -5.6% guest fps (medians 82.94/85.03/80.04 to 79.01/78.97/76.09, behind in every round, p95 frame 16.7 to 25 ms in two rounds; every run clean, native path confirmed in the logs), so off there until the regression is profiled (likely candidates: the SPURS kernel-thread and line-atomic costs the Linux profile shows); v1.0 macOS still keeps it off. Retail 2.12 macOS ([macOS 2.12 A/B](#macos-retail-212-ab)): alone -2.0% (52.62 to 51.59 fps, behind in every round, MAG CPU 4.22 to 4.53 cores), but with `SPURS_JOB_FAST=1` +0.6% (52.93) and MAG CPU -9% (3.84 cores), so 2.12 macOS sets it only together with `SPURS_JOB_FAST=1`. | `PS3RECOMP_SPURS_NATIVE_PM=0` (Windows, Linux, macOS 2.12); `=1` opts in on macOS v1.0 |
| `SPURS_JOB_FAST` | env | `1` | Windows, macOS; retail 2.12 builds (`MAG_RETAIL_V212`) only | `src/mag_runtime_defaults.h` | The native job manager's lighter per-job bookkeeping (fork [#222](https://github.com/tekulvw/ps3recomp/pull/222)): `SPURS_READY_SKIP_SAME=1`, `SPURS_KICK_IF_SLEEPING=1` and `SPURS_MODULE_KEEP=1` together. An unchanged ready count is not stored again, a request-line write wakes the SPURS coordinator only while it sleeps, and a job module local store already holds is not copied again. Windows A/B (RTX 5090, main `7c9a15d` with `runtime-v212` `4b2eb05f` and the v1 SPU lift options; one binary, the switch unset against set, environment arms interleaved, 3 rounds): Training 99.9 to 99.9 fps, MAG CPU 5.5 to 5.1 cores, SPU pool busy 296% to 280%; 256-bot Domination on Baku 53.5 to 53.5 fps, 6.4 to 6.0 cores; on Unalaska 67.1 to 67.3 fps, 5.2 to 4.9 cores, SPU pool 235% to 223%. Frame rate is level because Training and Domination are bound by the main thread (about 97-99% busy); MAG CPU falls about 7% (about 0.4 cores), which leaves room on machines with fewer cores, where field reports show matches CPU-bound. `SPURS_JOB_LATENCY_STATS` runs: coordinator kicks 959k/s to 65k/s, coordinator passes 482k/s to 67k/s, ready-count stores 458k/s to 12.5k/s (447k/s skipped), coordinator wakes 711k/s to 62k/s; Edge geometry module `0x013C1880` stage 1.96 to 1.25 µs, retire 0.57 to 0.20 µs, mean run 4.2 to 3.5 µs. Audio clean, every run exited normally. `SPURS_READY_SKIP_SAME=1` alone measured the same in Training (5.1 cores, SPU pool 281%). Retail 2.12 macOS ([macOS 2.12 A/B](#macos-retail-212-ab)): alone -0.4% (52.62 to 52.43 fps, flat; it lightens the native job manager, which macOS 2.12 runs only with it), with `PS3RECOMP_SPURS_NATIVE_PM=1` +0.6% and MAG CPU -9%. Linux and v1.0 builds keep the runtime default. The packaged Windows supervisor passes `SPURS_` variables, so the opt-out reaches a packaged engine; the macOS player starts the engine from an empty environment, so there it reaches only an engine launched directly. | `SPURS_JOB_FAST=0` (with the three single switches unset) |
| `PS3RECOMP_PAD_CLAIM_ON_INPUT` | env | `1` | Windows | `src/mag_runtime_defaults.h` | With SDL2 controllers (`PS3RECOMP_PAD_USE_SDL2`), a controller takes a cellPad port at its first press (a mapped button, or a stick or trigger past half way, while the game window is in front) instead of when it connects; the press is reported at once. Some Windows devices present an idle XInput pad, such as a gaming keypad's XInput interface or a virtual pad, which would otherwise hold port 0 (the port the game and the controls adapter read) ahead of the controller in use. Not a performance switch. | `PS3RECOMP_PAD_CLAIM_ON_INPUT=0` |
| `PS3RECOMP_SPU_CHANNEL_INLINE` | env | `1` | Windows, Linux; macOS retail 2.12 builds (`MAG_RETAIL_V212`) | `src/mag_runtime_defaults.h` | The lifted SPU code (the WWS policy and the streamed jobs, lifted with `--inline-channels`) performs the MFC parameter-latch writes (LSA, EAH, EAL, size, tag, tag mask) and the latched status reads (tag status, tag mask, atomic status) itself, with no runtime call and no promoted-register store and reload around it; taken only while no SPU channel diagnostic is set (the runtime call runs otherwise, so each diagnostic still sees every event). Training guest fps, 3 interleaved rounds against main: Windows +2.0% means / +1.6% medians (51.88 to 52.90; the relift with the switch off -0.8%), every SPU lane 0.6-1.2 ms/frame lighter; Linux +13.8% median of medians over the relift with the switch off (39.55 to 44.99, 3/3, p95 17.8 to 16.9; the switch off at parity with main, +0.5%). Retail 2.12 sets it too. Its installer builds lift with v1.0's SPU lifter options by default, this one included: Windows Training +40% and 256-bot Domination +18% to +37% for the set; the default adds the lifter's `--const-indirect` (no runtime switch; `MAG_V212_SPU_LIFT=v1` leaves it out), Windows Training +3.3% and Domination +3.5% to +5.0% more ([retail-v2.12-branch.md](retail-v2.12-branch.md#spu-lift-options)). With `MAG_V212_SPU_LIFT=none` (installer environment) the lift has no inline channels, and this switch then changes nothing. macOS v1.0 is not measured, so off there. Retail 2.12 macOS sets it with the rest of the measured set ([macOS 2.12 A/B](#macos-retail-212-ab)); alone it was flat there, -0.5% (52.62 to 52.38 fps). | `PS3RECOMP_SPU_CHANNEL_INLINE=0` |
| `PS3RECOMP_SPU_IB_FAST` | env | `1` | Windows, Linux; macOS retail 2.12 builds (`MAG_RETAIL_V212`) | `src/mag_runtime_defaults.h` | The SPU indirect-dispatch entry (`spu_indirect_branch`: computed branches, indirect calls, interrupt returns and depth-zero returns) answers a target this thread resolved plainly under the same key from a 128-entry per-thread table, ahead of the full entry's interrupt-restore test, policy-module service addresses, taskset rules and the dispatch cache's hash and twelve-field compare (fork #142). The key is the dispatch cache's key (so it needs `SPU_DISPATCH_CACHE=1`, set above), and the entry is closed while an interrupt register file is saved, while taskset images are registered, for the reserved service addresses, and while any dispatch diagnostic is set (the switch is then reported as ignored). MAG's job manager and its ~1,000 streamed jobs a frame cross that entry about 100k times a frame (Linux shadow count: 17.3% of them misses). Training guest fps, 3 interleaved rounds against main on Windows: +3.6% means / +3.4% medians (51.99 to 53.86; the switch above main in every round, +2.03/+1.67/+1.90, every switch-on run above every main run), mean frame 10.6 to 10.1 ms, p95 20.5 to 19.8 ms. Linux, one build of this pin (fork main 3f4dc51b) with the switch unset vs set, 3 interleaved guarded rounds against the unset form on the 7900 XTX box: +2.1% medians / +2.4% means (46.99 to 48.00; the switch above the unset form in every round, +4.1/+2.1/+2.1), p95 16.9 ms both. macOS v1.0: not yet measured, so off there. Retail 2.12 macOS ([macOS 2.12 A/B](#macos-retail-212-ab)): +1.1% (52.47 to 53.07 fps, ahead in every round), frames over 50 ms 45 to 18. | `PS3RECOMP_SPU_IB_FAST=0` |
| `PS3RECOMP_RSX_PIPELINE_REUSE` | env | `1` | Windows, Linux; macOS retail 2.12 builds (`MAG_RETAIL_V212`) | `src/mag_runtime_defaults.h` | The draw engine keeps the previous draw's pipeline when nothing its key is made of can have changed (no key register written since the last gather, the same fragment program bytes, the same layout, render state and targets) instead of regathering the key for every draw (fork #114; `2` verifies every kept pipeline against a full gather and logs mismatches: 0 over 14.0M Windows and 16.9M Linux draws, 62–65% kept). Measured with `PS3RECOMP_RSX_VERTEX_SIMD=1`, Training guest fps, three interleaved rounds against main: Windows +1.9% (50.50 to 51.44, every run above every main run), Linux +2.7% (41.01 to 42.10); alone +1.8% and 0.0%; both switches off +0.5% and -0.9%, within noise of main. macOS v1.0 is not yet measured, so off there. Retail 2.12 macOS ([macOS 2.12 A/B](#macos-retail-212-ab)): with the other two RSX switches +1.9% (52.47 to 53.48 fps, ahead in every round), frames over 50 ms 45 to 24. | `PS3RECOMP_RSX_PIPELINE_REUSE=0` |
| `PS3RECOMP_RSX_VERTEX_SIMD` | env | `1` | Windows, Linux; macOS retail 2.12 builds (`MAG_RETAIL_V212`) | `src/mag_runtime_defaults.h` | The stable-range vertex fetch decodes one vertex's attribute per 128-bit operation (SSE4.1 or NEON) instead of one scalar conversion per component, with the same bytes out (the half decode keeps its denormal flush and NaN payloads; the normalized types use the same IEEE division); fork #129, checked by a differential fixture with mutants on gcc, clang and clang-cl. Walker CPU per frame -0.9 ms Windows / -0.6 ms Linux. Alone, Training guest fps +1.1% on both hosts; with `PS3RECOMP_RSX_PIPELINE_REUSE=1` see that row. Fork #145 (in this pin) adds the packed CMP32 normal format to the vector path (0.9 ms/frame of scalar decode on the Linux walker, same bytes out, mutants on both vector forms): Linux Training +1.4% (46.35 to 46.99 median of medians, ahead of main in all three rounds). macOS v1.0 is not yet measured, so off there. Retail 2.12 macOS ([macOS 2.12 A/B](#macos-retail-212-ab)): with the other two RSX switches +1.9% (52.47 to 53.48 fps, ahead in every round), frames over 50 ms 45 to 24. | `PS3RECOMP_RSX_VERTEX_SIMD=0` |
| `PS3RECOMP_RSX_VS_CONSTANT_ROWS` | env | `1` | Windows, Linux; macOS retail 2.12 builds (`MAG_RETAIL_V212`) | `src/mag_runtime_defaults.h` | The draw engine hands the backend only the vertex-constant rows the program reads (the span its instructions name, plus the viewport transform's two; a program that indexes constants through an address register, has flow control or does not terminate still gets the whole block), and the batched Vulkan backend stages just those rows into the draw's 8 KiB constant slot; fork #79, with the read-range analysis and the engine's reuse rule covered by `test_engine_program_identity`. MAG Training on Linux copied 8,140 B of constants per draw into write-combined memory, 62% of the 58 MB a frame the RSX walker wrote; with the rows it copies 160 B (3.8 row runs) per draw. Three interleaved Training rounds against the switch off on the same build: W (rows) vs the switch off, medians of guest flips: 41.99 vs 40.00, 42.00 vs 40.33, 41.00 vs 41.00 (+5.0%, +4.2%, 0.0%); median of medians 41.99 vs 40.33 (+4.1%), mean of in-match means 41.53 vs 40.37 (+2.9%); every run clean; the walker's frames at the same spot render the same scene, geometry and HUD. Windows (RTX 5090), three interleaved rounds against the switch off on the same build at main's Windows defaults: in-match means 51.81 vs 50.97, 51.78 vs 51.81, 52.78 vs 51.51 (+1.35% on the means, +0.7% on the medians of 51.91 vs 51.56), best p95 in every round (20.5 vs 20.9 ms), every run clean; the walker's CPU fell from 18.22 to 17.11 ms per frame (its copy into the Vulkan arena 1.41 to 0.12), spu0/spu1 busy unchanged (18.1 / 13.2 ms: Windows stays SPU-wave bound), GPU 16-17% busy, and the walker's frames at the same spot render the same scene, HUD and lighting. macOS v1.0 is not yet measured, so off there. Retail 2.12 macOS ([macOS 2.12 A/B](#macos-retail-212-ab)): with the other two RSX switches +1.9% (52.47 to 53.48 fps, ahead in every round), frames over 50 ms 45 to 24. | `PS3RECOMP_RSX_VS_CONSTANT_ROWS=0` |
| `PS3RECOMP_RSX_ENCODE_THREAD` | env | `1` | macOS | `src/mag_runtime_defaults.h` | The Metal draw engine records draws on a second thread while the FIFO walker keeps walking. macOS Training guest fps rose 9.8% (fork #73). Draw and present diagnostics keep the single-thread path. The pinned runtime reads this switch only in its Metal backend. | `0` |
| `PS3RECOMP_NP_ENTITLEMENTS` | env | `*` | all; retail 2.12 builds (`MAG_RETAIL_V212`) only | `src/mag_runtime_defaults.h` | Answers the NP queries by ID that retail 2.12 makes (fork #207): `sceNpDrmVerifyUpgradeLicense[2]` returns `CELL_OK` (the demo-to-full-game unlock IDs), and `sceNpManagerGetEntitlementById` returns a non-consumable record with nothing to consume. `*` lists no IDs, so the engine's consumable products, which only query IDs the list returned, stay unowned. It does not grant add-on packs: the game asks about each pack's licence file with `sceNpDrmIsAvailable2`, which answers for the file (fork #232), and the player settings keep the retail `CheckEntitlements = true`. A pack that is not installed is therefore not owned, and the game locks its mode ([retail-v2.12-branch.md](retail-v2.12-branch.md#entitlements)). cellGame and the store and purchase flows are unchanged. Not a performance switch. v1.0 builds never set it. | empty value (`PS3RECOMP_NP_ENTITLEMENTS=`) |
| `SPU_FLOAT_RZ` | env | `1` | all (takes effect on arm64 only) | `src/mag_runtime_defaults.h` | SPU code runs with round-toward-zero and flush-to-zero, so the single-precision helpers take their native form (#15). | `0` |
| `PS3_VERBOSE` | env | `0` | all; explicit connected2.12 totals above180 seconds | `src/mag_runtime_defaults.h`, `tools/v212_connected_harness.py` | Quiet per-event logging. V1 uses the runtime default; connected2.12 long sessions select the source-qualified existing quiet gate for the engine only, retaining the shared8MiB cap, runtime operations and strict/network outcomes. Default2.12 totals up to180 seconds remain unchanged. | `1`; omit extended total |
| `PS3RECOMP_GCM_INLINE_NO_GPU_WAIT` | env | `1` | all | `src/mag_runtime_defaults.h` | MAG patches fragment-program constants through NV308A inline data about 1,100 times per menu frame; draining the GPU before each held the menu near 10 fps. Report ordering is kept. macOS only before #136. | `0` |
| `MAG_NATIVE_CONSUMER` | env | `1` compiled player defaults; `0` older diagnostic probes | all | `src/mag_runtime_defaults.h`, `tools/v212_boot_probe.py` | Wakes the FIFO drain when the guest moves the put pointer. Both retail targets use the shared compiled default; the explicit 2.12 player-baseline harness leaves it unset. Older diagnostic probe environments select0 and are not player-default comparisons. | `0` |
| `PS3RECOMP_RSX_DEFERRED_REPORTS` | env | `1` | all | `src/mag_runtime_defaults.h` | RSX reports and labels are queued and completed by the FIFO consumer once the GPU finishes, instead of inline; early label release needs it. Logs `[deferred reports] enabled` (#136). | `0` |
| `PS3RECOMP_RSX_DEFERRED_REPORT_BATCH` | env | `256` | all | `src/mag_runtime_defaults.h` | Unissued deferred records that make the consumer take a completion ticket (runtime default 32). Under early release the records are already applied, so the batch only sets how often a backend submission is made; on the batched Vulkan engine each one also ends a merged render pass. 256 with capacity 8192 took Linux Training from +11.9% to +18.6% over the earlier defaults with pass merging. | another count |
| `PS3RECOMP_RSX_DEFERRED_REPORT_CAPACITY` | env | `8192` | all | `src/mag_runtime_defaults.h` | How many deferred records may queue before a push waits (runtime default 1024, at most 8192). With a batch of 256 the Linux runs saw no capacity waits at 8192 (4096 before the batch change, #136). | another count |
| `PS3RECOMP_RSX_EARLY_LABEL_RELEASE` | env | `1` | all | `src/mag_runtime_defaults.h` | Labels and synthesized reports publish at their FIFO position instead of after GPU completion, which is still verified; jobs waiting on labels resume sooner. Logs `[early release]` (#136). | `0` |
| `PS3RECOMP_RSX_EARLY_FIFO_SYNC` | env | `1` | all | `src/mag_runtime_defaults.h` | SET_REFERENCE, semaphore acquire and NV0039 transfers stop waiting for the GPU. Needs early label release (#136). | `0` |
| `PS3RECOMP_RSX_GPU_DEPTH_VIEW` | env | `1` | all | `src/mag_runtime_defaults.h` | Depth reads come from the GPU's depth view instead of a store to guest memory; a backend without one logs it and keeps the store (#136). | `0` |
| `PS3RECOMP_PPU_STORE_FASTPATH` | env | `1` | all | `src/mag_runtime_defaults.h` | Plain PPU stores to lines no reservation is tracking skip the coherence path; logs `[spu-coh] PPU store fast path on` (#136). | `0` |
| `SPU_REGION_FRAMED` | env | `1` | all | `src/mag_runtime_defaults.h` | A lifted SPU region may also step locally inside a drain-owned frame, instead of falling back to the drain for every framed transfer (#136). | `0` |
| `SPU_INTERP_REJOIN_PREFILTER` | env | `1` | all | `src/mag_runtime_defaults.h` | The SPU interpreter asks a cheap "may be a lifted entry" filter before each full lookup to rejoin lifted code (#136). | `0` |
| `PS3RECOMP_SPURS_WORKLOAD_STACK_ARG9` | env | `1` | all | `src/mag_runtime_defaults.h` | The SPURS workload attribute call's ninth argument is read from the caller's stack, where the PPU ABI passes it (#136). | `0` |
| `PS3RECOMP_GCM_FAST_WALK` | env | `1` | all | `src/mag_runtime_defaults.h` | The FIFO walker hands a data word of a plain register method straight to the draw engine; methods with effects of their own, per-word diagnostics, the live draw engine and legacy register state keep the general path. Linux Training +13.0% over main with pass merging, against +11.9% without; Mac Training (Metal) 47.98 to 49.44 fps on top of the other RSX-thread changes. | `0` |
| `PS3RECOMP_SPU_TASK_POOL` | env | `1` | all | `src/mag_runtime_defaults.h` | Async SPU tasks reuse an idle host thread instead of starting one per task; a thread is reused only when idle, so no task waits behind another. Windows Training +6.5%, Linux neutral. | `0` |
| `PS3RECOMP_VK_BATCHED_ENGINE` | env | `1` | Linux; Windows Vulkan builds | `src/mag_runtime_defaults.h`, `src/main.cpp` | Batches the Vulkan backend's engine recording (#136 on Linux, #124 on Windows). | `0` |
| `PS3RECOMP_VK_MERGE_PASSES` | env | `1` | Linux; Windows Vulkan builds | `src/mag_runtime_defaults.h`, `src/main.cpp` | Consecutive draws into the same framebuffer share one render pass, without the full dependency between them; any other operation, submission or target release, or a draw sampling one of the pass's targets, starts a new one. Linux Training: RSX thread 97.5% to 80.6% busy, GPU 74% to 24% busy. | `0` |
| `PS3RECOMP_VK_DESCRIPTOR_REUSE` | env | `1` | Linux; Windows Vulkan builds | `src/mag_runtime_defaults.h`, `src/main.cpp` | Engine pipelines bind their constant blocks with dynamic offsets, and a draw whose textures and samplers match the previous one's in the same batch reuses its descriptor set. | `0` |
| `PS3RECOMP_RSX_PRESENT_THREAD` | env | `1` | Linux | `src/mag_runtime_defaults.h` | Swapchain acquire and present run on their own thread, so FIFO vsync waits no longer hold up the FIFO walker. The walker publishes the labels the SPU jobs wait on; with present on the walker, a flag release reached it a median 11.1 ms after the put, 80% of that spent in acquire/present. Linux Training guest fps 36.00 to 40.59 (+12.8%, all 3 interleaved rounds), p95 frame time 25.4 to 17.0 ms. | `0` |
| `PS3RECOMP_VK_WINDOW` | env | `1` | Linux players; Windows Vulkan builds | `src/main.cpp`, `installer/mag_installer/native_package_linux.py` | Opens the Vulkan backend's window; without it the backend stays headless and the title never appears (#124). | Windows: `0`. Linux players: set by the supervisor |
| `PS3RECOMP_VK_GUEST_PROGRAMS` | env | `1` | Linux players; Windows Vulkan builds | `src/main.cpp`, `installer/mag_installer/native_package_linux.py` | Draws with the register-file engine and the guest's own shader programs (through glslang) instead of the fixed-function path (#124). | Windows: `0`. Linux players: set by the supervisor |
| `PS3RECOMP_SPIRV_CACHE` | env | `%LOCALAPPDATA%\MAG\cache\shaders` (created when missing) | Windows Vulkan builds | `src/main.cpp`, `src/mag_shader_cache.h`, `src/mag_shader_warm.cpp` | Guest shader programs translated to SPIR-V by glslang (about 10 ms each, on the FIFO walker thread, the first time a draw needs one) are kept on disk, so later sessions read them instead of translating again. The folder is in the player's local application data and holds files derived from the game's own shader programs: they stay on that computer and are never shipped. A `PS3RECOMP_SPIRV_CACHE` already set is kept; without `LOCALAPPDATA`, or when the folder cannot be created, the cache stays off and `[mag] shader cache:` in the log says why. Windows A/B (RTX 5090, MAG Training on test, about 410 s on foot per run, counters from the runtime's `ps3emu/rsx_build_stats.h`): with the cache off, 174-188 glslang translations took 1.75-1.87 s a session, almost all in the Training load frame (1415-1462 ms) and the first frames on foot (404-475 ms, then 139-170 ms); with the cache warm, 0 translations (174-188 disk hits), a load frame of 400-451 ms (25 ms of builds, the rest texture uploads) and first frames of 162-178 ms, then 100-105 ms; frames of 100 ms or more in the load minute 11 to 8 (4 off runs, 3 warm runs, 1 cold). The first session with an empty cache pays about 0.1 s of file writes. Vulkan pipeline creation was 12-26 ms a session either way on that NVIDIA driver; `PS3RECOMP_VK_PIPELINE_CACHE` (next row) is on for drivers without a cache of their own. Linux and macOS are not measured, so off there. The cache keys each file on the translator's build; a runtime that keys it on the translator's source (fork #183) keeps it across MAG updates. The installer fills the same folder after a Windows build of retail v1.0 or 2.12: `MagShaderWarm` sets this variable to the folder the game would choose and translates the game's stored programs into it (for 2.12, the disc's archives with the HDD patch archives over them), so most of the first session's translations are disk hits ([shader-warm.md](shader-warm.md)). Both versions share the folder: their runtimes have the same translator source, and each warm-up keeps its own list of the names it wrote. | `MAG_SHADER_CACHE=0` (or set `PS3RECOMP_SPIRV_CACHE` yourself) |
| `PS3RECOMP_VK_PIPELINE_CACHE` | env | `%LOCALAPPDATA%\MAG\cache\pipelines` (created when missing) | Windows Vulkan builds | `src/main.cpp`, `src/mag_shader_cache.h` | The runtime keeps one `VkPipelineCache` on disk (`vk-pipelines-<vendor>-<device>.bin`), loads it at start, saves it every 32 new pipelines and at shutdown, and refuses a file from another device or driver, so a driver that keeps no pipeline cache of its own does not compile every pipeline again each session. On by the user's decision for AMD Windows players ("AMD cards need the pipeline cache"); no in-house AMD A/B was done, as there is no AMD machine to run one on. The only measurement is NVIDIA (RTX 5090, the same Training runs as the row above): without the cache pipeline creation was 12-26 ms a session (170-194 pipelines), the driver presumably caching on its own; the first session with an empty cache spent 134 ms creating them, about 110 ms more; warm, a 3.5 MB load at start and 12 ms of pipelines. Every session, cold or warm, also saves the file 5-6 times (`vk_pcache_save`, 8-14 ms in all) on the FIFO walker thread, in the load frames. So on NVIDIA it is about neutral once warm. The folder is in the player's local application data and its file is derived from the game's own shader programs: it stays on that computer and is never shipped. A `PS3RECOMP_VK_PIPELINE_CACHE` already set is kept; without `LOCALAPPDATA`, or when the folder cannot be created, the cache stays off and `[mag] pipeline cache:` in the log says why. If AMD reports show those saves as hitches, the runtime could save off that thread, or only at load and shutdown. Linux and macOS are not measured, so off there. | `MAG_PIPELINE_CACHE=0` (or set `PS3RECOMP_VK_PIPELINE_CACHE` yourself) |
| `PS3RECOMP_METAL_FPS` | env | `1` | macOS | `src/main.cpp` | Native frame-rate diagnostics in the Metal window title. | `0` keeps the plain title |

The MAG-owned native geometry switch is documented in [native-edgegeom.md](native-edgegeom.md).
For builds that link it, `mag_runtime_defaults.h` selects `MAG_NATIVE_EDGEGEOM=1` on every host
before C++ static initializers cache the flag. Existing environment values, including `0`, win.
The installer applies the public payload hook after the streamed-job lift on every host and links
native Edge into the engine only; unlinked binaries do not set this variable by default. Retail
2.12 engines link it too (the hook goes into the prepared policy, `spu-original`) and, since the
2.12 Windows A/B, take the same default. That A/B (RTX 5090, one binary, interleaved,
`MAG_NATIVE_EDGEGEOM=0` against `1`): 256-bot Domination fps +3.9% pooled (map-stratified
permutation p = 0.034), p95 −4.6%, p99 −4.3%, MAG CPU −11%; Absheron Refinery +4.6% with frames
of 50 ms or more falling from 161 to 44 a minute, Alyeska Terminus +2.4%. The Domination pairs
come from those 2 maps only. Training fps +0.4% (not significant), p99 −0.77 ms, MAG CPU −20%,
SPU pool busy −29%. Refusal census 0 of 27.7M invocations refused; visual check clean
([native-edgegeom.md](native-edgegeom.md), "Retail 2.12 A/B"). `MAG_NATIVE_EDGEGEOM=0` restores
the lifted job on either target.

Native geometry waits for ring space by default on both targets. In the
[Linux retail 2.12 comparison](native-edgegeom.md#waiting-for-ring-space), two 5.4-minute
films of the same view showed 27 cyan leaf flashes with immediate fallback and zero
with the initial 8 ms / 128-retry wait. Wind refusals during filming fell from 992 to 14.
In Windows retail 2.12 play, first-time shader and pipeline builds of about 70–150 ms
outlasted the subsequent 50 ms limit. Both builds leave the shared spare empty
at setup. With no spare the original waits on the same worker and ring. The
default keeps the native result without a total wait limit. In two cold-cache
Windows runs per policy, unlimited waiting refused no ring job (longest wait
357 ms), while 50 ms refused 19 and 21.

Only the unlimited policy stops the engine if the consumed position stays
unchanged for 30 active seconds on a full ring. Movement restarts the clock.
Each probe gap contributes at most one second. Counting requires graphics
polls and excludes known loads. A parked worker sees host stop on wake or
when its requested 1 ms timeout expires, before retrying. A single
`fatal=ring_stalled` line includes `still_us`, and the packaged supervisor
receives the game notice and exit 86. See the [pause cases and limits](native-edgegeom.md#waiting-for-ring-space).
Confirm the spare stays empty in play.
An oversized draw with no spare space completes with an empty command hole.

For comparison, set `MAG_NATIVE_EDGEGEOM_RING_WAIT` to positive integer
milliseconds (bare or `ms`) or seconds (`s`), including `50ms`, `300` or `2s`.
Only `0` requests immediate fallback after a blocked refresh. Invalid values
select the unlimited default. `SPU_LOCKSTEP` forces the single-refresh policy
to avoid holding its scheduling token. Comparisons and lockstep also restore
the 64-loss limit. Independently, `MAG_NATIVE_EDGEGEOM_RING_POLICY` selects
`watch` (default, wake on label writes), `legacy` (four yields then timed sleeps)
or `poll` (busy polling for diagnosis). `MAG_NATIVE_EDGEGEOM_STATS=1` adds
per-kind histograms, maxima, total wait time, probes and probes per wait,
waits over 34 ms, spare and contention counts and long-wait counters.
`MAG_NATIVE_EDGEGEOM_RING_LOG_LIMIT=N` changes the default cap of 200 events
per refusal reason and 200 long recoveries. The first spare observation, an
unexpected configured spare and ongoing waits at 2 s and every 10 s thereafter
are visible even with stats or capped event logs disabled.

### macOS retail 2.12 A/B

Retail 2.12 builds on macOS set `PS3RECOMP_SPU_CHANNEL_INLINE`, `PS3RECOMP_SPU_IB_FAST`,
`PS3RECOMP_SPURS_NATIVE_PM`, `SPURS_JOB_FAST`, `PS3RECOMP_RSX_PIPELINE_REUSE`,
`PS3RECOMP_RSX_VERTEX_SIMD`, `PS3RECOMP_RSX_VS_CONSTANT_ROWS` and `GCM_SEMA_KICK` to `1`
(`#if defined(MAG_RETAIL_V212) && defined(__APPLE__)` in `src/mag_runtime_defaults.h`). v1.0
macOS builds set none of them. The A/B: M4 Pro (14 CPU, 20 GPU cores, 48 GB), one build of main
`99cd2b4` with the v1 SPU lift options (inline channels included) and native Edge geometry, the
switches set in the engine's environment against unset; Training at the spawn view, 20 s settle
then a 180 s window, 3 interleaved rounds per group, 48 runs: no boot failure, no assert, no
visual fault, no MLAA tile. Mean guest fps:

| Arm (against unset in the same group) | fps | Change | Notes |
|---|---|---|---|
| All eight (the default) | 52.67 to 56.29 | +6.9% | ahead in every round; p99 29.1 to 27.9 ms; frames over 50 ms 37 to 1; MAG CPU 4.21 to 3.75 cores |
| The RSX three | 52.47 to 53.48 | +1.9% | |
| `PS3RECOMP_SPU_IB_FAST` | 52.47 to 53.07 | +1.1% | |
| `PS3RECOMP_SPU_CHANNEL_INLINE` | 52.62 to 52.38 | -0.5% | flat |
| `PS3RECOMP_SPURS_NATIVE_PM` | 52.62 to 51.59 | -2.0% | MAG CPU 4.22 to 4.53 cores |
| `PS3RECOMP_SPURS_NATIVE_PM` + `SPURS_JOB_FAST` | 52.62 to 52.93 | +0.6% | MAG CPU 4.22 to 3.84 cores (-9%) |
| `SPURS_JOB_FAST` | 52.62 to 52.43 | -0.4% | flat: it acts on the native job manager |
| The first seven (all but `GCM_SEMA_KICK`) | 52.62 to 54.57; 52.47 to 54.66 | +3.7%; +4.2% | two groups; MAG CPU 3.85 cores |
| `GCM_SEMA_KICK` (both arms `GCM_SEMA_STATS=1`) | 52.52 to 54.05 | +2.9% | 0 acquires timed out |

So the native job manager is on for macOS 2.12 only together with `SPURS_JOB_FAST=1`; v1.0
macOS keeps it off (-5.6% there). Each switch's `NAME=0` restores its original path. The packaged
macOS player starts the engine from an empty environment and the defaults are compiled in, so
they reach a packaged engine and the opt-outs reach only an engine launched directly.

### Windows retail 2.12 semaphore kick A/B

Retail 2.12 builds on Windows set `GCM_SEMA_KICK=1` (`#if defined(MAG_RETAIL_V212) &&
defined(_WIN32)` in `src/mag_runtime_defaults.h`), next to `SPURS_JOB_FAST=1`. The A/B: Windows,
RTX 5090, `GCM_SEMA_STATS=1` against `GCM_SEMA_STATS=1 GCM_SEMA_KICK=1` in the engine's
environment, arms interleaved. Groups k6 and k7 ran on the v0.18.0 code (`rel-6d9467e`); k9 on
main `15ceffa` (`runtime-v212` `ec154993`). Mean guest fps, same-map pairs only:

| Scene | Group | Unset | `GCM_SEMA_KICK=1` | Change |
|---|---|---|---|---|
| 256-bot Domination, Canal | k6, k7 | 61.5, 61.8, 62.1 | 68.8, 68.4, 68.5 | about +11% |
| 256-bot Domination, Unalaska | k7 | 67.0 | 74.4 | +11.0% |
| 256-bot Domination, Unalaska | k9 | 66.7 (3 runs) | 74.2 (8 runs, 73.5-75.2) | +11.3% |
| Training | k6 (3 rounds) | 101.5 | 106.7 | +5.2% |
| Training | k9 (1 round) | 100.9 | 103.6 | +2.7% |

p99 frame time and MAG CPU are about equal between the arms. The stats lines show the walker
held only on label `0x680` (the MLAA wait, about 18% of wall time); the kick cuts that hold time
by 4-10%, with 0 acquires timed out. Top-left 256-pixel crops of a gameplay frame from every
kick run (k6, k7, k9) show no MLAA tile. Linux is not measured and keeps the runtime default.
`GCM_SEMA_KICK=0` restores the original path; the packaged Windows supervisor passes `GCM_`
variables, so it reaches a packaged engine.

### Windows retail 2.12 lwmutex and usleep A/B

Retail 2.12 builds on Windows set `LWMUTEX_FAST=1` and `USLEEP_TSC=1` (`#if defined(MAG_RETAIL_V212)
&& defined(_WIN32)` in `src/mag_runtime_defaults.h`), next to `SPURS_JOB_FAST=1` and
`GCM_SEMA_KICK=1`. The A/B: Windows, RTX 5090, one build of main `d96c79a` (`runtime-v212`
`0a4e6044`), the switches set in the engine's environment, five arms rotated in each of 3
interleaved rounds: neither (the base), `LWMUTEX_FAST=1`, `USLEEP_TSC=1` and the two
`PS3RECOMP_COH_QUIET_LINES` modes ([below](#retail-212-ab-switches-mag-recomp-does-not-set)).
Every arm also set the lab mailbox switches `PAD_FILE_POLL_MS=16` and
`OSK_NATIVE_CONTROL_IDLE_SKIP=1`. Mean guest fps; Domination rounds draw their map, so its rows
compare same-map runs only (1 or 2 runs each):

| Scene | Base | `LWMUTEX_FAST=1` | `USLEEP_TSC=1` |
|---|---|---|---|
| Training (3 runs each) | 105.0 (104.41, 105.98, 104.64) | 106.0, +1.0% (106.73, 105.25, 106.10) | 106.1, +1.0% (106.55, 106.47, 105.31) |
| 256-bot Domination, Canal | 66.7 | 67.8, +1.7% | 68.5, +2.7% |
| 256-bot Domination, Unalaska | 73.4 | 74.8, +1.9% | 73.8, +0.5% |

p99 frame time is equal or slightly lower in each switch arm (Training 22.4 against 22.3 and
22.2 ms; Canal 34.5 against 34.5 and 34.0; Unalaska 32.2 against 31.8 and 32.2), MAG CPU is level
and every run exited normally. An `LWMUTEX_STATS=1` Domination run counted 17.35M acquires: 99.97%
took the fast path, 0.035% blocked, none spun (`LWMUTEX_SPIN` unset) and 0 timed out. Linux, macOS
and v1.0 builds are not measured and keep the runtime defaults. `LWMUTEX_FAST=0` and
`USLEEP_TSC=0` restore the original paths; the packaged Windows supervisor does not clear
`LWMUTEX_` or `USLEEP_` variables, so they reach a packaged engine.

### Retail 2.12 A/B switches mag-recomp does not set

The `runtime-v212` pin (`c9f8c386`) adds opt-in runtime switches for pricing two retail 2.12
costs: the semaphore wait `GCM_SEMA_ACQUIRE=1` adds, and the SPU Edge MLAA jobs it waits for
(fork [#213](https://github.com/tekulvw/ps3recomp/pull/213) and
[#214](https://github.com/tekulvw/ps3recomp/pull/214)), and two audio switches for the
underruns session reports show (fork [#216](https://github.com/tekulvw/ps3recomp/pull/216)).
Each needs a measured A/B before it becomes a 2.12 default. Only `GCM_SEMA_KICK` has one so far,
on macOS and Windows, so retail 2.12 builds there set it (its row above, [macOS 2.12 A/B](#macos-retail-212-ab),
[Windows 2.12 semaphore kick A/B](#windows-retail-212-semaphore-kick-ab));
mag-recomp sets none of the others, and they have no rows above. The packaged Windows supervisor
clears inherited `PS3RECOMP_`, `PS3_`, `RSX_`, `SPU_` and `MAG_` variables but passes `GCM_` and
`SPURS_` ones, so the `GCM_` and `SPURS_` switches reach a packaged engine; the `PS3RECOMP_AUDIO_`
ones reach only an engine started with them in its own environment.

Fork [#233](https://github.com/tekulvw/ps3recomp/pull/233) adds `PS3RECOMP_VK_ORDER_HOLD_TIMEOUT_MS`
(1 to 60000 ms), a deadline on the Vulkan backend's reserved-order holds, and the matching opt-in
version-2 queue-order API with arrival reservations. It is a safety bound for a host that holds the
queue, not a performance switch; mag-recomp sets neither, and with neither the holds are untimed as
before.

Fork [#236](https://github.com/tekulvw/ps3recomp/pull/236) stops small texture writes, such as a new
letter in a glyph cache, from showing up to seven presents late. A CPU write after the texture's first
use in a frame still shows one frame late. It is on by default in the pin.
`PS3RECOMP_ENG_TEXHASH_PARTIAL=0` restores the old check, and `PS3RECOMP_ENG_TEXHASH_FULL=1` reads every
cached texture in full every frame. `RSX_TEXCACHE_STATS=1` prints what is read. mag-recomp sets none of
them. On Linux at 60 Hz neither of two spawn countdowns had a gap, against two gaps in each without the
fix; new pictures per second did not change (31.2 with it, 31.2 and 31.3 without), and bytes read in full
rose from about 401 to 423 MB per second in a match and from 60-110 to 130-205 MB per second in the main
menu. The v1.0 `runtime` pin has the same fix and switches (fork
[#237](https://github.com/tekulvw/ps3recomp/pull/237)). On Windows three v1.0 spawn countdowns had no gap,
against one gap in three with `PS3RECOMP_ENG_TEXHASH_PARTIAL=0`; new pictures per second at the same view
did not change measurably (76.4 and 76.5 with it, 76.4 and 75.8 without).

Fork [#242](https://github.com/tekulvw/ps3recomp/pull/242) stops the draw engine from writing a depth
buffer the game no longer uses over compressed textures that now lie in its memory. It is on by default in
the pin, and each write it holds back logs `not stored over a compressed texture` (at most 64 lines).
`PS3RECOMP_RSX_DEPTH_STORE_COMPRESSED=1` brings the write back for a comparison; mag-recomp does not set
it. On Linux two matches in one session held back three such writes, and on Windows one match held back
one; neither showed a damaged texture. The v1.0 `runtime` pin does not include it.

The same pin also takes the runtime hot-path fixes of fork
[#215](https://github.com/tekulvw/ps3recomp/pull/215): the out-of-line PPU read of an SPU-reserved
line takes an uncontended line with one compare-and-swap and saves `errno` only around a real wait,
the audio chronology hooks return after one load when the chronology is off, and HLE export lookups
are answered from a per-thread cache tagged with the registry generation. They have no switch and
are active in every 2.12 build at this pin; behaviour is unchanged. The v1.0 `runtime` pin does not
include them.

- `GCM_SEMA_ACQUIRE_LABELS=<offset>[,...]`: with `GCM_SEMA_ACQUIRE=1`, only acquires on the listed
  label offsets hold the FIFO walker; others pass at once. 2.12's MLAA jobs are waited on through
  label offset `0x680`. A label left out loses its wait, so keep every label a stats run shows
  the title needs.
- `GCM_SEMA_KICK=1` (the retail 2.12 macOS and Windows default, [compiled defaults](#compiled-runtime-defaults)):
  with `GCM_SEMA_ACQUIRE=1`, an SPU transfer that lands the awaited value
  in the held label wakes the walker at once, and the walker's idle wait is at most 1 ms while
  held (otherwise the walker waits for the next put kick or its 4 ms idle wait). It does not
  change what an acquire waits for, so it cannot bring the MLAA tiles back.
- `GCM_SEMA_STATS=1`: a `[SEMA stats]` line every 5 s, per label: acquires passed at once, left
  out of the list, satisfied or timed out, and the time the walker was held.
- `SPURS_SKIP_JOB_MODULES=<ea>[,...]`: **lab only, wrong frames.** The native WWS job manager
  (`PS3RECOMP_SPURS_NATIVE_PM=1`, the Windows and Linux default) finishes and retires jobs whose
  module is loaded from these guest addresses without running their code. Their outputs, and any
  label their own code writes, are never written. 2.12's `EdgeMLAAHoriz`, `EdgeMLAAVert` and
  `EdgeMLAATranspose` modules load from `0x141F200`, `0x144FA00` and `0x1480200`. Use it only to
  price the MLAA work in an A/B, together with `GCM_SEMA_ACQUIRE=0`, so the walker does not wait
  for a label the skipped jobs may never write. Never for players.
- `PS3RECOMP_AUDIO_BUFFER_MS=20..200`: with the default clock pacing, the audio device cushion in
  ms, half of it primed. Windows requests that endpoint buffer instead of 40 ms (about 20 ms
  primed); SDL primes half of it in whole blocks (default 4 blocks, about 21 ms). Invalid values
  are ignored with a log line.
- `PS3RECOMP_AUDIO_THREAD_PRIORITY=1`: raises the audio mixing thread at start: MMCSS "Pro Audio"
  on Windows (falling back to `THREAD_PRIORITY_TIME_CRITICAL`), the user-interactive QoS class on
  macOS; elsewhere it logs that the raise is unavailable.

Fork [#220](https://github.com/tekulvw/ps3recomp/pull/220) adds statistics and switches for SPU
job latency on the PPU's critical path, and fork [#219](https://github.com/tekulvw/ps3recomp/pull/219)
an opt-in lock-free PPU read of SPU-reserved lines. All are off by default and mag-recomp sets
none of them. Fork [#221](https://github.com/tekulvw/ps3recomp/pull/221) speeds up indirect calls
when no dispatch diagnostic is set; it has no switch and is active in every 2.12 build at this pin.
Fork [#222](https://github.com/tekulvw/ps3recomp/pull/222) adds three more opt-in switches for the
native job manager's per-job bookkeeping, makes `SPURS_READY_SKIP_SAME` cheaper and adds `wakes`,
`module_kept` and `module_staged` counters to the `[spurs-lat]` summary. Retail 2.12 builds on Windows
and macOS set `SPURS_JOB_FAST=1` ([compiled defaults](#compiled-runtime-defaults)); mag-recomp sets none of the others.

- `SPURS_JOB_LATENCY_STATS=<seconds>`: a block of `[spurs-lat]` lines every `<seconds>` and at
  exit: request admission and dispatch times, per-job stage/run/retire times, the PPU's
  sub-millisecond poll sites and the job modules by run time.
- `SPURS_WORKER_SPIN_US=<n>`: an idle SPURS worker keeps looking for requested work for `n` µs
  before it sleeps, so a request starts without the coordinator's and the worker's wakes. Costs
  CPU on every idle worker.
- `SPURS_WORKER_SPIN_PPU=1`: an idle worker also keeps looking, up to 4 ms, while a PPU thread is
  in a sub-millisecond `usleep` poll.
- `SPURS_POLL_WAKE=1`: a sub-millisecond `sys_timer_usleep` returns as soon as a native-manager job
  retires or a job dependency counter reaches zero. A title that used a short `usleep` for pacing
  would see shorter sleeps while jobs complete.
- `SPURS_READY_SKIP_SAME=1`: the native job manager does not store a ready count that already
  holds the value, saving a line store-conditional and a scheduler pass. At this pin an atomic
  read of the byte decides first, so an unchanged count costs no line transaction at all.
- `SPURS_KICK_IF_SLEEPING=1`: a request-line write wakes the SPURS coordinator only while it
  sleeps, instead of broadcasting its condition variable on every write.
- `SPURS_MODULE_KEEP=1`: the native job manager does not copy a job module into local store again
  when local store already holds the same bytes; a changed module or reused local store fails the
  comparison and loads as before.
- `SPURS_JOB_FAST=1`: `SPURS_READY_SKIP_SAME=1`, `SPURS_KICK_IF_SLEEPING=1` and
  `SPURS_MODULE_KEEP=1` together. The retail 2.12 Windows and macOS default ([compiled defaults](#compiled-runtime-defaults));
  `SPURS_JOB_FAST=0` restores the original path there.
- `SPURS_SELF_DISPATCH=1`: the same as `PS3RECOMP_SPURS_SELF_DISPATCH=1`, under a name the packaged
  supervisor passes: a worker whose policy module returns takes the next requested workload itself.
- `PS3RECOMP_PPU_READ_SNAPSHOT=1`: with version counters (`PS3RECOMP_COH_VERSIONS=1`, the
  default), a PPU load of an SPU-reserved line first tries a lock-free snapshot of the line and
  takes the line only when a writer owns it or its count moves, so SPU `PUTLLC`s and PPU stores no
  longer wait or fail for PPU loads. It reaches only an engine started with it in its own
  environment (the supervisor clears `PS3RECOMP_` variables).

Fork [#224](https://github.com/tekulvw/ps3recomp/pull/224) scales the VMX int/float conversions
(`vcfux`, `vcfsx`, `vctsxs`, `vctuxs`) with the runtime's own `vmx_ldexpf` instead of the C
library's `ldexpf`, whose FP-status save and restore showed on the 2.12 main thread. The result
is bit-identical to the library for every input, so it has no switch and is active in every 2.12
build at this pin. Forks [#225](https://github.com/tekulvw/ps3recomp/pull/225),
[#226](https://github.com/tekulvw/ps3recomp/pull/226) and
[#227](https://github.com/tekulvw/ps3recomp/pull/227) add the opt-in switches below, all off by
default in the runtime. Retail 2.12 Windows builds set `LWMUTEX_FAST=1` and `USLEEP_TSC=1` (their
rows above, [Windows 2.12 lwmutex and usleep A/B](#windows-retail-212-lwmutex-and-usleep-ab));
mag-recomp sets none of the others, and each needs a measured A/B before it becomes a 2.12
default. Their names avoid the prefixes the packaged Windows supervisor clears, so they reach a
packaged Windows engine.

- `LWMUTEX_FAST=1` (the retail 2.12 Windows default): `sys_lwmutex` locks and unlocks with an atomic state word, with no kernel
  call when the mutex is uncontended; a contended lock sleeps on the slot's semaphore. Owner
  stamps, recursion, unlock from any thread, timeouts and errors are unchanged. Unlike the default,
  an unlock no longer hands the mutex straight to a sleeping waiter, so a running thread can take
  it first.
- `LWMUTEX_SPIN=<n>`: with `LWMUTEX_FAST=1`, a contended lock spins up to `n` pause iterations
  (default 0, at most 1,000,000) for the mutex to come free before it sleeps.
- `LWMUTEX_STATS=1`: an `[lwmutex-stats]` line every 5 s with how many acquires were fast, spun
  or blocked, and the timeouts and wakes, for pricing the contention in an A/B.
- `USLEEP_TSC=1` (the retail 2.12 Windows default): Windows on x86-64 with an invariant TSC only. A sub-millisecond
  `sys_timer_usleep` still sets its deadline from `QueryPerformanceCounter`, then waits on the
  TSC, calibrated against QPC, instead of reading QPC on every pass. Other CPUs log that they keep
  QPC. It makes each pass of the poll cheaper, not shorter.
- `PAD_FILE_POLL_MS=<n>`: **lab mailboxes only.** With `PAD_FILE` set (the
  [owned controller harness](#owned-212-controller-harness)), the pad mailbox is opened at most once
  every `n` ms instead of on every pad read; a press can wait up to `n` ms longer. Default 0, every
  read. Player sessions do not set `PAD_FILE`.
- `OSK_NATIVE_CONTROL_IDLE_SKIP=1`: **lab mailboxes only.** With `OSK_NATIVE_CONTROL_FILE` set, the
  dialog mailbox is read only while a native dialog is loading or open, not on every sysutil
  callback check. A command left while no dialog is open is consumed, and rejected as stale, at
  the next dialog's first tick.

Fork [#228](https://github.com/tekulvw/ps3recomp/pull/228) adds one more opt-in switch, also off by
default and not set by mag-recomp. It changes coherent-read SDK sources; their review with the mode
off is in [retail-v2.12-branch.md](retail-v2.12-branch.md#reviewed-inline-coherent-reads).

- `PS3RECOMP_COH_QUIET_LINES=1|2`: with version counters (`PS3RECOMP_COH_VERSIONS=1`, the
  default; without them it logs that it stays off), a marked line that no reservation, watch or
  waiter holds can drop to plain mode, where a naturally aligned PPU load or store of one value
  (1, 2, 4 or 8 bytes) goes straight to memory instead of taking the line. Anything that needs the
  line protocol (a GETLLAR, load-reserve, watch, host section, PUTLLUC, wide write or 16-byte
  load) first moves the line back to protocol mode and waits out every plain store. With `1`
  each plain store is fenced. With `2` promotions issue a process-wide barrier instead
  (`FlushProcessWriteBuffers` on Windows, `membarrier` on Linux); macOS and Linux without
  `membarrier` log that they run mode 1. `PS3RECOMP_COH_STATS=1` adds `quiet_st`, `quiet_ld`,
  `promote`, `promote_wide`, `promote_waits`, `demote`, `plain_lines` and `attach` to its
  `[coh-stats]` line. The specification is the runtime's `docs/COH_QUIET_LINES.md`. It reaches
  only an engine started with it in its own environment (the supervisor clears `PS3RECOMP_`
  variables).

  **Measured and not adopted.** In the [Windows 2.12 A/B](#windows-retail-212-lwmutex-and-usleep-ab)
  above, mode 1 cost 4.9% in Training (105.0 to 99.8 fps) and about 18% in 256-bot Domination
  (Canal 66.7 to 55.0, Baku 61.6 to 50.2); mode 2 was neutral (Training 105.3, +0.3%; Canal 66.5
  and Unalaska 73.2, -0.2% and -0.3%). `PS3RECOMP_COH_STATS=1` Domination runs show why: only 1.8%
  of marked-line stores and 13% of marked-line loads went plain, with about 9.3k lines plain at a
  time and about 40 promotions and 40 demotions a second. The marked lines MAG reads and writes most
  really are held by a reservation, watch or waiter, so they stay in protocol mode, and quiet lines
  cannot speed this game up. mag-recomp does not set the switch.

Fork [#229](https://github.com/tekulvw/ps3recomp/pull/229) adds no runtime switch. It adds two
opt-in SPU lifter options, `--byte-idioms` (a `shufb` whose control is an insertion mask from
`cbd`/`chd`/`cwd`/`cdd` or their x forms is lifted as that insertion, and `rotqby`/`shlqby` by a
register as one table permute) and `--inline-machstat` (with `--inline-channels`, `rdch
SPU_RdMachStat` is read in the lifted code while `PS3RECOMP_SPU_CHANNEL_INLINE=1`, the default
above, with no runtime call). Retail 2.12 builds select them with the `byte-idioms` and
`inline-machstat` tokens of `MAG_V212_SPU_LIFT` (installer) or `v212_spu_prepare.py
--lift-options`; the default `v1,const-indirect` selects neither, so mag-recomp sets none of them
([retail-v2.12-branch.md](retail-v2.12-branch.md#spu-lift-options)). Fork
[#230](https://github.com/tekulvw/ps3recomp/pull/230) adds no runtime switch either: its opt-in
lifter option `--lean-calls` (token `lean-calls`, with `promote-regs`) stores and re-reads around a
direct call only the registers the callee can touch; the default does not select it.

The runtime's own description of these switches is in its `docs/GCM_SEMAPHORE_ACQUIRE.md`,
`docs/SPURS_NATIVE_WWSJM.md`, `docs/audio-pacing.md` and `docs/SPURS_JOB_LATENCY.md`.

The MAG-owned game controls adapter (keyboard and mouse play with mouse aim,
[native-controls.md](native-controls.md)) is built into the engine of installer player builds on
all three hosts for retail v1.0 and the explicit experimental 2.12 target. The installer
passes `-DMAG_GAME_CONTROLS=ON -DMAG_INPUT_RUST=ON` with a pinned Rust toolchain.
On macOS both recipes also pass these options to the launcher, which builds the Rust input
library and controls catalog for setup and [records them in its receipt](native-controls.md#10-building).
Gameplay hooks stay in the engine. The installer sets no runtime switch. `MAG_GAME_CONTROLS=0`
in the installer's environment builds without the adapter. At run time it disables the adapter in
the engine and hides the Controls page in the macOS launcher. macOS 2.12 controls still need
live verification. The 2.12 recipe uses its own source-bound hook stage and coherent-read profile, and retains
experimental/unverified receipts ([recipe](retail-v2.12-branch.md#experimental-installer-engine-recipe)).
The installer's lab-only 2.12 render adapter option (`v212_render_adapter_lab`,
[Lab build](render-frontend/retail-v2.12.md#lab-build)) passes `-DMAG_V212_RENDER_ADAPTER_LAB=ON` and the
frontend and adapter options to the engine, never in a release. It sets no runtime switch: on Windows
the frontend reuses the `PS3RECOMP_VULKAN_INCLUDE_DIR` the Vulkan build already passes.
With the adapter, on v1.0 and on retail
2.12, keyboard and mouse players see their keys in the game's button prompts (native-controls.md, section 12);
`MAG_GAME_PROMPTS=0` in the engine's environment keeps the game's PlayStation icons, as text placeholders, as the menu icon pictures the prompts replace through the runtime's texture override hook (section 12.5) and as the shapes the movies draw (section 12.7). That feature
sets no runtime switch either.

## The frame clock's own switch

`MAG_REPEAT_PRESENTS` is mag-recomp's own variable, not a runtime switch, so it has no table row and
the check does not cover it. It is listed here because it changes frame pacing.

- **Unset (the default):** `frame_clock()` in `src/main.cpp` presents each guest flip once.
- **`MAG_REPEAT_PRESENTS=1`:** restores the earlier behaviour. A flip executed on the clock's outer
  pass was presented there and again on the next tick, because the outer pass did not consume the
  flip's receipt (`src/frame_present_policy.h`). Under vsync each repeat used a display refresh and
  could hold the FIFO walker for one.
- **Fps figures:** with repeats, every count of presents (`[mag] guest frame presented`, `display=`
  and `guest=` in `[RSX FPS]`) is higher than the number of new pictures. In both modes, `guest_flips=`
  (Vulkan) and the session summary (from `schema_version` 2) count new pictures; compare the modes
  on those only.
- **Not measured in the game yet.** The change is backed by the synthetic frame clock test
  (`tests/test_frame_clock_present_once.py`) until an A/B is recorded here.

Packaged players start the game without inherited `MAG_` variables, so launch `MagRecomp` directly
to set it.

## Packaged players and launchers

The supervisors in `installer/mag_installer/native_package*.py` set these for both the launcher
and the engine. `tools/boot.py` and `tools/handoff.py` set the same ones for diagnostic runs.

| Switch | Kind | Value | Platforms | Set in | Why | Opt out |
|---|---|---|---|---|---|---|
| `PS3RECOMP_SAIL_TIMED_THX` | env | `1` | builds with the movie decoder | `installer/mag_installer/native_package.py`, `tools/boot.py`, `tools/v212_boot_probe.py` | Timed Sail pictures. With the decoder but without the three movie switches each movie opens and closes at once and the game waits after the legal screen (#104, #131). The headless 2.12 probe sets all three only with explicit `--movies`, `--image mage_g` and a verified `movie_playback=true` build receipt. | none in players; omit `--movies` in the 2.12 probe |
| `PS3RECOMP_SAIL_ATRAC_AUDIO` | env | `1` | builds with the movie decoder | `installer/mag_installer/native_package.py`, `tools/boot.py`, `tools/v212_boot_probe.py` | Movie ATRAC audio (#104, #131). The 2.12 probe requires the same explicit qualified movie mode and retains its muted headless environment. | as above |
| `PS3RECOMP_GCM_CHECKED_REF` | env | `1` | builds with the movie decoder | `installer/mag_installer/native_package.py`, `tools/boot.py`, `tools/v212_boot_probe.py` | Checked GCM references, which timed playback needs before it opens a movie (#104, #131). Enabled with the other two movie switches only in the qualified 2.12 probe movie mode. | as above |
| `PS3_VFS_ROOT` | env | the game files (`game` in the MAG folder); on macOS, with a server chosen, the per-launch server view | all | `installer/mag_installer/native_package.py`, `installer/mag_installer/native_package_linux.py`, `installer/mag_installer/native_package_windows.py`, `src/player_settings_portable.cpp`, `src/player_settings_runtime.mm`, `tools/boot.py`, `tools/handoff.py`, `tools/v212_boot_probe.py`, `tools/v212_player_environment.py` | Where the runtime finds `PS3_GAME`. On macOS v1.0, with a server chosen, the player settings point it at a private per-launch view with the server's address (#11, #125); Windows and Linux keep the game files and use `PS3_VFS_OVERLAY`, and every 2.12 build keeps them and uses `PS3_HDD0_OVERLAY`. | required |
| `PS3_HDD0_ROOT` | env | explicit installed HDD root for experimental 2.12 handoff and bootstrap; packaged `game/dev_hdd0` | 2.12 | `tools/handoff.py`, `tools/v212_boot_probe.py`, `installer/mag_installer/native_package.py`, `installer/mag_installer/native_package_linux.py`, `installer/mag_installer/native_package_windows.py`, `tools/v212_player_environment.py` | Keeps the verified updated HDD engine and data separate from the original disc root. The 2.12 package sets `PS3_VFS_ROOT` to `game/disc`. | required for 2.12 |
| `PS3_HDD1_ROOT` | env | `home/hdd1` in the MAG folder | 2.12 players | `installer/mag_installer/native_package.py`, `installer/mag_installer/native_package_linux.py`, `installer/mag_installer/native_package_windows.py` | Writable system-cache mount shared by the 2.12 launcher and engine. Keeps `/dev_hdd1/cache` files off the read-only 2.12 disc folder and preserves them across restarts. v1.0 players do not set it and keep the runtime's default (`cache` under `PS3_VFS_ROOT`): the evidence for the mount was gathered only for 2.12, and a v1.0 change of cache location needs its own A/B. | required for 2.12; not set for v1.0 |
| `PS3_VFS_OVERLAY` | env | `home/player/server/overlay` in the MAG folder, only with a server chosen | Windows, Linux | `src/player_settings_portable.cpp` | The runtime reads private v1 disc and installed settings archives (the current server and ticket profile) from this folder instead of the game files, so the MAG folder holds the game data once and zips at about the game's size (docs/player-settings.md). The launch hook clears it for offline play. | choose no server (offline); the game then reads every file from `PS3_VFS_ROOT` |
| `PS3_HDD0_OVERLAY` | env | `home/player/server-v212/overlay` (macOS: `server-v212/overlay` in the launch's private settings folder), only with a server chosen | 2.12 | `src/player_settings_portable.cpp`, `src/player_settings_runtime.mm` | Replaces the authoritative installed TPPS settings archive while preserving the original HDD files. Requires the reviewed SDK HDD file-overlay capability. The launch hook clears it for offline play. On macOS 2.12 the player settings make it as on Windows and Linux; `PS3_VFS_ROOT` then stays the game files. | choose no server (offline) |
| `PS3_GAMEDATA_ROOT` | env | `home/gamedata` in the MAG folder | all players | `installer/mag_installer/native_package.py`, `installer/mag_installer/native_package_linux.py`, `installer/mag_installer/native_package_windows.py`, `tools/v212_player_environment.py` | Saves and trophies live in the installation, not the launch's log folder, so progress survives every launch. | required |
| `PS3RECOMP_AUDIO_DUMMY_CLOCK` | env | `1` | owned Mac player-baseline labs | `tools/v212_player_environment.py` | With the required SDL dummy driver, use the existing48kHz guest clock without dummy-device queue feedback or submissions. Guest mixing and notifications continue. This is a declared lab audio condition; normal real-device playback is unchanged. | required with dummy lab audio |
| `PS3_BOOT_PATH` | env | `/dev_bdvd/PS3_GAME/USRDIR/EBOOT.BIN` (v1 launcher), `/dev_bdvd/PS3_GAME/USRDIR/bin/mage_g.self` (v1 engine); `/dev_hdd0/game/BCUS98110/USRDIR/EBOOT.BIN` or `/dev_hdd0/game/BCUS98110/USRDIR/bin/mage_g.self` for 2.12 | all | `installer/mag_installer/native_package.py`, `installer/mag_installer/native_package_linux.py`, `installer/mag_installer/native_package_windows.py`, `tools/boot.py`, `tools/handoff.py`, `tools/v212_boot_probe.py`, `tools/v212_player_environment.py` | The guest path the title sees for its own image; the engine stage is started after the launcher hands off. | required |
| `PS3RECOMP_HTTP_CAPTURE_ONLY` | env | `1` in both connected phases by default; `0` only in an explicitly qualified local-news engine | all | `tools/v212_connected_harness.py` | Source-qualified capture mode logs bounded route metadata and exits85 before DNS/connect. Capture1 wins over the local policy. The launcher always retains capture1; engine opt-in requires new owner GO and prepared news receipts. | no opt out except the qualified `--local-news-http` engine mode |
| `PS3RECOMP_HTTP_LOCAL_ONLY` | env | `1` only for the qualified local-news engine | all | `tools/v212_connected_harness.py` | SDK source-bound single-route HTTP guard; rejects other requests before DNS/socket. Default absent. | omit `--local-news-http` |
| `PS3RECOMP_HTTP_LOCAL_METHOD` | env | `GET` | all | `tools/v212_connected_harness.py` | Exact method from the new owner route; no request body. | omit `--local-news-http` |
| `PS3RECOMP_HTTP_LOCAL_HOST` | env | owner-approved canonical RFC1918 or loopback IPv4 literal | all | `tools/v212_connected_harness.py` | Must match prepared NewsURL; numeric-only transport, no DNS. | omit `--local-news-http` |
| `PS3RECOMP_HTTP_LOCAL_PORT` | env | canonical decimal owner-approved port | all | `tools/v212_connected_harness.py` | Exact local news port, matched against preparation proof. | omit `--local-news-http` |
| `PS3RECOMP_HTTP_LOCAL_PATH` | env | prepared prefix plus `/index.xml` | all | `tools/v212_connected_harness.py` | Exact owner-approved path, no query/fragment; redirects do not expand scope. | omit `--local-news-http` |
| `PS3_HLE_UNRESOLVED` | env | `halt` | all | `installer/mag_installer/native_package.py`, `installer/mag_installer/native_package_linux.py`, `installer/mag_installer/native_package_windows.py`, `tools/boot.py`, `tools/v212_boot_probe.py`, `tools/v212_player_environment.py` | An unimplemented firmware import stops the game with its NID logged (exit 88) instead of carrying on with a made-up result. | none in players |
| `PS3_SYSCALL_UNRESOLVED` | env | `halt` | all | `installer/mag_installer/native_package.py`, `installer/mag_installer/native_package_linux.py`, `installer/mag_installer/native_package_windows.py`, `tools/boot.py`, `tools/v212_boot_probe.py`, `tools/v212_player_environment.py` | The same for an unimplemented system call. | none in players |

## Player settings

The settings window and settings file (all platforms) turn into these at launch;
see [player-settings.md](player-settings.md).

| Switch | Kind | Value | Platforms | Set in | Why | Opt out |
|---|---|---|---|---|---|---|
| `PS3_NP_ONLINE_ID` | env | the player name | all | `src/player_settings_portable.cpp`, `src/player_settings_runtime.mm`, `tools/boot.py` | The runtime's online ID: the server signs players in by this name (#125). | leave the player name empty |
| `PS3RECOMP_OSK_INITIAL_TEXT` | env | the player name | all | `src/player_settings_portable.cpp`, `src/player_settings_runtime.mm`, `tools/boot.py`, `tools/v212_connected_harness.py`, `tools/v212_interactive_harness.py` | The sign-in keyboard opens with the name typed in, so the player only confirms it (#125). | leave the player name empty |
| `PS3_NET_ONLINE` | env | `1` | all | `src/player_sign_in.h`, `src/player_settings_runtime.mm`, `tools/boot.py`, `tools/v212_boot_probe.py`, `tools/v212_connected_probe.py`, `tools/v212_player_environment.py` | The network reports a live connection, so the title takes its online path; set only when the server overlay is ready, otherwise the game plays offline (#11, #125). The offline 2.12 probe requires `--loopback-sockets`, verified loopback settings and owned non-serving port reservations. The separate connected launcher probe requires an owner readiness receipt for the isolated auth-only 2.12 server, matching literal settings and a disposable account. | choose no server; omit `--loopback-sockets` for the offline probe |
| `PS3RECOMP_NP_LOCAL_TICKET` | env | `1` | all | `src/player_sign_in.h`, `src/player_settings_runtime.mm`, `tools/boot.py` | Only on a server with a ticket: the opt-in `ticket_file` setting, or a ticket fetched for the phase from a linked portal account ([player-settings.md](player-settings.md#account-link)), and for a `tools/boot.py` network profile that asks for it (`local_np_ticket`, or a `portal` block). The runtime's local NP ticket provider answers the game's own ticket request, so the game signs in with a ticket instead of the no-ticket profile's name. Without a ticket the players never set it. | leave `ticket_file` empty and do not link (`MAG --unlink`) |
| `PS3RECOMP_NP_TICKET_FILE` | env | the `ticket_file` setting, or the fetched ticket | all | `src/player_sign_in.h`, `src/player_settings_runtime.mm`, `tools/boot.py` | Only on a server with a ticket: the `ticket_file` setting, or the linked account's `portal-ticket.bin`, which the supervisor (macOS: the game) fetches for the server before each phase, or the run's `portal-ticket.bin` that `tools/boot.py` fetches for a network profile with a `portal` block. The local NP ticket provider returns that file's exact bytes (1 to 4096), read at each ticket request. A missing, empty or oversized file fails the sign-in visibly instead of falling back to the name (fork #153). | leave `ticket_file` empty and do not link (`MAG --unlink`) |
| `PS3RECOMP_NP_TICKET_REFILL` | env | `1` | all | `installer/mag_installer/native_package_linux.py`, `installer/mag_installer/native_package_windows.py`, `src/player_settings_runtime.mm` | Only with a ticket fetched from a linked portal account, never with a `ticket_file` setting. Each sign-in takes the ticket file once (the runtime renames it aside, reads and deletes it) and the next one, a reconnect or a return to the lobby, waits for the supervisor (macOS: the game) to fill the file again from its own thread: with the same ticket while it can be reused, otherwise with a new one (docs/player-settings.md, "Every later sign-in"); it is replaced before it expires, and removed if it expires unreplaced. Without it a reconnect presented the launch's ticket again, and the server refused it as expired (fork #163). | none in players; unlink (`MAG --unlink`) to sign in by name |
| `PS3RECOMP_VK_FULLSCREEN` | env | `1` when the display mode is borderless | Windows, Linux | `src/player_settings_portable.cpp` | The Vulkan game window opens borderless at the desktop size: the settings window's Display mode, `display_mode` in the settings file. | choose Windowed (the default) |
| `PS3_AA` | env | the anti-aliasing setting (`fxaa` or off) | macOS | `src/player_settings_runtime.mm` | FXAA on the display buffer; only the Metal backend reads it (#11). | the setting |

MAG handles `MAG_EDGE_SMOOTHING=0` itself. Only a retail 2.12 engine launch with
**Edge smoothing** set to **Off** in the launch snapshot sets it. The engine does the same
whenever `MAG_PLAYER_RENDER_SCALE` is above 100, from the settings or set by hand, because
the smoothing jobs work on a 1280x720 copy of the picture and would undo a higher resolution
([player settings](player-settings.md#graphics)); it logs that reason. Only an explicit
`MAG_EDGE_SMOOTHING=1` keeps smoothing on above 100%, for comparisons without a settings
file: the log then says that the world stays at 1280x720. At 100%, 1 changes nothing. With a
settings file the launch replaces the variable, so players never run that combination.
`src/mag_edge_smoothing.h` holds the whole decision. After the image
loads and before guest execution, the engine checks that the single byte at
`0x01620300` is in range and equals 1. Only then does it write 0 so the game
takes its own path without smoothing jobs. The game reads the byte five times
per picture, including before waiting for jobs, so the engine never changes it
during play. It logs success or the reason it left memory unchanged. With the switch unset (On) at 100%, it never reads the byte.
The launcher and retail v1.0 have no override. Metal's `PS3_AA` is independent.

MAG reads `MAG_VERTICAL_FOV_DEGREES` in the retail 2.12 engine. On all three
platforms, the launcher snapshot supplies 56 through 75 for a wider [field of
view](field-of-view.md). Selecting 86° (55° vertical) clears the variable and leaves the camera
callback uninstalled. The launcher image and retail v1.0 never install it. An
older engine lift without the call site logs an unavailable override.

## Build options

| Switch | Kind | Value | Platforms | Set in | Why | Opt out |
|---|---|---|---|---|---|---|
| `PS3RECOMP_RSX_VULKAN` | CMake | `ON` | Linux; Windows with the managed prefix | `installer/mag_installer/native_recipe.py`, `tools/check_render_adapter_lab_link.py` | Linux and Windows players present through the runtime's Vulkan backend (#128 for Windows). The 2.12 render adapter lab link check (CI) sets it, with any include directory, to compile the adapter against the Vulkan runtime's consumer definitions; it configures the runtime but never builds it. | omit it: Windows then builds D3D12 |
| `PS3RECOMP_VULKAN_INCLUDE_DIR` | CMake | the managed prefix's `include` | Windows | `installer/mag_installer/native_recipe.py`, `tools/check_render_adapter_lab_link.py` | Vulkan-Headers come from the managed prefix; the loader comes from the GPU driver (#128). | needed with the Vulkan backend |
| `PS3RECOMP_SAIL_FFMPEG` | CMake | `ON`; `OFF` for the 2.12 launcher | all (Windows when FFmpeg is configured) | `installer/mag_installer/native_recipe.py`, `installer/mag_installer/native_v212.py` | Links the movie decoder; the receipt records it and the movie switches above follow (#104). The 2.12 engine requires its source-qualified movie lift; its launcher disables the decoder. | omit it: no movies, and no movie switches |
| `PS3RECOMP_FFMPEG_RUNTIME` | CMake | `ON` | Linux; Windows with FFmpeg | `installer/mag_installer/native_recipe.py` | Loads FFmpeg at run time instead of linking it. | omit it |
| `PS3RECOMP_FFMPEG_INCLUDE_DIR` | CMake | the FFmpeg headers | all with FFmpeg | `installer/mag_installer/native_recipe.py` | The pinned FFmpeg's headers. | with `PS3RECOMP_SAIL_FFMPEG` |
| `PS3RECOMP_FFMPEG_AVCODEC_LIBRARY` | CMake | the FFmpeg library | all with FFmpeg | `installer/mag_installer/native_recipe.py` | The pinned FFmpeg libraries, not whatever the system has. | with `PS3RECOMP_SAIL_FFMPEG` |
| `PS3RECOMP_FFMPEG_AVFORMAT_LIBRARY` | CMake | the FFmpeg library | all with FFmpeg | `installer/mag_installer/native_recipe.py` | As above. | with `PS3RECOMP_SAIL_FFMPEG` |
| `PS3RECOMP_FFMPEG_AVUTIL_LIBRARY` | CMake | the FFmpeg library | all with FFmpeg | `installer/mag_installer/native_recipe.py` | As above. | with `PS3RECOMP_SAIL_FFMPEG` |
| `PS3RECOMP_FFMPEG_SWSCALE_LIBRARY` | CMake | the FFmpeg library | all with FFmpeg | `installer/mag_installer/native_recipe.py` | As above. | with `PS3RECOMP_SAIL_FFMPEG` |
| `PS3RECOMP_PAD_USE_SDL2` | CMake | `ON` (`OFF` from an installer build configuration without SDL2) | Windows | `cmake/MagRuntimeOptions.cmake`, `installer/mag_installer/native_recipe.py` | cellPad reads controllers through SDL2's GameController API, as on Linux and macOS, instead of XInput, which sees only Xbox-class pads: a DualSense or DualShock 4 was ignored unless Steam Input or DS4Windows wrapped it. SDL also reads XInput pads, gives PlayStation pads their rumble, and keeps each controller on one port across hot-plugs. The installer passes the pinned official SDL2 package (`SDL2_DIR`) and packages `SDL2.dll`. A controller counts only while the game window is in front; `SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS=1` lifts that. `src/mag_runtime_defaults.h` also sets SDL's own `SDL_JOYSTICK_THREAD=1` on Windows. SDL then watches for controllers on its own thread, which reads the message window its Raw Input controller driver registers. Left unread on a guest thread, that window stopped the game window's keyboard and mouse Raw Input whenever a controller such as a DualSense was attached (`SDL_JOYSTICK_THREAD=0` restores the old behaviour; docs/native-controls.md, 8.1). Not a performance switch, so no A/B. | `-DPS3RECOMP_PAD_USE_SDL2=OFF` (XInput) |
| `PS3RECOMP_SPU_DECODE_CACHE_HEAP` | CMake | `ON` | Linux | `cmake/MagLinuxRuntime.cmake` | glibc carves static TLS out of each thread's stack. The 2 MiB thread-local SPU decode cache made SPURS workers with 1 MiB stacks fail to start, so the launcher could not decompress its archive; the cache is allocated per thread on first use instead (#134). | `-DPS3RECOMP_SPU_DECODE_CACHE_HEAP=OFF` |
| `PS3RECOMP_VM_FAST_ACCESSORS` | CMake | `ON` | Windows, macOS; Linux with retail 2.12 | `cmake/MagRuntimeOptions.cmake` | PPU guest loads and stores that need no probe, coherence or MMIO work take a plain big-endian path; side-effect addresses and coherence-marked lines keep the full path. Training guest fps, three interleaved rounds each: Windows +3.6% (44.29 to 45.91; main PPU thread running time 6.15 to 4.70 ms per frame), macOS +5.2% (76.90 to 80.94). Linux, retail 2.12, 256-bot Interdiction, two runs each way: +2.1% (33.51 and 33.64 off, 34.38 and 34.15 on; main thread about 2.5 ms less CPU per picture). Off for retail v1.0 on Linux: it cut main-thread CPU about 30% there but guest fps fell 3.8% over six rounds. | `-DPS3RECOMP_VM_FAST_ACCESSORS=OFF` |
| `SPU_FLOAT_X86_RZ` | define | `1` | x86-64 (takes effect only on AVX-512 builds) | `cmake/MagRuntimeOptions.cmake` | SPU single-precision add, subtract, multiply and fused ops run as one native AVX-512 instruction with embedded round-toward-zero instead of the exact double-precision emulation; extended-range operands and possible overflows take the exact path, and results are bit-identical (447M-lane exhaustive test plus mutants on AVX-512 hardware). Builds without AVX-512 (x86-64-v3) keep the exact forms. Training guest fps: Windows +1.5% (45.75 to 46.44), Linux +0.8% (40.99 to 41.30), three interleaved rounds each; the float-heavy job image's CPU fell 21% on Windows. | remove the definition |
| `SPU_USE_DISPATCH_MT` | define | defined | all | `CMakeLists.txt` | The lifted SPU sources and `spu_dispatch_mt.c` take the musttail indirect-branch path. It must be built by clang in this project, or the tail call becomes a plain call and a guest loop walks the thread stack off its guard page. | none |

## Developer tools

Diagnostic switches that `tools/` sets for its own runs. Packaged players never set them.

| Switch | Kind | Value | Platforms | Set in | Why | Opt out |
|---|---|---|---|---|---|---|
| `PPU_WWATCH` | env | `01768914` or `0` | bounded2.12 harnesses | `tools/v212_interactive_harness.py`, `tools/v212_connected_harness.py` | Explicit connected `--ppu-store-fallback` selects only engine `PPU_WWATCH=0`, requiring exact SDK source qualification within180s/8MiB, without a watched address or target logs. Default remains unchanged. Offline `--trace-renderer-gate-writes` observes the fixed dependency word. The exclusive `--renderer-gate-control ppu-slow` sets `0`: presence selects the fallback path while numericEA0 disables the window/logs. Both require exact SDK source capabilities and can perturb timing; neither page-protects memory. Plain store reports precede validation/commit; normal conditional reports follow success. | omit writer mode and both control variants |
| `PPU_WWATCH_LEN` | env | `32` | bounded offline2.12 harness | `tools/v212_interactive_harness.py` | Fixed PPU watched span `0x01768910..0x01768930`, matching store starting addresses. | omit `--trace-renderer-gate-writes` |
| `PPU_WWATCH_MAX` | env | `2048` | bounded offline2.12 harness | `tools/v212_interactive_harness.py` | Finite guest-store print cap. Separate HLE inline reports retain their own cap64 and omit guest PC/LR. | omit `--trace-renderer-gate-writes` |
| `PS3RECOMP_SPU_LINE_WATCH` | env | `01768914:0:20` | bounded offline2.12 harness | `tools/v212_interactive_harness.py` | Full writer mode or exclusive `--renderer-gate-control spu-only`, with PPU_WWATCH absent for the latter. Fixed word/20-second window from the first atomic-watch helper invocation, cap400,000. Records committed atomic lines after lock release; the printed word may race and contextPC need not be the exact instruction. | omit writer mode and both control variants |
| `PS3RECOMP_SPU_PUT_WATCH` | env | `01768914` | bounded offline2.12 harness | `tools/v212_interactive_harness.py` | Full writer mode or exclusive SPU-only control. Existing ordinary/list PUT and SDCRZ attempt reports, cap20,000, before validation/commit. Four-byte proposed views and short-transfer coverage have limits; reports do not prove committed writes. | omit writer mode and both control variants |
| `PS3RECOMP_SPURS_DISPATCH_DIAG` | env | `10:1` | bounded offline2.12 harness | `tools/v212_interactive_harness.py` | Explicit `--trace-spurs-dispatch` selects one second of existing SDK admission/dispatch/return diagnostics, starting ten seconds after the first SDK kernel pass. The exact source capability is required; the SDK400,000-line cap and owned8MiB log cap both remain. It does not select scheduler behavior flags. | omit `--trace-spurs-dispatch` |
| `PS3_HLE_TRACE` | env | `1` | all | `tools/boot.py` | Firmware import trace in diagnostic boots. | none |
| `PS3_SCTRACE` | env | `1` or `fail` | all | `tools/boot.py` | System call trace: every call, or only failures. | `--syscall-trace` |
| `PS3_NET_TRACE` | env | `1` | all | `tools/boot.py`, `tools/v212_connected_probe.py` | Socket trace when a network profile uses host sockets. The bounded connected 2.12 launcher probe retains its trace in the fresh private output directory after validating the owner readiness receipt. | none |
| `PS3_MUTE` | env | `1` | WASAPI reads it on Windows; set in all 2.12 probe environments and by Windows player `--mute` | `tools/v212_boot_probe.py`, `installer/mag_installer/native_package_windows.py` | Requests silent device submission without disabling the guest audio path. The SDL backend used by the headless probe is independently silenced through its dummy audio driver. | omit Windows `--mute`; fixed for the bounded probe |
| `PS3_NETCTL_IPV4_OVERRIDE` | env | `127.0.0.1` | bounded 2.12 loopback probes | `tools/v212_boot_probe.py` | With `--loopback-sockets`, cellNetCtl reports the explicit validated loopback IPv4 address. It does not select a live server or relax the archive/endpoint proof. | omit `--loopback-sockets` |
| `PS3RECOMP_METAL_FRAME_DUMP` | env | a file in the run’s output folder; `frame.ppm` for bounded 2.12 probes | macOS | `tools/boot.py`, `tools/handoff.py`, `tools/v212_boot_probe.py` | The diagnostic surface readback stays in the ignored owned output directory. It is visual evidence, not a frame-rate measurement. | none |
| `PS3RECOMP_METAL_FRAME_DUMP_FIRST_NONBLACK` | env | `1` for first-nonblack capture; `0` for `--latest-frame` in bounded 2.12 probes | macOS | `tools/boot.py`, `tools/v212_boot_probe.py`, `tools/v212_connected_harness.py` | The probe defaults to the SDK’s one-shot first-nonblack capture. `--latest-frame` instead overwrites the same owned `frame.ppm` every 120 SDK capture calls, retaining a later periodic diagnostic frame; capture-call counts are not FPS. | `tools/boot.py --first-nonblack`; the 2.12 probe uses `--latest-frame` for periodic capture |
| `PS3RECOMP_METAL_HEADLESS` | env | `1` | macOS | `tools/boot.py`, `tools/v212_boot_probe.py` | Runs without a window; the bounded 2.12 probe always selects headless mode. | `tools/boot.py --visible`; no visible-mode option in the 2.12 probe |
| `PS3RECOMP_VK_DEVICE` | env | the selected GPU index | Linux, Windows | `tools/check_render_frontend_native.py`, `tools/check_render_frontend_sdk.py` | The GPU checks pick a device. | `--gpu-index` |

## Retail 2.12 render adapter lab

Set only by a lab build (`MAG_V212_RENDER_ADAPTER_LAB=ON` with
`MAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN=ON`, the Main cutover's arms B and C) and only when the run
selects the cutover (`MAG_RENDER_MAIN_CUTOVER=1`). Player builds, other lab builds and lab runs
without the cutover never set it ([render-frontend/retail-v2.12.md](render-frontend/retail-v2.12.md#main-submission-lab-arm)).
They do not set mag-recomp's own `MAG_RENDER_VULKAN_RESERVED_COMMIT`: on Vulkan a held queue position
holds the runtime's original submissions until the ring watch reports, which deadlocked a present
in a lab run. An empty Main takes no position. A packet commit on Vulkan needs an explicit switch;
the lab uses mag-recomp's `MAG_RENDER_MAIN_ARRIVAL_COMMIT=1`, which nothing sets. With it, the host
bridge (`src/mag_render_host_bridge.cpp`) requests the `runtime-v212` pin's version-2 Vulkan queue
order (`rsx_vulkan_backend_queue_order_v2`, an API call, not an environment switch) with
`hold_timeout_ms` 250. That turns on, for the process, the runtime's hold deadline and its ring-watch
observer, as `PS3RECOMP_VK_ORDER_HOLD_TIMEOUT_MS=250` would turn on the deadline alone; the call wins
over that variable. Without the switch neither is requested
([render-frontend/design/main-cutover.md](render-frontend/design/main-cutover.md#the-queue-position-on-vulkan-held-from-the-arrival)).

| Switch | Kind | Value | Platforms | Set in | Why | Opt out |
|---|---|---|---|---|---|---|
| `PS3RECOMP_RSX_NATIVE_OWNER` | env | `1` | all; retail 2.12 lab builds with the owned Main path and `MAG_RENDER_MAIN_CUTOVER=1` only | `src/render_adapter/mag_render_main_submission.cpp` | The owned Main path borrows the runtime's native owner (`libs/video/rsx_native_owner.h`), which the runtime enables only with this switch, read once at backend initialization. Without it every owner create fails (`BorrowOwnerFailed`, detail -2) and nothing is owned. Set before `main()`, only when absent. Enabling the owner adds the runtime's owner gate around its own encoding, so arm B and C timings include it. | `PS3RECOMP_RSX_NATIVE_OWNER=0` (the owned path then refuses every create and runs the original submits) |

## Set but not read by the pinned runtime

| Switch | Kind | Value | Platforms | Set in | Why | Opt out |
|---|---|---|---|---|---|---|
| `PS3RECOMP_STRICT_HLE` | env | `1` | all | `tools/probe_edge_queue.py` | The edge-queue probe asks for strict HLE. The pinned runtime no longer reads this name; strict handling comes from `PS3_HLE_UNRESOLVED` and `PS3_SYSCALL_UNRESOLVED`. | no effect |

## Owned 2.12 controller harness

The explicit interactive harness uses the SDK's optional D1 channel from
[SDK PR195](https://github.com/tekulvw/ps3recomp/pull/195), together with the normal
AppKit launch lifecycle from [SDK PR194](https://github.com/tekulvw/ps3recomp/pull/194).
It does not change the ordinary player input defaults or the pinned v1 runtime.
These `PAD_` and `OSK_` names are outside the switch checker's prefix inventory:

- `PAD_FILE_PROTOCOL=D1` selects the owned digital protocol.
- `PAD_FILE_REQUIRE_FOCUS=1` and the fresh `PAD_FILE_ANALOG_NONCE` bind input to the
  same process, native game window and focus generation. A locked or inactive
  session pauses this mode; it has no lock override.
- `PAD_FILE` names the fresh private command mailbox. Its `.state` and `.ack`
  companions describe focus/OSK state, actual guest delivery and neutral release.
- `PAD_NO_KEYBOARD=1` keeps desktop keys out of this owned virtual controller.
- `OSK_NATIVE_CONTROL_FILE` names the current native dialog's confirmation mailbox.
  Confirmation requires the current token and focused owned sheet; controller
  input remains paused while the dialog is active.

The already-authorized run supervisor owns process checks and cleanup. Routine
status, button and dialog requests use bounded local request/reply files rather
than desktop event injection. Raw commands, focus observations and game captures
remain in the ignored run directory.

## Runtime defaults mag-recomp relies on

Switches mag-recomp leaves at the runtime's default and depends on. The check fails if one of them
starts being set here; move its row up when that happens.

| Switch | Kind | Runtime default | Platforms | Why mag-recomp relies on it | Opt out |
|---|---|---|---|---|---|
| `PS3RECOMP_NATIVE_OSK_SDL` | CMake | `ON` | Linux | The SDL2 text-entry dialog for the native on-screen keyboard: players sign in without automation (runtime pin of #128 and #134). | `-DPS3RECOMP_NATIVE_OSK_SDL=OFF` |
| `PS3RECOMP_PAD_SDL_KEYBOARD` | CMake | `ON` | Linux | The game window's keyboard drives controller port 0, alongside any connected controller (README, "For players"). The controls adapter's SDL keyboard/mouse capture (on in player builds) runs from that keyboard's per-pump sample, so `MAG_GAME_CONTROLS` refuses to configure with it off (`cmake/MagControls.cmake`). | `PAD_NO_KEYBOARD=1` at run time, or `-DPS3RECOMP_PAD_SDL_KEYBOARD=OFF` |
| `PS3RECOMP_NATIVE_OSK_WINDOWS` | CMake | `ON` | Windows | Native Windows text input for the on-screen keyboard. The controls adapter's Win32 keyboard/mouse capture (on in player builds) runs from the window pump calls this host shares, so `MAG_GAME_CONTROLS` refuses to configure with it off (`cmake/MagControls.cmake`). | `-DPS3RECOMP_NATIVE_OSK_WINDOWS=OFF` |
| `PS3RECOMP_SPURS_STORE_WAKE` | env | `1` | all | A store to a SPURS instance's request line wakes the scheduler at once instead of on its next 1 ms pass. Synthetically, a PPU store reaches the policy module start in about 10 µs instead of about 1 ms at the median under both coherence schemes (fork #81). | `0` |
| `PS3RECOMP_SPU_SMC_TRACE` | env | `1` | all | The SPU micro-interpreter replays decoded runs while their words are unchanged. On Linux Training it took 6 decodes in 6.5 million entries, halved the cost per entry (336 to 168 ns) and raised guest fps 2.8% (33.13 against 32.23, three rounds each; fork #85). | `0` |
| `PS3RECOMP_VK_ACQUIRE_BOUND_MS` | env | `100` | Linux, Windows | The Vulkan presenter leaves the window out while it is minimized or hidden or the display is off, bounds its swapchain waits at 100 ms, and paces skipped frames at 60 Hz. With the display asleep, an unbounded wait slowed the Windows launcher to about 4 fps and its login timed out; with the window visible it measured no fps change (fork #104). | `0` |
| `PS3RECOMP_VK_WAYLAND_GUARD` | env | `1` | Linux with Wayland; retail 2.12 builds only (the v1.0 `runtime` pin does not have it) | A window that is completely covered gets no frame callbacks from the compositor, and `vkQueuePresentKHR` blocks. FIFO presents therefore run on a queue and thread of their own; after the first timeout flips continue offscreen at up to 60 Hz until a present finishes in time. Without a spare queue the backend uses MAILBOX paced to the display rate (fork [#240](https://github.com/tekulvw/ps3recomp/pull/240)). In retail 2.12 a match went on behind another window for 30, 60 and 180 s; with `0` it was lost after 60 s. New pictures per second in two 8-minute runs each: 34.78 and 34.86 with it, 34.52 and 34.03 without. The path without a spare queue has not run in the game. | `0`; `PS3RECOMP_VK_ACQUIRE_BOUND_MS=0` turns it off too |
| `PS3RECOMP_METAL_DRAWABLE_BOUND_MS` | env | `100` | macOS | The Metal presenter leaves the window out while it is occluded or minimized, skips the window after a `nextDrawable` call slower than 100 ms (probing every 2 s), and paces skipped frames at 60 Hz. Verified on macOS: hidden and covered windows kept the game running at a paced rate, and the window came back within about 1 s (fork #105). | `0` |
| `PS3RECOMP_SPIRV_CACHE_PRELOAD` | env | on whenever `PS3RECOMP_SPIRV_CACHE` is set | Windows Vulkan builds (the only ones where mag-recomp sets `PS3RECOMP_SPIRV_CACHE`) | When the Vulkan backend's guest programs come up, a runtime worker reads every usable file in the SPIR-V shader cache into memory, so the first draws of shaders an earlier session translated no longer read one small file each on the FIFO walker thread (fork #184). It reads and checks each file off that thread, skips and leaves in place any it cannot use, and a draw that comes first reads its file as before; the log says `[RSX spirv] cache preload: N shaders (K KB) in M ms, S skipped`. Windows A/B (RTX 5090, MAG Training on test, 300 s on foot per run, warm SPIR-V and pipeline caches, two runs each): off, 174 cache files read on the FIFO thread a session and 29-30 ms of program builds, 25-28 ms of them in the Training load frame (438-446 ms); on, 176-178 shaders preloaded in 8.7-8.9 ms on the worker (about 4.8 MB), 0 file reads on the FIFO thread, 12-14 ms of program builds, 15.6 ms in the load frame (440-444 ms; texture uploads are most of it); frames of 50 or 100 ms or more within noise. The point is mainly protection: one earlier Windows load frame spent 348 ms reading 63 cache files (small-file I/O or antivirus), which no longer happens on the FIFO thread; no run in this A/B hit such a spike in either arm. The runtime update that adds it (runtime-2026.11.26-shaderwarm, with fork #185 and #186) changes the translator key, so a player's shader cache is rebuilt once (about 1.8 s of translation in the first load after updating). Linux and macOS do not set the cache, so nothing changes there. | `PS3RECOMP_SPIRV_CACHE_PRELOAD=0` |
| `PS3RECOMP_RSX_TEXTURE_IN_PLACE` | env | `1` | Vulkan builds (Linux, Windows); inert on Metal | The draw engine decodes a texture whose guest bytes changed into the image it already has when the backend accepts it (`texture_reusable`; Vulkan does for an image of the same shape, format and crossbar), instead of creating a new texture and releasing the old one (fork #188). Windows A/B (RTX 5090, MAG hosted Sabotage on test, walking, one lab build with all four texture switches on or off, three interleaved runs each, steady in-match minutes): off, 0.31-0.34 ms per upload call plus 380-560 device allocations, 970-1,400 host staging allocations and 1,360-1,960 frees a minute, 560-830 ms of FIFO-thread time a minute in all; on, 0.018-0.023 ms per upload, no allocations or frees, 6-8 ms a minute. The map-load minute (1,247 uploads) went from 649 ms to 16 ms of uploads; frames of 50 ms or more in match minutes, 17 against 3. fps sits at the 144 cap on that GPU either way. AMD was not measured: the reports' 2.4 ms per upload on an RX 7900 XTX (0.6 on an RTX 5090, same map load) is in the calls this removes. | `0` |
| `PS3RECOMP_VK_TEXTURE_HEAP` | env | `1` | Vulkan builds (Linux, Windows) | Engine textures up to 16 MiB take first-fit ranges of 64 MiB device-local blocks instead of one `vkAllocateMemory` each; a range returns when the image is destroyed, after the GPU is done with it (fork #188). Same A/B as `PS3RECOMP_RSX_TEXTURE_IN_PLACE`; the heap held 9 blocks (576 MiB) for about 1,000 cached textures. | `0` |
| `PS3RECOMP_VK_TEXTURE_STAGE_ARENA` | env | `1` | Vulkan builds (Linux, Windows) | Under batched recording, texture levels up to 4 MiB stage in the batch arena instead of a pooled host buffer each; the 32-entry pool ran dry with 16 batches in flight, so most levels allocated, mapped and later freed a host buffer (fork #188). Same A/B as `PS3RECOMP_RSX_TEXTURE_IN_PLACE`. | `0` |
| `PS3RECOMP_VK_TEXTURE_LEVEL_CHAIN` | env | `1` | Vulkan builds (Linux, Windows) | Back-to-back level and face uploads into one image share one full dependency and image barrier instead of two each (fork #188). Same A/B as `PS3RECOMP_RSX_TEXTURE_IN_PLACE`. | `0` |
| `PS3RECOMP_RSX_TEXTURE_CACHE_ENTRIES` | env | unset (cache sized by the backend's memory budget) | all (Vulkan and Metal report a budget; others keep 1,024) | The draw engine's texture cache keeps at least 1,024 textures and grows up to 4,096 while their decoded size fits a backend budget: a quarter of the largest device-local heap (Vulkan) or of `recommendedMaxWorkingSetSize` (Metal) (fork #189). Windows A/B (RTX 5090, MAG hosted Sabotage on test, walking, three interleaved runs each, steady in-match minutes): 1,024 entries made 2,285-3,352 evictions a run and re-uploaded 33-148 evicted textures with identical bytes (1-4% of uploads); the budget made 0-29 evictions and none. The cached textures took 726-792 MB decoded against 107-120 MB, and the backend's live device-local allocations peaked at 1.15-1.22 GB against 0.77-0.90 GB, with no allocation failures. Frame time did not move measurably after #345's upload changes (about 0.02 ms an upload; fps at the 144 cap either way). `PS3RECOMP_RSX_TEXTURE_CACHE_MB=M` overrides the budget (`0`: no budget, 1,024 entries). | `1024` |
| `PS3RECOMP_RSX_TEXTURE_REWRITE_HASH` | env | `1` | all | A render target a texture reads through guest memory is stored there after every write and was then decoded and uploaded unhashed; the store is now hashed in full and uploaded only when its bytes differ from those last uploaded (fork #190). Windows A/B (RTX 5090, MAG hosted Sabotage on test: walk, 90 s with the options overlay open, walk, 90 s on the command screen; both switches off or on, two interleaved runs each). With the overlay open the engine stores a 2048x1024 target into guest memory every frame and samples it as DEPTH24_D8. Off: 8,677-8,806 uploads of 8 MB (69-70 GB), 21.2-21.7 s of upload time in 95 s (22-23% of the FIFO thread), and 8,382-8,488 host buffer allocations and frees (3.9-4.3 s). On: every one of the 8,578-8,601 stores skipped as unchanged, 27-33 ordinary uploads (4-5 ms), 0-1 allocations. The command screen does not take this path. fps stays at the 144 cap on that GPU; the per-frame readback of the target is unchanged. | `0` |
| `PS3RECOMP_VK_READBACK_REUSE` | env | `1` | Vulkan builds (Linux, Windows) | Vulkan colour and depth readbacks, which wait for their copy, share one kept host buffer instead of allocating and freeing one each (fork #190). Same A/B as `PS3RECOMP_RSX_TEXTURE_REWRITE_HASH`: with the overlay open, 8,382-8,488 host allocations and frees in 95 s off, 0-1 on. | `0` |
| `PS3RECOMP_RSX_DEPTH_SNAPSHOT_CLEARED` | env | `1` | Vulkan and Metal (backends with a depth snapshot) | A depth target the guest only clears, never draws into, and a later pass samples as DEPTH24_D8 is served from the backend's GPU depth snapshot, as it already was after a depth-writing draw, instead of a waited GPU readback and a store into guest memory on every read; the target stays guest_dirty for any consumer of the bytes, a later depth write refreshes the snapshot, and a bound zeta (a feedback loop) or a never-cleared one keeps the store (fork #191, docs/DEPTH_READS_FROM_THE_GPU.md). MAG's options overlay (the pause menu with the squad scoreboard) does this every frame with a 2048x1024 zeta. Windows A/B (RTX 5090, hosted Sabotage on test, 90 s with the overlay open, two interleaved runs each, with `PS3RECOMP_RSX_TEXTURE_REWRITE_HASH` on): off, 8,608-8,637 waited stores taking 66.7-66.8 s of the 95 s (7.7 ms each); on, none, and 8,373-8,385 GPU snapshots instead. fps stays at the 144 cap and frames of 50/100 ms or more are unchanged on that GPU; overlay screenshots match. On macOS the overlay does not reach this path (lab run, both arms). | `0` |

No runtime switch is documented in mag-recomp's code as one that must stay off. Diagnostics stay
off by default (#136). Other opt-in runtime switches become defaults here only after an A/B run
shows they help.

The title-owned `MAG_V212_WWS_FENCE_TRACE=1` diagnostic is separate from the SDK
switch tables above. It is default-off and read only by the retail2.12 engine's
bounded syscall141 observer. The offline interactive harness sets it through
`--trace-wws-fence`; the explicit producer-recorder mode also implies it in either
the offline or owner-GO connected harness, after validating its native source capability. It emits at
most eight qualified fence snapshots and does not enable SPURS diagnostics,
sockets or automated input. See [the branch recipe](retail-v2.12-branch.md#bounded-wws-fence-observation).

The separate title-owned `MAG_V212_RENDERER_PRODUCER_ATOMICS=1` flag is set only by
`--trace-renderer-producer-atomics` in the offline or connected harness. The
connected selection enables only the engine phase, within the selected shared
functional total (default180, explicitly owner-bound up to360 seconds) and8MiB budget. It implies the source-qualified fence observer
and configures the optional generic SDK recorder before guest threads. It retains
last256 selected-producer and changed-word PUTLLC publication tickets without hot printing, then prints
one bounded retained snapshot at the first250ms fence wait whose admitted actual
gate counter is `0x01768914`. Other waits do not consume the one-time capture. It sets no SDK watch
or behavior environment switches; PPU fast stores remain eligible. Missing API,
module/native receipt or SDK source qualification rejects the requested mode.
Old SDK default-off builds remain supported. See
[the recorder recipe](retail-v2.12-branch.md#deferred-renderer-producer-atomics)
for raw operand/status, loss, timing, racy metadata and slot-reuse limits.

The recorder mode requires the source-qualified configure_ex extension. It also
retains unselected changed-word PUTLLC writers as raw evidence; only the two
producer identities and guarded policy context receive qualified labels. Its
bounded queue view has at most32 raw headers and first-three-entry numeric job
metadata. These additions change neither guest state nor the default-off mode.

The title-owned `MAG_V212_GCM_REF_TRACE=1` diagnostic is enabled only by the
connected harness's explicit `--trace-gcm-ref-wait` selection. It applies only to
the engine, after exact native/build/API/source qualification. The original
10us timer call and result remain intact. At most eight TRY snapshots, at least
one second apart after a matching250ms reference wait, share the selected
functional total (default180, explicitly owner-bound up to360 seconds) and8MiB log budget. Older SDKs compile the inert default;
requesting this mode without the qualified API is rejected before launch.
