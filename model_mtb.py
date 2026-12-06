"""Rebuild the two MTB assemblies from their individual DWG-derived recipes (mm)."""
import math

import FreeCAD as App
import Part

from cad_kernel import cut, solid_cylinder, tube, loft_tube

V = App.Vector
Y = V(0, 1, 0)

def xz(x, z, y=0):
    return V(x, y, z)

def unit(v):
    if v.Length < 1e-8:
        raise ValueError("Coincident stations")
    return v / v.Length

def wire(points):
    pts = list(points)
    if (pts[-1] - pts[0]).Length > 1e-8:
        pts.append(pts[0])
    return Part.makePolygon(pts)

def prism(profile, mapping, direction):
    outer = wire(mapping(x, z) for x, z in profile["outer"])
    shape = Part.Face(outer).extrude(direction)
    for loop in profile["voids"]:
        # Ignore sub-tolerance drafting scratches from the gusset insert.
        face = Part.Face(wire(mapping(x, z) for x, z in loop))
        if face.Area > 0.1:
            shape = cut(shape, face.extrude(direction))
    return shape

def traced_tube(profile, a, b, width, height, wall):
    normal = unit(b-a).cross(Y)
    def section(w, h):
        return Part.Face(wire(a + Y*(u*w) + normal*(v*h) for u,v in profile["outer"])).extrude(b-a)
    if min(width, height) <= 2*wall:
        raise ValueError("Tube wall closes an extruded section.")
    return cut(section(width,height), section(width-2*wall,height-2*wall))

def rear_slot(top, axis, od, width, length):
    # Mill a rear-facing slot, leaving the front wall of the seat tube intact.
    rear = axis.cross(Y)
    if rear.x > 0:
        rear = -rear
    root = top - axis*(length-width/2)
    a = root - Y*(width/2)
    b = root + Y*(width/2)
    slot = Part.Face(wire([a, b, b+axis*(length+1), a+axis*(length+1)])).extrude(rear*od)
    toe = solid_cylinder(root, root + rear*od, width)
    return slot.fuse(toe)

def positive_params(p):
    if any(not math.isfinite(v) or v <= 0 for v in p.values()):
        raise ValueError("尺寸必须为正的有限数值。")
    if p['head_bore'] >= p['head_od'] or p['bb_bore']>=p['bb_od']:
        raise ValueError("轴孔直径应小于管材外径。")

