"""SWK frame geometry extracted from assembly and auxiliary views (mm)."""
import math
import FreeCAD as App
import Part
from cad_kernel import cut, solid_cylinder, tube, loft_solid, loft_tube

V = App.Vector

def _xyz(point):
    return V(point[0], 0, point[1])

def _lerp(a,b,t):
    return a+(b-a)*t

def _unit(v):
    return v/v.Length

def _wire(curves,map_point):
    edges=[]
    for curve in curves:
        pts=[map_point(*v) for v in curve]
        edges.append(Part.makeLine(*pts) if len(pts)==2 else Part.Arc(*pts).toShape())
    return Part.Wire(edges)

def _stand_bridge(g):
    # CC9 provides the actual rounded trapezoidal plan, and C94 the bent
    # cross section including inner/outer bend radii. Build in local axes.
    plan=Part.Face(_wire(g['stand_outline'],lambda x,y:V(x,y,-1))).extrude(V(0,0,12))
    section=[
        [(0,0),(0,4.5)],[(0,4.5),(.87868,6.62132),(3,7.5)],
        [(3,7.5),(32.49,7.5)],[(32.49,7.5),(34.61132,6.62132),(35.49,4.5)],
        [(35.49,4.5),(35.49,0)],[(35.49,0),(32.99,0)],[(32.99,0),(32.99,4.5)],
        [(32.99,4.5),(32.84355,4.85355),(32.49,5)],[(32.49,5),(3,5)],
        [(3,5),(2.64645,4.85355),(2.5,4.5)],[(2.5,4.5),(2.5,0)],[(2.5,0),(0,0)]]
    body=Part.Face(_wire(section,lambda x,z:V(x,-1,z))).extrude(V(0,56,0)).common(plan)
    for x,y0,y1 in [(8.49,9.491,42.491),(28.49,16.341,35.641)]:
        a=V(x,y0,4.875); b=V(x,y1,4.875)
        crown=solid_cylinder(a,b,7.25).fuse(Part.makeSphere(3.625,a)).fuse(Part.makeSphere(3.625,b))
        cap=crown.common(Part.makeBox(36,55,3,V(0,0,7.45)))
        body=body.fuse(cap).removeSplitter()
    body=cut(body,solid_cylinder((17.75,25.991,-1),(17.75,25.991,10),11.05))
    body.Placement=App.Placement(_xyz(g['lower_bridge'])-V(0,25.991,0),App.Rotation(V(0,1,0),-2.8719507047))
    return body

def _seat_bridge(g,path):
    origin=_xyz(g['seat_bridge_origin'])
    _,tangent=_project(path,origin)
    axis=_unit(V(tangent.x,0,tangent.z))
    normal=axis.cross(V(0,1,0))
    wire=_wire(g['seat_bridge_outline'],lambda x,y:origin+axis*(x-14.35)+V(0,y-23.685,0)-normal*1.25)
    return Part.Face(wire).extrude(normal*2.5)

def _plate_wires(geometry,y):
    def xyz(pair):
        return V(pair[0],y,pair[1])
    wires=[]
    for contour in geometry['plate_loops']:
        edges=[]
        for data in contour:
            pts=[xyz(p) for p in data]
            edges.append(Part.makeLine(*pts) if len(pts)==2 else Part.Arc(*pts).toShape())
        wires.append(Part.Wire(edges))
    return wires

def _dropout(geometry,p,side):
    y0=side*(p['dropout_spacing']/2 + p['dropout_thickness']/2)-p['dropout_thickness']/2
    wires=_plate_wires(geometry,y0)
    depth=V(0,p['dropout_thickness'],0)
    solid=Part.Face(wires[0]).extrude(depth)
    for aperture in wires[1:]:
        solid=cut(solid,Part.Face(aperture).extrude(depth))
    x,z=geometry['plate_hole']
    return cut(solid,solid_cylinder((x,y0-2,z),(x,y0+depth.y+2,z),4.2))

