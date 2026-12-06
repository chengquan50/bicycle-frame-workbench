"""Register an offset pivot carrier from a two-bore side plate and a transverse assembly view."""
import math
from collections import defaultdict
from frame_agent_evidence import drawing_snapshot
from frame_eye_links import _round_radius

_REF={"type":"string","pattern":"^[a-fA-F0-9]{1,32}$"}
PIVOT_SCHEMA={"type":"object","additionalProperties":False,"properties":{
    "side_insert":_REF,"transverse_insert":_REF,"name":{"type":"string","minLength":1,"maxLength":120},
    "reason":{"type":"string","minLength":1,"maxLength":600}},
    "required":["side_insert","transverse_insert","name","reason"],
    "description":"双孔枢轴连接总成：选择与五通共享圆心的侧视双孔板图块，以及同一轴心距、同一基准内外径的横向装配图块。"}
_TOL=.12


def pivot_refs(p):
    return [p["side_insert"],p["transverse_insert"]]


def _axis(r):
    return any(x in r.get("effective_linetype","").upper() for x in ("CENTER","CENTRE","ISO04"))


def _style(r):
    style=r.get("effective_linetype","").upper()
    if _axis(r):return "axis"
    return "hidden" if any(x in style for x in ("HIDDEN","DASH","ISO02")) else "solid"


def _enclosures(rows):
    groups=defaultdict(list)
    for r in rows:
        chain=r.get("insert_path",[])
        if chain:
            n=chain[0]
            groups[(n["handle"],n.get("row",0),n.get("column",0))].append(r)
    return groups


def _side(rows,scale):
    circles=[(r,rad) for r in rows if r["type"]=="CIRCLE" and (rad:=_round_radius(r,scale))]
    if len(circles)<4:
        return []
    result=[]
    draw=[r for r in rows if r["type"] in ("LINE","ARC") and _style(r)=="solid"]
    if not 3<=len(draw)<=80:
        return []
    for axis in rows:
        if axis["type"]!="LINE" or not _axis(axis):
            continue
        groups=[]
        for p in (axis["start_xy"],axis["end_xy"]):
            rings=sorted([(rad,r) for r,rad in circles if math.dist(r["center_xy"],p)*scale<=_TOL],key=lambda k:k[0])
            if len(rings)!=2 or rings[0][0]+_TOL>=rings[1][0]:
                break
            groups.append(dict(center=rings[0][1]["center_xy"],inner=rings[0][0],outer=rings[1][0],
                               refs=[row["handle"] for _,row in rings]))
        if len(groups)!=2:continue
        edges=[]
        for r in draw:
            e=dict(start=r["start_xy"],end=r["end_xy"],ref=r["handle"])
            if r["type"]=="ARC":
                t=r["start_parameter_rad"]+r["sweep_rad"]/2
                e["mid"]=[v+math.cos(t)*a+math.sin(t)*b for v,a,b in zip(r["center_xy"],r["cos_axis_xy"],r["sin_axis_xy"])]
            edges.append(e)
        loop=[edges[0]]; free=edges[1:]
        while free:
            end=loop[-1]["end"]
            found=[(i,k) for i,e in enumerate(free) for k in ("start","end") if math.dist(end,e[k])*scale<=_TOL]
            if len(found)!=1:break
            i,k=found[0];e=free.pop(i)
            if k=="end":e=dict(e,start=e["end"],end=e["start"])
            loop.append(e)
        if not free and math.dist(loop[-1]["end"],loop[0]["start"])*scale<=_TOL:
            result.append((groups,loop,axis["handle"]))
    return result


