"""Explicit matched-source admission using real derivation and named finite resolution."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.components.rf_multipole.phase_matched_source import (
    derive_phase_matched_source,
    read_phase_matched_source,
)
from msplatform.inputs import rf_runtime
from msplatform.io.manifest_records import file_record
from msplatform.applications.rf_resource_budget import validate_pilot_budget

REPO = Path(__file__).resolve().parents[4]
PROJECT = REPO / "src/msplatform/components/rf_multipole"
SOURCE = PROJECT / "config/sources/rf_multipole_family_mother_sample_v1_100.csv"
REFERENCE = PROJECT / "config/sources/rf_multipole_family_mother_sample_v1_1000.csv"


class MatchedSourceProfileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="matched-source-test-", dir=PROJECT / "config/sources")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.base = rf_runtime.resolve_runtime_profile(
            REPO, "rf_multipole_ion_optics", "quadrupole_no_acceleration_full_length"
        )
        self.frequency = self.base["design_profile_resolution"]["resolved_design"]["drive"]["frequency_Hz"]

    def derive(self, energy=None):
        source, proof = self.root / "derived.csv", self.root / "proof.json"
        derive_phase_matched_source(
            SOURCE,
            source,
            proof,
            baseline_frequency_hz=self.frequency * 0.9,
            candidate_frequency_hz=self.frequency,
            n1000_reference_path=REFERENCE,
            target_kinetic_energy_ev=energy,
        )
        return source, proof

    def read(self, source, proof, **kwargs):
        return read_phase_matched_source(
            file_record(source),
            file_record(proof),
            file_record(SOURCE),
            n1000_reference_record=file_record(REFERENCE),
            **kwargs,
        )

    def test_existing_source_proof_is_read_only_for_phase_and_energy(self):
        for energy in (None, 5.0):
            with self.subTest(energy=energy):
                source, proof = self.derive(energy)
                original = {p: p.read_bytes() for p in (SOURCE, REFERENCE, source, proof)}
                admitted = self.read(source, proof, expected_frequency_hz=self.frequency)
                self.assertEqual(admitted["particle_count"], 100)
                self.assertEqual(admitted.get("kinetic_energy_scaling", {}).get("target_kinetic_energy_eV"), energy)
                self.assertEqual({p: p.read_bytes() for p in original}, original)
                source.unlink()
                proof.unlink()

    def test_hash_phase_clock_energy_and_prefix_forgery_refuse(self):
        source, proof = self.derive(5.0)
        original_source, original_proof = source.read_bytes(), proof.read_bytes()
        for mutation in ("source_clock", "source_energy", "proof_phase", "proof_energy"):
            source.write_bytes(original_source)
            proof.write_bytes(original_proof)
            document = json.loads(original_proof)
            if mutation.startswith("source"):
                rows = source.read_text().splitlines()
                values = rows[1].split(",")
                values[1 if mutation == "source_clock" else 6] = "42"
                rows[1] = ",".join(values)
                source.write_text("\n".join(rows) + "\n")
                document["derived_source_sha256"] = file_record(source)["sha256"]
            elif mutation == "proof_phase":
                document["rf_phase_invariance"]["maximum_circular_phase_error_cycles"] = 0.0
            else:
                document["kinetic_energy_scaling"]["maximum_absolute_energy_error_eV"] = 999.0
            proof.write_text(json.dumps(document))
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                self.read(source, proof)
        source.write_bytes(original_source)
        proof.write_bytes(original_proof)
        with self.assertRaisesRegex(ValueError, "frequency differs"):
            self.read(source, proof, expected_frequency_hz=self.frequency * 2)
        with self.assertRaisesRegex(ValueError, "N=1000 reference"):
            read_phase_matched_source(file_record(source), file_record(proof), file_record(SOURCE))
        changed_reference = self.root / "reference.csv"
        changed_reference.write_bytes(REFERENCE.read_bytes() + b"\n")
        with self.assertRaises((ValueError, AssertionError)):
            read_phase_matched_source(
                file_record(source),
                file_record(proof),
                file_record(SOURCE),
                n1000_reference_record=file_record(changed_reference),
            )

    def test_named_profile_keeps_new_source_identity_and_independent_run_budget(self):
        source, proof = self.derive(5.0)
        original_load = rf_runtime._load
        source_registry = original_load(PROJECT / "config/particle_source_profiles.json")
        runtime_registry = original_load(PROJECT / "config/runtime_profiles.json")
        source_id = "software_matched_source_fixture"
        runtime_id = "software_matched_runtime_fixture"
        source_registry["profiles"][source_id] = dict(
            path=source.relative_to(REPO).as_posix(),
            sha256=file_record(source)["sha256"],
            matched_source=dict(
                proof=file_record(proof), baseline_source=file_record(SOURCE), n1000_reference=file_record(REFERENCE)
            ),
        )
        row = copy.deepcopy(runtime_registry["profiles"]["quadrupole_no_acceleration_full_length"])
        row["particle_source_profile_id"] = source_id
        budget = copy.deepcopy(self.base["engineering_budget"]["inline_contract"])
        budget["pilot_authorization"]["authorized"] = True
        budget["pilot_authorization"]["scope"].update(
            runtime_profile_id=runtime_id,
            particle_source_profile_id=source_id,
            allowed_solvers=["simion"],
            authorized_run_id="20261204_120000__test__simion__matched-source",
        )
        budget_path = self.root / "budget.json"
        budget_path.write_text(json.dumps(budget))
        row["engineering_budget_path"] = budget_path.relative_to(PROJECT).as_posix()
        runtime_registry["profiles"][runtime_id] = row

        def load(path):
            if Path(path) == PROJECT / "config/particle_source_profiles.json":
                return copy.deepcopy(source_registry)
            if Path(path) == PROJECT / "config/runtime_profiles.json":
                return copy.deepcopy(runtime_registry)
            return original_load(path)

        with patch.object(rf_runtime, "_load", side_effect=load):
            resolved = rf_runtime.resolve_runtime_profile(REPO, "rf_multipole_ion_optics", runtime_id)
        self.assertNotIn("campaign", resolved)
        self.assertEqual(resolved["particle_source"]["profile_id"], source_id)
        self.assertEqual(resolved["particle_source"]["matched_source"]["source"], file_record(source))
        self.assertEqual(resolved["particle_source"]["matched_source"]["target_kinetic_energy_eV"], 5.0)
        options = dict(
            repo_root=REPO,
            budget_path=budget_path,
            project_id="rf_multipole_ion_optics",
            solver="simion",
            runtime_profile_id=runtime_id,
            design_profile_id=resolved["design_profile_id"],
            particle_source_path=source,
            retention_class="compact",
            run_id="20261204_120000__test__simion__matched-source",
            resolved_runtime=resolved,
        )
        self.assertEqual(validate_pilot_budget(**options)["authorized_run_id"], options["run_id"])
        for changes in (dict(run_id="20261204_120001__test__simion__wrong"), dict(solver="comsol")):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                validate_pilot_budget(**dict(options, **changes))
        forged = copy.deepcopy(resolved)
        forged["particle_source"]["profile_id"] = "family_mother_sample_v1_n100"
        with self.assertRaisesRegex(ValueError, "authorized scope"):
            validate_pilot_budget(**dict(options, resolved_runtime=forged))

    def test_explicit_n1000_reference_relations_and_n5000_prefix(self):
        from msplatform.components.rf_multipole.phase_matched_source import COLUMNS
        import csv
        root = PROJECT / 'config/sources'
        reference = root / 'rf_multipole_paper1_prospective_mother_sample_v1_1000.csv'
        large = root / 'rf_multipole_paper1_prospective_mother_sample_v1_5000.csv'
        derived,proof = self.root/'large.csv',self.root/'large.json'
        derive_phase_matched_source(large,derived,proof,baseline_frequency_hz=self.frequency*.9,candidate_frequency_hz=self.frequency)
        with self.assertRaisesRegex(ValueError,'N=1000 reference'):
            read_phase_matched_source(file_record(derived),file_record(proof),file_record(large))
        metadata=read_phase_matched_source(file_record(derived),file_record(proof),file_record(large),
            n1000_reference_record=file_record(reference),reference_relationship='prefix')
        self.assertEqual(metadata['reference_verification']['authority_particle_count'],5000)
        with self.assertRaisesRegex(ValueError,'prefix'):
            read_phase_matched_source(file_record(derived),file_record(proof),file_record(large),
                n1000_reference_record=file_record(REFERENCE),reference_relationship='prefix')
        changed=self.root/'different-source.csv'
        with reference.open(encoding='utf-8-sig',newline='') as handle:rows=list(csv.DictReader(handle))
        rows[0]['z_mm']=str(float(rows[0]['z_mm'])+.1)
        with changed.open('w',encoding='utf-8',newline='') as handle:
            writer=csv.DictWriter(handle,fieldnames=COLUMNS,lineterminator='\n');writer.writeheader();writer.writerows(rows)
        for baseline in (reference,changed):
            output=self.root/(baseline.stem+'-matched.csv');receipt=output.with_suffix('.json')
            derive_phase_matched_source(baseline,output,receipt,baseline_frequency_hz=self.frequency*.9,candidate_frequency_hz=self.frequency)
            args=(file_record(output),file_record(receipt),file_record(baseline))
            common=dict(n1000_reference_record=file_record(reference))
            self.assertEqual(read_phase_matched_source(*args,**common,reference_relationship='same_particle_ids')['reference_verification']['reference_particle_count'],1000)
            if baseline==reference:
                self.assertEqual(read_phase_matched_source(*args,**common,reference_relationship='same_source')['reference_verification']['relationship'],'same_source')
            else:
                with self.assertRaisesRegex(ValueError,'same-source reference'):
                    read_phase_matched_source(*args,**common,reference_relationship='same_source')
            with self.assertRaisesRegex(ValueError,'explicit eligible'):
                read_phase_matched_source(*args,**common)
