"""Small explicitly inert current Store CFD evidence; no solver execution."""
from tests.contracts.test_support.dual_cone_transport import write_published_gas_fixture


def current_gas_fixture(store, **kwargs):
    with store.inplace_asset('native_stage', 'inert-cfd-source', run_id='inert-cfd-source') as (asset_id, asset, _token, seal):
        fixture = write_published_gas_fixture(asset / 'runs' / 'inert-cfd-source', **kwargs)
        seal()
    return dict(fixture, asset_id=asset_id)
