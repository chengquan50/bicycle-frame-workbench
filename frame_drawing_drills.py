"""Register a model-selected radial machining mark on a drawn hollow cylindrical host."""
from collections import Counter
import math
import re

from frame_agent_evidence import drawing_snapshot
from frame_agent_plan import _uses_dimension_value
from frame_detail_profiles import _scope, _visible
from frame_profile_extrusions import REFERENCE


RADIAL_DRILL_SCHEMA = {
    "type":"object","additionalProperties":False,
    "properties":{
        "host":{"type":"string","enum":["base-bb","base-head","base-seat"]},
        "bore":dict(REFERENCE,description="孔的完整可见小圆。"),
        "station":dict(REFERENCE,description="孔心至已配准筒端的原图线性标注。"),
        "callout":dict(REFERENCE,description="指向小圆的直径标注；如为螺孔还需同心螺纹符号。"),
        "entry_face":{"type":"string","enum":["toward_projection","away_from_projection","rider_left","rider_right"],
                      "description":"横向筒选朝向纸上辅助视图或反向的径向入口；侧视长筒选朝骑手左侧或右侧。"},
        "reference_end_hand":{"type":"string","enum":["rider_left","rider_right"],
                              "description":"仅横向五通填写。孔距标注的基准端面对应的骑手侧。"},
        "wall_scope":{"type":"string","enum":["entry_wall_to_lumen"],
                      "description":"仅切所选侧壁至现有内腔。此处理不得表述为图示攻牙深度。"},
        "reason":{"type":"string","minLength":1,"maxLength":800}
    },
    "required":["host","bore","station","callout","entry_face","wall_scope","reason"]
}

_HOSTS = {"base-bb":"Bottom bracket","base-head":"Head tube","base-seat":"Seat tube"}


def drill_refs(proposal):
    return [proposal[k] for k in ("bore","station","callout")]


def _sub(a,b):
    return tuple(x-y for x,y in zip(a,b))


def _dot(a,b):
    return sum(x*y for x,y in zip(a,b))


def _unit(v):
    n=math.hypot(*v)
    if n<1e-8:
        raise ValueError("管轴或投影基准退化。")
    return tuple(x/n for x in v)


def _mid(a,b):
    return tuple((x+y)/2 for x,y in zip(a,b))


def _label(row):
    return str(row.get("label_override") or row.get("text_excerpt") or "").strip()


def _round(row):
    a,b=row.get("cos_axis_xy",[]),row.get("sin_axis_xy",[])
    if not a or not b:
        return 0.
    radius=math.hypot(*a)
    if abs(radius-math.hypot(*b))>.0001*radius or abs(_dot(a,b))>.0001*radius**2:
        return 0.
    return radius


def _same_ends(line,a,b,tol):
    p,q=line["start_xy"],line["end_xy"]
    return min(max(math.dist(p,a),math.dist(q,b)),max(math.dist(p,b),math.dist(q,a)))<=tol


def _annotates(row,placed_scope):
    # A model-space dimension can designate a hole inside an INSERT. Its actual
    # dimension anchors must still hit the measured rim or the exact centre/end pair.
    scope=_scope(row)
    return placed_scope[:len(scope)]==scope


def _corners(cap):
    return (cap["start_xy"],cap["end_xy"])


def _shell_rectangles(lines,diameter,length,tol):
    """Require four actual outline edges at the same placed instance of the drawing."""
    caps=[g for g in lines if abs(math.dist(*_corners(g))-diameter)<=tol]
    for i,first in enumerate(caps):
        u,v=_corners(first)
        for second in caps[i+1:]:
            if _scope(first)!=_scope(second):
                continue
            a,b=_corners(second)
            if math.dist(a,u)>math.dist(b,u):
                a,b=b,a
            delta=_sub(_mid(a,b),_mid(u,v))
            if abs(math.hypot(*delta)-length)>tol or abs(_dot(_unit(_sub(u,v)),delta))>tol:
                continue
            if math.dist(_sub(a,u),_sub(b,v))>tol:
                continue
            walls=[next((g for g in lines if _scope(g)==_scope(first) and _same_ends(g,x,y,tol)),None)
                   for x,y in ((a,u),(b,v))]
            if all(walls):
                yield [first,second],walls


