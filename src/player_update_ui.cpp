#include "player_update_ui.h"
#include <cstdlib>
#include <thread>

namespace mag::update {
struct DownloadController::Shared {
    std::mutex lock;
    std::atomic<bool> cancel{false};
    DownloadView view;
    std::filesystem::path request;
};
namespace {
std::filesystem::path path_environment(const char* name) {
#ifdef _WIN32
    const std::string narrow(name);
    const std::wstring wide(narrow.begin(), narrow.end());
    const wchar_t* value = _wgetenv(wide.c_str());
#else
    const char* value = std::getenv(name);
#endif
    return value && *value ? std::filesystem::path(value) : std::filesystem::path();
}
void remove_request(const std::filesystem::path& path) {
    if (path.empty()) return;
    std::error_code error;
    if (std::filesystem::is_regular_file(std::filesystem::symlink_status(path, error)))
        std::filesystem::remove(path, error);
}
}
std::string DownloadView::message() const {
    switch (phase) {
    case DownloadPhase::Downloading:
        return "Downloading MAG: " + std::to_string(received / (1024 * 1024)) + " of " +
            std::to_string(total / (1024 * 1024)) + " MB. Cancel keeps the partial download.";
    case DownloadPhase::Ready: return "The update is ready. Closing MAG to start the installer.";
    case DownloadPhase::Cancelled: return active ? "Cancelling the download…" : "Download cancelled. Choose Update now to resume.";
    case DownloadPhase::Failed: return error.empty() ? "The update could not be downloaded. Try again." : error;
    default: return {};
    }
}
DownloadController::DownloadController(Factory factory, Work work)
    : shared_(std::make_shared<Shared>()), factory_(std::move(factory)), work_(std::move(work)) {}
DownloadController::~DownloadController() {
    if (current().phase != DownloadPhase::Ready) cancel();
}
bool DownloadController::start(const Config& config, const State& offer, const std::filesystem::path& cache,
                               const std::filesystem::path& installation, const std::filesystem::path& request) {
    auto shared = shared_;
    {
        std::lock_guard<std::mutex> hold(shared->lock);
        if (shared->view.active) return false;
        shared->cancel = false;
        shared->request = request;
        shared->view = {};
        shared->view.phase = DownloadPhase::Downloading;
        shared->view.active = true;
        shared->view.total = offer.archive_size;
    }
    auto factory = factory_;
    auto work = work_;
    std::thread([shared, factory, work, config, offer, cache, installation, request] {
        std::string error;
        DownloadResult result = DownloadResult::Failed;
        try {
            auto transport = factory ? factory() : nullptr;
            if (!transport) error = "The update download transport is unavailable.";
            else result = work(*transport, config, offer, cache, installation, request, shared->cancel,
                [shared](const DownloadProgress& progress) {
                    std::lock_guard<std::mutex> hold(shared->lock);
                    shared->view.received = progress.received;
                    shared->view.total = progress.total;
                }, error);
        } catch (const std::exception& failure) { error = failure.what(); }
        std::lock_guard<std::mutex> hold(shared->lock);
        if (shared->cancel) result = DownloadResult::Cancelled;
        shared->view.phase = result == DownloadResult::Ready ? DownloadPhase::Ready :
            result == DownloadResult::Cancelled ? DownloadPhase::Cancelled : DownloadPhase::Failed;
        shared->view.error = error;
        shared->view.active = false;
        if (result != DownloadResult::Ready) remove_request(request);
    }).detach();
    return true;
}
bool DownloadController::start_from_environment(Checker& checker) {
    Config config; State offer;
    const auto cache = path_environment("MAG_UPDATE_CACHE"), installation = path_environment("MAG_UPDATE_INSTALL_ROOT"),
               request = path_environment("MAG_UPDATE_REQUEST");
    if (!cache.is_absolute() || !installation.is_absolute() || !request.is_absolute() || !checker.download_offer(config, offer)) {
        std::lock_guard<std::mutex> hold(shared_->lock);
        if (shared_->view.active) return false;
        shared_->view.phase = DownloadPhase::Failed;
        shared_->view.error = "This installation cannot start an automatic update. Run the installer to update MAG.";
        return false;
    }
    return start(config, offer, cache, installation, request);
}
void DownloadController::cancel() {
    std::lock_guard<std::mutex> hold(shared_->lock);
    shared_->cancel = true;
    if (shared_->view.phase != DownloadPhase::Idle) shared_->view.phase = DownloadPhase::Cancelled;
    remove_request(shared_->request);
}
bool DownloadController::relinquish_request() {
    std::lock_guard<std::mutex> hold(shared_->lock);
    if (shared_->view.active) return false;
    remove_request(shared_->request);
    shared_->request.clear();
    shared_->view = {};
    return true;
}
DownloadView DownloadController::current() const {
    std::lock_guard<std::mutex> hold(shared_->lock);
    return shared_->view;
}
RestoreController::RestoreController(bool setup, Lookup lookup, Prepare prepare, Sweep sweep)
    : setup_(setup), offer_(setup && lookup ? lookup() : RestoreOffer{}), prepare_(std::move(prepare)) {
    if (setup && sweep) sweep();
}
bool RestoreController::confirm(DownloadController& download, std::string& error) {
    if (!setup_ || !offer_.available || !prepare_) {
        error = "The previous MAG version is not available.";
        return false;
    }
    if (!download.relinquish_request()) {
        error = "Cancel the download and wait for it to finish before going back.";
        return false;
    }
    return prepare_(offer_, error);
}
}
