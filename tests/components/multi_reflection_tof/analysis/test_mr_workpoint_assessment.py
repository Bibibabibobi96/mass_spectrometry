from pathlib import Path
import json
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import copy
import sys
import hashlib


REPO_ROOT = Path(__file__).resolve().parents[4]
ARTIFACT_SUPPORT = REPO_ROOT / "src/msplatform/execution/resources/run_artifact_support.ps1"
RUNNER = Path(__file__).resolve().parents[4] / "src/msplatform/applications/resources" / "mr_workpoint_assessment.ps1"


def _bind_gate_fixture(root):
    outputs = [dict(path=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest())
               for path in (root/'results').glob('*.json')]
    (root/'run_manifest.json').write_text(json.dumps(dict(project='instrument_assembly', mode='oa_mr', status='success', outputs=outputs)), encoding='utf-8')


def _write_current_screening_materialization(root, value):
    from msplatform.io.manifest_records import file_record

    result = root / "results"
    result.mkdir(exist_ok=True)
    materialization = result / "two_prism_trial_materialization.json"
    materialization.write_text(json.dumps(dict(schema_version=1, role="mrtof_finite_3d_two_prism_voltage_trial",
        status="materialized", **value)), encoding="utf-8")
    config = root / "run_config.json"
    identity = dict(schema_version=1, run_id=root.name, project="instrument_assembly", mode="oa_mr")
    config.write_text(json.dumps(dict(**identity, inputs={}, parameters={})), encoding="utf-8")
    manifest = root / "run_manifest.json"
    manifest.write_text(json.dumps(dict(**identity, role="simulation_run_manifest", status="success",
        run_config=file_record(config), inputs=dict(trial_materialization=file_record(materialization)),
        outputs=[file_record(p) for p in result.glob("*.json") if p != materialization])), encoding="utf-8")
    return materialization


