# Retail 2.12 entity pool census (lab only)

The census records which pool slot the 2.12 engine gives each level entity after a map load:
objectives, spawn points, supply points, defensive emplacements, vehicles and the rest. A server
needs those slot numbers because client and server must address the same object by the same
packed ID. The census lets them be rebuilt from observed 2.12 behaviour. It is a lab tool. It is
not built by default, and a build that includes it does nothing unless it is switched on at run
time.

## Behaviour specification

This section is written before the code. The code implements only this section.

### What the engine keeps (observed facts)

- The engine keeps a single entity manager. It is a static object at a fixed guest address. A
  32-bit state word 16 bytes before it reads 2 once the manager is initialised.
- The manager holds a count of entity types and a pointer to an array of per-type pool records.
  Each record is 160 bytes.
- A pool record gives the pool's element stride, its capacity, its own type number, a 1024-bit
  allocation bitmap (32 big-endian words; bit `n % 32` of word `n / 32` marks slot `n`), the
  allocated count and the address of the element storage. Element `n` lives at
  `storage + n * stride`.
- Every element starts with an identity block. It holds the element's packed object ID,
  `type << 24 | 0x800000 | slot`, and the 32-bit name token of the level instance that created it.
  - The token is the authored instance name hash. The engine copies it from the creating
    ObjectCreationInfo's name, which is set by a one-word name setter at 0x25dbd0, into the element
    at +0x14. The creation code is at 0x25ebb0.
  - The identity block holds no other authored name or hash.
- When a creator asks for any slot (low half of the requested ID 0xFFFF), the entity manager's
  create path at 0x25ed84 takes the lowest clear bit of the pool bitmap. It scans words 0..31 and,
  within each word, starts at the least significant bit. A creator that names an explicit slot gets
  that slot.
  - So in a pool whose slots are exactly 0..n-1, allocation order is slot order, as long as nothing
    was freed and re-used during the load.
  - A hole means the order cannot be recovered from one snapshot.

The guest addresses and offsets are in `profiles/retail-v2.12-pool-census.json`, together with
SHA-256 and FNV-1a 64 identities of the code spans that establish them. They are identities, not
original bytes. `tools/v212_pool_census_profile.py` checks the profile against the 2.12 engine ELF
(`705a6ec6…`) when the build is configured, and writes the guard header the observer compiles in.

### Switches

| Switch | Kind | Effect |
|---|---|---|
| `MAG_V212_POOL_CENSUS` | CMake option, default `OFF` | Compiles the observer into a retail 2.12 `mage_g` engine build. It is refused on any other target. With it off, the build and its receipt are unchanged. |
| `MAG_V212_POOL_CENSUS=<dir>` | environment variable | Turns the observer on in such a build. `<dir>` must be an existing directory. Unset or empty means off. |
| `MAG_V212_POOL_CENSUS_RAW_BYTES=<n>` | environment variable, optional | Also records the first `n` bytes of each allocated element as hex (at most its stride), for offline field decoding. `n` must be a multiple of 4 from 32 to 1024. The default is IDs only. |
| `MAG_V212_POOL_CENSUS_RAW_FAMILIES=<list>` | environment variable, optional | Limits raw mode to up to 16 listed family numbers, e.g. `13,9,11,39`. Needs `MAG_V212_POOL_CENSUS_RAW_BYTES`. |
| `MAG_V212_POOL_CENSUS_TIMED_S=<list>` | environment variable, optional | Up to 4 delays of 1–600 s, e.g. `15,60`. After each settled snapshot, the observer also writes a *timed* snapshot at each delay (`offset_ms`), for example to see objective state after mission start. A map unload cancels the pending ones. |
| `MAG_V212_POOL_CENSUS_POLL_MS=<ms>` | environment variable, optional | Poll interval, 50–5000 ms. The default is 500. |

### Start-up

1. When the observer is off, it installs nothing, starts no thread and reads no guest memory.
2. When it is on, it runs after the engine image is loaded. It checks every guard span in guest
   memory against the compiled FNV-1a 64 identity. If any span differs, or `<dir>` is not a
   directory, it prints one `[mag-v212-census] rejected: …` line and the engine exits with status
   89. An explicit request is never silently ignored.
3. Otherwise it prints `[mag-v212-census] enabled …` and starts one host thread.

### Polling and when a snapshot is written

- The thread polls at the configured interval. It never writes guest memory, never calls guest
  code and never blocks a guest thread. Each read goes through an operating-system read that fails
  safely on unmapped or protected memory. A failed read is recorded, not dereferenced.
- **Settle set:** objectives (13), spawn points (39), supply points (45) and defensive
  emplacements (14).
