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

from msplatform.backends.simion.pa_family_cache import PAFamilyCacheError
import msplatform.backends.simion.pa_family_cache as pa_family_cache

from msplatform.backends.simion.native_corridor_response_bank import (
    NATIVE_RESPONSE_NAMES,
    RAW_NAME,
    RECEIPT_NAME,
    STANDALONE_RESPONSE_NAMES,
    response_bank_filenames,
    verify_response_bank_staging,
    write_response_bank_receipt,
)


PROJECT = Path(__file__).resolve().parents[4] / "src/msplatform/components/multi_reflection_tof"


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
                 str(PROJECT.parents[3] / 'src/msplatform/backends/simion/resources/run_native_corridor_response_bank.ps1'), temporary],
                cwd=PROJECT, capture_output=True, text=True, timeout=30,
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('CORRECTION_REQUEST=PASS', result.stdout)

    def test_frozen_transaction_continuation_rejects_builder_and_verified_changes(self) -> None:
        source = (PROJECT.parents[3] / 'src/msplatform/backends/simion/resources/run_native_corridor_response_bank.ps1').read_text(encoding='utf-8-sig')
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
. ([scriptblock]::Create($commands[0].Extent.Text.Replace('$PSScriptRoot',"'$(Split-Path -Parent $Source)'")))
'''
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            fixture = root / 'fixture.ps1'
            fixture.write_text(script, encoding='utf-8-sig')
            output = root / 'recipe.json'
            result = subprocess.run(['pwsh', '-NoProfile', '-NonInteractive', '-File', str(fixture),
                str(PROJECT.parents[3] / 'src/msplatform/backends/simion/resources/run_native_corridor_response_bank.ps1'), str(PROJECT.parents[3]), str(output)],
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
            state = pa_family_cache.advance_store_pa_family_transaction(ArtifactStore(root / 'store'), fixture_identity, names,
                response_receipt=recipe)
            self.assertEqual(state.action_required, 'build')
            self.assertEqual(recipe['schema_version'], 2)
            self.assertEqual(recipe['source_location'], 'payload')
            old_recipe = dict(recipe, schema_version=1)
            del old_recipe['source_location']
            with self.assertRaisesRegex(PAFamilyCacheError, 'require schema_version 2'):
                pa_family_cache.advance_store_pa_family_transaction(ArtifactStore(root / 'other-store'), fixture_identity, names,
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
            state = pa_family_cache.advance_store_pa_family_transaction(store, fixture_identity, names, response_receipt=recipe)
            transaction_path = state.transaction_directory / 'transaction.json'
            before = transaction_path.read_bytes()
            repeated = pa_family_cache.advance_store_pa_family_transaction(store, fixture_identity, names, response_receipt=recipe)
            self.assertEqual(repeated.action_required, 'build')
            self.assertEqual(transaction_path.read_bytes(), before)
            changed = dict(recipe, exports=recipe['exports'][:-1])
            with self.assertRaisesRegex(PAFamilyCacheError, 'recipe differs'):
                pa_family_cache.advance_store_pa_family_transaction(store, fixture_identity, names, response_receipt=changed)

    def test_response_contract_identity_tracks_canonical_body(self) -> None:
        from msplatform.backends.simion import native_corridor_response_bank as response_bank
        from msplatform.backends.simion.native_corridor_response_bank import (
            derive_response_bank_identity, FROZEN_NAMES,
        )
        from msplatform.backends.simion.pa_family_cache import canonical_pa_family_cache_key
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
            before = derive_response_bank_identity(root, **kwargs)
            contract = Path(response_bank.__file__).resolve().with_name("standalone_pa_response_set.py")
            self.assertEqual(before["builder_identity"]["response_set_contract_sha256"], file_sha256(contract).upper())
            def changed_contract(path):
                return "A" * 64 if Path(path) == contract else file_sha256(path)
            with patch("msplatform.backends.simion.native_corridor_response_bank.file_sha256",
                       side_effect=changed_contract):
                after = derive_response_bank_identity(root, **kwargs)
            self.assertNotEqual(before["builder_identity"]["response_set_contract_sha256"], after["builder_identity"]["response_set_contract_sha256"])
            self.assertNotEqual(canonical_pa_family_cache_key(before), canonical_pa_family_cache_key(after))
            self.assertEqual(before["geometry"], after["geometry"])

    def test_cache_identity_excludes_run_specific_freeze_manifest_hash(self) -> None:
        source = (PROJECT.parents[3] / 'src/msplatform/backends/simion/native_corridor_response_bank.py').read_text(encoding='utf-8-sig')
        self.assertIn('for name in FROZEN_NAMES[:3]', source)
        self.assertNotIn('for name in FROZEN_NAMES\n', source)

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

    def test_runner_exports_before_receipt_and_never_materializes_published_family(self) -> None:
        source = (PROJECT.parents[3] / "src/msplatform/backends/simion/resources" / "run_native_corridor_response_bank.ps1").read_text(encoding="utf-8-sig")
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
        source = (PROJECT.parents[3] / "src/msplatform/backends/simion/resources" / "run_native_corridor_response_bank.ps1").read_text(encoding="utf-8-sig")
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
        self.assertIn("native_corridor_coarse_basis_bank", source)

    def test_private_verifier_requires_eight_native_and_detached_pairs(self) -> None:
        source = (PROJECT.parents[3] / "src/msplatform/backends/simion/resources" / "verify_native_corridor_response_bank.lua").read_text(encoding="utf-8-sig")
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
            (package / 'backends/simion/native_corridor_geometry.py').write_text(
                'import argparse,pathlib\np=argparse.ArgumentParser();p.add_argument("--output",required=True);'
                'a,_=p.parse_known_args();pathlib.Path(a.output).write_bytes(b"INERT-GEM\\n")\n', encoding='utf-8')
            (package / 'backends/simion/native_corridor_freeze.py').write_text(r'''
