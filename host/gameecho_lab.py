"""Agent-facing ask/tell calibration tools. No automatic device or shell execution."""
import argparse
import copy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import statistics
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gameecho_model as model


def utc():
    return datetime.now(timezone.utc).isoformat()


def timestamp(value):
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if result.tzinfo is None: raise ValueError('Timestamp needs a timezone')
    if result > datetime.now(timezone.utc): raise ValueError('Measurement timestamp is in the future')
    return result


def load(path):
    raw = Path(path).read_bytes()
    if len(raw) > 32 * 1024 * 1024: raise ValueError('JSON input exceeds 32 MiB')
    return json.loads(raw.decode('utf-8'))


def save(path, value):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    raw = model.encoded(value)
    if len(raw) > 32 * 1024 * 1024: raise ValueError('State exceeds 32 MiB; narrow future study dimensions')
    temp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        temp.write_bytes(raw); os.replace(str(temp), str(path))
    finally:
        if temp.exists(): temp.unlink()


def sha(value):
    if not isinstance(value, str) or not re.fullmatch('[0-9a-f]{64}', value):
        raise ValueError('Expected SHA256 digest')
    return value


def contract_template():
    return {'version': 1, 'scenario': 'REPLACE: scene, build and scripted route',
            'conditions': {'device_build': 'REPLACE', 'display': 'REPLACE: resolution/Hz/brightness',
                           'thermal': 'REPLACE: starting temperature range and cooldown',
                           'power_boundary': 'REPLACE: rail or whole-device, charging state',
                           'network': 'REPLACE', 'collector': 'REPLACE: versions, events and overhead'},
            'repeats': 3, 'max_trials': 20, 'noise_limit': 0.5, 'min_improvement': 0.05,
            'regression_limit': 0.25,
            'windows': [{'start_ns': 0, 'duration_ns': 1000000000}],
            'metrics': {
                'cpu_time': {'unit': 's/s', 'scope': 'target-process', 'instrument': 'proc-task-clock',
                             'relative_tolerance': 0.1, 'absolute_tolerance': 0.05},
                'instructions': {'unit': 'instructions/s', 'scope': 'target-process-user', 'instrument': 'arm-pmu',
                                 'relative_tolerance': 0.1, 'absolute_tolerance': 1000000},
                'gpu_busy': {'unit': 'fraction', 'scope': 'whole-gpu', 'instrument': 'vendor-gpu-counter',
                             'relative_tolerance': 0.1, 'absolute_tolerance': 0.03},
                'dram': {'unit': 'bytes/s', 'scope': 'whole-dram', 'instrument': 'memory-controller-counter',
                         'relative_tolerance': 0.1, 'absolute_tolerance': 100000000},
                'frame_p95': {'unit': 'ms', 'scope': 'target-surface-present-interval', 'instrument': 'surface-present-trace',
                              'relative_tolerance': 0.1, 'absolute_tolerance': 1.0},
                'power': {'unit': 'W', 'scope': 'whole-device', 'instrument': 'external-power-meter',
                          'relative_tolerance': 0.1, 'absolute_tolerance': 0.1}}}


INSTRUMENTS = {'arm-pmu', 'proc-task-clock', 'vendor-gpu-counter', 'memory-controller-counter',
               'surface-present-trace', 'external-power-meter', 'power-rail-counter', 'thermal-sensor',
               'scheduler-trace', 'frequency-trace'}


