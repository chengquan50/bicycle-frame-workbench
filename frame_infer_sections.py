"""Recover frame sections, rear auxiliary views and plate outlines from a fresh DXF.

No catalogue, drawing identity or prefabricated profile is needed. All coordinates in
the result are millimetres. Entity handles identify evidence only after geometric selection.
"""
from itertools import combinations
import math
from pathlib import Path
import re
from statistics import median

from frame_drawing_evidence import (_IDENTITY, _dimension, _display, _feature_rows,
                                    _compose, _geometry_layout, _header_encoding, _placements,
                                    _point, _xy, query_geometry)


def _clean(text):
    text = re.sub(r"\\[fFCc][^;{}]*;", "", text)
    return re.sub("%%c", "Ø", text.replace("{", "").replace("}", "").replace("\\P", " "),
                  flags=re.I).strip()


def _sub(p, q):
    return (p[0]-q[0], p[1]-q[1])


def _dot(a, b):
    return a[0]*b[0]+a[1]*b[1]


def _unit(a):
    n = math.hypot(*a)
    return (a[0]/n, a[1]/n) if n else (0., 0.)


def _mid(a, b):
    return [(a[0]+b[0])/2, (a[1]+b[1])/2]


def _dist_segment(p, a, b):
    d = _sub(b, a)
    t = max(0., min(1., _dot(_sub(p, a), d)/max(_dot(d, d), 1e-10)))
    return math.dist(p, (a[0]+d[0]*t, a[1]+d[1]*t))


def _all_geometry(path, **selection):
    offset = 0
    while offset is not None:
        result = query_geometry(path, limit=32, offset=offset, **selection)
        yield from result.get("geometry", [])
        offset = result.get("next_offset")


def _around(path, p):
    return list(_all_geometry(path, bounds=[p[0]-.3, p[1]-.3, p[0]+.3, p[1]+.3]))


def _circle_radius(g):
    return math.hypot(*g["cos_axis_xy"])


def _at(g, f):
    if "center_xy" not in g:
        return [a+f*(b-a) for a,b in zip(g["start_xy"],g["end_xy"])]
    t = g["start_parameter_rad"] + f*g["sweep_rad"]
    return [c+a*math.cos(t)+b*math.sin(t)
            for c,a,b in zip(g["center_xy"],g["cos_axis_xy"],g["sin_axis_xy"])]


def _poly_points(g, backwards=False):
    # Chord error below .04 mm for planar circular and elliptical arcs.
    n = 1
    if "center_xy" in g:
        r = max(_circle_radius(g), math.hypot(*g["sin_axis_xy"]), .04)
        n = max(3, math.ceil(g["sweep_rad"]/max(1e-4, 2*math.acos(1-.04/r))))
    return [_at(g, (1-i/n if backwards else i/n)) for i in range(n+1)]


def _area(points):
    ox,oy = points[0]
    return abs(sum((a[0]-ox)*(b[1]-oy)-(b[0]-ox)*(a[1]-oy)
                   for a,b in zip(points,points[1:]+points[:1])))/2


def _inside(point, polygon):
    x,y = point
    crossings = 0
    for a,b in zip(polygon, polygon[1:]+polygon[:1]):
        if (a[1]>y)!=(b[1]>y) and x < a[0]+(b[0]-a[0])*(y-a[1])/(b[1]-a[1]):
            crossings += 1
    return bool(crossings%2)


def _wire(edges):
    points, native = [], []
    for g, reversed_ in edges:
        segment = _poly_points(g, reversed_)
        points.extend(segment[:-1])
        if g["type"]=="CIRCLE":
            # A full circle is represented by two exact half arcs.
            native.extend([{"start":_at(g,f), "mid":_at(g,f+.25), "end":_at(g,f+.5)} for f in (0,.5)])
        else:
            edge = {"start":segment[0], "end":segment[-1]}
            if "center_xy" in g:
                edge["mid"] = _at(g,.5)
            native.append(edge)
    return points, native, [g["handle"] for g,_ in edges]


