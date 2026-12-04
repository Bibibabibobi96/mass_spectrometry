"""Guarded immutable source/checkpoint reuse for ideal OA source calculations."""
from __future__ import annotations

import ast
import copy
import csv
import hashlib
import json
import shutil
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import numpy as np
import scipy

from msplatform.analysis.peak_metrics import AnalysisSettings
from msplatform.contracts.machine_contracts import load_json
from msplatform.execution.context import python_runtime_version
from msplatform.execution.artifact_retention import validate_retention
from msplatform.execution.retention import file_record, verify_record, classify_file
from msplatform.io.file_identity import file_sha256
from msplatform.io.manifest_records import require_completed_terminal_publication

PROJECT_ID = "single_reflection_oa_tof_mass_analyzer"

# Finite inspect-only legacy producer witness; original source is never executed.
_LEGACY_PRODUCER_FUNCTIONS = {'_write_json': '69a7e6a9a872b7d0969b50b8b2d51d2ca8989a16b71c8616fc373eed8d9dfa29',
 '_digest': '799af770547da2b1593b15c4949c585fc28d914855202176a976d9f6d5897c25',
 '_command': 'bc365a31c7bb85a91d9bc277a229315b906327f419c0940390d463e396c7885e',
 '_inputs': '636128dcfd3f69c35998169a30020c8b13aed66082cca49d80696399097ffefc',
 '_settings': '8df2ac7fe3829ec8eab56657fd505eff7b2c95ef1c8b889889935166a4eaa9fe',
 '_working_points': '9094d16433dcdee6bdf9dcc5135dccb0ae90ecbdb88362d6a1640b34bd6fbc23',
 '_run_case': '18a64f3c37e2e3b3197773d0827e021932fb94e9063f41bbac36104f40cac99a',
 '_reuse_case': '8eb2bfc19b2bdb8e47e4df2b66d273ffb855d5388a0c536943f4c18bb2777fb3',
 '_publish_manifest': '1b3df8b66312f2350a90b1bf2d7d70a9883ff003302f3a690da3df2a2b82a74a',
 '_write_report': '1aa6a921b86186a4a4b23882a7935b0e0e7e18fb6be751c5244cd9b0a4a707c5',
 '_prepare_run': '0408eab1734e4849c2c1a83ad19ce39c87fb6ccb99a2fff35cbeccbe30e17139',
 'execute': '35aaabdc934b6172916e99d172cca390a7f4494db9f31ebf09653c1c35e2f6b9',
 'main': '04953a63b827dc415a83aa17f5da64fbcf6ade98f30d2f001f1789f2f4898abf'}
