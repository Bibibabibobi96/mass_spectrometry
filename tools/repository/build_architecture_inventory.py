"""Build a current ownership inventory and authenticate its fixed D0 evidence."""
from __future__ import annotations

import argparse
import ast
import hashlib
from collections import defaultdict
import json
from pathlib import Path, PurePosixPath
import subprocess
import sys
import tomllib
from typing import Any

from tools.repository.repository_root import REPO_ROOT

D0_INVENTORY = "docs/development/architecture-migration-d0-inventory.json"
D0_COMMIT = "6457c4744909284b3c85a4cc6cac443d2d352bf5"
D0_SHA256 = "ee8a45ae542f5e3b9b5a6f4fc80903bb3eb5a3d18f78837dc2d958cc46acfdb9"
CODE_SUFFIXES = {".py", ".ps1", ".lua", ".m", ".gem", ".fly2"}
AUTHOR_ROOTS = ("research/", "presets/")
OBSERVED_SOURCE_PATHS = ("src", "tools", "tests", "research", "presets", "pyproject.toml")
REQUIRED_FIELDS = {
    "path", "entry", "responsibility", "consumers", "scientific_owner", "execution_owner",
    "data_owner", "target", "disposition", "exception", "verification", "relation", "review",
}


def read_source(path: Path) -> str:
    payload = path.read_bytes()
    if payload.startswith((b"\xff\xfe", b"\xfe\xff")):
        return payload.decode("utf-16")
    return payload.decode("utf-8-sig")


def tracked_files(root: Path) -> list[str]:
    result = subprocess.run([
        "git", "ls-files", "--cached", "--others", "--exclude-standard", "-z", "--",
        *OBSERVED_SOURCE_PATHS,
    ], cwd=root, check=True, capture_output=True, timeout=60).stdout
    return sorted(item.decode("utf-8") for item in result.split(b"\0")
                  if item and (root / item.decode("utf-8")).is_file())


def source_observation(root: Path, tracked: list[str]) -> dict[str, Any]:
    """Identify the observed inputs, including uncommitted and untracked bytes."""
    def git(*args: str) -> bytes:
        return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, timeout=60).stdout
    digest = hashlib.sha256()
    for name in tracked:
        encoded = name.encode("utf-8")
        content_hash = hashlib.sha256((root / name).read_bytes()).digest()
        digest.update(len(encoded).to_bytes(8, "big"))
        digest.update(encoded)
        digest.update(content_hash)
    status = git("status", "--porcelain=v1", "-z", "--untracked-files=all", "--",
                 *OBSERVED_SOURCE_PATHS)
    return {"head_sha": git("rev-parse", "HEAD").decode().strip(),
            "head_tree_sha": git("rev-parse", "HEAD^{tree}").decode().strip(),
            "input_files_sha256": digest.hexdigest(),
            "input_file_count": len(tracked),
            "input_worktree_dirty": bool(status),
            "input_status_sha256": hashlib.sha256(status).hexdigest()}


def historical_d0_bytes(root: Path = REPO_ROOT) -> bytes:
    """Read and authenticate the original fixed D0 Git blob, without rewriting it."""
    result = subprocess.run(["git", "show", D0_COMMIT + ":" + D0_INVENTORY],
                            cwd=root, check=True, capture_output=True, timeout=60).stdout
    if hashlib.sha256(result).hexdigest() != D0_SHA256:
        raise ValueError("original D0 inventory identity differs")
    return result


def module_name(path: str) -> str | None:
    pure = PurePosixPath(path)
    if pure.suffix != ".py" or not path.startswith(("src/msplatform/", "tools/", "tests/")):
        return None
    parts = list(pure.with_suffix("").parts)
    if path.startswith("src/"):
        parts.pop(0)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def resolve_import(node: ast.AST, current: str) -> list[str]:
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if not isinstance(node, ast.ImportFrom):
        return []
    base = node.module or ""
    if node.level:
        parts = current.split(".")[:-1]
        base = ".".join(parts[:len(parts) - node.level + 1] + ([base] if base else []))
    return [base] if base else []


