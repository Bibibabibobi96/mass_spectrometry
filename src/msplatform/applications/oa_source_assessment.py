"""Independent detector-blind source diagnostics and explicit axial comparisons.

Every publication uses the selected ArtifactStore. Development data never grants
prospectivity, an old research-stage receipt or additional-control authorization.
"""

from __future__ import annotations
from contextlib import contextmanager, ExitStack
from dataclasses import asdict
import csv
import json
from pathlib import Path
from importlib.resources import files
import re
import shutil
import numpy as np

from msplatform.inputs.oa_source_assessment import (
    OaSourceAssessmentRequest,
    OaSourceConditionComparisonRequest,
    OaAxialFocusabilityRequest,
    OaRealFieldSelectionRequest,
)
from msplatform.results.oa_pre_pulse_source import load_frozen_pre_pulse_source
from msplatform.results.oa_source_assessment import (
    write_source_products, read_source_product, write_axial_rows, write_field_selection_rows, ROLES,
)
from msplatform.components.single_reflection_oa_tof.source_cohorts import assign_detector_blind_cohorts
from msplatform.assembly.models.oa_tof.conditional_focusability import assess_source_condition
from msplatform.assembly.models.oa_tof.axial_focusability import AxialFocusSource, evaluate_axial_focusability
from msplatform.io.manifest_records import file_record, guarded_input_records, verify_record
from msplatform.execution.owner import store_growth_accountant
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.execution.inputs import resolve_python_module_sources
from msplatform.assembly.models.oa_tof.real_field_sensitivity import evaluate_paired_field_sensitivity
from msplatform.assembly.models.oa_tof.real_field_selection import select_field_controls
from msplatform.io.strict_json import load_json_object


def _safe(value):
    if isinstance(value, dict):
        return {key: _safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_safe(item) for item in value]
    if isinstance(value, np.ndarray):
        return _safe(value.tolist())
    if isinstance(value, np.generic):
        return _safe(value.item())
    if isinstance(value, float) and not np.isfinite(value):
        return None
    return value


def _implementation():
    names = (
        "msplatform.applications.oa_source_assessment",
        "msplatform.inputs.oa_source_assessment",
        "msplatform.results.oa_source_assessment",
        "msplatform.results.oa_pre_pulse_source",
        "msplatform.components.single_reflection_oa_tof.source_cohorts",
        "msplatform.assembly.models.oa_tof.conditional_focusability",
        "msplatform.assembly.models.oa_tof.axial_focusability",
        "msplatform.assembly.models.oa_tof.real_field_sensitivity",
        "msplatform.assembly.models.oa_tof.real_field_selection",
        "msplatform.assembly.models.oa_tof.ideal_time_of_flight",
        "msplatform.components.orthogonal_accelerator.three_zone_ideal_theory",
        "msplatform.contracts.particle_physics",
    )
    result = {
        name: file_record(path, "required_evidence") for name, path in resolve_python_module_sources(names).items()
    }
    for name in ("reference.json", "electron.json"):
        result["physics/data/" + name] = file_record(
            Path(str(files("msplatform").joinpath("physics/data/" + name))), "required_evidence"
        )
    return result


def _publish(store, budget, records, build):
    if type(budget) is not int or budget <= 0:
        raise ValueError("budget_bytes must be positive")
    code = _implementation()
    with guarded_input_records((*records.values(), *code.values())):
        run_id, work = store.begin_run()
        with store.run_writer(run_id):
            try:
                with store.reserve(budget) as reservation:
                    store.mark_running(run_id)
                    account = store_growth_accountant(store, reservation, budget, work)
                    inputs = {}
                    for name, record in {
                        **records,
                        **{
                            "implementation/" + name + (".py" if name.startswith("msplatform.") else ""): value
                            for name, value in code.items()
                        },
                    }.items():
                        target = work / "inputs" / name
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(record["path"], target)
                        verify_record("frozen source diagnostic", dict(record, path=str(target)))
                        inputs[name] = file_record(target, recorded_path=Path("inputs") / name)
                    result = work / "results"
                    result.mkdir()
                    report = build(result, inputs)
                    write_json_atomic(result / "source_diagnostic_report.json", _safe(report), allow_nan=False)
                    write_json_atomic(
                        work / "summary.json",
                        dict(
                            schema_version=1,
                            role="oa_source_diagnostic_publication",
                            status="success",
                            report=file_record(
                                result / "source_diagnostic_report.json",
                                recorded_path=Path("results/source_diagnostic_report.json"),
                            ),
                            research_authorization=False,
                        ),
                        allow_nan=False,
                    )
                    account(work)
                    _, published = store.publish_run(work, run_id=run_id)
                return dict(
                    store_run_id=run_id,
                    store_run_path=str(published),
                    report_path=str(published / "results/source_diagnostic_report.json"),
                    research_authorization=False,
                    conclusion=report.get("conclusion"),
                )
            except BaseException as error:
                if store.run_status(run_id)["execution_status"] == "running":
                    store.finish_run(
                        run_id, "cancelled" if isinstance(error, KeyboardInterrupt) else "failed", reason=str(error)
                    )
                error.add_note("Store run_id: " + run_id)
                raise


