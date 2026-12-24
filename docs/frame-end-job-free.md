# Frame-end job free

The retail 2.12 engine contains a fault that can freeze it for good when the SPUs take up one
particular job late. It was found as a start-up freeze on Windows. This page says why it happens,
what mag-recomp changes, how to turn the change off, and why v1.0 does not have the fault and is
left alone.

## The fault

Each frame the engine submits a job (here: the first job) to its main job list, and later the
frame's last job, which may only run after the first one. Every submitted job has a record in a
pool; the lowest free record is always handed out next.

Just before it submits the last job, the engine frees the first job's record. The routine that
does this waits for the job first, except when the job list the caller names is completely done.
This one call names a different list, which is normally empty, so the check passes at once and the
record is freed without waiting. The last job is then given the same record.

That is harmless once an SPU has read the first job's record. If none has, an SPU later finds the
last job's data in the first job's place, the first job never runs, the last job waits for it,
and the main thread waits for the last job. The engine relies on the SPUs being quick enough. On a
computer, a busy or slowly started worker thread may not be.

A second free at the start of the next frame names the right list for the same job, and every
other call of the routine with a known job names the list that job is in.

| | Retail 2.12 |
| --- | --- |
| Call | `0x001B79AC` |
| Job (template) | `0x0176A430` |
| List the call names | `0x01768CF0` |
| List the job is in | `0x01768C00` |

The first job can be submitted twice in one frame, both times to the same list. This is read from the code:

- The frame end itself submits it again, just before the free, when one of the engine's object lists has
  entries. It then also puts a gate in the list the call names, which only this second submission opens.
  That list is therefore not done, and the original call waits. When the object list is empty, the
  engine does neither, and the free does not wait: the fault.
- A second update path, `0x001B7DDC`, runs the phase that submits the job once more and then goes straight to
  the frame end. Nothing calls it directly, and the render lab's two traced runs never took it.

## Why v1.0 is not affected

v1.0 has the same call (`0x00D11364`), the same free routine and the same wait, but its frame end
prepares the call differently. It always puts the gate in the list the call names (`0x01E82EF0`) and
always submits the first job (`0x01F6C560`) again, last in the main list (`0x01E82E00`). Only that second
submission opens the gate. So the named list cannot be done before the first job has run for the second
time, which is behind its first run, and the original call waits for both. No path in the frame end reaches
the call without this step.

The one condition is a frame time above zero. The main loop keeps it between 0.001 and 0.1 seconds. v1.0's
own second update path (`0x00D11810`) is reached only through a pointer, and its frame time is not
known; that this path does not matter is **inferred**, not proven.

A forced test agrees (lab branch `lab/frame-end-race-v10`, 80fa98a3, Windows, original call). With the SPUs
kept away from the job until the main thread was at this call and for 20 ms longer, all 4,641 frame ends came
with the job still pending. The original call waited each time, 22.110 ms at most, and no record was freed before
an SPU had taken the job up. The engine reached the title and exited normally. The same hold stopped 2.12 at its
first open race.

mag-recomp therefore changes nothing in v1.0: its lift gets no hook and its engine does not link one.

## The change

The call names the job's own list. The game's routine then does what it does everywhere else: it
polls every 10 µs until the job has finished, and frees the record. When the job is already done,
nothing waits. In the lab's plain starts it always was ("Evidence").

- When the job was submitted twice, the routine waits for both and frees both records.
- The wait is on the engine's main thread, and lasts as long as the job still needs. The main
  thread waits for the last job a moment later, and that one needs the first job, so the wait
  only moves forward.
- It adds no way to hang: everything the first job waits for has been submitted or released before
  this call, and a first job that never finished would stop the engine at the later wait anyway.
- Leaving the free to the next frame's correct call would also avoid the fault, but relies on
  that call following on every path. Where it did not, a record would be lost each frame until the
  pool of 1,024 was full. Naming the right list frees the record at the same place as before.

`tools/lift.py` adds the hook (`tools/frame_end_free_hooks.py`) to the 2.12 engine lift:
one line before the call and one after it. It is pinned to the engine executable, the
SHA-256 of the whole generated function and the call's return address; any other build is refused.
The lift's provenance records it as `frame_end_free_hooks`. At run time the hook also checks the
call's two arguments and the list recorded for the job, and leaves the call alone if any differs.
Nothing else decides whether it waits; the job's state is only read for the log.

An engine needs a new lift to get it. The installer generates the sources again when its tools
change, so players only update as usual; one generated source file differs.

