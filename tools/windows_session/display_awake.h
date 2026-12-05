#pragma once
#include <windows.h>
namespace v212_session {
// Per-thread test lifetime only. Do not change the user's saved power policy.
class DisplayAwake {
    EXECUTION_STATE previous_ = 0;
    bool requested_;
public:
    explicit DisplayAwake(bool requested) : requested_(requested) {
        if (requested_) previous_ = SetThreadExecutionState(ES_CONTINUOUS | ES_DISPLAY_REQUIRED | ES_SYSTEM_REQUIRED);
    }
    DisplayAwake(const DisplayAwake&) = delete;
    DisplayAwake& operator=(const DisplayAwake&) = delete;
    bool active() const { return !requested_ || previous_ != 0; }
    ~DisplayAwake() { if (requested_ && previous_) SetThreadExecutionState(previous_); }
};
}