def _dropout(path, axle):
    from frame_detail_profiles import source_profiles
    candidates=source_profiles(path,axle)
    return candidates[0] if len(candidates)==1 else None


def _read_annotations(path, unit_info=None):
    with Path(path).open("rb") as stream:
        top,blocks,header = _geometry_layout(stream)
    dims,texts,raw = [],[],[]
    encoding = _header_encoding(header)
    code=int(header.get("$INSUNITS",0))
    resolved_mm=(unit_info is not None and unit_info.get("status")=="resolved"
                 and unit_info.get("unit")=="mm" and unit_info.get("source") in ("drawing_note","user_confirmed"))
    if code!=4 and not (code==0 and resolved_mm):
        raise ValueError("横截面提取需要图纸明确采用毫米单位。")
    # Dimension group 42 is measured in a block's local coordinates. Accept it
    # only when lengths in that instance agree with WCS millimetres. A scaled
    # detail remains inspectable using the general DXF explorer.
    placements_left=200000
    def placed(entries, matrix, scope, ancestry):
        nonlocal placements_left
        for kind,rec in entries:
            if kind!=b"INSERT":
                yield kind,rec,matrix,scope
                continue
            name=rec.get(2,b"").upper()
            if name not in blocks or name in ancestry or len(scope)>=20:
                continue
            base,children=blocks[name]
            placements_left-=max(0,int(rec.get(70,1)))*max(0,int(rec.get(71,1)))
            if placements_left<0:
                raise ValueError("嵌套图块实例数量超过可核查范围。")
            for row,col,placement in _placements(rec,base):
                child=_compose(matrix,placement)
                a,b,c,d=child[:4]
                if max(abs(math.hypot(a,c)-1),abs(math.hypot(b,d)-1),abs(a*b+c*d))>1e-6:
                    continue
                owner=(_display(rec.get(5,b""),encoding),row,col)
                yield from placed(children,child,scope+(owner,),ancestry|{name})

    for count,(kind,rec,matrix,scope) in enumerate(placed(top,_IDENTITY,(),set())):
        if count>=200000:
            raise ValueError("辅助视图图元数超过可核查范围。")
        if kind==b"DIMENSION":
            d = _dimension(rec,encoding)
            d["label"] = _clean(d["label_override"])
            for k in ("definition_xy","extension1_xy","extension2_xy"):
                if d[k] is not None:
                    d[k]=list(_point(matrix,*d[k]))
            d["scope"]=scope
            if d["measurement"] is not None:
                dims.append(d)
        elif kind in (b"MTEXT",b"TEXT"):
            if _xy(rec) is not None:
                texts.append((_clean(_display(rec.get(3,b"")+rec.get(1,b""),encoding,512)),
                              _point(matrix,*_xy(rec)),_display(rec.get(5,b""),encoding)))
        elif kind in (b"LINE",b"ARC",b"CIRCLE",b"LWPOLYLINE"):
            try:
                for row in _feature_rows(kind,rec,matrix,encoding):
                    line_style=" ".join(_display(rec.get(k,b""),encoding).upper() for k in (6,8))
                    centerline=any(mark in line_style for mark in ("CENTER","CENTRE","ISO04W","中心"))
                    raw.append(dict(row, handle=_display(rec.get(5,b""),encoding),type=kind.decode(),
                                    centerline=centerline,scope=scope))
            except (ValueError,KeyError):
                pass
    return dims,texts,raw


