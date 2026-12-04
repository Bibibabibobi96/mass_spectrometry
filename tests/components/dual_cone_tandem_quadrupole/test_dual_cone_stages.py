"""Independent stage plans and real manifest readers over explicitly inert files."""

import copy
from functools import partial
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.adapters.simion import dual_cone_model_projection as projection
from msplatform.adapters.simion.dual_cone_geometry import ELECTRODE_IDS
from msplatform.results import dual_cone_stage_source as stage_source
from msplatform.adapters.simion.prepared_model import RF_PHYSICS
from msplatform.applications import dual_cone_native as native_operations
from msplatform.io.manifest_records import file_record
from tests.contracts.test_support.dual_cone_transport import request, ROOT


CLOCK = dict(
    clock_epoch_id="instrument_clock_epoch_v1",
    authority_sha256="6A035131B2BDBA6F7F20CBF6B6FD20EDAA5DCB3D7EC8EB7349F74F7AC35238A0",
    phase_reference_instrument_time_us=0,
)


def geometry():
    values = request()
    return projection.plan_geometry_stage(resolved=values["resolved"], numerics=values["numerics"])["projection"]


def model(*, amplitude=None, placement=None):
    electric = copy.deepcopy(request()["science"]["electric_field"])
    if amplitude is not None:
        electric["stage_1"]["rf_amplitude_v_zero_to_peak_per_group"] = amplitude
    return projection.plan_model_stage(geometry(), electric_field=electric, clock=CLOCK, physics=RF_PHYSICS,
                                   placement=placement)["projection"]


def record(root, name, text="INERT_NOT_NATIVE"):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return file_record(path, "required_evidence")


def receipts(*names, unknown=False):
    return json.dumps(
        [
            dict(
                operation_id=name,
                observation=dict(
                    exit_confirmed=not unknown, returncode=0, process_id=123, process_started_at_utc_ticks=456
                ),
            )
            for name in names
        ]
    )


def clocks(root):
    result = {}
    for key, name in (
        ("clock_authority", "instrument_clock_authority_v1.json"),
        ("instrument_epoch", "instrument_epoch_v1.json"),
    ):
        path = root / name
        path.write_bytes((ROOT / "src/msplatform/examples" / name).read_bytes())
        result[key] = file_record(path, "required_evidence")
    return result


def publish(root, kind, data, metadata):
    manifest = root / "run_manifest.json"
    manifest.write_text(
        json.dumps(
            dict(
                schema_version=2,
                role="simulation_run_manifest",
                status="success",
                project="inert-dualcone",
                run_id=root.name,
                mode="explicit_inert_reader_fixture",
                inputs={},
                outputs=list(data.values()),
                products={
                    "product": dict(
                        schema_version=1,
                        kind=kind,
                        status="complete",
                        data=data,
                        metadata=dict(backend="simion", domain_id="dual_cone", **metadata),
                    )
                },
            )
        )
    )
    return dict(manifest=file_record(manifest, "required_evidence"), product_id="product")


def raw_data(root):
    return {
        name: record(root, filename)
        for name, filename in (
            ("raw_geometry", "dual_cone.pa#"),
            ("fractional_surface", "dual_cone.pa-surf"),
            ("surface_witnesses", "surface.csv"),
            ("workbench", "model.iob"),
            ("zero_particle_format_control", "model.fly2"),
        )
    }


