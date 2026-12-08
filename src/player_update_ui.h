#pragma once
#include "player_update_download.h"
#include "player_update_restore.h"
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
    // Release this controller's old request before another local handoff publishes to its path.
    // False until the worker has completed all publication and cleanup.
    bool relinquish_request();
    DownloadView current() const;
private:
    struct Shared;
    std::shared_ptr<Shared> shared_;
    Factory factory_;
    Work work_;
};
// Captures the local previous-version offer when startup Settings opens. The exact snapshot
// stays fixed while its confirmation is displayed; the restore engine independently rechecks it.
// Startup Settings also starts the background sweep of stale update staging.
class RestoreController {
public:
    using Lookup = std::function<RestoreOffer()>;
    using Prepare = std::function<bool(const RestoreOffer&, std::string&)>;
    using Sweep = std::function<void()>;
    explicit RestoreController(bool setup, Lookup lookup = restore_offer_from_environment,
                               Prepare prepare = prepare_restore_from_environment,
                               Sweep sweep = start_update_cache_sweep_from_environment);
    const RestoreOffer& offer() const { return offer_; }
    bool confirm(DownloadController& download, std::string& error);
private:
    bool setup_;
    RestoreOffer offer_;
    Prepare prepare_;
};
}
