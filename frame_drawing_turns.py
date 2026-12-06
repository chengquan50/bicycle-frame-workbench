"""Register stepped rotational details between a silhouette and an independent end view."""
import math
from collections import defaultdict

from frame_agent_evidence import drawing_snapshot
from frame_detail_profiles import _cycles, _scope, _visible
from frame_infer_sections import _inside, _projection_views, _read_annotations
from frame_profile_extrusions import REFERENCE, _order_loop, _references, _require, _select


TURNED_PART_SCHEMA = {
    "type":"object","additionalProperties":False,
    "properties":{
        "name":{"type":"string","minLength":1,"maxLength":80},
        "axis":dict(REFERENCE,description="侧视阶梯实体的轴向中心直线，需有成对可见侧壁、肩和端面。"),
        "end_ring":dict(REFERENCE,description="同一零件在独立端视图中的可见圆。多次放置请指定 @occurrence。"),
        "registration":dict(REFERENCE,description="展开视图中面中心线，或两侧板边支持的开档线性标注。"),
        "spacing":dict(REFERENCE,description="可选，成对零件两个端面圆心之间的线性尺寸。每个端圈对应一件。"),
        "station_basis":{"type":"string","enum":["side_profile"],"description":"若两视图纵向站位有微小矛盾，可显式选实测主视轴。仅接受有叉片中面、两端圆组、精确对称间距及唯一侧影共同支持的配对。返回实际差异。"},
        "fit_hidden_to":{"type":"string","pattern":"^member-[1-9][0-9]*$","description":"可选。仅在两投影都支持贴装时，限定在重合足迹内向该宿主补最小安装余量，记录为工程近似。省略时严格保留图面原件。"},
        "left_in_view":{"type":"string","enum":["left","right"],"description":"整幅辅助投影的观察方向，同幅图所有构件必须一致。零件所在侧由端圆 occurrence 决定；对称双件可都省略本字段。"},
        "reason":{"type":"string","minLength":1,"maxLength":600}},
    "required":["name","axis","end_ring","registration","reason"],
    "description":"用相连双壁及端/肩测各段长度，独立端视圆验证直径；未画出的安装角、底座内侧凹形或螺纹需另行核实。"}


def turned_refs(proposal):
    return [proposal[k] for k in ("axis","end_ring","registration","spacing") if k in proposal]


def _dot(p,q):
    return sum(x*y for x,y in zip(p,q))


def _delta(a,b):
    return tuple(x-y for x,y in zip(a,b))


def _unit(a,b):
    v=_delta(b,a)
    n=math.hypot(*v)
    _require(n>1.e-8,"投影基准长度为零。")
    return tuple(x/n for x in v)


def _normal(v):
    return -v[1],v[0]


def _centerline(r):
    style=" ".join(str(r.get(k,"")) for k in ("layer","linetype","effective_layer","effective_linetype")).upper()
    return (r["type"] in ("LINE","POLYLINE","LWPOLYLINE") and "cos_axis_xy" not in r and
            any(t in style for t in ("CENTER","CENTRE","中心","中线","軸線","轴线","AXIS","ISO04")))


def _ref(r):
    return f"{r['handle']}@{r.get('occurrence',0)}"


def _circle_radius(r):
    if r.get("type")!="CIRCLE" or not _visible(r):
        return None
    a,b=r["cos_axis_xy"],r["sin_axis_xy"]
    radius=math.hypot(*a)
    if radius<1.e-7 or abs(radius-math.hypot(*b))>radius*1.e-5 or abs(_dot(a,b))>radius*radius*1.e-5:
        return None
    return radius


