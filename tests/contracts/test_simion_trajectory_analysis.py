"""Manifest-bound software data fixtures; no native trajectory evidence claimed."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.contracts.particle_mother import ParticleMother
from msplatform.compute.api import calculate
from msplatform.compute.trajectory_analysis import TrajectoryAnalysisRequest
from msplatform.contracts.clock import ClockIdentity
from msplatform.results.artifacts import open_artifact
from msplatform.io.manifest_records import file_record
from msplatform.io.component_particle_state_table import FORMAT, write_component_particle_states
from msplatform.execution.terminal_publication import publish_terminal_state


class PublishedTrajectoryAnalysisTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        example = Path(__file__).resolve().parents[2] / "src/msplatform/examples"
        self.contract = json.loads((example / "instrument_clock_authority_v1.json").read_text())
        self.contract["clock_epoch_id"] = "epoch"
        (self.root / "instrument_epoch_v1.json").write_bytes((example / "instrument_epoch_v1.json").read_bytes())
        self.clock = ClockIdentity("epoch", self.contract["authority"]["sha256"])
        self.write("clock_authority.json", self.contract)
        self.clock_records = dict(clock_authority=file_record(self.root / "clock_authority.json"),
                                  instrument_epoch=file_record(self.root / "instrument_epoch_v1.json"))
        # Exact pre-retirement synthetic state witness, never native flight evidence.
        evidence = json.loads((Path(__file__).parent / 'test_support/historical_snapshot_source.json').read_text())
        records = {row['particle_id']: row for row in evidence['mother_records']}
        self.mother = ParticleMother(records, evidence['mother_fates'])
        self.states = evidence['states']
        self.provenance = dict(schema_version=2, role='single_reflection_canonical_source_provenance',
            state_kind='time_snapshot', consumed_plane_events=[], particle_count=len(self.states),
            execution_particle_ids=[row['particle_id'] for row in self.states],
            mother_particle_ids=list(records), mother_records=evidence['mother_records'],
            mother_fates=evidence['mother_fates'], clock_epoch_id=self.clock.clock_epoch_id,
            clock_authority_sha256=self.clock.authority_sha256, clock_records=self.clock_records,
            target_frame_id='source', state_time_semantics='per_particle_arrival_instrument_time_without_original_birth_reset')
        self.collection = dict(schema_version=2, role="simion_tracing_collection", native_complete=True,
            native_calls=3, clock_epoch_id="epoch", model_identity_sha256="B" * 64,
            census={"terminal_taxonomy": {"classification_is_mutually_exclusive_and_exhaustive": True,
                "particle_outcomes": [dict(particle_id=pid, category="detector_crossing") for pid in (7, 99, 123)]}},
            canonical_events=[dict(particle_id=pid, event="detector_crossing", instrument_time_us=t)
                              for pid, t in zip((7, 99, 123), (21., 22., 24.))])
        self.selection = dict(schema_version=1, particle_ids=[7, 99, 123],
            observation=dict(kind="canonical_event", event="detector_crossing"),
            unexecuted_fate_label_field="terminal_reason")
        self.method = dict(schema_version=1, kind="time_peak", settings=None,
            time_reference=dict(clock_epoch_id="epoch", authority_sha256=self.clock.authority_sha256,
                                instrument_time_us=20.))

    def write(self, name, value):
        (self.root / name).write_text(json.dumps(value), encoding="utf-8")

    def opened(self, *, product_version=1, old_json=False, extra_data=None, extra_metadata=None):
        self.write("source_provenance.json", self.provenance)
        state_path = self.root / ("canonical_source_states_" + str(len(list(self.root.glob("published_*")))) + ".parquet")
        if old_json:
            state_path = state_path.with_suffix(".json")
            self.write(state_path.name, self.states)
        else:
            write_component_particle_states(state_path, self.states)
        self.collection["source_provenance_record"] = file_record(self.root / "source_provenance.json")
        self.write("collection.json", self.collection)
        data = dict(collection=file_record(self.root / "collection.json"),
            source_provenance=file_record(self.root / "source_provenance.json"),
            canonical_source_states=file_record(state_path), **self.clock_records, **(extra_data or {}))
        manifest = dict(schema_version=2, role="simulation_run_manifest", status="failed",
            inputs={}, outputs=list(data.values()), products={"trajectory": dict(schema_version=product_version,
                kind="trajectory_result", status="complete", metadata=dict(**{"backend" if product_version == 1 else "particle_tracer": "simion"}, clock={"clock_epoch_id": "epoch",
                "authority_sha256": self.clock.authority_sha256}, model_identity_sha256="B" * 64, canonical_source_states_format=None if old_json else FORMAT, **(extra_metadata or {})), data=data)})
        run = self.root / ("published_" + str(len(list(self.root.glob("published_*")))))
        run.mkdir()
        publish_terminal_state(run, {"status": "failed"}, manifest)
        return open_artifact(dict(manifest=file_record(run / "run_manifest.json"), product_id="trajectory"),
                             expected_kind="trajectory_result")

    def _rf_native_collection(self, *, shared=True):
        from msplatform.adapters.simion.rf_tracing_collection import read_rf_tracing_facts

        source = {row["particle_id"]: row for row in self.states}
        ids = list(source)
        rows = []
        events = [("source_release", ids)]
        if shared:
            events.append(("shared", ids[::-1]))
        events.append(("terminal", ids[::-1]))
        for event, order in events:
            for pid in order:
                row = source[pid]
                rows.append(dict(event=event, reason="unknown" if event == "terminal" else "none",
                    particle_id=pid, ion=ids.index(pid)+1, instance=1,
                    instrument_time_us=row["instrument_time_us"] if event == "source_release" else 60. if event == "shared" else 70.,
                    x_mm=row["position_x_mm"] if event == "source_release" else -0.0,
                    y_mm=row["position_y_mm"] if event == "source_release" else 1e-300, z_mm=row["position_z_mm"],
                    vx_mm_per_us=row["velocity_x_m_s"]/1000., vy_mm_per_us=row["velocity_y_m_s"]/1000.,
                    vz_mm_per_us=row["velocity_z_m_s"]/1000., mass_amu=row["mass_amu"], charge_state=row["charge_state"]))
        log = self.root / "rf_native_stdout.log"
        log.write_text("RF_DYNAMICS_V1: " + json.dumps(dict(grouped=1,repulsion="none",relativity=0,segment_global=1))
            + "\n" + "\n".join("RF_NATIVE_STATE_V1: " + json.dumps(row) for row in rows)
            + f"\nstatus,Fly completed. {len(ids)} splats\n", encoding="utf-8")
        facts = read_rf_tracing_facts([log], source_rows=source,
            source_provenance={"mother_records": self.provenance["mother_records"]},
            flight={"tracing_kind": "independent_rf", "observation_times_us": [60.]},
            batches=[dict(source_row_range=[1,len(ids)],expected_particle_ids=ids,build_metadata=dict(
                source_clock=dict(original_birth_times_us=[row["particle_birth_time_us"] for row in source.values()],
                                  absolute_deadlines_us=[70.]*len(ids))))])
        return dict(self.collection, native_dynamics=facts["dynamics"], canonical_events=facts["events"],
                    native_shared_states=facts["shared"],
                    native_terminals=[facts["terminals"][pid] for pid in ids], native_pulse_states=[]), ids

    def test_rf_native_facts_use_actual_stdout_event_order_and_original_terminal_order(self):
        from msplatform.results.simion_trajectory import (
            RF_NATIVE_FACTS_FORMAT, RF_NATIVE_FACTS_ROLE, load_simion_trajectory, write_rf_collection_facts,
        )

        collection, ids = self._rf_native_collection()
        path = self.root / "scientific-facts-with-no-conventional-basename.parquet"
        self.collection, member = write_rf_collection_facts(path, collection, ids)
        self.assertNotIn("canonical_events", self.collection)
        self.assertNotIn("native_terminals", self.collection)
        source = self.opened(product_version=2,extra_data={RF_NATIVE_FACTS_ROLE:member},
            extra_metadata={"rf_native_facts_format":RF_NATIVE_FACTS_FORMAT})
        result = load_simion_trajectory(source)["collection"]
        for role in ("canonical_events","native_shared_states","native_terminals","native_pulse_states"):
            self.assertEqual(result[role],collection[role])
        self.assertEqual([r["particle_id"] for r in result["native_shared_states"]],ids[::-1])
        self.assertEqual([r["particle_id"] for r in result["native_terminals"]],ids)
        self.assertEqual(result["native_terminals"][0]["x_mm"].hex(),"-0x0.0p+0")
        self.assertEqual(result["native_terminals"][0]["y_mm"].hex(),float("1e-300").hex())

    def test_inline_rf_fact_arrays_are_not_an_active_collection_format(self):
        from msplatform.results.simion_trajectory import load_simion_trajectory

        self.collection, _ = self._rf_native_collection()
        with self.assertRaisesRegex(ValueError, "current RF native facts format marker differs"):
            load_simion_trajectory(self.opened(product_version=2))

    def test_rf_native_facts_require_alias_parity_and_cohort_before_publication(self):
        from msplatform.results.simion_trajectory import write_rf_collection_facts
        collection, ids = self._rf_native_collection(shared=False)
        path = self.root / "typed.parquet"
        for bad, message in (
                (dict(collection,native_terminals=collection["native_terminals"][::-1]),"aliases differ"),
                (dict(collection,canonical_events=collection["canonical_events"]+[collection["canonical_events"][0]]),"duplicate"),
                ({k:v for k,v in collection.items() if k != "native_shared_states"},"explicit"),
                (dict(collection,native_terminals=[dict(collection["native_terminals"][0],x_mm=0.0),
                    *collection["native_terminals"][1:]]),"aliases differ")):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError,message):
                write_rf_collection_facts(path,bad,ids)
            self.assertFalse(path.exists())
        self.assertFalse(collection["native_shared_states"])
        self.assertIsNotNone(write_rf_collection_facts(path,collection,ids))

    def test_rf_native_facts_refuse_missing_mismatched_and_changed_member(self):
        from msplatform.results.simion_trajectory import (
            RF_NATIVE_FACTS_FORMAT, RF_NATIVE_FACTS_ROLE, load_simion_trajectory, write_rf_collection_facts,
        )
        collection, ids = self._rf_native_collection()
        metadata = {"rf_native_facts_format":RF_NATIVE_FACTS_FORMAT}
        path = self.root / "rf_native_facts.parquet"
        self.collection, _ = write_rf_collection_facts(path,collection,ids)
        # Its path exists, but an absent product marker cannot authorize a sibling.
        source = self.opened(product_version=2,extra_metadata=metadata)
        with self.assertRaisesRegex(ValueError,"no declared data member"):
            load_simion_trajectory(source)
        source = self.opened(product_version=2,extra_data={RF_NATIVE_FACTS_ROLE:file_record(path)})
        with self.assertRaisesRegex(ValueError,"format marker differs"):
            load_simion_trajectory(source)
        good = copy.deepcopy(self.collection)
        self.collection[RF_NATIVE_FACTS_ROLE]["sha256"] = "D"*64
        source = self.opened(product_version=2,extra_data={RF_NATIVE_FACTS_ROLE:file_record(path)},extra_metadata=metadata)
        with self.assertRaisesRegex(ValueError,"identity differs"):
            load_simion_trajectory(source)
        self.collection = good
        source = self.opened(product_version=2,extra_data={RF_NATIVE_FACTS_ROLE:file_record(path)},extra_metadata=metadata)
        data = bytearray(path.read_bytes())
        data[-8] ^= 1
        path.write_bytes(data)
        with self.assertRaisesRegex(AssertionError,"SHA-256 changed"):
            load_simion_trajectory(source)
        path.unlink()
        with self.assertRaisesRegex(AssertionError,"is missing"):
            load_simion_trajectory(source)

    def test_real_request_cold_admission_is_shared_and_execution_options_are_rejected(self):
        import importlib.util
        from msplatform.results import simion_trajectory
        self.assertIsNone(importlib.util.find_spec('msplatform.backends'))
        source = self.opened()
        original = simion_trajectory._read
        with patch.object(simion_trajectory, '_read', wraps=original) as reads:
            result = calculate(TrajectoryAnalysisRequest(source, self.selection, self.method))
        self.assertEqual(result['status'], 'analysis_completed')
        self.assertEqual([call.args[1] for call in reads.call_args_list],
                         ['collection', 'source_provenance'])
        with self.assertRaises(TypeError):
            calculate(TrajectoryAnalysisRequest(source, self.selection, self.method), run_id='not-analysis-science')

    def test_old_json_source_is_not_a_current_table(self):
        from msplatform.results.simion_trajectory import load_simion_trajectory
        source = self.opened(product_version=2, old_json=True)
        with self.assertRaisesRegex(ValueError, "require the typed component table"):
            load_simion_trajectory(source)

    def test_neutral_source_provenance_keeps_exact_legacy_branches_and_fails_closed(self):
        from msplatform.contracts.particle_source_provenance import execution_particle_ids
        self.assertEqual(execution_particle_ids(dict(schema_version=1, role='single_reflection_source_provenance',
            source_kind='recorded_pre_pulse_state', continued_particle_ids=[99, 7]), 500), [99, 7])
        for kind in ('recorded_birth', 'release_spec'):
            self.assertEqual(execution_particle_ids(dict(schema_version=1, role='single_reflection_source_provenance',
                source_kind=kind), 3), [1, 2, 3])
        for invalid in ({}, dict(schema_version=1, role='wrong', source_kind='recorded_birth'),
                        dict(schema_version=1, role='single_reflection_source_provenance', source_kind='unknown')):
            with self.assertRaises(ValueError):
                execution_particle_ids(invalid, 3)
        changed = copy.deepcopy(self.provenance)
        changed['clock_records']['instrument_epoch']['bytes'] = 0
        with self.assertRaisesRegex(ValueError, 'clock record'):
            execution_particle_ids(changed, len(self.states))

    def test_current_v2_product_analysis_preserves_declared_role_and_issued_bytes(self):
        source = self.opened(product_version=2)
        before = source.manifest_location.read_bytes()
        result = calculate(TrajectoryAnalysisRequest(source, selection=self.selection, method=self.method))
        self.assertEqual(source.product_schema_version, 2)
        self.assertEqual(source.metadata["particle_tracer"], "simion")
        self.assertNotIn("backend", source.metadata)
        self.assertEqual(result["status"], "analysis_completed")
        self.assertEqual(source.manifest_location.read_bytes(), before)

    def test_snapshot_history_does_not_authorize_a_new_native_source(self):
        from msplatform.particle_release.source_rows import project_source_states
        for state_kind in ('time_snapshot', 'plane_crossing'):
            with self.subTest(state_kind=state_kind), self.assertRaisesRegex(ValueError, 'original source_birth'):
                project_source_states(self.states, mother=self.mother, clock=self.clock,
                                      state_kind=state_kind, clock_records=self.clock_records)

    def test_real_manifest_bound_data_no_tools_writes_or_producer_status_rewrite(self):
        source = self.opened()
        before = {path.name: path.read_bytes() for path in self.root.iterdir() if path.is_file()}
        with patch("subprocess.Popen", side_effect=AssertionError("tool")), \
             patch.object(Path, "write_text", side_effect=AssertionError("write")), \
             patch.object(Path, "mkdir", side_effect=AssertionError("mkdir")):
            result = calculate(TrajectoryAnalysisRequest(source, selection=self.selection, method=self.method))
        self.assertEqual(result["status"], "analysis_completed")
        self.assertAlmostEqual(result["peak_metrics"]["mean_tof_us"], 7 / 3)
        self.assertEqual(result["producer"]["status"], "failed")
        self.assertEqual(result["census"]["counts"], {"detector_crossing": 3, "unknown": 1})
        self.assertEqual(result["original_mother"]["mother_fates"], list(self.mother.fates))
        self.assertEqual(before, {path.name: path.read_bytes() for path in self.root.iterdir() if path.is_file()})
        self.assertEqual(result["scientific_qualification"], "not_granted")

    def test_public_analyze_opens_exact_product_and_remains_read_only_without_tools(self):
        import importlib.util
        source = self.opened()
        before = copy.deepcopy((self.selection, self.method))
        with patch("subprocess.Popen", side_effect=AssertionError("analysis started a tool")), \
             patch.object(Path, "write_text", side_effect=AssertionError("analysis wrote a file")), \
             patch.object(Path, "mkdir", side_effect=AssertionError("analysis created workspace")):
            direct = calculate(TrajectoryAnalysisRequest(source, selection=self.selection, method=self.method))
            reopened = calculate(TrajectoryAnalysisRequest(source.reference, selection=self.selection, method=self.method))
        self.assertEqual(direct, reopened)
        self.assertIsNone(importlib.util.find_spec("msplatform.api"))
        self.assertEqual(direct["status"], "analysis_completed")
        self.assertEqual(direct["producer"]["status"], "failed")
        self.assertEqual(direct["selected_particle_ids"], [7, 99, 123])
        self.assertEqual((self.selection, self.method), before)

    def test_opaque_fate_without_declared_field_is_insufficient_not_loss(self):
        self.selection["unexecuted_fate_label_field"] = None
        result = calculate(TrajectoryAnalysisRequest(self.opened(), selection=self.selection, method=self.method))
        self.assertEqual(result["status"], "insufficient_classification")
        self.assertEqual(result["unresolved_classification_particle_ids"], [201])
        self.assertIsNone(result["peak_metrics"])

    def test_zero_handoff_no_fly_complete_claim_and_original_fates(self):
        self.states = []
        self.provenance.update(particle_count=0, execution_particle_ids=[], target_frame_id=None)
        self.collection.update(native_complete=None, native_calls=0, execution_status="not_requested_zero_handoff",
                               canonical_events=[])
        self.selection["particle_ids"] = []
        result = calculate(TrajectoryAnalysisRequest(self.opened(), selection=self.selection, method=self.method))
        self.assertEqual(result["status"], "insufficient_observations")
        self.assertEqual(result["census"]["counts"], {"unknown": 4})

    def test_plane_occurrence_brackets_and_incomplete_are_retained(self):
        self.collection["plane_observations"] = dict(status="incomplete", incomplete=[{"reason": "declared_record_cap"}],
            unlocalized_boundary_returns=[], rows=[dict(particle_id=pid, instrument_time_us=t,
                observation_id="exit", direction="outward", occurrence=1, step_start_instrument_time_us=t-1,
                step_end_instrument_time_us=t+1) for pid, t in zip((7, 99, 123), (21., 22., 24.))])
        self.selection["observation"] = dict(kind="plane_observation", observation_id="exit", direction="outward", occurrence=2)
        result = calculate(TrajectoryAnalysisRequest(self.opened(), selection=self.selection, method=self.method))
        self.assertEqual(result["status"], "insufficient_observations")
        self.assertEqual(result["selection_evidence"], self.collection["plane_observations"])
        self.assertEqual(result["missing_observation_particle_ids"], [7, 99, 123])

    def test_bad_mother_clock_and_unknown_versions_fail_closed(self):
        for case in ("mother", "clock", "version", "old_collection", "duplicated_mother"):
            with self.subTest(case=case):
                collection = copy.deepcopy(self.collection)
                selection = copy.deepcopy(self.selection)
                method = copy.deepcopy(self.method)
                provenance = copy.deepcopy(self.provenance)
                if case == "mother": self.provenance["mother_records"].pop()
                elif case == "clock": method["time_reference"]["authority_sha256"] = "C" * 64
                elif case == "old_collection": self.collection["schema_version"] = 1
                elif case == "duplicated_mother": self.collection["original_mother"] = self.provenance["mother_records"]
                else: selection["schema_version"] = 2
                try:
                    with self.assertRaises(ValueError):
                        calculate(TrajectoryAnalysisRequest(self.opened(), selection=selection, method=method))
                finally:
                    self.collection = collection
                    self.provenance = provenance

    def test_resealed_collection_cannot_point_to_another_source_provenance(self):
        source = self.opened()
        self.collection["source_provenance_record"] = dict(source.data_records["source_provenance"], sha256="F" * 64)
        self.write("collection.json", self.collection)
        data = dict(source.data_records, collection=file_record(self.root / "collection.json"))
        manifest = json.loads(Path(source.reference["manifest"]["path"]).read_text())
        manifest["outputs"] = list(data.values())
        manifest["products"]["trajectory"]["data"] = data
        run = self.root / "rebound"
        run.mkdir()
        publish_terminal_state(run, {"status": "failed"}, manifest)
        reference = dict(manifest=file_record(run / "run_manifest.json"), product_id="trajectory")
        with self.assertRaisesRegex(ValueError, "source provenance content identity differs"):
            calculate(TrajectoryAnalysisRequest(reference, selection=self.selection, method=self.method))

    def test_opened_member_tampering_is_reverified_not_silently_reanalysed(self):
        source = self.opened()
        self.write("collection.json", {"tampered": True})
        with self.assertRaises((ValueError, AssertionError)):
            calculate(TrajectoryAnalysisRequest(source, selection=self.selection, method=self.method))
