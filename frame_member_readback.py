"""Compare the interior of signed main tube routes with sections of the reopened STEP."""
import math


def _direction(a, b):
    dx, dy = b[0]-a[0], b[1]-a[1]
    length = math.hypot(dx, dy)
    return (dx/length, dy/length) if length else (0., 0.)


def _dot(a, b):
    return a[0]*b[0]+a[1]*b[1]


class FinishedTubeEnds:
    """Identify a drawn end face with two terminating walls, optionally joined by fillets."""

    def __init__(self, path, bounds=None):
        from frame_agent_evidence import drawing_snapshot
        from frame_choice_tools import _is_visible_edge
        scan, rows = drawing_snapshot(path)
        self.rows = []
        for r in rows if scan.get("complete_scan") else ():
            if r["type"] not in ("LINE","ARC","LWPOLYLINE","POLYLINE") or "start_xy" not in r or not _is_visible_edge(r):
                continue
            a, b = r["start_xy"], r["end_xy"]
            if bounds and not all(bounds[0] <= x <= bounds[2] and bounds[1] <= y <= bounds[3] for x,y in (a,b)):
                continue
            self.rows.append(r)

    def match(self, point, toward, diameter):
        """Native drawing coordinates. 'toward' points from this face into proposed tube."""
        along = _direction(point,toward)
        tol = max(1e-8,.008*diameter)
        if along == (0.,0.) or diameter <= 0:
            return None
        choices = []
        for cap in self.rows:
            a,b = cap["start_xy"],cap["end_xy"]
            if "cos_axis_xy" in cap or math.dist(point,[(x+y)/2 for x,y in zip(a,b)]) > tol:
                continue
            if not .55*diameter <= math.dist(a,b) <= 1.5*diameter:
                continue
            sides = []
            local = [r for r in self.rows if r.get("insert_path")==cap.get("insert_path") and
                     r.get("effective_layer")==cap.get("effective_layer") and r is not cap]
            for tip in (a,b):
                options = [(tip,[])]
                for r in local:
                    if "cos_axis_xy" not in r or math.hypot(*r["cos_axis_xy"])>.18*diameter:
                        continue
                    ends = sorted((r["start_xy"],r["end_xy"]),key=lambda p:math.dist(p,tip))
                    if math.dist(ends[0],tip) <= tol:
                        options.append((ends[1],[r["handle"]]))
                walls = []
                for p,fillet in options:
                    for r in local:
                        if "cos_axis_xy" in r:
                            continue
                        ends = sorted((r["start_xy"],r["end_xy"]),key=lambda q:math.dist(q,p))
                        if math.dist(ends[0],p)>tol or math.dist(*ends)<diameter*.6:
                            continue
                        direction = _direction(*ends)
                        if abs(_dot(along,direction))>.90:
                            walls.append((direction,[*fillet,r["handle"]],p))
                sides.append(walls)
            # More than one continuation at the same end can be a shoulder, or a
            # second view overlaid on the first. Keep only a unique interpretation.
            if any(len(side)!=1 for side in sides):
                continue
            (d1,refs1,p1),(d2,refs2,p2) = (side[0] for side in sides)
            if _dot(d1,d2)<.998 or refs1[-1]==refs2[-1]:
                continue
            normal = (-d1[1],d1[0])
            transverse = abs(_dot((p2[0]-p1[0],p2[1]-p1[1]),normal))
            if abs(transverse-diameter)>2*tol:
                continue
            choices.append(dict(cap=cap["handle"], occurrence=cap.get("occurrence",0),
                                walls=[refs1[-1],refs2[-1]], fillets=refs1[:-1]+refs2[:-1],
                              walls_face_proposed_span=bool(_dot(d1,along)>0)))
        return choices[0] if len(choices)==1 else None


def _stations(path):
    edges = [(a, b, math.dist(a,b)) for a,b in zip(path,path[1:]) if math.dist(a,b)>1e-5]
    total = sum(length for a,b,length in edges)
    for fraction in (.25,.5,.75):
        remaining = fraction*total
        for a,b,length in edges:
            if remaining <= length:
                dx,dz = ((q-p)/length for p,q in zip(a,b))
                yield fraction,(a[0]+remaining*dx,a[1]+remaining*dz),(dx,dz),min(fraction,1-fraction)*total
                break
            remaining -= length


def audit_member_sections(plan, objects):
    import FreeCAD as App
    import Part
    shapes = {obj.Label:obj.Shape for obj in objects}
    decision = plan["model_decision"]
    selected = {row["name"]:row for row in decision["proposal"].get("members",[])}
    profiles = {row["member_index"] for row in plan.get("drawn_tube_sections",[])}
    checks = []
    for index,member in enumerate(plan["side"]["members"],1):
        signed = selected.get(member["name"],{})
        segments = signed.get("segments",[])
        if (member["role"] not in ("main","brace") or index in profiles or not segments
                or not all(row.get("kind") in ("centerline","paired_contours") for row in segments)):
            continue
        width,height = member["width_mm"],member["height_mm"]
        tolerance = max(1.,.025*max(width,height))
        label = f"{index:02d} {member['name']}"
        shape = shapes.get(label)
        measurements = []
        for fraction,(x,z),(dx,dz),clearance in _stations(member["path"]):
            if clearance <= max(width,height):
                continue
            center = App.Vector(x,0,z)
            along = App.Vector(dx,0,dz)
            station = {"fraction":fraction,"center_xz_mm":[round(x,3),round(z,3)]}
            measurements.append(station)
            if shape is None:
                station["status"] = "missing"
                continue
            try:
                faces = [Part.Face(wire) for wire in shape.slice(along,along.dot(center))
                         if wire.isClosed() and wire.isValid()]
                if len(faces)!=2:
                    station.update(status="unresolved" if faces else "missing",closed_loops=len(faces))
                    continue
                outer,inner = sorted(faces,key=lambda face:face.Area,reverse=True)
                offset = max((face.CenterOfMass-center).Length for face in (outer,inner))
                span = outer.BoundBox.YLength
                station.update(status="matched" if max(offset,abs(span-width))<=tolerance else "mismatch",
                               center_offset_mm=round(offset,3),transverse_width_mm=round(span,3))
            except (Part.OCCError,RuntimeError,ValueError):
                station["status"] = "unresolved"
        statuses = {item["status"] for item in measurements}
        status = next((s for s in ("missing","mismatch","unresolved","matched") if s in statuses),"unresolved")
        checks.append({"id":f"member-section-{index}","label":member["name"]+" 管身实切",
                       "handles":member.get("handles",[]),"status":status,
                       "reason":"在已选原图轴线或双壁的管身站位，核对 STEP 内外环中心及横向宽度。"
                                if measurements else "管身太短，无法避开接头取得独立截面。",
                       "measured":{"stations":measurements,"expected_width_mm":width,"tolerance_mm":tolerance}})
    return checks
