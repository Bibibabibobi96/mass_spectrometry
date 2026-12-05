# Assign paired accelerator verification to its Assembly owner

Base d8e0f883aaa05115d5161292e0132ef3b07a0af1 plus the verified single-Assembly-owner handoff `ce66ae79144daef72db3f46416859ddf7778b9db:handoff/d-d8e0-assembly-gate-single-owner.md`. **Do not merge the artifact branch.** Extract the Python source starting at the first triple-quoted docstring through EOF (including LF) to a temporary file; SHA-256 `3439cdba9576cd231b7d48a41664f58a627e79737ae5f5e56f2477bd9bcaa9bb`. Run CPython 3.11 from the clean isolated repository root only after the prerequisite; preimages/destination are validated, and it does not push, stage or run tests. Use git status, diff check and verify the rename(s) in your tree before integration. No fixture payload is transmitted; the exact already-tracked JSON/Lua files are moved byte-identically.

Five paths moved (3 Python tests, 1 frozen JSON fixture, 1 Lua test), no net file count increase and all 20 test methods remain. Tests now assert current private COMSOL wires, direct rejection of old source_csv and no saved model recomputation. Exact Linux CPython 3.11 tests: 18/20 then the standalone Lua 5.1.5 module 7/7 covering the two previously skipped; altogether 20/20 individual test cases observed green in targeted passes. PowerShell 7.5.4 full Repository PlanOnly, no execution: 77 Assembly and 95 OA legacy-owner modules, all unique and no overlap; two selection regressions pass. No vendor/Windows-native or full Repository execution. Keep previous split/catalog/witness changes; independent previous OA layout clearance is not a prerequisite.

"""Transfer paired tests to one existing owner, without shipping fixture bytes.

Run from repository root in an isolated tree with the Assembly single-owner
change already applied. Does not stage, launch any runner, or push.
"""
import hashlib
import json
from pathlib import Path
import re
import subprocess

ROOT = Path.cwd()
OLD = "tests/components/single_reflection_oa_tof_mass_analyzer/analysis"
OLD_DOT = OLD.replace("/", ".")
NEW = "tests/assembly/paired_accelerator"
NEW_DOT = NEW.replace("/", ".")
FIELD = "test_paired_accelerator_field_adapters.py"
PULSE = "test_paired_accelerator_pulse_adapter.py"
PREP = "test_paired_accelerator_static_field_prepare.py"
BVP = "test_support/paired_static_bvp_witness.json"
OLD_LUA = OLD.rsplit("/", 1)[0] + "/simion/test_paired_accelerator_pulse.lua"
NEW_LUA = NEW + "/test_support/test_paired_accelerator_pulse.lua"
RUNTIME = NEW + "/test_paired_accelerator_pulse_runtime.py"
CATALOG = "tools/repository/gate_catalog.json"
OA = "single_reflection_oa_tof_mass_analyzer_static"
ASM = "instrument_assembly"
PLAN = "(?:assembly/models/oa_tof/paired_static_field|compute/paired_static_field|applications/paired_static_(?:field|preparation))"
MOVED = {
    OLD + "/" + FIELD: (NEW + "/" + FIELD, "8d49a23f71f07865c0de6b2a52952e8c8078965d"),
    OLD + "/" + PULSE: (NEW + "/" + PULSE, "75e998b370121ad0ef5bf3261c35501c224f5b1e"),
    OLD + "/" + PREP: (NEW + "/" + PREP, "faa1182c6d5534582173bd61f6fb477cab482c6b"),
    OLD + "/" + BVP: (NEW + "/" + BVP, "c602f472863c353fa93eb31f59bc3e752c43fb6b"),
    OLD_LUA: (NEW_LUA, "1e1f187ea5d92363f408711bab618a4fdca56920"),
}
READ = {}
WRITE = {}


def replace_exact(source, old, new, count=1):
    if source.count(old) != count:
        raise ValueError(f"unexpected replacement multiplicity: {old!r}")
    return source.replace(old, new)


def edit(path, transform):
    before = READ.setdefault(path, (ROOT / path).read_bytes())
    original = WRITE.get(path, before).decode("utf-8")
    newline = "\r\n" if "\r\n" in original else "\n"
    if newline == "\r\n" and "\n" in original.replace("\r\n", ""):
        raise ValueError(f"mixed text newlines: {path}")
    changed = transform(original.replace("\r\n", "\n"))
    WRITE[path] = changed.replace("\n", newline).encode("utf-8")


