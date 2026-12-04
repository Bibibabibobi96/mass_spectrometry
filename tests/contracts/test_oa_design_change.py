"""Canonical current OA design changes reject retired author envelopes before calculation."""
from pathlib import Path
import copy
import json
import importlib.util
import tempfile
import unittest
from unittest.mock import patch

from msplatform.contracts.machine_contracts import ContractError,SCHEMA_DIR,sha256,validate_schema
from msplatform.inputs.oa_design import read_proposal_request,select_oa_design_sources,OA_DESIGN_PROJECT_ID


def author(request):
    return dict(schema_version=2,role='oa_tof_approved_design_change',proposal_id='midgrid_524da',
        project_id='single_reflection_oa_tof_mass_analyzer',request=request,
        values=[dict(variable='reflectron_midgrid_voltage',value=3517.0,unit='V')])


class OaDesignChangeTests(unittest.TestCase):
    def test_exact_v2_author_captures_bound_request_without_mutation(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);request=root/'design_request.json';request.write_text('{"status":"approved"}',encoding='utf8')
            change=root/'design_change.json';document=author(dict(path=request.name,sha256=sha256(request)))
            change.write_text(json.dumps(document),encoding='utf8')
            original=(change.read_bytes(),request.read_bytes())
            captured,path,body=read_proposal_request(change)
            self.assertEqual(captured,document);self.assertEqual(path,request)
            self.assertEqual(body,dict(status='approved'))
            self.assertEqual((change.read_bytes(),request.read_bytes()),original)
            self.assertFalse((SCHEMA_DIR/'candidate_proposal.schema.json').exists())

    def test_v1_or_mixed_author_never_reads_request_or_reaches_compilation(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'design_change.json'
            valid=author(dict(path='missing.json',sha256='A'*64))
            mutations=[dict(schema_version=1),dict(schema_version=True),dict(role='design_candidate_proposal'),
                dict(candidate_id='retired'),dict(schema_version=2.0)]
            for mutation in mutations:
                with self.subTest(mutation=mutation):
                    document=dict(valid,**mutation);path.write_text(json.dumps(document),encoding='utf8')
                    with patch('msplatform.inputs.oa_design.sha256') as untouched,self.assertRaises(ContractError):
                        read_proposal_request(path)
                    untouched.assert_not_called()

    def test_exact_fields_and_changed_request_digest_fail_closed(self):
        document=author(dict(path='request.json',sha256='A'*64))
        validate_schema(document,'oa_design_change.schema.json')
        for mutate in ('value','unit','unknown','identity'):
            invalid=copy.deepcopy(document)
            if mutate=='value':invalid['values'][0]['value']=True
            elif mutate=='unit':invalid['values'][0]['unit']=''
            elif mutate=='unknown':invalid['values'][0]['other']=0
            else:invalid['proposal_id']='old-id'
            with self.subTest(mutate=mutate),self.assertRaises(ContractError):
                validate_schema(invalid,'oa_design_change.schema.json')
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);request=root/'request.json';request.write_text('{}',encoding='utf8')
            change=root/'design_change.json';change.write_text(json.dumps(author(dict(path=request.name,sha256='A'*64))),encoding='utf8')
            original=change.read_bytes()
            with self.assertRaisesRegex(ValueError,'request hash differs'):
                read_proposal_request(change)
            self.assertEqual(change.read_bytes(),original)


    def test_science_sources_preserve_both_explicit_root_forms_without_identity_or_discovery(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);checkout=root/'checkout';checkout.mkdir()
            project=checkout/'src/msplatform/components/single_reflection_oa_tof'
            (project/'config').mkdir(parents=True);(project/'config/baseline.json').write_bytes(b'baseline fixture')
            selected=select_oa_design_sources(checkout)
            self.assertEqual(set(selected),{'root','registry','baseline','catalog','envelope','numerics','mode','analysis_contract'})
            self.assertEqual(selected['root'],checkout)
            self.assertEqual(selected['registry'],checkout/'config/project_registry.json')
            self.assertEqual(selected['baseline'],project/'config/baseline.json')
            direct=select_oa_design_sources(project)
            self.assertEqual(direct['root'],project)
            self.assertEqual(direct['registry'],project/'config/project_registry.json')
            for name in set(selected)-{'root','registry'}:
                self.assertEqual(direct[name],selected[name])
            self.assertEqual(selected['mode'],project/'config/modes/current_design.json')
            self.assertEqual(selected['numerics'],project/'config/solver_numerics.json')
            self.assertFalse(selected['mode'].exists())
            self.assertEqual((project/'config/baseline.json').read_bytes(),b'baseline fixture')
            self.assertEqual(OA_DESIGN_PROJECT_ID,'single_reflection_oa_tof_mass_analyzer')
            selected['mode']=root/'caller selection'
            self.assertEqual(select_oa_design_sources(checkout)['mode'],project/'config/modes/current_design.json')

    def test_science_root_requires_explicit_existing_directory_and_old_module_is_absent(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            with self.assertRaises(FileNotFoundError):select_oa_design_sources(root/'missing')
            file=root/'file.json';file.write_text('{}',encoding='utf8')
            with self.assertRaisesRegex(ValueError,'not a directory'):select_oa_design_sources(file)
            self.assertIsNone(importlib.util.find_spec('msplatform.workflows.oa_tof_design.science_paths'))
