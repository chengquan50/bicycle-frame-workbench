"""Steel SWK frames from identified side and rear-view centre lines.

Geometry in each model.json is in millimetres relative to the drawing's
bottom bracket. Paired auxiliary views retain the measured transverse bend.
"""
import math
import FreeCAD as App
import Part
from cad_kernel import cut, solid_cylinder, tube, loft_solid, loft_tube

V = App.Vector

def vector(point):
    return V(point[0], 0, point[1])

def unit(vec):
    out = V(vec)
    out.normalize()
    return out

def main_solid(shape):
    """Recover the connected member after a fishmouth cut removes a stray sliver."""
    solids = sorted(shape.Solids, key=lambda s: s.Volume, reverse=True)
    if not solids:
        raise ValueError("The selected dimensions remove an entire member.")
    if len(solids) > 1 and sum(s.Volume for s in solids[1:]) > solids[0].Volume * .015:
        raise ValueError("The selected joint dimensions split the tube into separate pieces.")
    return solids[0]

def outline_wire(segments, placement):
    edges = []
    for segment in segments:
        pts = [placement(point) for point in segment]
        if len(pts) == 2:
            edge = Part.makeLine(*pts)
        else:
            edge = Part.Arc(*pts).toShape()
        edges.append(edge)
    return Part.Wire(edges)

def profile_solid(stations, wall, mates=()):
    shaped = loft_tube(stations, wall)
    if mates:
        shaped = main_solid(cut(shaped, *mates))
    return shaped

