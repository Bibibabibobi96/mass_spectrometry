"""Cache generation identity and its non-Python command line."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from msplatform.io import immutable_inventory


SHA256 = re.compile(r"^[0-9A-Fa-f]{64}$")


def _compact_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def generation_input(cache_key: str, payload_digest: str, provider_run_id: str | None) -> str:
    """Return the v3-compatible immutable generation input JSON text."""

    if SHA256.fullmatch(cache_key) is None or SHA256.fullmatch(payload_digest) is None:
        raise ValueError("cache or payload digest is invalid")
    return _compact_json(
        {
            "schema_version": 1,
            "cache_key": cache_key.lower(),
            "payload_sha256": payload_digest.lower(),
            "provider_run_id": provider_run_id,
        }
    )


def generation_sha256(generation_input_json: str) -> str:
    """Return the lowercase digest of caller-owned immutable generation text."""

    if not isinstance(generation_input_json, str):
        raise ValueError("generation input must be text")
    return hashlib.sha256(generation_input_json.encode("utf-8")).hexdigest()


def _main() -> int:
    """Expose the protocol-neutral calculation to non-Python cache adapters."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", required=True, type=Path)
    parser.add_argument("--cache-key")
    parser.add_argument("--provider-run-id")
    parser.add_argument("--exclude", action="append", default=[])
    parser.add_argument("--require-stable-inventory", action="store_true")
    parser.add_argument("--materialize-manifest", type=Path)
    parser.add_argument("--destination", type=Path)
    args = parser.parse_args()
    if args.materialize_manifest is not None or args.destination is not None:
        if args.materialize_manifest is None or args.destination is None:
            parser.error("materialization requires both --materialize-manifest and --destination")
        if (
            args.cache_key is not None
            or args.provider_run_id is not None
            or args.exclude
            or args.require_stable_inventory
        ):
            parser.error("materialization does not accept digest-generation arguments")
        manifest = json.loads(args.materialize_manifest.read_text(encoding="utf-8-sig"))
        if not isinstance(manifest, dict) or not isinstance(manifest.get("files"), list):
            parser.error("materialization manifest has no direct-file inventory")
        records = immutable_inventory.materialize_direct_inventory(args.directory, args.destination, manifest["files"])
        print(json.dumps({"role": "materialized_direct_cache_inventory", "files": records}))
        return 0
    if args.cache_key is None:
        parser.error("digest generation requires --cache-key")
    records = (
        immutable_inventory.stable_inventory_direct_files(args.directory, exclude=args.exclude)
        if args.require_stable_inventory
        else immutable_inventory.inventory_direct_files(args.directory, exclude=args.exclude)
    )
    payload_digest = immutable_inventory.payload_sha256(records)
    immutable_input = generation_input(args.cache_key, payload_digest, args.provider_run_id)
    print(
        json.dumps(
            {
                "files": records,
                "payload_sha256": payload_digest,
                "generation_input": immutable_input,
                "generation_sha256": generation_sha256(immutable_input),
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
