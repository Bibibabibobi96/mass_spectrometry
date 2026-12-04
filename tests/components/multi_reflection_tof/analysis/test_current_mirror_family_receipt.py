"""Current mirror-family input admission at real downstream worker boundaries."""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from msplatform.components.multi_reflection_tof.mirror_family_receipt import (
    FixedHardwareMirrorPoint, ManagedMirrorFamily, MIRROR_MODE, MIRROR_QUALIFICATION,
    load_managed_mirror_family,
)
from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.io.file_identity import file_sha256
from msplatform.io.manifest_records import file_record
from msplatform.applications import mr_exact_k, mr_stripe_seed

MODEL = Path(__file__).resolve().parents[4] / 'src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json'
VOLTAGES = [0.0, -5303.6360420719, -2679.2330778768383, 3867.1398578575227, 5532.572279301402]


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value) + '\n', encoding='utf-8')
    return path


def published_family(root, *, mode=MIRROR_MODE, model_name='physical_model.json', model=None):
    contract = write_json(root / 'inputs' / model_name, model or json.loads(MODEL.read_text(encoding='utf-8')))
    l0 = write_json(root / 'results/mirror_l0_family_receipt.json', {})
    mapping = write_json(root / 'results/mirror_mapping_selection.json', {
        'gamma_target_root_family': {'roots': [{
            'l0_receipt': {'electrode_voltages_v': VOLTAGES},
            'l1_screen': {'nominal_mapping': {'gamma_degrees': 90.00000002}},
            'probe_convergence': {'status': 'pass'},
        }]},
    })
    summary = write_json(root / 'summary.json', {
        'role': 'mrtof_mirror_family_summary', 'status': 'success',
        'qualification': MIRROR_QUALIFICATION,
        'input_identity': {'contract_sha256': file_sha256(contract),
            'l0_receipt_sha256': file_sha256(l0), 'l1_receipt_sha256': file_sha256(mapping)},
        'selected_mirror_voltages_v': dict(zip('ABCDE', VOLTAGES)),
    })
    identity = {'run_id': 'family-test', 'project': 'multi_reflection_tof', 'mode': mode}
    config = write_json(root / 'run_config.json', identity)
    return write_json(root / 'run_manifest.json', {
        **identity, 'schema_version': 2, 'status': 'success', 'run_config': file_record(config),
        'inputs': {'physical_model': file_record(contract)},
        'outputs': [file_record(summary), file_record(l0), file_record(mapping)],
    })


class CurrentMirrorFamilyReaderTests(unittest.TestCase):
    def test_current_family_preserves_physical_point_and_source_bytes(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest = published_family(root)
            before = {p: p.read_bytes() for p in root.rglob('*') if p.is_file()}
            family = load_managed_mirror_family(manifest, MODEL)
            self.assertIsInstance(family, ManagedMirrorFamily)
            self.assertEqual(family.design.electrode_voltages_v, tuple(VOLTAGES))
            self.assertAlmostEqual(family.nominal_axial_width_w_mm, 586.9393396818346)
            self.assertEqual(len(family.root_family), 1)
            point = FixedHardwareMirrorPoint(family.design, family.energy_points_v,
                family.nominal_energy_per_charge_v, family.nominal_reduced_period_mm_per_sqrt_v,
                family.nominal_axial_width_w_mm, family.contract)
            self.assertEqual(point.design, family.design)
            self.assertEqual({p: p.read_bytes() for p in root.rglob('*') if p.is_file()}, before)

    def test_current_family_reaches_exact_k_and_stripe_science(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest = published_family(root / 'parent')
            model = write_json(root / 'model.json', json.loads(MODEL.read_text(encoding='utf-8')))
            with patch.object(mr_exact_k.science, 'solve_exact_k_operating_point', return_value={}) as solve:
                self.assertEqual(mr_exact_k.solve_exact_k_operating_point(manifest, model)['schema_version'], 3)
                self.assertIsInstance(solve.call_args.args[1], ManagedMirrorFamily)
            with patch.object(mr_stripe_seed.science, 'build_operating_seed_report', return_value={'status': 'accepted'}) as solve:
                self.assertEqual(mr_stripe_seed.build_operating_seed_report(manifest, model,
                    accelerator_geometry_authority=object()), {'status': 'accepted'})
                self.assertIsInstance(solve.call_args.args[0], ManagedMirrorFamily)

    def test_old_mode_and_old_model_name_are_not_current_inputs(self):
        for options in ({'mode': 'analytic_mirror_l0_l1_candidate'},
                        {'model_name': 'simion_candidate_two_zone.json'}):
            with self.subTest(options=options), TemporaryDirectory() as temporary:
                manifest = published_family(Path(temporary), **options)
                with self.assertRaises(ModelContractError):
                    load_managed_mirror_family(manifest, MODEL)

    def test_recorded_v1_is_not_a_new_family_member_selection(self):
        old = json.loads((Path(__file__).with_name('fixtures') / 'mr_physical_model_v1.json').read_text(encoding='utf-8'))
        with TemporaryDirectory() as temporary:
            manifest = published_family(Path(temporary), model=old)
            with self.assertRaisesRegex(ModelContractError, 'requires schema 2'):
                load_managed_mirror_family(manifest, MODEL)

    def test_mismatch_and_tamper_refuse_before_downstream_dispatch_or_output(self):
        for mutation in ('mismatch', 'tamper', 'old'):
            with self.subTest(mutation=mutation), TemporaryDirectory() as temporary:
                root = Path(temporary)
                manifest = published_family(root / 'parent', mode=('analytic_mirror_l0_l1_candidate' if mutation == 'old' else MIRROR_MODE))
                current = json.loads(MODEL.read_text(encoding='utf-8'))
                if mutation == 'mismatch':
                    current['mirror']['theory_requirements']['berdnikov_transverse_half_gap_mm'] = 16.0
                model = write_json(root / 'model.json', current)
                if mutation == 'tamper':
                    (manifest.parent / 'summary.json').write_text('{}', encoding='utf-8')
                for worker, science_name, inputs, extra in (
                    (mr_exact_k, 'solve_exact_k_operating_point', {'physical_model': str(model), 'parent_mirror_run_manifest': str(manifest)}, {}),
                    (mr_stripe_seed, 'build_operating_seed_report', {'physical_model': str(model), 'parent_mirror_run_manifest': str(manifest), 'accelerator_component_contract': str(model)}, {'parameters': {'AcceleratorGeometryProfileId': 'explicit'}}),
                ):
                    config = write_json(root / 'downstream/run_config.json', {'run_id': 'downstream', 'inputs': inputs})
                    output = root / 'downstream/summary.json'
                    package = write_json(root / 'package.json', {'schema_version': 1, 'role': 'mr_action_inputs', 'run_id': 'downstream', 'run_config': str(config), 'summary': str(output), **extra})
                    with patch.object(worker.science, science_name) as dispatch, patch.object(mr_stripe_seed, 'read_accelerator_geometry_authority', return_value=object()):
                        with self.assertRaises(ModelContractError):
                            worker.run_worker_package(package)
                        dispatch.assert_not_called()
                    self.assertFalse(output.exists())


if __name__ == '__main__':
    unittest.main()
