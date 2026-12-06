"""Bounded, read-only DXF evidence for the workbench assistant (standard library)."""

from collections import Counter, defaultdict
from math import isfinite
from pathlib import Path
import math
import re


_UNITS = {0: "未指定", 1: "in", 2: "ft", 3: "mi", 4: "mm", 5: "cm", 6: "m", 7: "km",
          8: "microinch", 9: "mil", 10: "yd", 11: "angstrom", 12: "nm", 13: "um",
          14: "dm", 15: "dam", 16: "hm", 17: "Gm", 18: "AU", 19: "ly", 20: "pc"}
_DIMENSIONS = ("linear", "aligned", "angular", "diameter", "radius", "angular_3point",
               "ordinate")
_RECORD_FIELDS = {1, 2, 3, 5, 6, 8, 10, 11, 13, 14, 20, 21, 23, 24, 40, 41, 42, 43,
                  50, 51, 67, 70, 410}


def _number(value):
    try:
        n = float(value)
        return round(n, 7) if isfinite(n) else None
    except (TypeError, ValueError, OverflowError):
        return None


def _xy(record, group=10):
    x, y = (_number(record.get(k)) for k in (group, group + 10))
    return None if x is None or y is None else [x, y]


def _header_encoding(header):
    version = header.get("$ACADVER", b"").strip()
    if version >= b"AC1021":
        return "utf-8"
    codepage = re.fullmatch(rb"(?:ANSI_|DOS)(\d+)", header.get("$DWGCODEPAGE", b"").strip())
    return "cp" + codepage[1].decode("ascii") if codepage else "cp1252"


def _display(value, encoding, length=160):
    try:
        value = value.decode(encoding, "replace")
    except LookupError:
        value = value.decode("utf-8", "replace")
    value = re.sub(r"\\U\+([0-9A-Fa-f]{4})", lambda m: chr(int(m[1], 16)), value)
    # Use a replacement character for lone surrogate escapes in imperfect drawings.
    return value.encode("utf-8", "replace").decode("utf-8")[:length]


def _records(stream, detailed=False):
    """Yield selected entity fields; keep large generated graphics caches off the heap."""
    kind, section, fields = b"", b"", {}
    header = {}
    header_key = None
    for group in stream:
        raw = stream.readline()
        if not raw:
            raise ValueError("DXF 组码缺少对应的值。")
        try:
            code = int(group)
        except ValueError as error:
            raise ValueError("DXF 组码无效。") from error
        if code == 0:
            if kind:
                yield section, kind, fields
            kind = raw.strip()
            fields = {}
            if kind == b"EOF":
                yield section, kind, {}
                return
            if kind in (b"ENDSEC", b"SECTION"):
                section = b""
                header_key = None
            continue
        if kind == b"SECTION" and code == 2 and not section:
            section = raw.strip()
            if section == b"ENTITIES":
                yield section, b"_HEADER", header
        elif section == b"HEADER":
            if code == 9:
                header_key = raw.strip().decode("ascii", "ignore")
            elif header_key in ("$INSUNITS", "$ACADVER", "$DWGCODEPAGE"):
                header[header_key] = raw.strip()
                header_key = None
        elif (section in (b"ENTITIES", b"BLOCKS") or detailed and section==b"TABLES" and kind in (b"LAYER",b"VIEW",b"BLOCK_RECORD")) and (
                code in _RECORD_FIELDS or detailed and code in (12, 22, 30, 31, 32, 44, 45, 71, 210, 220, 230, 340)):
            value = raw.rstrip(b"\r\n")[:1024]
            fields.setdefault(code, value)
            if detailed and kind==b"MTEXT" and code==3:
                prior=fields.get("leading_text",b"")
                if len(prior)<8192:
                    fields["leading_text"]=prior+value
            if detailed and kind in (b"LWPOLYLINE", b"SPLINE") and code in (10, 20, 41, 42):
                fields.setdefault("vertices", []).append((code, value))
            if detailed and kind == b"LEADER" and code in (10,20):
                fields.setdefault("leader_vertices", []).append((code,value))
    raise ValueError("DXF 缺少 EOF 文件结束标志。")


