#include "mag_stats_service.h"
#include <algorithm>
#include <array>
#include <cctype>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <system_error>
#include <thread>
#include <utility>
#include <vector>

namespace mag::stats {
namespace {
using Clock = std::chrono::steady_clock;
constexpr std::size_t request_limit = 64 * 1024, ticket_limit = 4096, cookie_limit = 512, queue_limit = 32;

// Every request this service can make. `fields` are the whole query, in this order: all of them
// must be there, each a whole number, and anything else the game adds is dropped.
struct Route {
    const char *path, *method;
    Kind kind;
    std::array<const char *, 3> fields;
    std::size_t reply_limit;
    const char *reply_type;  // what the game is told the reply is
};
constexpr Route routes[] = {
    {"account/SP_Login_Submit_MAG.do", "POST", Kind::SignIn, {}, 16 * 1024, "text/xml"},
    {"account/Account_Logout.do", "GET", Kind::SignOut, {}, 16 * 1024, "text/xml"},
    {"stats/Stats_CareerStatsByID.do", "GET", Kind::Stats, {"PlayerID", "gameMode"}, 64 * 1024, "text/xml"},
    {"stats/Stats_MonthlyStatsByID.do", "GET", Kind::Stats, {"PlayerID", "gameMode"}, 64 * 1024, "text/xml"},
    {"stats/Stats_WeeklyStatsByID.do", "GET", Kind::Stats, {"PlayerID", "gameMode"}, 64 * 1024, "text/xml"},
    {"stats/Stats_ClanStatsByID.do", "GET", Kind::Stats, {"clanID", "gameMode"}, 64 * 1024, "text/xml"},
    {"stats/Stats_BinaryStatsDownload_Submit.do", "GET", Kind::Stats, {"accountID", "gameMode", "blobType"}, 64 * 1024,
     "application/octet-stream"},
};
const Route *find_route(const std::string &path) {
    for (const auto &route : routes) if (path == route.path) return &route;
    return nullptr;
}

void wipe(std::string &secret) {
    volatile char *p = secret.empty() ? nullptr : &secret[0];
    for (std::size_t i = 0; i < secret.size(); ++i) p[i] = 0;
    secret.clear();
}

bool whole_number(const std::string &text) {
    return !text.empty() && text.size() <= 10 && std::all_of(text.begin(), text.end(), [](char c) { return c >= '0' && c <= '9'; });
}

bool dns_name(const std::string &name) {
    if (name.empty() || name.size() > 253 || name.find('.') == std::string::npos) return false;
    std::size_t label = 0;
    bool letter = false;  // in the last label: an all-number one is an IP address
    for (std::size_t i = 0; i <= name.size(); ++i) {
        const char c = i < name.size() ? name[i] : '.';
        if (c == '.') {
            if (!label || label > 63 || name[i - 1] == '-' || name[i - label] == '-') return false;
            if (i < name.size()) letter = false;
            label = 0;
        } else {
            if (!std::isalnum((unsigned char)c) && c != '-') return false;
            letter |= std::isalpha((unsigned char)c) != 0;
            ++label;
        }
    }
    return letter;
}

std::string lowered(std::string s) {
    for (auto &c : s) c = char(std::tolower((unsigned char)c));
    return s;
}

// A transport's reason for the log: printable and short.
std::string plain(const std::string &text) {
    std::string out;
    for (char c : text.substr(0, 120)) out += c >= ' ' && c < 127 ? c : '?';
    return out;
}
}  // namespace

Target resolve_target(const char *server, const char *lab) {
    Target target;
    if (lab && *lab) {
        std::string name = lowered(lab);
        int port = 443;
        if (const auto colon = name.find(':'); colon != std::string::npos) {
            const std::string digits = name.substr(colon + 1);
            port = whole_number(digits) && digits.size() <= 5 ? std::stoi(digits) : 0;
            name.resize(colon);
        }
        if (port < 1 || port > 65535 || !dns_name(name)) {
            target.problem = "MAG_LAB_STATS_HOST is not a host name";
            return target;
        }
        target.host = name; target.port = port; target.lab = true;
        return target;
    }
    const std::string name = lowered(server ? server : "");
    if (name.empty()) target.problem = "no game server is configured";
    else if (!dns_name(name)) target.problem = "the game server is not set by a full host name";
    else target.host = name;
    return target;
}

Parse parse_request(const std::string &bytes, Request &out, const char *&reason) {
    auto refuse = [&](const char *why) { reason = why; return Parse::Refused; };
    if (bytes.size() > request_limit) return refuse("request too large");
    const auto end = bytes.find("\r\n\r\n");
    if (end == std::string::npos) return Parse::Incomplete;
    const std::string line = bytes.substr(0, bytes.find("\r\n"));
    const auto first = line.find(' '), last = line.rfind(' ');
    if (first == std::string::npos || last == first || line.compare(last + 1, 7, "HTTP/1.") != 0) return refuse("not an HTTP request");
    Request request;
    request.method = line.substr(0, first);
    const std::string target = line.substr(first + 1, last - first - 1);
    const auto question = target.find('?');
    const std::string path = target.substr(0, question), prefix = base_path;
    if (path.compare(0, prefix.size(), prefix) != 0) return refuse("path not allowed");
    request.path = path.substr(prefix.size());
    const Route *route = find_route(request.path);
    if (!route) return refuse("path not allowed");
    if (request.method != route->method) return refuse("method not allowed");
    request.kind = route->kind;

    std::size_t length = 0;
    for (std::size_t at = bytes.find("\r\n") + 2; at < end;) {
        const auto next = bytes.find("\r\n", at);
        const std::string header = bytes.substr(at, next - at);
        const auto colon = header.find(':');
        if (colon != std::string::npos && lowered(header.substr(0, colon)) == "content-length") {
            std::string value = header.substr(colon + 1);
            value.erase(0, value.find_first_not_of(' '));
            if (!whole_number(value) || value.size() > 6) return refuse("bad content length");
            length = std::size_t(std::stoul(value));
        }
        at = next + 2;
    }
    const std::size_t have = bytes.size() - end - 4;
    if (route->kind == Kind::SignIn) {
        if (!length || length > ticket_limit) return refuse("ticket size");
        if (have < length) return Parse::Incomplete;
        request.body = bytes.substr(end + 4, length);
    } else if (length) return refuse("unexpected request body");

    const std::string query = question == std::string::npos ? "" : target.substr(question + 1);
    for (const char *name : route->fields) {
        if (!name) break;
        int seen = 0;
        std::string value;
        for (std::size_t at = 0; at <= query.size();) {
            const auto stop = std::min(query.find('&', at), query.size());
            const std::string field = query.substr(at, stop - at);
            const auto equals = field.find('=');
            if (equals != std::string::npos && field.compare(0, equals, name) == 0) { value = field.substr(equals + 1); ++seen; }
            at = stop + 1;
        }
        if (seen != 1 || !whole_number(value)) return refuse("field missing or not a number");
        request.query += (request.query.empty() ? "" : "&") + std::string(name) + "=" + value;
    }
    out = std::move(request);
    return Parse::Complete;
}

std::string session_cookie(const std::string &set_cookie) {
    const std::string pair = set_cookie.substr(0, set_cookie.find(';'));
    const auto equals = pair.find('=');
    if (equals == std::string::npos || !equals || equals + 1 == pair.size() || pair.size() > cookie_limit) return "";
    for (std::size_t i = 0; i < pair.size(); ++i) {
        const unsigned char c = (unsigned char)pair[i];
        const bool word = std::isalnum(c) || std::strchr("!#$%&'*+-.^_`|~", c);
        if (c <= ' ' || c >= 127 || (i < equals ? !word : i > equals && std::strchr("\",;\\", c))) return "";
    }
    return pair;
}

struct Exchange::State {
    std::mutex mutex;
    enum class Stage { Collecting, Waiting, Ready, Failed } stage = Stage::Collecting;
    std::string bytes;  // the request, then the reply
    std::size_t taken = 0;
    Request request;
    bool abandoned = false;  // the game closed the connection
    Clock::time_point began = Clock::now(), queued{};
    ~State() { wipe(bytes); wipe(request.body); }
};

Exchange::Exchange(std::shared_ptr<Service> service) : service_(std::move(service)), state_(std::make_shared<State>()) {}
Exchange::~Exchange() {
    std::lock_guard<std::mutex> lock(state_->mutex);
    state_->abandoned = true;
}

bool Exchange::send(const char *data, std::size_t size) {
    {
        std::lock_guard<std::mutex> lock(state_->mutex);
        if (state_->stage != State::Stage::Collecting) return false;
        // Reserved once, so that a ticket is not left behind in an outgrown buffer.
        if (state_->bytes.capacity() < request_limit) state_->bytes.reserve(request_limit + 1);
        const char *reason = "";
        Parse parsed = Parse::Refused;
        if (size > request_limit - state_->bytes.size()) reason = "request too large";
        else {
            state_->bytes.append(data, size);
            parsed = parse_request(state_->bytes, state_->request, reason);
        }
        if (parsed == Parse::Incomplete) return true;
        wipe(state_->bytes);
        if (parsed == Parse::Refused) {
            state_->stage = State::Stage::Failed;
            service_->note(std::string("refused a request: ") + reason);
            return false;
        }
        state_->stage = State::Stage::Waiting;
        state_->queued = Clock::now();
    }
    if (service_->submit(state_)) return true;
    std::lock_guard<std::mutex> lock(state_->mutex);
    state_->stage = State::Stage::Failed;
    return false;
}

Exchange::Read Exchange::receive(char *out, std::size_t capacity, std::size_t &count) {
    count = 0;
    std::lock_guard<std::mutex> lock(state_->mutex);
    switch (state_->stage) {
    case State::Stage::Failed: return Read::Failed;
    case State::Stage::Collecting: case State::Stage::Waiting:
        if (Clock::now() - state_->began < std::chrono::seconds(service_->settings_.exchange_seconds)) return Read::Pending;
        state_->stage = State::Stage::Failed;
        return Read::Failed;
    case State::Stage::Ready: break;
    }
    count = std::min(capacity, state_->bytes.size() - state_->taken);
    if (!count) return state_->taken == state_->bytes.size() ? Read::End : Read::Pending;
    std::memcpy(out, state_->bytes.data() + state_->taken, count);
    state_->taken += count;
    return Read::Data;
}

Service::Service(Settings settings) : settings_(std::move(settings)), started_(Clock::now()) {}
Service::~Service() { forget_session(); }

void Service::stop(bool wait) {
    std::unique_lock<std::mutex> lock(mutex_);
    stopping_ = true;
    wake_.notify_all();
    if (wait) idle_.wait(lock, [&] { return !running_; });
}

void Service::note(const std::string &line) const { if (settings_.log) settings_.log(line); }

bool Service::submit(Work work) {
    std::lock_guard<std::mutex> lock(mutex_);
    if (stopping_ || !settings_.target.usable() || queue_.size() >= queue_limit) return false;
    if (!running_) {
        // Detached, and holding the service: the game's exit never waits for the network.
        try { std::thread([self = shared_from_this()] { self->run(); }).detach(); }
        catch (const std::system_error &) { return false; }
        running_ = true;
    }
    queue_.push_back(std::move(work));
    wake_.notify_all();
    return true;
}

void Service::run() {
    for (;;) {
        Work work;
        {
            std::unique_lock<std::mutex> lock(mutex_);
            wake_.wait(lock, [&] { return stopping_ || !queue_.empty(); });
            if (stopping_) {
                forget_session();
                queue_.clear(); running_ = false;
                idle_.notify_all();
                return;
            }
            work = std::move(queue_.front());
            queue_.pop_front();
        }
        try { perform(*work); }
        catch (const std::exception &) { finish(*work, ""); }
    }
}

void Service::forget_session() { wipe(cookie_); wipe(ticket_); may_sign_in_again_ = false; }

void Service::finish(Exchange::State &work, std::string reply) {
    std::lock_guard<std::mutex> lock(work.mutex);
    if (work.stage != Exchange::State::Stage::Waiting) return;
    work.stage = reply.empty() ? Exchange::State::Stage::Failed : Exchange::State::Stage::Ready;
    work.bytes = std::move(reply);
}

portal::Response Service::transfer(const Request &request, bool repeat) {
    const Route &route = *find_route(request.path);
    const auto began = Clock::now();
    portal::Response response;
    if (!transport_) transport_ = settings_.transport();
    if (!transport_) response.error = "no HTTPS in this build";
    else {
        transport_->set_limits({settings_.request_seconds, route.reply_limit});
        portal::Headers headers{{"Accept", "*/*"}};
        if (request.kind == Kind::SignIn) headers.push_back({"Content-Type", "application/octet-stream"});
        else if (!cookie_.empty()) headers.push_back({"Cookie", cookie_});
        response = transport_->send(request.method,
                                    "https://" + settings_.target.host + ":" + std::to_string(settings_.target.port) + base_path +
                                        request.path + (request.query.empty() ? "" : "?" + request.query),
                                    request.body, headers);
    }
    const auto ms = [](Clock::duration d) { return (long long)std::chrono::duration_cast<std::chrono::milliseconds>(d).count(); };
    char line[256];
    std::snprintf(line, sizeof line, "#%u at=%.1fs %s %s%s status=%d ms=%lld bytes=%zu", ++requests_,
                  double(ms(began - started_)) / 1000, request.method.c_str(), request.path.c_str(), repeat ? " (again)" : "",
                  response.status, ms(Clock::now() - began), response.body.size());
    note(line + (response.status ? std::string() : " error=" + plain(response.error)));
    unreachable_at_ = response.status ? Clock::time_point{} : Clock::now();
    return response;
}

bool Service::sign_in(const std::string &ticket, bool repeat, portal::Response &response) {
    Request request;
    request.kind = Kind::SignIn; request.method = "POST"; request.path = routes[0].path; request.body = ticket;
    response = transfer(request, repeat);
    wipe(request.body);
    wipe(cookie_);
    if (response.status != 200) return false;
    if (const auto *header = portal::find_header(response.headers, "set-cookie")) cookie_ = session_cookie(*header);
    return true;
}

void Service::perform(Exchange::State &work) {
    Request request;
    {
        std::lock_guard<std::mutex> lock(work.mutex);
        if (work.stage != Exchange::State::Stage::Waiting) return;
        // A sign-out counts even when the game no longer waits for its answer.
        if (work.abandoned && work.request.kind != Kind::SignOut) return;
        std::swap(request, work.request);
    }
    // One failed connection answers everything already waiting, so an unreachable server costs the
    // game one wait and not one for each request of a page.
    if (unreachable_at_ != Clock::time_point{} && work.queued < unreachable_at_) {
        if (request.kind != Kind::Stats) forget_session();
        wipe(request.body);
        return finish(work, "");
    }
    portal::Response response;
    if (request.kind == Kind::SignIn) {
        forget_session();
        if (sign_in(request.body, false, response)) {
            ticket_ = request.body;
            may_sign_in_again_ = true;
        }
        wipe(request.body);
    } else {
        response = transfer(request, false);
        if (request.kind == Kind::SignOut) forget_session();
        else if (response.status == 401) {
            // The server no longer knows the session. Once, and not again until a request has
            // worked: the same ticket, then the same request.
            if (may_sign_in_again_ && !ticket_.empty()) {
                may_sign_in_again_ = false;
                portal::Response again;
                if (sign_in(ticket_, true, again)) {
                    response = transfer(request, true);
                    may_sign_in_again_ = response.status == 200;
                }
            }
            if (response.status == 401) forget_session();
        }
    }
    if (!response.status) return finish(work, "");
    if (response.status >= 300 && response.status < 400) {
        note("refused a redirect");
        return finish(work, "");
    }
    const Route &route = *find_route(request.path);
    const bool good = response.status == 200;
    const std::string body = good ? std::move(response.body) : std::string();
    finish(work, "HTTP/1.0 " + std::to_string(response.status) + (good ? " OK" : " Error") + "\r\nContent-Type: " + route.reply_type +
                     "\r\nContent-Length: " + std::to_string(body.size()) + "\r\nConnection: close\r\n\r\n" + body);
}
}  // namespace mag::stats
