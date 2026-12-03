"""Six current PS entry resources resolve one installation before any solver action."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO=Path(__file__).resolve().parents[4]

@unittest.skipUnless(shutil.which('pwsh'),'PowerShell 7 required')
class SixWorkerInstalledBootstrapTests(unittest.TestCase):
    def test_six_resources_load_installed_store_wire_and_old_paths_cannot_launch(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);venv=root/'venv'
            subprocess.run(
                [sys.executable, "-m", "venv", "--without-pip", str(venv)],
                cwd=root, check=True, capture_output=True, timeout=60,
            )
            python=venv/'Scripts/python.exe';package=venv/'Lib/site-packages/msplatform'
            shutil.copytree(REPO/'src/msplatform',package,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
            (package/'execution/resources/rf_store_worker.ps1').write_text("throw 'SIX_WORKER_INSTALLED_STORE_BOUNDARY'\n",encoding='utf-8')
            workspace=root/'workspace';workspace.mkdir()
            common=['-RunId','fixture','-PythonExe',str(python),'-StoreWorkerRequest','unused']
            finite=['-ProjectId','fixture','-RuntimeProfileId','fixture','-DesignProfileId','fixture','-ParticleSourcePath','unused','-EngineeringBudgetPath','unused']
            interface=['-WorkspaceRoot',str(workspace),'-ArtifactRootPath',str(root/'store')]
            for name in ('ScientificModePath','InterfaceContractPath','ParticleTablePath','ParticleBundleMetadataPath','SourceFamilyPath','ParticleDistributionPath','SolverNumericsContractPath','OperatingPoint'):
                interface+=['-'+name,'unused']
            cases=[('adapters/comsol/launcher/run_finite_3d_transport.ps1',finite),
                ('adapters/simion/resources/run_simion_finite_3d_transport.ps1',finite+['-CellMm','.4','-LayoutTemplateReferencePath','unused']),
                ('applications/resources/rf_interface_comsol_stage.ps1',interface+['-OfficialSolverNumericsContractPath','unused','-SolverNumericsProfileId','fixture','-LimitsPath','unused']),
                ('applications/resources/rf_interface_simion_stage.ps1',interface+['-LayoutTemplateReferencePath','unused']),
                ('applications/resources/rf_mass_filter_comsol_stage.ps1',['-SourceIonPath','unused','-SolverNumericsContractPath','unused','-SolverNumericsProfileId','fixture']),
                ('applications/resources/rf_mass_filter_simion_stage.ps1',['-SourceIonPath','unused','-SolverNumericsContractPath','unused','-LayoutTemplateReferencePath','unused'])]
            poison=root/'poison/msplatform';poison.mkdir(parents=True);(poison/'__init__.py').write_text("raise RuntimeError('SOURCE_FALLBACK')",encoding='utf-8')
            for relative,args in cases:
                with self.subTest(worker=relative):
                    result=subprocess.run(['pwsh','-NoProfile','-NonInteractive','-File',str(package/relative),*common,*args],cwd=root,
                        env={**os.environ,'PYTHONPATH':str(poison.parent)},capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=30)
                    self.assertNotEqual(result.returncode,0)
                    self.assertIn('SIX_WORKER_INSTALLED_STORE_BOUNDARY',result.stdout+result.stderr)
                    self.assertNotIn('SOURCE_FALLBACK',result.stdout+result.stderr)
            for old in ('run_finite_3d_transport.ps1','run_simion_finite_3d_transport.ps1','run_comsol.ps1','run_simion.ps1','run_mass_filter_comsol.ps1','run_mass_filter_simion.ps1'):
                path=package/'workflows/resources'/old
                self.assertFalse(path.exists())
                result=subprocess.run(['pwsh','-NoProfile','-NonInteractive','-File',str(path)],cwd=root,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=15)
                self.assertNotEqual(result.returncode,0)
