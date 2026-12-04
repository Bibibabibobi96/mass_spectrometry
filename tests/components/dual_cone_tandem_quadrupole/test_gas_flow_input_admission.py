"""Actual installed scientific boundaries in isolated frozen source consumers."""

from pathlib import Path
import json
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import unittest
from msplatform.compute.gas_flow import GasFlowRequest, calculate_gas_flow
from msplatform.components.dual_cone_tandem_quadrupole.gas_flow_request import resolve_gas_flow_request
from tests.components.dual_cone_tandem_quadrupole.test_gas_flow_contract import _write_fixture

PROJECT = Path(__file__).resolve().parents[3] / "src/msplatform/components/dual_cone_tandem_quadrupole"
REPO = PROJECT.parents[3]
NAMES = ("baseline.json", "resolved_geometry.json", "gas_flow_science.json", "comsol_solver_numerics.json", "gas_environment.json")


def cold(root, code, paths):
    dependencies = list(dict.fromkeys(sysconfig.get_path(name) for name in ("purelib", "platlib")))
    bootstrap = "import sys,json,pathlib; sys.path.extend(json.loads(sys.argv[2])); sys.path.insert(0,sys.argv[1]); "
    return subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            "-B",
            "-c",
            bootstrap + code,
            str(root / "src"),
            json.dumps(dependencies),
            *map(str, paths),
        ],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )


class GasFlowInputAdmissionTests(unittest.TestCase):
    def test_frozen_geometry_pair_and_stale_failure_stop_downstream(self):
        for scenario in ("normal", "stale", "source_changed"):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                shutil.copytree(
                    REPO / "src/msplatform", root / "src/msplatform", ignore=shutil.ignore_patterns("__pycache__")
                )
                paths = []
                for name in NAMES:
                    target = root / name
                    target.write_bytes((PROJECT / "config" / name).read_bytes())
                    paths.append(target)
                if scenario == "stale":
                    paths[1].write_bytes(paths[1].read_bytes() + b" ")
                if scenario == "source_changed":
                    poison = root / "active_source/msplatform/components/dual_cone_tandem_quadrupole"
                    poison.mkdir(parents=True)
                    (poison / "gas_flow_request.py").write_text("raise RuntimeError('ACTIVE_REPO_FALLBACK')", encoding="utf-8")
                code = """
from msplatform.components.dual_cone_tandem_quadrupole.gas_flow_request import resolve_gas_flow_request
import numpy
request=resolve_gas_flow_request(*map(pathlib.Path,sys.argv[3:8]))
assert set(request['inputs'])=={'baseline','geometry','science','numerics','environment','species_data','constants_data','transport_data'}
assert all(pathlib.Path(module.__file__).resolve().is_relative_to(pathlib.Path(sys.argv[1]).resolve())
           for name,module in sys.modules.items() if name=='msplatform' or name.startswith('msplatform.'))
print('GEOMETRY_INPUT_ADMISSION=PASS NUMPY='+numpy.__version__)
"""
                result = cold(root, code, paths)
                if scenario == "stale":
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("resolved geometry is stale", result.stderr)
                else:
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertIn("GEOMETRY_INPUT_ADMISSION=PASS NUMPY=", result.stdout)
                self.assertNotIn("ACTIVE_REPO_FALLBACK", result.stdout + result.stderr)
                self.assertFalse((root / "artifacts").exists())

    def test_postprocess_imports_gas_field_from_frozen_repository_snapshot(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            shutil.copytree(
                REPO / "src/msplatform", root / "src/msplatform", ignore=shutil.ignore_patterns("__pycache__")
            )
            original_paths = tuple((PROJECT / "config" / name).resolve() for name in NAMES)
            request = resolve_gas_flow_request(*original_paths)
            science = root / "science_resolved.json"
            science.write_text(json.dumps(request["projected_science"], indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
            numerics, geometry = root / NAMES[3], root / NAMES[1]
            numerics.write_bytes(original_paths[3].read_bytes())
            geometry.write_bytes(original_paths[1].read_bytes())
            csv_path, metadata_path = _write_fixture(root, science_path=science, numerics_path=numerics, geometry_path=geometry)
            paths = [csv_path, metadata_path, science, numerics, geometry]
            code = """
from msplatform.components.dual_cone_tandem_quadrupole import gas_field_validation as gas_field
assert pathlib.Path(gas_field.__file__).resolve().is_relative_to(pathlib.Path(sys.argv[1]).resolve())
gas_field.validate_gas_field(*map(pathlib.Path,sys.argv[3:8]))
print('FROSNAPSHOT')
"""
            result = cold(root, code, paths)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("FROSNAPSHOT", result.stdout)
            self.assertNotIn("ACTIVE_FALLBACK", result.stdout + result.stderr)
            (root / "src/msplatform/components/dual_cone_tandem_quadrupole/gas_field_validation.py").unlink()
            missing = cold(root, code, paths)
            self.assertNotEqual(missing.returncode, 0)
            self.assertIn("gas_field", missing.stderr)

    def test_explicit_scientific_paths_validate_and_reject_stale_or_missing(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            paths = [root / name for name in NAMES]
            for path, name in zip(paths, NAMES, strict=True):
                path.write_bytes((PROJECT / "config" / name).read_bytes())
            resolved = resolve_gas_flow_request(*paths)
            self.assertEqual(len(resolved["inputs"]), 8)
            paths[1].write_bytes(paths[1].read_bytes() + b" ")
            with self.assertRaisesRegex(ValueError, "resolved geometry is stale"):
                resolve_gas_flow_request(*paths)
            paths[1].unlink()
            with self.assertRaises((ValueError, OSError)):
                resolve_gas_flow_request(*paths)

    def test_compute_forwards_exact_explicit_paths(self):
        from unittest.mock import patch
        paths = tuple(Path("fixture") / name for name in NAMES)
        context, store, product = object(), object(), object()
        with patch("msplatform.applications.comsol_gas_flow.solve_axisymmetric_gas_flow", return_value=product) as solve:
            self.assertIs(calculate_gas_flow(GasFlowRequest(*paths), context=context, artifact_store=store), product)
        solve.assert_called_once_with(*paths, context=context, resume=None, run_id=None, artifact_store=store)