- **Settled snapshot:** each poll computes a digest of the settle set's pool records (count,
  capacity, storage and bitmap). Suppose the manager is ready, at least one objective (13) is
  allocated and the digest is unchanged for 10 consecutive polls. Then one *settled* snapshot is
  written, provided the digest differs from the last written one or the objectives emptied (a map
  unload) since then. Each map load therefore gives one settled snapshot, and reloading the same map
  gives another.
- A pause in loading can still be longer than the window. The normaliser then marks the earlier snapshot
  `superseded` (see "Offline normalisation").
- **Request snapshot:** if a file named `census-request` exists in `<dir>`, the next poll writes a
  *request* snapshot and deletes the file.
- **Timed snapshots:** when `MAG_V212_POOL_CENSUS_TIMED_S` is set, each delay after a settled
  snapshot writes a snapshot with trigger `timed` and `offset_ms`.
- **Cap:** at most 256 snapshots per process.

### Snapshot content

Each snapshot is written to `<dir>/pool-census-NNN.json`. It is written to a temporary name first
and renamed, so a reader never sees a partial file. It never replaces an existing file. It
contains:

- `format` `mag_v212_pool_census`, `schema_version` 1, the image identity, `trigger` (`settled` or
  `request`), `sequence`, `utc` and `uptime_ms`.
- `label`: the first line of `<dir>/census-label.txt` if present. Non-printable characters,
  quotes and backslashes become `_`, and the line is capped at 200 characters. The operator writes
  this file before each join to name the map and row.
- `manager`: its address, the state word, the type count and the record array address.
- `families`: one entry per type, giving type, record address, capacity, stride, allocated count,
  storage address, the allocation bitmap as hex, its population and `rows`. Each row gives `slot`, `object_id` and `token`,
  plus `prefix_hex` only in raw mode. Rows are in slot order.
- `fields` on each row: the decoded IDs and flags for its family. The profile lists each field with
  the 2.12 code span that establishes it. A family whose stride is too small for a field reports an
  error. The fields are:

  | family | field | offset | meaning |
  |---|---|---|---|
  | every | `handle` | +4 | the element's own handle: u16 index, u16 salt. The engine's handle lookup checks the salt at +6, and handle release reads the index at +4. |
  | 13 objective | `state` | +124 | state index 0–13 (the minimap status code switches on it) |
  | 13 objective | `fsp_type` | +180 | forward-spawn type (the forward-spawn toggle reads it) |
  | 13 objective | `owner_team` | +184 | owner team, u16 |
  | 13 objective | `forward_spawn_handle` | +464 | handle of the objective's forward spawn point |
  | 39 spawn point | `active` | +124 | the authored Active flag (u8). The spawn-point initialiser (0x5aa500) copies it from the properties. |
  | 39 spawn point | `team` | +128 | authored team |
  | 39 spawn point | `user_class` | +136 | authored user class |
  | 39 spawn point | `category` | +140 | authored category |
  | 39 spawn point | `fsp_enabled` | +125 | forward-spawn enable byte. It is 0 until an objective's forward-spawn toggle sets it, and is read only for entity-linked types 4–9 that have no linked entity. It is not the authored Active flag. |
  | 39 spawn point | `spawn_type` | +132 | spawn type; types 4–9 are gated by a linked entity |
  | 39 spawn point | `linked_handle` | +144 | handle of that gating vehicle or emplacement |
  | 13, 39, 45 | `position_x/y/z` | +32/+36/+40 | GameObject world position, as float bits. GameObject vslot 19, which these families do not override, returns the vector at +32; vslot 14 stores it there. |

- `trigger_array` and `triggers` on each objective row: the objective's own triggers.
  - Objective triggers (`ClientObjectiveTrigger`) are 224-byte heap objects made by a factory (0xdb478c), not
    pooled entities, so no family lists them.
  - The objective holds them in an array of u32 pointers: begin at +404, end at +408, end of storage at +412.
    - The objective constructor zeroes these words (0x4fde44).
    - The trigger's attach method (vtable slot 4, 0x61c348) passes itself to the append routine (0x4fa658),
      which stores it at the end and returns its index. It is the append routine's only caller.
    - The attach method also stores the objective's ObjectID in the trigger at +172 (0x61c568).
    - Two objective methods read the count as `(end - begin) / 4` (0x4fdfe8 and 0x4fe3f0).
  - The observer reads exactly those entries, at most 64. `trigger_array` gives the array's `offset` and
    `count`. Each entry of `triggers` gives `offset`, `depth` (always 1), `index` and the trigger's own
    `handle`, plus `object_hex` in raw mode for family 13.
  - Every entry must point to an object whose first word is the ClientObjectiveTrigger vtable (0x01567ce8,
    stored by its constructor 0x61a1c8). If one does not, or the array bounds are invalid or unreadable,
    `trigger_array` gives an `error` in place of `count` and `triggers` is empty.
  - Older observers had no `trigger_array`. They listed every trigger pointer found in the element (depth 0) or
    in the 256 bytes behind any element word (depth 1). That read runs past the end of the array, so their
    hits can include another objective's triggers.
