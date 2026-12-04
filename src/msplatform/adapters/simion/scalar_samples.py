"""Read exact SIMION scalar/valid-mask PA headers against an admitted sample grid."""
from __future__ import annotations
from msplatform.adapters.simion.collision_pa import COLLISION_NOTREFINABLE_FLAG, collision_pa_header


def validate_scalar_sample_pair(paths, grid):
    """Require both ordinary nonrefinable scalar arrays at the declared grid."""
    for path in paths.values():
        header = collision_pa_header(path)
        if (header.mode != -2 or header.symmetry != 1 or header.raw_mirror != COLLISION_NOTREFINABLE_FLAG
                or (header.nx, header.ny, header.nz) != tuple(grid['dimensions'])
                or (header.dx_mm, header.dy_mm, header.dz_mm) != tuple(grid['pitch_mm'])):
            raise ValueError('scalar PA header differs from grid')
