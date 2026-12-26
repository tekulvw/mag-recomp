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
| `MAG_NATIVE_EDGEGEOM_RING_POLICY=watch` | Choose how to wait at process start. `watch` (default, also for unknown values) wakes on label writes. `legacy` uses the earlier yields and sleeps. `poll` continuously retries on the same worker and can consume a core per waiter. |
| `MAG_NATIVE_EDGEGEOM_RING_WAIT=0` | Restore immediate refusal after one blocked refresh. The optional `SPU_LOCKSTEP` diagnostic always uses this policy. |
| `MAG_NATIVE_EDGEGEOM_RING_WAIT=50ms` | Compare with a bounded wait. Use a positive decimal integer in milliseconds (bare or suffixed `ms`) or seconds (suffix `s`). Examples include `300`, `50ms` and `2s`. Unset, invalid or overflowing values select unlimited waiting. Only the literal `0` disables waiting. |
| `MAG_NATIVE_EDGEGEOM_STATS=1` | Every 5 seconds and at exit, prints cumulative invocation counts, mean native time, counts by kind and reason, and [wait histograms](#waiting-for-ring-space). Logs refusals and recoveries over 34 ms with timing, kind, group, addresses and observed label movement. |
| `MAG_NATIVE_EDGEGEOM_RING_LOG_LIMIT=N` | With stats enabled, log the first N refusals per reason and the first N long recoveries per run. Use `10000` for a longer film or `0` to suppress ordinary events. The default is 200, also used for invalid or overflowing unsigned decimal values. |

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
| `ring_contention` | 64 failed conditional stores with a time limit, waiting disabled or lockstep enabled |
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
measurements support waiting by default.

**Deadline.** The old cap allowed four yields and 124 sleeps of 50 µs, nominally
6.2 ms plus probe and scheduling costs. Either limit could win. In 32 synthetic
full-ring runs on macOS the 8 ms limit won every time (103–105 retries). The Linux
films did not identify which limit fired.

**Why 50 ms failed.** That limit allowed a 34 ms picture plus scheduling margin.
In a moving Windows retail 2.12 run on Silverback Ridge, first-time shader and
pipeline builds occupied the graphics thread for roughly 70–150 ms. The follow-up
review counted 16 refusals in six moments, up to four in one millisecond. Two
pictures showed cyan, on the hand and a conifer. The earlier count of 12 refusals
in five moments covered fewer events. Builds can outlast the old deadline even
when the consumer is healthy. A 152 ms build without a refusal also shows that
available space matters. A stationary 15.4-minute Linux run saw no refusals and
a maximum wait of 12.1 ms.

**Windows cold-cache comparison.** In two runs each, unlimited waiting refused
zero ring jobs and the longest wait was 357 ms. The 50 ms limit refused 19 and
21 jobs. These runs predate the stationary-consumer stop.

**Default placement policy.** The [allocation specification](render-frontend/behavior/edge-geometry-job.md#6-output-allocation)
now establishes that when the spare is full, the original keeps the same SPU
and waits indefinitely for its own ring. Switching at 50 ms or two seconds
would restart that wait and risk slightly different positions. Both targets
retain native results privately and retry placement **without a total time limit**.
A cached consumed position of zero requires a label read. An allocation may
end at the ring end but never exactly at the consumed position.

The own ring accepts requests up to and including half its size. For example,
a 40 KiB draw cannot use a 64 KiB ring at any top. With no own ring or a
request over half, the only possible placement is in the shared linear spare.
Claim space with a conditional store. Use the spare location and offset and
omit the own ring's label commands. If there is no space, publish the normal
empty hole and finish with no data or label. This replaces the former
`ring_no_fit` refusal. A fixed destination (bit 1 of the table value) remains
unsupported and is refused before accessing the table.

**Checking the spare.** Both retail builds leave record zero unconfigured at
setup. The ten rings account for the entire 5 MiB allocation. Whether the spare
stays unconfigured in play is inferred. On first blockage in each job, inspect
that record with a reserved read. Only a spare claim that loses its reservation
needs to read it again. The first observation per run prints `record_zero`,
`spare_configured` and sizes, even without stats. A nonzero refused-byte counter
alone does not configure a spare. The native job leaves that counter unchanged.
If start, end or next is nonzero, the first such observation prints a warning
and every affected job increments `spare_nonempty`. An eligible job still waits
on its own ring as a deliberate diagnostic policy. A configured spare would
invalidate the assumption that this wait always matches the original.

**Wake policy.** Both pins publish graphics labels with `vm_write32` in
`libs/video/cellGcmSys.c`. The inline store in `runtime/ppu/ppu_memory.h`
notifies watches on marked lines. The ring reservation covers a different
address. Use `spu_coh_watch_add` on the label's 128-byte line without changing
the guest reservation or event mask. The SDK keeps the line marked for future
coherent stores, even after the last watch leaves.

Recheck immediately after registration or a change of line. Latch writes
between that check and parking. No lock is held while asleep. A notification
can come from an adjacent label, so always reserve and recompute placement.
A 1 ms timeout covers missed notifications and keeps the safety checks running.
After eight retries in a 100 µs burst, remove the watch and request one 50 µs
sleep before retrying. Host stop sets an atomic flag. A parked worker checks
it on notification or timeout, before the next reservation. Scheduling can
delay resumption beyond the requested 1 ms.

Guest exit can run static destructors without a host stop or worker joins.
Keep the mutex, condition variable and watch in the waiting job. Removal
under the SDK lock drains callbacks before the job releases its storage.
Both pins keep their watch lists and locks in C storage without exit
destructors. Only the owning worker uses and closes its Windows sleep timer.

The cost of a permanent mark scales with traffic on that line, including
stores and retail 2.12 coherent PPU loads outside the roughly 17 waits per
picture measured in Escalation. In a synthetic arm64 macOS check with
2.12 version counters, marking added about 5 ns per uncontended inline
store after watch removal (about 9 µs for 1,800 such stores). A store with
one parked worker averaged 0.6 µs, with four 4–5 µs. These measure the
writer only. One wait can wake many times on neighbouring writes.

The SDK callback receives only the pointer supplied at registration.
Filtering before wake would need SDK support for overlapping store ranges
or another safe label read inside coherence. Check graphics CPU and probes
per wait for evidence of excessive wakes before adding that work.

`legacy` yields four times, then requests 50 µs sleeps up to 1 ms elapsed,
250 µs up to 50 ms and 1 ms thereafter. This also paces sustained reservation
losses under `watch`. For these sleeps Windows uses a high-resolution timer
per worker with a finite wait and a `Sleep(1)` fallback. Linux and macOS use
`sleep_for`. The diagnostic `poll` skips all pauses. All three retain the
same placement checks, stop handling and warning cadence. Comparison deadlines
clip all requested intervals. Set `MAG_NATIVE_EDGEGEOM_RING_WAIT=50ms` **and**
`MAG_NATIVE_EDGEGEOM_RING_POLICY=legacy` to reproduce the previous pacing and cap.

In play, retail 2.12 on Windows (256-bot Escalation, same build and view, one
120 s window each) ran at 50.2 new pictures/s with `watch` and 41.0 with
`legacy`. On Linux, in a build with the fast memory accessors on, the same
comparison gave 34.4 and 28.9, and 31.5 with `MAG_NATIVE_EDGEGEOM_RING_WAIT=0`.
Neither policy refused a ring job.

Repeated label samples alternate between
two private stack slots. Both pins' `runtime/spu/spu_dma.h` can halt an SPU
after 256 identical ordinary transfer pairs (guest and local addresses) and
30 seconds. Atomic reservations do not reset that check. Alternating prevents
an indefinite poll from being mistaken for a stuck transfer.

The original updates its own record unconditionally. The shim keeps the
conditional store and retries a lost reservation from a fresh snapshot.
At 64 losses it counts the job in `losses_64` and starts polite backoff if
needed. Only bounded comparisons, `0` and lockstep retain the 64-loss refusal.
A reservation loss never resets a running comparison deadline.

**Stationary consumer.** Only the unlimited policy ends the engine after
30 active seconds of unchanged fresh samples on one full ring. Each new
position or label address restarts the interval, even a return to an earlier
value. A fit ends it even if the reservation then fails. The cap on each
worker probe gap is one second, including sleep, suspension and debugger stops.
There is no new clock read on successful placements without stats.

The graphics thread calls `frame_poll` in `src/main.cpp` between passes, even
without a guest flip. Workers credit time only when another poll confirms
that the loop ran. If probes continued during a gap of more than a second
between observed polls, discard that interval. A worker gap over a second
can contribute one second when a new poll is observed. In both SDKs
`libs/video/cellGcmSys.c` returns from a pass at a checked self-jump or blocked
semaphore. A cycle at such a hole still accrues time.

| Possible pause | Why a long pause is safe |
| --- | --- |
| Minimised, hidden, display off, suspended swapchain | In both pins, `libs/video/rsx_present_guard.h` skips the window and permits offscreen work. Normal FIFO ticks continue. A blocking acquire, present, resize or GPU wait stops the polls if it holds up the walker. |
| Boot, loading, match teardown | Loading does not disable FIFO ticks. To allow for missing submissions, `Monitor::loading` in `src/mag_session_monitor.h` also excludes startup, the first minute outside a match, observed map loads until on foot, and the monitor's off-match loading spans including teardown. No interval crossing a sampled loading boundary counts. |
| Shader compilation, pipeline creation and uploads | Synchronous work in the FIFO pass (including Vulkan pipeline creation and Metal library builds) prevents polling. Background work can continue alongside early FIFO label releases. Backpressure blocking the walker also blocks polling. |
| System dialogs, menus and settings | In both pins, `libs/system/cellMsgDialog.c` uses guest callbacks. `libs/misc/osk_native.c` requests the keyboard asynchronously. The settings process holds input, and the game menu leaves the walker running. A modal window pump that actually blocks the walker suspends counting. |

**Limits.** A driver that never returns looks like a paused walker and receives
only the ongoing warnings. Map detection needs the session file observer.
An observed load without an on-foot signal (for example, controls disabled)
can keep counting suspended. An unobserved guest delay with the walker still
polling can look like a stuck ring. This guard diagnoses stationary labels,
without asserting that the GPU itself has hung.

**Visible stop.** The first worker to claim the stop emits one uncapped
`fatal=ring_stalled` line with the refusal fields and `still_us`. The full
`wait_us` includes pauses and earlier movement. The worker leaves the existing
`game-notice.txt` in the player overlay and uses the SDK fatal SPU exit (86).
Interactive supervisors display the explanation and keep it in the launch
logs. Windows and macOS title the notice **MAG stopped**. Direct runs have stderr and the exit status.
`player_reports.cpp` treats 86 as an engine failure. Codes 87 and 88 identify
unresolved calls. The separate match stall reporter only records diagnostics.
The fatal exit skips teardown with live workers. A host stop that wins the
same atomic transition cancels normally, and peers do not log refusals for
a fatal stop.

**Live evidence.** A still-blocked invocation emits `waiting=ring` after two
seconds and every ten seconds thereafter with the same fields as a refusal.
After a suspended interval it emits one current sample and resumes the cadence.
These warnings and the spare diagnostic do not require stats or consume the
ordinary event allowance. With stats enabled, `waits_over_2s` counts affected
jobs and `wait_warnings` counts lines. `spare_draws` and `ring_omitted` count
successful spare claims and empty draws caused by a spare miss.

**Measuring the wait.** With stats enabled, `ring_recovered` and `ring_refused`
count only jobs that entered backoff. For each kind and outcome, `max_us` measures
the longest wait through the placement decision, including scheduling and retries.
`total_us` sums elapsed time across those jobs, truncated once after summing.
`probes` counts placement attempts after entering a wait, including the
successful retry and any lost reservations. It excludes the initial miss.
`probes_per_wait` is the mean for that kind and outcome. Use differences
of successive totals and counts to compare equal windows.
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
`unknown` means fewer than two samples or a changed label address. The label
comparison uses existing reads. A stop summary can precede a worker's last event.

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

With **all workers waiting**, the graphics thread can drain earlier commands
and publish labels until it reaches a dependency. In retail 2.12 an MLAA
(edge smoothing) job queued behind those workers can also close the cycle.
The FIFO waits for its semaphore, MLAA needs a worker, and the workers need
a later FIFO release. The default `GCM_SEMA_ACQUIRE_MS=100` lets the walker
advance after 100 ms with a warning, potentially exposing unfinished tiles.
Setting it to zero removes that escape. Neither it nor the unchecked park
heuristic guarantees progress through all possible dependencies.

The extension stop callback interrupts retries even with stats off. The shim
checks between short sleeps and probes. Normal PPU return invokes stop. Window
close and guest process exit terminate the host without waiting for this worker.
Pause, minimise, savestate and workload teardown are not host stop signals.
A context can report STOPPED during valid work. Lockstep uses one blocked
refresh because sleeping could retain the scheduling token. A native stop
restores entry state and declines. The seam has no guest cancellation result.

**Limits on consistency.** With an empty spare, a dependency cycle can block
both paths until the native safety stop or external intervention. Native polling can add wakeup
latency. Persistent conditional-store losses or an unexpected usable spare
can keep native work waiting where the original could proceed. Default ring
pressure alone no longer changes producer. Identity, service or input refusal,
comparison limits, lockstep and deliberate forcing can still split a pair.
No refusal follows a successful conditional store.
Configuration `0x82` is outside the specified stream sets. Every pass carrying it
is refused independently, including both passes reported on Windows. The shim
cannot guarantee that every pass of the same object carries the same configuration.

**Game check.** Repeat the cold-cache Windows comparison with warm caches
and check the safety stop separately. Leave forcing unset. Enable
`MAG_NATIVE_EDGEGEOM_STATS=1` and `MAG_NATIVE_EDGEGEOM_RING_LOG_LIMIT=10000`.
Confirm `spare_configured=0` on both targets and watch for any subsequent
warning. Align the film with long recoveries, refusals, shader and pipeline builds, and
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
  - delayed label progress, wrap, half-capacity boundaries, two workers waiting together,
    a label blocked until a peer publishes its hole, mutual timeout, persistent fullness and the
    one-refresh switch, including simultaneous pressure and reservation losses;
  - recovery after 60, 200 and 1000 ms with identical bytes and transfer order, a
    150 ms stall with two dependent workers, permanent pressure and host stop,
    real parks with inline SDK label stores, including two labels on one line,
    simulated 5 and 33 second waits with no graphics polls, warnings, spare claims and misses, recovery
    after 80 reservation losses, unsupported `0x82`, per-kind timings and label movement,
    diagnostic sampling, timestamps and adjustable log caps;
  - a test clock covering 29 and 30 seconds, motion and return while full, suspension,
    a paused walker, loading, host stop on the last probe, a bounded comparison and
    four contenders producing one fatal line and one supervisor notice
  - data before hole, with each hole line's first word last, for holes of any size;
  - another invocation running inside *finish*;
  - an inert seam when the switch is unset.

### Synthetic ring latency

Run `MAG_TEST_SDK=local/ps3recomp-runtime-v212 nice -n 15 python3 tests/bench_edgegeom_ring.py`
on Linux or macOS. On Windows set `MAG_TEST_SDK` and run
`python tests/bench_edgegeom_ring.py` from a terminal. The headless benchmark
first times 2,000 calls each to the shim's 20, 50 and 250 µs sleep requests.
On Windows it makes the engine's timer resolution requests and reports their
status and the number of `Sleep(1)` fallbacks. Use the measured p50 and p99
for that machine. The timer request alone cannot establish wake latency.

Four workers alternate straight and wrapped placements.
The shim uses the pinned SDK's coherence implementation with synthetic MFC
and a consumer with uneven 20–2600 µs gaps. Each worker sees roughly four
gaps per wait. Before wake and scheduling delays, their rolling sums fall
below 1 ms (22%), in 1–4 ms (44%) or in 4–8 ms (34%). The Linux Escalation
wait histogram was about 20%, 45%, 33% with another 2% in 8–16 ms. Actual
release times and dependencies are unknown. See the measured `bins` on
stderr. `chain` gates each new
release on the preceding job finishing. `independent` allows overlap.
Measure from each actual release to the conditional store. `fallback`
times the real immediate refusal followed by a synthetic busy poll ending
at observation. It omits the original job's other work. The consumer
uses busy intervals to avoid timer coalescing. CPU is summed
worker CPU time divided by wall time. These rates depend on host scheduling.

The benchmark alone also compares `spin` (32 µs of paused polling before
legacy backoff) and `short` (fixed 20 µs sleeps). On Linux the benchmark
sets and verifies 50,000 ns timer slack on each worker, matching the lab.
It repeats `legacy`, `short` and `watch` at 1 ns, changing only worker slack.
Compare the two `legacy` rows to isolate slack, then compare policies at
equal slack. The consumer keeps its inherited settings. Other hosts run
once per policy with native timers. No timer slack changes apply in play.

Sleep duration includes timer slack and scheduling. A release partway
through a sleep pays only the remaining delay. Label notification can
interrupt the ordinary `watch` timeout, while the occasional noise-control
sleep still depends on timer precision. Use the measured release-to-placement
latency and chained throughput to assess the effect.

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
