"""Read explicit sampled fields and publish the transverse reference diagnostics."""
from __future__ import annotations
import json
from contextlib import contextmanager, nullcontext
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from msplatform.analysis.oa_accelerator_field import METRICS, analyze
from msplatform.io.manifest_records import file_record, guarded_input_records
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.results.oa_transverse_field import CURVE_FILENAME, REPORT_FILENAME, read_transverse_samples, write_transverse_curve


def _write_transverse_field(input_path: Path, baseline_path: Path, *, output_dir: Path, sample_record: dict | None = None) -> dict:
    """Use the baseline's source width; this is a closed-shield reference only."""
    input_path, baseline_path, output_dir = Path(input_path), Path(baseline_path), Path(output_dir)
    outputs = [output_dir / name for name in (
        CURVE_FILENAME, REPORT_FILENAME,
        "transverse_field_uniformity.png")]
    if sample_record is not None and Path(sample_record["path"]) != input_path:
        raise ValueError("Saved transverse sample selection differs from the explicit input")
    records = [sample_record if sample_record is not None else file_record(input_path, 'required_evidence'),
               file_record(baseline_path, 'required_evidence')]
    with guarded_input_records(records, output_paths=outputs) as verify_inputs:
        baseline = json.loads(baseline_path.read_text(encoding="utf-8-sig"))
        verify_inputs()
        formal_half_width = float(baseline["particle_source"]["size_y_mm"]) / 2.0
        samples = (read_transverse_samples(sample_record).to_pandas()
                   if sample_record is not None else pd.read_csv(input_path))
        verify_inputs()
        envelope, report = analyze(samples, formal_half_width)
        output_dir.mkdir(parents=True, exist_ok=True)
        verify_inputs()
        report.update(schema_version=2, curve_product=write_transverse_curve(output_dir, envelope),
                      inputs={"samples": records[0], "baseline": records[1]})
        figure, axes = plt.subplots(3, 1, figsize=(7.2, 8.5), sharex=True)
        for axis, metric in zip(axes, METRICS):
            axis.semilogy(envelope["abs_y_mm"], np.maximum(envelope[metric], 1e-16), "o-")
            axis.axhline(max(report["thresholds"][metric], 1e-16), color="tab:red", linestyle="--")
            axis.axvline(formal_half_width, color="tab:gray", linestyle=":")
            axis.set_ylabel(metric.replace("_relative_rms", ""))
            axis.grid(True, alpha=0.25)
        axes[-1].set_xlabel("Absolute transverse offset |y| [mm]")
        figure.suptitle("oaTOF accelerator transverse field uniformity reference")
        figure.tight_layout()
        try:
            figure.savefig(outputs[2], dpi=220)
        finally:
            plt.close(figure)
        verify_inputs()
        write_json_atomic(outputs[1], report)
        return report


@contextmanager
def _selected_transverse_samples(store, manifest_path):
    """Claim the ready sampling run and resolve its one sealed typed sample."""
    from msplatform.execution.native_source_guard import store_manifest_asset
    from msplatform.io.manifest_records import (
        named_manifest_record, record_path, require_completed_terminal_publication, validate_file_record,
    )
    from msplatform.io.strict_json import load_json_object
    from msplatform.results.oa_transverse_field import SAMPLE_FILENAME, SAMPLE_KIND

    asset_id = store_manifest_asset(store, manifest_path)
    if asset_id is None or manifest_path.name != "run_manifest.json":
        raise ValueError("Current transverse samples require a registered Store run manifest")
    with store.claim_verified(asset_id) as asset:
        run = manifest_path.parent
        if run.parent != asset / "runs":
            raise ValueError("Transverse sampling manifest has a different Store owner")
        require_completed_terminal_publication(manifest_path)
        manifest = load_json_object(manifest_path)
        if (manifest.get("mode") != "oa_saved_transverse_sampling"
                or manifest.get("run_id") != run.name or manifest.get("status") != "success"):
            raise ValueError("Expected a successful current OA transverse sampling run")
        outputs = manifest.get("outputs")
        summary = validate_file_record(named_manifest_record(outputs, "summary.json"), "sampling summary")
        sample = validate_file_record(named_manifest_record(outputs, SAMPLE_FILENAME), "sealed transverse sample")
        base = run / "results" / SAMPLE_FILENAME
        if record_path(summary, base_dir=run) != run / "summary.json" or record_path(sample, base_dir=run) != base:
            raise ValueError("Transverse sample records differ from the selected run")
        summary["path"] = str(run / "summary.json")
        sample["path"] = str(base)
        manifest_record = file_record(manifest_path, "required_evidence")
        with guarded_input_records((manifest_record, summary, sample)):
            details = load_json_object(Path(summary["path"]))
            if (details.get("status") != "success" or details.get("run_id") != run.name
                    or details.get("writers_stopped") is not True):
                raise ValueError("Current transverse sampling summary is not a stopped successful run")
            advertised = validate_file_record(details.get("samples"), "advertised transverse sample")
            if (advertised.get("format") != SAMPLE_KIND or record_path(advertised, base_dir=run) != base
                    or advertised["bytes"] != sample["bytes"] or advertised["sha256"].lower() != sample["sha256"].lower()):
                raise ValueError("Stage summary does not bind the sealed transverse sample")
            yield dict(sample, format=SAMPLE_KIND), {"sampling_manifest": manifest_record, "sampling_summary": summary}


