"""Reject unbound Refine overrides while preserving documented numerical inputs."""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
class SimionRefinePolicyTests(unittest.TestCase):
    """Native adapter option forwarding and invalid numerical input behavior."""

    def test_admitted_refine_strategy_has_one_exact_adapter_owner(self) -> None:
        import copy
        from unittest.mock import patch
        from msplatform.adapters.simion import refine_numerics as subject
        from importlib.resources import files
        from msplatform.applications import static_field_binding

        for name in ('resolve_native_refine_numerics', 'native_refine_options', 'native_refine_identity_matches'):
            self.assertFalse(hasattr(static_field_binding, name))
            self.assertEqual(getattr(subject, name).__module__, 'msplatform.adapters.simion.refine_numerics')
        launcher = files('msplatform.applications').joinpath('resources/run_native_static_field_provider.ps1').read_text(encoding='utf-8-sig')
        self.assertIn("refine_numerics=(Join-Path $packageRoot 'adapters/simion/refine_numerics.py')", launcher)
        with patch.object(Path, 'read_text', side_effect=AssertionError('admitted numerics read a source')), \
             patch('subprocess.Popen', side_effect=AssertionError('admitted numerics launched process')):
            for flag in (None, False, True):
                refine = dict(convergence_v=1e-5)
                if flag is not None: refine['skipped_point'] = flag
                contract = {'simion': {'numerical_profiles': {'native_static_field': {'refine': refine}}}}
                before = copy.deepcopy(contract)
                result = subject.resolve_native_refine_numerics(contract)
                expected = dict(refine_stopping='contract_convergence', convergence_v=1e-5)
                options = dict(convergence=1e-5)
                if flag is not None:
                    expected['refine_skipped_point'] = flag
                    options['skipped_point'] = flag
                self.assertEqual(result, expected)
                self.assertEqual(subject.native_refine_options(result), options)
                self.assertEqual(contract, before)
                for actual in (None, False, True, 0):
                    identity = dict(refine_stopping='contract_convergence', convergence_v=1e-5)
                    if actual is not None: identity['refine_skipped_point'] = actual
                    self.assertIs(subject.native_refine_identity_matches(identity, result), actual is flag)
            for bad in (True, False, 0, -1, float('nan'), float('inf')):
                contract['simion']['numerical_profiles']['native_static_field']['refine'] = dict(convergence_v=bad)
                with self.subTest(convergence=bad), self.assertRaises(ValueError):
                    subject.resolve_native_refine_numerics(contract)

    def test_official_skipped_point_option_reaches_fake_pa_without_changing_defaults(self) -> None:
        lua = Path(shutil.which("lua") or shutil.which("lua5.1") or "C:/Program Files/SIMION-2020/lua.exe")
        if not lua.is_file():
            self.skipTest("installed Lua interpreter required; no SIMION process")
        adapter = REPOSITORY_ROOT / "src/msplatform/adapters/simion/resources/build_dirichlet_patch_basis.lua"
        code = r'''
local adapter,mode=arg[1],arg[2]
local source={dx_mm=1,dy_mm=1,dz_mm=1}
function source:inside_vc() return true end
function source:potential_vc() return 3 end
function source:close() end
local target={nx=3,ny=3,nz=3,dx_mm=1,dy_mm=1,dz_mm=1}
function target:point(x,y,z,p,e) if p==nil then return 0,false end end
local opens=0
function target:save() end
function target:points()
 local i=-1
 return function()
  i=i+1
  if i==27 or (mode=='short_surface' and i==26) then return nil end
  return i%3,math.floor(i/3)%3,math.floor(i/9)
 end
end
function target:surface_info(x,y,z)
 if x==1 and (mode=='nonempty_raw' or (opens==2 and mode=='nonempty_saved')) then return 0.2,nil,nil end
end
function target:close() end
function target:refine(options)
 if mode=='default' then assert(options==nil)
 elseif mode=='convergence' or arg[8] then assert(options.convergence==1e-5 and options.skipped_point==nil)
 else assert(options.convergence==1e-5 and options.skipped_point==(mode=='1')) end
 print('MOCK_REFINE_POLICY=PASS')
end
simion={pas={}}
function simion.pas:open(path)
 if path=='target.pa' then opens=opens+1;return target end
 return source
end
arg={'target.pa','source.pa','0,0,0','0,0,0','x_mirror_five_faces'}
if mode~='default' then arg[6]='1e-5' end
if mode=='empty_surface' or mode=='nonempty_raw' or mode=='nonempty_saved' or mode=='short_surface' then
 arg[7]='default';arg[8]='verify_empty_fractional_surface'
elseif mode~='default' and mode~='convergence' then arg[7]=mode end
dofile(adapter)
'''
        with tempfile.TemporaryDirectory() as directory:
            fixture = Path(directory) / "fixture.lua"
            fixture.write_text(code, encoding="utf-8")
            failures = {"false": "must be 0 or 1", "2": "must be 0 or 1",
                        "nonempty_raw": "fractional surface offsets", "nonempty_saved": "fractional surface offsets",
                        "short_surface": "fractional surface scan incomplete"}
            for mode in ("default", "convergence", "0", "1", "empty_surface", *failures):
                with self.subTest(mode=mode):
                    run = subprocess.run([str(lua), str(fixture), str(adapter), mode], cwd=directory,
                                         capture_output=True, text=True, timeout=30)
                    if mode in failures:
                        self.assertNotEqual(run.returncode, 0)
                        self.assertIn(failures[mode], run.stderr)
                    else:
                        self.assertEqual(run.returncode, 0, run.stdout+run.stderr)
                        self.assertIn("MOCK_REFINE_POLICY=PASS", run.stdout)
                        if mode == "empty_surface":
                            self.assertIn("DIRICHLET_PATCH_EMPTY_SURFACE=PASS before=27 after=27", run.stdout)


if __name__ == "__main__":
    unittest.main()
