# Retail 2.12 pass diagnostics during map load

Use the [run card](retained-world-lab.md) for the smoke check. Save complete
engine stderr privately. The smoke JSON includes every loss and recovery,
the highest number of live tags, and the counts of progress markers inside
tagged runs at three potentially ambiguous positions in the selected window.

## What can lose synchronization

The [writer specification](behavior/material-flush-job-v212.md) establishes
a contiguous run, an opening tag with a two-bit generation, and a terminal
with a no-operation plus a pair of type-1 reports for DepthNormal only.
It gives no guarantee that other progress markers avoid the same offsets.
Synthetic progress releases at +12 and +20 used to abort a Depth run, and
+36 could silently close it. The first populated Depth run is a good place
to look for this failure. The earlier generic loss message cannot identify
its cause.

* `progress12` counts untagged aligned releases inside a run. Only an exact
  producer key can start a tagged pass. `progress20` and `progress36` count
  apparent closes without the appropriate prefix. The consumer checks only
  preceding words of the same mapped line before publishing the release.
  A positive count demonstrates a collision in this run. With no active
  tag, unknown writers remain unassigned.
* Shadow numbering starts at Depth and accepts an optional consecutive
  Other followed by two consecutive shadow slots. Missing or unexpected
  slots go unassigned and are subject to the coverage check. First use,
  repeated job kinds with different keys, and generation 3 wrapping to 0
  are all valid.

Each transition into quarantine logs its first reason. `label` identifies
the tracked semaphore. `io`, `value` and `expected` are hexadecimal.
`pending` counts live tags. `pass` uses 0 for unknown, 1 for DepthNormal,
2 for Other, 3 and 4 for shadows, 5 for Main. `flip` identifies the
affected picture. `losses` is cumulative and `disarmed` is the previous mask.

| Reason | Interpretation |
|---|---|
| `tag-pass`, `tag-alignment`, `tag-fence` | Invalid producer input. The current hook filters these before submission. Check the hook and SDK pairing. |
| `tag-duplicate` | Two pending jobs share a full key. A restarted queue or a missing opening can leave the old key live. |
| `tag-overflow` | A 33rd distinct key arrived. Compare pending count with 32. The expected field shows one queued key. A slow frame alone does not establish overflow. |
| `tag-passed`, `tag-expired` | A pending key fell behind an opening in modular order or survived 32 flip advances. Check abandoned jobs and queue resets. The age limit is a diagnostic safeguard. |
| `release-address` | During a run the observed release did not point to itself. Expected preserves the generation. |
| `overlapping-open`, `terminal-kind`, `open-at-flip` | A second tagged opening arrived before the close, a verified terminal had the wrong shape, or a flip interrupted a run. For overlaps the expected field gives the terminal offset. |
| `drain-owner`, `release-owner`, `flip-owner` | Another thread entered the consumer or a release or flip arrived without ownership. Check consumer scheduling. Ownership is never transferred by the diagnostics. |
| `unmapped-JUMP`, `unmapped-CALL`, `jump-park`, `circling`, `stuck-get`, `no-io-mapping` | The FIFO walker took a recovery path that could omit commands. Compare GET (io) with PUT (expected). A long frame alone does not prove a resync. |

## Recovery contract

A loss blocks new tags and clears the skip mask immediately. At the next
owner flip the consumer drops all pending keys, active identity and shadow
sequence. Timing and event totals stay cumulative. A fresh tagged Main
must reach its reference or terminal in a clean picture before `RECOVERED`.
An unused arm request may then latch. An already consumed request stays
disarmed through recovery.

A report at flip F describes the interval (F−128, F]. `bad` covers the
whole block, including recovery, while `sync` describes its endpoint.
A synchronized endpoint can start a new comparison even when the preceding
block was unusable. Each measured block must be clean, preserve the loss
serial and have the right mask. The scripts reject a loss even if recovery
occurred between reports. Raw counters from a rejected window are diagnostic
only.
