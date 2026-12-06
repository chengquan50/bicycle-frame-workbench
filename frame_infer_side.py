"""Infer a dimensioned rigid bicycle side view from its own DXF entities.

The recognizer follows the rear-centre dimension, the dimensioned head sleeve,
and actual centrelines with adjacent contours. No frame library is consulted.
"""
from dataclasses import dataclass
import math
from pathlib import Path
import re

import numpy as np

from frame_drawing_evidence import _feature_rows, _geometry_layout, _header_encoding, _IDENTITY


_NUM = r"(\d+(?:\.\d+)?)"
_HEAD = re.compile(r"[ØΦ]" + _NUM + r"\s*[*×X]\s*[ØΦ]" + _NUM + r"\s*[*×X]\s*(<>|\d+(?:\.\d+)?)", re.I)
_TUBE = re.compile(r"[ØΦ]" + _NUM + r"\s*[*×X]\s*" + _NUM + r"\s*T\b", re.I)
_OVAL = re.compile(r"OVAL\s*[（(]?\s*" + _NUM + r"\s*[*×X]\s*" + _NUM, re.I)


def _text(raw, encoding):
    text = raw.decode(encoding, errors="replace")
    text = re.sub(r"\\[fF][^;]*;|\\[cC]\d+;", "", text)
    text = re.sub(r"%%c", "Ø", text, flags=re.I)
    return text.replace("{", "").replace("}", "").replace("\\P", " ")


def _xy(record, code=10):
    return np.array([float(record[code]), float(record[code + 10])])


def _point(vector):
    return [round(float(n), 6) for n in vector]


def _length(vector):
    return math.hypot(*vector)


def _unit(vector):
    return vector / max(1.e-12, _length(vector))


def _cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def _segment_distance(p, a, b):
    v = b-a
    t = min(1., max(0., np.dot(p-a, v) / max(1.e-12, np.dot(v, v))))
    return _length(p-(a+t*v))


def _axis_marked(rec):
    style = (rec.get(6, b"") + b" " + rec.get(8, b"")).upper()
    # ISO 04 is long-dash-dot. It is commonly used for axes on mechanical drawings.
    return any(token in style for token in (b"CENTER", b"ISO04", b"CENTRE",
                                            "中心".encode(), "軸線".encode(), "轴线".encode()))


def _handle(rec):
    return rec.get(5, b"").decode("ascii", "replace")


@dataclass
class Line:
    a: np.ndarray
    b: np.ndarray
    handle: str
    axis: bool

    @property
    def direction(self):
        return _unit(self.b-self.a)

    @property
    def length(self):
        return _length(self.b-self.a)

    @property
    def mid(self):
        return (self.a+self.b)/2


def _dimension_anchors(top, encoding, scale):
    rear, heads, aligned = [], [], []
    for kind, rec in top:
        if kind != b"DIMENSION" or not all(i in rec for i in (13, 14, 23, 24)):
            continue
        label = _text(rec.get(1, b""), encoding)
        a, b = _xy(rec, 13), _xy(rec, 14)
        if (int(rec.get(70, 0)) & 15) in (0, 1):
            aligned.append((a, b, _handle(rec)))
        if re.search(r"\b(?:R\.?\s*C|REAR[ -]?CENT(?:ER|RE))\s*[:=]", label, re.I):
            rear.append((a, b, _handle(rec)))
        match = _HEAD.search(label.replace(" ", ""))
        if match is None:
            continue
        small, large = sorted(float(n)*scale for n in match.groups()[:2])
        raw_length = _length(b-a)*scale
        declared = raw_length if match[3] == "<>" else float(match[3])*scale
        if 10 <= small < large <= 120 and 20 <= declared <= 400:
            if abs(raw_length-declared) > max(1., declared*.02):
                raise ValueError("头管标注的轴长与引线点间距不符，请核实图纸比例。")
            heads.append((a, b, small, large, _handle(rec)))
    if len(heads) != 1 or len(rear)>1:
        raise ValueError("需要唯一的侧视图及头管内外径×长度标注；多修订/多视图请先指定版本。")
    a, b, head_id, head_od, head_handle = heads[0]
    method="labelled_rear_centre_dimension"
    if not rear:
        rear=_rear_reference_candidates(aligned,top,(a+b)/2,scale)
        method="wheelbase_endpoint_seat_axis_and_stay_contours"
    if len(rear)!=1:
        raise ValueError("后轮轴心与五通间未找到唯一可验证的标注。请补充 RC 尺寸或侧视轮轴基准。")
    r1, r2, rc_handle = rear[0]
    bb, axle = sorted((r1, r2), key=lambda p: _length(p-(a+b)/2))
    if abs(bb[0]-axle[0]) < .6*_length(bb-axle):
        raise ValueError("后中心距轴线不接近水平，请先将侧视图转到正常绘图方向。")
    return bb, axle, a, b, head_id, head_od, head_handle, rc_handle, method


