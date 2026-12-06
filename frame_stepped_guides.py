"""Register a slotted, stepped surface of revolution from its two orthographic views.

Lengths come from line endpoints, arcs and host contours. No block definition,
part number, drawing name or required number of occurrences enters the match.
"""
from collections import defaultdict
import math
import re

import numpy as np

from frame_infer_fittings import _clock_callouts, _perp, _size, _support, _values


def arc_point(arc, fraction):
    angle = arc["start"] + fraction * arc["sweep"]
    return arc["center"] + math.cos(angle) * arc["u"] + math.sin(angle) * arc["v"]


def references(rows):
    return list(dict.fromkeys(h for row in rows for h in (*row["parents"], row["handle"]) if h))


class Endpoints:
    """Local endpoint lookups also work on exploded geometry and block arrays."""
    tolerance = .06

    def __init__(self, rows):
        self.cells = defaultdict(list)
        for row in rows:
            for name in ("a", "b"):
                if name in row:
                    self.cells[self.cell(row[name])].append((row, name))

    def cell(self, point):
        return tuple(np.floor(point / self.tolerance).astype(int))

    def at(self, point, kind=None):
        i, j = self.cell(point)
        for di in (-1, 0, 1):
            for dj in (-1, 0, 1):
                for row, end in self.cells.get((i + di, j + dj), ()):
                    if (kind is None or row["kind"] == kind) and _size(row[end] - point) < self.tolerance:
                        yield row, row["b" if end == "a" else "a"]


def side_symbols(lines, index):
    """Trace both OD generators from the large face to the same smaller end.

    In local axial/radial coordinates, require the shoulder and both pairs of
    straight bore edges. A lone multi-line tube or a fillet cannot satisfy this.
    """
    for rear in lines:
        diameter = _size(rear["b"] - rear["a"])
        if diameter <= .5:
            continue
        center = (rear["a"] + rear["b"]) / 2
        normal = (rear["b"] - rear["a"]) / diameter
        for edge, shoulder in index.at(rear["a"], b"LINE"):
            length_to_step = _size(shoulder - rear["a"])
            if length_to_step <= .15:
                continue
            axis = (shoulder - rear["a"]) / length_to_step
            if abs(axis @ normal) > .005:
                continue
            opposite = shoulder + diameter * normal
            upper = [(r, p) for r, p in index.at(rear["b"], b"LINE") if _size(p - opposite) < .07]
            if len(upper) != 1:
                continue
            for lower_arc, tip in index.at(shoulder, b"ARC"):
                tip_t = float((tip - center) @ axis)
                tip_r = float((center - tip) @ normal)
                if not tip_t > length_to_step + .12 or not .15 < tip_r < diameter / 2 - .08:
                    continue
                high_tip = center + axis * tip_t + normal * tip_r
                arcs = [(r, p) for r,p in index.at(opposite,b"ARC") if _size(p - high_tip) < .08]
                caps = [(r, p) for r,p in index.at(tip,b"LINE") if _size(p - high_tip) < .08]
                if len(arcs) != 1 or len(caps) != 1:
                    continue
                # Only interpolate the measured curve if its opposite is its mirror.
                bottom_mid = arc_point(lower_arc,.5) - center
                top_mid = arc_point(arcs[0][0],.5) - center
                if max(abs((top_mid-bottom_mid)@axis), abs((top_mid+bottom_mid)@normal)) > .08:
                    continue
                if not length_to_step < top_mid @ axis < tip_t or not tip_r < top_mid @ normal < diameter/2+.02:
                    continue
                positives, negatives = [], []
                # The two rear bore edges terminate at opposite ends of the shoulder line.
                for pt, sign in ((center + normal*tip_r,1), (center-normal*tip_r,-1)):
                    expected = pt + axis * length_to_step
                    hits = [r for r,p in index.at(pt,b"LINE") if _size(p-expected)<.08]
                    (positives if sign==1 else negatives).extend(hits)
                join = [r for r,p in index.at(center + axis*length_to_step - normal*tip_r,b"LINE")
                        if _size(p-(center + axis*length_to_step+normal*tip_r))<.08]
                if len(positives)!=1 or len(negatives)!=1 or len(join)!=1:
                    continue
                yield {"center":center+axis*(tip_t/2), "axis":axis, "length":tip_t, "od":diameter,
                       "tip_radius":tip_r, "step":length_to_step, "outer_mid":[float(top_mid@axis),float(top_mid@normal)],
                       "rows":[rear,edge,upper[0][0],lower_arc,arcs[0][0],caps[0][0],*join,*positives,*negatives]}


