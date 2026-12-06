"""Register a dimensioned two-eye component and its separately drawn mounting plates."""
import math
import re

from frame_agent_evidence import drawing_snapshot
from frame_detail_profiles import _arranged_cycles, _cycles, _scope, _visible
from frame_infer_sections import _area, _inside
import numpy as np


_SIZE = r"([0-9]+(?:\.[0-9]+)?)"
_WIDTHS = re.compile(_SIZE+r"W\s*[*×x]\s*<>L\s*[*×x]\s*"+_SIZE+"W", re.I)


def _project(row, side):
    """Transform directed circular geometry as well as endpoints, including reflected views."""
    r = dict(row)
    scale = side.get("drawing_unit_to_mm", 1.)
    factors = [side["x_sign"]*scale, side.get("z_sign", 1)*scale]
    origin = side["origin_drawing_xy"]
    for key in ("start_xy","end_xy","center_xy","cos_axis_xy","sin_axis_xy"):
        if key in r:
            anchor = (0.,0.) if "axis" in key else origin
            r[key] = [(v-o)*s for v,o,s in zip(r[key],anchor,factors)]
    return r


def _circle(r):
    if r["type"]!="CIRCLE" or not _visible(r):
        return None
    a,b=r["cos_axis_xy"],r["sin_axis_xy"]
    rad=math.hypot(*a)
    if (rad<=0 or abs(rad-math.hypot(*b))>.002 or abs(sum(u*v for u,v in zip(a,b)))>.002*rad):
        return None
    return rad


def _axis_groups(rows, ends, tol):
    """Both holes *and* their common finite axis must occur in one placed part."""
    groups={}
    for row in rows:
        scope=_scope(row)
        if not scope:
            continue
        proof=groups.setdefault(scope,[[],[],[]])
        if _circle(row):
            for i,p in enumerate(ends):
                if math.dist(row["center_xy"],p)<=tol:
                    proof[i].append(row)
        if row["type"]=="LINE":
            a,b=row["start_xy"],row["end_xy"]
            if min(max(math.dist(a,p),math.dist(b,q)) for p,q in (ends,ends[::-1]))<=tol:
                proof[2].append(row)
    return [(scope,proof) for scope,proof in groups.items() if all(proof)]


def _mount(rows, hole, assembly_scope, length):
    """The independent bore must lie inside an outline rounded about that bore."""
    scope=_scope(hole)
    if scope==assembly_scope or (len(scope)>=len(assembly_scope) and scope[:len(assembly_scope)]==assembly_scope):
        return None
    c=hole["center_xy"]
    rad=_circle(hole)
    local=[r for r in rows if _scope(r)==scope and _visible(r)
           and max(math.dist(r[k],c) for k in ("start_xy","end_xy"))<length]
    rims={r["handle"] for r in local if r["type"]=="ARC" and math.dist(r["center_xy"],c)<.04
          and 1.15*rad<math.hypot(*r["cos_axis_xy"])<8*rad and abs(r["sweep_rad"])>.5}
    if not rims:
        return None
    def surrounds(item):
        _,(poly,_,handles)=item
        return bool(rims.intersection(handles)) and _inside(c,poly)
    loops,circles=_cycles(local)
    choices=[entry for entry in loops if surrounds(entry)]
    if not choices:
        choices=[entry for entry in _arranged_cycles([r for r in local if r is not hole]) if surrounds(entry)]
    if not choices:
        return None
    # An insert can draw a flange seam across the same ear. Use the outer envelope
    # only if all alternatives use the same rim and have no points outside it.
    from frame_infer_sections import _dist_segment
    outer=max(choices,key=lambda x:_area(x[1][0]))[1]
    poly,outer_edges,outer_handles=outer
    boundary=list(zip(poly,poly[1:]+poly[:1]))
    if any(not _inside(p,poly) and min(_dist_segment(p,a,b) for a,b in boundary)>.05
           for _,other in choices for p in other[0]):
        return None
    inner=[w for _,w in [*loops,*circles] if not set(w[2]).intersection(outer_handles)
           and all(_inside(p,poly) for p in w[0])]
    if sum(hole["handle"] in wire[2] for wire in inner)!=1:
        return None
    # Nested outlines in a plate detail may denote a threaded bore or a boss.
    # Preserve them as unresolved instead of constructing nested false openings.
    if any(a is not b and all(_inside(p,b[0]) for p in a[0]) for a in inner for b in inner):
        return None
    # DXF export quantizes adjacent arc and line endpoints independently. Share
    # each incident vertex only within the same 2 micron topology tolerance.
    def joined(edges):
        result=[dict(edge) for edge in edges]
        for a,b in zip(result,result[1:]+result[:1]):
            if math.dist(a["end"],b["start"])>.002:
                return None
            a["end"]=b["start"]=[(u+v)/2 for u,v in zip(a["end"],b["start"])]
        return result
    boundary=joined(outer_edges)
    holes=[joined(w[1]) for w in inner]
    if boundary is None or any(w is None for w in holes):
        return None
    return {"outer":boundary,"holes":holes,"bore_mm":round(2*rad,5),
            "center_xz":c,"window_count":len(inner)-1,
            "handles":list(dict.fromkeys([*(h[0] for h in scope),*outer_handles,*(h for w in inner for h in w[2])]))}