def list_bounds(source, key):
    pattern = rf'"{key}"\s*:\s*\['
    match = re.search(pattern, source)
    if not match:
        raise ValueError(f"no list {key}")
    pairs = []
    pos = match.end()
    while True:
        pos = re.search(r"\S", source[pos:]).start() + pos
        if source[pos] == "]":
            return pairs, pos
        value, end = json.JSONDecoder().raw_decode(source, pos)
        pairs.append((pos, end, value))
        pos = re.search(r"\S", source[end:]).start() + end
        if source[pos] == "]":
            return pairs, pos
        if source[pos] != ",":
            raise ValueError(f"malformed list {key}")
        pos += 1


def remove(source, key, predicate, expected=1):
    items, _ = list_bounds(source, key)
    hits = [index for index, (_, _, item) in enumerate(items) if predicate(item)]
    if len(hits) != expected:
        raise ValueError(f"unexpected {key} match count: {len(hits)}")
    for index in reversed(hits):
        items, _ = list_bounds(source, key)
        start, end, _ = items[index]
        if index + 1 < len(items):
            source = source[:start] + source[items[index + 1][0]:]
        else:
            if index == 0:
                raise ValueError(f"refuse empty {key}")
            source = source[:items[index - 1][1]] + source[end:]
    return source


def append_before_first(source, key, values, indentation):
    items, _ = list_bounds(source, key)
    if not items:
        raise ValueError(f"unexpected empty {key}")
    start = items[0][0]
    formatted = [json.dumps(value, indent=2).replace("\n", "\n" + indentation) for value in values]
    inserted = (",\n" + indentation).join(formatted) + ",\n" + indentation
    return source[:start] + inserted + source[start:]


def route(source, stage, transform):
    key = f'    {{\n      "stage": "{stage}",'
    if source.count(key) != 1:
        raise ValueError(f"unexpected route appearance: {stage}")
    start = source.index(key)
    _, end = json.JSONDecoder().raw_decode(source, start + 4)
    part = source[start:end]
    return source[:start] + transform(part) + source[end:]


def dependency_selection(source, test):
    marker = '      "test_selection": {'
    begin = source.index(marker)
    return source[:begin] + test(source[begin:])


def item_by_reasons(source, reasons):
    items, _ = list_bounds(source, "dependencies")
    selected = [(start, end, item) for start, end, item in items
                if any(match["reason"] in reasons for match in item["matches"])]
    if len(selected) != 1:
        raise ValueError(f"unexpected dependency targets: {reasons}")
    return selected[0]


def without_module(source, reasons, module):
    return dependency_selection(source, lambda part: _remove_module(part, reasons, module))


def _remove_module(source, reasons, module):
    start, end, _ = item_by_reasons(source, reasons)
    return source[:start] + remove(source[start:end], "modules", lambda x: x == module) + source[end:]


