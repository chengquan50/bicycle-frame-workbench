"""Build a hollow frame from measured landmarks and sections of an unfamiliar drawing.

The input recipe is self-contained. Coordinates are millimetres in a right-handed
frame with transverse Y, drawing elevations X/Z and the bottom bracket as datum.
Run build and verify in separate FreeCAD Python processes.
"""
import argparse
from bisect import bisect_right
import hashlib
import json
import math
from pathlib import Path

import FreeCAD as App
import Import
import Part

import cad_kernel as cad
import frame_fittings_cad as fittings


EDITABLE = ("head_length", "head_od", "head_id", "bb_width", "bb_od", "bb_id",
            "seat_od", "seat_wall", "rear_spacing", "dropout_thickness",
            "seat_ream_dia", "seat_ream_depth")
LABELS = {"head_length":"头管长度", "head_od":"头管外径", "head_id":"头管内径",
          "bb_width":"五通宽度", "bb_od":"五通外径", "bb_id":"五通内径",
          "seat_od":"座管外径", "seat_wall":"座管壁厚", "rear_spacing":"后叉净开档",
          "dropout_thickness":"尾片厚度", "seat_ream_dia":"座管铰孔直径", "seat_ream_depth":"座管铰孔深度"}


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write(path, data):
    Path(path).write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8")


def numeric(value):
    if isinstance(value, dict):
        value = value.get("value")
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("The drawing recipe contains a non-finite dimension")
    return float(value)


def xz(point, y=0.):
    x,z = point
    return App.Vector(numeric(x), y, numeric(z))


def unit(v):
    if v.Length < .00001:
        raise ValueError("Two drawing landmarks are coincident")
    return v / v.Length


def parameters(plan):
    dims = dict(plan["side"].get("dimensions", {}))
    dims.update(plan["sections"]["values"])
    if "head_length" not in dims:
        lm = plan["side"]["landmarks"]
        dims["head_length"] = (xz(lm["head_top"]) - xz(lm["head_bottom"])).Length
    result = {key: numeric(dims[key]) for key in EDITABLE if dims.get(key) is not None}
    for key in EDITABLE[:10]:
        if key not in result:
            raise ValueError("Missing dimension or explicit assumption: " + key)
    from frame_eye_mounts_cad import plate_pairs
    result.update({key:item["thickness_mm"] for _,item,key in plate_pairs(plan)})
    result.update({f"eye_mount_{i}_foot_span":item["span_mm"] for i,item,_ in plate_pairs(plan) if "backing_foot" in item})
    return result


def main_solid(shape, label, notes, receiver_name=None):
    solids = list(shape.Solids)
    if not solids:
        raise ValueError("No material remains in " + label)
    if len(solids) > 1:
        solids.sort(key=lambda s:s.Volume, reverse=True)
        fraction = sum(s.Volume for s in solids[1:]) / sum(s.Volume for s in solids)
        if fraction > .2:
            if receiver_name:
                raise ValueError(f"用 {receiver_name} 修剪 {label} 后分为 {len(solids)} 件，最大一件占剩余材料 "
                                 f"{100*(1-fraction):.1f}%。请核对交点在管端还是管身，结合俯视或端视判断侧视投影"
                                 "对应单根居中管还是左右两根管，以及每根实际接到哪个构件。")
            raise ValueError("End cut divides a tube into substantial disconnected pieces: " + label)
        notes.append(f"{label}: retained the continuous member after trimming {100*fraction:.3g}% offcut.")
    solid = solids[0]
    if not solid.isValid() or solid.Volume <= 0:
        raise ValueError("Invalid trimmed solid: " + label)
    return solid


def shell(a,b,outer,inner):
    if not 0 < inner < outer:
        raise ValueError(f"Invalid tube diameters: {inner} / {outer} mm")
    return cad.tube(a,b,outer,(outer-inner)/2)


def section_for(member, sections):
    role = member["role"]
    key = member.get("section") or member.get("section_key") or role
    source = sections.get(key, {})
    def first(*raw):
        return next((numeric(v) for v in raw if v is not None), None)
    if role in ("main","brace") and not source:
        source = sections.get("top" if role=="main" else "brace", {})
    width = first(member.get("width_mm"),source.get("width"),member.get("diameter_mm"),source.get("od"))
    height = first(member.get("height_mm"),source.get("height"),member.get("diameter_mm"),width)
    wall = first(member.get("wall_mm"),source.get("wall"))
    if width is None or height is None or wall is None or not 0 < 2*wall < min(width,height):
        raise ValueError(f"Missing or inconsistent tube section: {member['name']} {width} × {height}, wall {wall}")
    return width,height,wall


