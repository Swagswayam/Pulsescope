#include <curl/curl.h>
#include <dirent.h>
#include <sys/statvfs.h>
#include <unistd.h>

#include <chrono>
#include <fstream>
#include <map>
#include <sstream>

#include "platform.hpp"
#include "select.hpp"

struct Sampler::Impl {
    unsigned long long total = 0, idle = 0;
    std::map<long, unsigned long long> proc_ticks;
};

Sampler::Sampler() : impl_(new Impl) { curl_global_init(CURL_GLOBAL_DEFAULT); }
Sampler::~Sampler() { delete impl_; curl_global_cleanup(); }

static std::optional<std::string> first_line(const std::string& path) {
    std::ifstream f(path);
    std::string s;
    if (!std::getline(f, s)) return std::nullopt;
    return s;
}

Sample Sampler::read() {
    Sample s;
    s.ts_ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                  std::chrono::system_clock::now().time_since_epoch()).count();

    std::ifstream stat("/proc/stat");
    std::string cpu;
    unsigned long long v[8] = {}, total = 0;
    stat >> cpu;
    for (auto& x : v) { stat >> x; total += x; }
    const unsigned long long idle = v[3] + v[4];
    const double dt = impl_->total ? double(total - impl_->total) : 0;
    if (dt > 0) s.cpu_pct = 100.0 * (1.0 - double(idle - impl_->idle) / dt);
    impl_->total = total;
    impl_->idle = idle;

    std::ifstream mem("/proc/meminfo");
    std::string key, unit;
    double kb, mem_total = 0, mem_avail = 0;
    while (mem >> key >> kb) {
        if (key == "MemTotal:") mem_total = kb;
        if (key == "MemAvailable:") mem_avail = kb;
        std::getline(mem, unit);
    }
    if (mem_total > 0) s.mem_pct = 100.0 * (1.0 - mem_avail / mem_total);

    struct statvfs fs;
    if (statvfs("/", &fs) == 0 && fs.f_blocks)
        s.disk_pct = 100.0 * (1.0 - double(fs.f_bavail) / double(fs.f_blocks));

    for (const char* bat : {"/sys/class/power_supply/BAT0", "/sys/class/power_supply/BAT1"}) {
        auto cap = first_line(std::string(bat) + "/capacity");
        if (!cap) continue;
        s.battery_pct = std::stod(*cap);
        auto st = first_line(std::string(bat) + "/status");
        if (st) s.on_ac = *st != "Discharging";
        break;
    }

    std::vector<Process> all;
    std::map<long, unsigned long long> seen;
    const double page_mb = sysconf(_SC_PAGESIZE) / 1048576.0;
    if (DIR* dir = opendir("/proc")) {
        while (dirent* e = readdir(dir)) {
            const long pid = std::strtol(e->d_name, nullptr, 10);
            if (pid <= 0) continue;
            auto line = first_line("/proc/" + std::string(e->d_name) + "/stat");
            if (!line) continue;  // the process exited
            const auto open = line->find('('), close = line->rfind(')');
            if (open == std::string::npos || close == std::string::npos) continue;
            std::istringstream rest(line->substr(close + 2));
            std::string field;
            unsigned long long utime = 0, stime = 0;
            long long rss = 0;
            for (int i = 3; i <= 24 && rest >> field; ++i) {
                if (i == 14) utime = std::stoull(field);
                if (i == 15) stime = std::stoull(field);
                if (i == 24) rss = std::stoll(field);
            }
            Process p;
            p.pid = pid;
            p.name = line->substr(open + 1, close - open - 1);
            p.mem_mb = rss * page_mb;
            const auto ticks = utime + stime;
            auto old = impl_->proc_ticks.find(pid);
            if (dt > 0 && old != impl_->proc_ticks.end() && ticks >= old->second)
                p.cpu_pct = 100.0 * double(ticks - old->second) / dt;
            seen[pid] = ticks;
            all.push_back(p);
        }
        closedir(dir);
    }
    impl_->proc_ticks.swap(seen);
    s.processes = top_processes(std::move(all));
    return s;
}

static size_t discard(char*, size_t size, size_t n, void*) { return size * n; }

int http_post(const std::string& url, const std::string& token, const std::string& body) {
    CURL* c = curl_easy_init();
    if (!c) return 0;
    curl_slist* h = curl_slist_append(nullptr, "Content-Type: application/json");
    h = curl_slist_append(h, ("Authorization: Bearer " + token).c_str());
    curl_easy_setopt(c, CURLOPT_URL, url.c_str());
    curl_easy_setopt(c, CURLOPT_HTTPHEADER, h);
    curl_easy_setopt(c, CURLOPT_POSTFIELDS, body.c_str());
    curl_easy_setopt(c, CURLOPT_TIMEOUT, 10L);
    curl_easy_setopt(c, CURLOPT_WRITEFUNCTION, discard);
    long status = 0;
    if (curl_easy_perform(c) == CURLE_OK) curl_easy_getinfo(c, CURLINFO_RESPONSE_CODE, &status);
    curl_slist_free_all(h);
    curl_easy_cleanup(c);
    return int(status);
}
