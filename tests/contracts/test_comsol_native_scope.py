"""COMSOL native scope uses frozen Assembly provenance, not instance names."""
import copy
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest

from msplatform import assembly, components, examples
from msplatform.adapters.comsol.assembly_native_scope import require_supported_artifact, require_supported_plan
from msplatform.applications.comsol_tracing import resolve_geometry_request
from msplatform.io.manifest_records import file_record


class ComsolNativeScopeTests(unittest.TestCase):
    def test_selected_project_identity_and_unknown_fail_closed(self):
        study = examples.load_example_document('oa_split_tof_native_small_v1')
        instrument = assembly.assemble(study['composition'], {
            key: components.resolve_component(value) for key, value in study['component_requests'].items()})
        current = instrument.composition_plan
        before = copy.deepcopy(current)
        require_supported_plan(current)
        self.assertEqual(current, before)
        self.assertEqual((current['schema_version'], current['role'], current['assembly_definition_id']),
                         (9, 'assembly_composition_plan', 'instrument_assembly'))
        self.assertEqual(current['components']['tof']['component_id'], 'single_reflection_tof')
        variants = [{}, {'components': {}}, {'components': {'renamed': {}}}]
        for change in ('retired', 'missing', 'old_key', 'mixed_key', 'old_version', 'old_role', 'old_definition'):
            plan = copy.deepcopy(current)
            if change == 'retired': plan['components']['tof']['component_id'] = 'single_reflection_oa_tof_mass_analyzer'
            elif change == 'missing': plan['components']['tof'].pop('component_id')
            elif change == 'old_key': plan['components']['tof']['project_id'] = plan['components']['tof'].pop('component_id')
            elif change == 'mixed_key': plan['components']['tof']['project_id'] = plan['components']['tof']['component_id']
            elif change == 'old_version': plan['schema_version'] = 7
            elif change == 'old_role': plan['role'] = 'integration_composition_plan_do_not_edit'
            else: plan['integration_id'] = plan.pop('assembly_definition_id')
            variants.append(plan)
        for plan in variants:
            with self.subTest(plan=plan), self.assertRaises(ValueError):
                require_supported_plan(plan)

    def test_frozen_geometry_provenance_and_projection(self):
        study = examples.load_example_document('oa_split_tof_native_small_v1')
        instrument = assembly.assemble(study['composition'], {k: components.resolve_component(v) for k,v in study['component_requests'].items()})
        result = resolve_geometry_request(instrument, outer_box_mm={'min': [-400,-400,-100], 'max': [400,400,920]},
                                          geometry_validation={'position_mm': 1e-6, 'normal_abs': 1e-6})
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); proj = root/'projection.json'; config = root/'config.json'; manifest = root/'manifest.json'
            proj.write_text(json.dumps(result['projection']), encoding='utf-8')
            parameters = {'action': 'build_comsol_geometry', 'assembly': result['assembly'], 'projection': result['projection']}
            config.write_text(json.dumps({'parameters': parameters}), encoding='utf-8')
            projection_record = file_record(proj, 'required_evidence')
            def save():
                config_record = file_record(config, 'required_evidence')
                manifest.write_text(json.dumps({'run_config': config_record, 'inputs': {}, 'outputs': [projection_record]}), encoding='utf-8')
            save()
            artifact = SimpleNamespace(kind='geometry_artifact', data_records={'projection': projection_record},
                                       manifest_location=manifest, data_path=lambda name: proj)
            original = {path: path.read_bytes() for path in (proj, config, manifest)}
            require_supported_artifact(artifact)
            self.assertEqual({path: path.read_bytes() for path in original}, original)
            self.assertEqual(result['assembly']['composition_plan']['schema_version'], 9)
            # Matching the producer's two projection copies is not proof:
            # change both and seal their new records, but retain its original Assembly.
            forged = copy.deepcopy(result['projection'])
            forged['members'][0]['electrode_group_id'] += '_wrong'
            proj.write_text(json.dumps(forged), encoding='utf-8')
            projection_record = file_record(proj, 'required_evidence')
            artifact.data_records['projection'] = projection_record
            config.write_text(json.dumps({'parameters': dict(parameters, projection=forged)}), encoding='utf-8'); save()
            with self.assertRaisesRegex(ValueError, 'projection differ'):
                require_supported_artifact(artifact)
            proj.write_bytes(original[proj])
            projection_record = file_record(proj, 'required_evidence')
            artifact.data_records['projection'] = projection_record
            mismatched = copy.deepcopy(parameters)
            mismatched['projection']['outer_box_mm']['max'][0] += 1
            config.write_text(json.dumps({'parameters': mismatched}), encoding='utf-8'); save()
            with self.assertRaisesRegex(ValueError, 'projection differ'):
                require_supported_artifact(artifact)
            altered = copy.deepcopy(parameters)
            altered['assembly']['composition_plan']['components']['tof']['component_id'] = 'single_reflection_oa_tof_mass_analyzer'
            config.write_text(json.dumps({'parameters': altered}), encoding='utf-8'); save()
            with self.assertRaisesRegex(ValueError, 'retired composite'):
                require_supported_artifact(artifact)
            altered['assembly']['composition_plan']['components']['tof'].pop('component_id')
            config.write_text(json.dumps({'parameters': altered}), encoding='utf-8'); save()
            with self.assertRaisesRegex(ValueError, 'physical identities'):
                require_supported_artifact(artifact)