def validate_contract(c, duration):
    if c.get('version') != 1 or not c.get('scenario') or 'REPLACE' in json.dumps(c):
        raise ValueError('Complete the contract template before initializing')
    if not isinstance(c.get('conditions'), dict) or not c['conditions']:
        raise ValueError('Document controlled conditions')
    for key in ('device_build', 'display', 'thermal', 'power_boundary', 'network', 'collector'):
        if not c['conditions'].get(key): raise ValueError('Missing condition: ' + key)
    model.numeric(c['repeats'], 3, 10, 'repeats', True)
    model.numeric(c['max_trials'], 2, 100, 'trial budget', True)
    for key, low, high in [('noise_limit', 0, 1), ('min_improvement', 0.001, 1), ('regression_limit', 0, 1)]:
        model.numeric(c[key], low, high, key)
    if not 1 <= len(c['windows']) <= 1200: raise ValueError('Invalid windows')
    end = 0
    for w in c['windows']:
        model.numeric(w['start_ns'], end, duration, 'window start', True)
        model.numeric(w['duration_ns'], 1, duration - w['start_ns'], 'window duration', True)
        end = w['start_ns'] + w['duration_ns']
    if not 1 <= len(c['metrics']) <= 64: raise ValueError('Expected 1-64 explicit metrics')
    for spec in c['metrics'].values():
        if spec['instrument'] not in INSTRUMENTS or not spec['unit'] or not spec['scope']:
            raise ValueError('Independent measurement instrument, units and scope required')
        model.numeric(spec['relative_tolerance'], 0, 1, 'relative tolerance')
        model.numeric(spec['absolute_tolerance'], 1e-12, 1e15, 'absolute tolerance')


def observation_template(c, soc, role, profile_sha=None):
    return {'version': 1, 'role': role, 'soc': soc, 'scenario': c['scenario'],
            'conditions_sha256': model.digest(c['conditions']), 'windows': c['windows'],
            'profile_sha256': profile_sha, 'runs': [{
                'run_id': 'REPLACE-unique-run-id-' + str(i), 'evidence_sha256': 'REPLACE: raw measurement artifact hash',
                'collected_utc': 'REPLACE: UTC timestamp at capture start', 'complete': False,
                'conditions_ok': False, 'metrics': {key: {
                    'unit': spec['unit'], 'scope': spec['scope'], 'instrument': spec['instrument'],
                    'values': [None] * len(c['windows'])} for key, spec in c['metrics'].items()}}
                for i in range(c['repeats'])]}


def validate_observation(o, c, soc, role, profile_sha=None, after=None):
    if (o.get('version') != 1 or o.get('role') != role or o.get('soc') != soc or
            o.get('scenario') != c['scenario'] or o.get('conditions_sha256') != model.digest(c['conditions']) or
            o.get('windows') != c['windows'] or o.get('profile_sha256') != profile_sha):
        raise ValueError('Observation identity, conditions, windows or exact profile hash mismatch')
    if len(o['runs']) != c['repeats']: raise ValueError('Wrong repeat count')
    ids, evidence = set(), set()
    for run in o['runs']:
        if run.get('complete') is not True or run.get('conditions_ok') is not True:
            raise ValueError('Incomplete run or controlled conditions not met')
        run_id = run['run_id']; h = sha(run['evidence_sha256'])
        if not isinstance(run_id, str) or not run_id or run_id in ids or h in evidence:
            raise ValueError('Independent repeated runs required')
        ids.add(run_id); evidence.add(h)
        moment = timestamp(run['collected_utc'])
        if after and moment <= datetime.fromisoformat(after): raise ValueError('Fresh measurements required after trial/freeze')
        if set(run['metrics']) != set(c['metrics']): raise ValueError('Missing or extra metrics; contract is immutable')
        for key, spec in c['metrics'].items():
            metric = run['metrics'][key]
            if any(metric.get(f) != spec[f] for f in ('unit', 'scope', 'instrument')):
                raise ValueError('Measurement method/unit/scope mismatch: ' + key)
            if len(metric['values']) != len(c['windows']): raise ValueError('Missing measurement windows')
            for v in metric['values']: model.numeric(v, 0, 1e18, 'observed ' + key)
    return ids, evidence


def assess(reference, replay, c):
    metrics = {}
    for key, spec in c['metrics'].items():
        gaps, signed, spreads = [], [], []
        for i in range(len(c['windows'])):
            a = [r['metrics'][key]['values'][i] for r in reference['runs']]
            b = [r['metrics'][key]['values'][i] for r in replay['runs']]
            target = statistics.median(a); observed = statistics.median(b)
            tolerance = max(abs(target) * spec['relative_tolerance'], spec['absolute_tolerance'])
            signed.append((observed - target) / tolerance)
            gaps.append(abs(signed[-1]))
            spreads.append(max(max(a) - min(a), max(b) - min(b)) / tolerance)
        metrics[key] = {'worst_gap': max(gaps), 'window_gaps': gaps, 'signed_window_gaps': signed,
                        'repeat_spread': max(spreads)}
    score = max(m['worst_gap'] for m in metrics.values())
    stable = all(m['repeat_spread'] <= c['noise_limit'] for m in metrics.values())
    return {'score': score, 'stable': stable, 'within_tolerance': stable and score <= 1,
            'metrics': metrics, 'claim': 'Only the contracted metrics, windows, device and conditions'}


