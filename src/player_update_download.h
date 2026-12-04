#pragma once
#include "player_update.h"
namespace mag::update {
enum class DownloadResult { Ready, Cancelled, Failed };
struct DownloadProgress { long long received = 0, total = 0; };
using DownloadProgressCallback = std::function<void(const DownloadProgress &)>;
// Caller owns the worker thread and cancel flag. Every attempt obtains and verifies fresh
// release metadata and keeps the exact consented identity. Cancel retains only the partial file;
// Ready atomically publishes the parent-selected request after final archive verification.
DownloadResult download_update(portal::Transport &transport, const Config &config, const State &consented_offer,
                               const std::filesystem::path &cache_root, const std::filesystem::path &install_root,
                               const std::filesystem::path &request_path, std::atomic<bool> &cancel,
                               DownloadProgressCallback progress, std::string &error);
}
