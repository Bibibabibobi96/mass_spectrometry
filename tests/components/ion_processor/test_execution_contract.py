"""Keep public planning scope bound to the existing functional inputs and runner."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools.repository.build_project_registry import validate_descriptor


PROJECT = Path(__file__).resolve().parents[3] / "src/msplatform/components/ion_processor"


def read(relative: str) -> dict:
    return json.loads((PROJECT / relative).read_text(encoding="utf-8-sig"))


class ExecutionContractTests(unittest.TestCase):
    def test_registered_mode_matches_actual_source_and_retains_prototype_scope(self) -> None:
        descriptor = read("config/project.json")
        validate_descriptor(descriptor, PROJECT / "config/project.json", PROJECT.parents[3])
        self.assertNotIn("lifecycle_status", descriptor)
        profile, = read(descriptor["contracts"]["execution"])["profiles"]
        mode = read(f"config/modes/{profile['mode']}.json")
        source = read(mode["inputs"]["source"])
        self.assertEqual(profile["action"], "run")
        self.assertNotIn("qualification_support", profile)
        self.assertEqual(profile["supported_operating_points"], [{
            "mass": {"value": source["species"]["mass_amu"], "unit": "Da"},
            "charge_state": source["species"]["charge_state"],
        }])
        self.assertEqual(mode["source_profile"], "functional")
        self.assertEqual(profile["supported_design_variables"], [])
        self.assertEqual(profile["required_bindings"],
                         ["workspace", "execution_environment", "environment_profile", "artifact_root"])
        step = profile["steps"][0]
        self.assertEqual(step["shell"], "python")
        self.assertEqual(step["entrypoint"], "src/msplatform/cli.py")
        self.assertEqual(step["arguments"][0], "ion-processor-native")
        budgets = read(mode["runtime_profiles"])
        self.assertEqual(budgets["role"], "ion_processor_runtime_profiles")
        budget, = [row for row in budgets["profiles"] if row["profile_id"] == mode["runtime_profile_id"]]
        self.assertEqual(budget["retention_class"], "solver_review")
        for key in ("baseline", "numerics", "source", "acceptance", "native_operating_point"):
            self.assertTrue((PROJECT / mode["inputs"][key]).is_file())

    def test_typed_native_and_shared_recovery_use_one_public_cli(self) -> None:
        from msplatform import cli
        from msplatform.compute.ion_processor import IonProcessorNativeRequest, IonProcessorWholeUnitReplayRequest
        from msplatform.io.manifest_records import file_record
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source=root/"run_manifest.json";source.write_text("{}",encoding="utf-8")
            common=["--run-id","run-1","--execution-environment",str(root/"environment.json"),
                "--environment-profile","fixture","--workspace",str(root),"--artifact-root",str(root/"store")]
            for command,extra,kind in (("ion-processor-native",["--source-profile","functional"],IonProcessorNativeRequest),
                    ("ion-processor-replay",["--source-manifest",str(source)],IonProcessorWholeUnitReplayRequest)):
                with patch("msplatform.execution.context.load_environment",return_value="context"),\
                        patch("msplatform.compute.api.calculate",return_value={"status":"success"}) as calculate:
                    self.assertEqual(cli.main([command,*extra,*common]),0)
                self.assertIsInstance(calculate.call_args.args[0],kind)
                self.assertEqual(calculate.call_args.kwargs["run_id"],"run-1")
                self.assertEqual(calculate.call_args.kwargs["context"],"context")
                self.assertEqual(calculate.call_args.kwargs["artifact_store"].root,root/"store")
                if kind is IonProcessorWholeUnitReplayRequest:
                    self.assertEqual(calculate.call_args.args[0].source_manifest,file_record(source,"required_evidence"))
            for option,identity,expected_context in (("--store-run-id","store-1",None),("--stage-asset-id","asset-1","context")):
                flags=["recover-store-stage","--artifact-root",str(root/"store"),"--project","ion_processor",
                       "--mode","native_electrode_functional",option,identity]
                if expected_context:flags.extend(["--host-context",str(root/"host.json")])
                with patch("msplatform.execution.context.execution_context_from_record",return_value="context"),\
                        patch("msplatform.execution.owner.recover_store_stage",return_value={"recovered":False,"stage":None,"run":None}) as recover:
                    self.assertEqual(cli.main(flags),0)
                self.assertEqual(recover.call_args.args[0],expected_context)
                self.assertEqual(recover.call_args.kwargs["project"],"ion_processor")
                self.assertEqual(recover.call_args.kwargs["modes"],{"native_electrode_functional"})
            from contextlib import redirect_stderr
            from io import StringIO
            for flags in (["ion-processor-native-functional","run"],
                          ["ion-processor-native","--continuation-predecessor-manifest","retired.json",*common]):
                with redirect_stderr(StringIO()),self.assertRaises(SystemExit) as caught:
                    cli.main(flags)
                self.assertEqual(caught.exception.code,2)
            failure=RuntimeError("inert native failure");failure.add_note("Store run_id: store-1")
            errors=StringIO()
            with patch("msplatform.execution.context.load_environment",return_value="context"),\
                    patch("msplatform.compute.api.calculate",side_effect=failure),redirect_stderr(errors),self.assertRaises(SystemExit):
                cli.main(["ion-processor-native",*common])
            self.assertIn("store-1",errors.getvalue())

    def test_gui_prepare_and_finalize_dispatch_with_explicit_context_and_store(self) -> None:
        from msplatform import cli
        from msplatform.inputs.ip_gui_replay import IonProcessorGuiFinalizeRequest, IonProcessorGuiPrepareRequest

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            run = root / "existing-run"
            run.mkdir()
            common = ["--run-id", "gui-1", "--host-context", str(root / "host.json"),
                      "--artifact-root", str(root / "store")]
            for command, path_flag, expected, endpoint, flags in (
                ("ip-gui-replay-prepare", "--baseline-run", IonProcessorGuiPrepareRequest, "prepare_gui_replay",
                 ["--repeat-fly-count", "2"]),
                ("ip-gui-replay-finalize", "--replay-run", IonProcessorGuiFinalizeRequest, "finalize_gui_replay",
                 ["--manual-gui-confirmed"]),
            ):
                with self.subTest(command=command), \
                        patch("msplatform.execution.context.execution_context_from_record", return_value="context"), \
                        patch(f"msplatform.applications.ip_gui_replay.{endpoint}", return_value={"status": "success"}) as submit:
                    self.assertEqual(cli.main([command, path_flag, str(run), *flags, *common]), 0)
                    submit.assert_called_once()
                    self.assertIsInstance(submit.call_args.args[0], expected)
                    self.assertEqual(submit.call_args.kwargs["run_id"], "gui-1")
                    self.assertEqual(submit.call_args.kwargs["context"], "context")
                    self.assertEqual(submit.call_args.kwargs["artifact_store"].root, root / "store")



if __name__ == "__main__":
    unittest.main()
