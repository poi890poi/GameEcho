import copy
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('gameecho_for_context', Path(__file__).resolve().parents[1] / 'host/gameecho.py')
ge = importlib.util.module_from_spec(spec); spec.loader.exec_module(ge)
ctx = ge.context
from test_host import capture


class ContextTests(unittest.TestCase):
    def context(self):
        c = ctx.new_context()
        ctx.set_fact(c, 'device.soc', 'test-soc', 'reported', 'Synthetic test fixture')
        return c

    def test_unknowns_are_not_assumptions_or_zeroes(self):
        c = ctx.new_context(); r = ctx.review(c)
        self.assertFalse(r['ready_for_review']); self.assertGreater(len(r['missing_critical']), 10)
        self.assertIsNone(c['entries']['memory.dram']['value'])
        self.assertEqual(r['assumptions'], [])

    def test_missing_source_and_invalid_update_leave_original_intact(self):
        c = self.context(); original = copy.deepcopy(c)
        with self.assertRaises(ValueError): ctx.set_fact(c, 'game.engine', 'An engine', 'documented', '')
        self.assertEqual(c, original)
        with self.assertRaises(ValueError): ctx.set_fact(c, 'cpu.clusters', [{'name': 'x', 'cpus': [[0]]}], 'reported', 'fixture')

    def test_cpu_groups_cannot_overlap(self):
        groups = [{'name': 'a', 'cpus': [0, 1]}, {'name': 'b', 'cpus': [1, 2]}]
        with self.assertRaisesRegex(ValueError, 'overlap'): ctx.set_fact(self.context(), 'cpu.clusters', groups, 'reported', 'fixture')

    def test_partial_cache_and_dram_entries_remain_gaps(self):
        c = self.context()
        ctx.set_fact(c, 'memory.caches', [{'level': 2, 'kind': 'unified', 'size_kib': 512}], 'reported', 'fixture')
        ctx.set_fact(c, 'memory.dram', {'type': 'test type'}, 'reported', 'fixture')
        fields = [v['field'] for v in ctx.review(c)['missing_critical']]
        self.assertIn('memory.caches', fields); self.assertIn('memory.dram', fields)

    def test_soc_and_package_conflicts_block_compilation(self):
        c = self.context()
        ctx.set_fact(c, 'device.soc', 'another-soc', 'reported', 'fixture')
        with self.assertRaisesRegex(ValueError, 'conflict'): ge.compile_capture(capture(), human_context=c)
        c = self.context(); ctx.set_fact(c, 'game.package', 'com.other.game', 'reported', 'fixture')
        r = capture(); r[0]['package'] = 'com.actual.game'
        with self.assertRaisesRegex(ValueError, 'package'): ge.compile_capture(r, human_context=c)

    def test_embedded_context_hash_and_external_override(self):
        c = self.context(); r = capture(); r.insert(1, {'type': 'context', 'context': ctx.envelope(c)})
        self.assertEqual(ge.compile_capture(r)['human_context']['sha256'], ctx.digest(c))
        r[1]['context']['document']['entries']['device.soc']['value'] = 'tampered'
        with self.assertRaisesRegex(ValueError, 'hash'): ge.compile_capture(r)
        r[1]['context'] = ctx.envelope(c); other = copy.deepcopy(c)
        ctx.set_fact(other, 'game.engine', 'Different engine', 'reported', 'fixture')
        with self.assertRaisesRegex(ValueError, 'differs'): ge.compile_capture(r, human_context=other)

    def test_context_does_not_modify_work_or_memory_gpu_defaults(self):
        c = self.context()
        ctx.set_fact(c, 'render.api', 'Vulkan', 'reported', 'fixture')
        ctx.set_fact(c, 'threads.roles', [{'name': 'render', 'role': 'render worker'}], 'assumed', 'operator hypothesis')
        baseline = ge.compile_capture(capture()); guided = ge.compile_capture(capture(), human_context=c)
        for key in ('memory_percent', 'working_set_mib', 'gpu_duty', 'pin_recorded_cpu', 'offset_ns', 'span_ns'):
            self.assertEqual(baseline[key], guided[key])
        self.assertEqual(baseline['workers'][0]['instructions'], guided['workers'][0]['instructions'])
        self.assertEqual(guided['workers'][0]['human_role']['basis'], 'assumed')
        self.assertTrue(any('OpenGL' in w for w in guided['human_context']['review']['warnings']))

    def test_optional_context_is_backward_compatible_strict_is_explicit(self):
        self.assertNotIn('human_context', ge.compile_capture(capture()))
        with self.assertRaisesRegex(ValueError, 'required'): ge.compile_capture(capture(), require_context=True)
        with self.assertRaisesRegex(ValueError, 'incomplete'): ge.compile_capture(capture(), human_context=self.context(), require_context=True)

    def test_units_and_nonfinite_values_rejected(self):
        c = self.context()
        for field, value in [('render.resolution', [0, 1080]), ('render.fps_cap', float('nan')),
                             ('memory.dram', {'installed_gib': -1}), ('render.api', 'automatic')]:
            with self.assertRaises(ValueError): ctx.set_fact(c, field, value, 'reported', 'fixture')

    def test_guide_saves_and_resumes_without_fabricating(self):
        c = ctx.new_context()
        answers = iter(['test-soc', 'reported', 'Synthetic fixture', '', 'quit'])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'context.json'
            ctx.guide(c, path, ask=lambda _: next(answers), tell=lambda _: None)
            restored = ctx.load(path)
        self.assertEqual(restored['entries']['device.soc']['value'], 'test-soc')
        self.assertIsNone(restored['entries']['cpu.isa']['value'])

    def test_read_only_observations_do_not_become_manual_claims(self):
        class FakeAdb:
            def __init__(self): self.calls = []
            def text(self, *args):
                self.calls.append(args)
                if args[1] == 'getprop ro.soc.model': return 'test-soc'
                if args[1].startswith('for p in '): return '/sys/devices/system/cpu/cpufreq/policy0/related_cpus|0 1\n'
                return ''
        adb = FakeAdb(); c = ctx.new_context(); c['observations'] = ctx.probe(adb)
        ctx.validate(c)
        self.assertIsNone(c['entries']['device.soc']['value'])
        self.assertEqual(c['observations']['device.soc']['value'], 'test-soc')
        self.assertNotIn('device.soc', [m['field'] for m in ctx.review(c)['missing_critical']])
        self.assertTrue(all(call[0] == 'shell' and 'su -c' not in call[1] for call in adb.calls))

    def test_canonical_hash_survives_format_and_key_order(self):
        c = self.context(); shuffled = json.loads(json.dumps(c, sort_keys=True, indent=4))
        self.assertEqual(ctx.digest(c), ctx.digest(shuffled))

    def test_semantic_hash_handles_android_integer_serialization(self):
        c = self.context(); ctx.set_fact(c, 'render.fps_cap', 60.0, 'reported', 'fixture')
        android = copy.deepcopy(c); android['entries']['render.fps_cap']['value'] = 60
        self.assertEqual(ctx.digest(c), ctx.digest(android))

    def test_guided_structured_input_uses_units_and_cpu_ranges(self):
        answers = iter(['1', 'fast', '4-6,7', 'Test core', '2800'])
        value = ctx.guided_value('clusters', lambda _: next(answers))
        ctx.validate_value('cpu.clusters', value)
        self.assertEqual(value[0]['cpus'], [4, 5, 6, 7])
        self.assertEqual(value[0]['max_mhz'], 2800)

    def test_topology_conflict_and_abi_only_description(self):
        c = self.context(); c['observations']['cpu.present'] = {'value': '0-3', 'source': 'fixture', 'observed_utc': 'test'}
        ctx.set_fact(c, 'cpu.clusters', [{'name': 'test', 'cpus': [7], 'microarchitecture': 'test', 'max_mhz': 1000}], 'reported', 'fixture')
        self.assertTrue(ctx.review(c)['conflicts'])
        ctx.set_fact(c, 'cpu.isa', 'arm64-v8a', 'reported', 'fixture')
        self.assertIn('cpu.isa', [m['field'] for m in ctx.review(c)['missing_critical']])


if __name__ == '__main__': unittest.main()
