"""Project prepared original two-zone mechanics into the unchanged native PA/GEM contract."""
from __future__ import annotations

from pathlib import Path

from msplatform.adapters.simion.two_zone_electrodes import compile_resolved_two_zone_accelerator
from msplatform.components.orthogonal_accelerator.focus_design import PreparedFocusGeometry


def compile_focus_plan(prepared: PreparedFocusGeometry, *, campaign_path: Path | None = None):
    if not isinstance(prepared,PreparedFocusGeometry):
        raise TypeError('native focus PA requires prepared physical geometry')
    compiled=compile_resolved_two_zone_accelerator(prepared.geometry,prepared.requirements)
    domain=dict(prepared.numerical_domain);span=domain['span_mm']
    domain=dict(span_mm=span,stored_span_mm=[span[0]/2.0,span[1],span[2]],mirror_axes=['x'],
        mesh_mm_per_gu=domain['mesh_mm_per_gu'],iob_origin_mm=[0.,-span[1]/2.,0.],
        **{key:domain[key] for key in ('focus_plane_local_z_mm','focus_plane_padding_mm','positive_z_enclosure_padding_mm','local_exit_z_mm')})
    result=dict(schema_version=1,role='orthogonal_accelerator_component_focus_pa_plan',status='derived',
        qualification='numerical_domain_layout_only__native_build_and_focus_pending',
        geometry_profile_id=compiled.layout.geometry_profile_id,
        cache_policy='one_native_fast_adjust_family__manifest_bound_standalone_runtime_responses',
        electrode_count=prepared.electrode_count,numerical_domain=domain,layout=compiled.layout.to_dict(),
        theory_seed=dict(prepared.theory_seed),requirements=dict(prepared.requirements),gem=compiled.gem)
    if campaign_path is not None:result['campaign_path']=str(campaign_path.resolve())
    return result