def _axis_style(row):
    style=" ".join(str(row.get(k,"")).upper() for k in ("effective_linetype","effective_layer"))
    return any(t in style for t in ("CENTER","CENTRE","AXIS","ISO04","中心","中线","轴线"))


def _within(row,bounds,tol):
    box=row.get("bounds_xy")
    return bool(box and box[0]>=bounds[0]-tol and box[1]>=bounds[1]-tol and
                box[2]<=bounds[2]+tol and box[3]<=bounds[3]+tol)


def _revision_marker(rows,evidence):
    revision=evidence.get("revision")
    if not revision:
        return None
    reference=evidence.get("revision_text")
    seen=set(evidence.get("source_handles",[]))
    if isinstance(reference,str):
        reference={"handle":reference}
    labels=[]
    for r in rows:
        if r["type"] not in ("TEXT","MTEXT","ATTRIB","ATTDEF") or str(revision).casefold() not in _label(r).casefold():
            continue
        if reference:
            if r["handle"]!=reference.get("handle","").upper() or (
                    "occurrence" in reference and r.get("occurrence",0)!=reference["occurrence"]):
                continue
        elif r["handle"] not in seen:
            continue
        labels.append(r)
    return labels[0] if len(labels)==1 else None


def _same_revision(evidence,marker,view,evid):
    bounds=evidence.get("view_bounds");tol=view["tol"]
    # The side-view evidence must belong to the model's selected window even when the
    # drawing's physically registered auxiliary view extends outside that window.
    if bounds:
        for row in view["side_witnesses"]:
            if view["host"]=="base-bb":
                # A user's side-view window can crop the rim. Its registered datum
                # is the centre of the dimensionally verified circle.
                x,y=row["center_xy"]
                if not (bounds[0]-tol<=x<=bounds[2]+tol and bounds[1]-tol<=y<=bounds[3]+tol):
                    return False
            elif not _within(row,bounds,tol):
                return False
    if not evidence.get("revision"):
        return True
    if marker is None:
        return False
    scope=_scope(marker)
    if scope and all(_scope(r)[:len(scope)]==scope for r in evid):
        return True
    # A bounded, single longitudinal view can use its own caption. An ungrouped
    # second view cannot inherit a version solely because it has a matching width.
    return bool(view["host"]!="base-bb" and bounds and all(_within(r,bounds,tol) for r in [marker,*evid]))


