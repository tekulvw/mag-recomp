# The render frontend on retail 2.12

Windows ships retail 2.12, so the frontend has to run there as well as on retail v1.0. This page
records how the game adapter is brought to 2.12: the target identity, the observer hook seams, the
guest data the adapter reads, and which behaviour specifications still hold. It lists identities
and interface facts only. It follows the method in
[native-graphics-reimplementation-method.md](../native-graphics-reimplementation-method.md) and the
2.12 porting rule in [retail-v2.12-branch.md](../retail-v2.12-branch.md#ported-extensions): v1.0
addresses, lifted-body pins and seam tables are never applied to 2.12, and each seam is matched again
with its own evidence.

**Status: foundations.**
- **Done.** The 2.12 hook tool `tools/v212_render_hooks.py` pins the configuration, shadow-view,
  update-loop and cohort stages. Its pins were checked against a lift with the current coherent-read
  profile.
- **Bridges.** The configuration and Shadow view bridge and the cohort bridge take their identities
  from per-target tables (`src/render_adapter/mag_render_frontend_seams.h`,
  `src/render_adapter/mag_render_cohort_seams.h`), selected by `MAG_RETAIL_V212` with no fallback
  between images. A fact not yet qualified on 2.12 is left out of its table, and every check that
  needs it declines. Until the facts listed under "Seam trace" are qualified, the 2.12 Main and Depth
  captures decline. The update-loop bridge binds no guest identity.
- **Lab only.** `cmake/MagRetailTarget.cmake` refuses the frontend and the adapter on 2.12 unless the
  lab option `MAG_V212_RENDER_ADAPTER_LAB` is on (see "Lab build"). No player build sets it, and nothing
  changes for players.

## Target identity

| Item | Value |
|---|---|
| Engine image | `mage_g`, ELF SHA-256 `705a6ec6a25458b2401b869e75e2904597304e2c06d9534a171a1dcd54aca2b3` |
| PPU lifter | `lifter-ppu-v212` at `e01945ed11bb63989066e0be9e711b4d33621013` |
| Hook record | `v212_render_adapter_hooks` in the prepared lift's `provenance.json` (accepted by `tools/provenance.py`) |
| Engine TOC | `0x015ECA10`, one TOC for the renderer, the update function and the Shadow configuration manager (v1.0 has two) |

```sh
python3 tools/v212_render_hooks.py --base generated/retail-v2.12/mage_g \
  --output generated/retail-v2.12/mage_g-render \
  --stage configuration --stage shadow-view --stage update-loop --stage cohort
```

- **Hooks are unchanged from v1.0.** The stages install the same guarded hooks as their v1.0
  counterparts, with the same compile guards and bridge headers. Removing them restores every
  original body, and the tool checks this.
- **Lift requirements.** The base must be a complete 2.12 engine lift without these hooks. It may
  already carry the 2.12 controls stage. Both stages instrument the update function, whose pin is then
  checked with the controls hooks removed.
- **UI handoff.** The `ui-handoff` stage is not offered: its v1.0 stage is refused at configure time,
  too.
- **Candidate seams.** `--candidate-seams` also installs the seams that are matched by position but
  not yet confirmed. It is for a lab qualification build only, and the record names each candidate
  seam it applied.

## Hook seams

How the 2.12 seams were found:
- **Twin functions.** A function was matched by statement-level similarity of the two lifts.
- **Small functions.** Where that was ambiguous (small functions, getters), the function was matched
  by its place in the call graph: callers, callees and call order, with TOC-switching stubs resolved
  to their targets.
- **Pins.** Every 2.12 function is pinned by the SHA-256 of its lifted body.
- **Stability check.** The pins were identical in lifts made with three revisions of the coherent-read
  profile, including the current one.
- **Shared update function.** The update function's pin is the reviewed 2.12 controls pin.

| Stage | 2.12 seams | Status |
|---|---|---|
| configuration | init `0x00BAB270`, shutdown `0x00BAB0D8`; callees `0x001BA854`, `0x001B9E20` (called directly; v1.0 went through TOC-switching stubs) | qualified |
| shadow-view | helper `0x001B8DEC`, entered from the call returning to `0x001BBD30`; caller `0x001BBC30`/`0x001BBC44`, getter `0x00B94F48` | qualified |
| update-loop | loop copies `0x00010B34`/`0x00010B44`, calls returning to `0x00010E38`/`0x00010E74`; update function `0x000190D4` | qualified |
| update-loop, accepted step | after the call returning to `0x00019204`; step in f31 | **candidate**: needs a game run |
| cohort, Regular | `0x000190D4` call returning to `0x0001956C`; `0x001B7DDC` call returning to `0x001B7E04` | qualified |
| cohort, Main | `0x001B7DDC` call returning to `0x001B7E68`, and `0x001B7CF0` call returning to `0x001B7D74` (two call sites; v1.0 has one) | qualified |
| cohort, Sort / Join / Root | in `0x001B7518`: returns to `0x001B78A8`, `0x001B79A0` and `0x001B79B0` (through the stub `0x00B7FA54`), `0x001B7A88` | qualified |
| cohort, DepthSort / DepthRoot | `0x001B3114` call returning to `0x001B3894`; `0x001B2ACC` call returning to `0x001B2DDC` | qualified |
| cohort, Minimap | `0x000C2120` calls returning to `0x000C2344` and `0x000C236C` (two call sites; v1.0 has one) | qualified |
| cohort entries | Allocate `0x00B39868`, Submit `0x00B38964`, Barrier `0x00802688`, ResetAll `0x007FFBF0`, Reset `0x007FFCE0`/`0x008004F8`/`0x008005A8`/`0x00800658`, Producer `0x001BD278` | qualified |
| cohort job returns | `0x00B39E98` (job in r8, success label `0x00B39FCC`), `0x00B3A0E0` (r30, `0x00B3A160`) | qualified |
| cohort fog parameters | in `0x001C36E8`, after the call returning to `0x001C3AE0` | **candidate**: the bridge reads callee-saved registers at this seam, and their 2.12 roles are not reviewed |
| cohort sort selection | none | **unqualified**: not installed |
| ui-handoff | writers `0x0077C9BC`, `0x0077CA68`, `0x0077DB44`, `0x0077DA6C`; target source `0x001AED48`; frame begin not found | not offered |
| main-submission (no v1.0 counterpart) | arm scope at the Main phase's entry `0x001B7518` (callers return to `0x001B7D74`, `0x001B7E68`); flush submission in `0x001AC8C4`, the call returning to `0x001AD8BC` (stub `0x00B7F864`); job return stub `0x00B7F874` | lab only: "Main submission lab arm" |

## Guest data the adapter reads

| Fact | 2.12 | Evidence |
|---|---|---|
| Renderer `+0x31CC` (the Regular phase's step) | same as v1.0 | the 2.12 entry that stores it is identical to v1.0's |
| Shadow configuration manager `+0x1504..+0x1518`, view `+0x60`, `+0xA24` | same | the corner helper reads the same offsets |
| Shadow configuration manager corner output (v1.0 `+0x15B0`) | probably `+0x15C0` | 2.12 adds four fields after `+0x1518`, and the next block moves by `0x10`; confirm in a game run. Until then the 2.12 table leaves it unqualified and the corner comparison declines |
| Configuration TOC slots: state word and manager (v1.0 init TOC `+0x4448`/`+0x444C`, engine TOC `-0x285C`/`-0x2858`) | `-0x2324` / `-0x2320` from the one TOC | the init and shutdown twins load these slots, which hold the state word and the manager 16 bytes after it, as on v1.0 |
| Helper's 0.5 constant (v1.0 engine TOC `-0x2490`) | `+0x2140` | the helper twin loads it; the slot holds 0.5 |
| Job wrapper `+0x288` (job type, pool link) | same | the job-return stores keep the same offset and register |
| Job-type records (job `+0x288`) | Main `0x01769730`, Depth `0x01769800` | The records are an array with a `0xD0` stride on both builds. The flush submission's twin loads the record v1.0 holds at `0x01F6BBA0` from the same position, and on 2.12 that is `0x017699A0`. Main and Depth follow by the v1.0 order. Confirm with the seam trace. |
| Sort job types | `0x0176A0F0`, `0x01769E80` | the sort entry's TOC loads (`+0x1C10`, `+0x1C14`). 2.12 has no sort-selection seam, so the bridge accepts these two types instead |
| Join job types | `0x0176A610`, `0x0176A430` | the TOC loads before each join call (`+0x2048`, `+0x1F7C`) |
| Cohort marker base slot | TOC `+0x1B98` (v1.0 `-0x2AF8`) | the flush submission's twin loads it into r25 at the same position, as v1.0 does |
| Root stack frame | `0x7D0` (v1.0 `0x4D0`) | the root's twin |
| Return addresses: barriers, sort and flush submissions, producer | Regular barrier `0x001B3820`, minimap barriers `0x001B0DE0`/`0x001B0D7C`, sort submissions `0x001ABD74`/`0x001ABE74`/`0x001ABF74`/`0x001AC074`, flush submission `0x001AD8BC`, producer `0x001B3998` | ordered callee alignment of the twins |
| Join dependency, barrier identities | not qualified | they are values in registers at run time; the seam trace records them |
| Registers holding camera, bucket and pass at the flush submission, and the bucket at a sort submission's entry | not qualified | the 2.12 root keeps them elsewhere than v1.0 (r14, r17, r19, r24); the seam trace records r14–r31 there |
| Records from the specifications (bucket, cohort marker, pass object, job user block, item records, transforms, mesh, partition, material) | to re-verify | the 2.12 material flush job-I/O recordings ([material-flush-job-v212.md](behavior/material-flush-job-v212.md#capture)) show what the jobs read |

RSX method layout and formats are hardware interface facts and do not change.

## Behaviour specifications on 2.12

| Class | Specifications | What settles them |
|---|---|---|
| Hold | texture-unit-controls, raster-state, vertex-inputs, program-compilation, geometry-normals, edge-geometry-job ([qualified on 2.12](behavior/edge-geometry-job-v212.md)) | version-independent, or already qualified |
| Re-verify | material-setup, scene-plan, material-sources, geometry-streams, material-values, fragment-builtins, main-group-transitions, main-group-twelve, skinning-deformation, noninstanced-deformation, group-zero-deformation, shadow-pass | material flush and BindMaterial job-I/O recordings: what each job reads from the cohort, pass object, setup record and assets |
| Re-verify | main-lighting, main-fog-values, main-fog, main-quincunx, main-downsample, main-finish | a 2.12 observer snapshot of the producer inputs, plus the game-chosen values in an original frame's RSX state |
| Likely different | material-producers, main-producer-inputs, main-effects | TOC globals and renderer offsets are build-specific; re-derive them from the 2.12 producer functions before the producer specifications above can be used |

Where the v1.0 evidence is itself partial (see each document's "Open questions"), the same gap applies
on 2.12.

## Seam trace

`MAG_RENDER_ADAPTER_SEAM_TRACE=1` qualifies a target's seam table in a lab run. With the adapter on, each cohort seam
writes a bounded record to stderr, at most 32 per role:

`[mag-render-seam] role=<n> lr=… r1=… r2=… r3=… … r7=…`

At a submission a second line lists r14–r31. When each seam returns, an `exit` record gives r1 and r3
as the call left them, and for a submission the job's type and ticket. The cap is 32 records per role,
or 256 for submissions, allocations, barriers and joins. After each submission a `submit-input` record
lists the job's first 0x50 bytes of user block (the 2.12 root input) and its fence table, as they stand
when the submission returns. That shows which fields the PPU fills before the job runs. Roles are numbered as `MagRenderCohortRole` in
`src/render_adapter/mag_render_cohort_bridge.h`.

The Shadow view helper records its entry registers (`shadow-helper lr=…`). On return it reports which
candidate corner block it wrote (`wrote_0x15b0=… wrote_0x15c0=…`). The candidates are the v1.0 offset
and the one the moved fields point to.

The trace reads registers and guest memory only and changes nothing. It is off by default and works
only in an adapter build (`src/render_adapter/mag_render_seam_trace.h`).

## Lab build

`MAG_V212_RENDER_ADAPTER_LAB=ON` (default OFF) admits these options on a 2.12 build:
- `MAG_RENDER_FRONTEND_RUST`, `MAG_RENDER_FRONTEND_NATIVE` and `MAG_RENDER_ADAPTER`;
- `MAG_RENDER_ADAPTER_SHADOW_VIEW` and `MAG_RENDER_ADAPTER_COHORT`;
- `MAG_RENDER_ADAPTER_MAIN_SUBMISSION` and `MAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN` ("Main submission
  lab arm"). Without the lab option both are an error, on v1.0 as well.

The UI handoff stays refused, and the option itself is an error on retail v1.0. The adapter checks the
`v212_render_adapter_hooks` record and the 2.12 hook tool set instead of the v1.0 ones.

Its only purpose is qualifying the 2.12 seam table in a lab run. It needs the pinned Rust toolchain
and the frontend's locked dependencies, as on v1.0
([render-frontend.md](../render-frontend.md#build-the-optional-library)):

```sh
python3 tools/v212_render_hooks.py --base generated/retail-v2.12/mage_g \
  --output generated/retail-v2.12/mage_g-render --candidate-seams \
  --stage configuration --stage shadow-view --stage update-loop --stage cohort
cargo fetch --manifest-path crates/mag-render-adapter-link/Cargo.toml --locked
# The usual 2.12 engine configure, plus:
#   -DMAG_V212_RENDER_ADAPTER_LAB=ON -DMAG_RENDER_FRONTEND_RUST=ON -DMAG_RENDER_FRONTEND_NATIVE=ON
#   -DMAG_RENDER_ADAPTER=ON -DMAG_RENDER_ADAPTER_SHADOW_VIEW=ON -DMAG_RENDER_ADAPTER_COHORT=ON
#   -DRECOMP_DIR=generated/retail-v2.12/mage_g-render
# and on Windows, where 2.12 renders with Vulkan, -DPS3RECOMP_VULKAN_INCLUDE_DIR=<Vulkan SDK include>.
```

Run the engine with `MAG_RENDER_ADAPTER=1 MAG_RENDER_ADAPTER_SEAM_TRACE=1`.

A lab engine without `MAG_INPUT_RUST` is the tested shape. The Rust input engine is a second Rust
static library, and linking it next to the adapter's has not been tried.

## Main submission lab arm

Stage 1 of [the Main cutover](design/main-cutover.md) takes Main's material flush job at its PPU
submission. This lab arm proves the first half: the guest stays consistent when Main's flush job is
not kicked. No packet is built yet, so an owned update draws no Main pass (an *empty Main*).

### The seam

Established from the 2.12 lift (identities only; the behaviour in our words):

- **The submit call.** The flush chunk `0x001AC8C4` (reached from the Main phase's root call
  returning to `0x001B7A88`, and from the Depth root) ends by submitting the job it built: a call
  through the TOC-switching stub `0x00B7F864` to the submit entry `0x00B38964`, with the job's type
  record in r3, the job in r4 and 5 in r5, returning to `0x001AD8BC`.
- **What the submit does.** It pushes the job into the job queue and stores the queue's ticket in
  the job record (`+0x2A0` u16, `+0x2A4` u32). Nothing else. The root input, its cursor and the
  run's fence slot are written before the call.
- **Return contract.** The caller reads no register the call sets. At `0x001AD8BC` it reloads r2
  from its frame's TOC save slot, which the stub call just before it (return `0x001AD8A8`) filled
  with the same TOC, then overwrites r3 and runs the chunk's epilogue. The r3 the seam trace saw
  (a stack address) is the submit's own scratch pointer.
- **Continuation.** The return address itself. The lift has no label there, so the hook stage adds
  its own guarded label, `mag_render_main_submission_001AD8BC`, right after the call.
- **The job record.** A job that is never pushed gets no ticket, but it stays allocated. The
  per-type reap (`0x00B39E98`, through the stub `0x00B7FA54`) collects every allocated job of a type
  from the pool's bitmap and waits on each one's ticket before freeing it, so it would wait on a
  stale ticket. The owned path therefore returns the record at once through the game's single-job
  return (`0x00B3A0E0`, through its stub `0x00B7F874`, job in r4), which clears the job's type word
  and its pool bit. The cohort observers see that return as they see any other.
- **Queue and barrier accounting.** None is kept for the job by the caller: the barriers the Main
  phase pushes (`0x00802688`) order jobs inside the queue, and a job that is not in the queue simply
  has nothing to order. The run's own fence slot, put, epoch and writer state are the stream
  terminal's to publish ([material-flush-job-v212.md](behavior/material-flush-job-v212.md#what-a-skipped-run-must-still-produce)).
- **Fence slots.** The PPU hands fence slots out in submission order within an update: in most
  traced updates Main ran alone with slot 0, and it had slot 4 only when Depth and Shadow ran
  before it. Another writer (job type `0x0176A500`, submitted from the call returning to
  `0x001A5E20`) can take a slot before Main. So Main is told by its job type (`0x01769730`) alone,
  and the terminal uses the slot its root input names and waits on every lower slot.

### What it does

`tools/v212_render_hooks.py --stage main-submission` (needs `cohort`, guard
`MAG_RENDER_ADAPTER_MAIN_SUBMISSION`) installs `MagRenderMainSubmissionArm` at the Main phase's
entry and, before the submit call, `if (mag_render_main_submission(ctx)) goto
mag_render_main_submission_001AD8BC;`. Every function is pinned by its body's SHA-256, the submit
and job-return stubs as dependencies; the flush chunk's pin is the cohort stage's own.

`src/render_adapter/mag_render_main_submission.cpp` returns false, and the original submit runs,
unless every one of these holds, in order: the master switch; `MAG_RENDER_MAIN_CUTOVER=1`; the call
is in the armed Main phase on this thread (entered from `0x001B7D74` or `0x001B7E68`); r2 is the
engine TOC; the job is in range and r3 is its type; the type is Main's; the user block is in range
and decodes (`mag_render_adapter_v212_root_input`); the session is not latched; and the build has
`MAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN`. Without that option it counts `compiled_out` and declines.

With it, the owned path:
1. creates Main's worker owner on first use (for the cohort's VM lifetime) and reserves a
   position-only slot;
2. runs the 2.12 stream terminal through the host terminal I/O, with the recorded stream values
   and Main's two counter additions, watching the opening marker with the ring watch
   ([design/main-cutover.md](design/main-cutover.md#the-ring-position));
3. if the terminal published: returns the job record through the game's return path and returns
   true. The watch's report, on the command consumer, declines the position (nothing is drawn);
4. if it declined or must wait: abandons the position and returns false;
5. if it failed after a possible effect: returns the job record, returns true (an owned run is
   never replayed) and latches, so every later update is original.

Every outcome is counted. With `MAG_RENDER_ADAPTER_SEAM_TRACE=1` the counters are printed as
`[mag-render-main-submission] …` lines at powers of two of the calls and then every 4,096th, at
most 64 lines.

### PC run recipe

On the Windows lab PC, from a 2.12 lift by the pinned PPU lifter:

```sh
python3 tools/v212_render_hooks.py --base generated/retail-v2.12/mage_g \
  --output generated/retail-v2.12/mage_g-render-main --candidate-seams \
  --stage configuration --stage shadow-view --stage update-loop --stage cohort --stage main-submission
cargo fetch --manifest-path crates/mag-render-adapter-link/Cargo.toml --locked
# The usual 2.12 engine configure, plus:
#   -DMAG_V212_RENDER_ADAPTER_LAB=ON -DMAG_RENDER_FRONTEND_RUST=ON -DMAG_RENDER_FRONTEND_NATIVE=ON
#   -DMAG_RENDER_ADAPTER=ON -DMAG_RENDER_ADAPTER_SHADOW_VIEW=ON -DMAG_RENDER_ADAPTER_COHORT=ON
#   -DMAG_RENDER_ADAPTER_MAIN_SUBMISSION=ON
#   -DRECOMP_DIR=generated/retail-v2.12/mage_g-render-main
#   -DPS3RECOMP_VULKAN_INCLUDE_DIR=<Vulkan SDK include>
# Arm B only, in a second build directory: -DMAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN=ON
```

Three runs, each a Training session of a few minutes, then the same in 256-bot Domination:

| Run | Build | Environment | Expected |
|---|---|---|---|
| 0, control | arm A | `MAG_RENDER_ADAPTER=1 MAG_RENDER_ADAPTER_SEAM_TRACE=1` | `cutover_off` equals `calls`; the game as before |
| A, decision only | arm A | as 0, plus `MAG_RENDER_MAIN_CUTOVER=1` | `compiled_out` about once per update, every other decline near 0; the game as before |
| B, empty Main | arm B | as A | `owned` about once per update, `jobs_returned` equal to it; no Main pass on screen; no hang |

Collect from each run:
- the `[mag-render-main-submission]` lines, and the `[mag-render-seam]` and
  `[mag-render-terminal]` lines;
- any `[gcm native ring refusal]` line, and whether the FIFO ever parks;
- frame rate over the session and whether the session reaches its end without a hang;
- in arm B: the watch outcomes (`watch=` arrived/mismatch/skipped/expired/VM retired/other), which
  should be all *arrived*; `declines`, which should equal the reports; `terminal_waiting` and
  `terminal_declined` with their last `detail` and `step`; `reserve` (a position not yet resolved
  when the next update's Main arrives); any `terminal_failed` or `job_return_failed` (each a
  finding to report before any further run);
- in arm B, whether the next update's runs still start (the cohort records keep arriving): that
  shows the next writer got a valid writer state after an owned Main.

## Next steps

1. **Lab run.** Build the lab engine, run the seam trace on Windows, and fill in the facts it settles:
   the join dependency, the barrier identities, the flush submission's registers, the job-type
   records, the corner block and the candidate seams.
2. **Rust layout table.** Move the adapter crates' TOC displacements and runtime-object offsets into a
   per-target layout table, with v1.0 values unchanged.
3. **Game-run qualification on Windows.** Run the observer stages to confirm the candidate seams, the
   job-type records and the corner block.
4. **Re-verification.** Re-verify the specifications from the recordings, and re-derive the producer
   inputs.
