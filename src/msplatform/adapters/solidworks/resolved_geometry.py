"""SolidWorks COM projection and cold read of explicit physical CAD part specifications."""
from __future__ import annotations
import copy
import json
import math
import shutil
import struct
from pathlib import Path

from msplatform.components.multi_reflection_tof.cad_semantics import (
    PROJECT_TRANSFORM, expected_bounds_mm, verify_assembly_leaves, verify_preserved_bspline_edges
)

def source_paths() -> dict[str, Path]:
    """Return the actual installed export implementation closure without COM import."""
    from msplatform.components.multi_reflection_tof import cad_semantics, cad_pose
    return dict(resolved_geometry=Path(__file__).resolve(strict=True),
                semantics=Path(cad_semantics.__file__).resolve(strict=True),
                pose=Path(cad_pose.__file__).resolve(strict=True),
                bridge=Path(__file__).with_name('import_step_to_solidworks.py').resolve(strict=True),
                installation=Path(__file__).with_name('installation.py').resolve(strict=True))


def member(value):
    """Read a parameterless late-bound COM member."""
    # COM dispatch objects are Python-callable via their default member, but
    # Feature/Body interfaces have no default member. Do not invoke objects.
    return value() if callable(value) and not hasattr(value,'_oleobj_') else value

def build_operation(document, operation: dict, cut: bool) -> None:
    """Create native extrude/cut from the unmodified resolved YZ polygon."""
    feature=member(document.FirstFeature)
    while feature is not None and member(feature.GetTypeName2)!='RefPlane':
        feature=member(feature.GetNextFeature)
    if feature is None or not feature.Select2(False,0):
        raise RuntimeError('Clean template front plane is unavailable')
    manager=document.SketchManager;manager.InsertSketch(True);manager.AddToDB=True
    points=operation['polygon_yz_mm']
    try:
        for p,q in zip(points,points[1:]+points[:1],strict=True):
            if p!=q and manager.CreateLine(p[0]/1000,p[1]/1000,0,q[0]/1000,q[1]/1000,0) is None:
                raise RuntimeError('Sketch line creation failed')
    finally:manager.AddToDB=False
    manager.InsertSketch(True)
    lo,hi=operation['x']
    # Official cut default points against the sketch normal; reverse it so
    # both operations run from the declared lower x to the upper x.
    common=[True,False,cut,0,0,(hi-lo)/1000,0,False,False,False,False,0,0,False,False,False,False]
    if cut:
        result=document.FeatureManager.FeatureCut3(*common,False,False,True,False,False,False,3,abs(lo)/1000,lo<0)
    else:
        result=document.FeatureManager.FeatureExtrusion2(*common,True,False,True,3,abs(lo)/1000,lo<0)
    if result is None:raise RuntimeError(f'Native feature failed cut={cut} x={lo,hi}')

def build_sheet(document, box: list) -> None:
    """Use official planar surface API, without adding sheet thickness."""
    fixed=next(i for i in range(3) if box[i]==box[i+3]);axes=[i for i in range(3) if i!=fixed]
    points=[]
    for a,b in [(0,0),(1,0),(1,1),(0,1)]:
        xyz=list(box[:3]);xyz[axes[0]]=box[axes[0]+3*a];xyz[axes[1]]=box[axes[1]+3*b]
        points.append([xyz[1]/1000,xyz[2]/1000,xyz[0]/1000])
    manager=document.SketchManager;manager.Insert3DSketch(True)
    segments=[manager.CreateLine(*a,*b) for a,b in zip(points,points[1:]+points[:1],strict=True)]
    manager.Insert3DSketch(True);document.ClearSelection2(True)
    selection=member(document.SelectionManager.CreateSelectData);selection.Mark=1
    for segment in segments:
        if segment is None or not segment.Select4(True,selection):raise RuntimeError('Sheet boundary selection failed')
    if not member(document.InsertPlanarRefSurface):raise RuntimeError('Reference sheet creation failed')

def exact_body_bounds_mm(body,transform: list[float]) -> list[float]:
    """Six official exact extrema of one rigidly placed body, in mm."""
    box=[]
    for sign in (-1,1):
        for axis in range(3):
            direction=[sign*transform[i*3+axis] for i in range(3)]
            found,*xyz=body.GetExtremePoint(*direction,0.0,0.0,0.0)
            if not found:raise RuntimeError('Exact body extreme point unavailable')
            value=sum(float(xyz[i])*transform[i*3+axis] for i in range(3))*transform[12]+transform[9+axis]
            if not math.isfinite(value):raise RuntimeError('Nonfinite body extreme point')
            box.append(value*1000)
    return box

def body_bounds_mm(document,transform: list[float]) -> list[float]:
    """Exact extrema after the official component rigid transform, in mm."""
    bodies=list(document.GetBodies2(0,False) or [])+list(document.GetBodies2(1,False) or [])
    if not bodies:raise RuntimeError('CAD document has no body')
    boxes=[exact_body_bounds_mm(b,transform) for b in bodies]
    local=[min(b[i] for b in boxes) for i in range(3)]+[max(b[i+3] for b in boxes) for i in range(3)]
    return local

def bounds_mm(document) -> list[float]:
    """Exact part bounds, mapped once to project axes."""
    return body_bounds_mm(document,PROJECT_TRANSFORM)

def volume_mm3(document) -> float:
    """Read official solid-body mass properties at unit density, ignoring sheets."""
    return sum(float(b.GetMassProperties(1.0)[3])*1e9 for b in (document.GetBodies2(0,False) or []))

def mass_property_volume_levels(document) -> dict:
    """Installed IMassProperty2: compare low/medium/high integration, no edit."""
    document.ClearSelection2(True)
    mass=member(document.Extension.CreateMassProperty2)
    if mass is None:
        if document.GetBodies2(0,False):raise RuntimeError('Solid mass-property object unavailable')
        return {'0':0.0,'1':0.0,'2':0.0}  # zero-thickness ideal grids/C0 have no solid volume
    mass.UseSystemUnits=True
    levels={}
    for level in (0,1,2):
        mass.AccuracyLevel=level
        if mass.AccuracyLevel!=level:raise RuntimeError('Mass-property accuracy rejected')
        if not member(mass.Recalculate):raise RuntimeError('Mass-property recalculation failed')
        levels[str(level)]=float(mass.Volume)*1e9
    return levels

def inspect_assembly(document,*,high_accuracy: bool=False,sample_root: Path|None=None,sample_count: int=2001) -> dict:
    """Read resolved native/STEP leaf count and physical volume without saving."""
    leaves=[]
    for comp in (document.GetComponents(True) or []):
        model=member(comp.GetModelDoc2)
        if model is None:raise RuntimeError('Saved assembly has an unresolved/missing component')
        if member(model.GetType)==1:
            transform=[float(v) for v in comp.Transform2.ArrayData]
            levels=mass_property_volume_levels(model) if high_accuracy else None
            samples=save_trimmed_curve_samples(model,transform,sample_root/str(len(leaves)),sample_count=sample_count) if sample_root else []
            leaves.append(dict(name=str(member(comp.Name2)),volume_mm3=levels['2'] if levels else volume_mm3(model),
                               native_reference=str(member(model.GetPathName)),
                               solid_count=len(model.GetBodies2(0,False) or []),sheet_count=len(model.GetBodies2(1,False) or []),
                               transform=transform,world_box_mm=body_bounds_mm(model,transform),
                               mass_property_volume_levels_mm3=levels,
                               bspline_edges=inspect_bspline_edges(model) if high_accuracy else None,
                               trimmed_curve_sample_files=samples))
    return dict(leaf_count=len(leaves),volume_mm3=sum(x['volume_mm3'] for x in leaves),leaves=leaves)

