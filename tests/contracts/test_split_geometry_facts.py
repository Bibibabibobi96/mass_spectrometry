"""Upstream physical admission and explicit split renderer fact binding."""
from __future__ import annotations

import copy
from dataclasses import asdict, replace
from pathlib import Path
import unittest
from unittest.mock import patch

from msplatform import assembly, components, examples
from msplatform.assembly.models.oa_tof.split_geometry import admit_split_geometry_facts
from msplatform.applications.capability_planning import compile_admitted_simion_geometry as compile_assembly_geometry
from msplatform.adapters.simion.geometry_compiler import compile_geometry
from msplatform.adapters.simion.prepared_model import PHYSICS, compile_prepared_model
from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model
from tests.contracts.test_simion_prepared_model import model_inputs, oa_model_inputs


class SplitGeometryFactsTests(unittest.TestCase):
    def source(self):
        case = examples.load_example_document('rf_split_oatof_native_small_v1')
        parts = {name: components.resolve_component(request) for name, request in case['component_requests'].items()}
        return assembly.assemble(case['composition'], parts), case['numerics']['geometry']

    def test_explicit_facts_required_and_foreign_sources_rejected(self):
        instrument, numerics = self.source()
        facts = admit_split_geometry_facts(instrument)
        compiled = compile_assembly_geometry(instrument, numerics=numerics, split_facts=facts)
        with self.assertRaisesRegex(ValueError, 'upstream admitted'):
            compile_geometry(dict(composition_plan=instrument.composition_plan,
                components_resolved=instrument.components_resolved), numerics=numerics)
        with self.assertRaisesRegex(ValueError, 'explicit admitted'):
            compile_assembly_geometry(instrument, numerics=numerics)
        _, _, _, drive = model_inputs(Path('.'))
        with self.assertRaisesRegex(ValueError, 'split prepared model requires application drive admission'):
            compile_prepared_model(compiled, instrument.components_resolved, drive=drive, physics=PHYSICS)
        with self.assertRaisesRegex(ValueError, 'upstream admitted'):
            compile_admitted_prepared_model(compiled, instrument.components_resolved, drive=drive, physics=PHYSICS)
        from tests.contracts.test_retained_split_geometry import retained_inputs
        other, _ = retained_inputs(Path('.'), count=2)
        foreign = admit_split_geometry_facts(other)
        with self.assertRaisesRegex(ValueError, 'facts differ'):
            compile_assembly_geometry(instrument, numerics=numerics, split_facts=foreign)
        with self.assertRaisesRegex(ValueError, 'facts differ'):
            compile_admitted_prepared_model(compiled, instrument.components_resolved, drive=drive, physics=PHYSICS, split_facts=foreign)
        changed = copy.deepcopy(compiled.frontend_geometry)
        changed['electrode_bindings']['multipole'][next(iter(changed['electrode_bindings']['multipole']))] = 999
        with self.assertRaisesRegex(ValueError, 'geometry differs'):
            compile_admitted_prepared_model(replace(compiled, frontend_geometry=changed), instrument.components_resolved,
                drive=drive, physics=PHYSICS, split_facts=facts)

    def test_renderer_and_canonical_model_do_not_readmit_provider_topology(self):
        instrument, numerics = self.source()
        facts = admit_split_geometry_facts(instrument)
        _, _, original, drive = model_inputs(Path('.'))
        with patch('msplatform.components.rf_multipole.electrode_topology.build_electrode_topology',
                   side_effect=AssertionError('provider topology belongs upstream')):
            rendered = compile_geometry(facts, numerics=numerics)
            model = compile_admitted_prepared_model(rendered, instrument.components_resolved,
                drive=drive, physics=PHYSICS, split_facts=facts)
        self.assertEqual(asdict(rendered), asdict(original))
        self.assertEqual(model.document['components_resolved'], instrument.components_resolved)
        exposed = facts.document
        exposed['components'].clear()
        self.assertEqual(facts.document['components'], instrument.components_resolved)

    def test_scope_and_provider_admission_stay_upstream_and_non_split_still_works(self):
        instrument, _ = self.source()
        raw = dict(composition_plan=instrument.composition_plan, components_resolved=instrument.components_resolved)
        for kind in ('scope', 'provider'):
            bad = copy.deepcopy(raw)
            if kind == 'scope':
                bad['composition_plan']['scope']['instance_ids'].remove('tof')
            else:
                bad['components_resolved']['oa']['role'] = 'unadmitted_shape'
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                admit_split_geometry_facts(bad)
        independent, numerics, compiled, drive = oa_model_inputs()
        self.assertEqual(asdict(compile_assembly_geometry(independent, numerics=numerics)), asdict(compiled))
        from msplatform.adapters.simion.prepared_model import RF_PHYSICS
        with self.assertRaisesRegex(ValueError, 'independent OA prepared model requires application drive admission'):
            compile_prepared_model(compiled, independent.components_resolved, drive=drive, physics=RF_PHYSICS)
        model = compile_admitted_prepared_model(compiled, independent.components_resolved, drive=drive, physics=RF_PHYSICS)
        self.assertEqual(model.document['components_resolved'], independent.components_resolved)
