"""Pure native operation plans and generic Lua witnesses; never launch SIMION."""

import copy
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from msplatform.applications.dual_cone_native import plan_model_stage
from types import SimpleNamespace
from msplatform.io.manifest_records import file_record

from msplatform.adapters.simion.resources import native_resource_path

from tests.contracts.test_support.dual_cone_transport import CONFIG, LUA, request, terminal_log


class TransportPlanTests(unittest.TestCase):
    def _current_saved_inputs(self, root, values):
        from msplatform.adapters.simion import dual_cone_model_projection as projection
        from msplatform.adapters.simion.prepared_model import RF_PHYSICS
        from msplatform.applications.dual_cone_native import plan_saved_fly_inputs
        from msplatform.adapters.simion.dual_cone_input_files import SDS_FILES
        from tests.components.dual_cone_tandem_quadrupole.test_dual_cone_stages import CLOCK, record
        from tests.contracts.test_support.dual_cone_transport import write_published_gas_fixture
        geometry = projection.plan_geometry_stage(resolved=values['resolved'], numerics=values['numerics'])['projection']
        model = plan_model_stage(geometry, electric_field=values['science']['electric_field'], clock=CLOCK, physics=RF_PHYSICS)['projection']
        refinement = projection.transport_refinement(values['numerics'])
        gas = write_published_gas_fixture(root / 'gas', cover_transport_domain=True)
        plan = plan_saved_fly_inputs(model, gas_field_reference=gas['reference'], source_spec=values['source_spec'],
            numerics=values['numerics'], collision_science=values['science']['gas'],
            collision_sds_records={name: record(root / 'sds', name) for name in SDS_FILES})
        return geometry, plan, refinement

    def test_nondefault_enclosure_span_is_the_compiler_authority(self):
        from msplatform.adapters.simion.dual_cone_geometry import render_gem

        values = request()
        values["resolved"]["geometry_mm"]["low_pressure_enclosure"]["radius_mm"] = 24.5
        cell = values["numerics"]["pa"]["cell_mm_xyz"]
        cell.update(x=0.25, y=0.25, z=0.25)
        offsets = values["numerics"]["workbench"]["coordinate_mapping"]["device_to_workbench_offset_mm"]
        offsets.update(x=26.5, y=26.5)
        values["numerics"]["pa"]["grid_points_xyz"] = dict(x=213, y=213, z=489)
        gem = render_gem(values["resolved"], values["numerics"])
        self.assertIn("pa_define($(53/mmgu+1),$(53/mmgu+1)", gem)

    def test_grid_projection_consumes_explicit_component_bounds_without_old_alias(self):
        import ast
        from msplatform.adapters.simion import dual_cone_grid as grid, dual_cone_geometry as compiler
        from msplatform.components.dual_cone_tandem_quadrupole.geometry_members import conservative_flat_rod_bounds
        values=request()
        bounds=conservative_flat_rod_bounds(values['resolved'])
        self.assertEqual(grid.geometry_grid(values['resolved'],values['numerics'],metal_bounds=bounds),
                         compiler.compile_geometry_grid(values['resolved'],values['numerics']))
        with self.assertRaises(TypeError):grid.geometry_grid(values['resolved'],values['numerics'])
        with self.assertRaisesRegex(ValueError,'outside the explicit PA grid'):
            grid.geometry_grid(values['resolved'],values['numerics'],metal_bounds=[((-1000,1000),(0,0),(0,0))])
        self.assertFalse(hasattr(compiler,'geometry_grid'))
        self.assertFalse(hasattr(compiler,'device_to_workbench_offsets'))
        imports=[n.module for n in ast.walk(ast.parse(Path(grid.__file__).read_text())) if isinstance(n,ast.ImportFrom)]
        self.assertFalse(any(n and n.startswith('msplatform.') for n in imports),imports)

    def test_geometry_grid_rejects_invalid_cells_and_mismatched_offset(self):
        from msplatform.adapters.simion.dual_cone_geometry import compile_geometry_grid

        for patch in ({"x": 0}, {"x": 0.5, "y": 1}):
            values = request()
            values["numerics"]["pa"]["cell_mm_xyz"].update(patch)
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                compile_geometry_grid(values["resolved"], values["numerics"])
        values = request()
        values["resolved"]["geometry_mm"]["low_pressure_enclosure"]["radius_mm"] = 24.5
        values["numerics"]["workbench"]["coordinate_mapping"]["device_to_workbench_offset_mm"]["x"] = 23
        with self.assertRaisesRegex(ValueError, "metal geometry"):
            compile_geometry_grid(values["resolved"], values["numerics"])

    def test_explicit_grid_freedom_and_default_bytes(self):
        from msplatform.adapters.simion.dual_cone_geometry import compile_geometry_grid, render_gem
        from msplatform.adapters.simion.dual_cone_model_projection import plan_geometry_stage

        values = request()
        baseline = render_gem(values["resolved"], values["numerics"])
        self.assertIn("pa_define($(51/mmgu+1),$(51/mmgu+1),$(122/mmgu+1)", baseline)
        identity = plan_geometry_stage(resolved=values["resolved"], numerics=values["numerics"])["projection"]["identity_sha256"]
        values["numerics"]["workbench"]["coordinate_mapping"]["device_to_workbench_offset_mm"]["x"] = 26.5
        self.assertEqual(compile_geometry_grid(values["resolved"], values["numerics"])["nx"], 103)
        self.assertNotEqual(plan_geometry_stage(resolved=values["resolved"], numerics=values["numerics"])["projection"]["identity_sha256"], identity)
        values["numerics"]["pa"]["cell_mm_xyz"] = dict(x=.7, y=.7, z=.7)
        values["numerics"]["pa"]["grid_points_xyz"] = dict(x=74, y=74, z=176)
        grid = compile_geometry_grid(values["resolved"], values["numerics"])
        self.assertAlmostEqual((grid["nx"]-1)*grid["dx_mm"], 51.1)
        before = plan_geometry_stage(resolved=values["resolved"], numerics=values["numerics"])["projection"]
        values["numerics"]["trajectory"]["sample_interval_us"] = 2
        self.assertEqual(plan_geometry_stage(resolved=values["resolved"], numerics=values["numerics"])["projection"], before)
        values["numerics"]["pa"]["grid_points_xyz"]["x"] = 75
        self.assertNotEqual(plan_geometry_stage(resolved=values["resolved"], numerics=values["numerics"])["projection"]["identity_sha256"], before["identity_sha256"])
        for counts in (dict(x=True,y=103,z=245),dict(x=2,y=103,z=245),dict(x=103.0,y=103,z=245),dict(x=10,y=103,z=245)):
            broken = request();broken["numerics"]["pa"]["grid_points_xyz"] = counts
            with self.subTest(counts=counts), self.assertRaises(ValueError):
                compile_geometry_grid(broken["resolved"], broken["numerics"])
        missing = request();del missing["numerics"]["pa"]["grid_points_xyz"]
        with self.assertRaises(KeyError):
            compile_geometry_grid(missing["resolved"], missing["numerics"])

    def test_source_and_observation_use_actual_grid_not_fixed_margin(self):
        from msplatform.adapters.simion.dual_cone_input_files import _render_run_config
        from msplatform.applications.sds_preparation import prepare_collisionless_inputs
        from msplatform.inputs.sds_preparation import C0InputPreparationRequest

        values = request()
        values["numerics"]["pa"]["grid_points_xyz"]["z"] = 227
        with self.assertRaisesRegex(ValueError, "observation plane"):
            _render_run_config(mode="c0_gem_smoke", science=values["science"],
                numerics=values["numerics"], resolved=values["resolved"], solver=Path("a/b/c"))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            values = request()
            values["numerics"]["workbench"]["coordinate_mapping"]["device_to_workbench_offset_mm"]["z"] = 0
            numerics = root / "numerics.json";numerics.write_text(json.dumps(values["numerics"]))
            output = root / "prepared"
            with self.assertRaisesRegex(ValueError, "C0 source"):
                prepare_collisionless_inputs(C0InputPreparationRequest(output_dir=output, resolved_path=CONFIG / 'resolved_geometry.json', numerics_path=numerics, science_path=CONFIG / 'ion_transport_science.json', interface_path=CONFIG / 'gas_field_interface.json', environment_path=CONFIG / 'gas_environment.json'))
            self.assertFalse(output.exists())

    def test_grid_changes_invalidate_actual_spatial_basis_but_source_does_not(self):
        from msplatform.adapters.simion import dual_cone_model_projection as projection
        from msplatform.adapters.simion.prepared_model import RF_PHYSICS
        from tests.components.dual_cone_tandem_quadrupole.test_dual_cone_stages import CLOCK, record

        values = request()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            raw = {name: record(root,name) for name in ("raw_geometry","fractional_surface","surface_witnesses")}
            impl = {name: record(root,name) for name in ("simion","refiner","auditor")}
            def basis():
                geometry = projection.plan_geometry_stage(resolved=values["resolved"],numerics=values["numerics"])["projection"]
                model = plan_model_stage(geometry,electric_field=values["science"]["electric_field"],clock=CLOCK,physics=RF_PHYSICS)["projection"]
                return projection.plan_fields_stage(model,numerics=values["numerics"],raw_records=raw,implementation_records=impl)["spatial_identity"]
            before = basis()
            values["source_spec"]["sampling"]["seed"] = 999
            values["numerics"]["trajectory"]["sample_interval_us"] = 2
            self.assertEqual(basis(),before)
            values["numerics"]["pa"]["grid_points_xyz"]["x"] += 1
            self.assertNotEqual(basis()["identity_sha256"],before["identity_sha256"])

    def test_actual_scientific_input_and_explicit_native_dependency_graph(self):
        values = request(); original = copy.deepcopy(values)
        with tempfile.TemporaryDirectory() as directory:
            geometry, plan, refinement = self._current_saved_inputs(Path(directory), values)
        self.assertEqual(values, original)
        self.assertEqual(geometry['electrode_ids'], [1, 2, 3, 11, 12, 21, 22])
        self.assertEqual(plan['source_count'], 100)
        self.assertEqual(plan['expected_operation_ids'], ['build_tracing_model', 'verify_tracing_model', 'fly'])
        self.assertEqual(plan['operation_dependencies']['fly'], ['verify_tracing_model'])
        self.assertNotIn('convergence_v', refinement)
        self.assertEqual(plan['refine_calls'], 0)
        self.assertFalse(plan['field_recomputed'])

    def test_legal_cohort_time_and_convergence_selections_are_preserved(self):
        from msplatform.inputs.tracing_author import read_trace_author
        from msplatform.applications.native_tracing import compile_sds_inputs, _assembly
        from msplatform.adapters.simion.dual_cone_model_projection import transport_refinement
        from tests.contracts.test_support.dual_cone_native_author import write_dual_cone_author_fixture
        with tempfile.TemporaryDirectory() as directory:
            author = write_dual_cone_author_fixture(Path(directory))
            raw = json.loads(author.read_text())
            raw['release']['release_spec'].update(particle_count=7, mother_particle_count=7)
            raw['numerics']['tracing']['end_policy']['maximum_particle_age_us'] = 1234
            raw['recording']['end_time_us'] = 1234
            raw['numerics']['fields'].update(refine_policy='explicit_convergence', convergence_v=.001)
            author.write_text(json.dumps(raw), encoding='utf8')
            inputs = read_trace_author(author).to_dict()
            plan = compile_sds_inputs(inputs, _assembly(inputs))
        self.assertEqual(plan['source']['particle_count'], 7)
        self.assertEqual(plan['numerics']['trajectory']['maximum_time_us'], 1234)
        self.assertEqual(transport_refinement(plan['numerics'])['convergence_v'], .001)

    def test_invalid_selections_fail_before_outputs(self):
        base = request()
        for mutation in (
            lambda v: v['numerics']['pa'].update(refine_policy='unknown'),
            lambda v: v['numerics']['pa'].update(convergence_v=1),
            lambda v: v['numerics']['pa'].update(refine_policy='explicit_convergence', convergence_v=0),
            lambda v: v['source_spec'].update(mother_particle_count=101),
            lambda v: v['science']['electric_field']['stage_1']['electrode_group_ids'].update({'1': 1}),
        ):
            values = copy.deepcopy(base); mutation(values)
            with self.subTest(values=values), tempfile.TemporaryDirectory() as directory, self.assertRaises(ValueError):
                self._current_saved_inputs(Path(directory), values)

    def test_sds_rejects_negative_ions_and_electrons_before_operations(self):
        from msplatform.physics import ELECTRON_CONSTANTS
        for kind, mass in (('ion', 500.), ('electron', ELECTRON_CONSTANTS['mass_u'])):
            values = request()
            values['source_spec']['species'].update(species_kind=kind, mass_amu=mass, charge_state=-1)
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as directory, self.assertRaisesRegex(ValueError, 'explicitly positive ions'):
                self._current_saved_inputs(Path(directory), values)

    @unittest.skipUnless(LUA.is_file(), "plain Lua unavailable; no native fallback")
    def test_original_generic_builder_and_optional_namespace_failures(self):
        script = native_resource_path("build_frontend_geometry.lua")
        for ids, actual, expected, metadata in (
            (None, [1], True, [1]),
            ([1, 2], [1, 2], True, [1, 2]),
            ([1, 2], [1], False, [1]),
            ([1], [1, 2], False, [1, 2]),
            ([1, 1], [1], False, [1]),
            ([1, 2, 3, 11, 12, 21, 22], [1, 2, 3, 11, 12, 21, 22], True, []),
            ([1, 2, 3, 11, 12, 21, 22], [1, 2, 3, 11, 12, 21, 22], True, None),
            ([1, 2], [1, 2, 99], False, []),
        ):
            with self.subTest(ids=ids, actual=actual), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                # An inert PA implements the official point/grid API. The actual
                # generic resource body runs; no proprietary application opens.
                spec = "return {schema_version=1,role='simion_frontend_raw_geometry',domain_id='test',output='raw.pa#',gem='fixture',grid={nx=10,ny=3,nz=3},physical_samples={}}"
                if ids is not None:
                    spec = (
                        spec[:-1]
                        + ",electrode_witness_ids={"
                        + ",".join(map(str, ids))
                        + "},fractional_surface='raw.pa-surf',surface_witnesses='surface.csv'}"
                    )
                    (root / "raw.pa-surf").write_text("INERT_SURFACE_NOT_NATIVE")
                (root / "spec.lua").write_text(spec)
                source = script.read_text(encoding="utf-8")
                (root / "builder.lua").write_text(source)
                harness = """local original_loadfile=loadfile
function loadfile(path)
 if path:match('gem2pa_geometry.lua$') then return function() return {gem2pa=function() end} end end
 return original_loadfile(path)
end
local actual={%s}
local pa={nx=10,ny=3,nz=3,potential_type='electric'}
local metadata=%s
setmetatable(pa,{__index=function(_,key)
 if key=='electrode_numbers' then
  assert(metadata~=false,'electrode_numbers is not raw namespace metadata')
  return metadata
 end
end})
function pa:point(x,y,z)
 if y==0 and z==0 and x<#actual then
  -- Put the final unexpected-ID control at the last node, past all witnesses.
  if actual[x+1]~=99 then return actual[x+1],true end
 end
 if x==9 and y==2 and z==2 and actual[#actual]==99 then return 99,true end
 return 0,false
end
function pa:surface_info() return .25,nil,nil end
function pa:close() end
simion={pas={open=function() return pa end,close=function() end}}
arg={'spec.lua'}
dofile(%s)
""" % (
                    ",".join(map(str, actual)),
                    "false" if metadata is None else "{" + ",".join(map(str, metadata)) + "}",
                    json.dumps(str(root / "builder.lua")),
                )
                (root / "harness.lua").write_text(harness)
                result = subprocess.run([str(LUA), "harness.lua"], cwd=root, capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode == 0, expected, result.stdout + result.stderr)
                if ids is not None and expected:
                    self.assertIn("GEOMETRY_NAMESPACE_SCAN=PASS", result.stdout)
                    self.assertTrue((root / "surface.csv").read_text().strip())


