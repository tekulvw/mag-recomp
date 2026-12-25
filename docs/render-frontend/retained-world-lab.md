# Retail 2.12 retained-world run card

**Question.** Can removing world rendering save at least 8 ms per FIFO picture on
the critical path? This is an intentionally incorrect rendering experiment.
Never use it for play, correctness acceptance or a release.

## Build once per PC

Use the two numbered runtime patches in order on the reviewed 2.12 source
`0a370b67` and the matching mag-recomp series on `fa03ec93`. The relay supplies
the clean runtime commit. A dirty patched tree fails provenance. Use the
[reviewed runtime path](../v212-reviewed-runtime.md) with the new exact
`ps3recomp.runtime-v212.commit` in an isolated [workspace pin overlay](../../BUILDING.md#extending-a-build),
keeping every other role and both v1 lists unchanged. Record the framework digest.
Alternatively use the existing source-bound candidate route with its real reviewed
source PR and manifest. Never bypass validation. Rebuild matching private preparations
and receipts in the lab workspace, including the SPU preparation for its selected pin.

Use the same optimized Vulkan build, original SPU coverage and usual controls
on Linux and Windows. For each of `EBOOT` and `mage_g` use the normal
[2.12 configuration](../retail-v2.12-branch.md#experimental-native-preparation).
Example for a shell with MAG_WORKSPACE exported and paths resolved from that root
(use equivalent Ninja settings with the usual Windows toolchain).

```sh
for image in EBOOT mage_g; do
  out="$MAG_WORKSPACE/build/world-cost/$image"
  cmake -S . -B "$out" -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DMAG_WORKSPACE="$MAG_WORKSPACE" -DMAG_IMAGE="$image" \
    -DMAG_RETAIL_TARGET=retail-v2.12 -DMAG_V212_EXPERIMENTAL_BUILD=ON \
    -DPS3RECOMP_DIR="$MAG_WORKSPACE/local/ps3recomp-runtime-v212" \
    -DRECOMP_DIR="$MAG_WORKSPACE/generated/retail-v2.12/$image" \
    -DMAG_FIRMWARE_DIR="$MAG_WORKSPACE/generated/retail-v2.12/firmware" \
    -DPS3RECOMP_RSX_VULKAN=ON -DMAG_V212_RENDER_ADAPTER_LAB=OFF \
    -DMAG_RENDER_FRONTEND_RUST=OFF
  cmake --build "$out" --parallel 2
done
```

Check that the engine compiled `mag_world_cost.cpp`, the native WWS job manager
is on (default) and the Vulkan register-file draw engine is active. No adapter
lift, job recorder, other ablations, busy profiler, forced SPU skips or pacing
changes. Only the 2.12 engine registers the observer, only on explicit opt-in.
These are MAG lab inputs. No new SDK environment settings are installed.

## Arms and order

Use fresh engine processes and separate files under ignored `runs/`. Set the
environment on the **engine**, avoiding a launcher that writes the same trace.
Unset omitted variables. Only skip arms take `MAG_WORLD_ARM`, a unique writable
local file path **absent at launch**. After HUD, warm-up and camera placement,
create the empty file externally. The next check (every 16 flips) latches the
mask until process exit. Verify `[rsx pass] ARMED` before measuring.

| Arm | MAG_WORLD_COST | MAG_WORLD_SKIP | Active mask | Work removed at END |
|---|---|---|---:|---|
| O / off | unset | unset | — | none |
| B / base | 1 | unset | 0 | none |
| M / main | 1 | main | 32 | Main before its closing reference |
| D / depth-main | 1 | depth-main | 34 | DepthNormal and M |
| W / world | 1 | world | 62 | D, Other when present and both Shadow cascades |

1. Smoke test Training. Then run the decision series in a dense repeatable
   match with identical map, bots, spawn, camera route, warm caches, resolution,
   driver settings and caps. Use scripted inputs or a fixed view that needs no
   visual correction once armed. Keep each scene and host separate.
2. First alternate O/B then B/O in at least three pairs. Require unchanged
   rendering, stable workload and less than 1% time overhead
   (`100 × (B ms / O ms − 1)`) on the untraced repeats. If noisy near the
   limit, repeat. If at or above it, stop and return the data.
3. Collect at least five matched blocks. Rotate `O B M D W` one place left
   each block, reversing even blocks. Warm for 60 s at the scene, arm at the
   same point, settle another 15 s and measure two full minutes without
   tracing. Record guest picture rate, presentation rate and p95 if available.
   Keep the stable first and last 128-flip report boundaries. Use elapsed
   seconds and actual picture counts, never a tick count as a picture count.
4. Repeat the order in separate trace runs with one trace per arm per block.
   Set `PS3_FTRACE=120:8:<unique-path>` at launch, adjusting 120 equally to
   allow for loading and settling measured from engine trace initialization.
   Keep the default thresholds. Wait for the write confirmation and zero drops.
   A single matched set is exploratory. Replay a block if its scene drifted.
   Keep the separate Windows **owned empty Main** experiment paired with its
   own matching base and M controls. Record the different build and owner
   acceptance. Do not mix an unmatched empty trace into a repeated series.

## Reading the measurements

The [2.12 writer specification](behavior/material-flush-job-v212.md) supplies
module identities, group words, cursors and epochs. One-use tags meet the
self-addressed opening release at label 0x480. Consecutive fences after Depth
and optional Other distinguish the shadows. Periodic releases and wrap do
not switch passes. Terminal chunk releases end them. Main's reference ends
its draw gate before the closing reports and banks. No fixed Main slot.
Only **proxies** are available after Main. Single-target offscreen END work
is called post and blended draws into registered display buffers UI. They
can include other composites. Unknown writers, ambiguous targets, setup
outside identified runs and unclassified work remain unassigned.

Every 128 flips stderr prints eight cumulative rows. One pseudo-random
whole interval per 32 is timed. The costs are exclusive consumer wall time.
FIFO includes dispatch, state and residual work inside drains. Vertex includes
layout, fetch, remap and index generation. Bind includes textures and constants.
Encode includes target/pipeline preparation, draw issue, flush and present.
Wait covers explicit idle, lease, drawable and Vulkan fence/device waits.
Outside-drain work is unassigned, with unmatched elapsed time in gap.
Driver stalls without a wait hook remain in their caller. Sampling perturbs
the timed intervals more than the aggregate. Never add these costs to a
critical-path estimate. Runs, eligible ENDs (seen), skips and GET_REPORT
counts are unsampled. The END count includes attempts before rejection.

```sh
python3 tools/retained_pass_cost.py world runs/W1.log 4096 7808
python3 tools/retained_world_cost.py --off runs/O1.ft --base runs/B1.ft \
  --main runs/M1.ft --depth-main runs/D1.ft --world runs/W1.ft
```

Replace example boundaries with actual steady-state rows. Supply all repeated
files after each arm flag in matched order. Add `--empty-main` for paired
Windows files. Repeat with `--link-us 40` and `160` around the default 80.

The walker still decodes every method. The engine gate shares the existing
prepare-ablation boundary, before layout and fetch. The global ablation would
also suppress unrelated draws. Register writes, clears, query brackets, labels,
reports, references, job returns and dependencies run normally. This runtime's
`gcm_report_publish_now` already uses **0xffff** for type 1 and writes completion
last. Depth's per-item values and sort gate therefore retain the same contract.
Completion timing can change. Real sample queries would change visibility
and sort inputs, invalidating this experiment. Missing color/depth, readbacks,
feedback, residency and submission changes can also affect later work.

Reject timeouts, lost sync, resync, unsupported paths, hangs, unexpected masks,
missing or unskipped selected work, changing query or job populations, or
unexplained changes in scene, caps or unassigned share. Compare counts per
picture, especially Depth reports and Main's pair. Return privately the two
source identities, receipts, host/driver/settings, order, scene, arm and trace
times, untraced counts, counter rows, traces, JSON and anomalies. Keep raw
artifacts out of Git.

## Decision

Use `vs_base.world.removable_ms` (mean paired kind-8 interval decrease) and
`interval95_ms`. The bootstrap resamples matched repeats and contiguous
blocks up to 16 pictures within captures. It cannot correct scene bias.
Compare M, D and W directly to B. `drain_ex_wait` measures the drain decrease
excluding acquire overlap. It bounds draw work exposed by the skip, which
still leaves FIFO and producers running. Do not sum arms or count parallel
lanes, the acquire and its producers twice.

`path_ms` follows the observed 0x680 acquire back through candidate W5 job
endpoints and lane continuity to a possible main launch or earlier FIFO.
Timing links are hypotheses. Missing topology stays unassigned.
`plus_flush_and_main` additionally removes all residual identified flush
and main nonwait path time, even unrelated main work. This is an optimistic
sensitivity within the model. Unknown W5 jobs receive no credit.
`main_to_empty` is an independent cross-check on upstream exposure.

* **Go to mirror validation** if the lower end is at least 8 ms with matching
  long-run throughput evidence, or independently verified disjoint upstream
  savings bring that lower end to 8. Budget replacement and synchronization
  costs separately.
* **Stop** if even the credible upper end including removable upstream work
  stays below 8 across tolerances and repeats. Check the optimistic case,
  route coverage and unassigned work first. A small W delta alone cannot
  rule out upstream savings.
* Otherwise hold the decision. Repeat or identify the missing dependency.
  Report each PC separately and investigate disagreement before a shared go.
