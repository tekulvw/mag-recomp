# Material flush jobs on retail 2.12

## Scope

Retail 2.12 runs four material flush SPU jobs: Main, DepthNormal, Shadow and Other. Together they
set the Training frame time. Per update they run one after another on one SPU worker, about 4.6 ms
of a 9.5 ms frame, and the main PPU thread polls while they run. This document prepares a possible
native replacement under [the clean-room method](../../native-graphics-reimplementation-method.md),
following the native Edge geometry precedent ([edge-geometry-job.md](edge-geometry-job.md),
[edge-geometry-job-v212.md](edge-geometry-job-v212.md)). It covers:

- the identity of the four 2.12 modules and how they are entered;
- the guest-visible contract the family has, as far as the retail v1.0 specifications already
  establish it, with each item marked as v1.0 evidence until 2.12 recordings confirm it;
- ordering and dependencies between the four runs, and whether they can run concurrently;
- the black-box capture that confirms or corrects the above for 2.12 ("Capture");
- a feasibility estimate and a qualification plan for a native implementation.

It contains no original code, layout or constant beyond the identities below. Nothing here was
derived from reading the 2.12 modules' code. The structural counts quoted under "Feasibility" come
from the lift's own statistics ([retail-v2.12-branch.md](../../retail-v2.12-branch.md)).

**Status: groundwork.** The identity and the job interface are established. The input and output
contract is established for v1.0 Shadow ([shadow-pass.md](shadow-pass.md)) and in part for v1.0
Depth and Main. For 2.12 it is a hypothesis until the recordings described in "Capture" are
analysed. No native implementation exists, and none may start until "Open questions" 1–4 are
settled.

## Identity

The 2.12 engine image is `mage_g`, ELF SHA-256
`705a6ec6a25458b2401b869e75e2904597304e2c06d9534a171a1dcd54aca2b3`. The modules are raw WWS job
modules (`profiles/retail-v2.12-spu-programs.json`), each loaded at local store `0x4000`:

| Run | Boot listing name | Module guest address | Image bytes | Module image SHA-256 | Job entry (LS) | Mean / p99 per job (Training) | Jobs per second |
|---|---|---|---|---|---|---|---|
| Main | `MaterialFlushMain` | `0x01362900` | `0x16600` | `6211be0ae19526fe140110a4667503f26355491add6563961efe33c6a2225bdb` | `0x17988` | 4.38 / 5.38 ms | 53 |
| DepthNormal | `MaterialFlushDepthNormal` | `0x01378F00` | `0x10BF0` | `404fb6e77301f15d4257ff5112ed8a9892925e5b2e5071278bbd949d15e8db53` | `0x12818` | 3.75 / 4.37 ms | 52 |
| Shadow | `MaterialFlushShadow` | `0x01389B00` | `0x10C70` | `709b45837fe07ec1dd3ea933a580bf5f324a5b66c3afbb862b8874f95198fdb7` | `0x129E8` | 1.09 / 1.57 ms | 104 |
| Other | `MaterialFlushOther` | `0x0139A780` | `0x110F0` | `5a19b87a1a19bdac263f9f59dae3fca66fd5728fffddec4bc1210a2c01ac401b` | `0x12D38` | 0.45 / 0.52 ms | 51 |

- The boot listing's GUIDs are the first 16 hex digits of these SHA-256 values.
- The timings are from `SPURS_JOB_LATENCY_STATS` on the 0.18.1 installer engine (defaults:
  `v1,const-indirect` lift, native WWS job manager, `SPURS_JOB_FAST`). Training ran at 105 fps on
  the Windows RTX 5090 PC.
- The run names come from matching run time per second between a sampler (which names modules by
  hash) and the statistics (which name them by address). Hash and address now agree through the
  table above.
- Two related modules:
  - `0x013AB880` (`BindMaterial`, about 14,500 jobs per second, 8.5 µs each);
  - `0x013C1880` (`EdgeGeomFull`, natively replaced by default).

  These are the per-item child jobs the flush runs create (see "Outputs"). They run on the other
  workers.

## Job interface

All four are WWS jobs, entered by the WWS job manager. That manager is the lifted policy module or,
by default on Windows and Linux (`PS3RECOMP_SPURS_NATIVE_PM=1`), the runtime's native manager. The
interface is the job manager's, the same as for the Edge geometry job
([edge-geometry-job-v212.md](edge-geometry-job-v212.md), "Job API"):

- **Entry.** `r3` holds the local-store address of the job context (0x80 bytes). `r1` is the job
  stack, and `r0` the return link. The job's record (commands, then its parameter data) and the
  buffers its record reserves and fills are in local store before entry.
- **Services.** *Get buffer* returns a 16-byte descriptor of a reserved buffer: set, buffer, DMA tag,
  local-store address and length, and the guest source when the manager filled the buffer.
  *Release buffer* frees a set. *Finish* is called once, may claim the next job, and returns its
  header.
