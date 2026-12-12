# Edge geometry child job on retail 2.12

## Scope

Retail 2.12 ships its own build of the streamed Edge geometry job. This document says what that
build shares with the retail v1.0 job specified in [edge-geometry-job.md](edge-geometry-job.md),
what differs, and the evidence for both. A native implementation written from the v1.0
specification may run 2.12 invocations once the identity below is used. Nothing else in it changes.

The method is the one in [the clean-room method](../../native-graphics-reimplementation-method.md).
The 2.12 module was compared black-box: its original code ran on the SDK interpreter as an oracle,
and only observable results were compared. This document contains no original code, layout or
constant beyond the identities below.

## Identity

| Item | Retail 2.12 | Retail v1.0 (for comparison) |
| --- | --- | --- |
| Engine image | `mage_g`, ELF SHA-256 `705a6ec6a25458b2401b869e75e2904597304e2c06d9534a171a1dcd54aca2b3` | `mage_g` v1.0 |
| Module guest address | `0x013C1880` | `0x01963A00` |
| Module image size | `0x1B1F0` bytes (code and data); 400 bytes of zeroed storage follow it | `0x1B870` bytes |
| Module image SHA-256 | `5c39e019dee40619db9defe7ebf37cd2e5693707a62471d3e0903729c2957e3b` | `e6e888bb338de47fb7508ba8082845044e8cb8c560dd660760649b0d7c9949ce` |
| Load address | local store `0x4000` | local store `0x4000` |
| Job entry | local store `0x15370` | local store `0x15898` |
| Boot listing | `EdgeGeomFull`, GUID `e2b481eac455b592` | `EdgeGeomFull`, another GUID |
| Registered lifted span | `0x11624` bytes from `0x4000` (the code reachable by direct flow, as `tools/v212_spu_prepare.py` registers it) | the streamed-job lift's code span |
| Dispatching policy | the same bytes as v1.0 (SHA-256 `6a3af905…`, `known_policy` in `profiles/retail-v2.12-spu-programs.json`), at `mage_g` `0x014D1680`; payload call `0x325C`, continuation `0x3260` | the same |
| Payload function of the policy lift | SHA-256 `2d16a9b48ede7d772d7a00319bd8950adbbee88bbdecfbbc2cceb21f24360d77` (`tools/payload_override_hooks.py`) | `7bf7133f…` (register-promoted lift) |

Admission check 1 of the v1.0 specification applies with these values. The runtime's residency
record for local store `0x4000` must name the region registered for source `0x013C1880`, its span
must cover the entry, and the dispatcher's resolver must accept the loaded code. The payload target
must be `0x15370`. A build serves exactly one retail target. A v1.0 module or entry is never
admitted by a 2.12 build, and the reverse holds too.

## What is the same

Everything the v1.0 specification states about guest-visible behaviour holds for 2.12 within the
native path's admitted set:

- **Inputs.** The child descriptor, userdata fields, stream slots and their continuations, the
  configuration record, the view record and the output ring record are unchanged.
- **Behaviour.** Sections 1–9 are unchanged: admission, decoding, vertex production with the
  game's wind values, projection, culling, output allocation, output data, hole content, ordering
  and completion.
- **Transfers.** Every transfer is the same and in the same order: the ring line read and its
  unconditional write-back, the data, the one-word read after the data, the label read on a
  refresh, and the hole.
- **Job API.** The job manager is the same program. So the context (`r3` at entry), its
  fields `+0x00` and `+0x20`, the *get buffer*, *release buffer* and *finish* slots, the buffer
  descriptors and the return contract (`r1` and `r80`–`r127` preserved, no return value) are
  unchanged, as is the hook point at the policy's payload call.
- **Edge cases and tolerance.** For admitted invocations, unchanged.

## What differs

1. **Identity**, above.
2. **The module's own internals.** The 2.12 module is a separate build. Its code differs
   throughout, and its private storage sits elsewhere in local store. A native implementation never
   depends on either. The 2.12 build also interprets about 5.7 % fewer SPU instructions for the
   same inputs (12,423 invocations below).
3. **Inputs on which v1.0 stops.** The 2.12 job accepts some inputs on which the v1.0 job stops.
   No v1.0 parent can have sent these, since the job would never have finished.
   - *An empty index list* (`K = 0`). 2.12 writes the specification's empty-draw hole (the four
     invalidate packets, then zeros), makes no allocation and finishes. The native output is the
     same, byte for byte.
   - *Group 6.* 2.12 draws it. For some invocations it first reads a 128-byte line of guest memory
     that is not among the listed inputs. That rule is not specified, so group 6 is refused
     (`kind`), on both targets.
4. **Inputs the native path refuses anyway.** Outside the admitted set the builds differ in
   undefined ways:
   - *Short streams and out-of-range indices* (admission checks 6 and 8). The original reads past
     the listed data into whatever local store holds. That is now the other build's private
     storage, so the output differs. Both are refused (`stream_short`, `index_range`).
   - *Inconsistent inputs.* Examples are listed lengths that overrun the input buffer, or the
     stream set with a tangent (configuration byte 0 `0x84`) outside the ripple. Each build ends in
     its own trap or loop: v1.0 halts where 2.12 stops with a stop code or keeps running. These
     are refused (`inputs`, `configuration`).