def _backing_foot(rows,hole,item,side):
    """Recognize a finite flange bounded by both cap lines and three original rails.

    Only the two-dimensional stock envelope and the host tangent are measured.
    The choice to bridge it across the eye width remains an explicit approximation.
    """
    scope=_scope(hole)
    if not scope:
        return None
    lines=[r for r in rows if _scope(r)==scope and r["type"]=="LINE"]
    dashed=lambda r:any(s in r.get("effective_linetype","").upper() for s in ("DASH","HIDDEN","虚线","虛線"))
    choices=[]
    for i,m in enumerate(side.get("members",[]),1):
        if m.get("role") not in ("main","brace") or len(m.get("path",[]))!=2:
            continue
        w,h=m.get("width_mm"),m.get("height_mm")
        if not w or not h or abs(w-h)>.05:
            continue
        axis=np.asarray(m["path"][1],dtype=float)-m["path"][0]
        length=np.linalg.norm(axis)
        if length<.1:
            continue
        axis/=length
        a=np.array(m["path"][0])
        normal=np.array([-axis[1],axis[0]])
        if (np.array(item["center_xz"])-a)@normal<0:
            normal=-normal
        def coords(p):
            v=np.array(p)-a
            return float(v@axis),float(v@normal)
        rails=[]
        for r in lines:
            (x,u),(y,v)=[coords(r[k]) for k in ("start_xy","end_xy")]
            if abs(u-v)<.06 and abs(x-y)>2*item["bore_mm"]:
                rails.append((min(x,y),max(x,y),(u+v)/2,r))
        for lo,hi,u,visible in rails:
            if (not _visible(visible) or visible["handle"] not in item["handles"]
                    or lo<-.05 or hi>length+.05):
                continue
            hidden=sorted(((n,r) for x,y,n,r in rails if dashed(r) and max(abs(lo-x),abs(hi-y))<.06),
                          key=lambda pair:pair[0])
            if len(hidden)!=2:
                continue
            (mid,one),(outer,two)=hidden
            if not (.1<mid-u and abs(mid-w/2)<.06 and abs(outer-mid-(mid-u))<.06):
                continue
            caps=[]
            for station in (lo,hi):
                matches=[]
                for r in lines:
                    (x,v),(y,z)=[coords(r[k]) for k in ("start_xy","end_xy")]
                    if (_visible(r) and max(abs(station-x),abs(station-y),abs(min(v,z)-u),abs(max(v,z)-outer))<.06):
                        matches.append(r)
                if len(matches)==1:
                    caps.append(matches[0])
            if len(caps)==2:
                base=(a+lo*axis).tolist()
                corners=[(a+s*axis+n*normal).tolist() for s,n in ((lo,u),(hi,u),(hi,outer),(lo,outer))]
                choices.append(dict(host=f"{i:02d} "+m["name"],host_index=i,host_radius_mm=w/2,axis=axis.tolist(),base=base,
                    length_mm=hi-lo,radial_levels_mm=[u,mid,outer],corners_xz=corners,
                    handles=[r["handle"] for r in (visible,one,two,*caps)]))
    return choices[0] if len(choices)==1 else None


