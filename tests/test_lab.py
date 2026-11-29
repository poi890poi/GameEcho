"""Synthetic fixtures verify calibration decisions, never physical fidelity."""
import copy
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'host'))
import gameecho_lab as lab
import gameecho_model as model
from test_host import capture, ge


def setup():
    profile = ge.compile_capture(capture(), memory_percent=20, gpu_mode='fixed', gpu_duty=0.2)
    m = model.create(profile)
    c = lab.contract_template()
    c['scenario'] = 'synthetic logic test, not game evidence'
    c['conditions'] = {key: 'test-only' for key in c['conditions']}
    c['windows'] = [{'start_ns': 0, 'duration_ns': 100000000}, {'start_ns': 100000000, 'duration_ns': 100000000}]
    c['metrics'] = {key: {'unit': 'count/s', 'scope': 'test-process', 'instrument': 'arm-pmu',
                           'relative_tolerance': 0.1, 'absolute_tolerance': 1} for key in ('instructions', 'cycles')}
    return m, c


def observation(c, tag, role='reference', h=None, values=None, collected=None):
    o = lab.observation_template(c, 'test-soc', role, h)
    for i, run in enumerate(o['runs']):
        run.update(run_id=tag + str(i), evidence_sha256=hashlib.sha256((tag + str(i)).encode()).hexdigest(),
                   collected_utc=collected or lab.utc(), complete=True, conditions_ok=True)
        for key in c['metrics']:
            run['metrics'][key]['values'] = list((values or {}).get(key, [100, 100]))
    return o


def session():
    m, c = setup()
    return lab.initialize(m, c, observation(c, 'reference'))


def measured(s, tag, values=None):
    t = s['trials'][s['pending']]
    return observation(s['inputs']['contract'], tag, 'replay', t['profile_sha256'], values)


def baseline(s, values=None):
    lab.propose(s)
    return lab.tell(s, measured(s, 'baseline', values or {'instructions': [130, 130], 'cycles': [130, 130]}))


class ModelTests(unittest.TestCase):
    def test_explicit_frame_control_preserves_legacy_models(self):
        m, _ = setup()
        self.assertNotIn('frame_period_ms', m['parameters'])
        p = m['base_profile']; p['kind'] = 'calibrated-load'; p['frame_period_ms'] = 16.666667
        m = model.create(p)
        result = model.materialize(m, dict(m['parameters'], frame_period_ms=33.333333))
        self.assertAlmostEqual(result['frame_period_ms'], 33.333333)
        self.assertEqual(result['workers'], p['workers'])
        with self.assertRaises(ValueError): model.materialize(m, dict(m['parameters'], frame_period_ms=200))

    def test_identity_and_input_immutability(self):
        m, _ = setup(); original = copy.deepcopy(m)
        p = model.materialize(m)
        for key in ('workers', 'span_ns', 'offset_ns', 'memory_percent', 'gpu_duty', 'soc'):
            self.assertEqual(p[key], m['base_profile'][key])
        self.assertEqual(m, original)

    def test_parameters_change_work_not_timing_or_context(self):
        m, _ = setup(); m['base_profile']['human_context'] = {'test': 'preserve'}
        m['base_sha256'] = model.digest(m['base_profile'])
        p = model.materialize(m, dict(m['parameters'], cpu_scale=1.2))
        self.assertEqual(p['workers'][0]['instructions'], [12000])
        self.assertEqual(p['human_context'], m['base_profile']['human_context'])
        self.assertEqual(p['offset_ns'], m['base_profile']['offset_ns'])

    def test_bounds_reject_instead_of_clipping(self):
        m, _ = setup()
        for changes in ({'cpu_scale': 10}, {'memory_percent': 1.5}, {'working_set_mib': 3},
                        {'gpu_bias': 0.8}, {'gpu_scale': float('nan')}, {'cpu_scale': True}):
            with self.assertRaises(ValueError): model.materialize(m, dict(m['parameters'], **changes))
        m['base_profile']['workers'][0]['instructions'] = [10000000000]
        m['base_sha256'] = model.digest(m['base_profile'])
        with self.assertRaises(ValueError): model.materialize(m, dict(m['parameters'], cpu_scale=2))

    def test_neighbors_change_one_parameter(self):
        m, _ = setup()
        for key, values in model.neighbors(m, m['parameters']):
            self.assertEqual([k for k in values if values[k] != m['parameters'][k]], [key])

    def test_base_hash_and_unknown_knob_rejected(self):
        m, _ = setup(); m['base_profile']['soc'] = 'other'
        with self.assertRaisesRegex(ValueError, 'hash'): model.materialize(m)
        m, _ = setup()
        with self.assertRaises(ValueError): model.materialize(m, dict(m['parameters'], shader_mix=5))