def calculate_transverse_field(request, *, artifact_store, budget_bytes: int) -> dict:
    """Publish the single recorded transverse diagnostic through the common Store."""
    import os
    import sys
    from msplatform.inputs.oa_transverse_field import TransverseFieldRequest
    from msplatform.inputs import oa_transverse_field as request_module
    from msplatform.analysis import oa_accelerator_field as science
    from msplatform.results import oa_transverse_field as result_module
    from msplatform.execution.owner import publish_recorded_analysis
    if not isinstance(request, TransverseFieldRequest):
        raise TypeError('expected TransverseFieldRequest')

    selected = request.samples.resolve(strict=True)
    baseline = request.baseline.resolve(strict=True)
    if os.path.samefile(selected, baseline):
        raise ValueError('transverse sample source and baseline must be distinct files')
    if request.historical_csv and selected.suffix.lower() != ".csv":
        raise ValueError("Historical transverse input must be an explicitly selected CSV")
    source = (nullcontext((file_record(selected, "required_evidence"), {})) if request.historical_csv
              else _selected_transverse_samples(artifact_store, selected))
    modules=(sys.modules[__name__],request_module,science,result_module)
    code=[file_record(Path(module.__file__).resolve(strict=True),'required_evidence') for module in modules]
    with source as (sample, provenance):
        samples = Path(sample["path"])
        if os.path.samefile(samples, baseline):
            raise ValueError('transverse samples and baseline must be distinct files')
        inputs = dict(samples=sample, baseline=file_record(baseline, "required_evidence"), **provenance)
        def build(work):
            return _write_transverse_field(samples, baseline, output_dir=work/'results',
                                           sample_record=None if request.historical_csv else sample)
        result,run_id,published=publish_recorded_analysis(artifact_store,budget_bytes=budget_bytes,
            request={'schema_version':1,'role':'oa_transverse_field_request','inputs':inputs,'code':code},build=build)
    output=published/'results'
    return {'status':result['status'],'summary':result,'store_run_id':run_id,'store_run_path':str(published),
        'report':file_record(output/REPORT_FILENAME,'required_evidence'),
        'curve_product':file_record(output/CURVE_FILENAME,'required_evidence'),
        'figure':file_record(output/'transverse_field_uniformity.png','required_evidence')}


def _read_particles(path: Path) -> pd.DataFrame:
    frame = pd.read_csv(path)
    required = {"Ion", "X0Mm", "Y0Mm", "Z0Mm", "EnergyEv", "TofUs"}
    missing = required.difference(frame.columns)
    if missing:
        raise ValueError(f"{path} misses columns {sorted(missing)}")
    if frame["Ion"].duplicated().any():
        raise ValueError(f"{path} contains duplicate ion identifiers")
    return frame.sort_values("Ion").reset_index(drop=True)



