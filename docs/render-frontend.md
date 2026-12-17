# Portable Rust rendering frontend

The frontend is developed on main and remains opt-in; main keeps its proven rendering defaults
unchanged. `mag-render` owns the portable scene graph and lifetime accounting;
`mag-render-abi` provides the independent C-compatible transport types. `mag-render-programs`
compiles owned game programs into native stages, and `mag-render-native` owns the Metal, Vulkan
and D3D12 command encoders on a borrowed host device. The optional CMake build and client worker
are integration infrastructure; enabling a build does not establish source coverage, suppress
original work or prove game performance.

The approved architecture, and the direction later measurements set for it, are in
[render-frontend/architecture.md](render-frontend/architecture.md). The responsibilities the
frontend must take over, how removal of original work is proven, and the proposed acceptance
gates are in [render-frontend/acceptance.md](render-frontend/acceptance.md).

The intended replacement covers render-only preparation across world, depth, shadow, auxiliary,
effect and UI passes. Acceptance requires complete coverage, independent evidence that targeted
original work no longer executes, preserved output and behavior, and sustained 60 newly rendered
frames per second in representative real matches on declared macOS, Windows and Linux hardware.
Synthetic tests, repeated presentations and CPU diagnostic timings do not establish that result.
Original-program verification (differential tests against the original program) remains outside
this public repository.

Design notes on the adapter's Main path (chunked planning, early completion and the torn-capture
re-commit, capture preservation, state-first and its latency budget, streaming Main's encode, the
FIFO thread and the native worker) and the conclusions of each measured round are in
[render-frontend/design](render-frontend/design/README.md).

## Game adapter

The adapter reads the game's render sources from guest memory and turns them into owned scenes for
the frontend. Its publishable parts move into `crates/mag-render-adapter-core` (guest reads and
RSX state) and `crates/mag-render-adapter-scene` (source capture, caches and geometry decoding,
calling `crates/mag-render-behavior` where a clean-room rule exists) step by step; the
rest stays in a separate checkout until it meets the rules below. A part is publishable when it
depends only on public interface facts (RSX method layout, the guest data-structure layouts needed
to read and write guest memory, hardware number formats) and on behaviour written in our own words
under [the reimplementation method](native-graphics-reimplementation-method.md). Code organised
around the original program's functions, call order, stack frames, local-store layout or register
use is not publishable, whatever its comments say; it is re-specified and reimplemented first.
Identities that verify inputs, including generated-function hashes keyed by address, are allowed
(see `AGENTS.md`).

The crates have no game content and need no game files to build or test. Nothing in them runs unless
a host calls it, and its per-frame entry points also check a master switch that is off by default:
set `MAG_RENDER_ADAPTER=1`, or call `mag_render_adapter_enable()` before the first frame, to turn
it on. A build that does not link the crate, or links it without turning the switch on, renders
exactly as before.

```sh
cargo fmt --manifest-path crates/mag-render-adapter-core/Cargo.toml --check
cargo clippy --manifest-path crates/mag-render-adapter-core/Cargo.toml --all-targets --locked -- -D warnings
cargo test --manifest-path crates/mag-render-adapter-core/Cargo.toml --locked
cargo fmt --manifest-path crates/mag-render-adapter-scene/Cargo.toml --check
cargo clippy --manifest-path crates/mag-render-adapter-scene/Cargo.toml --all-targets --locked -- -D warnings
cargo test --manifest-path crates/mag-render-adapter-scene/Cargo.toml --locked
```

### Source hooks

The adapter learns when the original engine configures, fills and submits its render work through
observer hooks in the lifted PPU sources. `tools/render_hooks/prepare.py` copies a complete engine
lift to a new directory and adds the hooks of the chosen stages:

