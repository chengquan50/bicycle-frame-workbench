"""Recover local frame fittings by matching mounted symbols to independent section geometry."""
import math
from pathlib import Path
import re

import numpy as np

from frame_drawing_evidence import _compose, _feature_rows, _geometry_layout, _header_encoding, _IDENTITY, _placements
from frame_infer_side import _text


def _values(point):
    return [round(float(x), 6) for x in point]


def _size(vector):
    return float(np.linalg.norm(vector))


def _perp(axis):
    return np.array([-axis[1], axis[0]])


def _drawing(top, blocks, encoding, side):
    """Work in the inferred frame's X/Z basis; raw handles still identify each source item."""
    scale=side.get("drawing_unit_to_mm", 1.)
    orientation=np.array([side["x_sign"],side.get('z_sign',1)])*scale
    origin=np.array(side["origin_drawing_xy"])
    groups=[]
    objects=[]
    labels=[]

    def shapes(kind, record, matrix, path):
        if kind not in (b"LINE",b"ARC",b"CIRCLE",b"ELLIPSE",b"LWPOLYLINE",b"POLYLINE"):
            return []
        found=[]
        try:
            for shape in _feature_rows(kind,record,matrix,encoding):
                item={"kind":kind, "handle":record.get(5,b"").decode("ascii"), "parents":path}
                if kind in (b"LWPOLYLINE",b"POLYLINE"):
                    item["kind"] = b"ARC" if "sweep_rad" in shape else b"LINE"
                for key,out in (("start_xy","a"),("end_xy","b"),("center_xy","center")):
                    if key in shape:
                        item[out]=(np.array(shape[key])-origin)*orientation
                for key,out in (("cos_axis_xy","u"),("sin_axis_xy","v")):
                    if key in shape:
                        item[out]=np.array(shape[key])*orientation
                if "sweep_rad" in shape:
                    item.update(sweep=shape["sweep_rad"], start=shape["start_parameter_rad"])
                found.append(item)
        except (ValueError,KeyError):
            pass
        return found

    def add_label(kind,rec,matrix,path,placement):
        a,b,c,d,tx,ty=matrix
        linear=np.array([[a,b],[c,d]])
        p=linear@np.array([float(rec[10]),float(rec[20])])+np.array([tx,ty])
        label=_text(rec.get(1,b""),encoding).strip(); handle=rec.get(5,b"").decode("ascii")
        pos=(p-origin)*orientation
        labels.append((label,pos,handle))
        if not path and not (_CLOCK.search(label) or re.fullmatch(r'[LR]\s+[LR]',label.upper())):return
        angle=math.radians(float(rec.get(50,0))) if kind==b'TEXT' else 0.
        baseline=np.array([math.cos(angle),math.sin(angle)])
        if kind==b'MTEXT' and 11 in rec and 21 in rec:
            baseline=np.array([float(rec[11]),float(rec[21])])
        transformed=(linear@baseline)*orientation
        if _size(transformed)<1e-9:return
        objects.append({'kind':b'TEXT_FRAME','handle':handle,'parents':path,'placement':placement,
                        'text':label,'anchor':pos,'height':float(rec.get(40,1))*_size(transformed),
                        'baseline':transformed/_size(transformed)})

    def inserted(rec, parent, path, ancestors, placement):
        key=rec.get(2,b"").upper()
        if key not in blocks or key in ancestors:
            return
        base,rows=blocks[key]
        handle=rec.get(5,b"").decode("ascii")
        path=[*path,handle]
        for row,column,local in _placements(rec,base):
            occurrence=(*placement,(handle,row,column))
            matrix=_compose(parent,local)
            children=[]
            for kind,record in rows:
                if kind==b"INSERT":
                    inserted(record,matrix,path,ancestors | {key},occurrence)
                elif kind in (b"TEXT",b"MTEXT"):
                    add_label(kind,record,matrix,path,occurrence)
                else:
                    for shape in shapes(kind,record,matrix,path):
                        shape['placement']=occurrence
                        children.append(shape)
            if children:
                groups.append((handle,children))
                objects.extend(children)

    for kind,rec in top:
        if kind in (b"TEXT",b"MTEXT"):
            add_label(kind,rec,_IDENTITY,[],())
        elif kind==b"DIMENSION" and all(i in rec for i in (13,23,14,24)):
            objects.append({'kind':kind,'handle':rec.get(5,b'').decode('ascii'),'parents':[],
                            'a':(np.array([float(rec[13]),float(rec[23])])-origin)*orientation,
                            'b':(np.array([float(rec[14]),float(rec[24])])-origin)*orientation})
        elif kind==b"INSERT":
            inserted(rec,_IDENTITY,[],set(),())
        else:
            objects.extend(shapes(kind,rec,_IDENTITY,[]))
    return groups,objects,labels


