"""Direct capability/source diagnostics remain without the retired Plan compiler."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from msplatform.inputs.rf_runtime import resolve_runtime_profile
from msplatform.inputs.tracing_author import read_trace_author
from msplatform.io.file_identity import file_sha256
from msplatform.io.rf_transport_source import read_recorded_rf_source
from msplatform.particle_release.release import validate_release_spec
from tools.repository.owner_contracts import query_capabilities
from tools.repository.repository_root import REPO_ROOT

PROJECT="rf_multipole_ion_optics"
PROFILE="quadrupole_no_acceleration_full_length"


class DirectSourceDiagnosticTests(unittest.TestCase):
    def test_current_descriptor_query_has_only_real_owners_and_no_execution_authority(self):
        from tools.repository import owner_contracts as reporter

        actual_load = reporter.load_json

        def guarded_load(path):
            if Path(path).name == "project_registry.json":
                self.fail("capability reporting must not open the generated index")
            return actual_load(path)

        with patch.object(reporter, "load_json", side_effect=guarded_load):
            values = query_capabilities()
        self.assertEqual(len(values),8)
        self.assertTrue(all(x["owner_kind"]=="project" for x in values))
        self.assertTrue(all("safe_to_execute" not in x for x in values))
        selected=query_capabilities(owner="ion_processor")
        self.assertEqual([x["owner_id"] for x in selected],["ion_processor"])
        self.assertTrue(selected[0]["capabilities"])
        for owner in ("instrument_assembly","missing"):
            with self.subTest(owner=owner),self.assertRaisesRegex(ValueError,"Unknown capability owner"):
                query_capabilities(owner=owner)

    def test_source_capability_cli_does_not_create_context_outside_checkout(self):
        environment=dict(os.environ,PYTHONPATH=os.pathsep.join((str(REPO_ROOT/"src"),str(REPO_ROOT))))
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            result=subprocess.run([sys.executable,"-B","-X","utf8","-m","tools.repository.owner_contracts",
                "--list-capabilities","--owner","ion_processor"],cwd=root,env=environment,
                capture_output=True,text=True,encoding="utf-8",timeout=15)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertEqual([x["owner_id"] for x in json.loads(result.stdout)],["ion_processor"])
            self.assertEqual(list(root.iterdir()),[])
            rejected = subprocess.run([sys.executable, "-B", "-m", "tools.repository.owner_contracts",
                "--list-capabilities", "--output", str(root / "retired-index.json")], cwd=root,
                env=environment, capture_output=True, text=True, encoding="utf-8", timeout=15)
            self.assertEqual(rejected.returncode, 2)
            self.assertIn("unrecognized arguments: --output", rejected.stderr)
            self.assertEqual(list(root.iterdir()), [])

    def test_direct_runtime_validator_preserves_actual_rf_design_and_mother_source_without_gem(self):
        with patch("msplatform.adapters.simion.rf_geometry.render_physical_gem",side_effect=AssertionError("no GEM")), \
             patch("subprocess.Popen",side_effect=AssertionError("no native")):
            value=resolve_runtime_profile(REPO_ROOT,PROJECT,PROFILE)
        self.assertEqual(value["runtime_profile_id"],PROFILE)
        self.assertEqual(value["stop_stage"],"transport")
        design=value["design_profile_resolution"]["resolved_design"]
        self.assertEqual(design["identity"]["electrode_count"],4)
        self.assertEqual(design["geometry_mm"]["rod_length"],79.6)
        self.assertEqual(design["drive"]["frequency_Hz"],1100000.)
        source=value["particle_source"]
        self.assertEqual(source["profile_id"],"family_mother_sample_v1_n100")
        path = Path(source["path"])
        self.assertEqual(file_sha256(path).upper(), source["sha256"])
        binding = source["recorded_source_receipt"]
        _, rows = read_recorded_rf_source(
            path, Path(binding["path"]), expected_receipt_sha256=binding["sha256"])
        self.assertEqual([row["particle_id"] for row in rows], list(range(1, 101)))
        self.assertTrue(all(row["mass_amu"] == 100. and row["charge_state"] == 1 for row in rows))

    def test_direct_runtime_profile_rejects_missing_unknown_and_foreign_profiles(self):
        for profile in ("", "missing"):
            with self.subTest(profile=profile), self.assertRaisesRegex(ValueError, "unknown runtime profile"):
                resolve_runtime_profile(REPO_ROOT, PROJECT, profile)
        with self.assertRaisesRegex(ValueError,"identity differs"):
            resolve_runtime_profile(REPO_ROOT, "ion_processor", PROFILE)

    def test_current_release_validator_keeps_real_oa_mr_cohort_species_and_refuses_invalid_mass(self):
        path=REPO_ROOT/"src/msplatform/components/multi_reflection_tof/config/accelerator_component_release_n100.json"
        raw=path.read_bytes();release=json.loads(raw)
        validate_release_spec(release)
        self.assertEqual(release["particle_count"],100)
        self.assertEqual(release["mother_particle_count"],1000)
        self.assertEqual(release["species"]["mass_amu"],524.)
        self.assertEqual(release["species"]["charge_state"],1)
        for mass in (0.,True,float("nan")):
            bad=copy.deepcopy(release);bad["species"]["mass_amu"]=mass
            with self.subTest(mass=mass),self.assertRaises(ValueError):validate_release_spec(bad)
        self.assertEqual(path.read_bytes(),raw)

    def test_current_native_author_cannot_consume_old_plan_documents(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);path=root/"old.json"
            for role in ("solver_neutral_design_plan","execution_dry_run"):
                raw=json.dumps(dict(schema_version=2,role=role,safe_to_execute=True,
                    commands=[dict(entrypoint="must-not-open")])).encode()
                path.write_bytes(raw)
                with self.subTest(role=role),self.assertRaises(ValueError):read_trace_author(path)
                self.assertEqual(path.read_bytes(),raw)
                self.assertEqual([x.name for x in root.iterdir()],["old.json"])
