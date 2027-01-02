// The portal on macOS: an NSURLSession transport for src/player_portal.cpp, and the settings
// panel's account link (MAGAccountLinking in player_settings_macos.h).
#import "player_portal_macos.h"
#include "player_portal.h"
#include <algorithm>
#include <atomic>
#include <cstdio>
#include <memory>

// Redirects are refused: a reply must come from the portal itself, so the device token in the
// Authorization header never follows a redirect elsewhere.
@interface MAGPortalSessionDelegate : NSObject <NSURLSessionTaskDelegate>
@end
@implementation MAGPortalSessionDelegate
- (void)URLSession:(NSURLSession *)session task:(NSURLSessionTask *)task willPerformHTTPRedirection:(NSHTTPURLResponse *)response
        newRequest:(NSURLRequest *)request completionHandler:(void (^)(NSURLRequest *))completionHandler {
    completionHandler(nil);
}
@end

// Streaming delegate uses a serial NSURLSession queue: headers are accepted before chunks,
// and completion signals only after the last callback. The caller owns it until that signal.
@interface MAGPortalStreamDelegate : MAGPortalSessionDelegate <NSURLSessionDataDelegate> {
@public
    mag::portal::Response response;
    mag::portal::StreamHeaders head;
    mag::portal::StreamData data;
    std::string *collected;  // receives the body when there is no `data` callback
    size_t limit, received;
    dispatch_semaphore_t done;
}
@end
static mag::portal::Failure failure_of(NSError *error) {
    using mag::portal::Failure;
    if (![error.domain isEqualToString:NSURLErrorDomain]) return Failure::Other;
    switch (error.code) {
    case NSURLErrorCannotFindHost: case NSURLErrorDNSLookupFailed: return Failure::NameLookup;
    case NSURLErrorCannotConnectToHost: case NSURLErrorNotConnectedToInternet: return Failure::Connect;
    case NSURLErrorServerCertificateHasBadDate: case NSURLErrorServerCertificateUntrusted:
    case NSURLErrorServerCertificateHasUnknownRoot: case NSURLErrorServerCertificateNotYetValid: return Failure::Certificate;
    case NSURLErrorSecureConnectionFailed: return Failure::Tls;
    case NSURLErrorTimedOut: return Failure::TimedOut;
    case NSURLErrorNetworkConnectionLost: return Failure::Lost;
    case NSURLErrorBadServerResponse: case NSURLErrorCannotParseResponse: return Failure::BadReply;
    }
    return Failure::Other;
}

@implementation MAGPortalStreamDelegate
- (void)URLSession:(NSURLSession *)session dataTask:(NSURLSessionDataTask *)task
        didReceiveResponse:(NSURLResponse *)meta completionHandler:(void (^)(NSURLSessionResponseDisposition))completion {
    if (![meta isKindOfClass:NSHTTPURLResponse.class]) {
        response.error="the reply was not HTTP"; response.failure=mag::portal::Failure::BadReply; completion(NSURLSessionResponseCancel); return;
    }
    NSHTTPURLResponse *http=(NSHTTPURLResponse *)meta;
    response.status=int(http.statusCode);
    for(id name in http.allHeaderFields) {
        id value=http.allHeaderFields[name];
        if([name isKindOfClass:NSString.class] && [value isKindOfClass:NSString.class] && response.headers.size()<64)
            response.headers.emplace_back([name UTF8String] ?: "",[value UTF8String] ?: "");
    }
    NSString *retry=[http valueForHTTPHeaderField:@"Retry-After"];
    if(retry)response.retry_after=mag::portal::parse_retry_after(retry.UTF8String);
    if(head && !head(response)) {response.error="the stream was stopped";completion(NSURLSessionResponseCancel);}
    else completion(NSURLSessionResponseAllow);
}
- (void)URLSession:(NSURLSession *)session dataTask:(NSURLSessionDataTask *)task didReceiveData:(NSData *)chunk {
    if(!response.error.empty())return;
    if(chunk.length>limit-received) {response.error="the reply was too large";response.failure=mag::portal::Failure::TooLarge;[task cancel];return;}
    received+=chunk.length;
    if(data && !data((const char *)chunk.bytes,chunk.length)) {response.error="the stream was stopped";[task cancel];}
    if(collected)collected->append((const char *)chunk.bytes,chunk.length);
}
- (void)URLSession:(NSURLSession *)session task:(NSURLSessionTask *)task didCompleteWithError:(NSError *)error {
    if(error && response.error.empty()) {response.error=error.localizedDescription.UTF8String ?: "the request failed";response.failure=failure_of(error);}
    dispatch_semaphore_signal(done);
}
@end

