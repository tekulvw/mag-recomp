# Guest texture upload

## Scope

How the frontend turns one RSX texture descriptor and the guest memory it names into an owned
packet image: the storage layout of the texels (location, offset, linear or swizzled rows, block
compression, mip chain, cube faces) and the conversion of each texel into a packet image format.
Everything here is RSX hardware interface behaviour (the public GCM texture format) plus the
frontend's own policy for what it declines. Nothing is build-specific.

Out of scope: sampling controls, component remap and samplers
([texture-unit-controls.md](texture-unit-controls.md)), which guest records bind a descriptor
([material-sources.md](material-sources.md)), and render-target textures, which are imported,
never uploaded (`v212_main_targets`).

Sources: the public GCM texture interface (descriptor words, format codes, swizzled and linear
layouts, mip chains and cube faces). The pinned ps3recomp runtime's texture layout code was
consulted, not copied, for two layout facts it shares with the hardware interface: cube faces start
on 128-byte boundaries and block-compressed data is never Morton-ordered. The format table below is
our own arrangement of the public format codes.

## Inputs

- The compact descriptor `w[0..7]` of [texture-unit-controls.md](texture-unit-controls.md).
- A read-only view of guest memory and the GCM address map that turns an RSX location and offset
  into guest addresses (`rsx_location`).
- A byte limit for the source span and for the decoded image.

Fields:

| Field | Source | Meaning |
| --- | --- | --- |
| `offset` | `w[0]` | byte offset of face 0, level 0 in its location |
| `location` | `w[1] & 3` | 1 local video memory, 2 main memory; other values decline |
| `cube` | bit 2 of `w[1]` | six faces |
| `border colour` | bit 3 of `w[1]` | set: edges use the border colour register; clear: the image carries border texels |
| `dimension` | `(w[1] >> 4) & 0xf` | 1, 2 or 3 |
| `format` | `(w[1] >> 8) & 0xff` | format byte; `base = format & 0x9f` |
| `linear` | bit 5 of `format` (`0x20`) | rows are stored in order; clear means swizzled |
| `levels` | `w[1] >> 16` | mip levels stored |
| `width`, `height` | `w[6] >> 16`, `w[6] & 0xffff` | level-0 size in texels |
| `pitch` | `w[7] & 0xfffff` | bytes between rows of a linear level 0 |
| `slices` | `w[7] >> 20` | depth of a 3-D image |

Bit 6 of `format` (unnormalised coordinates) changes sampling, not storage, and is ignored here.

## Admission

The checks run in this order; the first failure is the decline.

1. `location` is 1 or 2 (`Location`).
2. Bit 3 of `w[1]` is set (`BorderTexels`): an image with stored border texels has a different
   layout, which this specification does not cover.
3. `dimension` is 2 (`Dimension`) and `slices` is 0 or 1 (`Slices`).
4. `base` is a depth format `0x90..=0x93` (`DepthFormat`) or not in the format table below
   (`Format`).
5. `width` and `height` are in `1..=4096` (`Extent`); a cube is square (`CubeNotSquare`).
6. `levels` is between 1 and `floor(log2(max(width, height))) + 1` (`Levels`). The packet image
   has exactly `levels` levels; no count is clamped.
7. Layout (below): a swizzled image has power-of-two sides (`SwizzledNonPowerOfTwo`); a linear
   uncompressed image has one level (`LinearMipChain`) and a pitch of at least one packed row
   (`Pitch`); a compressed image's pitch is 0 or one packed block row (`Pitch`).
8. `offset` is below `2^31` and the whole source span fits its location (`SourceRange`).
9. The source span and the decoded size are within the limit (`Budget`).
10. The span reads completely (`Unreadable`).

## Layout

Level `n` is `max(1, width >> n)` by `max(1, height >> n)` texels.

**Block-compressed formats** (`0x86`, `0x87`, `0x88`) store each level as rows of 4×4 blocks,
left to right and top to bottom, `ceil(w / 4) · ceil(h / 4)` blocks of 8 or 16 bytes. They are
never Morton-ordered, whatever the linear bit says. Levels follow each other without padding.

**Swizzled uncompressed images** (linear bit clear) store each level in Morton order: the texel
`(x, y)` of a `2^a × 2^b` level is at index `i` (times the texel size), where `i` takes the bits
of `x` and `y` alternately from the least significant end, `x` first, while both have bits left,
then the remaining bits of whichever axis is longer. The pitch is not used. Levels follow each
other without padding, each `w · h · texel bytes`.

**Linear uncompressed images** store `height` rows `pitch` bytes apart, `width · texel bytes` of
each row being texels. Only one level is admitted: whether a linear level below 0 keeps level 0's
pitch or is packed at its own width is not settled, so a linear chain declines instead of
choosing.

**Faces.** A face's data `D` is the sum of its level sizes (`pitch · height` for a linear
level). A cube stores six complete faces in the order +X, −X, +Y, −Y, +Z, −Z, face `k` starting
at `offset + k · align(D, 128)`. The source span is `5 · align(D, 128) + D` for a cube and `D`
otherwise.

Main-memory offsets are RSX I/O offsets, read through the I/O page map; local offsets are read
from the local-memory mapping (`rsx_location`).

## Formats

Guest multi-byte values are big-endian. Packet formats are the packet image codes of
`scene-plan.md` §8.

