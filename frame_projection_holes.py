"""Test independently dimensioned side-view holes against material in a reopened STEP host."""
from collections import defaultdict

from frame_drawing_drills import _matches


def _material(shape, center, radial, span):
    import Part
    return shape.common(Part.makeLine(center, center+radial*span)).Length


def _cylindrical_witness(shape, center, radial, radius, tolerance):
    """Only an internal face on the measured ray can attest to the bore diameter."""
    found=[]
    for face in shape.Faces:
        surf=face.Surface
        if surf.TypeId!="Part::GeomCylinder" or abs(surf.Axis.dot(radial))<.9999:
            continue
        u0,u1,v0,v1=face.ParameterRange
        u,v=(u0+u1)/2,(v0+v1)/2
        q=face.valueAt(u,v)
        outward=q-surf.Center
        outward=outward-surf.Axis*outward.dot(surf.Axis)
        if face.normalAt(u,v).dot(outward)>=0:
            continue
        offset=(surf.Center-center).cross(radial).Length
        if offset<=tolerance and radius*.5<=surf.Radius<=radius*1.5:
            found.append({"diameter_mm":round(2*surf.Radius,5),"axis_offset_mm":round(offset,5),
                          "diameter_matches":abs(surf.Radius-radius)<=tolerance/2,
                          "side":"positive_y" if (face.CenterOfMass-center).dot(radial)>0 else "negative_y"})
    return found


def _other_material(objects,host,point):
    import FreeCAD as App
    from Part import makeLine
    hits=[]
    for obj in objects:
        if obj is host:
            continue
        shape=obj.Shape
        box=shape.BoundBox
        if box.XMin<=point.x<=box.XMax and box.ZMin<=point.z<=box.ZMax:
            line=makeLine(App.Vector(point.x,box.YMin-1,point.z),App.Vector(point.x,box.YMax+1,point.z))
            if shape.common(line).Length>1e-4:
                hits.append(obj.Label)
    return hits


def _at_station(objects,center,axis,outer,inner):
    """Require an actual coaxial pair of cylindrical walls spanning the marked station."""
    candidates=[]
    tol=max(.03,min(.12,(outer-inner)*.1))
    for obj in objects:
        radii=set()
        for face in obj.Shape.Faces:
            surf=face.Surface
            if surf.TypeId!="Part::GeomCylinder" or abs(surf.Axis.dot(axis))<.9999:
                continue
            if (center-surf.Center).cross(surf.Axis).Length>tol:
                continue
            _,_,low,high=face.ParameterRange
            if not low-tol<=(center-surf.Center).dot(surf.Axis)<=high+tol:
                continue
            if abs(surf.Radius-outer)<=tol:
                radii.add("outer")
            if abs(surf.Radius-inner)<=tol:
                radii.add("inner")
        if len(radii)==2:
            candidates.append(obj)
    return candidates


def _probe_host(shape,center,axis,radius,outer,inner):
    import FreeCAD as App
    y=App.Vector(0.,1.,0.)
    normal=axis.cross(y)
    span=outer+max(.5,radius)
    locations=[(0.,0.),(.55,0.),(-.55,0.),(0.,.55),(0.,-.55),(1.6,0.),(-1.6,0.)]
    probes={}
    for sign,side in ((1,"positive_y"),(-1,"negative_y")):
        probes[side]=[_material(shape,center+radius*(a*axis+b*normal),sign*y,span) for a,b in locations]
    tol=max(1e-4,min(.04,(outer-inner)*.05,radius*.03))
    wall_threshold=max(tol*2,(outer-inner)*.3)
    opened=[side for side,v in probes.items() if max(v[:5])<=tol and min(v[5:])>wall_threshold]
    plugged=[side for side,v in probes.items() if min(v)>wall_threshold]
    diameters=_cylindrical_witness(shape,center,y,radius,max(.04,min(.12,radius*.025)))
    result={"entry_sides_open_to_lumen":opened,"sides_with_material_across_pilot":plugged,
            "cylindrical_witnesses":diameters,"probe_offsets_in_radii_axial_transverse":locations,
            "crossed_material_mm":{side:[round(length,4) for length in v] for side,v in probes.items()}}
    return result


