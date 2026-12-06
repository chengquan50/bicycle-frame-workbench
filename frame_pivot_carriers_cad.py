"""Build and independently inspect the registered two-axle carrier."""
import math
import FreeCAD as App
import Part

_Y=App.Vector(0,1,0)


def _point(xz,y=0):
    return App.Vector(xz[0],y,xz[1])


def _cylinder(xz,a,b,radius):
    return Part.makeCylinder(radius,abs(b-a),_point(xz,min(a,b)),_Y)


def sleeve_receiver(item):
    half=item["sleeve_width"]/2
    return _cylinder(item["target_xz"],-half,half,item["sleeve_od"]/2)


def _plate_face(item,y):
    edges=item["outline"]
    vertices=[(_point(e["start"],y)+_point(edges[i-1]["end"],y))*.5 for i,e in enumerate(edges)]
    curve=[]
    for i,e in enumerate(edges):
        a,b=vertices[i],vertices[(i+1)%len(vertices)]
        curve.append(Part.Arc(a,_point(e["mid"],y),b).toShape() if "mid" in e else Part.makeLine(a,b))
    w=Part.Wire(curve)
    if not w.isClosed() or not w.isValid():
        raise ValueError("枢轴耳板侧视轮廓无法闭合。")
    return Part.Face(w)


def carrier_receivers(item):
    """Keep the flanges and both through-openings clear where a tube meets this assembly."""
    flange=max(b["end"] for b in item["bushes"])
    cutters=[_cylinder(item["target_xz"],-flange,flange,item["sleeve_od"]/2)]
    for plate in item["plates"]:
        a,c=[plate["sign"]*plate[k] for k in ("start","end")]
        cutters.append(_plate_face(item,a).extrude(_Y*(c-a)))
    return cutters


def make_carrier(item):
    center=item["target_xz"];bb=item["bb_xz"]; half=item["sleeve_width"]/2
    sleeve=sleeve_receiver(item).cut(_cylinder(center,-half-1,half+1,item["sleeve_id"]/2))
    parts={"sleeve":sleeve}
    for bush,plate in zip(item["bushes"],item["plates"]):
        sign=bush["sign"];suffix="positive" if sign>0 else "negative"
        a,b,c=[sign*bush[k] for k in ("shaft_start","flange_start","end")]
        raw=_cylinder(center,a,b,bush["shaft_radius"]).fuse(_cylinder(center,b,c,bush["flange_radius"]))
        parts["bush "+suffix]=raw.cut(_cylinder(center,min(a,c)-1,max(a,c)+1,bush["bore_radius"])).removeSplitter()
        a,b,c=[sign*plate[k] for k in ("start","shoulder","end")]
        raw=_plate_face(item,a).extrude(_Y*(c-a))
        holes=[_cylinder(bb,min(a,c)-1,max(a,c)+1,item["bb_clearance_mm"]/2),
               _cylinder(center,min(a,c)-1,max(a,c)+1,plate["bore_radius"]),
               _cylinder(center,b,c+sign,plate["recess_radius"])]
        for hole in holes:
            raw=raw.cut(hole)
        parts["plate "+suffix]=raw
    for key,body in parts.items():
        if len(body.Solids)!=1 or not body.isValid() or body.Volume<=0:
            raise ValueError("枢轴套/耳板实体失效："+key)
        parts[key]=body.Solids[0]
    return parts


