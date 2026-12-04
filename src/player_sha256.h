#pragma once
#include <cstddef>
#include <cstdint>
#include <string>

namespace mag {
// Incremental SHA-256 for bounded-memory archive verification.
class Sha256 {
public:
    void update(const uint8_t *data, size_t size);
    std::string finish();  // finalizes this instance; do not update or finish again
private:
    uint32_t h_[8] = {0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19};
    uint8_t tail_[64] = {};
    size_t used_ = 0;
    uint64_t size_ = 0;
};
// Lowercase hexadecimal SHA-256 (FIPS 180-4), for builds without a system crypto library.
std::string sha256_hex(const uint8_t *data, size_t size);
}
