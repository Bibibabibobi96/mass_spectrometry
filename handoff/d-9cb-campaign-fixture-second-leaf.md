# D campaign selection fixture

Against official `9cb739bf278ed43577b66ef22cbf71433f5808aa`. Changes one line in a public test fixture only, no production data or route policy. Raw patch is 807 bytes SHA-256 `31748d319ac8970d4320d89bfeb6821b30c2897158dd41e3f1b36adda58f2b50`. Do not merge this carrier. The fixture's second synthetic source must be in both its owning route and dependency mapping. Actual PowerShell 7.5.4 11-case fixture matrix passes, only mapped_union now reaches intended two children with parent preflight. Existing subset/fallback/retired assertions remain; Windows original exact method not yet repeated. No local Repository authorization.

```diff
diff --git a/tests/contracts/test_changed_test_selection.py b/tests/contracts/test_changed_test_selection.py
--- a/tests/contracts/test_changed_test_selection.py
+++ b/tests/contracts/test_changed_test_selection.py
@@ -2539,6 +2539,7 @@
         (root / second).write_text("# Fixture-only second declared dependency.\n", encoding="utf-8")
         (project / "unmapped.py").write_text("# Unknown production change.\n", encoding="utf-8")
         (project / "docs/PROJECT.md").write_text("# Fixture docs\n", encoding="utf-8")
+        route["matches"].append(dict(exact=second, reason="fixture_second_leaf"))
         route["test_selection"]["dependencies"].append(dict(
             matches=[dict(exact=second, reason="fixture_second_leaf")],
             modules=[unrelated], dependency_profile="locked"))
```
