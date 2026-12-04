"""Analyze sealed recorded IP–prism focus observations under the common Store owner."""
from __future__ import annotations
from contextlib import ExitStack
from pathlib import Path
import shutil
from msplatform.inputs.ip_prism_recorded import RecordedPrismFocusRequest, validate_recorded_focus_selector
from msplatform.io.strict_json import load_json_object
from msplatform.analysis import ip_prism_recorded_focus as science
from msplatform.results import ip_prism_focus_sources as sources
from msplatform.results.ip_prism_recorded_source import read_completed_local_observations
from msplatform.results import ip_prism_recorded_focus as records
from msplatform.visualization import ip_prism_focus as figures
from msplatform.applications import ip_prism_transport_snapshots as lifecycle
from msplatform.io.manifest_records import file_record, guarded_input_records, verify_record
from msplatform.io.figure_export import export_figures
from msplatform.io.file_identity import file_sha256
from msplatform.execution.owner import store_growth_accountant
from msplatform.execution.recorded_file_removal import write_json_atomic


def _export_focus_figures(output: Path, named_figures) -> list[str]:
    """Publish prepared figures with the shared writer and bounded lifetime."""
    from matplotlib import pyplot as plt

    names = []
    for name, figure in named_figures:
        try:
            export_figures({output / name: figure}, formats=("png", "svg"), dpi=200, facecolor="white")
        finally:
            plt.close(figure)
        names.append(name)
    return names


