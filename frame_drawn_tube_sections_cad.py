"""Build and inspect a hollow straight member from its placed source cross-section."""
import math

import FreeCAD as App
import Part

from frame_profile_extrusions_cad import _curve_gap


def _axes(a,b):
    direction=b-a
    if direction.Length<=1.e-5:raise ValueError("管件轴线两端重合。")
    direction.normalize()
    if abs(direction.y)>1.e-6:raise ValueError("真形恒截面管需要已在中面配准的直轴。")
    up=direction.cross(App.Vector(0,1,0))
    if up.z<0 or (abs(up.z)<1.e-8 and up.x<0):up=-up
    return direction,up


def _section(at,up,spec,wall):
    width_dir=App.Vector(0,1,0)
    def point(uv):return at+width_dir*uv[0]+up*uv[1]
    edges=[]
    for e in spec["edges_uv"]:
        a,b=point(e["start"]),point(e["end"])
        edges.append(Part.Arc(a,point(e["mid"]),b).toShape() if "mid" in e else Part.makeLine(a,b))
    try:
        outer=Part.Wire(edges);face=Part.Face(outer)
        if not(outer.isClosed() and face.isValid() and face.Area>0):raise ValueError("外截面须为无自交的有效闭环。")
        if not wall or wall<=0:raise ValueError("图示截面管材缺少壁厚。")
        offset=outer.makeOffset2D(-wall,join=2)
        if len(offset.Wires)!=1:raise ValueError("指定壁厚的内偏移出现断裂或多环。")
        inner=offset.Wires[0]
        inside=Part.Face(inner)
        if not (inside.isValid() and inner.isClosed() and 0<inside.Area<face.Area
                and math.isclose(inside.common(face).Area,inside.Area,abs_tol=1.e-5,rel_tol=1.e-8)
                and outer.distToShape(inner)[0]>1.e-5):
            raise ValueError("内偏移越出截面或材料厚度不足。")
        return outer,inner
    except (Part.OCCError,RuntimeError) as err:
        raise ValueError("截面未形成有效等厚内外壁："+str(err)) from err


def make_drawn_tube(path,spec,wall):
    a,b=path[0],path[-1]
    direction,up=_axes(a,b)
    if any((p-a-direction*(p-a).dot(direction)).Length>.02 for p in path):
        raise ValueError("沿弯曲路线的局部截面方位尚未注册，不能使用直管构造。")
    ow,iw=_section(a,up,spec,wall)
    outer=Part.Face(ow).extrude(b-a)
    body=outer.cut(Part.Face(iw).extrude(b-a))
    if not(body.isValid() and len(body.Solids)==1 and body.Volume>0):
        raise ValueError("图示截面无法生成单一有内壁的有效管件。")
    return body,outer


def _axis_points(spec):
    return [App.Vector(q[0],0,q[1]) for q in spec["path_xz"]]


def measure_drawn_section(shape,spec,index):
    """Cut the STEP body at two interior stations; compare both loops in their absolute frame."""
    a,b=_axis_points(spec);direction,up=_axes(a,b)
    metrics=[]
    for pct in (35,65):
        center=a+(b-a)*(pct/100)
        expected=_section(center,up,spec,spec.get("wall_mm"))
        wires=[w for w in shape.slice(direction,center.dot(direction)) if w.isClosed() and w.isValid()]
        wires.sort(key=lambda w:Part.Face(w).Area,reverse=True)
        prefix=f"section_{index}_{pct}pct_"
        metrics.append({"field":prefix+"closed_loops","expected":2,"measured":len(wires),"unit":"count",
                        "passed":len(wires)==2})
        for j,part in enumerate(("outer","inner")):
            gap=_curve_gap(expected[j],wires[j]) if j<len(wires) else None
            metrics.append({"field":prefix+part+"_boundary_gap","expected":0,
                            "measured":round(gap,6) if gap is not None else None,"unit":"mm","tolerance":.12,
                            "passed":gap is not None and gap<=.12})
    return metrics


def audit_drawn_sections(dxf,side,proposals,objects,sections=None):
    """Re-resolve the original curves; locate the corresponding STEP solid without using its label."""
    from frame_drawn_tube_sections import resolve_drawn_sections
    checks=[]
    for idx,p in enumerate(proposals,1):
        check={"id":f"section-{idx}","label":"图示管截面 "+p["member"],"handles":[]}
        checks.append(check)
        try:
            spec,=resolve_drawn_sections(dxf,side,[p],sections)
            check.update(handles=spec["handles"],source_refs=spec["source_refs"])
            a,b=_axis_points(spec)
            stations=[a+(b-a)*f for f in (.35,.65)]
            outcomes=[]
            for obj in objects:
                for solid in obj.Shape.Solids:
                    # A straight source tube's centerline must lie within its three-dimensional
                    # component bounding box at both interior stations (even for a hollow shell).
                    if not all(solid.BoundBox.isInside(s) for s in stations):continue
                    values=measure_drawn_section(solid,spec,idx)
                    outcomes.append((all(m["passed"] for m in values),str(obj.Label),values))
            if not outcomes:
                check.update(status="missing",reason="STEP 中没有同时覆盖原图两个截面站位的实体。");continue
            matched=[k for k in outcomes if k[0]]
            best=next(iter(matched),min(outcomes,key=lambda k:sum(not m["passed"] for m in k[2])))
            status="matched" if len(matched)==1 else "unresolved" if len(matched)>1 else "mismatch"
            check.update(status=status,measured={"component":best[1],"checks":best[2],"matching_solids":len(matched)},
                         reason={"matched":"在两处原图轴向站位实切，外形与原图闭环相符，内形与名义壁厚偏移相符；安装手性仍为本次方案判断。",
                                 "unresolved":"多个实体同时符合两个测站的剖面，归属不唯一。",
                                 "mismatch":"实体截面与原图外轮廓或名义厚度下的内壁不符。"}[status])
        except (ValueError,RuntimeError,Part.OCCError) as err:
            check.update(status="unresolved",reason=f"无法配准或截取原图所选截面：{err}")
    return checks
