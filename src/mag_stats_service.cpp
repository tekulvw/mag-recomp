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

using portal::wipe;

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

// Whether the request so far is, or may be, a sign-in or sign-out.
bool changes_session(const std::string &bytes) {
    const std::string target = bytes.substr(0, bytes.find("\r\n"));
    return target.find("/account/") != std::string::npos;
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

int count_cookies(const portal::Headers &headers) {
    int count = 0;
    for (const auto &[name, value] : headers) {
        if (lowered(name) != "set-cookie") continue;
        ++count;
        // A comma starts another cookie when a name and "=" follow; the one in a date does not.
        for (std::size_t at = value.find(','); at != std::string::npos; at = value.find(',', at + 1)) {
            const auto start = value.find_first_not_of(' ', at + 1);
            const auto end = start == std::string::npos ? start : value.find_first_of("=;, ", start);
            if (end != std::string::npos && end > start && value[end] == '=') ++count;
        }
    }
    return count;
}

struct Exchange::State {
    std::mutex mutex;
    enum class Stage { Collecting, Waiting, Ready, Failed } stage = Stage::Collecting;
    std::string bytes;  // the request, then the reply
    std::size_t taken = 0;
    Request request;
    unsigned epoch = 0;
    bool abandoned = false;  // the game closed the connection
    Clock::time_point began = Clock::now(), queued{};
    ~State() { wipe(bytes); wipe(request.body); }
};

Exchange::Exchange(std::shared_ptr<Service> service) : service_(std::move(service)), state_(std::make_shared<State>()) {}
Exchange::~Exchange() {
    std::lock_guard<std::mutex> lock(state_->mutex);
    state_->abandoned = true;
    if (state_->stage == State::Stage::Collecting) gave_up_collecting();
}
// The request never became whole. With the state's lock held.
void Exchange::gave_up_collecting() {
    state_->stage = State::Stage::Failed;
    if (service_ && changes_session(state_->bytes)) service_->session_change_lost();
    wipe(state_->bytes);
}

bool Exchange::send(const char *data, std::size_t size) {
    if (!service_) return false;
    {
        std::lock_guard<std::mutex> lock(state_->mutex);
        if (state_->stage != State::Stage::Collecting) return false;
        // Reserved once, so that a ticket is not left behind in an outgrown buffer.
        if (state_->bytes.capacity() < request_limit) state_->bytes.reserve(request_limit + 1);
        const char *reason = "";
        Parse parsed = Parse::Refused;
        const std::size_t room = request_limit - state_->bytes.size();
        state_->bytes.append(data, std::min(size, room));
        if (size > room) reason = "request too large";
        else parsed = parse_request(state_->bytes, state_->request, reason);
        if (parsed == Parse::Incomplete) return true;
        if (parsed == Parse::Refused) {
            gave_up_collecting();
            service_->note(std::string("refused a request: ") + reason);
            return false;
        }
        wipe(state_->bytes);
        state_->stage = State::Stage::Waiting;
        state_->queued = Clock::now();
    }
    if (service_->submit(state_)) return true;
    std::lock_guard<std::mutex> lock(state_->mutex);
    state_->stage = State::Stage::Failed;
    wipe(state_->request.body);
    return false;
}

Exchange::Read Exchange::receive(char *out, std::size_t capacity, std::size_t &count) {
    count = 0;
    if (!service_) return Read::Failed;
    std::lock_guard<std::mutex> lock(state_->mutex);
    switch (state_->stage) {
    case State::Stage::Failed: return Read::Failed;
    case State::Stage::Collecting: case State::Stage::Waiting:
        if (Clock::now() - state_->began < std::chrono::seconds(service_->settings_.exchange_seconds)) return Read::Pending;
        if (state_->stage == State::Stage::Collecting) gave_up_collecting();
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

void Service::stop(std::chrono::milliseconds most) {
    std::unique_lock<std::mutex> lock(mutex_);
    stopping_ = true;
    wake_.notify_all();
    if (most.count() > 0) idle_.wait_for(lock, most, [&] { return !running_; });
}

void Service::note(const std::string &line) const { if (settings_.log) settings_.log(line); }

void Service::session_change_lost() {
    std::lock_guard<std::mutex> lock(mutex_);
    ++epoch_;
    stale_ = true;
    wake_.notify_all();
}

bool Service::still_current(unsigned epoch) {
    std::lock_guard<std::mutex> lock(mutex_);
    return !stopping_ && epoch == epoch_;
}

bool Service::submit(Work work) {
    std::lock_guard<std::mutex> lock(mutex_);
    const bool change = work->request.kind != Kind::Stats;
    if (change) ++epoch_;
    work->epoch = epoch_;
    auto refuse = [&] {
        if (change) { stale_ = true; wake_.notify_all(); }
        return false;
    };
    if (stopping_ || !settings_.target.usable() || queue_.size() >= queue_limit) return refuse();
    if (!running_) {
        // Detached, and holding the service: the game's exit waits for it only briefly (stop).
        try { std::thread([self = shared_from_this()] { self->run(); }).detach(); }
        catch (const std::system_error &) { return refuse(); }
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
            wake_.wait(lock, [&] { return stopping_ || stale_ || !queue_.empty(); });
            if (stopping_) {
                forget_session();
                queue_.clear(); running_ = false;
                idle_.notify_all();
                return;
            }
            if (queue_.empty()) {  // stale: nothing queued before the lost change needs the session now
                stale_ = false;
                if (session_epoch_ != epoch_) forget_session();
                continue;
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
    if (transport_) {
        transport_->set_limits({settings_.request_seconds, route.reply_limit});
        portal::Headers headers{{"Accept", "*/*"}};
        if (request.kind == Kind::SignIn) headers.push_back({"Content-Type", "application/octet-stream"});
        else if (!cookie_.empty()) headers.push_back({"Cookie", cookie_});
        response = transport_->send(request.method,
                                    "https://" + settings_.target.host + ":" + std::to_string(settings_.target.port) + base_path +
                                        request.path + (request.query.empty() ? "" : "?" + request.query),
                                    request.body, headers);
        for (auto &header : headers) wipe(header.second);
    }
    const auto ms = [](Clock::duration d) { return (long long)std::chrono::duration_cast<std::chrono::milliseconds>(d).count(); };
    char line[256];
    std::snprintf(line, sizeof line, "#%u at=%.1fs %s %s%s status=%d ms=%lld bytes=%zu", ++requests_,
                  double(ms(began - started_)) / 1000, request.method.c_str(), request.path.c_str(), repeat ? " (again)" : "",
                  response.status, ms(Clock::now() - began), response.body.size());
    // Only the reason's fixed name: the transport's own text can carry the server's address.
    note(line + (response.status ? std::string() : std::string(" error=") + portal::failure_text(response.failure)));
    const bool answered = response.status || response.failure == portal::Failure::TooLarge || response.failure == portal::Failure::BadReply;
    unreachable_at_ = answered ? Clock::time_point{} : Clock::now();
    return response;
}

// False when there is no session afterwards: response.status is then the server's answer, or 0.
bool Service::sign_in(const std::string &ticket, bool repeat, portal::Response &response) {
    Request request;
    request.kind = Kind::SignIn; request.method = "POST"; request.path = routes[0].path; request.body = ticket;
    response = transfer(request, repeat);
    wipe(request.body);
    wipe(cookie_);
    if (response.status == 200) {
        const int cookies = count_cookies(response.headers);
        if (cookies == 1) cookie_ = session_cookie(*portal::find_header(response.headers, "set-cookie"));
        if (cookie_.empty()) {
            note(cookies > 1 ? "refused the sign-in reply: more than one cookie" : "refused the sign-in reply: no usable session cookie");
            response.status = 0;
        }
    }
    for (auto &header : response.headers) wipe(header.second);
    return response.status == 200;
}

void Service::perform(Exchange::State &work) {
    Request request;
    unsigned epoch;
    bool wanted;  // the game still waits for the answer
    {
        std::lock_guard<std::mutex> lock(work.mutex);
        epoch = work.epoch;
        wanted = work.stage == Exchange::State::Stage::Waiting && !work.abandoned;
        std::swap(request, work.request);
    }
    // Before anything can return early: a sign-in ends the session before it, and any other request
    // may use only its own epoch's session (a sign-out, the one it ends).
    if (request.kind == Kind::SignIn || session_epoch_ != epoch - (request.kind == Kind::SignOut ? 1 : 0)) forget_session();
    // A sign-out counts even when the game no longer waits for its answer.
    const bool sign_out_left = request.kind == Kind::SignOut && !cookie_.empty();
    // One failed connection answers everything already waiting, so an unreachable server costs the
    // game one wait and not one for each request of a page.
    const bool unreachable = unreachable_at_ != Clock::time_point{} && work.queued < unreachable_at_;
    if ((!wanted && !sign_out_left) || unreachable) {
        if (request.kind == Kind::SignOut) forget_session();
        wipe(request.body);
        return finish(work, "");
    }
    portal::Response response;
    if (request.kind == Kind::SignIn) {
        if (sign_in(request.body, false, response)) {
            std::swap(ticket_, request.body);
            session_epoch_ = epoch;
            may_sign_in_again_ = true;
        }
        wipe(request.body);
    } else {
        response = transfer(request, false);
        if (request.kind == Kind::SignOut) forget_session();
        else if (response.status == 401) {
            // The server no longer knows the session (it lasts an hour at most): one new sign-in
            // with the same ticket, and the same request once more. Another sign-in is allowed only
            // after that repeat was answered with 200, and none once the game has signed in or out.
            if (may_sign_in_again_ && !ticket_.empty() && still_current(epoch)) {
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