- **Return.** `r1` and `r80`–`r127` are preserved. No return value is defined.
- **Inputs not in local store.** The job reads them itself with GETs and atomic line reads: the
  cohort, mesh, material and geometry records, the ring writer's state and similar.
- **Outputs.** Every output is guest memory, written by PUTs and line stores. A native
  replacement must produce the same guest bytes, in an order that keeps every concurrent reader
  correct ("Outputs").

## Inputs and outputs: what v1.0 establishes

The v1.0 family was studied for the render frontend, which replaces whole passes with native
rendering. Those specifications describe the passes' guest data in detail. A native *job*, as
opposed to a native pass, must reproduce the job's guest-visible output instead. The items below
are what those specifications establish about that output. Each is v1.0 evidence. The capture
confirms or corrects it for 2.12 ("Open questions").

### Root input

Main, Depth and Shadow are built by one job constructor and share one root input format
([shadow-pass.md](shadow-pass.md), "Invocation"). Its fields:

- a family and bucket;
- an enabled-group mask (Shadow: `0xFE`, groups 1–7);
- the run's pass object (render mode, technique override mask, geometry resource base);
- the run's progress semaphore offset;
- the writer slot and the continuation offset into the shared command ring.

A mask of 0 is a legitimate empty run that still meets its terminal obligations.

### Item lists

Each run consumes a visibility cohort: per-group item lists, sorted by the sort job, of 32-byte
item records with optional 112-byte transforms ([scene-plan.md](scene-plan.md), "Cohort"). For each
item the run locates the mesh record, primary material, technique, fragment microcode and partition
streams ([material-sources.md](material-sources.md), [geometry-streams.md](geometry-streams.md)).
Items are visited in cohort order: ascending group, then sorted order within the group.

### Command output

Each run writes RSX commands into one command ring shared by every run
([shadow-pass.md](shadow-pass.md), "Command output"; `crates/mag-render-adapter-scene` ring writer):

1. **Segments.** Commands go in segments of at most 8 KiB, each ending in a jump to the next, with
   one 32-byte segment descriptor per segment.
2. **Opening.** A progress marker: the run's semaphore offset, then a semaphore release. The
   release value is the ring offset of the following word, with the 2-bit ring generation in bits
   30–31.
3. **Pass state, vertex arrays, per-draw constants.** Shadow sets these once per run. Each draw then
   gets a vertex array 0 offset and format, and transform rows. Main and Depth also emit setup
   banks, group transitions and texture units
   ([material-setup.md](material-setup.md), [main-group-transitions.md](main-group-transitions.md)).
4. **Holes and child jobs.** Each drawn item gets a reserved command region that the run jumps over,
   and a 464-byte child descriptor, of one of two kinds. The child jobs (material binding, Edge
   geometry) fill the hole. For a minority of items the run writes the draw itself: an indexed
   triangle draw from local memory.
5. **Closing.** A 128-byte terminal segment: a progress marker, then a jump to the continuation.
   Slot 0 (Main) runs on into its next segment. The side slots (Depth, Shadow) always return through
   the continuation their input names.
6. **Publication.** After each batch of segments the run writes:
   - the ring put offset;
   - the writer slot word;
   - the epoch word;
   - a 16-byte next-writer-state record.

   Depth also writes report clears and reports.

### Side effects and completion

- **Child jobs.** The runs create work for other workers. In Training, about 278 material-bind jobs
  and about 3,400 Edge geometry invocations per update run alongside them. Which run creates which
  child is open question 2. A native run must create the same child work with the same
  descriptors, or own the children's work too.
- **Progress semaphores** tell the RSX consumer how far each run has got. Readers compare both the
  offset and the ring generation.
- **Completion.** The run's completion is the job manager's: the job returns, and the manager
  retires it and applies its dependency decrements. A native job keeps that contract, as native
  Edge geometry does: *finish* is called once, after every output is visible.

## Ordering and dependencies between the four runs

**Observed on 2.12 (Training statistics and sampler):**

- One update is two frames at 105 fps.
- Main and DepthNormal run once per update. Shadow runs twice per update, once per cascade, which
  matches v1.0's two Shadow runs. Other runs once per update.
- All four run on one worker, one after another. No other worker runs them, apart from 1.7 % of
  Other and Shadow time on one other worker.
- 93 % of their run time ends while the main thread polls at `0x001A5BFC`. That poll is about one
  5–6 ms wait per frame plus a few short ones.
- The last job to retire before a wait ends is never a flush job. It is a short tail job, `0x0140CA00`
  or `0x01418580`.

**v1.0 frame order:** scene depth and normal, then Shadow cascade 0, then cascade 1, then the
shadow-resolve pass, then Main ([shadow-pass.md](shadow-pass.md)).

