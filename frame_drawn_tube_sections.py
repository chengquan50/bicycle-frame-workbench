"""Resolve actual, labeled cross-section curves selected by the model for a straight tube."""
from collections import defaultdict
import math
import re

from frame_agent_evidence import drawing_snapshot
from frame_detail_profiles import _cycles, _scope
from frame_profile_extrusions import (CONTOUR, REFERENCE, _order_loop, _references,
                                      _require, _select, _to_edges)


DRAWN_SECTION_SCHEMA = {
    "type":"object","additionalProperties":False,
    "properties":{
        "member":{"type":"string","pattern":"^member-[1-9][0-9]*$"},
        "outline":CONTOUR,
        "label":dict(REFERENCE,description="独立截面图旁的管名或剖视标识。"),
        "width_axis":dict(REFERENCE,description="可选，截面横向的图内直线，供旋转图使用。"),
        "use_finished_outline":{"type":"boolean","description":"显式采用有管名的原图成形外环宽高，纠正草案的原料直径或侧视推圆。明确的成形标注仍须一致。"},
        "stock_wall":dict(REFERENCE,description="可选，当前侧视管路附近的原料注记，仅用于公称壁厚；归属应在 reason 中说明。"),
        "section_up":{"type":"string","enum":["as_drawn","flipped"],
                      "description":"纸面截面上方对应车架局部上方，或需要翻转。"},
        "paper_right":{"type":"string","enum":["rider_left","rider_right"],
                       "description":"纸面横向正向安装到骑手哪侧。省略按骑手左侧，保留方向假设。"},
        "reason":{"type":"string","minLength":1,"maxLength":600}},
    "required":["member","outline","label","section_up","reason"],
    "description":"按当前图的独立闭合外壁构造直管。通常应与主体宽高相符；若主体以毛坯或侧视推圆，"
                  "可显式改用具名且有独立侧壁或尺寸支持的成形截面。按公称壁厚等距内偏，外包中心放在所选轴线上。"}


def section_refs(item):
    return [*item["outline"],item["label"],*(item[key] for key in ("width_axis","stock_wall") if item.get(key))]


def _caption(row):
    from frame_agent_plan import _plain
    return _plain(row).strip() if row["type"] in ("TEXT","MTEXT","ATTRIB") else ""


def _role(text):
    tag=re.sub(r"[\W_]+","",text).upper()
    return {"TT":"top","TOPTUBE":"top","上管":"top","上管截面":"top","DT":"down","DOWNTUBE":"down",
            "下管":"down","下管截面":"down","CS":"chainstay","SS":"seatstay"}.get(tag)


def _compatible_caption(member,caption):
    return not (_role(caption) and member.get("section") in ("top","down","seatstay","chainstay")
                and _role(caption)!=member["section"])


def _named(member,caption):
    return (_role(caption)==member.get("section") if _role(caption) else
            caption.casefold().strip()==member["name"].casefold().strip())


def _can_revise(member,size):
    profile=member.get("profile_evidence",{})
    if not (profile.get("round_from_side") or "stock_text" in profile):return False
    if any(key in profile for key in ("oval_text","oval_side_height","shared_with")):return False
    prior=member.get("draft_section_mm") or _width_height(member)
    return all(key not in profile or _fits([size[i]],[prior[i]]) for i,key in enumerate(("width_ref","height_ref")))


def _bounds(points):
    return [min(p[i] for p in points) for i in (0,1)]+[max(p[i] for p in points) for i in (0,1)]


def _distance(box,point):
    return math.hypot(*(max(0,box[i]-point[i],point[i]-box[i+2]) for i in (0,1)))


