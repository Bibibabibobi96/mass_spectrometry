"""SIMION Program reserved trajectory-quality value validation."""

def validate_program_trajectory_quality(value):
    """Validate the documented reserved-variable range, not the separate CLI option."""
    if type(value) is not int or not -500 <= value <= 500:
        raise ValueError("SIMION Program trajectory_quality must be an integer within -500..500")
    return value