def _source_census(mother_count, eligibility, *, time_series_sample_index):
    observed = len(eligibility)
    explicit = time_series_sample_index is None
    eligible = int(np.count_nonzero(eligibility)) if explicit else None
    return dict(
        count=mother_count,
        screened_count=mother_count,
        observed_pre_pulse_count=observed,
        not_observed_pre_pulse_count=mother_count - observed,
        observed_pre_pulse_fraction=observed / mother_count,
        pulse_eligibility=dict(
            basis="explicit_particle_flags" if explicit else "alive_at_selected_checkpoint_only",
            explicit_eligible_count=eligible,
            explicit_ineligible_count=observed - eligible if explicit else None,
            explicit_denominator_count=observed if explicit else None,
            explicit_fraction_among_observed=eligible / observed if explicit else None,
            observed_alive_count=None if explicit else observed,
        ),
    )


def assess_source(request: OaSourceAssessmentRequest, *, artifact_store, budget_bytes):
    with guarded_input_records(_implementation().values()):
        if type(request) is not OaSourceAssessmentRequest:
            raise TypeError("expected OaSourceAssessmentRequest")
        path = Path(request.state_table["path"])
        with guarded_input_records((request.state_table,)) as verify:
            with path.open(encoding="utf-8-sig", newline="") as stream:
                fields = next(csv.reader(stream), [])
            if "event" not in fields and "state_event" not in fields:
                raise ValueError(
                    "Event-less vintage restart requires separate archived receipt inspection, not a current source author"
                )
            source = load_frozen_pre_pulse_source(path, time_series_sample_index=request.time_series_sample_index)
            verify()
            if source.particle_ids.size > request.mother_particle_count:
                raise ValueError("observed source exceeds declared mother")
            source_id = request.source_id
            cohort_salt = request.cohort_salt
            mother_particle_count = request.mother_particle_count
            bootstrap_replicates = request.bootstrap_replicates
            bootstrap_seed = request.bootstrap_seed
            cohort = assign_detector_blind_cohorts(source.particle_ids, salt=cohort_salt)
            roles = np.asarray([item.role for item in cohort], dtype=object)
            counts = {
                role: int(np.sum(roles == role))
                for role in ("development", "validation", "optimization", "locked_test")
            }
            development = roles == "development"
            validation = roles == "validation"
            if int(np.sum(development)) < 32 or int(np.sum(validation)) < 8:
                raise ValueError("detector-blind development/validation cohorts are too small")
            # z is the declared conditional coordinate.  The full canonical six-vector
            # remains the response; no detector arrival, candidate, or control value is read.
            state_names = source.state_names
            assessment = assess_source_condition(
                development_condition=source.state[development, 2:3],
                development_state=source.state[development],
                validation_condition=source.state[validation, 2:3],
                validation_state=source.state[validation],
                condition_names=("z_mm",),
                state_names=state_names,
                bootstrap_replicates=bootstrap_replicates,
                bootstrap_seed=bootstrap_seed,
            )
            model = assessment.selected_model
            details = dict(
                selected_model=dict(
                    degree=model.degree,
                    effective_sample_count=model.effective_sample_count,
                    tail_fraction=model.tail_fraction,
                    residual_rms=model.residual_rms.tolist(),
                    transverse_emittance_x_mm_m_per_s=model.transverse_emittance_x_mm_m_per_s,
                    transverse_emittance_y_mm_m_per_s=model.transverse_emittance_y_mm_m_per_s,
                ),
                covariance_bins=[
                    dict(
                        lower_condition=item.lower_condition,
                        upper_condition=item.upper_condition,
                        sample_count=item.sample_count,
                        covariance=item.covariance.tolist(),
                    )
                    for item in assessment.covariance_bins
                ],
                residual_modes=dict(
                    variance=assessment.residual_mode_variance.tolist(),
                    bootstrap_alignment_lower_95=assessment.residual_mode_bootstrap_alignment.tolist(),
                ),
            )

            def build(directory, inputs):
                selected = dict(details["selected_model"])
                selected.pop("residual_rms")
                return dict(
                    schema_version=3,
                    role="oa_source_assessment",
                    status="complete",
                    qualification="DETECTOR_BLIND_SOURCE_ONLY",
                    evidence_tier="DEVELOPMENT_ONLY",
                    research_authorization=False,
                    source_id=source_id,
                    state_input=inputs["source.csv"],
                    anchor=dict(
                        instrument_time_us=source.instrument_time_us,
                        time_series_sample_index=request.time_series_sample_index,
                    ),
                    mother_cohort=_source_census(
                        mother_particle_count, source.pulse_eligibility,
                        time_series_sample_index=request.time_series_sample_index,
                    ),
                    cohort=dict(
                        salt=cohort_salt,
                        counts=counts,
                        model_selection_roles=["development", "validation"],
                        prohibited_from_model_selection=["optimization", "locked_test"],
                    ),
                    selected_model=selected,
                    products=write_source_products(directory, source, roles, details),
                    bootstrap=dict(replicates=bootstrap_replicates, seed=bootstrap_seed),
                    claims_prohibited=[
                        "detector performance",
                        "resolution",
                        "design optimization",
                        "locked-test model selection",
                        "Formal claim",
                        "prospective research authorization",
                    ],
                )

            verify()
            return _publish(artifact_store, budget_bytes, {"source.csv": request.state_table}, build)


