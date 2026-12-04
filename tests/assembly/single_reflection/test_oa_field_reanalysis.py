"""Typed archival selectors retain exact identities and never execute a solver."""
from __future__ import annotations

from tests.test_support.retirement import module_is_retired
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from msplatform.compute.oa_field_reanalysis import (
    OaFieldSweepReanalysisRequest, OaIdealFieldMatrixReanalysisRequest,
    reanalyze_oa_field_sweep,
)
from msplatform.execution.run_session import RunSession
from msplatform.io.manifest_records import file_record
from msplatform.storage import ArtifactStore
from tests.contracts.test_historical_field_diagnostic import sealed_sweep


class OaFieldReanalysisTests(unittest.TestCase):
    def test_explicit_closed_source_and_radius(self):
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/'run_manifest.json';path.write_text('{}')
            identity=file_record(path)
            for kind in (OaFieldSweepReanalysisRequest,OaIdealFieldMatrixReanalysisRequest):
                request=kind(identity)
                self.assertEqual(request.detector_radius_mm,40.)
                self.assertEqual(request.source_manifest['sha256'],identity['sha256'])
                for radius in (True,0.,-1.,float('nan'),float('inf')):
                    with self.subTest(kind=kind,radius=radius),self.assertRaises(ValueError):
                        kind(identity,detector_radius_mm=radius)
                with self.assertRaises((ValueError,TypeError)):kind({'path':str(path)})
                with self.assertRaises(ValueError):kind(dict(identity,path='run_manifest.json'))
            with self.assertRaises(TypeError):
                reanalyze_oa_field_sweep(OaIdealFieldMatrixReanalysisRequest(identity),artifact_store=None,budget_bytes=1)

    @unittest.skipUnless(__import__('os').name=='nt','Windows source identity guard')
    def test_changed_manifest_after_request_is_rejected_without_new_run_or_native(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            source=sealed_sweep(root)
            path=source/'run_manifest.json'
            request=OaFieldSweepReanalysisRequest(file_record(path))
            path.write_bytes(path.read_bytes()+b'\n')
            store=ArtifactStore(root/'reanalysis')
            with mock.patch.object(RunSession,'run_process') as native,self.assertRaises(ValueError):
                reanalyze_oa_field_sweep(request,artifact_store=store,budget_bytes=4*1024*1024)
            native.assert_not_called()
            with store._db() as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM runs').fetchone()[0],0)

    def test_old_executable_module_is_absent(self):
        self.assertTrue(module_is_retired('msplatform.workflows.historical_field_diagnostic'))


if __name__=='__main__':unittest.main()
