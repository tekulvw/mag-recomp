/* When the host frame clock owes the window a pump.
 *
 * The frame clock (src/main.cpp) releases every overdue 16 ms tick back to back, up to 240, and
 * each tick may present. With vsync at 60 or 59.94 Hz a present takes about 16.7 ms, longer than
 * the tick it belongs to, so the overdue ticks grow until one pass lasts four seconds. At 62.5 Hz,
 * a frame per tick, whatever a stall left owing is never paid back. The window pump delivers
 * keyboard, mouse, focus, resize and close, and used to run once per pass: most key presses began
 * and ended unseen. It is now owed after every present, and after a tick's worth of time without one
 * (a slow FIFO walk), and the frame clock pays between ticks. */
#ifndef MAG_FRAME_PUMP_POLICY_H
#define MAG_FRAME_PUMP_POLICY_H
#include <stdint.h>

struct MagFramePumpState {
    static constexpr uint64_t interval_ms = 16;
    uint64_t last_pump_ms;
    bool presented_since = false;

    explicit MagFramePumpState(uint64_t now_ms) : last_pump_ms(now_ms) {}
    void presented() { presented_since = true; }
    void pumped(uint64_t now_ms) { last_pump_ms = now_ms; presented_since = false; }
    bool due(uint64_t now_ms) const { return presented_since || now_ms - last_pump_ms >= interval_ms; }
};

#endif
