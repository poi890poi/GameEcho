import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'host'))
import gameecho_unrooted as u


def cpu(t, ticks, start=100):
    return {'stat': {'tid': 12, 'start_ticks': start, 'cpu_ticks': ticks, 'threads': 200},
            'host_midpoint_ns': t, 'read_duration_ms': 20}


class UnrootedTests(unittest.TestCase):
    def test_stat_handles_spaces_parentheses_and_thread_count(self):
        fields = ['0'] * 40; fields[0] = 'S'; fields[11] = '100'; fields[12] = '50'
        fields[17] = '202'; fields[19] = '42'; fields[36] = '7'
        row = u.proc_stat('12 (worker (busy)) ' + ' '.join(fields))
        self.assertEqual(row['name'], 'worker (busy)'); self.assertEqual(row['cpu_ticks'], 150)
        self.assertEqual(row['threads'], 202); self.assertEqual(row['start_ticks'], 42)

    def test_cpu_uses_both_cpu_times_and_checks_process_identity(self):
        self.assertEqual(u.cpu_rate(cpu(0, 10), cpu(1000000000, 160), 100), 1.5)
        with self.assertRaises(ValueError): u.cpu_rate(cpu(0, 10), cpu(1000000000, 160, 101), 100)
        with self.assertRaises(ValueError): u.cpu_rate(cpu(0, 10), cpu(1000000000, 5), 100)

    def test_actual_present_column_and_pending_fence_filter(self):
        self.assertEqual(u.presentation_times('16666666\n1 20 9\n2 30 10\n0 0 0\n1 9223372036854775807 5\n'), [20, 30])

    def test_duplicate_history_not_double_counted(self):
        result = u.frame_summary([[1, 10000001], [1, 10000001, 20000001], [10000001, 20000001, 30000001]])
        self.assertTrue(result['available']); self.assertEqual(result['frames_after_baseline'], 2)
        self.assertEqual(result['fps'], 100); self.assertEqual(result['interval_p95_ms'], 10)

    def test_lost_history_reset_or_stale_source_is_unavailable(self):
        for history in ([[1,2],[3,4]], [[3,4],[1,2]], [[1,2],[1,2]], [[1,2],[]], [[],[1,2]]):
            self.assertFalse(u.frame_summary(history)['available'])

    def test_missing_gpu_does_not_become_zero_or_power(self):
        samples = [{'cpu': cpu(0, 0), 'surface': None, 'kgsl': None},
                   {'cpu': cpu(1000000000, 100), 'surface': None, 'kgsl': None}]
        report = u.summarize(samples, 100)
        self.assertIsNone(report['gpu_busy_fraction_diagnostic']); self.assertIsNone(report['power_w'])
        self.assertIsNone(report['dram_bytes_per_s']); self.assertIsNone(report['pmu_instructions'])

    def test_busy_pairs_validate_denominators(self):
        self.assertEqual(u.busy_pair('20 100'), [20,100])
        for text in ('0 0', '101 100', 'Permission denied', '-1 100'):
            self.assertIsNone(u.busy_pair(text))


if __name__ == '__main__': unittest.main()
