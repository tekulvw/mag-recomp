# Main fog constants and depth bounds

## Scope

The values that drive the group-13 fog producer ([main-fog.md](main-fog.md)): which fog fragment
program variant is used, the fog vertex constant rows, the fog fragment constant rows, and the
depth-bounds range. Applies to retail v1.0.

Out of scope: how the game derives the seven "prepared rows" below from scene and environment data.
That derivation is still done by the game; see Open questions.

## Inputs

### Prepared rows

Seven `vec4` rows (four `u32` words each) that the game prepares for the fog pass in the same frame:

- `V0`, `V1`: the values the game uploads as fog vertex constant rows 0 and 1;
- `R0` … `R4`: the values the game places in fog fragment constant rows 0–4.

Two lanes have a defined use here:

- `tint = f32 R0.w`: the tint amount;
- `atm = f32 R2.w`: the atmosphere distance limit.

All other lanes are copied without interpretation.

### Fog parameter block

`B[0..15]`: sixteen `f32` words at `RENDERER+0x50`. Lanes used in arithmetic: `B[4]` (fog distance)
and `B[5]` (fog range). Lanes copied: `B[0]`, `B[1]`, `B[2]`, `B[3]`, `B[4]`, `B[9]`–`B[14]`.
`B[6]`–`B[8]` and `B[15]` are unused.

### Camera

The global at `TOC−0x223C` holds the address of a pointer variable; that variable holds the camera
object address (null is an error). Two `f32` fields are read: `cs = camera+0x60` (vertical extent
slope) and `ca = camera+0xA24` (aspect ratio). These are the same offsets as in the projection
block of [material-producers.md](material-producers.md).

