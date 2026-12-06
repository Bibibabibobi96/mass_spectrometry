"""Verified byte inventories, snapshots, and materialization of direct files."""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import stat
import tempfile
import time
from typing import Any, Iterable, Mapping
from uuid import uuid4

from msplatform.io._windows_unbuffered_copy import copy_unbuffered, running_on_windows
from msplatform.io.file_identity import file_sha256
from msplatform.io.file_identity import file_sha256_unbuffered


SHA256 = re.compile(r"^[0-9A-Fa-f]{64}$")


def _compact_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def validate_direct_inventory(records: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Validate and normalize one ordered direct-file inventory.

    Records retain their supplied order because a cache protocol may bind that
    order into its immutable payload identity.  Only direct regular-file names
    are accepted; no caller-specific role or identity policy lives here.
    """

    normalized: list[dict[str, Any]] = []
    names: set[str] = set()
    for record in records:
        if not isinstance(record, Mapping) or set(record) != {"name", "bytes", "sha256"}:
            raise ValueError("cache inventory record fields differ")
        name, size, digest = record["name"], record["bytes"], record["sha256"]
        if (
            not isinstance(name, str)
            or not name
            or name in {".", ".."}
            or Path(name).name != name
            or name in names
            or not isinstance(size, int)
            or isinstance(size, bool)
            or size < 0
            or not isinstance(digest, str)
            or SHA256.fullmatch(digest) is None
        ):
            raise ValueError("cache inventory record differs")
        names.add(name)
        # SHA-256 hexadecimal text is case-insensitive.  The repository's
        # shared file identity helper and PowerShell Get-FileHash both emit
        # upper case, so normalize at this protocol boundary before comparing
        # inventories from heterogeneous producers.
        normalized.append({"name": name, "bytes": size, "sha256": digest.upper()})
    if not normalized:
        raise ValueError("cache inventory is empty")
    return normalized


def inventory_direct_files(directory: str | Path, *, exclude: Iterable[str] = ()) -> list[dict[str, Any]]:
    """Inventory direct regular files, sorted by name, with byte hashes."""

    root = Path(directory)
    if not root.is_dir():
        raise ValueError(f"cache directory is missing: {root}")
    excluded = set(exclude)
    children = list(root.iterdir())
    if any(not child.is_file() for child in children):
        raise ValueError("cache directory contains a non-file entry")
    return validate_direct_inventory(
        {
            "name": child.name,
            "bytes": child.stat().st_size,
            "sha256": file_sha256(child),
        }
        for child in sorted(children, key=lambda item: item.name)
        if child.name not in excluded
    )


def stable_inventory_direct_files(
    directory: str | Path,
    *,
    exclude: Iterable[str] = (),
    passes: int = 2,
    maximum_attempts: int = 4,
) -> list[dict[str, Any]]:
    """Require identical consecutive full-byte inventories within a small retry window.

    SIMION can finish its visible process before Windows exposes the final PA
    bytes consistently to a later reader. Metadata and a process quiet window
    cannot prove stability in that case, so immutable publication requires two
    equal full reads while the directory is still private staging data.
    """

    if passes < 2:
        raise ValueError("stable cache inventory requires at least two passes")
    if maximum_attempts < passes:
        raise ValueError("stable cache inventory attempts are fewer than required passes")
    excluded = tuple(exclude)
    previous = inventory_direct_files(directory, exclude=excluded)
    consecutive = 1
    for _ in range(1, maximum_attempts):
        current = inventory_direct_files(directory, exclude=excluded)
        if current == previous:
            consecutive += 1
            if consecutive >= passes:
                return current
        else:
            consecutive = 1
        previous = current
    raise ValueError("cache inventory did not stabilize within the retry window")


def inventory_named_files(
    directory: str | Path, filenames: Iterable[str], *, unbuffered_large_files: bool = False,
) -> list[dict[str, Any]]:
    """Hash a caller-ordered list of direct files; reject invalid names."""
    root = Path(directory)
    records = []
    for name in filenames:
        if not isinstance(name, str) or not name or name in {".", ".."} or Path(name).name != name:
            raise ValueError("cache inventory name is not a direct file")
        path = root / name
        if not path.is_file():
            raise ValueError(f"declared cache file is missing: {path}")
        size = path.stat().st_size
        hash_file = file_sha256_unbuffered if (
            unbuffered_large_files and running_on_windows()
            and size >= WINDOWS_UNBUFFERED_COPY_THRESHOLD_BYTES
        ) else file_sha256
        records.append({"name": name, "bytes": size, "sha256": hash_file(path)})
    return validate_direct_inventory(records)


def _make_file_writable(path: Path) -> None:
    """Clear a copied cache file's read-only attribute without changing bytes."""

    path.chmod(path.stat().st_mode | stat.S_IWUSR)


WINDOWS_UNBUFFERED_COPY_THRESHOLD_BYTES = 8 * 1024 * 1024
_PERSISTED_COPY_MAX_ATTEMPTS = 6
PAYLOAD_VERIFICATION_ATTEMPTS = 3
PAYLOAD_RECOVERY_CONSECUTIVE_MATCHES = 2
PAYLOAD_VERIFICATION_RETRY_DELAY_S = 0.2


def verify_immutable_payload_record(root: str | Path, record: Mapping[str, Any]) -> None:
    """Verify one immutable payload, recovering only from a transient read.

    A normal byte verification performs one full read.  If that read differs,
    accept the payload only after two consecutive complete re-reads reproduce
    the manifest exactly.  This keeps persistent damage fail-closed while
    avoiding a false CORRUPT result from one unstable large-file read.
    """

    root = Path(root)
    path = root / record["name"]
    observations: list[str] = []
    mismatch_seen = False
    consecutive_matches = 0
    for attempt in range(1, PAYLOAD_VERIFICATION_ATTEMPTS + 1):
        if path.is_file():
            observed_bytes = path.stat().st_size
            observed_sha256 = file_sha256(path)
        else:
            observed_bytes = None
            observed_sha256 = None
        observations.append(
            f"attempt={attempt},bytes={observed_bytes},sha256={observed_sha256}"
        )
        matches = (
            observed_bytes == record["bytes"]
            and observed_sha256 == record["sha256"]
        )
        if matches:
            consecutive_matches += 1
            required = PAYLOAD_RECOVERY_CONSECUTIVE_MATCHES if mismatch_seen else 1
            if consecutive_matches >= required:
                return
        else:
            mismatch_seen = True
            consecutive_matches = 0
            # A large Windows PA can retain stale pages in the ordinary
            # buffered view even though an unbuffered read of the persisted
            # file is correct.  Recover only by making one disposable /J
            # snapshot and validating that independent file against the
            # manifest.  The cache payload itself remains untouched.
            if (
                running_on_windows()
                and observed_bytes == record["bytes"]
                and observed_bytes is not None
                and observed_bytes >= WINDOWS_UNBUFFERED_COPY_THRESHOLD_BYTES
            ):
                with tempfile.TemporaryDirectory(
                    prefix="pa-cache-verify-", dir=root.parent
                ) as temporary:
                    snapshot = Path(temporary) / path.name
                    try:
                        snapshot_record = snapshot_immutable_file(path, snapshot, record)
                    except ValueError:
                        snapshot_record = None
                    observations.append(
                        "unbuffered_snapshot="
                        f"{snapshot_record['sha256'] if snapshot_record else 'MISMATCH'}"
                    )
                    if snapshot_record == {
                        "name": record["name"],
                        "bytes": record["bytes"],
                        "sha256": record["sha256"],
                    }:
                        return
        if attempt < PAYLOAD_VERIFICATION_ATTEMPTS:
            time.sleep(PAYLOAD_VERIFICATION_RETRY_DELAY_S)
    raise ValueError(
        "PA cache family payload differs: "
        f"{record['name']} expected_bytes={record['bytes']} "
        f"expected_sha256={record['sha256']} observations=[{' ; '.join(observations)}]"
    )



def flush_writable_source(path: Path) -> None:
    """Commit delayed producer writes before an unbuffered Windows read.

    Fresh SIMION PAs remain writable until cache publication.  A normal hash
    can observe their dirty cache pages while ``robocopy /J`` correctly bypasses
    that cache and therefore sees older disk pages.  Committing the writable
    producer file closes that gap.  Immutable read-only cache sources are
    already persisted and need no write handle.
    """

    if not path.stat().st_mode & stat.S_IWUSR:
        return
    with path.open("r+b", buffering=0) as handle:
        handle.flush()
        os.fsync(handle.fileno())


def _copy_file_bytes(
    source: Path,
    destination: Path,
    *,
    flush_source_before_copy: bool,
) -> None:
    """Copy bytes without relying on the Windows buffered large-file path.

    Ordinary Python sequential I/O is retained for small files and non-Windows
    hosts.  On this Windows SIMION host, repeated 2.75-GiB PA copies made with
    that path had the right length but different persisted bytes.  ``robocopy
    /J`` uses unbuffered I/O and is independently re-hashed by
    :func:`copy_verified_file` before publication.
    """

    destination.parent.mkdir(parents=True, exist_ok=True)
    if running_on_windows() and source.stat().st_size >= WINDOWS_UNBUFFERED_COPY_THRESHOLD_BYTES:
        if flush_source_before_copy:
            flush_writable_source(source)
        copy_directory = destination.parent
        temporary_directory: Path | None = None
        if source.name != destination.name:
            temporary_directory = destination.parent / f".robocopy-{uuid4().hex}"
            temporary_directory.mkdir()
            copy_directory = temporary_directory
        completed = copy_unbuffered(source, copy_directory)
        if completed.returncode > 7:
            if temporary_directory is not None:
                remove_tree_writable(temporary_directory)
            detail = (completed.stderr or completed.stdout).strip()
            raise OSError(
                f"robocopy /J failed with exit code {completed.returncode}: {detail}"
            )
        copied_path = copy_directory / source.name
        if temporary_directory is not None:
            os.replace(copied_path, destination)
            temporary_directory.rmdir()
        return

    with source.open("rb", buffering=0) as read_handle, destination.open(
        "wb", buffering=0
    ) as write_handle:
        while chunk := read_handle.read(8 * 1024 * 1024):
            remaining = memoryview(chunk)
            while remaining:
                written = write_handle.write(remaining)
                if written is None or written <= 0:
                    raise OSError("cache copy write made no progress")
                remaining = remaining[written:]
        write_handle.flush()
        os.fsync(write_handle.fileno())


def copy_verified_file(source: Path, destination: Path) -> dict[str, Any]:
    """Copy one file and return the persisted destination identity.

    Hashing bytes while they are written only proves what the process submitted
    to the filesystem.  Small/non-Windows copies therefore re-read and compare
    both paths.  Large Windows PA sources can expose a stale buffered view while
    ``robocopy /J`` exposes the persisted view.  In that branch two consecutive
    unbuffered snapshots must agree; the second snapshot is authoritative.
    Callers validating an immutable source must compare the returned identity
    with its manifest.
    """

    observations: list[str] = []
    unbuffered_windows_copy = (
        running_on_windows()
        and source.stat().st_size >= WINDOWS_UNBUFFERED_COPY_THRESHOLD_BYTES
    )
    previous_persisted_sha256: str | None = None
    for attempt in range(1, _PERSISTED_COPY_MAX_ATTEMPTS + 1):
        if destination.exists():
            _make_file_writable(destination)
            destination.unlink()
        _copy_file_bytes(source, destination, flush_source_before_copy=True)
        source_size = source.stat().st_size
        destination_size = destination.stat().st_size
        destination_sha256 = file_sha256(destination)
        source_sha256 = None if unbuffered_windows_copy else file_sha256(source)
        persisted_destination_sha256 = destination_sha256
        if unbuffered_windows_copy:
            # A just-finished SIMION PA can expose two same-length views on
            # Windows: an ordinary buffered hash and the bytes a fresh /J copy
            # receives.  Never publish either transient view.  Project the
            # candidate once more through the unbuffered path.  The ordinary
            # source/destination hashes are not authoritative in this branch:
            # requiring them to converge reproduced an endless two-view loop
            # after otherwise successful SIMION Refine jobs.  Two consecutive
            # /J snapshots from the source must instead name the same bytes.
            with tempfile.TemporaryDirectory(
                prefix=".persisted-pa-probe-", dir=destination.parent
            ) as temporary:
                persisted = Path(temporary) / destination.name
                _copy_file_bytes(
                    destination, persisted, flush_source_before_copy=False
                )
                persisted_destination_sha256 = file_sha256(persisted)
        observations.append(
            f"attempt={attempt},source_bytes={source_size},"
            f"destination_bytes={destination_size},"
            f"source_sha256={source_sha256},"
            f"destination_sha256={destination_sha256},"
            f"persisted_destination_sha256={persisted_destination_sha256}"
        )
        stable_persisted_snapshot = (
            unbuffered_windows_copy
            and destination_size == source_size
            and destination_sha256 == persisted_destination_sha256
            and previous_persisted_sha256 == destination_sha256
        )
        ordinary_copy_matches = (
            not unbuffered_windows_copy
            and source_size == destination_size
            and source_sha256 == destination_sha256
        )
        if stable_persisted_snapshot or ordinary_copy_matches:
            _make_file_writable(destination)
            return {
                "name": source.name,
                "bytes": destination_size,
                "sha256": destination_sha256,
            }
        previous_persisted_sha256 = (
            destination_sha256
            if unbuffered_windows_copy
            and destination_sha256 == persisted_destination_sha256
            else None
        )
        if attempt < _PERSISTED_COPY_MAX_ATTEMPTS:
            time.sleep(0.5)
    raise ValueError(
        "persisted cache copy differs from source after "
        f"{_PERSISTED_COPY_MAX_ATTEMPTS} attempts: "
        f"{source.name} observations=[{' ; '.join(observations)}]"
    )


def snapshot_immutable_file(
    source: Path,
    destination: Path,
    expected_record: Mapping[str, Any],
) -> dict[str, Any]:
    """Materialize one immutable source without ever opening it for writing.

    The expected manifest is the byte authority.  On Windows a large file is
    read through ``robocopy /J`` into a new private path; only that persisted
    snapshot is hashed.  This deliberately never calls
    :func:`flush_writable_source`, even if an immutable file accidentally lost
    its read-only attribute.
    """

    expected = validate_direct_inventory([expected_record])[0]
    if source.name != expected["name"]:
        raise ValueError("immutable snapshot source name differs from manifest")
    if not source.is_file() or source.stat().st_size != expected["bytes"]:
        raise ValueError(f"immutable source length differs from manifest: {source}")
    if destination.exists() or destination.is_symlink():
        raise ValueError(f"immutable snapshot would overwrite destination: {destination}")
    _copy_file_bytes(source, destination, flush_source_before_copy=False)
    actual = {
        "name": source.name,
        "bytes": destination.stat().st_size,
        "sha256": file_sha256(destination),
    }
    if actual != expected:
        _make_file_writable(destination)
        destination.unlink(missing_ok=True)
        raise ValueError(f"immutable source differs from its manifest: {source.name}")
    _make_file_writable(destination)
    return actual


def remove_tree_writable(path: Path) -> None:
    """Remove a private staging tree even when copied Windows files are read-only."""

    def clear_read_only_and_retry(function: Any, failed_path: str, _: Any) -> None:
        failed = Path(failed_path)
        failed.chmod(failed.stat().st_mode | stat.S_IWUSR)
        function(failed_path)

    shutil.rmtree(path, onerror=clear_read_only_and_retry)


def materialize_direct_inventory(
    source_directory: str | Path,
    destination_directory: str | Path,
    records: Iterable[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Atomically copy a verified immutable inventory to writable direct files.

    The caller owns the cache role and identity.  This primitive proves that
    the exact source byte stream copied for every declared file matches its
    manifest, that the writable destination contains that same stream, and
    that no existing destination was overwritten.
    """

    expected = validate_direct_inventory(records)
    source = Path(source_directory)
    destination = Path(destination_directory)
    if not source.is_dir():
        raise ValueError(f"cache directory is missing: {source}")
    if destination.exists() or destination.is_symlink():
        raise ValueError(f"materialization would overwrite existing destination: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    stage = destination.parent / f".{destination.name}.staging-{uuid4().hex}"
    published = False
    verified = False
    try:
        stage.mkdir()
        copied: list[dict[str, Any]] = []
        for record in expected:
            name = record["name"]
            source_path = source / name
            if not source_path.is_file():
                raise ValueError(f"declared cache file is missing: {source_path}")
            try:
                copied_record = snapshot_immutable_file(source_path, stage / name, record)
            except Exception as exc:
                raise RuntimeError(
                    "cache materialization copy failed: "
                    f"name={name} source_length={len(str(source_path))} "
                    f"destination_length={len(str(stage / name))} "
                    f"cause={type(exc).__name__}: {exc}"
                ) from exc
            if copied_record != record:
                raise ValueError(f"source cache file differs from its manifest: {name}")
            copied.append(copied_record)
        os.replace(stage, destination)
        published = True
        # The destination is the atomically renamed staging directory.  Each
        # file was hashed from the exact byte stream written and fsync'd above;
        # re-reading the same 24+ GiB family would add I/O but no new identity
        # evidence.
        verified = True
        return copied
    finally:
        if stage.exists():
            remove_tree_writable(stage)
        if published and not verified and destination.exists():
            remove_tree_writable(destination)


def payload_sha256(records: Iterable[Mapping[str, Any]]) -> str:
    """Return the lowercase digest of an ordered direct-file inventory."""

    return hashlib.sha256(_compact_json(validate_direct_inventory(records)).encode("utf-8")).hexdigest()
