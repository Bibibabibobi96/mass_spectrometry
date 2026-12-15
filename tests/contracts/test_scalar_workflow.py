"""Public scalar bridge contracts; all native operations are inert."""
import base64
import copy
import hashlib
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform import assembly, components
from msplatform.assembly.models.oa_tof.split_geometry import admit_split_geometry_facts
from msplatform.adapters.comsol.assembly_electrostatic_model import validate_request
from msplatform.applications.comsol_tracing import project_assembly_geometry
from msplatform.inputs.tracing_author import read_trace_author
from msplatform.applications.scalar_world_tracing import compile_scalar_inputs
from msplatform.applications.capability_planning import compile_admitted_simion_geometry as compile_assembly_geometry
from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model


class ScalarWorkflowTests(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.helper=SimpleNamespace(root=Path(temporary.name))
        examples = Path(__file__).resolve().parents[2] / "src/msplatform/examples"
        self.recipe = read_trace_author(examples / "oa_split_tof_comsol_small_v1.json").to_dict()
        simion = read_trace_author(examples / "oa_split_tof_native_small_v1.json").to_dict()
        self.recipe["particle_tracer"] = "simion"
        self.recipe["field_assembly_strategy"] = "sampled_joint_field"
        self.recipe["numerics"]["tracing"] = simion["numerics"]["tracing"]
        inputs = self.recipe
        parts = {name: components.resolve_component(value) for name,value in inputs["component_requests"].items()}
        self.instrument = assembly.assemble(inputs["composition"], parts)
        native_parts={name:components.resolve_component(value) for name,value in simion['component_requests'].items()}
        native_instrument=assembly.assemble(simion['composition'],native_parts)
        native_facts = admit_split_geometry_facts(native_instrument)
        native_geometry=compile_assembly_geometry(native_instrument,numerics=simion['numerics']['geometry'], split_facts=native_facts)
        drive=copy.deepcopy(simion['drive']);drive.pop('clock_authority')
        drive['clock'].update(simion['resolved_release']['clock'])
        self.model=compile_admitted_prepared_model(native_geometry,native_instrument.components_resolved,drive=drive,physics=simion['physics'], split_facts=native_facts)
        snapshot = {"composition_plan": self.instrument.composition_plan,
                    "components_resolved": self.instrument.components_resolved,
                    "components_source": self.instrument.components_source}
        self.projection = project_assembly_geometry(snapshot, outer_box_mm=inputs["numerics"]["geometry"]["outer_box_mm"])
        def frozen(product):
            raw = ("manifest-" + product).encode()
            digest = hashlib.sha256(raw).hexdigest().upper()
            reference = {"manifest":{"path":str(self.helper.root/(product+".json")),"bytes":len(raw),"sha256":digest},"product_id":product}
            return {"reference":reference,"snapshot":{"sha256":digest,"bytes_base64":base64.b64encode(raw).decode()}}
        self.recipe["field_source"] = {"kind":"comsol_native", "reference":frozen("background"),
            "collision_reference":frozen("fields"), "sampling":{"world":{"frame_id":"oatof_global",
            "origin_mm":[-400,-400,-100],"pitch_mm":[100,100,102],"dimensions":[9,9,11],"block_points":128},"windows":[]}}
        model_path = self.helper.root / "collision-model.json"
        model_path.write_text(json.dumps(self.model.document), encoding="utf-8")
        record = {"path":str(model_path),"bytes":model_path.stat().st_size,"sha256":"0"*64}
        self.artifacts = {
            "background":SimpleNamespace(reference=self.recipe["field_source"]["reference"]["reference"],metadata={"backend":"comsol","scope":"co_resident_stationary_workpoint","co_resident_workpoint":"background"},data_records={"prepared_manifest":record},data_path=lambda key:model_path),
            "on":SimpleNamespace(reference={"manifest":self.recipe["field_source"]["reference"]["reference"]["manifest"],"product_id":"on"},metadata={"backend":"comsol","scope":"co_resident_stationary_workpoint","co_resident_workpoint":"on"}),
            "model":SimpleNamespace(metadata={"backend":"comsol","scope":"assembly_electrostatic_unsolved","native_reopen_verified":True},data_records={"geometry_manifest":record},data_path=lambda key:model_path),
            "geometry":SimpleNamespace(reference={"manifest":record,"product_id":"geometry"},metadata={"backend":"comsol","scope":"geometry_only","native_reopen_verified":True}),
            "fields":SimpleNamespace(reference=self.recipe["field_source"]["collision_reference"]["reference"],metadata={"backend":"simion","field_status":"available","source_status":"not_requested","model_identity_sha256":self.model.document["model_identity_sha256"],"clock":self.model.document["drive"]["clock"]},data_path=lambda key:model_path),
        }
        self.solutions = {"background":{"study_tag":"std1","solution_tag":"sol1","dataset_tag":"dset1"},
                          "on":{"study_tag":"std2","solution_tag":"sol2","dataset_tag":"dset2"}}
        rows = {"background":[],"on":[]}
        for instance,groups in inputs["drive"]["groups"].items():
            for group,item in groups.items():
                for name in rows:
                    value = item["voltage_v"] if item["kind"] == "static" else item["off_voltage_v" if name == "background" else "on_voltage_v"]
                    rows[name].append({"instance_id":instance,"electrode_group_id":group,"voltage_v":value})
        self.requests = {name:validate_request(self.projection,{"group_voltages":value,**inputs["numerics"]["fields"],"study":{"kind":"stationary"}}) for name,value in rows.items()}

    def compile(self):
        def read(obj, key):
            if key == "projection": return copy.deepcopy(self.projection)
            if key == "request": return copy.deepcopy(self.requests[next(name for name in ("background","on") if self.artifacts[name] is obj)])
            raise AssertionError(key)
        def opened(reference, *, expected_kind):
            return self.artifacts[reference["product_id"]]
        def solution(obj, **kwargs):
            return self.solutions[next(name for name in ("background","on") if self.artifacts[name] is obj)]
        with patch("msplatform.applications.scalar_world_tracing.open_artifact",side_effect=opened), \
             patch("msplatform.applications.scalar_world_tracing._read",side_effect=read), \
             patch("msplatform.results.comsol_field_source.validate_field_solution_source",side_effect=solution):
            return compile_scalar_inputs(self.recipe)

    def test_explicit_authorities_and_full_world_grid(self):
        result = self.compile()
        self.assertEqual(result["grids"]["world"]["dimensions"], [9,9,11])
        self.assertNotEqual(result["solutions"]["off"]["solution_tag"], result["solutions"]["on"]["solution_tag"])
        self.assertEqual(result["instrument"].components_resolved, self.instrument.components_resolved)

    def test_rejects_missing_collision_and_uncovered_world_and_wrong_physics(self):
        before = copy.deepcopy(self.recipe)
        for mutation in (
            lambda r:r["field_source"].pop("collision_reference"),
            lambda r:r["field_source"]["sampling"]["world"]["origin_mm"].__setitem__(0,-399),
            lambda r:r["physics"].__setitem__("boundary_policy","native_zero_neumann"),
        ):
            self.recipe = copy.deepcopy(before)
            mutation(self.recipe)
            with self.assertRaises((ValueError,KeyError)):
                self.compile()
        self.recipe = before
        self.requests["on"]["group_voltages"][0]["voltage_v"] += 1
        with self.assertRaisesRegex(ValueError,"workpoint"):
            self.compile()

    def test_inert_owner_runs_existing_exports_and_keeps_field_cache_independent_of_species(self):
        from msplatform.applications.scalar_world_tracing import run_scalar_stages
        from msplatform.io.cartesian_scalar_grid import CARTESIAN_SCALAR_GRID_FORMAT
        from msplatform.adapters.comsol import assembly_field_export
        from msplatform.applications import simion_operations, split_scalar_fields
        admitted = self.compile()
        captured = []
        calls = []
        exported_objects = []
        def artifact(name, manifest=None):
            record = {"path":str(self.helper.root / (name + ".json")),"sha256":hashlib.sha256((manifest or name).encode()).hexdigest().upper(),"bytes":1}
            return SimpleNamespace(reference={"manifest":record,"product_id":name},metadata={})
        def exported(solution, *, grids, context, scalar_grid_format):
            self.assertEqual(scalar_grid_format, CARTESIAN_SCALAR_GRID_FORMAT)
            calls.append(("export", solution.reference["product_id"], copy.deepcopy(grids)))
            products = {name:artifact("samples_"+name, "export-"+solution.reference["product_id"]) for name in grids}
            for product in products.values():
                product.reference["manifest"] = copy.deepcopy(products["world"].reference["manifest"])
                product.product_schema_version = 2
                product.metadata = dict(scalar_grid_format=scalar_grid_format, scalar_grid_role="raw")
            exported_objects.extend(products.values())
            return products
        def derive(raw, *, context, classifier_factory, scalar_grid_format):
            from msplatform.assembly.scalar_interiors import InvalidNodeClassifier
            self.assertEqual(scalar_grid_format, CARTESIAN_SCALAR_GRID_FORMAT)
            self.assertIs(classifier_factory, InvalidNodeClassifier)
            calls.append(("support",raw.reference["product_id"]))
            result = artifact("support-"+raw.reference["manifest"]["sha256"][:8]+raw.reference["product_id"])
            result.product_schema_version = 2
            result.metadata = dict(scalar_grid_format=scalar_grid_format, scalar_grid_role="filled")
            return result
        def world(field, *, scalar_field_basis, context):
            calls.append(("world",field.reference,copy.deepcopy(scalar_field_basis)))
            result=artifact("world")
            result.metadata={"field_representation":"split_scalar_world_with_collision_geometry","field_source":"comsol_off_on_scalar_samples","collision_source_reference":field.reference}
            return result
        def trace(field, particles, **kwargs):
            calls.append(("trace",particles.rows,kwargs))
            return artifact("trajectory")
        def cache(name,key,kind,produce,reference=None):
            captured.append((name,key))
            return produce(), {"asset_id":name,"task_key":key,"reused":False}
        def run(species):
            from msplatform.particle_release import sample_release
            current=copy.deepcopy(self.recipe)
            current['resolved_release']['species_id']=species
            current['release']['species_id']=species
            particle=sample_release(current['resolved_release'])
            with patch("msplatform.applications.scalar_world_tracing.compile_scalar_inputs",return_value=admitted), \
                 patch("msplatform.applications.scalar_world_tracing.open_artifact",side_effect=lambda ref,**kw: next(x for x in (admitted["background"],admitted["on"],admitted["prepared"],admitted["geometry"],admitted["collision"],*exported_objects) if x.reference == ref)), \
                 patch.object(assembly_field_export,"export_world_scalar_grids",side_effect=exported), \
                 patch.object(assembly_field_export,"derive_world_scalar_support",side_effect=derive), \
                 patch.object(split_scalar_fields,"prepare_split_scalar_world",side_effect=world), \
                 patch.object(simion_operations,"trace_particles",side_effect=trace):
                return run_scalar_stages(current,self.instrument,particle,context=object(),stage_cache=cache,
                    invoke=lambda call:call(),implementation={"comsol":{"source":"c"},"simion":{"source":"s"}},epoch_record={"sha256":"0"*64})
        # Prepared mock below carries a real owner reference, as the production path does.
        self.artifacts["model"].reference={"manifest":{"path":str(self.helper.root / "model.json"),"bytes":1,"sha256":"A"*64},"product_id":"model"}
        run("species-a")
        first=dict(captured)
        captured.clear(); calls.clear()
        changed=copy.deepcopy(self.recipe)
        self.recipe["label"]="a different label"
        run("species-b")
        second=dict(captured)
        self.recipe=changed
        for name in ("scalar_export_off","scalar_export_on","scalar_support_off_world","scalar_support_on_world","scalar_world"):
            self.assertEqual(first[name],second[name])
        self.assertNotEqual(first["scalar_trace"],second["scalar_trace"])
        self.assertEqual([row[0] for row in calls],["export","support","export","support","world","trace"])
        self.assertEqual(calls[0][2]["world"]["solution_tag"],"sol1")
        self.assertEqual(calls[2][2]["world"]["solution_tag"],"sol2")
        self.assertEqual(calls[-1][2]["propagation"]["scope"],"continuous_assembly")
        self.assertEqual(calls[-1][2]["scalar_field_basis"],calls[-2][2])
        self.assertEqual(set(calls[-2][2]["samples"]),{"off","on"})
        self.assertEqual(calls[-2][2]["geometry_artifact"],admitted["geometry"].reference)
        calls.clear();captured.clear();exported_objects.clear()
        admitted['windows']=[{'name':'near','active_box_mm':{'min':[0,0,0],'max':[1,1,1]}},
                             {'name':'far','active_box_mm':{'min':[2,2,2],'max':[3,3,3]}}]
        admitted['grids']['near']=copy.deepcopy(admitted['grids']['world'])
        admitted['grids']['far']=copy.deepcopy(admitted['grids']['world'])
        run('species-a')
        world_selection=next(row[2] for row in calls if row[0]=='world')
        track_selection=next(row[2]['scalar_field_basis'] for row in calls if row[0]=='trace')
        self.assertEqual(track_selection,world_selection)
        self.assertEqual([row['name'] for row in track_selection['refinement_windows']],['near','far'])
        for row in track_selection['refinement_windows']:
            self.assertEqual(set(row['samples']),{'off','on'})

    def test_recorded_birth_is_reconstructed_before_scalar_owner(self):
        import tempfile
        from msplatform.particle_release import sample_release
        from msplatform.io.release_state_table import write_release_state_table
        from msplatform.particle_release.realization import realize_particle_release
        from msplatform.applications.scalar_world_tracing import run_scalar_stages

        admitted = self.compile()
        generated = self.recipe["resolved_release"]
        rows = sample_release(generated).to_dict()["realization"]["generator_rows"]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "recorded_birth.parquet"
            write_release_state_table(path, rows)
            payload = path.read_bytes()
            release = {"schema_version": 1, "role": "canonical_recorded_birth_request",
                "source_record": {"path": "birth.parquet", "bytes": len(payload), "sha256": hashlib.sha256(payload).hexdigest().upper()},
                "clock": generated["clock"], "instrument_origin_us": generated["instrument_origin_us"],
                "species_id": generated["species_id"], "species": generated["release_spec"]["species"],
                "source_component_id": generated["source_component_id"], "frame_id": generated["release_spec"]["frame_id"],
                "relative_weights": generated["relative_weights"], "particle_ids": [row["particle_id"] for row in rows]}
            self.recipe["resolved_release"] = release
            packet = realize_particle_release(release, resource_root=root)[0]
            def run(value):
                return run_scalar_stages(self.recipe, self.instrument, value, context=object(), resource_root=root,
                    stage_cache=lambda *args: (_ for _ in ()).throw(RuntimeError("ADMISSION_REACHED")),
                    invoke=lambda fn: fn(), implementation={"comsol": {}, "simion": {}}, epoch_record={"sha256": "0" * 64})
            with patch("msplatform.applications.scalar_world_tracing.compile_scalar_inputs", return_value=admitted):
                with self.assertRaisesRegex(RuntimeError, "ADMISSION_REACHED"):
                    run(packet)
                altered = copy.deepcopy(packet)
                altered["rows"][0]["particle_id"] += 1
                with self.assertRaisesRegex(ValueError, "births differ"):
                    run(altered)

    def test_birth_must_match_frozen_source_and_mass_scan_allocated_ids(self):
        from msplatform.applications.scalar_world_tracing import run_scalar_stages
        from msplatform.particle_release import sample_release
        from msplatform.particle_release.authoring import prepare_mass_scan
        admitted = self.compile()
        release = self.recipe["resolved_release"]
        original = sample_release(release)
        bad = copy.deepcopy(original.to_dict())
        bad["rows"][0]["position_x_mm"] += 1.
        fake = SimpleNamespace(rows=bad["rows"], to_dict=lambda:bad)
        with patch("msplatform.applications.scalar_world_tracing.compile_scalar_inputs", return_value=admitted):
            with self.assertRaisesRegex(ValueError, "births differ"):
                run_scalar_stages(self.recipe,self.instrument,fake,context=object(),
                    stage_cache=lambda *args: self.fail("no owner on invalid source"), invoke=lambda fn:fn(),
                    implementation={"comsol":{},"simion":{}},epoch_record={"sha256":"0"*64})
        release = copy.deepcopy(release)
        release.pop("particle_ids", None)
        second = copy.deepcopy(release)
        second["species_id"] = "second-species"
        scan = {"schema_version":1,"role":"canonical_mass_scan_request","species_requests":[release,second]}
        self.recipe["resolved_release"] = scan
        second_birth = prepare_mass_scan(scan)[1]
        with patch("msplatform.applications.scalar_world_tracing.compile_scalar_inputs", return_value=admitted):
            with self.assertRaisesRegex(RuntimeError,"ADMISSION_REACHED"):
                run_scalar_stages(self.recipe,self.instrument,second_birth,context=object(),
                    stage_cache=lambda *args: (_ for _ in ()).throw(RuntimeError("ADMISSION_REACHED")),
                    invoke=lambda fn:fn(),implementation={"comsol":{},"simion":{}},epoch_record={"sha256":"0"*64})