def build(spec, p):
    positive_params(p)
    susp = spec["id"] == "FRS-MTB-241222"
    profiles = spec["profiles"]
    result = []
    def add(name, shape):
        result.append((name, shape))
    def plate(key, y, thick):
        return prism(profiles[key], lambda x,z:xz(x,z,y), Y*thick)

    bb_width = p['bb_width']
    bb = solid_cylinder(-Y*(bb_width/2), Y*(bb_width/2), p['bb_od'])
    add("五通轴套", tube(-Y*(bb_width/2), Y*(bb_width/2), p['bb_od'], (p['bb_od']-p['bb_bore'])/2))
    head_top = xz(373.416,486.346) if susp else xz(362.374,525.267)
    head_dir = xz(math.sin(math.radians(19)), -math.cos(math.radians(19)))
    head_end = head_top+head_dir*p['head_length']
    head = solid_cylinder(head_top-head_dir*45,head_end+head_dir*45,p['head_od'])
    add("头管",tube(head_top,head_end,p['head_od'],(p['head_od']-p['head_bore'])/2))

    seat_top = xz(-119.286,402.704) if susp else xz(-115.017,336.908)
    seat_base = xz(-82.14,277.29) if susp else V()
    seat_dir = unit(seat_top-seat_base)
    st_radius = p['seat_od']/2
    seat_mask = solid_cylinder(seat_base-seat_dir*8,seat_top+seat_dir*4,p['seat_od'])
    upper = tube(seat_base,seat_top,p['seat_od'],p['seat_wall'])
    if not susp:
        # A546 specifies a finished bore over a finite depth. The nominal
        # stock bore (28.6 - 2*1.4) differs from the finished value.
        ream=p['seat_ream_bore']
        depth=p['seat_ream_length']
        if ream >= p['seat_od'] or depth >= (seat_top-seat_base).Length:
            raise ValueError("铰孔直径或长度超过座管尺寸。")
        step = seat_top - seat_dir*depth
        upper = cut(solid_cylinder(seat_base, seat_top, p['seat_od']),
                    solid_cylinder(step,seat_top+seat_dir,ream),
                    solid_cylinder(seat_base-seat_dir,step,p['seat_od']-2*p['seat_wall']),
                    bb)
    upper = cut(upper,rear_slot(seat_top,seat_dir,p['seat_od'],p.get('seat_slot_width',5),p.get('seat_slot_length',35)))
    add("上段座管与后开槽" if susp else "带后开槽座管",upper)
    collar_start = seat_top - seat_dir*13
    collar = tube(collar_start, seat_top+seat_dir*.5, p['seat_od']+4.0, 2.0)
    collar = cut(collar, rear_slot(seat_top+seat_dir,seat_dir,p['seat_od']+6,3,18))
    add("座管夹环",collar)
    rear_dir=seat_dir.cross(Y)
    clamp_c = seat_top-seat_dir*7.5+rear_dir*(st_radius+6)
    add("座夹螺栓套耳",tube(clamp_c-Y*6,clamp_c+Y*6,11,2.6))
    top_a = xz(-91.254,308.069) if susp else xz(-98.701,289.116)
    top_b = head_top+head_dir*(30 if susp else 24.35)
    if susp:
        top_shell = loft_tube([(top_a,p['top_width'],p['top_height']),(top_b,p['top_width'],p['top_height'])],p['tube_wall'],ruled=True)
    else:
        top_shell = traced_tube(profiles['ttsection'],top_a,top_b,p['top_width'],p['top_height'],p['tube_wall'])
    top = cut(top_shell, head, seat_mask)
    add("椭圆上管" if susp else "八圆弧异形上管",top)
    if susp:
        pivot = xz(40.14396,15.40982)
        pivot_d = 25.5
        pivot_mask=solid_cylinder(pivot-Y*55,pivot+Y*55,pivot_d)
        add("转轴套",tube(pivot-Y*23,pivot+Y*23,pivot_d,2.75))
        add("贯穿双耳的静态转轴",solid_cylinder(pivot-Y*(bb_width/2),pivot+Y*(bb_width/2),20))
        for y,label in ((-bb_width/2,'左'),(bb_width/2-4,'右')):
            add(label+"五通双孔连接板",plate("bottom_link",y,4))
        lower_axis = xz(-74.225,215.58)
        lower_seat = solid_cylinder(V(), lower_axis,p['seat_od'])
        add("后摇臂座管",cut(tube(V(),lower_axis,p['seat_od'],p['seat_wall']),bb))
        curved = [((pivot),36,36),(xz(134.64,144.52),p['down_width'],p['down_height']),
                  (xz(275.12,336.47),p['down_width'],p['down_height'])]
        bend_center = xz(476.86,188.82)
        for angle,w,h in [(137,50.8,50.8),(130,47,55),(120,40.5,60),(110,35,65)]:
            r=math.radians(angle)
            center=bend_center+xz(250*math.cos(r),250*math.sin(r))
            curved.append((center,w*p['down_width']/50.8,h*p['down_height']/50.8))
        c = head_top+head_dir*65
        curved.append((c,35*p['down_width']/50.8,65*p['down_height']/50.8))
        down_shell=loft_tube(curved,p['tube_wall'],ruled=True)
        add("R250 弯曲渐变截面下管",cut(down_shell,head,pivot_mask))
        brace_a,brace_b=xz(-8.30,334.28),xz(230.03,274.86)
        brace=loft_tube([(brace_a,p['top_width'],p['top_height']),(brace_b,p['top_width'],p['top_height'])],p['tube_wall'],ruled=True)
        # Filled mandrels create open fishmouths at both connections.
        from cad_kernel import loft_solid
        upper_mandrel=loft_solid([(top_a,p['top_width'],p['top_height']),(top_b,p['top_width'],p['top_height'])],ruled=True)
        down_mandrel=loft_solid(curved,ruled=True)
        add("上管下方斜撑",cut(brace,upper_mandrel,down_mandrel))
        add("座管上方补强片",plate("seat_gusset",-2,4))
    else:
        down_a,down_b=xz(-5.33,5.28),xz(385.45,458.25)
        down=traced_tube(profiles['dtsection'], down_a,down_b,p['down_width'],p['down_height'],p['tube_wall'])
        # Wide tube spans the head bore; only the connected main tube is kept.
        # The two detached slivers on the opposite face are miter waste.
        down = max(cut(down,head,bb).Solids,key=lambda solid: solid.Volume)
        add("水滴形下管",down)
        lower_seat=seat_mask

    # Cross-view coordinate stations are independent left and right source traces.
    for group in ('chain','seat'):
        for raw in spec['stay_stations'][group]:
            data=[]
            for j,(x,y,z) in enumerate(raw):
                c=V(x,y*p['rear_spacing']/130,z)
                if group=='chain':
                    w,h=(p['chainstay_width'],p['chainstay_height']) if j<len(raw)-1 else (8.5 if not susp else 8,14)
                else:
                    w=h=p['seatstay_od'] if j<len(raw)-1 else 12
                    if j==len(raw)-1:
                        # Sections at dropout welds are pressed laterally at their tips.
                        w=8
                        c.y=math.copysign((p['rear_spacing']+p['dropout_thickness'])/2+2,c.y)
                data.append((c,w,h))
            if group=='chain':
                direction=unit(data[0][0]-data[1][0]); c=data[0][0]+direction*16
                data.insert(0,(c,data[0][1],data[0][2]))
            elif not susp:
                direction=unit(data[0][0]-data[1][0]); c=data[0][0]+direction*12
                data.insert(0,(c,data[0][1],data[0][2]))
            tube_shape=loft_tube(data,p['tube_wall'],ruled=True)
            mask=bb if group=='chain' else lower_seat
            add(("左" if raw[-1][1]<0 else "右")+("后下叉" if group=="chain" else "后上叉"),cut(tube_shape,mask))
    for sign,label in ((-1,"左"),(1,"右")):
        thick=p['dropout_thickness']
        ymin=p['rear_spacing']/2 if sign>0 else -p['rear_spacing']/2-thick
        shape=plate('dropout',ymin,thick)
        for x,z,d in profiles['dropout']['holes']:
            shape=cut(shape,solid_cylinder(xz(x,z,ymin-1),xz(x,z,ymin+thick+1),d))
        add(label+"开口后勾爪与安装孔",shape)

    # Chainstay bridge lies in the developed plan view; its longitudinal axis
    # follows the inclination of the side-view chainstay centreline.
    origin=xz(-6.87,-120.18) if susp else xz(-7.98,-134.83)
    d=unit(xz(-1,.05783 if susp else .05991))
    n=xz(-d.z,d.x)
    outside=d.cross(Y)
    def chain_map(x,z):
        off=xz(x,z)-origin
        return xz(-.29,-4.99)+d*off.dot(d)+Y*(off.dot(n)*p['rear_spacing']/130)
    add("下叉镂空横桥",prism(profiles['bridge'], chain_map,outside*p['bridge_gauge']))
    bc=xz(-123.32,173.94) if susp else xz(-158.13,236.20)
    diam=16 if susp else 13
    length=sample_width(spec['stay_stations']['seat'],bc.x)*p['rear_spacing']/130
    br=tube(bc-Y*length,bc+Y*length,diam,p['tube_wall'])
    upper_stay_axis=unit(xz(313.39,150.48) if susp else xz(272.91,243.01))
    inplane=upper_stay_axis.cross(Y)
    add("带 6.5 mm 安装孔的上叉桥",cut(br,solid_cylinder(bc-inplane*18,bc+inplane*18,6.5)))

    bp=xz(-233.3,134.8) if susp else xz(-246.9,174.6)
    for sign,label in ((-1,"左"),(1,"右")):
        foot=bp+Y*(sign*sample_width(spec['stay_stations']['seat'],bp.x)*p['rear_spacing']/130)
        rows=spec['stay_stations']['seat'][0]
        for q,r in zip(rows,rows[1:]):
            if r[0]<=bp.x<=q[0]:
                fraction=(bp.x-q[0])/(r[0]-q[0])
                foot.z=q[2]+fraction*(r[2]-q[2])
                break
        # Boss centres are 82 mm apart at the working ends in the developed view.
        apex=bp+inplane*27+Y*(sign*41*p['rear_spacing']/130)
        u=unit(apex-foot)
        add(label+"刹车柱基座",solid_cylinder(foot,foot+u*13,13.0))
        add(label+"刹车柱",tube(foot+u*13,apex,8,1.8))
    add_cable_stops(add,spec,p,susp)
    if susp:
        add_shock(add,p,plate)
    return result

