"""Keep split frontend authority distinct from an explicitly driven downstream model."""

from contextlib import nullcontext
import copy
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.adapters.simion.assembly_fields import plan_fields_execution
from msplatform.adapters.simion.frontend import frontend_electrode_maps
from msplatform.adapters.simion.native_plans import plan_field_workbench, plan_solve_fields
from msplatform.adapters.simion.prepared_model import PHYSICS, model_geometry
from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model
from msplatform.adapters.simion.tracing_program import _bound_tracing_model
from msplatform.applications.prepared_model_admission import rebuild_split_tracing_model
from msplatform.applications import simion_operations
from msplatform.applications.assembly_fields import admit_split_field_facts
from msplatform.io.file_identity import canonical_json_sha256
from tests.contracts.test_simion_native_plans import NATIVE_PATH, SEED
from tests.contracts.test_simion_prepared_model import compiled_split_facts, model_inputs


class SplitFieldGeometryIdentityTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(__file__).resolve().parent / "_inert_geometry_identity"
        assembly, numerics, compiled, self.drive = model_inputs(self.root)
        self.components = assembly["components_resolved"]
        self.compiled = compiled
        self.drive["groups"]["tof"]["reflectron_midgrid"]["voltage_v"] = 5678.
        self.model = self.prepare(self.drive)
        domains = copy.deepcopy(numerics["frontend_domains"])
        for domain in domains.values():
            domain["refine_convergence_v"] = dict(carrier_off=.001, rf_reference=.002, pulse_delta=.003)
        self.numerics = dict(frontend_domains=domains, rf_reference_voltage_v=10000.)
        self.full_numerics = dict(self.numerics,
            downstream_convergence_v=dict(flight_tube=.001, reflectron=.001, detector=.001))
        self.facts = admit_split_field_facts(self.model, rf_reference_voltage_v=10000.)

    def prepare(self, drive):
        return compile_admitted_prepared_model(self.compiled, self.components, drive=drive, physics=PHYSICS,
            split_facts=compiled_split_facts(self.compiled))

    def test_public_solve_reaches_owner_with_real_driven_plan(self):
        raw = model_geometry(self.model)
        driven = model_geometry(self.model, downstream_drive=True)
        self.assertNotEqual(canonical_json_sha256(raw.frontend_geometry),
                            canonical_json_sha256(driven.frontend_geometry))
        self.assertEqual(self.facts.document["geometry_sha256"], canonical_json_sha256(raw.frontend_geometry))
        self.assertEqual(driven.frontend_geometry["downstream_build_contract"]["electrodes_v"]["midgrid"], 5678.)
        graph = plan_fields_execution(self.model, numerics=self.full_numerics, field_facts=self.facts)
        self.assertEqual(graph["field_plan"]["downstream_specs"], driven.downstream_specs)
        self.assertNotEqual(graph["field_plan"]["downstream_specs"], raw.downstream_specs)
        context = SimpleNamespace(tools={"simion": Path(sys.executable)})
        manifest = {"sentinel": "prepared-fixture"}
        reference = dict(manifest=manifest, product_id="model")
        source = SimpleNamespace(model=self.model, artifact=SimpleNamespace(reference=reference))
        stage = dict(limits={"transient_run_directory_bytes": 100000}, artifact_retention={"class": "inert"})
        sentinel = object()
        # Real public solve and scientific planner. Suppress only external I/O,
        # artifact reading, and the managed/native action.
        with patch("msplatform.applications.field_admission.load_field_model", return_value=source), \
             patch("msplatform.execution.stage_policy.read_stage_policy", return_value=(stage, {})), \
             patch.object(simion_operations, "_native_store_scope", return_value=nullcontext("inert-store")), \
             patch("msplatform.execution.owner.run_managed_stage", return_value={"manifest": manifest}) as owner, \
             patch.object(simion_operations.artifact_reader, "open_artifact", return_value=sentinel):
            self.assertIs(simion_operations.solve_fields(reference, numerics=self.full_numerics, context=context),
                          sentinel)
        owner.assert_called_once()
        self.assertEqual(owner.call_args.kwargs["expected_operation_ids"], tuple(graph["expected_operation_ids"]))
        self.assertEqual(owner.call_args.kwargs["source_references"], [{"manifest_record": manifest}])

    def test_workbench_and_tracing_qualify_the_same_model_without_mixing_views(self):
        raw = model_geometry(self.model)
        driven = model_geometry(self.model, downstream_drive=True)
        plan = plan_solve_fields(self.model, numerics=self.numerics, field_facts=self.facts)
        design = plan["field_design"]
        carriers = {role: dict(path=str(self.root / (role + ".pa")), bytes=123, sha256="A"*64)
                    for role in ("flight_tube", "reflectron", "accelerator", "detector")}
        responses = []
        for domain in design["domains"]:
            grid = dict(domain["dimensions"], **{f"d{a}_mm": domain["cell_mm_xyz"][a] for a in "xyz"})
            for point in design["working_points"]:
                if point["kind"] != "carrier_off":
                    responses.append(dict(domain=domain["domain_id"], kind=point["kind"],
                        path=str(self.root / (point["kind"] + ".pa")), grid=grid))
        workbench = plan_field_workbench(raw, field_design=design, field_facts=self.facts,
            components_resolved=self.components, carriers=carriers, response_fields=responses,
            run_directory=self.root, seed_record=SEED, native_path_resource=NATIVE_PATH)
        self.assertEqual([row["operation_id"] for row in workbench.operations], ["build_fields", "verify_fields"])
        geometry = driven.frontend_geometry
        upstream, _ = frontend_electrode_maps(geometry)
        traced = _bound_tracing_model(self.model, {name:self.components[name] for name in upstream},
            self.components[geometry["tof_instance_id"]], geometry, design, {"pulse": self.drive["pulse"]},
            split_facts=compiled_split_facts(self.compiled), field_facts=self.facts, rebuild_split_model=rebuild_split_tracing_model)
        self.assertEqual(traced, self.model.document)

        different = copy.deepcopy(self.drive)
        different["groups"]["tof"]["reflectron_midgrid"]["voltage_v"] += 1.
        other = self.prepare(different)
        self.assertEqual(model_geometry(other), raw)
        with self.assertRaisesRegex(ValueError, "facts differ"):
            plan_fields_execution(other, numerics=self.full_numerics, field_facts=self.facts)
        mismatched = copy.deepcopy(geometry)
        mismatched["downstream_build_contract"]["electrodes_v"]["midgrid"] += 1.
        with self.assertRaisesRegex(ValueError, "geometry differ"):
            _bound_tracing_model(self.model, {name:self.components[name] for name in upstream},
                self.components[geometry["tof_instance_id"]], mismatched, design, {"pulse": self.drive["pulse"]},
                split_facts=compiled_split_facts(self.compiled), field_facts=self.facts, rebuild_split_model=rebuild_split_tracing_model)
