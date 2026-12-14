// Keeps the report small: the top five processes by CPU plus the top five by memory.
#pragma once
#include <algorithm>
#include <set>
#include "platform.hpp"

inline std::vector<Process> top_processes(std::vector<Process> all, size_t n = 5) {
    std::vector<Process> out;
    std::set<long> seen;
    auto take = [&](auto less) {
        std::sort(all.begin(), all.end(), less);
        for (size_t i = 0; i < all.size() && i < n; ++i)
            if (seen.insert(all[i].pid).second) out.push_back(all[i]);
    };
    take([](const Process& a, const Process& b) { return a.cpu_pct > b.cpu_pct; });
    take([](const Process& a, const Process& b) { return a.mem_mb > b.mem_mb; });
    return out;
}
