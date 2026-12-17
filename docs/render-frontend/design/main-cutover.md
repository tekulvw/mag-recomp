# Owning the frame at the render submission

**Status: design. Stage 1 has a lab arm that leaves Main's flush job unkicked and draws an empty
Main ([../retail-v2.12.md](../retail-v2.12.md#main-submission-lab-arm)), and a packet arm that plans
Main's packet from the copied 2.12 window with a predicted inherited state, and commits it on an
arrival whose boundary confirms the prediction ([../retail-v2.12.md](../retail-v2.12.md#packet-arm)).
The packet arm waits for Main's sort tickets before the copy
([../retail-v2.12.md](../retail-v2.12.md#mains-sort-completion)); its window still declines on 2.12.**
This note is how the frontend takes over the frame's rendering in a
running game on **retail 2.12**. It starts with Main and DepthNormal and works towards the whole
frame. It is written from:
- the public behaviour specifications ([../behavior/](../behavior/README.md));
- the 2.12 identities in [../retail-v2.12.md](../retail-v2.12.md);
- the design notes in this directory;
- the public crates.

Retail v1.0 is not a target of this work. Existing v1.0 code paths in the crates stay as they are and
are not extended. No other implementation is a source.

## Decisions

- **Take ownership at the PPU render submission.** The engine's frame build reads the renderer's
  structures, creates the render jobs and kicks them. For an owned pass, the adapter decides at that
  point, before any of the pass's jobs is kicked. It then renders the pass natively and does not kick
  that pass's SPU work: the material flush job for the pass, and the material-binding and geometry
  child jobs that the flush job would create.
- **Fall back per frame, before the kick.** If the adapter cannot own a pass in an update, that pass's
  jobs are kicked exactly as the game built them. A decision to own is never reversed after the kick
  it replaced.
- **Grow to the whole frame.** Passes are taken over in the order below, until all world rendering is
  native. The original path is then left only for what is not yet owned, finally the UI.
- **The job-level override is a proving step only** (see the appendix). It may be used briefly to run
  the packet builder and the terminal writers on real 2.12 frames, with per-frame fallback. It is not
  extended beyond that.

## The 2.12 frame build

These are the identities, from [../retail-v2.12.md](../retail-v2.12.md). Every address is a 2.12
address.

| Part | 2.12 seam | Role |
|---|---|---|
| Update | `0x000190D4` | calls the Regular phase (`0x001B3B50`, return `0x0001956C`) and, through `0x001B7CF0`/`0x001B7DDC`, the Main phase |
| Regular phase | `0x001B3114` | the depth/normal frame build: sort kicks (`0x001ABBB4`, returns `0x001B3894`/`…38AC`/`…38C4`), the producer (`0x001BD278`) and the depth root (`0x001B2ACC`) |
| Main phase | `0x001B7518` (calls returning to `0x001B7E68` and `0x001B7D74`) | the Main frame build: sort kick (`0x001ABBB4`, return `0x001B78A8`), the two joins (stub `0x00B7FA54`, returns `0x001B79A0`/`0x001B79B0`) and the root (`0x001AC834`, return `0x001B7A88`) |
| Flush submission | `0x001AC8C4` (the root's chunk), submit call returning to `0x001AD8BC` | allocates the flush job (`0x00B39868`), writes its root input, submits it (`0x00B38964`) |
| Job types | Main `0x01769730`, DepthNormal `0x01769800`, Shadow `0x017698D0` (confirmed by the seam trace) | the flush job type at job `+0x288` |
| Job return | `0x00B39E98`, `0x00B3A0E0` | jobs going back to the pool |

The cohort observers already scope each of these calls and read the job type, so
`MAG_RENDER_ADAPTER_SEAM_TRACE` confirms the table in a lab run.

## Where ownership is decided

Each owned pass goes through two seams:

1. **Arm at the phase entry.** At the scoped call into the pass's phase (Main: the calls returning to
   `0x001B7E68` and `0x001B7D74`), the adapter decides whether to try owning this update. It may try
   only when all of these hold:
   - the master switch is on and the pass is enabled;
   - the native worker can reserve a position;
   - the last update did not latch an error;
   - every 2.12 seam the pass needs is qualified.

   Arming changes nothing in the guest.
2. **Own or decline at the flush submission.** The flush job's submit call (return `0x001AD8BC`) is the
   last point before the pass's SPU work is kicked. By then the frame build has written the job's root
   input (family and bucket, group mask, pass object, semaphore offset, writer slot and continuation;
   [material-flush-job-v212.md](../behavior/material-flush-job-v212.md#root-input)), and the sort jobs
   for the pass have been kicked. Owning needs all of these:
   - the root input decodes and names the armed pass;
   - the sources are copied ("Reading the scene");
   - the packet is planned (`mag-render-behavior-glue::main_packet`);
   - the position is reserved;
   - every obligation in "What the skipped jobs fed" can be met.

   If all hold, a new submission hook continues after the submit call with the results the caller
   expects from a submission, and the job is not kicked. Otherwise the original submit runs and the
   pass is original for this update.

   This is a hook that skips an original call, in the form the controls stage already uses:
   `if (hook) goto <continuation>`, under its own compile guard (`main-submission` in
   `tools/v212_render_hooks.py`). The 2.12 lift settles its contract: the submit only pushes the
   job and stores its ticket in the job record, the caller reads no register the call sets, and the
   continuation is the return address `0x001AD8BC`, where the stage adds its own guarded label
   ([../retail-v2.12.md](../retail-v2.12.md#the-seam)). Main is told by its job type alone: the PPU
   hands fence slots out in submission order, so the terminal uses the slot the root input names.

## Reading the scene

At the flush submission, the pass's sort jobs have been kicked but may not have finished. No PPU wait
before the submission covers them: only a barrier inside the job queue orders the flush job after
them. The adapter therefore waits for their completion tickets itself, then copies the sources the
pass reads. For Main the packet arm does this
([../retail-v2.12.md](../retail-v2.12.md#mains-sort-completion)):
- it records the four sort tickets at the cohort's Submit seam inside the armed Main phase;
- it checks them against the queue's completion lanes, which is the game's own per-job rule;
- if one is pending, it repeats the queue's workload wake once, as the cohort observer does, and
  polls for at most the v1.0 observer's 2 s;
- it treats a queue reset seen at the Reset seams, a moved lane block or a pushed mark below a
  ticket as stale, and declines.

The sources the pass reads are:
- the cohort;
- the pass object;
- the setup record;
- mesh, material, technique and geometry records;
- textures;
- producer inputs.

This happens while the frame build is still inside the submission. The game cannot reuse those inputs
before the pass completes, and the pass now completes only when the adapter says so (below). So the
copy cannot tear, and no torn-capture guard or write watch is needed.

Cost is the open question. The copy and wait sit on the PPU thread, where the job's kick used to be.
The packet arm's seam trace prints each update's sort wait (`[mag-render-main-sort]`), so the PC run
measures the wait.
Two ways to shorten it, each kept only on a measured gain:
- Copy-free reuse of unchanged assets (the resident and content-identity caches in
  `mag-render-adapter-scene`), so only per-update records are copied.
- Moving the copy off the PPU thread. The submission returns after the waits, and an adapter thread
  copies. This is safe only while completion is held back until the copy ends ("Completion and waits").

Later stages read earlier, from the renderer's scene structures before the sort jobs. That removes the
sort jobs too (stage 5).

## What the skipped jobs fed

Every output of a skipped job has a consumer, and each must be satisfied:

| Output | Consumer | How it is satisfied |
|---|---|---|
| The pass's command stream in the shared ring: one contiguous stream from the run's cursor, an opening progress marker, a marker about every 32 KiB, a wrap marker and jump to the ring start when less than a chunk's room is left, and a 128-byte terminal chunk (no continuation jump) | the RSX consumer | A 2.12 stream terminal writer emits the pass's minimal stream: the opening marker, any reports, for Main its closing state, and the terminal chunk. It goes through the host terminal I/O table (#499) and watches its opening marker with the runtime's ring watch ("The ring position"), so the native packet is committed into the reserved position when the FIFO reaches it. The existing writers model the v1.0 contract (segment descriptors, continuations, per-slot semaphores) and are not used for 2.12 ([material-flush-job-v212.md](../behavior/material-flush-job-v212.md)). |
| Publication: put writes after the stream they cover; then the run's own fence slot (`put\|2`), the child-job wake, the epoch word and the 16-byte writer-state record | the RSX consumer (put), the next writer (fence table, epoch, state), the code that builds the next run's root input, and the SPURS kernel (wake) | The 2.12 terminal writer, in the recorded order. A pass waits until every earlier fence slot is done before it publishes, off the PPU thread. The wake is the `RendererRing` workload's SPURS ready-count byte at `0x1578010A` and is needed only with children, so an owned pass gives none. A wake must change only that byte, atomically, never the whole word (which holds workloads 8, 9 and 11); the terminal's optional wake does so since #521 ([material-flush-job-v212.md](../behavior/material-flush-job-v212.md#readers-of-the-other-effects)). |
| Progress semaphore `0x480` (ring offset and 2-bit generation), shared by every run | RSX waits and ring-space readers | written by the terminal with the recorded generation rule |
| Draws, from the flush job and its children | the pass's render targets, which later passes read | the native packet, drawn into the same targets (imported surface images) at the reserved position |
| Child jobs (material binding, Edge geometry), created into a shared 1,024-slot descriptor pool and job list that later runs of the update continue | the pool and job-list position read by later runs | not created; an owned pass adds no children, so the pool count and list position carry over unchanged to later runs |
| Reports: DepthNormal's per-item zpass reports (item *i* at report offset `0x81100 + 16 × i`, only for the items it draws) and its final pair (`16 × B`, then `16 × A`, carrying the last item's count); Main's final pair | the sort jobs, which every sort kick hands the per-item array; Main's sort jobs, which a job-chain gate holds until *B*'s record completes; *A*'s reader not identified ([material-flush-job-v212.md](../behavior/material-flush-job-v212.md#readers-of-the-reports)) | for DepthNormal, one native occlusion query per drawn item; once the receipt is terminal with its counts, the per-item records, then *B*, then *A* (`v212_depth_reports.rs`, inert: no caller yet). Lost counts write no per-item record, and *B* is then completed without a value so the gate opens. The owned Depth's terminal chunk then leaves the pair out (`DepthPair::ReportWriter`, C ABI flag `DEPTH_PAIR_BY_WRITER`), and the host owes exactly one `write_reports` or `release_final_pair` for every published run, counts or not, because Main's sort jobs wait on *B*'s completion word; DepthNormal is not owned yet. Main's final pair is written by its terminal, inside its closing state. |
| Main's RSX reference: its *set reference* command (counter + 1, just before the final report pair), the increment of the renderer's reference counter `0x01788648` and 1,000 added to `0x016242BC` (the last Main reference) | the RSX's reference register (polled by the PPU wait `0x001AE344`), the PPU's reference issuer `0x001AE568` and the per-update rebase `0x001B2624`; no reader of `0x016242BC` found | all three together or none ([material-flush-job-v212.md](../behavior/material-flush-job-v212.md#readers-of-the-other-effects)). The terminal writes no *set reference* command, so an owned Main passes no counter additions and reproduces none of the three (#521). Before #521 the stage-1 hook added 1,000 to `0x0162427C`, a wrong address that holds an unrelated word. |
| DepthNormal's re-arm of its arrival gate (the record at root input `+0x48`: countdown back to `0xFFFF`, arrivals back to 0) | the PPU's next use of the record two updates later (arrival registration `0x001C552C`, bias removal in the depth root `0x001B2ACC`), the arrivals and the barrier on the countdown; the gate wakes the flush runs' own workload | required, and only once the countdown reads 0. Without it the gate never opens again. The terminal waits, with no write, until the countdown reads 0, and its re-arm refuses to store over a non-zero countdown (#521). |
| Main's closing state: the restore bank (twice, around the report pair), the blended and terminal render state (sRGB off, every colour channel, depth write on, blending off, texture units 10, 11 and 15 off, polygon-offset fill off), two vertex-array resets and the nine end-of-Main bank calls, in the recorded order | the original passes after Main, through the RSX state and whatever the banks do | written by the 2.12 terminal after the opening marker, so after the native packet, with the banks the owned path reads from the pass record ([material-flush-job-v212.md](../behavior/material-flush-job-v212.md#mains-closing-state)). The initial, group-13, group-15 and auxiliary banks and the auxiliary records are not called: they belong to Main's own draws. Whether the closing state covers everything later work reads is open ([../retail-v2.12.md](../retail-v2.12.md#assumptions-a-pc-run-could-overturn), items 18–21) |
| Job completion | the PPU's waits on the pass (barriers, joins, job return to the pool) | "Completion and waits" below |

Inputs the native pass needs from passes that are still original reach it through the shared device:
- DepthNormal's depth, while DepthNormal is original;
- the shadow map, while Shadow is original.

They are imported RSX surfaces, ordered by the position reservation at the pass's terminal.

## The ring position

The native pass is committed into its reserved position when the command consumer reaches the
run's stream. The runtime offers two hand-off primitives
(`libs/video/rsx_native_handoff.h` in the pinned runtimes, the same in the v1.0 and 2.12 pins):

- **The source-owned ring arm** (`cellGcm_native_handoff_ring_arm`, then `_ring_publish`) reads
  the writer-state record when it is armed and admits the header only at that record's next
  position (or the one wrapped-tail shape). Publishing checks that the four state words are
  unchanged and the header words are in place, and the consumer waits at an armed, unpublished
  header. It fits a writer that owns the state record and writes at its next position, as the
  v1.0 slot-0 transport does.
- **The ring watch** (`cellGcm_native_handoff_ring_watch`) reads nothing when it is armed and has no
  publish step. When the consumer reaches the header it compares the header and argument, and up
  to two more words under masks, and reports exactly once, outside the registry lock: *arrived*
  (before the header is decoded, with the dispatch target), *mismatch*, *skipped* (a jump inside
  the ring passed over the header, or the consumer resynchronised), *expired* (after a given number
  of flips) or *VM retired*. The consumer never waits for a watch. A watch can be cancelled until
  its report starts; after that the report runs to the end.

A 2.12 run starts at the cursor its root input names. That cursor follows the previous writers'
commands, other writers included (the job submitted from the call returning to `0x001A5E20` takes a
fence slot before Main in traced updates), so in general it is not the writer-state record's next
position. The arm therefore refuses a 2.12 cursor, and it cannot be used without a runtime change.

The watch meets every need of the 2.12 stream terminal:

| Need | How the watch meets it |
|---|---|
| Consume before decode | the *arrived* report runs before the opening marker is decoded, on the consumer, with the actual dispatch target |
| Commit into the reserved position | only an *arrived* report may commit the native packet; every other report declines the position |
| No arm-time position rule | the watch reads nothing when armed; the terminal checks the cursor itself (inside the ring, aligned, reusable by the consumer reference, own fence slot in progress) |
| Tie to this stream | every progress marker starts with the same two words, so the watch also compares the release method and the release value, which carries the ring offset and generation: a stale marker from an earlier lap carries another generation |
| Armed before exposure | the watch is the terminal's first effect, before any guest write; the consumer cannot reach the header before a put past it, and the first such put is the terminal's own |
| Cancel | the host cancels the watch of a run that did not publish, so a later writer's put cannot make it arrive. A cancel fails only while the report runs, which needs a put of this run past the header; that report's decision stands, as an owned run is never replayed |
| Expiry | the terminal refuses a watch that never expires. A watch whose header is never reached (a resynchronisation, or a jump into the ring from outside it, which the runtime does not judge) expires after the given flips and declines its position |

The terminal (`crates/mag-render-adapter-scene/src/v212_stream_terminal.rs`) and the host terminal
I/O (`src/render_adapter/mag_render_terminal_io.cpp`, host table version 2) use the watch. Main's
v1.0 terminal keeps the arm. No runtime change is needed.

### The queue position on Vulkan: held from the arrival

On Metal the reserved position is a command buffer enqueued at the boundary and committed later, so
the GPU keeps the order and no CPU thread waits. Vulkan has no such slot: the runtime keeps the order
on the CPU, holding every original queue submission after the position until the native batch is
submitted. A hold that starts at the reservation, on the PPU thread at the submission, waits for the
command consumer to reach the header, and a present or fence wait that comes first waits for the
hold: PC arm B4 deadlocked this way. An empty Main therefore takes no native position, and the
reservation-time hold (`MAG_RENDER_VULKAN_RESERVED_COMMIT=1`) stays an explicit switch that arm C
must not use.

The lab's Vulkan commit uses the runtime's version-2 queue order instead (tekulvw/ps3recomp#233,
[native-queue-order-at-arrival.md](https://github.com/tekulvw/ps3recomp/blob/main/docs/native-queue-order-at-arrival.md)),
behind its own switch, `MAG_RENDER_MAIN_ARRIVAL_COMMIT=1`:

| Step | Thread | What happens |
|---|---|---|
| Owner create | PPU | the native Vulkan backend asks the host for its arrival order (`mag_render_host_vulkan_queue_order_arrival`); the host bridge requests the runtime's version 2 with a 250 ms hold deadline and adapts it to the backend's queue-order descriptor |
| Reservation | PPU, at the submission | the backend validates the packet's imports under a lease of their own and asks the order for a position, which the bridge only names: nothing is held |
| Watch armed | PPU, in the terminal, before the run can publish | the host terminal I/O hands the watch's cookie to Main (`armed`), which arms it for arrival (`arm_arrival`) |
| Arrival | command consumer, before the header is decoded | the runtime puts every earlier original submission on the queue and starts the hold; then the *arrived* report checks the inherited state, takes the hold (`take_arrival`) and binds its token to the named position, and commits the packet |
| Submission | native worker, without the lease | the worker encodes the batch and the backend submits it through the order; the bridge passes it to the runtime's `submit` with the bound token, so it reaches the queue exactly at the arrival, before the held work |

Every other outcome leaves no hold:
- a watch that does not arrive starts none;
- an arrival whose inherited state differs, or whose position could not be armed, declines without
  taking the hold, and the runtime abandons a hold not taken when the report returns;
- a position released unencoded abandons its bound hold;
- a run that does not publish disarms its cookie (`take_arrival` before the report).

A hold that outlives its 250 ms deadline is ended by the first thread that would wait for it. The
held work then reaches the queue in order, and the batch is refused as expired (the backend reports
a definite refusal, not a device loss, so the position completes declined). The runtime then
refuses queue-order reservations for the rest of that owner lifetime: only reservations latch, and
the owner itself is not marked failed. Submitting a finished batch inline at the arrival, with no
hold, is future work in the runtime's design.

The native change is small: the backend looks up the arrival order first, and treats an expired
submission as a refusal. The positioned commit path, the worker and Metal are unchanged.

### The inherited state: planned early, checked at the boundary

The packet starts from the pipeline state and texture units in force where the run's stream
begins, which the writers before it leave behind. At the submission that state does not exist yet:
the command consumer reaches the boundary later. Two ways were weighed:

- (a) read the state at the boundary, in the *arrived* report, and plan there. The plan would run
  on the command consumer, which must not wait, so it would have to be cheap or prepared.
- (b) plan at the submission with a predicted state, and at the boundary only check the
  prediction, declining the position on any difference.

The arm does (b). The runtime exposes what (b) needs: a bounded register snapshot
(`rsx_draw_engine_native_registers`, at most 256 registers, no mutation, allocation or wait) for a
caller that holds the serialized consumer, which the *arrived* report does. The runtime takes its
own dispatch-target snapshot at the same point and in the same way. The prediction is the
boundary the previous update's arrival read in the same VM; the check compares the decoded pipeline
state and texture units with the ones the plan used. The first owned update of a VM has no
prediction and is declined. Every arrival reads the boundary, with or without a packet, so the lab
counts how often the prediction would have held before any packet is prepared
([../retail-v2.12.md](../retail-v2.12.md#the-inherited-state)). If the boundary state turns out not
to repeat, the prediction needs another source (for example the final state of the writers before
Main); the check itself stays.

## Completion and waits

A skipped job never reaches the job manager. So no ticket is taken for it, no lane counter advances,
and nothing returns its job record to the pool. The adapter must therefore make the pass's completion
visible to the PPU in the form the game waits for:
- **At the submission:** the job is allocated but never submitted. The adapter returns its record to
  the pool through the game's own single-job return (`0x00B3A0E0` through its stub `0x00B7F874`).
  It must: the per-type reap (`0x00B39E98`) collects every allocated job of a type and waits on its
  ticket, and a job never pushed has only a stale ticket.
- **Waits:** barriers and joins on the pass must not complete before the native pass has finished
  with its inputs.

Which form the game uses is established before stage 1 is enabled, from 2.12 evidence: the barrier and
join seams the observers already trace, the job-return path, and the main thread's wait. Two
mechanisms are possible:
- The game waits on tickets: the skipped job contributes none, and the adapter holds the wait until
  its copy has ended.
- The game waits on a job-specific signal: the adapter publishes that signal when its copy has ended.

Either way, completion means "the inputs are no longer read", never "the GPU finished". GPU completion
and presentation stay separate events ([architecture.md](../architecture.md#contracts)).

An owned DepthNormal adds one wait that does hang on the GPU. Main's sort jobs are held until
DepthNormal's report at `16 × B` completes, and the original's RSX completes it after every per-item
report ([material-flush-job-v212.md](../behavior/material-flush-job-v212.md#readers-of-the-reports)).
A native DepthNormal completes it only when its packet's receipt is terminal and the counts are
written. Until then, Main's sort jobs, and so Main's flush submission, which waits for them, are
held. If the counts are lost, the pair must still be completed without a value.

## Per-frame fallback

- **Before the kick.** Every precondition is checked at the flush submission. If any fails, the
  original submit runs, and that pass is original for the update. Its source copy is dropped, its
  reservation abandoned, and the guest is untouched.
- **After the kick was skipped.** Nothing is replayed. If the packet cannot be committed (an inherited
  state mismatch at the boundary, or a device failure), the position is declined. The terminal still
  completes the guest's obligations, and the frame shows the last committed image of that target. The
  miss is counted, and a miss rate above a threshold disarms the pass for the rest of the session.
- **Pass groups.** Passes that share effects are owned together or not at all. DepthNormal and Main
  share deformation and group 1's depth-equal test, so once DepthNormal is owned, Main is owned in the
  same update or neither is.

## Order of passes towards the whole frame

| Stage | Owned | Still original | Exit (acceptance for the stage) |
|---|---|---|---|
| 0 (optional) | Main, by the job-level proving step (appendix) | everything else | packet builder and terminal writers run on real 2.12 frames with per-frame fallback; no crash or hang in a Training session |
| 1 | Main, at the submission | DepthNormal, Shadow, Other, sort/cull, UI | zero Main flush and child-job entries in owned updates; Main matches the original in frame dumps except depth-equal items; no slower than the original in the same build |
| 2 | DepthNormal + Main, sharing deformation | Shadow, Other, sort/cull, UI | as 1 for both passes; occlusion reports from native queries; no depth-equal artefacts |
| 3 | + Shadow (both cascades) | Other, sort/cull, UI | shadow map in the native graph; [shadow-pass.md](../behavior/shadow-pass.md)'s replacement obligations met |
| 4 | + Other | sort/cull, effects outside Main, UI | Other's content specified from its job recordings first |
| 5 | + render-only visibility, LOD and sorting, from the renderer's scene structures | effects outside Main, UI | sort jobs not kicked for owned passes; visibility outputs the game reads are produced natively |
| 6 | + effects, particles, lights, auxiliary views and post-processing | UI | every inventoried family supported, no normal-workload fallback |
| 7 | + UI | nothing | whole frame native; the frontend owns presentation ([acceptance.md](../acceptance.md) M6–M7) |

Every stage also needs:
- the removal accounting: obligations recorded before the decision, and outcomes reconciled through
  `verify_removal`;
- an interleaved Windows A/B against the original in the same build, in Training and in 256-bot
  Domination, recording:
  - frame rate, p95/p99 and MAG CPU;
  - FIFO busy time;
  - entries of the skipped jobs (zero when owned);
  - declines and misses by reason.

A stage becomes a lab default only after its exit holds, and a player default only after
[acceptance.md](../acceptance.md)'s gates.

## Interfaces to build

1. **Submission hook.** The 2.12 hook stage gains the arm scopes and the flush-submission skip, under
   their own guard.
2. **Completion hooks.** The 2.12 wait and return seams, once the evidence names them.
3. **Main window from the copy.** The `MainWindow` of `main_packet` over the copied sources. The
   copy, the cohort from the root input and the window with its unestablished inputs as named
   declines are in `v212_main_window.rs` ([../retail-v2.12.md](../retail-v2.12.md#the-212-main-window)).
   The setup is read from the copy ([../retail-v2.12.md](../retail-v2.12.md#mains-setup-on-212)),
   the inherited state is predicted and checked at the boundary ("The inherited state: planned
   early, checked at the boundary"), and the targets bind Main's colour and depth, and
   render-target textures, as imports by surface key (`v212_main_targets.rs`,
   [../retail-v2.12.md](../retail-v2.12.md#surface-identities)). Item texture sources are read by
   [material-textures.md](../behavior/material-textures.md), and asset textures are uploaded
   through the RSX address map the host passes, into a cache kept with the window's compiler
   ([../retail-v2.12.md](../retail-v2.12.md#asset-textures)). The planner reads the pass record
   with the 2.12 pass layout ([../retail-v2.12.md](../retail-v2.12.md#the-pass-record)), and
   reads Main's producer-generation flag from the renderer and its colour-target selector from the
   predicted boundary state, which the boundary check confirms
   ([../retail-v2.12.md](../retail-v2.12.md#mains-invocation-values)). Still needed:
   - a PC run of Main's sort confirmation at the submission, which the packet arm does;
   - a PC run of Main's closing state (the 2.12 terminal writes it with the restore and end-of-Main
     banks), and the auxiliary records, which neither the terminal nor the packet draws;
<<<<<<< HEAD
   - a PC run of the producers: with the flag enabled, as in every recorded run, the walk runs the
     stencil mask, the lighting producer (its depth-derived images made by ABI5 depth-colour
     steps, the shadow map imported by its depth key), the items and, in the finish, fog (its rows
     recovered from the group-13 bank, a colour snapshot of the surface it writes) and, with bank
     zero enabled, the quincunx resolve and the downsample; the synthetic windows plan whole
     packets ([../retail-v2.12.md](../retail-v2.12.md#the-main-producers-on-212));
=======
   - the group-15 producers with bank zero enabled (quincunx, downsample): with the flag enabled,
     as in every recorded run, the walk runs the stencil mask, the lighting producer (its
     depth-derived images made by ABI5 depth-colour steps, the shadow map imported by its depth
     key), the items and, in the finish, fog (its rows recovered from the group-13 bank, a colour
     snapshot of the surface it writes). With bank zero disabled, as in Training, the window
     plans its whole packet; with it enabled it declines at the quincunx event
     ([../retail-v2.12.md](../retail-v2.12.md#the-producers-the-builder-does-not-run));
>>>>>>> origin/main
   - a texture write watch, so uploaded images are reused by version instead of a counted
     snapshot read of every span, and native residency keys, so a packet need not carry every
     image's bytes.
4. **Game-side worker owner.** Create the scene worker on the borrowed Vulkan device, reserve and
   commit, and drain receipts off the FIFO thread. On Vulkan the commit holds the queue only from
   the watch's arrival ("The queue position on Vulkan").
5. **The host terminal.** A 2.12 stream terminal writer from the recorded contract, over the host
   terminal I/O table (#499) built into the adapter, with the ring watch's *arrived* report
   committing the reserved position ("The ring position").
6. **Native occlusion reports** for DepthNormal. The native half is done: ABI4 packets bracket
   draw ranges with queries, Metal, Vulkan and D3D12 count them on the GPU, the counts arrive with the
   terminal receipt, and `mag_render::occlusion::write_rsx_report` formats the RSX report record. The
   report rule is specified ([material-flush-job-v212.md](../behavior/material-flush-job-v212.md#reports)),
   and `crates/mag-render-adapter-scene/src/v212_depth_reports.rs` implements it as a library with no
   caller:
   - `DepthReportPlan::new`: from the decoded root input and the owned cohort, each item's record
     (`0x81100 + 16 × index`) and the final pair. It refuses another run kind, a missing or shared
     pair, an index whose record falls outside the 1 MiB report area or on the pair, and an index
     twice;
   - `DepthReportPlan::query_table`: from the packet's draw range of each item, one query per drawn
     item in draw order, exact counts by default, checked by `mag_render::occlusion`;
   - `DepthQueryTable::write_reports`: from a terminal receipt with its counts, the per-item records
     in slot order, then *B*, then *A*, each value before its completion word. A receipt that is not
     terminal, failed, lost its counts or has the wrong number of them writes nothing;
     `release_final_pair` then completes *B* and *A* without a value.

   Still to do:
   - the DepthNormal packet itself, with each item's draws contiguous so that one range covers them;
   - the host side of the final pair: `v212_stream_terminal.rs` leaves the pair out of an owned
     Depth's terminal chunk with `DepthPair::ReportWriter`, and the host must then run exactly one
     of `write_reports` or `release_final_pair` per published run;
   - a host step that takes the counts and calls the writer as soon as the receipt is terminal,
     because Main's sort jobs wait for *B* ("Completion and waits");
   - on Vulkan, have the SDK owner report `occlusionQueryPrecise`
     (`MAG_RENDER_HOST_FEATURE_OCCLUSION_PRECISE`); until it does, precise queries are refused there.

   Assumptions a PC run could overturn:
   - **The per-item base is fixed.** The sort kick names `0x81100`. Every recorded Depth run had
     *B* = `0x8000`, so a run with another *B* would show whether the original uses *B* + `0x110`.
   - **Counts versus visibility.** The sort jobs were not recorded. If they compare counts against a
     threshold, a native target with another resolution or sample count changes the outcome, and
     exact counts are not enough. If they test only for zero, `Precision::Visibility` would do.
   - **The gate on *B*.** That Main's sort jobs wait for *B*'s last word to become zero is read from
     the job-chain entry, not traced. If they do not wait, the writer's order still holds, but no
     sort job is held for it.
   - **The pair's values.** No reader of *B*'s or *A*'s value was found. The writer gives both the
     last drawn item's count, or 0 when nothing was drawn, where the original carries whatever
     count the counter held.
   - **Undrawn items.** The writer leaves their records alone, as the original does. What decides
     which items the original draws is not established, so a native pass may draw a different set.
     The sort jobs would then see a stale record for an item the original would have reported.
   - **Time stamps.** No reader of a record's time stamp was found. The writer stamps the records
     with consecutive values from a caller's start.
7. **Removal accounting events.**

## Evidence needed from 2.12

- **Observer seam-trace run.** Two runs were made (Training and Domination); the recipe and results
  are in [../retail-v2.12.md](../retail-v2.12.md#seam-trace-results).
  - **Answered:** the flush job types (Main, DepthNormal, Shadow), the sort job types, the join
    dependency, the Regular barrier's identity, the root frame and the marker register (r25).
  - **Answered, no fixed register:** camera and pass are not in fixed registers at the flush
    submission, so this design reads the run from its root input.
  - **Still open:** the minimap barrier's identity (it never fired), the corner block (inconclusive;
    the refined trace digests the blocks' separate ends) and the candidate seams (the refined trace
    records each firing).
- **Submission return value. Settled from the lift.** The caller reads nothing the submit returns
  ([../retail-v2.12.md](../retail-v2.12.md#the-seam)). The lab arm's run confirms that an update
  stays consistent with the job unkicked.
- **Material flush job-I/O recordings.** Analysed in
  [material-flush-job-v212.md](../behavior/material-flush-job-v212.md): the root input, the stream and
  publication contract, reports, children and inputs, for Training and Domination. In each update the
  runs go Depth, Other, Shadow cascade 0, Shadow cascade 1, Main, each with its own fence slot. The
  seam trace adds that fence slots are given out in submission order, so Main's slot is not fixed
  (5 in the recorded updates, 4 in traced updates without Other, 0 when Main runs alone).
- **Main's setup record. Answered from the lift and the recordings.** The flag fields are in the
  user block and the seventeen setup-bank references in the pass record, in v1.0's slot order
  ([../retail-v2.12.md](../retail-v2.12.md#mains-setup-on-212)). Still open: what each bank holds,
  which job recordings cannot show.
- **The state at Main's boundary.** Whether it repeats from update to update, which the
  prediction relies on: the packet arm's `boundary_compare` counter answers it in a lab run.
- **Where a run's cursor and epoch come from.** Partly answered. The seam trace's submission records
  show the PPU side filling the cursor and setting the run's own fence slot to its start offset ORed
  with 1 before the submission returns, and every earlier slot already done
  ([material-flush-job-v212.md](../behavior/material-flush-job-v212.md#submission-on-212)). So a
  skipped pass's terminal begins at the cursor the PPU wrote. Still open: who writes the epoch (every
  traced run had generation 0), and whether the next update's first run still gets a valid writer state
  after an owned Main.

## Appendix: the job-level proving step

For stage 0 only, a payload-override registrant for the Main flush module (`0x01362900`) may own the
job inside the job manager:
- it copies from the job's root input;
- it plans, reserves and writes the terminal through the same host table;
- it calls *finish* last;
- it returns false to run the lifted job.

This puts the packet builder and terminal writers on real frames before the submission hook exists.
It is not developed further, and it is removed once stage 1 runs.