def end_symbols(arcs, index):
    """Three coaxial open arcs with two explicit, parallel sides of one slot."""
    buckets=defaultdict(list)
    for arc in arcs:
        if abs(_size(arc["u"])-_size(arc["v"]))>.035 or not math.pi < abs(arc["sweep"]) < math.tau-.04:
            continue
        buckets[tuple(np.round(arc["center"],2))].append(arc)
    for group in buckets.values():
        if len(group)!=3:
            continue
        inner,step,outer=sorted(group,key=lambda a:_size(a["u"]))
        center=outer["center"]
        small,medium,large=[_size(s["u"]) for s in (inner,step,outer)]
        if not small+.1 < medium < large-.1:
            continue
        flanks=[]
        for pt in (outer["a"],outer["b"]):
            hits=[(r,p) for r,p in index.at(pt,b"LINE")
                  if min(_size(p-inner["a"]),_size(p-inner["b"]))<.07]
            if len(hits)!=1: break
            flanks.append(hits[0])
        if len(flanks)!=2:
            continue
        axes=[outer[k]-p for k,(_,p) in zip(("a","b"),flanks)]
        if min(_size(v) for v in axes)<.15: continue
        outward=axes[0]/_size(axes[0]); transverse=_perp(outward)
        if axes[1]@outward<=0 or abs(axes[1]@transverse)>.06:
            continue
        width=float(abs((outer["a"]-outer["b"])@transverse))
        if not .1<width<2*small or any(abs(abs((s["a"]-s["b"])@transverse)-width)>.1 for s in (inner,step)):
            continue
        # Every opening must lie between the same two flank lines on the
        # same side. A reverse-facing counterbore cannot be one axial slot.
        midpoints=[(s["a"]+s["b"])/2-center for s in (inner,step,outer)]
        if any(mid@outward<=0 or abs(mid@transverse)>.06 for mid in midpoints):continue
        yield {"center":center,"radii":[small,medium,large],"outward":outward,
               "width":width,"rows":[*group,*[r for r,_ in flanks]]}


def contours(rows,index):
    """Enumerate closed sections including rounded polylines and loose arc chains."""
    for row in rows:
        if row["kind"] in (b"ELLIPSE",b"CIRCLE") and abs(abs(row["sweep"])-math.tau)<.005:
            yield row["center"],2*np.hypot(row["u"],row["v"]),[row]
    # Arc-only cycles survive intersections with construction lines. A second
    # graph with lines also covers rectangular/rounded multi-entity contours.
    seen=set()
    for kinds in ({b"ARC"}, {b"ARC",b"LINE"}):
        visited=set()
        for row in rows:
            if row["kind"] not in kinds or id(row) in visited:continue
            component=[]; stack=[row]; closed=True
            while stack:
                r=stack.pop()
                if id(r) in visited: continue
                visited.add(id(r)); component.append(r)
                for k in ("a","b"):
                    peers={id(t):t for t,_ in index.at(r[k]) if t["kind"] in kinds and t is not r}
                    if len(peers)!=1: closed=False
                    stack.extend(t for key,t in peers.items() if key not in visited)
            key=frozenset(map(id,component))
            if not closed or key in seen or len(component)<2:continue
            seen.add(key)
            pts=[p for r in component for p in ([r["a"],r["b"]] if r["kind"]==b"LINE"
                 else [arc_point(r,k/32) for k in range(33)])]
            lo,hi=np.min(pts,axis=0),np.max(pts,axis=0)
            yield (lo+hi)/2,hi-lo,component


def assembly_scope(rows, assembly_roots):
    # A single symbol INSERT belongs to model space. For a symbol nested
    # inside a larger view/sheet INSERT the outer occurrence is its scope.
    # Array cells get distinct occurrence paths even when handles are shared.
    paths=(r.get("placement",r.get("parents",())) for r in rows)
    return {path[0] for path in paths if path and path[0] in assembly_roots}


def in_elevation(center,side):
    box=side.get('evidence',{}).get('view_bounds')
    if not box:return True
    unit=side.get("drawing_unit_to_mm",1)
    xy=np.asarray(side["origin_drawing_xy"])+center*np.array([side["x_sign"],side.get("z_sign",1)])/unit
    return box[0] <= xy[0] <= box[2] and box[1] <= xy[1] <= box[3]