def _sleeve_rectangle(shapes):
    """Four parallel edges and two end faces provide sleeve OD, projected bore and length."""
    if len(shapes)!=6 or any(s["kind"]!=b"LINE" for s in shapes):
        return None
    lines=[s["b"]-s["a"] for s in shapes]
    for vector in lines:
        length=_size(vector)
        if length<2: continue
        axis=vector/length
        if axis[0]<0: axis=-axis
        normal=_perp(axis)
        edges=[s for s,v in zip(shapes,lines) if abs(v@normal)<.03 and abs(_size(v)-length)<.08]
        if len(edges)!=4: continue
        levels=sorted(float((s["a"]+s["b"])@normal/2) for s in edges)
        od=levels[-1]-levels[0]; inner=levels[2]-levels[1]
        if not 2<inner<od<length*1.5 or abs((levels[-1]+levels[0])-(levels[1]+levels[2]))>.15:
            continue
        center=np.mean([(s["a"]+s["b"])/2 for s in edges],axis=0)
        ends=[s for s,v in zip(shapes,lines) if abs(v@axis)<.03 and abs(_size(v)-od)<.08]
        if len(ends)!=2: continue
        face_locations=sorted(float((((s["a"]+s["b"])/2)-center)@axis) for s in ends)
        if max(abs(face_locations[0]+length/2),abs(face_locations[1]-length/2))>.1:
            continue
        return center,axis,length,od,inner
    return None


def _support(center,axis,side):
    hits=[]
    for member in side["members"]:
        if (member.get("role") not in ("main","brace","seatstay","chainstay") or not member.get("section")
                or not member.get("width_mm") or not member.get("height_mm")):
            continue
        path=np.array(member.get("path",[]))
        if path.ndim!=2 or path.shape[1]!=2: continue
        height=member.get("height_mm",0)
        matches=[]
        for start,end in zip(path,path[1:]):
            span=end-start;length=_size(span)
            if length<1.e-6: continue
            tangent=span/length
            if abs(tangent@axis)<.987: continue
            along=float((center-start)@tangent)
            if not 0<along<length: continue
            foot=start+along*tangent
            offset=float((center-foot)@_perp(axis))
            error=abs(abs(offset)-height/2)
            if error<max(2.,height*.12):
                matches.append((error,member,foot,offset))
        if matches:
            hits.append(min(matches,key=lambda x:x[0]))
    return min(hits,key=lambda x:x[0]) if len(hits)==1 else None


