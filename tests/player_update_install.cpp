#include "player_update_install.h"
#include "player_update_restore.h"
#include <cassert>
#include <iostream>
int main(int argc, char **argv) {
  if (argc == 2 && std::string(argv[1]) == "restore-offer-only") {
    // The startup lookup alone, which may reuse memoized digests.
    auto offer = mag::update::restore_offer_from_environment();
    if (!offer.available) { std::cerr << offer.error; return 1; }
    std::cout << offer.version << "\n";
    return 0;
  }
  if (argc == 2 && std::string(argv[1]).rfind("restore-", 0) == 0) {
    auto offer = mag::update::restore_offer_from_environment();
    if (!offer.available) { std::cerr << offer.error; return 1; }
    if (std::string(argv[1]) == "restore-stale") offer.previous_receipt_sha256[0] ^= 1;
    std::cout << offer.version << "\n" << offer.request_json;
    std::string error;
    if (!mag::update::prepare_restore_from_environment(offer, error)) {
      std::cerr << error; return 1;
    }
    return 0;
  }
  if (argc == 4 && std::string(argv[1]) == "sweep") {
    mag::update::Config c;
    std::string error;
    if (!mag::update::parse_config(argv[2], c, error)) { std::cerr << error; return 2; }
    const auto result = mag::update::sweep_update_cache(c, argv[3]);
    for (const auto &name : result.removed) std::cout << "removed " << name << "\n";
    for (const auto &name : result.kept) std::cout << "kept " << name << "\n";
    return 0;
  }
  if (argc == 4 && std::string(argv[1]) == "own") {
    std::string error;
    if (!mag::update::record_staging_owner(argv[2], std::stoull(argv[3]), error)) {
      std::cerr << error; return 1;
    }
    return 0;
  }
  if (argc == 2 && std::string(argv[1]) == "paths") {
    using mag::update::safe_archive_path;
    assert(safe_archive_path("root/resources/file.txt"));
    for (const auto &s :
         {"../x", "/x", "root/../x", "root//x", "root/./x", "C:/x", "root/x\\y",
          "root/x:stream", "root/CON", "root/x.", "root/x ", "root/aux.txt"})
      assert(!safe_archive_path(s));
    std::cout << "archive paths passed\n";
    return 0;
  }
  if (argc != 6)
    return 2;
  mag::update::Config c;
  std::string error;
  if (!mag::update::parse_config(argv[1], c, error)) {
    std::cerr << error;
    return 2;
  }
  bool ok = mag::update::launch_update(c, argv[2], argv[3], argv[4],
                                       std::stoull(argv[5]), error);
  if (!ok)
    std::cerr << error << "\n";
  return ok ? 0 : 1;
}
