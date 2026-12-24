# Lab: proving the frame-end job free fix

Branch `lab/frame-end-free-proof`, never to be merged. It is the fix branch
([frame-end-job-free.md](frame-end-job-free.md)) plus an opt-in delay
(`src/lab_frame_end_race.cpp`) that keeps the SPUs from taking up the job in question. One
retail 2.12 binary gives all arms.

## Build

1. Build the 2.12 engine from this branch in the lab's usual folder, with a **new engine lift**. An older
   lift has no hook, and CMake then warns "This engine lift lacks the frame-end job free hook".
2. Check that the lift's `provenance.json` has `frame_end_free_hooks`.
3. Start the engine directly with the variables below. The packaged supervisor removes inherited
   `MAG_` variables. Use the lab server, never a public one.

## What is held, and why

As far as the code shows, the first job can be pending at the frame-end call only in a frame without a depth flush. In
the others the main thread has already waited for the depth flush, which is behind the first job in the list, so a delayed
pickup slows the frame and opens nothing. Build 5168bbf9 delayed every pickup by a fixed time and
could not tell the two apart; its hook log was also dead on 2.12 (it refused the list's address).

This build (`src/lab_frame_end_race.cpp`, "race build 2") ties the hold to the call instead. SPUs entering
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

## Arms

| Arm | Wait | Hold | Trace | Counted starts | Expected |
| --- | --- | --- | --- | --- | --- |
| A original | `0` | 20 ms | `1` | 6 | every start freezes at its first open race |
| B fixed | unset | 20 ms | `1` | 6 | no freeze; the call blocks about 20 ms at each open race |
| S original | `0` | 50 us, then 500 us | `1` | 5 each | freezes; some may give the kick-slot assertion |
| D original, plain | `0` | unset | unset | as many as possible | how often the race opens by itself |
| C fixed, plain | unset | unset | unset | 5, with a match | no side effects; same frame rate as D |

Alternate A and B. **A start of A, B or S only counts if it has a `RACE OPEN` line**; repeat the others, and
report how many there were. Six freezes of six against none of six is p = 0.001 (Fisher's exact test, one-sided).

If the race does not open in any of the first five starts of A, stop: this build then cannot force it, and only
plain starts are left. With a natural freeze rate of 1 in 15, 44 clean fixed starts in a row are needed for 95%
confidence that the rate went down; with 1 in 30, 89.

## What the log says

- At the start: `frame-end race build 2: MAG_FRAME_END_JOB_WAIT=0 (ORIGINAL call), SPUs held until 20000 us
  after the call, job trace on, PS3RECOMP_SPURS_NATIVE_PM=1`. The last must be `1`, or nothing is held.
- For the first 20 open races of a start, within 50 ms:
  - A: `RACE OPEN at frame end N: first job not taken up (2 of 3); called with list 0x01768CF0, returned after
    0.0.. ms; then taken 2, job not taken up, record FREED UNTAKEN`
  - B: the same up to `called with list 0x01768C00, returned after 20... ms; then taken 3, job done, record freed`.
    This is the proof that the fixed call was made with the right list and waited.
- At once, then every 5 seconds: `frame ends ..., ... called with list 0x01768C00; ...` with the counts of each state,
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

For certainty, take a dump or samples of one frozen start of A and of every freeze in B, C or D. Keep
them on the PC. This freeze has all of:

1. The guest's main thread is in the per-record wait `func_001A5BA8`, called through
   `func_00B39E98` and `func_001AB8A8` from `func_001B7518`, and stays there.
2. Main job list (`0x01768C00`; its first word is the address L of the list's line): the count of entries taken up (u16 at
   L+0x72) is below the entry count the last job's record waits for (u16 at record+672; the record's
   address is at `0x01769730`+0x94).
3. The last-record fields of the two jobs, at `0x0176A430`+0x94 and `0x01769730`+0x94, are equal. They also are in
   healthy frames, so this alone proves nothing.
4. The u32 counter at `0x01768914` is not open: its upper u16 is `0xFFFF`.

A main thread waiting anywhere else, for example with a return address of `0x0053CB98`, is another freeze. Report it
separately; it does not count for or against this fix. Any freeze of this kind in B or C disproves the fix.

## Report

Per start: arm, open races, whether it froze and when, whether it asserted, the longest time in the call, and the ring if there
is one. Quit a start that did not freeze from the game or its window. From C, the longest time in the call is the most the
fix cost a frame.
