# Material flush jobs on retail 2.12

## Scope

Retail 2.12 runs four material flush SPU jobs: Main, DepthNormal, Shadow and Other. Together they
set the Training frame time. Per update they run one after another on one SPU worker, about 4.6 ms
of a 9.5 ms frame, and the main PPU thread polls while they run. This document prepares a possible
native replacement under [the clean-room method](../../native-graphics-reimplementation-method.md),
following the native Edge geometry precedent ([edge-geometry-job.md](edge-geometry-job.md),
[edge-geometry-job-v212.md](edge-geometry-job-v212.md)). It covers:

- the identity of the four 2.12 modules and how they are entered;
- the guest-visible contract the family has as the retail v1.0 specifications establish it, with
  each item marked established, changed or open on 2.12;
- ordering and dependencies between the four runs, and whether they can run concurrently;
- the black-box capture ("Capture") and the 2.12 job interface it establishes ("The interface on
  2.12");
- a feasibility estimate and a qualification plan for a native implementation.

It contains no original code, layout or constant beyond the identities below and the guest
interface facts the recordings show. Nothing here was derived from reading the 2.12 modules' code,
and nothing here describes their local-store layout or step order. The structural counts quoted under "Feasibility" come
from the lift's own statistics ([retail-v2.12-branch.md](../../retail-v2.12-branch.md)).

**Status: 2.12 job interface established from recordings; no native implementation.** The
identity and the job interface are established. The Training and Domination recordings ("Capture")
establish, for all four runs, the root input's writer fields, the command-output framing, the
publication, the report placement, how child jobs are created and how much of a run is waiting
("The interface on 2.12"). Several v1.0 rules do not hold on 2.12 ("Differences from v1.0").
Open questions 1, 2 and 4 are settled; 3, 5 and 6 are narrowed but still open. The item-level
command content (what each draw emits) is not yet specified for 2.12. No native implementation
exists.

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
are what those specifications establish about that output. Each is v1.0 evidence, now marked with
its 2.12 status from the recordings:

- **established**: holds on 2.12;
- **changed**: 2.12 differs, and "The interface on 2.12" gives the 2.12 rule;
- **open**: the recordings do not settle it.

### Root input

Main, Depth and Shadow are built by one job constructor and share one root input format
([shadow-pass.md](shadow-pass.md), "Invocation"). Its fields, with their 2.12 status (the 2.12
layout is in "Root input on 2.12"):

- a family and bucket. **Changed:** not in the 2.12 root input. The run's cohort arrives already
  resolved, as four list addresses in a separate 80-byte input record.
- an enabled-group mask (Shadow: `0xFE`, groups 1–7). **Changed:** the group-enable word is at
  user `+0x40`, stored there from the root call's group argument ("Root input on 2.12"). Its use by
  the run is not yet shown.
- Main's setup record (lists enabled, depth control, setup-bank references). **Changed:** lists
  enabled is user `u8 +0x44`, depth control user `u16 +0x4E`, and the seventeen setup-bank
  references are in the pass record at `+0x208` ("Main's setup on 2.12").
- the run's pass object (render mode, technique override mask, geometry resource base). **Open:**
  the 2.12 root input names no pass object.
- the run's progress semaphore offset. **Changed:** every 2.12 run uses offset `0x480`; there is no
  per-run semaphore field.
- the writer slot and the continuation offset into the shared command ring. **Changed:** the writer
  slot is 0 in every run, and no run jumps to a continuation. Runs are told apart by their job
  type; each has its own fence slot, given out in submission order ("Submission on 2.12").

A mask of 0 is a legitimate empty run that still meets its terminal obligations. **Open:** no
recorded run was empty.

### Item lists

Each run consumes a visibility cohort: per-group item lists, sorted by the sort job, of 32-byte
item records with optional 112-byte transforms ([scene-plan.md](scene-plan.md), "Cohort"). For each
item the run locates the mesh record, primary material, technique, fragment microcode and partition
streams ([material-sources.md](material-sources.md), [geometry-streams.md](geometry-streams.md)).
Items are visited in cohort order: ascending group, then sorted order within the group.

**2.12:** 32-byte item records and 112-byte transforms are **established**. The list format is
**changed** in form: four per-shard lists of 16-bit item indices, named by the input record
("Cohort input record"). The item's group is **changed**: it is bits 6–3 of byte 0, not bits 7–4.
Each shard's list is in group order, then v1.0's within-group order ("Item groups and order"). The
visiting order across shards and the group selection are **open**.

### Command output

Each run writes RSX commands into one command ring shared by every run
([shadow-pass.md](shadow-pass.md), "Command output"; `crates/mag-render-adapter-scene` ring writer):

1. **Segments.** Commands go in segments of at most 8 KiB, each ending in a jump to the next, with
   one 32-byte segment descriptor per segment. **Changed:** a 2.12 run writes one contiguous stream
   in chunks of at most 8 KiB, with no jump between chunks and no segment descriptor.
2. **Opening.** A progress marker: the run's semaphore offset, then a semaphore release. The
   release value is the ring offset of the following word, with the 2-bit ring generation in bits
   30–31. **Established,** with semaphore offset `0x480` for every run. The offset in the value is
   that of the release's own data word, as the native ring writer computes it.
3. **Pass state, vertex arrays, per-draw constants.** Shadow sets these once per run. Each draw then
   gets a vertex array 0 offset and format, and transform rows. Main and Depth also emit setup
   banks, group transitions and texture units
   ([material-setup.md](material-setup.md), [main-group-transitions.md](main-group-transitions.md)).
   **Open** for 2.12: the item-level command content is not yet specified.
4. **Holes and child jobs.** Each drawn item gets a reserved command region that the run jumps over,
   and a 464-byte child descriptor, of one of two kinds. The child jobs (material binding, Edge
   geometry) fill the hole. For a minority of items the run writes the draw itself: an indexed
   triangle draw from local memory. **Established** for the descriptors and the two kinds.
   **Changed** in detail: the hole begins with a jump to itself, which parks the consumer until the
   child overwrites it ("Holes"). Direct draws are **open**.
5. **Closing.** A 128-byte terminal segment: a progress marker, then a jump to the continuation.
   Slot 0 (Main) runs on into its next segment. The side slots (Depth, Shadow) always return through
   the continuation their input names. **Changed:** every 2.12 run ends with a 128-byte terminal
   chunk whose last command is the progress marker. There is no jump, and the published put ends
   the run's stream.
6. **Publication.** After each batch of segments the run writes:
   - the ring put offset;
   - the writer slot word;
   - the epoch word;
   - a 16-byte next-writer-state record.

   **Established** in content and order, with a 2.12 schedule: the put is written about every
   32 KiB, while the fence word, the epoch and the state record are written once, at the end
   ("Publication on 2.12").

   Depth also writes report clears and reports. **Established;** Main also writes two reports
   ("Reports").

### Side effects and completion

- **Child jobs.** The runs create work for other workers. In Training, about 278 material-bind jobs
  and about 3,400 Edge geometry invocations per update run alongside them. Which run creates which
  child is open question 2. A native run must create the same child work with the same
  descriptors, or own the children's work too. **Established:** every run creates both kinds,
  through a shared descriptor pool and job list ("Child jobs").
- **Progress semaphores** tell the RSX consumer how far each run has got. Readers compare both the
  offset and the ring generation. **Established.**
- **Completion.** The run's completion is the job manager's: the job returns, and the manager
  retires it and applies its dependency decrements. A native job keeps that contract, as native
  Edge geometry does: *finish* is called once, after every output is visible. **Established:**
  *finish* is the last service call, after the last publication write.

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

**Observed on 2.12 (recordings):** each update runs Depth, Other, Shadow cascade 0, Shadow cascade 1,
then Main, in that order. In those updates their fence slots were 0, 1, 2, 3 and 5. Fence slot 4
belonged to another writer, which writes between the second Shadow run and Main.

**Observed on 2.12 (seam trace):** fence slots are not fixed per run. Each update gives them out in
submission order, one per ring writer ("Submission on 2.12"). The traced updates that ran Depth ran no
Other, and their slots were Depth 0, Shadow 1 and 2, another writer 3 and Main 4. In updates where
Main was the only writer, Main had slot 0. The recordings' numbers are what an update with all six
writers gives.

**v1.0 frame order:** scene depth and normal, then Shadow cascade 0, then cascade 1, then the
shadow-resolve pass, then Main ([shadow-pass.md](shadow-pass.md)).

**Dependencies (v1.0 evidence, with 2.12 status):**

1. **Shared ring writer state.** Every run allocates its segments from one ring and publishes the
   ring position, epoch and next-writer state that the next run starts from. Run *n+1* therefore
   reads what run *n* wrote. That is a data dependency, not just a scheduling choice.
   **Changed in form, same effect:** no run reads the state record, the epoch word or the put word.
   Run *n+1* receives its start position and generation in its root input. That position lies
   after run *n*'s published next position plus other writers' commands. So the root input of run
   *n+1* cannot be final before run *n* has published. Within a run, the only ring state read back is
   the fence table, where every earlier fence slot must already read "done".
2. **Command order is frame order.** The side runs (Depth, Shadow) are entered from the main
   command stream through their continuations. The RSX consumer must see Depth before Shadow,
   before the resolve, before Main. Their segments are chained, not independent. **Changed in
   form, same effect:** on 2.12 the runs are consecutive stretches of one stream, with other
   writers' commands between them. There are no continuations.
3. **Shadow before Main.** Main's lighting samples the shadow map that the Shadow runs' draws
   produce. On the RSX side that is ordered by the texture-read semaphores. On the SPU side it
   needs no ordering beyond point 2. **Established** as far as the stream order goes.

**Can the four run concurrently on separate workers?** Not as the game drives them. Points 1
and 2 serialize them through the ring writer. Running them concurrently would need each run to
write a ring region reserved in advance, with the continuations stitched afterwards. That changes
the game's protocol, and no PPU-side switch provides it. Whether the job list also orders them
explicitly with gates or dependency counters is open question 3. Either way the cheap parallel win
is not available. The child-job pool and list add a further shared state: each run continues the
descriptor pool and the job list where the run before it stopped ("Child jobs").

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

**Taken and analysed (December 2026).** Two sets were recorded: Training at a static spawn, and
Domination. Each holds 24 recordings of each of Main, DepthNormal, Shadow, Other and the
material-bind child module `0x013AB880`. All are full recordings, with none truncated. That gives
192 flush runs: 24 per module and scene, with Shadow's 24 covering both cascades of 12 updates.
The analysis used only the recordings, their service sidecars and the three `tools/jobio*.py`
readers. The results are in "The interface on 2.12". The recordings and the analysis notes stay in
the private lab.

## The interface on 2.12

Every rule below held in every recorded run of the module it names, unless a count is given.
"Offset" means a ring offset: a guest address minus the address base of the root input.

### Root input on 2.12

The PPU builds each run's job command in guest memory (job `+0x280` header, `+0x28C` user
pointer). The command starts with the job manager's command list, which is ten 8-byte commands
(80 bytes) for Main and Shadow. Depth and Other carry two more commands (96 bytes). The run's
parameter block, the *user block*, follows the list. As delivered to the job, it starts at command
`+80` for Main and Shadow, matching the PPU-side user pointer, and at command `+96` for Depth and
Other. One command of the list names the cohort input
record ("Cohort input record"): its guest address is the word at command `+0x1C`.