def inspect_exchange_geometry(document,*,sample_root: Path|None=None) -> dict:
    """Read assembly leaves or flattened Parasolid world bodies without saving."""
    if member(document.GetType)==2:
        result=inspect_assembly(document,high_accuracy=sample_root is not None,sample_root=sample_root);result['representation']='assembly_leaves';return result
    if member(document.GetType)!=1:raise RuntimeError('Neutral CAD must contain a part or assembly')
    identity=[1,0,0,0,1,0,0,0,1,0,0,0,1,0,0,0];leaves=[]
    samples=save_trimmed_curve_samples(document,identity,sample_root,sample_count=2001) if sample_root else []
    for kind in (0,1):
        for index,body in enumerate(document.GetBodies2(kind,False) or []):
            leaves.append(dict(name=f'body_{kind}_{index}',native_reference='',
                solid_count=int(kind==0),sheet_count=int(kind==1),
                volume_mm3=float(body.GetMassProperties(1.0)[3])*1e9 if kind==0 else 0,
                world_box_mm=exact_body_bounds_mm(body,identity),trimmed_curve_sample_files=[samples[len(leaves)]] if samples else []))
    return dict(leaf_count=len(leaves),volume_mm3=sum(x['volume_mm3'] for x in leaves),leaves=leaves,
                representation='flattened_world_bodies__hierarchy_in_native_assembly_and_bom')

def close_owned_parts(sw,titles: list[str],rows: list[dict]) -> None:
    """Close only this assembly's preloaded part windows before cold reopen."""
    for title in dict.fromkeys(titles):sw.CloseDoc(title)
    for row in rows:
        if sw.GetOpenDocumentByName(row['native']) is not None:
            raise RuntimeError('Owned native part remains open before cold assembly reopen: '+row['native'])

def open_reference_document(sw,path: str,kind: int,error,warning):
    """Official OpenDoc6 TIPS: avoid a separate part SceneGraph per preload."""
    sw.DocumentVisible(False,1)
    try:return sw.OpenDoc6(path,kind,3,'',error,warning)
    finally:sw.DocumentVisible(True,1)

def save_step_document(sw,document,path: Path):
    """Official AP214 save avoids the observed AP203 assembly knit loss."""
    from msplatform.adapters.solidworks.import_step_to_solidworks import save_native_document
    original=sw.GetUserPreferenceIntegerValue(75)  # installed swStepAP
    try:
        if not sw.SetUserPreferenceIntegerValue(75,214):raise RuntimeError('STEP AP214 setting rejected')
        return save_native_document(document,path)
    finally:sw.SetUserPreferenceIntegerValue(75,original)

def save_exchange_document(sw,document,path: Path):
    """Official extension-selected SaveAs; scope and restore Parasolid options."""
    from msplatform.adapters.solidworks.import_step_to_solidworks import save_native_document
    document.ClearSelection2(True)
    if path.suffix=='.step':return save_step_document(sw,document,path)
    if path.suffix!='.x_t':raise ValueError('Unsupported engineering exchange extension')
    # Installed swconst.chm and 2022 PIA: swParasolidOutputVersion=89,
    # latest=0; swXTAssemSaveFormat toggle=12. Flatten only the exchange file;
    # editable SLDASM references/poses and BOM remain independently validated.
    version=sw.GetUserPreferenceIntegerValue(89)
    is_assembly=member(document.GetType)==2
    flatten=bool(sw.GetUserPreferenceToggle(12)) if is_assembly else None
    try:
        sw.SetUserPreferenceIntegerValue(89,0)
        if sw.GetUserPreferenceIntegerValue(89)!=0:raise RuntimeError('Parasolid latest version rejected')
        if is_assembly:
            sw.SetUserPreferenceToggle(12,True)
            if not sw.GetUserPreferenceToggle(12):raise RuntimeError('Parasolid flat assembly option rejected')
        return save_native_document(document,path)
    finally:
        sw.SetUserPreferenceIntegerValue(89,version)
        if is_assembly:sw.SetUserPreferenceToggle(12,flatten)
        if sw.GetUserPreferenceIntegerValue(89)!=version or (is_assembly and bool(sw.GetUserPreferenceToggle(12))!=flatten):
            raise RuntimeError('Parasolid export preferences not restored')

def gui_resource_counts(sw) -> dict:
    """Small diagnostic only; unavailable Windows counts never change gates."""
    try:
        import ctypes
        from ctypes import wintypes
        pid=int(member(sw.GetProcessID))
        kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        user=ctypes.WinDLL('user32',use_last_error=True)
        kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]
        kernel.OpenProcess.restype=wintypes.HANDLE
        kernel.CloseHandle.argtypes=[wintypes.HANDLE]
        user.GetGuiResources.argtypes=[wintypes.HANDLE,wintypes.DWORD]
        user.GetGuiResources.restype=wintypes.DWORD
        handle=kernel.OpenProcess(0x1000,False,pid)
        if not handle:raise OSError(ctypes.get_last_error(),'OpenProcess limited query failed')
        try:
            result=dict(pid=pid)
            for key,flag in [('gdi',0),('user',1),('gdi_peak',2),('user_peak',4)]:
                ctypes.set_last_error(0);value=int(user.GetGuiResources(handle,flag))
                if value==0 and ctypes.get_last_error():raise OSError(ctypes.get_last_error(),'GetGuiResources failed')
                result[key]=value
            return result
        finally:kernel.CloseHandle(handle)
    except Exception as exc:return dict(unavailable=str(exc))

