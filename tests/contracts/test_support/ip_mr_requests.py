"""Single test author for IP–MR; independent validation oracles stay frozen."""

from importlib.resources import files
import json
from pathlib import Path

from msplatform.components.catalog import resolve_component


def authored_requests(root=None):
    """Read current requests and the sole installed MR physical-model authority."""
    path = (Path(__file__).with_name('ip_mr_current_requests.json') if root is None
            else Path(root) / 'tests/contracts/test_support/ip_mr_current_requests.json')
    fixture = json.loads(path.read_bytes())
    design = fixture['component_requests']['mrtof']['design']
    contract = json.loads(files('msplatform.components.multi_reflection_tof')
                          .joinpath('config/mr_physical_model_v2.json').read_bytes())
    design['contract'] = contract
    focus = contract['accelerator']['focus_y_anchor']['project_y_mm']
    design['accelerator_requirements']['placement']['focus_y_mm'] = focus
    design['accelerator_to_mr']['translation_mm'][1] = focus
    return fixture


def historical_mr_request():
    """Request an independently frozen schema-1 physical model only for rejection tests."""
    request = authored_requests()['component_requests']['mrtof']
    old = Path(__file__).resolve().parents[2] / (
        'components/multi_reflection_tof/analysis/fixtures/mr_physical_model_v1.json')
    request['design']['contract'] = json.loads(old.read_bytes())
    return request


def current_fixture():
    """Author current IP–MR assembly using production mating faces."""
    from msplatform.assembly.port_mating import mate_ports

    fixture = authored_requests()
    parts={name:resolve_component(value) for name,value in fixture['component_requests'].items()}
    ip=parts['ion_processor'].assembly_interface; mr=parts['mrtof'].assembly_interface
    def port(interface, name):
        return dict(interface['ports'][name], frame_id=interface['local_frame_id'])
    edge=fixture['composition']['connections'][0]
    pose=fixture['composition']['instances'][0]['transform']
    fixture['composition']['instances'][0]['transform']=mate_ports(
        port(mr,'accelerator_entry'),port(ip,'extraction_exit'),rotation=pose['rotation'],
        gap_mm=edge['gap_mm']).to_contract()
    return fixture
