# Picture marker

`MAG_GUN_AIM_MARKER=1` enables a generic marker on the Metal and Vulkan draw
backends for both retail targets. The engine reads the switch at backend
registration. Leave it unset or set it to `0` to disable it. On retail 2.12 with game
controls enabled, the [mounted gun provider](native-controls.md#75-actor-update-and-mouse-look)
draws a light ring at the mouse target while the gun catches up. A dot indicates arrival
and a broken ring indicates a stop. The radius is 2.2% of picture height. There is no
player setting. Retail v1.0 installs no gun provider.

Register a provider with `mag_picture_marker_set_provider` in
[`mag_picture_marker.h`](../src/mag_picture_marker.h). The presenting thread
asks once per picture, including repeat presents. Return false to hide the
marker. Use normalized top-left picture coordinates and a radius relative to
picture height. Styles 0, 1 and 2 select a ring, a ring with a centre dot and a
broken ring. Each has a dark outline. Unregister with `nullptr` before freeing
provider data. Keep the callback short and follow the restrictions in the header.

Before asking the provider, the wrapper publishes the physical picture width divided
by height through `mag_picture_marker_aspect()`. This excludes window bars. A zero
aspect indicates a missing or unsupported picture. The gun provider uses the current
aspect even if the window changed between polls. The poll supplies the last valid
vertical field of view from the gun camera, starting at 50 degrees. Presentation
tries to copy the target and read the current motion total without waiting. If
either is busy, that picture passes through. No guest reads occur at presentation.

The first present requests a pipeline handle from the SDK. Vulkan translates
the shaders then, but the driver builds its graphics pipeline on the first
visible draw. A cold cache can add latency to that draw. This keeps hidden
flips free of private target allocations and extra draws, including when no
provider is installed.

A visible marker samples the RGBA8 picture into a private target of the same
physical size, with matching depth storage. The engine can present or read its
original surface again. Vertex attributes carry the marker data. Empty vertex
and pixel constant bindings keep the draw from using offsets left over from a
flushed staging buffer. Both backends then decline vertex constant reuse, so
the engine uploads its constants again on the next draw. On v1.0 the
render-scale adapter wraps the marker. Retail 2.12 omits scaling.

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
configurations. The same command adds a headless Metal test with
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
