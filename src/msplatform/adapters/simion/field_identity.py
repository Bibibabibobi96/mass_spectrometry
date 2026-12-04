"""SIMION working-point member identity."""

def working_point_member_id(point: dict) -> str:
    """Stable PA member name: labels identify repeated RF responses only."""
    kind = point.get('kind')
    member = point.get('working_point_id') or kind
    if not isinstance(member, str) or not member or (member != kind and kind != 'rf_reference'):
        raise ValueError('working point member identity is invalid')
    return member