def save_assembly(sw,rows: list[dict],output: Path,stem: str,api_state: dict,state_path: Path,exchange_format: str='step',*,electrical_step: bool=False,reuse_native_samples: bool=False,check_electrical_contacts: bool=False) -> dict:
    """One official flat assembly save/reopen path, reused for named groups."""
    import pythoncom
    import win32com.client
    from msplatform.adapters.solidworks.import_step_to_solidworks import (
        ASSEMBLY_TEMPLATE,create_transform,document_title,save_native_document)
    assembly=sw.NewDocument(str(ASSEMBLY_TEMPLATE),2,0,0)
    if assembly is None:raise RuntimeError('Assembly template failed')
    opened_titles=[]
    try:
        for ordinal,row in enumerate(rows,1):
            error=win32com.client.VARIANT(pythoncom.VT_BYREF|pythoncom.VT_I4,0)
            warning=win32com.client.VARIANT(pythoncom.VT_BYREF|pythoncom.VT_I4,0)
            # AddComponent5 requires a preloaded reference, not a writeable
            # part. Only the new assembly receives poses/save operations.
            part=open_reference_document(sw,row['native'],1,error,warning)
            if ordinal in (1,20,40,45,46,len(rows)) or part is None or error.value:
                api_state.setdefault('assembly_load_resources',[]).append(dict(assembly=stem,ordinal=ordinal,
                    part=Path(row['native']).name,error=int(error.value),warning=int(warning.value),
                    gui=gui_resource_counts(sw)))
                state_path.write_text(json.dumps(api_state,indent=2)+'\n',encoding='utf-8')
            if part is None or error.value:
                raise RuntimeError(f"Native part reopen failed: {row['native']} error={error.value} warning={warning.value} model_none={part is None}")
            opened_titles.append(document_title(part))
            if electrical_step:
                row['sealed_body_volume_mm3']=row['volume_mm3']
                row['mass_property_volume_levels_mm3']=mass_property_volume_levels(part)
                row['volume_mm3']=row['mass_property_volume_levels_mm3']['2']
                row['bspline_edges']=inspect_bspline_edges(part)
                if not reuse_native_samples or row.get('regenerate_trimmed_curve_samples'):
                    row['trimmed_curve_sample_files']=save_trimmed_curve_samples(part,row.get('project_transform',PROJECT_TRANSFORM),
                        output.parent/'results'/'curves'/stem/'native'/row['name'],sample_count=2001)
            comp=assembly.AddComponent5(row['native'],0,'',False,'',0,0,0)
            if comp is None:raise RuntimeError('Component insertion failed')
            if member(comp.IsFixed):
                assembly.ClearSelection2(True)
                null=win32com.client.VARIANT(pythoncom.VT_DISPATCH,None)
                comp.Select4(False,null,False);assembly.UnfixComponent()
            comp.Transform2=create_transform(sw.GetMathUtility,row.get('project_transform',PROJECT_TRANSFORM))
        _=member(assembly.EditRebuild3);assembly.ClearSelection2(True)
        error=win32com.client.VARIANT(pythoncom.VT_BYREF|pythoncom.VT_I4,0)
        sw.ActivateDoc3(document_title(assembly),False,0,error)
        if error.value:raise RuntimeError('Assembly activation for STEP failed')
        native_path=output/(stem+'.SLDASM');step_path=output/(stem+('.x_t' if exchange_format=='parasolid' else '.step'))
        ns=save_native_document(assembly,native_path);ss=save_exchange_document(sw,assembly,step_path)
        if ns[0] or ss[0]:raise RuntimeError('Assembly save failed')
        manager=member(assembly.InterferenceDetectionManager)
        manager.TreatCoincidenceAsInterference=check_electrical_contacts
        manager.IncludeMultibodyPartInterferences=True;manager.IgnoreHiddenBodies=False
        interferences=[]
        for item in (member(manager.GetInterferences) or []):
            interferences.append(dict(volume_mm3=float(member(item.Volume))*1e9,
                components=[str(member(c.Name2)) for c in member(item.Components)]))
        _=member(manager.Done)
        if check_electrical_contacts:
            for interference in interferences:
                component_names = {name.rsplit('/',1)[-1].rsplit('-',1)[0] for name in interference['components']}
                potentials = {row['voltage_v'] for row in rows if row['name'] in component_names}
                if len(potentials) > 1:
                    raise RuntimeError('Different-potential conductors contact: ' + str(interference))
                if len(component_names) > 1:
                    raise RuntimeError('Unresolved cross-file conductor contact: ' + str(interference))
        if any(x['volume_mm3']>1e-5 for x in interferences):
            raise RuntimeError('Assembly contains overlapping physical conductors: '+str(interferences))
    finally:
        sw.CloseDoc(document_title(assembly))
        close_owned_parts(sw,opened_titles,rows[:len(opened_titles)])
    error=win32com.client.VARIANT(pythoncom.VT_BYREF|pythoncom.VT_I4,0)
    warning=win32com.client.VARIANT(pythoncom.VT_BYREF|pythoncom.VT_I4,0)
    reopened=open_reference_document(sw,str(native_path),2,error,warning)
    if reopened is None or error.value:raise RuntimeError('Saved native assembly reopen failed')
    try:
        native_reopen=inspect_assembly(reopened,high_accuracy=electrical_step);verify_assembly_leaves(native_reopen,rows,native=True)
    finally:sw.CloseDoc(document_title(reopened))
    for row in rows:sw.CloseDoc(Path(row['native']).name)
    null=win32com.client.VARIANT(pythoncom.VT_DISPATCH,None)
    import_original={key:bool(sw.GetUserPreferenceToggle(key)) for key in (690,769)} if electrical_step else {}
    sw.DocumentVisible(False,1)
    try:
        # Installed 2022 FileOpenOptionsSTEPIGESACIS: no automatic healing
        # or analytic-face conversion in a geometry-preservation comparison.
        for key in import_original:sw.SetUserPreferenceToggle(key,False)
        reloaded=sw.LoadFile4(str(step_path),'r',null,error)
    finally:
        sw.DocumentVisible(True,1)
        for key,value in import_original.items():sw.SetUserPreferenceToggle(key,value)
        if import_original:
            restored={key:bool(sw.GetUserPreferenceToggle(key)) for key in import_original}
            api_state.setdefault('step_import_preferences',{})[stem]=dict(original=import_original,restored=restored,
                automatic_healing=False,analytic_conversion=False)
            state_path.write_text(json.dumps(api_state,indent=2)+'\n',encoding='utf-8')
            if restored!=import_original:raise RuntimeError('STEP import preferences not restored')
    if reloaded is None or error.value:raise RuntimeError('Assembly STEP reload failed')
    try:
        if exchange_format=='step' and not electrical_step and member(reloaded.GetType)!=2:raise RuntimeError('STEP must retain independent assembly leaves')
        step_reopen=inspect_exchange_geometry(reloaded,sample_root=output.parent/'results'/'curves'/stem/'step') if electrical_step else inspect_exchange_geometry(reloaded)
        step_reopen['document_type']=int(member(reloaded.GetType))
        if electrical_step:
            api_state.setdefault('electrical_step_reopen',{})[stem]=dict(expected=rows,actual=step_reopen)
            state_path.write_text(json.dumps(api_state,indent=2)+'\n',encoding='utf-8')
        verify_assembly_leaves(step_reopen,rows,native=False,engineering_step=electrical_step)
    finally:sw.CloseDoc(document_title(reloaded))
    return dict(name=stem,component_count=len(rows),assembly_native=str(native_path),assembly_exchange=str(step_path),
                native_part_open_options='Silent|ReadOnly',native_cold_reopen=True,exchange_format=exchange_format,
                exchange_export_protocol='Parasolid latest__flattened_world_bodies' if exchange_format=='parasolid' else 'AP214',
                native_reopen=native_reopen,exchange_reopen=step_reopen,interferences=interferences)

def reopen_owned_part(sw,native: Path,*,allow_detector_property_repair: bool=False,writable: bool=False):
    """Official read-only reopen, with one explicit owned-copy repair case."""
    import pythoncom
    import win32com.client
    error=win32com.client.VARIANT(pythoncom.VT_BYREF|pythoncom.VT_I4,0)
    warning=win32com.client.VARIANT(pythoncom.VT_BYREF|pythoncom.VT_I4,0)
    doc=sw.OpenDoc6(str(native),1,1 if writable else 3,'',error,warning)
    repair=None
    if doc is None and error.value==2097152 and allow_detector_property_repair and native.stem=='detector':
        settings=sw.GetOpenDocSpec(str(native));settings.Silent=True
        settings.ReadOnly=False;settings.AutoRepair=True;settings.CriticalDataRepair=False
        doc=sw.OpenDoc7(settings)
        repair=dict(method='IDocumentSpecification.AutoRepair',original_error=2097152,
                    error=int(settings.Error),warning=int(settings.Warning))
        if doc is None or settings.Error:raise RuntimeError('Owned detector custom-property repair failed')
        repair['opened_document_path']=str(member(doc.GetPathName))
    elif doc is None or error.value:
        raise RuntimeError(f"Reuse native reopen failed {native} error={error.value} warning={warning.value}")
    return doc,repair