def _entity(record, encoding):
    return {"handle": _display(record.get(5, b""), encoding, 32),
            "layer": _display(record.get(8, b"0"), encoding, 80)}


def _dimension(record, encoding):
    flags = _number(record.get(70))
    kind = (int(flags) & 15) if flags is not None else 99
    return {**_entity(record, encoding),
            "type": _DIMENSIONS[kind] if kind < len(_DIMENSIONS) else "other",
            "label_override": _display(record.get(1, b""), encoding),
            "measurement": _number(record.get(42)),
            "definition_xy": _xy(record), "extension1_xy": _xy(record, 13),
            "extension2_xy": _xy(record, 14)}


def inspect_dxf(path, offset=0, limit=16):
    """Inspect raw model-space entities in file order, without assuming a frame or units."""
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 32:
        raise ValueError("offset 需要为非负整数，limit 需为 1 至 32 的整数。")
    counts, linked_counts, block_counts, inserts = Counter(), Counter(), defaultdict(Counter), Counter()
    dimensions, geometry, text_samples, insert_samples = [], [], [], []
    dimension_count, current_block = 0, None
    header = None
    with Path(path).open("rb") as stream:
        if stream.read(18) == b"AutoCAD Binary DXF":
            return {"status": "unsupported_binary", "reason": "请导出 ASCII DXF 后读取尺寸实体。"}
        stream.seek(0)
        for section, kind, rec in _records(stream):
            if section == b"BLOCKS":
                if kind == b"BLOCK":
                    current_block = rec.get(2)
                    if current_block is not None:
                        block_counts.setdefault(current_block, Counter())
                elif kind == b"ENDBLK":
                    current_block = None
                elif current_block is not None:
                    block_counts[current_block][kind] += 1
            elif section == b"ENTITIES":
                if kind == b"_HEADER":
                    header, encoding = rec, _header_encoding(rec)
                    continue
                if kind in (b"SECTION", b"ENDSEC", b"EOF") or rec.get(67, b"0").strip() == b"1":
                    continue
                if rec.get(410, b"Model").strip().lower() != b"model":
                    continue
                if kind in (b"VERTEX", b"ATTRIB", b"SEQEND"):
                    linked_counts[kind] += 1
                    continue
                counts[kind] += 1
                if kind in (b"DIMENSION", b"ARC_DIMENSION"):
                    if offset <= dimension_count < offset + limit:
                        item = _dimension(rec, encoding)
                        if kind == b"ARC_DIMENSION":
                            item["type"] = "arc_length"
                        dimensions.append(item)
                    dimension_count += 1
                elif kind == b"INSERT":
                    name = rec.get(2, b"")
                    inserts[name] += 1
                    if len(insert_samples) < 6:
                        insert_samples.append({**_entity(rec, encoding), "block": _display(name, encoding),
                                               "insert_xy": _xy(rec), "rotation_deg": _number(rec.get(50, b"0")),
                                               "scale_xy": [_number(rec.get(i, b"1")) for i in (41, 42)]})
                elif kind in (b"TEXT", b"MTEXT") and len(text_samples) < 6:
                    # In MTEXT long strings use leading group 3 chunks followed by group 1.
                    text = (rec.get(3, b"") if kind == b"MTEXT" and 3 in rec else rec.get(1, b""))
                    text_samples.append({**_entity(rec, encoding), "xy": _xy(rec),
                                         "text_excerpt": _display(text, encoding)})
                elif kind in (b"LINE", b"ARC", b"CIRCLE") and len(geometry) < 6:
                    item = {**_entity(rec, encoding), "type": kind.decode("ascii")}
                    if kind == b"LINE":
                        item.update(start_xy=_xy(rec), end_xy=_xy(rec, 11))
                    else:
                        item.update(center_xy=_xy(rec), radius=_number(rec.get(40)))
                        if kind == b"ARC":
                            item.update(start_deg=_number(rec.get(50)), end_deg=_number(rec.get(51)))
                    geometry.append(item)
    if header is None:
        raise ValueError("DXF 缺少 ENTITIES 区段。")
    raw_units = _number(header.get("$INSUNITS"))
    units = None if raw_units is None else int(raw_units)
    block_summary = [
        {"name": _display(name, encoding), "inserts": total,
         "local_entity_counts": {_display(k, encoding, 48): n
                                 for k, n in block_counts.get(name, Counter()).most_common(12)}}
        for name, total in inserts.most_common(8)]
    return {"status": "ok", "units_code": units, "units": _UNITS.get(units, "待确认"),
            "acad_version": _display(header.get("$ACADVER", b""), encoding),
            "entity_counts": {_display(k, encoding, 48): n for k, n in counts.most_common(48)},
            "linked_subentity_counts": {k.decode("ascii"): n for k, n in linked_counts.items()},
            "modelspace_entity_count": sum(counts.values()), "dimension_count": dimension_count,
            "dimension_offset": offset, "dimensions": dimensions,
            "next_offset": offset + limit if offset + limit < dimension_count else None,
            "block_definition_count": len(block_counts), "most_referenced_blocks": block_summary,
            "insert_samples": insert_samples, "geometry_samples": geometry, "drawing_text_samples": text_samples,
            "scope": "模型空间原始实体；块内统计使用局部坐标。measurement 为原始组码 42；标注文字可能覆盖测量值。坐标尚未归属到具体视图或零部件。"}