namespace mag::portal {
namespace {
// Synchronous requests: the caller is the launch preparation or a background link thread. The
// completion runs on the session's own queue, so waiting on the main thread is safe. NSURLSession
// verifies the certificate and host name (App Transport Security: TLS 1.2 or newer).
class SessionTransport final : public Transport {
public:
    Response post(const std::string &url, const std::string &body, const Headers &headers) override {
        return send("POST", url, body, headers);
    }
    Response get_stream(const std::string &url,const Headers &headers,size_t bound,
                        const StreamHeaders &head,const StreamData &data) override {
        return stream("GET",url,"",headers,bound,head,data,nullptr);
    }
    // One request whose reply arrives in chunks: to `data`, or into `collected`.
    Response stream(const std::string &method,const std::string &url,const std::string &body,const Headers &headers,
                    size_t bound,const StreamHeaders &head,const StreamData &data,std::string *collected) {
        @autoreleasepool {
            MAGPortalStreamDelegate *delegate=[MAGPortalStreamDelegate new];
            delegate->head=head;delegate->data=data;delegate->collected=collected;delegate->limit=bound;delegate->received=0;
            const int total=limits_.total_seconds>0?std::min(limits_.total_seconds,600):600;
            delegate->done=dispatch_semaphore_create(0);
            NSURL *address=[NSURL URLWithString:[NSString stringWithUTF8String:url.c_str()]];
            if(!address) {Response r;r.error="invalid update URL";return r;}
            NSMutableURLRequest *request=[NSMutableURLRequest requestWithURL:address cachePolicy:NSURLRequestReloadIgnoringLocalCacheData timeoutInterval:std::min(20,total)];
            request.HTTPMethod=[NSString stringWithUTF8String:method.c_str()];
            request.HTTPShouldHandleCookies=NO;
            if(!body.empty() || (method!="GET" && method!="DELETE")) {
                request.HTTPBody=[NSData dataWithBytes:body.data() length:body.size()];
                [request setValue:@"application/json" forHTTPHeaderField:@"Content-Type"];
            }
            [request setValue:@"MAG-launcher" forHTTPHeaderField:@"User-Agent"];
            for(const auto &[name,value]:headers)
                [request setValue:[NSString stringWithUTF8String:value.c_str()] forHTTPHeaderField:[NSString stringWithUTF8String:name.c_str()]];
            NSURLSessionConfiguration *config=NSURLSessionConfiguration.ephemeralSessionConfiguration;
            config.URLCache=nil;config.HTTPCookieStorage=nil;config.URLCredentialStorage=nil;
            config.timeoutIntervalForRequest=std::min(20,total);config.timeoutIntervalForResource=total;
            NSOperationQueue *queue=[NSOperationQueue new];queue.maxConcurrentOperationCount=1;
            NSURLSession *session=[NSURLSession sessionWithConfiguration:config delegate:delegate delegateQueue:queue];
            [[session dataTaskWithRequest:request] resume];
            dispatch_semaphore_wait(delegate->done,DISPATCH_TIME_FOREVER);
            [session finishTasksAndInvalidate];
            return delegate->response;
        }
    }
    Response send(const std::string &method, const std::string &url, const std::string &body, const Headers &headers) override {
        if (limits_.total_seconds > 0 || limits_.reply_bytes) {
            // Bounded while it arrives, rather than once it is here.
            std::string collected;
            Response bounded = stream(method, url, body, headers, limits_.reply_bytes ? limits_.reply_bytes : 1u << 20, {}, {}, &collected);
            if (bounded.error.empty()) bounded.body = std::move(collected);
            else bounded.status = 0;
            return bounded;
        }
        @autoreleasepool {
            Response response;
            NSURL *address = [NSURL URLWithString:[NSString stringWithUTF8String:url.c_str()]];
            if (!address) { response.error = "the portal address is not a valid URL"; return response; }
            NSMutableURLRequest *request = [NSMutableURLRequest requestWithURL:address
                                                                   cachePolicy:NSURLRequestReloadIgnoringLocalCacheData
                                                               timeoutInterval:20];
            request.HTTPMethod = [NSString stringWithUTF8String:method.c_str()];
            if (!body.empty() || (method != "GET" && method != "DELETE")) {
                request.HTTPBody = [NSData dataWithBytes:body.data() length:body.size()];
                [request setValue:@"application/json" forHTTPHeaderField:@"Content-Type"];
            }
            [request setValue:@"application/json" forHTTPHeaderField:@"Accept"];
            [request setValue:@"MAG-launcher" forHTTPHeaderField:@"User-Agent"];
            for (const auto &[name, value] : headers)
                [request setValue:[NSString stringWithUTF8String:value.c_str()] forHTTPHeaderField:[NSString stringWithUTF8String:name.c_str()]];
            NSURLSessionConfiguration *configuration = NSURLSessionConfiguration.ephemeralSessionConfiguration;
            configuration.URLCache = nil; configuration.HTTPCookieStorage = nil; configuration.URLCredentialStorage = nil;
            configuration.timeoutIntervalForRequest = 20; configuration.timeoutIntervalForResource = 40;
            NSURLSession *session = [NSURLSession sessionWithConfiguration:configuration delegate:[MAGPortalSessionDelegate new] delegateQueue:nil];
            dispatch_semaphore_t done = dispatch_semaphore_create(0);
            __block NSInteger status = 0; __block NSData *data = nil; __block NSString *failure = nil, *retry = nil;
            __block NSDictionary *fields = nil; __block Failure cause = Failure::None;
            [[session dataTaskWithRequest:request completionHandler:^(NSData *reply, NSURLResponse *meta, NSError *error) {
                if (error) { failure = error.localizedDescription ?: @"the request failed"; cause = failure_of(error); }
                else if ([meta isKindOfClass:NSHTTPURLResponse.class]) {
                    status = ((NSHTTPURLResponse *)meta).statusCode; data = reply;
                    retry = [((NSHTTPURLResponse *)meta) valueForHTTPHeaderField:@"Retry-After"];
                    fields = ((NSHTTPURLResponse *)meta).allHeaderFields;
                }
                else failure = @"the reply was not HTTP";
                dispatch_semaphore_signal(done);
            }] resume];
            dispatch_semaphore_wait(done, DISPATCH_TIME_FOREVER);
            [session finishTasksAndInvalidate];
            if (failure) {
                response.error = failure.UTF8String;
                response.failure = cause == Failure::None ? Failure::BadReply : cause;
                return response;
            }
            response.status = int(status);
            if (retry) response.retry_after = parse_retry_after(retry.UTF8String);
            for (id name in fields) {
                id value = fields[name];
                if ([name isKindOfClass:NSString.class] && [value isKindOfClass:NSString.class] && response.headers.size() < 64)
                    response.headers.emplace_back([name UTF8String] ?: "", [value UTF8String] ?: "");
            }
            if (data.length > (1u << 20)) { response.status = 0; response.error = "the reply was too large"; response.failure = Failure::TooLarge; return response; }
            response.body.assign((const char *)data.bytes, data.length);
            return response;
        }
    }
};
}  // namespace

std::unique_ptr<Transport> make_platform_transport() { return std::make_unique<SessionTransport>(); }
}  // namespace mag::portal

