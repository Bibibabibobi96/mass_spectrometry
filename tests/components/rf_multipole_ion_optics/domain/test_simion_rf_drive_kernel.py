from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from msplatform.adapters.simion.resources import native_resource_path
from tests.test_support.standalone_lua import standalone_lua


ROOT = Path(__file__).resolve().parent
KERNEL = native_resource_path("rf_drive.lua")
LUA_TEST = ROOT / "test_simion_rf_drive.lua"
LUA = standalone_lua()


class SimionRfDriveKernelTests(unittest.TestCase):
    def test_kernel_is_pure_and_has_no_clock_or_callback_authority(self) -> None:
        source = KERNEL.read_text(encoding="utf-8")
        for forbidden in (
            "simion.workbench_program",
            "segment.",
            "ion_time_of_flight",
            "ion_time_of_birth",
            "adj_elect",
        ):
            self.assertNotIn(forbidden, source)
        self.assertIn("function kernel.new(config)", source)
        self.assertIn("local function apply_at(instrument_time_us, setter)", source)
        self.assertIn("local function apply_differential_at(instrument_time_us, setter)", source)

    def test_software_locator_refuses_vendor_installation_and_accepts_explicit_standalone(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            vendor = root / "SIMION-2020" / "lua.exe"
            vendor.parent.mkdir()
            vendor.touch()
            standalone = root / "lua5.1"
            standalone.touch()
            for env, found, expected in (({}, vendor, None), ({}, standalone, standalone),
                                         ({"SIMION_LUA_EXE": str(standalone)}, None, standalone)):
                with self.subTest(env=env, found=found), patch.dict(os.environ, env, clear=True), patch(
                    "tests.test_support.standalone_lua.shutil.which", return_value=str(found) if found else None
                ):
                    self.assertEqual(standalone_lua(), expected)
            with patch.dict(os.environ, {"SIMION_LUA_EXE": str(vendor)}, clear=True):
                with self.assertRaisesRegex(ValueError, "existing standalone Lua interpreter"):
                    standalone_lua()

    @unittest.skipUnless(LUA, "standalone Lua interpreter unavailable")
    def test_standalone_lua_executes_numerical_contract(self) -> None:
        result = subprocess.run(
            [
                str(LUA),
                str(LUA_TEST),
                str(KERNEL),
            ],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("SIMION_RF_DRIVE_KERNEL_TEST=PASS", result.stdout)


if __name__ == "__main__":
    unittest.main()
