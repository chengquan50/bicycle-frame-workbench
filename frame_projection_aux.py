"""Check a dimensioned plate in a registered unfolded stay view against STEP material."""
from collections import defaultdict
import math

from frame_detail_joints import _registered_views, _uv, _wires
from frame_infer_sections import _circle_radius, _dist_segment, _dot, _inside, _read_annotations, _sub


def _source_plates(dims,raw,side,sections):
    """Require both physical end plates, an actual projector to the signed path, and a bore dimension."""
    groups=defaultdict(list)
    axes=[]
    for edge in raw:
        if edge["scope"] and not edge.get("annotation_edge"):
            groups[edge["scope"]].append(edge)
        if edge["type"]=="LINE" and edge["centerline"]:
            axes.append(edge)
    placed=defaultdict(list)
    for view in _registered_views(dims,raw,side,sections):
        path=view["path"]
        for scope,rows in groups.items():
            circles=[g for g in rows if g["type"]=="CIRCLE" and not g["centerline"]]
            if len(circles)!=1:
                continue
            circle=circles[0]
            center=circle["center_xy"]
            if abs(_uv(view,center)[1])>.25:
                continue
            radius=_circle_radius(circle)
            if not radius or radius<=.25:
                continue
            dims_here=[d for d in dims if d["type"]=="diameter" and d.get("definition_xy")
                       and abs(d["measurement"]-2*radius)<.08
                       and abs(math.dist(d["definition_xy"],center)-radius)<.12]
            if not dims_here:
                continue
            linked=[]
            for line in axes:
                a,b=line["start_xy"],line["end_xy"]
                length=math.dist(a,b)
                if (length<=2*radius or _dist_segment(center,a,b)>.12
                        or abs(_dot(_sub(b,a),view["l"]))>.02*length):
                    continue
                for endpoint in (a,b):
                    if min(_dist_segment(endpoint,p,q) for p,q in zip(path,path[1:]))>.2:
                        continue
                    if math.dist(endpoint,center)>2*radius:
                        linked.append((endpoint,line["handle"]))
            if not linked or any(math.dist(linked[0][0],p)>.2 for p,h in linked):
                continue
            # The bore must lie inside a single unbranched material outline on both sides of the view centre.
            enclosing=[(poly,handles) for poly,_,handles in _wires(rows) if _inside(center,poly)]
            if len(enclosing)!=1:
                continue
            poly,handles=enclosing[0]
            lateral=[_uv(view,p)[1] for p in poly]
            room=min(max(lateral),-min(lateral))
            offsets=[s*room*f for f in (.22,.44) for s in (-1,1)]
            if (min(abs(x) for x in offsets)<1.4*radius or any(
                    not _inside([center[i]+x*view["n"][i] for i in (0,1)],poly) for x in offsets)):
                continue
            point,projector=linked[0]
            bb=side["origin_drawing_xy"]
            sign=side["x_sign"]
            station=[(point[0]-bb[0])*sign,point[1]-bb[1]]
            tangent=[view["l"][0]*sign,view["l"][1]]
            refs=[h for h,_,_ in scope]+[circle["handle"],dims_here[0]["handle"],projector,*view["handles"],*handles]
            placed[scope,circle["handle"]].append(dict(station=station,tangent=tangent,offsets=offsets,
                                                       diameter=2*radius,handles=list(dict.fromkeys(refs))))
    for candidates in placed.values():
        if len(candidates)==1:
            yield candidates[0]


def _plate_check(item, objects, cylinders):
    import FreeCAD as App
    import Part
    x,z=item["station"]
    dx,dz=item["tangent"]
    center=App.Vector(x,0,z)
    normal=App.Vector(-dz,0,dx)
    diameter=item["diameter"]
    # Test the material locally around the real side-view registration, avoiding unrelated depths.
    reach=max(2*diameter,6.)
    support=[]
    for offset in item["offsets"]:
        point=center+App.Vector(0,offset,0)
        ray=Part.makeLine(point-reach*normal,point+reach*normal)
        support.append({obj.Label:round(length,4) for obj in objects if obj.Shape.BoundBox.intersect(ray.BoundBox)
                        and (length:=obj.Shape.common(ray).Length)>.05})
    common=set(support[0]).intersection(*support[1:])
    bores=[]
    for c in cylinders:
        pos=App.Vector(*c["center"])
        if (not c["outside"] and abs(c["diameter"]-diameter)<=.15 and abs(App.Vector(*c["axis"]).dot(normal))>.998
                and (pos-center).cross(normal).Length<=.3 and abs((pos-center).dot(normal))<=reach):
            bores.append(c["object"].Label)
    if common.intersection(bores):
        status,reason="matched","同一 STEP 实体在孔两侧的四个取样位置均有材料，并实测到与辅助视图相符的孔面。"
    elif not common and any(not hits for hits in support):
        status,reason="missing","辅助图封闭板轮廓内应有材料，投到已注册站位后有取样线穿空，未找到横跨孔两侧的板件。"
    elif common and not bores:
        status,reason="mismatch","在已注册的板身站位测到材料，但找不到与原图直径、轴向及位置相符的内孔面。"
    else:
        status,reason="unresolved","投影重叠或局部接触使材料归属不唯一，尚不能判定同一块板和孔。"
    return {"id":"aux-plate-"+item["handles"][0]+"-"+item["handles"][-1],
            "label":"辅助视图横向板件与孔回投","status":status,"handles":item["handles"],"reason":reason,
            "next_action":"沿原图投影连线对照侧视的接合位置和辅助图内环，核查板体与孔是否同时生成。",
            "expected":{"center_xz_mm":[round(v,3) for v in item["station"]],"bore_mm":round(diameter,3)},
            "measured":{"lateral_stations_mm":[round(v,3) for v in item["offsets"]],
                        "material_chords_by_part_mm":support,"matching_bores":bores,
                        "local_projection_half_depth_mm":round(reach,3)}}


def audit_registered_plates(dxf,side,sections,objects,cylinders,unit_info=None):
    required=("rear_spacing","dropout_thickness")
    if (not side.get("landmarks",{}).get("rear_axle") or not side.get("members")
            or side.get("drawing_unit_to_mm")!=1 or side.get("x_sign") not in (-1,1)
            or not all(sections.get("values",{}).get(k) for k in required)):
        return []
    dims,_,raw=_read_annotations(dxf,unit_info)
    return [_plate_check(item,objects,cylinders) for item in _source_plates(dims,raw,side,sections)]
