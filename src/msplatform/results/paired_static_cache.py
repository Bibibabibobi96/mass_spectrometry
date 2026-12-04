"""Read immutable paired-static PA cache proof using its declared technical validator."""
from __future__ import annotations

import csv
import json
from pathlib import Path

from msplatform.analysis.paired_static_samples import validate_samples
from msplatform.io.file_identity import file_sha256

def valid_cache_evidence(directory: Path, *, validate_native_facts) -> bool:
    """Revalidate the recorded physical PA and full original sampling proof."""
    try:
        proof = json.loads((directory/'verification.json').read_text(encoding='utf8'))
        required = {'schema_version','role','pa_sha256','points_sha256','samples_sha256',
                    'facts_sha256','task_sha256','sampler_sha256','point_count'}
        if (set(proof) != required or proof['schema_version'] != 1
                or proof['role'] != 'paired_static_pa_sample_verification'
                or type(proof['point_count']) is not int or proof['point_count'] < 1):
            return False
        for field, name in (('pa_sha256','paired_static_on.pa'),('points_sha256','verification_points.csv'),
                            ('samples_sha256','verification_samples.csv'),('facts_sha256','verification_facts.txt'),
                            ('task_sha256','verification_task.lua')):
            if file_sha256(directory/name) != proof[field]: return False
        if not isinstance(proof['sampler_sha256'],str) or len(proof['sampler_sha256']) != 64: return False
        with (directory/'verification_points.csv').open(encoding='utf8', newline='') as stream:
            if sum(1 for _ in csv.DictReader(stream)) != proof['point_count']:
                return False
        validate_samples({'sample_points':{'path':str(directory/'verification_points.csv')}}, directory/'verification_samples.csv')
        validate_native_facts(directory/'verification_facts.txt', proof['point_count'], allow_legacy=True)
        return True
    except (OSError, ValueError, KeyError, TypeError):
        return False
