// The stats service over the platform's real HTTPS transport, once:
//   mag_stats_https <host> <port> <seconds> [exit=<microseconds>] <request>...
// With exit=, the process exits normally that long after handing the first request over.
// Each request is "login", "career" or "logout", sent in order. Prints what the game would read.
#include "mag_stats_service.h"
#include <cstdio>
#include <cstdlib>
#include <string>
#include <thread>
#include <vector>
int main(int argc, char **argv) {
    using namespace mag::stats;
    if (argc < 5) return 2;
    Settings settings;
    settings.target.host = argv[1]; settings.target.port = std::atoi(argv[2]);
    settings.request_seconds = std::atoi(argv[3]);
    settings.log = [](const std::string &line) { std::fprintf(stderr, "%s\n", line.c_str()); };
    auto service = std::make_shared<Service>(std::move(settings));
    long leave = -1;
    int first = 4;
    if (std::string(argv[4]).rfind("exit=", 0) == 0) { leave = std::atol(argv[4] + 5); first = 5; }
    for (int i = first; i < argc; ++i) {
        const std::string what = argv[i];
        const std::string request =
            what == "login" ? "POST /svo/account/SP_Login_Submit_MAG.do?MediusAccountName=Hidden&sig=ff HTTP/1.0\r\nX-SVOMac: 00\r\nContent-Length: 14\r\n\r\nmade-up-ticket"
            : what == "logout" ? "GET /svo/account/Account_Logout.do HTTP/1.0\r\n\r\n"
                               : "GET /svo/stats/Stats_CareerStatsByID.do?PlayerID=777&gameMode=0&sig=ff HTTP/1.0\r\n\r\n";
        Exchange exchange(service);
        if (!exchange.send(request.data(), request.size())) { std::puts("REFUSED"); continue; }
        if (leave >= 0) {
            std::this_thread::sleep_for(std::chrono::microseconds(leave));
            std::exit(0);  // the worker is still at it: not stopped, the worst case
        }
        for (std::string reply;;) {
            char buffer[256]; std::size_t n = 0;
            const auto got = exchange.receive(buffer, sizeof buffer, n);
            if (got == Exchange::Read::Data) reply.append(buffer, n);
            else if (got == Exchange::Read::Pending) std::this_thread::sleep_for(std::chrono::milliseconds(2));
            else {
                const auto body = reply.find("\r\n\r\n");
                std::printf("%s\n", got == Exchange::Read::Failed ? "FAILED" : (reply.substr(9, 3) + " " + reply.substr(body + 4)).c_str());
                break;
            }
        }
    }
    service->stop(std::chrono::seconds(30));
}