_LEGACY_PRODUCER_TOP_LEVEL = ['7a630925338406195026c335218a1a8fed57f49c12660211176ef18809b976fe',
 '890bede517510aea64e32258c9530f0172f5a6ea2fcbcb247fdadc40c714e8bf',
 '356e6775028bc09e699d8b986887aaebc5e3e8e414a507fe911e3ba7da1264d9',
 'cd368e1323ca66ef47b1c160f651ef9ed6c513861bc160b5c01c36eb7136e49d',
 '092cb77ae0770f1627b29bf41b2732722fbcc3a0e1d77a79674801800a2721d1',
 '211ee42757705c7e350e70e36b762987a737f5e9c268f2a343e2dbfcb8fbea75',
 'ac3a74d6dd975a8e8fe4b7f85fce794793a9355595b850e3926964913948d386',
 '734591fe6aee43764b2c7feaf69f806fec1f5a58bedee51bc0cf5e1c5b36a4de',
 'b461ae95c16c1e73a466fdd306ad6da693ead3a324e5d33627958cc4a2f47e36',
 '9d97d469cf8d66465563e1e22c6dab3b6107819aba2d9956c7080016c1ab9c1b',
 'f7252e3c1dbe1d5edf1f34c020a58a05b55f706b2c1d9479eae91f9a9d4be275',
 'ff05bad0fd9a7212d3cd85fd2726055168be21bc8f6e0d93b29965794b0675d4',
 'daeb2f83800194e0f0fe2bbb6dd603d3e3cb4fc48ac5272304b52ee8789b9831',
 '7dfb3769531200798c4deb8bbda03645308321ac7bb6617fd61bec0e8f7e67b3',
 '59051b17634cdcb5a576ceb58fdc0a4e5652ed3b60d66667e92ddefd931abeca',
 '68c3503c96524a291ba3f175e383b38269e898b6c29bd9965c11d7e1d2ae8ae9',
 'cf089123882c6aebe3ed7be344074e1c1ecb61c6d73e2e8ee8265103a982ac53',
 '271fc31378e1108a9784c29c3c4768de571ce080301b4ad9721ba767fcf5842b',
 'c3c7dcd5d5164b7cfe092b4522d76a0a94657f5607017e900cabe77793434f7f',
 '5bec0e1465cb4defa803aa8eb2995d61e2324278dbbf7da1cc24008155885f74',
 '787c8d08a2d5fef36a8497b85c925d88331642f6a6ca2c329fece071eb9f97b4',
 '8781293c35c519252f845c525a43dfcb2fc14a49f33cdafc49ba73ef553b196c',
 '03776b5a2fdb2ea89bb0dcebea4861e6f8528f2bdf691a1dc014267fd0300d5e',
 'd801c55856ffc60b0f865c5090ee46187210c82749126a69fbf5c57c77846ce6',
 '20064d28c728538c632cfb4073ffa0c1842d4018f4e117ad954228c86eced9cc',
 '25b63c68d07e346a6dc7a9cd1a3f877543d6e50fc33facc6efdcc04b4215eedc',
 '0077ce76a3573ee453aa84bbff3bc4aad7be5059e658d47ec362001276658f41',
 '0c76f4ab1f551bc7b696ed3352998a863d5b4a48986d70de709ab9eca7555d7f',
 'bac5fe9964e1d70e5f07f14177b2abe6b7cd6fe4f14e87155650cdaf64903de5',
 'd1de4c7272d7fc73814274437d78ec3d560718e465f3af3884e569432e2b17eb',
 '6be284e4826dbd186e0991ed1df0accae0150d06a60a129547a1a9b0a3ce32a3',
 'ef35c60df21b04c60d2771381d20ab72efd841f82c1e23dbfe94e71c74b295e3',
 'be6767dd3debdea09edccea6c2c2af628c6025cf732c8353f6063635e367dae8']
_LEGACY_SCIENTIFIC_SOURCE_PAIRS = {
 'ideal_source_comparison': ('8A0358B39EDF3B614C3AF04454E4926B66DD72EA709089E96CDCADEA54B87D98',
                             'BB7B5FF33C845DD8FBCAC95985B5419020E763BE06062253C61119F01A532248'),'oatof_oaaccelerator_coupling': ('0D5D37C11D35A98E494DD2A76A152F2FA0AEDD36D9669978154676DD2F1395A2',
                                  'C63A4E996780C519A7F05B20F12B927EEAB8CE6B4832F49C5FF8E07B274C5178'),
 'reflectron_dual_stage_solver': ('EE7D5D21F8E34A0601451FC79054A048452307CD304E67161978F7CD8F21591D',
                                  'C73B0E452A2688FB05F4141ED6455F36C61824EE6C4EF125359DD1A419C620D2'),
 'accelerator_time_focus': ('09888DE7F7929E074EF38C1B17E5AEE5CA7342FF647794E716B31EB5E95C31C7',
                            '02E0A042FD2FF11946F8F959607435196E15AB97D86467B64086B79292886C1B'),
 'ideal_source_experiment': ('7E29AC168E92E2B04ED6E403A6D7BA35823B8C725D8B7298A4BE7D3304EE9ECB',
                             '124774594D4A242B0A9307CF837784E3E5EA4371238338FD0CD0F651015F4CA8')}

# This finite composition is reviewed against the original experiment functions.
# It is not a replacement hash for the historical frozen file.
_LEGACY_SPLIT_EXPERIMENT_PAIR = (
    "7E29AC168E92E2B04ED6E403A6D7BA35823B8C725D8B7298A4BE7D3304EE9ECB",
    "427EF58D62CF82D785CD8E8E7CB2B402895A615D02026EAA04D85F5ECAC1588A",
)


