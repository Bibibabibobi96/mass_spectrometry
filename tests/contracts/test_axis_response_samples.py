"""Typed and exact historical reflectron response-axis sample contracts."""
import json
from pathlib import Path
import tempfile
import unittest
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
from msplatform.execution.terminal_publication import publish_terminal_state
from msplatform.io.manifest_records import file_record
from msplatform.results.artifacts import open_artifact
from msplatform.results.axis_response_samples import (write_axis_response_samples, read_axis_response_samples,
    open_axis_response_batches, FILENAME)

class AxisResponseSamplesTests(unittest.TestCase):
    def build(self, root, *, version=2, text='x_mm,basis_1_V,basis_2_V\n0,10000,3000\n0.1,9000,4000\n0.3,8000,5000\n', responses=None):
        root.mkdir();wire=root/'axis.csv';wire.write_text(text,encoding='utf8')
        if version==2:
            data=root/FILENAME;write_axis_response_samples(wire,data,count=2);wire.unlink();member='axis_parquet'
        else:data=wire;member='axis_csv'
        metadata={'binding':{'responses':responses if responses is not None else [{'response_id':1},{'response_id':2}]},
                  'samples_unit':'V','position_unit':'mm','basis_normalization_v':10000.0}
        product={'schema_version':version,'kind':'axis_response_samples','status':'complete','metadata':metadata,'data':{member:file_record(data,'required_evidence')}}
        manifest={'schema_version':2,'role':'simulation_run_manifest','run_id':root.name,'status':'success','inputs':{},
                  'outputs':[file_record(data,'required_evidence')],'products':{'axis':product}}
        publish_terminal_state(root,{'status':'success'},manifest)
        return file_record(root/'run_manifest.json'),data

    def test_v1_and_v2_fit_values_and_streamed_batches_match(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); old,old_path=self.build(root/'old',version=1);old_bytes=old_path.read_bytes();new,new_path=self.build(root/'new')
            arrays=[]
            for record in (old,new):
                artifact=open_artifact({'manifest':record,'product_id':'axis'},expected_kind='axis_response_samples')
                arrays.append(read_axis_response_samples(artifact,count=2))
            np.testing.assert_array_equal(*arrays);self.assertEqual(old_path.read_bytes(),old_bytes)
            with open_axis_response_batches(new,batch_size=2) as (schema,batches):
                batches=list(batches);self.assertEqual([x.num_rows for x in batches],[2,1]);self.assertEqual(schema.names,['x_mm','basis_1_V','basis_2_V'])
                np.testing.assert_array_equal(np.column_stack([pa.Table.from_batches(batches)[n].to_numpy() for n in schema.names]),arrays[0])
            self.assertFalse((new_path.parent/'axis.csv').exists())
            with self.assertRaises(ValueError):
                with open_axis_response_batches(old,batch_size=2):pass

    def test_invalid_native_rows_do_not_create_canonical_file(self):
        cases=['x_mm,basis_2_V,basis_1_V\n0,1,2\n','x_mm,basis_1_V,basis_2_V\n',
               'x_mm,basis_1_V,basis_2_V\n0,nan,1\n','x_mm,basis_1_V,basis_2_V\n0,1,2\n0,3,4\n',
               'x_mm,basis_1_V,basis_2_V\n1,1,2\n']
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            for text in cases:
                wire=root/'wire.csv';wire.write_text(text);target=root/FILENAME
                with self.assertRaises(ValueError):write_axis_response_samples(wire,target,count=2)
                self.assertFalse(target.exists())

    def test_invalid_rebound_parquet_fails_before_batch_yield(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            for i, bad in enumerate((0.1, float("nan"))):
                record,data=self.build(root/str(i))
                table=pq.read_table(data)
                values=table.column("x_mm").to_pylist();values[-1]=bad
                table=table.set_column(0,table.schema.field(0),pa.array(values,type=pa.float64()))
                pq.write_table(table,data)
                manifest_path=Path(record["path"])
                manifest=json.loads(manifest_path.read_text(encoding="utf8"))
                updated=file_record(data,"required_evidence")
                manifest["outputs"]=[updated]
                manifest["products"]["axis"]["data"]["axis_parquet"]=updated
                manifest_path.write_text(json.dumps(manifest),encoding="utf8")
                with self.assertRaises(ValueError):
                    with open_axis_response_batches(file_record(manifest_path),batch_size=2):
                        self.fail("invalid final batch accepted")

    def test_binding_and_hash_mismatches_fail_before_batch_yield(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            for i,responses in enumerate(([{'response_id':2},{'response_id':1}],[{'response_id':True},{'response_id':2}],[])):
                record,_=self.build(root/str(i),responses=responses)
                with self.assertRaises(ValueError):
                    with open_axis_response_batches(record,batch_size=1):self.fail('invalid binding accepted')
            record,data=self.build(root/'tamper');data.write_bytes(data.read_bytes()+b'x')
            with self.assertRaises((ValueError,AssertionError,OSError)):
                with open_axis_response_batches(record,batch_size=2):self.fail('tampered table accepted')

if __name__=='__main__': unittest.main()
