# D OA source assessment observation and eligibility census

Candidate for base 57b1c6071ff9ae5f91f8d0458e89e8dfc6c6dcbf. This staging branch is only a patch carrier; do not merge. Raw patch SHA-256 a8e27cae26de6c980efa00f19708ad48ef2c1f70bbb896da00e094b3de67cece; validate before exact apply in a separate clean checkout. Independent of RF, PA, IP and REC.

Real CLI/Store replay identified wrong report semantics. A 160-observed/200 cohort exercise now reports 0.8 observed; 80 or zero explicit eligible in those 160 are 0.5 or 0 of observed, with 40 unobserved kept unknown. Alive-only sampled input is separate with actual eligibility null. Missing explicit eligibility keeps original refusal. All model attributes and scientific products, IDs/flags, and exact original CSV are unchanged; development diagnostics, not authorization, physics fitting or tuning. Revised report schema 3 cold-read compares counts with typed state; frozen previous data unchanged, no new v2 production entry. No native solver or Repository; 2 targeted tests pass and wider run matched the baseline's 5 Windows-only artifact lock errors. Use the actual installed CLI and Store for directed Windows confirmation, not broad rerun.

```diff
--- a/src/msplatform/applications/oa_source_assessment.py
+++ b/src/msplatform/applications/oa_source_assessment.py
@@ -136,6 +136,27 @@
                 raise
 
 
+def _source_census(mother_count, eligibility, *, time_series_sample_index):
+    observed = len(eligibility)
+    explicit = time_series_sample_index is None
+    eligible = int(np.count_nonzero(eligibility)) if explicit else None
+    return dict(
+        count=mother_count,
+        screened_count=mother_count,
+        observed_pre_pulse_count=observed,
+        unobserved_or_lost_count=mother_count - observed,
+        observed_pre_pulse_fraction=observed / mother_count,
+        pulse_eligibility=dict(
+            basis="explicit_particle_flags" if explicit else "alive_at_selected_checkpoint_only",
+            explicit_eligible_count=eligible,
+            explicit_ineligible_count=observed - eligible if explicit else None,
+            explicit_denominator_count=observed if explicit else None,
+            explicit_fraction_among_observed=eligible / observed if explicit else None,
+            observed_alive_count=None if explicit else observed,
+        ),
+    )
+
+
 def assess_source(request: OaSourceAssessmentRequest, *, artifact_store, budget_bytes):
     with guarded_input_records(_implementation().values()):
         if type(request) is not OaSourceAssessmentRequest:
@@ -177,7 +198,6 @@
                 validation_state=source.state[validation],
                 condition_names=("z_mm",),
                 state_names=state_names,
-                pulse_eligible_fraction=float(source.particle_ids.size / mother_particle_count),
                 bootstrap_replicates=bootstrap_replicates,
                 bootstrap_seed=bootstrap_seed,
             )
@@ -188,7 +208,6 @@
                     effective_sample_count=model.effective_sample_count,
                     tail_fraction=model.tail_fraction,
                     residual_rms=model.residual_rms.tolist(),
-                    pulse_eligible_fraction=model.pulse_eligible_fraction,
                     transverse_emittance_x_mm_m_per_s=model.transverse_emittance_x_mm_m_per_s,
                     transverse_emittance_y_mm_m_per_s=model.transverse_emittance_y_mm_m_per_s,
                 ),
@@ -211,7 +230,7 @@
                 selected = dict(details["selected_model"])
                 selected.pop("residual_rms")
                 return dict(
-                    schema_version=2,
+                    schema_version=3,
                     role="oa_source_assessment",
                     status="complete",
                     qualification="DETECTOR_BLIND_SOURCE_ONLY",
@@ -223,11 +242,9 @@
                         instrument_time_us=source.instrument_time_us,
                         time_series_sample_index=request.time_series_sample_index,
                     ),
-                    mother_cohort=dict(
-                        count=mother_particle_count,
-                        screened_count=mother_particle_count,
-                        observed_pre_pulse_count=int(source.particle_ids.size),
-                        unobserved_or_lost_count=mother_particle_count - int(source.particle_ids.size),
+                    mother_cohort=_source_census(
+                        mother_particle_count, source.pulse_eligibility,
+                        time_series_sample_index=request.time_series_sample_index,
                     ),
                     cohort=dict(
                         salt=cohort_salt,
@@ -237,7 +254,6 @@
                     ),
                     selected_model=selected,
                     products=write_source_products(directory, source, roles, details),
-                    observed_fraction_basis="Original observed/mother ratio; does not certify fresh production or individual eligibility.",
                     bootstrap=dict(replicates=bootstrap_replicates, seed=bootstrap_seed),
                     claims_prohibited=[
                         "detector performance",
@@ -267,7 +283,7 @@
         with guarded_input_records(records.values()):
             report = json.loads((root / "results/source_diagnostic_report.json").read_text())
             if (
-                report.get("schema_version") != 2
+                report.get("schema_version") != 3
                 or report.get("role") != "oa_source_assessment"
                 or report.get("status") != "complete"
                 or report.get("evidence_tier") != "DEVELOPMENT_ONLY"
@@ -281,8 +297,16 @@
                 raise ValueError("source diagnostic products differ")
             state = tables["state"]
             roles = state["cohort_role"].to_pylist()
+            mother_count = report["mother_cohort"]["count"]
+            sample_index = report["anchor"]["time_series_sample_index"]
+            eligibility = state["pulse_eligibility"].to_pylist()
             if (
-                state.num_rows != report["mother_cohort"]["observed_pre_pulse_count"]
+                type(mother_count) is not int
+                or not 0 < state.num_rows <= mother_count
+                or (sample_index is not None and not all(eligibility))
+                or report["mother_cohort"] != _source_census(
+                    mother_count, eligibility, time_series_sample_index=sample_index
+                )
                 or {role: roles.count(role) for role in ROLES} != report["cohort"]["counts"]
                 or roles
                 != [
--- a/src/msplatform/assembly/models/oa_tof/conditional_focusability.py
+++ b/src/msplatform/assembly/models/oa_tof/conditional_focusability.py
@@ -38,7 +38,6 @@
     effective_sample_count: int
     tail_fraction: float
     residual_rms: NDArray[np.float64]
-    pulse_eligible_fraction: float
     transverse_emittance_x_mm_m_per_s: float | None
     transverse_emittance_y_mm_m_per_s: float | None
 
@@ -146,7 +145,6 @@
     condition_names: Sequence[str],
     state_names: Sequence[str],
     degree: int,
-    pulse_eligible_fraction: float = 1.0,
 ) -> SourceConditionModel:
     """Fit a detector-blind conditional source model with shrinkage covariance."""
 
@@ -156,8 +154,6 @@
         raise ValueError("condition and state must have the same row count")
     if len(condition_names) != condition_values.shape[1] or len(state_names) != state_values.shape[1]:
         raise ValueError("state or condition names do not match array columns")
-    if not math.isfinite(pulse_eligible_fraction) or not 0.0 < pulse_eligible_fraction <= 1.0:
-        raise ValueError("pulse_eligible_fraction must lie in (0, 1]")
     if condition_values.shape[0] <= _polynomial_features(condition_values[:1], degree).shape[1]:
         raise ValueError("source cohort is too small for the requested conditional model")
     center = np.mean(condition_values, axis=0)
@@ -194,7 +190,6 @@
         tuple(condition_names), tuple(state_names), degree, center, scale,
         coefficients, covariance, factor, state_values.shape[0],
         float(np.mean(mahalanobis > cutoff)), np.sqrt(np.mean(residual * residual, axis=0)),
-        pulse_eligible_fraction,
         emittance("x_mm", "vx_m_per_s"),
         emittance("y_mm", "vy_m_per_s"),
     )
@@ -208,7 +203,6 @@
     validation_state: NDArray[np.float64] | Sequence[Sequence[float]],
     condition_names: Sequence[str],
     state_names: Sequence[str],
-    pulse_eligible_fraction: float,
     covariance_bin_count: int = 4,
     bootstrap_replicates: int = 200,
     bootstrap_seed: int = 20260825,
@@ -235,7 +229,6 @@
             condition_names=condition_names,
             state_names=state_names,
             degree=degree,
-            pulse_eligible_fraction=pulse_eligible_fraction,
         )
         for degree in (1, 2)
     )
--- a/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_paper1_focusability.py
+++ b/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_paper1_focusability.py
@@ -149,7 +149,6 @@
             validation_state=state[32:],
             condition_names=("z_mm",),
             state_names=("x_mm", "vx_m_per_s", "y_mm", "vy_m_per_s"),
-            pulse_eligible_fraction=0.8,
             covariance_bin_count=4,
             bootstrap_replicates=20,
             bootstrap_seed=11,
@@ -157,7 +156,6 @@
         self.assertEqual(len(assessment.covariance_bins), 4)
         self.assertEqual(assessment.residual_mode_variance.shape, (4,))
         self.assertGreaterEqual(float(np.min(assessment.residual_mode_bootstrap_alignment)), 0.0)
-        self.assertAlmostEqual(assessment.selected_model.pulse_eligible_fraction, 0.8)
         self.assertIsNotNone(assessment.selected_model.transverse_emittance_x_mm_m_per_s)
 
     def test_projector_respects_constraint_and_bound(self) -> None:
@@ -384,6 +382,103 @@
             self.assertEqual(result["cohort"]["model_selection_roles"], ["development", "validation"])
             self.assertIn("locked-test model selection", result["claims_prohibited"])
 
+    def test_c1_observations_and_explicit_pulse_eligibility_are_distinct(self) -> None:
+        from msplatform.applications.oa_source_assessment import hold_source_assessment
+        from msplatform.cli import main
+
+        with tempfile.TemporaryDirectory() as directory:
+            root = Path(directory)
+            path = root / "source.csv"
+            fields = (
+                "particle_id event instrument_time_us x_mm y_mm z_mm "
+                "vx_m_per_s vy_m_per_s vz_m_per_s"
+            ).split()
+            models = []
+            for label, explicit_count in (
+                ("mixed", 80), ("none", 0), ("alive", None), ("omitted", None), ("blank", None)
+            ):
+                with self.subTest(label=label):
+                    is_series = label == "alive"
+                    extra_fields = (
+                        ["sample_index", "survival_status"] if is_series
+                        else [] if label == "omitted" else ["pulse_eligibility"]
+                    )
+                    with path.open("w", encoding="utf-8", newline="") as handle:
+                        writer = csv.writer(handle)
+                        writer.writerow([*fields, *extra_fields])
+                        for identifier in range(1, 161):
+                            extra = (
+                                [1, "alive"] if is_series else [] if label == "omitted" else
+                                [""] if label == "blank" else
+                                ["eligible" if identifier <= explicit_count else "ineligible"]
+                            )
+                            writer.writerow([
+                                identifier, "pre_pulse_time_series_state" if is_series else "pre_pulse_state",
+                                1.0, identifier / 100.0, 0.0, identifier / 80.0, identifier * 2.0,
+                                identifier / 10.0, 500.0 + identifier, *extra,
+                            ])
+                    store_root = root / label
+                    args = [
+                        "oa-source-assess", "--state-table", str(path), "--source-id", "test",
+                        "--cohort-salt", "c1-test", "--mother-particle-count", "200",
+                        "--bootstrap-replicates", "10", "--bootstrap-seed", "7",
+                        "--artifact-root", str(store_root), "--reserve-bytes", "8000000",
+                        *(["--time-series-sample-index", "1"] if is_series else []),
+                    ]
+                    from contextlib import redirect_stderr, redirect_stdout
+                    from io import StringIO
+                    stdout, stderr = StringIO(), StringIO()
+                    with redirect_stdout(stdout), redirect_stderr(stderr):
+                        try:
+                            status = main(args)
+                        except SystemExit as error:
+                            status = error.code
+                    if label in ("omitted", "blank"):
+                        self.assertEqual(status, 2)
+                        self.assertIn(
+                            "lacks pulse eligibility" if label == "omitted" else "must be eligible or ineligible",
+                            stderr.getvalue(),
+                        )
+                        self.assertEqual(stdout.getvalue(), "")
+                        continue
+
+                    self.assertEqual(status, 0, stderr.getvalue())
+                    published = json.loads(stdout.getvalue())
+                    with hold_source_assessment(
+                        ArtifactStore(store_root), published["store_run_id"]
+                    ) as (result, tables, _):
+                        self.assertEqual(result["schema_version"], 3)
+                        self.assertEqual(result["qualification"], "DETECTOR_BLIND_SOURCE_ONLY")
+                        self.assertEqual(result["evidence_tier"], "DEVELOPMENT_ONLY")
+                        self.assertEqual(sum(result["cohort"]["counts"].values()), 160)
+                        self.assertEqual(result["cohort"]["model_selection_roles"], ["development", "validation"])
+                        self.assertIn("locked-test model selection", result["claims_prohibited"])
+                        self.assertEqual(result["mother_cohort"]["observed_pre_pulse_fraction"], 0.8)
+                        self.assertEqual(result["mother_cohort"]["unobserved_or_lost_count"], 40)
+                        self.assertEqual(result["mother_cohort"]["pulse_eligibility"], dict(
+                            basis="alive_at_selected_checkpoint_only" if is_series else "explicit_particle_flags",
+                            explicit_eligible_count=explicit_count,
+                            explicit_ineligible_count=None if is_series else 160 - explicit_count,
+                            explicit_denominator_count=None if is_series else 160,
+                            explicit_fraction_among_observed=None if is_series else explicit_count / 160,
+                            observed_alive_count=160 if is_series else None,
+                        ))
+                        self.assertEqual(tables["state"]["particle_id"].to_pylist(), list(range(1, 161)))
+                        self.assertEqual(
+                            tables["state"]["pulse_eligibility"].to_pylist(),
+                            [is_series or identifier <= explicit_count for identifier in range(1, 161)],
+                        )
+                        models.append((result["selected_model"], {
+                            kind: tables[kind].to_pylist() for kind in ("model", "covariance", "modes")
+                        }))
+                    self.assertEqual(
+                        (Path(published["store_run_path"]) / "inputs" / "source.csv").read_bytes(),
+                        path.read_bytes(),
+                    )
+            self.assertEqual(len(models), 3)
+            self.assertEqual(models[0], models[1])
+            self.assertEqual(models[0], models[2])
+
     def test_c1_restart_input_requires_a_detector_blind_materialization_receipt(self) -> None:
         with tempfile.TemporaryDirectory() as directory:
             root = Path(directory)
--- a/src/msplatform/components/single_reflection_oa_tof/docs/publication/paper_1_jasms/stage_c1_source_contract.md
+++ b/src/msplatform/components/single_reflection_oa_tof/docs/publication/paper_1_jasms/stage_c1_source_contract.md
@@ -13,9 +13,11 @@
 文件名、schema 字段或首次已经给出全称的括号中，不能单独承担科学含义。
 
 本阶段已实现确定性ID cohort分配、affine/受限二次条件均值候选、shrinkage残差协方差和detector-blind
-validation选择。阶段 1 分析还会报告条件分箱协方差、残差主模态bootstrap稳定性、二维横向发射度和脉冲适格率。
-输入读取器只接受同一`instrument_time_us`、明确OA pre-pulse事件、完整六维状态和逐粒子
-`pulse_eligibility`的冻结表；它保留全表，不会静默丢弃不适格粒子。
+validation选择。阶段 1 分析还会报告条件分箱协方差、残差主模态bootstrap稳定性和二维横向发射度。
+当前报告单列观测覆盖（观测数／母群数）；显式标记的输入另列观测粒子的适格、不适格计数及适格占比，
+不评价未观察粒子的适格性。若显式选择一个时序样本，只报告该时刻观察到的存活粒子数，不据此推断脉冲适格。
+输入均须有明确 OA pre-pulse 事件、共同仪器时刻和完整六维状态；直接检查点还须有逐粒子适格标记。
+适格标记不会改变用于拟合的观测粒子子集。旧版报告中的模型字段不能解释为真实适格率。
 
 ## 当前资格与重新进入条件
 
```
