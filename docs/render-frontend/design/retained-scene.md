# Retained rigid scene

**Status.** A proposed host contract and an isolated synthetic model in
`crates/mag-retained-scene`. The [cost experiment](../retained-world-lab.md)
comes first. No guest hooks, addresses, renderer integration or claim about
object layout. Wait for a written [behavior specification](../behavior/README.md)
before connecting anything. Validate the mirror read-only alongside original
rendering. One stale read stops the experiment.

## Host contract

* **Identity.** A producer maps the allocation site and instance to an opaque
  slot. Each create mints a fresh nonwrapping generation, including reuse at
  the same address or after world reset. All events carry that identity from
  their source. Never look up the current generation to fill in an old event.
  Duplicate live creates or missing provenance invalidate the affected group.
  Destroy or stream unload removes matching generations atomically from new
  reads. Late events cannot retire replacements.
* **Change detection.** Invalidate before a possible write. A completed write
  advances the revision and leaves the object dirty. Copy a coherent, pinned
  source outside the registry lock, then compare identity, revision and writer
  status under the lock before installing. Incomplete writes stay unreadable.
  A revision check alone cannot make racing guest memory access safe.
  Account for all CPU, DMA and alias writes. Recopy uncertain ranges at a
  proven quiescent boundary or decline. Reuse only a validated immutable copy.
* **Memory and threads.** Producers report events, a mirror worker refreshes
  dirty objects and the render owner acquires a complete group under a short
  lock. Bound live entries, group size and distinct retained versions. Hold
  immutable references through the last reader and eventually through GPU
  completion. Keep mesh, texture and palette storage independently versioned
  with its own byte budget, residency leases and deferred retirement. The
  skeleton stores asset identities only. It cannot authorize a GPU read.
* **Passes and fallback.** Freeze one update after its publication barrier.
  DepthNormal, both shadows and Main can read the same geometry and transform
  versions with per-view visibility and pass-specific materials. Preserve
  order, depth equality and reports. Before any publication, validate the
  entire group, its dependencies, imports, versions, reservations and side
  effects. A gap returns the whole group to its original ordered path.
  Escalate to the whole pass or dependent passes if a group cannot be isolated.
  Never replay after partial submission. Initially all rendering and all SPU
  jobs remain original, including sorting, Edge, material binding and flush,
  queries, ring synchronization, Other, shadows, skinned and transparent work,
  post, UI and every non-render job. No takeover until separately qualified.

## Facts requested from the analyst, in priority order

For each provide 2.12 evidence, scope, exceptions and a **behavioral**
description of the observable interface and ordering. Mark unknowns explicitly.

1. **Creation and identity.** What is one renderable rigid instance versus a
   shared resource, proxy or draw item? Which stable keys, allocation domain,
   spawn/clone events, initial enumeration and publication point identify it?
   How does a held item resolve to that instance and its submeshes?
2. **Destruction and reuse.** Which events mark hide, detach, final removal,
   free, pool recycle and world reset? What token distinguishes a delayed
   event from a new occupant? Which readers can outlive removal, and what
   prevents reclaim during a snapshot?
3. **Streaming.** Which cells or owners create and retire instances, meshes,
   LODs, materials and textures? Give dependency keys, aliases, readiness
   signals, relocation, eviction and reload rules, including shared assets.
4. **Transforms and bounds.** Give the published rigid pose and bounds
   interface, coordinate system, units, matrix convention, hierarchy, scale,
   origin changes, visibility flags and current/previous buffer selection.
   How are rigid, attached and deforming instances distinguished?
5. **Change and synchronization.** List each writer and reader, dirty or
   revision signals, CPU and DMA aliases, update identifier, fences and safe
   copy windows. Which updates can overlap, arrive late or be missed?
6. **Pass membership.** How do views select groups, materials, instances,
   LODs and order? Which reports, query counts, state transitions and later
   consumers require the original work? What is the smallest safe fallback?
7. **Palettes.** Give skeleton and palette identity, joint remap, bind and
   pose conventions, storage version, update and retirement barriers, sharing
   across passes, and exceptional deformation cases. Keep these original
   until separately specified and tested.
