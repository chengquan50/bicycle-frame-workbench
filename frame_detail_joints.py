"""Match formed plates and brake bridges between a rear elevation and its rotated views."""
import math
from collections import defaultdict
from itertools import combinations

from frame_infer_sections import (_area, _at, _brake_bridge, _circle_radius, _dist_segment,
                                  _dot, _inside, _mid, _poly_points, _read_annotations,
                                  _sub, _unit, _wire)


def _uv(view, p):
    delta = _sub(p, view['origin'])
    return _dot(delta, view['l']), _dot(delta, view['n'])


def _wires(rows):
    """Return only closed unbranched wires; remove duplicate CAD strokes first."""
    nodes = defaultdict(list)
    edges = {}
    def node(p): return tuple(round(v, 2) for v in p)
    for g in rows:
        if g['centerline'] or g['type']=='CIRCLE': continue
        a, b = node(g['start_xy']), node(g['end_xy'])
        if a==b: continue
        key = (*sorted((a,b)),node(_at(g,.5)))
        if key in edges: continue
        edges[key]=g
        nodes[a].append((b,key)); nodes[b].append((a,key))
    visited=set()
    for start in nodes:
        if start in visited or len(nodes[start])!=2: continue
        at=start; last=None; trace=[]
        while at not in visited and len(nodes[at])==2:
            visited.add(at)
            to,key=next((p for p in nodes[at] if p[1]!=last))
            g=edges[key];trace.append((g,node(g['start_xy'])!=at))
            last,at=key,to
        if at==start and len(trace)>=3:
            yield _wire(trace)


def _registered_views(dims,raw,side,sections):
    bb=side['origin_drawing_xy']; sign=side.get('x_sign',1)
    def world(p): return (bb[0]+sign*p[0],bb[1]+p[1])
    axle=world(side['landmarks']['rear_axle'])
    dims_mm=sections['values'];gap=dims_mm['rear_spacing'];gauge=dims_mm['dropout_thickness']
    roles={}
    for m in side['members']:
        if m['role'] not in ('chainstay','seatstay'): continue
        path=[world(p) for p in m['path']]
        if math.dist(path[-1],axle)<math.dist(path[0],axle):path.reverse()
        roles[m['role']]=path
    for d in dims:
        a,b=d['extension1_xy'],d['extension2_xy']
        if not a or not b or abs(d['measurement']-gap)>.3 or abs(math.dist(a,b)-gap)>.3:continue
        n=_unit(_sub(a,b)); l=(-n[1],n[0])
        v={'origin':_mid(a,b),'n':n,'l':l,'scope':d['scope'],'gap':gap}
        # Both plate boundaries on BOTH sides must agree with the gap and the thickness.
        boundaries={}
        for g in raw:
            if g['type']!='LINE' or g['centerline'] or g['scope']!=d['scope']: continue
            (x,y),(xx,yy)=(_uv(v,g[k]) for k in ('start_xy','end_xy'))
            if abs(y-yy)>.25 or abs(x-xx)<2*gauge or min(x,xx)>.4 or max(x,xx)<-.4:continue
            for which in (-1,1):
                for offset in (0,gauge):
                    if abs(y-which*(gap/2+offset))<.3:boundaries[which,offset]=g['handle']
        if len(boundaries)!=4:continue
        scores=[]
        for role,path in roles.items():
            # Auxiliary axes can be oblique to the page. Use the rear portion of the tube
            # for registration; some upper stays continue beyond the seat to the front tube.
            furthest=max(math.dist(path[0],p) for p in path)
            near=min(path,key=lambda p:abs(math.dist(path[0],p)-min(furthest, gap*1.5)))
            if near==path[0]:near=path[-1]
            u=_dot(_unit(_sub(near,path[0])),l)
            scores.append((abs(u),role,1 if u>0 else -1,path))
        if not scores:continue
        scores.sort(reverse=True)
        if scores[0][0]<.94 or (len(scores)>1 and scores[0][0]-scores[1][0]<.025):continue
        _,role,direction,path=scores[0];v['l']=tuple(direction*x for x in l)
        v.update(role=role,path=path,handles=[d['handle'],*boundaries.values()]);yield v


