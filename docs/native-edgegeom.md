# Native Edge geometry job

The streamed Edge geometry job turns one mesh partition into an RSX index list, any produced
vertices, and the draw commands in the parent's command hole. `src/native_edgegeom/` reimplements
it natively from
[render-frontend/behavior/edge-geometry-job.md](render-frontend/behavior/edge-geometry-job.md),
under [the clean-room method](native-graphics-reimplementation-method.md).

Retail v1.0 installer builds link and enable the implementation by default on every host; retail 2.12 builds link it and keep it off (see [Retail 2.12](#retail-212)). Manual builds must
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
| `MAG_NATIVE_EDGEGEOM_STATS=1` | Every 5 seconds and at exit, prints the number of invocations, handled and refused, the mean native time per handled invocation, and the counts per kind and reason. |

Example report line: `[native-edgegeom]   kind=index_only handled=48211`.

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
| `ring_full` | The output ring has no room after one refresh of the consumed position |
| `inputs` | The buffers could not be read or staged |

A refusal decided before the job-manager services are called leaves no trace at all. A later
refusal hands the lifted job its exact entry registers and untouched buffers (the ring line and
label word are staged in the invocation's own stack frame), and that job repeats the
buffer-acquisition calls, as the specification's integration contract allows. A private replay
that runs the job manager and the original job from recorded local store confirms that a refusal
at the latest point followed by the lifted job leaves the same job-manager state and transfers as
the lifted job alone.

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
- **Off by default.** `mag_runtime_defaults.h` sets no `MAG_NATIVE_EDGEGEOM` default for 2.12 on
  any host. A 2.12 engine runs the lifted job unless the environment sets `MAG_NATIVE_EDGEGEOM=1`;
  every other variable above works as on v1.0. Under the native SPURS job manager (the Windows and
  Linux default) the job is offered through the native policy modules' payload hook. Elsewhere it
  is offered through the policy lift's seam.
- **A/B.** One binary, `MAG_NATIVE_EDGEGEOM=0` against `MAG_NATIVE_EDGEGEOM=1`, interleaved. Add
  `MAG_NATIVE_EDGEGEOM_STATS=1` to the native arm to log the refusal census. Making it the 2.12
  default waits for that A/B and the gates in the 2.12 document.

## Verification

### Synthetic tests

`tests/test_native_edgegeom.py` builds two fixtures; neither needs game files. CI runs them on
Linux, macOS and Windows.

- The core fixture checks the specification's vectors ET-1 to ET-10 and the vectors of the codec
  and deformation specifications (normals, rebased halves, wave, GZ-1, GZ-3, NI-1, NI-3, SK-1, SK-2,
  SK-7), plus near-plane, continuation-slot, group-11 and refusal cases.
- The shim fixture runs against a stand-in job manager and MFC, built once for each retail target
  (with `MAG_RETAIL_V212` for 2.12). It checks:
  - identity against the runtime's residency records, and that the other retail target's module
    and entry are refused;
  - the service calls and their order, with SPURS policy contexts that are not RUNNING;
  - that refusals leave the entry registers and every buffer byte untouched;
  - the ring retry and refresh;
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

Native work averages 4–5 µs per invocation. Refusals in game are the expected `ring_full`
cases (the ring is momentarily full; the lifted job then waits).

The native path stays opt-in. Making it the default is a separate decision, after the
specification's acceptance gates pass on all three hosts at the current head.
