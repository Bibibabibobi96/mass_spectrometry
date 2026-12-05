# D-r4 OA midgrid: remove generated checkout discovery index from execution

Base: 381bb1baec7af312b3f45e41e7a4b05f7ba2151f. Apply only at an integration safe point after buffering current work. Handoff branch contains source patch, do not merge it; no master, force, Repository, or vendor solve.

Exact payload: 753c0b1ace9f339cdcf427da1cb0573acc6d53c6:handoff/d-381bb-oa-midgrid-package-authority.patch.gz.b64
- gzip SHA-256 3ab50afec633d5c9e986c15a17adae62836ff7b304a9079c879324f09990e26d
- raw patch SHA-256 f7ac827641d30213946501e9bf2613f3a969d219ecd508a182cc3fd2752b050c

Only inputs/oa_design.py, applications/oa_design.py, tests/contracts/test_oa_design_change.py and tests/contracts/test_architecture_inventory.py. The current explicit OA request is checked using the same installed governing OA capability descriptor as the original generated discovery view; no registry file is copied into the package, no global generic-selector behavior is altered, no old hybrid Component is reintroduced as an Assembly provider. The old recorded v1 document remains unchanged/unqualified; no approval is inferred. SHA, approval, ambiguity (no explicit selection), family/mode, voltage envelope, parameters, and frozen consumer result remain unchanged. The inventory assertion no longer treats an OA root-registry read as desirable and is neutral to the independently queued RF registry removal.

Software verification on exact base with strict git apply/reverse: six OA contracts, one updated Git inventory, eleven managed midgrid/cold-read cases in a separate actual local ArtifactStore. Ordinary wheel and independent sdist-rebuilt wheel real isolated imports each passed one valid synthetic v2 request and five refuse cases off-repo with no external process or old root registry; common normalized full result digest 73b9f69426fdc837d0e02210963d9db8f718b7b30f337f997f4ba085e0f0c1bf, excluding only component-install path. Original request selection parity independently checked across 336 current/unknown selectors. No full install/Windows/native acceptance claimed.

On host targeted tests: tests.contracts.test_oa_design_change; tests.contracts.test_architecture_inventory.ArchitectureInventoryTests.test_project_registry_is_generated_and_not_an_oa_execution_input; tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_midgrid_comparison. Preserve the existing D OA v1/v3 public Assembly refusal, and do not promote historical author data to compensate.
