#pragma once
#include "player_update_download.h"
#include <memory>

namespace mag::update {
enum class DownloadPhase { Idle, Downloading, Ready, Cancelled, Failed };
struct DownloadView {
    DownloadPhase phase = DownloadPhase::Idle;
    bool active = false;
    long long received = 0, total = 0;
    std::string error;
    std::string message() const;
};
// The UI only polls shared state. Workers own their cancellation flag and never capture a window.
class DownloadController {
public:
    using Factory = std::function<std::unique_ptr<portal::Transport>()>;
    using Work = std::function<DownloadResult(portal::Transport&, const Config&, const State&,
        const std::filesystem::path&, const std::filesystem::path&, const std::filesystem::path&,
        std::atomic<bool>&, DownloadProgressCallback, std::string&)>;
    explicit DownloadController(Factory factory = portal::make_platform_transport, Work work = download_update);
    ~DownloadController();
    bool start(const Config&, const State&, const std::filesystem::path& cache,
               const std::filesystem::path& installation, const std::filesystem::path& request);
    bool start_from_environment(Checker&);
    void cancel();
    DownloadView current() const;
private:
    struct Shared;
    std::shared_ptr<Shared> shared_;
    Factory factory_;
    Work work_;
};
}
