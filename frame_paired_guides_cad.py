"""Build a joined dual-channel cable guide from its two native open-profile sections."""
import FreeCAD as App
import Part


def _basis(item):
    x,z=item["axis_xz"]
    u,v=item["axis_foot_xz"]
    return App.Vector(u,0,v),App.Vector(x,0,z),App.Vector(-z,0,x)


def _outer_tool(host,station,axis,span,direction):
    """Fill the measured *exterior* of a straight host. Boolean cuts against
    hollow shells can otherwise lose just one of two shallow contact patches."""
    from frame_profile_extrusions_cad import _curve_gap
    size=2*host.BoundBox.DiagonalLength+2
    def ring(p):
        plane=Part.makePlane(size,size,p,axis);plane.translate(p-plane.BoundBox.Center)
        section=host.section(plane)
        closed=[]
        for edges in Part.sortEdges(section.Edges):
            w=Part.Wire(edges)
            if w.isClosed() and w.isValid():
                closed.append(w)
        if not closed:
            raise ValueError("导线座局部宿主横剖无法确定闭合外环。")
        return max(closed,key=lambda w:Part.Face(w).Area)
    base=ring(station)
    for delta in (-span/2,span/2):
        other=ring(station+axis*delta);other.translate(-axis*delta)
        if _curve_gap(base,other)>.04:
            raise ValueError("导线座站位内的宿主截面发生变化，请复查沿程贴合。")
    # Ten microns on the hidden seat prevent coincident-shell boolean noise;
    # the readback still requires actual clearance below 0.1 mm.
    face=Part.Face(base)
    face.translate(-axis*(span/2+.5)+direction*.01)
    return face.extrude(axis*(span+1.))


def make_paired_guide(item,support):
    foot,axis,normal=_basis(item)
    da=axis*item["axial_sign"]
    rear=foot-da*(item["length_mm"]/2)
    y=App.Vector(0,1,0)
    def p(t,u,v):
        return rear+da*t+y*u+normal*v
    def section(name,station):
        curves=[]
        for e in item[name]:
            a,b=p(station,*e["start"]),p(station,*e["end"])
            curves.append(Part.Arc(a,p(station,*e["mid"]),b).toShape() if "mid" in e else Part.makeLine(a,b))
        face=Part.Face(Part.Wire(curves))
        if not face.isValid() or face.Area<=0:
            raise ValueError("双通道走线座端视材料边界不闭合。")
        return face
    step,end=item["wide_depth_mm"],item["length_mm"]
    back=section("back_wire",0).extrude(da*step)
    tip=section("tip_wire",step).extrude(da*(end-step))
    # The elevation measures a rounded convergence to the small end. Cut both
    # sides with the two measured arcs extruded over the width of the end view.
    mid=item["normal_center_mm"]
    t,r=item["outer_arc_mid"]
    outer=item["od_mm"]/2
    tip_r=item["tip_radius_mm"]
    span=max(abs(e[k][0]) for e in item["tip_wire"] for k in e)+2.
    corners=[p(step,-span,mid-outer),p(end,-span,mid-tip_r),p(end,-span,mid+tip_r),p(step,-span,mid+outer)]
    a,b,c,d=corners
    contour=Part.Wire([Part.Arc(a,p(t,-span,mid-r),b).toShape(),Part.makeLine(b,c),
                       Part.Arc(c,p(t,-span,mid+r),d).toShape(),Part.makeLine(d,a)])
    nose=tip.common(Part.Face(contour).extrude(y*(2*span)))
    shape=back.fuse(nose).removeSplitter()
    if len(shape.Solids)!=1 or not shape.isValid():
        raise ValueError("双通道走线座两端无法形成连通实体。")
    overlap=sum(s.Volume for s in shape.common(support).Solids)
    if overlap>.001:
        tool=_outer_tool(support,foot,axis,item["length_mm"],normal*(1 if mid>0 else -1))
        fitted=shape.cut(tool).removeSplitter()
        if (overlap>.05*shape.Volume or len(fitted.Solids)!=1 or not fitted.isValid()
                or sum(s.Volume for s in fitted.common(support).Solids)>.001):
            raise ValueError("双通道走线座与宿主管干涉超出局部贴面范围，请复查截面配准。")
        shape=fitted
    gap=shape.distToShape(support)[0]
    if gap>.1:
        raise ValueError(f"实测双通道外形距所选宿主管 {gap:.3f} mm，请核对截面与安装站位。")
    return shape


def measure_paired_guide(shape,item,host,label):
    foot,axis,normal=_basis(item)
    da=axis*item["axial_sign"]
    rear=foot-da*(item["length_mm"]/2)
    checks=[]
    def record(name,target,actual,tol=.08):
        checks.append(dict(field=label+" "+name,unit="mm",expected=round(target,5),
                           measured=None if actual is None else round(actual,5),passed=actual is not None and abs(actual-target)<=tol))
    stations=[(v.Point-rear).dot(da) for v in shape.Vertexes]
    record("length",item["length_mm"],max(stations)-min(stations))
    if host is not None:
        record("host gap",0.,shape.distToShape(host)[0],.1)
        collision=sum(s.Volume for s in shape.common(host).Solids)
        checks.append(dict(field=label+" host intersection",unit="mm3",expected=0.,measured=round(collision,5),
                           passed=collision<=.001))
    for index,(offset,height) in enumerate(item["channel_centers"],1):
        loc=rear+App.Vector(0,offset,0)+normal*height
        for tag,diam,station in (("counterbore",item["wide_bore_mm"],0.),("bore",item["hole_mm"],item["wide_depth_mm"])):
            hits=[]
            for face in shape.Faces:
                surf=face.Surface
                if surf.TypeId!="Part::GeomCylinder" or abs(surf.Axis.dot(da))<.99999:
                    continue
                d=surf.Center-loc
                if (d-da*d.dot(da)).Length>.04 or abs(2*surf.Radius-diam)>.08:
                    continue
                hits.append((2*surf.Radius,min((v.Point-rear).dot(da) for v in face.Vertexes)))
            best=min(hits,key=lambda q:abs(q[1]-station),default=(None,None))
            record(f"channel {index} {tag}",diam,best[0])
            record(f"channel {index} {tag} station",station,best[1])
    return checks


def audit_paired_guide(item,objects):
    """Use the projected station and both cylindrical axes, independent of labels."""
    foot,axis,normal=_basis(item)
    centers=[foot+App.Vector(0,u,0)+normal*v for u,v in item["channel_centers"]]
    candidates=[]
    for obj in objects:
        box=App.BoundBox(obj.Shape.BoundBox);box.enlarge(.2)
        if not all(box.isInside(p) for p in centers):
            continue
        rows=measure_paired_guide(obj.Shape,item,None,obj.Label)
        if any(row["passed"] for row in rows if "counterbore" in row["field"] and "station" not in row["field"]):
            candidates.append((obj.Label,rows))
    if not candidates:
        return "missing",{"expected_center_xz_mm":item["center_xz"]}
    if len(candidates)!=1:
        return "unresolved",{"candidate_count":len(candidates)}
    name,rows=candidates[0]
    return ("matched" if all(row["passed"] for row in rows) else "mismatch"),{"component":name,"checks":rows}