def inspect_bspline_edges(document) -> list[dict]:
    """Read modified/cold-reloaded edges using installed GetBCurveParams3."""
    edges=[]
    for body in document.GetBodies2(0,False) or []:
        for edge in member(body.GetEdges) or []:
            curve=member(edge.GetCurve)
            if not member(curve.IsBcurve):continue
            values=list(curve.GetBCurveParams3(True,False,True))
            dimension,order=struct.unpack('ii',struct.pack('d',float(values[0])))
            count,_=struct.unpack('ii',struct.pack('d',float(values[1])))
            end=2+count+order
            if dimension!=3:raise RuntimeError('Unexpected exact B-spline control dimension')
            edges.append(dict(order=order,knots=list(map(float,values[2:end])),
                control_points_local_m=[list(map(float,values[end+i*dimension:end+(i+1)*dimension])) for i in range(count)]))
    return edges

def save_trimmed_curve_samples(document,transform: list[float],output: Path,*,sample_count: int) -> list[str]:
    """Persist actual Evaluate2 positions per body before any comparison."""
    if sample_count<3:raise ValueError('At least three curve samples required')
    output.mkdir(parents=True,exist_ok=True);paths=[]
    bodies=list(document.GetBodies2(0,False) or [])+list(document.GetBodies2(1,False) or [])
    for index,body in enumerate(bodies):
        edges=[]
        for ordinal,edge in enumerate(member(body.GetEdges) or []):
            curve=member(edge.GetCurve);params=list(member(edge.GetCurveParams2))
            sense=struct.unpack('ii',struct.pack('d',float(params[10])))[1]
            endpoints=[list(map(float,params[:3])),list(map(float,params[3:6]))]
            # CurveParamData/edge parameters can have another native
            # parameterization. Use official closest-point ParamU on this
            # actual live Curve, then independently verify both endpoints.
            projected=[list(map(float,curve.GetClosestPointOn(*point))) for point in endpoints]
            lo,hi=[point[3] for point in projected]
            curved=bool(member(curve.IsBcurve));count=sample_count if curved else 2
            parameters=[lo+(hi-lo)*i/(count-1) for i in range(count)]
            points=[list(map(float,curve.Evaluate2(u,0)[:3])) for u in parameters]
            norm=lambda a,b:math.sqrt(sum((x-y)**2 for x,y in zip(a,b,strict=True)))
            endpoint_delta=min(max(norm(points[0],endpoints[0]),norm(points[-1],endpoints[1])),
                max(norm(points[0],endpoints[1]),norm(points[-1],endpoints[0])))
            world=[[1000*(sum(point[i]*transform[i*3+j] for i in range(3))+transform[9+j]) for j in range(3)] for point in points]
            if endpoint_delta>1e-8:raise RuntimeError('Actual trimmed curve endpoint projection differs')
            edges.append(dict(edge_ordinal=ordinal,curve_identity=int(member(curve.Identity)),is_bspline=curved,
                edge_curve_params2=params,sense_flag=sense,parameter_range=[lo,hi],parameters=parameters,
                parameter_source='ICurve.GetClosestPointOn__actual_edge_endpoints',projected_endpoints=projected,
                endpoint_delta_m=endpoint_delta,local_points_m=points,world_points_mm=world))
        path=output/f'body_{index}.json';temporary=path.with_suffix('.json.part')
        value=dict(schema_version=1,body_ordinal=index,local_length_unit='m',world_length_unit='mm',
            coordinate_frame='frozen_project_xyz',project_transform=transform,edges=edges,
            qualification='raw_actual_trimmed_curve_samples__no_comparison_or_global_error_bound')
        temporary.write_text(json.dumps(value,indent=2)+'\n',encoding='utf-8');temporary.replace(path)
        paths.append(str(path))
    return paths

def omit_mounting_holes(document,spec: dict,reference_inventory: dict|None=None) -> dict:
    """Suppress only original circular-cut features in this owned working copy."""
    import pythoncom
    import win32com.client
    transform=spec['project_transform'];observed=machining_feature_inventory(document,transform)
    reused=not observed['cylindrical_faces']
    if reused and reference_inventory is None:raise RuntimeError('No-hole reuse requires frozen original-hole inventory')
    before=reference_inventory if reference_inventory is not None else observed
    if reference_inventory is not None:
        if abs(before['volume_mm3']-spec['original_volume_mm3'])>max(1e-5,before['volume_mm3']*1e-9):
            raise RuntimeError('Original-hole reference volume differs from original native audit')
        if max(abs(a-b) for a,b in zip(before['project_transform'],transform,strict=True))>1e-12:
            raise RuntimeError('Original-hole reference pose differs')
    owners={f['feature_name'] for f in before['cylindrical_faces']}
    if len(before['cylindrical_faces'])!=(8 if spec['name']=='central_ion_foil_ground' else 6):
        raise RuntimeError('Original circular machining-hole inventory differs')
    features={f['name']:f for f in before['features']}
    hole_profiles={p for name in owners for p in features[name]['parents']
        if features.get(p,{}).get('type')=='ProfileFeature' and
        all(f['name'] in owners for f in before['features'] if p in f['parents'])}
    for name in owners:
        f=features[name]
        if f['type'] not in ('HoleWzd','MirrorPattern') and f['underlying_type']!='Cut':
            raise RuntimeError('Cylinder belongs to a non-hole feature: '+name)
        if f['type']=='MirrorPattern' and not any(features.get(p,{}).get('type')=='HoleWzd' for p in f['parents']):
            raise RuntimeError('Mirror feature is not the audited hole-seed pattern')
    expected_fill=0.
    for face in before['cylindrical_faces']:
        circles=face['circular_trim_edges']
        if len(circles)!=2:raise RuntimeError('Machining cylinder must have two circular end trims')
        depth=math.dist(circles[0]['native_center_mm'],circles[1]['native_center_mm'])
        expected_fill+=math.pi*face['radius_mm']**2*depth
    for cone in before['conical_faces']:
        if cone['feature_name'] not in owners:raise RuntimeError('Non-hole cone must not be removed')
        radius=cone['native_parameters'][6]*1000;angle=cone['native_parameters'][7]
        expected_fill+=math.pi*radius**3/(3*math.tan(angle))
    null=win32com.client.VARIANT(pythoncom.VT_EMPTY,None)
    suppressed=[]
    # Mirror instances are removed first, then their cut seed. No slot/extrusion
    # feature is selected by name resemblance or by cylindrical face sense.
    for name in sorted(owners,key=lambda n:features[n]['type']!='MirrorPattern'):
        feature=document.FeatureByName(name)
        if reused and not member(feature.IsSuppressed):raise RuntimeError('Reused no-hole seed or pattern is not suppressed')
        if not member(feature.IsSuppressed):
            if not feature.SetSuppression2(0,1,null):raise RuntimeError('Official hole-feature suppression failed: '+name)
        if not member(feature.IsSuppressed):raise RuntimeError('Hole feature remains active: '+name)
        suppressed.append(name)
    if not reused and not member(document.EditRebuild3):raise RuntimeError('No-hole native rebuild failed')
    after=observed if reused else machining_feature_inventory(document,transform)
    if after['cylindrical_faces'] or after['conical_faces']:raise RuntimeError('Circular machining geometry remains')
    for f in after['features']:
        if f['name'] not in owners|hole_profiles and f['suppressed']!=features[f['name']]['suppressed']:
            raise RuntimeError('Non-hole feature suppression changed: '+f['name'])
    curves=verify_preserved_bspline_edges(inspect_bspline_edges(document),spec['original_body_bspline_edges'])
    delta=after['volume_mm3']-before['volume_mm3']
    if abs(delta-expected_fill)>max(1e-5,after['volume_mm3']*1e-9):
        raise RuntimeError('No-hole volume change differs from circular cylinders and drill-tip cones')
    slot_walls=[f for f in after['planar_faces'] if abs(f['world_normal'][0])>.999999 and abs(abs(f['world_root_mm'][0])-2)<1e-5]
    if len(slot_walls)!=2:raise RuntimeError('Original four-millimetre beam-slot walls changed')
    return dict(variant='simulation_cad__all_circular_mounting_holes_omitted',
        suppressed_features=suppressed,original_hole_face_count=len(before['cylindrical_faces']),remaining_circular_faces=0,
        reused_saved_no_hole_geometry=reused,
        dependent_hole_profiles_suppressed=[f['name'] for f in after['features'] if f['name'] in hole_profiles and f['suppressed']],
        original_volume_mm3=before['volume_mm3'],reference_volume_mm3=after['volume_mm3'],filled_volume_mm3=delta,
        analytical_cylinder_and_drill_tip_fill_mm3=expected_fill,analytical_fill_delta_mm3=delta-expected_fill,
        retained_beam_slot_wall_x_mm=[f['world_root_mm'][0] for f in slot_walls],
        original_m6_drill_tip_to_beam_slot_wall_mm=min(2-c['native_parameters'][6]*1000/math.tan(c['native_parameters'][7]) for c in before['conical_faces']),
        exact_curves=curves,non_hole_feature_suppression_unchanged=True,
        beam_slot_features_retained=True,original_sources_modified=False)