User block fields (offsets from the start of the user block, big-endian):

| Offset | Type | Field | Evidence |
|---|---|---|---|
| `+0x00` | u32 | ring start (guest address) | a wrap jumps to its offset |
| `+0x04` | u32 | cursor: where this run's stream starts | first ring write of every run; filled before the submission returns (seam trace) |
| `+0x08` | u32 | ring size in bytes; ring end = start + size | the wrap rule |
| `+0x0C` | u32 | address of the put word | every put write |
| `+0x10` | u32 | address of the consumer reference (the RSX progress semaphore at semaphore offset `0x480`) | read once per run, at the start |
| `+0x14` | u32 | address of the 16-byte writer-state record | written once, at the end |
| `+0x18` | u32 | address of the epoch word | written once, at the end |
| `+0x1C` | u32 | epoch: the ring generation in bits 30–31 | carried by every release before a wrap |
| `+0x20` | u32 | address base: ring offsets are guest addresses minus this | every release and put value |
| `+0x24` | u16 | writer slot: 0 in every run | the native ring writer's slot field |
| `+0x26` | u16 | fence slot: the run's place among the update's writers, handed out by the PPU in submission order. In the recorded updates: Depth 0, Other 1, Shadow 2 and 3 (one per cascade), Main 5 (slot 4: another writer). The seam trace also shows Main with slot 0 when it runs alone, and with slot 4 after Depth, both Shadow runs and one other writer | the run's only fence-table write; the order rule is from the seam trace ("Submission on 2.12") |
| `+0x28` | u32 | address of the fence table (u32 entries; read as one 128-byte line) | read twice, written once |
| `+0x30` | u16 | report index *A*: the run's last report goes to offset `16 × A` | Depth and Main; 48 of 48 runs each |
| `+0x40` | u32 | group-enable word, from the root call's group argument | lift: the flush chunk stores it; values below |
| `+0x44` | u8 | Main: lists enabled, from the root call's lists argument. The three bytes after it are not part of the field | lift: the chunk stores one byte; 1 in all 48 Main runs ("Main's setup on 2.12") |
| `+0x48` | u32 | Depth only: address of the 16-byte arrival gate that Depth re-arms first ("Readers of the other effects") | 48 of 48 runs |
| `+0x4C` | u16 | report index *B*: the report before *A* goes to offset `16 × B` | Depth and Main; 48 of 48 runs each |
| `+0x4E` | u16 | Main: depth control, the root call's depth-control byte as a halfword | lift: the chunk stores it, and the Main root always passes 0; 0 in all 48 Main runs |

- **Observed, use not shown.** The u32 at `+0x40` was `0x0CFE` (Depth), `0x0002` (Other), `0xFE`
  (Shadow) and `0x0001FFFF` (Main) in every run. Its low half is the best candidate for the
  enabled-group mask; Shadow's value equals v1.0's. The byte at `+0x44` was 1 in every run.
- **Not part of the 2.12 contract as seen.** `+0x2C`, the v1.0 continuation offset, held values with
  no relation to the stream, and no run jumps to a continuation. The remaining bytes, from `+0x50`
  on, are not established; Main's setup-bank references, which v1.0 kept there, are in the pass
  record.
- **Per-update values.** Main's index *B* alternated between `0x8001` and `0x8002` from one update
  to the next. Depth's *B* was `0x8000`, and *A* was `0x8016` in every run of all four modules.
  Depth's record address at `+0x48` alternated between two neighbouring 16-byte records.

### Cohort input record

The job manager delivers an 80-byte record with the job, from the guest address the command list
names (its word `+0x1C`). The record changes from run to run, and its two views differ:

