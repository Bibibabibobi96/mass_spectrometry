"""Canonical native flight events and terminal census, without peak statistics.

Shared by full-instrument collection and legacy statistical analysis. Reading
preserves logged particle identities; finalization converts detector elapsed
clock once using observed births and validates the terminal partition.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
import math
import re

import numpy as np
from msplatform.adapters.simion.tracing_program import validate_propagation_stop

from msplatform.contracts.particle_physics import kinetic_energy_ev
from msplatform.adapters.simion.native_completion import parse_fly_completed_line
from msplatform.adapters.simion.tracing_observations import (
    read_plane_observations as _read_plane_observations,
    read_cut_stop_events as _read_cut_stop_events,
)


def _versioned_event_payload(line: str, *, current: str, historical: str) -> str | None:
    """Select exactly one current or historical event marker from a log line."""
    matches = [marker for marker in (current, historical) if marker in line]
    if not matches:
        return None
    if len(matches) != 1:
        raise ValueError("event contains ambiguous current and historical markers")
    return line.split(matches[0], 1)[1]


STATE_PATTERN = re.compile(
    r"TRACE: (?P<event>source_release|single_flight_handoff|accelerator_sidewall_inner_forward|accelerator_axis_forward|pre_pulse_state|accelerator_grid1_forward|accelerator_intermediate2_forward|local_accelerator_exit|accelerator_focus_forward|reflectron_entrance_forward|reflectron_midgrid_forward|reflectron_turning_point|reflectron_exit_return) "
    r"ion=(?P<ion>\d+)(?: particle_id=(?P<particle_id>\d+))? instrument_time_us=(?P<t>[-+0-9.eE]+) "
    r"(?:tof_since_pulse_us=(?P<tof_since_pulse>[-+0-9.eE]+) )?"
    r"x_mm=(?P<x>[-+0-9.eE]+) y_mm=(?P<y>[-+0-9.eE]+) z_mm=(?P<z>[-+0-9.eE]+) "
    r"vx_mm_per_us=(?P<vx>[-+0-9.eE]+) vy_mm_per_us=(?P<vy>[-+0-9.eE]+) "
    r"vz_mm_per_us=(?P<vz>[-+0-9.eE]+)(?: kinetic_energy_eV=(?P<energy>[-+0-9.eE]+) survival_status=(?P<survival>\w+))?"
    r"(?: step_start_instrument_time_us=(?P<step_start_t>[-+0-9.eE]+) step_end_instrument_time_us=(?P<step_end_t>[-+0-9.eE]+)"
    r" step_start_x_mm=(?P<step_start_x>[-+0-9.eE]+) step_end_x_mm=(?P<step_end_x>[-+0-9.eE]+))?"
)
DETECTOR_PATTERN = re.compile(
    r"TRACE: detector_crossing ion=(?P<ion>\d+) t=(?P<t>[-+0-9.eE]+) "
    r"x=(?P<x>[-+0-9.eE]+) y=(?P<y>[-+0-9.eE]+) z=(?P<z>[-+0-9.eE]+)"
)
NON_DETECTOR_SPLAT_PATTERN = re.compile(
    r"TRACE: non_detector_splat ion=(?P<ion>\d+) instance=(?P<instance>\d+) "
    r"t=(?P<t>[-+0-9.eE]+) x=(?P<x>[-+0-9.eE]+) "
    r"y=(?P<y>[-+0-9.eE]+) z=(?P<z>[-+0-9.eE]+) "
    r"zmax=(?P<zmax>[-+0-9.eE]+)"
)
TIMEOUT_SPLAT_PATTERN = re.compile(
    r"TRACE: timeout_splat ion=(?P<ion>\d+) instance=(?P<instance>\d+) "
    r"instrument_time_us=(?P<t>[-+0-9.eE]+) x_mm=(?P<x>[-+0-9.eE]+) "
    r"y_mm=(?P<y>[-+0-9.eE]+) z_mm=(?P<z>[-+0-9.eE]+) "
    r"zmax_mm=(?P<zmax>[-+0-9.eE]+)"
)

PULSE_PATTERN = re.compile(
    r"TRACE: handoff_pulse_on(?: ion=(?P<ion>\d+))? "
    r"instrument_time_us=(?P<t>[-+0-9.eE]+)"
)
PULSE_STATE_PATTERN = re.compile(
    r"TRACE: handoff_pulse_on ion=(?P<ion>\d+) "
    r"instrument_time_us=(?P<t>[-+0-9.eE]+) "
    r"x_mm=(?P<x>[-+0-9.eE]+) y_mm=(?P<y>[-+0-9.eE]+) "
    r"z_mm=(?P<z>[-+0-9.eE]+) vx_mm_per_us=(?P<vx>[-+0-9.eE]+) "
    r"vy_mm_per_us=(?P<vy>[-+0-9.eE]+) vz_mm_per_us=(?P<vz>[-+0-9.eE]+)"
)


_STATE = ('instrument_time_us', 'x_mm', 'y_mm', 'z_mm',
          'vx_mm_per_us', 'vy_mm_per_us', 'vz_mm_per_us')


def read_native_evidence(log: Path, source: dict, flight: dict) -> tuple[dict, dict, list[dict], list[dict]]:
    """Require actual births and raw native stops, retaining original line locations."""
    raw_terminals, locations = {}, {}
    ordered_ids = list(source)
    def global_id(native_ion: int) -> int:
        if not 1 <= native_ion <= len(ordered_ids):
            raise ValueError('native ion index is outside the frozen source cohort')
        return ordered_ids[native_ion - 1]
    completed = False
    births = set()
    pulse_states = {}
    shared_states, seen_shared = [], set()
    pulse = flight['pulse']
    candidate_times = flight.get('observation_times_us', [])
    with log.open(encoding='utf-8-sig') as stream:
        for number, line in enumerate(stream, 1):
            if 'TRACE: native_shared_time ' in line:
                pairs = re.findall(r'(\w+)=([^\s]+)', line.split('TRACE: native_shared_time ', 1)[1])
                fields = dict(pairs)
                if (len(fields) != len(pairs) or set(fields) !=
                        {'ion', 'particle_id', 'instance', *_STATE, 'candidate_time_us', 'kinetic_energy_eV'}):
                    raise ValueError(f'{log}:{number}: malformed actual shared-time state')
                pid = global_id(int(fields.pop('ion')))
                if int(fields['particle_id']) != pid:
                    raise ValueError(f'{log}:{number}: shared-time ID differs from frozen source')
                row = {key: float(value) for key, value in fields.items()}
                target = row['candidate_time_us']
                if (not all(math.isfinite(value) for value in row.values()) or target not in candidate_times
                        or not _close(row['instrument_time_us'], target) or (pid, target) in seen_shared):
                    raise ValueError(f'{log}:{number}: invalid or duplicate actual shared-time observation')
                row.update(particle_id=pid, instance=int(fields['instance']), event='native_shared_time', raw_line_number=number)
                shared_states.append(row)
                seen_shared.add((pid, target))
            if parse_fly_completed_line(line) is not None:
                completed = True
            match = STATE_PATTERN.search(line)
            if 'TRACE: source_release ' in line and match is None:
                raise ValueError(f'{log}:{number}: malformed actual native birth')
            if match:
                pid, event = global_id(int(match['ion'])), match['event']
                if match['particle_id'] is not None and int(match['particle_id']) != pid:
                    raise ValueError(f'{log}:{number}: native ID differs from frozen source')
                canonical = 'multipole_handoff' if event == 'single_flight_handoff' else event
                locations[pid, canonical] = number
                if event == 'source_release':
                    if pid in births:
                        raise ValueError(f'{log}:{number}: particle {pid} duplicate birth')
                    births.add(pid)
                if pulse['mode'] == 'held_off' and event == 'pre_pulse_state':
                    raise ValueError('held-OFF log contains a fictitious pre-pulse observation')
            if PULSE_PATTERN.search(line):
                if pulse['mode'] == 'held_off':
                    raise ValueError('held-OFF log contains a pulse event')
                pulse_match = PULSE_STATE_PATTERN.search(line)
                if pulse_match is None:
                    raise ValueError(f'{log}:{number}: malformed native pulse state')
                pid = global_id(int(pulse_match['ion']))
                if pid in pulse_states:
                    raise ValueError(f'{log}:{number}: duplicate or unknown native pulse particle')
                pulse_states[pid] = dict(particle_id=pid, event='handoff_pulse_on',
                    **{name: float(pulse_match[group]) for name, group in zip(_STATE, ('t', 'x', 'y', 'z', 'vx', 'vy', 'vz'), strict=True)})
                locations[pid, 'handoff_pulse_on'] = number
            if 'TRACE: handoff_terminal_raw ' not in line:
                continue
            pairs = re.findall(r'(\w+)=([^\s]+)', line.split('TRACE: handoff_terminal_raw ', 1)[1])
            fields = dict(pairs)
            if len(fields) != len(pairs) or set(fields) != {'ion', 'instance', *_STATE}:
                raise ValueError(f'{log}:{number}: raw terminal fields differ')
            pid = global_id(int(fields.pop('ion')))
            if pid in raw_terminals:
                raise ValueError(f'{log}:{number}: particle {pid} lacks a unique raw native terminal')
            terminal = {key: float(value) for key, value in fields.items()}
            if not all(math.isfinite(value) for value in terminal.values()):
                raise ValueError(f'{log}:{number}: nonfinite native terminal')
            raw_terminals[pid] = dict(particle_id=pid, **terminal, raw_line_number=number)
    if not completed:
        raise ValueError('native Fly completion sentinel is missing')
    if births != set(source) or set(raw_terminals) != set(source):
        raise ValueError('frozen source cohort requires one actual native birth and raw terminal for every ID')
    return raw_terminals, locations, list(pulse_states.values()), shared_states


def read_native_events(
    log_paths: Sequence[Path], mass_amu: float | Mapping[int, float], ordered_particle_ids: Sequence[int],
    batch_particle_counts: Sequence[int] | None = None, *, detector_instance: int = 4,
) -> dict:
    """Read native TRACE rows, terminal records and observed pulse times."""
    if type(detector_instance) is not int or detector_instance < 1:
        raise ValueError('detector instance must be an explicitly bound positive native instance')
    launched = len(ordered_particle_ids)
    if isinstance(mass_amu, Mapping):
        if set(mass_amu) != set(ordered_particle_ids):
            raise ValueError("mass mapping must cover exactly the frozen cohort")
        masses = dict(mass_amu)
    else:
        masses = {pid: mass_amu for pid in ordered_particle_ids}
    if any(type(value) not in (int, float) or not math.isfinite(value) or value <= 0 for value in masses.values()):
        raise ValueError("each original particle requires a positive finite mass")
    if batch_particle_counts is None:
        batch_particle_counts = [launched]
    if (
        len(log_paths) != len(batch_particle_counts)
        or any(count < 1 for count in batch_particle_counts)
        or sum(batch_particle_counts) != launched
    ):
        raise ValueError("single-flight batch log/count identity differs")
    rows: list[dict[str, object]] = []
    seen: set[tuple[int, str]] = set()
    terminal_outcomes: dict[int, dict[str, object]] = {}
    preaction_contacts: dict[int, dict[str, object]] = {}
    age_stop_conflicts: dict[int, dict[str, object]] = {}
    pulse_times: list[float] = []
    offset = 0
    lines: list[tuple[str, int, int]] = []
    for path, count in zip(log_paths, batch_particle_counts, strict=True):
        lines.extend(
            (line, offset, count)
            for line in path.read_text(
                encoding="utf-8-sig", errors="replace"
            ).splitlines()
        )
        offset += count
    for line, particle_offset, batch_count in lines:
        match = STATE_PATTERN.search(line)
        if match:
            event = {
                "source_release": "source_release",
                "single_flight_handoff": "multipole_handoff",
                "accelerator_sidewall_inner_forward": "accelerator_sidewall_inner_forward",
                "accelerator_axis_forward": "accelerator_axis_forward",
                "pre_pulse_state": "pre_pulse_state",
                "local_accelerator_exit": "local_accelerator_exit",
                "accelerator_grid1_forward": "accelerator_grid1_forward",
                "accelerator_intermediate2_forward": "accelerator_intermediate2_forward",
                "accelerator_focus_forward": "accelerator_focus_forward",
                "reflectron_entrance_forward": "reflectron_entrance_forward",
                "reflectron_midgrid_forward": "reflectron_midgrid_forward",
                "reflectron_turning_point": "reflectron_turning_point",
                "reflectron_exit_return": "reflectron_exit_return",
            }[match["event"]]
            local_id = int(match["ion"])
            if not 1 <= local_id <= batch_count:
                raise ValueError("logged particle identity is outside its batch")
            source_row = local_id + particle_offset
            global_id = ordered_particle_ids[source_row - 1]
            if match["particle_id"] is not None and int(match["particle_id"]) != global_id:
                raise ValueError("logged global particle identity differs from batch offset")
            key = (global_id, event)
            if key in seen:
                raise ValueError(f"duplicate checkpoint: particle={key[0]} event={event}")
            seen.add(key)
            vx = float(match["vx"])
            vy = float(match["vy"])
            vz = float(match["vz"])
            recomputed_energy = kinetic_energy_ev(
                masses[global_id], 1000.0 * vx, 1000.0 * vy, 1000.0 * vz
            )
            logged_energy = (
                float(match["energy"]) if match["energy"] is not None else None
            )
            if logged_energy is not None and not np.isclose(
                logged_energy,
                recomputed_energy,
                rtol=5e-9,
                atol=5e-10,
            ):
                raise ValueError(
                    f"logged kinetic energy differs from velocity: particle={key[0]} "
                    f"event={event}"
                )
            rows.append({
                "particle_id": key[0], "event": event, "instrument_time_us": float(match["t"]),
                "x_mm": float(match["x"]), "y_mm": float(match["y"]), "z_mm": float(match["z"]),
                "vx_mm_per_us": vx, "vy_mm_per_us": vy, "vz_mm_per_us": vz,
                "kinetic_energy_eV": recomputed_energy,
                "pulse_eligibility": "",
                "pulse_effective_elapsed_us": (
                    float(match["tof_since_pulse"])
                    if match["tof_since_pulse"] is not None else ""
                ),
                "survival_status": match["survival"] or "alive",
            })
            if match["step_start_t"] is not None:
                rows[-1].update({name: float(match[group]) for name, group in (
                    ("step_start_instrument_time_us", "step_start_t"),
                    ("step_end_instrument_time_us", "step_end_t"),
                    ("step_start_x_mm", "step_start_x"), ("step_end_x_mm", "step_end_x"),
                )})
            continue
        match = DETECTOR_PATTERN.search(line)
        if match:
            local_id = int(match["ion"])
            if not 1 <= local_id <= batch_count:
                raise ValueError("logged particle identity is outside its batch")
            source_row = local_id + particle_offset
            key = (ordered_particle_ids[source_row - 1], "detector_crossing")
            if key in seen:
                raise ValueError(f"duplicate detector crossing: particle={key[0]}")
            if key[0] in terminal_outcomes:
                raise ValueError(f"duplicate terminal outcome: particle={key[0]}")
            seen.add(key)
            terminal_outcomes[key[0]] = {
                "particle_id": key[0],
                "category": "detector_crossing",
                "terminal_event": "detector_crossing",
                "instance_id": detector_instance,
                "terminal_instrument_time_us": None,
                "x_mm": float(match["x"]),
                "y_mm": float(match["y"]),
                "z_mm": float(match["z"]),
                "zmax_mm": None,
            }
            rows.append({
                "particle_id": key[0], "event": key[1],
                "solver_local_elapsed_us": float(match["t"]),
                "instrument_time_us": "",
                "x_mm": float(match["x"]), "y_mm": float(match["y"]), "z_mm": float(match["z"]),
                "vx_mm_per_us": "", "vy_mm_per_us": "", "vz_mm_per_us": "",
                "kinetic_energy_eV": "",
                "pulse_eligibility": "",
                "pulse_effective_elapsed_us": "",
                "survival_status": "detected",
            })
            continue
        payload = _versioned_event_payload(line, current='TRACING_AGE_STOP_CONFLICT_V1:',
                                           historical='SFI_AGE_STOP_CONFLICT_V1:')
        if payload is not None:
            pairs=re.findall(r"(\w+)=([^\s]+)",payload);fields=dict(pairs)
            numeric={'callback_instrument_time_us','deadline_instrument_time_us'}|{a+'_mm' for a in 'xyz'}|{'v'+a+'_mm_per_us' for a in 'xyz'}
            if len(pairs)!=len(fields) or set(fields)!=numeric|{'ion','particle_id','preaction_splat','callback_instance'}:
                raise ValueError('age stop conflict fields differ')
            native=int(fields['ion']);pid=int(fields['particle_id']);slot=int(fields['callback_instance'])
            if (not 1<=native<=batch_count or ordered_particle_ids[particle_offset+native-1]!=pid or str(pid)!=fields['particle_id'] or
                    fields['preaction_splat']!='0' or slot<0 or str(slot)!=fields['callback_instance'] or pid in age_stop_conflicts):
                raise ValueError('age stop conflict identity differs')
            values={key:float(fields[key]) for key in numeric}
            if not all(math.isfinite(v) for v in values.values()) or values['callback_instrument_time_us']<values['deadline_instrument_time_us']:
                raise ValueError('age stop conflict request differs')
            age_stop_conflicts[pid]=dict(preaction_splat=0,callback_instance=slot,**values)
            continue
        if 'NATIVE_PREACTION_CONTACT_V1:' in line:
            pairs=re.findall(r"(\w+)=([^\s]+)",line.split('NATIVE_PREACTION_CONTACT_V1:',1)[1]);fields=dict(pairs)
            numeric={'callback_instrument_time_us'}|{a+'_mm' for a in 'xyz'}|{'v'+a+'_mm_per_us' for a in 'xyz'}
            if len(pairs)!=len(fields) or set(fields)!=numeric|{'ion','particle_id','splat','instance'}:
                raise ValueError('native preaction contact fields differ')
            local_id=int(fields['ion']);pid=int(fields['particle_id']);instance=int(fields['instance'])
            if (not 1<=local_id<=batch_count or ordered_particle_ids[particle_offset+local_id-1]!=pid or
                    str(pid)!=fields['particle_id'] or fields['splat']!='-1' or instance<0 or str(instance)!=fields['instance'] or pid in preaction_contacts):
                raise ValueError('native preaction contact identity or splat differs')
            values={key:float(fields[key]) for key in numeric}
            if not all(math.isfinite(v) for v in values.values()):raise ValueError('nonfinite native preaction contact')
            preaction_contacts[pid]=dict(splat=-1,instance=instance,**values)
            continue
        if 'UNKNOWN_TERMINATION_V1:' in line:
            pairs=re.findall(r"(\w+)=([^\s]+)",line.split('UNKNOWN_TERMINATION_V1:',1)[1]);fields=dict(pairs)
            numeric={part+'_instrument_time_us' for part in ('terminal','preaction','request')}
            numeric|={f'{part}_{axis}_mm' for part in ('terminal','preaction','request') for axis in 'xyz'}
            numeric|={f'{part}_v{axis}_mm_per_us' for part in ('terminal','preaction','request') for axis in 'xyz'}
            expected=numeric|{'ion','particle_id','reason','terminal_splat','terminal_instance','preaction_available','preaction_splat','preaction_instance','request_kind','request_splat','request_instance'}
            if len(pairs)!=len(fields) or set(fields)!=expected:
                raise ValueError('unknown termination fields differ')
            local_id=int(fields['ion']);pid=int(fields['particle_id'])
            if (not 1<=local_id<=batch_count or ordered_particle_ids[particle_offset+local_id-1]!=pid or
                    str(pid)!=fields['particle_id'] or pid in terminal_outcomes or fields['preaction_available'] not in ('0','1') or
                    fields['request_kind'] not in ('none','analyzer_observation','pulse_limit','age_limit')):
                raise ValueError('unknown termination identity or request differs')
            if fields['request_kind']!='none' and fields['request_splat']!='0':
                raise ValueError('programmatic request lacks unsplatted native entry')
            values={key:float(fields[key]) for key in numeric}
            if not all(math.isfinite(v) for v in values.values()):raise ValueError('nonfinite unknown termination')
            for key in ('terminal_instance','preaction_instance','request_instance'):
                if int(fields[key])<0 or str(int(fields[key]))!=fields[key]:raise ValueError('unknown termination instance differs')
            for key in ('preaction_splat','request_splat'):
                if str(int(fields[key]))!=fields[key]:raise ValueError('unknown termination splat differs')
            if fields['terminal_splat']!='unavailable' and str(int(fields['terminal_splat']))!=fields['terminal_splat']:
                raise ValueError('unknown termination terminal splat differs')
            if fields['terminal_splat']=='-1' and fields['reason']!='analyzer_history_unavailable':
                raise ValueError('unknown termination contradicts native terminal contact')
            for label,absent in (('preaction',fields['preaction_available']=='0'),('request',fields['request_kind']=='none')):
                if absent and (fields[label+'_splat']!='0' or fields[label+'_instance']!=fields['terminal_instance'] or
                        any(values[label+'_'+name]!=values['terminal_'+name] for name in
                            ('instrument_time_us','x_mm','y_mm','z_mm','vx_mm_per_us','vy_mm_per_us','vz_mm_per_us'))):
                    raise ValueError('absent unknown termination provenance differs from terminal placeholder')
            terminal_outcomes[pid]=dict(particle_id=pid,category='unknown_termination',terminal_event='unknown_termination',
                instance_id=int(fields['terminal_instance']),terminal_instrument_time_us=values['terminal_instrument_time_us'],
                x_mm=values['terminal_x_mm'],y_mm=values['terminal_y_mm'],z_mm=values['terminal_z_mm'],
                terminal_velocity_mm_per_us=[values['terminal_v'+a+'_mm_per_us'] for a in 'xyz'],
                terminal_splat=(None if fields['terminal_splat']=='unavailable' else int(fields['terminal_splat'])),unknown_reason=fields['reason'],
                last_preaction=(dict(splat=int(fields['preaction_splat']),instance=int(fields['preaction_instance']),
                    **{key:value for key,value in values.items() if key.startswith('preaction_')}) if fields['preaction_available']=='1' else None),
                request=(dict(kind=fields['request_kind'],splat=int(fields['request_splat']),instance=int(fields['request_instance']),
                    **{key:value for key,value in values.items() if key.startswith('request_')}) if fields['request_kind']!='none' else None))
            continue
        if 'PROGRAMMATIC_AGE_STOP_V1:' in line:
            pairs=re.findall(r"(\w+)=([^\s]+)",line.split('PROGRAMMATIC_AGE_STOP_V1:',1)[1])
            fields=dict(pairs)
            numeric={'callback_instrument_time_us','deadline_instrument_time_us','terminal_instrument_time_us'}
            numeric|={f'{part}_{axis}_mm' for part in ('callback','terminal') for axis in 'xyz'}
            numeric|={f'{part}_v{axis}_mm_per_us' for part in ('callback','terminal') for axis in 'xyz'}
            expected=numeric|{'ion','particle_id','preaction_splat','callback_instance','terminal_instance'}
            if len(pairs)!=len(fields) or set(fields)!=expected:
                raise ValueError('programmatic age stop fields differ')
            local_id=int(fields['ion']); pid=int(fields['particle_id'])
            if (not 1<=local_id<=batch_count or ordered_particle_ids[particle_offset+local_id-1]!=pid
                    or str(pid)!=fields['particle_id'] or fields['preaction_splat']!='0'
                    or pid in terminal_outcomes):
                raise ValueError('programmatic age stop identity or preaction cause differs')
            values={key:float(fields[key]) for key in numeric}
            if (not all(math.isfinite(v) for v in values.values())
                    or values['callback_instrument_time_us']<values['deadline_instrument_time_us']):
                raise ValueError('programmatic age stop request precedes deadline or is nonfinite')
            for key in ('callback_instance','terminal_instance'):
                if int(fields[key])<0 or str(int(fields[key]))!=fields[key]:
                    raise ValueError('programmatic age stop native instance differs')
            terminal_outcomes[pid]=dict(particle_id=pid,category='programmatic_age_stop',
                terminal_event='programmatic_age_stop',instance_id=int(fields['terminal_instance']),
                terminal_instrument_time_us=values['terminal_instrument_time_us'],
                x_mm=values['terminal_x_mm'],y_mm=values['terminal_y_mm'],z_mm=values['terminal_z_mm'],
                request=dict(preaction_splat=0,callback_instance=int(fields['callback_instance']),
                    **{key:value for key,value in values.items() if key.startswith('callback_') or key=='deadline_instrument_time_us'}),
                terminal_velocity_mm_per_us=[values['terminal_v'+a+'_mm_per_us'] for a in 'xyz'])
            continue
        match = NON_DETECTOR_SPLAT_PATTERN.search(line)
        if match:
            local_id = int(match["ion"])
            if not 1 <= local_id <= batch_count:
                raise ValueError("logged particle identity is outside its batch")
            source_row = local_id + particle_offset
            particle_id = ordered_particle_ids[source_row - 1]
            if particle_id in terminal_outcomes:
                raise ValueError(f"duplicate terminal outcome: particle={particle_id}")
            instance_id = int(match["instance"])
            terminal_outcomes[particle_id] = {
                "particle_id": particle_id,
                "category": f"non_detector_splat_instance_{instance_id}",
                "terminal_event": "non_detector_splat",
                "instance_id": instance_id,
                "terminal_instrument_time_us": float(match["t"]),
                "x_mm": float(match["x"]),
                "y_mm": float(match["y"]),
                "z_mm": float(match["z"]),
                "zmax_mm": float(match["zmax"]),
            }
            continue
        match = TIMEOUT_SPLAT_PATTERN.search(line)
        if match:
            local_id = int(match["ion"])
            if not 1 <= local_id <= batch_count:
                raise ValueError("logged particle identity is outside its batch")
            source_row = local_id + particle_offset
            particle_id = ordered_particle_ids[source_row - 1]
            if particle_id in terminal_outcomes:
                raise ValueError(f"duplicate terminal outcome: particle={particle_id}")
            terminal_outcomes[particle_id] = {
                "particle_id": particle_id,
                "category": "timeout_splat",
                "terminal_event": "timeout_splat",
                "instance_id": int(match["instance"]),
                "terminal_instrument_time_us": float(match["t"]),
                "x_mm": float(match["x"]),
                "y_mm": float(match["y"]),
                "z_mm": float(match["z"]),
                "zmax_mm": float(match["zmax"]),
            }
            continue
        match = PULSE_PATTERN.search(line)
        if match:
            pulse_times.append(float(match["t"]))
    for pid,request in age_stop_conflicts.items():
        outcome=terminal_outcomes.get(pid)
        if outcome is None or outcome['terminal_event'] not in ('detector_crossing','non_detector_splat','unknown_termination'):
            raise ValueError('age stop conflict lacks a terminal')
        if outcome['terminal_event']=='unknown_termination':
            own=outcome['request']
            if (own is None or own['kind']!='age_limit' or own['instance']!=request['callback_instance'] or
                    own['request_instrument_time_us']!=request['callback_instrument_time_us'] or
                    any(own['request_'+name]!=request[name] for name in ('x_mm','y_mm','z_mm','vx_mm_per_us','vy_mm_per_us','vz_mm_per_us'))):
                raise ValueError('age stop conflict request differs from unknown outcome')
        outcome['age_stop_conflict']=request
    for pid,outcome in terminal_outcomes.items():
        if outcome['terminal_event']=='unknown_termination' and outcome.get('request') and outcome['request']['kind']=='age_limit' and pid not in age_stop_conflicts:
            raise ValueError('unknown age request lacks conflict evidence')
    for pid,outcome in terminal_outcomes.items():
        pre=outcome.get('last_preaction')
        if outcome['terminal_event']=='unknown_termination' and pre is not None and pre['splat']==-1 and pid not in preaction_contacts:
            raise ValueError('unknown termination lacks its raw preaction contact')
    for pid,contact in preaction_contacts.items():
        outcome=terminal_outcomes.get(pid)
        if outcome is None or outcome['terminal_event'] not in ('detector_crossing','non_detector_splat','unknown_termination'):
            raise ValueError('native preaction contact lacks a compatible terminal')
        if outcome['terminal_event']=='unknown_termination':
            pre=outcome['last_preaction']
            if (pre is None or pre['splat']!=-1 or pre['instance']!=contact['instance'] or
                    pre['preaction_instrument_time_us']!=contact['callback_instrument_time_us'] or
                    any(pre['preaction_'+name]!=contact[name] for name in
                        ('x_mm','y_mm','z_mm','vx_mm_per_us','vy_mm_per_us','vz_mm_per_us'))):
                raise ValueError('unknown termination preaction contact evidence differs')
        outcome['native_preaction_contact']=contact
    return dict(rows=rows, terminal_outcomes=terminal_outcomes, pulse_times=pulse_times)


from msplatform.contracts.particle_state import binary64_serialization_close


_close = binary64_serialization_close


def _collect_tracing_logs(log_paths, *, source_rows: dict, source_provenance: dict,
                           flight: dict, batches: Sequence[dict], cohort_scope='complete') -> dict:
    """Collect verified native logs without a checkout, payload or solver.

    The caller binds log/control/source records and native natural-exit facts.
    Source rows are execution-cohort canonical states in the native world frame;
    instrument_time_us is each actual release/start, not original mother birth.
    Full mother/birth/weight/clock records remain in source_provenance unchanged.
    This parser preserves the existing single-species and nonempty-flight scope.
    It does not locate exact physical crossings or grant numerical qualification.
    """
    if flight.get('tracing_kind') in {'independent_rf','independent_oa','rf_ip','ip_mr','static_world','neutral_sampled','assembly_pulse'}:
        from msplatform.adapters.simion.rf_tracing_collection import collect_rf_tracing_logs
        return collect_rf_tracing_logs(log_paths,source_rows=source_rows,source_provenance=source_provenance,flight=flight,batches=batches,cohort_scope=cohort_scope)
    from msplatform.results.flight_census import canonical_census as _canonical_census, _validate_states
    source, provenance, cases = source_rows, source_provenance, list(batches)
    if not cases or len(log_paths) != len(cases):
        raise ValueError('tracing logs and batch declarations differ')
    logs, counts, seen = [], [], []
    terminals, locations, pulse_states, shared_states = {}, {}, [], []
    ordered_ids = list(source)
    for case, path in zip(cases, log_paths, strict=True):
        low, high = case['source_row_range']
        ids = ordered_ids[low-1:high]
        if ids != case['expected_particle_ids'] or not 1 <= low <= high <= len(source):
            raise ValueError('batch original-ID/source-row binding differs')
        seen.extend(ids)
        path = Path(path).resolve(strict=True)
        part = read_native_evidence(path, {pid:source[pid] for pid in ids}, flight)
        terminals.update(part[0]); locations.update(part[1])
        pulse_states.extend(part[2]); shared_states.extend(part[3])
        logs.append(path); counts.append(len(ids))
    if seen != ordered_ids or len(set(seen)) != len(seen):
        raise ValueError('batch logs duplicate or omit execution cohort IDs')
    log = logs[0]
    masses = {float(row['mass_amu']) for row in source.values()}
    split = flight.get('tracing_kind') == 'split_oa_tof'
    if (not split and len(masses) != 1) or min(masses) <= 0:
        raise ValueError('existing single-flight analyzer requires one positive ion mass')
    observation_incomplete=[]
    seen_incomplete=set()
    for path,case in zip(logs,cases,strict=True):
        ids=case['expected_particle_ids']
        for number,line in enumerate(path.read_text(encoding='utf-8-sig').splitlines(),1):
            payload = _versioned_event_payload(line, current='TRACING_OBSERVATION_INCOMPLETE_V1:',
                                               historical='SFI_OBSERVATION_INCOMPLETE_V1:')
            if payload is None:continue
            pairs=re.findall(r"(\w+)=([^\s]+)",payload);fields=dict(pairs)
            if len(pairs)!=len(fields) or set(fields)!={'ion','particle_id','reason'}:
                raise ValueError('observation incomplete fields differ')
            native=int(fields['ion']);pid=int(fields['particle_id'])
            if (not 1<=native<=len(ids) or ids[native-1]!=pid or str(pid)!=fields['particle_id'] or pid in seen_incomplete or
                    fields['reason'] not in ('equal_time_conflicting_callback','callback_before_retained_interval',
                        'terminal_before_committed_history','terminal_before_retained_interval','analyzer_history_unavailable',
                        'frontend_control_history_unavailable')):
                raise ValueError('observation incomplete identity or reason differs')
            seen_incomplete.add(pid)
            observation_incomplete.append(dict(particle_id=pid,reason=fields['reason'],log=str(path),raw_line_number=number))
    plane_definitions = [case.get('build_metadata', {}).get('plane_observations') for case in cases]
    if any(value != plane_definitions[0] for value in plane_definitions):
        raise ValueError('batch plane observation definitions differ')
    consumed = [event for case in cases for event in case.get('build_metadata', {}).get('consumed_plane_events', [])]
    policies = [case.get('build_metadata', {}).get('propagation_stop') for case in cases]
    if any(value != policies[0] for value in policies):
        raise ValueError('batch propagation stop policies differ')
    stop_policy = policies[0]
    validate_propagation_stop(stop_policy, plane_definitions[0])
    if stop_policy is not None and (provenance.get('schema_version') != 2 or provenance.get('state_kind') != 'source_birth'):
        raise ValueError('segmented upstream cut stop requires a modern source_birth')
    authorities=[case.get('build_metadata',{}).get('plane_observation_authority') for case in cases]
    if any(value != authorities[0] for value in authorities):
        raise ValueError('batch plane frame authorities differ')
    plane_observation = (_read_plane_observations(logs, list(source), counts, plane_definitions[0],
                                consumed_plane_events=consumed, plane_authority=authorities[0],
                                native_frame_id=provenance.get('target_frame_id'))
                         if plane_definitions[0] is not None else None)
    projected_observation = (_read_plane_observations(logs, list(source), counts, plane_definitions[0], projected=True,
                                plane_authority=authorities[0],native_frame_id=provenance.get('target_frame_id'))
                             if plane_definitions[0] is not None else None)
    cut_stops = _read_cut_stop_events(logs, list(source), counts, stop_policy, plane_observation, terminals, projected_observation)
    mass_input = {pid: float(row['mass_amu']) for pid, row in source.items()} if split else masses.pop()
    detector_instance = flight['detector_instance'] if split else 4
    evidence = read_native_events(logs, mass_input, list(source), counts, detector_instance=detector_instance)
    for pid, outcome in evidence['terminal_outcomes'].items():
        if outcome['category'] not in ('programmatic_age_stop','unknown_termination'):
            continue
        terminal=terminals[pid]; request=outcome['request']
        if (outcome['instance_id'] != terminal['instance'] or
                outcome['terminal_instrument_time_us'] != terminal['instrument_time_us'] or
                any(outcome[a+'_mm'] != terminal[a+'_mm'] for a in 'xyz') or
                any(outcome['terminal_velocity_mm_per_us'][i] != terminal['v'+a+'_mm_per_us'] for i,a in enumerate('xyz'))):
            raise ValueError('administrative or unknown outcome differs from actual native terminal')
        if outcome['category']=='unknown_termination':
            birth=float(source[pid]['instrument_time_us'])
            pre=outcome['last_preaction']; own=outcome['request']
            if ((pre is not None and pre['preaction_instrument_time_us']<birth) or
                    (own is not None and own['request_instrument_time_us']<birth)):
                raise ValueError('unknown termination provenance precedes birth')
            continue
        owner=next(case for case in cases if pid in case['expected_particle_ids'])
        clock=owner.get('build_metadata',{}).get('source_clock',{})
        deadlines=clock.get('absolute_deadlines_us')
        if deadlines is not None:
            expected_deadline=deadlines[owner['expected_particle_ids'].index(pid)]
        else:
            expected_deadline=float(source[pid]['instrument_time_us'])+float(flight['maximum_flight_us'])
        if not binary64_serialization_close(request['deadline_instrument_time_us'],expected_deadline):
            raise ValueError('programmatic age stop deadline differs from frozen request')
    for pid, outcome in evidence['terminal_outcomes'].items():
        contact=outcome.get('native_preaction_contact')
        if contact is not None and contact['callback_instrument_time_us']<float(source[pid]['instrument_time_us']):
            raise ValueError('native preaction contact precedes birth')
    for pid,outcome in evidence['terminal_outcomes'].items():
        conflict=outcome.get('age_stop_conflict')
        if conflict is None:continue
        owner=next(case for case in cases if pid in case['expected_particle_ids'])
        clock=owner.get('build_metadata',{}).get('source_clock',{})
        deadlines=clock.get('absolute_deadlines_us')
        expected_deadline=(deadlines[owner['expected_particle_ids'].index(pid)] if deadlines is not None else
                           float(source[pid]['instrument_time_us'])+float(flight['maximum_flight_us']))
        if not binary64_serialization_close(conflict['deadline_instrument_time_us'],expected_deadline):
            raise ValueError('age stop conflict deadline differs from frozen request')
    cut_observation_windows = {}
    if stop_policy is not None:
        mother_births = {row['particle_id']:row['particle_birth_time_us'] for row in provenance['mother_records']}
        deadlines = {}
        for case in cases:
            low,high = case['source_row_range']
            ids = ordered_ids[low-1:high]
            clock = case.get('build_metadata',{}).get('source_clock',{})
            ends, births = clock.get('absolute_deadlines_us'),clock.get('original_birth_times_us')
            if (not isinstance(ends,list) or not isinstance(births,list) or len(ends)!=len(ids) or len(births)!=len(ids)
                    or births != [mother_births[pid] for pid in ids]
                    or births != [float(source[pid]['instrument_time_us']) for pid in ids]
                    or any(type(end) not in (int,float) or not math.isfinite(end) or end<=birth for end,birth in zip(ends,births,strict=True))):
                raise ValueError('cut stop requires actual birth and absolute deadline metadata for every native row')
            deadlines.update(zip(ids,ends,strict=True))
        for pid, stop in cut_stops.items():
            if stop['event_instrument_time_us'] > deadlines[pid]:
                raise ValueError('cut stop event is after the frozen absolute deadline')

            if pid in evidence['terminal_outcomes']:
                raise ValueError('physical terminal cannot be overwritten by handoff cut stop')
            evidence['terminal_outcomes'][pid] = stop
            if stop['accepted_endpoint'] is not None:
                # read_cut_stop_events already proved the unique original event
                # and both raw boundaries; a physical terminal above still wins.
                cut_observation_windows[pid] = stop['projection_event']
        for terminal in evidence['terminal_outcomes'].values():
            if terminal['category'] == 'timeout_splat':
                if terminal['terminal_instrument_time_us'] < deadlines[terminal['particle_id']]:
                    raise ValueError('deadline censor precedes the frozen absolute deadline')
                terminal['raw_terminal_category'] = 'timeout_splat'
                terminal['category'] = 'censored_no_handoff_by_deadline'
        evidence['propagation_scope'] = 'segmented_upstream'

    uncommitted=dict(canonical_events=[],native_pulse_states=[],native_shared_states=[],plane_observations=[])
    if seen_incomplete:
        for row in evidence['rows']:
            if row['particle_id'] in seen_incomplete and row['event'] not in ('source_release','detector_crossing'):
                uncommitted['canonical_events'].append(row)
        evidence['rows']=[row for row in evidence['rows'] if row not in uncommitted['canonical_events']]
        uncommitted['native_pulse_states']=[row for row in pulse_states if row['particle_id'] in seen_incomplete]
        pulse_states=[row for row in pulse_states if row['particle_id'] not in seen_incomplete]
        evidence['pulse_times']=[row['instrument_time_us'] for row in pulse_states]
        uncommitted['native_shared_states']=[row for row in shared_states if row['particle_id'] in seen_incomplete]
        shared_states=[row for row in shared_states if row['particle_id'] not in seen_incomplete]
        if plane_observation is not None:
            uncommitted['plane_observations']=[row for row in plane_observation['rows'] if row['particle_id'] in seen_incomplete]
            plane_observation['rows']=[row for row in plane_observation['rows'] if row['particle_id'] not in seen_incomplete]
            plane_observation['status']='incomplete'
    if plane_observation is not None:
        for row in plane_observation['rows']:
            terminal=terminals[row['particle_id']]['instrument_time_us']
            stop=cut_stops.get(row['particle_id'])
            legacy_cut=(stop is not None and not stop['projected_cut'] and row is stop['projection_event'])
            if row['step_end_instrument_time_us'] > terminal and not legacy_cut:
                raise ValueError('ordinary plane bracket exceeds native terminal')
    census = _canonical_census(evidence, list(source), pulse_time_us=flight['pulse'].get('time_us'))
    if stop_policy is not None:
        census['analysis_scope'] = 'segmented_upstream_complete_mother_and_declared_cut'
        census['terminal_taxonomy']['role'] = 'segmented_upstream_terminal_taxonomy'
    rows = evidence['rows']
    _validate_states(rows, source, terminals, locations, log,
                     cut_observation_windows=cut_observation_windows)
    _validate_states(pulse_states, source, terminals, locations, log)
    _validate_states(shared_states, source, terminals, locations, log)
    if any(not math.isfinite(value) for row in census['terminal_taxonomy']['particle_outcomes']
           for value in row.values() if isinstance(value, (int, float))):
        raise ValueError('nonfinite terminal classification')
    for row in census['terminal_taxonomy']['particle_outcomes']:
        if row['instance_id'] != terminals[row['particle_id']]['instance']:
            raise ValueError(f"particle {row['particle_id']}: terminal classification/native instance differ")
    result = dict(census=census, canonical_events=rows, native_pulse_states=pulse_states,
                  native_shared_states=shared_states, native_terminals=[terminals[pid] for pid in source],
                  native_complete=True)
    if observation_incomplete:
        result['observation_complete']=False
        result['observation_incomplete']=observation_incomplete
        result['uncommitted_observations']=uncommitted
    if plane_observation is not None:
        result['plane_observations'] = plane_observation
    if stop_policy is not None:
        result.update(propagation_stop=stop_policy, propagation_scope='segmented_upstream',
                      handoff_stop_basis='interpolated crossing separate from actual accepted endpoint',
                      observation_complete=plane_observation['status']=='complete')
    if provenance.get('schema_version') == 2:
        result['original_mother'] = {key: provenance[key] for key in
            ('mother_particle_ids', 'mother_records', 'mother_fates', 'clock_authority_sha256', 'clock_records')}
    return result


def collect_tracing_logs(log_paths, *, source_rows: dict, source_provenance: dict,
                          flight: dict, batches: Sequence[dict], cohort_scope='complete') -> dict:
    """Collect scientific observations and independent raw terminal evidence."""
    result = _collect_tracing_logs(log_paths, source_rows=source_rows,
        source_provenance=source_provenance, flight=flight, batches=batches,cohort_scope=cohort_scope)
    from msplatform.adapters.simion.terminal_recording import attach_terminal_evidence
    return attach_terminal_evidence(result, log_paths, batches)
