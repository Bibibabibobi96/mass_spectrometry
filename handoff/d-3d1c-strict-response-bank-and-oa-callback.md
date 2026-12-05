# D-r4: strict MR response bank and OA–MR inert regression

Exact source base 3d1c17f3657eaced5b3f7f07d58dbe59faba81f0. Carrier only, never merge this branch. These source-only patches affect disjoint paths and pass exact combined apply-check. No proprietary solve, no full gate, no historical data included.

1. MR response bank now creates/resumes only from the current sealed coarse manifest and explicit OA contract/profile. The old frozen-input directory cannot launch a new response bank. Separate qualification and historical readers unchanged. Production net -28 lines; four real inert focused tests pass. Raw patch SHA256 b900c0b0ee23fc48a30dfeee508cfee6405002a48fb768b29445ba1a7e12b521.

```diff
--- a/src/msplatform/applications/native_pa_stages.py
+++ b/src/msplatform/applications/native_pa_stages.py
@@ -108,6 +108,12 @@
     artifact_root = Path(parameters['ArtifactRoot'])
     package_root = Path(__file__).resolve().parents[1]
     qualification = kind == 'native_corridor_pa_family_qualification'
+    if not qualification:
+        if 'FrozenInputDirectory' in parameters:
+            raise ValueError('response bank does not accept a frozen input directory')
+        required = ('CoarseRawGenerationManifest', 'AcceleratorComponentContractPath', 'AcceleratorGeometryProfileId')
+        if any(not isinstance(parameters.get(name), str) or not parameters[name].strip() for name in required):
+            raise ValueError('response bank requires an explicit coarse raw generation manifest, OA component contract and geometry profile')
     qualification_script = package_root / 'applications/resources/run_native_corridor_qualification.ps1'
     script = qualification_script if qualification else (
         package_root / 'applications/resources/run_native_corridor_response_bank.ps1'
@@ -127,9 +133,11 @@
         else package_root / 'components/multi_reflection_tof/config/mr_physical_model_v2.json'
     )
     author = mr_physical_model.read_current_physical_model(author_path)
-    frozen = parameters.get('FrozenInputDirectory', '')
     explicit_coarse = None
-    if frozen:
+    if qualification:
+        frozen = parameters.get('FrozenInputDirectory')
+        if not frozen:
+            raise ValueError('corridor qualification requires a current frozen input directory')
         frozen_root = Path(frozen).resolve(strict=True)
         paths.update(frozen_root / name for name in FROZEN_NAMES)
         mr_corridor_preparation.require_frozen_physical_model(
@@ -139,14 +147,12 @@
         generation_identity = recipe['coarse_raw_generation_identity']
         committed = 4 * int(plan['family_bytes']) + 1048576
     else:
-        if qualification:
-            raise ValueError('corridor qualification requires a current frozen input directory')
         explicit_coarse = Path(parameters['CoarseRawGenerationManifest']).resolve(strict=True)
         generation_identity = json.loads(explicit_coarse.read_text(encoding='utf-8-sig'))
     operation = 'run-corridor-qualification' if qualification else 'run-response-bank'
     native_resources = package_root / 'adapters/simion/resources'
     paths.add(native_resources / 'run_gem2pa.ps1')
-    if qualification or frozen:
+    if qualification:
         paths.update(native_resources / name for name in (
             'build_dirichlet_patch_basis.lua', 'assemble_native_fast_adjust_family.lua',
             'verify_native_corridor_family.lua',
--- a/src/msplatform/applications/resources/run_native_corridor_response_bank.ps1
+++ b/src/msplatform/applications/resources/run_native_corridor_response_bank.ps1
@@ -2,7 +2,6 @@
 param(
   [string]$AcceleratorComponentContractPath='',
   [string]$AcceleratorGeometryProfileId='',
-  [string]$FrozenInputDirectory='',
   [string]$CoarseRawGenerationManifest='',
   [ValidatePattern('^[0-9A-Fa-f]{64}$')][string]$TransactionCacheKey='',
   [string[]]$RecoverMembers=@(),
@@ -30,9 +29,10 @@
 $storeRoot=$ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($StoreRoot)
 $python=[IO.Path]::GetFullPath($PythonExe)
 $simion=if($SimionExe){[IO.Path]::GetFullPath($SimionExe)}else{Join-Path $env:ProgramFiles 'SIMION-2020\simion.exe'}
-$legacyFrozen=if($FrozenInputDirectory){(Resolve-Path -LiteralPath $FrozenInputDirectory).Path}else{''}
-$directCoarseManifest=if($CoarseRawGenerationManifest){(Resolve-Path -LiteralPath $CoarseRawGenerationManifest).Path}else{''}
-if(([string]::IsNullOrWhiteSpace($legacyFrozen))-eq([string]::IsNullOrWhiteSpace($directCoarseManifest))){throw 'Provide exactly one frozen input directory or coarse raw generation manifest.'}
+if(-not$CoarseRawGenerationManifest-or-not$AcceleratorComponentContractPath-or-not$AcceleratorGeometryProfileId){
+  throw 'Response bank requires an explicit coarse raw generation manifest, OA component contract and geometry profile.'
+}
+$directCoarseManifest=(Resolve-Path -LiteralPath $CoarseRawGenerationManifest).Path
 $bankModule='msplatform.applications.mr_response_bank_worker'
 $bankMembers=@('mrtof_analyzer_corridor.pa#')+@(1..8|ForEach-Object{'mrtof_analyzer_corridor.pa{0}'-f$_})+@(1..8|ForEach-Object{'mrtof_analyzer_corridor.response{0}.pa'-f$_})+@('mrtof_analyzer_corridor.standalone_responses.json')
 $pinReason='MR-TOF detached native-corridor response bank required to construct private Fast Adjust execution families'
@@ -113,52 +113,20 @@
   return ((@(Invoke-ProjectPython -Arguments $arguments)-join"`n")|ConvertFrom-Json -Depth 40)
 }
 