def _host_views(side,sections,straight,circles,scale):
    props=sections.get("values",{})
    basis=(side.get("x_sign",1),side.get("z_sign",1)); origin=side["origin_drawing_xy"]
    lm=side.get("landmarks",{})
    def point(q):
        return tuple(p+v/(sign*scale) for p,v,sign in zip(origin,q,basis))
    lines=[g for g in straight if _visible(g)]
    for host in _HOSTS:
        key=host.removeprefix("base-")
        od=props.get(key+"_od"); wall=props.get("seat_wall")
        ident=props.get(key+"_id") if key!="seat" else (od-2*wall if wall and od else None)
        if not od or not ident or not 0<ident<od:
            continue
        if key=="bb":
            if not lm.get("bb") or not props.get("bb_width"):
                continue
            length=props["bb_width"]; datum=point(lm["bb"])
        else:
            if not lm.get(key+"_bottom") or not lm.get(key+"_top"):
                continue
            low,high=(point(lm[key+suffix]) for suffix in ("_bottom","_top"))
            length=math.dist(low,high)*scale
        diameter=od/scale
        tol=max(.08/scale,.006*diameter)
        for caps,walls in _shell_rectangles(lines,diameter,length/scale,tol):
            c=[_mid(*_corners(g)) for g in caps]
            if key=="bb":
                rings=[g for g in circles if math.dist(g["center_xy"],datum)<=tol and
                       abs(2*_round(g)-diameter)<=tol]
                if not rings:
                    continue
                ray=_unit(_sub(_mid(*c),datum)) if math.dist(_mid(*c),datum)>diameter else None
                if not ray:
                    continue
                # In the registered unfolded view the projection line passes through the side
                # datum and the centres of BOTH caps. Similar diameters alone cannot register a view.
                direction=_unit(_sub(c[1],c[0]))
                if abs(_dot(ray,direction))<.9999:
                    continue
                projector=None
                for g in straight:
                    if not _axis_style(g):
                        continue
                    p,q=sorted(_corners(g),key=lambda v:math.dist(v,datum))
                    delta=_sub(q,p); axis=_unit(delta)
                    if math.dist(p,datum)>tol or abs(_dot(axis,ray))<.9999:
                        continue
                    if all(-tol<=_dot(_sub(x,p),axis)<=math.hypot(*delta)+tol and
                           abs(_dot(_sub(x,p),(-axis[1],axis[0])))<=tol for x in c):
                        projector=g; break
                if projector is None:
                    continue
                extra=[rings[0],projector]
                radial=(ray[0]*basis[0],0.,ray[1]*basis[1])
                axis=(0.,1.,0.)
                center=lm["bb"]
                start=(center[0],0.,center[1])
            else:
                if not _same_ends({"start_xy":c[0],"end_xy":c[1]},low,high,tol):
                    continue
                if math.dist(c[0],low)>tol:
                    caps=caps[::-1];c=c[::-1]
                x0,z0=lm[key+"_bottom"];x1,z1=lm[key+"_top"]
                start=(x0,0.,z0);axis=_unit((x1-x0,0.,z1-z0));radial=(0.,1.,0.)
                extra=[]
            yield dict(host=host,caps=c,rows=[*caps,*walls,*extra],
                       side_witnesses=[extra[0]] if key=="bb" else [*caps,*walls],length=length,od=od,ident=ident,
                       start=start,axis=axis,radial=radial,tol=tol,scope=_scope(caps[0]))


def _signed_longitudinal_views(side,sections,straight,scale):
    """A trimmed/mitered tube can have a finite source axis and a flat cap but no four-edge rectangle."""
    props=sections.get("values",{})
    refs=(side.get("evidence") or {}).get("landmark_refs",{})
    marks=side.get("landmarks",{})
    origin=side["origin_drawing_xy"]
    sign=(side.get("x_sign",1),side.get("z_sign",1))
    for key in ("seat","head"):
        ends=[key+"_bottom",key+"_top"]
        if not all(k in marks for k in ends):
            continue
        od=props.get(key+"_od")
        ident=(od-2*props["seat_wall"] if key=="seat" and od and props.get("seat_wall")
               else props.get(key+"_id"))
        if not od or not ident or not 0<ident<od:
            continue
        world=[marks[k] for k in ends]
        caps=[tuple(c+val/(scale*s) for c,val,s in zip(origin,p,sign)) for p in world]
        tol=max(.05,.003*od)/scale
        raw_refs=[r for r in (refs.get(k) for k in ends) if isinstance(r,dict) and r.get("handle")]
        def signed(row):
            return any(row["handle"]==r["handle"].upper() and
                       row.get("occurrence",0)==r.get("occurrence",0) for r in raw_refs)
        axes=[r for r in straight if signed(r) and _axis_style(r) and _same_ends(r,*caps,tol)]
        if len(axes)!=1:
            continue
        axis=axes[0]
        along=_unit(_sub(caps[1],caps[0]))
        faces=[]
        for row in straight:
            if not signed(row) or not _visible(row) or _scope(row)!=_scope(axis):
                continue
            a,b=_corners(row); mid=_mid(a,b)
            if (abs(math.dist(a,b)-od/scale)<=tol and abs(_dot(_sub(a,b),along))<=tol
                    and min(math.dist(mid,c) for c in caps)<=tol):
                faces.append(row)
        if faces:
            x,z=world[0];dx,dz=_unit(_sub(world[1],world[0]))
            yield dict(host="base-"+key,caps=caps,rows=[axis,*faces],side_witnesses=[axis,*faces],
                       length=math.dist(*world),od=od,ident=ident,start=(x,0.,z),axis=(dx,0.,dz),radial=(0.,1.,0.),
                       tol=tol,scope=_scope(axis))


