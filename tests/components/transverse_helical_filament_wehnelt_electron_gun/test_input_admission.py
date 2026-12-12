"""Explicit Wehnelt science inputs retain the canonical model resolver."""
from pathlib import Path

from msplatform.io import strict_json
import tempfile
import unittest
from unittest.mock import patch

from msplatform.compute.wehnelt_model import WehneltBuildRequest, calculate_wehnelt_model
from msplatform.components.transverse_helical_filament_wehnelt_electron_gun.build_request import resolve_wehnelt_build_request
from msplatform.components.transverse_helical_filament_wehnelt_electron_gun.resolve_contract import ContractError

REPO = Path(__file__).resolve().parents[3]
PROJECT = REPO / "src/msplatform/components/transverse_helical_filament_wehnelt_electron_gun"


def author_inputs():
    return tuple(strict_json.load_json_object(PROJECT / "config" / name, error_type=ContractError) for name in ("baseline.json", "numerical_modes.json"))


class BuildInputAdmissionTests(unittest.TestCase):
    def test_explicit_inputs_use_canonical_resolution(self):
        baseline, modes = author_inputs()
        resolved = resolve_wehnelt_build_request(baseline, modes, mode_id="build_only_smoke", evidence_particle_count=3)
        self.assertEqual(resolved["selected_mode_id"], "build_only_smoke")
        self.assertEqual(resolved["evidence"]["requested_particle_count"], 3)
        self.assertEqual(resolved["numerical"]["execution_mode"], "build_only")

    def test_explicit_inputs_reject_invalid_count_and_mode(self):
        baseline, modes = author_inputs()
        for count in (0, -1, True):
            with self.subTest(count=count), self.assertRaises(ValueError):
                resolve_wehnelt_build_request(baseline, modes, mode_id="build_only_smoke", evidence_particle_count=count)
        with self.assertRaises(ValueError):
            resolve_wehnelt_build_request(baseline, modes, mode_id="functional_reference", evidence_particle_count=3)

    def test_explicit_json_refuses_invalid_or_ambiguous_values(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)/"baseline.json"
            for text in ('[]', '{"x":1,"x":2}', '{"x":NaN}'):
                path.write_text(text, encoding="utf8")
                with self.subTest(text=text), self.assertRaises(ValueError):
                    strict_json.load_json_object(path, error_type=ContractError)

    def test_compute_forwards_actual_documents_and_count(self):
        baseline, modes = author_inputs()
        request = WehneltBuildRequest(baseline, modes, "build_only_smoke", 3)
        context, store, product = object(), object(), object()
        with patch("msplatform.applications.electron_source_models.build_wehnelt_model", return_value=product) as build:
            self.assertIs(calculate_wehnelt_model(request, context=context, artifact_store=store), product)
        build.assert_called_once_with(baseline, modes, mode_id="build_only_smoke", evidence_particle_count=3,
                                      context=context, artifact_store=store)


if __name__ == "__main__":
    unittest.main()
