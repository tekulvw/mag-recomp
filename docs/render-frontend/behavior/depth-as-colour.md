# Depth planes read as colour

## Scope

What a fragment program sees when a texture unit samples a surface whose storage is a depth plane,
and the native packet step that produces those values from a packet's depth image. Main's
lighting, fog and downsample producers sample such a plane through their *lighting source*
descriptor; [main-producer-inputs.md](main-producer-inputs.md) classifies the descriptor ("Depth
classification of the lighting source") and binds it to a colour image *derived* from the depth
plane ("Producer texture bindings"). This document specifies that derivation, which those
documents called "the existing depth-to-colour encoding".

Sources: public RSX/NV40 surface and texture format facts, and the pinned runtime's handling of
depth-as-colour reads (its depth store, its GPU depth view and its texture decode). Applies to
retail v1.0 and 2.12; the depth surfaces and texture formats involved are the same in both.

Out of scope: classifying descriptors (main-producer-inputs.md), sampler state, component remap
and gamma ([texture-unit-controls.md](texture-unit-controls.md)), and running the producers.

## Inputs

### Depth planes in guest memory

A surface with depth format 2 (Z24S8) stores one 32-bit **big-endian** word per pixel, rows
`pitch` bytes apart, linear (no swizzle):

| Bits of the word | Meaning |
| --- | --- |
| 31..8 | depth `z`, an unsigned 24-bit integer; `z / (2^24 − 1)` is the window depth in [0, 1] |
| 7..0 | stencil |

So the four bytes in memory order are `z[23:16]`, `z[15:8]`, `z[7:0]`, stencil.

A surface with depth format 1 (Z16) stores one big-endian 16-bit integer `z16` per pixel;
`z16 / (2^16 − 1)` is the window depth.

### Host depth images

The runtime keeps a depth plane on the GPU in a host depth format, not as guest words. On the
retail 2.12 PC (Vulkan) that is the device's one depth format: D32S8 when supported, else D24S8,
else D32 ([retail-v2.12.md](../retail-v2.12.md), "The surface key"). A host depth image holds a
depth value `d` per pixel (a 32-bit float for D32 and D32S8, a normalised 24-bit value for D24S8)
and, for D24S8 and D32S8, a stencil plane. Guest memory is brought up to date from it only on
demand.

### The texture formats involved

The masked texel format (`FORMAT` bits 8–15 with the linear bit `0x20` and the unnormalised bit
`0x40` cleared, as in main-producer-inputs.md):

| Masked format | Name | Texel |
| --- | --- | --- |
| `0x85` | A8R8G8B8 | one big-endian 32-bit word `0xAARRGGBB`: bytes A, R, G, B in memory order |
| `0x9E` | D8R8G8B8 | as A8R8G8B8, but alpha reads as one |
| `0x90` | DEPTH24_D8 | a Z24S8 word read as depth |
| `0x91` | DEPTH24_D8_FLOAT | depth stored as a float in the 24 depth bits |
| `0x92` | DEPTH16 | a Z16 value read as depth |
| `0x93` | DEPTH16_FLOAT | a 16-bit float depth |

## Behaviour

### The 24-bit depth of a host depth value

`Z24(d)`, for the host value `d` of one pixel:

- `d` is NaN, negative, or negative zero: 0;
- `d ≥ 1` (positive infinity included): `2^24 − 1`;
- otherwise `⌊d · (2^24 − 1) + 1/2⌋`, evaluated exactly (round half up).

This is the value the guest word would hold had the runtime stored the plane to guest memory: the
runtime's store and its GPU depth view use this rule. For a D24S8 host image `d = k / (2^24 − 1)`
and `Z24(d) = k`.

Exact evaluation needs more than single precision. One integer method: for a finite `d` in
(0, 1), write `d = m · 2^−e` with `m` its 24-bit significand (the implicit bit included, absent
for subnormals) and `e ≥ 24`; then `Z24(d) = ⌊(m · (2^24 − 1) + 2^(e−1)) / 2^e⌋`, a 48-bit
numerator. Any method that gives the exact result is acceptable.

`Z16(d)` is the same with `2^16 − 1`.

### Packed alias: A8R8G8B8 over Z24S8

A descriptor with masked format `0x85` whose storage is a Z24S8 plane reads each depth word as one
A8R8G8B8 texel. The texture unit's four input lanes (alpha, red, green, blue) are the four bytes
in memory order, each divided by 255:

| Lane | Byte | Value |
| --- | --- | --- |
| alpha | 0 | `z[23:16] / 255` |
| red | 1 | `z[15:8] / 255` |
| green | 2 | `z[7:0] / 255` |
| blue | 3 | `stencil / 255` |

Everything after that is the ordinary A8R8G8B8 path: component remap, gamma and sign expansion
([texture-unit-controls.md](texture-unit-controls.md)), and filtering of the four 8-bit lanes. A
program reconstructs depth as `(alpha · 65536 + red · 256 + green) · 255 / (2^24 − 1)`; linear
filtering between texels filters the bytes, not the depth, exactly as the hardware does.

D8R8G8B8 (`0x9E`) reads the same bytes with alpha forced to one. No producer descriptor is
classified this way (main-producer-inputs.md classifies only `0x85` at the two lighting
addresses); a request in that format is a colour request.

**Stencil.** The hardware's blue lane carries the stored stencil. The host depth image's stencil
plane is not copied into the derived image: blue is **zero**. The runtime does the same (its depth
store writes a zero stencil byte, and its GPU depth view builds the words from the depth aspect
only), so the game already runs with this value on the PC. Whether the 2.12 producers' programs
read the blue lane is not established (open question 1).

**Layout.** Depth planes are linear. A swizzled `0x85` descriptor over a depth plane would read the
words in Morton order; no recorded producer descriptor does, and the derivation reads linear
storage only. The planner declines a depth request whose descriptor lacks the linear bit.

### Native depth: DEPTH24_D8

A descriptor with masked format `0x90` reads a Z24S8 word as depth. The derived image holds the
**normalised depth** in its red channel: `clamp(d, 0, 1)` for the host value `d` (NaN → 0). With
depth comparison enabled on the unit, the comparison is done by the translated program against
this value (the program translator compares explicitly against an R32 colour image; it needs no
native depth-compare sampler). Without comparison the program reads it as a float. The hardware
would return `Z24(d) / (2^24 − 1)`, which differs from `clamp(d, 0, 1)` by at most half a 24-bit
step ("Tolerance").

### Other depth formats

DEPTH24_D8_FLOAT, DEPTH16 and DEPTH16_FLOAT are classified *unsupported* and decline
(main-producer-inputs.md). A Z16 plane read through `0x85` would put two pixels' values in one
texel; that is not a packed alias either. Neither occurs in the producers' recorded descriptors.

### Which variants the 2.12 producers use

| Producer request | Descriptor | Variant | Evidence |
| --- | --- | --- | --- |
| Lighting unit 0 | renderer `+0x3120` (bank zero enabled) or `+0x3140` | packed alias, A8R8G8B8 linear (`0xA5`) over Main's Z24S8 depth | v1.0 frames: format `0xA5`, 2560×720, owned by the role-1, index-0 record (shadow-pass.md, main-producer-inputs.md). 2.12: the lighting twin reads the same renderer offsets (lift, [retail-v2.12.md](../retail-v2.12.md) "Producer inputs"); the descriptor contents are not recorded on 2.12 |
| Fog unit 1 | the same descriptor, with nearest filtering after lighting ran | packed alias (bound by the unmodified descriptor, so the same derived image) | main-fog.md; as above |
| Downsample unit 0 | renderer `+0x3120` | packed alias | main-downsample.md; as above |
| Lighting unit 1 | `PARAMS+0x1530` (v1.0 `+0x1520`), compact form | native depth, DEPTH24_D8 linear (`0xB0`), 2048×1024, comparison greater-or-equal | v1.0 frames (shadow-pass.md, "Sampling record"); 2.12: the accessor moved by `0x10` (lift); contents not recorded |
| Group-12 units 11–13 | pass record sources | colour in the recordings; a native-depth request would derive as above | main-group-twelve.md; material-textures.md tallies only `0x85`, `0x86` and `0x88` for 2.12 Main textures |

So 2.12 Main needs two derivations: the packed alias of Main's depth (one derived RGBA8 image
shared by lighting, fog and downsample when their descriptors agree), and the normalised depth of
the shadow map (one derived R32F image).

