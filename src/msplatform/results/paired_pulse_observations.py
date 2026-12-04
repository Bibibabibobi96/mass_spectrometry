"""Read recorded paired-pulse observation reports and frozen legacy CSV evidence."""
from contextlib import contextmanager
import csv
from pathlib import Path

from msplatform.io import paired_pulse_observation_table as _observation_table
from msplatform.io.manifest_records import guarded_input_records, validate_file_record
from msplatform.io.strict_json import load_json_object


def read_historical_csv(record):
    """Read an explicitly bound legacy observation table; never write a new run."""
    validate_file_record(record,"historical pulse CSV")
    with guarded_input_records([record]), Path(record["path"]).open(encoding="utf-8-sig",newline="") as stream:
        reader=csv.DictReader(stream)
        if tuple(reader.fieldnames or ())!=_observation_table.COLUMNS: raise ValueError("historical pulse CSV columns differ")
        return list(reader)

@contextmanager
def open_observation_report_batches(report_record, *, batch_size, expected_role=None):
    validate_file_record(report_record,"paired pulse collection report")
    with guarded_input_records([report_record]):
        report=load_json_object(Path(report_record['path']))
        role=report.get("role")
        if type(report.get("schema_version")) is not int or report["schema_version"] != 2:
            raise ValueError("current paired pulse observation report required")
        if expected_role is not None and role != expected_role:
            raise ValueError('paired pulse observation report role differs')
        if role=="paired_accelerator_pulse_simion_collection" and report.get("phase")=="baseline" and report.get("native_complete") is True:
            record=report["samples"]
        elif role=="paired_accelerator_pulse_saved_default_comparison" and report.get("passed") is True and report.get("differences")==[]:
            record=report["replay_samples"]
        else: raise ValueError("unsupported paired pulse observation report")
        with _observation_table.open_observation_batches(record,batch_size=batch_size) as data:
            yield data