class TracingBoundaryTests(unittest.TestCase):
    def test_fly_requires_closed_writer_completion_and_full_census(self):
        from msplatform.applications.dual_cone_native import analyze_transport_flight
        from tests.simion.test_analyze_terminal_plane import HEADER

        for scenario in ("valid", "unknown_writer", "missing_completion", "wrong_count", "missing_identity", "sparse_valid", "id_mismatch"):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                iob = root / "owned.iob"
                iob.write_text("INERT_WORKBENCH_NOT_NATIVE")
                final = root / "final.csv"
                sparse = scenario in {"sparse_valid", "id_mismatch"}
                final.write_text(
                    HEADER
                    + ("7" if sparse else "1") + ",10,25.5,25.5,121.75,0,0,1,0\n"
                    + ("" if scenario == "missing_identity" else ("101" if sparse else "2") + ",11,25.5,25.5,121.75,0,0,1,3\n")
                )
                calls = []
                session = SimpleNamespace(
                    context=SimpleNamespace(tools={"simion": root / "simion.exe"}),
                    artifact_run_dir=root,
                    expected_operation_ids=("fly",),
                    operations=[],
                    log_dir=root,
                    canonical_path=lambda path: Path(path).resolve(),
                )

                def run(operation, **kwargs):
                    calls.append((operation, kwargs))
                    if scenario != "unknown_writer":
                        session.operations.append(
                            dict(operation_id=operation, observation=dict(exit_confirmed=True, returncode=0))
                        )
                    (root / "operation_0001.stdout.log").write_text(
                        "NO_COMPLETION\n"
                        if scenario == "missing_completion"
                        else "status,Fly completed. "
                        + ("1" if scenario == "wrong_count" else "2")
                        + " splats, 0.1 seconds\n"
                    )

                session.run_process = run
                arguments = dict(
                    workbench=iob,
                    fly2=root / "source.fly2",
                    run_config=root / "run.lua",
                    numerics=request()["numerics"],
                    source_count=2,
                    limits={"explicit_fixture": 1},
                    final_state=final,
                    immutable_input_records=[file_record(iob, "required_evidence")],
                    **({"source_particle_ids": [7, 102] if scenario == "id_mismatch" else [7, 101]} if sparse else {}),
                )
                if scenario in {"valid", "sparse_valid"}:
                    metrics, transmitted = analyze_transport_flight(session, **arguments)
                    self.assertEqual(metrics["terminal_code_counts"], {"0": 1, "3": 1})
                    self.assertEqual(transmitted, [])
                else:
                    with self.assertRaises(ValueError):
                        analyze_transport_flight(session, **arguments)
                self.assertEqual([name for name, _ in calls], ["fly"])
                self.assertNotIn("refine", calls[0][1]["arguments"])
                self.assertEqual(calls[0][1]["immutable_input_records"], arguments["immutable_input_records"])
                self.assertEqual(calls[0][1]["environment"], {"DUAL_CONE_SIMION_RUN_CONFIG_LUA": str(root / "run.lua")})

    def test_declared_terminal_evidence_reconciles_sparse_final_states_fail_closed(self):
        import math
        from msplatform.applications.dual_cone_native import analyze_transport_flight
        from tests.simion.test_analyze_terminal_plane import HEADER

        for scenario in ("valid", "fractional", "time_ulp", "fractional_x_drift",
                         "missing", "mismatch", "nonfinite", "duplicate"):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                iob = root / "owned.iob"
                iob.write_text("INERT_WORKBENCH_NOT_NATIVE")
                final = root / "final.csv"
                fractional = scenario in {"fractional", "time_ulp", "fractional_x_drift"}
                elapsed = 11.23456789022345 if fractional else 11.
                x = 25.512345678901234 if fractional else 25.5
                wire_time = math.nextafter(elapsed, math.inf) if scenario == "time_ulp" else elapsed
                wire_x = x + .01 if scenario == "fractional_x_drift" else x
                final.write_text(HEADER
                    + "7,10,25.5,25.5,121.75,0,0,1,1\n"
                    + f"101,{wire_time:.17g},{wire_x:.9g},25.5,121.75,0,0,1,3\n")
                frozen = final.read_bytes()
                session = SimpleNamespace(
                    context=SimpleNamespace(tools={"simion": root / "simion.exe"}), artifact_run_dir=root,
                    expected_operation_ids=("fly",), operations=[], log_dir=root,
                    canonical_path=lambda path: Path(path).resolve(),
                )

                def run(operation, **kwargs):
                    session.operations.append(dict(operation_id=operation, observation=dict(exit_confirmed=True, returncode=0)))
                    lines = [] if scenario == "missing" else terminal_log([7, 101], "current-dual", increment_time=True)
                    if fractional:
                        prefix, payload = lines[-1].split(": ", 1)
                        record = dict(json.loads(payload), raw_tof_us=elapsed, pipeline_clock_us=3. + elapsed,
                                      instrument_time_us=3. + elapsed, x_mm=x)
                        lines[-1] = prefix + ": " + json.dumps(record)
                    if scenario == "mismatch":
                        lines[-1] = lines[-1].replace('"x_mm": 25.5', '"x_mm": 9.0')
                    if scenario == "nonfinite":
                        lines[-1] = lines[-1].replace('"x_mm": 25.5', '"x_mm": NaN')
                    if scenario == "duplicate":
                        lines.append(lines[-1])
                    (root / "operation_0001.stdout.log").write_text(
                        "\n".join(lines) + "\nstatus,Fly completed. 2 splats, 0.1 seconds\n"
                    )

                session.run_process = run
                arguments = dict(workbench=iob, fly2=root / "source.fly2", run_config=root / "run.lua",
                    numerics=request()["numerics"], source_count=2, source_particle_ids=[7, 101], limits={},
                    final_state=final, immutable_input_records=[file_record(iob, "required_evidence")], native_run="current-dual")
                if scenario in {"valid", "fractional"}:
                    from unittest.mock import patch
                    with patch("tempfile.TemporaryDirectory", side_effect=AssertionError("secondary temporary CSV")):
                        metrics, transmitted = analyze_transport_flight(session, **arguments)
                    self.assertEqual(metrics["terminal_code_counts"], {"1": 1, "3": 1})
                    self.assertEqual([row["ion_number"] for row in transmitted], ["7"])
                    evidence = metrics["terminal_evidence"]
                    self.assertEqual(evidence["status"], "recorded_v1")
                    self.assertEqual([row["particle_id"] for row in evidence["particle_evidence"]], [7, 101])
                    self.assertTrue(all(row["reconciliation"]["physical_cause"] == "unknown"
                                        for row in evidence["particle_evidence"]))
                else:
                    message = {"time_ulp": "raw_tof_us", "fractional_x_drift": "x_mm"}.get(scenario)
                    failure = self.assertRaisesRegex(ValueError, message) if message else self.assertRaises(ValueError)
                    with failure:
                        analyze_transport_flight(session, **arguments)
                self.assertEqual(final.read_bytes(), frozen)

    def test_trace_refuses_an_external_published_workbench_before_launch(self):
        from msplatform.applications.dual_cone_native import analyze_transport_flight

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = SimpleNamespace(artifact_run_dir=root / "run", canonical_path=lambda p: Path(p).resolve())
            with self.assertRaisesRegex(ValueError, "external/published"):
                analyze_transport_flight(
                    session,
                    workbench=root / "published.iob",
                    fly2=None,
                    run_config=None,
                    numerics={},
                    source_count=1,
                    limits={},
                    final_state=None,
                    immutable_input_records=[],
                )