def _side_skin(view,limits,groups,top,member_height):
    lo,hi=limits;size=hi-lo;center=(lo+hi)*.5
    trace=view['path']
    def near(p):return min(_dist_segment(p,a,b) for a,b in zip(trace,trace[1:]))<member_height*1.15
    def in_range(g):
        a,b=g['start_xy'],g['end_xy']
        return (not g['centerline'] and lo-3<=_uv(view,a)[0]<=hi+3 and lo-3<=_uv(view,b)[0]<=hi+3
                and near(_mid(a,b)))
    candidates=[]
    for scope,items in [((),top),*groups.items()]:
        rows=[g for g in items if in_range(g)]
        if not rows:continue
        span=sorted(_uv(view,g[which])[0] for g in rows for which in ('start_xy','end_xy'))
        if max(abs(span[0]-lo),abs(span[-1]-hi))>max(2.,size*.12):continue
        for a,b in combinations(rows,2):
            # A slightly crowned skin is allowed, but cap ends and unrelated edges are not.
            if any(_dist_segment(_at(g,.5),g['start_xy'],g['end_xy'])>.25 for g in (a,b)):continue
            pa,qa=a['start_xy'],a['end_xy']; pb,qb=b['start_xy'],b['end_xy']
            t=_unit(_sub(qa,pa));w=_unit(_sub(qb,pb))
            if abs(_dot(t,w))<.999 or abs(_dot(view['l'],t))<.86:continue
            norm=(-t[1],t[0]); gauge=abs(_dot(_sub(_mid(pb,qb),_mid(pa,qa)),norm))
            if not .5<=gauge<=min(7,size*.22):continue
            aa,ab=sorted(_uv(view,p)[0] for p in (pa,qa));ba,bb=sorted(_uv(view,p)[0] for p in (pb,qb))
            overlap=min(ab,bb)-max(aa,ba)
            if overlap<size*.3:continue
            if _dot(t,view['l'])<0:t=(-t[0],-t[1]);norm=(-norm[0],-norm[1])
            mid=_mid(_mid(pa,qa),_mid(pb,qb)); score=overlap-abs(center-_uv(view,mid)[0])*.2
            candidates.append((score,gauge,t,mid,[*([scope[-1][0]] if scope else []),a['handle'],b['handle']]))
    if not candidates:return None
    candidates.sort(key=lambda x:-x[0]);best=candidates[0]
    if any(abs(gauge-best[1])>.4 for score,gauge,*_ in candidates if score>=best[0]*.95):return None
    return best[1:]


def _measured_stay(view, raw):
    """Register paired marked axes in the rotated projection to arc stations in the side view."""
    path=view['path'];coords=[_uv(view,p)[0] for p in path]
    if any(b<=a+.001 for a,b in zip(coords,coords[1:])):return None
    arcs=[0.]
    for a,b in zip(path,path[1:]):arcs.append(arcs[-1]+math.dist(a,b))
    forward=[];back=[]
    for g in raw:
        if not g['centerline'] or g['scope']!=view['scope']:continue
        for p,q in zip(_poly_points(g),_poly_points(g)[1:]):
            (a,b),(c,d)=_uv(view,p),_uv(view,q)
            if abs(c-a)<.25 or abs(d-b)>abs(c-a)*.8 or b*d<0 or not 3<max(abs(b),abs(d))<view['gap']*.75:continue
            (forward if b>0 else back).append((a,b,c,d,g['handle']))
    measures=[];handles=set()
    for a,b,c,d,h in forward:
        for e,f,j,k,hh in back:
            lo=max(min(a,c),min(e,j),coords[0]);hi=min(max(a,c),max(e,j),coords[-1]);
            if hi-lo<max(15.,view['gap']*.25):continue
            val=lambda u:b+(u-a)*(d-b)/(c-a)
            if max(abs(val(u)+f+(u-e)*(k-f)/(j-e)) for u in (lo,hi))>.25:continue
            for station in (lo,(lo+hi)*.5,hi):
                idx=next((i for i in range(len(coords)-1) if coords[i]-.001<=station<=coords[i+1]+.001),None)
                if idx is None:continue
                fraction=(arcs[idx]+(station-coords[idx])/(coords[idx+1]-coords[idx])*(arcs[idx+1]-arcs[idx]))/arcs[-1]
                if .01<fraction<.99:measures.append((round(fraction,7),round(val(station),5)))
            handles.update([h,hh])
    points=sorted(set(measures))
    if len(points)<2 or points[-1][0]-points[0][0]<.12:return None
    if any(b[0]-a[0]<1e-5 for a,b in zip(points,points[1:])):return None
    return {'mapping':'measured_interior_arc_fraction','stations':points,'handles':[*view['handles'],*sorted(handles)],
            'method':'将成对中心线的实测横向坐标按纵向站位配准到侧视路径。未画出的末段至实际接头取线性插值。'}