static NSString *string(const std::string &s) { return [NSString stringWithUTF8String:s.c_str()] ?: @""; }

@implementation MAGPortalAccount {
    std::filesystem::path _linkFile;
    std::shared_ptr<std::atomic<bool>> _cancel;
}

- (instancetype)initWithSettingsPath:(NSString *)settingsPath {
    if (!(self = [super init])) return nil;
    _linkFile = mag::portal::link_path(settingsPath.fileSystemRepresentation);
    return self;
}

- (NSString *)portalForServer:(NSString *)server portalURL:(NSString *)portalURL {
    std::string setting = portalURL.UTF8String ?: "", error;
    if (!mag::portal::check_portal_url(setting, error)) return nil;
    std::string portal = mag::portal::portal_for(server.lowercaseString.UTF8String ?: "", setting);
    return portal.empty() ? nil : string(portal);
}

- (NSString *)linkedNameForPortal:(NSString *)portal {
    mag::portal::Link link; bool exists = false; std::string error;
    if (!mag::portal::load_link(_linkFile, link, exists, error) || !exists || link.portal != (portal.UTF8String ?: "")) return nil;
    return string(link.player_name);
}

- (void)startLinkWithPortal:(NSString *)portal progress:(void (^)(NSString *))progress finished:(void (^)(BOOL, NSString *))finished {
    if (_cancel) _cancel->store(true);
    auto cancel = std::make_shared<std::atomic<bool>>(false);
    _cancel = cancel;
    const std::string address = portal.UTF8String ?: "";
    const auto file = _linkFile;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        auto transport = mag::portal::make_platform_transport();
        mag::portal::Link link;
        mag::portal::LinkUi ui;
        ui.show = [&](const mag::portal::LinkStart &start) {
            NSString *message = [NSString stringWithFormat:@"Enter %@ at %@ (opened in your browser)", string(start.user_code), string(start.verification_uri)];
            NSURL *page = [NSURL URLWithString:string(start.verification_uri_complete.empty() ? start.verification_uri : start.verification_uri_complete)];
            dispatch_async(dispatch_get_main_queue(), ^{
                if (page) [NSWorkspace.sharedWorkspace openURL:page];
                progress(message);
            });
        };
        ui.wait = [&](int seconds) {
            for (int tick = 0; tick < seconds * 4; ++tick) {
                if (cancel->load()) return false;
                [NSThread sleepForTimeInterval:0.25];
            }
            return !cancel->load();
        };
        mag::portal::Outcome outcome = mag::portal::run_link(*transport, address, "MAG launcher (macOS)", ui, link);
        std::string error;
        if (outcome.ok() && !mag::portal::save_link(file, link, error)) outcome = {mag::portal::Status::Storage, error};
        const BOOL linked = outcome.ok();
        NSString *message = linked ? @"" : string(outcome.message);
        dispatch_async(dispatch_get_main_queue(), ^{ finished(linked, outcome.status == mag::portal::Status::Cancelled ? @"" : message); });
    });
}

