"""Physical field admission is explicit at actual native planning boundaries."""
from __future__ import annotations

import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.applications.assembly_fields import admit_split_field_facts
from msplatform.adapters.simion.prepared_model import PHYSICS
from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model
from msplatform.adapters.simion.native_plans import plan_solve_fields, plan_field_workbench
from msplatform.adapters.simion.field_validation import require_supported_split_interfaces
from tests.contracts.test_simion_prepared_model import model_inputs
from tests.contracts.test_support.split_rf_fixture import compiled_split_facts
from tests.contracts.test_simion_field_workbench import case
from tests.contracts.test_simion_native_plans import SEED, NATIVE_PATH


class SplitFieldFactsTests(unittest.TestCase):
    def source(self):
        source, numerics, compiled, drive = model_inputs(Path('.'))
        model = compile_admitted_prepared_model(compiled, source['components_resolved'], drive=drive,
            physics=PHYSICS, split_facts=compiled_split_facts(compiled))
        numerical = dict(frontend_domains={name:dict(refine_convergence_v=dict(
            carrier_off=.001,rf_reference=.002,pulse_delta=.003)) for name in numerics['frontend_domains']},
            rf_reference_voltage_v=10000.)
        return source, compiled, drive, model, numerical

    def test_missing_and_foreign_facts_fail_at_actual_native_planners(self):
        _, _, _, model, numerical = self.source()
        original = admit_split_field_facts(model, rf_reference_voltage_v=10000.)
        foreign = admit_split_field_facts(model, rf_reference_voltage_v=20000.)
        with self.assertRaisesRegex(ValueError, 'explicit admitted'):
            plan_solve_fields(model, numerics=numerical)
        with self.assertRaisesRegex(ValueError, 'reference differs'):
            plan_solve_fields(model, numerics=numerical, field_facts=foreign)
        changed = model.document
        changed['drive']['clock']['clock_epoch_id'] = 'another_actual_epoch'
        from msplatform.adapters.simion.prepared_model import model_geometry
        other = compile_admitted_prepared_model(model_geometry(model), changed['components_resolved'],
            drive=changed['drive'], physics=PHYSICS, split_facts=compiled_split_facts(model_geometry(model)))
        with self.assertRaisesRegex(ValueError, 'facts differ'):
            plan_solve_fields(other, numerics=numerical, field_facts=original)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, compiled, design, carriers, responses, facts = case(root)
            options = dict(field_design=design, components_resolved=source['components_resolved'],
                carriers=carriers,response_fields=responses,run_directory=root/'run',seed_record=SEED,native_path_resource=NATIVE_PATH)
            with self.assertRaisesRegex(ValueError, 'explicit admitted'):
                plan_field_workbench(compiled, **options)
            with self.assertRaisesRegex(ValueError, 'tables differ'):
                plan_field_workbench(compiled, **options, field_facts=foreign)
            plan_field_workbench(compiled, **options, field_facts=facts)
            self.assertFalse((root/'run').exists())

    def test_nonzero_physical_exit_is_rejected_by_real_upstream_admission(self):
        source, compiled, drive, _, _ = self.source()
        from msplatform.adapters.simion.frontend import frontend_electrode_maps
        _, ids = frontend_electrode_maps(compiled.frontend_geometry)
        oa = compiled.frontend_geometry['oa_instance_id']
        group = next(group for group,label in compiled.frontend_geometry['electrode_bindings'][oa].items()
            if label == ids['accelerator_grid2_id'])
        drive['groups'][oa][group] = dict(kind='pulse', off_voltage_v=0., on_voltage_v=1.)
        model = compile_admitted_prepared_model(compiled, source['components_resolved'],drive=drive,
            physics=PHYSICS, split_facts=compiled_split_facts(compiled))
        original = model.document
        with self.assertRaisesRegex(ValueError, 'actual ON'):
            admit_split_field_facts(model, rf_reference_voltage_v=10000.)
        self.assertEqual(model.document, original)

    def test_adapter_consumes_exact_facts_without_calling_physical_admission(self):
        _, compiled, _, model, numerical = self.source()
        facts = admit_split_field_facts(model, rf_reference_voltage_v=10000.)
        with patch('msplatform.assembly.models.oa_tof.split_fields.require_grounded_exit_tables',
                   side_effect=AssertionError('physical policy belongs upstream')):
            plan = plan_solve_fields(model, numerics=numerical, field_facts=facts)
            require_supported_split_interfaces(compiled.frontend_geometry,plan['field_design'],field_facts=facts)
        exposed = facts.document
        exposed['workpoints']['working_points'].clear()
        self.assertTrue(facts.document['workpoints']['working_points'])
        for field in ('operating_voltages_v', 'off_voltages_v'):
            design = copy.deepcopy(plan['field_design'])
            table = design['accelerator_voltage_states'][field]
            table[next(iter(table))] += 1.
            with self.assertRaisesRegex(ValueError, 'tables differ'):
                require_supported_split_interfaces(compiled.frontend_geometry,design,field_facts=facts)