def profile_shape(plan, y, params, notes):
    side=plan["side"]
    axle=side["landmarks"]["rear_axle"]
    raw=plan["sections"].get("dropout_profile") or {}
    raw_outline=raw.get("outer_xy")
    holes=raw.get("holes_xy", [])
    def transform(points):
        ox,oz=side["origin_drawing_xy"]
        if raw.get("coordinate_space")=="drawing_xy_mm":
            scale=side.get("drawing_unit_to_mm",1.)
            ox,oz=ox*scale,oz*scale
        return [[(x-ox)*side.get("x_sign",1),z-oz] for x,z in points]
    if raw_outline:
        outline=transform(raw_outline)
        holes=[transform(loop) for loop in holes]
    else:
        outline=side.get("dropout_outline")
    thickness=params["dropout_thickness"]
    if raw.get("outer_edges"):
        def traced_face(edges, y0):
            def point(coord):
                return xz(transform([coord])[0],y0)
            starts=[point(edge["start"]) for edge in edges]
            ends=[point(edge["end"]) for edge in edges]
            nodes=[]
            for i,a in enumerate(starts):
                gap=(a-ends[i-1]).Length
                if gap>.05:
                    raise ValueError(f"Rear dropout contour has an open {gap:.3g} mm gap")
                nodes.append((a+ends[i-1])*.5)
            segments=[]
            for i,edge in enumerate(edges):
                a,b=nodes[i],nodes[(i+1)%len(nodes)]
                if "mid" in edge:
                    segments.append(Part.Arc(a,point(edge["mid"]),b).toShape())
                else:
                    segments.append(Part.makeLine(a,b))
            wire=Part.Wire(segments)
            if not wire.isClosed():
                raise ValueError("Rear dropout edge trace is not closed")
            return Part.Face(wire)
        plate=traced_face(raw["outer_edges"],y).extrude(App.Vector(0,thickness,0))
        for loop in raw.get("hole_edges",[]):
            opening=traced_face(loop,y-1).extrude(App.Vector(0,thickness+2,0))
            plate=cad.cut(plate,opening)
        return plate
    if outline:
        plate=cad.plate_xz(outline,y,thickness)
        for hole in holes:
            cutter=cad.plate_xz(hole,y-1,thickness+2)
            plate=cad.cut(plate,cutter)
        return plate
    slot=plan["sections"]["values"].get("dropout_slot") or plan["sections"]["values"].get("axle_slot")
    if slot is None:
        raise ValueError("Neither a traced dropout profile nor an evidenced or explicitly assumed axle slot is available")
    r=numeric(slot)/2
    x,z=axle
    outline=[(x-2.4*r,z-2.6*r),(x+2.4*r,z-3*r),(x+5*r,z-r),(x+4*r,z+3*r),
             (x+r,z+4*r),(x-2.4*r,z+2.8*r)]
    plate=cad.plate_xz(outline,y,thickness)
    bore=cad.solid_cylinder((x,y-1,z),(x,y+thickness+1,z),2*r)
    opening=Part.makeBox(4*r,thickness+2,2*r,App.Vector(x-4*r,y-1,z-r))
    notes.append("尾片外廓及轴槽朝向为按图上轴位和槽宽构造的近似。")
    return cad.cut(plate,bore,opening)


def _interpolate(stations, f):
    index=max(0,min(len(stations)-2,bisect_right([k for k,_v in stations],f)-1))
    t0,v0=stations[index]
    t1,v1=stations[index+1]
    if t1<=t0: raise ValueError("Invalid repeated section station in supplementary view")
    return v0+(v1-v0)*max(0.,min(1.,(f-t0)/(t1-t0)))


def stay_path(elevation, distances, side, y_front, y_rear, auxiliary):
    points=[(d/distances[-1],p) for d,p in zip(distances,elevation)]
    if not auxiliary:
        return [p+App.Vector(0,side*(y_front+(y_rear-y_front)*t),0) for t,p in points]
    # Reconcile the two measured projections by arc fraction. Anchor the ends
    # at their joining surfaces and preserve the intermediate transverse bends.
    traced=sorted((1.-numeric(f),numeric(y)) for f,y in auxiliary["stations"])
    if len(traced)<2: raise ValueError("Rear stay auxiliary view needs two stations")
    if auxiliary.get('mapping')=='measured_interior_arc_fraction':
        traced=[(0.,y_front),*traced,(1.,y_rear)]
    fractions=sorted({round(t,7) for t,_ in points}|{round(t,7) for t,_ in traced if 0<=t<=1})
    if auxiliary.get('mapping')=='measured_interior_arc_fraction':
        # Closely spaced new sections near an existing curve sample can make an
        # interpolated OCC loft fold. Preserve all original side stations.
        fractions=[t for t,_ in points]
        for t,_ in traced:
            if min(abs(t-f) for f in fractions)*distances[-1]>12:fractions.append(t)
        fractions.sort()
    initial,final=_interpolate(traced,0.),_interpolate(traced,1.)
    result=[]
    for t in fractions:
        y=_interpolate(traced,t)+(1-t)*(y_front-initial)+t*(y_rear-final)
        result.append(_interpolate(points,t)+App.Vector(0,side*y,0))
    return result