def _section(member,side_offset,od,objects,labels,*,rider_right_sign=1):
    """Associate the section by tube label, ellipse dimensions, and a concentric ring on its surface."""
    tags={"top":{"T/T"},"down":{"D/T"},"curved":{"T/T","D/T"},
          "seatstay":{"S/S","S/S/R","S/S/L"},"chainstay":{"C/S","C/S/R","C/S/L"}}
    expected=tags.get(member.get("role"),tags.get(member["section"],set()))
    result=[]
    circles=[s for s in objects if s["kind"]==b"CIRCLE" and abs(_size(s["u"])-_size(s["v"]))<.03]
    ellipses=[s for s in objects if s["kind"]==b"ELLIPSE" and abs(s["sweep"]-math.tau)<.02]
    for e in ellipses:
        center_e=e["center"]
        width=2*math.hypot(e["u"][0],e["v"][0])
        height=2*math.hypot(e["u"][1],e["v"][1])
        if abs(width-member["width_mm"])>1. or abs(height-member["height_mm"])>1.:
            continue
        nearby=[(t,p,h) for t,p,h in labels if
                abs(p[0]-center_e[0])<max(43.,1.6*width) and abs(p[1]-center_e[1])<max(55.,1.5*height)]
        tag_records=[(h,t.strip().upper()) for t,_,h in nearby if t.strip().upper() in expected]
        tagged=[h for h,t in tag_records]
        if not tagged: continue
        angles=np.linspace(0.,math.tau,361)[:,None]
        contour=center_e+np.cos(angles)*e["u"]+np.sin(angles)*e["v"]
        for outer in circles:
            r=_size(outer["u"]);delta=outer["center"]-center_e
            if abs(2*r-od)>.25 or delta[1]*side_offset<=0: continue
            distance=np.min(np.linalg.norm(contour-outer["center"],axis=1))
            if abs(distance-r)>max(1.0,.2*r): continue
            inner=[s for s in circles if _size(s["center"]-outer["center"])<.06 and .5<_size(s["u"])<r-.1]
            if len(inner)!=1: continue
            inner=inner[0]
            side_marks=[(t,h,p[0]-center_e[0]) for t,p,h in nearby if t.upper() in ("L","R")
                        and abs(p[1]-center_e[1])<height*.15]
            handles=[*tagged,e["handle"],*outer["parents"],outer["handle"],inner["handle"]]
            annotation=None
            if len(side_marks)==1:
                text,h,where=side_marks[0]
                annotation=f"{text} 标在端视图{'右' if where>0 else '左'}侧"
                handles.append(h)
            orientation=set()
            legends={h for t,p,h in nearby if re.fullmatch(r'[LR]\s+[LR]',t.strip().upper())}
            for legend in objects:
                if legend['kind']!=b'TEXT_FRAME' or legend['handle'] not in legends:continue
                dx,dy=legend['baseline']
                if abs(dx)<.98 or abs(dy)>.1:continue
                text=legend['text'].strip().upper()
                if text[0]==text[-1]:continue
                orientation.add(math.copysign(1,dx)*(1 if text[0]=='L' else -1))
                handles.append(legend['handle'])
            located=len(orientation)==1
            if located:
                delta[0]*=next(iter(orientation))*rider_right_sign
                annotation='按该端视 L、R 文字方向换算整车横向位置。'
            elif rider_right_sign==-1:
                # Without a legend the presentation order is an explicitly provisional choice.
                delta[0]*=rider_right_sign
            hand={t.rsplit("/",1)[1] for _,t in tag_records if t.count("/")==2}
            result.append((_values(delta),2*_size(inner["u"]),handles,annotation,hand,located))
    return result[0] if len(result)==1 else None


_CLOCK=re.compile(r"[0-9一二两兩三四五六七八九十]\s*[点點]\s*[钟鐘]")


def _clock_callouts(objects,center,length):
    """A leader must start at the symbol and finish by the clock annotation."""
    hits=[]
    for label in objects:
        if label['kind']!=b'TEXT_FRAME' or not _CLOCK.search(label['text']):continue
        base=label['baseline']; height=label['height']
        if _size(base)<.8 or height<=0:continue
        for leader in objects:
            if leader['kind']!=b'LINE':continue
            tip,tail=sorted((leader['a'],leader['b']),key=lambda p:_size(p-center))
            if _size(tip-center)>length*.78 or _size(tail-tip)<length:continue
            relative=tail-label['anchor']
            if (-height*1.4<=relative@base<=height*(len(label['text'])*1.4+1)
                    and abs(relative@_perp(base))<height*1.8):
                hits.append((label['text'],label['handle'],leader['handle']))
    return hits