- **In guest memory at the submission** (PC arm C6, every Main submission of a Training run): a
  list of 8-byte transfer entries, each a byte count then a guest address, followed by zeros:

  | Entry | Bytes | Address |
  |---|---|---|
  | 0 | `0x100` | inside the job, at job `+0x180` |
  | 1 | `0x2F0` | the run's pass record (r19 at the submission) |
  | 2 | `0x140` | the run's marker block (marker base `+0x2FB0`, block 0 for Main) |
  | 3 + k, k = 0–3 | `0x10` | the head of shard list *k* (lists `0x2000` apart) |

- **As the job receives it** (the recordings): the job manager has carried out those transfers, so
  the job's copy reads `0x04300400` at `+0x00` and, per shard *k* at `+0x10 + 16k`, the list
  address then `16k`, `0x1000` and `0x00080002`: where each head landed in the job's memory.

A reader at the submission therefore takes each shard list's address from entry 3 + *k*, and can
check entries 1 and 2 against the pass record and marker block the submission names. Until C6 the
2.12 Main window read the job's view in guest memory and declined every run (`CohortRecord`).

- **Lists.** A list holds 16-bit item indices from its first byte on. The job manager delivers
  each list's first 16 bytes (its first eight indices) with the job, and the run reads the rest
  from list `+0x10` on, 16 bytes at a time. In all 48 Depth runs every item record the run read
  belonged to an index of its lists, the eight delivered indices of each list included, and so did
  1,528 item records of the 48 Main runs that no list read of the run names. An index *i* names the
  item record at the item base + 32 × *i*; the item base is word `+0xE4` of the run's pass record,
  as for Main. How a run finds the end of a list is not established.
- **Groups.** Each list holds its items in ascending group, and the marker block's counts give how
  many of each group it holds ("Item groups and order").
- **One list set per run kind.** Depth, cascade 0, cascade 1 and Main each have their own four lists,
  8 KiB apart. Other's four lists are 160 bytes apart in a separate area. This is where v1.0's
  family and bucket have gone: the PPU resolves them into these addresses.

### Item groups and order

These rules come from rebuilding each Main run's four lists in full from the recordings. The first
16 bytes of each list arrive with the job, and the run reads the rest. Every rule held in all 48
recorded Main runs (24 Training, 24 Domination): 192 lists and 97,038 items, with no exception.
Every index of every list was read, and every item record the run read belonged to one index.

- **The group is bits 6–3 of byte 0** (byte 0 shifted right by three). Bit 7 was clear in every
  item. v1.0 kept the group in bits 7–4, and that reading fails on 2.12. It puts groups 0 and 1
  together, and likewise 2 and 3, and 12 and 13. Its per-group totals then miss the marker
  block's counts in every run. The new reading matches the counts exactly. Bits 2–0 of byte 0
  are other data, and only the order below uses them.
- **The group is the mesh's group.** For every item, the group equals the material group of the
  mesh its record names (mesh `+0xBC`, read by the same run;
  [material-sources.md](material-sources.md)). This is the same relation v1.0 has between the
  census group and the mesh group ([scene-plan.md](scene-plan.md)).
- **A list is partitioned by group.** The first *count₀* indices of shard *k*'s list are group 0,
  the next *count₁* are group 1, and so on, where *countᵍ* is group *g*'s count in shard *k*'s
  part of the marker block. The groups appear in ascending order, and the counts sum to the
  shard's total.
- **Within a group, a list keeps v1.0's order.** Items compare by bytes 4–15 and then bytes 0–2,
  ascending, and equal keys may appear in either order. Order by the record's raw bytes 0–15
  fails in 869 of the 1,085 non-empty group runs, so the record's own byte order is not the key.
  With the group taken first, this is one ascending key for the whole list: 192 of 192 lists. Group 15
  appeared only in Domination, with seven items per run. Its items fit both this key and v1.0's
  group-15 key, raw bytes 0–15, so the window keeps v1.0's group-15 rule.
- **The run's reads do not show the visiting order.** The run reads item records eight at a time
  from each shard in turn, in list order within a shard. That is a prefetch pattern and says
  nothing about the visiting order. How the four shards are merged is still v1.0's rule: by group,
  then by the key above. That merge is not checked against the stream here.

**Evidence strength:** strong for the group field, the partition and the in-list key. All three
were checked on every item of every recorded Main run, in both modes, and the mesh-group relation
checks the group field independently. The cross-shard merge order is v1.0's and unconfirmed. Depth,
Shadow and Other lists were not rebuilt.

### Command output on 2.12

The hypothesis was the native ring writer (`crates/mag-render-adapter-scene/src/ring_writer.rs`).
Rule by rule:

1. **Contiguous stream. Different.** A run writes one contiguous stream from its cursor, in chunks
   of at most 8 KiB (mostly 8,192 or 8,064 bytes). Chunks start on 128-byte boundaries and are
   multiples of 128 bytes. No chunk ends in a jump, except at a wrap. No run
   writes a 32-byte segment descriptor, or any other 32-byte record. The ring writer's
   descriptor-ring reservation has no 2.12 counterpart in these runs.
2. **Progress marker. Confirmed.** It is four words: method `0x1D6C` with value `0x480`, then method
   `0x1D74` with the release value. The release value is the offset of that value word itself,
   that is the marker's offset + 12, ORed with the ring generation in bits 30–31. Every run's
   stream opens with a marker at its cursor. Every run uses semaphore offset `0x480`, which is
   writer slot 0 under the native writer's `(72 + slot) × 16`.
3. **Periodic markers. 2.12 schedule.** About every 32 KiB of stream (spacing mostly 28–32 KiB,
   31 KiB typical, shorter next to a wrap), the run ends a chunk with a progress marker. After that
   chunk is written, the run writes the put word with the offset just after the release word, that
   is the marker's offset + 16. Every put write in the recordings follows this rule. The opening marker is the only one
   with no put.
4. **Generation. Confirmed.** Every release carries the generation in force when it is written: the
   root input's epoch, then one more (mod 4) after a wrap. The wrap's own marker still carries the
   old generation. 2,789 releases were checked, with no exception.
5. **Wrap. Confirmed, at chunk granularity.** After writing a chunk, the run checks the bytes left
   before the ring end. If fewer than 8,320 (8 KiB + 128) remain, it closes the chunk with a
   progress marker and a jump to the ring start's offset, and publishes the put after the marker.
   It then continues at the ring start with the next generation. In 37 recorded wraps the bytes
   left were 128–7,296. After every chunk that did not wrap, at least 8,320 bytes were left. This
   matches the native writer's rule for slot 0, which jumps to the ring start only on a wrap.
6. **Terminal. Different.** The last chunk is 128 bytes: a no-operation (method `0x100`, value 0),
   then, in Depth only, the two final reports ("Reports"), then the closing progress marker. The
   rest is zero. There is no jump or continuation. The final put is the marker's offset + 16. The
   next writer may start at the end of this 128-byte chunk.