def source_round_tube(path,segments,diameter,wall):
    """Sweep one annulus along the model-selected sequence of native lines and arcs."""
    edges=[]
    first=0
    for i,segment in enumerate(segments,1):
        last=segment["last_station"]
        if not first<last<len(path):
            raise ValueError("原图管路段与中心线站位不一致。")
        if segment["kind"]=="line" and last==first+1:
            edge=Part.makeLine(path[first],path[last])
        elif segment["kind"]=="arc" and last>=first+2:
            edge=Part.Arc(path[first],path[(first+last)//2],path[last]).toShape()
        else:
            raise ValueError("原图管路缺少构造直线或圆弧所需的站位。")
        if edges:
            before=edges[-1].tangentAt(edges[-1].LastParameter)
            after=edge.tangentAt(edge.FirstParameter)
            if before.getAngle(after)>math.radians(1):
                raise ValueError(f"原图管路第 {i-1} 和第 {i} 段未相切。请核对原图中弯头的圆弧，"
                                 "或确认两段是否是各自独立的焊接件。")
        edges.append(edge)
        first=last
    if first!=len(path)-1:
        raise ValueError("原图管路未覆盖完整中心线。")
    route=Part.Wire(edges)
    tangent=edges[0].tangentAt(edges[0].FirstParameter)
    def sweep(radius):
        profile=Part.Wire([Part.makeCircle(radius,path[0],tangent)])
        return route.makePipeShell([profile],True,False)
    radius=diameter/2
    outer=sweep(radius)
    body=cad.cut(outer,sweep(radius-wall))
    expected=math.pi*(radius**2-(radius-wall)**2)*route.Length
    if len(body.Solids)!=1 or not body.isValid() or abs(body.Volume-expected)>.003*expected:
        raise ValueError("原图圆管扫掠的实际体积与中心线长度、管径及壁厚不符。请核对折弯半径与截面。")
    return body,outer


def tube_body(path,w,h,wall,analytic_arc,source_segments=None):
    if source_segments and abs(w-h)<1e-7:
        return source_round_tube(path,source_segments,w,wall)
    if analytic_arc and len(path)>2 and abs(w-h)<1e-7:
        edge=Part.Arc(path[0],path[len(path)//2],path[-1]).toShape()
        normal=edge.tangentAt(edge.FirstParameter)
        sweep=Part.Wire([edge])
        def circular_sweep(radius):
            profile=Part.Wire([Part.makeCircle(radius,path[0],normal)])
            return sweep.makePipeShell([profile],True,False)
        outer=circular_sweep(w/2)
        return cad.cut(outer,circular_sweep(w/2-wall)),outer
    if len(path)==2 and abs(w-h)<1e-8:
        outer=cad.solid_cylinder(path[0],path[-1],w)
        return cad.cut(outer,cad.solid_cylinder(path[0],path[-1],w-2*wall)),outer
    outer=cad.loft_solid([(p,w,h) for p in path])
    inner=cad.loft_solid([(p,w-2*wall,h-2*wall) for p in path])
    return cad.cut(outer,inner),outer


def measured_stay(path, end, side_sign, width, height, wall, params):
    """Use measured tip and shoulder stations. The drawing fixes both axial limits."""
    if end.get("placement_conflict"):
        raise ValueError("所选叉管终点越过原图封口，请按已核实的管端站位重新提交。")
    rear=xz(end["side_end_xz"]); front=unit(xz(end["axis_toward_front_xz"]))
    # Walk the existing route rear-to-front. A curved upstream path need not
    # be monotonic in the direction of the final straight segment.
    projected=[(0.,path[-1])]
    for p in reversed(path[:-1]):
        distance,previous=projected[-1]
        projected.append((distance+math.hypot(previous.x-p.x,previous.z-p.z),p))
    if math.hypot(path[-1].x-rear.x,path[-1].z-rear.z)>.35:
        raise ValueError("所选后叉终点与实测端盖站位不符。")
    measured=end["sides"]["positive" if side_sign>0 else "negative"]["stations"]
    extent=measured[-1]["distance_mm"]
    # Altering the drop-out spacing moves the two registered auxiliary views
    # symmetrically. Their measured offsets are signed relative to the wheel.
    reference_gap=end["source_rear_spacing_mm"]
    delta=(params["rear_spacing"]-reference_gap)/2 if reference_gap is not None else 0.
    at=lambda t:_interpolate(projected,t)
    anchors=[]
    for source in measured:
        t=source["distance_mm"]
        lateral=source["lateral_mm"]
        if lateral is None:lateral=side_sign*at(t).y-delta
        anchors.append((t,side_sign*(lateral+delta),source["width_mm"],source["height_mm"]))
    stations=[]
    outside=[u for u,p in projected if u>extent+1e-3]
    # Insert original route samples between measured stations where possible,
    # preserving the lateral trajectory already fixed outside the tapered end.
    positions=sorted([*outside,*[u for u,*rest in anchors],
                      *[u for u,p in projected if 0<u<extent and all(abs(u-a[0])>1 for a in anchors)]])
    for u in positions:
        if u>extent:
            stations.append((at(u),width,height));continue
        center=rear+front*u
        center.y=_interpolate([(a[0],a[1]) for a in anchors],u)
        sw=_interpolate([(a[0],a[2]) for a in anchors],u)
        sh=_interpolate([(a[0],a[3]) for a in anchors],u)
        if min(sw,sh)<=2*wall:raise ValueError("后叉压扁末端宽高不足以保留所选壁厚。")
        stations.append((center,sw,sh))
    stations.reverse()
    outside=cad.loft_solid(stations,ruled=True)
    inside=cad.loft_solid([(p,w-2*wall,h-2*wall) for p,w,h in stations],ruled=True)
    return cad.cut(outside,inside),outside,[p for p,w,h in stations]


def attaches_to_midspan(endpoints, path, radius):
    for p in endpoints:
        for a,b in zip(path,path[1:]):
            delta=b-a
            t=(p-a).dot(delta)/delta.dot(delta)
            if 0<=t<=1 and (p-a-delta*t).Length<=radius:
                if min((p-path[0]).Length,(p-path[-1]).Length)>radius:
                    return True
    return False


def assemble(plan, params):
    lm=plan["side"]["landmarks"]
    bb=xz(lm["bb"])
    bottom=xz(lm["head_bottom"])
    seat_base=xz(lm.get("seat_bottom",lm["bb"]))
    seat_top=xz(lm["seat_top"])
    top=bottom+unit(xz(lm["head_top"])-bottom)*params["head_length"]
    half=params["bb_width"]/2
    bb_left=bb+App.Vector(0,-half,0)
    bb_right=bb+App.Vector(0,half,0)
    bb_cut=cad.solid_cylinder(bb_left,bb_right,params["bb_od"])
    notes=[]
    head=shell(bottom,top,params["head_od"],params["head_id"])
    crank=shell(bb_left,bb_right,params["bb_od"],params["bb_id"])
    seat=cad.tube(seat_base,seat_top,params["seat_od"],params["seat_wall"])
    if params.get("seat_ream_dia") and params.get("seat_ream_depth"):
        if params["seat_ream_dia"] >= params["seat_od"]:
            raise ValueError("座管铰孔直径大于或等于管外径。")
        axis=unit(seat_top-seat_base)
        if params["seat_ream_depth"]>(seat_top-seat_base).Length+.1:
            notes.append("铰孔深度超过图上可识别的直座管长度。当前模型仅能描述直套筒，需确认后续材料和孔路。")
        if params["seat_ream_dia"] < params["seat_od"]-2*params["seat_wall"]-.05:
            notes.append("所标铰孔直径小于按标称壁厚算出的内径。保留两处依据，未将此加工列为已重建特征。")
        elif params["seat_ream_dia"] > params["seat_od"]-2*params["seat_wall"]+1e-5:
            seat=seat.cut(cad.solid_cylinder(seat_top-axis*params["seat_ream_depth"],seat_top+axis,params["seat_ream_dia"]))
    seat=fittings.machine_seat_slot(seat,plan,params,notes)
    seat=main_solid(seat.cut(bb_cut),"Seat tube",notes)
    parts=[("Head tube",head),("Bottom bracket",crank),("Seat tube",seat)]
    if plan.get("radial_drills"):
        from frame_drawing_drills_cad import apply_drill
        hosts=dict(parts)
        for item in plan["radial_drills"]:
            name=item["host"]
            hosts[name]=apply_drill(hosts[name],item,params)
            notes.extend(item.get("assumptions",[]))
        parts=list(hosts.items())
    cutters=[("头管",cad.solid_cylinder(bottom,top,params["head_od"])),("五通",bb_cut),
             ("座管",cad.solid_cylinder(seat_base,seat_top,params["seat_od"]))]
    pivot_receivers=[]
    for i,item in enumerate(plan.get("pivot_carriers",[]),1):
        from frame_pivot_carriers_cad import make_carrier, carrier_receivers
        if abs(item["bb_clearance_mm"]-params["bb_od"])>.12 or abs(item["bb_width_mm"]-params["bb_width"])>.12:
            raise ValueError("枢轴总成的五通孔径或宽度与当前五通基准不匹配。")
        parts.extend((f"Drawing pivot {i} {key}",body) for key,body in make_carrier(item).items())
        pivot_receivers.append((f"枢轴总成 {i}",xz(item["target_xz"]),item["sleeve_od"]/2,
                                xz(item["bb_xz"]),item["bb_clearance_mm"]/2,carrier_receivers(item)))
        notes.extend(item.get("assumptions",[]))
    plates={}
    # Persisted plans created before signed rider-side registration used R for +Y.
    # Preserve their native recompute, while new X-forward/Z-up plans put the rider's right at -Y.
    left_sign=1 if plan['side'].get('lateral_axis')=='positive_y_rider_left' else -1
    side_label={left_sign:'L',-left_sign:'R'}
    for sign in (left_sign,-left_sign):
        side=side_label[sign]
        y=sign*params["rear_spacing"]/2 - (params["dropout_thickness"] if sign<0 else 0)
        plate=main_solid(profile_shape(plan,y,params,notes),"Dropout "+side,notes)
        plates[sign]=plate
        parts.append(("Dropout "+side,plate))
    drawn_sections={entry["member_index"]:entry for entry in plan.get("drawn_tube_sections",[])}
    bodies=[]
    for i,item in enumerate(plan["side"]["members"]):
        role=item["role"]
        if role not in ("main","brace","chainstay","seatstay"):
            raise ValueError("Unsupported member role: "+str(role))
        is_stay=role in ("chainstay","seatstay")
        width,height,wall=section_for(item,plan["sections"].get("sections",{}))
        paths=[xz(pt) for pt in item["path"]]
        if not 2<=len(paths)<=200:
            raise ValueError("Expected 2 to 200 centerline stations")
        if is_stay and (paths[0]-xz(lm["rear_axle"])).Length<(paths[-1]-xz(lm["rear_axle"])).Length:
            paths.reverse()
        distances=[0.]
        for a,b in zip(paths,paths[1:]):
            if (b-a).Length < 1e-4: raise ValueError("Duplicate stations in "+item["name"])
            distances.append(distances[-1]+(b-a).Length)
        for sign in ((-1,1) if is_stay else (0,)):
            label=f"{i+1:02d} {item['name']}"+(f" {side_label[sign]}" if sign else "")
            y_front = max(0.,(params["bb_width"]-width)/2) if role=="chainstay" else params["seat_od"]*.32
            y_rear = (params["rear_spacing"]+params["dropout_thickness"])/2
            aux=plan["sections"].get("transverse_paths",{}).get(role) if is_stay else None
            path=stay_path(paths,distances,sign,y_front,y_rear,aux) if is_stay else paths
            if is_stay and not aux:
                notes.append(f"{role}: 缺少已配准的横向轨迹，前后接头间按线性插值。")
            if aux:
                notes.append(f"{role}: 按展开图横移轨迹配准，两端与轴距方向的连接位置对齐。")
            end_profile=plan["sections"].get("stay_ends",{}).get(role) if is_stay else None
            if i+1 in drawn_sections:
                from frame_drawn_tube_sections_cad import make_drawn_tube
                spec=drawn_sections[i+1]
                body,outer=make_drawn_tube(path,spec,wall)
                width,height=spec["width_mm"],spec["height_mm"]
                notes.extend(spec.get("assumptions",[]))
            elif end_profile:
                body,outer,path=measured_stay(path,end_profile,sign,width,height,wall,params)
                notes.append(f"{role}："+end_profile["assumption"])
            else:
                body,outer=tube_body(path,width,height,wall,not is_stay and item.get("radius_mm"),
                                     item.get("source_path_segments") if not is_stay else None)
            bodies.append((label,role,path,body,outer,max(width,height)/2,sign))
    for label,role,path,body,_outer,_radius,sign in bodies:
        local_cutters=list(cutters)
        for name,pivot,pivot_radius,datum,datum_radius,receivers in pivot_receivers:
            if any(math.hypot(p.x-c.x,p.z-c.z)<=r for p in (path[0],path[-1])
                   for c,r in ((pivot,pivot_radius),(datum,datum_radius))):
                local_cutters.extend((name,receiver) for receiver in receivers)
        if sign:
            local_cutters.append(("左后叉片" if sign==left_sign else "右后叉片",plates[sign]))
        for other,other_role,trace,_inner,outer,radius,_sign in bodies:
            if (label!=other and other_role=="main" and body.BoundBox.intersect(outer.BoundBox)
                    and attaches_to_midspan((path[0],path[-1]),trace,radius)):
                local_cutters.append((other,outer))
        for receiver_name,receiver in local_cutters:
            if body.BoundBox.intersect(receiver.BoundBox):
                body=main_solid(body.cut(receiver),label,notes,receiver_name)
        parts.append((label,body))
    for i,bridge in enumerate(plan["sections"].get("bridges",[]),1):
        if bridge.get("type")=="profile_joint_plate":
            from frame_detail_joints_cad import build_plate
            supports=[b for b in bodies if b[1]==bridge['role']]
            if len(supports)!=2:raise ValueError('焊接连接板需要一对相应的后叉支撑管。')
            try:
                plate=build_plate(bridge,supports,cutters[2][1],notes)
            except (Part.OCCError,RuntimeError,ValueError) as exc:
                raise ValueError(f"{bridge['name']} 无法按选定的轮廓与支撑管建造 ({exc})") from exc
            parts.append((f"Stay bridge {i}",plate))
            continue
        if bridge.get("type")!="round_cross_tube":
            raise ValueError("Unsupported accessory in the new-drawing recipe")
        center=xz(bridge["center_xz"])
        supports=[b for b in bodies if b[1]==bridge["role"]]
        if len(supports)!=2:
            raise ValueError("The crossed bridge needs two identified rear supports")
        # Register the bridge plane to the side-view circle. Its ends reach the actual
        # inner walls of the two reconstructed stays, where their fishmouths are cut.
        trace=next(b[2] for b in supports if b[-1]==1)
        matches=[]
        for a,b in zip(trace,trace[1:]):
            delta=App.Vector(b.x-a.x,0,b.z-a.z)
            t=max(0.,min(1.,(center-a).dot(delta)/delta.dot(delta)))
            foot=a+(b-a)*t
            matches.append((math.hypot(foot.x-center.x,foot.z-center.z),foot,delta))
        _,foot,tangent=min(matches,key=lambda v:v[0])
        r=numeric(bridge["width_mm"])/2
        half_span=abs(foot.y)
        barrel=cad.solid_cylinder(center+App.Vector(0,-half_span,0),center+App.Vector(0,half_span,0),2*r)
        for support in supports:
            barrel=main_solid(barrel.cut(support[4]),"Stay bridge",notes)
        if bridge.get("hole_mm"):
            direction=(unit(xz(bridge["hole_axis_xz"])) if bridge.get("hole_axis_xz")
                       else unit(App.Vector(-tangent.z,0,tangent.x)))
            bore=cad.solid_cylinder(center-direction*(r+1),center+direction*(r+1),numeric(bridge["hole_mm"]))
            barrel=main_solid(barrel.cut(bore),"Stay bridge",notes)
        parts.append((f"Stay bridge {i}",barrel))
        notes.append("桥管外廓与横钻孔由图上尺寸生成。桥管自身轴向内孔和端部焊缝缺乏截面依据，按实心桥体建模。")
    if not any(i["role"] in ("main","brace") for i in plan["side"]["members"]):
        raise ValueError("No side-view front members supported by the drawing")
    parts.extend(fittings.make_fittings(plan,params,parts,notes))
    if plan.get("eye_links"):
        from frame_eye_links_cad import make_eye_link
        for i,item in enumerate(plan["eye_links"],1):
            body,spring=make_eye_link(item)
            parts.extend([(f"Drawing eye link {i}",body),(f"Drawing coil {i}",spring)])
            notes.extend(item.get("assumptions",[]))
    if plan.get("turned_parts"):
        from frame_drawing_turns_cad import make_turned_part
        for i,item in enumerate(plan["turned_parts"],1):
            parts.append((f"Drawing turn {i}",make_turned_part(item,parts)))
            notes.extend(item.get("assumptions",[]))
    if plan.get("profile_extrusions"):
        from frame_profile_extrusions_cad import make_profile
        for i,item in enumerate(plan["profile_extrusions"],1):
            parts.append((f"Drawing extrusion {i}",make_profile(item)))
            notes.append(f"Drawing extrusion {i}：{item['name']}。{item['reason']}")
            if item["registration"].get("lateral_basis")=="model_interpreted":
                notes.append(f"{item['name']} 的横向厚度与离轴距离已量取；辅助视图的左右朝向由模型判读，缺少独立左右标记。")
    return parts,list(dict.fromkeys(notes))


class DrawingDriver:
    """The trusted generator reads a JSON recipe embedded in this FCStd."""
    def __init__(self):
        self.seed=None

    def dumps(self):
        return None

    def loads(self, state):
        self.seed=None

    def execute(self,obj):
        plan=json.loads(obj.DrawingRecipe)
        values={}
        for i,key in enumerate(obj.ParameterKeys,2):
            quantity=App.Units.Quantity(str(obj.Dimensions.get(f"B{i}")))
            if str(quantity.Unit) and quantity.Unit!=App.Units.Unit("mm"):
                raise ValueError("输入需要以毫米计量的长度。")
            values[key]=numeric(quantity.Value)
            if values[key]<=0: raise ValueError("尺寸必须为正。")
        seed=self.seed
        self.seed=None
        parts=seed[1] if seed and seed[0]==values else assemble(plan,values)[0]
        if [name for name,_ in parts]!=list(obj.MemberKeys):
            raise ValueError("Parametric topology changed unexpectedly")
        objects=[obj.Document.getObject(name) for name in obj.MemberObjects]
        if not all(objects) or not all(shape.isValid() for _,shape in parts):
            raise ValueError("Could not recompute a valid assembly")
        for member,(_,shape) in zip(objects,parts):
            member.Shape=shape


def write_document(plan,params,parts,path):
    doc=App.newDocument("DrawingToFrame")
    try:
        sheet=doc.addObject("Spreadsheet::Sheet","Dimensions")
        sheet.Label="车架尺寸（双击编辑）"
        for col,title in zip("ABC",("参数","当前尺寸","图纸依据")):
            sheet.set(col+"1",title)
        evidence=dict(plan["sections"].get("evidence",{}))
        from frame_eye_mounts_cad import plate_pairs
        labels=dict(LABELS)
        for index,item,key in plate_pairs(plan):
            labels[key]=f"双眼件第 {index} 处耳板厚度（暂估）"
            evidence[key]={"method":item["assumptions"][1],"handles":item["handles"][:2]}
            if item.get("backing_foot"):
                span_key=f"eye_mount_{index}_foot_span"
                labels[span_key]=f"第 {index} 处耳板底脚跨宽（推定）"
                evidence[span_key]={"method":"按两耳内端之间跨接推定。底脚侧影有图据，横向完整形状待核。",
                                    "handles":item["backing_foot"]["handles"]}
        for i,(key,v) in enumerate(params.items(),2):
            sheet.set(f"A{i}",labels.get(key,key))
            sheet.set(f"B{i}",f"{v:.13g} mm")
            details=evidence.get(key,{})
            sheet.set(f"C{i}",str(details.get("method",""))+" "+", ".join(map(str,details.get("handles",[]))))
        sheet.setColumnWidth("A",160)
        sheet.setColumnWidth("C",440)
        if plan.get("drawn_tube_sections"):
            for col,title in zip("EFGHI",("原图截面记录","完工宽 mm","完工高 mm","名义壁厚 mm","所选图元")):
                sheet.set(col+"1",title)
            for row,spec in enumerate(plan["drawn_tube_sections"],2):
                sheet.set(f"E{row}",spec["name"])
                for col,key in zip("FGH",("width_mm","height_mm","wall_mm")):
                    sheet.set(f"{col}{row}",f"{spec[key]:.9g}")
                sheet.set(f"I{row}",", ".join(spec["handles"]))
            sheet.setColumnWidth("E",160)
            sheet.setColumnWidth("I",330)
        driver=doc.addObject("App::FeaturePython","FrameRecipe")
        driver.Label="二维图纸推导模型"
        driver.addProperty("App::PropertyString","DrawingRecipe")
        driver.DrawingRecipe=json.dumps(plan,ensure_ascii=False,separators=(",",":"))
        driver.addProperty("App::PropertyLink","Dimensions")
        driver.Dimensions=sheet
        driver.addProperty("App::PropertyStringList","ParameterKeys")
        driver.ParameterKeys=list(params)
        driver.addProperty("App::PropertyStringList","MemberKeys")
        driver.MemberKeys=[name for name,_ in parts]
        driver.addProperty("App::PropertyStringList","MemberObjects")
        group=doc.addObject("App::DocumentObjectGroup","Components")
        group.Label="车架部件"
        names=[]
        for i,(name,shape) in enumerate(parts,1):
            obj=doc.addObject("Part::Feature",f"Member{i:03d}")
            obj.Label=name
            obj.Shape=shape
            obj.addProperty("App::PropertyLink","Generator")
            obj.Generator=driver
            obj.setEditorMode("Generator",2)
            group.addObject(obj)
            names.append(obj.Name)
        driver.MemberObjects=names
        for key in ("DrawingRecipe","MemberObjects","MemberKeys","ParameterKeys","Dimensions"):
            driver.setEditorMode(key,2)
        driver.Proxy=DrawingDriver()
        driver.Proxy.seed=(params,parts)
        doc.recompute()
        if any(error in driver.State for error in ("Error","Invalid")):
            raise ValueError("Failed to build native parametric document")
        doc.saveAs(str(path))
    finally:
        App.closeDocument(doc.Name)


def build(plan, directory):
    out=Path(directory).resolve()
    out.mkdir(parents=True,exist_ok=True)
    params=parameters(plan)
    parts,notes=assemble(plan,params)
    report=cad.export_model(parts,out)
    report.update(drawing_plan=plan,construction_notes=notes)
    write(out/"validation.json",report)
    write(out/"parameters.json",params)
    write_document(plan,params,parts,out/"parametric.FCStd")


def axial_features(shape):
    faces=[f for f in shape.Faces if f.Surface.TypeId=="Part::GeomCylinder"]
    if not faces: raise ValueError("Reopened primary shell lost cylindrical faces")
    outer=max(faces,key=lambda f:f.Surface.Radius).Surface
    group=[f for f in faces if abs(f.Surface.Axis.dot(outer.Axis))>.999999]
    axis=outer.Axis
    if axis.z<0: axis=-axis
    origin=outer.Center
    stations=[(vertex.Point-origin).dot(axis) for vertex in shape.Vertexes]
    lo,hi=min(stations),max(stations)
    return {"od":2*outer.Radius,"id":2*min(f.Surface.Radius for f in group),
            "length":hi-lo,"mid":origin+axis*((hi+lo)/2),"bottom":origin+axis*lo,
            "top":origin+axis*hi,"axis":axis}


def connection_groups(shapes,tolerance=.1):
    labels=list(shapes)
    neighbors={n:set() for n in labels}
    for i,a in enumerate(labels):
        bounds=App.BoundBox(shapes[a].BoundBox)
        bounds.enlarge(tolerance)
        for b in labels[i+1:]:
            if bounds.intersect(shapes[b].BoundBox) and shapes[a].distToShape(shapes[b])[0]<=tolerance:
                neighbors[a].add(b)
                neighbors[b].add(a)
    remaining=set(labels)
    groups=[]
    while remaining:
        seed=min(remaining)
        found={seed}
        frontier=[seed]
        while frontier:
            others=neighbors[frontier.pop()]-found
            found.update(others)
            frontier.extend(others)
        remaining-=found
        groups.append(sorted(found))
    return sorted(groups,key=len,reverse=True)


def closest_disconnections(shapes,groups):
    """Give the model actual witness points it can project back into the drawing."""
    if len(groups)<2:
        return []
    boxes={label:shape.BoundBox for label,shape in shapes.items()}
    def lower_bound(a,b):
        def gap(axis):
            lo,hi=axis+"Min",axis+"Max"
            return max(0,getattr(a,lo)-getattr(b,hi),getattr(b,lo)-getattr(a,hi))
        return math.hypot(*(gap(axis) for axis in "XYZ"))
    results=[]
    for group in groups[1:13]:
        pairs=sorted((lower_bound(boxes[a],boxes[b]),a,b)
                     for a in group for b in shapes if b not in group)
        best=float("inf"); result=None
        for bound,a,b in pairs:
            if bound>=best:
                break
            distance,points,_=shapes[a].distToShape(shapes[b])
            if distance<best and points:
                best=distance
                result={"components":[a,b],"distance_mm":round(distance,5),
                        "closest_points_xyz_mm":[[round(x,5) for x in p] for p in points[0]]}
        if result:
            results.append(result)
    return results


def _measure_drawing_features(shapes,plan,params):
    checks=[]
    if plan.get("pivot_carriers"):
        from frame_pivot_carriers_cad import measure_carrier, measure_carrier_interfaces
        for i,item in enumerate(plan["pivot_carriers"],1):
            prefix=f"Drawing pivot {i} "
            components={name[len(prefix):]:shape for name,shape in shapes.items() if name.startswith(prefix)}
            checks.extend(measure_carrier(components,item,i))
            checks.extend(measure_carrier_interfaces(shapes,components,plan,item,i))
    if plan.get("eye_links"):
        from frame_eye_links_cad import measure_eye_link
        for i,item in enumerate(plan["eye_links"],1):
            checks.extend(measure_eye_link(shapes[f"Drawing eye link {i}"],shapes[f"Drawing coil {i}"],item,i))
    if plan.get("profile_extrusions"):
        from frame_profile_extrusions_cad import measure_profile
        for i,item in enumerate(plan["profile_extrusions"],1):
            checks.extend(measure_profile(shapes[f"Drawing extrusion {i}"],item,i))
    if plan.get("turned_parts"):
        from frame_drawing_turns_cad import measure_turned_part
        for i,item in enumerate(plan["turned_parts"],1):
            checks.extend(measure_turned_part(shapes[f"Drawing turn {i}"],item,i,shapes))
    if plan.get("radial_drills"):
        from frame_drawing_drills_cad import measure_drill
        for i,item in enumerate(plan["radial_drills"],1):
            checks.extend(measure_drill(shapes[item["host"]],item,i,params))
    if plan.get("drawn_tube_sections"):
        from frame_drawn_tube_sections_cad import measure_drawn_section
        for i,item in enumerate(plan["drawn_tube_sections"],1):
            n=item["member_index"]
            name=plan["side"]["members"][n-1]["name"]
            checks.extend(measure_drawn_section(shapes[f"{n:02d} {name}"],item,i))
    forming_index=0
    measured_choices=set()
    for i,plate in enumerate(plan["sections"].get("bridges",[]),1):
        for rib in plate.get("press_ribs",[]):
            if "forming_candidate" not in rib:
                continue
            from frame_forming_readback import measure_forming_station
            entry=next((r for r in plate.get("forming_candidates",[]) if r["id"]==rib["forming_candidate"]),None)
            if entry is None:
                raise ValueError("已选压筋失去两视图配准记录。")
            choice=(plate.get("source_feature_id"),entry["id"],rib["station_basis"])
            if choice in measured_choices:
                raise ValueError("同一板件的压筋站位被重复使用。")
            measured_choices.add(choice)
            forming_index+=1
            checks.extend(measure_forming_station(shapes[f"Stay bridge {i}"],plate,entry,rib["station_basis"],forming_index))
    expected_choices={(c["bridge"],c["candidate"],c["station_basis"]) for c in
                      plan.get("model_decision",{}).get("formed_plate_choices",[]) if c["station_basis"]!="defer"}
    if measured_choices!=expected_choices:
        raise ValueError("已选压筋站位与传入 CAD 的工件不一致。")
    return checks


def verify(directory):
    out=Path(directory).resolve()
    report=read(out/"validation.json")
    params=read(out/"parameters.json")
    plan=report["drawing_plan"]
    sha=hashlib.sha256((out/"frame.step").read_bytes()).hexdigest()
    if sha!=report["preview_step_sha256"]:
        raise ValueError("STEP identity does not match the generated preview")
    doc=App.newDocument("ReopenNewDrawing")
    try:
        Import.insert(str(out/"frame.step"),doc.Name)
        objects=[o for o in doc.Objects if o.TypeId=="Part::Feature"]
        shapes={o.Label:o.Shape for o in objects}
        if set(shapes)!={p["name"] for p in report["parts"]} or len(shapes)!=len(objects):
            raise ValueError("STEP component names/count differ from export")
        count=sum(len(shape.Solids) for shape in shapes.values())
        if not shapes or any(not s.isValid() or len(s.Solids)!=1 or s.Volume<=0 for s in shapes.values()):
            raise ValueError("STEP has invalid components or unbound geometry")
        head=axial_features(shapes["Head tube"])
        bb=axial_features(shapes["Bottom bracket"])
        left,right=shapes["Dropout L"].optimalBoundingBox(False),shapes["Dropout R"].optimalBoundingBox(False)
        negative,positive=sorted((left,right),key=lambda bounds:bounds.YMin)
        values={"head_length":head["length"],"head_od":head["od"],"head_id":head["id"],
                "bb_width":bb["length"],"bb_od":bb["od"],"bb_id":bb["id"],
                "rear_spacing":positive.YMin-negative.YMax,"dropout_thickness":right.YMax-right.YMin}
        expected=dict(params)
        landmark=plan["side"]["landmarks"]
        seat_axis=unit(xz(landmark["seat_top"])-xz(landmark.get("seat_bottom",landmark["bb"])))
        seat_cyls=[f.Surface for f in shapes["Seat tube"].Faces
                   if f.Surface.TypeId=="Part::GeomCylinder" and abs(f.Surface.Axis.dot(seat_axis))>.99999]
        if not seat_cyls:
            raise ValueError("Reopened seat tube has no cylindrical face along its drawing axis")
        values["seat_od"]=2*max(c.Radius for c in seat_cyls)
        # If the whole sleeve is reamed, the original stock bore is absent from the B-rep.
        reamed_through=(params.get("seat_ream_dia",0)>params["seat_od"]-2*params["seat_wall"] and
                       params.get("seat_ream_depth",0)>=(xz(landmark["seat_top"])-xz(landmark.get("seat_bottom",landmark["bb"]))).Length)
        if not reamed_through:
            values["seat_wall"]=values["seat_od"]/2-min(c.Radius for c in seat_cyls)
        for index,bridge in enumerate(plan["sections"].get("bridges",[]),1):
            if bridge.get("type")=="profile_joint_plate":
                from frame_detail_joints_cad import measure_plate
                measure_plate(shapes[f"Stay bridge {index}"],bridge,index,expected,values)
                continue
            faces=[f.Surface for f in shapes[f"Stay bridge {index}"].Faces if f.Surface.TypeId=="Part::GeomCylinder"]
            outer=[s.Radius for s in faces if abs(s.Axis.y)>.999999]
            if not outer: raise ValueError("Transverse bridge surface missing after STEP import")
            key=f"bridge_{index}_od"
            expected[key]=numeric(bridge["width_mm"])
            values[key]=2*max(outer)
            if bridge.get("hole_mm") and bridge.get("hole_axis_xz"):
                hole_dir=unit(xz(bridge["hole_axis_xz"]))
                bores=[s.Radius for s in faces if abs(s.Axis.dot(hole_dir))>.999999]
                if not bores: raise ValueError("Cross-drill surface missing after STEP import")
                key=f"bridge_{index}_hole"
                expected[key]=numeric(bridge["hole_mm"])
                values[key]=2*min(bores)
        hb=xz(landmark["head_bottom"])-xz(landmark["bb"])
        axis=unit(xz(landmark["head_top"])-xz(landmark["head_bottom"]))
        expected.update(head_bottom_x=hb.x,head_bottom_z=hb.z,head_angle=math.degrees(math.atan2(axis.z,abs(axis.x))))
        h=head["bottom"]-bb["mid"]
        values.update(head_bottom_x=h.x,head_bottom_z=h.z,head_angle=math.degrees(math.atan2(head["axis"].z,abs(head["axis"].x))))
        checks=[]
        for key,v in values.items():
            target=expected[key]
            checks.append({"field":key,"expected":round(target,5),"measured":round(v,5),
                           "unit":"deg" if key=="head_angle" else "mm","passed":abs(v-target)<=.08})
        groups=connection_groups(shapes)
        checks.extend(fittings.measure_fittings(plan,params,shapes))
        forming=any(c["station_basis"]!="defer" for c in plan.get("model_decision",{}).get("formed_plate_choices",[]))
        if forming or any(plan.get(k) for k in ("profile_extrusions","turned_parts","radial_drills",
                                                "drawn_tube_sections","eye_links","pivot_carriers")):
            checks.extend(_measure_drawing_features(shapes,plan,params))
            native=App.openDocument(str(out/"parametric.FCStd"))
            try:
                native_shapes={obj.Label:obj.Shape for obj in native.Objects if obj.TypeId=="Part::Feature"}
                checks.extend({**row,"field":"fcstd_"+row["field"]}
                              for row in _measure_drawing_features(native_shapes,plan,params))
            finally:
                App.closeDocument(native.Name)
        registration=fittings.registration_readback(plan,shapes)
        if plan['side'].get('lateral_axis')=='positive_y_rider_left':
            for label,y,expected in [('Dropout R',right.Center.y,-1),('Dropout L',left.Center.y,1)]:
                checks.append({'field':label+' rider side','expected':expected,'measured':1 if y>0 else -1 if y<0 else 0,
                               'unit':'sign(Y)','passed':expected*y>0})
            for row in registration:
                for field,value,expected in [('support side',row['host_station_y_mm'],{'R':-1,'L':1}.get(row['host_side'])),
                            ('end-view side',row['step_local_lateral_mm'],row['end_expected_lateral_normal_mm'][0])]:
                    if expected is None or abs(expected)<.2 or (field=='end-view side' and not row['end_lateral_observed']):continue
                    checks.append({'field':row['component']+' '+field,'expected':1 if expected>0 else -1,
                                   'measured':1 if value>0 else -1 if value<0 else 0,'unit':'sign(Y)','passed':value*expected>0})
        connected=len(groups)==1
        decision=plan.get("model_decision",{})
        partial=(decision.get("provenance")=="model_submitted" and decision.get("build_scope")=="partial"
                 and decision.get("workflow",{}).get("status")=="partial")
        return {"valid":all(c["passed"] for c in checks) and (connected or partial),
                "assembly_status":"connected" if connected else "incomplete_disconnected",
                "part_count":len(objects),"solid_count":count,
                "parameter_checks":checks,"step_sha256":sha,"connected":len(groups)==1,
                "fitting_registration":registration,
                "contact_tolerance_mm":.1,"connected_sets":groups,"closest_disconnections":closest_disconnections(shapes,groups),
                "kernel":report["kernel"],
                "bbox_mm":report["step_readback"]["bbox_mm"],"construction_notes":report["construction_notes"]}
    finally:
        App.closeDocument(doc.Name)


def cli():
    parser=argparse.ArgumentParser()
    parser.add_argument("action",choices=("build","verify"))
    parser.add_argument("input",type=Path)
    parser.add_argument("output",type=Path)
    args=parser.parse_args()
    if args.action=="build":
        build(read(args.input),args.output)
    else:
        write(args.output,verify(args.input))


if __name__=="__main__":
    # FCStd serializes the importable proxy module name across application sessions.
    from frame_new_kernel import cli as main
    main()
