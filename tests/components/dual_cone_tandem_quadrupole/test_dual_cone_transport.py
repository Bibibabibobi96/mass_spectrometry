"""Installed dual-cone preparation and official SDS initialization; never Fly."""

import subprocess
import hashlib, json, tempfile, unittest
from pathlib import Path
from tests.components.dual_cone_tandem_quadrupole.test_simion_layer import GAS_INTERFACE


class MismatchTests(unittest.TestCase):
    def test_original_prepare_rejects_other_producer_geometry(self):
        from msplatform.storage import ArtifactStore
        from tests.contracts.test_support.dual_cone_current_gas import current_gas_fixture
        from tests.contracts.test_support.dual_cone_transport import CONFIG
        from tests.components.dual_cone_tandem_quadrupole.test_sds_preparation import prepare_current_cfd_fixture
        from msplatform.adapters.simion.dual_cone_input_files import SDS_FILES
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fixture = current_gas_fixture(ArtifactStore(root / "store"), cover_transport_domain=True)
            changed = root / "other_geometry.json"
            changed.write_bytes((CONFIG / "resolved_geometry.json").read_bytes() + b" ")
            sds = root / "sds"
            sds.mkdir()
            for name in SDS_FILES:
                (sds / name).write_bytes(b"INERT")
            with self.assertRaisesRegex(ValueError, "producer geometry"):
                prepare_current_cfd_fixture(root / "prepared", reference=fixture["reference"],
                    resolved_path=changed, numerics_path=CONFIG / "simion_solver_numerics.json",
                    science_path=CONFIG / "ion_transport_science.json", interface_path=GAS_INTERFACE,
                    gas_science_path=CONFIG / "gas_flow_science.json", environment_path=CONFIG / "gas_environment.json",
                    source_spec_path=CONFIG / "cylindrical_particle_source.json", collision_sds_dir=sds)
            self.assertFalse((root / "prepared").exists())