- (void)cancelLink { if (_cancel) _cancel->store(true); }

- (BOOL)unlink:(NSString **)message {
    mag::portal::Link link; bool exists = false; std::string error;
    mag::portal::load_link(_linkFile, link, exists, error);
    if (!mag::portal::forget_link(_linkFile, error)) { if (message) *message = string(error); return NO; }
    if (message) *message = link.portal.empty() ? @"Not linked on this computer"
                                                : [NSString stringWithFormat:@"Unlinked here · also remove it at %@/account", string(link.portal)];
    return YES;
}
@end

NSString *MAGPortalLaunchTicket(NSString *settingsPath, NSString *ownedFolder, NSDictionary *settings, NSString **playerName,
                                NSString **message, BOOL *failed) {
    *playerName = nil; *message = nil; *failed = NO;
    NSString *server = settings[@"server_address"];
    if (!server.length || [settings[@"ticket_file"] length] || !ownedFolder.length) return nil;
    const std::string portal = mag::portal::portal_for(server.UTF8String, [settings[@"portal_url"] UTF8String] ?: "");
    if (portal.empty()) return nil;
    // Reused for every sign-in of this phase, in memory only. The launcher and the engine are separate
    // processes here, and each asks for its own.
    static mag::portal::SessionTicket session;
    static std::unique_ptr<mag::portal::TicketRefill> refill;
    refill.reset();
    auto transport = mag::portal::make_platform_transport();
    const std::filesystem::path ticket = std::filesystem::path(ownedFolder.fileSystemRepresentation) / "portal-ticket.bin";
    auto result = mag::portal::prepare_phase_ticket(session, *transport, mag::portal::link_path(settingsPath.fileSystemRepresentation), ticket, portal,
                                                    server.UTF8String,
                                                     "Link it again in MAG Settings (MAG > Settings…, Account).");
    using State = mag::portal::LaunchTicket::State;
    if (!result.message.empty()) *message = string(result.message);
    *failed = result.state == State::Failed;
    if (result.state != State::Ready) return nil;
    // Each later sign-in of this phase (a reconnect, a return to the lobby) takes the ticket
    // from the file (PS3RECOMP_NP_TICKET_REFILL), which this refill fills again.
    refill = mag::portal::start_ticket_refill(mag::portal::make_platform_transport, mag::portal::link_path(settingsPath.fileSystemRepresentation),
                                              ticket, portal, server.UTF8String,
                                              "Link it again in MAG Settings (MAG > Settings…, Account).", result.expires_at,
                                              [](const std::string &line) { std::fprintf(stderr, "[mag account] %s\n", line.c_str()); }, &session);
    *playerName = string(result.player_name);
    return [NSString stringWithUTF8String:result.file.c_str()];
}