def initialize(m, c, reference):
    model.materialize(m)
    validate_contract(c, m['base_profile']['duration_ns'])
    validate_observation(reference, c, m['base_profile']['soc'], 'reference')
    if not assess(reference, reference, c)['stable']:
        raise ValueError('Reference noise exceeds contract; fix repeatability before tuning')
    inputs = {'model': m, 'contract': c, 'reference': reference}
    return {'version': 1, 'inputs': copy.deepcopy(inputs), 'inputs_sha256': model.digest(inputs),
            'phase': 'tuning', 'trials': [], 'best': None, 'pending': None, 'created_utc': utc()}


def checked(s):
    if s.get('version') != 1 or model.digest(s['inputs']) != s['inputs_sha256']:
        raise ValueError('Session inputs changed; start a new study')
    return s['inputs']['model'], s['inputs']['contract'], s['inputs']['reference']


def propose(s, change=None, hypothesis=None, parent=None):
    m, c, _ = checked(s)
    if s['phase'] != 'tuning': raise ValueError('Study is frozen; tuning is closed')
    if s['pending'] is not None:
        if change or parent is not None: raise ValueError('Finish or fail the pending trial first')
        return s['trials'][s['pending']]
    if len(s['trials']) >= c['max_trials']: raise ValueError('Trial budget exhausted; freeze/report')
    best = s['trials'][s['best']] if s['best'] is not None else None
    source = best
    if parent is not None:
        if (type(parent) is not int or not 0 <= parent < len(s['trials']) or
                'observation' not in s['trials'][parent] or not change):
            raise ValueError('A measured parent trial and one explicit change are required')
        source = s['trials'][parent]
    values = dict(source['parameters'] if source else m['parameters'])
    key = None
    if not s['trials']:
        if change: raise ValueError('Measure the baseline first')
        hypothesis = 'Baseline measurement of the unchanged parameter values'
    elif best is None:
        raise ValueError('No valid baseline; start a new study after fixing measurement')
    elif change:
        key, value = change
        if key not in model.PARAMETERS or values[key] == value or not hypothesis:
            raise ValueError('Supply one changed supported parameter and a hypothesis')
        values[key] = value
    else:
        tested = {model.digest(t['parameters']) for t in s['trials']}
        found = next(((k, p) for k, p in model.neighbors(m, values) if model.digest(p) not in tested), None)
        if not found: raise ValueError('Local neighborhood exhausted; freeze/report or propose one justified change')
        key, values = found
        hypothesis = 'Sensitivity probe: change only ' + key + '; measure all contracted outcomes'
    if any(t['parameters'] == values for t in s['trials']): raise ValueError('Parameter point already tested')
    profile = model.materialize(m, values)
    trial = {'id': len(s['trials']), 'parameters': values, 'changed_parameter': key, 'hypothesis': hypothesis,
             'parent_trial': source['id'] if source else None,
             'profile_sha256': model.digest(profile), 'created_utc': utc(), 'status': 'pending'}
    s['pending'] = trial['id']; s['trials'].append(trial)
    return trial


def used_evidence(s):
    observations = [s['inputs']['reference']] + [t['observation'] for t in s['trials'] if 'observation' in t]
    return ({r['run_id'] for o in observations for r in o['runs']},
            {r['evidence_sha256'] for o in observations for r in o['runs']})


def fresh(s, observation, role, profile_sha=None, after=None):
    m, c, _ = checked(s)
    ids, evidence = validate_observation(observation, c, m['base_profile']['soc'], role, profile_sha, after)
    old_ids, old_evidence = used_evidence(s)
    if ids & old_ids or evidence & old_evidence: raise ValueError('Previously used measurement evidence')


