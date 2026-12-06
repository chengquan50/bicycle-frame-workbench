"""Register a dimensioned double-eye spring unit using one installed side-view block."""
import math
import re
import statistics
from collections import defaultdict

from frame_agent_evidence import drawing_snapshot

_REF = {"type": "string", "pattern": "^[a-fA-F0-9]{1,32}$"}
EYE_LINK_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {"insert": _REF, "axis_dimension": _REF,
                   "name": {"type":"string", "minLength":1, "maxLength":120},
                   "reason": {"type":"string", "minLength":1, "maxLength":600}},
    "required": ["insert", "axis_dimension", "name", "reason"],
    "description": "选主视中真实安装的双孔眼弹簧组件图块和两端安装宽×孔距×安装宽标注；读图工具从同块复测孔、簧丝与筒体。"}
_WIDTHS = re.compile(r"(\d+(?:\.\d+)?)\s*W\s*[*×x]\s*(<>|\d+(?:\.\d+)?)\s*L\s*[*×x]\s*(\d+(?:\.\d+)?)\s*W", re.I)


def eye_link_refs(proposal):
    return [proposal["insert"], proposal["axis_dimension"]]


def _round_radius(row, scale):
    if row["type"] not in ("CIRCLE","ARC"):
        return None
    axes=[row.get(key,[]) for key in ("cos_axis_xy","sin_axis_xy")]
    if not all(len(a)==2 for a in axes):
        return None
    r,s=[math.hypot(*a)*scale for a in axes]
    if min(r,s)<=0 or abs(r-s)>max(.008,.001*r) or abs(sum(a*b for a,b in zip(*axes)))*scale**2>.001*r*s:
        return None
    return (r+s)/2


def _cluster(rows, tolerance):
    groups=[]
    for value, row in sorted(rows,key=lambda pair:pair[0]):
        if not groups or value-groups[-1][0][0]>tolerance:
            groups.append([])
        groups[-1].append((value,row))
    return groups