def _profile(axis,rows,tol):
    _require(_centerline(axis),"回转轴须是原图带中心线型或中心图层的直线。")
    o=axis["start_xy"]
    t=_unit(o,axis["end_xy"]); n=_normal(t); length=math.dist(o,axis["end_xy"])
    walls=[]; caps=[]
    for row in rows:
        if row["type"] not in ("LINE","POLYLINE","LWPOLYLINE") or "cos_axis_xy" in row or not _visible(row):
            continue
        a,b=(_delta(row[k],o) for k in ("start_xy","end_xy"))
        x,z=(_dot(a,t),_dot(a,n)); xx,zz=(_dot(b,t),_dot(b,n))
        if min(x,xx)<-tol or max(x,xx)>length+tol or max(abs(z),abs(zz))>length:
            continue
        if abs(z-zz)<=tol and abs(x-xx)>tol and abs(z+zz)>2*tol:
            walls.append((min(x,xx),max(x,xx),(z+zz)/2,row))
        elif abs(x-xx)<=tol and abs(z-zz)>tol:
            caps.append(((x+xx)/2,min(z,zz),max(z,zz),row))
    pairs=[]
    for lo,hi,rad,ra in walls:
        if rad<=0: continue
        for low,high,neg,rb in walls:
            if max(abs(lo-low),abs(hi-high),abs(rad+neg))<=tol:
                pairs.append(((lo+low)/2,(hi+high)/2,(rad-neg)/2,ra,rb))
    pairs.sort(key=lambda p:(p[0],p[1],p[2]))
    bands=[]
    traces=[axis]
    for lo,hi,rad,a,b in pairs:
        if bands and max(abs(v-w) for v,w in zip((lo,hi,rad),bands[-1]))<=tol:
            continue
        if bands:
            _require(abs(lo-bands[-1][1])<=tol,"成对侧壁在轴向不连续、有重叠或存在多种可见直径。")
            lo=bands[-1][1]
        bands.append((lo,hi,rad));traces.extend((a,b))
    _require(len(bands)>=2 and max(b[2] for b in bands)-min(b[2] for b in bands)>tol,
             "未量到两段相接、两侧对称且半径不同的可见轴向轮廓。")
    ends=[(bands[0][0],0,bands[0][2])]
    ends.extend((b[1],min(b[2],c[2]),max(b[2],c[2])) for b,c in zip(bands,bands[1:]) if abs(b[2]-c[2])>tol)
    ends.append((bands[-1][1],0,bands[-1][2]))
    for pos,inner,outer in ends:
        found=[]
        for sign in (-1,1):
            left,right=sorted((sign*inner,sign*outer))
            edge=next((row for x,lo,hi,row in caps if abs(x-pos)<=tol and lo<=left+tol and hi>=right-tol),None)
            _require(edge is not None,"直径变化或端部缺少对应的两侧肩线/端边，不能推定材料连续。")
            found.append(edge)
        traces.extend(found)
    return o,t,bands,traces


def _source_address(row, role):
    return {"handle":row["handle"],"occurrence":row.get("occurrence",0),
            "placement":row.get("insert_path",[]),"role":role}


def _station_window(bands,scale):
    # A discrepancy of more than a quarter of the smallest working radius, or
    # 1 mm full-size, cannot be resolved by matching a repeated detail pattern.
    return min(1./scale,.25*min(b[2] for b in bands))


def _unique_profile(axis,center,t,bands,grouped,window,tol):
    radii=[r for _,_,r in bands]
    for group in grouped.values():
        for candidate in group:
            if candidate is axis or not _centerline(candidate):
                continue
            a,b=candidate["start_xy"],candidate["end_xy"]
            if math.dist(a,b)<=tol:continue
            direction=_unit(a,b)
            if abs(_dot(direction,t))<.9999 or abs(_dot(_delta(center,a),_normal(direction)))>window:
                continue
            try:
                _,_,other,_=_profile(candidate,group,tol)
            except ValueError:
                continue
            other_radii=[r for _,_,r in other]
            if all(any(abs(radius-r)<=tol for r in other_radii) for radius in radii):
                return False
    return True


def _datum_views(dxf,side):
    if not math.isclose(side["drawing_unit_to_mm"],1):
        return []
    from frame_units import drawing_unit_info
    dims,_,raw=_read_annotations(dxf,drawing_unit_info(dxf,"mm"))
    geometry=side.get("dimensions",{})
    return [view for view in _projection_views(dims,raw)
            if all(key not in geometry or abs(view[field]-geometry[key])<=.2
                   for field,key in (("gap","rear_spacing"),("thickness","dropout_thickness")))]


