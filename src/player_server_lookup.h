#pragma once
// Looking up the game server's name before the game starts (C++17; the portable overlay, the macOS
// overlay and the tests). The guest client connects to an IPv4 address, so the launch needs one.
#include <chrono>
#include <functional>
#include <stdexcept>
#include <string>
#include <thread>

namespace mag {
// The server's name has no address now: no internet, a DNS problem or a mistyped name. The systems'
// resolvers do not tell these apart reliably, so the text names both things to check.
struct ServerLookupFailed : std::runtime_error {
    explicit ServerLookupFailed(const std::string &host)
        : std::runtime_error("MAG couldn't look up the game server " + host +
                             ". Check your internet connection and the server address in MAG Settings.") {}
};
// A lookup can fail for a moment, as just after a computer wakes up, so it is tried three times, one
// and then two seconds apart. A resolver that takes long to give up has waited enough by itself:
// after `patience` no further try starts. `lookup` returns the address, or "" when it failed.
inline std::string look_up_server(
    const std::string &host, const std::function<std::string()> &lookup,
    const std::function<void(std::chrono::milliseconds)> &wait = [](std::chrono::milliseconds t) { std::this_thread::sleep_for(t); },
    const std::function<std::chrono::steady_clock::time_point()> &now = [] { return std::chrono::steady_clock::now(); },
    std::chrono::milliseconds patience = std::chrono::seconds(8)) {
    const auto started = now();
    for (int attempt = 1;; ++attempt) {
        const std::string address = lookup();
        if (!address.empty()) return address;
        if (attempt == 3 || now() - started >= patience) throw ServerLookupFailed(host);
        wait(std::chrono::seconds(attempt));
    }
}
}