def sample_width(sides, x):
    line=sides[0]
    for a,b in zip(line,line[1:]):
        if b[0]<=x<=a[0]:
            t=(x-a[0])/(b[0]-a[0])
            return abs(a[1]+(b[1]-a[1])*t)
    return abs(line[-1][1])

def add_shock(add,p,plate):
    a=xz(-36.60,208.56)
    b=xz(110.93,235.80)
    d=unit(b-a)
    for sign,label in ((-1,"左"),(1,"右")):
        gauge=p['bracket_gauge']
        y=p['shock_eye_spacing']/2 if sign>0 else -p['shock_eye_spacing']/2-gauge
        add(label+"减震器开窗安装板",plate('damper_mount',y,gauge))
        add(label+"摇臂减震耳板",plate('damper_eye',y,gauge))
    for center,label in ((a,"后"),(b,"前")):
        add(label+"减震器衬套", tube(center-Y*(p['shock_eye_spacing']/2),center+Y*(p['shock_eye_spacing']/2),17.5,4.65))
    add("减震器杆",solid_cylinder(a+d*5,b-d*4,12))
    add("减震器筒",tube(a+d*26,a+d*125,20,2.0))
    add("筒口导向衬套",tube(a+d*26,a+d*30,16,2))
    add("前部导向衬套",tube(a+d*120,a+d*125,16,2))
    coil_a,coil_b=32,114
    turns=5.5
    radius=21
    length=coil_b-coil_a
    pitch=length/turns
    helix=Part.makeHelix(pitch,length,radius)
    tangent=V(0,radius,pitch/(2*math.pi))
    section=Part.Wire([Part.makeCircle(p['spring_wire']/2,V(radius,0,0),tangent)])
    spring=Part.Wire(helix.Edges).makePipeShell([section],True, True)
    spring.Placement=App.Placement(a+d*coil_a,App.Rotation(V(0,0,1),d))
    add("后避震螺旋弹簧",spring)
    for pos,label in ((coil_a,"后"),(coil_b,"前")):
        add(label+"弹簧座",tube(a+d*(pos-2),a+d*(pos+2),47,13.5))

