from __future__ import annotations

import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[4] / "src" / "msplatform" / "components" / "rf_multipole"
REPO = ROOT.parents[3]
GEM = REPO / "src/msplatform/adapters/simion/resources/multipole_layout_placeholder.gem"
BUILDER = REPO / "src/msplatform/adapters/simion/resources/build_simion_layout_placeholder.ps1"
REGISTER = REPO / "src/msplatform/applications/simion_layout_registration.py"
INSPECTOR = REPO / "src/msplatform/adapters/simion/resources/inspect_simion_layout_template.lua"
RUNNER = REPO / "src/msplatform/applications/resources/run_simion_finite_3d_transport.ps1"
RUNTIME_BUILDER = REPO / "src/msplatform/adapters/simion/resources/build_simion_runtime_iob.lua"
TEMPLATE_SUPPORT = REPO / "src/msplatform/applications/resources/rf_simion_run_inputs.ps1"


class SimionLayoutTemplateContractTests(unittest.TestCase):
    def test_placeholder_is_small_and_nonphysical(self) -> None:
        source = GEM.read_text(encoding="ascii")
        self.assertIn("pa_define(5,5,5,planar,none,electrostatic,,1,1,1)", source)
        self.assertEqual(len(re.findall(r"(?m)^e\(\d+\)", source)), 1)
        for forbidden in ("139.81792", "1.1e6", "quadrupole geometry"):
            self.assertNotIn(forbidden, source.lower())

    def test_builder_only_prepares_gui_source(self) -> None:
        self.assertFalse((REPO/"src/msplatform/workflows/resources/build_simion_layout_placeholder.ps1").exists())
        source = BUILDER.read_text(encoding="utf-8-sig")
        for dependency in ("execution/resources/require_powershell7.ps1","execution/resources/workspace_paths.ps1"):
            self.assertIn(dependency,source)
            self.assertTrue((REPO/"src/msplatform"/dependency).is_file())
        for token in (
            "multipole_layout_placeholder.gem",
            "quad_monolithic.pa0",
            "placeholder_manifest.json",
            "physical_model = $false",
            "--nogui --noprompt gem2pa",
        ):
            self.assertIn(token, source)
        for forbidden in ("quad_monolithic.iob", "refine", " fly "):
            self.assertNotIn(forbidden, source.lower())

    def test_registration_is_one_fail_closed_boundary(self) -> None:
        source = REGISTER.read_text(encoding='utf-8')
        adapter = (REPO / 'src/msplatform/adapters/simion/layout_registration.py').read_text(encoding='utf-8')
        for token in ('provider project scratch directory', 'run_managed_stage',
                      'simion_layout_template_registration', 'guarded_file_identity', 'products'):
            self.assertIn(token, source)
        self.assertEqual(adapter.count("session.run_process('inspect_layout'"), 1)
        self.assertFalse((REPO/'src/msplatform/workflows/resources/register_simion_layout_template.ps1').exists())
        for forbidden in ('--programs', "'refine'", "'fly'"):
            self.assertNotIn(forbidden, adapter.lower())

    def test_inspector_checks_instance_transform_axes_and_local_pa(self) -> None:
        source = INSPECTOR.read_text(encoding="utf-8")
        for token in (
            "#simion.wb.instances == 1",
            "local expected_transform = {0, 0, 0, -90, 0, 180, 1}",
            "loaded PA path does not point to the run-local template bundle",
            "PA_X_IN_WB",
            "PA_Y_IN_WB",
            "PA_Z_IN_WB",
            "STATUS=PASS",
        ):
            self.assertIn(token, source)

    def test_runtime_builder_separates_load_and_persistent_paths(self) -> None:
        source = RUNTIME_BUILDER.read_text(encoding="utf-8")
        for token in (
            "instance.pa:load(pa_load_path)",
            "instance.pa.path=pa_path",
            "instance:_debug_update_size()",
            "wb:save(output_iob_path)",
            "write_file(program_output, program",
            "write_file(fly2_output, fly2",
        ):
            self.assertIn(token, source)

    def test_production_runner_has_one_bound_template_and_no_vendor_escape(self) -> None:
        runners = (
            RUNNER,
            REPO / "src/msplatform/applications/resources/rf_interface_simion_stage.ps1",
            REPO / "src/msplatform/applications/resources/rf_mass_filter_simion_stage.ps1",
        )
        support = TEMPLATE_SUPPORT.read_text(encoding="utf-8-sig")
        self.assertFalse((REPO / "src/msplatform/adapters/simion/resources/simion_layout_template_support.ps1").exists())
        for token in (
            "msplatform.applications.simion_layout_materialization",
            "registration_run_manifest.json",
            "quad_monolithic.con",
            "--reference",
            "--store-root",
        ):
            self.assertIn(token, support)
        self.assertNotIn("examples\\quad", support)
        for runner in runners:
            with self.subTest(runner=runner):
                source = runner.read_text(encoding="utf-8-sig")
                self.assertIn(
                    "rf_simion_run_inputs.ps1", source
                )
                self.assertIn("Copy-RegisteredMultipoleSimionLayout", source)
                self.assertIn("LayoutTemplateReferencePath", source)
                self.assertNotIn("LayoutTemplateRegistryPath", source)
                self.assertNotIn("HistoricalWorkspaceRoot", source)
                self.assertNotRegex(source, r"\[string\]\$TemplateIob(?:Path)?\b")
                self.assertNotIn("examples\\quad", source)


if __name__ == "__main__":
    unittest.main()
