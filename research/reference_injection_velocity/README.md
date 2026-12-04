# Reference injection velocity and flight duration

Question: compare injection at 5000 m/s for 1 microsecond with 10000 m/s for
0.5 microsecond under the same 2000 V/m vacuum field. These are explicit paired
conditions, not a velocity distribution or repeated statistical samples.

The ordinary [parameter file](requests.toml) uses equal-length `zip` axes over
the [uniform-field author](../reference_trace/inputs/uniform_e.toml). Both resolved fields and source data use SI.
The shared loader also accepts `mode = "pairs"` with `[[parameters.pairs]]`
rows containing the same quoted dotted parameter names.

```python
from msplatform.compute.inputs import load_reference_requests
from msplatform.compute.api import calculate_many

requests = load_reference_requests("research/reference_injection_velocity/requests.toml")
results = calculate_many(requests, artifact_root="../artifacts/platform/reference-response")
references = [(result["artifact_root"], result["run_id"]) for result in results]
```

The calculation and Store are shared with the electric field response question.
Each output independently records its source, field, numerics and terminal state;
run IDs and paths do not alter scientific cache identity. The independent
constant-acceleration velocity check covers these examples, without claiming
instrument performance or native solver validation.
