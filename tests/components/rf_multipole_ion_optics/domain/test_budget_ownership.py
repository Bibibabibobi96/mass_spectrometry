"""Bounded RF declared-budget ownership and receipt safety; no native admission."""
from __future__ import annotations

import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from msplatform.applications import rf_resource_budget as application
from msplatform.inputs import rf_budget as contract
from msplatform.inputs.rf_runtime import resolve_runtime_profile
from msplatform.io.file_identity import file_sha256

REPO=Path(__file__).resolve().parents[4]
PROJECT='rf_multipole_ion_optics'


def budget_fixture(root: Path, *, release=False) -> dict:
    """Authorize only a disposable copy of actual declared values for software tests."""
    root.mkdir(parents=True,exist_ok=True)
    runtime=resolve_runtime_profile(REPO,PROJECT,'octupole_no_acceleration_full_length')
    runtime=json.loads(json.dumps(runtime))
    budget=runtime['engineering_budget']['inline_contract']
    budget['pilot_authorization']['authorized']=True
    budget['pilot_authorization']['scope']['retention_class']='compact'
    bound_source = runtime["particle_source"]
    original = Path(bound_source["path"])
    source = root / original.name
    shutil.copyfile(original, source)
    bound_source["path"] = str(source)
    recorded_authority = None
    if "recorded_source_receipt" in bound_source:
        receipt = bound_source["recorded_source_receipt"]
        original_receipt = Path(receipt["path"])
        recorded_authority = root / original_receipt.name
        shutil.copyfile(original_receipt, recorded_authority)
        receipt["path"] = str(recorded_authority)
    release_path=None
    if release:
        release_path=root/'declared-release.json'
        release_path.write_text('{"role":"inert-declared-release-fixture","native_executed":false}')
        runtime['particle_source']=dict(profile_id='inert-declared-release',particle_count=budget['pilot_authorization']['scope']['particle_count'],
            release_spec=dict(path=str(release_path),bytes=release_path.stat().st_size,sha256=file_sha256(release_path)))
        budget['pilot_authorization']['scope']['particle_source_profile_id']='inert-declared-release'
    authority=root/'budget.json';authority.write_text(json.dumps(budget),encoding='utf-8')
    runtime['engineering_budget']['path']=str(authority)
    runtime['engineering_budget']['sha256']=file_sha256(authority)
    resolved=root/'runtime.json';resolved.write_text(json.dumps(runtime),encoding='utf-8')
    options=dict(repo_root=REPO,budget_path=authority,project_id=PROJECT,solver='simion',
        runtime_profile_id=runtime['runtime_profile_id'],design_profile_id=runtime['design_profile_id'],
        particle_source_path=None if release else source,retention_class='compact',resolved_runtime=runtime)
    arguments=['--repo-root',str(REPO),'--budget',str(authority),'--project-id',PROJECT,'--solver','simion',
        '--runtime-profile-id',runtime['runtime_profile_id'],'--design-profile-id',runtime['design_profile_id'],
        '--retention-class','compact','--resolved-runtime-profile',str(resolved)]
    if not release:arguments+=['--particle-source',str(source)]
    return dict(runtime=runtime,budget=budget,source=source,authority=authority,resolved=resolved,
        release_path=release_path,recorded_authority=recorded_authority,options=options,arguments=arguments)


