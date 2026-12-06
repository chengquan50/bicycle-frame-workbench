"""Join a placed two-channel end detail to its single projected side silhouette."""
from collections import defaultdict
import math
import re
import numpy as np

from frame_agent_evidence import drawing_snapshot
from frame_detail_profiles import _arranged_cycles,_scope,_visible
from frame_eye_mounts import _project
from frame_infer_fittings import _support,_perp,_values
from frame_infer_sections import _area
from frame_stepped_guides import Endpoints, side_symbols, references, in_elevation, assembly_scope


def _sections(rows):
    groups=defaultdict(list)
    for r in rows:
        scope=_scope(r)
        if scope and _visible(r) and r["type"] in ("LINE","ARC","LWPOLYLINE","POLYLINE"):
            groups[scope].append(r)
    for scope,local in groups.items():
        if not 8<=len(local)<=64:
            continue
        by_center=defaultdict(list)
        for r in local:
            if "center_xy" in r:
                by_center[tuple(round(x,2) for x in r["center_xy"])].append(r)
        channels=[]
        for c,arcs in by_center.items():
            long=sorted((a for a in arcs if math.pi<a["sweep_rad"]<math.tau-.02),key=lambda a:math.hypot(*a["cos_axis_xy"]))
            if len(long)!=2:
                continue
            small,large=long
            rs,rl=(math.hypot(*a["cos_axis_xy"]) for a in long)
            if not 0<rs<rl or any(abs(math.hypot(*a["sin_axis_xy"])-rad)>.005 for a,rad in zip(long,(rs,rl))):
                continue
            channels.append((c,small,large,rs,rl))
        if len(channels)!=2:
            continue
        channels.sort(key=lambda item:item[0])
        a,b=channels
        if abs(a[3]-b[3])>.05 or abs(a[4]-b[4])>.05 or math.dist(a[0],b[0])<=a[4]+b[4]:
            continue
        cycles=_arranged_cycles(local)
        def curve(has,omit):
            hits=[wire for _,wire in cycles if has.issubset(wire[2]) and not omit.intersection(wire[2]) and _area(wire[0])>0]
            return hits[0] if len(hits)==1 else None
        narrow={c[1]["handle"] for c in channels}
        wide={c[2]["handle"] for c in channels}
        small_wire,large_wire=curve(narrow,wide),curve(wide,narrow)
        if not small_wire or not large_wire or _area(small_wire[0])<=_area(large_wire[0]):
            continue
        yield channels,small_wire,large_wire,scope