class LabTests(unittest.TestCase):
    def setUp(self):
        # Synthetic runs need distinct capture times even on coarse Windows clocks.
        self.clock = datetime.now(timezone.utc) - timedelta(minutes=1)
        def tick():
            self.clock += timedelta(milliseconds=1)
            return self.clock.isoformat()
        clock_patch = patch.object(lab, 'utc', side_effect=tick)
        clock_patch.start(); self.addCleanup(clock_patch.stop)

    def test_template_cannot_be_used_as_evidence(self):
        m, c = setup()
        with self.assertRaises(ValueError): lab.validate_contract(lab.contract_template(), 200000000)
        with self.assertRaises(ValueError): lab.initialize(m, c, lab.observation_template(c, 'test-soc', 'reference'))

    def test_baseline_resume_and_no_tuning_before_measurement(self):
        s = session(); first = lab.propose(s)
        self.assertEqual(lab.propose(s), first); self.assertEqual(len(s['trials']), 1)
        with self.assertRaises(ValueError): lab.propose(s, ('cpu_scale', 1.1), 'test')

    def test_accept_improvement_and_retain_negative_results(self):
        s = session(); baseline(s)
        lab.propose(s, ('cpu_scale', 0.9), 'less CPU work')
        result = lab.tell(s, measured(s, 'better', {'instructions': [110, 110], 'cycles': [110, 110]}))
        self.assertEqual(result['status'], 'accepted'); self.assertEqual(s['best'], 1)
        lab.propose(s, ('cpu_scale', 0.8), 'test another step')
        result = lab.tell(s, measured(s, 'worse', {'instructions': [150, 150], 'cycles': [150, 150]}))
        self.assertEqual(result['status'], 'rejected'); self.assertEqual(s['best'], 1)
        self.assertIn('observation', s['trials'][2])

    def test_regression_in_one_window_cannot_hide_in_average(self):
        s = session(); baseline(s, {'instructions': [140, 100], 'cycles': [140, 140]})
        lab.propose(s, ('cpu_scale', 0.9), 'probe')
        result = lab.tell(s, measured(s, 'tradeoff', {'instructions': [120, 120], 'cycles': [120, 120]}))
        self.assertLess(result['assessment']['score'], s['trials'][0]['assessment']['score'])
        self.assertEqual(result['status'], 'rejected')

    def test_branch_repairs_rejected_trial_without_weakening_acceptance(self):
        s = session(); baseline(s)
        lab.propose(s, ('cpu_scale', 0.9), 'probe')
        rejected = lab.tell(s, measured(s, 'rejected', {'instructions': [150, 150], 'cycles': [150, 150]}))
        self.assertEqual(rejected['status'], 'rejected')
        with self.assertRaises(ValueError): lab.propose(s, ('gpu_scale', 0.5), 'repair', parent=9)
        with self.assertRaises(ValueError): lab.propose(s, parent=1)
        trial = lab.propose(s, ('gpu_scale', 0.5), 'repair another dimension', parent=1)
        self.assertEqual(trial['parent_trial'], 1)
        self.assertEqual(trial['parameters']['cpu_scale'], 0.9)
        self.assertEqual(s['best'], 0)
        result = lab.tell(s, measured(s, 'repair', {'instructions': [110, 110], 'cycles': [110, 110]}))
        self.assertEqual(result['status'], 'accepted')
        self.assertEqual(s['trials'][1]['status'], 'rejected')

    def test_noise_is_inconclusive_not_success(self):
        s = session(); baseline(s); lab.propose(s)
        o = measured(s, 'noisy'); o['runs'][0]['metrics']['cycles']['values'][0] = 120
        self.assertEqual(lab.tell(s, o)['status'], 'inconclusive'); self.assertEqual(s['best'], 0)

    def test_noisy_reference_blocks_study(self):
        m, c = setup(); o = observation(c, 'noisy'); o['runs'][0]['metrics']['instructions']['values'][0] = 130
        with self.assertRaisesRegex(ValueError, 'noise'): lab.initialize(m, c, o)

    def test_missing_metrics_false_zero_and_self_report_rejected(self):
        s = session(); lab.propose(s)
        for corrupt in ('missing', 'null', 'instrument', 'units', 'complete', 'conditions'):
            o = measured(s, corrupt)
            if corrupt == 'missing': del o['runs'][0]['metrics']['cycles']
            elif corrupt == 'null': o['runs'][0]['metrics']['cycles']['values'][0] = None
            elif corrupt == 'instrument': o['runs'][0]['metrics']['cycles']['instrument'] = 'nominal-work'
            elif corrupt == 'units': o['runs'][0]['metrics']['cycles']['unit'] = 'Hz'
            elif corrupt == 'complete': o['runs'][0]['complete'] = False
            else: o['runs'][0]['conditions_ok'] = False
            with self.assertRaises(ValueError): lab.tell(s, o)
        self.assertEqual(s['pending'], 0)

    def test_wrong_device_profile_conditions_and_windows_rejected(self):
        s = session(); lab.propose(s)
        for key, value in [('soc', 'other'), ('profile_sha256', '0' * 64), ('conditions_sha256', '0' * 64),
                           ('windows', []), ('scenario', 'different')]:
            o = measured(s, key); o[key] = value
            with self.assertRaises(ValueError): lab.tell(s, o)

    def test_evidence_cannot_be_reused_or_copied_into_repeats(self):
        s = session(); lab.propose(s); o = measured(s, 'reference')
        with self.assertRaisesRegex(ValueError, 'Previously used'): lab.tell(s, o)
        o = measured(s, 'copied'); o['runs'][1] = copy.deepcopy(o['runs'][0])
        with self.assertRaisesRegex(ValueError, 'Independent'): lab.tell(s, o)

    def test_contract_cannot_change_mid_study(self):
        s = session(); s['inputs']['contract']['metrics']['cycles']['relative_tolerance'] = 1
        with self.assertRaisesRegex(ValueError, 'inputs changed'): lab.propose(s)

    def test_budget_and_failure_accounting(self):
        m, c = setup(); c['max_trials'] = 2
        s = lab.initialize(m, c, observation(c, 'reference')); baseline(s)
        lab.propose(s); lab.fail(s, 'phone exceeded starting temperature range')
        self.assertEqual(s['trials'][1]['status'], 'failed')
        with self.assertRaisesRegex(ValueError, 'budget'): lab.propose(s)

    def test_freeze_fresh_holdout_and_terminal_verdict(self):
        s = session(); baseline(s); selected = lab.freeze(s); c = s['inputs']['contract']
        with self.assertRaisesRegex(ValueError, 'frozen'): lab.propose(s)
        ref = observation(c, 'holdout-reference')
        rep = observation(c, 'holdout-replay', 'replay', selected['profile_sha256'])
        result = lab.validate_holdout(s, ref, rep)
        self.assertEqual(result['verdict'], 'within-contract')
        with self.assertRaises(ValueError): lab.validate_holdout(s, ref, rep)
        self.assertEqual(lab.report(s)['verdict'], 'within-contract')

    def test_old_holdout_and_shared_holdout_evidence_rejected(self):
        s = session(); baseline(s); selected = lab.freeze(s); c = s['inputs']['contract']
        old = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        ref = observation(c, 'hold-ref', collected=old)
        rep = observation(c, 'hold-rep', 'replay', selected['profile_sha256'])
        with self.assertRaisesRegex(ValueError, 'Fresh'): lab.validate_holdout(s, ref, rep)
        ref = observation(c, 'shared'); rep = observation(c, 'shared', 'replay', selected['profile_sha256'])
        with self.assertRaisesRegex(ValueError, 'independent'): lab.validate_holdout(s, ref, rep)

    def test_failed_holdout_does_not_reopen_tuning(self):
        s = session(); baseline(s); selected = lab.freeze(s); c = s['inputs']['contract']
        rep = observation(c, 'hold-rep', 'replay', selected['profile_sha256'], {'cycles': [200, 200]})
        self.assertEqual(lab.validate_holdout(s, observation(c, 'hold-ref'), rep)['verdict'], 'not-validated')
        with self.assertRaises(ValueError): lab.propose(s)

    def test_zero_reference_uses_absolute_tolerance(self):
        _, c = setup()
        ref = observation(c, 'zero', values={'cycles': [0, 0]})
        rep = observation(c, 'small', values={'cycles': [0.5, 0.5]})
        self.assertEqual(lab.assess(ref, rep, c)['metrics']['cycles']['worst_gap'], 0.5)

    def test_cli_resume_exact_hash_and_lock(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'study.json'; lab.save(path, session())
            command = [sys.executable, str(Path(lab.__file__)), 'ask', '--session', str(path)]
            first = json.loads(subprocess.check_output(command))
            second = json.loads(subprocess.check_output(command))
            self.assertEqual(first, second)
            self.assertEqual(hashlib.sha256(Path(first['profile']).read_bytes()).hexdigest(), first['profile_sha256'])
            lock = path.with_suffix('.json.lock'); lock.write_text('held')
            p = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.assertNotEqual(p.returncode, 0); self.assertTrue(lock.exists())

    def test_report_identifies_signed_gaps_and_possible_controls(self):
        s = session(); baseline(s)
        report = lab.report(s)
        self.assertEqual(report['gaps'][0]['direction'], 'replay-high')
        self.assertIn('cpu_scale', report['gaps'][0]['candidate_parameters'])
        self.assertEqual(report['verdict'], 'not-validated')

    def test_freeze_resume_preserves_holdout_cutoff(self):
        s = session(); baseline(s); selected = lab.freeze(s); cutoff = s['frozen_utc']
        self.assertEqual(lab.freeze(s), selected)
        self.assertEqual(s['frozen_utc'], cutoff)


if __name__ == '__main__':
    unittest.main()