def tell(s, observation):
    _, c, reference = checked(s)
    if s['phase'] != 'tuning' or s['pending'] is None: raise ValueError('No pending tuning trial')
    trial = s['trials'][s['pending']]
    fresh(s, observation, 'replay', trial['profile_sha256'], trial['created_utc'])
    result = assess(reference, observation, c)
    best = s['trials'][s['best']]['assessment'] if s['best'] is not None else None
    improved = best is None or (result['score'] <= best['score'] - c['min_improvement'] and all(
        all(new <= old + c['regression_limit'] for new, old in zip(
            result['metrics'][k]['window_gaps'], best['metrics'][k]['window_gaps'])) for k in c['metrics']))
    status = 'inconclusive' if not result['stable'] else ('accepted' if improved else 'rejected')
    trial.update(status=status, observation=copy.deepcopy(observation), assessment=result)
    if status == 'accepted': s['best'] = trial['id']
    s['pending'] = None
    return trial


def fail(s, reason):
    checked(s)
    if s['phase'] != 'tuning' or s['pending'] is None or not reason:
        raise ValueError('Pending trial and failure reason required')
    trial = s['trials'][s['pending']]; trial.update(status='failed', reason=reason)
    s['pending'] = None
    return trial


def freeze(s):
    checked(s)
    if s['phase'] == 'frozen': return s['trials'][s['selected']]  # Recover profile export after interruption.
    if s['phase'] != 'tuning' or s['pending'] is not None or s['best'] is None:
        raise ValueError('Finish trials and obtain a valid baseline before freezing')
    s.update(phase='frozen', frozen_utc=utc(), selected=s['best'])
    return s['trials'][s['selected']]


def validate_holdout(s, reference, replay):
    _, c, _ = checked(s)
    if s['phase'] != 'frozen': raise ValueError('Freeze once before fresh holdout; validation is terminal')
    selected = s['trials'][s['selected']]
    fresh(s, reference, 'reference', after=s['frozen_utc'])
    fresh(s, replay, 'replay', selected['profile_sha256'], s['frozen_utc'])
    if ({r['run_id'] for r in reference['runs']} & {r['run_id'] for r in replay['runs']} or
            {r['evidence_sha256'] for r in reference['runs']} & {r['evidence_sha256'] for r in replay['runs']}):
        raise ValueError('Holdout reference and replay must be independent')
    result = assess(reference, replay, c)
    s.update(phase='validated', validation={'reference': reference, 'replay': replay, 'assessment': result,
             'verdict': 'within-contract' if result['within_tolerance'] else 'not-validated'})
    return s['validation']


