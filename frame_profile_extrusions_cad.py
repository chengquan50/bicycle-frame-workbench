"""Construct a planar extrusion and measure both real end faces on STEP reimport."""
import math

import FreeCAD as App
import Part


def _wire(edges,y):
    def point(p):
        return App.Vector(p[0],y,p[1])
    curves=[]
    for e in edges:
        a,b=point(e["start"]),point(e["end"])
        curves.append(Part.Arc(a,point(e["mid"]),b).toShape() if "mid" in e else Part.makeLine(a,b))
    return Part.Wire(curves)


def _section(item,y):
    outer=_wire(item["outer"],y)
    holes=[_wire(e,y) for e in item["holes"]]
    # FaceMaker rejects self-crossing loops. The additional area and loop-count
    # tests also reject touching, crossing or nested hole boundaries.
    wires=[outer,*holes]
    if any(not w.isClosed() or not w.isValid() for w in wires):
        raise ValueError("图示外环或内孔边界无效。")
    if any(a.distToShape(b)[0]<=1.e-6 for i,a in enumerate(wires) for b in wires[i+1:]):
        raise ValueError("所选孔边相接或与外环相交。")
    face=Part.makeFace(wires,"Part::FaceMakerBullseye")
    wanted=Part.Face(outer).Area-sum(Part.Face(hole).Area for hole in holes)
    if (wanted<=0 or len(face.Faces)!=1 or not face.isValid() or len(face.Wires)!=len(wires)
            or not math.isclose(face.Area,wanted,rel_tol=1.e-8,abs_tol=1.e-6)):
        raise ValueError("闭环自交、嵌套或面积不一致，无法确定带孔材料截面。")
    return face


def make_profile(item):
    y=item["y_min_mm"]
    try:
        face=_section(item,y)
        solid=face.extrude(App.Vector(0,item["y_max_mm"]-y,0))
    except (Part.OCCError,RuntimeError) as exc:
        raise ValueError(f"{item['name']} 的原图边界无法构成可拉伸面：{exc}") from exc
    if not solid.isValid() or len(solid.Solids)!=1 or solid.Volume<=0:
        raise ValueError(f"{item['name']} 未形成单一有效实体。")
    return solid


def _curve_gap(a,b):
    def one_way(first,second):
        # Use physical points on every actual analytic edge, including the midpoint
        # of short arcs. Distances are measured to the other exact curve set.
        return max(second.distToShape(Part.Vertex(p))[0] for edge in first.Edges
                   for p in edge.discretize(Number=max(5,min(256,1+math.ceil(edge.Length/2.)))))
    return max(one_way(a,b),one_way(b,a))


def measure_profile(shape,item,index=1):
    prefix=f"drawing_extrusion_{index}_"
    checks=[]
    def record(key,target,value,unit,tolerance):
        checks.append({"field":prefix+key,"expected":round(target,6),
                       "measured":None if value is None else round(value,6),"unit":unit,
                       "passed":value is not None and abs(value-target)<=tolerance})

    bounds=shape.BoundBox
    record("y_min",item["y_min_mm"],bounds.YMin,"mm",.02)
    record("y_max",item["y_max_mm"],bounds.YMax,"mm",.02)
    record("thickness",item["thickness_mm"],bounds.YLength,"mm",.02)
    faces=sorted((face for face in shape.Faces if face.Surface.TypeId=="Part::GeomPlane"
                  and abs(face.Surface.Axis.y)>.9999999),key=lambda face:face.CenterOfMass.y)
    record("end_faces",2,len(faces),"count",0)
    for end,face in enumerate(faces if len(faces)==2 else [],1):
        y=face.CenterOfMass.y
        reference=_section(item,y)
        record(f"holes_{end}",len(item["holes"]),len(face.Wires)-1,"count",0)
        record(f"outer_profile_{end}",0,_curve_gap(reference.OuterWire,face.OuterWire),"mm",.02)
        actual=[w for w in face.Wires if not w.isSame(face.OuterWire)]
        for h,edges in enumerate(item["holes"],1):
            expected=_wire(edges,y)
            if actual:
                j=min(range(len(actual)),key=lambda i:(actual[i].CenterOfMass-expected.CenterOfMass).Length)
                gap=_curve_gap(expected,actual.pop(j))
            else:
                gap=None
            record(f"hole_{h}_profile_{end}",0,gap,"mm",.02)
    expected_volume=_section(item,0.).Area*item["thickness_mm"]
    record("material_volume",expected_volume,shape.Volume,"mm3",max(.01,expected_volume*1.e-6))
    return checks


