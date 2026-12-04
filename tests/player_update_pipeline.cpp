// Synthetic acceptance supervisor: production handoff, no game or UI.
#include "player_update_install.h"
#include "player_update_restore.h"
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <iostream>
#include <thread>
#ifdef _WIN32
#include <windows.h>
extern "C" void mag_update_capture_environment(void);
#else
#include <unistd.h>
#endif
static unsigned long pid() {
#ifdef _WIN32
  return GetCurrentProcessId();
#else
  return (unsigned long)getpid();
#endif
}
int main(int argc, char **argv) {
#ifdef _WIN32
  mag_update_capture_environment();
#endif
  if (argc == 2 && std::string(argv[1]) == "--mag-verify-install") return 0;
  if (argc == 1) {
    const char *marker = std::getenv("MAG_SYNTHETIC_RELAUNCH_MARKER");
    if (!marker) return 2;
    std::string pending = std::string(marker) + ".pending";
    FILE *f = std::fopen(pending.c_str(), "wb");
    if (!f) return 3;
    std::fprintf(f, "{\"pid\":%lu,\"inherited_update_request\":%s}", pid(),
                 std::getenv("MAG_UPDATE_REQUEST") ? "true" : "false");
    std::fclose(f);
    return std::rename(pending.c_str(), marker) ? 4 : 0;
  }
  if (argc != 5 && argc != 6) return 2;
  mag::update::Config config;
  std::string error;
  if (!mag::update::parse_config(argv[1], config, error)) {
    std::cerr << error; return 2;
  }
  if (argc == 6 && std::string(argv[5]) == "prepare-restore") {
    for (int i=1;i<=4;++i) {
      const char *names[]={"", "MAG_UPDATE_CONFIG", "MAG_UPDATE_REQUEST", "MAG_UPDATE_INSTALL_ROOT", "MAG_UPDATE_CACHE"};
#ifdef _WIN32
      _putenv_s(names[i],argv[i]);
#else
      setenv(names[i],argv[i],1);
#endif
    }
    auto offer=mag::update::restore_offer_from_environment();
    if (!offer.available || !mag::update::prepare_restore_from_environment(offer,error)) {
      std::cerr<<offer.error<<error;return 1;
    }
    return 0;
  }
  bool ok = mag::update::launch_update(config, argv[2], argv[3], argv[4], pid(), error);
  if (!ok) std::cerr << error;
  if (ok && std::getenv("MAG_SYNTHETIC_HOLD_PARENT")) {
    const char *terminal = std::getenv("MAG_SYNTHETIC_TERMINAL");
    auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(10);
    while (terminal && !std::filesystem::is_regular_file(terminal) &&
           std::chrono::steady_clock::now() < deadline)
      std::this_thread::sleep_for(std::chrono::milliseconds(10));
  }
  return ok ? 0 : 1;
}
