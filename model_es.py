"""Drawing ES-CTC-24237 / 071-1534. Coordinates are millimetres from the BB."""
import json
import math
from pathlib import Path
import FreeCAD as App
import Part
from cad_kernel import cut, fuse, loft_tube, solid_cylinder, tube, plate_xz

V = App.Vector

def arc_strip(data, y):
    edges = []
    for row in data:
        pts = [V(x,y,z) for x,z in row]
        if len(pts)==2:
            edges.append(Part.makeLine(*pts))
        else:
            edges.append(Part.Arc(*pts).toShape())
    return Part.Wire(edges)

def profiled_plate(profile,y,t,insides=(),bores=()):
    material = Part.Face(arc_strip(profile,y)).extrude(V(0,t,0))
    for wire in insides:
        material = cut(material,Part.Face(arc_strip(wire,y-1)).extrude(V(0,t+2,0)))
    for x,z,d in bores:
        material = cut(material, solid_cylinder((x,y-1,z),(x,y+t+1,z),d))
    return material

def transverse(x,z,width,od,bore):
    return tube((x,-width/2,z),(x,width/2,z),od,(od-bore)/2)

def at(x,z,w,h):
    return ((x,0,z),w,h)

def tangent_arc(cx,cz,r,angles,wd):
    return [at(cx+r*math.cos(math.radians(a)),cz+r*math.sin(math.radians(a)),wd,wd) for a in angles]

def make_spring(start,end,pitch,length,radius,wire):
    direction=(end-start);direction.normalize()
    path=Part.Wire(Part.makeHelix(pitch,length,radius).Edges)
    centre=path.Edges[0].Vertexes[0].Point
    profile=Part.Wire([Part.makeCircle(wire/2,centre,path.Edges[0].tangentAt(0))])
    coil=path.makePipeShell([profile], True,True)
    coil.Placement=App.Placement(start+direction*24.0,App.Rotation(V(0,0,1),direction))
    return coil