def _derive(block, dimension, rows, side, scale):
    label=_WIDTHS.fullmatch(dimension.get("label_override","").strip())
    ends=dimension.get("extension_points_xy",[])
    if not label or dimension.get("dimension_type")!="aligned" or len(ends)!=2:
        return None
    nominal=math.dist(*ends)*scale
    widths=[float(label[i])*scale for i in (1,3)]
    if not min(widths)>0 or not nominal>max(widths):
        return None
    if label[2]!="<>" and abs(float(label[2])*scale-nominal)>max(.3,.002*nominal):
        return None
    tol=max(.15,min(.4,nominal*.002))
    layers_excluded=("HIDDEN","CENTER","CENTRE","DASH","ISO04")
    physical=[r for r in rows if not any(x in r.get("effective_linetype","").upper() for x in layers_excluded)]
    circles=[(r,rad) for r in physical if (rad:=_round_radius(r,scale)) and r["type"]=="CIRCLE"]
    eyes=[]
    for endpoint in ends:
        matches=sorted(((rad,r) for r,rad in circles if math.dist(r["center_xy"],endpoint)*scale<=tol),
                       key=lambda pair:pair[0])
        if len(matches)<2:
            return None
        bore,first=matches[0]
        center=first["center_xy"]
        rings=[(rad,r) for r in physical if (rad:=_round_radius(r,scale)) and math.dist(r["center_xy"],center)*scale<tol]
        outer,last=max(rings,key=lambda pair:pair[0])
        if outer<=bore+tol:
            return None
        eyes.append(dict(center=center,bore=bore,outer=outer,refs=[first["handle"],last["handle"]]))
    a,b=[e["center"] for e in eyes]
    length=math.dist(a,b)*scale
    t=[(q-p)*scale/length for p,q in zip(a,b)]
    def local(p):
        x,y=[(k-o)*scale for k,o in zip(p,a)]
        return x*t[0]+y*t[1], -x*t[1]+y*t[0]
    def mounted(p):
        origin=side.get("origin_drawing_xy",[0,0])
        return [(p[0]-origin[0])*scale*side.get("x_sign",1),(p[1]-origin[1])*scale]
    # A marked native axis must span both eyes, in the same block instance.
    axes=[r for r in rows if r["type"]=="LINE" and
          any(s in r.get("effective_linetype","").upper() for s in ("CENTER","CENTRE","ISO04")) and
          min(max(math.dist(r[k],p)*scale for k,p in zip(order,(a,b))) for order in
              (("start_xy","end_xy"),("end_xy","start_xy")))<=tol]
    if not axes:
        return None
    # Circular wire sections alternating above/below the eye axis independently
    # constrain wire radius, pitch, coil diameter and all shown half-turn stations.
    sections=[]
    for row,rad in circles:
        station,height=local(row["center_xy"])
        if 0<station<length and abs(height)>2*rad and rad<min(e["outer"] for e in eyes):
            sections.append((rad,(station,height,row["handle"])))
    springs=[]
    for group in _cluster(sections,max(.04,tol/2)):
        wire=statistics.median(x for x,_ in group)
        turns=sorted(item for _,item in group)
        if len(turns)<5 or any(p[1]*q[1]>=0 for p,q in zip(turns,turns[1:])):
            continue
        pitches=[q[0]-p[0] for p,q in zip(turns,turns[2:])]
        radii=[abs(p[1]) for p in turns]
        if max(radii)-min(radii)>max(2*tol,statistics.median(radii)*.08):
            continue
        if max(pitches)>min(pitches)*1.40 or min(pitches)<2.1*wire:
            continue
        springs.append((wire,turns))
    if len(springs)!=1:
        return None
    wire,turns=springs[0]
    radius=statistics.median(abs(p[1]) for p in turns)
    lines=[]
    for row in physical:
        if row["type"]=="LINE":
            lines.append((*sorted([local(row["start_xy"]),local(row["end_xy"])]),row["handle"]))
    shoulders=[]
    for p,q,ref in lines:
        if abs(p[0]-q[0])<tol and max(abs(p[1]),abs(q[1]))>radius+.30*wire and min(p[0],q[0])>0:
            shoulders.append(((p[0]+q[0])/2,(p[1],q[1],ref)))
    collars=[]
    for group in _cluster(shoulders,max(tol,.25*wire)):
        heights=[n for _,(p,q,_) in group for n in (p,q)]
        if min(heights)<-radius and max(heights)>radius:
            collars.append((statistics.mean(z for z,_ in group),
                            (max(heights)-min(heights))/2,[m[2] for _,m in group]))
    left=[x for x in collars if x[0]<turns[0][0]]
    right=[x for x in collars if x[0]>turns[-1][0]]
    if len(left)!=2 or len(right)!=2:
        return None
    collars=[dict(start=ends[0][0],end=ends[1][0],radius=statistics.mean(c[1] for c in ends),
                  refs=ends[0][2]+ends[1][2]) for ends in (left,right)]
    # Reconcile interrupted upper/lower cylinder wall lines (the coil hides
    # portions of the rod) only within this particular registered symbol.
    parallel=[]
    for p,q,ref in lines:
        h=(p[1]+q[1])/2
        if q[0]-p[0]>max(tol*4,wire) and abs(p[1]-q[1])<=tol and wire*.7<abs(h)<radius:
            parallel.append((abs(h),(p[0],q[0],h,ref)))
    bands=[]
    for group in _cluster(parallel,max(tol,.15)):
        traces=[s for _,s in group]
        pos=[s for s in traces if s[2]>0];neg=[s for s in traces if s[2]<0]
        if not pos or not neg:
            continue
        start=max(min(x[0] for x in pos),min(x[0] for x in neg))
        end=min(max(x[1] for x in pos),max(x[1] for x in neg))
        if end-start<wire or end<=collars[0]["end"] or start>=collars[1]["end"]:
            continue
        bands.append(dict(start=max(collars[0]["end"],start),end=end,radius=statistics.median(x for x,_ in group),
                          refs=[k[3] for k in traces]))
    bands.sort(key=lambda c:c["start"])
    if not bands or bands[0]["start"]-collars[0]["end"]>3*wire or bands[-1]["end"]<collars[1]["end"]:
        return None
    if any(abs(x["end"]-y["start"])>2*wire for x,y in zip(bands,bands[1:])):
        return None
    for i,band in enumerate(bands):
        band["start"]=bands[i-1]["end"] if i else collars[0]["end"]
    # Avoid accepting a nearby auxiliary placement as the installed part.
    bounds=side.get("evidence",{}).get("view_bounds")
    if bounds and not all(bounds[0]<=p[0]<=bounds[2] and bounds[1]<=p[1]<=bounds[3] for p in (a,b)):
        return None
    landmarks=side.get("landmarks")
    if landmarks:
        values=list(landmarks.values())
        pad=max(widths)*2
        for x,z in [mounted(a),mounted(b)]:
            if not (min(p[0] for p in values)-pad<=x<=max(p[0] for p in values)+pad and
                    min(p[1] for p in values)-pad<=z<=max(p[1] for p in values)+pad):
                return None
    return dict(eyes=[dict(xz=mounted(e["center"]),bore_radius=e["bore"],outer_radius=e["outer"],
                           width=w,refs=e["refs"]) for e,w in zip(eyes,widths)],eye_distance_mm=length,
                axis_ref=axes[0]["handle"],axis_dimension=dimension["handle"],insert=block,
                spring_wire_radius_mm=wire,spring_stations=[[s,h] for s,h,_ in turns],
                spring_refs=[x[2] for x in turns],collars=collars,body_bands=bands,
                assumptions=["两端横向宽度来自孔距标注，双眼组件中心面暂取车架中心面。",
                             "弹簧按侧视各半圈圆心与簧丝直径重建；旋向、端圈磨平方式、内部阻尼和紧固件未标。"])


