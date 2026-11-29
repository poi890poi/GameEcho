package dev.gameecho.poc;

import org.json.JSONArray;
import org.json.JSONObject;

final class Profile {
    final JSONObject json;
    final long[] offsets, spans;
    final long[][] instructions;
    final int[][] cpus;
    final double[] gpuDuty;
    final int memoryPercent, workingSet;
    final boolean pin;
    final long duration;
    final long framePeriodNs;
    final String soc, kind;
    final JSONObject humanContext;

    static long integer(Object value, long low, long high, String field) {
        if (!(value instanceof Number)) throw new IllegalArgumentException(field + " must be numeric");
        double d = ((Number) value).doubleValue();
        long n = ((Number) value).longValue();
        if (!Double.isFinite(d) || d != n || n < low || n > high) throw new IllegalArgumentException("Invalid " + field);
        return n;
    }

    Profile(JSONObject object) throws Exception {
        json = object;
        humanContext = json.has("human_context") ? json.getJSONObject("human_context") : null;
        if (humanContext != null) {
            if (!humanContext.getString("sha256").matches("[0-9a-f]{64}")) throw new IllegalArgumentException("Invalid context digest");
            JSONObject document = humanContext.getJSONObject("document");
            integer(document.get("version"), 1, 1, "context version");
            document.getJSONObject("entries");
            humanContext.getJSONObject("review").getJSONArray("missing_critical");
        }
        if (integer(json.get("version"), 1, 1, "version") != 1) throw new IllegalArgumentException("Unsupported profile");
        kind = json.getString("kind");
        if (!kind.equals("pmu-synthetic") && !kind.equals("synthetic-demo") && !kind.equals("calibrated-load")) throw new IllegalArgumentException("Unknown profile kind");
        if (json.has("frame_period_ms")) {
            Object value = json.get("frame_period_ms");
            if (!(value instanceof Number)) throw new IllegalArgumentException("Frame period must be numeric");
            double period = ((Number) value).doubleValue();
            if (!Double.isFinite(period) || period < 8 || period > 100) throw new IllegalArgumentException("Invalid frame period");
            framePeriodNs = Math.round(period * 1000000);
        } else framePeriodNs = 0; // Existing profiles retain the original 17 ms callback path.
        soc = json.getString("soc");
        if (soc.isEmpty()) throw new IllegalArgumentException("Missing SoC identity");
        duration = integer(json.get("duration_ns"), 1, 121000000000L, "duration");
        memoryPercent = (int) integer(json.get("memory_percent"), 0, 100, "memory percentage");
        workingSet = (int) integer(json.get("working_set_mib"), 1, 16, "working set");
        if ((workingSet & (workingSet - 1)) != 0) throw new IllegalArgumentException("Working set must be a power of two");
        pin = json.getBoolean("pin_recorded_cpu");
        JSONArray o = json.getJSONArray("offset_ns"), s = json.getJSONArray("span_ns"), g = json.getJSONArray("gpu_duty");
        int bins = o.length();
        if (bins < 1 || bins > 1200 || s.length() != bins || g.length() != bins) throw new IllegalArgumentException("Invalid interval count");
        offsets = new long[bins]; spans = new long[bins]; gpuDuty = new double[bins];
        String gpuMode = json.getString("gpu_mode");
        if (!gpuMode.equals("off") && !gpuMode.equals("fixed") && !gpuMode.equals("kgsl")) throw new IllegalArgumentException("Invalid GPU mode");
        long end = 0;
        for (int i = 0; i < bins; ++i) {
            offsets[i] = integer(o.get(i), 0, duration, "offset");
            spans[i] = integer(s.get(i), 1, 5000000000L, "span");
            if (offsets[i] != end) throw new IllegalArgumentException("Intervals must be contiguous");
            end += spans[i];
            Object duty = g.get(i);
            if (!(duty instanceof Number)) throw new IllegalArgumentException("GPU duty must be numeric");
            gpuDuty[i] = ((Number) duty).doubleValue();
            if (!Double.isFinite(gpuDuty[i]) || gpuDuty[i] < 0 || gpuDuty[i] > 0.9 || (gpuMode.equals("off") && gpuDuty[i] != 0))
                throw new IllegalArgumentException("Invalid GPU duty");
        }
        if (end != duration) throw new IllegalArgumentException("Duration does not match intervals");
        JSONArray workers = json.getJSONArray("workers");
        if (workers.length() < 1 || workers.length() > 16) throw new IllegalArgumentException("Expected 1-16 workers");
        instructions = new long[workers.length()][bins]; cpus = new int[workers.length()][bins];
        for (int w = 0; w < workers.length(); ++w) {
            JSONObject worker = workers.getJSONObject(w);
            JSONArray counts = worker.getJSONArray("instructions"), cores = worker.getJSONArray("cpus");
            if (counts.length() != bins || cores.length() != bins) throw new IllegalArgumentException("Worker interval count mismatch");
            for (int b = 0; b < bins; ++b) {
                instructions[w][b] = integer(counts.get(b), 0, 10000000000L, "instructions");
                cpus[w][b] = (int) integer(cores.get(b), -1, 255, "CPU index");
            }
        }
    }
}
