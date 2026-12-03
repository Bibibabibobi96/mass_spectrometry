"""Admit and publish explicit recorded RF comparisons from the selected Store."""

from __future__ import annotations

import json
from contextlib import ExitStack, contextmanager
from pathlib import Path

from msplatform.io.manifest_records import record_path


@contextmanager
def hold_comparison_run_sources(store, run_ids):
    """Select only current Store owners, keeping ready runs live during the read."""
    with ExitStack() as held:
        sources = {}
        for run_id in dict.fromkeys(run_ids):
            asset = store.native_run_status(run_id)
            state = asset["state"] if asset else None
            directory = None
            if asset:
                root = held.enter_context(store.claim(asset["asset_id"])) if state == "ready" else asset["path"]
                directory = root / "runs" / run_id
            sources[run_id] = dict(run_directory=directory, source_state=state)
        yield sources


def execute_recorded_comparison(request, *, artifact_store, budget_bytes: int) -> dict:
    """Publish a descriptive comparison of explicitly claimed, completed RF runs."""
    import math
    import sys
    from msplatform.execution.owner import publish_recorded_analysis
    from msplatform.inputs.rf_recorded_comparison import RFRecordedComparisonRequest
    from msplatform.inputs import rf_recorded_comparison as author
    from msplatform.io.manifest_records import file_record, verify_record, guarded_input_records
    from msplatform.io.strict_json import load_json_object
    from msplatform.analysis import numerical_observables as observations
    from msplatform.analysis.particles import rf_transport_comparison as metrics
    from msplatform.analysis.particles import rf_source_comparison as source_metrics
    from msplatform.results import rf_source_comparison as source_reader
    from msplatform.results import rf_exit_state as exit_reader
    from msplatform.applications import rf_series_comparison as series
    from msplatform.applications import rf_source_comparison as source_comparison
    from msplatform.applications import rf_exit_diagnostic as figures

    if type(request) is not RFRecordedComparisonRequest:
        raise TypeError("expected RFRecordedComparisonRequest")
    with ExitStack() as held:
        inputs, entries, states, run_ids, clocks, cohorts = {}, [], [], [], {}, {}
        for index, (label, record) in enumerate(request.sources):
            verify_record("source " + label, record)
            manifest_path = Path(record["path"]).resolve(strict=True)
            manifest = load_json_object(manifest_path)
            run_id = manifest.get("run_id")
            if (
                manifest.get("role") != "simulation_run_manifest"
                or manifest.get("project") != "rf_multipole_ion_optics"
                or manifest.get("status") != "success"
                or not isinstance(run_id, str)
            ):
                raise ValueError("recorded RF source manifest identity differs")
            if run_id in run_ids:
                raise ValueError("recorded RF comparison requires distinct source runs")
            selected = artifact_store.native_run_status(run_id)
            if selected is None or selected["state"] != "ready":
                raise ValueError("recorded RF source must be the exact ready run in this ArtifactStore")
            registered = (selected["path"] / "runs" / run_id / "run_manifest.json").resolve()
            if manifest_path != registered:
                raise ValueError("recorded RF source must be the exact ready run in this ArtifactStore")
            held.enter_context(artifact_store.claim_verified(selected["asset_id"]))
            records = [
                record,
                manifest["run_config"],
                *manifest.get("inputs", {}).values(),
                *manifest.get("outputs", []),
            ]
            normalized = []
            for item in records:
                value = dict(item, path=str(record_path(item, base_dir=manifest_path.parent)))
                normalized.append(value)
                inputs[f"source_{index:03d}_{len(normalized):03d}"] = value
            held.enter_context(guarded_input_records(normalized))
            if observations.solver_name(manifest) != "SIMION":
                raise ValueError("recorded RF comparisons currently require SIMION RF sources")
            data = observations.run_data(manifest_path)
            if data["project"] != "rf_multipole_ion_optics" or data["solver"] != "SIMION":
                raise ValueError("recorded RF comparisons currently require SIMION RF sources")
            config = data["config"]
            parameters = config.get("parameters", {})
            profile = parameters.get("design_profile_id")
            resolved = load_json_object(record_path(manifest["inputs"]["multipole_resolved_design"],
                                                   base_dir=manifest_path.parent))
            identity = resolved.get("identity", {})
            if not isinstance(profile, str) or identity.get("electrode_count") not in {4, 6, 8}:
                raise ValueError("recorded RF source lacks its structural design identity")
            if request.comparison == "source_model" and identity.get("electrode_count") != 8:
                raise ValueError("source-model comparison currently requires octupole sources")
            source_rows = source_reader.read_source_rows(manifest, manifest_path.parent)
            source_clock = {}
            for row in source_rows:
                particle = int(row["particle_id"])
                clock = float(row["birth_time_s"])
                mass, charge = float(row["mass_amu"]), int(row["charge_state"])
                if (
                    particle in source_clock
                    or not math.isfinite(clock)
                    or not math.isfinite(mass)
                    or mass <= 0
                    or charge == 0
                ):
                    raise ValueError("recorded RF source clock/species identity is invalid")
                source_clock[particle] = (clock, mass, charge)
            if sorted(source_clock) != data["source_particle_ids"]:
                raise ValueError("recorded RF source and observed particle-ID cohorts differ")
            clocks[label] = dict(
                birth_time_min_s=min(v[0] for v in source_clock.values()),
                birth_time_max_s=max(v[0] for v in source_clock.values()),
                source_sha256=manifest["inputs"]["particle_source"]["sha256"],
            )
            cohorts[label] = source_clock
            state_path = observations.manifest_record(
                manifest, observations.primary_state_filename(manifest, data["solver"])
            )
            states.append(exit_reader.load_exit_state(state_path, label))
            entries.append((label, manifest_path))
            run_ids.append(run_id)
        baseline = cohorts[request.baseline_label]
        for label, cohort in cohorts.items():
            if set(cohort) != set(baseline) or any(cohort[p][1:] != baseline[p][1:] for p in baseline):
                raise ValueError("recorded RF arms differ in mother particle IDs or species")
            if request.comparison == "exit_state" and cohort != baseline:
                raise ValueError("exit-state comparison requires the same source birth clocks and species")
        if request.comparison == "exit_state":
            document = series.analyze_series(entries, request.baseline_label)
            markdown = metrics.series_markdown_report(document)
        else:
            other = next(item for item in entries if item[0] != request.baseline_label)
            document = source_comparison.analyze_source_models(
                dict(entries)[request.baseline_label],
                other[1],
                baseline_label=request.baseline_label,
                candidate_label=other[0],
            )
            markdown = source_comparison.markdown_report(document)
        document["recorded_time_basis"] = dict(
            analysis="per-particle elapsed time from frozen source birth",
            absolute_epoch_qualification=False,
            source_models_may_have_different_birth_distributions=request.comparison == "source_model",
            arms=clocks,
        )
        document["source_manifests"] = {label: record for label, record in request.sources}
        code = [
            file_record(Path(module.__file__).resolve(), "required_evidence")
            for module in (
                sys.modules[__name__],
                author,
                observations,
                metrics,
                source_metrics,
                source_reader,
                exit_reader,
                series,
                source_comparison,
                figures,
            )
        ]
        prefix = "rf_" + request.comparison + "_" + request.output_label

        def build(work):
            names = [prefix + ".json", prefix + ".md", prefix + ".png", prefix + "_figure.json"]
            (work / names[0]).write_text(json.dumps(document, allow_nan=False, indent=2) + "\n", encoding="utf-8")
            (work / names[1]).write_text(markdown, encoding="utf-8")
            figures.export_figure(
                states,
                work / names[2],
                work / names[3],
                title="RF " + request.comparison.replace("_", " ") + " comparison",
                purpose="Recorded descriptive comparison; no new solver run or absolute epoch qualification",
                bin_count=request.bin_count,
                dpi=request.dpi,
                run_ids=run_ids,
            )
            figure_document = json.loads((work / names[3]).read_text(encoding="utf-8"))
            figure_document["figure"]["path"] = names[2]
            (work / names[3]).write_text(
                json.dumps(figure_document, allow_nan=False, indent=2) + "\n", encoding="utf-8"
            )
            return names

        names, store_run_id, published = publish_recorded_analysis(
            artifact_store,
            budget_bytes=budget_bytes,
            request=dict(
                schema_version=1,
                role="rf_recorded_comparison_request",
                comparison=request.comparison,
                inputs=inputs,
                code=code,
                sources=[dict(label=label, manifest=record) for label, record in request.sources],
                baseline_label=request.baseline_label,
                output_label=request.output_label,
                bin_count=request.bin_count,
                dpi=request.dpi,
                solver_execution="none",
            ),
            build=build,
        )
        return dict(
            status="succeeded",
            store_run_id=store_run_id,
            store_run_path=str(published),
            output_records={name: file_record(published / name) for name in names},
        )
