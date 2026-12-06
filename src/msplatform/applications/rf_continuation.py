"""Compose RF whole-unit continuation through the existing common replay planner.

This is a phase helper for current RF applications, not a second Run/Store owner.
Published ancestry and RF evidence projection belong to results.rf_continuation.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import tempfile

from msplatform.contracts.machine_contracts import validate_schema
from msplatform.execution.recovery import WholeUnitReplayUnit, build_whole_unit_replay_plan, SCHEMA_PATH
from msplatform.io.manifest_records import file_record, verify_record
from msplatform.results.rf_continuation import read, read_rf_ancestry, read_rf_continuation_source
from msplatform.results.rf_prepared_field_lineage import attest_prelaunch_reused_pa_family


def prepare_rf_continuation(run: Path, predecessor: Path, cases: list[str], retention: str,
        mechanical: bool, input_names: list[str]|None=None, output_layout: str='finite') -> dict:
    """Write one current plan only after all original evidence checks succeed."""
    run,predecessor=run.resolve(),predecessor.resolve(strict=True)
    source=read_rf_continuation_source(run,predecessor,cases,retention,mechanical,input_names,output_layout)
    chain,partition,inherited=source.ancestry,source.batch_plan,source.inherited_units
    requirements={row.key:set(row.required_names) for row in source.units}
    units=[WholeUnitReplayUnit(row.key,row.terminal_outputs,row.is_complete) for row in source.units]
    with tempfile.TemporaryDirectory(prefix="rf_continuation_") as temp:
        replay = build_whole_unit_replay_plan(predecessor_run_dir=predecessor,
            output_dir=Path(temp)/'direct',units=units)
        for unit in replay["units"]:
            prior = inherited.get(unit["key"])
            if unit["action"] != "replay" or prior is None:
                continue
            paths = tuple(Path(item["path"]) for item in prior["terminal_outputs"])
            names = {path.name for path in paths}
            if not requirements[unit['key']]<=names:
                continue
            owners = {root for root in chain if all(path.is_relative_to(root) for path in paths)}
            if len(owners) != 1:
                raise ValueError("RF inherited batch origin is outside protected ancestry")
            checked = build_whole_unit_replay_plan(predecessor_run_dir=owners.pop(), output_dir=Path(temp),
                                                  units=[WholeUnitReplayUnit(unit["key"], paths, True)])
            if checked["reusable_unit_count"] != 1 or checked["units"][0]["terminal_outputs"] != prior["terminal_outputs"]:
                raise ValueError("RF inherited batch differs")
            unit.update(checked["units"][0])
    replay["reusable_unit_count"] = sum(item["action"] == "reuse" for item in replay["units"])
    replay["replay_unit_count"] = sum(item["action"] == "replay" for item in replay["units"])
    # Current writes retain the sole common schema2 format; archived v1 inputs
    # were only decoded by the result reader and are never modified.
    validate_schema(replay,SCHEMA_PATH)
    result = {"batch_plan": partition, "replay": replay}
    if output_layout == "prepared" and replay["reusable_unit_count"]:
        config = read(run / "run_config.json")
        [case] = cases
        proof = attest_prelaunch_reused_pa_family(file_record(predecessor / "run_manifest.json"), partition=partition,
            replay=replay, project=config["project"], mode=config["mode"], case=case)
        result["prepared_reused_pa_inventory"] = proof["inventory"]
    (run/'inputs').mkdir(parents=True,exist_ok=True)
    (run / "inputs/simion_whole_unit_replay_plan.json").write_text(json.dumps(replay, indent=2) + "\n", encoding="utf-8")
    return result


def main(argv=None) -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest='operation',required=True)
    ancestry=commands.add_parser('ancestry')
    prepare=commands.add_parser('prepare')
    for command in (ancestry,prepare):
        command.add_argument('--predecessor',required=True,type=Path)
        command.add_argument('--project',required=True)
        command.add_argument('--mode',required=True)
    prepare.add_argument('--run-dir',type=Path,required=True)
    prepare.add_argument('--case',action='append',required=True)
    prepare.add_argument('--retention',required=True)
    prepare.add_argument('--mechanical',action='store_true')
    prepare.add_argument('--input',action='append',dest='input_names')
    prepare.add_argument('--output-layout',choices=('finite','prepared'),required=True)
    args=parser.parse_args(argv)
    if args.operation=='ancestry':
        result=[str(item) for item in read_rf_ancestry(args.predecessor,args.project,args.mode,record_verifier=verify_record)]
    else:
        current=read(args.run_dir/'run_config.json')
        if current.get('project')!=args.project or current.get('mode')!=args.mode:
            raise ValueError('RF current requested project/mode identity differs')
        result=prepare_rf_continuation(args.run_dir,args.predecessor,args.case,args.retention,args.mechanical,
            args.input_names,args.output_layout)
    print(json.dumps(result,allow_nan=False))
    return 0


if __name__=='__main__':
    raise SystemExit(main())