def _registered(dxf,side,unit_info):
    scale=side.get("drawing_unit_to_mm") or (unit_info or {}).get("mm_per_unit")
    if not scale:
        return []
    _,rows=drawing_snapshot(dxf)
    groups=defaultdict(list)
    for r in rows:
        chain=r.get("insert_path",[])
        if chain:
            key=tuple((n["handle"],n.get("row",0),n.get("column",0)) for n in chain)
            groups[key].append(r)
    # The schema names an installed block by its unique handle. Repeated cells
    # and nested definitions with repeated placements need a narrower selector.
    counts=defaultdict(int)
    for key in groups:
        counts[key[-1][0]]+=1
    dims=[d for d in rows if d["type"]=="DIMENSION" and _WIDTHS.fullmatch(d.get("label_override","").strip())]
    out=[]
    for d in dims:
        for key,group in groups.items():
            handle=key[-1][0]
            if counts[handle]!=1:continue
            item=_derive(handle,d,group,side,scale)
            if item is None and len(d.get("extension_points_xy",[]))==2:
                widths=_WIDTHS.fullmatch(d["label_override"].strip())
                reverse=dict(d,extension_points_xy=list(reversed(d["extension_points_xy"])),
                             label_override=f"{widths[3]}W*{widths[2]}L*{widths[1]}W")
                item=_derive(handle,reverse,group,side,scale)
            if item:out.append(item)
    return out


def eye_link_candidates(dxf,side=None,unit_info=None):
    return [dict(kind="dimensioned_double_eye_coil", eye_distance_mm=round(item["eye_distance_mm"],3),
                 eye_widths_mm=[e["width"] for e in item["eyes"]],
                 bore_diameters_mm=[round(2*e["bore_radius"],3) for e in item["eyes"]],
                 coil_wire_diameter_mm=round(item["spring_wire_radius_mm"]*2,3),
                 handles=[item["insert"],item["axis_dimension"]],
                 proposal=dict(insert=item["insert"],axis_dimension=item["axis_dimension"],name="双眼弹簧组件",
                               reason="所选主视同一图块含贯穿双眼的中心线、轴向宽长宽标注、重复的正反簧丝截面及双壁。"),
                 assumptions=item["assumptions"]) for item in _registered(dxf,side or {},unit_info)]


def resolve_eye_links(dxf,side,items):
    candidates=_registered(dxf,side,None)
    result=[]; used=set()
    for proposal in items:
        matches=[x for x in candidates if x["insert"]==proposal["insert"].upper() and
                 x["axis_dimension"]==proposal["axis_dimension"].upper()]
        if len(matches)!=1 or matches[0]["insert"] in used:
            raise ValueError("双眼件须有同一已放置图块的双孔、原生贯穿轴线、簧丝截面及相符的安装宽度和孔距标注。")
        item=matches[0]; used.add(item["insert"])
        result.append(dict(item,name=proposal["name"],reason=proposal["reason"]))
    return result
