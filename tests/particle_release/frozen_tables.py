"""Historical fixture serialization only; never used by a production owner."""
import csv
import io

from msplatform.particle_release.state_table import CANONICAL_COLUMNS


def frozen_csv(states, *, use_repr=False):
    """Preserve the historical CSV byte comparisons after switching format."""
    with io.StringIO(newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=CANONICAL_COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows({
            name: value if name in {"particle_id", "charge_state"}
            else repr(value) if use_repr else format(value, ".17g")
            for name, value in row.items()
        } for row in states)
        return stream.getvalue().encode("utf-8")
