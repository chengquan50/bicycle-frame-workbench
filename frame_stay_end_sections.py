"""Register changing stay sections from traceable wall pairs in two projections."""
import math
import re

import numpy as np


def _vec(x):
    return np.asarray(x,dtype=float)


def _norm(x):
    return float(np.linalg.norm(x))


def _perp(x):
    return np.array([-x[1],x[0]])


def _edges(raw):
    return [r for r in raw if "start_xy" in r and not r.get("centerline") and not r.get("annotation_edge")]


def _adjacent(rows, point, scope, avoid, axis):
    hits=[]
    for row in rows:
        if row["handle"] in avoid or row["scope"]!=scope:continue
        for a,b in (("start_xy","end_xy"),("end_xy","start_xy")):
            far=_vec(row[b])
            if _norm(_vec(row[a])-point)<.13 and (far-point)@axis>.25:
                hits.append((row,far))
    return hits


def _elevation(member,side,rows):
    profile=member.get("path",[])
    if len(profile)<2:return None
    orientation=_vec([side.get("x_sign",1),side.get("z_sign",1)])
    # Stay paths are ordered from the front assembly to the rear plate.
    end=_vec(profile[-1])*orientation+side["origin_drawing_xy"]
    upstream=_vec(profile[-2])*orientation+side["origin_drawing_xy"]
    axis=upstream-end;length=_norm(axis)
    if length<5:return None
    axis/=length; normal=_perp(axis)
    body=member.get("height_mm");width=member.get("width_mm")
    if not body or not width:return None
    found=[]
    for cap in rows:
        if "center_xy" in cap:continue
        a,b=_vec(cap["start_xy"]),_vec(cap["end_xy"])
        if _norm((a+b)/2-end)>.22 or abs((a-b)@axis)>.18:continue
        tip=abs((a-b)@normal)
        if not 2*member["wall_mm"]<tip<body-.35:continue
        flanks=[_adjacent(rows,p,cap["scope"],{cap["handle"]},axis) for p in (a,b)]
        if not all(len(hits)==1 for hits in flanks):continue
        (left,x),(right,y)=[hits[0] for hits in flanks]
        shoulder=_norm(x-y);dist=float(((x+y)/2-end)@axis)
        if (abs((x-y)@axis)>.25 or abs(shoulder-body)>.4 or not tip<dist<length-.1 or
            abs(((x+y)/2-end)@normal)>.2 or "center_xy" in left or "center_xy" in right):continue
        shoulder_line=[g for g in rows if g["scope"]==cap["scope"] and "center_xy" not in g and
                       min(max(_norm(_vec(g[k])-x),_norm(_vec(g[z])-y))
                           for k,z in (("start_xy","end_xy"),("end_xy","start_xy")))<.15]
        if len(shoulder_line)!=1:continue
        found.append((end,axis,dist,tip,shoulder,[cap,left,right,shoulder_line[0]]))
    return found[0] if len(found)==1 else None


def _trace(rows,cap,p,axis,origin,normal,distance):
    history={cap["handle"]}; points=[(float((p-origin)@axis),float((p-origin)@normal))]
    handles=[]
    for _ in range(64):
        hits=_adjacent(rows,p,cap["scope"],history,axis)
        if len(hits)!=1:break
        row,far=hits[0]
        if "center_xy" in row:
            from frame_infer_sections import _poly_points
            # Sample the true arc for transverse intersections; backwards depends on connectivity.
            samples=_poly_points(row,math.dist(row["end_xy"],p)<.13)
        else:samples=[p,far]
        proposed=[(float((_vec(x)-origin)@axis),float((_vec(x)-origin)@normal)) for x in samples[1:]]
        if not proposed or any(b[0]<=a[0] for a,b in zip([points[-1]]+proposed,proposed)):break
        points.extend(proposed); handles.append(row["handle"]); history.add(row["handle"]);p=far
        if points[-1][0]>=distance-.1:break
    return points,handles