def build(spec, p):
    g = spec['geometry']
    has_arc = 'arc_tube' in g
    sixteen = spec['id'].endswith('160429')
    mm = p.__getitem__
    for outer, inner in [('五通外径','五通内径'), ('头管外径','头管内径')]:
        if not 0 < mm(inner) < mm(outer):
            raise ValueError(f'{inner} 必须小于 {outer}')
    parts = []
    def add(name, shape):
        parts.append((name,shape))
        return shape

    bb_width = mm('五通宽度')
    b0, b1 = V(0,-bb_width/2,0), V(0,bb_width/2,0)
    bb_outer = solid_cylinder(b0,b1,mm('五通外径'))
    bb = cut(bb_outer, solid_cylinder(b0,b1,mm('五通内径')))
    # The mounting hole centre in the BB detail lies off the centre line.
    if 'bb_tap' in g:
        fore,offset=g['bb_tap']
        direction=vector(g['cs_dir'])
        normal=V(-direction.z,0,direction.x)
        origin=direction*fore+V(0,offset,0)
        bb=cut(bb,solid_cylinder(origin+normal*(mm('五通外径')/2+1),origin,4.2))
    add('Bottom bracket shell', bb)
    h0, ht = map(vector,g['head'])
    h1 = h0 + unit(ht-h0)*mm('头管长度')
    h_outer = solid_cylinder(h0,h1,mm('头管外径'))
    add('Head tube',cut(h_outer,solid_cylinder(h0,h1,mm('头管内径'))))

    seat_ref = vector(g['seat_end'])
    up = unit(seat_ref)
    seat_top = up*mm('中管长度')
    seat_bottom = up*(seat_ref.Length-100) if has_arc else V()
    seat_od, seat_wall = mm('中管外径'), mm('中管壁厚')
    s_outer = solid_cylinder(seat_bottom,seat_top,seat_od)
    seat = tube(seat_bottom,seat_top,seat_od,seat_wall)
    if not has_arc:
        seat = main_solid(cut(seat,bb_outer))
    # Slot on the trailing side of the tube, parallel to the seat axis.
    back = V(-up.z,0,up.x)
    split_len = 30 if 'seat_boss' in g else 35
    slit = mm('中管槽宽')
    a = seat_top + up
    face = Part.Face(Part.makePolygon([a+V(0,-slit/2,0),a+V(0,slit/2,0),
                                       a+V(0,slit/2,0)+back*seat_od,
                                       a+V(0,-slit/2,0)+back*seat_od,a+V(0,-slit/2,0)]))
    seat = cut(seat,face.extrude(-up*(split_len+1)))
    if 'seat_boss' in g:
        B = vector(g['seat_boss'])
        seat = cut(seat,solid_cylinder(B+V(0,seat_od,0),B,4.2))
    add('Seat tube with clamp slot',seat)
    # The clamp's stamped outline and its keyed bolt opening come from the
    # actual inserted detail block. The band wraps round the seat tube.
    ear_center = vector(g['clamp_position'])+seat_top-seat_ref
    ear_width = mm('夹耳总宽')
    shift=seat_top-seat_ref
    place=lambda q:vector(q)+shift+V(0,-ear_width/2,0)
    earface=Part.Face(outline_wire(g['clamp_outline'],place))
    ear=earface.extrude(V(0,ear_width,0))
    keyhole=Part.Face(outline_wire(g['clamp_opening'],place)).extrude(V(0,ear_width,0))
    ear=cut(ear,keyhole)
    extent=[(vector(q)+shift).dot(up) for edge in g['clamp_outline'] for q in edge]
    lo,hi=min(extent),max(extent)
    band=tube(up*lo,up*hi,seat_od+3.4,1.7)
    # Preserve only the part of the stamp between the seat centre and the
    # trailing tip. The front outline gives the outer sleeve dimensions.
    edge0=up*(lo-5)-V(0,ear_width,0)
    boxface=Part.Face(Part.makePolygon([edge0,edge0+V(0,2*ear_width,0),
                        edge0+V(0,2*ear_width,0)+back*55,edge0+back*55,edge0]))
    trailing=boxface.extrude(up*(hi-lo+10))
    ear=ear.common(trailing)
    seat_tool=solid_cylinder(up*(lo-2),up*(hi+2),seat_od)
    clamp=ear.fuse(band).cut(seat_tool)
    clamp=cut(clamp,face.extrude(-up*(split_len+1))).removeSplitter()
    add('Slotted clamp and stamped ears',clamp)

    def stations(coords, role, end_profile=None):
        width,height = mm(role+'横宽'),mm(role+'截面高度')
        result=[(vector(q),width,height) for q in coords]
        if end_profile:
            start_pt,end_pt=result[0][0],result[-1][0]
            delta=unit(end_pt-start_pt)
            result=[(start_pt,*end_profile),(start_pt+delta*65,width,height),result[-1]]
        return result
    top_profile=stations(g['top'],'上管',(28*mm('上管横宽')/35,72*mm('上管截面高度')/65) if sixteen else None)
    down_profile=stations(g['down'],'下管')
    if has_arc:
        dia=mm('弧形主管外径')
        arc_profile=[(vector(q),dia,dia) for q in g['arc_tube']]
        arc_outer=loft_solid(arc_profile)
        add('Curved central spine',profile_solid(arc_profile,mm('弧形主管壁厚'),(bb_outer,s_outer)))
        top_outer=loft_solid(top_profile)
        add('Oval top tube',profile_solid(top_profile,mm('上管壁厚'),(arc_outer,h_outer)))
        add('Round diagonal brace',profile_solid(down_profile,mm('下管壁厚'),(arc_outer,top_outer)))
    else:
        down_outer=loft_solid(down_profile)
        add('Down tube',profile_solid(down_profile,mm('下管壁厚'),(bb_outer,h_outer)))
        if 'tt_spine' in g:
            from cad_kernel import _section
            path=outline_wire(g['tt_spine'],vector)
            first=path.Edges[0]
            start=first.Vertexes[0].Point
            tangent=first.tangentAt(first.FirstParameter)
            width,height=mm('上管横宽'),mm('上管截面高度')
            wall=mm('上管壁厚')
            def swept(w,h):
                profile=_section(start,tangent,w,h,V(0,1,0))
                return path.makePipeShell([profile],True,False)
            top=cut(swept(width,height),swept(width-2*wall,height-2*wall))
            top=main_solid(cut(top,s_outer,down_outer))
        else:
            top=profile_solid(top_profile,mm('上管壁厚'),(s_outer,down_outer))
        add('Top tube',top)

    physical_width=mm('后叉开档')
    thick=mm('尾片厚度')
    for index,side in enumerate(('Left','Right')):
        sign=1 if index==0 else -1
        y0=sign*physical_width/2
        place=lambda q:V(q[0],y0,q[1])
        outlines=[Part.Face(outline_wire(segs,place)) for segs in g['drop_loops']]
        outlines.sort(key=lambda f:f.Area, reverse=True)
        plate=outlines[0].extrude(V(0,sign*thick,0))
        for opening in outlines[1:]:
            plate=cut(plate,opening.extrude(V(0,sign*thick,0)))
        x,z,diam=g['drop_hole']
        plate=cut(plate,solid_cylinder((x,y0-sign,z),(x,y0+sign*(thick+1),z),diam))
        add(side+' dropout',plate)
        for key,role,names,meeting in [('seatstay_paths','上后叉',' seat stay',s_outer),('chainstay_paths','下后叉',' chain stay',bb_outer)]:
            raw=list(g[key][index])
            # The last station of the auxiliary drawing may sit nearly on the
            # weld with a different projected Y. Keep that surveyed station.
            if len(raw)>3 and math.dist(raw[-1][:2],raw[-2][:2])<2:
                raw=raw[:-1]
            width,height=mm(role+'横宽'),mm(role+'截面高度')
            cross=[]
            for j,(x,z,y) in enumerate(raw):
                Y=y*((physical_width+thick)/113)
                # Flattened steel ends receive the stamped dropout tongue.
                w=7.5 if j==0 else (8.4 if j==1 else width)
                h=height*1.25 if j==0 else (height*1.12 if j==1 else height)
                cross.append((V(x,Y,z),w,h))
            stay=profile_solid(cross,mm('后叉壁厚'),(meeting,plate))
            add(side+names,stay)
    brake=vector(g['brake'])
    along=vector(g['ss_dir'])
    perp=V(-along.z,0,along.x)
    if 'brake_loops' in g:
        mp=lambda q:brake+q[0]*along+V(0,q[1],0)-perp
        bridge=Part.Face(outline_wire(g['brake_loops'][0],mp)).extrude(perp*2)
    else:
        # Project the two surveyed stay centerlines to the plane through the brake bolt.
        rr=g['seatstay_paths'][0]
        sample=[((vector(pt[:2])-brake).dot(along),abs(pt[2])) for pt in rr]
        for (ta,ya),(tb,yb) in zip(sample,sample[1:]):
            if ta<=0<=tb:
                width=(ya+(-ta)/(tb-ta)*(yb-ya))*(physical_width+thick)/113
                break
        else:
            raise ValueError('刹车桥超出后叉中心线')
        bridge=solid_cylinder(brake+V(0,-width,0),brake+V(0,width,0),16)
    bridge=cut(bridge,solid_cylinder(brake-perp*16,brake+perp*16,mm('刹车桥孔径')))
    add('Brake bridge with through bore',bridge)
    for j,q in enumerate(g.get('guide_points',[])):
        # At five o'clock from the cross-section drawing. The source
        # insertion point locates the bottom visible outline of the guide.
        ref = top_profile if j==0 else down_profile
        axis=unit(ref[-1][0]-ref[0][0])
        high=V(-axis.z,0,axis.x)
        width,height=(mm('上管横宽'),mm('上管截面高度')) if j==0 else (mm('下管横宽'),mm('下管截面高度'))
        bottom=vector(q)
        target=bottom+axis*6
        s=(target-ref[0][0]).dot(axis)
        center=ref[0][0]+axis*s
        # The Ø9/6.5 section and 30° direction are read directly in the section view.
        radial=1/math.sqrt((.5/(width/2))**2+(.8660254/(height/2))**2)
        loc=center+(V(0,.5,0)-.8660254*high)*(radial+3)
        add('Brake cable guide '+str(j+1),tube(loc-axis*6,loc+axis*6,9,1.25))
    return parts
