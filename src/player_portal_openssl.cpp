// The portal's HTTPS transport on Linux: OpenSSL (libssl) over a plain socket.
//
// Why OpenSSL: the installer already requires libssl-dev and ca-certificates on Linux (the
// launcher links libcrypto), whereas neither libcurl nor the curl program is installed by
// default. Certificates are verified against the system store (SSL_CERT_FILE / SSL_CERT_DIR or
// OpenSSL's default paths), with the host name checked, TLS 1.2 or newer. Plain http is used only
// for the localhost portal address that check_portal_url allows for tests.
//
// The socket never blocks: every step waits in poll() for at most what is left of the request.
#include "player_portal.h"
#include <openssl/err.h>
#include <openssl/ssl.h>
#include <openssl/x509v3.h>
#include <algorithm>
#include <cctype>
#include <cerrno>
#include <cstdlib>
#include <csignal>
#include <cstring>
#include <ctime>
#include <chrono>
#include <limits>
#include <netdb.h>
#include <poll.h>
#include <pthread.h>
#include <sys/socket.h>
#include <unistd.h>

namespace mag::portal {
namespace {
constexpr int connect_seconds = 10, io_seconds = 20;
constexpr size_t reply_limit = 1 << 20;

// OpenSSL normally frees its tables in an exit handler. The portal's and the statistics service's
// threads are not joined at exit, and one still inside OpenSSL would then crash the process. So no
// handler: the system reclaims the memory. Only the first initialisation in a process decides this,
// and the launcher and the engine also hash with libcrypto, hence before main.
[[maybe_unused]] const int no_exit_handler = OPENSSL_init_crypto(OPENSSL_INIT_NO_ATEXIT, nullptr);

std::string lower(std::string s) {
    for (auto &c : s) c = char(std::tolower((unsigned char)c));
    return s;
}

std::string ssl_error(const char *what) {
    unsigned long code = ERR_get_error();
    char text[256] = {0};
    if (code) ERR_error_string_n(code, text, sizeof text);
    ERR_clear_error();
    return std::string(what) + (code ? std::string(": ") + text : std::string());
}

// A writer to a closed connection would otherwise raise SIGPIPE and end the supervisor; block it
// on this thread for the request and consume any that arrived (the game's disposition is untouched).
class NoSigpipe {
    sigset_t old_{}, pipe_{};
    bool pending_before_ = false;
public:
    NoSigpipe() {
        sigemptyset(&pipe_); sigaddset(&pipe_, SIGPIPE);
        sigset_t pending; sigpending(&pending);
        pending_before_ = sigismember(&pending, SIGPIPE);
        pthread_sigmask(SIG_BLOCK, &pipe_, &old_);
    }
    ~NoSigpipe() {
        if (!pending_before_) {
            const timespec none{0, 0};
            while (sigtimedwait(&pipe_, nullptr, &none) > 0) {}
        }
        pthread_sigmask(SIG_SETMASK, &old_, nullptr);
    }
};

using Clock = std::chrono::steady_clock;
// Waits for the socket, for at most `seconds` and never past the deadline. False: timed out.
bool wait_for(int fd, short events, Clock::time_point deadline, int seconds) {
    const auto until = std::min(deadline, Clock::now() + std::chrono::seconds(seconds));
    for (;;) {
        const auto left = std::chrono::duration_cast<std::chrono::milliseconds>(until - Clock::now()).count();
        if (left <= 0) return false;
        pollfd p{fd, events, 0};
        const int rc = poll(&p, 1, int(left));
        if (rc > 0) return true;  // ready, or an error the next call reports
        if (rc < 0 && errno != EINTR) return true;
    }
}

int connect_to(const Url &url, Clock::time_point deadline, std::string &error, Failure &failure) {
    addrinfo hints{}, *found = nullptr;
    hints.ai_family = AF_UNSPEC; hints.ai_socktype = SOCK_STREAM;
    int rc = getaddrinfo(url.host.c_str(), std::to_string(url.port).c_str(), &hints, &found);
    if (rc) { error = "cannot find " + url.host + " (" + gai_strerror(rc) + ")"; failure = Failure::NameLookup; return -1; }
    int fd = -1;
    error = "cannot connect to " + url.host; failure = Failure::Connect;
    for (addrinfo *a = found; a && Clock::now() < deadline; a = a->ai_next) {
        fd = socket(a->ai_family, a->ai_socktype | SOCK_CLOEXEC | SOCK_NONBLOCK, a->ai_protocol);
        if (fd < 0) continue;
        if (connect(fd, a->ai_addr, a->ai_addrlen) == 0 || errno == EINPROGRESS) {
            int soerr = 0; socklen_t len = sizeof soerr;
            const bool answered = wait_for(fd, POLLOUT, deadline, connect_seconds);
            failure = answered ? Failure::Connect : Failure::TimedOut;
            if (answered && getsockopt(fd, SOL_SOCKET, SO_ERROR, &soerr, &len) == 0 && soerr == 0) break;
            error = "cannot connect to " + url.host + (soerr ? std::string(" (") + std::strerror(soerr) + ")" : std::string(" (timed out)"));
        }
        close(fd); fd = -1;
    }
    freeaddrinfo(found);
    return fd;
}

// One connection, plain or TLS. Every call returns by the deadline, whatever the other side does.
struct Stream {
    int fd = -1;
    SSL *ssl = nullptr;
    Clock::time_point deadline;
    bool timed_out = false;