**Dependencies (v1.0 evidence, to be confirmed on 2.12):**

1. **Shared ring writer state.** Every run allocates its segments from one ring and publishes the
   ring position, epoch and next-writer state that the next run starts from. Run *n+1* therefore
   reads what run *n* wrote. That is a data dependency, not just a scheduling choice.
2. **Command order is frame order.** The side runs (Depth, Shadow) are entered from the main
   command stream through their continuations. The RSX consumer must see Depth before Shadow,
   before the resolve, before Main. Their segments are chained, not independent.
3. **Shadow before Main.** Main's lighting samples the shadow map that the Shadow runs' draws
   produce. On the RSX side that is ordered by the texture-read semaphores. On the SPU side it
   needs no ordering beyond point 2.

**Can the four run concurrently on separate workers?** Not as the game drives them. Points 1
and 2 serialize them through the ring writer. Running them concurrently would need each run to
write a ring region reserved in advance, with the continuations stitched afterwards. That changes
the game's protocol, and no PPU-side switch provides it. Whether the job list also orders them
explicitly with gates or dependency counters is open question 3. Either way the cheap parallel win
is not available.

The dependency does not reach *inside* a run. A native implementation may prepare a run's items in
parallel on several host threads, then write the ring segments in order. Rule 7 of the method
allows this. A lifted job cannot do it.

## Capture

The recordings that settle the open questions are made in the lab with an opt-in switch on retail
2.12 engines (`src/mag_jobio_wws.cpp`). Nothing about them goes in Git.

| Variable | Effect |
|---|---|
| `MAG_JOB_IO_DIR=<dir>` with `MAG_JOB_IO_MODULES=<ea>[,<ea>…]` | Both set: record jobs whose resident code region was loaded from a listed module address. Either unset: inert. |
| `MAG_JOB_IO_COUNT=<n>` | Recordings per listed module (default 4). |
| `MAG_JOB_IO_SKIP=<n>` | Selected jobs passed over first (default 0). |
| `MAG_JOB_IO_ARM=<path>` | Record only while this file exists. Jobs seen while it is absent do not count. |

How it works:

- **Native manager required.** It needs the native WWS job manager (`PS3RECOMP_SPURS_NATIVE_PM`,
  the Windows and Linux default). Without it, it says so once and records nothing.
- **Hook.** It installs itself as the native policy modules' payload hook, after native Edge
  geometry, and passes every other entry to that hook unchanged.
- **Selected job.** For a selected job it starts the runtime's job I/O recorder, with the module
  address as the tag and the job entry as the entry pc. It then enters the lifted job through the
  runtime's own `spurs_native_pm_enter_job`, so the job runs exactly as it would without the
  capture, and ends the recording when the job returns or halts.
- **Recordings.** Each is the full v1 format of `tools/jobio.py`:
  - local store and registers at entry and at return;
  - every GET, PUT and atomic line operation with its data.

  Line operations at the manager's line areas (local store `0x1000`–`0x117F`) inside the *finish*
  call are the manager's claim of the next job, not the job's own.
- **Sidecar.** Under the native manager the service window holds no code. So
  `job-NNNN.services.json` lists every service call: slot, `r3`–`r6` on entry, `r3` on return.
  A replay answers the calls from it.
- **Interference.** The recorder copies and writes on the worker, so a recorded frame is slow.
  Nothing else changes.

Synthetic test: `tests/test_jobio_wws.py`.

The first capture requested:

- 24 recordings of each module in Training at a static spawn, and 24 in a busier scene;
- the arm file touched 30 s in-world;
- uploaded to the private validation bucket.

Because the recordings are consecutive on one worker, each set contains complete per-update
chains.

## Feasibility of a native implementation

### Size and complexity

| | Native Edge geometry (precedent) | Native material flush (estimate) |
|---|---|---|
| Guest output | one index list, produced vertices, one command hole | command segments with framing, publication and semaphores; pass and per-draw state; holes; child descriptors of two kinds; direct draws; Depth's reports |
| Inputs | one descriptor, stream slots, view record | root input, cohort, mesh, material, technique and geometry records, writer state |
| Floating point | central (deform, project, cull) | under 1 % of the work (earlier analysis); mostly copied rows |
| Code (C++) | 1,433 lines of source, 1,060 of test fixtures | Shadow about 2–3 k lines; DepthNormal 3–5 k; Main 6–10 k; Other unknown |
| Specification | one large document (1,045 lines) plus codec documents | Shadow mostly exists for v1.0; Depth partly; Main's command output is not specified as RSX words |

Each run is integer bookkeeping over material and draw records: pointer chasing, about 90 DMA
sites and about 220 interrupt-window branches per module. The difficulty is not the arithmetic. It
is the size of the bit-exact output contract: every command word, descriptor and publication word
is consumed by the RSX backend or by a child job.