def _registry(dxf,side,ref,views,grouped):
    if _centerline(ref):
        origin=ref["start_xy"];u=_unit(origin,ref["end_xy"])
        return origin,u,_normal(u),[ref],math.dist(origin,ref["end_xy"]),"interpreted_centerline"
    _require(ref["type"]=="DIMENSION","横向定位须引用中面中心线或有两侧板边支持的开档尺寸。")
    if not views:
        _require(math.isclose(side["drawing_unit_to_mm"],1),"非毫米图的横向中面请使用原图中心线。")
        views.extend(_datum_views(dxf,side))
    candidates=[v for v in views if v["handles"][0]==ref["handle"] and v.get("scope",())==_scope(ref)]
    _require(len(candidates)==1,"该尺寸没有独立的左右板边和同厚度证据，无法作为车架中面定位。")
    v=candidates[0]
    scopes={v["scope"],*v["plate_scopes"]}
    witnesses=[r for scope in scopes for r in grouped[scope] if r["handle"] in v["handles"]]
    return v["origin"],v["l"],v["n"],witnesses,None,"opposed_plate_faces"


def _fit_options(side,rows,o,t,bands,confirmed,pad,center,u,n,ys,scale,tol):
    """Require a true tangent side wall plus a separate registered tube-wall pair at the pad station."""
    if pad is None:return []
    usable=[]
    for at,band,direction in (("start",bands[0],-1),("end",bands[-1],1)):
        if (confirmed[0] if at=="start" else confirmed[-1]):continue
        s=band[0] if at=="start" else band[1]
        cap=tuple(o[j]+s*t[j] for j in range(2))
        for i,m in enumerate(side.get("members",[]),1):
            if m.get("role") not in ("seatstay","chainstay"):continue
            w=m.get("width_mm",0)/scale;h=m.get("height_mm",0)/scale
            if min(w,h)<=0:continue
            def crossing(r,p,ray):
                if r["type"]!="LINE":return None
                a=r["start_xy"];b=r["end_xy"];v=_delta(b,a)
                along=_normal(ray)
                den=_dot(v,along)
                if abs(den)<tol:return None
                f=_dot(_delta(p,a),along)/den
                if not 0.015<f<.985:return None
                return _dot(_delta(a,p),ray)+f*_dot(v,ray)
            candidate_axis=[]
            for r in rows:
                if r["handle"] not in m.get("handles",[]) or not _centerline(r):continue
                v=crossing(r,cap,t)
                if v is not None and abs(v-direction*h/2)<=max(tol,.015*h):candidate_axis.append(r)
            if len(candidate_axis)!=1:continue
            host_axis=candidate_axis[0]
            host_direction=_unit(host_axis["start_xy"],host_axis["end_xy"])
            if abs(_dot(host_direction,t))>.016:continue
            primary=[]
            for r in rows:
                if r["type"]!="LINE" or not _visible(r) or _scope(r)!=_scope(host_axis):continue
                v=crossing(r,cap,t)
                if v is None or abs(_dot(_unit(r["start_xy"],r["end_xy"]),t))>.016:continue
                primary.append((v,r))
            walls=[next((r for v,r in primary if abs(v-a)<tol),None) for a in (0,direction*h)]
            if None in walls:continue
            y_edges=[ys+point[1]/scale for edge in pad for point in edge.values()]
            y0,y1=min(y_edges),max(y_edges)
            transverse=[]
            for r in rows:
                if r["type"]!="LINE" or _scope(r):continue
                v=crossing(r,center,n)
                if v is None or abs(_dot(_unit(r["start_xy"],r["end_xy"]),n))>.45:continue
                transverse.append((ys+v,r))
            pairs=[]
            for v,ctr in transverse:
                if not _centerline(ctr) or v*ys<0:continue
                vv=_unit(ctr["start_xy"],ctr["end_xy"])
                apparent=w/abs(_dot(vv,u))
                sides=[]
                for expected in (v-apparent/2,v+apparent/2):
                    sides.append(next(((y,r) for y,r in transverse if _visible(r) and abs(y-expected)<=max(tol,.008*w)
                                       and abs(_dot(vv,_unit(r["start_xy"],r["end_xy"])))>.999),None))
                if not all(sides):continue
                lo=max(y0,sides[0][0]);hi=min(y1,sides[1][0])
                if hi-lo<=tol:continue
                pairs.append((lo,hi,ctr,sides[0][1],sides[1][1]))
            if len(pairs)!=1:continue
            lo,hi,ctr,left,right=pairs[0];sign_left=1 if side.get("lateral_axis")=="positive_y_rider_left" else -1
            hand="L" if ys*sign_left>0 else "R"
            witnesses = [host_axis,*walls,ctr,left,right]
            usable.append({"target":f"member-{i}","component":f"{i:02d} {m['name']} {hand}",
                "at":at,"overlap_y_mm":[lo*scale,hi*scale],
                "max_allowance_mm":min(h/2,(band[1]-band[0]))*scale,
                "handles":list(dict.fromkeys(r["handle"] for r in witnesses)),
                "source_refs":[_source_address(r,"host_side" if j<3 else "host_end_view") for j,r in enumerate(witnesses)]})
    return usable