def _source_experiment_scientific_identity(identities: dict[str, str]) -> str:
    """Bind only the actual split input, case compiler and scientific assessment."""
    roles = ("source_experiment_input", "source_comparison_conclusions", "numerical_case")
    selected = {}
    for name in roles:
        value = identities.get(name)
        if (not isinstance(value, str) or len(value) != 64
                or any(c not in "0123456789abcdefABCDEF" for c in value)):
            raise ValueError("current source experiment composition lacks exact source identity: " + name)
        selected[name] = value.upper()
    return _digest(selected).upper()


def _legacy_scientific_binding(name: str, original_sha: str, current_sha: str) -> bool:
    """Accept only equal bytes or this migration's exact reviewed source pair."""
    original_sha, current_sha = original_sha.upper(), current_sha.upper()
    return (original_sha == current_sha
            or _LEGACY_SCIENTIFIC_SOURCE_PAIRS.get(name) == (original_sha, current_sha)
            or name == "ideal_source_experiment" and (original_sha, current_sha) == _LEGACY_SPLIT_EXPERIMENT_PAIR)

def _ast_identity(node: ast.AST) -> str:
    return hashlib.sha256(ast.dump(node, include_attributes=False).encode()).hexdigest()

def _ideal_case_scientific_projection(node: ast.FunctionDef, *, current: bool) -> ast.FunctionDef:
    """Exclude only the exact, fixed serialization block and its result record."""
    projected = copy.deepcopy(node)
    if current:
        writer = ast.Module(body=projected.body[3:7], type_ignores=[])
        if _ast_identity(writer) != "841a7ffcfa7ea2d4f98024d39ca6558f4d3222e350973e7a13b7f4097f571faf":
            raise ValueError("current ideal particle serialization differs; scientific projection refused")
        del projected.body[3:7]
    else:
        if len(projected.body) < 11 or not isinstance(projected.body[4], ast.With):
            raise ValueError("legacy ideal particle serialization differs")
        del projected.body[3:5]
    result = projected.body[-1]
    if not isinstance(result, ast.Return) or not isinstance(result.value, ast.Dict):
        raise ValueError("ideal case result shape differs")
    pairs = list(zip(result.value.keys, result.value.values, strict=True))
    matching = [i for i, (key, _) in enumerate(pairs) if isinstance(key, ast.Constant) and key.value == "particles"]
    if len(matching) != 1: raise ValueError("ideal case particle record differs")
    index = matching[0]
    del result.value.keys[index]; del result.value.values[index]
    return projected

def _verify_legacy_source(source: str) -> None:
    """Check the complete finite thirteen-function producer without importing it."""
    tree = ast.parse(source)
    functions = {node.name: _ast_identity(node) for node in tree.body if isinstance(node, ast.FunctionDef)}
    if len(functions) != sum(isinstance(node, ast.FunctionDef) for node in tree.body) or functions != _LEGACY_PRODUCER_FUNCTIONS:
        raise ValueError("legacy scientific producer differs: unsupported original function set/body")
    other = [_ast_identity(node) for node in tree.body if not isinstance(node, ast.FunctionDef)]
    if other != _LEGACY_PRODUCER_TOP_LEVEL:
        raise ValueError("legacy numerical imported authority or import-time execution differs")

def _write_json(path: Path, value: Any) -> None:
    """Use the shared atomic writer with the original strict finite-JSON policy."""
    from msplatform.execution.recorded_file_removal import write_json_atomic
    write_json_atomic(path, value, allow_nan=False)

def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()

def _legacy_ideal_parent(previous: Path | None) -> bool:
    if previous is None:
        return False
    config = load_json(previous / "run_config.json")
    return "numerical_case" not in config.get("input_sha256", {}) or "legacy_numerical_projection" in config.get("inputs", {})

