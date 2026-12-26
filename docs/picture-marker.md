# Picture marker

`MAG_GUN_AIM_MARKER=1` enables a generic marker on the Metal and Vulkan draw
backends for both retail targets. The engine reads the switch at backend
registration. Leave it unset or set it to `0` to disable it. There is no
built-in provider or player setting yet, so the switch alone draws nothing.

Register a provider with `mag_picture_marker_set_provider` in
[`mag_picture_marker.h`](../src/mag_picture_marker.h). The presenting thread
asks once per picture, including repeat presents. Return false to hide the
marker. Use normalized top-left picture coordinates and a radius relative to
picture height. Styles 0, 1 and 2 select a ring, a ring with a centre dot and a
broken ring. Each has a dark outline. Unregister with `nullptr` before freeing
provider data. Keep the callback short and follow the restrictions in the header.

The first present warms the pipeline. A visible marker samples the RGBA8
picture into a private target of the same physical size, with matching depth
storage. The engine can present or read its original surface again. Vertex
attributes carry marker data so the engine can reuse its vertex constants.
On v1.0 the render-scale adapter wraps the marker. Retail 2.12 omits scaling.

Check `mag_picture_marker_available()` before relying on a visible marker.
It is false until pipeline creation succeeds, after shutdown and on failure.
The native owner (`PS3RECOMP_RSX_NATIVE_OWNER=1`) requires its own surface.
That mode, unsupported pictures and resource failures leave the original
presentation path in use and log one diagnostic per registration. The SDK's
draw and present calls return no per-draw GPU completion status.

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
and 300 percent. They need no game files or windows.
