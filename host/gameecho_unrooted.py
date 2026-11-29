"""Bounded non-root Android measurement; CLI sleeps the display after capture."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import shlex
import statistics
import subprocess
import time
import sys
from gameecho_device import test_device, shell as device_shell


def proc_stat(text):
    left, right = text.find('('), text.rfind(')')
    if left < 0 or right < left: raise ValueError('Unreadable process stat')
    fields = text[right + 1:].split()
    if len(fields) < 37: raise ValueError('Truncated process stat')
    return {'tid': int(text[:left]), 'name': text[left + 1:right],
            'cpu_ticks': int(fields[11]) + int(fields[12]), 'start_ticks': int(fields[19]),
            'threads': int(fields[17]), 'last_cpu': int(fields[36])}


def presentation_times(text):
    """AOSP FrameTracker: desired present, ACTUAL present, ready; ignore pending."""
    frames = set()
    for line in text.splitlines():
        values = line.split()
        if len(values) == 3 and all(v.isdigit() for v in values):
            present = int(values[1])
            if 0 < present < 2**63 - 1: frames.add(present)
    return sorted(frames)


def percentile(values, fraction):
    return sorted(values)[max(0, math.ceil(len(values) * fraction) - 1)]


def frame_summary(snapshots):
    if not snapshots or not snapshots[0]: return {'available': False, 'reason': 'No baseline presentation timestamps'}
    last = max(snapshots[0]); observed = [last]
    for values in snapshots[1:]:
        if not values: return {'available': False, 'reason': 'Presentation source disappeared'}
        if max(values) < last: return {'available': False, 'reason': 'Presentation timeline reset'}
        fresh = [v for v in values if v > last]
        if fresh and last not in values:
            return {'available': False, 'reason': 'Ring history lost between polls; lower polling interval'}
        observed.extend(fresh)
        if fresh: last = fresh[-1]
    if len(observed) < 3: return {'available': False, 'reason': 'No usable advancing presentation stream'}
    intervals = [(b - a) / 1e6 for a, b in zip(observed, observed[1:])]
    return {'available': True, 'frames_after_baseline': len(observed) - 1,
            'observed_span_s': (observed[-1] - observed[0]) / 1e9,
            'fps': 1000 / statistics.mean(intervals), 'interval_p50_ms': percentile(intervals, .5),
            'interval_p95_ms': percentile(intervals, .95), 'interval_p99_ms': percentile(intervals, .99),
            'interval_max_ms': max(intervals)}


def cpu_rate(first, last, hz):
    if (first['stat']['tid'], first['stat']['start_ticks']) != (last['stat']['tid'], last['stat']['start_ticks']):
        raise ValueError('Target process restarted during capture')
    ticks = last['stat']['cpu_ticks'] - first['stat']['cpu_ticks']
    elapsed = (last['host_midpoint_ns'] - first['host_midpoint_ns']) / 1e9
    if ticks < 0 or elapsed <= 0 or hz <= 0: raise ValueError('Invalid CPU counter/time delta')
    return ticks / hz / elapsed


def busy_pair(text):
    values = text.split()
    if len(values) != 2 or not all(v.isdigit() for v in values): return None
    busy, total = map(int, values)
    if not 0 <= busy <= total or total <= 0: return None
    return [busy, total]


class Reader:
    def __init__(self, adb, serial): self.prefix = [adb, '-s', serial]

    def read(self, command):
        start = time.monotonic_ns()
        p = subprocess.run(self.prefix + ['shell', command], stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=15)
        end = time.monotonic_ns()
        return {'text': p.stdout.decode('utf-8', errors='replace').strip(), 'returncode': p.returncode,
                'error': p.stderr.decode('utf-8', errors='replace').strip(),
                'host_midpoint_ns': (start + end) // 2, 'read_duration_ms': (end - start) / 1e6}


def sample(reader, pid, layer, kgsl):
    cpu = reader.read('cat /proc/{}/stat'.format(pid))
    if cpu['returncode']: raise ValueError('Cannot read target CPU counters: ' + cpu['error'])
    cpu['stat'] = proc_stat(cpu.pop('text'))
    frames = reader.read('dumpsys SurfaceFlinger --latency ' + shlex.quote(layer)) if layer else None
    if frames is not None: frames['timestamps_ns'] = presentation_times(frames['text']) if frames['returncode'] == 0 else []
    gpu = reader.read('cat /sys/class/kgsl/kgsl-3d0/gpubusy') if kgsl else None
    if gpu is not None: gpu['busy_total'] = busy_pair(gpu['text']) if gpu['returncode'] == 0 else None
    return {'cpu': cpu, 'surface': frames, 'kgsl': gpu}


def thread_snapshot(reader, pid):
    raw = reader.read('cat /proc/{}/task/*/stat'.format(pid))
    rows = []
    for line in raw['text'].splitlines():
        try: rows.append(proc_stat(line))
        except ValueError: continue
    return {'threads': rows, 'error': raw['error'], 'read_duration_ms': raw['read_duration_ms']}


def summarize(samples, hz):
    if len(samples) < 2: raise ValueError('At least two snapshots required')
    first, last = samples[0]['cpu'], samples[-1]['cpu']
    result = {'cpu_seconds_per_second': cpu_rate(first, last, hz),
              'cpu_window_s': (last['host_midpoint_ns'] - first['host_midpoint_ns']) / 1e9,
              'cpu_by_interval': [cpu_rate(a['cpu'], b['cpu'], hz) for a, b in zip(samples, samples[1:])],
              'thread_count_first': first['stat']['threads'], 'thread_count_last': last['stat']['threads'],
              'cpu_read_max_ms': max(s['cpu']['read_duration_ms'] for s in samples),
              'surface': frame_summary([s['surface']['timestamps_ns'] if s['surface'] else [] for s in samples]),
              'gpu_busy_fraction_diagnostic': None, 'pmu_instructions': None, 'dram_bytes_per_s': None,
              'power_w': None}
    gpu = [s['kgsl']['busy_total'] for s in samples[1:] if s['kgsl']]
    if len(gpu) == len(samples) - 1 and all(pair is not None for pair in gpu):
        result['gpu_busy_fraction_diagnostic'] = sum(p[0] for p in gpu) / sum(p[1] for p in gpu)
    return result


def capture(args):
    if not re.fullmatch(r'[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+', args.package): raise ValueError('Invalid package')
    if not 2 <= args.seconds <= 30 or not .25 <= args.interval <= 1: raise ValueError('Use 2-30 seconds and 0.25-1 s polling')
    output = Path(args.output)
    if output.exists(): raise ValueError('Output exists; use a fresh capture path')
    reader = Reader(args.adb, args.serial)
    pid = reader.read('pidof ' + args.package)['text']
    if not pid.isdigit(): raise ValueError('Launch target first; exactly one main PID required')
    hz = int(reader.read('getconf CLK_TCK')['text'])
    layers = reader.read('dumpsys SurfaceFlinger --list')['text'].splitlines()
    choices = [l for l in layers if args.package in l and l.startswith('SurfaceView[') and '(BLAST)' in l]
    layer = args.layer or (choices[0] if len(choices) == 1 else None)
    if layer and (layer not in layers or args.package not in layer): raise ValueError('Surface must belong to target and exist')
    record = {'version': 1, 'kind': 'unrooted-observation', 'package': args.package,
              'created_utc': datetime.now(timezone.utc).isoformat(), 'layer': layer,
              'soc': reader.read('getprop ro.soc.model')['text'], 'clk_tck': hz,
              'model': reader.read('getprop ro.product.model')['text'],
              'build': reader.read('getprop ro.build.fingerprint')['text'],
              'battery_before': reader.read('dumpsys battery')['text'],
              'threads_before': thread_snapshot(reader, pid), 'complete': False, 'samples': []}
    output.parent.mkdir(parents=True, exist_ok=True)
    try:
        record['samples'].append(sample(reader, pid, layer, args.kgsl))
        start = time.monotonic()
        for index in range(1, math.ceil(args.seconds / args.interval) + 1):
            deadline = start + min(index * args.interval, args.seconds)
            time.sleep(max(0, deadline - time.monotonic()))
            record['samples'].append(sample(reader, pid, layer, args.kgsl))
        record['threads_after'] = thread_snapshot(reader, pid)
        record['battery_after'] = reader.read('dumpsys battery')['text']
        record['summary'] = summarize(record['samples'], hz)
        record['limitations'] = [
            'CPU time from procfs user+system ticks, main process only; no PMU instruction or task dependency capture.',
            'Host midpoint timing includes ADB uncertainty. CPU and surface windows are not exactly synchronized.',
            'Surface frames are actual-present timestamps where supported; missing/stale/lost history is not zero FPS.',
            'KGSL diagnostic is whole GPU and may be affected by other readers; not validated for calibration.',
            'RSS, battery state and thread snapshots are context, not DRAM throughput or workload power.',
            'No automatic calibration observation export: conditions and synchronized analysis require separate review.']
        record['complete'] = True
    finally:
        output.write_text(json.dumps(record, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    summary = dict(record['summary'], evidence_sha256=hashlib.sha256(output.read_bytes()).hexdigest(),
                   complete=record['complete'], output=str(output.resolve()))
    print(json.dumps(summary, indent=2))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--adb', default='adb'); p.add_argument('--serial', required=True)
    p.add_argument('--package', required=True); p.add_argument('--output', required=True)
    p.add_argument('--seconds', type=int, default=10); p.add_argument('--interval', type=float, default=1)
    p.add_argument('--layer', help='Exact surface name; otherwise choose a unique target BLAST SurfaceView')
    p.add_argument('--kgsl', action='store_true', help='Opt-in Qualcomm GPU busy diagnostic; not a validated load counter')
    args = p.parse_args(); cleanup = {}
    try:
        with test_device(args.adb, args.serial, cleanup):
            try: capture(args)
            finally: device_shell(args.adb, args.serial, "input keyevent KEYCODE_HOME")
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc: p.exit(1, 'GameEcho non-root: ' + str(exc) + '\n')
    finally: print('Display cleanup: ' + json.dumps(cleanup), file=sys.stderr)


if __name__ == '__main__': main()
