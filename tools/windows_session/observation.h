#pragma once
#include "owned_session.h"
namespace v212_session {
struct InputResult { UINT down_queued = 0, up_queued = 0; bool paused = false; };
inline bool focus(const Session&, const Process&) { return false; }
inline InputResult press(const Session&, const Process&, WORD, DWORD) { return {}; }
inline bool capture(const Session&, const Process&, const std::filesystem::path&) { return false; }
}