# A 2D affine placement maps (x,y) to (a*x+b*y+tx, c*x+d*y+ty).
_IDENTITY = (1, 0, 0, 1, 0, 0)


def _point(matrix, x, y):
    a, b, c, d, tx, ty = matrix
    return (a*x + b*y + tx, c*x + d*y + ty)


def _compose(parent, local):
    a, b, c, d, tx, ty = parent
    u, v, w, z, x, y = local
    return (a*u+b*w, a*v+b*z, c*u+d*w, c*v+d*z, a*x+b*y+tx, c*x+d*y+ty)


def _orientation(record):
    # AutoCAD's arbitrary-axis convention maps local X to -X for a -Z extrusion.
    if float(record.get(210, 0)) or float(record.get(220, 0)):
        raise ValueError("tilted_extrusion")
    z = float(record.get(230, 1))
    if z == 0:
        raise ValueError("zero_extrusion")
    return (1 if z > 0 else -1, 0, 0, 1, 0, 0)


def _read_point(record, code=10):
    return float(record[code]), float(record[code+10])


def _rounded(point):
    if not all(map(isfinite, point)):
        raise ValueError("nonfinite_coordinates")
    return [round(n, 7) for n in point]


def _bounds(points):
    xs, ys = zip(*points)
    return _rounded((min(xs), min(ys), max(xs), max(ys)))


def _line(start, end):
    return {"start_xy": _rounded(start), "end_xy": _rounded(end), "bounds_xy": _bounds((start, end))}


def _conic(matrix, center, axis1, axis2, start, end):
    # Exact projected ellipse equation works under nonuniform / reflected / nested INSERTs.
    a, b, c, d, tx, ty = matrix
    def vector(v):
        return (a*v[0]+b*v[1], c*v[0]+d*v[1])
    origin = _point(matrix, *center)
    u, v = vector(axis1), vector(axis2)
    def point_at(t):
        return tuple(origin[i]+u[i]*math.cos(t)+v[i]*math.sin(t) for i in (0, 1))
    span = end-start
    if not isfinite(span) or abs(span)>math.tau*2:
        raise ValueError("invalid_arc")
    if span < 0:
        span %= math.tau
    critical = [start, end]
    for i in (0, 1):
        t = math.atan2(v[i], u[i])
        critical.extend(x for x in (t, t+math.pi) if (x-start) % math.tau <= span+1e-12)
    return {"center_xy": _rounded(origin), "cos_axis_xy": _rounded(u), "sin_axis_xy": _rounded(v),
            "start_parameter_rad": round(start, 9), "sweep_rad": round(span, 9),
            "start_xy": _rounded(point_at(start)), "end_xy": _rounded(point_at(end)),
            "bounds_xy": _bounds(point_at(t) for t in critical)}