def report(s):
    _, c, _ = checked(s)
    best = s['trials'][s['best']] if s['best'] is not None else None
    suggestions = {'arm-pmu': ['cpu_scale', 'memory_percent', 'working_set_mib'],
                   'proc-task-clock': ['cpu_scale', 'memory_percent'],
                   'vendor-gpu-counter': ['gpu_scale', 'gpu_bias'],
                   'memory-controller-counter': ['memory_percent', 'working_set_mib'],
                   'surface-present-trace': ['frame_period_ms'] if 'frame_period_ms' in s['inputs']['model']['parameters'] else [], 'external-power-meter': [], 'power-rail-counter': []}
    gaps = []
    if best:
        for key, assessment in best['assessment']['metrics'].items():
            if assessment['worst_gap'] <= 1: continue
            index = assessment['window_gaps'].index(assessment['worst_gap'])
            knobs = suggestions.get(c['metrics'][key]['instrument'], [])
            gaps.append({'metric': key, 'window': index, 'gap': assessment['worst_gap'],
                         'direction': 'replay-high' if assessment['signed_window_gaps'][index] > 0 else 'replay-low',
                         'candidate_parameters': knobs,
                         'next_step': ('One-parameter sensitivity probe; association is not proof of cause' if knobs else
                                       'Inspect CPU/GPU/memory/conditions; no direct fidelity control in POC')})
    return {'phase': s['phase'], 'trial_count': len(s['trials']), 'budget': c['max_trials'],
            'best_trial': s['best'], 'best_assessment': best.get('assessment') if best else None,
            'pending': s['pending'], 'trials': [{k: v for k, v in t.items() if k != 'observation'} for t in s['trials']],
            'validation': s.get('validation', {}).get('assessment'),
            'verdict': s.get('validation', {}).get('verdict', 'not-validated'),
            'gaps': sorted(gaps, key=lambda item: item['gap'], reverse=True),
            'gaps_basis': 'development-incumbent; see validation separately',
            'limitations': ['Evidence identity and provenance are checked; sensor truth requires trusted collectors.',
                            'Calibrated load only. No exact game equivalence or cross-device validity.']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    commands.add_parser('catalog')
    create = commands.add_parser('model'); create.add_argument('--profile', required=True); create.add_argument('--output', required=True)
    template = commands.add_parser('contract'); template.add_argument('--output', required=True)
    obs = commands.add_parser('observation'); obs.add_argument('--contract', required=True); obs.add_argument('--soc', required=True)
    obs.add_argument('--role', choices=['reference', 'replay'], required=True); obs.add_argument('--profile'); obs.add_argument('--output', required=True)
    init = commands.add_parser('init'); init.add_argument('--model', required=True); init.add_argument('--contract', required=True)
    init.add_argument('--reference', required=True); init.add_argument('--session', required=True)
    for name in ('ask', 'tell', 'fail', 'freeze', 'validate', 'report'):
        p = commands.add_parser(name); p.add_argument('--session', required=True)
        if name == 'ask':
            p.add_argument('--set', nargs=2, metavar=('PARAMETER', 'JSON_VALUE')); p.add_argument('--hypothesis')
            p.add_argument('--parent-trial', type=int, help='Branch from a measured trial, including a rejected candidate; acceptance still compares with the incumbent')
        if name == 'tell': p.add_argument('--observation', required=True)
        if name == 'fail': p.add_argument('--reason', required=True)
        if name == 'validate': p.add_argument('--reference', required=True); p.add_argument('--replay', required=True)
    args = parser.parse_args()
    lock = None
    try:
        if args.action == 'catalog': result = model.PARAMETERS
        elif args.action in ('model', 'contract', 'observation'):
            if Path(args.output).exists(): raise ValueError('Output already exists')
            if args.action == 'model': result = model.create(load(args.profile))
            elif args.action == 'contract': result = contract_template()
            else:
                if (args.role == 'replay') != bool(args.profile): raise ValueError('Only replay observations require --profile')
                h = hashlib.sha256(Path(args.profile).read_bytes()).hexdigest() if args.profile else None
                result = observation_template(load(args.contract), args.soc, args.role, h)
            save(args.output, result)
            result = {'output': str(Path(args.output).resolve())}
        else:
            path = Path(args.session).resolve(); path.parent.mkdir(parents=True, exist_ok=True)
            candidate_lock = path.with_suffix(path.suffix + '.lock')
            with candidate_lock.open('x') as stream: stream.write(str(os.getpid()))
            lock = candidate_lock
            if args.action == 'init':
                if path.exists(): raise ValueError('Session already exists')
                s = initialize(load(args.model), load(args.contract), load(args.reference)); result = report(s)
            else:
                s = load(path)
                if args.action == 'ask':
                    change = (args.set[0], json.loads(args.set[1])) if args.set else None
                    result = propose(s, change, args.hypothesis, args.parent_trial)
                elif args.action == 'tell': result = tell(s, load(args.observation))
                elif args.action == 'fail': result = fail(s, args.reason)
                elif args.action == 'freeze': result = freeze(s)
                elif args.action == 'validate': result = validate_holdout(s, load(args.reference), load(args.replay))
                else: result = report(s)
            if args.action != 'report': save(path, s)
            if args.action in ('ask', 'freeze'):
                profile_path = path.parent / (path.stem + '-trials') / ('trial-%04d.json' % result['id'])
                save(profile_path, model.materialize(s['inputs']['model'], result['parameters']))
                result = dict(result, profile=str(profile_path), repeats=s['inputs']['contract']['repeats'])
        print(json.dumps(result, indent=2, allow_nan=False))
    except (ValueError, OSError, KeyError, TypeError, IndexError) as exc:
        parser.exit(1, 'GameEcho lab: ' + str(exc) + '\n')
    finally:
        if lock is not None: lock.unlink()


if __name__ == '__main__':
    main()
