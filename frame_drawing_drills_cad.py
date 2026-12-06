"""Build a pilot through one cylindrical wall, then measure the reopened analytic B-rep."""


def _geometry(spec,params=None):
    import FreeCAD as App
    params=params or {}
    key=spec["host_key"].removeprefix("base-")
    length=params.get({"bb":"bb_width","head":"head_length","seat":"seat_length"}[key],spec["nominal_length_mm"])
    od=params.get(key+"_od",spec["nominal_od_mm"])
    ident=params.get(key+"_id",spec["nominal_id_mm"])
    if key=="seat" and "seat_wall" in params:
        ident=od-2*params["seat_wall"]
    station=spec["station_mm"];diameter=spec["diameter_mm"]
    if not 0<diameter<ident<od or not diameter/2<station<length-diameter/2:
        raise ValueError("新的宿主尺寸无法容纳原图标注的单壁径向孔。")
    start=App.Vector(*spec["start"]);axis=App.Vector(*spec["axis"]);radial=App.Vector(*spec["radial"])
    if key=="bb":
        center=start+axis*(spec["reference_sign"]*(length/2-station))
    else:
        center=start+axis*(station if spec["reference_end"]==0 else length-station)
    return center,radial,axis,od/2,ident/2,diameter


def apply_drill(shape,spec,params=None):
    import Part
    center,radial,_,outer,_,diameter=_geometry(spec,params)
    # Stop within the known lumen. Nothing in this model cuts a hole in the far wall.
    length=outer+max(.5,diameter*.1)
    cutter=Part.makeCylinder(diameter/2,length,center+radial*length,-radial)
    result=shape.cut(cutter)
    if result.isNull() or not result.isValid() or len(result.Solids)!=len(shape.Solids) or shape.Volume-result.Volume<1.e-5:
        raise ValueError("所选钻孔没有切到宿主的单边管壁，请核对投影、端面和安装站位。")
    return result


def measure_drill(shape,spec,index,params=None):
    center,radial,host_axis,outer,inner,diameter=_geometry(spec,params)
    cylinders=[]
    tol=.08
    for f in shape.Faces:
        surface=f.Surface
        if surface.TypeId!="Part::GeomCylinder" or abs(surface.Axis.dot(radial))<.9999:
            continue
        u0,u1,v0,v1=f.ParameterRange
        u=(u0+u1)/2;v=(v0+v1)/2
        pt=f.valueAt(u,v); pt_local=pt-surface.Center
        if f.normalAt(u,v).dot(pt_local-surface.Axis*pt_local.dot(surface.Axis))>=0:
            continue
        offset=(surface.Center-center).cross(radial).Length
        axial=(f.CenterOfMass-center).dot(radial)
        if offset>max(2.,.5*diameter) or axial<0 or abs(2*surface.Radius-diameter)>max(1.,.3*diameter):
            continue
        forward=(-spec["reference_sign"] if spec["host_key"]=="base-bb" else (1 if spec["reference_end"]==0 else -1))
        station=spec["station_mm"]+forward*(surface.Center-center).dot(host_axis)
        cylinders.append((abs(2*surface.Radius-diameter)+offset,2*surface.Radius,offset,station))
    wall=(outer+inner)/2
    def material(p):
        return bool(shape.isInside(p,1.e-6,False))
    # Cylinder normals and interior points at distinct depths discriminate a hole from
    # a painted circle, a boss, and a blind spot. The opposite wall is sampled separately.
    near_samples=[center+radial*(inner+t*(outer-inner)) for t in (.1,.5,.9)]
    _,actual,offset,station=min(cylinders,default=(None,None,None,None))
    def check(suffix,target,measured,unit):
        return {"field":f"drill_{index}_{suffix}","expected":target,"measured":None if measured is None else round(measured,6),
                "unit":unit,"passed":measured is not None and abs(target-measured)<=(tol if unit=="mm" else 0)}
    return [check("pilot_diameter",diameter,actual,"mm"),check("axis_offset",0.,offset,"mm"),
            check("station_from_end",spec["station_mm"],station,"mm"),
            check("open_to_lumen",3,sum(not material(p) for p in near_samples),"samples"),
            check("opposite_wall_intact",1,int(material(center-radial*wall)),"samples")]


def audit_drills(dxf,side,sections,proposals,objects):
    """Re-read the engineering drawing, pairing its registered host with the actual STEP component."""
    from frame_drawing_drills import resolve_drills
    output=[]
    if not proposals:
        return output
    shapes=objects if isinstance(objects,dict) else {o.Label:o.Shape for o in objects if hasattr(o,"Shape")}
    objects_by_name={k:getattr(v,"Shape",v) for k,v in shapes.items()}
    for index,p in enumerate(proposals,1):
        uid=f"drill-{index}"
        try:
            # Read the original source direction even for a previously signed contrary plan.
            spec,=resolve_drills(dxf,side,sections,[p],enforce_direction=False)
        except (ValueError,KeyError) as exc:
            output.append({"id":uid,"label":"单壁径向孔","status":"unresolved","reason":str(exc),"handles":[]})
            continue
        rules=spec["source_constraints"]
        common={"label":spec["name"],"handles":spec["handles"],"source_refs":spec["source_refs"],"source_constraints":rules}
        if any(r["status"] in ("conflict","unsupported") for r in rules.values()):
            output.append(dict(id=uid,**common,status="unresolved",reason=spec["selection_conflict"]))
            continue
        sh=objects_by_name.get(spec["host"])
        if sh is None:
            output.append(dict(id=uid,**common,status="missing",reason="重开 STEP 未找到指定宿主。"))
            continue
        checks=measure_drill(sh,spec,index)
        passed=all(c["passed"] for c in checks)
        status="matched" if passed else ("missing" if checks[0]["measured"] is None else "mismatch")
        measured={"component":spec["host"],"checks":checks}
        if checks[0]["measured"] is not None:
            measured["diameter_mm"]=checks[0]["measured"]
        expected={"pilot_diameter_mm":spec["diameter_mm"],"axial_station_from_end_mm":spec["station_mm"]}
        entry=rules["entry_face"]
        reason="原图孔径、站位和单壁开口在 STEP 中吻合。" if passed else "STEP 上的孔壁、站位或开口与原图不符。"
        if entry["status"]=="source":
            expected["physical_face"]=entry["physical_face"]
            if passed:
                measured["physical_face"]=entry["physical_face"]
            else:
                reversed_checks=measure_drill(sh,{**spec,"radial":[-x for x in spec["radial"]]},index)
                if all(c["passed"] for c in reversed_checks):
                    status="mismatch"
                    measured["physical_face"]="BOTTOM" if entry["physical_face"]=="TOP" else "TOP"
                    measured["opposite_face_checks"]=reversed_checks
                    reason=f"原图指定 {entry['physical_face']}，重开 STEP 实测孔仅从 {measured['physical_face']} 进入。"
        output.append(dict(id=uid,**common,status=status,expected=expected,measured=measured,reason=reason))
        output.append(dict(id=uid+"-process",label="钻孔方向及加工范围",handles=spec["handles"],
                           status="unresolved",reason=" ".join(spec["assumptions"]),source_constraints=rules))
    return output