def python_consumers(
    root: Path, paths: list[str], *, consumers: list[str] | None = None,
) -> dict[str, list[str]]:
    modules = {module_name(path): path for path in paths
               if not path.startswith("tests/") and module_name(path)}
    packages = {name.rsplit(".", 1)[0] for name in modules if name}
    result: dict[str, set[str]] = defaultdict(set)
    for path in paths if consumers is None else consumers:
        current = module_name(path)
        if current is None or (consumers is None and path.startswith("tests/")):
            continue
        try:
            source = read_source(root / path)
            # A direct test imports the module or its parent package.
            if consumers is not None and not any(
                name in source or name.rpartition(".")[0] in source for name in modules
            ):
                continue
            tree = ast.parse(source, filename=path)
        except (SyntaxError, UnicodeError) as error:
            raise ValueError(f"cannot inventory Python source {path}: {error}") from error
        import_context = current + ".__init__" if path.endswith("/__init__.py") else current
        for node in ast.walk(tree):
            for imported in resolve_import(node, import_context):
                candidates = [imported]
                if isinstance(node, ast.ImportFrom):
                    candidates.extend(f"{imported}.{alias.name}" for alias in node.names)
                for candidate in candidates:
                    selected = modules.get(candidate)
                    if selected is None and candidate in packages:
                        selected = modules.get(candidate + ".__init__")
                    if selected is not None and selected != path:
                        result[selected].add(path)
    return {path: sorted(values) for path, values in result.items()}


def direct_contract_tests(root: Path, sources: list[str], roots: list[str]) -> dict[str, list[str]]:
    """Find source-owned tests by convention and verify the import, not the filename alone."""
    names = {source: f"test_{PurePosixPath(source).name}" for source in sources}
    expected = set(names.values())
    tests = [path.relative_to(root).as_posix()
             for owner in roots for path in (root / owner).rglob("test_*.py") if path.name in expected]
    return {source: owners for source, consumers in python_consumers(root, sources, consumers=tests).items()
            if (owners := [test for test in consumers if PurePosixPath(test).name == names[source]])}


def package_memberships(root: Path, paths: list[str]) -> dict[str, list[str]]:
    document = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    declarations = document["tool"]["setuptools"]["package-data"]
    tracked = set(paths)
    memberships: dict[str, list[str]] = defaultdict(list)
    for package, patterns in declarations.items():
        package_root = "src/" + package.replace(".", "/")
        for pattern in patterns:
            for match in (root / package_root).glob(pattern):
                if not match.is_file():
                    continue
                path = match.relative_to(root).as_posix()
                if path in tracked:
                    memberships[path].append(package)
    return memberships


def profile_entrypoints(root: Path, paths: list[str]) -> dict[str, list[str]]:
    result: dict[str, set[str]] = defaultdict(set)
    for path in paths:
        if not path.endswith("execution_profiles.json"):
            continue
        document = json.loads(read_source(root / path))
        for profile in document.get("profiles", []):
            for step in profile.get("steps", []):
                target = step.get("entrypoint")
                if target in paths:
                    result[target].add(path + "#" + profile.get("profile_id", "unknown"))
    return {path: sorted(values) for path, values in result.items()}


def referenced_consumers(root: Path, paths: list[str]) -> dict[str, list[str]]:
    """Resolve selected author and unambiguous cross-language source references."""
    import re
    by_name: dict[str, list[str]] = defaultdict(list)
    for path in paths:
        by_name[PurePosixPath(path).name].append(path)
    unique = {name: values[0] for name, values in by_name.items() if len(values) == 1}
    pattern = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*\.(?:json|toml|py|ps1|lua|m|csv|ion|iob|gem|fly2)")
    result: dict[str, set[str]] = defaultdict(set)
    selectable = set(paths)
    workspace = root.resolve()
    for source in paths:
        if source.startswith("research/") and source.endswith(".toml"):
            base = tomllib.loads(read_source(root / source)).get("base")
            if isinstance(base, str):
                target = ((root / source).parent / base).resolve()
                if target.is_relative_to(workspace):
                    relative = target.relative_to(workspace).as_posix()
                    if relative in selectable and relative != source:
                        result[relative].add(source)
        if PurePosixPath(source).suffix not in {".py", ".ps1", ".lua", ".m"}:
            continue
        for match in pattern.finditer(read_source(root / source)):
            target = unique.get(match.group(0))
            if target is not None and target != source:
                result[target].add(source)
    return {path: sorted(values) for path, values in result.items()}