7. **Publication order. Confirmed.** At the end of every run, in this order:
   1. read the fence table;
   2. write the final put;
   3. write the run's fence slot with the final put ORed with 2 ("done");
   4. wake the child-job workload ("Child jobs");
   5. write the epoch word: the generation the next stream starts with, advanced if the run wrapped;
   6. write the writer-state record: next position, next position + `0x1FEC` (8 KiB − 20, the
      native writer's limit), next position, `0xFFFFFFFF`. The next position is the guest address
      just after the terminal chunk;
   7. call *finish*.
8. **Fence table. Confirmed where observed.** At the run's start, its own slot already holds its
   start offset ORed with 1 ("in progress"). The PPU side writes that value before the submission
   returns ("Submission on 2.12"). Every earlier
   slot reads "done", and every later slot is zero. The run writes only its own slot, once, after
   the final put. It also reads the table before its first periodic put. In every recorded run the
   run was the oldest writer in progress, so it published the put itself. The native writer's
   other case, an older writer still in progress, was never observed.
9. **Mid-run publication.** Only the put word is written mid-run. The fence word, the epoch and the
   state record are written once, at the end.

### Submission on 2.12

The seam trace (two lab runs, Training and Domination; [../retail-v2.12.md](../retail-v2.12.md#seam-trace))
records each submission's job type and, as the submission returns, the user block and the fence
table. Records of the kind `submit-input` show:

- **Job types at the flush submission** (the submit call returning to `0x001AD8BC`): Main
  `0x01769730` (reached from the Main root), Depth `0x01769800` (from the depth root) and Shadow
  `0x017698D0`. The user block's `+0x40` word tells them apart, with the values the recordings show
  for each run: Main `0x0001FFFF`, Depth `0x0CFE` and Shadow `0xFE`. Shadow is submitted twice per
  update, on consecutive fence slots. No Other run (`+0x40` = `0x0002`) was submitted in the traced
  updates.
- **Another writer.** Job type `0x0176A500`, submitted from the call returning to `0x001A5E20`, has
  the same root input layout and takes the fence slot just before Main's. Its `+0x40` word is 0, so
  it is none of the four flush runs. It matches the "another writer" before Main in the recordings.
- **Filled before the submission returns.** When the submission returns, the cursor (`+0x04`) is set
  and the run's own fence slot holds the cursor's offset ORed with 1. In a few records the job had
  already finished, and the slot read done. With rule 8 above (the run does not write the start
  value itself), this means the PPU side fills the cursor and sets the fence slot before the job
  can run. Every traced epoch (`+0x1C`) was generation 0, so the trace does not show who writes it.
- **Submitted after the previous run finished.** At every traced submission's return, every
  earlier fence slot read done, and every later slot was zero.
- **Fence slots in submission order.** Each writer's slot is one more than the previous writer's
  in the same update ("Ordering and dependencies").

### Holes

Each child job gets a hole in the stream, and its 464-byte descriptor names the hole's guest
address. That held for all 208,368 children of the 192 runs, as did the self-jump rules below.

- The hole starts on a 16-byte boundary with a jump to itself.
- Every 128-byte line inside the hole also starts with a jump to itself.
- The other bytes of the hole are unspecified, and they hold stale data from the run's staging,
  including stale copies of earlier markers.
- The run's commands continue after the hole, so the consumer stops at the hole until the child has
  replaced the self-jump.
- A replacement that owns the children's work need not reproduce the hole bytes. One that creates
  the children must reproduce the self-jumps.

### Reports

- **Depth: one report per drawn item.** For every item it draws, the run clears the zpass counter
  (`CLEAR_REPORT_VALUE` 1) before the item's first draw and writes a `GET_REPORT` of type 1 after
  its last draw, before anything of the next item. No draw lies outside such a bracket. Over all 48
  Depth runs there were 84,041 brackets, each holding:
  - one Edge hole (82,601);
  - two or three Edge holes (144 and 24): an item drawn in several parts;
  - or a direct draw (begin, draw, end) and no hole (1,272).

  Material-binding holes (1,920) always lie between brackets and get no report. Counted per hole,
  that is why 98.7 % of holes had a clear before them and 99.3 % a report after them.
- **Which record.** An item's report goes to report offset `0x81100 + 16 × i`, where *i* is the
  item's index: the value its cohort list holds, so its place in the shared item-record array
  ("Cohort input record"). This held for all 84,041 per-item reports, at offsets
  `0x81100`–`0x8B03F`. No index was reported twice in a run. Neither the item's place in the cohort,
  nor its record's contents, nor the root input's *B* and *A* change the offset.
- **Why `0x81100` is fixed.** The sort kick (`0x001ABBB4`) gives every sort job it submits the
  report area's address plus `0x81100` ("Readers of the reports"), so the per-item array starts
  there whatever the run's root input holds. *B* was `0x8000` in every Depth run, so
  `16 × B + 0x1100` fits the recordings too. No recording tells the two apart.
- **Which items.** The run does not draw every item it reads: it read 94,831 item records and drew
  84,041 (89 %). An item it does not draw gets neither a clear nor a report, so its record keeps
  what it held. The record's group nibble and camera bits do not decide this; what does is not
  established.
- **Values.** Every report was type 1, the zpass sample count, and every clear had value 1. A
  report's value is the number of samples that passed the depth and stencil tests since the last
  clear, so over all of the item's draws. A count is 32 bits.
- **Depth's terminal.** After the last item, the run adds `GET_REPORT` type 1 at `16 × B`, then at
  `16 × A`, immediately before the closing progress marker, so before the final put. Between the
  last item's report and the pair there is no draw and no clear, so both carry the last drawn item's
  count.
- **Main.** It writes no clear. It writes the same pair, `16 × B` then `16 × A`, 452–588 bytes
  before its terminal chunk.
- **Shadow and Other** emit no report method.

The RSX writes the report values when it executes these commands. Other code reads them, not the
flush jobs.

#### Readers of the reports

Found in the lifted PPU code and the ELF's TOC slots. "Strong" and "inferred" are used as in
"Readers of the other effects".

- **The report area.** The game's report objects (initialised by `0x001A0B78`, called through
  `0x001A0CA8`) hold a 16-bit index at `+8` and their record's address at `+0`. That address is
  the report area's address, read from `0x01681804`, plus 16 × index. The initialiser zeroes the
  record's last word and checks that the record's IO offset is `0x0E000000` plus 16 × index. So the
  reports live in main memory, at the RSX's main-memory report location, and a `GET_REPORT` offset
  is an offset into this area. A record is the public RSX report format: a 64-bit time stamp, the
  32-bit value, then a 32-bit word that the RSX writes as zero (strong).
- **The per-item records: the sort jobs.** The sort kick `0x001ABBB4` (TOC slot `0x1C1C`) writes
  the report area's address plus `0x81100` into job parameter `+0x10` of every sort job it submits.
  That includes the depth phase's sorts (returns `0x001B3894`, `0x001B38AC`, `0x001B38C4`) and
  Main's (returns `0x001B78A8`, `0x001B7C5C`). Strong for the address path. The sort jobs were not
  recorded, so how they read a record (the count, the count against zero, or a threshold) is not
  established. Inferred from the order of the phases: Main's sort jobs read the counts Depth wrote
  earlier in the same update, while the depth phase's sorts run before Depth and can only see the
  previous update's.
- **B's record: the gate in front of Main's sort jobs.** Depth's *B* is the index of the report
  object at `0x017689A0`: the flush submission reads it through TOC slot `0x1D88`. Before it submits
  Depth, the depth root (`0x001B2ACC`, TOC slot `0x1FB8`) makes that record's last word non-zero
  (halfword `+0xC` = 1, halfword `+0xE` a value of its own). Before each of its sort kicks, the
  Main phase (`0x001B7518`) passes the same object to `0x001B0DF8`. That function builds a job-chain
  entry that names the record's last word. Strong for the code paths. Inferred: the entry holds
  Main's sort jobs until the RSX's report at `16 × B` has written that word back to zero. So *B*'s
  value is not what is read: its completion signals that every per-item record of the update is in
  place.
- **A's record.** Depth and Main both end with a report at `16 × A`. Its reader was not identified.

#### What a native Depth must do with the reports

- Count each drawn item's samples with one occlusion query over all of its draws. Keep exact counts
  until the sort jobs' reading is known.
- Write each count as the item's record: time stamp and value first, then the zero word.
- Leave the records of items it does not draw untouched, as the original does.
- Then write *B*'s record, then *A*'s, both after every per-item record. Each carries the last
  drawn item's count.
- If the counts are lost, write no per-item record: a guessed count is worse than last update's.
  *B*'s record must still be completed, or Main's sort jobs wait for ever. Completing its last word
  alone, without a value, lets them run on the previous records, as they already do for the items
  not drawn.
- When the counts are written after GPU completion, the owned run's terminal chunk must not also
  carry the pair. The RSX would complete *B* when its consumer passed the terminal, before the
  per-item records are in place. The 2.12 stream terminal
  (`crates/mag-render-adapter-scene/src/v212_stream_terminal.rs`) leaves it out when told to
  (`DepthPair::ReportWriter`, "Depth's final pair with a native report writer").

`crates/mag-render-adapter-scene/src/v212_depth_reports.rs` implements the plan, the query table
and these writes, off by default and with no caller yet.

### Inputs read

Per run, the median GETs (Training and Domination together):

| Input | Depth | Other | Shadow | Main |
|---|---|---|---|---|
| Cohort lists (16 B) | 246 | 7 | 46 | 250 |
| Item records (32 B) | 1,978 | 74 | 386 | 2,021 |
| Transforms (112 B) | 1,581 | 73 | 256 | 1,882 |
| Records past the ring end in the ring's address area (`0x70200000` up; mostly 544 B) | 1,134 (602 KiB) | 78 | 185 | 672 (357 KiB) |
| Other records of 96 bytes or less | 4,871 | 2,386 | 1,293 | 38,470 |
| Other records over 96 bytes | 1,715 (871 KiB) | 143 | 242 | 1,475 (569 KiB) |
| Consumer reference | 1 | 1 | 1 | 1 |
| Fence table | 2 | 2 | 2 | 2 |

- **Where the addresses come from.**
  - The list addresses come from the input record.
  - The reference and fence-table addresses come from the user block.
  - The item, transform and other record addresses were not traced. By the v1.0 specifications
    they are the mesh, material, technique and partition records of the items.

- **Fixed objects.** At its start every run reads a few small records at fixed guest addresses that
  the root input does not name. All runs read 32-byte records at `0x15E80CE0` and `0x15E80D50`.
  Main and Other also read `0x15E80DC0` and `0x15E80E30`, and runs read one to three more records
  near `0x01788000` and `0x01791000`.
- **Re-reads.** Main's many small reads are mostly repeated reads of the same records: one record
  pair was read over 2,000 times in one run.
- **Previous runs' outputs.** Read back only through the fence table, which holds the done values of
  the earlier runs, and the consumer reference. For Other, Shadow and Main, the reference at the
  run's start equalled the last release of the writer in the fence slot before it in 136 of 144
  runs, so the RSX had already caught up. At Depth's start it varied. No run reads the state record,
  the epoch word or the put word. The descriptor pool and the job list continue from the previous
  run ("Child jobs").

### Child jobs

Children per run (minimum–maximum over the recordings; Bind is `0x013AB880`, Edge is `0x013C1880`):

| Run | Training: Bind + Edge | Domination: Bind + Edge |
|---|---|---|
| Depth | 35 + 1,700–1,712 | 45 + 1,747–1,753 |
| Other | 65 + 77 | 65 + 77 |
| Shadow cascade 0 | 16 + 277–284 | 12 + 147–150 |
| Shadow cascade 1 | 21 + 627–633 | 23 + 355–359 |
| Main | 183 + 1,725 | 376 + 1,832–1,835 |

- **Descriptors.** A child descriptor is a 464-byte job command for its module, and it names the
  hole's guest address. The run writes it into a pool of 1,024 slots of 464 bytes.
- **The pool.** The pool's control line (guest `0x01768E00` in both sets) holds a claimed count at
  `+4`, the capacity (1,024) at `+8` and the base address at `+0xC`. A run claims slots 32 at a
  time with a line-atomic update of the count. Within an update each run continues the count where
  the previous run stopped. The count is zero again at the start of the next update's Depth run.
- **No services.** The service calls per run are three *get buffer*, two *release buffer* and one
  *finish*. No service creates a child.
- **Enqueueing.** Children are enqueued in the job list of a job-chain object (guest `0x01768E80`;
  list base `0x15A28A00`, 1,024 entries per 8 KiB block). Each entry is 8 bytes, added with
  line-atomic updates:
  - `0x00800001` and the descriptor address: a material-bind child;
  - `0x01000001` and the descriptor address: an Edge child;
  - `3, 0`: padding;
  - `4, n`: a block switch.
- **Block switch.** When the list moves to the next block, the run:
  1. reads the chain's state line (`0x01768F00`) three times;
  2. clears the next 8 KiB block;
  3. writes `0, 0xFFFFFFFF, 0xFFFFFFFF, 0xFFFFFFFF` at `0x01768F40 + 16 × block`.
- **Wake-up.** After appending, the run sets the SPURS ready count of the workload that runs the
  children to 5, with a line-atomic update. It does this once more in the end-of-run publication.
  The job-chain object names that workload: its word `+4` is the SPURS instance (`0x15780100`), its
  word `+8` the workload id (10), its word `+0xC` the ready count (5), and it is named
  `RendererRing`. The instance's first 16 bytes hold one ready-count byte per workload (the SDK's
  `cellSpursReadyCountStore` interface), so the update is the byte at `0x1578010A`. Seen as a word,
  `+8` of the instance becomes `0x500` ("Readers of the other effects").

### Waiting (open question 4)

A *poll* here is a line read that repeats the previous read of the same line unchanged.

| Run | Polls per run | Note |
|---|---|---|
| Depth | 6–10 | repeated reads of job-chain lines, mostly at list block switches |
| Other | 1 | |
| Shadow | 1–5 | |
| Main | 10–14 | one run excepted |

- **The exception.** One Main run, the first recorded after the 24 recorded material-bind
  children, read the chain state line 55,059 times waiting for a free list block. It took 13.0 ms
  against the 7.8 ms median.
- **No ring-space wait.** Every run reads the consumer reference exactly once.
- **Steady state.** No time is spent waiting. Waits happen only when the child-job chain falls
  behind the list, and the recording itself slows the children. So the 2.12 run time is work,
  apart from the recorder's own cost. Median recorded times were Depth 5.5/6.7 ms, Other 0.8,
  Shadow 1.1 and 2.2 / 0.8 and 1.6, and Main 7.8/9.3 (Training/Domination). Unrecorded runs take
  less ("Identity").

### MaterialFlushOther (open question 5)

- **Order and slot.** Other runs second in the update, after Depth, with fence slot 1 in the
  recorded updates.
- **Root input.** It uses the same root input layout, with `+0x40` = `0x0002`.
- **Cohort.** Its own four lists are 160 bytes apart, outside the main cohort area. They name 74
  item records, 73 of them with transforms, in every run of both scenes.
- **Reads.** It reads the same kinds of records as the other runs, by size and area, at about a
  ninth of Depth's bytes read.
- **Writes.**
  - 10–11 chunks, about 75–80 KiB of stream;
  - an opening marker, then two periodic markers and the closing one (one more with a wrap);
  - 142 children (65 material-bind, 77 Edge) in every run;
  - no reports;
  - no list block switch;
  - the standard publication.
- **Still open:** which objects these 74 items are.

### Other effects

- **Depth, first.** Before anything else, Depth updates the 16-byte record named by user `+0x48`
  with a line-atomic store: the halfword at `+4` becomes `0xFFFF`, and the word at `+8` becomes 0.
  The record's word 0 holds the SPURS instance address (`0x15780100`).
- **Main, last.** Just before its final publication, Main adds 1 to the word at `0x01788648`, and
  1,000 to the word at `0x016242BC`, each with a line-atomic update (48 of 48 runs each). Earlier
  revisions of this document named `0x0162427C` for the second word. No run touches that address,
  which holds an unrelated initialised value.
- **Main's reference command.** Main's stream carries exactly one RSX *set reference* command
  (method `0x0050`; the word `0x00040050` and one value), in 48 of 48 runs. It sits 8 bytes before
  the first of the two final `GET_REPORT` commands, in the chunk before the terminal chunk. Its value
  is the word at `0x01788648` before Main's increment, plus 1.

### Readers of the other effects

The readers were found from the ELF's TOC slots and the lifted PPU functions (identities below), from
all 240 job recordings (Main, Depth, Shadow, Other and the material-bind child; the Edge child and
the sort jobs were not recorded), from the seam trace, and from the runtime's SPURS implementation.
"Strong" means code or every recorded run shows it; "inferred" means it follows from the protocol
but the reading code or job was not observed.

**Main's first word: the renderer's RSX reference sequence.** `0x01788648` is a field of the
renderer object (`0x01785480` + `0x31C8`). It holds the last *set reference* value handed out.

| Reader | What it does with the value | Evidence |
|---|---|---|
| PPU `0x001AE568` (called from `0x0021A880` and `0x0021CB80`) | adds 1 (plain read and write), writes a *set reference* command with the new value into the PPU's command buffer (`0x0077D680`), and returns the value | strong |
| PPU `0x001AE344` (after `0x0021A880`) | sleeps in 10 µs steps until the RSX's reference register (the GCM control register's reference word) has reached that value. This is a wait on GPU progress | strong |
| PPU `0x001B2624`, once per update from the update function (`0x000190D4`) | starts the update's block of reference values: the new base is the old base (renderer `+0x31C4`) + 1,000, or the counter + 1 if that is larger; base and counter both take it | strong |
| Main (SPU) | takes the counter + 1 for its own *set reference* command and publishes it with the increment | strong (48 of 48) |
| The RSX | sets its reference register from Main's command, not from the counter | strong |

