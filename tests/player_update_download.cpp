// Synthetic downloader tests. Reuse the checker test's throwaway signer and fake transport.
#define main checker_test_main
#include "player_update.cpp"
#undef main
#include "player_update_download.h"
#include "player_sha256.h"

static std::string digest(const std::string &s) { return mag::sha256_hex((const uint8_t *)s.data(), s.size()); }
static State offer(const std::string &sums, const std::string &bytes) {
    State s; s.status="available"; s.tag="v0.16.0"; s.archive=archive_name(s.tag,"windows-x86_64");
    s.archive_size=bytes.size(); s.archive_sha256=digest(bytes); s.sums_sha256=digest(sums); s.source_revision=revision;
    return s;
}
static int download_tests(const fs::path &scratch) {
    mag::Sha256 incremental;
    incremental.update((const uint8_t *)"a",1);incremental.update((const uint8_t *)"bc",2);
    CHECK(incremental.finish()=="ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
    CHECK(digest("")=="e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");
    TestKey key("5eed"); Config c; std::string error;
    CHECK(parse_config(config_json("\""+key.line()+"\"", ",\"api\":\"http://127.0.0.1:9876\",\"channel\":\"test\""),c,error));
    const std::string bytes(90000,'x'), archive=archive_name("v0.16.0", c.platform);
    const std::string sums=digest(bytes)+"  "+archive+"\n", sig=key.sign(sums,"mag-recomp release v0.16.0 source "+revision);
    State s=offer(sums,bytes); FakeTransport t;
    const std::string base=c.api, latest=base+"/repos/"+c.repository+"/releases/latest";
    // Negotiate like GitHub: the API answers JSON only (415 otherwise), assets bytes only.
    auto negotiated=[&](const std::string &url,const std::string &type,const std::string &body) {
        t.routes[url]=[=](const Headers &h) { Response r; const bool ok=sent(h,"Accept")==type; r.status=ok?200:415;
            r.body=ok?body:"{\"message\":\"Unsupported 'Accept' header\"}"; return r; };
    };
    auto metadata=[&](const std::string &tag="v0.16.0") {
        auto asset=[&](const std::string &name, long long size) { return "{\"name\":\""+name+"\",\"size\":"+std::to_string(size)+",\"browser_download_url\":\""+base+"/"+name+"\"}"; };
        negotiated(latest,"application/vnd.github+json","{\"tag_name\":\""+tag+"\",\"draft\":false,\"prerelease\":false,\"html_url\":\"https://github.com/tekulvw/mag-recomp/releases/tag/"+tag+"\",\"assets\":["+asset(archive,bytes.size())+","+asset("SHA256SUMS.txt",sums.size())+","+asset("SHA256SUMS.txt.minisig",sig.size())+"]}");
        negotiated(base+"/SHA256SUMS.txt","application/octet-stream",sums); negotiated(base+"/SHA256SUMS.txt.minisig","application/octet-stream",sig);
        negotiated(base+"/"+archive,"application/octet-stream",bytes);
    };
    metadata(); fs::create_directories(scratch/"install"); std::atomic<bool> cancel{false};
    auto run=[&](const std::string &folder, DownloadProgressCallback progress={}) { error.clear(); return download_update(t,c,s,scratch/folder,scratch/"install",scratch/folder/"request.json",cancel,progress,error); };
    CHECK(run("ok")==DownloadResult::Ready);
    // Release metadata is asked for as API JSON, every asset as bytes.
    for(const auto &[what,h]:t.requests) {
        if(what=="GET "+latest) CHECK(sent(h,"Accept")=="application/vnd.github+json" && sent(h,"X-GitHub-Api-Version")=="2022-11-28");
        else CHECK(sent(h,"Accept")=="application/octet-stream" && sent(h,"Accept-Encoding")=="identity");
    }
    CHECK(t.count(latest)==1);
    // A refused metadata request fails visibly with GitHub's status.
    t.reply(latest,415,"{}"); CHECK(run("unsupported")==DownloadResult::Failed && error.find("415")!=std::string::npos); metadata();
    CHECK(read(scratch/"ok"/s.tag/archive)==bytes);
    mag::portal::JsonObject request; CHECK(mag::portal::parse_json_object(read(scratch/"ok"/"request.json"),request));
    CHECK(request["archive_sha256"].text==s.archive_sha256 && request["schema_version"].integer==1);
    CHECK(run("cancel",[&](const DownloadProgress&p){ if(p.received>=16384) cancel=true; })==DownloadResult::Cancelled);
    auto part=scratch/"cancel"/s.tag/(archive+".part"); CHECK(fs::file_size(part)>0 && fs::file_size(part)<bytes.size());
    CHECK(!fs::exists(scratch/"cancel"/"request.json")); auto offset=fs::file_size(part); cancel=false;
    t.routes[base+"/"+archive]=[&](const Headers &h) { CHECK(sent(h,"Range")=="bytes="+std::to_string(offset)+"-"); Response r; r.status=206; r.body=bytes.substr(offset); r.headers={{"Content-Range","bytes "+std::to_string(offset)+"-89999/90000"}}; return r; };
    CHECK(run("cancel")==DownloadResult::Ready);
    // A 200 ignores Range and must truncate the old prefix before writing.
    fs::create_directories(scratch/"restart"/s.tag); write(scratch/"restart"/s.tag/(archive+".part"),"wrong prefix"); metadata();
    CHECK(run("restart")==DownloadResult::Ready);
    // Interrupted publication may leave old deterministic temporaries. Retry must use its own
    // new exclusive names and preserve unknown leftovers rather than deleting their contents.
    fs::create_directories(scratch/"interrupted"/s.tag);
    write(scratch/"interrupted"/s.tag/"SHA256SUMS.txt.tmp","unknown interrupted metadata");
    write(scratch/"interrupted"/s.tag/"SHA256SUMS.txt.minisig.tmp","unknown interrupted signature");
    write(scratch/"interrupted"/"request.json.tmp","unknown interrupted request");
    CHECK(run("interrupted")==DownloadResult::Ready);
    CHECK(read(scratch/"interrupted"/s.tag/"SHA256SUMS.txt.tmp")=="unknown interrupted metadata");
    CHECK(read(scratch/"interrupted"/"request.json.tmp")=="unknown interrupted request");
    fs::create_directories(scratch/"range"/s.tag); write(scratch/"range"/s.tag/(archive+".part"),"prefix");
    t.reply(base+"/"+archive,206,bytes,{{"Content-Range","bytes 0-89999/90000"}}); CHECK(run("range")==DownloadResult::Failed);
    CHECK(read(scratch/"range"/s.tag/(archive+".part"))=="prefix");
    metadata(); t.reply(base+"/"+archive,200,bytes+"x"); CHECK(run("size")==DownloadResult::Failed);
    metadata(); t.reply(base+"/"+archive,200,std::string(bytes.size(),'y')); CHECK(run("hash")==DownloadResult::Failed);
    metadata(); t.reply(base+"/SHA256SUMS.txt.minisig",200,std::string(sig.size(),'x')); CHECK(run("sig")==DownloadResult::Failed);
    metadata("v0.17.0"); CHECK(run("tag")==DownloadResult::Failed);
    metadata(); t.reply(base+"/"+archive,302,"",{{"Location","https://github.com/tekulvw/mag-recomp/archive.zip"}});
    auto count=t.requests.size(); CHECK(run("redirect")==DownloadResult::Failed);
    for(size_t i=count;i<t.requests.size();++i) CHECK(t.requests[i].first.find("https://github.com")==std::string::npos);
    metadata(); s.archive_sha256=std::string(64,'0'); CHECK(run("changed-offer")==DownloadResult::Failed); s=offer(sums,bytes);
    metadata();
    fs::create_directories(scratch/"hardlinks"/s.tag);write(scratch/"hard-victim","untouched");
    fs::create_hard_link(scratch/"hard-victim",scratch/"hardlinks"/s.tag/(archive+".part"));
    CHECK(run("hardlinks")==DownloadResult::Failed);CHECK(read(scratch/"hard-victim")=="untouched");
    write(scratch/"ok"/"request.json","stale ready request"); cancel=true;
    CHECK(run("ok")==DownloadResult::Cancelled);CHECK(!fs::exists(scratch/"ok"/"request.json"));cancel=false;
#ifndef _WIN32
    fs::create_directories(scratch/"links"/s.tag); write(scratch/"victim","untouched");
    fs::create_symlink(scratch/"victim",scratch/"links"/s.tag/(archive+".part"));
    CHECK(run("links")==DownloadResult::Failed); CHECK(read(scratch/"victim")=="untouched");
#endif
    return failures?1:0;
}
int main(int argc,char **argv) {
    if(argc>1 && std::string(argv[1])=="live-download") {
        Config c; std::string error; if((argc!=7 && argc!=8) || !parse_config(argv[2],c,error)) return 2;
        State s=load_state(argv[3]);
        auto t=mag::portal::make_platform_transport(); std::atomic<bool> cancel{false};
        auto result=download_update(*t,c,s,argv[4],argv[5],argv[6],cancel,[&](const DownloadProgress &p){if(argc==8 && p.received>=std::stoll(argv[7]))cancel=true;},error);
        if(result==DownloadResult::Cancelled)return 3;
        if(result!=DownloadResult::Ready) { std::cerr<<error<<"\n"; return 1; } return 0;
    }
    if(argc==2) return download_tests(argv[1]);
    return checker_test_main(argc,argv);
}