def selected_paths(root: Path, tracked: list[str]) -> list[str]:
    package = package_memberships(root, tracked)
    profiles = profile_entrypoints(root, tracked)
    selected = set(package) | set(profiles)
    for path in tracked:
        if path.startswith(("src/msplatform/", "tools/repository/")) and (
                PurePosixPath(path).suffix in CODE_SUFFIXES or path.endswith(".json")):
            selected.add(path)
        if path.startswith(AUTHOR_ROOTS) and path.endswith((".toml", ".json")):
            selected.add(path)
        if path == "pyproject.toml":
            selected.add(path)
        if path.startswith("tests/") and (
                PurePosixPath(path).name.startswith(("run_", "verify_"))
                or "/support/" in "/" + path):
            selected.add(path)
    production_text = "\n".join(
        read_source(root / path)
        for path in sorted(selected)
        if PurePosixPath(path).suffix in {".py", ".ps1"}
    )
    import re
    for match in re.finditer(r"tests/[A-Za-z0-9_.\-/]+\.(?:py|ps1|lua|m)", production_text):
        if match.group(0) in tracked:
            selected.add(match.group(0))
    return sorted(selected)


def responsibility(root: Path, path: str) -> str:
    suffix = PurePosixPath(path).suffix
    if suffix in {".iob", ".pa0"}:
        return f"Versioned binary native resource; identity and package role only: {PurePosixPath(path).name}"
    if suffix in {".parquet", ".h5", ".hdf5"}:
        return f"Versioned binary scientific data; identity and package role only: {PurePosixPath(path).name}"
    if suffix == ".py":
        tree = ast.parse(read_source(root / path), filename=path)
        summary = (ast.get_docstring(tree) or "").splitlines()
        return summary[0] if summary and summary[0] else f"Python implementation owned by {owners(path)[0]}"
    if suffix == ".json":
        document = json.loads(read_source(root / path))
        if isinstance(document, dict) and isinstance(document.get("role"), str):
            return document["role"]
        return f"Versioned JSON input/schema/profile: {PurePosixPath(path).name}"
    if suffix == ".toml":
        return f"Explicit author or packaging TOML input: {PurePosixPath(path).name}"
    comment = {"ps1": "#", "lua": "--", "m": "%", "gem": "#", "fly2": "--"}.get(suffix, "#")
    for line in read_source(root / path).splitlines()[:20]:
        stripped = line.strip().lstrip(comment).strip()
        if stripped and not stripped.startswith(("<#", "REPOSITORY_CONTRACT")):
            return stripped
    return f"Native or repository resource owned by {owners(path)[0]}"


def component_id(path: str) -> str | None:
    parts = PurePosixPath(path).parts
    if len(parts) > 3 and parts[:3] == ("src", "msplatform", "components"):
        return parts[3]
    return None


def workflow_owner(path: str) -> str:
    relative = path.removeprefix("src/msplatform/workflows/")
    prefix = relative.split("/", 1)[0].split("_", 1)[0]
    for token, owner in (("ion_processor", "ion_processor"), ("mr_", "multi_reflection_tof"),
                         ("oa_mr", "Assembly OA–MR science"), ("oa_tof", "Assembly OA–TOF science"),
                         ("oa_", "orthogonal_accelerator"), ("oatof", "Assembly OA–TOF science"),
                         ("rf_", "rf_multipole"), ("dual_cone", "dual_cone_tandem_quadrupole"),
                         ("paired_accelerator", "Assembly paired-accelerator science")):
        if relative.startswith(token):
            return owner
    if relative.startswith(("reference", "scalar_tracing", "native_tracing", "tracing.py")):
        return "shared fields/tracing domain"
    return "named workflow " + prefix + "; D3 confirms the scientific domain before migration"


