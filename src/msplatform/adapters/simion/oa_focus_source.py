"""SIMION FLY2 and source-state wire output from explicitly prepared birth values."""
from msplatform.adapters.simion.particle_source_wire import render_source_states,render_standard_beams
from msplatform.io.file_identity import file_sha256


def write_focus_source(projected,*,fly2_path,source_states_path):
    fly2_path.parent.mkdir(parents=True,exist_ok=True)
    fly2_path.write_text(render_standard_beams(projected['beams']),encoding='ascii',newline='\n')
    source_states_path.parent.mkdir(parents=True,exist_ok=True)
    source_states_path.write_text(render_source_states(projected['source_states']),encoding='ascii',newline='\n')
    return dict(fly2_sha256=file_sha256(fly2_path),source_states_sha256=file_sha256(source_states_path))
