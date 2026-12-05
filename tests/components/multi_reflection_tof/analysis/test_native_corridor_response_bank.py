from __future__ import annotations

from pathlib import Path
import json
import os
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from msplatform.io.file_identity import file_sha256

from msplatform.adapters.simion.pa_identity import PAFamilyCacheError
from msplatform.applications import pa_family_store
from msplatform.adapters.simion import pa_family_records
from msplatform.io.file_identity import canonical_json_sha256
from msplatform.adapters.simion.pa_identity import canonical_pa_family_cache_key

from msplatform.adapters.simion.mr_response_bank import (
    NATIVE_RESPONSE_NAMES,
    RAW_NAME,
    RECEIPT_NAME,
    STANDALONE_RESPONSE_NAMES,
    response_bank_filenames,
    verify_response_bank_staging,
    write_response_bank_receipt,
)


PROJECT = Path(__file__).resolve().parents[4] / "src/msplatform/components/multi_reflection_tof"


def frozen_inputs_at(root):
    """Tiny metadata-only recorded package; never a native field qualification."""
    from msplatform.contracts.mr_corridor_freeze import FROZEN_NAMES
    root.mkdir()
    identity = {key:{} for key in ('geometry','gem','basis_namespace','mesh','grid_phase',
        'simion_identity','refine_policy','builder_identity')}
    identity['surface'] = 'none'
    documents = (identity, {'role':'mrtof_analyzer_full_flight_native_corridor','response_ids':list(range(1,9))},
        {'role':'mrtof_native_corridor_response_recipe','response_recipes':[{'local_id':i} for i in range(1,9)]})
    for name,value in zip(FROZEN_NAMES[:3],documents,strict=True):
        (root/name).write_text(json.dumps(value),encoding='utf-8')
    records = [{'name':name,'bytes':(root/name).stat().st_size,'sha256':file_sha256(root/name)}
               for name in FROZEN_NAMES[:3]]
    (root/FROZEN_NAMES[3]).write_text(json.dumps({'role':'mrtof_native_corridor_frozen_inputs',
        'status':'frozen','files':records}),encoding='utf-8')
    return documents


def rewrite_fixture_recipe(frozen, recipe):
    from msplatform.contracts.mr_corridor_freeze import RECIPE_NAME, MANIFEST_NAME, FROZEN_NAMES
    (frozen/RECIPE_NAME).write_text(json.dumps(recipe),encoding='utf-8')
    manifest = json.loads((frozen/MANIFEST_NAME).read_text(encoding='utf-8'))
    manifest['files'] = [{'name':name,'bytes':(frozen/name).stat().st_size,
        'sha256':file_sha256(frozen/name)} for name in FROZEN_NAMES[:3]]
    (frozen/MANIFEST_NAME).write_text(json.dumps(manifest),encoding='utf-8')


def coarse_identity_inputs_at(root):
    """Current Store metadata over one tiny inert PA; no native reopen qualification."""
    import struct
    from msplatform.storage import ArtifactStore
    from msplatform.adapters.simion.standalone_pa_composition import PaHeader
    from msplatform.inputs.mr_physical_model import read_current_physical_model
    from msplatform.adapters.simion.resources import native_resource_path
    frozen = root/'frozen';frozen_inputs_at(frozen)
    source = root/'raw';source.mkdir()
    name = 'mrtof_analyzer.pa#'
    (source/name).write_bytes(PaHeader(-2,1,20000.,2,2,1,0,1.,1.,1.).pack()+struct.pack('<4d',0.,0.,0.,0.))
    identity = {'geometry':{'role':'inert_software_raw_not_native_qualification'},'gem':{},'basis_namespace':{},
        'mesh':{'mm_per_gu':[1.,1.,1.]},'grid_phase':{'analyzer_origin_mm':[0.,0.,0.]},
        'surface':'none','simion_identity':{},'refine_policy':{},'builder_identity':{}}
    inventory = pa_family_records.pa_family_inventory(source,[name])
    log = root/'inert-reopen.log';log.write_text('INERT FIXTURE; NOT A SOLVER RESULT',encoding='utf-8')
    evidence = root/'inert-reopen.json';evidence.write_text(json.dumps({
        'cache_key':canonical_pa_family_cache_key(identity),'inventory_sha256':canonical_json_sha256(inventory),
        'verification_output_path':str(log)}),encoding='utf-8')
    published = pa_family_store.publish_store_pa_family_cache(ArtifactStore(root/'store'),identity,source,[name],
        evidence,pin_reason='inert coarse identity fixture')
    manifest = published.manifest
    groups = read_current_physical_model(PROJECT/'config/mr_physical_model_v2.json').document['simion']['native_corridor']['response_voltage_groups']
    recipe = {'schema_version':2,'role':'mrtof_native_corridor_response_recipe',
        'coarse_raw_generation_identity':{'cache_key':manifest['cache_key'].lower(),
            'generation_sha256':manifest['generation_sha256'].lower()},
        'coarse_raw_member':dict(manifest['files'][0],sha256=manifest['files'][0]['sha256'].lower()),
        'response_recipes':[{'local_id':i,'physical_ids':group,
            'scratch_basis_names':[f'mrtof_analyzer.pa{value}' for value in group]}
            for i,group in enumerate(groups,1)]}
    rewrite_fixture_recipe(frozen,recipe)
    builder = root/'builder.lua';builder.write_bytes(native_resource_path('build_component_basis.lua').read_bytes())
    executable = root/'solver.bin';executable.write_bytes(b'IDENTITY_ONLY_NOT_EXECUTED')
    return frozen,published.generation_directory/'cache_manifest.json',builder,executable,recipe,manifest