def build(spec,p):
    profiles=spec.get('traced_profiles')
    if profiles is None:
        profiles=json.loads((Path(__file__).parent/'models'/spec['id']/'profiles.json').read_text(encoding='utf8'))
    parts=[]
    w=p['tube_wall']
    bwidth=p['bb_width']
    # Satellites on the moving rear assembly and the main-frame pivot have separate axes.
    bbcut=solid_cylinder((0,-70,0),(0,70,0),40)
    pivotcut=solid_cylinder((29.01,-70,31.74),(29.01,70,31.74),36)
    parts.append(('Bottom bracket shell',transverse(0,0,bwidth,40,34)))
    parts.append(('Swing pivot sleeve',transverse(29.01,31.74,44,36,20)))
    for sign,side in [(-1,'L'),(1,'R')]:
        y=22 if sign==1 else -25
        parts.append(('Pivot carrier '+side,profiled_plate(profiles['pivot'],y,3,bores=[(0,0,40),(29.01,31.74,25.5)])))
    headtop=V(371.52,0,534.87); head_down=V(math.cos(math.radians(71)),0,-math.sin(math.radians(71)))
    headbottom=headtop+head_down*p['head_length']
    headcut=solid_cylinder(headtop-head_down*70,headbottom+head_down*70,p['head_od'])
    parts.append(('Head tube',tube(headbottom,headtop,p['head_od'],(p['head_od']-p['head_id'])/2)))
    staytop=V(-74.23,0,215.58); seatup=V(-115.33,0,389.28); seatbottom=V(-82.24,0,277.58)
    lowerseat=tube((0,0,0),staytop,p['seat_od'],p['seat_wall'])
    parts.append(('Swing arm seat mast',cut(lowerseat,bbcut)))
    lowcut=solid_cylinder((0,0,0),staytop+V(-5,0,15),p['seat_od'])
    sd=seatup-seatbottom;sd.normalize()
    seatcut=solid_cylinder(seatbottom-sd*30,seatup+sd*30,p['seat_od'])
    mast=tube(seatbottom,seatup,p['seat_od'],(p['seat_od']-25.6)/2)
    # Rear-facing slot in the tube-local coordinate system.
    slot=Part.makeBox(p['seat_od'],p['seat_slot'],p['slot_length']+1,V(-p['seat_od'],-p['seat_slot']/2,-p['slot_length']))
    slot.Placement=App.Placement(seatup,App.Rotation(V(0,0,1),sd))
    # Keep the slot's local offset when applying its pose.
    parts.append(('Seat tube with rear slot',cut(mast,slot)))
    top=p['top_od']; down=p['down_od']
    upper=[at(-103,346.18,28,48),at(-73,342.7,30.5,45),at(-40,338.9,35.4,40.5)]
    upper+=tangent_arc(1.55,535.43,200,[263.41,270,278,286,297.33],top)
    upper += [at(254,440.78,top,top),at(313,471.2,top,top),at(381.28,506.52,34,42)]
    parts.append(('Bent top tube R200',cut(loft_tube(upper,w),seatcut,headcut)))
    lower=[at(29.01,31.74,36,36),at(76.5,97.36,42.8,44),at(122.8,161.35,down,down)]
    lower+=tangent_arc(634.02,15.01,500,[144.12,141,137,133,129],down)
    lower.extend([at(357.4,431.52,40,61),at(398.07,457.74,36,63)])
    parts.append(('Bent down tube R500',cut(loft_tube(lower,w),headcut,pivotcut)))
    # Cut both braces against the full main-tube exterior, avoiding inner-bore remnants.
    from cad_kernel import loft_solid
    utool=loft_solid(upper); dtool=loft_solid(lower)
    for sign,side in [(-1,'L'),(1,'R')]:
        stations=[]
        for fraction,offset in [(0,7),(.12,18),(.39,34),(.52,40.5),(.65,37),(.86,24),(1,11)]:
            stations.append(((1.55+103.66*fraction,sign*offset,335.43-198.36*fraction),19,19))
        parts.append(('Bowed middle brace '+side,cut(loft_tube(stations,w),utool,dtool)))
    gap=p['dropout_gap']; thick=p['plate_thickness']
    for sign,side in [(-1,'L'),(1,'R')]:
        y0=gap/2 if sign==1 else -gap/2-thick
        plate=profiled_plate(profiles['dropout'],y0,thick,[profiles['window']],[(-420.03,46.79,5.38),(-440.12,40.68,5.38)])
        parts.append(('Open dropout '+side,plate))
        rear_y=(gap+thick)/2
        def station(x,z,y,a,b):return ((x,sign*y,z),a,b)
        cs=[station(-8,.37,10,17,p['cs_height']),station(-34,1.56,17,17,p['cs_height']),station(-108,4.95,38.9,17,p['cs_height']),station(-129,5.92,42.5,17,p['cs_height']),station(-243.05,11.15,53.0,17,p['cs_height']),station(-315,14.45,61,15.5,20),station(-378,17.34,rear_y,14,14)]
        parts.append(('Tapered chain stay '+side,cut(loft_tube(cs,w),bbcut,plate)))
        def ss(s,y,od): return station(-68.86-.9023*s,199.98-.4311*s,y,od,od)
        rod=p['st_od']
        ss_st=[ss(0,4,rod),ss(43,22.4,rod),ss(66,36,rod),ss(92,43.5,rod),ss(210,57,rod),ss(280,64,15.1),ss(348, rear_y+2.5,12)]
        parts.append(('Tapered seat stay '+side,cut(loft_tube(ss_st,w),lowcut,plate)))
    # Bridge on the seat stays, pierced along an axis normal to the stay elevation.
    bridge=tube((-123.3,-29,173.97),(-123.3,29,173.97),16,1.2)
    bc=V(-123.3,0,173.97);bn=V(-.431,0,.902)
    parts.append(('Pierced brake bridge',cut(bridge,solid_cylinder(bc-bn*14,bc+bn*14,6.5))))
    # DXF side-view eye centres and the projected coil wire profiles in block 40B9999.
    eye1=V(-32.43,0,209);eye2=V(113.01,0,245.67);ax=eye2-eye1;ax.normalize()
    parts.extend([('Shock rear eye',transverse(eye1.x,eye1.z,24,22,12)),('Shock front eye',transverse(eye2.x,eye2.z,24,18,12))])
    for side,y in [('L',-15),('R',12)]:
        mount=profiled_plate(profiles['shockmount'],y,3,bores=[(eye2.x,eye2.z,8.1)])
        # Folded return at the attachment edge, between the two side-view faces.
        foot=plate_xz([(123.8,205.8),(129.2,201.4),(141.0,216.8),(135.1,221.0)],y,3)
        parts.append(('Shock front clevis '+side,cut(fuse(mount,foot),dtool)))
        outline=[(-63.4,212.8),(-55.8,184.8),(-28.7,198.4),(-21.8,210.8),(-27.5,219.1)]
        parts.append(('Shock rear clevis '+side,plate_xz(outline,y,3,[(eye1.x,eye1.z,8.1)])))
    parts.extend([
      ('Shock damper',solid_cylinder(eye1+ax*10,eye1+ax*104,19)),
      ('Shock piston rod',solid_cylinder(eye1+ax*103,eye2-ax*7,11)),
      ('Shock spring rear seat',solid_cylinder(eye1+ax*20,eye1+ax*24,46)),
      ('Shock spring front seat',solid_cylinder(eye1+ax*106,eye1+ax*110,46)),
      ('Shock coil',make_spring(eye1,eye2,16.4,82,19.0,p['shock_wire']))])
    # The reinforcement box is a formed sheet at the underside of the seat/top joint.
    for side,y in [('L',-12),('R',10.6)]:
        g=plate_xz([(-89.1,331),(-19,323),(-9.6,319),(-68,305),(-82.7,304)],y,1.4)
        parts.append(('Seat gusset '+side,cut(g,seatcut,utool)))
    # Cantilever brake posts: the side projection fixes the stepped axis. The
    # developed rear view gives 82 mm between the tips, normal to the wheel.
    for sign,side in [(-1,'L'),(1,'R')]:
        anchor=V(-231.41,sign*53.0,132.84)
        tip=V(-245.21,sign*41,161.72)
        normal=tip-anchor;normal.normalize()
        boss=fuse(solid_cylinder(anchor-normal*5,anchor+normal*8,14),
                  solid_cylinder(anchor+normal*7,anchor+normal*10,15),
                  solid_cylinder(anchor+normal*9,anchor+normal*16,10),
                  tube(anchor+normal*15,tip,8,1.5))
        parts.append(('Cantilever brake post '+side,boss))
    # Split seat clamp and transverse pinch eye, based on block 40B9A0A.
    clamp_start=seatup-sd*23; clamp_end=seatup-sd*3
    clamp=tube(clamp_start,clamp_end,p['seat_od']+3.4,1.7)
    gapbox=Part.makeBox(25,3,32,V(-25,-1.5,-28))
    gapbox.Placement=App.Placement(seatup,App.Rotation(V(0,0,1),sd))
    clamp=cut(clamp,gapbox)
    for sign,side in [(-1,'L'),(1,'R')]:
        y=-9 if sign==-1 else 1.5
        ear=tube((-131.81,y,372.82),(-131.81,y+7.5,372.82),20.2,6.0)
        clamp=fuse(clamp,ear)
    parts.append(('Seat clamp and pinch ears',clamp))
    # Cable bosses follow block insert locations in the elevation. Their small
    # formed feet close the transverse gap to the curved tube surface.
    def guide(name,c,axis,od,bore,length,host):
        a=V(*axis);a.normalize(); c=V(*c)
        sleeve=tube(c-a*length/2,c+a*length/2,od,(od-bore)/2)
        gap,pairs,_=sleeve.distToShape(host)
        if gap>.005:
            ps,ph=pairs[0]; n=ph-ps;n.normalize()
            foot=solid_cylinder(ps-n*1.1,ph+n*.8,3.2)
            sleeve=fuse(sleeve,foot)
        parts.append((name,sleeve))
    for i,(x,z,angle) in enumerate([(94.78,78.28,51.458),(208.75,229.50,54.118),(309.57,355.17,44.105)]):
        angle=math.radians(angle)
        guide('Down tube cable stop '+str(i+1),(x,0,z),(math.cos(angle),0,math.sin(angle)),9,6.4,12,dtool)
    for i,(x,z) in enumerate([(112.55,388.65),(292.85,482.6)]):
        for sign,side in [(-1,'L'),(1,'R')]:
            guide('Top tube cable guide '+str(i+1)+' '+side,(x,sign*5.5,z),(.888,0,.459),9,6.4,9,utool)
    return parts