| Stage | Observes | Compile guard |
| --- | --- | --- |
| `configuration` | Shadow configuration manager init and shutdown | `MAG_RENDER_ADAPTER_CONFIGURATION` |
| `shadow-view` | the Shadow view-corner helper (needs `configuration`) | `MAG_RENDER_ADAPTER_SHADOW_VIEW` |
| `update-loop` | which accepted engine update a thread's render work belongs to | `MAG_RENDER_ADAPTER_UPDATE_LOOP` |
| `cohort` | retained visibility cohort ownership and publication (needs `configuration` and `update-loop`) | `MAG_RENDER_ADAPTER_COHORT` |
| `ui-handoff` | the UI packet writers at the pre-UI boundary (needs `cohort`) | `MAG_RENDER_ADAPTER_UI_HANDOFF` |
| `controls` | the game controls adapter's seams ([native-controls.md](native-controls.md)); not a render stage | `MAG_GAME_CONTROLS_HOOKS` |

```sh
python3 tools/render_hooks/prepare.py --base generated/retail-v1.0/mage_g-ctr64 \
  --output generated/retail-v1.0/mage_g-render --stage configuration --stage update-loop --stage cohort
```

Each stage pins the functions it changes, and the callees it relies on, inline by address to the
SHA-256 of the complete lifted body and to the lifted file that holds it. The pins identify the
output of the PPU lifter pinned in `profiles/framework.json` (`LIFTER_REVISION` in
`tools/render_hooks/common.py`), and the base lift's provenance must name that revision. Every pin
and every seam is re-checked when a stage is applied; any mismatch refuses the whole preparation
and writes no output. After a lifter pin change, regenerate the tables with
`prepare.py --print-pins <unprepared lift>`, review them and commit them with the pin change.

Retail 2.12 has its own tool, `tools/v212_render_hooks.py`, with 2.12 pins and seams for the
configuration, shadow-view, update-loop and cohort stages; its status is in
[render-frontend/retail-v2.12.md](render-frontend/retail-v2.12.md).

The update function carries `update-loop`, `cohort` and `controls` hooks. Each of those stages
declares it shared and pins it identically, and checks its pin with every other stage's hooks
removed.

The `controls` stage differs from the render stages in one respect: with its guard on, the adapter
may answer at three kinds of seam (the two assist queries and the control recognition step), and
the hooked function then returns early or continues at a named label, so that original step does
not run. With the guard off it is the original program like every other stage.

Hooks only add lines, each under its stage's compile guard. Removing them restores every original
body byte for byte, which the tool checks before writing. Every original call, drain, guest write
and return is kept, so a prepared lift compiled without the guards is the original program. Hooks
name original seams (a function's address, a call's return address, the register that holds a
value at that seam) only to identify where to observe, as `tools/occlusion_store_hooks.py` does;
they never reproduce original behaviour. The prepared provenance keeps every base field, updates
the hashes of the rewritten sources and adds a `render_adapter_hooks` record that names the stages
and the SHA-256 of each hook tool file.

## Build the optional library

Use the exact Rust version and components recorded in `rust-toolchain.toml`. The frontend and
`mag-input` remain separate Cargo packages and CMake options. Install the pinned toolchain and
fetch locked dependencies before the first enabled build:

```sh
rustup toolchain install 1.99.0 --profile minimal --component rustfmt --component clippy
cargo fetch --manifest-path crates/mag-render/Cargo.toml --locked
```

Add `-DMAG_RENDER_FRONTEND_RUST=ON` to the existing CMake configure command from
[BUILDING.md](../BUILDING.md). The option defaults to `OFF`. With it off, CMake performs no
frontend Cargo or rustc lookup, creates no Rust rendering target, and adds no frontend receipt
entries. Existing rendering and input defaults remain in effect.

With the option enabled, `cmake/MagRender.cmake` builds the actual `mag-render` static library with
`--lib --release --locked --offline`, using an isolated `rust-render` directory under the CMake
build tree. A missing pinned toolchain or cached dependency is a build error. Cross-compilation
is currently rejected; native macOS, Windows MSVC and Linux builds are the supported build routes.
The library target propagates the public header and platform system libraries to its consumer.
This option currently uses the source CMake route. Installer source staging and installer recipes
do not yet support enabling the frontend; their existing default configuration remains off.

