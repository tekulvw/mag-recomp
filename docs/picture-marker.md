# Picture marker

On retail 2.12 with game controls, **Mounted gun aiming → Marker** enables the
[mounted gun provider](native-controls.md#75-actor-update-and-mouse-look) on Metal and Vulkan.
It draws a light ring at the mouse target while the gun catches up. A dot indicates arrival
and a broken ring indicates a stop. The radius is 2.2% of picture height. **Direct** is the
default. The engine override `MAG_GUN_AIM_MARKER=1` forces Marker and `0` forces Direct,
including after F10 changes. Retail v1.0 installs no gun provider. Its generic picture
marker remains available to the lab with `MAG_GUN_AIM_MARKER=1`.

Register a provider with `mag_picture_marker_set_provider` in
[`mag_picture_marker.h`](../src/mag_picture_marker.h). The presenting thread
asks once per picture, including repeat presents. Return false to hide the
marker. Use normalized top-left picture coordinates and a radius relative to
picture height. Styles 0, 1 and 2 select a ring, a ring with a centre dot and a
broken ring. Each has a dark outline. Unregister with `nullptr` before freeing
provider data. Keep the callback short and follow the restrictions in the header.

`mag_picture_marker_aspect()` gives the storage width divided by height, or zero for
a missing or unsupported picture. For an unstretched picture leave the provider's
`MagPictureMarker::aspect` at zero. If presentation stretches the picture, supply its
displayed width divided by height, excluding bars. The centre stays in picture
coordinates. The shader multiplies horizontal pixel distances by the displayed
aspect divided by the storage aspect before measuring the ring, stroke, outline,
gaps and dot. For example, on a 1280 × 720 surface destined for a 32:9 display,
the ring is half as wide as it is tall until presentation stretches it to a circle.

The mounted gun provider takes both the displayed aspect and the vertical tangent
from the scene camera at the input poll. The target, camera and projection travel
together. The presenting thread tries to copy that snapshot and read the current
mouse total without waiting. It applies late motion and checks the edge margin
with the same projection, even if the next camera update has already run. If
either read is busy, the picture passes through. Presentation reads no guest memory.

Retail 2.12 tracks colour target dimensions from registration so F10 can enable the ring
on an existing picture. In Direct the original surface passes straight through. No marker
pipeline or private targets are created. Forcing Direct with the lab switch bypasses
tracking as well.

The first present with a provider (or the lab switch on) requests a pipeline handle
from the SDK. Vulkan translates
the shaders then, but the driver builds its graphics pipeline on the first
visible draw. A cold cache can add latency to that draw. This keeps hidden
flips free of private target allocations and extra draws, including when no
provider is installed.

A visible marker samples the RGBA8 picture into a private target of the same
physical size, with matching depth storage. The engine can present or read its
original surface again. Vertex attributes carry the marker data. Empty vertex
and pixel constant bindings keep the draw from using offsets left over from a
flushed staging buffer. Both backends then decline vertex constant reuse, so
the engine uploads its constants again on the next draw. The render-scale
adapter wraps the marker, so above 100% the marker sees the enlarged picture.
Its position and size are fractions of that picture and look the same at every scale.

The settings row uses `mag_picture_marker_supported()` to distinguish a known backend
failure from a pipeline that has yet to be requested. The Windows and Linux F10 process
receives the game's failure status when it opens. For steering,
`mag_picture_marker_available()` becomes true when the SDK returns the
pipeline handle. An unknown, empty or unsupported picture, invalid marker
or provider exception passes the original surface through for that flip.
The wrapper logs the first such skip per registration and retries on the
next flip. The native owner (`PS3RECOMP_RSX_NATIVE_OWNER=1`), missing
backend callbacks, surface tracking failure or failure to create the pipeline
handle or private targets disable the marker for the registration and log a
diagnostic. Shutdown clears availability.

Availability cannot guarantee a completed draw. The SDK's draw callback
returns no status and its colour snapshot is a read-only texture. If the
backend silently drops a draw, the private target can show black on first
use or a previous picture on reuse. Seeding it from the current GPU picture
would require a synchronous readback and upload, and a submission fence
alone cannot detect a draw omitted before submission.

## Synthetic checks

Run `python3 -m unittest tests.test_picture_marker` for both registration
configurations. The recording backend supplies the draw parameters to the shader's
coverage function compiled for the CPU. The test measures pixel ratios after
stretching to 16:9, 64:27 and 32:9. The same command adds a headless Metal test with
`MAG_TEST_METAL_SDK_DIR`, `MAG_TEST_METAL_RUNTIME_ARCHIVE` and
`MAG_TEST_METAL_LINK_FLAGS` set as in
[`test_player_render_scale_metal.py`](../tests/test_player_render_scale_metal.py).

On Linux, install the Khronos validation layer and the dependencies in
[`test_player_render_scale_vulkan.py`](../tests/test_player_render_scale_vulkan.py).
Set `VK_ICD_FILENAMES` to the installed lavapipe ICD JSON and
`MAG_TEST_VULKAN_SDK_DIR` to the pinned SDK. Run
`python3 -m unittest tests.test_player_render_scale_vulkan`. Both GPU tests
compare display pixels, the source and a subsequent draw at 100, 150, 200
and 300 percent. They exercise a flip immediately after a flush with over
4 MiB of vertex constant uploads and check both vertex and pixel constants
on the next draw. Metal also checks the outline with FXAA enabled. Vulkan
includes batched draws with merged passes, descriptor reuse and the present
thread enabled together. The tests need no game files or windows.