def _dimension_span(row):
    """The native dimension measurement is in its definition's units before INSERT placement."""
    m=row.get("measurement_in_definition")
    a,b,c,d,*_=row.get("definition_transform",(1,0,0,1,0,0))
    sx,sy=math.hypot(a,b),math.hypot(c,d)
    if m is None or sx<=0 or abs(sx-sy)>1e-6*sx or abs(a*c+b*d)>1e-6*sx*sy:
        return None
    return abs(m)*sx


_THREAD_LABEL=re.compile(r"M\s*(<>|\d+(?:\.\d+)?)(?:\s*[x×]\s*\d+(?:\.\d+)?)?"
                         r"(?:\s*(?:TAP(?:PED)?(?:\s+HOLE)?|THREAD(?:ED)?(?:\s+HOLE)?|牙[纹紋]孔|螺[纹紋]孔|攻牙))?",re.I)


def _bore_callout(mark,hole,circles,arcs,tol,scale):
    center=hole["center_xy"]; radius=_round(hole)
    marked=_dimension_span(mark)
    if not marked:
        return None
    text=_label(mark)
    thread=_THREAD_LABEL.fullmatch(text)
    if not thread:
        if text not in ("","<>","Ø<>","⌀<>","%%c<>"):
            return None
        return [] if (abs(marked-2*radius)<=tol and
                      abs(math.dist(mark["anchor_xy"],center)-radius)<=tol) else None
    # The diameter dimension may designate either the pilot or the concentric nominal thread arc.
    major=marked if thread[1]=="<>" else float(thread[1])/scale
    matches=[arc for arc in arcs if _scope(arc)==_scope(hole) and
             math.dist(arc["center_xy"],center)<=tol and abs(_round(arc)*2-major)<=tol
             and abs(abs(arc["sweep_rad"])-1.5*math.pi)<.14 and _round(arc)>radius+tol]
    rim=math.dist(mark["anchor_xy"],center)
    if len(matches)!=1 or not any(abs(marked-d*2)<=tol and abs(rim-d)<=tol for d in (radius,major/2)):
        return None
    pilots=[q for q in circles if _scope(q)==_scope(hole) and math.dist(q["center_xy"],center)<=tol
            and _round(q)<major/2-tol]
    return matches if len(pilots)==1 else None


_TEXT_TYPES={"TEXT","MTEXT","ATTRIB","ATTDEF"}
_HOST_TITLE={
    "base-bb":r"\bBB\b|\bBOTTOM[\s-]+BRACKET\b|五通",
    "base-head":r"\bHEAD[\s-]+TUBE\b|头管|頭管",
    "base-seat":r"\bSEAT[\s-]+TUBE\b|座管|立管",
}
_VIEW_TITLE=r"\b(?:VIEW|PROJECTION)\b|视图|視圖|俯视|仰视|俯視|仰視|展开图|展開圖"
_ENTRY_EN=r"\b(?:DRILL(?:ED|ING)?|BOR(?:E|ED|ING))\s+FROM\s+(?:THE\s+)?(TOP|BOTTOM)\b"
_ENTRY_ZH=r"(?:从|從|自|由)([顶頂上下底])(?:表面|端面|面|側|侧|部|方)(?:向(?:上|下))?\s*(?:钻|鑽|打孔|进刀|進刀)"


def _entry_marks(text):
    """Only positive machining language declares a face. A view title has no such meaning."""
    text=text.upper()
    marks=[]
    for clause in re.split(r"[;；。]",text):
        hits=[]
        for m in re.finditer(_ENTRY_EN,clause):
            # "from bottom bracket", "from top left" and "from top view" refer to
            # a component, corner or drawing convention rather than a world face.
            tail=clause[m.end():]
            if not re.match(r"[\s-]+(?:BRACKET|TUBE|VIEW|CORNER|EDGE|END|LEFT|RIGHT|OF\s+(?:THE\s+)?(?:PAGE|DRAWING|SHEET))\b",tail):
                hits.append(m[1])
        hits+=["TOP" if m[1] in "上顶頂" else "BOTTOM" for m in re.finditer(_ENTRY_ZH,clause)]
        if not hits:
            continue
        if re.search(r"\b(?:NO|NOT|NEVER|AVOID|EITHER|MAY|OPTIONAL|OR)\b|禁止|不得|不可|不要|不从|不從|勿|可选|可選|或",clause):
            marks.append("UNRESOLVED")
        else:
            marks.extend(hits)
    return marks


