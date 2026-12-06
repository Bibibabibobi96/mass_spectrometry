from __future__ import annotations

import tempfile
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from msplatform.particle_release.dotnet_gaussian_box_ion11 import (
    DotNetFrameworkRandom,
    _serialized_particle_source,
    generate_particle_source,
    write_particle_source,
)
from msplatform.components.single_reflection_oa_tof.particle_source import validate_particle_source
from tests.test_support.retirement import module_is_retired


class GenerateIonSourceTest(unittest.TestCase):
    def test_frozen_source_inventory_executes_actual_generator_and_component_validator(self):
        from msplatform.execution.oa_source_closure import (
            freeze_oa_source_closure, frozen_source_path, verify_oa_source_closure,
        )
        repo = Path(__file__).resolve().parents[4]
        generator_id = 'src/msplatform/particle_release/dotnet_gaussian_box_ion11.py'
        validator_id = 'src/msplatform/components/single_reflection_oa_tof/particle_source.py'
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            closure = freeze_oa_source_closure(root/'code', root/'artifacts', science_root=repo,
                resolved_contract=repo/'src/msplatform/components/single_reflection_oa_tof/config/resolved_geometry.json',
                analysis_contract=repo/'src/msplatform/components/single_reflection_oa_tof/config/analysis_contract.json')
            for source_id in (generator_id, validator_id):
                self.assertEqual(Path(frozen_source_path(closure, source_id)).read_bytes(),
                                 (repo/source_id).read_bytes())
            self.assertNotIn('src/msplatform/workflows/oa_tof_design/particle_source.py',
                             {record['source_id'] for record in closure['sources']})
            script = (
                'import sys;from pathlib import Path;sys.path.insert(0,sys.argv[1]);'
                'from msplatform.particle_release import dotnet_gaussian_box_ion11 as g;'
                'from msplatform.components.single_reflection_oa_tof import particle_source as v;'
                'from msplatform.inputs import oa_detector_analysis as inputs;'
                'from msplatform.applications import oa_peak_analysis as peak;'
                'from msplatform.results import single_reflection_particle_table as table, peak_spectrum as spectra;'
                'assert all(Path(m.__file__).resolve().is_relative_to(Path(sys.argv[1])) for m in (inputs,peak,table,spectra));'
                'assert callable(peak.calculate_peak_comparison) and not hasattr(peak,"analyze_comparison") and peak.load_contract()[0]["schema_version"]==3;'
                'assert all(Path(m.__file__).resolve().is_relative_to(Path(sys.argv[1])) for m in (g,v));'
                'r=g.write_particle_source(source_path=Path(sys.argv[2]),particle_count=100,mass_amu=524.,'
                'charge=1,energy_mean_ev=5.,energy_std_ev=.4,half_width_xyz_mm=(.5,.5,.5),'
                'center_xyz_mm=(-48.8,0.,-18.42918680341103),seed=20260713,validator=v.validate_particle_source);'
                'print(r["source_sha256"])')
            result = subprocess.run([sys.executable, '-I', '-B', '-c', script,
                str(root/'code/src'), str(root/'source.ion')], cwd=root,
                capture_output=True, timeout=30, check=False)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn(b'6287A54475008111A7F8AF87329F8AD08911066A564C508CFD424577D693229E',
                          result.stdout)
            verify_oa_source_closure(closure)
            Path(frozen_source_path(closure, validator_id)).write_bytes(b'tampered')
            with self.assertRaises((ValueError, AssertionError)):
                verify_oa_source_closure(closure)

    def test_public_cli_preserves_sampled_bytes_and_readonly_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, report = root/'source.ion', root/'validation.json'
            command = [sys.executable, '-I', '-B', '-m', 'msplatform.cli', 'oa-ion11-source',
                '--output', str(source)]
            result = subprocess.run(command, cwd=root, capture_output=True, timeout=30, check=False)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            original = source.read_bytes()
            self.assertIn(b'\r\n', original)
            validation = validate_particle_source(source_path=source,
                **dict(self.source_arguments(), particle_count=100,
                       center_xyz_mm=(-48.8, 0., -18.42918680341103)))
            self.assertEqual(validation['source_sha256'],
                '6287A54475008111A7F8AF87329F8AD08911066A564C508CFD424577D693229E')
            result = subprocess.run(command + ['--validate-existing', '--validation-report', str(report)],
                cwd=root, capture_output=True, timeout=30, check=False)
            if os.name == "nt":
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(json.loads(report.read_text())['source_sha256'], validation['source_sha256'])
            else:
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b'guarded file identity requires Windows write exclusion', result.stderr)
                self.assertFalse(report.exists())
            self.assertEqual(source.read_bytes(), original)
            overwrite = subprocess.run(command, cwd=root, capture_output=True, timeout=30, check=False)
            self.assertNotEqual(overwrite.returncode, 0)
            self.assertEqual(source.read_bytes(), original)
            drift = subprocess.run(command + ['--validate-existing', '--seed', '20260714',
                '--validation-report', str(root/'drift.json')], cwd=root,
                capture_output=True, timeout=30, check=False)
            self.assertNotEqual(drift.returncode, 0)
            self.assertFalse((root/'drift.json').exists())
            self.assertEqual(source.read_bytes(), original)
            missing = subprocess.run(command + ['--validate-existing'], cwd=root,
                capture_output=True, timeout=30, check=False)
            self.assertNotEqual(missing.returncode, 0)
            alias = root/'alias.json'; alias.hardlink_to(source)
            conflicting = subprocess.run(command + ['--validate-existing', '--validation-report', str(alias)],
                cwd=root, capture_output=True, timeout=30, check=False)
            self.assertNotEqual(conflicting.returncode, 0)
            self.assertEqual(alias.read_bytes(), original)
            self.assertEqual(source.read_bytes(), original)
            fresh = root/'not-generated.ion'
            invalid = subprocess.run(command[:-1] + [str(fresh), '--validation-report', str(root/'invalid.json')],
                cwd=root, capture_output=True, timeout=30, check=False)
            self.assertNotEqual(invalid.returncode, 0)
            self.assertFalse(fresh.exists())
            self.assertFalse((root/'invalid.json').exists())

    def test_installed_public_source_has_one_owner_and_explicit_nonstandard_count(self):
        from msplatform.applications import oa_design as owner
        from msplatform.compute import oa_design as design

        self.assertFalse(hasattr(design, "prepare_oa_ion11_source"))
        self.assertFalse(hasattr(owner, "publish_standalone_oa_ion11_source"))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "diagnostic.ion"
            command = [sys.executable, "-I", "-B", "-m", "msplatform", "oa-ion11-source",
                       "--output", str(source), "--particle-count", "3"]
            result = subprocess.run(command, cwd=root, capture_output=True, timeout=30, check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"Standard particle count must be N=100 or N=1000", result.stderr)
            self.assertEqual(list(root.iterdir()), [])
            result = subprocess.run(command + ["--allow-nonstandard-diagnostic-count"], cwd=root,
                                    capture_output=True, timeout=30, check=False)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(len(source.read_bytes().splitlines()), 3)
            self.assertEqual(list(root.iterdir()), [source])

    def test_old_source_module_has_no_import_or_executable_entry(self):
        retired = 'msplatform.workflows.oa_tof_design.particle_source'
        self.assertTrue(module_is_retired(retired))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = subprocess.run([sys.executable, '-I', '-B', '-m', retired],
                cwd=root, capture_output=True, timeout=20, check=False)
            self.assertNotEqual(result.returncode, 0)
            error = result.stderr.decode(errors='replace')
            missing_parents = ('msplatform.workflows', 'msplatform.workflows.oa_tof_design')
            self.assertTrue(
                f'No module named {retired}' in error
                or any(f'Error while finding module specification for {retired!r} '
                       f"(ModuleNotFoundError: No module named '{parent}')" in error
                       for parent in missing_parents),
                error,
            )
            self.assertEqual(list(root.iterdir()), [])

    def source_arguments(self) -> dict[str, object]:
        return {
            "particle_count": 1000,
            "mass_amu": 524.0,
            "charge": 1,
            "energy_mean_ev": 5.0,
            "energy_std_ev": 0.4,
            "half_width_xyz_mm": (0.5, 0.5, 0.5),
            "center_xyz_mm": (-48.8, 0.0, -18.4),
            "seed": 20260713,
        }

    def test_dotnet_random_known_seed_sequence(self) -> None:
        random = DotNetFrameworkRandom(1)

        self.assertAlmostEqual(random.next_double(), 0.24866858415709278)
        self.assertAlmostEqual(random.next_double(), 0.11074397718102856)

    def test_n100_is_exact_prefix_of_n1000(self) -> None:
        arguments = {
            "mass_amu": 524.0,
            "charge": 1,
            "energy_mean_ev": 5.0,
            "energy_std_ev": 0.4,
            "half_width_xyz_mm": (0.5, 0.5, 0.5),
            "center_xyz_mm": (-48.8, 0.0, -18.4),
            "seed": 20260713,
        }

        n100 = generate_particle_source(particle_count=100, **arguments)
        n1000 = generate_particle_source(particle_count=1000, **arguments)

        self.assertEqual(n100, n1000[:100])
        self.assertIn("5.24000000E+002", n100[0])

    def test_public_writer_preserves_n100_bytes_and_rejects_overwrite(self) -> None:
        arguments = dict(
            self.source_arguments(),
            particle_count=100,
            center_xyz_mm=(-48.8, 0.0, -18.42918680341103),
        )
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "candidate.ion"
            with self.assertRaisesRegex(ValueError, "explicit validator"):
                write_particle_source(source_path=source, **arguments)
            self.assertFalse(source.exists())
            receipt = write_particle_source(source_path=source, validator=validate_particle_source, **arguments)
            self.assertEqual(receipt["status"], "success")
            self.assertEqual(
                receipt["source_sha256"],
                "6287A54475008111A7F8AF87329F8AD08911066A564C508CFD424577D693229E",
            )
            with self.assertRaises(FileExistsError):
                write_particle_source(source_path=source, validator=validate_particle_source, **arguments)

    def test_existing_n1000_requires_exact_deterministic_rebuild(self) -> None:
        arguments = self.source_arguments()
        lines = generate_particle_source(**arguments)  # type: ignore[arg-type]
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "parent.ion"
            source.write_bytes(_serialized_particle_source(lines))
            report = validate_particle_source(
                source_path=source, **arguments  # type: ignore[arg-type]
            )
        self.assertEqual(report["status"], "success")
        self.assertEqual(report["particle_count"], 1000)

    def test_rebuild_rejects_seed_mass_geometry_and_energy_drift(self) -> None:
        arguments = self.source_arguments()
        lines = generate_particle_source(**arguments)  # type: ignore[arg-type]
        mutations = {
            "seed": 20260714,
            "mass_amu": 525.0,
            "center_xyz_mm": (-48.7, 0.0, -18.4),
            "half_width_xyz_mm": (0.4, 0.5, 0.5),
            "energy_mean_ev": 5.1,
            "energy_std_ev": 0.3,
        }
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "parent.ion"
            source.write_bytes(_serialized_particle_source(lines))
            for field, value in mutations.items():
                with self.subTest(field=field):
                    changed = dict(arguments)
                    changed[field] = value
                    with self.assertRaisesRegex(ValueError, "deterministic source"):
                        validate_particle_source(
                            source_path=source, **changed  # type: ignore[arg-type]
                        )


if __name__ == "__main__":
    unittest.main()
