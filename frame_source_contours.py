"""Find isolated model-space outlines enclosing other closed outlines in exploded drawings."""
from bisect import bisect_left, bisect_right
import re

from frame_detail_profiles import _cycles, _visible
from frame_infer_sections import _area, _inside


_GRAPHICS = {"ARC", "CIRCLE", "LINE", "LWPOLYLINE", "POLYLINE", "ELLIPSE", "SPLINE"}
_ANNOTATION_LAYER = re.compile(r"图框|圖框|表格|标注|標註|尺寸|中心|title.?block|border|\bdim(?:ension)?s?\b|table|hatch|defpoints", re.I)


def _overlaps(a, b):
    return not (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1])


def _contains(a, b):
    return a[0] < b[0] and a[1] < b[1] and b[2] < a[2] and b[3] < a[3]


def _segments_cross(a, b, c, d):
    def side(p, q, r):
        return (q[0]-p[0])*(r[1]-p[1])-(q[1]-p[1])*(r[0]-p[0])
    return (max(a[0], b[0]) >= min(c[0], d[0]) and max(c[0], d[0]) >= min(a[0], b[0])
            and max(a[1], b[1]) >= min(c[1], d[1]) and max(c[1], d[1]) >= min(a[1], b[1])
            and side(a, b, c)*side(a, b, d) <= 0 and side(c, d, a)*side(c, d, b) <= 0)


def _segments(points):
    return list(zip(points, points[1:] + points[:1]))


def _is_rectangle(contour):
    x0, y0, x1, y1 = contour["bounds"]
    return len(contour["points"]) == 4 and set(map(tuple, contour["points"])) == {
        (x0, y0), (x1, y0), (x1, y1), (x0, y1)}


def _double_border(outer, inner):
    if not (_is_rectangle(outer) and _is_rectangle(inner)):
        return False
    margins = [abs(a-b) for a, b in zip(outer["bounds"], inner["bounds"])]
    return max(margins) <= 1.1*min(margins)


def _is_simple(edges):
    order = sorted(range(len(edges)), key=lambda i: min(edges[i][0][0], edges[i][1][0]))
    active = []
    for i in order:
        a, b = edges[i]
        left = min(a[0], b[0])
        active = [(right, j) for right, j in active if right >= left]
        for _, j in active:
            if abs(i-j) not in (1, len(edges)-1) and _segments_cross(a, b, *edges[j]):
                return False
        active.append((max(a[0], b[0]), i))
    return True


def _strictly_inside(inner, outer):
    if not _contains(outer["bounds"], inner["bounds"]) or not _inside(inner["points"][0], outer["points"]):
        return False
    return not any(_segments_cross(a, b, c, d) for a, b in outer["edges"] for c, d in inner["edges"])


def isolated_contours(rows):
    """Return grouped drawing evidence only. Installation station, material and quantity are unknown."""
    visible = [r for r in rows if r["type"] in _GRAPHICS and _visible(r)
               and not _ANNOTATION_LAYER.search(r.get("effective_layer", ""))]
    unplaced = [r for r in visible if not r.get("insert_path") and r["type"] not in ("ELLIPSE", "SPLINE")]
    loops, circles = _cycles(unplaced)
    contours = []
    for order, (points, _, handles) in loops + circles:
        if len(points) < 3 or not _area(points):
            continue
        bounds = [r["bounds_xy"] for r, _ in order]
        box = [min(b[0] for b in bounds), min(b[1] for b in bounds),
               max(b[2] for b in bounds), max(b[3] for b in bounds)]
        contours.append({"bounds": box, "points": points, "edges": _segments(points),
                         "handles": sorted(set(handles))})
    annotations = [r["anchor_xy"] for r in rows if r["type"] in ("TEXT", "MTEXT", "ATTRIB")
                   and r.get("anchor_xy")]
    contours.sort(key=lambda c: c["bounds"][0])
    left_edges = [c["bounds"][0] for c in contours]
    for outer in contours:
        box = outer["bounds"]
        start, stop = bisect_right(left_edges, box[0]), bisect_left(left_edges, box[2])
        if start >= stop:
            continue
        if any(box[0] <= x <= box[2] and box[1] <= y <= box[3] for x, y in annotations):
            continue
        inner = [c for c in contours[start:stop] if _strictly_inside(c, outer)]
        if not inner or any(_overlaps(a["bounds"], b["bounds"])
                            for i, a in enumerate(inner) for b in inner[i+1:]):
            continue
        if len(inner) == 1 and _double_border(outer, inner[0]):
            continue  # A blank double rectangular border has no independent identifying geometry.
        if any(not _is_simple(c["edges"]) for c in [outer, *inner]):
            continue
        # A printed grid, a view border crossing other entities or an INSERT superposed on the
        # rings cannot establish a separable local feature. Keep the default inventory conservative.
        handles = outer["handles"] + [h for shape in inner for h in shape["handles"]]
        included = set(handles)
        if any((r.get("insert_path") or r["handle"] not in included) and _overlaps(box, r["bounds_xy"])
               for r in visible):
            continue
        xy = [(box[0]+box[2])/2, (box[1]+box[3])/2]
        yield {"id": "contour-" + outer["handles"][0], "kind": "isolated_contour",
               "label": "模型空间独立闭合轮廓及内环", "handles": handles,
               "outline_handles": outer["handles"], "inner_handles": [c["handles"] for c in inner],
               "locations": [{"xy": xy, "bounds": box, "handle": outer["handles"][0]}],
               "role": "unclassified", "requires_review": True, "occurrences": 1,
               "interpretation": "仅证实当前投影上有外环和内环。需解读其是否为实物、孔或辅助视图，以及厚度与定位。"}
