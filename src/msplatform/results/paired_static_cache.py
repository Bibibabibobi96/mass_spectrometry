"""Read immutable paired-static PA cache proof using its declared technical validator."""
from __future__ import annotations

import csv
import json
from pathlib import Path

from msplatform.analysis.paired_static_samples import validate_common_points, validate_samples
from msplatform.io.paired_field_samples import read_paired_field_points, read_paired_field_samples
from msplatform.io.file_identity import file_sha256

def valid_cache_evidence(directory: Path, *, validate_native_facts, allow_legacy: bool = True) -> bool:
    """Revalidate the recorded physical PA and full original sampling proof."""
    try:
        proof = json.loads((directory/'verification.json').read_text(encoding='utf8'))
        required = {'schema_version','role','pa_sha256','points_sha256','samples_sha256',
                    'facts_sha256','task_sha256','sampler_sha256','point_count'}
        version = proof.get('schema_version')
        if type(version) is not int or version not in ({1, 2} if allow_legacy else {2}):
            return False
        if version == 2:
            required.add('coordinate_frame')
        if (set(proof) != required
                or proof['role'] != 'paired_static_pa_sample_verification'
                or type(proof['point_count']) is not int or proof['point_count'] < 1):
            return False
        suffix = 'parquet' if version == 2 else 'csv'
        point_name, sample_name = f'verification_points.{suffix}', f'verification_samples.{suffix}'
        for field, name in (('pa_sha256','paired_static_on.pa'),('points_sha256',point_name),
                            ('samples_sha256',sample_name),('facts_sha256','verification_facts.txt'),
                            ('task_sha256','verification_task.lua')):
            if file_sha256(directory/name) != proof[field]: return False
        if not isinstance(proof['sampler_sha256'],str) or len(proof['sampler_sha256']) != 64: return False
        if version == 2:
            frame = proof['coordinate_frame']
            if not isinstance(frame, str) or not frame:
                return False
            points = read_paired_field_points(directory/point_name, coordinate_frame=frame)
            samples = read_paired_field_samples(directory/sample_name, sampler='simion', coordinate_frame=frame)
            if len(points) != proof['point_count']:
                return False
            validate_common_points(points, samples)
        else:
            with (directory/point_name).open(encoding='utf8', newline='') as stream:
                if sum(1 for _ in csv.DictReader(stream)) != proof['point_count']:
                    return False
            validate_samples({'sample_points':{'path':str(directory/point_name)}}, directory/sample_name)
        validate_native_facts(directory/'verification_facts.txt', proof['point_count'], allow_legacy=version == 1)
        return True
    except (OSError, ValueError, KeyError, TypeError):
        return False
