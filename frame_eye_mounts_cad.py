"""Construct drawing-traced clevis plates and inspect their reopened end faces."""
import math

import FreeCAD as App
import Part

from frame_profile_extrusions_cad import make_profile, _wire, _curve_gap


def plate_pairs(plan):
    mounts=(item for item in plan.get("fittings",[]) if item["kind"]=="eye_mount_plate")
    for index,item in enumerate(mounts,1):
        yield index,item,f"eye_mount_{index}_thickness"


def _blanks(item,thickness,index,plan):
    left_sign=1 if plan.get("side",{}).get("lateral_axis")=="positive_y_rider_left" else -1
    for sign,hand in ((left_sign,"L"),(-left_sign,"R")):
        y=sign*item["span_mm"]/2
        target={**item,"y_min_mm":min(y,y+sign*thickness),"y_max_mm":max(y,y+sign*thickness)}
        yield f"Eye mount {index} {hand}",target


def _foot_shape(item,index,params,shapes):
    foot=item["backing_foot"]
    host=shapes.get(foot["host"])
    if host is None:
        raise ValueError("图示底脚的宿主未生成。")
    span=params.get(f"eye_mount_{index}_foot_span",item["span_mm"])
    if span<item["span_mm"]-.01:
        raise ValueError("底脚跨宽小于耳板内开档，不能接到两侧耳板。")
    points=foot["corners_xz"]
    profile=dict(name="耳板底脚",outer=[dict(start=a,end=b) for a,b in zip(points,points[1:]+points[:1])],
                 holes=[],y_min_mm=-span/2,y_max_mm=span/2)
    blank=make_profile(profile)
    axis=App.Vector(foot["axis"][0],0,foot["axis"][1])
    base=App.Vector(foot["base"][0],0,foot["base"][1])
    radius=foot["host_radius_mm"]
    def agrees(f):
        s=f.Surface
        if s.TypeId!="Part::GeomCylinder" or abs(s.Axis.dot(axis))<.99999 or abs(s.Radius-radius)>.06:
            return False
        delta=s.Center-base
        return (delta-axis*delta.dot(axis)).Length<.06
    if not any(agrees(f) for f in host.Faces):
        raise ValueError("底脚参考圆与实建宿主管的实际外圆不一致。")
    envelope=Part.makeCylinder(radius,foot["length_mm"]+2,base-axis,axis)
    shape=blank.cut(envelope).removeSplitter()
    for name,plate in shapes.items():
        if name in (f"Eye mount {index} L",f"Eye mount {index} R") and span>item["span_mm"]+.001:
            shape=shape.cut(plate)
    if shape.isNull() or len(shape.Solids)!=1 or not shape.isValid():
        raise ValueError("带圆面贴合的耳板底脚未形成单件。")
    for n in (foot["host"],f"Eye mount {index} L",f"Eye mount {index} R"):
        s=shapes[n]
        if shape.distToShape(s)[0]>.1 or sum(piece.Volume for piece in shape.common(s).Solids)>.001:
            raise ValueError(f"耳板底脚与 {n} 接口存在间隙或材料重叠。")
    return shape


def make_mounts(plan,params,parts,notes):
    result=[]
    for index,item,key in plate_pairs(plan):
        for name,target in _blanks(item,params.get(key,item["thickness_mm"]),index,plan):
            plate=make_profile(target)
            # Only cope real, overlapping host material. A projected overlap
            # or a nearby component may never move a plate or grow a support.
            for label,host in parts:
                if not plate.BoundBox.intersect(host.BoundBox):
                    continue
                common=plate.common(host)
                if common.isNull() or not common.Solids or common.Volume<1.e-5:
                    continue
                cut=plate.cut(host)
                fragments=sorted(cut.Solids,key=lambda s:s.Volume,reverse=True)
                if not fragments or fragments[0].Volume<.6*plate.Volume:
                    raise ValueError(f"{name} 与 {label} 的实体干涉过大，须复查原图连接或横向位置。")
                plate=fragments[0].removeSplitter()
                notes.append(f"{name} 依实际相交的 {label} 实体扣除重合材料。")
            if not plate.isValid() or len(plate.Solids)!=1:
                raise ValueError(f"{name} 修剪后不是单一有效耳板。")
            result.append((name,plate))
        notes.extend(item["assumptions"])
        if "backing_foot" in item:
            result.append((f"Eye mount {index} backing foot",_foot_shape(item,index,params,dict([*parts,*result]))))
    return result