In every recorded update the counter at Main's run still equalled the update's base, and
consecutive Main runs read values exactly 1,000 apart. So in these updates the PPU handed out no
reference between the start of the update and Main. The PPU's waits only wait for values the PPU
handed out itself, which come after Main's. No other recorded job touches the counter.

**Main's second word: the reference value of the last Main pass.** `0x016242BC` is a standalone
initialised global (initial value 1). Main adds 1,000. The value after the addition equalled this
Main's reference value in 48 of 48 runs, and the value before it equalled the previous Main's in
every pair of consecutive recorded runs.

| Reader | Evidence |
|---|---|
| PPU: none found. The only code that names the address is an accessor (`0x00B22ED0`, through the stub `0x00B7FA64`) called by the flush submission (`0x001AC8C4`). The submission writes this address and the first word's address into the job it submits (job parameters `+0x138` and `+0x134`) | strong for the address paths; no read of the value was found |
| SPU: only Main's own read-modify-write. Depth, Shadow, Other and the material-bind child never touch it, and no child descriptor carries the address | strong for the recorded modules |
| RSX: none | no recorded stream names the address |

**Depth's record: an arrival gate in front of the pass.** The record at user `+0x48` alternates
between `0x0176A890` and `0x0176A8A0`, one per update. Its layout:

