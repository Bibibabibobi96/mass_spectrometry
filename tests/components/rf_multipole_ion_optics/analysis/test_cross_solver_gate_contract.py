from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from msplatform.contracts.particle_count_policy import POLICY_PATH

from msplatform.applications.rf_paired_source import (
    generate_interface_bundle as generate_bundle,
)
from msplatform.components.rf_multipole.particle_source_binding import (
    resolve_binding,
)


PROJECT_ROOT = Path(__file__).resolve().parents[4] / "src" / "msplatform" / "components" / "rf_multipole"
REPO_ROOT = PROJECT_ROOT.parents[3]
CROSS_ROOT = REPO_ROOT / "src/msplatform/workflows/resources"
IDENTITY_HELPER = REPO_ROOT / "src/msplatform/workflows/resources/particle_table_identity.ps1"
CROSS_RUNNER = CROSS_ROOT / "compare_cross_solver.ps1"
COMSOL_RUNNER = REPO_ROOT / "src/msplatform/applications/resources/rf_interface_comsol_stage.ps1"
PROJECT_GATE = REPO_ROOT / "tools/repository/verify_rf_multipole.ps1"
LIFECYCLE_SUPPORT = REPO_ROOT / "src/msplatform/workflows/resources/cross_solver_analysis_lifecycle.ps1"


@unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 is required")
class ParticleTableIdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temporary = tempfile.TemporaryDirectory()
        root = Path(cls.temporary.name)
        cls.source_family = (
            PROJECT_ROOT / "variants" / "quadrupole" / "config" / "interface_readiness_particle_source.json"
        )
        cls.distribution = (
            PROJECT_ROOT / "variants" / "quadrupole" / "config" / "official_particle_source.json"
        )
        cls.resolved = (
            PROJECT_ROOT / "variants" / "quadrupole" / "config" / "resolved_design_official.json"
        )
        cls.primary = root / "primary"
        cls.alternate = root / "alternate"
        generate_bundle(
            cls.source_family,
            cls.distribution,
            cls.resolved,
            cls.primary,
         policy_path=POLICY_PATH)
        generate_bundle(
            cls.source_family,
            cls.distribution,
            cls.resolved,
            cls.alternate,
            seed=8675309,
         policy_path=POLICY_PATH)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temporary.cleanup()

    def write_config(
        self,
        root: Path,
        solver: str,
        bundle: Path,
        *,
        tamper_provenance: bool = False,
    ) -> Path:
        representation = "ion11" if solver == "COMSOL" else "canonical10"
        consumed = (
            bundle / "official_100amu_2eV_n100.ion"
            if representation == "ion11"
            else bundle / "official_100amu_2eV_n100_canonical.parquet"
        )
        ion11 = bundle / "official_100amu_2eV_n100.ion"
        canonical = bundle / "official_100amu_2eV_n100_canonical.parquet"
        metadata = bundle / "paired_particle_bundle.json"
        binding = resolve_binding(
            metadata,
            self.source_family,
            self.distribution,
            self.resolved,
            "official_100amu_2eV",
            100,
            representation,
            consumed,
         policy_path=POLICY_PATH)
        provenance = {
            field: binding[field]
            for field in (
                "source_sample_family_sha256",
                "source_family_sha256",
                "distribution_sha256",
                "latent_sha256",
                "coordinate_mapping_version",
                "representation_equivalence",
                "operating_point_id",
                "particle_count",
                "representation",
                "consumed_sha256",
                "ion11_sha256",
                "canonical10_sha256",
                "canonical_table_format",
                "canonical_states_sha256",
                "ordered_particle_ids_sha256",
                "n1000_parent",
                "ion11_n1000_parent",
                "canonical10_n1000_parent",
            )
        }
        if tamper_provenance:
            provenance["latent_sha256"] = "0" * 64
        config = {
            "role": (
                "rf_quadrupole_comsol_run_config"
                if solver == "COMSOL"
                else "rf_quadrupole_simion_run_config"
            ),
            "mode": "transport_interface_readiness",
            "project_root": str(PROJECT_ROOT),
            "operating_point": "official_100amu_2eV",
            "particles": 100,
            "inputs": {
                "particle_table": str(consumed),
                "consumed_particle_table": str(consumed),
                "source_ion11": str(ion11),
                "source_canonical10": str(canonical),
                "particle_bundle_metadata": str(metadata),
                "particle_source_family": str(self.source_family),
                "particle_source_distribution": str(self.distribution),
                "resolved_design": str(self.resolved),
            },
            "provenance": provenance,
        }
        path = root / f"{solver.lower()}_config.json"
        path.write_text(json.dumps(config), encoding="utf-8")
        return path

    def run_identity(self, comsol_config, simion_config, output_root, explicit=None, check_binding_closure=False):
        from msplatform.applications.rf_cross_solver import _selected_inputs
        from msplatform.components.rf_multipole.transport_comparison import paired_binding_evidence
        configs = {solver: json.loads(path.read_text(encoding="utf-8")) for solver, path in
            (("COMSOL", comsol_config), ("SIMION", simion_config))}
        sources = {solver: dict(config=config, run=output_root) for solver, config in configs.items()}
        paths = _selected_inputs(sources, "transport_interface_readiness")
        return paired_binding_evidence(configs, paths, policy_path=POLICY_PATH, explicit_ion11=explicit)


    def test_current_public_comparison_uses_one_store_stage_and_exact_recorded_sources(self):
        """Synthetic N100 records exercise analysis plumbing; no native solve is claimed."""
        import csv
        import math
        from msplatform.adapters.simion.rf_ion11_source import read_ion11_source_states
        from msplatform.components.rf_multipole.event_table import PARTICLE_STATE_COLUMNS, canonical_rf_source_expectations_from_rows
        from msplatform.io.release_state_table import read_release_state_table
        from msplatform.execution.context import load_environment
        from msplatform.execution.manifest_publication import build_run_manifest
        from msplatform.io.file_identity import file_sha256
        from msplatform.storage import ArtifactStore
        from msplatform.applications.rf_transport_analysis import compare_rf_cross_solver
        with tempfile.TemporaryDirectory(prefix="rf-cross-recorded-") as temporary:
            root = Path(temporary)
            store = ArtifactStore(root/"store")
            sources, source_assets, original = [], [], {}
            for solver in ("COMSOL", "SIMION"):
                run_id = "20261202_120000__test__"+solver.lower()+"__recorded-cross-source"
                with store.inplace_asset("native_stage", "explicit-synthetic:"+solver, retention="preserve", run_id=run_id) as (asset, directory, _claim, seal):
                    run = directory/"runs"/run_id
                    (run/"results").mkdir(parents=True)
                    config_path = self.write_config(run, solver, self.primary).rename(run/"run_config.json")
                    config = json.loads(config_path.read_text())
                    config.update(run_id=run_id, project="rf_multipole_ion_optics", fixture="synthetic recorded rows; no native solve")
                    config_path.write_text(json.dumps(config))
                    expected = (read_ion11_source_states(self.primary/"official_100amu_2eV_n100.ion")
                        if solver == "COMSOL" else canonical_rf_source_expectations_from_rows(
                            read_release_state_table(self.primary/"official_100amu_2eV_n100_canonical.parquet")))
                    state = run/"results/particle_state.csv"
                    with state.open("w", encoding="utf-8", newline="") as handle:
                        writer = csv.DictWriter(handle, fieldnames=PARTICLE_STATE_COLUMNS)
                        writer.writeheader()
                        for particle_id, birth in expected.items():
                            events = ("source", "rod_exit", "handoff", "terminal") if particle_id <= 80 else ("source", "terminal")
                            for event in events:
                                row = dict.fromkeys(PARTICLE_STATE_COLUMNS, 0.)
                                row.update(birth)
                                row.update(particle_id=particle_id, event=event, status="alive" if event == "source" else "transmitted" if particle_id <= 80 else "lost",
                                    terminal_reason="none" if event == "source" else "acceptance_surface" if particle_id <= 80 else "electrode")
                                row['radial_position_mm'] = math.hypot(birth['transverse_x_mm'], birth['transverse_y_mm'])
                                row['max_rod_radius_mm'] = row['radial_position_mm']
                                if event != "source":
                                    row['elapsed_time_us'] = 10.
                                    row['time_us'] = birth['time_us']+10.
                                if event == "rod_exit": row['axial_z_mm'] = 85.4
                                if event in {"handoff", "terminal"} and particle_id <= 80: row['axial_z_mm'] = 90.2
                                row['rf_phase_rad'] = (2*math.pi*1100000.*row['time_us']*1e-6)%(2*math.pi)
                                writer.writerow(row)
                    manifest = run/"run_manifest.json"
                    manifest.write_text(json.dumps(build_run_manifest(config_path, "success", output_paths=[state])))
                    seal()
                stable = store.asset_status(asset)['path']/"runs"/run_id/"run_manifest.json"
                sources.append(stable); source_assets.append(asset)
                original[stable] = stable.read_bytes()
            stages = root/"stages.json"
            stages.write_text(json.dumps(dict(schema_version=1, role="execution_stage_policy", stages={
                "rf_cross_solver_analysis": dict(limits=dict(wall_clock_seconds=60, transient_run_directory_bytes=16777216,
                    process_tree_working_set_bytes=2147483648, minimum_system_available_memory_bytes=1048576,
                    compact_final_retained_bytes=16777216, automatic_retry_count=0),
                    artifact_retention=dict(policy_version=1, **{"class":"compact"}, reason=None))})))
            environment = root/"environment.json"
            environment.write_text(json.dumps(dict(schema_version=1, role="execution_environment",
                tools=dict(python=sys.executable, powershell=shutil.which("pwsh")),
                policy=dict(host_state_path=str(root/"host.sqlite3")), profiles=dict(test=dict(stage_policy_path=str(stages))))))
            context = load_environment(environment, workspace=root/"workspace", profile="test")
            run_id = "20261202_120001__analysis__python__recorded-cross"
            result = compare_rf_cross_solver("transport_interface_readiness", *sources,
                context=context, artifact_store=store, run_id=run_id)
            self.assertEqual(result['status'], 'success')
            with store._db() as db:
                asset = db.execute('SELECT asset_id FROM native_run_ids WHERE run_id=?', (run_id,)).fetchone()[0]
                self.assertEqual(db.execute('SELECT count(*) FROM native_run_ids').fetchone()[0], 3)
            run = store.asset_status(asset)['path']/"runs"/run_id
            report = json.loads((run/"results/interface_readiness_cross_solver.json").read_text())
            self.assertEqual((report['status'], report['paired_handoff_particles']), ('PASS',80))
            self.assertEqual((report['schema_version'], report['mode']), (3, 'transport_interface_readiness'))
            self.assertNotIn('workflow', report)
            completion = json.loads((run/"results/execution_completion.json").read_text())
            self.assertEqual(completion['writer_completion'], dict(operations=[],resource_releases=[]))
            self.assertFalse(any(run.rglob('*particle_state.csv')))
            self.assertTrue(list((run/"inputs").glob('implementation_*.py')))
            from msplatform.execution.manifest_verification import verify_run_manifest
            from msplatform.io.manifest_records import record_path
            published = json.loads((store.inspect_run(result['store_run_id'])/'run_manifest.json').read_text())
            self.assertTrue(set(source_assets) <= set(published['required_assets']))
            manifest = run/'run_manifest.json'
            verified = verify_run_manifest(manifest)
            self.assertEqual(verified['status'], 'PASS')
            record = json.loads(manifest.read_text())['inputs']['executed_implementation_001']
            frozen = record_path(record, base_dir=run)
            data = frozen.read_bytes()
            frozen.write_bytes(data+b'\n# tampered fixture\n')
            with self.assertRaises((ValueError, AssertionError)):
                verify_run_manifest(manifest)
            frozen.write_bytes(data)
            frozen.unlink()
            with self.assertRaises((ValueError, AssertionError)):
                verify_run_manifest(manifest)
            frozen.write_bytes(data)

            for path, data in original.items(): self.assertEqual(path.read_bytes(),data)
            self.assertEqual(file_sha256(Path(__file__).resolve().parents[4]/"src/msplatform/adapters/simion/rf_ion11_source.py"),
                file_sha256(Path(read_ion11_source_states.__code__.co_filename)))

    def test_cross_representation_same_bundle_is_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            comsol = self.write_config(root, "COMSOL", self.primary)
            simion = self.write_config(root, "SIMION", self.primary)

            bindings = self.run_identity(comsol, simion, root, check_binding_closure=True)

            identity = bindings["COMSOL"]
            self.assertEqual(
                identity["source_sample_family_sha256"],
                json.loads(
                    (self.primary / "paired_particle_bundle.json").read_text()
                )["sample_family_sha256"],
            )
            self.assertNotEqual(
                identity["ion11_sha256"],
                identity["canonical10_sha256"],
            )

    def test_typed_peer_and_rehashed_source_provenance_cannot_be_substituted(self):
        from msplatform.io.manifest_records import file_record, verify_record
        from msplatform.io.release_state_table import RELEASE_STATE_TABLE_FORMAT

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            comsol = self.write_config(root, "COMSOL", self.primary)
            simion = self.write_config(root, "SIMION", self.primary)
            admitted = self.run_identity(comsol, simion, root)
            for identity in admitted.values():
                self.assertEqual(identity['schema_version'], 2)
                self.assertEqual(identity['canonical_table_format'], RELEASE_STATE_TABLE_FORMAT)

            original = json.loads(comsol.read_text(encoding="utf-8"))
            for key, changed in (
                ('canonical_table_format', 'canonical_csv_v1'),
                ('canonical_states_sha256', '0'*64),
                ('ordered_particle_ids_sha256', '0'*64),
            ):
                with self.subTest(key=key):
                    forged = dict(original, provenance=dict(original['provenance'], **{key: changed}))
                    comsol.write_text(json.dumps(forged), encoding="utf-8")
                    verify_record('rehashed test config', file_record(comsol))
                    with self.assertRaisesRegex(ValueError, key):
                        self.run_identity(comsol, simion, root)

            for key in ('source_canonical10', 'source_ion11'):
                with self.subTest(peer=key):
                    swapped = root / Path(original['inputs'][key]).name
                    shutil.copyfile(original['inputs'][key], swapped)
                    forged = dict(original, inputs=dict(original['inputs'], **{key: str(swapped)}))
                    comsol.write_text(json.dumps(forged), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, 'is not its declared paired source artifact'):
                        self.run_identity(comsol, simion, root)

    def test_installed_shape_births_require_the_exact_manifest_peer_and_ordered_states(self):
        from msplatform.applications.rf_cross_solver import _paired_canonical_path, _paired_simion_expectations
        from msplatform.io.manifest_records import file_record
        from msplatform.io.release_state_table import write_release_state_table, release_state_identity

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root/'canonical.parquet'
            # Independent inert physical values and nonconsecutive IDs.
            row = dict(particle_id=9, birth_time_s=2e-6, x_mm=1., y_mm=-2., z_mm=3.,
                       vx_m_s=0., vy_m_s=5., vz_m_s=0., mass_amu=100., charge_state=1)
            rows = [row, dict(row, particle_id=7)]
            table = write_release_state_table(path, rows)
            binding = dict(schema_version=2, canonical_table_format=table['format'], canonical10_path=str(path),
                           canonical10_sha256=table['sha256'], particle_count=2, **release_state_identity(rows))
            selected = {'source_canonical10': path}
            source = dict(run=root, manifest={'inputs': {'source_canonical10': file_record(path)}})
            canonical = _paired_canonical_path(source, selected, binding)
            actual = _paired_simion_expectations(canonical, binding)
            self.assertEqual(list(actual), [9, 7])
            self.assertEqual(actual[9]['time_us'], 2.)
            self.assertEqual(actual[9]['elapsed_time_us'], 0.)
            self.assertEqual((actual[9]['transverse_x_mm'], actual[9]['transverse_y_mm'], actual[9]['axial_z_mm']),
                             (1., -2., 3.))
            self.assertEqual((actual[9]['velocity_x_m_s'], actual[9]['velocity_y_m_s'], actual[9]['velocity_axial_m_s']),
                             (0., 5., 0.))

            for busted in (dict(binding, schema_version=1), dict(binding, canonical_table_format='csv')):
                with self.assertRaisesRegex(ValueError, 'current typed'):
                    _paired_canonical_path(source, selected, busted)
            sibling = root/'same-bytes.parquet'; shutil.copyfile(path, sibling)
            forged = dict(source, manifest={'inputs': {'source_canonical10': file_record(sibling)}})
            with self.assertRaisesRegex(ValueError, 'manifest binding'):
                _paired_canonical_path(forged, selected, binding)
            with self.assertRaisesRegex(ValueError, 'complete existing file record'):
                _paired_canonical_path(dict(source, manifest={'inputs': {}}), selected, binding)
            with self.assertRaisesRegex(ValueError, 'bound population or ordered IDs'):
                _paired_simion_expectations(canonical, dict(binding, ordered_particle_ids_sha256='0'*64))

    def test_mass_filter_run_role_is_rejected_before_binding(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            comsol = self.write_config(root, "COMSOL", self.primary)
            simion = self.write_config(root, "SIMION", self.primary)
            config = json.loads(simion.read_text(encoding="utf-8"))
            config["role"] = "rf_quadrupole_simion_mass_filter_run_config"
            config["mode"] = "mass_filter_reference"
            simion.write_text(json.dumps(config), encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "interface transport run-config roles"):
                self.run_identity(comsol, simion, root)

    def test_different_bundle_sample_family_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            comsol = self.write_config(root, "COMSOL", self.primary)
            simion = self.write_config(root, "SIMION", self.alternate)

            with self.assertRaises(ValueError):
                self.run_identity(comsol, simion, root)

    def test_tampered_run_provenance_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            comsol = self.write_config(
                root,
                "COMSOL",
                self.primary,
                tamper_provenance=True,
            )
            simion = self.write_config(root, "SIMION", self.primary)

            with self.assertRaises(ValueError):
                self.run_identity(comsol, simion, root)

    def test_wrong_explicit_ion11_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            comsol = self.write_config(root, "COMSOL", self.primary)
            simion = self.write_config(root, "SIMION", self.primary)
            wrong = root / "wrong.ion"
            wrong.write_text("not-the-bundle-source\n", encoding="ascii")

            with self.assertRaisesRegex(ValueError, "Explicit ION11"):
                self.run_identity(comsol, simion, root, wrong)


class CrossSolverLifecycleTests(unittest.TestCase):
    def source_fixture(self, root, name):
        from msplatform.execution.manifest_publication import build_run_manifest
        run_id = "20261202_120000__test__python__"+name
        run = root/run_id
        (run/"results").mkdir(parents=True)
        state = run/"results/particle_state.csv"
        state.write_text("particle_id,event\n1,source\n")
        config = run/"run_config.json"
        config.write_text(json.dumps(dict(run_id=run_id, project="rf_multipole_ion_optics",
            mode="transport_interface_readiness", inputs={})))
        manifest = build_run_manifest(config, "success", output_paths=[state])
        path = run/"run_manifest.json"
        path.write_text(json.dumps(manifest))
        return path

    def test_source_reader_uses_returned_manifest_not_diagnostics(self):
        from contextlib import redirect_stdout
        import io
        from msplatform.execution.manifest_verification import verify_run_manifest
        from msplatform.results.rf_cross_solver import read_comparison_source
        with tempfile.TemporaryDirectory() as temporary:
            path = self.source_fixture(Path(temporary), "source")
            def verifier(path, **requirements):
                print("RUN_MANIFEST_VERIFY diagnostic")
                return verify_run_manifest(path, **requirements)
            with redirect_stdout(io.StringIO()) as output:
                source = read_comparison_source(path, verify_manifest=verifier)
            self.assertIn("diagnostic", output.getvalue())
            self.assertEqual(source["config"]["run_id"], "20261202_120000__test__python__source")
            source["state"].write_text("tampered")
            with self.assertRaises((ValueError, AssertionError)):
                read_comparison_source(path, verify_manifest=verify_run_manifest)

    def test_source_pair_releases_all_readers_when_second_source_fails(self):
        from msplatform.execution.native_source_guard import guard_store_manifests
        from msplatform.io.manifest_records import file_record
        from msplatform.storage import ArtifactStore
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first = self.source_fixture(root, "comsol")
            second = self.source_fixture(root, "simion")
            records = [file_record(first, "required_evidence"), file_record(second, "required_evidence")]
            second.write_text("tampered")
            with self.assertRaises((ValueError, AssertionError)):
                with guard_store_manifests(ArtifactStore(root/"store"), records):
                    self.fail("second source identity was accepted")
            # A leaked first-source handle denies this exact operation on Windows.
            first.unlink()
            self.assertFalse(first.exists())

    def test_current_action_keeps_real_source_writer_completion_admission(self):
        from unittest.mock import patch
        from msplatform.applications import rf_cross_solver as app
        from msplatform.io.manifest_records import file_record
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest = self.source_fixture(root, "invalid-completion")
            (manifest.parent/"results/execution_completion.json").write_text(json.dumps(dict(
                writer_completion=dict(operations=[dict(operation_id="native", observation=dict(
                    exit_confirmed=False, returncode=None))], resource_releases=[]))))
            with patch.object(app, "current_managed_native_store", return_value=dict(required_source_assets=set())), \
                    patch.object(app, "_sources", side_effect=AssertionError("invalid completion reached source reader")) as reader:
                with self.assertRaises((ValueError, RuntimeError)):
                    app._cross_solver_action(object(), mode="transport_interface_readiness",
                        records=[file_record(manifest, "required_evidence")], source_assets=(),
                        mode_path=root/"mode", policy_path=root/"policy", interface_contract=root/"contract",
                        particle_table=None, frequency_hz=None, phase_rad=0., ion11_reader=None)
                reader.assert_not_called()

    def test_resolved_drive_is_authoritative_and_fails_closed(self):
        import copy
        from msplatform.components.rf_multipole.transport_comparison import resolved_drive
        from msplatform.results.rf_cross_solver import load_json_object
        document = dict(drive=dict(rf_amplitude_V_zero_to_peak_per_group=139.81792, frequency_Hz=1100000.))
        self.assertEqual(resolved_drive(dict(COMSOL=document, SIMION=document), dict(COMSOL="same", SIMION="same")), 1100000.)
        with self.assertRaisesRegex(ValueError, "resolved designs or drive values differ"):
            resolved_drive(dict(COMSOL=document, SIMION=document), dict(COMSOL="left", SIMION="right"))
        for value in (True, None, "1100000", float("inf"), float("nan"), 0, -1):
            changed = copy.deepcopy(document)
            changed["drive"]["frequency_Hz"] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                resolved_drive(dict(COMSOL=changed, SIMION=document), dict(COMSOL="same", SIMION="same"))
        missing = dict(drive=dict(rf_amplitude_V_zero_to_peak_per_group=139.81792))
        with self.assertRaises(ValueError):
            resolved_drive(dict(COMSOL=missing, SIMION=document), dict(COMSOL="same", SIMION="same"))
        with tempfile.TemporaryDirectory() as temporary, self.assertRaises(FileNotFoundError):
            load_json_object(Path(temporary)/"missing.json")


class CrossSolverGateParameterContractTests(unittest.TestCase):
    def test_comsol_runner_consumes_frozen_bundle_ion11_with_binding(self) -> None:
        runner = COMSOL_RUNNER.read_text(encoding="utf-8")
        self.assertIn("[string]$ParticleBundleMetadataPath", runner)
        self.assertIn(
            "msplatform.components.rf_multipole.particle_source_binding",
            runner,
        )
        self.assertIn("'--consumed-representation','ion11'", runner)
        self.assertIn("particle_table=$particleTable", runner)
        self.assertIn("consumed_particle_table=$particleTable", runner)
        self.assertIn("source_ion11=$particleTable", runner)
        self.assertIn("source_canonical10=$frozenCanonicalPath", runner)
        self.assertIn('("bundle_artifact_{0:D3}"', runner)
        self.assertIn(
            "representation_equivalence=[string]$bindingDocument.representation_equivalence",
            runner,
        )

    def test_runner_separates_execution_manifest_from_scientific_decision(self):
        import inspect
        from msplatform.applications import rf_cross_solver as app
        source = inspect.getsource(app._cross_solver_action)
        self.assertIn("status = 'success' if result['status'] == 'PASS' else 'failed'", source)
        self.assertIn("execution_status='success', decision_status=result['status']", source)
        self.assertNotIn("Write-RfStoreWorkerCompletion", source)
        self.assertIn("output_paths=[comparison, census_path]", source)

    def test_cross_run_config_records_exact_cross_representation_bindings(self):
        import inspect
        from msplatform.applications import rf_cross_solver as app
        source = inspect.getsource(app._cross_solver_action)
        self.assertIn("paired_binding_evidence(configs, selected", source)
        self.assertIn("session.add_input(solver.lower()+'_particle_source_binding'", source)
        self.assertIn("ion11_reader(Path(binding['ion11_path']), 0.0)", source)
        self.assertIn("_paired_simion_expectations(canonical, binding)", source)
        self.assertFalse(CROSS_RUNNER.exists())
        self.assertFalse(LIFECYCLE_SUPPORT.exists())
        self.assertFalse(IDENTITY_HELPER.exists())

    def test_cross_source_contract_uses_explicit_manifest_and_resolved_drive(self):
        import inspect
        from msplatform.applications import rf_cross_solver as app
        from msplatform.results import rf_cross_solver as reader
        source = inspect.getsource(app._cross_solver_action)
        self.assertIn("resolved_drive(designs", source)
        self.assertIn("frequency_hz != drive", source)
        self.assertEqual(source.count("load_event_table(source['state'])"), 1)
        self.assertIn("verify_manifest(path, require_status=", inspect.getsource(reader.read_comparison_source))
        self.assertNotIn("rf_peak_v", source)
        self.assertIn("validate_rf_event_rows(list(tables[solver].values())", source)

    def test_software_gate_only_declares_current_levels_and_does_not_forward_legacy_options(self):
        import inspect
        from msplatform.applications.rf_cross_solver import execute_cross_solver
        project_gate = PROJECT_GATE.read_text(encoding="utf-8")
        self.assertIn("[ValidateSet('Freshness','Core','Static')]", project_gate)
        for forbidden in ("'Candidate'", "'Formal'", "CandidateMode", "ComsolRunLabel", "SimionRunLabel", "ComparisonLabel", "compare_cross_solver.ps1"):
            self.assertNotIn(forbidden, project_gate)
        parameters = inspect.signature(execute_cross_solver).parameters
        self.assertTrue({"comsol_manifest", "simion_manifest", "run_id"} <= set(parameters))
        self.assertTrue({"ComsolRunLabel", "SimionRunLabel", "ComparisonLabel"}.isdisjoint(parameters))

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 is required")
    def test_retired_gate_levels_are_rejected_by_powershell_parameter_binding(self):
        gate = PROJECT_GATE.as_posix().replace("'", "''")
        for level in ("Candidate", "Formal"):
            with self.subTest(level=level):
                # If an old level is ever reintroduced, fail before running the gate body.
                command = (
                    f"$gate = '{gate}'; "
                    "$levels = (Get-Command $gate).Parameters['Level'].Attributes | "
                    "Where-Object { $_ -is [System.Management.Automation.ValidateSetAttribute] }; "
                    f"if (-not $levels -or '{level}' -in $levels.ValidValues) {{ exit 76 }}; "
                    f"try {{ & $gate -Level '{level}'; exit 76 }} "
                    "catch { $_.FullyQualifiedErrorId; exit 3 }"
                )
                result = subprocess.run(
                    ["pwsh", "-NoProfile", "-NonInteractive", "-Command", command],
                    cwd=REPO_ROOT, capture_output=True, text=True, timeout=30,
                )
                self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
                self.assertIn("ParameterArgumentValidationError,verify_rf_multipole.ps1", result.stdout)

    def invoke_project_gate_fixture(self, level: str, *, changed: bool = False,
                                    failure: str = "") -> dict:
        if not shutil.which("pwsh"):
            self.skipTest("PowerShell 7 is required")
        with tempfile.TemporaryDirectory(prefix="rf_gate_contract_") as directory:
            root = Path(directory)
            project = root / "src/msplatform/components/rf_multipole"
            project.mkdir(parents=True)
            gate = root / "tools/repository/verify_rf_multipole.ps1"
            gate.parent.mkdir(parents=True)
            gate.write_bytes(PROJECT_GATE.read_bytes())
            quote = lambda value: "'" + str(value).replace("'", "''") + "'"
            test_runner = root / "tools/repository/gate_unittest.py"
            test_runner.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REPO_ROOT / "tools/repository/gate_unittest.py", test_runner)
            resources = root / "src/msplatform/execution/resources"
            resources.mkdir(parents=True)
            for name in ("require_powershell7.ps1", "host_execution_lease.ps1", "host_resource_policy.json"):
                shutil.copyfile(REPO_ROOT / "src/msplatform/execution/resources" / name, resources / name)
            for relative in ("__init__.py", "execution/__init__.py", "execution/host_resource_scheduler.py",
                             "contracts/__init__.py", "contracts/native_process_receipt.py"):
                destination = root / "src/msplatform" / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(REPO_ROOT / "src/msplatform" / relative, destination)
            shutil.copytree(REPO_ROOT / "src/msplatform/execution", resources.parent, dirs_exist_ok=True)
            modules = {}
            for relative in ("analysis/test_root.py", "analysis/new_area/test_nested.py",
                             "hexapole/test_hex.py", "octupole/test_oct.py", "new_area/test_forwarded.py"):
                path = root / "tests/components/rf_multipole_ion_optics" / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                package = path.parent
                while package != root:
                    (package / "__init__.py").touch()
                    package = package.parent
                module = path.relative_to(root).with_suffix("").as_posix().replace("/", ".")
                modules[relative] = module
                path.write_text(
                    "import os, unittest\nfrom pathlib import Path\n"
                    "class Probe(unittest.TestCase):\n"
                    "    def test_selected(self):\n"
                    "        with Path(os.environ['RF_GATE_TEST_EVENTS']).open('a', encoding='utf-8') as stream:\n"
                    f"            stream.write({module!r} + '\\n')\n"
                    f"        self.assertNotEqual(os.environ.get('RF_GATE_FAIL_TEST'), {module!r}, 'RF_GATE_TEST_FAILURE')\n",
                    encoding="utf-8",
                )
            application_resources = root / "src/msplatform/applications/resources"
            for resources_dir in (application_resources, root / "src/msplatform/adapters/comsol/launcher",
                                  root / "src/msplatform/adapters/simion/resources"):
                resources_dir.mkdir(parents=True)
            if failure == "syntax" or level == "Core":
                (application_resources / "rf_invalid_fixture.ps1").write_text("function Broken {\n", encoding="utf-8")
            shim_script = root / "python_probe.ps1"
            shim = root / "python_probe.cmd"
            shim.write_text(f"@echo off\r\n\"{shutil.which('pwsh')}\" -NoProfile -File \"{shim_script}\" %*\r\n", encoding="utf-8", newline="")
            shim_script.write_text(
                "$arguments = @($args)\n"
                "[IO.File]::AppendAllText($env:RF_GATE_COMMAND_EVENTS, "
                "((ConvertTo-Json -Compress -InputObject $arguments) + [Environment]::NewLine))\n"
                "if ($arguments.Count -ge 2 -and $arguments[0] -eq '-m' -and $arguments[1] -in @('tools.repository.gate_unittest', 'msplatform.execution.host_resource_scheduler')) {\n"
                "  & $env:RF_GATE_REAL_PYTHON @arguments\n  exit $LASTEXITCODE\n}\nexit 0\n",
                encoding="utf-8",
            )
            commands_path, events_path = root / "commands.jsonl", root / "tests.txt"
            environment = {key: value for key, value in os.environ.items() if key not in {
                "MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN", "MASS_SPECTROMETRY_HOST_CONTEXT_JSON",
                "MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID", "MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE"}}
            environment.update(SIMULATION_PYTHON_EXE=sys.executable,
                               RF_GATE_REAL_PYTHON=sys.executable,
                               RF_GATE_COMMAND_EVENTS=str(commands_path), RF_GATE_TEST_EVENTS=str(events_path),
                               PYTHONDONTWRITEBYTECODE="1", TEMP=directory, TMP=directory)
            environment["MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH"] = str(root / "host.sqlite3")
            environment["RF_GATE_FAIL_TEST"] = (
                modules["new_area/test_forwarded.py"] if failure == "test" else modules["analysis/test_root.py"]
            ) if level == "Core" else (
                modules["analysis/new_area/test_nested.py"] if failure == "test" else ""
            )
            selected = ([modules["new_area/test_forwarded.py"]] * 2 if changed else [])
            if level == "Static":
                selected += [modules["analysis/test_root.py"]] * 2
            variant = "quadrupole" if level == "Core" else "All"
            script = "& " + quote(gate) + " -PythonExe " + quote(shim) + " -Level " + level
            script += " -StructuralVariant " + variant
            if selected:
                script += " -ChangedTestModules @(" + ",".join(map(quote, selected)) + ")"
            result = subprocess.run(["pwsh", "-NoProfile", "-Command", script], cwd=root, env=environment,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
            if not commands_path.exists():
                raise AssertionError(result.stdout + result.stderr)
            return {"result": result, "modules": modules, "project": project,
                    "commands": [json.loads(line) for line in commands_path.read_text(encoding="utf-8").splitlines()],
                    "executed": events_path.read_text(encoding="utf-8").splitlines() if events_path.exists() else []}

    def test_project_gate_core_keeps_physical_contracts_but_not_full_regressions(self) -> None:
        for changed, failure in ((False, ""), (True, ""), (True, "test")):
            with self.subTest(changed=changed, failure=failure):
                observed = self.invoke_project_gate_fixture("Core", changed=changed, failure=failure)
                result = observed["result"]
                commands = observed["commands"]
                project = observed["project"]
                config = project / "variants/quadrupole/config"
                # Check each scientific responsibility and its actual inputs,
                # rather than locking an aggregate command count or ordering.
                physical = [command for command in commands if command[:2] not in (
                    ["-m", "tools.repository.gate_unittest"],
                    ["-m", "msplatform.execution.host_resource_scheduler"],
                )]
                self.maxDiff = None
                self.assertCountEqual(physical, [
                    ["-m", "msplatform.applications.rf_design_publication", "--structural-variant", "quadrupole", "--check"],
                    ["-m", "msplatform.applications.rf_design_publication", "--check"],
                    ["-m", "msplatform.applications.rf_design_publication", "--profile", "mass_filter", "--check"],
                    ["-m", "msplatform.adapters.simion.rf_reference_geometry", "--check"],
                    ["-m", "msplatform.components.rf_multipole.official_particle_table", "--check",
                     str(config / "particles/official_fixed_100.ion"), "--check-canonical",
                     str(config / "particles/official_fixed_100_canonical.parquet"), "--resolved-design",
                     str(config / "resolved_design_official.json")],
                    ["-m", "msplatform", "rf-mass-filter-theory", "--baseline", str(config / "baseline.json"),
                     "--mode", str(project / "config/modes/quadrupole_mass_filter_reference.json")],
                    ["-m", "msplatform.cli", "rf-mass-filter-l1", "--check-contract"],
                    [str(project.parents[3] / "src/msplatform/analysis/entry_aperture_l0.py"), "--check"],
                ], msg=result.stdout + result.stderr + "\nRECORDED_COMMANDS=" + repr(commands))
                unittest_commands = [command for command in commands if command[:2] == ["-m", "tools.repository.gate_unittest"]]
                selected = [observed["modules"]["new_area/test_forwarded.py"]] if changed else []
                self.assertEqual(unittest_commands, [["-m", "tools.repository.gate_unittest", *selected]] if changed else [])
                self.assertEqual(observed["executed"], selected,
                    msg=result.stdout + result.stderr + "\nRECORDED_COMMANDS=" + repr(commands))
                if failure:
                    self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertIn("RF_GATE_TEST_FAILURE", result.stdout + result.stderr)
                    self.assertNotIn("PROJECT_GATE=PASS", result.stdout)
                else:
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertIn("PROJECT_GATE=PASS", result.stdout)

    def test_project_gate_static_retains_full_analysis_and_powershell_regressions(self) -> None:
        for failure in ("", "test", "syntax"):
            with self.subTest(failure=failure):
                observed = self.invoke_project_gate_fixture("Static", changed=True, failure=failure)
                result = observed["result"]
                variant_publications = [command for command in observed["commands"]
                                        if command[:2] == ["-m", "msplatform.applications.rf_design_publication"]
                                        and "--structural-variant" in command]
                self.assertCountEqual(variant_publications, [
                    ["-m", "msplatform.applications.rf_design_publication",
                     "--structural-variant", variant, "--check"]
                    for variant in ("quadrupole", "hexapole", "octupole")
                ], msg=result.stdout + result.stderr + "\nRECORDED_COMMANDS=" + repr(observed["commands"]))
                expected = sorted(observed["modules"].values())
                calls = [command for command in observed["commands"] if command[:2] == ["-m", "tools.repository.gate_unittest"]]
                # Freshness now owns the tree parse before dispatch. A syntax
                # failure must prevent any regression test from starting.
                self.assertEqual(calls, [] if failure == "syntax" else [["-m", "tools.repository.gate_unittest", *expected]])
                self.assertEqual(sorted(observed["executed"]), [] if failure == "syntax" else expected)
                if not failure:
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertIn("PROJECT_GATE=PASS", result.stdout)
                else:
                    self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertNotIn("PROJECT_GATE=PASS", result.stdout)
                    diagnostic = "RF_GATE_TEST_FAILURE" if failure == "test" else "PowerShell syntax gate failed"
                    self.assertIn(diagnostic, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
