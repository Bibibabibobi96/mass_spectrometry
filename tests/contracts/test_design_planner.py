"""The retired Plan author has no port; direct requirement selection is pure."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from msplatform.inputs.design_request import validate_request
from tools.repository.repository_root import REPO_ROOT


class DesignPlannerRetirementTests(unittest.TestCase):
    def test_existing_requirement_validator_selects_capability_without_plan_or_context(self):
        request=json.loads((Path(__file__).with_name("fixtures")/"oa_tof_500da_r30000.example.json").read_bytes())
        request["target"]["mode"]="current_design"
        owner_path=REPO_ROOT/"src/msplatform/components/single_reflection_oa_tof/config/project.json"
        descriptors=(json.loads(owner_path.read_bytes()),)
        before=copy.deepcopy((request,descriptors))
        with patch.object(Path,"write_text",side_effect=AssertionError("no generated Plan/context")), \
             patch("subprocess.Popen",side_effect=AssertionError("no launch")):
            result=validate_request(request,descriptors)
        self.assertEqual(result["status"],"READY")
        self.assertEqual(result["selected_project_id"],"single_reflection_oa_tof_mass_analyzer")
        self.assertEqual(result["selected_capability_id"],"single_reflection_mass_analysis")
        self.assertEqual((request,descriptors),before)
        self.assertNotIn("run_id",result)
        self.assertNotIn("safe_to_execute",result)

    def test_retired_plan_author_and_preview_modules_are_absent_outside_checkout(self):
        modules=("tools.repository.plan_design_request","tools.repository.compile_execution_plan")
        environment=dict(os.environ,PYTHONPATH=os.pathsep.join((str(REPO_ROOT/"src"),str(REPO_ROOT))))
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);request=root/"request.json"
            request.write_text('{"role":"solver_neutral_design_plan","schema_version":2}')
            original=request.read_bytes()
            for module in modules:
                self.assertFalse((REPO_ROOT/(module.replace(".","/")+".py")).exists())
                result=subprocess.run([sys.executable,"-B","-m",module,str(request),
                    "--run-id","20260720_120000__analysis__repo__design-request","--output-dir",str(root/"forbidden")],
                    cwd=root,env=environment,capture_output=True,text=True,encoding="utf-8",timeout=15)
                self.assertNotEqual(result.returncode,0)
                self.assertIn("No module named "+module,result.stderr)
                self.assertFalse((root/"forbidden").exists())
            self.assertEqual(request.read_bytes(),original)
            self.assertEqual([x.name for x in root.iterdir()],["request.json"])
