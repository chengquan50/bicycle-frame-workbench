"""Compare the orientation of a named pair of section extents with a placed side-view tube."""
import math
from collections import defaultdict

from frame_agent_evidence import _axis_length, _edge_round, _edge_scope, _edge_style, _marked_axis, drawing_snapshot
from frame_choice_tools import _station_intersections, _within


def _dot(a,b):
    return a[0]*b[0]+a[1]*b[1]


def _delta(a,b):
    return a[0]-b[0],a[1]-b[1]


def _key(row):
    return row["handle"],row.get("occurrence",0)


def _tag(key):
    handle,occ=key
    return f"{handle}@{occ}" if occ else handle


def _station(axis,fraction):
    if "cos_axis_xy" in axis:
        angle=axis["start_parameter_rad"]+fraction*axis["sweep_rad"]
        c,s=math.cos(angle),math.sin(angle)
        u,v=axis["cos_axis_xy"],axis["sin_axis_xy"]
        point=[p+a*c+b*s for p,a,b in zip(axis["center_xy"],u,v)]
        direction=[b*c-a*s for a,b in zip(u,v)]
    else:
        direction=_delta(axis["end_xy"],axis["start_xy"])
        point=[p+fraction*d for p,d in zip(axis["start_xy"],direction)]
    length=math.hypot(*direction)
    return point,tuple(v/length for v in direction)


def _wall_direction(wall,point):
    if "cos_axis_xy" not in wall:
        return _delta(wall["end_xy"],wall["start_xy"])
    u,v=wall["cos_axis_xy"],wall["sin_axis_xy"]
    x,y=_delta(point,wall["center_xy"])
    c=x*v[1]-y*v[0];s=u[0]*y-u[1]*x
    return tuple(b*c-a*s for a,b in zip(u,v))


def _measure_axis(axis,walls,scale,large,tol,bounds):
    box=axis["bounds_xy"]
    radius=.85*large/scale
    window=[box[0]-radius,box[1]-radius,box[2]+radius,box[3]+radius]
    curved="cos_axis_xy" in axis
    if curved and _edge_round(axis,tol/scale) is None:
        return []
    nearby=[wall for wall in walls if _within(wall,window)]
    witnesses=defaultdict(list)
    for fraction in (.15,.3,.5,.7,.85):
        point,tangent=_station(axis,fraction)
        normal=(-tangent[1],tangent[0])
        def uv(pos):
            rel=_delta(pos,point)
            return _dot(rel,tangent),_dot(rel,normal)
        sides=[[],[]]
        for wall in nearby:
            for offset in _station_intersections(wall,0.,uv,tangent,normal):
                if not .01/scale<abs(offset)<radius:
                    continue
                hit=[p+offset*n for p,n in zip(point,normal)]
                if bounds and not (bounds[0]<=hit[0]<=bounds[2] and bounds[1]<=hit[1]<=bounds[3]):
                    continue
                direction=_wall_direction(wall,hit)
                alignment=abs(_dot(tangent,direction))/max(1.e-12,math.hypot(*direction))
                if alignment<math.cos(math.radians(14)):
                    continue
                # Less parallel walls can establish ambiguity/taper, never a contradiction.
                if curved:
                    concentric=("cos_axis_xy" in wall and _edge_round(wall,tol/scale) is not None and
                                math.dist(wall["center_xy"],axis["center_xy"])*scale<=tol)
                    strong=concentric
                else:
                    strong="cos_axis_xy" not in wall and alignment>=math.cos(math.radians(1))
                sides[int(offset>0)].append((_key(wall),abs(offset)*scale,strong))
        for left,lo,ls in sides[0]:
            for right,hi,rs in sides[1]:
                if left!=right and abs(lo-hi)<=tol:
                    witnesses[left,right].append((fraction,(lo+hi),ls and rs))
    length=_axis_length(axis)*scale
    groups=[]
    for edges,items in witnesses.items():
        span=(items[-1][0]-items[0][0])*length
        if len({row[0] for row in items})<3 or span<max(.28*length,.35*large):
            continue
        groups.append({"axis":_tag(_key(axis)),"walls":[_tag(k) for k in edges],
                       "stations":[{"s_mm":round(t*length,3),"gap_mm":round(gap,3)} for t,gap,_ in items],
                       "constant_offset_curves":all(strong for _,_,strong in items)})
    return groups


class SectionAxisCheck:
    def __init__(self,path,src):
        self.path,self.src=path,src
        self.walls=None

    def check(self,member,width,height):
        profile=member["profile"]
        w=profile.get("width_ref",{});h=profile.get("height_ref",{})
        both_printed=({w.get("measure"),h.get("measure")}=={"extent1","extent2"} and
                      (w.get("handle"),w.get("occurrence",0))==(h.get("handle"),h.get("occurrence",0)))
        if not (both_printed or "oval_side_height" in profile) or math.isclose(width,height,abs_tol=.05):
            return None
        if self.walls is None:
            scan,rows=drawing_snapshot(self.path)
            self.walls=defaultdict(list)
            if scan.get("complete_scan"):
                for row in rows:
                    if row["type"] in ("LINE","ARC","LWPOLYLINE","POLYLINE","ELLIPSE") and "start_xy" in row and _edge_style(row)=="edge":
                        self.walls[_edge_scope(row)].append(row)
        tol=max(.3,.025*min(width,height))
        groups=[]
        for segment in member["segments"]:
            if segment["kind"]!="centerline":
                continue
            axis=self.src.row(segment["handles"][0])
            if _marked_axis(axis):
                groups.extend(_measure_axis(axis,self.walls[_edge_scope(axis)],self.src.scale,
                                            max(width,height),tol,self.src.bounds))
        status="review"
        if groups:
            gaps=[s["gap_mm"] for g in groups for s in g["stations"]]
            consistent=(max(gaps)-min(gaps)<=2*tol and all(g["constant_offset_curves"] for g in groups))
            if consistent and abs(width-height)>3*tol:
                if all(abs(n-height)<=tol for n in gaps):
                    status="supported"
                elif all(abs(n-width)<=tol for n in gaps):
                    g=groups[0]
                    measured="、".join(f"{s['s_mm']:g}→{s['gap_mm']:g}" for s in g["stations"])
                    raise ValueError(f"{member['name']} 的成形两轴侧视方向与原图轮廓相反。原生轴 {g['axis']}，"
                                     f"两侧实线 {' + '.join(g['walls'])}，其内部站距→壁距（mm）为 {measured}。"
                                     f"实测吻合当前横宽 {width:g} mm，而提交的侧视高度是 {height:g} mm。"
                                     "请用侧视壁距确定 h，另一轴填 w，再提交。")
        return {"status":status,"stations_from_native_start_mm":True,"wall_pairs":groups[:3]}