class BudgetOwnershipTests(unittest.TestCase):
    def test_one_policy_owner_existing_loader_and_old_entry_absence(self):
        from msplatform.inputs import rf_runtime
        self.assertIs(application.validate_resource_limits,contract.validate_resource_limits)
        self.assertIs(application.validate_budget_authorization,contract.validate_budget_authorization)
        self.assertIs(application._load,rf_runtime._load)
        self.assertIs(application._particle_count,rf_runtime._particle_count)
        self.assertEqual(contract.validate_analysis_budget.__module__,'msplatform.inputs.rf_budget')
        self.assertIsNone(importlib.util.find_spec('msplatform.workflows'))

    def test_actual_cli_preserves_receipt_and_source_bytes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);case=budget_fixture(root)
            protected = (case['authority'], case['resolved'], case['source'], case['recorded_authority'])
            before = {p: p.read_bytes() for p in protected if p is not None}
            output=root/'receipt.json'
            result=subprocess.run([sys.executable,'-I','-B','-m','msplatform.applications.rf_resource_budget',
                *case['arguments'],'--output',str(output)],cwd=root,capture_output=True,timeout=30)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(result.stdout.strip(),b'MULTIPOLE_RESOURCE_BUDGET=PASS PROJECT=rf_multipole_ion_optics SOLVER=simion')
            self.assertEqual(json.loads(output.read_text()),application.validate_pilot_budget(**case['options']))
            self.assertEqual({p:p.read_bytes() for p in before},before)

    def test_typed_source_resolves_and_revalidates_exact_budget_authority(self):
        from msplatform.inputs.rf_runtime import _resolve_particle_source
        from msplatform.io.release_state_table import (
            RELEASE_STATE_TABLE_FORMAT, release_state_identity, write_release_state_table,
        )

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            case = budget_fixture(root)
            census = case["budget"]["pilot_authorization"]["scope"]["particle_count"]
            rows = [
                dict(particle_id=i + 1, birth_time_s=0.0, x_mm=i * 0.001, y_mm=0.0, z_mm=0.0,
                     vx_m_s=0.0, vy_m_s=0.0, vz_m_s=1.0, mass_amu=100.0, charge_state=1)
                for i in range(census)
            ]
            path = root / "typed.parquet"
            codec = write_release_state_table(path, rows)
            selected = dict(path=path.name, sha256=codec["sha256"],
                            canonical_table_format=RELEASE_STATE_TABLE_FORMAT,
                            particle_count=census, **release_state_identity(rows))
            recorded_receipt = root / "typed.recorded.receipt.json"
            record = dict(schema_version=1, role="rf_recorded_particle_source", mode="planar",
                          particle_source={**selected, "bytes": codec["bytes"]},
                          recorded_origin=dict(source_path="typed.csv", source_sha256="A" * 64))
            recorded_receipt.write_text(json.dumps(record), encoding="utf-8")
            selected["recorded_source_receipt"] = dict(path=recorded_receipt.name, sha256=file_sha256(recorded_receipt))
            config = root / "config"
            config.mkdir()
            registry = config / "particle_source_profiles.json"
            profile = case["runtime"]["particle_source"]["profile_id"]

            def resolved(entry):
                registry.write_text(json.dumps(dict(schema_version=1, role="multipole_particle_source_profiles",
                                                   project_id=PROJECT, profiles={profile: entry})))
                return _resolve_particle_source(root, root, PROJECT, profile)

            source = resolved(selected)
            self.assertEqual(source["path"], str(path))
            self.assertEqual(source["registry_sha256"], file_sha256(registry))
            for key, value in selected.items():
                if key not in {"path", "recorded_source_receipt"}:
                    self.assertEqual(source[key], value)
            self.assertEqual(source["recorded_source_receipt"], {
                **selected["recorded_source_receipt"], "path": str(recorded_receipt),
            })

            options = {**case["options"], "particle_source_path": path}
            runtime = {**case["runtime"], "particle_source": source}
            case["resolved"].write_text(json.dumps(runtime), encoding="utf-8")
            arguments = [*case["arguments"][:-2], "--particle-source", str(path)]
            hardlink = root / "typed-linked.recorded.receipt.json"
            os.link(recorded_receipt, hardlink)
            for alias in (recorded_receipt, hardlink):
                original_bytes = alias.read_bytes()
                with self.assertRaisesRegex(ValueError, "aliases a declared input"):
                    application.main([*arguments, "--output", str(alias)])
                self.assertEqual(alias.read_bytes(), original_bytes)
            for solver in ("simion", "comsol"):
                with self.subTest(solver=solver):
                    runtime = {**case["runtime"], "particle_source": source}
                    receipt = application.validate_pilot_budget(
                        **{**options, "solver": solver, "resolved_runtime": runtime}
                    )
                    self.assertEqual(receipt["particle_source"], source)
            for key, bad, error in (
                ("canonical_table_format", "csv", "canonical_table_format differs"),
                ("particle_count", census + 1, "particle_count differs"),
                ("canonical_states_sha256", "0" * 64, "canonical_states_sha256 differs"),
                ("ordered_particle_ids_sha256", "0" * 64, "ordered_particle_ids_sha256 differs"),
                ("sha256", "0" * 64, "sha256 differs"),
            ):
                with self.subTest(key=key):
                    with self.assertRaisesRegex(ValueError, error):
                        resolved({**selected, key: bad})
                    runtime = {**case["runtime"], "particle_source": {**source, key: bad}}
                    with self.assertRaisesRegex(ValueError, error):
                        application.validate_pilot_budget(**{**options, "resolved_runtime": runtime})
            with self.assertRaisesRegex(ValueError, "profile keys differ"):
                resolved({key: value for key, value in selected.items() if key != "canonical_table_format"})
            wrong = root / "same-bytes.parquet"
            shutil.copyfile(path, wrong)
            runtime = {**case["runtime"], "particle_source": source}
            with self.assertRaisesRegex(ValueError, "differs from authorized runtime"):
                application.validate_pilot_budget(
                    **{**options, "resolved_runtime": runtime, "particle_source_path": wrong}
                )
            missing = {key: value for key, value in source.items() if key != "recorded_source_receipt"}
            with self.assertRaisesRegex(ValueError, "recorded particle-source receipt profile is invalid"):
                application.validate_pilot_budget(**{**options, "resolved_runtime": {
                    **case["runtime"], "particle_source": missing,
                }})
            old_volume = root / "old-volume.receipt.json"
            old_volume.write_text("{}")
            old_binding = dict(path=old_volume.name, sha256=file_sha256(old_volume))
            with self.assertRaisesRegex(ValueError, "planar.*cannot name a volume-source receipt"):
                resolved({**selected, "volume_snapshot_receipt": old_binding})
            record["mode"] = "volume"
            record["recorded_origin"]["volume_snapshot_receipt"] = old_binding
            recorded_receipt.write_text(json.dumps(record))
            volume_selected = {**selected, "volume_snapshot_receipt": old_binding,
                               "recorded_source_receipt": dict(
                                   path=recorded_receipt.name, sha256=file_sha256(recorded_receipt))}
            volume_source = resolved(volume_selected)
            self.assertEqual(volume_source["volume_snapshot_receipt"],
                             {**old_binding, "path": str(old_volume)})
            with self.assertRaisesRegex(ValueError, "volume-source receipt differs"):
                resolved({**volume_selected, "volume_snapshot_receipt": {**old_binding, "sha256": "B" * 64}})
            rows.reverse()
            changed = write_release_state_table(path, rows)
            record["particle_source"].update(bytes=changed["bytes"], sha256=changed["sha256"])
            recorded_receipt.write_text(json.dumps(record))
            reordered = {**volume_source, "sha256": changed["sha256"],
                         "recorded_source_receipt": dict(
                             path=str(recorded_receipt), sha256=file_sha256(recorded_receipt))}
            with self.assertRaisesRegex(ValueError, "count or canonical state identity differs"):
                application.validate_pilot_budget(**{**options, "resolved_runtime": {
                    **case["runtime"], "particle_source": reordered,
                }})

    def test_authorization_remains_primary_even_with_alias_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            case=budget_fixture(Path(temporary));case['budget']['pilot_authorization']['authorized']=False
            case['authority'].write_text(json.dumps(case['budget']));case['resolved'].write_text(json.dumps(case['runtime']))
            before={p:p.read_bytes() for p in (case['authority'],case['resolved'],case['source'])}
            with self.assertRaisesRegex(ValueError,'not authorized'):
                application.main([*case['arguments'],'--output',str(case['authority'])])
            self.assertEqual({p:p.read_bytes() for p in before},before)

    def test_receipt_refuses_exact_resolved_and_hardlink_input_aliases(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);case=budget_fixture(root);(root/'nested').mkdir()
            before={p:p.read_bytes() for p in (
                case['authority'],case['resolved'],case['source'],case['recorded_authority'],
            ) if p is not None}
            for source in before:
                link=root/('link-'+source.name);os.link(source,link)
                for output in (source,root/'nested'/'..'/source.name,link):
                    with self.subTest(output=output),redirect_stdout(io.StringIO()) as stdout:
                        with self.assertRaisesRegex(ValueError,'aliases a declared input'):
                            application.main([*case['arguments'],'--output',str(output)])
                        self.assertEqual(stdout.getvalue(),'')
                self.assertEqual(link.read_bytes(),before[source])
            self.assertEqual({p:p.read_bytes() for p in before},before)

    def test_release_declaration_is_not_sampled_or_overwritten(self):
        with tempfile.TemporaryDirectory() as temporary:
            case=budget_fixture(Path(temporary),release=True);source=case['release_path'];before=source.read_bytes()
            with patch.object(application,'_particle_count',side_effect=AssertionError('release was rescanned')):
                with self.assertRaisesRegex(ValueError,'aliases a declared input'):
                    application.main([*case['arguments'],'--output',str(source)])
            self.assertEqual(source.read_bytes(),before)
