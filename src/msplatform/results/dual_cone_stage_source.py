"""Read exact sealed dual-cone stage products with their explicit native decoders."""
from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

from msplatform.contracts.rigid_transform import RigidTransform
from msplatform.results.artifacts import OpenedArtifact, open_artifact


def _product(reference, kind, projection_name):
    selected = open_artifact(
        reference.reference if isinstance(reference, OpenedArtifact) else reference, expected_kind=kind
    )
    if selected.metadata.get("backend") != "simion" or selected.metadata.get("domain_id") != "dual_cone":
        raise ValueError("product does not declare actual dual-cone SIMION ownership")
    projection = json.loads(selected.data_path(projection_name).read_text(encoding="utf-8-sig"))
    return selected, projection



def _raw_closure(product):
    locations = product.data_locations
    for name in (
        "raw_geometry",
        "fractional_surface",
        "surface_witnesses",
        "workbench",
        "zero_particle_format_control",
    ):
        if name not in locations:
            raise ValueError("source-free native closure is missing: " + name)
    raw = locations["raw_geometry"]
    if not str(raw).endswith(".pa#") or locations["fractional_surface"] != raw.with_suffix(".pa-surf"):
        raise ValueError("raw geometry has no actual same-stem fractional surface")
    if locations["surface_witnesses"].suffix != ".parquet":
        raise ValueError("dual-cone execution requires the published fractional-surface Parquet table")
    # open_artifact already verified these exact native records. Shape checks
    # use its verified snapshot rather than hashing a large PA repeatedly.
    return {
        name: dict(product.data_records[name], path=str(locations[name]))
        for name in ("raw_geometry", "fractional_surface", "surface_witnesses")
    }



def _closed_receipts(product, key, expected):
    rows = json.loads(product.data_path(key).read_text(encoding="utf-8-sig"))
    if (
        not isinstance(rows, list)
        or len(rows) != len(expected)
        or any(not isinstance(row, dict) for row in rows)
        or {row.get("operation_id") for row in rows} != set(expected)
    ):
        raise ValueError("published native closure lacks its actual stage operations")
    for row in rows:
        observation = row.get("observation", {})
        if (
            observation.get("exit_confirmed") is not True
            or observation.get("returncode") != 0
            or any(
                type(observation.get(name)) is not int or observation[name] <= 0
                for name in ("process_id", "process_started_at_utc_ticks")
            )
        ):
            raise ValueError("published native closure lacks known successful stopped writers")
    return rows



def require_geometry_product(reference, *, validate_projection):
    product, projection = _product(reference, "geometry_artifact", "compiled_geometry")
    validate_projection(projection)
    if "placement" in product.metadata:
        placement = RigidTransform.from_contract(product.metadata["placement"])
        if placement.from_frame_id != projection["resolved"]["coordinate_frame"]["frame_id"]:
            raise ValueError("dual-cone placement source frame differs from the resolved device")
        pose = placement.to_contract()
        if json.loads(product.data_path("placement").read_text(encoding="utf-8-sig")) != pose:
            raise ValueError("geometry placement differs from its frozen authority")
    _raw_closure(product)
    _closed_receipts(
        product, "native_stage_receipts", ("build_geometry", "build_geometry_model", "verify_geometry_model")
    )
    if product.metadata.get("sampled_particles") != 0 or product.metadata.get("field_status") != "not_solved":
        raise ValueError("geometry product claims particles or solved fields")
    return product



def _product_clock(product, projection):
    # Reuse the canonical read-only clock-data validator; no owner or machine
    # configuration is loaded. Preserve the contract's original relative path.
    from msplatform.io.clock_authority import validate_clock_authority
    from msplatform.contracts.clock import ClockIdentity, require_same_clock

    contract_path = product.data_locations["clock_authority"]
    clock_receipt = validate_clock_authority(contract_path, contract_path.parent)
    require_same_clock(
        ClockIdentity(projection["clock"]["clock_epoch_id"], projection["clock"]["authority_sha256"]),
        ClockIdentity(clock_receipt["clock_epoch_id"], clock_receipt["authority_sha256"]),
    )
    contract = json.loads(contract_path.read_text(encoding="utf-8-sig"))
    if (contract_path.parent / contract["authority"]["path"]).resolve() != product.data_locations[
        "instrument_epoch"
    ].resolve():
        raise ValueError("prepared model epoch differs from its actual frozen authority")



def require_model_product(reference, *, validate_projection):
    product, projection = _product(reference, "prepared_model", "compiled_model")
    validate_projection(projection)
    _raw_closure(product)
    _closed_receipts(product, "native_stage_receipts", ("materialize_geometry", "build_model", "verify_model"))
    for name in ("model_configuration", "model_readback", "clock_authority", "instrument_epoch"):
        product.data_path(name)
    _product_clock(product, projection)
    if (
        product.metadata.get("field_status") != "not_solved"
        or product.metadata.get("source_status") != "not_requested"
        or product.metadata.get("sampled_particles") != 0
    ):
        raise ValueError("prepared model product is not unsolved and source free")
    return product



