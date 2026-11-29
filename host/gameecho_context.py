"""Human-supplied hardware/game context. Facts never silently alter replay work."""
import copy
import datetime
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess

MAX_BYTES = 65536
BASES = ('documented', 'measured', 'reported', 'assumed', 'unknown')

# key: (label, type, critical, why/how to find it). Values are never vendor guesses.
FIELDS = {
    'device.soc': ('SoC model', 'text', True, 'Exact chip model; use the device property or board specification.'),
    'cpu.isa': ('CPU architecture / ISA revision', 'text', True, 'For example an Arm architecture revision. arm64-v8a is an ABI, not an exact ISA/core design.'),
    'cpu.clusters': ('CPU core groups', 'clusters', True, 'List CPU IDs, core microarchitecture, and maximum MHz per group. Frequency-policy groups alone do not prove microarchitecture.'),
    'cpu.features': ('CPU execution features', 'text', False, 'Known SIMD/vector, floating-point, crypto, or other relevant features; distinguish ISA support from the game\'s actual use.'),
    'memory.caches': ('Cache hierarchy', 'caches', True, 'List L1 instruction/data, L2, L3/system caches, sizes in KiB, line bytes, and sharing. Missing levels stay unknown.'),
    'memory.dram': ('DRAM specification', 'dram', True, 'Supply LPDDR type, installed GiB, channels, bus width, and MT/s where known. OS MemTotal is not installed RAM or bandwidth.'),
    'gpu.model': ('GPU model / architecture', 'text', True, 'Use GPU/vendor documentation or a verified graphics tool; do not infer from the game engine.'),
    'gpu.spec': ('GPU hardware details', 'text', False, 'Known shader/core configuration, clock limits, cache/tile architecture, and supported counters; cite a source.'),
    'gpu.driver': ('GPU driver build', 'text', False, 'Record the actual driver version/build used for the run.'),
    'game.package': ('Android game package', 'package', True, 'Exact package captured, e.g. com.example.game.'),
    'game.version': ('Game version/build', 'text', True, 'Include build/content revision if available.'),
    'game.engine': ('Game engine', 'text', True, 'Unity, Unreal, a custom engine, etc. Name alone does not establish threading or rendering.'),
    'game.engine_version': ('Game engine version', 'text', False, 'Use developer/build information; leave unknown if unavailable.'),
    'render.api': ('Active graphics API', 'api', True, 'The API used in this session, not all APIs the phone supports.'),
    'render.pipeline': ('Render engine / pipeline', 'text', True, 'For example a named engine renderer, forward/deferred path, or custom pipeline; include its version if known.'),
    'render.resolution': ('Internal render resolution [width,height]', 'resolution', True, 'Internal scene dimensions, not necessarily screen resolution. Record dynamic behavior separately.'),
    'render.fps_cap': ('Game frame-rate cap', 'fps', True, 'Frames/s; use 0 only when explicitly uncapped. This is not measured achieved FPS.'),
    'render.dynamic_resolution': ('Dynamic resolution / upscaling', 'text', True, 'State enabled/disabled and the algorithm/range if known.'),
    'render.quality': ('Graphics preset and overrides', 'text', False, 'Include shadows, anti-aliasing, texture quality, and other important overrides.'),
    'scenario.scene': ('Repeatable gameplay scene', 'text', True, 'Map/checkpoint, actions, duration, random seed or deterministic replay details.'),
    'scenario.conditions': ('Run conditions', 'text', True, 'Starting temperature, battery/charging, brightness, refresh rate, game/performance mode, network, and background apps.'),
    'threads.roles': ('Known thread roles', 'roles', False, 'Exact captured thread names mapped to main/render/worker/audio/IO/etc. Annotations only; no scheduling inference.'),
    'measurement.pmu': ('PMU event definitions and access', 'text', False, 'Event names/encodings, core applicability, user/kernel scope, and kernel access checks.'),
    'measurement.power': ('Power measurement method', 'text', False, 'External instrument or verified rail source, units, sample rate, and measurement boundary.'),
}

