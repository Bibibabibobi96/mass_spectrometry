"""Read and validate the recorded flat SIMION PA cache layout."""
from __future__ import annotations
import json
import re
import stat
from pathlib import Path
from msplatform.adapters.simion.pa_identity import PAFamilyCacheError
from msplatform.adapters.simion.pa_family_records import RECOVERY_DIRECTORY
from msplatform.adapters.simion.recorded_pa_family import read_recorded_pa_family, read_recorded_pa_transaction
from msplatform.io.manifest_records import file_record
from msplatform.contracts.immutable_pa_parity import MANIFEST_FILENAME, PARITY_FILENAME


PA_FAMILY_CACHE_NODE_SHA256 = re.compile(r"^[A-Fa-f0-9]{64}$")
PA_FAMILY_CACHE_RUNTIME_DIRECTORIES = {".locks", ".staging"}


def _load_pa_family_cache_pointer(pointer_path: Path, cache_key: str) -> str:
    try:
        pointer = json.loads(pointer_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AssertionError(f"{pointer_path}: PA-family cache pointer is unreadable") from exc
    generation = pointer.get("generation_sha256") if isinstance(pointer, dict) else None
    if (
        not isinstance(pointer, dict)
        or set(pointer) != {"cache_key", "generation_sha256"}
        or not isinstance(pointer.get("cache_key"), str)
        or pointer["cache_key"].casefold() != cache_key.casefold()
        or not isinstance(generation, str)
        or PA_FAMILY_CACHE_NODE_SHA256.fullmatch(generation) is None
    ):
        raise AssertionError(f"{pointer_path}: PA-family cache pointer differs")
    return generation


def _verify_pa_family_recovery_tree(
    key_root: Path, generation_nodes: list[Path], selected: Path, *, verify_hashes: bool
) -> dict | None:
    recovery = key_root / RECOVERY_DIRECTORY
    try:
        recovery.lstat()
    except FileNotFoundError:
        return None

    def regular(path: Path, *, directory: bool) -> bool:
        info = path.lstat()
        kind = stat.S_ISDIR if directory else stat.S_ISREG
        return kind(info.st_mode) and not (
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        )

    if not regular(recovery, directory=True):
        raise PAFamilyCacheError("PA cache recovery must be a regular directory")
    generations = {path.name.casefold(): path for path in generation_nodes}
    recovery_nodes = list(recovery.iterdir())
    if not recovery_nodes:
        raise PAFamilyCacheError("PA cache recovery tree is empty")
    if len({path.name.casefold() for path in recovery_nodes}) != len(recovery_nodes):
        raise PAFamilyCacheError("duplicate case-insensitive PA cache recovery generation")
    selected_manifest = None
    for recovered in recovery_nodes:
        generation = generations.get(recovered.name.casefold())
        if (generation is None or not regular(recovered, directory=True)
                or not regular(generation, directory=True)):
            raise PAFamilyCacheError("PA cache recovery generation is unregistered or non-regular")
        groups = list(recovered.iterdir())
        for group in groups:
            if not regular(group, directory=True):
                raise PAFamilyCacheError("PA cache recovery group must be a regular directory")
            members = list(group.iterdir())
            if ({path.name for path in members} != {MANIFEST_FILENAME, PARITY_FILENAME}
                    or any(not regular(path, directory=False) for path in members)):
                raise PAFamilyCacheError("PA cache recovery bundle inventory differs")
        manifest = read_recorded_pa_family(
            file_record(generation / "cache_manifest.json"), verify_payload=verify_hashes and generation == selected
        )
        if (manifest["cache_key"].casefold() != key_root.name.casefold()
                or manifest["generation_sha256"].casefold() != recovered.name.casefold()):
            raise PAFamilyCacheError("PA cache recovery generation identity differs")
        expected = {group["bundle"] for group in manifest.get("redundancy", {}).get("groups", [])}
        if not expected or {group.name for group in groups} != expected:
            raise PAFamilyCacheError("PA cache recovery groups differ from the generation")
        if generation == selected:
            selected_manifest = manifest
    return selected_manifest


def verify_common_pa_family_cache(cache_root: Path, verify_hashes: bool = False) -> None:
    """Validate the legacy v1/v2 PA-family layout; Store assets use catalog claims."""
    if not cache_root.exists():
        return
    if not cache_root.is_dir():
        raise AssertionError(f"{cache_root}: common PA-family cache is not a directory")
    key_names: set[str] = set()
    for node in cache_root.iterdir():
        if node.name == ".transactions":
            if not node.is_dir() or node.is_symlink():
                raise AssertionError(f"{node}: invalid PA-family transaction directory")
            for transaction in node.iterdir():
                if (not transaction.is_dir() or transaction.is_symlink()
                        or PA_FAMILY_CACHE_NODE_SHA256.fullmatch(transaction.name) is None):
                    raise AssertionError(f"{transaction}: invalid PA-family transaction node")
                try:
                    read_recorded_pa_transaction(file_record(transaction / "transaction.json"))
                except PAFamilyCacheError as exc:
                    raise AssertionError(f"{transaction}: invalid PA-family transaction") from exc
                for member in transaction.iterdir():
                    if member.name == "transaction.json":
                        continue
                    if (member.name not in {"payload", "build-scratch"} or member.is_symlink()
                            or not member.is_dir() or any(member.iterdir())):
                        raise AssertionError(f"{member}: unexpected PA-family transaction payload")
            continue
        if node.name in {".locks", ".build-locks"}:
            if not node.is_dir() or node.is_symlink():
                raise AssertionError(f"{node}: invalid PA-family lock directory")
            for lock in node.iterdir():
                if (not lock.is_file() or lock.is_symlink() or lock.suffix != ".lock"
                        or PA_FAMILY_CACHE_NODE_SHA256.fullmatch(lock.stem) is None):
                    raise AssertionError(f"{lock}: invalid PA-family lock file")
            continue
        if node.name in PA_FAMILY_CACHE_RUNTIME_DIRECTORIES:
            if not node.is_dir() or any(node.iterdir()):
                raise AssertionError(f"{node}: PA-family cache runtime directory is not empty")
            continue
        if not node.is_dir() or PA_FAMILY_CACHE_NODE_SHA256.fullmatch(node.name) is None:
            raise AssertionError(f"{node}: invalid common PA-family cache node")
        normalized_key = node.name.casefold()
        if normalized_key in key_names:
            raise AssertionError(f"{node}: duplicate case-insensitive PA-family cache key")
        key_names.add(normalized_key)
        expected_entries = {"current_generation.json", "generations"}
        actual_entries = {item.name for item in node.iterdir()}
        if not expected_entries <= actual_entries or actual_entries - expected_entries - {RECOVERY_DIRECTORY}:
            raise AssertionError(f"{node}: PA-family cache key layout differs")
        generations = node / "generations"
        if not generations.is_dir():
            raise AssertionError(f"{node}: PA-family cache generations are missing")
        generation_nodes = list(generations.iterdir())
        if not generation_nodes:
            raise AssertionError(f"{node}: PA-family cache generations are empty")
        seen_generations: set[str] = set()
        for generation_node in generation_nodes:
            if (not generation_node.is_dir()
                    or PA_FAMILY_CACHE_NODE_SHA256.fullmatch(generation_node.name) is None):
                raise AssertionError(f"{generation_node}: invalid PA-family cache generation node")
            normalized_generation = generation_node.name.casefold()
            if normalized_generation in seen_generations:
                raise AssertionError(f"{generation_node}: duplicate case-insensitive PA-family cache generation")
            seen_generations.add(normalized_generation)
        current_generation = _load_pa_family_cache_pointer(node / "current_generation.json", node.name)
        selected = generations / current_generation
        if not selected.is_dir():
            selected = next((item for item in generation_nodes
                             if item.name.casefold() == current_generation.casefold()), None)
        if selected is None or not selected.is_dir():
            raise AssertionError(f"{node}: PA-family cache current generation is missing")
        try:
            manifest = _verify_pa_family_recovery_tree(
                node, generation_nodes, selected, verify_hashes=verify_hashes
            )
            if manifest is None:
                manifest = read_recorded_pa_family(file_record(selected / "cache_manifest.json"), verify_payload=verify_hashes)
            if any((selected / record["name"]).is_symlink()
                   or (selected / record["name"]).stat().st_size != record["bytes"]
                   for record in manifest["files"]):
                raise PAFamilyCacheError("PA cache payload type or byte count differs")
        except PAFamilyCacheError as exc:
            raise AssertionError(f"{selected}: PA-family cache generation differs") from exc
        if (manifest["cache_key"].casefold() != node.name.casefold()
                or manifest["generation_sha256"].casefold() != current_generation.casefold()):
            raise AssertionError(f"{selected}: PA-family cache pointer differs from manifest")
