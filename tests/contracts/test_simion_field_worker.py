"""Shared inert Store worker transport and Store-only member contract tests."""
from msplatform.applications.assembly_fields import admit_split_field_facts
import json
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from msplatform.adapters.simion import field_worker
from msplatform.adapters.simion.field_worker import run_member
from msplatform.adapters.simion.resources import native_resource_path
from msplatform.io.file_identity import file_sha256
from msplatform.io.manifest_records import file_record


INERT_WORKER = r'''
"""TEST ONLY: replace native command transport with inert Python file producers."""
import json,sys
from pathlib import Path
from msplatform.adapters.simion import field_worker as worker
original=worker._native_operation
def inert(context,op,**kwargs):
    # Preserve canonical plan/identity/audit and only replace native transport.
    # These are inert protocol fixtures, never numerical/native evidence.
    audit=op['operation_id'].startswith('audit_')
    text=json.dumps({'status':'pass','fixture':'INERT_NOT_SCIENTIFIC_EVIDENCE'}) if audit else 'INERT_NOT_PA'
    code="from pathlib import Path;outputs="+repr(op['outputs'])+";text="+repr(text)+"\nfor p in outputs: Path(p).parent.mkdir(parents=True,exist_ok=True);Path(p).write_text(text,encoding='utf-8')\nprint("+repr(op['success_marker'])+")"
    return original(context,dict(op,arguments=['-c',code]),**kwargs)
worker._native_operation=inert
worker.main()
'''


class StoreOnlyWorkerContractTests(unittest.TestCase):
    def test_run_member_rejects_missing_store_before_creating_request_or_receipt(self):
        session = SimpleNamespace(expected_operation_ids=['member'])
        with patch('msplatform.execution.owner.current_managed_native_store', return_value=None):
            with self.assertRaisesRegex(ValueError, 'managed native Store scope'):
                run_member(session, operation_id='member', parameters={}, limits={})

    def test_store_scope_rejects_legacy_producer_parameters(self):
        session = SimpleNamespace(expected_operation_ids=['member'])
        with patch('msplatform.execution.owner.current_managed_native_store', return_value=object()):
            with self.assertRaisesRegex(ValueError, 'legacy producer parameters'):
                run_member(session, operation_id='member', parameters={
                    'cache_root': 'legacy-cache', 'producer_run_config': 'legacy-run-config.json'}, limits={})

    def test_main_rejects_legacy_or_unknown_transport_without_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            requests = [
                dict(schema_version=1, context={}, parameters=dict(cache_root='legacy-cache')),
                dict(schema_version=1, transport='legacy_member_v1', context={}, parameters={},
                     immutable_records=[]),
            ]
            for index, value in enumerate(requests):
                with self.subTest(index=index):
                    request = root/f'request-{index}.json'
                    request.write_text(json.dumps(value), encoding='utf-8')
                    with patch.object(sys, 'argv', ['field_worker', str(request)]):
                        with self.assertRaisesRegex(ValueError, 'store_member_v1'):
                            field_worker.main()
                    self.assertEqual({path.name for path in root.iterdir()},
                                     {f'request-{index}.json'} if index == 0 else
                                     {'request-0.json', 'request-1.json'})


class NativeMemberPlanTests(unittest.TestCase):
    def _plan(self, root):
        from tests.contracts.test_simion_field_action import public_case
        from msplatform.adapters.simion.assembly_fields import plan_fields_execution
        model, numerical, _clock, _root = public_case()
        plan = plan_fields_execution(model, numerics=numerical, field_facts=admit_split_field_facts(model, rf_reference_voltage_v=(numerical).get("rf_reference_voltage_v")))['field_plan']
        resources = {key: native_resource_path(name) for key, name in (
            ('operating_builder', 'build_dirichlet_patch_operating_pa.lua'),
            ('exporter', 'export_detached_standalone_pa.lua'),
            ('verifier', 'audit_frontend_working_fields.lua'))}
        tool = dict(simion_identity=dict(release='SIMION 2020',
            executable_bytes=Path(sys.executable).stat().st_size,
            executable_sha256=file_sha256(sys.executable)),
            builder_identity={key:file_sha256(resources[key]) for key in ('operating_builder', 'exporter')})
        return plan, resources, tool

    def test_future_path_plans_the_same_operations_without_inventing_a_record_or_creating_file(self):
        from msplatform.adapters.simion.native_plans import plan_operating_member
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            plan, resources, tool = self._plan(root)
            raw = root/'frontend.pa#'
            raw.write_bytes(b'INERT_REAL_RECORD_NOT_PA')
            arguments = dict(domain_id='parent', member_id='carrier_off', tool_identity=tool,
                             working_directory=root/'scratch', payload_directory=root/'payload',
                             resource_paths=resources)
            actual = plan_operating_member(plan, raw_geometry_record=file_record(raw, 'solver_native_binary'),
                                           **arguments)
            raw.unlink()
            future = plan_operating_member(plan, raw_geometry_record=None, raw_geometry_path=raw, **arguments)
            self.assertEqual(future, actual)
            self.assertFalse(raw.exists())
            with self.assertRaisesRegex(ValueError, 'actual raw record or explicit future'):
                plan_operating_member(plan, raw_geometry_record=None, **arguments)
            with self.assertRaisesRegex(ValueError, r'declared \.pa#'):
                plan_operating_member(plan, raw_geometry_record=None,
                                      raw_geometry_path=root/'wrong.pa0', **arguments)


if __name__ == '__main__':
    unittest.main()
