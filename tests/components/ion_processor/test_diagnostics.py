"""Synthetic census/interpolation and headless rendering, not physical evidence."""
from __future__ import annotations
from msplatform.components.ion_processor.observation_contracts import validate_diagnostics_config

import copy
import csv
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from matplotlib import pyplot as plt

from msplatform.contracts.particle_state import write_component_particle_state_csv
from msplatform.contracts.particle_physics import kinetic_energy_ev, mass_to_charge_th

from msplatform.applications import ip_diagnostics as diagnostics_owner
from msplatform.applications.ip_diagnostics import export_diagnostics, prepare_data
from msplatform.components.ion_processor.diagnostic_geometry import project_geometry, bounding_projection, display_bounds
from msplatform.analysis.ip_diagnostics import (
    build_figures as _build_figures, census, state_at,
    pulse_timing_context,
    cooling_statistics,
)
from msplatform.components.ion_processor.coordinates import to_project_position, to_project_vector


def build_figures(data, snapshots, evolution, **kwargs):
    return _build_figures(data, snapshots, evolution, projection=bounding_projection(data["config"]),
                          bounds=display_bounds(data), **kwargs)


class DiagnosticsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="ion_processor_diagnostics_")
        self.addCleanup(self.temp.cleanup)
        self.run = Path(self.temp.name)
        for sub in ("inputs", "simion", "results"):
            (self.run/sub).mkdir()
        c = {"particle_state_format": "ip_event_parquet_v1", "source_profile": "exploration", "source": {"species": {"mass_amu":524}, "particle_count": 3},
             "baseline": {"electric":{"rf_frequency_hz":3700000,"rf_quench_delay_cycles":.5},"clock":{"epoch_us":0,"frame_id":"test_local"},"schedule":{"capture_end_us":1,"transfer_end_us":2,"extraction_start_us":3,"terminal_us":4}},
             "native_projection":{"electrodes":[{"electrode_id":1,"name":"test_electrode","solids":[{"shape":"box","min_mm":[0,-1,-1],"max_mm":[4,-.8,1]}],"cutouts":[]}]}}
        contract={"schema_version":1,"role":"ion_processor_diagnostics","max_ordinary_bracket_us":1.05,"max_extraction_bracket_us":.025,"evolution_interval_us":.5,"png_dpi":180,
                  "snapshots":[{"label":"capture","anchor":"capture_end_us","offset_us":0},{"label":"transfer","anchor":"transfer_end_us","offset_us":0},{"label":"pre_extraction","anchor":"extraction_start_us","offset_us":0}],"stage_labels":["capture","transfer","pre_extraction"]}
        for name,value in (("resolved_model",c),("diagnostics",contract)):
            (self.run/f"inputs/{name}.json").write_text(json.dumps(value),encoding="utf-8")
        columns=["particle_id","t_us","x_mm","y_mm","z_mm","vx_mm_us","vy_mm_us","vz_mm_us"]
        def state(p,t):
            return dict(zip(columns,[p,t,t,0,0,1,0,0]))
        events=[]
        for p,birth,end,reason in ((1,0,4,"acceptance_surface"),(2,0,1.5,"electrode"),(3,.5,4,"timeout")):
            events.extend([{**state(p,birth),"event":"source","reason":"none"},{**state(p,end),"event":"terminal","reason":reason}])
        samples=[state(1,1),state(1,2),state(2,1),state(3,1)]
        self.write_canonical_events(events)
        self.write_csv(self.run/"simion/samples.csv",samples,columns)

    def sample_record(self):
        from msplatform.io.manifest_records import file_record
        return file_record(self.run / "simion/samples.csv", "required_evidence")

    def test_population_samples_require_exact_binding_even_with_a_legacy_neighbor(self):
        from msplatform.applications.ip_diagnostics import _population_samples
        from msplatform.io.ip_sample_table import FORMAT, NAME, publish_samples
        from msplatform.io.manifest_records import file_record

        historical = self.sample_record()
        with self.assertRaisesRegex(ValueError, "require a selected typed or explicit historical"):
            prepare_data(self.run)
        _, original = _population_samples(self.run, historical_sample_record=historical)
        recorded_rows = list(original)
        self.assertEqual([row["particle_id"] for row in recorded_rows], [1, 1, 2, 3])
        target = self.run / "results" / NAME
        publish_samples(target, recorded_rows)
        current = dict(file_record(target, "required_evidence"), format=FORMAT)
        _, typed = _population_samples(self.run, sample_record=current)
        self.assertEqual(list(typed), recorded_rows)
        with self.assertRaisesRegex(ValueError, "authority must be unique"):
            _population_samples(self.run, sample_record=current, historical_sample_record=historical)
        copied = self.run / "results" / "other.parquet"
        copied.write_bytes(target.read_bytes())
        with self.assertRaisesRegex(ValueError, "canonical result"):
            _population_samples(self.run, sample_record=dict(current, path=str(copied)))
        wrong = self.run / "simion" / "other.csv"
        wrong.write_bytes(Path(historical["path"]).read_bytes())
        with self.assertRaisesRegex(ValueError, "not the selected recording"):
            _population_samples(self.run, historical_sample_record=file_record(wrong))
        with Path(historical["path"]).open("ab") as file:
            file.write(b"\n")
        _, tampered = _population_samples(self.run, historical_sample_record=historical)
        with self.assertRaisesRegex((AssertionError, ValueError), "SHA-256|byte count|size|bytes"):
            list(tampered)
        target.write_bytes(b"tampered")
        with self.assertRaisesRegex((AssertionError, ValueError), "SHA-256|byte count|size|bytes"):
            _population_samples(self.run, sample_record=current)

    def write_csv(self, path,rows,columns):
        with path.open("w",encoding="utf-8",newline="") as stream:
            writer=csv.DictWriter(stream,fieldnames=columns);writer.writeheader();writer.writerows(rows)

    def read_canonical_events(self, config=None):
        from msplatform.results.ip_particle_state import project_event_rows, read_particle_state

        if config is None:
            config = json.loads((self.run / "inputs/resolved_model.json").read_text(encoding="utf-8"))
        return list(project_event_rows(
            read_particle_state(self.run / "results/particle_state.parquet", config=config), config))

    def write_canonical_events(self, events):
        """Publish the current canonical table for these explicit synthetic events."""
        from msplatform.contracts.particle_events import PARTICLE_STATE_COLUMNS
        from msplatform.results.ip_particle_state import write_particle_state
        config = json.loads((self.run / "inputs/resolved_model.json").read_text(encoding="utf-8"))
        positions = ("z_mm", "x_mm", "y_mm") if "coordinate_transform" in config else ("x_mm", "z_mm", "y_mm")
        velocities = ("vz_mm_us", "vx_mm_us", "vy_mm_us") if "coordinate_transform" in config else (
            "vx_mm_us", "vz_mm_us", "vy_mm_us")
        canonical = []
        for raw in events:
            row = dict.fromkeys(PARTICLE_STATE_COLUMNS, 0.)
            row.update(particle_id=int(raw["particle_id"]), event=raw["event"],
                       status="alive" if raw["event"] == "source" else "unknown",
                       terminal_reason=raw["reason"], time_us=float(raw["t_us"]))
            row.update(zip(PARTICLE_STATE_COLUMNS[7:10], (float(raw[k]) for k in positions)))
            row.update(zip(PARTICLE_STATE_COLUMNS[10:13], (float(raw[k]) * 1000 for k in velocities)))
            canonical.append(row)
        write_particle_state(self.run, canonical, config)


    def test_current_discrete_events_read_only_canonical_product(self):
        before = prepare_data(self.run, historical_sample_record=self.sample_record())
        stale = self.run / "simion/events.csv"
        self.assertFalse(stale.exists())
        stale.write_text("stale native events must not be read\n", encoding="utf-8")
        after = prepare_data(self.run, historical_sample_record=self.sample_record())
        for name in ("sources", "terminals", "tracks", "exit_efficiencies"):
            self.assertEqual(after[name], before[name])

    def test_historical_and_current_discrete_events_have_identical_read_semantics(self):
        from msplatform.results.ip_particle_state import read_particle_state
        from msplatform.contracts.particle_events import PARTICLE_STATE_COLUMNS
        current = prepare_data(self.run, historical_sample_record=self.sample_record())
        path = self.run / "results/particle_state.parquet"
        config_path = self.run / "inputs/resolved_model.json"
        config = json.loads(config_path.read_text())
        rows = read_particle_state(path, config=config)
        self.write_csv(self.run / "results/particle_state.csv", rows, PARTICLE_STATE_COLUMNS)
        path.unlink()
        config.pop("particle_state_format")
        config_path.write_text(json.dumps(config))
        historical = prepare_data(self.run, historical_sample_record=self.sample_record())
        for name in ("sources", "terminals", "tracks", "exit_efficiencies"):
            self.assertEqual(historical[name], current[name])

    def test_missing_or_corrupt_current_events_never_read_raw_fallback(self):
        path = self.run / "results/particle_state.parquet"
        sample = self.sample_record()
        original = path.read_bytes()
        expected = prepare_data(self.run, historical_sample_record=sample)
        path.unlink()
        with self.assertRaisesRegex(ValueError, "missing declared"):
            prepare_data(self.run, historical_sample_record=sample)
        with tempfile.TemporaryDirectory() as directory:
            canonical = Path(directory) / "particle_state.parquet"
            canonical.write_bytes(original)
            before = {p: p.read_bytes() for p in self.run.rglob("*") if p.is_file()}
            actual = prepare_data(self.run, canonical_state=canonical, historical_sample_record=sample)
            for name in ("sources", "terminals", "tracks", "exit_efficiencies"):
                self.assertEqual(actual[name], expected[name])
            self.assertEqual({p: p.read_bytes() for p in self.run.rglob("*") if p.is_file()}, before)
        path.write_bytes(b"corrupt")
        with self.assertRaises(Exception):
            prepare_data(self.run, historical_sample_record=sample)
        path.write_bytes(original)

    def test_interpolation_limits_and_loss_not_alive(self) -> None:
        from msplatform.analysis import particle_census
        from msplatform.analysis import ip_diagnostics as diagnostics

        for name in ("partition_cohort", "subset_efficiency", "lifetime_position"):
            self.assertIs(getattr(diagnostics, name), getattr(particle_census, name))
            self.assertEqual(getattr(diagnostics, name).__module__, "msplatform.analysis.particle_census")
        data=prepare_data(self.run, historical_sample_record=self.sample_record())
        middle=state_at(data,1,.5)
        self.assertEqual(middle["status"],"alive")
        self.assertEqual(middle["x_mm"],.5)
        self.assertEqual(middle["bracket_gap_us"],1)
        self.assertEqual(state_at(data,1,3)["status"],"unknown")
        self.assertEqual(state_at(data,2,2)["status"],"lost")
        self.assertEqual(state_at(data,2,2)["x_mm"],1.5)
        self.assertEqual(state_at(data,2,2)["electrode_id"],"unknown")
        self.assertEqual(state_at(data,3,0)["status"],"notborn")
        self.assertEqual(state_at(data,1,4)["status"],"extracted")

    def inject(self, weights):
        path = self.run/"inputs/resolved_model.json"
        config = json.loads(path.read_text())
        config["injected_source"] = dict(mother_particle_count=4)
        path.write_text(json.dumps(config))
        rows = []
        for pid, arrival in ((3, .5), (2, 0.), (1, 0.)):
            rows.append(dict(particle_id=pid, parent_particle_id=None, generation=0,
                species_id="fixture_524", particle_weight=weights[pid],
                source_component_id="upstream", target_component_id="ip", state_event="mechanical_exit",
                frame_id="test_local", clock_epoch_id="fixture_epoch", instrument_time_us=arrival,
                lineage_age_us=arrival, particle_age_us=arrival, last_component_elapsed_time_us=arrival,
                lineage_birth_time_us=0., particle_birth_time_us=0., mass_to_charge_Th=mass_to_charge_th(524, 1),
                mass_amu=524., charge_state=1, position_x_mm=arrival, position_y_mm=0., position_z_mm=0.,
                velocity_x_m_s=1000., velocity_y_m_s=0., velocity_z_m_s=0.,
                kinetic_energy_eV=kinetic_energy_ev(524, 1000, 0, 0), phase_reference_id=None, phase_rad=None))
        write_component_particle_state_csv(self.run/"inputs/injected_states.csv", rows)
        (self.run/"inputs/upstream_mother_census.json").write_text(json.dumps(dict(mother_particle_ids=[1, 2, 3, 99])))
        return rows

    def test_injected_initial_state_means_admission_not_a_new_birth(self) -> None:
        from msplatform.contracts import particle_state
        from msplatform.applications import ip_diagnostics as diagnostics

        self.assertIs(diagnostics.load_component_particle_state_csv, particle_state.load_component_particle_state_csv)
        self.assertEqual(diagnostics.load_component_particle_state_csv.__module__, "msplatform.contracts.particle_state")
        self.inject({1: 1., 2: 1., 3: 1.})
        frozen_csv = (self.run/"inputs/injected_states.csv").read_bytes()
        data = prepare_data(self.run, historical_sample_record=self.sample_record())
        self.assertEqual((self.run/"inputs/injected_states.csv").read_bytes(), frozen_csv)
        self.assertEqual(state_at(data, 3, 0)["status"], "not_admitted")
        self.assertEqual(state_at(data, 3, 0)["reason"], "not_yet_entered_IP")
        count, _ = census(data, 0)
        self.assertEqual(count["not_admitted"], 1)
        self.assertNotIn("notborn", count)
        snapshots = []
        evolution = []
        for label, time in data["snapshots"]:
            count, states = census(data, time)
            evolution.append(count)
            snapshots.extend(dict(snapshot=label, **state) for state in states)
        cooling = cooling_statistics(data, snapshots)
        self.assertIn("same_ids_at_admission", cooling["stages"]["transfer"])
        figures = build_figures(data, snapshots, evolution)
        try:
            energy = figures["cooling_stage_energy"]
            self.assertIn("IP admission", energy.axes[0].get_title())
            labels = [line.get_label() for axis in energy.axes for line in axis.lines]
            self.assertIn("same IDs at IP admission", labels)
            self.assertNotIn("same IDs at birth", labels)
        finally:
            for figure in figures.values():
                plt.close(figure)

    def test_relative_census_and_explicit_conditional_vs_full_chain_efficiency(self):
        self.inject({1: .125, 2: 3.5, 3: 8.})
        events = self.read_canonical_events()
        terminal = next(row for row in events if row["particle_id"] == 1 and row["event"] == "terminal")
        events.insert(events.index(terminal), dict(terminal, event="extraction_exit"))
        self.write_canonical_events(events)
        data = prepare_data(self.run, historical_sample_record=self.sample_record())
        counts, _ = census(data, 3.)
        self.assertEqual(counts["source_weight_sum"], 11.625)
        self.assertEqual(counts["unknown_weight_sum"], 8.125)
        self.assertEqual(counts["lost_weight_sum"], 3.5)
        conditional = data["exit_efficiencies"]["ip_admitted"]
        self.assertEqual(conditional["denominator_particle_ids"], [1, 2, 3])
        self.assertEqual(conditional["count_fraction"], 1/3)
        self.assertEqual(conditional["relative_weight_fraction"], 1/93)
        full = data["exit_efficiencies"]["full_chain"]
        self.assertEqual(full["denominator_particle_ids"], [1, 2, 3, 99])
        self.assertEqual(full["count_fraction"], .25)
        self.assertIsNone(full["relative_weight_fraction"])
        self.assertEqual(full["relative_weight_reason"], "complete_upstream_mother_weights_not_recorded")

    def test_missing_terminal_and_missing_record_do_not_prove_survival(self):
        events = self.read_canonical_events()
        events = [row for row in events if not (row["particle_id"] == 1 and row["event"] == "terminal")]
        self.write_canonical_events(events)
        data = prepare_data(self.run, historical_sample_record=self.sample_record())
        row = state_at(data, 1, 3.)
        self.assertEqual((row["status"], row["reason"]), ("unknown", "missing_bracket"))
        self.assertIsNone(row["x_mm"])
        self.assertEqual(census(data, 3.)[0]["source_count"], 3)

    def test_full_chain_weighted_efficiency_when_all_mothers_have_frozen_admitted_weights(self):
        self.inject({1: .125, 2: 3.5, 3: 8.})
        config_path = self.run/"inputs/resolved_model.json"
        config = json.loads(config_path.read_text(encoding="utf-8"))
        config["injected_source"]["mother_particle_count"] = 3
        config_path.write_text(json.dumps(config), encoding="utf-8")
        (self.run/"inputs/upstream_mother_census.json").write_text(
            json.dumps(dict(mother_particle_ids=[3, 1, 2])), encoding="utf-8")
        events = self.read_canonical_events()
        terminal = next(row for row in events if row["particle_id"] == 1 and row["event"] == "terminal")
        events.insert(events.index(terminal), dict(terminal, event="extraction_exit"))
        self.write_canonical_events(events)
        full = prepare_data(self.run, historical_sample_record=self.sample_record())["exit_efficiencies"]["full_chain"]
        self.assertEqual(full["denominator_particle_ids"], [3, 1, 2])
        self.assertEqual(full["count_fraction"], 1/3)
        self.assertEqual(full["relative_weight_fraction"], 1/93)
        self.assertEqual(full["numerator_weight_sum"], .125)
        self.assertEqual(full["denominator_weight_sum"], 11.625)
        self.assertEqual(full["weighting"], "relative")
        self.assertIsNone(full["relative_weight_reason"])

    def test_strict_ip_birth_and_terminal_boundaries_are_unchanged(self):
        data = prepare_data(self.run, historical_sample_record=self.sample_record())
        self.assertEqual(state_at(data, 3, math.nextafter(.5, -math.inf))["status"], "notborn")
        self.assertEqual(state_at(data, 3, .5)["status"], "alive")
        self.assertEqual(state_at(data, 2, math.nextafter(1.5, -math.inf))["status"], "alive")
        self.assertEqual(state_at(data, 2, 1.5)["status"], "lost")
        data["terminals"][3]["t_us"] = .4
        with self.assertRaisesRegex(ValueError, "precedes"):
            state_at(data, 3, .5)

    def test_injected_census_requires_complete_weight_and_mother_ids(self):
        rows = self.inject({1: .125, 2: 3.5, 3: 8.})
        state = self.run/"inputs/injected_states.csv"
        write_component_particle_state_csv(state, rows[:-1])
        with self.assertRaisesRegex(ValueError, "weight IDs"):
            prepare_data(self.run, historical_sample_record=self.sample_record())
        write_component_particle_state_csv(state, rows)
        mother = self.run/"inputs/upstream_mother_census.json"
        mother.write_text(json.dumps(dict(mother_particle_ids=[1, 2, 3, 3])))
        with self.assertRaisesRegex(ValueError, "unique"):
            prepare_data(self.run, historical_sample_record=self.sample_record())
        mother.write_text(json.dumps(dict(mother_particle_ids=[1, 2, 99, 100])))
        with self.assertRaisesRegex(ValueError, "outside"):
            prepare_data(self.run, historical_sample_record=self.sample_record())

    def test_cooling_distributions_preserve_loss_and_unknown_cohorts(self) -> None:
        from msplatform.io.manifest_records import file_record
        from msplatform.results import ip_diagnostics as product

        data=prepare_data(self.run, historical_sample_record=self.sample_record())
        snapshots, evolution = [], []
        for label,time in data["snapshots"]:
            counts, states = census(data, time)
            evolution.append(counts)
            snapshots.extend(dict(snapshot=label,**state) for state in states)
        result=cooling_statistics(data,snapshots)
        self.assertEqual(result["source_count"],3)
        self.assertEqual(result["source"]["total"]["count"],3)
        transfer=result["stages"]["transfer"]
        self.assertEqual(transfer["census"]["lost"],1)
        self.assertEqual(transfer["census"]["unknown"],1)
        self.assertNotIn("alive_particle_ids", transfer)
        output = self.run / "results"
        tables, context = product.write_diagnostic_tables(output, dict(snapshots=snapshots, census=evolution), data)
        summary = output / "diagnostics_summary.json"
        summary.write_text(json.dumps(dict(schema_version=2, kind=product.KIND, role="ion_processor_diagnostics_summary",
            source_particle_count=3, tables=tables, table_context=context)), encoding="utf-8")
        table = product.read_ip_diagnostic_table(file_record(summary), "snapshots")
        self.assertEqual([(row["particle_id"], row["status"]) for row in table.to_pylist()
                          if row["snapshot"] == "transfer"], [(1, "alive"), (2, "lost"), (3, "unknown")])
        self.assertEqual(transfer["same_ids_at_birth"]["total"]["count"],1)
        self.assertEqual(transfer["alive"]["x"]["mean_ev"],transfer["alive"]["total"]["mean_ev"])
        self.assertEqual(transfer["alive"]["y"]["mean_ev"],0)
        self.assertIsNone(result["stages"]["pre_extraction"]["alive"]["total"]["mean_ev"])

    def test_world_axes_and_geometry_are_rotated_together(self) -> None:
        """A rotated source changes positions/vectors, not membership or energy."""
        path=self.run/"inputs/resolved_model.json"
        config=json.loads(path.read_text())
        events = self.read_canonical_events(config)
        config["coordinate_transform"]=dict(schema_version=1,role="rigid_transform",from_frame_id="test_local",to_frame_id="test_world",rotation=[[0,0,-1],[1,0,0],[0,-1,0]],translation_mm=[0,0,9.8])
        path.write_text(json.dumps(config),encoding="utf-8")
        samples_path = self.run / "simion/samples.csv"
        with samples_path.open(newline="") as stream:
            reader = csv.DictReader(stream)
            fields, samples = reader.fieldnames, list(reader)
        for row in (*events, *samples):
            position=to_project_position(config,[float(row[k]) for k in ("x_mm","y_mm","z_mm")])
            velocity=to_project_vector(config,[float(row[k]) for k in ("vx_mm_us","vy_mm_us","vz_mm_us")])
            row.update(zip(("x_mm","y_mm","z_mm"),position))
            row.update(zip(("vx_mm_us","vy_mm_us","vz_mm_us"),velocity))
        self.write_canonical_events(events)
        self.write_csv(samples_path, samples, fields)
        data=prepare_data(self.run, historical_sample_record=self.sample_record())
        point=state_at(data,1,.5)
        self.assertEqual((point["x_mm"],point["y_mm"],point["z_mm"]),(0,.5,9.8))
        self.assertEqual((point["vx_mm_us"],point["vy_mm_us"],point["vz_mm_us"]),(0,1,0))
        count,_=census(data,1)
        self.assertEqual(count["sigma_axis"],"y")
        self.assertNotIn("sigma_x_mm",count)
        box=project_geometry(config)["electrodes"][0]["solids"][0]
        self.assertEqual(box["min_mm"],[-1,0,10.600000000000001])
        snapshots=[];evolution=[]
        for label,time in data["snapshots"]:
            row,states=census(data,time);evolution.append(row)
            snapshots.extend(dict(snapshot=label,**state) for state in states)
        figures=build_figures(data,snapshots,evolution)
        self.assertEqual(figures["timed_clouds"].axes[0].get_xlabel(),"y (mm)")
        self.assertEqual(figures["timed_clouds"].axes[0].get_ylabel(),"z (mm)")
        self.assertIn("vy (m/s)",[ax.get_ylabel() for ax in figures["stage_phase_space"].axes])
        for figure in figures.values():
            plt.close(figure)

    def test_preflight_contract_and_quench_pulse_distinction(self) -> None:
        contract=json.loads((self.run/"inputs/diagnostics.json").read_text(encoding="utf-8"))
        validate_diagnostics_config(contract)
        for mutation in (
            lambda d:d.update(max_extraction_bracket_us=0),
            lambda d:d.update(max_ordinary_bracket_us=True),
            lambda d:d["snapshots"][0].update(anchor="invented"),
            lambda d:d["snapshots"][0].update(offset_us=float("nan")),
            lambda d:d.update(stage_labels=["missing_stage"]),
        ):
            invalid=copy.deepcopy(contract);mutation(invalid)
            with self.assertRaises(ValueError):
                validate_diagnostics_config(invalid)
        data=prepare_data(self.run, historical_sample_record=self.sample_record())
        context=pulse_timing_context(data)
        self.assertEqual(context["quench_start_us"],3)
        self.assertAlmostEqual(context["pulse_start_us"],3+0.5/3.7)
        self.assertLess(3.1,context["pulse_start_us"])
        self.assertIn("snapshot offsets reference quench start",context["meaning"])
        self.assertEqual(context["timing_policy"], "legacy_requested_quench")

    def test_frozen_actual_timing_drives_context_and_named_snapshot_anchors(self) -> None:
        c=json.loads((self.run/"inputs/resolved_model.json").read_text(encoding="utf-8"))
        c["native_timing"]=dict(primary_quench_us=3.05,pulse_start_us=3.2,requested_quench_us=3,
                                policy="frozen_fixture_not_recomputed")
        (self.run/"inputs/resolved_model.json").write_text(json.dumps(c),encoding="utf-8")
        contract=json.loads((self.run/"inputs/diagnostics.json").read_text(encoding="utf-8"))
        contract["snapshots"][-1].update(anchor="primary_quench_us", offset_us=.01)
        contract["snapshots"].append(dict(label="pulse",anchor="pulse_start_us",offset_us=.02))
        (self.run/"inputs/diagnostics.json").write_text(json.dumps(contract),encoding="utf-8")
        data=prepare_data(self.run, historical_sample_record=self.sample_record())
        context=pulse_timing_context(data)
        self.assertEqual(context["quench_start_us"],3.05)
        self.assertEqual(context["pulse_start_us"],3.2)
        self.assertAlmostEqual(dict(data["snapshots"])["pre_extraction"],3.06)
        self.assertAlmostEqual(dict(data["snapshots"])["pulse"],3.22)

    def test_census_closes_with_unknown(self) -> None:
        data=prepare_data(self.run, historical_sample_record=self.sample_record())
        for time in (0,.5,1,1.25,2,3,4):
            row,states=census(data,time)
            self.assertEqual(sum(row[k] for k in ("alive","extracted","lost","notborn","unknown")),3)
            self.assertEqual(len(states),3)
        row,_=census(data,3)
        self.assertGreater(row["unknown"],0)
        self.assertEqual(row["lost"],1)

    def test_extraction_bracket_boundary(self) -> None:
        data=prepare_data(self.run, historical_sample_record=self.sample_record())
        data["tracks"][1]=[{**data["sources"][1],"t_us":3},{**data["sources"][1],"t_us":3.02,"x_mm":2}]
        data["times"][1]=[3,3.02]
        self.assertEqual(state_at(data,1,3.01)["status"],"alive")
        data["tracks"][1][1]["t_us"]=3.03
        data["times"][1]=[3,3.03]
        self.assertEqual(state_at(data,1,3.01)["status"],"unknown")

    def test_complete_output_preflight_preserves_existing_products_without_partial_writes(self):
        output = self.run / "separate-diagnostics"
        output.mkdir()
        original = {p: p.read_bytes() for p in self.run.rglob("*") if p.is_file()}
        names = ("diagnostics_summary.json", "cooling_distributions.json",
                 "diagnostic_snapshots.parquet", "diagnostic_census.parquet",
                 "diagnostic_losses.csv", "post_extraction_statistics.json",
                 "post_extraction_plane_states.parquet", "post_extraction_common_time_states.parquet",
                 "post_extraction_plane_states.csv", "structure_sections.metadata.json",
                 "population_evolution.svg", "stage_phase_space.png.tmp")
        for name in names:
            with self.subTest(name=name):
                target = output / name
                target.write_bytes(b"existing evidence must remain byte-identical")
                with patch.object(diagnostics_owner, "write_diagnostic_tables") as writer:
                    with self.assertRaises(FileExistsError):
                        export_diagnostics(self.run, output_directory=output, historical_sample_record=self.sample_record())
                    writer.assert_not_called()
                self.assertEqual(list(output.iterdir()), [target])
                self.assertEqual(target.read_bytes(), b"existing evidence must remain byte-identical")
                target.unlink()
                self.assertEqual(original, {p: p.read_bytes() for p in self.run.rglob("*") if p.is_file()})

    def test_render_and_provenance_without_physics_claim(self) -> None:
        data=prepare_data(self.run, historical_sample_record=self.sample_record())
        snapshots=[];evolution=[]
        for label,time in data["snapshots"]:
            row,states=census(data,time);evolution.append(row)
            snapshots.extend(dict(snapshot=label,**state) for state in states)
        figures=build_figures(data,snapshots,evolution)
        self.assertEqual(len(figures),6)
        labels=[axis.get_ylabel() for axis in figures["stage_phase_space"].axes]
        self.assertIn("vx (m/s)",labels)
        self.assertTrue(any("test_electrode" in label for _,label in zip(*figures["trajectory_geometry"].axes[0].get_legend_handles_labels())))
        for figure in figures.values():
            plt.close(figure)
        (self.run/"inputs/source_context.json").write_text(json.dumps({"git_sha":"frozen-test-sha","worktree_porcelain":"M frozen_file.py"}),encoding="utf-8")
        # The legacy fixture validates census/statistical panels, not full native
        # CSG section geometry. Mandatory producer wiring has its own test.
        def sections(run,out, *, snapshot_table=None, canonical_state=None):
            template='{"fixture": true}'
            for role in ("structure_sections","timed_clouds_sections","extraction_clouds_sections"):
                for ext in ("png","svg","metadata.json"):
                    (out/f"{role}.{ext}").write_text(template,encoding="utf-8")
        def packet(run,out, *, canonical_state=None, mother_particle_ids=None, historical_sample_record=None):
            template='{"fixture": true}'
            for ext in ("png","svg","metadata.json"):
                (out/f"post_extraction_packet.{ext}").write_text(template,encoding="utf-8")
            (out/"post_extraction_statistics.json").write_text('{"packet_status":"synthetic"}',encoding="utf-8")
            for name in ("plane","common_time"):
                (out/f"post_extraction_{name}_states.parquet").write_text("particle_id\n",encoding="utf-8")
            return {"packet_status":"synthetic"}
        module="msplatform.applications.ip_diagnostics"
        with patch(module+".export_sections",side_effect=sections),patch(module+".export_post_extraction",side_effect=packet):
            result=export_diagnostics(self.run, historical_sample_record=self.sample_record())
        self.assertEqual(result["source_particle_count"],3)
        self.assertEqual(result["loss_count"],2)
        for role in result["figure_roles"]:
            self.assertTrue((self.run/f"results/{role}.png").is_file())
            self.assertTrue((self.run/f"results/{role}.svg").is_file())
            self.assertTrue((self.run/f"results/{role}.metadata.json").is_file())
            if role not in ("stage_phase_space", "cooling_stage_energy", "population_evolution"):
                continue  # The synthetic child metadata is not the provenance being tested.
            metadata=json.loads((self.run/f"results/{role}.metadata.json").read_text())
            self.assertEqual(metadata["source_particle_count"],3)
            self.assertFalse(metadata["numerical_or_GUI_qualification"])
            self.assertEqual(metadata["code_source_path"], str(diagnostics_owner.PRODUCER_SOURCE_PATH))
            self.assertEqual(metadata["code_sha256"], diagnostics_owner.PRODUCER_SOURCE_SHA256)
            self.assertEqual(metadata["git"]["sha"],"frozen-test-sha")
            self.assertEqual(metadata["git"]["source"],"frozen inputs/source_context.json")
            self.assertIn("not every integration step",metadata["display_claim"])
            consumed = {Path(record["path"]).name for record in metadata["source_records"]}
            self.assertIn("particle_state.parquet", consumed)
            self.assertIn("samples.csv", consumed)
            self.assertNotIn("events.csv", consumed)

    def test_long_apparatus_views_keep_physical_transverse_limits(self) -> None:
        data=prepare_data(self.run, historical_sample_record=self.sample_record())
        data["config"]["baseline"]["geometry"]={"guide_length_mm":30,"hp_length_mm":100,"lp_length_mm":80,"lp_center_mm":170,"extraction_slit_length_mm":8}
        data["config"]["baseline"]["native_geometry"]={"domain_min_y_mm":-4,"domain_max_y_mm":10}
        snapshots=[];evolution=[]
        for label,time in data["snapshots"]:
            row,states=census(data,time);evolution.append(row)
            snapshots.extend(dict(snapshot=label,**state) for state in states)
        row,_=census(data,1)
        self.assertEqual(row["alive"],3)
        self.assertEqual(row["lp_alive_count"],0)
        self.assertIsNone(row["lp_sigma_x_mm"])
        figures=build_figures(data,snapshots,evolution)
        self.assertIn("all alive",figures["stage_phase_space"].axes[0].get_title())
        self.assertIn("LP=0",figures["stage_phase_space"].axes[0].get_title())
        axis=figures["timed_clouds"].axes[0]
        self.assertEqual(axis.get_aspect(),"auto")
        self.assertEqual(tuple(axis.get_xlim()),(-5,215))
        self.assertLess(axis.get_ylim()[1]-axis.get_ylim()[0],16)
        self.assertFalse(axis.get_legend())
        self.assertTrue(figures["timed_clouds"].legends)
        local=figures["extraction_local_clouds"].axes[0]
        self.assertEqual(tuple(local.get_xlim()),(166,174))
        self.assertIn("outside zoom",local.get_title())
        self.assertIn("quench start",figures["population_evolution"].axes[-1].get_xlabel())
        self.assertIn("full source denominator",figures["cooling_stage_energy"]._suptitle.get_text())
        for figure in figures.values():
            plt.close(figure)

    def test_hp_retained_particle_not_hidden_by_lp_conditioned_sigma(self) -> None:
        data=prepare_data(self.run, historical_sample_record=self.sample_record())
        data["config"]["baseline"]["geometry"]={"guide_length_mm":30,"hp_length_mm":100,"lp_length_mm":80}
        for particle,x in ((1,119),(2,169.4),(3,170.6)):
            for row in data["tracks"][particle]:
                if row["t_us"]==1:
                    row["x_mm"]=x
        row,_=census(data,1)
        self.assertEqual(row["alive"],3)
        self.assertEqual(row["lp_alive_count"],2)
        self.assertAlmostEqual(row["lp_sigma_x_mm"],.6)
        self.assertGreater(row["sigma_x_mm"],20)

    def test_nonfinite_or_unknown_particle_rejected(self) -> None:
        path=self.run/"simion/samples.csv"
        text=path.read_text(encoding="utf-8")
        path.write_text(text.replace("1,1,1,", "1,1,nan,"),encoding="utf-8")
        with self.assertRaisesRegex(ValueError,"invalid IP sampled-trajectory row"):
            prepare_data(self.run, historical_sample_record=self.sample_record())


if __name__=="__main__":
    unittest.main()
