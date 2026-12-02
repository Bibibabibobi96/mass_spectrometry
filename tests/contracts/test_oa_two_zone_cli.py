"""Check independent OA CLI requests and the published evidence exit status."""
from __future__ import annotations

from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.cli import main
from msplatform.compute.oa_saved_model_cad import SavedOaModelCadRequest
from msplatform.compute.oa_two_zone_comsol import OaTwoZoneComsolRequest
from msplatform.compute.oa_two_zone_simion import OaTwoZoneSimionEvaluationRequest
from msplatform.io.manifest_records import verify_record


class TwoZoneCliTests(unittest.TestCase):
    def test_commands_submit_independent_typed_requests_with_the_same_source(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            names = ("resolved-contract", "analysis-contract", "baseline", "source-ion", "source-validation",
                     "template-iob", "template-con", "template-registration", "saved-model-reference")
            paths = {}
            for name in names:
                path = root / name
                path.write_text(json.dumps({"fixture": name}), encoding="utf-8")
                paths[name] = path
            manifest = {"product_id": "saved_model", "manifest": {"example": "published record"}}
            paths["saved-model-reference"].write_text(json.dumps(manifest), encoding="utf-8")
            options = ["--execution-environment", str(root / "deployment.json"), "--environment-profile", "test",
                       "--workspace", str(root), "--artifact-root", str(root / "store")]
            seed = ["--particle-seed", "20260729"]
            first = ("solve-comsol", names[:2] + names[3:5], seed, "failed")
            second = ("evaluate-simion", (names[0],) + names[2:8], seed, "success")
            third = ("export-cad", (names[8],), [], "success")
            context = object()
            with patch("msplatform.execution.context.load_environment", return_value=context) as deployment, \
                 patch("msplatform.compute.api.calculate") as calculate:
                for action, inputs, extra, status in (first, second, third):
                    with self.subTest(action=action):
                        args = ["oa-two-zone", action, *options, *extra]
                        for name in inputs:
                            args.extend(["--" + name, str(paths[name])])
                        calculate.return_value = SimpleNamespace(reference=manifest, producer={"status": status})
                        with redirect_stdout(StringIO()) as output:
                            self.assertEqual(main(args), int(status == "failed"))
                        self.assertEqual(json.loads(output.getvalue()), manifest)
                        self.assertIs(calculate.call_args.kwargs["context"], context)
                        self.assertEqual(calculate.call_args.kwargs["artifact_store"].root, root / "store")
                        self.assertEqual(deployment.call_args.kwargs, {"workspace": root, "profile": "test"})
                requests = [call.args[0] for call in calculate.call_args_list]
            comsol, simion, cad = requests
            self.assertIs(type(comsol), OaTwoZoneComsolRequest)
            self.assertIs(type(simion), OaTwoZoneSimionEvaluationRequest)
            self.assertIs(type(cad), SavedOaModelCadRequest)
            self.assertEqual(comsol.particle_source_record, simion.source_ion)
            self.assertEqual(comsol.particle_source_validation_record, simion.source_validation)
            self.assertEqual(comsol.particle_source_seed, simion.particle_seed)
            verify_record("CLI-frozen source", dict(simion.source_ion))
            self.assertEqual(comsol.resolved_contract, {"fixture": "resolved-contract"})
            self.assertEqual(cad.saved_model, manifest)