def _pressed_geometry(view,wires,group,skin,normal,tangent,mid,thick,project,side,limits):
    """A capsule alone could be a slot. Require a registered raised section at the same station."""
    sign=side.get('x_sign',1);origin=side['origin_drawing_xy']
    def local(p):return [round((p[0]-origin[0])*sign,6),round(p[1]-origin[1],6)]
    ribs=[];side_arcs=[g for g in skin if g['type']=='ARC'];edges_by_handle={g['handle']:g for g in group}
    for _,_,handles in wires:
        rim=[edges_by_handle[h] for h in handles]; arcs=[g for g in rim if g['type']=='ARC']
        if len(rim)!=4 or len(arcs)!=2 or any(abs(g['sweep_rad']-math.pi)>.01 for g in arcs):continue
        r=_circle_radius(arcs[0]);p,q=[g['center_xy'] for g in arcs];pu,pv=_uv(view,p);qu,qv=_uv(view,q)
        if abs(_circle_radius(arcs[1])-r)>.05 or abs(pu-qu)>.15 or abs(pv+qv)>.4 or abs(pv-qv)<2*r:continue
        for g in side_arcs:
            a,b=g['start_xy'],g['end_xy'];u1,u2=sorted(_uv(view,k)[0] for k in (a,b));m=_at(g,.5)
            if max(abs(u1-(pu-r)),abs(u2-(pu+r)))>.35:continue
            base=_mid(a,b);level=_dot(_sub(base,mid),normal);rise=_dot(_sub(m,base),normal)
            if abs(abs(level)-thick/2)>.27 or not .15<abs(rise)<r or rise*level<=0:continue
            ribs.append({'ends_xyz':[project(p),project(q)],'width_mm':round(2*r,5),'radius_mm':round(_circle_radius(g),6),
                         'rise_mm':round(abs(rise),6),'side':1 if rise>0 else -1,'handles':[*handles,g['handle']]});break
    # A returned outer/inner bend must have a common centre, correct gauge and two
    # explicitly drawn tangent straight legs. This distinguishes folds from profile fillets.
    bends=[]
    for h,k in combinations(side_arcs,2):
        inner,outer=sorted((h,k),key=_circle_radius)
        if (math.dist(inner['center_xy'],outer['center_xy'])>.04 or
            abs((_circle_radius(outer)-_circle_radius(inner))-thick)>.10 or
            any(abs(g['sweep_rad']-math.pi/2)>.10 for g in (inner,outer))):continue
        records=[];hs=[]
        for g in (outer,inner):
            flat,leg=sorted((g['start_xy'],g['end_xy']),key=lambda p:abs(_dot(_sub(p,g['center_xy']),tangent)))
            tips=[]
            for line in skin:
                if line['type']!='LINE':continue
                close,tip=sorted((line['start_xy'],line['end_xy']),key=lambda p:math.dist(p,leg))
                if math.dist(close,leg)<.035 and abs(_dot(_unit(_sub(tip,close)),normal))>.995 and math.dist(close,tip)>.5:tips.append((line,tip))
            if len(tips)!=1:break
            line,tip=tips[0];records.append([local(p) for p in (flat,_at(g,.5),leg,tip)]);hs.extend((g['handle'],line['handle']))
        if len(records)!=2:continue
        u=_uv(view,outer['center_xy'])[0]; half=(limits[0]+limits[1])/2
        if min(abs(u-limits[0]),abs(u-limits[1]))>(limits[1]-limits[0])*.18:continue
        if abs(math.dist(records[0][-1],records[1][-1])-thick)>.12:continue
        bends.append({'station':u,'side':-1 if u<half else 1,'outer':records[0],'inner':records[1],
                      'outer_radius_mm':round(_circle_radius(outer),5),'inner_radius_mm':round(_circle_radius(inner),5),
                      'straight_mm':round(math.dist(*records[0][-2:]),5),'handles':hs})
    if len(bends)!=2 or bends[0]['side']==bends[1]['side']:bends=[]
    return ribs,sorted(bends,key=lambda b:b['side'])