def fields_fixture(root, *, unknown=False, missing=None, amplitude=None, placement=None):
    root.mkdir(parents=True, exist_ok=True)
    doc = model(amplitude=amplitude, placement=placement)
    raw = raw_data(root)
    implementation = {name: record(root, name + ".inert") for name in ("simion", "refiner", "auditor")}
    authority = {name: raw[name] for name in ("raw_geometry", "fractional_surface", "surface_witnesses")}
    identity = projection.plan_fields_stage(
        doc, numerics=request()["numerics"], raw_records=authority, implementation_records=implementation
    )["spatial_identity"]
    data = dict(
        compiled_model=record(root, "model.json", json.dumps(doc)),
        family_raw=raw["raw_geometry"],
        family_surface=raw["fractional_surface"],
        family_carrier=record(root, "dual_cone.pa0"),
        surface_witnesses=raw["surface_witnesses"],
        field_native_receipts=record(root, "refine.json", receipts("refine_fields", unknown=unknown)),
        field_audit_receipts=record(root, "audit-process.json", receipts("audit_fields")),
        field_audit=record(root, "audit.json", json.dumps(dict(status="success", checked_domains=["dual_cone"]))),
        **clocks(root),
    )
    for eid in ELECTRODE_IDS:
        data["response_" + str(eid)] = record(root, "dual_cone.pa" + str(eid))
    if missing is not None:
        data.pop(missing)
    metadata = dict(
        field_status="available",
        source_status="not_requested",
        field_representation="producer_owned_dual_cone_fractional_family",
        spatial_identity=identity,
    )
    return publish(root, "field_bundle", data, metadata), identity