def infer_paired_guides(path,side,objects,labels):
    _,source=drawing_snapshot(path)
    rows=[_project(r,side) for r in source if "start_xy" in r]
    sections=list(_sections(rows))
    if not sections:
        return []
    lines=[o for o in objects if o["kind"]==b"LINE"]
    index=Endpoints([o for o in objects if o["kind"] in (b"LINE",b"ARC")])
    hosts=[o for o in objects if o["kind"] in (b"ELLIPSE",b"CIRCLE") and abs(o["sweep"]-math.tau)<.005]
    roots={r["placement"][0] for r in objects if len(r.get("placement",()))>1}
    fitting=[]
    for elev in side_symbols(lines,index):
        center,da=elev["center"],elev["axis"]
        axis=da if da[0]>=0 else -da
        support=_support(center,axis,side)
        if not support or not in_elevation(center,side):
            continue
        _,m,foot,offset=support
        tag={"top":"T/T","down":"D/T"}.get(m.get("section"))
        if m["role"] not in ("main","brace") or not tag:
            continue
        proposals=[]
        for host in hosts:
            span=2*np.hypot(host["u"],host["v"])
            wh=np.array([m["width_mm"],m["height_mm"]])
            if max(abs(span-wh))>max(.45,.015*max(wh)):
                continue
            base=host["center"]
            nearby=[(t.strip().upper(),h) for t,p,h in labels
                    if abs(p[0]-base[0])<max(43.,1.6*span[0]) and abs(p[1]-base[1])<2*max(span)]
            tags=[h for t,h in nearby if t==tag]
            legend=[(t,h) for t,h in nearby if re.fullmatch(r"[LR]\s+[LR]",t) and t[0]!=t[-1]]
            frames=[o for o in objects if o["kind"]==b"TEXT_FRAME" and len(legend)==1
                    and o["handle"]==legend[0][1] and abs(o["baseline"][0])>.98]
            if len(tags)!=1 or len(frames)!=1:
                continue
            right=-1 if side.get("lateral_axis")=="positive_y_rider_left" else 1
            lateral=right*math.copysign(1,frames[0]["baseline"][0])*(1 if legend[0][0][0]=="L" else -1)
            for channels,tip_wire,back_wire,scope in sections:
                scoped=assembly_scope(elev["rows"]+[host,*frames],roots)
                if len(scoped|({scope[0]} if scope[0] in roots else set()))>1:
                    continue
                mids=np.array([c[1]["center_xy"] for c in channels])
                if max(abs(mids[0,1]-mids[1,1]),abs(mids.mean(axis=0)[0]-base[0]))>.25:
                    continue
                cross=mids.mean(axis=0)-base
                if cross[1]*offset<=0 or abs(cross[1]-offset)>1.:
                    continue
                if abs(abs(cross[1])-span[1]/2-elev["od"]/2)>1.:
                    continue
                # Match the independent end's *two equal inner bores* to the narrow
                # parallel generators at the actual nose of this side occurrence.
                rad=channels[0][3]
                rear=center-da*elev["length"]/2
                normal=_perp(da); bores=[]
                for sign in (-1,1):
                    start=rear+da*elev["step"]+normal*sign*rad
                    end=rear+da*elev["length"]+normal*sign*rad
                    hits=[r for r,p in index.at(start,b"LINE") if np.linalg.norm(end-p)<.08]
                    if len(hits)==1:
                        bores.extend(hits)
                if len(bores)!=2 or abs(channels[0][4]-elev["tip_radius"])>.3:
                    continue
                def offsets(wire):
                    return [{k:_values((np.array(v)-base)*[lateral,1]) for k,v in e.items()} for e in wire[1]]
                def levels(wire):
                    return [(min(p[i] for p in wire[0]),max(p[i] for p in wire[0])) for i in range(2)]
                lo,hi=levels(tip_wire)[1]
                if abs(hi-lo-elev["od"])>1. or min(abs(hi-base[1]),abs(lo-base[1]))>span[1]/2+.5:
                    continue
                hs=references(elev["rows"]+bores)+[tags[0],legend[0][1],host["handle"],scope[-1][0],*back_wire[2],*tip_wire[2]]
                proposals.append(dict(kind="dual_cable_guide",name="双通道开槽走线座",member_role=m["role"],
                    member_section=m["section"],center_xz=_values(center),side_center_xz=_values(center),
                    axis_xz=_values(axis),axis_foot_xz=_values(foot),axial_sign=1 if da@axis>0 else -1,
                    length_mm=round(elev["length"],5),wide_depth_mm=round(elev["step"],5),
                    od_mm=round(elev["od"],4),tip_radius_mm=round(elev["tip_radius"],5),
                    outer_arc_mid=_values(elev["outer_mid"]),hole_mm=round(2*rad,5),wide_bore_mm=round(2*channels[0][4],5),
                    channel_centers=[_values((p-base)*[lateral,1]) for p in mids],
                    normal_center_mm=float(cross[1]),back_wire=offsets(back_wire),tip_wire=offsets(tip_wire),
                    handles=list(dict.fromkeys(hs)),method="侧视台阶和收口与带左右标记的宿主截面配准；端视有两个独立开槽的同径孔和连接材料。",
                    assumptions=["按原图两端截面和侧视圆弧收口成形，圆弧在横向的过渡暂按等截投影。"]))
        if len(proposals)==1:
            fitting.append(proposals[0])
    return fitting