def _plates(view,groups,top,side,sections):
    bb=side['origin_drawing_xy'];sign=side.get('x_sign',1); gap=view['gap']; role=view['role']
    member=next(m for m in side['members'] if m['role']==role)
    mat=sections['sections'].get(role,{})
    height=member.get('height_mm') or mat.get('height')
    if not height:return
    ua,ub=sorted(_uv(view,p)[0] for p in (view['path'][0],view['path'][-1]))
    for scope,gs in groups.items():
        pts=[p for g in gs for p in (g['start_xy'],g['end_xy'])]; uv=[_uv(view,p) for p in pts]; xs,ys=zip(*uv)
        if not (ua<min(xs)<max(xs)<ub and -gap*.65<min(ys)<-2<2<max(ys)<gap*.65 and abs(max(ys)+min(ys))<1.):continue
        wires=sorted(_wires(gs),key=lambda w:_area(w[0]),reverse=True)
        if not wires:continue
        outer,edges,hs=wires[0];local=[_uv(view,p) for p in outer];xs,ys=zip(*local);lo,hi=min(xs),max(xs);span=max(ys)-min(ys)
        if not 5<hi-lo<gap or span<.18*gap or abs(max(ys)+min(ys))>1.:continue
        circles=[g for g in gs if g['type']=='CIRCLE' and abs(_uv(view,g['center_xy'])[1])<.35 and _inside(g['center_xy'],outer)]
        notch=None
        for g in gs:
            if 'center_xy' not in g or g['type']=='CIRCLE' or g['handle'] not in hs:continue
            for c in top:
                if c['type']!='CIRCLE' or math.dist(c['center_xy'],g['center_xy'])>.35:continue
                if abs(2*_circle_radius(g)-sections['values']['seat_od'])<.4 and abs(_circle_radius(c)-_circle_radius(g))<.2:
                    notch=(c,g);break
        if (role=='chainstay' and len(circles)!=1) or (role=='seatstay' and not notch):continue
        skin=_side_skin(view,(lo,hi),groups,top,height)
        if skin is None:continue
        thick,t,mid,skin_handles=skin; norm=(-t[1],t[0]);anchor=_uv(view,mid)[0]; dot=_dot(t,view['l'])
        base=mid; datum=None
        if notch:
            # A full unscaled circular end view of the selected seat tube fixes both
            # the centre and the local metric. Its drawing was unfolded into free
            # sheet space; transferring absolute paper stations would shear the arc.
            bottom,top_end=(side['landmarks'][k] for k in ('seat_bottom','seat_top'))
            start=(bb[0]+sign*bottom[0],bb[1]+bottom[1]);axis=_unit((sign*(top_end[0]-bottom[0]),top_end[1]-bottom[1]))
            if abs(_dot(axis,norm))>.997:
                distance=_dot(_sub(mid,start),norm)/_dot(axis,norm)
                base=(start[0]+distance*axis[0],start[1]+distance*axis[1]);anchor=_uv(view,notch[0]['center_xy'])[0];dot=1.
                datum={'method':'用展开图完整座管端圆与缺口的同心关系，定位到侧视座管轴和板中面的交点；板面按展开图真尺寸构造。',
                       'side_station_offset_mm':round(_uv(view,base)[0]-anchor,4),'handles':[notch[0]['handle'],notch[1]['handle']]}
        def project(p):
            u,y=_uv(view,p);ds=(u-anchor)/dot
            return [round(sign*(base[0]+ds*t[0]-bb[0]),6),round(y,6),round(base[1]+ds*t[1]-bb[1],6)]
        center=project(tuple(view['origin'][i]+view['l'][i]*(lo+hi)/2 for i in (0,1)))
        handles=[*view['handles'],scope[-1][0],*hs,*skin_handles,*(g['handle'] for g in circles)]
        if notch:handles.extend(g['handle'] for g in notch)
        assumptions=['板厚沿配准侧视中面的法向量取；压筋、折边和焊缝未作逐面还原。']
        out=dict(type='profile_joint_plate',role=role,name='Lower stay bridge plate' if role=='chainstay' else 'Seat tube stay connector',
                 center_xz=[center[0],center[2]],length_mm=round((hi-lo)/dot,4),span_mm=round(span,4),thickness_mm=round(thick,4),
                 plane_axis_xz=[sign*t[0],t[1]],normal_xz=[sign*norm[0],norm[1]],
                 outline_xyz=[project(p) for p in outer],outline_edges=[{k:project(p) for k,p in edge.items()} for edge in edges],
                 holes=[dict(center_xyz=project(g['center_xy']),diameter_mm=round(2*_circle_radius(g),4)) for g in circles],
                 handles=list(dict.fromkeys(handles)),assumptions=assumptions,
                 method='辅助展开图左右对称的封闭板轮廓，与侧视中同一投影范围的双层板边配准；按两板边法向间距构建。')
        if notch:out['notch_diameter_mm']=round(2*_circle_radius(notch[1]),4)
        if datum:
            datum['center_xyz']=project(notch[0]['center_xy'])
            out['notch_datum']=datum;out['method']+=' '+datum['method'];out['assumptions'].append(
                f"单用纸面站位与座管轴的局部配准相差 {datum['side_station_offset_mm']:.2f} mm，采用同心端圆定位，焊点位置需核对。")
        if role=='chainstay' and skin_handles[0] in {sc[-1][0] for sc in groups}:
            skin_rows=next(rows for sc,rows in groups.items() if sc[-1][0]==skin_handles[0])
            ribs,bends=_pressed_geometry(view,wires[1:],gs,skin_rows,norm,t,mid,thick,project,side,(lo,hi))
            if ribs or bends:
                out.update(press_ribs=ribs,edge_bends=bends)
                out['handles']=list(dict.fromkeys([*out['handles'],*(h for item in ribs+bends for h in item['handles'])]))
                out['assumptions']=['压筋凸面由侧视圆弧和展开胶囊边界配准；反面无单独凹深依据，保留实测底面。折边按侧视半径和直段裁至展开轮廓；焊缝未建。']
        yield out


