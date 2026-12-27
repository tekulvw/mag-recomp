# Experimental wide view on retail 2.12

Set `MAG_WIDE_VIEW=1` in the environment of a freshly lifted **direct engine
launch** to see more scenery on either side. The picture follows the usable
window up to 64:27. The experimental value `MAG_WIDE_VIEW=32:9` raises that
limit to 32:9. Outside the selected range the presenter centres the picture
with black margins. The minimum is 16:9. Leave the variable unset, empty or
set to 0 for ordinary play. Retail v1.0 ignores it.

The packaged launchers have no pass-through for experimental engine switches.
Windows clears inherited `MAG_*` values. macOS and Linux build fresh environments
with specific exceptions for launch settings. Setting `MAG_WIDE_VIEW` on any of
these launchers has no effect. The diagnostic `tools/boot.py` also removes it.

The [field of view](field-of-view.md) setting still controls vertical framing.
Its menu labels are horizontal angles for 16:9. Once per ready picture the
final camera call chooses a single aspect for the screen and presenter.
Only transitions invalidate the cached shadow fit. The engine derives
projection and visibility.

Four calculations for assist, pointing and focal length temporarily use 16:9
when the picture is wide and the scene camera is bound. Other cameras keep
their own aspect. Each scope restores the saved bits to the original field on
exit, including nested calls, early returns and exception unwinding. The lift
and provenance checks reject a trampoline assignment inside any of the four
functions because the scope would expire before the continuation ran. A
trampoline into one of these functions from a caller is fine.

The first ready projection identifies the host thread allowed to substitute
the aspect. Calls from other threads leave camera memory untouched and count
separately for each function. On the next window refresh after the first such
call, the owner logs one warning with the first function and a snapshot of the
counts. Counting continues without further warnings. With wide view off,
the consumer callback stays unset and there are no camera accesses or
diagnostics from wide view.

The window owner publishes physical client dimensions. Hidden or empty windows
keep the last choice. Vulkan takes the aspect at blit recording. Metal fits its
child layer on the next main-queue refresh. A resize can briefly distort pictures
already in flight, until the old pictures drain and the layer catches up. Neither
backend carries a camera identifier through presentation. Check shapes after
resizing stops. Without an attached presenter the camera stays unchanged.

The engine still renders 1280 × 720. Detail spreads over more horizontal space,
and the HUD, menus and video can stretch. Wider views can also cost frame time.