def _write_grid_phase(manifest_path: Path, *, output_dir: Path,
                       robustness_reference: Path | None = None) -> dict:
    """Analyze explicitly recorded phase/crop files; this does not launch SIMION."""
    from msplatform.analysis.oa_grid_phase import analyze_grid_phase_frames
    from msplatform.results.oa_grid_phase import write_grid_phase_cases, read_grid_phase_cases
    from msplatform.visualization.oa_cross_solver import plot_grid_phase
    manifest_path, output_dir = Path(manifest_path), Path(output_dir)
    outputs = [output_dir / name for name in ("accelerator_grid_phase_metrics.json",
        "accelerator_grid_phase_cases.parquet", "accelerator_grid_phase_diagnostics.png")]
    manifest_record = file_record(manifest_path, 'required_evidence')
    with guarded_input_records((manifest_record,), output_paths=outputs) as verify_manifest:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        verify_manifest()
        version = manifest.get('schema_version')
        if type(version) is not int or version not in (1, 2):
            raise ValueError('unsupported grid-phase input manifest schema_version')
        if version == 1:
            records = {case['name']: {key: file_record(Path(case[key]), 'required_evidence')
                for key in ('particle_csv', 'field_csv')} for case in manifest['cases']}
        else:
            from msplatform.io.manifest_records import validate_file_record
            records = {case['name']: {key: validate_file_record(case[key], 'grid-phase '+key)
                for key in ('log', 'ion', 'field')} for case in manifest['cases']}
            if any(not Path(record['path']).is_absolute() for group in records.values() for record in group.values()):
                raise ValueError('grid-phase source records require absolute paths')
        sources = [record for group in records.values() for record in group.values()]
        if robustness_reference is not None:
            robustness_reference = Path(robustness_reference)
            sources.append(file_record(robustness_reference, 'required_evidence'))
        with guarded_input_records(sources, output_paths=outputs) as verify_sources:
            if version == 1:
                particles = {name: _read_particles(Path(group['particle_csv']['path'])) for name, group in records.items()}
                fields = {name: pd.read_csv(group['field_csv']['path']) for name, group in records.items()}
            else:
                from msplatform.inputs.oa_simion_detector import SimionDetectorAnalysisRequest
                from msplatform.applications.oa_recorded_census import analyze_simion_census
                particles = {}
                fields = {}
                for case in manifest['cases']:
                    name = case['name']; group = records[name]
                    result = analyze_simion_census(SimionDetectorAnalysisRequest(
                        Path(group['log']['path']), Path(group['ion']['path']), name, 'fixedN100',
                        float(manifest['detector_radius_mm'])))
                    particles[name] = result['particles'].sort_values('Ion').reset_index(drop=True)
                    fields[name] = pd.read_csv(group['field']['path'])
            verify_sources()
            reference_result = None
            reference_records = []
            if robustness_reference is not None:
                reference_result = json.loads(robustness_reference.read_text(encoding='utf-8-sig'))
                verify_sources()
                if (type(reference_result.get('schema_version')) is not int or reference_result['schema_version'] != 2
                        or reference_result.get('role') != 'oa_accelerator_grid_phase_diagnostics'
                        or reference_result.get('status') != 'PASS'):
                    raise ValueError('robustness reference requires a current successful grid-phase report')
                reference_records.append(dict(reference_result['case_product'],
                    path=str(robustness_reference.parent/'accelerator_grid_phase_cases.parquet')))
            with guarded_input_records(reference_records, output_paths=outputs) as verify_reference:
                if reference_result is not None:
                    read_grid_phase_cases(robustness_reference.parent, reference_result['case_product'])
                summary, result = analyze_grid_phase_frames(manifest, particles, fields,
                    reference_result=reference_result,
                    reference_path=str(robustness_reference.resolve()) if robustness_reference is not None else None)
                verify_sources(); verify_manifest(); verify_reference()
                output_dir.mkdir(parents=True, exist_ok=True)
                result.update(schema_version=2, role='oa_accelerator_grid_phase_diagnostics',
                    inputs={'manifest': manifest_record, 'cases': records},
                    case_product=write_grid_phase_cases(output_dir, summary))
                if robustness_reference is not None:
                    result['inputs']['robustness_reference'] = sources[-1]
                plot_grid_phase(summary, manifest, outputs[2])
                verify_sources(); verify_manifest(); verify_reference()
                write_json_atomic(outputs[0], result)
                return result