def _auxiliary(view,end,axis,elevation,member,rows):
    l,n,origin=map(_vec,(view["l"],view["n"],view["origin"]))
    if axis@l<.995:return None
    # The side and unfolded view share longitudinal drawing coordinates.
    station=float((end-origin)@l); base=origin+l*station
    dist,tip,body=elevation
    choices={-1:[],1:[]}
    for cap in rows:
        if "center_xy" in cap or cap["scope"][:len(view["scope"])]!=view["scope"]:continue
        a,b=_vec(cap["start_xy"]),_vec(cap["end_xy"])
        cm=(a+b)/2; w=_norm(b-a)
        if abs((cm-base)@l)>.35 or w<=2*member["wall_mm"] or w>=member["width_mm"]-.25:continue
        if abs((a-b)@l)>.25*w or (a-base)@n*((b-base)@n)<=0:continue
        offset=float((cm-base)@n)
        if abs(abs(offset)-view["gap"]/2)>max(member["width_mm"],tip):continue
        traces=[_trace(rows,cap,p,l,base,n,dist) for p in (a,b)]
        if not all(len(points)>1 for points,_ in traces):continue
        choices[1 if offset>0 else -1].append((w,abs(offset),traces,cap))
    if any(len(v)!=1 for v in choices.values()):return None
    left,right=choices[1][0],choices[-1][0]
    a_scope,b_scope=left[3]["scope"],right[3]["scope"]
    if len(a_scope)!=len(b_scope) or a_scope[:-1]!=b_scope[:-1]:return None
    if abs(left[0]-right[0])>.2 or abs(left[1]-right[1])>.25:return None
    # Without a signed view orientation, retain only stations where both
    # depicted hands independently support the same width and centre offset.
    samples=sorted({round(u,5) for choice in (left,right) for points,_ in choice[2] for u,_ in points
                    if 1.<u<dist-.5})
    def reading(choice,u):
        flanks=[np.asarray(points) for points,_ in choice[2]]
        if any(u<line[0,0] or u>line[-1,0] for line in flanks):return None
        ordinates=[float(np.interp(u,line[:,0],line[:,1])) for line in flanks]
        return abs(ordinates[1]-ordinates[0]),abs(sum(ordinates)/2)
    stations=[dict(distance_mm=0.,width_mm=round((left[0]+right[0])/2,5),height_mm=round(tip,5),
                   lateral_mm=round((left[1]+right[1])/2,5))]
    for u in samples:
        a,b=reading(left,u),reading(right,u)
        if a is None or b is None or abs(a[0]-b[0])>.35 or abs(a[1]-b[1])>.35:continue
        width=(a[0]+b[0])/2
        if not 2*member["wall_mm"]<width<member["width_mm"]*1.3:continue
        if u-stations[-1]["distance_mm"]<1.:continue
        stations.append(dict(distance_mm=u,width_mm=round(width,5),height_mm=round(tip+(body-tip)*u/dist,5),
                             lateral_mm=round((a[1]+b[1])/2,5)))
    stations.append(dict(distance_mm=round(dist,5),width_mm=member["width_mm"],height_mm=round(body,5),lateral_mm=None))
    handles=list(view["handles"])
    for _,_,traces,cap in (left,right):
        handles.extend(p[0] for p in cap["scope"]);handles.append(cap["handle"])
        for _,walls in traces:handles.extend(walls)
    return stations,handles


def taper_annotations(dxf):
    """Read placed notes giving a round end diameter and the length of the taper."""
    from frame_agent_evidence import drawing_snapshot
    from frame_agent_plan import _plain
    from frame_detail_profiles import _scope
    found=[]
    pattern=r"\s*TP\s*[ØΦ]\s*(\d+(?:\.\d+)?)\s*[*×X]\s*(\d+(?:\.\d+)?)\s*L\s*"
    for row in drawing_snapshot(dxf)[1]:
        if row["type"] not in ("TEXT","MTEXT","ATTRIB") or "anchor_xy" not in row:continue
        m=re.fullmatch(pattern,_plain(row),re.I)
        if m:
            found.append((float(m[1]),float(m[2]),row["anchor_xy"],row["handle"],_scope(row)))
    return found


def _dimensioned_taper(side_view,member,notes):
    end,axis,dist,tip,body,materials=side_view
    hits=[]
    for diameter,length,point,handle,scope in notes:
        if scope!=materials[0]["scope"] or abs(diameter-tip)>.15 or abs(length-dist)>max(.25,.005*length):
            continue
        offset=_vec(point)-end
        if 0<=offset@axis<=dist and abs(offset@_perp(axis))<=body:
            hits.append((diameter,handle))
    if len(hits)!=1:return None
    dia,handle=hits[0]
    # No auxiliary station has certified a Y offset. The kernel keeps the route
    # already selected by the model. Only the measured endpoint is asserted round.
    stations=[dict(distance_mm=0.,width_mm=dia,height_mm=round(tip,5),lateral_mm=None),
              dict(distance_mm=round(dist,5),width_mm=member["width_mm"],height_mm=round(body,5),lateral_mm=None)]
    return stations,[handle]