- `element_refs` on each turret (21) row: the words within the element's first 512 bytes that point exactly at the
  start of an element slot in any pooled family's storage. Each gives `{offset, family, slot}`. The element
  itself is left out. A turret's parent vehicle or emplacement holds no list of its turrets that this scan
  could read, so it reads the turret's own words.
- `trigger_objects`: every live entry of the global handle table whose object is a trigger, in handle-index
  order.
  - The table's base pointer is the word at 0x1680370 (TOC cell 0x15edf04). Entry *i* is the word at
    `base + 40 + 4i`, read in 4 KiB pieces up to the first unreadable one.
  - Each entry gives the trigger's `handle`, plus its `object_hex` in raw mode. This lists triggers that no
    objective points to.

- The client's character spawn selection (message 0x022B, u16) carries the spawn point's family-39
  pool slot. The sender builds `0x27800000 | slot` from it and checks that the slot is allocated in
  the family-39 bitmap. There is no separate spawn index.
- `errors` at the family and the snapshot level. A family whose record names a different type,
  whose capacity exceeds the bitmap, or whose storage cannot be read keeps its header and an
  error, but no rows. A row whose object ID does not encode its type and slot is kept and marked
  `id_mismatch`. An allocated count that differs from the bitmap population is an error, because
  the read raced an allocation.
- `integrity`: every pool record is read again after the rows. The value is `headers_unchanged`
  if all records still match, else `headers_changed`. The read is a concurrent best effort, not a
  barrier.

Snapshots hold identities and IDs only, unless raw mode is on. They come from running the game,
so they stay in the private run directory and never enter Git (AGENTS.md).

### Offline normalisation

`tools/v212_pool_census.py` reads snapshots and re-checks them:

- the slot, type and ID encoding of every row;
- the bitmap against the rows.

It groups snapshots by label and compares the token-to-slot map of every selected family across
repeated joins. It then writes one `mag_v212_pool_census_bindings` file per label (see the tool's
`--help`). Each file contains:
- per family: its number and known kind, and every `{family, slot, packed_id, token,
  allocation_ordinal}`;
- per family: the allocation-order evidence (`allocation`: rule, `contiguous_from_zero`, and the
  order: `ascending_slot` or `not_derivable_from_one_snapshot`);
- whether all the joins agreed;
- per row: `decoded`, which holds:
  - each `<name>_handle` field resolved to `<name>`: the `{family, slot, token}` of the element whose
    own handle it is (objective `forward_spawn`, spawn point `linked`). It is null for a zero handle
    and `unresolved` when no element, or more than one, holds that handle;
  - the other decoded fields;
  - for objectives, `net_index`: the binder (0x501a88) binds the network object by the entity's own
    ObjectID (vslot 53 returns +0x18), so the network index is the pool slot;
  - `authored_id`, always null: the element keeps no separate authored u16;
  - `handle` `{index, salt}`. The index is a handle-table index, not the pool slot, and it differs
    per process.

  `handle_observations` lists every snapshot's handle. If the snapshots disagree on anything else,
  `decoded` is null and `decoded_observations` lists them.
- `--trigger timed` selects the timed snapshots and writes one document per label and offset
  (`<label>.t<offset_ms>.bindings.json`, with a top-level `offset_ms`), so the 15 s and 60 s snapshots are
  compared only with snapshots taken at the same offset. Timed snapshots taken after a superseded partial
  settle are superseded with it.
- `decoded.position` `[x, y, z]`: the element's world position (the GameObject origin), for families 13, 39
  and 45. Whether an authored box's centre equals this origin is not proven statically.
