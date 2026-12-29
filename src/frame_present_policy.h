/* Which guest flip the host frame clock still has to present.
 *
 * The frame clock presents a flip when it takes a pending flip receipt, and
 * again on its outer pass whenever the latest receipt is one it has not shown
 * yet, which catches flips executed between its passes. Both checks must speak
 * of the same count: the receipt's executed flip_count. Recording the guest's
 * request count instead made every frame the guest had already requested past
 * look new, so the same image was presented twice and, with a blocking present,
 * the thread that also drains the FIFO waited an extra refresh for it.
 *
 * The outer pass must also consume the receipt it presents. Reading the latest receipt without
 * taking it left the flip pending, and the next tick took and presented the same flip again: with
 * most flips executed on the outer pass, close to every frame was presented twice. So the outer
 * pass takes the pending receipt, and reads the latest one only when none is pending (a flip the
 * guest prepared without queueing it is never pending). Nothing relied on the repeat: it only ever
 * followed a new flip by one tick, so a guest that stops flipping never got one. The presents made
 * before the first flip, which keep the window alive during boot, are separate and unchanged. */
#ifndef MAG_FRAME_PRESENT_POLICY_H
#define MAG_FRAME_PRESENT_POLICY_H
#include <stdint.h>
#include <string.h>

/* MAG_REPEAT_PRESENTS=1 brings the repeat back, for comparisons (docs/ps3recomp-flags.md). */
inline bool mag_repeat_presents(const char* value) { return value && !strcmp(value, "1"); }

struct MagFramePresentState {
    uint32_t last_presented = 0;   /* executed flip_count of the last presented receipt */

    /* A receipt was presented: remember its own executed count. */
    void presented(uint32_t receipt_flip_count) { last_presented = receipt_flip_count; }
    /* The outer pass presents the latest receipt only if it is newer. */
    bool latest_is_unpresented(uint32_t latest_flip_count) const { return latest_flip_count != last_presented; }
};

#endif