def _paper_hand(text):
    """Handedness of the page's upper cap is independent of the drilling side."""
    text=text.upper()
    hands=[]
    for m in re.finditer(r"\b(LEFT|RIGHT)\s+(?:IS\s+)?(UP|DOWN)\b",text):
        left=(m[1]=="LEFT")== (m[2]=="UP")
        hands.append("rider_left" if left else "rider_right")
    for m in re.finditer(r"(?:骑手|騎手)?([左右])(?:侧|側|端)(?:位于|位於|在|朝|为|為)(?:图|圖|纸|紙)?([上下])方",text):
        left=(m[1]=="左")== (m[2]=="上")
        hands.append("rider_left" if left else "rider_right")
    return hands


def _linked_notes(dxf,scan,notes):
    # Source coverage preserves model-space LEADER vertices and the explicit DXF
    # annotation handle. The first vertex is the arrow tip, not the note anchor.
    if not any(k.startswith("LEADER/") for k in scan.get("skipped",{})) or not any(_entry_marks(_label(r)) for r in notes):
        return {}
    from frame_source_coverage import source_evidence
    links={}
    for item in source_evidence(dxf)["items"]:
        if item["kind"]!="leader" or not item.get("vertices_xy"):
            continue
        points=item["vertices_xy"]
        row={"handle":item["handles"][0],"occurrence":0,"bounds_xy":[
            min(p[0] for p in points),min(p[1] for p in points),max(p[0] for p in points),max(p[1] for p in points)]}
        for handle in item.get("annotation_handles",[]):
            links.setdefault(handle,[]).append((points[0],row))
    return links


