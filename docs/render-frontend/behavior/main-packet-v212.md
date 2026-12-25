# Retail 2.12 Main packet admission

This specifies the host handoff after scene planning. Its inputs are the owned scene described by the scene plan, the translated programs described by program-compilation.md, and the public worker ABI. It establishes no new guest behaviour. In particular, it gives no new group or deformation permission.

A Main window can repeat one material and fetch layout over thousands of draws. Each consumer must see the same bytes, offsets relative to its slice, resource contents, exact state, program interface, ordering and source identity as in the uncompressed plan. Preserve all steps, import keys, image operations and omissions. Number identical programs and pipelines once in order of first use. Identity includes every declared binding, code, entry and all state including floating point bits. Remap program references before comparing pipelines. Never fold a distinct program or pipeline to fit a limit.

For immutable uploaded buffer data, concatenate whole payloads with zero padding. Keep generated destinations and dependencies distinct. Rebase each read onto the corresponding subrange with checked arithmetic, preserving its length and the alignment required for that use, including 256-byte uniform alignment. Reject invalid references or ranges. Do this only for 2.12 Main before submission. The usual packet size, object count, unique pipeline, device and resource checks still apply. Reject excess rather than truncate.

For the Vulkan packet experiment only, compile the unique translated HLSL stages on the CPU before reservation with the existing owned program compiler and binding convention. Stage, entry, attribute locations, buffer slots and extents, texture shapes and sampling must agree with the supplied interface. Unused declarations can survive optimization. An undeclared requirement or incompatible type declines the window. Use the compiler's Vulkan binary and entry, preserve the existing viewport convention and avoid any additional position change. Keep compiler reuse bounded. Supply whole, suitably aligned 32-bit words through the synchronous ABI copy. No compiler or device pointer may depend on guest or planner storage after its borrow ends.

Malformed or unsupported input, compilation errors and representational overflow are visible preparation failures. Admission alone establishes neither submission nor completion. Qualify with synthetic large repeated plans, distinct state, real compilation and ABI validation, and incompatible input. Live output still requires a same-view comparison and a successful device receipt.

## Depth bounds and writable Main depth

The group transitions in main-group-transitions.md carry depth writes from Main's
defaults through group 1 into group 3. Group 3 also enables depth bounds. The test
uses the depth already stored at the fragment, including earlier draws, before the
current fragment can write. Preserve the pass, ordered draws, independent write
enable, comparison, and per-draw ranges.

A Vulkan or D3D12 pipeline with a verified native depth-bounds test on its actual
owner can do this directly. An unconfirmed or unsupported feature must refuse the
pipeline explicitly. Loading a valid depth plane is still required. Keep the existing
bounds range and stencil checks. Ordinary sampling of an attached plane, including
an alias of an imported resource, remains invalid.

The stored-depth variant in program-compilation.md uses an immutable pre-pass
snapshot on Metal. It requires the entire pass to leave depth unwritten. A write
anywhere in that pass makes the snapshot unsuitable and must give a named refusal,
including a write by a draw without bounds. An unknown test implementation has no
permission to use live depth. Never drop the test or the write to make a pass fit.

## Repeated descriptors and allocation

Number every distinct descriptor by its first occurrence within the packet.
A recurring vertex/fragment pair or adjacent equal pipeline can take its prior
number after an exact comparison using the same key as the full table. A miss
must search the full table. View image mismatches may reject a candidate early.
Compare every sampler field including the exact float bits. No identity survives
the packet. Reserving the final immutable byte count up front must leave every
offset, zero gap, payload and independent produced allocation unchanged.

## Per-draw vertex constants

Take a fresh snapshot of all 512 vertex rows, including which are known, at
each draw. Validate the shader's reads before emission, even on a translation
hit. An unknown required row declines. In the fixed 8192-byte prefix each
known row contributes its four little-endian words and every absent row is
zero. Preserve bit patterns, including signed zero and non-finite values.
Append the same viewport and conditional current-attribute rows as specified
in program-compilation.md. No snapshot is cached or shared between draws.