def owners(path: str) -> tuple[str, str, str, str]:
    if path == "pyproject.toml":
        return "not_applicable_packaging", "Python build backend", "package and dependency identity", "pyproject.toml"
    component = component_id(path)
    if component:
        return component, "msplatform.execution for admitted native actions", component + " scientific inputs; ArtifactStore for runs", "components/" + component
    if path.startswith("src/msplatform/workflows/"):
        return workflow_owner(path), "msplatform.execution and ArtifactStore", "named scientific product; canonical results and Store references", "domain request and thin compute wiring (D3)"
    if path.startswith("src/msplatform/adapters/cadquery/"):
        return "Component and Assembly geometry contracts", "CadQuery technical adapter through existing execution", "STEP and explicit CAD projection records", "adapters/cadquery"
    if path.startswith("src/msplatform/adapters/solidworks/"):
        return "Component CAD semantics and delivered geometry contracts", "SolidWorks adapter through existing execution", "verified native CAD products, resource and source identities", "adapters/solidworks"
    if path.startswith("src/msplatform/adapters/comsol/"):
        return "Component and Assembly scientific inputs", "COMSOL LiveLink adapter through existing execution", "native source closure and explicit field or model products", "adapters/comsol"
    if path.startswith("src/msplatform/adapters/simion/"):
        return "Component and Assembly scientific inputs", "SIMION technical adapter through existing execution", "frozen native resources and explicit source identities", "adapters/simion"
    if path.startswith("src/msplatform/backends/"):
        technology = PurePosixPath(path).parts[3]
        return "consuming component/Assembly owns science", "msplatform.execution through the technology adapter", "adapter-local native wire; canonical results at the results boundary", "adapters/" + technology + " (D2)"
    if path.startswith("src/msplatform/"):
        parts = PurePosixPath(path).parts
        domain = parts[2] if len(parts) > 3 else "msplatform." + PurePosixPath(path).stem
        if domain in {"execution", "storage"}:
            data = "ArtifactStore" if domain == "storage" else "data owner requires per-file review"
            return "not_applicable_platform", "msplatform." + domain, data, domain
        if domain == "io":
            return ("not_applicable_platform", "execution ownership requires per-file review",
                    "data owner requires per-file review", domain)
        if domain in {"applications", "compute"}:
            return ("scientific owner requires per-file review", "msplatform." + domain + "; execution ownership requires review",
                    "data owner requires per-file review", domain)
        return domain, "execution ownership requires per-file review", domain + " explicit contracts", domain
    if path.startswith("tools/repository/"):
        return "not_applicable_repository_maintenance", "tools.repository and the shared host scheduler", "gate receipts and explicit repository records", "tools/repository"
    if path.startswith("tests/"):
        return "production caller owns science", "registered production caller", "caller-owned fixture only; not a scientific authority", "retain only while the production caller consumes it"
    return "author_declared_scientific_input", "caller-selected public entry", "explicit request/product references", "ordinary research/request input (D3)"


def relation(path: str) -> str:
    name = PurePosixPath(path).stem
    if any(token in name for token in ("controller", "workpoint", "operating_point", "adjustment", "candidate", "continuation")):
        return "scientific_control_or_conditional_research"
    if any(token in name for token in ("analysis", "comparison", "diagnostic", "spectrum", "census")):
        return "analysis_or_product_selection"
    if path.startswith(AUTHOR_ROOTS):
        return "author_input_selection"
    if path.startswith("src/msplatform/workflows/"):
        return "independent_capability_with_ordered_product_dependencies"
    return "not_a_scientific_workflow"


def verification(path: str, consumers: list[str]) -> dict[str, str]:
    if consumers:
        selected = "Changed consumer closure plus the owning behavior tests"
    else:
        selected = "owner resource/import validation; no direct Python/profile consumer discovered"
    return {"selected": selected, "status": "D0 selection only; no new PASS inferred",
            "final": "D6 ordinary-install and applicable native evidence; unsupported native remains unverified"}