def _legacy_ideal_binding(previous: Path, path: Path, manifest: dict[str, Any], label: str, *, verify: bool = True) -> dict[str, Any]:
    path = path.resolve(strict=True)
    if not path.is_relative_to(previous):
        raise ValueError(f"legacy {label} escapes its original owner")
    records = [manifest["run_config"], *manifest.get("inputs", {}).values(), *manifest.get("outputs", [])]
    matches = [item for item in records if Path(item["path"]).resolve() == path]
    if not matches or len({(item.get("bytes"), item.get("sha256")) for item in matches}) != 1:
        raise ValueError(f"legacy {label} lacks its original manifest binding")
    if manifest.get("schema_version") == 2:
        classify = classify_file
        for record in manifest.get("outputs", []):
            if Path(record["path"]).resolve() == path and record.get("retention_role") != classify(path, bytes_count=int(record["bytes"])):
                raise ValueError(f"legacy {label} retained output role differs")
    if verify:
        verify_record("legacy " + label, matches[0])
    return matches[0]

def _legacy_ideal_projection(previous: Path, identities: dict[str, str], seed: int,
                             mode: str, protection: dict[str, Any]) -> dict[str, Any]:
    """Prove one old basic producer, its environment and full scientific inputs."""
    require_completed_terminal_publication(previous / "run_manifest.json")
    verify_record("protected original manifest", protection["source_reference"]["manifest_record"])
    manifest = load_json(previous / "run_manifest.json")
    parent = load_json(previous / "run_config.json")
    if (manifest.get("schema_version") not in (1, 2) or manifest.get("role") != "simulation_run_manifest"
            or manifest.get("status") not in {"success", "failed"} or manifest.get("lifecycle_state") == "provisional"
            or parent.get("schema_version") != 2 or parent.get("mode") != "ideal_source_comparison"
            or mode != "ideal_source_comparison" or parent.get("project") != PROJECT_ID
            or parent.get("run_id") != previous.name or manifest.get("run_id") != previous.name
            or manifest.get("project") != parent["project"] or manifest.get("mode") != parent["mode"]):
        raise ValueError("legacy resume supports only a completed original basic ideal-source producer")
    _legacy_ideal_binding(previous, previous / "run_config.json", manifest, "run config")
    if manifest["schema_version"] == 2:
        retention = validate_retention(parent.get("artifact_retention"))
        expected = {"policy_version": retention.policy_version, "class": retention.class_id, "reason": retention.reason}
        if manifest.get("artifact_retention") != expected:
            raise ValueError("legacy v2 retention contract differs from original config")
    summary = load_json(previous / "summary.json")
    _legacy_ideal_binding(previous, previous / "summary.json", manifest, "summary")
    if (summary.get("status") != manifest["status"] or summary.get("role") != "ideal_source_comparison_summary"
            or type(summary.get("completed_cases")) is not int or type(summary.get("planned_cases")) is not int
            or not 0 <= summary["completed_cases"] <= summary["planned_cases"]):
        raise ValueError("legacy producer summary/terminal case facts differ")
    expected_roles = {"experiment", "entrypoint", "analysis_contract", "particle_policy", "peak_metrics",
        "accelerator_time_focus", "accelerator_three_zone_theory", "accelerator_two_zone_geometry",
        "ideal_source_comparison", "ideal_source_experiment", "ideal_source_comparison_plot",
        "three_zone_ideal_theory", "oatof_oaaccelerator_coupling", "reflectron_dual_stage_solver"}
    if set(parent.get("inputs", {})) != expected_roles or set(parent.get("input_sha256", {})) != expected_roles:
        raise ValueError("legacy frozen scientific input role set is incomplete or unsupported")
    for name, value in parent["inputs"].items():
        path = Path(value)
        record = _legacy_ideal_binding(previous, path, manifest, "input " + name)
        if record["sha256"] != parent["input_sha256"][name].upper():
            raise ValueError(f"legacy frozen input identity differs: {name}")
        if name == "accelerator_two_zone_geometry":
            if parent["input_sha256"][name].upper() != "C85505DF65FB9ACD0C19085EDE5CC802A6F5729C33181AE0C4A69947B1D93D3C":
                raise ValueError("unsupported original two-zone provenance source")
        elif name not in {"entrypoint", "ideal_source_comparison_plot"} and not _legacy_scientific_binding(
                name, parent["input_sha256"][name],
                _source_experiment_scientific_identity(identities) if name == "ideal_source_experiment" else identities[name]):
            raise ValueError(f"legacy scientific input changed: {name}; recompute affected cases")
    environment = {"python": python_runtime_version(), "numpy": np.__version__, "scipy": scipy.__version__}
    original_identity = _digest({"inputs": parent["input_sha256"], "seed": seed, **environment})
    if parent.get("run_instance", {}).get("seed") != seed or parent.get("numerical_identity") != original_identity:
        raise ValueError("legacy original identity cannot prove the requested seed/environment; recover original environment or recompute cases")
    source = Path(parent["inputs"]["entrypoint"]).read_text(encoding="utf-8")
    _verify_legacy_source(source)
    from msplatform.applications import oa_ideal_case
    from msplatform.assembly.models.oa_tof import ideal_source_working_points
    numerical = Path(oa_ideal_case.__file__).read_text(encoding="utf-8")
    old_functions = {node.name: node for node in ast.parse(source).body if isinstance(node, ast.FunctionDef)}
    new_functions = {node.name: node for node in ast.parse(numerical).body if isinstance(node, ast.FunctionDef)}
    working_points = ast.parse(Path(ideal_source_working_points.__file__).read_text(encoding="utf-8"))
    new_functions.update({node.name: node for node in working_points.body if isinstance(node, ast.FunctionDef)})
    if _ast_identity(old_functions["_working_points"]) != _ast_identity(new_functions["_working_points"]):
        raise ValueError("legacy scientific producer differs: _working_points; recompute affected cases")
    if _ast_identity(_ideal_case_scientific_projection(old_functions["_run_case"], current=False)) != _ast_identity(
            _ideal_case_scientific_projection(new_functions["_run_case"], current=True)):
        raise ValueError("legacy scientific producer differs: _run_case; recompute affected cases")
    settings = copy.deepcopy(new_functions["_settings"])
    settings.args.args = []
    settings.body[0] = ast.parse('kde = load_json(PROJECT_ROOT / "config/analysis_contract.json")["kde"]').body[0]
    if _ast_identity(old_functions["_settings"]) != _ast_identity(settings):
        raise ValueError("legacy scientific producer differs: frozen-contract settings mapping")
    return {"schema_version": 1, "role": "ideal_source_legacy_numerical_projection",
            "original_owner": str(previous), "original_identity": original_identity,
            "original_manifest": file_record(previous / "run_manifest.json"),
            "original_source": file_record(Path(parent["inputs"]["entrypoint"])),
            "source_witness_semantics": "original producer bytes inspected for equivalence; never imported or executed in this child",
            "original_input_sha256": parent["input_sha256"], "verified_environment": environment,
            "actual_modern_numerical_input_sha256": {name: value for name, value in identities.items()
                if name not in {"entrypoint", "ideal_source_comparison_plot"}},
            "source_reference": protection["source_reference"], "execution_context": protection["execution_context"],
            "settings_proof": "every reused checkpoint is rechecked against its bound raw CSV with frozen Settings; no claim that legacy live-path reads were frozen",
            "source_witness_limit": "known original producer/input evidence, not complete historical transitive execution closure; no missing historical constant source is backfilled"}