def infer_stepped_guides(objects,labels,side):
    rows=[r for r in objects if r["kind"] in (b"LINE",b"ARC",b"ELLIPSE",b"CIRCLE")]
    index=Endpoints(rows)
    ends=list(end_symbols([r for r in rows if r["kind"]==b"ARC"],index))
    elevations=list(side_symbols([r for r in rows if r["kind"]==b"LINE"],index))
    if not elevations:return [],[]
    profiles=list(contours(rows,index)) if ends else []
    tags={"top":{"T/T"},"down":{"D/T"},"curved":{"T/T","D/T"},"chainstay":{"C/S","C/S/L","C/S/R"},
          "seatstay":{"S/S","S/S/L","S/S/R"}}
    paths=(r.get("placement",r.get("parents",())) for r in objects)
    assembly_roots={p[0] for p in paths if len(p)>1}
    nested_tags={(r["handle"],tuple(r["anchor"])):r for r in objects if r["kind"]==b"TEXT_FRAME" and r["parents"]}
    results=[]; pending=[]; placed=set()
    for elevation in elevations:
        center=elevation["center"]; physical_axis=elevation["axis"]; od=elevation["od"]
        axis=physical_axis if physical_axis[0]>=0 else -physical_axis
        support=_support(center,axis,side)
        side_handles=references(elevation["rows"])
        ref=side_handles[0]
        if not support or not in_elevation(center,side):
            pending.append(f"阶梯开槽件投影 {ref} 未与唯一侧视宿主相配，可能为另一视图，未另计件。")
            continue
        _,member,foot,offset=support
        width,height=member["width_mm"],member["height_mm"]
        accepted=[]
        for mid,span,walls in profiles:
            if max(abs(span[0]-width),abs(span[1]-height))>max(.45,.015*max(width,height)): continue
            nearby=[(t.strip().upper(),p,h) for t,p,h in labels
                    if abs(p[0]-mid[0])<max(43.,1.6*width) and abs(p[1]-mid[1])<max(2.0*width,2.0*height)]
            tagged=[(t,h) for t,_,h in nearby if t in tags.get(member["role"],tags.get(member["section"],()))]
            if not tagged and member["role"] in ("seatstay","chainstay"):
                # A handed view label can sit above its angle dimension. Allow
                # the nearest such label only when no competing host caption
                # occupies that same local view. The closed host section and
                # three bore/slot arcs must still independently match below.
                plausible=[(t.strip().upper(),h) for t,p,h in labels
                           if abs(p[0]-mid[0])<max(43.,1.6*width)
                           and abs(p[1]-mid[1])<2.6*max(width,height)
                           and t.strip().upper() in set().union(*tags.values())]
                if len(plausible)==1 and plausible[0][0] in tags[member["role"]] and plausible[0][0].count("/")==2:
                    tagged=plausible
            if not tagged:continue
            tagged_keys={h for _,h in tagged}
            scoped_labels=[nested_tags[(h,tuple(p))] for _,p,h in nearby
                           if h in tagged_keys and (h,tuple(p)) in nested_tags]
            scope=assembly_scope(elevation["rows"]+walls+scoped_labels,assembly_roots)
            for end in ends:
                if len(scope|assembly_scope(end["rows"],assembly_roots))>1:continue
                delta=end["center"]-mid
                r,big,rim=end["radii"]
                if abs(2*rim-od)>.15 or abs(big-elevation["tip_radius"])>max(.3,.08*big):continue
                if delta[1]*offset<=0 or abs(abs(delta[1])-abs(offset))>rim*1.5:continue
                if abs(delta[0])>width/2+rim+.06 or abs(delta[1])>height/2+rim+.06:continue
                outline=np.array([r["a"]+(r["b"]-r["a"])*t if r["kind"]==b"LINE" else arc_point(r,t)
                                  for r in walls for t in np.linspace(0,1,97)])
                wall_gap=float(np.min(np.linalg.norm(outline-end["center"],axis=1)))
                if abs(wall_gap-rim)>max(.55,.22*rim):continue
                # Insist on both small-bore flank generators in the narrow nose.
                rear=center-physical_axis*elevation["length"]/2
                transverse=_perp(physical_axis)
                bore_rows=[]
                for sign in (-1,1):
                    a=rear+physical_axis*elevation["step"]+transverse*r*sign
                    b=rear+physical_axis*elevation["length"]+transverse*r*sign
                    hits=[s for s,p in index.at(a,b"LINE") if _size(p-b)<.08]
                    if len(hits)==1: bore_rows.extend(hits)
                if len(bore_rows)!=2:continue
                accepted.append((end,mid,walls,tagged,nearby,bore_rows))
        if len(accepted)!=1:
            pending.append(f"阶梯开槽件投影 {ref} 对应 {len(accepted)} 组符合外形、宿主与孔径的端视图，未生成。")
            continue
        end,mid,walls,tagged,nearby,bore_rows=accepted[0]
        # A view label explicitly addressing one stay side resolves overlapped stays.
        hands={tag[-1] for tag,_ in tagged if tag.count("/")==2}
        clock=_clock_callouts(objects,center,elevation["length"])
        for txt,_,_ in clock:
            if re.search("右[上下后後]侧|右[上下后後]側",txt):hands.add("R")
            if re.search("左[上下后後]侧|左[上下后後]側",txt):hands.add("L")
        hand=None
        if member["role"] in ("chainstay","seatstay"):
            if len(hands)!=1:
                pending.append(f"阶梯开槽件投影 {ref} 的左右宿主不唯一，未生成。")
                continue
            hand=next(iter(hands))
        station=(member["section"],hand,*np.round(center,2))
        if station in placed:continue
        placed.add(station)
        legends={h:t for t,_,h in nearby if re.fullmatch(r"[LR]\s+[LR]",t) and t[0]!=t[-1]}
        orientations={math.copysign(1,row["baseline"][0])*(1 if legends[row["handle"]][0]=="L" else -1)
                      for row in objects if row["kind"]==b"TEXT_FRAME" and row["handle"] in legends
                      and abs(row["baseline"][0])>.98 and abs(row["baseline"][1])<.1}
        right=-1 if side.get("lateral_axis")=="positive_y_rider_left" else 1
        sign=right*(next(iter(orientations)) if len(orientations)==1 else side["x_sign"])
        flip=np.array([sign,1])
        cross=(end["center"]-mid)*flip
        end_handles=[*references(end["rows"]+walls),*[h for _,h in tagged],*legends]
        side_handles=references(elevation["rows"]+bore_rows)
        small,large,rim=end["radii"]
        notes=[]
        if len(orientations)!=1:notes.append("端视图未标出左右观察方向，按图示横向顺序放置，镜像方向待核对。")
        if abs(large-elevation["tip_radius"])>.06:
            notes.append("大孔采用端视实测圆弧直径，侧视投影线间距有偏差。")
        results.append({"kind":"cable_guide","name":"Slotted stepped guide "+member["section"],
            "member_section":member["section"],"member_role":member["role"],"host_side":hand,
            "position_basis":"侧视大端、收口圆弧、内孔肩部和两对孔壁，与指定宿主端视的三层开口圆弧及两条槽边匹配。",
            "evidence_level":"双视图及管截面","axis_xz":_values(axis),"axis_foot_xz":_values(foot),
            "side_center_xz":_values(center),"side_normal_offset_mm":round(offset,5),
            "section_center_offsets_mm":_values(cross),"lateral_sign_confirmed":len(orientations)==1,
            "host_section_wh_mm":_values([width,height]),
            "length_mm":round(elevation["length"],5),"od_mm":round(od,5),"id_mm":round(2*small,5),
            "stepped_profile":{"wide_bore_mm":round(2*large,5),"wide_depth_mm":round(elevation["step"],5),
                "tip_radius_mm":round(elevation["tip_radius"],5),"outer_arc_mid":_values(elevation["outer_mid"]),
                "slot_width_mm":round(end["width"],5),"slot_outward":_values(end["outward"]*flip),
                "axial_sign":1 if axis@physical_axis>0 else -1},
            "registration_constraints":{"side_symbol_normal_mm":round(offset,4),
                "end_section_normal_mm":round(cross[1],4),"end_section_lateral_mm":round(cross[0],4),
                "normal_disagreement_mm":round(abs(offset-cross[1]),4),"side_handles":side_handles,"end_handles":end_handles},
            "handles":list(dict.fromkeys(side_handles+end_handles+[v for _,h,k in clock for v in (h,k)])),
            "assumptions":notes})
    return results,pending