def _resolve(dxf,side,p,lookup,grouped,views):
    scale=side["drawing_unit_to_mm"]
    _require(scale>0 and not side.get("evidence",{}).get("revision"),"需要已登记单位的同一版次视图。")
    tol=.035/scale
    axis,ring,registration=(_select(lookup,p[k])[0] for k in ("axis","end_ring","registration"))
    radius=_circle_radius(ring)
    _require(radius is not None,"端视需要可见的真圆。")
    scope=_scope(axis)
    local=grouped[scope]
    o,t,bands,traces=_profile(axis,local,tol)
    origin,u,n,reg_rows,reg_len,midplane_basis=_registry(dxf,side,registration,views,grouped)
    center=ring["center_xy"]
    station_error=abs(_dot(_delta(center,o),_normal(t)))
    approximate=p.get("station_basis")=="side_profile"
    permitted=_station_window(bands,scale) if approximate else tol
    _require(abs(_dot(u,t))<.007 and station_error<=permitted,
             "主视轴须垂直于辅助视图中面方向，且端圆中心与主视轴位于同一正投影站位。")
    if approximate:
        _require(p.get("spacing") and midplane_basis=="opposed_plate_faces" and
                 _unique_profile(axis,center,t,bands,grouped,permitted,tol),
                 "两视图站位存在差异时，需要独立叉片中面、成对间距与唯一可能的主视阶梯轴。")
    if reg_len is not None:
        station=_dot(_delta(center,origin),u)
        _require(-tol<=station<=reg_len+tol,"端圆站位超出了辅助中面轴显示范围。")
    axis_station=_dot(_delta(center,o),t)
    _require(axis_station<bands[0][0]-radius-tol or axis_station>bands[-1][1]+radius+tol,
             "端圆与侧影使用了同一投影区域，需独立的正投影。")
    spts=side.get("evidence",{}).get("view_bounds")
    def in_bounds(pt,box):
        return box[0]-tol<=pt[0]<=box[2]+tol and box[1]-tol<=pt[1]<=box[3]+tol
    if spts:
        _require(all(in_bounds(axis[j],spts) for j in ("start_xy","end_xy")),"旋转轴不在登记的侧视范围。")
    else:
        pts=list(side["landmarks"].values())+[q for m in side.get("members",[]) for q in m["path"]]
        margin=max(side.get("dimensions",{}).get(k,0) for k in ("head_od","seat_od","bb_od"))+.1
        for q in (axis["start_xy"],axis["end_xy"]):
            for k,sign in ((0,side["x_sign"]),(1,side["z_sign"])):
                v=(q[k]-side["origin_drawing_xy"][k])*scale*sign
                _require(min(pt[k] for pt in pts)-margin<=v<=max(pt[k] for pt in pts)+margin,"回转轴超出登记侧视的车架范围。")
    group=grouped[_scope(ring)]
    circles=[r for r in group if _circle_radius(r) is not None and math.dist(r["center_xy"],center)<tol]
    radii=[_circle_radius(r) for r in circles]
    _require(all(any(abs(rr-b[2])<=tol for b in bands) for rr in radii),
             "端视还有无法区分为轴段或孔的同心圆，请补剖面。")
    confirmed=[any(abs(b[2]-rr)<=tol for rr in radii) for b in bands]
    _require(len({round(rr/tol) for rr in radii})>=2 and (confirmed[0] or confirmed[-1]),
             "侧影至少两个台阶须有相应完整端圆，且包含可见工作端。")
    ys=_dot(_delta(center,origin),n)
    hand=p.get("left_in_view","left")
    if _dot(_normal(u),n)<0:
        n=tuple(-x for x in n);ys=-ys
    if hand=="right": n=tuple(-x for x in n);ys=-ys
    spacing=None; extra=[]; outline_rows=[]
    if p.get("spacing"):
        span=_select(lookup,p["spacing"])[0]
        pts=span.get("extension_points_xy") or []
        _require(span["type"]=="DIMENSION" and len(pts)==2 and math.isclose(math.dist(*pts),span.get("measurement_in_definition") or 0,abs_tol=tol) and
                 (span.get("label_override") or "").strip() in ("","<>"),"间距标注须有两界点、数值与实量一致。")
        near,far=sorted(pts,key=lambda q:math.dist(q,center))
        _require(math.dist(near,center)<=tol and abs(_dot(_delta(far,near),u))<=tol and
                 abs(_dot(_delta(far,origin),n)+ys)<=tol,"间距尺寸须精确连到两个关于已登记中面镜像的端圆。")
        far_circles=[r for r in sum((v for v in grouped.values()),[]) if _circle_radius(r) is not None and math.dist(r["center_xy"],far)<=tol]
        _require(all(any(abs(_circle_radius(r)-rr)<=tol for r in far_circles) for rr in radii),
                 "对侧端面没有对应的同心圆组。")
        spacing=scale*math.dist(near,far);extra=[span,*far_circles]
    else:
        _require(abs(ys)<=tol or "left_in_view" in p,"单侧安装需要说明横向左右；成对件可引用两圆心之间的对称间距。")
    assumptions=["端部内孔、螺纹和焊缝缺乏剖面依据时不作推定。"]
    if approximate:
        assumptions.append(f"主视阶梯轴与辅助端圆纵向站位相差 {station_error*scale:.3f} mm。"
                           "纵向采用模型明确选定的主视轴；横向由成对端圆及叉片中面确定。")
    if midplane_basis=="interpreted_centerline":
        assumptions.append("将辅助视图中心线解释为车架中面，尚无独立叉片实体证明这个位置。相对该线的偏距可实测，绝对横向安装位置为工程近似。")
    if abs(ys)>tol:
        assumptions.append("端视观察方向由模型解释；若没有左右文字，对称两件仅能确认间距和相对于中面的位置。")
    pad=None
    if not all(confirmed):
        # An asymmetric lug in the axial view is real geometry. Limit these bands to
        # the two-view intersection instead of revolving a flange without a full ring.
        outer=max(b[2] for b,c in zip(bands,confirmed) if not c)
        nearby=[r for r in group if "bounds_xy" in r and all(abs(r["bounds_xy"][i]-center[i%2])<4*outer+tol for i in range(4))]
        pads=[]
        for _,wire in _cycles(nearby)[0]:
            uv=[_dot(_delta(q,center),u) for q in wire[0]]
            if _inside(center,wire[0]) and max(abs(min(uv)+outer),abs(max(uv)-outer))<=tol:
                pads.append(wire)
        _require(len(pads)==1,"并非每段直径都有端圆，且未找到唯一匹配最大宽度的闭合端视安装底座。")
        _,edges,hs=pads[0]
        pad=_order_loop([{k:[scale*_dot(_delta(q,center),u),scale*_dot(_delta(q,center),n)] for k,q in e.items()} for e in edges])
        outline_rows=[r for r in nearby if r["handle"] in hs]
        assumptions.append("非圆底座按端视真实闭环和侧视宽度的交集重建；两投影均遮挡的凹形、局部修切仍待核对。")
    o_frame=side["origin_drawing_xy"];sx=side["x_sign"];sz=side["z_sign"]
    fit_options=_fit_options(side,[r for group in grouped.values() for r in group],o,t,bands,confirmed,pad,center,u,n,ys,scale,tol)
    fit=None
    if p.get("fit_hidden_to"):
        fits=[x for x in fit_options if x["target"]==p["fit_hidden_to"]]
        _require(len(fits)==1,"指定宿主须在侧视与底座端面相切，并在展开图有唯一的中轴、两侧壁、重合的足迹。")
        fit=fits[0]
        assumptions.append("工作位置及阶梯尺寸按原图；安装底部在两个投影的重合区域内沿轴补到宿主的第一接触点。隐藏贴合余量是工程近似，焊缝和制造底面未定。")
    addresses=[_source_address(axis,"side_axis")]
    for role,entities in (("side_profile",traces[1:]),("end_rings",circles),("midplane",reg_rows),
                          ("symmetric_spacing",extra),("end_outline",outline_rows)):
        addresses.extend(_source_address(r,role) for r in {id(row):row for row in entities}.values())
    if fit:
        addresses.extend(fit["source_refs"])
    radial=_normal(t)
    if _dot(radial,u)<0:radial=tuple(-x for x in radial)
    return {"name":p["name"],"kind":"registered_stepped_solid",
            "axis_origin_xyz":[(o[0]-o_frame[0])*scale*sx,ys*scale,(o[1]-o_frame[1])*scale*sz],
            "axis_direction_xyz":[t[0]*sx,0,t[1]*sz],"plane_direction_xyz":[radial[0]*sx,0,radial[1]*sz],
            "bands":[{"start_mm":a*scale,"end_mm":b*scale,"radius_mm":rad*scale,
                      "section":"round" if c else "projected_base"} for (a,b,rad),c in zip(bands,confirmed)],
            "end_outline":pad,"fit_options":fit_options,"hidden_fit":fit,"registration":{"axis":p["axis"],"end_ring":p["end_ring"],"reference":p["registration"],
                "axis_ref":_ref(axis),"view_ref":_ref(registration),"spacing_ref":_ref(span) if spacing else None,
                "view_direction":hand,
                "station_basis":"side_profile" if approximate else "coincident",
                "station_difference_mm":round(station_error*scale,6),
                "spacing_mm":spacing,"lateral_mm":ys*scale,"midplane_basis":midplane_basis,
                "spacing_basis":"symmetric_dimension" if spacing else None,
                "lateral_basis":"model_interpreted" if midplane_basis=="interpreted_centerline" else "registered_plate_midplane"},
            "handles":list(dict.fromkeys(h for r in addresses for h in [r["handle"],*[n["handle"] for n in r["placement"]]])),
            "source_refs":addresses,"assumptions":assumptions,"reason":p["reason"]}