def _rear_reference_candidates(dimensions, top, head_mid, scale):
    """Recognize a plain aligned rear-centre dimension only with independent witnesses."""
    candidates=[]
    physical=[(_xy(rec),_xy(rec,11),_handle(rec),_axis_marked(rec))
              for kind,rec in top if kind==b"LINE"]
    for a,b,handle in dimensions:
        bb,axle=sorted((a,b),key=lambda p:_length(p-head_mid))
        rc=_length(bb-axle)*scale
        if not 100.<rc<800. or abs(bb[0]-axle[0])*scale<.85*rc:
            continue
        factor=np.array([scale if bb[0]>axle[0] else -scale,scale])
        rear=(axle-bb)*factor
        head=(head_mid-bb)*factor
        if head[0]<=0 or head[1]<=0:
            continue
        lines=[Line((p-bb)*factor,(q-bb)*factor,h,marked) for p,q,h,marked in physical]
        on_wheelbase=any(l.axis and l.length>1.45*rc and abs(l.direction[1])<.06
                         and min(_length(l.a-rear),_length(l.b-rear))<2.
                         for l in lines)
        if not on_wheelbase:
            continue
        try:
            _,seat_top,_=_seat_axis(lines,head[0],rc)
            _rear_members(lines,rear,seat_top)
        except ValueError:
            continue
        if not any(_length(c-bb)*scale<.1 and _length(d-axle)*scale<.1 for c,d,_ in candidates):
            candidates.append((bb,axle,handle))
    return candidates


def _head_caps(lines, a, b, od):
    axis = _unit(b-a)
    caps = [line for line in lines if not line.axis and abs(line.length-od) < max(.65, .035*od)
            and abs(np.dot(line.direction,axis)) < .07]
    endpoints = []
    for end in (a, b):
        nearby = [line for line in caps if _segment_distance(end,line.a,line.b) < 1.]
        if not nearby:
            raise ValueError("头管外径标注未找到相符的两端轮廓，无法确定头管的真实中心轴。")
        endpoints.append(min(nearby,key=lambda line: _length(line.mid-end)))
    if endpoints[0].handle == endpoints[1].handle:
        raise ValueError("头管端面不完整。")
    return sorted(endpoints,key=lambda line: line.mid[1])


def _seat_axis(lines, front_x, rc_length):
    choices = []
    for line in lines:
        if not line.axis or not .35*rc_length < line.length < 3*rc_length:
            continue
        base, top = sorted((line.a,line.b),key=_length)
        if _length(base) > 2 or top[1] < .65*line.length or not -.85*rc_length < top[0] < .2*front_x:
            continue
        # A physical seat sleeve has a short end cap centered on this axis.
        caps = [cap for cap in lines if not cap.axis and 16 <= cap.length <= 80
                and _length(cap.mid-top)<1.5 and abs(np.dot(line.direction,cap.direction)) < .15]
        if caps:
            choices.append((line,top,min(caps,key=lambda c:_length(c.mid-top))))
    if len(choices) != 1:
        raise ValueError("无法唯一定位从五通出发、终止于座管端面的座管轴线。")
    return choices[0]


