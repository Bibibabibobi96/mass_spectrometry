"""Project admitted complete IP–MR drives into linear stationary voltage bases.

This science projection does not decode backend models or create native requests.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any


def project_ip_mr_basis_vectors(plan: Mapping[str, Any], drive_rows: Sequence[Mapping[str, Any]],
                               electrode_groups: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Preserve actual group order, schedule indices and one RF signature.

    IP coefficients consume model_drive.evaluate_at.voltage_v; this does not
    evaluate a second schedule. RF coefficients use its dimensionless waveform.
    Inputs must already belong to the same admitted physical assembly/model.
    """
    groups=[(row['instance_id'],row['electrode_group_id']) for row in electrode_groups]
    if len(groups)!=len(set(groups)): raise ValueError('ambiguous physical group identities')
    rows=drive_rows
    by_group={(row['instance_id'],row['electrode_group_id']):row for row in rows}
    if len(rows)!=len(by_group) or set(by_group)!=set(groups):
        raise ValueError('model and projection scientific group coverage differs')
    projects={name:plan['components'][name]['component_id'] for name in plan['scope']['instance_ids']}
    ips=[name for name,project in projects.items() if project=='ion_processor']
    mrs=[name for name,project in projects.items() if project=='multi_reflection_tof']
    rfs=[name for name,project in projects.items() if project=='rf_multipole_ion_optics']
    if len(ips)!=1 or len(mrs)!=1 or len(rfs)>1 or len(projects)!=2+len(rfs):
        raise ValueError('one complete IP, one MR and at most one RF required')
    ip,mr=ips[0],mrs[0]; ip_keys=[key for key in groups if key[0]==ip]
    if len(ip_keys)!=15 or any(by_group[key]['kind']!='ip_schedule' for key in ip_keys):
        raise ValueError('all fifteen actual IP schedule groups required')
    indices=[by_group[key]['schedule_index'] for key in ip_keys]
    if sorted(indices)!=list(range(1,16)): raise ValueError('IP schedule indices differ')
    if any(by_group[key]['kind']!='static' for key in groups if key[0]==mr):
        raise ValueError('MR groups must have their actual static voltages')
    rf_keys=[key for key in groups if rfs and key[0]==rfs[0]]
    if any(by_group[key]['kind']!='rf' for key in rf_keys): raise ValueError('unsupported external RF group kind')
    signatures={(by_group[key]['waveform'],by_group[key]['frequency_hz'],by_group[key]['phase_rad']) for key in rf_keys}
    if len(signatures)>1: raise ValueError('multiple incompatible external RF signatures are unsupported')

    def request(values: Mapping[tuple[str,str],float]) -> dict[str,Any]:
        return dict(group_voltages=[dict(instance_id=a,electrode_group_id=b,voltage_v=values[(a,b)])
            for a,b in groups])
    carrier={key:(by_group[key]['voltage_v'] if key[0]==mr else
                  by_group[key]['common_mode_v']+by_group[key]['dc_v'] if key in rf_keys else 0.) for key in groups}
    zero=dict.fromkeys(groups,0.)
    ip_bases=[]
    for key in ip_keys:
        vector=dict(zero);vector[key]=1.
        ip_bases.append(dict(instance_id=key[0],electrode_group_id=key[1],
            schedule_index=by_group[key]['schedule_index'],coefficient='model_drive.evaluate_at.voltage_v',request=request(vector)))
    rf_basis=None
    if rf_keys:
        vector=dict(zero)
        for key in rf_keys: vector[key]=by_group[key]['polarity']*by_group[key]['rf_amplitude_v']
        waveform,frequency,phase=next(iter(signatures))
        rf_basis=dict(instance_id=rfs[0],waveform=waveform,frequency_hz=frequency,phase_rad=phase,
                      coefficient='dimensionless_rf_waveform',request=request(vector))
    return dict(carrier=request(carrier),ip_unit_volt=ip_bases,rf_reference=rf_basis)
