#include "player_update_restore.h"
#include "player_update_install.h"
#include <cstdlib>
#include <mutex>
#include <thread>
namespace mag::update {
// Implemented beside the supervisor verifier, sharing its strict path/cache checks.
// memoized lets unchanged files reuse earlier digests; prepare_restore never does.
RestoreOffer restore_offer(const Config &, const std::filesystem::path &, const std::filesystem::path &,
                           bool memoized);
bool prepare_restore(const Config &, const std::filesystem::path &, const std::filesystem::path &,
                     const std::filesystem::path &, const RestoreOffer &, std::string &);
namespace {
std::filesystem::path environment_path(const char *name) {
#ifdef _WIN32
  const std::string narrow(name); const std::wstring wide(narrow.begin(), narrow.end());
  const auto *value = _wgetenv(wide.c_str());
#else
  const auto *value = std::getenv(name);
#endif
  return value && *value ? std::filesystem::path(value) : std::filesystem::path();
}
bool configuration(Config &config, std::string &error) {
  const char *value = std::getenv("MAG_UPDATE_CONFIG");
  return value && parse_config(value, config, error);
}
}
RestoreOffer restore_offer_from_environment() {
  Config config; std::string error;
  if (!configuration(config, error)) { RestoreOffer offer; offer.error = error; return offer; }
  return restore_offer(config, environment_path("MAG_UPDATE_INSTALL_ROOT"), environment_path("MAG_UPDATE_CACHE"), true);
}
bool prepare_restore_from_environment(const RestoreOffer &offer, std::string &error) {
  Config config;
  if (!configuration(config, error)) { error = "Automatic restore is disabled for this installation."; return false; }
  return prepare_restore(config, environment_path("MAG_UPDATE_INSTALL_ROOT"), environment_path("MAG_UPDATE_CACHE"),
                         environment_path("MAG_UPDATE_REQUEST"), offer, error);
}
void start_update_cache_sweep_from_environment() {
  static std::once_flag once;
  std::call_once(once, [] {
    Config config; std::string error;
    const auto cache = environment_path("MAG_UPDATE_CACHE");
    if (!configuration(config, error) || !cache.is_absolute()) return;
    try {
      std::thread([config, cache] {
        try { (void)sweep_update_cache(config, cache); } catch (...) {}
      }).detach();
    } catch (const std::exception &) {
      // No thread: skip this launch's cleanup rather than block the window.
    }
  });
}
}