def _cable_guides(groups,objects,labels,side):
    result=[];unresolved=[];unplaced=[]
    for insert,shapes in groups:
        symbol=_sleeve_rectangle(shapes)
        if not symbol: continue
        center,axis,length,od,side_inner=symbol
        support=_support(center,axis,side)
        if not support:
            unplaced.append((insert,shapes,center,length,od))
            continue
        _,member,foot,offset=support
        rider_right_sign=-1 if side.get('lateral_axis')=='positive_y_rider_left' else 1
        section=_section(member,offset,od,objects,labels,rider_right_sign=rider_right_sign)
        if section is None:
            unresolved.append(f"图块 {insert} 的侧视套管符号缺少能唯一配对的横截面，横向坐标待确认。")
            continue
        cross,inner,handles,annotation,hand,located=section
        notes=[] if located else [f"缺少端视观察方向，图示右方暂作模型 {'−Y' if rider_right_sign<0 else '+Y'}，安装侧待核对。"]
        if rider_right_sign<0:
            notes.append('车架坐标 +X 朝前，+Z 向上，骑手右侧为 −Y，左侧为 +Y。')
        mismatch=abs(offset-cross[1]); registration={
            'side_symbol_normal_mm':round(offset,4),'end_section_normal_mm':round(cross[1],4),
            'end_section_lateral_mm':round(cross[0],4),'normal_disagreement_mm':round(mismatch,4),
            'side_handles':[insert,*[s['handle'] for s in shapes]],'end_handles':list(handles)}
        if mismatch>.3:
            notes.append(f'侧视符号中心距主管轴的法向投影为 {offset:.2f} mm，端视孔心为 {cross[1]:.2f} mm，'
                         f'差 {mismatch:.2f} mm。保留侧视轴向站位，截面偏移与实体贴合确定安装中心，侧视中心仍有残差。')
        if annotation: notes.append(annotation)
        if abs(inner-side_inner)>.08:
            notes.append(f"侧视内边间距 {side_inner:.2f} mm 与端视孔径 {inner:.2f} mm 不同。采用直接表示内孔的端视圆。")
        clock=[]
        for t,h,leader in _clock_callouts(objects,center,length):
            clock.extend([h,leader]); notes.append('侧视引线方位注释：'+t)
            if re.search("右上叉|右下叉|右後叉|右后叉",t): hand.add("R")
            if re.search("左上叉|左下叉|左後叉|左后叉",t): hand.add("L")
        host_side=None
        if member["role"] in ("seatstay","chainstay"):
            if len(hand)!=1:
                unresolved.append(f"图块 {insert} 与左右叉管的侧视重合，标签未能唯一指定安装侧。")
                continue
            host_side=next(iter(hand))
        if clock:
            notes.append("附近有钟点方位注释，角度可与端视剖面对照。")
        result.append({"kind":"cable_guide","name":"Cable guide "+member["section"],
                       "member_section":member["section"],"member_role":member["role"],"host_side":host_side,
                       "lateral_axis":side.get('lateral_axis','legacy'),
                       "position_basis":"侧视定位，管材剖面与独立同心内外圆确定径向尺寸；成对叉管由安装侧文字辨别。",
                       "evidence_level":"多视图量测", 'registration_constraints':registration,
                       "axis_xz":_values(axis),"axis_foot_xz":_values(foot),
                       "side_center_xz":_values(center),"side_normal_offset_mm":round(offset,5),
                       "section_center_offsets_mm":cross,"lateral_sign_confirmed":located,
                       "length_mm":round(length,4),"od_mm":round(od,4),"id_mm":round(inner,4),
                       "side_view_inner_mm":round(side_inner,4),"handles":list(dict.fromkeys(
                           [insert,*[s["handle"] for s in shapes],*handles,*clock])),"assumptions":notes})
    for insert,shapes,center,length,od in unplaced:
        candidates=[r for r in result if r.get("host_side") and abs(r["side_center_xz"][0]-center[0])<length/2
                    and abs(r["length_mm"]-length)<.1 and abs(r["od_mm"]-od)<.1
                    and all(s["handle"] in r["handles"] for s in shapes)]
        if len(candidates)==1:
            candidates[0]["assumptions"].append(f"图块 {insert} 与已定位套管同形且纵向站位接近，可能是另一投影，暂不另计一件。")
            candidates[0]["handles"].append(insert)
        else:
            unresolved.append(f"图块 {insert} 中的套管投影未能与唯一一根带已知截面的支撑管配对，安装位置待确认。")
    return result,unresolved


