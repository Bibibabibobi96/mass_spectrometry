"""Shared checks used by the installed probe and its tests."""

import importlib.util
import math
import os
from pathlib import Path
import sys

def installed_find_spec(name):
    try:
        return importlib.util.find_spec(name)
    except ModuleNotFoundError as error:
        if error.name and (name == error.name or name.startswith(error.name + '.')):
            return None
        raise


def installed_missing_module(name):
    return installed_find_spec(name) is None


def ipd_assert_field_equivalence(expected, actual, expected_images, actual_images):
    # Existing test_field_diagnostics.py::test_quadratic_fit_recovers_common_mode_curvatures_and_mixed_term:
    # six analytic coefficients at places=11; residual_rms_v < 1e-11.
    assert set(expected_images)==set(actual_images), 'field image inventory differs'
    assert set(expected)==set(actual), 'field metadata keys differ'
    assert {key:value for key,value in expected.items() if key!='fits'} == {key:value for key,value in actual.items() if key!='fits'}, 'field nonfit metadata differs'
    old_fits=expected['fits'];new_fits=actual['fits']
    assert isinstance(old_fits,list) and isinstance(new_fits,list) and len(old_fits)==len(new_fits)==6, 'field fit count differs'
    coefficients={'phi0_v':7,'linear_y_v_per_mm':2,'linear_z_v_per_mm':-3,
        'curvature_yy_v_per_mm2':8,'mixed_yz_v_per_mm2':5,'curvature_zz_v_per_mm2':-12}
    numerical=set(coefficients)|{'residual_rms_v'}
    structural={'stage_id','section_id','sample_count','radius_mm','qualification'}
    for index,(old_fit,new_fit) in enumerate(zip(old_fits,new_fits,strict=True)):
        assert set(old_fit)==set(new_fit)==numerical|structural, ('field fit keys differ',index)
        assert {key:old_fit[key] for key in structural}=={key:new_fit[key] for key in structural}, ('field fit identity differs',index)
        for label,fit in (('original',old_fit),('actual',new_fit)):
            for key,analytic in coefficients.items():
                value=fit[key]
                assert type(value) in (int,float) and math.isfinite(value), (label,index,key,value)
                assert round(abs(value-analytic),11)==0, (label,index,key,value,analytic)
            residual=fit['residual_rms_v']
            assert type(residual) in (int,float) and math.isfinite(residual) and 0<=residual<1e-11, (label,index,'residual_rms_v',residual)
        for key in coefficients:
            assert round(abs(new_fit[key]-old_fit[key]),11)==0, ('fit witness differs',index,key,old_fit[key],new_fit[key])
        assert abs(new_fit['residual_rms_v']-old_fit['residual_rms_v'])<1e-11, ('fit residual differs',index)


def comparison_mother_records(records):
    decoded = {}
    for key, row in records.items():
        if (not isinstance(key,str) or not key.isascii() or not key.isdecimal()
                or str(int(key)) != key or int(key) <= 0
                or type(row['particle_id']) is not int or row['particle_id'] != int(key)
                or int(key) in decoded):
            raise ValueError('installed fixture mother ID must be a canonical decimal key matching its original row')
        decoded[int(key)] = row
    return decoded



def install_author_guard(fixture, root):
    blocked = [Path(fixture['repo_root']).resolve(),
               (root/'source-offline').resolve(), (root/'sdist-offline').resolve()]
    blocked.extend(Path(value).resolve() for value in fixture.get('additional_blocked_source_roots', []))
    blocked.extend(Path(value).resolve() for value in fixture.get('author_source_roots', []))

    def reject_author_files(event, arguments):
        if event == 'open' and arguments and isinstance(arguments[0], (str, bytes)):
            candidate = Path(os.fsdecode(arguments[0])).resolve()
            if any(candidate.is_relative_to(source) for source in blocked):
                raise AssertionError('installed action accessed an author tree: ' + str(candidate))
    sys.addaudithook(reject_author_files)
    return blocked


def published_fixture_directory(root, round_id):
    directory = root / ('published_contract_fixture_' + round_id)
    directory.mkdir()
    return directory


def observed_rf_call(operation, seen):
    result = None
    failure = None
    try:
        result = operation()
    except (RuntimeError, PermissionError) as error:
        if 'session' not in seen:
            raise
        failure = error
    return result, failure, seen['session']
