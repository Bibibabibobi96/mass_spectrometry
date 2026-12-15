"""Real wheel/sdist delivery acceptance, with offline build and consumption."""

from __future__ import annotations

import copy
from concurrent.futures import ThreadPoolExecutor
import json
import hashlib
import os
from pathlib import Path
from contextlib import contextmanager
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
import unittest
import zipfile

from tests.assembly.test_assembly_identity_v5 import current_fixture
from tests.particle_release.test_cylinder import halton_spec
from tests.components.ion_processor.test_support.exporters_witness import decode_ip_exporters_witness


REPO_ROOT = Path(__file__).resolve().parents[2]


def _source_digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _checkout_state(root):
    def git(*args):
        return subprocess.check_output(['git', *args], cwd=root, timeout=30)

    return (git('rev-parse', 'HEAD'), git('status', '--porcelain=v1', '-z', '--untracked-files=all'),
            git('diff', '--cached', '--binary'))


def _verify_source_snapshot(test, checkout, snapshot, checkout_before, inventory):
    test.assertEqual(_checkout_state(checkout), checkout_before)
    for name, digest in inventory.items():
        test.assertEqual(_source_digest(snapshot / name), digest, name)
        test.assertEqual(_source_digest(checkout / name), digest, name)


def _rf_convergence_witness_authority(relative):
    """Resolve frozen witness inputs separately from current production authors."""
    frozen = {
        'variants/quadrupole/config/resolved_design_official.json': 'rf_convergence_old_resolved_design_official.json',
        'config/modes/quadrupole_transport_interface_readiness.json': 'rf_convergence_old_interface_mode.json',
        'variants/quadrupole/config/comsol_solver_numerics.json': 'rf_convergence_old_comsol_solver_numerics.json',
        'variants/quadrupole/config/simion_solver_numerics.json': 'rf_convergence_old_simion_solver_numerics.json',
    }
    if relative in frozen:
        return REPO_ROOT / 'tests/components/rf_multipole_ion_optics/fixtures' / frozen[relative]
    return REPO_ROOT / 'src/msplatform/components/rf_multipole' / relative


def _publish_ci_installed_failure(root, directory, error):
    """Project allowlisted structured diagnostics; never publish the retained tree."""
    import stat

    scope = 'ordinary'
    states = ('success', 'failed', 'running', 'completed', 'not_completed', 'unpublished', 'published')
    status_fields = ('status', 'execution_status', 'publication_status')
    bool_fields = ('writers_confirmed', 'module_invoked')
    # 66 fixed filenames at most, at most 1 MiB read per file. Never read test
    # input, output logs, raw stdout/stderr, solver files, build trees, or wheels.
    names = []
    for arm in (0, 1):
        for case in ('positive', 'changed', 'missing'):
            failure = f'rf-l1-writer-failure-{arm}-{case}'
            names.extend(f'{failure}/{name}' for name in (
                'workflow_result.json', 'result_failure_context.json', 'result_prepare_execution.json',
                'result_simulation_execution.json', 'result_analysis_execution.json'))
        for case in ('basic', 'resume', 'single_candidate', 'fixed_length', 'slope', 'missing-resource'):
            mode = 'resource-' if case == 'missing-resource' else ''
            names.extend(f'tof-workflow-cases/tof-workflow-{mode}{arm}/{case}/results/{name}' for name in (
                'execution_completion.json', 'scientific_completion.json', 'scientific_environment.json'))
    rows = []
    for name in names:
        try:
            # Refuse symlinks and Windows reparse points, including junctions,
            # at every level beneath the runner-owned workspace.
            parts = name.split('/')
            members = [directory.joinpath(*parts[:index]) for index in range(len(parts) + 1)]
            if any(stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400
                   for info in (member.lstat() for member in members)):
                continue
            path = members[-1]
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode):
                continue
            if info.st_size > 1024 * 1024:
                rows.append(dict(member=name, disposition='oversize'))
                continue
            with path.open('rb') as stream:
                payload = stream.read(1024 * 1024 + 1)
        except OSError:
            continue
        if len(payload) > 1024 * 1024:
            rows.append(dict(member=name, disposition='oversize'))
            continue
        fields = {}
        try:
            document = json.loads(payload)
        except (ValueError, RecursionError):
            document = None
        if isinstance(document, dict):
            fields.update((key, document[key]) for key in status_fields if document.get(key) in states)
            fields.update((key, document[key]) for key in bool_fields if type(document.get(key)) is bool)
            code = document.get('exit_code')
            if type(code) is int and -(2**31) <= code < 2**32:
                fields['exit_code'] = code
        rows.append(dict(member=name, bytes=len(payload), sha256=hashlib.sha256(payload).hexdigest(),
                         valid_object=isinstance(document, dict), **fields))
    failure = ('timeout' if isinstance(error, subprocess.TimeoutExpired) else
               'assertion' if isinstance(error, AssertionError) else 'other')
    report = json.dumps(dict(schema_version=1, role='installed_scientific_failure', scope=scope,
                             failure=failure, files=rows), separators=(',', ':')) + '\n'
    if len(report) > 32 * 1024:
        raise ValueError('Installed diagnostic report exceeds its fixed byte budget')
    with (root / f'installed_scientific_{scope}_failure.json').open('x', encoding='ascii', newline='\n') as stream:
        stream.write(report)


@contextmanager
def retained_installed_workspace():
    """Keep the complete installed tree after any incomplete acceptance."""
    failure_root = os.environ.get('MASS_SPECTROMETRY_INSTALLED_CORE_CI_FAILURE_ROOT')
    root = Path(failure_root).resolve(strict=True) if failure_root else None
    directory = Path(tempfile.mkdtemp(prefix='installed-scientific-core-', dir=root)).resolve()
    try:
        yield directory
    except BaseException as error:
        if root is not None:
            try:
                _publish_ci_installed_failure(root, directory / 'ci-diagnostics', error)
            except Exception:
                print('INSTALLED_CI_DIAGNOSTICS_UNAVAILABLE', flush=True)
        print('RETAINED_INSTALLED_WORKSPACE=' + str(directory), flush=True)
        raise
    else:
        shutil.rmtree(directory)

RETIRED_PACKAGE_PATHS = (
    'msplatform/adapters/comsol/matlab/interface_readiness/run_nocollision_candidate.m',
    'msplatform/components/multi_reflection_tof/candidate_voltage.py',
    'msplatform/adapters/simion/native_source_guard.py',
    'msplatform/backends/',
    'msplatform/recipes/',
    'msplatform/workflows/',
    'msplatform/exporters/',
    'msplatform/execution/mr_workpoint_control.py',
    'msplatform/execution/_rf_mass_filter_evaluation_worker.py',
    'msplatform/execution/_rf_mass_filter_l1_worker.py',
    'msplatform/execution/_rf_mass_scan_source_worker.py',
    'msplatform/execution/_rf_simion_mass_filter_evaluation_worker.py',
    'msplatform/workflows/oa_candidate/',
    'msplatform/workflows/oa_tof_design/run_theory.py',
    'msplatform/workflows/oa_tof_design/three_zone_theory_experiment.py',
    'msplatform/workflows/oa_tof_design/three_zone_theory_numeric_execution.py',
    'msplatform/workflows/oa_tof_design/source_comparison.py',
    'msplatform/workflows/oa_tof_design/source_experiment.py',
    'msplatform/workflows/oa_tof_design/single_reflection_analysis.py',
    'msplatform/workflows/oa_tof_design/science_paths.py',
    'msplatform/workflows/oa_tof_design/design_inputs.py',
    'msplatform/workflows/oa_tof_design/particle_source.py',
    'msplatform/workflows/oa_tof_design/analyze_accelerator_grid_phase.py',
    'msplatform/workflows/oa_tof_design/analyze_accelerator_transverse_field_uniformity.py',
    'msplatform/workflows/oa_tof_design/ideal_acceptance_300mm_simion_candidate.py',
    'msplatform/workflows/oa_tof_design/three_zone_t5_simion_candidate.py',
    'msplatform/workflows/historical_oa_focus_receipt.py',
    'msplatform/workflows/oa_focus_mr_runtime_receipt.py',
    'msplatform/components/single_reflection_oa_tof/config/candidate_consumers.json',
    'msplatform/adapters/comsol/matlab/oatof_validate_candidate_solution.m',
    'msplatform/adapters/comsol/matlab/candidate_field.m',
    'msplatform/components/single_reflection_oa_tof/three_zone_ideal_theory.py',
    'msplatform/components/single_reflection_oa_tof/three_zone_ideal_root_solver.py',
    'msplatform/components/single_reflection_oa_tof/ideal_acceptance_density.py',
    'msplatform/components/single_reflection_oa_tof/ideal_acceptance_design.py',
    'msplatform/components/single_reflection_oa_tof/ideal_acceptance_experiment.py',
    'msplatform/components/single_reflection_oa_tof/ideal_acceptance_linear_design.py',
    'msplatform/components/single_reflection_oa_tof/ideal_acceptance_theory.py',
    'msplatform/components/single_reflection_oa_tof/ideal_source_comparison.py',
    'msplatform/components/single_reflection_oa_tof/ideal_source_working_points.py',
    'msplatform/components/single_reflection_oa_tof/ideal_source_experiment.py',
)

# This runs with -I in a clean installed environment, without repository imports.
# The identical source is copied into each isolated consumer workspace.
INSTALLED_PROBE_PATH = REPO_ROOT / 'tests/contracts/fixtures/installed_scientific_probe.py'


