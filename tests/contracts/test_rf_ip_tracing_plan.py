"""Continuous RF-IP software contract."""
import tempfile
import unittest
from pathlib import Path
from tests.assembly.rf_ip import test_ip_compiler as ip_fixture
from tests.contracts import test_simion_tracing_execution as tracing_fixture
from msplatform.applications.capability_planning import compile_admitted_simion_geometry
from msplatform.adapters.simion.tracing_workbench import plan_rf_tracing_workbench
from msplatform.execution.resources import resource_path


class RfIpTracingPlanTests(unittest.TestCase):
    def test_actual_joint_source_produces_one_parent_with_all_native_ids(self):
        fixture=ip_fixture.IpCompilerTests(methodName='runTest');fixture.setUp()
        compiled=compile_admitted_simion_geometry(fixture.assembly,numerics=fixture.numerics)
        sources=tracing_fixture.TracingExecutionPlanTests(methodName='runTest');sources.setUp()
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory).resolve();base=root/'producer/parent'
            rec=lambda suffix: {'path':str(base)+suffix,'bytes':1,'sha256':'A'*64}
            asset=dict(carrier_record=rec('.pa0'),family_records=[rec('.pa-surf')],witness_record=rec('.csv'))
            plan=plan_rf_tracing_workbench(compiled,carriers={'parent':asset},run_directory=root/'run',
                program='-- inert',native_source_rows=sources.plan()['native_source_rows'],native_path_resource=resource_path('native_run_path.lua'))
            self.assertEqual(len(plan.input_copies),1)
            self.assertEqual(Path(plan.input_copies[0]['source_record']['path']).name,'1_instance_seed.iob')
            self.assertEqual([op['success_marker'] for op in plan.operations],['RF_IP_TRACING_IOB=PASS','RF_IP_TRACING_IOB_REOPEN=PASS'])
            spec=plan.materializations[str(root/'run/inputs/tracing_iob.lua')]
            self.assertIn('rf_ip_tracing_iob',spec);self.assertIn('parent.pa0',spec)
            self.assertEqual(len(compiled.frontend_geometry['electrode_bindings']['ion_processor']),15)
            with self.assertRaisesRegex(ValueError,'exact field domains'):
                plan_rf_tracing_workbench(compiled,carriers={'ion_processor':asset},run_directory=root/'run',
                    program='-- inert',native_source_rows=sources.plan()['native_source_rows'],native_path_resource=resource_path('native_run_path.lua'))