### Expected speed-up

Edge geometry is the reference. Natively, the job's CPU per frame fell from about 70 ms to about
5 ms on Linux, roughly 14×, at 3.35–5 µs of native work per invocation. Lifted SPU code is slow on
the host for scalar integer work: scalar values in vector registers, a modelled DMA engine for each
transfer, and dispatcher transfers at interrupt windows. A native job reads guest memory directly
and needs neither. Expect 5–15× on the work itself, which would bring 4.6 ms per frame to about
0.3–0.9 ms per frame.

The frame gains only the part of the run time that is work and not waiting:

- If a run waits inside itself (for ring space the RSX consumer has not freed yet, or for child
  completion), native code does not shorten the wait. Open question 4 measures this from the
  recordings.
- Once the chain shrinks, the next limits are the RSX walker thread (69 % busy in Training) and
  the tail jobs.

With those caveats, a realistic Training gain is 20–40 % fps (105 to about 125–145). The ceiling
is set by the walker: about 6.5 ms of its own work per frame, so about 150 fps. Busier scenes gain
less in proportion, because more of their frame is elsewhere.

### Order of work

1. **Shadow first.** It has the smallest output: depth-only state, no textures, mostly
   descriptors and holes. v1.0 already has a near-complete black-box spec, and it runs twice per
   update (about 1.1 ms per frame).
2. **DepthNormal next.**
3. **Main last.**
4. **Other:** decide after the capture.

Each step is independently useful behind its own switch, as native Edge was.

### Risks

- **2.12 is not v1.0.** The modules are separate builds. Edge's contract did not change, but there
  is no such evidence yet for the flush family. Every v1.0 fact above must be re-confirmed
  black-box.
- **Output volume and exactness.** One wrong word corrupts a frame or hangs the RSX consumer.
  Refusals must be decided before the first guest write. Since a run can be several milliseconds
  of output, a native run should read and plan first and write last.
- **Concurrency.** The runs read data that other jobs and the PPU write, and the RSX consumer reads
  the ring while it is written. A native run must keep the original's publication order:
  segments before the put offset, descriptors before their consumers.
- **Waiting share.** If much of the 4.6 ms is waiting, native gains shrink (open question 4).
- **Clean-room discipline.** Only behaviour may be specified, never the original's local-store
  layout or step order.
- **Overlap with lifter work.** Better lifted code for these modules (another track) narrows the
  native gain. Both use the same recordings.

### Qualification plan

1. **Black-box census** of the recordings (`tools/jobio.py`, `tools/jobio_provenance.py`,
   `tools/jobio_rules.py`):
   - transfers per run;
   - output ranges and their sources;
   - polling (repeated reads of the same line);
   - cross-run provenance: what run *n+1* reads that run *n* wrote.
2. **Specification** of each run, in our own words, starting with Shadow (a 2.12 addendum to
   [shadow-pass.md](shadow-pass.md)'s "Outputs").
3. **Replay.** The recorded entry state, transfers and service answers are replayed against the
   native core. Every PUT, line store and published word must match, except where the
   specification gives a tolerance (none is expected).
4. **Mutation fuzzing,** as for Edge geometry. The original module runs in the SDK interpreter as
   an oracle on mutated recorded inputs, compared output for output with the native core:
   - group masks, including 0;
   - item counts;
   - ring positions near the wrap;
   - each ring generation;
   - empty cohorts;
   - each child kind.
5. **In game,** behind an off-by-default switch:
   - a refusal census (`*_STATS`);
   - a forced-refusal run;
   - visual parity from frame dumps;
   - an interleaved Windows A/B on Training and 256-bot Domination;
   - default-on only after that A/B, as native Edge geometry was.

## Open questions

1. **Root input on 2.12.** Is it the v1.0 format? Check the job record and parameter data in each
   recording against "Root input": mask, slot, continuation and semaphore offset per run.
2. **Command output on 2.12.** Are the segment, framing, publication and child-descriptor rules the
   v1.0 ones? Run the native ring writer's rules over the recorded PUTs.
3. **Why one worker.** Is the order enforced by the job list (gates or dependency counters in the
   job records)? Or only by the writer-state dependency, with a single lane claiming them? The job
   records' dependency commands and the recordings' start and end times answer this.
4. **Waiting share.** How much of each run's time is spent polling? Count repeated reads of the same
   guest line in each recording, and compare an interpreter replay's instruction count with the
   recorded wall time.
5. **Other.** What MaterialFlushOther draws, and from which input. Nothing in v1.0 covers it.
6. **Main's extra producers.** Which of Main's producer events (lighting, fog, group 12, 13 and 15
   work) are in MaterialFlushMain's own output on 2.12, and which come from other jobs.
