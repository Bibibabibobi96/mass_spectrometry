"""Radial application owns accelerator source admission, not execution freezing."""
from contextlib import contextmanager
import json
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from msplatform.applications import oa_radial as radial
from msplatform.execution.oa_source_closure import verify_oa_source_closure
from msplatform.io.manifest_records import file_record

DEPENDENCY='src/msplatform/components/single_reflection_oa_tof/config/accelerator_dependency.json'
PROVIDER='src/msplatform/components/orthogonal_accelerator/component_contract.json'

class OaRadialSourceAdmissionTests(unittest.TestCase):
    def session(self, root):
        run=root/'runs'/'run'; (run/'inputs').mkdir(parents=True)
        config=run/'run_config.json';config.write_text('{"inputs":{}}',encoding='utf8')
        inputs={}
        return SimpleNamespace(artifact_run_dir=run,context=SimpleNamespace(python_executable=Path(sys.executable)),
            run_config=config,add_input=lambda name,value:inputs.__setitem__(name,value),inputs=inputs)

    def test_real_radial_freeze_binds_admitted_sources_and_detects_tamper(self):
        with tempfile.TemporaryDirectory() as temp:
            session=self.session(Path(temp))
            closure,records=radial._freeze_current_radial_code(session)
            self.assertTrue(records);verify_oa_source_closure(closure)
            root=Path(closure['code_root'])
            for source_id in (DEPENDENCY,PROVIDER):
                row=next(row for row in closure['sources'] if row['source_id']==source_id)
                self.assertEqual(file_record(root/source_id)['sha256'],row['source_sha256'])
            self.assertFalse(any('workflows/oa_candidate/' in row['source_id'] for row in closure['sources']))
            (root/DEPENDENCY).write_bytes((root/DEPENDENCY).read_bytes()+b' ')
            with self.assertRaises((ValueError,AssertionError)):verify_oa_source_closure(closure)

    def test_recorded_mode_caller_freezes_the_same_admitted_contract(self):
        @contextmanager
        def source(*args,**kwargs): yield {}
        with tempfile.TemporaryDirectory() as temp:
            session=self.session(Path(temp))
            class StopAfterFreeze(Exception): pass
            with patch.object(radial,'guard_radial_primary_runtime',side_effect=source), \
                 patch.object(radial,'_write_json',side_effect=StopAfterFreeze):
                with self.assertRaises(StopAfterFreeze):
                    radial._recorded_mode_action(session,source_manifest={},mode='ideal_all',artifact_store=object())
            frozen=session.artifact_run_dir/'inputs/code'
            package=Path(radial.__file__).resolve().parents[1]
            for source_id in (DEPENDENCY,PROVIDER):
                actual=frozen/source_id
                live=package/source_id.removeprefix('src/msplatform/')
                self.assertEqual(file_record(actual)['sha256'],file_record(live)['sha256'])

    def test_both_real_callers_reject_wrong_dependency_before_freezing(self):
        # Keep the original view callable before patching its application reference.
        original_view=radial.package_repository_view
        @contextmanager
        def admitted_runtime(*args,**kwargs):yield {}
        for caller in ('reanalysis','recorded'):
            for corruption in ('variant','provider'):
                with self.subTest(caller=caller,corruption=corruption),tempfile.TemporaryDirectory() as temp:
                    @contextmanager
                    def bad_view(source_ids):
                        with original_view(source_ids) as root:
                            path=root/(DEPENDENCY if corruption=='variant' else PROVIDER)
                            data=json.loads(path.read_text())
                            if corruption=='variant':data['structural_variants']=['three_zone']
                            else:data['project_id']='other_project'
                            path.write_text(json.dumps(data))
                            yield root
                    session=self.session(Path(temp))
                    with patch.object(radial,'package_repository_view',side_effect=bad_view), \
                         patch.object(radial,'freeze_oa_source_closure') as freeze, \
                         patch.object(radial,'guard_radial_primary_runtime',side_effect=admitted_runtime):
                        with self.assertRaises(ValueError):
                            if caller=='reanalysis':radial._freeze_current_radial_code(session)
                            else:radial._recorded_mode_action(session,source_manifest={},mode='ideal_all',artifact_store=object())
                        freeze.assert_not_called()
                    self.assertFalse((session.artifact_run_dir/'inputs/code').exists())

    def test_mismatched_frozen_binding_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            session=self.session(Path(temp))
            def forged(*args,science_root,**kwargs):
                records=[dict(source_id=name,bytes=file_record(science_root/name)['bytes'],source_sha256='0'*64) for name in (DEPENDENCY,PROVIDER)]
                return {'sources':records}
            with patch.object(radial,'freeze_oa_source_closure',side_effect=forged):
                with self.assertRaisesRegex(ValueError,'frozen accelerator source differs'):
                    radial._freeze_radial_source_closure(session)