def _vertices(record):
    # DXF 42 (bulge) is optional and belongs to the vertex introduced by its preceding 10.
    vertices = []
    for code, value in record.get("vertices", ()):
        if code == 10:
            vertices.append([float(value), None, 0.0])
        elif code in (20, 42) and vertices:
            vertices[-1][1 if code == 20 else 2] = float(value)
    if any(v[1] is None for v in vertices):
        raise ValueError("incomplete_vertices")
    return vertices


def _polyline(matrix, vertices, closed):
    pairs = zip(vertices, vertices[1:]+vertices[:1] if closed else vertices[1:])
    for i, ((x, y, bulge), (xx, yy, _)) in enumerate(pairs):
        if not bulge or (x, y) == (xx, yy):
            item = _line(_point(matrix, x, y), _point(matrix, xx, yy))
        else:
            k = (1/bulge-bulge)/4
            center = ((x+xx)/2-(yy-y)*k, (y+yy)/2+(xx-x)*k)
            dx, dy = x-center[0], y-center[1]
            # Use an oriented conjugate axis so param 0 is always the first vertex.
            direction = 1 if bulge > 0 else -1
            item = _conic(matrix, center, (dx, dy), (-dy*direction, dx*direction),
                          0, abs(4*math.atan(bulge)))
        yield dict(segment_index=i, **item)


def _feature_rows(kind, rec, matrix, encoding):
    if kind == b"LINE":
        yield _line(_point(matrix, *_read_point(rec)), _point(matrix, *_read_point(rec, 11)))
    elif kind in (b"ARC", b"CIRCLE"):
        plane = _compose(matrix, _orientation(rec))
        radius = float(rec[40])
        yield _conic(plane, _read_point(rec), (radius, 0), (0, radius),
                     math.radians(float(rec.get(50, 0))), math.radians(float(rec.get(51, 360))))
    elif kind == b"ELLIPSE":
        sign = _orientation(rec)[0]
        x, y = _read_point(rec, 11)
        if float(rec.get(31, 0)):
            raise ValueError("tilted_ellipse")
        ratio = float(rec[40])*sign
        yield _conic(matrix, _read_point(rec), (x, y), (-y*ratio, x*ratio),
                     float(rec.get(41, 0)), float(rec.get(42, math.tau)))
    elif kind in (b"LWPOLYLINE", b"POLYLINE"):
        flags = int(rec.get(70, 0))
        if kind == b"POLYLINE" and flags & (2|4|16|64):
            raise ValueError("fitted_or_mesh_polyline")
        plane = matrix if kind == b"POLYLINE" and flags & 8 else _compose(matrix, _orientation(rec))
        pts = rec.get("vertex_list", []) if kind == b"POLYLINE" else _vertices(rec)
        yield from _polyline(plane, pts, flags & 1)
    elif kind == b"SPLINE":
        pts = [_point(matrix, x, y) for x,y,_ in _vertices(rec)]
        if not pts or any(float(v)<=0 for k,v in rec.get("vertices", []) if k==41):
            raise ValueError("spline_missing_control_hull")
        # A positive-weight spline lies in its control hull. These are not interpolated samples.
        indices = sorted({round(k*(len(pts)-1)/min(11, max(1, len(pts)-1))) for k in range(min(12, len(pts)))})
        yield {"control_point_count": len(pts), "control_points_sample_xy": [_rounded(pts[i]) for i in indices],
               "bounds_xy": _bounds(pts), "bounds_kind": "conservative_control_hull"}
    elif kind in (b"TEXT", b"MTEXT", b"POINT", b"DIMENSION", b"ARC_DIMENSION"):
        plane = _compose(matrix, _orientation(rec)) if kind == b"TEXT" else matrix
        point = _point(plane, *_read_point(rec))
        item = {"anchor_xy": _rounded(point), "bounds_xy": _bounds([point]), "bounds_kind": "anchor_only"}
        if kind in (b"DIMENSION", b"ARC_DIMENSION"):
            item.update(measurement_in_definition=_number(rec.get(42)),
                        dimension_type=_dimension(rec,encoding)["type"] if kind==b"DIMENSION" else "arc_length",
                        label_override=_display(rec.get(1,b""), encoding),
                        definition_transform=list(matrix))
            refs = [_point(matrix, *_read_point(rec, g)) for g in (13,14) if g in rec and g+10 in rec]
            item.update(extension_points_xy=[_rounded(p) for p in refs], bounds_xy=_bounds([point]+refs),
                        bounds_kind="reference_points")
            if 11 in rec and 21 in rec:
                item["text_midpoint_xy"]=_rounded(_point(_compose(matrix,_orientation(rec)),*_read_point(rec,11)))
                item["bounds_xy"]=_bounds([*refs,point,item["text_midpoint_xy"]])
        elif kind != b"POINT":
            message=(rec.get("leading_text",rec.get(3,b"")) if kind==b"MTEXT" else b"")+rec.get(1,b"")
            item["text_excerpt"] = _display(message,encoding,512)
        yield item
    else:
        raise ValueError("unsupported_entity")


