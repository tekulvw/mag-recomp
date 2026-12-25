# Retained rigid scene

**Step 1 only.** The analyst's first retail 2.12 scene-object specification
is based on code reading. None of its findings have been confirmed in a run.
The [cost experiment](../retained-world-lab.md) must justify step 2 before any
guest observation. `crates/mag-retained-scene` remains a synthetic host model.
Validate read-only alongside original rendering first. One stale read stops
validation.

## Population and lifetime

Each object represents one placement and references a shared definition. Use a host
slot keyed by world incarnation and object address. Mint a nonwrapping
generation on creation, including copies. Capture it at the event source.
The pool can reuse the address **in the same update**, even for the same
kind and definition. Check both as additional evidence. A late destroy can
retire only its original generation. A reset invalidates the world even
without individual removals. Decline on missed events or duplicate live creates.

Separate allocation, membership, visibility and final destruction. Removal
drops a reference and allows reinsertion. Hiding leaves membership intact.
Ordinary membership changes queue during the frozen window. Scan all lists
inside every ready window, starting with the first after loading. Compare
sets of incarnations against effective events. Loading may bypass insertion,
and stored positions go stale. Keep loaded fixed, later fixed, separate and
moving populations distinct. Compare even loaded fixed placements until
their stability is demonstrated. Keep special and unsupported kinds original.

## Capture early in the current update

**Copy at A, when membership freezes, before regular culling.** The likely
valid interval for this picture ends at C, the culling wait return. Updates
can already be writing next picture's placements by Main. Frozen membership
alone guarantees neither a stable pose nor stable resource storage. Moving
and later-fixed bounds are recomputed during culling and are unavailable
as final bounds at A.

* Capture placement, visibility, material replacements and instance lighting
  on the update thread. Recheck the definition and node array each update.
  Fixed poses appear world-relative. Compose hierarchical rotations,
  translations and uniform scales down the tree. Nonpositive accumulated
  scale hides the subtree.
* Assume no dirty marks. Direct stores can bypass setters. Compare owned
  bytes each update, including animated material parameters. The update
  counter labels the snapshot. The skeleton's write tokens and revisions
  protect host publication only. Require proven coherent, live sources
  throughout the copy. Recheck generation and revision before installing.
  Reject races or missed boundaries. Include DMA and alias writers in
  that proof. A host revision cannot protect a concurrent guest read.
* Resource records can outlive their backing. Track separate content
  generations per mesh and texture on arrival, eviction or relocation.
  Require a usable definition (state 2), nodes and resident backing.
  A stale pixel offset can survive eviction. Check the memory reference.
  Copy only while resident. Never follow a saved guest pointer later.
* Workers process immutable host copies. Bound entries, versions and asset
  bytes. Acquire complete groups under a short lock and retain versions
  through readers and eventual GPU completion. The skeleton holds asset
  identities only. On unload, retire matching versions from new reads
  immediately and keep existing leases until completion.

## Rendering contract

A candidate draw key is object incarnation, node and mesh within the current
definition. Items and their transforms are temporary. A reverse link is
unproven. Never resolve duplicates by mesh alone. Keep original culling,
camera masks, light selection and LOD/fade updates, including persistent
state written back by culling. DepthNormal, shadows and Main could share
validated versions with per-view transforms and pass materials.

Validate dependencies, ordering, depth equality, reports and reservations
before publishing anything. Count failures and return the whole group to
its ordered original path, expanding to dependent passes if inseparable.
Never replay after partial publication. All rendering, synchronization and
SPU jobs remain original, including sorting, Edge, binding, flush, Other,
deformation, transparency, post, UI and non-render work.

## Proposed step 2 observations

Private, update-thread only. Include thread ID, update, observation point
and incarnation. Emit identities, generations, hashes and counts only.

1. **L1 · placement timing.** At window opening A, regular return B, culling
   wait return C (mark if absent), object update return D and Main return E,
   record hashes of placements and object flag bytes separately for moving,
   separate moving, unbounded and later-fixed lists. Count changes between
   adjacent observations and placement changes without a setter.
2. **L2 · population.** At A and window close F count every list. Compare
   consecutive A joins and leaves with requested and effective events,
   accounting for queued changes at close. Count creates, destroys and
   reuse ages in updates, including zero. Once per level count by kind
   and definition flags.
3. **L3 · pairing.** For each Main item count candidate objects owning its
   mesh whose computed placement matches its transform, using A and E
   separately. Compare bitwise and within `1e-4`. Tabulate zero, one and
   multiple matches by group and kind. Never log transforms or item data.

## Remaining questions for the analyst, in priority order

1. Prove capture safety, including intervening writers, reset and reuse coverage.
2. Resolve fixed poses, ambiguous item links, attachments and special populations.
3. Establish streaming event coverage, backing reuse delays and safe copy barriers.
4. Identify all culling consumers, ordered effects and safe fallback boundaries.
5. Specify palette writers, joint mapping, pose lifetime and group 7 deformation.