### The packet step: depth-colour derivation

A packet (ABI5, `MagRenderScenePacketV5Desc`) may carry *depth-colour steps*. Each step names:

- `before_pass`: the step runs after every pass before this index and before this pass;
  `pass_count` means after the last pass;
- `source_image`: a packet image with a depth format (D32 = 2, D24S8 = 15, D32S8 = 16);
- `target_image`: the derived image;
- `encoding`: 1 *packed Z24S8* (target RGBA8, format 1) or 2 *normalised depth* (target R32F,
  format 13). Encoding 3, *colour snapshot*, copies a colour image instead; it is
  specified in [colour-snapshot.md](colour-snapshot.md), and the rules below apply to encodings 1
  and 2.

The step writes every texel `(x, y)` of the target, `0 ≤ x < width`, `0 ≤ y < height` of the
target, from the source pixel `(x, y)` (both images' origins are the top-left texel, row 0 the
guest's row 0):

- packed Z24S8, with `z = Z24(d)`: red `z[15:8]`, green `z[7:0]`, blue 0, alpha `z[23:16]`, as
  8-bit unsigned normalised values. These are the A8R8G8B8 lanes above stored the way
  [texture-upload.md](texture-upload.md) stores every A8R8G8B8 texture (red in red, …, alpha in
  alpha), so the descriptor's remap and controls apply to the derived image unchanged;
- normalised depth: red `clamp(d, 0, 1)`, NaN → 0.

Rules (the validator refuses the packet as a whole otherwise):

1. At most 16 steps; `encoding` is 1, 2 or 3 ([colour-snapshot.md](colour-snapshot.md)); `flags` and `reserved` are zero; steps are sorted by
   `before_pass`, which is at most `pass_count`. Passes and steps together are at most 16 (the
   native pass limit), since each step runs as one native pass.
2. The source is a 2D, single-sample, one-mip, one-layer image of a depth format. If it is an
   import, its requirement includes the depth plane (`required_initialized_planes` bit 2), so the
   host certifies its contents. An owned source must have been written by an earlier pass (the
   scene builder refuses an uninitialised read).
3. The target is an owned image without bytes or layout (a fresh attachment), of the encoding's
   format, no larger than the source in either dimension, and not the source.
4. Each target is the target of exactly one step. No pass uses a target as an attachment, and no
   draw in a pass before `before_pass` samples it.
5. The packet's programs are in the backend's language; a step adds no program the caller writes.

**State.** The source moves from depth attachment (or its imported state) to depth read-only
shader access for the step, and back when a later pass attaches it. The target goes from
undefined to colour attachment for the step, then to shader-read for every later sampler. These
are the transitions every backend already makes between passes; a step adds no new kind.

**Backends.** A step is run as one internal pass: a full-screen triangle into the target, whose
fragment program reads the source's depth aspect with a nearest, non-comparison sampler at the
target pixel's centre and writes the encoding. The internal programs are authored once
(`shaders/render_frontend/depth_colour_*.wgsl`) and translated at build time to MSL and SPIR-V.
Metal and Vulkan run it. D3D12 refuses a packet with steps as *unsupported* (-2) before any queue
effect. A step's pass is not a packet pass: it has no item, no source identity, no query, no
depth bounds and no stencil; it is not counted in receipts.

## Edge cases and errors

- A depth request whose descriptor is not linear, or whose classification is unsupported: the
  planner declines (no step is planned).
- Source pixels outside the target's extent are not read. A host depth allocation larger than the
  descriptor's `IMAGE_RECT` (grown to the canvas) is read from its top-left corner.
- NaN, negative and above-one host values: as in `Z24`.

## Tolerance

- Packed Z24S8: exact. Every texel is `Z24(d)` of the value the GPU reads, which for D32 and
  D32S8 is the stored float itself (nearest sampling at a texel centre returns it unchanged).
  The internal program evaluates `Z24` with integer arithmetic on the float's bits, so it does not
  depend on the GPU's float rounding.
- Normalised depth: the stored host value, not its 24-bit quantisation: at most `2^−25` from the
  hardware's value for a value in [0, 1]. **Consequence:** a depth comparison whose reference lies
  within `2^−25` of a stored depth can resolve the other way than on hardware. Such a pixel's
  shadow term flips at a depth difference far below one 24-bit step; no visible effect is expected.
- The runtime the game runs on today has the same two properties (zero stencil, unquantised depth
  snapshot).

## Synthetic test vectors

`Z24` of host float bits (hex):

| `d` bits | `d` | `Z24(d)` |
| --- | --- | --- |
| `00000000` | 0 | `000000` |
| `3F800000` | 1 | `FFFFFF` |
| `3F000000` | 0.5 (a tie: 8388607.5) | `800000` |
| `3E800000` | 0.25 | `400000` |
| `3F7FFFFF` | 1 − 2^−24 | `FFFFFE` |
| `3F7FFFFE` | 1 − 2^−23 | `FFFFFD` |
| `3F2AAAAB` | ≈ 0.6666667 | `AAAAAA` |
| `3C23D70A` | ≈ 0.01 | `028F5C` |
| `33800000` | 2^−24 | `000001` |
| `33000000` | 2^−25 | `000000` |
| `00000001` | smallest subnormal | `000000` |
| `BF800000` | −1 | `000000` |
| `80000000` | −0 | `000000` |
| `7FC00000` | NaN | `000000` |
| `7F800000` | +∞ | `FFFFFF` |
| `40000000` | 2 | `FFFFFF` |

Packed texels (derived image channels red, green, blue, alpha, as bytes):

1. `d = 0.25`: `z = 0x400000` → `(00, 00, 00, 40)`.
2. `d` bits `3F2AAAAB`: `z = 0xAAAAAA` → `(AA, AA, 00, AA)`.
3. `d` bits `3C23D70A`: `z = 0x028F5C` → `(8F, 5C, 00, 02)`. The unit's input lanes (alpha, red,
   green, blue) are `(0x02, 0x8F, 0x5C, 0x00) / 255`, and `(2 · 65536 + 0x8F · 256 + 0x5C) /
   (2^24 − 1) ≈ 0.0099999998`.