def seed_override(path: str) -> dict[str, Any] | None:
    seeds: dict[str, dict[str, Any]] = {
        "src/msplatform/adapters/simion/tracing_execution.py": {
            "disposition": "deleted state_relaunch producer; retain continuous, batch, observation and checkpoint paths",
            "exception": "historical mother selection and snapshot provenance are read-only outside new-run admission",
            "verification": {"selected": "simion tracing execution/recovery tests and cross-component negative cases", "status": "D1 targeted evidence recorded in migration checkpoint", "final": "ordinary installed old-request rejection"},
        },
        "src/msplatform/components/orthogonal_accelerator/accelerator_time_focus.py": {
            "disposition": "uses the single repository authority for atomic mass; retains ideal theory",
            "exception": "frozen numerical fixtures remain unchanged and are not current constant authorities",
        },
        "src/msplatform/components/single_reflection_oa_tof/assembly_interface.py": {
            "target": "exact historical source-interface verification",
            "disposition": "composite provider retired; paired static-field request still authenticates frozen input",
            "relation": "historical_source_verification",
        },
        "src/msplatform/workflows/oa_candidate/run_candidate_workflow.py": {
            "target": "OA domain calculations, thin compute entry and existing execution/Store",
            "disposition": "aggregate remains active; design, native input rendering and detector analysis have shared calculations",
            "exception": "original two-zone saved-model, native flight and CAD synchronization are distinct evidence scopes",
            "relation": "scientific_control_or_conditional_research",
        },
        "src/msplatform/contracts/field_intervention.py": {
            "target": "research matrix outside core; component/Assembly regions; SIMION flags in the SIMION adapter",
            "disposition": "split research, scientific and vendor policy in D4", "relation": "author_input_selection_and_field_intervention_contract",
        },
        "src/msplatform/applications/native_tracing.py": {
            "disposition": "direct NativeTraceRequest submits through this application, with solver work in the SIMION adapter",
            "exception": "unsupported combinations still fail before native run creation",
        },
        "src/msplatform/inputs/native_trace_request.py": {
            "disposition": "freeze one validated native request; independently retain real author bytes when available",
            "exception": "direct resolved input needs no author path and cannot synthesize author provenance",
        },
        "src/msplatform/results/trajectory_product.py": {
            "disposition": "authenticate the declared trajectory tracer role independently from field and wire formats",
            "exception": "the sealed v1 backend field is decoded only by its original result version",
        },
        "src/msplatform/backends/comsol/static_field_binding.py": {
            "target": "sealed product readers, named assembly policy and technology-local field binding",
            "disposition": "MR policy and COMSOL source decoder moved; sealed lineage, response and Lua binding remain here",
            "exception": "historical solver tree and operator retirement must retain exact admitted source bytes",
        },
        "src/msplatform/adapters/comsol/static_field_source.py": {
            "disposition": "admit sealed saved and parameterized COMSOL inputs; delegate record and physical-family validation",
            "exception": "the owning reader supplies its per-load authenticated record function",
        },
        "src/msplatform/assembly/models/mr_static_field.py": {
            "scientific_owner": "Assembly MR/OA/IP field applicability using the actual MR P/S groups",
            "disposition": "current shared policy for ideal sheets, voltage scope and native binding problem; no asset reads",
            "relation": "scientific_coupling",
        },
        "src/msplatform/applications/paired_static_preparation.py": {
            "target": "shared preparation and existing paired field process owner",
            "disposition": "current saved-source and common BVP preparation; old COMSOL backend entry deleted",
            "exception": "reads sealed full or scoped layout snapshots; no new solver qualification from preparation",
        },
        "src/msplatform/inputs/oa_simion_detector.py": {
            "disposition": "explicit recorded detector census input; vendor parsing remains in its adapter",
            "relation": "analysis_or_product_selection",
        },
        "src/msplatform/compute/paired_static_field.py": {
            "disposition": "accept one common BVP and one explicit COMSOL source; submit the existing guarded owner",
            "exception": "past model and sample records require their own exact admission without fallback",
            "relation": "independent_capability_with_ordered_product_dependencies",
        },
        "src/msplatform/results/paired_source_mapping.py": {
            "disposition": "canonical typed detected-pair product consumed by the trajectory comparison; old default CSV deleted",
            "exception": "recorded coordinate and TOF references do not establish qualified frame or clock",
            "relation": "analysis_or_product_selection",
        },
        "src/msplatform/results/single_reflection_particle_table.py": {
            "disposition": "normalizes explicit observations and exports an identity-bearing selected view only when requested",
            "exception": "the selected export cannot establish full-cohort or qualified native-clock coverage",
            "relation": "analysis_or_product_selection",
        },
        "src/msplatform/workflows/oa_mr/prism_trial.py": {
            "disposition": "separate OA/MR scientific decisions from shared execution and analysis in D3/D4",
            "relation": "scientific_coupling_and_conditional_research",
        },
        **{f"research/{name}/requests.toml": {
            "entry": "ordinary_reference_batch_author_input",
            "consumers": ["src/msplatform/cli.py", "src/msplatform/compute/inputs.py"],
            "disposition": "uses shared resolved reference sampling and calculate_many; stores actual evidence by reference",
            "exception": "research path is excluded from scientific identity",
            "verification": {"selected": "reference batch admission, Store evidence, independent analytical trajectory",
                             "status": "direct source-environment execution recorded in migration checkpoint",
                             "final": "ordinary installed external entry"}
        } for name in ("reference_field_response", "reference_injection_velocity")},
        "src/msplatform/components/cad_geometry.py": {
            "target": "neutral component shape validation",
            "disposition": "retained neutral shape validation after CadQuery/OCP projection moved to adapters/cadquery",
        },
        "src/msplatform/analysis/mr_event_analysis.py": {
            "disposition": "consume public physical constants in D1; retain MR-specific event interpretation",
        },
        "src/msplatform/components/multi_reflection_tof/fixed_grid_mirror_stripe_handoff.py": {
            "disposition": "consume public physical constants in D1; retain MR-specific scientific handoff mathematics",
        },
    }
    seeds.update({
        "src/msplatform/backends/simion/operations.py": {
            "disposition": "remove state_relaunch from public trace planning in D1; preserve continuous and legal partitioned tracing",
            "exception": "historical records remain readable without starting a new relaunch",
        },
        "src/msplatform/components/single_reflection_tof/reflectron_theory.py": {
            "disposition": "independent downstream ideal reflectron theory using public AMU_KG",
        },
        "src/msplatform/assembly/models/oa_tof/accelerator_reflectron.py": {
            "disposition": "joint ideal timing model consuming independent OA and TOF science",
            "relation": "scientific_coupling",
        },
        "src/msplatform/workflows/oa_tof_design/validate_longitudinal_prediction.py": {
            "disposition": "replace legacy atomic-mass selection with AMU_KG in D1; retain prediction semantics",
        },
        "src/msplatform/workflows/mr_design/mirror_real_field_l1_screen.py": {
            "scientific_owner": "multi_reflection_tof", "disposition": "consume AMU_KG/ELEMENTARY_CHARGE_C in D1; retain MR screening policy",
        },
        "src/msplatform/components/multi_reflection_tof/mirror_exact_k.py": {
            "scientific_owner": "multi_reflection_tof", "disposition": "authoritative nested MR root and continuation algorithm",
        },
        "src/msplatform/workflows/ion_processor/analysis.py": {
            "scientific_owner": "ion_processor", "data_owner": "canonical particle results; CSV only at explicit native/export boundaries",
            "disposition": "replace current default CSV tracing authority with canonical results in D4; retain IP acceptance policy",
            "relation": "analysis_or_product_selection",
        },
        "src/msplatform/capabilities.py": {
            "disposition": "derive concrete Component/request views through actual validators in D1; align STEP preflight and downstream naming in D2",
        },
        "src/msplatform/adapters/cadquery/step.py": {
            "target": "adapters/cadquery STEP projection",
            "disposition": "shared STEP projection for capability preflight, export and cold reopen; old exporter implementation deleted",
        },
        "src/msplatform/analysis/mass_spectrum.py": {
            "scientific_owner": "analysis.spectra plus the consuming Component for its thresholds",
            "disposition": "separate spectrum mathematics, product selection, plotting and persistence in D4",
        },
        "src/msplatform/analysis/mr_observations.py": {
            "scientific_owner": "multi_reflection_tof owns IP/MR-specific observation policy; shared analysis owns generic statistics",
            "disposition": "split component geometry/recording interpretation from public analysis in D4",
        },
        "src/msplatform/workflows/mr_design/ip_prism_distance_study.py": {
            "scientific_owner": "multi_reflection_tof and Assembly IP–MR boundaries",
            "disposition": "delete current exported-state to local-source/native-Fly production arms in D1; retain recorded analysis and replay assembly",
            "exception": "historical contour versions and recorded products are read-only; replay never creates a new physical flight",
        },
        "src/msplatform/adapters/simion/resources/mr_transport.lua": {
            "disposition": "preserve original-birth OA–MR flight with current typed controls; no measured-source relaunch",
        },
        "src/msplatform/backends/simion/mr_field_audit.py": {
            "disposition": "delete the unconsumered measured-source sidecar producer in D1; retain read-only field audit queries",
        },
        "src/msplatform/backends/simion/mrtof_batch_flight.py": {
            "disposition": "delete measured-state merge helpers in D1; retain complete original-birth batch materialization/replay",
        },
    })
    for name in ("run_candidate.py", "prepare_candidate_run.py", "candidate_source_closure.py", "radial_compaction.py"):
        seeds["src/msplatform/workflows/oa_candidate/" + name] = {
            "scientific_owner": "orthogonal_accelerator and Assembly OA–TOF science as applicable",
            "target": "OA domain capability, thin compute and existing execution/Store",
            "disposition": "migrate the actual consumer with the OA aggregate and delete duplicate execution in D3",
            "relation": "scientific_control_or_conditional_research",
        }
    for name in ("candidate_comsol_stage.py", "candidate_simion_stage.py", "candidate_stage_execution.py"):
        candidate = "src/msplatform/workflows/oa_candidate/" + name
        seeds[candidate] = {
            "scientific_owner": "orthogonal_accelerator and Assembly OA–TOF science as applicable",
            "disposition": "replace stage-specific duplicate execution in the D3 OA vertical slice",
        }
    return seeds.get(path)


