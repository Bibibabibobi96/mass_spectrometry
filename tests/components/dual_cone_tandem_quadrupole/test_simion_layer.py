from __future__ import annotations

import csv
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from msplatform.io.file_identity import file_sha256
from msplatform.particle_release.release import generate_release_states, validate_release_spec
from msplatform.adapters.simion.dual_cone_grid import device_to_workbench_offsets
from msplatform.adapters.simion.dual_cone_geometry import render_gem
from msplatform.adapters.simion.dual_cone_input_files import SDS_FILES
from msplatform.applications.sds_preparation import prepare_collisionless_inputs, prepare_uniform_inputs
from msplatform.inputs.sds_preparation import C0InputPreparationRequest, SDSUniformInputPreparationRequest
from msplatform.adapters.simion.resources import native_resource_path
from msplatform.adapters.simion.sds_runtime_source import validate_runtime_manifest
from msplatform.analysis.dual_cone_trajectory import axial_reach_profile
from msplatform.cli import main


PROJECT = Path(__file__).resolve().parents[3] / "src/msplatform/components/dual_cone_tandem_quadrupole"
GAS_INTERFACE = PROJECT / "config" / "gas_field_interface.json"
DEFAULT_RESOLVED = PROJECT / "config" / "resolved_geometry.json"
DEFAULT_NUMERICS = PROJECT / "config" / "simion_solver_numerics.json"
UNIFORM_SPEC = PROJECT / "config" / "uniform_rear_gas_field.json"


def write_uniform_gas_fixture(output_lua, output_manifest, *, spec_path, interface_path):
    """Actual current component projection/compiler over explicit research fixtures."""
    from msplatform.components.dual_cone_tandem_quadrupole.gas_field import prepare_uniform_rear_gas_field
    from msplatform.adapters.simion.gas_runtime import materialize_gas_runtime
    from msplatform.io.manifest_records import file_record

    environment_path = PROJECT / "config/gas_environment.json"
    field, metadata = prepare_uniform_rear_gas_field(load(spec_path), interface=load(interface_path),
        environment_author=load(environment_path), geometry=load(DEFAULT_RESOLVED),
        environment_record=file_record(environment_path, "required_evidence"), geometry_record=file_record(DEFAULT_RESOLVED, "required_evidence"), spec_record=file_record(spec_path, "required_evidence"),
        interface_record=file_record(interface_path, "required_evidence"))
    return materialize_gas_runtime(field, output_lua, output_manifest, manifest_metadata=metadata)


def prepare(output_dir, **kwargs):
    return prepare_collisionless_inputs(C0InputPreparationRequest(output_dir=output_dir,
        resolved_path=DEFAULT_RESOLVED, numerics_path=DEFAULT_NUMERICS,
        science_path=PROJECT / "config/ion_transport_science.json", interface_path=GAS_INTERFACE,
        environment_path=kwargs.pop("environment_path", PROJECT / "config/gas_environment.json"), **kwargs))


def prepare_uniform(output_dir, *, collision_sds_dir, **kwargs):
    return prepare_uniform_inputs(SDSUniformInputPreparationRequest(output_dir=output_dir,
        resolved_path=DEFAULT_RESOLVED, numerics_path=DEFAULT_NUMERICS,
        science_path=PROJECT / "config/ion_transport_science.json", interface_path=GAS_INTERFACE,
        gas_science_path=PROJECT / "config/gas_flow_science.json",
        source_spec_path=PROJECT / "config/cylindrical_particle_source.json",
        uniform_spec_path=UNIFORM_SPEC, collision_sds_dir=collision_sds_dir,
        environment_path=kwargs.pop("environment_path", PROJECT / "config/gas_environment.json"), **kwargs))


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))