def _candidate_member(m):
    path=m.get("path",[])
    if m.get("role") not in ("main","brace") or len(path)<2: return False
    a,b=path[0],path[-1]
    length=math.dist(a,b)
    if length<=1.e-4:return False
    dx,dz=(b[i]-a[i] for i in (0,1))
    stations=[((p[0]-a[0])*dx+(p[1]-a[1])*dz)/length for p in path]
    return (all(abs((p[1]-a[1])*dx-(p[0]-a[0])*dz)/length<.02 for p in path)
            and all(t>s for s,t in zip(stations,stations[1:])))


def _width_height(member):
    w=member.get("width_mm") or member.get("diameter_mm")
    h=member.get("height_mm") or member.get("diameter_mm") or w
    return w,h


def _fits(drawn,target):
    return target and all(t and abs(d-t)<=max(.12,.004*t) for d,t in zip(drawn,target))


def _source(row):
    return {"handle":row["handle"],"occurrence":row["occurrence"],
            "placement":[{"handle":h,"row":r,"column":c} for h,r,c in _scope(row)]}


def _ref(row,lookup):
    return row["handle"] if len(lookup[row["handle"]])==1 else f"{row['handle']}@{row['occurrence']}"


def _stock_note(row,member,side):
    from frame_agent_plan import _plain,_STOCK
    match=_STOCK.search(_plain(row))
    if not match:return None
    xy=row.get("text_midpoint_xy") or row.get("anchor_xy")
    if not xy or "origin_drawing_xy" not in side:return None
    scale=side["drawing_unit_to_mm"]; origin=side["origin_drawing_xy"]
    q=[(xy[i]-origin[i])*scale*sign for i,sign in enumerate((side["x_sign"],side.get("z_sign",1)))]
    a,b=member["path"][0],member["path"][-1]
    dx,dz=b[0]-a[0],b[1]-a[1];length=math.hypot(dx,dz)
    t=max(0.,min(1.,((q[0]-a[0])*dx+(q[1]-a[1])*dz)/length**2))
    gap=math.dist(q,(a[0]+dx*t,a[1]+dz*t))
    cited=row["handle"] in member.get("handles",[])
    related=[m["name"] for m in side["members"] if m is not member and m.get("role")==member.get("role")
             and row["handle"] in m.get("handles",[])]
    if not cited and not related and gap>min(110.,max(15.,.24*length)):return None
    return {"wall_mm":float(match.group(2))*scale,"text":_plain(row),"member_cites_note":cited,
            "other_members_citing":related,"side_distance_mm":round(gap,2)}


def _side_wall_pair(rows,member,side,height):
    """Measure overlapping side-view segments straddling the real member axis at half height."""
    from frame_detail_profiles import _visible
    if "origin_drawing_xy" not in side:return []
    a,b=member["path"][0],member["path"][-1]
    length=math.dist(a,b);ux,uz=((b[j]-a[j])/length for j in (0,1))
    scale=side["drawing_unit_to_mm"];origin=side["origin_drawing_xy"]
    sx=side["x_sign"]*scale;sz=side.get("z_sign",1)*scale
    def coords(p):
        dx=(p[0]-origin[0])*sx-a[0];dz=(p[1]-origin[1])*sz-a[1]
        return (dx*ux+dz*uz,dz*ux-dx*uz)
    walls=[[],[]]
    tol=max(.35,.012*height)
    for r in rows:
        if r["type"] not in ("LINE","POLYLINE","LWPOLYLINE") or "cos_axis_xy" in r or not _visible(r):continue
        t,z=coords(r["start_xy"]);v,w=coords(r["end_xy"])
        if abs(w-z)>tol or abs(abs((z+w)/2)-height/2)>tol:continue
        lo,hi=sorted((t,v))
        walls[int(z>0)].append((max(0,lo),min(length,hi),r))
    matches=[(min(a1,b1)-max(a0,b0),ra,rb) for a0,a1,ra in walls[0] for b0,b1,rb in walls[1]
             if _scope(ra)==_scope(rb)]
    largest=max(matches,key=lambda value:value[0],default=None)
    return list(largest[1:]) if largest and largest[0]>.15*length else []


