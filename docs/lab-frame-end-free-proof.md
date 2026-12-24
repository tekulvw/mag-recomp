# Lab: proving the frame-end job free fix

Branch `lab/frame-end-race-v10`, never to be merged: `lab/candidate2-2026-12-24` plus one lab file
(`src/lab_frame_end_race.cpp`) that can keep the SPUs from taking up the job in question
([frame-end-job-free.md](frame-end-job-free.md)). It builds for retail v1.0 and 2.12.

**With neither the hold nor the trace set, the lab file is inert**: one line in the log says so, no thread, hook or job
manager change is made, and the build plays as the candidate does. The fix itself stays on.

## Build

1. The usual v1.0 build, with a **new engine lift**; an older one has no hook, and CMake then warns "This engine lift
   lacks the frame-end job free hook". The lift's `provenance.json` must have `frame_end_free_hooks`.
2. Start the engine directly with the variables below. The packaged supervisor removes inherited
   `MAG_` variables. Use the lab server, never a public one.

When a hold or the trace is asked for, the start first compares the loaded engine's functions, the two job modules and
the words that hold the addresses with the retail build they were read from. If one differs, or the native job manager is
off, it ends with exit code 2 and a `refused` line that names the address.

| | v1.0 | 2.12 |
| --- | --- | --- |
| List the first job is in; its first word is the address of its line | `0x01E82E00` | `0x01768C00` |
| List the original call names | `0x01E82EF0` | `0x01768CF0` |
| First job, last job, depth flush | `0x01F6C560`, `0x01F6B930`, `0x01F6BA00` | `0x0176A430`, `0x01769730`, `0x01769800` |
| Kick slots | `0x01F92700` | `0x01687E80` |

## What is held, and why

As far as the code shows, the first job can be pending at the frame-end call only in a frame without a depth flush. In
the others the main thread has already waited for the depth flush, which is behind the first job in the list, so a delayed
pickup slows the frame and opens nothing. v1.0 makes that
wait in every frame, 2.12 only when a flag is set; without a depth flush it ends at once in both.

The hold ("race build 3") is tied to the call. SPUs entering
the main list stay out while the first job is waiting, until the main thread is **at** the call, and
for the set time after its start. A depth flush behind the job, or 100 ms without the call, ends the hold. An SPU
already inside the list is not held. So the race can only be forced in a start that has such a frame;
the log says for each start whether it did.

## Settings

| Variable | Value | Meaning |
| --- | --- | --- |
| `MAG_FRAME_END_JOB_WAIT` | `0`, or unset | the original call, or the fixed one |
| `MAG_LAB_JOB_PICKUP_DELAY_MS` | 1 to 200 | hold until that long after the start of the call |
| `MAG_LAB_JOB_PICKUP_DELAY_US` | 1 to 200000 | the same in microseconds; not both |
| `MAG_LAB_JOB_TRACE` | `1` | also the ring of jobs and kick slots; one host core spins |

A value it cannot use ends the engine at once with exit code 2 and a `refused` line.

## Arms on v1.0

| Arm | Wait | Hold | Trace | Counted starts | If v1.0 has the same fault |
| --- | --- | --- | --- | --- | --- |
| A original | `0` | 20 ms | `1` | 6 | every start freezes at its first open race |
| B fixed | unset | 20 ms | `1` | 6 | no freeze; the call blocks about 20 ms at each open race |
| C fixed, plain | unset | unset | unset | the normal match | inert |

Alternate A and B. **A start of A or B only counts if it has a `RACE OPEN` line**; repeat the others, and
report how many there were. Six freezes of six against none of six is p = 0.001 (Fisher's exact test, one-sided).

- If the race does not open in the first five starts of A, stop and look at how the holds ended. "A depth flush" means the main
  thread waits behind the job before it gets to the call. "The 100 ms limit" means it did not get there in that time, for this
  or another reason. Either way v1.0 has the fault in its code, but this test could not reach it.
- If the race opens in A, the record is `FREED UNTAKEN` and the game runs on, v1.0 does not freeze this way.

## What the log says

- At the start: `frame-end race build 3, retail v1.0: MAG_FRAME_END_JOB_WAIT=0 (ORIGINAL call), SPUs held until
  20000 us after the call, job trace on, PS3RECOMP_SPURS_NATIVE_PM=1; engine checked`. An inert start ends the line with
  `NO hold, NO job trace: inert, nothing installed`.
- Once: `the first job's list 0x01E82E00 has its line at 0x...`. Report this address; it is not known yet for v1.0.
- For the first 20 open races of a start, within 50 ms:
  - A: `RACE OPEN at frame end N: first job not taken up (2 of 3); called with list 0x01E82EF0, returned after
    0.0.. ms; then taken 2, job not taken up, record FREED UNTAKEN`
  - B: the same up to `called with list 0x01E82E00, returned after 20... ms; then taken 3, job done, record freed`.
    This is the proof that the fixed call was made with the right list and waited.
- At once, then every 5 seconds: `frame ends ..., ... called with list 0x01E82E00; ...` with the counts of each state,
  the calls with the job pending, their total and longest time, and the records freed untaken; and how the holds ended.
  A killed start loses at most the last 5 seconds of counts and 50 ms of open races.
- If A has an open race and runs on, **the explanation is wrong or incomplete**: stop and report it. The same if B freezes.

## The ring

With the trace on, the last 400 records are written between `RING (` and `RING END`, at most twice for each reason:
a flush job started with a slot that is not active, a flush job used its mailbox (its assertions do), or no
frame end for 10 seconds. Read the kick-slot assertion like this:

| What the ring shows | Meaning |
| --- | --- |
| The flush job starts at the first job's list position (2 so far), right after a call that freed the record untaken, slot not active | too early: the race of this page. Its record's own position reads 2 while the record is still being filled, and the real one after that |
| Two starts with the same record, slot and cursor | run twice |
| It starts at its own position with an active slot, and the slot changes to unused or a new value before its end | the slot was reset under it |
| It starts at its own position, once, with a slot that was never made active | the main thread submitted it too early |

Slot changes are sampled, not trapped: two changes within about a microsecond can show as one, and who made one follows from
its kind. The main thread makes a slot active or clears it, and the job makes it finished.

## Is it this freeze?

By the log: no frame follows a `FREED UNTAKEN` line, while the window stays open and other log lines go on, and the ring for
"no frame end for 10 s" shows the flush job at the first job's list position.

For certainty, take a dump or samples of one frozen start of A and of every freeze in B or C. Keep them on the PC. The guest's
main thread is then in the per-record wait, called through the free routine and the flush wait from the frame end:

| | v1.0 | 2.12 |
| --- | --- | --- |
| Per-record wait, free routine | `func_0023D7D0`, `func_00DFD2DC` | `func_001A5BA8`, `func_00B39E98` |
| Flush wait, frame end | `func_00CFE5D0`, `func_00D10EB8` | `func_001AB8A8`, `func_001B7518` |

The list's count of entries taken up (u16 at its line +0x72) is below the entry the last job's record waits for (u16 at record+672; the
record's address is at the last job +0x94). A main thread waiting anywhere else is another freeze: report it separately. A
freeze of this kind in B or C disproves the fix.

## Report

Per start: arm, open races, whether it froze and when, whether it asserted, the longest time in the call, and the ring if there
is one. Quit a start that did not freeze from the game or its window. For C, the `[mag frame end]` lines give the longest time in the
call, which is the most the fix cost a frame; without such a line the job was never pending.