def infer_stay_ends(side,raw,views,taper_notes=()):
    if not side.get("origin_drawing_xy") or not (views or taper_notes):return {}
    rows=_edges(raw);out={}
    roles=[m.get("role") for m in side.get("members",[])]
    for m in side.get("members",[]):
        role=m["role"]
        if role not in ("seatstay","chainstay") or roles.count(role)!=1 or not m.get("wall_mm"):continue
        route=m.get("path",[])
        if len(route)<2:continue
        axle=side.get("landmarks",{}).get("rear_axle")
        if axle is not None and _norm(_vec(route[0])-axle)<_norm(_vec(route[-1])-axle):
            m={**m,"path":list(reversed(route))}
        side_view=_elevation(m,side,rows)
        source_axis=None
        selected_end=_vec(m["path"][-1])
        if side_view is None:
            # An added station beyond a witnessed closure invalidates the plan.
            # Recover the physical termination from a model-cited centerline.
            orientation=_vec([side.get("x_sign",1),side.get("z_sign",1)])
            candidates=[]; selected=[]
            front=_vec(m["path"][0]); travel=_vec(m["path"][-1])-front
            if _norm(travel)<1:continue
            travel/=_norm(travel)
            for g in raw:
                if not g.get("centerline") or "center_xy" in g:continue
                points=[((_vec(g[k])-side["origin_drawing_xy"])*orientation).tolist() for k in ("start_xy","end_xy")]
                points.sort(key=lambda pt:_norm(_vec(pt)-front))
                axis=_vec(points[1])-points[0]; span=_norm(axis)
                if (span<1 or (axis/span)@travel<.98 or
                    _norm(_vec(points[0])-front)>max(1.,m["height_mm"])):continue
                result=_elevation({**m,"path":points},side,rows)
                if result is None:continue
                candidates.append((result,g["handle"]))
                if g["handle"] in m.get("handles",[]):selected.append((result,g["handle"]))
            unique=selected or candidates
            if len(unique)!=1:continue
            side_view,source_axis=unique[0]
        end,axis,dist,tip,body,materials=side_view
        main_scope=materials[0]["scope"]
        matches=[(r,view["gap"]) for view in views
                 if (not main_scope or not view["scope"] or main_scope[0]==view["scope"][0])
                 and (r:=_auxiliary(view,end,axis,(dist,tip,body),m,rows))]
        if len(matches)>1:continue
        if matches:
            (stations,handles),spacing=matches[0]
            basis="two_views"
            method="侧视肩线与收缩双壁连接到端封口；展开视图在相同终站的两侧封口及后续管壁独立确定宽度、横移。"
            assumption="两视图给出宽和高，截面采用椭圆近似。未配准左右方向的局部差异保留待核。"
        else:
            recovered=_dimensioned_taper(side_view,m,taper_notes)
            if not recovered:continue
            stations,handles=recovered
            spacing=None  # the primary view has no registered lateral stations
            basis="dimensioned_taper"
            method="TP注记端径和渐缩长度分别匹配端封口、肩线及两条连续渐缩壁。两端之间的侧视高度来自原图。"
            assumption="端径和轴向位置有图证；中间横向宽度按端径与主体宽度线性过渡，沿已选横移路径安装。"
        orientation=_vec([side.get("x_sign",1),side.get("z_sign",1)])
        handles=[g["handle"] for g in materials]+[w[0] for g in materials for w in g["scope"]]+handles
        if source_axis:handles.append(source_axis)
        physical=(end-side["origin_drawing_xy"])*orientation
        out[role]=dict(side_end_xz=np.round(physical,6).tolist(),axis_toward_front_xz=(axis*orientation).tolist(),
                       source_rear_spacing_mm=spacing,shoulder_distance_mm=round(dist,5),handles=list(dict.fromkeys(handles)),
                       sides={k:{"stations":stations} for k in ("positive","negative")},
                       basis=basis,method=method,assumption=assumption)
        error=_norm(selected_end-physical)
        if error>.35:
            out[role]["placement_conflict"]=dict(proposed_end_xz=selected_end.tolist(),error_mm=round(error,4),
                                                side_cap_handle=materials[0]["handle"],axis_handle=source_axis)
    return out



