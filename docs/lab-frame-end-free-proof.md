# Lab: proving the frame-end job free fix

Branch `lab/frame-end-free-proof`, never to be merged. It is the fix branch
([frame-end-job-free.md](frame-end-job-free.md)) plus an opt-in delay
(`src/lab_job_pickup_delay.cpp`) that keeps the SPUs from taking up the job in question. One
retail 2.12 Windows binary gives all four arms.

## Build

1. Build the 2.12 engine from this branch in the lab's usual folder, with a **new engine lift**. An older
   lift has no hook, and CMake then warns "This engine lift lacks the frame-end job free hook".
2. Check that the lift's `provenance.json` has `frame_end_free_hooks`.
3. Start the engine directly with the variables below. The packaged supervisor removes inherited
   `MAG_` variables. Use the lab server, never a public one.

## Arms

| Arm | `MAG_FRAME_END_JOB_WAIT` | `MAG_LAB_JOB_PICKUP_DELAY_MS` | Starts | Expected |
| --- | --- | --- | --- | --- |
| A original, delayed | `0` | `20` | 5 | Freezes for good in every start, within seconds of the engine's first frames |
| B fixed, delayed | unset | `20` | 10 | Never freezes, but is slow; "not taken up" keeps rising |
| C fixed | unset | unset | 10 | Never freezes; "not taken up" at or near 0 |
| D original | `0` | unset | 10 | Normally no freeze; one is possible, and is the freeze players saw |

Run them in the order A B C D, then repeat A once at the end. Give each start two minutes from the
engine's first frame. In one start of B and one of C, also play a match to its end and
return to the menu, to cover loading and leaving. Compare the frame rate of C and D in the same
scene; they should be equal.

A freezing 5 of 5 times and B 0 of 10 cannot reasonably be chance (Fisher's exact test, p = 0.0003).
C and D only check for side effects: the natural freeze is too rare for ten starts to say
anything about it.

### Short delays

For a delay below 1 ms, set `MAG_LAB_JOB_PICKUP_DELAY_US` (whole microseconds, 1 to 200000) in place of
`MAG_LAB_JOB_PICKUP_DELAY_MS` (whole milliseconds, 1 to 200): `100` is 0.1 ms, `500` is 0.5 ms. Delays below
5 ms are spun, longer ones sleep and can overshoot. Setting both, or a value that is not a whole number in
range, ends the engine at once with exit code 2 and a `refused` line; such a start does not count.

The log gives the holds, how many lasted the full delay, and the longest one measured. That line can be up to 5
seconds behind, except that a clearly longer hold is logged at once. Judge a short arm by the longest hold too:
one far above the setting means Windows interrupted the spin. If no hold lasted the full delay, the
job was always taken up earlier and the arm did not test the race.

## Is the run valid?

- A and B must log `[mag lab] MAG_LAB_JOB_PICKUP_DELAY_MS=20: installed, delay in effect 20000 us` and
  `[mag lab] SPU held out of the main job list`. C and D must log neither.
- A must log `[mag frame end] frame end N is the first whose job no SPU had taken up;
  MAG_FRAME_END_JOB_WAIT=0: freeing it without waiting`. B logs the same with `waiting for it`.
- If A does not freeze and this line is missing, the delay ended before the frame end. Repeat A and
  B with `50`. If the line is there and A still runs on, **the explanation is wrong or incomplete**: stop
  and report it.
- `unexpected job ... the original call is kept` in any arm means the hook did nothing. Stop.

## Is it this freeze?

By the log: no frame follows the "freeing it without waiting" line, while the window stays open and other
log lines go on. In arms C and D the `[mag frame end]` counts say whether a late pickup came before it.

For certainty, take a dump or samples of one frozen start of A and of every freeze in B, C or D. Keep
them on the PC. This freeze has all of:

1. The guest's main thread is in the per-record wait `func_001A5BA8`, called through
   `func_00B39E98` and `func_001AB8A8` from `func_001B7518`, and stays there.
2. Main job list (`0x01768C00`; its first word is the address L of the list's line): the count of entries taken up (u16 at
   L+0x72) is below the entry count the last job's record waits for (u16 at record+672; the record's
   address is at `0x01769730`+0x94).
3. The last-record fields of the two jobs, at `0x0176A430`+0x94 and `0x01769730`+0x94, are equal.
4. The u32 counter at `0x01768914` is not open: its upper u16 is `0xFFFF`.

A main thread waiting anywhere else, for example with a return address of `0x0053CB98`, is another freeze. Report it
separately; it does not count for or against this fix. Any freeze of this kind in B or C disproves the fix.

## Report

Per arm: starts, freezes, time to freeze, the `[mag frame end]` lines of each start, and the mean
frame rate. Each `wait on`/`wait off` line gives one minute's count, total time and longest time in the
call, then the session's. Quit a start that did not freeze from the game or its window: the last
minute is only logged at a normal exit. From C, also the longest time: it is the most the fix cost a frame.