def catalog_change(before):
    source = before
    parsed = {row["stage"]: row for row in json.loads(before)["routes"]}
    if "assembly_contracts" in parsed or not any(
        item.get("module_roots") == ["tests/assembly/"]
        for item in parsed[ASM]["test_selection"]["dependencies"]
    ):
        raise ValueError("the verified Assembly single-owner handoff is a prerequisite")
    oa = parsed[OA]
    fact_reason = "paired_static_sample_facts_changed"
    mesh_reason = "installed_comsol_mesh_consumer_changed"
    prep_reason = "oa_static_source_provider_preparation_changed"
    prep_pattern = rf"^src/msplatform/{PLAN}\.py$"
    fact = [row for row in oa["matches"] if row["reason"] == fact_reason]
    mesh = [row for row in oa["matches"] if row["reason"] == mesh_reason]
    if len(fact) != 1 or len(mesh) != 2 or not all(row in parsed[ASM]["matches"] for row in mesh):
        raise ValueError("unexpected existing paired triggers")
    prep = {"regex": prep_pattern, "reason": "paired_static_calculation_changed"}
    fixture = {"exact": NEW + "/" + BVP, "reason": "paired_static_frozen_witness_changed"}
    lua = {"exact": NEW_LUA, "reason": "paired_pulse_native_probe_changed"}
    ms = [
        {"matches": mesh + fact, "modules": [NEW + "/" + FIELD], "dependency_profile": "locked"},
        {"matches": [prep, fixture], "modules": [NEW + "/" + PREP], "dependency_profile": "locked"},
        {"matches": [lua], "modules": [RUNTIME], "dependency_profile": "locked"},
    ]
    reasons = {fact_reason, prep_reason}
    source = route(source, "machine_contracts", lambda part: without_module(
        part, {prep["reason"]}, OLD + "/" + PREP
    ))
    def change_oa(part):
        part = without_module(part, {mesh_reason}, OLD + "/" + FIELD)
        part = remove(part, "matches", lambda item: item["reason"] in reasons, expected=3)
        return dependency_selection(part, lambda sel: remove(
            sel, "dependencies", lambda item: any(row["reason"] in reasons for row in item["matches"]),
            expected=2
        ))
    source = route(source, OA, change_oa)
    def change_assembly(part):
        part = append_before_first(part, "matches", fact + [prep, fixture, lua], "        ")
        return dependency_selection(part, lambda sel: append_before_first(sel, "dependencies", ms, "          "))
    source = route(source, ASM, change_assembly)
    timing = [name.removesuffix(".py") for name in (FIELD, PULSE, PREP)]
    weights = oa["repository_gate_partition"]["measured_seconds"]
    old_lines = "".join(f'          "{name}": {weights[name]},\n' for name in timing)
    source = route(source, OA, lambda part: replace_exact(part, old_lines, ""))
    def assembly_time(part):
        match = '        "measured_seconds": {\n'
        return replace_exact(part, match, match + old_lines)
    source = route(source, ASM, assembly_time)
    after = {row["stage"]: row for row in json.loads(source)["routes"]}
    if before.count('"stage":') != source.count('"stage":') or set(parsed) != set(after):
        raise ValueError("gate stages changed unexpectedly")
    if any(row != after[name] for name, row in parsed.items() if name not in {OA, ASM, "machine_contracts"}):
        raise ValueError("unrelated gate route changed")
    for module in (FIELD, PULSE, PREP):
        if OLD + "/" + module in source:
            raise ValueError("retired paired module still selected")
    return source


def main():
    if not (ROOT / "pyproject.toml").is_file() or not (ROOT / NEW / "__init__.py").is_file():
        raise ValueError("run in the repository root")
    for before, (after, expected) in MOVED.items():
        raw = READ.setdefault(before, (ROOT / before).read_bytes())
        if hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest() != expected:
            # Git-text checkouts may use CRLF, but the canonical tracked bytes must be exact.
            tracked = subprocess.check_output(["git", "hash-object", "--path", before, before], text=True).strip()
            if tracked != expected:
                raise ValueError(f"unverified preimage: {before}")
        if (ROOT / after).exists():
            raise ValueError(f"unexpected destination: {after}")
    before = OLD + "/" + FIELD
    def field_test(src):
        # The retired component PROJECT constant had no consumers.
        src = replace_exact(src, 'PROJECT = Path(__file__).resolve().parents[4] / "src/msplatform/components/single_reflection_oa_tof"\n', "")
        src = replace_exact(replace_exact(src, OLD_DOT, NEW_DOT), ".parents[4]", ".parents[3]")
        src = replace_exact(src, "export_field_samples(model,plan,planPath,points,outputDir,SavedModelPath)",
                            "export_field_samples(model,plan,planPath,points,outputDir,SavedModelPath,SamplesWirePath)",
                            count=2)
        anchor = "        self.assertEqual(text.count('mphinterp(model,'),1)"
        return replace_exact(src, anchor,
            "        self.assertIn('export_field_samples(model,plan,planPath,points,outputDir,modelPath,SamplesWirePath)',prepared)\n"
            + anchor)
    edit(before, field_test)
    def pulse_test(src):
        src = replace_exact(src, 'oatof_read_cartesian_release(plan.source_csv.path,plan.mass_amu,plan.particle_count)',
                            'oatof_read_cartesian_release(sourceWirePath,plan.mass_amu,plan.particle_count)')
        anchor = '        self.assertNotIn("[u]", self.text)'
        return replace_exact(src, anchor,
            "        self.assertIn(\"isfield(plan,'source_table') && ~isfield(plan,'source_csv')\", self.text)\n"
            "        self.assertNotIn('plan.source_csv', self.text)\n" + anchor)
    edit(OLD + "/" + PULSE, pulse_test)
    for path in ("tests/contracts/test_paired_static_physical.py",
                 "tests/contracts/test_paired_static_public_store.py",
                 "tests/contracts/test_paired_static_workflow.py"):
        edit(path, lambda src: replace_exact(src, OLD_DOT + " import test_paired_accelerator_static_field_prepare",
                                             NEW_DOT + " import test_paired_accelerator_static_field_prepare"))
    edit("tests/contracts/test_installed_scientific_core.py", lambda src: replace_exact(
        src, OLD_DOT + ".test_paired_accelerator_static_field_prepare",
        NEW_DOT + ".test_paired_accelerator_static_field_prepare"))
    edit(RUNTIME, lambda src: replace_exact(src, OLD_LUA, NEW_LUA))
    edit(CATALOG, catalog_change)
    edit("tests/contracts/test_verify_changed.py", lambda src: replace_exact(
        src,
        "                        '" + OLD + "/test_two_zone_comsol_calculation.py',\n"
        "                        '" + OLD + "/" + FIELD + "'])\n"
        "                    integration_modules = [contract_test_path(value) for row in integration for value in row['command'].get('parameters', {}).get('SelectedTestModules', [])]\n"
        "                    self.assertEqual(integration_modules, ['tests/execution/test_dependencies.py'])",
        "                        '" + OLD + "/test_two_zone_comsol_calculation.py'])\n"
        "                    integration_modules = [contract_test_path(value) for row in integration for value in row['command'].get('parameters', {}).get('SelectedTestModules', [])]\n"
        "                    self.assertCountEqual(integration_modules, ['tests/execution/test_dependencies.py',\n"
        "                        '" + NEW + "/" + FIELD + "'])"))
    edit("tests/contracts/test_changed_test_selection.py", lambda src: selection_tests(src))
    for old, (new, _) in MOVED.items():
        destination = ROOT / new
        destination.parent.mkdir(exist_ok=True, parents=True)
        if old in WRITE:
            (ROOT / old).write_bytes(WRITE.pop(old))
        (ROOT / old).rename(destination)
    for path, data in WRITE.items():
        (ROOT / path).write_bytes(data)


