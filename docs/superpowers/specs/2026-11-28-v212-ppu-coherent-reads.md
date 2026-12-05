# Retail2.12 engine coherent inline reads

The reviewed SDK reader fix serializes previously marked MFC publication lines.
The pinned e019 PPU generator also emits inline and raw reads; those must join
that ownership protocol. Keep the generator role and v1 behavior unchanged.

Apply an explicitly selected, exact-image header postpass to the engine only.
Normal marked reads fail the existing inline-fast-path predicate and reach the
SDK out-of-line reader. Marked raw scalar reads use the standalone raw-copy API;
a marked raw quadword uses one16-byte call. Unmarked paths and all raw stores
retain their original code. Cross-line reads remain piecewise. A helper error
fails closed. PACE and firmware headers are outside this initial coverage.

A canonical profile binds the exact engine/header preimage, generic fragment
identities, postimage, transform source and published SDK semantic component.
The SDK semantic source hashes are independent of the actual whole-SDK candidate
revision/tree/framework validation. No runtime/lifter allowlist is expanded.

Generation applies the selected profile before output hashes. A separate fresh
copy operation verifies every existing output, preserves all CPP bytes and
nonlocal/movie reviews, then changes only the header and provenance. Validation
requires the canonical transform and matching SDK capability before building or
running a201 engine; normal875 and v1 remain baseline paths.

Synthetic tests cover source/provenance tamper, exact format/census, all scalar
widths, marked/unmarked and diagnostic paths, raw/quadword routes, ownership,
partial real-MFC publication, and unchanged source outputs. Runtime acceptance
requires a separate bounded owned run; no game payload belongs in this change.
