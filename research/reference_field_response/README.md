# Reference electric field response

Question: how does a positive 100 u ion respond to 1000 and 2000 V/m in vacuum?
The ordinary [parameter file](requests.toml) references the [uniform-field author](../reference_trace/inputs/uniform_e.toml). Its product expansion changes only the SI electric field vector.
It uses the same SciPy DOP853 reference calculation as the injection question.

From the repository root in the installed development environment:

```python
from msplatform.compute.inputs import load_reference_requests
from msplatform.compute.api import calculate_many

requests = load_reference_requests("research/reference_field_response/requests.toml")
results = calculate_many(requests, artifact_root="../artifacts/platform/reference-response")
references = [(result["artifact_root"], result["run_id"]) for result in results]
```

All requests are validated before the first run. Store references identify the
outputs; the research directory contains no run state or generated payload.
Resolved scientific inputs are frozen in each run, with no stale base-author SHA.
The test uses the independent constant-acceleration solution for terminal velocity;
this software example establishes no instrument or native solver qualification.