def _dimensions(rows,box,scale):
    """Independent linear dimensions with extension origins at the actual section extrema."""
    from frame_agent_plan import _plain,_uses_dimension_value
    found={}
    for row in rows:
        points=row.get("extension_points_xy",[])
        value=row.get("measurement_in_definition")
        if len(points)!=2 or not value or row.get("dimension_type") not in ("aligned","linear",None):continue
        if not _uses_dimension_value(_plain(row)):continue
        for i,key in enumerate(("width","height")):
            lo,hi=sorted(pt[i] for pt in points)
            size=box[i+2]-box[i]
            tol=max(.15/scale,.005*size)
            if max(abs(value-size),abs(lo-box[i]),abs(hi-box[i+2]))>tol:continue
            distance=max(_distance(box,point) for point in points)
            if distance>size:continue
            if key not in found or found[key][0]>distance:
                found[key]=(distance,row)
    return {key:row for key,(_,row) in found.items()}


def _extents(rows, project, u, v):
    """Find the exact bounding box along the two entered section axes, including arc extrema."""
    points=[]
    for row in rows:
        points.extend(project(row[key]) for key in ("start_xy","end_xy"))
        if "cos_axis_xy" not in row:
            continue
        a,b=row["cos_axis_xy"],row["sin_axis_xy"]
        start,sweep=row["start_parameter_rad"],row["sweep_rad"]
        for axis in (u,v):
            ac=sum(x*y for x,y in zip(axis,a));bs=sum(x*y for x,y in zip(axis,b))
            peak=math.atan2(bs,ac)
            for t in (peak,peak+math.pi):
                if ((t-start)*math.copysign(1.,sweep)) % math.tau<=abs(sweep)+1.e-10:
                    point=[c+x*math.cos(t)+y*math.sin(t) for c,x,y in zip(row["center_xy"],a,b)]
                    points.append(project(point))
    return _bounds(points)


def _wall(member,sections):
    value=member.get("wall_mm")
    if value is None and sections:
        stock=sections.get("sections",sections)
        key=member.get("section") or member.get("section_key") or member["role"]
        source=stock.get(key) or stock.get("top" if member["role"]=="main" else "brace",{})
        value=source.get("wall")
    if isinstance(value,dict):value=value.get("value")
    _require(isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value) and value>0,
             "该管截面缺少可用的管料壁厚；请先给主体方案引用管料或壁厚依据。")
    return value