def _direction_constraints(v,face,hole,notes,circles,scale,eligible,links):
    diameter=2*_round(hole)
    center=hole["center_xy"]; a,b=v["caps"]; along=_unit(_sub(b,a)); normal=(-along[1],along[0])
    width=math.dist(a,b); od=v["od"]/scale; tol=v["tol"]
    def local(point,padding):
        delta=_sub(point,a)
        return (-padding<=_dot(delta,along)<=width+padding and abs(_dot(delta,normal))<=od/2+padding)
    nearby=[r for r in notes if _annotates(r,v["scope"]) and local(r["anchor_xy"],od) and eligible(r)]
    titles=[r for r in nearby if re.search(_VIEW_TITLE,_label(r),re.I)]
    def has_host(row):
        value=_label(row)
        return (re.search(_HOST_TITLE[v["host"]],value,re.I) and
                not any(re.search(pattern,value,re.I) for key,pattern in _HOST_TITLE.items() if key!=v["host"]))
    host_titles=[r for r in titles if has_host(r)]
    foreign_titles=[r for r in titles if r not in host_titles]
    same_bores=[r for r in circles if _scope(r)==v["scope"] and abs(_round(r)*2-diameter)<=tol
                and local(r["center_xy"],tol)]
    def proof(row):
        return {"handle":row["handle"],"occurrence":row.get("occurrence",0),"text":_label(row)}
    entry=[];hand=[];sources=[]
    def collect(dst,values,row):
        if values:
            dst.extend((value,row) for value in values)
            if row not in sources:
                sources.append(row)
    # A loose note needs a unique matching diameter inside this exact host rectangle
    # plus an owning host caption or an explicit host name. Unrelated drawings on the
    # same sheet and equal-size bores within one view cannot borrow this machining note.
    for row in notes:
        text=_label(row); tags=_entry_marks(text)
        if not tags:
            continue
        sizes=[float(s) for s in re.findall(r"(?:\bDIA(?:METER)?\.?\s*|[⌀ØΦφ]|%%C\s*|直径\s*|直徑\s*)(\d+(?:\.\d+)?)",text,re.I)]
        named={key for key,pattern in _HOST_TITLE.items() if re.search(pattern,text,re.I)}
        if named and named!={v["host"]}:
            continue
        attached=[] if _scope(row) else links.get(row["handle"],[])
        if attached:
            arrows=[line for point,line in attached if min(math.dist(point,center),abs(math.dist(point,center)-diameter/2))<=tol]
            # If a linked note actually points elsewhere, proximity cannot reassign it.
            if len(arrows)!=len(attached) or not eligible(row) or not all(eligible(line) for line in arrows):
                continue
            sources.extend(line for line in arrows if line not in sources)
            if sizes and (len(sizes)!=1 or abs(sizes[0]-diameter)>tol):
                tags=["UNRESOLVED"]
            collect(entry,tags,row)
            continue
        if (row not in nearby or len(same_bores)!=1 or math.dist(row["anchor_xy"],center)>2*od
                or len(sizes)!=1 or abs(sizes[0]-diameter)>tol):
            continue
        point=row["anchor_xy"]
        owner=min(host_titles,key=lambda t:math.dist(t["anchor_xy"],point),default=None)
        dist=math.dist(point,owner["anchor_xy"]) if owner else math.inf
        if not named and (dist>od or any(math.dist(t["anchor_xy"],point)<=dist+tol for t in foreign_titles)):
            continue
        if not named and owner not in sources:
            sources.append(owner)
        collect(entry,tags,row)
    # The reference-end hand only follows a local caption for this particular host.
    # A rotated axial projection does not acquire a vertical page convention.
    if v["host"]=="base-bb" and abs(along[1])>=.9999:
        ref_is_up=v["caps"][face][1]>v["caps"][1-face][1]
        for title in host_titles:
            hands=_paper_hand(_label(title))
            if not ref_is_up:
                hands=["rider_right" if h=="rider_left" else "rider_left" for h in hands]
            collect(hand,hands,title)
    def constraint(marks,kind):
        values={value for value,_ in marks}
        refs=[]
        for _,row in marks:
            item=proof(row)
            if item not in refs:
                refs.append(item)
        if not values:
            return {"status":"assumed","evidence":[]}
        if len(values)!=1 or "UNRESOLVED" in values:
            return {"status":"conflict","evidence":refs}
        value=next(iter(values))
        if kind=="entry_face":
            if abs(v["radial"][2])<.9999:
                return {"status":"unsupported","physical_face":value,"evidence":refs}
            same=(v["radial"][2]>0)==(value=="TOP")
            return {"status":"source","required":"toward_projection" if same else "away_from_projection",
                    "physical_face":value,"unit_xyz":[0.,0.,1. if value=="TOP" else -1.],"evidence":refs}
        return {"status":"source","required":value,"evidence":refs}
    return {"entry_face":constraint(entry,"entry_face"),"reference_end_hand":constraint(hand,"reference_end_hand")},sources


