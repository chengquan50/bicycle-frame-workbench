"""Build and measure the visible envelope of a side-registered double-eye spring unit."""
import math

import FreeCAD as App
import Part


def _axes(item):
    a,b=[App.Vector(e["xz"][0],0,e["xz"][1]) for e in item["eyes"]]
    axis=(b-a)/(b-a).Length
    normal=App.Vector(-axis.z,0,axis.x)
    return a,axis,normal


def _spring_path(item):
    o,t,n=_axes(item)
    wire=item["spring_wire_radius_mm"]
    left,right=item["collars"]
    stations=list(item["spring_stations"])
    # A half-turn is registered to every alternating wire section. Continue the
    # winding to the two measured retaining seats, then face off at each seat.
    sign=1 if stations[0][1]>0 else -1
    samples=[(s,abs(h),i*math.pi) for i,(s,h) in enumerate(stations)]
    for i,stop in ((0,left["end"]-wire),(-1,right["start"]+wire)):
        here=samples[i]
        neighbor=samples[1 if i==0 else -2]
        if (i==0 and stop>=here[0]) or (i==-1 and stop<=here[0]):
            raise ValueError("弹簧外圈站位与轴向挡肩的先后顺序不符。")
        angle=here[2]+(stop-here[0])*(neighbor[2]-here[2])/(neighbor[0]-here[0])
        sample=(stop,here[1],angle)
        if i==0:
            samples.insert(0,sample)
        else:
            samples.append(sample)
    ys=App.Vector(0,1,0)
    points=[]
    for first,last in zip(samples,samples[1:]):
        steps=max(2,math.ceil((last[2]-first[2])/(math.pi/6)))
        for j in range(steps):
            f=j/steps
            x,r,angle=[a+(b-a)*f for a,b in zip(first,last)]
            points.append(o+t*x+n*(sign*r*math.cos(angle))+ys*(r*math.sin(angle)))
    x,r,angle=samples[-1]
    points.append(o+t*x+n*(sign*r*math.cos(angle))+ys*(r*math.sin(angle)))
    curve=Part.BSplineCurve()
    curve.interpolate(points)
    start=curve.FirstParameter
    circle=Part.makeCircle(wire,curve.value(start),curve.tangent(start)[0])
    spring=Part.Wire([curve.toShape()]).makePipeShell([Part.Wire([circle])],True,True)
    span=right["start"]-left["end"]
    guard=Part.makeCylinder(max(abs(s[1]) for s in stations)+wire*3,span,o+t*left["end"],t)
    return spring.common(guard).removeSplitter()


def make_eye_link(item):
    o,t,_n=_axes(item)
    transverse=App.Vector(0,1,0)
    length=item["eye_distance_mm"]; eyes=item["eyes"]
    left,right=item["collars"]
    def cylinder(x0,x1,r):
        return Part.makeCylinder(r,x1-x0,o+t*x0,t)
    bands=item["body_bands"]
    pieces=[cylinder(b["start"],b["end"],b["radius"]) for b in [*bands,left,right]]
    # The two axial transitions are only externally constrained in side view.
    pieces.append(cylinder(eyes[0]["outer_radius"]*.65,left["start"],min(eyes[0]["outer_radius"],eyes[0]["width"]/2)))
    start=bands[-1]["end"]; stop=length-.65*eyes[1]["outer_radius"]
    if stop>start:
        first,second=bands[-1]["radius"],eyes[1]["outer_radius"]*.85
        pieces.append(Part.makeCone(first,second,stop-start,o+t*start,t) if abs(first-second)>1e-6
                      else cylinder(start,stop,first))
    holes=[]
    for s,eye in zip((0,length),eyes):
        center=o+t*s; w=eye["width"]; outer=eye["outer_radius"]
        pieces.append(Part.makeCylinder(outer,w,center-transverse*(w/2),transverse))
        depth=2*max(w,outer*2,max(b["radius"] for b in bands))+4
        holes.append(Part.makeCylinder(eye["bore_radius"],depth,center-transverse*(depth/2),transverse))
    body=pieces[0].multiFuse(pieces[1:]).cut(Part.makeCompound(holes)).removeSplitter()
    spring=_spring_path(item)
    if not all(shape.isValid() and len(shape.Solids)==1 and shape.Volume>0 for shape in (body,spring)):
        raise ValueError("双孔眼外壳或弹簧未构成一个有效实体，请重新核对肩线、两端眼及每圈原图截面。")
    return body.Solids[0],spring.Solids[0]