class SavedFlySourcePreparationTests(unittest.TestCase):
    def test_current_admitted_cfd_prepares_only_saved_model_source_files(self):
        from msplatform.applications.sds_preparation import prepare_saved_fly_files
        from msplatform.applications.dual_cone_native import _payload
        from msplatform.execution.native_source_guard import guard_native_source
        from msplatform.applications.dual_cone_native import admit_sds_gas_field
        from msplatform.storage import ArtifactStore
        from tests.contracts.test_support.dual_cone_current_gas import current_gas_fixture
        from tests.components.dual_cone_tandem_quadrupole.test_dual_cone_stages import model
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = ArtifactStore(root / "store")
            fixture = current_gas_fixture(store, cover_transport_domain=True)
            selected_model = model()
            science = load(PROJECT / "config/ion_transport_science.json")
            science["electric_field"] = json.loads(json.dumps(selected_model["electric_field"]))
            science_path = root / "science.json"
            science_path.write_text(json.dumps(science), encoding="utf8")
            sds = root / "sds"
            sds.mkdir()
            for name in SDS_FILES:
                (sds / name).write_bytes(b"INERT_SOURCE_ONLY_NO_NATIVE_EXECUTION")
            with guard_native_source(fixture["reference"], expected_kind="gas_field",
                    expected_artifact_root=store.root, artifact_store=store) as producer:
                opened, gas_field, gas_metadata, _ = admit_sds_gas_field(fixture["reference"],
                    environment_bytes=producer.data_path("environment").read_bytes(),
                    resolved=selected_model["geometry"]["resolved"], interface=load(GAS_INTERFACE))
                values = dict(resolved_path=producer.data_path("geometry"), numerics_path=DEFAULT_NUMERICS,
                    science_path=science_path, interface_path=GAS_INTERFACE,
                    gas_science_path=producer.data_path("science_author"),
                    environment_path=producer.data_path("environment"),
                    source_spec_path=PROJECT / "config/cylindrical_particle_source.json",
                    admitted_gas=opened, gas_field=gas_field, gas_metadata=gas_metadata,
                    collision_sds_dir=sds, model_projection=selected_model)
                receipt = prepare_saved_fly_files(root / "prepared", **values)
                self.assertEqual(_payload(opened), producer.reference)
                self.assertEqual(receipt["mode"], "gas_assisted_transport")
                self.assertFalse(receipt["qualified_evidence"])
                self.assertNotIn("gem", receipt["inputs"])
                self.assertNotIn("pa_cache_identity", receipt["inputs"])
                self.assertEqual(list((root / "prepared").rglob("*.gem")), [])
                self.assertEqual(list((root / "prepared").rglob("*.pa*")), [])
                source_identity = receipt["inputs"]["cylindrical_particle_source_receipt"]["identity"]
                self.assertEqual(source_identity["particle_count"], load(values["source_spec_path"])["mother_particle_count"])
                self.assertFalse(list((root / "prepared").rglob("cylindrical_particle_source.csv")))
                for name, record in receipt["inputs"]["simion_official_collision_sds"].items():
                    self.assertEqual(Path(record["frozen_path"]).read_bytes(), (sds / name).read_bytes())
                science["electric_field"]["stage_1"]["rf_amplitude_v_zero_to_peak_per_group"] += 1
                science_path.write_text(json.dumps(science), encoding="utf8")
                with self.assertRaisesRegex(ValueError, "drive differs"):
                    prepare_saved_fly_files(root / "wrong", **values)
                science["electric_field"]["stage_1"]["rf_amplitude_v_zero_to_peak_per_group"] -= 1
                science_path.write_text(json.dumps(science), encoding="utf8")
                (sds / SDS_FILES[0]).unlink()
                with self.assertRaisesRegex(ValueError, "closure is incomplete"):
                    prepare_saved_fly_files(root / "missing", **values)
                self.assertFalse((root / "missing").exists())
            with self.assertRaises(TypeError):
                prepare_saved_fly_files(root / "retired", **dict(values, materialize_geometry=False))

    def test_selected_raw_runtime_guard_preserves_exact_read_and_rejects_missing_or_tampered_wire(self):
        from msplatform.adapters.simion.sds_runtime_source import guard_runtime_manifest
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runtime, path = root / "field.lua", root / "manifest.json"
            manifest = write_uniform_gas_fixture(runtime, path, spec_path=UNIFORM_SPEC, interface_path=GAS_INTERFACE)
            original = runtime.read_bytes()
            with guard_runtime_manifest(path, load(GAS_INTERFACE)) as (selected, selected_runtime):
                self.assertEqual(selected, manifest)
                self.assertEqual(selected_runtime.read_bytes(), original)
            runtime.write_bytes(original + b"-- changed")
            with self.assertRaises(ValueError):
                with guard_runtime_manifest(path, load(GAS_INTERFACE)):
                    self.fail("tampered raw runtime admitted")
            runtime.unlink()
            with self.assertRaises(FileNotFoundError):
                with guard_runtime_manifest(path, load(GAS_INTERFACE)):
                    self.fail("missing raw runtime admitted")
            manifest["source"] = []
            path.write_text(json.dumps(manifest), encoding="utf8")
            with self.assertRaisesRegex(ValueError, "source must be an explicit object"):
                with guard_runtime_manifest(path, load(GAS_INTERFACE)):
                    self.fail("invalid source metadata admitted")