def _resolve(lookup,side,p,sections=None,*,discovery=False):
    from frame_agent_plan import _schema
    _schema(p,DRAWN_SECTION_SCHEMA,"drawn_tube_section")
    i=int(p["member"].split("-")[1])
    _require(1<=i<=len(side["members"]),"截面需要引用本次方案中存在的 member 编号。")
    m=side["members"][i-1]
    _require(_candidate_member(m),"真形截面目前要求直线、恒截面的主梁或斜撑。")
    _require(not side.get("evidence",{}).get("revision"),"存在独立版次时，须先建立剖面与该版次的对应。")
    rows=[r for ref in p["outline"] for r in _select(lookup,ref,expand=True)]
    _require(len({id(r) for r in rows})==len(rows) and len({_scope(r) for r in rows})==1,
             "外截面不能重复引用同一条边或混用不同图块放置。")
    cap,=_select(lookup,p["label"]);caption=_caption(cap)
    _require(0<len(caption)<=80 and "anchor_xy" in cap and _compatible_caption(m,caption),
             "截面标识不存在、与管件类型冲突或不是局部剖面文字。")
    coords=[pt for r in rows for pt in (r["bounds_xy"][:2],r["bounds_xy"][2:])]
    box=_bounds(coords)
    _require(_distance(box,cap["anchor_xy"])<=2.25*max(box[2]-box[0],box[3]-box[1]) and
             (not _scope(cap) or _scope(cap)==_scope(rows[0])),"截面文字不属于该局部视图。")
    u=[1.,0.]; extra=[]
    if p.get("width_axis"):
        axis,=_select(lookup,p["width_axis"])
        _require(axis["type"]=="LINE" and _distance(box,axis["start_xy"])<=max(box[2]-box[0],box[3]-box[1])
                 and _distance(box,axis["end_xy"])<=max(box[2]-box[0],box[3]-box[1]),
                 "截面方向基准必须是局部直线。")
        length=math.dist(axis["end_xy"],axis["start_xy"])
        _require(length>0,"截面方向基准长度为零。")
        u=[(axis["end_xy"][j]-axis["start_xy"][j])/length for j in (0,1)];extra=[axis]
    v=(-u[1],u[0]);scale=side.get("drawing_unit_to_mm",1.)
    _require(math.isfinite(scale) and scale>0,"截面需要正的单位换算系数。")
    origin=box[:2]
    def project(q):
        dx,dy=(q[j]-origin[j] for j in (0,1))
        return [(dx*u[0]+dy*u[1])*scale,(dx*v[0]+dy*v[1])*scale]
    edges=_order_loop([{k:project(pt) for k,pt in e.items()} for r in rows for e in _to_edges(r)])
    bounds=_extents(rows,project,u,v)
    size=[bounds[j+2]-bounds[j] for j in (0,1)]
    draft=m.get("draft_section_mm") or _width_height(m)
    conflict=not _fits(size,draft)
    support=[];dim_proof={}
    if conflict and _named(m,caption):
        flat=[r for group in lookup.values() for r in group]
        support=_side_wall_pair(flat,m,side,size[1])
        dim_proof=_dimensions([r for r in flat if r["type"]=="DIMENSION" and
                               (not _scope(r) or _scope(r)==_scope(rows[0]))],box,scale) if not p.get("width_axis") else {}
    corroborated=bool(support or len(dim_proof)==2)
    may_revise=_named(m,caption) and _can_revise(m,size) and corroborated
    _require(discovery or not conflict or (p.get("use_finished_outline") and may_revise),
             f"原图截面量得 {size[0]:.3f} × {size[1]:.3f} mm，与已选管径不符。请核对截面、方向和归属。")
    center=[(bounds[j]+bounds[j+2])*.5 for j in (0,1)]
    rider_left=1 if side.get("lateral_axis")=="positive_y_rider_left" else -1
    sign=[rider_left*(-1 if p.get("paper_right")=="rider_right" else 1),-1 if p["section_up"]=="flipped" else 1]
    local=[{k:[(q[j]-center[j])*sign[j] for j in (0,1)] for k,q in edge.items()} for edge in edges]
    refs=[_source(r) for r in [*rows,cap,*extra,*support,*dim_proof.values()]]
    if p.get("stock_wall"):
        wall_row,=_select(lookup,p["stock_wall"])
        note=_stock_note(wall_row,m,side)
        _require(note is not None,"壁厚须取自本次侧视管件所引用或实际管路附近的管料注记。")
        wall=note["wall_mm"]
        _require(m.get("wall_mm") is None or math.isclose(wall,m["wall_mm"],abs_tol=.03),
                 "该管已有壁厚与所选用料注记矛盾。")
        refs.append(_source(wall_row))
    else:
        try:wall=_wall(m,sections)
        except ValueError:
            if not discovery:raise
            wall=None
    _require(discovery or 2*wall<min(size),"管料壁厚超过截面可容纳的范围。")
    assumptions=["独立截面按外包中心落在管轴上；安装上下、左右方向由模型判读，剖视方向须另核。",
                 "内壁由名义壁厚等距偏移；原图外形实测不能单独证明制造后的各处壁厚。"]
    if abs(m["path"][-1][0]-m["path"][0][0])<1.e-8:
        assumptions.append("该管轴竖直，截面平面内无向上的方向；按局部竖轴指向车型前方（+X）定位。")
    if p.get("stock_wall"):
        assumptions.append(f"采用所选原料注记 {wall:g} mm 为公称壁厚；相邻注记与本件的归属仍由读图者判断。")
    elif m.get("wall_mm") is None and wall is not None:
        assumptions.append(f"壁厚 {wall:g} mm 沿用当前主体方案所选管料，尚无该管件单独的壁厚证据。")
    return {"name":m["name"],"member_index":i,"edges_uv":local,"width_mm":size[0],"height_mm":size[1],
            "draft_section_mm":list(draft),"size_conflict":conflict,"can_revise":may_revise,
            "corroborated":corroborated,"side_wall_handles":[r["handle"] for r in support],
            "wall_mm":wall,"path_xz":[m["path"][0],m["path"][-1]],"caption":caption,
            "handles":list(dict.fromkeys(r["handle"] for r in refs)),"source_refs":refs,"reason":p["reason"],
            "assumptions":assumptions}