def _flanks(axis, lines):
    """Estimate projected section from two overlapping, approximately parallel contours."""
    v, pos, neg = axis.direction, [], []
    for line in lines:
        if line.axis or abs(_cross(v,line.direction)) > .023:
            continue
        offset = _cross(v, line.mid-axis.a)
        if not 3. < abs(offset) < 65.:
            continue
        low,high=sorted(np.dot(p-axis.a, v) for p in (line.a,line.b))
        low,high=max(0.,low),min(axis.length,high)
        if high-low>min(28., .15*axis.length):
            (pos if offset>0 else neg).append((abs(offset),low,high,line.handle))
    pairs=[]
    for a in pos:
        for b in neg:
            overlap=min(a[2],b[2])-max(a[1],b[1])
            if overlap>max(8.,.09*axis.length) and abs(a[0]-b[0]) < max(1.2,.18*max(a[0],b[0])):
                pairs.append((overlap/(1+abs(a[0]-b[0])),a[0]+b[0],[a[3],b[3]]))
    if not pairs:
        return None,[]
    _,diameter,handles=max(pairs,key=lambda row:row[0])
    return diameter, handles


def _arc_backbones(top, encoding, transform, seat_top):
    arcs = []
    for kind, rec in top:
        if kind != b"ARC":
            continue
        item=next(_feature_rows(kind,rec,_IDENTITY,encoding))
        center=np.array(item["center_xy"])
        a,b=np.array(item["cos_axis_xy"]),np.array(item["sin_axis_xy"])
        start,sweep=item["start_parameter_rad"],item["sweep_rad"]
        count=max(3,math.ceil(sweep/math.radians(6.)))
        pts=[transform(center+a*math.cos(t)+b*math.sin(t)) for t in np.linspace(start,start+sweep,count+1)]
        arcs.append((transform(center),_length(pts[0]-transform(center)),pts,_axis_marked(rec),_handle(rec)))
    found=[]
    for center, radius, path, marked, handle in arcs:
        if not marked:
            continue
        if _length(path[-1]) < _length(path[0]):
            path=path[::-1]
        if _length(path[0]) > 3. or _segment_distance(path[-1],np.zeros(2),seat_top) > 3.:
            continue
        if path[-1][1] < .20*seat_top[1] or radius < 20.:
            continue
        rings=[(r-radius,h) for c,r,_,ax,h in arcs if not ax and _length(c-center) < .25]
        pairs=[(abs(a+b),a-b,ha,hb) for a,ha in rings for b,hb in rings
               if 3<a<65 and -65<b<-3 and abs(a+b)<.65]
        if not pairs:
            continue
        _,d,ha,hb=min(pairs)
        found.append((path,center,radius,d,[handle,ha,hb]))
    if len(found)>1:
        raise ValueError("多条弯曲主管与座管/五通同时相交，需进一步确认装配。")
    return found


def _member(name, role, section, path, diameter, handles):
    result={"name":name,"role":role,"section":section,"path":[_point(p) for p in path],
            "handles":handles,"section_source":"side_parallel_contours"}
    if diameter is not None:
        result.update(height_mm=round(float(diameter),4),width_mm=round(float(diameter),4))
    return result