def _transverse(rows,bb,target,scale,span,dims):
    axes=[r for r in rows if r["type"]=="LINE" and _axis(r)]
    # A transverse assembly must show the two axle centers and their separation.
    for connector in axes:
        if abs(math.dist(connector["start_xy"],connector["end_xy"])*scale-span)>_TOL:continue
        for first,last in (("start_xy","end_xy"),("end_xy","start_xy")):
            p,q=connector[first],connector[last]
            t=[(y-x)/math.dist(p,q) for x,y in zip(p,q)]; n=[-t[1],t[0]]
            def local(point):
                dx,dy=[(a-b)*scale for a,b in zip(point,p)]
                return dx*t[0]+dy*t[1],dx*n[0]+dy*n[1]
            axes_here=set()
            for r in axes:
                (a,b),(c,d)=map(local,(r["start_xy"],r["end_xy"]))
                if abs(a-c)<_TOL and min(b,d)<-_TOL and max(b,d)>_TOL:
                    for s in (0,span):
                        if abs((a+c)*.5-s)<_TOL:
                            axes_here.add(s)
            if len(axes_here)!=2:continue
            leaves=defaultdict(list)
            for row in rows:
                if row["type"]=="LINE" and _style(row)!="axis":
                    (s1,y1),(s2,y2)=map(local,(row["start_xy"],row["end_xy"]))
                    if abs(s2-s1)<_TOL and abs(y2-y1)>_TOL:
                        key=tuple((v["handle"],v["row"],v["column"]) for v in row["insert_path"])
                        leaves[key].append(((s1+s2)/2,min(y1,y2),max(y1,y2),_style(row),row["handle"]))
            def diameters(s):
                matches=[]
                for key,lines in leaves.items():
                    for a,l,h,style,ref in lines:
                        if a<s+_TOL:continue
                        for b,v,w,style2,ref2 in lines:
                            if abs((a+b)/2-s)<_TOL and abs(l-v)<_TOL and abs(h-w)<_TOL and style==style2:
                                matches.append(dict(radius=(a-b)/2,y0=(l+v)/2,y1=(h+w)/2,kind=style,
                                                    key=key,refs=[ref,ref2]))
                return matches
            def annular(x,outer,inner):
                return [(a,b) for a in x for b in x if a["kind"]=="solid" and b["kind"]=="hidden" and
                        a["key"]==b["key"] and abs(a["y0"]-b["y0"])<_TOL and abs(a["y1"]-b["y1"])<_TOL and
                        abs(a["y0"]+a["y1"])<_TOL and a["radius"]>b["radius"]+_TOL and
                        (outer is None or abs(a["radius"]-outer)<_TOL) and (inner is None or abs(b["radius"]-inner)<_TOL)]
            datum=annular(diameters(0),bb["outer"],bb["inner"]); bands=diameters(span)
            sleeve=annular(bands,None,None)
            if len(datum)!=1 or len(sleeve)!=1 or datum[0][0]["key"]==sleeve[0][0]["key"]:continue
            bb_band=datum[0][0]
            outer,inner=sleeve[0]; half=outer["y1"]
            def same(a,b):return abs(a-b)<_TOL
            def crosscheck_width(width,s_from,s_to):
                for dim in dims:
                    pts=dim.get("extension_points_xy",[])
                    if len(pts)!=2:continue
                    (x,y),(xx,yy)=map(local,pts)
                    if (abs(x-xx)<_TOL and s_from-_TOL<=x<=s_to+_TOL and abs(y+yy)<_TOL
                            and same(abs(y-yy),width)):
                        return dim["handle"]
                return None
            datum_ref=crosscheck_width(bb_band["y1"]*2,-bb["outer"],bb["outer"])
            span_ref=crosscheck_width(2*half,span-outer["radius"],span+outer["radius"])
            if not (datum_ref and span_ref):continue
            pieces=[]; plates=[]
            for sign in (-1,1):
                one=[dict(v,lo=min(sign*v["y0"],sign*v["y1"]),hi=max(sign*v["y0"],sign*v["y1"])) for v in bands
                     if min(sign*v["y0"],sign*v["y1"])>-_TOL]
                def choose(keyfield,rc,kind,**kwargs):
                    return [b for b in one if (keyfield is None or keyfield==b["key"]) and
                            abs(b["radius"]-rc)<_TOL and b["kind"]==kind and all(same(b[k],v) for k,v in kwargs.items())]
                sh=choose(None,inner["radius"],"solid",hi=half)
                if len(sh)!=1:break
                sh=sh[0]
                fl=choose(sh["key"],outer["radius"],"solid",lo=half)
                if len(fl)!=1:break
                fl=fl[0]
                bh=choose(sh["key"],target["inner"],"hidden",lo=sh["lo"],hi=fl["hi"])
                ph=choose(bb_band["key"],target["inner"],"hidden",lo=fl["hi"])
                if len(bh)!=1 or len(ph)!=1:break
                ph=ph[0]
                cb=choose(bb_band["key"],target["outer"],"hidden",lo=ph["hi"])
                if len(cb)!=1:break
                cb=cb[0]
                pieces.append(dict(sign=sign,shaft_start=sh["lo"],flange_start=half,end=fl["hi"],
                                    shaft_radius=sh["radius"],flange_radius=fl["radius"],bore_radius=bh[0]["radius"],
                                    refs=sh["refs"]+fl["refs"]+bh[0]["refs"]))
                plates.append(dict(sign=sign,start=ph["lo"],shoulder=ph["hi"],end=cb["hi"],
                                   bore_radius=ph["radius"],recess_radius=cb["radius"],refs=ph["refs"]+cb["refs"]))
            if len(pieces)!=2 or not same(plates[0]["end"],plates[1]["end"]) or not same(plates[0]["start"],plates[1]["start"]):continue
            flange_ref=crosscheck_width(2*pieces[0]["end"],span-outer["radius"],span+outer["radius"])
            if not flange_ref:continue
            return dict(sleeve_width=half*2,sleeve_od=outer["radius"]*2,sleeve_id=inner["radius"]*2,
                        bb_width_mm=bb_band["y1"]*2,bushes=pieces,plates=plates,
                        refs=[connector["handle"],datum_ref,span_ref,flange_ref,*outer["refs"],*inner["refs"]])
    return None


