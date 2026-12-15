# The in-game Main cutover

**Status: proposed design, not built.** This note designs the first in-game cutover of the public
frontend: native rendering of the Main pass in a running game, with the original Main work removed.
It is written from the public behaviour specifications ([../behavior/](../behavior/README.md)), the
design notes in this directory and the public crates. An earlier cutover outside this repository
serves only as a comparison oracle, for output and frame rate on retail v1.0. Nothing here is taken
from its code.

## Goal and first unit

- **Goal.** Each update's Main pass is rendered natively from owned sources. The original Main
  preparation does not run: the Main material flush job, the material and geometry child jobs it
  would create, and the RSX execution of their commands. Every guest-visible obligation of that work
  is kept. One design serves both retail targets through their seam and layout tables
  ([retail-v2.12.md](../retail-v2.12.md)).
- **Platforms.** Windows on retail 2.12 (Vulkan) is a first-class target. macOS (Metal) and Linux
  (Vulkan) run retail v1.0.
- **First unit.** Main alone, in lab builds, to bring the path up.
- **First acceptance unit.** DepthNormal and Main together. Main's group 1 tests depth for equality
  against the depth pre-pass, so the two must take each item's positions from one deformation
  ([behavior-integration.md](../behavior-integration.md#one-deformation-for-main-and-the-depth-pre-pass)).
- **Out of this design.** Shadow, Other, the UI and anything else outside Main stay original. They
  come later, on the same mechanism.

## Per-update flow

```mermaid
sequenceDiagram
    participant P as Game PPU
    participant J as Main job slot (SPU worker)
    participant A as Adapter threads
    participant F as RSX FIFO consumer
    participant N as Native worker / GPU
    P->>J: submit Main flush job (unchanged)
    Note over J: payload override, Main job type only
    J->>J: read root input; copy sources; decide own or decline
    alt owned
        J->>N: reserve position (imports bound)
        J->>A: plan packet from the copy
        J->>J: write terminal segment, publish writer state
        J->>P: finish (job manager hand-back)
        A->>N: prepared packet (validated)
        F->>N: at the terminal header: commit into the reserved position
        N-->>A: receipt (completed / failed)
    else declined
        J->>J: run the lifted original job
    end
```

1. **Own the job, not the PPU.** A payload-override registrant
   ([native-edgegeom.md](../../native-edgegeom.md) is the precedent) is entered for each WWS job
   whose resident module is the target's Main flush module (2.12: `0x01362900`). It returns false,
   having changed nothing, to run the lifted job, and that is the per-update fallback. It returns
   true only after every guest-visible effect, with *finish* called last.
2. **Capture from the job's own input.** When the job is entered, its dependencies have completed:
   the sorts and joins it waits for are done, and the game does not reuse its inputs before the job
   finishes. So the job's root input (family and bucket, enabled-group mask, pass object, semaphore
   offset, writer slot and continuation;
   [material-flush-job-v212.md](../behavior/material-flush-job-v212.md#root-input)) names everything
   to copy, and the copy cannot tear.

   This replaces the PPU-side capture at the submission seam and its wait for the sort jobs. That
   capture needs callee-saved registers at the seam, which are build-specific and not yet qualified
   on 2.12. It also replaces the torn-capture guard and the write watch, both of which existed only
   because the copy raced the game.

   The PPU observers stay for two jobs:
   - **Producer inputs**, from the renderer objects at the producer seam.
   - **Accounting**: obligations recorded before interception ([acceptance.md](../acceptance.md)).
3. **Plan.** Plan from the copy: owned sources go through `scene_plan::traverse`, the glue's
   `PacketAssembler` and `SceneBuilder`, to packet v3, validated by `validate_scene_packet_v3`. The
   behaviour readers take `GuestMemory`. A `GuestMemory` view over the owned copy feeds them, so
   the planner never reads live guest memory.
4. **Own or decline, before any guest write.** The job is owned only if:
   - the copy, the association checks and the plan succeed;
   - the worker reserves a position with the plan's imports;
   - every terminal requirement of the setup record decodes (`OwnedMainFinish::terminal_requirements`).

   Otherwise the job declines, the reservation is abandoned, and the lifted job runs. A decline
   leaves no trace in guest memory.
5. **Keep the obligations.** The job writes Main's terminal segment and publication through
   `TerminalJob` / `TerminalWriter` (`mag-render-adapter-scene`): progress markers with the ring
   generation, the reference publication, the report pair when the gate is set, the terminal render
   state and the continuation. Then come the put word, writer slot, epoch and next-writer record.
   These go through a host `TerminalIo` whose ring arm and publish are the runtime's
   `cellGcm_native_handoff_ring_arm` and `_publish` (both runtime pins provide them). The job creates
   no child jobs: their work is part of the native draw.
6. **Commit at the RSX boundary.** The ring hand-off's consume callback runs on the FIFO consumer
   before the terminal header is decoded. At that point it:
   - reads the inherited register state through the runtime's bounded snapshot
     (`setup::decode_inherited_snapshot`);
   - checks it against what the plan assumed;
   - commits the prepared packet into the reserved position.

   If the packet is not ready, or the state differs, the position is declined. The native worker then
   publishes an empty terminal receipt, the frame shows the last committed Main image
   ([main-early-completion.md](main-early-completion.md#the-torn-re-commit)), and the miss is
   counted. Nothing is replayed after commit.
7. **Complete.** Receipts from the worker are the GPU-completion facts. Guest-visible completion is
   the job's own: the terminal segment's releases, which the RSX consumer performs in order after the
   committed work.

## Timing

The measured lessons ([performance-history.md](performance-history.md)) set the shape:
- keep capture and planning off the FIFO thread;
- do not commit Main late behind its reserved position ([main-state-first.md](main-state-first.md));
- plan in parallel ranges ([main-chunked-planning.md](main-chunked-planning.md)).

**Stage 1: synchronous.** Copy and plan inside the job, then finish.
- The critical path is the job's duration, which the PPU already waits for (on 2.12 the main thread
  polls while the flush jobs run).
- In exchange, the update loses the child jobs, the Edge invocations for Main items and the RSX
  walker's decode and translation of Main's commands.
- Correct by construction.

**Stage 2: finish after the copy.** Copy, reserve and write the terminal, finish, then plan on adapter
threads.
- The copy is complete before *finish*, so it still cannot tear.
- The plan races the FIFO's arrival at the terminal header. The design budget for that is the 2–3 ms
  measured for state-first.
- Chunked planning runs over the copy's ranges.
- A stage-2 arm is compared against stage 1 in the same build before it can become the lab default.

## Interfaces to build

1. **Owned sources as guest memory.** A `GuestMemory` over the job-time copy, plus the per-item
   source lists the planner needs (`material_sources::item_sources`, `geometry_streams`).
2. **Main packet builder** (`mag-render-behavior-glue::main_packet`): an owned guest window and the
   caller's targets in, packet v3 and the final carried state out, or a typed decline.
3. **Host `TerminalIo`** over guest memory, with the runtime's ring hand-off and the reserved
   position's ticket.
4. **Main job override.** Per-target identities: the flush module and entry; the root-input layout
   (2.12 confirmed by job-I/O recordings); the job manager's services, used as native Edge uses them.
5. **Game-side worker owner.** Create the scene worker on the borrowed device
   (`mag_render_frontend_borrow_owner_v2`), reserve and commit, and drain receipts off the FIFO
   thread.
6. **Image imports on Vulkan.** Main draws into the game's Main target and reads the depth pre-pass.
   Imports of original images are connected on Metal. Vulkan is required for Windows 2.12 and is
   checked first.
7. **Removal accounting.** Emit `verify_removal` events: obligations from the PPU observer, outcomes
   from the job override, receipts as GPU completions, counters on the lifted Main job's entries.

## Switches

Every switch is off by default, and with it off the build is unchanged:
- **Build:** `MAG_RENDER_ADAPTER` plus a new `MAG_RENDER_ADAPTER_MAIN_CUTOVER` (needs `COHORT`).
- **Run:** `MAG_RENDER_MAIN_CUTOVER=1`. `MAG_RENDER_MAIN_CUTOVER_STAGE=2` selects the early finish.
- **Retail 2.12:** also needs `MAG_V212_RENDER_ADAPTER_LAB` until its seams are qualified in a game run.

## Correctness and measurement

**Synthetic tests.**
- Packet building from generated owned sources.
- Terminal output on a model ring, at every wrap and generation.
- The override's own and decline decisions, including a decline after a partial copy.
- Commit and decline at the boundary.
- `verify_removal` negatives: an injected original entry, a dropped outcome, a false completion.

**Comparison with the oracle.** On v1.0 the earlier cutover is run only as a black box: frame dumps of
the same scene and frame rates in the same hosted scenario. Differences are investigated from the
specifications, never from its code.

**A/B runs.**
- **Arms:** each round compares the original, stage 1 and stage 2 in one build.
- **Windows 2.12:** Training and 256-bot Domination.
- **macOS v1.0:** the hosted Sabotage scenario.
- **Recorded:** frame rate, p95/p99, MAG CPU, FIFO busy time, the lifted Main job's entries (zero
  when owned), declines by reason, and boundary misses.

## Order of work

1. This design.
2. The Main packet builder from owned sources (pure Rust, synthetic).
3. The host `TerminalIo` and ring hand-off (synthetic ring).
4. The Main job override at stage 1, Main only, in a lab build on each target. Includes the worker
   owner and the boundary commit.
5. Image imports on Vulkan (Windows 2.12).
6. DepthNormal on the same mechanism, sharing deformation. Main and DepthNormal together are the first
   acceptance unit.
7. Stage 2, then chunked planning, each kept only on a measured gain.
8. Removal accounting in lab runs.

Steps 2 and 3 do not depend on the retail target. Step 4 needs the 2.12 root-input layout from the
material flush recordings. On v1.0 the existing specifications give it.

## Risks

- **Retail 2.12 contract.** Main's root input, terminal requirements and ring rules on 2.12 are v1.0
  evidence until the recordings confirm them. Where they differ, the job declines.
- **Inherited state.** Main inherits state from the stream before it. The boundary check declines on
  any difference, and the frame then shows the last image. A high miss rate means the plan needs the
  boundary's answers earlier, which is the state-first lesson.
- **Job duration (stage 1).** If copy and plan exceed what the job and its children cost today, stage 1
  is slower, and stage 2 is required before any gain shows.
- **Vulkan imports.** If a guest image cannot be imported on Vulkan, Windows has no cutover until it
  can. A copy between devices is not an option ([architecture.md](../architecture.md)).
