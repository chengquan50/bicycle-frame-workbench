"""Resolve a model's choice of drawing entities into a measured side-view layout."""
import math
from frame_drawing_evidence import query_geometry

LANDMARKS = ("bb", "head_bottom", "head_top", "seat_top", "rear_axle")
ROLES = ("main", "brace", "chainstay", "seatstay")
POINTS = ("start", "end", "mid", "center", "anchor", "extension1", "extension2")
POINT_SCHEMA = {"type":"object", "properties":{
    "handle":{"type":"string", "description":"图元的十六进制句柄"},
    "point":{"type":"string","enum":list(POINTS)},
    "occurrence":{"type":"integer","minimum":0,"description":"同一图元多次出现时在该句柄查询中的序号，从零计"}},
    "required":["handle","point"],"additionalProperties":False}
GUIDE_SCHEMA = {"type":"object","description":"自动侧视识别有歧义时使用。先检查图元，再选择同一侧视图中的基准和管材中心线路径；每个点引自图元，读数按原图单位换算为毫米。",
    "properties":{
        "landmarks":{"type":"object","properties":{key:POINT_SCHEMA for key in (*LANDMARKS,"seat_bottom")},
                     "required":list(LANDMARKS),"additionalProperties":False},
        "members":{"type":"array","minItems":1,"maxItems":24,"items":{
            "type":"object","properties":{"role":{"type":"string","enum":list(ROLES)},
            "name":{"type":"string"},"section":{"type":"string","enum":["top","down","brace","chainstay","seatstay"]},
            "stock_text":{"type":"string","description":"本管件外径×壁厚的原图文字句柄；主管和斜撑需提供。"},
            "oval_text":{"type":"string","description":"椭圆成形截面尺寸的原图文字句柄。"},
            "oval_side_height":{"type":"string","enum":["first","second"],"description":"椭圆标注两轴中与侧视投影高度一致的一项。"},
            "path":{"type":"array","items":POINT_SCHEMA,"minItems":2,"maxItems":32}},
            "required":["role","name","section","path"],"additionalProperties":False}}},
    "required":["landmarks","members"],"additionalProperties":False}

DIMENSION_REF = {"type":"object","properties":{"handle":{"type":"string"},
    "measure":{"type":"string","enum":["diameter","length","dimension"]}},
    "required":["handle","measure"],"additionalProperties":False}


def _unit_scale(path,unit_info):
    from frame_units import drawing_unit_info
    info=unit_info or drawing_unit_info(path)
    if info["status"]!="resolved":
        raise ValueError(info["detail"])
    return info["mm_per_unit"]


def dimension_from_entity(path, ref, *, unit_info=None):
    """Read a linear measurement, circular diameter or line length; annotations may override it."""
    if not isinstance(ref,dict) or set(ref)!={"handle","measure"} or not isinstance(ref["handle"],str):
        raise ValueError("尺寸依据需要 handle 和 measure。")
    handle=ref["handle"].upper()
    info=query_geometry(path,handles=[handle],limit=2)
    rows=info.get("geometry",[])
    scale=_unit_scale(path,unit_info)
    if len(rows)!=1 or rows[0]["handle"].upper()!=handle:
        raise ValueError("需选取本图纸中可唯一定位的图元。")
    row=rows[0]
    method=ref["measure"]
    if method=="length" and row["type"]=="LINE":
        return math.dist(row["start_xy"],row["end_xy"])*scale
    if method=="diameter" and row["type"]=="CIRCLE":
        r1=math.hypot(*row["cos_axis_xy"])
        r2=math.hypot(*row["sin_axis_xy"])
        dot=sum(a*b for a,b in zip(row["cos_axis_xy"],row["sin_axis_xy"]))
        if r1>0 and math.isclose(r1,r2,rel_tol=1e-6) and abs(dot)<=1e-6*r1*r2:
            return 2*r1*scale
    if method=="dimension" and row["type"]=="DIMENSION" and row.get("label_override","").strip() in ("","<>"):
        refs=row.get("extension_points_xy",[])
        value=row.get("measurement_in_definition")
        if len(refs)==2 and value and math.isclose(value,math.dist(*refs),abs_tol=.05/scale):
            return value*scale
    raise ValueError("请选真实圆、直线或与两端点距离一致的无文字覆盖长度标注。")


def _section_text(path, handle):
    if not isinstance(handle,str) or not handle.strip():
        raise ValueError("管材文字需要提供可查的图元句柄。")
    rows=query_geometry(path,handles=[handle.upper()],limit=8).get("geometry",[])
    labels={r["text_excerpt"] for r in rows if r.get("type") in ("TEXT","MTEXT") and r["handle"].upper()==handle.upper()}
    if len(labels)!=1:
        raise ValueError(f"图元 {handle} 缺少唯一的管材标注。")
    return labels.pop().replace("%%c","Ø").replace("%%C","Ø")


