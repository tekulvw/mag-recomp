# Main material texture sources on retail 2.12

## Scope

This document covers where a retail 2.12 Main item's texture bindings live in guest memory, in
two parts:

- which fragment texture unit each binding fills and with which compact descriptor;
- which bindings the material-binding child job makes and which the Main flush run makes itself.

It also gives the item's attribute-6 source. Together these are the item's *texture sources* in
[scene-plan.md](scene-plan.md) ("Material sources"; section 5, steps 3–5). The planner reads them
through `MainTargets::item_textures`.

It applies to retail 2.12 and to Main items only. It builds on
[material-sources.md](material-sources.md), whose item sources (mesh, primary material, technique
index and chunk) it takes as given.

Out of scope:

- the images behind the descriptors (texture upload);
- the material-binding child's other output: alpha state, fragment program upload and vertex
  program state;
- the DepthNormal, Shadow and Other passes;
- what the original does with a texture object that is not resident. Such a binding is declined.

## Evidence

All facts were found black-box with `tools/jobio.py`, `tools/jobio_provenance.py` and
`tools/jobio_rules.py`. No SPU module code was read. The data:

- the Training and Domination recordings of
  [material-flush-job-v212.md](material-flush-job-v212.md) ("Capture");
- all 48 Main flush runs in those recordings, including the 13,416 material-binding children they
  created, the descriptors they wrote for them, and every guest record the runs read;
- 48 recorded material-binding children (module `0x013AB880`) with their full input and output:
  - 17 children of Main;
  - 17 children of Other;
  - 14 children of DepthNormal. These have no technique chunk and are not used here.

The child job's interface:

- Its 464-byte descriptor names the hole it fills and lists four input blocks, which the job
  manager delivers:
  1. the pass record (`0x2F0` bytes);
  2. the item's primary material (its full length);
  3. the selected technique chunk (its transfer bytes);
  4. the fragment microcode.
- During the run, the child reads only the texture objects named below, at offsets `+0x10`
  (16 bytes) and `+0x30` (32 bytes).
- Its output is the hole's commands, including the RSX texture-unit methods: `0x1A00 + 32u`
  through `0x1A18 + 32u`, and `0x1840 + 4u`.

## Inputs

All fields are big-endian.

### Item sources

These come from [material-sources.md](material-sources.md):

- `M`: the primary material bytes;
- `t`: the technique table index;
- `C`: the technique chunk's transfer bytes;
- `MBI`: the 32-byte item record;
- `PASS`: the Main pass object.

### Material texture records

| Field | Meaning |
| --- | --- |
| `u8 M+0x55` | record count `n` |
| `M + 0x60 + 32·i`, `i < n` | record `i`, 32 bytes |

The table starts right after the material's fixed header. In every observed material it ended at
or before the built-in table (`u16 M+0x42`, [fragment-builtins.md](fragment-builtins.md)).

Each 32-byte record holds:

| Offset | Type | Meaning |
| --- | --- | --- |
| `+0` | `u32` | the destination word's guest address. It always equalled the technique resource base plus the chunk offset of the record's technique plus `+16`. It is not read here. |
| `+4` | `u32` | texture object address `T` |
| `+8` | `u32` | membership mask: the record belongs to technique `t` when bit `t` is set. Exactly one bit was set in every record. |
| `+12` | `u8` | *semantic code*: `0` and `2` mark the two producer-set units (below) |
| `+13` | `u8` | `3` when the descriptor is a cube, `1` otherwise. Carried only. |
| `+14`, `+15` | | not specified; the values vary |
| `+16` | `u32` | offset `o` of the record's destination word inside `C` |
| `+20`–`+31` | | not specified |

### Destination word

The destination word is the `u32` at `C + o`. It uses the layout of the parameter destination
words ([material-values.md](material-values.md)):

- bits 24–27: the kind, which is `0` for a texture;
- bits 14–23: the fragment texture unit `u`.

