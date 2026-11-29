"""GameEcho POC host controller. Python 3.7+, standard library only."""
import argparse
import base64
import collections
import hashlib
import json
import math
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gameecho_context as context
from gameecho_device import test_device, shell as device_shell

APP = 'dev.gameecho.poc'


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + '\n', encoding='utf-8')


def number(value, minimum, maximum, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not minimum <= value <= maximum:
        raise ValueError('Invalid ' + name)
    return value


def scaled_event(event, minimum_ratio=0.8):
    """Scale interval deltas, never cumulative counts with an interval ratio."""
    if not isinstance(event, dict) or event.get('raw') is None:
        return None
    raw = number(event['raw'], 0, 1e15, 'raw count')
    enabled = number(event.get('enabled_ns'), 0, 1e15, 'enabled time')
    running = number(event.get('running_ns'), 0, enabled, 'running time')
    if enabled == 0 and running == 0 and raw == 0:
        return 0  # An attached, sleeping thread can have no enabled task time.
    if running <= 0 or running / enabled < minimum_ratio:
        return None
    return int(round(raw * enabled / running))


def kgsl_duty(raw):
    try:
        busy, total = [int(x) for x in raw.split()]
        if total <= 0 or busy < 0 or busy > total:
            return None
        return busy / total
    except (ValueError, AttributeError):
        return None


def compile_capture(records, max_workers=16, memory_percent=0, working_set_mib=8,
                    gpu_mode='off', gpu_duty=0.0, pin=False, human_context=None, require_context=False):
    devices = [r for r in records if r.get('type') == 'device']
    headers = [r for r in records if r.get('type') == 'header']
    samples = [r for r in records if r.get('type') == 'sample']
    footers = [r for r in records if r.get('type') == 'footer']
    if len(headers) != 1 or len(footers) != 1 or not footers[0].get('complete') or not samples:
        raise ValueError('A complete capture with one header/footer is required; probe/interrupted captures cannot compile')
    if headers[0].get('version') != 1 or headers[0].get('pmu_scope') != 'user_only' or footers[0].get('samples') != len(samples):
        raise ValueError('Unsupported or inconsistent capture metadata')
    if len(devices) != 1 or not devices[0].get('soc'):
        raise ValueError('Capture requires recording-device SoC metadata')
    embedded = [r.get('context') for r in records if r.get('type') == 'context']
    if len(embedded) > 1: raise ValueError('Capture contains multiple contexts')
    if embedded:
        saved = embedded[0]
        if not isinstance(saved, dict) or 'document' not in saved or saved.get('sha256') != context.digest(context.validate(saved['document'])):
            raise ValueError('Embedded context hash/schema mismatch')
        if human_context is not None and context.digest(human_context) != saved['sha256']:
            raise ValueError('External context differs from capture context; do not silently replace recording provenance')
        human_context = saved['document']
    if require_context and human_context is None: raise ValueError('Context required; run context init and context guide')
    bound_context = context.envelope(human_context, devices[0], require_context) if human_context is not None else None
    number(max_workers, 1, 16, 'max workers')
    number(memory_percent, 0, 100, 'memory percentage')
    if working_set_mib not in (1, 2, 4, 8, 16):
        raise ValueError('Working set must be 1, 2, 4, 8, or 16 MiB per worker')
    if gpu_mode not in ('off', 'fixed', 'kgsl'):
        raise ValueError('Invalid GPU mode')
    number(gpu_duty, 0, 0.9, 'GPU duty')
    if gpu_mode == 'kgsl' and headers[0].get('gpu_source') != 'kgsl':
        raise ValueError('Capture does not contain the optional KGSL source')
    totals = collections.Counter()
    bins = []
    previous_end = 0
    partial_count = 0
    for sample in samples:
        offset = int(number(sample.get('offset_ns'), 0, 121e9, 'offset'))
        span = int(number(sample.get('span_ns'), 1, 5e9, 'span'))
        if offset != previous_end:
            raise ValueError('Capture intervals must be contiguous and ordered')
        previous_end = offset + span
        values = {}
        for thread in sample.get('threads', []):
            key = '{}:{}'.format(thread['tid'], thread['start_ticks'])
            if key in values:
                raise ValueError('Duplicate thread in an interval')
            instructions = scaled_event(thread.get('pmu', {}).get('instructions'))
            if instructions is None:
                # Refuse silent time-budget fallback or unknown PMU coverage.
                raise ValueError('Instructions unavailable or PMU running ratio below 0.8 for thread ' + key)
            number(instructions, 0, 10e9, 'per-interval instructions')
            values[key] = {'instructions': instructions, 'cpu': int(thread.get('cpu', -1)), 'name': thread.get('name', '')}
            totals[key] += instructions
            partial_count += int(bool(thread.get('partial')))
        duty = 0.0
        if gpu_mode == 'fixed':
            duty = gpu_duty
        elif gpu_mode == 'kgsl':
            observed = kgsl_duty(sample.get('sensors', {}).get('kgsl_busy_total', ''))
            if observed is None:
                raise ValueError('Missing/invalid KGSL busy-total sample; select GPU off or an explicit fixed duty')
            duty = min(0.9, observed)
        bins.append({'offset_ns': offset, 'span_ns': span, 'values': values, 'gpu_duty': duty})
    if previous_end > 121e9 or len(bins) > 1200:
        raise ValueError('POC supports at most 120 seconds plus sampling jitter and 1200 intervals')
    if sum(totals.values()) <= 0:
        raise ValueError('No nonzero instruction work captured; PMU access must be verified')
    selected = [key for key, value in totals.most_common(max_workers) if value > 0]
    coverage = sum(totals[key] for key in selected) / sum(totals.values())
    if coverage < 0.95:
        raise ValueError('Selected workers cover less than 95% of captured instructions; reduce target scope or increase --max-workers')
    workers = []
    for key in selected:
        name = next(b['values'][key]['name'] for b in bins if key in b['values'])
        workers.append({'source_thread': key, 'name': name,
                        'instructions': [b['values'].get(key, {}).get('instructions', 0) for b in bins],
                        'cpus': [b['values'].get(key, {}).get('cpu', -1) for b in bins]})
    result = {'version': 1, 'kind': 'pmu-synthetic', 'soc': devices[0]['soc'],
            'duration_ns': previous_end, 'offset_ns': [b['offset_ns'] for b in bins],
            'span_ns': [b['span_ns'] for b in bins], 'workers': workers,
            'memory_percent': memory_percent, 'working_set_mib': working_set_mib,
            'pin_recorded_cpu': pin, 'gpu_mode': gpu_mode, 'gpu_duty': [b['gpu_duty'] for b in bins],
            'instruction_coverage': coverage, 'partial_thread_intervals': partial_count,
            'notes': ['CPU loop work uses nominal instruction counts; scheduling/JNI overhead is additional.',
                      'Memory percentage and working set are explicit assumptions, not inferred DRAM traffic.',
                      'GPU duty is a wall-time draw budget, not a reproduced GPU instruction stream.',
                      'Thread polling can miss short-lived threads; no frame/task dependency reconstruction.',
                      'Power, real-game FPS, and workload equivalence remain unvalidated.']}
    if bound_context is not None:
        result['human_context'] = bound_context
        roles = human_context['entries']['threads.roles']['value'] or []
        for worker in workers:
            matches = [role for role in roles if role['name'] == worker['name']]
            if matches:
                worker['human_role'] = {'role': matches[0]['role'], 'note': matches[0].get('note', ''),
                                        'basis': human_context['entries']['threads.roles']['basis'],
                                        'source': human_context['entries']['threads.roles']['source']}
    else:
        result['notes'].append('No hardware/game context supplied. Use context init and guide to document critical unknowns.')
    return result


class Adb:
    def __init__(self, executable, serial):
        self.prefix = [executable, '-s', serial]

    def run(self, *args, **kwargs):
        kwargs.setdefault('timeout', 30)
        return subprocess.run(self.prefix + list(args), check=True, **kwargs)

    def text(self, *args):
        return self.run(*args, stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout.decode('utf-8').strip()

    def root_prefix(self):
        if self.text('shell', 'id -u') == '0':
            return ''
        try:
            if self.text('shell', "su -c 'id -u'") == '0':
                return 'su'
        except subprocess.CalledProcessError:
            pass
        raise ValueError('Recording requires an already-rooted ADB shell or working su; no security settings were changed')


def record(args):
    if not re.fullmatch(r'[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+', args.package):
        raise ValueError('Invalid Android package name')
    number(args.seconds, 1, 120, 'duration')
    number(args.interval_ms, 100, 1000, 'interval')
    adb = Adb(args.adb, args.serial)
    privilege = adb.root_prefix()
    pids = adb.text('shell', 'pidof ' + args.package).split()
    if len(pids) != 1 or not pids[0].isdigit():
        raise ValueError('Launch the target game first; this POC requires exactly one main PID')
    soc = adb.text('shell', 'getprop ro.soc.model') or adb.text('shell', 'getprop ro.board.platform')
    if not soc:
        raise ValueError('Cannot identify recording SoC')
    metadata = {'type': 'device', 'soc': soc, 'model': adb.text('shell', 'getprop ro.product.model'),
                'fingerprint': adb.text('shell', 'getprop ro.build.fingerprint'), 'package': args.package}
    supplied = context.load(args.context) if args.context else None
    bound_context = context.envelope(supplied, metadata) if supplied is not None else None
    directory = '/data/local/tmp/gameecho-' + uuid.uuid4().hex
    binary = directory + '/record'
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    adb.run('shell', 'mkdir ' + directory)
    try:
        adb.run('push', str(Path(args.recorder).resolve()), binary)
        adb.run('shell', 'chmod 755 ' + binary)
        command = '{} --pid {} --seconds {} --interval-ms {}{}'.format(binary, pids[0], args.seconds, args.interval_ms, ' --kgsl' if args.kgsl else '')
        if privilege:
            command = 'su -c ' + shlex.quote(command)
        with output.open('wb') as stream:
            stream.write((json.dumps(metadata) + '\n').encode('utf-8'))
            if bound_context is not None:
                stream.write((json.dumps({'type': 'context', 'context': bound_context}) + '\n').encode('utf-8'))
            stream.flush()
            adb.run('exec-out', command, stdout=stream, timeout=args.seconds + 30)
    finally:
        adb.run('shell', 'rm -f ' + binary + ' && rmdir ' + directory)
    # exec-out does not reliably propagate the remote exit code. Validate the capture itself.
    captured = [json.loads(line) for line in output.read_text(encoding='utf-8').splitlines() if line.strip()]
    if not captured or captured[-1].get('type') != 'footer' or captured[-1].get('complete') is not True:
        raise ValueError('Recorder did not complete; partial capture retained at ' + str(output))
    print('Recorded ' + str(output) + '; inspect PMU coverage before compiling')


def replay(args):
    adb = Adb(args.adb, args.serial)
    raw = Path(args.profile).read_bytes()
    if len(raw) > 2 * 1024 * 1024:
        raise ValueError('Profile exceeds 2 MiB')
    profile = json.loads(raw)
    duration = number(profile.get('duration_ns'), 1, 121e9, 'duration') / 1e9
    if args.apk:
        adb.run('install', '-r', str(Path(args.apk).resolve()), timeout=120)
    adb.run('shell', 'am force-stop ' + APP)
    # Shell transport can normalize Windows CRLF. Base64 keeps the exact package hash stable.
    adb.run('shell', '-T', "run-as {} sh -c 'mkdir -p files && rm -f files/latest-result.json && base64 -d > files/profile.json'".format(APP), input=base64.b64encode(raw))
    adb.run('shell', 'am start -W -n ' + APP + '/.MainActivity --ez load_private_profile true --ez autorun true')
    deadline = time.monotonic() + duration + 20
    while time.monotonic() < deadline:
        time.sleep(0.5)
        try:
            result = json.loads(adb.text('exec-out', 'run-as ' + APP + ' cat files/latest-result.json'))
        except (subprocess.CalledProcessError, ValueError):
            continue
        if result.get('profile_sha256') != hashlib.sha256(raw).hexdigest():
            raise ValueError('Result belongs to a different profile')
        write_json(args.output, result)
        if not result.get('complete'):
            raise ValueError('Replay ended incomplete; inspect ' + args.output)
        print('Replay completed; runtime telemetry saved to ' + args.output + ' (not independent PMU validation)')
        return
    adb.run('shell', 'am force-stop ' + APP)
    raise ValueError('Replay timed out; check that the phone is unlocked, the SoC matches, and the profile is valid')


def summarize_capture(records):
    samples = [r for r in records if r.get('type') == 'sample']
    footers = [r for r in records if r.get('type') == 'footer']
    if len(footers) != 1 or not footers[0].get('complete') or not samples or footers[0].get('samples') != len(samples):
        raise ValueError('Comparison requires complete independent captures')
    duration = sum(number(s.get('span_ns'), 1, 5e9, 'span') for s in samples) / 1e9
    result = {'duration_s': duration}
    for event in ('instructions', 'cycles', 'cache_misses'):
        counts = [scaled_event(t.get('pmu', {}).get(event)) for s in samples for t in s.get('threads', [])]
        result[event + '_per_s'] = sum(counts) / duration if counts and all(c is not None for c in counts) else None
    cpu = [t.get('cpu_ns') for s in samples for t in s.get('threads', [])]
    result['cpu_seconds_per_second'] = sum(cpu) / 1e9 / duration if cpu and all(isinstance(c, int) and c >= 0 for c in cpu) else None
    gpu = [(kgsl_duty(s.get('sensors', {}).get('kgsl_busy_total')), s['span_ns']) for s in samples]
    result['gpu_busy_fraction'] = sum(d * span for d, span in gpu) / 1e9 / duration if all(d is not None for d, _ in gpu) else None
    result['energy_j'] = None  # Battery sign, charging path and measurement boundary need independent setup.
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    rec = commands.add_parser('record')
    rec.add_argument('--adb', default='adb'); rec.add_argument('--serial', required=True)
    rec.add_argument('--package', required=True); rec.add_argument('--recorder', required=True)
    rec.add_argument('--seconds', type=int, default=10); rec.add_argument('--interval-ms', type=int, default=200)
    rec.add_argument('--kgsl', action='store_true', help='Opt in to vendor KGSL busy/total reads')
    rec.add_argument('--output', required=True)
    rec.add_argument('--context', help='Human hardware/game context to bind to this recording')
    comp = commands.add_parser('compile')
    comp.add_argument('capture'); comp.add_argument('--output', required=True)
    comp.add_argument('--max-workers', type=int, default=16)
    comp.add_argument('--memory-percent', type=int, default=0)
    comp.add_argument('--working-set-mib', type=int, default=8)
    comp.add_argument('--gpu-mode', choices=['off', 'kgsl', 'fixed'], default='off')
    comp.add_argument('--gpu-duty', type=float, default=0.0)
    comp.add_argument('--pin-recorded-cpu', action='store_true')
    comp.add_argument('--context', help='Attach context to an older capture without embedded context')
    comp.add_argument('--require-context', action='store_true', help='Require supplied, non-assumed critical information; not a fidelity check')
    demo = commands.add_parser('demo', help='Generate synthetic input for plumbing tests; not a recorded game')
    demo.add_argument('--soc', default='demo'); demo.add_argument('--output', required=True)
    demo.add_argument('--gpu-duty', type=float, default=0.2)
    demo.add_argument('--context', help='Attach human context for UI/provenance smoke tests')
    play = commands.add_parser('replay', help='Install optional debug APK, import profile, run, and retrieve telemetry')
    play.add_argument('--adb', default='adb'); play.add_argument('--serial', required=True)
    play.add_argument('--profile', required=True); play.add_argument('--apk'); play.add_argument('--output', required=True)
    compare = commands.add_parser('compare', help='Compare separate original/replay captures; no inferred power or FPS')
    compare.add_argument('original'); compare.add_argument('replay_capture'); compare.add_argument('--output', required=True)
    ctx = commands.add_parser('context', help='Collect, guide, validate, and review human hardware/game information')
    actions = ctx.add_subparsers(dest='context_command', required=True)
    init = actions.add_parser('init'); init.add_argument('--output', required=True)
    init.add_argument('--adb', default='adb'); init.add_argument('--serial', help='Optional read-only phone discovery')
    init.add_argument('--package', help='Known recording game package')
    guided = actions.add_parser('guide'); guided.add_argument('path'); guided.add_argument('--all', action='store_true', help='Include optional fields')
    edit = actions.add_parser('set'); edit.add_argument('path'); edit.add_argument('--field', choices=list(context.FIELDS), required=True)
    edit.add_argument('--value', required=True); edit.add_argument('--basis', choices=context.BASES, required=True)
    edit.add_argument('--source', default=''); edit.add_argument('--note', default='')
    review = actions.add_parser('review'); review.add_argument('path'); review.add_argument('--output', help='Optional Markdown report path')
    review.add_argument('--strict', action='store_true', help='Fail on critical gaps, assumptions, or identity conflicts')
    args = parser.parse_args()
    try:
        if args.command == 'context':
            if args.context_command == 'init':
                if Path(args.output).exists(): raise ValueError('Context already exists; use guide or set to update it')
                document = context.new_context()
                if args.serial: document['observations'] = context.probe(Adb(args.adb, args.serial))
                if args.package: context.set_fact(document, 'game.package', args.package, 'reported', 'Supplied to context init by operator')
                context.save(args.output, document)
                print('Created context with {} observations; run context guide {}'.format(len(document['observations']), args.output))
            else:
                document = context.load(args.path)
                if args.context_command == 'guide': context.guide(document, args.path, all_fields=args.all)
                elif args.context_command == 'set':
                    context.set_fact(document, args.field, context.parse_value(args.field, args.value), args.basis, args.source, args.note)
                    context.save(args.path, document)
                else:
                    assessment = context.review(document)
                    if args.output:
                        destination = Path(args.output); destination.parent.mkdir(parents=True, exist_ok=True)
                        destination.write_text(context.markdown(document), encoding='utf-8')
                    print(json.dumps(assessment, indent=2))
                    if args.strict and not assessment['ready_for_review']: raise ValueError('Critical context requires review')
        elif args.command in ('record', 'replay'):
            cleanup = {}
            try:
                with test_device(args.adb, args.serial, cleanup):
                    try:
                        (record if args.command == 'record' else replay)(args)
                    finally:
                        device_shell(args.adb, args.serial, 'input keyevent KEYCODE_HOME')
            finally:
                print('Display cleanup: ' + json.dumps(cleanup), file=sys.stderr)
        elif args.command == 'compare':
            original = Path(args.original).read_bytes(); reproduced = Path(args.replay_capture).read_bytes()
            if hashlib.sha256(original).digest() == hashlib.sha256(reproduced).digest():
                raise ValueError('Independent original and replay captures are required')
            a = summarize_capture([json.loads(line) for line in original.decode('utf-8').splitlines() if line.strip()])
            b = summarize_capture([json.loads(line) for line in reproduced.decode('utf-8').splitlines() if line.strip()])
            errors = {key: ((b[key] - a[key]) / a[key] if a[key] else None)
                      if a[key] is not None and b[key] is not None else None for key in a if key != 'duration_s'}
            write_json(args.output, {'original': a, 'replay': b, 'relative_errors': errors,
                'original_sha256': hashlib.sha256(original).hexdigest(), 'replay_sha256': hashlib.sha256(reproduced).hexdigest(),
                'limitations': ['Whole-process averages; align capture windows manually.', 'No automatic equivalence verdict. Energy and game FPS remain unmeasured.']})
        elif args.command == 'compile':
            raw = Path(args.capture).read_bytes()
            if len(raw) > 128 * 1024 * 1024:
                raise ValueError('Capture exceeds the 128 MiB POC input limit')
            records = [json.loads(line) for line in raw.decode('utf-8').splitlines() if line.strip()]
            result = compile_capture(records, args.max_workers, args.memory_percent, args.working_set_mib,
                                     args.gpu_mode, args.gpu_duty, args.pin_recorded_cpu,
                                     context.load(args.context) if args.context else None, args.require_context)
            result['capture_sha256'] = hashlib.sha256(raw).hexdigest()
            write_json(args.output, result)
            print('Compiled {} workers; {:.2%} captured instruction coverage'.format(len(result['workers']), result['instruction_coverage']))
        else:
            number(args.gpu_duty, 0, 0.9, 'GPU duty')
            count, span = 25, 200000000
            result = {'version': 1, 'kind': 'synthetic-demo', 'soc': args.soc,
                'duration_ns': count * span, 'offset_ns': [i * span for i in range(count)], 'span_ns': [span] * count,
                'workers': [{'name': 'demo-' + str(i), 'source_thread': 'synthetic-' + str(i),
                             'instructions': [3400000 * (1 + (b // 5) % 3) for b in range(count)], 'cpus': [-1] * count} for i in range(2)],
                'memory_percent': 20, 'working_set_mib': 4, 'pin_recorded_cpu': False,
                'gpu_mode': 'fixed', 'gpu_duty': [args.gpu_duty] * count,
                'notes': ['Synthetic smoke-test input. No game recording or accuracy claim.']}
            if args.context: result['human_context'] = context.envelope(context.load(args.context))
            write_json(args.output, result)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        parser.exit(1, 'GameEcho: ' + str(exc) + '\n')


if __name__ == '__main__':
    main()