COST_BASELINE = {
    "evidence_kind": "historical_C_final_not_rerun_in_D0",
    "source": "docs/development/architecture-migration.md (C-r2 同 SHA 门禁、成本与未执行边界)",
    "scientific_code_sha": "34a316d376244c2530542d3e6ec3040929fc75cb",
    "environment": "documented local Windows host; Python 3.11; 8-way gate concurrency; warm/available existing assets as recorded",
    "runs": [
        {"scope": "Repository", "outer_wall_s": 4904.069, "summary_wall_s": 4901.024,
         "phase_pass": 51, "phase_not_applicable": 12, "test_parents": 7683, "successful_outcomes": 16426,
         "skips": 53, "selection": "complete catalog"},
        {"scope": "Changed -FullScope", "outer_wall_s": 6307.230, "summary_wall_s": 6304.166,
         "phase_pass": 44, "phase_not_applicable": 11, "test_parents": 7683, "successful_outcomes": 16426,
         "skips": 53, "selection": "explicit full-scope Changed"},
        {"scope": "direct wheel plus sdist-rebuilt wheel", "outer_wall_s": 638.474,
         "selection": "two separately installed ordinary distributions; repeated environment/build work retained in baseline"},
        {"scope": "native RF-recorded-birth to OA to TOF", "outer_wall_s": 2422.579,
         "selection": "N3 functional chain; not a statistical or collection-efficiency qualification"},
    ],
    "combined_full_gate_outer_wall_s": 11211.299,
    "deduplication_note": "Repository and FullScope ran the same recorded test population; their sum is duplicate-work baseline, not a measured speedup",
    "current_ci_at_d0_head": [
        {"run_id": 46668738857, "branch": "master", "head_sha": "d904f3a56fcc0191838a639eab54d9f9cfc80026", "conclusion": "failure"},
        {"run_id": 46659421242, "branch": "retired C task branch", "head_sha": "d904f3a56fcc0191838a639eab54d9f9cfc80026", "conclusion": "success"},
    ],
}