class MrWorkpointAssessmentTests(unittest.TestCase):
    def test_inherit_source_uses_verified_release_and_preserves_sampling(self):
        from msplatform.applications import mr_screening_admission as admission
        from msplatform.assembly.models.oa_mr_flight import _single_center_source_state
        materialization = dict(source_particle_count=1, source_position_project_mm=[0., 3., 4.],
            source_direction_project=[0., 1., 0.], particle_mass_th=524., charge_state=1,
            source_slow_kinetic_energy_per_charge_v=2., source_time_of_birth_us=7.)
        _, release = _single_center_source_state(materialization)
        definition = dict(source_y_offset_mm=3., position_radius_mm=.2,
            kinetic_energy_full_width_ev=.1, angular_full_width_deg=.3, seed=5)
        original = copy.deepcopy(definition)
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root/'results').mkdir()
            observation = root/'results/two_prism_trial_observation.json'
            observation.write_text(json.dumps(dict(source_release_state=release)))
            _write_current_screening_materialization(root, materialization)
            with patch('msplatform.applications.mr_workpoint_observation.read_trial_observation',
                       return_value=dict(frozen_problem={}, manifest_sha256='verified')) as verified:
                result = admission.inherit_center_source(dict(manifest=str(root/'run_manifest.json'), definition=definition))
                verified.assert_called_once_with(root/'run_manifest.json')
            self.assertEqual(definition, original)
            for key, value in original.items():
                self.assertEqual(result['definition'][key], value)
            self.assertEqual(result['source_release_state'], release)
            self.assertEqual(result['definition']['common_time_of_birth_us'], 7.)
            with patch('msplatform.applications.mr_workpoint_observation.read_trial_observation',
                       return_value=dict(frozen_problem=dict(source_center_projection=dict(source_release_state=release)),
                                         manifest_sha256='verified')), \
                 patch('msplatform.assembly.models.oa_mr_flight._single_center_source_state',
                       side_effect=AssertionError('selected centre must not be rederived')):
                selected = admission.inherit_center_source(dict(manifest=str(root/'run_manifest.json'), definition=definition))
                self.assertEqual(selected['source_release_state'], release)
            observation.write_text(json.dumps(dict(source_release_state=dict(release, time_us=8.))))
            _write_current_screening_materialization(root, materialization)
            with patch('msplatform.applications.mr_workpoint_observation.read_trial_observation',
                       return_value=dict(frozen_problem={}, manifest_sha256='verified')):
                with self.assertRaisesRegex(ValueError, 'release differs'):
                    admission.inherit_center_source(dict(manifest=str(root/'run_manifest.json'), definition=definition))
            with patch('msplatform.applications.mr_workpoint_observation.read_trial_observation',
                       side_effect=ValueError('hash mismatch')), patch.object(admission, 'manifest_output') as output:
                with self.assertRaisesRegex(ValueError, 'hash mismatch'):
                    admission.inherit_center_source(dict(manifest=str(root/'run_manifest.json'), definition=definition))
                output.assert_not_called()

    def test_exact_focus_reader_preserves_observed_and_missing_pair(self):
        from msplatform.applications.oa_mr_timing import read_detector_focus_sample
        from msplatform.io.manifest_records import file_record
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "timing.json"
            value = dict(schema_version=1, role="mrtof_source_z_energy_timing_diagnostic",
                         status="candidate_diagnostic", cohort=dict(particle_count=3, detector_hit_count=3),
                         terminal_plane_diagnostic=dict(detector_plane=dict(absolute_time=dict(median=10., fwhm=.1))),
                         controlled_detector_focus=dict(status="observed", particle_ids=[1, 3], dt_d_initial_z_us_per_mm=.25))
            for unavailable in (False, True):
                if unavailable:
                    value["controlled_detector_focus"] = dict(status="unavailable", particle_ids=[1, 3],
                        reason="one_or_both_controlled_z_particles_did_not_reach_detector")
                path.write_text(json.dumps(value))
                original = path.read_bytes()
                record = file_record(path)
                sample = read_detector_focus_sample(record)
                self.assertEqual(sample["available"], not unavailable)
                self.assertEqual(sample["slope_us_per_mm"], None if unavailable else .25)
                self.assertEqual(path.read_bytes(), original)
                with self.assertRaises(AssertionError):
                    read_detector_focus_sample(dict(record, sha256="0" * 64))
            value["role"] = "foreign"
            path.write_text(json.dumps(value))
            with self.assertRaisesRegex(ValueError, "identity"):
                read_detector_focus_sample(file_record(path))
            value["role"] = "mrtof_source_z_energy_timing_diagnostic"
            del value["controlled_detector_focus"]
            path.write_text(json.dumps(value))
            with self.assertRaisesRegex(ValueError, "controlled"):
                read_detector_focus_sample(file_record(path))

    def test_recorded_screening_result_requires_bound_bytes_and_remains_read_only(self):
        from msplatform.applications import mr_screening_admission as admission
        with TemporaryDirectory() as temporary:
            run = Path(temporary)
            (run / 'results').mkdir()
            result_path = run / 'results/bunch_screening_result.json'
            result_path.write_text(json.dumps({'status': 'hard_stop', 'purpose': 'focus_z'}))
            manifest = run / 'run_manifest.json'
            manifest.write_text(json.dumps({'outputs': [{'path': str(result_path),
                'sha256': hashlib.sha256(result_path.read_bytes()).hexdigest()}]}))
            before = {path: path.read_bytes() for path in (manifest, result_path)}
            with patch.object(admission, 'verify_run_manifest') as verify:
                self.assertEqual(admission.read_screening_result(run)['status'], 'hard_stop')
                self.assertEqual({path: path.read_bytes() for path in before}, before)
                self.assertEqual(verify.call_args.kwargs['require_status'], 'success')
                result_path.write_text('{"status":"complete"}')
                with self.assertRaisesRegex(ValueError, 'missing or changed'):
                    admission.read_screening_result(run)

    def test_recorded_screening_scopes_retain_count_purpose_and_parent_sequence(self):
        from msplatform.applications import mr_screening_admission as admission
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            cohort = root / 'cohort'
            cohort.mkdir()
            manifest = cohort / 'run_manifest.json'
            manifest.write_text(json.dumps({'project': 'instrument_assembly', 'mode': 'oa_mr'}))
            request = dict(run=str(root), scope='envelope', static_field_mode=False,
                source_states_sha256='original-parent')
            for count, purpose, scope in ((3, 'focus_z', 'focus_only_n3'),
                    (13, 'controlled_aberration', 'controlled_envelope_n13'),
                    (100, 'candidate_bunch_metrics', 'complete_n100_formal_volume')):
                (cohort / 'summary.json').write_text(json.dumps({'source_particle_count': count,
                    'source_cohort': {'selection': {'parent_particle_states_sha256': 'original-parent'}}}))
                output = dict(status='complete', purpose=purpose, cohort_run_manifest=str(manifest))
                with patch.object(admission, 'read_screening_result', return_value=output), \
                        patch.object(admission, 'validate_screening_evidence_binding'), \
                        patch.object(admission, 'verify_run_manifest') as verify:
                    evidence = admission.read_screening_evidence(request)
                    self.assertEqual(evidence['evidence_scope'], scope)
                    self.assertEqual(evidence['envelope_available'], count in {13, 100})
                    verify.assert_called_once()
                    with self.assertRaisesRegex(ValueError, 'current frozen source sequence'):
                        admission.read_screening_evidence(dict(request, source_states_sha256='other'))
                    output['purpose'] = 'wrong-purpose'
                    with self.assertRaisesRegex(ValueError, 'diagnostic'):
                        admission.read_screening_evidence(request)
                    output['purpose'] = purpose
                    if count != 100:
                        with self.assertRaisesRegex(ValueError, 'Formal.*N=100'):
                            admission.read_screening_evidence(dict(request, scope='formal'))
                    if count != 3:
                        with self.assertRaisesRegex(ValueError, 'Focus.*N=3'):
                            admission.read_screening_evidence(dict(request, scope='focus'))

    def test_static_screening_materialization_is_manifest_bound_not_a_conventional_path(self):
        from msplatform.applications import mr_screening_admission as admission

        with TemporaryDirectory() as temporary:
            run = Path(temporary).resolve()
            cohort = run / "cohort"
            cohort.mkdir()
            path = _write_current_screening_materialization(cohort, dict(field_binding=dict(path="admitted-field")))
            (cohort / "summary.json").write_text(json.dumps(dict(source_particle_count=3)), encoding="utf-8")
            manifest = cohort / "run_manifest.json"
            result = dict(status="complete", purpose="focus_z", cohort_run_manifest=str(manifest))
            request = dict(run=str(run), scope="focus", static_field_mode=True)
            with (patch.object(admission, "read_screening_result", return_value=result),
                  patch.object(admission, "validate_screening_evidence_binding")):
                self.assertEqual(admission.read_screening_evidence(request)["field_binding"], "admitted-field")
                self.assertTrue(path.is_file())
                original = json.loads(manifest.read_bytes())
                bad = dict(original, inputs={}, outputs=[original["inputs"]["trial_materialization"]])
                manifest.write_text(json.dumps(bad), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "inputs.trial_materialization"):
                    admission.read_screening_evidence(request)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 is required")
    def test_off_checkout_launch_uses_installed_resources_and_fails_before_native_work(self):
        import os

        source = RUNNER.read_text(encoding="utf-8-sig")
        self.assertIn("[Parameter(Mandatory)][string]$WorkspaceRoot", source)
        self.assertIn("[Parameter(Mandatory)][string]$ArtifactRoot", source)
        self.assertIn("[Parameter(Mandatory)][string]$PythonExe", source)
        self.assertIn("[Parameter(Mandatory)][string]$PackagePath", source)
        self.assertNotIn("PYTHONPATH", source)
        self.assertNotIn("SIMULATION_PYTHON_EXE", source)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            request = root / "request.json"
            request.write_text(json.dumps({"role": "unsupported_fixture"}), encoding="utf-8")
            foreign = root / "foreign/msplatform"
            foreign.mkdir(parents=True)
            (foreign / "__init__.py").write_text("raise RuntimeError('foreign PYTHONPATH loaded')\n", encoding="utf-8")
            command = [
                shutil.which("pwsh"), "-NoProfile", "-NonInteractive", "-File", str(RUNNER),
                "-WorkspaceRoot", str(root), "-ArtifactRoot", str(root / "artifacts"),
                "-PythonExe", sys.executable, "-PackagePath", str(root / "package.json"),
                "-GeometryReviewRunPath", "geometry",
                "-MirrorRunPath", "mirror", "-StripeRunPath", "stripe",
                "-AcceleratorProviderReceiptPath", "provider", "-CompositionPlanPath", "plan",
                "-QualifiedWorkpointRunPath", "qualified", "-SourceDefinitionPath", "source",
                "-AcceleratorYAnchorMm", "-55", "-FieldProviderRequestPath", str(request),
                "-CenterSourceReceiptPath", "center",
            ]
            result = subprocess.run(
                command, cwd=root, env=dict(os.environ, PYTHONPATH=str(root / "foreign")),
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, check=False,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Unsupported static field provider request role", result.stdout + result.stderr)
            self.assertFalse((root / "artifacts").exists())

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 is required")
    def test_host_context_uses_shared_ledger_independent_of_payload_and_preserves_override(self):
        import os

        source = RUNNER.read_text(encoding="utf-8-sig")
        start = source.index("$executionResources=Join-Path $packageRoot 'execution/resources'")
        block = source[start:source.index("\n$staticFieldMode=", start)]
        with TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = root / "repo"
            workspace.mkdir()
            support = REPO_ROOT / "src/msplatform/execution/resources/run_artifact_support.ps1"
            quote = lambda value: "'" + str(value).replace("'", "''") + "'"
            default_ledger = root / "artifacts/platform/host_resources.sqlite3"
            for name, payload, override in (
                ("payload-a", root / "payload-a", None),
                ("payload-b", root / "payload-b", None),
                ("override", root / "payload-c", root / "explicit/shared.sqlite3"),
            ):
                with self.subTest(name=name):
                    script = (
                        "Set-StrictMode -Version Latest;$ErrorActionPreference='Stop';"
                        f". {quote(support)};$workspaceRoot={quote(workspace)};"
                        f"$artifactWorkspaceRoot={quote(payload)};$python={quote(sys.executable)};"
                        f"$packageRoot={quote(REPO_ROOT / 'src/msplatform')};"
                        f"$executionResources={quote(support.parent)};\n"
                        + block
                        + "\n$hostContext|ConvertTo-Json -Compress"
                    )
                    environment = dict(os.environ)
                    environment.pop("MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH", None)
                    if override is not None:
                        environment["MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH"] = str(override)
                    completed = subprocess.run(
                        [shutil.which("pwsh"), "-NoProfile", "-NonInteractive", "-Command", script],
                        cwd=root, env=environment, capture_output=True, text=True,
                        encoding="utf-8", errors="replace", timeout=30, check=False,
                    )
                    self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
                    context = json.loads(completed.stdout.splitlines()[-1])
                    self.assertEqual(Path(context["host_state_path"]), (override or default_ledger).resolve())
                    self.assertEqual(Path(context["workspace"]), workspace.resolve())
                    self.assertEqual(Path(context["python_executable"]), Path(sys.executable).resolve())

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 is required")
    def test_actual_root_feedback_keeps_one_request_and_matching_best_identity(self):
        source = RUNNER.read_text(encoding="utf-8-sig")
        helpers = ""
        for name in ("Invoke-ProjectPython", "Invoke-CandidatePolicyRequest", "Read-CenterWorkpointGate"):
            start = source.index("function " + name + " {")
            helpers += source[start:source.index("\nfunction ", start+1)] + "\n"

        helpers = helpers.replace("  return (Invoke-ProjectPython", "  $script:calls++;return (Invoke-ProjectPython")
        start = source.index("    $candidateEnvelopeAvailable=[bool]$focused.envelope_available")
        block = source[start:source.index("    if(-not$candidateCenterGate.passed)", start)]
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "results").mkdir()
            names = ["P1_P2_positive_mirror_turn_y_mm", "P1_P2_P2_shield_low_field_angle_degrees",
                     "Stripe_slow_turn_y_minus_L_mm", "Stripe_target_phase_y_minus_origin_mm"]
            (root / "results/two_prism_trial_observation.json").write_text(json.dumps({
                "center_particle_workpoint_validation": {"status": "observed",
                    "physical_acceptance_residuals": dict.fromkeys(names, 0.)}}), encoding="utf-8")
            _bind_gate_fixture(root)
            contract = {"downstream_fixed_grid_workpoint_profile": {"automatic_iteration": {
                "acceptance_tolerances": dict.fromkeys(names, .1)}}}
            script = ("param($Root,$Repo,$Python)\n$ErrorActionPreference='Stop';Set-StrictMode -Version Latest\n"
                      + "$repoRoot=$Repo;$python=$Python;$analysisModule='msplatform.applications.oa_mr_timing'\n"
                      + helpers + "$calls=0\n" + ("$focusContract='" + json.dumps(contract) + "'|ConvertFrom-Json -AsHashtable\n")
                      + "$minimumMassResolution=100000.;$sourceZSpanMm=1.;$bestFocusMetric=[double]::PositiveInfinity;$focusIterations=@()\n"
                      + "$rootFocusResult=@{half_span_percent=20};$rootAttempt=0\n"
                      + "foreach($slope in @(.004,.004,.003)){\n$rootAttempt++\n"
                      + "$sample=@{median_tof_us=800.;slope_us_per_mm=$slope;detector_hits=3}\n"
                      + "$focused=@{result=@{cohort_run_manifest=(Join-Path $Root 'run_manifest.json')};envelope_available=$true;particle_count=13;evidence_scope='controlled';identity=$rootAttempt}\n"
                      + "$rootCoordinate=$rootAttempt;$rootDiagnostic=\"diag-$rootAttempt\";$rootFocusDiagnostic=\"focus-$rootAttempt\";$rootVariation=\"variation-$rootAttempt\"\n"
                      + "$workpointRun=\"work-$rootAttempt\";$workpointManifest=\"manifest-$rootAttempt\";$handoff=@{id=$rootAttempt}\n"
                      + "$focusContractPath=\"contract-$rootAttempt\";$qualifiedCenterSeedManifest=\"seed-$rootAttempt\"\n"
                      + block + "if($candidateCenterGate.Contains('focus')){throw 'transport feedback leaked into scientific gate'}\n}\n"
                      + "@{calls=$calls;iterations=$focusIterations.Count;best=$bestFocused.identity;variation=$bestRootVariation;work=$bestWorkpointRun;seed=$bestQualifiedCenterSeedManifest;metric=$bestFocusMetric}|ConvertTo-Json -Compress\n")
            path = root / "runner.ps1"
            path.write_text(script, encoding="utf-8", newline="\n")
            result = subprocess.run(["pwsh", "-NoProfile", "-File", str(path), str(root), str(REPO_ROOT), sys.executable],
                                    cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(json.loads(result.stdout), dict(calls=3, iterations=3, best=3,
                variation="variation-3", work="work-3", seed="seed-3", metric=.003))

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 is required")
    def test_actual_resolution_guard_accepts_only_current_matching_method(self):
        source = RUNNER.read_text(encoding="utf-8-sig")
        start = source.index("  if($rootComparison.peak_method_id")
        end = source.index("  $measuredResolution=", start)
        guard = source[start:end]
        for method, contract_method in (("common_gaussian_kde_time_v2", "common_gaussian_kde_time_v2"),
                                        ("common_gaussian_kde_time_v1", "common_gaussian_kde_time_v1"),
                                        ("unknown", "unknown"),
                                        ("common_gaussian_kde_time_v2", "common_gaussian_kde_time_v1")):
            script = ("$ErrorActionPreference='Stop';$rootComparison=@{peak_method_id='" + method
                      + "';peak_analysis_contract=@{method_id='" + contract_method + "'}};" + guard)
            with self.subTest(method=method, contract_method=contract_method):
                result = subprocess.run(["pwsh", "-NoProfile", "-Command", script], cwd=REPO_ROOT,
                                        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
                self.assertEqual(result.returncode == 0, method == contract_method == "common_gaussian_kde_time_v2",
                                 result.stdout + result.stderr)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 is required")
    def test_static_center_source_projection_verifies_consumed_records_not_unused_pa(self):
        run = REPO_ROOT.parent/"artifacts/projects/parallel_mirror_dual_stripe_mr_tof/runs/20261014_064108__sim__simion__converging-joint-ps-workpoint__r02-stage-020"
        if not (run/"run_manifest.json").exists():
            self.skipTest("sealed local centre evidence is unavailable")
        manifest = json.loads((run/"run_manifest.json").read_text())
        source = RUNNER.read_text(encoding="utf-8-sig")
        helpers = ""
        for name, owner in (("Assert-Manifest", source),
                            ("Get-ManifestOutputPath", ARTIFACT_SUPPORT.read_text(encoding="utf-8-sig"))):
            start = owner.index(f"function {name} {{")
            helpers += owner[start:owner.index("\nfunction ", start+1)]+"\n"
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for change in (None, "missing", "hash"):
                with self.subTest(change=change):
                    document = copy.deepcopy(manifest)
                    document["project"] = "multi_reflection_tof"
                    config = json.loads((run / "run_config.json").read_text(encoding="utf-8-sig"))
                    config["project"] = "multi_reflection_tof"
                    config_path = root / "run_config.json"
                    config_path.write_text(json.dumps(config), encoding="utf-8")
                    document["run_config"] = dict(document["run_config"], path=str(config_path),
                        bytes=config_path.stat().st_size, sha256=hashlib.sha256(config_path.read_bytes()).hexdigest())
                    document["inputs"]["native_global_fallback_pa"]["sha256"] = "unused-invalid-hash"
                    if change == "missing":
                        del document["inputs"]["bunch_source_receipt"]
                    elif change == "hash":
                        document["inputs"]["bunch_source_receipt"]["sha256"] = "changed-required-hash"
                    (root/"run_manifest.json").write_text(json.dumps(document))
                    script = ("param($Repo,$Root,$Python)\nSet-StrictMode -Version Latest;$ErrorActionPreference='Stop';"
                              "$repoRoot=$Repo;$python=$Python;$project='multi_reflection_tof';\n"+helpers+
                              "Assert-Manifest -RunPath $Root -Status success -Mode finite_3d_two_prism_voltage_trial -StaticCenterSourceProjection\n")
                    path = root/"verify.ps1"
                    path.write_text(script)
                    result = subprocess.run(["pwsh", "-NoProfile", "-File", str(path), str(REPO_ROOT), str(root), sys.executable],
                                            cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
                    if change is None:
                        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
                        self.assertIn("SCOPE=consumer_projection", result.stdout)
                    else:
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn("bunch_source_receipt", result.stderr)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 is required")
    def test_native_binding_omits_absent_optional_argv_under_real_parameter_validation(self):
        source = RUNNER.read_text(encoding="utf-8-sig")
        start = source.index("function Assert-NativeStaticFieldBinding {")
        helper = source[start:source.index("\nfunction ", start+1)]
        script = "Set-StrictMode -Version Latest;$ErrorActionPreference='Stop';"+helper+"\n"+r'''
$FieldProviderRequestPath='request';$mirrorReferenceTrialManifest='reference';$script:calls=@()
function Invoke-ProjectPython {param([Parameter(Mandatory)][string[]]$Arguments) $script:calls+=,@($Arguments)}
$base=@{BindingPath='binding';Voltages=@(-27.,0.,190.,-190.);Variation='variation';ContractPath='contract'}
Assert-NativeStaticFieldBinding @base
Assert-NativeStaticFieldBinding @base -NumericalContractPath 'numerics'
Assert-NativeStaticFieldBinding @base -NumericalContractPath 'numerics' -CenterMaterializationPath 'centre'
$counts=@($calls|ForEach-Object{$_.Count});if(($counts-join',')-ne'10,11,12'){throw 'Optional argv positional layout changed'}
if(@($calls|ForEach-Object{$_}|Where-Object{$_-eq''}).Count){throw 'Empty optional argument reached Python wrapper'}
$caught='';try{Assert-NativeStaticFieldBinding @base -CenterMaterializationPath 'centre'}catch{$caught=$_.Exception.Message}
if($caught-notlike'*frozen numerical contract*'){throw 'Centre projection omitted its required numerical authority'}
'NATIVE_OPTIONAL_ARGV=PASS'
'''
        result = subprocess.run(["pwsh", "-NoProfile", "-Command", script], cwd=REPO_ROOT,
                                capture_output=True, text=True, encoding="utf-8", timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        self.assertIn("NATIVE_OPTIONAL_ARGV=PASS", result.stdout)

    def test_current_native_admission_transport_preserves_optional_order(self):
        from msplatform.applications import mr_screening_admission as admission
        values = [-27, 0, 190, -190]
        for extra in ([], ["numerics"], ["numerics", "centre"]):
            with self.subTest(extra=extra), patch.object(sys, "argv", ["admission", "requested-field",
                    "binding", "request", json.dumps(values), "variation", "contract", "reference", *extra]), \
                    patch.object(admission, "validate_native_requested_field") as validate:
                admission.main()
                validate.assert_called_once_with(Path("binding"), Path("request"), values,
                                                 "variation", "contract", "reference", *extra)
        with patch.object(sys, "argv", ["admission", "storage-projection", "centre", "request"]), \
                patch.object(admission, "validate_native_storage_projection") as validate:
            admission.main()
            validate.assert_called_once_with(Path("centre"), Path("request"))

    def test_current_storage_admission_preserves_full_source_and_centre_projection(self):
        from msplatform.applications import mr_screening_admission as admission
        materialization = {"field_binding": {"path": "centre"}, "source_position_project_mm": [0, 0, 0]}
        source = {"manifest": "parent", "geometry": {"shape": "same"}, "authority": {"v": 1}}
        actual = copy.deepcopy(source)
        for change in (None, "thin-source", "parent", "geometry", "voltage", "operator"):
            with self.subTest(change=change):
                full = copy.deepcopy(source)
                request = {"source_binding_path": "source", "source_field_manifest": "parent"}
                if change == "thin-source": full["consumer_view"] = {"kind": "centre"}
                if change == "parent": request["source_field_manifest"] = "foreign"
                if change == "geometry": full["geometry"] = {"shape": "other"}
                if change == "voltage": full["authority"] = {"v": 2}
                with patch.object(admission, "read", side_effect=[materialization, request]), \
                        patch.object(admission, "load_binding", side_effect=[actual, full]), \
                        patch.object(admission, "native_workpoint_field_problem", side_effect=["same", "other" if change == "operator" else "same"]) as problem:
                    if change:
                        with self.assertRaises(ValueError):
                            admission.validate_native_storage_projection(Path("materialization"), Path("request"))
                    else:
                        admission.validate_native_storage_projection(Path("materialization"), Path("request"))
                        self.assertEqual(problem.call_args_list, [
                            unittest.mock.call(actual, materialization, canonical_consumer_layout=True),
                            unittest.mock.call(full, materialization)])

    def test_native_center_storage_projection_accepts_actual_full_field_and_rejects_changes(self):
        from msplatform.applications.static_field_binding import load_binding
        runs = REPO_ROOT.parent/"artifacts/projects/parallel_mirror_dual_stripe_mr_tof/runs"
        materialization_path = runs/"20261014_064108__sim__simion__converging-joint-ps-workpoint__r02-stage-020/results/two_prism_trial_materialization.json"
        binding_path = runs/"20261014_073134__build__simion__converging-joint-full-field/results/field_binding.json"
        if not materialization_path.exists() or not binding_path.exists():
            self.skipTest("sealed local converging centre/full-field evidence is unavailable")
        materialization = json.loads(materialization_path.read_text())
        historical_field = runs / "20261014_064108__sim__simion__converging-joint-ps-workpoint__r02-stage-020-field"
        if (historical_field / "solver_review_retirement_receipt.json").exists():
            from msplatform.execution.solver_review_retirement import verify_retirement
            # Only this known optional historical asset may be absent after its
            # owner-approved retirement; malformed evidence must still fail.
            self.assertEqual(Path(materialization["field_binding"]["manifest"]).resolve().parent,
                             historical_field.resolve())
            verify_retirement(historical_field)
            self.skipTest("historical centre PA publicly retired; synthetic storage projection coverage remains in "
                          "test_downstream_fixed_grid_workpoint.test_center_storage_projection_preserves_original_problem_without_pa_reads")
        actual = load_binding(Path(materialization["field_binding"]["path"]))
        full = load_binding(binding_path)
        from msplatform.applications.mr_screening_admission import validate_native_storage_projection
        with TemporaryDirectory() as directory:
            request = Path(directory)/"request.json"
            request.write_text(json.dumps({"source_binding_path": str(binding_path), "source_field_manifest": full["manifest"]}))
            for change in (None, "geometry", "grid", "voltage", "thin"):
                with self.subTest(change=change):
                    candidate = copy.deepcopy(full)
                    if change == "geometry":
                        candidate["geometry"]["mirror_convergence_transform"]["angle_deg"] += .001
                    elif change == "grid":
                        candidate["grid"]["pitch_mm"][1] += .01
                    elif change == "voltage":
                        candidate["authority"]["analyzer_electrode_voltages_v"][10] += .01
                    elif change == "thin":
                        candidate["consumer_view"] = actual["consumer_view"]
                    with patch("sys.argv", ["projection", str(materialization_path), str(request)]), \
                         patch("msplatform.applications.mr_screening_admission.load_binding",
                               side_effect=[actual, candidate]):
                        if change is None:
                            validate_native_storage_projection(materialization_path, request)
                        else:
                            with self.assertRaises(ValueError):
                                validate_native_storage_projection(materialization_path, request)
            from msplatform.applications.mr_screening_admission import validate_native_requested_field
            wrong = copy.deepcopy(materialization)
            wrong["field_binding"]["path"] = str(binding_path)
            wrong_path = Path(directory)/"wrong-centre.json"
            wrong_path.write_text(json.dumps(wrong))
            argv = ["native", materialization["field_binding"]["path"], str(request),
                    json.dumps([*materialization["stripe_biases_v"], *materialization["prism_voltages_v"]]),
                    "", "", "", "", str(wrong_path)]
            with patch("sys.argv", argv), \
                 patch("msplatform.applications.mr_screening_admission.load_binding",
                       side_effect=[full, actual]), \
                 patch("msplatform.applications.mr_screening_admission.derive_reference_field_authority",
                       return_value=(actual["authority"], {})):
                with self.assertRaisesRegex(ValueError, "materialization binds another field"):
                    validate_native_requested_field(Path(argv[1]), Path(argv[2]), json.loads(argv[3]), *argv[4:])

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 is required")
    def test_center_gate_uses_frozen_clean_energy_target_and_preserves_legacy_angle(self):
        source = RUNNER.read_text(encoding="utf-8-sig")
        helper = source[source.index("function Read-CenterWorkpointGate {"):
                        source.index("function Get-QualifiedCenterSeedManifest {")]
        helper = helper[:helper.index("\nfunction ", 1)]
        for name in ("Invoke-ProjectPython", "Invoke-CandidatePolicyRequest"):
            start = source.index("function " + name + " {")
            helper += source[start:source.index("\nfunction ", start+1)]+"\n"

        helper = ("$repoRoot='" + str(REPO_ROOT).replace("'", "''") + "';$python='" + sys.executable.replace("'", "''")
                  + "';$analysisModule='msplatform.applications.oa_mr_timing'\n" + helper)
        names = ["P1_P2_positive_mirror_turn_y_mm", "P1_P2_P2_shield_low_field_angle_degrees",
                 "Stripe_slow_turn_y_minus_L_mm", "Stripe_target_phase_y_minus_origin_mm"]
        energy = "P1_P2_clean_phase_effective_slow_energy_error_per_charge_v"
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root/"results").mkdir()
            contract = {"downstream_fixed_grid_workpoint_profile": {"automatic_iteration": {
                "acceptance_tolerances": dict(zip(names, [.1, .01, .1, .1], strict=True))}}}
            target = {"mode": "converging_clean_phase_energy", "slow_energy_reference_per_charge_v": 5.374}
            for mode, angle, value, expected in [(False, .02, 0., False), (False, .005, 0., True),
                                                 (True, 1., .02, True), (True, 0., .06, False),
                                                 (True, 0., None, False)]:
                with self.subTest(mode=mode, angle=angle, energy=value):
                    authored = copy.deepcopy(contract)
                    if mode:
                        authored["prism_transport"] = {"handoff_target": target}
                    residuals = dict(zip(names, [0., angle, 0., 0.], strict=True))
                    if value is not None:
                        residuals[energy] = value
                    (root/"contract.json").write_text(json.dumps(authored))
                    (root/"results/two_prism_trial_observation.json").write_text(json.dumps({
                        "center_particle_workpoint_validation": {"status": "observed", "physical_acceptance_residuals": residuals}}))
                    (root/"results/two_prism_trial_materialization.json").write_text(json.dumps({
                        "prism_handoff_target": {**target, "energy_tolerance_per_charge_v": .05234301827428656}}))
                    _bind_gate_fixture(root)
                    script = root/"gate.ps1"
                    script.write_text("param($Root)\n$ErrorActionPreference='Stop';Set-StrictMode -Version Latest\n"+helper+
                        "\n$c=Get-Content (Join-Path $Root 'contract.json') -Raw|ConvertFrom-Json -AsHashtable\n"
                        "$g=Read-CenterWorkpointGate -ScreeningResult @{cohort_run_manifest=(Join-Path $Root 'run_manifest.json')} -ContractDocument $c\n"
                        "$g|ConvertTo-Json -Depth 20\n")
                    result = subprocess.run(["pwsh", "-NoProfile", "-File", str(script), str(root)],
                                            cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", timeout=20)
                    self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
                    gate = json.loads(result.stdout)
                    self.assertEqual(gate["passed"], expected)
                    if mode and not expected:
                        self.assertEqual(gate["failed"], [energy])

    def test_center_gate_rejects_unbound_observation_and_frozen_target_mismatch_read_only(self):
        from msplatform.applications import mr_screening_admission as admission
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root/'results').mkdir()
            observation = root/'results/two_prism_trial_observation.json'
            observation.write_text(json.dumps(dict(center_particle_workpoint_validation=dict(status='observed'))))
            materialization = _write_current_screening_materialization(root, dict(prism_handoff_target=dict(
                mode='converging_clean_phase_energy', slow_energy_reference_per_charge_v=6)))
            request = dict(result=dict(cohort_run_manifest=str(root/'run_manifest.json')),
                contract=dict(downstream_fixed_grid_workpoint_profile=dict(automatic_iteration=dict(acceptance_tolerances={})),
                    prism_transport=dict(handoff_target=dict(mode='converging_clean_phase_energy',
                        slow_energy_reference_per_charge_v=5))))
            before = {path: path.read_bytes() for path in root.rglob('*') if path.is_file()}
            with self.assertRaisesRegex(ValueError, 'handoff authority differs'):
                admission.read_center_workpoint_gate(request)
            self.assertEqual({path: path.read_bytes() for path in before}, before)
            materialization.write_text("{}")
            with self.assertRaises((ValueError, AssertionError)):
                admission.read_center_workpoint_gate(request)
            materialization.write_bytes(before[materialization])
            observation.write_text('{}')
            changed = {path: path.read_bytes() for path in before}
            with self.assertRaisesRegex(ValueError, 'missing or changed'):
                admission.read_center_workpoint_gate(request)
            self.assertEqual({path: path.read_bytes() for path in changed}, changed)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 is required")
    def test_actual_probe_and_reclosed_blocks_use_python_anchor_relative_step(self):
        source = RUNNER.read_text(encoding="utf-8-sig")
        probe = source[source.index("$failureStage='te1_probe'"):
                       source.index("  if($ProbeScreeningRunPath){")]
        remeasure = source[source.index("      $remeasureVariation=Join-Path"):
                           source.index("      $remeasured=if(")]
        with TemporaryDirectory() as directory:
            root = Path(directory)
            documents = {
                "reference.json": {
                    "schema_version": 1, "role": "mrtof_terminal_time_mirror_voltage_variation",
                    "status": "screening_candidate_materialized", "mode": "TE1", "coordinate": 1.0,
                    "qualification": "diagnostic_only__complete_3d_detector_response_pending",
                    "base_mirror_voltages_v": [0, -10, -20, 30, 40],
                    "target_mirror_voltages_v": [0, -9, -22, 33, 44],
                    "voltage_delta_v": [1, -2, 3, 4],
                },
                "period.json": {"simion_normalized_period_slopes_per_v": [0, 0, 0],
                                "energy_centers_ev": [100, 200, 300]},
                "correction.json": {"updated_local_slope_jacobian_per_v2": [[1e-8, 0, 0, 0]] * 3},
                "contract.json": {
                    "downstream_fixed_grid_workpoint_profile": {
                        "jacobian_relative_step_tiers": {"fine": 0.0005}},
                    "mirror": {"theory_requirements": {"l0_acceptance_budget": {
                        "minimum_mass_resolution": 100000, "mirror_time_width_fraction": 1}}},
                },
            }
            for name, document in documents.items():
                (root / name).write_text(json.dumps(document), encoding="utf-8")
            quote = lambda value: "'" + str(value).replace("'", "''") + "'"
            script = (
                "$ErrorActionPreference='Stop';Set-StrictMode -Version Latest;"
                + f"$fixture={quote(root)};$python={quote(sys.executable)};"
                + "$package=@{result_dir=$fixture};$baselineCoordinate=-22.894154431673797;"
                + "$te1Reference=Join-Path $fixture 'reference.json';"
                + "$mirrorPeriod=Join-Path $fixture 'period.json';"
                + "$mirrorCorrection=Join-Path $fixture 'correction.json';"
                + "$focusContractPath=Join-Path $fixture 'contract.json';"
                + "$analysisModule='msplatform.applications.oa_mr_timing';"
                + "function Invoke-ProjectPython {param([string[]]$Arguments) & $python @Arguments;"
                + "if($LASTEXITCODE-ne0){throw 'Python materialization failed'}};"
                + probe
                + "$rootCoordinate=-25.;$reclosureCount=1;$rootVariations=@();"
                + remeasure
                + "@{probe=$probeVariationData;remeasure=$remeasureVariationData}|ConvertTo-Json -Depth 15 -Compress"
            )
            completed = subprocess.run(
                ["pwsh", "-NoProfile", "-NonInteractive", "-Command", script],
                cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", timeout=30,
            )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = json.loads(completed.stdout.splitlines()[-1])
        direction = [1, -2, 3, 4]
        for kind, anchor in (("probe", -22.894154431673797), ("remeasure", -25.0)):
            with self.subTest(kind=kind):
                variation = result[kind]
                self.assertLess(variation["coordinate"], anchor)
                current = [v + anchor * d for v, d in
                           zip(variation["base_mirror_voltages_v"][1:], direction, strict=True)]
                relative = [abs((target - start) / start) for target, start in
                            zip(variation["target_mirror_voltages_v"][1:], current, strict=True)]
                self.assertAlmostEqual(max(relative), 0.0005, places=14)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 is required")
    def test_diagnostic_reuses_only_verified_bound_standard_output(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            flight = root / "flight"
            (flight / "results").mkdir(parents=True)
            (flight / "results/two_prism_trial_observation.json").write_text(json.dumps({
                "cohort_analysis": {"expected_particle_count": 4}}), encoding="utf-8")
            report = flight / "source_z_energy_timing_diagnostic.json"
            report.write_text(json.dumps({"role": "mrtof_source_z_energy_timing_diagnostic",
                                          "status": "candidate_diagnostic"}), encoding="utf-8")
            digest = hashlib.sha256(report.read_bytes()).hexdigest()
            candidate = root / "candidate"
            for name in ("inputs", "results", "logs"):
                (candidate / name).mkdir(parents=True)
            (candidate / "run_config.json").write_text(json.dumps({"inputs": {}, "parameters": {}}), encoding="utf-8")
            (candidate / "summary.json").write_text("{}", encoding="utf-8")
            marker = root / "analysis-called.txt"
            mock_python = root / "mock-python.cmd"
            mock_python.write_text(
                "@echo off\r\n:again\r\nif \"%~1\"==\"\" exit /b 1\r\n"
                "if \"%~1\"==\"--output\" (\r\n"
                " echo {\"status\":\"candidate_diagnostic\",\"cohort\":{\"particle_count\":4}}> \"%~2\"\r\n"
                f" echo called> \"{marker}\"\r\n exit /b 0\r\n)\r\nshift\r\ngoto again\r\n",
                encoding="utf-8",
            )
            for case in ("reuse", "historical", "bad_hash", "duplicate", "failed"):
                with self.subTest(case=case):
                    marker.unlink(missing_ok=True)
                    record = {"path": str(report), "sha256": digest if case != "bad_hash" else "0" * 64}
                    outputs = [] if case == "historical" else [record]
                    if case == "duplicate":
                        outputs.append(record)
                    manifest = flight / "run_manifest.json"
                    manifest.write_text(json.dumps({
                        "status": "failed" if case == "failed" else "success",
                        "project": "instrument_assembly", "mode": "oa_mr", "outputs": outputs,
                    }), encoding="utf-8")
                    quote = lambda value: "'" + str(value).replace("'", "''") + "'"
                    script = (
                        "$ErrorActionPreference='Stop';Set-StrictMode -Version Latest;"
                        + f"$path={quote(RUNNER)};$fixture={quote(root)};"
                        + "$tokens=$null;$errors=$null;$ast=[System.Management.Automation.Language.Parser]::ParseFile($path,[ref]$tokens,[ref]$errors);"
                        + f"$support=[System.Management.Automation.Language.Parser]::ParseFile({quote(ARTIFACT_SUPPORT)},[ref]$null,[ref]$null);"
                        + "$support.Find({param($n) $n-is[System.Management.Automation.Language.FunctionDefinitionAst]-and"
                        + "$n.Name-eq'Get-ManifestOutputPath'},$true)|ForEach-Object {Invoke-Expression $_.Extent.Text};"
                        + "$ast.Find({param($n) $n-is[System.Management.Automation.Language.FunctionDefinitionAst]-and"
                        + "$n.Name-eq'Invoke-Diagnostic'},$true)|ForEach-Object {Invoke-Expression $_.Extent.Text};"
                        + "function Protect-MrtofCandidateSourceRun {param($RunPath)};"
                        + "function Copy-VerifiedRunInput {param($Source,$Destination)Copy-Item -Force -LiteralPath $Source -Destination $Destination;return $Destination};"
                        + "function Write-RunJson {param($Path,$Depth,$Value)$Value|ConvertTo-Json -Depth $Depth|Set-Content -LiteralPath $Path};"
                        + "function New-StageRunId {param($Activity,$Scope,$Subject) 'historical-analysis'};"
                        + f"$python={quote(mock_python)};$analysisModule='fixture';$workspaceRoot={quote(root)};"
                        + f"$package=@{{input_dir={quote(candidate/'inputs')};result_dir={quote(candidate/'results')};"
                        + f"log_dir={quote(candidate/'logs')};run_config={quote(candidate/'run_config.json')};summary={quote(candidate/'summary.json')}}};"
                        + f"try{{$result=Invoke-Diagnostic -Stage fixture -FlightManifest {quote(manifest)};"
                        + f"$calls=if(Test-Path {quote(marker)}){{1}}else{{0}};@{{accepted=$true;path=$result;calls=$calls}}|ConvertTo-Json -Compress}}"
                        + f"catch{{$calls=if(Test-Path {quote(marker)}){{1}}else{{0}};@{{accepted=$false;reason=$_.Exception.Message;calls=$calls}}|ConvertTo-Json -Compress}}"
                    )
                    completed = subprocess.run(
                        ["pwsh", "-NoProfile", "-NonInteractive", "-Command", script],
                        cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
                    )
                    self.assertEqual(completed.returncode, 0, completed.stderr)
                    result = json.loads(completed.stdout.splitlines()[-1])
                    self.assertEqual(result["accepted"], case in ("reuse", "historical"), result)
                    self.assertEqual(result["calls"], 1 if case == "historical" else 0)
                    if case == "reuse":
                        self.assertEqual(Path(result["path"]), report)
                    elif case == "historical":
                        self.assertTrue(Path(result["path"]).is_file())
                        self.assertTrue(Path(result["path"]).is_relative_to(candidate / "results"))

    def test_diagnostic_source_radius_is_loaded_before_span_assignment(self) -> None:
        shell = shutil.which("pwsh")
        if shell is None:
            self.skipTest("PowerShell 7 is required for the production assignment regression")
        source = RUNNER.read_text(encoding="utf-8-sig")
        start = source.index("$sourceDefinitionData=Get-Content -LiteralPath $diagnosticSourceDefinition")
        statements = source[start:source.index("$minimumMassResolution=", start)]
        config = source[source.index("  $focusPolicy=Invoke-CandidatePolicyRequest"):source.index("  $mirrorAuthorityRun=")]
        helpers = ""
        for name in ("Invoke-ProjectPython", "Invoke-CandidatePolicyRequest"):
            start = source.index("function " + name + " {")
            helpers += source[start:source.index("\nfunction ", start+1)]+"\n"

        helpers += ("$repoRoot='" + str(REPO_ROOT).replace("'", "''") + "';$python='" + sys.executable.replace("'", "''")
                    + "';$analysisModule='msplatform.applications.oa_mr_timing'\n")
        with TemporaryDirectory() as temporary:
            definition = Path(temporary) / "source.json"
            definition.write_text(json.dumps({"position_radius_mm": 0.375}), encoding="utf-8")
            script = (
                "Set-StrictMode -Version Latest; $ErrorActionPreference='Stop'\n"
                + "$diagnosticSourceDefinition='" + str(definition).replace("'", "''") + "'\n"
                + helpers + statements + "$minimumMassResolution=100000.0\n" + config
                + "@{radius=$sourceDefinitionData.position_radius_mm;span=$sourceZSpanMm}|ConvertTo-Json -Compress"
            )
            completed = subprocess.run(
                [shell, "-NoProfile", "-NonInteractive", "-Command", script],
                cwd=REPO_ROOT,
                capture_output=True, text=True, encoding="utf-8", timeout=30, check=False,
            )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(json.loads(completed.stdout), {"radius": 0.375, "span": 0.75})

    def test_chain_reuses_existing_boundaries_in_physical_order(self) -> None:
        source = RUNNER.read_text(encoding="utf-8-sig")
        stages = [
            "Invoke-CandidateWorkpointChild -Arguments $arguments",
            "Publish-CandidateBunchSource",
            "-Stage 'baseline-envelope'",
            "Invoke-Diagnostic -Stage 'baseline-envelope'",
            "-Stage 'baseline'",
            "Invoke-Diagnostic -Stage 'baseline'",
            "'--baseline-coordinate',[string]$baselineCoordinate",
            "-Stage 'te1-probe'",
            "--first-diagnostic",
            "-Stage 'te1-root'",
            "--compare-baseline",
        ]
        main_chain = source[source.index("$failureStage='n1_workpoint'"):]
        positions = [main_chain.index(stage) for stage in stages]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("-Geometry (Join-Path $workpointRun 'inputs\\contract.json')", source)
        self.assertIn("source_selection='controlled_n13_diagnostic_and_independent_pure_volume_n100'", source)
        self.assertIn("[ValidateSet(3,13,100)][int]$ParticleCount=100", source)
        self.assertNotIn("[Parameter(Mandatory)][string]$Te1ReferencePath", source)
        self.assertIn("--build-te1-reference", source)

    def test_n1_and_common_cohort_share_the_resolved_condition_center(self) -> None:
        source = RUNNER.read_text(encoding="utf-8-sig")
        self.assertIn("$seedManifestPath=$qualifiedCenterSeedManifest", source)
        self.assertNotIn("results\\workpoint_bootstrap.json", source)
        self.assertIn(
            "$sourceYOffsetMm=[double]$providerProjection.required_source_y_offset_from_accelerator_axis_mm",
            source,
        )
        self.assertIn("$sourceDefinitionData.source_y_offset_mm=$sourceYOffsetMm", source)
        self.assertIn("auto_matched_to_current_oa_then_qualified_n1", source)
        self.assertNotIn(
            "Source-definition y offset differs from the current accelerator provider authority",
            source,
        )
        self.assertIn("AcceleratorSourceYOffsetMm=$sourceYOffsetMm", source)
        self.assertIn("'inherit-source'", source)
        self.assertIn("$n1Source.kinetic_energy_ev", source)
        self.assertIn("$sourceDefinitionData=$inheritedSource.definition", source)
        self.assertIn("Published diagnostic source does not share the current N=1 centre condition", source)
        self.assertIn("$publishedCenterState=$diagnosticIdentity.center", source)
        self.assertIn("'-m','msplatform.applications.mr_bunch_source','workpoint-center'", source)
        self.assertNotIn("$publishedCenterState=Import-Csv", source)
        self.assertIn("Diagnostic source particle 1 does not inherit the complete qualified N=1 release state", source)

    def test_published_workpoint_center_reads_actual_parquet_and_refuses_unbound_state(self):
        import math
        import os
        from msplatform.applications.mr_bunch_source import materialize_bunch_source
        from msplatform.io.manifest_records import file_record
        from tests.components.multi_reflection_tof.analysis.test_bunch_source_and_schedule import _focus_pair, _states

        shell = shutil.which("pwsh")
        if shell is None:
            self.skipTest("PowerShell 7 is required")
        extract = r"""
param($Runner,$Python,$Prefix,$Run,$Receipt)
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
$tokens=$null;$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($Runner,[ref]$tokens,[ref]$errors)
if($errors.Count){throw ($errors|Out-String)}
$read=$ast.Find({param($n)$n-is[Management.Automation.Language.FunctionDefinitionAst]-and$n.Name-eq'Read-VerifiedDiagnosticBunchCenter'},$true)
if($null-eq$read){throw 'Missing the actual published-bunch reader'}
Invoke-Expression $read.Extent.Text
function Invoke-ProjectPython {
  param([Parameter(Mandatory)][string[]]$Arguments)
  if($Arguments[0]-ne'-m'-or$Arguments[1]-ne'msplatform.applications.mr_bunch_source'){throw 'Not the installed bunch-source owner'}
  $code=(Get-Content -LiteralPath $Prefix -Raw)+[Environment]::NewLine+'import runpy,sys;runpy.run_module(sys.argv.pop(1),run_name="__main__")'
  $nativeArguments=$Arguments[1..($Arguments.Length-1)]
  & $Python -I -B -c $code @nativeArguments
  if($LASTEXITCODE-ne0){throw 'Fixture bridge failed'}
}
Read-VerifiedDiagnosticBunchCenter -RunPath $Run -ReceiptPath $Receipt|ConvertTo-Json -Depth 100 -Compress
"""
        # Linux checks real identities before and after the read, without
        # pretending to exercise the Windows file-sharing exclusion primitive.
        prefix = "import sys; sys.path[:0] = [" + repr(str(REPO_ROOT / "src")) + "]\n"
        if os.name != "nt":
            prefix += r"""
from contextlib import contextmanager
from pathlib import Path
import msplatform.io.file_identity as fi
@contextmanager
def _linux_test_guard(path, *, expected_bytes=None, expected_sha256=None):
    target = Path(path).resolve(strict=True)
    identity = (target.stat().st_size, fi.file_sha256(target))
    if expected_bytes is not None and identity != (expected_bytes, expected_sha256.upper()):
        raise ValueError(f'guarded file byte count or SHA-256 does not match: {target}')
    try:
        yield
    finally:
        if identity != (target.stat().st_size, fi.file_sha256(target)):
            raise ValueError(f'guarded file bytes changed: {target}')
fi.guarded_file_identity = _linux_test_guard
"""
        with TemporaryDirectory() as temporary:
            run = Path(temporary)
            results = run / "results"
            results.mkdir()
            receipt_file = results / "bunch_source_receipt.json"
            state = results / "bunch_source_states.parquet"
            fly2 = results / "bunch_source.fly2"
            receipt = materialize_bunch_source(states=_states(100), mother_particle_count=1000,
                source_profile_id="workpoint-test", frame_id="workbench", controlled_focus_pair=_focus_pair(),
                state_table_path=state, fly2_path=fly2, receipt_path=receipt_file)
            for key, data in {"definition": {"source_y_offset_mm": 1.25, "kinetic_energy_center_ev": 5},
                              "geometry_contract": {}, "accelerator_provider_receipt": {}}.items():
                target = run / f"{key}.json"
                target.write_text(json.dumps(data), encoding="utf-8")
                receipt[key] = file_record(target)
            receipt_file.write_text(json.dumps(receipt), encoding="utf-8")
            manifest = run / "run_manifest.json"
            authority = dict(project="multi_reflection_tof", mode="deterministic_bunch_source_materialization",
                status="success", inputs={}, outputs=[file_record(p) for p in (receipt_file, state, fly2)])
            manifest.write_text(json.dumps(authority), encoding="utf-8")
            bridge = run / "invoke.ps1"
            bridge.write_text(extract, encoding="utf-8")
            module_prefix = run / "test_prefix.py"
            module_prefix.write_text(prefix, encoding="utf-8")

            def invoke():
                return subprocess.run([shell, "-NoProfile", "-File", str(bridge), str(RUNNER), sys.executable,
                    str(module_prefix), str(run), str(receipt_file)], cwd=REPO_ROOT, capture_output=True, text=True,
                    encoding="utf-8", timeout=30, check=False)

            result = invoke()
            self.assertEqual(result.returncode, 0, result.stderr)
            actual = json.loads(result.stdout)["center"]
            original = receipt["center_particle_state"]
            self.assertEqual(actual["particle_id"], 1)
            for field in ("tob_us", "mass_th", "charge_e", "kinetic_energy_ev"):
                self.assertEqual(actual[field], original[field])
            self.assertEqual([actual[f"{axis}_mm"] for axis in "xyz"], original["position_workbench_mm"])
            for index, axis in enumerate("xyz"):
                self.assertTrue(math.isclose(actual[f"direction_{axis}"], original["direction_workbench"][index], abs_tol=1e-14))

            authority["outputs"].remove(file_record(state))
            manifest.write_text(json.dumps(authority), encoding="utf-8")
            unbound = invoke()
            self.assertNotEqual(unbound.returncode, 0)
            self.assertIn("state_table is not a unique published member", unbound.stderr)
            authority["outputs"].append(file_record(state))
            manifest.write_text(json.dumps(authority), encoding="utf-8")
            original_state = state.read_bytes()
            state.write_bytes(b"tampered")
            tampered = invoke()
            self.assertNotEqual(tampered.returncode, 0)
            self.assertIn("guarded file byte count", tampered.stderr)

            state.write_bytes(original_state)
            original_fly2 = fly2.read_bytes()
            fly2.write_text("invalid fly2", encoding="utf-8")
            receipt["fly2"] = file_record(fly2)
            receipt_file.write_text(json.dumps(receipt), encoding="utf-8")
            authority["outputs"] = [file_record(path) for path in (receipt_file, state, fly2)]
            manifest.write_text(json.dumps(authority), encoding="utf-8")
            bad_fly2 = invoke()
            self.assertNotEqual(bad_fly2.returncode, 0)
            self.assertIn("Fly2", bad_fly2.stderr)
            fly2.write_bytes(original_fly2)
            receipt["fly2"] = file_record(fly2)

            old_csv = results / "bunch_source_states.csv"
            old_csv.write_text("particle_id,tob_us\n1,0\n", encoding="utf-8")
            receipt["state_table"] = file_record(old_csv)
            receipt_file.write_text(json.dumps(receipt), encoding="utf-8")
            authority["outputs"] = [file_record(path) for path in (receipt_file, old_csv, fly2)]
            manifest.write_text(json.dumps(authority), encoding="utf-8")
            legacy = invoke()
            self.assertNotEqual(legacy.returncode, 0)
            self.assertIn("current bunch source state table must be Parquet", legacy.stderr)

    def test_every_n100_stage_uses_one_static_cohort_without_pulse_pilot(self) -> None:
        source = RUNNER.read_text(encoding="utf-8-sig")
        self.assertIn("[string]$BaselineCohortRunPath=''", source)
        self.assertIn("-ExistingCohortRun $BaselineCohortRunPath", source)
        self.assertNotIn("pilot_run_manifest", source)
        self.assertNotIn("-PilotRun", source)
        self.assertNotIn("mirror_terminal_time_calibration", source)

    def test_baseline_collection_hard_stop_finishes_before_te1(self) -> None:
        source = RUNNER.read_text(encoding="utf-8-sig")
        gate = "if([bool]$baselineCollectionGate.hard_stop-or-not[bool]$baselineCollectionGate.continue_downstream)"
        self.assertIn(gate, source)
        gate_position = source.index(gate)
        self.assertGreater(gate_position, source.index("Invoke-Diagnostic -Stage 'baseline'"))
        self.assertLess(gate_position, source.index("$failureStage='te1_probe'"))
        block = source[source.index("function Complete-BaselineCollectionHardStop"):
                       source.index("try{\n  $nativeFamilyManifest=$null")]
        for token in (
            "warning_collection_below_hard_minimum__continue_parameter_scan",
            "baseline_diagnostic=$baselineDiagnostic",
            "prism_observation=$baselineCenterGate.observation",
            "z0_focus_classification=$baselineZ0Classification",
            "baseline=$baselineCollectionGate",
            "baseline=$baselineCenterGate",
            "detector_plane_focus",
        ):
            self.assertIn(token, block)
        self.assertIn("Complete-BaselineCollectionHardStop -Baseline $baseline", source)

    def test_resume_can_reuse_one_verified_common_source_receipt(self) -> None:
        source = RUNNER.read_text(encoding="utf-8-sig")
        self.assertIn("[string]$PublishedSourceReceiptPath=''", source)
        self.assertIn("if($PublishedSourceReceiptPath)", source)
        self.assertIn("-Mode deterministic_bunch_source_materialization", source)
        self.assertIn("Publish-CandidateBunchSource", source)

    def test_every_actual_source_call_receives_current_execution_and_scientific_inputs(self):
        shell = shutil.which("pwsh")
        if shell is None:
            self.skipTest("PowerShell 7 is required")
        script = r'''
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
$tokens=$null;$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($args[0],[ref]$tokens,[ref]$errors)
$commands=@($ast.FindAll({param($n)$n-is[Management.Automation.Language.CommandAst]-and$n.Extent.Text.Contains('Publish-CandidateBunchSource')},$true))
if($commands.Count-ne3){throw "Expected three actual source calls, got $($commands.Count)"}
$global:received=@()
function Publish-CandidateBunchSource {
  param([Parameter(Mandatory)]$Definition,[Parameter(Mandatory)]$Geometry,[Parameter(Mandatory)]$SourceRunId)
  $global:received+=,@($Definition,$Geometry,'provider-receipt',$SourceRunId,'current-workspace','current-artifacts','current-python')
}
$definitionPath='focus-definition';$diagnosticSourceDefinition='diagnostic-definition';$formalSourceDefinition='formal-definition'
$GeometryContract='focus-contract';$workpointRun='workpoint';$AcceleratorProviderReceiptPath='provider-receipt'
$sourceId='focus-source';$diagnosticSourceId='diagnostic-source';$formalSourceId='formal-source'
$workspaceRoot='current-workspace';$artifactWorkspaceRoot='current-artifacts';$python='current-python'
foreach($command in $commands){Invoke-Expression $command.Extent.Text}
$received|ConvertTo-Json -Compress
'''
        script = script.replace("$args[0]", "'" + str(RUNNER).replace("'", "''") + "'")
        completed = subprocess.run(
            [shell, "-NoProfile", "-NonInteractive", "-Command", script],
            cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=30, check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        received = json.loads(completed.stdout)
        self.assertEqual([row[3] for row in received], ["focus-source", "diagnostic-source", "formal-source"])
        self.assertEqual([row[0] for row in received], ["focus-definition", "diagnostic-definition", "formal-definition"])
        for row in received:
            expected_contract = "focus-contract" if row[3] == "focus-source" else "workpoint/inputs/contract.json"
            self.assertEqual(Path(row[1]), Path(expected_contract))
            self.assertEqual(row[2:], [
                "provider-receipt", row[3], "current-workspace", "current-artifacts", "current-python",
            ])

    def test_chain_uses_parent_store_and_guards_sources(self) -> None:
        source = RUNNER.read_text(encoding="utf-8-sig")
        self.assertIn("PackagePath", source)
        self.assertIn("Protect-MrtofCandidateSourceRun", source)
        self.assertIn("Enter-RunTerminalConsumptionGuard", source)
        for token in ("New-RunPackage", "CapacityLedgerLifecycleEnabled",
                      "Enter-ArtifactWorkflowCapacitySession", "Update-ArtifactWorkflowCapacitySession",
                      "Exit-ArtifactWorkflowCapacitySession", "Write-VerifiedRunManifest", "Complete-FailedRun"):
            self.assertNotIn(token, source)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 is required")
    def test_candidate_source_guard_blocks_writes_until_release(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            run = root / "source-run"
            (run / "results").mkdir(parents=True)
            config = run / "run_config.json"
            observation = run / "results/two_prism_trial_observation.json"
            config.write_text("{}", encoding="utf-8")
            observation.write_text('{"observation":1}', encoding="utf-8")
            manifest = run / "run_manifest.json"
            manifest.write_text(json.dumps({
                "run_config": {"path": str(config)},
                "inputs": {}, "outputs": [{"path": str(observation)}],
            }), encoding="utf-8")
            script = r'''
param($Runner,$Run)
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
$tokens=$null;$errors=$null;$ast=[Management.Automation.Language.Parser]::ParseFile($Runner,[ref]$tokens,[ref]$errors)
$node=$ast.Find({param($n)$n-is[Management.Automation.Language.FunctionDefinitionAst]-and$n.Name-eq'Protect-MrtofCandidateSourceRun'},$true)
Invoke-Expression $node.Extent.Text
$sourceGuards=[Collections.Generic.List[object]]::new()
function Enter-RunTerminalConsumptionGuard {param($RunDirectory,[double]$TimeoutSeconds)
  return [IO.File]::Open((Join-Path $RunDirectory 'run_manifest.json'),[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
}
$before=(Get-FileHash -LiteralPath (Join-Path $Run 'run_manifest.json') -Algorithm SHA256).Hash
Protect-MrtofCandidateSourceRun -RunPath $Run
foreach($path in @((Join-Path $Run 'run_manifest.json'),(Join-Path $Run 'run_config.json'),(Join-Path $Run 'results/two_prism_trial_observation.json'))){
  $blocked=$false;try{$writer=[IO.File]::Open($path,[IO.FileMode]::Open,[IO.FileAccess]::Write,[IO.FileShare]::ReadWrite);$writer.Dispose()}catch{$blocked=$true}
  if(-not$blocked){throw 'Candidate source is writable while guarded'}
  $blocked=$false;try{Remove-Item -LiteralPath $path -Force -ErrorAction Stop}catch{$blocked=$true}
  if(-not$blocked){throw 'Candidate source is deletable while guarded'}
}
foreach($guard in $sourceGuards){$guard.Dispose()}
if((Get-FileHash -LiteralPath (Join-Path $Run 'run_manifest.json') -Algorithm SHA256).Hash-ne$before){throw 'Candidate source bytes changed'}
'CANDIDATE_SOURCE_GUARD=PASS'
'''
            fixture = root / "guard.ps1"
            fixture.write_text(script, encoding="utf-8")
            result = subprocess.run(["pwsh", "-NoProfile", "-File", str(fixture), str(RUNNER), str(run)],
                cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("CANDIDATE_SOURCE_GUARD=PASS", result.stdout)

    def test_child_run_ids_are_derived_before_the_revision_suffix(self) -> None:
        source = RUNNER.read_text(encoding="utf-8-sig")
        self.assertIn("function New-StageRunId", source)
        self.assertIn("$revision=if($RunId-match'__r(?<retry>\\d{2})$')", source)
        self.assertNotIn("$RunId+'__'+$Stage", source)
        self.assertNotIn("$RunId+'__n1-workpoint'", source)

    def test_completed_te1_stages_can_resume_without_reflight(self) -> None:
        source = RUNNER.read_text(encoding="utf-8-sig")
        self.assertIn("[string]$BaselineEnvelopeScreeningRunPath=''", source)
        self.assertIn(
            "Read-ScreeningEvidence -RunPath $BaselineEnvelopeScreeningRunPath -Scope envelope",
            source,
        )
        self.assertIn("[string]$ProbeScreeningRunPath=''", source)
        self.assertIn("[string]$RootScreeningRunPath=''", source)
        self.assertIn("[string[]]$RootScreeningRunPaths=@()", source)
        self.assertIn(
            "$completedRootScreeningRuns=@(if($RootScreeningRunPaths.Count)",
            source,
        )
        self.assertIn("if($ProbeScreeningRunPath)", source)
        self.assertIn("if($rootAttempt-le$completedRootScreeningRuns.Count)", source)
        self.assertIn("$completedRootScreeningRuns[$rootAttempt-1]", source)
        self.assertIn("$rootAttempt-le$MaximumTe1RootFlights", source)
        self.assertIn("[string]$ReclosedRootScreeningRunPath=''", source)
        self.assertIn("[string]$FinalScreeningRunPath=''", source)
        self.assertIn("Read-ScreeningEvidence -RunPath $ReclosedRootScreeningRunPath -Scope envelope", source)
        self.assertIn("Read-ScreeningEvidence -RunPath $FinalScreeningRunPath -Scope formal", source)
        self.assertIn("Invoke-CandidateScientificChild -Kind 'screening'", source)
        self.assertIn("--run-dir $flightRun --output $result", source)
        self.assertIn("$childId+'__source_z_energy_timing_diagnostic.json'", source)
        self.assertNotIn("$diagnosticRunner", source)

    def test_completed_first_reclosed_response_reuses_evidence_without_field_or_flight(self):
        shell = shutil.which("pwsh")
        if shell is None:
            self.skipTest("PowerShell 7 required")
        source = RUNNER.read_text(encoding="utf-8-sig")
        start = source.index("$remeasured=if($reclosureCount-eq1-and$ReclosedResponseScreeningRunPath)")
        block = source[start:source.index("$remeasureDiagnostic=", start)]
        self.assertIn("reclosed_response_screening_run_path=$ReclosedResponseScreeningRunPath", source)
        protected = source[source.index("$sourcePaths=@("):source.index("$failureStage='freeze_inputs'")]
        self.assertIn("$ReclosedResponseScreeningRunPath", protected)
        for attempt, path, invalid, expected_reads, expected_flights in (
            (1, "completed-response", False, 1, 0), (1, "", False, 0, 1),
            (2, "completed-response", False, 0, 1), (1, "completed-response", True, 1, 0),
        ):
            with self.subTest(attempt=attempt, path=path, invalid=invalid):
                script = (
                    "Set-StrictMode -Version Latest;$ErrorActionPreference='Stop';"
                    f"$reclosureCount={attempt};$ReclosedResponseScreeningRunPath='{path}';"
                    "$workpointRun='actual-reclosed';$sourceReceipt='canonical-mother';"
                    "$NativeCorridorBankRunPath='';$remeasureVariation='absolute-response';"
                    "$source=@{particle_states_sha256='mother-states'};$reads=0;$flights=0;$caught='';"
                    f"$invalid=${str(invalid).lower()};"
                    "function Read-ScreeningEvidence {param($RunPath,$Scope,$ExpectedWorkpointRun,$ExpectedSourceReceipt,$ExpectedNativeBankRun,$ExpectedVariation,$ExpectedSourceStatesSha256) "
                    "$script:reads++;$script:received=$PSBoundParameters;"
                    "if($invalid){throw 'incompatible screening identity'};@{reused=$true}};"
                    "function Invoke-Screening {param($Stage,$WorkpointRun,$SourceReceipt,$Variation,$ParticleCount,[switch]$FocusDiagnosticOnly) $script:flights++;@{reused=$false}};"
                    "try{" + block + "}catch{$caught=$_.Exception.Message};"
                    "@{reads=$reads;flights=$flights;caught=$caught;received=$(if($reads){$received}else{@{}})}|ConvertTo-Json -Depth 5 -Compress"
                )
                completed = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", script],
                    cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", timeout=30, check=False)
                self.assertEqual(completed.returncode, 0, completed.stderr)
                result = json.loads(completed.stdout)
                self.assertEqual((result["reads"], result["flights"]), (expected_reads, expected_flights))
                self.assertEqual(bool(result["caught"]), invalid)
                if expected_reads:
                    self.assertEqual(result["received"], {
                        "RunPath": path, "Scope": "focus", "ExpectedWorkpointRun": "actual-reclosed",
                        "ExpectedSourceReceipt": "canonical-mother", "ExpectedNativeBankRun": "",
                        "ExpectedVariation": "absolute-response", "ExpectedSourceStatesSha256": "mother-states"})

    def test_reused_screening_is_bound_to_complete_workpoint_and_field(self) -> None:
        shell = shutil.which("pwsh")
        if shell is None:
            self.skipTest("PowerShell 7 is required for the production binding regression")
        source = RUNNER.read_text(encoding="utf-8-sig")
        helpers = source[
            source.index("function Test-SameResolvedPath"):
            source.index("function Read-ScreeningEvidence")
        ]

        invoke_start = source.index("function Invoke-ProjectPython {")
        helpers += source[invoke_start:source.index("\nfunction ", invoke_start + 1)]
        helpers += "$python='" + sys.executable.replace("'", "''") + "';\n"

        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            paths = {name: root / name for name in (
                "geometry", "mirror", "stripe", "provider", "bank", "source",
                "workpoint", "cohort", "other_provider", "other_bank",
            )}
            for path in paths.values():
                path.mkdir(parents=True)
                (path / "run_manifest.json").write_text("{}", encoding="utf-8")
            for path in (paths["provider"], paths["other_provider"], paths["source"]):
                (path / "results").mkdir()
            provider_receipt = paths["provider"] / "results" / "receipt.json"
            provider_receipt.write_text("{}", encoding="utf-8")
            other_provider_receipt = paths["other_provider"] / "results" / "receipt.json"
            other_provider_receipt.write_text("{}", encoding="utf-8")
            source_receipt = paths["source"] / "results" / "receipt.json"
            source_receipt.write_text("{}", encoding="utf-8")

            (paths["mirror"] / "results").mkdir()
            (paths["mirror"] / "results" / "fixed_grid_voltage_point.json").write_text(
                json.dumps({"mirror_voltages_v": [0, 1, 2, 3, 4]}), encoding="utf-8"
            )
            (paths["workpoint"] / "inputs").mkdir()
            (paths["workpoint"] / "results").mkdir()
            contract = paths["workpoint"] / "inputs" / "contract.json"
            contract.write_text(json.dumps(dict(downstream_fixed_grid_workpoint_profile=dict(jacobian_relative_step_tiers=dict(coarse=.01, medium=.001, fine=.0001, medium_maximum_scaled_residual=10., fine_maximum_scaled_residual=2.)))), encoding='utf-8')
            bundle = root / "bundle.json"
            bundle.write_text('{"field":"same"}', encoding="utf-8")
            variation = root / "variation.json"
            variation.write_text(
                json.dumps({"coordinate": 1.0, "target_mirror_voltages_v": [10, 11, 12, 13, 14]}),
                encoding="utf-8",
            )
            workpoint_config = {
                "inputs": {"terminal_time_mirror_voltage_variation": str(variation)},
                "parameters": {"native_recovery_problem": {
                    "geometry": str(paths["geometry"]),
                    "mirror": str(paths["mirror"]),
                    "stripe": str(paths["stripe"]),
                    "accelerator_provider_receipt": str(provider_receipt),
                    "native_system_runtime_bundle": str(bundle),
                    "contract_sha256": "unused",
                }},
            }
            workpoint_config.update(project='multi_reflection_tof', mode='downstream_fixed_grid_workpoint_iteration')
            (paths["workpoint"] / "run_config.json").write_text(
                json.dumps(workpoint_config), encoding="utf-8"
            )
            (paths["workpoint"] / "results" / "best_physical_workpoint_handoff.json").write_text(
                json.dumps({"selected_workpoint": {"voltages_v": [-27, 54, 191, -190]}}),
                encoding="utf-8",
            )
            (paths["cohort"] / "simion").mkdir()
            cohort_contract = paths["cohort"] / "simion" / "contract.json"
            cohort_contract.write_text(contract.read_text(encoding="utf-8"), encoding="utf-8")
            cohort_variation = paths["cohort"] / "simion" / "variation.json"
            cohort_variation.write_text(variation.read_text(encoding="utf-8"), encoding="utf-8")
            cohort_bundle = paths["cohort"] / "simion" / "bundle.json"
            cohort_bundle.write_text(bundle.read_text(encoding="utf-8"), encoding="utf-8")
            cohort_config = {
                "inputs": {
                    "bunch_source_run_manifest": str(paths["source"] / "run_manifest.json"),
                    "geometry_run_manifest": str(paths["bank"] / "run_manifest.json"),
                    "mirror_run_manifest": str(paths["mirror"] / "run_manifest.json"),
                    "stripe_run_manifest": str(paths["stripe"] / "run_manifest.json"),
                    "accelerator_run_manifest": str(paths["provider"] / "run_manifest.json"),
                    "native_system_runtime_bundle": str(cohort_bundle),
                    "trajectory_contract": str(cohort_contract),
                    "terminal_time_mirror_voltage_variation": str(cohort_variation),
                }
            }
            cohort_config_path = paths["cohort"] / "run_config.json"
            cohort_config_path.write_text(json.dumps(cohort_config), encoding="utf-8")
            summary_path = paths["cohort"] / "summary.json"
            summary_path.write_text(
                json.dumps({"stripe_biases_v": [-27, 54], "prism_voltages_v": [191, -190]}),
                encoding="utf-8",
            )

            from msplatform.io.manifest_records import file_record
            family = file_record(bundle)
            (paths['workpoint']/'run_manifest.json').write_text(json.dumps(dict(project='multi_reflection_tof', mode='downstream_fixed_grid_workpoint_iteration', status='success', run_config=file_record(paths['workpoint']/'run_config.json'), inputs=dict(contract=file_record(contract), native_family_manifest=family), outputs=[])))
            helpers += "$nativeFamilyManifest='"+json.dumps(family).replace("'", "''")+"'|ConvertFrom-Json -AsHashtable;"
            def invoke(function: str) -> subprocess.CompletedProcess[str]:
                script = (
                    "[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false)\n"
                    "Set-StrictMode -Version Latest; $ErrorActionPreference='Stop'; $staticFieldMode=$false\n"
                    + helpers
                    + function
                )
                return subprocess.run(
                    [shell, "-NoProfile", "-NonInteractive", "-Command", script],
                    cwd=REPO_ROOT,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    timeout=30, check=False,
                )

            quoted = lambda path: str(path).replace("'", "''")
            screening_call = (
                f"Assert-ScreeningEvidenceBinding -CohortRun '{quoted(paths['cohort'])}' "
                f"-ExpectedWorkpointRun '{quoted(paths['workpoint'])}' "
                f"-ExpectedSourceReceipt '{quoted(source_receipt)}' "
                f"-ExpectedNativeBankRun '{quoted(paths['bank'])}' "
                f"-ExpectedVariation '{quoted(variation)}'"
            )
            self.assertEqual(invoke(screening_call).returncode, 0)

            matching_workpoint_call = (
                f"Assert-WorkpointPhysicalBinding -WorkpointRun '{quoted(paths['workpoint'])}' "
                f"-ExpectedGeometryRun '{quoted(paths['geometry'])}' "
                f"-ExpectedMirrorRun '{quoted(paths['mirror'])}' "
                f"-ExpectedStripeRun '{quoted(paths['stripe'])}' "
                f"-ExpectedProviderReceipt '{quoted(provider_receipt)}' "
                f"-ExpectedRuntimeBundle '{quoted(bundle)}'"
            )
            initial_workpoint = invoke(matching_workpoint_call)
            self.assertEqual(initial_workpoint.returncode, 0, initial_workpoint.stdout)

            summary_path.write_text(
                json.dumps({"stripe_biases_v": [-28, 54], "prism_voltages_v": [191, -190]}),
                encoding="utf-8",
            )
            different_ps = invoke(screening_call)
            self.assertNotEqual(different_ps.returncode, 0)
            self.assertIn("different P/S workpoint voltages", different_ps.stdout)

            summary_path.write_text(
                json.dumps({"stripe_biases_v": [-27, 54], "prism_voltages_v": [191, -190]}),
                encoding="utf-8",
            )
            cohort_config["inputs"]["geometry_run_manifest"] = str(
                paths["other_bank"] / "run_manifest.json"
            )
            cohort_config_path.write_text(json.dumps(cohort_config), encoding="utf-8")
            different_field = invoke(screening_call)
            self.assertNotEqual(different_field.returncode, 0)
            self.assertIn("different native field bank", different_field.stdout)

            cohort_config["inputs"]["geometry_run_manifest"] = str(
                paths["bank"] / "run_manifest.json"
            )
            workpoint_config["inputs"].pop("terminal_time_mirror_voltage_variation")
            workpoint_config.update(project='multi_reflection_tof', mode='downstream_fixed_grid_workpoint_iteration')
            (paths["workpoint"] / "run_config.json").write_text(
                json.dumps(workpoint_config), encoding="utf-8"
            )
            cohort_config["inputs"].pop("terminal_time_mirror_voltage_variation")
            fixed_authority = paths["cohort"] / "simion" / "fixed_authority.json"
            fixed_authority.write_text(
                json.dumps({"mirror_voltages_v": [0, 1, 2, 3, 4]}), encoding="utf-8"
            )
            cohort_config["inputs"]["fixed_mirror_stripe_downstream_authority"] = str(
                fixed_authority
            )
            cohort_config_path.write_text(json.dumps(cohort_config), encoding="utf-8")
            baseline_call = (
                f"Assert-ScreeningEvidenceBinding -CohortRun '{quoted(paths['cohort'])}' "
                f"-ExpectedWorkpointRun '{quoted(paths['workpoint'])}' "
                f"-ExpectedSourceReceipt '{quoted(source_receipt)}' "
                f"-ExpectedNativeBankRun '{quoted(paths['bank'])}'"
            )
            baseline = invoke(baseline_call)
            self.assertEqual(baseline.returncode, 0, baseline.stdout)

            manifest_path = paths['workpoint']/'run_manifest.json'
            manifest_data = json.loads(manifest_path.read_text())
            manifest_data['run_config'] = file_record(paths['workpoint']/'run_config.json')
            manifest_path.write_text(json.dumps(manifest_data))
            workpoint_call = (
                f"Assert-WorkpointPhysicalBinding -WorkpointRun '{quoted(paths['workpoint'])}' "
                f"-ExpectedGeometryRun '{quoted(paths['geometry'])}' "
                f"-ExpectedMirrorRun '{quoted(paths['mirror'])}' "
                f"-ExpectedStripeRun '{quoted(paths['stripe'])}' "
                f"-ExpectedProviderReceipt '{quoted(other_provider_receipt)}' "
                f"-ExpectedRuntimeBundle '{quoted(bundle)}'"
            )
            different_provider = invoke(workpoint_call)
            self.assertNotEqual(different_provider.returncode, 0)
            self.assertIn("different accelerator provider authority", different_provider.stdout)

    def test_completed_te1_center_reclosure_can_resume_without_repeating_n1(self) -> None:
        source = RUNNER.read_text(encoding="utf-8-sig")
        self.assertIn("[string]$CompletedTe1WorkpointReclosureRunPath=''", source)
        self.assertIn("function Read-CompletedTe1WorkpointReclosure", source)
        self.assertIn(
            "Completed TE1 workpoint reclosure belongs to different mirror voltages.",
            source,
        )
        self.assertIn("$centerMaterialization.mirror_voltages_v", source)
        self.assertIn("$centerMaterialization.terminal_time_mirror_variation.coordinate", source)
        self.assertNotIn("mirror_voltage_variation_sha256\n  if", source)
        self.assertIn(
            "Read-CompletedTe1WorkpointReclosure -RunPath $CompletedTe1WorkpointReclosureRunPath",
            source,
        )
        self.assertIn("$CompletedTe1WorkpointReclosureRunPath,$ReclosedRootScreeningRunPath,$ReclosedResponseScreeningRunPath,$FinalScreeningRunPath", source)
        self.assertIn("$PublishedSourceReceiptPath,$PublishedFormalSourceReceiptPath,$NativeCorridorBankRunPath", source)

    def test_te1_root_is_verified_and_refined_automatically(self) -> None:
        source = RUNNER.read_text(encoding="utf-8-sig")
        self.assertIn("[ValidateRange(1,3)][int]$MaximumTe1RootFlights=3", source)
        self.assertIn("for($rootAttempt=1;$rootAttempt-le$MaximumTe1RootFlights;$rootAttempt++)", source)
        self.assertIn("$focusTolerance=$candidateFeedback.tolerance_us_per_mm", source)
        self.assertIn("if($focusConverged){break}", source)
        self.assertIn("Read-CollectionGate -ScreeningResult $focused.result", source)
        self.assertEqual(
            source.count("envelope=$candidateEnvelopeAvailable;best="),
            2,
        )
        self.assertEqual(
            source.count("$focusConverged=$candidateFeedback.converged"),
            3,
        )
        self.assertNotIn(
            "$focusConverged=$responseConverged-and[bool]$candidateCenterGate.passed-and$candidateCollectionSatisfied",
            source,
        )
        self.assertIn("if($candidateFeedback.improves_best)", source)
        self.assertNotIn("$remeasureCollectionGate=Read-CollectionGate", source)
        self.assertIn("Read-CenterWorkpointGate -ScreeningResult $focused.result", source)
        self.assertIn("center=($null-ne$rootCenterGate-and[bool]$rootCenterGate.passed)", source)
        self.assertIn("TE1 detector-plane root variation is invalid", source)
        self.assertNotIn("warning_te1_root_outside_mirror_gate__continue_parameter_scan", source)
        self.assertIn("'--baseline-coordinate',[string]$baselineCoordinate", source)
        self.assertIn("$probeCoordinate=[double]$probeVariationData.coordinate", source)
        self.assertIn("--mirror-correction", source)
        self.assertNotIn("TE1 detector-plane focus did not converge", source)
        focus_reader = source[source.index("function Read-DetectorFocusSample"):
                              source.index("$package=Get-Content")]
        self.assertIn("action='read_focus_sample'", focus_reader)
        self.assertIn("action='read_diagnostic_feedback'", focus_reader)
        self.assertIn("sha256=(Get-FileHash", focus_reader)
        self.assertIn("source_span_mm=$sourceZSpanMm", focus_reader)
        self.assertNotIn("initial_z_association.slope", focus_reader)

    def test_final_collection_acceptance_requires_the_accepted_gate_state(self) -> None:
        source = RUNNER.read_text(encoding="utf-8-sig")
        final = source[source.index("  $rootCollectionGate=Read-CollectionGate"):source.index("  Write-RunJson -Path $package.summary -Depth 30", source.index("  $rootCollectionGate=Read-CollectionGate"))]
        self.assertLess(final.index("Read-CollectionGate"), final.index("Read-FocusDiagnosticFeedback"))
        self.assertIn("$collectionSatisfied=$finalFeedback.qualification.collection_satisfied", final)
        self.assertIn("if([bool]$baselineCollectionGate.hard_stop-or-not[bool]$baselineCollectionGate.continue_downstream)", source)


    def test_frozen_workpoint_profile_is_required_before_dependent_sources(self) -> None:
        from msplatform.applications import mr_screening_admission as admission
        from msplatform.contracts.machine_contracts import ModelContractError
        tiers = dict(coarse=.01, medium=.001, fine=.0001,
            medium_maximum_scaled_residual=10., fine_maximum_scaled_residual=2.)
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root/'inputs').mkdir()
            contract_path = root/'inputs/contract.json'
            config = dict(parameters=dict(native_recovery_problem=dict(
                geometry='geometry', mirror='mirror', stripe='stripe',
                accelerator_provider_receipt='provider', native_system_runtime_bundle=str(root/'bundle'),
                contract_sha256='unused')))
            (root/'bundle').write_bytes(b'frozen')
            for name in ('geometry', 'mirror', 'stripe', 'provider'):
                path = root/name
                path.write_bytes(b'frozen')
                key = 'accelerator_provider_receipt' if name == 'provider' else name
                config['parameters']['native_recovery_problem'][key] = str(path)
            (root/'run_config.json').write_text(json.dumps(config))
            from msplatform.io.manifest_records import file_record
            family = file_record(root/'bundle')
            (root/'run_manifest.json').write_text(json.dumps(dict(inputs=dict(native_family_manifest=family))))
            request = dict(native_family_manifest=family, workpoint_run=str(root), static_field_mode=False, geometry=str(root/'geometry'),
                mirror=str(root/'mirror'), stripe=str(root/'stripe'), provider_receipt=str(root/'provider'), runtime_bundle=str(root/'bundle'))
            for profile in (None, {}, dict(jacobian_relative_step_tiers=dict(tiers, fine=.1))):
                contract_path.write_text(json.dumps(dict(downstream_fixed_grid_workpoint_profile=profile)))
                original = contract_path.read_bytes()
                with patch.object(admission, 'verify_run_manifest') as verified:
                    with self.assertRaises((ValueError, ModelContractError)):
                        admission.validate_workpoint_physical_binding(request)
                    self.assertEqual(verified.call_args.kwargs['consumed_inputs'], (('contract', contract_path),))
                self.assertEqual(contract_path.read_bytes(), original)
            contract_path.write_text(json.dumps(dict(downstream_fixed_grid_workpoint_profile=dict(jacobian_relative_step_tiers=tiers))))
            original = contract_path.read_bytes()
            with patch.object(admission, 'verify_run_manifest'):
                admission.validate_workpoint_physical_binding(request)
            # Exercise the actual installed reader through PowerShell transport.
            config.update(project='multi_reflection_tof', mode='downstream_fixed_grid_workpoint_iteration')
            (root/'run_config.json').write_text(json.dumps(config))
            def record(path):
                return dict(path=str(path), bytes=path.stat().st_size,
                    sha256=hashlib.sha256(path.read_bytes()).hexdigest())
            manifest = dict(project=config['project'], mode=config['mode'], status='success',
                run_config=record(root/'run_config.json'), inputs=dict(contract=record(contract_path), native_family_manifest=family), outputs=[])
            (root/'run_manifest.json').write_text(json.dumps(manifest))
            shell = shutil.which('pwsh')
            self.assertIsNotNone(shell)
            request_path = root/'request.json'
            request_path.write_text(json.dumps(request))
            script = ("$ErrorActionPreference='Stop'; Get-Content -Raw -LiteralPath '" + str(request_path) +
                "' | & '" + sys.executable + "' -m msplatform.applications.mr_screening_admission workpoint-binding; exit $LASTEXITCODE")
            successful = subprocess.run([shell, '-NoProfile', '-Command', script], cwd=REPO_ROOT, timeout=30, capture_output=True, text=True)
            self.assertEqual(successful.returncode, 0, successful.stderr)
            for invalid in ({}, dict(jacobian_relative_step_tiers=dict(tiers, fine=.1))):
                contract_path.write_text(json.dumps(dict(downstream_fixed_grid_workpoint_profile=invalid)))
                manifest['inputs']['contract'] = record(contract_path)
                (root/'run_manifest.json').write_text(json.dumps(manifest))
                failed = subprocess.run([shell, '-NoProfile', '-Command', script], cwd=REPO_ROOT, timeout=30, capture_output=True, text=True)
                self.assertNotEqual(failed.returncode, 0)
                self.assertIn('relative voltage step tiers', failed.stderr)
            contract_path.write_bytes(original)
            self.assertEqual(contract_path.read_bytes(), original)
            with patch.object(admission, 'verify_run_manifest', side_effect=ValueError('hash mismatch')):
                with self.assertRaisesRegex(ValueError, 'hash mismatch'):
                    admission.validate_workpoint_physical_binding(request)
        source = RUNNER.read_text(encoding='utf-8-sig')
        binding = source.index('  Assert-WorkpointPhysicalBinding -WorkpointRun $workpointRun')
        publish = source.index('    $diagnosticSourceResult=Publish-CandidateBunchSource')
        self.assertLess(binding, publish)
        self.assertNotIn('$currentTiers', source)
        self.assertNotIn("'focus_contract.json'", source)
        self.assertIn("'--contract',$focusContractPath", source)

    def test_te1_recloses_center_only_after_a_failed_n100_center_gate(self) -> None:
        source = RUNNER.read_text(encoding="utf-8-sig")
        self.assertIn("[ValidateRange(0,2)][int]$MaximumTe1WorkpointReclosures=2", source)
        gate = source.index("if(-not$candidateCenterGate.passed)")
        reclose = source.index("Invoke-Te1WorkpointReclosure -Attempt", gate)
        self.assertGreater(reclose, gate)
        self.assertIn("SeedTrialManifest=$SeedManifest;MirrorVoltageVariationPath=$Variation", source)
        self.assertIn("ContractPath=$CurrentContractPath", source)
        self.assertIn("-CurrentContractPath $focusContractPath", source)
        self.assertIn("$focusContractPath=Join-Path $workpointRun 'inputs\\contract.json'", source)
        self.assertIn("$focusContract=Get-Content -LiteralPath $focusContractPath", source)
        self.assertIn("Get-QualifiedCenterSeedManifest -WorkpointRun $workpointRun", source)
        self.assertIn("$Handoff.selected_workpoint.voltages_v", source)
        self.assertIn("@($value.stripe_biases_v)+@($value.prism_voltages_v)", source)
        self.assertIn("reclosure_exhausted=$reclosureExhausted", source)

    def test_static_center_projection_reads_the_unique_current_materialization_input(self):
        from msplatform.execution.manifest_publication import publish_run_manifest

        shell = shutil.which("pwsh")
        if shell is None:
            self.skipTest("PowerShell 7 is required")
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            results = root / "results"
            results.mkdir()
            labels = ("trajectory_contract", "reviewed_geometry_contract", "mirror_summary", "stripe_summary",
                "mirror_run_manifest", "stripe_run_manifest", "accelerator_run_manifest", "accelerator_provider_receipt",
                "bunch_source_receipt", "static_field_binding", "trajectory_numerics_contract",
                "fixed_mirror_stripe_downstream_authority")
            counts = {name: root / f"{name}.json" for name in labels}
            for path in counts.values():
                path.write_text("{}", encoding="utf-8")
            materialization = results / "two_prism_trial_materialization.json"
            original = json.dumps(dict(schema_version=1, role="mrtof_finite_3d_two_prism_voltage_trial",
                status="materialized", stripe_biases_v=[-25, 50], prism_voltages_v=[190, -190]))
            materialization.write_text(original, encoding="utf-8")
            observation = results / "two_prism_trial_observation.json"
            observation.write_text("{}", encoding="utf-8")
            config = root / "run_config.json"
            config.write_text(json.dumps(dict(schema_version=2, run_id="20261207_000000__test__python__oa-mr",
                project="instrument_assembly", mode="oa_mr",
                artifact_retention={"policy_version": 1, "class": "compact"},
                inputs={**{name: str(path) for name, path in counts.items()},
                        "trial_materialization": str(materialization)})), encoding="utf-8")
            published = publish_run_manifest(config, "success", output_paths=[observation])
            self.assertEqual(len(published["outputs"]), 1)
            manifest = root / "run_manifest.json"
            harness = root / "fixture.ps1"
            harness.write_text(r"""
param($Runner,$Support,$Root,$python)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
foreach($definition in @(@($Runner,'Get-WorkpointTrialMaterializationPath'),@($Runner,'Assert-Manifest'),@($Support,'Get-ManifestOutputPath'))){
  $file=$definition[0];$name=$definition[1]
  $ast=[Management.Automation.Language.Parser]::ParseFile($file,[ref]$null,[ref]$null)
  $node=$ast.Find({param($n)$n-is[Management.Automation.Language.FunctionDefinitionAst]-and$n.Name-eq$name},$true)
  if($node){Invoke-Expression $node.Extent.Text}
}
$verified=Assert-Manifest -RunPath $Root -Status success -Mode oa_mr -Owner instrument_assembly -StaticCenterSourceProjection
Write-Output ("CURRENT_INPUT="+$verified)
""", encoding="utf-8")

            def invoke():
                return subprocess.run([shell, "-NoProfile", "-NonInteractive", "-File", str(harness),
                    str(RUNNER), str(ARTIFACT_SUPPORT), str(root), sys.executable],
                    cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", timeout=30, check=False)

            result = invoke()
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            # One concise manifest verifier now consumes thirteen inputs and the observation output.
            self.assertIn("CURRENT_INPUT=" + str(manifest), result.stdout)
            self.assertIn("CONSUMED_INPUTS=13 CONSUMED_OUTPUTS=1", result.stdout)
            materialization.write_text(original.replace("190, -190", "191, -190"), encoding="utf-8")
            result = invoke()
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("SHA-256", result.stderr)
            materialization.write_text(original, encoding="utf-8")
            published["outputs"].append(published["inputs"].pop("trial_materialization"))
            manifest.write_text(json.dumps(published), encoding="utf-8")
            result = invoke()
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("required input: trial_materialization", result.stderr)

    def test_te1_reclosure_inherits_the_sealed_seed_integration_profile(self) -> None:
        shell = shutil.which("pwsh")
        if shell is None:
            self.skipTest("PowerShell 7 is required for the reclosure argument regression")
        source = RUNNER.read_text(encoding="utf-8-sig")
        resolver = source[source.index("function Get-WorkpointTrialMaterializationPath"):
                          source.index("function Assert-Manifest")]
        helper = source[source.index("function Invoke-Te1WorkpointReclosure"):
                        source.index("function Read-CompletedTe1WorkpointReclosure")]
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            results = root / "results"
            results.mkdir()
            materialization = results / "two_prism_trial_materialization.json"
            manifest = root / "run_manifest.json"
            contract = root / "contract.json"
            contract.write_text(json.dumps({"simion": {"trajectory_profiles": {
                "center_screening": {"maximum_step_us": 0.002},
            }}}), encoding="utf-8")
            script = (
                "Set-StrictMode -Version Latest; $ErrorActionPreference='Stop'\n"
                + resolver + helper
                + "function New-StageRunId {'fixture-reclose'}\n"
                + "$TrajectoryStepScaleOverride=$null; $staticFieldMode=$true; $staticFieldRepresentation='comsol_static_scalar_v'; $NativeCorridorBankRunPath=''; "
                "$GeometryReviewRunPath='geometry'; $MirrorRunPath='mirror'; "
                "$StripeRunPath='stripe'; $AcceleratorProviderReceiptPath='oa'; "
                "$oaComponentContractFrozen='frozen-oa-contract.json';$AcceleratorGeometryProfileId='closed_two_zone_compact_mr_axial_r3_gap1_4mm'; "
                "$NativeFamilyManifestJson='';$NativeSystemRuntimeBundlePath=''; $AcceleratorYAnchorMm=-55; "
                f"$sourceYOffsetMm=-1; $python='{str(sys.executable).replace(chr(39), chr(39)*2)}'; $SimionExe=''; "
                "$FieldProviderRequestPath='request'; $CenterSourceReceiptPath='source';$PrismControllerPolicyPath='';"
                "$compositionPlan='frozen-plan';$localScope=$null;$workspaceRoot='workspace';$artifactWorkspaceRoot='artifacts'\n"
                + "function Invoke-CandidateWorkpointChild {param($Arguments) "
                "$captured=@{profile=$Arguments.TrajectoryProfileId;scale=$Arguments.TrajectoryStepScale};if($Arguments.Contains('PrismControllerPolicyPath')){$captured.policy=$Arguments.PrismControllerPolicyPath};$captured|ConvertTo-Json -Compress|Write-Host; "
                "throw 'fixture_runner_reached'}\n"
                + f"try {{ Invoke-Te1WorkpointReclosure -Attempt 1 -SeedManifest '{manifest}' "
                f"-Variation 'variation' -CurrentContractPath '{contract}' }} "
                "catch {if($_.Exception.Message-ne'fixture_runner_reached'){throw}}; exit 0"
            )

            def invoke() -> subprocess.CompletedProcess[str]:
                return subprocess.run(
                    [shell, "-NoProfile", "-NonInteractive", "-Command", script],
                    cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
                    timeout=30, check=False,
                )

            for scale in (1.0, 2.0, 0.25):
                trajectory = {"profile_id": "center_screening", "maximum_step_us": 0.002 * scale}
                if scale != 1.0:
                    trajectory.update(base_profile_id="center_screening", profile_id=f"center_screening__step_scale_{scale}")
                from msplatform.io.manifest_records import file_record
                materialization.write_text(json.dumps(dict(schema_version=1, role="mrtof_finite_3d_two_prism_voltage_trial",
                    status="materialized", trajectory_profile=trajectory)), encoding="utf-8")
                manifest.write_text(json.dumps(dict(schema_version=1, role="simulation_run_manifest", status="success",
                    project="instrument_assembly", mode="oa_mr",
                    inputs={"trial_materialization": file_record(materialization)}, outputs=[])), encoding="utf-8")
                completed = invoke()
                self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
                self.assertEqual(json.loads(completed.stdout), {"profile": "center_screening", "scale": scale})
            overridden = subprocess.run(
                [shell, "-NoProfile", "-NonInteractive", "-Command",
                 script.replace("$TrajectoryStepScaleOverride=$null", "$TrajectoryStepScaleOverride=1")],
                cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", timeout=30, check=False,
            )
            self.assertEqual(overridden.returncode, 0, overridden.stdout + overridden.stderr)
            self.assertEqual(json.loads(overridden.stdout), {"profile": "center_screening", "scale": 1.0})
            explicit = subprocess.run(
                [shell, "-NoProfile", "-NonInteractive", "-Command",
                 script.replace("$PrismControllerPolicyPath=''", "$PrismControllerPolicyPath='frozen-policy.json'")],
                cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", timeout=30, check=False,
            )
            self.assertEqual(explicit.returncode, 0, explicit.stdout + explicit.stderr)
            self.assertEqual(json.loads(explicit.stdout)["policy"], "frozen-policy.json")
            materialization.write_text("{}", encoding="utf-8")
            corrupted = invoke()
            self.assertNotEqual(corrupted.returncode, 0)
            self.assertIn("changed", corrupted.stderr)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 is required")
    def test_optional_prism_policy_is_frozen_validated_and_recorded(self):
        policy = {"schema_version": 1, "role": "mrtof_prism_controller_policy", "scope": "future_prism_proposals",
                  "prediction_error_fraction_of_acceptance_tolerance": .1, "trusted_advance_multiplier": 1.}
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.json"
            source.write_text(json.dumps(policy))
            script = r'''
param($Source,$Root,$Python,$Policy)
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
$ast=[Management.Automation.Language.Parser]::ParseFile($Source,[ref]$null,[ref]$null)
$node=$ast.Find({param($n)$n-is[Management.Automation.Language.IfStatementAst]-and$n.Extent.Text.Contains('$PrismControllerPolicyPath=Copy-VerifiedRunInput')},$true)
$PrismControllerPolicyPath=$Policy;$package=@{input_dir=$Root};$config=@{inputs=@{}};$python=$Python
function Copy-VerifiedRunInput {param($Source,$Destination)Copy-Item -LiteralPath $Source -Destination $Destination;return $Destination}
function Invoke-ProjectPython {param($Arguments)& $python -B @Arguments;if($LASTEXITCODE-ne0){throw 'policy validation failed'}}
Invoke-Expression $node.Extent.Text
$config|ConvertTo-Json -Compress
'''
            path = root / "freeze.ps1"
            path.write_text(script)
            for provided in ("", str(source)):
                result = subprocess.run(["pwsh", "-NoProfile", "-File", str(path), str(RUNNER), str(root),
                                         sys.executable, provided], cwd=REPO_ROOT, capture_output=True,
                                        text=True, encoding="utf-8", timeout=30)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                inputs = json.loads(result.stdout)["inputs"]
                if provided:
                    frozen = Path(inputs["prism_controller_policy"])
                    self.assertEqual(json.loads(frozen.read_text()), policy)
                    self.assertEqual(hashlib.sha256(frozen.read_bytes()).digest(), hashlib.sha256(source.read_bytes()).digest())
                else:
                    self.assertEqual(inputs, {})

    def test_te1_reclosure_reuses_one_explicit_native_family(self) -> None:
        source = RUNNER.read_text(encoding="utf-8-sig")
        self.assertIn("[string]$NativeFamilyManifestJson=''", source)
        self.assertNotIn('NativeRuntimeCheckpoint', source)
        self.assertNotIn('native_corridor_runtime_checkpoint.json', source)
        helper = source[source.index('function Invoke-Te1WorkpointReclosure'):
                        source.index('function Read-CompletedTe1WorkpointReclosure')]
        self.assertIn('NativeFamilyManifestJson=$NativeFamilyManifestJson', helper)
        self.assertIn('Assert-WorkpointNativeFamily -ManifestPath $manifest', helper)
        self.assertIn('$arguments.NativeFamilyManifest=$nativeFamilyManifest', source)
        n1 = source[source.index("$failureStage='n1_workpoint'"):source.index('$workpointManifest=Assert-Manifest')]
        self.assertIn('$arguments.NativeFamilyManifestJson=$NativeFamilyManifestJson', n1)
        self.assertIn('CompositionPlanPath=$compositionPlan', n1)
        self.assertIn('WorkspaceRoot=$workspaceRoot;ArtifactRoot=$artifactWorkspaceRoot', n1)

    @unittest.skipUnless(shutil.which('pwsh'), 'PowerShell 7 required')
    def test_native_family_binding_rejects_mismatch_before_next_dispatch(self):
        from msplatform.io.manifest_records import file_record
        source = RUNNER.read_text(encoding='utf-8-sig')
        helper = source[source.index('function Assert-WorkpointNativeFamily'):
                        source.index('function Invoke-Te1WorkpointReclosure')]
        transport = source[source.index('function Invoke-ProjectPython'):
                           source.index('function Invoke-CandidatePolicyRequest')]
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            producer, other = root/'producer.json', root/'other.json'
            producer.write_text('{}')
            other.write_text('{}')
            expected = file_record(producer)
            manifest = root/'run_manifest.json'
            script = ('Set-StrictMode -Version Latest;$ErrorActionPreference="Stop";'
                      + transport + helper
                      + f"$python='{sys.executable}';$staticFieldMode=$false;"
                      + '$nativeFamilyManifest=\''+json.dumps(expected).replace("'", "''")+"'|ConvertFrom-Json -AsHashtable;"
                      + f"Assert-WorkpointNativeFamily -ManifestPath '{manifest}';Write-Output 'NEXT_DISPATCH'")
            for record, success in ((expected, True), (file_record(other), False),
                                    (dict(expected, sha256='0'*64), False)):
                manifest.write_text(json.dumps(dict(inputs=dict(native_family_manifest=record))))
                result = subprocess.run([shutil.which('pwsh'), '-NoProfile', '-NonInteractive', '-Command', script],
                    cwd=root, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=30)
                self.assertEqual(result.returncode == 0, success, result.stdout+result.stderr)
                self.assertEqual('NEXT_DISPATCH' in result.stdout, success)

    @unittest.skipUnless(shutil.which('pwsh'), 'PowerShell 7 required')
    def test_failed_workpoint_broker_result_stops_before_screening(self):
        source = RUNNER.read_text(encoding='utf-8-sig')
        helper = source[source.index('function Invoke-CandidateWorkpointChild'):
                        source.index('function Assert-WorkpointNativeFamily')]
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root/'trial_workpoint_store_result.json'
            output.write_text(json.dumps(dict(status='failed')), encoding='utf-8')
            (root/'trial.workpoint.request.json.complete').write_text(json.dumps(dict(output=str(output))), encoding='utf-8')
            support = str(RUNNER.parents[2]/'execution/resources/run_artifact_support.ps1').replace("'", "''")
            script = ('Set-StrictMode -Version Latest;$ErrorActionPreference="Stop";'
                + f". '{support}';"
                + helper + f"$package=@{{input_dir='{root}';result_dir='{root}'}};"
                + f"$env:MASS_SPECTROMETRY_OA_MR_BROKER_DIRECTORY='{root}';"
                + 'function Write-RunJson {param($Path,$Depth,$Value) $Value|ConvertTo-Json -Depth $Depth|Set-Content $Path};'
                + "Invoke-CandidateWorkpointChild -Arguments @{RunId='trial';NativeFamilyManifestJson='exact-record'};"
                + "Write-Output 'SCREENING_DISPATCH'")
            result = subprocess.run([shutil.which('pwsh'), '-NoProfile', '-NonInteractive', '-Command', script],
                cwd=root, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=30)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('scientific action failed', result.stderr)
            self.assertNotIn('SCREENING_DISPATCH', result.stdout)

    def test_te1_remeasures_focus_response_after_center_reclosure(self) -> None:
        source = RUNNER.read_text(encoding="utf-8-sig")
        reclose = source.index("Invoke-Te1WorkpointReclosure -Attempt")
        reflight = source.index("-Stage ('te1-reclosed-root-{0:D2}'", reclose)
        remeasure = source.index("-Stage ('te1-reclosed-response-{0:D2}'", reflight)
        next_root = source.index("continue", remeasure)
        self.assertLess(reclose, reflight)
        self.assertLess(reflight, remeasure)
        self.assertLess(remeasure, next_root)
        self.assertIn("$focusCoordinates.Clear();$focusDiagnostics.Clear()", source)
        remeasure_block = source[remeasure:next_root]
        self.assertIn("-ParticleCount 3 -FocusDiagnosticOnly", remeasure_block)
        self.assertIn("$responseReclosed=Invoke-Te1WorkpointReclosure", remeasure_block)
        self.assertIn("response_point=$true", remeasure_block)
        self.assertIn("te1-reclosed-response-reclosed-", remeasure_block)
        self.assertIn("converged=$false;focus_probe_only=$true", remeasure_block)
        self.assertNotIn("Read-CollectionGate", remeasure_block)
        self.assertNotIn("$focused=$remeasured", remeasure_block)
        self.assertIn("$bestFocused=$focused", source)
        self.assertIn("if(-not$focusConverged-and$null-ne$bestFocused)", source)
        self.assertIn("$bestWorkpointRun=$workpointRun;$bestWorkpointManifest=$workpointManifest", source)
        self.assertNotIn("$bestNativeRuntimeCheckpoint", source)
        self.assertIn("$workpointRun=$bestWorkpointRun;$workpointManifest=$bestWorkpointManifest", source)
        self.assertNotIn("$activeNativeRuntimeCheckpoint", source)
        reclosure_switch = source.index("$workpointRun=$reclosed.run;$workpointManifest=$reclosed.manifest")
        reset_best = source.index("$bestFocused=$null;$bestRootDiagnostic='';$bestRootFocusDiagnostic=''", reclosure_switch)
        reclosed_screening = source.index("$focused=if($reclosureCount-eq1-and$ReclosedRootScreeningRunPath)", reset_best)
        self.assertLess(reclosure_switch, reset_best)
        self.assertLess(reset_best, reclosed_screening)

    def test_missing_controlled_pair_is_a_condition_warning_not_a_failed_run(self) -> None:
        source = RUNNER.read_text(encoding="utf-8-sig")
        self.assertIn("function Complete-FocusResponseUnavailable", source)
        self.assertIn("warning_focus_response_unavailable__continue_parameter_scan", source)
        self.assertIn("if(-not$baselineFocusSample.available)", source)
        self.assertIn("if(-not$probeFocusSample.available)", source)
        self.assertIn("if(-not$sample.available)", source)
        self.assertIn("if(-not$remeasureSample.available)", source)

    def test_controlled_focus_pair_uses_bounded_three_particle_fallback(self) -> None:
        source = RUNNER.read_text(encoding="utf-8-sig")
        helper = source[source.index("function Resolve-DetectorFocusSample"):
                        source.index("function Invoke-Diagnostic")]
        self.assertIn("if([bool]$FormalSample.available)", helper)
        self.assertIn("half_span_percent=$focusPolicy.formal_half_span_percent;particle_count=[int]$FormalSample.particle_count", helper)
        self.assertIn("foreach($pair in $focusPolicy.fallback_pairs)", helper)
        self.assertIn("-ParticleCount $focusPolicy.fallback_particle_count -FocusDiagnosticOnly", helper)
        self.assertIn("$lastSample.reason=$focusPolicy.unavailable_reason", helper)
        self.assertNotIn("foreach($percent in @(10,5,", helper)
        self.assertIn("--baseline-focus-diagnostic", source)
        self.assertIn("formal_diagnostic=$rootDiagnostic", source)

    def test_te1_response_probe_uses_only_the_controlled_three_particle_pair(self) -> None:
        source = RUNNER.read_text(encoding="utf-8-sig")
        probe = source[source.index("$failureStage='te1_probe'"):
                       source.index("$failureStage='te1_continuous_root'")]
        self.assertIn(
            "-Variation $probeVariation -ParticleCount 3 -FocusDiagnosticOnly",
            probe,
        )

    def test_root_envelope_selection_precedes_one_formal_n100(self) -> None:
        source = RUNNER.read_text(encoding="utf-8-sig")
        root_loop = source[
            source.index("for($rootAttempt=1;"):
            source.index("$failureStage='te1_final_n100'")
        ]
        final = source[
            source.index("$failureStage='te1_final_n100'"):
            source.index("$failureStage='compare'")
        ]
        self.assertEqual(root_loop.count("-ParticleCount 13 -DiagnosticPurpose controlled_aberration"), 3)
        self.assertNotIn("Test-CollectionAccepted -Gate", root_loop)
        self.assertIn("evidence_scope=[string]$focused.evidence_scope", root_loop)
        self.assertIn("'msplatform.applications.mr_screening_admission','screening-evidence'", source)
        self.assertNotIn("switch($particleCount)", source)
        self.assertIn("$focusCoordinates.Add($baselineCoordinate);$focusCoordinates.Add($probeCoordinate)", source)
        self.assertIn("'--baseline-coordinate',[string]$rootCoordinate", source)
        self.assertIn("$remeasureCoordinate=[double]$remeasureVariationData.coordinate", source)
        self.assertIn("--baseline-coordinate',[string]$baselineCoordinate", source)
        self.assertIn("Final screening evidence belongs to a different TE1 coordinate.", source)
        self.assertNotIn("'focus_only_n3'", source)
        self.assertEqual(final.count("Invoke-Screening -Stage 'te1-final'"), 1)
        self.assertIn("Read-ScreeningEvidence -RunPath $FinalScreeningRunPath -Scope formal", final)
        self.assertIn("selected_envelope_screening=[ordered]@{", source)
        self.assertIn("root_screening_run_manifest=$(if($null-ne$focused)", source)

    def test_z0_is_classified_without_becoming_a_resolution_precondition(self) -> None:
        source = RUNNER.read_text(encoding="utf-8-sig")
        self.assertIn("function Read-FocusDiagnosticFeedback", source)
        self.assertIn("$rootZ0Classification=$finalFeedback.z0", source)
        self.assertIn("$workflowOutcome=$finalFeedback.qualification.workflow_outcome", source)
        self.assertNotIn("z0_mass_resolution_satisfied", source)



    def _run_field_dispatch(self, *, fail_provider=False, same_mirror=False, mismatched_handoff=False, native=False, step_override=None, same_numerics=True, basis=False, thin=False, reuse_full=False, tamper_context=False):
        shell = shutil.which("pwsh")
        if shell is None:
            self.skipTest("PowerShell 7 is required for field-dispatch behavior fixtures")
        source = RUNNER.read_text(encoding="utf-8-sig")
        def function(name):
            start = source.index("function " + name + " {")
            end = source.find("\nfunction ", start + 1)
            return source[start:end if end >= 0 else len(source)]
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "inputs").mkdir()
            (root / "results").mkdir()
            center_manifest = root / "run_manifest.json"
            center_manifest.write_text("{}", encoding="utf-8")
            binding = root / "center_binding.json"
            binding.write_text(json.dumps({"consumer_view": {"axis": "x"}} if thin else {}), encoding="utf-8")
            mode = "native_static_pa" if native else "comsol_static_scalar_v"
            field = {"mode": mode, "path": str(binding)}
            center = {"field_binding": field, "mirror_voltages_v": [0, 1, 2, 3, 4],
                      "stripe_biases_v": [-27, 54], "prism_voltages_v": [191, -190]}
            (root / "results" / "two_prism_trial_materialization.json").write_text(
                json.dumps(center), encoding="utf-8")
            (root / "inputs" / "contract.json").write_text("{}", encoding="utf-8")
            target = center["mirror_voltages_v"] if same_mirror else [0, 2, 4, 6, 8]
            variation = root / "variation.json"
            variation.write_text(json.dumps({"target_mirror_voltages_v": target}), encoding="utf-8")
            handoff = {"selected_workpoint": {"field_binding": field,
                       "voltages_v": [-27, 54, 191, -190]}}
            if mismatched_handoff:
                handoff["selected_workpoint"]["voltages_v"][2] = 192
            handoff_path = root / "handoff.json"
            handoff_path.write_text(json.dumps(handoff), encoding="utf-8")
            provider = root / "provider.ps1"
            provider_context = (
                "param([Parameter(Mandatory)]$RequestPath,[Parameter(Mandatory)]$RunDirectory,"
                "[Parameter(Mandatory)][switch]$Approved,[Parameter(Mandatory)]$PythonExe,"
                "[Parameter(Mandatory)]$HostContextJson)\n"
                "$context=$HostContextJson|ConvertFrom-Json;"
                "if($PythonExe-ne'fixture'-or$context.workspace-ne$fixture){throw 'native host context changed'}\n"
                if native else
                "param([Parameter(Mandatory)]$RequestPath,[Parameter(Mandatory)]$RunDirectory,"
                "[Parameter(Mandatory)][switch]$Approved,[Parameter(Mandatory)]$WorkspaceRoot,"
                "[Parameter(Mandatory)]$ArtifactRoot,[Parameter(Mandatory)]$PythonExe)\n"
                "if($WorkspaceRoot-ne$fixture-or$ArtifactRoot-ne$fixture-or$PythonExe-ne'fixture'){throw 'COMSOL execution roots changed'}\n"
            )
            provider.write_text(
                provider_context +
                "$global:providerCalls++;$request=Get-Content $RequestPath -Raw|ConvertFrom-Json\n"
                "if($request.mirror_reference_trial_manifest-ne$mirrorReferenceTrialManifest){throw 'reference changed'}\n"
                "if($request.mirror_contract_path-ne(Join-Path $fixture 'inputs/contract.json')){throw 'contract changed'}\n"
                + ("if($request.numerical_contract_path-ne$ContractPath){throw 'numerical contract changed'}\n" if native else "")
                + ("if(@($request.response_basis_paths.PSObject.Properties).Count-ne4){throw 'basis dropped'};"
                   "$kind=if($request.source_binding_path-eq'original-source-binding'){'refine'}else{'compose'};"
                   "$global:kinds+=,$kind;"
                   "$out=Join-Path $RunDirectory 'field_binding.json';"
                   "$b=@{parent=@{manifest=(Join-Path $RunDirectory 'run_manifest.json')}};"
                   "if($kind-eq'compose'){$b.materialization=@{base_binding=$request.source_binding_path}};"
                   "New-Item -ItemType Directory -Path $RunDirectory -Force|Out-Null;"
                   "$b|ConvertTo-Json -Depth 20|Set-Content $out;\n" if basis else
                   "if(@($request.candidate_voltages_v.s1,$request.candidate_voltages_v.s2,$request.candidate_voltages_v.p1,$request.candidate_voltages_v.p2)-join','-ne'-27,54,191,-190'){throw 'stale request voltages'}\n")
                +
                "New-Item -ItemType Directory -Path $RunDirectory -Force|Out-Null\n"
                "@{status='" + ("failed" if fail_provider else "success") + "';field_binding=" + ("$out" if basis else "'candidate-field.json'") + "}"
                "|ConvertTo-Json|Set-Content (Join-Path $RunDirectory 'summary.json')\n",
                encoding="utf-8")
            screening = root / "screening.ps1"
            screening.write_text(
                "param([Parameter(Mandatory)]$WorkpointRunPath,[Parameter(Mandatory)]$BunchSourceReceiptPath,"
                "[Parameter(Mandatory)]$CohortParticleCount,[Parameter(Mandatory)]$RunId,"
                "[Parameter(Mandatory)]$PythonExe,[Parameter(Mandatory)]$CompositionPlanPath,"
                "[Parameter(Mandatory)]$WorkspaceRoot,[Parameter(Mandatory)]$ArtifactRoot,"
                "$NativeCorridorBankRunPath,$MirrorVoltageVariationPath,$FieldBindingPath,$GeometryReviewRunPath,"
                "$TrajectoryStepScaleOverride,$DiagnosticPurpose,$LocalScopePath,$InitialCohortRunPath,"
                "[switch]$FocusDiagnosticOnly,$SimionExe)\n"
                "if($CompositionPlanPath-ne'frozen-plan'-or$WorkspaceRoot-ne$fixture-or"
                "$ArtifactRoot-ne$fixture-or$PythonExe-ne'fixture'){throw 'screening transport changed'}\n"
                "if(-not$FieldBindingPath){throw 'field missing'}\n"
                + ("if($GeometryReviewRunPath-ne'geometry-review'){throw 'geometry review missing'}\n" if native else "")
                +
                "$global:flightCalls++;$global:flownBindings+=@($FieldBindingPath);$global:flownScales+=@($TrajectoryStepScaleOverride)\n", encoding="utf-8")
            quote = lambda path: str(path).replace("'", "''")
            script = (
                "Set-StrictMode -Version Latest;$ErrorActionPreference='Stop'\n"
                + function("Test-SameResolvedPath") + function("Test-SameVoltageVector")
                + function("Resolve-ScreeningFieldBinding") + function("Invoke-Screening")
                + "function Get-QualifiedCenterSeedManifest {param($WorkpointRun,$Handoff) return $centerManifest}\n"
                + "function Get-WorkpointTrialMaterializationPath {param($ManifestPath) if($ManifestPath-ne$centerManifest){throw 'Wrong selected centre'}; Join-Path (Split-Path -Parent $centerManifest) 'results/two_prism_trial_materialization.json'}\n"
                + "function New-StageRunId {param($Activity,$Scope,$Subject) return $Subject}\n"
                + "function Read-ScreeningEvidence {param($RunPath,$Scope,$ExpectedWorkpointRun,$ExpectedSourceReceipt,$ExpectedNativeBankRun,$ExpectedVariation,$ExpectedFieldBindingPath) return @{} }\n"
                + "function Write-RunJson {param($Path,$Depth,$Value) $Value|ConvertTo-Json -Depth $Depth|Set-Content $Path}\n"
                + "function Invoke-CandidateScientificChild {param($Kind,$Arguments,$Operation)\n"
                + "$childRun=Join-Path $fixture ('runs/'+[string]$Arguments.RunId)\n"
                + "if($Operation-eq'field'){$invoke=@{};foreach($entry in $Arguments.GetEnumerator()){$invoke[$entry.Key]=$entry.Value};$null=$invoke.Remove('RunId');$invoke.RunDirectory=$childRun;& $fieldProviderRunner @invoke;"
                + "$summary=Get-Content (Join-Path $childRun 'summary.json') -Raw|ConvertFrom-Json;"
                + "if($summary.status-ne'success'){throw 'Candidate field scientific action failed'}}else{& $screeningRunner @Arguments}\n"
                + "return @{status='success';run_id=[string]$Arguments.RunId;run_directory=$childRun}}\n"
                + "function Assert-NativeStaticFieldBinding {param($BindingPath,$Voltages,$Variation,$ContractPath)}\n"
                + "function Invoke-ProjectPython {param($Arguments) if([string]$Arguments[2]-like'*resolve_voltage_authority*'){"
                + ("'true'" if reuse_full else "'false'") + ";return};"
                + ("'true'" if same_numerics else "'false'") + "}\n"
                + "function Protect-MrtofCandidateSourceRun {param($RunPath) $global:protected+=@($RunPath)}\n"
                + f"$fixture='{quote(root)}';$centerManifest='{quote(center_manifest)}';"
                + f"$ContractPath='{quote(root / 'inputs' / 'contract.json')}';"
                + f"$fieldProviderRunner='{quote(provider)}';$screeningRunner='{quote(screening)}';"
                + f"$handoff=Get-Content '{quote(handoff_path)}' -Raw|ConvertFrom-Json -AsHashtable;"
                + "$staticFieldMode=$true;$staticCandidateFields=@{};"
                + f"$TrajectoryStepScaleOverride={'$null' if step_override is None else step_override};"
                + f"$staticFieldRepresentation='{mode}';$GeometryReviewRunPath='geometry-review';"
                + "$NativeCorridorBankRunPath='';$python='fixture';$SimionExe='';"
                + "$artifactRoot=$fixture;$repoRoot=$fixture;$package=@{input_dir=(Join-Path $fixture 'inputs')};"
                + "$workspaceRoot=$fixture;$artifactWorkspaceRoot=$fixture;$compositionPlan='frozen-plan';$localScope=$null;"
                + f"$hostContext=@{{workspace=$(if(${str(tamper_context).lower()}){{'other'}}else{{$fixture}});python_executable=$python}};"
                + "$fieldProviderRequest=@{source_binding_path='original-source-binding';candidate_voltages_v=@{s1=0;s2=0;p1=0;p2=0}};"
                + "$FieldProviderRequestPath='frozen-full-request';"
                + ("$fieldProviderRequest.response_basis_paths=@{p1='p1';p2='p2';s1='s1';s2='s2'};" if basis else "")
                + "$mirrorReferenceTrialManifest='original-reference';"
                + "$capacitySession=@{status='active'};$global:protected=@();$global:providerCalls=0;$global:flightCalls=0;$global:flownBindings=@();$global:flownScales=@();$global:kinds=@();$caught='';\n"
                + "try {"
                + f"Invoke-Screening -Stage first -WorkpointRun $fixture -SourceReceipt source13 -Variation '{quote(variation)}' -ParticleCount 13 -DiagnosticPurpose controlled_aberration|Out-Null;"
                + ("$c=Get-Content (Join-Path $fixture 'results/two_prism_trial_materialization.json') -Raw|ConvertFrom-Json -AsHashtable;"
                   "$c.prism_voltages_v[0]=191.1;Write-RunJson -Path (Join-Path $fixture 'results/two_prism_trial_materialization.json') -Value $c -Depth 30;"
                   "$handoff.selected_workpoint.voltages_v[2]=191.1;" if basis else "")
                + f"Invoke-Screening -Stage second -WorkpointRun $fixture -SourceReceipt source100 -Variation '{quote(variation)}' -ParticleCount 100|Out-Null;"
                + (f"Invoke-Screening -Stage third -WorkpointRun $fixture -SourceReceipt source100 -Variation '{quote(variation)}' -ParticleCount 100|Out-Null;" if basis else "")
                + "} catch {$caught=$_.Exception.Message};"
                + "@{provider=$providerCalls;flights=$flightCalls;bindings=$flownBindings;scales=$flownScales;kinds=$kinds;protected=$protected;caught=$caught}|ConvertTo-Json -Compress"
            )
            completed = subprocess.run(
                [shell, "-NoProfile", "-NonInteractive", "-Command", script],
                cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=30, check=False)
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
            return json.loads(completed.stdout)

    def test_native_thin_center_never_flies_off_axis_and_matching_full_source_is_reused(self):
        result = self._run_field_dispatch(native=True, same_mirror=True, thin=True, reuse_full=True)
        self.assertEqual(result['caught'], '')
        self.assertEqual(result['provider'], 0)
        self.assertEqual(result['bindings'], ['original-source-binding', 'original-source-binding'])
        rebuilt = self._run_field_dispatch(native=True, same_mirror=True, thin=True)
        self.assertEqual(rebuilt['caught'], '')
        self.assertEqual(rebuilt['provider'], 1)
        self.assertEqual(rebuilt['bindings'], ['candidate-field.json', 'candidate-field.json'])

    def test_native_mirror_offset_is_built_once_and_ps_points_compose_from_it(self):
        result = self._run_field_dispatch(native=True, basis=True)
        self.assertEqual(result['caught'], '')
        self.assertEqual(result['kinds'], ['refine', 'compose'])
        self.assertEqual((result['provider'], result['flights']), (2, 3))
        self.assertNotEqual(result['bindings'][0], result['bindings'][1])
        self.assertEqual(result['bindings'][1], result['bindings'][2])
        self.assertEqual(len(result['protected']), 2)

    def test_failed_native_offset_does_not_enter_cache_consumer_protection(self):
        result = self._run_field_dispatch(native=True, basis=True, fail_provider=True)
        self.assertIn('scientific action failed', result['caught'])
        self.assertEqual(result['protected'], [])
        self.assertEqual(result['flights'], 0)

    def test_static_te1_solves_before_flight_and_reuses_binding_across_sources(self):
        result = self._run_field_dispatch()
        self.assertEqual(result["caught"], "")
        self.assertEqual((result["provider"], result["flights"]), (1, 2))
        self.assertEqual(result["bindings"], ["candidate-field.json", "candidate-field.json"])
        self.assertEqual(result["scales"], [None, None])

    def test_explicit_base_step_override_is_forwarded_to_every_screening(self):
        for scale in (1.0, 2.0, 4.0):
            result = self._run_field_dispatch(native=True, step_override=scale)
            self.assertEqual(result["caught"], "")
            self.assertEqual(result["scales"], [scale, scale])
        source = RUNNER.read_text(encoding="utf-8-sig")
        initial = source[source.index("$failureStage='n1_workpoint'"):
                         source.index("$workpointManifest=Assert-Manifest")]
        self.assertIn("$arguments.TrajectoryStepScale=[double]$TrajectoryStepScaleOverride", initial)
        self.assertIn("trajectory_step_scale_override=$TrajectoryStepScaleOverride", source)

    def test_static_provider_failure_blocks_all_flights(self):
        result = self._run_field_dispatch(fail_provider=True)
        self.assertEqual((result["provider"], result["flights"]), (1, 0))
        self.assertIn("scientific action failed", result["caught"])

    def test_static_same_mirror_reuses_actual_center_field_without_solve(self):
        result = self._run_field_dispatch(same_mirror=True)
        self.assertEqual(result["caught"], "")
        self.assertEqual((result["provider"], result["flights"]), (0, 2))
        self.assertEqual(result["bindings"][0], result["bindings"][1])
        self.assertTrue(result["bindings"][0].endswith("center_binding.json"))

    def test_static_mismatched_selected_center_ps_never_flies(self):
        result = self._run_field_dispatch(mismatched_handoff=True)
        self.assertEqual((result["provider"], result["flights"]), (0, 0))
        self.assertIn("different P/S", result["caught"])

    def test_native_te1_dispatches_before_flight_and_transports_geometry_review(self):
        result = self._run_field_dispatch(native=True)
        self.assertEqual(result["caught"], "")
        self.assertEqual((result["provider"], result["flights"]), (1, 2))

    def test_native_same_mirror_reuses_the_actual_flown_field(self):
        result = self._run_field_dispatch(native=True, same_mirror=True)
        self.assertEqual(result["caught"], "")
        self.assertEqual((result["provider"], result["flights"]), (0, 2))

    def test_native_same_mirror_old_default_not_registered_in_cache(self):
        result = self._run_field_dispatch(native=True, same_mirror=True, same_numerics=False)
        self.assertEqual(result["caught"], "")
        self.assertEqual((result["provider"], result["flights"]), (1, 2))
        self.assertEqual(result["bindings"], ["candidate-field.json", "candidate-field.json"])

    def test_native_reclosure_reuses_existing_seed_entry_without_old_columns_or_prior(self):
        shell = shutil.which("pwsh")
        if shell is None:
            self.skipTest("PowerShell 7 required")
        source = RUNNER.read_text(encoding="utf-8-sig")
        helper = source[source.index("function Invoke-Te1WorkpointReclosure {"):
                        source.index("function Read-CompletedTe1WorkpointReclosure {")]
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            results = root / "runs" / "reclose" / "results"
            results.mkdir(parents=True)
            materialization = root / "two_prism_trial_materialization.json"
            binding = root / "root_field.json"
            binding.write_text(json.dumps({"parent": {"manifest": "actual-parent-manifest"}}), encoding="utf-8")
            request = root / "request.json"
            request.write_text(json.dumps({"source_binding_path": "old-field", "run_id": "old-run"}), encoding="utf-8")
            materialization.write_text(json.dumps({"trajectory_profile": {
                "base_profile_id": "center_screening", "maximum_step_us": 0.0005,
            }, "field_binding": {"path": str(binding)},
                "stripe_biases_v": [-27, 54], "prism_voltages_v": [189, -189]}), encoding="utf-8")
            contract = root / "contract.json"
            contract.write_text(json.dumps({"simion": {"trajectory_profiles": {
                "center_screening": {"maximum_step_us": 0.002},
            }}}), encoding="utf-8")
            (results / "best_physical_workpoint_handoff.json").write_text(json.dumps({
                "status": "within_tolerance", "qualification": "workpoint_bunch_screening_authorized"}), encoding="utf-8")
            script = ("Set-StrictMode -Version Latest;$ErrorActionPreference='Stop';\n" + helper
                      + "function New-StageRunId {param($Activity,$Scope,$Subject) 'reclose'};"
                      f"function Get-WorkpointTrialMaterializationPath {{param($ManifestPath,[switch]$AllowColdHistorical) '{materialization}'}};"
                      "function Assert-WorkpointNativeFamily {param($ManifestPath)};function Assert-Manifest {param($RunPath,$Status,$Mode) if($Status-ne'success'){throw 'bad status'} 'manifest'};"
                      "function Read-CompletedTe1WorkpointReclosure {param($RunPath,$Variation) @{run=$RunPath}};"
                      "function Write-RunJson {param($Path,$Depth,$Value) $Value|ConvertTo-Json -Depth $Depth|Set-Content $Path};"
                      f"$artifactRoot='{str(root).replace(chr(39), chr(39)*2)}';"
                      f"$package=@{{input_dir='{root}'}};$staticFieldRepresentation='native_static_pa';"
                      "$TrajectoryStepScaleOverride=$null;$staticFieldMode=$true;$SimionExe='';$python='python';$sourceYOffsetMm=0;"
                      "$PrismControllerPolicyPath='';"
                      "$compositionPlan='frozen-plan';$localScope=$null;$workspaceRoot='workspace';$artifactWorkspaceRoot='artifacts';"
                      "$NativeFamilyManifestJson='';$NativeCorridorBankRunPath='';$NativeSystemRuntimeBundlePath='';"
                      "$GeometryReviewRunPath='geometry';$MirrorRunPath='mirror';$StripeRunPath='stripe';"
                      "$AcceleratorProviderReceiptPath='oa';$AcceleratorYAnchorMm=-55;"
                      "$oaComponentContractFrozen='frozen-oa-contract.json';$AcceleratorGeometryProfileId='closed_two_zone_compact_mr_axial_r3_gap1_4mm';"
                      f"$FieldProviderRequestPath='{request}';$CenterSourceReceiptPath='center-receipt';"
                      "function Invoke-CandidateWorkpointChild {param($Arguments) $global:received=$Arguments;return @{status='success';run_directory=$package.input_dir;manifest=@{path='manifest'}}};"
                      f"Invoke-Te1WorkpointReclosure -Attempt 1 -SeedManifest selected-actual-child -Variation absolute-target -CurrentContractPath '{contract}'|Out-Null;"
                      "$received|ConvertTo-Json -Compress")
            (root / "results").mkdir()
            (root / "results/best_physical_workpoint_handoff.json").write_text(json.dumps({
                "status": "within_tolerance", "qualification": "workpoint_bunch_screening_authorized"}), encoding="utf-8")
            completed = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", script],
                                       cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, check=False)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            received = json.loads(completed.stdout)
            self.assertEqual(received["SeedTrialManifest"], "selected-actual-child")
            self.assertEqual(received["MirrorVoltageVariationPath"], "absolute-target")
            actual_request = json.loads(Path(received["FieldProviderRequestPath"]).read_text(encoding="utf-8-sig"))
            self.assertEqual(actual_request["source_binding_path"], str(binding))
            self.assertEqual(actual_request["source_field_manifest"], "actual-parent-manifest")
            self.assertEqual(actual_request["mirror_reference_trial_manifest"], "selected-actual-child")
            self.assertEqual(actual_request["mirror_voltage_variation_path"], "absolute-target")
            self.assertEqual(actual_request["numerical_contract_path"], str(contract))
            self.assertEqual(actual_request["candidate_voltages_v"], {"s1": -27, "s2": 54, "p1": 189, "p2": -189})
            self.assertNotIn("run_id", actual_request)
            self.assertEqual(received["TrajectoryProfileId"], "center_screening")
            self.assertEqual(received["TrajectoryStepScale"], 0.25)
            self.assertEqual(received["AcceleratorComponentContractPath"], "frozen-oa-contract.json")
            self.assertEqual(received["AcceleratorGeometryProfileId"], "closed_two_zone_compact_mr_axial_r3_gap1_4mm")
            self.assertEqual(received["CompositionPlanPath"], "frozen-plan")
            self.assertEqual(received["WorkspaceRoot"], "workspace")
            self.assertEqual(received["ArtifactRoot"], "artifacts")
            self.assertFalse(set(received) & {"NativeFamilyManifestJson", "InitialWorkpointManifest",
                                            "PriorPrismDecisionManifest", "StripeColumnTrialManifests"})

    def test_native_provider_failure_never_flies(self):
        result = self._run_field_dispatch(native=True, fail_provider=True)
        self.assertEqual((result["provider"], result["flights"]), (1, 0))
        self.assertIn("scientific action failed", result["caught"])

    def test_native_provider_rejects_tampered_host_context_before_flight(self):
        result = self._run_field_dispatch(native=True, tamper_context=True)
        self.assertEqual((result["provider"], result["flights"]), (0, 0))
        self.assertIn("native host context changed", result["caught"])

    def test_static_provider_role_selects_numerical_mode_and_broker_kind(self):
        shell = shutil.which("pwsh")
        if shell is None:
            self.skipTest("PowerShell 7 required")
        source = RUNNER.read_text(encoding="utf-8-sig")
        start = source.index("  switch($fieldProviderRequest.role)")
        end = source.index("  if($fieldProviderRequest.ContainsKey", start)
        for role, expected in (("mrtof_native_static_field_provider_request", "native_static_pa"),
                               ("mrtof_same_mesh_field_provider_request", "comsol_static_scalar_v"),
                               ("unknown", None)):
            script = ("Set-StrictMode -Version Latest;$ErrorActionPreference='Stop';"
                      "$staticFieldRepresentation='comsol_static_scalar_v';"
                      f"$fieldProviderRequest=@{{role='{role}'}};$packageRoot=(Get-Location).Path;$caught='';try{{\n"
                      + source[start:end] + "}catch{$caught=$_.Exception.Message};"
                      "@{mode=$staticFieldRepresentation;caught=$caught}|ConvertTo-Json -Compress")
            result = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", script],
                                    cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8",
                                    timeout=30, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            value = json.loads(result.stdout)
            if expected is None:
                self.assertIn("Unsupported", value["caught"])
            else:
                self.assertEqual(value["mode"], expected)
                self.assertEqual(value["caught"], "")
        self.assertIn("$providerKind='field_simion'", source)
        self.assertIn("$providerKind='field_comsol'", source)

    def _native_evidence_authority(self, mutation=None, *, rebased=False, strict_numerics=False):
        from msplatform.components.multi_reflection_tof import voltage_authority
        from msplatform.applications import mr_screening_admission as admission
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            origin_path, actual_path = root / "origin.json", root / "actual.json"
            origin_path.write_text("{}", encoding="utf-8")
            other = root / "other.json"
            other.write_text('{"other":true}', encoding="utf-8")
            source = {"mode": "native_static_pa", "manifest": str(root / "origin_manifest.json"),
                      "authority": {"analyzer_electrode_voltages_v": [0] * 20},
                      "geometry": {"physical": "same"}, "grid": {"pitch_mm": [0.5, 1, 1]},
                      "native_solver_numerics": {"boundary_mode": "grounded_enclosure", "solver": "SIMION2020", "surface": "fractional", "refine_stopping": "installed_default"},
                      "refinement_windows": [{"name": "window", "grid": {"pitch_mm": [0.25, 0.25, 0.2]},
                                              "native_solver_numerics": {"boundary_mode": "x_mirror_five_faces", "solver": "SIMION2020", "surface": "fractional", "refine_stopping": "installed_default"},
                                              "active_box_mm": [[-20, 20], [-99, 389], [-324, 324]]}],
                      "instances": [{"role": name, "origin_mm": [0, 0, 0], "record": {"bytes": 1, "sha256": name}}
                                    for name in ("global_fallback", "native_corridor", "accelerator", "detector")]}
            values = [-27, 54, 191, -190]
            expected = voltage_authority.resolve_voltage_authority(source["authority"], dict(zip(("s1", "s2", "p1", "p2"), values)),
                                                    mirror_voltages_v=[0, 1, 2, 3, 4])
            actual = copy.deepcopy(source)
            actual.update(authority=expected, manifest=str(root / "run_manifest.json"))
            numerical_contract = root / "numerical.json"
            numerical_contract.write_text(json.dumps({"simion": {"numerical_profiles": {"native_static_field": {
                "refine": {"convergence_v": 1e-5}}}}}), encoding="utf-8")
            if strict_numerics:
                for level in (actual, *actual["refinement_windows"]):
                    level["native_solver_numerics"].update(refine_stopping="contract_convergence", convergence_v=1e-5)
            if mutation == "voltage":
                actual["authority"] = copy.deepcopy(expected)
                actual["authority"]["analyzer_electrode_voltages_v"][18] = 1
            elif mutation == "grid":
                actual["grid"]["pitch_mm"][1] = 0.5
            elif mutation == "collision":
                actual["instances"][2]["record"]["sha256"] = "different"
            elif mutation == "geometry":
                actual["geometry"]["physical"] = "different"
            elif mutation in ("surface", "boundary"):
                key = "surface" if mutation == "surface" else "boundary_mode"
                actual["refinement_windows"][0]["native_solver_numerics"][key] = "different"
            elif mutation == "stopping":
                actual["refinement_windows"][0]["native_solver_numerics"]["convergence_v"] = 1e-7
            request = {"schema_version": 1, "role": "mrtof_native_static_field_provider_request",
                       "source_binding_path": str(origin_path), "source_field_manifest": source["manifest"]}
            provider_source = copy.deepcopy(source)
            if rebased:
                provider_source["manifest"] = str(root / "current_anchor_manifest.json")
                provider_source["authority"] = voltage_authority.resolve_voltage_authority(source["authority"],
                    {"s1": -26, "s2": 53, "p1": 189, "p2": -189}, mirror_voltages_v=[0, 1, 2, 3, 4])
            if mutation == "source":
                provider_source["geometry"]["physical"] = "different"
            elif mutation == "source_grid":
                provider_source["refinement_windows"][0]["grid"]["pitch_mm"][2] = 0.25
            elif mutation == "source_collision":
                provider_source["instances"][2]["record"]["sha256"] = "different"
            request_path = root / "request.json"
            request_path.write_text(json.dumps(request), encoding="utf-8")
            frozen = root / "frozen_request.json"
            frozen_source = root / "source_binding.json"
            provider_path = other if rebased or mutation == "source" else origin_path
            frozen_source.write_bytes(provider_path.read_bytes())
            frozen.write_text(json.dumps(dict(request, source_binding_path=str(provider_path),
                source_field_manifest=provider_source["manifest"],
                candidate_voltages_v=dict(zip(("s1", "s2", "p1", "p2"), values)),
                mirror_reference_trial_manifest="fixed-original-reference",
                mirror_voltage_variation_path="absolute-variation")), encoding="utf-8")
            (root / "run_config.json").write_text(json.dumps({"inputs": {
                "request": str(frozen), "source_binding": str(frozen_source)}}), encoding="utf-8")
            def derive(q, authority):
                self.assertEqual(q["candidate_voltages_v"], dict(zip(("s1", "s2", "p1", "p2"), values)))
                self.assertEqual(q["mirror_reference_trial_manifest"], "fixed-original-reference")
                self.assertEqual(q["mirror_voltage_variation_path"], "absolute-variation")
                return voltage_authority.resolve_voltage_authority(authority, q["candidate_voltages_v"],
                                                    mirror_voltages_v=[0, 1, 2, 3, 4]), {}
            if mutation == "source_voltage":
                provider_source["authority"]["analyzer_electrode_voltages_v"][18] = 1
            def load(path):
                return copy.deepcopy(source if path == origin_path else
                                     provider_source if path == frozen_source else actual)
            with patch.object(admission, "load_binding", side_effect=load), \
                    patch.object(admission, "_record") as record, patch.object(admission, "derive_reference_field_authority", side_effect=derive), \
                    patch.object(sys, "argv", ["check", str(actual_path), str(request_path), json.dumps(values),
                                               "absolute-variation", "active-contract", "fixed-original-reference",
                                               str(numerical_contract) if strict_numerics else ""]):
                admission.validate_native_requested_field(actual_path, request_path, values, "absolute-variation", "active-contract", "fixed-original-reference", str(numerical_contract) if strict_numerics else "")
                self.assertEqual(record.call_args_list, [
                    unittest.mock.call(Path(actual["manifest"]), frozen),
                    unittest.mock.call(Path(actual["manifest"]), frozen_source)])

    def test_native_evidence_reuses_real_authority_and_sealed_provider_request(self):
        self._native_evidence_authority()

    def test_native_evidence_accepts_sealed_staged_current_anchor_source(self):
        self._native_evidence_authority(rebased=True)

    def test_native_evidence_accepts_only_contract_owned_stopping_change(self):
        self._native_evidence_authority(strict_numerics=True)
        self._native_evidence_authority(rebased=True, strict_numerics=True)
        for mutation in ("grid", "geometry", "collision", "surface", "boundary", "stopping"):
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                self._native_evidence_authority(mutation, strict_numerics=True)

    def test_native_evidence_rejects_full_voltage_geometry_grid_collision_and_source_mismatch(self):
        for mutation in ("voltage", "geometry", "grid", "collision", "source",
                         "source_grid", "source_collision", "source_voltage"):
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                self._native_evidence_authority(mutation)

    def _selected_manifest_from_real_lineage_schema(self, *, corrupt_output=False, duplicate=False, seed_only=False, bad_sha=False, wrong_voltage=False, historical=False):
        shell = shutil.which("pwsh")
        if shell is None:
            self.skipTest("PowerShell 7 required")
        source = RUNNER.read_text(encoding="utf-8-sig")
        def helper(name):
            start = source.index("function " + name + " {")
            end = source.find("\nfunction ", start + 1)
            return source[start:end if end >= 0 else len(source)]
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "results").mkdir()
            bindings = [root / "other_binding.json", root / "selected_binding.json"]
            for path in bindings:
                path.write_text("{}", encoding="utf-8")
            children = []
            selected_manifest = None
            for ordinal, binding in enumerate(bindings, 1):
                child = root / f"child{ordinal}"
                child.mkdir()
                materialization = child / "two_prism_trial_materialization.json"
                materialization.write_text(json.dumps({"field_binding": {"mode": "native_static_pa",
                    "path": str(bindings[1] if duplicate else binding)},
                    "stripe_biases_v": [-27, 54], "prism_voltages_v": [192, -190]}), encoding="utf-8")
                manifest = child / "run_manifest.json"
                from msplatform.io.manifest_records import file_record
                owner = 'multi_reflection_tof' if historical else 'instrument_assembly'
                mode = 'finite_3d_two_prism_voltage_trial' if historical else 'oa_mr'
                config = child / 'run_config.json'
                config.write_text(json.dumps(dict(project=owner, mode=mode)), encoding='utf-8')
                manifest.write_text(json.dumps(dict(project=owner, mode=mode, status='success',
                    run_config=file_record(config), outputs=[file_record(materialization)])), encoding='utf-8')
                children.append({"iteration": ordinal, "child_manifest": str(manifest),
                                 "child_manifest_sha256": "0" * 64 if bad_sha else hashlib.sha256(manifest.read_bytes()).hexdigest()})
                if ordinal == 2:
                    selected_manifest = manifest
                    if corrupt_output:
                        materialization.write_text("{}", encoding="utf-8")
            lineage = root / "results" / "iteration_lineage.json"
            lineage.write_text(json.dumps({"children": [] if seed_only else children,
                **({"root_workpoint_manifest": {"path": str(selected_manifest),
                    "sha256": hashlib.sha256(selected_manifest.read_bytes()).hexdigest()}} if seed_only else {})}), encoding="utf-8")
            (root / "run_manifest.json").write_text(json.dumps({"outputs": [{"path": str(lineage),
                "sha256": hashlib.sha256(lineage.read_bytes()).hexdigest()}]}), encoding="utf-8")
            handoff = {"selected_history_ordinal": 2, "selected_workpoint": {
                "field_binding": {"mode": "native_static_pa", "path": str(bindings[1])},
                "voltages_v": [-27, 54, 999 if wrong_voltage else 192, -190]}}
            script = ("Set-StrictMode -Version Latest;$ErrorActionPreference='Stop';$staticFieldMode=$true;\n"
                      + f"$python='{sys.executable}';"
                      + "function Invoke-ProjectPython {param([string[]]$Arguments) "
                      + "& $python -B -c 'import sys;from msplatform.applications.mr_screening_admission import main;sys.argv=sys.argv[2:];main()' @Arguments;"
                      + "if($LASTEXITCODE-ne0){throw 'Centre admission failed'}}"
                      + helper("Get-QualifiedCenterSeedManifest")
                      + f"$handoff=ConvertFrom-Json -AsHashtable @'\n{json.dumps(handoff)}\n'@;"
                      + "$caught='';$selected='';try{"
                      + f"$selected=Get-QualifiedCenterSeedManifest -WorkpointRun '{str(root)}' -Handoff $handoff"
                      + "}catch{$caught=$_.Exception.Message};@{selected=$selected;caught=$caught}|ConvertTo-Json -Compress")
            result = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", script],
                                    cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", timeout=30, check=False,
                                    env={**__import__("os").environ, "PYTHONPATH": str(REPO_ROOT / "src")})
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout), str(selected_manifest)

    def test_selected_native_child_uses_manifest_output_not_missing_lineage_materialization(self):
        result, expected = self._selected_manifest_from_real_lineage_schema()
        self.assertEqual(result["caught"], "")
        self.assertEqual(Path(result["selected"]), Path(expected))

    def test_noop_reclosure_identifies_its_actual_root_seed_without_fabricating_child(self):
        result, expected = self._selected_manifest_from_real_lineage_schema(seed_only=True)
        self.assertEqual(result["caught"], "")
        self.assertEqual(Path(result["selected"]), Path(expected))

    def test_te1_reclosure_uses_each_actual_screened_center_not_the_old_qualified_seed(self):
        source = RUNNER.read_text(encoding="utf-8-sig")
        self.assertIn("[string]$focused.result.cohort_run_manifest", source)
        self.assertIn("[string]$remeasured.result.cohort_run_manifest", source)
        self.assertIn("return Read-CompletedTe1WorkpointReclosure -RunPath $childRun -Variation $Variation", source)

    def test_selected_native_child_rejects_changed_materialization_or_duplicate_matches(self):
        result, _ = self._selected_manifest_from_real_lineage_schema(corrupt_output=True)
        self.assertIn("Centre admission failed", result["caught"])
        result, _ = self._selected_manifest_from_real_lineage_schema(duplicate=True)
        self.assertIn("Centre admission failed", result["caught"])

    def test_selected_center_transport_preserves_historical_owner_and_rejects_bad_identity_or_drive(self):
        result, expected = self._selected_manifest_from_real_lineage_schema(historical=True)
        self.assertEqual(result['caught'], '')
        self.assertEqual(Path(result['selected']), Path(expected))
        for mutation in ('bad_sha', 'wrong_voltage'):
            with self.subTest(mutation=mutation):
                result, _ = self._selected_manifest_from_real_lineage_schema(**{mutation: True})
                self.assertEqual(result['selected'], '')
                self.assertIn('Centre admission failed', result['caught'])

    def test_no_field_center_keeps_ordinal_and_recovery_probe_semantics(self):
        shell = shutil.which('pwsh')
        if shell is None:
            self.skipTest('PowerShell 7 required')
        source = RUNNER.read_text(encoding='utf-8-sig')
        start = source.index('function Get-QualifiedCenterSeedManifest {')
        end = source.index('\nfunction ', start + 1)
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'results').mkdir()
            manifest = root / 'child_manifest.json'
            manifest.write_text('{}')
            materialization = root / 'materialization.json'
            materialization.write_text(json.dumps(dict(stripe_biases_v=[-27, 54], prism_voltages_v=[192, -190])))
            (root / 'results' / 'iteration_lineage.json').write_text(json.dumps(dict(children=[dict(
                iteration=1, child_manifest=str(manifest), materialization=str(materialization))])))
            for ordinal in (1, 3):
                handoff = dict(selected_history_ordinal=ordinal, selected_workpoint=dict(voltages_v=[-27,54,192,-190]))
                script = ("Set-StrictMode -Version Latest;$ErrorActionPreference='Stop';$staticFieldMode=$false;"
                    + source[start:end] + f"$handoff=ConvertFrom-Json -AsHashtable @'\n{json.dumps(handoff)}\n'@;"
                    + f"Get-QualifiedCenterSeedManifest -WorkpointRun '{root}' -Handoff $handoff")
                result = subprocess.run([shell, '-NoProfile', '-NonInteractive', '-Command', script],
                    cwd=root, capture_output=True, text=True, timeout=30, check=False)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(Path(result.stdout.strip()), manifest)

    def test_best_focused_fallback_preserves_actual_field_for_final_cohort(self):
        shell = shutil.which("pwsh")
        if shell is None:
            self.skipTest("PowerShell 7 is required for fallback behavior fixture")
        source = RUNNER.read_text(encoding="utf-8-sig")
        start = source.index("  if(-not$focusConverged-and$null-ne$bestFocused){")
        end = source.index("  $failureStage='te1_final_n100'", start)
        script = (
            "Set-StrictMode -Version Latest;$ErrorActionPreference='Stop';"
            "$focusConverged=$false;$bestFocused=@{envelope_available=$true;field_binding='best-actual-field'};"
            "$focused=@{field_binding='latest-rejected-field'};"
            "$bestRootDiagnostic='best-diagnostic';$bestRootFocusDiagnostic='best-focus';$bestRootCoordinate=1;"
            "$bestRootVariation='best-variation';$bestWorkpointRun='best-workpoint';"
            "$bestWorkpointManifest='best-manifest';$bestHandoff=@{};"
            "$bestFocusContractPath='best-contract';$bestFocusContract=@{};"
            "$bestQualifiedCenterSeedManifest='best-center';\n" + source[start:end]
            + "@{binding=$selectedEnvelope.field_binding;variation=$rootVariation;workpoint=$workpointRun;center=$qualifiedCenterSeedManifest}|ConvertTo-Json -Compress"
        )
        completed = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", script],
                                   cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", timeout=30, check=False)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(json.loads(completed.stdout),
                         {"binding": "best-actual-field", "variation": "best-variation",
                          "workpoint": "best-workpoint", "center": "best-center"})


    def _static_evidence_binding(self, *, stale_source=False, wrong_selected_binding=False,
                                 selected_center_variation=False, wrong_mirror=False):
        shell = shutil.which("pwsh")
        if shell is None:
            self.skipTest("PowerShell 7 is required for static source identity fixtures")
        source = RUNNER.read_text(encoding="utf-8-sig")
        helpers = source[source.index("function Test-SameResolvedPath"):
                         source.index("function Read-ScreeningEvidence")]
        invoke_start = source.index("function Invoke-ProjectPython {")
        helpers += source[invoke_start:source.index("\nfunction ", invoke_start + 1)]
        helpers += "$python='" + sys.executable.replace("'", "''") + "';\n"
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            paths = {name: root / name for name in
                     ("source", "workpoint", "cohort", "center", "mirror", "stripe", "oa", "provider")}
            for path in paths.values():
                (path / "results").mkdir(parents=True)
                (path / "inputs").mkdir()
                (path / "run_manifest.json").write_text("{}", encoding="utf-8")
            authority = root / "authority.json"
            authority.write_text("{}", encoding="utf-8")
            original = root / "original-field.json"
            other = root / "other-mesh-field.json"
            original.write_text(json.dumps({"export_manifest": "third-mesh"}), encoding="utf-8")
            other.write_text(json.dumps({"export_manifest": "middle-mesh"}), encoding="utf-8")
            actual = root / "actual-field.json"
            actual.write_text(json.dumps({"export_manifest": str(paths["provider"] / "run_manifest.json"),
                                         "assembly_manifest": str(authority),
                                         "collision_manifest": str(authority)}), encoding="utf-8")
            (paths["provider"] / "run_config.json").write_text(json.dumps({
                "parameters": {"source_binding_path": str(other if stale_source else original)}}),
                encoding="utf-8")
            # Geometry is deliberately identical: only the saved FEM source changes.
            original.write_text(json.dumps({"export_manifest": "third-mesh",
                                           "assembly_manifest": str(authority),
                                           "collision_manifest": str(authority)}), encoding="utf-8")
            source_receipt = paths["source"] / "results" / "receipt.json"
            source_receipt.write_text("{}", encoding="utf-8")
            oa_receipt = paths["oa"] / "results" / "receipt.json"
            oa_receipt.write_text("{}", encoding="utf-8")
            contract = paths["workpoint"] / "inputs" / "contract.json"
            contract.write_text("{}", encoding="utf-8")
            variation = root / "variation.json"
            variation.write_text(json.dumps({"target_mirror_voltages_v": [0, 1, 2, 3, 4]}),
                                 encoding="utf-8")
            (paths["workpoint"] / "run_config.json").write_text(json.dumps({
                "inputs": {} if selected_center_variation else {"terminal_time_mirror_voltage_variation": str(variation)},
                "parameters": {}}), encoding="utf-8")
            (paths["workpoint"] / "results" / "best_physical_workpoint_handoff.json").write_text(
                json.dumps({"selected_workpoint": {"voltages_v": [-27, 54, 191, -190]}}),
                encoding="utf-8")
            (paths["center"] / "run_config.json").write_text(json.dumps({"inputs": {
                "mirror_run_manifest": str(paths["mirror"] / "run_manifest.json"),
                "stripe_run_manifest": str(paths["stripe"] / "run_manifest.json"),
                "terminal_time_mirror_voltage_variation": str(variation)}}), encoding="utf-8")
            cohort_variation = root / "cohort_variation.json"
            cohort_variation.write_text(json.dumps({"target_mirror_voltages_v":
                [0, 1, 2, 3, 5] if wrong_mirror else [0, 1, 2, 3, 4]}), encoding="utf-8")
            (paths["cohort"] / "run_config.json").write_text(json.dumps({"inputs": {
                "static_field_binding": str(actual),
                "bunch_source_run_manifest": str(paths["source"] / "run_manifest.json"),
                "mirror_run_manifest": str(paths["mirror"] / "run_manifest.json"),
                "stripe_run_manifest": str(paths["stripe"] / "run_manifest.json"),
                "accelerator_run_manifest": str(paths["oa"] / "run_manifest.json"),
                "trajectory_contract": str(contract),
                "terminal_time_mirror_voltage_variation": str(cohort_variation)}}), encoding="utf-8")
            (paths["cohort"] / "summary.json").write_text(json.dumps({
                "stripe_biases_v": [-27, 54], "prism_voltages_v": [191, -190]}), encoding="utf-8")
            request_path = root / "field_request.json"
            request_path.write_text(json.dumps({"source_binding_path": str(original)}), encoding="utf-8")
            quote = lambda path: str(path).replace("'", "''")
            script = (
                "Set-StrictMode -Version Latest;$ErrorActionPreference='Stop';$staticFieldMode=$true;$staticFieldRepresentation='comsol_static_scalar_v';\n"
                + helpers
                + "function Get-QualifiedCenterSeedManifest {param($WorkpointRun,$Handoff) return $centerManifest}\n"
                + f"$centerManifest='{quote(paths['center'] / 'run_manifest.json')}';"
                + f"$AcceleratorProviderReceiptPath='{quote(oa_receipt)}';"
                + f"$fieldProviderRequest=@{{source_binding_path='{quote(original)}'}};$FieldProviderRequestPath='{quote(request_path)}';"
                + "$caught='';try {"
                + f"Assert-ScreeningEvidenceBinding -CohortRun '{quote(paths['cohort'])}' "
                + f"-ExpectedWorkpointRun '{quote(paths['workpoint'])}' "
                + f"-ExpectedSourceReceipt '{quote(source_receipt)}' -ExpectedNativeBankRun '' "
                + f"-ExpectedVariation '{'' if selected_center_variation else quote(variation)}' "
                + f"-ExpectedFieldBindingPath '{quote(other if wrong_selected_binding else actual)}'"
                + "} catch {$caught=$_.Exception.Message};@{caught=$caught}|ConvertTo-Json -Compress"
            )
            completed = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", script],
                                       cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, check=False)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            return json.loads(completed.stdout)["caught"] + completed.stderr

    def test_static_resume_accepts_actual_candidate_from_current_fem_source(self):
        self.assertEqual(self._static_evidence_binding(), "")

    def test_static_resume_rejects_other_fem_mesh_even_with_same_geometry_and_voltages(self):
        self.assertIn("different FEM source binding", self._static_evidence_binding(stale_source=True))

    def test_static_final_resume_requires_the_exact_selected_envelope_binding(self):
        self.assertIn("different actual static field", self._static_evidence_binding(wrong_selected_binding=True))

    def test_static_resume_inherits_selected_child_variation_not_missing_parent_key(self):
        self.assertEqual(self._static_evidence_binding(selected_center_variation=True), "")
        self.assertIn("different mirror voltages", self._static_evidence_binding(
            selected_center_variation=True, wrong_mirror=True))

    def test_static_workpoint_requires_canonical_runtime_not_workflow_and_keeps_copy_guard(self):
        from msplatform.applications import mr_screening_admission as admission
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root/'results').mkdir()
            source = root/'source.json'
            source.write_text('{}')
            request_path = root/'request.json'
            request_path.write_text(json.dumps(dict(source_binding_path=str(source))))
            runtime = root/'mrtof_runtime_receipt.json'
            runtime.write_text('{"canonical":true}')
            copied = root/'copied_receipt.json'
            copied.write_bytes(runtime.read_bytes())
            wrong = root/'workflow_receipt.json'
            wrong.write_text('{}')
            provider = root/'provider_manifest.json'
            provider.write_text(json.dumps(dict(outputs=[dict(path=str(runtime),
                sha256=hashlib.sha256(runtime.read_bytes()).hexdigest())])))
            (root/'run_manifest.json').write_text('{}')
            (root/'results/best_physical_workpoint_handoff.json').write_text('{}')
            _bind_gate_fixture(root)
            config = dict(parameters=dict(corridor_field='native_static_pa'), inputs=dict(
                field_provider_request=str(request_path), accelerator_run_manifest=str(provider),
                accelerator_provider_receipt=str(copied), mirror_run_manifest=str(root/'run_manifest.json'),
                stripe_run_manifest=str(root/'run_manifest.json')))
            (root/'run_config.json').write_text(json.dumps(config))
            request = dict(workpoint_run=str(root), geometry=str(root), mirror=str(root), stripe=str(root),
                provider_receipt=str(runtime), runtime_bundle='', contract='', static_field_mode=True,
                static_field_representation='native_static_pa', source_binding=str(source),
                field_provider_request=str(request_path))
            (root/'inputs').mkdir()
            (root/'inputs/contract.json').write_text(json.dumps(dict(downstream_fixed_grid_workpoint_profile=dict(
                jacobian_relative_step_tiers=dict(coarse=.01, medium=.001, fine=.0001,
                    medium_maximum_scaled_residual=10., fine_maximum_scaled_residual=2.)))))
            with patch.object(admission, 'selected_static_center', return_value=dict(config=config)), \
                 patch.object(admission, 'verify_run_manifest'):
                before = {path: path.read_bytes() for path in root.rglob('*') if path.is_file()}
                admission.validate_workpoint_physical_binding(request)
                with self.assertRaisesRegex(ValueError, 'different accelerator provider authority'):
                    admission.validate_workpoint_physical_binding(dict(request, provider_receipt=str(wrong)))
                self.assertEqual({path: path.read_bytes() for path in before}, before)
                copied.write_text('{}')
                with self.assertRaisesRegex(ValueError, 'differs from the actually flown receipt'):
                    admission.validate_workpoint_physical_binding(request)

    @unittest.skipUnless(shutil.which('pwsh'), 'PowerShell 7 required')
    def test_actual_admission_dispatch_reads_exact_gate_and_native_workpoint_without_writing(self):
        source = RUNNER.read_text(encoding='utf-8-sig')
        helpers = ''
        for name in ('Invoke-ProjectPython', 'Read-CollectionGate', 'Read-CenterWorkpointGate', 'Assert-WorkpointPhysicalBinding'):
            start = source.index('function '+name+' {')
            helpers += source[start:source.index('\nfunction ', start+1)]+'\n'
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root/'results').mkdir()
            gate = root/'results/bunch_collection_gate.json'
            gate.write_text(json.dumps(dict(role='mrtof_bunch_collection_gate', hard_stop=False,
                continue_downstream=True, status='accepted')))
            _bind_gate_fixture(root)
            bundle = root/'bundle.json'
            bundle.write_text('{}')
            contract = root/'contract.json'
            contract.write_text('{}')
            problem = dict(geometry=str(root), mirror=str(root), stripe=str(root),
                accelerator_provider_receipt=str(gate), native_system_runtime_bundle=str(bundle),
                contract_sha256=hashlib.sha256(contract.read_bytes()).hexdigest())
            config = root/'run_config.json'
            config.write_text(json.dumps(dict(parameters=dict(native_recovery_problem=problem))))
            workpoint = root/'workpoint'
            (workpoint/'inputs').mkdir(parents=True)
            frozen = workpoint/'inputs/contract.json'
            frozen.write_text(json.dumps(dict(downstream_fixed_grid_workpoint_profile=dict(
                jacobian_relative_step_tiers=dict(coarse=.01, medium=.001, fine=.0001,
                    medium_maximum_scaled_residual=10., fine_maximum_scaled_residual=2.)))))
            contract.write_bytes(frozen.read_bytes())
            problem['contract_sha256'] = hashlib.sha256(frozen.read_bytes()).hexdigest()
            config = workpoint/'run_config.json'
            config.write_text(json.dumps(dict(project='multi_reflection_tof',
                mode='downstream_fixed_grid_workpoint_iteration', parameters=dict(native_recovery_problem=problem))))
            record = lambda path: dict(path=str(path), bytes=path.stat().st_size,
                sha256=hashlib.sha256(path.read_bytes()).hexdigest())
            family = dict(record(bundle), exists=True)
            (workpoint/'run_manifest.json').write_text(json.dumps(dict(project='multi_reflection_tof',
                mode='downstream_fixed_grid_workpoint_iteration', status='success', run_config=record(config),
                inputs=dict(contract=record(frozen), native_family_manifest=family), outputs=[])))
            before = {path: path.read_bytes() for path in root.rglob('*') if path.is_file()}
            quote = lambda value: "'"+str(value).replace("'", "''")+"'"
            script = ("Set-StrictMode -Version Latest;$ErrorActionPreference='Stop';$staticFieldMode=$false;"
                + '$python='+quote(sys.executable)+';\n'+helpers + '$nativeFamilyManifest='+quote(json.dumps(family))+'|ConvertFrom-Json -AsHashtable;'
                + '$result=@{cohort_run_manifest='+quote(root/'run_manifest.json')+';cohort_collection_gate='+quote(gate)+'};'
                + '$gate=Read-CollectionGate -ScreeningResult $result;'
                + 'Assert-WorkpointPhysicalBinding -WorkpointRun '+quote(workpoint)+' -ExpectedGeometryRun '+quote(root)
                + ' -ExpectedMirrorRun '+quote(root)+' -ExpectedStripeRun '+quote(root)
                + ' -ExpectedProviderReceipt '+quote(gate)+' -ExpectedRuntimeBundle '+quote(bundle)+' -ExpectedContract '+quote(contract)+';'
                + '$wrong="";try{Assert-WorkpointPhysicalBinding -WorkpointRun '+quote(workpoint)
                + ' -ExpectedGeometryRun '+quote(root/'results')+' -ExpectedMirrorRun '+quote(root)
                + ' -ExpectedStripeRun '+quote(root)+' -ExpectedProviderReceipt '+quote(gate)
                + ' -ExpectedRuntimeBundle '+quote(bundle)+'}catch{$wrong=$_.Exception.Message};'
                + '@{status=$gate.status;wrong=$wrong}|ConvertTo-Json -Compress')
            completed = subprocess.run([shutil.which('pwsh'), '-NoProfile', '-Command', script],
                cwd=root, capture_output=True, text=True, encoding='utf-8', timeout=30)
            self.assertEqual(completed.returncode, 0, completed.stdout+completed.stderr)
            result = json.loads(completed.stdout)
            self.assertEqual(result['status'], 'accepted')
            self.assertIn('failed', result['wrong'])
            self.assertEqual({path: path.read_bytes() for path in before}, before)
            from msplatform.applications import mr_screening_admission as admission
            with self.assertRaisesRegex(ValueError, 'another cohort'):
                admission.read_collection_gate(dict(cohort_run_manifest=str(root/'run_manifest.json'),
                    cohort_collection_gate=str(bundle)))
            manifest = root/'run_manifest.json'
            document = json.loads(manifest.read_text())
            manifest.write_text(json.dumps(dict(document, mode='unrelated_diagnostic')))
            with self.assertRaisesRegex(ValueError, 'unsupported owner/mode'):
                admission.read_collection_gate(dict(cohort_run_manifest=str(manifest), cohort_collection_gate=str(gate)))
            manifest.write_bytes(before[manifest])
            gate.write_text('{}')
            with self.assertRaisesRegex(ValueError, 'missing or changed'):
                admission.read_collection_gate(dict(cohort_run_manifest=str(root/'run_manifest.json'),
                    cohort_collection_gate=str(gate)))

    def test_te1_reference_is_frozen_separately_from_original_request(self):
        shell = shutil.which("pwsh")
        if shell is None:
            self.skipTest("PowerShell 7 is required for reference freezing fixture")
        source = RUNNER.read_text(encoding="utf-8-sig")
        start = source.index("  if($staticFieldMode){\n    if(-not$mirrorReferenceTrialManifest)")
        end = source.index("  # The accepted centre child", start)
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            original = root / "original_request.json"
            original.write_text('{"source_binding_path":"original-source"}', encoding="utf-8")
            config = root / "run_config.json"
            config.write_text('{"inputs":{}}', encoding="utf-8")
            quote = lambda path: str(path).replace("'", "''")
            script = (
                "Set-StrictMode -Version Latest;$ErrorActionPreference='Stop';"
                "function Write-RunJson {param($Path,$Depth,$Value) $Value|ConvertTo-Json -Depth $Depth|Set-Content $Path};"
                f"$package=@{{input_dir='{quote(root)}';run_config='{quote(config)}'}};"
                f"$FieldProviderRequestPath='{quote(original)}';"
                "$fieldProviderRequest=Get-Content $FieldProviderRequestPath -Raw|ConvertFrom-Json -AsHashtable;"
                "$staticFieldMode=$true;$mirrorReferenceTrialManifest='';$qualifiedCenterSeedManifest='initial-reference';\n"
                + source[start:end]
                + "Get-Content $FieldProviderRequestPath -Raw"
            )
            completed = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", script],
                                       cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, check=False)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            request = json.loads(completed.stdout)
            self.assertEqual(request["mirror_reference_trial_manifest"], "initial-reference")
            self.assertEqual(json.loads(original.read_text(encoding="utf-8")),
                             {"source_binding_path": "original-source"})
            frozen_config = json.loads(config.read_text(encoding="utf-8-sig"))
            self.assertTrue(frozen_config["inputs"]["te1_field_provider_request"].endswith(
                "te1_field_provider_request.json"))