    bool wait(short events) {
        if (wait_for(fd, events, deadline, io_seconds)) return true;
        timed_out = true;
        return false;
    }
    // Repeats one OpenSSL call until it is done (its positive result) or has failed (0).
    template <class Call> int tls(Call call) {
        for (;;) {
            if (Clock::now() >= deadline) { timed_out = true; return 0; }
            ERR_clear_error();
            const int n = call();
            if (n > 0) return n;
            const int why = SSL_get_error(ssl, n);
            if (why != SSL_ERROR_WANT_READ && why != SSL_ERROR_WANT_WRITE) return 0;
            if (!wait(why == SSL_ERROR_WANT_READ ? POLLIN : POLLOUT)) return 0;
        }
    }
    template <class Call> int plain(short events, Call call) {
        for (;;) {
            if (Clock::now() >= deadline) { timed_out = true; return 0; }
            const long n = call();
            if (n >= 0) return int(n);
            if (errno == EINTR) continue;
            if ((errno != EAGAIN && errno != EWOULDBLOCK) || !wait(events)) return 0;
        }
    }
    bool handshake() { return tls([&] { return SSL_connect(ssl); }) == 1; }
    int read(char *out, int size) {
        return ssl ? tls([&] { return SSL_read(ssl, out, size); }) : plain(POLLIN, [&] { return long(recv(fd, out, size_t(size), 0)); });
    }
    int write(const char *data, int size) {
        return ssl ? tls([&] { return SSL_write(ssl, data, size); })
                   : plain(POLLOUT, [&] { return long(::send(fd, data, size_t(size), MSG_NOSIGNAL)); });
    }
};

class OpenSslTransport final : public Transport {
public:
    Response post(const std::string &url_text, const std::string &body, const Headers &headers) override {
        return send("POST", url_text, body, headers);
    }
    Response send(const std::string &method, const std::string &url_text, const std::string &body,
                  const Headers &headers) override {
        return perform(method,url_text,body,headers,limits_.reply_bytes ? limits_.reply_bytes : reply_limit,{},{});
    }
    Response get_stream(const std::string &url,const Headers &headers,size_t limit,
                        const StreamHeaders &head,const StreamData &data) override {
        return perform("GET",url,"",headers,limit,head,data);
    }
private:
    Response perform(const std::string &method,const std::string &url_text,const std::string &body,
                     const Headers &headers,size_t limit,const StreamHeaders &head,const StreamData &data) {
        Response response;
        Url url;
        if (!split_request_url(url_text, url)) { response.error = "the portal address is not a valid URL"; return response; }
        NoSigpipe guard;
        std::string error;
        const auto deadline = Clock::now() + (limits_.total_seconds > 0 ? std::chrono::seconds(limits_.total_seconds)
                                                                        : std::chrono::seconds(600));
        int fd = connect_to(url, deadline, error, response.failure);
        if (fd < 0) { response.error = error; return response; }
        response.failure = Failure::None;
        Stream stream{fd, nullptr, deadline};
        SSL_CTX *context = nullptr; SSL *ssl = nullptr;
        if (url.scheme == "https") {
            context = SSL_CTX_new(TLS_client_method());
            if (!context || !SSL_CTX_set_min_proto_version(context, TLS1_2_VERSION) || !SSL_CTX_set_default_verify_paths(context)) {
                response.error = ssl_error("TLS is unavailable"); response.failure = Failure::Tls;
                if (context) SSL_CTX_free(context);
                close(fd); return response;
            }
            SSL_CTX_set_verify(context, SSL_VERIFY_PEER, nullptr);
            ssl = stream.ssl = SSL_new(context);
            if (!ssl || !SSL_set_tlsext_host_name(ssl, url.host.c_str()) || !SSL_set1_host(ssl, url.host.c_str()) ||
                !SSL_set_fd(ssl, fd) || !stream.handshake()) {
                long verify = ssl ? SSL_get_verify_result(ssl) : X509_V_OK;
                response.error = verify != X509_V_OK ? std::string("the portal's certificate was refused (") +
                                                           X509_verify_cert_error_string(verify) + ")"
                               : stream.timed_out ? std::string("the secure connection timed out")
                                                  : ssl_error("the secure connection failed");
                response.failure = verify != X509_V_OK ? Failure::Certificate : stream.timed_out ? Failure::TimedOut : Failure::Tls;
                if (ssl) SSL_free(ssl);
                SSL_CTX_free(context); close(fd); return response;
            }
        }
        const bool content = !body.empty() || (method != "GET" && method != "DELETE");
        const bool accept = std::any_of(headers.begin(), headers.end(), [](const auto &h) { return lower(h.first) == "accept"; });
        size_t room = 512 + method.size() + url.path.size() + url.host.size() + body.size();
        for (const auto &[name, value] : headers) room += name.size() + value.size() + 4;
        std::string request;
        request.reserve(room);  // it may hold a secret: never grown, so no stray copy, and wiped below
        request += method + " " + url.path + " HTTP/1.1\r\nHost: " + url.host +
                              (url.port == (url.scheme == "https" ? 443 : 80) ? std::string() : ":" + std::to_string(url.port)) +
                              "\r\nUser-Agent: MAG-launcher\r\n" + (accept ? std::string() : "Accept: application/json\r\n") +
                              (content ? std::string(find_header(headers, "content-type") ? "" : "Content-Type: application/json\r\n") +
                                             "Content-Length: " + std::to_string(body.size()) + "\r\n"
                                       : std::string()) +
                              "Connection: close\r\n";
        for (const auto &[name, value] : headers) { request += name; request += ": "; request += value; request += "\r\n"; }
        request += "\r\n"; request += body;
        bool sent = true;
        for (size_t done = 0; sent && done < request.size();) {
            const int chunk = int(std::min<size_t>(request.size() - done, 1 << 16));
            const int n = stream.write(request.data() + done, chunk);
            if (n <= 0) sent = false; else done += size_t(n);
        }
        wipe(request);
        // Incremental HTTP framing: at most a header or one socket chunk is retained.
        std::string buffer; bool eof=false, framing=true, stopped=false; size_t total=0;
        auto read_more=[&]() {
            if(eof)return false;
            char bytes[16384];
            const int n=stream.read(bytes,sizeof bytes);
            if(n<=0) {eof=true;return false;}
            buffer.append(bytes,size_t(n));return true;
        };
        auto line=[&](std::string &out,size_t max) {
            size_t end;
            while((end=buffer.find("\r\n"))==std::string::npos) {
                if(buffer.size()>max || !read_more())return false;
            }
            if(end>max)return false;
            out=buffer.substr(0,end);buffer.erase(0,end+2);return true;
        };
        auto emit=[&](size_t n) {
            if(n>limit-total) {response.error="the reply was too large";response.failure=Failure::TooLarge;return false;}
            total+=n;
            if(data) {if(!data(buffer.data(),n)){response.error="the stream was stopped";stopped=true;return false;}}
            else response.body.append(buffer.data(),n);
            buffer.erase(0,n);return true;
        };
        if(sent) {
            std::string status;
            framing=line(status,8192) && status.compare(0,5,"HTTP/")==0;
            auto space=status.find(' ');
            if(!framing || space==std::string::npos || space+4>status.size())framing=false;
            else {
                for(size_t i=space+1;i<space+4;++i) {
                    if(!std::isdigit((unsigned char)status[i])){framing=false;break;}
                    response.status=response.status*10+status[i]-'0';
                }
            }
            long long length=-1; bool chunked=false; size_t header_size=0; std::string h;
            while(framing) {
                if(!line(h,8192) || (header_size+=h.size()+2)>65536){framing=false;break;}
                if(h.empty())break;
                auto colon=h.find(':');
                if(colon==std::string::npos || !colon || response.headers.size()>=64){framing=false;break;}
                std::string name=lower(h.substr(0,colon)),value=h.substr(colon+1);
                value.erase(0,value.find_first_not_of(" \t"));
                while(!value.empty() && (value.back()==' ' || value.back()=='\t'))value.pop_back();
                response.headers.emplace_back(h.substr(0,colon),value);
                if(name=="retry-after")response.retry_after=parse_retry_after(value);
                if(name=="transfer-encoding") {if(lower(value)!="chunked" || chunked)framing=false;chunked=true;}
                if(name=="content-length") {
                    long long parsed=0;
                    if(value.empty() || length!=-1){framing=false;break;}
                    for(char c:value) {
                        if(c<'0' || c>'9' || parsed>(std::numeric_limits<long long>::max()-(c-'0'))/10){framing=false;break;}
                        parsed=parsed*10+c-'0';
                    }
                    length=parsed;
                }
            }
            if(chunked && length!=-1)framing=false;
            if(framing && head && !head(response)) {stopped=true;response.error="the stream was stopped";}
            if(framing && !stopped && chunked) {
                for(;;) {
                    std::string size_line;
                    if(!line(size_line,8192)){framing=false;break;}
                    const size_t semicolon=size_line.find(';');
                    const auto size_text=size_line.substr(0,semicolon); size_t size=0;
                    if(size_text.empty()){framing=false;break;}
                    for(char c:size_text) {
                        const int digit=c>='0'&&c<='9'?c-'0':c>='a'&&c<='f'?c-'a'+10:c>='A'&&c<='F'?c-'A'+10:-1;
                        if(digit<0){framing=false;break;}
                        if(size>(limit-size_t(digit))/16){response.error="the reply was too large";response.failure=Failure::TooLarge;framing=false;break;}
                        size=size*16+size_t(digit);
                    }
                    if(framing && size>limit-total){response.error="the reply was too large";response.failure=Failure::TooLarge;framing=false;}
                    if(!framing)break;
                    if(!size) {
                        size_t trailers=0;
                        do {if(!line(h,8192) || (trailers+=h.size()+2)>65536){framing=false;break;}} while(!h.empty());
                        break;
                    }
                    while(size && framing) {
                        if(buffer.empty() && !read_more()){framing=false;break;}
                        size_t n=std::min(size,buffer.size());
                        if(!emit(n)){framing=false;break;}size-=n;
                    }
                    if(!framing || !line(h,0) || !h.empty()){framing=false;break;}
                }
            } else if(framing && !stopped) {
                long long left=length;
                while(left!=0) {
                    if(buffer.empty() && !read_more()) {if(left>0 || stream.timed_out)framing=false;break;}
                    const size_t n=left<0?buffer.size():std::min<size_t>(buffer.size(),size_t(left));
                    if(!emit(n)){framing=false;break;}
                    if(left>0)left-=n;
                }
            }
        }
        if(ssl){SSL_free(ssl);}
        if(context)SSL_CTX_free(context);
        close(fd);ERR_clear_error();
        if(!sent || (!framing && response.error.empty())) {
            response.failure=stream.timed_out?Failure::TimedOut:!sent?Failure::Lost:Failure::BadReply;
            response.error=stream.timed_out?"no reply from "+url.host+" (timed out)":!sent?"the connection to "+url.host+" was lost"
                                           :"an incomplete or invalid HTTP reply from "+url.host;
        }
        if(!response.error.empty() && !stopped) {response.status=0;response.body.clear();}
        return response;
    }
};
}  // namespace

std::unique_ptr<Transport> make_platform_transport() { return std::make_unique<OpenSslTransport>(); }
}  // namespace mag::portal
