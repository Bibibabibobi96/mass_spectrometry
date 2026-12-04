# Reference injection velocity and flight duration

Question: compare injection at 5000 m/s for 1 microsecond with 10000 m/s for
0.5 microsecond under the same 2000 V/m vacuum field. These are explicit paired
conditions, not a velocity distribution or repeated statistical samples.

The ordinary [parameter file](requests.toml) uses equal-length `zip` axes over
the existing uniform-field author. Both resolved fields and source data use SI.
The shared loader also accepts `mode = "pairs"` with `[[parameters.pairs]]`
rows containing the same quoted dotted parameter names.

Run from the repository root with msplatform installed. The calculation writes
to a dedicated Store next to the checkout, outside the Git tree and legacy artifact roots.

```python
from pathlib import Path

from msplatform.compute.inputs import load_reference_requests
from msplatform.compute.api import calculate_many

requests = load_reference_requests("research/reference_injection_velocity/requests.toml")
results = calculate_many(requests, artifact_root=Path.cwd().parent / "msplatform-store" / "reference-injection")
references = [(result["artifact_root"], result["run_id"]) for result in results]
```

This uses the same calculation and Store mechanism as the electric field response question.
Each output independently records its source, field, numerics and terminal state;
run IDs and paths do not alter scientific cache identity. The independent
constant-acceleration velocity check covers these examples, without claiming
instrument performance or native solver validation.