def _apply_stock_refs(path, selection, member, scale):
    from frame_infer_side import _TUBE, _OVAL
    ref=selection.get("stock_text")
    if ref:
        match=_TUBE.search(_section_text(path,ref))
        if not match:
            raise ValueError(f"图元 {ref} 中未识别出外径×壁厚的管料标注。")
        od,wall=(float(v)*scale for v in match.groups())
        if not 0<2*wall<od:
            raise ValueError("原图管壁厚度与外径不一致。")
        member.update(stock_od_mm=od,width_mm=od,height_mm=od,wall_mm=wall,section_source="selected_stock_annotation")
        member["handles"].append(ref)
    elif member["role"] in ("main","brace"):
        raise ValueError("请用 stock_text 指定主管或斜撑的管料文字句柄。")
    oval=selection.get("oval_text")
    if oval or "oval_side_height" in selection:
        if not oval or selection.get("oval_side_height") not in ("first","second"):
            raise ValueError("请同时提供椭圆标注句柄和侧视高度采用的截面轴。")
        match=_OVAL.search(_section_text(path,oval))
        if not match:
            raise ValueError(f"图元 {oval} 中未识别出椭圆两轴的尺寸。")
        height,width=(float(v)*scale for v in match.groups())
        if selection["oval_side_height"]=="second":
            height,width=width,height
        member.update(height_mm=height,width_mm=width,section_source="selected_oval_annotation")
        if oval not in member["handles"]:
            member["handles"].append(oval)


def guided_side(path, guide, *, unit_info=None):
    """Use only coordinates returned by the DXF reader. References survive translation."""
    if not isinstance(guide,dict) or set(guide)!={"landmarks","members"}:
        raise ValueError("side_guide 需要 landmarks 和 members。")
    if not isinstance(guide["landmarks"],dict) or not set(LANDMARKS)<=set(guide["landmarks"])<=set((*LANDMARKS,"seat_bottom")):
        raise ValueError("请指定五通、头管两端、座管上端和后轴的图元依据。")
    if not isinstance(guide["members"],list) or not 1<=len(guide["members"])<=24:
        raise ValueError("请提供能够定位的管件中心线。")
    entities={}
    scale=_unit_scale(path,unit_info)
    def locate(ref):
        if not isinstance(ref,dict) or not isinstance(ref.get("handle"),str) or ref.get("point") not in POINTS:
            raise ValueError("图面点需提供 handle 和 point。")
        handle=ref["handle"].upper()
        if handle not in entities:
            info=query_geometry(path,handles=[handle],limit=32)
            if info.get("next_offset") is not None:
                raise ValueError("需使用可唯一定位的叶图元句柄。")
            entities[handle]=[r for r in info.get("geometry",[]) if r["handle"].upper()==handle]
        rows=entities[handle]
        i=ref.get("occurrence",0)
        if type(i) is not int or not 0<=i<len(rows) or (len(rows)>1 and "occurrence" not in ref):
            raise ValueError(f"句柄 {handle} 在视图中缺失或重复，请核对 occurrence。")
        row=rows[i]
        key=ref["point"]
        if key=="mid":
            if "cos_axis_xy" in row:
                t=row["start_parameter_rad"]+row["sweep_rad"]/2
                return [row["center_xy"][j]+math.cos(t)*row["cos_axis_xy"][j]+math.sin(t)*row["sin_axis_xy"][j] for j in (0,1)]
            if "start_xy" in row:
                return [(a+b)/2 for a,b in zip(row["start_xy"],row["end_xy"])]
        if key in ("extension1","extension2") and len(row.get("extension_points_xy",[]))==2:
            return row["extension_points_xy"][int(key[-1])-1]
        if key+"_xy" in row:
            return row[key+"_xy"]
        raise ValueError(f"图元 {handle} 没有 {key} 点。")
    raw={key:locate(ref) for key,ref in guide["landmarks"].items()}
    origin=raw["bb"]
    sx=1 if raw["head_bottom"][0]>origin[0] else -1
    sz=1 if raw["seat_top"][1]>origin[1] else -1
    def local(p):
        return [round(sx*(p[0]-origin[0])*scale,6),round(sz*(p[1]-origin[1])*scale,6)]
    lm={key:local(p) for key,p in raw.items()}
    if lm["rear_axle"][0]>=0 or lm["head_top"][1]<=lm["head_bottom"][1]:
        raise ValueError("五通、前后轴向或头管端点不一致，请选择同一侧视图中的基准。")
    members=[]
    for m in guide["members"]:
        if not isinstance(m,dict) or m.get("role") not in ROLES or not isinstance(m.get("name"),str) or not m["name"].strip():
            raise ValueError("管件需要名称和有效 role。")
        if m.get("section") not in ("top","down","brace","chainstay","seatstay") or not isinstance(m.get("path"),list) or not 2<=len(m["path"])<=32:
            raise ValueError("请核对管件截面类别及构成路径的图面点。")
        points=[local(locate(ref)) for ref in m["path"]]
        if any(math.dist(a,b)<.01 for a,b in zip(points,points[1:])):
            raise ValueError("管件中心线上存在重合路径点。")
        member={"name":m["name"][:80],"role":m["role"],"section":m["section"],"path":points,
                "handles":[r["handle"] for r in m["path"]]}
        _apply_stock_refs(path,m,member,scale)
        members.append(member)
    if sz != 1:
        raise ValueError("当前构造器要求侧视图向上为正，请先校正倒置的视图。")
    return {"landmarks":lm,"members":members,"origin_drawing_xy":origin,"drawing_unit_to_mm":scale,"x_sign":sx,"z_sign":sz,
            "evidence":{"side_guide":guide,"source_landmarks_xy":raw},
            "assumptions":["管件归属及侧视基准由助手选择，已逐点从本图指定图元读取。"]}
