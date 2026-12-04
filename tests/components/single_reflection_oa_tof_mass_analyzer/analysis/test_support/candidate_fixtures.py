"""Pure current author and registered-template inputs; no aggregate executor."""
from __future__ import annotations
import json
import tempfile
from pathlib import Path
from msplatform.contracts.machine_contracts import load_json, sha256
from msplatform.applications.oa_design import compile_approved_design, write_design_materials

PROJECT_ROOT=Path(__file__).resolve().parents[5]/"src/msplatform/components/single_reflection_oa_tof"
REPO_ROOT=Path(__file__).resolve().parents[5]


class CandidateFixtures:
    def registered_template_run(self, artifact_root: Path, run_id: str = "20260726_120000__build__simion__candidate-layout-template") -> Path:
            run_root = artifact_root / "runs" / run_id
            source = artifact_root.parent / "user_created_layout"
            source.mkdir(parents=True)
            iob = source / "layout.iob"
            con = source / "layout.con"
            iob.write_bytes(b"user-created-iob")
            con.write_bytes(b"user-created-con")
            run_root.mkdir(parents=True)
            config = {
                "schema_version": 1,
                "role": "oa_tof_simion_candidate_layout_template_build",
                "run_id": run_id,
                "project": "single_reflection_oa_tof_mass_analyzer",
                "mode": "candidate_layout_template_build",
                "template_role": "oa_tof_candidate_simion_layout_template",
                "inputs": {"source_iob": str(iob), "source_con": str(con)},
                "input_sha256": {"source_iob": sha256(iob), "source_con": sha256(con)},
            }
            summary = {
                "role": "oa_tof_simion_candidate_layout_template_build_summary",
                "status": "success", "runtime_structure_verified": True,
                "particle_fly_executed": False, "recorded_release_modified": False,
            }
            report = "INSTANCE_COUNT=4\nTEMPLATE_STRUCTURE_ONLY=true\nSTATUS=PASS\n"
            (run_root / "run_config.json").write_text(json.dumps(config), encoding="utf-8")
            (run_root / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
            (run_root / "simion_layout_runtime_report.txt").write_text(report, encoding="utf-8")
            manifest = {
                "status": "success", "run_id": run_id,
                "inputs": {
                    key: {"path": value, "sha256": config["input_sha256"][key]}
                    for key, value in config["inputs"].items()
                },
            }
            (run_root / "run_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            return run_root

    def base_request(self):
            request = load_json(REPO_ROOT / "tests" / "contracts" / "fixtures" / "oa_tof_500da_r30000.example.json")
            request["target"]["mode"] = "design_parameters"
            request["status"] = "approved"
            request["approval"] = {"approved_by": "owner", "approved_on": "2026-07-20"}
            return request

    def compile(self, request, values, write=False):
            with tempfile.TemporaryDirectory() as root:
                root_path = Path(root)
                request_path = root_path / "request.json"
                proposal_path = root_path / "proposal.json"
                request_path.write_text(json.dumps(request), encoding="utf-8")
                proposal = {
                    "schema_version": 2,
                    "role": "oa_tof_approved_design_change",
                    "proposal_id": "test_candidate",
                    "project_id": "single_reflection_oa_tof_mass_analyzer",
                    "request": {"path": str(request_path), "sha256": sha256(request_path)},
                    "values": values,
                }
                proposal_path.write_text(json.dumps(proposal), encoding="utf-8")
                if not write:
                    return compile_approved_design(proposal_path, science_root=REPO_ROOT)
                output = root_path / "candidate"
                paths = write_design_materials(proposal_path, output, science_root=REPO_ROOT)
                return [load_json(path) for path in paths]

    def candidate_run_inputs(self, root_path):
            baseline = root_path / "baseline.json"
            resolved = root_path / "resolved_geometry.json"
            numerics = root_path / "solver_numerics.json"
            diff = root_path / "design_diff.json"
            request = root_path / "design_request.json"
            proposal = root_path / "design_change.json"
            baseline.write_text((PROJECT_ROOT / "config" / "baseline.json").read_text(encoding="utf-8"), encoding="utf-8")
            numerics.write_text((PROJECT_ROOT / "config" / "solver_numerics.json").read_text(encoding="utf-8"), encoding="utf-8")
            resolved_contract = load_json(PROJECT_ROOT / "config" / "resolved_geometry.json")
            resolved_contract["inputs"]["baseline"] = str(baseline.resolve())
            resolved_contract["inputs"]["baseline_sha256"] = sha256(baseline)
            resolved_contract["inputs"]["solver_numerics"] = str(numerics.resolve())
            resolved_contract["inputs"]["solver_numerics_sha256"] = sha256(numerics)
            resolved.write_text(json.dumps(resolved_contract), encoding="utf-8")
            request_contract = self.base_request()
            request_contract["target"]["mode"] = "design_parameters"
            request_contract["operating_points"] = [{"mass": {"value": 524, "unit": "Da"}, "charge_state": 1}]
            request_contract["objectives"] = [
                {"metric": "transmission_fraction", "operator": "maximize", "value": None,
                 "unit": "1", "tolerance": None}
            ]
            request_contract["constraints"] = []
            request_contract["design_variables"] = []
            request.write_text(json.dumps(request_contract), encoding="utf-8")
            proposal_contract = {
                "schema_version": 2,
                "role": "oa_tof_approved_design_change",
                "proposal_id": "test_candidate",
                "project_id": "single_reflection_oa_tof_mass_analyzer",
                "request": {"path": str(request.resolve()), "sha256": sha256(request)},
                "values": [],
            }
            proposal.write_text(json.dumps(proposal_contract), encoding="utf-8")
            diff.write_text(json.dumps({
                "schema_version": 2,
                "role": "oa_tof_design_diff",
                "source_proposal_id": "test_candidate",
                "source_proposal_schema_version": 2,
                "request_id": request_contract["request_id"],
                "changed_variables": [],
                "provenance": {
                    "proposal": {"path": str(proposal.resolve()), "sha256": sha256(proposal)},
                    "request": {"path": str(request.resolve()), "sha256": sha256(request)},
                },
            }), encoding="utf-8")
            return baseline, resolved, diff