@contextmanager
def hold_source_assessment(store, run_id):
    if not isinstance(run_id, str) or not re.fullmatch(r"[0-9a-f]{32}", run_id):
        raise ValueError("source assessment requires an explicit Store run ID")
    root = store.inspect_run(run_id)
    manifest = file_record(root / "run_manifest.json", "required_evidence")
    with guarded_input_records((manifest,)):
        document = json.loads((root / "run_manifest.json").read_text(encoding="utf-8"))
        if any(not (root / name).resolve().is_relative_to(root.resolve()) for name in document["files"]):
            raise ValueError("source diagnostic member escapes its Store owner")
        records = {name: dict(value, path=str(root / name)) for name, value in document["files"].items()}
        with guarded_input_records(records.values()):
            report = json.loads((root / "results/source_diagnostic_report.json").read_text())
            if (
                report.get("schema_version") != 3
                or report.get("role") != "oa_source_assessment"
                or report.get("status") != "complete"
                or report.get("evidence_tier") != "DEVELOPMENT_ONLY"
                or report.get("research_authorization") is not False
            ):
                raise ValueError("only current source-only Store diagnostics are admitted")
            tables = {
                kind: read_source_product(root / "results", ref, kind=kind) for kind, ref in report["products"].items()
            }
            if set(tables) != {"state", "model", "covariance", "modes"}:
                raise ValueError("source diagnostic products differ")
            state = tables["state"]
            roles = state["cohort_role"].to_pylist()
            mother_count = report["mother_cohort"]["count"]
            sample_index = report["anchor"]["time_series_sample_index"]
            eligibility = state["pulse_eligibility"].to_pylist()
            if (
                type(mother_count) is not int
                or not 0 < state.num_rows <= mother_count
                or (sample_index is not None and not all(eligibility))
                or report["mother_cohort"] != _source_census(
                    mother_count, eligibility, time_series_sample_index=sample_index
                )
                or {role: roles.count(role) for role in ROLES} != report["cohort"]["counts"]
                or roles
                != [
                    item.role
                    for item in assign_detector_blind_cohorts(
                        state["particle_id"].to_pylist(), salt=report["cohort"]["salt"]
                    )
                ]
                or report["selected_model"]["degree"] not in (1, 2)
                or report["cohort"]["model_selection_roles"] != ["development", "validation"]
                or report["cohort"]["prohibited_from_model_selection"] != ["optimization", "locked_test"]
            ):
                raise ValueError("source diagnostic cohort census or model policy differs")
            for table in tables.values():
                if (
                    json.loads(table.schema.metadata[b"msplatform"])["recorded_instrument_time_us"]
                    != report["anchor"]["instrument_time_us"]
                ):
                    raise ValueError("source diagnostic clock differs")
            yield (
                report,
                tables,
                dict(run_id=run_id, manifest=manifest, report=records["results/source_diagnostic_report.json"]),
            )
            if store.inspect_run(run_id) != root:
                raise ValueError("source Store publication changed")