EXAMPLES = {
    'clusters': [{'name': 'group-0', 'cpus': [0, 1], 'microarchitecture': 'fill from evidence', 'max_mhz': None}],
    'caches': [{'level': 2, 'kind': 'unified', 'size_kib': None, 'line_bytes': None, 'shared_cpus': [0, 1]}],
    'dram': {'type': None, 'installed_gib': None, 'channels': None, 'bus_width_bits': None, 'data_rate_mt_s': None},
    'roles': [{'name': 'exact captured name', 'role': 'render', 'note': 'explain evidence'}],
    'resolution': [1920, 1080],
}


def canonical(document):
    def normalized(value):
        if isinstance(value, dict): return {key: normalized(item) for key, item in value.items()}
        if isinstance(value, list): return [normalized(item) for item in value]
        if isinstance(value, float) and math.isfinite(value) and value.is_integer(): return int(value)
        return value
    # Android JSONObject can serialize 2.0 as 2. Preserve semantic numeric identity.
    return json.dumps(normalized(document), sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode('utf-8')


def digest(document):
    return hashlib.sha256(canonical(document)).hexdigest()


def text(value, name, maximum=2048, allow_empty=False):
    if not isinstance(value, str) or len(value) > maximum or (not allow_empty and not value.strip()):
        raise ValueError('Invalid ' + name)
    if any(ord(c) < 32 and c not in '\n\t' for c in value):
        raise ValueError('Control characters in ' + name)


def numeric(value, name, low, high, integer=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high or (integer and int(value) != value):
        raise ValueError('Invalid ' + name)


def cpu_ids(value):
    if not isinstance(value, list) or not value or len(value) > 256:
        raise ValueError('CPU IDs must be a nonempty list of unique integers')
    for cpu in value:
        numeric(cpu, 'CPU ID', 0, 255, True)
    if len(set(value)) != len(value): raise ValueError('Duplicate CPU IDs')


def object_keys(value, allowed, name):
    if not isinstance(value, dict) or set(value) - set(allowed):
        raise ValueError('Invalid fields in ' + name)


def validate_value(field, value):
    if value is None:
        return
    kind = FIELDS[field][1]
    if kind in ('text', 'package', 'api'):
        text(value, field)
        if kind == 'package' and not re.fullmatch(r'[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+', value):
            raise ValueError('Invalid game.package')
        if kind == 'api' and value not in ('Vulkan', 'OpenGL ES', 'Other'):
            raise ValueError('render.api must be Vulkan, OpenGL ES, or Other')
    elif kind == 'fps':
        numeric(value, field, 0, 1000)
    elif kind == 'resolution':
        if not isinstance(value, list) or len(value) != 2:
            raise ValueError('Resolution must be [width,height]')
        for v in value: numeric(v, field, 1, 16384, True)
    elif kind == 'dram':
        limits = {'installed_gib': (0.1, 1024), 'channels': (1, 64), 'bus_width_bits': (1, 4096), 'data_rate_mt_s': (1, 100000)}
        object_keys(value, ('type', *limits), field)
        if value.get('type') is not None: text(value['type'], 'DRAM type')
        for key, bounds in limits.items():
            if value.get(key) is not None: numeric(value[key], key, *bounds, integer=key != 'installed_gib')
    else:
        if not isinstance(value, list) or not value or len(value) > 64:
            raise ValueError(field + ' must be a nonempty list (max 64 entries)')
        used = set()
        for item in value:
            if kind == 'clusters':
                object_keys(item, ('name', 'cpus', 'microarchitecture', 'max_mhz'), field)
                text(item.get('name'), 'cluster name'); cpu_ids(item.get('cpus'))
                if used.intersection(item['cpus']): raise ValueError('CPU core groups overlap')
                used.update(item['cpus'])
                if item.get('microarchitecture') is not None: text(item['microarchitecture'], 'microarchitecture')
                if item.get('max_mhz') is not None: numeric(item['max_mhz'], 'max MHz', 1, 10000)
            elif kind == 'caches':
                object_keys(item, ('level', 'kind', 'size_kib', 'line_bytes', 'shared_cpus'), field)
                numeric(item.get('level'), 'cache level', 1, 4, True)
                if item.get('kind') not in ('instruction', 'data', 'unified', 'system'): raise ValueError('Invalid cache kind')
                if item.get('size_kib') is not None: numeric(item['size_kib'], 'cache KiB', 1, 1048576)
                if item.get('line_bytes') is not None: numeric(item['line_bytes'], 'cache line bytes', 1, 4096, True)
                if item.get('shared_cpus') is not None: cpu_ids(item['shared_cpus'])
            elif kind == 'roles':
                object_keys(item, ('name', 'role', 'note'), field)
                text(item.get('name'), 'thread name'); text(item.get('role'), 'thread role')
                text(item.get('note', ''), 'thread note', allow_empty=True)
                if item['name'] in used: raise ValueError('Duplicate thread-role name')
                used.add(item['name'])


def new_context():
    return {'version': 1, 'created_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
            'entries': {key: {'value': None, 'basis': 'unknown', 'source': '', 'note': ''} for key in FIELDS},
            'observations': {}}


def validate(document):
    object_keys(document, ('version', 'created_utc', 'entries', 'observations'), 'context')
    if type(document.get('version')) is not int or document['version'] != 1: raise ValueError('Unsupported context version')
    text(document.get('created_utc'), 'created_utc')
    entries = document.get('entries')
    if not isinstance(entries, dict) or set(entries) != set(FIELDS): raise ValueError('Context must contain the known field catalog; use context init')
    for field, fact in entries.items():
        object_keys(fact, ('value', 'basis', 'source', 'note'), field)
        if set(fact) != {'value', 'basis', 'source', 'note'} or fact['basis'] not in BASES: raise ValueError('Invalid provenance for ' + field)
        if (fact['value'] is None) != (fact['basis'] == 'unknown'): raise ValueError(field + ': unknown requires null; supplied values require a basis')
        text(fact['source'], 'source', allow_empty=True); text(fact['note'], 'note', allow_empty=True)
        if fact['value'] is not None and not fact['source'].strip(): raise ValueError('Add a source or explanation for ' + field)
        validate_value(field, fact['value'])
    observations = document.get('observations')
    if not isinstance(observations, dict) or len(observations) > 512: raise ValueError('Invalid observations')
    for key, observation in observations.items():
        text(key, 'observation key', 256)
        object_keys(observation, ('value', 'source', 'observed_utc'), key)
        text(observation.get('value'), key, 4096, allow_empty=True)
        text(observation.get('source'), 'observation source', 512)
        text(observation.get('observed_utc'), 'observation time')
    if len(canonical(document)) > MAX_BYTES: raise ValueError('Context exceeds 64 KiB')
    return document


def load(path):
    raw = Path(path).read_bytes()
    if len(raw) > MAX_BYTES * 2: raise ValueError('Context file is too large')
    return validate(json.loads(raw.decode('utf-8-sig')))


def save(path, document):
    validate(document)
    target = Path(path); target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + '.tmp')
    temporary.write_text(json.dumps(document, indent=2, ensure_ascii=True, allow_nan=False) + '\n', encoding='utf-8')
    temporary.replace(target)


def set_fact(document, field, value, basis, source, note=''):
    if field not in FIELDS: raise ValueError('Unknown context field: ' + field)
    candidate = copy.deepcopy(document)
    candidate['entries'][field] = {'value': value, 'basis': basis, 'source': source, 'note': note}
    validate(candidate)
    document.clear(); document.update(candidate)


def parse_value(field, value):
    if value.strip().lower() in ('unknown', 'null'): return None
    return value if FIELDS[field][1] in ('text', 'package', 'api') else json.loads(value)


def parse_cpu_list(value):
    result = []
    for part in value.replace(',', ' ').split():
        if '-' in part:
            pieces = part.split('-')
            if len(pieces) != 2: raise ValueError('Use CPU IDs such as 0-3,6,7')
            first, last = map(int, pieces)
            if not 0 <= first <= last <= 255: raise ValueError('Invalid CPU range')
            result.extend(range(first, last + 1))
        else:
            result.append(int(part))
    cpu_ids(result)
    return result


def guided_value(kind, ask):
    def answer(prompt):
        value = ask(prompt + ': ').strip()
        if value == 'quit': raise KeyboardInterrupt()
        return None if value.lower() in ('', 'unknown', 'null') else value
    def quantity(prompt):
        value = answer(prompt)
        return None if value is None else float(value)
    if kind == 'dram':
        return {'type': answer('DRAM type (e.g. LPDDR version; unknown is allowed)'),
                'installed_gib': quantity('Installed capacity in GiB'), 'channels': quantity('Channel count'),
                'bus_width_bits': quantity('Total memory data bus width in bits'), 'data_rate_mt_s': quantity('Data rate in MT/s')}
    if kind == 'resolution': return [quantity('Internal render width'), quantity('Internal render height')]
    count = int(answer('Number of entries') or '0')
    if not 1 <= count <= 64: raise ValueError('Enter 1-64 entries')
    items = []
    for index in range(count):
        prefix = 'Entry ' + str(index + 1) + ' '
        if kind == 'clusters':
            items.append({'name': answer(prefix + 'group name'), 'cpus': parse_cpu_list(answer('CPU IDs, e.g. 0-3,6') or ''),
                          'microarchitecture': answer('Core microarchitecture (unknown is allowed)'), 'max_mhz': quantity('Maximum clock in MHz')})
        elif kind == 'caches':
            item = {'level': quantity(prefix + 'cache level (1-4)'), 'kind': answer('Cache kind: instruction/data/unified/system'),
                    'size_kib': quantity('Cache size in KiB'), 'line_bytes': quantity('Cache line size in bytes')}
            ids = answer('Sharing CPU IDs (unknown is allowed)'); item['shared_cpus'] = parse_cpu_list(ids) if ids else None
            items.append(item)
        elif kind == 'roles':
            items.append({'name': answer(prefix + 'exact captured thread name'), 'role': answer('Role'), 'note': answer('Optional note') or ''})
    return items


def probe(adb):
    result = {}; timestamp = datetime.datetime.now(datetime.timezone.utc).isoformat()
    commands = {'device.soc': 'getprop ro.soc.model', 'device.board': 'getprop ro.board.platform',
                'device.model': 'getprop ro.product.model', 'device.build': 'getprop ro.build.fingerprint',
                'cpu.abi': 'getprop ro.product.cpu.abi', 'cpu.present': 'cat /sys/devices/system/cpu/present',
                'cpu.online': 'cat /sys/devices/system/cpu/online',
                'memory.os_total_kib': "awk '/^MemTotal:/ {print $2}' /proc/meminfo"}
    for key, command in commands.items():
        try: value = adb.text('shell', command)
        except subprocess.CalledProcessError: value = ''
        result[key] = {'value': value, 'source': command, 'observed_utc': timestamp}
    # Fixed, read-only shell program; human context text is never interpolated here.
    command = "for p in /sys/devices/system/cpu/cpufreq/policy*/related_cpus /sys/devices/system/cpu/cpufreq/policy*/cpuinfo_max_freq /sys/devices/system/cpu/cpu*/cache/index*/level /sys/devices/system/cpu/cpu*/cache/index*/type /sys/devices/system/cpu/cpu*/cache/index*/size /sys/devices/system/cpu/cpu*/cache/index*/shared_cpu_list /sys/devices/system/cpu/cpu*/cache/index*/coherency_line_size; do if [ -r \"$p\" ]; then printf '%s|' \"$p\"; cat \"$p\"; fi; done"
    for line in adb.text('shell', command).splitlines():
        if '|' not in line: continue
        path, value = line.split('|', 1)
        result[path] = {'value': value.strip(), 'source': path, 'observed_utc': timestamp}
        if len(result) >= 512: break
    return result


def unknown_parts(field, value):
    if value is None: return ['not supplied']
    if FIELDS[field][1] == 'clusters':
        return ['core design or maximum frequency missing'] if any(v.get('microarchitecture') is None or v.get('max_mhz') is None for v in value) else []
    if FIELDS[field][1] == 'caches':
        return ['cache size, line size, or sharing missing'] if any(any(v.get(k) is None for k in ('size_kib', 'line_bytes', 'shared_cpus')) for v in value) else []
    if FIELDS[field][1] == 'dram':
        return ['DRAM type, capacity, channels, bus width, or data rate missing'] if any(value.get(k) is None for k in ('type', 'installed_gib', 'channels', 'bus_width_bits', 'data_rate_mt_s')) else []
    return []


def review(document, device=None):
    validate(document); missing = []; assumed = []; conflicts = []; warnings = []
    entries = document['entries']; observations = document['observations']
    observed_soc = observations.get('device.soc', {}).get('value') or observations.get('device.board', {}).get('value')
    for field, (_, _, critical, _) in FIELDS.items():
        fact = entries[field]
        parts = unknown_parts(field, fact['value'])
        if field == 'device.soc' and fact['value'] is None and observed_soc: parts = []
        if critical and parts: missing.append({'field': field, 'reason': '; '.join(parts)})
        if fact['basis'] == 'assumed': assumed.append(field)
    supplied_soc = entries['device.soc']['value']
    for a, b, reason in ((supplied_soc, observed_soc, 'Supplied SoC differs from context device observation'),
                         (supplied_soc, (device or {}).get('soc'), 'Supplied SoC differs from recording'),
                         (observed_soc, (device or {}).get('soc'), 'Context device differs from recording'),
                         (entries['game.package']['value'], (device or {}).get('package'), 'Game package differs from recording')):
        if a and b and a.casefold() != b.casefold(): conflicts.append(reason + ': ' + a + ' / ' + b)
    if entries['cpu.isa']['value'] and entries['cpu.isa']['value'].lower() in ('arm64-v8a', 'aarch64', 'arm64'):
        warnings.append('The supplied CPU architecture identifies an ABI/execution state, not the exact ISA revision.')
        missing.append({'field': 'cpu.isa', 'reason': 'Only ABI/execution state supplied; ISA revision remains unknown'})
    present = observations.get('cpu.present', {}).get('value')
    declared = entries['cpu.clusters']['value']
    physical_ids = None
    if present:
        try: physical_ids = set(parse_cpu_list(present))
        except ValueError: warnings.append('Cannot interpret observed present CPU IDs; topology cross-check unavailable.')
    declared_ids = set(cpu for group in (declared or []) for cpu in group['cpus'])
    if physical_ids is not None and declared:
        if declared_ids - physical_ids: conflicts.append('Supplied CPU IDs are not present on the observed device: ' + str(sorted(declared_ids - physical_ids)))
        if physical_ids - declared_ids: missing.append({'field': 'cpu.clusters', 'reason': 'Some observed CPU IDs lack a supplied core-group description'})
    for cache in entries['memory.caches']['value'] or []:
        if physical_ids is not None and cache.get('shared_cpus') and set(cache['shared_cpus']) - physical_ids:
            conflicts.append('A supplied cache-sharing group contains CPU IDs absent from the observed device')
    if entries['game.engine']['value']:
        warnings.append('Engine identity does not prove its thread model; supplied thread roles annotate names only.')
    if entries['render.api']['value'] == 'Vulkan':
        warnings.append('The game uses Vulkan; the POC GPU generator uses synthetic OpenGL ES, so rendering equivalence is not established.')
    if not observations: warnings.append('No device observations attached; human entries have not been cross-checked against a phone.')
    recommendations = [
        'Use separate original/replay PMU captures to compare cycles and instructions before changing the CPU kernel.',
        'Sweep memory fraction and working set one variable at a time; cache sizes do not imply DRAM traffic.',
        'Keep render resolution, frame cap, dynamic resolution, and thermal/display conditions fixed during validation.']
    caches = entries['memory.caches']['value']
    if caches:
        largest = max((c.get('size_kib') or 0) for c in caches)
        recommendations.append('Declared largest cache: {} KiB. Current working-set choices are 1/2/4/8/16 MiB per worker; test below/above relevant cache sizes where possible. These are experiment suggestions, not applied settings.'.format(largest))
        if largest >= 16384: warnings.append('Current 16 MiB per-worker limit cannot exceed the declared largest cache; a larger memory experiment needs runtime changes.')
    return {'missing_critical': missing, 'assumptions': assumed, 'conflicts': conflicts, 'warnings': warnings,
            'recommendations': recommendations,
            'ready_for_review': not missing and not conflicts and not any(FIELDS[f][2] for f in assumed),
            'scope': 'Information completeness only. Supplied evidence is not independently verified and is not a fidelity score.'}


def envelope(document, device=None, strict=False):
    assessment = review(document, device)
    if assessment['conflicts']: raise ValueError('Context conflict: ' + '; '.join(assessment['conflicts']))
    if strict and not assessment['ready_for_review']:
        raise ValueError('Critical context is incomplete or assumed; run context review and fill the gaps')
    return {'sha256': digest(document), 'document': copy.deepcopy(document), 'review': assessment}


def markdown(document):
    assessment = review(document)
    def safe(s): return str(s).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('|', '\\|').replace('\n', ' ')
    lines = ['# GameEcho context review', '', assessment['scope'], '',
             '## Critical gaps', '']
    lines += ['- ' + safe(m['field']) + ': ' + safe(m['reason']) for m in assessment['missing_critical']] or ['No critical missing fields.']
    lines += ['', '## Supplied information', '', '| Field | Value | Basis | Source / explanation |', '| --- | --- | --- | --- |']
    for field, fact in document['entries'].items():
        value = 'unknown' if fact['value'] is None else (fact['value'] if isinstance(fact['value'], str) else json.dumps(fact['value']))
        lines.append('| {} | {} | {} | {} |'.format(safe(field), safe(value), fact['basis'], safe(fact['source'])))
    for title, items in (('Conflicts', assessment['conflicts']), ('Assumptions', assessment['assumptions']), ('Warnings', assessment['warnings']), ('Suggested experiments', assessment['recommendations'])):
        lines += ['', '## ' + title, ''] + (['- ' + safe(v) for v in items] or ['None.'])
    lines += ['', '## Device observations', '', 'Read-only observations are retained separately; they do not fill human claims automatically.', '']
    lines += ['- ' + safe(k) + ': ' + safe(v['value'] or 'unavailable') for k, v in document['observations'].items()]
    return '\n'.join(lines) + '\n'


def guide(document, save_path, ask=input, tell=print, all_fields=False):
    tell('Enter to keep a value, ? for help, unknown to clear it, or quit to save and stop. For structured fields, type wizard for guided questions or enter JSON. Values need a basis and source; blank sources are not accepted.')
    for field, (label, kind, critical, help_text) in FIELDS.items():
        if not all_fields and not critical: continue
        while True:
            tell('\n' + label + ' [' + field + ']\n' + help_text)
            tell('Current: ' + json.dumps(document['entries'][field]['value']))
            observed = document['observations'].get(field, {}).get('value')
            if observed: tell('Phone observation (separate from your entry): ' + observed)
            try:
                answer = ask('Value: ').strip()
                if answer == 'quit': save(save_path, document); return
                if not answer: break
                if answer == '?':
                    tell('Format example (illustrative, not detected): ' + json.dumps(EXAMPLES.get(kind, 'text; use unknown if unavailable'))); continue
                value = guided_value(kind, ask) if answer == 'wizard' and kind in EXAMPLES else parse_value(field, answer)
                if value is None: set_fact(document, field, None, 'unknown', ''); save(save_path, document); break
                validate_value(field, value)
                basis = ask('Basis [documented/measured/reported/assumed]: ').strip()
                source = ask('Source URL, document section, measurement, or assumption rationale: ').strip()
                note = ask('Optional note: ').strip()
                set_fact(document, field, value, basis, source, note); save(save_path, document); break
            except (ValueError, TypeError) as error: tell(str(error))
            except (EOFError, KeyboardInterrupt): save(save_path, document); tell('\nProgress saved.'); return