def guide_station_symbols(guides,sections,visible_walls):
    """Establish a drafting convention from two actual insertions on one continuous wall."""
    stations=[]
    for g in guides:
        host=sections.get(g.get("member_role"))
        if not host or host.get("basis")!="dimensioned_taper" or host.get("placement_conflict") or not g.get("host_side"):
            continue
        proof=g.get("registration_constraints",{})
        sig=proof.get("side_handles",[])
        if len(sig)<5 or not proof.get("end_handles"):
            continue
        p=_vec(g["side_center_xz"])
        axis=_vec(g["axis_xz"])
        hits=[]
        for handle,a,b,scope in visible_walls:
            d=b-a
            length=_norm(d)
            if length<3*g["length_mm"] or abs(d@axis)/length<.985:
                continue
            along=(p-a)@d/(length*length)
            if 0<along<1 and _norm(a+along*d-p)<=.08:
                hits.append((handle,a,b,scope))
        if len(hits)!=1:
            continue
        d=float((_vec(g["axis_foot_xz"])-host["side_end_xz"])@_vec(host["axis_toward_front_xz"]))
        if d<=0:
            continue
        section=host["sides"]["positive"]["stations"]
        radius=float(np.interp(d,[s["distance_mm"] for s in section],[s["height_mm"]/2 for s in section]))
        if abs(abs(g["side_normal_offset_mm"])-radius)>.08:
            continue
        stations.append((g,host,hits[0],d,radius,frozenset(sig[1:]),frozenset(proof["end_handles"])))
    supported={}
    for g,host,wall,d,radius,sig,end in stations:
        if not d<host["shoulder_distance_mm"] or wall[0] not in host["handles"]:
            continue
        witnesses=[]
        for other,neighbor,other_wall,station,other_radius,other_sig,other_end in stations:
            if (neighbor is not host or sig!=other_sig or end!=other_end or g["host_side"]!=other["host_side"]
                    or g["side_normal_offset_mm"]*other["side_normal_offset_mm"]<=0
                    or station<=host["shoulder_distance_mm"] or abs(radius-other_radius)<.5
                    or wall[0]==other_wall[0] or wall[3]!=other_wall[3]):
                continue
            if min(_norm(a-b) for a in wall[1:3] for b in other_wall[1:3])<=.08:
                witnesses.append({"side_instances":[g["handles"][0],other["handles"][0]],
                    "wall_handles":[wall[0],other_wall[0]],"source_radii_mm":[round(radius,4),round(other_radius,4)],
                    "symbol_axis_offsets_mm":[g["side_normal_offset_mm"],other["side_normal_offset_mm"]]})
        if len(witnesses)==1:
            supported[id(g)]=witnesses[0]
    return supported


def register_guide_on_formed_host(item,section,station_witness=None):
    """Transfer an explicitly drawn guide attachment from the nominal section
    to its measured tapered host, retaining the actual diameter of the guide."""
    if not item.get("stepped_profile") or section.get("placement_conflict"):return True
    side_station=_vec(item["axis_foot_xz"])
    d=float((side_station-section["side_end_xz"])@_vec(section["axis_toward_front_xz"]))
    if not 0<d<section["shoulder_distance_mm"]:return True
    nominal=_vec(item["host_section_wh_mm"])/2
    center=_vec(item["section_center_offsets_mm"])
    stations=section["sides"]["positive"]["stations"]
    xs=[s["distance_mm"] for s in stations]
    semi=_vec([np.interp(d,xs,[s[field] for s in stations])/2 for field in ("width_mm","height_mm")])
    angles=np.linspace(0,math.tau,1441)
    directions=np.column_stack([np.cos(angles),np.sin(angles)])
    idx=int(np.argmin(np.linalg.norm(directions*nominal-center,axis=1)))
    contact=directions[idx]
    outward=contact/semi;outward/=np.linalg.norm(outward)
    registered=contact*semi+(item["od_mm"]/2)*outward
    disagreement=abs(registered[1]-item["side_normal_offset_mm"])
    if disagreement>max(.5,item["od_mm"]*.28) and not station_witness:return False
    item["nominal_section_center_offsets_mm"]=item["section_center_offsets_mm"]
    item["section_center_offsets_mm"]=np.round(registered,5).tolist()
    item["host_section_wh_mm"]=np.round(2*semi,5).tolist()
    item["registration_constraints"].update(
        formed_section_width_height_mm=item["host_section_wh_mm"],formed_station_from_tip_mm=round(d,5),
        formed_normal_disagreement_mm=round(disagreement,4),formed_end_handles=section["handles"])
    item["handles"]=list(dict.fromkeys(item["handles"]+section["handles"]))
    if station_witness:
        item["registration_constraints"]["station_only_side_symbol"]=station_witness
        item["handles"]=list(dict.fromkeys(item["handles"]+station_witness["wall_handles"]+station_witness["side_instances"]))
        item["assumptions"].append("两个同图块、同手性安装符号的中心分别落在实测渐缩壁和与之相连的直管壁上。"
                                   "侧视符号给轴向站位，实际孔心按独立端视的安装方向配准到局部管面。")
    item["assumptions"].append("安装站位于已实测缩口段；按端视母材截面的接触方向映射到局部宽高，"
                               f"按图示支架外径贴合。与侧视标记的法向差 {disagreement:.2f} mm。")
    return True
