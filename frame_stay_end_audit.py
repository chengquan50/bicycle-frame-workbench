"""Measure hollow rear-stay tip sections in a reopened STEP, independently of construction."""


def _rings(shape, center, normal, across, up):
    import Part
    try:
        wires = shape.slice(normal, center.dot(normal))
    except Part.OCCError:
        return []
    rings = []
    for wire in wires:
        if not wire.isClosed():
            continue
        points = [p-center for edge in wire.Edges for p in edge.discretize(Number=49)]
        if not points:
            continue
        x = [p.dot(across) for p in points]
        y = [p.dot(up) for p in points]
        bounds = (min(x), min(y), max(x), max(y))
        u, v = (bounds[0]+bounds[2])/2, (bounds[1]+bounds[3])/2
        rings.append((bounds, center + across*u + up*v))
    return rings


def _cross_section(shape, center, direction, slope, hand, expected_height, guide_y):
    import FreeCAD as App
    normal = App.Vector(direction.x, slope, direction.z)
    normal.normalize()
    across = App.Vector(0, 1, 0) - normal*normal.y
    across.normalize()
    up = normal.cross(across)
    rings = _rings(shape, center, normal, across, up)
    candidates = []
    for bounds, p in rings:
        if p.y*hand <= 0 or abs((p-center).dot(up)) > max(2, expected_height*.35):
            continue
        holes = [b for b, _ in rings if (bounds[0] < b[0] and bounds[1] < b[1]
                                         and b[2] < bounds[2] and b[3] < bounds[3])]
        width, height = bounds[2]-bounds[0], bounds[3]-bounds[1]
        distance = abs(p.y-guide_y) + abs((p-center).dot(up))
        candidates.append((not holes, distance, -width*height, p, width, height, holes))
    if not candidates:
        return None
    _, _, _, point, width, height, holes = min(candidates, key=lambda r: r[:3])
    inner = max(holes, key=lambda b: (b[2]-b[0])*(b[3]-b[1]), default=None)
    return {"center": point, "width_mm": width, "height_mm": height, "ring_count": len(holes)+1,
            "inner_width_mm": inner[2]-inner[0] if inner else None,
            "inner_height_mm": inner[3]-inner[1] if inner else None}


def _member_readback(obj, end, direction, hand, stations):
    import FreeCAD as App
    # Move the end probe a reported distance inward; a cut on a planar end face is degenerate.
    probes = [dict(s) for s in stations]
    first, second = probes[:2]
    delta = min(1.25, .65*(second["distance_mm"]-first["distance_mm"]))
    fraction = delta/(second["distance_mm"]-first["distance_mm"])
    for field in ("width_mm", "height_mm", "lateral_mm"):
        if first.get(field) is not None and second.get(field) is not None:
            first[field] += (second[field]-first[field])*fraction
    first["distance_mm"] += delta
    coarse = []
    for s in probes:
        p = end + direction*s["distance_mm"]
        guide = hand*s["lateral_mm"] if s.get("lateral_mm") is not None else (coarse[-1]["center"].y if coarse else 0.)
        c = _cross_section(obj.Shape, p, direction, 0, hand, s["height_mm"], guide)
        if c is None or (s.get("lateral_mm") is not None and abs(c["center"].y-guide) > max(8, s["width_mm"])):
            return None
        coarse.append(c)
    readings = []
    for i, s in enumerate(probes):
        a, b = max(0, i-1), min(i+1, len(probes)-1)
        slope = (coarse[b]["center"].y-coarse[a]["center"].y)/(probes[b]["distance_mm"]-probes[a]["distance_mm"])
        p = end + direction*s["distance_mm"] + App.Vector(0, coarse[i]["center"].y, 0)
        cut = _cross_section(obj.Shape, p, direction, slope, hand, s["height_mm"], p.y)
        basis = "local_wall_tangent"
        if cut is None:
            # A ruled-section seam can return open wires for the oblique OCC cut. Use the
            # closed elevation-normal cut and convert its transverse span using the measured slope.
            cut = dict(coarse[i])
            factor = (1+slope*slope)**.5
            cut["width_mm"] /= factor
            if cut["inner_width_mm"] is not None:
                cut["inner_width_mm"] /= factor
            basis = "closed_elevation_normal_cut_corrected_by_measured_slope"
        cut["lateral_mm"] = abs(cut.pop("center").y)
        values = {k: round(v, 4) if v is not None else None for k, v in cut.items()}
        errors = {key: round(abs(cut[key]-s[key]), 4) for key in ("width_mm", "height_mm", "lateral_mm")
                  if s.get(key) is not None}
        tolerance = {"width_mm": .7, "height_mm": .7, "lateral_mm": 1.}
        passed = cut["ring_count"] == 2 and all(value <= tolerance[key] for key, value in errors.items())
        readings.append({"source_distance_mm": stations[i]["distance_mm"], "probe_distance_mm": s["distance_mm"],
                         "measurement_plane": basis,
                         "expected": {k: s.get(k) for k in tolerance}, "measured": values,
                         "absolute_error_mm": errors, "tolerance_mm": tolerance, "passed": passed})
    # Detect a tube continuing beyond the source end even when the drawn stations look correct.
    outside = -max(2., stations[0]["width_mm"]*.35)
    tip_offset = stations[0]["lateral_mm"] if stations[0].get("lateral_mm") is not None else abs(coarse[0]["center"].y)
    beyond = _cross_section(obj.Shape, end+direction*outside, direction, 0, hand,
                            stations[0]["height_mm"],hand*tip_offset)
    extends = bool(beyond and beyond["ring_count"] == 2 and
                   abs(abs(beyond["center"].y)-tip_offset) < stations[0]["width_mm"])
    readings[0].update(outside_tip_probe_mm=outside, tube_continues_past_endpoint=extends)
    readings[0]["passed"] = readings[0]["passed"] and not extends
    return readings