def machining_feature_inventory(document,transform: list[float]) -> dict:
    """Read feature ownership and exact cylinder/circle loci; never edit CAD."""
    features=[];feature=member(document.FirstFeature)
    while feature is not None:
        features.append(dict(name=str(member(feature.Name)),type=str(member(feature.GetTypeName2)),
                             underlying_type=str(member(feature.GetTypeName)),
                             parents=[str(member(p.Name)) for p in (member(feature.GetParents) or [])],
                             suppressed=bool(member(feature.IsSuppressed))))
        feature=member(feature.GetNextFeature)
    def world(point):
        return [(sum(float(point[i])*transform[i*3+j] for i in range(3))*transform[12]+transform[9+j])*1000 for j in range(3)]
    cylinders=[];planes=[];cones=[]
    for body_index,body in enumerate(document.GetBodies2(0,False) or []):
        for face_index,face in enumerate(member(body.GetFaces) or []):
            surface=member(face.GetSurface)
            if surface is None:continue
            owner=member(face.GetFeature)
            if member(surface.IsPlane):
                parameters=list(map(float,member(surface.PlaneParams)))
                planes.append(dict(feature_name=str(member(owner.Name)),world_root_mm=world(parameters[3:6]),
                    world_normal=[sum(parameters[i]*transform[i*3+j] for i in range(3)) for j in range(3)]))
            if member(surface.IsCone):
                cones.append(dict(feature_name=str(member(owner.Name)),native_parameters=list(map(float,member(surface.ConeParams)))))
            if not member(surface.IsCylinder):continue
            parameters=list(map(float,member(surface.CylinderParams)))
            owner=member(face.GetFeature);circles=[]
            for edge_index,edge in enumerate(member(face.GetEdges) or []):
                curve=member(edge.GetCurve)
                if curve is not None and member(curve.IsCircle):
                    values=list(map(float,member(curve.CircleParams)))
                    circles.append(dict(edge_index=edge_index,native_center_mm=[v*1000 for v in values[:3]],
                        world_center_mm=world(values[:3]),radius_mm=values[6]*1000))
            cylinders.append(dict(body_index=body_index,face_index=face_index,
                feature_name=str(member(owner.Name)) if owner is not None else None,
                feature_type=str(member(owner.GetTypeName2)) if owner is not None else None,
                native_axis_origin_mm=[v*1000 for v in parameters[:3]],world_axis_origin_mm=world(parameters[:3]),
                native_axis_direction=parameters[3:6],
                world_axis_direction=[sum(parameters[i+3]*transform[i*3+j] for i in range(3)) for j in range(3)],
                radius_mm=parameters[6]*1000,normal_same_as_surface=bool(member(face.FaceInSurfaceSense)),
                circular_trim_edges=circles,
                approximate_native_face_box_mm=[float(v)*1000 for v in member(face.GetBox)]))
    return dict(read_only=bool(member(document.IsOpenedReadOnly)),features=features,cylindrical_faces=cylinders,
                planar_faces=planes,conical_faces=cones,
                exact_world_box_mm=body_bounds_mm(document,transform),volume_mm3=volume_mm3(document),
                approximate_face_boxes_are_diagnostic_only=True,source_saved=False,geometry_modified=False)

def _body_operation(target, tool, operation: int) -> tuple[list, int]:
    """Use official temporary-body Boolean operations without consuming sources."""
    import win32com.client
    # Installed SW2022 sldworks.tlb marks ErrorCode as [out] long*, not
    # [in,out]. The typed pywin32 wrapper returns (bodies, error); passing a
    # VARIANT as its input placeholder incorrectly attempts int(VARIANT).
    result, error = target.Copy().Operations2(operation, tool.Copy())
    # VARIANT SAFEARRAY entries are raw PyIDispatch, unlike scalar object
    # returns. Wrap them before using the official IBody2 members.
    return [win32com.client.Dispatch(body) for body in result or []], int(error)

