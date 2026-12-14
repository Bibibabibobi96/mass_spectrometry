from __future__ import annotations

import json
import math
import hashlib
import os
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import unittest
from pathlib import Path
from msplatform.contracts.particle_count_policy import POLICY_PATH

import numpy as np

from msplatform.execution.inputs import enumerate_python_sources
from msplatform.io.release_state_table import (
    RELEASE_STATE_TABLE_FORMAT, read_release_state_table, release_state_identity, write_release_state_table,
)
from msplatform.adapters.simion.rf_ion11_source import (
    read_ion11_source_states as ion11_sources,
)
from msplatform.components.rf_multipole.official_particle_table import (
    generate as generate_official_table,
)
from msplatform.components.rf_multipole.paired_particle_source_bundle import (
    generate_bundle as generate_neutral_bundle,
    generate_single_table,
)
from msplatform.components.rf_multipole.interface_particle_source import (
    BUNDLE_ROLE,
    BUNDLE_VERSION,
    POINT_IDS,
    load_interface_point_specs,
)

from msplatform.applications.rf_paired_source import (
    generate_interface_bundle as generate_bundle,
    validate_interface_bundle as validate_bundle,
)


PROJECT_ROOT = Path(__file__).resolve().parents[4] / "src" / "msplatform" / "components" / "rf_multipole"
REPOSITORY_ROOT = PROJECT_ROOT.parents[3]
GENERATOR = (
    REPOSITORY_ROOT / "src/msplatform/applications/rf_paired_source.py"
)
SOURCE_FAMILY = PROJECT_ROOT / "variants" / "quadrupole" / "config" / "interface_readiness_particle_source.json"
DISTRIBUTION = PROJECT_ROOT / "variants" / "quadrupole" / "config" / "official_particle_source.json"
RESOLVED = PROJECT_ROOT / "variants" / "quadrupole" / "config" / "resolved_design_official.json"


