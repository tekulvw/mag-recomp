#pragma once
#include "mag_picture_marker.h"

// Recording presentation seam. The backend itself has its own synthetic tests.
static MagPictureMarkerProvider provider;
static void* provider_user;
static bool available = true;
static double storage_aspect = 16.0 / 9;
void mag_picture_marker_set_provider(MagPictureMarkerProvider fn, void* data) {
    provider = fn;
    provider_user = data;
}
bool mag_picture_marker_available() { return available; }
double mag_picture_marker_aspect() { return storage_aspect; }

#ifdef MAG_TEST_PORTABLE_INPUT
// Only the Rust engine has the game's gesture recognizer. For the C++ engine
// pass the analog channels through unchanged. No button offers in these tests.
namespace mag {
void mag_controls_set_shared_native_actions(std::span<const ActionId>) {}
void mag_controls_forget_consumer(uint64_t) {}
std::optional<ControlOffer> mag_controls_offer(InputFrameKey, ActionId) { return {}; }
bool mag_controls_observe(InputFrameKey, ActionId, const ControlOffer&) { return false; }
bool mag_controls_accept_action(InputFrameKey, ActionId, const ControlOffer&) { return false; }
bool mag_controls_accept_mouse(InputFrameKey) { return true; } // already applied at attach
bool mag_controls_seed_recognizer(InputFrameKey, uint64_t, uint64_t, ActionId, ControlRecognition,
                                  const ControlRecognitionConfig&) { return true; }
std::optional<ControlRecognition> mag_controls_recognize(InputFrameKey, uint64_t, uint64_t, ActionId,
    double value, bool blocked, const ControlRecognitionConfig&, std::optional<bool>) {
    return ControlRecognition{blocked ? 0.0 : value};
}
}
#endif