def measure_mounts(plan,params,shapes):
    checks=[]
    def record(name,target,value,tol,unit="mm"):
        checks.append(dict(field=name,expected=round(target,5),measured=None if value is None else round(value,5),
                           unit=unit,passed=value is not None and abs(target-value)<=tol))
    for index,item,key in plate_pairs(plan):
        cx,cz=item["center_xz"]
        for name,spec in _blanks(item,params.get(key,item["thickness_mm"]),index,plan):
            shape=shapes[name]
            bores=[f for f in shape.Faces if f.Surface.TypeId=="Part::GeomCylinder"
                   and abs(f.Surface.Axis.y)>.99999
                   and math.hypot(f.Surface.Center.x-cx,f.Surface.Center.z-cz)<.05]
            radius=item["bore_mm"]/2
            hit=min(bores,key=lambda f:abs(f.Surface.Radius-radius),default=None)
            record(name+" bore",2*radius,2*hit.Surface.Radius if hit else None,.03)
            if hit:
                record(name+" hole center X",cx,hit.Surface.Center.x,.03)
                record(name+" hole center Z",cz,hit.Surface.Center.z,.03)
            for end,position in (("min",spec["y_min_mm"]),("max",spec["y_max_mm"])):
                real=[f for f in shape.Faces if f.Surface.TypeId=="Part::GeomPlane"
                      and abs(f.Surface.Axis.y)>.99999 and abs(f.CenterOfMass.y-position)<.05]
                record(name+" transverse "+end,position,real[0].CenterOfMass.y if real else None,.03)
                # An analytic wire on a real end face must match each source
                # aperture (both size and location); a count or area cannot prove it.
                loops=[w for f in real for w in f.Wires if not w.isSame(f.OuterWire)]
                for j,edges in enumerate(item["holes"],1):
                    want=_wire(edges,position)
                    candidates=[w for w in loops if (w.BoundBox.Center-want.BoundBox.Center).Length<.2]
                    gap=min((_curve_gap(w,want) for w in candidates),default=None)
                    record(f"{name} {end} aperture {j} contour gap",0.,gap,.08)
        if "backing_foot" in item:
            foot=shapes[f"Eye mount {index} backing foot"]
            for n in (item["backing_foot"]["host"],f"Eye mount {index} L",f"Eye mount {index} R"):
                s=shapes[n]
                record(f"Eye mount {index} foot gap to {n}",0.,foot.distToShape(s)[0],.1)
                record(f"Eye mount {index} foot intersecting {n}",0.,sum(p.Volume for p in foot.common(s).Solids),.001,"mm3")
    return checks


def _mount_interface(item,objects,plates,side):
    labels={"Head tube","Bottom bracket","Seat tube","Dropout L","Dropout R"}
    for i,m in enumerate(side.get("members",[]),1):
        prefix=f"{i:02d} "+m["name"]
        labels.update((prefix+" L",prefix+" R") if m["role"] in ("seatstay","chainstay") else (prefix,))
    hosts=[o for o in objects if o.Label in labels]
    nearest=[]
    def box_distance(a,b):
        return sum(max(0.,getattr(a,k+"Min")-getattr(b,k+"Max"),getattr(b,k+"Min")-getattr(a,k+"Max"))**2
                   for k in "XYZ")**.5
    for plate in plates:
        found=None
        for o in sorted(hosts,key=lambda h:box_distance(h.Shape.BoundBox,plate.Shape.BoundBox)):
            if found and box_distance(o.Shape.BoundBox,plate.Shape.BoundBox)>found[0]+.01:
                break
            gap=plate.Shape.distToShape(o.Shape)[0]
            if found is None or gap<found[0]:
                found=(gap,o.Label)
        nearest.append({"plate":plate.Label,"frame_member":found[1],"gap_mm":round(found[0],5)} if found else None)
    result={"nearest_frame_members":nearest,"basis":"仅检查原图主体管件、五通和叉片。避震器、弹簧、对侧耳板不作为车架支撑。"}
    if any(not v for v in nearest):
        return "unresolved",result
    foot=item.get("backing_foot")
    if not foot:
        if any(v["gap_mm"]>.1 for v in nearest):
            result["reason"]="耳板与已识别车架主体分离，缺少可核验的中间支脚。"
            return "unresolved",result
        return "matched",result
    ref=next((o for o in hosts if o.Label==foot["host"]),None)
    if ref is None:
        return "unresolved",result
    axis=App.Vector(foot["axis"][0],0,foot["axis"][1]); base=App.Vector(foot["base"][0],0,foot["base"][1])
    expected=[p.Shape for p in plates]+[ref.Shape];possible=[]
    for obj in objects:
        if obj is ref or obj in plates or obj in hosts:
            continue
        s=obj.Shape
        if s.BoundBox.YMin>-item["span_mm"]/2+.1 or s.BoundBox.YMax<item["span_mm"]/2-.1:
            continue
        has_seat=False
        for f in s.Faces:
            surf=f.Surface
            if surf.TypeId!="Part::GeomCylinder" or abs(surf.Axis.dot(axis))<.99999 or abs(surf.Radius-foot["host_radius_mm"])>.06:
                continue
            v=surf.Center-base
            has_seat=(v-axis*v.dot(axis)).Length<.06
            if has_seat:break
        if has_seat:
            interfaces=[dict(gap_mm=round(s.distToShape(part)[0],5),
                             common_mm3=round(sum(k.Volume for k in s.common(part).Solids),5)) for part in expected]
            possible.append(dict(component=obj.Label,interfaces=interfaces))
    result["backing_foot"]={"candidates":possible,"source_handles":foot["handles"],"frame_host":ref.Label,
                            "cross_section_basis":"底脚侧影有图证。两耳间的跨接和横截面为推定。"}
    if len(possible)>1:return "unresolved",result
    if not possible:return "missing",result
    return ("matched" if all(v["gap_mm"]<=.1 and v["common_mm3"]<=.001 for v in possible[0]["interfaces"]) else "mismatch"),result


