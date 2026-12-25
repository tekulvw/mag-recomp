# Retail 2.12 retained world · nine launches per PC

Measure Windows and Linux separately. For existing logs from mag-recomp
`4ccb596c` and runtime `964891be`, keep the recorded binary and receipts.
Run the corrected Python tools together and record their revision separately.
For fresh builds, pin the exact runtime SHA via the [reviewed 2.12 route](../v212-reviewed-runtime.md)
and [workspace overlay](../../BUILDING.md#extending-a-build). Refresh matching
preparations and receipts. Use the [ordinary 2.12 build](../retail-v2.12-branch.md#experimental-native-preparation)
with Release, `PS3RECOMP_RSX_VULKAN=ON`, native WWS, `MAG_V212_RENDER_ADAPTER_LAB=OFF`
and `MAG_RENDER_FRONTEND_RUST=OFF`. Verify five `v212-world-cost-*` engine inputs.
Keep original jobs, settings, caps and controls. Disable other diagnostics.

## Start through the normal launcher

Use the lab's engine-only environment setup. Set the variables **inside the
engine process before its own code runs**, including static initialization.
Keep the launcher itself free of these switches. Direct engine startup on
Linux works only offline. Use fresh processes, the same dense map, view,
bots and warm caches. Save complete engine stderr as `runs/NAME.log`
relative to a known working directory. Unset unused switches.

* **O** has all MAG world switches unset.
* **B** uses `MAG_WORLD_COST=1`.
* **W** adds `MAG_WORLD_SKIP=world` and `MAG_WORLD_ARM=runs/NAME.arm`.
  File absent at launch. Create it empty after warm-up. Check
  `[rsx pass] ARMED` with mask 62. **Invalid picture until exit.**
  END skips preparation while state, fences and queries continue. Type-1
  reports still publish 0xffff. Real occlusion results, changed query
  populations, readback feedback or scene drift invalidate the comparison.

1. **Smoke B first, without tracing.** Enter the match and stay at a
   fixed view for at least five complete 128-flip reports after loading
   and any `RECOVERED` line. Run the first command in the match. It checks
   the latest 512 completed flips. For a saved log ending in menus append
   two actual steady report flips. Require `usable=true`, all five rates
   under `runs_per_picture` within the limits below and stable loss count.
   Return the JSON even on failure. Compare `progress_markers` with
   `peak_pending` and inspect each [loss reason](retained-pass-recovery.md).
2. Run **O B0**, then **B1 W1 · W2 B2 · B3 W3**. For these eight launches
   set `PS3RECOMP_VK_FPS=1` and `PS3_FTRACE=402:8:runs/NAME.ft` at startup.
   Replace NAME each time. Example in session seconds, ready by 180, warm
   60, arm at 240, settle at least 15, count 270–390, then trace for 8 s.
   Shift 270 and 402 together for load time. Leave a full 128-flip report of slack
   after settling and before tracing. Trace time starts at trace initialization.
   Continue through dump and one further complete report.
3. Check O/B0 with the second command. Analyze the pairs with the third
   at 80, 40 and 160 µs. For existing files supply the counted start time
   (270 here). The tool reads the actual trace window from each file.

```sh
python3 tools/retained_pass_cost.py smoke runs/smoke.log
python3 tools/retained_world_cost.py --control 270 runs/O.log runs/B0.log
python3 tools/retained_world_cost.py --control 270 runs/O.log runs/B0.log --base runs/B1.ft runs/B2.ft runs/B3.ft --world runs/W1.ft runs/W2.ft runs/W3.ft --link-us 80 > runs/result80.json
```

A recovered load before measurement is fine. `bad=1` marks the preceding
128 flips as unusable. Require `sync=1` at both boundaries and no loss
in either bracketed window. A nonzero `disarmed` means skips stopped for
the process. Relaunch if this affected measurement. Never touch the file
again to try to resume.

## Read the JSON

* `rates` summarizes every launch. `ms` is per **new** picture. For B0, B
  and W divide elapsed pass-report milliseconds by the FIFO flip difference
  bracketing the 120 s window. For O use 1000 divided by the mean Vulkan
  `guest_flips` rate. Require at least 100 s between session markers.
  Presentation counts only give `presented_fps`. The estimated `repeat_share`
  is one minus new FPS divided by presented FPS, floored at zero. This assumes
  no dropped pictures.
* The rate log omits interval lengths. Drop the first crossing sample and
  require ≥90% coverage by complete one-second-or-longer intervals. Reject
  FIFO and request rates differing by more than 2% over the counted window.
  O's margin allows ±0.005 Hz plus the worst weighting shift if all excess
  time belonged to the most extreme rate. Timed pass rows use nanosecond
  differences. If untraced B0 has zero clocks, bracket both endpoints with
  session times and include their full midpoint uncertainty.
* `control.overhead_pct` is 100 × (B0/O − 1). One pair leaves the 1% target
  **unresolved**. For sensitivity, scale each control's time by its mean
  flip rate divided by each quarter's rate. `bound_ms` spans these estimates
  and both means including margins, with a floor of 1% of O. This empirical
  allowance cannot establish a statistical upper bound. B and W share the
  counters. Stress the gate by assigning the whole allowance to either side
  once, lowering the savings floor and CPU cap and raising the stop ceiling.
* `passes.counted` and `passes.trace` bracket each window. Require matched
  clocks, early arming, complete skips and 0.95–1.05 DepthNormal, Shadow0,
  Shadow1 and Main runs per picture. Other is optional. All five rates must
  match B within 0.05. Unassigned sampled ENDs including skipped work in the
  denominator must stay ≤5% and within two percentage points of B. Post and UI
  are target proxies. Inspect reports, jobs and unknowns. Discard abnormal runs.
* `vs_base.world.interval95_ms` bootstraps matched gross FIFO savings and
  blocks of up to 16 pictures. `gate` needs ≥95% modeled routes in every
  capture. Keep the absolute 8 ms target (about 27% at 29.7 ms per new
  picture). **Go to validation** only if `stressed_lower_ms` and
  `stressed_cap_ms` reach it. The lower uses the smaller of trace lower
  and worst counted saving after margins, less the largest paired positive GPU-wait
  and MLAA reductions combined. Explicit Vulkan waits include scene readback.
  FIFO idle and lease/drawable waits are separate. The W5 tail at
  [acquire 0x680](../ps3recomp-flags.md) estimates MLAA exposure. Never add
  the acquire again. These discounts are sensitivity checks.
* The cap sums B vertex, bind and encode over the five world passes
  (one sampled interval per 32). It excludes FIFO, waits and upstream work.
  A low cap alone cannot stop the project. **Stop** only if
  `optimistic_upper_ms` stays below 8 ms even granting W residual flush and
  nonwait main path time, whole unrouted intervals and no replacement cost.
  Use the higher of trace upper and best adjusted counted saving.

Require agreement across tolerances. If unresolved, add W4 B4 and B5 W5,
append files in pair order and rerun, then hold if still unclear. Return
revisions, receipts, settings, timing, anomalies, JSON, logs and traces
privately. Investigate disagreement between PCs before proceeding.
