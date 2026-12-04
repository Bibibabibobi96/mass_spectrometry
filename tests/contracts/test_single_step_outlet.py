"""Enforce the single current geometry-to-STEP outlet."""
from contextlib import redirect_stderr
import importlib.util
import io
import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from msplatform.cli import main
from msplatform.results import mr_cad_delivery


class SingleStepOutletTests(TestCase):
    def test_old_oa_and_mr_commands_reject_at_parse_without_submitting(self):
        for args in (("oa-two-zone", "export-cad"), ("mr-cad-delivery",)):
            with self.subTest(args=args), redirect_stderr(io.StringIO()) as error,                     patch("msplatform.compute.api.calculate") as submit:
                with self.assertRaises(SystemExit) as exit_status:
                    main(list(args))
                self.assertEqual(exit_status.exception.code, 2)
                self.assertIn("invalid choice", error.getvalue())
                submit.assert_not_called()

    def test_commercial_writers_are_not_packaged_and_history_is_read_only(self):
        for module in (
            "msplatform.compute.oa_saved_model_cad",
            "msplatform.applications.oa_saved_model_cad",
            "msplatform.adapters.solidworks.saved_comsol_model",
            "msplatform.adapters.solidworks.import_step_to_solidworks",
            "msplatform.applications.mr_cad_delivery",
            "msplatform.applications.mr_cad_worker",
            "msplatform.adapters.solidworks.mr_delivery",
            "msplatform.adapters.solidworks.resolved_geometry",
        ):
            with self.subTest(module=module):
                self.assertIsNone(importlib.util.find_spec(module))
        self.assertTrue(callable(mr_cad_delivery.read_legacy_step_delivery))
        self.assertFalse(hasattr(mr_cad_delivery, "publish_validated_step_delivery"))
        self.assertFalse(hasattr(mr_cad_delivery, "publish_validated_delivery"))


    def test_scientific_admission_does_not_require_engineering_cad(self):
        root = Path(__file__).resolve().parents[2]
        for relative in (
            'tools/repository/verify_toolchain.ps1',
            'src/msplatform/workflows/resources/verify_geometry_contract.ps1',
        ):
            with self.subTest(relative=relative):
                text = (root / relative).read_text(encoding='utf-8').lower()
                self.assertNotIn('solidworks', text)
                self.assertNotIn('.step', text)
        for project in ('multi_reflection_tof', 'single_reflection_oa_tof'):
            path = root / 'src/msplatform/components' / project / 'config/project.json'
            tools = json.loads(path.read_text(encoding='utf-8'))['toolchains']
            self.assertNotIn('solidworks', tools)
