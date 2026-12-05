# D-r4 软件补丁接续

Use individual patches on task/architecture-migration-20261202. Do not merge this handoff branch. Base cdf44de2, plus already-queued prerequisites where noted. Software proofs listed here are not Windows off-repo or native qualification. Do not launch Repository.

1. For the existing IP–MR focused rerun, use the already-delivered field numerics and canonical native preflight patches. Once safe, apply the following separately in order:
   - 0f846469de31da61304b7f15e8e3140fad6f99d0:handoff/d-birth-event-auth-cdf44de2.patch
   - cfbbd1ae921fa2c1a07b51425f3aae7f13f2d17c:handoff/d-birth-ownership-after-event-auth.patch.gz.b64 (gzip SHA256 6a7a4c176598a89a673759c7ce61c8c3c341b0040c38818c6a42890fc80a31f9)
   - Actual birth tests 4/4; ownership 32/32 and a direct off-repo wheel check confirm retired module cannot import. No compatibility alias. Linux combined focused suite: nine pass, one Windows lock skip.
2. On the existing SIMION RF series, apply cb13d3979062cf9307984ebbb4ab4c30fa795bbd:handoff/d-rf-simion-table-kind.patch after the typed output patch, and verify the source guard as part of the same software pass. No behavior changes. Then fb4e8f9830cbdea8f3e6dc3734d19147ed6c3ec2:handoff/d-rf-pa-identity-verified-cdf.patch.gz.b64 (gzip SHA256 892d01da4613a999e680ae3f8563e31d322c3399bff7d01110a8e55bd796439e) after queued typed and canonical prerequisites. Exact combined apply, 11 focused tests: original PA producer entries unchanged across verified reuse, mixed-field or forged summary rejected, no native run needed to retest software.
3. Independent:
   - ebbf8e6a8d9bcfc2211fc3593ec0f69530f7e965:handoff/d-consolidate-recorded-analysis-publishers-cdf.patch.gz.b64 (gzip SHA256 6b04c0ead52c9a07bd07b8fcb4f96bbba14e3edd70022bd4792d3f99496d8cf6). One Store lifecycle replaces 14 copies across 13 OA/IP modules. Differential selected suite matches baseline; new real fail/cancel passes. Apply separately and run targeted Windows recorded analysis publication and preserved source guards.
   - bb0181e96cac2ccdca369ddbf623481b7c7f89c9:handoff/d-native-validation-lazy-particle-hdf5-cdf.patch. Verified native author validation no longer starts subprocess indirectly by loading h5py; preserves actual HDF5 read entry points. Disjoint with the IP–MR canonical preflight change.
   - 7e243af50a4214f19a4bcead5dc591ff2e3bdf4b:handoff/d-cad-no-tracing-author-import-cdf.patch. STEP works without tracing authoring; three real STEP reopens and original reference trace pass. No CAD or vendor workflow changes.

Apply proof: these seven patches plus the independent MR retirement and native preflight replay in order over the combined canonical candidate without conflicts. If a changed preimage appears, report exact SHA/path and return it for cloud replay instead of writing new software on the host. Push independent approved, validated application batches promptly to the formal D task branch only.