def _profile_interference(profile_check,matched,solids):
    check={"id":profile_check["id"]+"-interference","label":profile_check["label"]+"与其他 STEP 实体的交叠体积",
           "handles":profile_check["handles"]}
    if matched is None:
        return {**check,"status":"unresolved","reason":"未能唯一配对原图轮廓与 STEP 实体，无法归属该件的交叠体积。"}
    tolerance=1e-6  # mm³. Contacts with no solid interior have zero volume.
    shape=solids[matched][1]
    bounds=shape.BoundBox
    overlaps=[]
    failed=[]
    for index,(label,other) in enumerate(solids):
        if index==matched or not bounds.intersect(other.BoundBox):
            continue
        try:
            common=shape.common(other)
            common_solids=[] if common.isNull() else common.Solids
            volume=sum(abs(part.Volume) for part in common_solids)
            if not math.isfinite(volume) or any(not part.isValid() for part in common_solids):
                raise ValueError("无效的公共实体")
        except (Part.OCCError,RuntimeError,ValueError):
            failed.append({"step_solid":index+1,"component":label})
            continue
        if volume>tolerance:
            overlaps.append({"step_solid":index+1,"component":label,"common_volume_mm3":volume})
    measured={"step_solid":matched+1,"component":solids[matched][0],"other_solids":len(solids)-1,
              "volume_tolerance_mm3":tolerance,"overlaps":overlaps,"unmeasured_pairs":failed}
    if overlaps:
        details="、".join(f"{item['component']}（STEP 实体 {item['step_solid']}，{item['common_volume_mm3']:.6g} mm³）"
                         for item in overlaps[:8])
        reason=f"实测与 {len(overlaps)} 个实体存在材料交叠：{details}。"
    else:
        reason=("已完成的量测均无正交叠。" if failed else "所有其他 STEP 实体的交叠体积均为零或低于报告容差。")
    if failed:
        reason+=f"另有 {len(failed)} 对布尔量测未成功。"
    return {**check,"status":"unresolved" if overlaps or failed else "matched","measured":measured,
            "reason":reason,"next_action":"如有交叠，结合原图焊接、切口和装配标注判断是否需要修形。"}


def audit_profile_proposals(dxf,side,proposals,objects):
    """Re-read original drawing handles and identify unlabeled solids by their physical geometry."""
    from frame_profile_extrusions import resolve_extrusions
    solids=[(str(getattr(obj,"Label",None) or getattr(obj,"Name",None) or f"部件 {ordinal}"),solid)
            for ordinal,obj in enumerate(objects,1) for solid in obj.Shape.Solids]
    results=[]
    for i,p in enumerate(proposals,1):
        check={"id":f"profile-{i}","label":p["name"],"handles":[]}
        results.append(check)
        try:
            item,=resolve_extrusions(dxf,side,[p])
            check["handles"]=item["handles"]
            check["source_refs"]=item["source_refs"]
            check["source_registration"]=item["registration"]
            box=_section(item,0).BoundBox
        except (ValueError,RuntimeError,Part.OCCError) as error:
            check.update(status="unresolved",reason=f"无法从当前原图重建所选轮廓及定位：{error}")
            results.append(_profile_interference(check,None,solids))
            continue
        # Rank by X/Z footprint first so that a real but mirrored part is still measured.
        # No component labels, submitted solid BREP or previously measured checks are used.
        near=[]
        for index,(_,solid) in enumerate(solids):
            b=solid.BoundBox
            gap=max(abs(a-c) for a,c in zip((box.XMin,box.XMax,box.ZMin,box.ZMax),
                                              (b.XMin,b.XMax,b.ZMin,b.ZMax)))
            if gap<=max(.05,.25*max(box.XLength,box.ZLength)):
                lateral_gap=abs(item["y_min_mm"]-b.YMin)+abs(item["y_max_mm"]-b.YMax)
                near.append((gap+lateral_gap,index))
        if not near:
            check.update(status="missing",reason="原图已重建，STEP 在登记的侧视位置没有接近该外轮廓的实体。")
            results.append(_profile_interference(check,None,solids))
            continue
        measured=[]
        for _,index in sorted(near):
            metrics=measure_profile(solids[index][1],item,i)
            measured.append((sum(not row["passed"] for row in metrics),index,metrics))
        matches=sum(fails==0 for fails,_,_ in measured)
        _,best_index,metrics=min(measured,key=lambda x:x[0])
        status="matched" if matches==1 else "unresolved" if matches>1 else "mismatch"
        if status=="matched":
            reason="STEP 有唯一实体同时满足主视轮廓、所有贯孔、两端面位置和净材料体积。不同视图在同一站位的边属于该零件，仍是本次模型的读图判断。"
        elif status=="unresolved":
            reason="STEP 在同一位置有多个完全匹配的实体，无法唯一配对。"
        else:
            reason="邻近实体未通过回读："+", ".join(row["field"].removeprefix(f"drawing_extrusion_{i}_") for row in metrics if not row["passed"])+"。"
        if item["registration"]["lateral_basis"]=="model_interpreted":
            reason+="左右方向沿用模型对辅助视图的判读。"
        check.update(status=status,reason=reason,measured={"checks":metrics,"matching_solids":matches},
                     source_station_mm=item["station_mm"],interpretation=p["reason"])
        results.append(_profile_interference(check,best_index if matches==1 else None,solids))
    return results
