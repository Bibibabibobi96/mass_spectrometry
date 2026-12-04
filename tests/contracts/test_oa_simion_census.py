"""One read-only in-memory SIMION detector census."""
import tempfile
import unittest
from pathlib import Path
from msplatform.adapters.simion.detector_census import analyze_simion_log
from msplatform.applications.oa_recorded_census import analyze_simion_census
from msplatform.inputs.oa_simion_detector import SimionDetectorAnalysisRequest

class SimionCensusTests(unittest.TestCase):
    def test_exact_census_and_invalid_ids_leave_sources_unchanged(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);ion=root/'ions.ion';log=root/'simion.log'
            ion.write_text('2,524,1,0,0,0,0,0,5,1,0\n'*3,encoding='ascii')
            log.write_text(''.join(f'TRACE: detector_crossing ion={i} t={t} x=0 y=0 z=0 r=0 zmax=4\n' for i,t in ((1,10),(2,12),(3,14))),encoding='utf8')
            before={p:p.read_bytes() for p in (ion,log)}
            request=SimionDetectorAnalysisRequest(log,ion,'test','fixed',1.)
            actual=analyze_simion_census(request)
            frame,summary=analyze_simion_log(log,ion,mode='test',distribution='fixed',detector_radius_mm=1.,allow_incomplete_census=False)
            self.assertTrue(actual['particles'].equals(frame));self.assertEqual(actual['summary'],summary)
            self.assertEqual(frame['TofUs'].tolist(),[8.,10.,12.]);self.assertEqual(summary['Hit'],3)
            self.assertEqual(before,{p:p.read_bytes() for p in before});self.assertEqual(set(root.iterdir()),{ion,log})
            log.write_text('TRACE: detector_crossing ion=9 t=10 x=0 y=0 z=0 r=0 zmax=4\n',encoding='utf8');changed=log.read_bytes()
            with self.assertRaises(ValueError):analyze_simion_census(request)
            self.assertEqual(log.read_bytes(),changed);self.assertEqual(ion.read_bytes(),before[ion])

    def test_powershell_summary_uses_same_read_only_census(self):
        import json, shutil, subprocess, sys
        if not shutil.which('pwsh'): self.skipTest('PowerShell unavailable')
        repo=Path(__file__).resolve().parents[2]
        script=repo/'src/msplatform/adapters/simion/resources/analyze_ideal_field_log.ps1'
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);ion=root/'ions.ion';log=root/'simion.log'
            ion.write_text('0,524,1,0,0,0,0,0,5,1,0\n'*3,encoding='ascii')
            log.write_text(''.join(f'TRACE: detector_crossing ion={i} t={10+i} x=0 y=0 z=0 r=0 zmax=4\n' for i in range(1,4)),encoding='utf8')
            before={p:p.read_bytes() for p in (ion,log)}
            command=[shutil.which('pwsh'),'-NoProfile','-File',str(script),'-Log',str(log),'-IonFile',str(ion),'-Mode','test','-Distribution','fixed','-PythonExe',sys.executable]
            result=subprocess.run(command,cwd=repo,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=30)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertIn('Hit',result.stdout)
            self.assertEqual(before,{p:p.read_bytes() for p in before});self.assertEqual(set(root.iterdir()),{ion,log})
            bad=subprocess.run([*command,'-ParticleCsv',str(ion)],cwd=repo,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=30)
            self.assertNotEqual(bad.returncode,0)
            self.assertEqual(before,{p:p.read_bytes() for p in before})

    def test_retired_file_writer_cannot_start(self):
        import subprocess,sys
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);ion=root/'ions.ion';log=root/'simion.log'
            ion.write_text('0,524,1,0,0,0,0,0,5,1,0\n',encoding='ascii')
            log.write_text('TRACE: detector_crossing ion=1 t=10 x=0 y=0 z=0 r=0 zmax=4\n',encoding='utf8')
            before={p:p.read_bytes() for p in (ion,log)}
            old=subprocess.run([sys.executable,'-I','-B','-m','msplatform.applications.oa_solver_diagnostics','analyze-simion-log','--log',str(log),'--ion-file',str(ion),'--mode','test','--distribution','fixed','--particle-csv',str(ion)],cwd=root,capture_output=True,timeout=30)
            self.assertNotEqual(old.returncode,0)
            self.assertIn(b'No module named msplatform.applications.oa_solver_diagnostics',old.stderr)
            self.assertEqual(before,{p:p.read_bytes() for p in before})

    def test_missing_observations_are_not_filled(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);ion=root/'ions.ion';log=root/'simion.log'
            ion.write_text('0,524,1,0,0,0,0,0,5,1,0\n'*3,encoding='ascii')
            log.write_text('TRACE: detector_crossing ion=1 t=10 x=0 y=0 z=0 r=0 zmax=4\n',encoding='utf8')
            request=SimionDetectorAnalysisRequest(log,ion,'test','fixed',1.,True)
            result=analyze_simion_census(request)
            self.assertEqual(result['summary']['UnobservedParticleIds'],[2,3])
            self.assertEqual(result['particles']['TofUs'].isna().sum(),2)
            with self.assertRaises(ValueError):analyze_simion_census(SimionDetectorAnalysisRequest(log,ion,'test','fixed',1.))
