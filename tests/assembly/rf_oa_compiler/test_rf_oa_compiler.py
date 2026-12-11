"""Pure public RF-OA joint geometry tests against versioned provider examples."""

from msplatform.applications.capability_planning import compile_admitted_simion_geometry

import copy
import json
import unittest
from pathlib import Path

base = Path(__file__).resolve().parents[3]
from msplatform.assembly.factory import assemble
from msplatform.components.catalog import resolve_component
from msplatform.components.rf_multipole.electrode_topology import build_electrode_topology
from msplatform.components.orthogonal_accelerator.geometry_members import iter_geometry_members
from msplatform.capabilities import capabilities


def check_variant(variant):
    example = json.loads((base / "src/msplatform/examples/rf_split_oatof_native_small_v1.json").read_text(encoding="utf-8"))
    exoa = json.loads((base / "src/msplatform/examples/oa_two_three_geometric_v1.json").read_text(encoding="utf-8"))
    rf = resolve_component(example["component_requests"]["multipole"])
    oa = resolve_component(exoa["component_requests"][variant])
    recipe = copy.deepcopy(example["composition"])
    recipe["containments"] = []
    recipe["instances"] = recipe["instances"][:2]
    r, o = recipe["instances"]
    r["transform"]["translation_mm"] = [-rf.assembly_interface["ports"]["mechanical_exit"]["center_mm"][2], 0, 0]
    o.update(instance_id="oa", component_id="orthogonal_accelerator")
    o["transform"]["from_frame_id"] = oa.assembly_interface["local_frame_id"]
    rot = [[1, 0, 0], [0, 1, 0], [0, 0, 1]] if variant == "three" else [[0, 1, 0], [-1, 0, 0], [0, 0, 1]]
    o["transform"]["rotation"] = rot
    center = oa.assembly_interface["ports"]["side_entry"]["center_mm"]
    o["transform"]["translation_mm"] = [-sum(rot[i][j] * center[j] for j in range(3)) for i in range(3)]
    recipe["connections"] = [
        dict(
            connection_id="rf_oa",
            upstream=dict(instance_id="multipole", port_id="mechanical_exit"),
            downstream=dict(instance_id="oa", port_id="side_entry"),
            gap_mm=0.0,
            coupling_mode="monolithic_joint_solve",
        )
    ]
    ass = assemble(recipe, {"multipole": rf, "oa": oa})
    rfg = [x["electrode_group_id"] for x in build_electrode_topology(rf.resolved_design)]
    oag = list(dict.fromkeys(x["electrode_group_id"] for x in iter_geometry_members(oa.resolved_design)))
    num = dict(
        parent_domain=dict(
            cell_mm_xyz=dict(x=0.1, y=0.1, z=0.1),
            pa_bounds_mm=dict(x_min=-110, x_max=110, y_min=-60, y_max=60, z_min=-100, z_max=100),
        ),
        boundary="grounded_pa_faces",
        representation="fractional_legacy_within",
        electrode_group_native_ids={
            "multipole": {x: i + 1 for i, x in enumerate(rfg)},
            "oa": {x: i + 101 for i, x in enumerate(oag)},
        },
    )
    result = compile_admitted_simion_geometry(ass, numerics=num)
    samples = result.frontend_geometry["raw_physical_samples"]["parent"]
    members = iter_geometry_members(oa.resolved_design)
    assert {m["member_id"] for m in members} <= {s["label"] for s in samples if s.get("metal") is not False}
    from msplatform.adapters.simion.oa_compiler import render_accelerator_body

    body = render_accelerator_body(
        oa.resolved_design,
        oa.assembly_interface["variant_id"],
        num["electrode_group_native_ids"]["oa"],
        dict(x=0.1, y=0.1, z=0.1),
    )
    assert "\n".join(body) in result.frontend_gems["parent"]
    from msplatform.adapters.simion.rf_geometry import render_physical_gem

    rf_body = render_physical_gem(
        rf.resolved_design,
        dict(x=0.1, y=0.1, z=0.1),
        electrode_group_native_ids=num["electrode_group_native_ids"]["multipole"],
    )
    assert rf_body.rstrip() in result.frontend_gems["parent"]
    print(variant, len(result.frontend_gems["parent"]), len(samples))
    query = dict(schema_version=1, operation="compile_geometry", arguments=dict(assembly=ass, numerics=num))
    from unittest.mock import patch
    from msplatform.adapters.simion import rf_oa_compiler
    with patch.object(rf_oa_compiler, "Assembly", new=object(), create=True):
        assert capabilities(query)["contract_status"] == "accepted"
    from dataclasses import asdict
    from msplatform.io.file_identity import canonical_json_sha256

    expected = {
        "three": "7C6C24333A04C5A1F240113CE07986871BEB7649A81CAC79849C7C6B39192B22",
        "two": "0A49E90D45A4839ADCAB95C55E8D101FF934E19D3249A653CED24F8A1DF5A278",
    }
    assert canonical_json_sha256(asdict(result)) == expected[variant]
    from msplatform.components.catalog import _from_provider

    payload = json.loads(
        json.dumps(dict(plan=ass.composition_plan, resolved=ass.components_resolved, source=ass.components_source))
    )
    restored = {
        name: _from_provider(
            "rf_multipole" if name == "multipole" else "orthogonal_accelerator",
            payload["resolved"][name],
            payload["plan"]["components"][name],
            source_design=payload["source"][name],
        )
        for name in payload["source"]
    }
    roundtrip = compile_admitted_simion_geometry(assemble(recipe, restored), numerics=num)
    assert roundtrip.frontend_gems == result.frontend_gems
    bad = copy.deepcopy(num)
    bad["parent_domain"]["pa_bounds_mm"]["x_min"] = -5
    try:
        compile_admitted_simion_geometry(ass, numerics=bad)
    except ValueError:
        pass
    else:
        raise AssertionError("domain clipping accepted")
    bad = copy.deepcopy(num)
    bad["electrode_group_native_ids"]["oa"][oag[0]] = 1
    try:
        compile_admitted_simion_geometry(ass, numerics=bad)
    except ValueError:
        pass
    else:
        raise AssertionError("duplicate native ID accepted")
    forged = copy.deepcopy(ass)
    if variant == "two":
        forged._components["oa"]._resolved_design["side_entry"]["physical_cutout_box_mm"][0] += 0.1
    else:
        forged._components["oa"]._resolved_design["geometry"]["numerical_port_width_mm"] += 0.1
    with patch("msplatform.adapters.simion.rf_oa_compiler.compile_rf_oa_geometry") as render:
        rejected = capabilities(dict(query, arguments=dict(assembly=forged, numerics=num)))
        assert rejected["contract_status"] == "rejected"
        render.assert_not_called()
    disconnected_recipe = copy.deepcopy(recipe)
    disconnected_recipe["connections"] = []
    disconnected = assemble(disconnected_recipe, {"multipole": rf, "oa": oa})
    with patch("msplatform.adapters.simion.rf_oa_compiler.compile_rf_oa_geometry") as render:
        rejected = capabilities(dict(query, arguments=dict(assembly=disconnected, numerics=num)))
        assert rejected["contract_status"] == "rejected"
        render.assert_not_called()
    renum = copy.deepcopy(num)
    renum["electrode_group_native_ids"]["oa"] = {x: 201 + i for i, x in enumerate(reversed(oag))}
    changed = compile_admitted_simion_geometry(ass, numerics=renum)
    assert changed.frontend_geometry["electrode_bindings"]["oa"] == renum["electrode_group_native_ids"]["oa"]
    return result