def _shell_width(dims, raw, outer_diameter):
    """Cross-check orthogonal OD/width annotations against both end-face outlines."""
    if outer_diameter is None:
        return None
    candidates=[]
    for od in dims:
        if not od["label"].startswith("Ø") or abs(od["measurement"]-outer_diameter)>.3: continue
        pa,pb=od["extension1_xy"],od["extension2_xy"]
        if abs(math.dist(pa,pb)-outer_diameter)>.5: continue
        for width in dims:
            if width["scope"]!=od["scope"] or not 40<width["measurement"]<150: continue
            qa,qb=width["extension1_xy"],width["extension2_xy"]
            near,far=sorted((qa,qb), key=lambda q:min(math.dist(q,pa),math.dist(q,pb)))
            delta=_sub(far,near)
            if (min(math.dist(near,pa),math.dist(near,pb))>.35 or
                abs(math.hypot(*delta)-width["measurement"])>.35 or
                abs(_dot(_unit(delta),_unit(_sub(pa,pb))))>.03):
                continue
            faces=[]
            for shift in ((0,0),delta):
                p=[pa[i]+shift[i] for i in range(2)]
                q=[pb[i]+shift[i] for i in range(2)]
                for g in raw:
                    if g["type"]!="LINE" or g["centerline"] or g["scope"][:len(od["scope"])]!=od["scope"]: continue
                    a,b=g["start_xy"],g["end_xy"]
                    error=min(max(math.dist(a,p),math.dist(b,q)),max(math.dist(a,q),math.dist(b,p)))
                    if error<.45:
                        faces.append(g)
                        break
            if len(faces)!=2: continue
            direction=_unit(_sub(faces[0]["end_xy"],faces[0]["start_xy"]))
            sep=_sub(faces[1]["start_xy"],faces[0]["start_xy"])
            observed=abs(direction[0]*sep[1]-direction[1]*sep[0])
            if abs(observed-width["measurement"])>.25: continue
            owners=[item[0] for f in faces for item in f["scope"]]
            handles=list(dict.fromkeys([od["handle"],width["handle"],*owners,*(g["handle"] for g in faces)]))
            candidates.append((width["measurement"],handles,observed))
    if candidates and max(c[0] for c in candidates)-min(c[0] for c in candidates)<.25:
        return candidates[0]
    return None


def _projection_views(dims,raw):
    # Both inner plate edges terminate on matching short edges in the transverse
    # direction and long plate edges perpendicular to it. This also distinguishes
    # wheel spacing from unrelated dimensions with the same nominal magnitude.
    lines = [g for g in raw if "center_xy" not in g]
    views = []
    for d in dims:
        a,b = d["extension1_xy"],d["extension2_xy"]
        if not a or not b or not 55<d["measurement"]<220:
            continue
        n = _unit(_sub(a,b))
        if abs(math.dist(a,b)-d["measurement"])>.2:
            continue
        matches = []
        for i,p in enumerate((a,b)):
            ends,plates = [],[]
            for g in lines:
                if g["scope"][:len(d["scope"])]!=d["scope"]: continue
                start,end = g["start_xy"],g["end_xy"]
                far = (end if math.dist(start,p)<.2 else start if math.dist(end,p)<.2 else None)
                if far is None: continue
                span = _sub(far,p)
                length = math.hypot(*span)
                direction = _unit(span)
                if 1<length<12 and _dot(direction,n)*(1 if i==0 else -1)>.996:
                    ends.append((length,g["handle"]))
                if length>15 and abs(_dot(direction,n))<.04:
                    plates.append((length,direction,g["handle"]))
            if ends and plates:
                matches.append((min(ends),max(plates)))
        if len(matches)!=2 or abs(matches[0][0][0]-matches[1][0][0])>.3:
            continue
        l = matches[0][1][1]
        if _dot(l,matches[1][1][1])<.99:
            continue
        views.append({"origin":_mid(a,b),"n":n,"l":l,"gap":d["measurement"],"scope":d["scope"],
                      "thickness":round(median(m[0][0] for m in matches),4),
                      "handles":[d["handle"],*(m[0][1] for m in matches),*(m[1][2] for m in matches),
                                 *(part[0] for part in d["scope"])]})
    return views


