# Colour snapshots

## Scope

A native draw must never sample its own colour attachment. Some producers read the colour of the
surface they write: fog's first draw writes the current Main surface and, when its program samples
unit 0, reads that surface's colour ([main-fog.md](main-fog.md), "Scene-colour feedback"). The
packet gives such a draw a *colour snapshot*: a copy of the colour image taken after every earlier
pass and immediately before the pass that writes it. The draw samples the copy, and its pass
attaches the original.

This document specifies the snapshot as a packet step, an encoding of the ABI5 step record
[depth-as-colour.md](depth-as-colour.md) introduced ("The packet step"), and how the Main packet
builder plans one. Applies to retail v1.0 and 2.12; it involves no guest data.

Out of scope: when a producer needs a snapshot (each producer's document says), and sampler state
([texture-unit-controls.md](texture-unit-controls.md)): the snapshot holds the image's texels, and
the descriptor's controls (gamma decode, remap, filtering) apply to it as they would to the
original.

## Inputs

- A packet colour image (the *source*): a 2D, single-sample, one-mip, one-layer image of a colour
  format whose texels a shader reads as floating-point values: RGBA8 (packet format 1), BGRA8 (3),
  R8 (4), RG8 (5), R16 unorm (9), RG16 unorm (10), RGBA16F (11), RGBA32F (12), R32F (13) and RG16F
  (14).
- The pass position: the index of the packet pass the snapshot comes before.

## Outputs

A fresh owned image (the *target*) of the source's format, holding the source's texels as they are
after every earlier pass and step.

## Behaviour

### The packet step

A step with `encoding` 3, *colour snapshot*, copies texels instead of deriving them:

- `source_image` is a colour image as in "Inputs";
- `target_image` is a fresh owned image with the source's packet format, no larger than the source
  in either dimension, and not the source;
- every texel `(x, y)` of the target, `0 ≤ x < width`, `0 ≤ y < height` of the target, is the
  source's texel `(x, y)`, both images' origins being their top-left texel.

The other rules of the step record are those of [depth-as-colour.md](depth-as-colour.md), "The
packet step", with the source's kind changed: rule 1 (count, sorting, `flags` and `reserved`
zero, the shared limit of 16 passes and steps), rules 3 to 5 (the target is fresh, made once,
attached by no pass and sampled by no pass before the step; no program the caller writes). For
rule 2, the source is a colour image: if it is an import, its requirement includes the colour
plane (`required_initialized_planes` bit 1), so the host certifies its contents; an owned source
must have been written by an earlier pass or step.

A source may be the target of an earlier step. Steps with the same `before_pass` run in table
order.

**State.** The source moves from colour attachment (or its imported state) to shader read for the
step, and back when a later pass attaches it. The target goes from undefined to colour attachment
for the step, then to shader read for every later sampler, as for the other encodings.

**Backends.** As for the other encodings: one internal pass, a full-screen triangle into the target
whose fragment program reads the source with a nearest, non-filtering sampler at the target
pixel's centre and writes the value read. The program is authored once
(`shaders/render_frontend/colour_snapshot.wgsl`) and translated at build time. Metal and Vulkan
run it; D3D12 refuses a packet with steps.

### In the Main packet builder

When a producer draw samples the colour image of the surface it writes, the builder:

1. adds a snapshot step whose source is that bound colour image, at the full size of the image,
   before the draw's pass;
2. binds the sampling unit to the snapshot instead, with the unit's own view and sampler;
3. attaches the original colour image to the draw's pass as usual.

Each such draw gets its own snapshot, taken at its own position; snapshots are never shared
between draws, because the surface changes between them. A draw that samples the colour of a
surface it does not write samples the bound image through an ordinary view. A draw that cannot
have a snapshot (no colour image bound for the surface) declines, as the producer documents
require.

## Edge cases and errors

The validator refuses the whole packet, as for any step rule, when the source has a depth format
or a format outside the list, an import source's requirement lacks the colour plane, the target's
format differs from the source's, or the target is larger than the source.

## Tolerance

The copy is exact for every unorm format (an 8- or 16-bit unorm value read as a float and
written back to the same format is the same value) and for RGBA16F, RG16F, R32F and RGBA32F
(read and written at full precision), except that a NaN may come back as another NaN.

**Consequences of non-bit-exact output.** A NaN in a floating-point colour target may change its
payload in the snapshot. No producer reads NaN payloads.

## Synthetic test vectors

1. **Copy.** A 64×32 RGBA8 source whose texels differ by position, a 48×24 target, one step:
   every target texel equals the source texel at the same position.
2. **Chained.** The target of a packed depth-colour step is the source of a snapshot before the
   same pass: the snapshot holds the derived texels.
3. **Refusals.** Each refuses the packet: a D32S8 source; a BC1 source; a target in another
   format (R32F from RGBA8); a target larger than the source; an imported source whose
   requirement names only the depth plane; a target that a pass attaches.
4. **Main builder.** A producer draw into surface S whose program samples unit 0 bound to S's
   colour: one step (encoding 3, source S's colour image, `before_pass` the draw's pass index),
   and the draw samples the step's target, never its pass's colour attachment.

## Open questions

None beyond [main-fog.md](main-fog.md), open question 2 (a program that reads neighbouring
pixels while the original hardware observed partial writes).