Every observed texture destination word also had `0x12` in bits 0–13, and either `0x6` or `0xE`
in bits 28–31. Neither field is used here.

### Texture object

The address `T` is 16-byte aligned.

| Offset | Type | Meaning |
| --- | --- | --- |
| `+0x10` | `u8` | residency: `2` means resident (the descriptor names a loaded image); `1` means a placeholder |
| `+0x30` | `u32[8]` | the compact descriptor `w[0..7]` ([texture-unit-controls.md](texture-unit-controls.md)) |

### Item lighting objects

| Field | Meaning |
| --- | --- |
| `MBI` byte `+0x1B` bit 0 | set when the item names three lighting objects. When it is clear, `+0x14` is the skinning palette word of [material-sources.md](material-sources.md). |
| `u32` at `MBI+9` (unaligned), bits 0–3 cleared | object `A` |
| `u32 MBI+0x10`, bits 0–3 cleared | object `B` |
| `u32 MBI+0x14`, bits 0–3 cleared | object `C` |

`A`, `B` and `C` are texture objects with the layout above. The low four bits of the three words
are flags that are not used here.

### Pass record

| Field (retail 2.12) | Meaning |
| --- | --- |
| `u32 PASS+0x1C4` | address of a 32-byte compact descriptor: the default unit-14 texture |

## Outputs

The item's texture sources:

- `ordinary`: the bindings the material-binding child makes, in record order;
- `producer`: the bindings the flush run makes itself;
- `attribute6`: the attribute-6 source.

Each binding carries:

- a unit;
- a selection, which is always *resident object*;
- an address: the guest address of its 32-byte compact descriptor (its provenance);
- the eight descriptor words;
- no inherited border.

## Behaviour

1. **Selected records.** `t` must be below 32. Record `i` is selected when bit `t` of its
   membership mask is set. The whole table must lie inside `M`.
2. **Unit.** For each selected record, read the destination word at `C + o`. The word must lie
   inside `C`, and its kind must be `0`. Its unit `u` must be below 16. Two selected records must
   not name the same unit.
3. **Producer-set and ordinary units.** Units 12 and 14 are *producer-set*: a selected record for
   one of them is never emitted by the child. The flush run binds those units itself after the
   child's hole (rule 5). Every other unit is *ordinary*.

   The semantic code must agree with the unit:
   - code `0` exactly when the unit is 12;
   - code `2` exactly when the unit is 14.

   A disagreement is declined.
4. **Ordinary bindings.** Each selected ordinary record, in record order, gives one binding:
   - unit `u`;
   - selection: resident object;
   - address: `T + 0x30`;
   - descriptor: the eight words at `T + 0x30`.

   `T` must be nonzero and 16-byte aligned, and its residency byte must be `2`. The child writes
   `w[0..6]` to `0x1A00 + 32u` through `0x1A18 + 32u` and `w[7]` to `0x1840 + 4u`. It writes no
   border colour. The planner therefore receives no inherited border.
5. **Producer bindings.** Let `S` be the set of producer-set units among the selected records.
   - **Unit 12 in `S`:** bind unit 12 to the first resident object among `A`, `B` and `C`, taken
     in that order.
   - **Unit 14 in `S`:** bind unit 14 to `C`. `C` must be resident.
   - **`S` empty:** bind unit 14 to the default descriptor at `*(PASS+0x1C4)`. Its address is
     that pointer, which must be nonzero and 4-byte aligned.
   - **Only unit 12 in `S`:** no unit-14 binding is made, so unit 14 keeps its carried state.

   Unit 12, when present, comes before unit 14. When unit 12 or 14 is in `S`, `MBI+0x1B` bit 0
   must be set. A binding to an object is made as in rule 4, with the object's descriptor at
   object `+0x30`. Both units are bound for every item, whether or not the item's binding action
   changed (see [scene-plan.md](scene-plan.md), section 5, step 4).