def audit_projection_holes(dxf,side,sections,objects):
    """Read source hole symbols even when none were chosen in the signed machining proposal."""
    import FreeCAD as App
    import Part
    checks=[]
    pending={}
    try:
        candidates=_matches(dxf,side,sections,unresolved_marks=pending)
    except ValueError as exc:
        return [{"id":"projection-hole-registration","label":"加工孔侧视配准","handles":[],
                 "status":"unresolved","reason":str(exc)}]
    groups=defaultdict(list)
    owners=defaultdict(set)
    for view,face,mark in candidates:
        if view["host"] in ("base-seat","base-head"):
            groups[(view["host"],mark["proposal"]["bore"])].append((view,face,mark))
            owners[mark["proposal"]["bore"]].add(view["host"])
            pending.pop((view["host"],mark["proposal"]["callout"]),None)
    scale=side.get("drawing_unit_to_mm",1.)
    def local(pos):
        return [round((raw-orig)*sign*scale,4) for raw,orig,sign in
                zip(pos,side["origin_drawing_xy"],(side["x_sign"],side.get("z_sign",1)))]
    for (key,callout),symbol in pending.items():
        checks.append({"id":f"projection-hole-mark-{key}-{callout}","label":"侧视螺孔标记待配准",
                       "handles":[callout,*symbol["circles"]],"status":"unresolved","host":key,
                       "expected":{"center_xz_mm":local(symbol["center_xy"]),"source_marking":symbol["marking"],
                                   "possible_pilot_diameters_mm":list(symbol["circles"].values())},
                       "reason":"管身投影内有螺孔标记，尚无唯一的底孔、同心符号和端面尺寸对应。"})
    for (key,bore),rows in groups.items():
        view,face,mark=rows[0]
        refs=mark["source_refs"]
        pos=mark["registration"]["bore_xy"]
        x,z=local(pos)
        diameter=mark["bore_diameter_mm"]
        expected={"center_xz_mm":[round(x,4),round(z,4)],"bore_mm":diameter,
                  "station_from_registered_end_mm":mark["axial_from_end_mm"],"source_marking":mark["marking"]}
        if "nominal_thread_mm" in mark:
            expected["nominal_thread_mm"]=mark["nominal_thread_mm"]
        label={"base-seat":"座管","base-head":"头管"}[key]+" · 原图孔与 STEP 两侧壁"
        check={"id":f"projection-hole-{key}-{bore}","label":label,"handles":list(dict.fromkeys(r["handle"] for r in refs)),
               "source_refs":refs,"host":key,"expected":expected,"status":"unresolved",
               "scope":"侧视孔位与底孔材料。螺纹牙型、进刀侧和深度需另有图证。"}
        checks.append(check)
        center=App.Vector(x,0.,z); axis=App.Vector(*view["axis"])
        outer,inner=view["od"]/2,view["ident"]/2
        hosts=_at_station(objects,center,axis,outer,inner)
        if len(rows)!=1 or len(hosts)!=1 or len(owners[bore])!=1:
            check["reason"]="孔的标注、端面或实际宿主不唯一，无法归属两侧壁。"
            continue
        host,=hosts
        rule=mark["source_constraints"]["entry_face"]
        try:
            measured=_probe_host(host.Shape,center,axis,diameter/2,outer,inner)
            occluders=_other_material(objects,host,center)
        except (Part.OCCError,RuntimeError,ValueError):
            check["reason"]="实体在此侧视站位的材料交线未能稳定计算。"
            continue
        check["measured"]={**measured,"component":host.Label,"other_components_on_view_ray":occluders}
        opened=measured["entry_sides_open_to_lumen"]
        blocked=measured["sides_with_material_across_pilot"]
        if rule["status"] in ("unsupported","conflict"):
            check["reason"]="本图进刀方向的依据冲突，材料探测已单独记录。"
        elif opened and all(any(w["side"]==hand and w["diameter_matches"] for w in measured["cylindrical_witnesses"])
                            for hand in opened):
            check.update(status="matched",reason="在所标位置实测到底孔直径，孔口至内腔无材料且周边有壁。")
        elif occluders:
            check["reason"]="其他实体也投到该圆心。单幅侧视不足以确定图示孔的宿主，已分列宿主管壁和重叠件。"
        elif measured["cylindrical_witnesses"]:
            check["reason"]="同轴内圆柱已检出，实测直径或开口至内腔未能完全核实。"
            if not any(w["diameter_matches"] for w in measured["cylindrical_witnesses"]):
                check.update(status="mismatch",reason="实测同轴孔的直径与原图底孔直径不符。")
        elif len(blocked)==2 and "nominal_thread_mm" in mark:
            check.update(status="missing",reason="原图有定位尺寸及螺纹孔符号，实际宿主的两个侧壁在孔心和底孔内四个位置仍有材料。")
        else:
            check["reason"]="射线材料、圆柱面或标注不足以证明该底孔的直径及开口，应核查局部剖面与加工注记。"
        if check["status"]=="missing":
            check["repair_refs"]=mark["proposal"]
            check["next_action"]=("复核所列原图标记；在 submit_frame_plan 的 radial_drills 中可引用 "
                                  +", ".join(f"{k}={v}" for k,v in mark["proposal"].items())
                                  +"。图面未注明进刀侧时应记录假设或暂缓，修订后回读同一站位。")
    return checks
