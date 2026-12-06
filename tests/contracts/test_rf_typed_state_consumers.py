"""Current RF readers cannot silently select a retired state when a typed product is missing."""
from pathlib import Path
import tempfile
import unittest

from msplatform.analysis.numerical_observables import resolve_primary_state
from msplatform.analysis.particle_state_comparison import load_event_table
from msplatform.io.manifest_records import file_record
from msplatform.io.rf_transport_observations import (
    STATE_SCHEMA, TRANSPORT_TABLE_FORMAT, publish_state_wire,
)


class RfTypedStateConsumersTests(unittest.TestCase):
    def test_comsol_and_simion_select_only_bound_typed_state(self):
        for solver, filename in (
            ("COMSOL", "particle_state__primary.parquet"),
            ("SIMION", "particle_states__rf_on.parquet"),
        ):
            with self.subTest(solver=solver), tempfile.TemporaryDirectory() as temporary:
                run = Path(temporary)
                results = run / "results"
                results.mkdir()
                state = results / filename
                wire = results / "vendor_wire.csv"
                case = results / "metrics.json"
                case.write_text('{"primary_case_id":"rf_on"}', encoding="utf-8")
                columns = STATE_SCHEMA.names
                values = ["9007199254740993", "terminal", "transmitted", "none"]
                values += ["0.0"] * (len(columns) - len(values) - 2)
                if solver == "COMSOL":
                    values += ["accepted", "none"]
                else:
                    columns = columns[:-2]
                wire.write_text(",".join(columns) + "\n" + ",".join(values) + "\n", encoding="utf-8")
                publish_state_wire(wire, state, solver=solver)
                wire.rename(state.with_suffix(".csv"))
                record = file_record(state, "required_evidence")
                manifest = {"outputs": [{**record, "path": str(state.relative_to(run))}, file_record(case, "required_evidence")]}
                config = {"parameters": {"transport_table_format": TRANSPORT_TABLE_FORMAT}}
                chosen = resolve_primary_state(manifest, config, solver, run=run)
                self.assertEqual(chosen, state)
                row = load_event_table(chosen)[(9007199254740993, "terminal")]
                self.assertEqual(row["acceptance_status"], "accepted" if solver == "COMSOL" else None)
                with self.assertRaisesRegex(ValueError, "unknown RF transport table format"):
                    resolve_primary_state(manifest, {"parameters": {"transport_table_format": None}}, solver, run=run)
                with self.assertRaisesRegex(ValueError, "must declare exactly"):
                    resolve_primary_state({"outputs": manifest["outputs"][1:]}, config, solver, run=run)
                state.write_bytes(b"not the recorded product")
                with self.assertRaisesRegex(AssertionError, "byte count changed"):
                    resolve_primary_state(manifest, config, solver, run=run)
                state.unlink()
                with self.assertRaisesRegex(AssertionError, "is missing"):
                    resolve_primary_state(manifest, config, solver, run=run)

    def test_comsol_current_metrics_match_immutable_csv_when_decoded_values_agree(self):
        import csv
        import json

        from msplatform.components.rf_multipole.transport_metrics import derive
        from msplatform.applications.rf_transport_analysis import read_recorded_tables
        from msplatform.io.comsol_finite_observations import (
            EVENT_SCHEMA, TABLES, TRAJECTORY_SCHEMA, publish_finite_tables,
        )
        from tests.components.rf_multipole_ion_optics.domain.test_analyze_comsol_transport_metrics import scenario

        state, events, resolved, numerics = scenario([
            (9007199254740993, "transmitted", "acceptance_surface", "accepted", "none"),
            (17, "unknown", "time_window_end", "rejected", "usable_radius_exceeded"),
        ])
        for row in state:
            row.setdefault("terminal_reason", "none")
            row.setdefault("acceptance_status", "unresolved")
            row.setdefault("acceptance_reason", "none")
        for row in events:
            row.update(status="observed", terminal_reason="none", acceptance_status="unresolved",
                       acceptance_reason="none", exit_port_radius_mm="NaN")

        def write(path, schema, rows):
            with path.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=schema.names)
                writer.writeheader()
                for row in rows:
                    writer.writerow(dict.fromkeys(schema.names, 0.0) | row)

        with tempfile.TemporaryDirectory() as temporary:
            store = Path(temporary)
            run = store / "run"
            private = store / "work" / ("b" * 32)
            private.mkdir(parents=True)
            wires = {key: private / (key + ".csv") for key in TABLES}
            write(wires["events"], EVENT_SCHEMA, events)
            write(wires["trajectories"], TRAJECTORY_SCHEMA, [])
            write(wires["primary_canonical"], STATE_SCHEMA, state)
            write(wires["control_canonical"], STATE_SCHEMA, state)
            results = run / "results"
            results.mkdir(parents=True)
            publish_finite_tables(wires, results)
            keys = ("events", "primary_canonical", "control_canonical")
            old = read_recorded_tables(*(wires[key] for key in keys), recorded_csv=True)
            new = read_recorded_tables(*(results / TABLES[key] for key in keys))
            self.assertEqual(json.dumps(derive(*old, resolved, numerics)), json.dumps(derive(*new, resolved, numerics)))
            with self.assertRaisesRegex(ValueError, "one consistent complete table format"):
                read_recorded_tables(wires["events"], *(results / TABLES[key] for key in keys[1:]))
            with self.assertRaisesRegex(ValueError, "explicitly recorded CSV"):
                read_recorded_tables(*(wires[key] for key in keys))
            with self.assertRaisesRegex(ValueError, "explicitly recorded CSV"):
                read_recorded_tables(*(results / TABLES[key] for key in keys), recorded_csv=True)


    def test_prepared_cross_solver_selects_authenticated_typed_state_only(self):
        import json
        from msplatform.results.rf_cross_solver import read_comparison_source, validate_recorded_event_columns
        from msplatform.execution.manifest_verification import verify_run_manifest

        with tempfile.TemporaryDirectory() as temporary:
            run = Path(temporary)
            results = run / "results"
            results.mkdir()
            wire = run / "private.csv"
            names = STATE_SCHEMA.names[:-2]
            row = ["7", "terminal", "lost", "unknown"] + ["0"] * (len(names) - 4)
            wire.write_text(",".join(names) + "\n" + ",".join(row) + "\n", encoding="utf-8")
            table = results / "particle_state.parquet"
            publish_state_wire(wire, table, solver="SIMION")
            stale = results / "particle_state.csv"
            stale.write_bytes(wire.read_bytes())
            identity = dict(run_id="prepared", project="rf_multipole_ion_optics", mode="transport_interface_readiness")
            config = run / "run_config.json"
            retention = dict(policy_version=1, **{"class": "compact"}, reason=None)
            config.write_text(json.dumps({**identity, "schema_version": 2, "artifact_retention": retention, "parameters": {"transport_table_format": TRANSPORT_TABLE_FORMAT}}),
                              encoding="utf-8")
            manifest = run / "run_manifest.json"
            def write(outputs):
                manifest.write_text(json.dumps({**identity, "schema_version": 2, "role": "simulation_run_manifest",
                    "status": "success", "software": ["SIMION"], "run_config": file_record(config),
                    "artifact_retention": retention, "inputs": {},
                    "outputs": [file_record(path, "required_evidence") for path in outputs]}), encoding="utf-8")

            write([table, stale])
            actual = read_comparison_source(manifest, verify_manifest=verify_run_manifest,
                solver="SIMION", mode="transport_interface_readiness")
            self.assertEqual(actual["state"], table)
            validate_recorded_event_columns(load_event_table(table), names, typed=True)
            with self.assertRaisesRegex(ValueError, "scientific mode"):
                read_comparison_source(manifest, verify_manifest=verify_run_manifest,
                    solver="SIMION", mode="transport_no_collision")
            write([stale])
            with self.assertRaisesRegex(ValueError, "must declare exactly"):
                read_comparison_source(manifest, verify_manifest=verify_run_manifest,
                    solver="SIMION", mode="transport_interface_readiness")