def _front_members(lines, head_bottom, head_top, seat_top, curves):
    head_mid=(head_bottom+head_top)/2
    span=head_mid[0]
    result=[]
    for line in lines:
        if not line.axis:
            continue
        a,b=sorted((line.a,line.b),key=lambda p:p[0])
        if (b[0]-a[0]<.45*span or not seat_top[0]-.12*span < a[0] < .35*span
                or not .50*span < b[0] < 1.25*span or a[1]<-.08*span
                or not .55*head_bottom[1] < b[1] < head_top[1]+.1*span):
            continue
        thickness,handles=_flanks(line,lines)
        if thickness is not None:
            result.append((a,b,thickness,[line.handle,*handles]))
    if not result or len(result)>2:
        raise ValueError("侧视图前部的可辨识主管数量有歧义；需提供主管中心线和两侧轮廓。")
    result.sort(key=lambda entry:entry[0][1],reverse=True)
    members=[]
    for a,b,diameter,handles in result:
        if a[1]>.48*seat_top[1]:
            role,section,name="main","top","Upper main tube"
        elif curves:
            role,section,name="brace","brace","Diagonal brace"
        else:
            role,section,name="main","down","Down tube"
        members.append(_member(name,role,section,[a,b],diameter,handles))
    return members


def _rear_members(lines, axle, seat_top):
    choices={"chainstay":[],"seatstay":[]}
    rc=_length(axle)
    for line in lines:
        if not line.axis or line.length < .4*rc:
            continue
        rear,front=sorted((line.a,line.b),key=lambda p:p[0])
        if _length(rear-axle)>.28*rc or rear[0]>axle[0]*.55:
            continue
        if _length(front)<4.:
            role="chainstay"
        elif .35*seat_top[1] < front[1] < 1.05*seat_top[1] and _segment_distance(front,np.zeros(2),seat_top)<5.:
            role="seatstay"
        else:
            continue
        diameter,handles=_flanks(line,lines)
        if diameter is not None:
            choices[role].append(_member(role.title(),role,role,[front,rear],diameter,[line.handle,*handles]))
    if any(len(v)!=1 for v in choices.values()):
        raise ValueError("无法唯一定位左右后上叉和后下叉在侧视图上的投影。")
    return [items[0] for items in choices.values()]


def _apply_notes(top, encoding, transform, members, scale=1.):
    # Assign written tube-stock callouts to the nearest evidenced member path.
    # Oval side height is disambiguated by independently measured parallel flanks.
    stock={}; oval={}
    for kind,rec in top:
        if kind not in (b"TEXT",b"MTEXT"):
            continue
        label=_text(rec.get(1,b""),encoding)
        tube,shape=_TUBE.search(label),_OVAL.search(label)
        if not tube and not shape: continue
        p=transform(_xy(rec))
        distances=[]
        for i,m in enumerate(members):
            path=np.array(m["path"])
            dist=min(_segment_distance(p,a,b) for a,b in zip(path,path[1:]))
            distances.append((dist,i))
        distance,i=min(distances)
        if distance > max(38.,members[i].get("height_mm",20.)*.85):
            continue
        if tube:
            stock.setdefault(i,[]).append((distance,*(float(n)*scale for n in tube.groups()),_handle(rec)))
        if shape:
            oval.setdefault(i,[]).append((distance,*(float(n)*scale for n in shape.groups()),_handle(rec)))
    for i,m in enumerate(members):
        if i in stock:
            _,dia,wall,h=min(stock[i])
            m["stock_od_mm"]=dia
            m["wall_mm"]=wall
            m["handles"].append(h)
            if abs(m.get("height_mm",dia)-dia)<2.0:
                m.update(height_mm=dia,width_mm=dia,section_source="round_stock_and_side_contours")
        if i in oval:
            _,a,b,h=min(oval[i])
            if abs(b-m["height_mm"]) < abs(a-m["height_mm"]):
                a,b=b,a
            if abs(a-m["height_mm"])<max(2.,.1*a):
                m.update(height_mm=a,width_mm=b,section_source="oval_annotation_and_side_contours")
                if h not in m["handles"]: m["handles"].append(h)