| Offset | Content |
|---|---|
| `+0x0` | SPURS instance (`0x15780100`) |
| `+0x4` | u16 countdown |
| `+0x6` | u8 workload id (6 in the recordings) |
| `+0x7` | u8 ready count to store when the gate opens (5) |
| `+0x8` | u32 number of arrivals registered (5 at Depth's start) |

The protocol, in our words: the countdown starts at a bias (`0xFFFF`) and each arrival takes one
off. Once the PPU knows how many arrivals it registered, it removes the rest of the bias,
`0xFFFF` − arrivals. Whoever brings the countdown to zero stores the record's ready count for its
workload, which wakes that workload. Depth's update re-arms the gate: countdown back to the bias,
arrivals back to 0.

| Reader | What it does | Evidence |
|---|---|---|
| PPU `0x001C552C` (record TOC slots `0x24F4` and `0x2504`, TOC `0x015ECA10`) | registers arrivals: adds 1 to `+8` once per arrival, atomically; then removes the bias | strong |
| PPU depth root `0x001B2ACC` (TOC slots `0x1FC4` and `0x1FC8`; the per-update choice is the word at `0x01688290`) | reads `+8`, removes the bias from the countdown atomically (`0x00801320`), and if that opens the gate, calls `cellSpursReadyCountStore` itself (import stub `0x0115F2AC`). It then registers a barrier on the countdown's address (`0x00802688`, chain object `0x01768C00`; the seam trace's barrier at return `0x001B2D74`) and submits Depth with the same record at `+0x48` | strong (code and seam trace) |
| PPU `0x001B3B5C` | initialises records of this kind: bias, no arrivals, workload and ready count | strong |
| The arrivals and the barrier on the countdown (SPU side) | take one off the countdown each, the last one storing the ready count; the barrier waits for zero | inferred: not recorded |

Depth found the countdown at 0 with 5 arrivals in 48 of 48 runs. So Depth ran only after the gate
had opened. That is consistent with the barrier holding it, and with the gate's workload being the
one the flush runs belong to ("The child-job wake" below). The re-armed state is next read when
the record comes round again, two updates later.

**The child-job wake.** The byte at `0x1578010A` is the SPURS ready count of workload 10, the
`RendererRing` workload that runs the children ("Child jobs"). Its readers are the SPURS kernel,
which runs a workload while its ready count is non-zero, and that workload's own scheduling, which
lowers the count as it runs out of work. Before the update the count read 0 in most appends (Depth
3,626 of 3,800, Main 5,221 of 5,694), and 1 to 5 in the rest. The neighbouring ready-count
bytes (workloads 8, 9 and 11) read 0 in every update. The runs' own updates never changed another
byte of the line, though other workloads' counts in it (workloads 1 and 6) were non-zero at times.
The only other change came in the job manager's finish step after 7 runs, which lowered workload
6's count from 4 to 0. So workload 6, the workload of Depth's gate, is the one the flush runs
themselves belong to.

**Whether a skipped run must reproduce each effect:**

- **Main's two words and its reference command: together or not at all.** The increment reserves
  the value that Main's own *set reference* command carries, and the second word records it. A
  native Main reproduces all three: the command with the counter + 1 immediately before its final
  report pair, the line-atomic increment of `0x01788648`, and 1,000 added to `0x016242BC`. Leaving
  out all three is also consistent with every reader found: the update's base and the PPU's next
  value still come after every value already handed out, and nothing found waits for Main's value.
  Doing only part breaks that pairing. An increment without the command hands out a value the RSX
  never sees. None of the readers found waits for it, but the second word would then name a
  reference that never arrives. A command without the increment repeats a value the PPU hands out
  next. Adding 1,000 to `0x0162427C`, the address earlier revisions gave, corrupts an unrelated
  word.
- **Depth's gate update: must be reproduced, after the gate has opened.** Without it, the record
  keeps a countdown of 0 and its arrivals. Two updates later, more arrivals are registered and the
  bias removal leaves a non-zero countdown that the arrivals can never bring to zero. The gate's
  workload is then never woken, and the barrier never opens. Re-arming before the countdown has
  reached zero loses the arrivals still in flight in the same way. So a native Depth re-arms only
  when the countdown reads 0, before the record comes round again. The original's single line-atomic
  store may be split (countdown, then arrivals): with the countdown at 0, nothing else writes the
  record until its next use.
