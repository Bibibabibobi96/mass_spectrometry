"""Publish one independent analytic OA鈥揟OF oracle with the common ArtifactStore."""
from __future__ import annotations
from dataclasses import asdict
from importlib.resources import files
from pathlib import Path
import sys
import numpy as np
from msplatform.inputs.oa_three_zone_oracle import OaThreeZoneOracleRequest, load_oracle_input
from msplatform.assembly.models.oa_tof.three_zone_oracle import validate_three_zone_oracle
from msplatform.io.manifest_records import file_record, guarded_input_records
from msplatform.execution.inputs import resolve_python_module_sources
from msplatform.io.manifest_records import freeze_file
from msplatform.execution.recorded_file_removal import write_json_atomic


_SOURCE_MODULES = (
    'msplatform.inputs.oa_three_zone_oracle', 'msplatform.applications.oa_three_zone_oracle',
    'msplatform.assembly.models.oa_tof.three_zone_oracle',
    'msplatform.components.orthogonal_accelerator.three_zone_ideal_theory',
    'msplatform.assembly.models.oa_tof.ideal_time_of_flight',
    'msplatform.contracts.particle_physics', 'msplatform.contracts.machine_contracts',
    'msplatform.io.strict_json',
)


def _source_records():
    package = Path(str(files('msplatform'))).resolve()
    sources = {module.replace('.', '/') + '.py': path
               for module, path in resolve_python_module_sources(_SOURCE_MODULES).items()}
    for relative in ('contracts/schemas/oa_three_zone_oracle_input.schema.json',
                     'physics/data/reference.json', 'physics/data/electron.json'):
        sources['msplatform/'+relative] = package/relative
    return {name: file_record(path, 'required_evidence') for name, path in sources.items()}


def evaluate_three_zone_oracle(request: OaThreeZoneOracleRequest, *, artifact_store) -> dict:
    """Complete a real calculation even when its declared scientific oracle fails.

    This independent analysis has no predecessor, campaign, stage graph, native
    launch, promotion or retry owner. ArtifactStore owns its one Run publication.
    """
    if not isinstance(request, OaThreeZoneOracleRequest):
        raise TypeError('expected OaThreeZoneOracleRequest')
    if type(request.budget_bytes) is not int or request.budget_bytes <= 0:
        raise ValueError('budget_bytes must be a positive integer')
    original = file_record(Path(request.input_path).resolve(strict=True), 'required_evidence')
    sources = _source_records()
    with guarded_input_records((original, *sources.values())) as verify_inputs:
        document, models = load_oracle_input(Path(original['path']))
        verify_inputs()
        from msplatform.contracts import particle_physics
        if particle_physics.REFERENCE_DATASET_SHA256.lower() != sources['msplatform/physics/data/reference.json']['sha256'].lower():
            raise ValueError('loaded physics constants differ from the selected source dataset')
        run_id, work = artifact_store.begin_run(scope="orthogonal-accelerator", operation="three-zone-design")
        with artifact_store.run_writer(run_id):
            try:
                with artifact_store.reserve(request.budget_bytes):
                    artifact_store.mark_running(run_id)
                    inputs = work/'inputs'; inputs.mkdir()
                    frozen_input = freeze_file(Path(original['path']), inputs/'oracle_input.json', retention_role='required_evidence')
                    inventory = {}
                    for relative, record in sources.items():
                        target = inputs/'source'/relative
                        target.parent.mkdir(parents=True, exist_ok=True)
                        frozen = freeze_file(Path(record['path']), target, retention_role='required_evidence')
                        inventory[relative] = dict(frozen, path=target.relative_to(work).as_posix())
                    write_json_atomic(inputs/'source_inventory.json', inventory, allow_nan=False)
                    passed, facts = validate_three_zone_oracle(*models, expected=document['expected'],
                        expected_derivatives=document['expected_derivatives'], relative_tolerance=document['relative_tolerance'])
                    verify_inputs()
                    report = {'schema_version': 1, 'role': 'oa_three_zone_oracle_report',
                        'status': 'PASS' if passed else 'FAIL',
                        'scientific_assessment': 'THEORY_ORACLE_SUPPORTED' if passed else 'THEORY_ORACLE_FAILED',
                        'input': dict(frozen_input, path='inputs/oracle_input.json'),
                        'normalized_source': asdict(models[0]),
                        'relative_tolerance': document['relative_tolerance'], 'facts': facts,
                        'runtime': {'python_version': sys.version.split()[0], 'numpy_version': np.__version__},
                        'allowed_claim': 'Solver-free analytic oracle only; real field, manufacturing and solver qualification not assessed.'}
                    results = work/'results'; results.mkdir()
                    write_json_atomic(results/'oracle_report.json', report, allow_nan=False)
                    verify_inputs()
                    artifact_store.publish_run(work, run_id=run_id)
            except Exception as error:
                status = artifact_store.run_status(run_id)['execution_status']
                if status == 'queued':
                    artifact_store.set_queued_reason(run_id, str(error))
                elif status == 'running':
                    artifact_store.finish_run(run_id, 'failed', reason=str(error))
                raise
        published = artifact_store.inspect_run(run_id)
    return {'run_id': run_id, 'published_run': str(published), 'execution_status': 'succeeded',
            'status': 'success' if passed else 'failed', 'scientific_status': report['status'],
            'report_path': str(published/'results/oracle_report.json')}