class RfOaCompilerTests(unittest.TestCase):
    def test_admitted_rf_witness_preserves_closed_caps_and_shell(self):
        from unittest.mock import patch
        from msplatform.components.rf_multipole.geometry_members import contains_point
        from tests.components.rf_multipole_ion_optics.domain.test_simion_geometry import resolved_design, shell

        design = resolved_design(shell())
        rod = design["geometry_mm"]["rod_array"]["rods"][0]
        body = design["geometry_mm"]["enclosure_layout"]["bodies"][0]
        rod_cap = [rod["center_x_mm"], rod["center_y_mm"], rod["z_max_mm"]]
        shell_cap = [body["outer_radius_mm"], 0., body["z_max_mm"]]
        for ellipse in (False, True):
            with self.subTest(ellipse=ellipse):
                if ellipse:
                    radius = rod.pop("radius_mm")
                    rod.update(semi_major_axis_mm=radius, semi_minor_axis_mm=radius/2,
                               major_axis_angle_rad=0.25)
                topology = build_electrode_topology(design)
                points = (rod_cap, shell_cap, [*rod_cap[:2], rod_cap[2] + 1.],
                          [shell_cap[0] + 1., *shell_cap[1:]])
                expected = [contains_point(design, pt) for pt in points]
                self.assertEqual(expected, [True, True, False, False])
                with patch('msplatform.components.rf_multipole.geometry_members.build_electrode_topology',
                           side_effect=AssertionError('admitted witness re-derived topology')):
                    self.assertEqual([contains_point(design, pt, admitted_topology=topology)
                                      for pt in points], expected)

    def test_three_zone_full_geometry_public_and_guards(self):
        check_variant("three")

    def test_two_zone_full_geometry_public_and_guards(self):
        check_variant("two")


