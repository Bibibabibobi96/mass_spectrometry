import copy
from pathlib import Path
import tempfile
import unittest

from msplatform.assembly.scalar_interiors import InvalidNodeClassifier
from tests.contracts.test_assembly_scalar_fill import fixture


class PreparedSupportOwnerTests(unittest.TestCase):
    def test_physical_grid_identity_components(self):
        from msplatform.adapters.comsol.assembly_field_export import _classification_grid_identity
        _,_,grid=fixture()
        grid.update(block_points=10,study_tag='s',solution_tag='v',dataset_tag='d',coordinate_sanity_mm=1e-6)
        identity=_classification_grid_identity(grid)
        other=copy.deepcopy(grid);other.update(block_points=1,study_tag='other',solution_tag='other',dataset_tag='other',coordinate_sanity_mm=2e-6)
        self.assertEqual(identity,_classification_grid_identity(other))
        for key,value in (('frame_id','other'),('origin_mm',[1,0,0]),('pitch_mm',[2,1,1]),('dimensions',[4,3,3]),('point_count',44)):
            with self.subTest(key=key):
                other=copy.deepcopy(grid);other[key]=value
                self.assertNotEqual(identity,_classification_grid_identity(other))

class OfflineScalarDerivationTests(unittest.TestCase):
    def test_historical_writer_pair_missing_and_tamper_refuse(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from msplatform.adapters.comsol import assembly_field_export as owner
        from msplatform.io.manifest_records import file_record, verify_record
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);names=('scalar_grid','grid','projection','request',
                'geometry_validation','reopen_geometry','reopen_solution','report','field_solution_manifest',
                'writer','writer_manifest')
            records={}
            for name in names:
                path=root/(name+'.dat');path.write_bytes(name.encode());records[name]=file_record(path,'required_evidence')
            source=SimpleNamespace(producer={'status':'success'},product_schema_version=2,metadata={'backend':'comsol',
                'scope':'assembly_world_scalar_samples','field_status':'sampled','scalar_grid_role':'raw',
                'field_solution_product_id':'solution','scalar_grid_format':owner.CARTESIAN_SCALAR_GRID_FORMAT,
                'mask_sha256':'0'*64},data_records=records)
            def data_path(name):
                verify_record(name,source.data_records[name]);return Path(source.data_records[name]['path'])
            source.data_path=data_path
            with patch.object(owner,'open_artifact',return_value=source):
                for missing in ('writer','writer_manifest'):
                    saved=source.data_records.pop(missing)
                    with self.subTest(missing=missing),self.assertRaisesRegex(ValueError,'incomplete published writer provenance'):
                        owner._derive_world_scalar_guarded(source,context=None,stage={},authority={},publish_prepared_support=False,prepared_support=None,classifier_factory=InvalidNodeClassifier,
                            scalar_grid_format=owner.CARTESIAN_SCALAR_GRID_FORMAT)
                    source.data_records[missing]=saved
                Path(records['writer']['path']).write_bytes(b'change')
                with self.assertRaisesRegex(AssertionError,'SHA-256 changed'):
                    owner._derive_world_scalar_guarded(source,context=None,stage={},authority={},publish_prepared_support=False,prepared_support=None,classifier_factory=InvalidNodeClassifier,
                            scalar_grid_format=owner.CARTESIAN_SCALAR_GRID_FORMAT)

    def test_nested_solution_readback_required(self):
        from msplatform.adapters.comsol.assembly_field_export import _published_solution_readback
        from tests.contracts.test_comsol_world_scalar_managed import SOLUTION
        grid={'study_tag':'std1','solution_tag':'sol1','dataset_tag':'dset1'}
        self.assertEqual(_published_solution_readback({'solution':SOLUTION},grid),SOLUTION)
        with self.assertRaisesRegex(ValueError,'nested'):_published_solution_readback(SOLUTION,grid)

class OriginalSourceStatusTests(unittest.TestCase):
    def test_public_derivation_requires_store_or_protected_scope(self):
        from msplatform.adapters.comsol import assembly_field_export as owner
        with self.assertRaisesRegex(ValueError, 'explicit ArtifactStore'):
            owner.derive_world_scalar_support({}, context=None)

    def test_failed_original_producer_refused(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from msplatform.results import scalar_sample_lineage as binding
        derived=SimpleNamespace(metadata={'derivation':'offline_from_published_raw_samples','original_samples_reference':{'manifest':{},'product_id':'samples'}})
        original=SimpleNamespace(metadata={},producer={'status':'failed'})
        with patch.object(binding,'open_artifact',return_value=original):
            with self.assertRaisesRegex(ValueError,'producer must be successful'):binding.original_sample_source(derived)

    def test_failed_immediate_and_support_producers_refused(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from msplatform.adapters.comsol import assembly_field_export as owner
        failed=SimpleNamespace(producer={'status':'failed'})
        with patch.object(owner,'open_artifact',return_value=failed):
            with self.assertRaisesRegex(ValueError,'source samples producer must be successful'):
                owner._derive_world_scalar_guarded(failed,context=None,stage={},authority={},publish_prepared_support=False,prepared_support=None,classifier_factory=InvalidNodeClassifier,
                            scalar_grid_format=owner.CARTESIAN_SCALAR_GRID_FORMAT)
            from contextlib import nullcontext
            from msplatform.storage import ArtifactStore
            with tempfile.TemporaryDirectory() as tmp:
                store=ArtifactStore(Path(tmp)/'store')
                context=SimpleNamespace(workspace=Path(tmp))
                with patch('msplatform.execution.native_source_guard.guard_native_source',
                           side_effect=lambda reference,**kwargs:nullcontext(
                               failed if kwargs['expected_kind']=='scalar_field_samples' else reference)), \
                     patch.object(owner,'read_stage_policy',return_value=({'limits':{'transient_run_directory_bytes':1}},{})), \
                     patch('msplatform.execution.owner.standalone_native_store',return_value=nullcontext()):
                    with self.assertRaisesRegex(ValueError,'prepared support producer must be successful'):
                        owner.export_world_scalar({},grid={},context=context,fill_conductor_interiors=True,classifier_factory=InvalidNodeClassifier,
                            prepared_support={},artifact_store=store)
