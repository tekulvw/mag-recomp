#include "player_update_ui.h"
#include <condition_variable>
#include <fstream>
#include <iostream>
#include <thread>

namespace mag::portal {
std::unique_ptr<Transport> make_platform_transport() { return {}; }
}
namespace mag::update {
RestoreOffer restore_offer_from_environment() { return {}; }
bool prepare_restore_from_environment(const RestoreOffer&, std::string&) { return false; }
void start_update_cache_sweep_from_environment() {}
bool Checker::download_offer(Config&, State&) const { return false; }
DownloadResult download_update(portal::Transport&, const Config&, const State&, const std::filesystem::path&,
    const std::filesystem::path&, const std::filesystem::path&, std::atomic<bool>&, DownloadProgressCallback, std::string&) {
    return DownloadResult::Failed;
}
}
struct Transport : mag::portal::Transport {
    mag::portal::Response post(const std::string&,const std::string&,const mag::portal::Headers&) override { return {}; }
};
int main(int argc,char**argv) {
    if(argc!=2)return 2;
    using namespace mag::update;
    const auto request=std::filesystem::path(argv[1])/"request.json";
    std::filesystem::create_directories(request.parent_path());
    Config config;State offer;std::mutex mutex;std::condition_variable changed;
    bool entered=false,release=false;
    auto factory=[] { return std::make_unique<Transport>(); };
    auto work=[&](mag::portal::Transport&,const Config&,const State&,const auto&,const auto&,const auto& file,
                  std::atomic<bool>&,DownloadProgressCallback progress,std::string&) {
        progress({3,10});
        std::unique_lock<std::mutex> hold(mutex);entered=true;changed.notify_all();
        if(!changed.wait_for(hold,std::chrono::seconds(5),[&]{return release;}))return DownloadResult::Failed;
        // Simulate cancellation racing with a worker's final publication.
        std::ofstream(file)<<"synthetic ready request";
        return DownloadResult::Ready;
    };
    DownloadController controller(factory,work);
    if(!controller.start(config,offer,request.parent_path(),request.parent_path(),request))return 3;
    {
        std::unique_lock<std::mutex> hold(mutex);
        if(!changed.wait_for(hold,std::chrono::seconds(5),[&]{return entered;}))return 4;
    }
    if(controller.current().received!=3||!controller.current().active)return 5;
    controller.cancel();
    if(controller.relinquish_request())return 11;
    if(controller.start(config,offer,request.parent_path(),request.parent_path(),request))return 6;
    {std::lock_guard<std::mutex> hold(mutex);release=true;changed.notify_all();}
    const auto deadline=std::chrono::steady_clock::now()+std::chrono::seconds(5);
    while(controller.current().active&&std::chrono::steady_clock::now()<deadline)std::this_thread::yield();
    if(controller.current().active||controller.current().phase!=DownloadPhase::Cancelled||std::filesystem::exists(request))return 7;
    if(!controller.start(config,offer,request.parent_path(),request.parent_path(),request))return 8;
    while(controller.current().active&&std::chrono::steady_clock::now()<deadline)std::this_thread::yield();
    if(controller.current().phase!=DownloadPhase::Ready||!std::filesystem::is_regular_file(request))return 9;
    controller.cancel();
    if(std::filesystem::exists(request))return 10;
    if(!controller.relinquish_request())return 12;
    std::ofstream(request)<<"external restore request";
    controller.cancel();
    if(!std::filesystem::exists(request))return 13;
    {
        DownloadController old(factory,work);
        if(!old.start(config,offer,request.parent_path(),request.parent_path(),request))return 14;
        const auto end=std::chrono::steady_clock::now()+std::chrono::seconds(5);
        while(old.current().active&&std::chrono::steady_clock::now()<end)std::this_thread::yield();
        if(!old.relinquish_request())return 15;
        std::ofstream(request)<<"external restore request";
    }
    if(!std::filesystem::exists(request))return 16;
    int lookups=0,prepares=0;
    RestoreOffer previous;previous.available=true;previous.version="0.14.0";
    previous.previous_receipt_sha256="consented identity";
    auto lookup=[&] { ++lookups;return previous; };
    auto prepare=[&](const RestoreOffer& consented,std::string&) {
        ++prepares;
        if(consented.previous_receipt_sha256!="consented identity")return false;
        std::ofstream(request)<<"external confirmed restore request";
        return true;
    };
    std::string error;
    int sweeps=0;
    auto sweep=[&] { ++sweeps; };
    RestoreController in_game(false,lookup,prepare,sweep);
    if(in_game.offer().available||lookups||in_game.confirm(controller,error)||prepares||sweeps)return 17;
    {
        DownloadController old(factory,work);
        // Only startup Settings sweeps stale update staging.
        RestoreController restore(true,lookup,prepare,sweep);
        if(!restore.offer().available||lookups!=1||sweeps!=1||!restore.confirm(old,error)||prepares!=1)return 18;
    }
    if(!std::filesystem::exists(request))return 19;
    // An active worker can still publish; confirmation must not prepare a restore until it stops.
    entered=false;release=false;
    {
        DownloadController active(factory,work);
        RestoreController restore(true,lookup,prepare);
        if(!active.start(config,offer,request.parent_path(),request.parent_path(),request))return 20;
        if(restore.confirm(active,error)||prepares!=1)return 21;
        active.cancel();
        {std::lock_guard<std::mutex> hold(mutex);release=true;changed.notify_all();}
        const auto end=std::chrono::steady_clock::now()+std::chrono::seconds(5);
        while(active.current().active&&std::chrono::steady_clock::now()<end)std::this_thread::yield();
        if(!restore.confirm(active,error)||prepares!=2)return 22;
    }
    if(!std::filesystem::exists(request))return 23;
    std::cout<<"download UI lifecycle checks passed\n";
}