def _matches(dxf,side,sections,*,unresolved_marks=None):
    if not side.get("origin_drawing_xy"):
        return []
    scale=float(side.get("drawing_unit_to_mm",1.))
    scan,rows=drawing_snapshot(dxf)
    if not scan.get("complete_scan"):
        raise ValueError("图元读取未完成，无法唯一辨认径向孔。")
    count=Counter(r["handle"] for r in rows)
    evidence=side.get("evidence") or {}
    marker=_revision_marker(rows,evidence)
    def ref(r):
        h=r["handle"]
        return f"{h}@{r.get('occurrence',0)}" if count[h]>1 else h
    straight=[r for r in rows if r.get("type") in ("LINE","POLYLINE","LWPOLYLINE") and
              "start_xy" in r and "cos_axis_xy" not in r and math.dist(*_corners(r))>1e-8]
    circles=[r for r in rows if r.get("type")=="CIRCLE" and _visible(r) and _round(r)]
    dims=[r for r in rows if r.get("type")=="DIMENSION"]
    notes=[r for r in rows if r.get("type") in _TEXT_TYPES and r.get("anchor_xy") and _visible(r)]
    links=_linked_notes(dxf,scan,notes)
    stations=[r for r in dims if len(r.get("extension_points_xy",[]))==2 and
              _uses_dimension_value(_label(r)) and r.get("dimension_type") in ("linear","aligned",None)]
    callouts=[r for r in dims if r.get("dimension_type")=="diameter" and r.get("measurement_in_definition") and
              r.get("anchor_xy")]
    matches=[]; seen=set()
    arcs=[r for r in rows if r["type"]=="ARC" and "center_xy" in r and _visible(r)]
    views=[*_host_views(side,sections,straight,circles,scale),*_signed_longitudinal_views(side,sections,straight,scale)]
    for v in views:
        tol=v["tol"];a,b=v["caps"]
        along=_unit(_sub(b,a)); normal=(-along[1],along[0])
        for hole in circles:
            center=hole["center_xy"];r=_round(hole);u=_dot(_sub(center,a),along)
            if (_scope(hole)!=v["scope"] or abs(_dot(_sub(center,a),normal))>tol or
                not r+tol<u<math.dist(a,b)-r-tol or 2*r*scale>=v["ident"]):
                continue
            if unresolved_marks is not None and v["host"]!="base-bb":
                for mark in callouts:
                    size=_dimension_span(mark)
                    if (size and 2*r<=size+tol and _THREAD_LABEL.fullmatch(_label(mark)) and _annotates(mark,v["scope"])
                            and abs(math.dist(mark["anchor_xy"],center)-size/2)<=tol
                            and _same_revision(evidence,marker,v,[*v["rows"],hole,mark])):
                        k=(v["host"],ref(mark))
                        pending=unresolved_marks.setdefault(k,{"center_xy":center,"circles":{},"marking":_label(mark)})
                        pending["circles"][ref(hole)]=2*r*scale
            for dim in stations:
                e,q=sorted(dim["extension_points_xy"],key=lambda p:math.dist(p,center))
                face=min(range(2),key=lambda j:math.dist(q,v["caps"][j]))
                span=math.dist(center,v["caps"][face])
                if (not _annotates(dim,v["scope"]) or math.dist(e,center)>tol or math.dist(q,v["caps"][face])>tol or
                    abs((_dimension_span(dim) or 0)-span)>tol):
                    continue
                for mark in callouts:
                    if not _annotates(mark,v["scope"]):
                        continue
                    text=_label(mark)
                    extras=_bore_callout(mark,hole,circles,arcs,tol,scale)
                    if extras is None:
                        continue
                    evid=[*v["rows"],hole,dim,mark,*extras]
                    if not _same_revision(evidence,marker,v,evid):
                        continue
                    constraints,notes_used=_direction_constraints(v,face,hole,notes,circles,scale,
                        lambda note:_same_revision(evidence,marker,v,[*evid,note]),links)
                    evid.extend(notes_used)
                    props={"host":v["host"],"bore":ref(hole),"station":ref(dim),"callout":ref(mark)}
                    # A rectangle and a signed finite axis can certify the same host.
                    # Distinct placed views or a different reference end must remain ambiguous.
                    signature=(tuple(props.values()),v["scope"],tuple(v["caps"][face]),
                               tuple(v["caps"][1-face]),tuple(v["radial"]))
                    if signature in seen:
                        continue
                    seen.add(signature)
                    matches.append((v,face,{"proposal":props,"host":v["host"],"bore_diameter_mm":round(2*r*scale,6),
                        **({"nominal_thread_mm":round(2*_round(extras[0])*scale,6)} if extras else {}),
                        "source_constraints":constraints,
                        "axial_from_end_mm":round(span*scale,6),"marking":text,"choices":{
                            "entry_face":["toward_projection","away_from_projection"] if v["host"]=="base-bb" else ["rider_left","rider_right"],
                            **({"reference_end_hand":["rider_left","rider_right"]} if v["host"]=="base-bb" else {}),
                            "wall_scope":["entry_wall_to_lumen"]},
                        "registration":{"bore_xy":list(center),"reference_end_xy":list(v["caps"][face]),
                            "opposite_end_xy":list(v["caps"][1-face]),
                            **({"toward_projection_unit_xyz":[round(x,6) for x in v["radial"]]}
                               if v["host"]=="base-bb" else {})},
                        "source_refs":[{"handle":g["handle"],"occurrence":g.get("occurrence",0)} for g in evid],
                        "assumptions":[*(["进钻面无唯一原图证据，按建模假设。"] if constraints["entry_face"]["status"]=="assumed" else []),
                            *(["横向基准端的左右归属按建模假设。"] if v["host"]=="base-bb" and constraints["reference_end_hand"]["status"]=="assumed" else []),
                            "单壁切至内腔。螺距、攻牙深度和牙型未作实测。"]}))
    return matches


