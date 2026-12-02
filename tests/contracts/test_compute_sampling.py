"""Ordinary parameter authors exercise the shared reference calculate path."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from msplatform.compute.api import calculate_many
from msplatform.compute.inputs import load_reference_requests
from msplatform.compute.sampling import expand_parameters
from msplatform.results.particle_data import read_particle_data
from msplatform.storage import ArtifactStore

ROOT = Path(__file__).resolve().parents[2]


class ComputeSamplingTests(unittest.TestCase):
    def test_explicit_modes_freeze_values_and_refuse_ambiguous_pairs(self):
        base = {'a': 0, 'b': [0, 0]}
        axes = {'a': [1, 2], 'b.0': [3, 4]}
        rows = expand_parameters(base, mode='product', axes=axes)
        self.assertEqual([(r['a'], r['b'][0]) for r in rows], [(1, 3), (1, 4), (2, 3), (2, 4)])
        self.assertEqual(expand_parameters(base, mode='zip', axes=axes), (rows[0], rows[3]))
        self.assertEqual(expand_parameters(base, mode='pairs', pairs=[{'a': 2}, {'a': 1}]),
                         ({'a': 2, 'b': [0, 0]}, {'a': 1, 'b': [0, 0]}))
        rows[0]['b'][1] = 9
        self.assertEqual(base, {'a': 0, 'b': [0, 0]})
        self.assertEqual(rows[1]['b'][1], 0)
        for kwargs in (
            dict(mode='zip', axes={'a': [1], 'b.0': [2, 3]}),
            dict(mode='product', axes={'missing': [1]}),
            dict(mode='product', axes={'b': [[1, 2]], 'b.0': [3]}),
            dict(mode='product', axes={'b.0': [1], 'b.00': [2]}),
            dict(mode='pairs', pairs=[{'a': 1}, {'b': [2, 3]}]),
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                expand_parameters(base, **kwargs)

    def test_all_requests_preflight_without_starting_runs(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'parameters.toml'
            base = (ROOT / 'recipes/reference/uniform_e.toml').as_posix()
            path.write_text(f'base = "{base}"\n[parameters]\nmode = "product"\n'
                            '[parameters.axes]\n"numerics.end_time_s" = [1e-6, -1.0]\n', encoding='utf-8')
            with self.assertRaises(ValueError):
                load_reference_requests(path)
            path.write_text(path.read_text(encoding='utf-8').replace('numerics.end_time_s', 'numerics.end_time_us'), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'unknown parameter'):
                load_reference_requests(path)

    def test_organization_path_and_later_edits_do_not_change_frozen_requests(self):
        source = ROOT / 'research/reference_field_response/requests.toml'
        original = load_reference_requests(source)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'unrelated-question.toml'
            text = source.read_text(encoding='utf-8').replace(
                '../../recipes/reference/uniform_e.toml',
                (ROOT / 'recipes/reference/uniform_e.toml').as_posix())
            path.write_text(text, encoding='utf-8')
            moved = load_reference_requests(path)
            path.write_text('invalid after capture', encoding='utf-8')
            self.assertEqual([r.to_dict() for r in moved], [r.to_dict() for r in original])

    def test_two_research_questions_share_calculation_and_store(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ArtifactStore(directory)
            keys = []
            for question in ('reference_field_response', 'reference_injection_velocity'):
                requests = load_reference_requests(ROOT / 'research' / question / 'requests.toml')
                self.assertEqual(len(requests), 2)
                results = calculate_many(requests, artifact_root=directory)
                for ordinal, (request, result) in enumerate(zip(requests, results, strict=True), start=1):
                    before = request.to_dict()
                    self.assertFalse({'assembly', 'recipe_id', 'label'} & before.keys())
                    path = store.inspect_run(result['run_id'])
                    provenance = json.loads((path / 'provenance.json').read_text(encoding='utf-8'))
                    self.assertIsNone(provenance['author_sha256'])
                    self.assertEqual(provenance["input_sources"]["ordinal"], ordinal)
                    parameters = ROOT / "research" / question / "requests.toml"
                    self.assertEqual(provenance["input_sources"]["parameters_sha256"],
                                     hashlib.sha256(parameters.read_bytes()).hexdigest().upper())
                    keys.append(provenance['batches'][0]['task_key'])
                    data = read_particle_data(path)
                    terminal = data['terminal_states'][0]
                    particle = before['initial_states'][0]
                    dt = terminal['time_s'] - particle['time_s']
                    acceleration = particle['charge_c'] * before['field_source']['electric_field_v_m'][0] / particle['mass_kg']
                    expected = particle['velocity_m_s'][0] + acceleration * dt
                    self.assertAlmostEqual(terminal['velocity_m_s'][0], expected, delta=1e-7)
                    self.assertEqual(request.to_dict(), before)
                    changed = copy.deepcopy(before)
                    changed['numerics']['end_time_s'] = -1
                    self.assertNotEqual(changed, request.to_dict())
            self.assertEqual(len(set(keys)), 4)