4. `d = 1`: `(FF, FF, 00, FF)`.

The same word through guest memory: `z = 0x123456`, stencil `0x78` is stored as bytes
`12 34 56 78`; read as A8R8G8B8 its lanes are alpha `0x12`, red `0x34`, green `0x56`, blue `0x78`.
The derived image gives the same lanes with blue 0.

Normalised: `d = 0.25` → red `0.25`; `d = −0.0` → `0`; NaN → `0`; `d = 2` → `1`.

Validator (each a whole-packet refusal unless stated): a step whose source is RGBA8; whose target
is an import, has bytes, or has the other encoding's format; whose target is larger than the
source; two steps with one target; a target used as a colour attachment by any pass, or sampled
by a pass before `before_pass`; an imported source whose requirement lacks the depth plane;
`before_pass > pass_count`; unsorted steps; 16 passes plus one step. Accepted: a target sampled
by the pass at `before_pass` and later; a target that is the packet output.

## Open questions

1. Whether the lighting, fog or downsample programs read the blue (stencil) lane of the packed
   alias. If one does, the derived image needs the stencil plane, which no backend reads yet.
   PC capture: none needed for a decision; the translated programs' sampled lanes can be listed
   from the program translator's output for registry entries `0x4B` (lighting), the fog entries
   and `0xE` (downsample) without running the game.
2. The 2.12 contents of the descriptors at renderer `+0x3120`, `+0x3140` and `PARAMS+0x1530`, and
   of the records at renderer `+0x2CB8` and `+0x2BAC` that own them, are inferred from v1.0
   frames. PC capture: in one owned 2.12 window, log those 32-byte and 84-byte blocks from the
   held copy (the window already copies the renderer object), and the depth format the runtime
   chose for the device.
