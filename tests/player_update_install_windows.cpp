// Native Windows-only synthetic supervisor/installer fixture. Never launches MAG.
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <ctime>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>
#include <vector>
#ifndef MAG_WINDOWS_INSTALLER_RECORDER
#include "player_update_install_win32.h"
#include "player_update_install.h"
#include "player_update_download.h"
#include "player_update_restore.h"
#endif

static std::string utf8(const std::wstring &text) {
    if(text.empty())return {};
    int n=WideCharToMultiByte(CP_UTF8,WC_ERR_INVALID_CHARS,text.data(),int(text.size()),nullptr,0,nullptr,nullptr);
    std::string out(n,'\0');
    if(n)WideCharToMultiByte(CP_UTF8,WC_ERR_INVALID_CHARS,text.data(),int(text.size()),out.data(),n,nullptr,nullptr);
    return out;
}
#ifdef MAG_WINDOWS_INSTALLER_RECORDER
static std::wstring environment(const wchar_t *name) {
    DWORD size=GetEnvironmentVariableW(name,nullptr,0);
    if(!size)return {};
    std::wstring value(size,L'\0');GetEnvironmentVariableW(name,value.data(),size);value.resize(size-1);return value;
}
static std::string quoted(const std::string &text) {
    std::string out="\"";
    for(unsigned char c:text) {
        if(c=='"' || c=='\\') {out+='\\';out+=char(c);}
        else if(c<32) {
            const char *hex="0123456789abcdef";out+="\\u00";out+=hex[c>>4];out+=hex[c&15];
        } else out+=char(c);
    }
    return out+'"';
}
#endif
int wmain(int argc,wchar_t **argv) {
#ifdef MAG_WINDOWS_INSTALLER_RECORDER
    const auto marker=environment(L"MAG_SYNTHETIC_RECORD");
    if(marker.empty())return 20;
    DWORD parent=0;
    for(int i=1;i+1<argc;++i)if(std::wstring(argv[i])==L"--wait-pid")parent=std::stoul(argv[i+1]);
    if(!parent)return 21;
    HANDLE h=OpenProcess(SYNCHRONIZE,FALSE,parent);
    bool exited=!h && GetLastError()==ERROR_INVALID_PARAMETER;
    if(h) {exited=WaitForSingleObject(h,10000)==WAIT_OBJECT_0;CloseHandle(h);}
    if(!exited)return 22;
    Sleep(250); // Marker is written after the parent and its job handles have disappeared.
    BOOL in_job=FALSE;IsProcessInJob(GetCurrentProcess(),nullptr,&in_job);
    std::string record="{\"parent_exited\":true,\"in_job\":"+std::string(in_job?"true":"false")+",\"pid\":"+std::to_string(GetCurrentProcessId())+",\"parent_pid\":"+std::to_string(parent)+",\"argv\":[";
    for(int i=1;i<argc;++i){if(i>1)record+=',';record+=quoted(utf8(argv[i]));}
    record+="],\"environment\":{";
    bool first=true;
    for(const auto *name:{L"HOME",L"PATH",L"USERPROFILE",L"MAG_UPDATE_REQUEST",L"MAG_GAME_SYNTHETIC",L"MAG_SYNTHETIC_DESKTOP"}) {
        if(!first)record+=',';first=false;
        record+=quoted(utf8(name))+":"+quoted(utf8(environment(name)));
    }
    record+="}}\n";
    auto path=std::filesystem::path(marker),temp=path;temp+=L".tmp";
    {std::ofstream out(temp,std::ios::binary);out.write(record.data(),record.size());if(!out)return 23;}
    std::filesystem::rename(temp,path);return 0;
#else
    if(argc!=6)return 2;
    const auto mode = std::wstring(argv[5]);
    if(mode==L"private-parent") return mag_update_create_private_directory(argv[2]) ? 0 : 1;
    if(mode==L"own" || mode==L"sweep") {
        // own: argv[2] is a staging folder, argv[3] its owner PID. sweep: argv[4] is the cache.
        mag::update::Config config;std::string why;
        if(!mag::update::parse_config(utf8(argv[1]),config,why)) {std::cerr<<why;return 4;}
        if(mode==L"own") {
            if(!mag::update::record_staging_owner(argv[2],std::stoull(std::wstring(argv[3])),why)) {std::cerr<<why;return 1;}
            return 0;
        }
        const auto result=mag::update::sweep_update_cache(config,argv[4]);
        for(const auto &name:result.removed)std::cout<<"removed "<<name<<"\n";
        for(const auto &name:result.kept)std::cout<<"kept "<<name<<"\n";
        return 0;
    }
    if(mode==L"restore" || mode==L"restore-prepare") {
        _putenv_s("MAG_UPDATE_CONFIG",utf8(argv[1]).c_str());
        _wputenv_s(L"MAG_UPDATE_REQUEST",argv[2]);
        _wputenv_s(L"MAG_UPDATE_INSTALL_ROOT",argv[3]);
        _wputenv_s(L"MAG_UPDATE_CACHE",argv[4]);
        auto offer=mag::update::restore_offer_from_environment();std::string why;
        if(!offer.available || !mag::update::prepare_restore_from_environment(offer,why)) {
            std::cerr<<offer.error<<why;return 1;
        }
        _wputenv_s(L"MAG_UPDATE_REQUEST",L"");
        if(mode==L"restore-prepare") {std::cout<<offer.request_json;return 0;}
    }
    // Explicitly emulate the generated supervisor: capture before game HOME/PATH and MAG vars.
    mag_update_capture_environment();
    SetEnvironmentVariableW(L"HOME",L"C:\\synthetic-game-home");
    SetEnvironmentVariableW(L"PATH",L"C:\\synthetic-game-path");
    SetEnvironmentVariableW(L"MAG_UPDATE_REQUEST",L"synthetic-game-request");
    SetEnvironmentVariableW(L"MAG_GAME_SYNTHETIC",L"game-only");
    if(std::wstring(argv[5])==L"download") {
        mag::update::Config config;std::string why;
        if(!mag::update::parse_config(utf8(argv[1]),config,why)) {std::cerr<<why;return 4;}
        auto transport=mag::portal::make_platform_transport();mag::update::State offer;
        auto checked=mag::update::check(*transport,config,offer,std::time(nullptr),true);
        if(checked.outcome!=mag::update::Outcome::Available) {std::cerr<<checked.message;return 4;}
        std::atomic<bool> cancel{false};
        if(mag::update::download_update(*transport,config,offer,std::filesystem::path(argv[4]),std::filesystem::path(argv[3]),std::filesystem::path(argv[2]),cancel,{},why)!=mag::update::DownloadResult::Ready) {
            std::cerr<<why;return 5;
        }
    }
    HANDLE job=nullptr;
    if(std::wstring(argv[5])==L"job") {
        job=CreateJobObjectW(nullptr,nullptr);
        JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};
        limits.BasicLimitInformation.LimitFlags=JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE|JOB_OBJECT_LIMIT_BREAKAWAY_OK;
        if(!job || !SetInformationJobObject(job,JobObjectExtendedLimitInformation,&limits,sizeof limits) || !AssignProcessToJobObject(job,GetCurrentProcess()))return 3;
    }
    wchar_t error[2048]{};
    const auto pid=GetCurrentProcessId();
    bool ok=mag_update_launch(argv[1],argv[2],argv[3],argv[4],pid,error,2048)!=0;
    if(!ok)std::cerr<<utf8(error)<<"\n";
    std::cout<<"{\"parent_pid\":"<<pid<<",\"launched\":"<<(ok?"true":"false")<<"}\n"<<std::flush;
    // Do not explicitly close a KILL_ON_JOB_CLOSE job: normal process exit closes the last
    // handle after the bridge returned, matching packaged supervisor cleanup.
    (void)job;
    return ok?0:1;
#endif
}
