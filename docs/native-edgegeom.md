# Native Edge geometry job

The streamed Edge geometry job turns one mesh partition into an RSX index list, any produced
vertices, and the draw commands in the parent's command hole. `src/native_edgegeom/` reimplements
it natively from
[render-frontend/behavior/edge-geometry-job.md](render-frontend/behavior/edge-geometry-job.md),
under [the clean-room method](native-graphics-reimplementation-method.md).

Retail v1.0 and retail 2.12 installer builds link and enable the implementation by default on every host (2.12 since its Windows A/B, see [Retail 2.12](#retail-212)). Manual builds must
link it explicitly; a linked build enables it by default. An explicit `MAG_NATIVE_EDGEGEOM=0` disables it on any host. An invocation it does not handle runs the lifted job unchanged.

## Building with it

The installer runs the payload-override hook after the streamed-job lift and sets
`-DMAG_NATIVE_EDGEGEOM=ON` only for the engine, on every host. The launcher keeps its existing
build defaults. For a manual build:

1. Apply the payload-override lift step to the engine SPU lift. Run it after
   `tools/wws_job_lift.py`; if you also use `tools/graphics_payload_hooks.py`, run this step after
   that one:

   ```sh
   python3 tools/payload_override_hooks.py --directory generated/retail-v1.0/spu-engine-retained
   ```

   This guards the WWS policy's payload call with `mag_payload_override` (`src/mag_extension.h`)
   and records `payload_override_hooks` in that directory's `provenance.json`.
2. Configure the engine with `-DMAG_NATIVE_EDGEGEOM=ON`. Configuring fails if the SPU lift lacks
   the step, because the native path could never run. The receipt lists the implementation's
   sources under `extensions` (`native-edgegeom-sources`, `native-edgegeom-build`).

The same binary supports both paths: set `MAG_NATIVE_EDGEGEOM=0` for the lifted job and `1` for
the native job, so one build serves an A/B. Linux supplies `1` before C++ static initialization
when the variable is absent. See the [Linux interval comparison](development/performance-findings.md#native-edge-geometry-on-linux-november-2026)
for the measured benefit and its limits.

## Running

| Variable | Effect |
| --- | --- |
| `MAG_NATIVE_EDGEGEOM=1` | Registers the payload override at start (`[native-edgegeom] enabled` on stderr). Any other value leaves the job lifted; an unset variable defaults to `1` in a build that links native Edge. Set it for the whole run; never toggle it within a run (the Depth and Main passes must take positions from the same producer). |
| `MAG_NATIVE_EDGEGEOM_TRACE=N` | Prints the first N job-manager service calls: slot, entry, arguments, context state before the call (status, interrupt enable, interrupt save and frame, pending transfer, host depth, policy mode, image, stack) and the result after it. Diagnostic only. |
| `MAG_NATIVE_EDGEGEOM_FORCE_REFUSE=1` | Diagnostic: refuses every invocation at the latest refusal point (buffers acquired, ring line reserved; an invocation that draws nothing reserves none and is refused before its hole is written), reason `forced`, so the fallback to the lifted job can be exercised in game. |
| `MAG_NATIVE_EDGEGEOM_FORCE_REFUSE=wind:N` | Diagnostic for depth equality. Refuse every Nth drawable group-3 wind invocation that reaches placement, across all workers and passes. N is a positive decimal unsigned integer. Other settings besides this and `1` leave forcing off. |
| `MAG_NATIVE_EDGEGEOM_RING_WAIT=0` | Restore immediate refusal after one blocked refresh. The optional `SPU_LOCKSTEP` diagnostic always uses this policy. |
| `MAG_NATIVE_EDGEGEOM_RING_WAIT=50ms` | Restore the previous 50 ms limit. Unset or any other value besides `0` selects the default two-second safety limit on both targets. |
| `MAG_NATIVE_EDGEGEOM_STATS=1` | Every 5 seconds and at exit, prints cumulative invocation counts, mean native time, counts by kind and reason, and [wait histograms](#waiting-for-ring-space). Logs refusals and recoveries over 34 ms with timing, kind, group, addresses and observed label movement. |
| `MAG_NATIVE_EDGEGEOM_RING_LOG_LIMIT=N` | With stats enabled, log the first N refusals per reason and the first N long recoveries per run. Use `10000` for a longer film or `0` for summaries only. The default is 200, also used for invalid or overflowing unsigned decimal values. |

Example report line: `[native-edgegeom]   kind=index_only handled=48211`.

To deliberately mix producers, try `MAG_NATIVE_EDGEGEOM_FORCE_REFUSE=wind:2`, then
`wind:3` if the ordering pairs up. Count each eligible job once, even on reservation
retries. The selected job declines before committing the ring, with its input buffers
intact. Empty draws and index-only group 3 never advance this sequence. The child has
no verified pass identifier. Neither cull flavour nor mode distinguishes DepthNormal
from Main. Sampling can split a pair but cannot guarantee it. Compare against separate
runs with forcing unset and with `MAG_NATIVE_EDGEGEOM=0`. Allow for the delay from job
execution to display when comparing `utc_ms` with video.

### Under a native SPURS job manager

With the runtime's native policy modules selected (`PS3RECOMP_SPURS_NATIVE_PM`, any value other
than `0`; ps3recomp `docs/SPURS_NATIVE_PM.md`), the WWS job manager is host code and enters each
job itself instead of through the lifted policy's payload call. The same payload override is then
also registered as the native policy modules' payload hook (`spurs_native_pm_set_payload_hook`):
the job manager offers it every job entry, with the job's registers set and r0 at its job-return
address, and runs the lifted job when it declines. Startup prints `[native-edgegeom] also offered
to native SPURS policy modules`. Unset, or with a runtime that predates native policy modules,
nothing is set and the override is reached only through the lifted policy's payload call.

### Kinds and refusal reasons

Admitted kinds: `index_only` (an empty output layout, any group but 6), `instanced_wind` (group 0),
`wind` (group 3), `ripple` (group 4) and `skinned` (groups 7 and 11; normals and tangents are
also turned by the object's rotation and scale). The group and a non-empty output layout select what is produced, and the mode
word and flavour select culling only. Group 3 with produced vertices is therefore the wind under
mode `0x28` (two-sided) and under `0x08`/`0x0A` (back-face culled) alike. Produced vertices the specification does
not cover are refused with `kind`. Group 6 is refused with `kind`: v1.0 stops on it and 2.12 draws
it by an unspecified rule. An output layout whose stride is wider than its declarations is
refused with `output_format`.

| Reason | Meaning |
| --- | --- |
| `identity` | The module's residency record at LS `0x4000` is missing, or the dispatcher's resolver (`spu_lifted_lookup`) does not accept its loaded code. With the counters on, the first refusals also print the residency records |
| `service` | A transfer was pending when the invocation started, so no service call was made |
| `mode`, `blend_shapes`, `configuration`, `hole` | Inputs outside the specified values (admission checks 2–5; the mode words 0x08, 0x0A, 0x28 and 0x2A are admitted with flavour 1 or 2) |
| `stream_short`, `index_range` | An input stream shorter than its counts need, or an index of `V` or more. Slots 2 and 8 continue slots 1 and 7 past 16 KiB and are counted |
| `kind`, `codec`, `output_format` | A production rule, input codec or output layout this implementation does not implement |
| `non_finite`, `joint`, `budget` | Non-finite inputs or outputs, a palette joint out of range, or more than 65,536 produced vertices |
| `hole_overflow` | The draw does not fit in the parent's hole |
| `ring_full` | Still blocked at the wait limit, or after one refresh with waiting disabled |
| `ring_stopped` | The host stop callback interrupted a wait before publication |
| `ring_no_fit` | The request fits within the ring capacity but cannot fit at this top for any consumed position. Refused after one refresh without waiting |
| `ring_contention` | All 64 conditional stores lost their reservations despite finding room |
| `forced` | A diagnostic selected this invocation at the last safe refusal point |
| `inputs` | Invalid stack, buffer, staging area, ring bounds, request size or label |

A refusal before the job-manager services makes no transfers and leaves both buffers intact. A later
refusal hands the lifted job its exact entry registers and untouched buffers (the ring line and
label word are staged in the invocation's own stack frame), and that job repeats the
buffer-acquisition calls, as the specification's integration contract allows. A private replay
that runs the job manager and the original job from recorded local store confirms that a refusal
at the latest point followed by the lifted job leaves the same job-manager state and transfers as
the lifted job alone.

### Waiting for ring space

DepthNormal and Main can use the same inputs yet disagree at depth EQUAL if a refusal
changes the producer. Wind, instanced wind, ripple and skinned positions all have
floating-point tolerances. Index-only draws keep the original positions but borderline
culling can still differ. The same wait applies to every kind with a nonempty request.

**Linux evidence, retail 2.12.** In one build (`bab25869`) and the same view, forcing
every second wind draw onto the lifted path made leaves cyan in 98.6% of filmed
pictures. A pixel that fails Main's depth test can retain DepthNormal's encoded
normal. The two unforced films lasted 5.4 minutes each.

| Ring policy | Flashes in film | Wind refusals in film | Whole-run `ring_full` | fps |
| --- | ---: | ---: | ---: | ---: |
| One refresh (`MAG_NATIVE_EDGEGEOM_RING_WAIT=0`) | 27 | 992 | 2,492 | 29.1 |
| Earlier wait (8 ms or 128 retries) | 0 | 14 | 23 | 29.6 |

The wait recovered 2,134 draws. The 23 remaining refusals were 16 wind and 7 skinned.
There was no hang. Zero flashes in this sample leaves room for a rarer flash. These
measurements support waiting by default. The longer deadline below still needs a game run.

**Deadline.** The old cap allowed four yields and 124 sleeps of 50 µs, nominally
6.2 ms plus probe and scheduling costs. Either limit could win. In 32 synthetic
full-ring runs on macOS the 8 ms limit won every time (103–105 retries). The Linux
films did not identify which limit fired.

**When waiting cannot help.** A 40 KiB draw at a top of 28 KiB in a 64 KiB ring
has only 36 KiB left at the end. A wrap must end strictly before the consumed
position, which must itself be at or below the top for a wrap. No label update
can make that placement possible. The shim reports `ring_no_fit` after one refresh.
Under the specified rules equal pointers mean empty. A full span can instead have
the top at the end and the consumer at the start. The end and start are distinct
addresses. The original job's response at this boundary is unverified, so the shim
preserves the placement rules and hands the job back with no writes.

**Why 50 ms failed.** That limit allowed a 34 ms picture plus scheduling margin.
The specification leaves the original job's response to persistent pressure open.
In a moving Windows retail 2.12 run on Silverback Ridge, first-time shader and
pipeline builds occupied the graphics thread for roughly 70–150 ms. The follow-up
review counted 16 refusals in six moments, up to four in one millisecond. Two
pictures showed cyan, on the hand and a conifer. The earlier count of 12 refusals
in five moments covered fewer events. Builds can outlast the old deadline even
when the consumer is healthy. A 152 ms build without a refusal also shows that
available space matters. A stationary 15.4-minute Linux run saw no refusals and
a maximum wait of 12.1 ms.

**Placement policy.** Keep the prepared indices and vertices in the worker's
private storage. Retry only placement, with a single **two-second** monotonic
limit starting at the first blocked refresh. This allows twice the one-second
synthetic stall and over ten times the longest reported picture (184 ms). It is
a safety limit, not an estimate of normal latency. Yield four times, then request
50 µs sleeps up to 1 ms elapsed, 250 µs up to 50 ms and 1 ms thereafter. Clip
requests to the remaining budget. Windows uses a high-resolution waitable timer
per worker with a finite wait and a `Sleep(1)` fallback. Linux and macOS use
`sleep_for`. A wake permits a fresh reservation and placement check. A lost
conditional store restarts placement without resetting the deadline. The separate
64-loss limit still applies. No write occurs before a successful reservation.

**Measuring the wait.** With stats enabled, `ring_recovered` and `ring_refused`
count only jobs that entered backoff. For each kind and outcome, `max_us` measures
the longest wait through the placement decision, including scheduling and retries.
`over_34ms` counts waits strictly longer than 34 ms. The eight histogram bins
start at **0, 100, 1000, 4000, 8000, 16000, 34000, 50000** µs inclusive.
The last bin is open-ended. The event cap leaves the totals unchanged.

Individual events give Unix `utc_ms`, reason or recovery, material group, kind,
`wait_us`, the ring record address (`ring`), sampled label address (`label`),
slot 17 view address and command-hole address. Unavailable addresses read zero.
Early refusals can lack a group or kind. The child has no verified named pass,
so `pass=unknown` is explicit. Correlate the hole with a parent's command stream
in the same update. A camera view can be shared and addresses can recur.
`consumer_moved=yes` means the same label yielded different values during this
wait, even if it returned to the first value. `no` means all samples agreed.
It cannot rule out movement between samples or elsewhere in the FIFO.
`unknown` means fewer than two samples or a changed label address. Diagnostics
issue no extra guest transfers. A stop summary can precede a worker's last event.

**Progress and shutdown.** Both pinned runtimes release the scheduler lock around
policy work (`libs/spurs/cellSpurs.c`, `spurs_pm_worker`). Interrupts are enabled
after acquisition. MFC tag and atomic status are synchronous. GETLLAR retains
no writer lock (`runtime/spu/spu_channels.c`). The FIFO runs independently on
`src/main.cpp`'s `frame_clock` thread. With early label release, decoding an
earlier release normally makes space available (`libs/video/cellGcmSys.c`,
`gcm_defer_label_get`). A pipeline build, present or flush there can delay
reaching it. Several sleeping workers can recover together. Their wait times
overlap and must not be added to the build time.

Waiting can lengthen a picture. Each worker retains buffers 1 and 3 and cannot
take another job or service a guest interrupt. A flush or barrier waiting for
these jobs also waits. A possible cycle is a worker waiting for a label beyond
a FIFO hole, the FIFO waiting for the hole, and the job filling the hole needing
that worker or another blocked worker. There is no evidence of that cycle in
the build stalls. Both SDKs have a separate 50 ms self-jump grace period.
With an unchanged PUT elsewhere, an unchecked FIFO can resync and skip commands
after repeatedly seeing a park. Checked streams stay parked. The grace period
starts at the park, so a 150 ms build before reaching it need not trigger it.

The extension stop callback signals all waiting workers even with stats off.
They check between short sleeps and probes. A normal PPU return invokes stop.
Window close exits the process directly after the session summary, without
joining workers. Guest process exit also ends the host. Minimising, pausing,
savestate and workload stop give no reliable cancellation signal at this seam.
An SPU context can report STOPPED during valid work. Lockstep retains its
one-refresh rule because sleeping can hold a scheduling token. The limit bounds
added native backoff per job. Scheduling, runtime calls, serial waits and any
subsequent lifted job can take longer. A timeout can cause a visible hitch.

**Limits on consistency.** A spare allocation would require a verified guest
address, GPU mapping and retirement fence. Deferring placement to another worker
would also need a way to retain the job's buffers and publish its hole in order.
Neither contract exists here. DepthNormal is submitted before Main, but the child
cannot identify all future passes or reserve their space. A late decision cannot
repair published depth. The verified deformation rules allow rounding differences.
They do not establish bit-exact parity with the original.

The seam can complete the entire job or decline before publication. A timeout,
impossible wrap, 64 reservation losses, identity or service refusal, invalid inputs,
different hole capacities or deliberate forcing can still split producers.
A service that fails to return safely aborts. For an unconditional single producer
across ring states, use `MAG_NATIVE_EDGEGEOM=0` for the whole run.
Configuration `0x82` is outside the specified stream sets. Every pass carrying it
is refused independently, including both passes reported on Windows. The shim
cannot guarantee that every pass of the same object carries the same configuration.

**Game check.** Compare unset `MAG_NATIVE_EDGEGEOM_RING_WAIT` with `50ms` on
matched cold-cache Windows runs, then repeat warm. Leave forcing unset. Enable
`MAG_NATIVE_EDGEGEOM_STATS=1` and `MAG_NATIVE_EDGEGEOM_RING_LOG_LIMIT=10000`.
Align the film with long recoveries, refusals, shader and pipeline builds, and
session `over_50ms` counts. Check for FIFO resync (`jump-park`), missing draws,
long frames after builds finish, and hangs on pause, minimise, restore or exit.

## How it works

- `edgegeom_core.cpp` is a pure function of the invocation's inputs. It covers admission,
  decoding, deformation, projection and culling, the output data, ring allocation and the hole
  layout. Culled indices, produced vertices and draw parameters (`Prepared`) are kept separate
  from the hole encoder (`Engine::build_hole`).
- `edgegeom_runtime.cpp` is the engine shim:
  - checks the resident module and the entry. The runtime records a verified streamed region
    with the span of its lifted code (as `tools/wws_job_lift.py` registers it), so the record
    must cover the entry. Whether the loaded code matches is the dispatcher's own resolver's
    answer: it compares a newly loaded region once, as the lifted dispatch would;
  - calls the job manager's *get buffer*, *release buffer* and *finish* services the way a
    lifted job's own call does: link in `r0`, a nested host frame, the runtime's dispatch and
    drain up to the link, interrupts disabled around each call. (The runtime's
    `spu_native_service_call` scope requires a RUNNING context status, which the SPURS policy
    contexts that run every WWS job do not have, so it refused every call in game.);
  - writes guest memory only through the runtime's MFC channels on tag 31, in this order: the
    ring record (GETLLAR/PUTLLC), the data, then the hole, with each 128-byte line's first word
    last;
  - calls *finish* last, after every output is visible, tag 31 has drained, buffer 3 is
    released and the invocation is counted. Finish may run other job-manager or workload code,
    including another invocation on the same thread, before it returns. The shim keeps its saved
    registers on its own frame and reads nothing of the invocation afterwards;
  - returns to the policy continuation with `r1` and `r80`–`r127` as at entry. No return value
    is defined; `r3` holds finish's result.
- Work stays on the calling SPU thread. Each thread reuses its own scratch memory.
- The core is compiled without floating-point contraction. The facing rule must see an exact
  zero area for coincident screen positions.

## Retail 2.12

Retail 2.12 carries its own build of this job: module `0x013C1880`, image `0x1B1F0` bytes, entry
`0x15370`. Its dispatching policy is the same bytes as v1.0. The module was qualified black-box
against the v1.0 specification, and its behaviour contract is unchanged inside the admitted set:
[edge-geometry-job-v212.md](render-frontend/behavior/edge-geometry-job-v212.md). A build compiled
with `MAG_RETAIL_V212` checks the 2.12 identity instead of v1.0's, and never admits the other
target's module or entry.

- **Building.** The 2.12 installer recipe applies `tools/payload_override_hooks.py` to the
  prepared SPU directory (`generated/retail-v2.12/spu-original`) right after
  `tools/v212_spu_prepare.py`, and links the job into the engine (`-DMAG_NATIVE_EDGEGEOM=ON`). The
  tool recognises a 2.12 preparation by its receipt's target and pins that lift's payload
  function. `v212_spu_prepare.py --check` still accepts the directory, because the tool updates
  the receipt's output identity.
- **On by default.** Since the Windows A/B below, `mag_runtime_defaults.h` selects
  `MAG_NATIVE_EDGEGEOM=1` for 2.12 engines that link the job, exactly as on v1.0: before static
  initializers read it, and an existing value wins. `MAG_NATIVE_EDGEGEOM=0` restores the lifted
  job. Every other variable above works as on v1.0. Under the native SPURS job manager (the
  Windows and Linux default) the job is offered through the native policy modules' payload hook.
  Elsewhere it is offered through the policy lift's seam.
- **A/B.** One binary, `MAG_NATIVE_EDGEGEOM=0` against `MAG_NATIVE_EDGEGEOM=1`, interleaved. Add
  `MAG_NATIVE_EDGEGEOM_STATS=1` to the native arm to log the refusal census.

### Retail 2.12 A/B (Windows, 2026-12-11)

Windows, RTX 5090, the 2.12 installer engine from `84d6280` (#459) with the include fix that
followed it, one binary, arms interleaved, `MAG_NATIVE_EDGEGEOM=0` (A) against `1` (B). Every B
run logged `[native-edgegeom] enabled` and the native policy-module offer; no A run did. The PC
was locked during the runs, so the player stood at spawn (a static view in Training).

**Domination, 256 bots** (10 runs of 3–4 minutes):

| Map | Runs A / B | fps A → B | p95 ms | p99 ms | frames ≥ 50 ms per minute | MAG CPU (cores) | SPU pool busy |
|---|---|---|---|---|---|---|---|
| Absheron Refinery (`mag_baku_final`) | 3 / 2 | 37.27 → 39.00 (+4.6%) | 50.9 → 47.9 | 53.87 → 51.2 | 161 → 44 | 21.93 → 19.55 (−10.9%) | −20.4% |
| Alyeska Terminus (`mag_unalaska_final`) | 2 / 1 | 52.25 → 53.5 (+2.4%) | 37.05 → 36.3 | 39.95 → 38.8 | 0.65 → 0.3 | 19.5 → 17.2 (−11.8%) | −26.0% |
| `mag_canal_final` | 0 / 2 | B only: 46.7 | — | — | — | — | — |

Pooled over the two maps with both arms: fps +3.9% (map-stratified permutation test,
p = 0.034), p95 −4.6%, p99 −4.3%, MAG CPU −11%. On Absheron Refinery alone the fps gain has
Welch t = 8.2 (p ≈ 0.005). Caveat: the Domination pairs come from 2 maps only, with 2–3 runs per
arm on each.

**Training, static spawn view** (3 rounds, paired):

| Metric | A | B | Change | Paired p (t, 2 df) |
|---|---|---|---|---|
| fps | 54.58 | 54.80 | +0.4% | 0.67 (not significant) |
| p95 frame time | 34.05 ms | 33.37 ms | −0.68 ms | 0.053 |
| p99 frame time | 34.70 ms | 33.93 ms | −0.77 ms | 0.044 |
| MAG CPU | 6.33 cores | 5.05 cores | −20% | 0.0009 |
| SPU pool busy (sum of workers) | 429.7% | 303.2% | −29% | 0.0005 |

Training's fps did not move; the CPU the native job frees shows as fps in the busier 256-bot
Domination scenes.

**Gates** ([edge-geometry-job-v212.md](render-frontend/behavior/edge-geometry-job-v212.md),
"Residual risk and acceptance"):

- Refusal census: a 256-bot Domination run (Alyeska Terminus) with `MAG_NATIVE_EDGEGEOM_STATS=1`
  handled all 27,681,643 invocations, 0 refused (index-only 19,711,969, wind 5,297,471, skinned
  1,835,634, instanced wind 836,569), 3.35 µs of native work per invocation on average.
- Visual parity: Vulkan frame dumps of Training with the path on and off, and of the census
  match, show terrain, rocks, trees, fences, vegetation, the first-person arm and rifle, field
  hospital, turret, tents, smoke and tracers normally; no spikes, stretched or missing meshes.
- Forced refusal: a Training run with `MAG_NATIVE_EDGEGEOM_FORCE_REFUSE=1` played normally on the
  lifted job and exited cleanly.

## Verification

### Synthetic tests

`tests/test_native_edgegeom.py` builds two fixtures; neither needs game files. CI runs them on
Linux, macOS and Windows.

- The core fixture checks the specification's vectors ET-1 to ET-10 and the vectors of the codec
  and deformation specifications (normals, rebased halves, wave, GZ-1, GZ-3, NI-1, NI-3, SK-1, SK-2,
  SK-7), plus near-plane, continuation-slot, group-11 and refusal cases. It also checks
  synthetic clock schedules, deadline clipping and every wait histogram boundary.
- The shim fixture runs against a stand-in job manager and MFC, built once for each retail target
  (with `MAG_RETAIL_V212` for 2.12). It checks:
  - identity against the runtime's residency records, and that the other retail target's module
    and entry are refused;
  - the service calls and their order, with SPURS policy contexts that are not RUNNING;
  - that refusals leave the entry registers and every buffer byte untouched;
  - delayed label progress, impossible and successful wraps, two workers waiting together,
    a label blocked until a peer publishes its hole, mutual timeout, persistent fullness and the
    one-refresh switch, including simultaneous pressure and reservation losses;
  - recovery after 60, 200 and 1000 ms with identical bytes and transfer order, a
    150 ms stall with two dependent workers, permanent pressure and host stop,
    the 64-loss limit, unsupported `0x82`, per-kind timings and label movement,
    diagnostic sampling, timestamps and adjustable log caps;
  - data before hole, with each hole line's first word last, for holes of any size;
  - another invocation running inside *finish*;
  - an inert seam when the switch is unset.

### Culling

Culling follows the specification's rule 1: the near plane, and the four viewport sides tested on
positions divided by `|c.w|`, which reproduces the original for triangles reaching behind the
camera. A triangle that survives rule 1 with a vertex past the near plane or at `c.w ≤ 0` is kept
without the facing and quarter-pixel rules.

### Differential comparison (private, outside this repository)

Recorded original invocations (job I/O recordings, native off) are compared output by output:
hole bytes, ring update, index list and produced vertices.

- **Recordings:** 12,423 invocations from Training (standing and on a walk route) and hosted
  Sabotage (7 sessions), covering every kind:
  - index-only for groups 1, 2, 3, 8, 12, 13 and 15;
  - instanced wind;
  - wind under both mode words;
  - ripple;
  - skinned groups 7 and 11;
  - Main, shadow-cascade and 160 × 160 views.
- **Handled invocations:** every one conforms to the specification. Each either matches exactly,
  differs only by triangles the specification's tolerance classes as borderline, or (group 3)
  differs only in vertex positions within its tolerance.
- **Refusals:** 10 — short streams of produced kinds, and indices of `V` or more.
- **Refusal-after-acquisition:** a replay that runs the job manager's own code from recorded
  local store confirms it is equivalent to the lifted job alone. The run is forced to refuse at
  the latest point, then the original job runs; job-manager state and every transfer are
  unchanged.

### In game (acceptance runs so far)

| Host | Scene | Build | Result |
|---|---|---|---|
| macOS | Training | `c4205e7` | +4.7% fps; SPU workers about 17% less busy; no visual difference |
| macOS | Training walk route | `e1dd9c4`, `ff794c2` | no missing near-camera geometry, holes or z-fighting |
| macOS | hosted Sabotage | `9923544`, `ff794c2` | +6.5% and +7.1% fps; no freeze; the forced-refusal run plays normally |
| Linux | Training | `9923544`, `edcd663` | the job's CPU falls from about 70 ms to about 5 ms per frame; fps flat on the RSX-bound main runtime, with process CPU −20% |
| Windows | Training | `84ef5de` | +2.4% flips/s; 6,111,546 of 6,111,554 invocations handled; no freeze or abort |
| Windows (retail 2.12) | 256-bot Domination, Training | `84d6280` + include fix | +3.9% fps in Domination, MAG CPU −11% to −20%; 0 of 27,681,643 refused ("Retail 2.12 A/B" above) |

Native work averages 4–5 µs per invocation. Historical `ring_full` counts also included
impossible wraps and exhausting 64 reservations. Those totals alone cannot establish a lack of space.

The native path is the default wherever it is linked (`src/mag_runtime_defaults.h`):
v1.0 on every host, and retail 2.12 since its Windows A/B ("Retail 2.12" above).
`MAG_NATIVE_EDGEGEOM=0` restores the lifted job.