def require_fields_product(reference, *, validate_projection, validate_spatial_identity, expected_spatial_identity=None):
    product, projection = _product(reference, "field_bundle", "compiled_model")
    validate_projection(projection)
    _product_clock(product, projection)
    metadata = product.metadata
    if (
        metadata.get("field_status") != "available"
        or metadata.get("source_status") != "not_requested"
        or metadata.get("field_representation") != "producer_owned_dual_cone_fractional_family"
    ):
        raise ValueError("field product has no available actual dual-cone fractional basis")
    spatial = metadata.get("spatial_identity")
    validate_spatial_identity(spatial, projection)
    electrode_ids = spatial["electrode_ids"]
    if expected_spatial_identity is not None and metadata.get("spatial_identity") != expected_spatial_identity:
        raise ValueError("saved basis differs from the selected actual spatial operator")
    producer_reference = metadata.get("family_producer_reference")
    producer = (
        product if producer_reference is None else open_artifact(producer_reference, expected_kind="field_bundle")
    )
    if "family_producer_reference" in producer.metadata:
        raise ValueError("saved basis must reference its original producer, not a reference chain")
    if producer.metadata.get("field_representation") != metadata["field_representation"] or producer.metadata.get(
        "spatial_identity"
    ) != metadata.get("spatial_identity"):
        raise ValueError("saved basis and original producer operator differ")

    def members(selected):
        names = ["family_raw", "family_surface", "family_carrier", "surface_witnesses"]
        names.extend("response_" + str(eid) for eid in electrode_ids)
        locations = selected.data_locations
        if any(name not in locations for name in names):
            raise ValueError("saved basis member is missing")
        if locations["surface_witnesses"].suffix != ".parquet":
            raise ValueError("dual-cone field reuse requires the published fractional-surface Parquet table")
        records = {name: dict(selected.data_records[name], path=str(locations[name])) for name in names}
        carrier = Path(records["family_carrier"]["path"])
        paths = [Path(row["path"]) for name, row in records.items() if name != "surface_witnesses"]
        expected = {
            carrier.with_suffix(suffix)
            for suffix in (".pa#", ".pa-surf", ".pa0", *(".pa" + str(eid) for eid in electrode_ids))
        }
        if set(paths) != expected or len(paths) != len(expected):
            raise ValueError("saved basis lacks its exact seven-electrode same-producer family")
        return records

    records = members(product)
    if records != members(producer):
        raise ValueError("saved basis members differ from their original producer")
    for record in records.values():
        if not Path(record["path"]).resolve().is_relative_to(producer.manifest_location.parent):
            raise ValueError("saved field member is not retained at its original producer")
    _closed_receipts(producer, "field_native_receipts", ("refine_fields",))
    _closed_receipts(product, "field_audit_receipts", ("audit_fields",))
    audit = json.loads(product.data_path("field_audit").read_text(encoding="utf-8-sig"))
    if audit.get("status") != "success" or audit.get("checked_domains") != ["dual_cone"]:
        raise ValueError("published field product lacks actual dual-cone readback")

    return product, producer



def require_trajectory_product(reference: Mapping | OpenedArtifact) -> OpenedArtifact:
    """Read only the actual published dual-cone terminal data, not old fields/code."""
    from msplatform.results.trajectory_product import read_trajectory_product, trajectory_particle_tracer
    product = read_trajectory_product(reference)
    if (trajectory_particle_tracer(product) != "simion"
            or product.metadata.get("model") != "dual_cone_sds_gas_assisted_transport"):
        raise ValueError("trajectory product does not belong to dual-cone SIMION transport")
    for name in ("metrics", "preparation_receipt"):
        product.data_path(name)
    records = product.data_records
    if "source_release_receipt" in records:
        product.data_path("source_release_receipt")
    if "particle_data_execution_json" in records:
        from msplatform.results.particle_data import read_particle_data

        directory = product.data_path("particle_data_execution_json").parent
        for name in ("initial_states.parquet", "terminal_states.parquet", "events.parquet", "trajectories.h5"):
            key = "particle_data_" + name.replace(".", "_")
            if product.data_path(key) != directory / name:
                raise ValueError("dual-cone typed trajectory members do not share the published directory")
        read_particle_data(directory)
    else:
        # Read explicitly supplied old retained results; never synthesize the CSV.
        product.data_path("final_state")
        if "source_release_receipt" not in records:
            product.data_path("source_csv")
    return product
