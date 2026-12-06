"""Measure a source-selected pressed rib on a reopened bridge plate."""
import math


def measure_forming_station(shape,plate,entry,choice,index=1):
    """Check the selected station hypothesis against the B-rep, in millimetres."""
    import FreeCAD as App
    rib=entry["options"][choice]
    p,q=(App.Vector(*a) for a in rib["ends_xyz"])
    axial=q-p
    length=axial.Length
    nx,nz=plate["normal_xz"]
    outward=App.Vector(nx,0,nz)*rib["side"]
    if length<=1.e-8 or outward.Length<=1.e-8 or rib["side"] not in (-1,1):
        raise ValueError("压筋端点或板面法向退化。")
    axial=axial/length
    outward=outward/outward.Length
    lateral=axial.cross(outward)
    if abs(axial.dot(outward))>.005:
        raise ValueError("压筋长向未配准到板面。")
    lateral=lateral/lateral.Length
    radius,height,width=(float(rib[k]) for k in ("radius_mm","rise_mm","width_mm"))
    gauge=float(plate["thickness_mm"])
    if not (0<height<radius and width>0 and gauge>0):
        raise ValueError("原图压筋半径、弦高或板厚无效。")
    base=p+outward*(gauge/2)
    axis_target=base+outward*(height-radius)
    # First identify the convex cylindrical surface of the rib. An axis and a
    # radius alone also describe an inside fillet or a cut of the same size.
    cylinders=[]
    for face in shape.Faces:
        surface=face.Surface
        if surface.TypeId!="Part::GeomCylinder" or abs(surface.Axis.dot(axial))<.9999:
            continue
        delta=surface.Center-axis_target
        offset=delta.cross(axial).Length
        if offset>max(.35,width*.8) or abs(surface.Radius-radius)>max(.35,radius*.4):
            continue
        u0,u1,v0,v1=face.ParameterRange
        u,v=(u0+u1)/2,(v0+v1)/2
        ray=face.valueAt(u,v)-surface.Center
        ray=ray-surface.Axis*ray.dot(surface.Axis)
        if face.normalAt(u,v).dot(ray)<=0:
            continue
        extents=[(vertex.Point-p).dot(axial) for vertex in face.Vertexes]
        if not extents or max(extents)<-.1 or min(extents)>length+.1:
            continue
        cylinders.append((offset+abs(surface.Radius-radius),surface,extents))

    rows=[]
    def record(name,expected,measured,unit,tolerance):
        rows.append(dict(field=f"forming_{index}_{name}",expected=round(expected,6),
                         measured=round(measured,6) if measured is not None else None,unit=unit,
                         passed=measured is not None and abs(measured-expected)<=tolerance))
    station=actual_radius=actual_height=actual_width=first=last=None
    if cylinders:
        _,surface,_=min(cylinders,key=lambda row:row[0])
        delta=surface.Center-axis_target
        station=abs(delta.dot(lateral))
        actual_radius=surface.Radius
        actual_height=(surface.Center-base).dot(outward)+actual_radius
        if 0<actual_height<2*actual_radius:
            actual_width=2*math.sqrt(actual_height*(2*actual_radius-actual_height))
        # STEP occasionally splits one cylinder along a seam. Vertices on all
        # coaxial pieces give its actual straight length, separately from its caps.
        ends=[e for _,s,span in cylinders if abs(s.Radius-actual_radius)<1.e-4 and
              (s.Center-surface.Center).cross(axial).Length<1.e-4 for e in span]
        first,last=min(ends),max(ends)
    record("station_offset",0.,station,"mm",.12)
    record("convex_radius",radius,actual_radius,"mm",.12)
    record("crown_rise",height,actual_height,"mm",.12)
    record("crown_chord",width,actual_width,"mm",.2)
    record("straight_start",0.,first,"mm",.2)
    record("straight_end",length,last,"mm",.2)

    # Material, independently of the surface classification. All probes are in
    # the local plate basis, so translating or flipping the sheet does not change
    # the check. Use interior points to avoid counting a tangent or an edge.
    def inside(point):
        return int(shape.isInside(point,1.e-6,False))
    stations=[p+axial*(length*f) for f in (.05,.25,.5,.75,.95)]
    crown_level=gauge/2+.45*height
    chord_at_level=math.sqrt(.55*height*(2*radius-.55*height))
    cap_inside=[p-axial*(.65*chord_at_level),q+axial*(.65*chord_at_level)]
    cap_outside=[p-axial*(1.18*chord_at_level),q+axial*(1.18*chord_at_level)]
    record("raised_material",7,sum(inside(a+outward*crown_level) for a in [*stations,*cap_inside]),"samples",0)
    record("outside_round_ends",0,sum(inside(a+outward*crown_level) for a in cap_outside),"samples",0)
    mid=stations[2]+outward*crown_level
    record("across_crown",2,sum(inside(mid+lateral*(s*.68*chord_at_level)) for s in (-1,1)),"samples",0)
    # The accepted representation retains sheet material underneath the crown.
    # This tests that explicit modeling assumption, independently of the rise.
    record("plate_material",15,sum(inside(a+outward*(gauge*depth)) for a in stations
                                  for depth in (-.38,0.,.38)),"samples",0)
    return rows