-function Get-FrozenInputGenerationManifests {
-  param([Parameter(Mandatory)][string]$FrozenDirectory)
-  $recipePath=Join-Path $FrozenDirectory 'native_corridor_response_recipe.json'
-  $manifestPath=Join-Path $FrozenDirectory 'native_corridor_freeze_manifest.json'
-  foreach($path in @($recipePath,$manifestPath, (Join-Path $FrozenDirectory 'native_corridor_plan.json'), (Join-Path $FrozenDirectory 'native_corridor_identity.json'))){
-    if(-not(Test-Path -LiteralPath $path -PathType Leaf)){throw "Frozen native-corridor source is incomplete: $path"}
-  }
-  $recipe=Get-Content -LiteralPath $recipePath -Raw -Encoding UTF8|ConvertFrom-Json -Depth 40
-  $coarseRaw=[string]$recipe.coarse_raw_member.name
-  $coarseGeneration=[string]$recipe.coarse_raw_generation_identity.generation_sha256
-  $coarseKey=[string]$recipe.coarse_raw_generation_identity.cache_key
-  if([IO.Path]::GetFileName($coarseRaw)-ne$coarseRaw-or$coarseKey-notmatch'^[0-9a-fA-F]{64}$'-or$coarseGeneration-notmatch'^[0-9a-fA-F]{64}$'){
-    throw 'Frozen native-corridor source generation identity is invalid.'
-  }
-  $resolved=(@(Invoke-ProjectPython -Arguments @('-m','msplatform.applications.pa_family_worker','--action','store-resolve-generation','--store-root',$storeRoot,'--cache-key',$coarseKey,'--generation-sha256',$coarseGeneration))-join"`n")|ConvertFrom-Json -Depth 30
-  $coarseManifest=[string]$resolved.manifest_path
-  if(-not(Test-Path -LiteralPath $coarseManifest -PathType Leaf)){throw "Frozen native-corridor coarse generation manifest is missing: $coarseManifest"}
-  return [pscustomobject]@{coarse_manifest=(Resolve-Path -LiteralPath $coarseManifest).Path;source_freeze_manifest=(Resolve-Path -LiteralPath $manifestPath).Path}
-}
-
 function New-ManagedFrozenInputs {
-  param([Parameter(Mandatory)]$Package,[string]$LegacyFrozenDirectory='',[string]$CoarseGenerationManifest='')
-  $source=if($CoarseGenerationManifest){[pscustomobject]@{coarse_manifest=$CoarseGenerationManifest;source_freeze_manifest=$null}}else{Get-FrozenInputGenerationManifests -FrozenDirectory $LegacyFrozenDirectory}
-  if($LegacyFrozenDirectory){
-    $priorFreeze=Get-Content -LiteralPath (Join-Path $LegacyFrozenDirectory 'native_corridor_freeze_manifest.json') -Raw|ConvertFrom-Json -AsHashtable
-    $oaAuthority=$priorFreeze.inputs.accelerator_geometry_authority
-    if($oaAuthority-isnot[Collections.IDictionary]-or@($oaAuthority.source_refs).Count-ne1){throw 'New corridor construction requires complete frozen OA authority; old frozen data are not upgraded.'}
-    $oaRecord=$oaAuthority.source_refs[0]
-    Invoke-ProjectPython -Arguments @('-c','import json,sys;from msplatform.io.manifest_records import verify_record;verify_record("OA authority",json.loads(sys.argv[1]))',($oaRecord|ConvertTo-Json -Compress))|Out-Null
-    $oaSource=[string]$oaRecord.path;$oaProfile=[string]$oaAuthority.geometry_profile_id
-  }else{
-    if(-not$AcceleratorComponentContractPath-or-not$AcceleratorGeometryProfileId){throw 'New corridor construction requires explicit OA component contract and profile ID.'}
-    $oaSource=$AcceleratorComponentContractPath;$oaProfile=$AcceleratorGeometryProfileId
-  }
-  $script:oaComponentContractFrozen=Copy-VerifiedRunInput -Source $oaSource -Destination (Join-Path $Package.input_dir 'oa_component_contract.json')
-  $script:oaGeometryProfileId=$oaProfile
+  param([Parameter(Mandatory)]$Package,[Parameter(Mandatory)][string]$CoarseGenerationManifest)
+  $script:oaComponentContractFrozen=Copy-VerifiedRunInput -Source $AcceleratorComponentContractPath -Destination (Join-Path $Package.input_dir 'oa_component_contract.json')
+  $script:oaGeometryProfileId=$AcceleratorGeometryProfileId
   $destination=Join-Path ([string]$Package.input_dir) 'native_corridor_freeze'
   Invoke-ProjectPython -Arguments @(
     '-m','msplatform.applications.mr_corridor_preparation','freeze',
     '--accelerator-component-contract',$script:oaComponentContractFrozen,'--accelerator-geometry-profile-id',$script:oaGeometryProfileId,
     '--contract',$physicalModelPath,
-    '--coarse-generation-manifest',$source.coarse_manifest,
+    '--coarse-generation-manifest',$CoarseGenerationManifest,
     '--simion-executable',$simion,'--simion-release','SIMION 2020',
     '--output-directory',$destination,'--run-config',[string]$Package.run_config
   )|Out-Null
-  return [pscustomobject]@{directory=(Resolve-Path -LiteralPath $destination).Path;source_freeze_manifest=$source.source_freeze_manifest}
+  return (Resolve-Path -LiteralPath $destination).Path
 }
 
 function Move-NewMember {
@@ -326,7 +294,7 @@
   try{
     Write-RunJson -Path $requestPath -Depth 16 -Value ([ordered]@{kind='native_corridor_detached_response_bank';parameters=[ordered]@{
       AcceleratorComponentContractPath=$AcceleratorComponentContractPath;AcceleratorGeometryProfileId=$AcceleratorGeometryProfileId
-      FrozenInputDirectory=$legacyFrozen;CoarseRawGenerationManifest=$directCoarseManifest;TransactionCacheKey=$TransactionCacheKey
+      CoarseRawGenerationManifest=$directCoarseManifest;TransactionCacheKey=$TransactionCacheKey
       RecoverMembers=@($RecoverMembers);RecoverRetainedInventoryMembers=@($RecoverRetainedInventoryMembers)
       CorrectPublishedInventoryMember=$CorrectPublishedInventoryMember;WorkspaceRoot=$workspaceRoot;ArtifactRoot=$artifactRoot
       StoreRoot=$storeRoot;PythonExe=$python;RunId=$RunId;SimionExe=$simion
@@ -344,13 +312,12 @@
 $resultDir=$package.result_dir;$summary=$package.summary;$runConfig=$package.run_config
 $identityPath=Join-Path $resultDir 'response_bank_identity.json';$verificationLog=Join-Path $resultDir 'response_bank_private_verify.log';$evidencePath=Join-Path $resultDir 'response_bank_verification.json'
 $failureStage='freeze_managed_inputs';$publication=$null
-$managedFrozen=$null;$frozen='';$freezeManifest='';$recipePath='';$planPath='';$frozenOutputs=@()
+$frozen='';$freezeManifest='';$recipePath='';$planPath='';$frozenOutputs=@()
 $continuationOutputs=@();$memberRecoveryPath='';$retainedInventoryRecoveryPath='';$publishedReuse=$false
 $publicationCorrectionPath='';$correctPublication=-not[string]::IsNullOrWhiteSpace($CorrectPublishedInventoryMember)
 $coarse=$null;$coarseBank=$null
 try {
-  $managedFrozen=New-ManagedFrozenInputs -Package $package -LegacyFrozenDirectory $legacyFrozen -CoarseGenerationManifest $directCoarseManifest
-  $frozen=[string]$managedFrozen.directory
+  $frozen=New-ManagedFrozenInputs -Package $package -CoarseGenerationManifest $directCoarseManifest
   $freezeManifest=Join-Path $frozen 'native_corridor_freeze_manifest.json'
   $recipePath=Join-Path $frozen 'native_corridor_response_recipe.json'
   $planPath=Join-Path $frozen 'native_corridor_plan.json'
@@ -482,8 +449,7 @@
   })
   $configuration=Get-Content -LiteralPath $runConfig -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
   $configuration.inputs.native_corridor_freeze_manifest=$freezeManifest
-  if($managedFrozen.source_freeze_manifest){$configuration.inputs.native_corridor_freeze_source_manifest=[string]$managedFrozen.source_freeze_manifest}
-  else{$configuration.inputs.coarse_raw_generation_manifest=$directCoarseManifest}
+  $configuration.inputs.coarse_raw_generation_manifest=$directCoarseManifest
   Write-RunJson -Path $runConfig -Depth 20 -Value $configuration
   Write-RunJson -Path $summary -Depth 20 -Value ([ordered]@{schema_version=1;role='mrtof_native_corridor_detached_response_bank';status='success';cache_key=[string]$publication.cache_key;generation_sha256=[string]$publication.generation_sha256;coarse_basis_cache_key=if($null-ne$coarseBank){[string]$coarseBank.cache_key}else{$null};coarse_basis_reused=if($null-ne$coarseBank){[bool]$coarseBank.reused}else{$null};published_bank_reused=$publishedReuse;published_inventory_corrected=$correctPublication;solver_rerun_for_metadata_correction=$false;runtime_input='detached_standalone_responses_only';native_published_member_opening='forbidden'})
   Write-Host "MRTOF_NATIVE_CORRIDOR_RESPONSE_BANK=PASS RUN_ID=$RunId CACHE_KEY=$($publication.cache_key)"
--- a/tests/components/multi_reflection_tof/analysis/test_native_corridor_response_bank.py
+++ b/tests/components/multi_reflection_tof/analysis/test_native_corridor_response_bank.py
@@ -525,12 +525,13 @@
         source = (PROJECT.parents[3] / "src/msplatform/applications/resources" / "run_native_corridor_response_bank.ps1").read_text(encoding="utf-8-sig")
         self.assertIn("function New-ManagedFrozenInputs", source)
         self.assertIn("--output-directory',$destination,'--run-config',[string]$Package.run_config", source)
-        self.assertIn("$managedFrozen=New-ManagedFrozenInputs -Package $package", source)
+        self.assertIn("$frozen=New-ManagedFrozenInputs -Package $package", source)
         self.assertIn("$managedPackage=Get-Content -LiteralPath $PackagePath", source)
-        self.assertLess(source.index("$managedPackage=Get-Content -LiteralPath $PackagePath"), source.index("$managedFrozen=New-ManagedFrozenInputs"))
+        self.assertLess(source.index("$managedPackage=Get-Content -LiteralPath $PackagePath"), source.index("$frozen=New-ManagedFrozenInputs"))
         self.assertIn("native_corridor_freeze_manifest=$freezeManifest", source)
         self.assertIn("coarse_raw_generation_manifest=$directCoarseManifest", source)
-        self.assertIn("Provide exactly one frozen input directory or coarse raw generation manifest", source)
+        self.assertIn("Response bank requires an explicit coarse raw generation manifest", source)
+        self.assertNotIn("LegacyFrozenDirectory", source)
         self.assertNotIn("--source-generation-manifest", source)
         self.assertIn("-InternalCoarseBasisDirectory $CoarseBasisDirectory", source)
         self.assertIn("-WorkspaceRoot $workspaceRoot", source)
@@ -539,6 +540,29 @@
         self.assertIn("Ensure-CoarseBasisBank", source)
         self.assertIn("msplatform.applications.mr_coarse_basis_identity", source)
 
+    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell required")
+    def test_response_bank_rejects_retired_input_and_missing_authority_before_native(self):
+        runner = PROJECT.parents[3] / "src/msplatform/applications/resources/run_native_corridor_response_bank.ps1"
+        with TemporaryDirectory() as temporary:
+            root = Path(temporary)
+            prefix = [
+                "pwsh", "-NoProfile", "-NonInteractive", "-File", str(runner),
+                "-WorkspaceRoot", str(root), "-ArtifactRoot", str(root / "payload"),
+                "-StoreRoot", str(root / "store"), "-PythonExe", sys.executable,
+                "-SimionExe", str(root / "must-not-run"),
+            ]
+            for args, message in (
+                ([], "Response bank requires an explicit coarse raw generation manifest"),
+                (["-FrozenInputDirectory", str(root)], "FrozenInputDirectory"),
+            ):
+                with self.subTest(args=args):
+                    result = subprocess.run([*prefix, *args], cwd=root,
+                                            capture_output=True, text=True, timeout=30)
+                    self.assertNotEqual(result.returncode, 0)
+                    self.assertIn(message, result.stderr)
+                    self.assertNotIn("Required response-bank executable is missing", result.stderr)
+                    self.assertFalse((root / "store").exists())
+
     def test_private_verifier_requires_eight_native_and_detached_pairs(self) -> None:
         source = (PROJECT.parents[3] / "src/msplatform/adapters/simion/resources" / "verify_native_corridor_response_bank.lua").read_text(encoding="utf-8-sig")
         self.assertIn("eight native/detached response pairs are required", source)
--- a/tests/components/multi_reflection_tof/analysis/test_native_corridor_freeze.py
+++ b/tests/components/multi_reflection_tof/analysis/test_native_corridor_freeze.py
@@ -429,10 +429,23 @@
                 if key not in {"ContractPath", "FrozenInputDirectory"}
             },
         }
-        response["parameters"]["CoarseRawGenerationManifest"] = str(copied_manifest)
-        request.write_text(json.dumps(response), encoding="utf-8")
         response_context = {**context, "kind": response_kind}
+        parameters = response["parameters"]
         with patch("msplatform.execution.owner.run_managed_stage", side_effect=verify_held_generation) as managed:
+            request.write_text(json.dumps(response), encoding="utf-8")
+            with self.assertRaisesRegex(ValueError, "requires an explicit coarse raw generation manifest"):
+                run_store_corridor_action(**response_context)
+            parameters["FrozenInputDirectory"] = str(frozen)
+            request.write_text(json.dumps(response), encoding="utf-8")
+            with self.assertRaisesRegex(ValueError, "does not accept a frozen input directory"):
+                run_store_corridor_action(**response_context)
+            del parameters["FrozenInputDirectory"]
+            parameters.update(
+                CoarseRawGenerationManifest=str(copied_manifest),
+                AcceleratorComponentContractPath=self.geometry_authority["source_refs"][0]["path"],
+                AcceleratorGeometryProfileId=self.geometry_authority["geometry_profile_id"],
+            )
+            request.write_text(json.dumps(response), encoding="utf-8")
             with self.assertRaisesRegex(ValueError, "exact ready Store generation manifest"):
                 run_store_corridor_action(**response_context)
             managed.assert_not_called()
--- a/tests/components/multi_reflection_tof/analysis/test_native_corridor_qualification_runner.py
+++ b/tests/components/multi_reflection_tof/analysis/test_native_corridor_qualification_runner.py
@@ -575,7 +575,7 @@
                 "-AcceleratorGeometryProfileId", "fixture",
                 "-RunId", "20261125_000000__test__python__host-context-coarse",
             ], "missing-oa.json"),