class RfOaOwnerPlanTests(unittest.TestCase):
    def test_public_build_uses_actual_one_parent_owner(self):
        import tempfile
        from types import SimpleNamespace
        from unittest.mock import patch
        from msplatform.applications import simion_operations as operations
        from msplatform.adapters.simion.geometry_plan import plan_geometry_build
        from msplatform.adapters.simion.resources import STRUCTURAL_SEEDS
        from msplatform.storage import ArtifactStore

        compiled = check_variant("three")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            size, sha = STRUCTURAL_SEEDS[1]
            seed = dict(path=str(root / "seed.iob"), bytes=size, sha256=sha)
            plan = plan_geometry_build(
                compiled,
                run_directory=root,
                seed_record=seed,
                native_path_resource=root / "inputs/native_sources/native_run_path.lua",
            )
            self.assertEqual(
                [o["operation_id"] for o in plan.operations], ["geometry_parent", "build_geometry", "verify_geometry"]
            )
            self.assertIn("RF_OA_GEOMETRY_IOB=PASS", plan.operations[1]["success_marker"])
            self.assertIn("rf_oa_geometry_iob_build", plan.materializations[str(root / "inputs/geometry_iob.lua")])
            self.assertTrue(any(path.endswith("parent_surface.parquet") for path in plan.declared_outputs))
            context = SimpleNamespace(tools={"simion": Path(__file__).resolve()}, execution_root=root)
            store = ArtifactStore(root / "store")
            stage = dict(limits={"transient_run_directory_bytes": 1}, artifact_retention={})
            with (
                patch("msplatform.execution.stage_policy.read_stage_policy", return_value=(stage, {})),
                patch("msplatform.execution.owner.run_managed_stage", return_value={"manifest": {}}) as owner,
                patch("msplatform.results.artifacts.open_artifact", return_value="OPENED"),
            ):
                self.assertEqual(
                    operations.build_geometry(compiled, context=context, artifact_store=store), "OPENED"
                )
            request = owner.call_args.kwargs
            self.assertIs(request["artifact_store"], store)
            self.assertEqual(
                request["expected_operation_ids"], ("geometry_parent", "build_geometry", "verify_geometry")
            )
            self.assertEqual(Path(request["action"].keywords["seed_record"]["path"]).name, "1_instance_seed.iob")
            self.assertEqual(
                request["payload"]["compiled_geometry"]["frontend_geometry"]["role"], "simion_rf_oa_geometry"
            )

    def test_actual_owner_materializes_plan_with_inert_process(self):
        import tempfile
        from types import SimpleNamespace
        from msplatform.adapters.simion.geometry_execution import execute_geometry
        from msplatform.adapters.simion.geometry_plan import plan_geometry_build
        from msplatform.adapters.simion.resources import structural_seed_path
        from msplatform.io.simion_surface_samples import read_surface_samples
        from msplatform.io.manifest_records import file_record, verify_record

        compiled = check_variant("two")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve() / "run"
            root.mkdir()
            private = root.with_name("native-work")
            private.mkdir()
            seed = file_record(structural_seed_path(1), "required_evidence")
            plan = plan_geometry_build(
                compiled,
                run_directory=root,
                seed_record=seed,
                native_path_resource=root / "inputs/native_sources/native_run_path.lua",
            )

            class Session:
                run_dir = artifact_run_dir = root
                input_dir, log_dir = root / "inputs", root / "logs"
                context = SimpleNamespace(tools={"simion": Path(__file__).resolve()})
                expected_operation_ids = tuple(row["operation_id"] for row in plan.operations)
                calls = []
                writers_stopped = True  # the inert operation returns only after its files close

                def native_work_directory(self):
                    return private

                def canonical_path(self, path):
                    return Path(path).resolve()

                def declare_file(self, path, role):
                    pass

                def add_input(self, name, record):
                    verify_record(name, record)

                def run_process(self, operation_id, **options):
                    self.calls.append(operation_id)
                    operation = plan.operations[len(self.calls) - 1]
                    self.log_dir.mkdir(parents=True, exist_ok=True)
                    (self.log_dir / f"operation_{len(self.calls):04d}.stdout.log").write_text(
                        operation["success_marker"]
                    )
                    outputs = [Path(path) for path in operation["outputs"]]
                    surfaces = [path for path in outputs if path.name.endswith("_surface.parquet")]
                    testcase.assertIs(options["run_in_native_work"], bool(surfaces))
                    for path in outputs:
                        if path in surfaces:
                            (private / path.with_suffix(".csv").name).write_text(
                                "0,0,0,0.5,nil,nil\n", encoding="ascii"
                            )
                        else:
                            path.write_bytes(b"INERT TEST OUTPUT")


            testcase = self
            session = Session()
            result = execute_geometry(session, compiled=compiled, seed_record=seed, limits={})
            self.assertEqual(session.calls, list(session.expected_operation_ids))
            surfaces = [Path(path) for path in plan.declared_outputs if str(path).endswith("_surface.parquet")]
            self.assertTrue(surfaces)
            for path in surfaces:
                self.assertEqual(read_surface_samples(path), [(0, 0, 0, 0.5, None, None)])
            self.assertEqual(list(root.rglob("*_surface.csv")), [])
            from msplatform.adapters.simion.geometry_execution import native_resource_path

            for name in (
                "gem2pa_geometry.lua",
                "build_frontend_geometry.lua",
                "build_geometry_iob.lua",
                "iob_core.lua",
            ):
                self.assertEqual(
                    (root / "inputs/native_sources" / name).read_bytes(), native_resource_path(name).read_bytes()
                )
            product = result["manifest_extra_fields"]["products"]["geometry"]
            self.assertEqual(product["metadata"]["field_status"], "not_solved")
            self.assertEqual(product["metadata"]["source_status"], "not_requested")
            self.assertEqual(product["metadata"]["sampled_particles"], 0)
            self.assertEqual(set(product["metadata"]["native_assets"]), {"parent"})
            for record in product["data"].values():
                verify_record("inert geometry product", record)
