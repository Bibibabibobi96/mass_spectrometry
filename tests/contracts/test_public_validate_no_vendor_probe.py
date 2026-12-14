"""Public scientific validation is not a commercial host readiness check."""
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from importlib.resources import files
import io
import json
import os
from pathlib import Path
import platform
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

from msplatform.cli import main


ROOT = Path(__file__).resolve().parents[2]
VENDOR_TOOLS = {
    "simion": "SIMION-2020/simion.exe",
    "comsol": "COMSOL/comsol.exe",
    "comsol_launcher": "COMSOL/comsol-launcher.ps1",
    "matlab_root": "MATLAB",
    "solidworks": "SolidWorks/SLDWORKS.exe",
}
VENDOR_NAMES = {"simion", "comsol", "comsol-launcher", "matlab", "sldworks", "solidworks"}
VENDOR_FILENAMES = {"simion.exe", "comsol.exe", "comsol-launcher.ps1", "matlab.exe", "sldworks.exe",
                    "simion-2020", "testplanelib.lua"}


def deployment(root: Path, *, present: bool) -> list[str]:
    tools = {key: root / "unavailable-vendor-tools" / relative for key, relative in VENDOR_TOOLS.items()}
    if present:
        for path in (*tools.values(), tools["matlab_root"] / "bin/matlab.exe"):
            if path == tools["matlab_root"]:
                path.mkdir(parents=True, exist_ok=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"not a real executable or launcher")
    config = root / "deployment.json"
    config.write_text(json.dumps(dict(schema_version=1, role="execution_environment",
        tools=dict(python=sys.executable, powershell=sys.executable, **{k: str(v) for k, v in tools.items()}),
        policy=dict(host_state_path=str(root / "host.sqlite3")),
        profiles=dict(audit=dict(stage_policy_path=str(root / "not_needed.json"))))), encoding="utf-8")
    return ["--execution-environment", str(config), "--profile", "audit", "--workspace", str(root)]


@contextmanager
def without_vendor_probes():
    path_stat, which = Path.stat, shutil.which

    def stat(path, *args, **kwargs):
        if path.name.lower() in VENDOR_FILENAMES or "unavailable-vendor-tools" in path.parts:
            raise AssertionError(f"scientific validation probed a commercial path: {path}")
        return path_stat(path, *args, **kwargs)

    def find(executable, *args, **kwargs):
        if Path(executable).stem.lower() in VENDOR_NAMES:
            raise AssertionError(f"scientific validation searched PATH for: {executable}")
        return which(executable, *args, **kwargs)

    # Allow the Python runtime to cache ordinary Windows version metadata first.
    platform.uname()
    with patch.object(Path, "stat", stat), patch.object(shutil, "which", find), \
         patch("subprocess.Popen", side_effect=AssertionError("validation launched a process")):
        yield


def validate(author, *options):
    with redirect_stdout(io.StringIO()) as output:
        status = main(["validate", str(author), *options])
    if status != 0:
        raise AssertionError(f"CLI scientific validation returned {status}")
    return json.loads(output.getvalue())


class PublicValidateNoVendorProbeTests(unittest.TestCase):
    def test_reference_validation_does_not_load_a_vendor_tool(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "uniform_e.toml"
            source.write_bytes((ROOT / "research/reference_trace/inputs/uniform_e.toml").read_bytes())
            with without_vendor_probes():
                self.assertEqual(validate(source)["particle_tracer"], "scipy_dop853")

    def test_simion_and_comsol_authors_do_not_probe_configured_vendor_paths(self):
        examples = ("rf_split_oatof_native_small_v1", "oa_split_tof_comsol_small_v1")
        for present in (False, True):
            with self.subTest(present=present), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                options = deployment(root, present=present)
                for name in examples:
                    with self.subTest(author=name):
                        author = root / (name + ".json")
                        author.write_bytes(files("msplatform.examples").joinpath(author.name).read_bytes())
                        with without_vendor_probes():
                            result = validate(author, *options)
                        capabilities = result["capabilities"]
                        self.assertEqual(result["resolved"]["schema_version"], 4)
                        self.assertTrue(capabilities["implemented"])
                        self.assertIsNone(capabilities["host_available"])
                        self.assertFalse(capabilities["native_verified"])

    def test_oa_focus_validation_never_creates_scratch(self):
        from msplatform.applications.simion_tracing_plan import plan_tracing_execution
        from tests.contracts.test_support.oa_focus_native_input import make_focus_native_input

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            author, raw, _ = make_focus_native_input(root)
            options = deployment(root, present=False)
            altered = root / "altered.json"
            raw["drive"]["groups"]["oa"]["exit_grid"]["voltage_v"] += 1.0
            altered.write_text(json.dumps(raw), encoding="utf-8")
            before = set(root.iterdir())
            with (without_vendor_probes(),
                  patch("tempfile.TemporaryDirectory", side_effect=AssertionError("OA preview allocated scratch")),
                  patch.object(Path, "write_bytes", side_effect=AssertionError("OA preview wrote bytes"))):
                self.assertEqual(validate(author, *options)["capabilities"]["verification_scope"],
                                 "scientific_focus_authority_and_planes")
                with redirect_stderr(io.StringIO()) as error, self.assertRaises(SystemExit) as rejection:
                    validate(altered, *options)
                self.assertEqual(rejection.exception.code, 2)
                self.assertIn("campaign projection differs from the selected native model", error.getvalue())
            self.assertEqual(set(root.iterdir()), before)
        with self.assertRaisesRegex(TypeError, "not a relaxed execution plan"):
            plan_tracing_execution(None, _focus_plane_facts={})

    @unittest.skipUnless(os.name == "nt", "native source guard requires Windows write exclusion")
    def test_explicit_field_is_still_admitted_and_tampered_data_rejected(self):
        from msplatform.io.file_identity import file_sha256
        from msplatform.io.manifest_records import file_record
        from tests.contracts.test_simion_field_reference import fixture

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            options = deployment(root, present=False)
            artifact_root = root / "artifacts"
            artifact_root.mkdir()
            _, _, _, records, manifest = fixture(artifact_root)
            config = manifest.parent / "run_config.json"
            config.write_text("{}", encoding="utf-8")
            publication = json.loads(manifest.read_bytes())
            publication["run_config"] = file_record(config, "required_evidence")
            manifest.write_text(json.dumps(publication), encoding="utf-8")
            author = artifact_root / "author.json"
            body = json.loads(author.read_bytes())
            body["field_source"]["reference"]["sha256"] = file_sha256(manifest)
            author.write_text(json.dumps(body), encoding="utf-8")

            with without_vendor_probes():
                capabilities = validate(author, *options)["capabilities"]
                self.assertIsNone(capabilities["host_available"])
                self.assertFalse(capabilities["native_verified"])

                member = Path(records["workbench"]["path"])
                member.write_bytes(b"Z" + member.read_bytes()[1:])
                with redirect_stderr(io.StringIO()) as error, self.assertRaises(SystemExit) as exit_info:
                    validate(author, *options)
                self.assertEqual(exit_info.exception.code, 2)
                self.assertRegex(error.getvalue(), "identity|SHA-256")
