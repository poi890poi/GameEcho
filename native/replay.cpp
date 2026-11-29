#include <jni.h>
#include <atomic>
#include <cerrno>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <sched.h>
#include <sstream>
#include <string>
#include <sys/prctl.h>
#include <time.h>
#include <vector>

extern "C" uint64_t ge_arithmetic(uint64_t iterations);
extern "C" uint64_t ge_memory(uint64_t iterations, void* buffer, uint64_t mask, uint64_t offset);
static std::atomic<bool> cancelled{false};
static uint64_t now(clockid_t clock = CLOCK_MONOTONIC) {
    timespec t{}; clock_gettime(clock, &t); return uint64_t(t.tv_sec) * 1000000000ULL + t.tv_nsec;
}
static void sleepUntil(uint64_t deadline) {
    while (!cancelled) {
        uint64_t current = now();
        if (current >= deadline) break;
        uint64_t ns = std::min<uint64_t>(deadline - current, 2000000);
        timespec t{0, long(ns)}; nanosleep(&t, nullptr);
    }
}
extern "C" JNIEXPORT void JNICALL Java_dev_gameecho_poc_MainActivity_resetNative(JNIEnv*, jclass) { cancelled = false; }
extern "C" JNIEXPORT void JNICALL Java_dev_gameecho_poc_MainActivity_cancelNative(JNIEnv*, jclass) { cancelled = true; }
extern "C" JNIEXPORT jstring JNICALL Java_dev_gameecho_poc_MainActivity_runWorker(
        JNIEnv* env, jclass, jlongArray offsets, jlongArray spans, jlongArray work, jintArray cores,
        jint worker, jint memoryPercent, jint workingSetMiB, jboolean pin, jlong start, jlong stopAt) {
    const jsize count = env->GetArrayLength(work);
    if (count < 1 || count > 1200 || env->GetArrayLength(offsets) != count || env->GetArrayLength(spans) != count ||
            env->GetArrayLength(cores) != count || memoryPercent < 0 || memoryPercent > 100 ||
            workingSetMiB < 1 || workingSetMiB > 16 || (workingSetMiB & (workingSetMiB - 1)))
        return env->NewStringUTF("{\"error\":\"invalid native workload\"}");
    std::vector<jlong> o(count), s(count), w(count); std::vector<jint> c(count);
    env->GetLongArrayRegion(offsets, 0, count, o.data()); env->GetLongArrayRegion(spans, 0, count, s.data());
    env->GetLongArrayRegion(work, 0, count, w.data()); env->GetIntArrayRegion(cores, 0, count, c.data());
    std::string name = "GE-worker-" + std::to_string(worker); prctl(PR_SET_NAME, name.c_str());
    const size_t bytes = size_t(workingSetMiB) * 1024 * 1024;
    void* memory = nullptr;
    if (memoryPercent) {
        if (posix_memalign(&memory, 64, bytes) != 0) return env->NewStringUTF("{\"error\":\"allocation failed\"}");
        memset(memory, 1, bytes); // Pre-touch before synchronized start; record warm-up separately.
    }
    std::ostringstream result; result << "{\"worker\":" << worker << ",\"bins\":[";
    uint64_t checksum = 0, memoryOffset = 0;
    for (jsize i = 0; i < count; ++i) {
        if (w[i] < 0 || w[i] > 10000000000LL || o[i] < 0 || s[i] < 1) { cancelled = true; break; }
        sleepUntil(uint64_t(start) + o[i]);
        int affinityError = 0;
        if (pin && c[i] >= 0 && c[i] < CPU_SETSIZE) {
            cpu_set_t mask; CPU_ZERO(&mask); CPU_SET(c[i], &mask);
            if (sched_setaffinity(0, sizeof(mask), &mask)) affinityError = errno;
        }
        uint64_t begin = now(), cpuBegin = now(CLOCK_THREAD_CPUTIME_ID);
        uint64_t iterations = uint64_t(w[i]) / 34, completed = 0;
        uint64_t memRemaining = iterations * uint64_t(memoryPercent) / 100;
        uint64_t arithRemaining = iterations - memRemaining;
        while ((memRemaining || arithRemaining) && !cancelled && now() < uint64_t(stopAt)) {
            // Small bounded chunks keep cancellation responsive and interleave both kernels.
            uint64_t m = std::min<uint64_t>(memRemaining, 2048), a = std::min<uint64_t>(arithRemaining, 2048);
            if (a) checksum ^= ge_arithmetic(a);
            if (m) { memoryOffset = ge_memory(m, memory, bytes - 1, memoryOffset); checksum ^= memoryOffset; }
            memRemaining -= m; arithRemaining -= a; completed += m + a;
        }
        uint64_t finish = now();
        if (i) result << ',';
        result << "{\"index\":" << i << ",\"nominal_instructions\":" << completed * 34
               << ",\"cpu_ns\":" << now(CLOCK_THREAD_CPUTIME_ID) - cpuBegin << ",\"wall_ns\":" << finish - begin
               << ",\"start_lateness_ns\":" << (begin > uint64_t(start) + o[i] ? begin - uint64_t(start) - o[i] : 0)
               << ",\"deadline_missed\":" << (finish > uint64_t(start) + o[i] + s[i] ? "true" : "false")
               << ",\"affinity_errno\":" << affinityError << ",\"complete\":" << (completed == iterations && !cancelled ? "true" : "false") << '}';
        if (cancelled || finish >= uint64_t(stopAt)) break;
    }
    free(memory); result << "],\"checksum\":" << checksum << ",\"cancelled\":" << (cancelled ? "true" : "false") << '}';
    return env->NewStringUTF(result.str().c_str());
}
