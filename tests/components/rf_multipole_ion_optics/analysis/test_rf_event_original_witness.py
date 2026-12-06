"""Compare installed RF event/ION11 owners with an actual old software capture."""
from __future__ import annotations

import csv
import errno
import hashlib
import json
from pathlib import Path, PureWindowsPath
import subprocess
import sys
import tempfile
import unittest

from msplatform.adapters.simion import rf_ion11_source as source
from msplatform.components.rf_multipole import event_table
from msplatform.contracts import particle_physics

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures/rf_event_old_capture.json"


class OriginalRFEventWitnessTests(unittest.TestCase):
    def test_typed_current_observations_match_original_event_plane_checks(self):
        from msplatform.applications.rf_event_validation import validate_rf_event_report
        from msplatform.io.rf_transport_observations import (
            TRANSPORT_TABLE_FORMAT, publish_state_wire,
        )
        from msplatform.results.rf_event_validation import read_rf_event_contract

        capture = json.loads(FIXTURE.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for item in capture["inputs"]:
                path = root / PureWindowsPath(item["path"]).name
                path.write_bytes(bytes.fromhex(item["raw_hex"]))
            wire = root / "state_planes.csv"
            state = root / "particle_state.parquet"
            sources = event_table.read_canonical_rf_source_expectations(root / "source.csv")
            from msplatform.applications.rf_event_validation import _bound_source_expectations
            from msplatform.io.file_identity import file_sha256
            from msplatform.particle_release.state_table import write_release_state_table, RELEASE_STATE_TABLE_FORMAT

            source = root / "release.parquet"
            with (root / "source.csv").open(newline="", encoding="utf-8-sig") as stream:
                birth = [
                    {"charge_state": 1, **{k: (int(v) if k in ("particle_id", "charge_state") else float(v))
                                           for k, v in row.items()}}
                    for row in csv.DictReader(stream)
                ]
            write_release_state_table(source, birth)
            metadata = root / "source_metadata.json"
            record = dict(schema_version=1, role="multipole_canonical_particle_source_metadata",
                          source_sha256=file_sha256(source), source_storage_format=RELEASE_STATE_TABLE_FORMAT,
                          particle_count=len(birth))
            metadata.write_text(json.dumps(record), encoding="utf-8")
            self.assertEqual(_bound_source_expectations(source, None, metadata), sources)
            record["source_sha256"] = "0" * 64
            metadata.write_text(json.dumps(record), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "does not bind"):
                _bound_source_expectations(source, None, metadata)
            publish_state_wire(wire, state, solver="SIMION")
            report_options = dict(solver="SIMION", contract=read_rf_event_contract(None, 9.0, 12.0))
            expected = validate_rf_event_report(wire, sources, 1.1e6, 0., **report_options)
            self.assertEqual(validate_rf_event_report(
                state, sources, 1.1e6, 0., state_format=TRANSPORT_TABLE_FORMAT, **report_options), expected)
            with self.assertRaises((ValueError, OSError)):
                validate_rf_event_report(
                    wire, sources, 1.1e6, 0., state_format=TRANSPORT_TABLE_FORMAT, **report_options)

    def test_full_old_api_and_cli_witness(self):
        self.assertIs(event_table.kinetic_energy_ev, particle_physics.kinetic_energy_ev)
        self.assertFalse(hasattr(source, "read_canonical_rf_source_expectations"))
        capture = json.loads(FIXTURE.read_text(encoding="utf-8"))
        expected = {row["case"]: row for row in capture["records"]}
        self.assertTrue(all(row["matches_expected"] and row["inputs_unchanged"] for row in expected.values()))
        with tempfile.TemporaryDirectory(prefix="rf_event_original_witness_") as temporary:
            root = Path(temporary)
            for item in capture["inputs"]:
                data = bytes.fromhex(item["raw_hex"])
                self.assertEqual(hashlib.sha256(data).hexdigest(), item["sha256"])
                path = root / PureWindowsPath(item["path"]).name
                path.write_bytes(data)
            before = {p.name: p.read_bytes() for p in root.iterdir()}
            old_source = {int(key): value for key, value in expected["canonical_valid"]["value"].items()}
            operations = {
                "ion11_valid_offset": lambda: source.read_ion11_source_states(root / "source.ion", 7.0),
                "ion11_bom": lambda: source.read_ion11_source_states(root / "source_bom.ion", 7.0),
                "canonical_valid": lambda: event_table.read_canonical_rf_source_expectations(root / "source.csv"),
                "canonical_explicit_mass": lambda: event_table.read_canonical_rf_source_expectations(root / "fallback.csv", 28.0),
                "canonical_missing_file": lambda: event_table.read_canonical_rf_source_expectations(root / "absent.csv"),
            }
            for name in ("ion_bad_count", "ion_bad_mass", "ion_bad_energy", "ion_bad_number"):
                operations[name] = lambda name=name: source.read_ion11_source_states(root / (name + ".ion"))
            for name in ("canonical_duplicate", "canonical_missing_mass", "canonical_bad_mass"):
                operations[name] = lambda name=name: event_table.read_canonical_rf_source_expectations(root / (name + ".csv"))
            operations["event_valid"] = lambda: event_table.validate_rf_event_table(root / "state_valid.csv", old_source, 1.1e6, 0.)
            operations["event_valid_explicit_columns_enums"] = lambda: event_table.validate_rf_event_table(
                root / "state_valid.csv", old_source, 1.1e6, 0., columns=event_table.PARTICLE_STATE_COLUMNS, enums=event_table.ENUMS)
            for name, planes in (("event_valid_planes", (9, 12)), ("event_bad_rod_plane", (10, 12)), ("event_bad_handoff_plane", (9, 13))):
                operations[name] = lambda planes=planes: event_table.validate_rf_event_table(root / "state_planes.csv", old_source, 1.1e6, 0., *planes)
            for name in ("duplicate", "missing_terminal", "unknown_id", "invalid_status", "nonfinite", "bad_phase", "negative_energy", "source_drift", "bad_header"):
                operations["event_" + name] = lambda name=name: event_table.validate_rf_event_table(root / ("state_" + name + ".csv"), old_source, 1.1e6, 0.)
            self.assertEqual(set(operations), {name for name in expected if not name.startswith("cli_")})
            for name, call in operations.items():
                record = expected[name]
                with self.subTest(case=name):
                    if record["expected"] == "success":
                        self.assertEqual(json.loads(json.dumps(call())), record["value"])
                    else:
                        with self.assertRaises(Exception) as caught:
                            call()
                        error = caught.exception
                        self.assertEqual(type(error).__module__ + "." + type(error).__qualname__, record["exception_type"])
                        if name == "canonical_missing_file":
                            self.assertEqual(error.errno, errno.ENOENT)
                            self.assertEqual(Path(error.filename), root / "absent.csv")
                        else:
                            self.assertEqual(str(error), record["exception_message"])
            for label, state, particles, format_name, extra in (
                ("canonical", "state_valid.csv", "source.csv", "canonical", []),
                ("ion11", "state_ion11.csv", "source.ion", "ion11", ["--axial-offset-mm", "7"]),
                ("bad_header", "state_bad_header.csv", "source.csv", "canonical", []),
            ):
                old = [row for row in expected.values() if row["case"].startswith("cli_" + label + "_")]
                self.assertEqual(len(old), 2)
                command = [sys.executable, "-B", "-X", "utf8", "-m", "msplatform.applications.rf_event_validation",
                           "--state", str(root / state), "--particles", str(root / particles), "--source-format", format_name,
                           "--frequency-hz", "1100000", "--phase-rad", "0", "--solver", "fixture", *extra]
                result = subprocess.run(command, cwd=Path(__file__).resolve().parents[4], capture_output=True, timeout=30, check=False)
                for record in old:
                    self.assertEqual(result.returncode, record["returncode"])
                    captured = bytes.fromhex(record["stdout_hex"])
                    if sys.platform != "win32" and captured.endswith(b"\r\n"):
                        # The original console record was produced on Windows;
                        # only the final platform newline differs.
                        captured = captured[:-2] + b"\n"
                    self.assertEqual(result.stdout, captured)
                    # The migrated module has a new traceback location; preserve the final error exactly.
                    last = result.stderr.decode("utf-8").splitlines()[-1] if result.stderr else ""
                    self.assertEqual(last, record["stderr_last_line"])
            self.assertEqual({p.name: p.read_bytes() for p in root.iterdir()}, before)

    def test_cold_reader_and_application_keep_contract_precedence_and_exact_component_validation(self):
        from msplatform.results import rf_event_validation as result
        from msplatform.applications import rf_event_validation as application
        self.assertIs(application.validate_rf_event_table,event_table.validate_rf_event_table)
        self.assertFalse(hasattr(result,"validate_rf_event_table"))
        self.assertFalse(hasattr(result,"validate_rf_event_report"))
        capture=json.loads(FIXTURE.read_text(encoding='utf-8'))
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            for item in capture['inputs']:(root/PureWindowsPath(item['path']).name).write_bytes(bytes.fromhex(item['raw_hex']))
            contract_path=root/'contract.json'
            contract_path.write_text(json.dumps(dict(particle_state_columns=event_table.PARTICLE_STATE_COLUMNS,
                enums=event_table.ENUMS,planes={'rod_exit':{'z_mm':9},'handoff':{'z_mm':12}})))
            before={path:path.read_bytes() for path in root.iterdir()}
            contract=result.read_rf_event_contract(contract_path,999.,999.)
            expected=event_table.read_canonical_rf_source_expectations(root/'source.csv')
            report=application.validate_rf_event_report(root/'state_planes.csv',expected,1.1e6,0.,solver='fixture',contract=contract)
            witness=next(row for row in capture['records'] if row['case']=='event_valid_planes')['value']
            self.assertEqual(report,{**witness,'solver':'fixture'})
            self.assertEqual({path:path.read_bytes() for path in before},before)

    def test_report_output_cannot_alias_any_original_input(self):
        import os
        from msplatform.applications.rf_event_validation import main
        capture=json.loads(FIXTURE.read_text(encoding='utf-8'))
        raw={PureWindowsPath(item['path']).name:bytes.fromhex(item['raw_hex']) for item in capture['inputs']}
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);(root/'nested').mkdir()
            state=root/'state.csv';state.write_bytes(raw['state_valid.csv'])
            particles=root/'particles.csv';particles.write_bytes(raw['source.csv'])
            contract=root/'contract.json';contract.write_text(json.dumps(dict(particle_state_columns=event_table.PARTICLE_STATE_COLUMNS,
                enums=event_table.ENUMS,planes={'rod_exit':{'z_mm':9},'handoff':{'z_mm':12}})))
            inputs=(state,particles,contract);before={path:path.read_bytes() for path in inputs}
            arguments=['--state',str(state),'--particles',str(particles),'--source-format','canonical',
                '--contract',str(contract),'--frequency-hz','1100000','--solver','fixture']
            for original in inputs:
                for target in (original,root/'nested'/'..'/original.name):
                    with self.subTest(target=target),self.assertRaisesRegex(ValueError,'aliases a recorded input'):
                        main([*arguments,'--output',str(target)])
                link=root/('hardlink-'+original.name)
                os.link(original,link)
                with self.subTest(hardlink=original),self.assertRaisesRegex(ValueError,'aliases a recorded input'):
                    main([*arguments,'--output',str(link)])
                self.assertEqual(link.read_bytes(),before[original])
            self.assertEqual({path:path.read_bytes() for path in inputs},before)
            failed=subprocess.run([sys.executable,'-I','-B','-m','msplatform.applications.rf_event_validation',
                *arguments,'--output',str(particles)],cwd=root,capture_output=True,timeout=30)
            self.assertEqual(failed.returncode,1)
            self.assertFalse(failed.stdout)
            self.assertIn(b'aliases a recorded input',failed.stderr)
            self.assertEqual({path:path.read_bytes() for path in inputs},before)

    def test_canonical_nonfinite_expected_source_values_are_rejected(self):
        capture = json.loads(FIXTURE.read_text(encoding="utf-8"))
        raw = {PureWindowsPath(item["path"]).name: bytes.fromhex(item["raw_hex"]) for item in capture["inputs"]}
        with tempfile.TemporaryDirectory(prefix="rf_nonfinite_source_") as temporary:
            root = Path(temporary)
            state = root / "state.csv"
            state.write_bytes(raw["state_valid.csv"])
            rows = list(csv.DictReader(raw["source.csv"].decode("utf-8-sig").splitlines()))
            for field, expected_field in (("x_mm", "transverse_x_mm"), ("birth_time_s", "time_us"),
                                          ("vx_m_s", "velocity_x_m_s"), ("mass_amu", "kinetic_energy_eV")):
                with self.subTest(field=field):
                    row = dict(rows[0])
                    row[field] = "nan"
                    source_path = root / (field + ".csv")
                    with source_path.open("w", encoding="utf-8", newline="") as stream:
                        writer = csv.DictWriter(stream, fieldnames=list(row), lineterminator="\n")
                        writer.writeheader()
                        writer.writerow(row)
                    sources = event_table.read_canonical_rf_source_expectations(source_path)
                    with self.assertRaisesRegex(AssertionError, "source " + expected_field):
                        event_table.validate_rf_event_table(state, sources, 1.1e6, 0.)
                    if field == "x_mm":
                        command = [sys.executable, "-B", "-X", "utf8", "-m", "msplatform.applications.rf_event_validation",
                                   "--state", str(state), "--particles", str(source_path), "--source-format", "canonical",
                                   "--frequency-hz", "1100000", "--phase-rad", "0", "--solver", "fixture"]
                        result = subprocess.run(command, cwd=Path(__file__).resolve().parents[4],
                                                capture_output=True, text=True, encoding="utf-8", timeout=30)
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn("particle 7 source transverse_x_mm", result.stderr)
                        self.assertNotIn('"source_identity": "PASS"', result.stdout)

    def test_cli_help_keeps_original_description(self):
        result = subprocess.run([sys.executable, "-B", "-m", "msplatform.applications.rf_event_validation", "--help"],
                                cwd=Path(__file__).resolve().parents[4], capture_output=True,
                                text=True, encoding="utf-8", timeout=30, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("RF event-table protocol, distinct from neutral transfer-state snapshots.", result.stdout)

    def test_current_cross_solver_uses_exact_original_event_protocol(self):
        from msplatform.applications import rf_cross_solver as app
        from msplatform.analysis.particle_state_comparison import load_event_table
        self.assertIs(app.validate_rf_event_rows, event_table.validate_rf_event_rows)
        self.assertIs(app.read_ion11_source_states, source.read_ion11_source_states)
        capture = json.loads(FIXTURE.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory(prefix="rf-cross-event-witness-") as temporary:
            root = Path(temporary)
            for item in capture["inputs"]:
                data = bytes.fromhex(item["raw_hex"])
                self.assertEqual(hashlib.sha256(data).hexdigest(), item["sha256"])
                (root/PureWindowsPath(item["path"]).name).write_bytes(data)
            original = {path:path.read_bytes() for path in root.iterdir()}
            rows = load_event_table(root/"state_valid.csv")
            expected = event_table.read_canonical_rf_source_expectations(root/"source.csv")
            report = app.validate_rf_event_rows(list(rows.values()), expected, 1100000., 0.)
            witness = next(record for record in capture["records"] if record["case"] == "event_valid")
            self.assertEqual(report, witness["value"])
            app.validate_recorded_event_columns(rows, event_table.PARTICLE_STATE_COLUMNS)
            reordered = {key:dict(reversed(list(row.items()))) for key,row in rows.items()}
            with self.assertRaisesRegex(ValueError, "particle-state columns differ"):
                app.validate_recorded_event_columns(reordered, event_table.PARTICLE_STATE_COLUMNS)

            # The captured ION11 witness explicitly used its original +7mm frame offset.
            ion_rows = load_event_table(root/"state_ion11.csv")
            ion_expected = source.read_ion11_source_states(root/"source.ion", 7.)
            ion_witness = next(record for record in capture["records"] if record["case"].startswith("cli_ion11_") and record["returncode"] == 0)
            ion_report = json.loads(bytes.fromhex(ion_witness["stdout_hex"]))
            ion_report.pop("solver")
            self.assertEqual(app.validate_rf_event_rows(list(ion_rows.values()), ion_expected, 1100000., 0.), ion_report)
            self.assertEqual({path:path.read_bytes() for path in root.iterdir()}, original)
            repo = Path(__file__).resolve().parents[4]
            for relative in ("workflows/rf_transport_comparison.py", "workflows/resources/compare_cross_solver.ps1",
                "workflows/resources/cross_solver_analysis_lifecycle.ps1", "workflows/resources/particle_table_identity.ps1"):
                self.assertFalse((repo/"src/msplatform"/relative).exists())

    def test_retired_old_modules_have_no_live_alias(self):
        repo = Path(__file__).resolve().parents[4]
        retired = (
            ("msplatform.workflows.rf_event_table_validation", "src/msplatform/workflows/rf_event_table_validation.py"),
            ("common.contracts.particle_state", "common/contracts/particle_state.py"),
            ("msplatform.analysis.rf_event_table_validation", "src/msplatform/analysis/rf_event_table_validation.py"),
            ("projects.rf_multipole_ion_optics.simion.ion11_source_adapter", "src/msplatform/adapters/simion/resources/ion11_source_adapter.py"),
        )
        for module, relative in retired:
            with self.subTest(module=module):
                self.assertFalse((repo / relative).exists())
                result = subprocess.run([sys.executable, "-B", "-c", "import importlib,sys; importlib.import_module(sys.argv[1])", module],
                                        cwd=repo, capture_output=True, text=True, encoding="utf-8", timeout=30, check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("ModuleNotFoundError", result.stderr)
                self.assertTrue(module in result.stderr or module.split(".", 1)[0] in result.stderr, result.stderr)


if __name__ == "__main__":
    unittest.main()