def calculate_grid_phase(request, *, artifact_store, budget_bytes: int) -> dict:
    """Publish one recorded grid-phase analysis through the common Store owner."""
    import os
    import sys
    from msplatform.inputs.oa_grid_phase import OaGridPhaseRequest
    from msplatform.inputs import oa_grid_phase as request_module, oa_simion_detector
    from msplatform.applications import oa_recorded_census
    from msplatform.analysis import oa_grid_phase, peak_metrics, detector_census
    from msplatform.adapters.simion import detector_census as native_census, ion_table
    from msplatform.results import oa_grid_phase as grid_results
    from msplatform.visualization import oa_cross_solver
    from msplatform.execution.owner import publish_recorded_analysis
    from msplatform.io.manifest_records import validate_file_record
    if not isinstance(request, OaGridPhaseRequest):
        raise TypeError('expected OaGridPhaseRequest')
    manifest_path=request.manifest.resolve(strict=True)
    manifest_record=file_record(manifest_path,'required_evidence')
    inputs={'manifest':manifest_record}
    with guarded_input_records([manifest_record]):
        manifest=json.loads(manifest_path.read_text(encoding='utf-8-sig'))
        version=manifest.get('schema_version')
        if type(version) is not int or version not in (1,2):
            raise ValueError('unsupported grid-phase input manifest schema_version')
        cases=manifest.get('cases')
        if not isinstance(cases,list) or len({case['name'] for case in cases})!=len(cases):
            raise ValueError('grid-phase case identities must be unique')
        for index,case in enumerate(cases):
            keys=('particle_csv','field_csv') if version==1 else ('log','ion','field')
            paths=[]
            for key in keys:
                record=(file_record(Path(case[key]).resolve(strict=True),'required_evidence') if version==1
                        else validate_file_record(case[key],'grid-phase '+key))
                path=Path(record['path'])
                if not path.is_absolute(): raise ValueError('grid-phase source records require absolute paths')
                paths.append(path.resolve(strict=True));inputs[f'case_{index}_{key}']=record
            if any(os.path.samefile(left,right) for offset,left in enumerate(paths) for right in paths[offset+1:]):
                raise ValueError('grid-phase source roles must be distinct')
        if request.robustness_reference is not None:
            reference=request.robustness_reference.resolve(strict=True)
            if reference.name!='accelerator_grid_phase_metrics.json' or reference.parent.name!='results':
                raise ValueError('robustness reference must be a published grid-phase report')
            run=reference.parent.parent
            run_manifest=file_record(run/'run_manifest.json','required_evidence')
            with guarded_input_records([run_manifest]):
                identity=json.loads((run/'run_manifest.json').read_text(encoding='utf8'))
                if artifact_store.inspect_run(identity['run_id']).resolve()!=run.resolve():
                    raise ValueError('robustness reference is not a ready run in this Store')
                report=json.loads(reference.read_text(encoding='utf8'))
                if report.get('status')!='PASS' or report.get('role')!='oa_accelerator_grid_phase_diagnostics':
                    raise ValueError('robustness reference is not a successful grid-phase result')
                grid_results.read_grid_phase_cases(reference.parent,report['case_product'])
                inputs['reference_manifest']=run_manifest
                inputs['reference_report']=file_record(reference,'required_evidence')
                inputs['reference_cases']=file_record(reference.parent/grid_results.FILENAME,'required_evidence')
    modules=(sys.modules[__name__],request_module,oa_simion_detector,oa_recorded_census,oa_grid_phase,
             peak_metrics,detector_census,native_census,ion_table,grid_results,oa_cross_solver)
    code=[file_record(Path(module.__file__).resolve(strict=True),'required_evidence') for module in modules]
    def build(work):
        return _write_grid_phase(manifest_path,output_dir=work/'results',
            robustness_reference=request.robustness_reference)
    result,run_id,published=publish_recorded_analysis(artifact_store,budget_bytes=budget_bytes,
        request={'schema_version':1,'role':'oa_grid_phase_request','inputs':inputs,'code':code},build=build)
    output=published/'results'
    return {'status':result['status'],'aggregate':result['aggregate'],'store_run_id':run_id,
        'store_run_path':str(published),'report':file_record(output/'accelerator_grid_phase_metrics.json','required_evidence'),
        'case_product':file_record(output/grid_results.FILENAME,'required_evidence'),
        'figure':file_record(output/'accelerator_grid_phase_diagnostics.png','required_evidence')}
