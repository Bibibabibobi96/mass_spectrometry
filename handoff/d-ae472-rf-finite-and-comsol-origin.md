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
