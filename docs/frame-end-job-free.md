# Frame-end job free

Both retail engines contain a fault that can freeze them for good when the SPUs take up one
particular job late. It was found as a start-up freeze of the 2.12 engine on Windows. This page
says why it happens, what mag-recomp changes, and how to turn the change off.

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

The first job can be submitted twice in one frame. The engine's update runs the phase that submits
it (2.12: the call returning to `0x0001956C`), and a second path, 2.12's `0x001B7DDC`, runs that phase
again and then goes straight to the one with this call. Only that path submits the job shortly before
the free. v1.0 has the same path, at `0x00D11810`. This is read from the code: nothing calls the path
directly, and the render lab's two traced 2.12 runs never took it. Both submissions go to the same list.

| | Retail v1.0 | Retail 2.12 |
| --- | --- | --- |
| Call | `0x00D11364` | `0x001B79AC` |
| Job (template) | `0x01F6C560` | `0x0176A430` |
| List the call names | `0x01E82EF0` | `0x01768CF0` |
| List the job is in | `0x01E82E00` | `0x01768C00` |

## The change

The call names the job's own list. The game's routine then does what it does everywhere else: it
polls every 10 µs until the job has finished, and frees the record. When the job is already done,
nothing waits. How often it is not done yet, and what the wait then costs a frame, has not been
measured.

- When the job was submitted twice, the routine waits for both and frees both records.

- The wait is on the engine's main thread, and lasts as long as the job still needs. The main
  thread waits for the last job a moment later, and that one needs the first job, so the wait
  only moves forward.
- It adds no way to hang: everything the first job waits for has been submitted or released before
  this call, and a first job that never finished would stop the engine at the later wait anyway.
- Leaving the free to the next frame's correct call would also avoid the fault, but relies on
  that call following on every path. Where it did not, a record would be lost each frame until the
  pool of 1,024 was full. Naming the right list frees the record at the same place as before.

`tools/lift.py` adds the hook (`tools/frame_end_free_hooks.py`) to the engine lift of both
targets: one line before the call and one after it. It is pinned to the engine executable, the
SHA-256 of the whole generated function and the call's return address; any other build is refused.
The lift's provenance records it as `frame_end_free_hooks`. At run time the hook also checks the
call's two arguments and the list recorded for the job, and leaves the call alone if any differs.
Nothing else decides whether it waits; the job's state is only read for the log.

An engine needs a new lift to get it. The installer generates the sources again when its tools
change, so players only update as usual; one generated source file differs.

The hook itself adds no lift stage, but an update that could have reused the sources of an earlier build
now generates them once. Installer logs of earlier builds give the time for all generated
sources: for v1.0 10 min 52 s on a Windows PC and 7 min 57 s on a Mac; for 2.12 about 2 min 30 s on a
Mac. For 2.12 on Windows, and for this update itself, it is not measured.

The render adapter's lab hooks instrument the same function, and wrap this call. Either tool may run
first: each checks its pin with the other's exact lines removed, and both orders give the same text. The
adapter's join observer accepts the job's own list at this call as well as the one the original names.

## Switch and log

`MAG_FRAME_END_JOB_WAIT=0` restores the original call. Unset, or any other value, waits. One
build therefore serves both sides of a comparison.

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

## Evidence

`tests/test_frame_end_free.py` runs the shipped hook against a manufactured job list and record
pool in which the SPU is late: the original call freezes in the first frame, the hooked one does
not and leaves no record behind. It does the same with the job submitted twice. The cause was read from one saved freeze of the 2.12 engine on
Windows. An A/B run in the game, with the pickup delayed on purpose, is still to be done; no
v1.0 run has been made.
