"""Current pair validation data and isolated immutable pair1 evidence decoding."""
import copy
import hashlib
from msplatform.contracts.machine_contracts import ContractError,validate_schema
from msplatform.io.manifest_records import validate_file_record
from msplatform.io.strict_json import parse_json_object


def read_port_connection_validation(report):
    if type(report.get('schema_version')) is not int or report['schema_version']!=3:
        raise ContractError('current port connection validation requires version 3')
    validate_schema(report,'port_connection_validation.schema.json')
    return copy.deepcopy(report)


def read_historical_pair_data(plan_bytes,resolved_bytes,*,plan_identity,resolved_identity):
    """Read pair1 members after the caller authenticates their containing immutable source.

    Verify exact member identities only; never manufacture a current plan/request
    or reinterpret archived paths against a current source root.
    """
    for payload,identity in ((plan_bytes,plan_identity),(resolved_bytes,resolved_identity)):
        record=validate_file_record(identity,'historical connection member')
        if len(payload)!=record['bytes'] or hashlib.sha256(payload).hexdigest().upper()!=record['sha256'].upper():
            raise ContractError('historical pair member immutable identity differs')
    plan=parse_json_object(plan_bytes,source='sealed pair plan')
    resolved=parse_json_object(resolved_bytes,source='sealed pair resolved data')
    if type(plan.get('schema_version')) is not int or plan['schema_version']!=1:
        raise ContractError('historical pair data reader requires version 1')
    validate_schema(plan,'composition_plan.schema.json');validate_schema(resolved,'resolved_connection.schema.json')
    if (plan['resolved_connection']['sha256']!=resolved_identity['sha256'].upper()
            or any(plan[key]!=resolved[key] for key in ('integration_id','selection','coupling_mode'))):
        raise ContractError('historical pair plan differs from its sealed resolved identity')
    return dict(plan=copy.deepcopy(plan),resolved=copy.deepcopy(resolved))
