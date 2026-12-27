# Experimental wide view on retail 2.12

Launch a freshly lifted engine with `MAG_WIDE_VIEW=1` to see more scenery on
either side. The picture follows the usable window up to 64:27. The experimental
value `MAG_WIDE_VIEW=32:9` raises that limit to 32:9. Outside the selected range
the presenter centres the picture with black margins. The minimum is 16:9.
Leave the variable unset or set it to 0 for ordinary play. Retail v1.0 ignores it.

The [field of view](field-of-view.md) setting still controls vertical framing.
Its menu labels are horizontal angles for 16:9. Once per ready picture, at the
same final camera call, choose a single aspect for the screen and presenter.
Invalidate the cached shadow fit on transitions only. Let the engine derive
projection and visibility. For assist, pointer and focal-length calculations,
temporarily give the bound camera its ordinary 16:9 aspect and restore its exact
previous value as each call leaves, including nested calls.

The window owner publishes physical client dimensions. Hidden or empty windows
keep the last choice. Vulkan takes the aspect at blit recording. Metal fits its
child layer on the next main-queue refresh. A resize can briefly distort pictures
already in flight, until the old pictures drain and the layer catches up. Neither
backend carries a camera identifier through presentation. Check shapes after
resizing stops. Without an attached presenter the camera stays unchanged.

The engine still renders 1280 × 720. Detail spreads over more horizontal space,
and the HUD, menus and video can stretch. Wider views can also cost frame time.