def _seat_clamp(groups,side,objects=()):
    landmarks=side.get("landmarks",{})
    keys=("seat_bottom","seat_top")
    if not all(k in landmarks for k in keys) or not side.get("dimensions",{}).get("seat_od"): return None
    seat=np.array(landmarks["seat_top"])
    axis=seat-np.array(landmarks["seat_bottom"])
    if _size(axis)<1.e-4: return None
    axis=axis/_size(axis)
    # Normal points towards the front of an upright side view.
    normal=np.array([axis[1],-axis[0]])
    bore=side["dimensions"]["seat_od"]
    matches=[]
    # A supplier may explode a block to individual drawing entities. Limit loose
    # edges to the seat mouth, then require the same concentric rims and joins.
    loose=[s for s in objects if not s['parents'] and
           any(_size(s[k]-seat)<2.5*bore for k in ('a','b','center') if k in s)]
    for insert,shapes in [*groups,(None,loose)]:
        arcs=[s for s in shapes if s["kind"]==b"ARC" and abs(s["sweep"]-math.pi)<.12
              and abs(_size(s["u"])-_size(s["v"]))<.05]
        lines=[s for s in shapes if s["kind"]==b"LINE"]
        for outer in arcs:
            r=_size(outer["u"]);c=outer["center"]
            inner=[s for s in arcs if _size(s["center"]-c)<.12 and .5*r<_size(s["u"])<r-.4]
            station=float((c-seat)@axis);lateral=float((c-seat)@normal)
            if len(inner)!=1 or not -2*bore<station<0 or not -1.25*bore<lateral<-.4*bore:
                continue
            r_in=_size(inner[0]["u"]);gauge=r-r_in
            # Full projected rim edges join the back semicircle to the front side of the seat tube.
            full=[]
            for edge in lines:
                p,q=sorted((edge["a"],edge["b"]),key=lambda v:float((v-seat)@normal))
                if (abs((q-p)@axis)<.18 and abs((p-c)@normal)<.25
                    and abs(abs((p-c)@axis)-r)<.25 and abs((q-seat)@normal-(bore/2+gauge))<.55):
                    full.append(edge)
            if len(full)!=2: continue
            ends=[float((((s["a"]+s["b"])/2)-c)@axis) for s in full]
            if min(ends)*max(ends)>=0: continue
            notes=["夹环绕座管的内径采用座管外径。侧图提供了后耳外弧，但未给左右耳片各自厚度、间距及穿栓直径。"]
            item={"kind":"seat_clamp","name":"Seat collar","center_xz":_values(seat+station*axis),
                            "axis_xz":_values(axis),"bore_mm":bore,"outer_radius_mm":round(bore/2+gauge,4),
                            "length_mm":round(abs(ends[0]-ends[1]),4),"rear_lug_center_xz":_values(c),
                            "rear_outer_radius_mm":round(r,4),"rear_inner_radius_mm":round(r_in,4),
                            "strip_thickness_mm":round(gauge,4),"handles":([insert] if insert else [])+
                            [outer["handle"],inner[0]["handle"],*[e["handle"] for e in full]],"assumptions":notes}
            holes=[s for s in shapes if s['kind'] in (b'ARC',b'CIRCLE') and s['sweep']>1.5*math.pi
                   and _size(s['center']-c)<.4*r and .15*r<_size(s['u'])<.75*r and abs(_size(s['v'])-_size(s['u']))<.05]
            if len(holes)==1:
                hole=holes[0]; item['ear_hole_center_xz']=_values(hole['center'])
                item['ear_hole_diameter_mm']=round(2*_size(hole['u']),4)
                item['ear_gap_assumed_mm']=round(gauge,4)
                item['handles'].append(hole['handle'])
                item['evidence_level']='侧视实测，耳间横向距离为近似'
                item['position_basis']='座口轴向以实测管端为基准；两条实线边、同心耳弧和耳孔轮廓共同定位。'
                item['assumptions']=['夹环耳外形及孔径采用侧视轮廓。两耳各按箍带实测厚度、耳间净距暂按一个板厚；横向间距和螺栓规格尚需端视或实物确认。']
                if hole['kind']==b'ARC':
                    joined=[]
                    for end in ('a','b'):
                        strips=[]
                        for line in lines:
                            near,far=sorted((line['a'],line['b']),key=lambda p:_size(p-hole[end]))
                            if (_size(near-hole[end])<.1 and (far-near)@normal>.4
                                    and abs((far-near)@axis)<.12):
                                strips.append((line,far))
                        if len(strips)==1: joined.append(strips[0])
                    if len(joined)==2 and abs((joined[0][1]-joined[1][1])@normal)<.15:
                        item['ear_relief_width_mm']=round(abs((joined[0][1]-joined[1][1])@axis),4)
                        item['ear_relief_end_xz']=_values((joined[0][1]+joined[1][1])/2)
                        item['handles'].extend(line['handle'] for line,far in joined)
            matches.append(item)
    return matches[0] if len(matches)==1 else None