def infer_joint_details(path,side,sections,unit_info=None):
    bridges=list(sections.get('bridges',[]))
    result={'bridges':bridges,'unresolved':[],'transverse_paths':{}}
    if not side.get('origin_drawing_xy') or not side.get('members'):return result
    dims,_,raw=_read_annotations(path,unit_info)
    groups=defaultdict(list);top=[]
    for g in raw:
        if g['scope']:groups[g['scope']].append(g)
        else:top.append(g)
    bb=side['origin_drawing_xy'];sign=side.get('x_sign',1)
    axle=(bb[0]+sign*side['landmarks']['rear_axle'][0],bb[1]+side['landmarks']['rear_axle'][1])
    for v in _registered_views(dims,raw,side,sections):
        if v['role']=='seatstay':
            measured=_measured_stay(v,raw)
            if measured:result['transverse_paths']['seatstay']=measured
            bridge=_brake_bridge(v,raw,v['path'][0],v['path'][-1],axle,bb,sign)
            if bridge and not any(b.get('type')==bridge['type'] and math.dist(b['center_xz'],bridge['center_xz'])<.3 for b in bridges):
                bridge['handles']=list(dict.fromkeys([*v['handles'],*bridge['handles']]))
                bridges.append(bridge)
        for plate in _plates(v,groups,top,side,sections):
            if not any(b['type']==plate['type'] and math.dist(b['center_xz'],plate['center_xz'])<.3 for b in bridges):bridges.append(plate)
    return result