class InterfaceParticleTableTests(unittest.TestCase):
    def test_paired_simion_projection_preserves_full_and_batch_source_bytes(self) -> None:
        import csv
        from msplatform.adapters.simion.rf_source_projection import render_canonical_rows
        from msplatform.components.rf_multipole.interface_geometry import transport_numerical_domain
        from msplatform.components.rf_multipole.particle_source_binding import resolve_binding
        from msplatform.io.release_state_table import CANONICAL_COLUMNS

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bundle = generate_bundle(SOURCE_FAMILY, DISTRIBUTION, RESOLVED, root, policy_path=POLICY_PATH)
            metadata = root / "paired_particle_bundle.json"
            resolved = json.loads(RESOLVED.read_text(encoding="utf-8"))
            domain = transport_numerical_domain(resolved)
            rectangular = resolved["geometry_mm"]["enclosure"]["model"] == "rectangular_reference_enclosure_v1"
            for artifact in bundle["artifacts"]:
                if artifact["representation"] != "canonical10":
                    continue
                point, count = artifact["operating_point_id"], artifact["particle_count"]
                with self.subTest(point=point, count=count):
                    path = root / artifact["relative_path"]
                    source = resolve_binding(metadata, SOURCE_FAMILY, DISTRIBUTION, RESOLVED, point,
                                             count, "canonical10", path, policy_path=POLICY_PATH)
                    before = path.read_bytes()
                    rows = read_release_state_table(path)
                    out = [root / "out.fly2", root / "source.lua"]
                    prefix = [sys.executable, "-B", "-m", "msplatform.applications.rf_simion_source"]
                    inputs = ["--resolved-design", str(RESOLVED), "--source-family", str(SOURCE_FAMILY),
                              "--operating-point", point, "--expected-source-family-sha256",
                              source["source_family_sha256"], "--fly2", str(out[0]), "--source-states-lua", str(out[1])]
                    bound = ["--canonical-table-format", source["canonical_table_format"],
                             "--expected-paired-table-sha256", source["canonical10_sha256"]]
                    for batch in (False, True):
                        limits = dict(particle_id_min=11, particle_id_max=17, simion_particle_id_offset=10) if batch else {}
                        batch_args = [arg for name, value in limits.items() for arg in ("--"+name.replace("_", "-"), str(value))]
                        expected = render_canonical_rows(rows, mass_amu=rows[0]["mass_amu"],
                            charge=rows[0]["charge_state"], transverse_origin_mm=0.0 if rectangular else domain["radius_mm"],
                            axial_shift_mm=0.0 if rectangular else -domain["z_min_mm"], **limits)
                        child = subprocess.run([*prefix, "--particles", str(path), *inputs, *bound, *batch_args],
                                               cwd=root, text=True, capture_output=True, timeout=30)
                        self.assertEqual(child.returncode, 0, child.stderr)
                        # Path.write_text uses platform-native newline projection; compare its exact readback.
                        self.assertEqual([item.read_text(encoding="ascii") for item in out], list(expected[:2]))
                        self.assertEqual(expected[2], 7 if batch else count)
                        for item in out:
                            item.unlink()
                    csv_copy = root / "retired.csv"
                    with csv_copy.open("w", encoding="utf-8", newline="") as stream:
                        writer = csv.DictWriter(stream, fieldnames=CANONICAL_COLUMNS)
                        writer.writeheader()
                        writer.writerows(rows)
                    tampered = root / "mutated.parquet"
                    rows[0]["x_mm"] += .001
                    write_release_state_table(tampered, rows)
                    for candidate, authority, message in (
                            (path, bound[:2], "explicit format, SHA-256"),
                            (csv_copy, bound, "SHA-256 differs"),
                            (tampered, bound, "SHA-256 differs"),
                            (root / "missing.parquet", bound, "No such file")):
                        child = subprocess.run([*prefix, "--particles", str(candidate), *inputs, *authority],
                                               cwd=root, text=True, capture_output=True, timeout=30)
                        self.assertNotEqual(child.returncode, 0, child.stdout)
                        self.assertIn(message, child.stderr)
                        self.assertFalse(any(item.exists() for item in out))
                    self.assertEqual(path.read_bytes(), before)

    def test_current_bundle_rejects_retired_schema_and_mutated_policy(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            generate_bundle(SOURCE_FAMILY, DISTRIBUTION, RESOLVED, root, policy_path=POLICY_PATH)
            path = root / "paired_particle_bundle.json"
            original = path.read_bytes()
            data = json.loads(original)
            self.assertEqual(data["policy"]["source"], "src/msplatform/contracts/particle_count_policy.json")
            legacy = dict(data, schema_version=1)
            legacy.pop("canonical_table_format")
            path.write_text(json.dumps(legacy))
            before = path.read_bytes()
            with self.assertRaisesRegex(ValueError, "metadata identity"):
                validate_bundle(path, SOURCE_FAMILY, DISTRIBUTION, RESOLVED, policy_path=POLICY_PATH)
            self.assertEqual(path.read_bytes(), before)
            for key, value in (("source", "common/contracts/particle_count_policy.json"),
                               ("source", "arbitrary/policy.json"), ("sha256", "0" * 64), ("functional_count", 99)):
                changed = json.loads(original)
                changed["policy"][key] = value
                path.write_text(json.dumps(changed))
                with self.subTest(key=key), self.assertRaisesRegex(ValueError, "policy identity differs"):
                    validate_bundle(path, SOURCE_FAMILY, DISTRIBUTION, RESOLVED, policy_path=POLICY_PATH)
            missing = json.loads(original)
            del missing["policy"]["sha256"]
            path.write_text(json.dumps(missing))
            with self.assertRaisesRegex(ValueError, "policy identity differs"):
                validate_bundle(path, SOURCE_FAMILY, DISTRIBUTION, RESOLVED, policy_path=POLICY_PATH)

    def test_fixed_and_uniform_energy_points_preserve_paired_phase_space(self) -> None:
        with tempfile.TemporaryDirectory() as root_text:
            root = Path(root_text)
            distribution = {
                "time_of_birth_us": {"min": 0.0, "max": 1.0},
                "position_mm": {"axial": 0.0, "transverse_1": {"min": -0.1, "max": 0.1},
                                "transverse_2": {"min": -0.1, "max": 0.1}},
                "direction": {"half_angle_deg": 5.0}, "cwf": 1, "color": 3,
            }
            family = {
                "paired_sampling": {"base_seed": 10},
                "operating_points": {
                    "uniform": {"mass_amu": 100, "charge_state": 1,
                                "kinetic_energy_eV": {"distribution": "uniform", "min": 1.8, "max": 2.2}},
                    "fixed": {"mass_amu": 100, "charge_state": 1,
                              "kinetic_energy_eV": {"distribution": "fixed", "value": 5.0}},
                },
            }
            distribution_path = root / "distribution.json"
            family_path = root / "family.json"
            distribution_path.write_text(json.dumps(distribution), encoding="utf-8")
            family_path.write_text(json.dumps(family), encoding="utf-8")
            tables = []
            for point in ("uniform", "fixed"):
                output = root / f"{point}.ion"
                generate_single_table(
                    family_path,
                    distribution_path,
                    point,
                    100,
                    output,
                    root / f"{point}.json",
                    seed=77,
                 policy_path=POLICY_PATH)
                tables.append(np.loadtxt(output, delimiter=","))
            uniform, fixed = tables
            self.assertTrue(np.array_equal(uniform[:, :8], fixed[:, :8]))
            self.assertTrue(np.array_equal(uniform[:, 9:], fixed[:, 9:]))
            self.assertFalse(np.array_equal(uniform[:, 8], fixed[:, 8]))

    def test_n100_is_prefix_of_n1000(self) -> None:
        with tempfile.TemporaryDirectory() as root_text:
            root = Path(root_text)
            distribution = {
                "time_of_birth_us": {"min": 0.0, "max": 1.0},
                "position_mm": {"axial": 0.0, "transverse_1": {"min": -0.1, "max": 0.1},
                                "transverse_2": {"min": -0.1, "max": 0.1}},
                "direction": {"half_angle_deg": 5.0}, "cwf": 1, "color": 3,
            }
            family = {
                "paired_sampling": {"base_seed": 10},
                "operating_points": {
                    "reference": {"mass_amu": 100, "charge_state": 1,
                                  "kinetic_energy_eV": {"distribution": "fixed", "value": 2.0}},
                },
            }
            distribution_path = root / "distribution.json"
            family_path = root / "family.json"
            distribution_path.write_text(json.dumps(distribution), encoding="utf-8")
            family_path.write_text(json.dumps(family), encoding="utf-8")
            tables = {}
            for count in (100, 1000, 1001, 1002):
                output = root / f"n{count}.ion"
                generate_single_table(
                    family_path,
                    distribution_path,
                    "reference",
                    count,
                    output,
                    root / f"n{count}.json",
                 policy_path=POLICY_PATH)
                tables[count] = np.loadtxt(output, delimiter=",")
            self.assertTrue(np.array_equal(tables[100], tables[1000][:100]))
            self.assertTrue(np.array_equal(tables[1000], tables[1001][:1000]))
            self.assertTrue(np.array_equal(tables[1001], tables[1002][:1001]))

    def test_official_source_allows_counts_above_registered_samples(self) -> None:
        n1000 = generate_official_table(1000)
        n1001 = generate_official_table(1001)
        n1002 = generate_official_table(1002)
        self.assertEqual(n1001.shape, (1001, 11))
        self.assertTrue(np.array_equal(n1000, n1001[:1000]))
        self.assertTrue(np.array_equal(n1001, n1002[:1001]))

    def test_paired_bundle_freezes_prefixes_mapping_and_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as root_text:
            root = Path(root_text)
            metadata = generate_bundle(SOURCE_FAMILY, DISTRIBUTION, RESOLVED, root, policy_path=POLICY_PATH)
            metadata_path = root / "paired_particle_bundle.json"
            self.assertEqual(validate_bundle(metadata_path, SOURCE_FAMILY, DISTRIBUTION, RESOLVED, policy_path=POLICY_PATH), metadata)
            self.assertEqual(len(metadata["artifacts"]), 8)
            self.assertEqual(
                metadata["operating_point_ids"],
                ["official_100amu_2eV", "rf_to_oatof_100amu_5eV"],
            )
            official = PROJECT_ROOT / "variants" / "quadrupole" / "config" / "particles" / "official_fixed_100.ion"
            self.assertTrue(
                np.array_equal(
                    np.loadtxt(
                        root / "official_100amu_2eV_n100.ion",
                        delimiter=",",
                    ),
                    np.loadtxt(official, delimiter=","),
                )
            )
            for point_id in metadata["operating_point_ids"]:
                ion_path = root / f"{point_id}_n100.ion"
                canonical_path = root / f"{point_id}_n100_canonical.parquet"
                self.assertNotIn(b"\r", ion_path.read_bytes())
                ion = ion11_sources(ion_path)
                rows = read_release_state_table(canonical_path)
                master = read_release_state_table(root / f"{point_id}_n1000_canonical.parquet")
                self.assertEqual(rows, master[:100])
                canonical = {row["particle_id"]: row for row in rows}
                self.assertEqual(set(ion), set(canonical))
                for particle_id in ion:
                    for native_field, table_field in (
                        ("axial_z_mm", "z_mm"), ("transverse_x_mm", "x_mm"), ("transverse_y_mm", "y_mm"),
                        ("velocity_axial_m_s", "vz_m_s"), ("velocity_x_m_s", "vx_m_s"),
                        ("velocity_y_m_s", "vy_m_s"),
                    ):
                        self.assertTrue(
                            math.isclose(ion[particle_id][native_field], canonical[particle_id][table_field],
                                         rel_tol=0.0, abs_tol=1e-5),
                            f"{point_id} particle {particle_id} {native_field}",
                        )
                entry = next(item for item in metadata["artifacts"] if item["relative_path"] == canonical_path.name)
                for name, value in release_state_identity(rows).items():
                    self.assertEqual(entry[name], value)
            self.assertEqual(metadata["schema_version"], 2)
            self.assertEqual(metadata["canonical_table_format"], RELEASE_STATE_TABLE_FORMAT)
            self.assertFalse(any(root.glob("*.csv")))
            control = np.loadtxt(
                root / "official_100amu_2eV_n100.ion", delimiter=","
            )
            candidate = np.loadtxt(
                root / "rf_to_oatof_100amu_5eV_n100.ion", delimiter=","
            )
            self.assertTrue(np.array_equal(control[:, :8], candidate[:, :8]))
            self.assertTrue(np.array_equal(control[:, 9:], candidate[:, 9:]))
            self.assertFalse(np.array_equal(control[:, 8], candidate[:, 8]))

    def test_bundle_uses_explicit_selected_policy_identity(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            policy = root / "policy.json"
            policy.write_bytes(POLICY_PATH.read_bytes())
            bundle = root / "bundle"
            generate_bundle(SOURCE_FAMILY, DISTRIBUTION, RESOLVED, bundle, policy_path=policy)
            metadata = bundle / "paired_particle_bundle.json"
            validated = validate_bundle(metadata, SOURCE_FAMILY, DISTRIBUTION, RESOLVED, policy_path=policy)
            self.assertEqual(validated["policy"]["sha256"], hashlib.sha256(policy.read_bytes()).hexdigest().upper())
            policy.write_bytes(policy.read_bytes() + b"\n")
            with self.assertRaisesRegex(ValueError, "policy identity differs"):
                validate_bundle(metadata, SOURCE_FAMILY, DISTRIBUTION, RESOLVED, policy_path=policy)
            with self.assertRaises(FileNotFoundError):
                validate_bundle(metadata, SOURCE_FAMILY, DISTRIBUTION, RESOLVED, policy_path=root / "missing.json")

    def test_bundle_validator_rejects_artifact_corruption(self) -> None:
        with tempfile.TemporaryDirectory() as root_text:
            root = Path(root_text)
            generate_bundle(SOURCE_FAMILY, DISTRIBUTION, RESOLVED, root, policy_path=POLICY_PATH)
            source = root / "official_100amu_2eV_n100.ion"
            source.write_bytes(source.read_bytes() + b"1,2,3\n")
            metadata_path = root / "paired_particle_bundle.json"
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            for artifact in metadata["artifacts"]:
                if artifact["relative_path"] == source.name:
                    artifact["sha256"] = hashlib.sha256(source.read_bytes()).hexdigest().upper()
            metadata_path.write_text(
                json.dumps(metadata, indent=2) + "\n", encoding="utf-8"
            )
            with self.assertRaisesRegex(
                ValueError, "prefix source validation|frozen latent family"
            ):
                validate_bundle(
                    metadata_path,
                    SOURCE_FAMILY,
                    DISTRIBUTION,
                    RESOLVED,
                 policy_path=POLICY_PATH)

    def test_frozen_binding_rejects_wrong_member_and_rehashed_state(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            generate_bundle(SOURCE_FAMILY, DISTRIBUTION, RESOLVED, root, policy_path=POLICY_PATH)
            metadata_path = root / "paired_particle_bundle.json"
            initial = json.loads(metadata_path.read_text(encoding="utf-8"))
            point = POINT_IDS[0]
            paths = {}
            bindings = {}
            for representation in ("ion11", "canonical10"):
                recorded = next(
                    item for item in initial["artifacts"]
                    if item["representation"] == representation
                    and item["operating_point_id"] == point
                    and item["particle_count"] == 100
                )
                paths[representation] = root / recorded["relative_path"]
                output = root / f"{representation}_binding.json"
                arguments = [
                    sys.executable, "-m",
                    "msplatform.components.rf_multipole.particle_source_binding",
                    "--particle-count-policy", str(POLICY_PATH), "--bundle-metadata", str(metadata_path),
                    "--source-family", str(SOURCE_FAMILY), "--distribution", str(DISTRIBUTION),
                    "--resolved-design", str(RESOLVED), "--operating-point", point,
                    "--particle-count", "100", "--consumed-representation", representation,
                    "--expected-consumed", str(paths[representation]), "--output", str(output),
                ]
                completed = subprocess.run(
                    arguments, cwd=REPOSITORY_ROOT, capture_output=True,
                    text=True, timeout=30, check=False,
                )
                self.assertEqual(completed.returncode, 0, completed.stderr)
                bindings[representation] = json.loads(output.read_text(encoding="utf-8"))
                self.assertEqual(bindings[representation]["consumed_sha256"], recorded["sha256"])
            self.assertEqual(
                bindings["canonical10"]["source_sample_family_sha256"],
                bindings["ion11"]["source_sample_family_sha256"],
            )
            rejected = root / "rejected.json"
            arguments[arguments.index("--output") + 1] = str(rejected)
            arguments[arguments.index("--expected-consumed") + 1] = str(paths["ion11"])
            wrong = subprocess.run(
                arguments, cwd=REPOSITORY_ROOT, capture_output=True,
                text=True, timeout=30, check=False,
            )
            self.assertNotEqual(wrong.returncode, 0)
            self.assertIn("consumed particle table differs from its bundle artifact", wrong.stderr)
            self.assertFalse(rejected.exists())

            particle_file = paths["canonical10"]
            rows = read_release_state_table(particle_file)
            rows[0]["birth_time_s"] += 1e-10
            write_release_state_table(particle_file, rows)
            recorded["sha256"] = hashlib.sha256(particle_file.read_bytes()).hexdigest().upper()
            recorded.update(release_state_identity(rows))
            metadata_path.write_text(json.dumps(initial), encoding="utf-8")
            arguments[arguments.index("--expected-consumed") + 1] = str(particle_file)
            changed = subprocess.run(
                arguments, cwd=REPOSITORY_ROOT, capture_output=True,
                text=True, timeout=30, check=False,
            )
            self.assertNotEqual(changed.returncode, 0)
            self.assertIn("paired particle bundle artifact differs from frozen latent family", changed.stderr)
            self.assertFalse(rejected.exists())

    def test_retired_interface_workflow_cli_is_absent(self) -> None:
        environment = os.environ.copy()
        environment["PYTHONPATH"] = str(REPOSITORY_ROOT / "src")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for module in ("generate_particle_table", "particle_source_policy"):
                completed = subprocess.run(
                    [sys.executable, "-X", "utf8", "-m",
                     "msplatform.workflows.rf_interface_readiness." + module, "--help"],
                    cwd=root, env=environment, capture_output=True, text=True, timeout=30,
                )
                self.assertNotEqual(completed.returncode, 0)
                self.assertIn("No module named", completed.stderr)
            self.assertEqual(list(root.iterdir()), [])
        self.assertFalse((REPOSITORY_ROOT / "src/msplatform/workflows/rf_interface_readiness/__init__.py").exists())

    def test_bundle_cli_rejects_mixed_branch_arguments(self) -> None:
        legacy = ["--particles", "100", "--operating-point", "unused", "--output", "unused", "--metadata", "unused"]
        with tempfile.TemporaryDirectory() as root_text:
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "msplatform.applications.rf_paired_source",
                    "--particle-count-policy", str(POLICY_PATH),
                    "--source-family",
                    str(SOURCE_FAMILY),
                    "--distribution",
                    str(DISTRIBUTION),
                    "--resolved-design",
                    str(RESOLVED),
                    "--bundle-output-dir",
                    root_text,
                    *legacy,
                ],
                check=False,
                capture_output=True,
                text=True,
                cwd=REPOSITORY_ROOT,
                timeout=60,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("unrecognized arguments: " + " ".join(legacy), result.stderr)
            self.assertEqual(list(Path(root_text).iterdir()), [])

    def test_bundle_cli_generates_and_validates_current_contract(self) -> None:
        with tempfile.TemporaryDirectory() as root_text:
            root = Path(root_text)
            environment = os.environ.copy()
            environment["PYTHONPATH"] = str(REPOSITORY_ROOT / "src")
            common = [
                sys.executable,
                "-m",
                "msplatform.applications.rf_paired_source",
                "--particle-count-policy", str(POLICY_PATH),
                    "--source-family",
                str(SOURCE_FAMILY),
                "--distribution",
                str(DISTRIBUTION),
                "--resolved-design",
                str(RESOLVED),
            ]
            generated = subprocess.run(
                common + ["--bundle-output-dir", str(root)],
                check=True,
                capture_output=True,
                text=True,
                cwd=root,
                env=environment,
                timeout=60,
            )
            validated = subprocess.run(
                common + ["--validate-bundle", str(root / "paired_particle_bundle.json")],
                check=True,
                capture_output=True,
                text=True,
                cwd=root,
                env=environment,
                timeout=60,
            )
            self.assertIn("PARTICLES=1000", generated.stdout)
            self.assertIn("BUNDLE_VALIDATION=true", validated.stdout)

    def test_frozen_package_tree_validates_current_bundle(self) -> None:
        with tempfile.TemporaryDirectory() as root_text:
            root = Path(root_text)
            bundle = root / "bundle"
            generate_bundle(SOURCE_FAMILY, DISTRIBUTION, RESOLVED, bundle, policy_path=POLICY_PATH)
            code_root = root / "code"
            copies = ((
                REPOSITORY_ROOT / "src/msplatform/contracts/particle_count_policy.json",
                code_root / "src/msplatform/contracts/particle_count_policy.json",
            ),)
            copies += tuple((REPOSITORY_ROOT / relative, code_root / relative)
                for relative in enumerate_python_sources(REPOSITORY_ROOT,
                    package_roots=['src/msplatform'], provider_root='src/msplatform',
                    resource_suffixes=('.schema.json',)))
            for source, destination in copies:
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination)
            environment = os.environ.copy()
            environment.pop("PYTHONPATH", None)
            environment["PYTHONNOUSERSITE"] = "1"
            dependency_roots = [sysconfig.get_path("purelib"), sysconfig.get_path("platlib"),
                *[sysconfig.get_path(name, vars=dict(base=sys.base_prefix, platbase=sys.base_prefix))
                  for name in ("purelib", "platlib")]]
            bootstrap = """
import json, pathlib, runpy, sys
root = pathlib.Path(sys.argv.pop(1)).resolve()
dependencies = json.loads(sys.argv.pop(1))
sys.path.extend(dict.fromkeys(dependencies))
sys.path[:0] = [str(root / 'src'), str(root)]
import msplatform
assert pathlib.Path(msplatform.__file__).resolve().is_relative_to(root / 'src')
assert 'sitecustomize' not in sys.modules
module = 'msplatform.applications.rf_paired_source'
sys.argv = [module, *sys.argv[1:]]
runpy.run_module(module, run_name='__main__')
for name, loaded in tuple(sys.modules.items()):
    if name.startswith('msplatform') and getattr(loaded, '__file__', None):
        assert pathlib.Path(loaded.__file__).resolve().is_relative_to(root / 'src'), name
"""
            result = subprocess.run(
                [sys.executable, "-I", "-S", "-B", "-c", bootstrap, str(code_root), json.dumps(dependency_roots),
                    "--particle-count-policy", str(code_root / "src/msplatform/contracts/particle_count_policy.json"),
                    "--source-family",
                    str(SOURCE_FAMILY),
                    "--distribution",
                    str(DISTRIBUTION),
                    "--resolved-design",
                    str(RESOLVED),
                    "--validate-bundle",
                    str(bundle / "paired_particle_bundle.json"),
                ],
                check=True,
                capture_output=True,
                text=True,
                cwd=code_root,
                env=environment,
                timeout=60,
            )
            self.assertIn("BUNDLE_VALIDATION=true", result.stdout)

    def test_interface_policy_rejects_missing_extra_and_changed_energy_points(
        self,
    ) -> None:
        family = json.loads(SOURCE_FAMILY.read_text(encoding="utf-8"))
        mutations = []
        missing = json.loads(json.dumps(family))
        missing["operating_points"].pop(POINT_IDS[1])
        mutations.append(missing)
        wrong_mass = json.loads(json.dumps(family))
        wrong_mass["operating_points"][POINT_IDS[0]]["mass_amu"] = 99
        mutations.append(wrong_mass)
        changed = json.loads(json.dumps(family))
        changed["operating_points"][POINT_IDS[1]]["kinetic_energy_eV"]["value"] = 4.9
        mutations.append(changed)
        with tempfile.TemporaryDirectory() as root_text:
            root = Path(root_text)
            for index, document in enumerate(mutations):
                path = root / f"family_{index}.json"
                path.write_text(json.dumps(document), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "interface"):
                    load_interface_point_specs(path)

    def test_neutral_bundle_requires_explicit_unique_specification(self) -> None:
        specs = load_interface_point_specs(SOURCE_FAMILY)
        with tempfile.TemporaryDirectory() as root_text:
            with self.assertRaisesRegex(ValueError, "duplicated"):
                generate_neutral_bundle(
                    SOURCE_FAMILY,
                    DISTRIBUTION,
                    RESOLVED,
                    Path(root_text),
                    point_ids=(POINT_IDS[0], POINT_IDS[0]),
                    point_specs={POINT_IDS[0]: specs[POINT_IDS[0]]},
                    bundle_role=BUNDLE_ROLE,
                    bundle_version=BUNDLE_VERSION,
                 policy_path=POLICY_PATH)


if __name__ == "__main__":
    unittest.main()
