"""Pure recorded exit-packet classification and bounded interpolation."""
import math
from bisect import bisect_left
from typing import NamedTuple
import numpy as np

VARS=('x_mm','y_mm','z_mm','vx_mm_us','vy_mm_us','vz_mm_us')

def numeric(raw):
    row={k:float(raw[k]) for k in ('t_us',*VARS)}
    assert all(math.isfinite(v) for v in row.values())
    return dict(particle_id=int(raw['particle_id']),**row)
def statistics(values):
    a=np.asarray(values,dtype=float)
    return dict(n=len(a),mean=float(a.mean()),std_population=float(a.std()),min=float(a.min()),max=float(a.max()),median=float(np.median(a)))

class PacketObservation(NamedTuple):
    """Bounded common-time states, selected instrument time, availability and derivation."""
    states: list[dict]
    time_us: float | None
    status: str
    selection: dict


def common_packet(tracks: dict, crossings: dict, limit: float) -> PacketObservation:
    """Select the latest pre-arrival observation from this run's cadence, not a clock constant."""
    intervals=[]
    for pid,track in tracks.items():
        times=sorted(track)
        if len(times)>1:
            gap=times[-1]-times[-2]
            if 0<gap<=limit:intervals.append(gap)
    if not intervals:return PacketObservation([],None,'No valid recorded sampling intervals',{})
    interval=float(np.median(intervals))
    first=min(r['t_us'] for r in crossings.values())
    lower=max(min(track) if track else math.inf for track in tracks.values())
    if not lower<first:return PacketObservation([],None,'No common recorded interval before the first arrival',{})
    # Half one actual sample interval before first arrival; clamp into shared recorded support.
    tref=max(first-.5*interval,.5*(lower+first))
    packet=[]
    for pid,track in sorted(tracks.items()):
        track=dict(track);track[crossings[pid]['t_us']]=crossings[pid]
        times=sorted(track);index=bisect_left(times,tref)
        if index==0 or index==len(times):return PacketObservation([],tref,f'Missing common-time bracket for ion {pid}',{})
        a,b=track[times[index-1]],track[times[index]]
        gap=b['t_us']-a['t_us']
        if not 0<gap<=limit+1e-12:return PacketObservation([],tref,f'Common-time gap exceeds contract for ion {pid}',{})
        u=(tref-a['t_us'])/gap
        packet.append(dict(particle_id=pid,t_us=tref,**{k:a[k]+u*(b[k]-a[k]) for k in VARS},bracket_start_us=a['t_us'],bracket_end_us=b['t_us'],bracket_gap_us=gap,upper_is_acceptance=b['t_us']==crossings[pid]['t_us']))
    return PacketObservation(packet,tref,'available',dict(algorithm='first_arrival_minus_half_measured_record_interval_v1',first_arrival_us=first,measured_record_interval_us=interval,common_support_start_us=lower,first_arrival_margin_us=first-tref))
