"""Named finite RF authors use one applied-value compiler and exact numerical files."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.inputs import rf_runtime
from msplatform.components.rf_multipole.design_request_files import compile_applied_design_values
from msplatform.io.manifest_records import file_record

REPO = Path(__file__).resolve().parents[4]
PROJECT = REPO / "src/msplatform/components/rf_multipole"


class NamedAppliedRFInputsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="named-author-test-", dir=PROJECT / "config/sources")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.original_load = rf_runtime._load
        self.registry = self.original_load(PROJECT / "config/runtime_profiles.json")
        self.base = rf_runtime.resolve_runtime_profile(
            REPO, "rf_multipole_ion_optics", "quadrupole_no_acceleration_full_length"
        )

    def resolve(self, row):
        registry = copy.deepcopy(self.registry)
        registry["profiles"]["software_explicit_author"] = row

        def load(path):
            if Path(path) == PROJECT / "config/runtime_profiles.json":
                return copy.deepcopy(registry)
            return self.original_load(path)

        with patch.object(rf_runtime, "_load", side_effect=load):
            return rf_runtime.resolve_runtime_profile(REPO, "rf_multipole_ion_optics", "software_explicit_author")

    def applied_row(self):
        row = copy.deepcopy(self.registry["profiles"]["quadrupole_no_acceleration_full_length"])
        frequency = self.base["design_profile_resolution"]["resolved_design"]["drive"]["frequency_Hz"] * 1.1
        row["design_variable_values"] = {"rf_frequency": frequency}
        row["design_variable_limits"] = [
            dict(variable_id="rf_frequency", unit="Hz", minimum=frequency, maximum=frequency)
        ]
        return row

    def test_named_applied_request_roundtrips_identity_and_existing_bounds(self):
        row = self.applied_row()
        result = self.resolve(row)
        design = result["design_profile_resolution"]
        self.assertNotIn("campaign", result)
        self.assertEqual(
            design["resolved_design"]["drive"]["frequency_Hz"], row["design_variable_values"]["rf_frequency"]
        )
        self.assertEqual(design["resolved_design"]["request"]["sha256"], design["applied_design_request_sha256"])
        self.assertEqual(
            design["applied_design_variables"]["applied_values"]["rf_frequency"]["value"],
            row["design_variable_values"]["rf_frequency"],
        )
        self.assertFalse(result["engineering_budget"]["inline_contract"]["pilot_authorization"]["authorized"])
        with patch.object(
            rf_runtime, "compile_applied_design_values", wraps=compile_applied_design_values
        ) as compile_once:
            self.resolve(row)
        self.assertEqual(compile_once.call_count, 1)

    def test_partial_unknown_bad_unit_boolean_and_widened_limits_refuse(self):
        row = self.applied_row()
        variants = []
        for field in ("design_variable_values", "design_variable_limits"):
            changed = copy.deepcopy(row)
            del changed[field]
            variants.append(changed)
        changed = copy.deepcopy(row)
        changed["design_variable_limits"][0]["unit"] = "mm"
        variants.append(changed)
        changed = copy.deepcopy(row)
        changed["design_variable_values"]["rf_frequency"] = True
        variants.append(changed)
        changed = copy.deepcopy(row)
        changed["design_variable_values"] = {"unknown": 1}
        variants.append(changed)
        changed = copy.deepcopy(row)
        changed["design_variable_limits"][0]["maximum"] = 1e99
        variants.append(changed)
        for number, changed in enumerate(variants):
            with self.subTest(case=number), self.assertRaises(ValueError):
                self.resolve(changed)

    def test_component_refuses_stale_base_and_unconstrained_selected_variable(self):
        design = rf_runtime.resolve_design_profile(
            REPO, "rf_multipole_ion_optics", "quadrupole_no_acceleration_full_length"
        )
        base = self.root / "base.json"
        base.write_bytes(design["paths"]["design_request"].read_bytes())
        envelope = self.root / "envelope.json"
        envelope.write_bytes(design["paths"]["optimization_envelope"].read_bytes())
        row = self.applied_row()
        options = dict(
            expected_identity=design["profile"]["identity"],
            base_request_path=base,
            design_variables_path=design["paths"]["design_variables"],
            optimization_envelope_path=envelope,
            values=row["design_variable_values"],
            variable_limits=row["design_variable_limits"],
            source_root=REPO,
        )
        request = rf_runtime._typed_base_request(design)
        base.write_bytes(base.read_bytes() + b"\n")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            compile_applied_design_values(request, **options)
        base.write_bytes(design["paths"]["design_request"].read_bytes())
        data = json.loads(envelope.read_text())
        data["constraints"][0]["request_json_pointers"].remove("/drive/frequency_Hz")
        envelope.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "outside the optimization envelope"):
            compile_applied_design_values(request, **options)

    def test_five_retained_scientific_patterns_have_exact_numerics_without_old_selector(self):
        designs = (
            "quadrupole_no_acceleration_full_length",
            "quadrupole_segmented_rod_axial_acceleration",
            "hexapole_segmented_rod_axial_acceleration",
            "octupole_no_acceleration_full_length",
            "octupole_segmented_rod_axial_acceleration",
        )
        expected = dict(
            cell_mm_xyz=dict(x=0.15, y=0.15, z=0.2),
            trajectory_quality=10,
            trajectory=dict(rf_steps_per_period=160, maximum_global_time_us=80.0),
        )
        numerics_registry = self.original_load(PROJECT / "config/simion_solver_numerics.json")
        profile_id = "software_exact_r015_z020_t160"
        numerics_registry["profiles"][profile_id] = copy.deepcopy(expected)
        path = self.root / "simion_numerics.json"
        path.write_text(json.dumps(numerics_registry))
        record = file_record(path)
        for design in designs:
            with self.subTest(design=design):
                row = copy.deepcopy(self.registry["profiles"][design])
                row.update(simion_solver_numerics_profile_id=profile_id, simion_solver_numerics_record=record)
                result = self.resolve(row)
                self.assertEqual(result["solver_numerics"]["simion"]["values"], expected)
                self.assertEqual(result["solver_numerics"]["simion"]["definition_record"], record)
                self.assertEqual(result["solver_numerics_registry_paths"]["simion"], str(path))
                self.assertNotIn("campaign", result)
                self.assertFalse(result["engineering_budget"]["inline_contract"]["pilot_authorization"]["authorized"])

    def test_exact_numerics_file_key_and_hash_never_fall_back(self):
        registry = self.original_load(PROJECT / "config/simion_solver_numerics.json")
        path = self.root / "numerics.json"
        path.write_text(json.dumps(registry))
        row = copy.deepcopy(self.registry["profiles"]["quadrupole_no_acceleration_full_length"])
        record = file_record(path)
        row["simion_solver_numerics_record"] = record
        self.resolve(row)
        wrong_key = copy.deepcopy(row)
        wrong_key["simion_solver_numerics_profile_id"] = "not_present"
        with self.assertRaisesRegex(ValueError, "unknown simion"):
            self.resolve(wrong_key)
        path.write_text(json.dumps(dict(registry, project_id="wrong")))
        with self.assertRaises((ValueError, AssertionError)):
            self.resolve(row)
        row["simion_solver_numerics_record"] = file_record(path)
        with self.assertRaisesRegex(ValueError, "identity differs"):
            self.resolve(row)

    def test_named_case_selection_preserves_the_three_existing_scientific_arms(self):
        for case in ('primary_only','primary_and_zero_axial_control','primary_and_rf_off_energy_control'):
            with self.subTest(case=case):
                row=copy.deepcopy(self.registry['profiles']['quadrupole_no_acceleration_full_length']);row['case_set']=case
                self.assertEqual(self.resolve(row)['case_set'],case)
        row=copy.deepcopy(self.registry['profiles']['quadrupole_no_acceleration_full_length'])
        self.assertNotIn('case_set',self.resolve(row))
        row['case_set']='unknown'
        with self.assertRaisesRegex(ValueError,'case_set'):self.resolve(row)