class OriginalParticleIdentityTests(unittest.TestCase):
    def test_saved_fly_rejects_nonzero_frozen_instrument_epoch_before_dispatch(self):
        from msplatform.adapters.simion.dual_cone_stage_operations import execute_saved_fly

        with tempfile.TemporaryDirectory() as directory:
            epoch = Path(directory) / "instrument_epoch.json"
            epoch.write_text('{"instrument_time_us": 2}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "zero instrument epoch"):
                execute_saved_fly(None, fields=None, producer=None, plan={}, request={}, model={},
                    admitted_gas=None, gas_field=None, gas_metadata=None, prepare_inputs=None,
                    prepare_seed=None, clocks={"instrument_epoch": epoch}, family_records=None,
                    collect_result=None, limits=None, allow_asynchronous_io=None)

    def test_actual_program_preserves_sparse_ids_and_rejects_missing_mapping(self):
        from tests.contracts.test_support.dual_cone_transport import LUA, native_request
        from msplatform.adapters.simion.dual_cone_transport_operations import DUAL_CONE_TERMINAL_CALLBACKS
        from msplatform.adapters.simion.dual_cone_input_files import _render_run_config
        from msplatform.adapters.simion.resources import native_resource_path
        from msplatform.adapters.simion.terminal_recording import append_terminal_recorder, collect_terminal_evidence

        if not LUA.is_file():
            self.skipTest("standalone Lua 5.1 required for actual Program consumer; no native fallback")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            solver = root / "prepared/solver/simion"
            solver.mkdir(parents=True)
            (solver.parents[1] / "results").mkdir()
            (solver / "simion_rf_drive.lua").write_bytes(native_resource_path("rf_drive.lua").read_bytes())
            values = native_request()
            config = root / "run.lua"
            config.write_text(_render_run_config(
                mode="c0_gem_smoke", science=values["science"], numerics=values["numerics"],
                resolved=values["resolved"], solver=solver, source_particle_ids=[11, 42, 900],
            ), encoding="utf-8")
            original = native_resource_path("dual_cone_gas_assisted_transport.lua")
            program = root / "recorded-program.lua"
            program.write_text(append_terminal_recorder(
                original.read_text(encoding="utf-8"),
                recorder_source=native_resource_path("native_terminal_recording.lua").read_text(encoding="utf-8"),
                native_run="sparse-dual", callbacks=DUAL_CONE_TERMINAL_CALLBACKS,
            ), encoding="utf-8")
            harness = root / "harness.lua"
            harness.write_text(r"""local config_path=arg[1]
local original_loadfile=loadfile
loadfile=function(path)
 if path==config_path then
  return function()
   local config=assert(original_loadfile(path))()
   if arg[3]=='missing' then config.source_particle_ids[3]=nil end
   return config
  end
 end
 return original_loadfile(path)
end
simion={workbench_program=function()end};segment={};seed=function()end;adj_elect={}
os.getenv=function()return config_path end
ion_run=1;ion_time_of_flight=0;ion_time_step=1;ion_splat=0;ion_instance=1;sim_grouped=0
ion_px_mm=25.5;ion_py_mm=25.5;ion_pz_mm=1
ion_vx_mm=0;ion_vy_mm=0;ion_vz_mm=0
local file=assert(io.open(arg[2],'rb'));local body=file:read('*a');file:close()
assert(loadstring(body:gsub('adjustable%s+',''),'@'..arg[2]))()
segment.initialize_run()
for ion=1,3 do
 ion_number=ion;ion_time_of_birth=ion-1;ion_time_of_flight=ion_time_of_birth
 segment.initialize()
 ion_time_of_flight=ion_time_of_birth+5;segment.terminate()
end
segment.terminate_run()
""", encoding="utf-8")
            results = {}
            for scenario in ("missing", "valid"):
                with self.subTest(scenario=scenario):
                    result = subprocess.run(
                        [str(LUA), str(harness), str(config), str(program), scenario],
                        cwd=root, capture_output=True, text=True, timeout=30,
                    )
                    results[scenario] = result
                    if scenario == "missing":
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn("source particle ID", result.stdout + result.stderr)
            self.assertEqual(results["valid"].returncode, 0, results["valid"].stdout + results["valid"].stderr)
            results_dir = solver.parents[1] / "results"
            import csv
            with (results_dir / "particle_final_state.csv").open(newline="") as stream:
                self.assertEqual([int(row["ion_number"]) for row in csv.DictReader(stream)], [11, 42, 900])
            with (results_dir / "trajectory_samples.csv").open(newline="") as stream:
                self.assertEqual([int(row["ion_number"]) for row in csv.DictReader(stream)], [11, 11, 42, 42, 900, 900])
            log = root / "native.log"
            log.write_text(results["valid"].stdout, encoding="utf-8")
            evidence = collect_terminal_evidence([log], [dict(
                native_run="sparse-dual", expected_particle_ids=[11, 42, 900],
            )], require_v1=True)
            self.assertEqual(set(evidence), {11, 42, 900})
            for particle, birth in zip((11, 42, 900), (0, 1, 2), strict=True):
                first, last = evidence[particle]["records"]
                for snapshot, expected_raw_tof in ((first, birth), (last, birth + 5)):
                    self.assertEqual(snapshot["source_origin_us"], birth)
                    self.assertEqual(snapshot["raw_birth_us"], birth)
                    for name in ("raw_tof_us", "pipeline_clock_us", "instrument_time_us"):
                        self.assertEqual(snapshot[name], expected_raw_tof)
                if birth:
                    self.assertNotEqual(last["instrument_time_us"], last["raw_tof_us"] + birth)
            self.assertTrue(all(item["records"][-1]["ion_run"] == 1 for item in evidence.values()))


SDS_HARNESS = r"""local vendor = assert(arg[1])
local function load_official(path, ...)
 local f=assert(io.open(path,'rb'));local text=f:read('*a');f:close()
 -- Ordinary Lua does not implement SIMION's declaration keyword. Only the
 -- declaration keyword is removed; actual official initialization executes.
 text=text:gsub('adjustable%s+', '')
 return assert(loadstring(text,'@'..path))(...)
end
rawset(_G,'checkglobals',function() end)
segment={}
rand=math.random
local ver={}
setmetatable(ver,{__call=function() return ver end,__lt=function() return false end,__le=function() return true end})
simion={VERSION=ver,workbench_program=function() end,import=function(path,opt) return load_official(path,opt) end}

local config={mode='gas_assisted_transport',rf_drive_kernel='RF',gas_field_lua='FIELD',collision_sds_lua=vendor..'/collision_sds.lua',
collision_sds_binding_lua=assert(arg[4]),gas_field_frame_id='explicit_fixture',gas_outside_domain_policy='coverage_loss',
trajectory_csv=assert(arg[3])..'/trajectory.csv',final_state_csv=arg[3]..'/final.csv',random_seed=7,
collision_gas_mass_amu=28.0134,collision_gas_diameter_nm=.364,diffusion_enabled=0,
stage_1={dc_amplitude_v=0},stage_2={dc_amplitude_v=0},rf_steps_per_period=80}
local old_loadfile=loadfile
loadfile=function(path)
 if path=='CONFIG' then return function() return config end
 elseif path=='RF' then return function() return {new=function() return {apply_at=function()end,timestep_cap_us=1} end} end
 elseif path=='FIELD' then return function() return {_sample_sds=function(channel)if channel=='pressure' then return 'gas',400 elseif channel=='temperature' then return 'gas',300 end;return 'gas',0,0,0 end,sample=function()return {status='gas',pressure_pa=400,temperature_k=300,bulk_velocity_m_s={0,0,0}} end} end
 else return old_loadfile(path) end
end
os.getenv=function(name) assert(name=='DUAL_CONE_SIMION_RUN_CONFIG_LUA');return 'CONFIG' end
seed=function()end
ion_run=1
sim_ions_count=0
simion.wb={instances={}}
load_official(assert(arg[2]))
segment.initialize_run()
segment.terminate_run()
assert(SDS_collision_gas_mass_amu==28.0134,'declared N2 gas mass unused; actual='..tostring(SDS_collision_gas_mass_amu))
assert(SDS_collision_gas_diameter_nm==.364,'declared N2 diameter unused')
assert(SDS_diffusion==0,'declared diffusion off unused')
print('OFFICIAL_SDS_INIT_BINDINGS=PASS')
"""


class OfficialSdsInitializationTests(unittest.TestCase):
    def test_actual_official_module_receives_declared_parameters_before_initialization(self):
        from msplatform.adapters.simion.resources import native_resource_path

        from tests.contracts.test_support.dual_cone_transport import LUA as lua

        vendor = Path("C:/Program Files/SIMION-2020/examples/collision_sds")
        if not lua.is_file() or not (vendor / "collision_sds.lua").is_file():
            self.skipTest("Official SDS source or standalone Lua unavailable; no commercial process used")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for mode in ("declared", "bad_mass", "bad_diameter", "bad_diffusion"):
                with self.subTest(mode=mode):
                    code = SDS_HARNESS
                    if mode == "bad_mass":
                        code = code.replace("collision_gas_mass_amu=28.0134", "collision_gas_mass_amu=-1")
                    if mode == "bad_diameter":
                        code = code.replace("collision_gas_diameter_nm=.364", "collision_gas_diameter_nm=0")
                    if mode == "bad_diffusion":
                        code = code.replace("diffusion_enabled=0", "diffusion_enabled=2")
                    script = root / (mode + ".lua")
                    script.write_text(code, encoding="utf-8")
                    result = subprocess.run(
                        [
                            str(lua),
                            str(script),
                            str(vendor),
                            str(native_resource_path("dual_cone_gas_assisted_transport.lua")),
                            str(root),
                            str(native_resource_path("collision_sds_binding.lua")),
                        ],
                        cwd=root,
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        timeout=30,
                        check=False,
                    )
                    if mode == "declared":
                        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                        self.assertIn("OFFICIAL_SDS_INIT_BINDINGS=PASS", result.stdout)
                        self.assertIn("SDS collision gas mass (u)=\t28.0134", result.stdout)
                        self.assertIn("diffusion disabled", result.stdout)
                    else:
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn(
                            {
                                "bad_mass": "collision_gas_mass_amu",
                                "bad_diameter": "collision_gas_diameter_nm",
                                "bad_diffusion": "diffusion_enabled",
                            }[mode],
                            result.stdout + result.stderr,
                        )
                        self.assertNotIn("SDS Defining", result.stdout)


class PublishedGasPreparationTests(unittest.TestCase):
    def test_explicit_published_product_freezes_original_contracts_and_rejects_geometry_change(self):
        from msplatform.adapters.simion.dual_cone_input_files import SDS_FILES
        from tests.components.dual_cone_tandem_quadrupole.test_sds_preparation import prepare_current_cfd_fixture
        from msplatform.io.manifest_records import file_record
        from tests.components.dual_cone_tandem_quadrupole.test_gas_flow_contract import _write_fixture
        from tests.components.dual_cone_tandem_quadrupole.test_simion_layer import PROJECT

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            csv_path, metadata_path = _write_fixture(root)
            config = PROJECT / "config"
            from msplatform.components.dual_cone_tandem_quadrupole.gas_flow_request import resolve_gas_flow_request

            source_request = resolve_gas_flow_request(*(config / name for name in (
                "baseline.json", "resolved_geometry.json", "gas_flow_science.json",
                "comsol_solver_numerics.json", "gas_environment.json")))
            paths = dict(
                science=root / "science_resolved.json",
                numerics=config / "comsol_solver_numerics.json",
                geometry=config / "resolved_geometry.json",
                field_grid=csv_path.with_suffix(".h5"),
                field_metadata=metadata_path,
            )
            from msplatform.contracts.gas_field import read_gas_field_data, write_gas_grid
            write_gas_grid(paths["field_grid"], read_gas_field_data(csv_path, metadata_path,
                paths["science"], paths["numerics"], paths["geometry"]))
            records = dict(source_request["inputs"])
            records.update({name: file_record(path, "required_evidence") for name, path in paths.items()})
            records["science_author"] = source_request["inputs"]["science"]
            inputs = dict(source_request["inputs"], science_resolved=records["science"])
            producer = dict(
                schema_version=2,
                role="simulation_run_manifest",
                project=PROJECT.name,
                run_id="explicit-inert-gas-fixture",
                mode="axisymmetric_gas_flow_screening",
                status="success",
                inputs=inputs,
                outputs=[records["field_grid"], records["field_metadata"]],
                products=dict(
                    gas_field=dict(
                        schema_version=1,
                        kind="gas_field",
                        status="complete",
                        metadata=dict(backend="comsol", claim_scope="INERT_PREPARATION_FIXTURE_NOT_NATIVE"),
                        data=records,
                    )
                ),
            )
            manifest = root / "producer.json"
            manifest.write_text(json.dumps(producer), encoding="utf-8")
            reference = dict(manifest=file_record(manifest, "required_evidence"), product_id="gas_field")
            interface = json.loads((config / "gas_field_interface.json").read_text())
            interface["runtime_artifact_contract"]["domain"] = dict(
                minimum_z_mm=0.0, maximum_z_mm=9.0, minimum_radius_mm=0.0, maximum_radius_mm=9.0
            )
            interface_path = root / "explicit-test-interface.json"
            interface_path.write_text(json.dumps(interface), encoding="utf-8")
            sds = root / "sds"
            sds.mkdir()
            for name in SDS_FILES:
                (sds / name).write_text("EXPLICIT_INERT_PREPARATION_ONLY", encoding="utf-8")
            kwargs = dict(
                resolved_path=paths["geometry"],
                numerics_path=config / "simion_solver_numerics.json",
                science_path=config / "ion_transport_science.json",
                interface_path=interface_path,
                gas_science_path=config / "gas_flow_science.json",
                environment_path=config / "gas_environment.json",
                source_spec_path=config / "cylindrical_particle_source.json",
                reference=reference,
                collision_sds_dir=sds,
            )
            receipt = prepare_current_cfd_fixture(root / "positive", **kwargs)
            self.assertFalse(receipt["qualified_evidence"])
            self.assertEqual(receipt["inputs"]["gas_producer_manifest"]["sha256"], reference["manifest"]["sha256"])
            for name in ("science", "numerics", "geometry"):
                self.assertEqual(receipt["inputs"]["gas_producer_" + name]["sha256"], records[name]["sha256"])
            self.assertEqual(list((root / "positive").rglob("*.pa*")), [])
            self.assertEqual(receipt["inputs"]["cylindrical_particle_source_receipt"]["identity"]["particle_count"], 100)
            altered = root / "changed-geometry.json"
            altered.write_bytes(paths["geometry"].read_bytes() + b" ")
            kwargs["resolved_path"] = altered
            with self.assertRaisesRegex(ValueError, "producer geometry"):
                prepare_current_cfd_fixture(root / "negative", **kwargs)
            self.assertFalse((root / "negative").exists())


    def test_current_runtime_keeps_direct_source_and_rejects_explicit_broken_producer(self):
        from msplatform.adapters.simion.sds_runtime_source import validate_runtime_manifest
        from msplatform.adapters.simion.gas_runtime import materialize_gas_runtime
        from msplatform.components.dual_cone_tandem_quadrupole.gas_field import prepare_cfd_gas_field
        from msplatform.contracts.gas_field import read_gas_field_data
        from msplatform.io.manifest_records import file_record
        from tests.components.dual_cone_tandem_quadrupole.test_gas_flow_contract import (
            _write_fixture, NUMERICS_PATH, GEOMETRY_PATH,
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            csv_path, metadata_path = _write_fixture(root)
            science_path = root / "science_resolved.json"
            interface = json.loads(GAS_INTERFACE.read_text())
            interface["runtime_artifact_contract"]["domain"] = dict(
                minimum_z_mm=0., maximum_z_mm=9., minimum_radius_mm=0., maximum_radius_mm=9.)
            data = read_gas_field_data(csv_path, metadata_path, science_path, NUMERICS_PATH, GEOMETRY_PATH)
            from msplatform.contracts.gas_field import write_gas_grid
            grid_path = csv_path.with_suffix(".h5")
            write_gas_grid(grid_path, data)
            records = {name: file_record(path, "required_evidence") for name, path in dict(
                field_grid=grid_path, field_metadata=metadata_path, science=science_path,
                numerics=NUMERICS_PATH, geometry=GEOMETRY_PATH).items()}
            field, metadata = prepare_cfd_gas_field(data, interface=interface, source_records=records)
            runtime, manifest_path = root / "direct.lua", root / "direct.json"
            materialize_gas_runtime(field, runtime, manifest_path, manifest_metadata=metadata)
            actual, actual_path = validate_runtime_manifest(manifest_path, interface)
            self.assertIsNone(actual["source"]["producer_reference"])
            self.assertEqual(actual_path, runtime.resolve())
            self.assertEqual(actual["source"]["source_contract_records"]["geometry"], records["geometry"])
            producer_path = root / "explicit-producer.json"
            producer = dict(status="success", products=dict(gas_field=dict(kind="gas_field", status="complete",
                data=records)))
            producer_path.write_text(json.dumps(producer), encoding="utf8")
            reference = dict(manifest=file_record(producer_path, "required_evidence"), product_id="gas_field")
            for name, selected, message in (
                ("malformed", {}, "explicit original product"),
                ("missing_product", dict(reference, product_id="missing"), "differs from explicit producer"),
            ):
                with self.subTest(name=name):
                    broken = json.loads(manifest_path.read_text())
                    broken["source"]["producer_reference"] = selected
                    selected_path = root / (name + ".json")
                    selected_path.write_text(json.dumps(broken), encoding="utf8")
                    with self.assertRaisesRegex(ValueError, message):
                        validate_runtime_manifest(selected_path, interface)
            bound = json.loads(manifest_path.read_text())
            bound["source"]["producer_reference"] = reference
            bound_path = root / "bound.json"
            bound_path.write_text(json.dumps(bound), encoding="utf8")
            self.assertEqual(validate_runtime_manifest(bound_path, interface)[1], runtime.resolve())
            producer["products"]["gas_field"]["data"]["field_grid"] = records["field_metadata"]
            producer_path.write_text(json.dumps(producer), encoding="utf8")
            bound["source"]["producer_reference"]["manifest"] = file_record(producer_path, "required_evidence")
            bound_path.write_text(json.dumps(bound), encoding="utf8")
            with self.assertRaisesRegex(ValueError, "differs from explicit producer"):
                validate_runtime_manifest(bound_path, interface)


class LargeGasRuntimeFreezeTests(unittest.TestCase):
    def test_public_preparation_freezes_large_valid_runtime_with_original_receipt_shape(self):
        from msplatform.adapters.simion.dual_cone_input_files import SDS_FILES
        from tests.components.dual_cone_tandem_quadrupole.test_sds_preparation import prepare_current_cfd_fixture
        from tests.components.dual_cone_tandem_quadrupole.test_simion_layer import PROJECT
        from msplatform.io.file_identity import file_sha256
        from msplatform.compute.api import calculate
        from msplatform.inputs.sds_collision_source import SDSCollisionSourceRequest
        from msplatform.storage import ArtifactStore
        from tests.contracts.test_support.dual_cone_current_gas import current_gas_fixture

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = PROJECT / "config"
            store = ArtifactStore(root / "store")
            fixture = current_gas_fixture(store, cover_transport_domain=True, grid_size=(1024, 1024))
            source = root / "reference.json"
            source.write_text(json.dumps(fixture["reference"]), encoding="utf8")
            calculate(SDSCollisionSourceRequest(source, config / "gas_field_interface.json", root), artifact_store=store)
            runtime = root / "gas_field_runtime.lua"
            original = runtime.read_bytes()
            self.assertGreater(len(original), 8 * 1024 * 1024)
            sds = root / "sds"
            sds.mkdir()
            for name in SDS_FILES:
                (sds / name).write_text("INERT_PREPARATION_ONLY", encoding="utf-8")
            output = root / "prepared"
            receipt = prepare_current_cfd_fixture(
                output,
                resolved_path=config / "resolved_geometry.json",
                numerics_path=config / "simion_solver_numerics.json",
                science_path=config / "ion_transport_science.json",
                interface_path=config / "gas_field_interface.json",
                gas_science_path=config / "gas_flow_science.json",
                environment_path=config / "gas_environment.json",
                source_spec_path=config / "cylindrical_particle_source.json",
                collision_sds_dir=sds,
                reference=fixture["reference"],
            )
            record = receipt["inputs"]["gas_field_runtime"]
            self.assertGreater(record["bytes"], 8 * 1024 * 1024)
            self.assertEqual(set(record), {"source_path", "frozen_path", "sha256", "bytes"})
            self.assertEqual(Path(record["frozen_path"]).read_bytes(), original)
            self.assertEqual(runtime.read_bytes(), original)
            self.assertEqual(file_sha256(Path(record["frozen_path"])), record["sha256"])
            self.assertEqual(file_sha256(runtime), record["sha256"])
            self.assertLess((output / "preparation_receipt.json").stat().st_size, 32 * 1024)
            self.assertFalse(receipt["qualified_evidence"])
            self.assertEqual(list(output.rglob("*.pa*")), [])


class ExplicitUniformStudyTests(unittest.TestCase):
    def test_named_control_and_explicit_pressure_reach_actual_preparation_and_program(self):
        from msplatform.adapters.simion.dual_cone_input_files import SDS_FILES
        from msplatform.applications.sds_preparation import prepare_uniform_inputs
        from msplatform.inputs.sds_preparation import SDSUniformInputPreparationRequest
        from msplatform.adapters.simion.gas_runtime import materialize_gas_runtime
        from msplatform.adapters.simion.resources import native_resource_path
        from msplatform.components.dual_cone_tandem_quadrupole.gas_field import prepare_uniform_rear_gas_field
        from msplatform.io.manifest_records import file_record
        from tests.contracts.test_support.dual_cone_transport import LUA
        from tests.components.dual_cone_tandem_quadrupole.test_simion_layer import PROJECT
        if not LUA.is_file():
            self.skipTest("standalone Lua 5.1 required for actual Program consumer; no native fallback")
        config = PROJECT / "config"
        source = json.loads((config / "uniform_rear_gas_field.json").read_text(encoding="utf8"))
        interface_path = config / "gas_field_interface.json"
        interface = json.loads(interface_path.read_text(encoding="utf8"))
        author = json.loads((config / "gas_environment.json").read_text(encoding="utf8"))
        geometry_path = config / "resolved_geometry.json"
        geometry = json.loads(geometry_path.read_text(encoding="utf8"))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            spec_path = root / "explicit-study.json"
            environment_path = root / "gas-environment.json"
            def construct(value, selected_author):
                spec_path.write_text(json.dumps(value), encoding="utf8")
                environment_path.write_text(json.dumps(selected_author), encoding="utf8")
                return prepare_uniform_rear_gas_field(value, interface=interface,
                    environment_author=selected_author, geometry=geometry, geometry_record=file_record(geometry_path,"required_evidence"),
                    environment_record=file_record(environment_path,"required_evidence"),
                    spec_record=file_record(spec_path,"required_evidence"),
                    interface_record=file_record(interface_path,"required_evidence"))
            changed = json.loads(json.dumps(source))
            changed["rear_region"] = {"pressure_pa": 125.}
            with self.assertRaisesRegex(ValueError, "must not duplicate"):
                construct(changed, author)
            for pressure in (125., 0.):
                with self.subTest(pressure_pa=pressure):
                    value = json.loads(json.dumps(source))
                    value["model_id"] = "explicit_" + str(pressure) + "_pa_rear_study"
                    selected_author = json.loads(json.dumps(author))
                    selected_author["outlet_pressure_pa"] = pressure
                    field, metadata = construct(value, selected_author)
                    runtime, manifest = root / (str(pressure)+".lua"), root / (str(pressure)+".json")
                    materialize_gas_runtime(field,runtime,manifest,manifest_metadata=metadata)
                    sds = root / ("sds-"+str(pressure)); sds.mkdir()
                    for name in SDS_FILES:(sds/name).write_text("INERT_TEST_ONLY",encoding="utf8")
                    output = root / ("prepared-"+str(pressure))
                    arguments=dict(resolved_path=config/"resolved_geometry.json",
                        numerics_path=config/"simion_solver_numerics.json",science_path=config/"ion_transport_science.json",
                        interface_path=interface_path,gas_science_path=config/"gas_flow_science.json",environment_path=environment_path,
                        source_spec_path=config/"cylindrical_particle_source.json",uniform_spec_path=spec_path,collision_sds_dir=sds)
                    receipt=prepare_uniform_inputs(SDSUniformInputPreparationRequest(output_dir=output,**arguments))
                    self.assertFalse(receipt["qualified_evidence"])
                    self.assertEqual(list(output.rglob("*.pa*")),[])
                    self.assertEqual(receipt["inputs"]["cylindrical_particle_source_receipt"]["identity"]["particle_count"],100)
                    if LUA.is_file():
                        harness=root/(str(pressure)+"-program.lua")
                        harness.write_text(r"""local load=loadfile;local config=assert(load(arg[1]))()
loadfile=function(path)if path==arg[1]then return function()return config end end;return load(path)end
local installs,seeds=0,0;local SDS={install=function()installs=installs+1 end}
simion={workbench_program=function()segment={}end,import=function()return SDS end}
os.getenv=function()return arg[1]end;seed=function(value)assert(value==config.random_seed);seeds=seeds+1 end
adj_elect={};ion_number=7;ion_time_of_flight=0;ion_time_step=1;ion_splat=0
ion_px_mm=config.device_x_offset_mm;ion_py_mm=config.device_y_offset_mm;ion_pz_mm=config.device_z_offset_mm+10
ion_vx_mm=0;ion_vy_mm=0;ion_vz_mm=0
local f=assert(io.open(arg[2],'rb'));local text=f:read('*a');f:close();assert(loadstring(text:gsub('adjustable%s+',''),'@'..arg[2]))()
segment.initialize_run();segment.initialize()
assert(SDS.pressure(ion_px_mm,ion_py_mm,ion_pz_mm)==tonumber(arg[3])*(760/101325))
assert(SDS.temperature(ion_px_mm,ion_py_mm,ion_pz_mm)==300)
local x,y,z=SDS.velocity(ion_px_mm,ion_py_mm,ion_pz_mm);assert(x==0 and y==0 and z==100)
segment.other_actions();segment.terminate();segment.terminate_run()
assert(installs==1 and seeds==1);print('EXPLICIT_UNIFORM_SDS=PASS')
""",encoding="utf8")
                        child=subprocess.run([str(LUA),str(harness),str(output/"solver/simion/run_config.lua"),
                            str(native_resource_path("dual_cone_gas_assisted_transport.lua")),str(pressure)],
                            cwd=output,capture_output=True,text=True,encoding="utf8",timeout=30)
                        self.assertEqual(child.returncode,0,child.stdout+child.stderr)
                        self.assertIn("EXPLICIT_UNIFORM_SDS=PASS",child.stdout)
                        print("EXPLICIT_UNIFORM_SOFTWARE="+json.dumps(dict(pressure_pa=pressure,lua=str(LUA),lua_sha256=hashlib.sha256(LUA.read_bytes()).hexdigest(),program_sha256=hashlib.sha256(native_resource_path("dual_cone_gas_assisted_transport.lua").read_bytes()).hexdigest())))
                    if pressure == 125.:
                        # Exercise real generated no-data/outside states through the
                        # actual Program and SDS binding; the supplier is inert.
                        from tests.contracts.test_gas_field_sampling import GasSamplingTests
                        from msplatform.adapters.simion.gas_runtime import compile_gas_runtime
                        missing_field = GasSamplingTests().grid((True, False, False, False))
                        missing_lua = root / "missing-support.lua"
                        missing_lua.write_text(compile_gas_runtime(missing_field), encoding="utf8", newline="\n")
                        loss_harness = root / "coverage-program.lua"
                        loss_harness.write_text(r'''local load=loadfile;local config=assert(load(arg[1]))()
config.gas_field_lua=arg[3];config.gas_field_frame_id='local'
config.gas_outside_domain_policy=arg[4];config.device_placement=nil
loadfile=function(path)if path==arg[1]then return function()return config end end;return load(path)end
local installs,seeds=0,0;local SDS={install=function()installs=installs+1 end}
simion={workbench_program=function()segment={}end,import=function()return SDS end}
os.getenv=function()return arg[1]end;seed=function(value)assert(value==config.random_seed);seeds=seeds+1 end
adj_elect={};ion_number=7;ion_time_of_flight=0;ion_time_step=1;ion_splat=0
ion_px_mm=config.device_x_offset_mm+tonumber(arg[5]);ion_py_mm=config.device_y_offset_mm
ion_pz_mm=config.device_z_offset_mm+1;ion_vx_mm=0;ion_vy_mm=0;ion_vz_mm=0
local f=assert(io.open(arg[2],'rb'));local text=f:read('*a');f:close()
assert(loadstring(text:gsub('adjustable%s+',''),'@'..arg[2]))()
segment.initialize_run();segment.initialize()
local field=assert(load(arg[3]))()
assert(field.sample(0,0,0,'local').status=='gas','reactivation point must be gas')
local expected=tonumber(arg[5])==1 and 'no_data' or 'outside_domain'
assert(field.sample(tonumber(arg[5]),0,1,'local').status==expected,'wrong test state')
local function final_lines()
 local h=assert(io.open(config.final_state_csv,'r'));local contents=h:read('*a');h:close()
 local rows={};for row in contents:gmatch('[^\r\n]+') do rows[#rows+1]=row end
 return rows
end
local fn=assert(SDS[arg[6]]);local ok,value=pcall(fn,ion_px_mm,ion_py_mm,ion_pz_mm)
if arg[4]=='error' and tonumber(arg[5])==2 then
 assert(not ok and tostring(value):find('gas-field query outside governed domain',1,true),tostring(value))
 assert(ion_splat==0);segment.terminate_run()
 assert(#final_lines()==1,'error must not publish a coverage terminal')
else
 assert(ok,'coverage loss must publish before the safe supplier fallback')
 local immediate=final_lines();assert(#immediate==2 and immediate[2]:match(',3$'),'loss must publish code 3 during callback')
 segment.other_actions();assert(ion_splat==1)
 -- Return to the supported gas corner: loss must remain latched.
 ion_px_mm=config.device_x_offset_mm;ion_pz_mm=config.device_z_offset_mm
 assert(SDS.pressure(ion_px_mm,ion_py_mm,ion_pz_mm)==0)
 assert(SDS.temperature(ion_px_mm,ion_py_mm,ion_pz_mm)==300)
 local x,y,z=SDS.velocity(ion_px_mm,ion_py_mm,ion_pz_mm);assert(x==0 and y==0 and z==0)
 segment.other_actions();segment.terminate();segment.terminate();segment.terminate_run()
 local rows=final_lines()
 assert(#rows==2 and rows[2]:match(',3$'),'expected exactly one code-3 terminal row')
end
assert(installs==1 and seeds==1);print('SDS_COVERAGE_PROGRAM=PASS')
''', encoding="utf8", newline="\n")
                        for policy, x in (("coverage_loss", 1), ("error", 1),
                                          ("coverage_loss", 2), ("error", 2)):
                            for channel in ("pressure", "temperature", "velocity"):
                                with self.subTest(policy=policy, x=x, channel=channel):
                                    observed = subprocess.run([str(LUA), str(loss_harness),
                                        str(output/"solver/simion/run_config.lua"),
                                        str(native_resource_path("dual_cone_gas_assisted_transport.lua")),
                                        str(missing_lua), policy, str(x), channel], cwd=output,
                                        capture_output=True, text=True, encoding="utf8", timeout=30)
                                    self.assertEqual(observed.returncode, 0, observed.stdout+observed.stderr)
                                    self.assertIn("SDS_COVERAGE_PROGRAM=PASS", observed.stdout)
                    broken=json.loads(manifest.read_text(encoding="utf8"))
                    broken["source"]["spec_record"]["sha256"]="0"*64
                    manifest.write_text(json.dumps(broken),encoding="utf8")
                    from msplatform.adapters.simion.sds_runtime_source import guard_runtime_manifest
                    with self.assertRaisesRegex(AssertionError,"SHA-256 changed"):
                        with guard_runtime_manifest(manifest, interface):
                            self.fail("tampered selected historical source admitted")
                    self.assertFalse((root/("bad-source-"+str(pressure))).exists())
            for pressure in (-1.,float("nan"),float("inf"),True):
                with self.subTest(invalid_pressure=pressure):
                    value=json.loads(json.dumps(source));value["model_id"]="explicit_invalid_pressure"
                    selected_author=json.loads(json.dumps(author));selected_author["outlet_pressure_pa"]=pressure
                    with self.assertRaises(ValueError):construct(value,selected_author)
            for model_id in ("",None,True):
                with self.subTest(invalid_model_id=model_id):
                    value=json.loads(json.dumps(source));value["model_id"]=model_id
                    with self.assertRaisesRegex(ValueError,"explicit uniform gas study model_id"):
                        construct(value,author)
