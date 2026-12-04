"""Cold manifest verification for the retired OA stable delivery; no native launch."""
from __future__ import annotations
import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from msplatform.io.manifest_records import file_record
from msplatform.results.oa_simion_history import read_historical_simion_delivery


class HistoricalSimionDeliveryTests(unittest.TestCase):
    def fixture(self, root):
        formal=root/'original/formal';native=formal/'simion';native.mkdir(parents=True)
        roles={'iob':'simion_iob','con':'simion_con','program':'simion_program','fly2':'simion_fly2','ion':'shared_particle_table'}
        names={'iob':'model.iob','con':'model.con','program':'model.lua','fly2':'model.fly2','ion':'cohort.ion'}
        def record(path,relative):
            value=file_record(path)
            return dict(path=relative,bytes=value['bytes'],sha256=value['sha256'])
        native_records={}
        for key,name in names.items():
            path=native/name;path.write_bytes(('Original opaque historical '+key).encode())
            native_records[key]=record(path,name)
        extra=native/'accelerator.pa0';extra.write_bytes(b'Original opaque historical PA')
        native_records['accelerator']=record(extra,extra.name)
        delivery=native/'delivery_manifest.json'
        delivery.write_text(json.dumps(dict(schema_version=1,role='oa_tof_simion_formal_delivery_manifest',
            project='single_reflection_oa_tof_mass_analyzer',release_id='original-release',status='success',assets=native_records)),encoding='utf8')
        sha=native/'SHA256SUMS.csv'
        with sha.open('w',newline='',encoding='utf8') as stream:
            writer=csv.DictWriter(stream,fieldnames=('file','bytes','sha256'));writer.writeheader()
            for row in native_records.values():writer.writerow(dict(file=row['path'],bytes=row['bytes'],sha256=row['sha256']))
        assets={role:record(native/names[key],'simion/'+names[key]) for key,role in roles.items()}
        assets.update(simion_delivery_manifest=record(delivery,'simion/'+delivery.name),simion_sha256_manifest=record(sha,'simion/'+sha.name))
        manifest=formal/'asset_manifest.json'
        manifest.write_text(json.dumps(dict(schema_version=1,role='formal_asset_manifest',
            project='single_reflection_oa_tof_mass_analyzer',release_id='original-release',assets=assets)),encoding='utf8')
        def binding(path,relative):
            value=record(path,relative);value['relative_path']=value.pop('path');return value
        stable=root/'stable_entry.json'
        stable.write_text(json.dumps(dict(schema_version=2,frozen_on='original-date',role='historical_stable_entry',
            artifact_workspace_relative='formal',entries=[dict(id='original',
                manifests=dict(formal_asset_manifest=binding(manifest,manifest.name),
                               simion_delivery_manifest=binding(delivery,'simion/'+delivery.name)),
                required_assets=roles,gui_requirements=dict(expected_instances=4,trajectory_quality=8,
                    program_enabled=True,data_recording_enabled=True))])),encoding='utf8')
        return stable,formal

    def test_exact_delivery_is_read_only_and_works_from_external_cwd(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);stable,formal=self.fixture(root)
            before={path:path.read_bytes() for path in root.rglob('*') if path.is_file()}
            result=read_historical_simion_delivery(file_record(stable),formal_root=formal,entry_id='original')
            self.assertEqual(set(result['required_paths']),{'iob','con','program','fly2','ion'})
            self.assertEqual(len(result['records']),6)
            self.assertEqual(before,{path:path.read_bytes() for path in root.rglob('*') if path.is_file()})
            outside=root/'outside';outside.mkdir()
            code="from pathlib import Path;from msplatform.io.manifest_records import file_record;from msplatform.results.oa_simion_history import read_historical_simion_delivery;import sys;r=read_historical_simion_delivery(file_record(Path(sys.argv[1])),formal_root=Path(sys.argv[2]));print(r['entry_id'])"
            process=subprocess.run([sys.executable,'-I','-B','-c',code,str(stable),str(formal)],cwd=outside,
                                   capture_output=True,text=True,timeout=30)
            self.assertEqual(process.returncode,0,process.stderr)
            self.assertEqual(process.stdout.strip(),'original')

    def test_changed_missing_and_unlisted_native_bytes_fail(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);stable,formal=self.fixture(root)
            path=formal/'simion/model.iob';original=path.read_bytes()
            path.write_bytes(b'changed original')
            with self.assertRaises((ValueError,AssertionError)):read_historical_simion_delivery(file_record(stable),formal_root=formal)
            path.unlink()
            with self.assertRaises((ValueError,AssertionError,FileNotFoundError)):read_historical_simion_delivery(file_record(stable),formal_root=formal)
            path.write_bytes(original)
            (formal/'simion/unlisted.pa0').write_bytes(b'unlisted')
            with self.assertRaisesRegex(ValueError,'file count differs'):read_historical_simion_delivery(file_record(stable),formal_root=formal)

    def test_gui_roles_and_unsafe_manifest_reference_fail(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);stable,formal=self.fixture(root)
            original=stable.read_text()
            value=json.loads(original);value['entries'][0]['gui_requirements']['program_enabled']=False
            stable.write_text(json.dumps(value))
            with self.assertRaisesRegex(ValueError,'GUI requirements'):read_historical_simion_delivery(file_record(stable),formal_root=formal)
            value=json.loads(original);value['entries'][0]['manifests']['formal_asset_manifest']['relative_path']='../escape.json'
            stable.write_text(json.dumps(value))
            with self.assertRaisesRegex(ValueError,'unsafe relative path'):read_historical_simion_delivery(file_record(stable),formal_root=formal)

    def test_original_stable_record_and_selected_entry_are_required(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);stable,formal=self.fixture(root);record=file_record(stable)
            with self.assertRaisesRegex(ValueError,'selected entry'):read_historical_simion_delivery(record,formal_root=formal,entry_id='another')
            stable.write_bytes(stable.read_bytes()+b' ')
            with self.assertRaises((ValueError,AssertionError)):read_historical_simion_delivery(record,formal_root=formal)

    def test_replaced_runtime_modules_are_not_importable(self) -> None:
        code = '''import importlib.util
for name in ("msplatform.adapters.simion.runtime_materialization", "msplatform.backends.simion.formal_runtime", "msplatform.workflows.oa_formal.stage_formal_simion_runtime"):
    try:
        found = importlib.util.find_spec(name)
    except ModuleNotFoundError:
        found = None
    assert found is None, name
'''
        result = subprocess.run([sys.executable, '-I', '-c', code], cwd=tempfile.gettempdir(),
                                capture_output=True, text=True, timeout=30, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        removed = subprocess.run([sys.executable, '-I', '-B', '-m',
            'msplatform.adapters.simion.runtime_materialization', '--help'],
            cwd=tempfile.gettempdir(), capture_output=True, text=True, timeout=30, check=False)
        self.assertNotEqual(removed.returncode, 0)
        self.assertIn('No module named msplatform.adapters.simion.runtime_materialization', removed.stderr)

    def test_current_activity_scripts_do_not_launch_historical_formal_runtime(self):
        root=Path(__file__).resolve().parents[4]
        resources=root/'src/msplatform/workflows/resources'
        self.assertFalse((resources/'oatof_lifecycle_preflight.ps1').exists())
        self.assertFalse((resources/'verify_stable_entry.ps1').exists())
        geometry=(root/'tools/repository/verify_oa_geometry.ps1').read_text(encoding='utf-8')
        for retired in ('New-OaTofFormalSimionRuntime','Remove-OaTofFormalSimionRuntime','& $SimionExe'):
            self.assertNotIn(retired,geometry)
        current=(root/'src/msplatform/applications/oa_field_diagnostics.py').read_text(encoding='utf-8')
        self.assertIn('read_two_zone_runtime',current)
        self.assertNotIn('stage_verified_simion_runtime',current)