def _legacy_csv_analysis(previous: Path, document: dict[str, Any], config: dict[str, Any], settings: AnalysisSettings) -> None:
    """Verify old analysis from its original full-mother CSV, without resampling."""
    from collections import Counter
    from msplatform.assembly.models.oa_tof.ideal_source_comparison import _peak_summary
    path = previous / "results" / document["particles"]["path"]
    with path.open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream)
        rows = list(reader)
    count = config["sampling"]["particle_count"]
    if [int(row["particle_id"]) for row in rows] != list(range(1, count + 1)):
        raise ValueError("legacy CSV does not preserve the original complete particle IDs")
    for row in rows:
        if not np.isfinite(float(row["source_x_mm"])) or not np.isfinite(float(row["source_velocity_m_per_s"])):
            raise ValueError("legacy source state is incomplete or nonfinite")
    for name, arm in document["arms"].items():
        counts = dict(sorted(Counter(row[name + "__classification"] for row in rows).items()))
        arrivals = [row for row in rows if row[name + "__classification"] == "detector_arrival"]
        if counts != arm["classification_counts"] or arm["mother_particle_count"] != count or arm["axial_model_reachability_fraction"] != len(arrivals) / count or arm["full_cohort_reachable"] != (len(arrivals) == count):
            raise ValueError("legacy CSV classification/mother cohort differs from checkpoint")
        times = np.asarray([float(row[name + "__tof_us"]) for row in arrivals])
        if not np.all(np.isfinite(times)) or any(row[name + "__tof_us"] for row in rows if row[name + "__classification"] != "detector_arrival"):
            raise ValueError("legacy CSV has contradictory arrival state")
        recalculated = _peak_summary(times, config["source"]["mass_to_charge_th"], settings)
        if any(arm.get(key) != value for key, value in recalculated.items()):
            raise ValueError("legacy raw CSV cannot reproduce checkpoint metrics with its frozen analysis contract; reanalyze the retained CSV")
        metrics = recalculated.get("peak_metrics") or {}
        if arm["resolution"] != metrics.get("mass_resolution") or arm["fwhm_ns"] != metrics.get("direct_fwhm_tof_ns"):
            raise ValueError("legacy checkpoint summary metrics differ from raw CSV")