if __name__ == "__main__":
    unittest.main()


class ExplicitInstalledPythonTransportTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 is required")
    def test_actual_dispatch_helper_ignores_foreign_pythonpath_outside_checkout(self):
        import os

        source = RUNNER.read_text(encoding="utf-8-sig")
        start = source.index("function Invoke-ProjectPython {")
        helper = source[start:source.index("\nfunction ", start + 1)]
        with TemporaryDirectory() as directory:
            root = Path(directory)
            foreign = root / "foreign/msplatform/components/multi_reflection_tof"
            foreign.mkdir(parents=True)
            (foreign / "resolved_geometry.py").write_text("raise RuntimeError('foreign PYTHONPATH loaded')\n", encoding="utf-8")
            script = root / "transport.ps1"
            script.write_text(
                "param($Python)\nSet-StrictMode -Version Latest;$ErrorActionPreference='Stop';$python=$Python;\n"
                + helper
                + "\nInvoke-ProjectPython -Arguments @('-c','import msplatform.components.multi_reflection_tof.resolved_geometry as m; print(m.__file__)')\n",
                encoding="utf-8", newline="\n",
            )
            result = subprocess.run(
                [shutil.which("pwsh"), "-NoProfile", "-File", str(script), sys.executable],
                cwd=root, env=dict(os.environ, PYTHONPATH=str(root / "foreign")), capture_output=True,
                text=True, encoding="utf-8", errors="replace", timeout=30, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            expected_result = subprocess.run(
                [sys.executable, "-I", "-c",
                 "import msplatform.components.multi_reflection_tof.resolved_geometry as m; print(m.__file__)"],
                cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, check=True,
            )
            expected = Path(expected_result.stdout.strip()).resolve()
            self.assertEqual(Path(result.stdout.strip()).resolve(), expected)