def _write_result(output: Path, source_run: Path, resolved: dict, cases: list[dict], source_records: list[dict], final_output: Path) -> dict:
    prepared=science.prepare_focus(resolved,cases,sources._numerical_case_pairs(source_run,resolved,cases))
    tables=prepared["tables"];common=prepared["common"];aperture=prepared["aperture"];aperture_frame=prepared["aperture_frame"]
    table_records={}
    for name,rows in tables.items():
        record=records.write_focus_table(output/(name+".parquet"),name,rows)
        table_records[name]=dict(record,path=name+".parquet")
    standard_figures=_export_focus_figures(output,figures._figures(tables["plane_statistics"],tables["virtual_aperture_summary"],cases,tables["normal_global_paired_statistics"]))
    display_epoch=min(c["case"].get("pulse_time_us",c["case"]["source_epoch_us"]) for c in cases)
    transport_figures=_export_focus_figures(output,figures._transport_figures(cases,tables["plane_statistics"],tables["simultaneous_positions"],display_epoch))
    reference_figure="zero_field_reference_comparison"
    _export_focus_figures(output,[(reference_figure,figures._zero_field_figure(cases,tables["actual_zero_field_paired_statistics"]))])
    lifecycle_snapshots=lifecycle.export_transport_snapshots(output,cases,display_epoch)
    for name,record in lifecycle_snapshots["tables"].items():
        record["path"]=str(final_output/(name+".parquet"))
    physical_cases = [c["case"]["case_id"] for c in cases if c["case"].get("physical_aperture") is not None]
    physical_scope = ("Includes actual physical-aperture field cases, with independent additional virtual selectors"
                      if physical_cases else "No physical-aperture field case; independent virtual selectors only")
    summary = dict(schema_version=2, role="actual_local_field_focus_diagnostics", common_extracted_ids=sorted(common),
                   common_count=len(common), reference_case_id=aperture["reference_case_id"],
                   observation_overshoot_count=sum(len(c["overshoots"]) for c in cases),
                   unbounded_post_terminal_observation_count=sum(not r["bounded_interpolation_halo"] for c in cases for r in c["overshoots"]),
                   case_counts=[dict(case_id=c["case"]["case_id"], source_count=len(c["births"]), mother_count=len(c["census"]), exit_count=len(c["planes"]["p1_exit"])) for c in cases],
                   physical_aperture_case_ids=physical_cases,
                   aperture_frame=aperture_frame,
                   figure_names=[*standard_figures, *transport_figures, reference_figure, *lifecycle_snapshots["figure_names"]],
                   transport_snapshot_times_us=lifecycle_snapshots["times_us"],
                   actual_minima_table="sampled_minima.parquet", zero_field_minima_table="zero_field_minima.parquet",
                   actual_spatial_minima_table="sampled_spatial_minima.parquet",
                   zero_field_scope="Analytic constant-velocity counterfactual from actual births/absolute clocks; no fields, conductors, collisions or actual survival; not actual local focus or MR performance",
                   scope="Actual bounded saved-state crossings; "+physical_scope+"; no MR resolving-power claim")
    metadata = dict(summary, source_contract_sha256=file_sha256(source_run / "inputs/resolved_study.json"),
                    code_sha256=file_sha256(Path(__file__)),
                    normal_planes="One explicit reference case; mean actual arrival positions and velocities; common fixed geometric planes, no case recentering; paired statistics use identical IDs in both plane definitions",
                    cohort_definition="Own extracted IDs are fixed upstream IP exit/birth IDs; common is their fixed intersection, never reselected by downstream survival; transmission_exit denominator is upstream IP exit count",
                    normal_terminal_support="No extrapolation past terminal, including terminal exit plane: tilted exit plane may have missing crossings",
                    interpolation_bound="Adjacent saved-state gap <= sample_interval_us + maximum_step_us + 8*float64_epsilon*max(abs(endpoint_times)); cadence is tested after each actual step",
                    widths="Population SD and direct quantiles; no Gaussian FWHM; complete tails",
                    sampled_minima="Available-arrival observation minimum separated from >=2-ion fixed complete-cohort contiguous-interval minima; no survival-based focus claim; interval and scan boundaries and plane spacings explicit",
                    aperture_center=("Declared world x/y at fixed global z; actual global-z event state, fixed x/y basis"
                                     if aperture_frame == "global_z" else "Declared world x/y at reference global z, orthogonally projected onto fixed normal plane"),
                    virtual_apertures="Independent alternative thin position selectors; velocities/energy unchanged; slit unlimited x iff null",
                    numerical_comparisons="Same frozen source/census content, species/counts, absolute clocks, registration, physical CSG/aperture, pose, held IP values_v15/evaluation_time_us/basis and prism voltage; labels, source/field paths, grid and dt do not define physics identity. Derived aperture grid_representation and GEM subtraction-tool metadata are removed; physical solids/cutouts/specification remain. Same-ID differences are numerical sensitivity, not convergence qualification.",
                    numerical_comparison_projection_paths=[str(path) for path in sources.contour_projection_paths(resolved).values()])
    metadata["static_field_scope"] = "Fixed measured exit states in held post-extraction RF-zero local electrostatic field; does not test remote HP/guide RF or upstream extraction feedback"
    metadata["raw_observations"] = "All real samples, including post-terminal halo, retained in raw Hamiltonian scope and observation_overshoot table; canonical interpolation never uses observations after terminal; out-of-bound observations explicitly counted, never silently deleted"
    metadata["transport_figures"] = "Actual exit clouds/time-energy, along-plane spatial/angular/energy widths and five common all-active time snapshots; case rows or design small multiples; no survival-based source redefinition"
    metadata["full_transport_snapshots"] = lifecycle_snapshots
    metadata["display_time_origin_us"] = display_epoch
    metadata["physical_aperture_scope"] = physical_scope
    metadata["virtual_aperture_figures"] = "One six-panel figure per case and selector plane, using only existing cut statistics: frame-local x/y angles and positions, absolute time SD and kinetic-energy SD. Circle/y-slit differ by marker, line and color; unfiltered arrivals retained. Plane, center, widths, source/arrival counts and per-width count tables explicit. No different planes are superposed."
    metadata["zero_field_reference"] = "Separate zero_field_* tables project all fixed exit/birth IDs onto the same declared global-z scan. Upstream non-handoffs and unreachable references remain decisions; analytic references are not actual trajectory extrapolation or physical survival. No waist optimization is performed."
    metadata["actual_zero_field_pairing"] = "Widths compare identical IDs at each plane, for fixed own/common upstream cohorts; actual/reference available counts, paired counts and all missing IDs explicit. Paired minima are not used to redefine actual sampled_minima. Delta t/xyz = actual minus analytic reference; all instrument clocks retained. Figure uses the fixed common upstream cohort, with per-plane intersection exposed by count panel; width curves omit paired N<2 while canonical population moments and counts remain."

    metadata.update(format=records.FORMAT,tables=table_records,source_records=source_records,
                    source_manifest=file_record(source_run/"run_manifest.json"),new_solver_execution=False)
    write_json_atomic(output/"metadata.json",metadata,allow_nan=False)
    return summary


