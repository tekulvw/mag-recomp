#include "player_update_restore.h"
#include "player_update.h"
#include <cstdlib>
namespace mag::update {
// Implemented beside the supervisor verifier, sharing its strict path/cache checks.
RestoreOffer restore_offer(const Config &, const std::filesystem::path &, const std::filesystem::path &);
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
  return restore_offer(config, environment_path("MAG_UPDATE_INSTALL_ROOT"), environment_path("MAG_UPDATE_CACHE"));
}
bool prepare_restore_from_environment(const RestoreOffer &offer, std::string &error) {
  Config config;
  if (!configuration(config, error)) { error = "Automatic restore is disabled for this installation."; return false; }
  return prepare_restore(config, environment_path("MAG_UPDATE_INSTALL_ROOT"), environment_path("MAG_UPDATE_CACHE"),
                         environment_path("MAG_UPDATE_REQUEST"), offer, error);
}
}