def build_connected_step_part(sw, group: dict, output: Path) -> tuple[dict, dict]:
    """Unite contacting solids at unchanged world pose; retain ideal sheets.

    Installed SW2022 IBody2.Operations2 uses SWBODYADD=15903 and
    SWBODYINTERSECT=15901. It invalidates its two temporary inputs, hence
    _body_operation always copies. Solid/sheet union is not supported; a grid
    sheet remains a separate zero-thickness body of the same electrode part.
    """
    import pythoncom
    import win32com.client
    from msplatform.adapters.solidworks.import_step_to_solidworks import CLEAN_PART_TEMPLATE, create_transform, document_title, save_native_document
    bodies = []; opened = []
    identity = [1,0,0,0,1,0,0,0,1,0,0,0,1,0,0,0]
    try:
        for row in group['rows']:
            error = win32com.client.VARIANT(pythoncom.VT_BYREF | pythoncom.VT_I4, 0)
            warning = win32com.client.VARIANT(pythoncom.VT_BYREF | pythoncom.VT_I4, 0)
            doc = open_reference_document(sw, row['native'], 1, error, warning)
            if doc is None or error.value:
                raise RuntimeError('Connected source reopen failed: ' + row['name'])
            opened.append(document_title(doc))
            transform = create_transform(sw.GetMathUtility, row.get('project_transform', PROJECT_TRANSFORM))
            for kind in (0,1):
                for source in doc.GetBodies2(kind, False) or []:
                    body = source.Copy()
                    if not body.ApplyTransform(transform):
                        raise RuntimeError('Connected source world transform failed: ' + row['name'])
                    faults=member(body.Check3)
                    if faults is not None and int(member(faults.Count)):
                        raise RuntimeError('Connected source contains invalid native topology: ' + row['name'])
                    bodies.append((row['name'], kind, body))
        intersections = []
        for index, (name, kind, body) in enumerate(bodies):
            for other_name, other_kind, other in bodies[index+1:]:
                # The official API requires the sheet to be the target for
                # sheet/solid intersection. Never infer overlap from boxes.
                target, tool = (body, other) if kind == 1 or other_kind == 0 else (other, body)
                overlap, code = _body_operation(target, tool, 15901)
                if code not in (0,5,6,1040,1067):
                    raise RuntimeError(f'Connected intersection failed: {name}/{other_name}, code={code}')
                volume = sum(float(item.GetMassProperties(1.0)[3])*1e9 for item in overlap if member(item.GetType)==0)
                intersections.append(dict(components=[name,other_name],operation_error=code,volume_mm3=volume))
                if volume > 1e-5:
                    raise RuntimeError('Connected source has true volume overlap: ' + str(intersections[-1]))
        solids = [body for _,kind,body in bodies if kind == 0]
        sheets = [body for _,kind,body in bodies if kind == 1]
        if not solids:
            raise RuntimeError('Connected repair requires its physical frame/solid')
        united = solids[0]
        for body in solids[1:]:
            result, code = _body_operation(united, body, 15903)
            if code or len(result) != 1 or member(result[0].GetType) != 0:
                raise RuntimeError(f'Same-potential solids are not a valid connected union: {group["name"]}, code={code}, bodies={len(result)}')
            united = result[0]
        source_face_count=sum(len(body.GetFaces() or []) for _,kind,body in bodies if kind==0)
        united_face_count=len(united.GetFaces() or [])
        sheet_contacts=[]
        for sheet in sheets:
            edges=united.Copy().GetIntersectionEdges2(sheet.Copy(),False) or []
            if not edges:
                raise RuntimeError('Ideal sheet does not contact its same-potential support')
            sheet_contacts.append(dict(native_intersection_edge_count=len(edges),zero_thickness_retained=True))
        doc = sw.NewDocument(str(CLEAN_PART_TEMPLATE), 1, 0, 0)
        if doc is None:
            raise RuntimeError('Connected part template failed')
        try:
            for body in [united] + sheets:
                feature = doc.CreateFeatureFromBody3(body, member(body.GetType)==1, 1)
                if feature is None:
                    raise RuntimeError('Connected imported body feature failed')
            expected_volume = sum(row['volume_mm3'] for row in group['rows'])
            actual_volume = volume_mm3(doc)
            if abs(actual_volume-expected_volume) > max(1e-5,expected_volume*1e-9):
                raise RuntimeError('Connected union changed physical volume')
            old_bounds = [row['project_box_mm'] for row in group['rows']]
            expected_bounds = [min(box[i] for box in old_bounds) for i in range(3)] + [max(box[i+3] for box in old_bounds) for i in range(3)]
            actual_bounds = body_bounds_mm(doc, identity)
            if max(abs(a-b) for a,b in zip(actual_bounds,expected_bounds,strict=True)) > 1e-5:
                raise RuntimeError('Connected union changed world extrema')
            native = output/(group['name']+'.SLDPRT')
            save_native_document(doc,native)
            samples = save_trimmed_curve_samples(doc,identity,output.parent/'results'/'curves'/'connected'/group['name'],sample_count=2001)
            row = dict(name=group['name'],native=str(native),project_transform=identity,
                project_box_mm=actual_bounds,volume_mm3=actual_volume,solid_count=1,sheet_count=len(sheets),
                trimmed_curve_sample_files=samples)
        finally:
            sw.CloseDoc(document_title(doc))
        return row, dict(source_intersections=intersections,source_components=[name for name,_,_ in bodies],
            solid_count_before=len(solids),solid_count_after=1,ideal_sheet_count=len(sheets),
            source_solid_face_count=source_face_count,united_solid_face_count=united_face_count,
            sheet_support_contacts=sheet_contacts,
            source_volume_mm3=expected_volume,united_volume_mm3=actual_volume,
            external_geometry_operation='official_exact_body_union__no_offset_or_clearance',
            grid_definition='zero_thickness_transparent_sheet__not_solid_or_collision_wall')
    finally:
        for title in dict.fromkeys(opened):
            sw.CloseDoc(title)