def infer_side(dxf_path, *, unit_info=None):
    """Return independently inferred X/Z paths, landmarks and traceable evidence in mm."""
    with Path(dxf_path).open("rb") as stream:
        top,_,header=_geometry_layout(stream)
    encoding=_header_encoding(header)
    from frame_units import drawing_unit_info
    units=unit_info or drawing_unit_info(dxf_path)
    if units["status"]!="resolved":
        raise ValueError(units["detail"])
    scale=units["mm_per_unit"]
    bb,axle,h1,h2,head_id,head_od,hh,rh,rc_method=_dimension_anchors(top,encoding,scale)
    sign=1 if bb[0]>axle[0] else -1
    def transform(p):
        return (p-bb)*np.array([scale*sign,scale])
    lines=[Line(transform(_xy(r)),transform(_xy(r,11)),_handle(r),_axis_marked(r))
           for k,r in top if k==b"LINE"]
    bottom_cap,top_cap=_head_caps(lines,transform(h1),transform(h2),head_od)
    head_bottom,head_top=bottom_cap.mid,top_cap.mid
    axle=transform(axle)
    seat_line,seat_top,seat_cap=_seat_axis(lines,(head_top[0]+head_bottom[0])/2,_length(axle))
    curves=_arc_backbones(top,encoding,transform,seat_top)
    members=_front_members(lines,head_bottom,head_top,seat_top,curves)
    seat_bottom=np.zeros(2)
    seat_handles=[seat_line.handle,seat_cap.handle]
    for path,center,radius,diameter,handles in curves:
        curved=_member("Curved backbone","main","curved",path,diameter,handles)
        curved.update(curve="circular_arc",arc_center=_point(center),radius_mm=round(radius,6))
        members.append(curved)
        # The bottom of a partial seat sleeve is an actual transverse edge, not BB.
        caps=[l for l in lines if not l.axis and .7*seat_cap.length<l.length<1.4*seat_cap.length
              and .15*seat_top[1]<l.mid[1]<.91*seat_top[1] and abs(np.dot(l.direction,seat_line.direction))<.5
              and _segment_distance(l.mid,np.zeros(2),seat_top)<3.]
        if len(caps)!=1:
            raise ValueError("弯曲主管已识别，但座管套筒下端缺少唯一横截边。")
        seat_bottom=caps[0].mid
        seat_handles.append(caps[0].handle)
    members.extend(_rear_members(lines,axle,seat_top))
    seat=_member("Seat sleeve","seat","seat",[seat_bottom,seat_top],seat_cap.length,seat_handles.copy())
    _apply_notes(top,encoding,transform,[*members,seat],scale)
    seat_od=seat_cap.length
    if "stock_od_mm" in seat and abs(seat["stock_od_mm"]-seat_od)<.25:
        seat_od=seat["stock_od_mm"]
    dims={"head_id":head_id,"head_od":head_od,"head_length":round(_length(head_top-head_bottom),6),
          "seat_od":round(seat_od,4),"seat_length":round(_length(seat_top-seat_bottom),6),
          "seat_axis_from_bb":round(_length(seat_top),6)}
    if "wall_mm" in seat: dims["seat_wall"]=seat["wall_mm"]
    assumptions=["由侧视图的中心线及两侧实体轮廓识别管件。后叉的横向路线需与展开图配准。",
                 "无椭圆截面或横向尺寸标注时，侧视轮廓给出截面高度，横向等宽为推定。"]
    return {"origin_drawing_xy":_point(bb),"drawing_unit_to_mm":scale,"x_sign":sign,
            "landmarks":{"bb":[0.,0.],"head_bottom":_point(head_bottom),"head_top":_point(head_top),
                         "seat_top":_point(seat_top),"seat_bottom":_point(seat_bottom),"rear_axle":_point(axle)},
            "members":members,"dimensions":dims,"assumptions":assumptions,
            "evidence":{"rear_centre_handles":[rh],"rear_centre_method":rc_method,
                        "head_handles":[hh,bottom_cap.handle,top_cap.handle],
                        "seat_handles":seat["handles"],"seat_top_cap_measured_mm":round(seat_cap.length,5),
                        "rear_centre_measured_mm":round(_length(axle),5)}}
