"""Pin the native IP collision wire boundary without running a solver."""
from pathlib import Path
import re
import unittest


_ROOT = Path(__file__).resolve().parents[3] / "src/msplatform"
_LUA = _ROOT / "adapters/simion/resources/ip_runtime.lua"
_STAGE = _ROOT / "applications/resources/ion_processor_native_stage.ps1"


class IpCollisionNativeBoundaryTests(unittest.TestCase):
    def test_native_collision_observations_share_the_registered_attempt(self):
        source = _LUA.read_text(encoding="utf-8-sig")
        routing = source.split("local function sample_directory()", 1)[1].split("\nend", 1)[0]
        self.assertIn("if not batch then return directory end", routing)
        self.assertIn("os.getenv('MSPLATFORM_IP_SAMPLE_WORK')", routing)
        self.assertIn("assert(owned and #owned>0", routing)
        initialize = source.split("function segment.initialize_run()", 1)[1].split("\nend", 1)[0]
        self.assertEqual(initialize.count("sample_directory()"), 1)
        self.assertLess(initialize.index("local observations_directory=sample_directory()"),
                        initialize.index("reset_collision_module(observations_directory)"))
        self.assertIn("io.open(observations_directory..'collision_rng_seeds.csv','w')", initialize)
        self.assertIn("io.open(audit_directory..'hs1_bound_parameters.csv'", source)
        self.assertIn("reset_collision_module(nil)", source)
        for name in ("collision_rng_seeds.csv", "hs1_bound_parameters.csv"):
            self.assertNotIn(f"io.open(directory..'{name}'", source)

    def test_continuation_holds_typed_collision_roles_and_checks_explicit_stopped_attempt(self):
        source = _STAGE.read_text(encoding="utf-8-sig")
        guard = source.split("function Protect-IonProcessorContinuationInputs", 1)[1].split("\n}", 1)[0]
        rule = re.search(r"\$full-match'([^']+)'", guard).group(1)
        for separator in ("/", "\\"):
            def admitted(name):
                return re.search(rule, separator + name.replace("/", separator), re.IGNORECASE) is not None

            for name in ("results/collision_rng_seeds.parquet",
                         "results/native_batch_collision_12345/collision_rng_seeds.parquet",
                         "simion_batch_0001/batch_input.json", "simion/source_states.lua"):
                self.assertTrue(admitted(name), name)
            for name in ("simion/collision_rng_seeds.csv", "simion/hs1_bound_parameters.csv",
                         "simion_batch_0001/collision_rng_seeds.csv", "simion_batch_0001/hs1_bound_parameters.csv",
                         "results/native_batch_collision_1/collision_rng_seeds.parquet",
                         "results/native_batch_collision_0001/other.parquet"):
                self.assertFalse(admitted(name), name)
        self.assertIn("$spec.environment['MSPLATFORM_IP_SAMPLE_WORK']=$attempt", source)
        checkpoint = source.split("$checkpoint={param($record)", 1)[1].split("$prepareRemaining", 1)[0]
        admitted_attempt = "'--checkpoint-attempt',$record.ip_sample_work"
        self.assertIn(admitted_attempt, checkpoint)
        self.assertLess(checkpoint.index("if($record.pressure_terminated-or$record.exit_code-ne0){return}"),
                        checkpoint.index(admitted_attempt))
        self.assertLess(checkpoint.index("[string]::IsNullOrWhiteSpace([string]$record.ip_sample_work)"),
                        checkpoint.index(admitted_attempt))


if __name__ == "__main__":
    unittest.main()