def _seat_slot(side,objects):
    """Trace a mouth-to-tip relief in the elevation, independently dimensioned from the tube lip."""
    lm=side.get('landmarks',{})
    od=side.get('dimensions',{}).get('seat_od')
    if not od or not all(k in lm for k in ('seat_top','seat_bottom')):return None
    top=np.array(lm['seat_top'],dtype=float); axis=top-np.array(lm['seat_bottom'])
    if _size(axis)<.01:return None
    axis/= _size(axis); normal=np.array([axis[1],-axis[0]])
    def uz(p):return [float((p-top)@normal),float((p-top)@axis)]
    nearby=[s for s in objects if 'a' in s and min(_size(s[k]-top) for k in ('a','b'))<3*od]
    arcs=[s for s in nearby if s['kind']==b'ARC' and .6<s['sweep']<math.pi and
          .03*od<_size(s['u'])<od*.3 and abs(_size(s['u'])-_size(s['v']))<.08]
    dims=[s for s in nearby if s['kind']==b'DIMENSION']
    choices=[]
    for s in nearby:
        if s['kind']!=b'LINE':continue
        lip,edge=sorted([s['a'],s['b']],key=lambda p:abs(uz(p)[1]))
        u,z=uz(lip); ue,ze=uz(edge); radial=od/2-abs(u)
        if abs(z)>.10 or abs(u-ue)>.10 or not .3<radial<od*.23 or not .25*od<-ze<2.5*od:continue
        for arc in arcs:
            first,end=sorted((arc['a'],arc['b']),key=lambda p:_size(p-edge))
            if _size(first-edge)>.12:continue
            ut,zt=uz(end)
            if ut*u<=0 or abs(abs(ut)-od/2)>.12 or not ze-od/2<zt<ze-.15:continue
            mouth=top+normal*ut
            witness=[d for d in dims if min(max(_size(d[a]-end),_size(d[b]-mouth))
                                           for a,b in [('a','b'),('b','a')])<.18]
            if not witness:continue
            halfangle=arc['start']+arc['sweep']/2
            mid=arc['center']+arc['u']*math.cos(halfangle)+arc['v']*math.sin(halfangle)
            radius=_size(arc['u']); span=2*radius
            choices.append({'kind':'seat_mouth_slot','name':'Seat tube mouth relief','member_role':'seat',
                            'center_xz':_values(top),'axis_xz':_values(axis),'bore_mm':od,
                            'wall_side':'rear' if u<0 else 'front','slot_depth_mm':round(-zt,4),
                            'side_radial_depth_mm':round(radial,4),'relief_radius_mm':round(radius,4),
                            'assumed_cut_span_mm':round(span,4),'slot_profile_uz':[uz(p) for p in (lip,edge,mid,end)],
                            'handles':[s['handle'],arc['handle'],*[d['handle'] for d in witness]],
                            'evidence_level':'槽长及槽底轮廓有图据，横向铣宽为暂估',
                            'position_basis':'管口同轴槽边与端部圆弧相接；尺寸的两条界线指向管口和槽底。',
                            'assumptions':[f'侧视径向进深 {radial:.2f} mm；横向铣宽无对应标注，暂按槽底直径 {span:.2f} mm，按纵向中面居中。']})
    return choices[0] if len(choices)==1 else None


