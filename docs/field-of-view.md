# Field of view at 16:9

The retail 2.12 engine can widen the final view once the renderer is ready. It uses
the choice saved at launch for the entire session. Changing it live would require
coordinating a settings update with the camera and shadow calculations mid-frame.
The menu shows the rounded horizontal angle at 16:9, from 86° (game default)
to 108°. The file and the camera use vertical degrees, from 55° to 75° in 1°
steps. At 55° with [wide view](wide-view.md) off there is no callback, renderer
read or angle conversion.

The lift identifies one direct call to the camera setter (`0x001E60C4`) by its
return address (`0x001DC0E4`). The setting changes only the angle argument there,
after camera blending. This includes scripted views. The original setter
still runs once. The game retains responsibility for projection, clipping and
shadow updates. The angle setting alone leaves camera tuning, controls, aspect
ratio and HUD coordinates untouched. A renderer state other than 2 at `0x01785470` leaves the input intact.

For an ordinary view, scale the tangent of half the incoming angle by the ratio
of that quantity at the selected angle to its value at 55°. This sends a walking
view to the selected angle while keeping a sprint wider. Through the transition
from 40° to 50°, increase the multiplier linearly from one to the full ratio.
Leave 40° and smaller angles alone. Convert the result back to degrees and stop
at 100° when widening. An incoming angle of 100° or more passes through unchanged,
including during scripted scenes. A wider view can make your weapon and distant
objects look smaller, shorten visible shadow and detail distances and increase
frame time.
