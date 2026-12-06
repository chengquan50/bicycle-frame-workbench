"""Measure the relative positions of explicitly selected points in drawing WCS XY."""
from fractions import Fraction
from itertools import combinations
import math
import re

from frame_drawing_guide import POINTS
from frame_units import CAD_UNITS


def contact_tolerance(scan, args):
    unit = CAD_UNITS.get(scan["units_code"])
    tolerance = args.get("tolerance", 0.05 / unit[1] if unit else 1e-6)
    maximum = 0.5 / unit[1] if unit else 0.5
    if (type(tolerance) not in (float, int) or not 0 < tolerance <= maximum
            or not math.isfinite(tolerance)):
        raise ValueError(f"tolerance 须是大于零且不超过 {maximum:g} 的原图单位距离。")
    return tolerance


def _selected_xy(row, point):
    if point in ("extension1", "extension2"):
        ends = row.get("extension_points_xy", [])
        if len(ends) == 2 and row.get("dimension_type") in ("linear", "aligned"):
            return ends[int(point[-1]) - 1], "dimension_reference"
        raise ValueError("extension1/extension2 需要具备两个界点的线性或对齐标注。")

    curved = "cos_axis_xy" in row
    if point in ("start", "end", "mid") and curved and row["sweep_rad"] >= math.tau - 1e-8:
        raise ValueError("完整圆或椭圆没有独立的端点或弧段中点；量中心请用 center。")
    if point == "mid" and "start_xy" in row and "end_xy" in row:
        if curved:
            # Matches the plan's definition of mid, including reflected/nonuniform INSERTs.
            t = row["start_parameter_rad"] + row["sweep_rad"] / 2
            xy = [c + math.cos(t) * u + math.sin(t) * v
                  for c, u, v in zip(row["center_xy"], row["cos_axis_xy"], row["sin_axis_xy"])]
            return xy, "curve_parameter_midpoint"
        return [(a + b) / 2 for a, b in zip(row["start_xy"], row["end_xy"])], "segment_midpoint"
    if point in ("start", "end", "center", "anchor") and point + "_xy" in row:
        return row[point + "_xy"], point
    raise ValueError(f"图元 {row['handle']}（{row['type']}）未提供可测的 {point} 点。")


def placed_point(rows, ref, complete_scan):
    from frame_agent_evidence import _dimension_ref, _edge_style

    if not isinstance(ref, dict) or set(ref) - {"handle", "point", "occurrence"}:
        raise ValueError("每个点需要 handle、point，重复放置或多段图元另填 occurrence。")
    handle, point = ref.get("handle"), ref.get("point")
    if not isinstance(handle, str) or not re.fullmatch(r"[0-9a-fA-F]{1,32}", handle):
        raise ValueError("每个点的 handle 须为原图十六进制图元编号。")
    if point not in POINTS:
        raise ValueError("point 须选 " + "、".join(POINTS) + "。")
    matches = [row for row in rows if row["handle"].upper() == handle.upper()]
    if not matches:
        raise ValueError(f"未找到叶图元 {handle}；可先用 geometry 或 annotations 核对实际放置编号。")
    if "occurrence" not in ref and (len(matches) > 1 or not complete_scan):
        raise ValueError(f"图元 {handle} 有多段、重复放置或扫描不完整，请先查 geometry，再指定 occurrence。")
    occurrence = ref.get("occurrence", matches[0]["occurrence"])
    if type(occurrence) is not int or occurrence < 0:
        raise ValueError("occurrence 须为从零开始的非负整数。")
    row = next((matched for matched in matches if matched["occurrence"] == occurrence), None)
    if row is None:
        raise ValueError(f"未找到图元 {handle} 的 occurrence={occurrence}。")
    xy, kind = _selected_xy(row, point)
    role = _edge_style(row) if "start_xy" in row else row["type"].lower()
    result = {**_dimension_ref(row), "point": point, "point_kind": kind, "xy": xy,
              "line_role": role, "linetype": row["effective_linetype"], "layer": row["effective_layer"]}
    if "segment_index" in row:
        result["segment_index"] = row["segment_index"]
    return result


def measured_pairs(points, tolerance):
    # Compare the actual decimal coordinates exposed by the DXF reader. Binary
    # subtraction of 200.05 and 200 would otherwise reject a gap of exactly 0.05.
    coordinates = [tuple(Fraction(str(v)) for v in point["xy"]) for point in points]
    threshold = Fraction(str(tolerance))
    pairs = []
    for (first, a), (second, b) in combinations(enumerate(coordinates), 2):
        dx, dy = b[0] - a[0], b[1] - a[1]
        pairs.append({"first": first, "second": second, "dx": float(dx), "dy": float(dy),
                      "distance": math.hypot(dx, dy), "same_x": abs(dx) <= threshold,
                      "same_y": abs(dy) <= threshold, "coincident": dx*dx + dy*dy <= threshold*threshold})
    return pairs


def point_relations(scan, rows, args):
    if set(args) - {"mode", "points", "tolerance"}:
        raise ValueError("point_relations 仅接受 points 和可选 tolerance。")
    refs = args.get("points")
    if not isinstance(refs, list) or not 2 <= len(refs) <= 6:
        raise ValueError("points 需要 2 至 6 个原图点引用。")
    tolerance = contact_tolerance(scan, args)
    points = [placed_point(rows, ref, scan["complete_scan"]) for ref in refs]
    pairs = measured_pairs(points, tolerance)
    return {"mode": "point_relations", "status": scan["status"], "drawing_units": scan["units"],
            "tolerance": tolerance, "points": points, "pairs": pairs,
            "scope": "图面 WCS XY，索引从零开始，dx、dy 是第二点减去第一点的原图单位差。"
                     "same_x/same_y 分别比较坐标差，coincident 依据二维欧氏距离。"
                     "不同视图可以在纸面重叠；三维连接还须核对零件、视图和深度。"
                     "曲线 mid 是参数区间的中点；椭圆弧的两段弧长可能不同。"}
