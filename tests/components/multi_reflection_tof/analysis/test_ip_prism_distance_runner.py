"""Exercise assembly-only replay and retired-production refusal without SIMION."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[4]
RUNNER = REPO / "src/msplatform/workflows/resources/ip_prism_distance_study_action.ps1"
DRIVER = REPO / "src/msplatform/adapters/simion/resources/run_ip_prism_local_case.lua"
LUA = shutil.which("lua") or shutil.which("lua5.1") or "C:/Program Files/SIMION-2020/lua.exe"


@unittest.skipUnless(Path(LUA).is_file(), "Plain Lua interpreter required; never launches SIMION")
class NativeStageBehaviorTests(unittest.TestCase):
    """Run the actual Lua case driver against inert vendor-interface stubs."""

    def invoke(self, stage: str, count: int = 1) -> str:
        with tempfile.TemporaryDirectory(prefix="ip_native_stage_") as directory:
            root = Path(directory)
            driver = root / "run_case.lua"
            shutil.copyfile(DRIVER, driver)
            (root/"local.lua").write_text("-- complete program fixture\n", encoding="utf-8")
            (root/"local.fly2").write_text("particles { standard_beam {n=1} }\n", encoding="utf-8")
            (root / "case_config.lua").write_text(
                'return {case_id="test",box_mm={0,-2,-2,2,2,2},pitch_mm={.1,.2,.1},field_path="seed.pa",'
                'convergence_v=1e-5,workbench_seed_path="seed",source={},exit_z_mm=0,'
                'observation_planes={{name="p1_exit",z_mm=-.1}},probe_step_mm=.1,'
                'nominal_y_mm=0,trajectory_quality=8}\n', encoding="utf-8")
            native=root/"native"
            (native/"case_01").mkdir(parents=True)
            from msplatform.adapters.simion.ip_prism_replay import render_assembly_wrapper
            (root/"replay_wrapper.lua").write_text(render_assembly_wrapper([{"script": str(driver), "wire_slot": "case_01"}]), encoding="utf-8")
            harness = root / "harness.lua"
            harness.write_text(r'''
local driver,stage=arg[1],arg[2]
local calls={gem=0,refine=0,save=0,fly=0,wbload=0,wbsave=0}
local wb
local pa={path='seed.pa'}
function pa:load(path) self.path=path end
function pa:refine(_) calls.refine=calls.refine+1 end
function pa:save(_) calls.save=calls.save+1 end
function pa:close()
 assert(#wb.instances==0 or wb.instances[1].pa~=self,'PA cannot be unloaded when used by workbench')
end
function pa:electrode(...) return false end
function pa:potential_vc(...) return 0 end
function pa:field_vc(...) return 0,0,0 end
local instance={pa=pa}
function instance:_debug_update_size() end
function instance:pa_to_wb_coords(x,y,z) return self.x+x*.1,self.y+y*.2,self.z+z*.1 end
wb={instances={instance}}
function wb:load(_) calls.wbload=calls.wbload+1;self.instances={instance} end
function wb:load_particles(_) end
function wb:save(path)
 assert(#self.instances==1,'cannot save the cleared post-Fly Workbench')
 calls.wbsave=calls.wbsave+1
 for _,extension in ipairs({'.lua','.fly2'}) do
  local f=assert(io.open(path:gsub('%.iob$',extension),'wb'));f:write('-- truncated GUI stub');f:close()
 end
end
simion={pas={pa},wb=wb}
function simion.pas:close() self[1]=nil;wb.instances={} end
function simion.pas:open(path) pa.path=path return pa end
function simion.command(command)
 if command:match('^gem2pa ') then calls.gem=calls.gem+1
 elseif command:match('^fly ') then calls.fly=calls.fly+1;wb.instances={};wb.path=nil
 else error('unexpected command: '..command) end
end
for index=1,tonumber(arg[3]) do
 if stage=='assemble' then assert(loadfile(driver:gsub('run_case.lua$','replay_wrapper.lua')))()
 else assert(loadfile(driver))(stage) end
end
print(string.format('COUNTS=%d,%d,%d,%d,%d,%d',calls.gem,calls.refine,calls.save,calls.fly,calls.wbload,calls.wbsave))
''', encoding="utf-8")
            result = subprocess.run([LUA, str(harness), str(driver), stage, str(count)], cwd=root,
                                    capture_output=True, text=True, check=False, timeout=30,
                                    env=dict(os.environ, MSPLATFORM_IP_PRISM_REPLAY_NATIVE_WORK=str(native)))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual((root/"local.lua").read_text(), "-- complete program fixture\n")
            self.assertEqual((root/"local.fly2").read_text(), "particles { standard_beam {n=1} }\n")
            self.assertEqual(list(root.glob("*.csv")), [])
            self.assertEqual((native/"case_01/source_occupancy.csv").read_text(), "particle_id,electrode\n")
            self.assertEqual((native/"case_01/axis_field.csv").read_text().splitlines()[0],
                             "z_mm,potential_v,ex_v_per_mm,ey_v_per_mm,ez_v_per_mm,electrode")
            return result.stdout.strip().splitlines()[-1]

    def test_assemble_neither_builds_nor_flies_and_preserves_companions(self) -> None:
        self.assertEqual(self.invoke("assemble"), "COUNTS=0,0,0,0,2,1")

    def test_former_build_fly_and_combined_stages_are_rejected(self) -> None:
        for stage in ("build", "fly", "combined"):
            with self.subTest(stage=stage), self.assertRaisesRegex(AssertionError, "only recorded replay assembly"):
                self.invoke(stage)

class RetiredPowerShellProductionTests(unittest.TestCase):
    def test_old_standalone_runner_is_not_shipped(self) -> None:
        self.assertFalse(RUNNER.exists())

    def test_old_python_prepare_refuses_before_run_creation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            contract = root / "replay.json"
            contract.write_text(json.dumps({"role": "ip_prism_local_replay_package"}), encoding="utf-8")
            run = root / "new-run"
            result = subprocess.run([sys.executable, "-B", "-m",
                "msplatform.workflows.mr_design.ip_prism_distance_study", "prepare",
                "--run", str(run), "--contract", str(contract)], cwd=root,
                capture_output=True, text=True, timeout=30, check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("No module named", result.stderr)
            self.assertFalse(run.exists())


class HostContextClosureTests(unittest.TestCase):
    def _context(self, workspace: Path, host_override: Path | None = None):
        from unittest.mock import patch
        from msplatform.execution.context import default_host_state_path
        environment = {}
        if host_override is not None:
            environment["MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH"] = str(host_override)
        with patch.dict(os.environ, environment, clear=False):
            if host_override is None:
                os.environ.pop("MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH", None)
            return type("HostContext", (), {"host_state_path": default_host_state_path(workspace)})()

    def test_default_host_state_depends_on_workspace_without_creating_it(self) -> None:
        with tempfile.TemporaryDirectory(prefix="ip_prism_host_context_") as directory:
            workspace = Path(directory) / "workspace"
            first = self._context(workspace)
            second = self._context(workspace)
            expected = workspace / "artifacts/platform/host_resources.sqlite3"
            self.assertEqual(first.host_state_path, expected)
            self.assertEqual(second.host_state_path, expected)
            self.assertFalse(expected.exists())

    def test_explicit_host_state_environment_overrides_the_workspace_default(self) -> None:
        with tempfile.TemporaryDirectory(prefix="ip_prism_host_context_") as directory:
            root = Path(directory)
            override = root / "explicit-host.sqlite3"
            context = self._context(root / "workspace", override)
            self.assertEqual(context.host_state_path, override)
            self.assertFalse(override.exists())


if __name__ == "__main__":
    unittest.main()
