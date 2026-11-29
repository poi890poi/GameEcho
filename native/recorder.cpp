#include <algorithm>
#include <cerrno>
#include <chrono>
#include <csignal>
#include <cstdint>
#include <dirent.h>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <linux/perf_event.h>
#include <map>
#include <sstream>
#include <string>
#include <sys/syscall.h>
#include <thread>
#include <unistd.h>
#include <vector>

// Generic events are observations, not a vendor-independent DRAM byte counter.
static const char* names[] = {"instructions", "cycles", "cache_misses"};
static const uint64_t configs[] = {PERF_COUNT_HW_INSTRUCTIONS, PERF_COUNT_HW_CPU_CYCLES, PERF_COUNT_HW_CACHE_MISSES};
static volatile sig_atomic_t stopped = 0;
static void stop(int) { stopped = 1; }
static uint64_t now() {
    timespec t{}; clock_gettime(CLOCK_MONOTONIC, &t);
    return uint64_t(t.tv_sec) * 1000000000ULL + t.tv_nsec;
}
static std::string readText(const std::string& path) {
    std::ifstream f(path); std::stringstream s; s << f.rdbuf();
    std::string result = s.str();
    while (!result.empty() && (result.back() == '\n' || result.back() == '\r')) result.pop_back();
    return result;
}
static std::string quote(const std::string& s) {
    std::ostringstream o; o << '"';
    for (unsigned char c : s) {
        if (c == '"' || c == '\\') o << '\\' << c;
        else if (c < 32 || c >= 127) o << "\\u00" << std::hex << std::setw(2) << std::setfill('0') << int(c) << std::dec;
        else o << c;
    }
    o << '"'; return o.str();
}
struct Stat { std::string name; uint64_t start = 0, cpu = 0; int core = -1; };
static bool statFor(int pid, int tid, Stat& result) {
    const std::string base = "/proc/" + std::to_string(pid) + "/task/" + std::to_string(tid);
    std::string s = readText(base + "/stat");
    size_t l = s.find('('), r = s.rfind(')');
    if (l == std::string::npos || r == std::string::npos || r < l) return false;
    result.name = s.substr(l + 1, r - l - 1);
    std::istringstream stream(s.substr(r + 2));
    std::vector<std::string> v; std::string item; while (stream >> item) v.push_back(item);
    if (v.size() < 37) return false;
    try {
        result.start = std::stoull(v[19]); result.core = std::stoi(v[36]);
        result.cpu = (std::stoull(v[11]) + std::stoull(v[12])) * 1000000000ULL / sysconf(_SC_CLK_TCK);
        std::istringstream sched(readText(base + "/schedstat")); uint64_t runtime;
        if (sched >> runtime) result.cpu = runtime;
    } catch (...) { return false; }
    return true;
}
struct Reading { uint64_t count = 0, enabled = 0, running = 0; };
struct Event {
    int fd = -1, error = 0; Reading previous{};
    explicit Event(int tid, uint64_t config) {
        perf_event_attr attr{}; attr.size = sizeof(attr); attr.type = PERF_TYPE_HARDWARE;
        attr.config = config; attr.exclude_kernel = 1; attr.exclude_hv = 1;
        attr.read_format = PERF_FORMAT_TOTAL_TIME_ENABLED | PERF_FORMAT_TOTAL_TIME_RUNNING;
        fd = int(syscall(__NR_perf_event_open, &attr, tid, -1, -1, PERF_FLAG_FD_CLOEXEC));
        if (fd < 0) error = errno;
    }
    Event(const Event&) = delete;
    Event(Event&& e) noexcept : fd(e.fd), error(e.error), previous(e.previous) { e.fd = -1; }
    ~Event() { if (fd >= 0) close(fd); }
    bool read(Reading& r) { return fd >= 0 && ::read(fd, &r, sizeof(r)) == sizeof(r); }
    std::string delta() {
        Reading r{};
        if (!read(r)) return "{\"raw\":null,\"error\":" + std::to_string(error ? error : errno) + "}";
        if (r.count < previous.count || r.enabled < previous.enabled || r.running < previous.running)
            return "{\"raw\":null,\"error\":\"counter_reset\"}";
        Reading d{r.count - previous.count, r.enabled - previous.enabled, r.running - previous.running};
        previous = r;
        std::ostringstream out;
        out << "{\"raw\":" << d.count << ",\"enabled_ns\":" << d.enabled << ",\"running_ns\":" << d.running << "}";
        return out.str();
    }
};
struct Task {
    Stat stat; std::vector<Event> events; uint64_t attached;
    Task(int tid, const Stat& s) : stat(s), attached(now()) {
        for (auto config : configs) events.emplace_back(tid, config);
        for (auto& event : events) event.read(event.previous);
    }
};
static std::vector<int> tids(int pid) {
    std::vector<int> result;
    DIR* dir = opendir(("/proc/" + std::to_string(pid) + "/task").c_str());
    if (!dir) return result;
    while (dirent* ent = readdir(dir)) if (ent->d_name[0] >= '0' && ent->d_name[0] <= '9') result.push_back(std::stoi(ent->d_name));
    closedir(dir); std::sort(result.begin(), result.end()); return result;
}
static std::string sensors(bool kgsl) {
    std::ostringstream s; s << "{\"cpu_khz\":[";
    for (long cpu = 0; cpu < sysconf(_SC_NPROCESSORS_CONF); ++cpu) {
        if (cpu) s << ',';
        s << quote(readText("/sys/devices/system/cpu/cpu" + std::to_string(cpu) + "/cpufreq/scaling_cur_freq"));
    }
    s << "],\"battery_current_ua\":" << quote(readText("/sys/class/power_supply/battery/current_now"))
      << ",\"battery_voltage_uv\":" << quote(readText("/sys/class/power_supply/battery/voltage_now"))
      << ",\"battery_temp_raw\":" << quote(readText("/sys/class/power_supply/battery/temp"))
      << ",\"battery_status\":" << quote(readText("/sys/class/power_supply/battery/status"));
    if (kgsl) s << ",\"kgsl_busy_total\":" << quote(readText("/sys/class/kgsl/kgsl-3d0/gpubusy"))
                << ",\"gpu_hz\":" << quote(readText("/sys/class/kgsl/kgsl-3d0/gpuclk"));
    s << '}'; return s.str();
}
int main(int argc, char** argv) {
    int pid = 0, duration = 10, interval = 200; bool probe = false, kgsl = false;
    try {
        for (int i = 1; i < argc; ++i) {
            std::string arg = argv[i];
            if (arg == "--kgsl") kgsl = true;
            else if (arg == "--probe") probe = true;
            else if (i + 1 < argc && arg == "--pid") pid = std::stoi(argv[++i]);
            else if (i + 1 < argc && arg == "--seconds") duration = std::stoi(argv[++i]);
            else if (i + 1 < argc && arg == "--interval-ms") interval = std::stoi(argv[++i]);
            else throw std::runtime_error("Unknown or incomplete argument");
        }
        if (pid <= 0 || duration < 1 || duration > 120 || interval < 100 || interval > 1000)
            throw std::runtime_error("Usage: gameecho-record --pid PID [--seconds 1..120] [--interval-ms 100..1000] [--probe] [--kgsl]");
        signal(SIGINT, stop); signal(SIGTERM, stop);
        Stat process{};
        if (!statFor(pid, pid, process)) throw std::runtime_error("Cannot read target process; check PID and root access");
        std::map<int, Task> tasks;
        auto discover = [&]() {
            auto ids = tids(pid);
            if (ids.size() > 128) throw std::runtime_error("POC capture supports at most 128 threads");
            for (int tid : ids) {
                Stat st{};
                if (!statFor(pid, tid, st)) continue;
                auto it = tasks.find(tid);
                if (it != tasks.end() && it->second.stat.start != st.start) tasks.erase(it);
                if (!tasks.count(tid)) tasks.emplace(std::piecewise_construct, std::forward_as_tuple(tid), std::forward_as_tuple(tid, st));
            }
        };
        discover();
        for (auto& entry : tasks) {
            for (auto& event : entry.second.events) event.read(event.previous);
            Stat baseline{};
            if (statFor(pid, entry.first, baseline)) entry.second.stat = baseline;
        }
        std::cout << "{\"type\":\"header\",\"version\":1,\"pid\":" << pid << ",\"uid\":" << getuid()
                  << ",\"interval_ms\":" << interval << ",\"duration_s\":" << duration
                  << ",\"pmu_scope\":\"user_only\",\"gpu_source\":" << quote(kgsl ? "kgsl" : "off")
                  << ",\"clock\":\"CLOCK_MONOTONIC\",\"probe\":" << (probe ? "true" : "false") << "}\n";
        if (kgsl) sensors(true); // Reset the optional vendor busy/total interval before recording.
        uint64_t start = now(), previous = start, end = start + uint64_t(duration) * 1000000000ULL;
        unsigned bins = 0; bool targetExited = false;
        do {
            uint64_t deadline = std::min<uint64_t>(end, start + uint64_t(bins + 1) * interval * 1000000ULL);
            while (!stopped && now() < deadline) std::this_thread::sleep_for(std::chrono::milliseconds(1));
            uint64_t current = now();
            std::cout << "{\"type\":\"sample\",\"offset_ns\":" << previous - start << ",\"span_ns\":" << current - previous << ",\"threads\":[";
            bool first = true;
            for (auto it = tasks.begin(); it != tasks.end();) {
                int tid = it->first; Task& task = it->second; Stat st{};
                bool alive = statFor(pid, tid, st) && st.start == task.stat.start;
                if (!first) std::cout << ',';
                first = false;
                std::cout << "{\"tid\":" << tid << ",\"start_ticks\":" << task.stat.start << ",\"name\":" << quote(task.stat.name)
                          << ",\"cpu\":" << (alive ? st.core : task.stat.core) << ",\"cpu_ns\":";
                if (alive && st.cpu >= task.stat.cpu) std::cout << st.cpu - task.stat.cpu; else std::cout << "null";
                std::cout << ",\"exited\":" << (alive ? "false" : "true") << ",\"partial\":" << (task.attached > previous ? "true" : "false") << ",\"pmu\":{";
                for (size_t e = 0; e < task.events.size(); ++e) { if (e) std::cout << ','; std::cout << quote(names[e]) << ':' << task.events[e].delta(); }
                std::cout << "}}";
                if (alive) { task.stat = st; ++it; } else it = tasks.erase(it);
            }
            std::cout << "],\"sensors\":" << sensors(kgsl) << ",\"readout_ns\":" << now() - current << "}\n" << std::flush;
            previous = current; ++bins;
            Stat live{};
            if (!statFor(pid, pid, live) || live.start != process.start) { targetExited = true; break; }
            discover();
        } while (!probe && !stopped && previous < end);
        bool complete = !probe && !stopped && !targetExited && previous >= end;
        std::cout << "{\"type\":\"footer\",\"complete\":" << (complete ? "true" : "false") << ",\"samples\":" << bins
                  << ",\"thread_polling\":true,\"short_lived_threads_may_be_missed\":true}\n";
        return (complete || probe) ? 0 : 2;
    } catch (const std::exception& e) { std::cerr << e.what() << '\n'; return 1; }
}
