"""SIMION geometry and model descriptions have one technical owner."""

from dataclasses import FrozenInstanceError, asdict
import importlib
import unittest

from msplatform.adapters.simion import model_types as types


class SimionModelTypesTests(unittest.TestCase):
    def test_six_types_have_no_old_public_forwarding(self):
        names = (
            'CompiledSimionGeometry', 'GeometryArtifact', 'FieldBundle',
            'PreparedModelArtifact', 'NativeStagePlan', 'CompiledPreparedModel',
        )
        old_modules = ('msplatform.backends.simion.compiler', 'msplatform.backends.simion')
        for name in names:
            with self.subTest(name=name):
                self.assertEqual(getattr(types, name).__module__, 'msplatform.adapters.simion.model_types')
                for module_name in old_modules:
                    self.assertFalse(hasattr(importlib.import_module(module_name), name))
        with self.assertRaises(ModuleNotFoundError):
            importlib.import_module('msplatform.backends.simion.artifacts')

    def test_prepared_model_keeps_wire_bytes_and_independent_views(self):
        from msplatform.adapters.simion.model_types import CompiledPreparedModel
        from msplatform.backends.simion import model

        self.assertIs(model.CompiledPreparedModel, CompiledPreparedModel)
        wire = '{"field_status":"not_solved"}'
        value = CompiledPreparedModel(wire)
        document = value.document
        document['field_status'] = 'changed'
        self.assertEqual(value.document['field_status'], 'not_solved')
        self.assertEqual(value._document_json, wire)
        with self.assertRaises(FrozenInstanceError):
            value._document_json = '{}'

    def test_geometry_and_native_descriptions_stay_frozen_and_distinct(self):
        geometry = types.CompiledSimionGeometry({}, {}, (), {}, {})
        artifact = types.GeometryArtifact({}, (), (), (), {}, {}, {})
        prepared = types.PreparedModelArtifact({}, (), {}, {}, {}, {})
        field = types.FieldBundle({}, {}, (), (), {})
        plan = types.NativeStagePlan({}, (), (), ())
        self.assertNotIsInstance(geometry, types.GeometryArtifact)
        self.assertNotIsInstance(prepared, types.FieldBundle)
        self.assertNotIsInstance(field, types.PreparedModelArtifact)
        self.assertNotIsInstance(plan, types.GeometryArtifact)
        self.assertEqual(asdict(plan), dict(materializations={}, input_copies=(), operations=(), declared_outputs=()))
        with self.assertRaises(FrozenInstanceError):
            artifact.iob_record = {}
