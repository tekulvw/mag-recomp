#pragma once
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif
enum MagInputAxis { MAG_INPUT_MOVE_X, MAG_INPUT_MOVE_Y, MAG_INPUT_LOOK_X, MAG_INPUT_LOOK_Y, MAG_INPUT_LEFT_TRIGGER, MAG_INPUT_RIGHT_TRIGGER };
typedef struct MagInputControllerSample {
    uint64_t input_sample_sequence,backend_sequence;
    int connected;
    double move_x,move_y,look_x,look_y,left_trigger,right_trigger;
    uint32_t buttons;
    // The first sample of a controller that had been read at rest before it took the port: what it holds
    // now was pressed since it was connected.
    int rested;
} MagInputControllerSample;
// One native poll may refresh the host backend several times. Complete returns
// the latest whole slot-zero sample from within that exact poll. No deadzone,
// aim policy or gameplay interpretation is applied here.
int mag_input_capture_poll_begin(uint64_t input_sample_sequence);
int mag_input_capture_poll_complete(uint64_t input_sample_sequence,MagInputControllerSample*);
void mag_input_capture_poll_abort(uint64_t input_sample_sequence);
// The replacement gameplay engine owns keyboard interpretation in this scope.
// This suppresses only a legacy keyboard fallback, never physical controllers.
void mag_input_capture_set_keyboard_owner(int owned);
int mag_input_capture_keyboard_owned(void);
// Within that ownership, whether the legacy keyboard pad (the SDK's fixed key-to-button layout)
// stays live. The adapter keeps it live only in an in-match menu (no on-foot gameplay), where it
// routes nothing but the system buttons: the menu's own buttons (Cross on X, ...) then still work.
// Live by itself never unmutes anything; it is ignored while the keyboard is not owned.
void mag_input_capture_set_keyboard_pad_live(int live);
// What the legacy keyboard pad's readers obey: owned and not live.
int mag_input_capture_keyboard_pad_muted(void);
// The system buttons (Start, Select, the D-pad; one bit per pad channel) that the adapter presses on the
// game's menu elements with the player's own keys: in a menu, or on foot. Until a button is known to be
// pressed there, only the keyboard pad's key can reach it, and on foot none does.
void mag_input_capture_set_system_keys(int in_menu,uint32_t channels);
uint32_t mag_input_capture_system_keys(int in_menu);
// The other buttons (one bit per pad channel) that a HUD element reads from the player's own keys now, on
// foot: the tactical menu's shoulder buttons while it is up. Unlike the system buttons above, a bit is
// cleared again once the adapter stops serving the button.
void mag_input_capture_set_element_buttons(uint32_t channels);
uint32_t mag_input_capture_element_buttons(void);
void mag_input_capture_controller_open(void* controller,unsigned native_port);
void mag_input_capture_controller_close(void* controller);
// After controller_open: the backend had read this controller at rest while it had no port yet.
void mag_input_capture_controller_rested(void* controller);
void mag_input_capture_backend_begin(void);
void mag_input_capture_controller_attached(void* controller,int attached);
// Signed stick axes follow SDL's right/down-positive convention, before cellPad
// quantization; triggers use 0..32767. Physical button codes are backend-normalized.
void mag_input_capture_controller_axis(void* controller,unsigned axis,int32_t raw);
void mag_input_capture_controller_button(void* controller,unsigned button,int down);
#ifdef __cplusplus
}
#endif
