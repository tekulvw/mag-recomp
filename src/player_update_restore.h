#pragma once
#include <string>
namespace mag::update {
struct RestoreOffer {
  bool available = false;
  std::string version, previous_receipt_sha256, request_json, error;
};
// Local lookup only. The request and receipt fields are an opaque consent snapshot.
// Unchanged files (same path, size and modification time) reuse digests from an
// advisory memo; prepare_restore_from_environment always hashes everything again.
RestoreOffer restore_offer_from_environment();
bool prepare_restore_from_environment(const RestoreOffer &consented, std::string &error);
// Starts, at most once per process and off the calling thread, the update cache
// sweep (stale installer staging and unused release folders).
void start_update_cache_sweep_from_environment();
} // namespace mag::update