def _context(dxf):
    _,rows=drawing_snapshot(dxf)
    grouped=defaultdict(list)
    for r in rows:
        grouped[_scope(r)].append(r)
    return rows,_references(rows),grouped


def resolve_turned_parts(dxf,side,proposals):
    from frame_agent_plan import _schema
    _require(isinstance(proposals,list) and len(proposals)<=24,"最多提交 24 个回转构件。")
    if not proposals:return []
    _,lookup,groups=_context(dxf)
    views=[];result=[];positions=[];directions={};pairs={}
    for p in proposals:
        _schema(p,TURNED_PART_SCHEMA,"turned_part")
        item=_resolve(dxf,side,p,lookup,groups,views)
        a=item["axis_direction_xyz"];o=item["axis_origin_xyz"];b=item["bands"]
        reg=item["registration"]
        direction=directions.setdefault(reg["view_ref"],reg["view_direction"])
        _require(direction==reg["view_direction"],"同一副视图的 left_in_view 必须统一，对称件可全部省略。用各自的 end_ring@occurrence 定位左右。")
        limits=sorted(tuple(x+d*s for x,d in zip(o,a)) for s in (b[0]["start_mm"],b[-1]["end_mm"]))
        _require(not any(max(math.dist(a,b) for a,b in zip(previous,limits))<=.035 for previous in positions),
                 "两个构件落在同一安装位置（0.035 mm 内），请核对端圆实例和整张图的观察方向。")
        if reg["spacing_ref"]:
            key=(reg["axis_ref"],reg["spacing_ref"])
            if key in pairs:
                _require(abs(abs(pairs[key]-reg["lateral_mm"])-reg["spacing_mm"])<=.035,
                         "成对端圆的实际安装间隔与原图标注不符。请查看同一副视图的两处实例。")
            pairs[key]=reg["lateral_mm"]
        positions.append(limits)
        result.append(item)
    return result


