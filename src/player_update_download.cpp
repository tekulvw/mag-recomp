#include "player_update_download.h"
#include "player_sha256.h"
#include "player_update_storage.h"
#include <cerrno>
#include <cstdio>
#include <fstream>
#include <random>
#include <system_error>
#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <io.h>
#include <fcntl.h>
#else
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>
#endif

namespace mag::update {
namespace {
namespace fs = std::filesystem;
using portal::Response;
std::string utf8_path(const fs::path &p) {
    const auto bytes=p.u8string();
    return std::string(reinterpret_cast<const char *>(bytes.data()),bytes.size());
}
std::string digest(const std::string &s) { return mag::sha256_hex((const uint8_t *)s.data(),s.size()); }
bool allowed(const std::string &text,const Config &c) {
    if(!c.test_channel) return url_allowed(text,c);
    portal::Url u,a;
    return portal::split_request_url(text,u) && portal::split_url(c.api,a) &&
        (a.host=="127.0.0.1" || a.host=="localhost") && u.scheme==a.scheme && u.host==a.host && u.port==a.port;
}
bool redirect(int status) { return status==301 || status==302 || status==303 || status==307 || status==308; }
Response stream(portal::Transport &t,std::string url,const portal::Headers &h,const Config &c,size_t limit,
                const portal::StreamHeaders &head,const portal::StreamData &data) {
    for(int i=0;i<=3;++i) {
        Response r;
        if(!allowed(url,c)) { r.error="refused an update address outside the allowed origin"; return r; }
        r=t.get_stream(url,h,limit,[&](const Response &meta){ return !redirect(meta.status) && head(meta); },
            [&](const char *p,size_t n){ return data(p,n); });
        if(!redirect(r.status)) return r;
        // A redirect's body must never become archive data: the headers callback returns false
        // below via the wrapper used by get_stream, before the transport reads any body.
        std::string next=header(r,"location");
        if(next.empty()) { r.status=0; r.error="an update redirect has no location"; return r; }
        if(next.front()=='/') {
            portal::Url u; portal::split_request_url(url,u);
            next=u.scheme+"://"+u.host+":"+std::to_string(u.port)+next;
        }
        url=next;
    }
    Response r; r.error="too many update redirects"; return r;
}
// Asset bytes must arrive unencoded so their size and digest are those that were signed.
portal::Headers download_headers() { auto h=asset_headers(); h.emplace_back("Accept-Encoding","identity"); return h; }
Response fetch(portal::Transport &t,const std::string &url,const portal::Headers &h,const Config &c,size_t limit) {
    std::string body;
    auto r=stream(t,url,h,c,limit,
                  [](const Response &r){return !redirect(r.status);},[&](const char *p,size_t n){body.append(p,n);return true;});
    r.body=std::move(body); return r;
}
bool ordinary(const fs::path &p,bool missing=true) {
    std::error_code ec; auto st=fs::symlink_status(p,ec);
    if(ec==std::errc::no_such_file_or_directory || st.type()==fs::file_type::not_found) return missing;
    if(ec || !fs::is_regular_file(st)) return false;
    return fs::hard_link_count(p,ec)==1 && !ec;
}
bool dirs(const fs::path &p,std::string &error) {
    if(!p.is_absolute()) { error="update paths must be absolute"; return false; }
    fs::path at=p.root_path();
    for(const auto &piece:p.relative_path()) {
        if(piece==".." || piece==".") { error="update paths must be normalized"; return false; }
        at/=piece; std::error_code ec; auto st=fs::symlink_status(at,ec);
        if(ec==std::errc::no_such_file_or_directory || st.type()==fs::file_type::not_found) {
            ec.clear(); if(!storage::create_private_directory(at,ec) || ec) {error="cannot create private update directory";return false;}
#ifndef _WIN32
            if(chmod(at.c_str(),0700)) {error="cannot protect update directory";return false;}
#endif
        } else if(ec || !fs::is_directory(st)) {error="update directory contains a link or non-directory";return false;}
#ifdef _WIN32
        DWORD attrs=GetFileAttributesW(at.c_str());
        if(attrs==INVALID_FILE_ATTRIBUTES || (attrs&FILE_ATTRIBUTE_REPARSE_POINT)) {error="update directory contains a reparse point";return false;}
#endif
    }
#ifndef _WIN32
    struct stat st{};
    if(lstat(p.c_str(),&st) || st.st_uid!=getuid() || chmod(p.c_str(),0700)) {error="update directory is not private to this user";return false;}
#endif
    return true;
}
// Open without following links, refuse shared hard-linked files and keep the handle until done.
struct File {
    FILE *f=nullptr;
    ~File(){if(f) fclose(f);}
    bool open(const fs::path &p,bool exclusive,std::string &error) {
        if(!ordinary(p)) {error="update file is not an ordinary singly linked file";return false;}
#ifdef _WIN32
        HANDLE h=CreateFileW(p.c_str(),GENERIC_READ|GENERIC_WRITE,FILE_SHARE_READ,nullptr,exclusive?CREATE_NEW:OPEN_ALWAYS,
                             FILE_ATTRIBUTE_NORMAL|FILE_FLAG_OPEN_REPARSE_POINT,nullptr);
        if(h==INVALID_HANDLE_VALUE) {error="cannot open private update file";return false;}
        BY_HANDLE_FILE_INFORMATION info{};
        if(!GetFileInformationByHandle(h,&info) || (info.dwFileAttributes&(FILE_ATTRIBUTE_REPARSE_POINT|FILE_ATTRIBUTE_DIRECTORY)) || info.nNumberOfLinks!=1) {
            CloseHandle(h);error="unsafe update file";return false;
        }
        int fd=_open_osfhandle((intptr_t)h,_O_BINARY|_O_RDWR);
        if(fd<0) {CloseHandle(h);error="cannot open update stream";return false;}
        f=_fdopen(fd,"r+b"); if(!f) _close(fd);
#else
        int fd=::open(p.c_str(),O_RDWR|O_CREAT|O_NOFOLLOW|O_CLOEXEC|(exclusive?O_EXCL:0),0600);
        if(fd<0) {error="cannot open private update file";return false;}
        struct stat st{};
        if(fstat(fd,&st) || !S_ISREG(st.st_mode) || st.st_nlink!=1 || st.st_uid!=getuid() || fchmod(fd,0600)) {
            ::close(fd);error="unsafe update file";return false;
        }
        f=fdopen(fd,"r+b"); if(!f) ::close(fd);
#endif
        if(!f) error="cannot open update stream";
        return f!=nullptr;
    }
    bool truncate() {
        if(fflush(f)) return false;
#ifdef _WIN32
        if(_chsize_s(_fileno(f),0)) return false;
#else
        if(ftruncate(fileno(f),0)) return false;
#endif
        return fseek(f,0,SEEK_SET)==0;
    }
    bool hash(long long size,const std::string &expected) {
        if(fflush(f) || fseek(f,0,SEEK_SET)) return false;
        mag::Sha256 hash; char buf[65536]; long long count=0;
        while(size_t n=fread(buf,1,sizeof buf,f)) {count+=n;if(count>size)return false;hash.update((const uint8_t*)buf,n);}
        return !ferror(f) && count==size && hash.finish()==expected;
    }
    void close(){if(f){fclose(f);f=nullptr;}}
};
bool private_write(const fs::path &p,const std::string &bytes,std::string &error) {
    if(!ordinary(p)) {error="unsafe update metadata path";return false;}
    // Never reuse or remove an unknown temporary from a crashed/concurrent writer.
    // Each candidate is unpredictable and opened exclusively; only our successful open
    // grants cleanup ownership.
    fs::path temp; File f; std::random_device random;
    for(unsigned attempt=0;attempt<16 && !f.f;++attempt) {
        temp=p;
        temp+="."+std::to_string(random())+"-"+std::to_string(random())+"-"+std::to_string(random())+".tmp";
        f.open(temp,true,error);
    }
    if(!f.f)return false;
    error.clear();
    struct Cleanup {
        File &file;
        fs::path path;
        ~Cleanup() {file.close();std::error_code ignored;fs::remove(path,ignored);}
    } cleanup{f,temp};
    bool ok=fwrite(bytes.data(),1,bytes.size(),f.f)==bytes.size() && fflush(f.f)==0; f.close();
    std::error_code ec;
    if(ok) {
#ifdef _WIN32
        ok=MoveFileExW(temp.c_str(),p.c_str(),MOVEFILE_REPLACE_EXISTING|MOVEFILE_WRITE_THROUGH)!=0;
#else
        fs::rename(temp,p,ec);ok=!ec;
#endif
    }
    if(!ok) {error="cannot publish private update metadata";}
    return ok;
}
bool range_matches(const Response &r,long long start,long long total) {
    return header(r,"content-range")=="bytes "+std::to_string(start)+"-"+std::to_string(total-1)+"/"+std::to_string(total);
}
}
DownloadResult download_update(portal::Transport &transport,const Config &config,const State &offer,
                               const fs::path &cache_root,const fs::path &install_root,const fs::path &request_path,
                               std::atomic<bool> &cancel,DownloadProgressCallback progress,std::string &error) try {
    error.clear(); auto failed=[&](const std::string &s){error=s;return DownloadResult::Failed;};
    auto cancelled=[&](){error="Download cancelled";return DownloadResult::Cancelled;};
    // A failed or cancelled retry must never leave an earlier ready handoff behind.
    if(!dirs(request_path.parent_path(),error) || !ordinary(request_path))return failed("unsafe update request path");
    std::error_code ec; fs::remove(request_path,ec); if(ec)return failed("cannot clear old update request");
    if(cancel) return cancelled();
    if(offer.status!="available" || config.keys.empty()) return failed("no verified update was selected");
    // The API is unconditional: a cached offer, ETag or cached signature is never authority here.
    auto meta=fetch(transport,config.api+"/repos/"+config.repository+"/releases/latest",api_headers(),config,release_limit);
    if(cancel) return cancelled();
    if(meta.status!=200 || !meta.error.empty()) return failed("cannot refresh the selected release: "+(meta.error.empty()?"GitHub answered "+std::to_string(meta.status):meta.error));
    Release release;
    if(accept_release(meta.body,config,release,error)!=Acceptance::Newer) return DownloadResult::Failed;
    if(release.tag!=offer.tag || release.archive.name!=offer.archive || release.archive.size!=offer.archive_size)
        return failed("the selected release changed; check for updates again");
    auto sums=fetch(transport,release.sums.download,download_headers(),config,sums_limit);
    auto sig=fetch(transport,release.signature.download,download_headers(),config,signature_limit);
    if(cancel) return cancelled();
    if(sums.status!=200 || sig.status!=200 || !sums.error.empty() || !sig.error.empty() ||
       (long long)sums.body.size()!=release.sums.size || (long long)sig.body.size()!=release.signature.size)
        return failed("cannot fetch complete signed update metadata");
    std::string comment,tag,source,sha;
    if(!verify_minisign(sums.body,sig.body,config.keys,comment,error) || !parse_release_comment(comment,tag,source) ||
       !archive_sum(sums.body,release.tag,release.archive.name,sha,error)) return failed(error.empty()?"invalid signed release metadata":error);
    if(tag!=offer.tag || source!=offer.source_revision || sha!=offer.archive_sha256 || digest(sums.body)!=offer.sums_sha256 ||
       (!release.archive.digest.empty() && release.archive.digest!="sha256:"+sha))
        return failed("signed update identity differs from the selected release");
    if(release.archive.size<=0 || release.archive.size>archive_limit) return failed("invalid installer archive size");
    if(!dirs(cache_root,error) || !dirs(cache_root/release.tag,error) || !dirs(request_path.parent_path(),error)) return DownloadResult::Failed;
    if(!install_root.is_absolute() || !fs::is_directory(install_root) || fs::is_symlink(fs::symlink_status(install_root)))
        return failed("invalid installed output directory");
    if(!ordinary(request_path)) return failed("unsafe update request path");
    const auto folder=cache_root/release.tag, final=folder/release.archive.name;
    auto part=final;part+=".part";
    if(!ordinary(final) || !ordinary(part)) return failed("unsafe installer archive cache path");
    bool ready=false;
    if(fs::exists(final)) {File old;if(!old.open(final,false,error))return DownloadResult::Failed;ready=old.hash(release.archive.size,sha);old.close();if(!ready)fs::remove(final,ec);}
    if(!ready) {
        File file; if(!file.open(part,false,error)) return DownloadResult::Failed;
        long long offset=(long long)fs::file_size(part,ec); if(ec) return failed("cannot read partial installer size");
        if(offset>release.archive.size) {if(!file.truncate())return failed("cannot restart partial installer");offset=0;}
        if(offset==release.archive.size && !file.hash(offset,sha)) {if(!file.truncate())return failed("cannot restart damaged installer");offset=0;}
        long long received=offset;
        if(progress)progress({received,release.archive.size});
        if(offset<release.archive.size && !cancel) {
            portal::Headers headers=download_headers();
            if(offset)headers.emplace_back("Range","bytes="+std::to_string(offset)+"-");
            bool accepted=false; std::string write_error;
            auto r=stream(transport,release.archive.download,headers,config,(size_t)release.archive.size,
                [&](const Response &h){
                    if(cancel)return false;
                    if(h.status==200) {if(!file.truncate()) {write_error="cannot restart installer download";return false;}received=0;}
                    else if(h.status!=206 || !range_matches(h,offset,release.archive.size)) {write_error="invalid installer range response";return false;}
                    else if(fseek(file.f,0,SEEK_END)) {write_error="cannot resume installer download";return false;}
                    const auto length=header(h,"Content-Length");
                    if(!length.empty() && length!=std::to_string(release.archive.size-received)) {write_error="installer response has the wrong size";return false;}
                    accepted=true;return true;
                },[&](const char *p,size_t n){
                    if(cancel)return false;
                    if(!accepted || (long long)n>release.archive.size-received) {write_error="installer archive exceeded its expected size";return false;}
                    if(fwrite(p,1,n,file.f)!=n) {write_error="cannot save installer download";return false;}
                    received+=(long long)n;if(progress)progress({received,release.archive.size});return !cancel;
                });
            if(cancel) return cancelled();
            if(!accepted || !r.error.empty() || !write_error.empty()) return failed(write_error.empty()?"installer download failed: "+r.error:write_error);
        }
        if(cancel)return cancelled();
        if(!file.hash(release.archive.size,sha)) {file.close();fs::remove(part,ec);return failed("installer archive size or SHA-256 does not match its signed checksum");}
        file.close(); fs::rename(part,final,ec);if(ec)return failed("cannot finish installer archive download");
    }
    if(cancel)return cancelled();
    if(!private_write(folder/"SHA256SUMS.txt",sums.body,error) || !private_write(folder/"SHA256SUMS.txt.minisig",sig.body,error))return DownloadResult::Failed;
    std::string request="{\"schema_version\":1";
    auto add=[&](const char *key,const std::string &v){request+=",\""+std::string(key)+"\":"+portal::json_string(v);};
    add("tag",tag);add("archive",release.archive.name);add("archive_sha256",sha);
    request+=",\"archive_size\":"+std::to_string(release.archive.size);
    add("sums_sha256",digest(sums.body));add("source_revision",source);add("output",utf8_path(install_root));add("from_version",config.version);request+="}\n";
    if(cancel)return cancelled();
    if(!private_write(request_path,request,error))return DownloadResult::Failed;
    if(cancel) {fs::remove(request_path,ec);return cancelled();}
    return DownloadResult::Ready;
} catch(const std::exception &e) {
    error=std::string("cannot prepare installer download: ")+e.what();
    return DownloadResult::Failed;
}
}
