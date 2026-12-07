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


def _publish_ci_installed_failure(root, directory, reference_only, error):
    """Project allowlisted structured diagnostics; never publish the retained tree."""
    import stat

    scope = 'reference' if reference_only else 'ordinary'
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
def retained_installed_workspace(*, reference_only=False):
    """Keep the complete installed tree after any incomplete acceptance."""
    failure_root = os.environ.get('MASS_SPECTROMETRY_INSTALLED_CORE_CI_FAILURE_ROOT')
    root = Path(failure_root).resolve(strict=True) if failure_root else None
    directory = Path(tempfile.mkdtemp(prefix='installed-scientific-core-', dir=root)).resolve()
    try:
        yield directory
    except BaseException as error:
        if root is not None:
            try:
                _publish_ci_installed_failure(root, directory / 'ci-diagnostics', reference_only, error)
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
_INSTALLED_IMPORT_CHECKS = r"""
import copy
import importlib.util

def installed_find_spec(name):
    try:
        return importlib.util.find_spec(name)
    except ModuleNotFoundError as error:
        if error.name and (name == error.name or name.startswith(error.name + '.')):
            return None
        raise

def installed_missing_module(name):
    return installed_find_spec(name) is None
"""


def _reference_probe_source() -> str:
    areas = (
        "REFERENCE_TRACING", "B_NATIVE_PREFLIGHT", "HISTORICAL_MASS_ANALYSIS", "HISTORICAL_FIELD_ANALYSIS",
    )
    sections = [
        INSTALLED_PROBE.split(f"# {area}_INSTALLED_BEGIN\n", 1)[1].split(f"# {area}_INSTALLED_END", 1)[0]
        for area in areas
    ]
    prelude = r"""import hashlib, json, math, os, pathlib, subprocess, sys, sysconfig, time
from contextlib import contextmanager
import numpy as np
root = pathlib.Path.cwd()
blocked = [pathlib.Path(value).resolve() for value in json.loads(sys.argv[1])]
def deny_author(event, args):
    if event == 'open' and args and isinstance(args[0], (str, bytes)):
        path = pathlib.Path(os.fsdecode(args[0])).resolve()
        if any(path.is_relative_to(item) for item in blocked):
            raise AssertionError('installed action accessed an author tree: ' + str(path))
sys.addaudithook(deny_author)
@contextmanager
def section_timing(section, case):
    start = time.perf_counter_ns()
    try:
        yield
    finally:
        print('INSTALLED_SECTION_TIMING='+json.dumps(dict(section=section, case=case, elapsed_ns=time.perf_counter_ns()-start)), flush=True)
"""
    origins = r"""
import msplatform.fields, msplatform.physics, msplatform.inputs.tracing_author, msplatform.results.particle_data
import msplatform.storage, msplatform.tracing, msplatform.compute.reference_trace
purelib = pathlib.Path(sysconfig.get_path('purelib')).resolve()
for name in ('msplatform.fields', 'msplatform.physics', 'msplatform.inputs.tracing_author', 'msplatform.results.particle_data',
             'msplatform.storage', 'msplatform.tracing', 'msplatform.compute.reference_trace', 'msplatform.compute.api'):
    assert pathlib.Path(sys.modules[name].__file__).resolve().is_relative_to(purelib), name
print('INSTALLED_REFERENCE_ORIGINS=PASS', flush=True)
"""
    return _INSTALLED_IMPORT_CHECKS + prelude + "".join(sections) + origins


INSTALLED_PROBE = _INSTALLED_IMPORT_CHECKS + r'''
import base64, copy, csv, hashlib, importlib, importlib.metadata, json, math, os, pathlib, shutil, subprocess, sys, sysconfig

from contextlib import contextmanager
import time

@contextmanager
def section_timing(section, case):
    started = time.perf_counter_ns()
    try:
        yield
    finally:
        try:
            print('INSTALLED_SECTION_TIMING='+json.dumps(dict(section=section, case=case,
                elapsed_ns=time.perf_counter_ns()-started, exception=sys.exc_info()[0] is not None)), flush=True)
        except BaseException:
            pass  # Timing output must never mask the observed operation.

@contextmanager
def temporarily_hide_selected(path, held):
    path.rename(held)
    try:
        yield
    finally:
        held.rename(path)


def installed_author_guard(*, legacy_path_message=False):
    """Build the same checkout guard for an isolated child's argv[1] roots."""
    return r"""blocked=[pathlib.Path(p).resolve() for p in json.loads(sys.argv[1])]
def deny(event,args):
 if event=='open' and args and isinstance(args[0],(str,bytes)):
  p=pathlib.Path(os.fsdecode(args[0])).resolve()
  if any(p.is_relative_to(b) for b in blocked): raise AssertionError(PATH_MESSAGE)
sys.addaudithook(deny)
class Deny(importlib.abc.MetaPathFinder):
 def find_spec(self,fullname,path=None,target=None):
  if fullname.split('.')[0] in {'common','projects','integrations'}: raise AssertionError(IMPORT_MESSAGE)
sys.meta_path.insert(0,Deny())
""".replace('PATH_MESSAGE', "'author path accessed'" if legacy_path_message else "'author access: '+str(p)").replace(
        'IMPORT_MESSAGE', "'author import '+fullname" if legacy_path_message else "'author import: '+fullname")


import numpy as np
from urllib.parse import urljoin
from msplatform.particle_release.release import generate_release_states, materialize_release, validate_materialized_release
from msplatform.assembly.resolve_assembly import compile_assembly_layout, derive_assembly_scope
from msplatform.applications.assembly import compile_assembly_files, verify_assembly_plan_file
from msplatform.analysis.peak_metrics import AnalysisSettings, compute_time_peak_metrics
from msplatform.analysis.peak_metrics import compute_nominal_mass_peak_metrics
from msplatform.analysis.spectra.widths import half_height_width
from msplatform.analysis.particle_census import partition_cohort, subset_efficiency
from msplatform.analysis.pulse_selection import select_actual_occupancy_pulse
from msplatform.adapters.simion.standalone_pa_composition import PaHeader, compose_standalone_pa, read_pa_header, validate_standalone_pa_payload
from msplatform.contracts.particle_state import write_component_particle_state_csv, load_component_particle_state_csv
from msplatform.assembly.electrode_binding import validate_electrode_bindings, ElectrodeKey
from msplatform.contracts import machine_contracts
from msplatform import execution
from msplatform.adapters.simion import rf_observations as rf_observation_adapter
from msplatform.applications import rf_observations as rf_observation_application

root = pathlib.Path.cwd()

# Read the explicit CSV ABI used by the retained SIMION source adapters.
from msplatform.results.recorded_source_state import load_initial_state
source_record_probe = root / "installed_initial_state.csv"
source_record_probe.write_text("particle_id,instrument_time_us,velocity_x_m_s,velocity_y_m_s,velocity_z_m_s\n"
                               "37,0,1000,-250,0\n7,12.5,-125,2000,3.5\n", encoding="utf-8-sig")
source_record_bytes = source_record_probe.read_bytes()
assert load_initial_state(source_record_probe) == ([0., 12.5], [37, 7], [[1., -.25, 0.], [-.125, 2., .0035]])
assert source_record_probe.read_bytes() == source_record_bytes
assert load_initial_state.__module__ == "msplatform.results.recorded_source_state"
deployment = dict(schema_version=1, role='execution_environment',
    tools={'python': sys.executable, 'powershell': 'explicit-pwsh.exe'},
    policy={'host_state_path': 'shared-host.sqlite3'},
    profiles={'standard': {'stage_policy_path': 'stages.json',
        'overrides': {'export_cad': {'limits': {'wall_clock_seconds': 700}}}}})
stage = dict(limits=dict(wall_clock_seconds=600, transient_run_directory_bytes=104857600,
    process_tree_working_set_bytes=4294967296, minimum_system_available_memory_bytes=1073741824,
    compact_final_retained_bytes=104857600, automatic_retry_count=0),
    artifact_retention={'policy_version': 1, 'class': 'solver_review', 'reason': 'Installed deployment probe'})
(root/'machine.json').write_text(json.dumps(deployment), encoding='utf-8')
(root/'stages.json').write_text(json.dumps(dict(schema_version=1, role='execution_stage_policy',
    stages={'export_cad': stage})), encoding='utf-8')
environment = execution.load_environment(root/'machine.json', workspace=root/'machine-study',
    profile='standard', overrides={'export_cad': {'limits': {'wall_clock_seconds': 900}}})
from msplatform.execution.stage_policy import read_stage_policy
assert read_stage_policy(environment, 'export_cad')[0]['limits']['wall_clock_seconds'] == 900
assert environment.environment['profile'] == 'standard'
assert environment.host_state_path == root/'shared-host.sqlite3'
assert environment.powershell_executable == root/'explicit-pwsh.exe'
assert environment.workspace == root/'machine-study'
assert not environment.workspace.exists()
fixture = json.loads(pathlib.Path(sys.argv[1]).read_text(encoding='utf-8'))
# Both wheel and sdist probes enforce the same explicit retired-root boundary.
installed_retirement_root = pathlib.Path(sysconfig.get_path('purelib')).resolve()
for retired_path in fixture['retired_package_paths']:
    assert not (installed_retirement_root / retired_path.rstrip('/')).exists(), retired_path
for retired_owner in ('msplatform.backends', 'msplatform.recipes', 'msplatform.workflows', 'msplatform.exporters'):
    assert installed_missing_module(retired_owner), retired_owner
for retired_stem in ('backends', 'recipes', 'workflows', 'exporters'):
    assert not list((installed_retirement_root/'msplatform').glob(retired_stem+'*')), retired_stem
for worker in ('_rf_mass_filter_evaluation_worker', '_rf_mass_filter_l1_worker',
               '_rf_mass_scan_source_worker', '_rf_simion_mass_filter_evaluation_worker'):
    current = 'msplatform.applications.' + worker
    active = installed_find_spec(current)
    assert active is not None and pathlib.Path(active.origin).resolve().is_relative_to(installed_retirement_root), current
    retired = 'msplatform.execution.' + worker
    negative = subprocess.run([sys.executable, '-I', '-B', '-m', retired, '--help'],
                              cwd=root, capture_output=True, timeout=30)
    assert negative.returncode != 0 and b'No module named' in negative.stderr, retired
assert not root.is_relative_to(pathlib.Path(fixture['repo_root']))
blocked_source_roots = [pathlib.Path(fixture['repo_root']).resolve(),
                       (root/'source-offline').resolve(), (root/'sdist-offline').resolve()]
blocked_source_roots.extend(pathlib.Path(value).resolve() for value in fixture.get('additional_blocked_source_roots', []))
blocked_source_roots.extend(pathlib.Path(value).resolve() for value in fixture.get('author_source_roots', []))
def reject_author_files(event, arguments):
    if event == 'open' and arguments and isinstance(arguments[0], (str, bytes)):
        candidate = pathlib.Path(os.fsdecode(arguments[0])).resolve()
        if any(candidate.is_relative_to(source) for source in blocked_source_roots):
            raise AssertionError('installed action accessed an author tree: ' + str(candidate))
sys.addaudithook(reject_author_files)
import importlib.abc
class RejectRepositoryImports(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in {'common','projects','integrations'}:
            raise AssertionError('installed action imported a repository owner: ' + fullname)
sys.meta_path.insert(0, RejectRepositoryImports())
# REFERENCE_TRACING_INSTALLED_BEGIN
with section_timing('reference_tracing', sys.argv[2]):
    from msplatform.compute.api import ReferenceTraceRequest, calculate
    from msplatform.inputs.tracing_author import read_trace_author as reference_load, bind_native_trace_author
    from msplatform.results.particle_data import read_particle_data as reference_read
    reference_recipe = root / 'installed_reference_uniform_e.toml'
    reference_artifacts = root / ('reference-artifacts-' + sys.argv[2])
    reference_console = pathlib.Path(sys.executable).parent / ('msplatform.exe' if os.name == 'nt' else 'msplatform')
    assert reference_console.is_file(), reference_console
    reference_env = {k: v for k, v in os.environ.items() if k.upper() not in {'PYTHONPATH', 'PYTHONHOME'}}
    def reference_command(command):
        result = subprocess.run(command, cwd=root, env=reference_env, capture_output=True,
                                text=True, encoding='utf-8', timeout=60, check=False)
        assert result.returncode == 0, (command, result.stdout, result.stderr)
        return result.stdout
    assert 'validate' in reference_command([str(reference_console), '--help'])
    reference_resolved = json.loads(reference_command([str(reference_console), 'validate', str(reference_recipe)]))
    reference_module = json.loads(reference_command([sys.executable, '-I', '-m', 'msplatform',
                                                     'validate', str(reference_recipe)]))
    assert reference_module == reference_resolved == reference_load(reference_recipe).to_dict()
    # Exercise the public batch entry in each ordinary installed distribution.
    batch_parameters = root / ('reference-batch-' + sys.argv[2] + '.toml')
    batch_parameters.write_text('base = "installed_reference_uniform_e.toml"\n[parameters]\nmode = "zip"\n'
        '[parameters.axes]\n"initial_states.0.velocity_m_s" = [[5000.0, 0.0, 0.0], [10000.0, 0.0, 0.0]]\n'
        '"numerics.end_time_s" = [0.000001, 0.0000005]\n', encoding='utf-8')
    batch_author = reference_recipe.read_bytes()
    batch_parameter_bytes = batch_parameters.read_bytes()
    batch_results = json.loads(reference_command([str(reference_console), 'run-batch', str(batch_parameters),
        '--artifact-root', str(root / ('reference-batch-artifacts-' + sys.argv[2]))]))
    assert len(batch_results) == 2
    for ordinal, (result, velocity, end_time) in enumerate(zip(batch_results, (5000.0, 10000.0), (1e-6, 5e-7), strict=True), 1):
        source = result['provenance']['input_sources']
        assert source == dict(ordinal=ordinal, mode='zip',
            parameters_sha256=hashlib.sha256(batch_parameter_bytes).hexdigest().upper(),
            base_author_sha256=hashlib.sha256(batch_author).hexdigest().upper())
        assert result['provenance']['author_sha256'] is None
        resolved = json.loads((pathlib.Path(result['run_path']) / 'resolved.json').read_text(encoding='utf-8'))
        expected = copy.deepcopy({key: value for key, value in reference_resolved.items()
                                  if key not in {'assembly', 'label', 'input_id'}})
        expected['initial_states'][0]['velocity_m_s'] = [velocity, 0.0, 0.0]
        expected['numerics']['end_time_s'] = end_time
        assert resolved == expected
        data = reference_read(pathlib.Path(result['run_path']))
        assert len(data['initial_states']) == len(data['terminal_states']) == 1
        initial, terminal = data['initial_states'][0], data['terminal_states'][0]
        assert terminal['particle_id'] == initial['particle_id']
        elapsed = terminal['time_s'] - initial['time_s']
        assert initial['velocity_m_s'][0] == velocity
        assert abs(terminal['time_s'] - end_time) < 1e-15
        acceleration = initial['charge_c'] * reference_resolved['field_source']['electric_field_v_m'][0] / initial['mass_kg']
        assert abs(terminal['velocity_m_s'][0] - (velocity + acceleration * elapsed)) < 1e-7
        expected_position = initial['position_m'][0] + velocity * elapsed + .5 * acceleration * elapsed**2
        assert abs(terminal['position_m'][0] - expected_position) < 1e-10
    assert reference_recipe.read_bytes() == batch_author
    assert batch_parameters.read_bytes() == batch_parameter_bytes
    direct_reference = ReferenceTraceRequest({key: value for key, value in reference_resolved.items()
                                             if key not in {'assembly', 'label', 'input_id'}})
    # Run the real reference calculation and cold reader with native process creation,
    # registry/SDK activation and commercial executable discovery unavailable.
    from unittest.mock import patch as reference_patch
    from msplatform.applications.tracing import inspect_results as reference_inspect
    from msplatform.compute.trace_input import validate_trace_path as reference_validate

    def reject_vendor_attempt(*args, **kwargs):
        raise AssertionError("an open reference operation touched external host tooling")

    class RejectCommercialSdk(importlib.abc.MetaPathFinder):
        def find_spec(self, fullname, path=None, target=None):
            if fullname.split('.')[0] in {'win32com', 'pythoncom', 'matlab', 'mph'}:
                reject_vendor_attempt()

    def guard_executable_probe(method):
        def check(path, *args, **kwargs):
            if path.name.casefold() in {'simion.exe', 'comsol.exe', 'comsolbatch.exe',
                                        'matlab.exe', 'sldworks.exe'}:
                reject_vendor_attempt()
            return method(path, *args, **kwargs)
        return check

    sdk_guard = RejectCommercialSdk()
    sys.meta_path.insert(0, sdk_guard)
    direct_root = root / ('reference-direct-' + sys.argv[2])
    try:
        with reference_patch('subprocess.Popen', side_effect=reject_vendor_attempt), \
             reference_patch.object(pathlib.Path, 'is_file', guard_executable_probe(pathlib.Path.is_file)), \
             reference_patch.object(pathlib.Path, 'exists', guard_executable_probe(pathlib.Path.exists)):
            assert reference_validate(reference_recipe) == reference_resolved
            direct_result = calculate(direct_reference, artifact_root=direct_root)
            direct_cold = reference_inspect(direct_result['run_id'], artifact_root=direct_root)
            assert direct_cold['summary'] == direct_result['summary']
    finally:
        sys.meta_path.remove(sdk_guard)
    print('INSTALLED_REFERENCE_VENDOR_ISOLATION=PASS', flush=True)
    assert direct_result['summary']['census']['counts']['detected'] == 1
    assert direct_result['provenance']['author_sha256'] is None
    assert not (pathlib.Path(direct_result['run_path']) / 'author.toml').exists()
    assert installed_find_spec('msplatform.workflows.reference_tracing') is None
    reference_run_command = [str(reference_console), 'run', str(reference_recipe), '--artifact-root', str(reference_artifacts)]
    reference_first = json.loads(reference_command(reference_run_command))
    reference_second = json.loads(reference_command(reference_run_command))
    assert reference_first['run_id'] != reference_second['run_id']
    assert not reference_first['provenance']['field']['reused']
    assert all(not row['reused'] for row in reference_first['provenance']['batches'])
    assert reference_second['provenance']['field']['reused']
    assert all(row['reused'] for row in reference_second['provenance']['batches'])
    reference_inspected = json.loads(reference_command([str(reference_console), 'results', 'inspect',
        reference_first['run_id'], '--artifact-root', str(reference_artifacts)]))
    assert reference_inspected['summary'] == reference_first['summary']
    assert reference_inspected['summary']['execution_status'] == 'succeeded'
    assert reference_inspected['summary']['data_integrity']['status'] == 'complete'
    assert reference_inspected['summary']['census']['mother_count'] == 1
    assert reference_inspected['summary']['census']['counts']['detected'] == 1
    reference_run_path = pathlib.Path(reference_inspected['run_path'])
    reference_author = reference_recipe.read_bytes()
    assert (reference_run_path / 'author.toml').read_bytes() == reference_author
    assert reference_inspected['provenance']['author_sha256'] == hashlib.sha256(reference_author).hexdigest().upper()
    assert json.loads((reference_run_path / 'resolved.json').read_text(encoding='utf-8')) == reference_resolved
    assert reference_load(reference_run_path / 'author.toml').to_dict() == reference_resolved
    reference_data = reference_read(pathlib.Path(reference_inspected['run_path']))
    assert len(reference_data['initial_states']) == len(reference_data['terminal_states']) == len(reference_data['events']) == 1
    reference_initial = reference_data['initial_states'][0]
    reference_terminal = reference_data['terminal_states'][0]
    reference_event = reference_data['events'][0]
    reference_surface = reference_resolved['surfaces'][0]
    assert reference_terminal['particle_id'] == reference_event['particle_id'] == reference_initial['particle_id']
    assert reference_terminal['physical_outcome'] == 'detected'
    assert reference_event['surface_id'] == reference_surface['surface_id']
    reference_acceleration = reference_initial['charge_c'] * reference_resolved['field_source']['electric_field_v_m'][0] / reference_initial['mass_kg']
    reference_distance = reference_surface['position_m'] - reference_initial['position_m'][0]
    reference_velocity = reference_initial['velocity_m_s'][0]
    reference_elapsed = 2 * reference_distance / (reference_velocity + math.sqrt(reference_velocity**2 + 2*reference_acceleration*reference_distance))
    reference_expected_time = reference_initial['time_s'] + reference_elapsed
    assert abs(reference_event['time_s'] - reference_expected_time) < 5e-15
    assert abs(reference_terminal['position_m'][0] - reference_surface['position_m']) < 1e-10
    reference_track = reference_data['trajectories']
    reference_dt = reference_track['time_s'] - reference_initial['time_s']
    reference_x = reference_initial['position_m'][0] + reference_velocity*reference_dt + .5*reference_acceleration*reference_dt**2
    assert np.max(np.abs(reference_track['position_m'][:, 0] - reference_x)) < 1e-10
    assert int(reference_track['particle_id'][0]) == reference_initial['particle_id']
    from msplatform.physics import ELECTRON_CONSTANTS
    from importlib.resources import files as reference_files
    assert hashlib.sha256(reference_files('msplatform.physics').joinpath('data/electron.json').read_bytes()).hexdigest() == ELECTRON_CONSTANTS['dataset_sha256'].lower()
    three_author = reference_recipe.read_text(encoding='utf-8')
    species_start = three_author.index('[[species]]')
    particle_end = three_author.index('[numerics]')
    three_species = ''.join(f"""[[species]]
species_id = "{name}"
species_kind = "{kind}"
mass_kg = {mass!r}
charge_state = {charge}

""" for name, kind, mass, charge in (
        ('positive_ion', 'ion', reference_initial['mass_kg'], 1),
        ('negative_ion', 'ion', reference_initial['mass_kg'], -1),
        ('electron', 'electron', ELECTRON_CONSTANTS['mass_kg'], -1)))
    three_particles = ''.join(f"""[[initial_states]]
particle_id = {pid}
species_id = "{name}"
position_m = [0.0, 0.0, 0.0]
velocity_m_s = [0.0, 0.0, 0.0]
time_s = 0.0
weight = {weight}

""" for pid, name, weight in ((1, 'positive_ion', 2.0), (2, 'negative_ion', 0.5), (3, 'electron', 4.0)))
    three_author = three_author[:species_start] + three_species + three_particles + three_author[particle_end:]
    three_author = three_author.replace('[2000.0, 0.0, 0.0]', '[1.0, 0.0, 0.0]').replace(
        'end_time_s = 0.000001', 'end_time_s = 1e-9').replace('max_step_s = 1e-8', 'max_step_s = 1e-10')
    three_path = root / ('reference-three-' + sys.argv[2] + '.toml')
    three_path.write_text(three_author, encoding='utf-8')
    three_run = json.loads(reference_command([str(reference_console), 'run', str(three_path),
                                               '--artifact-root', str(reference_artifacts)]))
    three_data = reference_read(pathlib.Path(three_run['run_path']))
    assert [row['species_kind'] for row in three_data['metadata']['species']] == ['ion', 'ion', 'electron']
    assert [row['weight'] for row in three_data['initial_states']] == [2.0, 0.5, 4.0]
    for initial, terminal in zip(three_data['initial_states'], three_data['terminal_states'], strict=True):
        acceleration = initial['charge_c'] / initial['mass_kg']
        expected_position = .5 * acceleration * terminal['time_s']**2
        assert math.isclose(terminal['position_m'][0], expected_position, rel_tol=1e-10, abs_tol=1e-16)
        assert math.isclose(terminal['velocity_m_s'][0], acceleration * terminal['time_s'], rel_tol=1e-10, abs_tol=1e-10)
    print('INSTALLED_REFERENCE_THREE_SPECIES=PASS ion_positive=1 ion_negative=1 electron=1 independent_e_oracle=1 cold_read=1', flush=True)
    print('INSTALLED_REFERENCE_TRACING=PASS real_dop853=1 independent_e_oracle=1 complete_readback=1 reuse=1 author_snapshot=1', flush=True)
    print('REFERENCE_RESULT=' + json.dumps({'run_id': reference_first['run_id'],
        'author_sha256': reference_inspected['provenance']['author_sha256'],
        'event_time_s': reference_event['time_s'], 'samples': len(reference_track['time_s']),
        'event_error_s': abs(reference_event['time_s'] - reference_expected_time),
        'max_position_error_m': float(np.max(np.abs(reference_track['position_m'][:, 0] - reference_x)))}), flush=True)
# REFERENCE_TRACING_INSTALLED_END
# B_NATIVE_PREFLIGHT_INSTALLED_BEGIN
with section_timing('b_native_preflight', sys.argv[2]):
    import importlib.util
    from importlib.resources import files as installed_files
    from msplatform import assembly as installed_assembly, components as installed_components, examples as installed_examples
    from msplatform.adapters import simion as installed_simion
    from msplatform.contracts.machine_contracts import ContractError as InstalledContractError
    from msplatform.inputs.tracing_author import read_trace_author as installed_load_recipe
    from msplatform.particle_release.authoring import prepare_mass_scan as installed_prepare_mass_scan
    assert installed_missing_module('msplatform.workflows.mass_scan')
    from msplatform.applications.native_tracing import preflight_native as installed_preflight
    from msplatform.inputs.native_trace_request import NativeTraceRequest as InstalledNativeTraceRequest
    assert installed_missing_module('msplatform.recipes.native')
    installed_expected = json.loads((root / 'installed_b_resource_hashes.json').read_text(encoding='utf-8'))
    installed_package = installed_files('msplatform.examples')
    installed_purelib = pathlib.Path(sysconfig.get_path('purelib')).resolve()
    for module_name, symbols in {
        'msplatform.applications.historical_oa_focus_receipt': ('read_historical_oa_mr_receipt',),
        'msplatform.applications.rf_simion_source': ('render_canonical_source',),
        'msplatform.adapters.simion.rf_source_projection': ('render_canonical_rows',),
        'msplatform.adapters.simion.rf_ion11_source': ('render_ion11_fly2', 'render_ion11_source_states'),
        'msplatform.applications.oa_focus_results': ('publish_focus_analysis', 'guard_focus_original_birth'),
        'msplatform.results.oa_focus': ('guard_focus_analysis',),
        'msplatform.compute.oa_focus': ('FocusTraceAnalysisRequest', 'FocusAdjustmentStepRequest', 'FocusMrHandoffRequest'),
        'msplatform.applications.oa_focus_handoff': ('publish_focus_handoff',),
        'msplatform.assembly.models.oa_mr': ('project_accepted_focus_to_mr',),
        'msplatform.applications.oa_historical_detector': ('publish_historical_comsol_report', 'publish_failed_historical_comsol_report', 'publish_failed_extracted_comsol_report', 'publish_extracted_comsol_report'),
        'msplatform.adapters.comsol.historical_detector_extraction': ('extract_historical_detector',),
        'msplatform.applications.native_detector_analysis': ('publish_native_detector_peak', 'publish_public_run_detector_peak'),
        'msplatform.analysis.native_detector_peak': ('analyze_native_detector_peak',),
        'msplatform.inputs.ip_geometry_comparison': ('IonProcessorGeometryComparisonRequest', 'read_geometry_comparison_request'),
        'msplatform.applications.ip_geometry_comparison': ('compare_ion_processor_geometry',),
        'msplatform.applications.oa_truncation': ('calculate_truncation',),
        'msplatform.inputs.oa_truncation': ('OaTruncationRequest',),
        'msplatform.applications.oa_cross_solver_reanalysis': ('compare_field_profiles', 'compare_particle_trajectories'),
        'msplatform.applications.artifact_layout_verification': ('run_layout_verification',),
        'msplatform.applications.dual_cone_trajectory_projection': ('run_projection',),
        'msplatform.applications.mr_field_execution': ('run_provider',),
        'msplatform.execution.powershell_action': ('action',),
        'msplatform.components.multi_reflection_tof.segmented_transport': ('propagate_segmented_hamiltonian',),
        'msplatform.results.public_detector_contract': ('read_public_detector_contract',),
        'msplatform.adapters.simion.collision_hs1': ('adapt_hs1_for_repeat_fly',),
        'msplatform.adapters.simion.field_worker': ('main',),
        'msplatform.adapters.simion.geometry_execution': ('execute_geometry',),
        'msplatform.applications.simion_model_execution': ('execute_model', 'prepare_view', 'execute_simion_open_model'),
        'msplatform.adapters.simion.collision_pa': ('collision_pa_header',),
        'msplatform.adapters.simion.scalar_pa_payload': ('finalize_scalar_pair',),
        'msplatform.adapters.simion.paired_static_sample_facts': ('read_sample_facts',),
        'msplatform.adapters.comsol.paired_static_sample_facts': ('read_sample_facts',),
        'msplatform.adapters.simion.standalone_pa_family_cli': ('main',),
        'msplatform.adapters.comsol.static_field_source': ('scalar_binding_problem',),
        'msplatform.assembly.models.mr_static_field': ('scalar_binding_problem_from_admitted_sources',),
        'msplatform.adapters.simion.refine_numerics': ('resolve_native_refine_numerics', 'native_refine_options', 'native_refine_identity_matches'),
        'msplatform.adapters.simion.rf_batch_completion': ('main',),
        'msplatform.results.oa_simion_history': ('read_historical_simion_delivery',),
    }.items():
        module = importlib.import_module(module_name)
        assert pathlib.Path(module.__file__).resolve().is_relative_to(installed_purelib)
        assert all(callable(getattr(module, symbol)) for symbol in symbols)
    for retired_native_stage in ('collision_hs1', 'field_worker', 'geometry_execution', 'model_execution',
                                 'rf_batch_completion', 'pa_identity', 'scalar_pa_payload',
                                 'standalone_pa_response_set', 'standalone_pa_family_cli'):
        assert installed_find_spec('msplatform.backends.simion.' + retired_native_stage) is None
    installed_refine = importlib.import_module('msplatform.adapters.simion.refine_numerics')
    retired_refine_owner = importlib.import_module('msplatform.applications.static_field_binding')
    for refine_symbol in ('resolve_native_refine_numerics', 'native_refine_options', 'native_refine_identity_matches'):
        assert not hasattr(retired_refine_owner, refine_symbol)
    refine_request = {'simion': {'numerical_profiles': {'native_static_field':
        {'refine': {'convergence_v': 0.1, 'skipped_point': False}}}}}
    installed_refine_identity = installed_refine.resolve_native_refine_numerics(refine_request)
    assert installed_refine.native_refine_options(installed_refine_identity) == {'convergence': 0.1, 'skipped_point': False}
    assert not installed_refine.native_refine_identity_matches(dict(installed_refine_identity, refine_skipped_point=True), installed_refine_identity)
    assert installed_find_spec('msplatform.workflows.oa_candidate') is None
    assert installed_find_spec('msplatform.adapters.solidworks.saved_comsol_model') is None
    assert installed_find_spec('msplatform.adapters.solidworks.import_step_to_solidworks') is None
    comsol_cad_dir = installed_purelib/'msplatform/adapters/comsol/matlab'
    solidworks_cad_dir = installed_purelib/'msplatform/adapters/solidworks/resources'
    for saved_cad_name in ('ms_export_oatof_to_solidworks.m', 'export_oatof_cad_step.m', 'oatof_cad_export_manifest.m'):
        assert not (comsol_cad_dir / saved_cad_name).exists()
        assert not (solidworks_cad_dir / saved_cad_name).exists()
    assert not (comsol_cad_dir / 'run_candidate_cad_sync.m').exists()
    from contextlib import ExitStack
    from types import SimpleNamespace
    from msplatform.io.file_identity import guarded_file_identity
    from msplatform.io.manifest_records import file_record
    from msplatform.results.public_detector_contract import read_public_detector_contract
    from msplatform.storage import ArtifactStore as DetectorContractStore
    from msplatform.applications.native_tracing import _archive_comsol_detector_contract
    detector_contract_store = DetectorContractStore(root / ('installed-detector-contract-' + sys.argv[2]),
        high_water_bytes=10_000_000, low_water_bytes=8_000_000, safety_bytes=0)
    detector_producer = root / ('detector-contract-source-' + sys.argv[2])
    detector_producer.mkdir()
    detector_source_paths = {name: detector_producer / (name + '.json') for name in ('plan', 'native_facts')}
    detector_source_paths['plan'].write_bytes(b'{"detector_active_face":null}\n')
    detector_source_paths['native_facts'].write_bytes(b'{"detector_observation_native":false}\n')
    detector_trajectory = SimpleNamespace(data_records={key: file_record(path, 'required_evidence')
        for key, path in detector_source_paths.items()}, data_path=detector_source_paths.__getitem__,
        reference={'manifest': file_record(detector_source_paths['plan']), 'product_id': 'trajectory'})
    detector_contract_run, detector_contract_work = detector_contract_store.begin_run()
    with detector_contract_store.run_writer(detector_contract_run), detector_contract_store.reserve(1_000_000):
        detector_contract_store.mark_running(detector_contract_run)
        _archive_comsol_detector_contract(detector_trajectory, detector_contract_work)
        detector_contract_store.publish_run(detector_contract_work, run_id=detector_contract_run)
    detector_contract_root = detector_contract_store.inspect_run(detector_contract_run)
    detector_contract_manifest = json.loads((detector_contract_root / 'run_manifest.json').read_text(encoding='utf-8'))
    with ExitStack() as detector_contract_guards:
        for detector_name, detector_inventory in detector_contract_manifest['files'].items():
            detector_contract_guards.enter_context(guarded_file_identity(detector_contract_root / detector_name,
                expected_bytes=detector_inventory['bytes'], expected_sha256=detector_inventory['sha256']))
        installed_detector_contract = read_public_detector_contract(detector_contract_root, detector_contract_manifest)
    assert installed_detector_contract['schema_version'] == 2
    assert installed_detector_contract['particle_tracer'] == 'comsol' and 'backend' not in installed_detector_contract
    from msplatform.adapters.comsol.resources import native_resource_path as installed_comsol_resource
    from msplatform.adapters.simion.resources import native_resource_path as installed_simion_resource
    focus_observer_resource = installed_simion_resource('oa_focus_observer.lua')
    assert focus_observer_resource.is_file() and focus_observer_resource.resolve().is_relative_to(installed_purelib)
    for resource_name in ('reextract_oatof_saved_solution.m', 'oatof_postprocess_saved_solution.m',
                          'oatof_export_detector_events.m', 'oatof_particle_plot_view.m',
                          'oatof_create_result_nodes.m', 'oatof_validate_two_zone_solution.m'):
        resource_path = installed_comsol_resource(resource_name)
        assert resource_path.is_file() and resource_path.resolve().is_relative_to(installed_purelib)
    for installed_name in ('oa_split_tof_native_small_v1', 'rf_split_oatof_native_small_v1',
                           'oa_split_tof_comsol_small_v1', 'oa_split_tof_mass_scan_small_v1'):
        installed_filename = installed_name + '.json'
        installed_resource = installed_package.joinpath(installed_filename)
        installed_path = pathlib.Path(str(installed_resource))
        assert installed_path.resolve().is_relative_to(installed_purelib)
        assert hashlib.sha256(installed_resource.read_bytes()).hexdigest() == installed_expected[installed_filename]
        assert not installed_package.joinpath(installed_name + '.toml').is_file()
        installed_author = installed_load_recipe(installed_path)
        installed_recipe = installed_author.to_dict()
        assert InstalledNativeTraceRequest(installed_recipe).source_bytes is None
        assert bind_native_trace_author(installed_author).source_bytes == installed_path.read_bytes()
        assert not hasattr(importlib.import_module('msplatform.applications.native_tracing'), 'NativeTraceRequest')
        assert installed_recipe['schema_version'] == 4
        installed_capability = installed_preflight(installed_recipe)
        assert installed_capability['implemented'] is True and installed_capability['native_verified'] is False
        installed_cli = json.loads(reference_command([str(reference_console), 'validate', str(installed_path)]))
        installed_module = json.loads(reference_command([sys.executable, '-I', '-m', 'msplatform', 'validate', str(installed_path)]))
        assert installed_cli == installed_module == {'resolved': installed_recipe, 'capabilities': installed_capability}
        installed_projects = {item['component_id'] for item in installed_recipe['composition']['instances']}
        assert {'orthogonal_accelerator', 'single_reflection_tof'} <= installed_projects
        assert 'single_reflection_oa_tof_mass_analyzer' not in installed_projects
        if installed_name == 'oa_split_tof_mass_scan_small_v1':
            installed_batches = installed_prepare_mass_scan(installed_recipe['resolved_release'])
            assert [len(batch.rows) for batch in installed_batches] == [3, 2]
            installed_rows = [row for batch in installed_batches for row in batch.rows]
            assert [row['particle_id'] for row in installed_rows] == [1, 2, 3, 4, 5]
            assert [row['charge_state'] for row in installed_rows] == [1, 1, 1, 2, 2]
            assert [row['particle_weight'] for row in installed_rows] == [1., 1., 1., .5, .5]
            assert {row['mass_amu'] for row in installed_rows} == {100.}
            print('INSTALLED_B_MASS_SCAN=PASS source_batches=3,2 ids=1,2,3,4,5 charges=1,2 native_run=0', flush=True)
    # Explicit recorded-birth author, resolved and consumed through the current
    # public recipe. This software probe does not invoke a native tracer.
    import base64 as recorded_base64, copy as recorded_copy
    from msplatform.particle_release import sample_release as recorded_sample_release
    from msplatform.io.release_state_table import CANONICAL_COLUMNS as recorded_columns, write_release_state_table as recorded_write_table
    from msplatform.particle_release.realization import RECORDED_BIRTH_RESOURCE, realize_particle_release as recorded_realizations
    recorded_root = root / ('public-recorded-birth-' + sys.argv[2]); recorded_root.mkdir()
    recorded_name = 'oa_split_tof_native_small_v1'
    recorded_study = json.loads(installed_package.joinpath(recorded_name + '.json').read_bytes())
    recorded_release = recorded_study['release']
    recorded_rows = recorded_sample_release(recorded_release).to_dict()['realization']['generator_rows']
    recorded_source = recorded_root / 'birth.parquet'
    recorded_write_table(recorded_source, [{key: row[key] for key in recorded_columns} for row in recorded_rows])
    recorded_payload = recorded_source.read_bytes()
    recorded_study['release'] = dict(schema_version=1, role='canonical_recorded_birth_request',
        source_record=dict(path=recorded_source.name, bytes=len(recorded_payload),
                           sha256=hashlib.sha256(recorded_payload).hexdigest().upper()),
        clock=recorded_release['clock'], instrument_origin_us=1.25, species_id=recorded_release['species_id'],
        species=recorded_release['release_spec']['species'], source_component_id=recorded_release['source_component_id'],
        frame_id=recorded_release['release_spec']['frame_id'], relative_weights=recorded_release['relative_weights'],
        particle_ids=[row['particle_id'] for row in recorded_rows])
    recorded_author = recorded_root / (recorded_name + '.json')
    recorded_author.write_bytes(json.dumps(recorded_study).encode('utf-8'))
    recorded_recipe = installed_load_recipe(recorded_author).to_dict()
    recorded_capability = installed_preflight(recorded_recipe)
    assert recorded_capability['implemented'] is True and recorded_capability['native_verified'] is False
    recorded_cli = json.loads(reference_command([str(reference_console), 'validate', str(recorded_author)]))
    assert recorded_cli == {'resolved': recorded_recipe, 'capabilities': recorded_capability}
    recorded_frozen = recorded_root / 'frozen'; recorded_frozen.mkdir()
    (recorded_frozen / RECORDED_BIRTH_RESOURCE).write_bytes(recorded_base64.b64decode(
        recorded_recipe['resource_snapshots'][RECORDED_BIRTH_RESOURCE]['bytes_base64'], validate=True))
    recorded_packet = recorded_realizations(recorded_recipe['resolved_release'], resource_root=recorded_frozen)[0]
    assert recorded_packet['recorded_source']['species_kind'] == 'ion'
    assert [row['particle_id'] for row in recorded_packet['rows']] == [1, 2, 3]
    assert all(row['state_event'] == 'source_birth' and row['instrument_time_us'] == 1.25 for row in recorded_packet['rows'])
    recorded_bad = recorded_copy.deepcopy(recorded_study['release']); recorded_bad['species']['mass_amu'] *= 2
    try: recorded_realizations(recorded_bad, resource_root=recorded_frozen)
    except ValueError as error: assert 'rows differ from the explicit species' in str(error)
    else: raise AssertionError('recorded source accepted an inconsistent species')
    recorded_source.write_bytes(recorded_payload + b'tamper')
    try: installed_load_recipe(recorded_author)
    except ValueError as error: assert 'source bytes differ' in str(error)
    else: raise AssertionError('recorded source accepted tampered author bytes')
    print('INSTALLED_PUBLIC_RECORDED_BIRTH=PASS ids=1,2,3 origin_us=1.25 tamper_rejected=1 native=none', flush=True)
    assert installed_missing_module('msplatform.workflows.single_reflection_flight')
    for retired_tracing_module in (
        'msplatform.backends.simion.tracking_execution',
        'msplatform.backends.simion.tracking_program',
        'msplatform.backends.simion.tracking_collection',
        'msplatform.backends.simion.tracking_units',
        'msplatform.backends.simion.rf_tracking_program',
        'msplatform.backends.simion.rf_tracking_collection',
    ):
        assert installed_missing_module(retired_tracing_module), retired_tracing_module
    assert not hasattr(installed_simion, 'track')
    assert pathlib.Path(installed_simion.__file__).resolve().is_relative_to(installed_purelib)
    for retired_sfi_module in ('msplatform.workflows.pulse_execution',
                               'msplatform.contracts.single_reflection_preparation',
                               'msplatform.backends.simion.field_plan',
                               'msplatform.backends.simion.frontend_fields',
                               'msplatform.backends.simion.downstream_fields'):
        assert installed_missing_module(retired_sfi_module), retired_sfi_module
    assert installed_missing_module('msplatform.workflows.prepared_joint')
    assert installed_missing_module('msplatform.workflows.prepared_joint.analysis_inputs')
    assert installed_missing_module('msplatform.workflows.historical_oa_focus_receipt')
    for retired_module in ('msplatform.workflows.native_detector_analysis',
            'msplatform.workflows.mr_design.prism_mirror_transport',
            'msplatform.workflows.ion_processor.geometry_comparison',
            'msplatform.workflows.ion_processor.aperture_acceptance_diagnostics',
            'msplatform.workflows.ion_processor.preparation',
            'msplatform.workflows.dual_cone_trajectory_projection',
            'msplatform.workflows.oa_tof_design.truncation_diagnostics',
            'msplatform.workflows.oa_tof_design.particle_source',
            'msplatform.workflows.oa_tof_design.compare_field_profiles',
            'msplatform.workflows.oa_tof_design.compare_particle_trajectories',
            'msplatform.workflows.oa_tof_design.analyze_longitudinal_closure',
            'msplatform.workflows.oa_tof_design.verify_axial_ideal_closure',
            'msplatform.workflows.oa_tof_design.validate_longitudinal_prediction',
            'msplatform.workflows.oa_tof_design.analyze_accelerator_transverse_field_uniformity',
            'msplatform.workflows.rf_mass_filter',
            'msplatform.workflows.rf_mass_filter.response_comparison',
            'msplatform.workflows.rf_interface_readiness.generate_particle_table',
            'msplatform.workflows.rf_interface_readiness.particle_source_policy',
            'msplatform.backends.simion.verify_artifact_layout',
            'msplatform.backends.simion.transport_result',
            'msplatform.backends.simion.rf_assembly_interface',
            'msplatform.backends.simion.prototype_materialization',
            'msplatform.backends.simion.rf_grounded_shield',
            'msplatform.backends.simion.field_comparison'):
        assert installed_missing_module(retired_module), retired_module
    assert installed_missing_module('msplatform.backends.simion.rf_particle_source')
    assert installed_missing_module('msplatform.workflows.rf_mass_filter.render_simion_source')
    assert not (installed_purelib / 'msplatform/workflows/resources/prepared_joint_execute.ps1').exists()
    assert not (installed_purelib / 'msplatform/workflows/resources/single_reflection_flight.ps1').exists()
    for retired_resource in ('compare_responses.ps1', 'ip_verify.ps1', 'dual_cone_verify.ps1',
                             'verify_project.ps1', 'ei_verify.ps1', 'wehnelt_verify.ps1', 'mr_verify.ps1',
                             'engineering_budget.ps1', 'run_publish_bunch_source.ps1'):
        assert not (installed_purelib / 'msplatform/workflows/resources' / retired_resource).exists(), retired_resource
    assert installed_missing_module('msplatform.workflows.oa_formal')
    assert installed_missing_module('msplatform.workflows.oa_formal.prepare_formal_promotion')
    assert installed_missing_module('msplatform.workflows.oa_formal.verify_geometry_derivation')
    assert installed_missing_module('msplatform.execution.clock_authority')
    for retired_capacity_module in (
        'msplatform.execution.run_capacity_lifecycle',
        'msplatform.execution.capacity_session',
        'msplatform.execution.artifact_capacity_maintenance',
        'msplatform.execution.legacy_owner_disposition',
        'msplatform.execution.historical_source_scratch_retirement',
        'msplatform.backends.simion.capacity_maintenance',
        'msplatform.execution.capacity_admission',
        'msplatform.execution.reconcile_artifact_capacity',
        'msplatform.execution.capacity_maintenance',
        'msplatform.execution.capacity_lease_cli',
        'msplatform.execution.capacity_lease_maintenance',
        'msplatform.execution.reconcile_interrupted_compact_runs',
    ):
        assert installed_missing_module(retired_capacity_module), retired_capacity_module
    from msplatform.io import clock_authority as installed_clock_authority
    assert pathlib.Path(installed_clock_authority.__file__).resolve().is_relative_to(installed_purelib)
    assert installed_clock_authority.SCHEMA_PATH.is_file()
    from msplatform.components.single_reflection_oa_tof import geometry_derivation
    assert pathlib.Path(geometry_derivation.__file__).resolve().is_relative_to(installed_purelib)
    assert callable(geometry_derivation.verify_geometry_derivation)
    assert installed_missing_module('msplatform.components.single_reflection_oa_tof.provider')
    assert installed_missing_module('msplatform.components.single_reflection_oa_tof.registration')
    try:
        installed_examples.load_example_document('rf_oatof_functional_v1')
    except ValueError as error:
        assert 'unknown example' in str(error)
    else:
        raise AssertionError('legacy composite author remains registered')
    assert not pathlib.Path(installed_examples.__file__).with_name('rf_oatof_functional_v1.json').exists()
    assert installed_find_spec('msplatform.backends.simion.mass_spectrum') is None
    for installed_name in ('msplatform.applications.native_tracing','msplatform.particle_release.authoring','msplatform.results.model','msplatform.results.particle_data'):
        assert pathlib.Path(sys.modules[installed_name].__file__).resolve().is_relative_to(installed_purelib), installed_name
    # Validation does not dispatch a native operation; the dedicated field probe below
    # exercises simion_operations. Here verify its installed origin without preloading it.
    simion_operations_spec = installed_find_spec('msplatform.applications.simion_operations')
    assert simion_operations_spec is not None and pathlib.Path(simion_operations_spec.origin).resolve().is_relative_to(installed_purelib)
    from msplatform.results import single_reflection_continuation as installed_continuation
    import inspect as installed_inspect
    assert pathlib.Path(installed_inspect.getfile(installed_continuation)).resolve().is_relative_to(installed_purelib)
    assert installed_continuation.parent_case_records({}, {}, {}) == {}
    try:
        installed_continuation.parent_case_records({}, {'continuation': {}},
            {'case_id': 'unit_0001', 'continuation_source': {'action': 'reuse'}})
    except ValueError as error:
        assert 'frozen parent manifest' in str(error)
    else:
        raise AssertionError('installed continuation reader accepted a missing frozen parent')
    assert installed_missing_module('msplatform.workflows.single_reflection_flight.continuation')
    print('INSTALLED_B_CONTINUATION=PASS results_reader=1 missing_parent_rejected=1', flush=True)
    print('INSTALLED_B_NATIVE_PREFLIGHT=PASS schema2=1 split_oa_tof=1 rf_split=1 retired_execution=1 native_run=0', flush=True)
# B_NATIVE_PREFLIGHT_INSTALLED_END
# HISTORICAL_MASS_ANALYSIS_INSTALLED_BEGIN
with section_timing('historical_mass_analysis', sys.argv[2]):
    from msplatform.execution.context import ExecutionContext as history_context
    from msplatform.execution.resources import resource_path as history_resource
    from msplatform.results.historical_mass_spectrum import OUTPUT_NAMES as history_outputs
    from msplatform.storage import ArtifactStore as history_store
    from msplatform.applications.historical_mass_analysis import analyze_recorded_mass_spectrum as history_analyze
    history_fixture = json.loads((root / 'installed_history_fixture.json').read_text(encoding='utf-8'))
    history_source = pathlib.Path(history_fixture['source'])
    history_before = {str(path.relative_to(history_source)): hashlib.sha256(path.read_bytes()).hexdigest()
                      for path in history_source.rglob('*') if path.is_file()}
    history_workspace = root / ('history-workspace-' + sys.argv[2]); history_workspace.mkdir()
    history_stage = root / 'installed_history_stage.json'
    history_ctx = history_context(workspace=history_workspace, python_executable=pathlib.Path(sys.executable),
        powershell_executable=pathlib.Path(history_fixture['powershell']), tools={},
        host_state_path=pathlib.Path(history_fixture['host_state_path']),
        policy_path=history_resource('host_resource_policy.json'),
        execution_root=root / ('history-aliases-' + sys.argv[2]), stage_policy_path=history_stage)
    history_artifacts = history_store(root / ('history-store-' + sys.argv[2]))
    history_result = history_analyze(history_ctx, source_manifest=history_source / 'run_manifest.json',
        run_id='20261127_100000__analysis__python__installedhistory', artifact_store=history_artifacts,
        committed_new_bytes=268435456)
    assert (history_result['status'], history_result['stage'], history_result['writers_confirmed']) == ('success','complete',True)
    history_run = pathlib.Path(history_result['run_directory'])
    assert all((history_run / 'results' / name).is_file() for name in history_outputs)
    history_completion = json.loads((history_run / 'results/execution_completion.json').read_text(encoding='utf-8'))
    assert history_completion['summary']['solver_native_calls'] == 0
    assert history_completion['summary']['pa_materializations'] == 0
    history_process = json.loads((history_run / 'logs/operation_0001.process.json').read_text(encoding='utf-8'))
    assert history_process['observation']['exit_code'] == 0
    assert history_process['host_release']['result']['status'] == 'released'
    with history_artifacts._db() as history_db:
        assert history_db.execute('SELECT COUNT(*) FROM reservations').fetchone()[0] == 0
        assert history_db.execute("SELECT COUNT(*) FROM native_bindings WHERE state='active'").fetchone()[0] == 0
    assert history_artifacts.inspect_run(history_result['store_run_id']) == pathlib.Path(history_result['store_run_path'])
    assert history_before == {str(path.relative_to(history_source)): hashlib.sha256(path.read_bytes()).hexdigest()
                              for path in history_source.rglob('*') if path.is_file()}
    print('INSTALLED_HISTORICAL_MASS_ANALYSIS=PASS real_store=1 cold_read=1 source_unchanged=1 no_native=1', flush=True)
# HISTORICAL_MASS_ANALYSIS_INSTALLED_END
# HISTORICAL_FIELD_ANALYSIS_INSTALLED_BEGIN
with section_timing('historical_field_analysis', sys.argv[2]):
    from msplatform.storage import ArtifactStore as sweep_store_type
    from msplatform.compute.oa_field_reanalysis import OaFieldSweepReanalysisRequest, reanalyze_oa_field_sweep
    from msplatform.io.manifest_records import file_record as sweep_record
    sweep_input = json.loads((root / 'installed_sweep_fixture.json').read_text(encoding='utf-8'))
    sweep_source = pathlib.Path(sweep_input['source'])
    sweep_before = {str(path.relative_to(sweep_source)): hashlib.sha256(path.read_bytes()).hexdigest()
                    for path in sweep_source.rglob('*') if path.is_file()}
    sweep_store = sweep_store_type(root / ('sweep-store-' + sys.argv[2]))
    sweep_result = reanalyze_oa_field_sweep(OaFieldSweepReanalysisRequest(sweep_record(sweep_source / 'run_manifest.json')),
                                           artifact_store=sweep_store, budget_bytes=4*1024*1024)
    sweep_run = sweep_store.inspect_run(sweep_result['store_run_id'])
    sweep_summary = json.loads((sweep_run / 'summary.json').read_text(encoding='utf-8'))
    assert [(case['case_id'], case['detected']) for case in sweep_summary['cases']] == [('actual', 1), ('ideal', 0)]
    assert sweep_summary['cases'][1]['mean_tof_us'] is None and sweep_summary['cases'][1]['tof_std_ns'] is None
    assert sweep_summary['cases'][1]['solve_seconds'] is None
    assert (sweep_run / 'inputs/source.ion').read_bytes() == (sweep_source / 'simion/oatof_N2.ion').read_bytes()
    assert sweep_before == {str(path.relative_to(sweep_source)): hashlib.sha256(path.read_bytes()).hexdigest()
                            for path in sweep_source.rglob('*') if path.is_file()}
    with sweep_store._db() as sweep_db:
        assert sweep_db.execute('SELECT COUNT(*) FROM reservations').fetchone()[0] == 0
    bad_sweep_store = sweep_store_type(root / ('bad-sweep-store-' + sys.argv[2]))
    try: reanalyze_oa_field_sweep(OaFieldSweepReanalysisRequest(sweep_record(pathlib.Path(sweep_input['tampered']) / 'run_manifest.json')),
                                           artifact_store=bad_sweep_store, budget_bytes=4*1024*1024)
    except (ValueError, FileNotFoundError): pass
    else: raise AssertionError('tampered historical field sweep was accepted')
    with bad_sweep_store._db() as sweep_db:
        assert sweep_db.execute('SELECT COUNT(*) FROM runs').fetchone()[0] == 0
    print('INSTALLED_HISTORICAL_FIELD_SWEEP=PASS cold_read=1 zero_hit=1 tamper_rejected=1 no_native=1', flush=True)
# HISTORICAL_FIELD_ANALYSIS_INSTALLED_END
# STRICT_JSON_INSTALLED_BEGIN
import runpy
strict_json_probe = runpy.run_path(str(root / 'installed_strict_json_probe.py'))
strict_json_probe['run_strict_json'](fixture, root, blocked_source_roots, sys.argv[2], section_timing)
# STRICT_JSON_INSTALLED_END
# INSTALLED_WORKBENCH_SEED_BEGIN
workbench_seed_probe = runpy.run_path(str(root / 'installed_workbench_seed_probe.py'))
workbench_seed_probe['run'](fixture, root, blocked_source_roots, sys.argv[2], section_timing)
# INSTALLED_WORKBENCH_SEED_END
# STATIC_FIELD_COMPARISON_INSTALLED_BEGIN
static_field_probe = runpy.run_path(str(root / 'installed_static_field_probe.py'))
static_field_probe['run_static_field_probe'](fixture, root, blocked_source_roots, sys.argv[2], section_timing)
# STATIC_FIELD_COMPARISON_INSTALLED_END
# MR_HISTORICAL_CAPTURE_INSTALLED_BEGIN
with section_timing('mr_historical_capture', sys.argv[2]):
    import base64 as mr_history_base64
    import csv as mr_history_csv
    mr_witness = fixture['mr_measured_source_old_witness']
    mr_history_root = root / ('mr-history-' + sys.argv[2]); mr_history_root.mkdir()
    for mr_stage in ('population', 'centroid', 'slice'):
        mr_stage_root = mr_history_root / mr_stage; mr_stage_root.mkdir()
        for mr_name, mr_record in mr_witness['stages'][mr_stage]['artifacts'].items():
            mr_payload = mr_history_base64.b64decode(mr_record['base64'], validate=True)
            assert len(mr_payload) == mr_record['bytes']
            assert hashlib.sha256(mr_payload).hexdigest() == mr_record['sha256'].lower()
            (mr_stage_root / mr_name).write_bytes(mr_payload)
        mr_rows = load_component_particle_state_csv(mr_stage_root / 'component_particle_state.csv').rows
        with (mr_stage_root / 'source_census.csv').open(newline='', encoding='utf-8-sig') as mr_stream:
            mr_census = list(mr_history_csv.DictReader(mr_stream))
        assert len({row['particle_id'] for row in mr_rows}) == len(mr_rows)
        assert len({int(row['particle_id']) for row in mr_census}) == len(mr_census)
    assert len(load_component_particle_state_csv(mr_history_root / 'centroid/component_particle_state.csv').rows) == 1
    print('MR_HISTORICAL_CAPTURE_INSTALLED=PASS frozen_bytes=1 read_only=1 no_source_producer=1', flush=True)
# MR_HISTORICAL_CAPTURE_INSTALLED_END
# RF_EVENT_PROTOCOL_INSTALLED_BEGIN
with section_timing('rf_event_protocol', sys.argv[2]):
    import errno
    from msplatform.components.rf_multipole import event_table as rfe_events
    from msplatform.adapters.simion import rf_ion11_source as rfe_ion11
    from msplatform.contracts import particle_physics as rfe_physics
    from msplatform.adapters.simion.resources import native_resource_path as rfe_resource
    rfe_purelib = pathlib.Path(sysconfig.get_path('purelib')).resolve()
    rfe_names = ('msplatform.components.rf_multipole.event_table', 'msplatform.adapters.simion.rf_ion11_source',
                 'msplatform.results.rf_event_validation', 'msplatform.applications.rf_event_validation')
    rfe_modules = [importlib.import_module(name) for name in rfe_names]
    rfe_files = [pathlib.Path(module.__file__).resolve() for module in rfe_modules]
    for name, path in zip(rfe_names, rfe_files, strict=True):
        assert path == rfe_purelib.joinpath(*name.split('.')).with_suffix('.py'), (name, path)
    assert rf_observation_application.event_table is rfe_events
    assert rf_observation_application.project_exit_observation_plan is rf_observation_adapter.project_exit_observation_plan
    assert rfe_events.PARTICLE_STATE_COLUMNS[0] == 'particle_id'
    assert rfe_events.kinetic_energy_ev is rfe_physics.kinetic_energy_ev
    assert not hasattr(rfe_ion11, 'read_canonical_rf_source_expectations')
    for relative in ('common/contracts/particle_state.py', 'projects/rf_multipole_ion_optics/analysis/rf_event_table_validation.py',
                     'projects/rf_multipole_ion_optics/simion/ion11_source_adapter.py',
                     'msplatform/workflows/rf_event_table_validation.py'):
        assert not (rfe_purelib/relative).exists(), relative
    rfe_witness = fixture['rf_event_old_capture']
    rfe_records = {record['case']: record for record in rfe_witness['records']}
    assert len(rfe_records) == len(rfe_witness['records']) == 32
    assert all(row['matches_expected'] and row['inputs_unchanged'] for row in rfe_records.values())
    rfe_root = root / ('rf-event-original-'+sys.argv[2]); rfe_root.mkdir()
    for item in rfe_witness['inputs']:
        raw = bytes.fromhex(item['raw_hex'])
        assert hashlib.sha256(raw).hexdigest() == item['sha256']
        target = rfe_root/pathlib.PureWindowsPath(item['path']).name
        assert not target.exists(); target.write_bytes(raw)
    rfe_before = {path.name: path.read_bytes() for path in rfe_root.iterdir()}
    rfe_sources = {int(key): value for key, value in rfe_records['canonical_valid']['value'].items()}
    rfe_operations = {
        'ion11_valid_offset': lambda: rfe_ion11.read_ion11_source_states(rfe_root/'source.ion', 7.0),
        'ion11_bom': lambda: rfe_ion11.read_ion11_source_states(rfe_root/'source_bom.ion', 7.0),
        'canonical_valid': lambda: rfe_events.read_canonical_rf_source_expectations(rfe_root/'source.csv'),
        'canonical_explicit_mass': lambda: rfe_events.read_canonical_rf_source_expectations(rfe_root/'fallback.csv', 28.0),
        'canonical_missing_file': lambda: rfe_events.read_canonical_rf_source_expectations(rfe_root/'absent.csv'),
        'event_valid': lambda: rfe_events.validate_rf_event_table(rfe_root/'state_valid.csv', rfe_sources, 1.1e6, 0.),
        'event_valid_explicit_columns_enums': lambda: rfe_events.validate_rf_event_table(rfe_root/'state_valid.csv',
            rfe_sources, 1.1e6, 0., columns=rfe_events.PARTICLE_STATE_COLUMNS, enums=rfe_events.ENUMS),
    }
    for name in ('ion_bad_count','ion_bad_mass','ion_bad_energy','ion_bad_number'):
        rfe_operations[name] = lambda name=name: rfe_ion11.read_ion11_source_states(rfe_root/(name+'.ion'))
    for name in ('canonical_duplicate','canonical_missing_mass','canonical_bad_mass'):
        rfe_operations[name] = lambda name=name: rfe_events.read_canonical_rf_source_expectations(rfe_root/(name+'.csv'))
    for name, planes in (('event_valid_planes',(9,12)),('event_bad_rod_plane',(10,12)),('event_bad_handoff_plane',(9,13))):
        rfe_operations[name] = lambda planes=planes: rfe_events.validate_rf_event_table(rfe_root/'state_planes.csv', rfe_sources, 1.1e6, 0., *planes)
    for name in ('duplicate','missing_terminal','unknown_id','invalid_status','nonfinite','bad_phase','negative_energy','source_drift','bad_header'):
        rfe_operations['event_'+name] = lambda name=name: rfe_events.validate_rf_event_table(rfe_root/('state_'+name+'.csv'), rfe_sources, 1.1e6, 0.)
    assert set(rfe_operations) == {name for name in rfe_records if not name.startswith('cli_')}
    for name, call in rfe_operations.items():
        record = rfe_records[name]
        if record['expected'] == 'success':
            assert json.loads(json.dumps(call())) == record['value'], name
        else:
            try: call()
            except Exception as exc:
                assert type(exc).__module__+'.'+type(exc).__qualname__ == record['exception_type'], name
                if name == 'canonical_missing_file':
                    assert exc.errno == errno.ENOENT and pathlib.Path(exc.filename) == rfe_root/'absent.csv'
                else: assert str(exc) == record['exception_message'], name
            else: raise AssertionError('RF case unexpectedly passed: '+name)
    rfe_child = r"""import importlib,importlib.abc,importlib.util,json,os,pathlib,runpy,sys,sysconfig
""" + installed_author_guard() + r"""name=sys.argv[2]
if name=='cli':
 pure=pathlib.Path(sysconfig.get_path('purelib')).resolve()
 for module in ('msplatform.components.rf_multipole.event_table','msplatform.adapters.simion.rf_ion11_source'):
  assert pathlib.Path(importlib.import_module(module).__file__).resolve().is_relative_to(pure)
 spec=importlib.util.find_spec('msplatform.applications.rf_event_validation')
 assert pathlib.Path(spec.origin).resolve().is_relative_to(pure)
 sys.argv=['msplatform.applications.rf_event_validation',*sys.argv[3:]]
 runpy.run_module('msplatform.applications.rf_event_validation',run_name='__main__')
else: importlib.import_module(name)
"""
    rfe_blocked = json.dumps([str(path) for path in blocked_source_roots])
    for label, state, particles, format_name, extra in (
        ('canonical','state_valid.csv','source.csv','canonical',[]),
        ('ion11','state_ion11.csv','source.ion','ion11',['--axial-offset-mm','7']),
        ('bad_header','state_bad_header.csv','source.csv','canonical',[])):
        records = [row for row in rfe_records.values() if row['case'].startswith('cli_'+label+'_')]
        assert len(records) == 2
        args = ['--state',str(rfe_root/state),'--particles',str(rfe_root/particles),'--source-format',format_name,
                '--frequency-hz','1100000','--phase-rad','0','--solver','fixture',*extra]
        result = subprocess.run([sys.executable,'-I','-B','-X','utf8','-c',rfe_child,rfe_blocked,'cli',*args],
                                cwd=rfe_root,capture_output=True,timeout=30,check=False)
        for record in records:
            assert result.returncode == record['returncode'] and result.stdout.hex() == record['stdout_hex'], (label,result.stderr)
            last = result.stderr.decode('utf-8').splitlines()[-1] if result.stderr else ''
            assert last == record['stderr_last_line'], (label,result.stderr)
        if result.stderr: print('RF_EVENT_CLI_STDERR_HEX='+json.dumps(dict(case=label,stderr_hex=result.stderr.hex())),flush=True)
    # Original source-matching NaN bypass: fresh variants, no mutation of the 32-case witness.
    rfe_nan_root = root/('rf-event-nonfinite-'+sys.argv[2]);rfe_nan_root.mkdir()
    with (rfe_root/'source.csv').open(encoding='utf-8-sig',newline='') as stream:
        reader=csv.DictReader(stream);rfe_source_columns=reader.fieldnames;rfe_source_rows=list(reader)
    with (rfe_root/'state_valid.csv').open(encoding='utf-8-sig',newline='') as stream:
        rfe_source_state=next(row for row in csv.DictReader(stream) if row['particle_id']=='7' and row['event']=='source')
    for input_field,event_field in (('x_mm','transverse_x_mm'),('birth_time_s','time_us'),
                                    ('vx_m_s','velocity_x_m_s'),('mass_amu','kinetic_energy_eV')):
        variant=rfe_nan_root/(input_field+'.csv'); rows=[dict(row) for row in rfe_source_rows]
        next(row for row in rows if row['particle_id']=='7')[input_field]='nan'
        with variant.open('w',encoding='utf-8',newline='') as stream:
            writer=csv.DictWriter(stream,fieldnames=rfe_source_columns,lineterminator='\n');writer.writeheader();writer.writerows(rows)
        original=variant.read_bytes(); bad_sources=rfe_events.read_canonical_rf_source_expectations(variant)
        expected=f"particle 7 source {event_field}: actual={float(rfe_source_state[event_field]):.15g} expected=nan"
        try: rfe_events.validate_rf_event_table(rfe_root/'state_valid.csv',bad_sources,1.1e6,0.)
        except AssertionError as exc: assert str(exc)==expected,(input_field,str(exc),expected)
        else: raise AssertionError('nonfinite source passed validator: '+input_field)
        arguments=['--state',str(rfe_root/'state_valid.csv'),'--particles',str(variant),'--source-format','canonical',
                   '--frequency-hz','1100000','--phase-rad','0','--solver','fixture']
        failed=subprocess.run([sys.executable,'-I','-B','-X','utf8','-c',rfe_child,rfe_blocked,'cli',*arguments],
                              cwd=rfe_nan_root,capture_output=True,timeout=30,check=False)
        assert failed.returncode != 0 and not failed.stdout and failed.stderr.decode('utf-8').splitlines()[-1]=='AssertionError: '+expected,failed.stderr
        assert variant.read_bytes()==original
    assert {path.name:path.read_bytes() for path in rfe_root.iterdir()} == rfe_before
    for name, path in zip(rfe_names, rfe_files, strict=True):
        original=path.read_bytes(); held=path.with_suffix(path.suffix+'.rf-event-held')
        assert not held.exists(); path.rename(held)
        try:
            missing=subprocess.run([sys.executable,'-I','-B','-X','utf8','-c',rfe_child,rfe_blocked,name],
                                   cwd=rfe_root,capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
            assert missing.returncode != 0 and 'ModuleNotFoundError' in missing.stderr and name in missing.stderr, missing.stderr
        finally: held.rename(path)
        assert path.read_bytes() == original
    rfe_export = pathlib.Path(rfe_resource('export_axis_basis.lua')).resolve()
    assert rfe_export == rfe_purelib/'msplatform/adapters/simion/resources/export_axis_basis.lua'
    rfe_export_bytes = rfe_export.read_bytes()
    assert hashlib.sha256(rfe_export_bytes).hexdigest() == '6c4fa7de876a847fb2bd5b9a7f3a9d30559dcd6772765fed54a9fa0c738e4df4'
    rfe_resource_child = r"""import importlib.abc,json,os,pathlib,sys
""" + installed_author_guard() + r"""from msplatform.adapters.simion.resources import native_resource_path
native_resource_path('export_axis_basis.lua')
"""
    rfe_held=rfe_export.with_suffix('.lua.rf-export-held');assert not rfe_held.exists();rfe_export.rename(rfe_held)
    try:
        missing=subprocess.run([sys.executable,'-I','-B','-X','utf8','-c',rfe_resource_child,rfe_blocked],
                               cwd=rfe_root,capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
        assert missing.returncode != 0 and 'FileNotFoundError' in missing.stderr and 'export_axis_basis.lua' in missing.stderr, missing.stderr
    finally: rfe_held.rename(rfe_export)
    assert rfe_export.read_bytes() == rfe_export_bytes
# RF_EVENT_PROTOCOL_INSTALLED_END
# RF_RECORDED_REPORTS_INSTALLED_BEGIN
with section_timing('rf-recorded-reports', sys.argv[2]):
    rf_reports = root / ('rf-recorded-reports-' + sys.argv[2]); rf_reports.mkdir()
    rf_tables = rf_reports / 'recorded.csv'
    rf_tables.write_text('particle_id,event,status,axial_z_mm,transverse_x_mm,transverse_y_mm,radial_position_mm,divergence_angle_deg,kinetic_energy_eV,elapsed_time_us\n'
                         '7,source,alive,0,0.1,0.2,0.224,0,2,0\n'
                         '7,handoff,transmitted,20,0.1,0.2,0.224,0.1,2.4,8\n', encoding='utf-8')
    rf_metrics = rf_reports / 'metrics.json'
    rf_metrics.write_text(json.dumps(dict(primary_case_id='rf',control_case_id='dc',cases={
        'rf':dict(transmission_fraction=0.9),'dc':dict(transmission_fraction=0.2)})),encoding='utf-8')
    rf_evidence = rf_reports / 'evidence.json'
    rf_evidence.write_text(json.dumps(dict(schema_version=1,role='multipole_transport_evidence_contract',
        project_id='fixture',design_profile_id='reference',evaluation='rf_vs_zero_rf',
        thresholds=dict(minimum_primary_transmission=0.8,minimum_transmission_improvement=0.5))),encoding='utf-8')
    rf_reports_before = {path:path.read_bytes() for path in (rf_tables,rf_metrics,rf_evidence)}
    rf_exec = [sys.executable,'-I','-B','-m']
    rf_png, rf_figure = rf_reports/'figure.png', rf_reports/'figure.json'
    rf_plot = rf_exec + ['msplatform.applications.rf_exit_diagnostic','--series',f'one={rf_tables}=source-1',
        '--output',str(rf_png),'--title','Recorded exit population','--purpose','fixture','--manifest']
    rf_child = subprocess.run(rf_plot+[str(rf_figure)],cwd=rf_reports,capture_output=True,timeout=30)
    assert rf_child.returncode==0,rf_child.stderr
    rf_document = json.loads(rf_figure.read_text(encoding='utf-8'))
    assert rf_png.read_bytes().startswith(b'\x89PNG\r\n\x1a\n')
    assert rf_document['series'][0]['selection']['selected_particle_count']==1
    assert rf_document['series'][0]['canonical_state']['sha256']==hashlib.sha256(rf_tables.read_bytes()).hexdigest().upper()
    rf_child = subprocess.run(rf_plot+[str(rf_tables)],cwd=rf_reports,capture_output=True,timeout=30)
    assert rf_child.returncode!=0 and b'cannot replace a source table' in rf_child.stderr
    rf_decision = rf_reports/'decision.json'
    rf_score = rf_exec + ['msplatform.applications.rf_transport_evidence','--project-id','fixture','--design-profile-id','reference',
        '--metrics',str(rf_metrics),'--evidence',str(rf_evidence),'--output']
    rf_child = subprocess.run(rf_score+[str(rf_decision)],cwd=rf_reports,capture_output=True,timeout=30)
    assert rf_child.returncode==0 and json.loads(rf_decision.read_text(encoding='utf-8'))['status']=='PASS',rf_child.stderr
    rf_child = subprocess.run(rf_score+[str(rf_metrics)],cwd=rf_reports,capture_output=True,timeout=30)
    assert rf_child.returncode!=0 and b'aliases a declared input' in rf_child.stderr
    for rf_old in ('rf_exit_state_plot','rf_transport_evidence'):
        rf_child = subprocess.run(rf_exec+['msplatform.workflows.'+rf_old,'--help'],cwd=rf_reports,capture_output=True,timeout=30)
        assert rf_child.returncode!=0 and b'No module named' in rf_child.stderr,rf_child.stderr
    assert {path:path.read_bytes() for path in rf_reports_before}==rf_reports_before
    print('INSTALLED_RF_RECORDED_REPORTS=PASS',flush=True)
# RF_RECORDED_REPORTS_INSTALLED_END
# IP_ANALYZER_INSTALLED_BEGIN
with section_timing('ip_legacy_analyzer', sys.argv[2]):
    import base64 as ipa_base64
    import csv as ipa_csv
    import shutil as ipa_shutil
    import zlib as ipa_zlib
    from msplatform.applications import ip_population_analysis as ipa_owner
    from msplatform.components.ion_processor.population_analysis import analyze_population as ipa_kernel
    from msplatform.results.ip_particle_state import FORMAT as ipa_format, read_particle_state as ipa_read_states
    from msplatform.results.ip_source import frozen_release_states as ipa_release_states
    ipa_path=pathlib.Path(ipa_owner.__file__).resolve()
    assert ipa_path==rfe_purelib/'msplatform/applications/ip_population_analysis.py'
    assert all(source not in ipa_path.parents for source in blocked_source_roots)
    ipa_root=root/('ip-legacy-analyzer-'+sys.argv[2]);ipa_root.mkdir()
    for ipa_name, ipa_case in fixture['ip_analyzer_old_witness']['cases'].items():
        ipa_run=ipa_root/ipa_name;ipa_run.mkdir();(ipa_run/'results').mkdir()
        for ipa_relative, ipa_record in ipa_case['inputs'].items():
            ipa_data=ipa_zlib.decompress(ipa_base64.b64decode(ipa_record['zlib_base64'],validate=True))
            assert len(ipa_data)==ipa_record['size'] and hashlib.sha256(ipa_data).hexdigest()==ipa_record['sha256']
            ipa_dest=ipa_run/ipa_relative;ipa_dest.parent.mkdir(parents=True,exist_ok=True);ipa_dest.write_bytes(ipa_data)
        ipa_config=json.loads((ipa_run/'inputs/resolved_model.json').read_text(encoding='utf-8-sig'))
        ipa_source=ipa_config['source']
        ipa_historical=('injected_source' not in ipa_config and type(ipa_source.get('schema_version')) is int
                        and ipa_source['schema_version']==1 and ipa_source.get('role')=='repository_ion_release')
        try:
            ipa_states=ipa_release_states(ipa_run,ipa_config,historical=ipa_historical)
            ipa_raw=[]
            if ipa_states:
                with (ipa_run/'simion/events.csv').open(encoding='utf-8',newline='') as stream:
                    ipa_raw=list(ipa_csv.DictReader(stream))
            ipa_census=(json.loads((ipa_run/'inputs/upstream_mother_census.json').read_text(encoding='utf-8-sig'))
                        if 'injected_source' in ipa_config else None)
            ipa_rows,ipa_value=ipa_kernel(ipa_config,ipa_states,ipa_raw,upstream_census=ipa_census)
        except Exception as ipa_error:
            ipa_outcome=dict(kind='exception',type=f'{type(ipa_error).__module__}.{type(ipa_error).__qualname__}',message=str(ipa_error))
        else: ipa_outcome=dict(kind='return',value=ipa_value)
        assert ipa_outcome==ipa_case['outcome'],(ipa_name,ipa_outcome)
        if ipa_name == 'complete':
            ipa_current=ipa_root/'current-parquet-input'
            ipa_shutil.copytree(ipa_run,ipa_current)
            (ipa_current/'inputs/resolved_model.json').write_text(
                json.dumps(dict(ipa_config,particle_state_format=ipa_format)),encoding='utf-8')
            ipa_output=ipa_root/'current-parquet-result'
            from msplatform.io.ip_native_events import (
                FORMAT as ipa_event_format, VALUES as ipa_event_values, publish_native_events as ipa_publish_events,
            )
            from msplatform.io.manifest_records import file_record as ipa_file_record
            ipa_event_path=ipa_current/'results/native_events.parquet'
            ipa_publish_events(ipa_event_path, (
                dict(event=row['event'], particle_id=int(row['particle_id']), reason=row['reason'],
                     **{key:float(row[key]) for key in ipa_event_values}) for row in ipa_raw))
            # The schema-1 witness still needs its original birth facts; all other
            # measured observations must come from the admitted Parquet above.
            with (ipa_current/'simion/events.csv').open('w',encoding='utf-8',newline='') as ipa_birth_stream:
                ipa_birth_writer=ipa_csv.DictWriter(ipa_birth_stream,fieldnames=tuple(ipa_raw[0]))
                ipa_birth_writer.writeheader()
                ipa_birth_writer.writerows(row for row in ipa_raw if row['event']=='source')
            ipa_event_record=dict(ipa_file_record(ipa_event_path,'required_evidence'),format=ipa_event_format)
            ipa_old_record=dict(ipa_event_record,path=str(ipa_run/'simion/events.csv'))
            try:
                ipa_owner.analyze_admitted_population(
                    ipa_current,output_directory=ipa_output,sample_record=None,event_record=ipa_old_record)
            except ValueError as ipa_error:
                assert str(ipa_error)=='IP admitted manual event input must be its exact private typed result'
            else:
                raise AssertionError('the current IP analysis accepted archived CSV as private typed input')
            assert ipa_owner.analyze_admitted_population(
                ipa_current,output_directory=ipa_output,sample_record=None,event_record=ipa_event_record)==ipa_value
            assert {p.name for p in ipa_output.iterdir()}=={'particle_state.parquet','summary.json'}
            ipa_actual=ipa_read_states(ipa_output/'particle_state.parquet')
            assert len(ipa_actual)==len(ipa_rows)
            assert [int(r['particle_id']) for r in ipa_rows]==[r['particle_id'] for r in ipa_actual]
            for expected,actual in zip(ipa_rows,ipa_actual,strict=True):
                assert {k:(int(expected[k]) if k=='particle_id' else float(expected[k]) if type(v) is float else expected[k])
                        for k,v in actual.items()}==actual
        ipa_after={p.relative_to(ipa_run).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in ipa_run.rglob('*') if p.is_file()}
        assert ipa_after=={name:record['sha256'] for name,record in ipa_case['inputs'].items()},ipa_name

def ip_current_event_control(source, control):
    from msplatform.contracts.particle_events import PARTICLE_STATE_COLUMNS
    from msplatform.results.ip_particle_state import FORMAT, write_particle_state
    shutil.copytree(source,control)
    config_path=control/'inputs/resolved_model.json';config=json.loads(config_path.read_text(encoding='utf-8-sig'))
    with (control/'simion/events.csv').open(encoding='utf-8-sig',newline='') as stream: raw=list(csv.DictReader(stream))
    config['particle_state_format']=FORMAT
    config['source']['particle_count']=len({int(row['particle_id']) for row in raw if row['event']=='source'})
    config_path.write_text(json.dumps(config),encoding='utf-8')
    (control/'results/particle_state.csv').unlink()
    position=('z_mm','x_mm','y_mm') if 'coordinate_transform' in config else ('x_mm','z_mm','y_mm')
    velocity=('vz_mm_us','vx_mm_us','vy_mm_us') if 'coordinate_transform' in config else ('vx_mm_us','vz_mm_us','vy_mm_us')
    rows=[]
    for event in raw:
        row=dict.fromkeys(PARTICLE_STATE_COLUMNS,0.)
        row.update(particle_id=int(event['particle_id']),event=event['event'],status='alive' if event['event']=='source' else 'unknown',terminal_reason=event['reason'],time_us=float(event['t_us']))
        row.update(zip(PARTICLE_STATE_COLUMNS[7:10],(float(event[key]) for key in position)))
        row.update(zip(PARTICLE_STATE_COLUMNS[10:13],(float(event[key])*1000 for key in velocity)))
        rows.append(row)
    return write_particle_state(control,rows,config)

def ip_assert_old_table_hash(rows,fields,expected):
    import io
    stream=io.StringIO(newline='');writer=csv.DictWriter(stream,fieldnames=fields)
    writer.writeheader();writer.writerows(rows)
    assert hashlib.sha256(stream.getvalue().encode()).hexdigest()==expected

# IP_ANALYZER_INSTALLED_END
# IP_FORCE_INSTALLED_BEGIN
with section_timing('ip_force_budget', sys.argv[2]):
    from msplatform.analysis import ip_extraction_force_budget as ipf_owner
    from msplatform.applications import ip_diagnostics as ipf_application
    from msplatform.components.ion_processor import force_geometry as ipf_geometry
    from msplatform.contracts import ip_force_protocol as ipf_protocol
    from msplatform.visualization import ip_extraction_force_budget as ipf_figure
    from msplatform.applications.results_export import export_csv as ipf_export
    from msplatform.results.ip_force_budget import TABLES as ipf_tables, open_force_budget_table
    from msplatform.io.manifest_records import file_record as ipf_make_record
    import pyarrow as ipf_pa
    from pyarrow import csv as ipf_arrow_csv
    ipf_path=pathlib.Path(ipf_owner.__file__).resolve()
    assert ipf_path==rfe_purelib/'msplatform/analysis/ip_extraction_force_budget.py'
    assert pathlib.Path(ipf_geometry.__file__).resolve()==rfe_purelib/'msplatform/components/ion_processor/force_geometry.py'
    assert pathlib.Path(ipf_protocol.__file__).resolve()==rfe_purelib/'msplatform/contracts/ip_force_protocol.py'
    assert pathlib.Path(ipf_figure.__file__).resolve()==rfe_purelib/'msplatform/visualization/ip_extraction_force_budget.py'
    assert not hasattr(ipf_owner,'extraction_surfaces') and not hasattr(ipf_owner,'build_force_budget_figure')
    ipf_run=root/('ip-force-'+sys.argv[2]);ipf_run.mkdir();(ipf_run/'results').mkdir()
    ipf_old=fixture['ip_exporters_old_witness']['force_budget']
    for ipf_rel,ipf_record in ipf_old['inputs'].items():
        ipf_bytes=ipa_zlib.decompress(ipa_base64.b64decode(ipf_record['zlib_base64'],validate=True))
        assert len(ipf_bytes)==ipf_record['size'] and hashlib.sha256(ipf_bytes).hexdigest()==ipf_record['sha256']
        ipf_input=ipf_run/ipf_rel;ipf_input.parent.mkdir(parents=True,exist_ok=True);ipf_input.write_bytes(ipf_bytes)
    ipf_result=ipf_application.export_force_budget(ipf_run)
    ipf_meta=json.loads((ipf_run/'results/extraction_force_budget/budget.json').read_text(encoding='utf-8'))
    assert ipf_result==ipf_meta and pathlib.Path(ipf_meta.pop('source_run')).resolve()==ipf_run.resolve()
    ipf_records=[]
    for ipf_row in ipf_meta.pop('source_records'):
        ipf_file=pathlib.Path(ipf_row['path']).resolve();ipf_rel=ipf_file.relative_to(ipf_run.resolve()).as_posix()
        assert hashlib.sha256(ipf_file.read_bytes()).hexdigest().upper()==ipf_row['sha256'] and ipf_file.stat().st_size==ipf_row['bytes']
        ipf_records.append(dict(relative=ipf_rel,sha256=ipf_row['sha256'],bytes=ipf_row['bytes']))
    assert ipf_records==ipf_old['source_records']
    assert pathlib.Path(ipf_meta.pop('producer_source_path')).resolve()==ipf_path
    assert ipf_meta.pop('producer_sha256')==hashlib.sha256(ipf_path.read_bytes()).hexdigest().upper()
    ipf_references=ipf_meta.pop('tables')
    assert ipf_meta.pop('schema_version')==2 and set(ipf_references)==set(ipf_tables)
    ipf_old_meta=dict(ipf_old['scientific_metadata'])
    assert ipf_old_meta.pop('schema_version')==1
    ipf_old_meta['variance_growth']=ipf_old_meta['variance_growth'].replace('variance_terms.csv','The variance_terms table')
    assert ipf_meta==ipf_old_meta
    ipf_out=ipf_run/'results/extraction_force_budget'
    ipf_expected={name for name in ipf_old['output_sha256'] if not name.endswith('.csv')}|{name+'.parquet' for name in ipf_tables}
    assert {p.name for p in ipf_out.iterdir()}==ipf_expected
    ipf_fixed_hashes={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in ipf_out.iterdir()}
    for ipf_name in ('impulse_phase_space.png','impulse_phase_space.svg'):
        print('IP_FORCE_FIGURE_EQUAL='+json.dumps(dict(name=ipf_name,equal=ipf_fixed_hashes[ipf_name]==ipf_old['output_sha256'][ipf_name])),flush=True)
    ipf_summary=ipf_make_record(ipf_out/'budget.json')
    for ipf_table,ipf_rows in dict(particles=100,electrodes=30,spatial=170,steps=4,losses=99,variance_terms=513).items():
        with open_force_budget_table(ipf_summary,ipf_table,batch_size=7) as (ipf_schema,ipf_batches):
            ipf_typed=ipf_pa.Table.from_batches(list(ipf_batches),schema=ipf_schema)
        assert ipf_typed.num_rows==ipf_rows
        ipf_csv=ipf_run.parent/(ipf_run.name+'-'+ipf_table+'.csv')
        ipf_export('ip-force-budget',ipf_summary,ipf_csv,table=ipf_table)
        ipf_reread=ipf_arrow_csv.read_csv(ipf_csv,convert_options=ipf_arrow_csv.ConvertOptions(
            column_types={field.name:field.type for field in ipf_schema},strings_can_be_null=True))
        assert ipf_reread.to_pylist()==ipf_typed.to_pylist()
    assert ipf_fixed_hashes=={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in ipf_out.iterdir()}
    for ipf_rel,ipf_record in ipf_old['inputs'].items(): assert hashlib.sha256((ipf_run/ipf_rel).read_bytes()).hexdigest()==ipf_record['sha256']
    assert {p.relative_to(ipf_run).as_posix() for p in ipf_run.rglob('*') if p.is_file()}==set(ipf_old['inputs'])|{'results/extraction_force_budget/'+name for name in ipf_expected}
    try: ipf_application.export_force_budget(ipf_run)
    except FileExistsError as ipf_error:
        assert dict(type=f'{type(ipf_error).__module__}.{type(ipf_error).__qualname__}',message=str(ipf_error))==ipf_old['repeat_refusal']
    else: raise AssertionError('force budget accepted an existing output')
# IP_FORCE_INSTALLED_END
# IP_FIELD_INSTALLED_BEGIN
with section_timing('ip_field_diagnostics', sys.argv[2]):
    from msplatform.analysis import ip_field_diagnostics as ipd_owner
    from msplatform.applications import ip_diagnostics as ipd_application
    from msplatform.visualization import ip_field_diagnostics as ipd_visualization
    from msplatform.results import ip_continuation as ipd_reader
    ipd_path=pathlib.Path(ipd_owner.__file__).resolve()
    assert ipd_path==rfe_purelib/'msplatform/analysis/ip_field_diagnostics.py'
    assert pathlib.Path(ipd_reader.__file__).resolve()==rfe_purelib/'msplatform/results/ip_continuation.py'
    ipd_arm=root/('ip-field-'+sys.argv[2]);ipd_arm.mkdir()
    ipd_run=ipd_arm/'run';ipd_run.mkdir();(ipd_run/'results').mkdir()
    ipd_old=fixture['ip_exporters_old_witness']['field_diagnostics'];ipd_input_hashes={}
    for ipd_rel,ipd_record in ipd_old['inputs'].items():
        ipd_bytes=ipa_zlib.decompress(ipa_base64.b64decode(ipd_record['zlib_base64'],validate=True))
        assert len(ipd_bytes)==ipd_record['size'] and hashlib.sha256(ipd_bytes).hexdigest()==ipd_record['sha256']
        if ipd_rel=='inputs/resolved_model.json':
            ipd_marker=json.dumps('<OWNED_RUN_SIMION>').encode();assert ipd_bytes.count(ipd_marker)==1
            ipd_bytes=ipd_bytes.replace(ipd_marker,json.dumps(str((ipd_run/'simion').resolve())).encode())
        ipd_input=ipd_run/ipd_rel;ipd_input.parent.mkdir(parents=True,exist_ok=True);ipd_input.write_bytes(ipd_bytes)
        ipd_input_hashes[ipd_rel]=hashlib.sha256(ipd_bytes).hexdigest()
    assert ipd_reader.native_data_directory(ipd_run)==ipd_run/'simion'
    assert ipd_reader.native_field_sample_path(ipd_run)==ipd_run/'simion/native_field_samples.csv'
    ipd_result=ipd_application.export_field_diagnostics(ipd_run)
    ipd_meta=json.loads((ipd_run/'results/field_diagnostics.json').read_text(encoding='utf-8'));assert ipd_result==ipd_meta
    ipd_producer=ipd_meta.pop('producer');assert pathlib.Path(ipd_producer['actual_source_path']).resolve()==ipd_path
    assert ipd_producer['actual_source_sha256']==hashlib.sha256(ipd_path.read_bytes()).hexdigest().upper()
    assert ipd_producer['actual_source_capture']=='module_import' and ipd_producer['frozen_source_path']=='inputs/code/src/msplatform/analysis/ip_field_diagnostics.py'
    assert ipd_producer['frozen_source_sha256'] is None and ipd_producer['matches_frozen'] is None
    for ipd_role,ipd_module,ipd_name in (
        ('visualization',ipd_visualization,'visualization/ip_field_diagnostics.py'),
        ('projection',ipd_application,'applications/ip_diagnostics.py'),
    ):
        ipd_code_path=rfe_purelib/'msplatform'/ipd_name
        ipd_authority=ipd_producer[ipd_role]
        assert pathlib.Path(ipd_module.__file__).resolve()==ipd_code_path
        if ipd_role == 'visualization':
            assert pathlib.Path(ipd_authority['available_source_path']).resolve()==ipd_code_path
            assert ipd_authority['available_source_sha256']==hashlib.sha256(ipd_code_path.read_bytes()).hexdigest().upper()
            assert ipd_authority['actual_source_path'] is None and ipd_authority['actual_source_sha256'] is None
            assert ipd_authority['actual_source_capture']=='not_verified'
        else:
            assert pathlib.Path(ipd_authority['actual_source_path']).resolve()==ipd_code_path
            assert ipd_authority['actual_source_sha256']==hashlib.sha256(ipd_code_path.read_bytes()).hexdigest().upper()
            assert ipd_authority['actual_source_capture']=='module_import'
        assert ipd_authority['frozen_source_path']=='inputs/code/src/msplatform/'+ipd_name
        assert ipd_authority['frozen_source_sha256'] is None and ipd_authority['matches_frozen'] is None
    assert ipd_meta.pop('resolved_config_sha256')==ipd_input_hashes['inputs/resolved_model.json'].upper()
    assert ipd_meta['raw_samples_sha256']==ipd_input_hashes['simion/native_field_samples.csv'].upper()
    assert pathlib.Path(ipd_meta['native_field_identity']['directory']).resolve()==(ipd_run/'simion').resolve()
    ipd_meta['native_field_identity']['directory']='<OWNED_RUN_SIMION>'
    ipd_images={}
    for ipd_row in ipd_meta.pop('outputs'):
        ipd_rel=pathlib.Path(ipd_row['path']);assert not ipd_rel.is_absolute() and '..' not in ipd_rel.parts
        ipd_sha=hashlib.sha256((ipd_run/ipd_rel).read_bytes()).hexdigest().upper();assert ipd_sha==ipd_row['sha256']
        ipd_images[ipd_rel.as_posix()]=ipd_sha
    def ipd_assert_field_equivalence(expected, actual, expected_images, actual_images):
        # Existing test_field_diagnostics.py::test_quadratic_fit_recovers_common_mode_curvatures_and_mixed_term:
        # six analytic coefficients at places=11; residual_rms_v < 1e-11.
        assert set(expected_images)==set(actual_images), 'field image inventory differs'
        assert set(expected)==set(actual), 'field metadata keys differ'
        assert {key:value for key,value in expected.items() if key!='fits'} == {key:value for key,value in actual.items() if key!='fits'}, 'field nonfit metadata differs'
        old_fits=expected['fits'];new_fits=actual['fits']
        assert isinstance(old_fits,list) and isinstance(new_fits,list) and len(old_fits)==len(new_fits)==6, 'field fit count differs'
        coefficients={'phi0_v':7,'linear_y_v_per_mm':2,'linear_z_v_per_mm':-3,
            'curvature_yy_v_per_mm2':8,'mixed_yz_v_per_mm2':5,'curvature_zz_v_per_mm2':-12}
        numerical=set(coefficients)|{'residual_rms_v'}
        structural={'stage_id','section_id','sample_count','radius_mm','qualification'}
        for index,(old_fit,new_fit) in enumerate(zip(old_fits,new_fits,strict=True)):
            assert set(old_fit)==set(new_fit)==numerical|structural, ('field fit keys differ',index)
            assert {key:old_fit[key] for key in structural}=={key:new_fit[key] for key in structural}, ('field fit identity differs',index)
            for label,fit in (('original',old_fit),('actual',new_fit)):
                for key,analytic in coefficients.items():
                    value=fit[key]
                    assert type(value) in (int,float) and math.isfinite(value), (label,index,key,value)
                    assert round(abs(value-analytic),11)==0, (label,index,key,value,analytic)
                residual=fit['residual_rms_v']
                assert type(residual) in (int,float) and math.isfinite(residual) and 0<=residual<1e-11, (label,index,'residual_rms_v',residual)
            for key in coefficients:
                assert round(abs(new_fit[key]-old_fit[key]),11)==0, ('fit witness differs',index,key,old_fit[key],new_fit[key])
            assert abs(new_fit['residual_rms_v']-old_fit['residual_rms_v'])<1e-11, ('fit residual differs',index)
    try:
        ipd_assert_field_equivalence(ipd_old['scientific_metadata'],ipd_meta,ipd_old['image_sha256'],ipd_images)
    except AssertionError as ipd_failure:
        # Failure-only evidence; diagnostic errors must not mask the primary failure.
        try:
            def ipd_differences(expected, actual, location):
                if isinstance(expected,dict) and isinstance(actual,dict):
                    changes=[]
                    for key in sorted(expected.keys()|actual.keys()):
                        child=location+'.'+str(key)
                        if key not in expected: changes.append(dict(path=child,expected='<missing>',actual=actual[key]))
                        elif key not in actual: changes.append(dict(path=child,expected=expected[key],actual='<missing>'))
                        else: changes.extend(ipd_differences(expected[key],actual[key],child))
                    return changes
                if isinstance(expected,list) and isinstance(actual,list):
                    changes=[]
                    if len(expected)!=len(actual): changes.append(dict(path=location+'.length',expected=len(expected),actual=len(actual)))
                    for index,(left,right) in enumerate(zip(expected,actual)):
                        changes.extend(ipd_differences(left,right,location+'['+str(index)+']'))
                    for index in range(min(len(expected),len(actual)),max(len(expected),len(actual))):
                        changes.append(dict(path=location+'['+str(index)+']',expected=expected[index] if index<len(expected) else '<missing>',actual=actual[index] if index<len(actual) else '<missing>'))
                    return changes
                return [] if expected==actual else [dict(path=location,expected=expected,actual=actual,expected_type=type(expected).__name__,actual_type=type(actual).__name__)]
            ipd_versions={}
            for ipd_distribution in ('numpy','scipy','matplotlib'):
                try: ipd_versions[ipd_distribution]=importlib.metadata.version(ipd_distribution)
                except Exception as ipd_version_error: ipd_versions[ipd_distribution]=repr(ipd_version_error)
            print('IP_FIELD_MISMATCH='+json.dumps(dict(case=sys.argv[2],python=sys.version,platform=sys.platform,
                versions=ipd_versions,metadata=ipd_differences(ipd_old['scientific_metadata'],ipd_meta,'metadata'),
                missing_images=sorted(set(ipd_old['image_sha256'])-set(ipd_images)),
                unexpected_images=sorted(set(ipd_images)-set(ipd_old['image_sha256'])),
                input_sha256=ipd_input_hashes,owner_sha256=hashlib.sha256(ipd_path.read_bytes()).hexdigest()),
                ensure_ascii=False,sort_keys=True),flush=True)
        except Exception as ipd_diagnostic_error:
            ipd_failure.add_note('Field mismatch diagnostic failed: '+repr(ipd_diagnostic_error))
        raise
    print('IP_FIELD_FIGURES_EQUAL='+json.dumps({k:ipd_images[k]==v for k,v in ipd_old['image_sha256'].items()}),flush=True)
    for ipd_rel,ipd_sha in ipd_input_hashes.items(): assert hashlib.sha256((ipd_run/ipd_rel).read_bytes()).hexdigest()==ipd_sha
    assert {p.relative_to(ipd_run).as_posix() for p in ipd_run.rglob('*') if p.is_file()}==set(ipd_input_hashes)|set(ipd_images)|{'results/field_diagnostics.json'}
    try: ipd_application.export_field_diagnostics(ipd_run)
    except FileExistsError as ipd_error:
        assert dict(type=f'{type(ipd_error).__module__}.{type(ipd_error).__qualname__}',message=str(ipd_error))==ipd_old['repeat_refusal']
    else: raise AssertionError('field diagnostics accepted an existing output')
# IP_FIELD_INSTALLED_END
# IP_PACKET_INSTALLED_BEGIN
with section_timing('ip_post_extraction', sys.argv[2]):
    from msplatform.applications import ip_post_extraction_diagnostics as ipp_owner
    from msplatform.results.ip_post_extraction import read_ip_post_extraction_table
    from msplatform.io.manifest_records import file_record, guarded_input_records
    ipp_path=pathlib.Path(ipp_owner.__file__).resolve()
    assert ipp_path==rfe_purelib/'msplatform/applications/ip_post_extraction_diagnostics.py'
    for ipp_case in ('packet_empty','packet_extracted'):
        ipp_old=fixture['ip_exporters_old_witness'][ipp_case]
        ipp_case_root=root/('ip-'+ipp_case+'-'+sys.argv[2]);ipp_case_root.mkdir()
        ipp_run=ipp_case_root/'run';ipp_run.mkdir();ipp_out=ipp_case_root/'out'
        for ipp_rel,ipp_record in ipp_old['inputs'].items():
            ipp_bytes=ipa_zlib.decompress(ipa_base64.b64decode(ipp_record['zlib_base64'],validate=True))
            assert len(ipp_bytes)==ipp_record['size'] and hashlib.sha256(ipp_bytes).hexdigest()==ipp_record['sha256']
            ipp_file=ipp_run/ipp_rel;ipp_file.parent.mkdir(parents=True,exist_ok=True);ipp_file.write_bytes(ipp_bytes)
        ipp_canonical=ip_current_event_control(ipp_run,ipp_case_root/'current-control')
        with guarded_input_records([file_record(path) for path in ipp_run.rglob('*') if path.is_file()]):
            ipp_result=ipp_owner.export_post_extraction(ipp_run,ipp_out,canonical_state=ipp_canonical)
        for key,value in ipp_old['outcome'].items():
            if key=='source_run': assert pathlib.Path(ipp_result[key]).resolve()==ipp_run.resolve() and value=='<OWNED_RUN>'
            else: assert ipp_result[key]==value,(ipp_case,key)
        ipp_old_csv={'post_extraction_plane_states.csv','post_extraction_common_time_states.csv'}
        assert {p.name for p in ipp_out.iterdir()}==(set(ipp_old['output_sha256'])-ipp_old_csv)|{name.replace('.csv','.parquet') for name in ipp_old_csv}
        for name in ('plane_states','common_time_states'):
            table=read_ip_post_extraction_table(file_record(ipp_out/'post_extraction_statistics.json'),name)
            ip_assert_old_table_hash(table.to_pylist(),table.column_names,ipp_old['output_sha256']['post_extraction_'+name+'.csv'])
            assert not (ipp_out/('post_extraction_'+name+'.csv')).exists()
        ipp_stats=json.loads((ipp_out/'post_extraction_statistics.json').read_text(encoding='utf-8'))
        ipp_science={key:ipp_stats[key] for key in ipp_old['statistics']}
        if 'source_run' in ipp_science:
            assert pathlib.Path(ipp_science['source_run']).resolve()==ipp_run.resolve();ipp_science['source_run']='<OWNED_RUN>'
        assert ipp_science==ipp_old['statistics']
        ipp_meta=json.loads((ipp_out/'post_extraction_packet.metadata.json').read_text(encoding='utf-8'))
        assert pathlib.Path(ipp_meta.pop('source_run')).resolve()==ipp_run.resolve()
        expected_sources={ipp_run/'inputs/resolved_model.json',ipp_run/'inputs/diagnostics.json',ipp_run/'simion/samples.csv',ipp_canonical}
        source_records=ipp_meta.pop('source_records')
        assert {pathlib.Path(row['path']).resolve() for row in source_records}=={path.resolve() for path in expected_sources}
        for record in source_records:
            path=pathlib.Path(record['path']);assert hashlib.sha256(path.read_bytes()).hexdigest()==record['sha256']
        producer=ipp_meta.pop('producer');assert pathlib.Path(producer['path']).resolve()==ipp_path and producer['sha256']==hashlib.sha256(ipp_path.read_bytes()).hexdigest()
        images={}
        for row in ipp_meta.pop('outputs'):
            path=pathlib.Path(row['path']).resolve();assert path.parent==ipp_out.resolve()
            digest=hashlib.sha256(path.read_bytes()).hexdigest();assert digest==row['sha256'];images[path.name]=digest
        assert set(images)=={'post_extraction_packet.png','post_extraction_packet.svg'}
        assert images['post_extraction_packet.png']==ipp_old['output_sha256']['post_extraction_packet.png']
        assert ipp_meta.pop('schema_version')==2
        assert ipp_meta.pop('statistics')==file_record(ipp_out/'post_extraction_statistics.json',recorded_path='post_extraction_statistics.json')
        cohort=ipp_meta.pop('cohort');assert cohort==dict(source_count=ipp_result['source_count'],extracted_count=ipp_result['extracted_count'],packet_status=ipp_result['packet_status'],mother_particle_count=ipp_result['source_count'],mother_scope='explicit_full_mother')
        expected=dict(ipp_old['scientific_metadata']);expected.pop('cohort');assert ipp_meta==expected
        print('IP_PACKET_FIGURES_EQUAL='+json.dumps(dict(case=ipp_case,figures={k:v==ipp_old['output_sha256'][k] for k,v in images.items()})),flush=True)
        for rel,record in ipp_old['inputs'].items(): assert hashlib.sha256((ipp_run/rel).read_bytes()).hexdigest()==record['sha256']
        assert {p.relative_to(ipp_run).as_posix() for p in ipp_run.rglob('*') if p.is_file()}==set(ipp_old['inputs'])
        try: ipp_owner.export_post_extraction(ipp_run,ipp_out,canonical_state=ipp_canonical)
        except FileExistsError as error: assert dict(type=f'{type(error).__module__}.{type(error).__qualname__}',message=str(error))==ipp_old['repeat_refusal']
        else: raise AssertionError('packet export accepted existing output')
# IP_PACKET_INSTALLED_END
# IP_SECTION_INSTALLED_BEGIN
with section_timing('ip_section_diagnostics', sys.argv[2]):
    from msplatform.analysis import ip_section_diagnostics as ips_owner
    from msplatform.applications import ip_diagnostics as ips_application
    ips_path=pathlib.Path(ips_owner.__file__).resolve();assert ips_path==rfe_purelib/'msplatform/analysis/ip_section_diagnostics.py'
    ips_old=fixture['ip_exporters_old_witness']['sections'];ips_root=root/('ip-sections-'+sys.argv[2]);ips_root.mkdir()
    ips_run=ips_root/'run';ips_run.mkdir();ips_out=ips_root/'figures'
    for ips_rel,ips_record in ips_old['inputs'].items():
        ips_bytes=ipa_zlib.decompress(ipa_base64.b64decode(ips_record['zlib_base64'],validate=True))
        assert len(ips_bytes)==ips_record['size'] and hashlib.sha256(ips_bytes).hexdigest()==ips_record['sha256']
        ips_file=ips_run/ips_rel;ips_file.parent.mkdir(parents=True,exist_ok=True);ips_file.write_bytes(ips_bytes)
    from msplatform.io.manifest_records import file_record, guarded_input_records
    ips_canonical=ip_current_event_control(ips_run,ips_root/'current-control')
    with guarded_input_records([file_record(path) for path in ips_run.rglob('*') if path.is_file()]):
        assert ips_application.export_sections(ips_run,ips_out,ips_run/'results/synthetic_recorded_snapshot.csv',canonical_state=ips_canonical) is None
    assert {p.name for p in ips_out.iterdir()}==set(ips_old['output_sha256'])
    for ips_role,ips_expected in ips_old['roles'].items():
        ips_meta=json.loads((ips_out/(ips_role+'.metadata.json')).read_text(encoding='utf-8'))
        assert pathlib.Path(ips_meta.pop('source_run')).resolve()==ips_run.resolve()
        def ips_check_record(ips_row):
            ips_file=pathlib.Path(ips_row['path']).resolve();ips_rel=ips_file.relative_to(ips_run.resolve()).as_posix() if ips_file.is_relative_to(ips_run.resolve()) else 'current-canonical-control'
            assert hashlib.sha256(ips_file.read_bytes()).hexdigest()==ips_row['sha256']
            return dict(relative=ips_rel,sha256=ips_row['sha256'])
        ips_sources=[ips_check_record(row) for row in ips_meta.pop('sources')]
        assert ips_sources[:2]==ips_expected['sources'][:2]
        assert ips_sources[2]==dict(relative='current-canonical-control',sha256=hashlib.sha256(ips_canonical.read_bytes()).hexdigest())
        assert ips_check_record(ips_meta.pop('recorded_state_table'))==ips_expected['snapshot']
        ips_producer=ips_meta.pop('producer');assert pathlib.Path(ips_producer['path']).resolve()==ips_path
        assert ips_producer['sha256']==hashlib.sha256(ips_path.read_bytes()).hexdigest()
        ips_images={}
        for ips_row in ips_meta.pop('outputs'):
            ips_file=pathlib.Path(ips_row['path']).resolve();assert ips_file.parent==ips_out.resolve()
            ips_sha=hashlib.sha256(ips_file.read_bytes()).hexdigest();assert ips_sha==ips_row['sha256'];ips_images[ips_file.name]=ips_sha
        assert set(ips_images)==set(ips_expected['images']) and ips_meta==ips_expected['metadata']
        assert all(ips_images[name]==digest for name,digest in ips_expected['images'].items() if name.endswith('.png'))
        print('IP_SECTION_FIGURES_EQUAL='+json.dumps(dict(role=ips_role,figures={k:v==ips_expected['images'][k] for k,v in ips_images.items()})),flush=True)
    for ips_rel,ips_record in ips_old['inputs'].items(): assert hashlib.sha256((ips_run/ips_rel).read_bytes()).hexdigest()==ips_record['sha256']
    assert {p.relative_to(ips_run).as_posix() for p in ips_run.rglob('*') if p.is_file()}==set(ips_old['inputs'])
    try: ips_application.export_sections(ips_run,ips_out,ips_run/'results/synthetic_recorded_snapshot.csv',canonical_state=ips_canonical)
    except FileExistsError as ips_error:
        assert f'{type(ips_error).__module__}.{type(ips_error).__qualname__}'==ips_old['repeat_refusal']['type']
        assert pathlib.Path(str(ips_error)).resolve()==(ips_out/ips_old['repeat_refusal']['output_name']).resolve()
    else: raise AssertionError('section export accepted existing output')
# IP_SECTION_INSTALLED_END
# IP_GENERAL_INSTALLED_BEGIN
with section_timing('ip_general_diagnostics', sys.argv[2]):
    from msplatform.applications import ip_diagnostics as ipg_owner
    ipg_path=pathlib.Path(ipg_owner.__file__).resolve();assert ipg_path==rfe_purelib/'msplatform/applications/ip_diagnostics.py'
    ipg_old=fixture['ip_exporters_old_witness']['general_diagnostics'];ipg_root=root/('ip-general-'+sys.argv[2]);ipg_root.mkdir()
    ipg_run=ipg_root/'run';ipg_run.mkdir();ipg_out=ipg_root/'figures'
    for ipg_rel,ipg_record in ipg_old['inputs'].items():
        ipg_bytes=ipa_zlib.decompress(ipa_base64.b64decode(ipg_record['zlib_base64'],validate=True))
        assert len(ipg_bytes)==ipg_record['size'] and hashlib.sha256(ipg_bytes).hexdigest()==ipg_record['sha256']
        ipg_file=ipg_run/ipg_rel;ipg_file.parent.mkdir(parents=True,exist_ok=True);ipg_file.write_bytes(ipg_bytes)
    from msplatform.results import ip_diagnostics as ipg_product
    from msplatform.results.ip_post_extraction import read_ip_post_extraction_table
    from msplatform.io.manifest_records import file_record, guarded_input_records
    import numpy as ipg_np
    ipg_canonical=ip_current_event_control(ipg_run,ipg_root/'current-control')
    ipg_sample_record=file_record(ipg_owner.native_data_directory(ipg_run)/'samples.csv')
    try:
        ipg_owner.export_diagnostics(ipg_run,ipg_out,canonical_state=ipg_canonical)
    except ValueError as ipg_error:
        assert str(ipg_error)=='IP diagnostics require a selected typed or explicit historical sample record'
    else: raise AssertionError('general diagnostics accepted unbound historical samples')
    assert not ipg_out.exists()
    ipg_data=ipg_owner.prepare_data(ipg_run,canonical_state=ipg_canonical,historical_sample_record=ipg_sample_record)
    with guarded_input_records([file_record(path) for path in ipg_run.rglob('*') if path.is_file()]):
        ipg_summary=ipg_owner.export_diagnostics(ipg_run,ipg_out,canonical_state=ipg_canonical,historical_sample_record=ipg_sample_record)
    ipg_scalars={key:value for key,value in ipg_summary.items() if key not in {'kind','tables','table_context'}}
    assert ipg_scalars.pop('schema_version')==2;ipg_scalars['schema_version']=1
    assert ipg_scalars==ipg_old['outcome']
    retired={'diagnostic_snapshots.csv','diagnostic_census.csv','diagnostic_losses.csv','post_extraction_plane_states.csv','post_extraction_common_time_states.csv'}
    current={'diagnostic_snapshots.parquet','diagnostic_census.parquet','post_extraction_plane_states.parquet','post_extraction_common_time_states.parquet'}
    assert {p.name for p in ipg_out.iterdir()}==(set(ipg_old['output_sha256'])-retired)|current
    snapshots=[]
    for label,ipg_time in ipg_data['snapshots']: snapshots.extend(dict(snapshot=label,**row) for row in ipg_owner.census(ipg_data,ipg_time)[1])
    times=sorted({*(float(t) for t in ipg_np.arange(0,ipg_data['config']['baseline']['schedule']['terminal_us'],ipg_data['contract']['evolution_interval_us'])),ipg_data['config']['baseline']['schedule']['terminal_us'],*(time for _,time in ipg_data['snapshots'])})
    census=[ipg_owner.census(ipg_data,time)[0] for time in times]
    losses=[dict(particle_id=pid,**row) for pid,row in sorted(ipg_data['terminals'].items()) if row['reason']!='acceptance_surface']
    for name,rows in dict(snapshots=snapshots,census=census,losses=losses).items():
        fields=ipg_product.SNAPSHOTS if name=='snapshots' else ('particle_id','t_us',*ipg_product.VALUES,'kinetic_energy_ev','reason','electrode_id') if name=='losses' else list(rows[0])
        ip_assert_old_table_hash(rows,fields,ipg_old['output_sha256']['diagnostic_'+name+'.csv'])
        if name=='losses':
            assert not (ipg_out/'diagnostic_losses.parquet').exists()
            try: ipg_product.read_ip_diagnostic_table(file_record(ipg_out/'diagnostics_summary.json'),'losses')
            except ValueError: pass
            else: raise AssertionError('derived loss subset became a default product')
        else:
            expected=[{key:str(value) if key=='electrode_id' else value for key,value in row.items()} for row in rows]
            assert ipg_product.read_ip_diagnostic_table(file_record(ipg_out/'diagnostics_summary.json'),name).to_pylist()==expected
    for name in ('plane_states','common_time_states'):
        table=read_ip_post_extraction_table(file_record(ipg_out/'post_extraction_statistics.json'),name)
        ip_assert_old_table_hash(table.to_pylist(),table.column_names,ipg_old['output_sha256']['post_extraction_'+name+'.csv'])
    for name,expected in ipg_old['jsons'].items():
        actual=json.loads((ipg_out/name).read_text(encoding='utf-8'))
        if name=='diagnostics_summary.json': actual=ipg_scalars
        elif name=='post_extraction_statistics.json':
            actual={key:actual[key] for key in expected}
            assert pathlib.Path(actual['source_run']).resolve()==ipg_run.resolve();actual['source_run']='<OWNED_RUN>'
        assert actual==expected,name
    for ipg_role,ipg_expected in ipg_old['roles'].items():
        ipg_meta=json.loads((ipg_out/(ipg_role+'.metadata.json')).read_text(encoding='utf-8'))
        assert pathlib.Path(ipg_meta.pop('source_run')).resolve()==ipg_run.resolve();ipg_records=[]
        ipg_sources=ipg_meta.pop('source_records')
        for ipg_row in ipg_sources:
            ipg_file=pathlib.Path(ipg_row['path']).resolve();ipg_rel=ipg_file.relative_to(ipg_run.resolve()).as_posix() if ipg_file.is_relative_to(ipg_run.resolve()) else 'current-canonical-control'
            assert hashlib.sha256(ipg_file.read_bytes()).hexdigest().upper()==ipg_row['sha256'] and ipg_file.stat().st_size==ipg_row['bytes']
            ipg_records.append(dict(relative=ipg_rel,sha256=ipg_row['sha256'],bytes=ipg_row['bytes']))
        expected_sources={ipg_run/'inputs/resolved_model.json',ipg_run/'inputs/diagnostics.json',ipg_canonical,ipg_run/'simion/samples.csv',ipg_run/'inputs/source_context.json'}
        assert {pathlib.Path(row['path']).resolve() for row in ipg_sources}=={path.resolve() for path in expected_sources}
        assert pathlib.Path(ipg_meta.pop('code_source_path')).resolve()==ipg_path
        assert ipg_meta.pop('code_sha256')==hashlib.sha256(ipg_path.read_bytes()).hexdigest().upper();ipg_images={}
        for ipg_row in ipg_meta.pop('outputs'):
            ipg_file=pathlib.Path(ipg_row['path']).resolve();assert ipg_file.parent==ipg_out.resolve()
            ipg_sha=hashlib.sha256(ipg_file.read_bytes()).hexdigest().upper();assert ipg_sha==ipg_row['sha256'] and ipg_row['format']==ipg_file.suffix.lstrip('.')
            ipg_images[ipg_file.name]=ipg_sha
        assert set(ipg_images)==set(ipg_expected['images']) and ipg_meta==ipg_expected['metadata']
        assert all(ipg_images[name]==digest for name,digest in ipg_expected['images'].items() if name.endswith('.png'))
        print('IP_GENERAL_FIGURES_EQUAL='+json.dumps(dict(role=ipg_role,figures={k:v==ipg_expected['images'][k] for k,v in ipg_images.items()})),flush=True)
    for ipg_rel,ipg_record in ipg_old['inputs'].items(): assert hashlib.sha256((ipg_run/ipg_rel).read_bytes()).hexdigest()==ipg_record['sha256']
    assert {p.relative_to(ipg_run).as_posix() for p in ipg_run.rglob('*') if p.is_file()}==set(ipg_old['inputs'])
    try: ipg_owner.export_diagnostics(ipg_run,ipg_out,canonical_state=ipg_canonical,historical_sample_record=ipg_sample_record)
    except FileExistsError as ipg_error:
        assert dict(type=f'{type(ipg_error).__module__}.{type(ipg_error).__qualname__}',message=str(ipg_error))==ipg_old['repeat_refusal']
    else: raise AssertionError('general diagnostics accepted existing output')
# IP_GENERAL_INSTALLED_END
# IP_MISSING_OWNER_INSTALLED_BEGIN
with section_timing('ip_missing_owners', sys.argv[2]):
    for ipm_name in ('msplatform.applications.ip_population_analysis','msplatform.components.ion_processor.population_analysis',
                     'msplatform.applications.ip_diagnostics','msplatform.analysis.ip_diagnostics','msplatform.components.ion_processor.diagnostic_geometry',
                     'msplatform.analysis.ip_section_diagnostics','msplatform.applications.ip_post_extraction_diagnostics',
                     'msplatform.analysis.ip_post_extraction_diagnostics','msplatform.results.ip_diagnostics','msplatform.results.ip_post_extraction',
                     'msplatform.analysis.ip_field_diagnostics','msplatform.analysis.ip_extraction_force_budget',
                     'msplatform.results.ip_continuation','msplatform.results.ip_particle_state'):
        ipm_file=rfe_purelib.joinpath(*ipm_name.split('.')).with_suffix('.py');ipm_original=ipm_file.read_bytes()
        ipm_held=ipm_file.with_suffix('.py.ip-held');assert not ipm_held.exists();ipm_file.rename(ipm_held)
        try:
            ipm_missing=subprocess.run([sys.executable,'-I','-B','-X','utf8','-c',rfe_child,rfe_blocked,ipm_name],
                                       cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
            assert ipm_missing.returncode!=0 and not ipm_missing.stdout,ipm_missing.stderr
            assert 'ModuleNotFoundError' in ipm_missing.stderr and ipm_name in ipm_missing.stderr,ipm_missing.stderr
        finally:
            ipm_held.rename(ipm_file)
        assert ipm_file.read_bytes()==ipm_original
    for ipm_retired in ('analysis','diagnostics','section_diagnostics','post_extraction_diagnostics'):
        assert installed_missing_module('msplatform.workflows.ion_processor.'+ipm_retired)
        assert not (rfe_purelib/'msplatform/workflows/ion_processor'/ (ipm_retired+'.py')).exists()
    for ipm_legacy in ('diagnostics.py','section_diagnostics.py','post_extraction_diagnostics.py','field_diagnostics.py','extraction_force_budget.py'):
        assert not (rfe_purelib/'projects/ion_processor/analysis'/ipm_legacy).exists()
# IP_MISSING_OWNER_INSTALLED_END
# TOF_MASS_SPECTRUM_INSTALLED_BEGIN
with section_timing('tof_mass_spectrum', sys.argv[2]):
    import base64 as tms_base64
    import io as tms_io
    import platform as tms_platform
    import pandas as tms_pd
    from msplatform.applications import mass_spectrum as tms_fit
    from msplatform.analysis.spectra.calibration import fit_calibration as tms_calibrate
    from msplatform.results import historical_mass_spectrum as tms_owner
    from msplatform.results import mass_spectrum as tms_products
    from msplatform.results import single_reflection_particle_table as tms_reader
    tms_purelib = pathlib.Path(sysconfig.get_path('purelib')).resolve()
    tms_names = ('msplatform.results.historical_mass_spectrum', 'msplatform.results.single_reflection_particle_table', 'msplatform.applications.mass_spectrum')
    assert installed_find_spec('msplatform.workflows.single_reflection_mass_spectrum') is None
    assert installed_find_spec('msplatform.analysis.mass_spectrum') is None
    assert installed_find_spec('msplatform.compute.mass_spectrum') is None
    tms_modules = (tms_owner, tms_reader, tms_fit)
    tms_files = tuple(pathlib.Path(module.__file__).resolve() for module in tms_modules)
    for name, path in zip(tms_names, tms_files, strict=True):
        assert path == tms_purelib.joinpath(*name.split('.')).with_suffix('.py'), (name,path)
    assert tms_owner.particle_table is tms_reader
    # Exercise the installed reader's real Excel engine and exact lexical IDs.
    tms_excel_root = root/('tof-mass-spectrum-excel-'+sys.argv[2]);tms_excel_root.mkdir()
    for label, ids in (
        ('valid',['9007199254740993.0','9223372036854775807','9.223372036854775806e18']),
        ('duplicate',['9007199254740993','9007199254740993.0','3']),
        ('fractional',['1.00000000000000001','2','3']),
    ):
        workbook = tms_excel_root/(label+'.xlsx')
        tms_pd.DataFrame({'Ion':ids,'TofUs':[71.9,72.0,72.1]}).to_excel(workbook,index=False,engine='openpyxl')
        workbook_before = workbook.read_bytes()
        table, source_format = tms_reader.read_source_table(workbook)
        assert source_format == 'Excel human import'
        if label == 'valid':
            normalized, metadata = tms_reader.normalize_particle_table(table,source_format,0.0,0.0)
            assert normalized['particle_id'].tolist() == [9007199254740993,9223372036854775807,9223372036854775806]
            assert str(normalized['particle_id'].dtype) == 'int64' and not metadata['particle_id_generated']
            assert normalized['tof_us'].tolist() == [71.9,72.0,72.1]
        else:
            try: tms_reader.normalize_particle_table(table,source_format,0.0,0.0)
            except ValueError as exc:
                assert ('Duplicate particle_id' if label == 'duplicate' else 'particle IDs') in str(exc)
            else: raise AssertionError('invalid Excel particle ID accepted: '+label)
        assert workbook.read_bytes() == workbook_before
    tms_inputs = fixture['tof_mass_spectrum_inputs']; tms_old = fixture['tof_mass_spectrum_old_witness']
    tms_mode = pathlib.Path(tms_inputs['mode']); tms_comsol = pathlib.Path(tms_inputs['comsol_dir'])
    tms_simion = pathlib.Path(tms_inputs['simion']); tms_geometry = pathlib.Path(tms_inputs['geometry'])
    tms_paths = [tms_mode,tms_simion,tms_geometry,*sorted(tms_comsol.glob('*.csv'))]
    assert len(tms_paths) == 8 and set(path.name for path in tms_paths) == set(tms_old['inputs'])
    tms_before = {path:path.read_bytes() for path in tms_paths}
    for path, data in tms_before.items():
        record = tms_old['inputs'][path.name]
        assert data == tms_base64.b64decode(record['base64'],validate=True)
        assert len(data) == record['bytes'] and hashlib.sha256(data).hexdigest() == record['sha256']
    tms_root = root/('tof-mass-spectrum-'+sys.argv[2]);tms_root.mkdir()
    tms_output = tms_root/'output'
    tms_result = tms_fit.analyze_mass_spectrum(**tms_owner.read_mass_spectrum_inputs(tms_mode,tms_comsol,tms_simion,tms_geometry),
        output_dir=tms_output,python_version=tms_platform.python_version())
    tms_metrics_raw = (tms_output/'mass_spectrum_metrics.json').read_bytes()
    assert json.loads(tms_metrics_raw) == tms_result
    assert tms_result['python'] == tms_platform.python_version()
    tms_expected = tms_old['result']
    assert (tms_result['schema_version'], tms_result['role']) == (4, 'oa_tof_recorded_mass_spectrum_analysis')
    assert tms_result['species_count'] == len({row['species_id'] for row in tms_expected['species']})
    assert set(tms_result['inputs']) == set(tms_expected['inputs']) | {'resolved_geometry'}
    assert tms_result['inputs']['resolved_geometry'] == hashlib.sha256(tms_before[tms_geometry]).hexdigest().upper()
    assert {key:value for key,value in tms_result['inputs'].items() if key != 'resolved_geometry'} == tms_expected['inputs']
    tms_common = {'python','inputs','schema_version','role','tables','species_count','species','peak_shape_comparisons'}
    assert {key:value for key,value in tms_result.items() if key not in tms_common} == {key:value for key,value in tms_expected.items() if key not in tms_common}
    tms_metrics_record = tms_old['outputs']['mass_spectrum_metrics.json']
    tms_old_metrics = tms_base64.b64decode(tms_metrics_record['base64'],validate=True)
    assert len(tms_old_metrics) == tms_metrics_record['bytes'] and hashlib.sha256(tms_old_metrics).hexdigest() == tms_metrics_record['sha256']
    assert json.loads(tms_old_metrics) == tms_expected
    assert (json.dumps(tms_result,indent=2,ensure_ascii=False)+'\n').replace('\n',os.linesep).encode('utf-8') == tms_metrics_raw
    assert set(path.name for path in tms_output.iterdir()) == set(tms_owner.OUTPUT_NAMES)
    assert set(tms_result['tables']) == set(tms_products.TABLE_NAMES)
    for kind, reference in tms_result['tables'].items():
        table = tms_products.read_mass_spectrum_table(tms_output,reference)
        if kind in {'species','peak_shape_comparisons'}:
            assert table.to_pylist() == tms_expected[kind]
        old_csv = pathlib.Path(reference['path']).with_suffix('.csv').name
        record = tms_old['outputs'][old_csv]
        data = tms_base64.b64decode(record['base64'],validate=True)
        assert len(data) == record['bytes'] and hashlib.sha256(data).hexdigest() == record['sha256']
        expected = tms_pd.read_csv(tms_io.BytesIO(data),float_precision='round_trip')
        tms_pd.testing.assert_frame_equal(table.to_pandas(),expected,check_dtype=False,
                                          check_exact=False,rtol=1e-14,atol=0.0)
    for name, record in tms_old['outputs'].items():
        if name.endswith('.png'):
            data = (tms_output/name).read_bytes()
            assert data.startswith(b'\x89PNG\r\n\x1a\n') and len(data)>8
            print('TOF_MASS_SPECTRUM_PNG_IDENTITY='+json.dumps(dict(name=name,old_sha256=record['sha256'],
                old_bytes=record['bytes'],actual_sha256=hashlib.sha256(data).hexdigest(),actual_bytes=len(data))),flush=True)
    print('TOF_MASS_SPECTRUM_PYTHON='+json.dumps(dict(original=tms_expected['python'],installed=tms_result['python'])),flush=True)
    for name,tof,mz in (('rank',[10.,10.,10.],[1.,4.,9.]),('negative',[1.,2.,3.],[1.,-4.,9.]),
                        ('overflow',[1e308,1.1e308,1.2e308],[1.,4.,9.])):
        try: tms_calibrate(np.asarray(tof),np.asarray(mz))
        except Exception as exc:
            assert {'type':type(exc).__module__+'.'+type(exc).__qualname__,'message':str(exc)} == tms_old['failures'][name]
        else: raise AssertionError('calibration refusal missing: '+name)
    try: tms_fit.analyze_mass_spectrum(**tms_owner.read_mass_spectrum_inputs(tms_mode,tms_comsol,tms_simion,tms_root/'missing-geometry.json'),
        output_dir=tms_root/'missing-geometry-output',python_version=tms_platform.python_version())
    except FileNotFoundError as exc: assert pathlib.Path(exc.filename) == tms_root/'missing-geometry.json'
    else: raise AssertionError('missing explicit geometry accepted')
    assert not (tms_root/'missing-geometry-output').exists()
    tms_mode_doc = json.loads(tms_mode.read_text(encoding='utf-8'))
    for solver in ('COMSOL','SIMION'):
        tms_case = tms_root/('invalid-id-'+solver); tms_case.mkdir()
        tms_case_comsol = tms_case/'comsol';shutil.copytree(tms_comsol,tms_case_comsol)
        tms_case_simion = tms_case/'simion.csv';shutil.copyfile(tms_simion,tms_case_simion)
        tms_bad = tms_case_comsol/(str(tms_mode_doc['species'][0]['species_id'])+'.csv') if solver == 'COMSOL' else tms_case_simion
        tms_frame = tms_pd.read_csv(tms_bad,dtype=str);tms_frame.loc[0,'Ion']='1.9';tms_frame.to_csv(tms_bad,index=False)
        try: tms_fit.analyze_mass_spectrum(**tms_owner.read_mass_spectrum_inputs(tms_mode,tms_case_comsol,tms_case_simion,tms_geometry),
            output_dir=tms_case/'output',python_version=tms_platform.python_version())
        except ValueError as exc: assert 'particle ID' in str(exc) or 'particle_id' in str(exc),str(exc)
        else: raise AssertionError('invalid original particle ID accepted: '+solver)
        assert not (tms_case/'output').exists()
    assert all(path.read_bytes() == data for path,data in tms_before.items())
    tms_child = r"""import importlib,importlib.abc,json,os,pathlib,sys
""" + installed_author_guard() + r"""importlib.import_module(sys.argv[2])
"""
    for name,path in zip(tms_names,tms_files,strict=True):
        original=path.read_bytes();held=path.with_suffix(path.suffix+'.tof-spectrum-held');assert not held.exists();path.rename(held)
        try:
            missing=subprocess.run([sys.executable,'-I','-B','-X','utf8','-c',tms_child,
                json.dumps([str(path) for path in blocked_source_roots]),name],cwd=tms_root,
                capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
            assert missing.returncode != 0 and 'ModuleNotFoundError' in missing.stderr and name in missing.stderr,missing.stderr
        finally: held.rename(path)
        assert path.read_bytes() == original
# TOF_MASS_SPECTRUM_INSTALLED_END
# TOF_MASS_STUDY_INSTALLED_BEGIN
with section_timing('tof_mass_study', sys.argv[2]):
    from msplatform.applications import historical_mass_analysis as mass_reader_application
    from msplatform.applications import historical_mass_spectrum_worker as mass_worker
    from msplatform.results import historical_mass_spectrum as mass_reader
    runtime_purelib = pathlib.Path(sysconfig.get_path('purelib'))
    assert not (runtime_purelib / 'msplatform/backends/simion/formal_runtime.py').exists()
    assert not (runtime_purelib / 'msplatform/workflows/oa_formal/stage_formal_simion_runtime.py').exists()
    assert not (runtime_purelib / 'msplatform/adapters/simion/runtime_materialization.py').exists()
    installed_root = pathlib.Path(sysconfig.get_path('purelib')).resolve()
    for module in (mass_reader_application, mass_worker, mass_reader):
        assert pathlib.Path(module.__file__).resolve().is_relative_to(installed_root)
    assert (installed_root/'msplatform/adapters/comsol/launcher/run_comsol_r2025b.ps1').is_file()
    study_root = root/('tof-mass-study-'+sys.argv[2]);study_root.mkdir()
    for retired in ('msplatform.workflows.single_reflection_mass_spectrum_study',
                    'msplatform.workflows.single_reflection_mass_spectrum_worker',
                    'msplatform.backends.comsol.oatof_retrace', 'msplatform.backends.simion.mass_spectrum',
                    'msplatform.workflows.historical_mass_analysis', 'msplatform.execution.historical_mass_spectrum_worker',
                    'msplatform.compute.mass_spectrum'):
        assert installed_missing_module(retired), retired
    completion_path = study_root/'completion.json'
    completion_path.write_text(json.dumps(dict(schema_version=1,role='comsol_launcher_completion',
        run_id='installed-study',operations=[dict(observation=dict(exit_confirmed=True,returncode=0,
            process_id=17,process_started_at_utc_ticks=1))],host_release=dict(
                inherited=True,token='installed-fixture',error=None))),encoding='utf-8')
    completion = mass_reader._historical_comsol_completion(completion_path,run_id='installed-study')
    assert completion['role'] == 'comsol_launcher_completion'
    try: mass_reader._historical_comsol_completion(completion_path,run_id='wrong-run')
    except ValueError: pass
    else: raise AssertionError('historical completion accepted wrong run identity')
    from msplatform.results.oa_simion_history import read_historical_simion_delivery
    from msplatform.io.manifest_records import file_record as stable_record
    stable_fixture = fixture['oa_historical_simion_delivery']
    original = pathlib.Path(stable_fixture['root'])
    before = {p.relative_to(original):p.read_bytes() for p in original.rglob('*') if p.is_file()}
    stable = pathlib.Path(stable_fixture['stable'])
    delivery = read_historical_simion_delivery(stable_record(stable), formal_root=pathlib.Path(stable_fixture['formal']))
    assert set(delivery['required_paths'])=={'iob','con','program','fly2','ion'} and len(delivery['records'])==6
    assert before=={p.relative_to(original):p.read_bytes() for p in original.rglob('*') if p.is_file()}
    print('TOF_MASS_STUDY_INSTALLED=PASS ARM='+sys.argv[2],flush=True)
# TOF_MASS_STUDY_INSTALLED_END
# Retained single-reflection checkpoint diagnostics are installed independently
# of the withdrawn local frontend. Preserve its physically missing-module check.
from msplatform.analysis import flight_checkpoint_diagnostics as checkpoint_diagnostics
checkpoint_path = pathlib.Path(checkpoint_diagnostics.__file__).resolve()
assert checkpoint_path.is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve())
checkpoint_original = checkpoint_path.read_bytes()
checkpoint_held = checkpoint_path.with_suffix('.checkpoint-probe-held')
assert not checkpoint_held.exists()
with temporarily_hide_selected(checkpoint_path, checkpoint_held):
    fresh = subprocess.run([sys.executable,'-I','-B','-c',
        'import importlib; importlib.import_module("msplatform.analysis.flight_checkpoint_diagnostics")'],
        cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
    assert fresh.returncode != 0 and 'flight_checkpoint_diagnostics' in fresh.stderr
assert checkpoint_path.read_bytes() == checkpoint_original
assert installed_missing_module('msplatform.workflows.single_reflection_flight.checkpoint_diagnostics')

# Withdrawn local and cooled workflows have no installed executable modules.
for retired_module in (
    "msplatform.workflows.cooled_frontend",
    "msplatform.workflows.local_frontend",
    "msplatform.components.ion_processor.cooled_buncher",
    "msplatform.components.ion_processor.cooled_field_design",
    "msplatform.backends.simion.cooled_frontend_geometry",
    "msplatform.backends.simion.ip_frontend_geometry",
    "msplatform.backends.simion.rf_finite_geometry",
    "msplatform.backends.simion.assembly_geometry",
    "msplatform.backends.simion.dual_cone_geometry",
    "msplatform.backends.simion.oa_focus_source",
    "msplatform.workflows.oa_focus_analysis",
    "msplatform.workflows.rf_stationary",
    "msplatform.workflows.connection_inputs",
    "msplatform.backends.simion.rf_tracing_program",
    "msplatform.backends.simion.rf_tracing_execution",
    "msplatform.backends.simion.gas_runtime",
    "msplatform.backends.simion.terminal_evidence",
    "msplatform.backends.simion.mr_observations",
    "msplatform.backends.simion.mr_event_analysis",
    "msplatform.backends.simion.rf_observations",
    "msplatform.backends.simion.rf_field_checkpoint",
    "msplatform.backends.simion.rf_continuation",
    "msplatform.backends.simion.model_view_preparation",
    "msplatform.backends.simion.bare_frontend_geometry",
    "msplatform.adapters.simion.bare_frontend_geometry",
    "msplatform.workflows.rf_batch_continuation",
    "msplatform.compute.oa_detector_analysis",
    "msplatform.compute.oa_peak_analysis",
    "msplatform.workflows.historical_comsol_detector",
    "msplatform.workflows.oa_tof_design.paper1_c4_locked_prediction",
    "msplatform.backends.simion.rf_tracing_collection",
    "msplatform.backends.simion.tracing_collection",
    "msplatform.backends.simion.ip_assembly_geometry",
    "msplatform.backends.simion.ip_mr_geometry",
    "msplatform.backends.simion.particle_data",
    "msplatform.backends.simion.particle_batching",
    "msplatform.backends.simion.mr_bunch_source",
    "msplatform.backends.simion.dual_cone_stages",
    "msplatform.backends.simion.dual_cone_stage_execution",
    "msplatform.backends.simion.dual_cone_transport_execution",
    "msplatform.backends.simion.dual_cone_transport",
    "msplatform.backends.simion.dual_cone_particle_data",
    "msplatform.backends.simion.mrtof_batch_flight",
    "msplatform.backends.simion.tracing_field_observation",
    "msplatform.backends.simion.tracing_units",
    "msplatform.execution.workflow_publication",
    "msplatform.workflows.mr_design.mirror_exact_k_operating_point",
    "msplatform.workflows.rf_mass_filter.research",
    "msplatform.workflows.rf_mass_filter.finite_length",
    "msplatform.workflows.rf_mass_filter.reference",
    "msplatform.workflows.dual_cone_transport",
    "msplatform.workflows.oa_tof_design.three_zone_t5_simion_candidate",
    "msplatform.workflows.oa_tof_design.ideal_acceptance_300mm_simion_candidate",
    "msplatform.workflows.oa_tof_design.paper1_c3_j3_mapping",
    "msplatform.workflows.oa_tof_design.paper1_c3_j3_publish",
    "msplatform.workflows.oa_tof_design.analyze_square_cylindrical_axis_target",
    "msplatform.workflows.oa_tof_design.paper1_c3_j3_real_field_analysis",
    "msplatform.workflows.oa_tof_design.analyze_ideal_acceptance_aperture_campaign",
    "msplatform.workflows.oa_tof_design.analyze_ideal_acceptance_aperture_full_flight",
    "msplatform.workflows.oa_tof_design.publish_ideal_acceptance_aperture_comparison",
    "msplatform.workflows.ion_processor.gui_replay",
    "msplatform.backends.simion.ip_gui_replay",
    "msplatform.results.ip_gui_replay",
    "msplatform.compute.oa_mr",
    "msplatform.backends.simion.numerics",
    "msplatform.adapters.simion.numerics",
    "msplatform.workflows.rf_simion_geometry",
    "msplatform.analysis.vector_field_samples",
):
    assert installed_find_spec(retired_module) is None, retired_module
for gui_module in ('inputs.ip_gui_replay', 'applications.ip_gui_replay', 'adapters.simion.ip_gui_replay',
                   'analysis.ip_gui_replay', 'io.ip_sample_table', 'io.ip_native_events',
                   'results.ip_particle_state'):
    gui_spec = installed_find_spec('msplatform.' + gui_module)
    assert gui_spec and pathlib.Path(gui_spec.origin).resolve().is_relative_to(
        pathlib.Path(sysconfig.get_path('purelib')).resolve()), gui_module
mr_events = root / ('installed-mr-events-' + sys.argv[2])
mr_events.mkdir()
mr_contract = mr_events / 'derived.json'
mr_contract.write_text(json.dumps({
    'particle_source': {'center_particle_count': 1},
    'nominal': {'target_drift_period_ratio': 25.5,
                'fast_path_symmetry': 'opposite_mirror_turn__z_reflected_nonoverlapping'},
}), encoding='utf-8')
mr_fly2 = mr_events / 'center.fly2'
mr_fly2.write_text('particles { standard_beam { n = 1 } }\n', encoding='utf-8')
mr_source_manifest = mr_events / 'source.json'
mr_source_manifest.write_text(json.dumps({
    'schema_version': 2,
    'derived_contract': {'filename': mr_contract.name, 'sha256': hashlib.sha256(mr_contract.read_bytes()).hexdigest()},
    'center_fly2': {'filename': mr_fly2.name, 'sha256': hashlib.sha256(mr_fly2.read_bytes()).hexdigest(),
                    'particle_count_contract_key': 'center_particle_count', 'particle_count': 1,
                    'expected_particle_ids': [1], 'expected_particle_ids_sha256': hashlib.sha256(b'[1]').hexdigest()},
}), encoding='utf-8')
mr_log = mr_events / 'native.log'
mr_log.write_text(
    'MRTOF_EVENT terminal ion=1 splat=-1 t_us=100 turns=2 x_mm=0 y_mm=0 z_mm=0 '
    'vx_mm_us=0 vy_mm_us=0 vz_mm_us=0 central_crossings=2\nstatus,Fly completed. 1 splats\n',
    encoding='utf-8',
)
mr_originals = {path: path.read_bytes() for path in (mr_contract, mr_fly2, mr_source_manifest, mr_log)}
mr_report = mr_events / 'report.json'
mr_report_cli = [sys.executable, '-I', '-B', '-X', 'utf8', '-m', 'msplatform.cli', 'mr-recorded-event-report',
                 '--log', str(mr_log), '--output', str(mr_report), '--recorded-input-manifest',
                 str(mr_source_manifest), '--recorded-source-key', 'center_fly2']
mr_result = subprocess.run(mr_report_cli, cwd=mr_events, capture_output=True, text=True, encoding='utf-8', timeout=30)
assert mr_result.returncode == 0 and 'MRTOF_EVENT_ANALYSIS=PASS' in mr_result.stdout, (mr_result.stdout, mr_result.stderr)
mr_data = json.loads(mr_report.read_bytes())
assert mr_data['particle_terminal_count'] == 1 and mr_data['event_integrity_passed'] is True
assert mr_data['log_sha256'] == hashlib.sha256(mr_originals[mr_log]).hexdigest()
assert all(path.read_bytes() == raw for path, raw in mr_originals.items())
mr_alias = mr_events / 'log-alias.json'
mr_alias.hardlink_to(mr_log)
for mr_rejected_path in (*mr_originals, mr_alias):
    mr_rejected_cli = list(mr_report_cli)
    mr_rejected_cli[mr_rejected_cli.index('--output') + 1] = str(mr_rejected_path)
    mr_rejected_report = subprocess.run(mr_rejected_cli, cwd=mr_events, capture_output=True,
        text=True, encoding='utf-8', timeout=30, check=False)
    assert mr_rejected_report.returncode == 1 and 'report output aliases a recorded input' in mr_rejected_report.stdout
    assert all(path.read_bytes() == raw for path, raw in mr_originals.items()) and mr_alias.samefile(mr_log)
from msplatform.adapters.simion import tracing_program as installed_tracing_program
assert not hasattr(installed_tracing_program, "build_local_frontend_program")
assert callable(installed_tracing_program._resolve_standalone_dynamic_field_bank)
assert not hasattr(installed_tracing_program, 'STANDALONE_DYNAMIC_FIELD_BANK_ROLE')
assert installed_missing_module('msplatform.backends.simion.field_bank')
from msplatform.adapters.simion import field_bank as installed_field_bank
assert pathlib.Path(installed_field_bank.__file__).resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')))
assert installed_field_bank.field_bank({'working_points': [{'kind': 'off'}]}, ['parent']) == {
    'schema_version': 2, 'role': 'rf_oatof_simion_standalone_dynamic_field_bank',
    'runtime_representation': 'standalone_operating_pa_explicit_dynamic_v1',
    'dynamic_roles': [{'role': 'coarse_frontend', 'instance_index': 1,
                       'carrier_pa_basename': 'frontend.carrier_off.pa'}],
}
from msplatform.adapters.simion.resources import NATIVE_RESOURCES as installed_native_resources
assert installed_find_spec('msplatform.backends.simion.resources') is None
simion_pure = pathlib.Path(sysconfig.get_path('purelib')).resolve()
simion_resources = simion_pure / 'msplatform/adapters/simion/resources'
for retired_resource in ('mrtof_candidate.lua', 'candidate_voltage_map.lua'):
    assert not (simion_resources / retired_resource).exists(), retired_resource
for current_resource in ('mr_transport.lua', 'mr_electrode_voltages.lua'):
    assert (simion_resources / current_resource).is_file(), current_resource
for simion_owner_name in (
    'native_io', 'workbench_seed', 'lua_serialization',
    'native_surface_state', 'standalone_pa_composition', 'ion_table',
    'gem_primitives', 'gem_domain', 'rf_electrode_mapping',
    'tof_electrode_mapping', 'native_completion',
    'rf_geometry', 'rf_reference_geometry',
):
    assert installed_find_spec('msplatform.backends.simion.' + simion_owner_name) is None
    simion_spec = installed_find_spec('msplatform.adapters.simion.' + simion_owner_name)
    assert pathlib.Path(simion_spec.origin).resolve() == simion_pure / 'msplatform' / 'adapters' / 'simion' / (simion_owner_name + '.py')
from msplatform.contracts import transport_interface as installed_transport_interface
assert pathlib.Path(installed_transport_interface.__file__).resolve() == simion_pure / 'msplatform/contracts/transport_interface.py'
assert installed_transport_interface.normalize_cell_mm_xyz(.2) == {'x':.2,'y':.2,'z':.2}
assert not {"cooled_frontend.lua", "sample_cooled_field.lua"} & installed_native_resources
from importlib.resources import files as installed_resource_files
for retired_resource in ("cooled_frontend.lua", "sample_cooled_field.lua"):
    assert not (simion_pure / "msplatform/backends/simion/resources" / retired_resource).is_file()

# IP exact CSG sections: pure installed geometry, not a renderer or native PA.
from msplatform.components.ion_processor import section_geometry as ip_sections
assert pathlib.Path(ip_sections.__file__).resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve())
ip_wedge = dict(shape='convex_polyhedron',vertices_mm=[[x,y,z] for x in (0,10) for y,z in ((0,0),(2,0),(0,2))])
ip_cut_metal = dict(solids=[dict(shape='box',min_mm=[0,-2,-2],max_mm=[10,2,2])],
                    cutouts=[dict(shape='box',min_mm=[3,-1,-3],max_mm=[7,1,3])])
ip_section_results = dict(
    bounds=ip_sections.world_bounds(ip_wedge,0),
    wedge=ip_sections.section(ip_wedge,'cross',5,0),
    centroid=ip_sections.section_centroid(*ip_sections.section(ip_wedge,'cross',5,0)),
    metal=ip_sections.parts(ip_cut_metal,'long',0,0),
    cylinder=ip_sections.section(dict(shape='cylinder_x',x_min_mm=0,x_max_mm=29,
        center_y_mm=0,center_z_mm=2.5,radius_mm=.5),'top',0,0),
    subtract=ip_sections.subtract((0,0,10,10),(3,2,7,8)))
assert ip_section_results['bounds'] == ([-2,0,-2],[0,10,0])
assert ip_section_results['centroid'] == (-2/3,-2/3)
assert sum((c-a)*(d-b) for kind,(a,b,c,d) in ip_section_results['metal']) == 32
assert ip_section_results['cylinder'] == ('rect',(0,-3.,29,-2.))
assert ip_section_results['subtract'] == [(0,0,3,10),(7,0,10,10),(3,0,7,2),(3,8,7,10)]
assert ip_sections.section(ip_wedge,'cross',11,0) is None
ip_module_path=pathlib.Path(ip_sections.__file__)
ip_module_hold=ip_module_path.with_suffix('.missing-test-held')
with temporarily_hide_selected(ip_module_path, ip_module_hold):
    ip_section_missing=subprocess.run([sys.executable,'-I','-B','-c',
        'from msplatform.components.ion_processor import section_geometry'],
        cwd=root,capture_output=True,text=True,timeout=30,check=False)
    assert ip_section_missing.returncode!=0 and 'section_geometry' in ip_section_missing.stderr
# End installed IP CSG sections.

# G1 pure static gas: explicit inputs, actual installed API, no supplier/owner.
from dataclasses import replace as replace_gas
from msplatform.contracts.gas import (AxisymmetricRZData, BoxDomain, CylindricalDomain,
    GasFieldSpec, GasRegion, GasSource, GasSpecies, GasState, UnboundedDomain)
from msplatform.gas import field as gas_field_api
from msplatform.contracts.rigid_transform import FramedPosition, RigidTransform
composition = (GasSpecies('N2', 28, 1),)
uniform_spec = GasFieldSpec('installed_uniform', 'gas_local', 'uniform', 'n2', composition,
    UnboundedDomain(), GasSource('prescribed','installed_explicit',()), GasState('gas',713,310,(100,0,0)))
placement = RigidTransform('gas_local','gas_world',((0,0,1),(1,0,0),(0,1,0)),(10,20,30))
uniform = gas_field_api.prepare_gas_field(uniform_spec)
posed = gas_field_api.sample_gas(uniform,FramedPosition('gas_world',(13,21,32)),placement=placement)
assert posed.state.pressure_pa == 713 and posed.state.bulk_velocity_m_s == (0,100,0)
assert uniform.spec.source.kind == 'prescribed' and uniform.spec.source.source_id == 'installed_explicit'
proxy = GasSource('prescribed_proxy','explicit_zero',('collisions omitted; not measured vacuum',))
published_source = GasSource('published_cfd','explicit_fixture_producer',(),fixture['gas_field_reference']['manifest'])
assert dict(published_source.reference) == {key:fixture['gas_field_reference']['manifest'][key] for key in ('path','exists','bytes','sha256')}
try: published_source.reference['bytes'] = 0
except TypeError: pass
else: raise AssertionError('published gas identity is mutable')
try: GasSource('published_cfd','missing_reference',())
except ValueError as error: assert 'existing complete source record' in str(error)
else: raise AssertionError('published source without identity was accepted')
assert gas_field_api.prepare_gas_field(replace_gas(uniform_spec,source=proxy,uniform_state=GasState('vacuum',0))).spec.source.assumptions == proxy.assumptions
bath = BoxDomain((30,-2,-2),(130,2,2),(True,False,False),(False,False,False))
valid = BoxDomain((0,-5,-5),(250,5,5),(True,)*3,(True,)*3)
piecewise_spec = replace_gas(uniform_spec,field_id='installed_bath',representation='piecewise_uniform',
    domain=valid,uniform_state=None,regions=(GasRegion('bath',bath,GasState('gas',1,300,(0,0,0))),),
    background_state=GasState('vacuum',0))
piecewise = gas_field_api.prepare_gas_field(piecewise_spec)
assert gas_field_api.sample_gas(piecewise,FramedPosition('gas_local',(30,0,0))).state.pressure_pa == 1
assert gas_field_api.sample_gas(piecewise,FramedPosition('gas_local',(130,0,0))).state.status == 'vacuum'
assert gas_field_api.sample_gas(piecewise,FramedPosition('gas_local',(50,2,0))).number_density_m3 == 0
assert gas_field_api.sample_gas(piecewise,FramedPosition('gas_local',(251,0,0))).state.status == 'outside_domain'
grid = AxisymmetricRZData((0,1),(0,1),(True,True,True,False),
    (100,200,300,None),(300,300,300,None),(0,10,0,None),(100,100,100,None))
grid_spec = replace_gas(uniform_spec,field_id='installed_rz',representation='axisymmetric_rz_grid',
    uniform_state=None,domain=CylindricalDomain(0,1,1),
    interpolation_policy='bilinear_fluid_corner_weight_renormalization_v1')
r_z = gas_field_api.prepare_gas_field(grid_spec,data=grid)
assert gas_field_api.sample_gas(r_z,FramedPosition('gas_local',(.5,0,.5))).state.pressure_pa == 200
assert gas_field_api.sample_gas(r_z,FramedPosition('gas_local',(1,0,1))).state.status == 'no_data'
assert gas_field_api.sample_gas(r_z,FramedPosition('gas_local',(0,0,.5))).state.bulk_velocity_m_s == (0,0,100)
from msplatform.adapters.simion import gas_runtime as gas_runtime_api
generated_gas = gas_runtime_api.compile_gas_runtime(r_z)
assert "local nr,nz=2,2" in generated_gas and "geometry_support_not_separately_proved" in generated_gas
assert "function field.sample" in gas_runtime_api.compile_gas_runtime(uniform,placement=placement)
assert "local regions=" in gas_runtime_api.compile_gas_runtime(piecewise)
assert pathlib.Path(gas_runtime_api.__file__).resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve())
from msplatform.components.rf_multipole.ideal_transport import rf_waveform_voltage_array, electric_field_xy
from msplatform.components.rf_multipole.family_contract import VoltageDrive
for waveform, expected in (('sine',0.),('cosine',83.)):
    assert float(rf_waveform_voltage_array(VoltageDrive(waveform,83.,0.,0.,1.2e6,0.),np.array([0.]))[0]) == expected
assert electric_field_xy(3,.002,0.,.0001,.0002) == (0.,0.)
assert pathlib.Path(sys.modules['msplatform.components.rf_multipole.ideal_transport'].__file__).resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve())
try: replace_gas(grid,radial_velocity_m_s=(10,10,0,None))
except ValueError as error: assert 'zero radial velocity at r=0' in str(error)
else: raise AssertionError('inconsistent axis data silently accepted')
for gas_module in ('msplatform.contracts.gas','msplatform.gas.field','msplatform.gas.thermodynamics'):
    assert pathlib.Path(sys.modules[gas_module].__file__).resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve())
# A new interpreter cannot satisfy this check from the current process module cache.
gas_field_path = pathlib.Path(gas_field_api.__file__).resolve()
gas_field_hidden = gas_field_path.with_name(gas_field_path.name+'.missing')
with temporarily_hide_selected(gas_field_path, gas_field_hidden):
    import subprocess
    missing_gas = subprocess.run([sys.executable,'-I','-B','-c','from msplatform.gas.field import sample_gas'],
        cwd=root,capture_output=True,text=True,timeout=30)
    assert missing_gas.returncode != 0 and 'msplatform.gas.field' in missing_gas.stderr
assert sys.version_info[:2] == (3, 11)
assert sys.prefix != sys.base_prefix
assert all(shutil.which(tool) is None for tool in ('pwsh', 'powershell', 'simion', 'comsol', 'matlab'))
distribution = importlib.metadata.distribution('mass-spectrometry-analysis')
assert distribution.version == fixture['distribution_version']
origins = {}
for name, module in tuple(sys.modules.items()):
    if name.startswith('msplatform.') and getattr(module, '__file__', None):
        origin = pathlib.Path(module.__file__).resolve()
        assert origin.is_relative_to(pathlib.Path(sys.prefix).resolve()), (name, origin)
        assert origin.is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve()), (name, origin)
        origins[name] = str(origin)
assert {'msplatform.applications.assembly', 'msplatform.adapters.simion.rf_observations',
        'msplatform.applications.rf_observations',
        'msplatform.particle_release.release', 'msplatform.assembly.resolve_assembly',
        'msplatform.analysis.peak_metrics', 'msplatform.contracts.machine_contracts',
        'msplatform.analysis.particle_census', 'msplatform.analysis.pulse_selection',
        'msplatform.contracts.particle_state', 'msplatform.assembly.electrode_binding',
        'msplatform.execution.context', 'msplatform.adapters.simion.standalone_pa_composition'} <= origins.keys()
for name, maximum, values in (('base', 10., [0., 1., 20., 3.]), ('response', 20., [1., 2., 42., 4.])):
    header = PaHeader(-2, 1, maximum, 2, 2, 1, 0, .1, .1, .1)
    with (root/(name+'-'+sys.argv[2]+'.pa')).open('wb') as stream:
        stream.write(header.pack())
        np.asarray(values, dtype='<f8').tofile(stream)
composed_path = root/('composed-'+sys.argv[2]+'.pa')
composed = compose_standalone_pa(root/('base-'+sys.argv[2]+'.pa'), composed_path,
    [(root/('response-'+sys.argv[2]+'.pa'), .5)], chunk_nodes=2)
assert composed['blocks'] == 2 and composed['refine_performed'] is False
assert read_pa_header(composed_path).max_voltage == 40.
assert validate_standalone_pa_payload(composed_path, chunk_nodes=3)['validated_nodes'] == 4
with composed_path.open('rb') as stream:
    stream.seek(56)
    np.testing.assert_array_equal(np.fromfile(stream, dtype='<f8'), [.5, 2., 81., 5.])
bounds = {axis: dict(minimum_mm=-1., maximum_mm=1., center_mm=0., full_width_mm=2.) for axis in 'xyz'}
observations = {0.: [dict(particle_id=1, x_mm=.9, y_mm=0., z_mm=0.)],
                1.: [dict(particle_id=1, x_mm=0., y_mm=0., z_mm=0.)]}
census = {time: [dict(particle_id=1, status='active')] for time in (0., 1.)}
selected = select_actual_occupancy_pulse(observations, census, [0., 1.], bounds, frame_id='installed')
assert selected['status'] == 'selected' and selected['selected_time_us'] == 1.
unsupported = select_actual_occupancy_pulse({0.: []}, {0.: [dict(particle_id=1, status='numerical_unsupported')]},
    [0.], bounds, frame_id='installed')
assert unsupported['status'] == 'no_supported_eligible_candidate' and unsupported['selected'] is None
for project_id, documents in fixture['standalone_contracts'].items():
    module_name = 'msplatform.components.' + project_id + '.resolve_contract'
    resolver = importlib.import_module(module_name)
    assert resolver.resolve_contract(documents['baseline'], documents['modes'], 'build_only_smoke', 1) == documents['expected']
    origin = pathlib.Path(resolver.__file__).resolve()
    assert origin.is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve())
    origins[module_name] = str(origin)
from msplatform.components.dual_cone_tandem_quadrupole.geometry import resolve_geometry
from msplatform.components.dual_cone_tandem_quadrupole.gas_field import prepare_uniform_rear_gas_field
from msplatform.adapters.simion.gas_runtime import materialize_gas_runtime
from msplatform.contracts.gas import GasSpecies
from msplatform.adapters.simion.dual_cone_geometry import render_gem
cone = fixture['dual_cone']
assert resolve_geometry(cone['baseline']) == cone['resolved']
assert render_gem(cone['resolved'], cone['numerics']) == cone['gem']
for name in ('uniform_rear_gas_field', 'gas_field_interface'):
    (root/(name+'.json')).write_text(json.dumps(cone[name]), encoding='utf-8')
field, runtime_metadata = prepare_uniform_rear_gas_field(cone['uniform_rear_gas_field'],
    interface=cone['gas_field_interface'],
    environment_author=cone['gas_environment'], geometry=cone['resolved'],
    environment_record=cone['uniform_source_records']['environment'],
    geometry_record=cone['uniform_source_records']['geometry'],
    spec_record=cone['uniform_source_records']['spec'], interface_record=cone['uniform_source_records']['interface'])
manifest = materialize_gas_runtime(field,root/'uniform.lua',root/'uniform-manifest.json',manifest_metadata=runtime_metadata)
assert manifest['role'] == 'dual_cone_gas_field_export'
assert (root/'uniform.lua').read_bytes() == cone['uniform_lua'].encode()
import msplatform.components.dual_cone_tandem_quadrupole.gas_field as cone_gas_module
import msplatform.adapters.simion.gas_runtime as joint_gas_module
assert pathlib.Path(cone_gas_module.__file__).resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')))
assert pathlib.Path(joint_gas_module.__file__).resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')))
for retired in ('gas_runtime.py','uniform_gas_runtime.py'):
    assert not pathlib.Path(cone_gas_module.__file__).with_name(retired).exists()
assert 'sample' in cone['gas_field_interface']['runtime_artifact_contract']['runtime_lua_required_functions']

from msplatform.applications import sds_preparation as cone_preparation
from msplatform.adapters.simion import dual_cone_input_files as cone_input_wire
from msplatform.inputs.sds_preparation import C0InputPreparationRequest, SDSUniformInputPreparationRequest
assert pathlib.Path(cone_preparation.__file__).resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')))
assert not (pathlib.Path(sysconfig.get_path('purelib'))/'msplatform/workflows/resources/dual_cone_prepare.ps1').exists()
cone_input = root / ('cone-input-' + sys.argv[2])
cone_input.mkdir()
for name in ('resolved','numerics','ion_transport_science','gas_field_interface','gas_flow_science','gas_environment','source_spec','uniform_rear_gas_field'):
    (cone_input/(name+'.json')).write_text(json.dumps(cone[name]), encoding='utf-8')
cone_author = dict(resolved_path=cone_input/'resolved.json',numerics_path=cone_input/'numerics.json',
    science_path=cone_input/'ion_transport_science.json',interface_path=cone_input/'gas_field_interface.json',
    environment_path=cone_input/'gas_environment.json')
# GAS_AND_MR_INSTALLED_CONSUMERS_BEGIN
# Original pre-migration witness cases; source SHA is recorded below.
gm_mr_original=fixture['mr_prepared_field_old_witness']['cases']
from msplatform.adapters.simion import static_field_codec as gm_mr_wire
from msplatform.applications import mr_replacement_field as gm_mr_replacement
from msplatform.analysis import mr_field_audit as gm_mr_coverage
import msplatform.applications.sds_collision_source as gm_installed_gas_projection
gm_purelib=pathlib.Path(sysconfig.get_path('purelib')).resolve()
for gm_owner in (gm_mr_wire,gm_mr_replacement,gm_mr_coverage,gm_installed_gas_projection,cone_preparation,cone_input_wire):
    assert pathlib.Path(gm_owner.__file__).resolve().is_relative_to(gm_purelib)
assert not (gm_purelib/'msplatform/backends/simion/mr_prepared_field.py').exists()
assert gm_mr_wire.compile_memory_consumer_crops(*gm_mr_original['crop_valid']['inputs'])==gm_mr_original['crop_valid']['old']['return']
# Explicit fixed inert vectors: original test contract, not native qualification.
gm_coverage_vectors=fixture['mr_interface_coverage_vectors']['cases']
assert len(gm_coverage_vectors)==11 and len({case['case'] for case in gm_coverage_vectors})==11
gm_coverage_before=copy.deepcopy(gm_coverage_vectors)
for gm_coverage_case in gm_coverage_vectors:
    try: gm_coverage_actual={'return':gm_mr_coverage.audit_field_coverage(gm_coverage_case['points'],gm_coverage_case['windows'])}
    except Exception as gm_coverage_error: gm_coverage_actual={'exception_type':type(gm_coverage_error).__module__+'.'+type(gm_coverage_error).__qualname__,'exception_message':str(gm_coverage_error)}
    assert gm_coverage_actual==gm_coverage_case['expected'],(gm_coverage_case['case'],gm_coverage_actual,gm_coverage_case['expected'])
assert gm_coverage_vectors==gm_coverage_before
try: gm_mr_replacement.validate_candidate_binding(*gm_mr_original['candidate_role']['inputs'])
except ValueError as gm_error: assert str(gm_error)==gm_mr_original['candidate_role']['old']['exception']['message']
else: raise AssertionError('invalid candidate role accepted')
# Existing sealed synthetic IP binding; actual loader/operator, no mocks or solver.
from msplatform.applications.static_field_binding import load_binding as gm_load_binding
from msplatform.components.multi_reflection_tof.voltage_authority import resolve_voltage_authority as gm_resolve_voltage_authority
gm_operator_binding=gm_load_binding(pathlib.Path(fixture['mr_prepared_field_operator_binding']))
gm_operator_candidate=copy.deepcopy(gm_operator_binding)
gm_expected_candidate=dict(s1=1.0,s2=2.0,p1=3.0,p2=4.0)
gm_operator_candidate['authority']=gm_resolve_voltage_authority(gm_operator_binding['authority'],gm_expected_candidate)
assert gm_mr_replacement.validate_candidate_binding(gm_operator_candidate,gm_operator_binding)==gm_expected_candidate
for gm_kind in ('four','five'):
    gm_layout_case=gm_mr_original['layout_'+gm_kind];gm_projection_case=gm_mr_original['projection_'+gm_kind]
    gm_actual=gm_mr_wire.collision_workbench_layout(*gm_layout_case['inputs'])
    gm_expected=copy.deepcopy(gm_layout_case['old']['return'])
    assert gm_expected['priority']['accelerator_provider']=='dual_pressure_rectilinear_ion_processor'
    gm_expected['priority']['accelerator_provider']='ion_processor'
    gm_expected_seed=pathlib.PureWindowsPath(gm_expected.pop('seed')).name
    gm_actual_seed=pathlib.Path(gm_actual.pop('seed')).resolve()
    assert gm_actual_seed.name==gm_expected_seed and gm_actual_seed.is_relative_to(gm_purelib)
    assert gm_actual==gm_expected
    gm_projection_expected=copy.deepcopy(gm_projection_case['old']['return'])
    assert gm_projection_expected['accelerator_provider']=='dual_pressure_rectilinear_ion_processor'
    gm_projection_expected['accelerator_provider']='ion_processor'
    assert gm_mr_wire.native_projection(*gm_projection_case['inputs'])==gm_projection_expected
    gm_seed_bytes=gm_actual_seed.read_bytes(); gm_held=gm_actual_seed.with_suffix('.missing-installed-probe')
    assert not gm_held.exists(); gm_actual_seed.rename(gm_held)
    try:
        gm_seed_code="import json,sys;from msplatform.adapters.simion.static_field_codec import collision_workbench_layout;collision_workbench_layout(json.loads(sys.argv[1]))"
        gm_seed_absent=subprocess.run([sys.executable,'-I','-B','-X','utf8','-c',gm_seed_code,json.dumps(gm_layout_case['inputs'][0])],cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
        assert gm_seed_absent.returncode!=0 and ('installed SIMION structural seed is missing: '+gm_expected_seed) in gm_seed_absent.stderr,gm_seed_absent.stdout+gm_seed_absent.stderr
    finally: gm_held.rename(gm_actual_seed)
    assert gm_actual_seed.read_bytes()==gm_seed_bytes
# The current API and CLI consume the same held, explicitly inert Store product.
from msplatform.compute.api import calculate as gm_calculate
from msplatform.inputs.sds_collision_source import SDSCollisionSourceRequest
from msplatform.storage import ArtifactStore as GmStore
gm_gas_reference=fixture['gas_field_reference']
gm_gas_store=pathlib.Path(fixture['gas_field_store_root'])
gm_gas_ref_path=root/('gas-runtime-reference-'+sys.argv[2]+'.json');gm_gas_ref_path.write_text(json.dumps(gm_gas_reference),encoding='utf-8')
gm_gas_ref_before=gm_gas_ref_path.read_bytes();gm_gas_manifest_path=pathlib.Path(fixture['gas_field_reference']['manifest']['path']);gm_gas_run=gm_gas_manifest_path.parent
gm_gas_source_before={p:p.read_bytes() for p in gm_gas_run.rglob('*') if p.is_file()}
gm_gas_out=root/('installed-gas-runtime-'+sys.argv[2]);gm_gas_out.mkdir()
gm_gas_cli=[sys.executable,'-I','-B','-X','utf8','-m','msplatform.cli','sds-collision-source']
gm_gas_interface=copy.deepcopy(cone['gas_field_interface'])
gm_gas_interface_path=root/('gas-runtime-interface-'+sys.argv[2]+'.json')
gm_gas_interface_path.write_text(json.dumps(gm_gas_interface),encoding='utf-8')
gm_gas_interface_before=gm_gas_interface_path.read_bytes()
gm_gas_args=['--interface',str(gm_gas_interface_path),'--output-dir',str(gm_gas_out),'--artifact-root',str(gm_gas_store)]
gm_gas_api=gm_calculate(SDSCollisionSourceRequest(gm_gas_ref_path,gm_gas_interface_path,gm_gas_out),
                       artifact_store=GmStore(gm_gas_store))
gm_output_names=('gas_field_runtime.lua','gas_field_manifest.json')
gm_gas_outputs=tuple((gm_gas_out/name).read_bytes() for name in gm_output_names)
gm_run=subprocess.run(gm_gas_cli+['--source-reference',str(gm_gas_ref_path)]+gm_gas_args,cwd=root,
    capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
assert gm_run.returncode==0,gm_run.stdout+gm_run.stderr
gm_gas_cli_receipt=json.loads(gm_run.stdout)
assert gm_gas_cli_receipt=={**gm_gas_api,'manifest':str(gm_gas_api['manifest'])}
assert tuple((gm_gas_out/name).read_bytes() for name in gm_output_names)==gm_gas_outputs
assert json.loads(gm_gas_outputs[1])['source']['producer_reference']==gm_gas_reference
gm_rejected=subprocess.run(gm_gas_cli+['--comsol-run-directory',str(gm_gas_run)]+gm_gas_args,cwd=root,
    capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
assert gm_rejected.returncode!=0 and '--source-reference' in gm_rejected.stderr
assert not (gm_purelib/'msplatform/workflows/resources/dual_cone_build_gas_runtime.ps1').exists()
assert gm_gas_ref_path.read_bytes()==gm_gas_ref_before and all(p.read_bytes()==data for p,data in gm_gas_source_before.items()) and gm_gas_interface_path.read_bytes()==gm_gas_interface_before
for gm_module in (gm_mr_wire, gm_mr_replacement, gm_mr_coverage):
    gm_module_path=pathlib.Path(gm_module.__file__).resolve();gm_module_bytes=gm_module_path.read_bytes();gm_held=gm_module_path.with_suffix('.missing-installed-probe')
    assert not gm_held.exists();gm_module_path.rename(gm_held)
    try:
        gm_missing=subprocess.run([sys.executable,'-I','-B','-X','utf8','-m',gm_module.__name__,'--help'],cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
        assert gm_missing.returncode!=0 and ('No module named '+gm_module.__name__) in gm_missing.stderr,gm_missing.stdout+gm_missing.stderr
    finally: gm_held.rename(gm_module_path)
    assert gm_module_path.read_bytes()==gm_module_bytes
print('INSTALLED_GAS_AND_MR_CONSUMERS=PASS')
# GAS_AND_MR_INSTALLED_CONSUMERS_END

cone_outputs = []
for interval in (1,2):
    numerical = json.loads(json.dumps(cone['numerics']))
    numerical['trajectory']['sample_interval_us'] = interval
    numerical_path = cone_input/('numerics-'+str(interval)+'.json')
    numerical_path.write_text(json.dumps(numerical), encoding='utf-8')
    cone_output = root / ('cone-c0-'+sys.argv[2]+'-'+str(interval))
    receipt = gm_calculate(C0InputPreparationRequest(output_dir=cone_output,
        **dict(cone_author,numerics_path=numerical_path)))
    assert receipt['physical_model']=='collisionless_c0'
    assert receipt['qualified_evidence'] is False and receipt['collision_model']=='none'
    assert not list(cone_output.rglob('*.pa*'))
    for name in ('rf_drive_kernel','simion_program'):
        record=receipt['inputs'][name]
        assert pathlib.Path(record['source_path']).resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')))
        assert pathlib.Path(record['frozen_path']).read_bytes()==pathlib.Path(record['source_path']).read_bytes()
    cone_outputs.append(cone_output)
configs=[(output/'solver/simion/run_config.lua').read_text().replace(str(output),'<RUN>') for output in cone_outputs]
assert configs[0].replace('trajectory_sample_interval_us=1,','trajectory_sample_interval_us=2,')==configs[1]
for name in ('dual_cone_tandem.gem','c0_smoke.fly2','source_states.lua','gas_assisted_transport.lua','simion_rf_drive.lua'):
    assert (cone_outputs[0]/'solver/simion'/name).read_bytes()==(cone_outputs[1]/'solver/simion'/name).read_bytes()
# Explicit installed projections; these are not completed native stages.
from msplatform.adapters.simion import dual_cone_model_projection as dual_stage_api
from msplatform.adapters.simion.dual_cone_geometry import native_instance_pose
from msplatform.adapters.simion.prepared_model import RF_PHYSICS as dual_stage_physics
from importlib.resources import files as dual_stage_files
assert pathlib.Path(dual_stage_api.__file__).resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')))
dual_stage_numbers={key:copy.deepcopy(cone['numerics'][key]) for key in ('schema_version','role','pa','workbench')}
dual_stage_numbers['pa'].pop('refine_policy')
dual_stage_geometry=dual_stage_api.plan_geometry_stage(resolved=cone['resolved'],numerics=dual_stage_numbers)
assert dual_stage_geometry['sampled_particles']==0 and dual_stage_geometry['refine_calls']==0
assert dual_stage_geometry['fly_calls']==0 and dual_stage_geometry['native_status']=='not_executed'
dual_stage_authority=json.loads(dual_stage_files('msplatform.examples').joinpath('instrument_clock_authority_v1.json').read_text())
dual_stage_clock=dict(clock_epoch_id=dual_stage_authority['clock_epoch_id'],authority_sha256=dual_stage_authority['authority']['sha256'],phase_reference_instrument_time_us=0)
dual_stage_model=dual_stage_api.plan_model_stage(dual_stage_geometry['projection'],electric_field=cone['ion_transport_science']['electric_field'],clock=dual_stage_clock,physics=dual_stage_physics)
assert dual_stage_model['sampled_particles']==0 and dual_stage_model['refine_calls']==0
assert len(dual_stage_model['projection']['native_drive_rows'])==7
assert dual_stage_model['projection']['source_status']=='not_requested'
assert 'simion_model_drive' in dual_stage_api.render_model_stage_configuration(dual_stage_model['projection'])
# P11 uses the same installed proper transform authority, without author inputs.
from msplatform.contracts.rigid_transform import RigidTransform as DualPose, FramedPosition as DualPoint
local_frame=cone['resolved']['coordinate_frame']['frame_id']
placed_transform=DualPose(local_frame,'installed_lab',((0,1,0),(0,0,-1),(-1,0,0)),(12,-7,31))
placed_geometry=dual_stage_api.plan_geometry_stage(resolved=cone['resolved'],numerics=dual_stage_numbers,placement=placed_transform)
assert placed_geometry['projection']==dual_stage_geometry['projection']
placed_model=dual_stage_api.plan_model_stage(dual_stage_geometry['projection'],electric_field=cone['ion_transport_science']['electric_field'],clock=dual_stage_clock,physics=dual_stage_physics,placement=placed_transform)['projection']
assert placed_model['geometry']==dual_stage_model['projection']['geometry']
assert placed_model['identity_sha256']!=dual_stage_model['projection']['identity_sha256']
array_pose,native_pose=native_instance_pose(cone['resolved'],cone['numerics'],placed_transform)
array_transform=DualPose.from_contract(array_pose)
assert array_transform.transform_position(DualPoint(array_transform.from_frame_id,(26.5,27.5,5))).coordinates_mm==(14,-10,30)
registration=DualPose(cone['source_spec']['frame_id'],local_frame,((1,0,0),(0,1,0),(0,0,1)),(0,0,0))
from msplatform.assembly.dual_cone_source_placement import source_placement as dual_source_placement
from msplatform.adapters.simion.dual_cone_geometry import device_placement as dual_device_placement
device_to_world=dual_device_placement(cone['resolved'],cone['numerics'],placed_transform)
try:
    dual_source_placement(cone['source_spec'],device_to_world)
except ValueError as error:
    assert 'source frame' in str(error)
else:raise AssertionError('posed source accepted an unbound frame')
source_world,source_registration=dual_source_placement(cone['source_spec'],device_to_world,source_to_device=registration)
assert source_world.from_frame_id==cone['source_spec']['frame_id'] and source_world.to_frame_id=='installed_lab'
from msplatform import components as dual_components, assembly as dual_assembly
from msplatform.components.geometry_members import assembly_geometry_members as dual_cad_members
from msplatform.adapters.cadquery import geometry as dual_cad_geometry, step as dual_cad_step
from msplatform.applications import cad_projection as dual_cad_projection
from msplatform.applications.cad_projection import step_member_names as dual_cad_names
assert installed_find_spec('msplatform.exporters') is None
assert all(pathlib.Path(module.__file__).resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve())
           for module in (dual_cad_geometry, dual_cad_step, dual_cad_projection))
from msplatform.components.dual_cone_tandem_quadrupole import geometry_members as dual_member_owner, assembly_interface as dual_port_owner
for module in (dual_member_owner,dual_port_owner):
    assert pathlib.Path(module.__file__).resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')))
dual_component=dual_components.resolve_component(dict(provider_id='dual_cone_tandem_quadrupole',design=cone['baseline']))
assert dual_component.resolved_design==cone['resolved']
dual_recipe=dict(schema_version=5,role='assembly_composition',assembly_definition_id='instrument_assembly',assembly_frame_id='installed_lab',position_tolerance_mm=1e-9,angular_tolerance_rad=1e-12,instances=[dict(instance_id='interface',component_id=dual_component.assembly_interface['component_id'],transform=placed_transform.to_contract())],connections=[],containments=[])
dual_instrument=dual_assembly.assemble(dual_recipe,{'interface':dual_component})
dual_snapshot=dict(composition_plan=dual_instrument.composition_plan,components_resolved=dual_instrument.components_resolved,components_source=dual_instrument.components_source)
dual_members=dual_cad_members(dual_snapshot)
assert len(dual_members)==11 and len(dual_cad_names(dual_snapshot,dual_members))==11
assert {row['electrode_group_id']for row in dual_members}=={row['electrode_group_id']for row in placed_model['native_drive_rows']}
assert dual_component.port('axial_entry')['cross_section']['radius_mm']==1
assert dual_component.port('axial_exit')['center_mm']==[0,0,110.72]

rejected_c0=root/('cone-rejected-registration-'+sys.argv[2])
placement_file=cone_input/'placement.json'
placement_file.write_text(json.dumps(placed_transform.to_contract()),encoding='utf-8')
registration_file=cone_input/'registration.json'
registration_file.write_text(json.dumps(registration.to_contract()),encoding='utf-8')
try:
    C0InputPreparationRequest(output_dir=rejected_c0,**cone_author,placement_path=placement_file,
                              source_to_device_path=registration_file)
except TypeError as error:
    assert 'source_to_device_path' in str(error)
else:raise AssertionError('fixed C0 source silently accepted an unused registration')
assert not rejected_c0.exists()
placed_c0=root/('cone-placed-c0-'+sys.argv[2])
sds_cli=[sys.executable,'-I','-B','-X','utf8','-m','msplatform.cli']
sds_common_args=sum((['--'+option,str(cone_author[key])] for option,key in (
    ('resolved','resolved_path'),('numerics','numerics_path'),('science','science_path'),
    ('interface','interface_path'),('environment','environment_path'))),[])
placed_cli=subprocess.run(sds_cli+['sds-prepare-collisionless',*sds_common_args,'--placement',str(placement_file),
    '--output-dir',str(placed_c0)],cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
assert placed_cli.returncode==0,placed_cli.stdout+placed_cli.stderr
assert json.loads(placed_cli.stdout)['physical_model']=='collisionless_c0'
assert json.loads((placed_c0/'input/placement.json').read_text())==placed_transform.to_contract()
assert 'device_placement=' in (placed_c0/'solver/simion/run_config.lua').read_text()

from msplatform.applications import dual_cone_native as dual_managed_api
from msplatform.adapters.simion import dual_cone_stage_operations as dual_managed_execution
for module in (dual_managed_api,dual_managed_execution):
    assert pathlib.Path(module.__file__).resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')))
assert not hasattr(dual_managed_api, 'trace_from_saved_fields')
for name in ('build_geometry','prepare_model','solve_fields','_trace_from_saved_fields'):
    assert callable(getattr(dual_managed_api,name))
for old_cone_module in (
    'msplatform.workflows.dual_cone_stages', 'msplatform.workflows.dual_cone_transport',
    'msplatform.workflows.dual_cone_trajectory_projection',
    'msplatform.backends.simion.dual_cone_geometry', 'msplatform.backends.simion.dual_cone_iob',
    'msplatform.backends.simion.dual_cone_particle_data',
    'msplatform.recipes.dual_cone',
    'msplatform.backends.simion.dual_cone_stage_execution', 'msplatform.backends.simion.dual_cone_stages',
    'msplatform.backends.simion.dual_cone_transport', 'msplatform.backends.simion.dual_cone_transport_execution',
):
    assert installed_missing_module(old_cone_module), old_cone_module
for old_cone_runner in ('dual_cone_prepare.ps1','dual_cone_build_gas_runtime.ps1','dual_cone_verify.ps1',
                        'dual_cone_axisymmetric_gas_flow.ps1'):
    assert not (gm_purelib/'msplatform/workflows/resources'/old_cone_runner).exists(), old_cone_runner
# Ordinary installed uniform preparation and saved-field wire use inert fixture data.
dual_sds=root/('inert-sds-'+sys.argv[2]);dual_sds.mkdir()
for name in cone_input_wire.SDS_FILES:
    (dual_sds/name).write_text('INERT_SDS_NOT_VENDOR')
uniform_args=dict(gas_science_path=cone_input/'gas_flow_science.json',source_spec_path=cone_input/'source_spec.json',
    uniform_spec_path=cone_input/'uniform_rear_gas_field.json',collision_sds_dir=dual_sds)
uniform_output=root/('cone-uniform-'+sys.argv[2])
uniform_request=SDSUniformInputPreparationRequest(output_dir=uniform_output,**cone_author,**uniform_args)
uniform_receipt=gm_calculate(uniform_request)
assert uniform_receipt['physical_model']=='prescribed_uniform_rear_sds' and not uniform_receipt['qualified_evidence']
uniform_cli_args=sum((['--'+option,str(uniform_args[key])] for option,key in (
    ('gas-science','gas_science_path'),('source-spec','source_spec_path'),
    ('uniform-spec','uniform_spec_path'),('collision-sds-dir','collision_sds_dir'))),[])
uniform_cli_output=root/('cone-uniform-cli-'+sys.argv[2])
uniform_cli=subprocess.run(sds_cli+['sds-prepare-uniform',*sds_common_args,*uniform_cli_args,
    '--output-dir',str(uniform_cli_output)],cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
assert uniform_cli.returncode==0,uniform_cli.stdout+uniform_cli.stderr
assert json.loads(uniform_cli.stdout)['physical_model']==uniform_receipt['physical_model']
sds_source_author = 'input/cylindrical_particle_source.json'
obsolete_sds_source = 'input/cylindrical_particle_source.csv'
assert (uniform_output/sds_source_author).read_bytes()==(uniform_cli_output/sds_source_author).read_bytes()
assert cone_preparation.read_sds_source_states(uniform_output/sds_source_author)==cone_preparation.read_sds_source_states(uniform_cli_output/sds_source_author)
assert not any((directory/obsolete_sds_source).exists() for directory in (uniform_output,uniform_cli_output))

from msplatform.results.gas_field import read_gas_field as read_cone_gas
from msplatform.applications.dual_cone_native import admit_sds_gas_field as admit_cone_gas
from msplatform.execution.native_source_guard import guard_native_source as guard_cone_gas
bound_store=GmStore(gm_gas_store)
saved_manifest=read_cone_gas(gm_gas_reference).artifact
bound_science=cone_input/'saved-ion-transport-science.json'
bound_science.write_text(json.dumps(dict(cone['ion_transport_science'],
    electric_field=dual_stage_model['projection']['electric_field'])),encoding='utf-8')
saved_inputs=dict(cone_author,resolved_path=saved_manifest.data_path('geometry'),science_path=bound_science,
    environment_path=saved_manifest.data_path('environment'),gas_science_path=saved_manifest.data_path('science_author'),
    source_spec_path=uniform_args['source_spec_path'],collision_sds_dir=dual_sds)
dual_source_only=root/('cone-source-only-'+sys.argv[2])
placed_source_only=root/('cone-placed-source-only-'+sys.argv[2])
with guard_cone_gas(gm_gas_reference,expected_kind='gas_field',expected_artifact_root=bound_store.root,
                    artifact_store=bound_store) as held:
    admitted,cone_gas,cone_gas_metadata,_=admit_cone_gas(held.reference,environment_bytes=saved_inputs['environment_path'].read_bytes(),
        resolved=cone['resolved'],interface=cone['gas_field_interface'])
    dual_source_receipt=cone_preparation.prepare_saved_fly_files(dual_source_only,**saved_inputs,
        admitted_gas=admitted,gas_field=cone_gas,gas_metadata=cone_gas_metadata,model_projection=dual_stage_model['projection'])
    cone_preparation.prepare_saved_fly_files(placed_source_only,**saved_inputs,
        admitted_gas=admitted,gas_field=cone_gas,gas_metadata=cone_gas_metadata,model_projection=placed_model,
        source_to_device=registration.to_contract(),source_world=source_world.to_contract(),
        source_registration=source_registration.to_contract())
assert 'gem' not in dual_source_receipt['inputs']
assert not list(dual_source_only.rglob('*.gem')) and not list(dual_source_only.rglob('*.pa*'))
dual_source_rows, dual_source_identity = cone_preparation.read_sds_source_states(dual_source_only/sds_source_author)
assert dual_source_identity['particle_count'] == len(dual_source_rows) == 100
assert [row['particle_id'] for row in dual_source_rows] == list(range(1, 101))
for name in ('model_drive.lua','pulse_timing_hook.lua','voltage_waveforms.lua'):
    record=dual_source_receipt['inputs']['model_resource_'+name]
    assert pathlib.Path(record['source_path']).resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')))
    assert pathlib.Path(record['frozen_path']).read_bytes()==pathlib.Path(record['source_path']).read_bytes()
assert (dual_source_only/'solver/simion/model_drive_configuration.lua').is_file()
assert 'model_configuration=' in (dual_source_only/'solver/simion/run_config.lua').read_text()
assert (placed_source_only/sds_source_author).read_bytes()==(dual_source_only/sds_source_author).read_bytes()
assert cone_preparation.read_sds_source_states(placed_source_only/sds_source_author) == (dual_source_rows, dual_source_identity)
assert not any((directory/obsolete_sds_source).exists() for directory in (dual_source_only,placed_source_only))
assert json.loads((placed_source_only/'input/placement.json').read_text())==placed_transform.to_contract()
assert json.loads((placed_source_only/'input/source_to_device.json').read_text())==registration.to_contract()
assert 'device_placement=' in (placed_source_only/'solver/simion/run_config.lua').read_text()
assert not list(placed_source_only.rglob('*.gem')) and not list(placed_source_only.rglob('*.pa*'))


from msplatform.components.multi_reflection_tof.voltage_authority import resolve_voltage_authority
from msplatform.applications import mr_field_authority as installed_mr_authority
mr_authority_path = pathlib.Path(installed_mr_authority.__file__).resolve()
assert mr_authority_path == pathlib.Path(sysconfig.get_path('purelib')).resolve()/'msplatform/applications/mr_field_authority.py'
assert installed_find_spec('msplatform.backends.comsol.candidate_authority') is None
assert callable(installed_mr_authority.derive_reference_field_authority)
from msplatform.applications import mr_corridor_field as corridor_owner
from msplatform.adapters.comsol import corridor_field as corridor_technical
corridor_owner_path = pathlib.Path(corridor_owner.__file__).resolve()
assert corridor_owner_path == pathlib.Path(sysconfig.get_path('purelib')).resolve()/'msplatform/applications/mr_corridor_field.py'
assert callable(corridor_owner.compile_request) and not hasattr(corridor_technical, 'compile_request')
from msplatform.adapters.comsol import rf_stationary_field
assert callable(rf_stationary_field.run_field_operations)
from msplatform.applications import rf_stationary
from msplatform import cli as installed_cli
assert not hasattr(rf_stationary, 'main') and not hasattr(rf_stationary, '_build_parser')
rf_parser_args = ['rf-stationary', 'solve-comsol']
for flag in ('budget', 'run-id', 'source-id', 'workspace', 'python', 'powershell', 'host-state', 'policy',
             'artifact-root', 'resolved-runtime', 'preregistration', 'science-task', 'sampling-plan',
             'comsol-launcher', 'matlab-root'):
    rf_parser_args.extend(['--'+flag, 'explicit-fixture'])
rf_parsed = installed_cli._build_parser().parse_args(rf_parser_args)
assert rf_parsed.command == 'rf-stationary' and rf_parsed.stationary_command == 'solve-comsol'
wehnelt_parser_args = ['wehnelt-build-only']
for flag in ('baseline', 'numerical-modes', 'execution-environment', 'environment-profile', 'workspace', 'artifact-root'):
    wehnelt_parser_args.extend(['--'+flag, 'explicit-fixture'])
wehnelt_parser_args.extend(['--particle-count', '1'])
assert installed_cli._build_parser().parse_args(wehnelt_parser_args).command == 'wehnelt-build-only'
try:
    installed_cli._build_parser().parse_args(wehnelt_parser_args + ['--compiled-inputs', 'old.json'])
except SystemExit as exc:
    assert exc.code != 0
else:
    raise AssertionError('retired Wehnelt compiled input was accepted')
import msplatform.compute.wehnelt_model as installed_wehnelt_compute
assert not hasattr(installed_wehnelt_compute, 'load_compiled_wehnelt_inputs')
# Gas preflight uses the same component inputs as the direct calculation; no solver runs here.
from msplatform.capabilities import capabilities as installed_capabilities
from msplatform.components import dual_cone_tandem_quadrupole as installed_cone
from msplatform.compute.api import calculate as installed_calculate
from msplatform.compute.gas_flow import GasFlowRequest
from msplatform.adapters.comsol import gas_flow as gas_adapter
gas_configs = pathlib.Path(installed_cone.__file__).resolve().parent / 'config'
gas_keys = ('baseline_path','geometry_path','science_path','numerics_path','environment_path')
gas_members = ('baseline.json','resolved_geometry.json','gas_flow_science.json','comsol_solver_numerics.json','gas_environment.json')
gas_args = dict(zip(gas_keys, (gas_configs / name for name in gas_members), strict=True))
gas_request = GasFlowRequest(**gas_args)
gas_preflight = installed_capabilities(dict(schema_version=1, operation='solve_axisymmetric_gas_flow', arguments=gas_args))
assert gas_preflight['contract_status'] == 'accepted' and gas_preflight['native_qualification'] == 'not_granted'
assert gas_preflight['validator'] == 'msplatform.components.dual_cone_tandem_quadrupole.gas_flow_request.resolve_gas_flow_request'
from msplatform.components import transverse_helical_filament_wehnelt_electron_gun as installed_wehnelt
from msplatform.compute.wehnelt_model import WehneltBuildRequest
from msplatform.adapters.comsol import wehnelt_model as wehnelt_adapter
wehnelt_configs = pathlib.Path(installed_wehnelt.__file__).resolve().parent / 'config'
wehnelt_request = WehneltBuildRequest(
    json.loads((wehnelt_configs / 'baseline.json').read_text(encoding='utf-8')),
    json.loads((wehnelt_configs / 'numerical_modes.json').read_text(encoding='utf-8')),
    'build_only_smoke', 3)
wehnelt_preflight = installed_capabilities(dict(schema_version=1, operation='build_wehnelt_model',
    arguments=dict(baseline=wehnelt_request.baseline, modes=wehnelt_request.modes,
        mode_id=wehnelt_request.mode_id, evidence_particle_count=wehnelt_request.evidence_particle_count)))
assert wehnelt_preflight['contract_status'] == 'accepted' and wehnelt_preflight['native_qualification'] == 'not_granted'
assert wehnelt_preflight['validator'] == ('msplatform.components.transverse_helical_filament_wehnelt_electron_gun'
    '.build_request.resolve_wehnelt_build_request')
import msplatform.compute.wehnelt_model as wehnelt_compute
assert not hasattr(wehnelt_compute, 'load_compiled_wehnelt_inputs')
assert not hasattr(wehnelt_adapter, 'load_compiled_wehnelt_inputs')
assert not hasattr(wehnelt_adapter, 'resolve_wehnelt_build_request')
assert not hasattr(gas_adapter, 'main') and not hasattr(gas_adapter, 'compiled_gas_flow_paths')
gas_parser_args = ['gas-flow', *[argument for key in gas_keys
                               for argument in ('--'+key.removesuffix('_path'), str(gas_args[key]))],
                   '--deployment','deployment.json','--workspace','study',
                   '--artifact-root',str(root/'gas-parser-store'),'--engineering-profile','local']
gas_parser = installed_cli._build_parser()
gas_parsed = gas_parser.parse_args(gas_parser_args)
assert gas_parsed.command == 'gas-flow' and gas_parsed.artifact_root == root/'gas-parser-store'
from contextlib import redirect_stderr
from io import StringIO
with redirect_stderr(StringIO()) as retired_gas_error:
    try:
        gas_parser.parse_args([*gas_parser_args, '--compiled-inputs', 'manifest.json'])
    except SystemExit as error:
        assert error.code == 2 and 'unrecognized arguments: --compiled-inputs' in retired_gas_error.getvalue()
    else:
        raise AssertionError('retired gas compilation input was accepted')
import msplatform.compute.gas_flow as installed_gas_compute
assert not hasattr(installed_gas_compute, 'compiled_gas_flow_paths')
assert not (gas_configs / 'execution_profiles.json').exists()
gas_package = pathlib.Path(installed_cli.__file__).resolve().parent
assert not (gas_package / 'workflows/resources/dual_cone_axisymmetric_gas_flow.ps1').exists()
# Retired cross-component standalone injection is absent from both installed interfaces.
for ip_retired in ('ip_handoff','ip_exit'):
    assert installed_find_spec('msplatform.backends.simion.' + ip_retired) is None
from msplatform.adapters.simion import resources as installed_simion_resources_module
simion_adapter_dir = pathlib.Path(installed_simion_resources_module.__file__).resolve().parent
assert not (simion_adapter_dir / 'resources' / 'ip_injected_source.schema.json').exists()

# Process a small pre-recorded detector cohort with the published calculation API.
from msplatform.inputs.oa_detector_analysis import DetectorAnalysisRequest
assert installed_find_spec('msplatform.workflows.oa_tof_design.comsol_detector_events') is None
detector_input = root / ('d-detector-input-' + sys.argv[2])
detector_input.mkdir()
detector_events = detector_input / 'events.csv'
detector_payload = ('Ion,TofUs,XMm,YMm,Hit,Status,Event,DetectorRadiusMm,X0Mm,Y0Mm,Z0Mm\n'
                    '1,71.0000,0,0,true,detector_hit,crossing,0,0,0,-1\n'
                    '2,71.0001,0,0,true,detector_hit,crossing,0,0,0,0\n'
                    '3,71.0002,0,0,true,detector_hit,crossing,0,0,0,1\n')
detector_events.write_text(detector_payload, encoding='utf-8')
detector_request = detector_input / 'request.json'
detector_output = detector_input / 'result'
detector_request.write_text(json.dumps(dict(schema_version=1, role='oatof_comsol_detector_events_analysis_request',
    solver='COMSOL', label='installed detector evidence', nominal_mass_Da=524.0, raw_events_csv=str(detector_events),
    analysis_output_dir=str(detector_output), event_extraction='solver_native_detector_crossing_or_freeze',
    aggregate_metrics_owner='python_reference_analysis')), encoding='utf-8')
detector_receipt = installed_calculate(DetectorAnalysisRequest(detector_request))
detector_metrics = json.loads((detector_output / 'metrics.json').read_text(encoding='utf-8'))
assert detector_receipt['status'] == 'PASS' and detector_metrics['metrics']['particles'] == 3
assert detector_metrics['detected_observation_export'] is None
assert not (detector_output / 'particles_normalized.csv').exists()
assert not (detector_output / 'detected_observations.parquet').exists()
from msplatform.applications import oa_peak_analysis as installed_peaks
from msplatform.inputs.oa_peak_single import OaPeakSingleRequest
from msplatform.storage import ArtifactStore as InstalledPeakStore
from msplatform.results.single_reflection_particle_table import read_detected_observation_export, read_particle_table
assert not hasattr(installed_peaks, 'analyze_single') and not hasattr(installed_peaks, 'analyze_simion_recording')
optional_detector_store = InstalledPeakStore(root / ('explicit-observations-' + sys.argv[2]))
optional_detector_run = installed_calculate(OaPeakSingleRequest(detector_events, 524.0,
    detector_center_x_mm=1.5, detector_center_y_mm=-2.0, export_detected_observations=True),
    artifact_store=optional_detector_store, budget_bytes=16_777_216)
assert optional_detector_run['status'] == 'PASS'
optional_metric_path = pathlib.Path(optional_detector_run['metrics']['path'])
assert optional_metric_path.is_relative_to(optional_detector_store.inspect_run(optional_detector_run['store_run_id']))
optional_detector_output = optional_metric_path.parent
optional_detector = json.loads(optional_metric_path.read_text(encoding='utf-8'))
optional_ref = optional_detector['detected_observation_export']
optional_rows, optional_metadata = read_detected_observation_export(optional_detector_output, optional_ref)
assert optional_rows['particle_id'].tolist() == [1, 2, 3]
assert optional_rows['detector_x_mm'].tolist() == [-1.5] * 3 and optional_rows['detector_y_mm'].tolist() == [2.0] * 3
assert optional_metadata['normalization']['detector_coordinates']['applied_center_mm'] == {'x': 1.5, 'y': -2.0}
optional_reread, _ = read_particle_table(optional_detector_output / optional_ref['path'], 90., 90.)
assert optional_reread.equals(optional_rows)
from msplatform.results.peak_spectrum import read_peak_spectrum
from msplatform.results import paired_source_mapping as installed_paired_mapping
from msplatform.inputs.oa_peak_comparison import OaPeakComparisonRequest
from msplatform.compute.api import calculate as installed_calculate_peak
assert pathlib.Path(installed_paired_mapping.__file__).resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve())
paired_input = root / ('paired-recorded-input-' + sys.argv[2] + '.csv')
paired_input.write_text('Ion,TofUs,X0Mm,Y0Mm,Z0Mm,EnergyEv\n9007199254740993,5,0,0,0,5\n17,5.01,0.125,0,-1,5\n91,5.02,0.25,0,1,5\n', encoding='utf-8')
paired_store = InstalledPeakStore(root / ('paired-source-store-' + sys.argv[2]))
paired_result = installed_calculate_peak(OaPeakComparisonRequest(paired_input, paired_input, 524., 'COMSOL', 'SIMION',
    paired_particle_ids_required=True), artifact_store=paired_store, budget_bytes=20_000_000)
paired_analysis = paired_store.inspect_run(paired_result['store_run_id'])
paired_report = json.loads((paired_analysis/'comparison_metrics.json').read_text(encoding='utf-8'))
paired_table = installed_paired_mapping.read_paired_source_mapping(paired_analysis, paired_report['source_mapping_product'],
    expected_labels=('COMSOL', 'SIMION'), columns=['particle_id', 'SIMION_minus_COMSOL_tof_ns'])
assert paired_table['particle_id'].to_pylist() == [9007199254740993, 17, 91]
assert paired_table['SIMION_minus_COMSOL_tof_ns'].to_pylist() == [0., 0., 0.]
assert not (paired_analysis / 'source_mapping_particles.csv').exists()
detector_table = read_peak_spectrum(detector_output, detector_metrics['spectrum_product'], columns=['mass_grid_Da'])
assert detector_table.column_names == ['mass_grid_Da']
assert detector_table.num_rows == detector_metrics['spectrum_product']['rows'] == 4001
assert not (detector_output / 'spectra.csv').exists()
assert detector_receipt['raw_events']['sha256'] == hashlib.sha256(detector_events.read_bytes()).hexdigest().upper()
assert detector_events.read_text(encoding='utf-8') == detector_payload
from msplatform.adapters.comsol.resources import native_resource_directory, native_resource_path, native_resource_text
import msplatform.adapters.comsol as comsol_adapter
matlab_directory = native_resource_directory().resolve()
assert matlab_directory == pathlib.Path(comsol_adapter.__file__).resolve().parent / "matlab"
assert matlab_directory.is_relative_to(pathlib.Path(sysconfig.get_path("purelib")).resolve())
assert installed_find_spec('msplatform.backends.comsol.resources') is None
comsol_pure = pathlib.Path(sysconfig.get_path('purelib')).resolve()
for owner_name in (
    'native_execution', 'model_execution', 'ei_model',
    'wehnelt_model', 'geometry_execution', 'assembly_geometry',
    'assembly_native_scope', 'assembly_electrostatic_model', 'assembly_field_solution',
    'assembly_field_export', 'assembly_particle_tracing', 'particle_data',
    'detector_facts', 'ip_prism', 'gas_flow',
    'historical_detector_extraction', 'paired_static_model', 'paired_static_model_source', 'paired_static_sample_facts',
    'rf_stationary_field', 'corridor_field',
):
    assert installed_find_spec('msplatform.backends.comsol.' + owner_name) is None
    owner_spec = installed_find_spec('msplatform.adapters.comsol.' + owner_name)
    assert pathlib.Path(owner_spec.origin).resolve() == comsol_pure / 'msplatform' / 'adapters' / 'comsol' / (owner_name + '.py')
assert installed_find_spec('msplatform.backends.comsol.rf_finite_extraction') is None
assert not (comsol_pure / "msplatform/backends/comsol/matlab").exists()
assert not (comsol_pure / "msplatform/backends/comsol/launcher").exists()
assert (matlab_directory / 'private/oatof_execute_model.m').is_file()
assert (matlab_directory / 'private/oatof_build_saved_particle_solution.m').is_file()
assert (matlab_directory / 'oatof_finalize_saved_solution.m').is_file()
assert not (matlab_directory / 'oatof_build_saved_particle_solution.m').exists()
assert not (matlab_directory / 'oatof_build_model_core.m').exists()
from msplatform.adapters.comsol.resources import LAUNCHER_RESOURCES, NATIVE_RESOURCES
from msplatform.adapters.comsol.resources import native_resource_path as comsol_resource_path
assert {'ms_stage1_ei_source.m', 'load_ei_source_contract.m', 'comsolstartup.m'} <= NATIVE_RESOURCES
assert {'assembly_geometry_stage.m', 'build_assembly_reference_geometry.m',
        'validate_assembly_reference_selections.m', 'classify_assembly_reference_faces.m'} <= NATIVE_RESOURCES
assert {'build_wehnelt_model.m', 'verify_wehnelt_model.m',
        'wehnelt_contract_parameter_bindings.m', 'verify_wehnelt_contract_parameters.m'} <= NATIVE_RESOURCES
assert callable(comsol_adapter.build_ei_model) and callable(comsol_adapter.build_wehnelt_model)
assert LAUNCHER_RESOURCES == frozenset({'run_comsol_r2025b.ps1', 'resolve_comsol_64.ps1',
    'livelink_environment.ps1', 'livelink_failure_classification.ps1'})
for name in NATIVE_RESOURCES | LAUNCHER_RESOURCES:
    resource = native_resource_path(name).resolve()
    directory = 'launcher' if name in LAUNCHER_RESOURCES else 'matlab'
    assert resource == pathlib.Path(comsol_adapter.__file__).resolve().parent / directory / name
    assert resource.is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve())
    assert resource.read_bytes() == native_resource_text(name).encode('utf-8')
    assert resource.stat().st_size > 0
# COMSOL_MESH_RESOURCES_INSTALLED_BEGIN
# The ordinary resolver loop above already checks registered resource origins.
# These original-byte pins and fresh-child refusals cover lookup only.
cmesh_records = (
    ('add_comsol_size_feature.m', 1642, '8c7c4bf86c2c9682eff7e05e10fe9d34fbb1873d40b9e391735cec94135cbf7c'),
    ('configure_comsol_mesh.m', 2374, '83897fb44a6791025fa3474783c563bfe33f21529cd881306593145ac01dedb5'),
    ('read_comsol_mesh_size_controls.m', 794, '91daaee31fcb5977675c6ff6c0f42e7b0eb065a5bff3260c1325889cf305dff2'),
)
assert {name for name, _, _ in cmesh_records} <= NATIVE_RESOURCES
cmesh_child = r"""import importlib.abc,json,os,pathlib,sys,sysconfig
""" + installed_author_guard() + r"""import msplatform.adapters.comsol.resources as resources
pure=pathlib.Path(sysconfig.get_path('purelib')).resolve()
assert pathlib.Path(resources.__file__).resolve()==pure/'msplatform/adapters/comsol/resources.py'
resources.native_resource_path(sys.argv[2])
"""
for cmesh_name,cmesh_size,cmesh_sha in cmesh_records:
    cmesh_path = comsol_resource_path(cmesh_name).resolve()
    assert cmesh_path == matlab_directory/cmesh_name
    cmesh_bytes = cmesh_path.read_bytes()
    assert len(cmesh_bytes)==cmesh_size and hashlib.sha256(cmesh_bytes).hexdigest()==cmesh_sha
    cmesh_held = cmesh_path.with_suffix(cmesh_path.suffix+'.mesh-held')
    assert not cmesh_held.exists(); cmesh_path.rename(cmesh_held)
    try:
        cmesh_missing = subprocess.run([sys.executable,'-I','-B','-X','utf8','-c',cmesh_child,
            json.dumps([str(source) for source in blocked_source_roots]),cmesh_name],
            cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
        assert cmesh_missing.returncode != 0 and not cmesh_missing.stdout,cmesh_missing.stderr
        assert cmesh_missing.stderr.splitlines()[-1] == 'FileNotFoundError: installed COMSOL native resource is missing: '+cmesh_name,cmesh_missing.stderr
    finally:
        cmesh_held.rename(cmesh_path)
    assert cmesh_path.read_bytes()==cmesh_bytes
# COMSOL_MESH_RESOURCES_INSTALLED_END
# Exercise the installed Assembly stages without invoking a solver.
from msplatform.adapters.comsol import assembly_electrostatic_model as asm_model
from msplatform.adapters.comsol import assembly_field_solution as asm_solution
from msplatform.adapters.comsol import assembly_field_export as asm_export
from msplatform.results import field_solution_product as asm_field_product
asm_pure = pathlib.Path(sysconfig.get_path('purelib')).resolve()
for asm_module in (asm_model, asm_solution, asm_export, asm_field_product):
    assert pathlib.Path(asm_module.__file__).resolve().is_relative_to(asm_pure)
assert callable(asm_model.prepare_model) and callable(asm_solution.solve_stationary)
assert callable(asm_solution.recover_stationary) and callable(asm_export.export_world_scalar)
asm_resources = {'assembly_electrostatic_model.m', 'verify_assembly_electrostatic_bindings.m',
    'solve_assembly_stationary.m', 'read_assembly_stationary_solution.m',
    'export_assembly_world_scalar_field.m', 'sample_scalar_grid_blocks.m'}
assert asm_resources <= NATIVE_RESOURCES
asm_projection = {'electrode_groups': [{'instance_id':'rf','electrode_group_id':'drive'}],
    'assembly_frame_id':'world','outer_box_mm':{'min':[-2,-2,-2],'max':[2,2,2]}}
asm_request = {'group_voltages':[{'instance_id':'rf','electrode_group_id':'drive','voltage_v':17.0}],
    'relative_permittivity':1.0,'exterior':{'kind':'potential','voltage_v':0.0},
    'mesh':{'global_automatic_level':5,'electrode_hmax_mm':4.0},'study':{'kind':'stationary'}}
assert asm_model.validate_request(asm_projection, asm_request) == asm_request
try:
    asm_model.validate_request(asm_projection, dict(asm_request, group_voltages=[]))
except ValueError:
    pass
else:
    raise AssertionError('installed Assembly model accepted missing group voltage')
asm_solution_record = {'study_tag':'std1','solution_tag':'sol1','dataset_tag':'dset1',
    'dataset_solution':'sol1','solution_empty':False,'solution_count':1,
    'stored_main_solutions':1,'solution_dofs':1}
asm_solution.validate_solution_readback(asm_solution_record, study_tag='std1', solution_tag='sol1', dataset_tag='dset1')
asm_solution_data = root / 'assembly_solution_readback.json'
asm_solution_data.write_text(json.dumps(asm_solution_record), encoding='utf-8')
asm_solution_data_record = file_record(asm_solution_data, 'required_evidence')
for asm_version, asm_solver_key in ((1, 'backend'), (2, 'field_solver')):
    asm_field_manifest = root / ('assembly_solution_v' + str(asm_version) + '.json')
    asm_metadata = {asm_solver_key: 'comsol', 'scope': 'single_stationary_workpoint'}
    asm_field_doc = dict(schema_version=2, role='simulation_run_manifest', status='success', inputs={},
        outputs=[asm_solution_data_record], products=dict(solution=dict(schema_version=asm_version,
            kind='field_solution', status='complete', metadata=asm_metadata,
            data=dict(reopen_solution=asm_solution_data_record))))
    asm_field_manifest.write_text(json.dumps(asm_field_doc), encoding='utf-8')
    asm_field_original = asm_field_manifest.read_bytes()
    asm_field_ref = dict(manifest=file_record(asm_field_manifest), product_id='solution')
    asm_opened = asm_field_product.read_field_solution_product(asm_field_ref)
    assert asm_opened.metadata == asm_metadata and asm_opened.product_schema_version == asm_version
    assert asm_field_product.field_solution_solver(asm_opened) == 'comsol'
    assert asm_field_manifest.read_bytes() == asm_field_original
    asm_mixed = {**asm_metadata, 'backend': 'comsol', 'field_solver': 'comsol'}
    from msplatform.contracts.field_solution import validate_field_solution_metadata
    try:
        validate_field_solution_metadata(asm_version, asm_mixed)
    except ValueError:
        pass
    else:
        raise AssertionError('installed field solution accepted mixed solver names')
asm_grid = {'frame_id':'world','origin_mm':[-1,-1,-1],'pitch_mm':[1,1,1],
    'dimensions':[3,3,3],'block_points':5,'study_tag':'std1','solution_tag':'sol1','dataset_tag':'dset1'}
assert asm_export.validate_grid(asm_grid, asm_projection, asm_solution_record)['point_count'] == 27
try:
    asm_export.validate_grid(dict(asm_grid, dataset_tag='wrong'), asm_projection, asm_solution_record)
except ValueError:
    pass
else:
    raise AssertionError('installed scalar export accepted wrong dataset identity')
asm_helper = comsol_resource_path('sample_scalar_grid_blocks.m').resolve()
asm_helper_bytes = asm_helper.read_bytes()
asm_held = asm_helper.with_suffix(asm_helper.suffix+'.assembly-held')
assert not asm_held.exists(); asm_helper.rename(asm_held)
try:
    asm_missing = subprocess.run([sys.executable,'-I','-B','-X','utf8','-c',cmesh_child,
        json.dumps([str(source) for source in blocked_source_roots]),asm_helper.name],
        cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
    assert asm_missing.returncode != 0 and not asm_missing.stdout, asm_missing.stderr
    assert asm_missing.stderr.splitlines()[-1:] == ['FileNotFoundError: installed COMSOL native resource is missing: '+asm_helper.name], asm_missing.stderr
finally:
    asm_held.rename(asm_helper)
assert asm_helper.read_bytes() == asm_helper_bytes
# Exercise the installed scalar encoder and its physical missing-module refusal.
import struct
from msplatform.adapters.simion import scalar_pa_payload as asm_encoder
from msplatform.adapters.simion.standalone_pa_composition import HEADER as asm_header
from msplatform.adapters.simion.collision_pa import collision_pa_header as asm_read_header
asm_encoder_path = pathlib.Path(asm_encoder.__file__).resolve()
assert asm_encoder_path == asm_pure / 'msplatform/adapters/simion/scalar_pa_payload.py'
asm_encoder_bytes = asm_encoder_path.read_bytes()
asm_v = root / 'assembly_installed_scalar.pa'
asm_mask = root / 'assembly_installed_mask.pa'
asm_values = struct.pack('<27d', *([-0.0] + [float(i) for i in range(1, 27)]))
asm_valid = struct.pack('<27d', *([1.0] * 27))
asm_v.write_bytes(bytes(asm_header.size) + asm_values)
asm_mask.write_bytes(bytes(asm_header.size) + asm_valid)
asm_encoder.finalize_scalar_pair(asm_v, asm_mask,
    {'dimensions':[3,3,3], 'pitch_mm':[1,1,1], 'point_count':27})
assert asm_v.read_bytes()[asm_header.size:] == asm_values
assert asm_mask.read_bytes()[asm_header.size:] == asm_valid
assert asm_read_header(asm_v).max_voltage == 26.0
asm_encoder_held = asm_encoder_path.with_suffix('.py.encoder-held')
assert not asm_encoder_held.exists(); asm_encoder_path.rename(asm_encoder_held)
try:
    asm_encoder_child = cmesh_child[:cmesh_child.index('import msplatform.adapters.comsol.resources')]
    asm_encoder_child += "\nimport msplatform.adapters.simion.scalar_pa_payload\n"
    asm_encoder_missing = subprocess.run([sys.executable,'-I','-B','-X','utf8','-c',asm_encoder_child,
        json.dumps([str(source) for source in blocked_source_roots])],
        cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
    assert asm_encoder_missing.returncode != 0 and not asm_encoder_missing.stdout, asm_encoder_missing.stderr
    assert "No module named 'msplatform.adapters.simion.scalar_pa_payload'" in asm_encoder_missing.stderr
finally:
    asm_encoder_held.rename(asm_encoder_path)
assert asm_encoder_path.read_bytes() == asm_encoder_bytes
# The Store-aware Python owner replaces the retired Wehnelt task/report resources.
for retired_wehnelt_resource in ('build_wehnelt_build_only_task.m', 'write_wehnelt_build_only_report.m'):
    assert retired_wehnelt_resource not in NATIVE_RESOURCES
    assert not (matlab_directory/retired_wehnelt_resource).exists()
from msplatform.inputs.mr_physical_model import read_current_physical_model
assert callable(read_current_physical_model)
candidate = resolve_voltage_authority({'analyzer_electrode_voltages_v': [0.]*20}, dict(s1=1., s2=2., p1=3., p2=4.))
assert [candidate['analyzer_electrode_voltages_v'][i-1] for i in (11,12,13,14,16,17)] == [1.,1.,2.,2.,3.,4.]
corridor_task = native_resource_text('solve_mr_corridor_field.m')
assert 'mphload' in corridor_task and 'MRTOF_CORRIDOR_FIELD_COMPLETE_NO_FLIGHT_QUALIFICATION' in corridor_task
for name in ('export_corridor_scalar_field.m', 'build_and_export_paired_accelerator_field.m',
             'oatof_build_accelerator_geometry.m',
             'build_sectioned_geometry.m', 'build_accelerator_grids.m', 'run_paired_accelerator_pulse.m',
             'oatof_read_cartesian_release.m', 'oatof_cpt_solver_policy.m'):
    text = native_resource_text(name)
    assert native_resource_path(name).resolve() == matlab_directory / name
    assert native_resource_path(name).read_bytes() == text.encode('utf-8')
    assert text.startswith('function') and 'mfilename' not in text
from msplatform.components.ion_processor.native_geometry import native_projection
from msplatform.adapters.simion.ip_geometry import render_gem as render_ip_gem

# COOLING_DIAGNOSTICS_INSTALLED_BEGIN
from msplatform.analysis import cooling_diagnostics as cooling_diagnostics
assert pathlib.Path(cooling_diagnostics.__file__).resolve().is_relative_to(pathlib.Path(sysconfig.get_paths()['purelib']).resolve())
cohort=np.array([[90.,0.,0.],[110.,0.,0.]])
population_diagnostic=cooling_diagnostics.velocity_population_diagnostics(cohort,mass_amu=100.,charge_state=-1,
    reference_velocity_m_s=(100.,0.,0.),relative_weights=None,frame_id='lab',sample_kind='time_snapshot',
    reference_label='explicit nominal bath, not actual sampled gas')
assert population_diagnostic['velocity_covariance_m2_s2'][0][0]==100.
assert population_diagnostic['mean_velocity_m_s']==[100.,0.,0.]
assert population_diagnostic['mean_laboratory_energy_ev']>population_diagnostic['mean_reference_relative_energy_ev']>0.
cooling_path=pathlib.Path(cooling_diagnostics.__file__);cooling_held=cooling_path.with_suffix('.missing-test-held')
with temporarily_hide_selected(cooling_path, cooling_held):
    cooling_missing=subprocess.run([sys.executable,'-I','-B','-c','import msplatform.analysis.cooling_diagnostics'],
        cwd=root,capture_output=True,text=True,timeout=30,check=False)
    assert cooling_missing.returncode!=0 and 'cooling_diagnostics' in cooling_missing.stderr
# COOLING_DIAGNOSTICS_INSTALLED_END




ip = fixture['ip']
projection = native_projection(ip['baseline'], ip['numerics'])
assert len(projection['electrodes']) == 15
assert hashlib.sha256(render_ip_gem(projection).encode()).hexdigest() == ip['gem_sha256']
# Existing scientific source compiler and explicit unsolved input materializer.
# HS1 is an explicit source input (inert by default); no vendor/physics execution is claimed.
from msplatform.applications import ip_native_preparation as ip_preparation
from msplatform.inputs import ip_native_inputs as ip_input_owner
from msplatform.io import ip_collision_observations as ip_collision_io
from msplatform.adapters.simion.collision_hs1 import adapt_hs1_for_repeat_fly
compiled_ip = ip_preparation.compile_source(ip['preparation_config'])
assert len(compiled_ip['states']) == ip['source']['particle_count']
assert hashlib.sha256(render_ip_gem(compiled_ip['config']['native_projection']).encode()).hexdigest() == ip['gem_sha256']
assert 'workbench_seed_path' not in compiled_ip['config'] and 'native_field' not in compiled_ip['config']
ip_authorities = {}
ip_input_root = root / ('explicit-ip-inputs-' + sys.argv[2])
ip_input_root.mkdir()
for key in ('baseline', 'numerics', 'source', 'acceptance', 'native_operating_point', 'gas_environment'):
    path = ip_input_root / (key + '.json')
    path.write_text(json.dumps(ip['preparation_config'][key]), encoding='utf-8')
    ip_authorities[key] = path
ip_hs1 = ip_input_root / 'selected_HS1_source.lua'
ip_hs1.write_bytes(bytes.fromhex(ip['hs1_input_bytes_hex']))
assert hashlib.sha256(ip_hs1.read_bytes()).hexdigest() == ip['hs1_input_sha256']
ip_output = root / ('unsolved-ip-inputs-' + sys.argv[2])
ip_output.mkdir()
ip_materialized = ip_preparation.materialize_inputs(ip_output, ip['preparation_config'], configuration_files=ip_authorities, hs1_source=ip_hs1)
assert (ip_output/'simion/processor.fly2').read_text() == compiled_ip['fly2']
assert (ip_output/'simion/source_states.lua').read_text() == compiled_ip['source_states']
assert (ip_output/'inputs/collision_hs1_original.lua').read_bytes() == ip_hs1.read_bytes()
assert (ip_output/'simion/collision_hs1.lua').read_text() == adapt_hs1_for_repeat_fly(ip_hs1.read_text(encoding='utf-8'))
assert not (ip_output/'simion/processor.iob').exists() and not list((ip_output/'simion').glob('*.pa*'))
assert not (ip_output/'simion/iob_seed').exists()
# Explicit selected CSG is preserved across representation grids in the installed API.
from msplatform.components.ion_processor import native_geometry as ip_design_owner
from msplatform.adapters.simion import ip_geometry as ip_geometry_owner
ip_purelib = pathlib.Path(sysconfig.get_path('purelib')).resolve()
assert pathlib.Path(ip_collision_io.__file__).resolve() == ip_purelib/'msplatform/io/ip_collision_observations.py'
ip_rng_path = ip_output/ip_collision_io.RNG_NAME
ip_rng_rows = [dict(particle_id=i, global_particle_id=i, seed=152+i-1) for i in (1, 2)]
ip_collision_io.publish_rng_observations(ip_rng_path, ip_rng_rows)
ip_rng_bound = dict(path=str(ip_rng_path), bytes=ip_rng_path.stat().st_size, exists=True,
                    sha256=hashlib.sha256(ip_rng_path.read_bytes()).hexdigest(), format=ip_collision_io.RNG_FORMAT)
assert list(ip_collision_io.read_rng_observations(ip_rng_bound)) == ip_rng_rows
assert pathlib.Path(ip_preparation.__file__).resolve() == ip_purelib/'msplatform/applications/ip_native_preparation.py'
assert pathlib.Path(ip_input_owner.__file__).resolve() == ip_purelib/'msplatform/inputs/ip_native_inputs.py'
assert pathlib.Path(ip_design_owner.__file__).resolve() == ip_purelib/'msplatform/components/ion_processor/native_geometry.py'
assert pathlib.Path(ip_geometry_owner.__file__).resolve() == ip_purelib/'msplatform/adapters/simion/ip_geometry.py'
ip_choice = {name: ip['preparation_config']['numerics'][name] for name in ('native_grid_mm', 'native_aux_segments')}
ip_selected_config = copy.deepcopy(ip['preparation_config'])
ip_selected_config['baseline']['physical_design_selection'] = ip_choice
ip_selected = ip_preparation.compile_source(ip_selected_config)
assert ip_selected['config']['native_projection'] == projection
assert ip_selected['config']['physical_design_selection']['selection'] == ip_choice
ip_coarse_config = copy.deepcopy(ip_selected_config)
ip_coarse_config['numerics']['native_grid_mm'] = .2
ip_coarse = ip_preparation.compile_source(ip_coarse_config)
assert ip_coarse['config']['native_projection']['electrodes'] == projection['electrodes']
assert ip_coarse['config']['native_projection']['shape_gu'] != projection['shape_gu']
assert ip_coarse['config']['physical_design_selection'] == ip_selected['config']['physical_design_selection']
assert ip_coarse['states'] == ip_selected['states']
ip_coarse_numerics = ip_input_root/'coarse-numerics.json'
ip_coarse_numerics.write_text(json.dumps(ip_coarse_config['numerics']), encoding='utf-8')
ip_selected_baseline = ip_input_root/'selected-baseline.json'
ip_selected_baseline.write_text(json.dumps(ip_coarse_config['baseline']), encoding='utf-8')
ip_coarse_authorities = dict(ip_authorities, numerics=ip_coarse_numerics, baseline=ip_selected_baseline)
ip_selected_output = root/('selected-ip-inputs-' + sys.argv[2])
ip_selected_output.mkdir()
ip_preparation.materialize_inputs(ip_selected_output, ip_coarse_config, configuration_files=ip_coarse_authorities,
                                  hs1_source=ip_hs1)
ip_frozen_config = json.loads((ip_selected_output/'inputs/resolved_model.json').read_text(encoding='utf-8-sig'))
assert ip_frozen_config['physical_design_selection'] == ip_coarse['config']['physical_design_selection']
assert ip_frozen_config['native_projection'] == ip_coarse['config']['native_projection']
assert (ip_selected_output/'simion/processor.gem').read_text(encoding='utf-8') == render_ip_gem(ip_coarse['config']['native_projection'])
assert not (ip_selected_output/'simion/processor.iob').exists() and not list((ip_selected_output/'simion').glob('*.pa*'))
ip_design = ip_design_owner.select_physical_design(ip['baseline'], selection_grid_mm=ip_choice['native_grid_mm'],
                                                          auxiliary_segments=ip_choice['native_aux_segments'])
ip_tampered = copy.deepcopy(ip_design)
ip_tampered['projection']['electrodes'][4]['cutouts'][0]['min_mm'][1] += .01
from msplatform.components.ion_processor.native_geometry import represent_selected_ip_design
try: represent_selected_ip_design(ip_tampered, baseline=ip['baseline'], grid_mm=.2)
except ValueError as error: assert str(error) == 'selected IP physical design differs from its declared source'
else: raise AssertionError('tampered IP physical selection was accepted')
print('INSTALLED_IP_SELECTED_PHYSICAL_DESIGN=PASS')
print('INSTALLED_IP_INPUTS=' + json.dumps(dict(hs1_input_kind=ip['hs1_input_kind'], hs1_sha256=ip['hs1_input_sha256'], particles=len(compiled_ip['states']), vendor_execution_count=0)))
from msplatform.adapters.simion.resources import native_resource_path as ip_resource
for resource_name in ('runtime.lua', 'build_workbench.lua', 'probe_native_field.lua', 'extraction_force_audit.lua'):
    assert (ip_output/'simion'/resource_name).read_bytes() == ip_resource('ip_' + resource_name).read_bytes()
missing_ip_resource = ip_resource('ip_runtime.lua')
hidden_ip_resource = missing_ip_resource.with_name(missing_ip_resource.name + '.missing')
with temporarily_hide_selected(missing_ip_resource, hidden_ip_resource):
    ip_missing_output = root / ('missing-ip-inputs-' + sys.argv[2])
    ip_missing_output.mkdir()
    try: ip_preparation.materialize_inputs(ip_missing_output, ip['preparation_config'], configuration_files=ip_authorities, hs1_source=ip_hs1)
    except FileNotFoundError as error: assert 'ip_runtime.lua' in str(error)
    else: raise AssertionError('missing installed IP runtime was accepted')
    assert not list(ip_missing_output.iterdir())
# Actual canonical manifest-CLI projection of explicit inert owner records.
from msplatform.applications import ip_field_adoption
assert not (pathlib.Path(sysconfig.get_path('purelib'))/'msplatform/workflows/ion_processor/field_reference.py').exists()
ip_reference_child = root / ('ip-reference-child-' + sys.argv[2])
for directory in ('inputs', 'simion'):
    (ip_reference_child/directory).mkdir(parents=True, exist_ok=True)
ip_reference_parent = pathlib.Path(ip['field_reference_parent'])
shutil.copyfile(ip_reference_parent/'simion/processor.gem', ip_reference_child/'simion/processor.gem')
ip_reference_model = copy.deepcopy(ip['field_reference_model'])
reference_result = ip_field_adoption.bind_native_field(ip_reference_child, ip_reference_model, ip_reference_parent)
assert reference_result['native_field_manifest'] == str(ip_reference_parent/'run_manifest.json')
reference_receipt = json.loads((ip_reference_child/'inputs/native_field_consumption.json').read_text())
assert len(reference_receipt['family_records']) == 18
assert reference_receipt['payload_validation'] == 'launcher_immutable_source_guard_required_before_native_use'
assert not list((ip_reference_child/'simion').glob('*.pa*'))
(ip_reference_child/'inputs/resolved_model.json').write_text(json.dumps(ip['field_reference_model']), encoding='utf-8')
(ip_reference_child/'run_config.json').write_text('{"inputs":{"existing":"keep"}}', encoding='utf-8')
ip_field_adoption.adopt_native_field(ip_reference_child, ip_reference_parent)
assert json.loads((ip_reference_child/'run_config.json').read_text())['inputs']['existing'] == 'keep'
# The actual installed canonical verifier also rejects an incomplete owner publication.
reference_journal = ip_reference_parent / '.run_terminal_publication.json'
reference_journal_before = reference_journal.read_bytes() if reference_journal.exists() else None
reference_journal.write_text('{}', encoding='utf-8')
try:
    import subprocess
    try: ip_field_adoption.bind_native_field(ip_reference_child, copy.deepcopy(ip['field_reference_model']), ip_reference_parent)
    except ValueError as error:
        assert str(error) == 'run terminal publication is incomplete; replay its journal'
    else: raise AssertionError('incomplete owner publication was accepted')
finally:
    if reference_journal_before is None: reference_journal.unlink()
    else: reference_journal.write_bytes(reference_journal_before)
# Verify the installed application uses the actual typed verifier.
from msplatform.execution import manifest_verification
assert ip_field_adoption.verify_run_manifest is manifest_verification.verify_run_manifest
assert reference_receipt['verification'].startswith('RUN_MANIFEST_VERIFY=PASS SCOPE=consumer_projection ')
assert reference_receipt['verification'].endswith('\n')
verifier_path = pathlib.Path(manifest_verification.__file__).resolve()
hidden_verifier = verifier_path.with_name(verifier_path.name+'.missing')
with temporarily_hide_selected(verifier_path, hidden_verifier):
    import subprocess
    missing_verifier = subprocess.run([sys.executable,'-I','-B','-c',
        'from msplatform.applications.ip_field_adoption import bind_native_field'],
        cwd=root, capture_output=True, text=True, timeout=30)
    assert missing_verifier.returncode != 0 and 'manifest_verification' in missing_verifier.stderr
# A missing canonical owner must not fall back to the retired repository body.
reference_module_path = pathlib.Path(ip_field_adoption.__file__)
hidden_reference_module = reference_module_path.with_name(reference_module_path.name+'.missing')
with temporarily_hide_selected(reference_module_path, hidden_reference_module):
    import subprocess
    missing_reference = subprocess.run([sys.executable,'-I','-c',
        'from msplatform.applications.ip_field_adoption import bind_native_field'],
        cwd=root, capture_output=True, text=True, timeout=30)
    assert missing_reference.returncode != 0 and 'ip_field_adoption' in missing_reference.stderr
from msplatform.components.ion_processor.timing import derive_native_timing
from importlib.resources import files
from msplatform.adapters.simion.resources import native_resource_path
timing = derive_native_timing(ip['baseline'])
assert math.isclose(timing['primary_quench_us'], 7500.)
assert math.isclose(timing['pulse_start_us'], 7500.135135135135)
assert native_resource_path('native_drive.lua').read_bytes() == ip['native_drive'].encode('utf-8')
for name, count, digest in (
    # The paired sampler writes the v2 facts wire, but uses the same PA field query.
    ('export_paired_accelerator_field.lua', 3814, 'e67771c6ff7bc4f35d3228e4daa3ff1578b8a5dff113053122c2185b21e9df66'),
    ('paired_accelerator_pulse.lua', 5516, '007c7847319ced4ebdaf99f0309e819d06c62a96607a1ed1808ce2352029aaf9'),
    ('scientific_event_csv.lua', 1688, '0f74fcbec8cf1a9035dfdd57c43bef85bf4af2a76a65c2813e8f2f02b3cf71c4'),
    ('voltage_waveforms.lua', 1052, '09290616fab0677bdea12d194ae49e4dbe9e2e5f6a2199d7c811b67046965b2d'),
    ('rf_drive.lua', 6741, '29955e8c9e00cec75d773446eae011d93990068bf2c5a45b6236aac35e86774c'),
    ('rf_oatof_frontend_hook.lua', 7918, 'aef4acfb520ae2cd73b66d43bf2e9369a049a66478e0d3dd8b4696ef3c85a24a'),
    ('pulse_timing_hook.lua', 3913, 'e3ef5a0b08b73e23c566df23f84102052b9f2d45f0ada9ae768094cc6c287d37'),
    ('audit_frontend_working_fields.lua', 5910, 'a3c07078e53a22cf741f3c3d1a415373c7b261b39dc3b89f7c3a345e8a63845f'),
    ('audit_downstream_fields.lua', 2910, '04612af248950f7bbde490c51a3c46a0a18a4acb8119f0e59201572c9fac81fa'),
    ('build_iob.lua', 1260, 'ea609486410f5d8a388cc51a9df193625b8f00356b8a78ce354c222d9eff35d6'),
    ('build_dirichlet_patch_operating_pa.lua', 5359, 'ae69a4ebb153f21652d69a712cab9fe9a19fa4b70c03dfb343f8d169231ea7dd'),
    ('export_standalone_pa.lua', 2592, '2152afe2af738c9cf715518847617ce858fdaef2c874aa29f44fb1f5db93924b'),
    # The exact current exporter adds a separate collision-only carrier; regular copy mode is unchanged.
    ('export_detached_standalone_pa.lua', 9729, '2709c6507d2f7794c603630d2df21474d988d1fe5721ca32fa265ac750e735ae'),
):
    payload = native_resource_path(name).read_bytes()
    actual = (len(payload), hashlib.sha256(payload).hexdigest())
    assert actual == (count, digest), (name, actual, (count, digest))
    if name == 'export_paired_accelerator_field.lua':
        v2_header = br'schema_version=2\nrole=paired_accelerator_field_sample_facts\nfield_sampler=simion\n'
        legacy_header = br'backend=SIMION\n'
        assert payload.count(v2_header) == 1 and legacy_header not in payload
        unchanged_except_header = payload.replace(v2_header, legacy_header, 1)
        assert len(unchanged_except_header) == 3746
        assert hashlib.sha256(unchanged_except_header).hexdigest() == 'ccf136da2821ec93c1cbcb6335863da1494e041b36860b3011a12cbc30919c29'
    if name == 'export_detached_standalone_pa.lua':
        assert b'--collision-carrier' in payload and b'COLLISION_CARRIER_CLEARED_NODES=' in payload
from msplatform.components.ion_processor.guide_interface import export_guide_contract
from msplatform.contracts.rigid_transform import RigidTransform
guide = export_guide_contract(dict(ip['model'], native_projection=projection), ip['identities'])
assert len(guide['rod_array']['rods']) == 8
from msplatform.applications.paired_static_preparation import prepare as prepare_paired_field
from msplatform.applications import paired_static_field as paired_store
from msplatform.compute.paired_static_field import PairedStaticFieldRequest
assert pathlib.Path(paired_store.__file__).resolve().is_relative_to(installed_purelib)
assert pathlib.Path(prepare_paired_field.__code__.co_filename).resolve().is_relative_to(installed_purelib)
from msplatform.execution.owner import recover_store_stage
assert callable(recover_store_stage)
assert not hasattr(paired_store, 'run_paired_static_comparison')
assert installed_missing_module('msplatform.backends.comsol.paired_static_field')
assert installed_missing_module('msplatform.workflows.paired_accelerator_static_field')
assert installed_missing_module('msplatform.workflows.paired_accelerator_static_field.runtime')
assert not (installed_purelib/'msplatform/workflows/resources/paired_accelerator_static_field.ps1').exists()
paired = fixture['paired_static']
from tempfile import TemporaryDirectory
with TemporaryDirectory(prefix='paired-installed-', dir=root) as isolated:
    installed_output = pathlib.Path(isolated)
    expected_plan = json.loads(json.dumps(paired['expected_plan']))
    authored_output = pathlib.Path(expected_plan['sample_points']['path']).parent
    assert installed_output != authored_output
    installed_plan = prepare_paired_field(
        root/'paired-request.json', installed_output,
        prepared_model_path=root/paired['model_name'], prepared_model_reference=paired['reference'],
    )
    # Only the three output paths differ; retain equality for all reported sizes,
    # hashes, geometry, source authority, voltages, sample schema and counts.
    records = (expected_plan['sample_points'],
               expected_plan['native_geometry_compilation']['gem_record'],
               expected_plan['native_geometry_compilation']['geometry_record'])
    for record in records:
        original = pathlib.Path(record['path'])
        assert original.parent == authored_output
        target = installed_output/original.name
        assert target.read_bytes() == original.read_bytes(), original.name
        record['path'] = str(target.resolve())
    assert installed_plan == expected_plan
assert PairedStaticFieldRequest(root/'paired-request.json').comsol_source == 'fresh'
paired_refusal = subprocess.run([sys.executable, '-I', '-m', 'msplatform', 'paired-static-field',
    str(root/'paired-request.json'), '--comsol-source', 'saved_samples', '--execution-environment', str(root/'absent-paired-env.json'),
    '--workspace', str(root/'absent-paired-workspace'), '--artifact-root', str(root/'absent-paired-store'),
    '--profile', 'paired', '--run-id', 'installed-rejection', '--reserve-bytes', '4096'],
    cwd=root, capture_output=True, text=True, timeout=30, check=False)
assert paired_refusal.returncode == 2 and 'selected reuse requires one' in paired_refusal.stderr, paired_refusal.stderr
assert not (root/'absent-paired-store').exists()

with section_timing('independent_oa_two_zone_entrypoints', sys.argv[2]):
    from msplatform.compute import oa_two_zone_comsol, oa_two_zone_simion
    from msplatform.results import oa_two_zone_products
    for installed_module in (oa_two_zone_comsol, oa_two_zone_simion, oa_two_zone_products):
        assert pathlib.Path(installed_module.__file__).resolve().is_relative_to(installed_purelib)
    assert files('msplatform.adapters.comsol').joinpath('matlab', 'trace_oatof_two_zone_model.m').is_file()
    assert not files('msplatform.adapters.comsol').joinpath('matlab', 'run_candidate_contract_build.m').is_file()
    for retired_oa in ('run_candidate', 'run_candidate_workflow', 'candidate_stage_execution',
                       'candidate_comsol_stage', 'candidate_simion_stage'):
        assert installed_missing_module('msplatform.workflows.oa_candidate.' + retired_oa)
    assert installed_missing_module('msplatform.workflows.oa_tof_design.execution_binding')
    assert installed_missing_module('msplatform.backends.simion.native_stage_completion')
    retired_oa_cli = subprocess.run([sys.executable, '-I', '-B', '-m',
        'msplatform.workflows.oa_candidate.run_candidate', '--help'], cwd=root, capture_output=True,
        text=True, encoding='utf-8', timeout=30, check=False)
    assert retired_oa_cli.returncode != 0 and 'No module named' in retired_oa_cli.stderr, retired_oa_cli.stderr
    current_oa_cli = subprocess.run([sys.executable, '-I', '-B', '-m', 'msplatform', 'oa-two-zone', '--help'],
        cwd=root, capture_output=True, text=True, encoding='utf-8', timeout=30, check=False)
    assert current_oa_cli.returncode == 0, current_oa_cli.stderr
    assert all(action in current_oa_cli.stdout for action in ('solve-comsol', 'evaluate-simion'))
    assert 'export-cad' not in current_oa_cli.stdout
    oa_missing = root/('absent-oa-two-zone-' + sys.argv[2])
    oa_refusal = subprocess.run([sys.executable, '-I', '-B', '-m', 'msplatform', 'oa-two-zone', 'export-cad',
        '--saved-model-reference', str(oa_missing/'reference.json'), '--execution-environment',
        str(oa_missing/'deployment.json'), '--workspace', str(oa_missing), '--environment-profile', 'oa-stage',
        '--artifact-root', str(oa_missing/'store')], cwd=root, capture_output=True, text=True, encoding='utf-8',
        timeout=30, check=False)
    assert oa_refusal.returncode == 2 and 'invalid choice' in oa_refusal.stderr, oa_refusal.stderr
    assert not oa_missing.exists()

with section_timing('current_layout_and_migrated_entries', sys.argv[2]):
    from msplatform.results import simion_layout_registration as layout_results
    from msplatform.compute import ion_processor as ip_compute, mr_analysis, oa_mr_timing, rf_transport
    from msplatform.applications import oa_mr, oa_radial
    assert installed_missing_module('msplatform.compute.oa_mr')
    assert installed_missing_module('msplatform.compute.oa_radial')
    for installed_module in (layout_results, ip_compute, mr_analysis, oa_mr, oa_mr_timing, oa_radial, rf_transport):
        assert pathlib.Path(installed_module.__file__).resolve().is_relative_to(installed_purelib)
    for kind, layout_reference in fixture['current_layouts'].items():
        registered = layout_results.read_layout_registration(layout_reference, expected_layout_kind=kind)
        names = layout_results.layout_bundle_names(kind)
        assert {name: registered.data_path(name).name for name in names} == names
        assert registered.producer['status'] == 'success' and registered.metadata['physical_model'] is False
        try:
            layout_results.read_layout_registration(dict(layout_reference, product_id='retired_layout'), expected_layout_kind=kind)
        except ValueError:
            pass
        else:
            raise AssertionError('unbound layout id was accepted')
    for file in ('ip_native_process_support.ps1', 'oa_mr_transport.ps1', 'build_oa_layout_placeholders.lua'):
        assert files('msplatform.adapters.simion').joinpath('resources', file).is_file()
    assert files('msplatform.applications').joinpath('resources', 'run_oa_flight.ps1').is_file()
    assert not files('msplatform.adapters.simion').joinpath('resources', 'run_oa_flight.ps1').is_file()
    assert installed_missing_module('msplatform.adapters.simion.oa_two_zone_evaluation')
    assert files('msplatform.applications').joinpath('resources', 'ion_processor_native_stage.ps1').is_file()
    assert files('msplatform.applications').joinpath('resources', 'oa_mr_continuous_stage.ps1').is_file()
    for file in ('evaluate_ion_processor.ps1', 'run_candidate_flight.ps1', 'register_candidate_layout_template.ps1', 'build_candidate_layout_placeholders.ps1'):
        assert not files('msplatform.adapters.simion').joinpath('resources', file).is_file()
    for file in ('oa_mr.ps1', 'ip_functional.ps1', 'register_simion_layout_template.ps1',
                 'paired_accelerator_pulse_controller.ps1'):
        assert not files('msplatform').joinpath('workflows', 'resources', file).is_file()
    for retired in ('msplatform.workflows.mr_study_store', 'msplatform.workflows.oa_mr',
                    'msplatform.workflows.oa_candidate', 'msplatform.workflows.ion_processor.native_functional',
                    'msplatform.workflows.native_tracing', 'msplatform.backends.simion.rf_layout_template',
                    'msplatform.workflows.native_evidence', 'msplatform.workflows.tracing',
                    'msplatform.workflows.oa_tof_design.run_campaign', 'msplatform.workflows.oa_tof_design.experiment_campaign',
                    'msplatform.workflows.historical_field_diagnostic', 'msplatform.workflows.oa_recorded_release_diagnostics',
                    'msplatform.backends.simion.operations', 'msplatform.backends.simion.reflectron_response_binding',
                    'msplatform.backends.simion.field_closure', 'msplatform.backends.simion.field_validation',
                    'msplatform.backends.simion.field_identity', 'msplatform.backends.simion.field_audit',
                    'msplatform.workflows.rf_native_transport', 'msplatform.backends.comsol.static_field_binding',
                    'msplatform.backends.simion.native_static_field_provider',
                    'msplatform.backends.simion.ip_mr_scalar_binding', 'msplatform.backends.simion.paired_static_store',
                    'msplatform.workflows.paired_accelerator_static_field.store_workflow',
                    'msplatform.workflows.paired_accelerator_pulse',
                    'msplatform.workflows.oa_focus_store_analysis',
                    'msplatform.workflows.scalar_tracing', 'msplatform.recipes', 'msplatform.compute.native_trace',
                    'msplatform.backends.simion.scalar_sample_binding',
                    'msplatform.backends.simion.carrier_rf_pulse_scalar_binding',
                    'msplatform.backends.simion.generic_scalar_binding',
                    'msplatform.backends.simion.pa_family_cache',
                    'msplatform.backends.simion.simion_component_pa_plan',
                    'msplatform.backends.simion.grounded_runtime', 'msplatform.backends.simion.native_analyzer_coarse_raw',
                    'msplatform.examples.study',
                    'msplatform.backends.simion.oa_focus_controller_store'):
        assert installed_missing_module(retired), retired
    retired_mr_cli = subprocess.run([sys.executable, '-I', '-B', '-m', 'msplatform.workflows.mr_study_store', '--help'],
        cwd=root, capture_output=True, text=True, encoding='utf-8', timeout=30, check=False)
    assert retired_mr_cli.returncode and 'No module named' in retired_mr_cli.stderr, retired_mr_cli.stderr

with section_timing('independent_assembly_field_entries', sys.argv[2]):
    from msplatform.adapters.simion import downstream_fields_worker, rf_fields as simion_rf_fields
    from msplatform.adapters.simion import ip_mr_field_transport
    from msplatform.applications import rf_fields as managed_rf_fields
    from msplatform.applications import ip_mr_fields
    for installed_module in (downstream_fields_worker, simion_rf_fields, managed_rf_fields, ip_mr_field_transport, ip_mr_fields):
        assert pathlib.Path(installed_module.__file__).resolve().is_relative_to(installed_purelib)
    assert installed_missing_module('msplatform.backends.simion.downstream_fields_worker')
    assert installed_missing_module('msplatform.backends.simion.rf_field_execution')
    assert installed_missing_module('msplatform.backends.simion.ip_mr_field_execution')

spec = fixture['source']
states = generate_release_states(spec)
assert states == fixture['expected_states']
assert [state['particle_id'] for state in states] == list(range(1, len(states) + 1))
from msplatform.io.release_state_table import CANONICAL_COLUMNS, read_release_state_table
logical_identity = []
for index in range(2):
    table, receipt = root / f'states-{index}.parquet', root / f'receipt-{index}.json'
    written = materialize_release(spec, table, receipt)
    assert validate_materialized_release(receipt) == written
    assert pathlib.Path(written['state_table']['path']) == table.resolve()
    assert written['state_table']['sha256'] == hashlib.sha256(table.read_bytes()).hexdigest().upper()
    rows = read_release_state_table(table)
    assert tuple(rows[0]) == CANONICAL_COLUMNS
    assert rows == states
    assert all(type(row['particle_id']) is int for row in rows)
    logical_identity.append(written['state_identity'])
assert logical_identity[0] == logical_identity[1]
for mutation in ('strategy', 'count'):
    invalid = copy.deepcopy(spec)
    if mutation == 'strategy': invalid['sampling']['strategy'] = 'unregistered_strategy'
    else: invalid['particle_count'] = 0
    try: generate_release_states(invalid)
    except ValueError: pass
    else: raise AssertionError('invalid source accepted')

recipe, components = fixture['composition'], fixture['components']
before = copy.deepcopy((recipe, components))
parent = compile_assembly_layout(recipe, components)
connection_recipe, connection_components = root/'assembly-composition.json', root/'connection-components.json'
connection_recipe.write_text(json.dumps(recipe), encoding='utf-8')
connection_components.write_text(json.dumps(components), encoding='utf-8')
file_plan = compile_assembly_files(connection_recipe, connection_components, root)
assert {key:value for key,value in file_plan.items() if key != 'input_files'} == parent
connection_plan = root/'connection-plan.json'
connection_plan.write_text(json.dumps(file_plan), encoding='utf-8')
verify_assembly_plan_file(connection_plan, source_root=root)
connection_components.unlink()
try: verify_assembly_plan_file(connection_plan, source_root=root)
except machine_contracts.ContractError as error: assert 'missing' in str(error)
else: raise AssertionError('missing connection provider file accepted')
assert (recipe, components) == before
check = parent['connection_checks'][0]
assert check['upstream_center_mm'] == [0, -68, 32]
assert check['downstream_center_mm'] == [0, -67, 32]
assert check['upstream_outward_normal'] == [0, 1, 0]
assert check['downstream_outward_normal'] == [0, -1, 0]
assert check['gap_mm'] == 1
snapshot = copy.deepcopy(parent)
declaration = dict(instance_ids=['guide'], research_scope='installed guide test',
                   boundary_assumptions='downstream metal omitted')
local = derive_assembly_scope(parent, local_scope=declaration)
assert parent == snapshot and local['composition'] == parent['composition']
provider = fixture['provider_layout']
actual = compile_assembly_layout(provider['composition'], provider['components'])
assert actual == provider['expected_layout']
assert actual['connection_checks'][0]['gap_mm'] == 1.
assert {item['component_id'] for item in provider['components'].values()} == {'rf_multipole_ion_optics'}

real = fixture['rf_oa_layout']
assert {item['component_id'] for item in real['components'].values()} == {'rf_multipole_ion_optics', 'orthogonal_accelerator'}
assert all(item['schema_version'] == 5 for item in real['components'].values())
real_plan = compile_assembly_layout(real['composition'], real['components'])
assert real_plan == real['expected_layout'] and real_plan['schema_version'] == 9
assert real_plan['connection_checks'][0]['gap_mm'] == 1.
for record in real['provider_inputs'].values():
    assert hashlib.sha256((root / record['path']).read_bytes()).hexdigest() == record['sha256']
bindings = dict(schema_version=2, role='backend_electrode_bindings', backend='simion',
                field_domain_id='installed_real_frontend', provider_inputs=real['provider_inputs'],
                bindings=[dict(instance_id=instance, electrode_group_id=row['electrode_group_id'], native_electrode_id=i)
                          for i, (instance, row) in enumerate(((key, row) for key, interface in real['components'].items()
                                                              for row in interface['component_electrodes']), 1)])
validate_electrode_bindings(real['components'], bindings, field_domain_id=bindings['field_domain_id'],
                            provider_inputs=real['provider_inputs'])
assert ElectrodeKey('oa', 'repeller') != ElectrodeKey('guide', 'repeller')
missing = copy.deepcopy(bindings); missing['bindings'].pop()
try: validate_electrode_bindings(real['components'], missing, field_domain_id=bindings['field_domain_id'], provider_inputs=real['provider_inputs'])
except ValueError: pass
else: raise AssertionError('incomplete installed binding accepted')

partition = partition_cohort([2,7,19], [(19,'exit'),(2,'unknown'),(7,'exit')],
                             categories=('exit','unknown'), relative_weights={2:1.,7:2.,19:3.})
assert partition['mother_particle_ids'] == [2,7,19]
assert partition['counts'] == {'exit':2,'unknown':1} and partition['weight_sums'] == {'exit':5.,'unknown':1.}
efficiency = subset_efficiency([2,7,19],[7,19],[2,7,19],relative_weights={2:1.,7:2.,19:3.})
assert efficiency['count_fraction'] == 2/3 and efficiency['relative_weight_fraction'] == 5/6
state_row = fixture['neutral_state']
state_report = write_component_particle_state_csv(root/'neutral-state.csv', [state_row])
neutral = load_component_particle_state_csv(root/'neutral-state.csv')
assert state_report == neutral.report and neutral.rows[0]['particle_id'] == 91
assert neutral.rows[0]['instrument_time_us'] == 12.5 and neutral.rows[0]['state_event'] == 'snapshot'
assert neutral.rows[0]['phase_rad'] is None

assert local['scope']['kind'] == 'local'
assert local['scope']['boundary_connection_ids'] == ['guide_to_oa']
declaration['instance_ids'] = ['guide', 'oa']
assert derive_assembly_scope(parent, local_scope=declaration)['scope']['kind'] == 'local'
invalid = copy.deepcopy(components)
invalid['guide']['ports']['exit']['outward_normal'] = [0, 0, 2]
try: compile_assembly_layout(recipe, invalid)
except ValueError: pass
else: raise AssertionError('non-unit normal accepted')

assert half_height_width(np.array([-1., 0., 1.]), np.array([0., 1., 0.])) == (1., -.5, .5, 1)
times = np.array([9.90, 9.95, 9.98, 10., 10.02, 10.05, 10.10])
settings = AnalysisSettings()
metrics, _ = compute_time_peak_metrics(times, settings)
assert math.isclose(metrics['mean_tof_us'], 10., rel_tol=0., abs_tol=2e-15)
assert math.isclose(metrics['std_tof_ns'], 65.57438524302, rel_tol=0., abs_tol=1e-10)
assert metrics['direct_fwhm_tof_ns'] > 0
metadata = metrics['analysis_metadata']
assert metadata['sample_sigma_ddof'] == 1
assert metadata['method_id'] == 'common_gaussian_kde_time_v2'
assert metadata['units'] == {'tof':'us', 'time_width':'ns', 'time_density':'1/us'}
assert metadata['settings'] == settings.to_dict()
assert metadata['weight_policy'] == 'equal_positive_relative_weights'
assert metadata['sample_count'] == 7 and metadata['effective_sample_count'] == 7.
assert metadata['scientific_qualification'] == 'not_assessed'
assert metadata['time_reference']['clock_qualification'] == 'unspecified'
assert metadata['mass_axis'] is None
strict, _ = compute_nominal_mass_peak_metrics(times, 100., settings)
strict_metadata = strict['analysis_metadata']
assert strict_metadata['schema_version'] == 2
assert strict_metadata['method_id'] == 'common_gaussian_kde_nominal_mass_v1'
assert strict_metadata['mass_axis']['absolute_calibration'] is False
assert strict_metadata['mass_axis']['mapping_method'] == 'nominal_mean_relative_square_v1'
assert strict_metadata['mass_axis']['nominal_mass_amu'] == 100.
assert strict_metadata['fwhm_definition']['interpolation'] == 'linear'
assert strict_metadata['time_reference']['clock_qualification'] == 'unspecified'
assert strict_metadata['sample_count'] == 7 and strict_metadata['weight_policy'] == 'equal_positive_relative_weights'
assert strict_metadata['scientific_qualification'] == 'not_assessed'
assert strict['nominal_mass_resolution_fwhm'] > 0 and 'mass_resolution' not in strict
try: compute_time_peak_metrics(times, settings, weights=np.arange(1., 8.))
except ValueError: pass
else: raise AssertionError('unequal weights accepted')

schemas = sorted(machine_contracts.SCHEMA_DIR.glob('*.schema.json'))
assert [path.name for path in schemas] == fixture['contract_schemas']
registry = machine_contracts.schema_registry()
schema_ids = [json.loads(path.read_text(encoding='utf-8'))['$id'] for path in schemas]
assert len(schema_ids) == len(set(schema_ids))
reference_count = 0
def check_references(value, base_uri):
    global reference_count
    if isinstance(value, dict):
        if '$id' in value: base_uri = urljoin(base_uri, value['$id'])
        if '$ref' in value:
            registry.resolver(base_uri).lookup(value['$ref'])
            reference_count += 1
        for child in value.values(): check_references(child, base_uri)
    elif isinstance(value, list):
        for child in value: check_references(child, base_uri)
for path in schemas:
    schema = json.loads(path.read_text(encoding='utf-8'))
    check_references(schema, schema['$id'])
assert reference_count > 0

# The real new user slice runs from installed providers and package resources.
from unittest.mock import patch
from msplatform import assembly as assembly_api, components as component_api, examples as example_api
from msplatform import particle_release as particle_release_api
from msplatform.applications import simion_operations as simion_api
from msplatform.applications.capability_planning import compile_admitted_simion_geometry as compile_assembly_geometry
from msplatform.assembly.models.oa_tof.split_geometry import admit_split_geometry_facts
from msplatform.applications.assembly_fields import admit_split_field_facts
with patch('subprocess.Popen', side_effect=AssertionError('hidden native action')), \
     patch.object(pathlib.Path, 'mkdir', side_effect=AssertionError('hidden workspace creation')), \
     patch.object(pathlib.Path, 'write_text', side_effect=AssertionError('hidden file write')):
    import importlib.util
    study = example_api.load_example_document('rf_split_oatof_native_small_v1')
    release = particle_release_api.sample_release(study['release'])
    assert len(release.rows) == 3 and isinstance(release, particle_release_api.ReleaseRealization)
    assert study['release']['release_spec']['mother_particle_count'] == 100
    assert [row['particle_id'] for row in release.rows] == [1000003, 1000020, 1000037]
    assert installed_find_spec('msplatform.api') is None
    actual_components = {name:component_api.resolve_component(request) for name,request in study['component_requests'].items()}
    actual_assembly = assembly_api.assemble(study['composition'], actual_components)
    # Read the same independent components through the installed author entry.
    from msplatform.inputs.tracing_author import read_trace_author as installed_load_recipe
    split_path = pathlib.Path(example_api.__file__).with_name('rf_split_oatof_native_small_v1.json')
    split_recipe = installed_load_recipe(split_path).to_dict()
    split_study = split_recipe
    split_components = {name:component_api.resolve_component(request)
                        for name,request in split_study['component_requests'].items()}
    split_assembly = assembly_api.assemble(split_study['composition'], split_components)
    split_facts = admit_split_geometry_facts(split_assembly)
    actual_geometry = compile_assembly_geometry(split_assembly, numerics=split_study['numerics']['geometry'], split_facts=split_facts)
    independent_study = copy.deepcopy(split_study)
    original_release = copy.deepcopy(split_study['release'])
    independent_study['release'] = {'deliberately_invalid_release_not_a_geometry_input': True}
    independent_components = {name:component_api.resolve_component(request)
                              for name,request in independent_study['component_requests'].items()}
    independent_assembly = assembly_api.assemble(independent_study['composition'], independent_components)
    independent_geometry = compile_assembly_geometry(independent_assembly, numerics=independent_study['numerics']['geometry'],
        split_facts=admit_split_geometry_facts(independent_assembly))
    assert independent_geometry == actual_geometry
    assert split_study['release'] == original_release
    oa_study = example_api.load_example_document('oa_two_three_geometric_v1')
    oa_components = {name:component_api.resolve_component(request)
                     for name,request in oa_study['component_requests'].items()}
    oa_assembly = assembly_api.assemble(oa_study['composition'], oa_components)
    assert oa_assembly.composition_plan['stage'] == 'layout_only'
    assert oa_assembly.composition_plan['scope']['connection_ids'] == []
    retired_oa_author = copy.deepcopy(oa_study['composition'])
    retired_oa_author['connections'] = [dict(connection_id='two_to_three',
        upstream=dict(instance_id='two', port_id='axial_exit'),
        downstream=dict(instance_id='three', port_id='side_entry'), gap_mm=1., coupling_mode='state_handoff')]
    try:
        assembly_api.assemble(retired_oa_author, oa_components)
    except machine_contracts.ContractError as retired_layout_error:
        assert 'state_handoff' in str(retired_layout_error)
    else:
        raise AssertionError('installed assembly accepted the retired author transport edge')
    from msplatform.components.geometry_members import assembly_geometry_members
    oa_members = assembly_geometry_members(dict(composition_plan=oa_assembly.composition_plan,
                                               components_resolved=oa_assembly.components_resolved,
                                               components_source=oa_assembly.components_source))
    assert len(oa_members) == 30
    assert sum(member['representation_role']=='physical_solid' for member in oa_members) == 25
    from msplatform.adapters.comsol import assembly_geometry as installed_comsol_geometry
    from msplatform.adapters.comsol import geometry_execution as installed_comsol_stage
    from msplatform.applications import comsol_tracing as installed_comsol_application
    assert not hasattr(installed_comsol_stage, 'build_geometry')
    for module in (installed_comsol_geometry, installed_comsol_stage, installed_comsol_application):
        assert pathlib.Path(module.__file__).resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')))
    installed_comsol_snapshot = dict(composition_plan=actual_assembly.composition_plan,
        components_resolved=actual_assembly.components_resolved, components_source=actual_assembly.components_source)
    installed_comsol_projection = installed_comsol_geometry.project_assembly_geometry(
        installed_comsol_snapshot, outer_box_mm={'min': [-1000]*3, 'max': [1000]*3})
    assert len(installed_comsol_projection['members']) == 77
    assert len(installed_comsol_projection['electrode_groups']) == 51
    assert actual_assembly.composition_plan == installed_comsol_snapshot['composition_plan']
    try:
        installed_comsol_application.build_geometry(split_assembly,
            outer_box_mm={'min': [0]*3, 'max': [1]*3},
            geometry_validation={'position_mm': 0, 'normal_abs': 0}, context=None)
    except ValueError as error:
        assert 'outer box' in str(error)
    else:
        raise AssertionError('COMSOL geometry accepted a clipped domain before native admission')
    from msplatform.adapters.simion.oa_compiler import _extent
    from msplatform.adapters.simion.prepared_model import RF_PHYSICS, compile_prepared_model
    from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model, project_admitted_resolved_drive
    oa_domains = {}
    for instance, design in oa_assembly.components_resolved.items():
        from msplatform.components.orthogonal_accelerator.geometry_members import iter_geometry_members
        extents = [_extent(member['shape']) for member in iter_geometry_members(design)]
        bounds = {axis+suffix:fn(b[i][j] for b in extents)+margin for i,axis in enumerate('xyz')
                  for suffix,j,fn,margin in [('_min',0,min,-1.),('_max',1,max,1.)]}
        oa_domains[instance] = dict(cell_mm_xyz=dict(x=.25,y=.25,z=.1),pa_bounds_mm=bounds)
    from msplatform.applications.capability_planning import compile_admitted_simion_geometry
    oa_geometry = compile_admitted_simion_geometry(oa_assembly, numerics=dict(component_domains=oa_domains))
    oa_drive = dict(clock=dict(clock_epoch_id='installed-OA-model',authority_sha256='A'*64,
        phase_reference_instrument_time_us=0.),groups={instance:{group:dict(kind='static',
        voltage_v=0. if group=='grounded_shield' else 1234.+index) for index,group in enumerate(mapping)}
        for instance,mapping in oa_geometry.frontend_geometry['electrode_bindings'].items()})
    oa_model = compile_admitted_prepared_model(oa_geometry, oa_assembly.components_resolved, drive=oa_drive, physics=RF_PHYSICS)
    assert oa_model.document['field_status']=='not_solved' and oa_model.document['source_status']=='not_requested'
    assert set(oa_model.document['drive']['groups'])=={'two','three'} and 'downstream_geometry' not in oa_model.document
    assert not oa_model.document['geometry']['downstream_specs']
    from msplatform.adapters.simion.assembly_fields import plan_fields_execution
    from msplatform.applications.assembly_fields import execute_fields
    assert callable(execute_fields)
    assert installed_find_spec('msplatform.backends.simion.field_execution') is None
    oa_field_graph=plan_fields_execution(oa_model,numerics=dict(refine_policy='vendor_default'))
    assert oa_field_graph['expected_operation_ids']==['materialize_geometry','refine_two','refine_three','audit_fields']
    assert plan_fields_execution(oa_model,numerics=dict(refine_policy='vendor_default'),reuse_fields_reference={})['expected_operation_ids']==['audit_fields']
    oa_invalid=copy.deepcopy(oa_drive);oa_invalid['groups']['two'].pop('repeller')
    try: compile_admitted_prepared_model(oa_geometry,oa_assembly.components_resolved,drive=oa_invalid,physics=RF_PHYSICS)
    except ValueError: pass
    else: raise AssertionError('installed OA model accepted a missing actual group')
    rf_only = assembly_api.assemble(actual_assembly.composition_plan['composition'], actual_components,
        local_scope=dict(instance_ids=['multipole'], research_scope='installed independent RF only',
                         boundary_assumptions='explicit local scope; retain complete parent'))
    rf_geometry = compile_admitted_simion_geometry(rf_only, numerics=dict(component_domains={
        'multipole':dict(cell_mm_xyz=dict(x=.2,y=.2,z=.1))}))
    assert rf_geometry.frontend_geometry['role'] == 'simion_independent_rf_geometry'
    assert set(rf_geometry.frontend_gems) == {'multipole'} and not rf_geometry.downstream_specs
    rf_model_components = {name:rf_geometry.components_resolved[name] for name in rf_geometry.frontend_geometry['composition_plan']['scope']['instance_ids']}
    rf_model_drive = project_admitted_resolved_drive(rf_geometry, rf_model_components,
        clock=dict(clock_epoch_id='installed-RF-model-fixture', authority_sha256='A'*64,
                   phase_reference_instrument_time_us=0.))
    rf_model = compile_admitted_prepared_model(rf_geometry, rf_model_components, drive=rf_model_drive, physics=RF_PHYSICS)
    assert 'pulse' not in rf_model.document['drive'] and 'downstream_geometry' not in rf_model.document
    assert rf_model.document['native_frame_id'] == rf_geometry.frontend_geometry['composition_plan']['assembly_frame_id']
    assert rf_model.document['field_status'] == 'not_solved' and rf_model.document['source_status'] == 'not_requested'
    from msplatform.capabilities import capabilities as query_capabilities
    rf_query = query_capabilities(dict(schema_version=1, operation='prepare_model', arguments=dict(
        compiled=rf_geometry, components_resolved=rf_model_components, drive=rf_model_drive, physics=RF_PHYSICS)))
    assert rf_query['contract_status'] == 'accepted' and rf_query['native_qualification'] == 'not_granted'
    assert rf_query['validator'] == 'msplatform.applications.capability_planning.plan_simion_model'
    from msplatform.adapters.simion.native_plans import plan_model_preparation
    from msplatform.adapters.simion.resources import structural_seed_path
    from msplatform.execution.resources import resource_path
    from msplatform.io.manifest_records import file_record
    try:
        plan_model_preparation(rf_model, geometry_assets={name:dict(raw_record={},surface_records=[])
            for name in rf_geometry.frontend_gems}, run_directory=root/'RF-plan-only',
            seed_record=file_record(structural_seed_path(1),'required_evidence'),
            native_path_resource=resource_path('native_run_path.lua'))
    except ValueError as error:
        assert 'explicit raw and surface records' in str(error), str(error)
    else:
        raise AssertionError('installed RF model accepted a missing required surface witness')

    from msplatform.adapters.simion.assembly_fields import plan_fields_execution
    rf_field_plan = plan_fields_execution(rf_model, numerics=dict(refine_policy='vendor_default'))
    assert rf_field_plan['expected_operation_ids'] == ['materialize_geometry','refine_multipole','audit_fields']
    rf_field_query = query_capabilities(dict(schema_version=1, operation='solve_fields', arguments=dict(
        model=rf_model, numerics=dict(refine_policy='vendor_default'))))
    assert rf_field_query['contract_status'] == 'accepted' and rf_field_query['native_qualification'] == 'not_granted'
    assert rf_field_query['validator'] == 'msplatform.applications.capability_planning.plan_simion_fields'
    assert plan_fields_execution(rf_model, numerics=dict(refine_policy='explicit_convergence',
        convergence_v={'multipole':.001}), reuse_fields_reference={})['expected_operation_ids'] == ['audit_fields']
    from msplatform.adapters.simion.resources import native_resource_path
    import msplatform
    for name in ['refine_rf_field_family.lua','audit_rf_field_family.lua']:
        assert native_resource_path(name).is_file() and native_resource_path(name).is_relative_to(pathlib.Path(msplatform.__file__).parent)
    from msplatform.applications.simion_tracing_plan import plan_tracing_execution
    from msplatform.adapters.simion.rf_tracing_program import render_rf_controls
    rf_state=copy.deepcopy(state_row)
    rf_state.update(parent_particle_id=None,source_component_id='multipole',target_component_id='multipole',
        frame_id=rf_geometry.frontend_geometry['composition_plan']['components']['multipole']['local_frame_id'],
        clock_epoch_id=rf_model_drive['clock']['clock_epoch_id'],state_event='source_birth',
        instrument_time_us=1.25,particle_birth_time_us=1.25,lineage_birth_time_us=1.25,
        particle_age_us=0.,lineage_age_us=0.,last_component_elapsed_time_us=0.,phase_reference_id=None,phase_rad=None)
    rf_packet=dict(schema_version=1,role='canonical_release_realization',state_kind='source_birth',rows=[rf_state],
        clock={k:rf_model_drive['clock'][k] for k in ('clock_epoch_id','authority_sha256')},
        mother=dict(records={rf_state['particle_id']:dict(rf_state,source_component_entry_time_us=1.25)},
                    fates=[dict(particle_id=rf_state['particle_id'],category='released')]),realization=dict(spec=dict(particle_count=1,
                        species=dict(species_kind='ion',mass_amu=rf_state['mass_amu'],charge_state=rf_state['charge_state']))))
    rf_tracing_args=dict(particles=rf_packet,clock_records={k:dict(path='C:/pure-fixture/'+k+'.json',exists=True,bytes=32,sha256='A'*64)
        for k in ('clock_authority','instrument_epoch')},propagation=dict(schema_version=1,scope='continuous_assembly',
        end_policy=dict(maximum_particle_age_us=2.),consumed_plane_events=[],stop=None,
        dynamics=dict(kinematics='nonrelativistic',collisions='none',space_charge='none')),
        observations=dict(plane_observations=[]),numerics=dict(maximum_step_us=.01,trajectory_quality=5,rf_steps_per_period=32,grouped=1))
    rf_tracing_plan=plan_tracing_execution(rf_model,**rf_tracing_args)
    assert rf_tracing_plan['flight']['tracing_kind']=='independent_rf' and 'pulse' not in rf_tracing_plan['flight']
    assert rf_tracing_plan['absolute_deadlines_us_by_particle_id']=={rf_state['particle_id']:3.25}
    rf_tracing_query=query_capabilities(dict(schema_version=1,operation='trace',arguments=dict(model=rf_model,**rf_tracing_args)))
    assert rf_tracing_query['contract_status']=='accepted' and rf_tracing_query['native_qualification']=='not_granted'
    retired_track_query=query_capabilities(dict(schema_version=1,operation='track',arguments=dict(model=rf_model,**rf_tracing_args)))
    assert retired_track_query['contract_status']=='unsupported'
    assert 'RF_DYNAMICS_V1' in render_rf_controls(rf_model,rf_tracing_plan,assets={},native_sources={})['program']
    installed_rf_tracing_resource=native_resource_path('rf_tracing.lua').resolve()
    assert installed_rf_tracing_resource.is_file()
    assert installed_rf_tracing_resource==pathlib.Path(sysconfig.get_path('purelib')).resolve()/'msplatform/adapters/simion/resources/rf_tracing.lua'
    assert not (installed_rf_tracing_resource.parent/'rf_tracking.lua').exists()
    oa_packet=copy.deepcopy(rf_packet)
    oa_packet['clock']={key:oa_drive['clock'][key] for key in ('clock_epoch_id','authority_sha256')}
    oa_state=oa_packet['rows'][0]
    oa_state.update(source_component_id='two',target_component_id='two',clock_epoch_id=oa_drive['clock']['clock_epoch_id'],
        frame_id=oa_geometry.frontend_geometry['composition_plan']['components']['two']['local_frame_id'])
    oa_packet['mother']['records']={oa_state['particle_id']:dict(oa_state,source_component_entry_time_us=1.25)}
    oa_args=dict(rf_tracing_args,particles=oa_packet,numerics=dict(maximum_step_us=.01,trajectory_quality=0))
    oa_tracing=plan_tracing_execution(oa_model,**oa_args)
    assert oa_tracing['flight']['tracing_kind']=='independent_oa'
    assert oa_tracing['source_provenance']['mother_particle_ids']==[oa_state['particle_id']]
    oa_controls=render_rf_controls(oa_model,oa_tracing,assets={},native_sources={})
    assert oa_controls['build_metadata']['component_kind']=='orthogonal_accelerator'
    assert 'oa_pulse_hook' in oa_controls['program'] and 'pulse' not in oa_tracing['flight']
    assert query_capabilities(dict(schema_version=1,operation='trace',arguments=dict(model=oa_model,**oa_args)))['contract_status']=='accepted'

    selected = actual_geometry.frontend_geometry['composition_plan']['scope']['instance_ids']
    model_components = {name:actual_geometry.components_resolved[name] for name in selected}
    model_drive = copy.deepcopy(split_study['drive'])
    model_drive.pop('clock_authority')
    model_drive['clock'].update(clock_epoch_id='installed-software-fixture', authority_sha256='A'*64)
    planned_model = compile_prepared_model(actual_geometry, model_components, drive=model_drive, physics=split_study['physics'],
        split_facts=split_facts)
    selected_numerics = split_study['numerics']['fields']
    split_fields = admit_split_field_facts(planned_model, rf_reference_voltage_v=selected_numerics.get('rf_reference_voltage_v'))
    planned_fields = plan_fields_execution(planned_model, numerics=selected_numerics, field_facts=split_fields)
    assert len(planned_fields['expected_operation_ids']) == 8
    assert planned_fields['expected_operation_ids'][-2:] == ['build_fields','verify_fields']
# Full installed RF–IP geometry request; the baseline comes from the existing
# versioned IP fixture, and the physical selection is explicit.
from msplatform.adapters.comsol import ip_prism as installed_ip_prism
from msplatform.components.geometry_members import assembly_geometry_members
ip_comsol_pure = pathlib.Path(sysconfig.get_path('purelib')).resolve()
ip_prism_path = pathlib.Path(installed_ip_prism.__file__).resolve()
assert ip_prism_path == ip_comsol_pure/'msplatform/adapters/comsol/ip_prism.py'
ip_comsol_baseline = copy.deepcopy(ip['baseline'])
ip_comsol_baseline['physical_design_selection'] = {'native_grid_mm':.1,'native_aux_segments':60}
ip_comsol_baseline['electrode_contours'] = copy.deepcopy(ip['formed_contours'])
ip_comsol_rf = component_api.resolve_component(study['component_requests']['multipole'])
ip_comsol_ip = component_api.resolve_component(dict(provider_id='ion_processor',
    design=dict(baseline=ip_comsol_baseline)))
# Reuse the current example's frame and poses, not its OA/TOF membership.
ip_comsol_recipe = copy.deepcopy(study['composition'])
ip_comsol_rows = {row['instance_id']: row for row in ip_comsol_recipe['instances']}
ip_comsol_rf_row, ip_comsol_ip_row = ip_comsol_rows['multipole'], ip_comsol_rows['oa']
ip_comsol_recipe['instances'] = [ip_comsol_rf_row, ip_comsol_ip_row]
ip_comsol_recipe['containments'] = []
ip_comsol_rf_row['transform']['translation_mm'] = [-ip_comsol_rf.assembly_interface['ports']['mechanical_exit']['center_mm'][2],0,0]
ip_comsol_ip_row.update(instance_id='ion_processor',component_id=ip_comsol_ip.assembly_interface['component_id'])
ip_comsol_ip_row['transform']['from_frame_id'] = ip_comsol_ip.assembly_interface['local_frame_id']
ip_comsol_recipe['connections'] = [dict(connection_id='mp_ip',upstream=dict(instance_id='multipole',port_id='mechanical_exit'),
    downstream=dict(instance_id='ion_processor',port_id='guide_inlet'),gap_mm=0.,coupling_mode='monolithic_joint_solve')]
ip_comsol_assembly = assembly_api.assemble(ip_comsol_recipe,{'multipole':ip_comsol_rf,'ion_processor':ip_comsol_ip})
ip_comsol_before = copy.deepcopy((ip_comsol_assembly.composition_plan,ip_comsol_assembly.components_source,ip_comsol_assembly.components_resolved))
ip_comsol_result = installed_comsol_stage.resolve_geometry_request(ip_comsol_assembly,
    outer_box_mm={'min':[-10000]*3,'max':[10000]*3},geometry_validation={'position_mm':0,'normal_abs':0})
ip_comsol_projection = ip_comsol_result['projection']
assert ip_comsol_projection['members'] == list(assembly_geometry_members(ip_comsol_result['assembly']))
ip_comsol_members = [m for m in ip_comsol_projection['members'] if m['instance_id']=='ion_processor']
assert len(ip_comsol_members)==15 and len({m['electrode_group_id'] for m in ip_comsol_members})==15
assert len(ip_comsol_projection['native_shapes'])==len(ip_comsol_projection['members'])
assert 'ip_certified_prism' in repr(ip_comsol_projection['native_shapes'])
assert (ip_comsol_assembly.composition_plan,ip_comsol_assembly.components_source,ip_comsol_assembly.components_resolved)==ip_comsol_before
ip_prism_bytes = ip_prism_path.read_bytes(); ip_prism_held = ip_prism_path.with_suffix('.comsol-held')
assert not ip_prism_held.exists(); ip_prism_path.rename(ip_prism_held)
try:
    ip_prism_child = r"""import importlib.abc,json,os,pathlib,sys
""" + installed_author_guard(legacy_path_message=True) + r"""import msplatform.adapters.comsol.ip_prism
"""
    ip_prism_missing=subprocess.run([sys.executable,'-I','-B','-X','utf8','-c',ip_prism_child,
        json.dumps([str(p) for p in blocked_source_roots])],cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
    assert ip_prism_missing.returncode!=0 and not ip_prism_missing.stdout,ip_prism_missing.stderr
    assert ip_prism_missing.stderr.splitlines()[-1:]==["ModuleNotFoundError: No module named 'msplatform.adapters.comsol.ip_prism'"],ip_prism_missing.stderr
finally:
    ip_prism_held.rename(ip_prism_path)
assert ip_prism_path.read_bytes()==ip_prism_bytes

# Synthetic scalar PAs exercise the installed support path, not FEM or native fields.
import struct
from msplatform.adapters.simion import scalar_fill as installed_scalar_fill
from msplatform.adapters.simion.standalone_pa_composition import PaHeader
scalar_fill_path = pathlib.Path(installed_scalar_fill.__file__).resolve()
from msplatform.assembly import scalar_interiors as installed_scalar_interiors
assert installed_find_spec('msplatform.backends.comsol.assembly_scalar_fill') is None
scalar_interiors_path = pathlib.Path(installed_scalar_interiors.__file__).resolve()
scalar_pure = pathlib.Path(sysconfig.get_path('purelib')).resolve()
assert scalar_fill_path == scalar_pure/'msplatform/adapters/simion/scalar_fill.py'
assert scalar_interiors_path == scalar_pure/'msplatform/assembly/scalar_interiors.py'
scalar_rod = next(m for m in installed_comsol_projection['members']
                  if m['instance_id']=='multipole' and m['shape']['kind']=='rod')
scalar_shape, scalar_pose = scalar_rod['shape'], scalar_rod['transform']
scalar_local = [*scalar_shape['center_xy_mm'],(scalar_shape['z_min_mm']+scalar_shape['z_max_mm'])/2]
scalar_center = [scalar_pose['translation_mm'][i]+sum(scalar_pose['rotation'][i][j]*scalar_local[j] for j in range(3)) for i in range(3)]
scalar_pitch = scalar_shape['radius_mm']
scalar_grid = dict(frame_id=installed_comsol_projection['assembly_frame_id'],
    origin_mm=[v-scalar_pitch for v in scalar_center],pitch_mm=[scalar_pitch]*3,dimensions=[3]*3,point_count=27)
scalar_request = dict(group_voltages=[dict(instance_id=g['instance_id'],electrode_group_id=g['electrode_group_id'],
    voltage_v=17. if (g['instance_id'],g['electrode_group_id'])==(scalar_rod['instance_id'],scalar_rod['electrode_group_id']) else 0.)
    for g in installed_comsol_projection['electrode_groups']])
scalar_dir = root/('installed-scalar-support-'+sys.argv[2]); scalar_dir.mkdir()
scalar_input, scalar_mask, scalar_output, scalar_outmask = [scalar_dir/name for name in ('v.pa','mask.pa','filled.pa','filled_mask.pa')]
scalar_values=[0.]*27; scalar_values[0]=-0.; scalar_masks=[1.]*27; scalar_masks[13]=0.; scalar_masks[16]=0.
scalar_input.write_bytes(PaHeader(-2,1,200.,3,3,3,1<<28,*([scalar_pitch]*3)).pack()+struct.pack('<27d',*scalar_values))
scalar_mask.write_bytes(PaHeader(-2,1,1.,3,3,3,1<<28,*([scalar_pitch]*3)).pack()+struct.pack('<27d',*scalar_masks))
scalar_before=(scalar_input.read_bytes(),scalar_mask.read_bytes())
scalar_before_sha256=tuple(hashlib.sha256(value).hexdigest() for value in scalar_before)
with patch('subprocess.Popen',side_effect=AssertionError('scalar support launched a process')):
    scalar_report=installed_scalar_fill.fill_invalid_scalar_pa(scalar_input,scalar_mask,scalar_output,scalar_outmask,
        grid=scalar_grid,classifier_factory=lambda: __import__("msplatform.assembly.scalar_interiors",fromlist=["InvalidNodeClassifier"]).InvalidNodeClassifier(installed_comsol_projection,scalar_request,scalar_grid),chunk_nodes=7)
scalar_out=scalar_output.read_bytes(); scalar_mask_out=scalar_outmask.read_bytes()
assert scalar_report['status']=='success' and scalar_report['qualification'] is False
assert struct.unpack_from('<d',scalar_out,56+13*8)[0]==17. and struct.unpack_from('<d',scalar_mask_out,56+13*8)[0]==1.
assert struct.unpack_from('<d',scalar_mask_out,56+16*8)[0]==0.
assert scalar_out[56:72]==scalar_before[0][56:72] and scalar_out[56:64]==struct.pack('<d',-0.)
assert (scalar_input.read_bytes(),scalar_mask.read_bytes())==scalar_before
scalar_missing_child = r"""import importlib.abc,json,os,pathlib,sys,sysconfig
""" + installed_author_guard(legacy_path_message=True) + r"""module=importlib.import_module('msplatform.adapters.simion.scalar_fill')
assert pathlib.Path(module.__file__).resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve())
if sys.argv[2]=='missing_classifier':
 print('SCALAR_ADAPTER_IMPORTED=PASS',flush=True)
 args=json.loads(sys.argv[3])
 module.fill_invalid_scalar_pa(*map(pathlib.Path,args['paths']),grid=args['grid'],
  classifier_factory=lambda: importlib.import_module('msplatform.assembly.scalar_interiors').InvalidNodeClassifier(
   {},{},args['grid']),chunk_nodes=7)
 raise AssertionError('missing classifier accepted')
"""
missing_scalar_output = scalar_dir/'missing-filled.pa'
missing_scalar_mask = scalar_dir/'missing-filled-mask.pa'
scalar_child_args = dict(paths=[str(scalar_input),str(scalar_mask),str(missing_scalar_output),str(missing_scalar_mask)],
    grid=scalar_grid)
for member_path, missing_module, mode in (
        (scalar_fill_path, 'msplatform.adapters.simion.scalar_fill', 'missing_adapter'),
        (scalar_interiors_path, 'msplatform.assembly.scalar_interiors', 'missing_classifier')):
    member_bytes=member_path.read_bytes()
    member_sha256=hashlib.sha256(member_bytes).hexdigest()
    member_held=member_path.with_suffix('.scalar-held')
    assert not member_held.exists()
    with temporarily_hide_selected(member_path, member_held):
        missing=subprocess.run([sys.executable,'-I','-B','-X','utf8','-c',scalar_missing_child,
            json.dumps([str(p) for p in blocked_source_roots]),mode,json.dumps(scalar_child_args)],
            cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
        assert missing.returncode!=0,missing.stderr
        assert missing.stdout == ('SCALAR_ADAPTER_IMPORTED=PASS\n' if mode=='missing_classifier' else ''),missing.stdout
        assert missing.stderr.splitlines()[-1:]==[f"ModuleNotFoundError: No module named '{missing_module}'"],missing.stderr
        assert not missing_scalar_output.exists() and not missing_scalar_mask.exists()
    assert member_path.read_bytes()==member_bytes and hashlib.sha256(member_path.read_bytes()).hexdigest()==member_sha256
    assert (scalar_input.read_bytes(),scalar_mask.read_bytes())==scalar_before
    assert tuple(hashlib.sha256(path.read_bytes()).hexdigest() for path in (scalar_input,scalar_mask))==scalar_before_sha256

assert {name:len(actual_components[name].assembly_interface['component_electrodes'])
        for name in ('oa','tof')} == {'oa':25,'tof':18}
assert len(actual_geometry.downstream_specs) == 3 and all(actual_geometry.frontend_gems.values())
# Explicit inert RF wire fixture exercises the installed parser, not SIMION.
from msplatform.applications.simion_tracing_execution import collect_rf_tracing_logs
wire_source=rf_tracing_plan['rows'][0]
rf_control=render_rf_controls(rf_model,rf_tracing_plan,assets={},native_sources={})
wire_birth=dict(event='source_release',reason='none',particle_id=wire_source['particle_id'],ion=1,
    instrument_time_us=wire_source['instrument_time_us'],mass_amu=wire_source['mass_amu'],charge_state=wire_source['charge_state'],instance=1)
wire_birth.update({a+'_mm':wire_source['position_'+a+'_mm'] for a in 'xyz'})
wire_birth.update({'v'+a+'_mm_per_us':wire_source['velocity_'+a+'_m_s']/1000 for a in 'xyz'})
wire_terminal=dict(wire_birth,event='terminal',reason='unknown',instrument_time_us=wire_source['instrument_time_us']+.5,instance=0)
wire_path=root/('installed-inert-rf-wire-'+sys.argv[2]+'.log')
def rf_wire_text(terminal):
    return '\n'.join(['RF_DYNAMICS_V1: {"grouped":1,"repulsion":"none","relativity":0,"segment_global":1}',
        'RF_NATIVE_STATE_V1: '+json.dumps(wire_birth),'RF_NATIVE_STATE_V1: '+json.dumps(terminal),'status,Fly completed. 1 splats'])+'\n'
wire_path.write_text(rf_wire_text(wire_terminal),encoding='utf-8')
rf_wire_args=dict(source_rows={wire_source['particle_id']:wire_source},source_provenance=rf_tracing_plan['source_provenance'],
    flight=rf_tracing_plan['flight'],batches=[dict(source_row_range=[1,1],expected_particle_ids=[wire_source['particle_id']],build_metadata=rf_control['build_metadata'])])
wire_collection=collect_rf_tracing_logs([wire_path],**rf_wire_args)
assert wire_collection['native_terminals'][0]['instance']==0
assert wire_collection['census']['terminal_taxonomy']['particle_outcomes'][0]['category']=='unknown_native_terminal'
assert wire_collection['census']['unknown_is_loss'] is False
wire_path.write_text(rf_wire_text(dict(wire_terminal,raw_ion_splat=4)),encoding='utf-8')
try:
    collect_rf_tracing_logs([wire_path],**rf_wire_args)
except ValueError as error:
    assert 'wire fields differ' in str(error), str(error)
else:
    raise AssertionError('installed RF wire accepted retired unavailable terminal scalar')
wire_path.write_text(rf_wire_text(wire_terminal),encoding='utf-8')
from msplatform.adapters.simion.resources import gem_template_path, native_resource_path, structural_seed_path
from msplatform.execution.resources import resource_path
from msplatform.io.manifest_records import file_record
from msplatform.execution.terminal_publication import publish_terminal_state

# Explicit inert records exercise installed paired analysis and current Cartesian preparation.
from msplatform.applications.paired_accelerator_pulse import compare_paired_accelerator_pulse
from msplatform.components.orthogonal_accelerator.finite_pulse import admitted_pulse_source_rows
from msplatform.adapters.comsol.paired_pulse import materialize_comsol_task
from msplatform.adapters.comsol.resources import native_resource_path as paired_comsol_resource_path
from msplatform.io.paired_pulse_source_table import read_source_table
from msplatform.applications.paired_accelerator_pulse_inputs import select_current_prepulse_states
from msplatform.results.artifacts import open_artifact
paired_fixture = fixture['paired_pulse_analysis']
paired_output = root/('paired-analysis-'+sys.argv[2])
paired_output.mkdir()
source = open_artifact(paired_fixture['trajectory'], expected_kind='trajectory_result')
selection = select_current_prepulse_states(source, static_plan=paired_fixture['static_plan'],
    capture_time_us=paired_fixture['capture_time_us'])
admitted = admitted_pulse_source_rows(selection)
paired_rows = admitted['rows']
assert [row['particle_id'] for row in paired_rows] == [7, 99, 123]
assert all([float(row[key]) for key in ('x_mm','y_mm','z_mm','vx_m_per_s','vy_m_per_s','vz_m_per_s')]
           == [1., -2., -18., 1000., -2000., 3000.] for row in paired_rows)
# The driver uses the public prepare owner; the installed reader and materializer
# consume its frozen typed authority without generating or running native physics.
prepared_plan = json.loads(pathlib.Path(paired_fixture['prepared_plan']).read_text(encoding='utf-8'))
assert prepared_plan['schema_version'] == 3 and 'source_csv' not in prepared_plan
prepared_rows = read_source_table(prepared_plan['source_table'], frame_id=prepared_plan['frame_id'],
    clock_epoch_id=prepared_plan['clock_epoch_id'], source_time_us=prepared_plan['source_time_us'],
    expected_particle_ids=prepared_plan['selected_particle_ids'], base_dir=pathlib.Path(paired_fixture['prepared_plan']).parent)
assert [row['particle_id'] for row in prepared_rows] == [41, 7]
assert all([row[key] for key in ('x_mm','y_mm','z_mm','vx_m_per_s','vy_m_per_s','vz_m_per_s')]
           == [1., -2., -18., 1000., -2000., 3000.] for row in prepared_rows)
prepared_before = hashlib.sha256(pathlib.Path(prepared_plan['source_table']['path']).read_bytes()).hexdigest()
# Freeze the explicitly selected installed MATLAB task and its two direct
# helper resources; this is a software closure check, not a MATLAB run.
from msplatform.io.manifest_records import freeze_file
native_code = paired_output/'native_code'
native_matlab = native_code/'src/msplatform/adapters/comsol/matlab'
native_matlab.mkdir(parents=True)
paired_native_resources = ('run_paired_accelerator_pulse.m', 'oatof_read_cartesian_release.m',
                           'oatof_cpt_solver_policy.m')
for name in paired_native_resources:
    installed_native = paired_comsol_resource_path(name).resolve()
    assert installed_native.is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve())
    frozen_native = native_matlab/name
    freeze_file(installed_native, frozen_native, retention_classifier=lambda _path, **_options: 'required_evidence')
    assert frozen_native.read_bytes() == installed_native.read_bytes()
pulse_private_work = paired_output.with_name(paired_output.name + '-private-work').resolve()
pulse_private_work.mkdir()
task = materialize_comsol_task(pathlib.Path(paired_fixture['prepared_plan']), paired_output/'native', native_code,
    private_work=pulse_private_work)
task_source = pathlib.Path(task['matlab']).read_text(encoding='utf-8')
assert task_source.startswith("addpath('" + native_matlab.as_posix().replace("'", "''") + "');\n")
assert 'run_paired_accelerator_pulse(' in task_source
import csv
assert str(pulse_private_work) not in task_source and str(pulse_private_work) not in json.dumps(task)
assert not list((paired_output/'native').rglob('*.csv'))
with (pulse_private_work/'pulse-source-wire.csv').open(newline='',encoding='utf-8') as stream:
    private_wire = list(csv.DictReader(stream))
assert [int(row['particle_id']) for row in private_wire] == [41, 7]
for expected, actual in zip(prepared_rows, private_wire, strict=True):
    assert all((int(actual[key]) if type(value) is int else float(actual[key])) == value for key,value in expected.items())
assert hashlib.sha256(pathlib.Path(prepared_plan['source_table']['path']).read_bytes()).hexdigest() == prepared_before
comparison_report = compare_paired_accelerator_pulse(pathlib.Path(paired_fixture['plan']),
    pathlib.Path(paired_fixture['comsol']), pathlib.Path(paired_fixture['simion']), paired_output/'comparison')
from msplatform.applications.results_export import export_csv
comparison_dir = paired_output/'comparison'
assert not (comparison_dir/'paired_pulse_differences.csv').exists()
export_csv('paired-pulse-differences', comparison_dir/'paired_pulse_comparison.json', paired_output/'differences.csv')
assert (paired_output/'differences.csv').read_text(encoding='utf-8') == paired_fixture['expected_differences']
assert {k:v for k,v in comparison_report.items() if k!='differences_table'} == {k:v for k,v in paired_fixture['expected_comparison'].items() if k!='differences_table'}
assert comparison_report['qualification'] == 'diagnostic_only'
assert not hasattr(sys.modules['msplatform.analysis.paired_accelerator_pulse'], 'compare_paired_accelerator_pulse')
for module_name in ('msplatform.applications.paired_accelerator_pulse',
                    'msplatform.analysis.paired_accelerator_pulse',
                    'msplatform.components.orthogonal_accelerator.finite_pulse',
                    'msplatform.adapters.comsol.paired_pulse', 'msplatform.io.paired_pulse_source_table'):
    assert pathlib.Path(sys.modules[module_name].__file__).resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve())
assert installed_missing_module('msplatform.adapters.comsol.prepulse_replay')
retired_prepulse = subprocess.run([sys.executable,'-I','-m','msplatform.adapters.comsol.prepulse_replay','--help'],
    cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30)
assert retired_prepulse.returncode != 0 and 'No module named msplatform.adapters.comsol.prepulse_replay' in retired_prepulse.stderr

# A declared software data fixture checks installed reading, not native science.
read_root = root/('published_contract_fixture_' + sys.argv[2])
read_root.mkdir()
state_record = file_record(root/'neutral-state.csv')
read_manifest = dict(schema_version=2, role='simulation_run_manifest',
    run_id='installation-software-fixture', project='software_fixture', mode='data_reading', status='failed',
    inputs={}, outputs=[state_record], products={'contract':dict(schema_version=1, kind='trajectory_result',
        status='complete', metadata={'scope':'software_contract_fixture_not_native'}, data={'state':state_record})})
publish_terminal_state(read_root, {'status':'failed'}, read_manifest)
artifact_reference = dict(manifest=file_record(read_root/'run_manifest.json'),product_id='contract')
with patch('subprocess.Popen', side_effect=AssertionError('read started native action')), \
     patch.object(pathlib.Path, 'write_text', side_effect=AssertionError('read wrote data')):
    assert installed_find_spec('msplatform.api') is None
    from msplatform.results.artifacts import open_artifact
    reopened = open_artifact(artifact_reference,expected_kind='trajectory_result')
    assert reopened.data_path('state') == (root/'neutral-state.csv').resolve()
    assert reopened.producer['status'] == 'failed'
import subprocess
read_only_probe = """
import importlib.abc,json,pathlib,sys,sysconfig
class RejectExecutionImports(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == 'msplatform.execution' or fullname.startswith('msplatform.execution.') or fullname.split('.')[0] in {'common','projects','integrations'}:
            raise AssertionError('installed data reader imported execution/repository code: '+fullname)
sys.meta_path.insert(0,RejectExecutionImports())
from msplatform import results
opened=results.open_artifact(json.loads(sys.argv[1]),expected_kind='trajectory_result')
assert opened.producer['status']=='failed'
assert opened.data_path('state').is_file()
purelib=pathlib.Path(sysconfig.get_path('purelib')).resolve()
for name,module in tuple(sys.modules.items()):
    if name=='msplatform' or name.startswith('msplatform.'):
        assert pathlib.Path(module.__file__).resolve().is_relative_to(purelib),(name,module.__file__)
assert not any(name=='msplatform.execution' or name.startswith('msplatform.execution.') for name in sys.modules)
print('INSTALLED_READ_ONLY_RESULTS=PASS')
"""
read_only = subprocess.run([sys.executable,'-I','-B','-c',read_only_probe,json.dumps(artifact_reference)],
    cwd=read_root,capture_output=True,text=True,encoding='utf-8',timeout=30)
assert read_only.returncode==0,read_only.stdout+read_only.stderr
assert 'INSTALLED_READ_ONLY_RESULTS=PASS' in read_only.stdout
# EXPORTED_AXIS_TRANSPORT_INSTALLED_BEGIN
from msplatform.analysis import axis_field_transport as exported_axis_module
from msplatform.contracts.particle_physics import mass_to_charge_th as exported_axis_mu, charge_to_mass_c_per_kg as exported_axis_qm
exported_axis_fixture=fixture['exported_axis_transport']
exported_axis_path=pathlib.Path(exported_axis_module.__file__).resolve()
assert exported_axis_path.is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve())
assert exported_axis_path.stat().st_size==exported_axis_fixture['module_bytes']
assert hashlib.sha256(exported_axis_path.read_bytes()).hexdigest()==exported_axis_fixture['module_sha256']
assert exported_axis_mu(200.0,2)==100.0
assert exported_axis_qm(200.0,2)==exported_axis_qm(100.0,1)
exported_axis_csv=root/('exported-axis-'+sys.argv[2]+'.csv')
for exported_axis_case in exported_axis_fixture['cases']:
    with exported_axis_csv.open('w',newline='',encoding='utf-8') as exported_axis_stream:
        exported_axis_writer=csv.DictWriter(exported_axis_stream,fieldnames=['z_mm','Ez_V_per_mm'])
        exported_axis_writer.writeheader()
        exported_axis_writer.writerows({'z_mm':z,'Ez_V_per_mm':exported_axis_case['field_v_per_mm']} for z in exported_axis_fixture['z_mm'])
    exported_axis_field=exported_axis_module.load_total_axis_field(exported_axis_csv)
    exported_axis_elapsed=exported_axis_module.integrate_axis_to_plane_us(exported_axis_field,**exported_axis_case['arguments'])
    assert abs(exported_axis_elapsed-exported_axis_fixture['expected_elapsed_us'])<=exported_axis_fixture['delta_us'],exported_axis_elapsed
for exported_axis_sign in (2,-2):
    try:
        exported_axis_module.integrate_axis_to_plane_us(exported_axis_field,z0_mm=0.0,vz0_mm_per_us=0.0,z_stop_mm=10.0,mass_to_charge_th=100.0,charge_sign=exported_axis_sign)
    except ValueError as exported_axis_error:
        assert 'charge_sign' in str(exported_axis_error)
    else:
        raise AssertionError('installed axis transport accepted charge magnitude as sign')
exported_axis_backup=exported_axis_path.with_suffix('.missing')
with temporarily_hide_selected(exported_axis_path, exported_axis_backup):
    exported_axis_missing=subprocess.run([sys.executable,'-I','-B','-c','from msplatform.analysis.axis_field_transport import integrate_axis_to_plane_us'],cwd=root,capture_output=True,timeout=30)
    assert exported_axis_missing.returncode!=0 and b'msplatform.analysis.axis_field_transport' in exported_axis_missing.stderr,exported_axis_missing.stderr
assert hashlib.sha256(exported_axis_path.read_bytes()).hexdigest()==exported_axis_fixture['module_sha256']
print('INSTALLED_EXPORTED_AXIS_TRANSPORT=PASS')
# EXPORTED_AXIS_TRANSPORT_INSTALLED_END

# MR_CAD_PARTS_INSTALLED_BEGIN
from msplatform.components.multi_reflection_tof import cad_parts as mr_cad_api
mr_cad_fixture=fixture['mr_cad_parts']
mr_cad_path=pathlib.Path(mr_cad_api.__file__).resolve()
assert mr_cad_path==pathlib.Path(sysconfig.get_path('purelib')).resolve()/'msplatform/components/multi_reflection_tof/cad_parts.py'
from msplatform.results import mr_cad_delivery as mr_cad_product
from msplatform.applications import cad_execution as cad_worker
from msplatform.applications import cad_engineering as cad_engineering_owner, cad_neutral_sources as cad_neutral_owner
cad_pure = pathlib.Path(sysconfig.get_path('purelib')).resolve()
assert installed_find_spec('msplatform.applications.mr_cad_delivery') is None
assert installed_find_spec('msplatform.applications.mr_cad_worker') is None
assert not (cad_pure/'msplatform/applications/resources/mr_cad_worker.ps1').exists()
assert not (cad_pure/'msplatform/workflows/resources/resolved_cad_export_action.ps1').exists()
assert not (cad_pure/'msplatform/adapters/solidworks/resources/mr_cad_worker.ps1').exists()
assert installed_find_spec('msplatform.adapters.solidworks.mr_cad_worker') is None
assert installed_find_spec('msplatform.compute.mr_cad_delivery') is None
mr_cad_cli = subprocess.run([sys.executable,'-I','-B','-m','msplatform','mr-cad-delivery','--help'],
                            cwd=root, capture_output=True, timeout=30)
assert mr_cad_cli.returncode == 2 and b'invalid choice' in mr_cad_cli.stderr, mr_cad_cli.stderr
mr_cad_old_cli = subprocess.run([sys.executable,'-I','-B','-m','msplatform.compute.mr_cad_delivery','--help'],
                                cwd=root, capture_output=True, timeout=30)
assert mr_cad_old_cli.returncode != 0 and b'No module named' in mr_cad_old_cli.stderr, mr_cad_old_cli.stderr
assert pathlib.Path(mr_cad_product.__file__).resolve() == cad_pure/'msplatform/results/mr_cad_delivery.py'
assert pathlib.Path(cad_worker.__file__).resolve() == cad_pure/'msplatform/applications/cad_execution.py'
assert 'from msplatform.applications.cad_execution import export_worker' in cad_worker.WORKER_CODE
assert pathlib.Path(cad_engineering_owner.__file__).resolve() == cad_pure/'msplatform/applications/cad_engineering.py'
assert pathlib.Path(cad_neutral_owner.__file__).resolve() == cad_pure/'msplatform/applications/cad_neutral_sources.py'
assert installed_find_spec('msplatform.exporters') is None
for old_cad_module in ('msplatform.applications.solidworks', 'msplatform.applications.solidworks_worker'):
    assert installed_find_spec(old_cad_module) is None, old_cad_module
assert mr_cad_path.stat().st_size==mr_cad_fixture['module_bytes']
assert hashlib.sha256(mr_cad_path.read_bytes()).hexdigest()==mr_cad_fixture['module_sha256']
mr_cad_inputs=copy.deepcopy((mr_cad_fixture['geometry'],mr_cad_fixture['authority']))
mr_cad_parts=mr_cad_api.compile_parts(*mr_cad_inputs)
assert mr_cad_inputs==(mr_cad_fixture['geometry'],mr_cad_fixture['authority'])
assert len(mr_cad_parts)==11
mr_cad_mirror=mr_cad_parts[0]
assert mr_cad_mirror['solids']==[dict(x=[-5,5],polygon_yz_mm=[[-10,10],[10,10],[10,12],[-10,12]])]
assert mr_cad_mirror['cuts']==[dict(x=[-1,1],polygon_yz_mm=[[-9,9],[9,9],[9,13],[-9,13]])]
assert mr_cad_mirror['voltage_v']==1
mr_cad_repeller=next(mr_cad_part for mr_cad_part in mr_cad_parts if mr_cad_part['name']=='oa_repeller')
assert mr_cad_repeller['solids']==[dict(x=[-2,2],polygon_yz_mm=[[-12,3],[-8,3],[-8,4],[-12,4]])]
assert mr_cad_repeller['voltage_v']==300
mr_cad_enclosure=next(mr_cad_part for mr_cad_part in mr_cad_parts if mr_cad_part['name']=='oa_enclosure')
assert len(mr_cad_enclosure['cuts'])==1 and mr_cad_enclosure['declared_redundant_cuts'][0]['reason']=='fully_contained_in_declared_cavity'
mr_cad_references=[mr_cad_part for mr_cad_part in mr_cad_parts if mr_cad_part['electrode_namespace']=='boundary']
assert len(mr_cad_references)==6
assert all(mr_cad_part['geometry_kind']=='reference_sheet' and any(mr_cad_part['solids'][0]['box_mm'][mr_cad_axis]==mr_cad_part['solids'][0]['box_mm'][mr_cad_axis+3] for mr_cad_axis in range(3)) for mr_cad_part in mr_cad_references)
for mr_cad_invalid in ('voltage','detector'):
    mr_cad_geometry,mr_cad_authority=copy.deepcopy(mr_cad_inputs)
    if mr_cad_invalid=='voltage':mr_cad_authority['analyzer_electrode_voltages_v'][0]=float('nan')
    else:mr_cad_authority['assembly']['detector']=dict(id=25,box=[0]*6)
    try:mr_cad_api.compile_parts(mr_cad_geometry,mr_cad_authority)
    except ValueError:pass
    else:raise AssertionError('installed MR CAD planner accepted invalid '+mr_cad_invalid)
mr_cad_missing_path=mr_cad_path.with_suffix('.missing')
with temporarily_hide_selected(mr_cad_path, mr_cad_missing_path):
    mr_cad_missing=subprocess.run([sys.executable,'-I','-B','-c','import msplatform.components.multi_reflection_tof.cad_parts'],cwd=root,capture_output=True,timeout=30)
    assert mr_cad_missing.returncode!=0 and b'msplatform.components.multi_reflection_tof.cad_parts' in mr_cad_missing.stderr,mr_cad_missing.stderr
assert hashlib.sha256(mr_cad_path.read_bytes()).hexdigest()==mr_cad_fixture['module_sha256']
print('INSTALLED_MR_CAD_PARTS=PASS')
# MR_CAD_PARTS_INSTALLED_END

# Reuse the repository's manifest-bound comparison fixture as plain data.
# All identities/records below are newly bound to consumer-owned small files.
comparison = fixture['comparison']
def comparison_mother_records(records):
    decoded = {}
    for key, row in records.items():
        if (not isinstance(key,str) or not key.isascii() or not key.isdecimal()
                or str(int(key)) != key or int(key) <= 0
                or type(row['particle_id']) is not int or row['particle_id'] != int(key)
                or int(key) in decoded):
            raise ValueError('installed fixture mother ID must be a canonical decimal key matching its original row')
        decoded[int(key)] = row
    return decoded
comparison_root = root/('comparison_fixture_' + sys.argv[2])
comparison_root.mkdir()
def comparison_write(name, value):
    path = comparison_root/name
    path.write_text(json.dumps(value),encoding='utf-8')
    return file_record(path)
comparison_write('clock_authority.json',comparison['authority'])
(comparison_root/'instrument_epoch_v1.json').write_bytes(bytes.fromhex(comparison['epoch_hex']))
clock_records = dict(clock_authority=file_record(comparison_root/'clock_authority.json'),
    instrument_epoch=file_record(comparison_root/'instrument_epoch_v1.json'))
from msplatform.contracts.clock import ClockIdentity
from inspect import signature as installed_signature
assert installed_find_spec('msplatform.assembly.handoff') is None
assert installed_find_spec('msplatform.contracts.particle_mother') is not None
assert installed_find_spec('msplatform.particle_release.birth_admission') is not None
assert 'source_reference' not in installed_signature(simion_api.trace_particles).parameters
assert installed_find_spec('msplatform.assembly.ip_mr_handoff') is None
assert installed_find_spec('msplatform.adapters.simion.native_source_guard') is None
assert installed_find_spec('msplatform.applications.simion_source_admission') is not None
clock = ClockIdentity(comparison['authority']['clock_epoch_id'],comparison['authority']['authority']['sha256'])
provenance = copy.deepcopy(comparison['historical_provenance'])
mother_records = comparison_mother_records(comparison['mother_records'])
assert provenance['mother_records'] == list(mother_records.values())
provenance['clock_records'] = clock_records
data = dict(clock_records)
data['source_provenance'] = comparison_write('source_provenance.json',provenance)
data['canonical_source_states'] = comparison_write('canonical_source_states.json',comparison['states'])
field_manifest = comparison_write('field_manifest.json',{'role':'software_field_identity_fixture'})
field_reference = dict(manifest=field_manifest,product_id='fields')
data['field_reference'] = comparison_write('field_reference.json',field_reference)
collection = comparison['collection']
collection['source_provenance_record'] = data['source_provenance']
collection['field_reference'] = field_reference
collection.pop('original_mother',None)  # Only the sealed author provenance carries the mother in current results.
collection['schema_version'] = 2
for event in collection['canonical_events']: event.update(x_mm=1.,y_mm=2.,z_mm=3.)
data['collection'] = comparison_write('collection.json',collection)
comparison_manifest = dict(schema_version=2,role='simulation_run_manifest',status='failed',inputs={},
    outputs=list(data.values()),products={'trajectory':dict(schema_version=1,kind='trajectory_result',status='complete',
        metadata=dict(backend='simion',clock=dict(clock_epoch_id=clock.clock_epoch_id,authority_sha256=clock.authority_sha256),
                      model_identity_sha256='B'*64),data=data)})
comparison_run = comparison_root/'publication';comparison_run.mkdir()
publish_terminal_state(comparison_run,{'status':'failed'},comparison_manifest)
comparison_ref = dict(manifest=file_record(comparison_run/'run_manifest.json'),product_id='trajectory')
comparison_v2_run = comparison_root/'current-publication';comparison_v2_run.mkdir()
comparison_v2_manifest = copy.deepcopy(comparison_manifest)
comparison_v2 = comparison_v2_manifest['products']['trajectory']
comparison_v2['schema_version'] = 2
comparison_v2['metadata']['particle_tracer'] = comparison_v2['metadata'].pop('backend')
from msplatform.io.component_particle_state_table import FORMAT as comparison_state_format, write_component_particle_states
comparison_v2['metadata']['canonical_source_states_format'] = comparison_state_format
comparison_typed_state_path = comparison_root/'canonical_source_states.parquet'
write_component_particle_states(comparison_typed_state_path, comparison['states'])
comparison_typed_state = file_record(comparison_typed_state_path)
comparison_old_state = comparison_v2['data']['canonical_source_states']
comparison_v2['data']['canonical_source_states'] = comparison_typed_state
comparison_v2_manifest['outputs'] = [
    comparison_typed_state if record == comparison_old_state else record for record in comparison_v2_manifest['outputs']
]

publish_terminal_state(comparison_v2_run,{'status':'failed'},comparison_v2_manifest)
comparison_v2_ref = dict(manifest=file_record(comparison_v2_run/'run_manifest.json'),product_id='trajectory')
with patch('subprocess.Popen',side_effect=AssertionError('comparison launched tool')), \
     patch.object(pathlib.Path,'mkdir',side_effect=AssertionError('comparison created workspace')), \
     patch.object(pathlib.Path,'write_text',side_effect=AssertionError('comparison wrote data')):
    from importlib.util import find_spec
    from msplatform.compute.api import calculate as installed_compute
    from msplatform.compute.trajectory_analysis import TrajectoryAnalysisRequest, TrajectoryComparisonRequest
    from msplatform.results.trajectory_product import read_trajectory_product
    assert installed_find_spec('msplatform.backends.simion.trajectory_analysis') is None
    assert installed_find_spec('msplatform.backends.simion.trajectory_comparison') is None
    installed_trajectory_v1 = read_trajectory_product(comparison_ref)
    installed_trajectory_v2 = read_trajectory_product(comparison_v2_ref)
    assert installed_trajectory_v1.product_schema_version == 1 and installed_trajectory_v2.product_schema_version == 2
    assert installed_trajectory_v1.metadata['backend'] == installed_trajectory_v2.metadata['particle_tracer'] == 'simion'
    assert 'backend' not in installed_trajectory_v2.metadata and 'particle_tracer' not in installed_trajectory_v1.metadata
    described = installed_compute(TrajectoryComparisonRequest(installed_trajectory_v1,
        installed_trajectory_v2, selection=comparison['selection'],
        method=dict(schema_version=1,kind='event_time_position')))
    analyzed = installed_compute(TrajectoryAnalysisRequest(comparison_v2_ref, selection=comparison['selection'],
        method=dict(schema_version=1,kind='time_peak',settings=None,
            time_reference=dict(clock_epoch_id=clock.clock_epoch_id,authority_sha256=clock.authority_sha256,
                                instrument_time_us=20.))))
assert analyzed['status']=='analysis_completed' and analyzed['selected_particle_ids']==[7,99,123]
assert described['status']=='comparison_completed' and described['matched_particle_ids']==[7,99,123]
assert described['coverage']['left']['denominator_count']==4
assert all(pair['right_minus_left']['instrument_time_us']==0. and
           pair['right_minus_left']['position_components_mm']==[0.,0.,0.] for pair in described['pairs'])
assert described['scientific_qualification']=='not_granted' and 'velocity' in described['unavailable_quantities']
print('INSTALLED_PUBLIC_COMPARISON=PASS')
from msplatform.analysis import rf_transport_metrics as installed_rf_metrics
from msplatform.results import rf_transport as installed_rf_transport
assert callable(installed_rf_metrics.main) and callable(installed_rf_transport.read_rf_transport_rows)
assert installed_find_spec('msplatform.compute.rf_transport_metrics') is None
assert installed_find_spec('msplatform.backends.comsol.rf_transport_metrics') is None
import msplatform.examples
example_path = pathlib.Path(msplatform.examples.__file__).with_name('rf_split_oatof_native_small_v1.json')
# RF_FINITE_EXTRACTION_INSTALLED_BEGIN
from msplatform.components.rf_multipole import finite_extraction as rf_extraction_module
rf_extraction_fixture=fixture['rf_finite_extraction']
rf_extraction_path=pathlib.Path(rf_extraction_module.__file__).resolve()
assert rf_extraction_path.is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve())
assert rf_extraction_path.stat().st_size==rf_extraction_fixture['module_bytes']
assert hashlib.sha256(rf_extraction_path.read_bytes()).hexdigest()==rf_extraction_fixture['module_sha256']
rf_extraction_arguments=copy.deepcopy(rf_extraction_fixture['arguments'])
assert rf_extraction_module.project_finite_extraction_science(*rf_extraction_arguments)==rf_extraction_fixture['expected']
assert rf_extraction_arguments==rf_extraction_fixture['arguments']
rf_extraction_arguments[2]['parent_resolved_design_sha256']='OTHER'
try:
    rf_extraction_module.project_finite_extraction_science(*rf_extraction_arguments)
except ValueError as rf_extraction_error:
    assert 'not bound to resolved design' in str(rf_extraction_error)
else:
    raise AssertionError('installed RF extraction accepted changed source authority')
rf_extraction_backup=rf_extraction_path.with_suffix('.missing')
with temporarily_hide_selected(rf_extraction_path, rf_extraction_backup):
    rf_extraction_missing=subprocess.run([sys.executable,'-I','-B','-c',
        'from msplatform.components.rf_multipole.finite_extraction import project_finite_extraction_science'],
        cwd=root,capture_output=True,timeout=30)
    assert rf_extraction_missing.returncode!=0 and b'msplatform.components.rf_multipole.finite_extraction' in rf_extraction_missing.stderr, rf_extraction_missing.stderr
assert hashlib.sha256(rf_extraction_path.read_bytes()).hexdigest()==rf_extraction_fixture['module_sha256']
print('INSTALLED_RF_FINITE_EXTRACTION=PASS')
# RF_FINITE_EXTRACTION_INSTALLED_END

# Exercise current public native Recipes and their direct backend owners.
from msplatform.inputs.tracing_author import read_trace_author as sfi_load_recipe
from msplatform.particle_release.realization import realize_particle_release as sfi_realizations
from msplatform.applications.native_tracing import preflight_native as sfi_preflight, compile_simion_model as sfi_compile_model
from msplatform.adapters.simion.prepared_model import model_geometry as sfi_model_geometry
from msplatform.adapters.simion import native_plans as sfi_native_plans
from msplatform.adapters.simion.native_plans import plan_solve_fields as sfi_plan_fields
workflow_modes = []
# Retired handoff producer is absent; public original-birth tracing is covered below.
assert installed_missing_module('msplatform.workflows.multipole_ip.prepare')
assert rf_observation_application.event_table.PARTICLE_STATE_COLUMNS[0] == 'particle_id'

gas_reader_code = """
import sys,json,pathlib,sysconfig
class OfflineReader:
 def find_spec(self,name,path=None,target=None):
  if any(name==p or name.startswith(p+'.') for p in ('msplatform.components','msplatform.backends','msplatform.execution')):
   raise AssertionError('OFFLINE_GAS_READER_REVERSE_IMPORT:'+name)
sys.meta_path.insert(0,OfflineReader())
from msplatform.results.gas_field import read_gas_field
import msplatform.contracts.gas_field as contract
assert pathlib.Path(contract.__file__).resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')))
opened_field=read_gas_field(json.loads(sys.argv[1]))
field=opened_field.artifact
assert field.kind=='gas_field' and 'model' not in field.data_locations
print('INSTALLED_OFFLINE_GAS_READER=PASS')
"""
import subprocess
gas_reference = json.dumps(fixture['gas_field_reference'])
gas_read = subprocess.run([sys.executable, '-I', '-c', gas_reader_code, gas_reference],
                          cwd=root, capture_output=True, timeout=30)
assert gas_read.returncode == 0 and b'INSTALLED_OFFLINE_GAS_READER=PASS' in gas_read.stdout, gas_read.stderr
gas_contract_path = pathlib.Path(sysconfig.get_path('purelib'))/'msplatform/contracts/gas_field.py'
gas_contract_backup = gas_contract_path.with_suffix('.absent')
with temporarily_hide_selected(gas_contract_path, gas_contract_backup):
    missing_gas = subprocess.run([sys.executable, '-I', '-c', gas_reader_code, gas_reference],
                                cwd=root, capture_output=True, timeout=30)
    assert missing_gas.returncode != 0 and b'gas_field' in missing_gas.stderr, missing_gas.stderr

gas_policy_code = """
import sys,json,pathlib,sysconfig,os
blocked = [pathlib.Path(value).resolve() for value in json.loads(sys.argv[2])]
def deny_source(event,args):
 if event=='open' and args and isinstance(args[0],(str,bytes)):
  path=pathlib.Path(os.fsdecode(args[0])).resolve()
  if any(path.is_relative_to(root) for root in blocked):
   raise AssertionError('GAS_POLICY_AUTHOR_READ:'+str(path))
sys.addaudithook(deny_source)
from msplatform.results.gas_field import read_gas_field
from msplatform.components.dual_cone_tandem_quadrupole import gas_field_validation
opened=read_gas_field(json.loads(sys.argv[1]))
summary=gas_field_validation.validate_gas_field_data(opened.data)
assert summary['status']=='PASS'
assert all(pathlib.Path(module.__file__).resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')))
           for name,module in sys.modules.items() if (name=='msplatform' or name.startswith('msplatform.')) and getattr(module,'__file__',None))
print('INSTALLED_PROJECT_GAS_POLICY=PASS')
"""
gas_blocked_roots = json.dumps([str(path) for path in blocked_source_roots])
gas_policy = subprocess.run([sys.executable, '-I', '-c', gas_policy_code, gas_reference, gas_blocked_roots],
                            cwd=root, capture_output=True, timeout=30)
assert gas_policy.returncode == 0 and b'INSTALLED_PROJECT_GAS_POLICY=PASS' in gas_policy.stdout, gas_policy.stderr
gas_policy_path = pathlib.Path(sysconfig.get_path('purelib'))/'msplatform/components/dual_cone_tandem_quadrupole/gas_field_validation.py'
gas_policy_backup = gas_policy_path.with_suffix('.absent')
with temporarily_hide_selected(gas_policy_path, gas_policy_backup):
    missing_policy = subprocess.run([sys.executable, '-I', '-c', gas_policy_code, gas_reference, gas_blocked_roots],
                                    cwd=root, capture_output=True, timeout=30)
    assert missing_policy.returncode != 0 and b'gas_field_validation' in missing_policy.stderr, missing_policy.stderr

from msplatform.applications import joint_analysis as admission_module
from msplatform.storage.store import ArtifactStore as AdmissionStore
import msplatform.contracts.trajectory_recording as recording_module
assert pathlib.Path(admission_module.__file__).resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')))
assert pathlib.Path(recording_module.__file__).resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')))
from unittest.mock import patch as admission_patch
from msplatform.execution.context import ExecutionContext as AdmissionContext
from msplatform.execution.resources import resource_path as admission_resource
from msplatform.execution.capacity_policy import load_capacity_policy as admission_capacity_policy
admission_root = root / ('historical-analysis-store-' + sys.argv[2])
admission_policy = admission_root / 'capacity.json'
admission_root.mkdir()
admission_policy.write_text(json.dumps(dict(admission_capacity_policy(), target_gib=1, minimum_free_gib=0)), encoding='utf-8')
admission_context = AdmissionContext(workspace=admission_root / 'study with spaces',
    python_executable=pathlib.Path(sys.executable), powershell_executable=pathlib.Path(fixture['native_path_powershell']),
    tools={}, host_state_path=admission_root / 'host_resources.sqlite3',
    policy_path=admission_resource('host_resource_policy.json'), execution_root=admission_root / 'aliases',
    capacity_policy_path=admission_policy)
admission_context.workspace.mkdir()
admission_store = AdmissionStore(admission_root / 'store')
def admission_inert_analysis(preparation, log, output, **kwargs):
    output.mkdir(parents=True)
    receipt = dict(schema_version=1, role='installed_analysis_probe', status='complete_recorded_diagnostics',
                   counts=dict(mother_source=100), outputs=[])
    (output / 'diagnostics_receipt.json').write_text(json.dumps(receipt), encoding='utf-8')
    return receipt
for admission_case in fixture['prepared_joint_admission']:
    source = pathlib.Path(admission_case['source'])
    author_contract = pathlib.Path(admission_case['contract'])
    original = {path: path.read_bytes() for path in source.rglob('*') if path.is_file()}
    arguments = dict(source_manifest=source / 'run_manifest.json', ancestor_manifests=(),
        analysis_contract=author_contract, artifact_store=admission_store, committed_new_bytes=100000000,
        run_id='20261128_120000__analysis__python__' + admission_case['scenario'].replace('_', '-') + '-' + sys.argv[2],
        retention=dict(policy_version=1, **{'class':'compact'}, reason=None))
    if admission_case['scenario'] in ('success', 'failed_analysis'):
        with admission_patch.object(admission_module, 'analyze_recorded_joint_flight',
                                    side_effect=admission_inert_analysis) as actual_analysis:
            admitted = admission_module.publish_joint_analysis(admission_context, **arguments)
        assert admitted['diagnostics']['counts']['mother_source'] == 100
        frozen = admitted['manifest']['path']
        manifest = json.loads(pathlib.Path(frozen).read_text(encoding='utf-8-sig'))
        frozen_contract = manifest['inputs']['analysis_contract']
        assert pathlib.Path(frozen_contract['path']).read_bytes() == author_contract.read_bytes()
        assert actual_analysis.call_args.kwargs['analysis_contract'] != author_contract
    else:
        try:
            admission_module.publish_joint_analysis(admission_context, **arguments)
        except ValueError as error:
            assert admission_case['error'] in str(error)
        else:
            raise AssertionError('invalid sealed source was admitted')
    assert all(path.read_bytes() == value for path,value in original.items())
recording_path = pathlib.Path(recording_module.__file__)
recording_backup = recording_path.with_suffix('.absent')
with temporarily_hide_selected(recording_path, recording_backup):
    missing_recording = subprocess.run([sys.executable, '-I', '-m', 'msplatform.contracts.trajectory_recording',
        '--contract', str(author_contract)], cwd=root, capture_output=True, timeout=30)
    assert missing_recording.returncode != 0 and b'trajectory_recording' in missing_recording.stderr

rf_continuation_probe = runpy.run_path(str(root / 'installed_rf_continuation_probe.py'))
rf_continuation_probe['run'](root, sys.argv[2], section_timing, blocked_source_roots, installed_find_spec, fixture['rf_ip_inert_fixtures'][int(sys.argv[2])]['context'])

rf_ip_probe = runpy.run_path(str(root / 'rf_ip_installed_probe.py'))
rf_ip_leaf = runpy.run_path(str(root / 'rf_ip_inert_leaf.py'))
with section_timing('rf_ip_continuous_owner', sys.argv[2]):
    rf_ip_probe['run'](fixture['rf_ip_inert_fixtures'][int(sys.argv[2])], rf_ip_leaf['inert_native_leaf'])
ip_mr_probe=runpy.run_path(str(root/'installed_ip_mr_tracing_probe.py'))
with section_timing('ip_mr_sampled_public_planning',sys.argv[2]):
    ip_mr_probe['run'](dict(fixture['ip_mr_installed_fixture'],arm=sys.argv[2]))
# Exercise the installed offline owner twice using the same published raw carrier.
with section_timing('offline_scalar_support',sys.argv[2]):
    from msplatform.adapters.comsol import assembly_field_export as offline_export
    from msplatform.adapters.simion import scalar_fill as offline_fill
    from msplatform.execution.context import ExecutionContext as OfflineContext
    from msplatform.execution.resources import resource_path as offline_resource
    from msplatform.execution.run_session import RunSession as OfflineSession
    from msplatform.results.artifacts import open_artifact as offline_open
    from msplatform.storage import ArtifactStore as OfflineStore
    from unittest.mock import patch as offline_patch
    for offline_module in (offline_export,offline_fill):
        assert pathlib.Path(offline_module.__file__).resolve().is_relative_to(pathlib.Path(sysconfig.get_paths()['purelib']).resolve())
    entry=fixture['ip_mr_installed_fixture']; settings=entry['context']
    no_mph=[True]
    def reject_mph(event,args):
        if no_mph[0] and event=='open' and args and isinstance(args[0],(str,bytes)):
            if pathlib.Path(os.fsdecode(args[0])).suffix.lower()=='.mph':
                frame=sys._getframe(1)
                while frame is not None:
                    reader=(frame.f_globals.get('__name__'),frame.f_code.co_name)
                    if reader in {('msplatform.storage.store','_records'),('msplatform.io.file_identity','file_sha256')}:
                        return
                    frame=frame.f_back
                raise AssertionError('offline derivation opened an MPH outside immutable-source hashing')
    sys.addaudithook(reject_mph)
    source=offline_open(entry['raw_scalar_reference'],expected_kind='scalar_field_samples')
    raw_names=('field_v','field_valid')
    raw_before={name:hashlib.sha256(source.data_path(name).read_bytes()).hexdigest() for name in raw_names}
    offline_context=OfflineContext(workspace=pathlib.Path(settings['workspace'])/('offline-scalar-'+sys.argv[2]),
        python_executable=pathlib.Path(sys.executable),powershell_executable=pathlib.Path(settings['powershell_executable']),
        tools={},host_state_path=pathlib.Path(settings['host_state_path']),
        policy_path=offline_resource('host_resource_policy.json'),
        capacity_policy_path=pathlib.Path(settings['capacity_policy_path']),
        stage_policy_path=pathlib.Path(entry['offline_stage_policy_path']))
    offline_store=OfflineStore(pathlib.Path(entry['artifact_root']))
    try:
        with offline_patch.object(OfflineSession,'run_process',side_effect=AssertionError('native process forbidden')):
            first=offline_export.derive_world_scalar_support(entry['raw_scalar_reference'],context=offline_context,classifier_factory=__import__('msplatform.assembly.scalar_interiors',fromlist=['InvalidNodeClassifier']).InvalidNodeClassifier,publish_prepared_support=True,artifact_store=offline_store)
            second=offline_export.derive_world_scalar_support(entry['raw_scalar_reference'],context=offline_context,classifier_factory=__import__('msplatform.assembly.scalar_interiors',fromlist=['InvalidNodeClassifier']).InvalidNodeClassifier,prepared_support=first.reference,artifact_store=offline_store)
        first=offline_open(first.reference,expected_kind='scalar_field_samples')
        second=offline_open(second.reference,expected_kind='scalar_field_samples')
        assert first.data_path('prepared_support_labels').is_file()
        first_support=json.loads(first.data_path('conductor_support').read_text(encoding='utf8'))
        second_support=json.loads(second.data_path('conductor_support').read_text(encoding='utf8'))
        assert first_support['prepared_identity']
        # The shared carrier fixture is all-valid; this checks delivery, not fill mathematics.
        raw_report=json.loads(source.data_path('report').read_text(encoding='utf8'))
        assert raw_report['fem_valid']==27 and raw_report['invalid_count']==0
        assert first_support['result']['filled_conductor_count']==0
        assert second_support['result']['prepared_support_manifest']['sha256']==first.reference['manifest']['sha256']
        for name in ('field_v','field_valid'):
            assert first.data_path(name).read_bytes()==second.data_path(name).read_bytes()
            assert second.data_records['sampled_'+name]['sha256']==source.data_records[name]['sha256']
            assert hashlib.sha256(source.data_path(name).read_bytes()).hexdigest()==raw_before[name]
        for artifact in (first,second):
            assert artifact.metadata['original_samples_reference']==source.reference
            report=json.loads(artifact.data_path('derivation_report').read_text(encoding='utf8'))
            assert report['source_samples']==source.reference
            assert report['native_operations']==0 and report['compute_calls']==0
    finally:
        no_mph[0]=False
    print('INSTALLED_OFFLINE_SCALAR_SUPPORT=PASS labels=reused native=0 qualification=none',flush=True)
generic_probe=runpy.run_path(str(root/'installed_generic_geometry_probe.py'))
with section_timing('registered_generic_geometry',sys.argv[2]):
    generic_probe['run'](root, fixture['scalar_adapter']['executable'])
    generic_probe['run_neutral_ip'](root, fixture['scalar_adapter']['executable'])

for case in fixture['single_reflection_workflow']:
    prepared_run = root / ('installed-sfi-' + case['kind'] + '-' + sys.argv[2])
    inputs = prepared_run/'inputs'
    inputs.mkdir(parents=True)
    loaded = sfi_load_recipe(case['author'])
    recipe = loaded.to_dict()
    assert recipe['schema_version'] == case['version'] == 4
    capability = sfi_preflight(recipe)
    assert capability['implemented'] is True and capability['native_verified'] is False
    frozen = prepared_run/'frozen'
    frozen.mkdir()
    for name, snapshot in recipe['resource_snapshots'].items():
        (frozen/name).write_bytes(base64.b64decode(snapshot['bytes_base64'], validate=True))
    packets = sfi_realizations(recipe['resolved_release'], resource_root=frozen)
    assert len(packets) == 1
    packet = packets[0].to_dict() if hasattr(packets[0], 'to_dict') else packets[0]
    assert len(packet['rows']) == case['particle_count']
    assert [row['particle_id'] for row in packet['rows']] == case['particle_ids']
    assert {name:packet[name] for name in case['provenance']} == case['provenance']
    model = sfi_compile_model(recipe)
    assert model.document['model_identity_sha256'] == case['model_identity_sha256']
    compiled = sfi_model_geometry(model)
    field_numerics = copy.deepcopy(recipe['numerics']['fields'])
    field_numerics.pop('downstream_convergence_v')
    sfi_field_facts = admit_split_field_facts(model, rf_reference_voltage_v=field_numerics.get('rf_reference_voltage_v'))
    native_field_plan = sfi_plan_fields(model, numerics=field_numerics, field_facts=sfi_field_facts)
    field_design = native_field_plan['field_design']
    for domain in field_design['domains']:
        domain['gem_sha256'] = domain['gem_sha256'].upper()
    (inputs/'frontend_field_design.json').write_text(json.dumps(field_design), encoding='utf-8')
    (inputs/'frontend_geometry.json').write_text(json.dumps(compiled.frontend_geometry), encoding='utf-8')
    for name, text in compiled.frontend_gems.items():
        filename = 'frontend' if name == 'parent' else 'frontend_entrance_refinement'
        (inputs/(filename+'.gem')).write_text(text, encoding='utf-8', newline='\n')
    for name, provider in model.document['components_resolved'].items():
        provider_path = inputs/'components'/name/'resolved_design.json'
        provider_path.parent.mkdir(parents=True)
        provider_path.write_text(json.dumps(provider), encoding='utf-8')
    assert {path.name:hashlib.sha256(path.read_bytes()).hexdigest()
            for path in inputs.glob('*.gem')} == case['gem_sha256']
    assert pathlib.Path(sfi_native_plans.__file__).resolve().is_relative_to(pathlib.Path(sysconfig.get_paths()['purelib']).resolve())
    assert field_design['domains'] and native_field_plan['ordered_members']
    assert all(member['domain_id'] and member['member_id'] for member in native_field_plan['ordered_members'])
    assert not (prepared_run/'simion').exists()
    workflow_modes.append(case['kind'])
assert workflow_modes == ['release_spec','recorded_birth']
producer_path=pathlib.Path(sfi_native_plans.__file__)
producer_backup=producer_path.with_suffix('.absent')
with temporarily_hide_selected(producer_path, producer_backup):
    missing_producer=subprocess.run([sys.executable,'-I','-c',
        'from msplatform.adapters.simion import native_plans'],
        cwd=root,capture_output=True,timeout=30)
    assert missing_producer.returncode!=0 and b'native_plans' in missing_producer.stderr

# Read an exact historical native-log fixture through the installed collector.
collection_case = fixture['single_reflection_historical_collection']
from msplatform.applications.simion_tracing_execution import collect_tracing_logs
collection_source_rows = {int(pid):row for pid,row in collection_case['source_rows'].items()}
actual_collection = collect_tracing_logs([pathlib.Path(collection_case['log'])],
    source_rows=collection_source_rows, source_provenance=collection_case['source_provenance'],
    flight=collection_case['flight'], batches=collection_case['batches'])
assert actual_collection == collection_case['expected']
collection_output = root/('installed-collection-'+sys.argv[2]+'.json')
collection_output.write_text(json.dumps(actual_collection, allow_nan=False, sort_keys=True), encoding='utf-8')
assert hashlib.sha256(collection_output.read_bytes()).hexdigest() == collection_case['collection_sha256']
assert json.loads(collection_output.read_text(encoding='utf-8')) == collection_case['expected']
assert actual_collection['native_complete'] is True and len(actual_collection['native_terminals']) == 100
assert actual_collection['census']['peak_or_bootstrap_computed'] is False
assert 'formal_gate_passed' not in actual_collection['census']
incomplete_log = root/('installed-collection-incomplete-'+sys.argv[2]+'.log')
incomplete_log.write_text(pathlib.Path(collection_case['log']).read_text(encoding='utf-8').replace(
    'status,Fly completed. 100 splats', 'status,Fly incomplete'), encoding='utf-8')
try:
    collect_tracing_logs([incomplete_log], source_rows=collection_source_rows,
        source_provenance=collection_case['source_provenance'], flight=collection_case['flight'],
        batches=collection_case['batches'])
except ValueError as error:
    assert 'completion sentinel' in str(error)
else:
    raise AssertionError('installed collector accepted missing native completion')

# Current runs use the v2 tracing index; legacy v1 is only an exact historical read.
from msplatform.applications.tracing_recovery import inspect_tracing_recovery, prepare_tracing_recovery
from msplatform.results.simion_tracing_units import select_tracing_recovery_records
from msplatform.execution import partitioning as batch_partition
continuation_case=fixture['single_reflection_continuation'][int(sys.argv[2])]
inspected=inspect_tracing_recovery(continuation_case['plan'],continuation_case['reference'])
assert pathlib.Path(inspected['index_path']).name == 'tracing_units.json'
assert inspected['index']['schema_version'] == 2 and inspected['index']['role'] == 'simion_tracing_units'
assert inspected['reused_unit_keys'] == ['unit_0001','unit_0002']
_, continuation=prepare_tracing_recovery(continuation_case['plan'],continuation_case['reference'],
    output_dir=root/('installed-recovery-'+sys.argv[2]))
assert continuation['reusable_unit_count'] == 2 and continuation['replay_unit_count'] == 0
assert [row['action'] for row in continuation['units']] == ['reuse','reuse']
assert len(continuation['predecessor']['manifest_sha256']) == 64
changed_plan=copy.deepcopy(continuation_case['plan'])
changed_plan['numerics']['maximum_step_us'] *= 2
try:
    inspect_tracing_recovery(changed_plan,continuation_case['reference'])
except ValueError as error:
    assert 'applicability' in str(error)
else:
    raise AssertionError('installed current tracing recovery accepted changed scientific inputs')
tampered=pathlib.Path(inspected['index']['units'][0]['stdout_record']['path'])
original=tampered.read_bytes()
try:
    tampered.write_bytes(original+b'tamper')
    try:
        inspect_tracing_recovery(continuation_case['plan'],continuation_case['reference'])
    except (ValueError,AssertionError):
        pass
    else:
        raise AssertionError('installed current tracing recovery accepted tampered native evidence')
finally:
    tampered.write_bytes(original)
historical_records=select_tracing_recovery_records(dict(outputs=continuation_case['historical_records'][:1]))
assert historical_records == continuation_case['historical_records']
historical_index=pathlib.Path(continuation_case['historical_index'])
historical_original=historical_index.read_text(encoding='utf-8')
for version,role in ((2,'simion_tracking_units'),(1,'simion_tracing_units')):
    historical_index.write_text(historical_original.replace('"schema_version": 1',f'"schema_version": {version}').replace(
        '"role": "simion_tracking_units"',f'"role": "{role}"'),encoding='utf-8')
    try:
        select_tracing_recovery_records(dict(outputs=continuation_case['historical_records'][:1]))
    except ValueError as error:
        assert 'exact SIMION' in str(error)
    else:
        raise AssertionError('installed legacy tracing reader accepted a mismatched v1 filename, role or schema')
historical_index.write_text(historical_original,encoding='utf-8')
batching_output=root/('installed-batch-plan-'+sys.argv[2]+'.json')
batched=subprocess.run([sys.executable,'-I','-m','msplatform.execution.partitioning','--particle-count','100','--batch-count','3','--output',str(batching_output)],cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30)
assert batched.returncode == 0,batched.stdout+batched.stderr
assert json.loads(batching_output.read_text(encoding='utf-8')) == batch_partition.plan_single_wave_batches(100,3)
batch_first=root/('installed-native-batch-first-'+sys.argv[2]+'.csv')
batch_second=root/('installed-native-batch-second-'+sys.argv[2]+'.csv')
batch_first.write_text('particle_id,event\n2,source\n2,terminal\n',encoding='utf-8')
batch_second.write_text('particle_id,event\n1,terminal\n',encoding='utf-8')
batch_csv_output=root/('installed-native-batch-merged-'+sys.argv[2]+'.csv')
merge_batch=subprocess.run([sys.executable,'-I','-m','msplatform.adapters.simion.particle_batch_io',
    '--merge-rebase-csv','--batch-csv',str(batch_first),'0','--batch-csv',str(batch_second),'2','--output',str(batch_csv_output)],
    cwd=root,capture_output=True,encoding='utf-8',timeout=30)
assert merge_batch.returncode==0,merge_batch.stdout+merge_batch.stderr
assert batch_csv_output.read_text(encoding='utf-8').splitlines()==[
    'particle_id,event','2,source','2,terminal','3,terminal']
retired_batch=subprocess.run([sys.executable,'-I','-m','msplatform.backends.simion.particle_batching','--help'],
    cwd=root,capture_output=True,encoding='utf-8',timeout=30)
assert retired_batch.returncode!=0, 'retired native batch module still starts'

# Run the complete recorded MR analyzer through its installed CLI, with real
# sealed test metadata and actual source/clock/batch records, without PA payloads.
mr_child = """import sys,json,pathlib,runpy,importlib.util,sysconfig
# Initialize third-party platform probing before the scientific no-process boundary.
import platform
platform.uname()
blocked=[pathlib.Path(value).resolve() for value in json.loads(sys.argv.pop(1))]
def offline_only(event,args):
    if event=='subprocess.Popen':raise AssertionError('offline analyzer spawned a process')
    if event=='open' and isinstance(args[0],(str,bytes)):
        target=pathlib.Path(args[0]).resolve()
        if any(target.is_relative_to(path) for path in blocked):raise AssertionError('author source read: '+str(target))
sys.addaudithook(offline_only)
assert not (pathlib.Path(sysconfig.get_path('purelib'))/'msplatform/workflows/historical_joint_analysis.py').exists()
spec=importlib.util.find_spec('msplatform.applications.mr_recorded_analysis')
assert pathlib.Path(spec.origin).resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve())
sys.argv=['diagnostics',*sys.argv[1:]]
try:runpy.run_module('msplatform.applications.mr_recorded_analysis',run_name='__main__')
except SystemExit as error:
    if error.code not in (0,None):raise
assert all(pathlib.Path(module.__file__).resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve())
    for name,module in sys.modules.items() if name.startswith('msplatform.') and getattr(module,'__file__',None))
print('INSTALLED_MR_ANALYSIS=PASS')
"""
old_mr_analysis = subprocess.run(
    [sys.executable,'-I','-m','msplatform.workflows.historical_joint_analysis','--help'],
    cwd=root,capture_output=True,timeout=30)
assert old_mr_analysis.returncode!=0 and b'msplatform.workflows.historical_joint_analysis' in old_mr_analysis.stderr
for case in fixture['recorded_joint_diagnostics']:
    output = root / ('installed-mr-' + case['kind'] + '-' + sys.argv[2])
    arguments = [sys.executable,'-I','-c',mr_child,json.dumps([str(value) for value in blocked_source_roots]),
        '--preparation',case['preparation'],'--log',case['log']]
    if case['kind']=='legacy_log':
        arguments.append('--historical-log-read-only')
    arguments.extend(['--output',str(output)])
    completed = subprocess.run(arguments,cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=60)
    if case['kind']=='declared_csv':
        # The public batch merge publishes rebased evidence, not measured evidence.
        assert completed.returncode!=0 and 'Measured merge receipt differs' in completed.stderr, completed.stdout+completed.stderr
        assert not output.exists()
        assert all(hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()==digest for path,digest in case['input_sha256'].items())
        continue
    assert completed.returncode==0 and 'INSTALLED_MR_ANALYSIS=PASS' in completed.stdout, completed.stdout+completed.stderr
    result=json.loads((output/'diagnostics_receipt.json').read_text(encoding='utf-8'))
    assert result['counts']['mother_source']==3 and result['counts']['detected']==1
    assert result['counts']['downstream_loss']==1 and result['counts']['upstream_not_transferred']==1
    assert result['prism_statistics']['p2_fixed_plane']['outside_aperture_ids']==[7]
    assert result['prism_statistics']['p2_fixed_plane']['missing_mother_particle_ids']==[9]
    birth_projection=result['birth_clock_projection']
    assert birth_projection['projected_particle_ids']==[]
    assert birth_projection['maximum_absolute_raw_clock_difference_us']==0.0
    assert birth_projection['authority']['actual_launch_evidence']['status']=='not_supplied'
    assert birth_projection['six_dimensional_state_changed'] is False
    assert result['qualification']=='descriptive_diagnostics_only_no_whole_beam_acceptance_or_performance_pass'
    assert len(list(output.glob('*.png')))==4 and len(list(output.glob('*.svg')))==4
    from msplatform.results.mr_joint_output import open_joint_diagnostic_table
    with open_joint_diagnostic_table(file_record(output/'diagnostics_receipt.json','required_evidence'), 'loss_acceptance') as (schema,batches):
        rows=[row for batch in batches for row in batch.to_pylist()]
    assert {row['particle_id'] for row in rows}=={1,7,9}
    assert next(row for row in rows if row['particle_id']==9)['source_position_x_mm'] is None
    assert not (output/'loss_acceptance.csv').exists()
    assert all(hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()==digest for path,digest in case['input_sha256'].items())
    binding=pathlib.Path(case['binding']); backup=binding.with_suffix('.absent')
    with temporarily_hide_selected(binding, backup):
        failed=subprocess.run(arguments[:-1]+[str(output)+'-missing-binding'],cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30)
        assert failed.returncode!=0 and not pathlib.Path(str(output)+'-missing-binding').exists()

# Actual paired source generation and response readback from the installed owners.
from msplatform.particle_release import paired_mass_scan as paired_scan
from msplatform.analysis import mass_response as response_analysis
for module in (paired_scan,response_analysis):
    assert pathlib.Path(module.__file__).resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve())
import tempfile
mass_scan_root=pathlib.Path(tempfile.mkdtemp(prefix='paired-mass-scan-',dir=root))
scan_source=mass_scan_root/'source.ion'
scan_source.write_text('0,100,1,0,0,0,0,0,1,0,1\n0,100,1,1,0,0,0,0,1,0,1\n0,100,1,2,0,0,0,0,1,0,1\n',encoding='utf-8')
scan_table=mass_scan_root/'scan.ion';scan_metadata=mass_scan_root/'scan.json'
scan=paired_scan.generate_paired_particle_table(scan_source,scan_table,scan_metadata,[96.,100.,104.],3,{'scope':'installed_software_fixture'})
scan_rows=paired_scan.load_particle_rows(scan_table)
assert scan['particles']==9 and scan['particles_per_mass']==3 and scan['charge_state']==1
assert scan['source_sha256']==hashlib.sha256(scan_source.read_bytes()).hexdigest().upper()
assert scan['particle_table_sha256']==hashlib.sha256(scan_table.read_bytes()).hexdigest().upper()
assert scan_rows[0][0]==scan_rows[3][0] and scan_rows[0][2:]==scan_rows[3][2:]
assert [float(scan_rows[index][1]) for index in (0,3,6)]==[96.,100.,104.]
scan_cases=paired_scan.generate_paired_case_tables(scan_source,mass_scan_root/'cases',[96.,100.,104.],3)
assert len(scan_cases)==3 and all(row['particles']==3 for row in scan_cases)
scan_terminal=mass_scan_root/'terminal.csv'
scan_terminal.write_text('particle_id,event,status\n'+''.join(f'{pid},terminal,{"transmitted" if 4<=pid<=6 else "lost"}\n' for pid in range(1,10)),encoding='utf-8')
scan_response=response_analysis.aggregate_response(response_analysis.load_ion_masses(scan_table),response_analysis.load_terminal_statuses(scan_terminal))
assert [row['particles'] for row in scan_response]==[3,3,3]
assert [row['transmission_fraction'] for row in scan_response]==[0.,1.,0.]
scan_analysis=response_analysis.prepare_response_analysis(scan_response)
assert scan_analysis['status']=='computed' and scan_analysis['observed_half_maximum_band_Th']==[100.,100.]
assert scan_analysis['interpolated_main_peak_fwhm_Th']==4. and scan_analysis['resolution_claim_allowed'] is False
response_analysis.write_response(mass_scan_root/'response.csv',scan_response)
assert len(list(csv.DictReader((mass_scan_root/'response.csv').open(encoding='utf-8'))))==3
try:response_analysis.aggregate_response({1:100.},{2:'transmitted'})
except ValueError as error:assert 'IDs differ' in str(error)
else:raise AssertionError('mass response accepted mismatched particle identities')
for module in (paired_scan,response_analysis):
    original=pathlib.Path(module.__file__);hidden=original.with_suffix('.missing');original.rename(hidden)
    try:
        absent=subprocess.run([sys.executable,'-I','-B','-c','import '+module.__name__],cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30)
        assert absent.returncode!=0 and module.__name__.split('.')[-1] in absent.stderr,absent.stdout+absent.stderr
    finally:hidden.rename(original)
print('INSTALLED_PAIRED_MASS_RESPONSE=PASS')

# Exercise installed recorded-beam APIs over sparse IDs, unequal weights and unknown samples.
from msplatform.analysis import population_moments as beam_moments, plane_crossings as beam_crossings, beam_focus_diagnostics as beam_focus
from msplatform.contracts.rigid_transform import PhaseSpaceState, PlaneSurface
for module in (beam_moments,beam_crossings,beam_focus):
    assert pathlib.Path(module.__file__).resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve())
weighted=beam_moments.population_moments(np.array([[0.,1.],[2.,3.]]),np.array([1.,3.]))
assert weighted.mean.tolist()==[1.5,2.5] and weighted.covariance.tolist()==[[.75,.75],[.75,.75]]
assert weighted.weight_sum==4. and weighted.effective_sample_count==1.6
samples=[beam_crossings.CrossingSample(7,'birth',PhaseSpaceState('f',(0.,0.,2.),(0.,0.,-1000.),10.)),
         beam_crossings.CrossingSample(7,8,PhaseSpaceState('f',(2.,0.,0.),(0.,0.,-1000.),10.5))]
brackets=list(beam_crossings.iter_bounded_plane_crossings(samples,particle_ids=[7,19],
    planes={'exit':PlaneSurface('f',(0.,0.,1.),(0.,0.,-1.))},minimum_time_us=10.,maximum_gap_us=.5,gap_tolerance_us=0.,occurrence=None))
assert len(brackets)==1 and brackets[0].particle_id==7 and brackets[0].interpolation_alpha==.5
assert brackets[0].lower_anchor=='birth' and brackets[0].upper_anchor==8
rows=[dict(particle_id=pid,plane_z_mm=0.,status='alive',t_us=time,x_mm=x,y_mm=0.,z_mm=0.,vx_mm_us=0.,vy_mm_us=0.,vz_mm_us=-1.)
      for pid,time,x in ((7,1.,0.),(19,3.,2.))]
case=dict(label='installed',sources={7:{},19:{},41:{}},exits={7:{},19:{}},particle_weights={7:1.,19:3.,41:2.},states=rows)
prepared=beam_focus.prepare_focus_diagnostics([case],[0.],[7,19])
row=next(row for row in prepared['plane_statistics'] if row['cohort']=='common_extracted_ids')
assert row['available_ids']==[7,19] and row['mean_x_mm']==1.5 and row['weight_sum']==4.
assert np.isclose(row['sigma_x_mm'],np.sqrt(.75))
unknown=next(row for row in prepared['plane_statistics'] if row['cohort']=='all_available_alive')
assert unknown['missing_ids']==[41] and unknown['cohort_count']==3
focus=beam_focus.prepare_time_focus_diagnostics([case],[0.],[7,19],{'drift_lengths_mm':[0.,2.]})
assert focus['metadata']['scientific_qualification']=='not_assessed'
assert all(row['quantile_method']=='weighted_ecdf_left_inverse_v1' for row in focus['plane_time_statistics'])
# Fresh interpreters cannot recover a missing installed dependency from author checkouts.
for module in (beam_moments,beam_crossings,beam_focus):
    original=pathlib.Path(module.__file__);hidden=original.with_suffix('.missing');original.rename(hidden)
    try:
        absent=subprocess.run([sys.executable,'-I','-B','-c',
            'import '+module.__name__],cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30)
        assert absent.returncode!=0 and module.__name__.split('.')[-1] in absent.stderr, absent.stdout+absent.stderr
    finally:hidden.rename(original)
print('INSTALLED_RECORDED_BEAM=PASS')

missing_rejected = []
# TOF_KERNEL_INSTALLED_BEGIN
# Fresh process: this numerical boundary must not import execution or a backend.
tof_kernel_child = r"""import importlib.abc,json,math,os,sys
from pathlib import Path
request=json.load(sys.stdin)
blocked=[Path(value).resolve() for value in request['blocked_roots']]
def reject_author(event,args):
 if event=='open' and args and isinstance(args[0],(str,bytes)):
  path=Path(os.fsdecode(args[0])).resolve()
  if any(path.is_relative_to(root) for root in blocked):raise AssertionError('TOF read author tree: '+str(path))
sys.addaudithook(reject_author)
class PureKernelOnly(importlib.abc.MetaPathFinder):
 def find_spec(self,fullname,path=None,target=None):
  if any(fullname==name or fullname.startswith(name+'.') for name in ('projects','common','msplatform.execution','msplatform.backends')):
   raise AssertionError('TOF imported execution/backend/checkout: '+fullname)
sys.meta_path.insert(0,PureKernelOnly())
import numpy as np
from msplatform.components.orthogonal_accelerator.three_zone_ideal_theory import AffineSource,OuterGeometry,derive_three_zone_state
from msplatform.assembly.models.oa_tof import ideal_time_of_flight as theory,ideal_root_solver as roots
purelib=Path(request['purelib']).resolve()
origins={module.__name__:str(Path(module.__file__).resolve()) for module in (theory,roots)}
assert all(Path(value).is_relative_to(purelib) for value in origins.values()),origins
source=AffineSource(**request['source']);outer=OuterGeometry(**request['outer'])
mirror=theory.ReflectronGeometry(**request['reflectron']);inner=theory.InnerSolution(**request['inner'])
physics=theory.PhysicsGateLimits(**request['physics_limits'])
state=derive_three_zone_state(source,outer,inner.eta)
cohort=theory.build_exact_cohort(source,state,mirror,inner,width_mm=2.2,sample_count=1001)
assert abs(cohort.population_sigma_ns-0.0326914522181)<=2e-10
energy=outer.nominal_energy_per_charge_v+source.chi_center_sqrt_v**2
jacobian=roots.JacobianSettings(math.log(10.),1e-5,1e-5,1e-5,.5,1e-10)
limits=roots.JacobianLimits(1e-10,0.,1e12,1.,0.)
results=[]
for mode in (2,3):
 common=dict(convergence_tolerance=1e-10,maximum_iterations=80 if mode==2 else 2,
             maximum_backtracks=12 if mode==2 else 4,cluster_distance=1e-8,jacobian=jacobian,limits=limits)
 if mode==3:
  settings=roots.RootSearchSettings(seeds=(roots.RootSeed(2.,2.,2.),roots.RootSeed(inner.stage1_voltage_drop_v/energy,inner.stage2_field_v_per_mm*mirror.stage2_length_mm/energy,inner.eta/math.log(10.))),bounds=roots.RootBounds(.5,.99,.1,1.,-1.5,1.5),**common)
  result=roots.collect_three_zone_roots(source,outer,mirror,width_mm=2.2,cohort_sample_count=101,physics_limits=physics,settings=settings)
  assert result.attempts[0].reason=='seed_out_of_bounds' and result.attempts[1].converged
 else:
  bounds=request['two_zone_bounds']
  settings=roots.TwoZoneRootSearchSettings(seeds=tuple(roots.TwoZoneRootSeed(*seed) for seed in request['two_zone_seeds']),bounds=roots.TwoZoneRootBounds(bounds['u']['minimum'],bounds['u']['maximum'],bounds['f']['minimum'],bounds['f']['maximum']),**common)
  result=roots.collect_two_zone_roots(source,outer,mirror,width_mm=2.2,cohort_sample_count=101,physics_limits=physics,settings=settings)
 expected=request['expected_coordinates'][str(mode)]
 assert len(result.candidates)==len(expected)
 for candidate,coordinates in zip(result.candidates,expected,strict=True):
  assert np.linalg.norm(np.asarray(candidate.coordinates)-coordinates)<=settings.cluster_distance
 assert len(result.accepted_candidates)==request['expected_accepted'][str(mode)]
 results.append(dict(mode=mode,attempts=len(result.attempts),roots=len(result.candidates),accepted=len(result.accepted_candidates)))
print(json.dumps(dict(status='PASS',origins=origins,results=results,native=False)))
"""
tof_kernel_request = dict(fixture['tof_kernel'], purelib=sysconfig.get_paths()['purelib'],
    blocked_roots=[str(path) for path in blocked_source_roots])
tof_kernel_command = [sys.executable, '-I', '-B', '-c', tof_kernel_child]
tof_kernel_run = subprocess.run(tof_kernel_command, cwd=root, input=json.dumps(tof_kernel_request),
    capture_output=True, text=True, encoding='utf-8', timeout=30, check=False)
assert tof_kernel_run.returncode==0,tof_kernel_run.stdout+tof_kernel_run.stderr
tof_kernel_result=json.loads(tof_kernel_run.stdout)
assert tof_kernel_result['status']=='PASS'
for name,origin in tof_kernel_result['origins'].items():
    module_path=pathlib.Path(origin)
    assert module_path.is_relative_to(pathlib.Path(sysconfig.get_paths()['purelib']).resolve())
    held=module_path.with_suffix('.missing-test-held')
    assert not held.exists()
    with temporarily_hide_selected(module_path, held):
        absent=subprocess.run(tof_kernel_command, cwd=root, input=json.dumps(tof_kernel_request),
            capture_output=True, text=True, encoding='utf-8', timeout=30, check=False)
        assert absent.returncode!=0 and name.rsplit('.',1)[-1] in absent.stderr,absent.stdout+absent.stderr
print('INSTALLED_TOF_KERNEL=PASS')
# TOF_KERNEL_INSTALLED_END

# TOF_SOURCE_ACCEPTANCE_INSTALLED_BEGIN
tof_source_child = r"""import importlib.abc,json,os,sys,sysconfig
from pathlib import Path
q=json.load(sys.stdin)
blocked=[Path(value).resolve() for value in q['blocked_roots']]
def refuse_author(event,args):
 if event=='open' and args and isinstance(args[0],(str,bytes)):
  path=Path(os.fsdecode(args[0])).resolve()
  if any(path.is_relative_to(root) for root in blocked):raise AssertionError('TOF source accessed author: '+str(path))
sys.addaudithook(refuse_author)
class PureSource(importlib.abc.MetaPathFinder):
 def find_spec(self,fullname,path=None,target=None):
  if any(fullname==name or fullname.startswith(name+'.') for name in ('common','projects','integrations','msplatform.backends','msplatform.execution')):raise AssertionError('TOF source imported host/checkout: '+fullname)
sys.meta_path.insert(0,PureSource())
import numpy as np
from msplatform.assembly.models.oa_tof import ideal_source_comparison as source,ideal_acceptance_theory as acceptance
from msplatform.components.orthogonal_accelerator.three_zone_ideal_theory import AffineSource,ThreeZoneState
from msplatform.assembly.models.oa_tof.ideal_time_of_flight import ReflectronGeometry,InnerSolution
from msplatform.analysis.peak_metrics import AnalysisSettings
from msplatform.contracts.particle_physics import AMU_KG,ELEMENTARY_CHARGE_C
assert (AMU_KG,ELEMENTARY_CHARGE_C)==(1.66053906660e-27,1.602176634e-19), 'TOF oracle requires the D public constants'
purelib=Path(sysconfig.get_path('purelib')).resolve()
origins={module.__name__:str(Path(module.__file__).resolve()) for module in (source,acceptance)}
assert all(Path(path).is_relative_to(purelib) for path in origins.values()),origins
from copy import deepcopy
before=deepcopy(q['source_acceptance']);v=before['point'];golden=before['golden']
point=source.IdealWorkingPoint(AffineSource(**v['design_source']),ThreeZoneState(**v['state']),ReflectronGeometry(**v['reflectron']),InnerSolution(**v['inner']),v['focus_drift_mm'],None)
spec=source.NumericalSourceSpec(**before['spec'])
particles=source.build_numerical_source(spec,particle_count=31,seed=73,full_width_mm=1.,residual_sigma_m_per_s=3.)
result=source.propagate_ideal_source(particles,point,settings=AnalysisSettings(grid_points=201,standardized_grid_points=101))
for key in ('particle_id','source_x_mm','velocity_z_m_per_s','residual_m_per_s'):
 np.testing.assert_array_equal(getattr(particles,key),golden[key])
np.testing.assert_array_equal(result.tof_us,golden['tof_us'])
np.testing.assert_array_equal(result.classification,golden['classification'])
assert result.summary['mother_particle_count']==golden['mother_count']==31
assert result.summary['full_cohort_reachable']
np.testing.assert_array_equal(acceptance._quadratic_power(3.,2.,.1,.5,8),golden['quadratic'])
np.testing.assert_array_equal(acceptance.axial_time_coefficients(point,order=6),golden['coefficients'])
np.testing.assert_array_equal(acceptance.residual_time_sensitivity(point,np.array([-1.,0.,1.])),golden['residual_sensitivity'])
assert acceptance.uniform_polynomial_variance(np.array([1e12,0.,0.,0.,2.3]),2.8)==golden['variance']
assert acceptance.coefficient_report(point,full_width_mm=2.2,residual_sigma_m_per_s=10.,order=6,position_order=16)==golden['report']
assert q['source_acceptance']==before
print(json.dumps(dict(status='PASS',origins=origins,particle_count=31,native=False)))
"""
tof_source_request = dict(source_acceptance=fixture['tof_kernel']['source_acceptance'],
    blocked_roots=[str(path) for path in blocked_source_roots])
tof_source_arguments = [sys.executable, '-I', '-B', '-c', tof_source_child]
tof_source_result = subprocess.run(tof_source_arguments, cwd=root, input=json.dumps(tof_source_request),
    capture_output=True, text=True, encoding='utf-8', timeout=30, check=False)
assert tof_source_result.returncode==0,tof_source_result.stdout+tof_source_result.stderr
tof_source_report=json.loads(tof_source_result.stdout)
assert tof_source_report['status']=='PASS'
for name,origin in tof_source_report['origins'].items():
    original_path=pathlib.Path(origin)
    original_bytes=original_path.read_bytes()
    held=original_path.with_suffix('.tof-source-held')
    assert not held.exists()
    with temporarily_hide_selected(original_path, held):
        absent=subprocess.run(tof_source_arguments, cwd=root, input=json.dumps(tof_source_request),
            capture_output=True, text=True, encoding='utf-8', timeout=30, check=False)
        assert absent.returncode!=0 and name.rsplit('.',1)[-1] in absent.stderr,absent.stdout+absent.stderr
    assert original_path.read_bytes()==original_bytes
print('INSTALLED_TOF_SOURCE_ACCEPTANCE=PASS')
# TOF_SOURCE_ACCEPTANCE_INSTALLED_END

# ION_READER_INSTALLED_BEGIN
ion_fixture=fixture['ion_reader_old_witness']
ion_root=root/('ion-reader-'+sys.argv[2]);ion_root.mkdir()
import base64 as ion_base64
ion_cases=ion_fixture['cases']; assert len(ion_cases)==11 and len({c['case'] for c in ion_cases})==11
ion_files={}
for ion_case in ion_cases:
    ion_payload=ion_base64.b64decode(ion_case['data_base64'],validate=True)
    assert len(ion_payload)==ion_case['bytes'] and hashlib.sha256(ion_payload).hexdigest()==ion_case['sha256']
    ion_path=ion_root/(ion_case['case']+'.ion');ion_path.write_bytes(ion_payload);ion_files[str(ion_path)]=ion_payload
ion_child=r"""import importlib.abc,json,os,pathlib,sys,sysconfig
import numpy as np
q=json.load(sys.stdin);blocked=[pathlib.Path(p).resolve() for p in q['blocked_roots']]
def refuse(event,args):
 if event=='open' and args and isinstance(args[0],(str,bytes)):
  path=pathlib.Path(os.fsdecode(args[0])).resolve()
  if any(path.is_relative_to(root) for root in blocked):raise AssertionError('author source access: '+str(path))
sys.addaudithook(refuse)
class DenyRepository(importlib.abc.MetaPathFinder):
 def find_spec(self,fullname,path=None,target=None):
  if fullname.split('.')[0] in {'common','projects','integrations'}:raise AssertionError('repository import: '+fullname)
sys.meta_path.insert(0,DenyRepository())
from msplatform.adapters.simion import ion_table
from msplatform.contracts.particle_identity import parse_charge_state
origin=pathlib.Path(ion_table.__file__).resolve()
assert origin.is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve())
def failure(error):return {'exception_type':type(error).__module__+'.'+type(error).__qualname__,'exception_message':str(error)}
for case in q['cases']:
 path=pathlib.Path(q['directory'])/(case['case']+'.ion');expected=dict(case['outcome'])
 if expected.pop('path_substitution',None)=='input_path':expected['exception_message']=expected['exception_message'].replace('{input_path}',str(path))
 try:
  frame=ion_table.read_ion_table(path)
  actual={'columns':list(frame.columns),'dtypes':[str(v) for v in frame.dtypes],'rows':[[repr(v) for v in row] for row in frame.itertuples(index=False,name=None)]}
 except Exception as error:actual=failure(error)
 assert actual==expected,(case['case'],actual,expected)
values=(1,-2,1.0,1.5,True,np.bool_(True),np.int64(-3),0,float('inf'),'1e0','1.00000000000000001')
assert len(q['charge_cases'])==len(values)==11
for case,value in zip(q['charge_cases'],values):
 assert case['input_type']==type(value).__module__+'.'+type(value).__qualname__ and case['input_repr']==repr(value)
 try:actual={'return':parse_charge_state(value)}
 except Exception as error:actual=failure(error)
 assert actual==case['outcome'],(case,actual)
print(json.dumps({'origin':str(origin),'cases':len(q['cases']),'charges':len(values)}))
"""
ion_request=dict(cases=ion_cases,charge_cases=ion_fixture['charge_cases'],directory=str(ion_root),blocked_roots=[str(p) for p in blocked_source_roots])
ion_run=subprocess.run([sys.executable,'-I','-B','-X','utf8','-c',ion_child],cwd=root,input=json.dumps(ion_request),capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
assert ion_run.returncode==0,ion_run.stdout+ion_run.stderr
ion_report=json.loads(ion_run.stdout);assert ion_report['cases']==11 and ion_report['charges']==11
ion_origin=pathlib.Path(ion_report['origin']);ion_owned=ion_origin.read_bytes();ion_held=ion_origin.with_suffix('.ion-probe-held')
assert not ion_held.exists();ion_origin.rename(ion_held)
try:
    ion_missing=subprocess.run([sys.executable,'-I','-B','-X','utf8','-c','import msplatform.adapters.simion.ion_table'],cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
    assert ion_missing.returncode!=0 and "No module named 'msplatform.adapters.simion.ion_table'" in ion_missing.stderr,ion_missing.stdout+ion_missing.stderr
finally:ion_held.rename(ion_origin)
assert ion_origin.read_bytes()==ion_owned and all(pathlib.Path(path).read_bytes()==data for path,data in ion_files.items())
print('INSTALLED_ION_READER=PASS')
# ION_READER_INSTALLED_END

# FILE_IDENTITY_INSTALLED_BEGIN
from msplatform.io import file_identity as installed_identity
installed_identity_origin=pathlib.Path(installed_identity.__file__).resolve()
assert installed_identity_origin.is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve())
identity_root=root/('identity-'+sys.argv[2]);identity_root.mkdir()
identity_left=identity_root/'left.bin';identity_right=identity_root/'right.bin'
identity_left.write_bytes(b'installed identity fixture\\r\\n');identity_right.write_bytes(identity_left.read_bytes())
identity_before={p:p.read_bytes() for p in (identity_left,identity_right)}
identity_digest=hashlib.sha256(identity_before[identity_left]).hexdigest()
identity_record=dict(name=identity_left.name,bytes=len(identity_before[identity_left]),sha256=identity_digest)
assert installed_identity.files_have_same_identity(identity_left,identity_right)
assert installed_identity.files_match_manifest_records(identity_root,[identity_record])
assert not installed_identity.files_match_manifest_records(identity_root,[identity_record,identity_record])
identity_manifest=identity_root/'manifest.json';identity_manifest.write_text(json.dumps(dict(files=[identity_record])),encoding='utf-8')
identity_manifest_before=identity_manifest.read_bytes()
for identity_args,identity_expected in ((['--left',str(identity_left),'--right',str(identity_right)],'FILE_IDENTITY_PAIR=PASS'),(['--manifest',str(identity_manifest),'--root',str(identity_root)],'FILE_IDENTITY_RECORDS=PASS COUNT=1')):
    identity_run=subprocess.run([sys.executable,'-I','-B','-m','msplatform.io.file_identity',*identity_args],cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
    assert identity_run.returncode==0 and identity_run.stdout.strip()==identity_expected,identity_run.stdout+identity_run.stderr
assert all(p.read_bytes()==data for p,data in identity_before.items()) and identity_manifest.read_bytes()==identity_manifest_before
identity_owned_bytes=installed_identity_origin.read_bytes()
identity_held=installed_identity_origin.with_suffix('.identity-held')
assert not identity_held.exists()
with temporarily_hide_selected(installed_identity_origin, identity_held):
    identity_absent=subprocess.run([sys.executable,'-I','-B','-X','utf8','-m','msplatform.io.file_identity','--manifest',str(identity_manifest),'--root',str(identity_root)],cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
    assert identity_absent.returncode!=0 and 'No module named msplatform.io.file_identity' in identity_absent.stderr,identity_absent.stdout+identity_absent.stderr
assert installed_identity_origin.read_bytes()==identity_owned_bytes
print('INSTALLED_FILE_IDENTITY=PASS')
# FILE_IDENTITY_INSTALLED_END

# RF_PARTICLE_COMPARISON_INSTALLED_BEGIN
rf_comparison_child = r"""import importlib.abc,json,math,os,sys,sysconfig
from pathlib import Path
q=json.load(sys.stdin)
blocked=[Path(value).resolve() for value in q['blocked_roots']]
def refuse_author(event,args):
 if event=='open' and args and isinstance(args[0],(str,bytes)):
  path=Path(os.fsdecode(args[0])).resolve()
  if any(path.is_relative_to(root) for root in blocked):raise AssertionError('RF comparison accessed author: '+str(path))
sys.addaudithook(refuse_author)
class PureComparison(importlib.abc.MetaPathFinder):
 def find_spec(self,fullname,path=None,target=None):
  if any(fullname==name or fullname.startswith(name+'.') for name in ('common','projects','integrations','msplatform.backends','msplatform.execution')):raise AssertionError('RF comparison imported host/checkout: '+fullname)
sys.meta_path.insert(0,PureComparison())
from msplatform.analysis import particle_state_comparison as comparison
origin=Path(comparison.__file__).resolve()
assert origin==Path(sysconfig.get_path('purelib')).resolve()/'msplatform/analysis/particle_state_comparison.py',origin
directory=Path(q['directory']);directory.mkdir()
header='particle_id,event,elapsed_time_us,radial_position_mm,divergence_angle_deg,kinetic_energy_eV,max_rod_radius_mm,transverse_x_mm,transverse_y_mm,velocity_axial_m_s,velocity_x_m_s,velocity_y_m_s,rf_phase_rad\n'
sources=''.join(str(i)+',source,0,0,0,0,0,0,0,0,0,0,0\n' for i in range(1,5))
left_text=header+sources+'1,handoff,10,5,2,7,0,3,4,10,3,4,3\n2,handoff,20,0,4,9,0,0,0,0,0,0,0\n'
right_text=header+sources+'1,handoff,8,1,2,9,0,0,0,-2,0,0,-3\n3,handoff,12,0,4,11,0,0,0,0,0,0,0\n'
left_path=directory/'left.csv';right_path=directory/'right.csv'
left_path.write_text(left_text,encoding='utf-8',newline='');right_path.write_text(right_text,encoding='utf-8',newline='')
left=comparison.load_event_table(left_path);right=comparison.load_event_table(right_path)
assert comparison.source_id_evidence(left,right,4)==dict(valid=True,expected_count=4,left_missing_ids=[],left_extra_ids=[],left_unexpected_event_ids=[],right_missing_ids=[],right_extra_ids=[],right_unexpected_event_ids=[])
census,residuals=comparison.pair_event_census(left,right,{1,2,3,4})
assert [row['pair_status'] for row in census]==['paired','left_only','right_only','neither']
wrapped=2*math.pi-6
assert residuals==[dict(particle_id=1,position_residual_mm=5.,velocity_residual_m_s=13.,tof_residual_us=2.,energy_residual_eV=-2.,rf_phase_residual_rad=wrapped)]
for row in census[1:]:
 assert all(row[key]=='' for key in ('position_residual_mm','velocity_residual_m_s','tof_residual_us','energy_residual_eV','rf_phase_residual_rad'))
left_metrics=comparison.aggregate_handoff(left,4);right_metrics=comparison.aggregate_handoff(right,4)
assert left_metrics==dict(handoff_particles=2,transmission=.5,mean_tof_us=15.,p95_tof_us=19.5,rms_radius_mm=math.sqrt(12.5),p95_radius_mm=4.75,rms_divergence_deg=math.sqrt(10.),p95_divergence_deg=3.9,mean_energy_eV=8.,max_rod_radius_mm=None)
assert right_metrics==dict(handoff_particles=2,transmission=.5,mean_tof_us=10.,p95_tof_us=11.8,rms_radius_mm=math.sqrt(.5),p95_radius_mm=.95,rms_divergence_deg=math.sqrt(10.),p95_divergence_deg=3.9,mean_energy_eV=10.,max_rod_radius_mm=None)
metrics=comparison.aggregate_comparison(left_metrics,right_metrics,residuals)
assert metrics['transmission_absolute_difference']==0
assert metrics['mean_tof_relative_difference']==.4
assert metrics['mean_energy_relative_difference']==2/9
assert metrics['rms_radius_relative_difference']==abs(math.sqrt(12.5)-math.sqrt(.5))/((math.sqrt(12.5)+math.sqrt(.5))/2)
assert metrics['rms_divergence_relative_difference']==0
assert [metrics[key] for key in ('paired_mean_position_residual_mm','paired_p95_position_residual_mm','paired_mean_velocity_residual_m_s','paired_p95_velocity_residual_m_s','paired_mean_absolute_tof_residual_us','paired_mean_absolute_energy_residual_eV','paired_mean_absolute_rf_phase_residual_rad')]==[5.,5.,13.,13.,2.,2.,wrapped]
empty=comparison.aggregate_handoff({key:row for key,row in left.items() if key[1]=='source'},4)
assert empty==dict(handoff_particles=0,transmission=0.,mean_tof_us=None,p95_tof_us=None,rms_radius_mm=None,p95_radius_mm=None,rms_divergence_deg=None,p95_divergence_deg=None,mean_energy_eV=None,max_rod_radius_mm=None)
census_path=directory/'census.csv';comparison.write_census(census_path,census,left_label='left',right_label='right')
expected=('particle_id,pair_status,left_event,right_event,position_residual_mm,velocity_residual_m_s,tof_residual_us,energy_residual_eV,rf_phase_residual_rad\r\n'
 +f'1,paired,1,1,5.0,13.0,2.0,-2.0,{wrapped}\r\n'
 +'2,left_only,1,0,,,,,\r\n3,right_only,0,1,,,,,\r\n4,neither,0,0,,,,,\r\n').encode('utf-8')
assert census_path.read_bytes()==expected
duplicate=directory/'duplicate.csv';duplicate.write_text(left_text+left_text.splitlines()[-1]+'\n',encoding='utf-8',newline='')
try:comparison.load_event_table(duplicate)
except ValueError as error:assert 'duplicate particle event' in str(error)
else:raise AssertionError('duplicate particle/event accepted')
assert left_path.read_bytes()==left_text.encode() and right_path.read_bytes()==right_text.encode()
print(json.dumps(dict(status='PASS',origin=str(origin),native=False)))
"""
rf_comparison_request=dict(directory=str(root/('rf-comparison-'+sys.argv[2])),
    blocked_roots=[str(path) for path in blocked_source_roots])
rf_comparison_command=[sys.executable,'-I','-B','-c',rf_comparison_child]
rf_comparison_run=subprocess.run(rf_comparison_command,cwd=root,input=json.dumps(rf_comparison_request),
    capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
assert rf_comparison_run.returncode==0,rf_comparison_run.stdout+rf_comparison_run.stderr
rf_comparison_report=json.loads(rf_comparison_run.stdout)
assert rf_comparison_report['status']=='PASS'
rf_comparison_path=pathlib.Path(rf_comparison_report['origin'])
rf_comparison_bytes=rf_comparison_path.read_bytes()
rf_comparison_held=rf_comparison_path.with_suffix('.rf-comparison-held')
assert not rf_comparison_held.exists()
with temporarily_hide_selected(rf_comparison_path, rf_comparison_held):
    rf_comparison_absent=subprocess.run(rf_comparison_command,cwd=root,input=json.dumps(rf_comparison_request),
        capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
    assert rf_comparison_absent.returncode!=0 and 'particle_state_comparison' in rf_comparison_absent.stderr,rf_comparison_absent.stdout+rf_comparison_absent.stderr
assert rf_comparison_path.read_bytes()==rf_comparison_bytes
print('INSTALLED_RF_PARTICLE_COMPARISON=PASS')
# RF_PARTICLE_COMPARISON_INSTALLED_END

# RF_TRANSPORT_WORKFLOW_INSTALLED_BEGIN
rf_transport_child = r"""import importlib.abc,json,os,sys,sysconfig
from pathlib import Path
q=json.load(sys.stdin)
blocked=[Path(path).resolve() for path in q['blocked_roots']]
def reject(event,args):
 if event=='open' and args and isinstance(args[0],(str,bytes)):
  path=Path(os.fsdecode(args[0])).resolve()
  if any(path.is_relative_to(root) for root in blocked):raise AssertionError('RF transport accessed author: '+str(path))
sys.addaudithook(reject)
class RejectRepository(importlib.abc.MetaPathFinder):
 def find_spec(self,fullname,path=None,target=None):
  if fullname.split('.')[0] in {'common','projects','integrations'}:raise AssertionError('RF transport imported repository owner: '+fullname)
sys.meta_path.insert(0,RejectRepository())
from msplatform.analysis import particle_state_comparison as states
import msplatform.components.rf_multipole.transport_comparison as comparison
import msplatform.io.file_identity as identity
from msplatform.results import rf_cross_solver as result
paths={key:Path(path) for key,path in q['paths'].items()}
identities=dict(comsol_particle_state_sha256=identity.file_sha256(paths['comsol']),
    simion_particle_state_sha256=identity.file_sha256(paths['simion']),
    mode_contract_sha256=identity.file_sha256(paths['mode']),
    particle_source_sha256=identity.file_sha256(paths['particles']))
if 'resolved' in paths:
 identities.update(resolved_physical_authority_sha256=identity.file_sha256(paths['resolved']),
     particle_count_policy_sha256=identity.file_sha256(paths['particle_count_policy']))
def read(key):return json.loads(paths[key].read_bytes()) if key in paths else None
record,census=comparison.evaluate_cross_solver(states.load_event_table(paths['comsol']),states.load_event_table(paths['simion']),
    read('mode'),100,resolved=read('resolved'),policy=read('particle_count_policy'),inputs=identities)
result.validate_comparison_result(record,record['role'],record['mode'])
Path(q['output']).write_text(json.dumps(record),encoding='utf-8')
states.write_census(Path(q['census']),census,left_label='comsol',right_label='simion')
purelib=Path(sysconfig.get_path('purelib')).resolve()
origins={m.__name__:str(Path(m.__file__).resolve()) for m in (states,comparison,identity,result)}
for key,path in origins.items():
 assert Path(path)==purelib.joinpath(*key.split('.')).with_suffix('.py'),(key,path)
print(json.dumps({'origins':origins}))
"""
rf_transport_witness=fixture['rf_transport_comparison']
rf_transport_files=rf_transport_witness['files']
for rf_transport_probe_label,rf_transport_probe_record in rf_transport_files.items():
    rf_transport_probe_data=bytes.fromhex(rf_transport_probe_record['hex'])
    assert len(rf_transport_probe_data)==rf_transport_probe_record['bytes'] and hashlib.sha256(rf_transport_probe_data).hexdigest()==rf_transport_probe_record['sha256'],rf_transport_probe_label
rf_transport_origins=None
for rf_transport_probe_mode in ('no_collision','interface'):
    rf_transport_probe_directory=root/('rf-transport-'+sys.argv[2]+'-'+rf_transport_probe_mode);rf_transport_probe_directory.mkdir()
    rf_transport_probe_keys={'comsol':'comsol.csv','simion':'simion.csv','particles':'particles.dat'}
    rf_transport_probe_paths={}
    for rf_transport_probe_key,rf_transport_probe_filename in rf_transport_probe_keys.items():
        rf_transport_probe_paths[rf_transport_probe_key]=rf_transport_probe_directory/rf_transport_probe_filename
        rf_transport_probe_paths[rf_transport_probe_key].write_bytes(bytes.fromhex(rf_transport_files[rf_transport_probe_mode+':'+rf_transport_probe_filename]['hex']))
    for rf_transport_probe_key in (('no_collision_mode','resolved','particle_count_policy') if rf_transport_probe_mode=='no_collision' else ('interface_mode',)):
        rf_transport_probe_paths[rf_transport_probe_key]=rf_transport_probe_directory/(rf_transport_probe_key+'.json')
        rf_transport_probe_paths[rf_transport_probe_key].write_bytes(bytes.fromhex(rf_transport_files[rf_transport_probe_key]['hex']))
    rf_transport_probe_before={rf_transport_probe_key:rf_transport_probe_path.read_bytes() for rf_transport_probe_key,rf_transport_probe_path in rf_transport_probe_paths.items()}
    rf_transport_probe_output=rf_transport_probe_directory/'result.json';rf_transport_probe_census=rf_transport_probe_directory/'census.csv'
    rf_transport_probe_mode_key='no_collision_mode' if rf_transport_probe_mode=='no_collision' else 'interface_mode'
    # Keep the frozen witness intact; construct the current author control separately.
    rf_transport_archived_mode = rf_transport_probe_paths[rf_transport_probe_mode_key]
    rf_transport_current_mode = json.loads(rf_transport_archived_mode.read_bytes())
    rf_transport_current_mode.update(schema_version=2, status='cross_solver_qualification_pending')
    if rf_transport_probe_mode == 'interface':
        rf_transport_current_mode['interface_acceptance_targets'] = rf_transport_current_mode.pop('candidate_acceptance_targets')
    rf_transport_author_mode = rf_transport_probe_directory/'current-author-mode.json'
    rf_transport_author_mode.write_text(json.dumps(rf_transport_current_mode), encoding='utf-8')
    rf_transport_probe_request=dict(paths={key:str(path) for key,path in rf_transport_probe_paths.items()},
        output=str(rf_transport_probe_output),census=str(rf_transport_probe_census),
        blocked_roots=[str(path) for path in blocked_source_roots])
    rf_transport_probe_request['paths']['mode']=str(rf_transport_author_mode)
    rf_transport_probe_command=[sys.executable,'-I','-B','-c',rf_transport_child]
    rf_transport_probe_run=subprocess.run(rf_transport_probe_command,cwd=root,input=json.dumps(rf_transport_probe_request),capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
    assert rf_transport_probe_run.returncode==0,rf_transport_probe_run.stdout+rf_transport_probe_run.stderr
    rf_transport_probe_origins=json.loads(rf_transport_probe_run.stdout)['origins']
    rf_transport_probe_expected=json.loads(bytes.fromhex(rf_transport_files[rf_transport_probe_mode+':result.json']['hex']))
    rf_transport_probe_expected.update(schema_version=3,mode=rf_transport_probe_expected.pop('workflow'),
        claim_status='cross_solver_qualification_pending')
    rf_transport_probe_expected['inputs']['mode_contract_sha256'] = hashlib.sha256(rf_transport_author_mode.read_bytes()).hexdigest().upper()
    assert json.loads(rf_transport_probe_output.read_text(encoding='utf-8'))==rf_transport_probe_expected
    assert rf_transport_probe_census.read_bytes()==bytes.fromhex(rf_transport_files[rf_transport_probe_mode+':census.csv']['hex'])
    assert {rf_transport_probe_key:rf_transport_probe_path.read_bytes() for rf_transport_probe_key,rf_transport_probe_path in rf_transport_probe_paths.items()}==rf_transport_probe_before
    rf_transport_origins=rf_transport_probe_origins
for rf_transport_probe_name in ('msplatform.components.rf_multipole.transport_comparison','msplatform.io.file_identity'):
    rf_transport_probe_path=pathlib.Path(rf_transport_origins[rf_transport_probe_name]);rf_transport_probe_data=rf_transport_probe_path.read_bytes();rf_transport_probe_held=rf_transport_probe_path.with_suffix('.rf-transport-held')
    assert not rf_transport_probe_held.exists();rf_transport_probe_path.rename(rf_transport_probe_held)
    try:
        absent=subprocess.run(rf_transport_probe_command,cwd=root,input=json.dumps(rf_transport_probe_request),capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
        assert absent.returncode!=0 and rf_transport_probe_name in absent.stderr and ('ImportError:' in absent.stderr or 'ModuleNotFoundError:' in absent.stderr),absent.stdout+absent.stderr
    finally:rf_transport_probe_held.rename(rf_transport_probe_path)
    assert rf_transport_probe_path.read_bytes()==rf_transport_probe_data
rf_transport_retired=subprocess.run([sys.executable,'-I','-B','-m','msplatform.workflows.rf_transport_comparison','--help'],
    cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
assert rf_transport_retired.returncode != 0 and 'No module named' in rf_transport_retired.stderr,rf_transport_retired.stderr
print('INSTALLED_RF_TRANSPORT_WORKFLOW=PASS')
# RF_TRANSPORT_WORKFLOW_INSTALLED_END

# MR_PUBLIC_PROVIDER_INSTALLED_BEGIN
mrp_request = copy.deepcopy(fixture['mr_public_provider'])
mrp_author_sha256 = mrp_request.pop('author_sha256')
mrp_fixture_before = copy.deepcopy(mrp_request)
from msplatform import components as mrp_components
from msplatform.capabilities import capabilities as mrp_capabilities
from msplatform.components.multi_reflection_tof import provider as mrp_provider
from msplatform.components.catalog import _from_provider as mrp_from_provider
from msplatform.assembly.resolve_assembly import validate_component_geometry_interface as mrp_validate_interface
mrp_purelib = pathlib.Path(sysconfig.get_path('purelib')).resolve()
mrp_owner = pathlib.Path(mrp_provider.__file__).resolve()
assert mrp_owner == mrp_purelib / 'msplatform/components/multi_reflection_tof/provider.py'
mrp_result = mrp_components.resolve_component(mrp_request)
mrp_design = mrp_result.resolved_design
mrp_interface = mrp_result.assembly_interface
assert mrp_design['project_id'] == 'multi_reflection_tof'
assert mrp_interface['schema_version'] == 5 and len(mrp_interface['component_electrodes']) == 22
assert 'accelerator_entry' in mrp_interface['ports'] and mrp_validate_interface(mrp_interface) == 5
assert len({row['electrode_group_id'] for row in mrp_interface['component_electrodes']}) == 22
mrp_query = mrp_capabilities(dict(schema_version=1, operation='resolve_component', arguments=dict(request=mrp_request)))
assert mrp_query['contract_status'] == 'accepted' and mrp_query['native_qualification'] == 'not_granted'
mrp_bad_source = copy.deepcopy(mrp_request['design'])
mrp_bad_source['contract']['project_id'] = 'different_project'
try:
    mrp_components.resolve_component({**mrp_request, 'design': mrp_bad_source})
except ValueError:
    pass
else:
    raise AssertionError('MR provider accepted changed source authority')
# Internal admission rechecks a caller-supplied resolved design against its source.
mrp_bad_design = copy.deepcopy(mrp_design)
mrp_bad_design['metadata']['mr_installed_mutation'] = True
try:
    mrp_from_provider(mrp_result.provider_id, mrp_bad_design, mrp_interface, source_design=mrp_request['design'])
except ValueError:
    pass
else:
    raise AssertionError('MR provider accepted changed resolved design')
assert mrp_request == mrp_fixture_before
mrp_child_file = root / ('mr-provider-' + sys.argv[2] + '.json')
mrp_child_file.write_text(json.dumps(mrp_request), encoding='utf-8')
mrp_child = """import importlib.abc,json,os,pathlib,sys,sysconfig
blocked=[pathlib.Path(p).resolve() for p in json.loads(sys.argv[2])]
def deny(event,args):
    if event=='open' and args and isinstance(args[0],(str,bytes)):
        path=pathlib.Path(os.fsdecode(args[0])).resolve()
        if any(path.is_relative_to(item) for item in blocked): raise AssertionError('author source read: '+str(path))
sys.addaudithook(deny)
class DenyRepository(importlib.abc.MetaPathFinder):
    def find_spec(self,fullname,path=None,target=None):
        if fullname.split('.')[0] in {'projects','common','integrations'}: raise AssertionError('author import: '+fullname)
sys.meta_path.insert(0,DenyRepository())
from msplatform.components.multi_reflection_tof import provider
from msplatform import components
assert pathlib.Path(provider.__file__).resolve()==pathlib.Path(sysconfig.get_path('purelib')).resolve()/'msplatform/components/multi_reflection_tof/provider.py'
part=components.resolve_component(json.loads(pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')))
assert part.assembly_interface['schema_version']==5
"""
mrp_cmd = [sys.executable, '-I', '-B', '-c', mrp_child, str(mrp_child_file), json.dumps([str(path) for path in blocked_source_roots])]
mrp_ok = subprocess.run(mrp_cmd, cwd=root, capture_output=True, text=True, encoding='utf-8', timeout=30, check=False)
assert mrp_ok.returncode == 0, mrp_ok.stdout + mrp_ok.stderr
mrp_bytes = mrp_owner.read_bytes()
mrp_held = mrp_owner.with_name(mrp_owner.name + '.mr-provider-held')
assert not mrp_held.exists()
with temporarily_hide_selected(mrp_owner, mrp_held):
    mrp_missing = subprocess.run(mrp_cmd, cwd=root, capture_output=True, text=True, encoding='utf-8', timeout=30, check=False)
    assert mrp_missing.returncode != 0 and 'ImportError:' in mrp_missing.stderr and 'provider' in mrp_missing.stderr, mrp_missing.stderr
assert mrp_owner.read_bytes() == mrp_bytes
mrp_package = mrp_purelib / 'msplatform'
mrp_author = mrp_package / 'components/multi_reflection_tof/config/mr_physical_model_v2.json'
mrp_oa_source = mrp_package / 'components/orthogonal_accelerator/component_contract.json'
mrp_author_bytes = mrp_author.read_bytes()
assert hashlib.sha256(mrp_author_bytes).hexdigest() == mrp_author_sha256
assert not (mrp_author.parent.parent / 'simion_candidate_two_zone.json').exists()
mrp_corridor_output = root / ('mr-corridor-' + sys.argv[2] + '.gem')
mrp_corridor_command = [sys.executable, '-I', '-B', '-m',
    'msplatform.applications.mr_corridor_preparation', 'geometry',
    '--contract', str(mrp_author), '--accelerator-component-contract', str(mrp_oa_source),
    '--accelerator-geometry-profile-id', mrp_request['geometry_profile_id'], '--output']
mrp_corridor = subprocess.run([*mrp_corridor_command, str(mrp_corridor_output)],
    cwd=root, capture_output=True, text=True, encoding='utf-8', timeout=30, check=False)
assert mrp_corridor.returncode == 0, mrp_corridor.stdout + mrp_corridor.stderr
assert 'native full-flight corridor' in mrp_corridor_output.read_text(encoding='utf-8')
mrp_corridor_alias = subprocess.run([*mrp_corridor_command, str(mrp_author)],
    cwd=root, capture_output=True, text=True, encoding='utf-8', timeout=30, check=False)
assert mrp_corridor_alias.returncode != 0 and 'aliases a declared input' in mrp_corridor_alias.stderr
assert mrp_author.read_bytes() == mrp_author_bytes
for mrp_retired in ('native_corridor_geometry', 'native_corridor_identity',
                    'native_corridor_freeze', 'native_corridor_response_bank'):
    mrp_old = subprocess.run([sys.executable, '-I', '-B', '-m',
        'msplatform.backends.simion.' + mrp_retired, '--help'],
        cwd=root, capture_output=True, text=True, encoding='utf-8', timeout=30, check=False)
    assert mrp_old.returncode != 0 and 'No module named' in mrp_old.stderr, mrp_old.stderr
print('INSTALLED_MR_CORRIDOR_INPUTS=PASS')
print('INSTALLED_MR_PUBLIC_PROVIDER=PASS')
# MR_PUBLIC_PROVIDER_INSTALLED_END

# MR_INTERFACE_INSTALLED_BEGIN
from msplatform.components.multi_reflection_tof import assembly_interface as mr_interface_owner
mr_owner_path = pathlib.Path(mr_interface_owner.__file__).resolve()
assert mr_owner_path.is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve())
mr_cases = fixture['mr_interface']
assert len(mr_cases) == 16
mr_fixture_before = pathlib.Path(sys.argv[1]).read_bytes()
for mr_case in mr_cases:
    mr_before = copy.deepcopy(mr_case['source'])
    if 'error' in mr_case:
        try:
            mr_interface_owner.resolve_assembly_interface(mr_case['source'])
        except ValueError as mr_error:
            assert mr_case['error'] in str(mr_error), (mr_case['case'], str(mr_error))
        else:
            raise AssertionError('invalid installed MR interface accepted: ' + mr_case['case'])
    else:
        mr_actual = mr_interface_owner.resolve_assembly_interface(mr_case['source'])
        assert mr_actual == mr_case['expected'], mr_case['case']
        machine_contracts.validate_schema(mr_actual, 'component_geometry_interface_v5.schema.json')
    assert mr_case['source'] == mr_before, mr_case['case']
mr_input_path = root / ('mr-interface-' + sys.argv[2] + '.json')
mr_input_path.write_text(json.dumps(mr_cases), encoding='utf-8')
mr_input_before = mr_input_path.read_bytes()
mr_negative_child = """import importlib.abc,json,os,pathlib,sys,sysconfig
blocked=[pathlib.Path(p).resolve() for p in json.loads(sys.argv[2])]
def refuse_author(event,args):
    if event=='open' and args and isinstance(args[0],(str,bytes)):
        path=pathlib.Path(os.fsdecode(args[0])).resolve()
        if any(path.is_relative_to(root) for root in blocked):
            raise AssertionError('MR child accessed author source: '+str(path))
sys.addaudithook(refuse_author)
class DenyRepository(importlib.abc.MetaPathFinder):
    def find_spec(self,fullname,path=None,target=None):
        if fullname.split('.')[0] in {'common','projects','integrations'}:
            raise AssertionError('MR child imported repository owner: '+fullname)
sys.meta_path.insert(0,DenyRepository())
from msplatform.components.multi_reflection_tof import assembly_interface
from msplatform.contracts.machine_contracts import validate_schema
assert pathlib.Path(assembly_interface.__file__).resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve())
case=json.loads(pathlib.Path(sys.argv[1]).read_text(encoding='utf-8'))[0]
actual=assembly_interface.resolve_assembly_interface(case['source'])
assert actual==case['expected']
validate_schema(actual,'component_geometry_interface_v5.schema.json')
"""
mr_schema_path = machine_contracts.SCHEMA_DIR / 'component_geometry_interface_v5.schema.json'
mr_fresh_arguments = [sys.executable, '-I', '-B', '-c', mr_negative_child,
    str(mr_input_path), json.dumps([str(path) for path in blocked_source_roots])]
mr_fresh = subprocess.run(mr_fresh_arguments, cwd=root, capture_output=True,
    text=True, encoding='utf-8', timeout=30, check=False)
assert mr_fresh.returncode == 0, mr_fresh.stdout + mr_fresh.stderr
for mr_label, mr_missing, mr_diagnostic in (
    ('mr_interface_owner', mr_owner_path, 'assembly_interface'),
    ('mr_interface_schema', mr_schema_path, 'component_geometry_interface_v5.schema.json'),
):
    mr_resource_before = mr_missing.read_bytes()
    mr_hold = mr_missing.with_name(mr_missing.name + '.mr-interface-held')
    with temporarily_hide_selected(mr_missing, mr_hold):
        mr_failure = subprocess.run(mr_fresh_arguments, cwd=root, capture_output=True,
            text=True, encoding='utf-8', timeout=30, check=False)
        assert mr_failure.returncode != 0 and mr_diagnostic in mr_failure.stderr, mr_failure.stderr
        missing_rejected.append(mr_label)
    assert mr_missing.read_bytes() == mr_resource_before
assert mr_input_path.read_bytes() == mr_input_before
assert pathlib.Path(sys.argv[1]).read_bytes() == mr_fixture_before
print('INSTALLED_MR_INTERFACE=PASS cases=16')
# MR_INTERFACE_INSTALLED_END

# MR_BACKEND_GEOMETRY_INSTALLED_BEGIN
from msplatform.adapters.simion import mr_geometry as mr_gem_owner
from msplatform.contracts.native_grid import validate_generation_grid_pitch
assert pathlib.Path(mr_gem_owner.__file__).resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve())
assert installed_find_spec('msplatform.components.multi_reflection_tof.analyzer_candidate_geometry') is None
mr_gem_fixture = fixture['mr_backend_geometry']
mr_gem_input_before = pathlib.Path(sys.argv[1]).read_bytes()
for mr_gem_case in mr_gem_fixture['cases']:
    mr_geometry_before = copy.deepcopy(mr_gem_case['geometry'])
    mr_gem_bytes = '\n'.join(mr_gem_owner._analyzer_geometry_lines(mr_gem_case['geometry'])).encode('utf-8')
    assert len(mr_gem_bytes) == mr_gem_case['expected_gem_bytes'], mr_gem_case['case']
    assert hashlib.sha256(mr_gem_bytes).hexdigest() == mr_gem_case['expected_gem_sha256'], mr_gem_case['case']
    assert mr_gem_case['geometry'] == mr_geometry_before
assert validate_generation_grid_pitch(mr_gem_fixture['numerical_contract'], [.01,.02,.03]) == .01
assert mr_gem_owner.ordinary_pa_file_bytes([65,65,9], [1,1,1]) == 304232
assert mr_gem_owner.ordinary_pa_file_bytes([65,65,9], [1,1,.5]) == 304256
mr_gem_module = pathlib.Path(mr_gem_owner.__file__)
mr_gem_original_bytes = mr_gem_module.read_bytes()
mr_gem_held = mr_gem_module.with_name(mr_gem_module.name + '.missing-test-held')
with temporarily_hide_selected(mr_gem_module, mr_gem_held):
    mr_gem_missing = subprocess.run([sys.executable, '-I', '-B', '-c',
        'import msplatform.adapters.simion.mr_geometry'], cwd=root, capture_output=True,
        text=True, encoding='utf-8', timeout=30, check=False)
    assert mr_gem_missing.returncode != 0 and 'mr_geometry' in mr_gem_missing.stderr, mr_gem_missing.stderr
    missing_rejected.append('mr_backend_geometry')
assert mr_gem_module.read_bytes() == mr_gem_original_bytes
assert pathlib.Path(sys.argv[1]).read_bytes() == mr_gem_input_before
print('INSTALLED_MR_BACKEND_GEOMETRY=PASS cases=2')
# MR_BACKEND_GEOMETRY_INSTALLED_END

# MR_NEUTRAL_INSTALLED_BEGIN
mr_neutral_code = r"""import copy,hashlib,importlib,importlib.abc,json,pathlib,sys,sysconfig
purelib=pathlib.Path(sysconfig.get_path('purelib')).resolve()
authors=[pathlib.Path(p).resolve() for p in json.loads(sys.argv[2])]
def deny_author(event,args):
    if event=='open' and args and isinstance(args[0],str):
        p=pathlib.Path(args[0]).resolve()
        if any(p.is_relative_to(a) for a in authors):raise AssertionError('author read: '+str(p))
sys.addaudithook(deny_author)
class NeutralOnly(importlib.abc.MetaPathFinder):
    def find_spec(self,fullname,path=None,target=None):
        if any(fullname==p or fullname.startswith(p+'.') for p in ('common','projects','integrations','tools','msplatform.backends','msplatform.execution')):
            raise AssertionError('non-neutral import: '+fullname)
sys.meta_path.insert(0,NeutralOnly())
m=importlib.import_module('msplatform.components.multi_reflection_tof.resolved_geometry')
assert pathlib.Path(m.__file__).resolve().is_relative_to(purelib)
payload=json.loads(pathlib.Path(sys.argv[1]).read_text(encoding='utf-8'))
for case in payload['cases']:
    before=copy.deepcopy(case)
    resolved=m.resolve_geometry(case['contract'],**case['authority'])
    assert resolved.pop('schema_version')==2
    oa=resolved.pop('accelerator_component_geometry')
    assert 'accelerator_component_layout' not in resolved
    assert oa['geometry_profile_id']==case['authority']['geometry_profile_id']
    assert resolved['project_id']=='multi_reflection_tof'
    resolved['project_id']='parallel_mirror_dual_stripe_mr_tof'
    digest=hashlib.sha256(json.dumps(resolved,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False).encode('utf-8')).hexdigest()
    assert digest==case['expected_physical_sha256'],case['case']
    for key in ('accelerator_requirements','geometry_profile','geometry_profile_id'):
        missing=dict(case['authority']);missing.pop(key)
        try:m.resolve_geometry(case['contract'],**missing)
        except TypeError:pass
        else:raise AssertionError('missing authority accepted: '+key)
    assert case==before
for name,module in tuple(sys.modules.items()):
    if name.startswith('msplatform') and getattr(module,'__file__',None):
        assert pathlib.Path(module.__file__).resolve().is_relative_to(purelib)
print('INSTALLED_MR_NEUTRAL_RESOLVER=PASS cases=2')
"""
mr_neutral_input=root/('mr-neutral-'+sys.argv[2]+'.json')
mr_neutral_input.write_text(json.dumps(fixture['mr_backend_geometry']),encoding='utf-8')
mr_neutral_before=mr_neutral_input.read_bytes()
mr_neutral_argv=[sys.executable,'-I','-B','-c',mr_neutral_code,str(mr_neutral_input),
                 json.dumps([str(p) for p in blocked_source_roots])]
mr_neutral_child=subprocess.run(mr_neutral_argv,cwd=root,capture_output=True,text=True,
                                encoding='utf-8',timeout=60,check=False)
assert mr_neutral_child.returncode==0,mr_neutral_child.stdout+mr_neutral_child.stderr
assert 'INSTALLED_MR_NEUTRAL_RESOLVER=PASS cases=2' in mr_neutral_child.stdout
import importlib.util as mr_neutral_util
mr_neutral_path=pathlib.Path(mr_neutral_util.find_spec('msplatform.components.multi_reflection_tof.resolved_geometry').origin)
assert mr_neutral_path.resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve())
mr_neutral_original=mr_neutral_path.read_bytes()
mr_neutral_held=mr_neutral_path.with_name(mr_neutral_path.name+'.missing-test-held')
assert not mr_neutral_held.exists()
with temporarily_hide_selected(mr_neutral_path, mr_neutral_held):
    mr_neutral_missing=subprocess.run(mr_neutral_argv,cwd=root,capture_output=True,text=True,
                                      encoding='utf-8',timeout=30,check=False)
    assert mr_neutral_missing.returncode!=0 and 'ModuleNotFoundError' in mr_neutral_missing.stderr and 'resolved_geometry' in mr_neutral_missing.stderr,mr_neutral_missing.stderr
    missing_rejected.append('mr_neutral_geometry')
assert mr_neutral_path.read_bytes()==mr_neutral_original
assert mr_neutral_input.read_bytes()==mr_neutral_before
# MR_NEUTRAL_INSTALLED_END

# TOF_BUDGET_INSTALLED_BEGIN
# Optional Gaussian planning only; never an accuracy or Case C gate.
tof_budget_code = r"""import importlib,importlib.abc,json,math,pathlib,runpy,sys,sysconfig
purelib=pathlib.Path(sysconfig.get_path('purelib')).resolve()
authors=[pathlib.Path(p).resolve() for p in json.loads(sys.argv[1])]
def deny_author(event,args):
    if event=='open' and args and isinstance(args[0],str):
        p=pathlib.Path(args[0]).resolve()
        if any(p.is_relative_to(a) for a in authors):raise AssertionError('author access: '+str(p))
sys.addaudithook(deny_author)
class PureOnly(importlib.abc.MetaPathFinder):
    def find_spec(self,fullname,path=None,target=None):
        if any(fullname==p or fullname.startswith(p+'.') for p in ('common','projects','integrations','msplatform.backends','msplatform.execution')):
            raise AssertionError(fullname)
sys.meta_path.insert(0,PureOnly())
m=importlib.import_module('msplatform.analysis.tof_error_budget')
assert pathlib.Path(m.__file__).resolve().is_relative_to(purelib)
f=json.loads(sys.argv[2]);r=m.calculate_tof_error_budget(**f['api']);e=f['expected']
assert r['role']=='tof_error_budget' and r['qualification'] is False
for k in ('reference_fwhm_s','maximum_fwhm_s','remaining_fwhm_margin_s'):
    assert math.isclose(r[k],e[k],rel_tol=1e-14,abs_tol=0)
assert math.isclose(r['common_bias']['maximum_absolute_bias_s'],e['maximum_bias_s'],rel_tol=1e-14)
g=r['gaussian_planning'];assert math.isclose(g['independent_zero_mean_sigma_limit_s']/g['worst_positive_correlation_sigma_limit_s'],3,rel_tol=1e-14)
if len(sys.argv)>3:
    sys.argv=['msplatform.analysis.tof_error_budget',*json.loads(sys.argv[3])]
    runpy.run_module('msplatform.analysis.tof_error_budget',run_name='__main__')
"""
tof_budget_fixture=fixture['tof_budget']
tof_budget_argv=[sys.executable,'-I','-B','-c',tof_budget_code,
                 json.dumps([str(p) for p in blocked_source_roots]),json.dumps(tof_budget_fixture)]
for tof_budget_index,tof_budget_cli in enumerate(tof_budget_fixture['cli']):
    tof_budget_child=subprocess.run([*tof_budget_argv,json.dumps(tof_budget_cli)],cwd=root,
        capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
    assert tof_budget_child.returncode==0,tof_budget_child.stdout+tof_budget_child.stderr
    if tof_budget_index<2:
        assert '**Planning only; not qualification.**' in tof_budget_child.stdout
        assert 'RMS budgets are not per-particle maximum errors, dt or rtol.' in tof_budget_child.stdout
        if tof_budget_index==0:assert '| Reference FWHM | 500 | ps |' in tof_budget_child.stdout
        else:assert '| Flight time T | 71.3527985968 | us |' in tof_budget_child.stdout
    else:
        tof_budget_unmet=json.loads(tof_budget_child.stdout)
        assert tof_budget_unmet['qualification'] is False and tof_budget_unmet['reference_meets_target'] is False
        assert tof_budget_unmet['gaussian_planning']['independent_zero_mean_sigma_limit_s'] is None
        assert tof_budget_unmet['remaining_fwhm_margin_s']<0
import importlib.util as tof_budget_util
tof_budget_path=pathlib.Path(tof_budget_util.find_spec('msplatform.analysis.tof_error_budget').origin)
assert tof_budget_path.resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve())
tof_budget_original=tof_budget_path.read_bytes()
tof_budget_held=tof_budget_path.with_name(tof_budget_path.name+'.missing-test-held')
assert not tof_budget_held.exists()
with temporarily_hide_selected(tof_budget_path, tof_budget_held):
    tof_budget_missing=subprocess.run(tof_budget_argv,cwd=root,capture_output=True,text=True,
                                     encoding='utf-8',timeout=30,check=False)
    assert tof_budget_missing.returncode!=0 and 'ModuleNotFoundError' in tof_budget_missing.stderr and 'tof_error_budget' in tof_budget_missing.stderr,tof_budget_missing.stderr
    missing_rejected.append('tof_error_budget')
assert tof_budget_path.read_bytes()==tof_budget_original
print('INSTALLED_TOF_PLANNING_BUDGET=PASS')
# TOF_BUDGET_INSTALLED_END

# FIELD_COMPARISON_INSTALLED_BEGIN
# Additive installed probe proposal; no shared file is replaced.
field_child = r"""import importlib.abc,json,os,sys,sysconfig
from pathlib import Path
blocked=[Path(value).resolve() for value in json.loads(sys.argv[1])]
def deny_author(event,args):
 if event=='open' and args and isinstance(args[0],(str,bytes)):
  path=Path(os.fsdecode(args[0])).resolve()
  if any(path.is_relative_to(root) for root in blocked):raise AssertionError('field read author source')
sys.addaudithook(deny_author)
class NoHost(importlib.abc.MetaPathFinder):
 def find_spec(self,fullname,path=None,target=None):
  if any(fullname==name or fullname.startswith(name+'.') for name in ('common','projects','integrations','msplatform.backends','msplatform.execution')):raise AssertionError(fullname)
sys.meta_path.insert(0,NoHost())
import numpy as np
import pandas as pd
import importlib
field_comparison=importlib.import_module('msplatform.analysis.field_comparison')
origin=Path(field_comparison.__file__).resolve()
assert origin.is_relative_to(Path(sysconfig.get_path('purelib')).resolve())
a=pd.DataFrame({'id':[2,1],'value':[20.,10.]});b=pd.DataFrame({'id':[1,2],'value':[11.,22.]})
a_before=a.copy(deep=True);b_before=b.copy(deep=True)
actual=field_comparison.merge_complete_samples(a,b,keys=['id'],left_label='A',right_label='B',suffixes=('_a','_b'))
pd.testing.assert_frame_equal(actual,pd.DataFrame({'id':[1,2],'value_a':[10.,20.],'value_b':[11.,22.]}))
pd.testing.assert_frame_equal(a,a_before);pd.testing.assert_frame_equal(b,b_before)
r=field_comparison.normalized_rms_difference_pct(np.array([3.,4.]),np.array([6.,8.]))
assert r['relative_to_reference_rms_pct']==100. and r['symmetric_scale_pct']==50.
assert r['reference_rms_V_per_m']==float(np.sqrt(12.5))
assert field_comparison.normalized_rms_difference_pct(np.zeros(3),np.array([0.,1e-12,-1e-12]))['relative_to_reference_rms_pct'] is None
for invalid in (b.iloc[:1],pd.concat([b,b.iloc[:1]])):
 try:field_comparison.merge_complete_samples(a,invalid,keys=['id'],left_label='A',right_label='B')
 except ValueError:pass
 else:raise AssertionError('incomplete/duplicate coverage accepted')
print(json.dumps({'status':'PASS','origin':str(origin)}))
"""
field_arguments=[sys.executable,'-I','-B','-c',field_child,json.dumps([str(path) for path in blocked_source_roots])]
field_run=subprocess.run(field_arguments,cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
assert field_run.returncode==0,field_run.stdout+field_run.stderr
field_report=json.loads(field_run.stdout)
field_path=pathlib.Path(field_report['origin']);field_bytes=field_path.read_bytes()
field_held=field_path.with_suffix('.field-comparison-held');assert not field_held.exists()
with temporarily_hide_selected(field_path, field_held):
    field_missing=subprocess.run(field_arguments,cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
    assert field_missing.returncode!=0 and 'ModuleNotFoundError' in field_missing.stderr and 'field_comparison' in field_missing.stderr,field_missing.stderr
assert field_path.read_bytes()==field_bytes
missing_rejected.append('field_comparison')
print('INSTALLED_FIELD_COMPARISON=PASS')# FIELD_COMPARISON_INSTALLED_END


# Provider-specific recorded analysis: actual explicit fixture and its unchanged protocol2 report.
from msplatform.applications import oa_focus_results as focus_analysis
focus_fixture=fixture['oa_focus_analysis']
focus_actual=focus_analysis.analyze(pathlib.Path(focus_fixture['events']),
    pathlib.Path(focus_fixture['release_receipt']),pathlib.Path(focus_fixture['campaign']),
    geometry_profile=focus_fixture['geometry_profile'])
assert focus_actual==focus_fixture['expected']
assert focus_actual['schema_version']==2 and focus_actual['focus_particle_count']==3
focus_contract=root/('focus-contract-'+sys.argv[2]+'.json')
focus_contract.write_text(json.dumps(focus_fixture['component_contract']),encoding='utf-8')
focus_output=root/('focus-analysis-'+sys.argv[2]+'.json')
focus_arguments=[sys.executable,'-I','-B','-m','msplatform.applications.oa_focus_results',
    '--events',focus_fixture['events'],'--release-receipt',focus_fixture['release_receipt'],
    '--campaign',focus_fixture['campaign'],'--component-contract',str(focus_contract),'--output',str(focus_output)]
focus_cli=subprocess.run(focus_arguments,cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30)
assert focus_cli.returncode==0,focus_cli.stdout+focus_cli.stderr
assert focus_output.read_bytes()==(json.dumps(focus_fixture['expected'],indent=2)+'\n').replace('\n',os.linesep).encode('utf-8')
focus_module=pathlib.Path(focus_analysis.__file__)
assert focus_module.is_relative_to(pathlib.Path(sysconfig.get_path('purelib')))
focus_hidden=focus_module.with_name(focus_module.name+'.missing')
focus_bytes=focus_module.read_bytes()
with temporarily_hide_selected(focus_module, focus_hidden):
    focus_missing=subprocess.run([sys.executable,'-I','-B','-m',focus_analysis.__name__],cwd=root,
        capture_output=True,text=True,encoding='utf-8',timeout=30)
    assert focus_missing.returncode!=0 and 'oa_focus_results' in focus_missing.stderr,focus_missing.stderr
assert focus_module.read_bytes()==focus_bytes
missing_rejected.append('oa_focus_analysis')
print('INSTALLED_OA_FOCUS_ANALYSIS=PASS')

# Synthetic source materialization; actual installed asset, header and support verification.
from msplatform.applications import static_field_binding as installed_collision
collision_module=pathlib.Path(installed_collision.__file__).resolve()
assert collision_module.is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve())
assert all(not collision_module.is_relative_to(path) for path in blocked_source_roots)
collision_fixture=fixture['collision_overlay_probe']
collision_input=root/('collision-overlay-fixture-'+sys.argv[2]+'.json')
collision_input.write_text(json.dumps(collision_fixture),encoding='utf-8')
collision_input_bytes=collision_input.read_bytes()
collision_child=r"""
import copy, hashlib, importlib, json, os, pathlib, struct, sys, sysconfig
from unittest.mock import patch
blocked=[pathlib.Path(value).resolve() for value in json.loads(sys.argv[1])]
def reject_author(event, values):
    if event=='open' and values and isinstance(values[0],(str,bytes,os.PathLike)):
        path=pathlib.Path(os.fsdecode(values[0])).resolve()
        if any(path.is_relative_to(source) for source in blocked): raise AssertionError('author source read: '+str(path))
sys.addaudithook(reject_author)
collision=importlib.import_module('msplatform.applications.static_field_binding')
collision_header=importlib.import_module('msplatform.adapters.simion.collision_pa')
binding_module=importlib.import_module('msplatform.applications.static_field_binding')
purelib=pathlib.Path(sysconfig.get_path('purelib')).resolve()
assert all(pathlib.Path(module.__file__).resolve().is_relative_to(purelib) for module in (collision,collision_header,binding_module))
assert not hasattr(collision,'collision_pa_header')
assert not hasattr(binding_module,'scalar_binding_problem')
fixture=json.loads(pathlib.Path(sys.argv[2]).read_text(encoding='utf-8')); assert fixture['fixture_kind']=='synthetic_stubbed_materialization_actual_asset_verifier'
selected=fixture['binding']; source=fixture['source']; root=pathlib.Path(fixture['root'])
def inventory():
    return {str(path.relative_to(root)):(path.stat().st_size,hashlib.sha256(path.read_bytes()).hexdigest())
            for path in root.rglob('*') if path.is_file()}
before=inventory()
pa=pathlib.Path(selected['instances'][-1]['pa_path'])
header=collision_header.collision_pa_header(pa)
assert header.raw_mirror & 7==1 and header.raw_mirror & collision_header.COLLISION_NOTREFINABLE_FLAG
plan=json.loads(pathlib.Path(selected['collision_overlay']['patch_plan_path']).read_text(encoding='utf-8'))
collision.verify_collision_overlay_support(source,plan)
with patch.object(binding_module,'_load_native_materialized',return_value=source):
    binding_module.verify_joint_asset_records(selected)
    original=pa.read_bytes()
    for label,flags in (('wrong_mirror',collision_header.COLLISION_NOTREFINABLE_FLAG),('refinable',1)):
        try:
            changed=bytearray(original); struct.pack_into('<i',changed,28,flags); pa.write_bytes(changed)
            candidate=copy.deepcopy(selected)
            candidate['instances'][-1]['record']['bytes']=len(changed)
            candidate['instances'][-1]['record']['sha256']=hashlib.sha256(changed).hexdigest()
            try:
                binding_module.verify_joint_asset_records(candidate)
            except ValueError as error:
                assert str(error)=='collision overlay PA grid/symmetry differs',(label,str(error))
            else:
                raise AssertionError(label+' accepted')
        finally:
            pa.write_bytes(original)
        assert inventory()==before,label
assert inventory()==before
print('INSTALLED_COLLISION_OVERLAY=PASS fixture_stubbed_materialization actual_asset_verifier wrong_mirror refinable')
"""
collision_args=[sys.executable,'-I','-B','-X','utf8','-c',collision_child,
    json.dumps([str(path) for path in blocked_source_roots]),str(collision_input)]
collision_result=subprocess.run(collision_args,cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
assert collision_result.returncode==0 and 'INSTALLED_COLLISION_OVERLAY=PASS' in collision_result.stdout,collision_result.stdout+collision_result.stderr
collision_held=collision_module.with_name(collision_module.name+'.missing')
collision_bytes=collision_module.read_bytes()
assert not collision_held.exists()
with temporarily_hide_selected(collision_module, collision_held):
    collision_missing=subprocess.run(collision_args,cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
    assert collision_missing.returncode!=0 and "No module named 'msplatform.applications.static_field_binding'" in collision_missing.stderr,collision_missing.stderr
assert collision_module.read_bytes()==collision_bytes
assert collision_input.read_bytes()==collision_input_bytes
missing_rejected.append('collision_overlay')
print('INSTALLED_COLLISION_OVERLAY=PASS')


# The old project capture is a software fixture, not a native SIMION qualification.
from msplatform.analysis import detector_census
from msplatform.adapters.simion import detector_census as simion_detector_census
assert installed_missing_module('msplatform.backends.simion.detector_census')
assert not (installed_purelib/'msplatform/adapters/simion/resources/run_n100_transport.ps1').exists()
census_module=pathlib.Path(detector_census.__file__).resolve()
simion_census_module=pathlib.Path(simion_detector_census.__file__).resolve()
for module_path in (census_module,simion_census_module):
    assert module_path.is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve())
    assert all(not module_path.is_relative_to(source) for source in blocked_source_roots)
census_work=root/('detector-census-'+sys.argv[2])
census_work.mkdir()
census_fixture=fixture['detector_census_old_witness']
for census_entry in census_fixture['inputs']:
    census_raw=census_entry['text'].encode('utf-8')
    assert hashlib.sha256(census_raw).hexdigest()==census_entry['sha256']
    (census_work/census_entry['name']).write_bytes(census_raw)
census_expected=census_work/'expected.json'
census_expected.write_text(json.dumps(census_fixture),encoding='utf-8')
census_child=r"""
import copy,hashlib,importlib,json,os,pathlib,sys,sysconfig
work=pathlib.Path(sys.argv[1]); blocked=[pathlib.Path(p).resolve() for p in json.loads(sys.argv[2])]
def reject(event,values):
    if event=='open' and values and isinstance(values[0],(str,bytes,os.PathLike)):
        path=pathlib.Path(os.fsdecode(values[0])).resolve()
        if any(path.is_relative_to(source) for source in blocked): raise AssertionError('author source read: '+str(path))
sys.addaudithook(reject)
module=importlib.import_module('msplatform.analysis.detector_census')
reader=importlib.import_module('msplatform.adapters.simion.detector_census')
from msplatform.compute.api import calculate
from msplatform.inputs.oa_simion_detector import SimionDetectorAnalysisRequest
assert importlib.util.find_spec('msplatform.compute.oa_simion_detector') is None
for imported in (module,reader):
    assert pathlib.Path(imported.__file__).resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve())
fixture=json.loads((work/'expected.json').read_text(encoding='utf-8'))
inputs={entry['name']:entry['sha256'] for entry in fixture['inputs']}
def check_inputs():
    assert all(hashlib.sha256((work/name).read_bytes()).hexdigest()==digest for name,digest in inputs.items())
check_inputs()
for name,old in fixture['cases'].items():
    log=work/(name+'.log'); ion=work/'particles.ion'
    allow=name not in ('zero_variance','computed','radius','no_crossings_strict')
    radius=0.0 if name=='bad_radius' else 1.0
    try:
        initial,crossings=reader.read_detector_census(log,ion,allow_incomplete_census=allow)
        table,summary=module.analyze_detector_census(initial,crossings,log_path=log,ion_path=ion,
            mode='test',distribution='fixed',detector_radius_mm=radius,allow_incomplete_census=allow)
    except Exception as error:
        assert 'exception_type' in old,(name,str(error))
        assert type(error).__module__+'.'+type(error).__qualname__==old['exception_type']
        assert str(error)==old['message'].replace('<EVENT_LOG>',str(log)),(name,str(error),old['message'])
    else:
        assert 'summary' in old,name
        expected=copy.deepcopy(old['summary'])
        assert expected['Log']=='<EVENT_LOG>'; expected['Log']=str(log)
        observation=expected['analysis_metadata']['observation']
        assert observation['source_ion_file']=='<SOURCE_ION>' and observation['event_log']=='<EVENT_LOG>'
        observation['source_ion_file']=str(ion); observation['event_log']=str(log)
        assert summary==expected,name
        csv=table.to_csv(index=False).encode('utf-8')
        assert csv==old['csv_text'].encode('utf-8') and hashlib.sha256(csv).hexdigest()==old['csv_sha256'],name
        assert list(table.columns)==old['columns'] and [str(value) for value in table.dtypes]==old['dtypes'],name
        if name=='computed':
            before=set(work.iterdir())
            result=calculate(SimionDetectorAnalysisRequest(log,ion,'test','fixed',radius,allow))
            assert result['summary']==expected
            assert result['particles'].equals(table)
            assert set(work.iterdir())==before
    check_inputs()
print('INSTALLED_DETECTOR_CENSUS=PASS')
"""
census_args=[sys.executable,'-I','-B','-X','utf8','-c',census_child,str(census_work),json.dumps([str(path) for path in blocked_source_roots])]
census_result=subprocess.run(census_args,cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
assert census_result.returncode==0 and 'INSTALLED_DETECTOR_CENSUS=PASS' in census_result.stdout,census_result.stdout+census_result.stderr
for module_path,module_name in ((census_module,'msplatform.analysis.detector_census'),
                                (simion_census_module,'msplatform.adapters.simion.detector_census')):
    census_held=module_path.with_name(module_path.name+'.missing')
    census_module_bytes=module_path.read_bytes()
    assert not census_held.exists()
    with temporarily_hide_selected(module_path, census_held):
        census_missing=subprocess.run(census_args,cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
        assert census_missing.returncode!=0 and f"No module named '{module_name}'" in census_missing.stderr,census_missing.stderr
    assert module_path.read_bytes()==census_module_bytes
for census_entry in census_fixture['inputs']:
    assert hashlib.sha256((census_work/census_entry['name']).read_bytes()).hexdigest()==census_entry['sha256']
missing_rejected.append('detector_census')
print('INSTALLED_DETECTOR_CENSUS=PASS')


# Exact archived OA-to-MR receipt is data only; the old writer is unavailable.
from msplatform.applications import historical_oa_focus_receipt as oa_mr_receipt
receipt_fixture=fixture['oa_mr_runtime_receipt']
receipt_module=pathlib.Path(oa_mr_receipt.__file__).resolve()
assert receipt_module.is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve())
assert hashlib.sha256(receipt_module.read_bytes()).hexdigest()==receipt_fixture['implementation_sha256']
receipt_manifest=pathlib.Path(receipt_fixture['manifest'])
receipt_source=pathlib.Path(receipt_fixture['receipt'])
receipt_originals={p:p.read_bytes() for p in (receipt_manifest,receipt_source,pathlib.Path(receipt_fixture['config']))}
receipt_guard=r"""
import json,pathlib,sys
from msplatform.applications.historical_oa_focus_receipt import read_historical_oa_mr_receipt
def forbid_native(event,args):
 if event=='subprocess.Popen':raise AssertionError('historical receipt launched a process')
sys.addaudithook(forbid_native)
result=read_historical_oa_mr_receipt(source_manifest=pathlib.Path(sys.argv[1]))
print(json.dumps(result,sort_keys=True))
"""
receipt_command=[sys.executable,'-I','-B','-X','utf8','-c',receipt_guard,str(receipt_manifest)]
receipt_read=subprocess.run(receipt_command,cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
assert receipt_read.returncode==0,receipt_read.stdout+receipt_read.stderr
receipt_result=json.loads(receipt_read.stdout)
assert receipt_result['original_receipt']==receipt_fixture['expected']
assert receipt_result['role']=='historical_oa_mr_receipt_evidence'
assert receipt_result['interpretation']=='historical_only_referenced_payloads_not_verified'
assert receipt_originals=={p:p.read_bytes() for p in receipt_originals}
for receipt_bad_path,receipt_bad_bytes in (
    (receipt_source,receipt_originals[receipt_source]+b'tamper'),
    (receipt_manifest,json.dumps(dict(json.loads(receipt_originals[receipt_manifest]),status='failed')).encode('utf-8'))):
    try:
        receipt_bad_path.write_bytes(receipt_bad_bytes)
        rejected=subprocess.run(receipt_command,cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
        assert rejected.returncode!=0,rejected.stdout+rejected.stderr
    finally:receipt_bad_path.write_bytes(receipt_originals[receipt_bad_path])
receipt_held=receipt_module.with_name(receipt_module.name+'.missing')
receipt_module_bytes=receipt_module.read_bytes()
assert not receipt_held.exists()
with temporarily_hide_selected(receipt_module, receipt_held):
    receipt_missing=subprocess.run(receipt_command,cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
    assert receipt_missing.returncode!=0 and 'msplatform.applications.historical_oa_focus_receipt' in receipt_missing.stderr,receipt_missing.stderr
assert receipt_module.read_bytes()==receipt_module_bytes
assert receipt_originals=={p:p.read_bytes() for p in receipt_originals}
assert installed_missing_module('msplatform.workflows.oa_focus_mr_runtime_receipt')
assert installed_missing_module('msplatform.workflows.historical_oa_focus_receipt')
missing_rejected.append('historical_oa_focus_receipt')
print('INSTALLED_HISTORICAL_OA_MR_RECEIPT=PASS')


for label, missing_path, action in (
    ('comsol_launcher', comsol_resource_path('run_comsol_r2025b.ps1'), lambda:comsol_resource_path('run_comsol_r2025b.ps1')),
    ('ei_builder', comsol_resource_path('ms_stage1_ei_source.m'), lambda:comsol_resource_path('ms_stage1_ei_source.m')),
    ('wehnelt_builder', comsol_resource_path('build_wehnelt_model.m'), lambda:comsol_resource_path('build_wehnelt_model.m')),
    ('example', example_path, lambda:example_api.load_example_document('rf_split_oatof_native_small_v1')),
    ('gem', gem_template_path('reflectron'), lambda:compile_assembly_geometry(split_assembly,
        numerics=split_study['numerics']['geometry'],split_facts=split_facts)),
    ('powershell', resource_path('process_owner.ps1'), lambda:resource_path('process_owner.ps1')),
    ('lua', native_resource_path('build_geometry_iob.lua'), lambda:native_resource_path('build_geometry_iob.lua')),
    ('paired_pulse_lua', native_resource_path('paired_accelerator_pulse.lua'), lambda:native_resource_path('paired_accelerator_pulse.lua')),
    ('execution_lua', resource_path('native_run_path.lua'), lambda:resource_path('native_run_path.lua')),
    ('policy', resource_path('host_resource_policy.json'), lambda:resource_path('host_resource_policy.json')),
    ('structural_seed', structural_seed_path(4), lambda:structural_seed_path(4)),
):
    assert missing_path.resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve())
    hidden_path = missing_path.with_name(missing_path.name+'.missing')
    with temporarily_hide_selected(missing_path, hidden_path):
        try: action()
        except FileNotFoundError: missing_rejected.append(label)
        else: raise AssertionError('missing installed resource accepted: ' + label)
workflow_schema = machine_contracts.SCHEMA_DIR/'canonical_clock_authority.schema.json'
hidden_workflow_schema = workflow_schema.with_name(workflow_schema.name+'.missing')
with temporarily_hide_selected(workflow_schema, hidden_workflow_schema):
    import subprocess
    failed = subprocess.run([sys.executable,'-I','-c',
        "import sys;from msplatform.inputs.tracing_author import read_trace_author;read_trace_author(sys.argv[1])",
        fixture['single_reflection_workflow'][0]['author']], cwd=root,capture_output=True,timeout=30)
    failed_output = (failed.stdout+failed.stderr).decode('utf-8',errors='backslashreplace')
    assert failed.returncode != 0 and workflow_schema.name in failed_output, failed_output
    missing_rejected.append('native_recipe_clock_schema')
schema_path = machine_contracts.SCHEMA_DIR/'multipole_design_request_v4.schema.json'
hidden_schema = schema_path.with_name(schema_path.name+'.missing')
with temporarily_hide_selected(schema_path, hidden_schema):
    import subprocess
    failed = subprocess.run([sys.executable,'-I','-c',
        "from msplatform import components as component_api, examples as example_api; component_api.resolve_component(example_api.load_example_document('rf_split_oatof_native_small_v1')['component_requests']['multipole'])"],
        cwd=root, capture_output=True, timeout=30)
    failed_output = (failed.stdout+failed.stderr).decode('utf-8', errors='backslashreplace')
    assert failed.returncode != 0 and schema_path.name in failed_output, failed_output
    missing_rejected.append('schema')
for name,module in tuple(sys.modules.items()):
    if name.startswith('msplatform.') and getattr(module,'__file__',None):
        origin = pathlib.Path(module.__file__).resolve()
        assert origin.is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve()), (name,origin)
        origins[name] = str(origin)
# Actual canonical manifest CLI policy/projection, outside author roots.
from msplatform.execution import manifest_publication, manifest_verification
from msplatform.execution.retention import retention_api as generic_retention_api
from msplatform.adapters.simion.native_completion import retention_api as native_retention_api
manifest_run = root/('manifest-policy-'+sys.argv[2])
(manifest_run/'logs').mkdir(parents=True)
manifest_trace = manifest_run/'logs/simion__batch01.trace.log'
manifest_trace.write_text('status,Fly completed.\n',encoding='utf-8')
(manifest_run/'retention_actions.json').write_text(json.dumps(dict(schema_version=1,role='artifact_retention_actions',retention_class='compact',status='complete',preserved=[dict(path='logs/simion__batch01.trace.log',bytes=manifest_trace.stat().st_size,retention_role='dense_trajectory',action='retained_completed_native_trace_for_recovery')])),encoding='utf-8')
manifest_config=manifest_run/'run_config.json'
manifest_config.write_text(json.dumps(dict(schema_version=2,run_id='20261110_120000__test__python__installed-manifest',project='installed_fixture',mode='test',inputs={},artifact_retention=dict(policy_version=1,**{'class':'compact'},reason=None))),encoding='utf-8')
try:
    manifest_publication.publish_run_manifest(manifest_config,'failed',retention_api=generic_retention_api)
except ValueError as error:
    assert 'explicit completion policy' in str(error)
else: raise AssertionError('generic policy accepted native recovery')
assert not (manifest_run/'run_manifest.json').exists()
manifest_publication.publish_run_manifest(manifest_config,'failed',retention_api=native_retention_api,output_paths=[manifest_trace])
manifest_cli='from msplatform.execution.manifest_verification import main; from msplatform.adapters.simion.native_completion import retention_api; main(retention_api=retention_api)'
manifest_verified=subprocess.run([sys.executable,'-I','-c',manifest_cli,str(manifest_run/'run_manifest.json'),'--require-status','failed'],cwd=root,capture_output=True,text=True,timeout=30)
assert manifest_verified.returncode==0 and 'SCOPE=full' in manifest_verified.stdout,manifest_verified.stderr
manifest_projected=subprocess.run([sys.executable,'-I','-c',manifest_cli,str(manifest_run/'run_manifest.json'),'--require-status','failed','--consumer-projection-id','installed_fixture_v1','--consumed-output',str(manifest_trace)],cwd=root,capture_output=True,text=True,timeout=30)
assert manifest_projected.returncode==0 and 'SCOPE=consumer_projection' in manifest_projected.stdout,manifest_projected.stderr
manifest_trace.write_text('status,Fly completEd.\n',encoding='utf-8')
manifest_rejected=subprocess.run([sys.executable,'-I','-c',manifest_cli,str(manifest_run/'run_manifest.json'),'--require-status','failed'],cwd=root,capture_output=True,text=True,timeout=30)
assert manifest_rejected.returncode!=0 and 'SHA-256 changed' in manifest_rejected.stderr,manifest_rejected.stderr
manifest_module=pathlib.Path(manifest_verification.__file__)
manifest_hidden=manifest_module.with_name(manifest_module.name+'.missing')
with temporarily_hide_selected(manifest_module, manifest_hidden):
    missing_manifest=subprocess.run([sys.executable,'-I','-c',manifest_cli,str(manifest_run/'run_manifest.json'),'--require-status','failed'],cwd=root,capture_output=True,text=True,timeout=30)
    assert missing_manifest.returncode!=0 and 'manifest_verification' in missing_manifest.stderr,missing_manifest.stderr
missing_rejected.append('manifest_verification')

# Actual installed run-path owner, independent of checkout defaults and PATH.
from msplatform.execution.run_paths import project_run_path
from msplatform.execution.resources import resource_path as execution_resource_path
assert project_run_path(root/'run/input.lua', root/'run', root/'alias') == str(root/'alias/input.lua')
assert project_run_path(root/'external.lua', root/'run', root/'alias') == str(root/'external.lua')
path_resource = execution_resource_path('run_paths.ps1')
assert path_resource.is_relative_to(pathlib.Path(sysconfig.get_path('purelib')))
hidden_path_resource = path_resource.with_name(path_resource.name+'.missing')
with temporarily_hide_selected(path_resource, hidden_path_resource):
    try: execution_resource_path('run_paths.ps1')
    except FileNotFoundError: missing_rejected.append('run_paths_ps')
    else: raise AssertionError('missing installed run-path resource supplemented')
if os.name == 'nt':
    path_pwsh = pathlib.Path(fixture['native_path_powershell'])
    assert path_pwsh.is_absolute() and path_pwsh.is_file()
    path_script = root/('installed-paths-'+sys.argv[2]+'.ps1')
    path_script.write_text(r"""param($Resource,$Root,$Python)
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
. $Resource
$deep=Join-Path (Join-Path (Join-Path $Root ('a'*90)) ('b'*90)) ('c'*90)
$file=Join-Path $deep 'inputs/control.lua'
New-Item -ItemType Directory -Path (Split-Path -Parent $file) -Force|Out-Null
[IO.File]::WriteAllText($file,'installed control input')
$package=[pscustomobject]@{artifact_run_dir=$deep;run_dir=$deep;execution_alias=$null;execution_path_capacity=$null;python=$Python;path_context=[pscustomobject]@{execution_root=(Join-Path $Root 'exec');artifact_root=(Join-Path $Root 'payload');host_resource_state_path=(Join-Path $Root 'unchanged-ledger.sqlite3')}}
try{
 $context=Get-RunNativeExecutionContext -Package $package -Paths @($file) -Tool 'installed fixture'
 if([IO.File]::ReadAllText($context.projected_paths[0])-cne'installed control input'){throw 'Installed path input changed'}
 if($context.environment.MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH-cne$package.path_context.host_resource_state_path){throw 'Installed path ledger changed'}
 if(Test-Path -LiteralPath $package.path_context.host_resource_state_path){throw 'Path projection created a ledger'}
}finally{if($null-ne$package.execution_alias){Remove-ManagedExecutionAlias -ExecutionAlias $package.execution_alias -TargetDirectory $deep}}
if(-not(Test-Path -LiteralPath $file)){throw 'Installed path cleanup removed input'}
""", encoding='utf-8')
    path_args=[str(path_pwsh),'-NoProfile','-File',str(path_script),str(path_resource),str(root/('path-study-'+sys.argv[2])),sys.executable]
    actual_paths=subprocess.run(path_args,cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30)
    assert actual_paths.returncode==0,actual_paths.stdout+actual_paths.stderr
    from msplatform.execution import run_paths as installed_paths
    python_path_resource=pathlib.Path(installed_paths.__file__)
    hidden_python_path=python_path_resource.with_name(python_path_resource.name+'.missing')
    with temporarily_hide_selected(python_path_resource, hidden_python_path):
        missing_paths=subprocess.run(path_args,cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30)
        assert missing_paths.returncode!=0 and 'Selected run-path Python resource is missing' in missing_paths.stderr,missing_paths.stdout+missing_paths.stderr
    missing_rejected.append('run_paths_python')

# FROZEN_EXECUTOR_INSTALLED_BEGIN
# Initial installed bootstrap is trusted; only the subsequent selected copy is
# verified before dot-source by the existing public package assertion.
frozen_executor=execution_resource_path('frozen_python_package.ps1')
assert frozen_executor.resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve())
frozen_executor_original=frozen_executor.read_bytes()
frozen_executor_hidden=frozen_executor.with_name(frozen_executor.name+'.missing-test-held')
assert not frozen_executor_hidden.exists()
with temporarily_hide_selected(frozen_executor, frozen_executor_hidden):
    try:execution_resource_path('frozen_python_package.ps1')
    except FileNotFoundError:missing_rejected.append('frozen_executor_resource')
    else:raise AssertionError('missing installed frozen executor supplemented')
assert frozen_executor.read_bytes()==frozen_executor_original
if os.name=='nt':
    frozen_root=root/('selected-executor-'+sys.argv[2])
    frozen_root.mkdir()
    frozen_code=frozen_root/'code'
    frozen_code.mkdir()
    # Real installed canonical core, selected/frozen by existing public primitives.
    # Keep src/msplatform inventory topology and its automatic required-origin guard.
    from msplatform.execution.inputs import enumerate_python_sources
    from msplatform.io.manifest_records import freeze_file
    frozen_purelib=pathlib.Path(sysconfig.get_path('purelib')).resolve()
    frozen_sources=enumerate_python_sources(frozen_purelib,package_roots=['msplatform'],
        resource_suffixes=['.json','.ps1','.lua','.gem','.m','.iob','.pa0','.pa'])
    assert 'msplatform/__init__.py' in frozen_sources
    assert 'msplatform/execution/resources/frozen_python_package.ps1' in frozen_sources
    frozen_records=[]
    for frozen_relative in frozen_sources:
        frozen_target=frozen_code/'src'/frozen_relative
        frozen_target.parent.mkdir(parents=True,exist_ok=True)
        frozen_record=freeze_file(frozen_purelib/frozen_relative,frozen_target,
            retention_classifier=lambda _path,**_options:'required_evidence')
        frozen_records.append(dict(path=frozen_record['path'],
            relative_path='src/'+frozen_relative,sha256=frozen_record['sha256'].upper()))
    frozen_selected=frozen_code/'src/msplatform/execution/resources/frozen_python_package.ps1'
    assert frozen_selected.read_bytes()==frozen_executor_original
    frozen_prefix='OWNED_STDOUT_MARKER\n\n\u4e2d\u6587 trailing  \n\n'.encode('utf-8')
    frozen_expected=frozen_prefix+'unicode printed: \u8d28\u8c31'.encode('utf-8')
    frozen_analyzer=frozen_code/'owned_analyzer.py'
    frozen_analyzer.write_text(
        "import pathlib,sys\n"
        "sys.stdout.buffer.write(bytes.fromhex("+repr(frozen_prefix.hex())+"))\n"
        "sys.stdout.flush()\n"
        "print('unicode printed: \u8d28\u8c31',end='',flush=True)\n"
        "print('OWNED_STDERR_MARKER',file=sys.stderr,flush=True)\n"
        "pathlib.Path(sys.argv[2]).write_text(str(pathlib.Path(__file__).resolve()),encoding='utf-8')\n"
        "raise SystemExit(int(sys.argv[1]))\n",encoding='utf-8')
    frozen_records.append(dict(path=str(frozen_analyzer),relative_path='owned_analyzer.py',
        sha256=hashlib.sha256(frozen_analyzer.read_bytes()).hexdigest().upper()))
    frozen_package=dict(code_root=str(frozen_code),
        package_roots=[str(frozen_code/'src'),str(frozen_code)],files=frozen_records)
    frozen_package_path=frozen_root/'package.json'
    frozen_package_path.write_text(json.dumps(frozen_package),encoding='utf-8')
    frozen_report=frozen_root/'report.json'
    frozen_driver=frozen_root/'driver.ps1'
    frozen_driver.write_text(r"""param($Bootstrap,$Selected,$PackagePath,$Python,$Root,$Report,$ForbiddenJson)
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
# Explicit installed bootstrap is trusted, not represented as prehashed execution.
. $Bootstrap
$package=Get-Content -LiteralPath $PackagePath -Raw|ConvertFrom-Json
Assert-FrozenPythonPackage -Package $package
. $Selected
foreach($name in @('Assert-FrozenPythonPackage','Invoke-IsolatedFrozenPythonModule')){
 if((Get-Command $name).ScriptBlock.File-cne$Selected){throw 'Selected executor origin differs'}
}
$forbidden=@($ForbiddenJson|ConvertFrom-Json)
$origin=Join-Path $Root 'probe.origin'
$probe=Invoke-IsolatedFrozenPythonModule -Python $Python -Package $package -Module owned_analyzer -Arguments @('0',$origin) -RequiredModuleNames @('owned_analyzer') -ForbiddenRoots $forbidden -ProbeOnly
if($probe.module_invoked-or(Test-Path -LiteralPath $origin)){throw 'Probe executed analyzer'}
if(-not$probe.python_no_user_site){throw 'User site enabled'}
$rows=@()
foreach($code in @(0,7)){
 $stdout=Join-Path $Root "$code.stdout";$origin=Join-Path $Root "$code.origin"
 $threw=$false;$exitCode=$null;$message='';$trim=$null
 try{
  $r=Invoke-IsolatedFrozenPythonModule -Python $Python -Package $package -Module owned_analyzer -Arguments @([string]$code,$origin) -RequiredModuleNames @('owned_analyzer') -ForbiddenRoots $forbidden -StdoutPath $stdout
  $trim=$r.module_stdout
 }catch{$threw=$true;$exitCode=$_.Exception.Data['exit_code'];$message=$_.Exception.Message}
 Assert-FrozenPythonPackage -Package $package
 $rows+=@{code=$code;threw=$threw;exit_code=$exitCode;message=$message;trim=$trim;origin=[IO.File]::ReadAllText($origin);stdout_hex=[Convert]::ToHexString([IO.File]::ReadAllBytes($stdout))}
}
$defaultOrigin=Join-Path $Root 'default.origin'
$default=Invoke-IsolatedFrozenPythonModule -Python $Python -Package $package -Module owned_analyzer -Arguments @('0',$defaultOrigin) -RequiredModuleNames @('owned_analyzer') -ForbiddenRoots $forbidden
$analyzer=Join-Path $package.code_root 'owned_analyzer.py';$original=[IO.File]::ReadAllBytes($analyzer)
$tamperOrigin=Join-Path $Root 'tamper.origin';$tamperRejected=$false
try{
 [IO.File]::AppendAllText($analyzer,"`n# changed")
 try{Invoke-IsolatedFrozenPythonModule -Python $Python -Package $package -Module owned_analyzer -Arguments @('0',$tamperOrigin) -ForbiddenRoots $forbidden|Out-Null}
 catch{if($_.Exception.Message-like'Frozen Python dependency hash differs:*'){$tamperRejected=$true}else{throw}}
}finally{[IO.File]::WriteAllBytes($analyzer,$original)}
if(-not$tamperRejected-or(Test-Path -LiteralPath $tamperOrigin)){throw 'Tampered package executed'}
Assert-FrozenPythonPackage -Package $package
@{rows=$rows;default_trim=$default.module_stdout;probe_modules=$probe.frozen_modules;tamper_rejected=$tamperRejected}|ConvertTo-Json -Depth 8|Set-Content -LiteralPath $Report -Encoding utf8NoBOM
""",encoding='utf-8')
    frozen_pwsh=pathlib.Path(fixture['native_path_powershell'])
    frozen_result=subprocess.run([str(frozen_pwsh),'-NoProfile','-NonInteractive','-File',str(frozen_driver),
        str(frozen_executor),str(frozen_selected),str(frozen_package_path),sys.executable,str(frozen_root),
        str(frozen_report),json.dumps([str(p) for p in blocked_source_roots])],cwd=root,
        capture_output=True,text=True,encoding='utf-8',timeout=120,check=False)
    assert frozen_result.returncode==0,frozen_result.stdout+frozen_result.stderr
    frozen_proof=json.loads(frozen_report.read_text(encoding='utf-8-sig'))
    assert frozen_proof['tamper_rejected'] is True
    # PowerShell's no-sink Out-String uses platform newlines; raw sinks stay byte-exact.
    frozen_default_expected=frozen_expected.decode('utf-8').strip().replace('\n',os.linesep)
    assert frozen_proof['default_trim']==frozen_default_expected, (repr(frozen_proof['default_trim']),repr(frozen_default_expected))
    frozen_probe_origins={row['name']:pathlib.Path(row['origin']).resolve()
                          for row in frozen_proof['probe_modules']}
    assert frozen_probe_origins['owned_analyzer']==frozen_analyzer.resolve()
    assert frozen_probe_origins['msplatform']==(frozen_code/'src/msplatform/__init__.py').resolve()
    for frozen_row in frozen_proof['rows']:
        assert bytes.fromhex(frozen_row['stdout_hex'])==frozen_expected
        assert pathlib.Path(frozen_row['origin'])==frozen_analyzer
        assert frozen_row['threw']==(frozen_row['code']!=0)
        if frozen_row['code']==7:
            assert frozen_row['exit_code']==7 and 'exit code 7' in frozen_row['message']
        else:assert frozen_row['trim']==frozen_expected.decode('utf-8').strip()
    assert 'OWNED_STDERR_MARKER' in frozen_result.stderr
    frozen_missing_driver=frozen_root/'missing.ps1'
    frozen_missing_driver.write_text(r"""param($Selected)
$ErrorActionPreference='Stop'
if(-not(Test-Path -LiteralPath $Selected -PathType Leaf)){throw "Selected frozen Python execution resource is missing: $Selected"}
. $Selected
throw 'Missing selected resource accepted'
""",encoding='utf-8')
    frozen_selected_hidden=frozen_selected.with_name(frozen_selected.name+'.held')
    with temporarily_hide_selected(frozen_selected, frozen_selected_hidden):
        frozen_missing=subprocess.run([str(frozen_pwsh),'-NoProfile','-NonInteractive','-File',
            str(frozen_missing_driver),str(frozen_selected)],cwd=root,capture_output=True,text=True,
            encoding='utf-8',timeout=30,check=False)
        assert frozen_executor.is_file()
        assert frozen_missing.returncode!=0 and 'Selected frozen Python execution resource is missing' in frozen_missing.stderr,frozen_missing.stderr
    for frozen_entry in frozen_package['files']:
        assert hashlib.sha256(pathlib.Path(frozen_entry['path']).read_bytes()).hexdigest().upper()==frozen_entry['sha256']
    missing_rejected.append('selected_frozen_executor')
print('INSTALLED_SELECTED_FROZEN_EXECUTOR=PASS')
# FROZEN_EXECUTOR_INSTALLED_END

# RF_IP_INSTALL_PROBE_BEGIN
rfconv_probe = fixture['rf_convergence']
rfconv_child = r"""import csv,importlib.abc,json,os,pathlib,sys,sysconfig
q=json.load(sys.stdin)
blocked=[pathlib.Path(p).resolve() for p in q['blocked']]
def deny(event,args):
 if event=='open' and args and isinstance(args[0],(str,bytes)):
  p=pathlib.Path(os.fsdecode(args[0])).resolve()
  if any(p.is_relative_to(b) for b in blocked):raise AssertionError('author path accessed')
sys.addaudithook(deny)
class DenyRepo(importlib.abc.MetaPathFinder):
 def find_spec(self,fullname,path=None,target=None):
  if fullname.split('.')[0] in {'common','projects','integrations'}:raise AssertionError('author import '+fullname)
sys.meta_path.insert(0,DenyRepo())
from msplatform.applications import rf_numerical_convergence
root=pathlib.Path(sysconfig.get_path('purelib')).resolve()
assert pathlib.Path(rf_numerical_convergence.__file__).resolve()==root/'msplatform/applications/rf_numerical_convergence.py'
first,second=map(pathlib.Path,q['manifests'])
data={name:pathlib.Path(path) for name,path in q['data'].items()}
compared=rf_numerical_convergence.compare_recorded_runs(first,second,data['contract'],data['policy'],
 comsol_numerics=data['comsol_numerics'],simion_numerics=data['simion_numerics'])
pathlib.Path(q['output']).write_text(json.dumps(compared['result']),encoding='utf-8')
with pathlib.Path(q['census']).open('w',encoding='utf-8',newline='') as stream:
 writer=csv.DictWriter(stream,fieldnames=compared['census_fields']);writer.writeheader();writer.writerows(compared['census_rows'])
for name in ('msplatform.components.rf_multipole.paired_particle_source_bundle','msplatform.components.rf_multipole.particle_source_binding'):
 assert pathlib.Path(sys.modules[name].__file__).resolve()==root.joinpath(*name.split('.')).with_suffix('.py')
from msplatform.components.rf_multipole.particle_source_binding import resolve_binding
manifest=json.loads(pathlib.Path(q['manifest']).read_text(encoding='utf-8-sig'))
config=json.loads(pathlib.Path(manifest['run_config']['path']).read_text(encoding='utf-8-sig'))
i=config['inputs'];representation='canonical10' if q['solver']=='SIMION' else 'ion11'
binding=resolve_binding(pathlib.Path(i['particle_bundle_metadata']),pathlib.Path(i['particle_source_family']),
 pathlib.Path(i['particle_source_distribution']),pathlib.Path(i['resolved_design']),'official_100amu_2eV',100,
 representation,pathlib.Path(i['particle_table']),policy_path=pathlib.Path(q['policy']))
for field,role in (('bundle_metadata_path','particle_bundle_metadata'),('consumed_path','particle_table'),
 ('ion11_path','source_ion11'),('canonical10_path','source_canonical10')):
 assert pathlib.Path(binding[field]).resolve()==pathlib.Path(i[role]).resolve()
assert binding['representation_equivalence']=='PASS' and binding['particle_count']==100
from msplatform.components.rf_multipole.paired_particle_source_bundle import generate_bundle, load_declared_bundle_specification
rfconv_metadata_path=pathlib.Path(i['particle_bundle_metadata'])
rfconv_metadata=json.loads(rfconv_metadata_path.read_text(encoding='utf-8-sig'))
rfconv_spec=load_declared_bundle_specification(rfconv_metadata_path,pathlib.Path(i['particle_source_family']))
rfconv_generated=pathlib.Path.cwd()/'regenerated-bundle'
assert not rfconv_generated.exists()
generate_bundle(pathlib.Path(i['particle_source_family']),pathlib.Path(i['particle_source_distribution']),
 pathlib.Path(i['resolved_design']),rfconv_generated,policy_path=pathlib.Path(q['policy']),
 seed=rfconv_metadata['seed'],particle_counts=rfconv_metadata['particle_counts'],**rfconv_spec)
rfconv_bundle_root=rfconv_metadata_path.parent
rfconv_selected={p.relative_to(rfconv_bundle_root).as_posix():p.read_bytes() for p in rfconv_bundle_root.rglob('*') if p.is_file()}
rfconv_written={p.relative_to(rfconv_generated).as_posix():p.read_bytes() for p in rfconv_generated.rglob('*') if p.is_file()}
assert len(rfconv_selected)==9 and set(rfconv_written)==set(rfconv_selected)
assert rfconv_written==rfconv_selected
print('RFCONV_INSTALLED_CHILD=PASS')
"""
for rfconv_solver in ('SIMION','COMSOL'):
    rfconv_run_root=root/('rfconv-installed-'+sys.argv[2]+'-'+rfconv_solver);rfconv_run_root.mkdir()
    rfconv_out=rfconv_run_root/'result.json';rfconv_census=rfconv_run_root/'census.csv'
    rfconv_manifests=rfconv_probe['manifests'][rfconv_solver];rfconv_data=rfconv_probe['data']
    rfconv_request=dict(manifests=rfconv_manifests,data=rfconv_data,output=str(rfconv_out),census=str(rfconv_census),
        blocked=[str(p) for p in blocked_source_roots],manifest=rfconv_manifests[0],solver=rfconv_solver,policy=rfconv_data['policy'])
    rfconv_run=subprocess.run([sys.executable,'-I','-B','-c',rfconv_child],cwd=rfconv_run_root,
        input=json.dumps(rfconv_request),
        capture_output=True,text=True,encoding='utf-8',timeout=60,check=False)
    assert rfconv_run.returncode==0,rfconv_run.stdout+rfconv_run.stderr
    rfconv_actual=json.loads(rfconv_out.read_text(encoding='utf-8'));rfconv_expected=copy.deepcopy(rfconv_probe['oracle']['results'][rfconv_solver]['json'])
    for rfconv_idx,rfconv_key in enumerate(('baseline_manifest_sha256','refined_manifest_sha256')):
        rfconv_hash=hashlib.sha256(pathlib.Path(rfconv_manifests[rfconv_idx]).read_bytes()).hexdigest().upper()
        assert rfconv_actual['inputs'][rfconv_key]==rfconv_hash
        rfconv_expected['inputs'][rfconv_key]=rfconv_hash
    # The independent old witness fixes science/census and semantic source authority.
    # Byte fingerprints come from the original author bundle, not this comparison.
    rfconv_member_records=rfconv_probe['source_members']
    rfconv_metadata_digests=[]
    for rfconv_manifest_path in rfconv_manifests:
        rfconv_inputs=json.loads(pathlib.Path(rfconv_manifest_path).read_text(encoding='utf-8-sig'))['inputs']
        rfconv_metadata_record=rfconv_inputs['particle_bundle_metadata']
        rfconv_metadata_path=pathlib.Path(rfconv_metadata_record['path'])
        rfconv_metadata_bytes=rfconv_metadata_path.read_bytes()
        rfconv_metadata_digest=hashlib.sha256(rfconv_metadata_bytes).hexdigest().upper()
        assert len(rfconv_metadata_bytes)==rfconv_metadata_record['bytes'] and rfconv_metadata_digest==rfconv_metadata_record['sha256']
        rfconv_metadata_digests.append(rfconv_metadata_digest)
        for rfconv_member in rfconv_member_records.values():
            rfconv_member_bytes=(rfconv_metadata_path.parent/rfconv_member['relative_path']).read_bytes()
            assert len(rfconv_member_bytes)==rfconv_member['bytes']
            assert hashlib.sha256(rfconv_member_bytes).hexdigest().upper()==rfconv_member['sha256']
        rfconv_consumed_kind='canonical10' if rfconv_solver=='SIMION' else 'ion11'
        for rfconv_role,rfconv_kind in (('particle_table',rfconv_consumed_kind),('source_ion11','ion11'),
                                      ('source_canonical10','canonical10')):
            rfconv_record=rfconv_inputs[rfconv_role]
            rfconv_member=rfconv_member_records[rfconv_kind]
            assert pathlib.Path(rfconv_record['path']).resolve()==(rfconv_metadata_path.parent/rfconv_member['relative_path']).resolve()
            assert (rfconv_record['bytes'],rfconv_record['sha256'])==(rfconv_member['bytes'],rfconv_member['sha256'])
    assert len(set(rfconv_metadata_digests))==1
    rfconv_identity=rfconv_expected['source_identity']
    rfconv_identity['bundle_metadata_sha256']=rfconv_metadata_digests[0]
    assert rfconv_identity['ion11_sha256']==rfconv_member_records['ion11']['sha256']
    for rfconv_kind in ('canonical10','ion11'):
        rfconv_parent=rfconv_kind+'_n1000_parent'
        rfconv_old_name=rfconv_identity[rfconv_parent]['relative_path']
        if rfconv_kind=='canonical10':
            assert rfconv_old_name.endswith('.csv')
            rfconv_old_name=rfconv_old_name.removesuffix('.csv')+'.parquet'
        assert rfconv_old_name==rfconv_member_records[rfconv_parent]['relative_path']
        rfconv_identity[rfconv_parent]['relative_path']=rfconv_old_name
        rfconv_identity[rfconv_parent]['sha256']=rfconv_member_records[rfconv_parent]['sha256']
    rfconv_identity['canonical10_sha256']=rfconv_member_records['canonical10']['sha256']
    rfconv_identity.update(rfconv_probe['typed_source_identity'])
    if rfconv_solver=='SIMION':
        rfconv_identity['consumed_sha256']=rfconv_member_records['canonical10']['sha256']
        rfconv_expected['inputs']['particle_source_sha256']=rfconv_identity['consumed_sha256']
        rfconv_expected['asset_identity']['pa_core_inventory']=rfconv_probe['pa_inventory']
    assert rfconv_actual==rfconv_expected, sorted(key for key in set(rfconv_actual)|set(rfconv_expected)
        if rfconv_actual.get(key)!=rfconv_expected.get(key))
    assert rfconv_census.read_bytes()==bytes.fromhex(rfconv_probe['oracle']['results'][rfconv_solver]['census_hex'])
rfconv_manifest=json.loads(pathlib.Path(rfconv_manifests[0]).read_text(encoding='utf-8-sig'))
rfconv_consumed=pathlib.Path(rfconv_manifest['inputs']['particle_table']['path']);rfconv_bytes=rfconv_consumed.read_bytes()
rfconv_alias_records={name:record for name,record in rfconv_manifest['inputs'].items()
                      if pathlib.Path(record['path']).resolve()==rfconv_consumed.resolve()}
assert rfconv_alias_records and all(int(record['bytes'])==len(rfconv_bytes) for record in rfconv_alias_records.values())
rfconv_expected_integrity_errors={f"ValueError: manifest input {name} byte count changed: {rfconv_consumed.resolve()}"
                                  for name in rfconv_alias_records}
try:
    rfconv_consumed.write_bytes(rfconv_bytes+b'\n')
    rfconv_bad=subprocess.run([sys.executable,'-I','-B','-c',rfconv_child],cwd=rfconv_run_root,
        input=json.dumps(rfconv_request),
        capture_output=True,text=True,encoding='utf-8',timeout=60,check=False)
    assert rfconv_bad.returncode!=0,rfconv_bad.stdout+rfconv_bad.stderr
    assert rfconv_bad.stderr.rstrip().splitlines()[-1] in rfconv_expected_integrity_errors,rfconv_bad.stdout+rfconv_bad.stderr
finally:rfconv_consumed.write_bytes(rfconv_bytes)
assert rfconv_consumed.read_bytes()==rfconv_bytes
rfconv_package=pathlib.Path(sysconfig.get_path('purelib'))/'msplatform'
assert not (rfconv_package/'workflows/resources/run_comparison.ps1').exists()
assert not (rfconv_package/'workflows/resources/analysis_run_lifecycle.ps1').exists()
assert (rfconv_package/'execution/resources/analysis_run_lifecycle.ps1').is_file()
rfconv_absent=subprocess.run([sys.executable,'-I','-B','-m','msplatform.workflows.rf_convergence_comparison','--help'],
    cwd=rfconv_run_root,capture_output=True,text=True,encoding='utf-8',timeout=60,check=False)
assert rfconv_absent.returncode and 'No module named' in rfconv_absent.stderr,rfconv_absent.stdout+rfconv_absent.stderr
print('INSTALLED_RF_CONVERGENCE=PASS')
ipread_child=r"""import importlib,importlib.abc,json,os,pathlib,sys,sysconfig
print('IP_READER_CHILD_START='+json.dumps(dict(pid=os.getpid(),executable=sys.executable,version=sys.version)),file=sys.stderr,flush=True)
q=json.load(sys.stdin)
blocked=[pathlib.Path(p).resolve() for p in q['blocked']]
def deny(event,args):
 if event=='open' and args and isinstance(args[0],(str,bytes)):
  p=pathlib.Path(os.fsdecode(args[0])).resolve()
  if any(p.is_relative_to(b) for b in blocked):raise AssertionError('author path accessed')
sys.addaudithook(deny)
class DenyRepo(importlib.abc.MetaPathFinder):
 def find_spec(self,fullname,path=None,target=None):
  if fullname.split('.')[0] in {'common','projects','integrations'}:raise AssertionError('author import '+fullname)
sys.meta_path.insert(0,DenyRepo())
reader=importlib.import_module('msplatform.results.ip_continuation')
assert pathlib.Path(reader.__file__).resolve()==pathlib.Path(sysconfig.get_path('purelib')).resolve()/'msplatform/results/ip_continuation.py'
try: result={'return':str(reader.native_data_directory(pathlib.Path(q['run'])))}
except Exception as error: result={'exception_type':type(error).__module__+'.'+type(error).__qualname__,'exception_message':str(error)}
print(json.dumps(result))
"""
def ipread_run_child(case,cwd,payload):
    args=[sys.executable,'-I','-B','-X','faulthandler','-c',ipread_child]
    with subprocess.Popen(args,cwd=cwd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                          text=True,encoding='utf-8') as process:
        print('IP_READER_HOST_CHILD='+json.dumps(dict(case=case,pid=process.pid,argv=args,cwd=str(cwd))),flush=True)
        try: stdout,stderr=process.communicate(payload,timeout=30)
        except subprocess.TimeoutExpired as error:
            process.kill()
            error.stdout,error.stderr=process.communicate()
            raise
    result=subprocess.CompletedProcess(args,process.returncode,stdout,stderr);result.host_pid=process.pid
    return result
ipread_root=root/('ip-reader-installed-'+sys.argv[2]);ipread_root.mkdir()
ipread_new_ref=ipread_root/'reference/simion'
ipread_event={'path':str(ipread_new_ref/'events.csv')}
ipread_unit=dict(key='complete_population',action='reuse',terminal_outputs=[ipread_event])
ipread_valid=dict(role='simion_whole_unit_replay_plan',status='ready',reusable_unit_count=1,
                  replay_unit_count=0,units=[ipread_unit])
ipread_population_error=('builtins.ValueError','IP continuation plan does not bind a complete population')
ipread_event_error=('builtins.ValueError','IP continuation events reference differs')
def ipread_encode(value):
    return json.dumps(value).encode('utf-8')
ipread_cases=[
    ('no_plan',None,None),
    ('valid',ipread_encode(ipread_valid),None),
    ('valid_bom',b'\xef\xbb\xbf'+ipread_encode(ipread_valid),None),
    ('malformed_json',b'{"role":',('json.decoder.JSONDecodeError','Expecting value: line 1 column 9 (char 8)')),
    ('wrong_role',ipread_encode(dict(ipread_valid,role='wrong')),ipread_population_error),
    ('wrong_status',ipread_encode(dict(ipread_valid,status='wrong')),ipread_population_error),
    ('wrong_reusable_count',ipread_encode(dict(ipread_valid,reusable_unit_count=0)),ipread_population_error),
    ('wrong_replay_count',ipread_encode(dict(ipread_valid,replay_unit_count=1)),ipread_population_error),
    ('missing_units',ipread_encode({k:v for k,v in ipread_valid.items() if k!='units'}),ipread_population_error),
    ('wrong_key',ipread_encode(dict(ipread_valid,units=[dict(ipread_unit,key='partial_population')])),ipread_population_error),
    ('wrong_action',ipread_encode(dict(ipread_valid,units=[dict(ipread_unit,action='replay')])),ipread_population_error),
    ('missing_outputs',ipread_encode(dict(ipread_valid,units=[{k:v for k,v in ipread_unit.items()
                                                             if k!='terminal_outputs'}])),
     ('builtins.KeyError',"'terminal_outputs'")),
    ('duplicate_events',ipread_encode(dict(ipread_valid,units=[dict(ipread_unit,terminal_outputs=[ipread_event]*2)])),
     ipread_event_error),
    ('wrong_parent',ipread_encode(dict(ipread_valid,units=[dict(ipread_unit,
         terminal_outputs=[{'path':str(ipread_new_ref.parent/'wrong'/'events.csv')}])])),ipread_event_error),
]
for ipread_label,ipread_raw,ipread_error in ipread_cases:
    ipread_run=ipread_root/ipread_label;(ipread_run/'inputs').mkdir(parents=True)
    ipread_plan=ipread_run/'inputs/simion_whole_unit_replay_plan.json'
    if ipread_raw is not None:
        ipread_plan.write_bytes(ipread_raw)
    ipread_before=ipread_plan.read_bytes() if ipread_plan.exists() else None
    ipread_run_result=ipread_run_child(ipread_label,ipread_run,
        json.dumps(dict(run=str(ipread_run),blocked=[str(p) for p in blocked_source_roots])))
    assert ipread_run_result.returncode==0, (
        f"IP reader child failed: case={ipread_label!r}, pid={ipread_run_result.host_pid}, returncode={ipread_run_result.returncode}, "
        f"command={ipread_run_result.args!r}, cwd={str(ipread_run)!r}, "
        f"stdout={ipread_run_result.stdout!r}, stderr={ipread_run_result.stderr!r}"
    )
    ipread_actual=json.loads(ipread_run_result.stdout)
    if ipread_error is None:
        ipread_expected={'return':str(ipread_run/'simion' if ipread_label=='no_plan' else ipread_new_ref)}
    else:
        ipread_expected=dict(zip(('exception_type','exception_message'),ipread_error))
    assert ipread_actual==ipread_expected,(ipread_label,ipread_actual,ipread_expected)
    assert (ipread_plan.read_bytes() if ipread_plan.exists() else None)==ipread_before
from msplatform.results import ip_continuation as ipread_module
ipread_path=pathlib.Path(ipread_module.__file__).resolve();ipread_original=ipread_path.read_bytes();ipread_held=ipread_path.with_suffix('.ipread-held')
assert not ipread_held.exists()
with temporarily_hide_selected(ipread_path, ipread_held):
    ipread_absent=ipread_run_child('missing_module',ipread_root,
        json.dumps(dict(run=str(ipread_root),blocked=[str(p) for p in blocked_source_roots])))
    assert ipread_absent.returncode!=0 and ipread_absent.stderr.rstrip().splitlines()[-1:]==["ModuleNotFoundError: No module named 'msplatform.results.ip_continuation'"], (
        f"IP reader child failed: case='missing_module', pid={ipread_absent.host_pid}, returncode={ipread_absent.returncode}, "
        f"command={ipread_absent.args!r}, cwd={str(ipread_root)!r}, "
        f"stdout={ipread_absent.stdout!r}, stderr={ipread_absent.stderr!r}"
    )
assert ipread_path.read_bytes()==ipread_original
print('INSTALLED_IP_CONTINUATION_READER=PASS')
# RF_IP_INSTALL_PROBE_END
# REFLECTRON_FIT_INSTALLED_BEGIN
from msplatform.analysis import reflectron_voltage_fit as reflectron_math
from msplatform.analysis import reflectron_compensation as reflectron_compensation_analysis
from msplatform.applications import reflectron_compensation as reflectron_compensation_application
from msplatform.applications import reflectron_response
reflectron_fixture = fixture['reflectron_fit']
for reflectron_module in (reflectron_math, reflectron_compensation_analysis,
                         reflectron_compensation_application, reflectron_response):
    assert pathlib.Path(reflectron_module.__file__).resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve())
assert hashlib.sha256(pathlib.Path(reflectron_math.__file__).read_bytes()).hexdigest() == reflectron_fixture['analysis_sha256']
for retired in ('msplatform.backends.simion.optimize_reflectron_ring_voltages',
                'msplatform.backends.simion.reflectron_response_binding',
                'msplatform.workflows.oa_candidate.run_compensation'):
    assert installed_missing_module(retired), retired
assert not (installed_purelib / 'msplatform/workflows/resources/execute_oatof_compensation.ps1').exists()
assert callable(reflectron_compensation_analysis.compile_compensated_drive)
assert callable(reflectron_compensation_application.compare_compensated_runs)
assert callable(reflectron_compensation_application.prepare_compensated_author)
assert callable(reflectron_compensation_application.write_compensated_author)
assert callable(reflectron_response.sample_response_axis) and callable(reflectron_response.fit_sampled_axis)
reflectron_root = root / ('reflectron-fit-' + sys.argv[2]); reflectron_root.mkdir()
reflectron_files = {}
for reflectron_probe_name, reflectron_probe_record in reflectron_fixture['files'].items():
    reflectron_probe_data = bytes.fromhex(reflectron_probe_record['bytes_hex'])
    assert len(reflectron_probe_data) == reflectron_probe_record['bytes'] and hashlib.sha256(reflectron_probe_data).hexdigest() == reflectron_probe_record['sha256']
    reflectron_probe_path = reflectron_root / reflectron_probe_name; reflectron_probe_path.write_bytes(reflectron_probe_data); reflectron_files[reflectron_probe_name] = reflectron_probe_path
import csv
with reflectron_files['synthetic_axis_basis.csv'].open('r', encoding='utf-8', newline='') as stream:
    reflectron_rows = list(csv.DictReader(stream))
reflectron_columns = [name for name in reflectron_rows[0] if name.startswith('basis_')]
reflectron_x = np.asarray([float(row['x_mm']) for row in reflectron_rows])
reflectron_basis = np.asarray([[float(row[name]) / 10000.0 for name in reflectron_columns] for row in reflectron_rows])
reflectron_contract = json.loads(reflectron_files['synthetic_contract.json'].read_text(encoding='utf-8'))
for reflectron_label, reflectron_regularization in (('zero', 0.), ('default_explicit', .0001), ('nondefault', .25)):
    reflectron_parameters = reflectron_math.compile_fit_parameters(reflectron_contract, reflectron_regularization)
    reflectron_result = reflectron_math.optimize(reflectron_x, reflectron_basis, **reflectron_parameters)
    assert reflectron_result == json.loads(reflectron_files[reflectron_label+'.json'].read_text(encoding='utf-8'))
    assert np.all(np.diff(reflectron_result['stage1_ring_voltages_V']) >= 0)
    assert np.all(np.diff(reflectron_result['stage2_ring_voltages_V']) >= 0)
from msplatform.io.manifest_records import file_record
from msplatform.results.axis_response_samples import FILENAME as reflectron_axis_filename
from msplatform.results.axis_response_samples import read_axis_response_table, write_axis_response_samples
reflectron_publication = reflectron_root / 'published'
reflectron_publication.mkdir()
reflectron_parquet = reflectron_publication / reflectron_axis_filename
write_axis_response_samples(reflectron_files['synthetic_axis_basis.csv'], reflectron_parquet,
                            count=len(reflectron_columns))
reflectron_table_record = file_record(reflectron_parquet)
reflectron_manifest = reflectron_publication / 'run_manifest.json'
reflectron_manifest.write_text(json.dumps(dict(schema_version=2, role='simulation_run_manifest',
    run_id='installed-reflectron-axis-response', status='success', inputs={}, outputs=[reflectron_table_record],
    products={'axis': dict(schema_version=2, kind='axis_response_samples', status='complete',
        metadata=dict(position_unit='mm', samples_unit='V', basis_normalization_v=10000.0,
                      binding={'responses': [{'response_id': index} for index in range(1,len(reflectron_columns)+1)]}),
        data={'axis_parquet': reflectron_table_record})})), encoding='utf-8')
reflectron_table = read_axis_response_table(dict(manifest=file_record(reflectron_manifest), product_id='axis'))
assert reflectron_table.column_names == ['x_mm', *reflectron_columns]
reflectron_csv = reflectron_root / 'exported-axis.csv'
reflectron_cli = subprocess.run([sys.executable,'-I','-B','-m','msplatform','results','export-csv',
    '--kind','reflectron-axis-samples','--reference',str(reflectron_manifest),'--output',str(reflectron_csv)],
    cwd=reflectron_root, capture_output=True, text=True, timeout=30)
assert reflectron_cli.returncode == 0, reflectron_cli.stderr
with reflectron_csv.open('r',encoding='utf-8',newline='') as stream:
    assert [{name:float(value) for name,value in row.items()} for row in csv.DictReader(stream)] == reflectron_table.to_pylist()
assert sorted(path.name for path in reflectron_publication.iterdir()) == sorted(('run_manifest.json', reflectron_axis_filename))
missing_rejected.append('reflectron_fit')
print('INSTALLED_REFLECTRON_FIT=PASS')
# REFLECTRON_FIT_INSTALLED_END

# RF_RESPONSE_COMPARISON_INSTALLED_BEGIN
from msplatform.applications import rf_response_comparison as rf_response_app
from msplatform.components.rf_multipole.mass_response_comparison import evaluate_response_comparison
from msplatform.results import rf_response_comparison as rf_response
from msplatform.results.rf_mass_filter_response import read_recorded_response_csv
from msplatform.visualization.rf_response_comparison import plot_comparison as rf_response_plot
rf_response_fixture=fixture['rf_response_comparison']
rf_response_module=pathlib.Path(rf_response.__file__).resolve()
assert rf_response_module.is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve())
assert hashlib.sha256(rf_response_module.read_bytes()).hexdigest()==rf_response_fixture['module_sha256']
rf_response_root=root/('rf-response-comparison-'+sys.argv[2]);rf_response_root.mkdir()
rf_response_inputs={}
for rf_response_name,rf_response_record in rf_response_fixture['inputs'].items():
    rf_response_bytes=bytes.fromhex(rf_response_record['bytes_hex'])
    assert len(rf_response_bytes)==rf_response_record['bytes']
    assert hashlib.sha256(rf_response_bytes).hexdigest()==rf_response_record['sha256']
    rf_response_path=rf_response_root/(rf_response_name+('.csv' if rf_response_name.endswith('_response') else '.json'))
    rf_response_path.write_bytes(rf_response_bytes);rf_response_inputs[rf_response_name]=rf_response_path
rf_response_source_metrics={name:json.loads(rf_response_inputs[name.lower()+'_metrics'].read_text(encoding='utf-8'))
                            for name in ('COMSOL','SIMION','L1')}
rf_response_sources={name:read_recorded_response_csv(rf_response_inputs[name.lower()+'_response']) for name in ('COMSOL','SIMION','L1')}
rf_response_rows,rf_response_metrics=evaluate_response_comparison(
    rf_response_sources,
    json.loads(rf_response_inputs['baseline'].read_text(encoding='utf-8')),
    json.loads(rf_response_inputs['mode'].read_text(encoding='utf-8')),rf_response_source_metrics,1000,1000)
assert rf_response_rows==rf_response_fixture['expected_rows']
assert rf_response_metrics==rf_response_fixture['expected_metrics']
assert rf_response_metrics['decision_status']=='NOT_EVALUATED'
assert {name:row['sample_count'] for name,row in rf_response_metrics['sampled_response_analysis'].items()}=={'COMSOL':7,'SIMION':7,'L1':29}
assert all(not row['resolution_claim_allowed'] for row in rf_response_metrics['sampled_response_analysis'].values())
rf_response_results=rf_response_root/'results';rf_response_results.mkdir()
rf_response_png=rf_response_results/'comparison.png'
rf_response_product=rf_response.write_response_samples(rf_response_results/rf_response.RESPONSE_FILENAME,rf_response_sources)
rf_response_samples=rf_response.read_response_samples(rf_response_results,rf_response_product).to_pandas()
assert len(rf_response_samples)==43
for rf_response_name,rf_response_analysis in rf_response_metrics['sampled_response_analysis'].items():
    rf_response_grid=rf_response_samples[rf_response_samples.solver==rf_response_name]
    assert rf_response_grid.mass_Th.tolist()==rf_response_analysis['mass_samples_Th']
    assert rf_response_grid.transmission_fraction.tolist()==rf_response_analysis['transmission_fraction_samples']
rf_response_plot(rf_response_png,rf_response_metrics['sampled_response_analysis'],
    (rf_response_metrics['theory']['low_mass_Th'],rf_response_metrics['theory']['high_mass_Th']))
assert rf_response_png.is_file() and rf_response_png.stat().st_size>0
for rf_response_name,rf_response_path in rf_response_inputs.items():
    assert rf_response_path.read_bytes()==bytes.fromhex(rf_response_fixture['inputs'][rf_response_name]['bytes_hex'])
from msplatform import cli as rf_response_cli_module
from msplatform.inputs.rf_recorded_comparison import RFMassResponseComparisonRequest
from contextlib import redirect_stdout as rf_response_redirect_stdout
from io import StringIO as rf_response_string_io
from unittest.mock import patch as rf_response_patch
rf_response_fields=('comsol-manifest','simion-manifest','l1-manifest')
assert rf_response_cli_module._rf_analysis_actions()['rf-response-comparison']==(
    RFMassResponseComparisonRequest,rf_response_fields)
rf_response_manifests=tuple(rf_response_root/name/'run_manifest.json' for name in ('comsol','simion','l1'))
rf_response_cli_context,rf_response_cli_store=object(),object()
rf_response_cli_run_id='installed-rf-response-dispatch'
rf_response_argv=['rf-response-comparison','--execution-environment',str(rf_response_root/'environment.json'),
    '--workspace',str(rf_response_root),'--artifact-root',str(rf_response_root/'artifacts'),
    '--environment-profile','installed','--run-id',rf_response_cli_run_id]
for rf_response_field,rf_response_manifest in zip(rf_response_fields,rf_response_manifests,strict=True):
    rf_response_argv.extend(('--'+rf_response_field,str(rf_response_manifest)))
with rf_response_patch.object(rf_response_cli_module,'_rf_cli_context',
        return_value=(rf_response_cli_context,rf_response_cli_store)), rf_response_patch.object(
        rf_response_app,'run_response_comparison',return_value={'status':'success'}) as rf_response_dispatch:
    with rf_response_redirect_stdout(rf_response_string_io()):
        assert rf_response_cli_module.main(rf_response_argv)==0
    rf_response_dispatch.assert_called_once_with(*rf_response_manifests,context=rf_response_cli_context,
        artifact_store=rf_response_cli_store,run_id=rf_response_cli_run_id)
rf_response_cli=subprocess.run([sys.executable,'-I','-B','-X','utf8','-m','msplatform',
    'rf-response-comparison','--help'],cwd=rf_response_root,capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
assert rf_response_cli.returncode==0,rf_response_cli.stdout+rf_response_cli.stderr
assert all('--'+name+'-manifest' in rf_response_cli.stdout for name in ('comsol','simion','l1'))
rf_response_report=rf_response_results/rf_response.RESPONSE_REPORT_FILENAME
rf_response_report.write_text(json.dumps(dict(role=rf_response_metrics['role'],schema_version=2,
    response_product=rf_response_product)),encoding='utf-8')
rf_response_csv=root/('response-export-'+sys.argv[2]+'.csv')
assert not list(rf_response_results.glob('*.csv'))
rf_response_export=subprocess.run([sys.executable,'-I','-B','-X','utf8','-m','msplatform','results','export-csv',
    '--kind','rf-mass-response','--reference',str(rf_response_report),'--output',str(rf_response_csv)],
    cwd=rf_response_root,capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
assert rf_response_export.returncode==0,rf_response_export.stdout+rf_response_export.stderr
with rf_response_csv.open(encoding='utf-8',newline='') as rf_response_export_stream:
    import csv as rf_response_csv_module
    rf_response_export_rows=list(rf_response_csv_module.DictReader(rf_response_export_stream))
assert len(rf_response_export_rows)==43
for rf_response_index,rf_response_export_row in enumerate(rf_response_export_rows):
    rf_response_native_row=rf_response_samples.iloc[rf_response_index]
    assert rf_response_export_row['solver']==rf_response_native_row.solver
    assert float(rf_response_export_row['mass_Th'])==rf_response_native_row.mass_Th
    assert int(rf_response_export_row['particles'])==rf_response_native_row.particles
    assert int(rf_response_export_row['transmitted'])==rf_response_native_row.transmitted
    assert float(rf_response_export_row['transmission_fraction'])==rf_response_native_row.transmission_fraction
rf_response_retired=subprocess.run([sys.executable,'-I','-B','-X','utf8','-m',
    'msplatform.workflows.rf_mass_filter.response_comparison','--help'],
    cwd=rf_response_root,capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
assert rf_response_retired.returncode != 0 and 'No module named' in rf_response_retired.stderr
missing_rejected.append('rf_response_comparison')
print('INSTALLED_RF_RESPONSE_COMPARISON=PASS')
# RF_RESPONSE_COMPARISON_INSTALLED_END

# RF_MANAGED_L1_INSTALLED_BEGIN
from unittest.mock import patch as rf_l1_patch
from msplatform.applications import rf_mass_filter_l1 as rf_l1
from msplatform.components.rf_multipole import mass_filter_l1 as rf_l1_analysis
from msplatform.inputs.rf_mass_filter_l1 import IdealRFMassFilterRequest
from msplatform.components.rf_multipole import finite_length_transport as rf_l1_kernel
from msplatform.results.rf_mass_filter_response import read_response_reference as rf_l1_read_response
from msplatform.execution.context import load_environment as rf_l1_load_environment
from msplatform.execution.capacity_policy import capture_capacity_policy as rf_l1_capture_capacity
from msplatform.execution.completion import no_particle_batch_completion_api as rf_l1_completion
import msplatform.execution.owner as rf_l1_owner
assert not hasattr(rf_l1_owner, 'resume_finalization')
from msplatform.io.manifest_records import verify_record as rf_l1_verify
from msplatform.storage import ArtifactStore as rf_l1_store_type
for rf_l1_module in (rf_l1,rf_l1_kernel):
    assert pathlib.Path(rf_l1_module.__file__).resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve())
rf_l1_fixture=fixture['rf_l1_managed']
assert hashlib.sha256(pathlib.Path(rf_l1_analysis.__file__).read_bytes()).hexdigest()==rf_l1_fixture['oracle_module_sha256']
rf_l1_science=root/('rf-l1-science-'+sys.argv[2]);rf_l1_science.mkdir()
rf_l1_paths={}
for rf_l1_name,rf_l1_record in rf_l1_fixture['inputs'].items():
    rf_l1_bytes=bytes.fromhex(rf_l1_record['bytes_hex'])
    assert len(rf_l1_bytes)==rf_l1_record['bytes'] and hashlib.sha256(rf_l1_bytes).hexdigest()==rf_l1_record['sha256']
    rf_l1_path=rf_l1_science/(rf_l1_name+'.json');rf_l1_path.write_bytes(rf_l1_bytes);rf_l1_paths[rf_l1_name]=rf_l1_path
rf_l1_policy=rf_l1_science/'host-policy.json';rf_l1_policy.write_bytes(bytes.fromhex(rf_l1_fixture['host_policy_hex']))
assert hashlib.sha256(rf_l1_policy.read_bytes()).hexdigest()==rf_l1_fixture['host_policy_sha256']
# Explicit TEST-only capacity deployment; canonical/default machine policy is unchanged.
rf_l1_capacity_resource=execution_resource_path('artifact_capacity_policy.json')
rf_l1_capacity_original=rf_l1_capacity_resource.read_bytes()
rf_l1_capacity_defaults=json.loads(rf_l1_capacity_original)
rf_l1_capacity_snapshot=dict(rf_l1_capacity_defaults,target_gib=1,minimum_free_gib=64 / 1024)
rf_l1_capacity_policy=rf_l1_science/'test-owned-capacity-policy.json'
rf_l1_capacity_policy.write_text(json.dumps(rf_l1_capacity_snapshot),encoding='utf-8')
rf_l1_capacity_selection=rf_l1_capture_capacity(rf_l1_capacity_policy)
assert rf_l1_capacity_selection['snapshot']==rf_l1_capacity_snapshot
assert pathlib.Path(rf_l1_capacity_selection['source_record']['path'])==rf_l1_capacity_policy
rf_l1_verify('installed TEST capacity policy',rf_l1_capacity_selection['source_record'])
assert rf_l1_capacity_resource.read_bytes()==rf_l1_capacity_original
rf_l1_competing=root/('rf-competing-'+sys.argv[2]);(rf_l1_competing/'msplatform').mkdir(parents=True)
(rf_l1_competing/'msplatform/__init__.py').write_text("raise RuntimeError('COMPETING_WORKER_PACKAGE_USED')\n",encoding='utf-8')
rf_l1_original_invoke=rf_l1._invoke_frozen_stage
rf_l1_cases=[]
rf_l1_inherited={key:os.environ.get(key) for key in ('MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN',
    'MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID','MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE')}
try:
    for rf_l1_key in rf_l1_inherited:os.environ[rf_l1_key]=''
    for rf_l1_case in ('positive','changed','missing'):
        rf_l1_workspace=root/('rf-l1-'+sys.argv[2]+'-'+rf_l1_case)
        rf_l1_stages=rf_l1_science/('stages-'+rf_l1_case+'.json')
        rf_l1_stages.write_text(json.dumps(dict(schema_version=1,role='execution_stage_policy',stages={
            'rf_mass_filter_l1':dict(limits=dict(wall_clock_seconds=120,transient_run_directory_bytes=268435456,
                process_tree_working_set_bytes=2147483648,minimum_system_available_memory_bytes=1073741824,
                compact_final_retained_bytes=67108864,automatic_retry_count=0),
                artifact_retention={'policy_version':1,'class':'compact','reason':None})})),encoding='utf-8')
        rf_l1_machine=rf_l1_science/('environment-'+rf_l1_case+'.json')
        rf_l1_machine.write_text(json.dumps(dict(schema_version=1,role='execution_environment',
            tools=dict(python=sys.executable,powershell=rf_l1_fixture['powershell']),
            policy=dict(host_state_path=rf_l1_fixture['host_state_path'],policy_path=str(rf_l1_policy),
                capacity_policy_path=str(rf_l1_capacity_policy)),
            profiles={'rf_l1_test_only':dict(stage_policy_path=str(rf_l1_stages))})),encoding='utf-8')
        rf_l1_context=rf_l1_load_environment(rf_l1_machine,workspace=rf_l1_workspace,profile='rf_l1_test_only')
        assert rf_l1_context.capacity_policy_path==rf_l1_capacity_policy
        assert rf_l1_context.environment['policy']['capacity_policy_path']==str(rf_l1_capacity_policy)
        rf_l1_id='20261111_120000__test__python__installed-l1-'+sys.argv[2]+'-'+rf_l1_case
        rf_l1_seen={}
        def rf_l1_observe(session,request,stage,guards,limits):
            package_path=session.input_dir/'analysis_package.json'
            if not rf_l1_seen:
                rf_l1_seen.update(session=session,request=request.read_bytes(),package=package_path.read_bytes())
            assert request.read_bytes()==rf_l1_seen['request'] and package_path.read_bytes()==rf_l1_seen['package']
            if stage=='simulation' and rf_l1_case!='positive':
                package=json.loads(package_path.read_text(encoding='utf-8'))['package']
                row=next(row for row in package['files'] if row['relative_path'].endswith('/analysis/peak_metrics.py'))
                target=pathlib.Path(row['path']);raw=target.read_bytes()
                assert hashlib.sha256(raw).hexdigest().upper()==row['sha256']
                rf_l1_seen.update(target=target,original=raw,record=row)
                if rf_l1_case=='changed':target.write_bytes(raw+b'\n# changed frozen input\n')
                else:target.unlink()
            process=session.run_process
            def rf_l1_worker(*args,**kwargs):
                kwargs['environment']={**kwargs.get('environment',{}),'PYTHONPATH':str(rf_l1_competing)}
                arguments=list(kwargs['arguments']);arguments[-1]="[Console]::Out.WriteLine('INSTALLED_RF_WORKER=' + $env:PYTHONPATH)\n"+arguments[-1]
                kwargs['arguments']=arguments
                return process(*args,**kwargs)
            with rf_l1_patch.object(session,'run_process',side_effect=rf_l1_worker):
                receipt=rf_l1_original_invoke(session,request,stage,guards,limits)
            ordinal=session.expected_operation_ids.index(stage)+1
            assert 'INSTALLED_RF_WORKER='+str(rf_l1_competing) in (session.log_dir/f'operation_{ordinal:04d}.stdout.log').read_text(encoding='utf-8')
            assert request.read_bytes()==rf_l1_seen['request'] and package_path.read_bytes()==rf_l1_seen['package']
            return receipt
        rf_l1_error=None;rf_l1_result=None
        rf_l1_store=rf_l1_store_type(root/('rf-l1-store-'+sys.argv[2]+'-'+rf_l1_case))
        try:
            with rf_l1_patch.object(rf_l1,'_invoke_frozen_stage',side_effect=rf_l1_observe),\
                 rf_l1_patch.object(rf_l1_kernel,'simulate_mass',side_effect=RuntimeError('INSTALLED_LIVE_PARENT_KERNEL_USED')):
                with section_timing('rf_owner',rf_l1_case):
                    rf_l1_request=IdealRFMassFilterRequest(*(rf_l1_paths[key] for key in ('baseline','resolved','mode','source')))
                    rf_l1_result=installed_calculate(rf_l1_request,context=rf_l1_context,run_id=rf_l1_id,artifact_store=rf_l1_store)
        except (RuntimeError, PermissionError) as error:
            if 'session' not in rf_l1_seen:
                raise
            rf_l1_error=error
        session=rf_l1_seen['session']
        def rf_l1_owned_path(path):
            path=pathlib.Path(path)
            assert path.is_absolute(),path
            try:
                relative=path.relative_to(session.run_dir)
            except ValueError:
                relative=path.relative_to(session.artifact_run_dir)
            assert '..' not in relative.parts,path
            return session.artifact_run_dir/relative

        result_path=session.artifact_run_dir/'run_manifest.json'
        if rf_l1_result is None:
            result=dict(status=json.loads(result_path.read_text(encoding='utf-8'))['status'],
                writers_confirmed=session.writers_stopped,resume_action=None,
                capacity_session=json.loads((session.artifact_run_dir/'logs/capacity_session.json').read_text(encoding='utf-8')))
        else:
            result=rf_l1_result
        rf_l1_failure_detail=''
        if result['writers_confirmed'] is not True:
            rf_l1_diagnostic=dict(case=rf_l1_case,arm=sys.argv[2],
                caught_error_type=None if rf_l1_error is None else type(rf_l1_error).__module__+'.'+type(rf_l1_error).__qualname__,
                caught_error=None if rf_l1_error is None else str(rf_l1_error),
                result=result)
            try:
                rf_l1_retained=os.environ.get('MASS_SPECTROMETRY_INSTALLED_CORE_ARTIFACT_DIR')
                if rf_l1_retained:
                    rf_l1_diagnostic_dir=pathlib.Path(rf_l1_retained)/('rf-l1-writer-failure-'+sys.argv[2]+'-'+rf_l1_case)
                    rf_l1_diagnostic_dir.mkdir(exist_ok=False)
                    rf_l1_evidence=[('workflow_result.json',result_path)]
                    rf_l1_evidence += [('result_'+name,(session.artifact_run_dir/'results')/name) for name in
                        ('failure_context.json','prepare_execution.json','simulation_execution.json','analysis_execution.json')]
                    rf_l1_evidence += [('log_'+name,(session.artifact_run_dir/'logs')/name) for name in
                        [*(stage+'_module.stdout.log' for stage in ('prepare','simulation','analysis')),
                         *(f'operation_{index:04d}.{suffix}' for index in range(1,4)
                           for suffix in ('stdout.log','stderr.log','usage.json','process.json'))]]
                    rf_l1_copied=[];rf_l1_skipped=[]
                    for rf_l1_label,rf_l1_source in rf_l1_evidence:
                        if rf_l1_source.is_file():
                            if rf_l1_source.stat().st_size>1048576:
                                rf_l1_skipped.append(rf_l1_label)
                            else:
                                with (rf_l1_diagnostic_dir/rf_l1_label).open('xb') as rf_l1_target:
                                    rf_l1_target.write(rf_l1_source.read_bytes())
                                rf_l1_copied.append(rf_l1_label)
                    rf_l1_diagnostic.update(retained_directory=str(rf_l1_diagnostic_dir),copied=rf_l1_copied,oversize_skipped=rf_l1_skipped)
            except Exception as rf_l1_diagnostic_error:
                rf_l1_diagnostic['diagnostic_error']=type(rf_l1_diagnostic_error).__module__+'.'+type(rf_l1_diagnostic_error).__qualname__+': '+str(rf_l1_diagnostic_error)
            rf_l1_failure_detail=json.dumps(rf_l1_diagnostic,ensure_ascii=False)
        assert result['writers_confirmed'] is True,rf_l1_failure_detail
        rf_l1_captured_capacity=result['capacity_session']['capacity_policy']
        assert rf_l1_captured_capacity['source_record']==rf_l1_capacity_selection['source_record']
        assert rf_l1_captured_capacity['snapshot']==rf_l1_capacity_selection['snapshot']
        assert rf_l1_captured_capacity['snapshot_sha256']==rf_l1_capacity_selection['snapshot_sha256']
        rf_l1_verify('owner frozen TEST capacity policy',rf_l1_captured_capacity['frozen_record'])
        assert pathlib.Path(rf_l1_captured_capacity['frozen_record']['path'])==(session.artifact_run_dir/'inputs')/'capacity_policy.json'
        assert json.loads(pathlib.Path(rf_l1_captured_capacity['frozen_record']['path']).read_text(encoding='utf-8'))==rf_l1_capacity_snapshot
        assert ((session.artifact_run_dir/'inputs')/'analysis_request.json').read_bytes()==rf_l1_seen['request']
        assert ((session.artifact_run_dir/'inputs')/'analysis_package.json').read_bytes()==rf_l1_seen['package']
        if rf_l1_case=='positive':
            assert rf_l1_error is None,str(rf_l1_error)
            assert result['status']=='success' and result['resume_action'] is None
            assert [op['operation_id'] for op in session.operations]==['prepare','simulation','analysis']
            for op in session.operations:
                observation=op['observation']
                assert observation['exit_confirmed'] and observation['returncode']==0
                assert observation['process_id']>0 and observation['process_started_at_utc_ticks']>0
            rf_l1_results=session.artifact_run_dir/'results'
            assert not (rf_l1_results/'mass-response__finite-length.csv').exists()
            rf_l1_metrics=json.loads((rf_l1_results/'mass-filter__functional-metrics.json').read_text(encoding='utf-8'))
            assert rf_l1_metrics['schema_version']==2
            assert rf_l1_read_response(rf_l1_results,rf_l1_metrics['response_samples'],solver='L1')==rf_l1_fixture['expected_samples']
            for key,value in rf_l1_fixture['expected_metrics'].items():assert rf_l1_metrics[key]==value,key
            package=json.loads(rf_l1_seen['package'])['package']
            for row in package['files']:
                assert hashlib.sha256(rf_l1_owned_path(row['path']).read_bytes()).hexdigest().upper()==row['sha256']
            assert any(row['relative_path']=='msplatform/execution/resources/frozen_python_package.ps1' for row in package['files'])
            request=json.loads(rf_l1_seen['request'])
            assert request['schema_version']==3
            assert pathlib.Path(request['forbidden_roots'][0]).resolve()==rf_l1._source_package_root()
            rf_l1_verify('installed RF manifest',result['manifest'])
            manifest=json.loads(pathlib.Path(result['manifest']['path']).read_text(encoding='utf-8'))
            for row in manifest['outputs']:rf_l1_verify('installed RF output',row)
            releases={row['release_id']:row['completion_receipt']['host_release'] for row in session.resource_releases}
            for op in session.operations:
                release=releases[op['resource_release_id']]
                assert release['inherited'] is False and release['error'] is None
                assert release['result']=={'status':'released','token':release['token']}
            for stage in ('simulation','analysis'):
                receipt=json.loads(((session.artifact_run_dir/'results')/(stage+'_execution.json')).read_text(encoding='utf-8'))
                assert receipt['schema_version']==3 and receipt['status']=='success'
                rf_l1_module_origins={row['name']:pathlib.Path(row['origin']) for row in receipt['environment']['frozen_modules']}
                assert 'msplatform.applications._rf_mass_filter_l1_worker' in rf_l1_module_origins
                assert 'msplatform.components.rf_multipole.finite_length_transport' in rf_l1_module_origins
                for row in receipt['environment']['frozen_modules']:
                    assert rf_l1_owned_path(row['origin']).is_relative_to(session.artifact_run_dir/'inputs'/'analysis_code')
        else:
            assert isinstance(rf_l1_error, PermissionError),str(rf_l1_error)
            assert result['status']=='failed' and [op['operation_id'] for op in session.operations]==['prepare']
            assert not ((session.artifact_run_dir/'results')/'simulation_execution.json').exists()
            failure=(session.artifact_run_dir/'results')/'failure_context.json';failure_before=failure.read_bytes()
            target=rf_l1_owned_path(rf_l1_seen['target']);raw=rf_l1_seen['original'];record=rf_l1_seen['record']
            assert target.read_bytes()==raw
            assert hashlib.sha256(raw).hexdigest().upper()==record['sha256']
            assert result['status']=='failed' and result['resume_action'] is None
            assert failure.read_bytes()==failure_before
            assert [op['operation_id'] for op in session.operations]==['prepare']
        assert result['capacity_session']['status']=='active'
        with rf_l1_store._db() as rf_l1_db:
            for rf_l1_table in ('claims','reservations','run_writers','controls'):
                assert rf_l1_db.execute('SELECT COUNT(*) FROM '+rf_l1_table).fetchone()[0]==0,rf_l1_table
            rf_l1_bindings=[row[0] for row in rf_l1_db.execute('SELECT state FROM native_bindings')]
            assert rf_l1_bindings==['complete']*len(session.operations),rf_l1_bindings
        rf_l1_cases.append(dict(case=rf_l1_case,status=result['status'],operations=len(session.operations)))
finally:
    for rf_l1_key,rf_l1_value in rf_l1_inherited.items():
        if rf_l1_value is None:os.environ.pop(rf_l1_key,None)
        else:os.environ[rf_l1_key]=rf_l1_value
for rf_l1_name,rf_l1_path in rf_l1_paths.items():
    assert hashlib.sha256(rf_l1_path.read_bytes()).hexdigest()==rf_l1_fixture['inputs'][rf_l1_name]['sha256']
assert len(rf_l1_cases)==3
assert rf_l1_capacity_resource.read_bytes()==rf_l1_capacity_original
rf_l1_verify('unchanged TEST capacity selection',rf_l1_capacity_selection['source_record'])
print('INSTALLED_RF_MANAGED_L1=PASS '+json.dumps(rf_l1_cases))
# RF_MANAGED_L1_INSTALLED_END

# MR_L0_INSTALLED_BEGIN
mr_l0_script=root/('installed-mr-l0-'+sys.argv[2]+'.py')
mr_l0_script.write_text(r"""import functools,hashlib,importlib,importlib.abc,json,math,os,pathlib,sys,sysconfig
from concurrent.futures import ProcessPoolExecutor
from unittest.mock import patch
NAMES=('msplatform.components.multi_reflection_tof.mirror_l0','msplatform.applications.mr_mirror_search')
def guards(authors):
    roots=[pathlib.Path(p).resolve() for p in authors]
    def deny(event,args):
        if event=='open' and args and isinstance(args[0],str):
            p=pathlib.Path(args[0]).resolve()
            if any(p.is_relative_to(r) for r in roots):raise AssertionError('author read '+str(p))
    sys.addaudithook(deny)
    class NeutralOnly(importlib.abc.MetaPathFinder):
        def find_spec(self,fullname,path=None,target=None):
            if any(fullname==p or fullname.startswith(p+'.') for p in ('common','projects','integrations','tools','msplatform.backends','msplatform.execution')):raise AssertionError(fullname)
    sys.meta_path.insert(0,NeutralOnly())
def origins(expected=None):
    purelib=pathlib.Path(sysconfig.get_path('purelib')).resolve()
    rows={}
    for name in NAMES:
        module=importlib.import_module(name)
        if module.__file__ is None:raise ModuleNotFoundError(f'No installed implementation file for {name}')
        path=pathlib.Path(module.__file__).resolve()
        assert path.is_relative_to(purelib)
        rows[name]=dict(path=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    if expected is not None:assert rows==expected
    return rows
def worker_initializer(expected,authors,directory):
    # TEST-only constructor instrumentation; original worker/physics/RNG untouched.
    guards(authors);rows=origins(expected)
    path=pathlib.Path(directory)/('worker-'+str(os.getpid())+'.json')
    path.write_text(json.dumps(dict(pid=os.getpid(),origins=rows)),encoding='utf-8')
def main():
    authors=json.loads(sys.argv[1]);directory=pathlib.Path(sys.argv[2]);guards(authors)
    retired='msplatform.workflows.mr_design'
    try:
        importlib.import_module(retired)
    except ModuleNotFoundError as error:
        assert error.name in ('msplatform.workflows',retired), error
    else:
        raise AssertionError('retired MR L0 application is still importable')
    expected=origins()
    m=importlib.import_module(NAMES[0]);w=importlib.import_module(NAMES[1])
    from msplatform.contracts.machine_contracts import ModelContractError
    assert m.ModelContractError is ModelContractError and w.ModelContractError is ModelContractError
    assert w.global_l0_family_search is m.global_l0_family_search
    assert m.step_response(0.)==.5 and m.step_response_derivative(0.)==.5
    design=m.MirrorL0Design(15.,(0.,164.5,226.5,258.5,288.5),(0.,-500.,2000.,3500.,7000.),320.,7000.)
    for z in (20.,164.5,250.,319.):
        difference=(m.axial_potential_v(z+1e-4,design)-m.axial_potential_v(z-1e-4,design))/(2e-4)
        gradient=m.axial_potential_gradient_v_per_mm(z,design)
        assert abs(gradient-difference)<.5e-6
        assert abs(m.axial_potential_gradient_v_per_mm(-z,design)+gradient)<.5e-12
    assert m.axial_potential_gradient_v_per_mm(0.,design)==0.
    assert abs(m.effective_axial_width_mm(4000.,641./math.sqrt(4000.))-641.)<.5e-7
    for call in (lambda:m.effective_axial_width_mm(4000.,0.),lambda:m.turning_point_mm(0.,design),
                 lambda:m.normalized_period_slope_per_v(design,4000.,0.)):
        try:call()
        except ModelContractError:pass
        else:raise AssertionError('original invalid input accepted')
    slopes=m.three_point_normalized_period_slopes_per_v(design,(3900.,4000.,4100.),1.)
    assert len(slopes)==3 and all(math.isfinite(v) for v in slopes)
    assert abs(slopes[1]-m.normalized_period_slope_per_v(design,4000.,1.))<.5e-7
    turning=m.turning_point_mm(4000.,design)
    # First upward crossing: no earlier sampled upward bracket may be bypassed.
    points=[320.*i/256 for i in range(257)]
    earlier=[(lo,hi) for lo,hi in zip(points,points[1:]) if m.axial_potential_v(lo,design)<=4000.<=m.axial_potential_v(hi,design)]
    assert earlier and earlier[0][0]<=turning<=earlier[0][1]
    assert abs(m.axial_potential_v(turning,design)-4000.)<1e-7
    args=(15.,(0.,164.5,226.5,258.5,288.5),(-10000.,-10000.,-10000.,4100.001),
          (10000.,10000.,10000.,10000.),1.,1e-7,(3900.,4000.,4100.),7,1,1,1,1,1e-7,320.,20)
    # Real ProcessPoolExecutor and original map/work entry; only initializer added.
    with patch.object(w,'ProcessPoolExecutor',functools.partial(ProcessPoolExecutor,
            initializer=worker_initializer,initargs=(expected,authors,str(directory)))):
        result=w.parallel_global_l0_family_search(*args)
    search=result['parallel_restart_search']
    assert search['actual_workers']==1 and search['restart_count']==1
    assert len(result['restart_receipts'])==1
    receipt=result['restart_receipts'][0]
    assert receipt['transition_z_mm']==[0.,164.5,226.5,258.5,288.5]
    serial=m.global_l0_family_search(*args[:7],search['restart_seeds'][0],*args[10:])
    assert serial==receipt
    json.dumps(result,allow_nan=False)
    files=list(directory.glob('worker-*.json'));assert len(files)==1
    proof=json.loads(files[0].read_text(encoding='utf-8'))
    assert type(proof['pid']) is int and proof['pid']>0 and proof['pid']!=os.getpid()
    assert proof['origins']==expected
    assert origins()==expected
    print(json.dumps(dict(status='PASS',origins=expected,worker=proof,model='ideal mirror L0 only; not L1/native qualified')))
if __name__=='__main__':main()
""",encoding='utf-8')
mr_l0_worker_proof=root/('installed-mr-l0-workers-'+sys.argv[2]);mr_l0_worker_proof.mkdir()
mr_l0_args=[sys.executable,'-I','-B',str(mr_l0_script),
            json.dumps([str(p) for p in blocked_source_roots]),str(mr_l0_worker_proof)]
mr_l0_child=subprocess.run(mr_l0_args,cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=60,check=False)
assert mr_l0_child.returncode==0,mr_l0_child.stdout+mr_l0_child.stderr
mr_l0_report=json.loads(mr_l0_child.stdout)
assert mr_l0_report['status']=='PASS'
for mr_l0_name,mr_l0_record in mr_l0_report['origins'].items():
    mr_l0_path=pathlib.Path(mr_l0_record['path']);mr_l0_bytes=mr_l0_path.read_bytes()
    assert hashlib.sha256(mr_l0_bytes).hexdigest()==mr_l0_record['sha256']
    mr_l0_held=mr_l0_path.with_name(mr_l0_path.name+'.missing-test-held');assert not mr_l0_held.exists()
    with temporarily_hide_selected(mr_l0_path, mr_l0_held):
        mr_l0_missing=subprocess.run(mr_l0_args,cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
        assert mr_l0_missing.returncode!=0 and 'ModuleNotFoundError' in mr_l0_missing.stderr and mr_l0_name in mr_l0_missing.stderr,mr_l0_missing.stderr
        missing_rejected.append(mr_l0_name)
    assert mr_l0_path.read_bytes()==mr_l0_bytes
print('INSTALLED_MR_L0_DOMAIN_WORKFLOW=PASS')
# MR_L0_INSTALLED_END

# SCALAR_ADAPTER_INSTALLED_BEGIN
# Software-only PA API fixture; production compiler/resource own serialization/routing.
import msplatform.applications.static_field_binding as scalar_compiler
import msplatform.adapters.simion.resources as scalar_resources
from msplatform.adapters.simion import scalar_binding_transport as scalar_wire
scalar_fixture=fixture['scalar_adapter']
scalar_purelib=pathlib.Path(sysconfig.get_paths()['purelib']).resolve()
scalar_module_path=pathlib.Path(scalar_compiler.__file__).resolve()
scalar_wire_path=pathlib.Path(scalar_wire.__file__).resolve()
scalar_resources_module_path=pathlib.Path(scalar_resources.__file__).resolve()
scalar_resource_path=scalar_resources.native_resource_path('scalar_field_adapter.lua').resolve()
assert scalar_module_path==scalar_purelib/'msplatform/applications/static_field_binding.py'
assert scalar_wire_path==scalar_purelib/'msplatform/adapters/simion/scalar_binding_transport.py'
assert scalar_resources_module_path==scalar_purelib/'msplatform/adapters/simion/resources.py'
assert scalar_resource_path==scalar_purelib/'msplatform/adapters/simion/resources/scalar_field_adapter.lua'
assert not (scalar_purelib/'msplatform/components/multi_reflection_tof/resources/scalar_field_adapter.lua').exists()
for scalar_relative,scalar_path in (('applications/static_field_binding.py',scalar_module_path),
                                    ('adapters/simion/scalar_binding_transport.py',scalar_wire_path),
                                    ('adapters/simion/resources.py',scalar_resources_module_path),
                                    ('adapters/simion/resources/scalar_field_adapter.lua',scalar_resource_path)):
    scalar_content=scalar_path.read_bytes()
    assert len(scalar_content)==scalar_fixture['sources'][scalar_relative]['bytes']
    assert hashlib.sha256(scalar_content).hexdigest()==scalar_fixture['sources'][scalar_relative]['sha256']
scalar_executable=pathlib.Path(scalar_fixture['executable']['path'])
assert scalar_executable.is_absolute() and scalar_executable.is_file()
scalar_executable_bytes=scalar_executable.read_bytes()
assert len(scalar_executable_bytes)==scalar_fixture['executable']['bytes']
assert hashlib.sha256(scalar_executable_bytes).hexdigest()==scalar_fixture['executable']['sha256']
assert scalar_fixture['version_stdout'] or scalar_fixture['version_stderr']
scalar_directory=root/('installed-scalar-adapter-'+sys.argv[2])
scalar_directory.mkdir()
scalar_base={'sources':{'scalar_pa':'base V.pa','valid_pa':'base mask.pa'},
             'grid':{'origin_mm':[-4,-4,-4],'pitch_mm':[1,1,1]},'ideal_sheet_projection':[]}
scalar_first={'name':'first','sources':{'scalar_pa':'first V.pa','valid_pa':'first mask.pa'},
              'grid':{'origin_mm':[0,0,0],'pitch_mm':[.25,.125,.5]},
              'ideal_sheet_projection':[],'active_box_mm':[[.5,1],[.25,.5],[1,2]]}
scalar_second={'name':'second','sources':{'scalar_pa':'second V.pa','valid_pa':'second mask.pa'},
               'grid':{'origin_mm':[-.125,-.25,-.5],'pitch_mm':[.125,.25,.25]},
               'ideal_sheet_projection':[],'active_box_mm':[[.75,1.5],[.375,.75],[1.5,3]]}
scalar_ordered=dict(scalar_base,refinement_windows=[scalar_first,scalar_second])
scalar_reversed=dict(scalar_base,refinement_windows=[scalar_second,scalar_first])
scalar_samples=scalar_directory/'samples.csv'
scalar_samples.write_text('name,x_mm,y_mm,z_mm\nfirst_min,.5,.25,1\nfirst_max,1,.5,2\noverlap,.875,.4375,1.75\nsecond_max,1.5,.75,3\noutside,1.8,.8,3.2\nplain,.875,.4375,1.75\n',encoding='utf-8')
scalar_request=scalar_directory/'ordered.lua'
scalar_plain_request=scalar_directory/'plain.lua'
scalar_request.write_text(scalar_wire.compile_sampling_request(scalar_ordered,scalar_reversed,scalar_samples,scalar_directory/'ordered.csv'),encoding='utf-8')
scalar_plain_request.write_text(scalar_wire.compile_sampling_request(scalar_base,scalar_ordered,scalar_samples,scalar_directory/'plain.csv'),encoding='utf-8')
scalar_lua_source=scalar_directory/'fixture.lua'
scalar_lua_source.write_text("\nlocal unknown=false;local calls={base=0,first=0,second=0};local assets={}\nlocal specs={base={12,12,12,1,1,1},first={9,9,9,.25,.125,.5},second={17,9,17,.125,.25,.25}}\nfor name,s in pairs(specs) do\n local pa={name=name,symmetry='3dplanar',nx=s[1],ny=s[2],nz=s[3],dx_mm=s[4],dy_mm=s[5],dz_mm=s[6]}\n function pa:potential() return 2 end\n function pa:save() error('PA save forbidden') end\n local mask={symmetry=pa.symmetry,nx=pa.nx,ny=pa.ny,nz=pa.nz,dx_mm=pa.dx_mm,dy_mm=pa.dy_mm,dz_mm=pa.dz_mm}\n function mask:potential() return (name=='first' and unknown) and 0 or 1 end\n assets[name..' V.pa']=pa;assets[name..' mask.pa']=mask\nend\nsimion={early_access=function() end,pas={},experimental={}}\nfunction simion.pas:open(path) return assert(assets[path],'transported PA path differs') end\nfunction simion.experimental.field_array(t)\n assert(t.type=='V' and t.antimirror=='')\n return {efield=function(x,y,z)\n  calls[t.V.name]=calls[t.V.name]+1\n  -- Different origins/pitches survive transport; FA receives physical local mm.\n  if t.V.name=='base' then assert(x>=4 and y>=4 and z>=4);return 1,2,3\n  elseif t.V.name=='first' then assert(x>=.5 and x<=1 and y>=.25 and y<=.5 and z>=1 and z<=2);return 11,12,13\n  else assert(x>=.875 and x<=1.625 and y>=.625 and y<=1 and z>=2 and z<=3.5);return 21,22,23 end\n end}\nend\nfunction simion.experimental.make_efield_adjust() error('legacy gradient conversion used') end\nlocal scalar_request=assert(loadfile(arg[1]))()\nlocal scalar_plain_request=assert(loadfile(arg[2]))()\nassert(scalar_request.schema_version==1 and scalar_plain_request.schema_version==1)\nassert(scalar_request.adapter==scalar_plain_request.adapter)\nassert(#scalar_request.samples==6 and #scalar_plain_request.samples==6)\nlocal apply=assert(loadfile(scalar_request.adapter))()\nlocal ordered_binding=scalar_request.a\nlocal reversed_binding=scalar_request.b\nlocal plain_binding=scalar_plain_request.a\n\nassert(ordered_binding.refinement_windows[1].name=='first' and ordered_binding.refinement_windows[2].name=='second')\nassert(ordered_binding.refinement_windows[1].pitch_mm[2]==.125 and ordered_binding.refinement_windows[2].pitch_mm[2]==.25)\nlocal inst={scale=2,pa={dx_mm=1,dy_mm=2,dz_mm=3}}\nfunction inst:wb_to_pa_orient(x,y,z) return y,-x,z end\nfunction inst:pa_to_wb_orient(x,y,z) return -y,x,z end\nlocal function check(f,x,y,z,value)\n local gx,gy,gz=f(inst,x,y,z)\n assert(gx==-2*(value+1) and gy==4*value and gz==-6*(value+2))\n local ex,ey,ez=inst:pa_to_wb_orient(-gx/2,-gy/4,-gz/6)\n assert(ex==value and ey==value+1 and ez==value+2)\nend\ncheck(apply(plain_binding),.875,.4375,1.75,1)\nlocal field=apply(ordered_binding)\ncheck(field,.5,.25,1,11);check(field,1,.5,2,11) -- inclusive first-window corners\ncheck(field,.875,.4375,1.75,11) -- overlap goes to the first serialized window\ncheck(field,1.5,.75,3,21) -- inclusive second-window maximum with its own halo\ncheck(field,1.8,.8,3.2,1)\ncheck(apply(reversed_binding),.875,.4375,1.75,21)\nlocal beforeBase,beforeSecond=calls.base,calls.second\nunknown=true\nlocal ok,err=pcall(field,inst,.875,.4375,1.75)\nassert(not ok and tostring(err):find('V_SUPPORT_UNKNOWN',1,true))\nassert(calls.base==beforeBase and calls.second==beforeSecond,'serialized window silently fell back')\nprint('GENERATED_SCALAR_TRANSPORT_FIXTURE_PASS')\n",encoding='utf-8')
scalar_child=subprocess.run([str(scalar_executable),str(scalar_lua_source),str(scalar_request),str(scalar_plain_request)],
                            cwd=scalar_directory,capture_output=True,text=True,encoding='utf-8',errors='strict',timeout=10,check=False)
assert scalar_child.returncode==0,scalar_child.stdout+scalar_child.stderr
assert 'GENERATED_SCALAR_TRANSPORT_FIXTURE_PASS' in scalar_child.stdout
scalar_resource_bytes=scalar_resource_path.read_bytes()
scalar_held=scalar_resource_path.with_name(scalar_resource_path.name+'.missing-test-held')
assert not scalar_held.exists()
with temporarily_hide_selected(scalar_resource_path, scalar_held):
    try:
        scalar_wire.compile_sampling_request(scalar_ordered,scalar_reversed,scalar_samples,scalar_directory/'missing.csv')
    except FileNotFoundError as scalar_error:
        assert 'scalar_field_adapter.lua' in str(scalar_error)
        missing_rejected.append('scalar_field_adapter')
    else:raise AssertionError('missing selected scalar resource was accepted')
assert scalar_resource_path.read_bytes()==scalar_resource_bytes
assert scalar_executable.read_bytes()==scalar_executable_bytes
print('INSTALLED_SCALAR_ADAPTER_TRANSPORT=PASS')
# SCALAR_ADAPTER_INSTALLED_END

# MR_PRISM_PHASE_INSTALLED_BEGIN
# Ideal/reference scientific APIs only; finite-field calibration remains separate.
import unittest as prism_unittest
from msplatform.components.multi_reflection_tof import prism_l0 as prism_l0_api
from msplatform.components.multi_reflection_tof import prism_analytic as prism_analytic_api
from msplatform.contracts import drift_phase_contract as prism_phase_api
from msplatform.contracts.machine_contracts import ModelContractError as prism_contract_error
prism_fixture=fixture['mr_prism_phase']
prism_purelib=pathlib.Path(sysconfig.get_paths()['purelib']).resolve()
for prism_name,prism_module in (('prism_l0',prism_l0_api),('prism_analytic',prism_analytic_api),('drift_phase_contract',prism_phase_api)):
    prism_path=pathlib.Path(prism_module.__file__).resolve()
    prism_package='msplatform/contracts' if prism_name=='drift_phase_contract' else 'msplatform/components/multi_reflection_tof'
    assert prism_path==prism_purelib/prism_package/(prism_name+'.py')
    prism_content=prism_path.read_bytes()
    assert len(prism_content)==prism_fixture['sources'][prism_name]['bytes']
    assert hashlib.sha256(prism_content).hexdigest()==prism_fixture['sources'][prism_name]['sha256']
    try:importlib.import_module('projects.multi_reflection_tof.analysis.'+prism_name)
    except AssertionError as prism_error:
        assert 'installed action imported a repository owner' in str(prism_error)
    else:raise AssertionError('installed MR reference accepted a repository import')
prism_check=prism_unittest.TestCase()
prism_contract=copy.deepcopy(prism_fixture['contract'])
prism_result=prism_l0_api.derive_first_prism_l0(prism_contract)
assert (prism_result.total_kinetic_energy_ev,prism_result.drift_kinetic_energy_ev,prism_result.fast_kinetic_energy_ev)==(4005.,5.,4000.)
assert prism_result.entry_position_project_mm==(0.,-45.,0.)
assert prism_result.entry_unit_direction_project==(0.,0.,-1.)
assert prism_result.triangle_entry_project_mm==(0.,-45.,-62.828)
assert prism_result.triangle_exit_project_mm==(0.,-45.,-67.172)
assert prism_result.target_plane_z_mm==-101.
assert prism_result.target_plane_y_acceptance_mm==(-75.,-35.)
assert prism_result.second_prism_status=='low_field_angle_and_positive_mirror_turn_calibration_pending'
prism_check.assertAlmostEqual(prism_result.drift_angle_degrees,2.0248682972773406)
prism_check.assertAlmostEqual(prism_result.hard_boundary_seed_voltage_v,20000.**.5)
prism_parameterized=copy.deepcopy(prism_contract)
prism_parameterized['prism_transport']['energy_partition'].update(total_kinetic_energy_ev=4006,drift_kinetic_energy_ev=6,fast_reflection_kinetic_energy_ev=4000)
prism_parameterized['prism_transport']['first_prism']['target_interface']['coordinate_mm']=-100.5
prism_parameterized_result=prism_l0_api.derive_first_prism_l0(prism_parameterized)
assert (prism_parameterized_result.total_kinetic_energy_ev,prism_parameterized_result.drift_kinetic_energy_ev,prism_parameterized_result.fast_kinetic_energy_ev,prism_parameterized_result.target_plane_z_mm)==(4006.,6.,4000.,-100.5)
prism_check.assertAlmostEqual(prism_parameterized_result.hard_boundary_seed_voltage_v,(6.*4000.)**.5)
prism_bad_energy=copy.deepcopy(prism_contract)
prism_bad_energy['prism_transport']['energy_partition']['total_kinetic_energy_ev']=4000
with prism_check.assertRaises(prism_l0_api.PrismL0Error):prism_l0_api.derive_first_prism_l0(prism_bad_energy)
prism_bad_slot=copy.deepcopy(prism_contract)
prism_bad_slot['prism_transport']['first_prism']['target_interface']['ground_shield_id']=20
with prism_check.assertRaises(prism_l0_api.PrismL0Error):prism_l0_api.derive_first_prism_l0(prism_bad_slot)
prism_analytic=prism_fixture['analytic']
prism_bias=prism_analytic_api.hard_boundary_bias_v(prism_analytic['energy'],prism_analytic['alpha'],prism_analytic['beta'])
prism_check.assertAlmostEqual(prism_bias,-152.76516286150414)
prism_check.assertAlmostEqual(prism_analytic_api.hard_boundary_exit_angle_deg(4000.,4.,prism_bias),1.8)
prism_trace=prism_analytic_api.trace_triangular_hard_boundary_prism(prism_analytic['triangle'],prism_analytic['origin'],prism_analytic['direction'],prism_analytic['energy'],prism_bias,charge_sign=1)
assert (prism_trace.status,prism_trace.entry_edge_index,prism_trace.exit_edge_index)==('transmitted',0,2)
prism_check.assertAlmostEqual(prism_trace.resulting_kinetic_energy_per_charge_v,4000.)
prism_check.assertAlmostEqual(prism_trace.hamiltonian_residual_per_charge_v,0.)
prism_check.assertAlmostEqual(45.-math.degrees(math.acos(-prism_trace.resulting_unit_direction_yz[0])),prism_analytic['beta'],places=11)
prism_negative=prism_analytic_api.trace_triangular_hard_boundary_prism(prism_analytic['triangle'],prism_analytic['origin'],prism_analytic['direction'],prism_analytic['energy'],-prism_bias,charge_sign=-1)
assert prism_negative.status=='transmitted'
assert prism_negative.inside_kinetic_energy_per_charge_v==prism_trace.inside_kinetic_energy_per_charge_v
for prism_actual,prism_expected in zip(prism_negative.resulting_unit_direction_yz,prism_trace.resulting_unit_direction_yz):
    prism_check.assertAlmostEqual(prism_actual,prism_expected,places=12)
for prism_sign in (1,-1):
    prism_recovered=prism_analytic_api.hard_boundary_bias_for_face_order_and_target_direction_v(prism_analytic['triangle'],prism_analytic['direction'],prism_trace.resulting_unit_direction_yz,4000.,entry_edge_index=0,exit_edge_index=2,charge_sign=prism_sign)
    prism_check.assertAlmostEqual(prism_recovered,prism_sign*prism_bias,places=11)
with prism_check.assertRaisesRegex(prism_analytic_api.PrismAnalyticError,'does not leave'):
    prism_analytic_api.hard_boundary_bias_for_face_order_and_target_direction_v(prism_analytic['triangle'],prism_analytic['direction'],tuple(-prism_value for prism_value in prism_trace.resulting_unit_direction_yz),4000.,entry_edge_index=0,exit_edge_index=2,charge_sign=1)
with prism_check.assertRaisesRegex(prism_analytic_api.PrismAnalyticError,'charge_sign'):
    prism_analytic_api.trace_triangular_hard_boundary_prism(prism_analytic['triangle'],(.2,-1.),(0.,1.),10.,0.,charge_sign=0)
with prism_check.assertRaises(prism_analytic_api.PrismAnalyticError):prism_analytic_api.hard_boundary_bias_correction_v(0.,3.,2.)
for prism_phase_input,prism_ratio,prism_half in zip(prism_fixture['phases'],(25.5,31.5),(51,63)):
    prism_phase=prism_phase_api.resolve_drift_phase_contract(prism_phase_input)
    assert prism_phase.target_period_ratio==prism_ratio
    assert prism_phase.target_half_oscillation_count==prism_half
    assert (prism_phase.origin_mirror_side,prism_phase.return_mirror_side)==(1,-1)
assert prism_phase_api.resolve_drift_phase_contract(prism_fixture['phases'][0]).complete_oscillation_count==25
prism_integer_phase=copy.deepcopy(prism_fixture['phases'][0])
prism_integer_phase['nominal']['target_drift_period_ratio']=25
with prism_check.assertRaisesRegex(prism_contract_error,'half-integer'):prism_phase_api.resolve_drift_phase_contract(prism_integer_phase)
prism_bad_phase=copy.deepcopy(prism_fixture['phases'][0])
prism_bad_phase['nominal']['fast_path_symmetry']='same_positive_mirror_turn'
with prism_check.assertRaises(prism_contract_error):prism_phase_api.resolve_drift_phase_contract(prism_bad_phase)
print('INSTALLED_MR_PRISM_PHASE=PASS')
# MR_PRISM_PHASE_INSTALLED_END

# MR_STRIPE_INSTALLED_BEGIN
# Actual pure APIs and original bounded math oracles; no native execution.
stripe_script=root/('installed-mr-stripe-'+sys.argv[2]+'.py')
stripe_script.write_text(r"""import copy,hashlib,importlib,importlib.abc,json,math,pathlib,sys,sysconfig,unittest
from decimal import Decimal,localcontext

def main():
    stripe_authors=[pathlib.Path(value).resolve() for value in json.loads(sys.argv[1])]
    def stripe_deny_reads(event,args):
        if event=='open' and args and isinstance(args[0],str):
            stripe_open_path=pathlib.Path(args[0]).resolve()
            if any(stripe_open_path.is_relative_to(value) for value in stripe_authors):
                raise AssertionError('installed Stripe read author source '+str(stripe_open_path))
    sys.addaudithook(stripe_deny_reads)
    class StripePureOnly(importlib.abc.MetaPathFinder):
        def find_spec(self,fullname,path=None,target=None):
            if any(fullname==value or fullname.startswith(value+'.') for value in
                   ('common','projects','integrations','tools','msplatform.backends','msplatform.execution')):
                raise AssertionError('installed Stripe imported forbidden owner '+fullname)
    sys.meta_path.insert(0,StripePureOnly())
    stripe_fixture=json.loads(pathlib.Path(sys.argv[2]).read_text(encoding='utf-8'))
    stripe_api=importlib.import_module('msplatform.components.multi_reflection_tof.dual_stripe_l0')
    stripe_application=importlib.import_module('msplatform.applications.mr_native_dual_stripe')
    stripe_retired='msplatform.workflows.mr_design'
    try:
        importlib.import_module(stripe_retired)
    except ModuleNotFoundError as missing:
        assert missing.name in (stripe_retired, 'msplatform.workflows')
    else:
        raise AssertionError('installed Stripe exposed a retired owner')
    from msplatform.contracts.machine_contracts import ModelContractError as stripe_error
    stripe_check=unittest.TestCase()
    stripe_purelib=pathlib.Path(sysconfig.get_path('purelib')).resolve()
    stripe_origins={}
    for stripe_name,stripe_module,stripe_relative in (
        ('dual_stripe_l0',stripe_api,'msplatform/components/multi_reflection_tof/dual_stripe_l0.py'),
        ('mr_native_dual_stripe',stripe_application,'msplatform/applications/mr_native_dual_stripe.py')):
        stripe_path=pathlib.Path(stripe_module.__file__).resolve()
        assert stripe_path==stripe_purelib/stripe_relative
        stripe_bytes=stripe_path.read_bytes()
        assert len(stripe_bytes)==stripe_fixture['sources'][stripe_name]['bytes']
        assert hashlib.sha256(stripe_bytes).hexdigest()==stripe_fixture['sources'][stripe_name]['sha256']
        stripe_origins[stripe_name]=str(stripe_path)
    with stripe_check.assertRaisesRegex(AssertionError,'forbidden owner projects'):
        importlib.import_module('projects.multi_reflection_tof.analysis.dual_stripe_l0')
    stripe_response_results=[]
    for stripe_case in stripe_fixture['responses']:
        stripe_contract=copy.deepcopy(stripe_case['contract'])
        stripe_oa=copy.deepcopy(stripe_case['pure_geometry_inputs'])
        stripe_before=json.dumps(dict(contract=stripe_contract,oa=stripe_oa),sort_keys=True)
        stripe_kwargs={} if stripe_case['axial_energy_per_charge_v'] is None else {
            'axial_energy_per_charge_v':stripe_case['axial_energy_per_charge_v']}
        stripe_result=stripe_api.analyze_dual_stripe_l0(
            stripe_contract,(-40.,60.),**stripe_oa,**stripe_kwargs)
        stripe_expected_report=stripe_fixture['response_metadata']
        assert stripe_result.keys()==set(stripe_expected_report['keys'])
        for stripe_metadata_key in ('model','geometry_status','not_evaluated'):
            assert stripe_result[stripe_metadata_key]==stripe_expected_report[stripe_metadata_key]
        assert stripe_result['biases_v']==[-40.,60.]
        assert len(stripe_result['h_factors'])==2
        assert stripe_result['response_matrix']==[[1.,1.],stripe_result['h_factors']]
        assert stripe_result['physical_width_bounds_mm'].keys()=={'set_1','set_2'}
        assert stripe_result['theory_cad_component_mapping'].keys()=={'high_order_width_response','linear_width_response','linear_width_fit'}
        assert stripe_result['theory_cad_component_mapping']['linear_width_fit'].keys()=={
            'intercept_at_first_y_mm','slope_mm_per_mm','maximum_residual_mm'}
        stripe_selected_energy=(stripe_contract['nominal']['energy_per_charge_v']
                                if stripe_case['axial_energy_per_charge_v'] is None
                                else stripe_case['axial_energy_per_charge_v'])
        assert stripe_result['energy_per_charge_v']==stripe_selected_energy
        stripe_check.assertAlmostEqual(stripe_result['h_factors'][0],math.sqrt(stripe_selected_energy/(stripe_selected_energy+40.)))
        stripe_response_results.append(stripe_result)
        assert json.dumps(dict(contract=stripe_contract,oa=stripe_oa),sort_keys=True)==stripe_before
        assert stripe_result['response_matrix_determinant']!=0.
        assert math.isfinite(stripe_result['response_matrix_condition_number_2'])
        assert stripe_result['physical_width_bounds_mm']['set_1'][0]>0.
        assert stripe_result['physical_width_bounds_mm']['set_2'][0]>0.
        assert stripe_result['theory_cad_component_mapping']['high_order_width_response']=='set_1'
        assert stripe_result['theory_cad_component_mapping']['linear_width_response']=='set_2'
        assert stripe_result['theory_cad_component_mapping']['linear_width_fit']['maximum_residual_mm']<.002
    assert stripe_response_results[0]['h_factors']!=stripe_response_results[1]['h_factors']
    stripe_first=stripe_fixture['responses'][0]
    for stripe_biases in ((0.,60.),(-40.,-40.),(-40.,math.nan),(-40.,math.inf),(-40.,)):
        with stripe_check.assertRaises(stripe_error):
            stripe_api.analyze_dual_stripe_l0(stripe_first['contract'],stripe_biases,**stripe_first['pure_geometry_inputs'])
    with stripe_check.assertRaises(stripe_error):
        stripe_application.analyze_native_dual_stripe_l0(
            stripe_first['contract'],(0.,60.),accelerator_geometry_authority={})
    stripe_check.assertAlmostEqual(stripe_api.endpoint_regularized_kappa(lambda eta:eta),2.,places=8)
    stripe_check.assertAlmostEqual(stripe_api.endpoint_regularized_kappa_at_turn(lambda eta:eta,1.21),2.2,places=8)
    stripe_check.assertAlmostEqual(stripe_api.kappa_derivative_at_turn(lambda eta:eta,1.,step=1e-3),1.,places=5)
    stripe_check.assertAlmostEqual(stripe_api.endpoint_regularized_tau_g(lambda eta:eta,lambda eta:1.,1.),2.,places=8)
    stripe_check.assertAlmostEqual(stripe_api.tau_g_derivative_at_turn(lambda eta:eta,lambda eta:1.,1.,step=1e-3),1.,places=5)
    with stripe_check.assertRaises(stripe_error):stripe_api.endpoint_regularized_kappa(lambda eta:1.)
    from msplatform.components.multi_reflection_tof.resolved_geometry import compile_dual_stripe_path_length_evaluator
    stripe_shape_contract=stripe_first['contract']
    stripe_path_functions=tuple(compile_dual_stripe_path_length_evaluator(stripe_shape_contract,value)
                                for value in ('set_1','set_2'))
    stripe_basis=stripe_api.identify_manufactured_basis_path_scales(stripe_shape_contract,
        basis_coefficients_c0_to_c5=(.83999,.75160,-7.52535,14.0242,-9.17661,2.08613))
    stripe_count=stripe_api.derive_native_stripe_branch_validation_sample_count(stripe_shape_contract)
    assert stripe_count==176
    stripe_numerics=stripe_api.NativeStripeSpatialReturnNumerics(
        kappa_derivative_step=stripe_shape_contract['dual_stripe_l0']['operating_seed_search']['kappa_derivative_step'],
        branch_validation_sample_count=stripe_count,**stripe_fixture['shape_numerics'])
    stripe_shape=stripe_api.solve_native_stripe_spatial_shape_branch(stripe_path_functions,
        entry_y_mm=stripe_api.project_y_from_theory_drift_mm(stripe_shape_contract,0.),
        drift_length_l_mm=340.,drift_direction_sign=1.,
        reference_relative_action_weight_ratio=stripe_basis.reference_relative_action_weight_ratio,
        geometry_input_identity_source='config/mr_physical_model_v2.json#dual_stripe.theory_profile',
        numerics=stripe_numerics)
    stripe_check.assertAlmostEqual(stripe_shape.relative_action_weight_ratio,-1.9981408612,places=8)
    stripe_check.assertAlmostEqual(stripe_shape.kappa_1,1.4889697387,places=8)
    assert abs(stripe_shape.kappa_prime)<2e-8
    assert stripe_shape.root_bracket[0]<=stripe_shape.relative_action_weight_ratio<=stripe_shape.root_bracket[1]
    stripe_materialized=stripe_api.materialize_native_stripe_spatial_return_root(stripe_shape,
        source_slow_energy_per_charge_v=5.,
        mirror_reduced_period_mm_per_sqrt_v=586.9264153996922/math.sqrt(4171.767483909065),
        axial_energy_per_charge_v=4171.767483909065)
    stripe_check.assertAlmostEqual(stripe_materialized.stripe_biases_v[0],-25.31809249,places=7)
    stripe_check.assertAlmostEqual(stripe_materialized.stripe_biases_v[1],50.35968780,places=7)
    for stripe_k in (25.5,31.5):
        stripe_period=8.913211876315327
        stripe_energy=stripe_api.exact_k_slow_energy_per_charge_v(stripe_shape,
            mirror_reduced_period_mm_per_sqrt_v=stripe_period,target_period_ratio=stripe_k)
        with localcontext() as stripe_decimal_context:
            stripe_decimal_context.prec=80
            stripe_expected=(Decimal(str(stripe_shape.drift_length_l_mm))*Decimal(str(stripe_shape.kappa_1))/
                             (Decimal(str(stripe_period))*Decimal(str(stripe_k))))**2
        stripe_check.assertAlmostEqual(stripe_energy,float(stripe_expected),places=12)
        stripe_return=stripe_api.materialize_native_stripe_spatial_return_root(stripe_shape,
            source_slow_energy_per_charge_v=stripe_energy,
            mirror_reduced_period_mm_per_sqrt_v=stripe_period,
            axial_energy_per_charge_v=4372.010347796059)
        stripe_check.assertAlmostEqual(stripe_return.continuous_oscillation_count,stripe_k,places=12)
        stripe_check.assertAlmostEqual(stripe_return.turning_pseudopotential_v,stripe_energy,places=12)
    for stripe_bad_k in (0.,-1.,math.nan,math.inf):
        with stripe_check.assertRaises(stripe_error):
            stripe_api.exact_k_slow_energy_per_charge_v(stripe_shape,
                mirror_reduced_period_mm_per_sqrt_v=8.913211876315327,target_period_ratio=stripe_bad_k)
    stripe_target_fixture=stripe_fixture['narrow_target']
    stripe_target=stripe_api.resolve_converging_prism_target(
        stripe_target_fixture['contract'],stripe_target_fixture['resolved'])
    assert stripe_target.keys()==set(stripe_target_fixture['expected_target_keys'])
    assert stripe_target['qualification']=='hard_boundary_clean_phase_engineering_target__not_3d_energy_or_field_qualification'
    assert stripe_target['width_contract']=={'dual_stripe':{'theory_profile':stripe_target_fixture['contract']['dual_stripe']['theory_profile']}}
    assert stripe_target['slow_energy_reference_per_charge_v']==5.374387143093758
    stripe_check.assertAlmostEqual(stripe_target['energy_tolerance_per_charge_v'],.05234301827329357)
    stripe_check.assertAlmostEqual(stripe_api.converging_design_potential_delta_v(
        stripe_target,-27.36410265968425,9.29765627041),.2053296122891533)
    assert stripe_api.converging_design_potential_delta_v(stripe_target,-27.36410265968425,0.)==0.
    print(json.dumps(dict(status='PASS',origins=stripe_origins,response_cases=len(stripe_fixture['responses']),
                         exact_k_cases=2,native_executions=0)))

if __name__=='__main__':main()
""",encoding='utf-8')
stripe_fixture_path=root/('installed-mr-stripe-fixture-'+sys.argv[2]+'.json')
stripe_fixture_path.write_text(json.dumps(fixture['mr_stripe']),encoding='utf-8')
stripe_args=[sys.executable,'-I','-B',str(stripe_script),
             json.dumps([str(value) for value in blocked_source_roots]),str(stripe_fixture_path)]
stripe_child=subprocess.run(stripe_args,cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=90,check=False)
assert stripe_child.returncode==0,stripe_child.stdout+stripe_child.stderr
stripe_report=json.loads(stripe_child.stdout)
assert stripe_report['status']=='PASS' and stripe_report['response_cases']==3 and stripe_report['exact_k_cases']==2
assert stripe_report['native_executions']==0
stripe_selected_path=pathlib.Path(stripe_report['origins']['dual_stripe_l0'])
stripe_original_bytes=stripe_selected_path.read_bytes()
stripe_held=stripe_selected_path.with_name(stripe_selected_path.name+'.missing-test-held')
assert not stripe_held.exists()
with temporarily_hide_selected(stripe_selected_path, stripe_held):
    stripe_missing=subprocess.run(stripe_args,cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
    assert stripe_missing.returncode!=0 and 'ModuleNotFoundError' in stripe_missing.stderr and 'msplatform.components.multi_reflection_tof.dual_stripe_l0' in stripe_missing.stderr,stripe_missing.stderr
    missing_rejected.append('mr_stripe_domain')
assert stripe_selected_path.read_bytes()==stripe_original_bytes
print('INSTALLED_MR_STRIPE_DOMAIN=PASS')
# MR_STRIPE_INSTALLED_END

# MR_OPERATING_PA_INSTALLED_BEGIN
# Actual installed identity/cache constructors; no SIMION execution or cache publication.
pa_operating_script=root/('installed-operating-pa-'+sys.argv[2]+'.py')
pa_operating_script.write_text(r"""import hashlib,importlib,importlib.abc,json,pathlib,sys,sysconfig
from unittest.mock import patch

def main():
    pa_authors=[pathlib.Path(value).resolve() for value in json.loads(sys.argv[1])]
    def pa_deny_reads(event,args):
        if event=='open' and args and isinstance(args[0],str):
            pa_open=pathlib.Path(args[0]).resolve()
            if any(pa_open.is_relative_to(value) for value in pa_authors):
                raise AssertionError('installed operating PA read author source '+str(pa_open))
    sys.addaudithook(pa_deny_reads)
    class PAInstalledOnly(importlib.abc.MetaPathFinder):
        def find_spec(self,fullname,path=None,target=None):
            if any(fullname==value or fullname.startswith(value+'.') for value in ('common','projects','integrations','tools')):
                raise AssertionError('installed operating PA imported forbidden owner '+fullname)
    sys.meta_path.insert(0,PAInstalledOnly())
    pa_fixture=json.loads(pathlib.Path(sys.argv[2]).read_text(encoding='utf-8'))
    pa_api=importlib.import_module('msplatform.adapters.simion.pa_identity')
    pa_store=importlib.import_module('msplatform.applications.pa_family_store')
    pa_resources=importlib.import_module('msplatform.adapters.simion.resources')
    pa_purelib=pathlib.Path(sysconfig.get_path('purelib')).resolve()
    assert pathlib.Path(pa_store.__file__).resolve()==pa_purelib/'msplatform/applications/pa_family_store.py'
    assert callable(pa_store.compose_operating_pa_group)
    assert not (pa_purelib/'msplatform/backends/simion/operating_pa_cache.py').exists()
    pa_module=pathlib.Path(pa_api.__file__).resolve()
    assert pa_module==pa_purelib/'msplatform/adapters/simion/pa_identity.py'
    pa_source=pa_module.read_bytes()
    assert len(pa_source)==pa_fixture['module_source']['bytes']
    assert hashlib.sha256(pa_source).hexdigest()==pa_fixture['module_source']['sha256']
    pa_root=pathlib.Path(sys.argv[3]);pa_root.mkdir(parents=True,exist_ok=False)
    pa_payload=bytes.fromhex(pa_fixture['payload_hex']);pa_base=pa_root/'base.pa';pa_base.write_bytes(pa_payload)
    pa_members=[]
    for pa_old_member in pa_fixture['expected_identity']['members']:
        pa_responses=[]
        for pa_index,pa_old_response in enumerate(pa_old_member['responses']):
            pa_input=pa_root/(pa_old_member['output_name']+'-response-'+str(pa_index)+'.pa')
            pa_input.write_bytes(pa_payload)
            pa_responses.append(dict(coordinate=pa_old_response['coordinate'],path=pa_input,
                basis_normalization_v=pa_old_response['basis_normalization_v'],applied_voltage_delta_v=pa_old_response['applied_voltage_delta_v']))
        pa_members.append(pa_api.operating_pa_member_identity(pa_old_member['output_name'],pa_base,pa_responses,pa_old_member['target_voltage_vector_v']))
    assert pa_members==pa_fixture['expected_identity']['members']
    pa_record=pa_fixture['expected_identity']['members'][0]['base_pa']
    # Already verified receipt metadata must not rehash even these tiny inputs.
    with patch.object(pa_api,'file_sha256',side_effect=AssertionError('unexpected PA rehash')):
        assert pa_api.content_identity_from_verified_record(pa_record,path=pa_base)==pa_record
    pa_explicit=pa_root/'explicit-composer.lua'
    pa_explicit.write_bytes(bytes.fromhex(pa_fixture['composer_hex']))
    pa_explicit_identity=pa_api.linear_basis_operating_pa_group_identity(pa_members,pa_format_version=2020,implementation_path=pa_explicit)
    assert pa_explicit_identity==pa_fixture['expected_identity']
    assert pa_api.canonical_operating_pa_cache_key(pa_explicit_identity)==pa_fixture['expected_cache_key']
    if sys.argv[4]=='missing':
        try:pa_api.linear_basis_operating_pa_group_identity(pa_members,pa_format_version=2020)
        except FileNotFoundError as pa_error:
            assert str(pa_error)=='installed SIMION native resource is missing: compose_standalone_pa.lua'
        else:raise AssertionError('default operating PA planning accepted missing selected Lua')
        print(json.dumps(dict(status='MISSING_REJECTED',explicit_path_works=True,module_origin=str(pa_module))))
        return
    pa_resource=pa_resources.native_resource_path('compose_standalone_pa.lua').resolve()
    assert pa_resource==pa_purelib/'msplatform/adapters/simion/resources/compose_standalone_pa.lua'
    pa_body=pa_resource.read_bytes()
    assert pa_body==bytes.fromhex(pa_fixture['composer_hex'])
    assert len(pa_body)==pa_fixture['composer_bytes']
    assert hashlib.sha256(pa_body).hexdigest()==pa_fixture['composer_sha256']
    pa_default_identity=pa_api.linear_basis_operating_pa_group_identity(pa_members,pa_format_version=2020)
    assert pa_default_identity==pa_fixture['expected_identity']==pa_explicit_identity
    assert pa_api.canonical_operating_pa_cache_key(pa_default_identity)==pa_fixture['expected_cache_key']
    assert pa_base.read_bytes()==pa_payload and pa_explicit.read_bytes()==pa_body
    print(json.dumps(dict(status='PASS',module_origin=str(pa_module),resource=str(pa_resource),cache_key=pa_fixture['expected_cache_key'],members=len(pa_members),native_executions=0)))

if __name__=='__main__':main()
""",encoding='utf-8',newline='')
pa_operating_fixture_path=root/('installed-operating-pa-fixture-'+sys.argv[2]+'.json')
pa_operating_fixture_path.write_text(json.dumps(fixture['mr_operating_pa']),encoding='utf-8')
pa_operating_args=[sys.executable,'-I','-B',str(pa_operating_script),
    json.dumps([str(value) for value in blocked_source_roots]),str(pa_operating_fixture_path)]
pa_operating_positive=subprocess.run(pa_operating_args+[str(root/('operating-pa-positive-'+sys.argv[2])),'positive'],
    cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=60,check=False)
assert pa_operating_positive.returncode==0,pa_operating_positive.stdout+pa_operating_positive.stderr
pa_operating_report=json.loads(pa_operating_positive.stdout)
assert pa_operating_report['status']=='PASS' and pa_operating_report['members']==2 and pa_operating_report['native_executions']==0
pa_operating_resource=pathlib.Path(pa_operating_report['resource'])
pa_operating_resource_before=pa_operating_resource.read_bytes()
pa_operating_held=pa_operating_resource.with_name(pa_operating_resource.name+'.missing-installed-test-held')
assert not pa_operating_held.exists()
with temporarily_hide_selected(pa_operating_resource, pa_operating_held):
    pa_operating_missing=subprocess.run(pa_operating_args+[str(root/('operating-pa-missing-'+sys.argv[2])),'missing'],
        cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=60,check=False)
    assert pa_operating_missing.returncode==0,pa_operating_missing.stdout+pa_operating_missing.stderr
    pa_operating_missing_report=json.loads(pa_operating_missing.stdout)
    assert pa_operating_missing_report['status']=='MISSING_REJECTED' and pa_operating_missing_report['explicit_path_works']
    missing_rejected.append('operating_pa_default_composer')
assert pa_operating_resource.read_bytes()==pa_operating_resource_before
print('INSTALLED_MR_OPERATING_PA=PASS')
# MR_OPERATING_PA_INSTALLED_END

# TOF_ACCEPTANCE_KERNELS_INSTALLED_BEGIN
# Original portable math budgets, not universal full-vector/JSON bitwise goldens.
tof_acceptance_script=root/('installed-tof-acceptance-'+sys.argv[2]+'.py')
tof_acceptance_script.write_text(r"""import hashlib,importlib,importlib.abc,json,pathlib,sys,sysconfig,unittest
from dataclasses import replace
import numpy as np
from scipy.special import ndtri

def main():
    authors=[pathlib.Path(value).resolve() for value in json.loads(sys.argv[1])]
    def deny(event,args):
        if event=='open' and args and isinstance(args[0],str):
            path=pathlib.Path(args[0]).resolve()
            if any(path.is_relative_to(value) for value in authors):
                raise AssertionError('installed TOF acceptance read author source '+str(path))
    sys.addaudithook(deny)
    class PureOnly(importlib.abc.MetaPathFinder):
        def find_spec(self,fullname,path=None,target=None):
            if any(fullname==value or fullname.startswith(value+'.') for value in
                   ('common','projects','integrations','tools','msplatform.backends','msplatform.execution')):
                raise AssertionError('installed TOF acceptance imported forbidden owner '+fullname)
    sys.meta_path.insert(0,PureOnly())
    fixture=json.loads(pathlib.Path(sys.argv[2]).read_text(encoding='utf-8'))
    names=('ideal_acceptance_design','ideal_acceptance_density','ideal_acceptance_linear_design','ideal_acceptance_experiment')
    modules={name:importlib.import_module('msplatform.assembly.models.oa_tof.'+name) for name in names}
    purelib=pathlib.Path(sysconfig.get_path('purelib')).resolve();origins={}
    for name,module in modules.items():
        path=pathlib.Path(module.__file__).resolve()
        assert path==purelib/'msplatform/assembly/models/oa_tof'/(name+'.py')
        content=path.read_bytes()
        assert len(content)==fixture['sources'][name]['bytes']
        assert hashlib.sha256(content).hexdigest()==fixture['sources'][name]['sha256']
        origins[name]=str(path)
    design,density,linear,population=(modules[name] for name in names)
    from msplatform.assembly.models.oa_tof.ideal_source_comparison import NumericalSourceSpec,IdealWorkingPoint
    from msplatform.assembly.models.oa_tof.ideal_time_of_flight import ReflectronGeometry,InnerSolution,exact_total_normalized_time_from_state
    from msplatform.assembly.models.oa_tof.ideal_acceptance_theory import coefficient_report
    from msplatform.components.orthogonal_accelerator.three_zone_ideal_theory import OuterGeometry,derive_three_zone_state
    check=unittest.TestCase()
    spec=NumericalSourceSpec(**fixture['spec']);outer=OuterGeometry(**fixture['outer'])
    mirror=ReflectronGeometry(**fixture['mirror']);inner=InnerSolution(**fixture['inner']);affine=spec.affine()
    point=IdealWorkingPoint(affine,derive_three_zone_state(affine,outer,inner.eta),mirror,inner,fixture['focus_drift_mm'],None)
    q=design.prepare_source_quadrature(spec,**fixture['quadrature'])
    assert q.weights.size==96
    check.assertAlmostEqual(float(q.weights.sum()),1.,places=14)
    check.assertAlmostEqual(float(q.weights@q.position_offset_mm),0.,places=14)
    check.assertAlmostEqual(float(q.weights@q.position_offset_mm**2),2.8**2/12,places=14)
    check.assertAlmostEqual(float(q.weights@q.residual_m_per_s**2),100.,places=11)
    envelope=design.finite_source_envelope(spec,point,2.8,60.)
    y=np.linspace(-1.4,1.4,1001)[:,None];residual=np.linspace(-60.,60.,201)[None,:]
    velocity=spec.center_velocity_m_per_s+spec.velocity_slope_m_per_s_per_mm*y+residual
    chi=velocity*affine.time_scale_s_sqrt_v_per_mm*1e3
    energy=point.state.repeller_v-point.state.field1_v_per_mm*(spec.center_x_mm+y)+chi**2
    check.assertAlmostEqual(envelope['energy_min_v'],float(energy.min()),places=10)
    check.assertAlmostEqual(envelope['energy_max_v'],float(energy.max()),places=10)
    assert envelope['minimum_repeller_turn_mm']>0
    with check.assertRaisesRegex(design.DesignDomainError,'first acceleration'):
        design.finite_source_envelope(spec,point,3.,60.)
    with check.assertRaisesRegex(design.DesignDomainError,'repeller'):
        design.finite_source_envelope(spec,point,2.8,100000.)
    with check.assertRaisesRegex(ValueError,'must match'):
        design.finite_source_envelope(replace(spec,center_x_mm=1.6),point,2.8,60.)
    offset=np.linspace(-1.4,1.4,17);residual=np.linspace(-50.,50.,17)
    def times(x,r):
        chi=(spec.center_velocity_m_per_s+spec.velocity_slope_m_per_s_per_mm*x+r)*affine.time_scale_s_sqrt_v_per_mm*1e3
        return np.asarray(exact_total_normalized_time_from_state(point.state,mirror,inner,spec.center_x_mm+x,chi,point.focus_drift_mm))*affine.time_scale_s_sqrt_v_per_mm*1e6
    derivative=density.compute_residual_time_derivative(spec,point,offset,residual)
    np.testing.assert_allclose(derivative,(times(offset,residual+.02)-times(offset,residual-.02))/(2*.02),rtol=1e-6,atol=1e-11)
    settings=fixture['density_settings'];result=density.compute_population_density(spec,point,**settings)
    assert len(result.time_grid_us)==len(result.time_density_per_us)==len(result.mass_grid_da)==len(result.mass_density_per_da)==2001
    check.assertLess(abs(result.summary['probability_integration_error']),1e-7)
    check.assertAlmostEqual(float(np.trapezoid(result.mass_density_per_da,result.mass_grid_da)),result.summary['integrated_probability'],places=7)
    assert result.summary['minimum_absolute_residual_derivative_bound_us_per_m_per_s']>0
    assert result.summary['metric_kind']=='population_pushforward_density_not_finite_particle_kde'
    refined=density.compute_population_density(spec,point,**(settings|dict(position_order=128,grid_points=4001)))
    check.assertLess(abs(refined.summary['resolution_mass']/result.summary['resolution_mass']-1),1e-4)
    assert 40190.<refined.summary['resolution_mass']<40200.
    with check.assertRaises(ValueError):density.compute_population_density(spec,point,**(settings|dict(residual_sigma_m_per_s=0.)))
    with check.assertRaisesRegex(ArithmeticError,'root_iterations'):
        density.compute_population_density(spec,point,**(settings|dict(root_iterations=2)))
    blocked=replace(point,inner=replace(inner,stage2_field_v_per_mm=.1))
    with check.assertRaisesRegex(design.DesignDomainError,'backplate'):
        density.compute_population_density(spec,blocked,**settings)
    folded=replace(point,inner=replace(inner,stage2_field_v_per_mm=.01),reflectron=replace(mirror,stage2_length_mm=100000.))
    with check.assertRaisesRegex(design.DesignDomainError,'monotonicity'):
        density.compute_population_density(spec,folded,**settings)
    controls=fixture['linear_controls'];solved=linear.solve_linear_third_order_design(spec,mirror,**controls)
    np.testing.assert_allclose(solved.report['zone_lengths_mm'],[3.25,5.1,11.9],rtol=2e-8)
    np.testing.assert_allclose(solved.report['fields_v_per_mm'],[250/3.25,48.15003152685739,136.1087818397458,9.880402594970798],rtol=2e-8)
    assert solved.report['equation_closed'] and not solved.report['particle_peak_optimization_performed']
    check.assertAlmostEqual(solved.report['fourth_order_coefficient_ns_per_mm4'],.261432,places=5)
    with check.assertRaises(linear.LinearDesignError) as error:
        linear.solve_linear_third_order_design(spec,mirror,**(controls|dict(condition_limit=1.)))
    assert error.exception.reason=='SINGULAR_OR_ILL_CONDITIONED_EQUATION_MATRIX'
    with check.assertRaises(linear.LinearDesignError) as error:
        linear.solve_linear_third_order_design(spec,mirror,**(controls|dict(center_to_grid1_mm=10.,grid2_voltage_fraction=.5,reflectron_stage1_voltage_v=1200.)))
    assert error.exception.reason=='NO_POSITIVE_FIELD_SOLUTION'
    fixed={k:v for k,v in controls.items() if k!='reflectron_stage1_voltage_v'}
    fixed.update(total_accel_length_mm=20.25,length_tolerance_mm=1e-7,root_xtol_v=1e-10)
    roots=linear.find_fixed_length_designs(spec,mirror,**(fixed|dict(stage1_voltage_grid_v=list(np.arange(1690.,1711.,1.)))))
    assert roots
    closest=min(roots,key=lambda value:abs(value.point.inner.stage1_voltage_drop_v-controls['reflectron_stage1_voltage_v']))
    check.assertAlmostEqual(closest.point.inner.stage1_voltage_drop_v,controls['reflectron_stage1_voltage_v'],places=6)
    for root in roots:
        assert abs(sum(root.report['zone_lengths_mm'])-20.25)<1e-7
        assert not root.report['fixed_length_equation']['all_roots_in_continuous_domain_proved']
    multiple=linear.find_fixed_length_designs(replace(spec,center_x_mm=4.5),mirror,**(fixed|dict(field1_v_per_mm=50.,center_to_grid1_mm=4.5,grid2_voltage_fraction=.99,stage1_voltage_grid_v=list(np.arange(1300.,1950.,15.)))))
    assert len(multiple)==2
    np.testing.assert_allclose([v.point.inner.stage1_voltage_drop_v for v in multiple],[1765.1587877126208,1791.7631558603202],atol=1e-6)
    with check.assertRaises(ValueError):
        linear.find_fixed_length_designs(spec,mirror,**(fixed|dict(stage1_voltage_grid_v=[1700.,1700.])))
    # Same existing math composition used by acceptance workflow, without its owner/I/O shell.
    placed=population.source_at_point(spec,solved.point)
    assert placed.center_x_mm==solved.point.design_source.center_extraction_position_mm
    chain_q=design.prepare_source_quadrature(placed,**fixture['moments_controls'])
    chain=population.exact_population_moments(placed,solved.point,chain_q,envelope_sigma=6.)
    assert chain['node_count']==288 and not chain['fwhm_claim']
    # Original independent variance/decomposition budgets use the original fixture point.
    original_q=design.prepare_source_quadrature(spec,**fixture['moments_controls'])
    moments=population.exact_population_moments(spec,point,original_q,envelope_sigma=6.)
    exact_velocity=spec.center_velocity_m_per_s+spec.velocity_slope_m_per_s_per_mm*original_q.position_offset_mm+original_q.residual_m_per_s
    exact_chi=exact_velocity*affine.time_scale_s_sqrt_v_per_mm*1e3
    exact=np.asarray(exact_total_normalized_time_from_state(point.state,mirror,inner,spec.center_x_mm+original_q.position_offset_mm,exact_chi,point.focus_drift_mm))*affine.time_scale_s_sqrt_v_per_mm*1e9
    mean=float(original_q.weights@exact);variance=float(original_q.weights@(exact-mean)**2)
    check.assertAlmostEqual(moments['variance_ns2'],variance,places=12)
    check.assertAlmostEqual(moments['conditional_mean_variance_ns2']+moments['conditional_thickness_variance_ns2'],variance,places=10)
    assert abs(moments['variance_decomposition_residual_ns2'])<1e-10
    assert moments['conditional_mean_variance_ns2']>0 and moments['conditional_thickness_variance_ns2']>0 and not moments['fwhm_claim']
    zero_q=design.prepare_source_quadrature(spec,**fixture['zero_controls'])
    zero=population.exact_population_moments(spec,point,zero_q,envelope_sigma=6.)
    assert zero['conditional_thickness_variance_ns2']<1e-20
    with check.assertRaisesRegex(ValueError,'field regions'):
        population.exact_population_moments(spec,replace(point,inner=replace(inner,stage1_voltage_drop_v=1999.)),zero_q,envelope_sigma=6.)
    midpoint=population.midpoint_population(spec,**fixture['midpoint_controls'])
    np.testing.assert_array_equal(midpoint.particle_id,np.arange(1,25))
    expected_x=np.repeat(np.array([-.75,-.25,.25,.75]),6)
    expected_r=np.tile(ndtri((np.arange(6)+.5)/6)*10.,4)
    np.testing.assert_allclose(midpoint.source_x_mm-spec.center_x_mm,expected_x)
    np.testing.assert_allclose(midpoint.residual_m_per_s,expected_r)
    np.testing.assert_allclose(midpoint.velocity_z_m_per_s,spec.center_velocity_m_per_s+spec.velocity_slope_m_per_s_per_mm*expected_x+expected_r)
    assert not hasattr(midpoint,'weights')
    with check.assertRaises(ValueError):population.midpoint_population(spec,full_width_mm=1.,residual_sigma_m_per_s=10.,position_order=2.5,residual_order=4)
    good=dict(full_cohort_reachable=True,peak_metrics=dict(mass_resolution=25000.))
    assert population.accepted(good,25000.)
    assert not population.accepted(good|dict(full_cohort_reachable=False),25000.)
    for value in (None,float('nan'),float('inf'),24999.):assert not population.accepted(good|dict(peak_metrics=dict(mass_resolution=value)),25000.)
    assert not population.accepted(dict(full_cohort_reachable=True),25000.)
    coefficients=coefficient_report(solved.point,full_width_mm=2.8,residual_sigma_m_per_s=10.,order=6,position_order=12)
    assert coefficients['coefficient_convention']=='Taylor coefficients = derivatives / factorial; a0 is center TOF'
    json.dumps(dict(density=result.summary,linear=solved.report,moments=moments,coefficients=coefficients),allow_nan=False)
    print(json.dumps(dict(status='PASS',origins=origins,source_nodes=96,density_points=2001,multiple_roots=len(multiple),midpoint_ids=midpoint.particle_id.tolist(),native_executions=0)))

if __name__=='__main__':main()
""",encoding='utf-8',newline='')
tof_acceptance_fixture_path=root/('installed-tof-acceptance-fixture-'+sys.argv[2]+'.json')
tof_acceptance_fixture_path.write_text(json.dumps(fixture['tof_acceptance_kernels']),encoding='utf-8')
tof_acceptance_args=[sys.executable,'-I','-B',str(tof_acceptance_script),
    json.dumps([str(value) for value in blocked_source_roots]),str(tof_acceptance_fixture_path)]
tof_acceptance_child=subprocess.run(tof_acceptance_args,cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=90,check=False)
assert tof_acceptance_child.returncode==0,tof_acceptance_child.stdout+tof_acceptance_child.stderr
tof_acceptance_report=json.loads(tof_acceptance_child.stdout)
assert tof_acceptance_report['status']=='PASS' and tof_acceptance_report['native_executions']==0
assert tof_acceptance_report['source_nodes']==96 and tof_acceptance_report['density_points']==2001 and tof_acceptance_report['multiple_roots']==2
assert tof_acceptance_report['midpoint_ids']==list(range(1,25))
for tof_acceptance_name in ('ideal_acceptance_design','ideal_acceptance_density','ideal_acceptance_linear_design','ideal_acceptance_experiment'):
    tof_acceptance_selected=pathlib.Path(tof_acceptance_report['origins'][tof_acceptance_name])
    tof_acceptance_original=tof_acceptance_selected.read_bytes()
    tof_acceptance_held=tof_acceptance_selected.with_name(tof_acceptance_selected.name+'.missing-installed-test-held')
    assert not tof_acceptance_held.exists()
    with temporarily_hide_selected(tof_acceptance_selected, tof_acceptance_held):
        tof_acceptance_missing=subprocess.run(tof_acceptance_args,cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
        assert tof_acceptance_missing.returncode!=0 and 'ModuleNotFoundError' in tof_acceptance_missing.stderr and ('msplatform.assembly.models.oa_tof.'+tof_acceptance_name) in tof_acceptance_missing.stderr,tof_acceptance_missing.stderr
        missing_rejected.append('tof_acceptance_'+tof_acceptance_name)
    assert tof_acceptance_selected.read_bytes()==tof_acceptance_original
print('INSTALLED_TOF_ACCEPTANCE_KERNELS=PASS')
# TOF_ACCEPTANCE_KERNELS_INSTALLED_END

# TOF_WORKFLOW_INSTALLED_BEGIN
tof_workflow_script=root/('installed-tof-workflow-'+sys.argv[2]+'.py')
tof_workflow_script.write_text(r"""import copy,csv,hashlib,importlib,importlib.abc,json,os,pathlib,sys,sysconfig

from contextlib import contextmanager
import time

@contextmanager
def section_timing(section, case):
    started = time.perf_counter_ns()
    try:
        yield
    finally:
        try:
            print('INSTALLED_SECTION_TIMING='+json.dumps(dict(section=section, case=case,
                elapsed_ns=time.perf_counter_ns()-started, exception=sys.exc_info()[0] is not None)), flush=True)
        except BaseException:
            pass  # Timing output must never mask the observed operation.

def main():
    authors=[pathlib.Path(value).resolve() for value in json.loads(sys.argv[1])]
    def guard(event,args):
        if event=='open' and args and isinstance(args[0],str):
            path=pathlib.Path(args[0]).resolve()
            if any(path.is_relative_to(value) for value in authors):raise AssertionError('TOF workflow read checkout '+str(path))
        if event=='subprocess.Popen' and args and pathlib.Path(str(args[0])).name.lower() in ('git','git.exe'):
            raise AssertionError('installed TOF workflow attempted Git lookup')
    sys.addaudithook(guard)
    class InstalledOnly(importlib.abc.MetaPathFinder):
        def find_spec(self,fullname,path=None,target=None):
            if any(fullname==value or fullname.startswith(value+'.') for value in ('common','projects','integrations','tools')):
                raise AssertionError('installed TOF workflow imported forbidden owner '+fullname)
    sys.meta_path.insert(0,InstalledOnly())
    fixture=json.loads(pathlib.Path(sys.argv[2]).read_text(encoding='utf-8'))
    modules={name:importlib.import_module(name) for name in fixture['sources']}
    purelib=pathlib.Path(sysconfig.get_path('purelib')).resolve();origins={}
    for name,module in modules.items():
        source=pathlib.Path(module.__file__).resolve()
        assert source==purelib.joinpath(*name.split('.')).with_suffix('.py')
        raw=source.read_bytes();expected=fixture['sources'][name]
        assert len(raw)==expected['bytes'] and hashlib.sha256(raw).hexdigest()==expected['sha256']
        origins[name]=str(source)
    if sys.argv[4]=='origins':
        print('TOF_WORKFLOW_REPORT='+json.dumps(dict(status='ORIGINS_ONLY',origins=origins)));return
    from msplatform.execution.context import load_environment
    from msplatform.execution.resources import resource_path as execution_resource_path
    from msplatform.storage import ArtifactStore
    from msplatform.io.manifest_records import verify_record
    case_root=pathlib.Path(sys.argv[3]);case_root.mkdir(parents=True,exist_ok=False)
    input_root=case_root/'explicit-authoring';input_root.mkdir()
    receipt_root=case_root/'explicit-receipts';receipt_root.mkdir()
    analysis=input_root/'analysis/custom-analysis.json';analysis.parent.mkdir();analysis.write_bytes(bytes.fromhex(fixture['analysis_hex']))
    receipt=receipt_root/'scalar/custom-scalar.json';receipt.parent.mkdir();receipt.write_bytes(bytes.fromhex(fixture['receipt_hex']))
    assert hashlib.sha256(receipt.read_bytes()).hexdigest().upper()==fixture['receipt_sha256']
    assert json.loads(receipt.read_text(encoding='utf-8'))['role']=='test_owned_scalar_reference'
    reference=copy.deepcopy(fixture['reference']);reference['analysis_contract']='analysis/custom-analysis.json'
    reference_path=input_root/'reference/custom-reference.json';reference_path.parent.mkdir();reference_path.write_text(json.dumps(reference),encoding='utf-8')
    configs={};config_paths={}
    for name,value in fixture['configs'].items():
        value=copy.deepcopy(value)
        if value['role']=='ideal_acceptance_theory':value['reference_config']='reference/custom-reference.json'
        else:value['analysis_contract']='analysis/custom-analysis.json'
        if value['role']=='ideal_source_slope_scan':value['historical_slope_receipt']['path']='scalar/custom-scalar.json'
        path=input_root/(name+'.json');path.write_text(json.dumps(value),encoding='utf-8');configs[name]=value;config_paths[name]=path
    input_before={str(path):path.read_bytes() for parent in (input_root,receipt_root) for path in parent.rglob('*') if path.is_file()}
    host_policy=case_root/'host-policy.json';host_policy.write_bytes(bytes.fromhex(fixture['host_policy_hex']))
    assert hashlib.sha256(host_policy.read_bytes()).hexdigest()==fixture['host_policy_sha256']
    capacity_resource=execution_resource_path('artifact_capacity_policy.json');capacity_original=capacity_resource.read_bytes()
    capacity_policy=json.loads(capacity_original);capacity_policy.update(target_gib=1,minimum_free_gib=64/1024)
    capacity_path=case_root/'test-capacity-policy.json';capacity_path.write_text(json.dumps(capacity_policy),encoding='utf-8')
    stage_path=case_root/'stages.json'
    stage_path.write_text(json.dumps(dict(schema_version=1,role='execution_stage_policy',stages={role:dict(
        limits=dict(wall_clock_seconds=120,transient_run_directory_bytes=268435456,process_tree_working_set_bytes=2147483648,
                    minimum_system_available_memory_bytes=1073741824,compact_final_retained_bytes=67108864,automatic_retry_count=0),
        artifact_retention=dict(policy_version=1,**{'class':'compact','reason':None}))
        for role in ('ideal_source_comparison','ideal_source_slope_scan','ideal_acceptance_theory')})),encoding='utf-8')
    workspace=case_root/'workspace'
    execution_root=case_root/'exec'
    deployment=case_root/'environment.json'
    deployment.write_text(json.dumps(dict(schema_version=1,role='execution_environment',tools=dict(python=sys.executable,powershell=fixture['powershell']),
        policy=dict(host_state_path=fixture['host_state_path'],policy_path=str(host_policy),
                    execution_root=str(execution_root),capacity_policy_path=str(capacity_path)),
        profiles=dict(installed_tof_test=dict(stage_policy_path=str(stage_path))))),encoding='utf-8')
    context=load_environment(deployment,workspace=workspace,profile='installed_tof_test')
    assert context.capacity_policy_path==capacity_path and context.stage_policy_path==stage_path
    assert context.execution_root==execution_root
    api=modules['msplatform.applications.oa_ideal_source'];store=ArtifactStore(case_root/'store')
    from unittest.mock import patch as _timing_patch
    timing_counts={}
    timing_case=[None]
    def counted(label, function):
        def invoke(*args, **kwargs):
            try: return function(*args, **kwargs)
            finally:
                try: timing_counts[label]=timing_counts.get(label,0)+1
                except BaseException: pass
        return invoke
    def timed(label, function):
        def invoke(*args, **kwargs):
            begin=time.perf_counter_ns(); failure=None; counts_before=dict(timing_counts)
            try:
                return function(*args, **kwargs)
            except BaseException as exc:
                failure=type(exc).__module__+'.'+type(exc).__qualname__
                raise
            finally:
                try:
                    span=dict(label=label, case=timing_case[0], start_ns=begin, end_ns=time.perf_counter_ns(), exception=failure, counts_before=counts_before, counts_after=dict(timing_counts))
                    print('TOF_OWNER_SPAN='+json.dumps(span), flush=True)
                except BaseException: pass
        return invoke
    import msplatform.execution.inputs as _timing_inputs
    import msplatform.execution.run_session as _timing_session
    _timing_inputs.enumerate_python_sources=timed('enumerate_python_sources', _timing_inputs.enumerate_python_sources)
    import msplatform.io.manifest_records as _timing_records
    _timing_records.freeze_file=counted('freeze_file', _timing_records.freeze_file)
    _timing_inputs.verify_record=counted('inputs.verify_record', _timing_inputs.verify_record)
    _timing_inputs.freeze_python_package=timed('freeze_python_package', _timing_inputs.freeze_python_package)
    _timing_session.verify_record=counted('session.verify_record', _timing_session.verify_record)
    _timing_session.RunSession.add_inputs=timed('RunSession.add_inputs', _timing_session.RunSession.add_inputs)
    api.verify_record=counted('owner.verify_record', api.verify_record)
    original_freeze=api._freeze_worker_package
    original_invoke=api._invoke_worker
    def invoke_with_process_span(session, *args, **kwargs):
        with _timing_patch.object(session, 'run_process', side_effect=timed('session.run_process', session.run_process)):
            return timed('_invoke_worker', original_invoke)(session, *args, **kwargs)
    api._freeze_worker_package=timed('_freeze_worker_package', original_freeze)
    api._invoke_worker=invoke_with_process_span

    def run_id(label):return '20261111_220000__test__python__installed-tof-'+case_root.name+'-'+label.replace('_','-')
    def failed_run_path(identity):
        with store._db() as db:asset=db.execute('SELECT asset_id FROM native_run_ids WHERE run_id=?',(identity,)).fetchone()[0]
        return pathlib.Path(store.asset_status(asset)['path'])/'runs'/identity
    def assert_owner(run,identity,*,managed=None,success=True):
        if managed is not None:
            assert managed['status']==('success' if success else 'failed') and managed['writers_confirmed'] is True
            assert managed['resume_action'] is None and managed['capacity_session']['role']=='store_native_stage_capacity'
            verify_record('installed TOF terminal manifest',managed['manifest'])
            assert store.inspect_run(managed['store_run_id'])==pathlib.Path(managed['store_run_path'])
            selected_capacity=managed['capacity_session']['capacity_policy']
        else:
            selected_capacity=json.loads((run/'logs/capacity_session.json').read_text(encoding='utf-8'))['capacity_policy']
        assert pathlib.Path(selected_capacity['source_record']['path'])==capacity_path
        assert selected_capacity['snapshot']==capacity_policy
        verify_record('installed TOF TEST capacity source',selected_capacity['source_record'])
        verify_record('installed TOF frozen capacity policy',selected_capacity['frozen_record'])
        assert json.loads(pathlib.Path(selected_capacity['frozen_record']['path']).read_text(encoding='utf-8'))==capacity_policy
        manifest=json.loads((run/'run_manifest.json').read_text(encoding='utf-8'))
        assert manifest['run_id']==identity and manifest['status']==('success' if success else 'failed')
        for record in manifest['outputs']:verify_record('installed TOF manifest output',record)
        completion=json.loads((run/'results/execution_completion.json').read_text(encoding='utf-8'))
        operations=completion['writer_completion']['operations']
        releases={row['release_id']:row['completion_receipt']['host_release'] for row in completion['writer_completion']['resource_releases']}
        if success:
            assert [row['operation_id'] for row in operations]==['scientific_analysis']
            observation=operations[0]['observation']
            assert observation['exit_confirmed'] is True and observation['returncode']==0
            assert observation['process_id']>0 and observation['process_started_at_utc_ticks']>0
            release=releases[operations[0]['resource_release_id']]
            assert release['inherited'] is False and release['error'] is None and release['result']==dict(status='released',token=release['token'])
        else:assert operations==[] and releases=={}
        return managed,completion
    inherited={key:os.environ.get(key) for key in ('MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN','MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID','MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE')}
    records=[]
    retained=os.environ.get('MASS_SPECTROMETRY_INSTALLED_CORE_ARTIFACT_DIR')
    def retain_case(run,label):
        if not retained:return
        evidence=pathlib.Path(retained)/'tof-workflow-cases'/case_root.name/label
        evidence.mkdir(parents=True,exist_ok=False)
        for relative in ('run_config.json','summary.json','run_manifest.json',
                         'inputs/scientific_request.json','results/execution_completion.json',
                         'results/scientific_completion.json','results/scientific_environment.json',
                         'logs/capacity_session.json','logs/scientific_module.stdout.log'):
            source=run/relative
            if source.is_file():
                destination=evidence/relative;destination.parent.mkdir(parents=True,exist_ok=True)
                destination.write_bytes(source.read_bytes())
    try:
        for key in inherited:os.environ[key]=''
        if sys.argv[4]=='resource_missing':
            identity=run_id('missing-resource')
            try:api.execute(config_paths['basic'],input_root=input_root,context=context,seed=9,run_id=identity,artifact_store=store)
            except FileNotFoundError as error:
                assert 'frozen_python_package.ps1' in str(error)
                outer=next(note.removeprefix('Store run_id: ') for note in error.__notes__ if note.startswith('Store run_id: '))
                state=store.run_status(outer)
                assert (state['execution_status'],state['publication_status'])==('failed','unpublished')
            else:raise AssertionError('missing selected frozen executor resource accepted')
            run=failed_run_path(identity)
            retain_case(run,'missing-resource')
            result,completion=assert_owner(run,identity,success=False)
            assert completion['exception']['type']=='FileNotFoundError'
            assert 'frozen_python_package.ps1' in completion['exception']['message']
            print('TOF_WORKFLOW_REPORT='+json.dumps(dict(status='RESOURCE_MISSING_REJECTED',origins=origins,failed_run=str(run),operations=0)));return
        basic_parent=None;parent_before=None
        cases=(('basic',9,None),('resume',9,None),('single_candidate',41,2),('fixed_length',41,2),('slope',73,None))
        for name,seed,workers in cases:
            timing_case[0]=name
            selected='basic' if name=='resume' else name
            identity=run_id(name)
            arguments=dict(input_root=input_root,context=context,seed=seed,run_id=identity,artifact_store=store)
            if workers is not None:arguments['max_workers']=workers
            if name=='slope':arguments['receipt_root']=receipt_root
            if name=='resume':arguments['resume_from']=basic_parent
            with section_timing('tof_owner',name):
                managed=api.execute(config_paths[selected],**arguments)
            run=pathlib.Path(managed['run_directory'])
            retain_case(run,name)  # Actual producer bytes before any consumer assertion.
            assert run==pathlib.Path(store.asset_status(managed['store_stage_asset_id'])['path'])/'runs'/identity
            result,owner_completion=assert_owner(run,identity,managed=managed)
            config=json.loads((run/'run_config.json').read_text(encoding='utf-8'))
            assert config['run_instance']['seed']==seed and 'formal_gate_passed' not in config
            assert config['parameters']['scientific_role']==configs[selected]['role']
            scientific_request=json.loads((run/'inputs/scientific_request.json').read_text(encoding='utf-8'))
            assert scientific_request['schema_version']==1 and scientific_request['role']=='oa_tof_design_scientific_request'
            assert scientific_request['module']=='msplatform.applications.oa_ideal_worker'
            for role,record in scientific_request['scientific_inputs'].items():
                verify_record('installed TOF frozen '+role,record)
                assert pathlib.Path(record['path']).is_relative_to(run/'inputs')
                assert record['sha256']==config['input_sha256'][role]
            assert pathlib.Path(config['selected_scientific_sources']['analysis_contract']['source_path'])==analysis
            if name in ('single_candidate','fixed_length'):
                assert pathlib.Path(config['selected_scientific_sources']['reference_config']['source_path'])==reference_path
            if name=='slope':assert pathlib.Path(config['selected_scientific_sources']['historical_slope_receipt']['source_path'])==receipt
            package=json.loads(pathlib.Path(scientific_request['package_receipt']['path']).read_text(encoding='utf-8'))
            verify_record('installed TOF frozen package receipt',scientific_request['package_receipt'])
            verify_record('installed TOF selected frozen executor',scientific_request['executor'])
            files={str(pathlib.Path(row['path']).resolve()):row for row in package['files']}
            for path,row in files.items():assert hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest().upper()==row['sha256']
            execution=json.loads(pathlib.Path(scientific_request['outputs']['environment']).read_text(encoding='utf-8'))
            # Actual sole executor schema1: returned only after module success and
            # final immutable-package verification; no RF schema2/status wrapper.
            assert execution['schema_version']==1 and execution['module_invoked'] is True
            assert execution['module']==scientific_request['module']
            assert pathlib.Path(execution['working_directory'])==pathlib.Path(scientific_request['working_directory'])
            assert [pathlib.Path(value).resolve() for value in execution['package_roots']]==[pathlib.Path(value).resolve() for value in package['package_roots']]
            assert execution['python_no_user_site'] is True and execution['python_no_bytecode'] is True
            assert pathlib.Path(execution['python_executable']).resolve()==pathlib.Path(sys.executable).resolve()
            assert pathlib.Path(execution['python_prefix']).resolve()==pathlib.Path(sys.prefix).resolve()
            assert {row['name'] for row in execution['third_party']}==set(scientific_request['distribution_names'])
            assert {row['name'] for row in execution['frozen_modules']}==set(scientific_request['required_modules'])
            for row in execution['frozen_modules']:
                assert str(pathlib.Path(row['origin']).resolve()) in files
            stdout=pathlib.Path(scientific_request['outputs']['stdout']).read_text(encoding='utf-8')
            worker_origins=[json.loads(line.split('=',1)[1]) for line in stdout.splitlines() if line.startswith('OA_TOF_WORKER_ORIGIN=')]
            assert worker_origins and all(type(row['pid']) is int and row['pid']>0 for row in worker_origins)
            for row in worker_origins:
                for origin in row['modules'].values():assert str(pathlib.Path(origin).resolve()) in files
            if name in ('single_candidate','fixed_length'):
                assert len({row['pid'] for row in worker_origins})>=2
                assert any('msplatform.applications.oa_ideal_acceptance' in row['modules'] for row in worker_origins)
            scientific=json.loads(pathlib.Path(scientific_request['outputs']['completion']).read_text(encoding='utf-8'))
            assert scientific['request_sha256']==hashlib.sha256((run/'inputs/scientific_request.json').read_bytes()).hexdigest().upper()
            assert scientific['result']['summary']['status']=='success'
            summary=json.loads((run/'summary.json').read_text(encoding='utf-8'))
            assert summary['status']=='success'
            if name!='slope':assert 'formal_gate_passed' not in summary
            if name in ('basic','resume'):
                assert summary['completed_cases']==summary['planned_cases']==4
                assert summary['reused_cases']==(4 if name=='resume' else 0)
            case_rows=0
            if name in ('basic','resume'):
                assert list((run/'results').glob('*.png')) and list((run/'results').glob('*.svg'))
            if name in ('single_candidate','fixed_length'):
                from msplatform.results.oa_ideal_source import open_ideal_table
                from msplatform.applications.results_export import export_csv
                product_dir=run/'results'
                source_manifest=json.loads((run/'run_manifest.json').read_bytes())
                assert not list(product_dir.glob('*.csv'))
                scopes={'equations': [product_dir/'all_theory_equations.parquet'],
                    'population-density': sorted(product_dir.glob('*__population*.parquet')),
                    'particles': sorted(product_dir.glob('*__seed*.parquet'))}
                assert summary['completed_confirmations']>0 and summary['global_maximum_proved'] is False
                assert scopes['particles'] and (name!='fixed_length' or scopes['population-density'])
                for table_name, paths in scopes.items():
                    for index,path in enumerate(paths):
                        matches=[row for row in source_manifest['outputs'] if pathlib.Path(row['path']).resolve()==path]
                        assert len(matches)==1,path
                        record=matches[0]
                        with open_ideal_table(record,table_name,batch_size=31) as (schema,batches):
                            rows=[row for batch in batches for row in batch.to_pylist()]
                        if table_name=='particles':
                            assert sorted(row['particle_id'] for row in rows)==list(range(1,101)),path
                            case_rows+=1
                        if index==0:
                            external=case_root/(name+'-'+table_name+'.csv')
                            export_csv('oa-ideal-acceptance',record,external,table=table_name,artifact_root=store.root)
                            with external.open(encoding='utf-8',newline='') as stream:
                                observed=csv.DictReader(stream)
                                assert observed.fieldnames==schema.names
                                assert list(observed)==[{key: '' if value is None else str(value)
                                    for key,value in row.items()} for row in rows],table_name
                        verify_record('exported TOF table remains immutable',record)
                assert case_rows>0
            else:
                product_dir=run/'results'
                source_manifest=json.loads((run/'run_manifest.json').read_bytes())
                assert not list(product_dir.rglob('*.csv'))
                from msplatform.results.oa_ideal_source import open_ideal_case_table
                particle_tables=sorted(product_dir.glob('*__particles.parquet'))
                expected_tables=(summary['completed_cases'] if name!='slope' else
                                 sum(group['completed_replicates'] for group in summary['groups']))
                assert len(particle_tables)==expected_tables>0,(name,particle_tables)
                for path in particle_tables:
                    report_path=path.with_name(path.name.removesuffix('__particles.parquet')+'.json')
                    table_records=[row for row in source_manifest['outputs']
                                   if pathlib.Path(row['path']).resolve()==path]
                    report_records=[row for row in source_manifest['outputs']
                                    if pathlib.Path(row['path']).resolve()==report_path]
                    assert len(table_records)==len(report_records)==1,(path,report_path)
                    with open_ideal_case_table(report_records[0],batch_size=31) as (_,batches):
                        report=json.loads(report_path.read_bytes())
                        table=report['particles']
                        assert table['path']==path.name
                        assert (table['bytes'],table['sha256'])==(table_records[0]['bytes'],table_records[0]['sha256'])
                        ids=[row['particle_id'] for batch in batches for row in batch.to_pylist()]
                    assert ids==list(range(1,101)),path
                    case_rows+=1
            if name=='slope':
                assert len(summary['groups'])==len(configs['slope']['source_slopes_m_per_s_per_mm'])
                assert all(row['completed_replicates']==1 for row in summary['groups'])
            if name=='basic':
                basic_parent=run
                parent_before={str(path):path.read_bytes() for path in run.rglob('*') if path.is_file()}
            if name=='resume':
                assert all(pathlib.Path(path).read_bytes()==body for path,body in parent_before.items())
            records.append(dict(case=name,run=str(run),operations=1,worker_pids=sorted({row['pid'] for row in worker_origins}),particle_tables=case_rows))
        # Input-resolution refusals preserve the existing run set; no fake owner or fallback inputs.
        with store._db() as db:before_runs={row[0] for row in db.execute('SELECT run_id FROM native_run_ids')}
        try:api.execute(config_paths['basic'],context=context,seed=9,run_id=run_id('no-input-root'),artifact_store=store)
        except TypeError:pass
        else:raise AssertionError('required input_root silently defaulted')
        timing_case[0]=None
        sibling=case_root/'wrong-sibling';sibling.mkdir()
        try:api.execute(config_paths['basic'],input_root=sibling,context=context,seed=9,run_id=run_id('wrong-input-root'),artifact_store=store)
        except FileNotFoundError:pass
        else:raise AssertionError('wrong explicit input_root used fallback')
        for name,target,extra in (('analysis',analysis,{}),('reference',reference_path,{}),('receipt',receipt,{'receipt_root':receipt_root})):
            role='single_candidate' if name=='reference' else 'slope' if name=='receipt' else 'basic'
            held=target.with_name(target.name+'.held');assert not held.exists();target.rename(held)
            try:
                try:api.execute(config_paths[role],input_root=input_root,context=context,seed=9,run_id=run_id('missing-'+name),artifact_store=store,**extra)
                except (FileNotFoundError,ValueError) as error:
                    if name=='receipt':
                        assert type(error) is ValueError and 'historical slope receipt is unavailable:' in str(error) and str(target) in str(error)
                    else:assert type(error) is FileNotFoundError and pathlib.Path(error.filename)==target
                else:raise AssertionError('missing explicit '+name+' accepted')
            finally:held.rename(target)
        raw_receipt=receipt.read_bytes();receipt.write_bytes(raw_receipt+b'\n')
        try:
            try:api.execute(config_paths['slope'],input_root=input_root,receipt_root=receipt_root,context=context,seed=73,run_id=run_id('tampered-receipt'),artifact_store=store)
            except ValueError:pass
            else:raise AssertionError('tampered scalar receipt accepted')
        finally:receipt.write_bytes(raw_receipt)
        with store._db() as db:
            assert {row[0] for row in db.execute('SELECT run_id FROM native_run_ids')}==before_runs
            assert db.execute('SELECT COUNT(*) FROM reservations').fetchone()[0]==0
            assert db.execute("SELECT COUNT(*) FROM native_bindings WHERE state='active'").fetchone()[0]==0
        assert all(pathlib.Path(path).read_bytes()==body for path,body in input_before.items())
        assert capacity_resource.read_bytes()==capacity_original
        assert not (workspace/'artifacts').exists()
        assert not execution_root.is_symlink()
        assert not execution_root.exists() or (execution_root.is_dir() and not list(execution_root.iterdir()))
        print('TOF_WORKFLOW_REPORT='+json.dumps(dict(status='PASS',origins=origins,cases=records,native_executions=0)))
    finally:
        for key,value in inherited.items():
            if value is None:os.environ.pop(key,None)
            else:os.environ[key]=value

if __name__=='__main__':main()
""",encoding='utf-8')
tof_workflow_fixture_path=root/('installed-tof-workflow-fixture-'+sys.argv[2]+'.json')
tof_workflow_fixture_path.write_text(json.dumps(fixture['tof_workflow']),encoding='utf-8')
tof_workflow_args=[sys.executable,'-X','utf8','-I','-B',str(tof_workflow_script),
    json.dumps([str(value) for value in blocked_source_roots]),str(tof_workflow_fixture_path)]
# SOFTWARE-only five owners. Keep the existing whole-client 900 s bound; the
# bounded child includes observed worker startup/freezing and two actual pools.
with section_timing('tof_child',sys.argv[2]):
    tof_workflow_child=subprocess.run([*tof_workflow_args,str(root/('tof-workflow-'+sys.argv[2])),'run'],
        cwd=root,capture_output=True,timeout=480,check=False)
tof_workflow_retained=os.environ.get('MASS_SPECTROMETRY_INSTALLED_CORE_ARTIFACT_DIR')
if tof_workflow_retained:
    tof_workflow_diagnostics=pathlib.Path(tof_workflow_retained)/('tof-workflow-client-'+sys.argv[2])
    tof_workflow_diagnostics.mkdir(exist_ok=False)
    (tof_workflow_diagnostics/'stdout.log').write_bytes(tof_workflow_child.stdout)
    (tof_workflow_diagnostics/'stderr.log').write_bytes(tof_workflow_child.stderr)
tof_workflow_child.stdout=tof_workflow_child.stdout.decode('utf-8')
tof_workflow_child.stderr=tof_workflow_child.stderr.decode('utf-8')
for line in tof_workflow_child.stdout.splitlines():
    if line.startswith('INSTALLED_SECTION_TIMING='):
        print(line,flush=True)
assert tof_workflow_child.returncode==0,tof_workflow_child.stdout+tof_workflow_child.stderr
tof_workflow_reports=[line.removeprefix('TOF_WORKFLOW_REPORT=') for line in tof_workflow_child.stdout.splitlines() if line.startswith('TOF_WORKFLOW_REPORT=')]
assert len(tof_workflow_reports)==1,tof_workflow_child.stdout
tof_workflow_report=json.loads(tof_workflow_reports[0])
assert tof_workflow_report['status']=='PASS' and tof_workflow_report['native_executions']==0
assert [row['case'] for row in tof_workflow_report['cases']]==['basic','resume','single_candidate','fixed_length','slope']
assert all(row['operations']==1 for row in tof_workflow_report['cases'])
for tof_workflow_name in tof_workflow_report['origins']:
    tof_workflow_selected=pathlib.Path(tof_workflow_report['origins'][tof_workflow_name])
    tof_workflow_original=tof_workflow_selected.read_bytes()
    tof_workflow_held=tof_workflow_selected.with_name(tof_workflow_selected.name+'.missing-installed-test-held')
    assert not tof_workflow_held.exists()
    tof_workflow_selected.rename(tof_workflow_held)
    try:
        tof_workflow_missing=subprocess.run([*tof_workflow_args,str(root/('tof-workflow-'+sys.argv[2])),'origins'],
            cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
        assert tof_workflow_missing.returncode!=0 and 'ModuleNotFoundError' in tof_workflow_missing.stderr and tof_workflow_name in tof_workflow_missing.stderr,tof_workflow_missing.stderr
        missing_rejected.append('tof_workflow_'+tof_workflow_name)
    finally:tof_workflow_held.rename(tof_workflow_selected)
    assert tof_workflow_selected.read_bytes()==tof_workflow_original
tof_workflow_executor=pathlib.Path(sysconfig.get_path('purelib'))/'msplatform/execution/resources/frozen_python_package.ps1'
tof_workflow_executor_original=tof_workflow_executor.read_bytes()
tof_workflow_executor_held=tof_workflow_executor.with_name(tof_workflow_executor.name+'.missing-installed-test-held')
assert not tof_workflow_executor_held.exists()
tof_workflow_executor.rename(tof_workflow_executor_held)
try:
    with section_timing('tof_missing_resource_child',sys.argv[2]):
        tof_workflow_resource_missing=subprocess.run([*tof_workflow_args,str(root/('tof-workflow-resource-'+sys.argv[2])),'resource_missing'],
            cwd=root,capture_output=True,timeout=90,check=False)
    if tof_workflow_retained:
        tof_workflow_resource_diagnostics=pathlib.Path(tof_workflow_retained)/('tof-workflow-resource-client-'+sys.argv[2])
        tof_workflow_resource_diagnostics.mkdir(exist_ok=False)
        (tof_workflow_resource_diagnostics/'stdout.log').write_bytes(tof_workflow_resource_missing.stdout)
        (tof_workflow_resource_diagnostics/'stderr.log').write_bytes(tof_workflow_resource_missing.stderr)
    tof_workflow_resource_missing.stdout=tof_workflow_resource_missing.stdout.decode('utf-8')
    tof_workflow_resource_missing.stderr=tof_workflow_resource_missing.stderr.decode('utf-8')
    assert tof_workflow_resource_missing.returncode==0,tof_workflow_resource_missing.stdout+tof_workflow_resource_missing.stderr
    tof_workflow_missing_reports=[line.removeprefix('TOF_WORKFLOW_REPORT=') for line in tof_workflow_resource_missing.stdout.splitlines() if line.startswith('TOF_WORKFLOW_REPORT=')]
    assert len(tof_workflow_missing_reports)==1,tof_workflow_resource_missing.stdout
    assert json.loads(tof_workflow_missing_reports[0])['status']=='RESOURCE_MISSING_REJECTED'
    missing_rejected.append('tof_workflow_frozen_executor')
finally:tof_workflow_executor_held.rename(tof_workflow_executor)
assert tof_workflow_executor.read_bytes()==tof_workflow_executor_original
print('INSTALLED_TOF_DESIGN_WORKFLOW=PASS')
# TOF_WORKFLOW_INSTALLED_END


print(json.dumps(dict(executable=sys.executable, cwd=str(root), distribution=distribution.metadata['Name'],
                     version=distribution.version, module_origins=origins, schema_count=len(schemas),
                     schema_reference_count=reference_count, source_count=len(states),
                     mean_tof_us=metrics['mean_tof_us'], std_tof_ns=metrics['std_tof_ns'],
                     actual_providers=sorted({item['component_id'] for item in real['components'].values()}),
                     component_version=5, plan_version=real_plan['schema_version'], binding_version=bindings['schema_version'],
                     strict_peak_metadata_version=strict_metadata['schema_version'], neutral_state_count=state_report['particles'],
                     census_weight_fraction=efficiency['relative_weight_fraction'],
                     installed_platform_components=sorted(actual_components), downstream_spec_count=3,
                     independent_oa_components=sorted(oa_components), independent_oa_member_count=len(oa_members),
                     independent_rf_instances=sorted(rf_geometry.frontend_gems), independent_rf_native_calls=0,
                     independent_rf_prepared_model_compile_only=True, independent_rf_missing_witness_rejected=True,
                     geometry_only_native_calls=0, release_independent_geometry=True,
                     prepared_model_compile_only=True, field_plan_only=True, field_execution_performed=False,
                     author_tree_reads_blocked=True,
                     single_reflection_preparation_modes=workflow_modes,
                     installed_single_reflection_historical_collection=True,
                     installed_single_reflection_continuation=True,installed_particle_batching_cli=True,
                     missing_resources_rejected=missing_rejected)))
'''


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
        import ast
        from types import SimpleNamespace
        from unittest.mock import Mock
        function = next(node for node in ast.parse(INSTALLED_PROBE).body
                        if isinstance(node, ast.FunctionDef) and node.name == 'installed_find_spec')
        finder = Mock()
        namespace = {'importlib': SimpleNamespace(util=SimpleNamespace(find_spec=finder))}
        exec(compile(ast.Module(body=[function], type_ignores=[]), '<actual-installed-resolver>', 'exec'), namespace)
        resolve = namespace['installed_find_spec']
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
        """Check both complete and reference-only probe source without building a wheel."""
        for name, content in (
            ('installed_probe.py', INSTALLED_PROBE),
            ('installed_reference_probe.py', _reference_probe_source()),
        ):
            with self.subTest(probe=name):
                compile(content, name, 'exec')
                result = subprocess.run(
                    [sys.executable, '-m', 'ruff', 'check', '--isolated', '--select', 'F821',
                     '--stdin-filename', name, '-'],
                    input=content, cwd=REPO_ROOT, capture_output=True, text=True,
                    encoding='utf-8', timeout=30, check=False,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_probe_author_guard_allows_hosted_stdlib_lazy_import_but_denies_checkout(self) -> None:
        import ast
        from types import SimpleNamespace
        from unittest.mock import patch

        tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
        method = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)
                      and node.name == "test_wheel_and_sdist_install_and_compute_outside_worktree")
        keyword = next(node for node in ast.walk(method) if isinstance(node, ast.keyword)
                       and node.arg == "author_source_roots")
        global_site = Path(sys.base_prefix) / "Lib/site-packages"
        marker = global_site / "msplatform/__init__.py"
        original_is_file = Path.is_file
        # Model the hosted runner's installed core without writing its Python installation.
        with patch.object(Path, "is_file", lambda path: path == marker or original_is_file(path)):
            roots = eval(compile(ast.Expression(keyword.value), "<actual-author-roots>", "eval"),
                         dict(REPO_ROOT=REPO_ROOT, Path=Path,
                              sys=SimpleNamespace(path=[str(REPO_ROOT / "src"), str(global_site)])))
        statements = ast.parse(INSTALLED_PROBE).body
        start = next(index for index, node in enumerate(statements) if isinstance(node, ast.Assign)
                     and any(isinstance(target, ast.Name) and target.id == "blocked_source_roots" for target in node.targets))
        end = next(index for index in range(start, len(statements)) if isinstance(statements[index], ast.Expr)
                   and isinstance(statements[index].value, ast.Call)
                   and isinstance(statements[index].value.func, ast.Attribute)
                   and statements[index].value.func.attr == "addaudithook")
        guard = ast.unparse(ast.Module(body=statements[start:end + 1], type_ignores=[]))
        program = "import json, pathlib, os, sys\nfixture=json.loads(sys.argv[1]);root=pathlib.Path.cwd()\n" + guard + "\n" + r'''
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
            fixture = dict(repo_root=str(REPO_ROOT), author_source_roots=roots)
            result = subprocess.run([sys.executable, "-I", "-c", program, json.dumps(fixture)],
                cwd=directory, capture_output=True, text=True, encoding="utf-8", timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("HOSTED_STDLIB_ALLOWED_AUTHOR_DENIED", result.stdout)

    def test_installed_rf_prehook_runtime_failure_preserves_primary_diagnostic(self) -> None:
        """Synthetic diagnostic branches; no owner, process or OS-cause claim."""
        import ast
        from contextlib import contextmanager
        from types import SimpleNamespace
        from unittest.mock import patch

        from msplatform.applications import rf_mass_filter_l1
        from msplatform.compute.api import calculate
        from msplatform.inputs.rf_mass_filter_l1 import IdealRFMassFilterRequest

        tree = ast.parse(INSTALLED_PROBE)
        timing = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                      and node.name == 'section_timing')
        case = next(node for node in ast.walk(tree) if isinstance(node, ast.For)
                    and isinstance(node.target, ast.Name) and node.target.id == 'rf_l1_case')
        initialization = next(node for node in case.body if isinstance(node, ast.Assign)
                              and any(isinstance(target, ast.Name) and target.id == 'rf_l1_error' for target in node.targets))
        invocation = next(node for node in case.body if isinstance(node, ast.Try)
                          and any((isinstance(handler.type, ast.Name) and handler.type.id == 'RuntimeError')
                                  or (isinstance(handler.type, ast.Tuple)
                                      and any(isinstance(item, ast.Name) and item.id == 'RuntimeError'
                                              for item in handler.type.elts))
                                  for handler in node.handlers))
        lookup = next(node for node in case.body if isinstance(node, ast.Assign)
                      and any(isinstance(target, ast.Name) and target.id == 'session' for target in node.targets))
        # Execute the actual invocation/handler and following mandatory lookup,
        # not a copied approximation of the exception-handling policy.
        code = compile(ast.Module(body=[timing, initialization, invocation, lookup], type_ignores=[]),
                       '<actual-installed-rf-handler>', 'exec')
        primary = RuntimeError('CONTROLLED_PREHOOK_DIAGNOSTIC')
        primary.add_note('Synthetic diagnostic sentinel; not a measured OS failure')
        def fail_before_hook(*args, **kwargs):
            raise primary
        seen = {}
        namespace = dict(contextmanager=contextmanager, time=time, json=json, sys=sys, rf_l1_case='controlled',
            rf_l1_patch=patch, rf_l1=rf_mass_filter_l1, rf_l1_seen=seen, rf_l1_store=object(),
            installed_calculate=calculate, IdealRFMassFilterRequest=IdealRFMassFilterRequest,
            rf_l1_observe=lambda *args, **kwargs: None,
            rf_l1_kernel=SimpleNamespace(simulate_mass=object()), rf_l1_context=object(),
            rf_l1_paths={key: Path(key+'.json') for key in ('baseline','resolved','mode','source')},
            rf_l1_id='controlled-handler-only')
        with patch.object(rf_mass_filter_l1, 'execute_l1_scan', side_effect=fail_before_hook) as execute:
            execute.return_value = None
            with self.assertRaises(RuntimeError) as caught:
                exec(code, namespace)
            self.assertIs(caught.exception, primary)
            self.assertEqual(primary.__notes__, ['Synthetic diagnostic sentinel; not a measured OS failure'])
            self.assertNotIn('session', seen)
            # A missing hook without a primary RuntimeError is still a real failure.
            execute.side_effect = None
            with self.assertRaisesRegex(KeyError, 'session'):
                exec(code, namespace)
            # The existing post-hook capture and positive control flow stay intact.
            marker = object()
            seen['session'] = marker
            execute.side_effect = fail_before_hook
            exec(code, namespace)
            self.assertIs(namespace['rf_l1_error'], primary)
            self.assertIs(namespace['session'], marker)
            execute.side_effect = None
            exec(code, namespace)
            self.assertIsNone(namespace['rf_l1_error'])
            self.assertIs(namespace['session'], marker)
            self.assertEqual(execute.call_count, 4)
            self.assertTrue(all(isinstance(call.args[0], IdealRFMassFilterRequest) for call in execute.call_args_list))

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
        import ast
        from types import SimpleNamespace

        statements = ast.parse(INSTALLED_PROBE).body
        index = next(index for index, node in enumerate(statements)
                     if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name)
                         and target.id == 'read_root' for target in node.targets))
        # Execute the actual installed probe's path/mkdir statements, not a
        # second approximation or a whole new installation for this guard.
        code = compile(ast.Module(body=statements[index:index + 2], type_ignores=[]), '<actual-installed-probe>', 'exec')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            locations = []
            for round_id in ('0', '1'):
                namespace = dict(root=root, sys=SimpleNamespace(argv=['probe', 'fixture.json', round_id]))
                exec(code, namespace)
                locations.append(namespace['read_root'])
            self.assertNotEqual(*locations)
            self.assertTrue(all(path.is_dir() and path.parent == root for path in locations))
            self.assertEqual(set(root.iterdir()), set(locations))
            with self.assertRaises(FileExistsError):
                exec(code, dict(root=root, sys=SimpleNamespace(argv=['probe', 'fixture.json', '0'])))


    def test_actual_installed_comparison_probe_uses_manifest_bound_fixture(self) -> None:
        import ast
        import copy
        import importlib
        from types import SimpleNamespace
        from unittest.mock import patch
        from msplatform.applications import simion_operations as simion_api
        from msplatform.io.manifest_records import file_record
        from msplatform.execution.terminal_publication import publish_terminal_state
        statements = ast.parse(INSTALLED_PROBE).body
        start = next(i for i,node in enumerate(statements) if isinstance(node,ast.Assign)
                     and any(isinstance(target,ast.Name) and target.id=='comparison' for target in node.targets))
        end = next(i for i,node in enumerate(statements[start:],start) if isinstance(node,ast.Import)
                   and any(alias.name=='msplatform.examples' for alias in node.names))
        resolver = next(node for node in statements if isinstance(node, ast.FunctionDef) and node.name == 'installed_find_spec')
        code = compile(ast.Module(body=[resolver, *statements[start:end]],type_ignores=[]),'<actual-installed-comparison-probe>','exec')
        with tempfile.TemporaryDirectory() as directory:
            namespace = dict(root=Path(directory),fixture=json.loads(json.dumps({'comparison':self.comparison_probe_fixture()})),
                sys=SimpleNamespace(argv=['probe','fixture.json','0']),file_record=file_record,
                publish_terminal_state=publish_terminal_state,json=json,copy=copy,pathlib=__import__('pathlib'),patch=patch,
                simion_api=simion_api,importlib=importlib)
            # The earlier installed checks initialize these dependencies. In isolation
            # h5py's Linux platform detection can use uname during its first import.
            importlib.import_module('scipy.stats')
            importlib.import_module('h5py')
            exec(code,namespace)
            self.assertEqual(namespace['described']['status'],'comparison_completed')
            self.assertTrue(all(type(pid) is int and pid==row['particle_id'] for pid,row in namespace['mother_records'].items()))

    def test_installed_field_fit_probe_preserves_witness_contract(self) -> None:
        import ast
        import copy
        import math
        tree = ast.parse(INSTALLED_PROBE)
        helpers = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)
                   and node.name == 'ipd_assert_field_equivalence']
        self.assertEqual(len(helpers), 1)
        namespace = {'math': math}
        exec(compile(ast.Module(body=helpers, type_ignores=[]), '<actual-installed-field-check>', 'exec'), namespace)
        check = namespace['ipd_assert_field_equivalence']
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
        import ast
        tree = ast.parse(INSTALLED_PROBE)
        helper = next(node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name=='comparison_mother_records')
        namespace = {}
        exec(compile(ast.Module(body=[helper],type_ignores=[]),'<actual-installed-fixture-ID-decoder>','exec'),namespace)
        decode = namespace['comparison_mother_records']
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
        assert hashlib.sha256(mrp_contract_bytes).hexdigest() == '0f8a4ec6d66e4556b7fe0cac9d8368bc8788ebbfced0662789538ec4fbbe475a'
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
        for kind in ("missing", "closure", "duplicate", "noninteger", "ground", "detector"):
            resolved = copy.deepcopy(fixtures.complete_geometry())
            if kind == "missing":
                resolved["stripe_electrodes"] = []
            elif kind == "closure":
                resolved["mirror_e_closures"][0]["id"] = 25
            elif kind == "duplicate":
                resolved["stripe_electrodes"][0]["id"] = resolved["mirror_electrodes"][0]["id"]
            elif kind == "noninteger":
                resolved["stripe_electrodes"][0]["id"] = True
            elif kind == "ground":
                resolved["central_ground_electrodes"] = []
            else:
                resolved["detector"]["id"] = 15
            cases.append(dict(case="identity_" + kind, source=resolved, error="MR"))
        for kind in ("front", "back", "body", "clearance"):
            resolved = fixtures.geometry()
            shield = resolved["prism_ground_shields"][0]
            if kind == "front":
                shield["rectangular_slots_mm"][0][5] = 5.2
            elif kind == "back":
                shield["rectangular_slots_mm"][0][2] = -99
            elif kind == "body":
                shield["body_sections"][0]["polygon_yz_mm"][2][1] = 5.2
            else:
                shield["prism_clearance_polygon_yz_mm"][0][1] = 5.3
            cases.append(dict(case="slot_" + kind, source=resolved, error="MR E18"))
        for kind in ("missing", "duplicate", "frame"):
            resolved = fixtures.geometry()
            if kind == "missing":
                resolved["prism_ground_shields"] = []
            elif kind == "duplicate":
                resolved["prism_ground_shields"] *= 2
            else:
                resolved["frame_id"] = "ip_frame"
            cases.append(dict(case="frame_" + kind, source=resolved, error="MR accelerator_exit"))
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





    def verify_reference_delivery(self) -> None:
        """Explicit two-distribution acceptance for the reference tracing chain."""
        self.test_wheel_and_sdist_install_and_compute_outside_worktree(reference_only=True)

    def test_wheel_and_sdist_install_and_compute_outside_worktree(self, reference_only: bool = False) -> None:
        self.assertEqual(sys.version_info[:2], (3, 11), 'Python 3.11 is required')
        # Fixtures run against this checkout; wheel consumers run separately off-checkout.
        import msplatform

        expected_driver = REPO_ROOT / "src/msplatform/__init__.py"
        self.assertEqual(
            Path(msplatform.__file__).resolve(), expected_driver,
            f"Installation test driver must import this checkout: set PYTHONPATH to {expected_driver.parents[1]}.",
        )
        config = tomllib.loads((REPO_ROOT / 'pyproject.toml').read_text(encoding='utf-8'))
        scalar_adapter = None if reference_only else self.scalar_adapter_probe_fixture()
        retained = os.environ.get('MASS_SPECTROMETRY_INSTALLED_CORE_ARTIFACT_DIR')
        if retained:
            retained = Path(retained)
            self.assertTrue(retained.is_absolute(), 'Retained build directory must be explicit and absolute')
            self.assertFalse(retained.resolve().is_relative_to(REPO_ROOT), 'Retained builds must stay outside source')
            retained.mkdir(parents=True, exist_ok=False)
            (retained / 'acceptance.json').write_text(json.dumps(dict(status='not_completed',
                purpose='ordinary_installation_acceptance', test_source_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())), encoding='utf-8')
        with retained_installed_workspace(reference_only=reference_only) as directory:
            root = Path(directory).resolve()
            self.assertFalse(root.is_relative_to(REPO_ROOT))
            environment = {key: value for key, value in os.environ.items()
                           if key.upper() not in {'PYTHONPATH', 'PYTHONHOME'}}
            environment.update(PIP_DISABLE_PIP_VERSION_CHECK='1', PYTHONNOUSERSITE='1')
            if not retained and not reference_only and os.environ.get('MASS_SPECTROMETRY_INSTALLED_CORE_CI_FAILURE_ROOT'):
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
            b_resources = [stem + '.json' for stem in ('oa_split_tof_native_small_v1', 'rf_split_oatof_native_small_v1',
                                                     'oa_split_tof_comsol_small_v1', 'oa_split_tof_mass_scan_small_v1')]
            b_hashes = {name: hashlib.sha256((source / 'src/msplatform/examples' / name).read_bytes()).hexdigest()
                        for name in b_resources}
            (root / 'installed_b_resource_hashes.json').write_text(json.dumps(b_hashes, sort_keys=True), encoding='utf8')
            if reference_only:
                def checkout_state():
                    def git(*args):
                        return subprocess.check_output(['git', *args], cwd=REPO_ROOT, timeout=30)
                    return (git('rev-parse', 'HEAD'), git('status', '--porcelain=v1', '-z', '--untracked-files=all'),
                            git('diff', '--cached', '--binary'))
                checkout_before = checkout_state()
                source_inventory = {name: hashlib.sha256((source / name).read_bytes()).hexdigest()
                                    for name in filter(None, tracked) if (source / name).is_file()}
                self.assertIn('research/reference_trace/inputs/uniform_e.toml', source_inventory)
                self.assertIn('src/msplatform/physics/data/reference.json', source_inventory)
                self.assertIn('src/msplatform/physics/data/electron.json', source_inventory)
                for name in b_resources:
                    self.assertEqual(source_inventory['src/msplatform/examples/' + name], b_hashes[name])
            builder = root / 'builder'
            consumers = (root / 'consumer-wheel', root / 'consumer-sdist-rebuilt')
            with ThreadPoolExecutor(max_workers=3) as executor:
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
            hook = ('from setuptools.build_meta import build_wheel,build_sdist;'
                    'import sys;output=sys.argv[1];build_wheel(output);build_sdist(output)')
            self.run_command([build_python, '-c', hook, str(output)], cwd=source, environment=environment)
            wheel, = output.glob('*.whl')
            sdist, = output.glob('*.tar.gz')
            expected_schemas = self.inspect_wheel(wheel, source=source)
            rebuilt_wheel = self.rebuild_sdist(sdist, wheel, root, build_python, environment)
            history_fixture_rel = 'tests/contracts/test_support/historical_mass_fixture.py'
            history_fixture_bytes = (source / history_fixture_rel).read_bytes()
            if reference_only:
                self.assertEqual(hashlib.sha256(history_fixture_bytes).hexdigest(), source_inventory[history_fixture_rel])
            self.assertEqual(history_fixture_bytes, (REPO_ROOT / history_fixture_rel).read_bytes())
            history_geometry_rel = 'src/msplatform/components/single_reflection_oa_tof/config/resolved_geometry.json'
            self.assertEqual((source / history_geometry_rel).read_bytes(), (REPO_ROOT / history_geometry_rel).read_bytes())
            if reference_only:
                self.assertEqual(hashlib.sha256((source / history_geometry_rel).read_bytes()).hexdigest(), source_inventory[history_geometry_rel])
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
                if reference_only:
                    self.assertEqual(hashlib.sha256((source / fixture_name).read_bytes()).hexdigest(), source_inventory[fixture_name])
            from tests.contracts.test_historical_field_diagnostic import sealed_sweep
            sweep_source = sealed_sweep(root / 'historical-sweep-fixture')
            sweep_bad = sealed_sweep(root / 'historical-sweep-tampered')
            (sweep_bad / 'logs/actual.log').write_text('tampered', encoding='utf-8')
            (root / 'installed_sweep_fixture.json').write_text(json.dumps(dict(source=str(sweep_source),
                tampered=str(sweep_bad))), encoding='utf-8')
            if reference_only:
                recipe_source = source / 'research/reference_trace/inputs/uniform_e.toml'
                recipe_bytes = recipe_source.read_bytes()
                self.assertEqual(hashlib.sha256(recipe_bytes).hexdigest(), source_inventory['research/reference_trace/inputs/uniform_e.toml'])
                (root / 'installed_reference_uniform_e.toml').write_bytes(recipe_bytes)
                probe = root / 'installed_reference_probe.py'
                probe.write_text(_reference_probe_source(), encoding='utf-8')
                try:
                    source.rename(root / 'source-offline')
                    (root / 'sdist').rename(root / 'sdist-offline')
                    blocked = json.dumps([str(REPO_ROOT), str(root / 'source-offline'), str(root / 'sdist-offline')])
                    for index, (candidate, consumer) in enumerate(zip((wheel, rebuilt_wheel), consumers, strict=True)):
                        consumer_python = str(consumer / python_name)
                        self.run_command([consumer_python, '-m', 'pip', 'install', '--no-index', '--find-links', str(wheelhouse),
                                          '-c', str(REPO_ROOT / 'requirements-lock.txt'), str(candidate)],
                                         cwd=root, environment=environment, timeout=300)
                        probe_environment = dict(environment, PATH=str(Path(consumer_python).parent))
                        evidence = self.run_command([consumer_python, '-I', str(probe), blocked, str(index)],
                                                    cwd=root, environment=probe_environment, timeout=300)
                        self.assertIn('INSTALLED_REFERENCE_TRACING=PASS real_dop853=1 independent_e_oracle=1 complete_readback=1 reuse=1', evidence)
                        self.assertIn('INSTALLED_REFERENCE_THREE_SPECIES=PASS ion_positive=1 ion_negative=1 electron=1 independent_e_oracle=1 cold_read=1', evidence)
                        self.assertIn('INSTALLED_REFERENCE_ORIGINS=PASS', evidence)
                        self.assertIn('INSTALLED_PUBLIC_RECORDED_BIRTH=PASS ids=1,2,3 origin_us=1.25 tamper_rejected=1 native=none', evidence)
                        self.assertIn('INSTALLED_HISTORICAL_MASS_ANALYSIS=PASS real_store=1 cold_read=1 source_unchanged=1 no_native=1', evidence)
                        self.assertIn('INSTALLED_HISTORICAL_FIELD_SWEEP=PASS cold_read=1 zero_hit=1 tamper_rejected=1 no_native=1', evidence)
                        self.assertIn('INSTALLED_B_NATIVE_PREFLIGHT=PASS schema2=1 split_oa_tof=1 rf_split=1 retired_execution=1 native_run=0', evidence)
                        self.assertIn('INSTALLED_B_CONTINUATION=PASS results_reader=1 missing_parent_rejected=1', evidence)
                        self.assertIn('INSTALLED_B_MASS_SCAN=PASS source_batches=3,2 ids=1,2,3,4,5 charges=1,2 native_run=0', evidence)
                        self.assertEqual((root / 'installed_reference_uniform_e.toml').read_bytes(), recipe_bytes)
                        print('INSTALLED_REFERENCE_EVIDENCE=' + evidence.strip(), flush=True)
                    for name, digest in source_inventory.items():
                        self.assertEqual(hashlib.sha256((root / 'source-offline' / name).read_bytes()).hexdigest(), digest, name)
                        self.assertEqual(hashlib.sha256((REPO_ROOT / name).read_bytes()).hexdigest(), digest, name)
                finally:
                    if (root / 'source-offline').exists():
                        (root / 'source-offline').rename(source)
                    if (root / 'sdist-offline').exists():
                        (root / 'sdist-offline').rename(root / 'sdist')
                self.assertEqual(checkout_state(), checkout_before)
                inventory_bytes = json.dumps(source_inventory, sort_keys=True).encode('utf-8')
                print('INSTALLED_REFERENCE_SOURCE_INVENTORY=' + json.dumps(
                    dict(count=len(source_inventory), sha256=hashlib.sha256(inventory_bytes).hexdigest())), flush=True)
                if retained:
                    report = dict(status='success', purpose='reference_delivery_acceptance',
                                  source_inventory=source_inventory,
                                  artifacts=[dict(kind=kind, bytes=path.stat().st_size,
                                                  sha256=hashlib.sha256(path.read_bytes()).hexdigest())
                                             for kind, path in (('wheel', wheel), ('sdist', sdist),
                                                                ('sdist-rebuilt-wheel', rebuilt_wheel))])
                    (retained / 'acceptance.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
                return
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
            with patch.dict(os.environ,{'MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN':''}), ip_mr_fixture.build_sampled_field_fixture(ip_mr_root) as selected:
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
            probe_path.write_text(INSTALLED_PROBE, encoding='utf-8')
            probe_source = source / 'tests/contracts/test_support/installed_strict_json_probe.py'
            frozen_test_source = source / 'tests/contracts/test_installed_scientific_core.py'
            self.assertEqual(frozen_test_source.read_bytes(), Path(__file__).read_bytes())
            probe_bytes = probe_source.read_bytes()
            shutil.copyfile(probe_source, root / 'installed_strict_json_probe.py')
            self.assertEqual((root / 'installed_strict_json_probe.py').read_bytes(), probe_bytes)
            seed_probe_source = source / 'tests/contracts/test_support/installed_workbench_seed_probe.py'
            seed_probe_bytes = seed_probe_source.read_bytes()
            shutil.copyfile(seed_probe_source, root / 'installed_workbench_seed_probe.py')
            self.assertEqual((root / 'installed_workbench_seed_probe.py').read_bytes(), seed_probe_bytes)
            static_probe_source = source / 'tests/contracts/test_support/installed_static_field_probe.py'
            static_probe_bytes = static_probe_source.read_bytes()
            shutil.copyfile(static_probe_source, root / 'installed_static_field_probe.py')
            self.assertEqual((root / 'installed_static_field_probe.py').read_bytes(), static_probe_bytes)
            for name in ('carrier_rf_pulse_scalar_owner_fixture.py', 'terminal_evidence_fixture.py'):
                helper_source = source / 'tests/contracts/test_support' / name
                shutil.copyfile(helper_source, root / name)
                self.assertEqual((root / name).read_bytes(), helper_source.read_bytes())
            rf_continuation_source = source / 'tests/contracts/test_support/installed_rf_continuation_probe.py'
            shutil.copyfile(rf_continuation_source, root / 'installed_rf_continuation_probe.py')
            self.assertEqual((root / 'installed_rf_continuation_probe.py').read_bytes(), rf_continuation_source.read_bytes())
            for name,destination in (('installed_generic_geometry_probe.py','installed_generic_geometry_probe.py'),('registered_component.py','installed_registered_component.py')):
                selected=source/'tests/contracts/test_support'/name
                shutil.copyfile(selected,root/destination)
                self.assertEqual((root/destination).read_bytes(),selected.read_bytes())
            # Resolve the canonical author fixture once; installed children receive only JSON.
            import ast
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
            ip_tree=ast.parse((source/'tests/contracts/test_ip_mr_tracing_program.py').read_text(encoding='utf8'))
            ip_prefix=next(ast.literal_eval(n.value) for n in ast.walk(ip_tree) if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='prefix' for t in n.targets)).replace('BG_INDEX','2')
            ip_input=dict(request=ip_requests['component_requests']['ion_processor'],composition=ip_recipe,numerics=ip_numerics,
                operating_point=json.loads((source/'src/msplatform/components/ion_processor/config/native_operating_point.json').read_text(encoding='utf8')),
                clock=dict(clock_epoch_id='instrument_clock_epoch_v1',authority_sha256=file_sha256(source/'src/msplatform/examples/instrument_epoch_v1.json')),lua_prefix=ip_prefix)
            (root/'installed_neutral_ip_fixture.json').write_text(json.dumps(ip_input),encoding='utf8')
            ip_mr_probe_source=source/'tests/contracts/test_support/installed_ip_mr_tracing_probe.py'
            shutil.copyfile(ip_mr_probe_source,root/'installed_ip_mr_tracing_probe.py')
            self.assertEqual((root/'installed_ip_mr_tracing_probe.py').read_bytes(),ip_mr_probe_source.read_bytes())
            for name in ('rf_ip_installed_probe.py', 'rf_ip_inert_leaf.py'):
                selected = source / 'tests/contracts/test_support' / name
                shutil.copyfile(selected, root / name)
                self.assertEqual((root / name).read_bytes(), selected.read_bytes())
            observation_source = source / 'tests/contracts/test_support/installed_observation_probe.py'
            observation_bytes = observation_source.read_bytes()
            shutil.copyfile(observation_source, root / 'installed_observation_probe.py')
            self.assertEqual((root / 'installed_observation_probe.py').read_bytes(), observation_bytes)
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
                source_files.extend(actual_source / name for name in (
                    'tests/contracts/test_support/installed_strict_json_probe.py',
                    'tests/contracts/test_support/installed_workbench_seed_probe.py',
                    'tests/contracts/test_support/installed_static_field_probe.py',
                    'tests/contracts/test_support/installed_rf_continuation_probe.py',
                    'tests/contracts/test_support/carrier_rf_pulse_scalar_owner_fixture.py',
                    'tests/contracts/test_support/terminal_evidence_fixture.py',
                    'tests/contracts/test_carrier_rf_pulse_scalar_binding.py',
                    'tests/contracts/test_simion_tracing_execution.py',
                    'tests/contracts/test_public_recorded_birth.py',
                    'tests/assembly/single_reflection/test_single_reflection_geometry.py',
                    'tests/contracts/test_support/installed_observation_probe.py',
                    'tests/contracts/test_support/rf_ip_inert_field.py',
                    'tests/contracts/test_support/rf_ip_inert_leaf.py',
                    'tests/contracts/test_support/rf_ip_installed_probe.py',
                    'tests/contracts/test_support/installed_ip_mr_tracing_probe.py',
                    'tests/contracts/test_support/installed_generic_geometry_probe.py',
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