def turned_candidates(dxf,side):
    """Show model-selectable views; none of these suggestions automatically enter the model."""
    rows,lookup,groups=_context(dxf)
    views=[]
    if side.get("drawing_unit_to_mm")==1 and not side.get("evidence",{}).get("revision"):
        views=_datum_views(dxf,side)
    axes=[r for r in rows if _centerline(r) and math.dist(r["start_xy"],r["end_xy"])>1.e-8]
    dimensions=[r for r in rows if r["type"]=="DIMENSION" and len(r.get("extension_points_xy",[]))==2
                and math.dist(*r["extension_points_xy"])>1.e-8]
    registrations=[r for r in dimensions if any(v["handles"][0]==r["handle"] and v.get("scope",())==_scope(r) for v in views)]
    tol=.035/side["drawing_unit_to_mm"]
    circle_groups=defaultdict(list)
    for row in rows:
        rr=_circle_radius(row)
        if rr is not None:
            c=row["center_xy"]
            circle_groups[(_scope(row),*map(lambda v:round(v,4),c))].append((rr,row))
    rings=[min(v,key=lambda pair:pair[0])[1] for v in circle_groups.values()
           if len({round(pair[0]/tol) for pair in v})>=2]
    found=[]
    for axis in axes:
        try:
            o,t,bands,_=_profile(axis,groups[_scope(axis)],tol)
        except ValueError:
            continue
        for ring in rings:
            center=ring["center_xy"]
            station_error=abs(_dot(_delta(center,o),_normal(t)))
            if station_error>max(tol,_station_window(bands,side["drawing_unit_to_mm"])):continue
            spans=[d for d in dimensions if any(math.dist(x,center)<=tol for x in d["extension_points_xy"]) and
                   abs(_dot(_unit(*d["extension_points_xy"]),_normal(t)))<.007
                   and math.dist(*d["extension_points_xy"])>2*_circle_radius(ring)]
            # Prefer a verified frame datum. A drawn centreline can register a second view
            # when the author omitted a frame spacing dimension.
            options=registrations+[r for r in axes if abs(_dot(_unit(r["start_xy"],r["end_xy"]),t))<.007 and
                    abs(_dot(_delta(center,r["start_xy"]),t))<=max(3*math.dist(o,axis["end_xy"]),side.get("dimensions",{}).get("rear_spacing",0)/side["drawing_unit_to_mm"])]
            results=[]
            for reg in options:
                if any(r["is_frame_datum"] for r in results) and _centerline(reg):break
                spans_here=spans or [None]
                for span in spans_here:
                    proposal={"name":"阶梯安装件","axis":_ref(axis),"end_ring":_ref(ring),"registration":_ref(reg),
                              "reason":"按侧视成对管壁、肩线和独立端视圆配准；请核对装配归属。"}
                    if station_error>tol:
                        if span is None or reg not in registrations:continue
                        proposal["station_basis"]="side_profile"
                        proposal["reason"]+=f" 主视轴与辅助投影站位相差 {station_error*side['drawing_unit_to_mm']:.3f} mm，取主视纵向。"
                    if _centerline(reg):
                        proposal["reason"]+=" 以辅助图所画中心线暂作车架中面，横向安装位置待独立叉片依据复核。"
                    if span is not None:
                        proposal["spacing"]=_ref(span)
                    else:
                        proposal["left_in_view"]="left"
                    try:
                        item=_resolve(dxf,side,proposal,lookup,groups,views)
                    except ValueError:
                        continue
                    if len(item["fit_options"])==1:
                        proposal["fit_hidden_to"]=item["fit_options"][0]["target"]
                        item=_resolve(dxf,side,proposal,lookup,groups,views)
                    results.append({"proposal":proposal,"source_refs":item["source_refs"],
                                    "bands_mm":item["bands"],"registration":item["registration"],
                                    "assumptions":item["assumptions"],"hidden_fit":item["hidden_fit"],"is_frame_datum":reg in registrations})
            if results:
                # Collinear segments may express the same centre datum. Distinct proposed
                # lateral coordinates are an actual placement ambiguity.
                ys=[r["registration"]["lateral_mm"] for r in results]
                if max(ys)-min(ys)<=tol*side["drawing_unit_to_mm"]:
                    found.append(results[0])
    return {"items":found,"scope":"原图多视图阶梯实体候选。逐个验证是否属于本装配；同一侧影可对应一对有间距标注的实体。"}