def audit_mount(item,objects,side=None):
    """Locate mount holes by their line in space, disregarding STEP component names."""
    cx,cz=item["center_xz"]
    evidence=[];plates=[]
    for sign in (-1,1):
        y=sign*item["span_mm"]/2
        candidates=[]
        for obj in objects:
            box=obj.Shape.BoundBox
            if not (box.XMin<=cx<=box.XMax and box.ZMin<=cz<=box.ZMax and box.YMin-.1<=y<=box.YMax+.1):
                continue
            # An eye pressed against the inside face is not its supporting ear.
            if (box.YMax if sign>0 else -box.YMin)<abs(y)+.15:
                continue
            # A long eye link spans both stations and can also have an annular
            # face here. Require this independent mount's finite bore, not the
            # coincident axis or the bounding box of the whole moving unit.
            bores=[f for f in obj.Shape.Faces if f.Surface.TypeId=="Part::GeomCylinder"
                   and abs(f.Surface.Axis.y)>.99999 and math.hypot(f.Surface.Center.x-cx,f.Surface.Center.z-cz)<.06
                   and abs(2*f.Surface.Radius-item["bore_mm"])<.08 and
                   (f.BoundBox.YMax if sign>0 else -f.BoundBox.YMin)>abs(y)+.15]
            if not bores:
                continue
            face_hits=[f for f in obj.Shape.Faces if f.Surface.TypeId=="Part::GeomPlane"
                       and abs(f.Surface.Axis.y)>.99999 and abs(f.CenterOfMass.y-y)<.1]
            for face in face_hits:
                loops=[w for w in face.Wires if not w.isSame(face.OuterWire)]
                distances=[]
                for edges in item["holes"]:
                    goal=_wire(edges,y)
                    near=[w for w in loops if (w.BoundBox.Center-goal.BoundBox.Center).Length<.3]
                    distances.append(min((_curve_gap(w,goal) for w in near),default=None))
                if all(g is None for g in distances):
                    continue
                candidates.append((obj,{"component":obj.Label,"inner_face_y_mm":round(face.CenterOfMass.y,4),
                        "thickness_extent_mm":round(box.YLength,4),
                        "aperture_contour_gaps_mm":[None if g is None else round(g,5) for g in distances]}))
        if len(candidates)>1:
            return "unresolved",{"reason":"多个实体在同一安装站有吻合孔边。"}
        evidence.append(candidates[0][1] if candidates else None)
        if candidates:plates.append(candidates[0][0])
    if any(e is None for e in evidence):
        status="missing"
    else:
        status="matched" if all(g is not None and g<=.08 for e in evidence for g in e["aperture_contour_gaps_mm"]) else "mismatch"
    result={"plates":evidence,"expected_center_xz_mm":item["center_xz"],"expected_eye_span_mm":item["span_mm"],
            "lateral_basis":"按眼宽两侧对称贴装的假设定位；板厚无图证，仅报告实测。","plate_status":status}
    if status=="matched" and side is not None:
        status,interface=_mount_interface(item,objects,plates,side)
        result["frame_support"]={"status":status,**interface}
    return status,result
