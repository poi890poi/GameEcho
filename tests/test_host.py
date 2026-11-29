import copy
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('gameecho', Path(__file__).resolve().parents[1] / 'host/gameecho.py')
ge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ge)


def capture():
    return [
        {'type': 'device', 'soc': 'test-soc'},
        {'type': 'header', 'version': 1, 'pmu_scope': 'user_only', 'gpu_source': 'kgsl'},
        {'type': 'sample', 'offset_ns': 0, 'span_ns': 200000000, 'sensors': {'kgsl_busy_total': '20 100'}, 'threads': [
            {'tid': 7, 'start_ticks': 1, 'name': 'render', 'cpu': 4, 'pmu': {'instructions': {'raw': 8000, 'enabled_ns': 100, 'running_ns': 80}}}]},
        {'type': 'footer', 'complete': True, 'samples': 1}]


class HostTests(unittest.TestCase):
    def test_interval_multiplex_scaling(self):
        self.assertEqual(ge.scaled_event({'raw': 8000, 'enabled_ns': 100, 'running_ns': 80}), 10000)
        self.assertIsNone(ge.scaled_event({'raw': 4000, 'enabled_ns': 100, 'running_ns': 40}))
        self.assertIsNone(ge.scaled_event({'raw': None, 'error': 13}))

    def test_no_time_budget_fallback(self):
        c = capture(); c[2]['threads'][0]['pmu']['instructions'] = {'raw': None, 'error': 13}
        c[2]['threads'][0]['cpu_ns'] = 190000000
        with self.assertRaisesRegex(ValueError, 'unavailable'): ge.compile_capture(c)

    def test_compiler_preserves_work_and_explicit_assumptions(self):
        p = ge.compile_capture(capture(), memory_percent=25, gpu_mode='kgsl')
        self.assertEqual(p['workers'][0]['instructions'], [10000])
        self.assertEqual(p['workers'][0]['cpus'], [4])
        self.assertEqual(p['memory_percent'], 25)
        self.assertEqual(p['gpu_duty'], [0.2])
        self.assertFalse(p['pin_recorded_cpu'])

    def test_reused_tid_is_a_distinct_worker(self):
        c = capture(); second = copy.deepcopy(c[2]); second['offset_ns'] = 200000000
        second['threads'][0]['start_ticks'] = 2; c.insert(3, second); c[-1]['samples'] = 2
        p = ge.compile_capture(c)
        self.assertEqual(len(p['workers']), 2)
        self.assertEqual(p['workers'][0]['instructions'], [10000, 0])

    def test_interrupt_and_missing_footer_rejected(self):
        c = capture(); c[-1]['complete'] = False
        with self.assertRaisesRegex(ValueError, 'complete capture'): ge.compile_capture(c)
        with self.assertRaises(ValueError): ge.compile_capture(c[:-1])

    def test_unknown_gpu_is_not_zero_load(self):
        c = capture(); c[2]['sensors']['kgsl_busy_total'] = ''
        with self.assertRaisesRegex(ValueError, 'KGSL'): ge.compile_capture(c, gpu_mode='kgsl')
        self.assertEqual(ge.compile_capture(c)['gpu_duty'], [0.0])

    def test_worker_coverage_gate(self):
        c = capture(); extra = copy.deepcopy(c[2]['threads'][0]); extra['tid'] = 8; c[2]['threads'].append(extra)
        with self.assertRaisesRegex(ValueError, '95%'): ge.compile_capture(c, max_workers=1)

    def test_corrupt_timing_and_counts_rejected(self):
        c = capture(); c[2]['offset_ns'] = 1
        with self.assertRaisesRegex(ValueError, 'contiguous'): ge.compile_capture(c)
        c = capture(); c[2]['threads'][0]['pmu']['instructions']['raw'] = float('nan')
        with self.assertRaises(ValueError): ge.compile_capture(c)

    def test_comparison_does_not_invent_energy_or_missing_counters(self):
        summary = ge.summarize_capture(capture())
        self.assertEqual(summary['instructions_per_s'], 50000)
        self.assertIsNone(summary['cycles_per_s'])
        self.assertIsNone(summary['energy_j'])
        self.assertAlmostEqual(summary['gpu_busy_fraction'], 0.2)

    def test_gpu_and_memory_bounds(self):
        with self.assertRaises(ValueError): ge.compile_capture(capture(), memory_percent=101)
        with self.assertRaises(ValueError): ge.compile_capture(capture(), working_set_mib=3)
        with self.assertRaises(ValueError): ge.compile_capture(capture(), gpu_mode='fixed', gpu_duty=float('nan'))
        self.assertIsNone(ge.kgsl_duty('101 100'))
        self.assertIsNone(ge.kgsl_duty('0 0'))


if __name__ == '__main__':
    unittest.main()
