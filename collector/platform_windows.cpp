#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <psapi.h>
#include <tlhelp32.h>
#include <winhttp.h>

#include <chrono>
#include <map>

#include "platform.hpp"
#include "select.hpp"

static unsigned long long u64(const FILETIME& f) {
    return (static_cast<unsigned long long>(f.dwHighDateTime) << 32) | f.dwLowDateTime;
}

static std::wstring widen(const std::string& s) {
    const int n = MultiByteToWideChar(CP_UTF8, 0, s.data(), int(s.size()), nullptr, 0);
    std::wstring w(n, 0);
    MultiByteToWideChar(CP_UTF8, 0, s.data(), int(s.size()), w.data(), n);
    return w;
}

static std::string narrow(const wchar_t* w) {
    const int n = WideCharToMultiByte(CP_UTF8, 0, w, -1, nullptr, 0, nullptr, nullptr);
    if (n <= 1) return "";
    std::string s(n - 1, 0);
    WideCharToMultiByte(CP_UTF8, 0, w, -1, s.data(), n, nullptr, nullptr);
    return s;
}

struct Sampler::Impl {
    unsigned long long total = 0, idle = 0;
    std::map<long, unsigned long long> proc_time;
};

Sampler::Sampler() : impl_(new Impl) {}
Sampler::~Sampler() { delete impl_; }

Sample Sampler::read() {
    Sample s;
    s.ts_ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                  std::chrono::system_clock::now().time_since_epoch()).count();

    FILETIME fi, fk, fu;
    double dt = 0;
    if (GetSystemTimes(&fi, &fk, &fu)) {
        const auto total = u64(fk) + u64(fu);  // kernel time already includes idle
        const auto idle = u64(fi);
        if (impl_->total) dt = double(total - impl_->total);
        if (dt > 0) s.cpu_pct = 100.0 * (1.0 - double(idle - impl_->idle) / dt);
        impl_->total = total;
        impl_->idle = idle;
    }

    MEMORYSTATUSEX mem{};
    mem.dwLength = sizeof(mem);
    if (GlobalMemoryStatusEx(&mem)) s.mem_pct = 100.0 * (1.0 - double(mem.ullAvailPhys) / double(mem.ullTotalPhys));

    ULARGE_INTEGER avail, total_bytes, free_bytes;
    if (GetDiskFreeSpaceExW(L"C:\\", &avail, &total_bytes, &free_bytes) && total_bytes.QuadPart)
        s.disk_pct = 100.0 * (1.0 - double(free_bytes.QuadPart) / double(total_bytes.QuadPart));

    SYSTEM_POWER_STATUS power;
    if (GetSystemPowerStatus(&power)) {
        if (power.BatteryLifePercent != 255 && !(power.BatteryFlag & 128)) s.battery_pct = power.BatteryLifePercent;
        if (power.ACLineStatus != 255) s.on_ac = power.ACLineStatus == 1;
    }

    std::vector<Process> all;
    std::map<long, unsigned long long> seen;
    HANDLE snap = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
    if (snap != INVALID_HANDLE_VALUE) {
        PROCESSENTRY32W e{};
        e.dwSize = sizeof(e);
        for (BOOL ok = Process32FirstW(snap, &e); ok; ok = Process32NextW(snap, &e)) {
            HANDLE h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, e.th32ProcessID);
            if (!h) continue;  // protected system processes refuse access
            Process p;
            p.pid = long(e.th32ProcessID);
            p.name = narrow(e.szExeFile);
            FILETIME create, exit, kernel, user;
            if (GetProcessTimes(h, &create, &exit, &kernel, &user)) {
                const auto t = u64(kernel) + u64(user);
                auto old = impl_->proc_time.find(p.pid);
                if (dt > 0 && old != impl_->proc_time.end() && t >= old->second)
                    p.cpu_pct = 100.0 * double(t - old->second) / dt;
                seen[p.pid] = t;
            }
            PROCESS_MEMORY_COUNTERS pmc{};
            if (GetProcessMemoryInfo(h, &pmc, sizeof(pmc))) p.mem_mb = pmc.WorkingSetSize / 1048576.0;
            CloseHandle(h);
            all.push_back(p);
        }
        CloseHandle(snap);
    }
    impl_->proc_time.swap(seen);
    s.processes = top_processes(std::move(all));
    return s;
}

int http_post(const std::string& url, const std::string& token, const std::string& body) {
    const std::wstring wurl = widen(url);
    URL_COMPONENTS u{};
    u.dwStructSize = sizeof(u);
    wchar_t host[256], path[1024];
    u.lpszHostName = host;
    u.dwHostNameLength = 256;
    u.lpszUrlPath = path;
    u.dwUrlPathLength = 1024;
    if (!WinHttpCrackUrl(wurl.c_str(), 0, 0, &u)) return 0;

    DWORD status = 0, size = sizeof(status);
    HINTERNET session = WinHttpOpen(L"pulsescope", WINHTTP_ACCESS_TYPE_DEFAULT_PROXY, nullptr, nullptr, 0);
    if (!session) return 0;
    WinHttpSetTimeouts(session, 5000, 5000, 10000, 10000);
    HINTERNET conn = WinHttpConnect(session, host, u.nPort, 0);
    HINTERNET req = conn ? WinHttpOpenRequest(conn, L"POST", path, nullptr, WINHTTP_NO_REFERER,
                                              WINHTTP_DEFAULT_ACCEPT_TYPES,
                                              u.nScheme == INTERNET_SCHEME_HTTPS ? WINHTTP_FLAG_SECURE : 0)
                         : nullptr;
    if (req) {
        const std::wstring headers = L"Content-Type: application/json\r\nAuthorization: Bearer " + widen(token);
        if (WinHttpSendRequest(req, headers.c_str(), DWORD(-1), (LPVOID)body.data(), DWORD(body.size()),
                               DWORD(body.size()), 0) &&
            WinHttpReceiveResponse(req, nullptr))
            WinHttpQueryHeaders(req, WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER, nullptr, &status, &size,
                                nullptr);
        WinHttpCloseHandle(req);
    }
    if (conn) WinHttpCloseHandle(conn);
    WinHttpCloseHandle(session);
    return int(status);
}