class IndependentStageTests(unittest.TestCase):
    def test_cold_stage_reader_preserves_store_claim_and_rejects_tampered_bytes(self):
        from msplatform.storage import ArtifactStore
        with tempfile.TemporaryDirectory() as directory:
            store = ArtifactStore(Path(directory) / 'store')
            work = store.new_work()
            data = raw_data(work)
            data['compiled_geometry'] = record(work, 'geometry.json', json.dumps(geometry()))
            data['native_stage_receipts'] = record(work, 'native.json',
                receipts('build_geometry', 'build_geometry_model', 'verify_geometry_model'))
            for row in data.values():
                row['path'] = Path(row['path']).relative_to(work).as_posix()
            publish(work, 'geometry_artifact', data, dict(sampled_particles=0, field_status='not_solved'))
            # This is small inert sealed data, not a native execution/publication proof.
            with store.put_asset_claimed('sealed_stage_fixture', 'dual-cone-cold-reader', work) as (asset_id, asset):
                reference = dict(manifest=file_record(asset / 'run_manifest.json', 'required_evidence'), product_id='product')
                product = stage_source.require_geometry_product(reference,
                    validate_projection=projection.require_geometry_projection)
                self.assertEqual(product.manifest_location, asset / 'run_manifest.json')
                store.collect(target_bytes=1)
                self.assertEqual(store.asset_status(asset_id)['state'], 'ready')
                product.data_path('surface_witnesses').write_text('TAMPERED_INERT_FIXTURE')
                with self.assertRaises((AssertionError, ValueError)):
                    stage_source.require_geometry_product(reference,
                        validate_projection=projection.require_geometry_projection)
            store.collect(target_bytes=1)
            self.assertEqual(store.asset_status(asset_id)['state'], 'deleted')
            with self.assertRaises((OSError, AssertionError, ValueError)):
                stage_source.require_geometry_product(reference,
                    validate_projection=projection.require_geometry_projection)

    def test_physical_drive_and_native_plan_admissions_remain_distinct(self):
        from msplatform.components.dual_cone_tandem_quadrupole.drive import validate_dual_cone_drive
        electric = request()['science']['electric_field']
        physical = validate_dual_cone_drive(electric)
        self.assertNotIn('electrode_group_ids', physical['stage_1'])
        self.assertEqual(physical['stage_1']['frequency_hz'], electric['stage_1']['frequency_hz'])
        for stage, key, value in (('stage_1', 'frequency_hz', 0), ('stage_2', 'frequency_hz', True),
                ('stage_1', 'rf_amplitude_v_zero_to_peak_per_group', -1),
                ('stage_2', 'phase_rad', float('nan')), ('stage_1', 'waveform', 'triangle'),
                ('static_electrodes_v', 'first_cone', float('inf'))):
            changed = copy.deepcopy(electric)
            changed[stage][key] = value
            with self.subTest(stage=stage, key=key), self.assertRaises(ValueError):
                validate_dual_cone_drive(changed)
        changed = copy.deepcopy(electric)
        changed['stage_1']['electrode_group_ids']['1'] = 21
        validate_dual_cone_drive(changed)  # Native slots are a technical constraint.
        with self.assertRaisesRegex(ValueError, 'native IDs'):
            projection.plan_model_stage(geometry(), electric_field=changed, clock=CLOCK, physics=RF_PHYSICS)
        with self.assertRaisesRegex(ValueError, 'phase reference instrument time 0'):
            projection.plan_model_stage(geometry(), electric_field=electric,
                clock=dict(CLOCK, phase_reference_instrument_time_us=1.), physics=RF_PHYSICS)
        import importlib.util
        self.assertIsNone(importlib.util.find_spec('msplatform.backends.simion.dual_cone_stages'))

    def test_geometry_and_model_need_no_gas_sds_source_or_trajectory(self):
        values = request()
        numerics = {name: values["numerics"][name] for name in ("schema_version", "role", "pa", "workbench")}
        numerics["pa"].pop("refine_policy")
        from unittest.mock import patch

        with (
            patch.object(Path, "mkdir", side_effect=AssertionError("pure stage attempted directory creation")),
            patch("subprocess.Popen", side_effect=AssertionError("pure stage attempted process launch")),
            patch(
                "msplatform.particle_release.release.generate_release_states",
                side_effect=AssertionError("source-free stage sampled particles"),
            ),
        ):
            result = projection.plan_geometry_stage(resolved=values["resolved"], numerics=numerics)
            projection.plan_model_stage(
                result["projection"],
                electric_field=values["science"]["electric_field"],
                clock=CLOCK,
                physics=RF_PHYSICS,
            )
        self.assertEqual(result["sampled_particles"], 0)
        self.assertEqual(result["fly_calls"], 0)
        self.assertEqual(result["refine_calls"], 0)
        prepared = projection.plan_model_stage(
            result["projection"], electric_field=values["science"]["electric_field"], clock=CLOCK, physics=RF_PHYSICS
        )
        self.assertEqual(prepared["sampled_particles"], 0)
        self.assertEqual(prepared["canonical_iob_role"], "implemented_pending_native_validation")
        self.assertNotIn("gas", json.dumps(prepared["projection"]))
        self.assertNotIn("source_spec", json.dumps(prepared["projection"]))

    def test_drive_changes_model_but_not_the_spatial_basis(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            raw = {name: record(root, name) for name in ("raw_geometry", "fractional_surface", "surface_witnesses")}
            resources = {name: record(root, name) for name in ("simion", "refiner", "auditor")}
            original = model()
            changed = model(amplitude=123)
            self.assertNotEqual(original["identity_sha256"], changed["identity_sha256"])
            first = projection.plan_fields_stage(
                original, numerics=request()["numerics"], raw_records=raw, implementation_records=resources
            )
            numerics = request()["numerics"]
            numerics["trajectory"]["sample_interval_us"] = 7
            second = projection.plan_fields_stage(
                changed, numerics=numerics, raw_records=raw, implementation_records=resources
            )
            self.assertEqual(first["spatial_identity"], second["spatial_identity"])
            numerics["pa"]["refine_policy"] = "explicit_convergence"
            numerics["pa"]["convergence_v"] = 0.0001
            refined = projection.plan_fields_stage(
                changed, numerics=numerics, raw_records=raw, implementation_records=resources
            )
            self.assertNotEqual(first["spatial_identity"], refined["spatial_identity"])

    def test_source_free_products_require_actual_native_closure(self):
        for kind in ("geometry_artifact", "prepared_model"):
            for missing in (None, "fractional_surface", "zero_particle_format_control", "native_stage_receipts"):
                with self.subTest(kind=kind, missing=missing), tempfile.TemporaryDirectory() as directory:
                    root = Path(directory)
                    data = raw_data(root)
                    if kind == "geometry_artifact":
                        data["compiled_geometry"] = record(root, "geometry.json", json.dumps(geometry()))
                        data["native_stage_receipts"] = record(
                            root,
                            "native.json",
                            receipts("build_geometry", "build_geometry_model", "verify_geometry_model"),
                        )
                        validator = partial(stage_source.require_geometry_product, validate_projection=projection.require_geometry_projection)
                    else:
                        data["compiled_model"] = record(root, "model.json", json.dumps(model()))
                        data["native_stage_receipts"] = record(
                            root, "native.json", receipts("materialize_geometry", "build_model", "verify_model")
                        )
                        data.update(clocks(root))
                        for name in ("model_configuration", "model_readback"):
                            data[name] = record(root, name)
                        validator = partial(stage_source.require_model_product, validate_projection=projection.require_model_projection)
                    if missing is not None:
                        data.pop(missing)
                    reference = publish(
                        root,
                        kind,
                        data,
                        dict(sampled_particles=0, field_status="not_solved", source_status="not_requested"),
                    )
                    if missing is None:
                        self.assertEqual(validator(reference).kind, kind)
                    else:
                        with self.assertRaisesRegex(ValueError, "closure is missing|no declared data member"):
                            validator(reference)

    def test_saved_basis_reuse_is_explicit_and_never_schedules_refine(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference, identity = fields_fixture(root / "producer")
            product, producer = stage_source.require_fields_product(reference, expected_spatial_identity=identity,
                        validate_projection=projection.require_model_projection,
                        validate_spatial_identity=projection.require_spatial_identity)
            self.assertEqual(product.reference, producer.reference)
            authority = {
                name: record(root, name) for name in ("raw_geometry", "fractional_surface", "surface_witnesses")
            }
            resources = {name: record(root, name) for name in ("simion", "refiner", "auditor")}
            graph = projection.plan_fields_stage(
                model(amplitude=123),
                numerics=request()["numerics"],
                raw_records=authority,
                implementation_records=resources,
                reused_spatial_identity=product.metadata["spatial_identity"],
            )
            self.assertEqual(graph["expected_operation_ids"], ["audit_fields"])
            self.assertNotIn("refine_fields", graph["expected_operation_ids"])
            self.assertEqual(graph["native_status"], "not_executed")
            with self.assertRaisesRegex(ValueError, "saved basis differs"):
                projection.plan_fields_stage(
                    model(amplitude=123),
                    numerics=request()["numerics"],
                    raw_records=authority,
                    implementation_records=resources,
                    reused_spatial_identity=dict(product.metadata["spatial_identity"], identity_sha256="0" * 64),
                )

    def test_missing_response_unknown_writer_and_changed_operator_fail(self):
        for scenario in ("missing", "unknown_writer", "changed_operator"):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as directory:
                reference, identity = fields_fixture(
                    Path(directory),
                    unknown=scenario == "unknown_writer",
                    missing="response_22" if scenario == "missing" else None,
                )
                if scenario == "changed_operator":
                    identity = dict(identity, identity_sha256="0" * 64)
                with self.assertRaises(ValueError):
                    stage_source.require_fields_product(reference, expected_spatial_identity=identity,
                        validate_projection=projection.require_model_projection,
                        validate_spatial_identity=projection.require_spatial_identity)

    def test_saved_field_fly_requires_explicit_gas_source_sds_and_collision_inputs(self):
        from tests.components.dual_cone_tandem_quadrupole.test_gas_flow_contract import _write_fixture
        from tests.contracts.test_support.dual_cone_transport import CONFIG
        from msplatform.adapters.simion.dual_cone_input_files import SDS_FILES

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference, _ = fields_fixture(root / "field")
            gas = root / "gas"
            gas.mkdir()
            from msplatform.components.dual_cone_tandem_quadrupole.gas_flow_request import resolve_gas_flow_request
            source_request = resolve_gas_flow_request(*(CONFIG / name for name in (
                "baseline.json", "resolved_geometry.json", "gas_flow_science.json", "comsol_solver_numerics.json", "gas_environment.json")))
            science = gas / "science_resolved.json"
            science.write_text(json.dumps(source_request["projected_science"], ensure_ascii=False, indent=2, allow_nan=False)+"\n", encoding="utf-8", newline="\n")
            csv_path, metadata = _write_fixture(gas, science_path=science,
                numerics_path=CONFIG/"comsol_solver_numerics.json", geometry_path=CONFIG/"resolved_geometry.json")
            from msplatform.contracts.gas_field import read_gas_field_data, write_gas_grid
            grid_path = csv_path.with_suffix(".h5")
            write_gas_grid(grid_path, read_gas_field_data(csv_path, metadata, science,
                CONFIG / "comsol_solver_numerics.json", CONFIG / "resolved_geometry.json"))
            inputs = dict(source_request["inputs"])
            records = dict(science=file_record(science, "required_evidence"),
                science_author=inputs["science"], numerics=inputs["numerics"], geometry=inputs["geometry"],
                environment=inputs["environment"], species_data=inputs["species_data"],
                constants_data=inputs["constants_data"], transport_data=inputs["transport_data"],
                field_grid=file_record(grid_path, "required_evidence"), field_metadata=file_record(metadata, "required_evidence"))
            inputs["science_resolved"] = records["science"]
            manifest = gas / "run_manifest.json"
            manifest.write_text(
                json.dumps(
                    dict(
                        schema_version=2,
                        role="simulation_run_manifest",
                        status="success",
                        project="dual_cone_tandem_quadrupole",
                        mode="axisymmetric_gas_flow_screening",
                        run_id="inert",
                        inputs=inputs,
                        outputs=[
                            file_record(grid_path, "required_evidence"),
                            file_record(metadata, "required_evidence"),
                        ],
                        products={"gas_field": dict(schema_version=1,kind="gas_field",status="complete",
                            metadata={"claim_scope":"inert_fixture_not_native", "backend":"comsol"},data=records)},
                    )
                )
            )
            gas_reference = dict(manifest=file_record(manifest, "required_evidence"), product_id="gas_field")
            values = request()
            sds = {name: record(root, name) for name in SDS_FILES}
            kwargs = dict(
                fields_reference=reference,
                gas_field_reference=gas_reference,
                source_spec=values["source_spec"],
                numerics=values["numerics"],
                collision_science=values["science"]["gas"],
                collision_sds_records=sds,
            )
            graph = native_operations.plan_saved_field_fly(**kwargs)
            self.assertEqual(graph["expected_operation_ids"], ["build_tracing_model", "verify_tracing_model", "fly"])
            self.assertEqual(graph["refine_calls"], 0)
            self.assertEqual(graph["geometry_build_calls"], 0)
            self.assertEqual(graph["collision"]["collision_gas_mass_amu"], 28.0134)
            self.assertEqual(graph["protection_status"], "owner_acquisition_required")
            self.assertEqual(graph["source_count"], 100)
            from tests.components.dual_cone_tandem_quadrupole.test_sds_preparation import prepare_current_cfd_fixture
            sds_dir = root / "inert_sds"
            sds_dir.mkdir()
            for name in SDS_FILES:
                (sds_dir / name).write_text("INERT_TEST_ONLY", encoding="utf-8")
            interface = json.loads((CONFIG/"gas_field_interface.json").read_text(encoding="utf-8"))
            interface["runtime_artifact_contract"]["domain"] = dict(
                minimum_z_mm=0., maximum_z_mm=9., minimum_radius_mm=0., maximum_radius_mm=9.)
            from msplatform.applications.dual_cone_native import admit_sds_gas_field
            from msplatform.contracts.gas_environment import GasEnvironment
            original_environment = (CONFIG / "gas_environment.json").read_bytes()
            geometry = json.loads((CONFIG / "resolved_geometry.json").read_text(encoding="utf-8"))
            _, field, _, environment = admit_sds_gas_field(gas_reference,
                environment_bytes=original_environment, resolved=geometry, interface=interface)
            self.assertEqual(GasEnvironment.from_dict(environment.to_dict()).fields[0], field.spec)
            with self.assertRaisesRegex(ValueError, "environment differs"):
                admit_sds_gas_field(gas_reference, environment_bytes=original_environment + b" ",
                    resolved=geometry, interface=interface)
            interface_path = root / "interface.json"
            interface_path.write_text(json.dumps(interface), encoding="utf-8")
            prepared = prepare_current_cfd_fixture(root / "prepared",
                resolved_path=CONFIG/"resolved_geometry.json", numerics_path=CONFIG/"simion_solver_numerics.json",
                science_path=CONFIG/"ion_transport_science.json", interface_path=interface_path,
                gas_science_path=CONFIG/"gas_flow_science.json", environment_path=CONFIG/"gas_environment.json",
                source_spec_path=CONFIG/"cylindrical_particle_source.json", reference=gas_reference,
                collision_sds_dir=sds_dir)
            self.assertEqual(prepared["inputs"]["physics_nitrogen.json"]["sha256"].lower(),
                             source_request["inputs"]["species_data"]["sha256"].lower())
            other_environment = json.loads((CONFIG/"gas_environment.json").read_text(encoding="utf-8"))
            other_environment["outlet_pressure_pa"] = 401
            other_path = root / "other_environment.json"
            other_path.write_text(json.dumps(other_environment), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "environment differs"):
                prepare_current_cfd_fixture(root / "not_created",
                    resolved_path=CONFIG/"resolved_geometry.json", numerics_path=CONFIG/"simion_solver_numerics.json",
                    science_path=CONFIG/"ion_transport_science.json", interface_path=interface_path,
                    gas_science_path=CONFIG/"gas_flow_science.json", environment_path=other_path,
                    source_spec_path=CONFIG/"cylindrical_particle_source.json", reference=gas_reference,
                    collision_sds_dir=sds_dir)
            self.assertFalse((root / "not_created").exists())
            with self.assertRaisesRegex(ValueError, "five-file"):
                native_operations.plan_saved_field_fly(**dict(kwargs, collision_sds_records={}))
            with self.assertRaisesRegex(ValueError, "must not duplicate"):
                native_operations.plan_saved_field_fly(
                    **dict(kwargs, collision_science=dict(values["science"]["gas"], collision_gas_mass_amu=0))
                )
            recorded = json.loads(metadata.read_text())
            recorded["solution_summary"]["mass_balance_relative_error"] = 1.0
            metadata.write_text(json.dumps(recorded))
            producer = json.loads(manifest.read_text())
            producer["outputs"][1] = file_record(metadata, "required_evidence")
            producer["products"]["gas_field"]["data"]["field_metadata"] = producer["outputs"][1]
            manifest.write_text(json.dumps(producer))
            limited_reference = dict(manifest=file_record(manifest, "required_evidence"), product_id="gas_field")
            from msplatform.results.gas_field import read_gas_field

            self.assertEqual(read_gas_field(limited_reference).data.row_count, 100)
            with self.assertRaisesRegex(ValueError, "mass-balance contract"):
                native_operations.plan_saved_field_fly(**dict(kwargs, gas_field_reference=limited_reference))


class StageOwnerGraphTests(unittest.TestCase):
    @patch.dict(os.environ, {"MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN": ""})
    def test_actual_plans_use_real_owner_dependencies_and_reject_undeclared_fallback(self):
        import os
        import sys
        from dataclasses import replace
        from unittest.mock import patch
        from tests.contracts.test_execution_runtime import NormalOwnerTests
        from msplatform.execution.owner import run_managed_stage
        from msplatform.execution.completion import no_particle_batch_completion_api

        for name in ("geometry", "model", "fields", "reuse"):
            with self.subTest(stage=name), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                helper = NormalOwnerTests()
                policy = root / "capacity.json"
                policy.write_text(json.dumps(helper._policy()))
                context = replace(helper._context(root), capacity_policy_path=policy)
                if name == "geometry":
                    values = request()
                    graph = projection.plan_geometry_stage(resolved=values["resolved"], numerics=values["numerics"])
                elif name == "model":
                    graph = projection.plan_model_stage(
                        geometry(),
                        electric_field=request()["science"]["electric_field"],
                        clock=CLOCK,
                        physics=RF_PHYSICS,
                    )
                else:
                    _, spatial = fields_fixture(root / "producer")
                    raw = {
                        key: record(root, key) for key in ("raw_geometry", "fractional_surface", "surface_witnesses")
                    }
                    implementation = {key: record(root, key) for key in ("simion", "refiner", "auditor")}
                    graph = projection.plan_fields_stage(
                        model(),
                        numerics=request()["numerics"],
                        raw_records=raw,
                        implementation_records=implementation,
                        reused_spatial_identity=spatial if name == "reuse" else None,
                    )
                calls = []

                def observed(_context, **kwargs):
                    calls.append(kwargs)
                    for key in ("stdout_path", "stderr_path", "usage_path"):
                        kwargs[key].write_text("INERT_OWNER_GRAPH_NO_NATIVE_RESULT")
                    return dict(
                        observation=dict(
                            exit_code=0, root_process_id=os.getpid(), root_process_started_at_utc_ticks=12345
                        ),
                        host_release=dict(
                            inherited=False, token="inert", error=None, result=dict(status="released", token="inert")
                        ),
                    )

                def action(session):
                    # The owner itself rejects omitted dependencies and forbidden
                    # fallback names before the mocked process transport runs.
                    forbidden = "refine_fields" if name == "reuse" else "hidden_automatic_fly"
                    with self.assertRaisesRegex(ValueError, "undeclared"):
                        session.run_process(
                            forbidden,
                            executable=Path(sys.executable),
                            arguments=["-V"],
                            role="GATE",
                            stage="software_tests",
                            limits=None,
                        )
                    if len(graph["expected_operation_ids"]) > 1:
                        with self.assertRaisesRegex(ValueError, "prerequisites"):
                            session.run_process(
                                graph["expected_operation_ids"][-1],
                                executable=Path(sys.executable),
                                arguments=["-V"],
                                role="GATE",
                                stage="software_tests",
                                limits=None,
                            )
                    for operation in graph["expected_operation_ids"]:
                        session.run_process(
                            operation,
                            executable=Path(sys.executable),
                            arguments=["-V"],
                            role="GATE",
                            stage="software_tests",
                            limits=None,
                        )
                    output = session.declare_file(session.result_dir / "graph.json", "required_evidence")
                    output.write_text(json.dumps(graph))
                    return dict(
                        status="success",
                        summary={"native_status": "not_executed"},
                        output_paths=[output],
                        required_output_paths=[output],
                        retention_preserve_paths=[],
                        manifest_extra_fields={},
                    )

                arguments = helper._arguments(root, action)
                arguments.update(
                    expected_operation_ids=graph["expected_operation_ids"],
                    operation_dependencies=graph["operation_dependencies"],
                    action_record=file_record(Path(__file__), "required_evidence"),
                    completion_api=no_particle_batch_completion_api,
                )
                with patch("msplatform.execution.run_session.run_observed_process", side_effect=observed):
                    result = run_managed_stage(context, **arguments)
                self.assertEqual(result["status"], "success")
                self.assertEqual(len(calls), len(graph["expected_operation_ids"]))


class ExistingModelConsumerTests(unittest.TestCase):
    def test_dual_cone_projection_uses_actual_existing_source_free_lua_consumer(self):
        import shutil
        import subprocess
        from msplatform.adapters.simion.resources import native_resource_path

        lua = Path(shutil.which("lua") or shutil.which("lua5.1") or "C:/Program Files/SIMION-2020/lua.exe")
        if not lua.is_file():
            self.skipTest("plain Lua unavailable; no native fallback")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            model_projection = model()
            configuration = root / "drive.lua"
            configuration.write_text(projection.render_model_stage_configuration(model_projection))
            script = root / "consumer.lua"
            script.write_text(
                """local pure=setmetatable({},{__index=function(_,name)
 assert(name~='simion' and name~='segment','source-free consumer used native state')
 return _G[name]
end})
local function load_pure(path)
 local chunk=assert(loadfile(path));setfenv(chunk,pure);return chunk()
end
local config=load_pure(%s)
local consumer=load_pure(%s).new(config,load_pure(%s),{}, {})
local zero=consumer.evaluate_at(0)
assert(#zero==7,'actual seven-electrode drive missing')
for i=1,7 do assert(zero[i].voltage_v==0) end
local quarter=consumer.evaluate_at(1e6/570000/4)
assert(quarter[4].native_targets[1].electrode_id==11 and quarter[4].voltage_v==300)
assert(quarter[5].native_targets[1].electrode_id==12 and quarter[5].voltage_v==-300)
assert(quarter[6].native_targets[1].electrode_id==21 and quarter[6].voltage_v==300)
assert(quarter[7].native_targets[1].electrode_id==22 and quarter[7].voltage_v==-300)
assert(consumer.describe().model_identity_sha256==%s)
print('DUAL_CONE_EXISTING_MODEL_CONSUMER=PASS SOURCE=False FIELD=False')
"""
                % (
                    json.dumps(str(configuration)),
                    json.dumps(str(native_resource_path("model_drive.lua"))),
                    json.dumps(str(native_resource_path("rf_drive.lua"))),
                    json.dumps(model_projection["identity_sha256"]),
                )
            )
            result = subprocess.run([str(lua), str(script)], cwd=root, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("SOURCE=False FIELD=False", result.stdout)


class SealedProductSelectionTests(unittest.TestCase):
    def test_explicit_missing_or_conflicting_product_is_never_repaired(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fields, identity = fields_fixture(root / "fields")
            kwargs = dict(validate_projection=projection.require_model_projection,
                          validate_spatial_identity=projection.require_spatial_identity)
            self.assertEqual(stage_source.require_fields_product(fields, **kwargs)[0].reference, fields)
            changed = copy.deepcopy(identity)
            changed['geometry_identity_sha256'] = '0' * 64
            with self.assertRaisesRegex(ValueError, 'selected actual spatial operator'):
                stage_source.require_fields_product(fields, expected_spatial_identity=changed, **kwargs)
            missing = copy.deepcopy(fields)
            missing['manifest']['path'] = str(root / 'missing.json')
            with self.assertRaises((OSError, ValueError, AssertionError)):
                stage_source.require_fields_product(missing, **kwargs)

    def test_complete_trajectory_selection_requires_actual_terminal_data_not_upstream_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data = {name: record(root, name + ".txt")
                    for name in ("final_state", "metrics", "preparation_receipt", "source_csv")}
            metadata = dict(model="dual_cone_sds_gas_assisted_transport")
            reference = publish(root, "trajectory_result", data, metadata)
            self.assertEqual(stage_source.require_trajectory_product(reference).reference, reference)
            data.pop("final_state")
            reference = publish(root, "trajectory_result", data, metadata)
            with self.assertRaises((KeyError, ValueError)):
                stage_source.require_trajectory_product(reference)