def _registered(path,side,unit_info):
    scale=side.get("drawing_unit_to_mm") or (unit_info or {}).get("mm_per_unit")
    if not scale:return []
    _,rows=drawing_snapshot(path)
    groups=_enclosures(rows)
    dims=[r for r in rows if r["type"]=="DIMENSION" and r.get("dimension_type")=="aligned"]
    aux={k:g for k,g in groups.items() if len({r["insert_path"][-1]["handle"] for r in g})>=4}
    out=[]
    for key,side_rows in groups.items():
        for pair,outline,s_axis in _side(side_rows,scale):
            for bb,bearing in (pair,list(reversed(pair))):
                bb_datum=side.get("origin_drawing_xy")
                if bb_datum and math.dist(bb_datum,bb["center"])*scale>_TOL:continue
                span=math.dist(bb["center"],bearing["center"])*scale
                def xz(point):
                    return [(point[0]-bb["center"][0])*scale*side.get("x_sign",1),(point[1]-bb["center"][1])*scale]
                for auxkey,g in aux.items():
                    transverse=_transverse(g,bb,bearing,scale,span,dims)
                    if transverse:
                        out.append(dict(**transverse,bb_xz=xz(bb["center"]),target_xz=xz(bearing["center"]),
                                        center_distance_mm=span,bb_clearance_mm=bb["outer"]*2,
                                        outline=[{k:(xz(v) if k!="ref" else v) for k,v in e.items()} for e in outline],
                                        side_insert=key[0],transverse_insert=auxkey[0],
                                        side_refs=bb["refs"]+bearing["refs"]+[s_axis],
                                        assumptions=["源图标出分层套管、衬套和耳板。未标注的枢轴销、倒角、压配公差与材料未推定。"]))
    return out


def pivot_carrier_candidates(dxf,side=None,unit_info=None):
    return [dict(kind="paired_bore_pivot_carrier",center_distance_mm=round(x["center_distance_mm"],3),
                 sleeve_dimensions_mm=[round(x[k],3) for k in ("sleeve_od","sleeve_id","sleeve_width")],
                 plate_thickness_mm=round(x["plates"][0]["end"]-x["plates"][0]["start"],3),
                 handles=[x["side_insert"],x["transverse_insert"]],
                 proposal=dict(name="偏心枢轴连接总成",side_insert=x["side_insert"],transverse_insert=x["transverse_insert"],
                               reason="侧视双孔与五通共享圆心，展开图以两轴间距、五通径宽及三组宽度配准各段。"),
                 assumptions=x["assumptions"]) for x in _registered(dxf,side or {},unit_info)]


def resolve_pivot_carriers(dxf,side,proposals):
    candidates=_registered(dxf,side,None)
    results=[];used=set()
    for p in proposals:
        matches=[x for x in candidates if x["side_insert"]==p["side_insert"].upper() and
                 x["transverse_insert"]==p["transverse_insert"].upper()]
        if len(matches)!=1 or matches[0]["side_insert"] in used:
            raise ValueError("枢轴连接件必须由与已选五通同心的双孔侧视轮廓、同轴距横向装配、对称衬套/耳板尺寸共同定位。")
        x=matches[0];used.add(x["side_insert"])
        results.append(dict(x,name=p["name"],reason=p["reason"]))
    return results
