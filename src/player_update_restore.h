#pragma once
#include <string>
namespace mag::update {
struct RestoreOffer {
  bool available = false;
  std::string version, previous_receipt_sha256, request_json, error;
};
// Local lookup only. The request and receipt fields are an opaque consent snapshot.
RestoreOffer restore_offer_from_environment();
bool prepare_restore_from_environment(const RestoreOffer &consented, std::string &error);
} // namespace mag::update