def _geometry_layout(stream):
    blocks, top, header, current, poly = {}, [], None, None, None
    layer_styles,named_views={},[]
    for section, kind, rec in _records(stream, detailed=True):
        if kind == b"_HEADER":
            header = rec
            continue
        if section==b"TABLES" and kind==b"LAYER" and 2 in rec:
            layer_styles[rec[2].upper()]=rec.get(6,b"CONTINUOUS")
            continue
        if section==b"TABLES" and kind==b"VIEW":
            named_views.append(rec)
            continue
        if section not in (b"BLOCKS", b"ENTITIES"):
            continue
        if kind == b"BLOCK":
            current = []
            blocks[rec.get(2,b"").upper()] = ((_read_point(rec) if 10 in rec else (0.,0.)), current)
            continue
        if kind == b"ENDBLK":
            current = poly = None
            continue
        container = current if section == b"BLOCKS" else top
        if container is None or kind in (b"SECTION", b"ENDSEC", b"EOF"):
            continue
        if section == b"ENTITIES" and (rec.get(67,b"0").strip()==b"1" or
                                       rec.get(410,b"Model").strip().lower()!=b"model"):
            continue
        if kind == b"VERTEX" and poly is not None:
            poly.append((*_read_point(rec), float(rec.get(42, 0))))
        elif kind == b"POLYLINE":
            poly = rec["vertex_list"] = []
            container.append((kind, rec))
        elif kind not in (b"SEQEND", b"ATTRIB", b"VERTEX"):
            poly = None
            container.append((kind, rec))
        else:
            poly = None
    if header is None:
        raise ValueError("DXF 缺少 ENTITIES 区段。")
    header["layer_styles"]=layer_styles
    header["named_views"]=named_views
    return top, blocks, header


def _placements(rec, base):
    cols, rows = int(rec.get(70, 1)), int(rec.get(71, 1))
    angle = math.radians(float(rec.get(50, 0)))
    co, si = math.cos(angle), math.sin(angle)
    sx, sy = float(rec.get(41, 1)), float(rec.get(42, 1))
    a,b,c,d = co*sx,-si*sy,si*sx,co*sy
    x, y = _read_point(rec)
    for row in range(rows):
        for col in range(cols):
            # MINSERT spacing is rotated but does not inherit the INSERT's scale.
            ix, iy = col*float(rec.get(44, 0)), row*float(rec.get(45, 0))
            tx = x+co*ix-si*iy-a*base[0]-b*base[1]
            ty = y+si*ix+co*iy-c*base[0]-d*base[1]
            yield row,col,_compose(_orientation(rec), (a,b,c,d,tx,ty))