def _reuse_case(previous: Path | None, case: dict[str, Any], identity: str, destination: Path, *,
                frozen_inputs: dict,
                settings: AnalysisSettings) -> dict[str, Any] | None:
    if previous is None:
        return None
    projected = _reuse_legacy_ideal_case(previous, case, identity, destination,
                                          frozen_inputs=frozen_inputs, settings=settings)
    if projected is not None:
        return projected
    path = previous / "results" / f"{case['case_id']}.json"
    if not path.is_file():
        return None
    document = load_json(path)
    if document["identity"] != identity or document["case"] != case or document["record_sha256"] != _digest({k: v for k, v in document.items() if k != "record_sha256"}):
        raise ValueError(f"checkpoint identity/content mismatch: {path}")
    record = document["particles"]
    if Path(record["path"]).name != record["path"]:
        raise ValueError("checkpoint particle file must be local to results")
    verify_record("checkpoint particles", record, base_dir=path.parent)
    shutil.copy2(path.parent / record["path"], destination / record["path"])
    shutil.copy2(path, destination / path.name)
    return document

def _reuse_legacy_ideal_case(previous: Path, case: dict[str, Any], identity: str, destination: Path, *,
                            frozen_inputs: dict,
                            settings: AnalysisSettings) -> dict[str, Any] | None:
    if "legacy_numerical_projection" not in frozen_inputs:
        return None
    proof_value = frozen_inputs["legacy_numerical_projection"]["path"]
    if not proof_value:
        return None
    proof = load_json(Path(proof_value))
    original = Path(proof["original_owner"])
    path = original / "results" / f"{case['case_id']}.json"
    if not path.is_file():
        return None
    manifest = load_json(original / "run_manifest.json")
    _legacy_ideal_binding(original, path, manifest, "case checkpoint")
    document = load_json(path)
    if (document.get("identity") != proof["original_identity"] or document.get("case") != case
            or document.get("record_sha256") != _digest({key: value for key, value in document.items() if key != "record_sha256"})):
        raise ValueError("legacy checkpoint identity/case/content mismatch")
    relative_csv = document["particles"]["path"]
    if Path(relative_csv).name != relative_csv:
        raise ValueError("original legacy particle file must be local to original results")
    csv_path = path.parent / relative_csv
    record = _legacy_ideal_binding(original, csv_path, manifest, "case CSV", verify=False)
    if (record["bytes"], record["sha256"]) != (document["particles"]["bytes"], document["particles"]["sha256"]):
        raise ValueError("legacy checkpoint CSV and original manifest identity differ")
    verify_record("legacy checkpoint CSV", document["particles"], base_dir=path.parent)
    frozen_experiment = load_json(Path(frozen_inputs["experiment"]["path"]))
    _legacy_csv_analysis(original, document, frozen_experiment, settings)
    # Canonical state/events remain the original complete CSV. No row is
    # resampled, renumbered, copied, filtered or rewritten in this child.
    derived = {**document, "identity": identity,
        "particles": {**document["particles"], "path": str(csv_path.resolve())},
        "derived_from": {"original_identity": proof["original_identity"], "checkpoint": file_record(path),
                         "original_csv": record, "source_owner": str(original)}}
    derived.pop("record_sha256")
    derived["record_sha256"] = _digest(derived)
    _write_json(destination / path.name, derived)
    return derived