import argparse,hashlib,json
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('--coarse-generation-manifest',required=True);p.add_argument('--output-directory',required=True)
p.add_argument('--accelerator-component-contract',required=True);p.add_argument('--accelerator-geometry-profile-id',required=True)
a,_=p.parse_known_args();out=Path(a.output_directory);out.mkdir(parents=True,exist_ok=True)
coarse=json.loads(Path(a.coarse_generation_manifest).read_text(encoding='utf-8-sig'))
identity=dict(geometry={},gem={'sha256':hashlib.sha256(b'INERT-GEM\n').hexdigest().upper()},basis_namespace={},mesh=coarse['identity']['mesh'],grid_phase=coarse['identity']['grid_phase'],surface='none',simion_identity={},refine_policy={},builder_identity={})
plan={'role':'mrtof_analyzer_full_flight_native_corridor','response_ids':list(range(1,9)),'family_bytes':80,'native_family_members':10,'peak_additional_bytes':80,'box_project_mm':[0,0,0],'physical_to_local_electrode_id':{str(i):i for i in range(1,9)},'surface_mode':'none'}
recipe={'role':'mrtof_native_corridor_response_recipe','coarse_raw_generation_identity':{'cache_key':coarse['cache_key'],'generation_sha256':coarse['generation_sha256']},'coarse_raw_member':{'name':'mrtof_analyzer.pa#'},'response_recipes':[{'local_id':i,'physical_ids':[i],'scratch_basis_names':[f'mrtof_analyzer.pa{i}']} for i in range(1,9)]}
documents={'native_corridor_identity.json':identity,'native_corridor_plan.json':plan,'native_corridor_response_recipe.json':recipe}
for name,value in documents.items():(out/name).write_text(json.dumps(value,sort_keys=True),encoding='utf-8')
records=[{'name':name,'bytes':(out/name).stat().st_size,'sha256':hashlib.sha256((out/name).read_bytes()).hexdigest().upper()} for name in documents]
oa=Path(a.accelerator_component_contract)
manifest={'role':'mrtof_native_corridor_frozen_inputs','status':'frozen','files':records,'inputs':{'accelerator_geometry_authority':{'geometry_profile_id':a.accelerator_geometry_profile_id,'source_refs':[{'path':str(oa.resolve()),'bytes':oa.stat().st_size,'sha256':hashlib.sha256(oa.read_bytes()).hexdigest().upper()}]}}}
(out/'native_corridor_freeze_manifest.json').write_text(json.dumps(manifest,sort_keys=True),encoding='utf-8')
''', encoding='utf-8')
            calls = root / 'native-calls.txt'
            simion = root / 'inert-simion.ps1'
            simion.write_text(r'''
$nativeArgs=@($args)
Add-Content -LiteralPath (Join-Path $PSScriptRoot 'native-calls.txt') -Value ($nativeArgs-join' ')
if($nativeArgs-contains'gem2pa'){[IO.File]::WriteAllBytes($nativeArgs[-1],[Text.Encoding]::UTF8.GetBytes('INERT-RAW'));return}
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
            accelerator = root / 'accelerator.json';accelerator.write_text('{}\n', encoding='utf-8')
            store = ArtifactStore(root / 'store')
            coarse_source = root / 'coarse-source';coarse_source.mkdir();(coarse_source / 'mrtof_analyzer.pa#').write_bytes(b'COARSE')
            coarse_identity = {'geometry':{},'gem':{},'basis_namespace':{},'mesh':{'mm_per_gu':[1,1,1]},
                'grid_phase':{'analyzer_origin_mm':[0,0,0]},'surface':'none','simion_identity':{},'refine_policy':{},'builder_identity':{}}
            coarse_log = root / 'coarse.log';coarse_log.write_text('COARSE_REOPEN=PASS', encoding='utf-8')
            records = pa_family_cache.pa_family_inventory(coarse_source, ['mrtof_analyzer.pa#'])
            coarse_evidence = root / 'coarse.json';coarse_evidence.write_text(json.dumps({
                'cache_key':pa_family_cache.canonical_pa_family_cache_key(coarse_identity),
                'inventory_sha256':pa_family_cache.canonical_json_sha256(records),'verification_output_path':str(coarse_log)}), encoding='utf-8')
            coarse = pa_family_cache.publish_store_pa_family_cache(store, coarse_identity, coarse_source, ['mrtof_analyzer.pa#'], coarse_evidence)
            script = package / 'backends/simion/resources/run_native_corridor_response_bank.ps1'
            common = [str(script),'-CoarseRawGenerationManifest',str(coarse.generation_directory/'cache_manifest.json'),
                '-AcceleratorComponentContractPath',str(accelerator),'-AcceleratorGeometryProfileId','fixture',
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
            transaction_path, _transaction = pa_family_cache.read_store_pa_family_transaction_by_key(store, bank_summary['cache_key'])
            generation = transaction_path.parent / 'generation'
            manifest = json.loads((generation / 'cache_manifest.json').read_text(encoding='utf-8'))
            from msplatform.backends.simion.native_corridor_response_bank import select_runtime_response_bank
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