def analyze_recorded_focus(request: RecordedPrismFocusRequest, *, artifact_store, budget_bytes: int) -> dict:
    """Publish full recorded focus science without changing originals or launching a solver."""
    if type(request) is not RecordedPrismFocusRequest:raise TypeError("expected RecordedPrismFocusRequest")
    if type(budget_bytes) is not int or budget_bytes<=0:raise ValueError("budget_bytes must be a positive integer")
    source_run=request.source_run
    request.validate_artifact_root(artifact_store.root)
    manifest_record=file_record(source_run/"run_manifest.json")
    with ExitStack() as stack:
        stack.enter_context(guarded_input_records([manifest_record]))
        resolved,consumed,qualification,_,reference=read_completed_local_observations(source_run)
        if resolved["role"]!="resolved_ip_prism_contour_focus_study":
            raise ValueError("recorded focus requires the exact recorded contour observation contract")
        paths=[source_run/"inputs/resolved_study.json",source_run/"run_config.json"]
        for spec in resolved["cases"]:
            directory=Path(spec["directory"])
            paths.extend(directory/name for name in ("events.csv","samples.csv","geometry.json"))
            if (directory/"lens_contacts.csv").is_file():paths.append(directory/"lens_contacts.csv")
            paths.extend(Path(spec[key]) for key in ("source_csv","source_census_csv"))
        paths.extend(sources.contour_projection_paths(resolved).values())
        for path in dict.fromkeys(paths):
            if path!=source_run/"run_config.json":reference(path.relative_to(source_run).as_posix())
            consumed[str(path)]=file_record(path)
        override_record=None
        if request.analysis_contract is not None:
            override_record=file_record(request.analysis_contract)
            stack.enter_context(guarded_input_records([override_record]))
            replacement=load_json_object(request.analysis_contract)
            immutable=lambda c:{k:v for k,v in c.items() if k not in {"aperture_comparison","claim"}}
            if immutable(replacement)!=immutable(resolved["contract"]):
                raise ValueError("recorded analysis may change only aperture comparison and claim; physical/numerical inputs must remain identical")
            validate_recorded_focus_selector(replacement)
            resolved["contract"]=replacement
            consumed[str(request.analysis_contract)]=override_record
        source_records=[manifest_record,*consumed.values()]
        verify=stack.enter_context(guarded_input_records(source_records))
        cases=[sources._load_case(source_run,spec,resolved["contract"]["observation_planes"]) for spec in resolved["cases"]]
        verify()
        run_id,work=artifact_store.begin_run()
        with artifact_store.run_writer(run_id):
            try:
                with artifact_store.reserve(budget_bytes) as reservation:
                    artifact_store.mark_running(run_id)
                    account=store_growth_accountant(artifact_store,reservation,budget_bytes,work)
                    inputs=work/"inputs";inputs.mkdir()
                    for source,name in ((source_run/"run_manifest.json","source_manifest.json"),(source_run/"inputs/resolved_study.json","recorded_input.json")):
                        target=inputs/name;shutil.copyfile(source,target)
                        verify_record("frozen focus input",dict(file_record(source),path=str(target)))
                    if override_record is not None:
                        frozen=inputs/"analysis_contract.json";shutil.copyfile(request.analysis_contract,frozen)
                        verify_record("frozen selector authority",dict(override_record,path=str(frozen)))
                    write_json_atomic(inputs/"source_binding.json",dict(source_records=source_records,native_completion_qualification=qualification),allow_nan=False)
                    output=work/"results/recorded_focus";output.mkdir(parents=True)
                    final_output=artifact_store.root/str(artifact_store.run_status(run_id)["run_path"])/"results/recorded_focus"
                    summary=_write_result(output,source_run,resolved,cases,source_records,final_output)
                    verify();account(work)
                    _,published=artifact_store.publish_run(work,run_id=run_id)
                return dict(store_run_id=run_id,store_run_path=str(published),metadata=str(published/"results/recorded_focus/metadata.json"),summary=summary,new_solver_execution=False)
            except BaseException as error:
                status=artifact_store.run_status(run_id)["execution_status"]
                if status=="running":artifact_store.finish_run(run_id,"failed",reason=str(error))
                elif status=="queued":artifact_store.set_queued_reason(run_id,str(error))
                error.add_note("Store run_id: "+run_id)
                raise