class NativeCorridorResponseBankTest(unittest.TestCase):
    def test_published_correction_request_preserves_frozen_identity_on_retry(self) -> None:
        script = r'''
param($Source,$Root)
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
$ast=[System.Management.Automation.Language.Parser]::ParseFile($Source,[ref]$null,[ref]$null)
$block=$ast.Find({param($n) $n -is [System.Management.Automation.Language.IfStatementAst] -and $n.Extent.Text.StartsWith('if($correctPublication){') -and $n.Extent.Text.Contains('$priorCorrection=')},$true)
if($null-eq$block){throw 'Missing owner correction request block'}
$correctPublication=$true;$CorrectPublishedInventoryMember='bank.pa#';$resultDir=$Root;$continuationOutputs=@()
$capacitySession=[pscustomobject]@{lease_id='new-lease';owner='current-workflow'}
$transaction=[pscustomobject]@{cache_key=('A'*64);owner='cache-owner';generation_sha256=('B'*64);inventory_sha256=('C'*64);
 files=@([pscustomobject]@{name='bank.pa#';sha256=('D'*64)});
 member_recovery=[pscustomobject]@{files=@([pscustomobject]@{name='bank.pa#';sha256=('E'*64)})}}
function Write-RunJson {param($Path,$Depth,$Value) $script:request=$Value}
Invoke-Expression $block.Extent.Text
if($request.sealed_sha256-ne('D'*64)-or$request.retained_sha256-ne('E'*64)){throw 'Wrong retained proof'}
$transaction|Add-Member -NotePropertyName publication_metadata_correction -NotePropertyValue ([pscustomobject]@{request=$request})
$transaction.generation_sha256=('F'*64);$transaction.inventory_sha256=('F'*64);$transaction.files[0].sha256=('E'*64)
$capacitySession.lease_id='retry-lease'
Invoke-Expression $block.Extent.Text
if($request.generation_sha256-ne('B'*64)-or$request.inventory_sha256-ne('C'*64)-or$request.sealed_sha256-ne('D'*64)){throw 'Retry changed original correction identity'}
$CorrectPublishedInventoryMember='other.pa'
try{Invoke-Expression $block.Extent.Text;throw 'Wrong member accepted'}catch{if($_.Exception.Message-notlike'*different member*'){throw}}
Write-Output 'CORRECTION_REQUEST=PASS'
'''
        with TemporaryDirectory() as temporary:
            fixture = Path(temporary) / 'fixture.ps1'
            fixture.write_text(script, encoding='utf-8')
            result = subprocess.run(
                ['pwsh', '-NoProfile', '-File', str(fixture),
                 str(PROJECT.parents[3] / 'src/msplatform/applications/resources/run_native_corridor_response_bank.ps1'), temporary],
                cwd=PROJECT, capture_output=True, text=True, timeout=30,
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('CORRECTION_REQUEST=PASS', result.stdout)

    def test_frozen_transaction_continuation_rejects_builder_and_verified_changes(self) -> None:
        source = (PROJECT.parents[3] / 'src/msplatform/applications/resources/run_native_corridor_response_bank.ps1').read_text(encoding='utf-8-sig')
        function = source.split('function Select-FrozenTransactionIdentity {', 1)[1].split('\nfunction ', 1)[0]
        current = {'builder_identity': {'response_set_contract_sha256': 'B' * 64, 'producer': 'same'}, 'mesh': [0.25]}
        frozen = json.loads(json.dumps(current))
        frozen['builder_identity']['response_set_contract_sha256'] = 'A' * 64
        transaction = {'status': 'building', 'verification': None, 'generation_sha256': None, 'identity': frozen}
        script = 'function Select-FrozenTransactionIdentity {' + function + '\n'
        script += "$ErrorActionPreference='Stop'\n"
        script += "$current='" + json.dumps(current) + "'|ConvertFrom-Json\n"
        script += "$transaction='" + json.dumps(transaction) + "'|ConvertFrom-Json\n"
        script += """
$selected=Select-FrozenTransactionIdentity -CurrentIdentity $current -Transaction $transaction
if($selected.builder_identity.response_set_contract_sha256 -ne ('A'*64)){throw 'Frozen identity lost'}
$transaction.identity.mesh=@(0.5)
$rejected=$false
try { Select-FrozenTransactionIdentity -CurrentIdentity $current -Transaction $transaction } catch {$rejected=$true}
if(-not$rejected){throw 'Mesh change accepted'}
$transaction.identity.mesh=@(0.25)
$transaction.verification=@{status='pass'}
$rejected=$false
try { Select-FrozenTransactionIdentity -CurrentIdentity $current -Transaction $transaction } catch {$rejected=$true}
if(-not$rejected){throw 'Verified transaction accepted'}
$transaction.status='published';$transaction.generation_sha256=('C'*64)
$selected=Select-FrozenTransactionIdentity -CurrentIdentity $current -Transaction $transaction -AllowPublishedReuse
if($selected.builder_identity.response_set_contract_sha256 -ne ('A'*64)){throw 'Published identity mutated'}
$transaction.identity.mesh=@(0.5)
$rejected=$false
try { Select-FrozenTransactionIdentity -CurrentIdentity $current -Transaction $transaction -AllowPublishedReuse } catch {$rejected=$true}
if(-not$rejected){throw 'Published reuse accepted different physics'}
Write-Output 'CONTINUATION_FIXTURE=PASS'
"""
        result = subprocess.run(['pwsh', '-NoProfile', '-NonInteractive', '-Command', script], cwd=PROJECT, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('CONTINUATION_FIXTURE=PASS', result.stdout)

    def test_bank_payload_is_exactly_raw_native_and_detached_response_set(self) -> None:
        from importlib.util import find_spec
        self.assertIsNone(find_spec('msplatform.backends'))
        names = response_bank_filenames()
        self.assertEqual(len(names), 18)
        self.assertEqual(names[0], RAW_NAME)
        self.assertEqual(names[1:9], NATIVE_RESPONSE_NAMES)
        self.assertEqual(names[9:17], STANDALONE_RESPONSE_NAMES)
        self.assertEqual(names[-1], RECEIPT_NAME)
        self.assertNotIn("mrtof_analyzer_corridor.pa0", names)

    def test_runner_recipe_is_current_and_declares_native_sources_in_payload(self) -> None:
        script = r'''
param($Source,$RepoRoot,$Output)
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
$ast=[System.Management.Automation.Language.Parser]::ParseFile($Source,[ref]$null,[ref]$null)
$commands=@($ast.FindAll({param($n) $n -is [System.Management.Automation.Language.CommandAst] -and $n.GetCommandName()-eq'Write-RunJson' -and $n.Extent.Text.Contains('-Path $responseReceiptPath')},$true))
if($commands.Count-ne1){throw 'Expected one actual response recipe writer'}
$responseReceiptPath=$Output
function Write-RunJson {param($Path,$Depth,$Value) $Value|ConvertTo-Json -Depth $Depth|Set-Content -LiteralPath $Path -Encoding utf8}
$simionResources=Join-Path $RepoRoot 'src/msplatform/adapters/simion/resources'
. ([scriptblock]::Create($commands[0].Extent.Text))
'''
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            fixture = root / 'fixture.ps1'
            fixture.write_text(script, encoding='utf-8-sig')
            output = root / 'recipe.json'
            result = subprocess.run(['pwsh', '-NoProfile', '-NonInteractive', '-File', str(fixture),
                str(PROJECT.parents[3] / 'src/msplatform/applications/resources/run_native_corridor_response_bank.ps1'), str(PROJECT.parents[3]), str(output)],
                cwd=PROJECT, capture_output=True, text=True, encoding='utf-8', timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            recipe = json.loads(output.read_text(encoding='utf-8-sig'))
            names = response_bank_filenames()
            for export in recipe['exports']:
                self.assertIn(export['source_name'], names)
                self.assertIn(export['standalone_name'], names)
            fixture_identity = {
                'geometry': {'fixture': True}, 'gem': {'sha256': 'A' * 64},
                'basis_namespace': {'ids': list(range(1, 9))}, 'mesh': [1, 1, 1],
                'grid_phase': [0, 0, 0], 'surface': 'none',
                'simion_identity': {'release': 'fixture'}, 'refine_policy': {'fixture': True},
                'builder_identity': {'sha256': 'B' * 64},
            }
            from msplatform.storage import ArtifactStore
            state = pa_family_store.advance_store_pa_family_transaction(ArtifactStore(root / 'store'), fixture_identity, names,
                response_receipt=recipe)
            self.assertEqual(state.action_required, 'build')
            self.assertEqual(recipe['schema_version'], 2)
            self.assertEqual(recipe['source_location'], 'payload')
            old_recipe = dict(recipe, schema_version=1)
            del old_recipe['source_location']
            with self.assertRaisesRegex(PAFamilyCacheError, 'require schema_version 2'):
                pa_family_store.advance_store_pa_family_transaction(ArtifactStore(root / 'other-store'), fixture_identity, names,
                    response_receipt=old_recipe)

    def test_runner_preserves_registered_recipe_during_explicit_continuation(self) -> None:
        from msplatform.storage import ArtifactStore
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            exporter = root / 'export.lua'
            exporter.write_text('-- fixture', encoding='utf-8')
            names = response_bank_filenames()
            fixture_identity = {
                'geometry': {'fixture': True}, 'gem': {'sha256': 'A' * 64},
                'basis_namespace': {'ids': list(range(1, 9))}, 'mesh': [1, 1, 1],
                'grid_phase': [0, 0, 0], 'surface': 'none',
                'simion_identity': {'release': 'fixture'}, 'refine_policy': {'fixture': True},
                'builder_identity': {'sha256': 'B' * 64},
            }
            recipe = {'schema_version': 2, 'source_location': 'payload', 'receipt_name': RECEIPT_NAME,
                'exporter_path': str(exporter), 'exports': [dict(response_id=i,
                    source_name=NATIVE_RESPONSE_NAMES[i-1], standalone_name=STANDALONE_RESPONSE_NAMES[i-1])
                    for i in range(1, 9)]}
            store = ArtifactStore(root / 'store')
            state = pa_family_store.advance_store_pa_family_transaction(store, fixture_identity, names, response_receipt=recipe)
            transaction_path = state.transaction_directory / 'transaction.json'
            before = transaction_path.read_bytes()
            repeated = pa_family_store.advance_store_pa_family_transaction(store, fixture_identity, names, response_receipt=recipe)
            self.assertEqual(repeated.action_required, 'build')
            self.assertEqual(transaction_path.read_bytes(), before)
            changed = dict(recipe, exports=recipe['exports'][:-1])
            with self.assertRaisesRegex(PAFamilyCacheError, 'recipe differs'):
                pa_family_store.advance_store_pa_family_transaction(store, fixture_identity, names, response_receipt=changed)

    def test_response_contract_identity_tracks_canonical_body(self) -> None:
        from msplatform.adapters.simion import mr_response_bank as response_bank
        from msplatform.applications.mr_response_bank_worker import prepare_response_bank_identity
        from msplatform.contracts.mr_corridor_freeze import FROZEN_NAMES
        from msplatform.adapters.simion.pa_identity import canonical_pa_family_cache_key
        with TemporaryDirectory() as directory:
            root = Path(directory)
            values = {"geometry": {}, "gem": {}, "basis_namespace": {}, "mesh": {},
                      "grid_phase": {}, "surface": "none", "simion_identity": {},
                      "refine_policy": {}, "builder_identity": {}}
            documents = [values, {"role": "mrtof_analyzer_full_flight_native_corridor", "response_ids": list(range(1, 9))},
                         {"role": "mrtof_native_corridor_response_recipe",
                          "response_recipes": [{"local_id": i} for i in range(1, 9)]}]
            for name, document in zip(FROZEN_NAMES[:3], documents):
                (root / name).write_text(json.dumps(document), encoding="utf-8")
            records = [{"name": name, "bytes": (root / name).stat().st_size,
                        "sha256": file_sha256(root / name)} for name in FROZEN_NAMES[:3]]
            (root / FROZEN_NAMES[3]).write_text(json.dumps({"role": "mrtof_native_corridor_frozen_inputs",
                                                       "status": "frozen", "files": records}), encoding="utf-8")
            kwargs = {"simion_executable": Path(__file__), "simion_release": "identity-only inert fixture"}
            before = prepare_response_bank_identity(root, **kwargs)
            contract = Path(response_bank.standalone_pa_response_set.__file__).resolve()
            self.assertEqual(before["builder_identity"]["response_set_contract_sha256"], file_sha256(contract).upper())
            from msplatform.applications import mr_response_bank_worker as worker
            from msplatform.results import mr_corridor_inputs as reader
            for key,source in (('frozen_input_reader_sha256',Path(reader.__file__).resolve()),
                               ('response_bank_worker_sha256',Path(worker.__file__).resolve()),
                               ('legacy_private_worker_sha256',Path(worker.__file__).resolve().with_name('resources') /
                                'run_native_corridor_qualification.ps1')):
                self.assertEqual(before['builder_identity'][key],file_sha256(source).upper())
                def changed_admission(path):
                    return 'A'*64 if Path(path)==source else file_sha256(path)
                with patch.object(worker,'file_sha256',side_effect=changed_admission):
                    mutated = prepare_response_bank_identity(root,**kwargs)
                self.assertNotEqual(canonical_pa_family_cache_key(before),canonical_pa_family_cache_key(mutated))
                self.assertEqual(before['geometry'],mutated['geometry'])

            def changed_contract(path):
                return "A" * 64 if Path(path) == contract else file_sha256(path)
            with patch("msplatform.adapters.simion.mr_response_bank.file_sha256",
                       side_effect=changed_contract):
                after = prepare_response_bank_identity(root, **kwargs)
            self.assertNotEqual(before["builder_identity"]["response_set_contract_sha256"], after["builder_identity"]["response_set_contract_sha256"])
            self.assertNotEqual(canonical_pa_family_cache_key(before), canonical_pa_family_cache_key(after))
            self.assertEqual(before["geometry"], after["geometry"])

    def test_cache_identity_excludes_run_specific_freeze_manifest_hash(self) -> None:
        source = (PROJECT.parents[3] / 'src/msplatform/results/mr_corridor_inputs.py').read_text(encoding='utf-8-sig')
        self.assertIn('set(_freeze.FROZEN_NAMES[:3])', source)
        self.assertNotIn('for name in _freeze.FROZEN_NAMES\n', source)

    def test_private_receipt_selects_only_detached_runtime_inputs(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name in (RAW_NAME, *NATIVE_RESPONSE_NAMES, *STANDALONE_RESPONSE_NAMES):
                (root / name).write_bytes(("fixture-" + name).encode("ascii"))
            receipt = write_response_bank_receipt(root)
            self.assertEqual(receipt["schema_version"], 2)
            self.assertEqual(len(receipt["responses"]), 8)
            result = verify_response_bank_staging(root)
        self.assertEqual(result, {
            "role": "mrtof_native_corridor_response_bank_staging",
            "status": "pass",
            "responses": 8,
        })

    def test_small_frozen_reader_uses_same_verified_bytes_and_refuses_tamper(self):
        from msplatform.contracts.mr_corridor_freeze import FROZEN_NAMES
        from msplatform.results.mr_corridor_inputs import read_frozen_corridor_inputs
        with TemporaryDirectory() as temporary:
            root = Path(temporary)/'frozen'
            documents = frozen_inputs_at(root)
            before = {name:(root/name).read_bytes() for name in FROZEN_NAMES}
            original_read = Path.read_bytes
            reads = []
            def observed_read(path):
                reads.append(path.name)
                return original_read(path)
            with patch.object(Path,'read_bytes',observed_read):
                identity,plan,recipe,hashes = read_frozen_corridor_inputs(root)
            self.assertEqual((identity,plan,recipe),documents)
            self.assertEqual(sorted(reads),sorted(FROZEN_NAMES))
            self.assertEqual(hashes,{name:file_sha256(root/name).upper() for name in FROZEN_NAMES[:3]})
            self.assertEqual(before,{name:(root/name).read_bytes() for name in FROZEN_NAMES})
            missing = root / FROZEN_NAMES[1]
            missing.unlink()
            with self.assertRaisesRegex(ValueError, 'frozen input inventory differs'):
                read_frozen_corridor_inputs(root)
            missing.write_bytes(before[missing.name])
            (root/FROZEN_NAMES[1]).write_bytes(b'{}')
            with self.assertRaisesRegex(ValueError,'frozen input identity differs'):
                read_frozen_corridor_inputs(root)
            (root/FROZEN_NAMES[1]).write_bytes(before[FROZEN_NAMES[1]])
            manifest = json.loads(before[FROZEN_NAMES[3]])
            manifest['files'].append(manifest['files'][0])
            (root/FROZEN_NAMES[3]).write_text(json.dumps(manifest),encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'manifest inventory differs'):
                read_frozen_corridor_inputs(root)

    def test_private_identity_worker_refuses_source_aliases_before_writing(self):
        from msplatform.contracts.mr_corridor_freeze import FROZEN_NAMES
        from msplatform.applications.mr_response_bank_worker import require_identity_output_disjoint
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            frozen = root/'frozen';frozen_inputs_at(frozen)
            executable = root/'solver.bin';executable.write_bytes(b'IDENTITY_ONLY_NOT_EXECUTED')
            inputs = [*(frozen/name for name in FROZEN_NAMES),executable]
            original = {path:path.read_bytes() for path in inputs}
            for path in inputs:
                with self.subTest(path=path),self.assertRaisesRegex(ValueError,'output aliases an input'):
                    require_identity_output_disjoint(path,frozen,executable)
            link = root/'program-hard-link.bin';os.link(executable,link)
            arguments = [sys.executable,'-I','-B','-m','msplatform.applications.mr_response_bank_worker',
                '--frozen-input-directory',str(frozen),'--simion-executable',str(executable),
                '--simion-release','identity-only software fixture']
            for output in (frozen/FROZEN_NAMES[0],link):
                child = subprocess.run([*arguments,'--output',str(output)],cwd=root,
                    capture_output=True,text=True,encoding='utf-8',timeout=30)
                self.assertNotEqual(child.returncode,0,child.stdout+child.stderr)
                self.assertIn('output aliases an input',child.stderr)
                self.assertEqual(original,{path:path.read_bytes() for path in inputs})
            output = root/'identity.json'
            child = subprocess.run([*arguments,'--output',str(output)],cwd=root,
                capture_output=True,text=True,encoding='utf-8',timeout=30)
            self.assertEqual(child.returncode,0,child.stdout+child.stderr)
            identity = json.loads(output.read_text(encoding='utf-8'))
            self.assertEqual(identity['basis_namespace']['response_ids'],list(range(1,9)))
            self.assertEqual(output.read_bytes(),(json.dumps(identity,ensure_ascii=False,indent=2,sort_keys=True)+'\n').encode('utf-8'))
            self.assertEqual(original,{path:path.read_bytes() for path in inputs})

    def test_detached_physical_pa_bytes_and_historical_receipts_are_cold_read_only(self):
        import struct
        from msplatform.adapters.simion.standalone_pa_composition import PaHeader, validate_standalone_pa_payload
        from msplatform.adapters.simion.mr_response_bank import select_runtime_response_bank
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            bank = root/'bank';bank.mkdir()
            header = PaHeader(-2,1,20000.,2,2,1,0,.25,.2,.2).pack()
            (bank/RAW_NAME).write_bytes(header+struct.pack('<4d',0.,0.,0.,0.))
            for index,(native,standalone) in enumerate(zip(NATIVE_RESPONSE_NAMES,STANDALONE_RESPONSE_NAMES,strict=True),1):
                payload = header+struct.pack('<4d',index*.1,-index*.2,index*.3,index*.4)
                (bank/native).write_bytes(payload);(bank/standalone).write_bytes(payload)
            original = {path.name:path.read_bytes() for path in bank.iterdir()}
            prefix = [sys.executable,'-I','-B','-m','msplatform.applications.mr_response_bank_worker']
            for arm in ('--write-receipt-directory','--verify-staging-directory'):
                child = subprocess.run([*prefix,arm,str(bank)],cwd=root,capture_output=True,
                    text=True,encoding='utf-8',timeout=30)
                self.assertEqual(child.returncode,0,child.stdout+child.stderr)
            def manifest():
                return {'schema_version':3,'files':[{'name':path.name,'bytes':path.stat().st_size,
                    'sha256':file_sha256(path)} for path in bank.iterdir()]}
            selected = select_runtime_response_bank(bank,manifest())
            self.assertEqual([row['name'] for row in selected],list(STANDALONE_RESPONSE_NAMES))
            for name in STANDALONE_RESPONSE_NAMES:
                self.assertEqual(validate_standalone_pa_payload(bank/name)['validated_nodes'],4)
            self.assertEqual(original,{name:(bank/name).read_bytes() for name in original})
            receipt_path = bank/RECEIPT_NAME
            receipt = json.loads(receipt_path.read_text(encoding='utf-8'))
            receipt['schema_version'] = 1
            receipt_path.write_text(json.dumps(receipt),encoding='utf-8')
            historical_bytes = receipt_path.read_bytes()
            self.assertEqual(select_runtime_response_bank(bank,manifest()),selected)
            self.assertEqual(receipt_path.read_bytes(),historical_bytes)
            self.assertEqual(original,{name:(bank/name).read_bytes() for name in original})
            damaged = bank/STANDALONE_RESPONSE_NAMES[0]
            damaged.write_bytes(damaged.read_bytes()+b'corrupt')
            child = subprocess.run([*prefix,'--verify-staging-directory',str(bank)],cwd=root,
                capture_output=True,text=True,encoding='utf-8',timeout=30)
            self.assertNotEqual(child.returncode,0)
            self.assertIn('standalone response 1 is not exactly covered by manifest',child.stderr)

    def test_coarse_identity_uses_current_store_records_without_payload_reread(self):
        from msplatform.applications.mr_coarse_basis_identity import prepare_identity
        from msplatform.contracts.mr_corridor_freeze import RECIPE_NAME,FROZEN_NAMES
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            frozen,manifest,builder,executable,recipe,records = coarse_identity_inputs_at(root)
            paths = [*(frozen/name for name in FROZEN_NAMES),manifest,builder,executable,
                *(manifest.parent/row['name'] for row in records['files'])]
            original = {path:path.read_bytes() for path in paths}
            with patch.object(pa_family_records,'_verify_payload_record',side_effect=AssertionError('no large PA reread')):
                identity,names = prepare_identity(frozen/RECIPE_NAME,manifest,builder,executable,'SIMION 2020')
            self.assertEqual(identity['basis_namespace']['basis_voltage_v'],10000.)
            expected = sorted({value for row in recipe['response_recipes'] for value in row['physical_ids']})
            self.assertEqual(identity['basis_namespace']['physical_ids'],expected)
            self.assertEqual(names,tuple(f'mrtof_analyzer.pa{value}' for value in expected))
            self.assertEqual(identity['mesh'],records['identity']['mesh'])
            self.assertEqual(identity['grid_phase'],records['identity']['grid_phase'])
            self.assertEqual(identity['geometry']['coarse_raw']['member'],records['files'][0])
            self.assertEqual(original,{path:path.read_bytes() for path in paths})

    def test_coarse_identity_worker_outside_checkout_rejects_archive_foreign_and_alias(self):
        from importlib.util import find_spec
        from msplatform.contracts.mr_corridor_freeze import RECIPE_NAME,FROZEN_NAMES
        self.assertIsNone(find_spec('msplatform.backends'))
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            frozen,manifest,builder,executable,recipe,records = coarse_identity_inputs_at(root)
            outside = root/'outside';outside.mkdir()
            output = root/'coarse-identity.json'
            args = [sys.executable,'-I','-B','-m','msplatform.applications.mr_coarse_basis_identity',
                '--recipe',str(frozen/RECIPE_NAME),'--coarse-manifest',str(manifest),'--builder',str(builder),
                '--simion-executable',str(executable),'--simion-release','SIMION 2020']
            original = {path:path.read_bytes() for path in [*(frozen/name for name in FROZEN_NAMES),manifest,builder,executable,
                *(manifest.parent/row['name'] for row in records['files'])]}
            child = subprocess.run([*args,'--output',str(output)],cwd=outside,capture_output=True,
                text=True,encoding='utf-8',timeout=30)
            self.assertEqual(child.returncode,0,child.stdout+child.stderr)
            document = json.loads(output.read_text(encoding='utf-8'))
            self.assertEqual(output.read_bytes(),(json.dumps(document,indent=2,sort_keys=True)+'\n').encode())
            self.assertEqual(json.loads(child.stdout)['identity'],str(output.resolve()))
            self.assertEqual(original,{path:path.read_bytes() for path in original})
            link = root/'builder-link.lua';os.link(builder,link)
            alias = subprocess.run([*args,'--output',str(link)],cwd=outside,capture_output=True,
                text=True,encoding='utf-8',timeout=30)
            self.assertNotEqual(alias.returncode,0)
            self.assertIn('aliases an input',alias.stderr)
            self.assertEqual(original,{path:path.read_bytes() for path in original})
            raw_output = manifest.parent/records['files'][0]['name']
            child = subprocess.run([*args,'--output',str(raw_output)],cwd=outside,capture_output=True,
                text=True,encoding='utf-8',timeout=30)
            self.assertNotEqual(child.returncode,0)
            self.assertIn('immutable input directory',child.stderr)
            self.assertEqual(original,{path:path.read_bytes() for path in original})
            foreign = json.loads(json.dumps(recipe))
            foreign['coarse_raw_generation_identity']['generation_sha256'] = 'F'*64
            rewrite_fixture_recipe(frozen,foreign)
            rejected = root/'foreign-identity.json'
            child = subprocess.run([*args,'--output',str(rejected)],cwd=outside,capture_output=True,
                text=True,encoding='utf-8',timeout=30)
            self.assertNotEqual(child.returncode,0)
            self.assertIn('recipe generation differs',child.stderr)
            self.assertFalse(rejected.exists())
            rewrite_fixture_recipe(frozen,recipe)
            archive = root/'archive';archive.mkdir()
            archived_manifest = archive/'cache_manifest.json'
            archived_manifest.write_text(json.dumps(dict(records,schema_version=1)),encoding='utf-8')
            bad_args = args.copy();bad_args[bad_args.index('--coarse-manifest')+1] = str(archived_manifest)
            rejected = root/'archive-identity.json'
            child = subprocess.run([*bad_args,'--output',str(rejected)],cwd=outside,capture_output=True,
                text=True,encoding='utf-8',timeout=30)
            self.assertNotEqual(child.returncode,0)
            self.assertIn('current Store generation',child.stderr)
            self.assertFalse(rejected.exists())
            self.assertEqual(original,{path:path.read_bytes() for path in original})
            retired = subprocess.run([sys.executable,'-I','-B','-m',
                'msplatform.backends.simion.native_corridor_coarse_basis_bank'],cwd=outside,
                capture_output=True,text=True,encoding='utf-8',timeout=30)
            self.assertNotEqual(retired.returncode,0)
            self.assertIn('No module named',retired.stderr)

    def test_runner_exports_before_receipt_and_never_materializes_published_family(self) -> None:
        source = (PROJECT.parents[3] / "src/msplatform/applications/resources" / "run_native_corridor_response_bank.ps1").read_text(encoding="utf-8-sig")
        self.assertIn("$bankModule='msplatform.applications.mr_response_bank_worker'",source)
        self.assertIn("-InternalResponseId $ResponseId", source)
        self.assertIn("native_corridor_response_{0:D2}.log", source)
        self.assertIn("Tee-Object -FilePath $responseLog", source)
        self.assertNotIn("nativeCorridorDispatchArtifacts", source)
        self.assertIn("Current corridor compiler output differs from the frozen native geometry identity", source)
        self.assertIn("export_standalone_pa.lua", source)
        self.assertIn("--write-receipt-directory", source)
        self.assertLess(source.index("export_standalone_pa.lua"), source.index("--write-receipt-directory"))
        self.assertIn("detached_standalone_responses_only", source)
        self.assertIn("run-response-bank", source)
        self.assertIn("Write-RunJson -Path $summary", source)
        self.assertNotIn("Write-VerifiedRunManifest", source)
        self.assertNotIn("materialize_pa_family_cache", source)
        self.assertNotIn("mrtof_analyzer_corridor.pa0", source)
        self.assertNotIn("run_analyzer_local_pa_family", source)

    def test_runner_republishes_frozen_inputs_inside_its_pre_registered_run(self) -> None:
        source = (PROJECT.parents[3] / "src/msplatform/applications/resources" / "run_native_corridor_response_bank.ps1").read_text(encoding="utf-8-sig")
        self.assertIn("function New-ManagedFrozenInputs", source)
        self.assertIn("--output-directory',$destination,'--run-config',[string]$Package.run_config", source)
        self.assertIn("$managedFrozen=New-ManagedFrozenInputs -Package $package", source)
        self.assertIn("$managedPackage=Get-Content -LiteralPath $PackagePath", source)
        self.assertLess(source.index("$managedPackage=Get-Content -LiteralPath $PackagePath"), source.index("$managedFrozen=New-ManagedFrozenInputs"))
        self.assertIn("native_corridor_freeze_manifest=$freezeManifest", source)
        self.assertIn("coarse_raw_generation_manifest=$directCoarseManifest", source)
        self.assertIn("Provide exactly one frozen input directory or coarse raw generation manifest", source)
        self.assertNotIn("--source-generation-manifest", source)
        self.assertIn("-InternalCoarseBasisDirectory $CoarseBasisDirectory", source)
        self.assertIn("-WorkspaceRoot $workspaceRoot", source)
        self.assertIn("-ArtifactRoot $artifactRoot", source)
        self.assertIn("$coarseBasisDirectory=[string]$coarseBank.directory", source)
        self.assertIn("Ensure-CoarseBasisBank", source)
        self.assertIn("msplatform.applications.mr_coarse_basis_identity", source)

    def test_private_verifier_requires_eight_native_and_detached_pairs(self) -> None:
        source = (PROJECT.parents[3] / "src/msplatform/adapters/simion/resources" / "verify_native_corridor_response_bank.lua").read_text(encoding="utf-8-sig")
        self.assertIn("eight native/detached response pairs are required", source)
        self.assertIn("detached response node differs", source)
        self.assertIn("detached_runtime_only=true", source)
        self.assertNotIn("current_generation", source)


@unittest.skipUnless(shutil.which('pwsh'), 'PowerShell Core 7 is required')
class ResponseBankStoreVerticalTests(unittest.TestCase):
    def test_real_powershell_response_bank_builds_and_reuses_store_assets(self):
        from msplatform.storage import ArtifactStore
        repository = PROJECT.parents[3]
        with TemporaryDirectory(prefix='response_bank_store_vertical_') as temporary:
            root = Path(temporary)
            venv = root / 'venv'
            subprocess.run([sys.executable, '-m', 'venv', '--without-pip', '--system-site-packages', str(venv)],
                           cwd=root, check=True, capture_output=True, text=True, timeout=60)
            python = venv / 'Scripts/python.exe'
            package = venv / 'Lib/site-packages/msplatform'
            shutil.copytree(repository / 'src/msplatform', package, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
            calls = root / 'native-calls.txt'
            simion = root / 'inert-simion.ps1'
            simion.write_text(r'''
$nativeArgs=@($args)
Add-Content -LiteralPath (Join-Path $PSScriptRoot 'native-calls.txt') -Value ($nativeArgs-join' ')
if($nativeArgs-contains'gem2pa'){
$nativeOutput=[string]$nativeArgs[-1]
[IO.File]::WriteAllBytes($nativeOutput,[Text.Encoding]::UTF8.GetBytes('INERT-RAW'))
$surfaceOutput=$nativeOutput-replace'\.pa#$','.pa-surf'
[IO.File]::WriteAllBytes($surfaceOutput,[Text.Encoding]::UTF8.GetBytes('INERT-SURFACE'))
return
}
$index=[Array]::IndexOf($nativeArgs,'lua');if($index-lt0){return}
$scriptName=Split-Path -Leaf $nativeArgs[$index+1];$rest=@($nativeArgs[($index+2)..($nativeArgs.Count-1)])
Write-Output "INERT_LUA=$scriptName"
if($scriptName-eq'assemble_native_fast_adjust_family.lua'){[IO.File]::WriteAllBytes($rest[2],[Text.Encoding]::UTF8.GetBytes('CONTROLLER'))}
elseif($scriptName-eq'build_component_basis.lua'){$raw=$rest[0];foreach($value in $rest[1]-split','){Set-Content -LiteralPath (Join-Path (Split-Path -Parent $raw) "mrtof_analyzer.pa$value") -Value "BASIS-$value" -NoNewline}}
elseif($scriptName-eq'build_dirichlet_patch_basis.lua'){Set-Content -LiteralPath $rest[0] -Value 'NATIVE-RESPONSE' -NoNewline}
elseif($scriptName-eq'export_standalone_pa.lua'){Set-Content -LiteralPath $rest[1] -Value 'DETACHED-RESPONSE' -NoNewline}
elseif($scriptName-eq'verify_native_corridor_response_bank.lua'){Write-Output 'MRTOF_NATIVE_CORRIDOR_RESPONSE_BANK_VERIFY=PASS responses=8 detached_runtime_only=true'}
elseif($scriptName-eq'verify_native_corridor_family.lua'){Write-Output 'MRTOF_NATIVE_CORRIDOR_FAMILY_VERIFY=PASS members=pa0..pa8 fast_adjust=verified'}
''', encoding='utf-8')
            accelerator = repository / 'src/msplatform/components/orthogonal_accelerator/component_contract.json'
            accelerator_profile = 'closed_two_zone_compact_mr_axial_r3_gap1_4mm'
            store = ArtifactStore(root / 'store')
            coarse_source = root / 'coarse-source';coarse_source.mkdir();(coarse_source / 'mrtof_analyzer.pa#').write_bytes(b'COARSE')
            coarse_identity = {'geometry':{},'gem':{},'basis_namespace':{},'mesh':{'mm_per_gu':[1,1,1]},
                'grid_phase':{'analyzer_origin_mm':[0,0,0]},'surface':'none','simion_identity':{},'refine_policy':{},'builder_identity':{}}
            coarse_log = root / 'coarse.log';coarse_log.write_text('COARSE_REOPEN=PASS', encoding='utf-8')
            records = pa_family_records.pa_family_inventory(coarse_source, ['mrtof_analyzer.pa#'])
            coarse_evidence = root / 'coarse.json';coarse_evidence.write_text(json.dumps({
                'cache_key':canonical_pa_family_cache_key(coarse_identity),
                'inventory_sha256':canonical_json_sha256(records),'verification_output_path':str(coarse_log)}), encoding='utf-8')
            coarse = pa_family_store.publish_store_pa_family_cache(store, coarse_identity, coarse_source, ['mrtof_analyzer.pa#'], coarse_evidence)
            script = package / 'applications/resources/run_native_corridor_response_bank.ps1'
            common = [str(script),'-CoarseRawGenerationManifest',str(coarse.generation_directory/'cache_manifest.json'),
                '-AcceleratorComponentContractPath',str(accelerator),'-AcceleratorGeometryProfileId',accelerator_profile,
                '-WorkspaceRoot',str(root),'-ArtifactRoot',str(root/'payload'),'-StoreRoot',str(root/'store'),
                '-PythonExe',str(python),'-SimionExe',str(simion)]
            environment = dict(os.environ);environment['MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH'] = str(root/'host.sqlite3');environment['SIMULATION_COMPLETION_SOUND']='off'
            first = subprocess.run([shutil.which('pwsh') or 'pwsh','-NoProfile','-NonInteractive','-File',*common,
                '-RunId','20261129_100000__build__simion__response-store-first'],cwd=root,env=environment,
                capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=300,check=False)
            diagnostics = '\n'.join(path.read_text(encoding='utf-8', errors='replace') for path in (root/'store').rglob('operation_0001.stderr.log'))
            self.assertEqual(first.returncode,0,first.stdout+first.stderr+diagnostics)
            native_calls = calls.read_text(encoding='utf-8')
            self.assertEqual(native_calls.count('build_dirichlet_patch_basis.lua'),8)
            self.assertEqual(native_calls.count('export_standalone_pa.lua'),8)
            summaries = [json.loads(path.read_text(encoding='utf-8')) for path in (root/'store').rglob('summary.json')]
            bank_summary = next(row for row in summaries if row.get('role') == 'mrtof_native_corridor_detached_response_bank')
            transaction_path, _transaction = pa_family_store.read_store_pa_family_transaction_by_key(store, bank_summary['cache_key'])
            generation = transaction_path.parent / 'generation'
            manifest = json.loads((generation / 'cache_manifest.json').read_text(encoding='utf-8'))
            from msplatform.adapters.simion.mr_response_bank import select_runtime_response_bank
            selected = select_runtime_response_bank(generation, manifest)
            self.assertEqual(len(selected),8)
            self.assertTrue(all(row['name'].endswith('.pa') and '.response' in row['name'] for row in selected))
            second = subprocess.run([shutil.which('pwsh') or 'pwsh','-NoProfile','-NonInteractive','-File',*common,
                '-TransactionCacheKey',bank_summary['cache_key'],'-RunId','20261129_100001__build__simion__response-store-second'],
                cwd=root,env=environment,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=180,check=False)
            self.assertEqual(second.returncode,0,second.stdout+second.stderr)
            self.assertEqual(calls.read_text(encoding='utf-8'),native_calls)
            summaries = [json.loads(path.read_text(encoding='utf-8')) for path in (root/'store').rglob('summary.json')]
            reused = [row for row in summaries if row.get('role') == 'mrtof_native_corridor_detached_response_bank' and row.get('published_bank_reused')]
            self.assertEqual(len(reused),1)
            self.assertEqual(reused[0]['cache_key'],bank_summary['cache_key'])


if __name__ == "__main__":
    unittest.main()