def audit_stay_ends(plan, objects, dxf=None):
    """Match unlabeled solids by their station cuts, recording signed half-frame and shell dimensions."""
    import FreeCAD as App
    checks = []
    saved = plan.get("sections", {}).get("stay_ends", {})
    evidence = saved
    side_spec = plan.get("side") or {}
    if dxf is not None:
        if not saved and not any(m.get("role") in ("seatstay", "chainstay") for m in side_spec.get("members", [])):
            return []
        from frame_units import drawing_unit_info
        from frame_infer_sections import _projection_views, _read_annotations
        from frame_stay_end_sections import infer_stay_ends, taper_annotations
        decision = plan.get("model_decision") or {}
        units = decision.get("resolved_evidence") or {}
        confirmed = units.get("units") if units.get("unit_source") == "user_confirmed" else None
        try:
            dims, _, raw = _read_annotations(dxf, drawing_unit_info(dxf, confirmed))
            evidence = infer_stay_ends(side_spec, raw, _projection_views(dims, raw),taper_annotations(dxf))
        except (ValueError, OSError) as err:
            evidence = {}
            detail = str(err)
        else:
            detail = "无法从原图重新定位共同的侧视肩线、成对管壁与第二视图。"
        for role in saved.keys() - evidence.keys():
            checks.append({"id": "stay-end-"+role+"-source", "label": role+" 后叉端原图复核",
                           "status": "unresolved", "handles": saved[role].get("handles", []), "reason": detail})
    for role, feature in evidence.items():
        x, z = feature["side_end_xz"]
        dx, dz = feature["axis_toward_front_xz"]
        end, direction = App.Vector(x, 0, z), App.Vector(dx, 0, dz)
        direction.normalize()
        for side, group in feature["sides"].items():
            check = {"id": f"stay-end-{role}-{side}", "label": f"{role} {side} 后端收缩截面",
                     "handles": feature["handles"], "assumption": feature.get("assumption", "")}
            checks.append(check)
            stations = group.get("stations", [])
            if (len(stations) < 2 or (stations[0].get("lateral_mm") is None and feature.get("basis")!="dimensioned_taper")
                    or any(a["distance_mm"] >= b["distance_mm"] for a, b in zip(stations, stations[1:]))):
                check.update(status="unresolved", reason="原图至少需两个有序实测站位，以及端部横移基准。")
                continue
            candidates = []
            hand = 1 if side == "positive" else -1
            for obj in objects:
                box = obj.Shape.BoundBox
                radius = max(stations[0]["width_mm"], stations[0]["height_mm"])
                if (x < box.XMin-radius or x > box.XMax+radius or z < box.ZMin-radius or z > box.ZMax+radius
                        or hand == 1 and box.YMax <= 0 or hand == -1 and box.YMin >= 0):
                    continue
                rows = _member_readback(obj, end, direction, hand, stations)
                if rows:
                    candidates.append((obj, rows))
            matched = [p for p in candidates if all(r["passed"] for r in p[1])]
            if len(matched) > 1:
                check.update(status="unresolved", reason="同一侧多个 STEP 实体满足全部站位，无法唯一配对。")
                continue
            if not candidates:
                check.update(status="missing", reason="该侧没有在全部源图站位都可截取实物边界的实体。")
                continue
            obj, rows = (matched[0] if matched else min(candidates, key=lambda p: (
                sum(not r["passed"] for r in p[1]), sum(sum(r["absolute_error_mm"].values()) for r in p[1]))))
            check.update(status="matched" if matched else "mismatch",
                         measured={"component": obj.Label, "side": side, "stations": rows},
                         reason="按图上站位实切 STEP，比较外壁宽高、横移和闭合内外壁。" if matched
                         else "STEP 截面尺寸、横移或内外壁与图上站位不符。")
    return checks
