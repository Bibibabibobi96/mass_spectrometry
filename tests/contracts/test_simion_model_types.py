"""Five geometry/native record types have one owner; prepared model stays unchanged."""
from dataclasses import FrozenInstanceError, asdict
import importlib
import unittest
from msplatform.adapters.simion import model_types as types


class SimionModelTypesSubsetTests(unittest.TestCase):
    def test_five_types_have_no_old_public_forwarding(self):
        names=('CompiledSimionGeometry','GeometryArtifact','FieldBundle','PreparedModelArtifact','NativeStagePlan')
        old=[importlib.import_module('msplatform.backends.simion.'+name) for name in ('compiler','artifacts')]
        old.append(importlib.import_module('msplatform.backends.simion'))
        for name in names:
            with self.subTest(name=name):
                self.assertEqual(getattr(types,name).__module__,'msplatform.adapters.simion.model_types')
                for module in old:self.assertFalse(hasattr(module,name))
                for module_name in ('msplatform.backends.simion.compiler','msplatform.backends.simion.artifacts','msplatform.backends.simion'):
                    with self.assertRaises(ImportError):exec('from '+module_name+' import '+name,{})

    def test_prepared_model_remains_the_original_unique_class(self):
        from msplatform.backends.simion.artifacts import CompiledPreparedModel
        from msplatform.backends.simion import model
        self.assertEqual(CompiledPreparedModel.__module__,'msplatform.backends.simion.artifacts')
        self.assertIs(model.CompiledPreparedModel,CompiledPreparedModel)
        self.assertFalse(hasattr(types,'CompiledPreparedModel'))
        wire='{"field_status":"not_solved"}'
        value=CompiledPreparedModel(wire)
        document=value.document;document['field_status']='changed'
        self.assertEqual(value.document['field_status'],'not_solved')
        self.assertEqual(value._document_json,wire)

    def test_geometry_and_native_descriptions_stay_frozen_and_distinct(self):
        geometry=types.CompiledSimionGeometry({}, {}, (), {}, {})
        artifact=types.GeometryArtifact({},(),(),(),{},{},{})
        prepared=types.PreparedModelArtifact({},(),{},{},{},{})
        field=types.FieldBundle({},{},(),(),{})
        plan=types.NativeStagePlan({},(),(),())
        self.assertNotIsInstance(geometry,types.GeometryArtifact)
        self.assertNotIsInstance(prepared,types.FieldBundle)
        self.assertNotIsInstance(field,types.PreparedModelArtifact)
        self.assertNotIsInstance(plan,types.GeometryArtifact)
        self.assertEqual(asdict(plan),dict(materializations={},input_copies=(),operations=(),declared_outputs=()))
        with self.assertRaises(FrozenInstanceError):artifact.iob_record={}