On retail 2.12 (lab only) the camera global is at `TOC+0x23E4`; the variable, the camera fields,
the fog parameter block and the constants are read as above, from the 2.12 locations in
[../retail-v2.12.md](../retail-v2.12.md#producer-inputs). The game object the prepared rows are
derived from has a different layout on 2.12, so the window does not derive the prepared rows: it
recovers them from the group-13 setup bank ("Prepared rows on retail 2.12").

### Constants

`Z0`, `Z1`, `PA`, `PB`, `PC`, `PD`, `ZH`, `FTOP` from [material-producers.md](material-producers.md).

## Outputs

- `tinted`: a boolean that selects the fragment program variant.
- Vertex constant rows 0 and 1.
- Fragment constant rows 0–6, plus row 7 when `tinted`.
- `bounds = [lower, FTOP]`: the depth-bounds range.

## Behaviour

```
tinted = tint > Z0

fragment rows 0..4 = R0..R4                         (copied)
fragment row 5     = (B[4], B[12], Z1 / B[5], B[13])
fragment row 6     = (B[0], B[1],  B[2],      B[14])
fragment row 7     = (B[9], B[10], B[11],     B[3])  only when tinted
vertex rows 0, 1   = V0, V1                          (copied)

d      = min(B[4], atm)                (B[4] when B[4] < atm, otherwise atm)
z      = d / sqrt(cs² · (ca² + Z1) + Z1)
lower  = ZH · ((PA / z + PB + PC) / PD) + ZH
bounds = [lower, FTOP]
```

Geometrically, with `Z1 = 1`, `z` is the view-axis depth of a point at Euclidean distance `d` along
the frustum's corner ray `(cs·ca, cs, 1)`. `lower` is that depth mapped into window depth by the
same map `D` the lighting producer uses ([main-lighting.md](main-lighting.md)). The fog draw
therefore affects only pixels whose stored depth is at least the depth of the fog start.

Words that are copied are copied bit for bit, including NaN payloads and signed zeros.

## Edge cases and errors

Decline (no fog draw) when any of these is not finite: `tint`, `atm`, `B[4]`, `B[5]`, `cs`, `ca`,
or any of the eight constants. No other lane is checked, because copied lanes are passed through.

Also decline when `Z1 / B[5]` is not finite (this covers `B[5] = 0`), when `lower` is not finite
(this covers `d = 0`, which makes `PA / z` infinite), or when `lower > FTOP`.

A negative `d` (a negative `B[4]` or `atm`) makes `z` negative. That is not an error; `lower` is
computed as written.

## Tolerance

Native arithmetic, any evaluation order, binary32 or wider.

| Output | Tolerance | Reason |
| --- | --- | --- |
| Fragment row 5 lane 2 (`Z1 / B[5]`) | within 1 ulp | a single quotient; it scales the fog ramp |
| `lower` | within `2^-22` absolute of the exact value | at most 4 steps of a 24-bit depth buffer at the fog start boundary |
| `tinted` | exact | comparison of copied inputs |
| All copied words and `FTOP` | bit-exact | data movement |

**Consequences of non-bit-exact output.**

- The `lower > FTOP` decline uses the computed `lower`. When the exact value is within tolerance of
  `FTOP`, either outcome is acceptable. Test vectors avoid that band.
- The depth-bounds range is part of the fixed-function state of the fog draw. If an implementation
  keys pipeline or pass caches on the bounds, small differences produce distinct keys, not wrong
  hits.
- Differential tests against the original must compare `lower` and row 5 lane 2 with these
  tolerances.

## Synthetic test vectors

Constants for all vectors: `Z0 = 0`, `Z1 = 1`, `ZH = 0.5`, `PA = −2`, `PB = 1`, `PC = 0`, `PD = 1`,
`FTOP = 1`. Unless stated, `B[k] = 1` for every lane, then the overrides listed.

| # | `B[4]` | `B[5]` | `atm` | `cs` | `ca` | `tint` | `d` | `z` | `lower` | row 5 lane 2 | `tinted` |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| F1 | 4 | 2 | 2 | 0 | 0 | 0 | 2 | 2 | 0.5 (`0x3F000000`) | 0.5 | false |
| F2 | 4 | 2 | 2.5 | 0.75 | 0 | 0.25 | 2.5 | 2 | 0.5 | 0.5 | true |
| F3 | 3 | 8 | 10 | 0.5 | 0.75 | 0 | 3 | 2.5439949… | 0.606917… (`0x3F1B5EF1` ±tolerance) | 0.125 | false |

Further vectors:

- **F4 (row layout).** F2 with `B[9] = 0.75`. Fragment rows: eight rows. Row 7 =
  `(0.75, B[10], B[11], B[3])`. Row 6 = `(B[0], B[1], B[2], B[14])`. Row 5 =
  `(4, B[12], 0.5, B[13])`.
- **F5 (copy of NaN).** F1 with `V0.x` = the bits of a quiet NaN and `B[15] = NaN`. Expected:
  success; vertex row 0 lane 0 carries the same NaN bits.
- **F6 (zero range).** F1 with `B[5] = 0`. Expected: decline.
- **F7 (zero distance).** F1 with `atm = 0`. Expected: decline (the bound is not finite).
- **F8 (non-finite camera).** F1 with `cs = NaN`. Expected: decline.
- **F9 (bound above top).** F1 with `FTOP = 0.25`. `lower = 0.5 > 0.25`. Expected: decline.
- **F10 (minimum rule).** `B[4] = 2`, `atm = 2`: `d = 2` (the `atm` branch; same value).
  `B[4] = 1.5`, `atm = 2`: `d = 1.5`.

## Prepared rows on retail 2.12

On retail 2.12 (lab only) the game writes the fog producer's work into the group-13 setup bank
(Main setup reference slot 3, [material-setup.md](material-setup.md#retail-212)) for the current
Main invocation, before Main's flush submission. That work holds the prepared rows: the bank loads
vertex constant rows 0 and 1, and patches the fragment constants into the fog program's copy in
RSX memory. The window reads the bank while the submission is held and recovers the rows from it.
It then computes the fog values as above and checks the computed values the bank also holds.

### Facts used

Public RSX and GCM interface facts:

- The bank is a command subroutine ([material-setup.md](material-setup.md), "Command-stream
  format"). It is copied as in material-setup.md, "Copying a bank", with Main's budgets (8192 words,
  32 branches), from the reference's I/O offset through the window's I/O page map. A copy that fails
  declines.
- Subchannel 0 is the 3-D object. A packet whose first method is `0x1EFC` (transform constant load)
  sets the load row `r` from its first word. Its following words write methods `0x1F00 + 4k`, which
  store lane `k mod 4` of vertex constant row `r + k div 4`. A write to `0x1F00`–`0x1F7C` in a
  packet that does not start with the load is not understood: decline.
- `0x08E4` (shader program) holds the fragment program's offset in its upper bits and the location
  plus one in bits 0–1 (1 local, 2 main memory). `0x0380`, `0x0384` and `0x0388` are the
  depth-bounds enable, minimum and maximum.
- Subchannel 3 is the 2-D surface object, as the GCM library binds it: `0x0184`/`0x0188` the source
  and destination DMA contexts (`0xFEED0000` local, `0xFEED0001` main memory), `0x0300` the colour
  format (`0xB`: 32-bit texels), `0x0304` the pitches, `0x030C` the destination offset. Subchannel 5
  is the CPU image transfer object: `0x0304` the destination point (`x | y << 16`), `0x0308` and
  `0x030C` the output and input sizes (`width | height << 16`), and `0x0400 + 4k` its texel words,
  in order. One transfer writes `width × height` 32-bit texels at the destination offset plus
  `y · pitch + 4 · x`, row by row.

### Recovery

1. Copy the bank. Every write to `0x08E4` must hold one value `P`. Its location must be local
   memory or main memory, and the fog program copy starts at `P`'s offset in that location.
   Otherwise decline.
2. Collect every CPU image transfer. Each must have colour format `0xB`, a destination DMA context
   that names `P`'s location, a height of 1 and a width of 4: one 16-byte row. Its destination must
   lie inside the program copy, at a byte offset `o` from its start. Any other transfer declines.
   The row's value is its four texel words, each with its 16-bit halves exchanged: the fragment
   program's memory format ([program-compilation.md](program-compilation.md), "Fragment
   constants").
3. Choose the program: the untinted fog program (fragment registry index 3) if it is present,
   otherwise the tinted one (index 4). Each `o` must be the start of an inline constant row of the
   chosen program's microcode; otherwise decline. The *bank row* of logical slot `s` is defined
   when the program's relocation directory maps `s` to at least one inline row, every one of them
   was written, and all were written with one value. A slot that maps to rows written with two
   values, or to some rows written and some not, declines.
4. `R0`–`R4` are the bank rows of slots 0–4. A slot whose directory list is empty is not read by
   the program, and its row is zero. Slots 0 and 2 must have bank rows, because `tint` and `atm`
   are read from them.
5. If `tint > Z0` selects the other variant, and that variant is present, repeat steps 3 and 4 with
   it. The tint read the second time must select it as well; otherwise decline.
6. `V0` and `V1` are the last vertex constant rows 0 and 1 that the bank's loads write. Both are
   required, with all four lanes.

### Checks against the bank

After the fog values are computed from the recovered rows:

- each fragment row `n ≥ 5` of the values whose slot has a bank row must equal that bank row bit
  for bit, except lane 2 of row 5, which may differ by 1 ulp (its tolerance above);
- the last depth-bounds range the bank writes (`0x0384`, `0x0388`) must be `bounds`: the lower
  bound within `2^-22`, the upper bound bit for bit. A bank that writes no range declines.

A difference declines the window and names the row or the bound. The values are computed by the
specified rules from the window's own inputs, so a check that fails shows that 2.12 computes fog
differently, or that the window reads another fog block or camera than the game used.

The recovered rows are copied, never interpreted beyond `tint` and `atm`.

### Test vectors

- **B1.** A bank with the static load of the vertex program's row `0x1D3`, loads of rows 1 and 0,
  `0x08E4 = 0x00080001`, and seven transfers into a program whose directory maps slots 0–6 to one
  inline row each: rows 0–4 are recovered half-exchanged, `V0` and `V1` as loaded, and the program
  is untinted.
- **B2.** B1 with slot 3 mapped to two inline rows written with different values: decline.
- **B3.** B1 without the load of row 1: decline.
- **B4.** B1 with one transfer 8 bytes past an inline row's start: decline.
- **B5.** B1 with the bank's depth-bounds minimum moved by `2^-20`: the check declines. Moved by
  `2^-24`: accepted.

## Open questions

1. **Prepared rows.** `V0`, `V1` and `R0`–`R4` are still produced by the game's own environment and
   atmosphere computations, and observed when the game finishes preparing them for the fog pass.
   On retail 2.12 the window recovers them from the group-13 bank ("Prepared rows on retail
   2.12"). Specifying that derivation (light direction, tint and atmosphere data) from scene data is
   outstanding. Until then, a replacement needs those seven rows supplied by the game as data, or
   recovered from the fog pass's own constant uploads.
2. The camera reached through `TOC−0x223C` is assumed to be the active scene camera. It has not been
   shown to be the same object as the renderer's projection block.