class TimeStepContractTests(unittest.TestCase):
    def test_invalid_maximum_step_fails_before_preparation_outputs(self):
        from msplatform.applications.sds_preparation import prepare_collisionless_inputs
        from msplatform.inputs.sds_preparation import C0InputPreparationRequest

        for value in (None, 0, -1, True, float("nan"), float("inf")):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                numerics = request()["numerics"]
                numerics["trajectory"]["maximum_step_us"] = value
                path = root / "numerics.json"
                path.write_text(json.dumps(numerics))
                output = root / "not_created"
                with self.assertRaisesRegex(ValueError, "maximum_step_us|non-finite JSON number"):
                    prepare_collisionless_inputs(C0InputPreparationRequest(output_dir=output, resolved_path=CONFIG / 'resolved_geometry.json', numerics_path=path, science_path=CONFIG / 'ion_transport_science.json', interface_path=CONFIG / 'gas_field_interface.json', environment_path=CONFIG / 'gas_environment.json'))
                self.assertFalse(output.exists())

    @unittest.skipUnless(LUA.is_file(), "plain Lua unavailable; no native fallback")
    def test_actual_program_consumes_selected_maximum_step_with_existing_rf_cap(self):
        from msplatform.adapters.simion.dual_cone_input_files import _render_run_config

        for maximum in (0.0125, 0.03):
            with self.subTest(maximum=maximum), tempfile.TemporaryDirectory() as directory:
                from msplatform.components.dual_cone_tandem_quadrupole.gas_environment import (
                    project_dual_cone_transport_science, resolve_dual_cone_conditions,
                )
                root = Path(directory)
                values = request()
                values["science"] = project_dual_cone_transport_science(values["science"],
                    resolve_dual_cone_conditions(values["environment"], values["resolved"]))
                values["numerics"]["trajectory"]["maximum_step_us"] = maximum
                config = root / "run.lua"
                config.write_text(
                    _render_run_config(
                        mode="c0_gem_smoke",
                        science=values["science"],
                        numerics=values["numerics"],
                        resolved=values["resolved"],
                        solver=root,
                    )
                )
                # Stock Lua has no SIMION adjustable declaration preprocessor.
                original_program = native_resource_path("dual_cone_gas_assisted_transport.lua")
                program = root / "dual_cone_gas_assisted_transport.lua"
                program.write_text(original_program.read_text(encoding="utf-8").replace("adjustable ", ""),
                                   encoding="utf-8")
                text = """simion={workbench_program=function()end}
segment={}
local original=loadfile
function loadfile(path)
 if path:match('simion_rf_drive.lua$') then
  return function() return {new=function() return {timestep_cap_us=.02} end} end
 end
 return original(path)
end
os.getenv=function(name) assert(name=='DUAL_CONE_SIMION_RUN_CONFIG_LUA');return %s end
dofile(%s)
ion_time_step=1
segment.tstep_adjust()
assert(ion_time_step==%s,'declared maximum timestep unused: '..tostring(ion_time_step))
""" % (json.dumps(str(config)), json.dumps(str(program)), repr(min(maximum, 0.02)))
                script = root / "test.lua"
                script.write_text(text)
                result = subprocess.run([str(LUA), str(script)], cwd=root, capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