-            ("run_native_corridor_response_bank.ps1", [], "Provide exactly one frozen input directory"),
+            ("run_native_corridor_response_bank.ps1", [], "Response bank requires an explicit coarse raw generation manifest"),
             ("run_native_corridor_qualification.ps1", [
                 "-FrozenInputDirectory", str(missing_frozen),
             ], missing_frozen.name),
```

2. OA–MR fixture now sends actual mandatory claim and release callbacks to the inert family provider. The unchanged formal fixture fails in under one second on the missing required arguments; the fixed one passes under real PowerShell. 20-second budget, production behavior, and original callback/provenance checks unchanged. Raw patch SHA256 7b62c94fe05d01b115ddf98113f96ab3b79e53959985d853a98974f5beb6544e.

```diff
--- a/tests/assembly/oa_mr_execute/test_oa_mr_execute.py
+++ b/tests/assembly/oa_mr_execute/test_oa_mr_execute.py
@@ -1926,13 +1926,15 @@
 $ErrorActionPreference='Stop';Set-StrictMode -Version Latest
 . (Join-Path $PWD 'src/msplatform/adapters/simion/resources/native_corridor_runtime_support.ps1')
 $records=[Collections.Generic.List[object]]::new();$callback={throw 'must remain a callback'}
+$claim={throw 'claim must remain a callback'};$release={throw 'release must remain a callback'}
 function New-NativeFastAdjustRuntimeFamily {
- param($GenerationDirectory,$ExpectedResponseIds,$NativeOperationObservations,$InvokeNativeOperation)
+ param($GenerationDirectory,$ExpectedResponseIds,$NativeOperationObservations,$InvokeNativeOperation,$ClaimSource,$ReleaseSource)
  if($GenerationDirectory-cne'sealed-field'-or($ExpectedResponseIds-join',')-cne'1,2,3,4,5,6,7,8'){throw 'physical namespace changed'}
  if(-not[object]::ReferenceEquals($records,$NativeOperationObservations)-or-not[object]::ReferenceEquals($callback,$InvokeNativeOperation)){throw 'actual native observer not forwarded'}
+ if(-not[object]::ReferenceEquals($claim,$ClaimSource)-or-not[object]::ReferenceEquals($release,$ReleaseSource)){throw 'source ownership callbacks not forwarded'}
  @{marker='existing-common-owner'}
 }
-$result=New-NativeCorridorRuntimeFamily -BankGenerationDirectory sealed-field -StoreRoot explicit-store -CacheKey key -GenerationSha256 digest -DestinationDirectory unused -Python unused -RepoRoot $PWD -SimionExe unused -ResourceLease @{} -RunId fixture -NativeOperationObservations $records -InvokeNativeOperation $callback
+$result=New-NativeCorridorRuntimeFamily -BankGenerationDirectory sealed-field -StoreRoot explicit-store -CacheKey key -GenerationSha256 digest -DestinationDirectory unused -Python unused -RepoRoot $PWD -SimionExe unused -ResourceLease @{} -RunId fixture -ClaimSource $claim -ReleaseSource $release -NativeOperationObservations $records -InvokeNativeOperation $callback
 if($result.marker-cne'existing-common-owner'){throw 'private native path used'}
 '''
         process = subprocess.run(["pwsh", "-NoProfile", "-Command", script], cwd=REPO,
```