| `base` | Guest format | Bytes | Packet format | Conversion |
| --- | --- | --- | --- | --- |
| `0x81` | B8 | 1 | R8 (4) | the byte |
| `0x82` | A1R5G5B5 | 2 | RGBA8 (1) | 16-bit value `v`: A = bit 15, R = bits 14..10, G = 9..5, B = 4..0 |
| `0x83` | A4R4G4B4 | 2 | RGBA8 | A = bits 15..12, R = 11..8, G = 7..4, B = 3..0 |
| `0x84` | R5G6B5 | 2 | RGBA8 | R = bits 15..11, G = 10..5, B = 4..0, A = 255 |
| `0x85` | A8R8G8B8 | 4 | RGBA8 | bytes A, R, G, B stored as R, G, B, A |
| `0x86` | DXT1 | 8 per block | BC1 (6) | blocks unchanged |
| `0x87` | DXT2/3 | 16 per block | BC2 (7) | blocks unchanged |
| `0x88` | DXT4/5 | 16 per block | BC3 (8) | blocks unchanged |
| `0x8b` | G8B8 | 2 | RG8 (5) | the two bytes in memory order |
| `0x94` | X16 | 2 | R16 (9) | one 16-bit value |
| `0x95` | Y16_X16 | 4 | RG16 (10) | two 16-bit values in memory order |
| `0x97` | R5G5B5A1 | 2 | RGBA8 | R = bits 15..11, G = 10..6, B = 5..1, A = bit 0 |
| `0x9a` | W16_Z16_Y16_X16_FLOAT | 8 | RGBA16F (11) | four halves in memory order |
| `0x9b` | W32_Z32_Y32_X32_FLOAT | 16 | RGBA32F (12) | four floats in memory order |
| `0x9c` | X32_FLOAT | 4 | R32F (13) | one float |
| `0x9d` | D1R5G5B5 | 2 | RGBA8 | as A1R5G5B5 with A = 255 |
| `0x9e` | D8R8G8B8 | 4 | RGBA8 | as A8R8G8B8 with A = 255 |
| `0x9f` | Y16_X16_FLOAT | 4 | RG16F (14) | two halves in memory order |

A multi-byte value is written little-endian, component by component, in the order stored. DXT1,
DXT2/3 and DXT4/5 blocks are bit-identical to BC1, BC2 and BC3 blocks, so they are not touched.
An n-bit field `f` widens to 8 bits by bit replication (`f` shifted to the top, its high bits
repeated below), which maps 0 to 0 and the maximum to 255. A one-bit alpha is 0 or 255.

Every other `base` declines (`Format`), including HILO8 (`0x98`, `0x99`), R6G5B5 (`0x8f`) and the
packed `0x8d` and `0x8e` formats. The channels a sampler then presents (the input lanes) are
[texture-unit-controls.md](texture-unit-controls.md)'s; this specification only fixes which
packet channel each stored component goes to.

## Output

An owned image: the packet format, dimension 2 (or cube, 6 layers), `width × height`, `levels`
levels, one sample, and one subresource per (layer, level) in layer-major, level-minor order.
Each subresource holds the level's texels row by row with no padding: `ceil(w / 4)` blocks of a
block row for a compressed format, `w` texels otherwise.

## Cache identity

Decoding is a pure function of the storage words `w[0], w[1], w[6], w[7]` and the bytes of the
source span. A decoded image may be reused for a later request only when:

- the storage words are equal and the source bytes are byte-for-byte equal (a digest only picks
  the candidates to compare); or
- the storage words are equal and the guest write watch vouches that the span has not been
  written since the reused image's bytes were read (an allocation and version the watch issued).

An address, a descriptor alone, a frame counter or the sampling words never prove reuse. A
lookup that has to read and compare because no version is available is counted as a snapshot
read.

## Edge cases

- A 1×1 or 2×2 compressed level is one block.
- A non-square swizzled level keeps interleaving until the shorter axis runs out of bits.
- A request whose source span overlaps a render target is not uploaded: the render target's
  content lives in the renderer, not in guest memory.

## Tolerance

Every output except the widened fields is an exact copy of guest bits. A widened field is within
one 8-bit step of `f · 255 / (2^n − 1)`.

## Synthetic test vectors

1. `w[1] = 0x0001_8529` (A8R8G8B8, swizzled, 2-D, border colour, local), `w[6] = 0x0004_0002`
   (4 × 2), texels numbered `t = x + 4y`, stored with bytes `(t, 0x10 + t, 0x20 + t, 0x30 + t)` as
   A, R, G, B. Morton index of `(x, y)`: `(0,0)→0, (1,0)→1, (0,1)→2, (1,1)→3, (2,0)→4, (3,0)→5,
   (2,1)→6, (3,1)→7`. Output row 0: texel 0 is `(0x10, 0x20, 0x30, 0x00)`, texel 2 is
   `(0x12, 0x22, 0x32, 0x02)`, read from index 4.
2. The same image linear (`w[1] = 0x0001_a529`) with `w[7] = 0x0000_0020` (pitch 32): rows 32
   bytes apart, 16 bytes of texels each.
3. DXT1 (`0x86`) 8 × 8, 4 levels: level sizes 32, 8, 8, 8 bytes; source span 56.
4. A swizzled A8R8G8B8 cube 4 × 4 with 3 levels: `D = 64 + 16 + 4 = 84`, face stride 128,
   span `5 · 128 + 84 = 724`; face 2, level 1 starts at `256 + 64`.
5. R5G6B5 `0xf800` gives `(255, 0, 0, 255)`; `0x07e0` gives `(0, 255, 0, 255)`; `0x0841` gives
   `(8, 8, 8, 255)`.

## Open questions

- Whether a linear level below level 0 keeps level 0's pitch. Until settled, linear chains
  decline.
- The stored layout of images with border texels (bit 3 of `w[1]` clear). Declined.
- G8B8's byte order is kept as stored; a differential test against the RSX reference should
  confirm which stored byte the sampler presents as red.
- Swizzled images with sides that are not powers of two decline; whether the hardware treats them
  as linear is not settled here.
