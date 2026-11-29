"""Bounded parameter model for the existing GameEcho Android POC. Python 3.7+."""
import copy
import hashlib
import json
import math


PARAMETERS = {
    'frame_period_ms': {'min': 8, 'max': 100, 'step': 1,
                        'meaning': 'Requested surface frame period; available only when the base profile explicitly opts in'},
    'cpu_scale': {'min': 0.25, 'max': 2.0, 'step': 0.1,
                  'meaning': 'Multiplier of nominal work in every worker interval'},
    'memory_percent': {'min': 0, 'max': 100, 'step': 10,
                       'meaning': 'Percentage of loop iterations assigned to the memory kernel'},
    'working_set_mib': {'choices': [1, 2, 4, 8, 16],
                        'meaning': 'Private memory allocation per active memory worker'},
    'gpu_scale': {'min': 0, 'max': 2, 'step': 0.1,
                  'meaning': 'Multiplier of recorded synthetic GPU wall-time budgets'},
    'gpu_bias': {'min': 0, 'max': 0.9, 'step': 0.05,
                 'meaning': 'Added GPU wall-time duty; can activate a GPU-off base'},
}


def encoded(value):
    return (json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + '\n').encode('utf-8')


def digest(value):
    return hashlib.sha256(encoded(value)).hexdigest()


def numeric(value, low, high, name, integer=False):
    if (isinstance(value, bool) or not isinstance(value, (int, float)) or
            not math.isfinite(value) or not low <= value <= high or
            (integer and int(value) != value)):
        raise ValueError('Invalid ' + name)
    return value


def validate_profile(p):
    if p.get('version') != 1 or p.get('kind') not in ('pmu-synthetic', 'synthetic-demo', 'calibrated-load') or not p.get('soc'):
        raise ValueError('Expected a version 1 GameEcho profile')
    duration = numeric(p['duration_ns'], 1, 121e9, 'duration', True)
    if 'frame_period_ms' in p: numeric(p['frame_period_ms'], 8, 100, 'frame period')
    spans, offsets, duties = p['span_ns'], p['offset_ns'], p['gpu_duty']
    if not 1 <= len(spans) <= 1200 or len(offsets) != len(spans) or len(duties) != len(spans):
        raise ValueError('Invalid interval count')
    end = 0
    for offset, span, duty in zip(offsets, spans, duties):
        numeric(offset, 0, duration, 'offset', True)
        numeric(span, 1, 5e9, 'span', True)
        numeric(duty, 0, 0.9, 'GPU duty')
        if offset != end: raise ValueError('Intervals must be contiguous')
        end += span
    if end != duration: raise ValueError('Duration mismatch')
    if p['gpu_mode'] not in ('off', 'fixed', 'kgsl') or (p['gpu_mode'] == 'off' and any(duties)):
        raise ValueError('Invalid GPU mode')
    if type(p['pin_recorded_cpu']) is not bool: raise ValueError('Invalid pinning')
    if not 1 <= len(p['workers']) <= 16: raise ValueError('Expected 1-16 workers')
    for worker in p['workers']:
        if len(worker['instructions']) != len(spans) or len(worker['cpus']) != len(spans):
            raise ValueError('Worker interval mismatch')
        for value in worker['instructions']: numeric(value, 0, 1e10, 'instructions', True)
        for value in worker['cpus']: numeric(value, -1, 255, 'CPU', True)
    numeric(p['memory_percent'], 0, 100, 'memory percentage', True)
    numeric(p['working_set_mib'], 1, 16, 'working set', True)
    if p['working_set_mib'] not in PARAMETERS['working_set_mib']['choices']:
        raise ValueError('Unsupported working set')
    if len(encoded(p)) > 2 * 1024 * 1024: raise ValueError('Profile exceeds 2 MiB')


def create(profile):
    validate_profile(profile)
    result = {'version': 1, 'mode': 'calibrated-load', 'base_profile': copy.deepcopy(profile),
            'base_sha256': digest(profile), 'parameters': {
                'cpu_scale': 1.0, 'memory_percent': profile['memory_percent'],
                'working_set_mib': profile['working_set_mib'], 'gpu_scale': 1.0, 'gpu_bias': 0.0}}
    if 'frame_period_ms' in profile: result['parameters']['frame_period_ms'] = profile['frame_period_ms']
    return result


def materialize(model, parameters=None):
    if model.get('version') != 1 or model.get('mode') != 'calibrated-load':
        raise ValueError('Unsupported model')
    p = copy.deepcopy(model['base_profile'])
    validate_profile(p)
    if digest(p) != model['base_sha256']: raise ValueError('Base profile hash mismatch')
    values = model['parameters'] if parameters is None else parameters
    expected = set(PARAMETERS) - ({'frame_period_ms'} if 'frame_period_ms' not in p else set())
    if set(values) != expected: raise ValueError('Unknown or missing parameter')
    for key in values:
        spec = PARAMETERS[key]
        value = values[key]
        if 'choices' in spec:
            numeric(value, 1, 16, key, True)
            if value not in spec['choices']: raise ValueError('Invalid ' + key)
        else:
            numeric(value, spec['min'], spec['max'], key, key == 'memory_percent')
    for worker in p['workers']:
        worker['instructions'] = [int(round(n * values['cpu_scale'])) for n in worker['instructions']]
    p['memory_percent'] = values['memory_percent']
    p['working_set_mib'] = values['working_set_mib']
    if 'frame_period_ms' in values: p['frame_period_ms'] = values['frame_period_ms']
    p['gpu_duty'] = [round(d * values['gpu_scale'] + values['gpu_bias'], 9) for d in p['gpu_duty']]
    p['gpu_mode'] = 'fixed' if any(p['gpu_duty']) else 'off'
    p['calibration'] = {'mode': 'calibrated-load', 'base_sha256': model['base_sha256'],
                        'parameters': copy.deepcopy(values),
                        'warning': 'Fitted synthetic load; not instruction-stream or game equivalence'}
    validate_profile(p)  # No silent clipping of duty or per-interval work.
    return p


def neighbors(model, parameters):
    """Deterministic single-coordinate proposals; no device feedback is invented."""
    for key, spec in PARAMETERS.items():
        if key not in parameters: continue
        current = parameters[key]
        if 'choices' in spec:
            choices = spec['choices']; index = choices.index(current)
            candidates = [choices[i] for i in (index - 1, index + 1) if 0 <= i < len(choices)]
        else:
            candidates = [round(current - spec['step'], 9), round(current + spec['step'], 9)]
        for value in candidates:
            proposed = dict(parameters, **{key: value})
            try: materialize(model, proposed)
            except ValueError: continue
            yield key, proposed
