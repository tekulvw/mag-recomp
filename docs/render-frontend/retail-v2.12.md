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
  needs it declines. The first seam-trace runs qualified the job types, the join dependency, the
  Regular barrier's identity, the root frame and the marker register ("Seam trace results"). The
  registers holding camera, bucket and pass, the corner block and the producer sources are still
  unqualified, so the 2.12 Main and Depth captures still decline. The producer inputs' locations
  are established ("Producer inputs"). The update-loop bridge binds no guest identity.
- **Surfaces.** The 2.12 Main window binds the game's Main colour and depth targets, and
  render-target textures, as imports by surface key ("Surface identities").
- **Lab only.** `cmake/MagRetailTarget.cmake` refuses the frontend and the adapter on 2.12 unless the
  lab option `MAG_V212_RENDER_ADAPTER_LAB` is on (see "Lab build"). Only an installer lab build from a
  lab kit sets it, never a release, and nothing changes for players.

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
| update-loop, accepted step | after the call returning to `0x00019204`; step in f31 | **candidate**: needs a game run; the seam trace now records each firing (`update-accepted`) |
| cohort, Regular | `0x000190D4` call returning to `0x0001956C`; `0x001B7DDC` call returning to `0x001B7E04` | qualified |
| cohort, Main | `0x001B7DDC` call returning to `0x001B7E68`, and `0x001B7CF0` call returning to `0x001B7D74` (two call sites; v1.0 has one) | qualified |
| cohort, Sort / Join / Root | in `0x001B7518`: returns to `0x001B78A8`, `0x001B79A0` and `0x001B79B0` (through the stub `0x00B7FA54`), `0x001B7A88` | qualified |
| cohort, DepthSort / DepthRoot | `0x001B3114` call returning to `0x001B3894`; `0x001B2ACC` call returning to `0x001B2DDC` | qualified |
| cohort, Minimap | `0x000C2120` calls returning to `0x000C2344` and `0x000C236C` (two call sites; v1.0 has one) | qualified |
| cohort entries | Allocate `0x00B39868`, Submit `0x00B38964`, Barrier `0x00802688`, ResetAll `0x007FFBF0`, Reset `0x007FFCE0`/`0x008004F8`/`0x008005A8`/`0x00800658`, Producer `0x001BD278` | qualified |
| cohort job returns | `0x00B39E98` (job in r8, success label `0x00B39FCC`), `0x00B3A0E0` (r30, `0x00B3A160`) | qualified |
| cohort fog parameters | in `0x001C36E8`, after the call returning to `0x001C3AE0` | **candidate**: the bridge reads callee-saved registers at this seam, and their 2.12 roles are not reviewed; the seam trace now records each firing (`fog-parameters`) |
| cohort sort selection | none | **unqualified**: not installed |
| ui-handoff | writers `0x0077C9BC`, `0x0077CA68`, `0x0077DB44`, `0x0077DA6C`; target source `0x001AED48`; frame begin not found | not offered |
| main-submission (no v1.0 counterpart) | arm scope at the Main phase's entry `0x001B7518` (callers return to `0x001B7D74`, `0x001B7E68`); flush submission in `0x001AC8C4`, the call returning to `0x001AD8BC` (stub `0x00B7F864`); job return stub `0x00B7F874` | lab only: "Main submission lab arm" |

## Guest data the adapter reads

