"""Bounded drawing measurements returned with a successfully submitted model-authored plan."""
from frame_agent_evidence import drawing_snapshot, with_resolved_units
from frame_point_relations import contact_tolerance, measured_pairs, placed_point
from frame_profile_extrusions import trace_outline_evidence


def _landmark_review(scan, rows, landmarks):
    points = {}
    skipped = {}
    for name, ref in sorted(landmarks.items()):
        if "handle" not in ref:
            skipped[name] = "compound_expression"
            continue
        try:
            point = placed_point(rows, ref, scan["complete_scan"])
        except ValueError as exc:
            skipped[name] = str(exc)
            continue
        points[name] = {k: point[k] for k in ("handle", "occurrence", "point", "xy")}

    tolerance = contact_tolerance(scan, {})
    pairs = measured_pairs(list(points.values()), tolerance)
    names = list(points)
    ordinary = []
    aligned = []
    for pair in pairs:
        first, second = names[pair["first"]], names[pair["second"]]
        pair.update(first=first, second=second)
        if pair["same_x"] or pair["same_y"]:
            aligned.append(pair)
        else:
            ordinary.append(pair)
    # Show real coincidence and single-axis alignment before unrelated station distances.
    aligned.sort(key=lambda pair: not pair["coincident"])
    station_spans = ({"seat_top", "seat_bottom"}, {"head_top", "head_bottom"})
    ordinary.sort(key=lambda pair: {pair["first"], pair["second"]} not in station_spans)
    shown = (aligned + ordinary)[:6]
    return {"landmarks": points, "skipped": skipped, "tolerance": tolerance, "measured_pairs": len(pairs),
            "pairs": shown, "additional_pairs": len(pairs) - len(shown)}


def _selected_loops(proposal):
    outlines, holes = [], []
    for field in ("drawn_tube_sections", "profile_extrusions"):
        for index, item in enumerate(proposal.get(field, []), 1):
            target = {"field": field, "index": index}
            outlines.append(({**target, "role": "outline"}, item["outline"]))
            for i, refs in enumerate(item.get("holes", []), 1):
                holes.append(({**target, "role": "hole", "hole_index": i}, refs))
    return outlines + holes


def _outline_review(scan, rows, proposal):
    selected = _selected_loops(proposal)
    items = []
    deferred = 0
    reviewed = 0
    for target, refs in selected:
        if len(refs) > 32 or reviewed >= 6:
            deferred += 1
            continue
        reviewed += 1
        item = {**target, "refs": refs[:6], "ref_count": len(refs)}
        try:
            evidence = trace_outline_evidence(scan, rows, {"mode": "trace_outline", "outline": refs})
        except ValueError as exc:
            item.update(status="unmeasured", reason=str(exc)[:200])
        else:
            item.update({k: evidence[k] for k in ("status", "source_edges", "join_tolerance",
                         "perimeter_if_closed", "sampled_area", "sampled_crossing_check",
                         "open_end_separation") if k in evidence})
            if evidence.get("suspect_endpoints"):
                item["suspect_endpoints"] = evidence["suspect_endpoints"][:2]
        items.append(item)
    return {"selected_loops": len(selected), "items": items, "deferred_by_budget": deferred}


def review_selected_geometry(path, proposal, unit_info, source_sha256, plan_sha256):
    """Only measure references the model has already submitted; never change its choices."""
    review = {"performed_by": "automatic_on_submit", "source_sha256": source_sha256,
              "plan_sha256": plan_sha256, "scope": "图面 XY 原图实测；dx、dy 为第二地标减第一地标。"
              "只测直接引用及所选轮廓，二维重合不确定三维连接。"}
    try:
        scan, rows = drawing_snapshot(path)
        scan = with_resolved_units(scan, unit_info)
        review.update(unit=scan["units"], point_relations=_landmark_review(scan, rows, proposal["landmarks"]),
                      trace_outline=_outline_review(scan, rows, proposal))
    except (OSError, ValueError, RuntimeError, ArithmeticError) as exc:
        # This additional evidence is advisory; plan acceptance uses the original validator.
        review.update(status="unavailable", reason=str(exc)[:240])
    return review