def add_cable_stops(add,spec,p,susp):
    # Side-view insert locations, disambiguated against the separately
    # drawn T/T, D/T and stay sections. User-adjustable simplified bore.
    if susp:
        top_dir=unit(xz(474.44,149.91))
        down_dir=unit(xz(234.98,321.06))
        seat_dir=unit(xz(313.39,150.48))
        drops=[('上管前',262,396,5.3,top_dir),('上管后',119,350,5.3,top_dir),
               ('下管前',306,327,0,down_dir),('下管中',195,177,0,down_dir),
               ('下管后',115,73,0,down_dir),('后上叉前',-158,169,None,seat_dir),
               ('后上叉后',-332,82,None,seat_dir),('五通下',-21,-12,0,down_dir)]
    else:
        top_dir=unit(xz(469,213.12))
        down_dir=unit(xz(390.78,452.97))
        drops=[('上管前',291,449,-9.5,top_dir),('上管后',-20.6,306.5,-9.5,top_dir),
               ('下管前',333,358.6,-8.5,down_dir),('右后下叉',-296.7,.8,None,unit(xz(368.34,-22.06)))]
    for label,x,z,y,direction in drops:
        if y is None:
            family='seat' if susp else 'chain'
            y=sample_width(spec['stay_stations'][family],x)*p['rear_spacing']/130
        c=xz(x,z,y)
        length=13 if susp else 12
        # Two successive internal diameters form the shoulder of a cable stop.
        start=c-direction*(length/2)
        end=c+direction*(length/2)
        shape=cut(solid_cylinder(start,end,8.5),
                  solid_cylinder(start-direction,end+direction,3.0),
                  solid_cylinder(c-direction,end+direction,5.1))
        add(label+"导线座",shape)
