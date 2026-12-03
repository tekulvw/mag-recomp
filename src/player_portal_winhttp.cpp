// The portal's HTTPS transport on Windows: WinHTTP, which verifies the certificate chain and the
// host name against the Windows certificate store by default (no security flags are relaxed).
// Redirects are refused so the device token never follows one; the system proxy is honoured.
#include "player_portal.h"
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <winhttp.h>
#include <algorithm>
#include <cstring>
#include <string>

#ifndef WINHTTP_FLAG_SECURE_PROTOCOL_TLS1_3
#define WINHTTP_FLAG_SECURE_PROTOCOL_TLS1_3 0x00002000
#endif
#ifndef WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY
#define WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY 4
#endif

namespace mag::portal {
namespace {
std::wstring wide(const std::string &s) {
    if (s.empty()) return {};
    int n = MultiByteToWideChar(CP_UTF8, 0, s.data(), int(s.size()), nullptr, 0);
    std::wstring out(size_t(n > 0 ? n : 0), L'\0');
    if (n > 0) MultiByteToWideChar(CP_UTF8, 0, s.data(), int(s.size()), out.data(), n);
    return out;
}

std::string describe(DWORD code) {
    switch (code) {
    case ERROR_WINHTTP_SECURE_FAILURE: case ERROR_WINHTTP_SECURE_INVALID_CA: case ERROR_WINHTTP_SECURE_CERT_CN_INVALID:
    case ERROR_WINHTTP_SECURE_CERT_DATE_INVALID: case ERROR_WINHTTP_SECURE_INVALID_CERT: case ERROR_WINHTTP_SECURE_CERT_REVOKED:
        return "the portal's certificate was refused";
    case ERROR_WINHTTP_NAME_NOT_RESOLVED: return "the portal's name could not be found";
    case ERROR_WINHTTP_CANNOT_CONNECT: return "cannot connect";
    case ERROR_WINHTTP_TIMEOUT: return "no reply (timed out)";
    case ERROR_WINHTTP_CONNECTION_ERROR: return "the connection was lost";
    }
    return "network error " + std::to_string(code);
}

struct Handle {
    HINTERNET h = nullptr;
    ~Handle() { if (h) WinHttpCloseHandle(h); }
};

class WinHttpTransport final : public Transport {
public:
    Response post(const std::string &url_text, const std::string &body, const Headers &headers) override {
        return send("POST", url_text, body, headers);
    }
    Response send(const std::string &method, const std::string &url_text, const std::string &body,
                  const Headers &headers) override {
        return perform(method,url_text,body,headers,1u<<20,{},{});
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
        auto failed = [&] {
            response.status = 0; response.body.clear(); response.headers.clear(); response.error = describe(GetLastError());
            return response;
        };
        Handle session{WinHttpOpen(L"MAG-launcher", WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY, WINHTTP_NO_PROXY_NAME, WINHTTP_NO_PROXY_BYPASS, 0)};
        if (!session.h)  // before Windows 8.1
            session.h = WinHttpOpen(L"MAG-launcher", WINHTTP_ACCESS_TYPE_DEFAULT_PROXY, WINHTTP_NO_PROXY_NAME, WINHTTP_NO_PROXY_BYPASS, 0);
        if (!session.h) return failed();
        WinHttpSetTimeouts(session.h, 10000, 10000, 20000, 20000);
        DWORD protocols = WINHTTP_FLAG_SECURE_PROTOCOL_TLS1_2 | WINHTTP_FLAG_SECURE_PROTOCOL_TLS1_3;
        if (!WinHttpSetOption(session.h, WINHTTP_OPTION_SECURE_PROTOCOLS, &protocols, sizeof protocols)) {
            protocols = WINHTTP_FLAG_SECURE_PROTOCOL_TLS1_2;  // Windows without TLS 1.3
            WinHttpSetOption(session.h, WINHTTP_OPTION_SECURE_PROTOCOLS, &protocols, sizeof protocols);
        }
        Handle connection{WinHttpConnect(session.h, wide(url.host).c_str(), INTERNET_PORT(url.port), 0)};
        if (!connection.h) return failed();
        Handle request{WinHttpOpenRequest(connection.h, wide(method).c_str(), wide(url.path).c_str(), nullptr, WINHTTP_NO_REFERER,
                                          WINHTTP_DEFAULT_ACCEPT_TYPES, url.scheme == "https" ? WINHTTP_FLAG_SECURE : 0)};
        if (!request.h) return failed();
        DWORD never = WINHTTP_OPTION_REDIRECT_POLICY_NEVER;
        WinHttpSetOption(request.h, WINHTTP_OPTION_REDIRECT_POLICY, &never, sizeof never);
        const bool content = !body.empty() || (method != "GET" && method != "DELETE");
        const bool accept = std::any_of(headers.begin(), headers.end(), [](const auto &h) {
            return h.first.size() == 6 && _strnicmp(h.first.c_str(), "accept", 6) == 0;
        });
        std::string extra = std::string(content ? "Content-Type: application/json\r\n" : "") + (accept ? "" : "Accept: application/json\r\n");
        for (const auto &[name, value] : headers) extra += name + ": " + value + "\r\n";
        const std::wstring header_text = wide(extra);
        if (!WinHttpSendRequest(request.h, header_text.c_str(), DWORD(header_text.size()), (LPVOID)body.data(), DWORD(body.size()),
                                DWORD(body.size()), 0) ||
            !WinHttpReceiveResponse(request.h, nullptr))
            return failed();
        DWORD status = 0, size = sizeof status;
        if (!WinHttpQueryHeaders(request.h, WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER, WINHTTP_HEADER_NAME_BY_INDEX,
                                 &status, &size, WINHTTP_NO_HEADER_INDEX))
            return failed();
        wchar_t retry[32]; DWORD retry_size = sizeof retry;
        if (WinHttpQueryHeaders(request.h, WINHTTP_QUERY_RETRY_AFTER, WINHTTP_HEADER_NAME_BY_INDEX, retry, &retry_size,
                                WINHTTP_NO_HEADER_INDEX)) {
            std::string value;
            for (DWORD i = 0; i < retry_size / sizeof(wchar_t) && retry[i]; ++i) value += retry[i] < 128 ? char(retry[i]) : '?';
            response.retry_after = parse_retry_after(value);
        }
        // Every header, for ETag, Location and the rate limits (player_update.h).
        DWORD raw_size = 0;
        WinHttpQueryHeaders(request.h, WINHTTP_QUERY_RAW_HEADERS_CRLF, WINHTTP_HEADER_NAME_BY_INDEX, WINHTTP_NO_OUTPUT_BUFFER, &raw_size,
                            WINHTTP_NO_HEADER_INDEX);
        if (GetLastError() == ERROR_INSUFFICIENT_BUFFER && raw_size && raw_size < 65536) {
            std::wstring raw(raw_size / sizeof(wchar_t) + 1, L'\0');
            if (WinHttpQueryHeaders(request.h, WINHTTP_QUERY_RAW_HEADERS_CRLF, WINHTTP_HEADER_NAME_BY_INDEX, raw.data(), &raw_size,
                                    WINHTTP_NO_HEADER_INDEX)) {
                raw.resize(raw_size / sizeof(wchar_t));
                size_t at = raw.find(L"\r\n");  // after the status line
                while (at != std::wstring::npos && at + 2 < raw.size() && response.headers.size() < 64) {
                    const size_t next = raw.find(L"\r\n", at + 2);
                    const std::wstring line = raw.substr(at + 2, next == std::wstring::npos ? std::wstring::npos : next - at - 2);
                    const size_t colon = line.find(L':');
                    if (colon != std::wstring::npos && colon) {
                        std::string name, value;
                        for (wchar_t c : line.substr(0, colon)) name += c < 128 ? char(c) : '?';
                        size_t start = colon + 1;
                        while (start < line.size() && (line[start] == L' ' || line[start] == L'\t')) ++start;
                        for (wchar_t c : line.substr(start)) value += c < 128 ? char(c) : '?';
                        response.headers.emplace_back(name, value);
                    }
                    at = next;
                }
            }
        }
        response.status = int(status);
        if(head && !head(response)) {response.error="the stream was stopped";return response;}
        size_t total=0; char buffer[65536];
        for (;;) {
            DWORD read=0;
            if(!WinHttpReadData(request.h,buffer,sizeof buffer,&read)) return failed();
            if(!read) break;
            if(read>limit-total) {response.status=0;response.error="the reply was too large";return response;}
            total+=read;
            if(data) {if(!data(buffer,read)) {response.error="the stream was stopped";return response;}}
            else response.body.append(buffer,read);
        }
        return response;
    }
};
}  // namespace

std::unique_ptr<Transport> make_platform_transport() { return std::make_unique<WinHttpTransport>(); }
}  // namespace mag::portal