def _project(path,point):
    """Closest side-view station and tangent, interpolating y across its segment."""
    best=None
    for a,b in zip(path,path[1:]):
        delta=b-a
        den=delta.x*delta.x+delta.z*delta.z
        if den<1e-9:
            continue
        t=max(0,min(1,((point.x-a.x)*delta.x+(point.z-a.z)*delta.z)/den))
        q=_lerp(a,b,t)
        d=math.hypot(q.x-point.x,q.z-point.z)
        if best is None or d<best[0]:best=(d,q,_unit(delta))
    return best[1:]

def _guide(path,anchor,w,h,inside,side,outer_length):
    q,axis=_project(path,anchor)
    # Directions follow the clock-face sections in the drawing. Find the point
    # of contact by projecting a 30-degree radius onto the actual ellipse.
    up=_unit(V(axis.x,0,axis.z)).cross(V(0,1,0))
    angle=math.radians(30)
    radius=1/math.hypot(math.sin(angle)/(w/2),math.cos(angle)/(h/2))
    center=q+(V(0,side*math.sin(angle),0)+up*math.cos(angle))*(radius+4.35)
    return tube(center-axis*outer_length/2,center+axis*outer_length/2,9,(9-inside)/2)

def _varying_stay(points,p,side,bottom):
    center=0.5*(p['dropout_spacing']+p['dropout_thickness'])
    shift=center-56.5
    pts=[]
    for x,y,z in points:
        y+=shift*(min(1,y/56.5) if not bottom else max(0,(y-16)/40.5))
        pts.append(V(x,side*y,z))
    # A two-dimensional press-flattened end changes from ~7 mm in plan
    # and 26–27 mm in elevation to a 16 × 22 oval farther up the fork.
    if pts[1].x-pts[0].x<2:
        pts=pts[1:]
    start=pts[0]
    if (pts[1]-start).Length>35:
        pts.insert(1,_lerp(start,pts[1],20/(pts[1]-start).Length))
    # An intermediate section at the end of the flattened region is important
    # when the print contains a single long straight centreline entity.
    for i,(a,b) in enumerate(zip(pts,pts[1:])):
        t0=(a-start).Length;t1=(b-start).Length
        if t0<62<t1:
            pts.insert(i+1,_lerp(a,b,(62-t0)/(t1-t0)));break
    stations=[]
    for i,q in enumerate(pts):
        distance=(q-start).Length
        fraction=max(0,min(1,(distance-18)/44))
        stations.append((q,7+(p['stay_width']-7)*fraction,27+(p['stay_height']-27)*fraction))
    return pts,stations

