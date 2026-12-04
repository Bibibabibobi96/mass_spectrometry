from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[2]


@unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 is required")
class InstalledResourceEntrypointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temporary = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temporary.name)
        cls.venv = cls.root / "venv"
        subprocess.run(
            [sys.executable, "-m", "venv", "--without-pip", str(cls.venv)],
            cwd=cls.root,
            check=True,
            capture_output=True,
            text=True,
            timeout=60,
        )
        cls.python = cls.venv / "Scripts/python.exe"
        cls.package = cls.venv / "Lib/site-packages/msplatform"
        shutil.copytree(
            REPO / "src/msplatform",
            cls.package,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        cls.workspace = cls.root / "workspace"
        cls.workspace.mkdir()
        cls.artifacts = cls.root / "artifacts"
        cls.caller = cls.root / "unrelated-caller"
        cls.caller.mkdir()
        poison = cls.root / "poison/msplatform"
        poison.mkdir(parents=True)
        (poison / "__init__.py").write_text(
            "raise RuntimeError('external PYTHONPATH was consumed')\n",
            encoding="utf-8",
        )
        cls.environment = {
            **os.environ,
            "PYTHONPATH": str(poison.parent),
            "SIMULATION_PYTHON_EXE": "",
        }

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temporary.cleanup()

    def assert_boundary(self, result: subprocess.CompletedProcess[str], sentinel: str) -> None:
        output = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0, output)
        self.assertIn(sentinel, output)
        self.assertNotIn("external PYTHONPATH was consumed", output)

    def test_response_application_replaces_retired_installed_resource(self) -> None:
        self.assertFalse((self.package/'workflows/resources/compare_responses.ps1').exists())
        self.assertFalse((self.package/'workflows/rf_mass_filter/response_comparison.py').exists())
        code = (
            "from pathlib import Path; import importlib.util, sys; "
            "spec = importlib.util.find_spec('msplatform.applications.rf_response_comparison'); "
            "assert Path(spec.origin).is_relative_to(Path(sys.argv[1])); "
            "assert importlib.util.find_spec('msplatform.workflows') is None; "
            "print('INSTALLED_RESPONSE_OWNER')"
        )
        result=subprocess.run([str(self.python),'-I','-B','-c',code,str(self.package)],
            cwd=self.caller,env=self.environment,capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertIn('INSTALLED_RESPONSE_OWNER',result.stdout)

    def test_compensation_uses_public_calculation_without_retired_powershell_entry(self) -> None:
        self.assertFalse((self.package / "workflows/resources/execute_oatof_compensation.ps1").exists())
        self.assertTrue((self.package / "compute/reflectron_compensation.py").is_file())
        self.assertTrue((self.package / "analysis/reflectron_voltage_fit.py").is_file())

    def test_freezer_copies_actual_installed_sources(self) -> None:
        code_root = self.root / "frozen-installed"
        script = self.root / "freeze-installed.ps1"
        quote = lambda value: "'" + str(value).replace("'", "''") + "'"
        script.write_text(
            "$ErrorActionPreference='Stop';Set-StrictMode -Version Latest\n"
            f". {quote(self.package / 'execution/resources/frozen_python_package.ps1')}\n"
            f"$package=New-FrozenPythonPackage -Python {quote(self.python)} "
            f"-SourceRoot {quote(self.package.parent)} -CodeRoot {quote(code_root)} "
            "-PythonModules @('src/msplatform/components/rf_multipole/transport_comparison.py') "
            "-RelativePaths @('src/msplatform/contracts/particle_count_policy.json')\n"
            "Assert-FrozenPythonPackage -Package $package\n"
            "$module=Get-FrozenPythonPackageFile -Package $package "
            "-RelativePath 'src/msplatform/components/rf_multipole/transport_comparison.py'\n"
            "if(-not(Test-Path -LiteralPath $module -PathType Leaf)){throw 'Installed module was not frozen'}\n"
            "Write-Output 'INSTALLED_FREEZE_PASS'\n",
            encoding="utf-8",
        )
        result = subprocess.run(
            [shutil.which("pwsh") or "pwsh", "-NoProfile", "-NonInteractive", "-File", str(script)],
            cwd=self.caller,
            env=self.environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("INSTALLED_FREEZE_PASS", result.stdout)
        self.assertTrue(
            (code_root / "src/msplatform/components/rf_multipole/transport_comparison.py").is_file()
        )

    def test_oa_registration_uses_isolated_installed_python(self) -> None:
        for name in ('register_candidate_layout_template.ps1','build_candidate_layout_placeholders.ps1'):
            self.assertFalse((self.package/'adapters/simion/resources'/name).exists())
        code = ("from pathlib import Path; "
                "from msplatform.compute.simion_layout_registration import SimionLayoutRegistrationRequest; "
                "SimionLayoutRegistrationRequest(Path('layout.iob'),Path('layout.con'),Path('source'),False,'oa_tof_four_slot')")
        result=subprocess.run([str(self.python),'-I','-B','-c',code],cwd=self.caller,
            env=self.environment,capture_output=True,text=True,timeout=30)
        self.assert_boundary(result,'explicit GUI creation and reopen confirmation is required')

    def test_multipole_registration_uses_isolated_installed_python(self) -> None:
        self.assertFalse((self.package / 'workflows/resources/register_simion_layout_template.ps1').exists())
        code = ("from pathlib import Path; "
                "from msplatform.compute.simion_layout_registration import SimionLayoutRegistrationRequest; "
                "SimionLayoutRegistrationRequest(Path('layout.iob'),Path('layout.con'),Path('source'),False,'rf_multipole_single_pa')")
        result = subprocess.run([str(self.python), '-I', '-B', '-c', code], cwd=self.caller,
            env=self.environment, capture_output=True, text=True, timeout=30)
        self.assert_boundary(result, 'explicit GUI creation and reopen confirmation is required')


if __name__ == "__main__":
    unittest.main()