def export_parts(parts: list[dict], output: Path, *, smoke: bool=False,reuse: bool=False,exchange_format: str='step',
    inspect_machining_holes: bool=False,omit_holes: bool=False,machining_inventory: dict|None=None,
    electrical_groups: list[dict]|None=None,reuse_native_samples: bool=False) -> dict:
    """Save engineering parts and cold-read the declared neutral format."""
    import pythoncom
    import win32com.client
    from msplatform.adapters.solidworks.installation import resolve_solidworks_2022_root
    from msplatform.adapters.solidworks.import_step_to_solidworks import (
        CLEAN_PART_TEMPLATE,ASSEMBLY_TEMPLATE,document_title,save_native_document)
    install_root=resolve_solidworks_2022_root()
    pythoncom.CoInitialize();sw=None;started=False;rows=[];preferences=None
    try:
        try:sw=win32com.client.GetActiveObject('SldWorks.Application.30')
        except pythoncom.com_error:
            sw=win32com.client.dynamic.Dispatch('SldWorks.Application.30');started=True
        if not started:raise RuntimeError('CAD export requires its own SolidWorks instance; existing session retained unchanged')
        revision=str(member(sw.RevisionNumber))
        if not revision.startswith('30.'):raise RuntimeError('SolidWorks revision 30 required')
        # Same scoped installed-template policy as the shared STEP import bridge.
        preferences=(sw.GetUserPreferenceStringValue(8),sw.GetUserPreferenceStringValue(9),
                     bool(sw.GetUserPreferenceToggle(111)),bool(sw.GetUserPreferenceToggle(691)))
        output.mkdir(parents=True,exist_ok=True)
        api_state=dict(solidworks_revision=revision,original_preferences=dict(default_part_template=preferences[0],
            default_assembly_template=preferences[1],always_use_default_templates=preferences[2],
            enable_3d_interconnect=preferences[3]),preferences_restored=False,
            official_2022_manual=str(install_root/'api/sldworksapi.chm'),
            methods=['FeatureExtrusion2','FeatureCut3','InsertPlanarRefSurface','SaveAs','LoadFile4','GetExtremePoint',
                     'GetInterferences','DocumentVisible','OpenDoc6'],
            gui_counter_reference='https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-getguiresources')
        api_state['solidworks_pid']=int(member(sw.GetProcessID))
        state_path=output.parent/'cad_api_state.json'
        state_path.write_text(json.dumps(api_state,indent=2)+'\n',encoding='utf-8')
        sw.SetUserPreferenceStringValue(8,str(CLEAN_PART_TEMPLATE))
        sw.SetUserPreferenceStringValue(9,str(ASSEMBLY_TEMPLATE))
        # Official LoadFile4: disabled Interconnect + 'r' imports into a new
        # document without an interactive translation dialog. No external links
        # or an unrequested native imported-assembly save are needed for validation.
        sw.SetUserPreferenceToggle(111,True);sw.SetUserPreferenceToggle(691,False)
        sw.Visible=True;output.mkdir(parents=True,exist_ok=True)
        if electrical_groups is not None:
            if any(group.get('connected_contact_repair') for group in electrical_groups):
                api_state['methods'] += ['IBody2.Copy','IBody2.ApplyTransform','IBody2.Check3',
                    'IBody2.Operations2','IBody2.GetIntersectionEdges2','IPartDoc.CreateFeatureFromBody3']
                api_state['connected_contact_official_support']=dict(vendor='SOLIDWORKS',version='2022',reviewed_date='2026-10-14',
                    installed_api=str(install_root/'api/redist/SolidWorks.Interop.sldworks.dll'),
                    installed_constants=str(install_root/'api/redist/SolidWorks.Interop.swconst.dll'),
                    documentation='https://help.solidworks.com/2022/English/api/sldworksapi/SolidWorks.Interop.sldworks~SolidWorks.Interop.sldworks.IBody2.html',
                    coincidence_documentation='https://help.solidworks.com/2022/english/api/sldworksapi/SolidWorks.Interop.sldworks~SolidWorks.Interop.sldworks.IInterferenceDetectionMgr_members.html',
                    original_sources_read_only=True,solid_sheet_boolean_not_supported=True)
                state_path.write_text(json.dumps(api_state,indent=2)+'\n',encoding='utf-8')
            exported=[]; overview_rows=[]
            for group in electrical_groups:
                print('ELECTRICAL_STEP_GROUP='+group['name'],flush=True)
                contact = None
                if group.get('connected_contact_repair'):
                    row, contact = build_connected_step_part(sw,group,output)
                    group['rows'] = [row]
                if group.get('overview_only') and group.get('connected_overview'):
                    group['rows'] = copy.deepcopy(overview_rows)
                for row in group['rows']:
                    if not group.get('overview_only'):
                        row['voltage_v'] = group['voltage_v']
                if group.get('reuse_sealed_exchange'):
                    result = copy.deepcopy(group['reuse_sealed_exchange'])
                    destination = output/(group['name']+'.step')
                    shutil.copy2(result['assembly_exchange'],destination)
                    result['assembly_exchange'] = str(destination)
                    result['unchanged_exchange_reused'] = True
                else:
                    result=save_assembly(sw,group['rows'],output,group['name'],api_state,state_path,'step',electrical_step=True,reuse_native_samples=reuse_native_samples,
                        check_electrical_contacts=bool(group.get('connected_overview')))
                if contact is not None:
                    result['connected_contact_repair_details'] = contact
                # Reused geometry records do not own the new electrical
                # metadata. The frozen target voltage always wins.
                exported.append(result|{k:v for k,v in group.items() if k not in ('rows','reuse_sealed_exchange')})
                if not group.get('overview_only') and not group['optional_boundary_reference']:
                    overview_rows.extend(copy.deepcopy(group['rows']))
            return dict(status='PASS',solidworks_revision=revision,electrical_groups=exported,
                component_count=sum(len(g['parts']) for g in electrical_groups),
                coordinate_frame='global_project_xyz_mm__all_files_same_origin',
                mounting_holes_omitted=True,exchange_format='step',
                step_exchange_tolerance_mm=0.005,volume_deviations_reported_separately=True,
                qualification='engineering_geometry_only__manufacturing_and_simulation_formal_not_granted')
        for spec in (parts[:1] if smoke else parts):
            native=output/(spec['name']+'.SLDPRT')
            step=output/(spec['name']+('.x_t' if exchange_format=='parasolid' else '.step'))
            repair=None
            hole_variant=None;modify_original=omit_holes and spec['geometry_kind']=='original_native_solid'
            if reuse:
                doc,repair=reopen_owned_part(sw,native,allow_detector_property_repair=True,writable=modify_original)
            else:doc=sw.NewDocument(str(CLEAN_PART_TEMPLATE),1,0,0)
            if doc is None:raise RuntimeError('Clean part template failed')
            print('CAD_PART='+spec['name'],flush=True)
            try:
                if inspect_machining_holes:
                    observed=machining_feature_inventory(doc,spec.get('project_transform',PROJECT_TRANSFORM))
                    if not observed['read_only']:raise RuntimeError('Machining inventory requires read-only owned copies')
                    rows.append(dict(name=spec['name'],native=str(native),project_transform=spec['project_transform'],**observed))
                    continue
                if modify_original:
                    if Path(str(member(doc.GetPathName))).resolve()!=native.resolve() or member(doc.IsOpenedReadOnly):
                        raise RuntimeError('Hole suppression requires this new owned writable copy')
                    hole_variant=omit_mounting_holes(doc,spec,(machining_inventory or {}).get(spec['name']))
                if not reuse:
                    if spec['geometry_kind']=='reference_sheet':build_sheet(doc,spec['solids'][0]['box_mm'])
                    else:
                        for op in spec['solids']:build_operation(doc,op,False)
                        for op in spec['cuts']:build_operation(doc,op,True)
                    _=member(doc.EditRebuild3);doc.ClearSelection2(True)
                modified_holes=modify_original and not hole_variant['reused_saved_no_hole_geometry']
                ns=save_native_document(doc,native) if not reuse or repair or modified_holes else (0,0)
                ss=save_exchange_document(sw,doc,step) if exchange_format=='parasolid' or not reuse or spec.get('original_native') else (0,0)
                transform=spec.get('project_transform',PROJECT_TRANSFORM)
                box=body_bounds_mm(doc,transform)
                if ns[0] or ss[0]:raise RuntimeError('Part save error')
                if spec['geometry_kind']=='original_native_solid':
                    local=body_bounds_mm(doc,[1,0,0,0,1,0,0,0,1,0,0,0,1,0,0,0])
                    if max(abs(a-b) for a,b in zip(local,spec['original_exact_local_box_mm'],strict=True))>1e-5:
                        raise RuntimeError('Original native exact dimensions changed')
                elif max(abs(a-b) for a,b in zip(box,expected_bounds_mm(spec),strict=True))>1e-5:
                    raise RuntimeError('Native dimensions/pose differ from frozen geometry')
                volume=volume_mm3(doc)
                counts=dict(solid_count=len(doc.GetBodies2(0,False) or []),sheet_count=len(doc.GetBodies2(1,False) or []))
                expected_counts=dict(solid_count=int(spec['geometry_kind']!='reference_sheet'),sheet_count=int(spec['geometry_kind']=='reference_sheet'))
                if counts!=expected_counts:raise RuntimeError('Native body topology differs: '+spec['name'])
                reference_volume=hole_variant['reference_volume_mm3'] if hole_variant else spec.get('original_volume_mm3')
                if spec['geometry_kind']=='original_native_solid' and abs(volume-reference_volume)>max(1e-5,volume*1e-9):
                    raise RuntimeError('Original native solid volume changed')
                if spec['group']=='mirror' and spec['cuts']:
                    # Each resolved mirror box contains one rectangular through-slot.
                    outer=spec['solids'][0];hole=spec['cuts'][0]
                    o=outer['polygon_yz_mm'];h=hole['polygon_yz_mm']
                    expected=(outer['x'][1]-outer['x'][0])*(o[2][0]-o[0][0])*(o[2][1]-o[0][1])
                    expected-=(hole['x'][1]-hole['x'][0])*(h[2][0]-h[0][0])*(o[2][1]-o[0][1])
                    if abs(volume-expected)>max(1e-5,expected*1e-9):raise RuntimeError('Mirror through-slot volume differs')
                rows.append(dict(name=spec['name'],native=str(native),exchange=str(step),exchange_format=exchange_format,project_box_mm=box,
                                 native_save=list(ns) if not reuse or repair or modified_holes else None,
                                 exchange_save=list(ss) if exchange_format=='parasolid' or not reuse or spec.get('original_native') else None,volume_mm3=volume,
                                 reused_saved_part=reuse,custom_property_repair=repair,project_transform=transform,
                                 original_native_source=spec.get('original_native'),curve_matches=spec.get('original_curve_matches'),
                                 machining_hole_variant=hole_variant,**counts))
            finally:sw.CloseDoc(document_title(doc))
            if hole_variant:
                reopened,_=reopen_owned_part(sw,native)
                try:
                    if abs(volume_mm3(reopened)-volume)>max(1e-5,volume*1e-9):raise RuntimeError('Cold native no-hole reference volume changed')
                    if max(abs(a-b) for a,b in zip(body_bounds_mm(reopened,transform),box,strict=True))>1e-5:
                        raise RuntimeError('Cold native no-hole dimensions changed')
                    rows[-1]['machining_hole_variant']['native_cold_curve_validation']=verify_preserved_bspline_edges(
                        inspect_bspline_edges(reopened),spec['original_body_bspline_edges'])
                    cold=machining_feature_inventory(reopened,transform)
                    if cold['cylindrical_faces'] or cold['conical_faces']:raise RuntimeError('Cold native retains holes')
                    hole_variant['native_cold_remaining_circular_faces']=0
                finally:sw.CloseDoc(document_title(reopened))
            error=win32com.client.VARIANT(pythoncom.VT_BYREF|pythoncom.VT_I4,0)
            null=win32com.client.VARIANT(pythoncom.VT_DISPATCH,None)
            reloaded=sw.LoadFile4(str(step),'r',null,error)
            if reloaded is None or error.value:raise RuntimeError('Neutral CAD reload failed: '+exchange_format)
            try:
                if counts!=dict(solid_count=len(reloaded.GetBodies2(0,False) or []),sheet_count=len(reloaded.GetBodies2(1,False) or [])):
                    raise RuntimeError('Neutral CAD body topology changed')
                box2=body_bounds_mm(reloaded,transform);rows[-1]['exchange_reload_box_mm']=box2
                if max(abs(a-b) for a,b in zip(box,box2,strict=True))>1e-5:raise RuntimeError('Neutral CAD bounds changed >10 nm')
                vol2=volume_mm3(reloaded);rows[-1]['exchange_reload_volume_mm3']=vol2
                if abs(volume-vol2)>max(1e-5,volume*1e-9):raise RuntimeError('Neutral CAD volume changed')
                if hole_variant:
                    rows[-1]['machining_hole_variant']['exchange_cold_curve_validation']=verify_preserved_bspline_edges(
                        inspect_bspline_edges(reloaded),spec['original_body_bspline_edges'])
                    cold=machining_feature_inventory(reloaded,transform)
                    if cold['cylindrical_faces'] or cold['conical_faces']:raise RuntimeError('Cold exchange retains holes')
                    hole_variant['exchange_cold_remaining_circular_faces']=0
            finally:sw.CloseDoc(document_title(reloaded))
            # Redirection may be lost with an externally killed stdout host.
            # This diagnostic count is written only after real cold-read gates;
            # complete delivery still requires cad_validation and the manifest.
            api_state['cold_part_roundtrip_count']=len(rows)
            api_state['last_verified_part']=spec['name']
            state_path.write_text(json.dumps(api_state,indent=2)+'\n',encoding='utf-8')
        if inspect_machining_holes:
            return dict(status='PASS',solidworks_revision=revision,parts=rows,component_count=len(rows),
                qualification='read_only_machining_feature_inventory__not_modified_cad',
                scope='exact_original_native_feature_and_cylinder_loci__no_hole_removal_or_delivery')
        if smoke:
            return dict(status='PASS',solidworks_revision=revision,parts=rows,component_count=len(rows),
                        scope='single_part_cold_roundtrip',exchange_format=exchange_format,subassemblies=[],
                        qualification='single_part_smoke_only__complete_delivery_not_granted')
        full=save_assembly(sw,rows,output,'mrtof_assembly',api_state,state_path,exchange_format)
        groups={}
        if not smoke:
            for spec,row in zip(parts,rows,strict=True):
                if spec['name'].startswith('oa_'):group='oa'
                elif spec['group']=='mirror' or spec['name'].startswith('mirror_'):group='mirror'
                elif spec['group']=='stripe' or spec['name']=='central_ion_foil_ground':group='stripe_and_central_ground'
                elif spec['name'].startswith(('p1_','p2_')):group='prisms_and_shields'
                elif spec['group']=='detector':group='detector'
                else:group='reference'
                groups.setdefault(group,[]).append(row)
        subassemblies=[save_assembly(sw,group_rows,output,'assembly_'+name,api_state,state_path,exchange_format) for name,group_rows in groups.items()]
        return dict(status='PASS',solidworks_revision=revision,parts=rows,**full,subassemblies=subassemblies,
                    mounting_holes_omitted=omit_holes,
                    qualification='engineering_geometry_only__manufacturing_and_simulation_formal_not_granted')
    finally:
        if sw is not None and preferences is not None:
            sw.DocumentVisible(True,1)
            api_state['part_document_visible_restored_true']=True
            sw.SetUserPreferenceStringValue(8,str(preferences[0]))
            sw.SetUserPreferenceStringValue(9,str(preferences[1]))
            sw.SetUserPreferenceToggle(111,preferences[2]);sw.SetUserPreferenceToggle(691,preferences[3])
            restored=(sw.GetUserPreferenceStringValue(8),sw.GetUserPreferenceStringValue(9),
                      bool(sw.GetUserPreferenceToggle(111)),bool(sw.GetUserPreferenceToggle(691)))
            api_state['restored_preferences_equal_original']=restored==preferences
            api_state['preferences_restored']=restored==preferences
            state_path.write_text(json.dumps(api_state,indent=2)+'\n',encoding='utf-8')
            if restored!=preferences:raise RuntimeError('CAD import preferences not restored')
        if sw is not None and started:
            document=member(sw.GetFirstDocument);foreign=[]
            while document is not None:
                foreign.append(str(member(document.GetPathName)) or document_title(document))
                document=member(document.GetNext)
            if preferences is not None:
                api_state['remaining_documents_retained']=foreign
                api_state['owned_process_exited']=not foreign
                state_path.write_text(json.dumps(api_state,indent=2)+'\n',encoding='utf-8')
            if not foreign:sw.ExitApp()
        pythoncom.CoUninitialize()
