// The end of a game whose settings window is open (player_settings_session.cpp and the host's real
// window), driven by tests/test_player_settings_window.py. This binary is the game's process: it opens
// the window as F10 does and waits for a line on standard input, or to be killed. The session starts
// the same binary as the window's process, which writes its id to `window-opened` beside the
// settings file, and the window's result to `window-closed`.
#include "mag_extension.h"
#include "player_portal.h"
#include "player_settings_session.h"
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <memory>
#include <string>
#ifdef _WIN32
#include <process.h>
#define getpid _getpid
#else
#include <unistd.h>
#endif

static MagExtensionCallbacks extension{};
extern "C" const MagExtensionCallbacks* mag_extension(void) { return &extension; }
namespace mag::portal {
class NoTransport final : public Transport {
public:
    Response post(const std::string&, const std::string&, const Headers&) override { return {0, "", "no network"}; }
};
std::unique_ptr<Transport> make_platform_transport() { return std::make_unique<NoTransport>(); }
}  // namespace mag::portal

static void write(const char* name, int value) {
    std::ofstream(std::filesystem::path(std::getenv("MAG_PLAYER_SETTINGS_PATH")).parent_path() / name) << value << '\n';
}

int main(int argc, char** argv) {
    if (argc > 1) write("window-opened", int(getpid()));
    if (int code = 0; mag_player_settings_window_command(argc, argv, &code)) {
        write("window-closed", code);
        return code;
    }
    mag_player_settings_open();
    char line[16];
    return std::fgets(line, sizeof line, stdin) ? 0 : 1;
}
