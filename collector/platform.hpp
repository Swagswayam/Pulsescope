// OS-specific readings behind one interface.
#pragma once
#include <optional>
#include <string>
#include <vector>

struct Process {
    long pid = 0;
    std::string name;
    double cpu_pct = 0;  // share of the whole machine since the previous sample
    double mem_mb = 0;
};

struct Sample {
    long long ts_ms = 0;
    double cpu_pct = 0, mem_pct = 0, disk_pct = 0;
    std::optional<double> battery_pct;
    std::optional<bool> on_ac;
    std::vector<Process> processes;
};

class Sampler {
public:
    Sampler();
    ~Sampler();
    Sample read();  // CPU figures are deltas against the previous call
private:
    struct Impl;
    Impl* impl_;
};

// Returns the HTTP status, or 0 if the server could not be reached.
int http_post(const std::string& url, const std::string& token, const std::string& body);
