from __future__ import annotations
from tests.components.multi_reflection_tof.test_support.mr_geometry_inputs import geometry_authority

import json
from pathlib import Path
import tempfile
import unittest

from msplatform.adapters.simion import native_corridor_plan
from msplatform.adapters.simion.native_corridor_plan import derive_native_corridor_plan
from msplatform.contracts.native_grid import validate_generation_grid_pitch
from msplatform.adapters.simion.mr_response_bank import (
    NATIVE_RESPONSE_NAMES, RAW_NAME, RECEIPT_NAME, STANDALONE_RESPONSE_NAMES,
    response_bank_filenames,
)
from msplatform.adapters.simion.mr_corridor_geometry import build_native_corridor_gem
from msplatform.inputs.mr_physical_model import read_current_physical_model
from msplatform.contracts.machine_contracts import ModelContractError


PROJECT = Path(__file__).resolve().parents[4] / "src/msplatform/components/multi_reflection_tof"
CONTRACT = PROJECT/'config/mr_physical_model_v2.json'


class NativeCorridorPlanTest(unittest.TestCase):
    def test_current_transport_resources_have_no_retired_locators(self) -> None:
        from msplatform.adapters.simion.resources import native_resource_path
        for name in ("mr_transport.lua", "mr_electrode_voltages.lua"):
            self.assertTrue(native_resource_path(name).is_file())
        for name in ("mrtof_candidate.lua", "candidate_voltage_map.lua"):
            with self.assertRaisesRegex(ValueError, "unsupported SIMION native resource"):
                native_resource_path(name)
            self.assertFalse((PROJECT.parents[3] / "src/msplatform/adapters/simion/resources" / name).exists())

    def test_generation_quantum_checks_new_grids_without_restricting_old_consumers(self):
        from msplatform.assembly.models.mr_static_field import validate_scalar_grid_pitch_mm
        contract = json.loads(CONTRACT.read_text(encoding='utf-8-sig'))
        for pitch in ([.01, .02, .03], [.05, .1, .25]):
            before = pitch.copy()
            self.assertEqual(validate_generation_grid_pitch(contract, pitch), .01)
            self.assertEqual(pitch, before)
        legacy = [.125, .03125, .0625]
        self.assertEqual(validate_scalar_grid_pitch_mm({'pitch_mm': legacy}), legacy)
        for invalid in (.005, .0125, .03125, .0625, .125, 0, -1, True, float('nan'), float('inf')):
            with self.subTest(invalid=invalid), self.assertRaises(ModelContractError):
                validate_generation_grid_pitch(contract, [invalid, .1, .2])
        del contract['simion']['numerical_profiles']['grid_generation']
        with self.assertRaisesRegex(ModelContractError, 'spacing_quantum_mm contract'):
            validate_generation_grid_pitch(contract, [.1] * 3)

    def test_new_corridor_rejects_nonquantized_mesh_and_unaligned_extent(self):
        for mesh, message in (([.125, .2, .2], 'spacing_quantum_mm'), ([.03, .2, .2], 'extent')):
            with self.subTest(mesh=mesh), tempfile.TemporaryDirectory() as directory:
                contract = json.loads(CONTRACT.read_text(encoding='utf-8-sig'))
                contract['simion']['native_corridor']['mesh_mm_per_gu'] = mesh
                path = Path(directory) / 'contract.json'
                path.write_text(json.dumps(contract))
                with self.assertRaisesRegex(ModelContractError, message):
                    derive_native_corridor_plan(read_current_physical_model(path).document, accelerator_geometry_authority=geometry_authority(path))

    def test_native_corridor_is_derived_directly_from_resolved_geometry(self) -> None:
        plan = derive_native_corridor_plan(read_current_physical_model(CONTRACT).document, accelerator_geometry_authority=geometry_authority(CONTRACT))
        self.assertEqual(plan['box_project_mm'], [0.0, -147.0, -330.0, 20.0, 463.0, 330.0])
        self.assertNotIn('source_plan', plan)
        self.assertNotIn('source_boxes', plan)
        self.assertNotIn('comparison_profile', plan)
        self.assertEqual(plan['mirror_axes'], ['x'])
        self.assertEqual(plan['surface_mode'], 'fractional')
        self.assertEqual(plan['grid_shape'], [81, 3051, 3301])
        self.assertEqual(plan['native_family_members'], 10)
        self.assertEqual(plan['response_ids'], list(range(1, 9)))
        self.assertAlmostEqual(plan['family_bytes'] / 1024**3, 60.7803039998, places=6)
        self.assertEqual(plan['parity_bytes'], 0)
        self.assertEqual(plan['staging_worker_bytes'], 0)
        self.assertAlmostEqual(plan['peak_additional_bytes'] / 1024**3, 60.7803039998, places=6)
        source = Path(native_corridor_plan.__file__).read_text(encoding='utf-8-sig')
        self.assertNotIn('analyzer_local_refinement_plan', source)

    def test_mr_cache_cannot_build_an_accelerator(self) -> None:
        source = (PROJECT.parents[3] / 'src/msplatform/adapters/simion/mr_corridor_identity.py').read_text(encoding='utf-8-sig')
        self.assertNotIn('"accelerator"', source)
        self.assertNotIn('standalone_response', source)
        self.assertNotIn('build_accelerator_gem', source)
        self.assertIn('plan["surface_mode"]', source)

    def test_native_response_bank_has_exact_runtime_inventory(self) -> None:
        names = response_bank_filenames()
        self.assertEqual(len(names), 18)
        self.assertEqual(names, (RAW_NAME, *NATIVE_RESPONSE_NAMES, *STANDALONE_RESPONSE_NAMES, RECEIPT_NAME))
        self.assertEqual(names[0], 'mrtof_analyzer_corridor.pa#')
        self.assertEqual(names[1], 'mrtof_analyzer_corridor.pa1')
        self.assertEqual(names[8], 'mrtof_analyzer_corridor.pa8')
        self.assertEqual(names[9], 'mrtof_analyzer_corridor.response1.pa')
        self.assertEqual(names[-1], 'mrtof_analyzer_corridor.standalone_responses.json')
        self.assertNotIn('mrtof_analyzer_corridor.pa0', names)

    def test_corridor_gem_is_emitted_from_resolved_contract(self) -> None:
        text = build_native_corridor_gem(read_current_physical_model(CONTRACT).document, CONTRACT, accelerator_geometry_authority=geometry_authority(CONTRACT))
        self.assertIn('grid_shape=81,3051,3301', text)
        self.assertIn('pa_define(81,3051,3301,planar,x,', text)
        self.assertIn('locate(0,147,330)', text)
        self.assertIn('mesh_mm_per_gu=0.25,0.2,0.2', text)
        self.assertIn('surface=fractional', text)
        self.assertIn('e(16)', text)
        self.assertIn('e(17)', text)
        self.assertIn('Physical IDs 1..20', text)

    def test_native_corridor_rejects_unknown_surface_mode(self) -> None:
        contract = json.loads(CONTRACT.read_text(encoding='utf-8-sig'))
        contract['simion']['native_corridor']['surface_mode'] = 'unknown'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'contract.json'
            path.write_text(json.dumps(contract), encoding='utf-8')
            with self.assertRaisesRegex(ModelContractError, 'surface mode'):
                derive_native_corridor_plan(read_current_physical_model(path).document, accelerator_geometry_authority=geometry_authority(path))

    def test_response_gem_biases_only_requested_physical_electrodes(self) -> None:
        text = build_native_corridor_gem(
            read_current_physical_model(CONTRACT).document, CONTRACT,
            physical_electrode_voltages_v={2: 10_000.0, 7: 10_000.0},
        accelerator_geometry_authority=geometry_authority(CONTRACT))
        self.assertNotIn('e(2)', text)
        self.assertNotIn('e(7)', text)
        self.assertGreaterEqual(text.count('e(10000)'), 2)
        self.assertIn('e(0)', text)

    def test_runtime_gem_writes_local_ids_without_a_full_array_remap(self) -> None:
        plan = derive_native_corridor_plan(read_current_physical_model(CONTRACT).document, accelerator_geometry_authority=geometry_authority(CONTRACT))
        mapping = {int(key): int(value) for key, value in plan['physical_to_local_electrode_id'].items()}
        text = build_native_corridor_gem(
            read_current_physical_model(CONTRACT).document, CONTRACT,
            physical_to_local_electrode_id=mapping,
        accelerator_geometry_authority=geometry_authority(CONTRACT))
        for identifier in range(1, 9):
            self.assertIn(f'e({identifier})', text)
        self.assertNotIn('e(20)', text)

    def test_candidate_consumes_role_sidecar_and_adjusts_native_corridor(self) -> None:
        source = (PROJECT.parents[3] / 'src/msplatform/adapters/simion/resources/mr_transport.lua').read_text(encoding='utf-8-sig')
        self.assertIn("program_path:gsub('%.lua$', '.priority.lua')", source)
        self.assertIn("native_corridor_instances[expected_role] = index", source)
        self.assertIn('for index,role in ipairs(expected_roles) do', source)
        self.assertIn('assert(instance == index,', source)
        self.assertNotIn('local role_patterns = {', source)
        self.assertNotIn('iob_input_analyzer%.pa$', source)
        self.assertNotIn('iob_input_accelerator%.pa$', source)
        self.assertNotIn('iob_input_detector%.pa$', source)
        self.assertIn("adjustable V_mirror_B = mirror_voltages[2]", source)
        self.assertIn("adjustable V_mirror_E = mirror_voltages[5]", source)
        self.assertIn("simion.wb.instances[role_instance('native_corridor')].pa", source)
        self.assertIn('local requested = voltage_map.corridor_voltages(values.analyser,native_corridor_voltage_groups)', source)
        self.assertIn(".pa:fast_adjust(requested)", source)
        self.assertIn('local accelerator_instance = accelerator_instance_number()', source)
        self.assertIn('local maximum_instance = maximum_instance_number()', source)
        self.assertNotIn('local accelerator_instance = local_refinement.enabled and 7 or 2', source)

    def test_corridor_controller_and_verifier_require_exact_full_inventory(self) -> None:
        creator = (PROJECT.parents[3] / 'src/msplatform/adapters/simion/resources/assemble_native_fast_adjust_family.lua').read_text(encoding='utf-8-sig')
        self.assertIn("assert(not seen[identifier], 'controller adjustable inventory contains duplicates')", creator)
        self.assertIn("assert(seen[identifier], 'controller is missing adjustable electrode ' .. identifier)", creator)
        verifier = (PROJECT.parents[3] / 'src/msplatform/adapters/simion/resources' / 'verify_native_corridor_family.lua').read_text(encoding='utf-8-sig')
        self.assertIn('local function complete_values()', verifier)
        self.assertIn('local native_reference_voltage = 10000', verifier)
        self.assertIn('response:potentials_minmax()', verifier)
        self.assertIn('is not a canonical 10000 V native basis', verifier)
        self.assertIn('combination[id] * responses[id][index] / native_reference_voltage', verifier)
        self.assertIn('linear-combination mismatch', verifier)
        self.assertIn('reopen_combination[id] * responses[id][index] / native_reference_voltage', verifier)
        self.assertIn('Fast Adjust reopen mismatch', verifier)
        self.assertEqual(verifier.count(':fast_adjust(values)'), 2)

    def test_end_to_end_runner_produces_each_full_response_from_coarse_basis(self) -> None:
        source = (PROJECT.parents[3] / 'src/msplatform/applications/resources' / 'run_native_corridor_qualification.ps1').read_text(encoding='utf-8-sig')
        self.assertIn("'-m','msplatform.applications.pa_family_worker'", source)
        self.assertNotIn('msplatform.backends.simion.pa_family_cache', source)
        self.assertIn("--action','store-probe'", source)
        self.assertIn("'--action','store-advance'", source)
        self.assertNotIn("'--action','advance-transaction'", source)
        self.assertIn('$buildDirectory=[IO.Path]::GetFullPath([string]$State.build_directory)', source)
        self.assertIn('$scratchDirectory=[IO.Path]::GetFullPath([string]$State.scratch_directory)', source)
        self.assertIn('$missing=@($State.missing_files', source)
        self.assertLess(source.index("--action','store-probe'"), source.rindex('Invoke-NativeCorridorTransactionLoop'))
        self.assertIn('build_dirichlet_patch_basis.lua', source)
        self.assertIn("'--active-physical-ids',$sourceActive,'--basis-voltage-v','10000'", source)
        self.assertIn("Join-Path $simionResources 'run_gem2pa.ps1'", source)
        self.assertIn("$scratchMember $basis ($coarseOriginValues-join',') ($corridorOriginValues-join',')", source)
        self.assertNotIn("($corridorOriginValues-join',') '10000'", source)
        self.assertIn('response_recipes', source)
        self.assertIn('[int64]$remainingPeakBytes=0', source)
        self.assertIn('$remainingPeakBytes=[int64]$plan.peak_additional_bytes', source)
        self.assertNotIn('$plan.peak_additional_bytes+2*$memberEstimate', source)
        self.assertIn("-Stage dirichlet_response_refine", source)
        self.assertNotIn('Assert-HostResourceHeavyStage', source)
        self.assertIn('[Parameter(Mandatory)][string]$StoreRoot', source)
        self.assertIn('if(-not$PackagePath){', source)
        self.assertNotIn('Update-ArtifactWorkflowCapacitySession', source)
        self.assertNotIn('Exit-ArtifactWorkflowCapacitySession', source)
        self.assertNotIn('CapacityBaselineReceipt', source)
        self.assertNotIn('CapacityProtectionLeaseId', source)
        self.assertNotIn('create-protection-lease', source)
        self.assertNotIn('renew-protection-lease', source)
        self.assertIn('$sourcePaths=@($record[0].scratch_basis_names', source)
        self.assertIn("function Ensure-CoarsePhysicalBasis", source)
        self.assertNotIn("& $simion --nogui --noprompt lua (Join-Path $simionResources 'build_component_basis.lua')", source)
        self.assertIn("$CoarseBasisDirectory", source)
        self.assertNotIn("source_basis_paths", source)
        self.assertIn('$buildAlias=New-RunExecutionAlias -TargetDirectory $buildDirectory', source)
        self.assertIn('$scratchAlias=New-RunExecutionAlias -TargetDirectory $scratchDirectory', source)
        self.assertIn('Remove-RunExecutionAlias -ExecutionAlias', source)
        self.assertNotIn('Remove-Item -LiteralPath $buildDirectory', source)
        self.assertNotIn('Remove-Item -LiteralPath $destination', source)
        self.assertIn('}finally{', source)
        self.assertNotIn('prepared_staging_directory', source)
        self.assertNotIn('Invoke-ArtifactCapacityGate', source)
        self.assertNotIn('RequiredHeadroomBytes', source)
        self.assertNotIn('MaximumNewArtifactBytes', source)
        self.assertIn("'msplatform.applications.mr_corridor_preparation','geometry'", source)
        self.assertNotIn('msplatform.backends.simion.native_corridor_geometry', source)
        self.assertEqual(source.count("'--frozen-input-manifest',$freezeManifestPath"), 3)
        self.assertIn("'--physical-to-local-map',$mapping", source)
        self.assertNotIn('remap_pa_electrode_ids.lua', source)
        self.assertNotIn('[Parameter(Mandatory)][string]$RawGeometryPath', source)
        self.assertNotIn('[string[]]$ResponsePaths', source)


if __name__ == '__main__':
    unittest.main()
