// PulseScope collector: sample, write to disk, then send oldest first.
#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <random>
#include <sstream>
#include <thread>

#include "platform.hpp"

namespace fs = std::filesystem;

static std::string env(const char* name, const std::string& fallback) {
    const char* v = std::getenv(name);
    return v && *v ? v : fallback;
}

// Escapes a string for JSON and replaces non-ASCII bytes, so any process name is safe.
static std::string json_str(const std::string& s) {
    std::string out = "\"";
    for (unsigned char c : s.substr(0, 100)) {
        if (c == '"' || c == '\\') { out += '\\'; out += char(c); }
        else if (c < 0x20 || c >= 0x7f) out += '?';
        else out += char(c);
    }
    return out + "\"";
}

static std::string to_json(const Sample& s) {
    std::ostringstream o;
    o.precision(2);
    o << std::fixed << "{\"ts_ms\":" << s.ts_ms << ",\"cpu_pct\":" << std::clamp(s.cpu_pct, 0.0, 100.0)
      << ",\"mem_pct\":" << std::clamp(s.mem_pct, 0.0, 100.0) << ",\"disk_pct\":" << std::clamp(s.disk_pct, 0.0, 100.0);
    if (s.battery_pct) o << ",\"battery_pct\":" << *s.battery_pct;
    if (s.on_ac) o << ",\"on_ac\":" << (*s.on_ac ? "true" : "false");
    o << ",\"processes\":[";
    for (size_t i = 0; i < s.processes.size(); ++i) {
        const auto& p = s.processes[i];
        o << (i ? "," : "") << "{\"pid\":" << p.pid << ",\"name\":" << json_str(p.name)
          << ",\"cpu_pct\":" << std::clamp(p.cpu_pct, 0.0, 100.0) << ",\"mem_mb\":" << p.mem_mb << "}";
    }
    o << "]}";
    return o.str();
}

static std::vector<fs::path> spooled(const fs::path& dir) {
    std::vector<fs::path> files;
    for (const auto& e : fs::directory_iterator(dir))
        if (e.path().extension() == ".json") files.push_back(e.path());
    std::sort(files.begin(), files.end());  // names start with the timestamp
    return files;
}

int main() {
    const std::string server = env("PS_SERVER", "http://localhost:8000");
    const std::string token = env("PS_TOKEN", "");
    const int interval = std::max(1, std::atoi(env("PS_INTERVAL", "5").c_str()));
    const int batch_size = std::clamp(std::atoi(env("PS_BATCH", "6").c_str()), 1, 100);
    const size_t max_files = 5000;  // bounds disk use during a long outage
    const fs::path spool = env("PS_SPOOL", "spool");
    if (token.empty()) {
        std::cerr << "PS_TOKEN is not set; register the device first\n";
        return 2;
    }
    fs::create_directories(spool);

    std::mt19937_64 rng(std::random_device{}());
    Sampler sampler;
    sampler.read();  // first call only sets the CPU baseline
    std::vector<std::string> batch;
    int failures = 0;
    auto retry_at = std::chrono::steady_clock::now();
    auto next = std::chrono::steady_clock::now();

    while (true) {
        next += std::chrono::seconds(interval);
        std::this_thread::sleep_until(next);
        const Sample s = sampler.read();
        batch.push_back(to_json(s));

        if (int(batch.size()) >= batch_size) {
            char id[64];
            std::snprintf(id, sizeof id, "%013lld-%08x", s.ts_ms, unsigned(rng()));
            const fs::path tmp = spool / (std::string(id) + ".tmp");
            {
                std::ofstream f(tmp, std::ios::binary);
                f << "{\"batch_id\":\"" << id << "\",\"samples\":[";
                for (size_t i = 0; i < batch.size(); ++i) f << (i ? "," : "") << batch[i];
                f << "]}";
            }
            fs::rename(tmp, fs::path(tmp).replace_extension(".json"));  // never leave half a batch
            batch.clear();
            auto files = spooled(spool);
            for (size_t i = 0; files.size() > max_files && i < files.size() - max_files; ++i) fs::remove(files[i]);
        }

        if (std::chrono::steady_clock::now() < retry_at) continue;
        int sent = 0;
        for (const auto& file : spooled(spool)) {
            std::ostringstream body;
            body << std::ifstream(file, std::ios::binary).rdbuf();
            const int status = http_post(server + "/v1/metrics", token, body.str());
            if (status >= 200 && status < 300) {
                fs::remove(file);
                failures = 0;
                if (++sent >= 20) break;  // drain a backlog gradually
            } else if (status == 400 || status == 413 || status == 422) {
                std::cerr << "server rejected " << file.filename() << " (" << status << "), dropping\n";
                fs::remove(file);
            } else {
                // Unreachable, overloaded or unauthorised: keep the data, back off with jitter.
                failures = std::min(failures + 1, 6);
                const int wait = 1 << failures;
                retry_at = std::chrono::steady_clock::now() +
                           std::chrono::milliseconds(wait * 500 + rng() % (wait * 500));
                std::cerr << "send failed (status " << status << "), retrying later\n";
                break;
            }
        }
    }
}