def selection_tests(src):
    src = replace_exact(src, "'test_two_zone_comsol_calculation', 'test_paired_accelerator_field_adapters'},",
                        "'test_two_zone_comsol_calculation'},")
    src = replace_exact(src,
        "                        '" + OLD + "/test_two_zone_comsol_calculation.py',\n"
        "                        '" + OLD + "/" + FIELD + "'])\n"
        "                    self.assertEqual(owners['instrument_assembly']['modules'],\n"
        "                                     ['tests/execution/test_dependencies.py'])",
        "                        '" + OLD + "/test_two_zone_comsol_calculation.py'])\n"
        "                    self.assertCountEqual(owners['instrument_assembly']['modules'],\n"
        "                                          ['tests/execution/test_dependencies.py',\n"
        "                                           '" + NEW + "/" + FIELD + "'])")
    method = (
        "    def test_paired_owner_selects_current_adapters_and_frozen_inputs(self) -> None:\n"
        "        expected = {\n"
        "            'src/msplatform/adapters/simion/paired_static_sample_facts.py': '" + NEW + "/" + FIELD + "',\n"
        "            'src/msplatform/adapters/simion/resources/export_paired_accelerator_field.lua': '" + NEW + "/" + FIELD + "',\n"
        "            'src/msplatform/applications/paired_static_preparation.py': '" + NEW + "/" + PREP + "',\n"
        "            'src/msplatform/compute/paired_static_field.py': '" + NEW + "/" + PREP + "',\n"
        "            '" + NEW + "/" + BVP + "': '" + NEW + "/" + PREP + "',\n"
        "            '" + NEW_LUA + "': '" + RUNTIME + "',\n"
        "        }\n"
        "        cases = [dict(stage='instrument_assembly', paths=[path]) for path in expected]\n"
        "        for path, row in zip(expected, self.selections(REPO_ROOT, cases, owner_filter=True), strict=True):\n"
        "            with self.subTest(path=path):\n"
        "                self.assertIn(expected[path], row['Modules'])\n"
        "                self.assertLess(len(row['Modules']), 5)\n\n"
    )
    anchor = "    def test_oa_dependencies_select_current_consumers_in_real_plans(self) -> None:\n"
    return replace_exact(src, anchor, method + anchor)


if __name__ == "__main__":
    main()
