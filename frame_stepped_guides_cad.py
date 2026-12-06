"""Build and remeasure a measured arc of revolution with an open two-diameter bore."""
import math
import FreeCAD as App
import Part


def stepped_shape(center,axis,lateral,normal,item):
    profile=item["stepped_profile"]
    length=item["length_mm"]; radius=item["od_mm"]/2
    axial=axis*profile["axial_sign"]
    rear=center-axial*(length/2)
    depth=profile["wide_depth_mm"]
    tip=profile["tip_radius_mm"]
    midpoint=profile["outer_arc_mid"]
    def point(t,r):
        return rear+axial*t+lateral*r
    start,wall,curve,end,cap=point(0,0),point(0,radius),point(depth,radius),point(length,tip),point(length,0)
    edges=[Part.makeLine(start,wall),Part.makeLine(wall,curve),
           Part.Arc(curve,point(*midpoint),end).toShape(),Part.makeLine(end,cap),Part.makeLine(cap,start)]
    solid=Part.Face(Part.Wire(edges)).revolve(rear,axial,360)
    solid=solid.cut(Part.makeCylinder(item["id_mm"]/2,length+2,rear-axial,axial))
    solid=solid.cut(Part.makeCylinder(profile["wide_bore_mm"]/2,depth+1,rear-axial,axial))
    # Individual linear flanks give the slot's width and direction in the end view.
    du,dv=profile["slot_outward"]
    outward=lateral*du+normal*dv; outward.normalize()
    cross=axial.cross(outward); cross.normalize()
    offset=rear-axial; half=profile["slot_width_mm"]/2
    corners=[offset+outward*r+cross*w for r,w in ((0,-half),(radius+1,-half),(radius+1,half),(0,half))]
    cut=Part.Face(Part.makePolygon([*corners,corners[0]])).extrude(axial*(length+2))
    return solid.cut(cut).removeSplitter()


def stepped_measurements(shape,axis,lateral,normal,item):
    """Read the actual cylinders, bounded exterior and opposing slot flanks."""
    source=item["stepped_profile"]; axial=axis*source["axial_sign"]
    planes=[]; cylinders=[]
    for face in shape.Faces:
        surf=face.Surface
        if surf.TypeId=="Part::GeomPlane" and abs(surf.Axis.dot(axial))<.0001:
            planes.append(surf)
        if surf.TypeId=="Part::GeomCylinder" and abs(surf.Axis.dot(axial))>.99999:
            vals=[v.Point.dot(axial) for v in face.Vertexes]
            cylinders.append((2*surf.Radius,min(vals),max(vals),surf))
    readings=[]
    def read(key,expected,value,tol=.08,unit="mm"):
        readings.append({"field":key,"expected":round(expected,5),
                         "measured":round(value,5) if value is not None else None,
                         "unit":unit,"passed":value is not None and abs(value-expected)<=tol})
    stations=[v.Point.dot(axial) for v in shape.Vertexes]
    back,front=min(stations),max(stations)
    read("overall length",item["length_mm"],front-back)
    for name,diam,low,high in (("small bore",item["id_mm"],source["wide_depth_mm"],item["length_mm"]),
                               ("counterbore",source["wide_bore_mm"],0.,source["wide_depth_mm"]),
                               ("outer barrel",item["od_mm"],0.,source["wide_depth_mm"])):
        hits=[c for c in cylinders if abs(c[0]-diam)<.12]
        hit=min(hits,key=lambda c:abs(c[1]-back-low)+abs(c[2]-back-high),default=None)
        read(name+" diameter",diam,hit[0] if hit else None)
        read(name+" start",low,hit[1]-back if hit else None)
        read(name+" end",high,hit[2]-back if hit else None)
    barrel=next((c for c in cylinders if abs(c[0]-item["od_mm"])<.08),None)
    if barrel:
        center=barrel[3].Center
        # Section at the original intermediate point recovers the outline of the
        # rounded nose independently of how STEP parameterized its curved face.
        for key,station,radius in (("arc midpoint radius",*source["outer_arc_mid"]),
                                   ("nose radius",item["length_mm"],source["tip_radius_mm"])):
            p=center+axial*(back+station-center.dot(axial))
            plane=Part.makePlane(4*item["od_mm"],4*item["od_mm"],p,axial)
            # A centred plane is needed because makePlane starts at a corner.
            bound=plane.BoundBox
            plane.translate(p-bound.Center)
            section=shape.section(plane)
            vals=[(v.Point-p).Length for v in section.Vertexes]
            read(key,radius,max(vals) if vals else None)
        du,dv=source["slot_outward"]; outward=lateral*du+normal*dv; outward.normalize()
        cross=axial.cross(outward); cross.normalize()
        parallels=[p for p in planes if abs(p.Axis.dot(cross))>.9999]
        distances=[(p.Position-center).dot(cross) for p in parallels]
        pos=min((d for d in distances if d>0),default=None); neg=max((d for d in distances if d<0),default=None)
        read("slot width",source["slot_width_mm"],pos-neg if pos is not None and neg is not None else None)
        # Same width on the wrong side is a failed opening direction.
        mid=center+axial*(back+source["wide_depth_mm"]*.5-center.dot(axial))
        r=(source["wide_bore_mm"]+item["od_mm"])/4
        correct=not shape.isInside(mid+outward*r,1e-6,True) and shape.isInside(mid-outward*r,1e-6,True)
        read("outward opening",1,int(correct),0,"boolean")
    else:
        for k in ("arc midpoint radius","nose radius","slot width","outward opening"):
            read(k,source["slot_width_mm"] if k=="slot width" else 1.,None)
    return readings

