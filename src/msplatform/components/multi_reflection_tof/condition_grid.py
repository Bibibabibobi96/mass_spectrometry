"""Finite ordered MR condition selection; no evidence or execution ownership."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import math
from collections.abc import Mapping


@dataclass(frozen=True)
class MrConditionPoint:
    K: float
    accelerator_y: float


def condition_points(document: Mapping) -> tuple[MrConditionPoint, ...]:
    if (not isinstance(document, Mapping) or set(document) != {'schema_version','role','conditions'}
            or type(document['schema_version']) is not int or document['schema_version'] != 1
            or document['role'] != 'mr_condition_grid_input'
            or not isinstance(document['conditions'], list) or not document['conditions']):
        raise ValueError('MR conditions require the current named ordered grid input')
    points = []
    for value in document['conditions']:
        if not isinstance(value, Mapping) or set(value) != {'K','accelerator_y'}:
            raise ValueError('Each MR condition must contain exactly K and accelerator_y')
        if any(type(value[name]) not in (int,float) or not math.isfinite(value[name])
               for name in ('K','accelerator_y')):
            raise ValueError('MR condition coordinates must be finite numbers')
        points.append(MrConditionPoint(float(value['K']),float(value['accelerator_y'])))
    return tuple(points)


def condition_attempt_id(origin: str, *, index: int, count: int, attempt: int) -> str:
    if (type(index) is not int or type(count) is not int or type(attempt) is not int
            or count <= 0 or not 0 <= index < count or attempt < 1):
        raise ValueError('MR attempt identity requires its exact ordered index/count and positive attempt')
    if not isinstance(origin,str) or len(origin)!=15:
        raise ValueError('MR condition origin must be YYYYMMDD_HHMMSS')
    try:
        start = datetime.strptime(origin,'%Y%m%d_%H%M%S')
    except ValueError as error:
        raise ValueError('MR condition origin must be YYYYMMDD_HHMMSS') from error
    stamp = (start + timedelta(seconds=index+(attempt-1)*count)).strftime('%Y%m%d_%H%M%S')
    return stamp+'__sim__simion__mrtof-native-condition'


def terminal_state(status: str, outcome: str | None) -> str:
    if status == 'success':
        if outcome == 'within_tolerance':
            return 'success'
        if isinstance(outcome,str) and outcome.startswith('warning_'):
            return 'warning'
        raise ValueError('Successful MR condition requires its original physical outcome')
    if status in ('checkpoint','interrupted'):
        if outcome is not None:
            raise ValueError('Nonterminal MR condition cannot claim a physical outcome')
        return 'pending'
    if status == 'failed' and outcome is None:
        return 'failed'
    raise ValueError('MR condition status or physical outcome is invalid')


def provider_key(point: MrConditionPoint) -> str:
    return format(point.K,'.17g')


def condition_key(point: MrConditionPoint) -> tuple[float,float]:
    return point.K,point.accelerator_y