def build(spec,p):
    g=spec['geometry']; small='top_xz' in g
    if p['dropout_spacing']<=p['bb_width'] or min(p.values())<=0:
        raise ValueError('后开档须大于五通宽度，各参数须为正数。')
    if not (p['head_bore']<p['head_od'] and p['bb_bore']<p['bb_od'] and p['seat_ream_dia']<p['seat_od'] and p['seat_ream_depth']<p['seat_length'] and 2*p['seat_wall']<p['seat_od']):
        raise ValueError('请核对管径、壁厚和立管铰孔深度。')
    stay_top=_unit(_xyz(g['seat_top']))*p['seat_length']
    seat_axis=_unit(stay_top)
    seat_tool=solid_cylinder(V(),stay_top+seat_axis*2,p['seat_od'])
    seat_od=solid_cylinder(V(),stay_top,p['seat_od'])
    # The drawing specifies a reamed diameter that is smaller than OD−2t.
    # Model the final measured bore from the top down and the stock bore below.
    split=stay_top-seat_axis*p['seat_ream_depth']
    seat=cut(seat_od,solid_cylinder(-seat_axis,split,p['seat_od']-2*p['seat_wall']),
             solid_cylinder(split,stay_top+seat_axis,p['seat_ream_dia']))
    bb_start=V(0,-p['bb_width']/2,0);bb_end=V(0,p['bb_width']/2,0)
    bb_tool=solid_cylinder(bb_start,bb_end,p['bb_od'])
    bb=tube(bb_start,bb_end,p['bb_od'],(p['bb_od']-p['bb_bore'])/2)
    bottom=_xyz(g['head_bottom']);hdir=_unit(_xyz(g['head_top'])-bottom)
    top=bottom+hdir*p['head_length']
    head=tube(bottom,top,p['head_od'],(p['head_od']-p['head_bore'])/2)
    htool=solid_cylinder(bottom-hdir*16,top+hdir*16,p['head_od'])
    parts=[('五通外壳',bb),('前头管',head),('座管 · 分级内孔',cut(seat,bb_tool))]
    down=[_xyz(v) for v in g['down_xz']]
    dstations=[]
    for i,q in enumerate(down):
        height=p['down_height']*(.64+.36*min(1,i/1.8))
        if 'down_section_limits' in g:
            low,high=g['down_section_limits'][i]
            ratio=p['down_height']/65
            tangent=_unit(down[min(i+1,len(down)-1)]-down[max(i-1,0)])
            q=q+tangent.cross(V(0,1,0))*(0.5*ratio*(low+high))
            height=(high-low)*ratio
        dstations.append((q,p['down_width'],height))
    dtool=loft_solid(dstations)
    dt=cut(loft_tube(dstations,p['down_wall']),bb_tool,htool,seat_tool)
    parts.append(('弧形下管' if small else '双曲率 S 形下管',dt))
    if small:
        top_path=[_xyz(v) for v in g['top_xz']]
        st=[(q,p['top_width'],p['top_height']) for q in top_path]
        parts.append(('下凹上管',cut(loft_tube(st,p['top_wall']),seat_tool,dtool)))
    upper_paths=[]
    lower_paths=[]
    for s,label in [(1,'左'),(-1,'右')]:
        plate=_dropout(g,p,s)
        parts.append((label+'后叉片',plate))
        for bottom_stay,title in [(True,'下叉'),(False,'上叉' if small else '贯通上叉')]:
            pts,stations=_varying_stay(g['lower_xyz' if bottom_stay else 'upper_xyz'],p,s,bottom_stay)
            member=loft_tube(stations,p['stay_wall'])
            cutters=[plate,bb_tool] if bottom_stay else [plate,seat_tool] if small else [plate,dtool,seat_tool]
            member=cut(member,*cutters)
            parts.append((label+title,member))
            (lower_paths if bottom_stay else upper_paths).append(pts)
    # Exact brake bridge position and through-hole from the two assembly views.
    br=_xyz(g['brake']); q,tan=_project(upper_paths[0],br); half=abs(q.y)
    cross=tube(V(br.x,-half,br.z),V(br.x,half,br.z),16,1.2)
    normal=_unit(V(tan.x,0,tan.z)).cross(V(0,1,0))
    parts.append(('后制动桥 · 贯穿孔',cut(cross,solid_cylinder(br-normal*13,br+normal*13,p['brake_hole']))))
    if not small:
        parts.append(('下叉桥板 · 翻边、压筋和安装孔',_stand_bridge(g)))
        parts.append(('贯通上叉座管连接片',cut(_seat_bridge(g,upper_paths[0]),seat_tool)))
    # Distinct clocked conduit sleeves. Do not add transmission or wheels,
    # which in the drawing appear only as construction references.
    top_p=top_path if small else upper_paths[1]
    parts.append(('下管线管导环',_guide(down,_xyz(g['guide_down']),p['down_width'],p['down_height'],6.5 if small else 7.8,1,12)))
    parts.append(('上段线管导环',_guide(top_p,_xyz(g['guide_top']),p['top_width'] if small else p['stay_width'],p['top_height'] if small else p['stay_height'],6.5 if small else 7.8,-1,12)))
    # The rear collar is concentric to the seat tube; the side view specifies
    # a pair of ears with outside radius 10.1 and a 4.2-radius bolt hole.
    collar_top=stay_top-seat_axis
    collar=tube(collar_top-seat_axis*18,collar_top,p['seat_od']+4.0,2.0)
    lug=_xyz(g['clamp'])+(stay_top-_xyz(g['seat_top']))
    for s,label in [(-1,'右'),(1,'左')]:
        yp=2*s
        a=V(lug.x,yp,lug.z);b=V(lug.x,yp+4*s,lug.z)
        ear=cut(solid_cylinder(a,b,20.2),solid_cylinder(a-V(0,s,0),b+V(0,s,0),8.4),seat_tool)
        parts.append((label+'座管夹耳',ear))
    parts.append(('座管夹环',collar))
    return parts