class InstalledScientificCoreTests(unittest.TestCase):
    def test_rf_convergence_witness_authenticates_frozen_mode_without_replacing_current_author(self):
        witness = json.loads((REPO_ROOT / 'tests/components/rf_multipole_ion_optics/fixtures/rf_convergence_old_witness.json').read_bytes())
        for relative, expected in witness['authorities'].items():
            with self.subTest(authority=relative):
                self.assertEqual(hashlib.sha256(_rf_convergence_witness_authority(relative).read_bytes()).hexdigest().lower(), expected.lower())
        relative = 'config/modes/quadrupole_transport_interface_readiness.json'
        historical = json.loads(_rf_convergence_witness_authority(relative).read_bytes())
        current = json.loads((REPO_ROOT / 'src/msplatform/components/rf_multipole' / relative).read_bytes())
        self.assertEqual((historical['schema_version'], current['schema_version']), (1, 2))
        self.assertEqual(historical['candidate_acceptance_targets'], current['interface_acceptance_targets'])
        self.assertEqual(historical['physics'], current['physics'])
        self.assertEqual(historical['operating_point_policy'], current['operating_point_policy'])

    def tof_workflow_probe_fixture(self, root: Path) -> dict:
        """Explicit original scientific inputs and test-only deployment; no new oracle."""
        project = REPO_ROOT / "src/msplatform/components/single_reflection_oa_tof"
        experiments = project / "config/experiments"
        reference = json.loads((experiments / "ideal_source_comparison.json").read_text(encoding="utf-8"))
        basic = json.loads(json.dumps(reference))
        basic["sampling"] = dict(particle_count=100, replicate_count=1)
        basic["residual_scan"]["residual_sigma_m_per_s"] = [0.0, 100.0]
        basic["width_scan"].update(full_widths_mm=[1.0, 2.2], residual_sigma_m_per_s=[0.0])
        theory = json.loads((experiments / "ideal_acceptance_theory.json").read_text(encoding="utf-8"))
        theory["design"].update(field1_v_per_mm=[250 / 3.25],
            center_to_grid1_mm=[3.25 - 1.498375640839315],
            grid2_voltage_fraction=[0.868348002459428],
            reflectron_stage1_energy_fraction=[1701.7426470174573 / 2000], selected_per_width=1)
        theory["full_widths_mm"] = [2.8]
        theory["numerics"].update(position_order=8, residual_order=4,
            population_orders=[[8, 8], [16, 16]], population_resolution_relative_tolerance=0.9)
        theory["sampling"] = dict(particle_count=100, replicate_count=1)
        fixed = json.loads((experiments / "ideal_acceptance_fixed_length.json").read_text(encoding="utf-8"))
        fixed["design"].update(field1_v_per_mm=[250 / 3.25], center_to_grid1_mm=[2.5],
            grid2_voltage_fraction=[0.975], reflectron_stage1_energy_fraction=[value / 2000 for value in range(1800, 1901, 5)])
        fixed["full_widths_mm"] = [3.0]
        fixed["numerics"].update(position_order=8, residual_order=4,
            population_orders=[[8, 201], [16, 401]], population_resolution_relative_tolerance=0.9)
        fixed["sampling"] = dict(particle_count=100, replicate_count=1)
        slope = json.loads((experiments / "ideal_source_affine_slope_scan.json").read_text(encoding="utf-8"))
        slope["sampling"] = dict(particle_count=100, replicate_count=1)
        # SOFTWARE scalar fixture, identical to the real managed-slope test;
        # no historical population, external artifacts or measured receipt claim.
        receipt = json.dumps({"role": "test_owned_scalar_reference", "source_state": {
            "ols_slope_vz_m_per_s_per_mm": slope["historical_slope_receipt"]["slope_m_per_s_per_mm"]}}).encode("utf-8")
        slope["historical_slope_receipt"]["sha256"] = hashlib.sha256(receipt).hexdigest().upper()
        host_policy = (REPO_ROOT / "src/msplatform/execution/resources/host_resource_policy.json").read_bytes()
        sources = {}
        for name in ("msplatform.applications.oa_ideal_source", "msplatform.applications.oa_ideal_case",
                     "msplatform.applications.oa_ideal_worker", "msplatform.applications.oa_ideal_replay",
                     "msplatform.inputs.oa_ideal_source_experiment", "msplatform.applications.oa_ideal_acceptance",
                     "msplatform.applications.oa_ideal_slope", "msplatform.visualization.oa_ideal_source",
                     "msplatform.results.oa_ideal_source"):
            source = (REPO_ROOT / "src").joinpath(*name.split('.')).with_suffix('.py')
            raw = source.read_bytes()
            sources[name] = dict(bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
        return dict(reference=reference, configs=dict(basic=basic, single_candidate=theory, fixed_length=fixed, slope=slope),
            analysis_hex=(project / "config/analysis_contract.json").read_bytes().hex(),
            receipt_hex=receipt.hex(), receipt_sha256=slope["historical_slope_receipt"]["sha256"].upper(), sources=sources,
            host_policy_hex=host_policy.hex(), host_policy_sha256=hashlib.sha256(host_policy).hexdigest(),
            host_state_path=os.environ.get("MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH", str(root / "tof-workflow-host.sqlite3")), powershell=shutil.which("pwsh"))

    @staticmethod
    def tof_acceptance_kernels_probe_fixture():
        """Original explicit fixture inputs; portable assertions keep original budgets."""
        tof_acceptance_input=json.loads('{"spec":{"mass_to_charge_th":100.0,"center_x_mm":1.498375640839315,"center_velocity_m_per_s":-2.9323518410018137,"velocity_slope_m_per_s_per_mm":228.80604377795845,"velocity_quadratic_m_per_s_per_mm2":0.0},"outer":{"zone1_length_mm":3.25,"downstream_length_mm":17.0,"split_fraction":0.3,"zone1_voltage_drop_v":250.0,"nominal_energy_per_charge_v":2000.0},"mirror":{"stage1_length_mm":120.0,"stage2_length_mm":96.1563,"upstream_drift_mm":600.0,"downstream_drift_mm":600.0},"inner":{"stage1_voltage_drop_v":1701.7426470174573,"stage2_field_v_per_mm":9.880402594970798,"eta":-1.0391326394747527},"focus_drift_mm":42.742615461548496,"quadrature":{"full_width_mm":2.8,"residual_sigma_m_per_s":10.0,"position_order":12,"residual_order":8},"density_settings":{"full_width_mm":2.8,"residual_sigma_m_per_s":10.0,"grid_points":2001,"position_order":64,"envelope_sigma":6.0,"root_iterations":48,"residual_tolerance_m_per_s":1e-07,"monotonicity_subdivisions":32},"linear_controls":{"field1_v_per_mm":76.92307692307692,"center_to_grid1_mm":1.751624359160685,"grid2_voltage_fraction":0.868348002459428,"reflectron_stage1_voltage_v":1701.7426470174573,"nominal_energy_per_charge_v":2000.0,"focus_drift_mm":42.742615461548496,"characteristic_half_width_mm":1.4,"condition_limit":1000000000000.0,"coefficient_tolerance_ns":1e-06},"moments_controls":{"full_width_mm":2.2,"residual_sigma_m_per_s":10.0,"position_order":24,"residual_order":12},"zero_controls":{"full_width_mm":1.0,"residual_sigma_m_per_s":0.0,"position_order":8,"residual_order":4},"midpoint_controls":{"full_width_mm":2.0,"residual_sigma_m_per_s":10.0,"position_order":4,"residual_order":6},"envelope_sigma":6.0,"acceptance_threshold":25000.0}')
        tof_acceptance_input['sources']={}
        for tof_acceptance_name in ('ideal_acceptance_design','ideal_acceptance_density',
                                    'ideal_acceptance_linear_design','ideal_acceptance_experiment'):
            tof_acceptance_source=REPO_ROOT/'src/msplatform/assembly/models/oa_tof'/(tof_acceptance_name+'.py')
            tof_acceptance_body=tof_acceptance_source.read_bytes()
            tof_acceptance_input['sources'][tof_acceptance_name]=dict(bytes=len(tof_acceptance_body),sha256=hashlib.sha256(tof_acceptance_body).hexdigest())
        return tof_acceptance_input

    @staticmethod
    def operating_pa_probe_fixture():
        """Serialize the retained original path-free schema2 identity/key oracle."""
        pa_oracle=json.loads('{"expected_identity":{"schema_version":2,"role":"simion_standalone_operating_pa_group","members":[{"output_name":"field_v.pa","base_pa":{"bytes":8,"sha256":"93BFCC184130DE6DCC8480D17A473BCFE3042546D5BE50B0B8EEB71A3F94DBA7"},"responses":[{"coordinate":"whole_point_A_correction_scale","content":{"bytes":8,"sha256":"93BFCC184130DE6DCC8480D17A473BCFE3042546D5BE50B0B8EEB71A3F94DBA7"},"basis_normalization_v":1.0,"applied_voltage_delta_v":-2.5},{"coordinate":"whole_point_B_scale","content":{"bytes":8,"sha256":"93BFCC184130DE6DCC8480D17A473BCFE3042546D5BE50B0B8EEB71A3F94DBA7"},"basis_normalization_v":1.0,"applied_voltage_delta_v":0.5},{"coordinate":"whole_point_C_scale","content":{"bytes":8,"sha256":"93BFCC184130DE6DCC8480D17A473BCFE3042546D5BE50B0B8EEB71A3F94DBA7"},"basis_normalization_v":1.0,"applied_voltage_delta_v":2.0}],"target_voltage_vector_v":[0.0,0.0,0.0,0.0,0.0,0.0,0.0,0.0,0.0,0.0,-26.95,-26.95,54.2,54.2,0.0,190.0,-190.0,0.0,0.0,0.0]},{"output_name":"window-001_v.pa","base_pa":{"bytes":8,"sha256":"93BFCC184130DE6DCC8480D17A473BCFE3042546D5BE50B0B8EEB71A3F94DBA7"},"responses":[{"coordinate":"whole_point_A_correction_scale","content":{"bytes":8,"sha256":"93BFCC184130DE6DCC8480D17A473BCFE3042546D5BE50B0B8EEB71A3F94DBA7"},"basis_normalization_v":1.0,"applied_voltage_delta_v":-2.5},{"coordinate":"whole_point_B_scale","content":{"bytes":8,"sha256":"93BFCC184130DE6DCC8480D17A473BCFE3042546D5BE50B0B8EEB71A3F94DBA7"},"basis_normalization_v":1.0,"applied_voltage_delta_v":0.5},{"coordinate":"whole_point_C_scale","content":{"bytes":8,"sha256":"93BFCC184130DE6DCC8480D17A473BCFE3042546D5BE50B0B8EEB71A3F94DBA7"},"basis_normalization_v":1.0,"applied_voltage_delta_v":2.0}],"target_voltage_vector_v":[0.0,0.0,0.0,0.0,0.0,0.0,0.0,0.0,0.0,0.0,-26.95,-26.95,54.2,54.2,0.0,190.0,-190.0,0.0,0.0,0.0]}],"synthesis":{"algorithm_id":"standalone_linear_response_composition","algorithm_format_version":2,"implementation_sha256":"7EB04DF1A3A0F24023AAB9392D59C1F6BDC5B897D6FD73F3AE1D42E478300D00","pa_format_version":2020}},"expected_cache_key":"C0038832AB032E3A27C580CFD10FFFDC125CC1B8A09A336853D93BB870F6B792","payload_hex":"7363616c61722d56","composer_bytes":5579,"composer_sha256":"7eb04df1a3a0f24023aab9392d59c1f6bdc5b897d6fd73f3ae1d42e478300d00"}')
        pa_module=REPO_ROOT/'src/msplatform/adapters/simion/pa_identity.py'
        pa_module_bytes=pa_module.read_bytes()
        pa_composer=REPO_ROOT/'src/msplatform/adapters/simion/resources/compose_standalone_pa.lua'
        pa_composer_bytes=pa_composer.read_bytes()
        assert len(pa_composer_bytes)==pa_oracle['composer_bytes']
        assert hashlib.sha256(pa_composer_bytes).hexdigest()==pa_oracle['composer_sha256']
        pa_oracle['composer_hex']=pa_composer_bytes.hex()
        pa_oracle['module_source']=dict(bytes=len(pa_module_bytes),sha256=hashlib.sha256(pa_module_bytes).hexdigest())
        return pa_oracle

    @staticmethod
    def stripe_probe_fixture():
        """Serialize explicit original Stripe cases; clients never read author inputs."""
        import copy
        from msplatform.inputs.mr_physical_model import read_current_physical_model
        from tests.components.multi_reflection_tof.test_support.mr_geometry_inputs import pure_geometry_inputs
        stripe_contract=read_current_physical_model(
            REPO_ROOT/'src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json'
        ).document
        stripe_converging=copy.deepcopy(stripe_contract)
        stripe_converging['mirror']['convergence_transform']={'angle_deg':.025688744787259285,'pivot_y_mm':0.}
        stripe_converging['downstream_fixed_grid_workpoint_profile']['active_stripe_axes']=['stripe_1_voltage_v']
        stripe_converging['prism_transport']['handoff_target']={
            'mode':'converging_clean_phase_energy','axial_energy_per_charge_v':4371.97610111757,
            'mirror_axial_width_w_mm':590.519039985,'slow_energy_reference_per_charge_v':5.374387143093758,
            'total_energy_reference_per_charge_v':4377.32967207278,'clean_reference_slow_energy_per_charge_v':5.169057530804604}
        stripe_converging['downstream_fixed_grid_workpoint_profile']['automatic_iteration']['acceptance_tolerances']['P1_P2_P2_shield_low_field_angle_degrees']=.01
        stripe_responses=[dict(contract=copy.deepcopy(stripe_case),pure_geometry_inputs=pure_geometry_inputs(stripe_case),
                               axial_energy_per_charge_v=stripe_energy)
                          for stripe_case,stripe_energy in ((stripe_contract,None),(stripe_contract,4050.),(stripe_converging,None))]
        stripe_sources={}
        for stripe_name,stripe_relative in (
            ('dual_stripe_l0','components/multi_reflection_tof/dual_stripe_l0.py'),
            ('mr_native_dual_stripe','applications/mr_native_dual_stripe.py')):
            stripe_content=(REPO_ROOT/'src/msplatform'/stripe_relative).read_bytes()
            stripe_sources[stripe_name]=dict(bytes=len(stripe_content),sha256=hashlib.sha256(stripe_content).hexdigest())
        return dict(sources=stripe_sources,responses=stripe_responses,
                    response_metadata={'model': 'dual_stripe_nominal_response_l0',
 'geometry_status': 'positive B-spline-evaluated widths; central-ground opening and '
                    'three-dimensional clearance remain gated',
 'not_evaluated': ['target_psi_g_fit',
                   'voltage_inverse_solution',
                   'mirror_period',
                   'return_time',
                   'oscillation_count',
                   'time_platform'],
 'keys': ['model',
          'energy_per_charge_v',
          'biases_v',
          'h_factors',
          'response_matrix',
          'response_matrix_determinant',
          'response_matrix_condition_number_2',
          'physical_width_bounds_mm',
          'theory_cad_component_mapping',
          'geometry_status',
          'not_evaluated']},
                    shape_numerics=dict(initial_ratio_half_width=.004,search_expansion_factor=1.5,
                        maximum_search_expansions=12,root_absolute_tolerance=1e-11,
                        root_relative_tolerance=1e-11,maximum_root_iterations=80),
                    narrow_target=dict(contract=stripe_converging,
                        resolved=dict(mirror_convergence_transform=dict(angle_deg=.025688744787259285),
                                      metadata=dict(ion_foil_slot_bridge_from_min_y_mm=2.,ion_foil_slot_bridge_from_max_y_mm=5.)),
                        expected_target_keys=['mode', 'axial_energy_per_charge_v', 'mirror_axial_width_w_mm', 'slow_energy_reference_per_charge_v', 'total_energy_reference_per_charge_v', 'clean_reference_slow_energy_per_charge_v', 'angle_tolerance_degrees', 'single_mirror_angle_degrees', 'function_y_zero_project_y_mm', 'width_contract', 'energy_tolerance_per_charge_v', 'clean_y_interval_mm', 'qualification']))

    @staticmethod
    def prism_phase_probe_fixture():
        """Transport explicit original MR reference inputs, never author paths to clients."""
        from msplatform.inputs.mr_physical_model import read_current_physical_model
        from tests.components.multi_reflection_tof.analysis.test_prism_analytic import PrismAnalyticTest as prism_reference
        prism_contract = read_current_physical_model(
            REPO_ROOT/'src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json'
        ).document
        prism_contract['accelerator']['focus_y_anchor']['project_y_mm'] = -45.0
        prism_trace, prism_direction, prism_beta = prism_reference._right_angle_trace()
        assert prism_trace.status == 'transmitted'
        prism_sources = {}
        for prism_name in ('prism_l0', 'prism_analytic', 'drift_phase_contract'):
            prism_root = REPO_ROOT/'src/msplatform/contracts' if prism_name == 'drift_phase_contract' else REPO_ROOT/'src/msplatform/components/multi_reflection_tof'
            prism_content = (prism_root/(prism_name+'.py')).read_bytes()
            prism_sources[prism_name] = dict(bytes=len(prism_content),sha256=hashlib.sha256(prism_content).hexdigest())
        return dict(contract=prism_contract,sources=prism_sources,
                    analytic=dict(triangle=[[0.,0.],[1.,0.],[0.,1.]],
                        direction=list(prism_direction),
                        origin=[.2-prism_direction[0],-prism_direction[1]],
                        energy=4000.,alpha=4.,beta=prism_beta),
                    phases=[dict(nominal=dict(target_drift_period_ratio=prism_ratio,
                        fast_path_symmetry='opposite_mirror_turn__z_reflected_nonoverlapping'))
                        for prism_ratio in (25.5,31.5)])

    @staticmethod
    def scalar_adapter_probe_fixture():
        """Pin an explicit standalone Lua software provider and selected source bytes."""
        scalar_selected = os.environ.get('SIMION_LUA_EXE')
        if not scalar_selected:
            scalar_selected = shutil.which('lua') or shutil.which('lua5.1')
        if not scalar_selected:
            raise RuntimeError('scalar adapter software preflight requires SIMION_LUA_EXE or PATH lua/lua5.1')
        scalar_executable = Path(scalar_selected).resolve(strict=True)
        if not scalar_executable.is_file():
            raise RuntimeError('selected scalar Lua provider is not a file')
        scalar_provider_bytes = scalar_executable.read_bytes()
        scalar_version = subprocess.run([str(scalar_executable), '-v'], cwd=REPO_ROOT,
                                        capture_output=True, text=True, encoding='utf-8',
                                        errors='replace', timeout=10, check=True)
        scalar_provider_record = dict(path=str(scalar_executable), exists=True,
                                      bytes=len(scalar_provider_bytes),
                                      sha256=hashlib.sha256(scalar_provider_bytes).hexdigest())
        scalar_source_records = {}
        for scalar_relative in ('applications/static_field_binding.py', 'adapters/simion/scalar_binding_transport.py',
                                'adapters/simion/resources.py',
                                'adapters/simion/resources/scalar_field_adapter.lua'):
            scalar_source_bytes = (REPO_ROOT/'src/msplatform'/scalar_relative).read_bytes()
            scalar_source_records[scalar_relative] = dict(bytes=len(scalar_source_bytes),
                sha256=hashlib.sha256(scalar_source_bytes).hexdigest())
        return dict(executable=scalar_provider_record,
                    version_stdout=scalar_version.stdout, version_stderr=scalar_version.stderr,
                    sources=scalar_source_records)

    def run_command(self, arguments: list[str], *, cwd: Path, environment: dict[str, str],
                    timeout: int = 120) -> str:
        started = time.perf_counter()
        try:
            result = subprocess.run(arguments, cwd=cwd, env=environment, capture_output=True,
                                    timeout=timeout, check=False)
        except subprocess.TimeoutExpired as error:
            for name, payload in (("stdout", error.stdout), ("stderr", error.stderr)):
                if payload:
                    text = payload.decode('utf-8', errors='backslashreplace') if isinstance(payload, bytes) else payload
                    print(f'INSTALLED_CORE_TIMEOUT_{name.upper()}={text}', flush=True)
            raise
        stdout = result.stdout.decode('utf-8', errors='backslashreplace')
        stderr = result.stderr.decode('utf-8', errors='backslashreplace')
        self.assertEqual(result.returncode, 0, stdout + stderr)
        print(f'INSTALLED_CORE_COMMAND_SECONDS={time.perf_counter() - started:.3f} COMMAND={arguments[:3]}')
        return stdout

    def test_retired_owner_lookup_distinguishes_absent_parent_from_live_dependency_failure(self) -> None:
        import runpy
        from types import SimpleNamespace
        from unittest.mock import Mock
        helpers = runpy.run_path(str(REPO_ROOT / 'tests/contracts/fixtures/installed_scientific_helpers_probe.py'))
        resolve = helpers['installed_find_spec']
        finder = Mock()
        resolve.__globals__['importlib'] = SimpleNamespace(util=SimpleNamespace(find_spec=finder))
        finder.side_effect = ModuleNotFoundError('absent parent', name='msplatform.backends')
        self.assertIsNone(resolve('msplatform.backends.simion.native_io'))
        finder.side_effect = ModuleNotFoundError('missing current dependency', name='scipy')
        with self.assertRaises(ModuleNotFoundError):
            resolve('msplatform.adapters.simion.native_io')
        finder.side_effect = None
        marker = object()
        finder.return_value = marker
        self.assertIs(resolve('msplatform.adapters.simion.native_io'), marker)

    def test_archive_rejects_retired_roots_resources_and_named_oa_entries(self) -> None:
        for prefix in ('', 'distribution/src/'):
            for retired in RETIRED_PACKAGE_PATHS:
                member = retired + 'unexpected.py' if retired.endswith('/') else retired
                with self.subTest(member=prefix+member), self.assertRaises(AssertionError):
                    self.assert_distribution_member(prefix+member)
            for near in ('backends_v2/native.py', 'recipes.py', 'recipes_archive/data.json'):
                with self.subTest(near=near), self.assertRaises(AssertionError):
                    self.assert_distribution_member(prefix+'msplatform/'+near)
        self.assert_distribution_member('msplatform/applications/historical_oa_focus_receipt.py')
        self.assert_distribution_member('distribution/src/msplatform/assembly/models/oa_tof/ideal_time_of_flight.py')

    def current_provider_layout_fixtures(self, root: Path) -> tuple[dict, dict]:
        from msplatform.components.rf_multipole.design_request_files import compile_design_request
        from msplatform.components.rf_multipole.assembly_interface import build_assembly_interface
        from tests.components.rf_multipole_ion_optics.domain.test_compile_design_request import design_request
        from msplatform.assembly.resolve_assembly import compile_assembly_layout
        request = design_request('octupole')
        resolved = compile_design_request(request, expected_identity=request['identity'])
        component = build_assembly_interface(resolved, geometry_profile_id=None)
        provider_recipe, _ = current_fixture()
        exit_port = component['ports']['mechanical_exit']
        self.assertEqual(exit_port['outward_normal'], [0., 0., 1.])
        for index, instance in enumerate(provider_recipe['instances']):
            instance['component_id'] = component['component_id']
            instance['transform'].update(from_frame_id=component['local_frame_id'],
                rotation=[[1,0,0],[0,1,0],[0,0,1]] if index == 0 else [[1,0,0],[0,-1,0],[0,0,-1]],
                translation_mm=[0,0,0] if index == 0 else [0,0,2*exit_port['center_mm'][2]+1])
        for endpoint in ('upstream', 'downstream'):
            provider_recipe['connections'][0][endpoint]['port_id'] = 'mechanical_exit'
        provider_components = {key: component for key in ('guide', 'oa')}
        provider_layout = dict(composition=provider_recipe, components=provider_components,
            expected_layout=compile_assembly_layout(provider_recipe, provider_components))
        from msplatform.components.orthogonal_accelerator.assembly_interface import resolve_assembly_interface
        from tests.assembly.orthogonal_accelerator.analysis.test_assembly_interface import two_zone_requirements, TWO_ZONE_PROFILE

        oa_requirements = two_zone_requirements()
        oa_component = resolve_assembly_interface(oa_requirements, geometry_profile_id=TWO_ZONE_PROFILE)
        real_recipe, _ = current_fixture()
        real_components = {'guide': component, 'oa': oa_component}
        exit_z = exit_port['center_mm'][2]
        side = oa_component['ports']['side_entry']['center_mm']
        for key, instance in zip(('guide', 'oa'), real_recipe['instances'], strict=True):
            interface = real_components[key]
            instance['component_id'] = interface['component_id']
            instance['transform'].update(from_frame_id=interface['local_frame_id'],
                rotation=[[1,0,0],[0,0,1],[0,-1,0]] if key == 'guide' else [[1,0,0],[0,1,0],[0,0,1]],
                translation_mm=[0,0,0] if key == 'guide' else [-side[0],exit_z+1-side[1],-side[2]])
        real_recipe['connections'][0]['upstream']['port_id'] = 'mechanical_exit'
        real_recipe['connections'][0]['downstream']['port_id'] = 'side_entry'
        provider_inputs = {}
        for key, document in (('guide', resolved), ('oa', oa_requirements)):
            frozen_input = root / f'{key}-provider-input.json'
            frozen_input.write_text(json.dumps(document), encoding='utf-8')
            provider_inputs[key] = dict(path=frozen_input.name,
                sha256=hashlib.sha256(frozen_input.read_bytes()).hexdigest())
        rf_oa_layout = dict(composition=real_recipe, components=real_components, provider_inputs=provider_inputs,
                            expected_layout=compile_assembly_layout(real_recipe, real_components))
        return provider_layout, rf_oa_layout

    def test_installed_layout_fixture_authors_compile_current_geometry(self) -> None:
        from msplatform.assembly.resolve_assembly import compile_assembly_layout
        with tempfile.TemporaryDirectory() as temporary:
            layouts = self.current_provider_layout_fixtures(Path(temporary))
        base_author, base_components = current_fixture()
        base = compile_assembly_layout(base_author, base_components)
        self.assertEqual(base['connection_checks'][0]['upstream_center_mm'], [0, -68, 32])
        for item, providers in zip(layouts, ({'rf_multipole_ion_optics'},
                                          {'rf_multipole_ion_optics', 'orthogonal_accelerator'}), strict=True):
            with self.subTest(providers=providers):
                plan = item['expected_layout']
                self.assertEqual(plan['schema_version'], 9)
                self.assertEqual(plan['connection_checks'][0]['gap_mm'], 1.0)
                self.assertEqual({component['component_id'] for component in item['components'].values()}, providers)
                self.assertTrue(all(component['schema_version'] == 5 for component in item['components'].values()))

    def test_installed_sections_resolve_shared_imports(self) -> None:
        """Check the ordinary installed probe source without building a wheel."""
        result = subprocess.run(
            [sys.executable, '-m', 'ruff', 'check', '--isolated', '--select', 'F821',
             str(INSTALLED_PROBE_PATH)],
            cwd=REPO_ROOT, capture_output=True, text=True,
            encoding='utf-8', timeout=30, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_probe_author_guard_allows_hosted_stdlib_lazy_import_but_denies_checkout(self) -> None:
        program = r'''
import json, pathlib, runpy, sys
fixture = json.loads(sys.argv[1])
guard = runpy.run_path(sys.argv[2])['install_author_guard']
guard(fixture, pathlib.Path.cwd())
from email import message_from_string
assert message_from_string("Subject: lazy stdlib\n\nbody")["Subject"] == "lazy stdlib"
try:
    pathlib.Path(fixture["repo_root"], "README.md").read_bytes()
except AssertionError as failure:
    assert "installed action accessed an author tree" in str(failure)
else:
    raise AssertionError("actual author checkout was readable")
print("HOSTED_STDLIB_ALLOWED_AUTHOR_DENIED")
'''
        with tempfile.TemporaryDirectory() as directory:
            fixture = dict(repo_root=str(REPO_ROOT), author_source_roots=[str(REPO_ROOT)])
            result = subprocess.run([sys.executable, "-I", "-c", program, json.dumps(fixture), str(REPO_ROOT / "tests/contracts/fixtures/installed_scientific_helpers_probe.py")],
                cwd=directory, capture_output=True, text=True, encoding="utf-8", timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("HOSTED_STDLIB_ALLOWED_AUTHOR_DENIED", result.stdout)

    def test_installed_rf_prehook_runtime_failure_preserves_primary_diagnostic(self) -> None:
        """Synthetic diagnostic branches; no owner, process or OS-cause claim."""
        import runpy
        observed = runpy.run_path(str(REPO_ROOT / 'tests/contracts/fixtures/installed_scientific_helpers_probe.py'))[
            'observed_rf_call']
        primary = RuntimeError('CONTROLLED_PREHOOK_DIAGNOSTIC')
        primary.add_note('Synthetic diagnostic sentinel; not a measured OS failure')
        def fail_before_hook():
            raise primary
        seen = {}
        with self.assertRaises(RuntimeError) as caught:
            observed(fail_before_hook, seen)
        self.assertIs(caught.exception, primary)
        self.assertEqual(primary.__notes__, ['Synthetic diagnostic sentinel; not a measured OS failure'])
        with self.assertRaisesRegex(KeyError, 'session'):
            observed(lambda: None, seen)
        marker = object()
        seen['session'] = marker
        self.assertEqual(observed(fail_before_hook, seen), (None, primary, marker))
        self.assertEqual(observed(lambda: 'complete', seen), ('complete', None, marker))

    def test_command_transport_preserves_non_utf8_diagnostics_and_failure_exit(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            program = "import sys;sys.stdout.write('accepted');sys.stderr.buffer.write(bytes.fromhex('b5'))"
            output = self.run_command([sys.executable,'-I','-c',program], cwd=Path(directory),
                                      environment=dict(os.environ), timeout=30)
            self.assertEqual(output, 'accepted')
            with self.assertRaises(AssertionError) as failure:
                self.run_command([sys.executable,'-I','-c',program+';sys.exit(3)'], cwd=Path(directory),
                                 environment=dict(os.environ), timeout=30)
            self.assertIn('3 != 0', str(failure.exception))
            self.assertIn('\\xb5', str(failure.exception))

    def test_probe_published_fixture_isolates_both_installed_rounds(self) -> None:
        import runpy
        create = runpy.run_path(str(REPO_ROOT / 'tests/contracts/fixtures/installed_scientific_helpers_probe.py'))[
            'published_fixture_directory']
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            locations = [create(root, round_id) for round_id in ('0', '1')]
            self.assertNotEqual(*locations)
            self.assertEqual(set(root.iterdir()), set(locations))
            with self.assertRaises(FileExistsError):
                create(root, '0')


    def test_actual_installed_comparison_probe_uses_manifest_bound_fixture(self) -> None:
        import runpy
        helpers = runpy.run_path(str(REPO_ROOT / 'tests/contracts/fixtures/installed_scientific_helpers_probe.py'))
        probe = runpy.run_path(str(REPO_ROOT / 'tests/contracts/fixtures/installed_trajectory_comparison_probe.py'))
        with tempfile.TemporaryDirectory() as directory:
            fixture = json.loads(json.dumps({'comparison': self.comparison_probe_fixture()}))
            described, mother_records = probe['run'](fixture, Path(directory), '0',
                helpers['installed_find_spec'], helpers['comparison_mother_records'])
            self.assertEqual(described['status'], 'comparison_completed')
            self.assertTrue(all(type(pid) is int and pid == row['particle_id'] for pid,row in mother_records.items()))

    def test_installed_field_fit_probe_preserves_witness_contract(self) -> None:
        import copy
        import runpy
        check = runpy.run_path(str(REPO_ROOT / 'tests/contracts/fixtures/installed_scientific_helpers_probe.py'))[
            'ipd_assert_field_equivalence']
        fixture = decode_ip_exporters_witness((REPO_ROOT / 'tests/components/ion_processor/fixtures/ip_exporters_old_witness.json').read_bytes())
        expected = fixture['field_diagnostics']['scientific_metadata']
        images = fixture['field_diagnostics']['image_sha256']
        check(expected, copy.deepcopy(expected), images, dict(images))
        within = copy.deepcopy(expected)
        within['fits'][0]['phi0_v'] += 1e-13
        check(expected, within, images, dict(images))
        cases = {}
        cases['coefficient'] = lambda value: value['fits'][0].__setitem__('phi0_v', value['fits'][0]['phi0_v']+1e-6)
        cases['coefficient_nan'] = lambda value: value['fits'][0].__setitem__('phi0_v', float('nan'))
        cases['residual_nan'] = lambda value: value['fits'][0].__setitem__('residual_rms_v', float('nan'))
        cases['residual_limit'] = lambda value: value['fits'][0].__setitem__('residual_rms_v', 1e-11)
        cases['negative_residual'] = lambda value: value['fits'][0].__setitem__('residual_rms_v', -1.0)
        cases['count'] = lambda value: value['fits'].pop()
        cases['order'] = lambda value: value['fits'].reverse()
        cases['unknown_fit_key'] = lambda value: value['fits'][0].__setitem__('unrecorded', 1)
        cases['sample_count'] = lambda value: value['fits'][0].__setitem__('sample_count', 80)
        cases['nonfit_metadata'] = lambda value: value.__setitem__('sample_count', -1)
        for label, mutate in cases.items():
            with self.subTest(case=label):
                candidate = copy.deepcopy(expected)
                mutate(candidate)
                with self.assertRaises(AssertionError):
                    check(expected, candidate, images, dict(images))
        bad_original = copy.deepcopy(expected)
        bad_original['fits'][0]['phi0_v'] += 1e-6
        with self.assertRaises(AssertionError):
            check(bad_original, copy.deepcopy(expected), images, dict(images))
        missing_images = dict(images)
        missing_images.pop(next(iter(missing_images)))
        with self.assertRaises(AssertionError):
            check(expected, copy.deepcopy(expected), images, missing_images)

    def test_installed_comparison_fixture_id_decode_rejects_noncanonical_or_reshaped_ids(self) -> None:
        import runpy
        decode = runpy.run_path(str(REPO_ROOT / 'tests/contracts/fixtures/installed_scientific_helpers_probe.py'))[
            'comparison_mother_records']
        original = {'7':{'particle_id':7},'9007199254740993':{'particle_id':9007199254740993}}
        self.assertEqual(decode(json.loads(json.dumps(original))),{int(key):row for key,row in original.items()})
        self.assertEqual(original,{'7':{'particle_id':7},'9007199254740993':{'particle_id':9007199254740993}})
        invalid = [{'07':{'particle_id':7}},{'+7':{'particle_id':7}},{'7.0':{'particle_id':7}},
                   {'0':{'particle_id':0}},{'-7':{'particle_id':-7}},{'７':{'particle_id':7}},
                   {'7':{'particle_id':'7'}},{'7':{'particle_id':7.0}},{'1':{'particle_id':True}},
                   {'7':{'particle_id':99}},{7:{'particle_id':7}}]
        for records in invalid:
            with self.subTest(records=records),self.assertRaisesRegex(ValueError,'canonical decimal key'):
                decode(records)

    @staticmethod
    def _write_historical_tracing_log(path: Path, rows: list[dict]) -> None:
        lines = []
        for ion, row in enumerate(rows, 1):
            pid, birth = row['particle_id'], row['instrument_time_us']
            state = ' '.join(f'{axis}_mm={row["position_"+axis+"_mm"]:.17g}' for axis in 'xyz')
            state += ' '+' '.join(f'v{axis}_mm_per_us={row["velocity_"+axis+"_m_s"]/1000:.17g}' for axis in 'xyz')
            xyz = ' '.join(f'{axis}={row["position_"+axis+"_mm"]:.17g}' for axis in 'xyz')
            lines.extend((
                f'TRACE: source_release ion={ion} particle_id={pid} instrument_time_us={birth:.17g} {state}',
                f'TRACE: handoff_terminal_raw ion={ion} instance=3 instrument_time_us={birth+1:.17g} {state}',
                f'TRACE: non_detector_splat ion={ion} instance=3 t={birth+1:.17g} {xyz} zmax=0',
            ))
        lines.append(f'status,Fly completed. {len(rows)} splats')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('\n'.join(lines)+'\n', encoding='utf-8')

    def single_reflection_continuation_probe_fixture(self) -> list[dict]:
        from tests.contracts.test_simion_tracing_execution import TracingExecutionPlanTests
        from msplatform.applications.tracing_recovery import prepare_tracing_recovery, tracing_applicability
        from msplatform.io.manifest_records import file_record

        cases=[]
        for arm in range(2):
            temporary = tempfile.TemporaryDirectory(prefix='installed-current-recovery-fixture-')
            self.addCleanup(temporary.cleanup)
            root = Path(temporary.name)
            case=TracingExecutionPlanTests(methodName='runTest')
            case.setUp()
            self.addCleanup(case.doCleanups)
            plan=case.plan(unit_size=50)
            units=[]
            records=[]
            for unit in plan['units']:
                low,high=unit['source_row_range']
                rows=plan['rows'][low-1:high]
                stdout=root/'logs'/(unit['key']+'.stdout.log')
                process=root/'logs'/(unit['key']+'.process.json')
                self._write_historical_tracing_log(stdout,rows)
                process.write_text(json.dumps(dict(observation=dict(exit_code=0,root_process_id=17,
                    root_process_started_at_utc_ticks=1),error=None,host_release=dict(inherited=False,
                    token='installed-fixture',result=dict(status='released',token='installed-fixture'),error=None))),
                    encoding='utf-8')
                units.append(dict(key=unit['key'],source_row_range=unit['source_row_range'],
                    expected_particle_ids=unit['expected_particle_ids'],complete=True,build_metadata={},
                    stdout_record=file_record(stdout),process_record=file_record(process)))
                records.extend((units[-1]['stdout_record'],units[-1]['process_record']))
            frozen=root/'inputs/frozen.json'
            frozen.parent.mkdir()
            frozen.write_text('{}',encoding='utf-8')
            immutable=file_record(frozen)
            index=root/'logs/tracing_units.json'
            index.write_text(json.dumps(dict(schema_version=2,role='simion_tracing_units',
                applicability_sha256=tracing_applicability(plan),units=units,immutable_inputs=[immutable])),
                encoding='utf-8')
            historical_index=root/'logs/tracking_units.json'
            historical_index.write_text(json.dumps(dict(schema_version=1,role='simion_tracking_units',
                applicability_sha256=tracing_applicability(plan),units=units,immutable_inputs=[immutable])),
                encoding='utf-8')
            config=root/'run_config.json'
            config.write_text('{}',encoding='utf-8')
            records.extend((immutable,file_record(index)))
            manifest=root/'run_manifest.json'
            manifest.write_text(json.dumps(dict(schema_version=2,role='simulation_run_manifest',
                run_id='installed-current-recovery-'+str(arm),project='instrument_assembly',mode='inert',
                status='success',inputs={},outputs=records,run_config=file_record(config))),encoding='utf-8')
            reference=file_record(manifest)
            inspected,replay=prepare_tracing_recovery(plan,reference,output_dir=root/'expected')
            historical_records=[file_record(historical_index),immutable,
                *(record for unit in units for record in (unit['stdout_record'],unit['process_record']))]
            cases.append(dict(plan=plan,reference=reference,
                reused_unit_keys=inspected['reused_unit_keys'],reusable_unit_count=replay['reusable_unit_count'],
                replay_unit_count=replay['replay_unit_count'],
                historical_index=str(historical_index),historical_records=historical_records))
        return cases

    def recorded_joint_diagnostics_probe_fixture(self) -> list[dict]:
        from tests.components.multi_reflection_tof.analysis.test_recorded_joint_diagnostics import RecordedJointDiagnosticsTests
        from msplatform.applications.mr_batch_events import merge_declared_batches
        result = []
        for structured in (False, True):
            case = RecordedJointDiagnosticsTests()
            case.setUp()
            self.addCleanup(case.doCleanups)
            fields, binding = case._prepare_sealed_native_binding()
            pairs = case._prepare_completed_source_batches(structured=structured)
            if structured:
                import csv
                from msplatform.io.mr_batch_trajectory import COLUMNS, write_trajectory
                receipts = [json.loads(receipt.read_text(encoding='utf-8')) for _, receipt in pairs]
                for receipt in receipts:
                    declaration = receipt['scientific_event_output']
                    # The analysis fixture's original CSV remains a historical reader input.
                    # The current batch merge requires its own typed trajectory declaration.
                    with Path(declaration['trajectory_path']).open(encoding='utf-8', newline='') as stream:
                        rows = [dict(ion=int(row['ion']), phase=row['phase'],
                                     **{key: float(row[key]) for key in COLUMNS[2:]})
                                for row in csv.DictReader(stream)]
                    target = Path(declaration['trajectory_path']).with_suffix('.parquet')
                    declaration['trajectory_record'] = write_trajectory(
                        target, rows, expected_ids=receipt['original_particle_ids'])
                    declaration['trajectory_path'] = str(target)
                merge = merge_declared_batches(batches=[(log, 0, 1) for log, _ in pairs],
                    declarations=[receipt['scientific_event_output'] for receipt in receipts],
                    particle_count=2, particle_id_min=1, output_path=case.log,
                    receipt_path=case.root/'batch_log_merge_receipt.json',
                    batch_original_ids=[receipt['original_particle_ids'] for receipt in receipts])
            for path in fields.rglob('*'):
                if path.is_file() and path.name.endswith(('.pa','.pa-surf')):
                    path.rename(path.with_name(path.name+'.unavailable'))
            result.append(dict(kind='declared_csv' if structured else 'legacy_log',
                preparation=str(case.preparation), log=str(case.log), binding=str(binding),
                trajectory=merge.get('scientific_event_output',{}).get('trajectory_path') if structured else None,
                input_sha256={str(path): hashlib.sha256(path.read_bytes()).hexdigest()
                    for path in case.root.rglob('*') if path.is_file()}))
        return result

    def single_reflection_historical_collection_probe_fixture(self) -> dict:
        from tests.contracts.test_simion_tracing_execution import TracingExecutionPlanTests
        from msplatform.applications.simion_tracing_execution import collect_tracing_logs

        case = TracingExecutionPlanTests(methodName='runTest')
        case.setUp()
        self.addCleanup(case.doCleanups)
        plan = case.plan()
        root = Path(tempfile.mkdtemp(prefix='installed-historical-collection-fixture-'))
        self.addCleanup(shutil.rmtree,root)
        log = root/'native.log'
        self._write_historical_tracing_log(log,plan['rows'])
        source_rows = {row['particle_id']:row for row in plan['rows']}
        batches = [dict(source_row_range=[1,len(plan['rows'])],
            expected_particle_ids=[row['particle_id'] for row in plan['rows']],build_metadata={})]
        expected = collect_tracing_logs([log],source_rows=source_rows,
            source_provenance=plan['source_provenance'],flight=plan['flight'],batches=batches)
        payload = json.dumps(expected,allow_nan=False,sort_keys=True).encode('utf-8')
        return dict(log=str(log),source_rows=source_rows,source_provenance=plan['source_provenance'],
            flight=plan['flight'],batches=batches,expected=expected,
            collection_sha256=hashlib.sha256(payload).hexdigest())

    def prepared_joint_admission_probe_fixture(self, root: Path) -> list[dict]:
        from tests.execution.test_historical_joint_publication import stopped_source_fixture
        result = []
        for scenario in ("success", "failed_analysis", "wrong_owner", "incomplete_native"):
            workspace = root / ("sealed-analysis-source-" + scenario)
            workspace.mkdir()
            source, contract = stopped_source_fixture(workspace,
                status="success" if scenario == "success" else "failed",
                owner="multi_reflection_tof" if scenario == "wrong_owner" else "instrument_assembly",
                complete=scenario != "incomplete_native")
            result.append(dict(scenario=scenario, source=str(source), contract=str(contract),
                error="source must be a historical joint flight" if scenario == "wrong_owner" else "complete original-ID"))
        return result

    def gas_field_probe_fixture(self, root: Path) -> tuple[dict, str]:
        from msplatform.storage import ArtifactStore
        from tests.contracts.test_support.dual_cone_current_gas import current_gas_fixture

        store = ArtifactStore(root / "installed-gas-store")
        result = current_gas_fixture(store, cover_transport_domain=True)
        return result["reference"], str(store.root)

    def single_reflection_workflow_probe_fixture(self, root: Path) -> list[dict]:
        import base64
        from msplatform.particle_release import sample_release
        from msplatform.io.release_state_table import CANONICAL_COLUMNS, write_release_state_table
        from msplatform.inputs.tracing_author import read_trace_author
        from msplatform.applications.native_tracing import compile_simion_model
        from msplatform.particle_release.realization import realize_particle_release
        from msplatform.adapters.simion.prepared_model import model_geometry

        cases = []
        for kind in ('release_spec', 'recorded_birth'):
            case_root = root / ('workflow-input-' + kind)
            case_root.mkdir(parents=True)
            name = 'oa_split_tof_native_small_v1'
            source = REPO_ROOT/'src/msplatform/examples'
            study = json.loads((source/(name+'.json')).read_bytes())
            if kind == 'recorded_birth':
                release = study['release']
                generated = sample_release(release).to_dict()['realization']['generator_rows']
                birth = case_root/'birth.parquet'
                write_release_state_table(birth, [{key: row[key] for key in CANONICAL_COLUMNS} for row in generated])
                payload = birth.read_bytes()
                study['release'] = dict(schema_version=1,role='canonical_recorded_birth_request',
                    source_record=dict(path=birth.name,bytes=len(payload),sha256=hashlib.sha256(payload).hexdigest().upper()),
                    clock=release['clock'],instrument_origin_us=release['instrument_origin_us'],
                    species_id=release['species_id'],species=release['release_spec']['species'],
                    source_component_id=release['source_component_id'],frame_id=release['release_spec']['frame_id'],
                    relative_weights=release['relative_weights'],particle_ids=[row['particle_id'] for row in generated])
            author = case_root/(name+'.json')
            author.write_bytes(json.dumps(study).encode('utf-8'))
            recipe = read_trace_author(author).to_dict()
            frozen = case_root/'frozen'
            frozen.mkdir()
            for resource,snapshot in recipe['resource_snapshots'].items():
                (frozen/resource).write_bytes(base64.b64decode(snapshot['bytes_base64'],validate=True))
            packet = realize_particle_release(recipe['resolved_release'],resource_root=frozen)[0]
            document = packet.to_dict() if hasattr(packet,'to_dict') else packet
            model = compile_simion_model(recipe)
            compiled = model_geometry(model)
            cases.append(dict(kind=kind,author=str(author),version=recipe['schema_version'],
                particle_count=len(document['rows']),particle_ids=[row['particle_id'] for row in document['rows']],
                model_identity_sha256=model.document['model_identity_sha256'],
                gem_sha256={('frontend' if name == 'parent' else 'frontend_entrance_refinement')+'.gem':
                            hashlib.sha256(text.encode('utf-8')).hexdigest()
                            for name,text in compiled.frontend_gems.items()},
                provenance={name:document[name] for name in ('role','state_kind','clock')}))
        return cases

    def mr_cad_parts_probe_fixture(self) -> dict:
        """Original tiny CAD input fixture; expected coordinates remain independent."""
        from msplatform.components.multi_reflection_tof import cad_parts as mr_cad_parts
        from tests.components.multi_reflection_tof.analysis.test_resolved_cad_export import fixture as mr_cad_original_fixture

        mr_cad_geometry, mr_cad_authority = mr_cad_original_fixture()
        mr_cad_raw = Path(mr_cad_parts.__file__).read_bytes()
        return dict(geometry=mr_cad_geometry, authority=mr_cad_authority,
                    module_bytes=len(mr_cad_raw), module_sha256=hashlib.sha256(mr_cad_raw).hexdigest())

    def exported_axis_transport_probe_fixture(self) -> dict:
        """Original constant-acceleration oracle; no new-code-derived expected value."""
        from msplatform.analysis import axis_field_transport

        raw = Path(axis_field_transport.__file__).read_bytes()
        common = dict(z0_mm=0.0, vz0_mm_per_us=0.0, z_stop_mm=10.0,
                      dt_us=1e-4, max_elapsed_us=10.0)
        return dict(module_bytes=len(raw), module_sha256=hashlib.sha256(raw).hexdigest(),
                    z_mm=list(range(11)), expected_elapsed_us=0.455286, delta_us=2e-5,
                    cases=[dict(field_v_per_mm=1.0, arguments=dict(common, mass_to_charge_th=1.0, charge_sign=1)),
                           dict(field_v_per_mm=-1.0, arguments=dict(common, mass_to_charge_th=1.0, charge_sign=-1)),
                           dict(field_v_per_mm=100.0, arguments=dict(common, mass_to_charge_th=100.0, charge_sign=1))])

    def tof_kernel_probe_fixture(self) -> dict:
        """Original high-contrast kernel fixture; no experiment/default selection."""
        from dataclasses import asdict
        from tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_three_zone_ideal_theory import ThreeZoneIdealTheoryTests
        case = ThreeZoneIdealTheoryTests()
        from tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_ideal_acceptance_theory import IdealAcceptanceTheoryTests
        acceptance_case = IdealAcceptanceTheoryTests()
        acceptance_case.setUp()
        # D uses the repository mass unit and the re-solved reference point.
        # The historical OA mass unit and its exact values are unchanged in Git.
        acceptance_golden = json.loads(r'''{
  "particle_id": [
    1,
    2,
    3,
    4,
    5,
    6,
    7,
    8,
    9,
    10,
    11,
    12,
    13,
    14,
    15,
    16,
    17,
    18,
    19,
    20,
    21,
    22,
    23,
    24,
    25,
    26,
    27,
    28,
    29,
    30,
    31
  ],
  "source_x_mm": [
    1.491011830127508,
    1.2669434220431108,
    1.2182668895056232,
    1.8530727505469107,
    1.841738554735515,
    1.0775815382893024,
    1.4512842314682444,
    1.1143791373115217,
    1.7706171204943741,
    1.804406854987063,
    1.940569369756127,
    1.149065246161113,
    1.6749328054894028,
    1.0798631542706731,
    1.8701490883364094,
    1.3431770302289623,
    1.3970714543843965,
    1.822867830091762,
    1.0466796149819553,
    1.717340881736754,
    1.9341789219947632,
    1.1595050026054863,
    1.1660295259740423,
    1.9558459192958908,
    1.2808285989899604,
    1.4188471564409642,
    1.1704322883527076,
    1.245837018672979,
    1.1178248608526817,
    1.601316487934303,
    1.4480697933597515
  ],
  "velocity_z_m_per_s": [
    -6.16145470059825,
    -49.36266593172516,
    -72.57911769486189,
    75.37175544905125,
    77.40862438703552,
    -102.99572974121668,
    -11.749973154996274,
    -93.55520288866278,
    57.99352787267852,
    63.48622631570759,
    91.77266784868765,
    -87.19296877852565,
    41.167326432122984,
    -99.47919252682324,
    77.47274265245042,
    -39.2243241179563,
    -21.75585482428366,
    78.37031827689515,
    -106.75012530149687,
    48.64232296419626,
    97.10090209328095,
    -81.5225840621541,
    -83.23090433824093,
    101.77026387974392,
    -51.49693123632757,
    -14.520711155342703,
    -79.26991694199317,
    -59.45171919328155,
    -87.34992543018343,
    20.175197898430874,
    -19.7790357555022
  ],
  "residual_m_per_s": [
    -1.5442184634980922,
    6.522776294790983,
    -5.556190633614127,
    -2.8527351216184074,
    1.7774663193760207,
    -3.7831440506499714,
    1.9571777601284792,
    -2.762130250897697,
    -1.3646161984512999,
    -3.6032132250020608,
    -6.471578007189357,
    -4.33628748068722,
    3.702331928884546,
    -0.788654362374493,
    -4.658917210050455,
    -0.7815921833638326,
    4.355507137612695,
    7.056896058195955,
    -0.46699279384616044,
    1.474104310567459,
    0.31882930765135914,
    -1.0545821343581268,
    -4.255752789941122,
    0.03065116109560999,
    1.2114985858230038,
    6.608238568502851,
    -1.302144035250227,
    1.2629956867362524,
    2.654744836176227,
    -0.44593822752325374,
    -5.336401973804088
  ],
  "tof_us": [
    31.331344291250595,
    31.33123626707765,
    31.331399692361277,
    31.33136718808839,
    31.331304109600495,
    31.331380852413595,
    31.331297117639696,
    31.3313652266184,
    31.33134359514908,
    31.331374856370882,
    31.331424257731832,
    31.331385061792425,
    31.33127388080226,
    31.331340388315123,
    31.33139269770909,
    31.331334153010527,
    31.33126483153931,
    31.331231984540377,
    31.331338144867896,
    31.331304314870945,
    31.331331910677573,
    31.331340511707197,
    31.33138343066078,
    31.33133877612496,
    31.331307678357046,
    31.3312344639008,
    31.33134351512276,
    31.331307385284187,
    31.331292109830116,
    31.331329525597084,
    31.33139538360203
  ],
  "classification": [
    "detector_arrival",
    "detector_arrival",
    "detector_arrival",
    "detector_arrival",
    "detector_arrival",
    "detector_arrival",
    "detector_arrival",
    "detector_arrival",
    "detector_arrival",
    "detector_arrival",
    "detector_arrival",
    "detector_arrival",
    "detector_arrival",
    "detector_arrival",
    "detector_arrival",
    "detector_arrival",
    "detector_arrival",
    "detector_arrival",
    "detector_arrival",
    "detector_arrival",
    "detector_arrival",
    "detector_arrival",
    "detector_arrival",
    "detector_arrival",
    "detector_arrival",
    "detector_arrival",
    "detector_arrival",
    "detector_arrival",
    "detector_arrival",
    "detector_arrival",
    "detector_arrival"
  ],
  "mother_count": 31,
  "quadratic": [
    1.7320508075688772,
    0.5773502691896257,
    -0.06735753140545633,
    0.02245251046848544,
    -0.008793899933490132,
    0.003804453162715588,
    -0.0017556615824662917,
    0.0008471664829544272,
    -0.0004223055619656004
  ],
  "coefficients": [
    31331.32348548998,
    2.116675643380901e-13,
    1.748286667099269e-14,
    3.0829162210009433e-15,
    0.2614323978435805,
    0.16420282691066948,
    0.08216715826670724
  ],
  "residual_sensitivity": [
    -0.01346561691419675,
    -0.013473428749475207,
    -0.013491956716924013
  ],
  "variance": 5.5515904755484415,
  "report": {
    "coefficients_ns_per_mm_power": [
      31331.32348548998,
      2.116675643380901e-13,
      1.748286667099269e-14,
      3.0829162210009433e-15,
      0.2614323978435805,
      0.16420282691066948,
      0.08216715826670724
    ],
    "coefficient_convention": "Taylor coefficients = derivatives / factorial; a0 is center TOF",
    "full_width_mm": 2.2,
    "residual_sigma_m_per_s": 10.0,
    "polynomial_conditional_mean_variance_ns2": 0.02491992785261574,
    "linearized_conditional_thickness_variance_ns2": 0.01815730762665721,
    "linearized_total_sigma_ns": 0.20755056125983604,
    "residual_sensitivity_center_ns_per_m_per_s": -0.013473428749475207,
    "scope": "local series and first-order residual projection; exact finite-width propagation must verify remainder"
  }
}''' )
        witness = json.loads((REPO_ROOT / "tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_support/three_zone_numeric_parity_witness_v1.json").read_text(encoding="utf-8"))
        return dict(source=asdict(case.source()), outer=asdict(case.outer()),
            reflectron=asdict(case.reflectron()), inner=asdict(case.candidate()),
            physics_limits=asdict(case.permissive_ideal_limits()),
            two_zone_seeds=witness["root_policy"]["two_zone_seeds"],
            two_zone_bounds=witness["root_policy"]["scaled_bounds"],
            # Root-set coordinates from the exact pre-move574 arithmetic proof.
            expected_coordinates={"2": [[0.7275719512760808, 0.40842784458225045]],
                                  "3": [[0.8812865043851961, 0.4992181711713726, -0.9622913764817468]]},
            expected_accepted={"2": 0, "3": 1},
            source_acceptance=dict(spec=asdict(acceptance_case.spec),
                point=asdict(acceptance_case.point), golden=acceptance_golden))

    def rf_finite_extraction_probe_fixture(self) -> dict:
        """Reuse the original artificial projection fixture, without native claims."""
        from tests.components.rf_multipole_ion_optics.domain.test_finite_extraction_context import fixture
        from msplatform.components.rf_multipole import finite_extraction as rf_finite_extraction

        arguments = fixture()
        module_bytes = Path(rf_finite_extraction.__file__).read_bytes()
        return dict(arguments=arguments,
                    expected=rf_finite_extraction.project_finite_extraction_science(*arguments),
                    module_bytes=len(module_bytes),
                    module_sha256=hashlib.sha256(module_bytes).hexdigest())

    def rf_response_comparison_probe_fixture(self) -> dict:
        """Serialize the original eight-test fixture and unchanged comparison body result."""
        from msplatform.results import rf_response_comparison as response_comparison
        from tests.components.rf_multipole_ion_optics.analysis.test_mass_filter_response_comparison import (
            MassFilterResponseComparisonTests, compare_responses,
        )

        original = MassFilterResponseComparisonTests()
        try:
            original.setUp()
            expected_rows, expected_metrics = compare_responses(
                original.comsol, original.simion, original.l1, original.baseline, original.mode,
                original.source_metrics, 1000, 1000,
            )
            selected = dict(comsol_response=original.comsol, simion_response=original.simion,
                            l1_response=original.l1, baseline=original.baseline, mode=original.mode)
            records = {}
            for name, path in selected.items():
                value = path.read_bytes()
                records[name] = dict(bytes_hex=value.hex(), bytes=len(value), sha256=hashlib.sha256(value).hexdigest())
            roles = dict(COMSOL='rf_quadrupole_comsol_mass_filter_functional_metrics',
                         SIMION='rf_quadrupole_simion_mass_filter_functional_metrics',
                         L1='quadrupole_mass_filter_l1_metrics')
            for name, values in original.source_metrics.items():
                value = json.dumps(dict(values, role=roles[name])).encode('utf-8')
                records[name.lower() + '_metrics'] = dict(bytes_hex=value.hex(), bytes=len(value),
                                                        sha256=hashlib.sha256(value).hexdigest())
            return dict(inputs=records, expected_rows=expected_rows, expected_metrics=expected_metrics,
                        module_sha256=hashlib.sha256(Path(response_comparison.__file__).read_bytes()).hexdigest())
        finally:
            original.doCleanups()

    def rf_l1_managed_probe_fixture(self, root: Path) -> dict:
        from msplatform.components.rf_multipole import mass_filter_l1 as finite_length
        project = REPO_ROOT / "src/msplatform/components/rf_multipole"
        selected = dict(baseline=project / "variants/quadrupole/config/baseline.json",
                        resolved=project / "variants/quadrupole/config/resolved_design_mass_filter.json",
                        mode=project / "config/modes/quadrupole_mass_filter_reference.json",
                        source=project / "variants/quadrupole/config/official_particle_source.json")
        records = {}
        for name, path in selected.items():
            raw = path.read_bytes()
            records[name] = dict(bytes_hex=raw.hex(), bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
        values = {name: json.loads(bytes.fromhex(row["bytes_hex"])) for name, row in records.items()}
        rows = finite_length.scan_response(values["baseline"], values["resolved"], values["mode"], values["source"])
        assert len(rows) == 29 and all(row["particles"] == 100 for row in rows)
        derived = finite_length.validate_l1_contract(values["baseline"], values["mode"], values["source"])
        metrics = finite_length.evaluate_response(rows, derived, values["mode"])
        del metrics["sampled_response_analysis"]["mass_samples_Th"]
        del metrics["sampled_response_analysis"]["transmission_fraction_samples"]
        policy = (REPO_ROOT / "src/msplatform/execution/resources/host_resource_policy.json").read_bytes()
        return dict(inputs=records, expected_samples=rows, expected_metrics=metrics,
                    host_policy_hex=policy.hex(), host_policy_sha256=hashlib.sha256(policy).hexdigest(),
                    oracle_module_sha256=hashlib.sha256(Path(finite_length.__file__).read_bytes()).hexdigest(),
                    host_state_path=os.environ.get("MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH", str(root / "rf-l1-host.sqlite3")),
                    powershell=shutil.which("pwsh"))

    def tof_budget_probe_fixture(self) -> dict:
        # Original planning tests and the three pre-move documented CLI oracles.
        return dict(api=dict(flight_time_s=2.0, reference_resolution=10.0,
                             minimum_resolution=8.0, mass_bias_limit_ppm=210000.0),
                    expected=dict(reference_fwhm_s=0.1, maximum_fwhm_s=0.125,
                                  remaining_fwhm_margin_s=0.025, maximum_bias_s=0.2),
                    cli=[
                        ["--flight-time-us", "100", "--reference-resolution", "100000",
                         "--max-resolution-loss-pct", "1", "--mass-bias-ppm", "1", "--format", "markdown"],
                        ["--flight-time-us", "71.35279859675002", "--reference-resolution", "37054.74023592537",
                         "--max-resolution-loss-pct", "1", "--mass-bias-ppm", "1", "--format", "markdown"],
                        ["--flight-time-us", "100", "--reference-resolution", "100000",
                         "--minimum-resolution", "200000"]])

    def mr_backend_geometry_probe_fixture(self) -> dict:
        import copy
        from msplatform.components.multi_reflection_tof.resolved_geometry import (
            resolve_geometry, build_two_zone_accelerator_requirements)
        from msplatform.components.orthogonal_accelerator.two_zone_geometry import validate_geometry_profile
        from msplatform.inputs.mr_physical_model import read_current_physical_model
        contract = read_current_physical_model(
            REPO_ROOT / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json"
        ).document
        provider_path = REPO_ROOT / "src/msplatform/components/orthogonal_accelerator/component_contract.json"
        provider_bytes = provider_path.read_bytes()
        profile_id = "closed_two_zone_compact_mr_axial_r3_gap1_4mm"
        profile = dict(validate_geometry_profile(json.loads(provider_bytes)["geometry_profiles"][profile_id]))
        converging = copy.deepcopy(contract)
        converging["mirror"]["convergence_transform"] = {"angle_deg": 0.025688743, "pivot_y_mm": 0.0}
        cases = []
        # PRE-MOVE MR16 physical outputs; canonical JSON after ONLY schema/old OA-view exclusion.
        # Original/new OA view replacement is explicit; these are not full schema2 hashes.
        for name, request, size, gem_sha, physical_sha in (
            ("parallel", contract, 93548,
             "10fbab197ef4bf2193a7f1b694606ad2c48b3749c3a7e2039d1b9ac948a505af",
             "9e697a2ea3d2a209bffdb61080482cbf81ab11a8e2179434178004cb0f454b1b"),
            ("converging", converging, 97273,
             "bf5d3cc84247bd59c85b1e4a2f1fa47436c47b6b06d9f3ea317a45a5706eae99",
             "58d1994f052a876cdaf6eb03c95f0579e48be2613eae031f4b6d8ea364fb59f6"),
        ):
            authority = dict(accelerator_requirements=build_two_zone_accelerator_requirements(
                request, geometry_profile=profile), geometry_profile=copy.deepcopy(profile),
                geometry_profile_id=profile_id)
            cases.append(dict(case=name, contract=copy.deepcopy(request), authority=authority,
                              geometry=resolve_geometry(request, **authority), expected_gem_bytes=size,
                              expected_gem_sha256=gem_sha, expected_physical_sha256=physical_sha))
        assert provider_path.read_bytes() == provider_bytes
        return dict(numerical_contract=contract, cases=cases,
                    profile_source=dict(bytes=len(provider_bytes), sha256=hashlib.sha256(provider_bytes).hexdigest()))

    def mr_public_provider_probe_fixture(self) -> dict:
        from msplatform.inputs.mr_physical_model import read_current_physical_model
        from msplatform.io.file_identity import canonical_json_sha256
        from tests.components.multi_reflection_tof.test_support.mr_geometry_inputs import geometry_authority
        mrp_contract_path = REPO_ROOT / 'src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json'
        mrp_oa_path = REPO_ROOT / 'src/msplatform/components/orthogonal_accelerator/component_contract.json'
        mrp_contract_bytes, mrp_oa_bytes = mrp_contract_path.read_bytes(), mrp_oa_path.read_bytes()
        # The installed probe checks the current author bytes against this fixture;
        # only the geometry witness below is pinned to an independent identity.
        mrp_contract = read_current_physical_model(mrp_contract_path).document
        mrp_authority = geometry_authority(mrp_contract)
        assert mrp_authority['geometry_profile_id'] == 'closed_two_zone_compact_mr_axial_r3_gap1_4mm'
        # Pin the physical profile used by this witness. The same source also
        # declares independent runtime files whose paths can change.
        assert canonical_json_sha256(mrp_authority['geometry_profile']).lower() == (
            '08ea7dd4e8bbf84755eb2ce32be2e462f3dc469b695b1286eca595107b5024a4')
        assert mrp_authority['source_refs'] == [dict(path=str(mrp_oa_path), bytes=len(mrp_oa_bytes),
                                                   sha256=hashlib.sha256(mrp_oa_bytes).hexdigest())]
        assert mrp_contract_path.read_bytes() == mrp_contract_bytes and mrp_oa_path.read_bytes() == mrp_oa_bytes
        return dict(provider_id='multi_reflection_tof', geometry_profile_id=mrp_authority['geometry_profile_id'],
                    author_sha256=hashlib.sha256(mrp_contract_bytes).hexdigest(),
                    design=dict(contract=mrp_contract, accelerator_requirements=mrp_authority['accelerator_requirements'],
                                geometry_profile=mrp_authority['geometry_profile']))

    def mr_interface_probe_fixture(self) -> list[dict]:
        # Original six-parent physical fixture; expected complete results were
        # recorded from the retired original publisher at 574ae974 (8849a767...).
        # This is an explicit test oracle, not a second design/default authority.
        import copy
        from tests.assembly.multi_reflection_tof.analysis import test_assembly_interface as fixtures
        baseline = json.loads(r'''{
  "schema_version": 1,
  "role": "component_geometry_interface",
  "project_id": "multi_reflection_tof",
  "variant_id": "complete_mr_analyzer",
  "geometry_profile_id": null,
  "local_frame_id": "astral.xyz.reflection_z.drift_y.transverse_x.v2",
  "length_unit": "mm",
  "ports": {
    "accelerator_entry": {
      "surface_kind": "aperture_outer_face",
      "center_mm": [
        0.0,
        -55.0,
        -30.0
      ],
      "outward_normal": [
        0,
        0,
        1
      ],
      "wall_thickness_mm": null,
      "cross_section": {
        "shape": "rectangle",
        "width_mm": 4.0,
        "height_mm": 40.0,
        "width_axis": [
          1,
          0,
          0
        ],
        "height_axis": [
          0,
          1,
          0
        ]
      }
    }
  },
  "component_electrodes": [
    {
      "component_electrode_id": 1,
      "role": "mirror"
    },
    {
      "component_electrode_id": 2,
      "role": "mirror"
    },
    {
      "component_electrode_id": 3,
      "role": "mirror"
    },
    {
      "component_electrode_id": 4,
      "role": "mirror"
    },
    {
      "component_electrode_id": 5,
      "role": "mirror"
    },
    {
      "component_electrode_id": 6,
      "role": "mirror"
    },
    {
      "component_electrode_id": 7,
      "role": "mirror"
    },
    {
      "component_electrode_id": 8,
      "role": "mirror"
    },
    {
      "component_electrode_id": 9,
      "role": "mirror"
    },
    {
      "component_electrode_id": 10,
      "role": "mirror"
    },
    {
      "component_electrode_id": 11,
      "role": "stripe"
    },
    {
      "component_electrode_id": 12,
      "role": "stripe"
    },
    {
      "component_electrode_id": 13,
      "role": "stripe"
    },
    {
      "component_electrode_id": 14,
      "role": "stripe"
    },
    {
      "component_electrode_id": 15,
      "role": "central_ground"
    },
    {
      "component_electrode_id": 16,
      "role": "prism"
    },
    {
      "component_electrode_id": 17,
      "role": "prism"
    },
    {
      "component_electrode_id": 18,
      "role": "prism_ground_shield"
    },
    {
      "component_electrode_id": 20,
      "role": "prism_ground_shield"
    },
    {
      "component_electrode_id": 25,
      "role": "detector"
    }
  ]
}''')
        # Preserve the frozen original physical port oracle. The ordered v5
        # group identities are independently specified from the ten mirror
        # layers, four stripes, central ground, two prisms and shields, detector,
        # and the two 5-mm slotted mirror plates in mr_physical_model_v2.
        baseline['schema_version'] = 5
        baseline['component_id'] = baseline.pop('project_id')
        ordered_groups = [
            *((f'{side}_mirror_layer_{layer}', 'mirror')
              for side in ('positive', 'negative') for layer in range(1, 6)),
            ('positive_stripe_set_1', 'stripe'), ('negative_stripe_set_1', 'stripe'),
            ('positive_stripe_set_2', 'stripe'), ('negative_stripe_set_2', 'stripe'),
            ('central_ground', 'central_ground'), ('accelerator_exit_prism', 'prism'),
            ('central_ground_left_prism', 'prism'), ('accelerator_exit_prism_shield', 'prism_ground_shield'),
            ('central_ground_left_prism_shield', 'prism_ground_shield'), ('detector', 'detector'),
            ('positive_mirror_ground_shield', 'mirror_ground_shield'),
            ('negative_mirror_ground_shield', 'mirror_ground_shield'),
        ]
        baseline['component_electrodes'] = [dict(electrode_group_id=group, role=role) for group, role in ordered_groups]
        golden = [copy.deepcopy(baseline)]
        # Exact original-oracle port deltas; all three share the v5 physical groups.
        rectangular = copy.deepcopy(baseline)
        rectangular["ports"]["accelerator_entry"]["center_mm"] = [0.0, -55.0, 5.3]
        rectangular["ports"]["accelerator_entry"]["cross_section"]["width_mm"] = 4
        rectangular["ports"]["accelerator_entry"]["cross_section"]["height_mm"] = 40
        golden.append(rectangular)
        nondefault = copy.deepcopy(rectangular)
        nondefault["ports"]["accelerator_entry"]["center_mm"] = [2.0, -55.0, 5.3]
        nondefault["ports"]["accelerator_entry"]["cross_section"]["width_mm"] = 6
        golden.append(nondefault)
        cases = []
        for index, (label, resolved) in enumerate((
            ("complete", copy.deepcopy(fixtures.complete_geometry())),
            ("rectangular_slot", fixtures.geometry()),
            ("nondefault_slot", fixtures.geometry()),
        )):
            if label == "nondefault_slot":
                slot = resolved["prism_ground_shields"][0]["rectangular_slots_mm"][0]
                slot[0], slot[3] = -1, 5
            cases.append(dict(case=label, source=resolved, expected=golden[index]))
        # One installed negative per boundary. The complete matrices belong
        # to tests.assembly.multi_reflection_tof.analysis.test_assembly_interface.
        missing_identity = copy.deepcopy(fixtures.complete_geometry())
        missing_identity["stripe_electrodes"] = []
        cases.append(dict(case="identity_missing", source=missing_identity, error="MR"))
        nonpenetrating = fixtures.geometry()
        nonpenetrating["prism_ground_shields"][0]["rectangular_slots_mm"][0][5] = 5.2
        cases.append(dict(case="slot_front", source=nonpenetrating, error="MR E18"))
        missing_shield = fixtures.geometry()
        missing_shield["prism_ground_shields"] = []
        cases.append(dict(case="frame_missing", source=missing_shield, error="MR accelerator_exit"))
        return cases

    def oa_mr_runtime_receipt_probe_fixture(self, work):
        """Seal an explicit historical receipt; never invoke its retired writer."""
        from msplatform.io.manifest_records import file_record
        from msplatform.applications import historical_oa_focus_receipt
        work.mkdir(parents=True, exist_ok=False)
        results = work / 'results'
        results.mkdir()
        receipt = results / 'mrtof_runtime_receipt.json'
        original = dict(schema_version=1, role='orthogonal_accelerator_mrtof_runtime_receipt',
            status='published_standalone_response_bank', qualification='old_candidate',
            mrtof_projection={'voltage': 1.})
        receipt.write_text(json.dumps(original), encoding='utf-8')
        config = work / 'run_config.json'
        config.write_text(json.dumps(dict(run_id=work.name, project='orthogonal_accelerator',
            mode='component_focus_workflow', inputs={})), encoding='utf-8')
        manifest = work / 'run_manifest.json'
        manifest.write_text(json.dumps(dict(schema_version=2, role='simulation_run_manifest', status='success',
            run_id=work.name, project='orthogonal_accelerator', mode='component_focus_workflow',
            run_config=file_record(config), inputs={}, outputs=[file_record(receipt)])), encoding='utf-8')
        return dict(manifest=str(manifest), receipt=str(receipt), config=str(config), expected=original,
            implementation_sha256=hashlib.sha256(Path(historical_oa_focus_receipt.__file__).read_bytes()).hexdigest())

    def test_oa_mr_runtime_receipt_fixture_admission(self) -> None:
        from msplatform.applications.historical_oa_focus_receipt import read_historical_oa_mr_receipt
        with tempfile.TemporaryDirectory() as directory:
            fixture = self.oa_mr_runtime_receipt_probe_fixture(Path(directory) / 'fixture-admission')
            originals = {Path(fixture[key]): Path(fixture[key]).read_bytes() for key in ('manifest', 'receipt', 'config')}
            result = read_historical_oa_mr_receipt(source_manifest=Path(fixture['manifest']))
            self.assertEqual(result['original_receipt'], fixture['expected'])
            self.assertEqual(result['interpretation'], 'historical_only_referenced_payloads_not_verified')
            self.assertEqual(originals, {path: path.read_bytes() for path in originals})
            Path(fixture['receipt']).write_bytes(b'tamper')
            with self.assertRaises((ValueError, OSError)):
                read_historical_oa_mr_receipt(source_manifest=Path(fixture['manifest']))

    def collision_overlay_probe_fixture(self, work: Path) -> dict:
        """Capture the existing synthetic owner fixture with stubbed materialization."""
        import copy
        from unittest import mock
        from msplatform.applications import static_field_binding
        from tests.components.multi_reflection_tof.analysis import test_native_static_field_provider as fixture

        work.mkdir(parents=True, exist_ok=False)
        class Keep:
            name = str(work)
            def cleanup(self):
                pass
        class Captured(Exception):
            pass
        case = fixture.NativeStaticProviderTest('test_collision_overlay_loader_preserves_materialization_and_checks_all_new_assets')
        with mock.patch.object(fixture.tempfile, 'TemporaryDirectory', return_value=Keep()):
            case.setUp()
        observed = {}
        original = static_field_binding.verify_joint_asset_records
        def capture(selected):
            original(selected)
            observed.update(binding=copy.deepcopy(selected), source=copy.deepcopy(case.source))
            raise Captured()
        try:
            with mock.patch.object(static_field_binding, 'verify_joint_asset_records', side_effect=capture):
                try:
                    case.test_collision_overlay_loader_preserves_materialization_and_checks_all_new_assets()
                except Captured:
                    pass
        finally:
            case.doCleanups()
        if set(observed) != {'binding', 'source'}:
            raise AssertionError('fixture did not reach the actual asset verifier')
        observed['fixture_kind'] = 'synthetic_stubbed_materialization_actual_asset_verifier'
        observed['root'] = str(work)
        return observed

    def oa_focus_analysis_probe_fixture(self) -> dict:
        from tests.components.orthogonal_accelerator.analysis import test_component_focus_analysis as fixtures
        from msplatform.applications.oa_focus_results import analyze
        case = fixtures.ComponentFocusAnalysisTests()
        case.setUp()
        self.addCleanup(case.tearDown)
        events = case.write_events()
        profile = fixtures._geometry_profile()
        contract = json.loads((REPO_ROOT / "src/msplatform/components/orthogonal_accelerator/component_contract.json").read_text(encoding="utf-8"))
        return dict(events=str(events), release_receipt=str(case.receipt), campaign=str(case.campaign),
                    geometry_profile=profile, component_contract=contract,
                    expected=analyze(events, case.receipt, case.campaign, geometry_profile=profile))

    def comparison_probe_fixture(self) -> dict:
        from tests.contracts import test_simion_trajectory_analysis as fixtures
        case = fixtures.PublishedTrajectoryAnalysisTests()
        case.setUp()
        try:
            return dict(authority=case.contract,epoch_hex=(case.root/'instrument_epoch_v1.json').read_bytes().hex(),
                mother_records=dict(case.mother.records),states=case.states,
                historical_provenance=case.provenance, collection=case.collection,selection=case.selection)
        finally:
            case.doCleanups()

    def assert_distribution_member(self, name: str) -> None:
        self.assertNotRegex(name, r'(^|/)(tests?|test_support|__pycache__|history|runs)(/|_)')
        # Reject retired installed paths even if a stale source or package-data
        # entry would make them appear in the generated expectation.
        retired = RETIRED_PACKAGE_PATHS + (
            'msplatform/recipes/', 'msplatform/compute/native_trace.py',
            'msplatform/workflows/oa_candidate/', 'msplatform/workflows/mr_study_store.py',
            'msplatform/workflows/paired_accelerator_pulse/',
            'msplatform/workflows/oa_focus_store_analysis.py',
            'msplatform/workflows/resources/paired_accelerator_pulse_controller.ps1',
            'msplatform/workflows/scalar_tracing.py',
            'msplatform/backends/simion/pa_family_cache.py',
            'msplatform/backends/simion/native_analyzer_coarse_raw.py',
            'msplatform/backends/simion/grounded_runtime.py',
            'msplatform/examples/study.py',
            'msplatform/backends/simion/scalar_sample_binding.py',
            'msplatform/backends/simion/generic_scalar_binding.py',
            'msplatform/backends/simion/carrier_rf_pulse_scalar_binding.py',
            'msplatform/backends/simion/oa_focus_controller_store.py',
        )
        self.assertNotRegex(name, r'(^|/)msplatform/(backends|recipes)([/_.-]|$)')
        member = '/' + name
        for path in retired:
            if path.endswith('/'):
                self.assertNotIn('/' + path, member)
            else:
                self.assertFalse(member.endswith('/' + path), name)
        # Only structural IOB templates and the single required legacy single-slot
        # input ship. Current builders create private PA0 placeholders while running.
        templates = [f'msplatform/adapters/simion/resources/{count}_instance_seed.iob' for count in range(1, 11)]
        templates.append('msplatform/adapters/simion/resources/iob_seed_placeholder_01.pa0')
        template = any(name == path or name.endswith('/' + path) for path in templates)
        if not template:
            self.assertNotRegex(name, r'\.(pa\d*|pa#|pa-surf|mph|iob|dll|exe|pyc)$')

    def inspect_wheel(self, wheel: Path, *, source: Path) -> list[str]:
        config = tomllib.loads((source/'pyproject.toml').read_text(encoding='utf-8'))
        expected_resources = {
            path.relative_to(source/'src').as_posix()
            for package,patterns in config['tool']['setuptools']['package-data'].items()
            for pattern in patterns
            for path in (source/'src'/Path(*package.split('.'))).glob(pattern)
            if path.is_file()
        }
        expected_schemas = sorted(Path(name).name for name in expected_resources if name.endswith('.schema.json'))
        with zipfile.ZipFile(wheel) as archive:
            inventory = archive.namelist()
            actual_schemas = sorted(Path(name).name for name in inventory if name.endswith('.schema.json'))
            self.assertEqual(actual_schemas, expected_schemas)
            excluded_sources = {
                path.relative_to(source / 'src').as_posix()
                for package, patterns in config['tool']['setuptools'].get('exclude-package-data', {}).items()
                for pattern in patterns
                for path in (source / 'src' / Path(*package.split('.'))).glob(pattern)
                if path.is_file()
            }
            expected_sources = {
                path.relative_to(source / 'src').as_posix()
                for path in (source / 'src/msplatform').rglob('*.py')
            } - excluded_sources
            actual_sources = set()
            actual_resources = set()
            for name in inventory:
                self.assert_distribution_member(name)
                if '.dist-info/' in name:
                    continue
                self.assertTrue(name.startswith('msplatform/'), name)
                if name.endswith('.py'):
                    self.assertIn(name, expected_sources)
                    self.assertTrue(archive.read(name) == (source / 'src' / name).read_bytes(),
                                    f'wheel Python bytes differ from admitted source: {name}')
                    actual_sources.add(name)
                else:
                    self.assertIn(name, expected_resources)
                    actual_resources.add(name)
                    self.assertEqual(archive.read(name), (source / 'src' / name).read_bytes(), name)
                    if name.endswith('_instance_seed.iob'):
                        from msplatform.adapters.simion.resources import STRUCTURAL_SEEDS
                        payload = archive.read(name)
                        count = int(Path(name).name.split('_', 1)[0])
                        self.assertEqual((len(payload), hashlib.sha256(payload).hexdigest()), STRUCTURAL_SEEDS[count])
            self.assertEqual(actual_sources, expected_sources)
            self.assertEqual(actual_resources, expected_resources)
            print('INSTALLED_CORE_WHEEL_INVENTORY=' + json.dumps(inventory))
        return expected_schemas

    def test_wheel_inventory_rejects_python_byte_drift(self):
        module = 'msplatform/example.py'
        resource = 'msplatform/policy.schema.json'
        excluded = 'msplatform/retired_example.py'
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / 'src/msplatform').mkdir(parents=True)
            (root / 'pyproject.toml').write_text(
                '[tool.setuptools.package-data]\nmsplatform = ["*.schema.json"]\n'
                '[tool.setuptools.exclude-package-data]\nmsplatform = ["retired_example.py"]\n',
                encoding='utf-8')
            files = {module: b'VALUE = 1\n', resource: b'{}', excluded: b'# not shipped\n'}
            for name, payload in files.items():
                (root / 'src' / name).write_bytes(payload)
            for name, payload in (('matching', files[module]), ('different', b'VALUE = 2\n')):
                wheel = root / (name + '.whl')
                with zipfile.ZipFile(wheel, 'w') as archive:
                    archive.writestr(zipfile.ZipInfo(module), payload)
                    archive.writestr(zipfile.ZipInfo(resource), files[resource])
                with self.subTest(wheel=name):
                    if name == 'matching':
                        self.assertEqual(self.inspect_wheel(wheel, source=root), ['policy.schema.json'])
                    else:
                        with self.assertRaisesRegex(AssertionError, 'wheel Python bytes differ from admitted source'):
                            self.inspect_wheel(wheel, source=root)

    def rebuild_sdist(self, sdist: Path, wheel: Path, root: Path, build_python: str,
                      environment: dict[str, str]) -> Path:
        unpacked = root / 'sdist'
        unpacked.mkdir()
        with tarfile.open(sdist) as archive:
            for member in archive.getmembers():
                self.assert_distribution_member(member.name)
                self.assertFalse(member.issym() or member.islnk(), member.name)
                self.assertTrue((unpacked / member.name).resolve().is_relative_to(unpacked), member.name)
            archive.extractall(unpacked)
        unpacked_source, = unpacked.iterdir()
        rebuilt = root / 'rebuilt'
        rebuilt.mkdir()
        self.run_command([build_python, '-c', 'from setuptools.build_meta import build_wheel;import sys;build_wheel(sys.argv[1])',
                          str(rebuilt)], cwd=unpacked_source, environment=environment)
        rebuilt_wheel, = rebuilt.glob('*.whl')
        with zipfile.ZipFile(wheel) as original, zipfile.ZipFile(rebuilt_wheel) as reconstructed:
            self.assertEqual(sorted(original.namelist()), sorted(reconstructed.namelist()))
            for name in original.namelist():
                if name.startswith('msplatform/') or name.endswith('.dist-info/METADATA'):
                    self.assertEqual(original.read(name), reconstructed.read(name), name)
        return rebuilt_wheel

    def paired_pulse_analysis_probe_fixture(self, root: Path) -> dict:
        from msplatform.io.paired_pulse_comsol_table import FILENAME, write_from_wire
        from msplatform.applications.results_export import export_csv
        from tests.assembly.paired_accelerator.test_paired_accelerator_pulse_comparison import PairedPulseComparisonTests
        from tests.contracts.test_paired_current_pulse_observation import CurrentPairedPulseObservationTests
        source = root / 'paired-pulse-fixture'
        source.mkdir()
        witness = CurrentPairedPulseObservationTests()
        self.addCleanup(witness.doCleanups)
        witness.setUp()
        trajectory = witness.opened().reference
        comparison = PairedPulseComparisonTests()
        plan, plan_document, comsol, simion = comparison.fixture(source)
        from tests.assembly.paired_accelerator.test_paired_accelerator_pulse_preparation import PairedPulsePreparationTests
        preparation = PairedPulsePreparationTests()
        self.addCleanup(preparation.doCleanups)
        prepared_root = source / 'public-preparation'
        prepared_root.mkdir()
        _, author, _, _ = preparation.fixture(prepared_root, particle_ids=[41, 7])
        preparation.run_prepare(prepared_root, author, prepared_root / 'out')
        prepared_plan = prepared_root / 'out/paired_accelerator_pulse_plan.json'
        # Keep the original CSV comparison as the oracle; the installed path
        # must consume the current typed product, not opt into historical CSV.
        comparison.compare(source, plan, comsol, simion)
        typed = source / FILENAME
        write_from_wire(source / 'comsol.csv', typed, plan_document, base_dir=source)
        export_csv('paired-pulse-differences', source/'out/paired_pulse_comparison.json', source/'expected-differences.csv')
        return dict(trajectory=trajectory, static_plan=witness.plan, capture_time_us=witness.time,
            prepared_plan=str(prepared_plan), plan=str(plan), comsol=str(typed), simion=str(source/'baseline.json'),
            expected_differences=(source/'expected-differences.csv').read_text(encoding='utf-8'),
            expected_comparison=json.loads((source/'out/paired_pulse_comparison.json').read_text(encoding='utf-8')))





    def verify_single_wheel_smoke_outside_worktree(self) -> None:
        self.verify_wheel_and_sdist_install_and_compute_outside_worktree(smoke=True)

    def verify_wheel_and_sdist_install_and_compute_outside_worktree(self, *, smoke: bool = False) -> None:
        # The gate selects these two methods by name; ordinary unittest
        # discovery retains the source and fixture checks without building.
        self.assertEqual(sys.version_info[:2], (3, 11), 'Python 3.11 is required')
        # Fixtures run against this checkout; wheel consumers run separately off-checkout.
        import msplatform

        expected_driver = REPO_ROOT / "src/msplatform/__init__.py"
        self.assertEqual(
            Path(msplatform.__file__).resolve(), expected_driver,
            f"Installation test driver must import this checkout: set PYTHONPATH to {expected_driver.parents[1]}.",
        )
        config = tomllib.loads((REPO_ROOT / 'pyproject.toml').read_text(encoding='utf-8'))
        scalar_adapter = None if smoke else self.scalar_adapter_probe_fixture()
        retained = None if smoke else os.environ.get('MASS_SPECTROMETRY_INSTALLED_CORE_ARTIFACT_DIR')
        if retained:
            retained = Path(retained)
            self.assertTrue(retained.is_absolute(), 'Retained build directory must be explicit and absolute')
            self.assertFalse(retained.resolve().is_relative_to(REPO_ROOT), 'Retained builds must stay outside source')
            retained.mkdir(parents=True, exist_ok=False)
            (retained / 'acceptance.json').write_text(json.dumps(dict(status='not_completed',
                purpose='ordinary_installation_acceptance', test_source_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())), encoding='utf-8')
        with retained_installed_workspace() as directory:
            root = Path(directory).resolve()
            self.assertFalse(root.is_relative_to(REPO_ROOT))
            environment = {key: value for key, value in os.environ.items()
                           if key.upper() not in {'PYTHONPATH', 'PYTHONHOME'}}
            environment.update(PIP_DISABLE_PIP_VERSION_CHECK='1', PYTHONNOUSERSITE='1')
            if not smoke and not retained and os.environ.get('MASS_SPECTROMETRY_INSTALLED_CORE_CI_FAILURE_ROOT'):
                ci_diagnostics = root / 'ci-diagnostics'
                ci_diagnostics.mkdir()
                environment['MASS_SPECTROMETRY_INSTALLED_CORE_ARTIFACT_DIR'] = str(ci_diagnostics)
            wheelhouse = Path(environment.get('MASS_SPECTROMETRY_WHEELHOUSE', root / 'wheelhouse')).resolve()
            if 'MASS_SPECTROMETRY_WHEELHOUSE' not in environment:
                wheelhouse.mkdir()
                self.run_command([sys.executable, '-m', 'pip', 'download', '--only-binary=:all:',
                                  '--dest', str(wheelhouse), '-c', str(REPO_ROOT / 'requirements-lock.txt'),
                                  *config['build-system']['requires'], *config['project']['dependencies']],
                                 cwd=root, environment=environment, timeout=300)
            self.assertTrue(wheelhouse.is_dir(), f'Offline wheelhouse missing: {wheelhouse}')
            environment['PIP_NO_INDEX'] = '1'
            source = root / 'source'
            source.mkdir()
            checkout_before = _checkout_state(REPO_ROOT)
            source_inventory = {}
            tracked = subprocess.check_output(['git', 'ls-files', '--cached', '--others', '--exclude-standard', '-z'], cwd=REPO_ROOT, timeout=30).decode('utf-8').split('\0')
            for name in tuple(environment):
                if name.upper().startswith('GIT_'):
                    environment.pop(name)
            for name in filter(None, tracked):
                if not (REPO_ROOT / name).is_file():
                    continue
                target = source / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(REPO_ROOT / name, target)
                source_inventory[name] = _source_digest(target)
            b_resources = [stem + '.json' for stem in ('oa_split_tof_native_small_v1', 'rf_split_oatof_native_small_v1',
                                                     'oa_split_tof_comsol_small_v1', 'oa_split_tof_mass_scan_small_v1')]
            b_hashes = {name: hashlib.sha256((source / 'src/msplatform/examples' / name).read_bytes()).hexdigest()
                        for name in b_resources}
            (root / 'installed_b_resource_hashes.json').write_text(json.dumps(b_hashes, sort_keys=True), encoding='utf8')
            builder = root / 'builder'
            consumers = (root / 'consumer-wheel',)
            if not smoke:
                consumers += (root / 'consumer-sdist-rebuilt',)
            with ThreadPoolExecutor(max_workers=1 + len(consumers)) as executor:
                creations = [executor.submit(self.run_command,
                    [sys.executable, '-m', 'venv', str(location)], cwd=root, environment=environment)
                    for location in (builder, *consumers)]
                for creation in creations:
                    creation.result()
            python_name = Path('Scripts/python.exe') if os.name == 'nt' else Path('bin/python')
            build_python = str(builder / python_name)
            self.run_command([build_python, '-m', 'pip', 'install', '--no-index', '--find-links', str(wheelhouse),
                              *config['build-system']['requires']], cwd=root, environment=environment)
            tool_metadata = self.run_command([build_python, '-I', '-c',
                'import importlib.metadata,json,sys;print(json.dumps(dict(python=sys.executable,'
                'setuptools=importlib.metadata.version("setuptools"),wheel=importlib.metadata.version("wheel"))))'],
                cwd=root, environment=environment)
            self.assertEqual({key: value for key, value in json.loads(tool_metadata).items() if key != 'python'},
                             {'setuptools': '65.5.0', 'wheel': '0.38.4'})
            print('INSTALLED_CORE_BUILD_TOOLS=' + tool_metadata.strip())
            output = root / 'distribution'
            output.mkdir()
            hook = ('from setuptools.build_meta import build_wheel;'
                    'import sys;output=sys.argv[1];build_wheel(output)')
            if not smoke:
                hook += ';from setuptools.build_meta import build_sdist;build_sdist(output)'
            self.run_command([build_python, '-c', hook, str(output)], cwd=source, environment=environment)
            wheel, = output.glob('*.whl')
            expected_schemas = self.inspect_wheel(wheel, source=source)
            if smoke:
                source.rename(root / 'source-offline')
                consumer_python = str(consumers[0] / python_name)
                self.run_command([consumer_python, '-m', 'pip', 'install', '--no-index', '--find-links', str(wheelhouse),
                                  '-c', str(REPO_ROOT / 'requirements-lock.txt'), str(wheel)],
                                 cwd=root, environment=environment, timeout=300)
                probe = """
from importlib.metadata import distribution
from importlib.util import find_spec
from pathlib import Path
import sys
import sysconfig

import msplatform
from msplatform.adapters.comsol.resources import native_resource_path
from msplatform.components.registry import _BUILTINS, provider_descriptor
from msplatform.examples import load_example_document

installed = distribution('mass-spectrometry-analysis')
site = Path(sysconfig.get_path('purelib')).resolve()
assert Path(installed.locate_file('')).resolve() == site, installed
assert Path(msplatform.__file__).resolve() == site / 'msplatform' / '__init__.py', msplatform.__file__
entry, = (entry for entry in installed.entry_points
          if entry.group == 'console_scripts' and entry.name == 'msplatform')
assert entry.value == 'msplatform.cli:main', entry
for provider in _BUILTINS:
    assert provider_descriptor(provider).provider_id == provider
assert load_example_document('oa_split_tof_native_small_v1')
worker = find_spec('msplatform.adapters.simion.downstream_fields_worker')
assert Path(worker.origin).resolve() == site / 'msplatform/adapters/simion/downstream_fields_worker.py'
comsol = site / 'msplatform/adapters/comsol'
for folder, name in (('matlab', 'build_wehnelt_model.m'), ('launcher', 'run_comsol_r2025b.ps1')):
    assert native_resource_path(name).resolve() == comsol / folder / name
try:
    native_resource_path('../matlab/build_wehnelt_model.m')
except ValueError:
    pass
else:
    raise AssertionError('unregistered COMSOL resource path accepted')
sys.argv = ['msplatform', '--help']
entry.load()()
"""
                result = self.run_command([consumer_python, '-I', '-B', '-c', probe],
                    cwd=root, environment=environment, timeout=120)
                self.assertIn('usage: msplatform', result)
                _verify_source_snapshot(self, REPO_ROOT, root / 'source-offline', checkout_before, source_inventory)
                return
            sdist, = output.glob('*.tar.gz')
            rebuilt_wheel = self.rebuild_sdist(sdist, wheel, root, build_python, environment)
            history_fixture_rel = 'tests/contracts/test_support/historical_mass_fixture.py'
            history_fixture_bytes = (source / history_fixture_rel).read_bytes()
            self.assertEqual(history_fixture_bytes, (REPO_ROOT / history_fixture_rel).read_bytes())
            history_geometry_rel = 'src/msplatform/components/single_reflection_oa_tof/config/resolved_geometry.json'
            self.assertEqual((source / history_geometry_rel).read_bytes(), (REPO_ROOT / history_geometry_rel).read_bytes())
            from tests.contracts.test_support.historical_mass_fixture import sealed_mass_source
            history_fixture_root = root / 'historical-mass-fixture'
            _, history_source, _, _ = sealed_mass_source(history_fixture_root)
            history_powershell = shutil.which('pwsh')
            self.assertIsNotNone(history_powershell, 'PowerShell 7 is required for the managed historical analysis')
            (root / 'installed_history_fixture.json').write_text(json.dumps(dict(
                source=str(history_source), powershell=str(Path(history_powershell).resolve()),
                host_state_path=os.environ.get("MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH", str(root / "history-host.sqlite3")))), encoding='utf-8')
            history_limits = dict(wall_clock_seconds=120, transient_run_directory_bytes=268435456,
                process_tree_working_set_bytes=2147483648, minimum_system_available_memory_bytes=1,
                compact_final_retained_bytes=67108864, automatic_retry_count=0)
            (root / 'installed_history_stage.json').write_text(json.dumps(dict(schema_version=1,
                role='execution_stage_policy', stages={'oa_tof_mass_spectrum': dict(limits=history_limits,
                    artifact_retention={'policy_version': 1, 'class': 'solver_review', 'reason': 'installed historical fixture'})})), encoding='utf-8')
            sweep_fixture_files = ('tests/contracts/test_historical_field_diagnostic.py',
                'tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_ideal_field_diagnostic_runner.py')
            for fixture_name in sweep_fixture_files:
                self.assertEqual((source / fixture_name).read_bytes(), (REPO_ROOT / fixture_name).read_bytes())
            from tests.contracts.test_historical_field_diagnostic import sealed_sweep
            sweep_source = sealed_sweep(root / 'historical-sweep-fixture')
            sweep_bad = sealed_sweep(root / 'historical-sweep-tampered')
            (sweep_bad / 'logs/actual.log').write_text('tampered', encoding='utf-8')
            (root / 'installed_sweep_fixture.json').write_text(json.dumps(dict(source=str(sweep_source),
                tampered=str(sweep_bad))), encoding='utf-8')
            recipe, components = current_fixture()
            spec = halton_spec(7)
            from msplatform.particle_release.release import generate_release_states
            from tests.contracts.test_component_particle_state import valid_row
            provider_layout, rf_oa_layout = self.current_provider_layout_fixtures(root)
            neutral_state = valid_row(91)
            neutral_state.update(state_event='snapshot', phase_reference_id='', phase_rad='')
            standalone_contracts = {}
            for project_id in ('apertured_tube_electron_impact_ion_source',
                               'transverse_helical_filament_wehnelt_electron_gun'):
                project_config = REPO_ROOT / 'src/msplatform/components' / project_id / 'config'
                standalone_contracts[project_id] = {
                    key: json.loads((project_config / filename).read_text(encoding='utf-8'))
                    for key, filename in (('baseline', 'baseline.json'), ('modes', 'numerical_modes.json'),
                                          ('expected', 'resolved_model.json'))}
            from msplatform.adapters.simion.dual_cone_geometry import render_gem
            from msplatform.components.dual_cone_tandem_quadrupole.gas_field import prepare_uniform_rear_gas_field
            from msplatform.adapters.simion.gas_runtime import materialize_gas_runtime
            cone_config = REPO_ROOT / 'src/msplatform/components/dual_cone_tandem_quadrupole/config'
            dual_cone = {name: json.loads((cone_config / filename).read_text(encoding='utf-8'))
                for name, filename in (('baseline', 'baseline.json'), ('resolved', 'resolved_geometry.json'),
                    ('numerics', 'simion_solver_numerics.json'), ('uniform_rear_gas_field', 'uniform_rear_gas_field.json'),
                    ('gas_field_interface', 'gas_field_interface.json'), ('gas_environment','gas_environment.json'),
                    ('ion_transport_science','ion_transport_science.json'),
                    ('gas_flow_science','gas_flow_science.json'), ('source_spec','cylindrical_particle_source.json'))}
            dual_cone['gem'] = render_gem(dual_cone['resolved'], dual_cone['numerics'])
            for name in ('uniform_rear_gas_field', 'gas_field_interface', 'gas_environment', 'resolved'):
                (root/(name+'.json')).write_text(json.dumps(dual_cone[name]), encoding='utf-8')
            from msplatform.io.manifest_records import file_record as gas_file_record
            dual_cone['uniform_source_records'] = dict(
                spec=gas_file_record(root/'uniform_rear_gas_field.json','required_evidence'),
                interface=gas_file_record(root/'gas_field_interface.json','required_evidence'),
                environment=gas_file_record(root/'gas_environment.json','required_evidence'),
                geometry=gas_file_record(root/'resolved.json','required_evidence'))
            field, runtime_metadata = prepare_uniform_rear_gas_field(dual_cone['uniform_rear_gas_field'],
                interface=dual_cone['gas_field_interface'],
                environment_author=dual_cone['gas_environment'], geometry=dual_cone['resolved'],
                environment_record=dual_cone['uniform_source_records']['environment'],
                geometry_record=dual_cone['uniform_source_records']['geometry'],
                spec_record=dual_cone['uniform_source_records']['spec'],
                interface_record=dual_cone['uniform_source_records']['interface'])
            materialize_gas_runtime(field,root/'fixture-uniform.lua',root/'fixture-uniform-manifest.json',manifest_metadata=runtime_metadata)
            dual_cone['uniform_lua'] = (root/'fixture-uniform.lua').read_text(encoding='utf-8')
            from msplatform.components.ion_processor.native_geometry import native_projection
            from msplatform.adapters.simion.ip_geometry import render_gem as render_ip_gem
            ip_config = REPO_ROOT / 'src/msplatform/components/ion_processor/config'
            ip = {name: json.loads((ip_config/(name+'.json')).read_text(encoding='utf-8'))
                  for name in ('baseline', 'numerics', 'source', 'native_operating_point', 'acceptance', 'gas_environment')}
            from tests.components.ion_processor.test_electrode_contours import ElectrodeContourTests
            ip_contour_fixture = ElectrodeContourTests()
            ip_contour_fixture.setUp()
            ip['formed_contours'] = copy.deepcopy(ip_contour_fixture.c)
            from tests.components.ion_processor.test_functional import HS1_SOURCE_FIXTURE
            ip['preparation_config'] = {name: ip[name] for name in ('baseline', 'numerics', 'source', 'native_operating_point', 'acceptance', 'gas_environment')}
            ip['preparation_config'].update(source_profile='functional', source_authority_file='source.json')
            selected_hs1 = environment.get('MASS_SPECTROMETRY_INSTALLED_IP_HS1_SOURCE')
            hs1_bytes = Path(selected_hs1).read_bytes() if selected_hs1 else HS1_SOURCE_FIXTURE.encode('utf-8')
            ip['hs1_input_bytes_hex'] = hs1_bytes.hex()
            ip['hs1_input_kind'] = 'explicit_vendor_source' if selected_hs1 else 'inert_unit_fixture'
            ip['hs1_input_sha256'] = hashlib.sha256(hs1_bytes).hexdigest()
            from tests.components.ion_processor.test_functional import NativeFieldReferenceTests
            field_parent, _, field_model, field_family = NativeFieldReferenceTests().make_family_fixture(root / 'inert-ip-field-reference')
            ip['field_reference_parent'] = str(field_parent)
            ip['field_reference_model'] = field_model
            ip['gem_sha256'] = hashlib.sha256(render_ip_gem(native_projection(ip['baseline'], ip['numerics'])).encode()).hexdigest()
            ip['native_drive'] = (REPO_ROOT/'src/msplatform/adapters/simion/resources/native_drive.lua').read_text(encoding='utf-8')
            from msplatform.components.ion_processor.gas_regions import project_ip_baseline
            ip['model'] = dict(baseline=project_ip_baseline(ip['gas_environment'], ip['baseline']),
                               numerics=ip['numerics'], source=ip['source'],
                               native_operating_point=ip['native_operating_point'])
            ip['identities'] = {name: dict(path='inputs/'+name, bytes=1, sha256='A'*64)
                                for name in ('resolved_model', 'source_spec', 'release_csv')}
            from tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_paired_accelerator_static_field_prepare import PairedAcceleratorStaticFieldPrepareTests
            from msplatform.applications.paired_static_preparation import prepare as prepare_paired_field
            paired_request, paired_model, paired_reference = PairedAcceleratorStaticFieldPrepareTests()._request(root)
            (root/'paired-request.json').write_text(json.dumps(paired_request), encoding='utf-8')
            paired = dict(model_name=paired_model.name, reference=paired_reference,
                expected_plan=prepare_paired_field(root/'paired-request.json', root/'paired-expected',
                    prepared_model_path=paired_model, prepared_model_reference=paired_reference))
            # Construct real synthetic cases before author trees are taken offline.
            from tests.components.rf_multipole_ion_optics.analysis.test_same_solver_numerical_convergence import (
                SameSolverNumericalConvergenceTests, PORTABLE_INPUT_ROLES, PORTABLE_SIMION_OUTPUT_ROLES,
            )
            rfconv_oracle = json.loads((REPO_ROOT / 'tests/components/rf_multipole_ion_optics/fixtures/rf_convergence_old_witness.json').read_text(encoding='utf-8'))
            rfconv_project = REPO_ROOT / 'src/msplatform/components/rf_multipole'
            for rfconv_name, rfconv_hash in rfconv_oracle['authorities'].items():
                authority = _rf_convergence_witness_authority(rfconv_name)
                self.assertEqual(hashlib.sha256(authority.read_bytes()).hexdigest().lower(), rfconv_hash.lower())
            rfconv_policy = REPO_ROOT / 'src/msplatform/contracts/particle_count_policy.json'
            self.assertEqual(hashlib.sha256(rfconv_policy.read_bytes()).hexdigest().lower(), rfconv_oracle['policy_sha256'].lower())
            rfconv_fixture_root = root / 'rf-convergence-fixture'
            rfconv_fixture_root.mkdir()
            rfconv_class = SameSolverNumericalConvergenceTests
            rfconv_class.setUpClass()
            try:
                rfconv_builder = rfconv_class()
                rfconv_source_members = {}
                rfconv_source_names = {
                    'canonical10': 'official_100amu_2eV_n100_canonical.parquet',
                    'ion11': 'official_100amu_2eV_n100.ion',
                }
                for rfconv_kind, rfconv_name in rfconv_source_names.items():
                    rfconv_parent_name = rfconv_name.replace('_n100', '_n1000', 1)
                    rfconv_source_bytes = (rfconv_class.primary_bundle / rfconv_name).read_bytes()
                    rfconv_parent_bytes = (rfconv_class.primary_bundle / rfconv_parent_name).read_bytes()
                    if rfconv_kind == 'canonical10':
                        from msplatform.io.release_state_table import (
                            CANONICAL_COLUMNS, RELEASE_STATE_TABLE_FORMAT, read_release_state_table,
                        )
                        rfconv_small_rows = read_release_state_table(rfconv_class.primary_bundle / rfconv_name)
                        rfconv_large_rows = read_release_state_table(rfconv_class.primary_bundle / rfconv_parent_name)
                        self.assertEqual(len(rfconv_small_rows), 100)
                        self.assertEqual(len(rfconv_large_rows), 1000)
                        self.assertEqual(rfconv_small_rows, rfconv_large_rows[:100])
                        # Fingerprint source values before comparison, not from its output report.
                        def source_digest(data):
                            encoded = json.dumps(data, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
                            return hashlib.sha256(encoded).hexdigest().upper()
                        self.assertEqual(list(rfconv_small_rows[0].keys()), list(CANONICAL_COLUMNS))
                        self.assertEqual([row['particle_id'] for row in rfconv_small_rows], list(range(1,101)))
                        rfconv_typed_identity = dict(canonical_table_format=RELEASE_STATE_TABLE_FORMAT,
                            canonical_states_sha256=source_digest(rfconv_small_rows),
                            ordered_particle_ids_sha256=source_digest([row['particle_id'] for row in rfconv_small_rows]))
                    else:
                        self.assertEqual(len(rfconv_source_bytes.splitlines()), 100)
                        self.assertEqual(len(rfconv_parent_bytes.splitlines()), 1000)
                        self.assertEqual(rfconv_source_bytes, b''.join(rfconv_parent_bytes.splitlines(keepends=True)[:100]))
                    for name, file_name, data in (
                        (rfconv_kind, rfconv_name, rfconv_source_bytes),
                        (rfconv_kind+'_n1000_parent', rfconv_parent_name, rfconv_parent_bytes),
                    ):
                        rfconv_source_members[name] = dict(relative_path=file_name, bytes=len(data),
                            sha256=hashlib.sha256(data).hexdigest().upper())
                rfconv_pa_inventory = {}
                for length, suffix in enumerate(('.pa#', '.pa0', '.pa1', '.pa-surf'), start=10):
                    rfconv_pa_inventory['quad_monolithic'+suffix] = dict(bytes=length,
                        sha256=hashlib.sha256(b'A'*length).hexdigest().upper())
                rfconv_manifests = {}
                rfconv_input_roles = {
                    'SIMION': PORTABLE_INPUT_ROLES,
                    'COMSOL': [
                        role for role in PORTABLE_INPUT_ROLES if role not in ('mode', 'numerical_contract')
                    ] + ['scientific_mode', 'comsol_solver_numerics'],
                }
                rfconv_output_roles = {
                    'SIMION': PORTABLE_SIMION_OUTPUT_ROLES,
                    'COMSOL': {
                        'particle_state': 'particle_state.csv',
                        'solver_summary': 'solver_summary.json',
                    },
                }
                for rfconv_solver, rfconv_steps in (('SIMION', (40,80)), ('COMSOL', (80,160))):
                    rfconv_manifests[rfconv_solver] = []
                    for rfconv_index, rfconv_step in enumerate(rfconv_steps):
                        rfconv_id = ('baseline','refined')[rfconv_index]
                        rfconv_source = rfconv_builder.make_run(rfconv_fixture_root / ('raw-'+rfconv_solver), rfconv_id,
                            solver=rfconv_solver, steps=rfconv_step, handoff_ids=set(range(1,101)), bundle_root=rfconv_class.primary_bundle)
                        if rfconv_solver == 'SIMION':
                            rfconv_pa_files = {file.name: file.read_bytes()
                                               for file in (rfconv_source.parent / 'simion').glob('quad_monolithic.pa*')}
                            self.assertEqual(rfconv_pa_files, {name: b'A'*record['bytes']
                                                              for name, record in rfconv_pa_inventory.items()})
                        rfconv_target = rfconv_fixture_root / ('portable-'+rfconv_solver) / rfconv_id
                        rfconv_inputs = rfconv_input_roles[rfconv_solver]
                        rfconv_outputs = rfconv_output_roles[rfconv_solver]
                        rfconv_env = dict(os.environ, RF_REPO=str(REPO_ROOT), RF_PROJECT=str(rfconv_project),
                            RF_MANIFEST=str(rfconv_source), RF_DESTINATION=str(rfconv_target),
                            RF_INPUT_ROLES=json.dumps(rfconv_inputs), RF_OUTPUT_ROLES=json.dumps(rfconv_outputs))
                        rfconv_command = (". (Join-Path $env:RF_REPO 'src/msplatform/execution/resources/run_artifact_support.ps1');"
                            ". (Join-Path $env:RF_REPO 'src/msplatform/execution/resources/analysis_run_lifecycle.ps1');"
                            "$i=ConvertFrom-Json $env:RF_INPUT_ROLES;$o=ConvertFrom-Json $env:RF_OUTPUT_ROLES -AsHashtable;"
                            "$c=Copy-PortableRunManifestClosure -SourceManifest $env:RF_MANIFEST -Destination $env:RF_DESTINATION "
                            "-RequiredInputRoles $i -RequiredOutputRoles $o -BundleMetadataInputRole 'particle_bundle_metadata';$c.manifest")
                        rfconv_copy = subprocess.run(['pwsh','-NoProfile','-NonInteractive','-Command',rfconv_command],
                            cwd=REPO_ROOT,env=rfconv_env,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=60,check=False)
                        self.assertEqual(rfconv_copy.returncode,0,rfconv_copy.stdout+rfconv_copy.stderr)
                        rfconv_manifests[rfconv_solver].append(str((rfconv_target / 'run_manifest.json').resolve()))
            finally:
                rfconv_class.tearDownClass()
            rfconv_data = {}
            for rfconv_key, rfconv_path in {'contract':rfconv_project/'variants/quadrupole/config/same_solver_numerical_convergence.json',
                    'comsol_numerics':rfconv_project/'variants/quadrupole/config/comsol_solver_numerics.json',
                    'simion_numerics':rfconv_project/'variants/quadrupole/config/simion_solver_numerics.json',
                    'policy':rfconv_policy}.items():
                rfconv_copy_path = rfconv_fixture_root / (rfconv_key+'.json')
                shutil.copyfile(rfconv_path,rfconv_copy_path)
                rfconv_data[rfconv_key] = str(rfconv_copy_path)
            rfconv_fixture = dict(manifests=rfconv_manifests,data=rfconv_data,oracle=rfconv_oracle,
                                  source_members=rfconv_source_members,pa_inventory=rfconv_pa_inventory,
                                  typed_source_identity=rfconv_typed_identity)
            from tests.components.multi_reflection_tof.analysis.test_static_field_binding import IonProcessorNativeBindingTest
            mr_operator_root = root / 'mr-prepared-field-operator'
            mr_operator_root.mkdir()
            _, mr_operator_binding_path, _ = IonProcessorNativeBindingTest().fixture(mr_operator_root)
            # Existing five-species software fixture; preserve its explicit selected input bytes.
            from tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_peak_metrics import SourceMappingAndBootstrapTest
            tof_spectrum_root = root / 'tof-mass-spectrum-inputs'
            tof_spectrum_root.mkdir()
            tof_spectrum_mode, tof_spectrum_comsol, tof_spectrum_simion = SourceMappingAndBootstrapTest._mass_spectrum_inputs(tof_spectrum_root)
            # The retained oracle was captured with these exact geometry bytes.
            # Current detector numerics evolve independently of this old witness.
            import base64
            tof_spectrum_old_witness = json.loads((REPO_ROOT / 'tests/components/single_reflection_oa_tof_mass_analyzer/fixtures/tof_mass_spectrum_old_witness.json').read_text(encoding='utf-8'))
            tof_spectrum_geometry_record = tof_spectrum_old_witness['inputs']['resolved_geometry.json']
            tof_spectrum_geometry_bytes = base64.b64decode(tof_spectrum_geometry_record['base64'], validate=True)
            self.assertEqual(len(tof_spectrum_geometry_bytes), tof_spectrum_geometry_record['bytes'])
            self.assertEqual(hashlib.sha256(tof_spectrum_geometry_bytes).hexdigest(), tof_spectrum_geometry_record['sha256'])
            tof_spectrum_geometry = tof_spectrum_root / 'resolved_geometry.json'
            tof_spectrum_geometry.write_bytes(tof_spectrum_geometry_bytes)
            tof_spectrum_input_bytes = {path: path.read_bytes() for path in tof_spectrum_root.rglob('*') if path.is_file()}
            # Two independent inert RF-IP fields are published before author sources go offline.
            import runpy
            rf_ip_author_path = source / 'tests/contracts/test_support/rf_ip_inert_field.py'
            rf_ip_author = runpy.run_path(str(rf_ip_author_path))
            import importlib
            for module_name in ('tests.contracts.test_joint_ip_model', 'tests.contracts.test_simion_rf_fields',
                                'tests.contracts.test_simion_rf_prepared_model', 'tests.contracts.test_simion_rf_tracing',
                                'tests.contracts.test_simion_geometry_compiler', 'tests.contracts.test_simion_model_execution',
                                'tests.contracts.test_simion_prepared_model', 'tests.contracts.test_component_particle_state',
                                'tests.assembly.rf_ip.test_ip_compiler',
                                'tests.components.ion_processor.test_functional'):
                module = importlib.import_module(module_name)
                actual = Path(module.__file__).resolve()
                relative = Path(*module_name.split('.')).with_suffix('.py')
                self.assertEqual(actual.read_bytes(), (source / relative).read_bytes())
            rf_ip_fixtures = []
            for index in range(2):
                rf_ip_root = root / ('rf-ip-inert-' + str(index))
                rf_ip_root.mkdir()
                rf_ip_started = time.perf_counter_ns()
                rf_ip_fixtures.append(rf_ip_author['make_installed_fixture'](rf_ip_root))
                print('INSTALLED_SECTION_TIMING=' + json.dumps(dict(section='rf_ip_inert_field_fixture',
                    case=str(index), elapsed_ns=time.perf_counter_ns()-rf_ip_started, exception=False)), flush=True)
            # One freshly published inert sampled producer is shared read-only by both installed arms.
            from functools import partial
            from unittest.mock import patch
            from tests.contracts.test_support import ip_mr_sampled_field_fixture as ip_mr_fixture
            from msplatform.applications.ip_mr_fields import execute_ip_mr_sampled_fields
            from msplatform.execution.owner import run_managed_stage, standalone_native_store
            from msplatform.execution.completion import no_particle_batch_completion_api
            from msplatform.io.manifest_records import file_record
            from tests.components.ion_processor.test_functional import HS1_SOURCE_FIXTURE
            ip_mr_source=source/'tests/contracts/test_support/ip_mr_sampled_field_fixture.py'
            self.assertEqual(Path(ip_mr_fixture.__file__).read_bytes(),ip_mr_source.read_bytes())
            ip_mr_root=root/'ip-mr-shared-inert-producer';ip_mr_started=time.perf_counter_ns()
            with patch.dict(os.environ,{'MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN':''}), ip_mr_fixture.build_sampled_field_fixture(ip_mr_root, typed=True) as selected:
                ids=selected['expected_operation_ids'];limits=dict(wall_clock_seconds=120,transient_run_directory_bytes=16777216,process_tree_working_set_bytes=536870912,minimum_system_available_memory_bytes=1,compact_final_retained_bytes=16777216,automatic_retry_count=0)
                with ip_mr_fixture.inert_native_leaf([]), standalone_native_store(selected['artifact_store'],task_key='installed-sampled-field-producer',budget=16777216):
                    published=run_managed_stage(selected['context'],descriptor=dict(project='instrument_assembly',mode='sim',software=[]),run_id='20261114_000102__test__python__installed-sampled-fields',payload={'action':'solve_fields','model':selected['model_reference']},committed_new_bytes=16777216,commitment_inputs=[selected['budget']],retention=selected['retention'],expected_operation_ids=ids,operation_dependencies={name:[ids[i-1]] for i,name in enumerate(ids) if i},action=partial(execute_ip_mr_sampled_fields,model_reference=selected['model_reference'],scalar_field_basis=selected['scalar_field_basis'],priority_evidence=selected['priority_evidence'],limits=limits),action_record=file_record(Path(execute_ip_mr_sampled_fields.__code__.co_filename),'required_evidence'),source_references=selected['prepared']['source_references'],completion_api=no_particle_batch_completion_api)
                vendor=ip_mr_root/'installed_hs1_vendor.lua';vendor.write_text(HS1_SOURCE_FIXTURE,encoding='utf8',newline='\n')
                ctx=selected['context']
                # The same actual raw carrier product serves both installed arms.
                offline_policy=json.loads(ctx.stage_policy_path.read_text(encoding='utf8'))
                offline_policy['stages']['export_assembly_world_scalar']=copy.deepcopy(offline_policy['stages']['trace'])
                offline_stage=ip_mr_root/'offline_scalar_stage.json'
                offline_stage.write_text(json.dumps(offline_policy),encoding='utf8',newline='\n')
                ip_mr_installed_fixture=dict(reference={'manifest':published['manifest'],'product_id':'fields'},vendor_path=str(vendor),
                    artifact_root=str(selected['artifact_store'].root),
                    raw_scalar_reference=selected['scalar_field_basis']['samples']['carrier'],
                    offline_stage_policy_path=str(offline_stage),
                    context={name:str(getattr(ctx,name)) for name in ('workspace','powershell_executable','host_state_path','capacity_policy_path','stage_policy_path')})
            print('INSTALLED_SECTION_TIMING='+json.dumps(dict(section='ip_mr_shared_sampled_producer',case='both_arms',elapsed_ns=time.perf_counter_ns()-ip_mr_started,exception=False)),flush=True)
            from msplatform.storage import ArtifactStore
            from tests.contracts.test_simion_layout_registration import registered_layout_fixture
            current_layouts = {}
            for kind in ('rf_multipole_single_pa', 'oa_tof_four_slot'):
                layout_root = root / kind
                layout_root.mkdir()
                layout_reference = registered_layout_fixture(layout_root, ArtifactStore(layout_root/'store'), layout_kind=kind)
                current_layouts[kind] = json.loads(layout_reference.read_text(encoding='utf-8'))
            from tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_historical_simion_delivery import HistoricalSimionDeliveryTests
            delivery_fixture_root = root / 'historical-simion-delivery'
            delivery_stable, delivery_formal = HistoricalSimionDeliveryTests().fixture(delivery_fixture_root)
            gas_field_reference, gas_field_store_root = self.gas_field_probe_fixture(root)
            fixture = root / 'fixture.json'
            fixture.write_text(json.dumps(dict(repo_root=str(REPO_ROOT),
                                              retired_package_paths=RETIRED_PACKAGE_PATHS,
                                              author_source_roots=[str(REPO_ROOT)],
                                              composition=recipe, components=components,
                                              distribution_version=config['project']['version'],
                                              source=spec, expected_states=generate_release_states(spec),
                                              schemas=expected_schemas,
                                              contract_schemas=sorted(path.name for path in (REPO_ROOT/'src/msplatform/contracts/schemas').glob('*.schema.json')),
                                              provider_layout=provider_layout,
                                              rf_oa_layout=rf_oa_layout, neutral_state=neutral_state,
                                              standalone_contracts=standalone_contracts, dual_cone=dual_cone, ip=ip,
                                              paired_static=paired,
                                              current_layouts=current_layouts,
                                              oa_historical_simion_delivery=dict(root=str(delivery_fixture_root),stable=str(delivery_stable),formal=str(delivery_formal)),
                                              paired_pulse_analysis=self.paired_pulse_analysis_probe_fixture(root),
                                              single_reflection_workflow=self.single_reflection_workflow_probe_fixture(root),
                                              rf_ip_inert_fixtures=rf_ip_fixtures,
                                              ip_mr_installed_fixture=ip_mr_installed_fixture,
                                              gas_field_reference=gas_field_reference,
                                              gas_field_store_root=gas_field_store_root,
                                              tof_mass_spectrum_inputs=dict(mode=str(tof_spectrum_mode), comsol_dir=str(tof_spectrum_comsol), simion=str(tof_spectrum_simion), geometry=str(tof_spectrum_geometry)),
                                              tof_mass_spectrum_old_witness=tof_spectrum_old_witness,
                                              rf_event_old_capture=json.loads((REPO_ROOT / 'tests/components/rf_multipole_ion_optics/fixtures/rf_event_old_capture.json').read_text(encoding='utf-8')),
                                              ip_analyzer_old_witness=json.loads((REPO_ROOT / 'tests/components/ion_processor/fixtures/ip_analyzer_old_witness.json').read_text(encoding='utf-8')),
                                              ip_exporters_old_witness=decode_ip_exporters_witness((REPO_ROOT / 'tests/components/ion_processor/fixtures/ip_exporters_old_witness.json').read_bytes()),
                                              mr_measured_source_old_witness=json.loads((REPO_ROOT / 'tests/components/multi_reflection_tof/fixtures/mr_measured_source_old_witness.json').read_text(encoding='utf-8')),
                                              strict_json_old_witness=json.loads((REPO_ROOT / 'tests/contracts/fixtures/strict_json_old_witness.json').read_text(encoding='utf-8')),
                                              mr_prepared_field_old_witness=json.loads((REPO_ROOT / 'tests/components/multi_reflection_tof/fixtures/mr_prepared_field_old_witness.json').read_text(encoding='utf-8')),
                                              ion_reader_old_witness=json.loads((REPO_ROOT / 'tests/components/single_reflection_oa_tof_mass_analyzer/fixtures/ion_reader_old_witness.json').read_text(encoding='utf-8')),
                                              mr_interface_coverage_vectors=json.loads((REPO_ROOT / 'tests/components/multi_reflection_tof/fixtures/mr_interface_coverage_vectors.json').read_text(encoding='utf-8')),
                                              mr_prepared_field_operator_binding=str(mr_operator_binding_path),
                                              prepared_joint_admission=self.prepared_joint_admission_probe_fixture(root),
                                              single_reflection_historical_collection=self.single_reflection_historical_collection_probe_fixture(),
                                              single_reflection_continuation=self.single_reflection_continuation_probe_fixture(),
                                              recorded_joint_diagnostics=self.recorded_joint_diagnostics_probe_fixture(),
                                              comparison=self.comparison_probe_fixture(),
                                              oa_focus_analysis=self.oa_focus_analysis_probe_fixture(),
                                              collision_overlay_probe=self.collision_overlay_probe_fixture(root / 'collision-overlay'),
                                              detector_census_old_witness=json.loads((REPO_ROOT / 'tests/components/single_reflection_oa_tof_mass_analyzer/test_support/detector_census_old_witness.json').read_text(encoding='utf-8')),
                                              oa_mr_runtime_receipt=self.oa_mr_runtime_receipt_probe_fixture(root / 'oa-mr-receipt'),
                                              mr_public_provider=self.mr_public_provider_probe_fixture(),
                                              mr_interface=self.mr_interface_probe_fixture(),
                                              mr_backend_geometry=self.mr_backend_geometry_probe_fixture(),
                                              tof_budget=self.tof_budget_probe_fixture(),
                                              rf_finite_extraction=self.rf_finite_extraction_probe_fixture(),
                                              rf_l1_managed=self.rf_l1_managed_probe_fixture(root),
                                              rf_response_comparison=self.rf_response_comparison_probe_fixture(),
                                              rf_convergence=rfconv_fixture,
                                              reflectron_fit={**json.loads((REPO_ROOT / 'tests/components/single_reflection_oa_tof_mass_analyzer/fixtures/reflectron_fit_capture.json').read_text(encoding='utf-8')),
                                                  'analysis_sha256': hashlib.sha256((REPO_ROOT / 'src/msplatform/analysis/reflectron_voltage_fit.py').read_bytes()).hexdigest()},
                                              rf_transport_comparison=json.loads((REPO_ROOT / 'tests/components/rf_multipole_ion_optics/fixtures/rf_transport_comparison_old_witness.json').read_text(encoding='utf-8')),
                                              exported_axis_transport=self.exported_axis_transport_probe_fixture(),
                                              mr_cad_parts=self.mr_cad_parts_probe_fixture(),
                                              tof_kernel=self.tof_kernel_probe_fixture(),
                                              additional_blocked_source_roots=json.loads(environment.get('MASS_SPECTROMETRY_INSTALLED_CORE_BLOCKED_SOURCE_ROOTS', '[]')),
                                              scalar_adapter=scalar_adapter,
                                              mr_prism_phase=self.prism_phase_probe_fixture(),
                                              mr_stripe=self.stripe_probe_fixture(),
                                              mr_operating_pa=self.operating_pa_probe_fixture(),
                                              tof_acceptance_kernels=self.tof_acceptance_kernels_probe_fixture(),
                                              tof_workflow=self.tof_workflow_probe_fixture(root),
                                              native_path_powershell=shutil.which('pwsh'))), encoding='utf-8')
            probe_path = root / 'installed_scientific_probe.py'
            frozen_probe = source / 'tests/contracts/fixtures/installed_scientific_probe.py'
            self.assertEqual(frozen_probe.read_bytes(), INSTALLED_PROBE_PATH.read_bytes())
            shutil.copyfile(frozen_probe, probe_path)
            self.assertEqual(probe_path.read_bytes(), frozen_probe.read_bytes())
            frozen_test_source = source / 'tests/contracts/test_installed_scientific_core.py'
            self.assertEqual(frozen_test_source.read_bytes(), Path(__file__).read_bytes())
            isolated_probes = (
                'installed_strict_json_probe.py', 'installed_workbench_seed_probe.py',
                'installed_static_field_probe.py', 'installed_generic_geometry_probe.py',
                'installed_ip_mr_tracing_probe.py', 'rf_ip_installed_probe.py',
                'installed_observation_probe.py', 'installed_scientific_helpers_probe.py',
                'installed_trajectory_comparison_probe.py',
            )
            for name in isolated_probes:
                probe_bytes = (source / 'tests/contracts/fixtures' / name).read_bytes()
                (root / name).write_bytes(probe_bytes)
                self.assertEqual((root / name).read_bytes(), probe_bytes)
            for name in ('carrier_rf_pulse_scalar_owner_fixture.py', 'terminal_evidence_fixture.py'):
                helper_source = source / 'tests/contracts/test_support' / name
                shutil.copyfile(helper_source, root / name)
                self.assertEqual((root / name).read_bytes(), helper_source.read_bytes())
            rf_continuation_source = source / 'tests/contracts/test_support/installed_rf_continuation_probe.py'
            shutil.copyfile(rf_continuation_source, root / 'installed_rf_continuation_probe.py')
            self.assertEqual((root / 'installed_rf_continuation_probe.py').read_bytes(), rf_continuation_source.read_bytes())
            registered_component = source / 'tests/contracts/test_support/registered_component.py'
            shutil.copyfile(registered_component, root / 'installed_registered_component.py')
            self.assertEqual((root / 'installed_registered_component.py').read_bytes(), registered_component.read_bytes())
            # Resolve the canonical author fixture once; installed children receive only JSON.
            from tests.contracts import test_neutral_ip_primitives as neutral_ip_fixture
            from msplatform.io.file_identity import file_sha256
            neutral_ip_fixture.CanonicalIpNeutralTests.setUpClass()
            ip_case=neutral_ip_fixture.CanonicalIpNeutralTests(methodName='runTest')
            ip_geometry=ip_case.compile_complete(ip_case.assembly).frontend_geometry
            from tests.contracts.test_support.ip_mr_requests import authored_requests
            ip_requests = authored_requests(source)
            ip_recipe=ip_case.assembly.composition_plan['composition']
            ip_numerics={k:copy.deepcopy(ip_geometry[k]) for k in ('domain','pitch_mm','boundary','metal_witnesses','void_witnesses')}
            ip_numerics['representation']='neutral_world_collision'
            lua_fixture = source/'tests/contracts/test_support/ip_mr_inert_prefix.lua'
            self.assertEqual(lua_fixture.read_bytes(), (REPO_ROOT/'tests/contracts/test_support/ip_mr_inert_prefix.lua').read_bytes())
            ip_prefix=lua_fixture.read_text(encoding='utf8').replace('BG_INDEX','2')
            ip_input=dict(request=ip_requests['component_requests']['ion_processor'],composition=ip_recipe,numerics=ip_numerics,
                operating_point=json.loads((source/'src/msplatform/components/ion_processor/config/native_operating_point.json').read_text(encoding='utf8')),
                clock=dict(clock_epoch_id='instrument_clock_epoch_v1',authority_sha256=file_sha256(source/'src/msplatform/examples/instrument_epoch_v1.json')),lua_prefix=ip_prefix)
            (root/'installed_neutral_ip_fixture.json').write_text(json.dumps(ip_input),encoding='utf8')
            rf_ip_leaf = source / 'tests/contracts/test_support/rf_ip_inert_leaf.py'
            shutil.copyfile(rf_ip_leaf, root / rf_ip_leaf.name)
            self.assertEqual((root / rf_ip_leaf.name).read_bytes(), rf_ip_leaf.read_bytes())
            # Generate the existing public-tracing fixture from its actual author tests
            # before either source tree is moved offline; installed children only read JSON.
            for relative in ('tests/contracts/test_simion_tracing_execution.py',
                             'tests/assembly/single_reflection/test_single_reflection_program.py'):
                self.assertEqual((source / relative).read_bytes(), (REPO_ROOT / relative).read_bytes())
            from tests.contracts.test_simion_tracing_execution import PublicObservationTests
            observation_case = PublicObservationTests()
            try:
                observation_case.setUp()
                case = observation_case.case
                observation_fixture = dict(model=case.model.document, packet=case.packet, policy=case.policy,
                    numerics=case.numerics, observations=observation_case.observations,
                    field_numerics=case.case['numerics']['fields'])
                observation_fixture_path = root / 'installed_observation_fixture.json'
                with observation_fixture_path.open('x', encoding='utf-8', newline='\n') as stream:
                    json.dump(observation_fixture, stream, ensure_ascii=False, allow_nan=False, sort_keys=True)
                    stream.write('\n')
                observation_fixture_bytes = observation_fixture_path.read_bytes()
            finally:
                if hasattr(observation_case, 'case'):
                    observation_case.case.doCleanups()
                observation_case.doCleanups()
            reference_source = source / 'research/reference_trace/inputs/uniform_e.toml'
            self.assertEqual(reference_source.read_bytes(), (REPO_ROOT / 'research/reference_trace/inputs/uniform_e.toml').read_bytes())
            reference_fixture_bytes = reference_source.read_bytes()
            (root / 'installed_reference_uniform_e.toml').write_bytes(reference_fixture_bytes)
            # Remove both private author trees from their original locations;
            # the isolated probe also forbids reads from these and the live checkout.
            source.rename(root/'source-offline')
            (root/'sdist').rename(root/'sdist-offline')
            for index, (candidate, consumer) in enumerate(zip((wheel, rebuilt_wheel), consumers, strict=True)):
                consumer_python = str(consumer / python_name)
                self.run_command([consumer_python, '-m', 'pip', 'install', '--no-index', '--find-links', str(wheelhouse),
                                  '-c', str(REPO_ROOT / 'requirements-lock.txt'), str(candidate)],
                                 cwd=root, environment=environment, timeout=300)
                probe_environment = dict(environment, PATH=str(Path(consumer_python).parent))
                # Keep all software negatives under contended hosts; the previous
                # 900 s outer bound expired after completed RF owner checks.
                # Per-stage limits and their actual timings remain unchanged.
                result = self.run_command([consumer_python, '-I', str(probe_path), str(fixture), str(index)],
                                          cwd=root, environment=probe_environment, timeout=1800)
                self.assertIn('INSTALLED_REFERENCE_TRACING=PASS real_dop853=1 independent_e_oracle=1 complete_readback=1 reuse=1', result)
                self.assertIn('INSTALLED_REFERENCE_THREE_SPECIES=PASS ion_positive=1 ion_negative=1 electron=1 independent_e_oracle=1 cold_read=1', result)
                self.assertIn('INSTALLED_REFERENCE_VENDOR_ISOLATION=PASS', result)
                self.assertIn('INSTALLED_REFERENCE_ORIGINS=PASS', result)
                self.assertIn('INSTALLED_PUBLIC_RECORDED_BIRTH=PASS ids=1,2,3 origin_us=1.25 tamper_rejected=1 native=none', result)
                self.assertIn('INSTALLED_HISTORICAL_MASS_ANALYSIS=PASS real_store=1 cold_read=1 source_unchanged=1 no_native=1', result)
                self.assertIn('INSTALLED_HISTORICAL_FIELD_SWEEP=PASS cold_read=1 zero_hit=1 tamper_rejected=1 no_native=1', result)
                self.assertIn('MR_HISTORICAL_CAPTURE_INSTALLED=PASS frozen_bytes=1 read_only=1 no_source_producer=1', result)
                self.assertIn('INSTALLED_B_NATIVE_PREFLIGHT=PASS schema2=1 split_oa_tof=1 rf_split=1 retired_execution=1 native_run=0', result)
                self.assertIn('INSTALLED_B_CONTINUATION=PASS results_reader=1 missing_parent_rejected=1', result)
                self.assertIn('INSTALLED_B_MASS_SCAN=PASS source_batches=3,2 ids=1,2,3,4,5 charges=1,2 native_run=0', result)
                self.assertEqual((root / 'installed_reference_uniform_e.toml').read_bytes(), reference_fixture_bytes)
                self.assertIn('INSTALLED_RF_IP_TRACING_OWNER=PASS native=INERT ids=7,91', result)
                self.assertIn('INSTALLED_IP_MR_PUBLIC_ADMISSION=PASS basis=17 priority=5 negatives=3 owner=planning_only',result)
                self.assertIn('INSTALLED_GENERIC_REGISTERED_GEOMETRY=PASS instances=2 renamed=1 capability_rejected=1 pure_compile=1',result)
                self.assertIn('INSTALLED_GENERIC_STATIC_PLANNING=PASS groups=2 births=2 outside_refused=1 native=none',result)
                self.assertIn('INSTALLED_GENERIC_DYNAMIC=PASS model=rf_pulse basis=compiled lua=api_stub missing_resource=refused restored=1 native=none', result)
                print('INSTALLED_CORE_EVIDENCE=' + result.strip())
                observation = self.run_command([consumer_python, '-I', '-B', str(root / 'installed_observation_probe.py'),
                    str(root / 'installed_observation_fixture.json'),
                    json.dumps([str(REPO_ROOT), str(root / 'source-offline'), str(root / 'sdist-offline')])],
                    cwd=root, environment=probe_environment, timeout=120)
                self.assertIn('INSTALLED_PUBLIC_OBSERVATION=PASS valid=1 default=1 invalid=4 eligible_units=1 missing_module=1 collection=1 missing_parser=1 static_render=1 static_collection=1', observation)
                self.assertEqual((root / 'installed_observation_fixture.json').read_bytes(), observation_fixture_bytes)
                self.assertTrue(all(path.read_bytes() == data for path, data in tof_spectrum_input_bytes.items()))
            _verify_source_snapshot(self, REPO_ROOT, root / 'source-offline', checkout_before, source_inventory)
            if retained:
                files = []
                for label, artifact in (('wheel', wheel), ('sdist', sdist), ('sdist-rebuilt-wheel', rebuilt_wheel)):
                    destination = retained / label / artifact.name
                    destination.parent.mkdir()
                    shutil.copyfile(artifact, destination)
                    files.append(dict(kind=label, path=str(destination), bytes=destination.stat().st_size,
                        sha256=hashlib.sha256(destination.read_bytes()).hexdigest()))
                actual_source = root / 'source-offline'
                source_files = [actual_source / name for name in ('pyproject.toml', 'requirements-lock.txt',
                                'requirements-cad-step-lock.txt', 'README.md') if (actual_source / name).is_file()]
                source_files.extend(actual_source / 'tests/contracts/fixtures' / name for name in (*isolated_probes, 'installed_scientific_probe.py'))
                source_files.extend(actual_source / name for name in (
                    'tests/contracts/test_support/installed_rf_continuation_probe.py',
                    'tests/contracts/test_support/carrier_rf_pulse_scalar_owner_fixture.py',
                    'tests/contracts/test_support/terminal_evidence_fixture.py',
                    'tests/contracts/test_carrier_rf_pulse_scalar_binding.py',
                    'tests/contracts/test_simion_tracing_execution.py',
                    'tests/contracts/test_support/ip_mr_inert_prefix.lua',
                    'tests/contracts/test_public_recorded_birth.py',
                    'tests/assembly/single_reflection/test_single_reflection_geometry.py',
                    'tests/contracts/test_support/rf_ip_inert_field.py',
                    'tests/contracts/test_support/rf_ip_inert_leaf.py',
                    'tests/contracts/test_support/registered_component.py',
                    'tests/contracts/test_support/ip_mr_sampled_field_fixture.py',
                    'tests/contracts/test_rf_ip_composed.py',
                    'tests/contracts/test_joint_ip_model.py',
                    'tests/contracts/test_simion_rf_fields.py',
                    'tests/contracts/test_simion_rf_prepared_model.py',
                    'tests/contracts/test_simion_rf_tracing.py',
                    'tests/contracts/test_simion_geometry_compiler.py',
                    'tests/contracts/test_simion_model_execution.py',
                    'tests/contracts/test_simion_prepared_model.py',
                    'tests/contracts/test_component_particle_state.py',
                    'tests/assembly/rf_ip/test_ip_compiler.py',
                    'tests/components/ion_processor/test_functional.py',
                    'tests/contracts/test_simion_tracing_execution.py',
                    'tests/assembly/single_reflection/test_single_reflection_program.py',
                    'tests/contracts/test_installed_scientific_core.py',
                    'research/reference_trace/inputs/uniform_e.toml'))
                source_files.extend(path for path in (actual_source / 'src').rglob('*') if path.is_file())
                source_records = [dict(path=path.relative_to(actual_source).as_posix(), bytes=path.stat().st_size,
                    sha256=hashlib.sha256(path.read_bytes()).hexdigest()) for path in sorted(source_files)]
                report = dict(status='success', purpose='ordinary_installation_acceptance',
                    test_source_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                    artifacts=files, actual_build_source=source_records)
                (retained / 'acceptance.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
                print('INSTALLED_CORE_RETAINED=' + json.dumps(report))


if __name__ == '__main__':
    unittest.main()
