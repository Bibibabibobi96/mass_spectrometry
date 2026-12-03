"""Tests for the exact C2-J3 to physical-control bridge."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from msplatform.io.file_identity import file_sha256
from msplatform.contracts.machine_contracts import validate_schema
from msplatform.applications.oa_three_zone_design import (
    compile_c3_control_family, compile_c3_variant_design, write_c3_control_family, write_c3_variant_design,
)
from msplatform.assembly.models.oa_tof.paired_control_derivative import C3_SCALES


ROOT = Path(__file__).resolve().parents[4]
WORKING_POINT = ROOT / "src/msplatform/components/single_reflection_oa_tof/config/experiments/three_zone_working_point.json"
FROZEN_RETIRED_INPUT = Path(__file__).parent / "test_support/three_zone_solver_free_funnel_v1.json"


def _write_base_candidate(directory: Path, campaign_path: Path, family: dict) -> Path:
    """Materialize the same exact zero-point input for mapping and publication."""
    candidate = {
        "schema_version": 2, "role": "oa_tof_three_zone_resolved_design",
        "project_id": "single_reflection_oa_tof_mass_analyzer", "scientific_qualification": "not_granted",
        "derivation_method": "EXPLICIT_WORKING_POINT_V2",
        "working_point": {"path": str(campaign_path), "bytes": campaign_path.stat().st_size, "sha256": file_sha256(campaign_path)},
        "source_identity": {"authority": "explicit_working_point.source", "working_point_sha256": file_sha256(campaign_path), "frozen_source": {"mass_to_charge_th": 100.0, "charge_sign": 1, "center_x_mm": 1.5, "center_velocity_m_per_s": 0.0, "velocity_slope_m_per_s_per_mm": 1.0, "nominal_energy_per_charge_v": 2000.0}},
        "identities": {"topology_id": "three_zone_accelerator_ideal_v1", "geometry_id": "three_zone_focus_origin_planes_v1", "field_id": "three_zone_piecewise_uniform_ideal_field_v1"},
        "claim_limit": "test", **family["variants"][2],
    }
    candidate.pop("scale_h")
    candidate.pop("inner_controls")
    candidate.pop("requires_pa_rebuild")
    candidate_path = directory / "candidate.json"
    candidate_path.write_text(json.dumps(candidate), encoding="utf-8")
    return candidate_path


class C3ThreeZoneDesignTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "c2.json"
        point = json.loads(WORKING_POINT.read_text(encoding="utf-8"))
        self.input_path = Path(self.temp.name) / "c3_input.json"
        author = dict(schema_version=1, role="oa_tof_three_zone_c3_input",
                      **{name: point[name] for name in ("source", "outer", "reflectron_geometry")})
        self.input_path.write_text(json.dumps(author), encoding="utf-8")
        zero = [1701.7426470171715, 9.880402594968652, -1.0391326394747527]
        delta = [0.24444052496, 0.00003669741, -0.00000646281]
        directions = {
            name: {"controls": [base + sign * step for base, step in zip(zero, delta, strict=True)]}
            for name, sign in (("improve", 1.0), ("zero", 0.0), ("worsen", -1.0))
        }
        self.result = {"stage_id": "C2_J3", "conclusion": "PASS_CONTINUE", "metrics": {"claim_target": "j3_local_direction", "rows": [{"architecture": "three_zone", "source_id": "S1", "directions": directions}]}}
        self.path.write_text(json.dumps(self.result), encoding="utf-8")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def author_inputs(self) -> tuple[Path, Path]:
        workspace = Path(self.temp.name)
        parent = workspace / "parent"
        parent.mkdir()
        campaign = parent / "campaign.json"
        campaign.write_bytes(self.input_path.read_bytes())
        family = compile_c3_control_family(
            input_path=campaign, c2_result_path=self.path, source_id="S1")
        candidate = _write_base_candidate(parent, campaign, family)
        return campaign, candidate



    def test_rejects_old_campaign_input(self):
        with self.assertRaises(ValueError):
            compile_c3_control_family(input_path=FROZEN_RETIRED_INPUT, c2_result_path=self.path, source_id="S1")

    def test_compiles_each_physical_point_from_raw_j3_controls(self) -> None:
        family = compile_c3_control_family(input_path=self.input_path, c2_result_path=self.path, source_id="S1")
        self.assertEqual([item["scale_h"] for item in family["variants"]], [-2.0, -1.0, 0.0, 1.0, 2.0])
        self.assertEqual(family["variants"][2]["inner_controls"]["eta"], -1.0391326394747527)
        self.assertTrue(all(item["requires_pa_rebuild"] for item in family["variants"]))
        self.assertEqual(family["author_input"]["sha256"], file_sha256(self.input_path))
        candidate_path = _write_base_candidate(Path(self.temp.name), self.input_path, family)
        checked = compile_c3_control_family(input_path=self.input_path, c2_result_path=self.path, source_id="S1", base_design_path=candidate_path)
        self.assertEqual(checked["base_design"]["sha256"], file_sha256(candidate_path))
        family_path = Path(self.temp.name) / "family.json"
        family_path.write_text(json.dumps(checked), encoding="utf-8")
        variant = compile_c3_variant_design(base_design_path=candidate_path, physical_family_path=family_path, scale_h=1.0)
        self.assertEqual(variant["derivation_method"], "C3_J3_EXACT_LOCAL_DIRECTION_V2")
        self.assertEqual(variant["c3_j3_evidence"]["scale_h"], 1.0)

    def test_rejects_asymmetric_direction(self) -> None:
        self.result["metrics"]["rows"][0]["directions"]["worsen"]["controls"][0] -= 0.1
        self.path.write_text(json.dumps(self.result), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "symmetric"):
            compile_c3_control_family(input_path=self.input_path, c2_result_path=self.path, source_id="S1")


    def test_writes_five_bound_designs_without_owner_run_or_source_mutation(self):
        campaign,base=self.author_inputs()
        root=Path(self.temp.name)
        before={p:p.read_bytes() for p in (campaign,base,self.path)}
        family_path=root/'c3_physical_family.json'
        family=write_c3_control_family(campaign,self.path,'S1',base,family_path)
        self.assertEqual(family['schema_version'],2)
        self.assertEqual(family['role'],'oa_tof_c3_j3_physical_control_family')
        self.assertEqual([v['scale_h'] for v in family['variants']],list(C3_SCALES))
        topologies=[]
        for scale in C3_SCALES:
            output=root/f'three_zone_c3_{int(scale):+d}_resolved_design.json'
            value=write_c3_variant_design(base,family_path,scale,output)
            validate_schema(value,'oa_three_zone_resolved_design.schema.json')
            self.assertEqual(value['c3_j3_evidence']['physical_family']['sha256'],file_sha256(family_path))
            self.assertEqual(value['c3_j3_evidence']['scale_h'],scale)
            topologies.append(json.dumps(value['accelerator_topology'],sort_keys=True))
        self.assertEqual(len(set(topologies)),5)
        self.assertEqual(before,{p:p.read_bytes() for p in before})
        self.assertFalse(any(root.rglob('run_manifest.json')))
        self.assertFalse(any(root.rglob('run_config.json')))
        with self.assertRaises(FileExistsError):write_c3_control_family(campaign,self.path,'S1',base,family_path)
        changed=json.loads(base.read_text(encoding='utf-8'));changed['claim_limit']='changed source bytes'
        base.write_text(json.dumps(changed),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'bound to this'):
            compile_c3_variant_design(base,family_path,1.0)

    def test_public_family_and_variant_cli_outside_checkout_and_old_entries_fail(self):
        campaign,base=self.author_inputs()
        outside=Path(self.temp.name)/'outside';outside.mkdir()
        family=outside/'physical_family.json';output=outside/'resolved_design.json'
        commands=[['oa-three-zone-c3-family','--input',str(campaign),'--c2-j3-result',str(self.path),
            '--source-id','S1','--base-design',str(base),'--output',str(family)],
            ['oa-three-zone-c3-variant','--base-design',str(base),'--physical-family',str(family),
             '--scale-h','1','--output',str(output)]]
        for args in commands:
            completed=subprocess.run([sys.executable,'-m','msplatform.cli',*args],cwd=outside,
                capture_output=True,text=True,encoding='utf-8',timeout=30)
            self.assertEqual(completed.returncode,0,completed.stdout+completed.stderr)
        self.assertEqual(json.loads(output.read_text(encoding='utf-8'))['c3_j3_evidence']['scale_h'],1)
        for module in ('paper1_c3_j3_publish','paper1_c3_j3_mapping'):
            completed=subprocess.run([sys.executable,'-m','msplatform.workflows.oa_tof_design.'+module],cwd=outside,
                capture_output=True,text=True,encoding='utf-8',timeout=30)
            self.assertNotEqual(completed.returncode,0)

    def test_explicit_unbound_family_and_retired_family_refuse_variant_selection(self):
        root=Path(self.temp.name)
        family=compile_c3_control_family(self.input_path,self.path,'S1')
        self.assertIsNone(family['base_design'])
        self.assertEqual(len(family['variants']),5)
        base=_write_base_candidate(root,self.input_path,family)
        path=root/'family.json';path.write_text(json.dumps(family),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'bound to this'):
            compile_c3_variant_design(base,path,0)
        family=compile_c3_control_family(self.input_path,self.path,'S1',base)
        for update in ({'schema_version':1},{'role':'oatof_paper1_c3_j3_physical_control_family'}):
            path.write_text(json.dumps(dict(family,**update)),encoding='utf-8')
            with self.subTest(update=update),self.assertRaisesRegex(ValueError,'family identity'):
                compile_c3_variant_design(base,path,0)
        for variants in (family['variants'][:-1],[family['variants'][0]]*5):
            path.write_text(json.dumps(dict(family,variants=variants)),encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'exact five scales'):
                compile_c3_variant_design(base,path,0)



if __name__ == "__main__":
    unittest.main()