6. **Attribute 6.** The source is *none*. No Main flush run and no recorded material-binding
   child writes a current value for vertex input 6. When a draw has vertex array 6 enabled, the
   flush run enables it from the geometry. That case is covered by the per-draw vertex-input rules
   ([vertex-inputs.md](vertex-inputs.md)), not by an item-level value.

## Edge cases and errors

Each condition below declines the item, and therefore the window.

| Condition | Error |
| --- | --- |
| `t ≥ 32` | `TechniqueIndex` |
| the record table runs past `M` | `RecordBounds` |
| a destination word outside `C` | `DestinationBounds` |
| a destination word whose kind is not 0 | `DestinationKind` |
| a unit of 16 or more | `Unit` |
| a semantic code that disagrees with unit 12 or 14 | `SemanticCode` |
| two selected records with one unit | `DuplicateUnit` |
| a texture object address of zero or not 16-byte aligned | `ObjectAddress` |
| an ordinary object, `C` for unit 14, or the chosen unit-12 object that is not resident | `NotResident` |
| unit 12 or 14 selected while `MBI+0x1B` bit 0 is clear | `NoLightingObjects` |
| unit 12 selected and none of `A`, `B` and `C` resident | `NotResident` |
| `PASS+0x1C4` zero or misaligned when the default is needed | `DefaultAddress` |
| any guest read short or out of range | `Read` |

A material with no selected records gives no ordinary bindings. It still gets the unit-14
default when `S` is empty.

## Tolerance

None: no arithmetic is done. Every descriptor word is copied unchanged.

## Observed descriptor distributions

These are counts only, given so that the texture decoder's refusals can be judged.

Ordinary bindings (15,480 bindings over the 13,416 children of the 48 Main runs; 492 distinct
descriptors):

- every one had format-word bit 3 set, location 1 and dimension 2;
- base format `0x86`: 9,912 bindings; `0x88`: 5,568;
- the linear and unnormalised flags were always clear;
- 240 bindings (5 distinct descriptors) were cubes;
- no binding was linear with more than one mip level;
- no swizzled binding had a side that is not a power of two.

The 24 texture units written by the 17 recorded Main children follow the same pattern: 19 `0x86`
and 5 `0x88`.

Producer bindings (15,048 bindings; 159 distinct descriptors):

- every one had bit 3 set, location 1 and dimension 2;
- base format `0x85`: 96 bindings; `0x86`: 5,640; `0x88`: 9,312;
- the linear flag was set on 8,184 bindings (125 distinct). Each of those had a single mip level;
- 3,600 bindings (2 distinct descriptors) were cubes;
- no swizzled binding had a side that is not a power of two.

## Synthetic test vectors

Common setup:

- `M`: 0x100 bytes at `0x01000000`, with `n = 3` at `M+0x55` and `t = 1`;
- `C`: 0x80 bytes at `0x04000000`;
- every descriptor at an object's `+0x30` is `[d, 0x00018629, 0x00030121, 0x80078020, 0x0000AAE4,
  0x02062000, 0x01000100, 0x00100000]`, with `d` the object's own address;
- residency `2` unless stated.

Records:

| Record | `T` | mask | code | `o` | word at `C+o` |
| --- | --- | --- | --- | --- | --- |
| 0 | `0x02000000` | `0x2` | 3 | `0x40` | `0x60004012` (unit 1) |
| 1 | `0x02000100` | `0x1` | 4 | `0x44` | `0x60000012` (unit 0; not selected) |
| 2 | `0x02000200` | `0x2` | 2 | `0x48` | `0x60038012` (unit 14) |

Item record: `MBI+0x1B = 0x01`; `MBI[9..13] = 03 00 00 01`, so `A = 0x03000000`;
`u32 MBI+0x10 = 0x03000108`, so `B = 0x03000100`; `u32 MBI+0x14 = 0x03000208`, so
`C = 0x03000200`. `*(PASS+0x1C4) = 0x05000000`.

1. **Base case.**
   - ordinary: `[unit 1, address 0x02000030, descriptor with d = 0x02000000]`;
   - producer: `[unit 14, address 0x03000230, descriptor with d = 0x03000200]`;
   - attribute 6: none.
2. **No producer unit selected.** Record 2's mask is `0x1`:
   - ordinary: as in vector 1;
   - producer: `[unit 14, address 0x05000000, the eight words there]`.
3. **Unit 12 falls back.** Record 2's word is `0x60030012` (unit 12) and its code is 0. `A` and
   `B` have residency 1:
   - producer: `[unit 12 from C]`;
   - no unit-14 binding.

   With `A` resident, unit 12 comes from `A`.
4. **Ordinary object not resident.** Record 0's object has residency 1: `NotResident`.
5. **Lighting objects absent.** `MBI+0x1B = 0x00` with record 2 selected: `NoLightingObjects`.
6. **Code mismatch.** Record 2's code is 3: `SemanticCode`. Record 0's code is 2: `SemanticCode`.
7. **Destination word.**
   - Record 0's word is `0x61004012` (kind 1): `DestinationKind`.
   - Record 0's `o` is `0x80`: `DestinationBounds`.
   - Record 0's word is `0x60040012` (unit 16): `Unit`.
8. **Duplicate unit.** Record 2's word is `0x60004012` and its code is 3: `DuplicateUnit`.
9. **Table bounds.** `n = 7` with a 0x100-byte material (the table would end at `+0x140`):
   `RecordBounds`.

## Evidence strength

| Fact | Evidence | Strength |
| --- | --- | --- |
| The record table (`+0x60`, 32 bytes, count at `+0x55`), one membership bit, `+0` equal to base + rel + offset | 118,752 records in the materials of all 13,416 Main children | strong |
| Selection by bit `t`, unit from destination bits 14–23, kind 0 | all 13,416 children; the 34 recorded Main and Other children's output matches exactly (34/34) | strong |
| The descriptor is the 8 words at `T+0x30`, written to `0x1A00+32u` and `0x1840+4u`, in record order, no border | 34/34 recorded children (17 Main) | strong for the observed cases |
| Units 12 and 14 are never emitted by the child and are bound by the flush run | 17/17 Main children; the run binds every selected 12 and 14 after the hole in 13,416/13,416 | strong |
| Code 0 ⇔ unit 12, code 2 ⇔ unit 14 | every selected record | strong |
| Unit 14 ← `C`, unit 12 ← `A` (or `C` when `A` and `B` are placeholders) | descriptor match in 8,808/8,808 and 2,352/2,352 binds. The three lighting objects read before each item are always `MBI` `+9`, `+0x10` and `+0x14` (bit 0 of `+0x1B` set). The per-item pairing of a bind with its own `MBI` rests on read order. | moderate |
| Unit-14 default from `PASS+0x1C4` when no producer unit is selected; none when only unit 12 is | 2,616/2,616 and 96/96 binds; `PASS+0x1C4` names a 32-byte cube descriptor read in 48/48 Main runs | strong |
| Attribute 6 has no item-level value | no current-value write for input 6 in 48 Main runs or 17 Main children | moderate (Edge children not recorded) |

## Open questions

- **Non-resident objects.** What the original binds for a selected ordinary record whose object
  is a placeholder (residency 1) is unknown. It happened 24 times in the 13,416 Main children, and
  no child for those cases was recorded. Such items are declined.
- **Unit-12 fallback order.** When `A` is not resident, `B` was never resident either, so the
  order between `B` and `C` is not established.
- **Item-level selection of the lighting objects.** These rules are stated per selected record.
  Whether the flush run decides from `MBI+0x1B` bit 0 rather than from the selected records is not
  separated by the data: the two rules agree in every observed case.
- **Edge children.** Whether the Edge geometry child writes a current value for input 6 on 2.12
  has not been recorded.
- **Unused fields.** Record bytes `+14`–`+15` and `+20`–`+31`, destination-word bits 0–13 and
  28–31, and the three lighting-object flag nibbles are not used. Their meaning is open.