def resolve_drawn_sections(dxf,side,proposals,sections=None):
    _require(isinstance(proposals,list) and len(proposals)<=24,"真形管截面项目应为不超过24项的数组。")
    if not proposals:return []
    lookup=_references(drawing_snapshot(dxf)[1])
    specs=[_resolve(lookup,side,p,sections) for p in proposals]
    _require(len({s["member_index"] for s in specs})==len(specs),"同一管件不可提交两个互相竞争的截面。")
    return specs


def tube_section_candidates(dxf,side,sections=None):
    """Match measured extents of placed closed outlines to selected members; require a local caption."""
    rows=drawing_snapshot(dxf)[1];lookup=_references(rows);scale=side.get("drawing_unit_to_mm",1.)
    members=[(i,m,_width_height(m)) for i,m in enumerate(side.get("members",[]),1) if _candidate_member(m)]
    candidates=[]
    if not members or side.get("evidence",{}).get("revision") or not math.isfinite(scale) or scale<=0:
        return {"items":[],"matched":0,"scope":"仅检查单位已知且能关联当前版次的有截面宽高的直线主梁或斜撑。"}
    groups=defaultdict(list);labels=[];dimensions=[];stock_rows=[]
    for row in rows:
        if row["type"]=="DIMENSION":dimensions.append(row)
        if row["type"] in ("TEXT","MTEXT","ATTRIB"):
            caption=_caption(row)
            if 0<len(caption)<=32 and "anchor_xy" in row and any(c.isalpha() for c in caption):
                labels.append((row,caption))
        elif row["type"] in ("LINE","ARC","POLYLINE","LWPOLYLINE") and "start_xy" in row:
            groups[_scope(row),row.get("effective_layer")].append(row)
        if row["type"] in ("TEXT","MTEXT","ATTRIB","DIMENSION"):
            from frame_agent_plan import _plain,_STOCK
            if _STOCK.search(_plain(row)):stock_rows.append(row)
    for group in groups.values():
        for order,_ in _cycles(group)[0]:
            loop=[r for r,_ in order]
            if len(loop)<2 or len(loop)>96:continue
            box=_bounds([p for r in loop for p in (r["bounds_xy"][:2],r["bounds_xy"][2:])])
            w,h=box[2]-box[0],box[3]-box[1]
            for i,m,size in members:
                fits=bool(_fits([w*scale,h*scale],size))
                near=sorted(((0 if _role(c) else 1,_distance(box,r["anchor_xy"]),r["handle"],r,c)
                             for r,c in labels if _compatible_caption(m,c) and (not _scope(r) or _scope(r)==_scope(loop[0]))
                             and (fits or _named(m,c)) and _distance(box,r["anchor_xy"])<=2.25*max(w,h)),key=lambda t:t[:3])
                if not near:continue
                cap,caption=near[0][-2:];refs=[]
                # A detached end view has a nearby external caption. An assembly or title block
                # can enclose many nearby captions; that cannot justify replacing the draft's size.
                if not fits and _distance(box,cap["anchor_xy"])==0:continue
                if not fits and math.hypot(w,h)*scale>=math.dist(m["path"][0],m["path"][-1]):continue
                for r in loop:
                    ref=_ref(r,lookup)
                    if r["type"] in ("POLYLINE","LWPOLYLINE") and any(h.split("@")[0]==r["handle"] for h in refs):continue
                    refs.append(ref)
                proposal={"member":f"member-{i}","outline":refs,"label":_ref(cap,lookup),
                          "section_up":"as_drawn","paper_right":"rider_left",
                          "reason":f"局部标识 {caption}，原图闭环宽高与管件匹配；安装方向仍待核对。"}
                try:spec=_resolve(lookup,side,proposal,sections,discovery=True)
                except ValueError:continue
                if spec["size_conflict"] and not spec["corroborated"]:continue
                stock=[]
                for r in stock_rows:
                    note=_stock_note(r,m,side)
                    if note:stock.append((not note["member_cites_note"],note["side_distance_mm"],r,note))
                stock.sort(key=lambda x:(x[0],not x[3]["other_members_citing"],x[1]))
                dims=_dimensions([r for r in dimensions if not _scope(r) or _scope(r)==_scope(loop[0])],box,scale)
                card={"member":proposal["member"],"member_name":m["name"],"proposal":proposal,
                    "label_text":caption,"width_mm":round(spec["width_mm"],4),"height_mm":round(spec["height_mm"],4),
                    "edge_count":len(spec["edges_uv"]),"handles":spec["handles"],"source_refs":list(spec["source_refs"]),
                    "draft_section_mm":spec["draft_section_mm"],"status":"draft_conflict" if spec["size_conflict"] else "size_agrees",
                    "corroborating_side_walls":spec["side_wall_handles"],
                    "local_dimensions":{k:{"ref":_ref(r,lookup),"mm":round(r["measurement_in_definition"]*scale,4)}
                                        for k,r in dims.items()}}
                card["source_refs"].extend(_source(r) for r in dims.values())
                if spec["size_conflict"]:
                    proposal["reason"]=f"具名截面 {caption} 的实测宽高与当前草案冲突，须复核独立图证和安装方向。"
                    if spec["can_revise"]:
                        proposal["use_finished_outline"]=True
                        card["action"]="草案用了毛坯直径或侧视推圆。核对本图标识和成形外环；认可时显式提交 use_finished_outline=true，记录推翻初判的依据。"
                    else:
                        card["action"]="此环与主体证据冲突；先核对标注、剖视归属和主体 profile，尚不可覆盖明确的成形尺寸。"
                if not spec["wall_mm"] or (m.get("wall_mm") is None and stock):
                    card["wall_choices"]=[{"ref":_ref(r,lookup),**note} for _,_,r,note in stock]
                    card["source_refs"].extend(_source(r) for _,_,r,_ in stock)
                    card["wall_instruction"]="比较原文与管轴的归属；用 stock_wall 明确选择可支持的公称壁厚，写明归属是否待核。"
                    if stock and not stock[0][0] and sum(not x[0] for x in stock)==1:
                        proposal["stock_wall"]=_ref(stock[0][2],lookup)
                candidates.append(card)
    matches=defaultdict(list)
    for candidate in candidates:
        matches[tuple(candidate["proposal"]["outline"])].append(candidate["member"])
    for candidate in candidates:
        competing=matches[tuple(candidate["proposal"]["outline"])]
        if len(competing)>1:
            candidate["matching_members"]=competing
            candidate["registration_note"]="同一端面与多根管的尺寸相符，须靠标注或剖切位置判断归属。"
    return {"items":candidates,"matched":len(candidates),
            "scope":"尺寸与邻近标识匹配的真实截面候选。请核对所属管件与安装朝向，在方案中主动选用。"}