def select_recorded_field_controls(request: OaRealFieldSelectionRequest, *, artifact_store, budget_bytes):
    """Publish an independent detector-blind diagnostic, without native or research authority."""
    if type(request) is not OaRealFieldSelectionRequest:
        raise TypeError("expected OaRealFieldSelectionRequest")
    with guarded_input_records(_implementation().values()):
        with hold_source_assessment(artifact_store, request.source_run_id) as (source, tables, reference):
            records = {"pool.json": request.pool, "paired_observations.json": request.paired_observations,
                       "source_report.json": reference["report"], "source_manifest.json": reference["manifest"]}
            with ExitStack() as held:
                verify = held.enter_context(guarded_input_records(records.values()))
                pool = load_json_object(Path(request.pool["path"]))
                if (type(pool.get("schema_version")) is not int or pool["schema_version"] != 1
                        or pool.get("role") != "oa_bounded_physical_control_pool"
                        or pool.get("scientific_qualification") != "not_granted"
                        or pool.get("research_authorization") is not False):
                    raise ValueError("only a current bounded physical-control pool is admitted")
                ids = pool.get("alternative_ids")
                variants = pool.get("variants")
                if (not isinstance(ids, list) or not isinstance(variants, list)
                        or [row.get("alternative_id") for row in variants if isinstance(row, dict)] != ids
                        or len(variants) != len(ids)):
                    raise ValueError("physical-control pool alternatives differ")
                observations = load_json_object(Path(request.paired_observations["path"]))
                reduced = evaluate_paired_field_sensitivity(observations)
                declared = [observations["source_state"], observations["numerics"],
                            *[row["field_evidence"] for row in observations["alternatives"]]]
                if any(not Path(record["path"]).is_absolute() for record in declared):
                    raise ValueError("paired evidence requires explicit absolute file identities")
                held.enter_context(guarded_input_records(declared))
                state_record = dict(source["products"]["state"], path=str(
                    Path(reference["report"]["path"]).parent / source["products"]["state"]["path"]))
                if (observations["source_id"] != source["source_id"]
                        or observations["cohort_salt"] != source["cohort"]["salt"]
                        or observations["recorded_instrument_time_us"] != source["anchor"]["instrument_time_us"]
                        or Path(observations["source_state"]["path"]).resolve() != Path(state_record["path"]).resolve()
                        or observations["source_state"]["bytes"] != state_record["bytes"]
                        or observations["source_state"]["sha256"].upper() != state_record["sha256"].upper()
                        or observations["pool_sha256"].upper() != request.pool["sha256"].upper()):
                    raise ValueError("paired evidence is not bound to this source, cohort, clock and physical pool")
                rows = tables["state"].to_pylist()
                selected = [row for row in rows if row["particle_id"] == observations["reference_particle_id"]]
                if len(selected) != 1 or selected[0]["cohort_role"] != "optimization":
                    raise ValueError("paired reference particle must belong to this source optimization cohort")
                covariance_bins = [dict(sample_count=row["sample_count"], covariance=np.asarray(
                    row["covariance"]).reshape(6, 6)) for row in tables["covariance"].to_pylist()]
                scored = select_field_controls(covariance_bins=covariance_bins, state_scale=request.state_scale,
                                               gradients=reduced["alternatives"], alternative_ids=ids)
                # The existing Store source tables remain the sole canonical
                # source products; their held report/manifest carry their refs.
                records["numerics.json"] = observations["numerics"]
                records.update({f"field_evidence/{i}": row["field_evidence"]
                                for i, row in enumerate(observations["alternatives"])})

                def build(directory, inputs):
                    return dict(
                        schema_version=1, role="oa_recorded_field_selection", status="complete",
                        evidence_tier="DEVELOPMENT_ONLY", research_authorization=False,
                        native_producer_qualification="DECLARED_RECORDED_FILES_ONLY",
                        source_reference=reference, source_id=source["source_id"],
                        pool=inputs["pool.json"], paired_observations=inputs["paired_observations.json"],
                        state_scale=list(request.state_scale), state_names=reduced["state_names"],
                        state_units=observations["state_units"],
                        reference_particle_id=observations["reference_particle_id"],
                        recorded_instrument_time_us=observations["recorded_instrument_time_us"],
                        unweighted_selection=scored["unweighted_selection"],
                        source_whitened_selection=scored["source_whitened_selection"],
                        scores_product=write_field_selection_rows(directory, scored["rows"]),
                        claim_limit="Independent detector-blind selection diagnostic only; no prospective source, native validation, locked outcome or research approval.",
                    )

                verify()
                return _publish(artifact_store, budget_bytes, records, build)