def _transverse(view,raw,back,front):
    o,n,l=view["origin"],view["n"],view["l"]
    def uv(p):
        delta=_sub(p,o)
        return _dot(delta,l),_dot(delta,n)
    ua,ub=uv(back)[0],uv(front)[0]
    if ub-ua<65: return None
    segments=[]
    for g in raw:
        if g["type"]=="CIRCLE" or g["scope"][:len(view["scope"])]!=view["scope"]:continue
        points=[uv(p) for p in _poly_points(g)]
        for (a,b),(c,d) in zip(points,points[1:]):
            if abs(c-a)>.25 and abs((d-b)/(c-a))<1.4:
                segments.append((a,b,c,d,g["handle"],g["centerline"]))
    samples,handles=[],set(view["handles"])
    previous=view["gap"]/2+view["thickness"]/2
    # Use the median of mirrored centre and boundary intersections. Callouts,
    # dimension extension lines and off-view geometry do not form matching pairs.
    for i in range(21):
        f = i/20
        u = ua+(ub-ua)*f
        crosses = [(b+(u-a)*(d-b)/(c-a),h,axis) for a,b,c,d,h,axis in segments
                   if min(a,c)-.4<=u<=max(a,c)+.4]
        pairs = {}
        marked = {}
        for value,h,axis in crosses:
            if not 2<value<view["gap"]*.85 or abs(value-previous)>25:
                continue
            other=next(((k,other_axis) for neg,k,other_axis in crosses if abs(neg+value)<.4),None)
            if other:
                pairs.setdefault(round(value,1),(h,other[0]))
                if axis or other[1]:
                    marked.setdefault(round(value,1),(h,other[0]))
        if marked:
            pairs=marked
        if pairs:
            previous=median(pairs)
            samples.append([f,round(previous,3)])
            handles.update(h for pair in pairs.values() for h in pair)
    if len(samples)<8 or samples[0][0]>.25 or samples[-1][0]<.75: return None
    return {"stations":samples,"handles":sorted(handles),"mapping":"rear_to_front_fraction",
            "method":"投影视图配准，优先取成对中心线；无中心线时由成对轮廓估计。两侧按对称布置。"}


def _brake_bridge(view,raw,back,front,axle,bb,x_sign):
    o,n,l=view["origin"],view["n"],view["l"]
    def uv(p):
        delta=_sub(p,o)
        return _dot(delta,l),_dot(delta,n)
    ua,ub=uv(back)[0],uv(front)[0]
    if ub-ua<65: return None
    cross=[]
    circles=[g for g in raw if g["type"]=="CIRCLE"]
    for g in raw:
        if g["type"]!="LINE":continue
        a,b=uv(g["start_xy"]),uv(g["end_xy"])
        if abs(a[0]-b[0])<.3 and abs(a[1]+b[1])<.8 and a[1]*b[1]<0:
            cross.append(((a[0]+b[0])/2,abs(a[1]-b[1]),g["handle"]))
    for hole in circles:
        u,y=uv(hole["center_xy"])
        hole_dia=2*_circle_radius(hole)
        if not (2<hole_dia<15 and abs(y)<.5 and ua<u<ub):continue
        for left,right in combinations(sorted(cross),2):
            u1,span1,h1=left
            u2,span2,h2=right
            dia=u2-u1
            if (not u1<u<u2 or abs((u1+u2)/2-u)>.4 or not hole_dia+1<dia<38 or
                    min(span1,span2)<dia or max(span1,span2)>view["gap"]+2):continue
            # The transverse barrel appears end-on in the side view. The auxiliary
            # station and the tube diameter must independently agree in both views.
            face=next((g for g in circles if abs(2*_circle_radius(g)-dia)<.3 and
                       abs(uv(g["center_xy"])[0]-u)<.4 and
                       abs(uv(g["center_xy"])[1]-uv(axle)[1])<dia*2),None)
            if face:
                delta=_sub(face["center_xy"],bb)
                return {"type":"round_cross_tube","role":"seatstay","fraction":round((u-ua)/(ub-ua),6),
                        "width_mm":round(dia,4),"height_mm":round(dia,4),"hole_mm":round(hole_dia,4),
                        "span_mm":round((span1+span2)/2,4),"center_xz":[round(x_sign*delta[0],5),round(delta[1],5)],
                        "hole_axis_xz":[round(-x_sign*l[1],7),round(l[0],7)],
                        "method":"辅助视图双横边、中心孔和侧视同站位端圆交叉确认",
                        "handles":[h1,h2,hole["handle"],face["handle"]]}
    return None


