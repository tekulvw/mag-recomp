# Waiting for Main after a reset

Retail 2.12 can freeze when the main thread frees the previous frame's AnimPostProcess
records. It asks once whether Main is done. When the answer is no, the free waits for
each recorded end count. Main may already have reset the list at the end of the previous
frame. It cannot reach those counts again while the only thread that submits work is waiting.

A policy module can have finished while its worker still counts as busy. Trace output on
that worker can prolong the interval. Even with a separate trace writer, host scheduling
could delay the worker. How often that happens without tracing is unknown.

## What the hook does

At the one call at `0x0053D108`, main owns both submission and reset. A used record of
this job and list whose end is above submitted therefore predates a reset. The reset
itself does not guarantee completion. A worker can still be writing results.

1. Check main's thread ID and arguments, the job's own list, the memory ranges and
   alignment, and a workload number in 0 through 15. Leave unexpected calls alone.
2. If there are old records, wait in 10 µs guest sleeps for taken and all six lanes to
   reach submitted, then zero requests and zero busy workers. Recheck submitted after
   reading the workload. A changed count invalidates the sample.
3. Recheck record ownership and clear only old end counts. Zero means there is nothing
   left to wait for. Even if the workload becomes busy again before the free asks its
   question, it cannot wait for a count from the previous frame. The original free
   always runs and owns record reclamation.

The runtime must publish busy before consuming the last request and publish completion
after the module's stores. Keep the companion scheduler change with this hook. A lost
entry that nobody had taken before reset cannot be recovered. Other frees are outside
this change. The hook waits indefinitely for a genuinely busy list.

## Build and comparison

`tools/anim_post_list_wait_hooks.py` pins the 2.12 engine, lifter, function body and
call. The lift records `anim_post_list_wait_hooks` independently of the
[frame-end free](frame-end-job-free.md). A finished lift must reproduce the exact
lines. Any render stage claiming this function requires fresh review. Regenerate the
2.12 lift to include the hook. v1.0 has no verified pool or field layout and gets no hook.

Only `MAG_ANIM_POST_LIST_WAIT=0` restores the original behaviour. The installed game
filters inherited `MAG_` variables. Use a direct engine launch for lab comparisons.
The first wait logs immediately. A continuing wait reports the list state once after
one second. Active minutes and normal exit report the count, total and longest wait.
There is no routine log for an idle session. Invalid inputs produce a warning.

Use synthetic tests in `tests/test_anim_post_list_wait.py` before a lab run. With the
separate lab patch, confirm Main's workload number first. For workload 1, alternate
the switch off and on in the same binary without tracing under
`PS3RECOMP_SPURS_RETURN_DELAY=1:30000:50`. Expect a permanent stop with the original
call and waits around 30 ms or less with the hook. If the original keeps running,
revisit the diagnosis before shipping. Then remove the delay and trace once with
the hook off. These are acceptance criteria, not results.