def compare_source_conditions(request: OaSourceConditionComparisonRequest, *, artifact_store, budget_bytes):
    with guarded_input_records(_implementation().values()):
        if type(request) is not OaSourceConditionComparisonRequest:
            raise TypeError("expected source comparison request")
        with ExitStack() as held:
            sources = [
                held.enter_context(hold_source_assessment(artifact_store, value))
                for value in (request.first_run_id, request.second_run_id)
            ]
            reports = [item[0] for item in sources]
            if len({item["source_id"] for item in reports}) != 2:
                raise ValueError("source identifiers must be distinct")
            for report, tables, _ in sources:
                if (
                    report["mother_cohort"]["count"] < 1000
                    or report["mother_cohort"]["observed_pre_pulse_count"] < 1
                    or min(report["cohort"]["counts"].values()) < 1
                    or min(tables["modes"]["bootstrap_alignment_lower_95"].to_pylist(), default=0) <= 0
                ):
                    raise ValueError("original source stability/mother-cohort evidence is insufficient")

            def build(directory, inputs):
                return dict(
                    schema_version=1,
                    role="oa_source_condition_comparison",
                    status="complete",
                    conclusion="INCONCLUSIVE_REVISE",
                    research_authorization=False,
                    evidence_tier="DEVELOPMENT_ONLY",
                    source_references=[item[2] for item in sources],
                    missing_authority="Two fresh authenticated PROSPECTIVE source producers are unavailable; original mother>=1000 rule retained.",
                    source_summaries=[
                        dict(
                            source_id=item["source_id"],
                            anchor=item["anchor"],
                            mother_cohort=item["mother_cohort"],
                            cohort=item["cohort"],
                            selected_model=item["selected_model"],
                            products=item["products"],
                        )
                        for item in reports
                    ],
                )

            records = {"source_" + str(i) + ".json": value[2]["report"] for i, value in enumerate(sources)}
            return _publish(artifact_store, budget_bytes, records, build)


def evaluate_recorded_focusability(request: OaAxialFocusabilityRequest, *, artifact_store, budget_bytes):
    with guarded_input_records(_implementation().values()):
        if type(request) is not OaAxialFocusabilityRequest:
            raise TypeError("expected explicit axial focusability request")
        with ExitStack() as held:
            admitted = [
                held.enter_context(hold_source_assessment(artifact_store, value))
                for value in (request.first_run_id, request.second_run_id)
            ]
            designs = request.designs
            if designs[0].source != designs[1].source:
                raise ValueError("two/three-zone designs need the same explicit source scale")
            mq = request.mass_to_charge_th
            sources = []
            for report, tables, _ in admitted:
                state = tables["state"]
                sources.append(
                    AxialFocusSource(
                        report["source_id"],
                        state["particle_id"].to_numpy(),
                        state["z_mm"].to_numpy(),
                        state["vz_m_per_s"].to_numpy(),
                        np.asarray(state["cohort_role"].to_pylist()),
                        report["selected_model"]["degree"],
                        mq,
                        designs[0].source.center_extraction_position_mm,
                    )
                )
            evaluated = evaluate_axial_focusability(
                sources,
                designs,
                bootstrap_seed=request.bootstrap_seed,
                bootstrap_replicates=request.bootstrap_replicates,
                claim_target=request.claim_target,
            )

            def build(directory, inputs):
                metrics = dict(evaluated["metrics"])
                rows = metrics.pop("rows")
                return dict(
                    schema_version=1,
                    role="oa_axial_focusability_diagnostic",
                    status="complete",
                    conclusion=evaluated["conclusion"],
                    research_authorization=False,
                    claim_limit="Exact ideal axial diagnostic only; not C2_J3 or C3 authorization, full6D, real field or detector evidence.",
                    source_references=[item[2] for item in admitted],
                    metrics=metrics,
                    failures=evaluated["failures"],
                    claims_supported=evaluated["claims_supported"],
                    summary_nonfinite_policy="Nonfinite summary values are null (unavailable); full typed row values and failed gates are preserved.",
                    rows_product=write_axial_rows(directory, rows),
                )

            records = {"source_" + str(i) + ".json": item[2]["report"] for i, item in enumerate(admitted)}
            # Physical design is explicit immutable calculation input, not a legacy author.
            with __import__("tempfile").TemporaryDirectory(prefix="oa-explicit-design-") as temporary:
                path = Path(temporary) / "designs.json"
                write_json_atomic(
                    path,
                    dict(
                        schema_version=1,
                        role="oa_axial_focusability_designs",
                        mass_to_charge_th=mq,
                        designs=_safe([asdict(x) for x in designs]),
                    ),
                    allow_nan=False,
                )
                records["designs.json"] = file_record(path, "required_evidence")
                return _publish(artifact_store, budget_bytes, records, build)