def infer_sections(dxf_path, side=None, *, unit_info=None):
    """Return measured values, provenance, optional slot contours and unfolded stay widths."""
    dims,texts,raw=_read_annotations(dxf_path,unit_info)
    side=side or {}
    values,evidence,sections,assumptions={}, {}, {}, []
    def record(key,value,method,handles,source):
        values[key]=round(float(value),5)
        evidence[key]={"method":method,"handles":list(handles),"source_text":source}
    def assign(key,value):
        if key not in values:
            record(key,value,"assumed",[],"缺少独立尺寸；建模暂定值。")
            assumptions.append(f"{key} = {value} mm 为暂定建模值。")
    head=None
    for d in dims:
        m=re.search(r"Ø\s*(\d+(?:\.\d+)?)\s*[*×x]\s*Ø\s*(\d+(?:\.\d+)?)\s*[*×x]\s*(<>|\d+(?:\.\d+)?)",d["label"],re.I)
        if m:
            inner,outer=sorted((float(m[1]),float(m[2])))
            if 15<=inner<outer<=90 and 30<d["measurement"]<350:
                for key,value in (("head_od",outer),("head_id",inner),("head_length",d["measurement"] if m[3]=="<>" else float(m[3]))):
                    record(key,value,"dimension",[d["handle"]],d["label"])
                head=_mid(d["extension1_xy"],d["extension2_xy"])
                break
    bb=side.get("origin_drawing_xy")
    landmarks=side.get("landmarks",{})
    direction=side.get("x_sign",1)
    def world(p):
        return [bb[0]+direction*p[0],bb[1]+p[1]]
    axle=world(landmarks["rear_axle"]) if bb and "rear_axle" in landmarks else None
    if (not bb or not axle) and head:
        rc=next((d for d in dims if re.search(r"\bRC\s*=",d["label"],re.I) and d["extension1_xy"] and d["extension2_xy"]),None)
        if rc: bb,axle=sorted((rc["extension1_xy"],rc["extension2_xy"]),key=lambda p:math.dist(head,p))
    if not bb or not axle: raise ValueError("未定位五通和后轴，无法建立横向配准。")
    rings=sorted((_circle_radius(g),g["handle"]) for g in _around(dxf_path,bb)
                 if g["type"]=="CIRCLE" and math.dist(g["center_xy"],bb)<.8 and 10<_circle_radius(g)<40)
    pair=next(((p,q) for p,q in combinations(rings,2) if .6<q[0]-p[0]<7),None)
    if pair:
        for key,(r,h) in zip(("bb_id","bb_od"),pair):
            record(key,2*r,"geometry",[h],"五通基准中心的嵌套同心圆")
    label_dims=[d for d in dims if d["extension1_xy"] and d["extension2_xy"]]
    shell=_shell_width(label_dims,raw,values.get("bb_od"))
    if shell:
        width,handles,observed=shell
        record("bb_width",width,"dimension_and_contours",handles,
               f"外径和宽度标注共用角点，辅助视图中两平行五通端面的实测间距为 {observed:.3f} mm。")
    seat=world(landmarks["seat_top"]) if "seat_top" in landmarks else None
    if seat is None and head:
        candidates=[d for d in label_dims if 90<d["measurement"]<650 and
                    min(math.dist(bb,d[k]) for k in ("extension1_xy","extension2_xy"))<1.]
        candidates=[p for d in candidates for p in (d["extension1_xy"],d["extension2_xy"])
                    if p[1]>bb[1]+80 and (p[0]-bb[0])*(head[0]-bb[0])<0]
        if candidates: seat=max(candidates,key=lambda p:p[1])
    materials=[]
    for label,anchor,h in texts:
        if not anchor:continue
        m=re.search(r"Ø\s*(\d+(?:\.\d+)?)\s*[*×x]\s*(\d+(?:\.\d+)?)\s*T",label,re.I)
        if m:
            oval=re.search(r"OVAL\s*\(?\s*(\d+(?:\.\d+)?)\s*[*×x]\s*(\d+(?:\.\d+)?)",label,re.I)
            diam,wall=float(m[1]),float(m[2])
            hgt,wid=sorted(map(float,oval.groups()),reverse=True) if oval else (diam,diam)
            materials.append((anchor,diam,hgt,wid,wall,h,label))
        ream=re.search(r"(?:铰孔|鉸孔)\s*Ø\s*(\d+(?:\.\d+)?)\s*[*×x]\s*(\d+(?:\.\d+)?)",label,re.I)
        if ream:
            record('seat_ream_dia',ream[1],"text",[h],label)
            record('seat_ream_depth',ream[2],"text",[h],label)
    if seat and materials:
        anchor,diam,hgt,wid,wall,h,label=min(materials,key=lambda v:_dist_segment(v[0],bb,seat))
        if _dist_segment(anchor,bb,seat)<50:
            record("seat_od",diam,"text_near_axis",[h],label)
            record("seat_wall",wall,"text_near_axis",[h],label)
    if seat:
        for role,front,other in (("chainstay",bb,seat),("seatstay",seat,bb)):
            segment=_sub(front,axle)
            candidates=[m for m in materials if .05<_dot(_sub(m[0],axle),segment)/_dot(segment,segment)<.85
                        and _dist_segment(m[0],axle,front)<_dist_segment(m[0],axle,other)]
            if candidates:
                anchor,diam,hgt,wid,wall,h,label=min(candidates,key=lambda m:_dist_segment(m[0],axle,front))
                if _dist_segment(anchor,axle,front)<45:
                    sections[role]={"height":hgt,"width":wid,"wall":wall,"od":diam,"handles":[h],
                                    "method":"text_near_axis","source_text":label}
    profile=_dropout(dxf_path,axle)
    if profile:
        record("dropout_slot",profile["axle_mark_diameter"],"geometry",[profile["axle_handle"]],"轴槽内的后轴定位圆直径")
        slot=[d for d in label_dims if 4<d["measurement"]<18 and
              max(math.dist(d[k],axle) for k in ("extension1_xy","extension2_xy"))<35]
        if slot:
            d=min(slot,key=lambda d:abs(d["measurement"]-values['dropout_slot']))
            if abs(d["measurement"]-values['dropout_slot'])<1.:
                record("dropout_slot_annotation",d["measurement"],"dimension",[d["handle"]],"侧视开口宽度标注")
                if abs(d["measurement"]-values['dropout_slot'])>.05:
                    assumptions.append(f"图面轴槽标注 {d['measurement']:.2f} mm 与叉片块轴心圆 {values['dropout_slot']:.2f} mm 有差异，轮廓采用块内原曲线。")
    views=_projection_views(dims,raw)
    paths={}
    bridges=[]
    if views and max(v["gap"] for v in views)-min(v["gap"] for v in views)<.3:
        v=views[0]
        record("rear_spacing",v["gap"],"dimension", [q["handles"][0] for q in views],"连接两片后叉片内侧边缘的横向尺寸")
        record("dropout_thickness",v["thickness"],"geometry",v["handles"][1:3],"开档尺寸两端处的侧边厚度")
        for v in views:
            ends={"chainstay":bb}
            if seat: ends["seatstay"]=seat
            role,front=max(ends.items(),key=lambda pair:_dot(v["l"],_unit(_sub(pair[1],axle))))
            if _dot(v["l"],_unit(_sub(front,axle)))<.96: continue
            member=next((m for m in side.get("members",[]) if m.get("role")==role and len(m.get("path",[]))>=2),None)
            back=axle
            if member:
                back,front=sorted([world(member['path'][i]) for i in (0,-1)],key=lambda p:math.dist(p,axle))
            found=_transverse(v,raw,back,front)
            if found: paths[role]=found
            if role=="seatstay":
                bridge=_brake_bridge(v,raw,back,front,axle,bb,direction)
                if bridge: bridges.append(bridge)
    for key,val in (("bb_width",68),("bb_od",45),("bb_id",40),("dropout_thickness",4),
                    ("dropout_slot",10),("rear_spacing",120),("seat_od",28.6),("seat_wall",1.5)):
        assign(key,val)
    return {"values":values,"evidence":evidence,"sections":sections,"transverse_paths":paths,"bridges":bridges,
            "dropout_profile":profile,"assumptions":assumptions}