def measure_eye_link(body,spring,item,index):
    o,t,n=_axes(item); side=App.Vector(0,1,0)
    checks=[]
    def record(field,expected,value,tol=.06):
        checks.append(dict(field=f"eye_link_{index}_{field}",expected=round(expected,5),
                           measured=round(value,5) if value is not None else None,unit="mm",
                           passed=value is not None and abs(value-expected)<=tol))
    # Detect cylindrical faces coaxial with a measured bore in the reopened STEP.
    faces=[f for f in body.Faces if f.Surface.TypeId=="Part::GeomCylinder"]
    centers=[]
    for i,(s,eye) in enumerate(zip((0,item["eye_distance_mm"]),item["eyes"]),1):
        origin=o+t*s
        found=[f for f in faces if abs(f.Surface.Axis.dot(side))>.9999 and
               ((f.Surface.Center-origin)-side*(f.Surface.Center-origin).dot(side)).Length<.05 and
               abs(f.Surface.Radius-eye["bore_radius"])<.25]
        ys=[v.Point.y for f in found for v in f.Vertexes]
        record(f"eye_{i}_bore",2*eye["bore_radius"],2*found[0].Surface.Radius if found else None)
        record(f"eye_{i}_width",eye["width"],max(ys)-min(ys) if ys else None)
        if found:
            c=found[0].Surface.Center
            centers.append(c-side*c.y)
    record("centers",item["eye_distance_mm"],(centers[1]-centers[0]).Length if len(centers)==2 else None)
    for i,band in enumerate(item["body_bands"],1):
        mid=(band["start"]+band["end"])/2
        found=[f for f in faces if abs(f.Surface.Axis.dot(t))>.9999 and
               abs(f.Surface.Radius-band["radius"])<.1 and
               min((v.Point-o).dot(t) for v in f.Vertexes)-.05<=mid<=max((v.Point-o).dot(t) for v in f.Vertexes)+.05]
        record(f"band_{i}_diameter",band["radius"]*2,found[0].Surface.Radius*2 if found else None)
    wire=item["spring_wire_radius_mm"]
    # At each physical wire center marked on the source sheet the coil must
    # have material. The center turns lie in Y=0. Probe the radial wire chord.
    for i,(s,h) in enumerate(item["spring_stations"],1):
        c=o+t*s+n*h
        line=Part.makeLine(c-n*wire*1.7,c+n*wire*1.7)
        edges=spring.common(line).Edges
        record(f"wire_chord_{i}",wire*2,sum(e.Length for e in edges) if edges else None,.18)
    record("seat_contact",0,body.distToShape(spring)[0],.05)
    return checks


def audit_projected_eye_links(dxf, side, objects):
    """Find the two source eye bores in any exported solid, including renamed parts."""
    from frame_eye_links import eye_link_candidates, resolve_eye_links
    candidates=eye_link_candidates(dxf,side)
    if not candidates:
        return []
    cylinders=[]
    for obj in objects:
        for face in obj.Shape.Faces:
            surface=face.Surface
            if surface.TypeId=="Part::GeomCylinder" and abs(surface.Axis.y)>.9999:
                cylinders.append((obj.Label,face,surface))
    checks=[]
    for card in candidates:
        item,=resolve_eye_links(dxf,side,[card["proposal"]])
        for i,eye in enumerate(item["eyes"],1):
            x,z=eye["xz"]
            radius=eye["bore_radius"]
            measured=[]
            for label,face,surface in cylinders:
                if math.hypot(surface.Center.x-x,surface.Center.z-z)>.12 or abs(surface.Radius-radius)>.1:
                    continue
                u1,u2,v1,v2=face.ParameterRange
                point=face.valueAt((u1+u2)/2,(v1+v2)/2)
                radial=point-surface.Center
                radial.y=0
                if face.normalAt((u1+u2)/2,(v1+v2)/2).dot(radial)>=0:
                    continue
                low,high=face.BoundBox.YMin,face.BoundBox.YMax
                measured.append({"part":label,"diameter_mm":round(2*surface.Radius,4),
                                 "width_mm":round(high-low,4),"y_interval_mm":[round(low,4),round(high,4)]})
            # A kernel may split a bore at the angular seam. Accept its measured axial span once.
            matched=any(abs(row["width_mm"]-eye["width"])<=.15 for row in measured)
            status="matched" if matched else "mismatch" if measured else "missing"
            checks.append({"id":f"spring-eye-{item['insert']}-{i}","label":f"弹簧组件第{i}安装眼",
                           "status":status,"handles":card["handles"]+eye["refs"],
                           "expected":{"center_xz_mm":[round(x,4),round(z,4)],"diameter_mm":2*radius,"width_mm":eye["width"]},
                           "measured":{"cylindrical_bores":measured},
                           "reason":{"missing":"已检查全部实体，原图孔心及孔径处没有相符的横向内圆柱面。",
                                     "mismatch":"原图孔位有对应的内圆柱面，轴向跨度仍待核对。",
                                     "matched":"原图孔心、孔径和眼宽与 STEP 重新量得的内圆柱面吻合。"}[status],
                           "repair_refs":card["proposal"],"next_action":"按 eye_link 方法页复查两个眼、弹簧及宿主耳板。"})
    return checks