- `decoded.triggers` on objectives: the trigger name tokens, in the order of the objective's own trigger array.
  - Only depth-1 hits at element offset 404 are used, from index 0. Hits at any other place are ignored.
  - The list ends at the array's count. The count comes from `trigger_array`, or else from the begin and end
    words in the raw element body (`prefix_hex`). With neither, the list ends at the first missing index.
  - `trigger_rule` records the array offset and the bounds used: `observer_count`, `raw_body_count` or
    `first_gap`.
  - Each entry's owner is checked: the trigger's word at +172 must be this objective's ObjectID. An entry that
    names another objective is left out and listed in the row's `trigger_rejected` (`file`, `index`, `owner`,
    `token`).
  - `trigger_rule.owner_check` counts the entries that matched, were rejected, or were `unchecked`. An entry is
    unchecked when the file holds no body for its trigger; it then rests on the array rule alone.
  - If the count includes an entry that was not captured, or the array has an error, `decoded.triggers` is null
    and `triggers_error` says why.

  Snapshots from older observers normalise under the same rule without a new capture.

  The trigger name word's offset is not pinned statically. It is taken from `--trigger-name-offset`, or found
  from the raw trigger bodies as the single offset whose word matches the most trigger tokens in
  `--expected` (the server's `mag_v212_census_expected_tokens` files). `trigger_name` records the offset and
  how it was found. Without it, a non-empty `decoded.triggers` is null and `triggers_error` says why. The search uses each
  expected file's flat `trigger` list and its objectives' `triggers`.
- `supply_placement` on supply-point rows, when the row's map has `supply_placements` in `--expected`: the
  nearest authored placement's token and order, its distance from `decoded.position`, and the runner-up's
  distance.
- `decoded.parent` on turrets: the first `element_refs` entry that points at a ground vehicle, helicopter,
  emplacement or fixed-wing element (families 1, 2, 14 and 37). It gives that element's
  `{offset, family, slot, packed_id, token, source}`, or `allocated: false` if the slot is free. It is null if
  there is no such word. For snapshots from observers without the reference scan, the normaliser does the same
  scan on the turret's raw body (family 21 in raw mode) using the families' `storage_ea`, `stride` and
  `capacity`, and lists `parent` in `raw_fields`.
- `raw_fields` on a row lists decoded fields taken from its private raw body (`prefix_hex`). A snapshot from an
  observer that predates a field still carries the field's bytes when its family was in raw mode, so the
  normaliser decodes every profile field that the observer did not write itself. Examples are spawn `active`
  and `team`, and positions. The observer's own value wins when both exist, and a differing raw value is
  listed in `raw_mismatch`. The `enabled` name used by older observers is read as `fsp_enabled`.
- `superseded`: a settled snapshot is left out when the next settled snapshot of the same process (same
  directory, next by sequence, same label) holds a strict superset of its objective, spawn, supply and
  emplacement rows. Such a snapshot caught a pause in a map load. It is listed with the snapshot that replaced
  it, and `--summary` marks it. A reload of the same map yields an equal set, so both of its snapshots are
  kept.
- the label parsed into a structured `row`: mode, map, profile id, and attacking and defending
  faction. Factions are Valor 0, Raven 1, SVER 2. Sabotage and Acquisition ids are
  `modeN-attackA-defendD`. Domination ids are `<map>-<attacker>`; their defender is the map's owner.
  Interdiction ids are `interdiction-<map>-<attacker>`, with `raven`, `sver` or `valor` for both parts. The
  map's own faction defends, and the id's map must be the label's map. Interdiction's `mode_enum` is 5, the
  server's internal game type.
  Escalation has three factions and no single attacker or defender. Its row has `factions`, the faction of
  each team slot in team order, in place of the attacker and defender fields, and its `mode_enum` is 4. Each
  map has one id and its own team order:

  | short name | map | id | `factions` |
  |---|---|---|---|
  | `silverback` | `mag_3fsabotage_valor_final` | `escalation-silverback` | `[1, 0, 2]` |
  | `magma` | `mag_3fsabotage_raven_final` | `escalation-magma` | `[0, 1, 2]` |
  | `barrens` | `mag_3f_sabotage_sver_final` | `escalation-barrens` | `[0, 2, 1]` |

  Labels may also spell the mode out in full (`acquisition/voz/...`) and give the map's short name (also
  `subpen`, `panama`, and `raven`, `sver`, `valor` for the Interdiction maps `mag_interdiction_<name>_final`,
  and the Escalation short names above);
  `row.canonical_label` holds the canonical `sab|acq|dom|esc|int/mag_<map>_final/<profile>` form.

Joining tokens to authored level data, and so naming roles, is left to the consumer.

## Running it

- **CMake build:** configure a retail 2.12 engine build with `-DMAG_V212_POOL_CENSUS=ON`.
- **Installer build:** set `MAG_V212_POOL_CENSUS_LAB=1` in the installer's environment. A preview or
  source installer then adds that option. A release installer refuses it, and an update drops it
  unless the variable is set again.
- **Starting the engine:** start it with `MAG_V212_POOL_CENSUS` set to an existing private run
  directory. The packaged app's supervisor clears inherited `MAG_*` variables, so a lab passes the
  variable to the engine directly.

The PC run recipe for the 2.12 server rebuild lives with the private run notes. It covers which
rows to join, how many times, and when to drop a `census-request` for vehicles that spawn mid-match.