def infer_fittings(dxf_path,side,sections=None):
    """Return verifiable attachment records and explicitly unresolved fitting geometry."""
    method="paired_side_and_end_geometry"
    if (not isinstance(side,dict) or not side.get("members") or "origin_drawing_xy" not in side
            or side.get("x_sign") not in (1,-1)):
        return {"fittings":[],"unresolved":["缺少附件与主视图的坐标配准或支撑管件截面。"],"method":method}
    try:
        with Path(dxf_path).open("rb") as stream:
            top,blocks,header=_geometry_layout(stream)
        groups,objects,labels=_drawing(top,blocks,_header_encoding(header),side)
    except (OSError,ValueError,KeyError,OverflowError):
        return {"fittings":[],"unresolved":["附件所在图块或端视投影无法解析，待核对附件详图。"],"method":method}
    fittings,notes=_cable_guides(groups,objects,labels,side)
    from frame_stepped_guides import infer_stepped_guides
    guided,unplaced=infer_stepped_guides(objects,labels,side)
    from frame_paired_guides import infer_paired_guides
    dual=infer_paired_guides(dxf_path,side,objects,labels)
    from frame_stay_end_sections import register_guide_on_formed_host, guide_station_symbols
    stay_ends=(sections or {}).get("stay_ends",{})
    station_proofs={}
    if any(s.get("basis")=="dimensioned_taper" for s in stay_ends.values()):
        from frame_agent_evidence import drawing_snapshot
        from frame_detail_profiles import _visible, _scope
        from frame_eye_mounts import _project
        walls=[(r["handle"],np.array(r["start_xy"]),np.array(r["end_xy"]),_scope(r)) for row in drawing_snapshot(dxf_path)[1]
               if row["type"]=="LINE" and _visible(row) for r in [_project(row,side)]]
        station_proofs=guide_station_symbols(guided,stay_ends,walls)
    for guide in guided:
        host=(sections or {}).get("stay_ends",{}).get(guide["member_role"])
        if host and not register_guide_on_formed_host(guide,host,station_proofs.get(id(guide))):
            notes.append("图元 "+guide["handles"][0]+" 在实测缩口段上的安装方位与侧视图不符，未生成。")
            continue
        fittings.append(guide)
    replaced={g["handles"][0] for g in dual}
    notes.extend(note for note in unplaced if not any(ref in note.split() for ref in replaced))
    fittings.extend(dual)
    for item in dual:
        notes.extend(item["assumptions"])
    clamp=_seat_clamp(groups,side,objects)
    if clamp:
        fittings.append(clamp)
        notes.extend(clamp["assumptions"])
    else:
        notes.append("未唯一配对座口处的夹环轮廓。")
    slot=_seat_slot(side,objects)
    if slot:
        fittings.append(slot)
        notes.extend(slot['assumptions'])
    from frame_eye_mounts import infer_eye_mounts
    for mount in infer_eye_mounts(dxf_path,side):
        fittings.append(mount)
        notes.extend(mount['assumptions'])
    for fitting in fittings:
        if fitting["kind"]=="cable_guide":
            notes.extend(fitting["assumptions"])
    return {"fittings":fittings,"unresolved":list(dict.fromkeys(notes)),
            "method":method}