def build_inventory(root: Path = REPO_ROOT) -> dict[str, Any]:
    tracked = tracked_files(root)
    observation = source_observation(root, tracked)
    paths = selected_paths(root, tracked)
    imports = python_consumers(root, paths)
    profiles = profile_entrypoints(root, paths)
    references = referenced_consumers(root, paths)
    packages = package_memberships(root, paths)
    entries = []
    for path in paths:
        scientific, execution, data, target = owners(path)
        consumers = sorted(set(imports.get(path, []) + profiles.get(path, []) + references.get(path, [])))
        suffix = PurePosixPath(path).suffix
        entry = ("registered_profile_entrypoint" if path in profiles else
                 "installed_package_resource" if path in packages else
                 "public_module_or_repository_maintenance" if suffix == ".py" else
                 "scientific_contract_or_vendor_resource")
        item = {
            "path": path, "entry": entry,
            "responsibility": responsibility(root, path),
            "consumers": consumers, "scientific_owner": scientific, "execution_owner": execution,
            "data_owner": data, "target": target, "disposition": "retain at the stated owner unless a later stage lists an atomic migration",
            "exception": None, "verification": verification(path, consumers), "relation": relation(path),
            "review": {"method": "tracked-file enumeration, AST imports, execution profiles, package-data and responsibility rules",
                       "semantic_status": "inferred_owner_requires_review",
                       "consumer_status": "static_discovery_incomplete_requires_review",
                       "package_providers": packages.get(path, [])},
        }
        override = seed_override(path)
        if override:
            item.update(override)
            item["review"]["semantic_status"] = "historical_seed_requires_current_review"
        if set(item) != REQUIRED_FIELDS:
            raise AssertionError(f"inventory field drift: {path}")
        entries.append(item)
    final_tracked = tracked_files(root)
    if final_tracked != tracked or source_observation(root, final_tracked) != observation:
        raise ValueError("inventory source changed during collection")
    return {
        "schema_version": 1, "role": "current_architecture_ownership_inventory",
        "baseline_sha": "d904f3a56fcc0191838a639eab54d9f9cfc80026",
        "source_observation": observation,
        "verification_cost_baseline": COST_BASELINE,
        "scope": {"tracked_files_considered": len(tracked), "inventory_items": len(entries),
                  "python_modules": sum(path.endswith(".py") for path in paths),
                  "powershell_lua_matlab": sum(PurePosixPath(path).suffix in {".ps1", ".lua", ".m"} for path in paths),
                  "json_schema_profile_config": sum(path.endswith(".json") for path in paths),
                  "production_test_or_support": sum(path.startswith("tests/") for path in paths),
                  "author_toml": sum(path.endswith(".toml") and path.startswith(AUTHOR_ROOTS) for path in paths)},
        "items": entries,
    }


def serialized(document: dict[str, Any]) -> str:
    return json.dumps(document, ensure_ascii=False, indent=2) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--output", type=Path, help="explicit current snapshot path outside the repository")
    action.add_argument("--direct-test-consumers", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.direct_test_consumers:
        request = json.load(sys.stdin)
        print(json.dumps(direct_contract_tests(REPO_ROOT, request["sources"], request["roots"])))
        return
    output = args.output.resolve()
    if output.is_relative_to(REPO_ROOT.resolve()):
        parser.error("current inventory output must be outside the repository")
    expected = serialized(build_inventory())
    if args.check:
        if not output.is_file() or output.read_text(encoding="utf-8-sig") != expected:
            raise SystemExit(f"ARCHITECTURE_INVENTORY=FAIL stale_or_missing={output}")
        document = json.loads(expected)
        print(f"ARCHITECTURE_INVENTORY=PASS ITEMS={document['scope']['inventory_items']}")
        return
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("xb") as stream:
        stream.write(expected.encode("utf-8"))
    print(f"ARCHITECTURE_INVENTORY=BUILT ITEMS={len(json.loads(expected)['items'])} PATH={output}")


if __name__ == "__main__":
    main()