class SimionGeometryTests(unittest.TestCase):
    def test_default_diagnostic_axial_reach_counts_unique_ions(self) -> None:
        tracks = {
            1: ([-1.0, 2.0, 6.0], [0.0, 0.1, 0.2]),
            2: ([-1.0, 2.0, 4.0, 1.0], [0.0, 0.2, 0.3, 0.1]),
            3: ([-1.0, 2.0, 6.0], [0.0, 0.1, 0.2]),
        }
        edges, counts = axial_reach_profile(tracks, -2.0, 8.0)
        self.assertEqual(edges, [-2.0, 4.0, 6.0, 8.0])
        self.assertEqual(counts, [3, 2, 0])

    def test_axial_reach_rejects_reversed_or_nonfinite_limits(self) -> None:
        with self.assertRaisesRegex(ValueError, "must exceed"):
            axial_reach_profile({}, 1.0, 1.0)
        with self.assertRaisesRegex(ValueError, "finite"):
            axial_reach_profile({}, float("nan"), 1.0)

    def test_default_diagnostic_renders_three_panel_png(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            trajectory = root / "trajectory.csv"
            final_state = root / "final.csv"
            output = root / "diagnostic.png"
            with trajectory.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(
                    stream, fieldnames=("ion_number", "x_mm", "y_mm", "z_mm")
                )
                writer.writeheader()
                for ion, device_z in ((1, -1.0), (1, 120.0), (2, -1.0), (2, 10.0)):
                    writer.writerow(
                        {
                            "ion_number": ion,
                            "x_mm": 25.5,
                            "y_mm": 25.5,
                            "z_mm": device_z + 2.0,
                        }
                    )
            with final_state.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=("ion_number", "splat"))
                writer.writeheader()
                writer.writerows(
                    ({"ion_number": 1, "splat": 1}, {"ion_number": 2, "splat": 3})
                )
            argv = [
                "plot_simion_trajectory_projection.py",
                "--historical-translation-only",
                "--trajectory",
                str(trajectory),
                "--final-state",
                str(final_state),
                "--output",
                str(output),
            ]
            with mock.patch.object(sys, "argv", argv):
                self.assertEqual(main(["dual-cone-trajectory-projection", *argv[1:]]), 0)
            self.assertGreater(output.stat().st_size, 10_000)

    def test_gem_uses_shared_rod_renderer_and_distinct_namespaces(self) -> None:
        numerics = load(DEFAULT_NUMERICS)
        gem = render_gem(load(DEFAULT_RESOLVED), numerics)
        for electrode in (1, 2, 3, 11, 12, 21, 22):
            self.assertIn(f"e({electrode})", gem)
        self.assertIn("cylinder(0,0,0,4.3,1.88,49.2)", gem)
        self.assertIn("2.39", gem)
        self.assertIn("110.22", gem)
        self.assertIn("0.75", gem)
        self.assertIn("$(122/mmgu+1)", gem)
        self.assertIn("C0 limitation", gem)
        source = (
            PROJECT.parents[1] / "adapters/simion/dual_cone_geometry.py"
        ).read_text(encoding="utf-8")
        self.assertIn("render_grouped_rod_array_gem", source)
        self.assertNotIn("def _stage_1_rods", source)
        self.assertEqual(device_to_workbench_offsets(numerics), (25.5, 25.5, 2.0))
        self.assertIn("device_to_workbench_offset_mm", source)

    def test_geometry_adapter_is_cold_and_old_cli_is_absent(self) -> None:
        code = """
import importlib.abc, importlib.util, json, sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
class NoBackend(importlib.abc.MetaPathFinder):
    def find_spec(self,fullname,path=None,target=None):
        if fullname == 'msplatform.backends' or fullname.startswith('msplatform.backends.'):
            raise AssertionError('geometry adapter imported backend: '+fullname)
sys.meta_path.insert(0,NoBackend())
from msplatform.adapters.simion.dual_cone_geometry import render_gem, native_geometry_specification
config=Path(sys.argv[2])
r=json.loads((config/'resolved_geometry.json').read_bytes())
n=json.loads((config/'simion_solver_numerics.json').read_bytes())
assert 'surface=fractional' in render_gem(r,n)
spec=native_geometry_specification(r,n,Path('solver'))
assert spec['grid']==dict(nx=103,ny=103,nz=245,dx_mm=.5,dy_mm=.5,dz_mm=.5)
assert spec['electrode_witness_ids']==[1,2,3,11,12,21,22]
assert spec['physical_samples']==[dict(gu=[51,51,1],metal=False,label='upstream_axis_vacuum')]
print('COLD_DUAL_CONE_GEOMETRY=PASS')
"""
        result = subprocess.run([sys.executable, '-I', '-B', '-c', code,
            str(PROJECT.parents[2]), str(PROJECT/'config')], cwd=PROJECT.parents[3], capture_output=True,
            text=True, encoding='utf8', timeout=15, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('COLD_DUAL_CONE_GEOMETRY=PASS', result.stdout)
        retired = subprocess.run([sys.executable, '-m', 'msplatform.backends.simion.dual_cone_geometry'],
            cwd=PROJECT.parents[3], capture_output=True, text=True, encoding='utf8', timeout=15, check=False)
        self.assertNotEqual(retired.returncode, 0)
        self.assertIn('No module named msplatform.backends.simion.dual_cone_geometry', retired.stderr)

    def test_science_contract_makes_simion_the_only_trajectory_authority(self) -> None:
        science = load(PROJECT / "config" / "ion_transport_science.json")
        self.assertEqual(science["trajectory_authority"], "simion")
        environment = load(PROJECT / "config/gas_environment.json")
        self.assertEqual(environment["collision_model_ref"]["model_id"], "simion_official_collision_sds")
        self.assertEqual(environment["species_ref"]["species_id"], "n2")

    def test_source_cylinder_can_be_wider_than_the_first_aperture(self) -> None:
        source = load(PROJECT / "config" / "cylindrical_particle_source.json")
        resolved = load(PROJECT / "config" / "resolved_geometry.json")
        gas_science = load(PROJECT / "config" / "gas_flow_science.json")
        radius = source["geometry"]["radius_mm"]
        validate_release_spec(source)
        states = generate_release_states(source)
        self.assertEqual(len(states), 100)
        self.assertTrue(all(state["vz_m_s"] >= 1.0 for state in states))
        self.assertEqual(radius, 1.5)
        self.assertGreater(radius, resolved["geometry_mm"]["first_cone"]["aperture_radius_mm"])
        self.assertLess(radius, gas_science["geometry_proxy"]["upstream_plenum_radius_mm"])

    def test_rf_operating_point_uses_confirmed_peak_to_ground_voltage(self) -> None:
        field = load(PROJECT / "config" / "ion_transport_science.json")["electric_field"]
        basis = field["operating_point_basis"]
        self.assertEqual(basis["frequency_range_hz"], [550000.0, 590000.0])
        self.assertEqual(basis["selected_nominal_frequency_hz"], 570000.0)
        self.assertEqual(basis["voltage_interpretation"], "peak_to_ground_per_electrode_group")
        self.assertEqual(basis["opposed_group_voltage_v_peak_to_peak"], 1200.0)
        for name in basis["applies_to"]:
            stage = field[name]
            self.assertEqual(stage["waveform"], "sine")
            self.assertEqual(stage["frequency_hz"], 570000.0)
            self.assertEqual(stage["rf_amplitude_v_zero_to_peak_per_group"], 300.0)

    def test_program_composes_shared_rf_and_official_sds_without_python_tracing(self) -> None:
        program = native_resource_path("dual_cone_gas_assisted_transport.lua").read_text(
            encoding="utf-8"
        )
        self.assertIn("loadfile(assert(config.rf_drive_kernel))", program)
        self.assertIn("simion.import(assert(config.collision_sds_lua), 'noinstall')", program)
        binding = native_resource_path("collision_sds_binding.lua").read_text(encoding="utf-8")
        self.assertIn("SDS.install()", binding)
        self.assertNotIn("adj_electrode", program)
        self.assertIn("adj_elect[id] = voltage", program)
        self.assertIn("apply_at(ion_time_of_flight, set_electrode_voltage)", program)
        self.assertIn("stage_1.timestep_cap_us, stage_2.timestep_cap_us", program)
        self.assertEqual(program.count("function segment.fast_adjust()"), 1)
        self.assertEqual(program.count("function segment.tstep_adjust()"), 1)
        self.assertEqual(program.count("function segment.terminate()"), 1)
        self.assertIn("binding.install(SDS,field", program)
        self.assertIn("terminal_code[ion_number] = 3", program)
        self.assertIn("status=='no_data'", binding)
        self.assertIn("options.on_coverage_lost()", binding)
        self.assertIn("ion_splat = 1", program)
        self.assertIn("emit_final(3)", program)
        self.assertLess(
            program.index("function segment.other_actions()"),
            program.index("terminal_code[ion_number] = 3"),
        )
        self.assertIn("trajectory_samples.csv", (PROJECT.parents[1] / "adapters/simion/dual_cone_input_files.py").read_text(encoding="utf-8"))

    def test_published_gas_runtime_real_entry_preserves_output_and_rejects_tampering(self) -> None:
        from msplatform.adapters.simion.gas_runtime import materialize_gas_runtime
        from msplatform.components.dual_cone_tandem_quadrupole.gas_field import prepare_cfd_gas_field
        from msplatform.results.gas_field import read_gas_field
        from msplatform.storage import ArtifactStore
        from tests.contracts.test_support.dual_cone_current_gas import current_gas_fixture
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = ArtifactStore(root / 'store')
            fixture = current_gas_fixture(store, cover_transport_domain=True)
            reference = fixture['reference']
            source = root / 'reference.json'; source.write_text(json.dumps(reference), encoding='utf8')
            output = root / 'runtime'
            lua, manifest = output / 'gas_field_runtime.lua', output / 'gas_field_manifest.json'
            opened = read_gas_field(reference)
            definition, metadata = prepare_cfd_gas_field(opened.data, interface=load(GAS_INTERFACE),
                producer_reference=opened.artifact.reference, source_records=opened.artifact.data_records)
            materialize_gas_runtime(definition, lua, manifest, manifest_metadata=metadata)
            expected = (lua.read_bytes(), manifest.read_bytes())
            command = [sys.executable, '-I', '-B', '-X', 'utf8', '-m', 'msplatform', 'sds-collision-source',
                '--source-reference', str(source), '--interface', str(GAS_INTERFACE),
                '--output-dir', str(output), '--artifact-root', str(store.root)]
            result = subprocess.run(command, cwd=root, timeout=30, capture_output=True, text=True, encoding='utf8')
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(json.loads(result.stdout)['manifest'], str(manifest.resolve()))
            self.assertEqual((lua.read_bytes(), manifest.read_bytes()), expected)
            retired = subprocess.run([sys.executable, '-I', '-B', '-m',
                'msplatform.workflows.dual_cone_transport', '--help'], cwd=root, timeout=30,
                capture_output=True, text=True, encoding='utf8')
            self.assertNotEqual(retired.returncode, 0)
            self.assertIn('ModuleNotFoundError', retired.stderr)
            self.assertFalse((PROJECT.parents[3] / 'src/msplatform/workflows/resources/dual_cone_build_gas_runtime.ps1').exists())
            invalid = subprocess.run(command + ['--comsol-run-directory', str(root)], cwd=root, timeout=30,
                capture_output=True, text=True, encoding='utf8')
            self.assertNotEqual(invalid.returncode, 0)
            fixture['csv_path'].write_bytes(fixture['csv_path'].read_bytes() + b'tamper')
            failed = subprocess.run(command, cwd=root, timeout=30, capture_output=True, text=True, encoding='utf8')
            self.assertNotEqual(failed.returncode, 0)
            self.assertEqual((lua.read_bytes(), manifest.read_bytes()), expected)

    def test_historical_cfd_manifest_stays_a_guarded_read_only_scientific_source(self) -> None:
        from msplatform.execution.native_source_guard import guard_historical_run
        from msplatform.io.manifest_records import file_record
        from msplatform.results.gas_field import read_gas_field
        from tests.contracts.test_support.dual_cone_transport import write_published_gas_fixture
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'recorded-cfd'
            fixture = write_published_gas_fixture(root)
            current = read_gas_field(fixture['reference'])
            manifest = root / 'run_manifest.json'
            document = json.loads(manifest.read_text(encoding='utf8'))
            # Exact historical gas-field protocol: original three scientific input names,
            # two sealed field outputs, and no product declaration or execution code.
            document.pop('products')
            document['outputs'] = [file_record(fixture[name], 'required_evidence')
                                   for name in ('csv_path', 'metadata_path')]
            current.artifact.data_path('field_grid').unlink()
            document['inputs'] = {name: document['inputs'][source] for name, source in (
                ('gas_flow_science', 'science_resolved'), ('comsol_solver_numerics', 'numerics'),
                ('resolved_geometry', 'geometry'))}
            config_path = root / 'run_config.json'
            config = json.loads(config_path.read_text(encoding='utf8'))
            config['inputs'] = {name: row['path'] for name, row in document['inputs'].items()}
            config_path.write_text(json.dumps(config), encoding='utf8')
            document['run_config'] = file_record(config_path, 'required_evidence')
            manifest.write_text(json.dumps(document), encoding='utf8')
            reference = dict(manifest=file_record(manifest, 'required_evidence'), product_id='gas_field')
            before = {path: path.read_bytes() for path in (manifest, fixture['csv_path'], fixture['metadata_path'])}
            with guard_historical_run(reference['manifest'], expected_project='dual_cone_tandem_quadrupole',
                    expected_mode='axisymmetric_gas_flow_screening') as historical:
                for name in document['inputs']:
                    historical.input(name)
                for row in document['outputs']:
                    historical.output(Path(row['path']).relative_to(root).as_posix())
                opened = read_gas_field(reference)
                self.assertTrue(opened.artifact.metadata['legacy_manifest'])
                self.assertEqual(opened.data.row_count, 100)
                self.assertEqual(opened.data, current.data)
            self.assertEqual({path: path.read_bytes() for path in before}, before)

    def test_current_sds_conversion_rejects_wrong_store_missing_and_raw_source(self) -> None:
        from msplatform.compute.api import calculate
        from msplatform.inputs.sds_collision_source import SDSCollisionSourceRequest
        from msplatform.storage import ArtifactStore
        from tests.contracts.test_support.dual_cone_current_gas import current_gas_fixture
        from tests.contracts.test_support.dual_cone_transport import write_published_gas_fixture
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = ArtifactStore(root / 'store')
            fixture = current_gas_fixture(store, cover_transport_domain=True)
            source = root / 'reference.json'; source.write_text(json.dumps(fixture['reference']), encoding='utf8')
            request = SDSCollisionSourceRequest(source, GAS_INTERFACE, root / 'output')
            with self.assertRaisesRegex(ValueError, 'selected Store'):
                calculate(request, artifact_store=ArtifactStore(root / 'other-store'))
            historical = write_published_gas_fixture(root / 'recorded-source', cover_transport_domain=True)
            source.write_text(json.dumps(historical['reference']), encoding='utf8')
            with self.assertRaisesRegex(ValueError, 'selected Store'):
                calculate(request, artifact_store=store)
            source.write_text(json.dumps(fixture['reference']), encoding='utf8')
            fixture['metadata_path'].unlink()
            with self.assertRaises((OSError, ValueError, AssertionError)):
                calculate(request, artifact_store=store)
            self.assertFalse((root / 'output').exists())
            with self.assertRaises(TypeError):
                SDSCollisionSourceRequest(str(source), GAS_INTERFACE, root / 'output')


class GasPreparationTests(unittest.TestCase):
    def test_uniform_runtime_rejects_rehashed_payload_not_derived_from_environment(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runtime, manifest = root / "gas.lua", root / "manifest.json"
            write_uniform_gas_fixture(runtime, manifest, spec_path=UNIFORM_SPEC, interface_path=GAS_INTERFACE)
            runtime.write_text(runtime.read_text(encoding="utf-8") + "\n-- forged\n", encoding="utf-8")
            document = load(manifest)
            document["runtime_lua"]["sha256"] = file_sha256(runtime)
            manifest.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "runtime differs from its resolved environment"):
                validate_runtime_manifest(manifest, load(GAS_INTERFACE))

    def test_c0_pure_preparation_keeps_fractional_geometry_and_no_pa_payload(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "prepared"
            receipt = prepare(output)
            self.assertEqual(receipt["physical_model"], "collisionless_c0")
            self.assertEqual(receipt["collision_model"], "none")
            self.assertFalse(receipt["qualified_evidence"])
            gem = Path(receipt["inputs"]["gem"]["path"]).read_text(encoding="utf-8")
            self.assertEqual(gem, render_gem(load(DEFAULT_RESOLVED), load(DEFAULT_NUMERICS)))
            self.assertIn("surface=fractional", gem)
            self.assertEqual(list(output.rglob("*.pa*")), [])
            for name in ("resolved_geometry", "simion_solver_numerics", "ion_transport_science",
                         "gas_field_interface", "rf_drive_kernel", "simion_program"):
                record = receipt["inputs"][name]
                self.assertEqual(set(record), {"source_path", "frozen_path", "sha256", "bytes"})
                self.assertEqual(Path(record["frozen_path"]).read_bytes(), Path(record["source_path"]).read_bytes())
            original_receipt = (output / "preparation_receipt.json").read_bytes()
            with self.assertRaises(FileExistsError):
                prepare(output)
            self.assertEqual((output / "preparation_receipt.json").read_bytes(), original_receipt)

    def test_c0_builder_identity_binds_actual_unique_grid_projection(self):
        from msplatform.adapters.simion import dual_cone_grid
        with tempfile.TemporaryDirectory() as directory:
            output=Path(directory)/'prepared'
            receipt=prepare(output,simion_exe=Path(sys.executable))
            record=receipt['inputs']['pa_cache_identity']
            identity=json.loads(Path(record['path']).read_text())
            self.assertEqual(identity['builder_identity']['grid_projection_sha256'],
                file_sha256(Path(dual_cone_grid.__file__).resolve()))
            self.assertEqual(list(output.rglob('*.pa#')),[])

    def test_preparation_rejects_missing_selected_source_and_changed_copy(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with mock.patch("msplatform.applications.sds_preparation.native_resource_path", return_value=root / "missing.lua"):
                with self.assertRaises(FileNotFoundError):
                    prepare(root / "missing_source")
            copy_file = shutil.copyfile

            def corrupt_copy(source: Path, target: Path) -> None:
                copy_file(source, target)
                content = target.read_bytes()
                target.write_bytes(bytes([content[0] ^ 1]) + content[1:])

            with mock.patch("msplatform.io.manifest_records.shutil.copyfile", side_effect=corrupt_copy):
                with self.assertRaisesRegex(AssertionError, "frozen input SHA-256 changed"):
                    prepare(root / "changed_copy")
            self.assertFalse((root / "changed_copy/preparation_receipt.json").exists())

    def test_preparation_executes_from_detached_sources_with_shared_freezer(self) -> None:
        repo = PROJECT.parents[3]
        with tempfile.TemporaryDirectory() as directory:
            snapshot = Path(directory) / "snapshot"
            for relative in ("src/msplatform/components/dual_cone_tandem_quadrupole/config",):
                shutil.copytree(repo / relative, snapshot / relative,
                    ignore=lambda folder, names: [name for name in names
                        if name == "__pycache__" or ((Path(folder)/name).is_file()
                            and Path(name).suffix not in {".py", ".json", ".lua"})])
            from msplatform.io.manifest_records import freeze_file
            from tests.contracts.test_support.source_copy import copy_scientific_core

            copy_scientific_core(repo, snapshot)
            kernel = Path("src/msplatform/adapters/simion/resources/rf_drive.lua")
            (snapshot / kernel).parent.mkdir(parents=True, exist_ok=True)
            def freeze_selected(relative):
                if not (snapshot / relative).exists():
                    freeze_file(repo / relative, snapshot / relative)
                self.assertEqual(file_sha256(snapshot / relative), file_sha256(repo / relative))
                self.assertEqual((snapshot / relative).read_bytes(), (repo / relative).read_bytes())

            kernel = Path("src/msplatform/adapters/simion/resources/rf_drive.lua")
            (snapshot / kernel).parent.mkdir(parents=True, exist_ok=True)
            freeze_selected(kernel)
            program = Path("src/msplatform/adapters/simion/resources/dual_cone_gas_assisted_transport.lua")
            freeze_selected(program)
            binding = Path("src/msplatform/adapters/simion/resources/collision_sds_binding.lua")
            freeze_selected(binding)

            code = r"""
from pathlib import Path
from msplatform.execution import inputs as frozen_inputs
from msplatform.applications import sds_preparation as p
from msplatform.inputs.sds_preparation import C0InputPreparationRequest, SDSUniformInputPreparationRequest
from msplatform.adapters.simion.dual_cone_input_files import SDS_FILES
assert Path(p.__file__).resolve().is_relative_to(Path.cwd())
assert Path(frozen_inputs.__file__).resolve().is_relative_to(Path.cwd())
import sys
case = Path(sys.argv[2]); case.mkdir()
config=Path.cwd() / 'src/msplatform/components/dual_cone_tandem_quadrupole/config'
kwargs=dict(resolved_path=config/'resolved_geometry.json', numerics_path=config/'simion_solver_numerics.json',
 science_path=config/'ion_transport_science.json',interface_path=config/'gas_field_interface.json',
 environment_path=config/'gas_environment.json')
c0 = p.prepare_collisionless_inputs(C0InputPreparationRequest(output_dir=case/'c0',**kwargs))
sds = case / 'sds'; sds.mkdir()
for name in SDS_FILES:
    (sds/name).write_text('inert fixture\n', encoding='utf-8')
gas = p.prepare_uniform_inputs(SDSUniformInputPreparationRequest(output_dir=case/'gas',**kwargs,
    gas_science_path=config/'gas_flow_science.json',source_spec_path=config/'cylindrical_particle_source.json',
    uniform_spec_path=config/'uniform_rear_gas_field.json',collision_sds_dir=sds))
for receipt in (c0, gas):
    record = receipt['inputs']['resolved_geometry']
    assert set(record) == {'source_path', 'frozen_path', 'sha256', 'bytes'}
    assert Path(record['frozen_path']).read_bytes() == Path(record['source_path']).read_bytes()
assert gas['inputs']['cylindrical_particle_source_receipt']['identity']['particle_count'] == 100
assert not list(case.rglob('*.pa*'))
for name, module in tuple(sys.modules.items()):
    if name.startswith('msplatform') and getattr(module, '__file__', None):
        assert Path(module.__file__).resolve().is_relative_to(Path.cwd() / 'src'), (name, module.__file__)
assert not any(name.split('.')[0] in {'common','projects','integrations'} for name in sys.modules)
print('DETACHED_DUAL_CONE_PREPARE=PASS MODES=2')
"""
            # -I ignores inherited author/PYTHONPATH entries; only this selected
            # frozen src/root pair is added before importing its selector.
            code = ("import sys; from pathlib import Path; root=Path(sys.argv[1]); sys.path[:0]=[str(root/'src'),str(root)]; "
                    "from msplatform.execution.inputs import python_import_roots; "
                    "sys.path[:0] = python_import_roots(Path(sys.argv[1]));\n") + code
            command = [sys.executable, "-I", "-B", "-c", code, str(snapshot), str(snapshot / "positive")]
            result = subprocess.run(command, cwd=snapshot,
                env={**os.environ, "PYTHONPATH": str(repo)}, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=30, check=False)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("DETACHED_DUAL_CONE_PREPARE=PASS MODES=2", result.stdout)
            adapter = snapshot/'src/msplatform/adapters/simion/rf_electrode_mapping.py'
            adapter_bytes = adapter.read_bytes()
            adapter.unlink()
            try:
                missing = subprocess.run([*command[:-1], str(snapshot / "missing-provider")], cwd=snapshot,
                    env={**os.environ, "PYTHONPATH": str(repo)}, capture_output=True, text=True,
                    encoding="utf-8", errors="replace", timeout=30, check=False)
                self.assertNotEqual(missing.returncode, 0)
                self.assertIn("No module named 'msplatform.adapters.simion.rf_electrode_mapping'",
                              missing.stderr)
            finally:
                adapter.write_bytes(adapter_bytes)

    def test_gas_assisted_mode_fails_before_creating_output_without_field(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "run"
            with self.assertRaises(TypeError):
                prepare_uniform(output)
            self.assertFalse(output.exists())

    def test_manifest_hash_and_required_functions_are_fail_closed(self) -> None:
        interface = load(GAS_INTERFACE)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runtime = root / "field.lua"
            path = root / "manifest.json"
            manifest = write_uniform_gas_fixture(runtime, path, spec_path=UNIFORM_SPEC, interface_path=GAS_INTERFACE)
            manifest["runtime_lua"]["sha256"] = "0" * 64
            path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "SHA-256 differs"):
                validate_runtime_manifest(path, interface)
            runtime.write_text("return {}", encoding="utf-8")
            manifest["runtime_lua"]["sha256"] = file_sha256(runtime)
            path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "omits required function sample"):
                validate_runtime_manifest(path, interface)

    def test_valid_gas_package_freezes_official_sds_closure_by_hash(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sds = root / "sds"
            sds.mkdir()
            for name in SDS_FILES:
                (sds / name).write_text(f"fixture {name}\n", encoding="utf-8")
            runtime = root / "field.lua"
            manifest_path = root / "manifest.json"
            write_uniform_gas_fixture(runtime, manifest_path, spec_path=UNIFORM_SPEC, interface_path=GAS_INTERFACE)
            receipt = prepare_uniform(root / "run", collision_sds_dir=sds)
            self.assertEqual(receipt["trajectory_authority"], "simion")
            frozen = receipt["inputs"]["simion_official_collision_sds"]
            self.assertEqual(set(frozen), set(SDS_FILES))
            for record in frozen.values():
                self.assertEqual(set(record), {"source_path", "frozen_path", "sha256", "bytes"})
                self.assertEqual(file_sha256(Path(record["frozen_path"])), record["sha256"])
            source_receipt = receipt["inputs"]["cylindrical_particle_source_receipt"]["identity"]
            self.assertEqual(source_receipt["role"], "sds_source_release_receipt")
            self.assertEqual(source_receipt["status"], "generated")
            self.assertNotIn("state_table", source_receipt)
            self.assertEqual(source_receipt["release_spec"]["geometry"]["shape"], "cylinder")
            self.assertEqual(source_receipt["particle_count"], 100)
            fly2 = Path(receipt["inputs"]["particle_fly2"]["path"])
            source = fly2.read_text(encoding="utf-8")
            self.assertEqual(source.count("standard_beam {"), 100)
            self.assertIn("direction = vector(", source)
            self.assertIn("gas_flow_science", receipt["inputs"])
            altered = load(PROJECT / "config/gas_environment.json")
            altered["outlet_pressure_pa"] = 401
            altered_path = root / "altered_environment.json"
            altered_path.write_text(json.dumps(altered), encoding="utf-8")
            changed = prepare_uniform(root / "explicit_401_pa", collision_sds_dir=sds,
                                      environment_path=altered_path)
            original = validate_runtime_manifest(manifest_path, load(GAS_INTERFACE))[0]
            current = changed["inputs"]["gas_field_manifest_identity"]
            self.assertNotEqual(original["source"]["environment_record"]["sha256"],
                                current["source"]["environment_record"]["sha256"])
            self.assertEqual(original["source"]["environment_record"]["sha256"],
                             file_sha256(PROJECT / "config/gas_environment.json"))

    def test_uniform_rear_runtime_keeps_400_pa_and_zeroes_upstream_collisions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runtime = root / "field.lua"
            manifest_path = root / "manifest.json"
            manifest = write_uniform_gas_fixture(
                runtime,
                manifest_path,
                spec_path=UNIFORM_SPEC,
                interface_path=GAS_INTERFACE,
            )
            source = runtime.read_text(encoding="utf-8")
            self.assertEqual(manifest["role"], "dual_cone_gas_field_export")
            self.assertEqual(manifest["source"]["kind"], "prescribed_uniform_rear_gas")
            self.assertIn("pressure_pa=400", source)
            self.assertIn("pressure_pa=0", source)
            self.assertIn("lo=3", source)
            self.assertIn("ur=0,uz=100", source)
            self.assertEqual(manifest["sampling"]["outside_domain_policy"], "coverage_loss")
            validate_runtime_manifest(manifest_path, load(GAS_INTERFACE))


if __name__ == "__main__":
    unittest.main()