def measure_carrier(parts,item,index):
    checks=[]
    def rec(field,expected,value):
        checks.append(dict(field=f"pivot_carrier_{index}_{field}",expected=round(expected,5),unit="mm",
                           measured=None if value is None else round(value,5),passed=value is not None and abs(value-expected)<.05))
    def cylinder_check(label,shape,at,radius,ys):
        o=_point(at)
        cyl=[f for f in shape.Faces if f.Surface.TypeId=="Part::GeomCylinder" and abs(f.Surface.Axis.dot(_Y))>.99995
             and abs(f.Surface.Radius-radius)<.08 and ((f.Surface.Center-o)-_Y*(f.Surface.Center-o).y).Length<.1]
        v=[v.Point.y for f in cyl for v in f.Vertexes]
        rec(label+"_diameter",2*radius,2*cyl[0].Surface.Radius if cyl else None)
        rec(label+"_transverse_start",min(ys),min(v) if v else None)
        rec(label+"_transverse_end",max(ys),max(v) if v else None)
        return cyl[0].Surface.Center if cyl else None
    p=item["target_xz"]; bb=item["bb_xz"]
    hs=item["sleeve_width"]/2
    center=cylinder_check("sleeve_outer",parts["sleeve"],p,item["sleeve_od"]/2,[-hs,hs])
    cylinder_check("sleeve_inner",parts["sleeve"],p,item["sleeve_id"]/2,[-hs,hs])
    for bush,plate in zip(item["bushes"],item["plates"]):
        sign=bush["sign"];suffix="positive" if sign>0 else "negative"
        a,b,c=[sign*bush[k] for k in ("shaft_start","flange_start","end")]
        sleeve=parts["bush "+suffix];metal=parts["plate "+suffix]
        for name,r,interval in (("stem",bush["shaft_radius"],(a,b)),("flange",bush["flange_radius"],(b,c)),
                                ("bore",bush["bore_radius"],(a,c))):
            cylinder_check(suffix+"_bush_"+name,sleeve,p,r,interval)
        a,b,c=[sign*plate[k] for k in ("start","shoulder","end")]
        base=cylinder_check(suffix+"_datum_opening",metal,bb,item["bb_clearance_mm"]/2,(a,c))
        cylinder_check(suffix+"_pivot_opening",metal,p,plate["bore_radius"],(a,b))
        cylinder_check(suffix+"_outer_recess",metal,p,plate["recess_radius"],(b,c))
        rec(suffix+"_center_distance",item["center_distance_mm"],
            math.hypot(center.x-base.x,center.z-base.z) if center and base else None)
        at=min(a,c)
        samples=[_point(e.get("mid",e["start"]),at) for e in item["outline"]]
        rec(suffix+"_outline_gap",0.,max(metal.distToShape(Part.Vertex(s))[0] for s in samples))
    return checks


def measure_carrier_interfaces(assembly,parts,plan,item,index):
    """Test for solid material inside a bore or an adjacent plate on the imported assembly."""
    bb=item["bb_xz"];p=item["target_xz"]
    bb_half=item["bb_width_mm"]/2
    end=max(plate["end"] for plate in item["plates"])
    # Keep probes just clear of the nominal circular faces (STEP kernel tolerance).
    bb_id=plan["sections"]["values"]["bb_id"]
    if isinstance(bb_id,dict):
        bb_id=bb_id["value"]
    probes={"bb_bore":_cylinder(bb,-bb_half,bb_half,bb_id/2-.015),
            "pivot_bore":_cylinder(p,-end,end,min(v["bore_radius"] for v in item["plates"])-.015)}
    obstacles=list(parts.values())
    measurements=[]
    for i,member in enumerate(plan["side"]["members"],1):
        name=f"{i:02d} {member['name']}"
        for key in ([name+" L",name+" R"] if member["role"] in ("chainstay","seatstay") else [name]):
            tube=assembly[key]
            def intersection_size(shapes):
                return sum(tube.common(shape).Volume for shape in shapes if tube.BoundBox.intersect(shape.BoundBox))
            values={probe:intersection_size([shape]) for probe,shape in probes.items()
                    if tube.BoundBox.intersect(shape.BoundBox)}
            if any(tube.BoundBox.intersect(shape.BoundBox) for shape in obstacles):
                values["carrier_overlap"]=intersection_size(obstacles)
            for field,value in values.items():
                measurements.append(dict(field=f"pivot_carrier_{index}_{key}_{field}",expected=0.,measured=round(value,5),
                                         unit="mm3",passed=value<.03))
    return measurements