- **The child-job wake: only with children.** A run that enqueues no children has no wake to give.
  A writer that does wake must change only the byte at `0x1578010A` (to 5), atomically against the
  SPURS kernel. Writing the whole word `0x500` at `0x15780108` would clear the ready counts of
  workloads 8, 9 and 11.

### Main's setup on 2.12

Main's v1.0 setup record ([material-setup.md](material-setup.md)) has moved: the flag fields to
the user block (`+0x40`, `+0x44`, `+0x4E` above), the seventeen setup-bank references to the
`0x2F0`-byte pass record the run receives, at `+0x208`. The flush chunk fills that table before the
submit call, from a double-buffered set of handles, so consecutive updates name alternating banks.
The slots keep v1.0's order (three initial, group 13, two group 15, auxiliary, restore, nine
end-of-Main banks), and every recorded Main stream calls them where those roles put them. The
behaviour is in [material-setup.md](material-setup.md#retail-212) and the evidence in
[../retail-v2.12.md](../retail-v2.12.md#mains-setup-on-212).

Main's command content around the calls, as far as it bears on the setup (all 48 runs):

- the stream opens with the progress marker, sRGB output on, the three initial calls, then the
  start-of-walk state (v1.0's `MAIN_DEFAULTS` with depth bounds on);
- the group transitions write v1.0's values, except the depth-bounds range, which is
  `[0.55, 1.0]` instead of v1.0's `[0.46, 1.0]`;
- after the last group: the auxiliary call and the auxiliary records, the restore call (in
  Domination followed by one more item), the *set reference* command and the report pair, the
  restore call again, the blended and terminal render state, and the nine end-of-Main calls in
  v1.0's order, each group after a vertex-array reset ("Main's closing state").

A replacement that skips Main must account for the nine end-of-Main calls and the restore call:
they run work the job does not see (the banks are read by the RSX). The 2.12 stream terminal
writes them, with the register writes around them, when its caller passes the banks ("Main's
closing state").

### Differences from v1.0

- **Slot and semaphore.** Every run writes as slot 0, with semaphore offset `0x480`. v1.0 Shadow
  used `0x490` and `0x4A0`, and Depth `0x4B0`. Runs are told apart by their job type, and each
  takes the next fence slot in submission order.
- **No continuation.** No run, Depth and Shadow included, returns through a continuation. Each run
  ends at its final put, and other writers continue the stream.
- **No segment descriptors and no per-segment jumps.**
- **Holes** begin with a jump to themselves.
- **Root input.** The family, bucket and pass object are not in the root input. The cohort comes
  resolved in the input record.
- **Order.** Other runs between Depth and the Shadow cascades.
- **Report offsets** come from two 16-bit indices in the root input. Main writes two reports as well
  as Depth.
- **Main's setup** is split between the user block and the pass record ("Main's setup on 2.12"),
  and the group transitions' depth-bounds range is `[0.55, 1.0]`.

### What a skipped run must still produce

If the PPU-side submission owns a run and never kicks the job, the following guest effects still
have consumers:

- **For the RSX consumer:**
  - the stream from the cursor: the opening marker, the run's commands, a progress marker about
    every 32 KiB, a wrap marker and jump when fewer than 8,320 bytes remain, and the 128-byte
    terminal chunk;
  - the put word, each time after the stream it covers is written;
  - for Main, the two final `GET_REPORT` commands at `16 × B` and `16 × A`. For Depth, the
    per-item reports and the pair, or their values written where the reports land, *B* after
    every per-item record ("What a native Depth must do with the reports");
  - for Main, its *set reference* command, if it also takes the counter value ("Readers of the
    other effects");
  - for Main, its closing state: the restore bank, the nine end-of-Main banks and the register
    writes around them ("Main's closing state" below). What the banks hold is not established,
    but where and in which order Main calls them is, in every recorded run.
- **Read by code other than the RSX:**
  - the fence slot (put | 2), read by the next writers;
  - the epoch word and the writer-state record. The next run's root input carries the same epoch,
    and a cursor at or after the record's next position, so the PPU side evidently reads them;
  - the report values the RSX writes: the per-item records by the sort jobs, *B*'s completion by
    the job-chain gate in front of Main's sort jobs ("Readers of the reports");
  - Depth's gate update at user `+0x48`: required, and only after the gate's countdown reads 0;
  - Main's two counter updates: together with its *set reference* command, or none of the three;
  - the child-job wake (the ready-count byte at `0x1578010A`), only if a child is enqueued.
- **For the job manager:** the job queue's wake ("The job queue's wake" below). Without it the
  PPU's end-of-update drain never finishes.
- **Pool and list state.** If the skipped run creates no children, the pool count and the list
  position stay where the previous run left them. The later runs continue from there. That is
  consistent, because they read both atomically.

#### The job queue's wake

**What the submit does besides pushing the job.** A flush run's submission hands the job to the
job manager's queue that its module object names: the queue object is the word at module `+0x9C`.
The queue object names a SPURS instance (`+4`) and a workload (`+8`; workload 6, named `Render`,
in the dumps), and its first word is the queue's block. For each of its queues *k* the block holds
a record list (the word at `+0x30 + 4k`) and eight 16-bit lanes at `+0x40 + 16k`:
- lane 0: the queue's pushed count;
- lanes 1 to 7: one per SPU worker, the count that worker has passed (`0xFFFF` for an unused one).

After appending its record, the submission stores a ready count for the queue's workload (the
SDK's ready-count store), using the count the submission was given as its third argument. That
store is what makes idle workers sweep the queue.

**What waits for it.** Once per update, after the flush runs, the PPU waits for queue 3 to drain:
until the smallest lane from 1 to 7 has reached the pushed count, plus any record after it still
being appended. The queue ends in a marker record that every working lane must pass.

**Why a skipped run must still give it.** In PC arm B5 the owned Main pushed nothing, and so stored
no ready count. Lane 0 had passed the trailing marker but lane 1 stood one short of it. Every SPU
worker was idle, the workload's ready count read 0, and the PPU spun in the drain for good. So a
run whose submission is owned gives the same ready-count store the submission would have:
- the same count, the submission's third argument;
- for the same SPURS instance and workload, from the queue object of the job's module;
- after the job is returned.

It pushes no record of its own: the store only lets the workers pass what is already queued. A
declined or waiting run runs the original submission, which gives its own wake.

#### Main's closing state

After its last draw, Main leaves the RSX in a fixed state for the work after it. In all 48 recorded
Main runs (24 Training, 24 Domination), the 113 words from the *set reference* command to the last
bank call are the same, apart from the reference value, the report indices and the bank offsets,
which change per update. A restore call comes before them in every run: in Training directly before
the *set reference* command, in Domination before one more drawn item, whose own state writes
(depth writes off, blending on) the closing state overwrites.

An owned Main's stream carries this state after its opening marker, so after the native packet,
in this order. Each register write is a one-value method command on subchannel 0 (RSX method
numbers are the public NV4097 ones), except the blend factors, which are one two-value command. A
bank call is the RSX's call command (offset | 2) to the bank's IO offset from the pass record's
reference table ("Main's setup on 2.12"):

| # | Command | Value |
|---|---|---|
| 1 | call | the restore bank (slot 7) |
| 2 | `GET_REPORT` (`0x1800`) | type 1 at `16 × B` |
| 3 | `GET_REPORT` | type 1 at `16 × A` |
| 4 | texture unit 10 control 0 (`0x1B4C`) | 0 (off) |
| 5 | polygon-offset fill (`0xA68`) | 0 (off) |
| 6 | call | the restore bank again |
| 7 | colour mask (`0x324`) | `0x00010101`: red, green and blue, no alpha |
| 8 | colour masks of targets 1–3 (`0x370`) | `0xEEE0`: the same on each |
| 9 | blend factors (`0x314`, `0x318`) | `0x03020302`, `0x03030303`: source alpha, one minus source alpha |
| 10 | depth test (`0xA74`) | 1 (on) |
| 11 | depth write (`0xA70`) | 0 (off) |
| 12 | blending (`0x310`) | 1 (on) |
| 13 | alpha test (`0x304`) | 0 (off) |
| 14 | sRGB output (`0x1FEC`) | 0 (off) |
| 15 | colour mask (`0x324`) | `0x01010101`: every channel |
| 16 | colour masks of targets 1–3 (`0x370`) | `0xFFF0`: every channel |
| 17 | depth write (`0xA70`) | 1 (on) |
| 18 | blending (`0x310`) | 0 (off) |
| 19 | texture unit 11 control 0 (`0x1B6C`) | 0 (off) |
| 20 | texture unit 15 control 0 (`0x1BEC`) | 0 (off) |
| 21 | the sixteen vertex-array formats (`0x1740 + 4i`, one command each) | 2: type float, size 0 (off) |
| 22 | calls | the end-of-Main banks of slots 8, 9, 10 and 11 |
| 23 | the sixteen vertex-array formats again | 2 |
| 24 | calls | the end-of-Main banks of slots 12, 15, 16, 13 and 14 |

The original's *set reference* command sits just before row 2. An owned Main leaves it out, with
both counter additions ("Readers of the other effects"). Rows 7 to 13 are mostly overwritten by
rows 15 to 18. They are kept because the blend factors, the depth test and the alpha test are not,
and because the stream then matches the original's word for word.

The calls that do not belong to the closing state are Main's own:

- the three initial banks (slots 0–2) come at the start of the stream, before the first item, and
  the group-13 bank (slot 3) at the group-13 transition, before that group's items, in every run;
- the two group-15 banks (slots 4–5) and the auxiliary bank (slot 6) come at the group-15
  transition. In Domination the last item is drawn after them. In Training no item is drawn after
  them, but the auxiliary records follow: five calls to game-prepared lists, each after a
  vertex-array reset;
- every one of them is followed by a restore call and then, after Main's last draw, by rows 2 to
  24, which call the restore bank again.

So these banks set the state of Main's own draws, which the native packet replaces, and are not
called by an owned Main. The recordings cannot show that the restore bank, rows 4 to 24 and the
end-of-Main banks overwrite every register those banks or Main's draws set: the banks' contents are
read by the RSX, not by the job. That is an assumption
([../retail-v2.12.md](../retail-v2.12.md#assumptions-a-pc-run-could-overturn), items 18–20).

The stream terminal writes this state when its caller passes the banks
(`v212_stream_terminal::MainTail`, `MainTail::from_setup`; through the C ABI the flag
`MAIN_TAIL` and `main_tail`, version 2). With the opening marker it is 464 bytes, in four
128-byte chunks before the terminal chunk; a command is never split across chunks, and a wrap
falls between whole commands.

#### Depth's final pair with a native report writer

An owned Depth whose reports come from native queries must not carry the pair in its terminal
chunk ("What a native Depth must do with the reports"). With `DepthPair::ReportWriter` (C ABI flag
`DEPTH_PAIR_BY_WRITER`), the terminal chunk is the no-operation and the closing marker only. The
pair then becomes the host's obligation, for every published run:

- exactly one of the report writer's writes (`DepthQueryTable::write_reports`: per-item records,
  then *B*, then *A*) or its release (`DepthQueryTable::release_final_pair`) must run;
- it must run whether the counts arrive, are lost or the packet fails, because Main's sort jobs
  are held until *B*'s completion word is written, and Main's flush submission waits for them;
- *B* must be completed only after every per-item record of the update.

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
  completion), native code does not shorten the wait. The recordings show no such wait in steady
  state ("Waiting"). A run waits only when the child-job chain falls behind its job list.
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
4. **Other:** small (about 0.45 ms per update unrecorded) and fixed in size, so it can come at any
   point ("MaterialFlushOther").

Each step is independently useful behind its own switch, as native Edge was.

### Risks

- **2.12 is not v1.0.** The modules are separate builds. Edge's contract did not change, but the
  flush family's did: see "Differences from v1.0". Specifications for a native run must start from
  "The interface on 2.12", not from the v1.0 documents.
- **Output volume and exactness.** One wrong word corrupts a frame or hangs the RSX consumer.
  Refusals must be decided before the first guest write. Since a run can be several milliseconds
  of output, a native run should read and plan first and write last.
- **Concurrency.** The runs read data that other jobs and the PPU write, and the RSX consumer reads
  the ring while it is written. A native run must keep the original's publication order:
  segments before the put offset, descriptors before their consumers.
- **Waiting share.** Settled: in steady state the recorded runs do not wait ("Waiting").
- **Clean-room discipline.** Only behaviour may be specified, never the original's local-store
  layout or step order.
- **Overlap with lifter work.** Better lifted code for these modules (another track) narrows the
  native gain. Both use the same recordings.

### Qualification plan

1. **Black-box census** of the recordings (`tools/jobio.py`, `tools/jobio_provenance.py`,
   `tools/jobio_rules.py`). **Done** for the framing, publication, reports, children and waiting
   ("The interface on 2.12"):
   - transfers per run;
   - output ranges and their sources;
   - polling (repeated reads of the same line);
   - cross-run provenance: what run *n+1* reads that run *n* wrote.

   The item-level command content (pass state, per-draw state, direct draws) is still to do.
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

1. **Root input on 2.12. Settled; it changed.** The writer fields keep v1.0's layout, but every run
   is writer slot 0 with semaphore offset `0x480`. Runs differ by job type and fence slot. No continuation is
   used. The cohort arrives as list addresses in a separate input record, and the report offsets
   come from two 16-bit indices ("Root input on 2.12"). Main's setup is located: user `+0x40`,
   `+0x44` and `+0x4E`, and pass `+0x208` ("Main's setup on 2.12"). Still open: the enabled-group
   mask's use, the setup banks' contents, the pass object's other fields and an empty run.
2. **Command output on 2.12. Settled.**
   - Confirmed: the marker, the generation, the wrap, the publication order and the fence rules.
   - Different: the stream is contiguous with no per-segment jumps or descriptors, holes park the
     consumer with self-jumps, and the terminal has no continuation.

   See "Command output on 2.12", "Holes" and "Child jobs".
3. **Why one worker. Narrowed, still open.** The writer-state dependency is real, but it runs
   through the PPU. Each run's root input carries a start position that lies after the previous
   run's published end and other writers' commands, so it cannot be final before the previous run
   has published. Depth and Other carry two job-manager commands that Main and Shadow lack. Whether
   those commands are gates or dependency counters is not established.
4. **Waiting share. Settled.** In steady state, none ("Waiting").
5. **Other. Narrowed, still open.** Its inputs and outputs are in "MaterialFlushOther". Which
   objects it draws is not established.
6. **Main's extra producers. Narrowed, still open.** MaterialFlushMain's own output includes the two
   final reports and per-item children. Main's lighting, fog and group 12, 13 and 15 work has not yet
   been looked for in its command content.
7. **DepthNormal's reports. Narrowed, still open.** Settled: one zpass report per drawn item at
   `0x81100 + 16 × index`, the pair after them, and the sort jobs as the readers of the per-item
   records and Main's sort jobs as the ones gated on *B* ("Reports"). Still open: what decides
   which items Depth draws, how the sort jobs read a count, and who reads *A*.