def infer_eye_mounts(path,side):
    scan,original=drawing_snapshot(path)
    if not scan["complete_scan"]:
        return []
    bounds=side.get("evidence",{}).get("view_bounds")
    dims=[]
    for r in original:
        if r["type"]!="DIMENSION" or r.get("dimension_type") not in ("aligned","linear"):
            continue
        match=_WIDTHS.fullmatch(r.get("label_override","").strip())
        ends=r.get("extension_points_xy",[])
        if match and len(ends)==2 and (not bounds or all(bounds[0]<=x<=bounds[2] and bounds[1]<=y<=bounds[3] for x,y in ends)):
            dims.append((r,ends,[float(v)*side.get("drawing_unit_to_mm",1.) for v in match.groups()]))
    if not dims:
        return []
    rows=[_project(r,side) for r in original if "start_xy" in r and r["type"] in ("CIRCLE","LINE","ARC","LWPOLYLINE","POLYLINE")]
    candidates=[]
    for dim,raw,widths in dims:
        ends=[_project({"start_xy":p},side)["start_xy"] for p in raw]
        length=math.dist(*ends)
        if length<=0 or min(widths)<=0 or max(widths)>=length:
            continue
        # A repeated component outside the chosen structural view must not be accepted.
        if not bounds:
            pts=list(side.get("landmarks",{}).values())
            if len(pts)<4 or not all(min(v[i] for v in pts)<=p[i]<=max(v[i] for v in pts)
                                     for p in ends for i in range(2)):
                continue
        tol=min(.25,.015*min(widths))
        groups=_axis_groups(rows,ends,tol)
        if len(groups)!=1:
            continue
        assembly,proof=groups[0]
        for i,(p,width) in enumerate(zip(ends,widths)):
            fits=[(hole,item) for hole in rows if _circle(hole) and math.dist(hole["center_xy"],p)<=tol
                  and (item:=_mount(rows,hole,assembly,length))]
            if len(fits)!=1:
                continue
            hole,item=fits[0]
            refs=[dim["handle"],assembly[-1][0],proof[2][0]["handle"],*[r["handle"] for r in proof[i]],*item["handles"]]
            item.update(kind="eye_mount_plate",name="双眼件安装耳板",handles=list(dict.fromkeys(refs)),
                        length_mm=round(length,5),span_mm=round(width,5),thickness_mm=3.,
                        method=f"独立安装孔和同心外弧定位耳板，外轮廓含 {len(item['outer'])} 条边、"
                               f"{item['window_count']} 个减重窗。装配尺寸给出该端宽 {width:g} mm。",
                        assumptions=["暂按眼宽两侧贴装一对对称耳板，中心面为 Y=0。",
                                     "侧视没有给出耳片的横向板厚；草模暂取 3 mm，可在参数表逐处改动。",
                                     "安装孔按图纸几何保留开口；螺栓、垫片和焊缝尚无独立图证。"])
            foot=_backing_foot(rows,hole,item,side)
            if foot:
                item["backing_foot"]=foot
                item["handles"]=list(dict.fromkeys(item["handles"]+foot["handles"]))
                item["method"]+=" 底脚两端实边、三道平行边及管面切线限定侧影。"
                item["assumptions"].append("按图示底脚侧影、管外圆和眼宽暂构造连续跨接支脚；横向材料分布、焊缝未标注，"
                                           "支脚跨宽可在参数表编辑。这一横向构造为推定。")
            candidates.append(item)
    # Repeated dimension annotations for the very same mount are common. Conflicting
    # widths or profiles at one center cannot be disambiguated by source order.
    result=[]
    for c in dict.fromkeys(tuple(v["center_xz"]) for v in candidates):
        items=[v for v in candidates if tuple(v["center_xz"])==c]
        if all((v["outer"],v["holes"],v["span_mm"])==(items[0]["outer"],items[0]["holes"],items[0]["span_mm"]) for v in items):
            result.append(items[0])
    return result