The hook itself adds no lift stage, but an update that could have reused the sources of an earlier build
now generates them once. That includes v1.0, although its sources come out the same: the installer's check
covers every file in `tools/`. Installer logs of earlier builds give the time for all generated sources:
for v1.0 10 min 52 s on a Windows PC and 7 min 57 s on a Mac; for 2.12 about 2 min 30 s on a Mac. For 2.12 on
Windows, and for this update itself, it is not measured.

The render adapter's 2.12 lab hooks instrument the same function, and wrap this call. Either tool may run
first: each checks its pin with the other's exact lines removed, and both orders give the same text. The
adapter's join observer accepts the job's own list at this call as well as the one the original names.

## Switch and log

`MAG_FRAME_END_JOB_WAIT=0` restores the original call. Unset, or any other value, waits. One
build therefore serves both sides of a comparison.

This is a switch for testers, not a player setting. **The installed game ignores it**: its supervisor starts the game without
inherited `MAG_` variables, and `tools/boot.py` removes them too. To use it, set the variable and start the engine binary
`MagRecomp` directly with the engine's ELF, as a lab runner does, along with the variables the supervisor would set
([ps3recomp-flags.md](ps3recomp-flags.md)). The start does not print the setting; the lines below do, once a job is pending.

The hook counts the frame ends at which the job, by its last submission, was still pending, and the time spent in the call
for those, whether or not it waits:

```text
[mag frame end] frame end 812 is the first whose job no SPU had taken up; waiting for it
[mag frame end] wait on: job still pending at 3 of 3580 frame ends in 60 s (1 not taken up, 2 running), 0.90 ms in the call, longest 0.61 ms; session: 7 of 9210, 2.10 ms, longest 0.72 ms
```

"Not taken up" is the state that froze the original. The first line appears once. The second covers
one minute, starting at the first pending job after the line before it, and then gives the
session's totals; the last one is written when the engine exits normally. Neither appears in a
session without a pending job, and minutes without one have no line. If the job's record or its list lies
where the engine has no memory, one line says that pending jobs are not counted; the call still waits. The numbers in the example
are made up.

Reading the state cannot crash the game. The hook only reads aligned addresses from `0x00010000` to `0x30000000`, and guest memory up to
`0xE0000000` can be read whether the game has allocated it or not: `src/main.cpp` maps it readable at start on macOS and Linux, and on
Windows reserves it and commits a page at its first access. Unallocated memory reads as zero, and zeroes only affect the log.

## Evidence

**Proven in the game on Windows with retail 2.12, with the race forced open. A forced test on Linux is still to come.**

The cause was first read from one saved freeze of the 2.12 engine on Windows. The lab branch `lab/frame-end-free-proof`
(b47ecdc5) then kept the SPUs away from the first job until the main thread was at this call, and for a set time longer. One
binary, original and fixed call alternated for the 20 ms hold:

| Call | Hold | Starts that stopped for good |
| --- | --- | --- |
| Original | 20 ms | 6 of 6, each at its first open race |
| Original | 50 µs and 500 µs | 10 of 10 |
| Fixed | 20 ms | 0 of 6, in 25,870 open races |

- Every one of the 16 stops had one record freed before an SPU took the job up, and the game's `kKickCacheActive` assertion.
  Two of them went on drawing with the main thread stuck, so this fault does not always show as a still picture.
- With the fixed call no record was freed early. The call waited as long as the hold (longest 22.09 ms).
- In one start with a short hold, the job was taken up 3 µs before the original call returned. That did no harm.

Without a hold, 12 more starts with either call had no open race and no freeze, and spent 0.000 ms in the call. They show that
the change does no harm, not that it helps. Five runs of each in the same mode gave 43.27 (fixed) and 43.51 (original) new
pictures a second, a difference within the spread of single runs. One whole match with the fixed call ran to its end, back
to the menu and to the next deploy map: 90,050 frame ends, no stall.

How often the race opens by itself is not known. On Linux, 2 of 66 plain 2.12 starts without the fix froze, one with that
assertion and one without a message. Neither left a stack, so this fault is likely there but not proven.

`tests/test_frame_end_free.py` runs the shipped hook against a manufactured job list and record pool in which the SPU is
late: the original call freezes in the first frame, the hooked one does not and leaves no record behind. It does the same
with the job submitted twice. `tests/test_lift.py` checks that the v1.0 engine's lift comes out as it did before this change.