def query_geometry(path, *, handles=None, bounds=None, offset=0, limit=16, _observe=None):
    """Read WCS-XY primitives by leaf / enclosing INSERT handles and envelope intersection."""
    if type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=32:
        raise ValueError("offset 应为非负整数，limit 应在 1 至 32 之间。")
    handles = [] if handles is None else handles
    if not isinstance(handles,list) or len(handles)>32 or any(
            not isinstance(h,str) or not re.fullmatch(r"[0-9a-fA-F]{1,32}",h) for h in handles):
        raise ValueError("handles 最多支持 32 个十六进制实体句柄。")
    targets = {h.upper() for h in handles}
    if bounds is not None and (not isinstance(bounds,(list,tuple)) or len(bounds)!=4 or
            any(type(n) not in (int,float) or not isfinite(n) for n in bounds)
            or bounds[0]>bounds[2] or bounds[1]>bounds[3]):
        raise ValueError("bounds 应为 [xmin,ymin,xmax,ymax] 的有效数值坐标。")
    with Path(path).open("rb") as stream:
        if stream.read(18) == b"AutoCAD Binary DXF":
            return {"status":"unsupported_binary","reason":"请使用 ASCII DXF。"}
        stream.seek(0)
        top, blocks, header = _geometry_layout(stream)
    encoding = _header_encoding(header)
    layer_styles={_display(layer,encoding).upper():_display(style,encoding) for layer,style in header["layer_styles"].items()}
    page, skipped = [], Counter()
    matched = visited = 0
    def walk(entries, matrix, chain, ancestry, layer, inherited_style, selected):
        nonlocal matched, visited
        for kind, rec in entries:
            visited += 1
            if visited>200000:
                raise OverflowError("图块展开超过 200000 项。")
            ent = _entity(rec, encoding)
            effective = layer if ent["layer"]=="0" else ent["layer"]
            style=_display(rec.get(6,b"BYLAYER"),encoding,80)
            effective_style=(layer_styles.get(effective.upper(),"BYLAYER") if style.upper()=="BYLAYER"
                             else inherited_style if style.upper()=="BYBLOCK" else style)
            include = selected or ent["handle"].upper() in targets
            try:
                if kind == b"INSERT":
                    name = rec.get(2,b"").upper()
                    if name not in blocks or name in ancestry or len(chain)>=24:
                        skipped["missing_cyclic_or_deep_block"] += 1
                        continue
                    base, block = blocks[name]
                    for row,col,place in _placements(rec,base):
                        visited += 1
                        if visited>200000:
                            raise OverflowError("图块展开超过 200000 项。")
                        node = {"handle":ent["handle"], "block":_display(name,encoding,80),
                                "row":row, "column":col}
                        if _observe is not None:
                            node.update(effective_layer=effective,effective_linetype=effective_style)
                        walk(block,_compose(matrix,place),chain+[node],ancestry|{name},effective,effective_style,include)
                elif include:
                    for shape in _feature_rows(kind,rec,matrix,encoding):
                        bb = shape["bounds_xy"]
                        if bounds and (bb[2]<bounds[0] or bb[3]<bounds[1] or
                                       bb[0]>bounds[2] or bb[1]>bounds[3]):
                            continue
                        on_page=offset<=matched<offset+limit
                        if _observe is not None or on_page:
                            row={**ent,"type":_display(kind,encoding,48),"effective_layer":effective,
                                 "linetype":style,"effective_linetype":effective_style,"insert_path":chain,**shape}
                            if on_page:
                                page.append(row)
                            if _observe is not None:
                                _observe(row)
                        matched += 1
            except (ValueError, KeyError, ZeroDivisionError) as error:
                reason = str(error) if isinstance(error,ValueError) and re.fullmatch(
                    r"[a-z_]+", str(error)) else "invalid_coordinates"
                skipped[_display(kind,encoding,48)+"/"+reason] += 1
    complete = True
    try:
        walk(top,_IDENTITY,[],set(),"0","CONTINUOUS",not targets)
    except OverflowError:
        complete = False
    units = _number(header.get("$INSUNITS"))
    return {"status":"ok" if complete else "partial","geometry":page,"matched_count":matched,
            **({"named_view_records":header["named_views"],"text_encoding":encoding} if _observe is not None else {}),
            "next_offset":offset+limit if offset+limit<matched else None,"offset":offset,
            "units_code":units,"units":_UNITS.get(units,"待确认"),"complete_scan":complete,
            "skipped":dict(skipped.most_common(24)),
            "scope":"原图 WCS 的 XY 投影。坐标框按几何包围框相交筛选。圆弧/椭圆由 center + cos_axis·cos(t) + sin_axis·sin(t) 表达。折线逐段计数；标注按定义点和引线参考点筛选。倾斜对象坐标系等未支持实体列入 skipped。"}