Receipts add seven extension inputs: `rust-render-sources`, `rust-render-manifest`,
`rust-render-lock`, `rust-render-toolchain`, `rust-render-build`, `rust-render-header`, and
`rust-render-library`. They bind the source, dependency lock, build recipe, C interface and linked
archive to the binary. This build provenance is separate from proof of rendering removal or GPU
completion.

### Build with the game adapter

`-DMAG_RENDER_ADAPTER=ON` (default `OFF`, needs `MAG_RENDER_FRONTEND_NATIVE=ON` and
`MAG_IMAGE=mage_g`) links the adapter crates and the bridges its source hooks call. Point
`RECOMP_DIR` at a lift prepared by `tools/render_hooks/prepare.py` (see
[Source hooks](#source-hooks)) and fetch the link crate's dependencies once:

```sh
cargo fetch --manifest-path crates/mag-render-adapter-link/Cargo.toml --locked
```

Cargo then builds `crates/mag-render-adapter-link`, one static library that holds
`mag-render-native` and `mag-render-adapter-core` from this checkout, in place of the native
frontend library. Two Rust static libraries in one executable would each carry the standard library
and clash at link time.

| Option | Adds | Status |
| --- | --- | --- |
| `MAG_RENDER_ADAPTER` | configuration lifetime observer (`src/render_adapter`) | available |
| `MAG_RENDER_ADAPTER_SHADOW_VIEW` | Shadow view-corner observer | available |
| `MAG_RENDER_ADAPTER_COHORT` | update-loop identity, retained cohort observer and source copies (`src/render_adapter`); `PS3_RENDER_DEPTH_SOURCES=1` also copies depth sources | available; needs `cellGcmNativeReadLocatedRange` in the runtime's `libs/video/cellGcmSys.h` |
| `MAG_RENDER_ADAPTER_UI_HANDOFF` | native scene handoff before the UI (needs `COHORT`) | refused at configure: needs `libs/video/rsx_native_handoff.h`, which the pinned runtime lacks, and its bridge |
| `MAG_RENDER_ADAPTER_MAIN_SUBMISSION` | retail 2.12 lab only: the stage-1 Main flush submission hook and the host terminal I/O (needs `COHORT`); inert unless `MAG_RENDER_MAIN_CUTOVER=1` | lab only ([render-frontend/retail-v2.12.md](render-frontend/retail-v2.12.md#main-submission-lab-arm)); needs `cellGcm_native_handoff_ring_watch` |
| `MAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN` | lets that hook own Main's flush job (an empty Main: no packet yet) | lab only |
| `MAG_RENDER_ADAPTER_MAIN_SUBMISSION_PACKET` | in that owned path, plans Main's packet from the 2.12 Main window and commits it when the ring watch reports arrival; any decline keeps the empty Main (needs `MAIN_SUBMISSION_OWN`) | lab only ([render-frontend/retail-v2.12.md](render-frontend/retail-v2.12.md#packet-arm)) |

At configure time the option reads the `render_adapter_hooks` record in `RECOMP_DIR`. It refuses a
lift without the record, one prepared without an enabled stage, and one prepared by different
hook tools, by file set or by SHA-256. Only the lifted files the tool rewrote get the stage guards
and the bridge include directory, so the other generated translation units keep their compile
commands. Receipts add the bridges, every hook tool file, the adapter-core and link crate
sources, manifests and lock, and `cmake/MagRenderAdapter.cmake`; like every receipt extra they
record content hashes, not paths.

With the adapter on, `MAG_RENDER_ADAPTER_SEAM_TRACE=1` writes a bounded stderr record of each cohort
seam's registers, for qualifying a retail target's seam table
([render-frontend/retail-v2.12.md](render-frontend/retail-v2.12.md#seam-trace)).

The adapter also has a single runtime master switch, off by default: `MAG_RENDER_ADAPTER=1` in the
environment, or `mag_render_adapter_enable()` before the first frame. While it is off, every
bridge entry point that a hook reaches returns at once and the adapter's C entry points return
their "not ready" results, so an adapter build behaves like the original program.

With `MAG_RENDER_ADAPTER` off, CMake defines the options and does nothing else: it reads no lift
record, adds no source, definition, library or receipt entry, and builds the native frontend
library as before.

### Main's terminal I/O (retail 2.12 lab only)

`src/render_adapter/mag_render_terminal_io.{h,cpp}` is the host side of Main's terminal transport.
It hands the adapter's terminal writer (`mag_render_adapter_main_terminal`,
`crates/mag-render-adapter-scene/src/terminal_io_ffi.rs`) a versioned table of guest services:
word reads, writes and copies through the runtime's accessors, compare-exchange through its
load-reserve and store-conditional pair, the put word through the store that wakes the command
consumer, arm and publish through the runtime's ring hand-off
(`cellGcm_native_handoff_ring_arm` and `_ring_publish`), and, since host table version 2, the
runtime's ring watch (`cellGcm_native_handoff_ring_watch`). It cancels a hand-off it armed but did
not publish, and a watch whose run did not publish. The result says whether the guest saw nothing (declined, or waiting for the consumer
to free the ring span), the complete publication, or a final failure after a possible effect. The
entry point declines while the master switch is off. Only the retail 2.12 lab option
`MAG_RENDER_ADAPTER_MAIN_SUBMISSION` builds the bridge. `tests/test_render_terminal_io.py` compiles
it against stand-in headers, and the crate's `terminal_io_ffi` tests run the writer through the
table against a model ring.

Those writers model the retail v1.0 contract. For retail 2.12,
`crates/mag-render-adapter-scene/src/v212_stream_terminal.rs` writes what an owned material flush
run must leave behind ([material-flush-job-v212.md](render-frontend/behavior/material-flush-job-v212.md),
"What a skipped run must still produce"): the opening marker, the final report pair for Depth and
Main, the 128-byte terminal chunk with the wrap rule, and the publication in the recorded order. It
runs over the same `TerminalIo` services, and hands the run's position to the native pass with the
runtime's ring watch at its opening marker rather than the source-owned ring arm: a 2.12 cursor
can follow other writers' commands, and the arm admits only the writer state's next position
([main-cutover.md](render-frontend/design/main-cutover.md#the-ring-position)). Values the
specification gives only as recordings (the wrap threshold, the writer-state limit, the job-chain
wake, Main's counters and Depth's record values) are caller inputs. Its C entry points
(`crates/mag-render-adapter-scene/src/v212_stream_ffi.rs`) decode a run's root input and run one
owned run through the host table; the host side is `mag_render_terminal_io_run_v212`.

### Main's worker owner (built, not called yet)

`src/render_adapter/mag_render_main_owner.{h,cpp}` owns Main's native scene worker for one VM
lifetime ([main-cutover.md](render-frontend/design/main-cutover.md#interfaces-to-build), item 4).
Every adapter build compiles it. Nothing calls it yet, so it stays inert.

The owner:
- borrows and retains the host's device owner, then creates a scene-only worker on it
  (`mag_render_client_worker_create_scene_v2`), reporting which step failed and its status;
- reserves queue positions, with each import borrowed by surface key and bound at the reservation;
- commits a V3 scene packet into a reserved position, or declines or abandons it. Each ticket is
  used once, and a commit the worker definitely refuses is declined;
- drains terminal receipts into completion facts, synchronously or on a helper thread, never on
  the FIFO thread;
- ends the VM lifetime in this order: abandon outstanding positions, drain, close the worker, and
  release the owner. A second end is a no-op.

A positive (indeterminate) worker status is latched. After it the owner refuses further
reservations and commits, and it never retries or replays the operation. Every entry point returns
at once while the master switch is off. `stats()` counts every outcome.
`tests/test_render_main_owner.py` runs it against stand-ins for the worker and the host bridge.
The worker test `main_owner_sequence_through_the_c_abi` drives the same C ABI sequence.

## Synthetic verification

From the repository root, with CMake, Ninja, a native C++ compiler and the pinned Rust toolchain:

```sh
cargo fetch --manifest-path crates/mag-render/Cargo.toml --locked
cargo fmt --manifest-path crates/mag-render/Cargo.toml --check
cargo clippy --manifest-path crates/mag-render/Cargo.toml --all-targets --locked --offline -- -D warnings
cargo test --manifest-path crates/mag-render/Cargo.toml --locked --offline
python3 -m unittest tests.test_rust_render_build -v
python3 tools/check_public_tree.py
```

The C++ fixture stages a copy of the real crate and header, builds through the production CMake
module, and calls `mag_render_abi_version()` from the linked archive. It then changes the staged
ABI version and verifies that rebuilding changes the executable's result and both source and
library receipt hashes. A separate default-disabled fixture builds without any frontend crate,
header or toolchain file and with deliberately unavailable Cargo/rustc paths. No game, SDK, GPU,
account or runtime capture is required.

`.github/workflows/render-frontend.yml` runs Rust format, Clippy, unit/accounting tests and the
real link fixture on native macOS, Windows and Linux runners. It fetches only the locked Cargo
dependencies before offline checks and makes missing build tools an error. These jobs verify
portable source/build behavior; GPU rendering, live removal and match acceptance require their
own evidence. Integration-branch pushes also receive the existing project tests and public-tree
checks. The frontend workflow has read-only repository permissions and no installer or release
publication jobs. Releases remain a manual human decision after live-match review.


## Full-scene transport and native resources

`src/mag_render_scene_packet.h` preserves packet ABI1 and adds ABI2 for an explicit viewport per
pass and dimensionality per sampled image view. The persistent worker copies complete packets
before acknowledging CPU queue admission; GPU completion and physical presentation remain
separate events. `mag_render_client_worker_create_scene` and its owner-V2 variant create a
scene-only session without allocating the diagnostic pipeline. Legacy diagnostic entry points
remain separate and reject a scene-only session.

Native scene V3 keeps original buffer generations and sampler-table ownership. Uploaded images
carry every declared face and mip in a single immutable lease, with checked block sizes and
non-overlapping ranges. Supported format IDs include R/RG normalized formats, BC1/2/3, floating
point HDR formats, RGBA/BGRA8 and D32. Explicit views preserve mip/face ranges and channel remaps.
Fresh render attachments are currently single-mip 2D images; a clear cannot initialize an entire
cube or mip chain. Complete scene admission rejects read/write attachment aliases through views.

Per-pass native viewports preserve fractional offsets and explicit scissor/depth ranges. Vulkan
applies one negative-height Y conversion. An empty scissor skips draws while preserving attachment
load, clear and store effects. These are canonical native coordinates: the title adapter must
qualify its source transform, sample-resolution grid and clipping semantics before using them.

Owner V2 adds generation-bound **enabled** device-feature facts. Old owners remain conservative;
physical Vulkan format support does not itself authorize BC compression or anisotropy. This
metadata does not create a device or enable additional features. The SDK bridge is restricted to
borrowing lifetime/ordering metadata; rendering commands belong to the frontend.

Packet ABI4 (`MagRenderScenePacketV4Desc`, the `_v4` worker entries) adds an opt-in occlusion
query set to an ABI3 packet. A query brackets a draw range of one pass with a caller-chosen result
slot; queries are sorted, never overlap, and their slots are exactly `0..query_count`.
`MAG_RENDER_PACKET_QUERY_PRECISE` asks for exact sample counts. The native scene V6
(`mag_render_occlusion.h`) records each query around its draws and resolves every slot into
host-visible memory at the end of the submission, so nothing waits in the submit path. The counts
are read once the submission is terminal: its receipt then carries `MAG_RENDER_CLIENT_QUERY_RESULTS`
and `mag_render_client_worker_take_query_results` returns one plain sample count per slot
(`MAG_RENDER_CLIENT_QUERY_LOST` when they could not be read). A backend without query support
refuses the whole packet before any queue effect. On Vulkan, exact counts also need the owner fact
`MAG_RENDER_HOST_FEATURE_OCCLUSION_PRECISE` (the device's enabled `occlusionQueryPrecise`); known
but not enabled refuses precise queries. `mag_render::occlusion::write_rsx_report` formats a count
as the public 16-byte RSX report record through a caller-supplied writer.
`mag_render_adapter_scene::v212_depth_reports` plans DepthNormal's 2.12 reports on top of it
([render-frontend/behavior/material-flush-job-v212.md](render-frontend/behavior/material-flush-job-v212.md#reports)).
Nothing connects any of this to the game yet.

Packet ABI5 (`MagRenderScenePacketV5Desc`, the `_v5` worker entries) adds depth-colour steps to an
ABI4 packet ([render-frontend/behavior/depth-as-colour.md](render-frontend/behavior/depth-as-colour.md),
"The packet step"). A step derives a fresh colour image from a depth image (D32, D24S8 or D32S8)
before a named pass: the packed Z24S8 encoding writes an RGBA8 image of each depth word's
A8R8G8B8 lanes with a zero stencil lane, the normalised encoding an R32F image of the depth. The
validator refuses steps that are unsorted, read a non-depth or an imported source whose
requirement lacks the depth plane, or whose target is imported, has bytes or a layout, has the
other encoding's format, is larger than the source, is derived twice, is attached by any pass or
is sampled before its step; steps and passes together stay within the 16-pass limit. At
preparation each step becomes one internal scene pass (a full-screen triangle that reads the
source's depth aspect with a nearest, non-comparison sampler), with programs authored in
`shaders/render_frontend/depth_colour_*.wgsl` and translated at build time; receipts, items and
queries never see it. Metal and Vulkan run it; D3D12 refuses a packet with steps (-2) before any
queue effect. `mag_render_native_depth_colour_probe`, called by the Metal and Vulkan compat
fixtures (`scene_main.mm`, `vulkan_main.c` in `draw` mode), checks every derived texel of six
cleared depths with a drawn quadrant on a real GPU; CI only compiles those fixtures. Encoding 3,
the colour snapshot ([render-frontend/behavior/colour-snapshot.md](render-frontend/behavior/colour-snapshot.md)),
copies a colour image a shader reads as floats into a fresh image of its format, for a draw that
samples the surface it writes; an imported source's requirement must include the colour plane,
and the probe repeats its six cases with a snapshot of the derived image read back instead. The 2.12
Main planner plans the depth-colour steps lighting needs
([render-frontend/retail-v2.12.md](render-frontend/retail-v2.12.md), "Lighting on 2.12").

The backends:
- **Metal** counts each range in a per-pass visibility result buffer, in counting mode.
- **Vulkan** uses an occlusion query pool per submission slot and copies the results with
  `vkCmdCopyQueryPoolResults` after the passes.
- **D3D12** uses an occlusion query heap and `ResolveQueryData` into a READBACK buffer.

Each backend copies a completed submission's counts out at its terminal poll. On Apple GPUs,
`tools/check_render_frontend_metal_occlusion.py` is the real-GPU check. It draws authored quads
headless through a synthetic owner and checks exact counts per slot, both with ordinary encoding and
with chunked reserved encoding. It is not part of CI. The Vulkan encoder is checked through the
injected-dispatch fixture (`--vulkan-include`), and the D3D12 encoder through the Windows CPU COM
fixture. Neither has been checked on a real GPU.

Current capability limits are explicit: original image/frame import is connected only on Metal;
Metal host-uploaded D32 textures need a staging path; D3D12 cannot expose a cube face as a plain
Texture2D view without an additional copy. Unsupported viewport, view, sampler or format cases
refuse the complete scene. Native CPU and compiler checks are not real-game acceptance.

`tools/check_render_frontend_d3d12_gpu.py` is the real-GPU D3D12 check on Windows. Its fixture
creates a D3D12 device and direct queue on the adapter named by `--vendor-id` and `--device-id`,
lends them through a synthetic host owner (no SDK owner, game data or presentation) and runs the
owner retain/refusal contract, the compute and connected compute/draw probes, an uploaded-texture
scene and the six-pass scene probe, with the pinned translator's HLSL compiled at run time by the
pinned DXC library (`--dxc-dir`, an extracted DXC release). Stored-depth bounds use the device's
depth bounds test, as on Vulkan: with a v2 owner that enables `MAG_RENDER_HOST_FEATURE_DEPTH_BOUNDS`
the fixture checks that each range lights exactly the stored depths inside it, ends included. It
also checks that the operations the D3D12 backend does not implement (in-place buffer writes, the
memory census, reserved scene order, and depth bounds without the owner's feature) are refused as
unsupported. `--validation` requires the D3D12 debug layer (the
Windows Graphics Tools optional feature) and fails on any debug-layer error; `--gpu-validation`
adds GPU-based validation. Run it from an x64 MSVC developer environment with `clang-cl`, for
example:

```sh
python tools/check_render_frontend_d3d12_gpu.py --vendor-id 0x10de --device-id 0x2b85 \
  --dxc-dir build/dxc-1.9.2609 --validation
```

CI only syntax-checks its fixture (`--compile-only`); it is not real-game acceptance.

The existing CPU fixture runner accepts `--vulkan-include PATH` to exercise the actual Vulkan
encoder through injected dispatch functions without a driver or GPU. Linux integration CI runs
that fixture alongside shared image/view/viewport admission and D3D12 arithmetic checks.

### Guest texture upload (lab only)

Asset textures, which the runtime keeps in a texture cache that cannot be borrowed, can be
uploaded as owned packet images instead (`mag_render_behavior::texture_upload`, specified in
[render-frontend/behavior/texture-upload.md](render-frontend/behavior/texture-upload.md)). The
decoder admits one compact descriptor, reads its span through the GCM address map and produces
every face and mip as a packet image: DXT1/3/5 pass through as BC1/2/3; A8R8G8B8 and D8R8G8B8
become RGBA8; the packed 16-bit formats widen to RGBA8; B8, G8B8, X16, Y16_X16 and the float
formats keep their bits (byte-swapped out of big-endian). Swizzled and linear layouts, mip chains
and cube maps are covered. Depth formats, HILO, stored border texels, linear mip chains,
non-power-of-two swizzled images, 1-D and 3-D images and spans over the byte limit decline by
name.

`mag_render_behavior_glue::texture_upload::TextureUploadCache` keeps decoded images across
windows. Its key is the descriptor's storage words plus either the exact source bytes (a digest
picks candidates, a byte comparison decides) or an allocation and version the guest write watch
vouches for. Lookups without a version are counted as snapshot reads, the counted fallback until
texture writers have coverage. It is bounded by entries and bytes (2,048 entries and 256 MiB by
default, 64 MiB a texture), evicts the least recently used entry, and drops everything on
`revoke_all`. Native content keys (`OwnedImage::key`), which let the worker keep bytes resident,
are opt-in because the worker's key table is process-wide.

`UploadedTextures` wraps a window's targets: requests that name a render target go to the
wrapped targets' import path, requests whose span overlaps a render target's memory are refused,
and the rest are uploaded, once per content per packet. `v212_texture_upload` connects it to the
retail 2.12 targets, and the 2.12 Main window's packet arm wraps its targets with it, reading
through the RSX address map the host passes and keeping the cache with the window
([retail-v2.12.md](render-frontend/retail-v2.12.md#asset-textures)). Native content keys stay off
there.