5. **Vertex padding.** An output layout's stride can be wider than its declarations need. Then
   the bytes no declaration covers hold build-dependent leftovers, with the declared fields still
   equal, or, with a wide stride, v1.0 halts and 2.12 overruns its output. Every recorded layout is
   tight: its stride is its declarations' extent. Wider strides are refused (`output_format`) on
   both targets.

## Evidence

### Recorded invocations

Every v1.0 job I/O recording of this job (the private set the v1.0 specification was qualified
on) was replayed twice on the SDK interpreter: once with the v1.0 module at `0x4000` and its v1.0
entry, and once with the 2.12 module (and zeroed storage) and the 2.12 entry. Everything else in
the entry state was the recording's own: job manager, inputs and registers. That is 12,423
invocations from Training (standing and on a walk route) and hosted Sabotage (7 sessions),
covering every kind of the v1.0 specification and the Main, shadow-cascade and 160 × 160 views.

- **Transcript.** Both builds reproduced the recorded transcript exactly in all 12,423: every
  transfer, kind, address and size in order, and every written byte, ring line and atomic
  included.
- **Job manager.** Its local store (below `0x4000`, excluding the three payload save slots) ended
  equal.
- **Registers.** In the 3,214 replays that returned to the dispatcher, `r1` and `r80`–`r127` were
  equal. The others ended inside the kernel's workload selection, as the v1.0 oracle's do.

The v1.0 specification's own evidence shows the native implementation conforms to these outputs.
So on these inputs the native path conforms to the 2.12 job as well.

### Mutated inputs

Recordings show only the inputs v1.0 parents produced. To cover inputs outside them, recorded
invocations were mutated at random and both builds run on each mutation, with guest memory served
from a model and every write logged. The mutations covered:

- mode word, flavour, group, instance and blend-shape counts;
- userdata transforms, wind values and the bytes with no verified meaning;
- configuration bytes, counts and output layouts;
- view matrices and viewport;
- positions, including non-finite values, secondary attributes, palettes, influences and instance
  rows;
- index lists (shuffled, degenerate, out of range);
- the ring state, forcing a wrap, a refresh or a full ring, and the label value;
- the hole size and address, and the listed lengths.

Each case was classified by the native implementation's own admission (`Engine::prepare`).

First run: 20,377 cases (497 recorded invocations across every set, each run unmutated and with
40 mutations). Native admission at the time admitted 12,335 of them:

| Kind | Cases |
| --- | --- |
| Skinned | 7,924 |
| Index only | 3,363 |
| Wind | 721 |
| Instanced wind | 327 |

In 12,282 of those, the two builds' write logs were identical: every transfer, byte and exit
state. The other 53 are the differences listed above:

- 42 empty index lists, where v1.0 stops and native equals 2.12 byte for byte;
- 5 with group 6;
- 6 with a configuration or layout no recording has (a tangent stream outside the ripple, or a
  stride wider than its declarations).

The last two groups are refused now. The refusals add nothing that any recording uses: with them,
native admission of all 12,423 recorded invocations is unchanged. Outside admission, the builds
agree except as described under "What differs".

A second run used another seed, with group 6 already refused: 20,377 cases, 12,352 admitted
(7,954 skinned, 3,272 index only, 754 wind, 372 instanced wind). In 12,310 of them the two builds'
logs were identical. The other 42 were:

- 39 empty index lists, where native equals 2.12 byte for byte;
- 3 that the final admission refuses (2 `configuration`, 1 `output_format`).


## Residual risk and acceptance

The 2.12 parent jobs are rebuilt too, so they may send invocations no v1.0 parent sent: new
groups, codecs or layouts. Such an invocation is either inside the admitted set, where the two
builds agree, or refused, and then the 2.12 job runs lifted.

The in-game gates measure this. They are the v1.0 specification's gates, with 2.12 values:

1. **Refusal census.** A Training run and a hosted match with `MAG_NATIVE_EDGEGEOM=1` and
   `MAG_NATIVE_EDGEGEOM_STATS=1`. Refusals stay under 2 % by count, and every reason other than
   `ring_full` is explained. A refusal reason that does not appear on v1.0 is the cue for a 2.12
   job I/O capture of that kind. The capture needs the job I/O recorder, which 2.12 builds do not
   link yet.
2. **Visual parity.** Same scene with the native path on and off: no missing geometry, holes,
   z-fighting or sway difference.
3. **Forced refusal.** One run with `MAG_NATIVE_EDGEGEOM_FORCE_REFUSE=1` plays normally.
4. **Performance.** Same-binary A/B on Windows (`MAG_NATIVE_EDGEGEOM=0` against `1`, interleaved),
   then macOS and Linux.
5. **Robustness.** An hour of hosted play without asserts, halts or a ring stall.

Gates 1 to 4 passed on Windows on 2026-12-11 (0 of 27.7M invocations refused in 256-bot
Domination; visual parity; the forced-refusal run played normally; +3.9% fps in 256-bot
Domination), and the native path is now the 2.12 default where it is linked (see
[native-edgegeom.md](../../native-edgegeom.md), "Retail 2.12 A/B"). macOS and Linux 2.12 A/Bs
and gate 5 remain open; `MAG_NATIVE_EDGEGEOM=0` restores the lifted job.
