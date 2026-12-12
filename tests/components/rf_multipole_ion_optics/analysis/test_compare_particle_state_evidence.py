from __future__ import annotations

import ast
import csv
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[4] / "src" / "msplatform" / "components" / "rf_multipole"
REPO_ROOT = PROJECT_ROOT.parents[3]
PARTICLE_COUNT_POLICY = (
    REPO_ROOT / "src" / "msplatform" / "contracts" / "particle_count_policy.json"
)
ANALYSIS = REPO_ROOT / "src/msplatform/analysis"
INTERFACE = "transport_interface_readiness"
NO_COLLISION = "transport_no_collision"
CORE = REPO_ROOT / "src/msplatform/analysis/particle_state_comparison.py"
STATE_FIELDS = [
    "particle_id",
    "event",
    "elapsed_time_us",
    "radial_position_mm",
    "divergence_angle_deg",
    "kinetic_energy_eV",
    "max_rod_radius_mm",
    "transverse_x_mm",
    "transverse_y_mm",
    "velocity_axial_m_s",
    "velocity_x_m_s",
    "velocity_y_m_s",
    "rf_phase_rad",
]


class SplitParticleStateComparisonTests(unittest.TestCase):
    def test_typed_cross_solver_census_matches_both_mode_wires(self):
        from msplatform.analysis.particle_state_comparison import load_event_table
        from msplatform.components.rf_multipole.transport_comparison import evaluate_cross_solver
        from msplatform.applications.results_export import export_csv
        from msplatform.results.rf_cross_solver_census import (
            FIELDS, write_cross_solver_census, read_cross_solver_census,
        )
        comsol, simion = self.root/'comsol.csv', self.root/'simion.csv'
        self.write_state(comsol, 100, set(range(1, 81)))
        self.write_state(simion, 100, set(range(2, 82)), source_ids=set(range(1, 102)))
        for mode, mode_path in ((NO_COLLISION, self.no_collision_mode), (INTERFACE, self.interface_mode)):
            with self.subTest(mode=mode):
                result, rows = evaluate_cross_solver(load_event_table(comsol), load_event_table(simion),
                    json.loads(mode_path.read_text(encoding='utf8')), 100,
                    resolved=json.loads(self.resolved.read_text(encoding='utf8')) if mode == NO_COLLISION else None,
                    policy=json.loads(PARTICLE_COUNT_POLICY.read_text(encoding='utf8')) if mode == NO_COLLISION else None)
                self.assertEqual(result['status'], 'NOT_EVALUATED')
                directory = self.root/mode/'results'
                directory.mkdir(parents=True)
                reference = write_cross_solver_census(directory, rows, mode=mode)
                table = read_cross_solver_census(directory, reference)
                self.assertEqual(table.column_names, list(FIELDS))
                self.assertEqual(table.num_rows, 101)
                self.assertEqual(table.column('particle_id').to_pylist()[-1], 101)
                report = directory.parent / "summary.json"
                role = ("rf_quadrupole_no_collision_cross_solver_summary" if mode == NO_COLLISION
                        else "rf_quadrupole_interface_readiness_cross_solver_summary")
                report.write_text(json.dumps(dict(role=role, census_product=reference)), encoding='utf-8')
                exported = Path(export_csv("rf-handoff-census", report, self.root/(mode+'-export.csv'))["path"])
                with exported.open(encoding='utf-8', newline='') as stream:
                    decoded = list(csv.DictReader(stream))
                self.assertEqual(decoded, [{key: '' if value is None else str(value)
                                             for key, value in row.items()} for row in table.to_pylist()])
                with self.assertRaisesRegex(ValueError, 'outside'):
                    export_csv("rf-handoff-census", report, directory/'bad.csv')
                path = directory/reference['path']
                before = path.read_bytes()
                path.write_bytes(before[:-1] + bytes([before[-1] ^ 1]))
                with self.assertRaises((ValueError, AssertionError)):
                    read_cross_solver_census(directory, reference)

    def test_current_author_revision_refuses_old_and_mixed_controls(self) -> None:
        from msplatform.components.rf_multipole.transport_comparison import validate_transport_mode
        current = json.loads(self.interface_mode.read_text(encoding="utf-8"))
        validate_transport_mode(current, "transport_interface_readiness")
        for change in (
            dict(schema_version=1), dict(schema_version=True), dict(schema_version=99),
            dict(status="candidate_not_yet_cross_solver_closed"),
            dict(candidate_acceptance_targets=current["interface_acceptance_targets"]),
        ):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "schema2"):
                validate_transport_mode(dict(current, **change), "transport_interface_readiness")

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.resolved = self.root / "resolved.json"
        self.resolved.write_text(
            json.dumps(
                {
                    "role": "multipole_resolved_design_do_not_edit",
                    "geometry_mm": {"inscribed_radius_r0": 3.5},
                }
            ),
            encoding="utf-8",
        )
        self.no_collision_mode = self.root / "no_collision.json"
        self.no_collision_mode.write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "mode": "transport_no_collision",
                    "status": "cross_solver_qualification_pending",
                    "numerics": {
                        "minimum_expected_transmission": 0.8,
                        "cross_solver_transmission_absolute_tolerance": 0.1,
                        "cross_solver_relative_mean_tof_tolerance": 0.1,
                    },
                }
            ),
            encoding="utf-8",
        )
        self.interface_mode = self.root / "interface.json"
        self.interface_mode.write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "mode": "transport_interface_readiness",
                    "status": "cross_solver_qualification_pending",
                    "numerics": {"minimum_diagnostic_particles": 100},
                    "interface_acceptance_targets": {
                        "policy": "diagnostic_only",
                        "minimum_transmission": 0.8,
                        "cross_solver_transmission_absolute_difference": 0.05,
                        "cross_solver_relative_mean_tof_difference": 0.05,
                        "cross_solver_relative_rms_output_radius_difference": 0.1,
                        "cross_solver_relative_rms_divergence_difference": 0.15,
                        "cross_solver_relative_mean_energy_difference": 0.02,
                    },
                }
            ),
            encoding="utf-8",
        )

    @staticmethod
    def write_state(
        path: Path,
        particle_count: int,
        handoff_ids: set[int],
        source_ids: set[int] | None = None,
        duplicate_source: bool = False,
    ) -> None:
        if source_ids is None:
            source_ids = set(range(1, particle_count + 1))
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=STATE_FIELDS)
            writer.writeheader()
            for particle_id in sorted(source_ids):
                writer.writerow({"particle_id": particle_id, "event": "source"})
            if duplicate_source:
                writer.writerow({"particle_id": 1, "event": "source"})
            for particle_id in range(1, particle_count + 1):
                if particle_id in handoff_ids:
                    writer.writerow(
                        {
                            "particle_id": particle_id,
                            "event": "handoff",
                            "elapsed_time_us": 10 + particle_id / 1000,
                            "radial_position_mm": 0.1,
                            "divergence_angle_deg": 0.1,
                            "kinetic_energy_eV": 2,
                            "transverse_x_mm": 0.1,
                            "transverse_y_mm": 0,
                            "velocity_axial_m_s": 1000,
                            "velocity_x_m_s": 0,
                            "velocity_y_m_s": 0,
                            "rf_phase_rad": 0,
                        }
                    )
                writer.writerow(
                    {
                        "particle_id": particle_id,
                        "event": "terminal",
                        "max_rod_radius_mm": 0.1,
                    }
                )

    def run_analyzer(
        self,
        analyzer: str,
        particle_count: int,
        comsol_handoffs: set[int],
        simion_handoffs: set[int],
        *,
        source_ids: set[int] | None = None,
        duplicate_source: bool = False,
    ) -> tuple[subprocess.CompletedProcess[str], dict | None, list[dict[str, str]]]:
        case = self.root / f"case_{len(list(self.root.glob('case_*')))}"
        case.mkdir()
        comsol = case / "comsol.csv"
        simion = case / "simion.csv"
        particles = case / "particles.dat"
        output = case / "result.json"
        self.write_state(
            comsol,
            particle_count,
            comsol_handoffs,
            source_ids,
            duplicate_source,
        )
        self.write_state(simion, particle_count, simion_handoffs, source_ids)
        particles.write_text("particle\n" * particle_count, encoding="ascii")
        from msplatform.analysis.particle_state_comparison import load_event_table
        from msplatform.components.rf_multipole.transport_comparison import evaluate_cross_solver
        from msplatform.io.file_identity import file_sha256
        mode_path = self.no_collision_mode if analyzer == NO_COLLISION else self.interface_mode
        report, census_rows = evaluate_cross_solver(load_event_table(comsol), load_event_table(simion),
            json.loads(mode_path.read_text()), particle_count,
            resolved=json.loads(self.resolved.read_text()) if analyzer == NO_COLLISION else None,
            policy=json.loads(PARTICLE_COUNT_POLICY.read_text()) if analyzer == NO_COLLISION else None,
            inputs=dict(comsol_particle_state_sha256=file_sha256(comsol),
                simion_particle_state_sha256=file_sha256(simion), mode_contract_sha256=file_sha256(mode_path),
                particle_source_sha256=file_sha256(particles)))
        output.write_text(json.dumps(report), encoding="utf-8")
        return report, census_rows


    def test_exact_recorded_comparison_matches_current_schema3_science(self):
        import hashlib
        from msplatform.analysis.particle_state_comparison import load_event_table
        from msplatform.components.rf_multipole.transport_comparison import evaluate_cross_solver
        from msplatform.io.file_identity import file_sha256
        from msplatform.results.rf_cross_solver import validate_comparison_result
        fixture = REPO_ROOT/"tests/components/rf_multipole_ion_optics/fixtures/rf_transport_comparison_old_witness.json"
        payload = fixture.read_bytes()
        witness = json.loads(payload)
        captured = {}
        for name, record in witness['files'].items():
            data = bytes.fromhex(record['hex'])
            self.assertEqual((len(data), hashlib.sha256(data).hexdigest()), (record['bytes'], record['sha256']))
            captured[name] = self.root/name.replace(':','_')
            captured[name].write_bytes(data)
        for arm in ('no_collision','interface'):
            with self.subTest(mode=arm):
                recorded = json.loads(captured[arm+':result.json'].read_bytes())
                before = json.loads(json.dumps(recorded))
                validate_comparison_result(recorded, recorded['role'], recorded['workflow'])
                self.assertEqual(recorded, before)
                archived_mode = captured['no_collision_mode' if arm == 'no_collision' else 'interface_mode']
                archived_bytes = archived_mode.read_bytes()
                control = json.loads(archived_bytes)
                control['schema_version'] = 2
                control['status'] = 'cross_solver_qualification_pending'
                if arm == 'interface':
                    control['interface_acceptance_targets'] = control.pop('candidate_acceptance_targets')
                mode_path = self.root/(arm+'-current-author-control.json')
                mode_path.write_text(json.dumps(control), encoding='utf-8')
                self.assertEqual(archived_mode.read_bytes(), archived_bytes)
                left, right, particles = (captured[arm+':'+name] for name in ('comsol.csv','simion.csv','particles.dat'))
                identities = dict(comsol_particle_state_sha256=file_sha256(left), simion_particle_state_sha256=file_sha256(right),
                    mode_contract_sha256=file_sha256(mode_path), particle_source_sha256=file_sha256(particles))
                if arm == 'no_collision':
                    identities.update(resolved_physical_authority_sha256=file_sha256(captured['resolved']),
                        particle_count_policy_sha256=file_sha256(captured['particle_count_policy']))
                current, census = evaluate_cross_solver(load_event_table(left), load_event_table(right),
                    json.loads(mode_path.read_bytes()), recorded['particles'],
                    resolved=json.loads(captured['resolved'].read_bytes()) if arm == 'no_collision' else None,
                    policy=json.loads(captured['particle_count_policy'].read_bytes()) if arm == 'no_collision' else None,
                    inputs=identities)
                expected = dict(recorded, schema_version=3, mode=recorded['workflow'],
                    claim_status='cross_solver_qualification_pending',
                    inputs=dict(recorded['inputs'],mode_contract_sha256=file_sha256(mode_path)))
                del expected['workflow']
                self.assertEqual(current, expected)
                validate_comparison_result(current, current['role'], current['mode'])
                self.assertNotIn('workflow', current)
                from msplatform.applications.results_export import export_csv
                from msplatform.results.rf_cross_solver_census import write_cross_solver_census
                output = self.root/(arm+'-current-census.csv')
                publication = self.root/(arm+'-typed')
                products = publication/'results'
                products.mkdir(parents=True)
                report_path = publication/'summary.json'
                reference = write_cross_solver_census(products, census, mode=current['mode'])
                role = ('rf_quadrupole_no_collision_cross_solver_summary' if arm == 'no_collision'
                        else 'rf_quadrupole_interface_readiness_cross_solver_summary')
                report_path.write_text(json.dumps(dict(role=role, census_product=reference)),
                                       encoding='utf-8')
                export_csv('rf-handoff-census', report_path, output)
                self.assertEqual(output.read_bytes(), captured[arm+':census.csv'].read_bytes())
                with self.assertRaises(ValueError):
                    validate_comparison_result(dict(current, workflow=current['mode']), current['role'], current['mode'])
        self.assertEqual(fixture.read_bytes(), payload)

    def test_interface_identical_eighty_percent_survivors_can_pass(self) -> None:
        survivors = set(range(1, 81))
        report, census = self.run_analyzer(
            INTERFACE, 100, survivors, survivors
        )
        assert report is not None
        self.assertEqual(report["status"], "PASS")
        self.assertTrue(all(report["gates"].values()))
        self.assertEqual(report["paired_handoff_particles"], 80)
        self.assertEqual(len(census), 100)

    def test_no_collision_requires_full_handoff_pairing(self) -> None:
        survivors = set(range(1, 81))
        report, _ = self.run_analyzer(
            NO_COLLISION, 100, survivors, survivors
        )
        assert report is not None
        self.assertEqual(report["status"], "FAIL")
        self.assertFalse(report["gates"]["full_handoff_pairing"])

    def test_interface_below_minimum_is_not_evaluated(self) -> None:
        survivors = set(range(1, 100))
        report, _ = self.run_analyzer(
            INTERFACE, 99, survivors, survivors
        )
        assert report is not None
        self.assertEqual(report["status"], "NOT_EVALUATED")
        self.assertFalse(report["sample_size_eligible"])
        self.assertEqual(report["gates"], {})

    def test_invalid_source_identity_is_not_a_physical_fail(self) -> None:
        source_ids = set(range(1, 100))
        report, _ = self.run_analyzer(
            INTERFACE,
            100,
            set(range(1, 81)),
            set(range(1, 81)),
            source_ids=source_ids,
        )
        assert report is not None
        self.assertEqual(report["status"], "NOT_EVALUATED")
        self.assertFalse(report["source_evidence"]["valid"])
        self.assertEqual(report["gates"], {})

    def test_no_collision_claim_does_not_switch_with_sample_size(self) -> None:
        statuses = []
        reports = []
        for count in (5, 100):
            all_ids = set(range(1, count + 1))
            report, _ = self.run_analyzer(
                NO_COLLISION, count, all_ids, all_ids
            )
            assert report is not None
            reports.append(report)
            statuses.append((report["mode"], report["status"]))
        self.assertEqual(
            statuses,
            [
                ("transport_no_collision", "NOT_EVALUATED"),
                ("transport_no_collision", "PASS"),
            ],
        )
        self.assertFalse(reports[0]["sample_size_eligible"])
        self.assertEqual(reports[0]["gates"], {})
        self.assertTrue(reports[1]["sample_size_eligible"])

    def test_duplicate_event_is_an_execution_error(self) -> None:
        with self.assertRaisesRegex(ValueError, "duplicate particle event"):
            self.run_analyzer(INTERFACE, 100, set(range(1, 81)), set(range(1, 81)), duplicate_source=True)

    def test_current_action_has_exact_python_authority_and_no_old_executor(self):
        from contextlib import contextmanager
        import inspect
        from importlib.util import find_spec
        from unittest.mock import patch
        from msplatform.applications import rf_cross_solver as app
        from msplatform.storage import ArtifactStore
        @contextmanager
        def selected(*_args):
            yield ("explicit-source-a", "explicit-source-b")
        manifests = [self.root/"first.json", self.root/"second.json"]
        for path in manifests: path.write_text("{}")
        stage = dict(limits=dict(transient_run_directory_bytes=1024),
            artifact_retention=dict(policy_version=1, **{"class":"compact"}, reason=None))
        with patch.object(app, "read_stage_policy", return_value=(stage, {})), \
                patch.object(app, "guard_store_manifests", side_effect=selected), \
                patch.object(app, "run_managed_stage", return_value={"status":"admission_fixture"}) as owner:
            app.execute_cross_solver(INTERFACE, *manifests, context=object(),
                artifact_store=ArtifactStore(self.root/"store"), run_id="20261202_120000__analysis__python__admission")
            arguments = owner.call_args.kwargs
            self.assertEqual(arguments["action_record"]["path"], str(Path(inspect.getsourcefile(arguments["action"].func)).resolve()))
            self.assertEqual(arguments["action"].keywords["source_assets"], ("explicit-source-a", "explicit-source-b"))
            self.assertEqual(arguments["descriptor"]["software"], ["Python 3.11"])
            self.assertEqual(arguments["expected_operation_ids"], ())
        self.assertIsNone(find_spec("msplatform.workflows"))
        for name in ("compare_cross_solver.ps1", "cross_solver_analysis_lifecycle.ps1", "particle_table_identity.ps1"):
            self.assertFalse((REPO_ROOT/"src/msplatform/workflows/resources"/name).exists())

    def test_cross_solver_failure_stdout_bytes_survive_isolated_exit(self) -> None:
        source = self.root / "source"
        for relative in ("src/msplatform/__init__.py", "src/msplatform/analysis/__init__.py",
                         "src/msplatform/analysis/particle_state_comparison.py",
                         "src/msplatform/execution/resources/frozen_python_package.ps1"):
            target = source / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((REPO_ROOT / relative).read_bytes())
        shutil.copytree(REPO_ROOT / "src/msplatform", source / "src/msplatform", dirs_exist_ok=True)
        expected = "OWNED_STDOUT_MARKER\n\n\u4e2d\u6587 trailing  \n\n".encode("utf-8")
        (source / "owned_analyzer.py").write_text(
            "import pathlib, sys\n"
            f"sys.stdout.buffer.write(bytes.fromhex('{expected.hex()}'))\n"
            "sys.stdout.flush()\n"
            "print('OWNED_STDERR_MARKER', file=sys.stderr, flush=True)\n"
            "pathlib.Path(sys.argv[2]).write_text(str(pathlib.Path(__file__).resolve()), encoding='utf-8')\n"
            "raise SystemExit(int(sys.argv[1]))\n", encoding="utf-8")
        literal = lambda value: "'" + str(value).replace("'", "''") + "'"
        report = self.root / "stdout-proof.json"
        script = f"""
$ErrorActionPreference='Stop'
$repoRoot={literal(REPO_ROOT)};$python={literal(sys.executable)};$root={literal(self.root)}
. (Join-Path $repoRoot 'src/msplatform/execution/resources/run_artifact_support.ps1')
. (Join-Path $repoRoot 'src/msplatform/execution/resources/frozen_python_package.ps1')
$package=New-FrozenPythonPackage -Python $python -SourceRoot {literal(source)} -CodeRoot (Join-Path $root 'frozen') `
 -RelativePaths @('owned_analyzer.py','src/msplatform/__init__.py','src/msplatform/analysis/__init__.py','src/msplatform/analysis/particle_state_comparison.py','src/msplatform/execution/resources/frozen_python_package.ps1')
Assert-FrozenPythonPackage -Package $package
. (Get-FrozenPythonPackageFile -Package $package -RelativePath 'src/msplatform/execution/resources/frozen_python_package.ps1')
$before=@($package.files|ForEach-Object{{Get-RunFileSha256 -Path $_.path}})
$rows=@()
foreach($code in @(0,7)){{
 $stdout=Join-Path $root "$code.stdout";$stderr=Join-Path $root "$code.stderr";$origin=Join-Path $root "$code.origin"
 $threw=$false;$errorCode=$null;$message=''
 try{{Invoke-IsolatedFrozenPythonModule -Python $python -Module owned_analyzer `
   -Package $package -ForbiddenRoots @($repoRoot,{literal(source)}) -Arguments @([string]$code,$origin) `
   -StdoutPath $stdout 2> $stderr | Out-Null}}
 catch{{$threw=$true;$errorCode=$_.Exception.Data['exit_code'];$message=$_.Exception.Message}}
 Assert-FrozenPythonPackage -Package $package
 $rows+=@{{code=$code;threw=$threw;exit_code=$errorCode;message=$message;origin=[IO.File]::ReadAllText($origin);
 stdout_hex=[Convert]::ToHexString([IO.File]::ReadAllBytes($stdout));stderr=[IO.File]::ReadAllText($stderr)}}
}}
$after=@($package.files|ForEach-Object{{Get-RunFileSha256 -Path $_.path}})
@{{before=$before;after=$after;rows=$rows;code_root=$package.code_root}}|ConvertTo-Json -Depth 8|Set-Content -LiteralPath {literal(report)} -Encoding utf8NoBOM
exit 0
"""
        result = subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-Command", script],
                                cwd=self.root, timeout=120, capture_output=True, encoding="utf-8", errors="replace")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        proof = json.loads(report.read_text(encoding="utf-8-sig"))
        self.assertEqual(proof["before"], proof["after"])
        for row in proof["rows"]:
            with self.subTest(exit_code=row["code"]):
                self.assertEqual(bytes.fromhex(row["stdout_hex"]), expected)
                self.assertIn("OWNED_STDERR_MARKER", row["stderr"])
                self.assertEqual(Path(row["origin"]), Path(proof["code_root"]) / "owned_analyzer.py")
                self.assertEqual(row["threw"], row["code"] != 0)
                if row["code"]:
                    self.assertEqual(row["exit_code"], 7)
                    self.assertIn("exit code 7", row["message"])

    def test_missing_installed_execution_resource_fails(self) -> None:
        selected = self.root / "selected_execution_resource.ps1"
        selected.write_bytes((REPO_ROOT / "src/msplatform/execution/resources/frozen_python_package.ps1").read_bytes())
        literal = lambda value: "'" + str(value).replace("'", "''") + "'"
        script = f"""
$ErrorActionPreference='Stop'
$selected={literal(selected)}
. $selected
if((Get-Command Invoke-IsolatedFrozenPythonModule).ScriptBlock.File-cne$selected){{throw 'Executor did not originate from selected resource'}}
Remove-Item -LiteralPath $selected
try{{. $selected;throw 'Missing selected resource accepted'}}
catch{{Write-Output 'MISSING_SELECTED_RESOURCE_REJECTED'}}
Write-Output 'MISSING_SELECTED_RESOURCE_REJECTED'
exit 0
"""
        result = subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-Command", script],
                                cwd=self.root, timeout=120, capture_output=True, encoding="utf-8", errors="replace")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("MISSING_SELECTED_RESOURCE_REJECTED", result.stdout)
        self.assertTrue((REPO_ROOT / "src/msplatform/execution/resources/frozen_python_package.ps1").is_file())

    def test_hash_source_is_the_existing_canonical_implementation(self) -> None:
        from msplatform.io.file_identity import file_sha256 as prior_alias
        from msplatform.io.file_identity import file_sha256
        from msplatform.applications import rf_cross_solver

        self.assertIs(prior_alias, file_sha256)
        self.assertIs(rf_cross_solver.file_sha256, file_sha256)
        self.assertEqual(file_sha256.__module__, "msplatform.io.file_identity")
        sample = self.root / "identity.bin"
        sample.write_bytes(b"\x00identity\xff\n")
        self.assertEqual(prior_alias(sample), file_sha256(sample))

    def test_shared_core_has_no_claim_vocabulary(self) -> None:
        source = CORE.read_text(encoding="utf-8").lower()
        for forbidden in (
            "solver",
            "comsol",
            "simion",
            "mode",
            "role",
            "threshold",
            "decision",
        ):
            self.assertNotIn(forbidden, source)
        tree = ast.parse(source)
        names = {
            node.id
            for node in ast.walk(tree)
            if isinstance(node, ast.Name)
        }
        arguments = {
            argument.arg
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            for argument in (*node.args.args, *node.args.kwonlyargs)
        }
        self.assertTrue(
            names.isdisjoint({"within", "acceptance", "threshold", "limit"})
        )
        self.assertTrue(
            arguments.isdisjoint(
                {"maximum", "limit", "acceptance", "threshold"}
            )
        )


if __name__ == "__main__":
    unittest.main()