def drill_candidates(dxf,side,sections):
    return [candidate for _,_,candidate in _matches(dxf,side,sections)]


def resolve_drills(dxf,side,sections,proposals,*,enforce_direction=True):
    if not isinstance(proposals,list) or len(proposals)>24:
        raise ValueError("径向孔清单须为最多24项的数组。")
    if not proposals:
        return []
    from frame_agent_plan import _schema
    matches=_matches(dxf,side,sections)
    result=[];occupied=set()
    def agrees(actual,expected):
        actual=str(actual).upper().replace("#","@"); expected=str(expected).upper()
        return actual==expected or ("@" not in expected and actual==expected+"@0")
    for i,p in enumerate(proposals,1):
        _schema(p,RADIAL_DRILL_SCHEMA,f"drill-{i}")
        chosen=[(v,face,c) for v,face,c in matches if all(agrees(p.get(k,""),value) for k,value in c["proposal"].items())]
        if len(chosen)!=1:
            raise ValueError("当前范围和版次内，孔、指向该孔的直径标注、孔心至端面的尺寸和宿主投影必须唯一配准。请先查 radial_drill_candidates。")
        v,face,c=chosen[0];host=v["host"]
        if p["entry_face"] not in c["choices"]["entry_face"] or (host=="base-bb")!=bool(p.get("reference_end_hand")):
            raise ValueError("请按当前宿主明确钻入面，横向五通还要选择标注基准端的左右归属。")
        physical=(host,c["proposal"]["bore"])
        if physical in occupied:
            raise ValueError("同一宿主的同一个孔投影不可重复钻削。")
        occupied.add(physical)
        constraints=c["source_constraints"]; selected=dict(p); conflicts=[]
        for field,rule in constraints.items():
            status=rule["status"]
            if status=="assumed":
                continue
            evidence_note=" / ".join(f"{e['handle']}@{e['occurrence']} {e['text']}" for e in rule["evidence"])
            if status=="source":
                required=rule["required"]
                if p.get(field)!=required:
                    conflicts.append(f"{field}={p.get(field)} 与原图不符，需改为 {field}={required} ({evidence_note})")
                selected[field]=required
            else:
                conflicts.append(f"{field} 的本图注记冲突或不能配准到此建模方向，请重新定位 ({evidence_note})")
        if conflicts and enforce_direction:
            raise ValueError("；".join(conflicts))
        sign=1 if selected["entry_face"] in ("toward_projection","rider_left") else -1
        rider_left=1 if side.get("lateral_axis")=="positive_y_rider_left" else -1
        if host!="base-bb":
            sign*=rider_left
        spec={"name":f"{_HOSTS[host]} radial pilot {i}","host":_HOSTS[host],"host_key":host,
              "diameter_mm":c["bore_diameter_mm"],"station_mm":c["axial_from_end_mm"],"reference_end":face,
              "reference_sign":rider_left*(1 if selected.get("reference_end_hand")=="rider_left" else -1),
              "source_constraints":constraints,
              "radial":constraints["entry_face"].get("unit_xyz",[sign*x for x in v["radial"]]),"axis":list(v["axis"]),"start":list(v["start"]),
              "nominal_length_mm":v["length"],"nominal_od_mm":v["od"],"nominal_id_mm":v["ident"],
              "marking":c["marking"],"reason":p["reason"],"source_refs":c["source_refs"],
              "handles":list(dict.fromkeys(r["handle"] for r in c["source_refs"])),"assumptions":c["assumptions"]}
        if conflicts:
            spec["selection_conflict"]="；".join(conflicts)
        result.append(spec)
    return result