def _source_references(previous: Path | None) -> tuple[list[dict], dict | None]:
    """Select existing manifests; only the original owner acquires their leases."""
    if previous is None:
        return [], None
    previous = Path(previous).resolve(strict=True)
    manifest = previous / "run_manifest.json"
    if not manifest.is_file():
        raise ValueError("resume source lacks its bound terminal manifest")
    references = [{"manifest_record": file_record(manifest),
                   "protected_paths": [str(previous)], "protected_cache_keys": []}]
    if not _legacy_ideal_parent(previous):
        return references, None
    parent = load_json(previous / "run_config.json")
    original = previous
    reference = references[0]
    if "legacy_numerical_projection" in parent.get("inputs", {}):
        path = Path(parent["inputs"]["legacy_numerical_projection"])
        if not path.resolve().is_relative_to(previous) or file_sha256(path) != parent["input_sha256"]["legacy_numerical_projection"]:
            raise ValueError("derived legacy source proof is missing or changed")
        proof = load_json(path)
        if proof.get("role") != "ideal_source_legacy_numerical_projection":
            raise ValueError("unsupported derived legacy numerical source")
        original = Path(proof["original_owner"]).resolve(strict=True)
        reference = proof["source_reference"]
        if Path(reference["manifest_record"]["path"]).resolve() != original / "run_manifest.json":
            raise ValueError("derived legacy source does not bind its original owner")
        references.append(reference)
    return references, {"source_reference": reference, "source_references": references,
                        "original_owner": str(original)}

@contextmanager
def _guard_resume_source(previous: Path | None, store: Any):
    """Hold an explicit historical source or its Store asset through publication."""
    if previous is None:
        yield ()
        return
    from msplatform.execution.native_source_guard import guard_stopped_store_evidence
    from msplatform.io.file_identity import guarded_file_identity
    record = file_record(previous / "run_manifest.json", "required_evidence")
    manifest_path = Path(record["path"]).resolve(strict=True)
    if not manifest_path.is_relative_to(store.root / "assets"):
        with guarded_file_identity(manifest_path, expected_bytes=record["bytes"],
                                   expected_sha256=record["sha256"]):
            yield ()
        return
    parts = manifest_path.relative_to(store.root).parts
    if len(parts) < 6 or parts[:2] != ("assets", "native_stage"):
        raise ValueError("resume source Store identity differs")
    asset_id = parts[3]
    state = store.asset_status(asset_id)["state"]
    if state == "ready":
        with store.claim_verified(asset_id) as asset_root:
            if asset_root != store.root.joinpath(*parts[:4]):
                raise ValueError("resume source Store owner differs")
            yield (asset_id,)
        return
    if state != "failed":
        raise ValueError("resume source Store stage is not terminal")
    with guard_stopped_store_evidence(store, record) as (manifest, hold_records):
        hold_records(manifest["outputs"])
        yield ()

def _numerical_identity(input_sha256: dict[str, str], *, seed: int) -> str:
    """Preserve the original scientific/config/seed/environment dependency set.

    The whole frozen provider and engineering policy are execution provenance;
    neither is silently promoted to a numerical or modern-resume dependency.
    """
    numerical_inputs = {name: value for name, value in input_sha256.items()
                        if name not in {"entrypoint", "ideal_source_comparison_plot"}}
    return _digest({"inputs": numerical_inputs, "seed": seed,
                    "python": python_runtime_version(), "numpy": np.__version__,
                    "scipy": scipy.__version__})
