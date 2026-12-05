# D-r4: two independent follow-up patches on formal ae47257c

Base observed: ae47257c46d65ddac0744837d593359265956463. This handoff branch holds patch files only: fetch by the exact GitHub commit:path, decode with base64 and gzip, verify both SHA-256 values, and apply on the integration branch only at a safe point. Do not merge this handoff branch; no master writes, no force, no Repository. Do not reapply any prerequisite already present. A patch delivery is not Windows verification or formal merge.

## COMSOL: protect the same prepared model beneath fresh OFF and ON

- Exact: 1a07ed7e48080d74c77843eef3a0db364d759009:handoff/d-ae472-comsol-pair-origin-after-flight.patch.gz.b64
- gzip SHA-256: ee94552a209046c604fe50f64a36d5411244e65177dcb96fdc185f41e646d3ba
- raw patch SHA-256: 59bde7918b727de969628fcc9305a087aec21163251c87d11d42a09d411dc36d
- Prerequisite order: previously supplied COMSOL application-owned model preparation, then OFF/ON basis ownership (handoff starting 40b5c087), then Flight owner (handoff starting ca406652); this patch's adapter preimage is 5a8d0aae1a1ce8434be3d86da89c13a9b5317a18. Other preimages: native_source_guard 38e72076b68f371b95250d823488568d46087aea and field product test 75bd84be43515276e8d06c3fd139cfef0ae0154e.
- Fresh OFF/ON now publish the same exact prepared-model source identity already emitted by recovery. Store binds both to the prepared model and its geometry, rejects missing/conflicting origins, releases all claims, and keeps cold reads as cold reads. Scientific coordinates, values and vendor commands are unchanged. Strict forward and reverse checks verified on local exact composition. Focused software and real inert Store tests pass; Linux substitutes exact byte/hash verification in specific tests for Windows locking, and broader neutral case reaches the pre-existing Windows exclusion guard. Do not claim native.
- Windows targeted first: tests.contracts.test_field_solution_product and tests.contracts.test_neutral_source_guard with actual file exclusion. No new native solver job is necessary to verify the fix's software contract.

## RF finite transport: eliminate missing checkout-global file

- Exact: c2b46287591df24c3a8e89c868d56383f3f77949:handoff/d-ae472-rf-finite-no-global-registry.patch.gz.b64
- gzip SHA-256: 1313f70ffe81b1f0a7ca0cf91c70dfc86d1d1a753620358dba011966d2e3d9d9
- raw patch SHA-256: 3879c3d7704231880000984018241a8c68cc549afe3a3cf8c5d14128feeb8902
- Six files; touches only the selected-profile legacy registry reads/receipt/copy/input keys in two workers, not convergence, PA, publication format, or numerical conditions. Preimage worker abbreviated: COMSOL 3c988385, SIMION 433e5141. Other queued changes can touch these files outside these exact hunks; preserve all owners' changes and inspect three-way if needed. No speculative overwrite of the host RF queue.
- Isolated package source and installed package each demonstrably no longer use the root registry, retain packaged component authority, descriptor, request and numerics. Ordinary wheel and sdist-rebuilt wheel real isolated imports both compiled the 4/6/8 rod current case, and the per-arm logical SHA matched. A deliberately broken decoy old registry did not get read. Builder versions not project-locked; not a full install gate. Root wider suite showed identical baseline/patched failures (5 failed records and 3 error records, plus new local targeted test passing); unrelated OS-specific file exclusion and two precisely scoped fixture corrections are being treated separately. Wait for the test-fixture follow-up to combine final first targeted host checks when convenient.
- No native solver run/Repository. Keep artifact payload, checks, hashes, field and exact native scene unchanged where this change only removes unwanted provenance dependency.

### RF targeted fixture supplement (apply after RF registry patch)

- Exact: 76b7db113ca6bd5d16cf5ae7324578ec522b1e63:handoff/d-ae472-rf-domain-fixtures-after-registry.patch.gz.b64
- gzip SHA-256: 98524fac141d9631269a27022a72defd1aad6770266d304a8768dfe1799661f7
- Raw SHA-256: e2ae8c6ab3fe7ab7c1cb6cd7c9a66cacf8118ca94d93724fdadc5db49deecba2
- The two named test modules now passed 24/24 with real Linux PowerShell including the unmodified positive logic and four refusal branches; formerly 5 failure records and 1 error. This settles the two fixture issues from the preceding section, not Windows/native or the other two unrelated tests. Exact two files only.

## Historical SR witness bulk deduplication (independent, tests only)

- Exact: 44e12f4c0e01e314fdfbff384f1e6de2229c794a:handoff/d-ae472-single-reflection-witness-source-only.tar.gz.b64
- gzip SHA-256: ce2945925a7170f3d2cc0bcaea94b079da1ea953abcad0236df1c4eff6050d52
- The two archive members only are sr-witness-ae-loaders.patch (raw b1d3761f2d72808a929204c10d47e4a35c6cc98261f9848ee4bd4166ae178fac) and sr-witness-packer-ae.py (raw d5ff31e79321edf56ef6ab0829d59372ea48813b91f44614d9e185e8f3489c0f). No fixture data, solver files or logs were added to the handoff.
- In the clean exact formal tree, before applying loader diff, run the decoded packer with positional args tests/fixtures/single_reflection_historical and tests/fixtures/single_reflection_historical/witness_archive.json. It checks both original raw digests and round trips all original values with original order. Check composite raw SHA-256 957fa0148369a6937647e82d2d406ceea3a57b0429e15185551c7b79bfecdd1c. Strict apply loader diff, remove exactly the two regenerated-away tracked predecessor files (legacy_transport.json and legacy_field_geometry.json), not any separate research/artifact or elsewhere. Verify three tests in tests.assembly.single_reflection.test_historical_witness_archive and current Lua v5/IOB/scoped Changed consumers; actual PowerShell catalog flow selects one contract plus seven assembly modules without owner-wide expansion.
- Supersedes only old transport-only compression and its related selection patch; keep the unrelated live v5 Program migration (apply and validate its exact separate drop), no blanket resolution of shared gate catalog. If old compression partly applied, do NOT force over it; start with exact ae predecessors or reconcile three-way. 27,535→20,171 physical JSON lines (−7,364) and 895,161→683,962 B (−211,199), preserving both hashes of expanded source and record ordering. Three new tests independently pass in Linux. Existing module suite had identical pre-existing failures before and after the transformation; not suitable as a release proof. No source package code change, no Repository.