| Fact | 2.12 | Evidence |
|---|---|---|
| Renderer `+0x31CC` (the Regular phase's step) | same as v1.0 | the 2.12 entry that stores it is identical to v1.0's |
| Shadow configuration manager `+0x1504..+0x1518`, view `+0x60`, `+0xA24` | same | the corner helper reads the same offsets |
| Shadow configuration manager corner output (v1.0 `+0x15B0`) | probably `+0x15C0` | 2.12 adds four fields after `+0x1518`, and the next block moves by `0x10`. The first seam trace was inconclusive: the two candidate blocks overlap, and both digests changed together (`shadow-helper` exit records). The trace now digests only the 16 bytes each block holds alone. Until a run settles it, the 2.12 table leaves it unqualified and the corner comparison declines |
| Configuration TOC slots: state word and manager (v1.0 init TOC `+0x4448`/`+0x444C`, engine TOC `-0x285C`/`-0x2858`) | `-0x2324` / `-0x2320` from the one TOC | the init and shutdown twins load these slots, which hold the state word and the manager 16 bytes after it, as on v1.0 |
| Helper's 0.5 constant (v1.0 engine TOC `-0x2490`) | `+0x2140` | the helper twin loads it; the slot holds 0.5 |
| Job wrapper `+0x288` (job type, pool link) | same | the job-return stores keep the same offset and register |
| Flush job types (job `+0x288`) | Main `0x01769730`, Depth `0x01769800`, Shadow `0x017698D0` | **Qualified.** Submission `exit` records at `0x001AD8BC`: Main's under the Main root, Depth's under the depth root, Shadow's twice per update. The `submit-input` records confirm each run by its user block `+0x40` word (the value the job-I/O recordings give for that run) and its fence slot ([material-flush-job-v212.md](behavior/material-flush-job-v212.md#submission-on-212)). The static reading also fits: the records are an array with a `0xD0` stride, in v1.0's order |
| Sort job types | `0x01769C10` (Main's sort, family 0), `0x01769CE0` (Depth's, family 3), `0x01769DB0` (families 1 and 2) | **Qualified.** Submission `exit` records at the four sort submissions; the `submit-input` records give the family (user block `+0x14`). All four submissions of a sort have one type. The earlier static reading (`0x0176A0F0`, `0x01769E80`) matched no traced submission. 2.12 has no sort-selection seam, so the bridge accepts these types instead |
| Join job types | `0x0176A610`, `0x0176A430` | the TOC loads before each join call (`+0x2048`, `+0x1F7C`); the join entry records confirm them |
| Join dependency | `0x01768CF0` | **Qualified.** Join entry records (role 5): r4 at both joins, in every record. Since those runs the [frame-end job free](../frame-end-job-free.md) gives the second join the job's own list, `0x01768C00`; the observer accepts either there |
| Regular barrier identity | `0x01768914` | **Qualified.** Barrier entry records (role 10) at `0x001B3820`: r5, in every record |
| Minimap barrier identity | not qualified | the minimap barriers (`0x001B0DE0`, `0x001B0D7C`) never fired in the traced runs |
| Cohort marker base slot | TOC `+0x1B98` (v1.0 `-0x2AF8`) | the flush submission's twin loads it into r25 at the same position, as v1.0 does |
| Marker register at the flush submission | r25 | **Qualified.** Submission `callee-saved` records at `0x001AD8BC`: r25 holds the marker base, the same address the sort's bucket argument (r5) holds |
| Root stack frame | `0x7D0` (v1.0 `0x4D0`) | the root's twin. **Confirmed:** r1 at the flush submission is the Main root's or depth root's r1 minus `0x7D0` (root entry records and submission entry records) |
| Return addresses: barriers, sort and flush submissions, producer | Regular barrier `0x001B3820`, minimap barriers `0x001B0DE0`/`0x001B0D7C`, sort submissions `0x001ABD74`/`0x001ABE74`/`0x001ABF74`/`0x001AC074`, flush submission `0x001AD8BC`, producer `0x001B3998` | ordered callee alignment of the twins |
| Registers holding camera and pass at the flush submission | not qualified | on 2.12 they are not in fixed registers there. The submission-level design ([design/main-cutover.md](design/main-cutover.md)) reads the run from its root input instead |
| Registers holding the bucket at the flush submission and at a sort submission's entry | not qualified | on 2.12 the bucket is the marker base. Two registers hold it at each seam (`callee-saved` records: r16 and r25 at the flush submission, r19 and r24 at a sort submission), so the trace does not show which one the code reads |
| Item record's census group | bits 6–3 of byte 0 (v1.0: bits 7–4) | **Qualified.** Over all 48 recorded Main runs (97,038 items), the groups' populations in each shard list equal the marker block's counts. Each list is in group order, then v1.0's within-group key, and each item's group equals its mesh's group (`+0xBC`) ([material-flush-job-v212.md](behavior/material-flush-job-v212.md#item-groups-and-order)). The 2.12 window carries the group with each cohort item to the planner and the deformation admissions |
| Records from the specifications (bucket, cohort marker, pass object, job user block, item records, transforms, mesh, partition, material) | to re-verify | the 2.12 material flush job-I/O recordings ([material-flush-job-v212.md](behavior/material-flush-job-v212.md#capture)) show what the jobs read |

RSX method layout and formats are hardware interface facts and do not change.

## Behaviour specifications on 2.12

| Class | Specifications | What settles them |
|---|---|---|
| Hold | texture-unit-controls, raster-state, vertex-inputs, program-compilation, geometry-normals, edge-geometry-job ([qualified on 2.12](behavior/edge-geometry-job-v212.md)) | version-independent, or already qualified |
| Re-verify | material-setup, scene-plan, material-sources, geometry-streams, material-values, fragment-builtins, main-group-transitions, main-group-twelve, skinning-deformation, noninstanced-deformation, group-zero-deformation, shadow-pass | material flush and BindMaterial job-I/O recordings: what each job reads from the cohort, pass object, setup record and assets |
| Re-verify | main-lighting, main-fog-values, main-fog, main-quincunx, main-downsample, main-finish | a 2.12 observer snapshot of the producer inputs, plus the game-chosen values in an original frame's RSX state |
| Locations re-derived | scene-plan, material-sources, material-values, fragment-builtins, main-group-transitions, main-group-twelve, skinning-deformation, noninstanced-deformation, group-zero-deformation (the pass record) | the 2.12 pass layout ("The pass record"): the record grew to `0x2F0` bytes and eleven of the fields the planner reads moved. The behaviour still needs the re-verification above |
| Locations re-derived | material-producers, main-fog-values (camera) | the 2.12 producer layout ("Producer inputs"): TOC globals, the parameter descriptor and four registry indices moved; the renderer offsets did not. The behaviour still needs the re-verification above |
| Re-verify | main-producer-inputs, main-effects | the guest locations they use are in the 2.12 producer layout; their rules need the same re-verification as the producers' |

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
candidate corner block it wrote (`changed_0x15b0_0x15bf=… changed_0x1690_0x169f=…`). The candidates
are the v1.0 offset `+0x15B0` and `+0x15C0`, the one the moved fields point to. Their 224-byte blocks
overlap, so the record compares only the 16 bytes each block holds alone: the first vector of the
`+0x15B0` block and the last vector of the `+0x15C0` block. A call that leaves the corners unchanged
(a still view) changes neither, so only calls that change an end are recorded, at most 32, each with
the number of unchanged calls before it (`unchanged_before=…`).

The two candidate seams also write a record each time they fire, at most 32 each:
`update-accepted update=… call=…` and `fog-parameters lr=… update=… call=…`. `update` is the update
identity on that thread (for the fog seam, the accepted update's), or 0 outside one. `call` counts the
seam's calls since that identity last changed, so `call=1` in every record means the seam fires once
per update.

**Arming.** The caps fill before the game is in-world, so a run can arm the trace with a file:
`MAG_RENDER_ADAPTER_SEAM_TRACE_ARM=<path>` (with the trace on). Records then count and print only
while that file exists, as `MAG_JOB_IO_ARM` does for the job-I/O recordings. Records seen while it is
absent do not count toward the caps. This applies to every record kind: the cohort seams' entry, exit,
`callee-saved` and `submit-input` records, the `shadow-helper` records, and the two candidate-seam
records. The candidate seams still count their calls while the trace is unarmed, so `call=` stays
right from the first armed record. The file is looked for at most every 250 ms. Unset, every record
counts, as before. Touch the file once the game is in-world, for example 30 s after spawning.

The trace reads registers and guest memory only and changes nothing. It is off by default and works
only in an adapter build (`src/render_adapter/mag_render_seam_trace.h`).

### Seam trace results

Two lab runs, Training and Domination, from a lab build of main `3078d03` with the candidate seams. Both
runs gave the same identities. The qualified facts are in the tables above, each with the record kind
it comes from. Also observed:
- **Phase call sites.** Only the Regular call returning to `0x0001956C` and the Main call returning to
  `0x001B7D74` fired. The other call sites (`0x001B7E04`, `0x001B7E68`) stay in the table as
  statically matched.
- **Submission return.** r3 at the submit's return held a stack address in every record, not a
  status. Whether the caller reads r3 after the call is still to be checked.
- **Flush submissions.** The submit-time fence facts (cursor and own fence slot filled before the
  submission returns; earlier slots done; slots given out in submission order) are in
  [material-flush-job-v212.md](behavior/material-flush-job-v212.md#submission-on-212).
- **Not covered.** The corner block (inconclusive) and the candidate seams (no records then). The
  refined trace above covers both.
- **Not in-world.** The caps filled before the game was in-world: the submission records cover the
  first updates, mostly ones where Main ran alone. The arm file ("Arming") records in-world updates.

## Lab build

`MAG_V212_RENDER_ADAPTER_LAB=ON` (default OFF) admits these options on a 2.12 build:
- `MAG_RENDER_FRONTEND_RUST`, `MAG_RENDER_FRONTEND_NATIVE` and `MAG_RENDER_ADAPTER`;
- `MAG_RENDER_ADAPTER_SHADOW_VIEW` and `MAG_RENDER_ADAPTER_COHORT`;
- `MAG_RENDER_ADAPTER_MAIN_SUBMISSION`, `MAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN` and
  `MAG_RENDER_ADAPTER_MAIN_SUBMISSION_PACKET` ("Main submission lab arm"). Without the lab option
  each is an error, on v1.0 as well.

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

Run the engine with `MAG_RENDER_ADAPTER=1 MAG_RENDER_ADAPTER_SEAM_TRACE=1`, and add
`MAG_RENDER_ADAPTER_SEAM_TRACE_ARM=<path>` to record in-world updates only ("Seam trace").

The installer builds and installs this lab engine itself
([local-native-build.md](../../installer/docs/local-native-build.md), `v212_render_adapter_lab`):
- **Native build.** Add `v212_render_adapter_lab` (the pinned `cargo` and `rustc`) and
  `"build_options": {"v212_render_adapter_lab": true}` to the 2.12 build configuration. The recipe
  stages the frontend crates and shaders, prepares the hook lift and fetches the locked crates. It
  then configures the engine as above.
- **Player build.** Prepare a lab kit with `installer/scripts/prepare_player_kit.py --host windows-x86_64
  --v212-render-adapter-lab`, then build with `MAG_V212_RENDER_ADAPTER_LAB=1` in the installer's
  environment. The packaged app records `v212_render_adapter_lab` in its build options.
- **Never in a release.** A release installer refuses the variable, and a tagged release refuses a
  lab kit. An update builds without it unless the variable is set again.
- **Receipt.** The engine's receipt binds the lift it was built from. The installer accepts it only
  if that lift is the hook tool's preparation of the recipe's own engine or controls lift: same
  engine, lifter and hook tool hashes, the four stages and their candidate seams. Every frontend
  and adapter input it names must match the source tree.

A lab engine without `MAG_INPUT_RUST` is the tested shape. The Rust input engine is a second Rust
static library, and linking it next to the adapter's has not been tried.

## Main submission lab arm

Stage 1 of [the Main cutover](design/main-cutover.md) takes Main's material flush job at its PPU
submission. This lab arm proves the first half: the guest stays consistent when Main's flush job is
not kicked. Without a packet, an owned update draws no Main pass (an *empty Main*). The packet arm
("Packet arm") plans the packet from "The 2.12 Main window" and commits it on arrival; until that
window's inputs are established, every packet-arm update is still an empty Main. Before the copy,
the packet arm confirms that Main's sort jobs have completed ("Main's sort completion").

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
2. runs the 2.12 stream terminal through the host terminal I/O, with the recorded stream values,
   watching the opening marker with the ring watch
   ([design/main-cutover.md](design/main-cutover.md#the-ring-position)). It passes no counter
   additions. The original Main's two counter additions go with a *set reference* command in its
   stream, which the terminal does not write. An owned Main reproduces none of the three, which
   is consistent with every reader found ([material-flush-job-v212.md](behavior/material-flush-job-v212.md),
   "Readers of the other effects"). It passes Main's closing banks: the restore bank and the nine
   end-of-Main banks, read from the pass record (r19, which must name itself at `+0x1FC`) at
   `+0x208` slots 7 to 16. The terminal writes Main's closing state with them after the opening
   marker ([material-flush-job-v212.md](behavior/material-flush-job-v212.md), "Main's closing
   state"). A pass record that is out of range or does not name itself gives zeros, which the
   terminal refuses (detail 84, `Bank`), so the original runs;
3. if the terminal published: returns the job record through the game's return path and returns
   true. The watch's report, on the command consumer, declines the position (nothing is drawn);
4. if it declined or must wait: abandons the position and returns false;
5. if it failed after a possible effect: returns the job record, returns true (an owned run is
   never replayed) and latches, so every later update is original.

Every outcome is counted. With `MAG_RENDER_ADAPTER_SEAM_TRACE=1` the counters are printed as
`[mag-render-main-submission] …` lines at powers of two of the calls and then every 4,096th, at
most 64 lines.

### Packet arm

`MAG_RENDER_ADAPTER_MAIN_SUBMISSION_PACKET` (default OFF, needs `MAIN_SUBMISSION_OWN`, lab only)
adds the packet to the owned path. Before step 1, on the PPU thread, inside the held submission:

1. **Prepare.** It confirms Main's sort completion ("Main's sort completion"), then copies Main's
   sources and plans the packet ("The 2.12 Main window"), through
   `mag_render_adapter_v212_main_prepare_with_surfaces`. The guest reader copies only from inside
   the guest. The host passes the user block, r25 (marker base) and r19 (pass record), the
   predicted inherited state ("The inherited state") and the surface resolver under the worker
   owner's host lifetime ("Surface identities"; none while the owner has no lifetime, and then
   the targets decline), and the RSX address map its asset textures are read through ("Asset
   textures"). It sets `FLAG_SORT_COMPLETE` only when the sort is confirmed; otherwise
   the window declines with `SortUnconfirmed` (27) before reading the cohort.
2. **Reserve.** A prepared packet's position is reserved with its imports: each surface the
   window resolved ("Surface identities") is borrowed again by its backend handle, and the
   reservation refuses one borrowed at another generation than the window resolved it at. If
   that is refused, the packet is dropped and the position is reserved position-only, as in the
   empty Main.
3. **Terminal.** The terminal runs as before, and the slot carries the packet's handle.
4. **Commit.** On the command consumer, an *arrived* report reads the boundary registers and
   checks them against the packet's prediction (`mag_render_adapter_v212_main_verify`). If they
   confirm it, it hands the packet to the owner's commit, once: the handle is consumed. A packet
   is handed over as an ABI3 descriptor, or as ABI5 when it has depth-colour steps
   ([behavior/depth-as-colour.md](behavior/depth-as-colour.md), "The packet step"), which only
   ABI5 carries; the descriptor's first word names its version. The owner commits ABI5 through
   the worker's ABI5 positioned entry (`..._submit_scene_subgraph_imported_v5_at`), with the same
   reservation, imports and outcomes as ABI3; a descriptor of any other version is not
   committed and the position is declined. A boundary that differs, or that could not be read,
   declines the position and drops the packet. Every other report declines the position and drops
   the packet. A commit refusal or failure is handled as follows:
   - a definite refusal: the owner declines the position itself;
   - an indeterminate result: it latches the owner and is never replayed;
   - any other failure, or a packet already gone: the position is declined, as an empty Main.
5. **Fallback.** A declined window, an import refusal or a terminal that did not publish leaves
   exactly the empty-Main behaviour above. A position that is never committed is declined (or, for
   an unpublished run, abandoned), and its packet is dropped.

#### The inherited state

The planner starts from the RSX pipeline state and texture units in force where Main's stream
begins: what the writers before it left. That state is only known when the command consumer gets
there, long after the submission. The arm therefore plans with a prediction and checks it at the
boundary, as the design asks ([design/main-cutover.md](design/main-cutover.md#per-frame-fallback)):

- **Reading the boundary.** Every *arrived* report, with or without a packet, reads the RSX
  registers the plan depends on through the runtime's bounded register snapshot
  (`rsx_draw_engine_native_registers` in `libs/video/rsx_native_handoff.h`, "Bounded original
  register words at a caller-qualified FIFO boundary"). The method list is
  `setup::inherited_snapshot_methods` (218 registers, under the call's limit of 256), which the
  host gets from `mag_render_adapter_v212_inherited_methods`. The report runs on the serialized
  command consumer before the opening marker is decoded. The runtime takes its own dispatch-target
  snapshot at that same point, with the same owner gate, so the call is allowed there. It does not
  mutate, allocate or wait. A failed read (inactive, busy inside a primitive, or failed) is
  counted with its status.
- **Prediction.** The last snapshot read in the same VM is kept and passed to the next
  preparation as the prediction (`V212MainInput::inherited`). The window plans with its decoded
  pipeline state and texture units, and opens Main's pass with its colour-target selector
  ("Main's invocation values"). With no snapshot yet (the first owned update of a VM), the
  window declines with `InheritedStateUnavailable`. The setup banks' own effects are not part of
  the prediction: the planner applies the initial banks' producers and the group transitions
  itself.
- **Verification.** On arrival, the registers read there must decode to the same pipeline state,
  the same sixteen texture units and the same colour-target selector the packet was planned with.
  Words the plan does not use (the vertex bases, the blend constant) are not compared. A
  difference declines the position (`inherited_mismatch`); a failed read or a snapshot that does
  not decode declines it as well (`inherited_unreadable`).
- **Measuring before any packet.** Each snapshot is also compared, the same way, with the
  previous one of its VM (`mag_render_adapter_v212_inherited_same`). Until a window prepares a
  packet, `boundary_compare` shows how often a prediction would have held.

The plan is made at the submission, so the report's work stays small: one register read, one
decode and one comparison.

With the seam trace, each counter line is followed by a `[mag-render-main-packet]` line:

| Field | Meaning |
|---|---|
| `prepared`, `declined` | windows that produced a packet, and windows that did not |
| `codes=code:count,…` | every preparation's code: 0 prepared, then the window's declines (16 `CommandList` … 27 `SortUnconfirmed`, 28 `SetupRecordUnqualified`, … 32 `Packet`, 33 the retired `PassLayoutUnqualified`), and 34 for any other code |
| `reasons=reason:count,…` | the packet builder's reasons behind code 32 (`packet_reason_code`, from 1) |
| `last=code/reason`, `items` | the last preparation's code and builder reason, and its copied cohort's size (4294967295: not reached) |
| `import_reserve_refused`, `released` | imported reservations refused; packets dropped uncommitted |
| `commits`, `commit_refused`, `commit_indeterminate`, `commit_failed`, `commit_lost`, `commit_status` | commit outcomes on arrival, and the last owner status |
| `sort=confirmed/shape/stale/wake_failed/timeout/stopped` | the sort confirmation's outcomes ("Main's sort completion") |
| `sort_recorded`, `sort_rejected`, `sort_resets` | sort submissions recorded and rejected in armed phases, and queue resets that made a recorded ticket stale |
| `sort_wait_us=last/max/total/waits`, `sort_wait_buckets` | wait times of the updates that waited, in microseconds, and how many waited under 0.1 ms, 1 ms, 4 ms, 16 ms and longer |
| `boundary=read/failed/status` | arrivals whose boundary registers were read, reads that failed, and the last read's status (0, or the runtime's −3 inactive, −4 busy, −6 failed) |
| `boundary_compare=same/changed/unreadable` | each read against the previous one of its VM: how often a prediction would have held |
| `predictions=given/missing` | preparations given a predicted inherited state, and those with none yet |
| `inherited=mismatch/unreadable` | packets whose boundary did not confirm the prediction, or could not be read; each declined |
| `omit=enabled/packets/items`, `omitted=reason:count,…` | the omission diagnostic ("Omitting unsupported geometry"): 1 when `MAG_RENDER_MAIN_OMIT_UNSUPPORTED_GEOMETRY=1`, the prepared packets that left items out, the items they left out, and those items by the decline each would have caused (`DirectGeometry`, `UnsupportedGeometry`); the line's last two fields |

Each window decline (code 16 and up) also prints, with or without the seam trace, a
`[mag-render-main-decline] code=<code> count=<n> job=… user=… commands=<address>/<count>/<bytes> <detail>`
line for the first four of each code and then at powers of two of its count. `commands=` is the
job's own command-list header (job `+0x280`), to compare with the window's assumption that the
command list is the ten commands before the user block (address `user − 0x50`, 10, 80). The
detail is the window's own: what it read and which check failed. A `CohortRecord` (17) decline names the record word (command `+0x1C`) and the command list's
ten commands, or the shard, the failing field (`address`, `placement` or `length`) and the record's
twenty words (`mag_render_adapter_v212_main_last_decline`).

### Main's sort completion

Main's sort jobs write the cohort lists and the marker block. They are submitted inside the Main
phase, before the flush job, and only a barrier inside the job queue orders the flush job after
them, so they may still run at the flush submission. The packet arm therefore waits for them itself,
on their queue tickets. Established from the 2.12 lift (identities; the behaviour in our words) and
the seam trace:

- **No game wait to reuse.** Between Main's sort submissions and its flush submission, the Main
  phase waits on nothing that covers the sort jobs:
  - the two joins (returns `0x001B79A0`/`0x001B79B0`) collect jobs of the two join types;
  - the wait-for-all and lane reset that follow (calls returning to `0x001B79C4` and `0x001B79D0`)
    work on the join dependency's queue (`0x01768CF0`), not the sort queue. This is the static
    reading. The traced runs recorded no Reset seam from that call, which is not explained yet;
  - the barrier (return `0x001B7A10`) orders work inside the job queue only.

  So there is no later seam to reuse, and the adapter waits on the tickets.
- **The tickets.** Main's sort makes four submissions, one per shard, returning to `0x001ABD74`,
  `0x001ABE74`, `0x001ABF74` and `0x001AC074`. Each has job type `0x01769C10`, family 0 at user block
  `+0x14` and its shard (0 to 3) at user block `+0x0C`. The submit leaves the job's queue ticket in
  the job: a u16 at `+0x2A0` and the queue container at `+0x2A4`. In the traced updates the four
  tickets are consecutive, in site order, between the Shadow runs' tickets and Main's flush ticket.
  So the sorts most likely share the queue that the Main phase's barriers name (`0x01768C00`). The
  trace does not record the container itself.
- **The queue container.** It has the offsets the v1.0 cohort observer uses:

  | Offset | Holds |
  |---|---|
  | `+0x00` | the lane block. It holds four lane arrays of eight u16 lanes each, at `+0x40`, `+0x50`, `+0x60` and `+0x70`. Tickets use the last one, array 3 at `+0x70` |
  | `+0x04`, `+0x08` | the SPURS instance and workload id that each push wakes: `cellSpursReadyCountStore` (import stub `0x0115F2AC`, NID `0xF843818D`, called through `0x00800220`) with the count the submission passes in r5. The count was 5 at every traced submission |
  | `+0x20` | the job slots |
  | `+0x28`, `+0x2C` | where each push records its ticket: the container itself and array 3 |

  Within array 3:
  - lane 0 is the highest ticket pushed, raised by each push;
  - lanes 1 to 7 are completion marks;
  - a reset sets lanes 2 to 7 to `0xFFFF` and lanes 0 and 1 to one start value (0, except in
    `0x00800658`).
- **Completion rule.** A ticket has completed once lanes 1 to 7 all hold at least its value
  (unsigned 16-bit). The game uses this test when it waits for one job: in `0x001A5BA8`, which the
  per-type reap `0x00B39E98` runs for each job, through `0x00B7F814` to `0x007FFD40`, on array 3.
- **Resets.** Array lanes are rewritten by `0x007FFBF0`, which rewrites all four arrays, and by
  `0x007FFCE0`, `0x008004F8`, `0x008005A8` and `0x00800658`, which each rewrite one (container in
  r3, array in r4). These are the cohort's ResetAll and Reset seams. In the traced runs, the Reset
  seam touched `0x01768C00` only at start-up, and it stayed under its record cap, so every Reset
  call was recorded. The ResetAll records reached their cap, and every recorded one was of another
  queue.

What the host does (`mag_render_main_submission.cpp`, packet builds only):

1. **Record.** The cohort's Submit seam hands each submission's return to the Main submission.
   Inside the armed Main phase on that thread, a submission returning to one of the four sites is
   recorded, by its shard, only if all of these hold:
   - Main's sort type and family 0;
   - a shard below 4 that is not already recorded;
   - a nonzero ticket;
   - a ready count from 1 to 255;
   - a queue in the shape above, with lane 0 at least the ticket;
   - a SPURS instance that is 128-byte aligned and a workload id below 32.

   Anything else at those sites rejects the phase's sort. Each new arm of the phase starts with no
   tickets.
2. **Stale.** The cohort's Reset (array 3, or an array index past 3) and ResetAll seams, on entry,
   mark every recorded ticket of that container stale.
3. **Confirm.** At the flush submission, before the copy, it needs:
   - all four shards of this phase's arm;
   - each ticket still current: not stale, the same lane block, lane 0 not below it.

   If every ticket has completed, the sort is confirmed with no wake. Otherwise it repeats each
   distinct wake (instance, workload and count) once, as the push did. It then polls the lanes,
   yielding between looks, until every ticket has completed, one is no longer current, or 2 s have
   passed. 2 s is the v1.0 cohort observer's deadline, and the bound cannot be raised. After three
   timeouts in a row the session stops waiting.
4. **Flag.** Only a confirmed sort sets `MAG_RENDER_V212_MAIN_SORT_COMPLETE`. Every other outcome
   leaves it clear, so the window declines with `SortUnconfirmed` (27):

   | Outcome | Meaning |
   |---|---|
   | `confirmed` | every ticket completed |
   | `shape` | not exactly the four shards of this phase, or a rejected sort submission |
   | `stale` | a reset seen, a moved lane block, or lane 0 below a ticket |
   | `wake_failed` | the repeated wake returned an error |
   | `timeout` | the deadline passed with a ticket pending |
   | `stopped` | the waits are stopped for the session, after three timeouts in a row |

The host never writes the lanes and never takes completion from anything but the lanes.

With the seam trace, each confirmation also prints one `[mag-render-main-sort]` line, at most 256
while the trace is armed. The line gives:
- the phase's arm count, the outcome and whether it waited;
- the wait in microseconds, from the repeated wake to the outcome (`wait_us`; 0 when every ticket
  had already completed);
- how many tickets were still pending;
- the recorded shards, the four tickets and the queue.

That is the per-update cost on the PPU thread.

A third line, `[mag-render-main-surfaces] declines=code:count,…`, gives the surface declines so
far by `SurfaceDeclineReason` code ("Surface identities", "Declines").

A fourth line, `[mag-render-main-textures]`, gives the asset-texture uploads ("Asset textures"):

| Field | Meaning |
|---|---|
| `windows` | preparations whose targets were wrapped for upload (every one past the input checks) |
| `maps=local/io` | those whose input carried a local-memory mapping, and an I/O mapping |
| `uploaded` | uploaded images added to packets (once per image and window) |
| `decodes`, `hits=version/content`, `reads=snapshot/version` | the upload cache: images decoded, lookups answered without a decode, and source spans read (every read is a counted snapshot read until texture writers have a write watch) |
| `uncached`, `evictions`, `revoked`, `entries`, `bytes` | images too large to keep, entries evicted and revoked, and what the cache holds now |
| `declined`, `declines=name:count,…` | texture requests declined, by name: `not-bound`, `aliases-render-target`, or the upload's own (`location`, `border-texels`, `format`, `extent`, `levels`, `pitch`, `source-range`, `budget`, `unreadable`, …; `texture_upload::decline_name`) |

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
# Arm C only, in a third build directory: -DMAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN=ON
#   -DMAG_RENDER_ADAPTER_MAIN_SUBMISSION_PACKET=ON
```

The owned arms (B and C) need the runtime's native owner, `PS3RECOMP_RSX_NATIVE_OWNER=1`, read
when its backend starts. Without it every owner create fails: the counter line shows `owner=` rising
with last status 8 (`BorrowOwnerFailed`), `owner_detail=-2` and `owned=0`. A build with
`MAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN=ON` sets it itself, before `main()`, when the run sets
`MAG_RENDER_MAIN_CUTOVER=1` and the variable is absent
([ps3recomp-flags.md](../ps3recomp-flags.md#retail-212-render-adapter-lab)); an explicit value wins.

**The cutover owns only while its arm file exists:** `MAG_RENDER_MAIN_CUTOVER_ARM=<path>`, or else the
seam trace's `MAG_RENDER_ADAPTER_SEAM_TRACE_ARM`. With neither named it owns nothing. The harness
creates the file once the game is in-world, so front-menu Mains are never owned (PC arm B4 wedged at
the title screen owning them). Submissions declined while unarmed count as `unarmed=` on the
counter line.

**An empty Main takes no native queue position.** It draws nothing natively, so it needs none, and
on Vulkan a position is dangerous: a reservation holds the runtime's original queue submissions on
the CPU until the ring watch reports Main's arrival, and a present or fence wait that comes first
blocks until then, which can be never (PC arm B4: the present thread parked in
`vk_hold_wait_locked`, the FIFO stopped, "Not Responding"). Its slot is resolved locally when the
watch reports (`local=` on the counter line).

**A packet commit (arm C) on Vulkan uses the arrival order**, an explicit lab switch:
`MAG_RENDER_MAIN_ARRIVAL_COMMIT=1` (no build sets it). It needs the runtime's version-2 Vulkan
queue order (`runtime-v212` from tekulvw/ps3recomp#233). The packet's reservation then validates
its imports under a lease of their own and only names its position: nothing is held, so a present
or fence wait before Main's arrival cannot block. When the ring watch is armed, its cookie is
armed for arrival. At the arrival the runtime puts every earlier original submission on the queue
and starts the hold on the command consumer, before the report; the arrived report takes that hold
and binds it to the position, and the native worker submits the batch with it, without the lease.
The bridge asks for a 250 ms hold deadline. A hold that passes it ends itself: the held work goes
on in order, the batch is refused as expired (`[mag-render-arrival] hold expired, batch not
submitted`; the position completes declined), and the runtime refuses further queue-order
reservations for the rest of that owner lifetime. Only queue-order reservations latch: the owner
itself is not marked failed. A position whose watch could not be armed, or whose hold could not be
taken, is declined at arrival; any other watch outcome starts no hold; a hold not taken is
abandoned by the runtime when the report returns; and a watch cancelled before it could report is
disarmed.

When the switch is set, each native device prints once
`[mag native vulkan] arrival queue order on|unavailable: status=… lifetime=…`. A runtime without
version 2 prints `[mag-render-arrival] MAG_RENDER_MAIN_ARRIVAL_COMMIT=1 has no effect: …` once, and
arm C then stays prepare-only, as before. The packet counter line ends with
`arrival=armed/arm_refused/taken/take_refused/unarmed/disarmed/last_status`, then `abi5=`, the commits
whose packet came as ABI5.

**Omitting unsupported geometry** is a lab diagnostic, `MAG_RENDER_MAIN_OMIT_UNSUPPORTED_GEOMETRY=1`
(no build sets it; read once per process). With it, an item whose geometry the packet cannot
produce, direct geometry (packet reason 23 `DirectGeometry`) or a group and geometry source without
a preparation in the packet (reason 24 `UnsupportedGeometry`, such as group 3 before the packet runs
wind before the packet ran it, or group 7 skinned), is left out of the packet instead of declining
the window. Everything else is unchanged: the
item's state effects still apply, so the items after it plan as they would
([behavior/scene-plan.md](behavior/scene-plan.md#omitted-items)); every other decline still
declines; and the packet declares the item as an unresolved one, so the native receipt counts it in
`omitted_items`. A window that then commits draws **an incomplete Main**: the left-out items are
missing from the frame, and the original's depth pre-pass still has them. It exists only to see a
committed Main past the items the packet cannot draw yet; never use it for a parity or performance
judgement. The packet line's `omit=` and `omitted=` count what it left out.

The older reserved order (`MAG_RENDER_VULKAN_RESERVED_COMMIT=1`) is unchanged. It holds from the
reservation on the PPU thread until the arrival, the hold PC arm B4 deadlocked on, so do not use it
for arm C. The arrival order takes precedence when both are set. Without either switch, arm C on
Vulkan is *prepare-only*: the imported reservation is unsupported, the packet is released and the
run stays an empty Main. On Metal the commit keeps its own reservation path; neither switch
applies there.

With or without the seam trace, every failed owner create (at most eight per process) and the first
eight refused imported reservations, then each at a power of two of the count, print

```text
[mag-render-main-owner] create failed: attempt=<n>/8 status=<status> detail=<native status> PS3RECOMP_RSX_NATIVE_OWNER=<value or (unset)>
[mag-render-main-owner] reserve refused: count=<n> status=<status> detail=<native status> MAG_RENDER_VULKAN_RESERVED_COMMIT=<value or (unset)> MAG_RENDER_MAIN_ARRIVAL_COMMIT=<value or (unset)>
```

and detail -2 in either adds a line naming the switch. The counter line ends with `owner_detail=`,
the native status behind the last owner or reservation failure, then `unarmed=` and `local=`.

The counter line (and the packet line in packet builds) also prints, with or without the seam
trace, on the first armed submission and on each of the first eight owned updates. Each of those
owned updates also prints the job manager's queue state the skipped submit would have pushed into:

```text
[mag-render-main-owner] queue owned=<n> module=<job type> q=<queue object> spurs=<SPURS> wid=<workload> b=<block> ready=<16 ready-count bytes> q0=list:<address> lanes:<8 u16> … q3=…
```

The flush submit pushes the job into a queue of the job manager named by its module object
(queue object `u32 [module + 0x9C]`, block `u32 [queue]`; per queue *k* a record list at
`u32 [block + 0x30 + 4k]` and eight u16 lanes at `block + 0x40 + 16k`: lane 0 the pushed count,
lanes 1 to 7 per SPU) and wakes the workload named at `queue + 4`/`+ 8`. The PPU's end-of-update
drain waits until queue 3's lanes 1 to 7 reach its pushed count (PC arm B5 hung there).
Each returned owned Main now gives the wake its skipped submit would have given (the job queue's
ready-count store, [behavior/material-flush-job-v212.md](behavior/material-flush-job-v212.md#the-job-queues-wake));
the counter line ends with `wakes=<stored>/<failed>/<last status>`.


Four runs, each a Training session of a few minutes, then the same in 256-bot Domination:

| Run | Build | Environment | Expected |
|---|---|---|---|
| 0, control | arm A | `MAG_RENDER_ADAPTER=1 MAG_RENDER_ADAPTER_SEAM_TRACE=1` | `cutover_off` equals `calls`; the game as before |
| A, decision only | arm A | as 0, plus `MAG_RENDER_MAIN_CUTOVER=1` | `compiled_out` about once per update, every other decline near 0; the game as before |
| B, empty Main | arm B | as A, plus `MAG_RENDER_MAIN_CUTOVER_ARM=<file>` created in-world | `unarmed` until the file exists, then `owned` about once per update, `jobs_returned` and `local` equal to it, `reserve=0`; no Main pass on screen; no hang |
| C, with packet | arm C | as B (prepare-only on Vulkan: `MAG_RENDER_MAIN_ARRIVAL_COMMIT` and `MAG_RENDER_VULKAN_RESERVED_COMMIT` unset) | as B, and a `[mag-render-main-packet]` line after each counter line. Expected now (with the marker total of #559): `sort=` mostly `confirmed`; `prepared` near the confirmed count once lighting and fog qualify: in Training, where bank zero is disabled, the window runs lighting, its items and fog ("Fog on 2.12"); with bank zero enabled also the stencil mask and the group-15 producers ("Group 15 on 2.12"); `codes` at 30 (`InheritedStateUnavailable`) on the first owned update of a VM, and otherwise at 32 (`Packet`) with: reason 10 `Producer`, the stencil mask, lighting, fog, the quincunx resolve or the downsample declining, whose detail names the input (items 27–38 below, and the ladder in "Not established: named declines"; `fog: group-13 bank: …` is the recovery or a check against the bank), reason 27 `Programs` lighting's or fog's programs refused by the translator, reason 30 `Packet` a colour-target selector other than 1, reason 1 `ProducerInputs` a renderer or selection read that failed, reason 7 `Target` a surface finding, see `[mag-render-main-surfaces]`, and reasons 5 and 13 to 29 an item's sources, textures, geometry or programs) after it, each after a full cohort copy, and at 27 (`SortUnconfirmed`) for each update whose sort was not confirmed; another packet reason, or code 33, is a finding about the pass record ("The pass record") or a specification to re-verify; `items` the cohort size; `commits=0`. Any code from 16 to 26, or 28, is a finding about the cohort or setup inputs ("Assumptions a PC run could overturn"). `boundary` should count one read per owned update with no failures, and `boundary_compare` how often the state at Main's boundary repeats. `[mag-render-main-textures]`: `windows` near the owned count, `maps` equal to it on the local side (a smaller local count means the runtime served no local memory), and now that windows reach their items, `uploaded` rising and cache hits on the later windows, with any `declines` named. `[mag-render-main-surfaces]` now also counts the shadow map's depth key (location, offset and pitch of `PARAMS+0x1530`'s descriptor, format 2): an `Absent` count there with reason 10 `unit 1: no image for the depth plane` is item 28. `inherited=mismatch` now also counts a colour-target selector that changed between the prediction and the boundary |
| C, omitting unsupported geometry | arm C | as C, arrival commit, plus `MAG_RENDER_MAIN_OMIT_UNSUPPORTED_GEOMETRY=1` | as C, arrival commit, with the windows that declined at an item's geometry (packet reasons 23 and 24) prepared and committed instead: `omit=1/<packets>/<items>` with `<packets>` near `prepared`, and `omitted=` by reason. The packet runs group-3 wind now ("Group-3 wind on 2.12"), so in Training `omitted=` should stay empty or hold only `DirectGeometry`; in Domination it holds `UnsupportedGeometry` for group 7 (skinned characters, about 20 per Main run in the recordings). Any other reason there is a defect. The committed Main is missing exactly those items; the next decline, if any, is the one after the items in "Not established: named declines" |
| C, arrival commit (Vulkan) | arm C | as C, plus `MAG_RENDER_MAIN_ARRIVAL_COMMIT=1` | the native device's `arrival queue order on` line, then as C. While windows decline (`prepared=0`) nothing is reserved or armed: `arrival=0/0/0/0/0/0/0`. Once windows prepare packets (Training first): `arrival` armed and taken near `prepared`, `commits` equal to taken, no `hold expired` or `reserved batch not submitted` line, and no hang. A committed packet carries ABI5 steps (two depth-colour derivations before lighting, a colour snapshot before fog); a native refusal of one is a finding to report with its stage |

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
  shows the next writer got a valid writer state after an owned Main;
- in arm C, the `[mag-render-main-packet]` lines: the `codes` and `items` distribution, the
  `sort=` outcomes and wait times, the `boundary`, `boundary_compare` and `predictions` counts,
  and the frame-time cost of the wait and the copy against arm B (both run on the PPU thread
  inside the submission);
- in arm C, the `[mag-render-main-sort]` lines: the wait per update, and the outcome of each
  update that was not confirmed;
- in arm C, the `[mag-render-main-surfaces]` lines, which stay empty until a window reaches its
  targets, which a window does once its sort is confirmed and its inherited state predicted; then
  they show which surface
  keys resolve.
- in arm C, the `[mag-render-main-textures]` lines: the `maps` counts and, once windows reach
  their items, `uploaded`, the cache counters and the decline names.
- in arm C with the arrival commit: the `arrival=` counts, every `[mag-render-arrival]` and
  `[mag native vulkan] reserved batch not submitted` line, and whether a present or the FIFO ever
  stalls (a hold now lasts from Main's arrival to the worker's submit, at most 250 ms).
  The `[mag-render-seam]` `callee-saved` records at `0x001AD8BC` under the Main root show r19 and
  r25 for Main's own submissions.

### Assumptions a PC run could overturn

Arm C rests on these. Each has a check that makes it decline rather than misread, and arm C's
codes show which one failed:

1. **r19 holds Main's pass record at its flush submission.** The trace has shown it only at the
   Depth submission, as the first pass record. Overturned: `PassObject` (16 + 2 = 18).
2. **The pass record keeps v1.0's offsets** for the item and transform bases (`+0xE4`/`+0xE0`), the
   camera (`+0x19A`) and its own address (`+0x1FC`). Overturned: `PassObject`, `Camera` (19) or
   `ItemBases` (20).
3. **The marker block's per-shard layout is as recorded** (sixteen group counts, a zero word, the total at `+0x44`; C7 overturned v1.0's `+64`),
   and Main's block index is 0. Overturned: `MarkerBlock` (21) or `Cohort` (25).
4. **Item indices start at the list's first byte,** and the population is the marker block's total.
   The item's group is bits 6–3 of byte 0, and its count in the marker block bounds each shard's
   items of that group. C8 overturned v1.0's bits 7–4 in all 4,823 windows: item 15 was the first
   group-1 item, whose high nibble reads 0. Overturned: `ItemRecords` (23) or `Cohort` (25). The
   detail names the population error with the item's group, byte 0, the shard and the count, and
   a byte 0 with bit 7 set by that bit.
5. **The transform slot rule is v1.0's, and each shard is in group order, then v1.0's
   within-group key** (bytes 4–15, then bytes 0–2; group 15 by bytes 0–15). Overturned:
   `Transforms` (24) or `Cohort` (25: `UnsortedShard`, with the group, shard and list
   position).
6. **The sort confirmation covers what the copy reads.** Lanes 1 to 7 reaching a sort ticket means
   that sort job has finished writing its lists and marker block. The game's own reap frees the
   job on the same rule. Overturned: codes 21 to 25 appear intermittently in updates whose
   `[mag-render-main-sort]` outcome is `confirmed`.
7. **The copy's cost on the PPU thread is acceptable** in a lab run (about 2,000 items and
   transforms per update). Overturned: arm C is clearly slower than arm B.
8. **The ring watch's *arrived* report can run the owner's commit** on the command consumer
   without stalling it. This is untested in a game until a packet is prepared: no 2.12 window
   gets past the finish's fog event yet ("Not established: named declines").

The sort confirmation ("Main's sort completion") rests on these. Each one makes it decline rather
than confirm, and its counters show which one failed:

9. **One sort per phase.** The four submissions at the sort sites inside the armed Main phase are
   this update's Main sort, one per shard, and the phase kicks the sort once before its root. The
   phase has a second sort-kick call (returning to `0x001B7C5C`) that the traced runs never
   reached. Overturned: `sort_rejected`, or `shape` outcomes.
10. **No reset or wrap in between.** The sort queue's lanes are not reset, and its tickets do not
    wrap, between Main's sort submissions and its flush submission. In particular the sorts do not
    use the join dependency's queue, whose lanes the Main phase resets before its root (the call
    returning to `0x001B79D0`). Overturned: `sort_resets`, or `stale` outcomes; in every update if
    the sorts use that queue.
11. **The wake is the queue's own.** Container `+0x04`/`+0x08` name the SPURS instance and workload
    that the push wakes, with the count in r5, and repeating that wake is harmless, as every push
    already does it. Overturned: `wake_failed` outcomes, or any change in the game with the packet
    arm that the empty-Main arm does not show.
12. **The wait is short.** The sorts sit behind the barrier at `0x001B787C`, after the Shadow runs in
    the same queue, so the wait can include those runs. Overturned: `sort_wait_buckets` mostly at
    16 ms or longer, or arm C clearly slower than arm B.
13. **The sorts need nothing more from the PPU.** Nothing the sort jobs wait for is done by the PPU
    after the flush submission. Overturned: every wait ends in `timeout`, each costing 2 s, until
    three in a row stop the waits (`stopped`).

The setup and the inherited state ("Main's setup on 2.12", "The inherited state") rest on these:

14. **Main's setup sources are where "Main's setup on 2.12" says,** for every Main run, not only
   the recorded Training and Domination ones: lists enabled, depth control 0, and seventeen
   resolved references in the pass record. Overturned: `SetupRecordUnqualified` (28) after a
   confirmed sort.
15. **The reference slots keep v1.0's roles.** The recorded streams call them where v1.0's roles
    put them, but a bank's content is not visible to job recordings. If a 2.12 bank does other
    work (for example the empty-looking first initial bank, whose producer the planner routes to
    the stencil mask), a packet would draw a producer the original does not. Overturned: frame
    dumps of a committed packet differ from the original around the producers.
16. **The state at Main's boundary repeats from one update to the next.** The prediction is the
    previous boundary. Overturned: `boundary_compare` shows mostly *changed*; every packet would
    then be declined at arrival, and the prediction needs another source (for example the
    previous writers' final state).
17. **The bounded register snapshot is current at the arrived report.** The runtime decodes every
    earlier command before it reports, and its own dispatch-target snapshot relies on that. If
    the draw engine batched register writes past that point, the snapshot would lag. Overturned:
    `boundary` reads fail (status −4 inside a primitive) or a committed packet's state differs
    from the original's in frame dumps.
The closing state (arms B and C; [behavior/material-flush-job-v212.md](behavior/material-flush-job-v212.md),
"Main's closing state") rests on these:

18. **The closing state is all the work after Main needs from Main's state.** An owned Main calls
    the restore bank twice and the nine end-of-Main banks, and writes the recorded register state
    around them, but none of the initial, group-13, group-15 or auxiliary banks, and none of its
    items' state. This holds if the restore bank, those writes and the end-of-Main banks cover
    every register the skipped banks and draws set and later work reads without setting it first.
    The banks' contents are not visible to job recordings. Overturned: arm B or C shows wrong
    rendering after Main (post-processing, UI) that arm A does not. A direct check would compare
    the register state where the next writer's stream starts, arm A against arm B; no hook reads
    it there yet (the boundary snapshot is taken only at Main's own opening marker).
19. **The banks named at the submission are the ones to call.** The pass record's table holds
    the update's set of a double-buffered table, filled before the submit, and the original calls
    the same offsets from almost the same stream position. Overturned: a hang or corrupt
    rendering at the end of Main in arm B but not in arm A; or `terminal_declined` with detail 84
    (`Bank`) in steady state.
20. **r19 holds the pass record at Main's own submission, and it names itself at `+0x1FC`.** As
    item 1, now also for arm B. Overturned: every owned update declines with detail 84.
21. **The auxiliary records only draw.** The five (Training) or one or two (Domination) calls to
    game-prepared lists after the auxiliary bank are neither called by the terminal nor drawn by
    the native packet. Each is followed by the restore bank and the closing state, so the state
    they leave does not survive Main. Overturned: what they draw (transparent or effect geometry)
    is missing in arm C frames, or their state does survive.

The planner's pass record ("The pass record") rests on these. The recordings cover Training and
Domination only, and no recording shows the job's own reads of the record:

19. **Every Main run's record has the recorded layout,** not only the recorded ones. Overturned:
    `Packet` declines with `ItemSources` (the microcode or geometry is not found from the asset
    bank), `Producer` (a group-12 descriptor address that is zero or unaligned) or
    `DeformationRefused`, after a confirmed sort.
20. **The worker count behaves as v1.0's.** 2.12's count is larger than v1.0's, and the
    admissions take the minimum with 1 or 2. If the 2.12 job used the field another way, the admitted
    deformations would differ. Overturned: group-0, group-4 or group-11 geometry differs from the
    original in frame dumps of a committed packet.
21. **The view environment record keeps v1.0's layout at its 2.12 address** (128 bytes per camera,
    rows at `+0x10`). Only the lift shows the address; no recorded run reads it. Overturned:
    group-0 geometry differs in frame dumps, or `DeformationRefused` for non-finite rows.
22. **Stencil use and the shader packer are what the streams showed:** stencil use off and sRGB
    output on in every recorded Main run. Another value is planned as read, but no recording has
    shown its stream. Overturned: frame dumps differ in stencil or sRGB state.

Main's invocation values ("Main's invocation values") rest on these:

23. **The renderer's selection controls at the flush submission are the ones the banks were
    generated with.** The window reads `+0x3174` and `+0x317C` when the submission is held, after
    the generator ran. Overturned: a seam trace of the generator's flag (the low byte of r6 at the
    call into `0x001BD278`) that differs from the window's reading in the same update; or
    `SetupRecordUnqualified` (28) windows with lists disabled while the flag the window reads is
    enabled.
24. **Nothing between Main's opening and its draws changes the colour-target selector.** Main's
    streams do not write it, and the game's surface setting does not; a setup bank could, but
    bank contents are not in the recordings. Overturned: committed packets whose colour output is
    missing or lands in the wrong target in frame dumps, while the boundary confirmed the
    prediction.
25. **The selector repeats from one update to the next,** like the rest of the prediction (item
    16). Overturned: `inherited=mismatch` counts that appear only now that the selector is
    compared (a mismatch the previous rule would have accepted).
26. **Main's target index is 0.** The Main phase sets it just before generating the banks.
    Overturned: `Packet`/`Target` declines, or a packet drawing into the other index's target in
    frame dumps.

The lighting producer ("Lighting on 2.12") rests on these. The lighting capture
(`MAG_RENDER_ADAPTER_TRACE_LIGHTING`, "Lab capture switches") checks items 27 and 28 without a
cutover:

27. **Lighting's descriptors have v1.0's formats.** Unit 0 at `+0x3120` is a linear `0xA5` packed
    alias of the role-1, index-0 record's Z24S8 depth (same location, offset and pitch); unit 1 at
    `PARAMS+0x1530` is a linear `0xB0` depth descriptor with a pitch of at least four bytes per
    texel. Overturned: reason 10 `producer texture bindings: UnsupportedDepthSource` (an alias
    that does not match its owner's depth plane, or another depth format), `unit <n>: a swizzled
    descriptor …`, or, for a colour format at the lighting address, `lighting: MissingImage`
    after an `aliases-render-target` or `NotARenderTarget` decline.
28. **The shadow map has an allocation the host finds by its depth key.** The Shadow job renders
    it as a depth target, so the runtime keeps a depth allocation at its location and offset, at
    least the descriptor's size, and its depth plane counts as cleared since the allocation.
    Overturned: `[mag-render-main-surfaces]` `Absent` for that key and reason 10 `unit 1: no
    image for the depth plane …`; or code 31 `Imports` with `Uninitialised` for that key, if the
    runtime does not count the Shadow job's depth clear as a full clear.
29. **Lighting's fragment rows are its program's logical constant slots 0–7.** The program file's
    relocation directory maps them as it maps a technique's (behavior/main-lighting.md, "In a
    packet"). Overturned: reason 27 `Programs` with a `Mapping` or `Bounds` detail at lighting, or
    lighting drawn with wrong values in frame dumps of a committed packet.
30. **Lighting's vertex program reads only rows known at that point:** row 4, its own static
    rows, and rows earlier work made known. Overturned: reason 27 `Programs` with `unknown vertex
    constant (row)`.
31. **The derived images hold what the original samples.** A packed alias carries a zero stencil
    lane, as the runtime already does ([behavior/depth-as-colour.md](behavior/depth-as-colour.md),
    open question 1), and the shadow map's value is the host's unquantised depth. Overturned:
    lighting's alpha differs from the original's in frame dumps of a committed packet.

The fog producer ("Fog on 2.12") rests on these. The Training setup-bank capture ("Setup-bank
capture results") shows the bank's shape; the checks against the bank test the rest in every
window:

32. **The group-13 bank at the flush submission is this invocation's.** The bank generator runs in
    Main's preparation, before the submission, and the window copies the bank while the
    submission is held. Overturned: `Row(n)` or `Bounds` declines in updates where the camera or
    fog changes, but not in still ones.
33. **The bank's I/O page is in the host's map.** The host passes the 4,096 I/O page addresses at
    every preparation. Overturned: `fog: group-13 bank: Source`.
34. **The bank's inline transfers land on the fog program's inline rows.** The capture shows 16-byte
    transfers, all 16-byte aligned, into the program copy the bank binds. Overturned: `NotARow`
    or `Transfer` declines; then the program file in the registry is not the one the bank patches.
35. **Fog's rows 5 to 7 and its depth bounds are computed as on v1.0.** The window computes them
    from the fog block at renderer `+0x50`, the camera through `TOC+0x23E4` and the 2.12 constants,
    and the bank holds the game's. Overturned: `Row(5)`, `Row(6)`, `Row(7)` or `Bounds`; the
    capture's upper bound is `FTOP`'s value, which supports the bounds rule.
36. **Fog's program samples the scene colour through unit 0 at its own pixel only**
    ([behavior/main-fog.md](behavior/main-fog.md), open question 2), so the snapshot gives what
    the original reads. Overturned: fog differs from the original's in frame dumps of a committed
    packet.
37. **The quincunx resolve and the downsample do nothing while bank zero is disabled.** Their
    specifications say so, and in the capture both group-15 banks (slots 4 and 5) and the
    stencil-mask bank (slot 0) are a bare return while the fog bank draws once with the `+0x3140`
    source, the bank-zero-disabled source. Overturned: a non-empty slot 4 or 5 in a capture whose
    windows report bank zero disabled.
38. **With bank zero enabled the group-15 producers behave as on v1.0,** and the downsample record's
    depth plane is a host depth allocation found by its key. No capture with bank zero enabled
    exists. Overturned: `downsample: Target("downsample depth")` or `Association` declines, or
    the resolved or downsampled images differ in frame dumps.

## Lab capture switches

Three default-off captures for a PC run that can build and set switches but cannot attach a
debugger. They answer three open questions: what the setup banks hold ("Main's setup on 2.12",
"Open on 2.12" in [material-setup.md](behavior/material-setup.md#open-on-212)), whether the
producer-generation flag the bank generator receives matches the renderer's selection words at the
flush submission ("Main's invocation values", which arrives with the window-inputs change), and
what lighting unit 0 samples ("The Main producers on 2.12"). They are in
`src/render_adapter/mag_render_main_capture.cpp`, built only with the main-submission stage. They
read registers and guest memory and write only their own output. The original submission runs as
it would without them, whatever `MAG_RENDER_MAIN_CUTOVER` says.

**Build.** Arm A of the "PC run recipe": the lift prepared with `--candidate-seams` and the stages
`configuration shadow-view update-loop cohort main-submission`, configured with
`-DMAG_V212_RENDER_ADAPTER_LAB=ON -DMAG_RENDER_FRONTEND_RUST=ON -DMAG_RENDER_FRONTEND_NATIVE=ON
-DMAG_RENDER_ADAPTER=ON -DMAG_RENDER_ADAPTER_SHADOW_VIEW=ON -DMAG_RENDER_ADAPTER_COHORT=ON
-DMAG_RENDER_ADAPTER_MAIN_SUBMISSION=ON`. Arms B and C carry the same captures. Without the
candidate seams the update identity is never accepted and every `update=` reads 0; the captures
still work. No hook stage was added. The generator seam is the cohort stage's existing `Producer`
entry scope on `0x001BD278` (pinned), and the capture keeps only the call returning to `0x001B3998`,
the bank generator's call in Main's preparation `0x001B3114`. No `PS3RECOMP_*` switch is involved.

**The output is game data.** Bank bytes, descriptors and surface records come from the running game.
Keep the trace directory and the stderr log under the run's own directory (`runs/`, Git-ignored).
Never commit, attach or upload them. Report only identities: hashes, sizes, offsets, end kinds and
counts. Each output file begins with a `# PRIVATE:` line, and stderr bank lines follow a
`PRIVATE:` notice.

| Variable | Default | Effect |
|---|---|---|
| `MAG_RENDER_ADAPTER=1` | off | the adapter's master switch; every capture needs it |
| `MAG_RENDER_ADAPTER_TRACE_SETUP_BANKS=1` | off | setup-bank capture (below) |
| `MAG_RENDER_ADAPTER_TRACE_SETUP_BANKS_MAX=<n>` | 8 | armed updates captured, 1 to 256 |
| `MAG_RENDER_ADAPTER_TRACE_SETUP_BANKS_BYTES=<n>` | 4096 | per-bank cap in bytes, 64 to 32768 (the spec's 8192-word copy budget), rounded down to 4 |
| `MAG_RENDER_ADAPTER_TRACE_GENFLAG=1` | off | generation-flag capture (below) |
| `MAG_RENDER_ADAPTER_TRACE_GENFLAG_MAX=<n>` | 16 | lines printed of each kind before only powers of two of the count, 1 to 1024 |
| `MAG_RENDER_ADAPTER_TRACE_LIGHTING=1` | off | lighting unit-0 capture (below); needs the directory |
| `MAG_RENDER_ADAPTER_TRACE_DIR=<directory>` | unset | an existing directory for the private files. Unset, or not writable: bank bytes go to stderr |
| `MAG_RENDER_ADAPTER_TRACE_ARM=<path>` | unset | when set, the setup-bank and generation-flag captures count and print only while this file exists, looked for at most every 250 ms |

A switch is on only when its value is exactly `1`. An override outside its range keeps the default.
Every capture is per armed update: a flush submission inside an armed Main phase on its thread (r2
the engine TOC, r3 and the job's `+0x288` Main's flush type), at most once per arm.

### Setup banks

At the flush submission the pass record is r19. It must name itself at `+0x1FC`; otherwise every
reference reads `0xffffffff` and `pass_valid=0`. Each of the seventeen u32 references at
`+0x208 + 4·slot` is an I/O offset. `0xffffffff` is unresolved, as the game writes it. The runtime's
located-range accessor (`cellGcmNativeReadLocatedRange`, location main) resolves each offset. It
serves at most to the end of the offset's 1 MiB I/O page, and that is `mapped`.

A bank has no size field. It is a command subroutine that ends at a top-level return
([material-setup.md](behavior/material-setup.md), "Command-stream format"), so the capture walks
its words in order. It steps over each method packet's payload and keeps the bytes through the end
word:
- `return` ends the bank;
- `jump` ends the walk: the bytes after it are not the bank's, and the target is named;
- `header` is an invalid header word, which also ends the walk;
- a call does not end the bank: its target is named (`calls=<count>:<first four targets>`) and the
  walk goes on after it. Call targets are not dumped;
- `cap` means no end was found within the cap or the mapped bytes, and the bytes are kept to there.

Other values are `unresolved`, `unmapped` (the accessor maps nothing) and `pass` (the pass record
did not name itself).

One stderr line per capture:

```text
[mag-render-setup-banks] capture=<n>/<max> arm=<arm occurrence> update=<update id> pass=0x<r19> pass_valid=<0|1> offsets=<17 I/O offsets> addresses=<17 guest addresses, 0 when none> bytes=<17 kept sizes> out=<file|stderr>
```

Then, in `<trace dir>/mag-setup-banks-<pid>.txt` (or stderr), seventeen bank lines per capture,
each followed by its bytes as hex, 32 bytes per line:

```text
[mag-render-setup-bank] capture=<n> slot=<0..16> offset=0x<I/O offset> address=0x<guest> mapped=<bytes> bytes=<kept> end=<return|jump|header|cap|unresolved|unmapped|pass> at=0x<I/O offset of the end word> target=0x<jump target> calls=<count>:0x<t0>,0x<t1>,0x<t2>,0x<t3>
[mag-render-setup-bank-data] capture=<n> slot=<s> +0x<byte offset> <64 hex digits>
```

The bytes are the bank as it stands at the submission, before the RSX reads it. Slots follow v1.0's
roles ("Main's setup on 2.12").

### Generation flag

Two seams, each logged separately:
- **Generator.** At the entry of the bank generator `0x001BD278` returning to `0x001B3998`: the
  low byte of r6 (`flag`), the whole r6, the renderer as r3 minus `0x31D0`, and that renderer's
  words `+0x3174` and `+0x317C`. `words_flag` is the flag the Main window computes from those
  words: 1 when `+0x3174` is zero or `+0x317C` is nonzero. `arms` counts the Main phases armed so
  far, so the next Main is `arms + 1`.
- **Submission.** At the flush submission: the renderer through its TOC slot (`TOC+0x233C`, the
  producer global `RENDERER`), its two words, the flag computed from them, and the last generator
  call seen since the previous submission. `match=1` when the generator's flag equals the
  submission's, `0` when it does not, and `-` when no generator call came between. `mismatches`
  counts the disagreements so far.

```text
[mag-render-genflag] generator n=<n> arms=<arms so far> update=<update id> flag=<r6 low byte> r6=0x<r6> renderer=0x<renderer> read=<0|1> w3174=0x<word> w317c=0x<word> words_flag=<0|1>
[mag-render-genflag] submission n=<n> arm=<arm occurrence> update=<update id> renderer=0x<renderer> read=<0|1> w3174=0x<word> w317c=0x<word> flag=<0|1> generator=<flag|-> generator_n=<n> generator_update=<id> generator_renderer=0x<renderer> same_thread=<0|1> match=<1|0|-> mismatches=<count>
```

Each kind prints its first `MAG_RENDER_ADAPTER_TRACE_GENFLAG_MAX` lines, then only at powers of two
of its count. A submission with `match=0` prints as well, up to 64. These lines hold no game bytes,
only two words and a flag.

### Lighting unit 0

With `MAG_RENDER_ADAPTER_TRACE_LIGHTING=1` and a trace directory, each time the file
`<trace dir>/arm-lighting-capture` appears, the next flush submission removes it and writes
`<trace dir>/mag-lighting-<pid>-<n>.txt`. The file is looked for at most every 250 ms, and there are
at most 16 captures per process. Touch the file again for another. If the file cannot be removed,
the capture stops for the session, so one file never captures every update. The capture holds:
- the renderer, its two selection words and the flag;
- for each candidate unit-0 source, the compact descriptor (32 bytes) at renderer `+0x3120` (bank
  zero enabled) and `+0x3140` (disabled);
- each source's owning surface record (84 bytes): `+0x2CB8` (role 1, index 0) and `+0x2BAC` (the
  downsample depth record) ([main-producer-inputs.md](behavior/main-producer-inputs.md));
- each owning record's depth plane: offset `+0x40`, pitch `+0x44`, DMA context `+0x48`
  (`0xFEED0000` local, `0xFEED0001` main, else location -1), and the guest address the
  located-range accessor gives the plane;
- lighting unit 1's full descriptor: the 48 bytes at `PARAMS+0x1530`, where `PARAMS` is the word
  at `TOC+0x235C` ("Producer inputs").

```text
[mag-render-lighting] capture=<n> arm=<arm occurrence> update=<id> renderer=0x<renderer> read=<0|1> w3174=0x<word> w317c=0x<word> flag=<0|1>
[mag-render-lighting] source=+0x3120 address=0x<guest> record=+0x2cb8 record_address=0x<guest> depth_offset=0x<offset> depth_pitch=<bytes> depth_dma=0x<context> depth_location=<0|1|-1> depth_guest_address=0x<guest, 0 when none>
[mag-render-lighting-data] descriptor=+0x3120 +0x<byte offset> <hex>
[mag-render-lighting-data] record=+0x2cb8 +0x<byte offset> <hex>
[mag-render-lighting] params=0x<PARAMS> unit1=+0x1530 address=0x<guest, 0 when unreadable> read=<0|1>
[mag-render-lighting-data] params=+0x1530 +0x<byte offset> <hex>
```

Each capture also prints one stderr summary:

```text
[mag-render-lighting] capture=<n>/16 arm=<occurrence> update=<id> renderer=0x<renderer> params=0x<PARAMS> flag=<0|1> sources=<readable>/2 unit1=<0|1> written
```

**Not captured: the depth bytes.** The capture keeps the plane's address, not its bytes, for two
reasons. At the PPU's flush submission the RSX has not yet run this update's commands, which
produce the depth lighting samples. And the runtime keeps a depth plane on the GPU: it writes one
to guest memory only for its own reads. So the guest bytes behind the plane at that moment are
neither this update's depth nor, in general, any finished depth. A dump would mislead. A correct
capture belongs on the command consumer, after the depth pass and before lighting's draw. That is a
runtime capture, not an adapter seam.

### Capture results

One Training session on the PC (build `bfd6bf8`, cutover unset), identities only:

- **Generation flag.** 2048 submissions: the generator's flag and the window's reading agree in
  every one (`mismatches=0`), with role forcing off and `+0x317C` clear: assumption 23 holds.
- **Lighting.** Both captures: `+0x3120` a linear `0xA5` descriptor whose location, offset and
  pitch are the role-1, index-0 record's depth plane, `+0x3140` one whose plane is the downsample
  record's (`+0x2BAC`), and `PARAMS+0x1530` a linear `0xB0` 2048×1024 descriptor: assumption 27
  holds. The role-1, index-0 record has anti-aliasing mode 3; the downsample record's depth plane
  is the one the role-2 records name.
- **Setup banks.** Eight armed updates, one pass record; the offsets alternate between two
  buffers. Every bank ends at a return except slots 8 and 16, which pass the 4,096-byte cap; no
  bank calls another. Slots 0, 2, 4, 5, 9, 10, 11 and 14 are a bare return. Slot 1 (lighting) is
  1,396 bytes, slot 3 (fog) 1,676, slots 6 and 7 204 each, slot 12 1,400, slot 13 652 and slot
  15 3,792. Slots 1, 3, 6 and 7 are identical across the eight updates; slot 8 differs in every
  one, slot 12 takes five forms and slots 13, 15 and 16 two.
- **Bank zero is disabled in Training.** The lighting bank draws once with the `+0x3140` source
  and targets the role-2, index-1 record; the fog bank draws once and restores a role-2 record;
  the stencil-mask and group-15 banks are empty. This is the bank-zero-disabled path of the
  specifications ("Surface selection" in
  [main-producer-inputs.md](behavior/main-producer-inputs.md)): Main draws into the role-2 record
  of index 0, and its depth plane is the downsample record's, the plane lighting's source
  aliases.
- **The fog bank** loads the vertex program's static row and vertex rows 1 and 0, binds one
  fragment program copy in local memory, writes 17 16-byte inline transfers into it holding seven
  distinct rows (an untinted program: rows 0 to 6), binds units 0 and 1, enables the depth-bounds
  test with an upper bound of `FTOP`, draws the full-screen triangle and restores the surface.
  This settles the recovery of fog's prepared rows ("Fog on 2.12").

### PC recipe: Training and Domination

Build arm A as in "PC run recipe". For each run, make a fresh run directory under the checkout's
`runs\` (Git-ignored), with a `capture` directory in it. Then start the lab engine the usual way with
this environment (PowerShell):

```powershell
$run = "runs\v212-capture-training-<date>"   # or ...-dom-<date>
New-Item -ItemType Directory -Force "$run\capture" | Out-Null
$env:MAG_RENDER_ADAPTER = "1"
$env:MAG_RENDER_ADAPTER_TRACE_SETUP_BANKS = "1"
$env:MAG_RENDER_ADAPTER_TRACE_GENFLAG = "1"
$env:MAG_RENDER_ADAPTER_TRACE_LIGHTING = "1"
$env:MAG_RENDER_ADAPTER_TRACE_DIR = (Resolve-Path "$run\capture").Path
$env:MAG_RENDER_ADAPTER_TRACE_ARM = (Join-Path $env:MAG_RENDER_ADAPTER_TRACE_DIR "arm")
# Leave MAG_RENDER_MAIN_CUTOVER unset: the captures need no cutover, and the game renders as before.
# Start the engine as usual, with stderr redirected to "$run\stderr.log".
```

1. **Training.** Start a Training session and wait about 30 s in-world. Then
   `New-Item "$env:MAG_RENDER_ADAPTER_TRACE_ARM"`. The next eight updates write their setup banks,
   and the generation-flag lines start.
2. Once `[mag-render-setup-banks] capture=8/8` appears, `New-Item
   "$env:MAG_RENDER_ADAPTER_TRACE_DIR\arm-lighting-capture"`. Wait for `[mag-render-lighting]
   capture=1/16 ... written`. Turn the camera or move, then touch the file again for a second
   capture.
3. Play for about two minutes, then end the session normally.
4. **Domination.** The same in 256-bot Domination, with a new run directory and process: arm after
   spawning, take two lighting captures (one while firing, if possible), and play to the match end
   or about five minutes.

Report from each run, and keep the files themselves private:
- for each slot, the `end` kind, `bytes` and `calls` of each capture. Whether each slot's bytes
  are identical across the eight captures, as a SHA-256 per slot and capture computed locally;
- any `pass_valid=0`, `unresolved` or `unmapped` slot;
- the generation-flag `flag`/`words_flag` values, the final `mismatches` count, any `match=0` line
  in full (words and flags only), and whether `generator_renderer` equals the submission's
  `renderer`;
- for each lighting capture, the first descriptor byte of each source (the masked format), the
  `depth_location`, `depth_pitch` and `depth_dma`, whether `depth_guest_address` is nonzero, and
  whether the unit-1 descriptor was read.

## The 2.12 Main window

Stage 1 copies Main's sources at the flush submission, while the submission holds the frame
build, and plans the Main packet over the copy ([design/main-cutover.md](design/main-cutover.md),
"Reading the scene"). `crates/mag-render-adapter-scene/src/v212_main_window.rs` does this:

1. **The copy.** `HeldCopy` owns every byte the window reads. It copies from the guest only
   during the call the host makes while the submission is held, and is sealed after it.
2. **The cohort.** `copy_cohort` follows the run's own inputs from its root input (below) into an
   `OwnedVisibilityCohort`, through the adapter core's cohort builder.
3. **The setup.** `copy_setup` reads Main's setup sources from the copied user block and pass
   record ("Main's setup on 2.12") and qualifies them for the planner, or declines by name.
4. **The window.** `main_window` builds a `MainWindow` over the copy. Inputs whose 2.12 location is
   not established are explicit options, and each one that is absent declines by name. The
   inherited state is the host's prediction ("The inherited state").
5. **The packet.** `build_v212_main` runs the four steps, then `main_packet::build_main_packet`,
   and lists the surfaces the packet imports. `src/render_adapter`'s host reaches it through
   `v212_main_ffi.rs`, which keeps a planned packet under a handle until it is committed once or
   released.

### Inputs and their evidence

Identities and offsets only. "Lift" is a static reading of the 2.12 lift of the flush chunk
`0x001AC8C4`; "trace" is the seam trace; "recordings" are the job-I/O recordings
([behavior/material-flush-job-v212.md](behavior/material-flush-job-v212.md#the-interface-on-212)).

| Input | Where | Evidence |
|---|---|---|
| User block | job `+0x28C` | lift and recordings, as for the stream terminal |
| Command list | user block − `0x50` (ten 8-byte commands) | recordings: Main's user block starts at command `+80` |
| Cohort input record | the word at command `+0x1C`; 80 bytes | recordings |
| Cohort record entries | a list of 8-byte transfer entries (byte count, guest address): 1 the pass record (`0x2F0`, r19), 2 the marker block (`0x140`, marker base `+0x2FB0`), 3 + *k* shard list *k*'s head (`0x10`, the list's address); the window checks entries 1 and 2 against the submission | PC arm C6: the decline lines' record words, every Main submission; the recordings show the job's copy after these transfers ([behavior/material-flush-job-v212.md](behavior/material-flush-job-v212.md#cohort-input-record)) |
| Item indices | u16 from the list's first byte on, at most `0x1000 / 2` per list | recordings: the job manager delivers each list's first 16 bytes (its first eight indices) with the job, and the run reads the rest from `+0x10` on; the 48 recorded Main runs fetched 1,528 item records that none of their own list reads names ([behavior/material-flush-job-v212.md](behavior/material-flush-job-v212.md), "Lists"). Until this correction the window read from `+0x10` and dropped each shard's first eight items |
| Marker base | r25 at the submission | qualified ("Guest data the adapter reads") |
| Main's marker block | marker base `+0x2FB0`, 4 × 80 bytes: per shard, sixteen u32 group counts (`+0x00`–`+0x3C`), a word that reads 0 (`+0x40`), the shard's total at **`+0x44`**, then two words that read 0. v1.0 keeps the total at `+0x40` | lift: the chunk hands the job `0x140` bytes from marker base `+0x2FB0 + 0x140 ×` its block index, and the Main root passes index 0. Recordings: that layout, with the total equal to the counts' sum, in all 144 recorded Main, Depth and Shadow runs. PC arm C7: read with v1.0's `+0x40`, every window declined (`MarkerBlock`, total 0) |
| Pass record | r19 at the submission; an `0x2F0`-byte record at marker base `+0xB0 + 0x2F0 × n`, n < 15 | lift: the chunk takes the next record of that array, keeps it in r19 up to the submit call and hands the job its `0x2F0` bytes; trace: r19 at the Depth submission was marker base `+0xB0` |
| Pass record self-reference | pass `+0x1FC` holds the pass address | lift: the chunk writes it (v1.0 has the same rule, `material-sources.md`) |
| Item-record and transform bases | pass `+0xE4` and `+0xE0`, equal to the marker base's `+0x4` and `+0xC` | lift: the chunk copies them from the bucket, which is the marker base on 2.12 (v1.0 makes the same check against its bucket) |
| Camera | pass u16 `+0x19A`, at most 3 | lift: the chunk stores the camera as the word at `+0x198`, after checking that it is at most 3 |
| Item records, transforms | 32 bytes at items + 32 × index; 112 bytes at transforms + 112 × slot, with v1.0's slot rule (`transform_slot`) | recordings: the runs read 32-byte item records and 112-byte transforms; slot rule from v1.0 |
| Setup sources | user block `+0x40`, `u8 +0x44`, `u16 +0x4E`; pass `+0x208`, seventeen references | "Main's setup on 2.12" |

Each check that fails declines the window with its own reason: `CommandList`, `CohortRecord`,
`PassObject` (off the grid, or not naming itself), `Camera`, `ItemBases`, `MarkerBlock` (counts not
adding up to the total, or a total over a list's capacity), `Lists`, `ItemRecords`, `Transforms`,
`Cohort` (the cohort builder's identity, budget, group-population and order checks) and
`CopyBudget`.

### Main's setup on 2.12

On v1.0 Main's 160-byte setup record is its user block
([behavior/material-setup.md](behavior/material-setup.md)). On 2.12 the user block holds the ring
fields at those offsets, and the setup is split between a few user-block fields and a table in the
pass record. The behaviour is specified in
[behavior/material-setup.md](behavior/material-setup.md#retail-212); the evidence:

| Field | 2.12 location | Evidence |
|---|---|---|
| Group-enable word | user `+0x40` (u32) | lift: the flush chunk stores the root call's group argument there; the Main root passes a constant whose low half enables all sixteen groups. Recordings: the same word in all 48 Main runs |
| Lists enabled | user `u8 +0x44` | lift: the chunk stores the root call's lists argument as one byte; the Main phase passes 1 exactly when the word at `+0x3174` of the object it works on (its first argument) is zero. The three bytes after it are not written for the run. Recordings: 1 in all 48 Main runs, and every stream behaves as v1.0's lists-enabled rule says (bank calls, depth-bounds transitions) |
| Depth control | user `u16 +0x4E` | lift: the chunk stores the root call's depth-control byte there as a halfword; the Main root always passes 0. Recordings: 0 in all 48 runs, and group 1 switches the depth comparison to *equal*, v1.0's rule for depth control 0 |
| Setup-bank references | pass `+0x208`, seventeen u32 IO offsets | lift: before the submit call the chunk fills the table through `0x001BC808`, which resolves seventeen handles of a double-buffered table (the update's set) into IO offsets, or `0xFFFFFFFF` for a handle it cannot resolve. Recordings: in every Main run all seventeen resolved, and the stream calls each of them (below) |

The seventeen references are v1.0's setup-record references in v1.0's order: three initial
banks, the group-13 bank, two group-15 banks, the auxiliary bank, the restore bank, and the nine
end-of-Main banks (v1.0 user `+0x70` to `+0x90`). The recorded streams place each call where v1.0's
role for that slot puts it, in all 48 runs:

- slots 0–2 at the start of the stream, before the first item, right after the sRGB output write;
- slot 3 where the group-13 transition is written;
- slots 4 and 5 where the group-15 transition begins;
- slot 6 after the group-15 work, followed by the auxiliary records (with slot 7 between them in
  half the runs, as v1.0's per-record choice between the auxiliary and restore sets allows);
- slot 7 again after the auxiliary records: in Training just before Main's *set reference*
  command and report pair, in Domination before one more drawn item; and once more after the
  pair;
- then the blended and terminal render state (sRGB off, all colour channels, depth write on, blend
  off, texture units 11 and 15 disabled) and a vertex-array reset, slots 8–11, another vertex-array
  reset, and slots 12, 15, 16, 13, 14 in that order: v1.0's order for `+0x80`, `+0x8C`, `+0x90`,
  `+0x84`, `+0x88` with the optional `+0x90` taken. From the *set reference* command to the last
  call, every run writes the same 113 words, apart from the reference value, the report indices
  and the bank offsets ([behavior/material-flush-job-v212.md](behavior/material-flush-job-v212.md),
  "Main's closing state").

One group-transition constant differs from v1.0: the depth-bounds range is `[0.55, 1.0]`
(`setup::v212::BOUNDS_RANGE`), at the start of the walk and at group 3, in every run. Every other
transition the streams show (groups 1, 3, 5, 8 to 11, 13 and 15) writes v1.0's values.

The window qualifies the setup for the planner only with values 2.12 was observed with: lists
enabled, depth control 0, and all seventeen references resolved, nonzero, aligned and inside IO
memory. Anything else declines with `SetupRecordUnqualified` and the decode's reason in the
detail. The planner then reads the record (`MainSetupSource::Decoded`) with 2.12's depth-bounds
range.

The window carries the end-of-Main references in the packet (`V212MainSetup::terminal_targets`).
The 2.12 stream terminal calls the restore bank and the nine end-of-Main banks, with the register
writes around them, in the recorded order (`MainTail`); the owned path reads them from the pass
record. It calls none of the other seven, which set the state of Main's own draws
("Assumptions a PC run could overturn", items 18–21).

### The pass record

The planner reads the pass record through a per-build table, `pass_layout::RETAIL_V1` and
`RETAIL_V212` (`crates/mag-render-behavior/src/pass_layout.rs`; [behavior/scene-plan.md](behavior/scene-plan.md#pass-record-layouts)).
The 2.12 record is `0x2F0` bytes (v1.0 `0x2B0`). Two changes move fields: one word is added at
`+0x104`, so the fields from v1.0 `+0x104` through the pass control move by 4; and the
setup-reference table takes `+0x208..+0x24B`, so the block v1.0 keeps at `+0x208..+0x234`
(shader packer, worker count, geometry mode among it) moves to `+0x258..+0x274`, with its words
in another order, and v1.0's fields from `+0x238` on move by `0x40`. Every field the planner reads
is established:

| Field | v1.0 | 2.12 | Evidence |
|---|---|---|---|
| Pass matrix `X` (16 words), depth anchor, view matrix `W` (16 words), binding lane 3, alpha modulation `μ`, render mode | `+0x00`, `+0x68`, `+0x80`, `+0xD0`, `+0xD8`, `+0xDC` | same | lift: the flush chunk writes each at the same statement as its v1.0 twin (`0x00CFE834`); recordings: the render mode is the same in every Main run |
| Unit-11 full descriptor address | `+0x110` | `+0x114` | lift: stored from the same accessor of the same object, after the three resource stores that also moved by 4; recordings: every Main run reads a 48-byte descriptor at the address this word holds |
| Stencil use (top byte) | `+0x114` | `+0x118` | lift: the byte store of a callee identical to v1.0's; recordings: the byte is clear in every run, while the v1.0 offset holds the nonzero top byte of the descriptor address, and no Main stream ever enables the stencil test, which v1.0's group-5 rule would with stencil in use |
| Distance words (3) and denominators (3) | `+0x118`, `+0x124` | `+0x11C`, `+0x128` | lift: the same two three-word copies, each 4 bytes later |
| Parameter-column table base | `+0x140` | `+0x144` | lift: the same two stores, 4 bytes later; recordings: every Main run reads two 128-byte rows from the address this word holds |
| Pass control | `+0x144` | `+0x148` | lift: the store of the root's route argument, 4 bytes later; recordings: one value in every Main run and another in every Depth run, as a route word |
| Override mode and mask | `+0x190`, `+0x194` | same | lift; recordings: no override in every Main run |
| Camera, water rows, unit-12 and unit-13 compact descriptor addresses | `+0x19A`, `+0x19C..+0x1BB`, `+0x1BC`, `+0x1C0` | same | lift; recordings: every Main run reads a 32-byte descriptor at each of the two addresses |
| Depth scale `k`, time `t`, own address | `+0x1DC`, `+0x1E0`, `+0x1FC` | same | lift (the depth scale's source changed from a constant to a value behind a TOC pointer; the field did not move) |
| Shader packer (sRGB output) | `+0x220` | `+0x258` | lift: on both builds the chunk sets the same bucket word to the negated byte at `+0x329C` of the same object, then copies the bucket block into the record; recordings: nonzero in every run, and every Main stream turns sRGB output on at its start |
| Worker count | `+0x22C` | `+0x260` | lift: the bucket initializer (2.12 `0x001ABA1C`, v1.0 `0x00CFD858`) writes the bucket's worker count and every record's default from one constant, which is at least 2 on both builds and larger on 2.12; recordings: that constant in every run. The admissions take `min(count, 1 or 2)`, so any count of at least 2 admits what v1.0's does |
| Geometry mode | `+0x230` | `+0x268` | lift: the bucket word the chunk sets to the same constant as v1.0 just before the copy; recordings: that constant in every run |
| View environment record address | `+0x238` | `+0x278` | lift: the same statement stores the bucket's environment array entry for the camera (bucket `+0x3610 + 0x80 × camera`, v1.0 `+0x3210`); recordings: that address in every run |
| Wind `ω0..ω3`, `θ` | `+0x260..+0x270` | `+0x2A0..+0x2B0` | lift: a callee identical to v1.0's fills the four words, and `θ` is stored after it; recordings: `θ` equals `t` in every run |
| Asset bank / geometry resource base | `+0x284` | `+0x2C4` | lift: the same store from a TOC global, next to the wind call; recordings: the job's address base in every run, and the run's microcode-sized reads lie above it |

"Lift" is the 2.12 flush chunk `0x001AC8C4` aligned statement by statement with its v1.0 twin;
"recordings" are the 48 Main and 46 Depth job-I/O recordings, whose runs carry the record in their
input. The fields the 2.12 Main path does not read are not established: v1.0 `+0x104..+0x10C`
(2.12 `+0x108..+0x110`) and `+0x21C`, which only the v1.0 adapter's texture capture reads; on 2.12
the item texture sources come from [material-textures.md](behavior/material-textures.md) instead.

### Group-3 wind on 2.12

Main's group-3 items (wind) are depth-tested for equality against the original depth pass, whose
Edge geometry jobs displace them with the game's own wind values (natively on Windows, where the
native Edge core is the 2.12 default). So the 2.12 window runs group 3 with those values
(`MainWindow::group_three_wind`; [behavior/noninstanced-deformation.md](behavior/noninstanced-deformation.md),
"Group 3 with the game's wind values"), evaluated in binary32 in the native core's order: for
equal decoded banks the positions are the native core's bit for bit
(`tests/fixtures/native_edgegeom_wind_vectors.txt`). The v1.0 window keeps declining group 3.

| Input | 2.12 source | Evidence |
|---|---|---|
| Wind `ω0`, `ω2`, `ω3`, phase `θ` | pass record `+0x2A0`, `+0x2A8`, `+0x2AC`, `+0x2B0` ("The pass record") | recordings: in all 45,849 group-3 Edge children of the 144 recorded runs (11,032 from the 48 Main runs), the child's wind words and `θ` are the 20 bytes at `+0x2A0` of a pass record in the run's input whose time `+0x1E0` equals that `θ` |
| Material rows `M0`, `M1` | the primary material `+0x00..+0x1F` | recordings: every group-3 child's rows are the first 32 bytes of a material copy the run read |
| Object origin `T` | the item's transform record `+0x10..+0x18` | recordings: every group-3 child's translation is bytes `+0x10..+0x1B` of a 112-byte transform the run read |
| Mode | pass geometry mode `+0x268` and material flags bit 0 | recordings: every group-3 child is mode `0x28`, flavour 1, and its pass record's geometry mode reads 10 (bit 1 ignored: 8, so the materials set bit 0); the worker minimum is then 1, as the admission requires |
| Produced vertices | the partition's output layout | recordings: every group-3 child's layout has three declarations (20-byte vertices); an index-only group-3 item would draw its decoded positions |
| Instancing | none | group 3 is not instanced: every group-3 child has instance count 1. Instanced wind is group 0 ([behavior/group-zero-deformation.md](behavior/group-zero-deformation.md)) |

Not checked on 2.12: the draw-batch bytes `+0x18` and `+0x1B` the admission reads (optional
post-processing); an item they refuse declines with `DeformationRefused` (packet reason 26) and
`PostProcessing` in its detail. A capture that would settle them: one Training Main run's job-I/O
recording with, for each group-3 item record the run fetched, its 32 bytes next to the Edge child it
produced.

### Main's invocation values

Besides its sources, a Main invocation has two values of its own
([behavior/main-producer-inputs.md](behavior/main-producer-inputs.md), "Invocation values"): the
producer-generation flag ([behavior/main-effects.md](behavior/main-effects.md), "Generation
guard") and the target index `k`. Main's pass also needs the colour-target selector in effect
(main-effects.md, "Supplied associations"). On v1.0 all three are observed values. On 2.12 the
window reads them; none is a host input:

| Value | 2.12 source | Evidence |
|---|---|---|
| Producer-generation flag | the copied renderer: 1 when its role-forcing word `+0x3174` is zero or its word `+0x317C` is nonzero, otherwise 0 (`producers::GenerationSource::RendererSelection`, `RendererObject::selection_generation_flag`). The planner refuses a flag a caller supplies for 2.12 | lift: the Main phase's preparation `0x001B3114`, called from `0x001B7DDC` just before the Main phase `0x001B7518` (whose root call at `0x001B7A88` submits the flush), forms the value from those two words of the renderer it works on and passes its low byte to the bank generator `0x001BD278`. The generator runs the per-bank producer dispatch `0x001BCD7C` for each of the seventeen setup banks; with the value 0, banks 0 to 11 get no producer work. Neither word is written between there and the flush submission: their only writers are setters (`0x0021A880`, `0x0021AAF8`) that neither the preparation nor the Main phase reaches. Recordings: lists were enabled in all 48 Main runs, and the Main phase enables the lists exactly when `+0x3174` is zero (its other operand is the constant 0), so role forcing was off and the flag enabled in every recorded run |
| Target index `k` | 0 (`V212FrameInputs::target_index`, which the C ABI sets) | lift: just before the bank generator, the preparation makes the index-0 record current (role 1 when bank zero is enabled and role forcing is off, otherwise role 2; the record `select(0, 1)` names either way), stores index 0 at renderer `+0x2FB0`, and asks the generator for the current index, which it then reads from `+0x2FB0` |
| Colour-target selector | the predicted boundary state's method `0x220` (`InheritedMainState::colour_target`), checked at the boundary with the pipeline state and the texture units ("The inherited state") | recordings: none of the 48 Main streams writes method `0x220`. Lift: the game's surface setting (`0x001AED48`, through the GCM surface writer `0x0077CA68`) writes the clip, format, pitches and offsets, window offset, shader window, DMA contexts, anti-aliasing control and scissor, never the colour target. The only writer of that method is a graphics-library routine (`0x0077C90C`), reached from renderer functions (`0x001B2624`, `0x001B3B5C`) that neither the preparation, the bank generator nor the Main phase reaches by direct calls. So nothing between Main's opening and its draws is known to change it; a setup bank that did would be visible only in bank contents |

The selector is the only value Main's pass opening needs from it: colour target A (1) opens, any
other selector declines with the builder's `Packet` (packet reason 30,
`Unsupported("colour target")`).

A disabled flag does not reach the planner on 2.12 in a consistent guest: it needs role forcing
on and `+0x317C` clear, and with role forcing on the Main phase disables the lists, which the window
declines as `SetupRecordUnqualified` ("Main's setup on 2.12"). So every window that reaches the
planner plans with the flag enabled, and its walk starts with the initial producers.

### Not established: named declines

| Input | Decline | Why |
|---|---|---|
| Main's sort completion | `SortUnconfirmed` | the sort jobs write the lists and the marker block. The Main phase orders them before the flush job only inside the job queue (its barrier), so at the submission they may still run. The packet arm's host sets `FLAG_SORT_COMPLETE` only after it has seen this update's four sort tickets complete ("Main's sort completion"). Otherwise the cohort is copied and checked, then the window declines |
| Setup sources with a value 2.12 was not observed with | `SetupRecordUnqualified` | lists disabled, a nonzero depth control, or a reference that is unresolved, zero, unaligned or outside IO memory ("Main's setup on 2.12") |
| Inherited pipeline state and texture units | `InheritedStateUnavailable` | the host gives no prediction until it has read a boundary in the VM ("The inherited state"); a prediction that does not decode is none |
| The lighting producer's inputs | `Packet` with the builder's `Producer` (reason 10), detail `producer texture bindings: …`, `unit <n>: …` or `lighting: …` | the flag is enabled and a 2.12 setup resolves all three initial references, so the walk runs the stencil mask and then the lighting producer ("Lighting on 2.12"). Its descriptors at renderer `+0x3120`/`+0x3140` and `PARAMS+0x1530`, and the records owning them, are not recorded on 2.12: lighting runs from v1.0's layouts and declines by name where a value does not qualify |
| Fog's prepared rows and values | `Packet` with the builder's `Producer` (reason 10), detail `fog: group-13 bank: <error>` or `fog: <error>` | fog runs ("Fog on 2.12") with its prepared rows recovered from the group-13 setup bank, and its computed rows and depth bounds checked against the same bank. A bank the window cannot copy (`Source`: its I/O page is not in the host's map), one whose writes the recovery does not understand (`Program`, `ConstantWrite`, `Transfer`, `NotARow`, `Slot`, `Missing`, `VertexRow`, `Variant`) or whose values differ from the computed ones (`Row(n)`, `Bounds`, `NoBounds`) declines |
| The group-15 producers' inputs | `Packet` with the builder's `Producer` (reason 10), detail `quincunx: <error>` or `downsample: <error>` | with bank zero disabled both do nothing (their first step). With it enabled the quincunx resolve needs a consistent binding of the partner role-2 record and colour target A, and the downsample the downsample record's depth plane (`Target("downsample depth")` when the host has no initialised allocation for its key, `Association` when that record is not bound) and the derived alias of `+0x3120` |

Asset textures are no longer a decline of their own: the window uploads them ("Asset textures").
A texture whose upload declines still declines the window with the builder's
`TextureImageUnavailable` (packet reason 17), named in `[mag-render-main-textures]`; cases
[material-textures.md](behavior/material-textures.md) does not establish (a non-resident texture
object, for example) decline with `TextureSources` (15).

On 2.12 an unconfirmed sort declines at `SortUnconfirmed` before any cohort read.
A confirmed window can decline at `InheritedStateUnavailable` on a VM's first owned update. Otherwise it reaches the
planner, which reads the pass record with the 2.12 layout ("The pass record"), its invocation
values ("Main's invocation values") and then its targets; the surfaces are established ("Surface
identities"). The ladder from there, each step reached only once the one before is passed:

1. *passed:* reason 10 `Producer` (`GenerationFlag`), which a window without a flag hit at the
   first initial event. The flag is read from the renderer now;
2. the stencil-mask producer (initial slot 0), when bank zero is enabled and its programs are
   registered: it runs, or declines with reason 10 and its own error;
3. *passed:* reason 8 `UnsupportedProducerEvent` (`initial slot 1 routes to Lighting`), which a
   window hit at the lighting producer until the builder ran it. Lighting now runs ("Lighting on
   2.12"), or declines with reason 10 `Producer` and a detail naming the input: `producer texture
   bindings: UnsupportedDepthSource`, `unit <n>: a swizzled descriptor names a depth plane`,
   `unit <n>: no image for the depth plane …` (the host has no allocation for its key, named in
   `[mag-render-main-surfaces]`), `unit <n>: image … cannot derive …`, or `lighting: <error>` from
   the producer itself (`MissingImage`, `MismatchedImage`, `MissingTarget`, `MismatchedTarget`,
   `UninitialisedTarget`, `ProgramAbsent`, `Discards`, `UnsupportedOutputs`, `SampledUnit`,
   `StencilWrites`, `UnknownState`, `SingularCamera`, `NonFinite`, `InvertedBounds`,
   `Misaligned`). Its compilation declines with reason 27 `Programs` (its fragment rows included),
   a sampled unit whose native sampler does not translate with reason 21 `TextureSampler`;
4. *passed once the producers before it run:* reason 30 `Packet` (`ColourTarget`), which a window
   without a selector hit at the Main pass's opening. The selector is the prediction's now, and
   anything but colour target A still declines there;
5. the items, with their textures uploaded; a texture that cannot be uploaded is reason 17, named
   in `[mag-render-main-textures]`. An item whose geometry the packet cannot produce declines with
   reason 23 `DirectGeometry` or 24 `UnsupportedGeometry` (`group <g> with <source>`). *Passed:*
   group 3 (wind, about 640 Edge children per recorded Training Main run), which the window now
   runs ("Group-3 wind on 2.12"); a group-3 item its admission refuses declines with reason 26
   `DeformationRefused`. Recorded Training Main runs have no other group without a preparation;
   Domination Main runs also draw group 7 (skinned characters, about 20 Edge children per run),
   which declines with reason 24 (`group 7 with Skinned`). With
   `MAG_RENDER_MAIN_OMIT_UNSUPPORTED_GEOMETRY=1` those items are left out instead ("Omitting
   unsupported geometry"), and the window goes on to the next step;
6. *passed:* reason 8 `UnsupportedProducerEvent` (`Group13 … in the finish routes to Fog`). Fog now
   runs ("Fog on 2.12"), or declines with reason 10 `Producer` and a detail `fog: group-13 bank:
   …` (the recovery or the checks against the bank, "Not established: named declines") or `fog:
   <error>` from the producer itself (`MismatchedImage`, `MissingImage`, `MissingTarget`,
   `UninitialisedTarget`, `UnknownState`, `StencilWrites`, `Discards`, `UnsupportedOutputs`,
   `SampledUnit`, `FogValues(…)`, `Feedback`); its compilation declines with reason 27 `Programs`;
7. *passed:* reason 8 `UnsupportedProducerEvent` (`Group15 … in the finish routes to Quincunx`).
   With bank zero disabled, as in the Training capture ("Capture results"), both group-15
   producers do nothing. With it enabled the quincunx resolve and the downsample now run ("The
   Main producers on 2.12"), or decline with reason 10 `Producer` and a detail `quincunx: …` or
   `downsample: …`. A group-13 event that items reach during the walk runs or declines the same
   way (without "in the finish"); group-14 and group-15 items are special routes the planner
   refuses, so group 15 is only reached in the finish.

**The next state of a real 2.12 window**, once the marker total (#559) lets it past code 21 and its
lighting and fog inputs qualify, now that group 3 runs (step 5): in Training (bank zero disabled),
a prepared ABI5 packet, unless a group-3 item's admission refuses it (reason 26); in Domination,
reason 24 at its first group-7 (skinned character) item, and past that (or with
`MAG_RENDER_MAIN_OMIT_UNSUPPORTED_GEOMETRY=1`) a prepared ABI5 packet if the downsample record's
plane resolves.

The synthetic tests run that ladder over one generated 2.12 image
(`crates/mag-render-adapter-scene/tests/v212_main_packet.rs`). With role forcing off, as recorded,
the window reads an enabled flag and runs the stencil mask and the lighting producer: lighting's
unit 0 is a linear `0xA5` packed alias of Main's Z24S8 depth and its unit 1 a linear `0xB0` shadow
map outside the surface table, imported by its depth key. The Main pass opens, the item uploads its
asset textures, and the finish runs fog from a group-13 bank on I/O page 2 that holds the rows
the game would have written for the image's fog block and camera. With bank zero enabled fog draws
twice, the quincunx resolve writes the partner role-2 record from Main's colour, which becomes the
current surface, and the downsample writes the downsample record's depth (imported depth-only by
its key) from lighting's derived alias: the unmodified window plans eight passes the native
validator accepts as ABI5, and a host without the downsample record's plane declines it by name.
**The unmodified
Training image** (bank zero disabled, lighting's source at `+0x3140` an alias of Main's own depth
through the downsample record) plans its whole packet through `build_v212_main` and through the C
ABI: lighting's one pass after its two depth-colour steps, Main's pass, then a colour snapshot of
Main's colour and fog's one pass, which samples the snapshot through unit 0 and lighting's derived
alias through unit 1. Fog declines by name for a fog block the bank's rows disagree with
(`Row(5)`), a depth-bounds range past its tolerance (`Bounds`), a bank without vertex row 1
(`VertexRow(1)`) and a host map without the bank's I/O page (`Source`). The same window with its
group-13 and group-15 references cleared plans the stencil mask, lighting's two passes after two
depth-colour steps (RGBA8 from Main's depth, R32F from the shadow map), and Main's pass; the
shadow map's import requires its depth plane. A swizzled alias, a shadow map the host has no allocation for, and an
absent lighting program each decline by name. With role forcing on and `+0x317C` clear the flag is
disabled (an image the game would not plan, see above): every producer event of the seventeen
references is then a no-op, and the whole window, unmodified, uploads a DXT1, a DXT5 and a cube
texture from local memory, keeps a render-target texture imported, and plans a packet the native
validator accepts; the C ABI prepares it under a handle. A predicted selector other than 1
declines at the Main pass's opening. The planned packet, its imports and the commit are also
exercised by `v212_main_window.rs` and `v212_main_targets.rs`.

### The Main producers on 2.12

The 2.12 window runs every producer the setup banks route to: the stencil mask (initial slot 0),
lighting (initial slot 1, "Lighting on 2.12"), the group-12 texture setup, fog (group 13, "Fog on
2.12"), and the quincunx resolve and the downsample (group 15, "Group 15 on 2.12"). The retail v1.0
window still declines at lighting, fog and the group-15 producers.

#### Group 15 on 2.12

With bank zero disabled, as in Training, both producers do nothing: their first step. With it
enabled the builder runs them as specified ([behavior/main-quincunx.md](behavior/main-quincunx.md),
[behavior/main-downsample.md](behavior/main-downsample.md), "In a packet" and "Retail 2.12"):

1. **The quincunx resolve** draws the current surface's colour, through unit 0 with the
   compatibility descriptor (the nearest-sample approximation the specification labels), into
   the partner record `select(i0 ^ 1, 2)`, which becomes the current surface with its producer
   viewport.
2. **The downsample** draws into the downsample record's depth, which the targets bind
   depth-only by its depth key ("Main's targets"), sampling the derived alias of `+0x3120`
   (lighting's step, or one made before the downsample's pass); `select(i0, 2)` then becomes the
   current surface with its jittered viewport.

**The current surface.** Every Main pass opens on the current surface and takes its binding,
viewport, formats and sample grid; producers that change it (fog's restore, the quincunx resolve,
the downsample, the finish) change where the next Main pass draws. Group 15 is only reached in the
finish, so no Main pass follows the resolve in a plan the builder accepts; the packet's carried
state names the surface current at its end.

#### Fog on 2.12

The 2.12 window runs the fog producer ([behavior/main-fog.md](behavior/main-fog.md), "In a
packet" and "Retail 2.12"); the retail v1.0 window still declines there. At the group-13 event,
in the walk or the finish, the builder:

1. **Recovers the prepared rows** from the group-13 setup bank (setup reference slot 3), which the
   window copies by its I/O offset through the host's I/O page map
   ([behavior/main-fog-values.md](behavior/main-fog-values.md), "Prepared rows on retail 2.12"):
   vertex rows 0 and 1 from the bank's constant loads, fragment rows 0 to 4 from its inline
   transfers into the fog program's copy, by the program file's relocation directory. Only when
   fog can draw: role forcing off and its programs present.
2. **Runs `fog::run_fog`** with the camera through `TOC+0x23E4`, the current surface, the "lighting
   ran" flag and the program usage of both variants, then **checks** the computed fragment rows 5
   to 7 and the depth-bounds range against the bank's.
3. **Binds unit 1** by provenance to the lighting source's image (lighting's derived alias when
   it made one, or a new depth-colour step), and **unit 0** to a colour snapshot of the current
   surface's colour, an ABI5 step before fog's first pass ([behavior/colour-snapshot.md](behavior/colour-snapshot.md)),
   when the program samples it; a second draw (bank zero enabled) samples the bound image.
4. **Lowers each draw** into a producer pass with the fog vertex program's static rows and rows 0
   and 1 in the carried bank, and the fragment rows by logical slot, as lighting's.
5. **Restores** `select(i, 1)` as the current surface with its source viewport. Main passes open
   on the current surface and take its viewport, formats and sample grid.

#### Lighting on 2.12

The 2.12 window runs the lighting producer ([behavior/main-lighting.md](behavior/main-lighting.md),
"In a packet" and "Retail 2.12"); the retail v1.0 window still declines there
(`MainWindow::run_lighting`). At the second initial event the builder:

1. **Plans the producer texture bindings** over lighting units 0 and 1
   (`surfaces::plan_producer_bindings`; main-producer-inputs.md, "Producer texture bindings"). An
   unsupported classification declines the window.
2. **Derives each depth request the program samples**, once, with an ABI5 depth-colour step before
   lighting's first pass ([behavior/depth-as-colour.md](behavior/depth-as-colour.md)). The unit-0
   source at `+0x3120` (bank zero enabled) is a packed alias of the role-1, index-0 record's
   Z24S8 depth, which is Main's own record: the step reads Main's bound depth image into an RGBA8
   image. The source at `+0x3140` (bank zero disabled) names the downsample depth record, which is
   not in the surface table, so its plane is imported by its depth key like the shadow map. A
   swizzled descriptor declines.
3. **Imports the shadow map's depth plane.** Lighting's unit 1 (`PARAMS+0x1530`) names the
   Z24S8 surface the Shadow job renders, which is not in Main's surface table. The targets resolve
   it by its depth surface key, kind depth, the descriptor's location, offset and pitch, format 2
   and the descriptor's size (`V212Surfaces::depth_plane_key`), and import it like any depth plane
   ("Surface identities"). The import requires its depth plane, since a step reads it. The step
   reads it into an R32F image of normalised depth.
4. **Runs `lighting::run_lighting`** with the images by provenance, and lowers its one or two
   draws into producer passes into `select(1, 1)` and, with bank zero enabled, `select(1, 0)`,
   with the 2.12 registry entries (vertex `0x13`, fragment `0x4B`).

A packet with steps can be committed only through ABI5: its ABI3 form carries no steps, and its
derived images would be sampled unwritten.

The producer inputs are established ("Producer inputs"): the window reads them with
`producers::RETAIL_V212`, and the C ABI passes the engine TOC. `ProducerLayoutUnqualified` remains
for a caller that gives no TOC.

### Codes

`V212MainDeclineReason::code` numbers the reasons from 16 in declaration order: the checks above
(`CommandList` 16 to `CopyBudget` 26), then `SortUnconfirmed` 27, `SetupRecordUnqualified` 28,
`ProducerLayoutUnqualified` 29, `InheritedStateUnavailable` 30, `Imports` 31 (the imports do not
match the packet's images) and `Packet` 32. Code 33, `PassLayoutUnqualified`, is retired: windows
declined there until the pass layout was established, and no window returns it now; the code stays
reserved for the host's counters. `packet_reason_code` numbers
`MainDeclineReason` from 1 in declaration order. The C ABI (version 3; version 2 inputs, which
have no address map, are still accepted) uses 1 (switch off), 2
(input), 3 (panic), 4 (too many packets kept), 5 (unknown handle), and for the boundary checks 6
(the boundary differs from the prediction) and 7 (a boundary or prediction that is missing or does
not decode).

## Producer inputs

The Main producers' inputs ([material-producers.md](behavior/material-producers.md)) are read with
the 2.12 layout table `RETAIL_V212` in `crates/mag-render-behavior/src/producers.rs`
(`acquire_with_layout`); `build_main_packet` takes the window's layout, and the v1.0 table
`RETAIL_V1` is unchanged. Each
location was established by identity matching: the 2.12 twin of each v1.0 function that reads it
(call graph and statement similarity), then the TOC loads or field offsets at the aligned
statements, then the slot's static contents in the 2.12 ELF where it holds an address. Function
addresses are v1.0 → 2.12. "Lift" names the twins whose aligned loads agree; "ELF" is the static
check. Nothing in the producer input set is left unqualified, so no producer declines for its
layout.

| Global | v1.0 | 2.12 | Evidence |
|---|---|---|---|
| `RENDERER` | `TOC−0x2294` | `TOC+0x233C` | lift: lighting `0x00D1CAD4` → `0x001C2E3C`, fog `0x00D1A430` → `0x001C36E8`, downsample `0x00D1C34C` → `0x001C2B70`; ELF: the slot holds the renderer object `0x01785480` |
| `PARAMS` | `TOC−0x227C` | `TOC+0x235C` | lift: lighting; ELF: a 16-aligned data address |
| `JITTER` | `TOC−0x6FC` | `TOC+0x3D90` | lift: `0x00D7F864` → `0x0021A1C4`, `0x00D7F2DC` → `0x00219CAC`, `0x00D7EBE0` → `0x002194EC`, `0x00D7ECE0` → `0x00219750`; ELF: a data address, the one the fog camera's slot also holds |
| `COMMON_VC` | `TOC−0x2B9C` | `TOC+0x1AC4` | lift: the common-block writer `0x00CFCC38` → `0x001AA9F0`, a weaker twin whose stores into the block use the same offsets in both builds; ELF: a 16-aligned data address |
| `VP_TABLE` | `TOC−0x550` | `TOC+0x3F18` | lift: vertex registry getter `0x00D8780C` → `0x002204BC`; ELF: a data address |
| `FP_TABLE` | `TOC−0x54C` | `TOC+0x3F1C` | lift: fragment registry getters `0x00D8783C` → `0x002204EC`, `0x00D87864` → `0x00220514`; ELF: a data address |
| `V_ONE`, `S_DEPTH` | `TOC−0x21E8`, `−0x21E4` | `TOC+0x2430`, `+0x2434` | lift: lighting; ELF: a 16-aligned read-only vector, a read-only `f32` |
| `BASIS_B`, `BASIS_A`, `BASIS_C` | `TOC−0x243C`, `−0x2438`, `−0x2434` | `TOC+0x2194`, `+0x2198`, `+0x219C` | lift: the parameter-transform helper `0x00D14970` → `0x001BAC10`; ELF: 16-aligned read-only vectors |
| `Z0`, `Z1`, `ZH` | `TOC−0x22A0`, `−0x22A8`, `−0x22A4` | `TOC+0x2330`, `+0x2328`, `+0x232C` | lift: lighting and fog (`Z0` and `Z1` also downsample); ELF: `f32` constants |
| `PA`, `PB`, `PC`, `PD` | `TOC−0x221C`, `−0x2218`, `−0x2214`, `−0x2210` | `TOC+0x243C`, `+0x2440`, `+0x2444`, `+0x2448` | lift: lighting and fog; ELF: `f32` constants |
| `LOFF` | `TOC−0x21E0` | `TOC+0x2438` | lift: lighting; ELF: an `f32` constant |
| `FTOP` | `TOC−0x220C` | `TOC+0x245C` | lift: fog; ELF: an `f32` constant |
| `T_LO`, `T_HI`, `T_UVFAR`, `T_FAR` | `TOC−0x754`, `−0x750`, `−0x74C`, `−0x748` | `TOC+0x3D38`, `+0x3D3C`, `+0x3D40`, `+0x3D44` | lift: full-screen triangle helpers `0x00D7B8E4` → `0x0021667C`, `0x00D7BAC4` → `0x0021685C`; ELF: `f32` constants |
| `VP_HX`, `VP_HY` | `TOC−0x6F8`, `−0x6F4` | `TOC+0x3D94`, `+0x3D98` | lift: `0x00D7F864` → `0x0021A1C4`, `0x00D7EBE8` → `0x002194F4`; ELF: `f32` constants |
| `CLIP_MIN`, `CLIP_MAX` | `TOC−0x27D8`, `−0x27DC` | `TOC+0x1E4C`, `+0x1E48` | lift: the surface viewport clip `0x00D084E8` → `0x001AED48`; ELF: `f32` constants |
| Fog camera variable | `TOC−0x223C` | `TOC+0x23E4` | lift: fog; ELF: a data address (see `JITTER`) |

| Object field | v1.0 | 2.12 | Evidence |
|---|---|---|---|
| Renderer offsets (`+0x30` to `+0x329F`, projection fields) | as specified | the same | lift: the producer twins above, the stencil prepass `0x00D17468` → `0x001BD564`, the quincunx `0x00D1AD40` → `0x001C288C`, surface selection `0x00D0860C` → `0x001AEE6C` (strides `0x54` and `0xA8`) and descriptor selection `0x00D082F4` → `0x001AFD5C` use the same renderer offsets; the depth record through the identical helpers `0x00D20030`/`0x00D20040` → `0x001CB0C8`/`0x001CB0D8`; the fog block at record `+0x20` in `0x00D21580` → `0x001CDA80`; the camera fields through the identical `0x00D7EAB8` → `0x00219480`; the fog controls through the identical `0x00D7FD70` → `0x0021A740` |
| `PARAMS` transforms | `+0xD0`, `+0xB50` | the same | lift: `0x00D14970` → `0x001BAC10` (stride `0xA80`), called with `PARAMS` by the lighting twin |
| `PARAMS` lighting unit 1 descriptor | `+0x1520` | `+0x1530` | lift: the accessor `0x00D12B64` → `0x001B8DE0`, called with `PARAMS` by the lighting twin |
| `PARAMS` bytes read | `0x15AC` | `0x15BC` | moved with the descriptor; fits the `0x10` move after the shadow manager's parameters in `mag_render_frontend_seams.h` |
| Registry indices (vertex, fragment) | stencil `(3, 0x41)`, lighting `(0x12, 0x44)`, downsample `(0xE, 0xE)`, quincunx `(0xC, 0x3C)`, fog `0xD`; `3`, `4` | stencil `(3, 0x48)`, lighting `(0x13, 0x4B)`, downsample and fog the same, quincunx `(0xC, 0x43)` | lift: the argument at each getter call in the producer twins; the getters' last valid index grew (vertex `0x12` → `0x13`, fragment `0x45` → `0x4C`), with the same 12- and 16-byte entries |

Not covered here: the program object formats (the getters and entry strides are unchanged, but
the vertex and fragment object headers were not re-derived), and the producers' behaviour on 2.12
("Behaviour specifications on 2.12"). Spec differences are listed in each specification's status
([material-producers.md](behavior/material-producers.md#per-target-layouts),
[main-fog-values.md](behavior/main-fog-values.md#camera)).

## Surface identities

An owned Main packet draws into the game's real Main colour and depth targets and samples real
render targets. It never creates one: each is an existing runtime allocation, found by its
*surface key* and imported. `crates/mag-render-adapter-scene/src/v212_main_targets.rs`
(`V212Surfaces`, the window's `MainTargets`) forms the keys and binds the targets;
`src/render_adapter/mag_render_main_targets.cpp` resolves a key on the host. Identities and
interface facts only.

### The surface key

| Fact | Evidence |
|---|---|
| A surface key names one plane: colour or depth, its RSX location (0 local, 1 main), offset, pitch, guest format code and physical size (the record's size times its sample grid), and for colour the sample grid (`x \| y << 8`) | the pinned runtime's explicit image lookup (`rsx_draw_engine_native_image` in `libs/video/rsx_native_handoff.h`) takes exactly these fields and matches only an existing allocation with all of them, never the current target and never a created one; 0 means none or more than one |
| The runtime keeps a colour allocation per (location, offset), with its pitch, sample grid, size and backend format | the runtime's surface table; the lookup compares each field. A colour allocation's size is the clip the guest set, times the grid |
| The runtime keeps a depth allocation per (location, offset), with the pitch and depth format of its last write, sized to cover its canvas | the runtime's depth table; a new depth allocation is the larger of the clip and the canvas, and it grows, never shrinks. So a depth key is looked up at the record's physical size and then at that size grown to the canvas (`rsx_draw_engine_native_canvas`) |
| A key resolves to a backend handle, which `borrow_image` borrows | `rsx_vulkan_backend_borrow_image` (Windows runs 2.12 on Vulkan) takes the handle and accepts only colour and depth targets with one mip, one layer and one sample, in RGBA8, BGRA8, RGBA16F, RGBA32F, R32F, D32F, D24S8 or D32S8. The runtime's texture cache cannot be borrowed |
| Guest colour formats map to host formats: 8 (A8R8G8B8) to RGBA8 (packet format 1), 11 to RGBA16F (11), 12 to RGBA32F (12), 13 to R32F (13) | the runtime's surface format rule. The packet image takes the borrowed format and must equal this mapping |
| A depth plane's host format is the device's one depth format (D32S8 when supported, else D24S8, else D32F) | the Vulkan backend picks it once per device. The packet's depth image takes the borrowed format. A Z24S8 record needs a stencil plane, so D32F declines it |
| The packet image of an import must have the host image's format and size | the native scene validator compares them at the commit |
| Planes count as initialized only when fully cleared since the allocation was made | the runtime's `queued_clear_planes` (colour 1, depth 2, stencil 4), which the owner's plane check and the commit read |

**Resolution.** Under the consumer lease, the host looks the key up, borrows the handle under the
worker owner's host lifetime, and looks the key up again. It refuses unless the second lookup
names the same handle and the borrowed image has the allocation's size. The lease makes the three
one step where the runtime's lease is active; the second lookup covers runtimes where it is a
no-op. The answer is the handle, the host format and size, the cleared planes and the borrowed
generation. The window asks once per key and update.

**Reservation.** Each import names its packet image, the planes the packet loads or samples
through it (`required_planes`), an opaque source key (a digest of the surface key) and the
handle. The owner borrows the handle again at the reservation and refuses it if its generation
differs from the one the window resolved, so the position never binds another allocation. The
commit validates the generation and the planes once more.

### The 2.12 surface table

| Fact | 2.12 | Evidence |
|---|---|---|
| Surface record table | renderer `+0x2C10`, eight 84-byte records, role `r` and index `i` at `0xA8·r + 0x54·i` (v1.0's) | lift: the surface-set function `0x001AED48` is called with renderer `+0x2C10 + 0xA8·role + 0x54·index` from `0x001AEE6C` (call returning to `0x001AEF20`) and `0x001B2374` (returning to `0x001B2550`). The 2.12 producer layout in review (#523) also finds the renderer offsets unchanged |
| Record fields | v1.0's (`main-producer-inputs.md`, "Surface record") | lift: the surface-set function reads the clip words' width and height (`+0x04`, `+0x08`) and the anti-aliasing field of the format word (`+0x0C` bits 12 to 15), then hands the record to the GCM surface writer `0x0077CA68` (through the stub `0x00B7FAD4`), which reads every word from `+0x04` to `+0x50` into one block of surface methods |
| Current surface and index | the record at renderer `+0x2FB8`, its index at `+0x2FB0` (−1 when set without one), its role at `+0x2FB4` | lift: the surface-set function stores the record at `+0x2FB8` and −1 at `+0x2FB0`; the table callers then store the index and role. At the flush submission the flush chunk `0x001AC8C4` reads the current record (getter `0x001AE3DC`) and its anti-aliasing mode, and tests the current index against −1 |

`V212Surfaces::retail_v212` takes the table offset as an explicit input
(`RETAIL_V212_SURFACE_TABLE`), and `bind` checks that every table record the producer inputs read
is at `renderer + 0x2C10 + 84·position`. A table anywhere else declines (`TableLocation`).

### Main's targets

- **Selection.** The packet builder's Main target is `select(k, 1)` over the table
  (`main-producer-inputs.md`, "Surface selection"). The targets bind it only if it is a record of
  the table. Its colour plane is colour A of the record (offset `+0x20`, pitch `+0x10`, DMA
  `+0x30`, format bits 0 to 4 of `+0x0C`); its depth plane is the record's depth (offset `+0x40`,
  pitch `+0x44`, DMA `+0x48`, format bits 5 to 7). DMA `0xFEED0000` is local memory (key
  location 0) and `0xFEED0001` main memory (1). The target index `k` is a window input
  (`V212FrameInputs::target_index`): 0, which the Main phase sets just before it generates the
  banks ("Main's invocation values").
- **Binding.** Main's record must bind completely: its colour, and its depth (with stencil for
  Z24S8) when the record has one. Every other table record is bound when all its planes resolve,
  and left unbound, by name, otherwise; a producer that needs an unbound record then declines in
  the builder. The downsample record at renderer `+0x2BAC`, outside the table, is bound depth-only
  (no colour) when its depth plane resolves by its depth key; the downsample producer needs it
  ([behavior/main-downsample.md](behavior/main-downsample.md), "Retail 2.12"). Every attachment
  loads (`LoadOp::Load`). A binding's depth and stencil count as
  initialized when the allocation's planes were cleared. One packet image stands for one key,
  however many records share it. The colour image is the packet's output image.
- **Imports.** Every bound image is imported. Its required planes are the planes a pass loads
  (colour, depth, stencil) or a draw samples. If one of them has not been cleared since the
  allocation was made, the window declines (`Imports`, surface reason `Uninitialised`) rather than
  have the reservation refuse it.

### Producer depth planes

A producer texture classified as depth ([behavior/main-producer-inputs.md](behavior/main-producer-inputs.md),
"Producer texture bindings") is sampled through a colour image derived from a depth plane. When no
bound record owns the plane (the shadow map lighting's unit 1 names, at `PARAMS+0x1530`, or the
downsample depth record at renderer `+0x2BAC`, neither in the surface table), the targets import it
by its own depth key (`V212Surfaces::depth_plane_key`): kind depth, the descriptor's location,
offset and pitch, guest format 2 (Z24S8) and the descriptor's size. The host resolves it as any
depth key, at that size and then at that size grown to the canvas. The allocation must be a depth
image at least that large; one key gives one packet image per window. A depth-colour step that
reads an import requires its depth plane, so the window declines `Imports` (`Uninitialised`) when
that plane has not been cleared since its allocation. Refusals are the surface reasons below,
counted in `[mag-render-main-surfaces]`.

### Textures

- **Render-target textures** import. A descriptor that names a render target of the table, by
  the colour association of `main-producer-inputs.md` ("Descriptor-to-surface association") over
  the table's records, imports that record's colour plane through the same key: the attachment's
  own image when the same plane is bound. Formats `0x85`, `0x9A`, `0x9B` and `0x9C`, one 2D mip.
- **Asset textures** do not import: the runtime keeps them in its texture cache, which has no
  borrow (`NotARenderTarget` for the bare targets). Depth descriptors never reach the lookup (the
  builder classifies them first). The window's targets are wrapped in the upload
  (`v212_texture_upload`, "Guest texture upload" in
  [render-frontend.md](../render-frontend.md#guest-texture-upload-lab-only)): they keep this
  import for render targets and upload asset textures ("Asset textures").
- **Item texture sources** are read by [material-textures.md](behavior/material-textures.md).

### Asset textures

The packet arm's window uploads every texture that does not name a render target
([texture-upload.md](behavior/texture-upload.md); the recordings put every 2.12 Main texture in
RSX local memory, [material-textures.md](behavior/material-textures.md), "Observed descriptor
distributions"):

- **The address map.** Input version 3 of `mag_render_adapter_v212_main_prepare_with_surfaces`
  carries local memory's guest address and size and a table of the 4,096 I/O pages' guest
  addresses (`IO_PAGE_UNMAPPED` for a page with none). The host fills it at every preparation
  from the runtime's located-range accessor (`cellGcmNativeReadLocatedRange`): the guest address
  of local offset 0, the longest local prefix it serves (found by bisection; it is bounded by the
  configuration's local size and by the guest), and each I/O page's address. That is the mapping
  the runtime's own located texture reads use, and the same values the guest's
  `cellGcmGetConfiguration` reports for local memory. Without a local mapping every local texture
  declines `unreadable`; without an I/O table every main-memory one does.
- **The source bytes** are read through the host's guest reader during the preparation, while
  the submission is held, not through the window's held copy: the copy's byte budget is sized
  for the cohort and setup sources, and the upload cache keeps its own owned copy of each span
  (and the decoded image) anyway. Each read is counted as a snapshot read: nothing vouches for a
  texture's bytes between windows yet. A span that overlaps a render target's memory without
  naming it declines (`aliases-render-target`).
- **The cache** lives with the window's program compiler and deformation store, bounded by the
  upload's default limits (2,048 entries, 256 MiB, 64 MiB per texture). It is dropped when the
  VM changes, when a preparation panics, and when the session latches
  (`mag_render_adapter_v212_main_reset_textures`). Native residency keys stay off, so every
  packet carries its images' bytes. The packet build allows 256 MiB per scene. This
  experimental ceiling covers geometry, uniforms, imports, texture storage and uploads,
  subject to the worker's separate copy and scene checks. The empty owner and the held
  guest copy retain their independent 32 MiB limits.
- **In the packet** uploaded images are owned images with their texels. They are not imports:
  the reservation and the commit see only the render-target imports and their generations.

### Declines

`SurfaceDeclineReason` codes, from 1: `NoResolver`, `TableLocation`, `MainOutsideTable`, `Origin`
(a nonzero x or y origin), `ColourFormat`, `DepthFormat`, `AntiAliasing`, `Location` (a DMA that is
neither local nor main), `Size`, `InvalidKey`, `Absent` (no allocation, or more than one),
`Unborrowable`, `Busy`, `Changed` (the allocation changed while it was resolved), `Failed`,
`FormatMismatch`, `NoStencil`, `SizeMismatch`, `Uninitialised`, `Association` (a texture's colour
association failed), `NotARenderTarget` (21). In the window, a Main decline is `Packet` with the
builder's `Target`; a texture's is the builder's `TextureImageUnavailable` once a draw samples it;
`Uninitialised` is `Imports`. Every decline is counted by reason (`[mag-render-main-surfaces]`).

### Assumptions a PC run could overturn

1. **The 2.12 table and records are v1.0's.** Static evidence only. Overturned: `TableLocation`,
   or keys that never resolve (`Absent`) while the game renders normally.
2. **Main's colour allocation has exactly the record's physical size.** The runtime reuses a
   larger allocation with the same pitch and grid, so a Main target first bound at a larger clip
   has no exact key. Overturned: Main's colour declines `Absent` (`Packet`/`Target`).
3. **Main's depth allocation has the record's size or its canvas-covering size.** A depth
   allocation that grew past both has no key the host tries. Overturned: Main's depth declines
   `Absent`.
4. **A8R8G8B8 targets are the only 8-bit-per-channel targets at their storage.** The runtime keeps
   every non-float guest colour format as RGBA8, so a format-8 key also matches a target the guest
   set with another 32-bit format at the same storage; two such allocations decline as `Absent`.
5. **Main's planes are fully cleared at least once after allocation.** The runtime counts only
   full clears as initialization. Overturned: every window that reaches its targets declines with
   `Uninitialised`, and the import contract needs another initialization witness.
6. **Resolution at the submission is cheap.** About six lookups and borrows per update, on the
   PPU thread, each under the consumer lease. Overturned: arm C slower than arm B once windows
   reach their targets.
7. **An allocation keeps its generation from the submission to its arrival.** One recreated in
   between fails the commit as stale, and the position is declined as an empty Main.
8. **Resolving from the PPU thread is safe.** The lookup and the borrow each take the runtime's
   owner gate. Overturned: `Busy` or `Changed` declines in steady state.

## Next steps

1. **Lab run.** Done for the job types, the join dependency, the Regular barrier's identity, the
   root frame and the marker register ("Seam trace results"). A second run with the refined trace,
   armed in-world, settles the corner block and the candidate seams.
2. **Rust layout table.** Done for the producer inputs (`producers::RETAIL_V1` and `RETAIL_V212`).
   The adapter crates' other TOC displacements and runtime-object offsets still need one.
3. **Game-run qualification on Windows.** Run the observer stages to confirm the candidate seams, the
   job-type records and the corner block.
4. **Re-verification.** Re-verify the specifications from the recordings.
5. **The planner's pass record on 2.12.** Done: `pass_layout::RETAIL_V212` ("The pass record").
6. **End-of-Main banks.** Done: the 2.12 terminal writes Main's closing state with the restore
   and end-of-Main banks in the recorded order, and the owned path passes them. Still open: a PC
   run of items 18–21 ("Assumptions a PC run could overturn"), and drawing the auxiliary records.
7. **Main's invocation values.** Done: the window reads the producer-generation flag from the
   renderer, takes the colour-target selector from the prediction and uses target index 0 ("Main's
   invocation values"). Still open: a PC run of items 23–26.
8. **The remaining producers.** A depth-derived colour image and a colour snapshot as packet
   steps are done ([behavior/depth-as-colour.md](behavior/depth-as-colour.md),
   [behavior/colour-snapshot.md](behavior/colour-snapshot.md), packet ABI5), and the 2.12 window
   runs lighting and fog, fog with its rows from the group-13 bank ("Lighting on 2.12", "Fog on
   2.12"), and the group-15 producers ("Group 15 on 2.12"). Still open: a PC run of items 27–38.

### Main packet admission on Vulkan

The [handoff contract](behavior/main-packet-v212.md) applies only to the retail 2.12
experiment. The planner now numbers identical programs and pipelines once and packs
immutable buffer uploads into an aligned arena before checking imports. A packing
failure reports window 32, packet 30. Distinct table entries still have hard limits.

With Main submission PACKET enabled on Vulkan, CMake selects the adapter link's
`v212-vulkan` feature and passes its glslang package to the existing compiler build.
This needs the glslang development package including SPIRV and default resource limits.
Preparation lowers the unique HLSL stages to SPIR-V and checks reflection before
reservation. A compiler or interface failure reports window 32, packet 27. The CPU
compiler cache is bounded to 512 entries and 64 MiB of retained payload. A prepared
handle does not establish device acceptance. Cold compilation is on the held thread.
Measure its cost separately from steady state before moving work earlier.

### C9 cost and completion counters

Each bounded packet report now includes a `[mag-render-main-cost]` line. The
`prepare_us`, `reserve_us` and `commit_us` triples give cumulative call count, total
microseconds and maximum microseconds including refusals. Prepare times the Rust
preparation call after sort confirmation and address mapping. Reserve includes image
borrows. Commit times the synchronous handle call on arrival, including the worker
round trip. Compare deltas of totals and counts across the same interval. The maxima
are process high-water marks. The most recent preparation supplies `copy_bytes`
(held guest reads only), `draws` and `imports`. The most recent commit supplies the
native `commit_detail`. These last values can belong to different windows.

`receipts`, `gpu_ok`, `gpu_failed`, `empty`, `unmatched` and `dropped` come from the
owner. Empty counts declined native positions including definite post-admission
rejection. A locally resolved empty Main never took a position and appears under
`local` on the submission line. Dropped counts eviction from the bounded completion
history. The cumulative counters survive eviction. Receipts can lag the submission
report and give no presentation identity. Compare against new pictures and check
the actual view separately.
